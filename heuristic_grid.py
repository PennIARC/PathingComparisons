"""Benchmarks every combination of Inflate's SETTINGS (plus the lawnmower for reference) on the same maps.

    .venv/bin/python3 heuristic_grid.py              # 10 maps per density, 4 worker processes
    .venv/bin/python3 heuristic_grid.py 10 --workers 2

Prints one row per configuration and density, fastest first, with the same
columns as benchmark.py.
"""
import argparse
import itertools
import json
import multiprocessing
import os
import time

from algs import Inflate
from benchmark import MAP_KINDS, add_sensing_args, run_one, sensing_from, summary


def job(args):
    alg, settings, kind, seed, turn, sensing = args
    return alg, tuple(sorted(settings.items())), kind, run_one(alg, MAP_KINDS[kind], seed, turn, settings=settings, sensing=sensing)


def label(alg, settings):
    if alg != "inflate":
        return alg
    s = dict(settings)
    side = "off" if s.get("SIDE_WEIGHT") is None else f"w={s['SIDE_WEIGHT']}"
    return (f"inflate {s['SCORE']:8} {s['SHARE']:7} hold={'on ' if s['HOLD_PATH'] else 'off'} side={side:6} by={s['SIDE_MODE']:4}"
            f" explore={s.get('EXPLORE', 'one')}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("count", type=int, nargs="?", default=10, help="maps per density (seeds 0 .. count-1)")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--turn", type=int, default=0, help="extra ticks per 90 degree turn")
    parser.add_argument("--json", help="also save every configuration's results to this file (the visualizer reads results/benchmarks.json)")
    parser.add_argument("--fixed", nargs="*", default=[], metavar="NAME=VALUE",
                        help="limit a setting to some values instead of trying them all, e.g. HOLD_PATH=False SCORE=travel")
    add_sensing_args(parser)
    args = parser.parse_args()
    sensing = sensing_from(args)
    options = dict(Inflate.SETTINGS)
    if sensing["passesNeeded"] <= 1:
        options["EXPLORE"] = options["EXPLORE"][:1]  # both options behave the same with one pass
    for item in args.fixed:
        name, values = item.split("=")
        options[name] = [v for v in options[name] if str(v) in values.split(",")]
    configs = [("bous", {})] + [("inflate", dict(zip(options, values))) for values in itertools.product(*options.values())
                                if not (dict(zip(options, values))["SIDE_WEIGHT"] is None
                                        and (dict(zip(options, values))["SHARE"] == "halves"
                                             or dict(zip(options, values))["SIDE_MODE"] != options["SIDE_MODE"][0]))]
    jobs = [(alg, settings, kind, seed, args.turn, sensing) for alg, settings in configs for kind in MAP_KINDS for seed in range(args.count)]
    results = {}
    started, every = time.time(), max(1, len(jobs) // 100)
    print(f"sensing: {sensing} | {len(configs)} configs, {len(jobs)} runs", flush=True)
    with multiprocessing.Pool(args.workers, initializer=os.nice, initargs=(10,)) as pool:
        for n, (alg, settings, kind, result) in enumerate(pool.imap_unordered(job, jobs), 1):
            results.setdefault((kind, alg, settings), []).append(result)
            if n % every == 0 or n == len(jobs):
                print(f"{n}/{len(jobs)} runs | {time.time() - started:.0f}s elapsed", flush=True)
    if args.json:
        rows = []
        for (kind, alg, settings), rs in results.items():
            done = [r for r in rs if "width" in r]
            ticks = sorted(r["ticks"] for r in done)
            rows.append({
                "kind": kind, "alg": alg, "settings": dict(settings), "runs": len(rs),
                "clean": sum(not r["problems"] for r in rs),
                "ticksAvg": sum(ticks) / len(ticks) if ticks else None,
                "ticksP90": ticks[min(len(ticks) - 1, int(0.9 * len(ticks)))] if ticks else None,
                "bestWidth": sum(r["width"] == r["bestWidth"] for r in done),
                "optimal": sum(r["width"] == r["bestWidth"] and r["length"] == r["bestLength"] for r in done),
            })
        os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
        with open(args.json, "w") as f:
            json.dump({"seeds": args.count, "turnPenalty": args.turn, "sensing": sensing, "rows": rows}, f, indent=1)
    for kind in MAP_KINDS:
        print(f"== {kind}, turn penalty {args.turn}")
        rows = [(sum(r["ticks"] for r in rs) / len(rs), label(alg, settings), rs)
                for (k, alg, settings), rs in results.items() if k == kind]
        for _, name, rs in sorted(rows, key=lambda row: row[0]):
            print(f"{name:40} {summary(rs)}")
