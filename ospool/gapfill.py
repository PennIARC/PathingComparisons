"""Gap-fill suite: re-runs, on today's code, three early Inflate grids that DECISIONS.md reports but that left no data.

    python3 ospool/gapfill.py make OUT_DIR
    python3 ospool/gapfill.py study RESULTS_DIR [--original results/ospool/gapfill-v1/original.json]

Each part copies the original heuristic_grid.py run (found in git history and the session transcript): the same
settings, map seeds, field size, densities (2.25% and 5% uniform), turn penalty 0, clearance cap 5, perfect sensing and
4 adjacent drones. Settings that did not exist yet are pinned to the behaviour of the time (SIDE_WEIGHT None,
SIDE_MODE path, EXPLORE one, LEVEL bisect, QUEUE 1, REFILL False, FALLBACK 0), so later default changes can't leak in.

G24  the first 24-config grid (Nov 21, commit 127d2f3, `heuristic_grid.py 20`): SCORE x SHARE (6 modes, no halves
     yet) x HOLD_PATH, plus bous; 20 seeds (0-19), 40 x 150 (the field before commit 4e3e416 cut benchmarks to 75 rows).
     The follow-up "rerun with hold fixed off" is the hold=off half of this grid (same seeds), so it isn't repeated.
SW   the 540-run side-weight grid (commit d934d08 settings, run after 4e3e416: `--fixed HOLD_PATH=False SCORE=travel`):
     7 SHARE modes x SIDE_WEIGHT (off, 0, 0.25, 0.5), halves without a weight skipped = 27 configs x 2 densities x
     10 seeds (0-9), 40 x 75, plus bous.
MH   the map-halves test (commit ae76596: `--fixed HOLD_PATH=False SCORE=travel SHARE=greedy
     SIDE_WEIGHT=None,0.0,0.05,0.1,0.2,0.5`): greedy, sides by path or by map halves x those weights (map without a
     weight skipped) = 11 configs x 2 densities x 10 seeds, 40 x 75, plus bous.
Identical runs (SW and MH share bous and three greedy configs) are run once; a task's `parts` lists every part it serves.
Turn penalty 2 (DECISIONS "about +40%") is not re-run: results/local/b_t0.txt and b_t2.txt hold it (Inflate 830 -> 1178).
Every task carries "rerunOn": the BetterThanBous commit whose sim code it was built against.
"""
import argparse
import collections
import glob
import gzip
import itertools
import json
import os
import random
import statistics
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)

DENSITIES = {"2.25%": 0.0225, "5%": 0.05}
PINNED = {"HOLD_PATH": False, "SIDE_WEIGHT": None, "SIDE_MODE": "path", "EXPLORE": "one", "LEVEL": "bisect", "QUEUE": 1,
          "REFILL": False, "FALLBACK": 0}
G24_SHARES = ("greedy", "global", "finish", "slabs", "zones", "blocks")
SHARES = G24_SHARES + ("halves",)
SW_WEIGHTS = (None, 0.0, 0.25, 0.5)
MH_WEIGHTS = (None, 0.0, 0.05, 0.1, 0.2, 0.5)
PARTS = {  # part -> (field height, seeds, what it reproduces)
    "G24": (150, 20, "first 24-config Inflate grid (SCORE x SHARE x HOLD_PATH), 127d2f3"),
    "SW": (75, 10, "540-run side-weight grid (travel, hold off, SHARE x SIDE_WEIGHT), d934d08/4e3e416"),
    "MH": (75, 10, "map-halves test (travel, greedy, SIDE_MODE x SIDE_WEIGHT), ae76596"),
}


def configs(part):
    """(label, settings) for the Inflate configs of a part, in the original heuristic_grid.py order."""
    out = []
    if part == "G24":
        for score, share, hold in itertools.product(("artifact", "travel"), G24_SHARES, (False, True)):
            out.append((f"{score}/{share}/hold={'on' if hold else 'off'}", {**PINNED, "SCORE": score, "SHARE": share, "HOLD_PATH": hold}))
    elif part == "SW":
        for share, w in itertools.product(SHARES, SW_WEIGHTS):
            if not (share == "halves" and w is None):
                out.append((f"{share}/{side(w)}", {**PINNED, "SCORE": "travel", "SHARE": share, "SIDE_WEIGHT": w}))
    else:
        for w, mode in itertools.product(MH_WEIGHTS, ("path", "map")):
            if not (w is None and mode == "map"):
                out.append((f"{side(w)}/{mode}", {**PINNED, "SCORE": "travel", "SHARE": "greedy", "SIDE_WEIGHT": w, "SIDE_MODE": mode}))
    return out


def side(w):
    return "off" if w is None else f"w={w}"


def code_commit():
    """Short hash of HEAD; refuses if the sim's modules have uncommitted changes (the tag would be wrong)."""
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "*.py"], cwd=REPO, capture_output=True, text=True).stdout
    dirty = [ln for ln in dirty.splitlines() if not ln[3:].startswith(("ospool/", "docs/", "results/"))]
    if dirty:
        sys.exit("uncommitted sim changes, commit first:\n" + "\n".join(dirty))
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()


def make(outDir, rngSeed=41):
    commit = code_commit()
    tasks = {}  # identical runs merged: (alg, settings, rate, height, seed) -> task
    for part, (height, seeds, _) in PARTS.items():
        for dens, rate in DENSITIES.items():
            world = {"rate": rate, "height": height, "numDrones": 4, "spawn": "adjacent", "cap": 5, "turn": 0, "mapKind": "uniform",
                     "hitRate": 1.0, "passesNeeded": 1, "scanSlow": 1, "eightWay": False, "sight": 1}
            for label, alg, settings in [("bous", "bous", {})] + [(lb, "inflate", st) for lb, st in configs(part)]:
                for seed in range(seeds):
                    key = (alg, json.dumps(settings, sort_keys=True), rate, height, seed)
                    if key in tasks:
                        tasks[key]["parts"].append(part)
                        tasks[key]["labels"][part] = label
                        continue
                    cfg = {k: settings[k] for k in ("SCORE", "SHARE", "HOLD_PATH", "SIDE_WEIGHT", "SIDE_MODE")} if settings else {}
                    tasks[key] = {"part": part, "parts": [part], "labels": {part: label}, "density": dens, "height": height,
                                  "method": alg, "alg": alg, "cfg": cfg, "seed": seed, "world": world, "settings": settings,
                                  "rerunOn": commit}
    tasks = list(tasks.values())
    for i, t in enumerate(tasks):
        t["id"] = i
    random.Random(rngSeed).shuffle(tasks)
    os.makedirs(outDir, exist_ok=True)
    with gzip.open(os.path.join(outDir, "tasks.jsonl.gz"), "wt") as f:
        for t in tasks:
            f.write(json.dumps(t) + "\n")
    counts = {p: sum(p in t["parts"] for t in tasks) for p in PARTS}
    design = {"rerunOn": commit, "densities": DENSITIES, "pinned": PINNED, "runs": len(tasks), "runsPerPart": counts,
              "parts": {p: {"height": h, "width": 40, "seeds": list(range(n)), "reproduces": what, "configs": [lb for lb, _ in configs(p)]}
                        for p, (h, n, what) in PARTS.items()},
              "notReRun": {"TP2": "turn penalty 2 = about +40% for Inflate: results/local/b_t0.txt vs b_t2.txt (20 seeds, 40x150)"}}
    json.dump(design, open(os.path.join(outDir, "design.json"), "w"), indent=1)
    print(f"{len(tasks)} runs after merging identical ones (per part, shared runs counted in each: {counts}); rerunOn {commit}")


def load(resultsDir):
    rows = {}
    for path in glob.glob(os.path.join(resultsDir, "**", "results*.jsonl"), recursive=True):
        for line in open(path):
            r = json.loads(line)
            rows.setdefault(r["id"], r)  # deduplicate by id (smoke runs and repeats)
    return list(rows.values())


def stats(rs):
    done = [r for r in rs if "width" in r]
    ticks = sorted(r["ticks"] for r in done)
    best = [r for r in done if r["width"] == r["bestWidth"]]
    return {"n": len(rs), "clean": sum(not r.get("problems") for r in rs), "mean": statistics.mean(ticks) if ticks else float("nan"),
            "p90": ticks[min(len(ticks) - 1, int(0.9 * len(ticks)))] if ticks else 0, "max": ticks[-1] if ticks else 0,
            "bestWidth": len(best), "optimal": sum(abs(r["length"] - r["bestLength"]) < 1e-6 for r in best),
            "extra": statistics.mean(r["length"] / r["bestLength"] - 1 for r in best if r["bestLength"]) if best else 0.0}


def table(part, g, orig):
    """One block per density, fastest first, with the original run's mean ticks beside today's."""
    for dens in DENSITIES:
        print(f"  == {dens}: label | clean | ticks avg p90 max | best width | fully optimal | extra length | original avg (clean)")
        cells = sorted(((lb, stats(rs)) for (p, d, lb), rs in g.items() if p == part and d == dens), key=lambda kv: kv[1]["mean"])
        for lb, s in cells:
            o = orig.get(part, {}).get("rows", {}).get(dens, {}).get(lb)
            ot = f"{o['ticksAvg']:5} ({o['clean']}/{o['runs']})" if o else "    -"
            print(f"    {lb:26} {s['clean']:2}/{s['n']:<2} | {s['mean']:6.0f} {s['p90']:5} {s['max']:5} | {s['bestWidth']:2}/{s['n']:<2} | "
                  f"{s['optimal']:2}/{s['n']:<2} | {s['extra']:5.1%} | {ot}")


def mean_ticks(g, part, dens, label):
    return stats(g.get((part, dens, label), []))["mean"]


def study(resultsDir, originalPath):
    rows = load(resultsDir)
    ok = [r for r in rows if "ticks" in r]
    orig = json.load(open(originalPath)) if originalPath and os.path.exists(originalPath) else {}
    tags = collections.Counter(r.get("rerunOn") for r in rows)
    print(f"runs read: {len(rows)} (unique ids), with problems: {sum(bool(r.get('problems')) for r in rows)}, rerunOn: {dict(tags)}")
    g = collections.defaultdict(list)
    bySeed = {}
    for r in ok:
        for p in r["parts"]:
            g[(p, r["density"], r["labels"][p])].append(r)
            bySeed[(p, r["density"], r["labels"][p], r["seed"])] = r

    print(f"\n== G24: {PARTS['G24'][2]}; 20 seeds, 40 x 150")
    table("G24", g, orig)
    same = total = 0
    for dens, score, share in itertools.product(DENSITIES, ("artifact", "travel"), G24_SHARES):
        a = [bySeed.get(("G24", dens, f"{score}/{share}/hold=off", s)) for s in range(20)]
        b = [bySeed.get(("G24", dens, f"{score}/{share}/hold=on", s)) for s in range(20)]
        if all(a) and all(b):
            total += 1
            same += all(x["ticks"] == y["ticks"] and x.get("length") == y.get("length") for x, y in zip(a, b))
    print(f"  hold path on vs off: identical ticks and path length on every seed in {same} of {total} (score, share, density) pairings")
    wins = [(d, sh) for d, sh in itertools.product(DENSITIES, G24_SHARES)
            if mean_ticks(g, "G24", d, f"travel/{sh}/hold=off") < mean_ticks(g, "G24", d, f"artifact/{sh}/hold=off")]
    print(f"  travel score faster than artifact score in {len(wins)} of {len(DENSITIES) * len(G24_SHARES)} (share, density) cells")
    for dens in DENSITIES:
        art, ts = mean_ticks(g, "G24", dens, "artifact/greedy/hold=off"), mean_ticks(g, "G24", dens, "travel/slabs/hold=off")
        inf = min(stats(rs)["mean"] for (p, d, lb), rs in g.items() if p == "G24" and d == dens and lb != "bous")
        b = stats(g.get(("G24", dens, "bous"), []))
        print(f"  {dens}: travel+slabs {ts:.0f} vs artifact setup (artifact+greedy) {art:.0f} = {1 - ts / art:+.0%} faster; "
              f"bous {b['mean']:.0f} vs best Inflate {inf:.0f} ({1 - b['mean'] / inf:.0%} faster), bous extra length {b['extra']:.1%}, "
              f"fully optimal {b['optimal']}/{b['n']}")

    print(f"\n== SW: {PARTS['SW'][2]}; 10 seeds, 40 x 75")
    sw = [r for r in rows if "SW" in r.get("parts", []) and r.get("method") == "inflate"]
    print(f"  inflate runs {len(sw)}, hangs (no answer) {sum(any('no answer' in p for p in r.get('problems', [])) for r in sw)}, "
          f"other problems {sum(bool(r.get('problems')) and not any('no answer' in p for p in r['problems']) for r in sw)}")
    table("SW", g, orig)
    print("  mean ticks over both densities, SHARE (rows) x side weight (columns); range = slowest - fastest")
    grid = {(sh, w): statistics.mean(mean_ticks(g, "SW", d, f"{sh}/{side(w)}") for d in DENSITIES)
            for sh, w in itertools.product(SHARES, SW_WEIGHTS) if not (sh == "halves" and w is None)}
    print("    " + " " * 8 + "".join(f"{side(w):>8}" for w in SW_WEIGHTS) + "   range")
    for sh in SHARES:
        vals = [grid.get((sh, w)) for w in SW_WEIGHTS]
        got = [v for v in vals if v is not None]
        print(f"    {sh:8}" + "".join(f"{v:8.0f}" if v is not None else "       -" for v in vals) + f"   {max(got) - min(got):5.0f}")
    byW = {w: statistics.mean(v for (sh, w2), v in grid.items() if w2 == w and sh != "halves") for w in SW_WEIGHTS}
    bySh = {sh: statistics.mean(v for (sh2, w), v in grid.items() if sh2 == sh) for sh in SHARES}
    print(f"  spread across side weights (share modes averaged, halves left out): {max(byW.values()) - min(byW.values()):.0f} ticks; "
          f"across share modes (weights averaged): {max(bySh.values()) - min(bySh.values()):.0f} ticks")

    print(f"\n== MH: {PARTS['MH'][2]}; 10 seeds, 40 x 75")
    table("MH", g, orig)
    for dens in DENSITIES:
        base = stats(g.get(("MH", dens, "off/path"), []))
        parts = []
        for lb in [f"{side(w)}/map" for w in MH_WEIGHTS[1:]] + [f"{side(w)}/path" for w in MH_WEIGHTS[1:]]:
            s = stats(g.get(("MH", dens, lb), []))
            parts.append(f"{lb} {1 - s['mean'] / base['mean']:+.1%} (max {s['max']})")
        print(f"  {dens}: faster than greedy with no side weight ({base['mean']:.0f}, max {base['max']}): " + ", ".join(parts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("out")
    s = sub.add_parser("study")
    s.add_argument("results")
    s.add_argument("--original", default=os.path.join(REPO, "results", "ospool", "gapfill-v1", "original.json"),
                   help="the original runs' numbers (from the session transcript), shown beside today's")
    args = parser.parse_args()
    make(args.out) if args.cmd == "make" else study(args.results, args.original)
