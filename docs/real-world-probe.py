"""Scratch probe: drift (position error) and a drone pausing / dying, on the current planners. Not part of the repo."""
import json
import math
import random
import sys
import time

sys.path.insert(0, "/Users/pranavgupta/Desktop/PennAiR/IARCtesting/BetterThanBous")
import numpy as np  # noqa: E402

import clearance  # noqa: E402
import Drones  # noqa: E402
from algs import ALGS, BEST_SETTINGS  # noqa: E402
from Sim import Simulation  # noqa: E402

LIMIT = 3000
H = 75
ALGS_RUN = ["bous", "sweepband", "inflate", "prunesweep", "prunesweep-focus", "cuthunt"]
SENS = {"perfect": {}, "2pass": {"hitRate": 0.9, "passesNeeded": 2}}
CONDS = ["base", "drift0.5", "drift1.0", "pause120", "death"]
SEEDS = range(5)

_orig_sense = Drones.Drone.sense


def drift_sense(self, world, liveMap, hitRate=1.0, seed=0, passesNeeded=1):
    """Reads the true cells around the drone's true position (believed + error) but records them at believed cells."""
    if getattr(self, "dead", False):
        return
    ox, oy = getattr(self, "off", (0, 0))
    if not self.scanning:
        return
    for x, y in self.visible_cells(world):
        last = self.lastRead.get((x, y))
        if last and (last[0] == self.passId or last[1] == self.moves):
            continue
        self.lastRead[(x, y)] = (self.passId, self.moves)
        tx, ty = x + ox, y + oy
        known = liveMap.cells[y][x]
        self.reads += 1
        if known.isMine:
            continue
        trueMine = world.in_bounds(tx, ty) and world.cells[ty][tx].isMine
        isMine = trueMine and (hitRate >= 1 or random.Random(f"{seed},{x},{y},{known.looks}").random() < hitRate)
        known.looks += 1
        if isMine:
            self.mines.add((x, y))
        liveMap.set_cell(x, y, searched=True, isMine=isMine)


Drones.Drone.sense = drift_sense


def run(alg, sens, cond, seed):
    sim = Simulation(alg=alg, mineRate=0.0225, seed=seed, height=H, sensing=SENS[sens], algSettings=BEST_SETTINGS.get(alg, {}))
    rng = random.Random(seed * 7919 + 1)
    sigma = {"drift0.5": 0.5, "drift1.0": 1.0}.get(cond, 0)
    rho = 0.95
    err = {d.index: [0.0, 0.0] for d in sim.drones}
    victim = sim.drones[3]
    orig_resolve = sim.planner.resolve_moves

    def resolve():
        moving = sim.planner.__class__.resolve_moves(sim.planner)
        if victim in moving and ((cond == "death" and sim.tick >= 80) or (cond == "pause120" and 80 <= sim.tick < 200)):
            moving.discard(victim)
        return moving
    while sim.tick < LIMIT:
        if sigma:
            for d in sim.drones:
                e = err[d.index]
                for i in range(2):
                    e[i] = e[i] * rho + rng.gauss(0, sigma * math.sqrt(1 - rho * rho))
                d.off = (round(e[0]), round(e[1]))
        victim.dead = (cond == "death" and sim.tick >= 80) or (cond == "pause120" and 80 <= sim.tick < 200)
        sim.planner.resolve_moves = resolve
        if not sim.step():
            break
    out = {"alg": alg, "sens": sens, "cond": cond, "seed": seed, "ticks": sim.tick, "done": sim.finished()}
    if sim.finished():
        res = sim.planner.result
        mines = np.array([[c.isMine for c in row] for row in sim.world.cells])
        tw = clearance.path_width(res["path"], mines) if res["path"] else 0
        out.update(width=res["width"], trueWidth=tw, bestWidth=sim.optimal["width"])
    return out


if __name__ == "__main__":
    jobs = [(a, s, c, sd) for s in SENS for c in CONDS for a in ALGS_RUN for sd in SEEDS]
    t0 = time.time()
    with open(sys.argv[1], "w") as f:
        for i, job in enumerate(jobs):
            try:
                r = run(*job)
            except Exception as ex:  # keep going
                r = {"alg": job[0], "sens": job[1], "cond": job[2], "seed": job[3], "error": repr(ex)}
            f.write(json.dumps(r) + "\n")
            f.flush()
            print(f"{i + 1}/{len(jobs)} {time.time() - t0:.0f}s {r}", flush=True)
