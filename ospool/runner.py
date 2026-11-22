"""Runs one slice of a tasks.jsonl file and writes one JSON line per run (used as the OSPool job script, and locally).

    python3 runner.py TASKS_JSONL JOB_INDEX JOBS [--out outputs] [--budget 840]

Job JOB_INDEX of JOBS takes every JOBS-th task starting at JOB_INDEX. A task is
{"id", "alg", "seed", "world": {...}, "settings": {...}, ...}; whatever else is
in it is copied into the result. The job stops starting new runs after
--budget seconds (default 14 min, under the 18 min mark where one OSPool site
was seen killing jobs) and records the ids it skipped, so they can be rerun.
"""
import argparse
import gzip
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from benchmark import run_one  # noqa: E402

SENSING_KEYS = ("hitRate", "passesNeeded", "scanSlow", "eightWay", "sight", "restart")


def run_task(task):
    w = task["world"]
    sensing = {k: w[k] for k in SENSING_KEYS if k in w}
    mapKind = w.get("mapKind", "uniform")
    result = run_one(task["alg"], w.get("rate", 0.0225), task["seed"], turnPenalty=w.get("turn", 0), maxClearance=w.get("cap", 5),
                     settings=task.get("settings") or None, sensing=sensing, mapKind=mapKind, mapParams=w.get("mapParams"),
                     height=w.get("height", 75), numDrones=w.get("numDrones", 4), spawn=w.get("spawn", "adjacent"),
                     **{g: w[g] for g in ("disturb", "detect", "obstacles", "comms") if w.get(g)})
    return {**{k: v for k, v in task.items() if k not in ("world", "settings")}, **result}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tasks")
    parser.add_argument("index", type=int)
    parser.add_argument("jobs", type=int)
    parser.add_argument("--out", default="outputs")
    parser.add_argument("--budget", type=float, default=840)
    args = parser.parse_args()
    opener = gzip.open if args.tasks.endswith(".gz") else open
    tasks = [json.loads(line) for i, line in enumerate(opener(args.tasks, "rt")) if i % args.jobs == args.index]
    os.makedirs(args.out, exist_ok=True)
    started = time.time()
    skipped = []
    with open(os.path.join(args.out, f"results_{args.index}.jsonl"), "w") as f:
        for n, task in enumerate(tasks, 1):
            if time.time() - started > args.budget:
                skipped = [t["id"] for t in tasks[n - 1:]]
                break
            t0 = time.time()
            try:
                result = run_task(task)
            except Exception as e:  # keep going; record the failure
                result = {"id": task["id"], "point": task.get("point"), "alg": task["alg"], "error": repr(e), "problems": [repr(e)]}
            result["wall"] = round(time.time() - t0, 3)
            f.write(json.dumps(result) + "\n")
            f.flush()
            print(f"{n}/{len(tasks)} runs | {time.time() - started:.0f}s elapsed", flush=True)
    json.dump({"index": args.index, "done": len(tasks) - len(skipped), "skipped": skipped, "seconds": round(time.time() - started, 1)},
              open(os.path.join(args.out, f"summary_{args.index}.json"), "w"))
