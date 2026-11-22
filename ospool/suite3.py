"""Overnight suite 3: the real-world factors (docs/real-world-design.md), one at a time, on the full 40 x 150 field.

    python3 ospool/suite3.py make OUT_DIR [--seeds 20]
    python3 ospool/suite3.py study RESULTS_DIR

Dose-response: from two baselines (a cheap sensor: 1 pass; a 2-pass sensor at 90% hits), each real-world
setting is applied on its own at several levels, for 4 methods x 20 seeds, 4 drones. Single settings only:
each was hang-tested on its own by the group that built it, while combinations of groups aren't cleared yet
(the all-at-once Morris screening waits for that). Every run records ticks to proof, the answer at 600 / 900 /
1200 ticks and the 2027 Mission 10 score (benchmark.run_one).
"""
import argparse
import collections
import glob
import gzip
import json
import os
import random
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from algs import BEST_SETTINGS  # noqa: E402

METHODS = {m: (m, BEST_SETTINGS[m]) for m in ("bous", "inflate", "cuthunt", "prunesweep")}
BASES = {
    "cheap": {"hitRate": 1.0, "passesNeeded": 1, "scanSlow": 1},
    "2pass": {"hitRate": 0.9, "passesNeeded": 2, "scanSlow": 1},
}
# (factor, level) -> changes to the world dict. Sensing keys go at the top level; groups are nested dicts.
DOSES = {
    ("baseline", "-"): {},
    # sensor and field
    ("scanSlow", "2"): {"scanSlow": 2},
    ("sight", "2"): {"sight": 2},
    ("map", "lines"): {"mapKind": "lines"},
    ("map", "ramp"): {"mapKind": "ramp"},
    ("rate", "0.05"): {"rate": 0.05},
    # addition 5: turning as slowing down and speeding up
    ("turn", "1"): {"turn": 1}, ("turn", "3"): {"turn": 3}, ("turn", "5"): {"turn": 5},
    ("restart", "3"): {"restart": 3}, ("turn+restart", "3"): {"turn": 3, "restart": 3},
    # addition 2 (+8): robustness
    ("death", "t100"): {"disturb": {"deathTime": 100}}, ("death", "t250"): {"disturb": {"deathTime": 250}},
    ("death", "t400"): {"disturb": {"deathTime": 400}}, ("death", "rate.001"): {"disturb": {"deathRate": 0.001}},
    ("pause", "light"): {"disturb": {"pauseRate": 0.002, "pauseLen": 30}},
    ("pause", "heavy"): {"disturb": {"pauseRate": 0.005, "pauseLen": 60}},
    ("pause", "heavy,release5"): {"disturb": {"pauseRate": 0.005, "pauseLen": 60, "releaseAfter": 5}},
    ("pause", "heavy,release30"): {"disturb": {"pauseRate": 0.005, "pauseLen": 60, "releaseAfter": 30}},
    ("minSep", "2"): {"disturb": {"minSep": 2}}, ("minSep", "3"): {"disturb": {"minSep": 3}},
    ("stagger", "10"): {"disturb": {"launchStagger": 10}}, ("stagger", "30"): {"disturb": {"launchStagger": 30}},
    ("wind", "+y1.5"): {"disturb": {"wind": ["+y", 1.5]}}, ("wind", "+y2"): {"disturb": {"wind": ["+y", 2.0]}},
    ("wind", "+x1.5"): {"disturb": {"wind": ["+x", 1.5]}},
    # addition 3 (+8): detection
    ("fp", "0.001"): {"detect": {"fpRate": 0.001}}, ("fp", "0.002"): {"detect": {"fpRate": 0.002}},
    ("fp", "0.005"): {"detect": {"fpRate": 0.005}}, ("fp", "0.002,mineP.97"): {"detect": {"fpRate": 0.002, "mineP": 0.97}},
    ("hard", "fp.002+0.15"): {"detect": {"fpRate": 0.002, "hardRegions": 0.15}},
    ("hard", "fp.005+0.15"): {"detect": {"fpRate": 0.005, "hardRegions": 0.15}},
    ("edge", "0.6+belief"): {"detect": {"hitEdge": 0.6, "belief": True}},
    ("edge", "realistic"): {"detect": {"hitEdge": 0.6, "fpRate": 0.002, "hardRegions": 0.15}},
    ("altitude", "low"): {"detect": {"altitude": "low", "fpRate": 0.002}},
    ("altitude", "mid"): {"detect": {"altitude": "mid", "fpRate": 0.002}},
    ("altitude", "high"): {"detect": {"altitude": "high", "fpRate": 0.002}},
    # addition 4: obstacles
    ("obstacles", "trees2"): {"obstacles": {"kind": "trees", "trees": 2}},
    ("obstacles", "trees4"): {"obstacles": {"kind": "trees", "trees": 4}},
    ("obstacles", "clutter.03"): {"obstacles": {"kind": "clutter", "rate": 0.03}},
    ("obstacles", "clutter.06"): {"obstacles": {"kind": "clutter", "rate": 0.06}},
    ("obstacles", "both"): {"obstacles": {"kind": "both"}},
    # addition 7: communication
    ("comms", "p3"): {"comms": {"period": 3, "loss": 0.2, "latency": 1}},
    ("comms", "p5"): {"comms": {"period": 5, "loss": 0.3, "latency": 2}},
    ("comms", "p10"): {"comms": {"period": 10, "loss": 0.3, "latency": 3}},
    ("comms", "p20"): {"comms": {"period": 20, "loss": 0.5, "latency": 5}},
    # addition 6: drift and its fixes
    ("drift", "0.5"): {"comms": {"drift": 0.5}}, ("drift", "1.0"): {"comms": {"drift": 1.0}},
    ("drift", "2.0"): {"comms": {"drift": 2.0}},
    ("drift", "1.0+margin1"): {"comms": {"drift": 1.0, "margin": 1}},
    ("drift", "2.0+margin2"): {"comms": {"drift": 2.0, "margin": 2}},
    ("drift", "0.5+overlap"): {"comms": {"drift": 0.5, "lanePitch": "overlap"}},
}


def world(base, change):
    w = {"rate": 0.0225, "height": 150, "numDrones": 4, "spawn": "adjacent", "cap": 5, "eightWay": False, "turn": 0,
         "mapKind": "uniform", **BASES[base]}
    w.update(change)
    return w


def make(outDir, seeds=20, rngSeed=31):
    rng = random.Random(rngSeed)
    tasks = []
    for base in BASES:
        for (factor, level), change in DOSES.items():
            w = world(base, change)
            for s in range(seeds):
                for method, (alg, settings) in METHODS.items():
                    tasks.append({"part": "D", "base": base, "factor": factor, "level": level, "method": method, "alg": alg,
                                  "seed": 8000 + s, "world": w, "settings": settings})
    for i, t in enumerate(tasks):
        t["id"] = i
    rng.shuffle(tasks)
    os.makedirs(outDir, exist_ok=True)
    with gzip.open(os.path.join(outDir, "tasks.jsonl.gz"), "wt") as f:
        for t in tasks:
            f.write(json.dumps(t) + "\n")
    json.dump({"bases": BASES, "doses": [list(k) for k in DOSES], "methods": list(METHODS)},
              open(os.path.join(outDir, "design.json"), "w"), indent=1)
    print(f"{len(tasks)} runs ({len(DOSES)} doses x {len(BASES)} bases x {len(METHODS)} methods x {seeds} seeds)")


def study(resultsDir):
    g = collections.defaultdict(list)
    rows = []
    for path in glob.glob(os.path.join(resultsDir, "**", "results*.jsonl"), recursive=True):
        rows += [json.loads(line) for line in open(path)]
    for r in rows:
        if "deadlines" in r:
            g[(r["base"], r["factor"], r["level"], r["method"])].append(r)
    print(f"runs read: {len(rows)}, hung or failed: {sum(bool(r.get('problems')) for r in rows)}")
    methods = list(METHODS)
    for base in BASES:
        print(f"\n== base {base}: mean ticks | IARC score at 1200 ticks (share proven by then) | missed mines")
        for factor, level in DOSES:
            cells = []
            for m in methods:
                rs = g.get((base, factor, level, m), [])
                if not rs:
                    cells.append(f"{m[:5]:5} -")
                    continue
                d = [r["deadlines"]["1200"] for r in rs]
                cells.append(f"{m[:5]:5} {statistics.mean(r['ticks'] for r in rs):5.0f} | {statistics.mean(x['score'] for x in d):5.0f}"
                             f" ({statistics.mean(bool(x['proven']) for x in d):.0%}) {sum(x['missed'] for x in d)}")
            print(f"  {factor:12} {level:16} " + "   ".join(cells))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("out")
    m.add_argument("--seeds", type=int, default=20)
    s = sub.add_parser("study")
    s.add_argument("results")
    args = parser.parse_args()
    make(args.out, args.seeds) if args.cmd == "make" else study(args.results)
