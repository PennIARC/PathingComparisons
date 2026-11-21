"""The simulation itself, with no drawing. Run `python3 Sim.py` to run it headless to the end."""
import random

import numpy as np

from Drones import NUM_DRONES, spawn_drones
from Grid import GRID_HEIGHT, GRID_WIDTH, NEIGHBOURS, Grid
import clearance
from algs import ALGS

MINE_RATE = 0.0225   # fraction of the real map's cells that are mines (135 on the 40 x 150 field, as in GridTesting)
MINE_ROUNDS = 1      # mines are placed in this many rounds; from the second round on they favour existing ones
CLUSTER_WEIGHT = 1.0 # in those later rounds a cell next to a mine is this many times as likely (1 = no clustering)
CLEAR_ROWS = 3       # rows at each end of the field kept free of mines (GridTesting's safe buffer)
MAX_CLEARANCE = 5    # default cap on the clearance the algorithms aim for (the artifact's maxClear)


class Simulation:
    def __init__(self, numDrones=NUM_DRONES, mineRate=MINE_RATE, clusterWeight=CLUSTER_WEIGHT,
                 mineRounds=MINE_ROUNDS, seed=None, keepHistory=False, width=None, height=None, mines=None, alg="inflate",
                 turnPenalty=0, maxClearance=MAX_CLEARANCE):
        self.numDrones = numDrones
        self.alg = alg  # key into algs.ALGS
        self.turnPenalty = turnPenalty    # extra ticks a drone spends per 90 degree turn (a U-turn costs two)
        self.maxClearance = maxClearance  # widest clearance the algorithms aim for
        self.clusterWeight = clusterWeight
        self.mineRounds = mineRounds
        self.size = (width or GRID_WIDTH, height or GRID_HEIGHT)
        self.fixedMines = mines  # explicit list of (x, y) mine cells; None means place them at random
        self.keepHistory = keepHistory  # snapshot every tick so step_back() works; costs a few ms per tick
        self.mineRate = mineRate
        # Every combination of mine settings starts on the same seed, so going back to a combination
        # brings back the map it had. randomize() picks a new seed for the current combination only.
        self.defaultSeed = random.randrange(1_000_000) if seed is None else seed
        self.seeds = {}  # (mine count, cluster weight, rounds) -> seed, for combinations that were randomized
        self.seed = self.defaultSeed
        self.version = 0  # goes up whenever anything changes, so the visualizer knows when to redraw
        self.reset()

    def reset(self):
        """Back to tick 0 on the same mine layout."""
        self.world = Grid(*self.size)    # the real map, including mines the drones have not found yet
        self.liveMap = Grid(*self.size)  # what the drones know so far, plus which drone each cell is assigned to
        self.knownMines = set()  # (x, y) mine cells seen so far, shared by every drone
        self.cellPasses = {}         # (cell, cell) -> times any drone has flown between them, shared by every drone
        self.drones = spawn_drones(self.world, self.knownMines, self.cellPasses, self.numDrones)
        self.planner = self._new_planner()
        self.tick = 0
        self.history = []  # one snapshot per tick taken so far, so step_back() can undo them
        self.place_mines()
        self.optimal = self.compute_optimal()
        self.record_visits()
        self.sense()
        self.planner.assign()
        self.version += 1

    def _new_planner(self):
        planner = ALGS[self.alg](self.liveMap, self.drones, self.knownMines)
        planner.maxClearance, planner.turnPenalty = self.maxClearance, self.turnPenalty
        return planner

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
        width, path = clearance.widest_path(clearance.distance_to_mines(mines), clearance.start_cell(self.world.width, self.world.height))
        return {"width": width, "path": path}

    def _settings_key(self):
        return self.mine_count(), round(self.clusterWeight, 3), self.mineRounds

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

    def set_cluster_weight(self, weight):
        """Changes how strongly mines clump together, and resets on the layout those settings last had. False if unchanged."""
        weight = max(1.0, weight)
        if weight == self.clusterWeight:
            return False
        self.clusterWeight = weight
        self._settings_changed()
        return True

    def set_mine_rounds(self, rounds):
        """Changes how many rounds the mines are placed in, and resets on the layout those settings last had. False if unchanged."""
        rounds = max(1, int(round(rounds)))
        if rounds == self.mineRounds:
            return False
        self.mineRounds = rounds
        self._settings_changed()
        return True

    def mine_count(self, rate=None):
        rate = self.mineRate if rate is None else rate
        return round(rate * self.world.width * self.world.height)

    def place_mines(self):
        """Places the mines in `mineRounds` rounds.

        The first round is uniformly random. In each later round a free cell
        directly left, right, above or below an existing mine is
        `clusterWeight` times as likely to be picked as any other, so
        mines tend to form clusters. More rounds let clusters grow further.
        """
        if self.fixedMines is not None:
            for x, y in self.fixedMines:
                self.world.set_cell(x, y, isMine=True)
            return
        # Seeded, so the same settings and seed always give the same layout
        rng = random.Random(self.seed)
        spawnCells = {d.position for d in self.drones}
        free = [(x, y) for y in range(CLEAR_ROWS, self.world.height - CLEAR_ROWS) for x in range(self.world.width)
                if (x, y) not in spawnCells]
        total = min(self.mine_count(), len(free))
        mines = set()
        for turn in range(self.mineRounds):
            count = total // self.mineRounds + (1 if turn < total % self.mineRounds else 0)
            candidates = [c for c in free if c not in mines]

            def weight(cell):
                nextToMine = any((cell[0] + dx, cell[1] + dy) in mines for dx, dy in NEIGHBOURS)
                return self.clusterWeight if nextToMine else 1

            # Weighted pick without repeats: give each cell a random score that favours heavier cells, keep the top ones
            scored = sorted(candidates, key=lambda cell: rng.random() ** (1 / weight(cell)), reverse=True)
            mines.update(scored[:count])
        for x, y in mines:
            self.world.set_cell(x, y, isMine=True)

    def record_visits(self):
        """Notes on the live map which drones have flown over each cell."""
        for drone in self.drones:
            x, y = drone.position
            visitedBy = self.liveMap.cells[y][x].visitedBy
            if drone.index not in visitedBy:
                visitedBy.append(drone.index)
                self.liveMap.touch()

    def sense(self):
        for drone in self.drones:
            drone.sense(self.world, self.liveMap)

    def finished(self):
        return self.planner.done

    def step(self):
        """Advances the sim by one tick: drones that can move take one step, everyone looks around, then re-plans.

        Returns False if every drone had already finished.
        """
        if self.finished():
            return False
        if self.keepHistory:
            self.history.append(self._snapshot())
        for drone in self.drones:
            drone.start_tick(self.turnPenalty)
        moving = self.planner.resolve_moves()
        for drone in self.drones:
            if drone in moving:
                drone.advance()
            elif drone.route and not drone.turning:
                drone.wait()
        self.record_visits()
        self.sense()
        self.tick += 1
        self.planner.plan(self.tick)
        self.version += 1
        return True

    def _snapshot(self):
        """Everything step_back() needs to undo a tick. Hand-copied because a generic deep copy is too slow per tick."""
        cells = [[(c.droneAllocationIndex, c.searched, c.isMine, tuple(c.visitedBy)) for c in row] for row in self.liveMap.cells]
        return cells, set(self.knownMines), dict(self.cellPasses), [drone.clone() for drone in self.drones], self.planner.get_state()

    def step_back(self):
        """Undoes the last tick. Needs keepHistory=True. Returns False if there is nothing to undo."""
        if not self.history:
            return False
        cells, self.knownMines, self.cellPasses, self.drones, plannerState = self.history.pop()
        for row, savedRow in zip(self.liveMap.cells, cells):
            for cell, (allocation, searched, isMine, visitedBy) in zip(row, savedRow):
                cell.droneAllocationIndex, cell.searched, cell.isMine, cell.visitedBy = allocation, searched, isMine, list(visitedBy)
        self.liveMap.touch()
        for drone in self.drones:
            drone.mines, drone.passCounts = self.knownMines, self.cellPasses
        self.planner = self._new_planner()
        self.planner.set_state(plannerState)
        self.tick -= 1
        self.version += 1
        return True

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
