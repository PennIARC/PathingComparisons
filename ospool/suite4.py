"""Suite 4 (docs/next-plan.md items 2 and 5): every real-world factor at once, and more seeds on the close contests.

    python3 ospool/suite4.py make OUT_DIR [--trajectories 40] [--seedsM 5] [--seedsS 100]
    python3 ospool/suite4.py jobs OUT_DIR            # how many OSPool jobs for ~6 min of work each
    python3 ospool/suite4.py study RESULTS_DIR DESIGN_JSON

M  Morris screening over all real-world factors at once (one-factor-at-a-time trajectories from random worlds,
   common seeds): which factors change each method's IARC score and ticks, and which interact. Needs the
   combination-hang fixes (item 1) merged first.
Q  Inflate / cuthunt queued legs: QUEUE x FALLBACK across comms levels and both sensors (20 seeds).
S  the close contests from btb-suite2-v1 (part H worlds) with 100 seeds per world instead of 50, so differences of
   ~5% become visible, plus turn penalty 3 (part T) at the same depth.
METHODS is filled in after items 3 and 4 merge (the drift fix and Inflate's comms settings join as factors/methods).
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
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from algs import BEST_SETTINGS  # noqa: E402

SEC_PER_RUN = 8.0     # measured on OSPool: btb-suite3-v1 20.0 wall h / 8,282 runs, btb-suite2-v1 36.2 h / 19,118 runs
JOB_SECONDS = 360     # target work per job (overhead is 1-4 min per job, budget 840 s)
METHODS = {m: (m, BEST_SETTINGS[m]) for m in ("bous", "inflate", "cuthunt", "prunesweep")}
# queued legs for limited comms (QUEUE/FALLBACK, docs/next-plan.md item 4): Morris part only, where comms vary
QUEUED = {"inflate-q": ("inflate", {**BEST_SETTINGS["inflate"], "QUEUE": 6, "FALLBACK": 8}),
          "cuthunt-q": ("cuthunt", {**BEST_SETTINGS["cuthunt"], "QUEUE": 4, "FALLBACK": 4})}
COMMS_LEVELS = {"none": {}, "p3": {"period": 3, "loss": 0.2, "latency": 1}, "p5": {"period": 5, "loss": 0.3, "latency": 2},
                "p10": {"period": 10, "loss": 0.3, "latency": 3}, "p20": {"period": 20, "loss": 0.5, "latency": 5}}
Q_GRID = {"QUEUE": [1, 2, 4, 6, 8], "FALLBACK": [0, 4, 8, 12]}
SENSORS = {"cheap": {"hitRate": 1.0, "passesNeeded": 1, "scanSlow": 1}, "2pass": {"hitRate": 0.9, "passesNeeded": 2, "scanSlow": 1},
           "slow": {"hitRate": 0.9, "passesNeeded": 2, "scanSlow": 2}}
FACTORS = {  # factor -> {level name: changes to the world dict}; groups are nested dicts merged per factor
    "sensor": {k: v for k, v in SENSORS.items()},
    "map": {"uniform": {"mapKind": "uniform"}, "lines": {"mapKind": "lines"}, "ramp": {"mapKind": "ramp"}},
    "sight": {"1": {"sight": 1}, "2": {"sight": 2}},
    "turn": {"0": {"turn": 0}, "3": {"turn": 3}},
    "death": {"off": {}, "t250": {"disturb": {"deathTime": 250}}},
    "pause": {"off": {}, "light": {"disturb": {"pauseRate": 0.002, "pauseLen": 30}}},
    "wind": {"off": {}, "+y1.5": {"disturb": {"wind": ["+y", 1.5]}}},
    "fp": {"0": {}, "0.002": {"detect": {"fpRate": 0.002}}, "0.005": {"detect": {"fpRate": 0.005}}},
    "hard": {"0": {}, "0.15": {"detect": {"hardRegions": 0.15}}},
    "edge": {"1": {}, "0.6": {"detect": {"hitEdge": 0.6, "belief": True}}},
    "obstacles": {"none": {}, "trees2": {"obstacles": {"kind": "trees"}}, "both": {"obstacles": {"kind": "both"}}},
    "comms": {"ideal": {}, "p5": {"comms": {"period": 5, "loss": 0.3, "latency": 2}}, "p10": {"comms": {"period": 10, "loss": 0.3, "latency": 3}}},
    # drift: drones steer by believed position (driftSteer belief); "rtk" = faulty RTK spells, "ou" = always-on error;
    # "+m1" = the 1-cell margin fix (the only fix that helped, DECISIONS.md drift section)
    "drift": {"0": {},
              "rtk0.5": {"comms": {"drift": 0.5, "driftMode": "rtk", "driftSteer": "belief"}},
              "rtk1": {"comms": {"drift": 1.0, "driftMode": "rtk", "driftSteer": "belief"}},
              "rtk1+m1": {"comms": {"drift": 1.0, "driftMode": "rtk", "driftSteer": "belief", "margin": 1}},
              "rtk2": {"comms": {"drift": 2.0, "driftMode": "rtk", "driftSteer": "belief"}},
              "rtk2+m1": {"comms": {"drift": 2.0, "driftMode": "rtk", "driftSteer": "belief", "margin": 1}},
              "ou0.5": {"comms": {"drift": 0.5, "driftSteer": "belief"}},
              "ou0.5+m1": {"comms": {"drift": 0.5, "driftSteer": "belief", "margin": 1}},
              "ou1": {"comms": {"drift": 1.0, "driftSteer": "belief"}}},
}
H_GRID = {"passesNeeded": [1, 2, 3], "scanSlow": [1, 2, 3], "mapKind": ["uniform", "ramp", "lines"], "sight": [1, 2]}


def base_world():
    return {"rate": 0.0225, "height": 150, "numDrones": 4, "spawn": "adjacent", "cap": 5, "eightWay": False, "turn": 0, "mapKind": "uniform"}


def world_from(levels):
    w = base_world()
    for factor, level in levels.items():
        for key, value in FACTORS[factor][level].items():
            if isinstance(value, dict):
                w.setdefault(key, {}).update(value)
            else:
                w[key] = value
    return w


def make(outDir, trajectories=40, seedsM=5, seedsS=100, seedsQ=20, rngSeed=41):
    rng = random.Random(rngSeed)
    names = list(FACTORS)
    tasks, points, steps = [], [], []

    def add(part, w, seed, methods=METHODS, **extra):
        for method, (alg, settings) in methods.items():
            tasks.append({"part": part, "method": method, "alg": alg, "seed": seed, "world": w, "settings": settings, **extra})

    for t in range(trajectories):
        current = {k: rng.choice(list(v)) for k, v in FACTORS.items()}
        points.append(dict(current))
        for s in range(seedsM):
            add("M", world_from(current), 9000 + 100 * t + s, {**METHODS, **QUEUED}, point=len(points) - 1)
        for name in rng.sample(names, len(names)):
            old = current[name]
            current[name] = rng.choice([lv for lv in FACTORS[name] if lv != old])
            points.append(dict(current))
            for s in range(seedsM):
                add("M", world_from(current), 9000 + 100 * t + s, {**METHODS, **QUEUED}, point=len(points) - 1)
            steps.append({"factor": name, "from": len(points) - 2, "to": len(points) - 1,
                          "levels": [old, current[name]]})
    for values in itertools.product(*H_GRID.values()):
        cell = dict(zip(H_GRID, values))
        for turn, part in ((0, "S"), (3, "ST")):
            w = {**base_world(), **cell, "turn": turn, "hitRate": 0.9 if cell["passesNeeded"] > 1 else 1.0}
            for s in range(seedsS):
                add(part, w, 2000 + s, cell=cell)
    for alg in ("inflate", "cuthunt"):  # part Q: queued-leg settings across comms levels
        for q, fb in itertools.product(*Q_GRID.values()):
            qs = {f"{alg}-Q{q}F{fb}": (alg, {**BEST_SETTINGS[alg], "QUEUE": q, "FALLBACK": fb})}
            for sensor in ("cheap", "2pass"):
                for level, link in COMMS_LEVELS.items():
                    w = {**base_world(), **SENSORS[sensor], **({"comms": link} if link else {})}
                    for s in range(seedsQ):
                        add("Q", w, 3000 + s, qs, cell={"sensor": sensor, "comms": level, "QUEUE": q, "FALLBACK": fb})
    for i, task in enumerate(tasks):
        task["id"] = i
    rng.shuffle(tasks)
    os.makedirs(outDir, exist_ok=True)
    with gzip.open(os.path.join(outDir, "tasks.jsonl.gz"), "wt") as f:
        for task in tasks:
            f.write(json.dumps(task) + "\n")
    json.dump({"factors": {k: list(v) for k, v in FACTORS.items()}, "points": points, "steps": steps, "methods": list(METHODS), "methodsM": list(METHODS) + list(QUEUED)},
              open(os.path.join(outDir, "design.json"), "w"))
    counts = collections.Counter(t["part"] for t in tasks)
    print(f"{len(tasks)} runs: " + ", ".join(f"{p} {n}" for p, n in sorted(counts.items())))
    print(f"estimated {len(tasks) * SEC_PER_RUN / 3600:.0f} CPU-h; {jobs_for(len(tasks))} jobs of ~{JOB_SECONDS // 60} min")


def jobs_for(runs):
    return max(1, math.ceil(runs * SEC_PER_RUN / JOB_SECONDS))


def study(resultsDir, designPath):
    design = json.load(open(designPath))
    rows = []
    for path in glob.glob(os.path.join(resultsDir, "**", "results*.jsonl"), recursive=True):
        rows += [json.loads(line) for line in open(path)]
    ok = [r for r in rows if "deadlines" in r]
    print(f"runs read: {len(rows)}, usable: {len(ok)}, with problems: {sum(bool(r.get('problems')) for r in rows)}")
    score = lambda r: r["deadlines"]["1200"]["score"]
    byPoint = collections.defaultdict(dict)
    for r in ok:
        if r["part"] == "M":
            byPoint[(r["point"], r["method"])][r["seed"]] = (math.log(r["ticks"]), score(r))
    for m in design.get("methodsM", design["methods"]):
        eff = collections.defaultdict(list)       # oriented: later level in the factor's list minus earlier level
        vsBase = collections.defaultdict(list)    # (factor, level) -> effects of switching from the first level to it
        for st in design["steps"]:
            a, b = byPoint.get((st["from"], m), {}), byPoint.get((st["to"], m), {})
            common = set(a) & set(b)
            if common:
                d = statistics.mean(b[s][1] - a[s][1] for s in common)
                order = design["factors"][st["factor"]]
                lo, hi = (order.index(lv) for lv in st["levels"])
                eff[st["factor"]].append(d if hi > lo else -d)
                if order[0] in st["levels"]:
                    other = st["levels"][1] if st["levels"][0] == order[0] else st["levels"][0]
                    vsBase[(st["factor"], other)].append(d if st["levels"][0] == order[0] else -d)
        tick = collections.defaultdict(list)  # oriented log(ticks to proof) effects: x factor on time to proof
        for st in design["steps"]:
            a, b = byPoint.get((st["from"], m), {}), byPoint.get((st["to"], m), {})
            common = set(a) & set(b)
            if common:
                d = statistics.mean(b[s][0] - a[s][0] for s in common)
                order = design["factors"][st["factor"]]
                lo, hi = (order.index(lv) for lv in st["levels"])
                tick[st["factor"]].append(d if hi > lo else -d)
        print(f"\n== M: {m}: ticks to proof, x factor per step (mean |effect| / oriented mean)")
        print("  " + "  ".join(f"{f} {math.exp(statistics.mean(abs(e) for e in es)):.2f}/{math.exp(statistics.mean(es)):.2f}"
                               for f, es in sorted(tick.items(), key=lambda kv: -statistics.mean(abs(e) for e in kv[1]))))
        print(f"== M: {m}: IARC score@1200 effects by factor (mu* / mu, mu oriented from the first level onwards)")
        for f, es in sorted(eff.items(), key=lambda kv: -statistics.mean(abs(e) for e in kv[1])):
            lv = "  ".join(f"{k[1]} {statistics.mean(v):+.0f}({len(v)})" for k, v in sorted(vsBase.items()) if k[0] == f)
            print(f"  {f:10} mu* {statistics.mean(abs(e) for e in es):7.1f}  mu {statistics.mean(es):+7.1f}  n {len(es)}   vs {design['factors'][f][0]}: {lv}")
    q = collections.defaultdict(list)
    for r in ok:
        if r["part"] == "Q":
            c = r["cell"]
            q[(r["alg"], c["sensor"], c["comms"], c["QUEUE"], c["FALLBACK"])].append(score(r))
    if q:
        print("\n== Q: mean IARC score@1200 by QUEUE x FALLBACK (rows) and comms level (columns)")
        for alg in ("inflate", "cuthunt"):
            for sensor in ("cheap", "2pass"):
                print(f"  {alg} / {sensor}: " + " ".join(f"{lv:>6}" for lv in COMMS_LEVELS))
                for qv, fb in itertools.product(*Q_GRID.values()):
                    vals = [q.get((alg, sensor, lv, qv, fb)) for lv in COMMS_LEVELS]
                    print(f"    Q{qv}F{fb:<3}      " + " ".join(f"{statistics.mean(v):6.0f}" if v else "     -" for v in vals))
    for part in ("S", "ST"):
        g = collections.defaultdict(dict)
        for r in ok:
            if r["part"] == part:
                g[(json.dumps(r["cell"], sort_keys=True), r["method"])][r["seed"]] = r["ticks"]
        cells = sorted({c for c, _ in g})
        wins, ratio = collections.Counter(), collections.defaultdict(list)
        for c in cells:
            have = {m: g.get((c, m), {}) for m in design["methods"]}
            seeds = [s for s in have[design["methods"][0]] if all(s in have[m] for m in design["methods"])]
            if not seeds:
                continue
            for m in design["methods"]:
                ratio[m].append(statistics.mean(have[m][s] / min(have[x][s] for x in design["methods"]) for s in seeds))
            wins[min(design["methods"], key=lambda m: statistics.mean(have[m][s] for s in seeds))] += 1
        print(f"\n== {part}: mean / worst ratio to the per-map best, worlds won")
        for m in design["methods"]:
            if ratio[m]:
                print(f"  {m:12} {statistics.mean(ratio[m]):.3f} / {max(ratio[m]):.2f}  wins {wins[m]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("out")
    m.add_argument("--trajectories", type=int, default=40)
    m.add_argument("--seedsM", type=int, default=5)
    m.add_argument("--seedsS", type=int, default=100)
    m.add_argument("--seedsQ", type=int, default=20)
    s = sub.add_parser("study")
    s.add_argument("results")
    s.add_argument("design")
    args = parser.parse_args()
    if args.cmd == "make":
        make(args.out, args.trajectories, args.seedsM, args.seedsS, args.seedsQ)
    else:
        study(args.results, args.design)
