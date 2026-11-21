"""Runs every algorithm on the same random maps and compares its answer with the best path on each map.

    .venv/bin/python3 benchmark.py                    # 10 maps of each kind, every algorithm
    .venv/bin/python3 benchmark.py 50 --algs bous     # 50 maps of each kind, one algorithm
    .venv/bin/python3 benchmark.py 10 --kinds dense   # only kinds whose name contains "dense"
    .venv/bin/python3 benchmark.py 10 --turn 2 --cap 20   # 2 extra ticks per 90 degree turn, no real clearance cap

Maps are 40 x BENCH_HEIGHT (75) cells, half the visualizer's length, to keep
runs short. An algorithm is scored by ticks until it declares its path (lower is better).
Its path is then compared with the best path on the true map, found by
iterative A*: widest clearance first, shortest length among those. Every tick
also checks the movement rules (no two drones in one cell, no swaps, at most
one cardinal step), and at the end that the declared path really is a
cardinal walk from the start to the top row with the clearance it claims.

Replay a map in the visualizer with, for example:

    .venv/bin/python3 main.py --seed 7 --mines 0.05 --alg inflate
"""
import argparse
import statistics
import time

import numpy as np

import clearance
from algs import ALGS
from Sim import MAX_CLEARANCE, Simulation

TICK_LIMIT = 20000  # a run still going after this many ticks counts as stuck
BENCH_HEIGHT = 75   # benchmark field length in cells: half the visualizer's 150, to keep runs short

# name -> share of cells that are mines (placed uniformly at random)
MAP_KINDS = {
    "GridTesting (2.25%)": 0.0225,
    "dense (5%)": 0.05,
}


def check_path(sim, result):
    """Problems with the declared path, judged on the true map."""
    path, k = result["path"], result["width"]
    if not path:
        return [] if sim.optimal["width"] == 0 else ["declared no path, but one exists"]
    problems = []
    if path[0] != clearance.start_cell(sim.world.width, sim.world.height) or path[-1][1] != 0:
        problems.append("path does not run from the start to the top row")
    if any(abs(a[0] - b[0]) + abs(a[1] - b[1]) != 1 for a, b in zip(path, path[1:])):
        problems.append("path is not a cardinal walk")
    mines = np.array([[cell.isMine for cell in row] for row in sim.world.cells])
    actual = clearance.path_width(path, mines)
    if actual < k:
        problems.append(f"path claims clearance {k} but has {actual}")
    return problems


def run_one(alg, rate, seed, turnPenalty=0, maxClearance=MAX_CLEARANCE, settings=None):
    sim = Simulation(alg=alg, mineRate=rate, seed=seed, turnPenalty=turnPenalty, maxClearance=maxClearance, algSettings=settings,
                     height=BENCH_HEIGHT)
    problems = []
    started = time.perf_counter()
    while sim.tick < TICK_LIMIT:
        before = [d.position for d in sim.drones]
        if not sim.step():
            break
        after = [d.position for d in sim.drones]
        if len(set(after)) != len(after):
            problems.append(f"tick {sim.tick}: two drones in one cell")
        for i, (a, b) in enumerate(zip(before, after)):
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) > 1:
                problems.append(f"tick {sim.tick}: drone {i} jumped {a} -> {b}")
            for j in range(i + 1, len(after)):
                if a != b and after[i] == before[j] and after[j] == before[i]:
                    problems.append(f"tick {sim.tick}: drones {i} and {j} swapped places")
        if len(problems) > 5:
            break
    if not sim.finished():
        problems.append(f"no answer after {sim.tick} ticks")
        return {"seed": seed, "ticks": sim.tick, "problems": problems}
    result, best = sim.planner.result, sim.optimal
    problems += check_path(sim, result)
    length = len(result["path"]) - 1 if result["path"] else None
    bestLength = len(best["path"]) - 1 if best["path"] else None
    return {
        "seed": seed,
        "ticks": sim.tick,
        "width": result["width"],
        "bestWidth": best["width"],
        "length": length,
        "bestLength": bestLength,
        "seconds": time.perf_counter() - started,
        "problems": problems,
    }


def summary(results):
    done = [r for r in results if "width" in r]
    ticks = sorted(r["ticks"] for r in done)
    if not ticks:
        return "no runs finished"
    p90 = ticks[min(len(ticks) - 1, int(0.9 * len(ticks)))]
    bestWidth = [r for r in done if r["width"] == r["bestWidth"]]
    optimal = [r for r in bestWidth if r["length"] == r["bestLength"]]
    extra = [r["length"] / r["bestLength"] - 1 for r in bestWidth if r["length"]]
    clean = sum(not r["problems"] for r in results)
    return (f"{clean}/{len(results)} clean | ticks avg {statistics.mean(ticks):6.0f} p90 {p90:5} | "
            f"best width {len(bestWidth)}/{len(done)} | fully optimal {len(optimal)}/{len(done)} | "
            f"extra length {statistics.mean(extra) if extra else 0:5.1%} | {statistics.mean(r['seconds'] for r in done):.1f} s/run")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("count", type=int, nargs="?", default=10, help="maps of each kind (seeds 0 .. count-1)")
    parser.add_argument("--algs", nargs="+", choices=list(ALGS), default=list(ALGS))
    parser.add_argument("--kinds", nargs="+", default=[], help="only kinds whose name contains one of these")
    parser.add_argument("--turn", type=int, default=0, help="extra ticks per 90 degree turn (0, 1 or 2)")
    parser.add_argument("--cap", type=int, default=MAX_CLEARANCE, help="widest clearance the algorithms aim for")
    args = parser.parse_args()
    allClean = True
    for name, rate in MAP_KINDS.items():
        if args.kinds and not any(k in name for k in args.kinds):
            continue
        for alg in args.algs:
            results = [run_one(alg, rate, seed, args.turn, args.cap) for seed in range(args.count)]
            for r in results:
                if r["problems"]:
                    print(f"  PROBLEM {alg} '{name}' seed {r['seed']}: " + "; ".join(r["problems"][:3]))
            allClean &= not any(r["problems"] for r in results)
            print(f"{name:20} {alg:8} {summary(results)}", flush=True)
    print("every run held the rules" if allClean else "SOME RUNS BROKE A RULE (see above)")
