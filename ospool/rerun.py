"""Build a rerun task list from an earlier OSPool run: every task of the chosen parts, plus any task that never came back.

    python3 ospool/rerun.py TASKS_JSONL_GZ RESULTS_DIR OUT_DIR --parts M

Tasks keep their ids, worlds, seeds and settings, so results are comparable with the first run (only the code changed).
"""
import argparse
import glob
import gzip
import json
import os


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("tasks")
    p.add_argument("results")
    p.add_argument("out")
    p.add_argument("--parts", nargs="+", default=["M"])
    a = p.parse_args()
    done = set()
    for path in glob.glob(os.path.join(a.results, "**", "results*.jsonl"), recursive=True):
        for line in open(path):
            done.add(json.loads(line)["id"])
    keep, missing = [], 0
    for line in gzip.open(a.tasks, "rt"):
        t = json.loads(line)
        if t["part"] in a.parts:
            keep.append(t)
        elif t["id"] not in done:
            keep.append(t)
            missing += 1
    os.makedirs(a.out, exist_ok=True)
    with gzip.open(os.path.join(a.out, "tasks.jsonl.gz"), "wt") as f:
        for t in keep:
            f.write(json.dumps(t) + "\n")
    print(f"{len(keep)} tasks: parts {a.parts} plus {missing} that never came back")


if __name__ == "__main__":
    main()
