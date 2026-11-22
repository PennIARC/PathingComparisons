"""Overnight suite 3: the real-world factors (docs/real-world-design.md), on the full 40 x 150 field, 4 drones.

    python3 ospool/suite3.py make OUT_DIR [--trajectories 40] [--seeds 5]
    python3 ospool/suite3.py study RESULTS_DIR DESIGN_JSON

M  Morris screening over every real-world factor at once (one-factor-at-a-time trajectories from random starting
   worlds), 4 methods per point, common seeds. Shows which factors change each method's ticks, deadline answer and
   IARC score, and which swing the contest between methods.
D  dose-response: one factor at a time from a realistic baseline, every level, 4 methods, 20 seeds. Shows how much
   each factor costs each method.
Every run records ticks to proof, the answer at 600 / 900 / 1200 ticks and the Mission 10 score (benchmark.run_one).
"""
import argparse
import collections
import glob
import gzip
import json
import math
import os
import random
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from algs import BEST_SETTINGS  # noqa: E402

METHODS = {m: (m, BEST_SETTINGS[m]) for m in ("bous", "inflate", "cuthunt", "prunesweep")}
SENSORS = {  # name -> sensing dict (hit rate, passes, scan speed)
    "cheap": {"hitRate": 1.0, "passesNeeded": 1, "scanSlow": 1},
    "mid": {"hitRate": 0.9, "passesNeeded": 2, "scanSlow": 1},
    "slow": {"hitRate": 0.9, "passesNeeded": 2, "scanSlow": 2},
    "heavy": {"hitRate": 0.9, "passesNeeded": 3, "scanSlow": 2},
}
# factor -> levels; a level is a value, or None for "off". Group prefixes say where the value goes in the world.
FACTORS = {
    "sensor": list(SENSORS),
    "map": ["uniform", "lines", "ramp"],
    "sensing.sight": [1, 2],
    "turn": [0, 3],
    "sensing.restart": [0, 3],
    "disturb.death": [None, "one"],
    "disturb.pause": [None, "some"],
    "disturb.minSep": [1, 2],
    "disturb.wind": [None, "y"],
    "detect.fpRate": [0, 0.002, 0.005],
    "detect.hardRegions": [0, 0.15],
    "detect.hitEdge": [1.0, 0.6],
    "obstacles.kind": ["none", "trees", "clutter", "both"],
    "comms.link": ["ideal", "mild", "bad"],
    "comms.drift": [0, 0.5, 1.0],
    "comms.margin": [0, 1],
    "comms.lanePitch": ["tile", "overlap"],
}
BASELINE = {  # the realistic starting world for the dose-response part
    "sensor": "mid", "map": "uniform", "sensing.sight": 1, "turn": 3, "sensing.restart": 3, "disturb.death": None,
    "disturb.pause": None, "disturb.minSep": 1, "disturb.wind": None, "detect.fpRate": 0.002, "detect.hardRegions": 0,
    "detect.hitEdge": 1.0, "obstacles.kind": "trees", "comms.link": "mild", "comms.drift": 0.5, "comms.margin": 1,
    "comms.lanePitch": "tile",
}


def world(levels, seed):
    """A runner world dict from factor values. Translations from factor levels to the feature groups' keys live here."""
    w = {"rate": 0.0225, "height": 150, "numDrones": 4, "spawn": "adjacent", "cap": 5, "eightWay": False,
         "turn": levels["turn"], "mapKind": levels["map"], **SENSORS[levels["sensor"]]}
    w["sight"] = levels["sensing.sight"]
    w["restart"] = levels["sensing.restart"]
    disturb, detect, obstacles, comms = {}, {}, {}, {}
    if levels["disturb.death"] == "one":
        disturb.update({"deathTime": random.Random(seed).randrange(100, 900), "releaseAfter": 15})
    if levels["disturb.pause"] == "some":
        disturb.update({"pauseRate": 0.002, "pauseLen": 60, "releaseAfter": 15})
    if levels["disturb.minSep"] != 1:
        disturb["minSep"] = levels["disturb.minSep"]
    if levels["disturb.wind"]:
        disturb["wind"] = [levels["disturb.wind"], 1.3]
    if levels["detect.fpRate"]:
        detect["fpRate"] = levels["detect.fpRate"]
    if levels["detect.hardRegions"]:
        detect["hardRegions"] = levels["detect.hardRegions"]
    if levels["detect.hitEdge"] != 1.0:
        detect["hitEdge"] = levels["detect.hitEdge"]
    if levels["obstacles.kind"] != "none":
        obstacles["kind"] = levels["obstacles.kind"]
    link = {"ideal": {}, "mild": {"period": 3, "latency": 1, "loss": 0.2}, "bad": {"period": 10, "latency": 3, "loss": 0.3}}
    comms.update(link[levels["comms.link"]])
    if levels["comms.drift"]:
        comms["drift"] = levels["comms.drift"]
    if levels["comms.margin"]:
        comms["margin"] = levels["comms.margin"]
    if levels["comms.lanePitch"] != "tile":
        comms["lanePitch"] = levels["comms.lanePitch"]
    for name, group in (("disturb", disturb), ("detect", detect), ("obstacles", obstacles), ("comms", comms)):
        if group:
            w[name] = group
    return w


def make(outDir, trajectories=40, seedsM=5, seedsD=20, rngSeed=21):
    rng = random.Random(rngSeed)
    names = list(FACTORS)
    tasks, points, steps = [], [], []

    def add(part, levels, seeds, seed0, **extra):
        for s in range(seeds):
            seed = seed0 + s
            w = world(levels, seed)
            for method, (alg, settings) in METHODS.items():
                tasks.append({"part": part, "method": method, "alg": alg, "seed": seed, "world": w, "settings": settings, **extra})

    for t in range(trajectories):
        current = {k: rng.randrange(len(v)) for k, v in FACTORS.items()}
        points.append(dict(current))
        add("M", {k: FACTORS[k][i] for k, i in current.items()}, seedsM, 5000 + 100 * t, point=len(points) - 1)
        for name in rng.sample(names, len(names)):
            old = current[name]
            current[name] = rng.choice([i for i in range(len(FACTORS[name])) if i != old])
            points.append(dict(current))
            add("M", {k: FACTORS[k][i] for k, i in current.items()}, seedsM, 5000 + 100 * t, point=len(points) - 1)
            steps.append({"factor": name, "from": len(points) - 2, "to": len(points) - 1, "delta": current[name] - old})
    for name, levels in FACTORS.items():
        for value in levels:
            add("D", {**BASELINE, name: value}, seedsD, 7000, factor=name, level=str(value))
    for i, task in enumerate(tasks):
        task["id"] = i
    rng.shuffle(tasks)
    os.makedirs(outDir, exist_ok=True)
    with gzip.open(os.path.join(outDir, "tasks.jsonl.gz"), "wt") as f:
        for task in tasks:
            f.write(json.dumps(task) + "\n")
    json.dump({"factors": FACTORS, "baseline": BASELINE, "points": points, "steps": steps, "methods": list(METHODS)},
              open(os.path.join(outDir, "design.json"), "w"))
    counts = collections.Counter(t["part"] for t in tasks)
    print(f"{len(tasks)} runs: " + ", ".join(f"{p} {n}" for p, n in sorted(counts.items())))


def outputs(r):
    """Per-run outputs studied: log ticks to proof, the IARC score at the 1200-tick deadline, and missed mines."""
    d = r.get("deadlines", {}).get("1200", {})
    return {"log ticks": math.log(r["ticks"]), "score@1200": d.get("score", 0.0), "missed@1200": d.get("missed", 0),
            "proven@1200": float(bool(d.get("proven")))}


def study(resultsDir, designPath):
    design = json.load(open(designPath))
    methods = design["methods"]
    rows = []
    for path in glob.glob(os.path.join(resultsDir, "**", "results*.jsonl"), recursive=True):
        rows += [json.loads(line) for line in open(path)]
    ok = [r for r in rows if "ticks" in r and "deadlines" in r]
    print(f"runs read: {len(rows)}, usable: {len(ok)}, hung or failed: {sum(bool(r.get('problems')) for r in rows)}")
    # D: dose-response per factor level
    d = collections.defaultdict(list)
    for r in ok:
        if r["part"] == "D":
            d[(r["factor"], r["level"], r["method"])].append(r)
    print("\n== D: one factor at a time from the realistic baseline: mean IARC score@1200 (proven share) per method")
    for name in design["factors"]:
        for level in map(str, design["factors"][name]):
            cells = []
            for m in methods:
                rs = d.get((name, level, m), [])
                if rs:
                    o = [outputs(r) for r in rs]
                    cells.append(f"{m[:6]} {statistics.mean(x['score@1200'] for x in o):6.1f} ({statistics.mean(x['proven@1200'] for x in o):.0%})")
            print(f"  {name:20} {level:8} " + "  ".join(cells))
    # M: Morris effects, paired by seed
    byPoint = collections.defaultdict(dict)
    for r in ok:
        if r["part"] == "M":
            byPoint[(r["point"], r["method"])][r["seed"]] = outputs(r)
    eff = collections.defaultdict(lambda: collections.defaultdict(list))
    for st in design["steps"]:
        for m in methods:
            a, b = byPoint.get((st["from"], m), {}), byPoint.get((st["to"], m), {})
            common = set(a) & set(b)
            if not common:
                continue
            for key in ("log ticks", "score@1200"):
                eff[(m, key)][st["factor"]].append(statistics.mean(b[s][key] - a[s][key] for s in common))
    for (m, key), fs in sorted(eff.items()):
        top = sorted(fs.items(), key=lambda kv: -statistics.mean(abs(e) for e in kv[1]))[:8]
        print(f"\n== M: {m} {key}: top factors by mu* (mu signed)")
        for name, es in top:
            print(f"  {name:20} mu* {statistics.mean(abs(e) for e in es):8.3f}  mu {statistics.mean(es):+8.3f}  n {len(es)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("out")
    m.add_argument("--trajectories", type=int, default=40)
    m.add_argument("--seeds", type=int, default=5)
    s = sub.add_parser("study")
    s.add_argument("results")
    s.add_argument("design")
    args = parser.parse_args()
    if args.cmd == "make":
        make(args.out, args.trajectories, args.seeds)
    else:
        study(args.results, args.design)
