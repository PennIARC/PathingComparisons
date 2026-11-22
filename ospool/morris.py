"""Morris screening over world and algorithm factors: which ones change the result, and how much.

    python3 ospool/morris.py make  OUT_DIR [--version 2] [--trajectories 60] [--seeds 5]   # tasks.jsonl.gz + design.json
    python3 ospool/morris.py study RESULTS_DIR DESIGN_JSON                                  # elementary effects per factor

Morris's method walks random one-factor-at-a-time trajectories through the
factor space. Each step changes one factor and records the change in the
output (an "elementary effect"). Averaged over many trajectories, mu* (mean
absolute effect) ranks how much a factor matters, and sigma (spread of its
effects) shows how much its effect depends on the other factors (interactions
or non-linearity). It needs (factors + 1) x trajectories points, far fewer
than a grid, and every point is a different combination, so nothing is spent
on variants of one bad corner.

Each point runs every algorithm of the design on the same maps (common seeds
per trajectory, which cancels most map-to-map noise inside an effect). An
algorithm only reads the world factors and its own factors, so a step that
changes another algorithm's factor would repeat its runs exactly; those runs
are made once and shared. Outputs studied: log ticks of each algorithm, and
log ratios between algorithms, whose effects say which factors swing a contest.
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

WORLD = {  # name -> levels (ordered, so signed effects mean "going up the list")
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
}
INFLATE = {  # Inflate's settings, also used by sweepband's and cuthunt's Inflate parts
    "SCORE": ["artifact", "travel"],
    "SHARE": ["greedy", "global", "finish", "slabs", "zones", "blocks", "halves"],
    "SIDE_WEIGHT": [None, 0.0, 0.2, 0.5],
    "SIDE_MODE": ["path", "map"],
    "EXPLORE": ["one", "all"],
    "LEVEL": ["bisect", "top", "bottom"],
    "CANDIDATES": [6, 14, 30],
    "LEG_GAP": [3, 6, 12],
}
VERSIONS = {
    1: {"factors": {**WORLD, **INFLATE},
        "algs": {"bous": [], "sweepband": list(INFLATE), "inflate": list(INFLATE)},
        "ratios": [("inflate", "bous"), ("inflate", "sweepband")]},
    2: {"factors": {**WORLD, **{f"inf.{k}": v for k, v in INFLATE.items()},
                    "ps.FOCUS": ["none", "path"], "ps.ASSIGN": ["groups", "rate"], "ps.PASSES": ["band", "all"],
                    "ps.OVERLAP": [True, False], "ps.GROUP_PENALTY": [0, 10, 20, 40], "ps.GAP": [1, 3, 6, 12],
                    "ch.HUNTERS": [0, 1, 2], "ch.CUT_WEIGHT": [0.0, 1.0, 2.0, 4.0], "ch.MAX_MINES": [1, 2, 4]},
        "algs": {"bous": [], "inflate": [f"inf.{k}" for k in INFLATE],
                 "prunesweep": ["ps.FOCUS", "ps.ASSIGN", "ps.PASSES", "ps.OVERLAP", "ps.GROUP_PENALTY", "ps.GAP"],
                 "cuthunt": [f"inf.{k}" for k in INFLATE] + ["ch.HUNTERS", "ch.CUT_WEIGHT", "ch.MAX_MINES"]},
        "ratios": [("inflate", "bous"), ("prunesweep", "bous"), ("prunesweep", "inflate"), ("cuthunt", "inflate")]},
}


def make(outDir, version, trajectories, seedsPer, rngSeed=1):
    cfg = VERSIONS[version]
    factors = cfg["factors"]
    rng = random.Random(rngSeed)
    names = list(factors)
    points, steps = [], []  # steps: (factor, from point, to point, signed level change)
    for t in range(trajectories):
        current = {k: rng.randrange(len(v)) for k, v in factors.items()}
        points.append({"traj": t, "levels": dict(current)})
        for name in rng.sample(names, len(names)):
            old = current[name]
            current[name] = rng.choice([i for i in range(len(factors[name])) if i != old])
            points.append({"traj": t, "levels": dict(current)})
            steps.append({"traj": t, "factor": name, "from": len(points) - 2, "to": len(points) - 1, "delta": current[name] - old})
    unique = {}  # task key -> task
    for i, p in enumerate(points):
        values = {k: factors[k][lvl] for k, lvl in p["levels"].items()}
        p["values"] = values
        world = {k: values[k] for k in WORLD}
        p["keys"] = {}
        for alg, own in cfg["algs"].items():
            settings = {k.split(".")[-1]: values[k] for k in own}
            p["keys"][alg] = []
            for s in range(seedsPer):
                seed = p["traj"] * 100 + s
                key = json.dumps([alg, seed, world, settings], sort_keys=True)
                if key not in unique:
                    unique[key] = {"id": len(unique), "alg": alg, "seed": seed, "world": world, "settings": settings}
                p["keys"][alg].append(unique[key]["id"])  # points refer to their runs by task id
    tasks = list(unique.values())
    rng.shuffle(tasks)  # so every job gets a fair mix of cheap and expensive runs
    os.makedirs(outDir, exist_ok=True)
    with gzip.open(os.path.join(outDir, "tasks.jsonl.gz"), "wt") as f:
        for task in tasks:
            f.write(json.dumps(task) + "\n")
    json.dump({"version": version, "factors": factors, "algs": list(cfg["algs"]), "ratios": cfg["ratios"], "points": points,
               "steps": steps, "seeds": seedsPer}, open(os.path.join(outDir, "design.json"), "w"))
    slots = len(points) * len(cfg["algs"]) * seedsPer
    print(f"{len(points)} points, {len(steps)} steps, {len(tasks)} unique runs ({slots} before sharing)")


def study(resultsDir, designPath):
    """Prints mu*, mu and sigma for every output and factor. Effects are paired by seed: a step's two points are
    compared only on the seeds (maps) both have, so partial results can be studied and map noise cancels."""
    design = json.load(open(designPath))
    algs = design.get("algs", ["bous", "sweepband", "inflate"])
    ratios = design.get("ratios", [("inflate", "bous"), ("inflate", "sweepband")])
    byId, byPoint = {}, {}  # v2: task id -> result; v1: (point, alg, seed) -> result
    bad = 0
    for path in glob.glob(os.path.join(resultsDir, "**", "results*.jsonl"), recursive=True):
        for line in open(path):
            r = json.loads(line)
            if "width" not in r or r.get("problems"):
                bad += 1
                continue
            t = r.get("droneTicks", {})
            r["_blind"] = (t.get("travel", 0) if t.get("scan", 0) or t.get("charge", 0) else 0) / (sum(t.values()) or 1)
            r["_wasted"] = r.get("wastedReads", 0) / max(1, r.get("reads", 0))
            if "keys" in design["points"][0]:
                byId[r["id"]] = r
            else:
                byPoint[(r["point"], r["alg"], r["seed"])] = r
    print(f"runs read: {len(byId) + len(byPoint)}, failed or with problems: {bad}")

    def runs(i, alg):
        """{seed index: result} for one point and algorithm."""
        p = design["points"][i]
        if "keys" in p:
            return {s: byId[k] for s, k in enumerate(p["keys"][alg]) if k in byId}
        base = p["traj"] * 100
        return {s: byPoint[(i, alg, base + s)] for s in range(design["seeds"]) if (i, alg, base + s) in byPoint}

    def outputs(i):
        """{output name: {seed index: value}} for one point."""
        rs = {a: runs(i, a) for a in algs}
        out = {}
        for a in algs:
            out[f"log {a}"] = {s: math.log(r["ticks"]) for s, r in rs[a].items()}
            out[f"blind travel {a}"] = {s: r["_blind"] for s, r in rs[a].items()}
            out[f"wasted reads {a}"] = {s: r["_wasted"] for s, r in rs[a].items()}
        for a, b in ratios:
            out[f"{a}/{b}"] = {s: math.log(rs[a][s]["ticks"]) - math.log(rs[b][s]["ticks"]) for s in rs[a] if s in rs[b]}
        return out

    cache = {}
    effects = collections.defaultdict(lambda: collections.defaultdict(list))
    for st in design["steps"]:
        for i in (st["from"], st["to"]):
            if i not in cache:
                cache[i] = outputs(i)
        a, b = cache[st["from"]], cache[st["to"]]
        scale = st["delta"] / (len(design["factors"][st["factor"]]) - 1)
        for key in a:
            common = set(a[key]) & set(b[key])
            if common:
                diff = statistics.mean(b[key][s] - a[key][s] for s in common)
                effects[key][st["factor"]].append(diff / scale)
    for key in effects:
        unit = "share of drone-ticks / readings" if key.startswith(("blind", "wasted")) else "log units: 0.1 is about 10%"
        print(f"\n== {key}: mu* (mean |effect|, {unit}), mu (signed: + means higher levels raise it), sigma")
        rows = sorted(effects[key].items(), key=lambda kv: -statistics.mean(abs(e) for e in kv[1]))
        for name, es in rows:
            mustar = statistics.mean(abs(e) for e in es)
            if mustar < 1e-9:
                continue  # a factor this output never reads
            print(f"  {name:18} mu* {mustar:6.3f}  mu {statistics.mean(es):+6.3f}  sigma {statistics.pstdev(es):6.3f}  n {len(es)}")
    return effects


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("out")
    m.add_argument("--version", type=int, default=2)
    m.add_argument("--trajectories", type=int, default=60)
    m.add_argument("--seeds", type=int, default=5)
    s = sub.add_parser("study")
    s.add_argument("results")
    s.add_argument("design")
    args = parser.parse_args()
    if args.cmd == "make":
        make(args.out, args.version, args.trajectories, args.seeds)
    else:
        study(args.results, args.design)
