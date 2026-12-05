"""Runs every algorithm on the same random maps and compares its answer with the best path on each map.

    .venv/bin/python3 benchmark.py                    # 10 maps of each kind, every algorithm
    .venv/bin/python3 benchmark.py 50 --algs bous     # 50 maps of each kind, one algorithm
    .venv/bin/python3 benchmark.py 10 --kinds dense   # only kinds whose name contains "dense"
    .venv/bin/python3 benchmark.py 10 --turn 2 --cap 20   # 2 extra ticks per 90 degree turn, no real clearance cap
    .venv/bin/python3 benchmark.py 10 --artifact          # the Claude artifact's sensing and movement model
    .venv/bin/python3 benchmark.py 10 --artifact --slow 1 # ... with one confounder switched back off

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
from Sim import ARTIFACT_SENSING, MAX_CLEARANCE, SENSING, Simulation

TICK_LIMIT = 20000  # a run still going after this many ticks counts as stuck
DEADLINES = (600, 900, 1200)  # ticks at which the anytime answer is recorded; 1200 ticks x 0.35 s = 7 min, the survey limit
SEC_PER_TICK = 0.35            # seconds per tick (one 2 ft step at ~1.75 m/s), for the IARC score's flight minutes
FT_PER_CELL = 2
BENCH_HEIGHT = 75   # benchmark field length in cells: half the visualizer's 150, to keep runs short

# name -> share of cells that are mines (placed uniformly at random)
MAP_KINDS = {
    "GridTesting (2.25%)": 0.0225,
    "dense (5%)": 0.05,
}


def check_path(sim, result):
    """(problems with the declared path, its true clearance), judged on the true map.

    With missed detections possible (hitRate < 1) a path claiming more clearance
    than it has is an expected outcome, reported in the results, not a problem.
    """
    path, k = result["path"], result["width"]
    if not path:
        return ([] if sim.optimal["width"] == 0 else ["declared no path, but one exists"]), 0
    problems = []
    eight = sim.sensing["eightWay"]
    if path[0] != clearance.start_cell(sim.world.width, sim.world.height) or path[-1][1] != 0:
        problems.append("path does not run from the start to the top row")
    if any(not step_ok(a, b, eight) for a, b in zip(path, path[1:])):
        problems.append("path is not a walk of single steps")
    mines = np.array([[cell.isMine for cell in row] for row in sim.world.cells])
    if sim.world.noFly:  # obstacles: walk-blocked and hidden ground count as mines (decision D2)
        if any(cell in sim.world.noWalk for cell in path):
            problems.append("path crosses a walk-blocking obstacle")
        for x, y in sim.world.noFly:
            mines[y, x] = True
    actual = clearance.path_width(path, mines, eight)
    if actual < k and sim.sensing["hitRate"] >= 1 and not (sim.detector and sim.detector.misses_possible()) and not sim.drift:
        problems.append(f"path claims clearance {k} but has {actual}")
    return problems, actual


def anytime_answer(sim):
    """(width, path) the planner could declare right now: the widest connected k on its pessimistic map."""
    p = sim.planner
    pess = p.pessimistic_dist()
    k = p.capped(clearance.max_width(pess, p.start, p.eightWay))
    path = clearance.shortest_path(pess, k, p.start, p.eightWay) if k else None
    return (k if path else 0), path


def iarc_score(sim, width, path, ticks):
    """The 2027 Mission 10 score for a declared path: 150000 W / ((1 + B) L (1 + 7A)), with W the corridor width in ft
    ((2k - 1) cells for clearance k), L the centreline length in ft, A the flight minutes and B the real mines inside
    the declared corridor. 0 when there is no path or A is over 7 minutes."""
    minutes = ticks * SEC_PER_TICK / 60
    if not path or not width or minutes > 7:
        return {"score": 0.0, "minutes": round(minutes, 2), "missed": 0}
    band = clearance.band(path, width, sim.world.width, sim.world.height, sim.sensing["eightWay"])
    missed = sum(sim.world.cells[y][x].isMine for x, y in band)
    W = (2 * width - 1) * FT_PER_CELL
    L = max(1e-9, clearance.path_length(path) * FT_PER_CELL)
    return {"score": round(150000 * W / ((1 + missed) * L * (1 + 7 * minutes)), 3), "minutes": round(minutes, 2), "missed": missed}


def path_turns(path):
    """Direction changes along a path: how hard it is to follow."""
    if not path or len(path) < 3:
        return 0
    steps = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(path, path[1:])]
    return sum(s != t for s, t in zip(steps, steps[1:]))


def step_ok(a, b, eight):
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    return max(dx, dy) == 1 if eight else dx + dy == 1


def run_one(alg, rate, seed, turnPenalty=0, maxClearance=MAX_CLEARANCE, settings=None, sensing=None, mapKind="uniform", mapParams=None,
            height=BENCH_HEIGHT, numDrones=4, spawn="adjacent", **features):
    """`features`: the Simulation's real-world groups (disturb, detect, obstacles, comms), passed through."""
    sim = Simulation(alg=alg, mineRate=rate, seed=seed, turnPenalty=turnPenalty, maxClearance=maxClearance, algSettings=settings,
                     height=height, sensing=sensing, mapKind=mapKind, mapParams=mapParams, numDrones=numDrones, spawn=spawn,
                     **features)
    eight = sim.sensing["eightWay"]
    problems = []
    started = time.perf_counter()
    deadline = {}  # tick -> answer the planner could declare then (only for deadlines reached before the proof)
    stepTimes = []
    minSep = sim.minSep
    while sim.tick < TICK_LIMIT:
        before = {d.index: sim.true_pos(d) for d in sim.drones}  # live drones only (a dead one has landed); true cells
        t0 = time.perf_counter()
        if not sim.step():
            break
        stepTimes.append(time.perf_counter() - t0)
        if sim.tick in DEADLINES and not sim.finished():
            deadline[sim.tick] = anytime_answer(sim)
        after = {d.index: sim.true_pos(d) for d in sim.drones}
        if sim.world.noFly and any(p in sim.world.noFly for p in after.values()):
            problems.append(f"tick {sim.tick}: a drone entered a flight-blocking obstacle")
        if len(set(after.values())) != len(after):
            problems.append(f"tick {sim.tick}: two drones in one cell")
        live = sorted(i for i in after if i in before)
        for n, i in enumerate(live):
            a, b = before[i], after[i]
            if a != b and not step_ok(a, b, eight):
                problems.append(f"tick {sim.tick}: drone {i} jumped {a} -> {b}")
            for j in live[n + 1:]:
                if a != b and after[i] == before[j] and after[j] == before[i]:
                    problems.append(f"tick {sim.tick}: drones {i} and {j} swapped places")
                gap = max(abs(after[i][0] - after[j][0]), abs(after[i][1] - after[j][1]))
                if minSep > 1 and gap < minSep and gap < max(abs(a[0] - before[j][0]), abs(a[1] - before[j][1])):
                    problems.append(f"tick {sim.tick}: drones {i} and {j} closed to {gap} (minSep {minSep})")
        if len(problems) > 5:
            break
    def at_deadlines(final):
        """Per deadline: width, length, true width, IARC score of the answer declared then (the proven one if done)."""
        out = {}
        for t in DEADLINES:
            k, path = deadline[t] if t in deadline else final if final else (0, None)
            ticksUsed = t if t in deadline else sim.tick
            true = clearance.path_width(path, np.array([[c.isMine for c in row] for row in sim.world.cells]), eight) if path else 0
            out[str(t)] = {"width": k, "length": clearance.path_length(path), "trueWidth": true, "proven": t not in deadline,
                           **iarc_score(sim, k, path, ticksUsed)}
        return out
    stepTimes.sort()
    timing = {"stepP95": round(stepTimes[int(0.95 * (len(stepTimes) - 1))], 4) if stepTimes else 0}
    if sim.walkers:  # early walking (walker.py): finish the walks on the frozen map, then report every person
        sim.walkers.finish()
        timing["walk"] = sim.walkers.report()
    if not sim.finished():
        problems.append(f"no answer after {sim.tick} ticks")
        return {"seed": seed, "ticks": sim.tick, "problems": problems, "deadlines": at_deadlines(None), **timing}
    result, best = sim.planner.result, sim.optimal
    pathProblems, trueWidth = check_path(sim, result)
    problems += pathProblems
    length, bestLength = clearance.path_length(result["path"]), clearance.path_length(best["path"])
    return {
        **sim.diagnostics(),
        **timing,
        "deadlines": at_deadlines((result["width"], result["path"])),
        "iarc": iarc_score(sim, result["width"], result["path"], sim.tick),  # the score if the proven answer is declared
        "turns": path_turns(result["path"]),
        "trueWidth": trueWidth,  # the declared path's real clearance; below "width" if a missed mine is in its band
        "falseMines": sum(not sim.world.cells[y][x].isMine for x, y in sim.knownMines),  # declared mines that aren't real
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
    overclaimed = sum(r.get("trueWidth", r["width"]) < r["width"] for r in done)
    overMine = sum(r["width"] > 0 and r.get("trueWidth", 1) == 0 for r in done)
    falseMines = sum(r.get("falseMines", 0) for r in done) / len(done)
    optimal = [r for r in bestWidth if abs(r["length"] - r["bestLength"]) < 1e-6]
    return (f"{clean}/{len(results)} clean | ticks avg {statistics.mean(ticks):6.0f} p90 {p90:5} | "
            f"best width {len(bestWidth)}/{len(done)} | fully optimal {len(optimal)}/{len(done)} | "
            f"extra length {statistics.mean(extra) if extra else 0:5.1%} | overclaimed {overclaimed} | over a mine {overMine} | false mines {falseMines:.1f} | "
            f"{statistics.mean(r['seconds'] for r in done):.1f} s/run")


def add_sensing_args(parser):
    """Command-line flags for Sim.SENSING; sensing_from(args) turns them into the sim's `sensing` dict."""
    parser.add_argument("--artifact", action="store_true", help="start from the Claude artifact's model (Sim.ARTIFACT_SENSING)")
    parser.add_argument("--hit", type=float, help="chance a reading detects a mine")
    parser.add_argument("--passes", type=int, help="clean passes every cell of the declared band needs")
    parser.add_argument("--slow", type=int, help="ticks per cell while scanning (above 1, travel is blind)")
    parser.add_argument("--eight", type=int, choices=(0, 1), help="8-way moves and Chebyshev clearance")


def sensing_from(args):
    sensing = dict(ARTIFACT_SENSING if args.artifact else SENSING)
    for flag, name, kind in (("hit", "hitRate", float), ("passes", "passesNeeded", int), ("slow", "scanSlow", int), ("eight", "eightWay", bool)):
        if getattr(args, flag) is not None:
            sensing[name] = kind(getattr(args, flag))
    return sensing


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("count", type=int, nargs="?", default=10, help="maps of each kind (seeds 0 .. count-1)")
    parser.add_argument("--algs", nargs="+", choices=list(ALGS), default=list(ALGS))
    parser.add_argument("--kinds", nargs="+", default=[], help="only kinds whose name contains one of these")
    parser.add_argument("--turn", type=int, default=0, help="extra ticks per 90 degree turn (0, 1 or 2)")
    parser.add_argument("--cap", type=int, default=MAX_CLEARANCE, help="widest clearance the algorithms aim for")
    add_sensing_args(parser)
    args = parser.parse_args()
    sensing = sensing_from(args)
    print(f"sensing: {sensing}")
    allClean = True
    for name, rate in MAP_KINDS.items():
        if args.kinds and not any(k in name for k in args.kinds):
            continue
        for alg in args.algs:
            results = [run_one(alg, rate, seed, args.turn, args.cap, sensing=sensing) for seed in range(args.count)]
            for r in results:
                if r["problems"]:
                    print(f"  PROBLEM {alg} '{name}' seed {r['seed']}: " + "; ".join(r["problems"][:3]))
            allClean &= not any(r["problems"] for r in results)
            print(f"{name:20} {alg:8} {summary(results)}", flush=True)
    print("every run held the rules" if allClean else "SOME RUNS BROKE A RULE (see above)")
