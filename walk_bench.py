"""Early-walking benchmark (walker.py): every planner, mine rate, sensor and seed, each run carrying all person configs.

Results go to results/local/walk_v1.jsonl, one line per sim run; finished runs are skipped on restart.
  python3 walk_bench.py [--workers 4] [--seeds 10]
  python3 walk_bench.py --summary
"""
import argparse
import json
import multiprocessing as mp
import os
import statistics
import time
from collections import defaultdict

OUT = "results/local/walk_v1.jsonl"
ALGS = ("bous", "sweepband", "inflate", "cuthunt", "prunesweep")
RATES = (0.0225, 0.05)
SENSORS = {"hit0.9x1": {"hitRate": 0.9, "passesNeeded": 1}, "hit0.9x2": {"hitRate": 0.9, "passesNeeded": 2}}


def key(t):
    return f"{t['alg']}|{t['rate']}|{t['sensor']}|{t['seed']}"


def run(task):
    from algs import BEST_SETTINGS
    from benchmark import run_one
    from walker import default_configs
    t0 = time.time()
    r = run_one(task["alg"], task["rate"], task["seed"], settings=BEST_SETTINGS[task["alg"]], sensing=SENSORS[task["sensor"]],
                height=150, detect={"belief": True, "prior": task["rate"]}, walk={"configs": default_configs()})
    return {**task, "key": key(task), "ticks": r["ticks"], "problems": r["problems"][:3], "width": r.get("width"),
            "bestWidth": r.get("bestWidth"), "walk": r["walk"], "seconds": round(time.time() - t0, 1)}


def main(args):
    tasks = [{"alg": a, "rate": r, "sensor": s, "seed": seed} for seed in range(args.seeds) for a in ALGS for r in RATES for s in SENSORS]
    done = set()
    if os.path.exists(OUT):
        with open(OUT) as f:
            done = {json.loads(line)["key"] for line in f if line.strip()}
    todo = [t for t in tasks if key(t) not in done]
    print(f"{len(done)} done, {len(todo)} to run on {args.workers} workers", flush=True)
    start = time.time()
    with mp.Pool(args.workers) as pool, open(OUT, "a") as out:
        for n, row in enumerate(pool.imap_unordered(run, todo), 1):
            out.write(json.dumps(row, default=str) + "\n")
            out.flush()
            el = time.time() - start
            print(f"{n}/{len(todo)} runs | {el / 60:.1f}m elapsed | eta {el / n * (len(todo) - n) / 60:.1f}m | "
                  f"{row['key']} {row['ticks']} ticks {row['seconds']}s", flush=True)


def summary():
    rows = [json.loads(line) for line in open(OUT) if line.strip()]
    print(f"{len(rows)} runs; problems in {sum(bool(r['problems']) for r in rows)}")
    agg = defaultdict(lambda: {"ok": 0, "n": 0, "saved": [], "p": []})
    for r in rows:
        for name, p in r["walk"]["people"].items():
            for group in ("all", r["sensor"]):
                a = agg[(group, name)]
                a["n"] += 1
                a["ok"] += p["ok"] and p["arrived"] is not None
                a["p"].append(p["pSuccess"])
                if p["saved"] is not None:
                    a["saved"].append(p["saved"])
    for group in ["all", *SENSORS]:
        print(f"\n== {group}: success %, predicted %, mean ticks saved vs baseline")
        for (g, name), a in sorted(agg.items(), key=lambda kv: kv[0][1]):
            if g == group:
                saved = statistics.mean(a["saved"]) if a["saved"] else float("nan")
                print(f"{name:28} {100 * a['ok'] / a['n']:6.1f} {100 * statistics.mean(a['p']):6.1f} {saved:7.0f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--summary", action="store_true")
    a = ap.parse_args()
    summary() if a.summary else main(a)
