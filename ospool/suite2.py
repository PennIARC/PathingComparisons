"""Overnight suite 2: hybrids, bad losses and turn cost, always with 4 drones (IARC).

    python3 ospool/suite2.py make OUT_DIR
    python3 ospool/suite2.py study RESULTS_DIR

H  hybrids on the real 40 x 150 field: the 54 worlds (passes x scan speed x map x sight) x 6 methods, 50 seeds.
   prune-near and prune-band bracket prunesweep's COVER switch, so any COST_SWITCH threshold can be scored
   offline from them, and so can a static prunesweep / inflate switch.
T  turn cost: the same worlds and methods at turn penalty 3 (a realistic slow-down-and-turn cost), 20 seeds.
W  bad losses: each method's worst worlds from btb-suite-v1 (40 x 75), 100 seeds, to see the tails.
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
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from algs import BEST_SETTINGS  # noqa: E402

METHODS = {
    "bous": ("bous", {}),
    "inflate": ("inflate", BEST_SETTINGS["inflate"]),
    "cuthunt": ("cuthunt", BEST_SETTINGS["cuthunt"]),
    "prunesweep": ("prunesweep", BEST_SETTINGS["prunesweep"]),
    "prune-band": ("prunesweep", {**BEST_SETTINGS["prunesweep"], "COVER": "band"}),
    "prune-auto": ("prunesweep", {**BEST_SETTINGS["prunesweep"], "COVER": "auto"}),
}
GRID = {"passesNeeded": [1, 2, 3], "scanSlow": [1, 2, 3], "mapKind": ["uniform", "ramp", "lines"], "sight": [1, 2]}
WORST = [  # (passes, scan, map, sight): each method's worst 4-drone worlds in btb-suite-v1
    (3, 3, "lines", 1), (2, 3, "lines", 1), (3, 3, "ramp", 1),     # bous
    (1, 1, "lines", 2), (1, 1, "lines", 1), (1, 1, "ramp", 2),     # inflate
    (1, 1, "uniform", 2), (1, 2, "ramp", 2),                       # cuthunt
    (1, 3, "lines", 1), (3, 3, "lines", 2),                        # prunesweep
]


def world(cell, height, turn=0):
    return {**cell, "rate": 0.0225, "hitRate": 0.9 if cell["passesNeeded"] > 1 else 1.0, "eightWay": False,
            "spawn": "adjacent", "turn": turn, "cap": 5, "height": height, "numDrones": 4}


def make(outDir, rngSeed=11):
    rng = random.Random(rngSeed)
    cells = [dict(zip(GRID, v)) for v in itertools.product(*GRID.values())]
    tasks = []

    def add(part, cell, height, turn, seeds, seed0):
        for name, (alg, settings) in METHODS.items():
            for s in range(seeds):
                tasks.append({"part": part, "cell": cell, "method": name, "alg": alg, "seed": seed0 + s,
                              "world": world(cell, height, turn), "settings": settings})

    for cell in cells:
        add("H", cell, 150, 0, 50, 2000)
        add("T", cell, 150, 3, 20, 2000)
    for p, s, m, sight in WORST:
        add("W", {"passesNeeded": p, "scanSlow": s, "mapKind": m, "sight": sight}, 75, 0, 100, 3000)
    for i, t in enumerate(tasks):
        t["id"] = i
    rng.shuffle(tasks)
    os.makedirs(outDir, exist_ok=True)
    with gzip.open(os.path.join(outDir, "tasks.jsonl.gz"), "wt") as f:
        for t in tasks:
            f.write(json.dumps(t) + "\n")
    json.dump({"grid": GRID, "methods": METHODS, "worst": WORST}, open(os.path.join(outDir, "design.json"), "w"), indent=1)
    counts = collections.Counter(t["part"] for t in tasks)
    print(f"{len(tasks)} runs: " + ", ".join(f"{p} {n}" for p, n in sorted(counts.items())))


def study(resultsDir):
    """Per part: each method's mean ratio to the per-map best, worst world, and the worlds it wins."""
    runs = collections.defaultdict(dict)
    bad = 0
    for path in glob.glob(os.path.join(resultsDir, "**", "results*.jsonl"), recursive=True):
        for line in open(path):
            r = json.loads(line)
            if "width" not in r or r.get("problems"):
                bad += 1
                continue
            runs[(r["part"], json.dumps(r["cell"], sort_keys=True), r["method"])][r["seed"]] = r["ticks"]
    print(f"runs read: {sum(len(v) for v in runs.values())}, failed or with problems: {bad}")
    methods = list(METHODS)
    for part in ("H", "T", "W"):
        cells = sorted({c for p, c, _ in runs if p == part})
        ratio = collections.defaultdict(list)
        wins = collections.Counter()
        for c in cells:
            have = {m: runs.get((part, c, m), {}) for m in methods}
            seeds = [s for s in have["bous"] if all(s in have[m] for m in methods)]
            if not seeds:
                continue
            for m in methods:
                ratio[m].append(statistics.mean(have[m][s] / min(have[x][s] for x in methods) for s in seeds))
            wins[min(methods, key=lambda m: statistics.mean(have[m][s] for s in seeds))] += 1
        print(f"\n== part {part}: {len(cells)} worlds; mean / worst ratio to the per-map best; worlds won")
        for m in methods:
            if ratio[m]:
                print(f"  {m:11} {statistics.mean(ratio[m]):.3f} / {max(ratio[m]):.2f}   wins {wins[m]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("out")
    s = sub.add_parser("study")
    s.add_argument("results")
    args = parser.parse_args()
    make(args.out) if args.cmd == "make" else study(args.results)
