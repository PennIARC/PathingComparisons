"""Benchmarks algorithms across map kinds, map settings and sensing models, from a JSON spec.

    caffeinate -i taskpolicy -b .venv/bin/python3 map_sweep.py results/rounds/round1.spec.json results/rounds/round1.json

The spec:
    {"seeds": 10, "height": 75,
     "maps":    {name: {"kind": "uniform" | "ramp" | "lines", "rate": 0.0225, "params": {MAP_PARAMS overrides}}},
     "algs":    {name: {"alg": "inflate", "settings": {Inflate.SETTINGS values}}},
     "sensing": {name: {Sim.SENSING overrides}}}

Every (map, alg, sensing, seed) is one run. Worker processes run at background
priority (macOS taskpolicy -b, so on the efficiency cores) and niced. The output
holds every run's result; print_summary() shows mean ticks per map and algorithm.
"""
import json
import os
import statistics
import subprocess
import sys
import time
import multiprocessing

from benchmark import run_one


def quiet():
    """Pool initializer: background priority (efficiency cores on Apple silicon), niced."""
    os.nice(10)
    subprocess.run(["taskpolicy", "-b", "-p", str(os.getpid())], check=False, capture_output=True)


def job(args):
    spec, mapName, algName, sensName, seed = args
    m, a = spec["maps"][mapName], spec["algs"][algName]
    result = run_one(a["alg"], m.get("rate", 0.0225), seed, settings=a.get("settings"), sensing=spec["sensing"][sensName],
                     mapKind=m["kind"], mapParams=m.get("params"), height=spec.get("height", 75))
    result.pop("problems_detail", None)
    return mapName, algName, sensName, result


def print_summary(data):
    spec, runs = data["spec"], data["runs"]
    groups = {}
    for r in runs:
        groups.setdefault((r["sensing"], r["map"], r["alg"]), []).append(r)
    algs = list(spec["algs"])
    for sens in spec["sensing"]:
        print(f"\n== sensing {sens}: mean ticks (* = runs with problems, ! = overclaimed widths)")
        print(f"{'map':24}" + "".join(f"{a[:11]:>12}" for a in algs))
        for m in spec["maps"]:
            cells = []
            for a in algs:
                rs = groups.get((sens, m, a), [])
                done = [r for r in rs if "width" in r]
                if not done:
                    cells.append("-")
                    continue
                mark = ("*" if any(r["problems"] for r in rs) else "") + ("!" if any(r["trueWidth"] < r["width"] for r in done) else "")
                cells.append(f"{statistics.mean(r['ticks'] for r in done):.0f}{mark}")
            print(f"{m:24}" + "".join(f"{c:>12}" for c in cells))


if __name__ == "__main__":
    specPath, outPath = sys.argv[1], sys.argv[2]
    workers = int(sys.argv[3]) if len(sys.argv) > 3 else 6
    spec = json.load(open(specPath))
    jobs = [(spec, m, a, s, seed) for s in spec["sensing"] for m in spec["maps"] for a in spec["algs"] for seed in range(spec["seeds"])]
    started, every, runs = time.time(), max(1, len(jobs) // 100), []
    print(f"{len(jobs)} runs on {workers} workers", flush=True)
    with multiprocessing.Pool(workers, initializer=quiet) as pool:
        for n, (m, a, s, result) in enumerate(pool.imap_unordered(job, jobs, chunksize=2), 1):
            runs.append({"map": m, "alg": a, "sensing": s, **result})
            if n % every == 0 or n == len(jobs):
                print(f"{n}/{len(jobs)} runs | {time.time() - started:.0f}s elapsed", flush=True)
    data = {"spec": spec, "runs": runs, "seconds": time.time() - started}
    os.makedirs(os.path.dirname(outPath) or ".", exist_ok=True)
    json.dump(data, open(outPath, "w"))
    print_summary(data)
