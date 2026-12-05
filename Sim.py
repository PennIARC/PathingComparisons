"""The simulation itself, with no drawing. Run `python3 Sim.py` to run it headless to the end."""
import math
import random

import numpy as np

from Drones import NUM_DRONES, spawn_drones
from Grid import GRID_HEIGHT, GRID_WIDTH, Grid, MineSet
import clearance
import comms as commsmod
import detection
import walker
import driftbelief
from algs import cheb
from algs import ALGS

MINE_RATE = 0.0225   # fraction of the real map's cells that are mines (135 on the 40 x 150 field, as in GridTesting)
CLEAR_ROWS = 3       # rows at each end of the field kept free of mines (GridTesting's safe buffer)
MAX_CLEARANCE = 5    # default cap on the clearance the algorithms aim for (the artifact's maxClear)
MAP_KINDS = ("uniform", "ramp", "lines")  # how mines are placed; see place_mines
MAP_PARAMS = {        # defaults for the ramp and lines maps
    "rampBottom": 0.02,  # ramp: mine rate on the bottom row (where the drones start)
    "rampTop": 0.03,     # ramp: mine rate on the top row; rows in between interpolate linearly
    "gapWidth": 2,       # lines: median gap in each horizontal line; actual gaps are this +- 1
    "hLines": 4,         # lines: median number of horizontal lines; actual count is this +- 1
    "vLines": 12,        # lines: number of vertical lines
    "vLength": 7,        # lines: median vertical line length; actual lengths run from this - 2 to this + 3
}
SENSING = {           # how drones sense and move; these defaults are the original perfect-sensing sim
    "hitRate": 1.0,      # chance one reading detects a mine under the 3 x 3 footprint; a miss reads as clear, a detection is certain
    "passesNeeded": 1,   # clean readings (one per pass) every cell in the final path's band needs before the path can be declared
    "scanSlow": 1,       # ticks per cell while scanning; above 1, drones travel blind at 1 tick per cell between scan legs
    "eightWay": False,   # drones and the person move 8 ways (diagonals cost sqrt(2)) and clearance is Chebyshev
    "sight": 1,          # footprint radius: a drone reads the (2 * sight + 1) square around it
    "restart": 0,        # ticks a drone needs to get moving again after waiting or sitting idle (speeding back up)
}
ARTIFACT_SENSING = {"hitRate": 0.9, "passesNeeded": 2, "scanSlow": 2, "eightWay": True}  # the Claude artifact's model
DISTURB = {           # robustness disturbances (Simulation's `disturb` dict); a key left out means off
    "deathTime": None,    # tick at which drone deathDrone dies (lands): it stops occupying a cell, sensing and moving
    "deathDrone": None,   # index of the drone that dies at deathTime; None: picked from the seed
    "deathRate": 0.0,     # chance per tick per drone that it dies
    "maxDeaths": None,    # most drones that may die; None: all but one
    "pauseRate": 0.0,     # chance per tick per flying drone that it starts a pause (hovers: no moving, no sensing)
    "pauseLen": 60,       # ticks a pause lasts
    "releaseAfter": None, # ticks a drone may pause or wait behind another before its work is handed back; None: 15
                          # when death, pauses or minSep > 1 are on, else off (0)
    "minSep": 1,          # Chebyshev distance drones keep apart; 1 is "no shared cell". Drones already closer never close in
    "launchStagger": 0,   # ticks between drones taking off (drone i launches at tick i * launchStagger)
    "wind": None,         # (axis, slowFactor): a step against the wind costs slowFactor times the ticks. axis is the way
                          # the wind blows: "+x", "-x", "+y" (down the field, against the drones' way out), "-y", or [dx, dy]
}
RELEASE_AFTER = 15    # default releaseAfter when death or pauses are on
LINE_SPACING = 4     # lines: fewest rows between two horizontal lines, so a gap is always reachable from the next one
PLACE_TRIES = 200    # lines: attempts to fit each line before giving up on it
OBSTACLE_KINDS = ("none", "trees", "clutter", "both")
OBSTACLES = {          # defaults for Simulation.obstacles (addition 4); kind "none" (or no dict) turns obstacles off
    "kind": "none",
    "trees": 2,          # trees: how many
    "canopyR": 3,        # trees: Chebyshev radius of the canopy, which blocks flight and hides the ground under it
    "trunkR": 0,         # trees: Chebyshev radius of the trunk, which blocks walking
    "rate": 0.03,        # clutter: share of the field's cells (outside the clear rows) covered; blocks flight and walking
    "rounds": 4,         # clutter: placement rounds (PathPlanning's generator); later rounds grow clusters
    "clusterWeight": 30, # clutter: how much likelier a cell next to existing clutter is to be picked
    "obsSight": 3,       # cells (Chebyshev) from which a drone sees an obstacle
}


class Simulation:
    def __init__(self, numDrones=NUM_DRONES, mineRate=MINE_RATE, seed=None, keepHistory=False, width=None, height=None, mines=None, alg="inflate",
                 turnPenalty=0, maxClearance=MAX_CLEARANCE, algSettings=None, mapKind="uniform", mapParams=None, sensing=None, spawn="adjacent",
                 disturb=None, detect=None, obstacles=None, comms=None, walk=None):
        self.numDrones = numDrones
        # Real-world feature groups (each a dict of settings; None / {} means off, so old results reproduce):
        self.disturb = dict(disturb or {})      # drone death and pauses, wind, spacing, launch stagger (robustness)
        self.detect = dict(detect or {})        # false positives, hard regions, footprint-edge hit rate, mine belief
        self.obstacles = dict(obstacles or {})  # trees / clutter that block flight, hide ground, block walking (see OBSTACLES)
        self.comms = dict(comms or {})          # limited, unreliable links between drones and the planner; drift (see comms.py)
        self.walk = dict(walk or {})            # early walking: people crossing before the survey is done (see walker.py)
        if self.walk:
            self.detect.setdefault("belief", True)  # the person steps by each cell's P(clear)
        self.spawn = spawn  # Drones.SPAWNS: where the drones start on the bottom row
        self.sensing = {**SENSING, **(sensing or {})}  # see SENSING
        detection.apply_altitude(self.sensing, self.detect)  # detect["altitude"] overrides sight and hitRate
        self.mapKind = mapKind  # one of MAP_KINDS
        self.mapParams = {**MAP_PARAMS, **(mapParams or {})}
        self.alg = alg  # key into algs.ALGS
        self.turnPenalty = turnPenalty    # extra ticks a drone spends per 90 degree turn (a U-turn costs two)
        self.maxClearance = maxClearance  # widest clearance the algorithms aim for
        self.algSettings = dict(algSettings or {})  # planner class attribute -> value, e.g. {"SHARE": "slabs"}
        self.size = (width or GRID_WIDTH, height or GRID_HEIGHT)
        self.fixedMines = mines  # explicit list of (x, y) mine cells; None means place them at random
        self.keepHistory = keepHistory  # snapshot every tick so step_back() works; costs a few ms per tick
        self.mineRate = mineRate
        # Every combination of mine settings starts on the same seed, so going back to a combination
        # brings back the map it had. randomize() picks a new seed for the current combination only.
        self.defaultSeed = random.randrange(1_000_000) if seed is None else seed
        self.seeds = {}  # mine count -> seed, for counts that were randomized
        self.seed = self.defaultSeed
        self.version = 0  # goes up whenever anything changes, so the visualizer knows when to redraw
        self.reset()

    def reset(self):
        """Back to tick 0 on the same mine layout."""
        self.world = Grid(*self.size)    # the real map, including mines the drones have not found yet
        self.liveMap = Grid(*self.size)  # what the drones know so far, plus which drone each cell is assigned to
        self.knownMines = MineSet()  # (x, y) mine cells seen so far, shared by every drone; .version bumps on any change
        self.cellPasses = {}         # (cell, cell) -> times any drone has flown between them, shared by every drone
        self.drones = spawn_drones(self.world, self.knownMines, self.cellPasses, self.numDrones, self.spawn, self.sensing["sight"])
        self.detector = detection.Detector(self.detect, self.sensing, self.seed, *self.size, clearance.start_cell(*self.size)) if self.detect else None
        self.fleet = list(self.drones)  # every drone, dead or alive; self.drones (shared with the planner) holds the live ones
        self._setup_disturb()
        # comms.py: the planner's own view and the message queues (None: the planner reads the live map directly)
        self.link = commsmod.Link(self) if commsmod.linked(self.comms) else None
        self.drift = commsmod.Drift(self) if commsmod.drifting(self.comms) else None
        # driftSteer "belief": drones steer by their believed cell; drone.truePos is where they really are (comms.py)
        self.beliefSteer = bool(self.drift) and commsmod.settings(self.comms)["driftSteer"] == "belief"
        if self.beliefSteer:
            for drone in self.fleet:
                drone.truePos = drone.position  # calibrated at launch: no error yet
        self.candidates = driftbelief.Candidates(self) if driftbelief.enabled(self.comms) else None  # drift fix
        self.planner = self._new_planner()
        self.tick = 0
        self.history = []  # one snapshot per tick taken so far, so step_back() can undo them
        self.place_obstacles()
        self.place_mines()
        self.optimal = self.compute_optimal()
        self.walkers = walker.Walkers(self, self.walk) if self.walk else None
        self.record_visits()
        self.sense()
        if self.link:
            self.link.start()
        else:
            self.planner.assign()
        self.version += 1

    def _new_planner(self):
        if self.link:  # the planner sees only what has reached it
            planner = ALGS[self.alg](self.link.plannerMap, self.link.proxies, self.link.plannerMines)
        else:
            planner = ALGS[self.alg](self.liveMap, self.drones, self.knownMines)
        planner.maxClearance, planner.turnPenalty = self.maxClearance, self.turnPenalty
        planner.belief = bool(self.detector and self.detector.belief)   # looks = belief in clean-pass equivalents
        planner.releaseAfter, planner.minSep = self.releaseAfter, self.minSep
        planner.drift, planner.linked = bool(self.drift), bool(self.link)
        planner.passesNeeded, planner.scanSlow, planner.eightWay, planner.sight = (
            self.sensing[k] for k in ("passesNeeded", "scanSlow", "eightWay", "sight"))
        for name, value in self.algSettings.items():
            if name.isupper() and hasattr(planner, name):  # SETTINGS, or a tuning constant such as CANDIDATES
                setattr(planner, name, value)
        if "margin" in self.comms:
            planner.mineMargin = int(self.comms["margin"])
        if "lanePitch" in self.comms:
            planner.lanePitch = self.comms["lanePitch"]
        if self.link and hasattr(planner, "STALL"):  # positions arrive late: don't drop a job just because no report came
            planner.STALL += 2 * (self.link.period + self.link.latency)
        return planner

    def set_alg_setting(self, name, value):
        """Changes one of the planner's SETTINGS and resets on the same map."""
        self.algSettings[name] = value
        self.reset()

    def set_sensing(self, name, value):
        """Changes one of the SENSING settings and resets on the same map."""
        self.sensing[name] = value
        self.reset()

    def set_drones(self, count):
        """Changes the number of drones and resets on the same map."""
        self.numDrones = count
        self.reset()

    def set_spawn(self, spawn):
        """Changes where the drones start (Drones.SPAWNS) and resets on the same map."""
        self.spawn = spawn
        self.reset()

    def set_turn_penalty(self, penalty):
        """Changes the turn penalty and resets on the same map."""
        self.turnPenalty = penalty
        self.reset()

    def set_max_clearance(self, cap):
        """Changes the clearance cap and resets on the same map."""
        self.maxClearance = cap
        self.reset()

    def set_alg(self, alg):
        """Switches algorithm and resets on the same map."""
        self.alg = alg
        self.reset()

    def compute_optimal(self):
        """{"width", "path"} of the best path on the true map: widest, then shortest."""
        mines = np.zeros((self.world.height, self.world.width), dtype=bool)
        for y, row in enumerate(self.world.cells):
            for x, cell in enumerate(row):
                mines[y, x] = cell.isMine
        for x, y in self.world.noFly:  # obstacles: walk-blocked or hidden ground both count as mines (decision D2)
            mines[y, x] = True
        eight = self.sensing["eightWay"]
        width, path = clearance.widest_path(clearance.distance_to_mines(mines, eight), clearance.start_cell(self.world.width, self.world.height), eight)
        return {"width": width, "path": path}

    def _settings_key(self):
        if self.mapKind == "uniform":
            return "uniform", self.mine_count()
        names = ("rampBottom", "rampTop") if self.mapKind == "ramp" else ("gapWidth", "hLines", "vLines", "vLength")
        return (self.mapKind, *(self.mapParams[name] for name in names))

    def set_map_kind(self, kind):
        """Switches how mines are placed, and resets on the layout those settings last had."""
        self.mapKind = kind
        self._settings_changed()

    def set_map_param(self, name, value):
        """Changes one of MAP_PARAMS, and resets on the layout those settings last had."""
        self.mapParams[name] = value
        self._settings_changed()

    def randomize(self):
        """New random mine layout for the current mine settings, and drones back to their starting cells."""
        self.seed = self.seeds[self._settings_key()] = random.randrange(1_000_000)
        self.reset()

    def _settings_changed(self):
        """Rebuilds the map for the new mine settings, on the seed those settings last had."""
        self.seed = self.seeds.get(self._settings_key(), self.defaultSeed)
        self.reset()

    def set_mine_rate(self, rate):
        """Changes how much of the map is mines (0 to 1), and resets on the layout those settings last had.

        Returns False if the number of mines did not change, in which case nothing is touched.
        """
        rate = max(0.0, min(1.0, rate))
        if self.mine_count(rate) == self.mine_count():
            self.mineRate = rate
            return False
        self.mineRate = rate
        self._settings_changed()
        return True

    def mine_count(self, rate=None):
        rate = self.mineRate if rate is None else rate
        return round(rate * self.world.width * self.world.height)

    def place_mines(self):
        """Places the mines for the current map kind, outside the clear rows at each end.

        uniform: a fixed number of mines at random cells.
        ramp: each cell is a mine with a chance that goes linearly from rampBottom on the bottom row to rampTop on the top row.
        lines: full-width horizontal lines, each with a gap somewhere in the middle third, plus short vertical lines.
        """
        if self.fixedMines is not None:
            mines = self.fixedMines
        else:
            rng = random.Random(self.seed)  # seeded, so the same settings and seed always give the same layout
            mines = {"uniform": self._uniform_mines, "ramp": self._ramp_mines, "lines": self._line_mines}[self.mapKind](rng)
        for x, y in mines:
            self.world.set_cell(x, y, isMine=True)

    def _uniform_mines(self, rng):
        spawnCells = {d.position for d in self.drones} | self.world.noFly
        free = [(x, y) for y in range(CLEAR_ROWS, self.world.height - CLEAR_ROWS) for x in range(self.world.width)
                if (x, y) not in spawnCells]
        return rng.sample(free, min(self.mine_count(), len(free)))

    def _ramp_mines(self, rng):
        width, height = self.world.width, self.world.height
        bottom, top = self.mapParams["rampBottom"], self.mapParams["rampTop"]
        mines = []
        for y in range(CLEAR_ROWS, height - CLEAR_ROWS):
            rate = bottom + (top - bottom) * (height - 1 - y) / (height - 1)  # y = height - 1 is the bottom row
            mines += [(x, y) for x in range(width) if rng.random() < rate]
        return mines

    def _line_mines(self, rng):
        width, height = self.world.width, self.world.height
        p = self.mapParams
        mines = set()
        rows = []
        count = rng.randint(max(0, p["hLines"] - 1), p["hLines"] + 1)
        for _ in range(count * PLACE_TRIES):
            if len(rows) == count:
                break
            y = rng.randrange(CLEAR_ROWS, height - CLEAR_ROWS)
            if all(abs(y - row) >= LINE_SPACING for row in rows):
                rows.append(y)
        middle = (width // 3, 2 * width // 3)  # columns a gap may use: [left, right)
        for y in rows:
            gap = min(rng.randint(max(1, p["gapWidth"] - 1), p["gapWidth"] + 1), middle[1] - middle[0])
            left = rng.randint(middle[0], middle[1] - gap)
            mines |= {(x, y) for x in range(width) if not left <= x < left + gap}
        # Vertical lines stay off the rows next to a horizontal line, so every gap stays open and reachable.
        blocked = set(range(CLEAR_ROWS)) | set(range(height - CLEAR_ROWS, height)) | {r + d for r in rows for d in (-1, 0, 1)}
        for _ in range(p["vLines"]):
            length = rng.randint(max(3, p["vLength"] - 2), p["vLength"] + 3)
            for _ in range(PLACE_TRIES):
                x, top = rng.randrange(width), rng.randrange(height - length + 1)
                if not blocked & set(range(top, top + length)):
                    mines |= {(x, y) for y in range(top, top + length)}
                    break
        return mines

    def obstacle_setting(self, name):
        return self.obstacles.get(name, OBSTACLES[name])

    def place_obstacles(self):
        """Places trees and / or clutter on the real map (seeded on their own stream, so the mine layout's luck is untouched).

        Spawn cells and the clear rows at each end stay free. Free cells that drones could not reach (pockets closed in
        by obstacles) are filled in, so every cell not an obstacle can be flown to and read; a layout that cuts the
        field in two is drawn again.
        """
        kind = self.obstacle_setting("kind")
        if kind in (None, "none"):
            return
        width, height = self.world.width, self.world.height
        rng = random.Random(f"obstacles,{self.seed}")
        spawnCells = {d.position for d in self.drones}
        for _ in range(PLACE_TRIES):
            noFly, noWalk = set(), set()
            if kind in ("trees", "both"):
                r, t = self.obstacle_setting("canopyR"), self.obstacle_setting("trunkR")
                for _ in range(self.obstacle_setting("trees")):
                    tx, ty = rng.randrange(width), rng.randint(CLEAR_ROWS + r, height - 1 - CLEAR_ROWS - r)
                    for y in range(ty - r, ty + r + 1):
                        for x in range(max(0, tx - r), min(width, tx + r + 1)):
                            noFly.add((x, y))
                            if max(abs(x - tx), abs(y - ty)) <= t:
                                noWalk.add((x, y))
            if kind in ("clutter", "both"):
                clutter = self._clutter(rng, spawnCells)
                noFly |= clutter
                noWalk |= clutter
            noFly -= spawnCells
            # flight-reachable cells from the spawns (4-way, as drones may not cut obstacle corners)
            reach, stack = set(spawnCells), list(spawnCells)
            while stack:
                x, y = stack.pop()
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    n = (x + dx, y + dy)
                    if 0 <= n[0] < width and 0 <= n[1] < height and n not in noFly and n not in reach:
                        reach.add(n)
                        stack.append(n)
            if any((x, 0) in reach for x in range(width)):
                pockets = {(x, y) for y in range(height) for x in range(width)} - reach - noFly
                noFly |= pockets
                noWalk |= pockets
                break
        self.world.noFly, self.world.noWalk = noFly, noWalk & noFly

    def _clutter(self, rng, spawnCells):
        """PathPlanning's clustered obstacles: `rounds` rounds, cells next to earlier clutter `clusterWeight` times likelier."""
        free = [(x, y) for y in range(CLEAR_ROWS, self.world.height - CLEAR_ROWS) for x in range(self.world.width) if (x, y) not in spawnCells]
        total = min(round(self.obstacle_setting("rate") * len(free)), len(free))
        rounds, heavy = self.obstacle_setting("rounds"), self.obstacle_setting("clusterWeight")
        clutter = set()
        for turn in range(rounds):
            count = total // rounds + (1 if turn < total % rounds else 0)
            candidates = [c for c in free if c not in clutter]

            def weight(cell):
                return heavy if any((cell[0] + dx, cell[1] + dy) in clutter for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))) else 1
            scored = sorted(candidates, key=lambda cell: rng.random() ** (1 / weight(cell)), reverse=True)
            clutter.update(scored[:count])
        return clutter

    def sense_obstacles(self):
        """Drones see obstacles within obsSight cells. A newly seen one joins the live map's noFly set and, since its
        ground can't be read (or walked), the known mines (decision D2: it counts as a mine in both bounds)."""
        truth = self.world.noFly
        if not truth:
            return
        known, r = self.liveMap.noFly, self.obstacle_setting("obsSight")
        new = False
        for drone in self.drones:
            px, py = self.true_pos(drone)  # obstacles are seen physically
            for y in range(py - r, py + r + 1):
                for x in range(px - r, px + r + 1):
                    if (x, y) in truth and (x, y) not in known:
                        known.add((x, y))
                        if (x, y) in self.world.noWalk:
                            self.liveMap.noWalk.add((x, y))
                        self.knownMines.add((x, y))
                        self.liveMap.set_cell(x, y, isMine=True)
                        new = True
        if new:
            self.liveMap.obstacleVersion += 1

    def record_visits(self):
        """Notes on the live map which drones have flown over each cell."""
        for drone in self.drones:
            x, y = drone.position
            visitedBy = self.liveMap.cells[y][x].visitedBy
            if drone.index not in visitedBy:
                visitedBy.append(drone.index)
                self.liveMap.touch()

    def true_pos(self, drone):
        """Where the drone really is: its position, or with driftSteer "belief" its truePos."""
        return drone.truePos if self.beliefSteer else drone.position

    def sense(self):
        self.sense_obstacles()
        if self.beliefSteer:  # readings are of the cells around the true position (and recorded at true cell + error)
            believed = {}
            for drone in self.drones:
                believed[drone.index], drone.position = drone.position, drone.truePos
            try:
                self._sense_readings()
            finally:
                for drone in self.drones:
                    drone.position = believed[drone.index]
        else:
            self._sense_readings()
        if self.link:
            self.link.stamp()
            self.link.sync_obstacles()

    def _sense_readings(self):
        if self.candidates:  # drift fix (driftbelief.py): every detection is kept as a mine candidate
            for drone in self.drones:
                i = drone.index
                self.candidates.sense(drone, self.drift.offset[i] if self.drift else None, self.drift.believed_sigma(i) if self.drift else 0.0)
            return
        if self.detector:
            for drone in self.drones:
                self.detector.sense(drone, self.world, self.liveMap, self.drift.offset[drone.index] if self.drift else None)
            return
        for drone in self.drones:
            if self.drift:
                drone.sense(self.world, self.liveMap, self.sensing["hitRate"], self.seed, self.sensing["passesNeeded"], self.drift.offset[drone.index])
            else:
                drone.sense(self.world, self.liveMap, self.sensing["hitRate"], self.seed, self.sensing["passesNeeded"])

    def finished(self):
        return self.planner.done

    # ---------------- Disturbances (see DISTURB)

    def _setup_disturb(self):
        d = {**DISTURB, **self.disturb}
        self.disturbRng = random.Random(f"disturb,{self.seed}")  # its own stream, so the map and readings don't change
        victim = self.disturbRng.randrange(self.numDrones)
        self.deathDrone = victim if d["deathDrone"] is None else d["deathDrone"]
        self.maxDeaths = self.numDrones - 1 if d["maxDeaths"] is None else d["maxDeaths"]
        failing = d["deathTime"] is not None or d["deathRate"] or d["pauseRate"] or d["minSep"] > 1  # spacing can block too
        self.releaseAfter = (RELEASE_AFTER if failing else 0) if d["releaseAfter"] is None else d["releaseAfter"]
        self.minSep = d["minSep"]
        self.windVec, self.windSlow = None, 1
        if d["wind"]:
            axis, self.windSlow = d["wind"]
            self.windVec = tuple(axis) if not isinstance(axis, str) else \
                {"+x": (1, 0), "x": (1, 0), "-x": (-1, 0), "+y": (0, 1), "y": (0, 1), "-y": (0, -1)}[axis]
        stagger = d["launchStagger"]
        for drone in self.fleet:
            drone.launched = drone.index * stagger <= 0
            drone.paused = not drone.launched

    def _disturb_start(self):
        """Start of a tick: deaths and new pauses. Every drone draws every tick, so all planners get the same luck."""
        d = self.disturb
        if not d:
            return
        rng = self.disturbRng
        deathRate, pauseRate = d.get("deathRate", 0), d.get("pauseRate", 0)
        for drone in self.fleet:
            deathRoll = rng.random() if deathRate else 1
            pauseRoll = rng.random() if pauseRate else 1
            if not drone.alive or not drone.launched:
                continue
            due = drone.index == self.deathDrone and self.tick == d.get("deathTime")
            if (due or deathRoll < deathRate) and sum(not x.alive for x in self.fleet) < self.maxDeaths:
                self.kill(drone)
            elif not drone.pauseLeft and pauseRoll < pauseRate:
                drone.pauseLeft = d.get("pauseLen", DISTURB["pauseLen"])
                drone.paused = True

    def _disturb_end(self):
        """End of a tick, before planning: pauses count down and staggered drones launch."""
        if not self.disturb:
            return
        stagger = self.disturb.get("launchStagger", 0)
        for drone in self.drones:
            if drone.pauseLeft:
                drone.pauseLeft -= 1
            if not drone.launched and self.tick >= drone.index * stagger:
                drone.launched = True
                drone.new_pass()
            drone.paused = not drone.launched or drone.pauseLeft > 0

    def kill(self, drone):
        """The drone lands for good: it leaves the live list, so it no longer occupies a cell, senses or moves."""
        drone.alive, drone.paused, drone.route = False, True, []
        self.drones.remove(drone)  # in place: the planner shares this list
        if self.link:  # the planner plans for stand-ins (comms.py): drop the dead drone's
            self.link.drone_died(drone)
        else:
            self.planner.drone_died(drone)

    def step(self):
        """Advances the sim by one tick: drones that can move take one step, everyone looks around, then re-plans.

        Returns False if every drone had already finished.
        """
        if self.finished():
            return False
        if self.keepHistory:
            self.history.append(self._snapshot())
        self._disturb_start()
        for drone in self.drones:
            if drone.paused:  # hovering (or not launched yet): no turning, no banking time
                drone.turning, drone.ready = False, False
                continue
            drone.start_tick(self.turnPenalty, self.sensing.get("restart", 0))
            if not drone.route:
                drone.clock, drone.ready = 0.0, True
            elif not drone.turning:  # bank a tick towards the next step; it can't save up beyond one step
                drone.clock = min(drone.clock + 1, self.step_cost(drone))
                drone.ready = drone.clock >= self.step_cost(drone) - 1e-9
        moving = self.link.pilot.resolve_moves() if self.link else self.planner.resolve_moves()
        if self.beliefSteer:
            moving = self._true_moves(moving)
        for drone in self.drones:
            if drone.paused:
                drone.ticks["pause"] += 1
                drone.stuck += drone.launched  # waiting to launch is not a stall
            elif drone in moving:
                drone.ticks["scan" if drone.scanning and self.sensing["scanSlow"] > 1 else "travel"] += 1
                drone.clock -= self.step_cost(drone)
                if self.beliefSteer:  # the commanded step, flown from where the drone really is
                    (bx, by), (nx, ny), (tx, ty) = drone.position, drone.route[0], drone.truePos
                    drone.truePos = (tx + nx - bx, ty + ny - by)
                drone.advance()
                # stepping back and forth between a few cells is not progress either
                drone.stuck = drone.stuck + 1 if self.releaseAfter and drone.position in drone.trail[-9:-1] else 0
            elif drone.route and not drone.turning and drone.ready:
                drone.ticks["wait"] += 1
                drone.wait()
                drone.stopped = True
                drone.stuck += 1
            else:
                drone.ticks["turn" if drone.turning else "charge" if drone.route else "idle"] += 1
                drone.stuck = 0
                if not drone.route:
                    drone.stopped = True
        self.record_visits()
        if self.drift:
            self.drift.update()
            if self.beliefSteer:
                self._update_beliefs()
        self.sense()
        self.tick += 1
        self._disturb_end()
        if self.link:
            self.link.exchange(self.tick)
        else:
            self.planner.plan(self.tick)
        if self.walkers:
            self.walkers.update()
        self.version += 1
        return True

    def _true_moves(self, moving):
        """driftSteer "belief": of the planner's movers, the ones whose step is possible from the true position: a single
        step, onto the field, not into a flight-blocking obstacle, not onto or through another drone's true cell, and
        not closing to under minSep there. Drones see each other and obstacles, so these rules hold on true cells."""
        eight = self.sensing["eightWay"]
        moving = set(moving)
        step = {}
        for drone in list(moving):
            (bx, by), (nx, ny) = drone.position, drone.route[0]
            dx, dy = nx - bx, ny - by
            if not (max(abs(dx), abs(dy)) == 1 if eight else abs(dx) + abs(dy) == 1):
                moving.discard(drone)
                continue
            tx, ty = drone.truePos
            dest = (tx + dx, ty + dy)
            if not self.world.in_bounds(*dest) or dest in self.world.noFly or (
                    dx and dy and ((tx + dx, ty) in self.world.noFly or (tx, ty + dy) in self.world.noFly)):
                moving.discard(drone)
                continue
            step[drone] = dest
        changed = True
        while changed:
            changed = False
            final = {d: step[d] if d in moving else d.truePos for d in self.drones}
            for drone in sorted(moving, key=lambda d: d.index):
                for other in self.drones:
                    if other is drone:
                        continue
                    gap, was = cheb(final[drone], final[other]), cheb(drone.truePos, other.truePos)
                    swap = other in moving and final[other] == drone.truePos and final[drone] == other.truePos
                    if gap == 0 or swap or (self.minSep > 1 and gap < self.minSep and gap < was):
                        moving.discard(drone)
                        changed = True
                        break
                if changed:
                    break
        return moving

    def _update_beliefs(self):
        """driftSteer "belief": after the error changes, each drone believes it is at truePos + error (clamped to the
        field). A jump leaves its route's next waypoint out of reach, so steps back to it are put in front."""
        width, height = self.size
        for drone in self.fleet:
            ox, oy = self.drift.offset[drone.index]
            tx, ty = drone.truePos
            new = (min(width - 1, max(0, tx + ox)), min(height - 1, max(0, ty + oy)))
            if new == drone.position:
                continue
            drone.position = new
            if drone.route:
                goal = drone.route[0]
                path, (x, y) = [], new
                while (x, y) != goal:
                    if x != goal[0]:
                        x += 1 if goal[0] > x else -1
                    else:
                        y += 1 if goal[1] > y else -1
                    path.append((x, y))
                drone.route = path + drone.route[1:]

    def step_cost(self, drone):
        """Ticks the drone's next step takes: 1, or sqrt(2) diagonally, times scanSlow while it scans."""
        (x, y), (nx, ny) = drone.position, drone.route[0]
        cost = math.sqrt(2) if x != nx and y != ny else 1
        if self.windVec and (nx - x) * self.windVec[0] + (ny - y) * self.windVec[1] < 0:  # into the wind
            cost *= self.windSlow
        slow = self.sensing["scanSlow"]
        return cost * slow if slow > 1 and drone.scanning else cost

    def _snapshot(self):
        """Everything step_back() needs to undo a tick. Hand-copied because a generic deep copy is too slow per tick."""
        cells = [[(c.droneAllocationIndex, c.searched, c.isMine, tuple(c.visitedBy), c.looks) for c in row] for row in self.liveMap.cells]
        obstacles = (set(self.liveMap.noFly), set(self.liveMap.noWalk), self.liveMap.obstacleVersion)
        return (cells, set(self.knownMines), dict(self.cellPasses), [drone.clone() for drone in self.fleet], self.planner.get_state(),
                obstacles, self.disturbRng.getstate())

    def step_back(self):
        """Undoes the last tick. Needs keepHistory=True. Returns False if there is nothing to undo."""
        if not self.history:
            return False
        cells, knownMines, self.cellPasses, self.fleet, plannerState, obstacles, rngState = self.history.pop()
        self.knownMines = MineSet(knownMines)  # (the belief, if on, is not rolled back)
        self.liveMap.noFly, self.liveMap.noWalk, _ = obstacles
        self.liveMap.obstacleVersion += 1  # cached flight distances must refresh
        self.drones = [drone for drone in self.fleet if drone.alive]
        self.disturbRng.setstate(rngState)
        for row, savedRow in zip(self.liveMap.cells, cells):
            for cell, (allocation, searched, isMine, visitedBy, looks) in zip(row, savedRow):
                cell.droneAllocationIndex, cell.searched, cell.isMine, cell.visitedBy, cell.looks = allocation, searched, isMine, list(visitedBy), looks
        self.liveMap.touch()
        for drone in self.fleet:
            drone.mines, drone.passCounts = self.knownMines, self.cellPasses
        self.planner = self._new_planner()
        self.planner.set_state(plannerState)
        self.tick -= 1
        self.version += 1
        return True

    def diagnostics(self):
        """How the run's drone-ticks were spent, readings taken and wasted, and planner replans."""
        ticks = {k: sum(d.ticks[k] for d in self.fleet) for k in self.fleet[0].ticks}
        out = {"droneTicks": ticks, "reads": sum(d.reads for d in self.fleet), "wastedReads": sum(d.wasted for d in self.fleet),
               "replans": getattr(self.planner, "replans", 0), "cellsLooked": self.searched_count()}
        if self.world.noFly:
            out["obstacleCells"], out["obstaclesSeen"] = len(self.world.noFly), len(self.liveMap.noFly)
        return out

    def searched_count(self):
        return sum(cell.searched for row in self.liveMap.cells for cell in row)

    def known_mine_count(self):
        return sum(cell.isMine for row in self.liveMap.cells for cell in row)


if __name__ == "__main__":
    import sys

    sim = Simulation(alg=sys.argv[1] if len(sys.argv) > 1 else "inflate", seed=int(sys.argv[2]) if len(sys.argv) > 2 else None)
    while sim.step():
        pass
    result, best = sim.planner.result, sim.optimal
    length = len(result["path"]) - 1 if result["path"] else None
    print(f"{sim.alg}: {sim.tick} ticks | width {result['width']} (best {best['width']}) | "
          f"length {length} (best {len(best['path']) - 1 if best['path'] else None}) | seed {sim.seed}")
