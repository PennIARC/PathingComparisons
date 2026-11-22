"""Morris screening over world and algorithm factors: which ones change the result, and how much.

    python3 ospool/morris.py make  OUT_DIR [--trajectories 60] [--seeds 5]   # writes tasks.jsonl and design.json
    python3 ospool/morris.py study RESULTS_DIR DESIGN_JSON                   # elementary effects per factor

Morris's method walks random one-factor-at-a-time trajectories through the
factor space. Each step changes one factor and records the change in the
output (an "elementary effect"). Averaged over many trajectories, mu* (mean
absolute effect) ranks how much a factor matters, and sigma (spread of its
effects) shows how much its effect depends on the other factors (interactions
or non-linearity). It needs (factors + 1) x trajectories points, far fewer
than a grid, and every point is a different combination, so nothing is spent
on variants of one bad corner.

Each point runs bous, sweepband and inflate on the same maps (common seeds per
trajectory, which cancels most map-to-map noise inside an effect). Outputs
studied: log ticks of each algorithm, and log(inflate / bous) and
log(inflate / sweepband), whose effects say which factors swing the contest.
"""
import argparse
import collections
import glob
import json
import math
import os
import random
import statistics

FACTORS = {  # name -> levels (ordered, so signed effects mean "going up the list")
    # the world
    "rate": [0.01, 0.0225, 0.035, 0.05],
    "mapKind": ["uniform", "ramp", "lines"],
    "hitRate": [1.0, 0.9, 0.8, 0.7],
    "passesNeeded": [1, 2, 3],
    "scanSlow": [1, 2, 3],
    "eightWay": [False, True],
    "sight": [1, 2],
    "numDrones": [2, 3, 4, 6],
    "spawn": ["adjacent", "spread"],
    "turn": [0, 1, 2],
    "cap": [3, 5, 8],
    "height": [75, 150],
    # Inflate (also sweepband's second phase)
    "SCORE": ["artifact", "travel"],
    "SHARE": ["greedy", "global", "finish", "slabs", "zones", "blocks", "halves"],
    "SIDE_WEIGHT": [None, 0.0, 0.2, 0.5],
    "SIDE_MODE": ["path", "map"],
    "EXPLORE": ["one", "all"],
    "LEVEL": ["bisect", "top", "bottom"],
    "CANDIDATES": [6, 14, 30],
    "LEG_GAP": [3, 6, 12],
}
WORLD = ("rate", "mapKind", "hitRate", "passesNeeded", "scanSlow", "eightWay", "sight", "numDrones", "spawn", "turn", "cap", "height")
ALGS = ("bous", "sweepband", "inflate")


def tasks_for(point, pointId, seeds):
    """The runs of one design point: every algorithm on every seed. bous ignores the Inflate factors."""
    world = {k: point[k] for k in WORLD}
    settings = {k: v for k, v in point.items() if k not in WORLD}
    out = []
    for alg in ALGS:
        for seed in seeds:
            out.append({"point": pointId, "alg": alg, "seed": seed, "world": world, "settings": settings if alg != "bous" else {}})
    return out


def make(outDir, trajectories, seedsPer, rngSeed=1):
    rng = random.Random(rngSeed)
    names = list(FACTORS)
    points, steps = [], []  # steps: (trajectory, factor, from point, to point, signed level change)
    for t in range(trajectories):
        current = {k: rng.randrange(len(v)) for k, v in FACTORS.items()}
        points.append({"traj": t, "levels": dict(current)})
        for name in rng.sample(names, len(names)):
            old = current[name]
            current[name] = rng.choice([i for i in range(len(FACTORS[name])) if i != old])
            points.append({"traj": t, "levels": dict(current)})
            steps.append({"traj": t, "factor": name, "from": len(points) - 2, "to": len(points) - 1, "delta": current[name] - old})
    tasks = []
    for i, p in enumerate(points):
        values = {k: FACTORS[k][lvl] for k, lvl in p["levels"].items()}
        p["values"] = values
        seeds = [p["traj"] * 100 + s for s in range(seedsPer)]
        tasks += tasks_for(values, i, seeds)
    for i, task in enumerate(tasks):
        task["id"] = i
    rng.shuffle(tasks)  # so every job gets a fair mix of cheap and expensive runs
    os.makedirs(outDir, exist_ok=True)
    with open(os.path.join(outDir, "tasks.jsonl"), "w") as f:
        for task in tasks:
            f.write(json.dumps(task) + "\n")
    json.dump({"factors": FACTORS, "points": points, "steps": steps, "seeds": seedsPer}, open(os.path.join(outDir, "design.json"), "w"))
    print(f"{len(points)} points, {len(steps)} steps, {len(tasks)} runs")


def study(resultsDir, designPath):
    design = json.load(open(designPath))
    runs = collections.defaultdict(list)  # (point, alg) -> ticks
    bad = 0
    for path in glob.glob(os.path.join(resultsDir, "**", "results*.jsonl"), recursive=True):
        for line in open(path):
            r = json.loads(line)
            if "width" not in r or r.get("problems"):
                bad += 1
                continue
            runs[(r["point"], r["alg"])].append(r["ticks"])
    print(f"runs read: {sum(len(v) for v in runs.values())}, failed or with problems: {bad}")

    def output(point):
        m = {a: math.log(statistics.mean(runs[(point, a)])) for a in ALGS if runs.get((point, a))}
        if len(m) < len(ALGS):
            return None
        return {"log bous": m["bous"], "log sweepband": m["sweepband"], "log inflate": m["inflate"],
                "inflate/bous": m["inflate"] - m["bous"], "inflate/sweepband": m["inflate"] - m["sweepband"]}

    outs = {i: output(i) for i in range(len(design["points"]))}
    effects = collections.defaultdict(lambda: collections.defaultdict(list))
    for s in design["steps"]:
        a, b = outs.get(s["from"]), outs.get(s["to"])
        if a and b:
            for key in a:
                effects[key][s["factor"]].append((b[key] - a[key]) / (s["delta"] / (len(design["factors"][s["factor"]]) - 1)))
    for key in effects:
        print(f"\n== {key}: mu* (mean |effect|, log units: 0.1 is about 10%), mu (signed: + means higher levels raise it), sigma")
        rows = sorted(effects[key].items(), key=lambda kv: -statistics.mean(abs(e) for e in kv[1]))
        for name, es in rows:
            print(f"  {name:13} mu* {statistics.mean(abs(e) for e in es):6.3f}  mu {statistics.mean(es):+6.3f}  "
                  f"sigma {statistics.pstdev(es):6.3f}  n {len(es)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("out")
    m.add_argument("--trajectories", type=int, default=60)
    m.add_argument("--seeds", type=int, default=5)
    s = sub.add_parser("study")
    s.add_argument("results")
    s.add_argument("design")
    args = parser.parse_args()
    if args.cmd == "make":
        make(args.out, args.trajectories, args.seeds)
    else:
        study(args.results, args.design)
