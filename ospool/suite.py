"""The overnight suite planned from the Morris screening (btb-morris-v1/v2): three targeted parts, not a blanket grid.

    python3 ospool/suite.py make OUT_DIR      # tasks.jsonl.gz + design.json
    python3 ospool/suite.py study RESULTS_DIR DESIGN_JSON

A  winner map: only the world factors the screening found decisive (passes, scan speed, drones, map kind,
   sight), every combination, 5 methods, 20 seeds. Everything the screening found negligible stays at its
   default. Shows which method wins where, and the diagnostics say why.
B  Inflate's interacting settings: SHARE x LEVEL x SCORE (the settings with the largest Morris sigma; the
   rest are frozen at their best) on 12 scenarios sampled from A's grid, 6 seeds each.
C  prunesweep's settings: FOCUS (incl. the new "auto") x PASSES x GROUP_PENALTY x GAP on the same 12
   scenarios, 6 seeds each.
At ~7 runs per config and scenario, a full factorial of the few settings left is cheaper than racing would be
to coordinate across job rounds, so B and C are run complete.
"""
import argparse
import collections
import glob
import gzip
import itertools
import json
import math
import os
import random
import statistics

INFLATE_BEST = {"SCORE": "travel", "SHARE": "slabs", "SIDE_WEIGHT": 0.5, "SIDE_MODE": "map", "EXPLORE": "all"}
METHODS = {
    "bous": ("bous", {}),
    "sweepband": ("sweepband", INFLATE_BEST),
    "inflate": ("inflate", INFLATE_BEST),
    "prunesweep": ("prunesweep", {"FOCUS": "auto"}),
    "cuthunt": ("cuthunt", {"EXPLORE": "all"}),
}
GRID = {"passesNeeded": [1, 2, 3], "scanSlow": [1, 2, 3], "numDrones": [2, 3, 4, 6], "mapKind": ["uniform", "ramp", "lines"], "sight": [1, 2]}


def world(cell):
    """A full world from a grid cell; the screening's negligible factors at their defaults."""
    w = dict(cell)
    w.update({"rate": 0.0225, "hitRate": 0.9 if cell["passesNeeded"] > 1 else 1.0, "eightWay": False, "spawn": "adjacent",
              "turn": 0, "cap": 5, "height": 75})
    return w


def make(outDir, seedsA=20, seedsBC=6, scenarios=12, rngSeed=7):
    rng = random.Random(rngSeed)
    cells = [dict(zip(GRID, values)) for values in itertools.product(*GRID.values())]
    tasks = []

    def add(part, cell, alg, settings, seeds, **extra):
        for seed in range(seeds):
            tasks.append({"part": part, "cell": cell, "alg": alg, "seed": 1000 + seed, "world": world(cell), "settings": settings, **extra})

    for cell in cells:
        for name, (alg, settings) in METHODS.items():
            add("A", cell, alg, settings, seedsA, method=name)
    chosen = rng.sample(cells, scenarios)
    for i, cell in enumerate(chosen):
        for share, level, score in itertools.product(("greedy", "global", "finish", "slabs", "zones", "blocks", "halves"),
                                                     ("bisect", "top", "bottom"), ("artifact", "travel")):
            s = {**INFLATE_BEST, "SHARE": share, "LEVEL": level, "SCORE": score}
            add("B", cell, "inflate", s, seedsBC, scenario=i, config=f"{share}/{level}/{score}")
        for focus, passes, gp, gap in itertools.product(("none", "path", "auto"), ("band", "all"), (0, 10, 20, 40), (1, 3, 6, 12)):
            if focus == "auto" and cell["passesNeeded"] == 1:
                continue  # "auto" is "none" with one pass
            s = {"FOCUS": focus, "PASSES": passes, "GROUP_PENALTY": gp, "GAP": gap}
            add("C", cell, "prunesweep", s, seedsBC, scenario=i, config=f"{focus}/{passes}/{gp}/{gap}")
    for i, t in enumerate(tasks):
        t["id"] = i
    rng.shuffle(tasks)
    os.makedirs(outDir, exist_ok=True)
    with gzip.open(os.path.join(outDir, "tasks.jsonl.gz"), "wt") as f:
        for t in tasks:
            f.write(json.dumps(t) + "\n")
    json.dump({"grid": GRID, "methods": METHODS, "scenarios": chosen}, open(os.path.join(outDir, "design.json"), "w"), indent=1)
    counts = collections.Counter(t["part"] for t in tasks)
    print(f"{len(tasks)} runs: " + ", ".join(f"{p} {n}" for p, n in sorted(counts.items())))


def study(resultsDir, designPath):
    """Winner map for part A, and the top configs per scenario for B and C."""
    rows = []
    for path in glob.glob(os.path.join(resultsDir, "**", "results*.jsonl"), recursive=True):
        rows += [json.loads(line) for line in open(path)]
    ok = [r for r in rows if "width" in r and not r.get("problems")]
    print(f"runs read: {len(rows)}, failed or with problems: {len(rows) - len(ok)}")
    a = collections.defaultdict(list)
    for r in ok:
        if r["part"] == "A":
            a[(json.dumps(r["cell"], sort_keys=True), r["method"])].append(r["ticks"])
    wins = collections.Counter()
    print("\n== A: winner per world (mean ticks), grouped by passes / scan speed")
    for cellKey in sorted({k for k, _ in a}):
        means = {m: statistics.mean(v) for (c, m), v in a.items() if c == cellKey}
        if not means:
            continue
        best = min(means, key=means.get)
        wins[best] += 1
        cell = json.loads(cellKey)
        print(f"  {cell['passesNeeded']}p {cell['scanSlow']}s {cell['numDrones']}d {cell['mapKind']:7} sight{cell['sight']}  "
              + "  ".join(f"{m[:6]} {means[m]:5.0f}" for m in sorted(means)) + f"   -> {best}")
    print("\nwins:", dict(wins))
    for part in ("B", "C"):
        g = collections.defaultdict(list)
        for r in ok:
            if r["part"] == part:
                g[(r["scenario"], r["config"])].append(math.log(r["ticks"]))
        print(f"\n== {part}: configs ranked by mean log-ticks relative to each scenario's best (0 = best everywhere)")
        best = collections.defaultdict(lambda: math.inf)
        for (s, c), v in g.items():
            best[s] = min(best[s], statistics.mean(v))
        rel = collections.defaultdict(list)
        for (s, c), v in g.items():
            rel[c].append(statistics.mean(v) - best[s])
        for c, v in sorted(rel.items(), key=lambda kv: statistics.mean(kv[1]))[:15]:
            print(f"  {c:28} {statistics.mean(v):.3f}  worst {max(v):.3f}  scenarios {len(v)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("out")
    s = sub.add_parser("study")
    s.add_argument("results")
    s.add_argument("design")
    args = parser.parse_args()
    if args.cmd == "make":
        make(args.out)
    else:
        study(args.results, args.design)
