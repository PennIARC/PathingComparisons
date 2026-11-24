"""Records real sim traces for the test-history page's replay players -> docs/showcase/replays.json.

    .venv/bin/python3 docs/showcase/record_replays.py            # screen seeds, record, check, write replays.json
    .venv/bin/python3 docs/showcase/record_replays.py --only R1  # just some replays (others are left out of the file)

Read-only: every Simulation is built with benchmark.run_one's keyword mapping (as ospool/runner.py does) and
stepped with `while sim.step()`; the recorder only reads state after each tick. The proof bounds U / L come from
pure planner calls (optimistic_dist, pessimistic_dist, capped) and clearance.max_width, never check_proven(),
candidate_path() or compute_work(), which change planner state. Every recorded track is re-run bare afterwards
and must reach the same final tick, planner.result and diagnostics(), or the script fails.

Seed screening: 10 seeds per replay (bare runs, cached per run in the cache directory so a restart skips them).
R1 / R2 / R3 / R5 record the seed whose tick ratio (second track / first track) is closest to the median of the
10; R1 has two sensor pairs and takes the seed closest to both medians (sum of |log ratio - log median|). R5 has
one track and uses its ticks. R4 records a seed where the unfixed (no margin) path is unsafe: the first such seed
where the margin-1 path is safe, else the first unsafe one.

Track `data` layout (see docs/showcase/SPEC.md), gzip then base64, little-endian, each section prefixed by its
uint32 byte length, in this order:
  pos      Uint8[T+1][4][3]: x, y, flags (bit0 scanning, bit1 paused, bit2 dead, bit3 hovering, bit4 turning)
  cells    per tick t = 0..T: varint count, then count x (varint delta of sorted cell index y*w+x, uint8 code);
           the first delta of a tick is from -1 (so index 0 is delta 1); tick 0 is diffed against all zeros.
           code bits 0-1 looks (clipped 0-3), bit2 known mine, bit3 searched
  layers   in the order of the track's `layers`: cell layers (planner, evidence, work) in the cells format;
           truePos and proxyPos as Uint8[T+1][4][2] (x, y)
  path     events: varint tick, uint8 k, uint8 declared, uint8 sx, uint8 sy, varint len (steps),
           ceil(len / 4) bytes of 2-bit directions, first step in the low bits (0 = +x, 1 = -x, 2 = +y, 3 = -y)
  scalars  Uint8[T+1][n], names in the track's `scalars`
"""
import argparse
import base64
import gzip
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, ROOT)

import benchmark  # noqa: E402
import clearance  # noqa: E402
from algs import BEST_SETTINGS  # noqa: E402
from Sim import Simulation  # noqa: E402

OUT = os.path.join(HERE, "replays.json")
CACHE = os.environ.get("REPLAY_CACHE", os.path.join(__import__("tempfile").gettempdir(), "btb_replay_cache"))
W, H = 40, 150
RATE, CAP_K = 0.0225, 5
TICK_CAP = 20000      # benchmark.TICK_LIMIT: a run going past this counts as stuck
R3_CAP = 3000         # R3 is cut off here (prunesweep may not prove under the weak edge)
ONE_PASS = {"hitRate": 1, "passesNeeded": 1}
TWO_PASS = {"hitRate": 0.9, "passesNeeded": 2}
QUEUED = {**BEST_SETTINGS["inflate"], "QUEUE": 1, "FALLBACK": 12}
COMMS = {"period": 10, "loss": 0.3, "latency": 3}
DRIFT = {"drift": 1.0, "driftMode": "rtk", "driftSteer": "belief"}
WEAK_EDGE = {"hitEdge": 0.6, "belief": True}


def track(label, alg, settings=None, sensing=ONE_PASS, **features):
    return {"label": label, "alg": alg, "settings": BEST_SETTINGS[alg] if settings is None else settings,
            "sensing": dict(sensing), "features": features}


REPLAYS = [
    {"id": "R1", "title": "Why the sensor decides: bous vs Inflate", "seeds": range(8000, 8010), "cap": TICK_CAP,
     "tracks": [track("bous, 1 pass", "bous"), track("Inflate, 1 pass", "inflate"),
                track("bous, 2 passes", "bous", sensing=TWO_PASS), track("Inflate, 2 passes", "inflate", sensing=TWO_PASS)],
     "pairs": [(0, 1), (2, 3)]},
    {"id": "R2", "title": "Limited comms: Inflate stalls, queued Inflate doesn't", "seeds": range(3000, 3010), "cap": TICK_CAP,
     "tracks": [track("Inflate", "inflate", comms=COMMS), track("queued Inflate (Q1 F12)", "inflate", QUEUED, comms=COMMS)],
     "pairs": [(0, 1)]},
    {"id": "R3", "title": "The weak edge in motion: prunesweep vs Inflate", "seeds": range(3000, 3010), "cap": R3_CAP,
     "tracks": [track("prunesweep", "prunesweep", detect=WEAK_EDGE), track("Inflate", "inflate", detect=WEAK_EDGE)],
     "pairs": [(0, 1)]},
    {"id": "R4", "title": "Drift: believed vs true positions", "seeds": range(3000, 3010), "cap": TICK_CAP,
     "tracks": [track("prunesweep, no margin", "prunesweep", comms=DRIFT),
                track("prunesweep, margin 1", "prunesweep", comms={**DRIFT, "margin": 1})],
     "pairs": None},
    {"id": "R5", "title": "Prunesweep's relevance mask", "seeds": range(8000, 8010), "cap": TICK_CAP,
     "tracks": [track("prunesweep", "prunesweep")], "pairs": None},
]

T0 = time.perf_counter()


def log(msg):
    print(f"{msg} | {time.perf_counter() - T0:.0f}s elapsed", flush=True)


# ---------------- Running the sim

def sim_args(tr, seed):
    """Simulation kwargs exactly as benchmark.run_one builds them (ospool/runner.py's mapping), keepHistory off."""
    return dict(alg=tr["alg"], mineRate=RATE, seed=seed, turnPenalty=0, maxClearance=CAP_K, algSettings=tr["settings"] or None,
                height=H, sensing=tr["sensing"], mapKind="uniform", mapParams=None, numDrones=4, spawn="adjacent",
                keepHistory=False, **{g: v for g, v in tr["features"].items() if v})


def outcome(sim):
    """Bare metrics of a finished (or cut-off) run, judged with benchmark.check_path on the true map."""
    finished = sim.finished()
    out = {"ticks": sim.tick, "finished": finished, "diagnostics": sim.diagnostics()}
    truth = np.array([[c.isMine for c in row] for row in sim.world.cells])
    out["falseMines"] = int(sum(not truth[y, x] for x, y in sim.knownMines))
    if not finished:
        out.update(result=None, problems=[f"no answer after {sim.tick} ticks"], trueWidth=0, width=0, missed=0, unsafe=True)
        return out
    result = sim.planner.result
    problems, trueWidth = benchmark.check_path(sim, result)
    band = clearance.band(result["path"], result["width"], W, H, sim.sensing["eightWay"]) if result["path"] else set()
    out.update(result={"width": result["width"], "path": [list(c) for c in result["path"]] if result["path"] else None},
               problems=problems, trueWidth=int(trueWidth), width=result["width"],
               missed=int(sum(truth[y, x] for x, y in band)), bestWidth=sim.optimal["width"])
    out["unsafe"] = bool(problems) or out["trueWidth"] < out["width"]
    return out


def bare_run(tr, seed, cap):
    sim = Simulation(**sim_args(tr, seed))
    while sim.tick < cap:
        if not sim.step():
            break
    return outcome(sim)


def cached_bare(rid, tr, seed, cap):
    key = hashlib.sha1(json.dumps([tr, seed, cap], sort_keys=True).encode()).hexdigest()[:12]
    path = os.path.join(CACHE, f"{rid}_{seed}_{key}.json")
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    out = bare_run(tr, seed, cap)
    os.makedirs(CACHE, exist_ok=True)
    with open(path, "w") as f:
        json.dump(out, f)
    return out


# ---------------- Encoding

def varint(buf, n):
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            buf.append(b | 0x80)
        else:
            buf.append(b)
            return


class CellLayer:
    """Per-tick diffs of a [H, W] uint8 code array, in the SPEC cells format."""

    def __init__(self):
        self.prev = np.zeros(W * H, dtype=np.uint8)
        self.buf = bytearray()

    def add(self, codes):
        codes = codes.reshape(-1).astype(np.uint8)
        idx = np.flatnonzero(codes != self.prev)
        varint(self.buf, len(idx))
        last = -1
        for i, c in zip(idx.tolist(), codes[idx].tolist()):
            varint(self.buf, i - last)
            self.buf.append(c)
            last = i
        self.prev = codes


DIRS = {(1, 0): 0, (-1, 0): 1, (0, 1): 2, (0, -1): 3}


def path_event(buf, tick, k, declared, path):
    varint(buf, tick)
    buf += bytes([min(255, k), int(declared)])
    if not path:
        buf += bytes([0, 0])
        varint(buf, 0)
        return
    buf += bytes([path[0][0], path[0][1]])
    steps = [DIRS[(b[0] - a[0], b[1] - a[1])] for a, b in zip(path, path[1:])]
    varint(buf, len(steps))
    for j in range(0, len(steps), 4):
        byte = 0
        for n, d in enumerate(steps[j:j + 4]):
            byte |= d << (2 * n)
        buf.append(byte)


def grid_codes(grid):
    """(codes [H, W] uint8, looks [H, W] int) of a Grid: bits 0-1 looks clipped to 3, bit2 isMine, bit3 searched."""
    looks = np.array([[c.looks for c in row] for row in grid.cells], dtype=np.int32)
    mine = np.array([[c.isMine for c in row] for row in grid.cells], dtype=bool)
    searched = np.array([[c.searched for c in row] for row in grid.cells], dtype=bool)
    codes = np.minimum(looks, 3).astype(np.uint8) | (mine.astype(np.uint8) << 2) | (searched.astype(np.uint8) << 3)
    return codes, looks, mine


def bitset(mask):
    """base64 of a [H, W] bool array as bits in y*w+x order, least significant bit first."""
    return base64.b64encode(np.packbits(mask.reshape(-1).astype(np.uint8), bitorder="little").tobytes()).decode()


# ---------------- Recording

def record(rid, tr, seed, cap, extra):
    """Runs one track, reading state after every tick. Returns (track json, outcome)."""
    sim = Simulation(**sim_args(tr, seed))
    planner = sim.planner
    inflate = hasattr(planner, "Kopt")
    layers = []
    if sim.link:
        layers += ["planner", "proxyPos"]
    if sim.detector and sim.detector.belief:
        layers.append("evidence")
    if "work" in extra:
        layers.append("work")
    if sim.beliefSteer:
        layers.append("truePos")
    scalars = ["U", "L"] + (["Kopt", "Lexp"] if inflate else []) + (["FM", "MM"] if sim.drift else [])
    truth = np.array([[c.isMine for c in row] for row in sim.world.cells])
    pos, cells, paths = bytearray(), CellLayer(), bytearray()
    cellLayers = {name: CellLayer() for name in layers if name in ("planner", "evidence", "work")}
    rawLayers = {name: bytearray() for name in layers if name in ("truePos", "proxyPos")}
    scal = bytearray()
    lastPath = None
    bounds = {"version": None, "optKey": None, "pessKey": None, "U": 0, "L": 0}
    passes = sim.sensing["passesNeeded"]

    def read():
        p = sim.planner
        done = p.done
        for d in sim.fleet:
            x, y = d.position
            hover = d.alive and not d.paused and not d.route and not done
            flags = (d.scanning << 0) | (d.paused << 1) | ((not d.alive) << 2) | (hover << 3) | (d.turning << 4)
            pos.extend((x, y, flags))
        codes, looks, mine = grid_codes(sim.liveMap)
        cells.add(codes)
        if "planner" in cellLayers:
            pcodes, plooks, _ = grid_codes(sim.link.plannerMap)
            cellLayers["planner"].add(pcodes)
        else:
            plooks = looks
        if "evidence" in cellLayers:
            det = sim.detector
            ev = np.zeros((H, W), dtype=np.uint8)
            for (x, y), L in det.L.items():
                ev[y, x] = max(0, min(15, math.floor(15 * (det.L0 - L) / det.span + 1e-9)))
            cellLayers["evidence"].add(ev)
        if "work" in cellLayers:
            work = p.work if p.work is not None else np.zeros((H, W), dtype=bool)
            cellLayers["work"].add(np.asarray(work, dtype=np.uint8))
        if "truePos" in rawLayers:
            for d in sim.fleet:
                rawLayers["truePos"].extend(d.truePos)
        if "proxyPos" in rawLayers:
            for i in range(len(sim.fleet)):
                rawLayers["proxyPos"].extend(sim.link.proxyOf[i].position)
        # proof bounds: pure calls only, refreshed when the planner's map changed (and then only the half whose inputs did)
        if p.grid.version != bounds["version"]:
            bounds["version"] = p.grid.version
            optKey = (p.mine_version(), p.mineMargin)
            if optKey != bounds["optKey"]:
                bounds["optKey"] = optKey
                bounds["U"] = p.capped(clearance.max_width(p.optimistic_dist(), p.start, p.eightWay))
            pessKey = (optKey, hashlib.sha1(np.ascontiguousarray(plooks >= passes)).digest())
            if pessKey != bounds["pessKey"]:
                bounds["pessKey"] = pessKey
                bounds["L"] = clearance.max_width(p.pessimistic_dist(), p.start, p.eightWay)
        row = [bounds["U"], bounds["L"]]
        if inflate:
            row += [p.Kopt, p.Lexp]
        if sim.drift:
            fm = int((mine & ~truth).sum())
            mm = int((truth & ~mine & (looks >= passes)).sum())
            row += [fm, mm]
        scal.extend(min(255, max(0, int(v))) for v in row)
        nonlocal lastPath
        key = (tuple(map(tuple, p.path or [])), int(p.pathWidth or 0), bool(done))
        if key != lastPath:
            lastPath = key
            path_event(paths, sim.tick, key[1], key[2], key[0])

    read()
    while sim.tick < cap:
        if not sim.step():
            break
        read()
        if sim.tick % 250 == 0:
            log(f"  {rid} {tr['label']}: tick {sim.tick}")
    out = outcome(sim)

    blob = bytearray()
    sections = [pos, cells.buf] + [cellLayers[n].buf if n in cellLayers else rawLayers[n] for n in layers] + [paths, scal]
    for s in sections:
        blob += len(s).to_bytes(4, "little") + s
    data = base64.b64encode(gzip.compress(bytes(blob), 9, mtime=0)).decode()
    args = sim_args(tr, seed)
    return {
        "label": tr["label"], "alg": tr["alg"], "settings": tr["settings"], "simArgs": args,
        "ticks": out["ticks"], "finished": out["finished"], "cap": cap,
        "result": out["result"] and {"width": out["result"]["width"],
                                     "length": clearance.path_length([tuple(c) for c in out["result"]["path"]]) if out["result"]["path"] else None},
        "trueWidth": out["trueWidth"], "problems": out["problems"], "missed": out["missed"], "falseMines": out["falseMines"],
        "unsafe": out["unsafe"], "diagnostics": out["diagnostics"],
        "layers": layers, "scalars": scalars, "bytes": len(data), "rawBytes": len(blob), "data": data,
    }, out


# ---------------- Seeds

def pick_seed(rp, results):
    """(chosen seed, rule text, candidates) from the bare screening results {seed: [outcome per track]}."""
    cands = []
    for seed, outs in results.items():
        metrics = {o_label: {k: o[k] for k in ("ticks", "finished", "width", "trueWidth", "missed", "unsafe")}
                   for o_label, o in zip([t["label"] for t in rp["tracks"]], outs)}
        cand = {"seed": seed, "metrics": metrics}
        if rp["pairs"]:
            cand["ratios"] = [round(outs[b]["ticks"] / max(1, outs[a]["ticks"]), 4) for a, b in rp["pairs"]]
        cands.append(cand)
    if rp["id"] == "R4":
        unsafe = [c for c in cands if c["metrics"][rp["tracks"][0]["label"]]["unsafe"]]
        fixed = [c for c in unsafe if not c["metrics"][rp["tracks"][1]["label"]]["unsafe"]]
        chosen = (fixed or unsafe or cands)[0]["seed"]
        rule = (f"first seed where the no-margin path is unsafe{' and the margin-1 path is safe' if fixed else ''}; "
                f"no-margin path unsafe in {len(unsafe)} of {len(cands)} seeds, margin-1 unsafe in "
                f"{sum(c['metrics'][rp['tracks'][1]['label']]['unsafe'] for c in cands)} of {len(cands)}")
        return chosen, rule, cands, {"unsafeNoMargin": len(unsafe), "unsafeMargin": sum(c["metrics"][rp["tracks"][1]["label"]]["unsafe"] for c in cands), "of": len(cands)}
    if rp["pairs"]:
        n = len(rp["pairs"])
        meds = [float(np.median([c["ratios"][j] for c in cands])) for j in range(n)]
        score = {c["seed"]: sum(abs(math.log(c["ratios"][j]) - math.log(meds[j])) for j in range(n)) for c in cands}
        ranges = [[min(c["ratios"][j] for c in cands), max(c["ratios"][j] for c in cands)] for j in range(n)]
        chosen = min(cands, key=lambda c: (score[c["seed"]], c["seed"]))["seed"]
        labels = [f"{rp['tracks'][b]['label']} / {rp['tracks'][a]['label']}" for a, b in rp["pairs"]]
        rule = "seed whose tick ratio is closest to the median of the 10" + (" (sum over both sensor pairs)" if n > 1 else "")
        return chosen, rule, cands, {"ratioOf": labels, "median": [round(m, 4) for m in meds], "range": ranges}
    label = rp["tracks"][0]["label"]
    med = float(np.median([c["metrics"][label]["ticks"] for c in cands]))
    chosen = min(cands, key=lambda c: (abs(c["metrics"][label]["ticks"] - med), c["seed"]))["seed"]
    ticks = [c["metrics"][label]["ticks"] for c in cands]
    return chosen, "seed whose ticks are closest to the median of the 10", cands, {"median": med, "range": [min(ticks), max(ticks)]}


def findings(rp, tracks, stats):
    parts = [f"{t['label']}: {t['ticks']} ticks{'' if t['finished'] else ' (no proof, cut off)'}, width {t['result']['width'] if t['result'] else '-'}"
             f"{'' if t['trueWidth'] == (t['result'] or {}).get('width') else ', true width ' + str(t['trueWidth'])}" for t in tracks]
    if "range" in stats and rp["pairs"]:
        parts += [f"{lab}: tick ratio {lo:.2f}-{hi:.2f} over 10 seeds" for lab, (lo, hi) in zip(stats["ratioOf"], stats["range"])]
    if "unsafeNoMargin" in stats:
        parts.append(f"no-margin path unsafe in {stats['unsafeNoMargin']} of {stats['of']} seeds; margin 1: {stats['unsafeMargin']} of {stats['of']}")
    return "; ".join(parts)


def concept(seed):
    sim = Simulation(**sim_args(REPLAYS[0]["tracks"][0], seed))
    mines = np.array([[c.isMine for c in row] for row in sim.world.cells])
    start = clearance.start_cell(W, H)
    out = {"seed": seed, "mineMap": bitset(mines), "start": list(start)}
    for eight, tag in ((False, "4"), (True, "8")):
        dist = clearance.distance_to_mines(mines, eight)
        k = clearance.max_width(dist, start, eight)
        out[f"maxWidth{tag}"] = k
        out[f"pathsByK{tag}"] = {str(j): [list(c) for c in clearance.shortest_path(dist, j, start, eight)] for j in range(1, k + 1)}
    out["pathsByK"] = out["pathsByK4"]
    return out


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", nargs="+", help="replay ids to build (default: all)")
    parser.add_argument("--seeds", type=int, default=10, help="seeds screened per replay (a smaller number is for quick tests)")
    parser.add_argument("--out", default=OUT)
    args = parser.parse_args()
    todo = [rp for rp in REPLAYS if not args.only or rp["id"] in args.only]
    total = len(todo)
    replays, checks = [], []
    conceptData = None
    for n, rp in enumerate(todo, 1):
        results = {}
        for seed in list(rp["seeds"])[:args.seeds]:
            results[seed] = []
            for t, tr in enumerate(rp["tracks"]):
                results[seed].append(cached_bare(rp["id"], tr, seed, rp["cap"]))
                log(f"replays {n}/{total}, screen seed {seed}, track {t}, tick {results[seed][-1]['ticks']}")
        chosen, rule, cands, stats = pick_seed(rp, results)
        log(f"replays {n}/{total}: {rp['id']} seed {chosen} ({rule})")
        tracks = []
        for t, tr in enumerate(rp["tracks"]):
            log(f"replays {n}/{total}, track {t}, recording seed {chosen}")
            rec, out = record(rp["id"], tr, chosen, rp["cap"], {"work"} if rp["id"] == "R5" else set())
            bare = bare_run(tr, chosen, rp["cap"])  # fresh bare re-run, not the cached one
            same = (bare["ticks"] == out["ticks"] and bare["result"] == out["result"] and bare["diagnostics"] == out["diagnostics"])
            checks.append({"replay": rp["id"], "track": tr["label"], "ticks": out["ticks"], "same": same})
            log(f"replays {n}/{total}, track {t}, tick {out['ticks']}: {rec['bytes']} B, non-interference {'OK' if same else 'FAILED'}")
            if not same:
                raise SystemExit(f"recording changed the run: {rp['id']} {tr['label']} bare {bare['ticks']} vs recorded {out['ticks']}")
            tracks.append(rec)
        sim = Simulation(**sim_args(rp["tracks"][0], chosen))
        mines = np.array([[c.isMine for c in row] for row in sim.world.cells])
        replays.append({
            "id": rp["id"], "title": rp["title"], "findings": findings(rp, tracks, stats), "field": {"w": W, "h": H},
            "seedPick": {"candidates": cands, "chosen": chosen, "rule": rule, **stats},
            "worldMines": bitset(mines),
            "optimal": {"width": sim.optimal["width"], "length": clearance.path_length(sim.optimal["path"]),
                        "path": [list(c) for c in sim.optimal["path"]] if sim.optimal["path"] else None},
            "tracks": tracks,
        })
        if rp["id"] == "R1":
            conceptData = concept(chosen)
    cst = timezone(timedelta(hours=-6), "CST")
    blob = {
        "version": 1, "commit": git("rev-parse", "--short", "HEAD"),
        "dirty": bool(git("status", "--porcelain", "--untracked-files=no", "--", *[f for f in os.listdir(ROOT) if f.endswith(".py")])),
        "generated": datetime.now(cst).strftime("%Y-%m-%d %H:%M CST"),
        "encoding": {"cells": "varint count, then (varint index delta from -1, uint8 code) pairs per tick",
                     "bitset": "bits in y*w+x order, least significant bit first",
                     "pathDirs": "2-bit, first step in the low bits; 0=+x 1=-x 2=+y 3=-y",
                     "posFlags": "bit0 scanning, bit1 paused, bit2 dead, bit3 hovering, bit4 turning",
                     "scalars": "U optimistic width (capped), L pessimistic width, Kopt/Lexp Inflate's own, FM false mines, MM missed mines"},
        "nonInterference": checks,
        "replays": replays,
        "concept": conceptData,
    }
    with open(args.out, "w") as f:
        json.dump(blob, f, separators=(",", ":"))
    log(f"wrote {args.out}: {os.path.getsize(args.out)} bytes")


if __name__ == "__main__":
    main()
