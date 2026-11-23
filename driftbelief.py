"""Mine candidates: a drift fix that keeps every place a mine was seen (comms["candidates"], off by default).

Without RTK (or with a faulty fix) a drone records a mine at its believed cell, true cell + error. When it, or another
drone, flies the region again with a different error (or none), the same mine is recorded somewhere else, and the drone
can't tell which record is right. So each detection is kept as a candidate cell, tagged with the drone, the tick and the
error sd the drone believed it had then (comms.Drift.believed_sigma). Candidates within candRadius cells (Chebyshev) of
each other are one mine hypothesis. Every candidate cell is a known mine (the live map's isMine and the shared MineSet,
the same path detection uses, so planners need no changes) until it is dropped:

  A candidate is confirmed when it was detected again by another drone or at least candGap ticks later (a repeat with
  a fresh error). An unconfirmed candidate is dropped (retracted as a mine) once it has been read clean, by readings
  other than its own detections, with total weight >= candClean AND another candidate of its hypothesis is confirmed.
  A clean reading's weight is 1 / (1 + 4 s^2) for the reader's believed sd s (1 at s = 0, 0.5 at 0.5, 0.2 at 1), so
  readings from a drone that knows it is uncertain clear only weakly. A confirmed candidate is never dropped.

Cells that were never a candidate are certified as before (each clean reading is one look). No map matching: readings
are never fused against the current map (that locked onto the first record of a mine).

Keys (comms dict):
  candidates  True: on
  candRadius  hypothesis grouping radius in cells; None: max(1, ceil(2 * drift)), the a-priori error scale (the drone
              may not know when its fix is bad, so its momentary belief is not used for grouping)
  candGap     ticks apart two detections by one drone must be to count as a repeat (20, about the OU correlation time)
  candClean   clean weight that drops an unconfirmed candidate (2.0)
If a detect group is on, its per-cell rates drive the draws (a false positive becomes a candidate too).
"""
import math
import random

DEFAULTS = {"candidates": False, "candRadius": None, "candGap": 20, "candClean": 2.0}


def settings(comms):
    return {**DEFAULTS, **{k: v for k, v in comms.items() if k in DEFAULTS}}


def enabled(comms):
    return bool(comms.get("candidates"))


def clean_weight(sigma):
    return 1 / (1 + 4 * sigma * sigma)


class Candidates:
    def __init__(self, sim):
        c = settings(sim.comms)
        self.sim = sim
        drift = float(sim.comms.get("drift", 0.0))
        self.radius = int(c["candRadius"]) if c["candRadius"] is not None else max(1, math.ceil(2 * drift))
        self.gap, self.needClean = int(c["candGap"]), float(c["candClean"])
        self.passes, self.seed = sim.sensing["passesNeeded"], sim.seed
        self.reads = {}     # believed cell -> readings recorded there (the noise key)
        self.cand = {}      # candidate cell -> {"hyp": id, "hits": [(drone, tick)], "clean": weight, "confirmed": bool}
        self.hyps = {}      # hypothesis id -> set of candidate cells
        self.nextHyp = 0
        self.dropped = 0

    # ---------------- Readings

    def sense(self, drone, offset, sigma):
        """Drone.sense with candidates: same once-per-pass rule; `offset` the drone's error, `sigma` its believed sd."""
        if not drone.scanning or drone.paused:
            return
        sim, world, liveMap = self.sim, self.sim.world, self.sim.liveMap
        detector = sim.detector
        px, py = drone.position
        ox, oy = offset or (0, 0)
        hidden = world.noFly
        weight = clean_weight(sigma)
        for tx, ty in drone.visible_cells(world):
            if (tx, ty) in hidden:
                continue
            x, y = tx + ox, ty + oy
            if not world.in_bounds(x, y) or (x, y) in liveMap.noFly:
                continue
            last = drone.lastRead.get((x, y))
            if last and (last[0] == drone.passId or last[1] == drone.moves):
                continue
            drone.lastRead[(x, y)] = (drone.passId, drone.moves)
            drone.seenCells.add((x, y))
            known = liveMap.cells[y][x]
            drone.reads += 1
            if known.isMine or known.looks >= self.passes:
                drone.wasted += 1
            if detector:
                hit, fp = detector.rates((tx, ty), max(abs(tx - px), abs(ty - py)) == detector.sight)
            else:
                hit, fp = sim.sensing["hitRate"], 0.0
            real = world.cells[ty][tx].isMine
            n = self.reads.get((x, y), 0)
            self.reads[(x, y)] = n + 1
            if real and hit >= 1:
                detected = True
            elif not real and fp <= 0:
                detected = False
            else:
                detected = random.Random(f"{self.seed},{x},{y},{n}").random() < (hit if real else fp)
            if detected:
                self._detect((x, y), drone)
            else:
                self._clean((x, y), drone, weight)

    def _post(self, drone, cell):
        c = self.sim.liveMap.cells[cell[1]][cell[0]]
        if drone.outbox is not None:
            drone.outbox.append((cell[0], cell[1], c.isMine, c.looks))

    def _detect(self, cell, drone):
        tick = self.sim.tick
        cand = self.cand.get(cell)
        if cand is None:
            near = {self.cand[(cell[0] + dx, cell[1] + dy)]["hyp"]
                    for dy in range(-self.radius, self.radius + 1) for dx in range(-self.radius, self.radius + 1)
                    if (cell[0] + dx, cell[1] + dy) in self.cand}
            if near:  # join (and merge) the nearby hypotheses
                hyp = min(near)
                for other in near - {hyp}:
                    for c in self.hyps.pop(other):
                        self.cand[c]["hyp"] = hyp
                        self.hyps[hyp].add(c)
            else:
                hyp, self.nextHyp = self.nextHyp, self.nextHyp + 1
                self.hyps[hyp] = set()
            self.hyps[hyp].add(cell)
            self.cand[cell] = {"hyp": hyp, "hits": [(drone.index, tick)], "clean": 0.0, "confirmed": False}
            self.sim.knownMines.add(cell)
            self.sim.liveMap.set_cell(cell[0], cell[1], searched=True, isMine=True)
            self._post(drone, cell)
            if any(self.cand[c]["confirmed"] for c in self.hyps[hyp]):
                self._check_drop(cell)
            return
        if not cand["confirmed"] and any(d != drone.index or tick - t >= self.gap for d, t in cand["hits"]):
            cand["confirmed"] = True
            for c in list(self.hyps[cand["hyp"]]):
                self._check_drop(c)
        cand["hits"].append((drone.index, tick))

    def _clean(self, cell, drone, weight):
        liveMap = self.sim.liveMap
        known = liveMap.cells[cell[1]][cell[0]]
        known.looks += 1
        cand = self.cand.get(cell)
        if cand is None:
            liveMap.set_cell(cell[0], cell[1], searched=True)
            self._post(drone, cell)
            return
        tick = self.sim.tick
        if all(d != drone.index or tick - t >= self.gap for d, t in cand["hits"]):  # not the window that detected it
            cand["clean"] += weight
            self._check_drop(cell)

    def _check_drop(self, cell):
        cand = self.cand.get(cell)
        if cand is None or cand["confirmed"] or cand["clean"] < self.needClean:
            return
        group = self.hyps[cand["hyp"]]
        if not any(self.cand[c]["confirmed"] for c in group if c != cell):
            return
        group.discard(cell)
        del self.cand[cell]
        self.dropped += 1
        self.sim.knownMines.discard(cell)
        self.sim.liveMap.set_cell(cell[0], cell[1], isMine=False)
        drone = None
        for d in self.sim.fleet:  # the retraction goes up with the next report of any drone that is still flying
            if d.alive:
                drone = d
                break
        if drone is not None:
            self._post(drone, cell)
