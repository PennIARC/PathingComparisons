"""Search algorithms. Each finds the widest walkable path across the minefield, then declares it.

By default sensing is perfect: every drone sees the 3 x 3 cells around it each
tick, with no missed mines and no false alarms. Drones fly over mines freely
and move one cell left, right, up or down per tick; two drones never share a
cell. The sim's SENSING settings can make it the Claude artifact's model
instead: readings miss mines, cells need several clean passes, scanning is
slow and travel blind, and moves go 8 ways (see Sim.py).

Every planner has the interface Sim.py expects:
    Planner(grid, drones, mines)  grid: the live map; mines: shared set of (x, y) mine cells seen so far
    assign()                      once at tick 0
    plan(tick)                    after every tick: set each drone's `route` (next cell first)
    resolve_moves()               before every tick: the set of drones allowed to step
and, once it has proven its answer, sets `done` and `result` = {"width": k, "path": [cells]}.

How an answer is proven is the same for all of them. The optimistic map counts
unseen cells as free, so its widest path is an upper bound on the true one.
The pessimistic map counts cells without passesNeeded clean readings as
mines, so any path on it is safe at its width (certainly so with perfect sensing). When the two widths meet, the answer is the
optimum width, and the path declared is the shortest one at that width on the
pessimistic map.
"""
import collections
import copy
import itertools
import math

import numpy as np
from scipy import ndimage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

import clearance
from Grid import NEIGHBOURS


class BasePlanner:
    REFS = ("grid", "drones", "mines")  # shared objects, re-linked by the sim instead of copied in its undo history
    SIDESTEP_AFTER = 2  # ticks a drone waits behind another before stepping to one side

    def __init__(self, grid, drones, mines):
        self.grid = grid
        self.drones = drones
        self.mines = mines
        self.start = clearance.start_cell(grid.width, grid.height)
        self.maxClearance = 5  # widest clearance aimed for (the artifact's maxClear); the sim sets it from its settings
        self.turnPenalty = 0   # extra ticks per 90 degree turn; set by the sim, for planners that want to plan around it
        self.passesNeeded = 1  # clean readings each cell of the declared path's band needs; set by the sim
        self.scanSlow = 1      # ticks per cell while scanning; above 1, travel between scan legs is blind; set by the sim
        self.eightWay = False  # 8-way moves and Chebyshev clearance; set by the sim
        self.sight = 1         # footprint radius of every drone; set by the sim
        self.belief = False    # detection belief on (Sim.detect): looks are clean-pass equivalents and can drop; set by the sim
        self.mineMargin = 0    # cells added around every recorded mine in the clearance maps (drift fix, comms.py); set by the sim
        self.lanePitch = "tile"  # lane spacing for lane planners: "tile" 2 * sight + 1, "overlap" 2 * sight (drift fix); set by the sim
        self.drift = False     # position drift on (comms.py): a reading may land on a neighbouring cell; set by the sim
        self.linked = False    # limited comms (comms.py): readings and positions reach the planner late; set by the sim

        self.releaseAfter = 0  # ticks a drone may pause or wait before its work is handed back (0: never); set by the sim
        self.minSep = 1        # Chebyshev distance drones keep apart (1: no shared cell); set by the sim
        self.replans = 0       # times the planner re-picked its target, for diagnostics
        self.done = False
        self.result = None
        self.path = []      # the path the planner currently has in mind, for the visualizer
        self.pathWidth = 0  # the width it is aiming that path at

    # ---------------- Undo history

    def get_state(self):
        # names starting with "_" are caches (flight distances), rebuilt on demand
        return copy.deepcopy({name: value for name, value in vars(self).items() if name not in self.REFS and not name.startswith("_")})

    def set_state(self, state):
        for name, value in copy.deepcopy(state).items():
            setattr(self, name, value)

    # ---------------- Maps

    def seen_mask(self):
        return np.array([[cell.searched for cell in row] for row in self.grid.cells])

    def mine_mask(self):
        mask = np.zeros((self.grid.height, self.grid.width), dtype=bool)
        for x, y in self.mines:
            mask[y, x] = True
        if self.mineMargin and self.mines:  # drift: treat every recorded mine as bigger
            mask = ndimage.binary_dilation(mask, structure=np.ones((3, 3), dtype=bool), iterations=self.mineMargin)
        return mask

    @property
    def rereads(self):
        """True if a cell a drone has flown past may still need reading: several passes, a belief that one reading
        need not settle, readings recorded off by drift, or readings that reach the planner late (limited comms)."""
        return self.passesNeeded > 1 or self.belief or self.drift or self.linked

    def mine_version(self):
        """Changes whenever the known mine set does (a mine found or retracted); its size for a plain set."""
        return getattr(self.mines, "version", len(self.mines))

    def lane_pitch(self):
        return 2 * self.sight + (0 if self.lanePitch == "overlap" else 1)

    def looks_mask(self):
        return np.array([[cell.looks for cell in row] for row in self.grid.cells])

    def looks(self, cell):
        return self.grid.cells[cell[1]][cell[0]].looks

    def optimistic_dist(self):
        return clearance.distance_to_mines(self.mine_mask(), self.eightWay)

    def pessimistic_dist(self, passes=None):
        """Distance map with every cell short of `passes` clean readings (default passesNeeded) counted as a mine."""
        passes = self.passesNeeded if passes is None else passes
        blocked = self.mine_mask() | (self.looks_mask() < passes)
        blocked[self.start[1], self.start[0]] = False  # the person is standing there
        return clearance.distance_to_mines(blocked, self.eightWay)

    def capped(self, k):
        return min(k, self.maxClearance)

    def seen(self, cell):
        return self.grid.cells[cell[1]][cell[0]].searched

    def check_proven(self):
        """Declares the answer if the optimistic and pessimistic widths meet. Returns True if it did.

        Skipped (False) when the live map hasn't changed since the last check, since the answer can't have either.
        """
        if self.grid.version == getattr(self, "checkedAt", None):
            return False
        self.checkedAt = self.grid.version
        upper = self.capped(clearance.max_width(self.optimistic_dist(), self.start, self.eightWay))
        pessimistic = self.pessimistic_dist()
        if upper == 0 or clearance.connects(pessimistic, upper, self.start, self.eightWay):
            self.finish(upper, pessimistic)
            return True
        return False

    def finish(self, k, pessimistic=None):
        """Declares width k, with the shortest certainly-safe path at that width."""
        pessimistic = self.pessimistic_dist() if pessimistic is None else pessimistic
        path = clearance.shortest_path(pessimistic, k, self.start, self.eightWay) if k else None
        self.done = True
        self.result = {"width": k if path else 0, "path": path}
        self.path, self.pathWidth = path or [], k
        for drone in self.drones:
            drone.route = []

    # ---------------- Moving

    def parked(self, drone):
        """True if the drone has no work left to fly. Planners override this with their own bookkeeping."""
        return not drone.route

    def orders(self, drone):
        """The waypoints the planner wants the drone to fly, as [(cell, scan)], for limited comms (comms.py).

        scan: True scans on the way to the cell, False travels blind, "enter" scans only the last step into it.
        """
        return [(cell, True) for cell in drone.route]

    def order_done(self, drone):
        """Limited comms: the drone reported it finished its current order, which the planner may not have seen it do."""
        drone.route = []

    def appends(self):
        """Limited comms: True if the planner may lengthen a drone's order in place (so the link keeps its order id)."""
        return False

    # ---------------- Disturbances: dead, paused and stalled drones (see Sim.DISTURB)

    def drone_died(self, drone):
        """Called once the sim has dropped a dead drone from self.drones. Planners hand its work back to the live ones."""

    def stalled(self, drone):
        """True if the drone has paused or waited behind others for releaseAfter ticks: its work goes back to the pool."""
        return bool(self.releaseAfter) and drone.stuck >= self.releaseAfter

    def blocked_cells(self, drone):
        """Cells this drone should not step into: other drones' cells, or with minSep > 1 every cell closer than minSep
        to one, except next-door cells that don't bring it closer to anyone (drones already too close may still part)."""
        others = [d.position for d in self.drones if d is not drone]
        if self.minSep <= 1:
            return set(others)
        r = self.minSep - 1
        zone = {(ox + dx, oy + dy) for ox, oy in others for dx in range(-r, r + 1) for dy in range(-r, r + 1)}
        x, y = drone.position
        for dx, dy in NEIGHBOURS + tuple(clearance.DIAGONALS):
            cell = (x + dx, y + dy)
            if cell in zone and all(cheb(cell, o) >= self.minSep or cheb(cell, o) >= cheb(drone.position, o) for o in others) \
                    and cell not in others:
                zone.discard(cell)
        zone.discard(drone.position)
        return zone

    def steps(self, a, b):
        """Ticks of flying between two cells at full speed: Manhattan, or octile with 8-way moves.

        Once obstacles are known, the shortest flight round them (inf if b can't be reached).
        """
        if not self.grid.noFly:
            return steps_between(a, b, self.eightWay)
        cache = self._flight_cache()
        if a not in cache and (b in cache or any(d.position == b for d in self.drones)):
            a, b = b, a  # flight distance is symmetric: reuse the field already built, or the drone's own
        return float(self.flight_field(a)[b[1], b[0]])

    # ---------------- Obstacles: flight distances round the known flight-blocking cells (Sim.obstacles)

    def _flight_cache(self):
        """{source cell: distance field}, emptied whenever the known obstacles change."""
        version = self.grid.obstacleVersion
        if getattr(self, "_flightVersion", None) != version:
            self._flightVersion, self._flightGraph, self._flightFields = version, None, {}
        return self._flightFields

    def flight_graph(self):
        """Sparse graph of drone moves between cells not known to block flight; diagonals may not cut an obstacle's corner."""
        self._flight_cache()
        if self._flightGraph is None:
            h, w = self.grid.height, self.grid.width
            free = np.ones((h, w), dtype=bool)
            for x, y in self.grid.noFly:
                free[y, x] = False
            index = np.arange(h * w).reshape(h, w)
            rows, cols, data = [], [], []
            for dx, dy, cost in clearance.moves(self.eightWay):
                ys, ye, xs, xe = max(0, -dy), h - max(0, dy), max(0, -dx), w - max(0, dx)
                ok = free[ys:ye, xs:xe] & free[ys + dy:ye + dy, xs + dx:xe + dx]
                if dx and dy:
                    ok &= free[ys:ye, xs + dx:xe + dx] & free[ys + dy:ye + dy, xs:xe]
                rows.append(index[ys:ye, xs:xe][ok])
                cols.append(index[ys + dy:ye + dy, xs + dx:xe + dx][ok])
                data.append(np.full(int(ok.sum()), cost))
            self._flightGraph = csr_matrix((np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))), shape=(h * w, h * w))
        return self._flightGraph

    def flight_field(self, source):
        """float array [y, x]: shortest flight from `source` to every cell round the known obstacles (inf where unreachable)."""
        cache = self._flight_cache()
        field = cache.get(source)
        if field is None:
            if len(cache) > 4000:
                cache.clear()
            graph = self.flight_graph()
            field = cache[source] = dijkstra(graph, indices=source[1] * self.grid.width + source[0]).reshape(self.grid.height, self.grid.width)
        return field

    def flyable(self, cell):
        return self.grid.in_bounds(*cell) and cell not in self.grid.noFly

    def reached(self, drone, point):
        """True if the drone is at `point`, or next to it while a parked drone sits on it.

        A point inside a known obstacle can never be flown to, so it counts as reached (the planner moves on).
        """
        if drone.position == point or point in self.grid.noFly:
            return True
        if self.minSep > 1:  # as close as spacing allows to a point a parked drone keeps others away from
            return cheb(drone.position, point) <= self.minSep and any(
                cheb(d.position, point) < self.minSep and self.parked(d) for d in self.drones if d is not drone)
        adjacent =max(abs(drone.position[0] - point[0]), abs(drone.position[1] - point[1])) == 1 if self.eightWay \
            else steps_between(drone.position, point) == 1
        return adjacent and any(
            d.position == point and self.parked(d) for d in self.drones if d is not drone)

    def step_towards(self, drone, goal):
        """Sets the drone's route to one cardinal step that closes in on `goal`, going round other drones if it can."""
        if self.grid.noFly:
            return self.step_round_obstacles(drone, goal)
        x, y = drone.position
        dx, dy = goal[0] - x, goal[1] - y
        if not dx and not dy:
            drone.route = []
            return
        options = []
        if dx:
            options.append((abs(dx), (x + (1 if dx > 0 else -1), y)))
        if dy:
            options.append((abs(dy), (x, y + (1 if dy > 0 else -1))))
        options.sort(reverse=True)  # close the bigger gap first
        if self.eightWay and dx and dy:  # a diagonal closes both
            options.insert(0, (0, (x + (1 if dx > 0 else -1), y + (1 if dy > 0 else -1))))
        occupied = self.blocked_cells(drone)
        free = [cell for _, cell in options if cell not in occupied]
        if self.minSep > 1 and options[0][1] in occupied:
            # spacing zones are several cells wide, so one sidestep isn't enough (the drone would step back next tick):
            # follow the shortest way round them straight away
            sides = NEIGHBOURS + tuple(clearance.DIAGONALS) if self.eightWay else NEIGHBOURS
            target = goal
            if goal in occupied:  # inside another drone's zone: head for the nearest allowed cell within minSep of it
                r = self.minSep
                near = [(gx, gy) for gx in range(goal[0] - r, goal[0] + r + 1) for gy in range(goal[1] - r, goal[1] + r + 1)
                        if (gx, gy) not in occupied and self.grid.in_bounds(gx, gy)]
                target = min(near, key=lambda c: (cheb(c, goal), self.steps(drone.position, c), c), default=None)
            if target == drone.position:  # as close as it may get: wait here (the release rule takes over if it lasts)
                drone.route = [options[0][1]]
                return
            around = self.step_around(drone.position, target, occupied, sides) if target else None
            if around:
                drone.route = [around]
                return
        if not free and drone.blockedTicks >= self.SIDESTEP_AFTER + drone.index and not self.leaving(options[0][1], drone, occupied):
            # staggered, so two stuck drones don't move together
            # Stuck behind drones: take the first step of the shortest way round all of them, preferring the right-hand
            # side, so two drones meeting head-on swerve opposite ways (y grows downwards, so right of (mx, my) is (-my, mx))
            mx, my = options[0][1][0] - x, options[0][1][1] - y
            sides = ((-my, mx), (mx, my), (my, -mx), (-mx, -my))  # right, ahead, left, back
            order = sides + tuple((dx, dy) for dx, dy in clearance.DIAGONALS) if self.eightWay else sides
            around = self.step_around(drone.position, goal, occupied, order, full=True)
            if around:
                free = [around[0]]
                drone.detour = (goal, options[0][1], tuple([drone.position] + around))
            else:  # boxed in: keep right
                free = [(x + sx, y + sy) for sx, sy in (sides[0], sides[2], sides[3])
                        if self.grid.in_bounds(x + sx, y + sy) and (x + sx, y + sy) not in occupied]
        drone.route = [free[0] if free else options[0][1]]
        self.keep_detour(drone, goal, occupied)

    def leaving(self, cell, drone, occupied):
        """True if the drone holding `cell` has just been routed out of it (this tick's plan, drones are planned in index
        order) into a free cell other than `drone`'s. Then `drone` waits for it instead of sidestepping: two drones that
        meet head-on and sidestep in the same tick to the same side block each other again and step back, forever (the
        index stagger alone breaks that tie only while both count their waiting from the same tick, which slow steps,
        e.g. into the wind, can undo)."""
        blocker = next((d for d in self.drones if d.position == cell and d is not drone), None)
        if blocker is None or not blocker.route:
            return False
        nxt = blocker.route[0]
        return nxt != drone.position and nxt != cell and nxt not in occupied

    def keep_detour(self, drone, goal, occupied):
        """A drone that went round a blocking drone by the shortest detour would, one step later, often head straight
        back into the same spot (the greedy step closes the bigger gap), and then round again, forever. So while the
        cell that blocked it is still held and the greedy step would undo the last move, it keeps to the detour."""
        detour = getattr(drone, "detour", None)
        if not detour:
            return
        target, blockedAt, path = detour
        if target != goal or drone.position not in path or path[-1] == drone.position:
            drone.detour = None
            return
        nxt = path[path.index(drone.position) + 1]
        back = drone.trail[-2] if len(drone.trail) > 1 else None
        if drone.route and drone.route[0] == back and blockedAt in occupied and nxt not in occupied:
            drone.route = [nxt]
        elif drone.route and drone.route[0] != nxt:
            drone.detour = None

    def step_round_obstacles(self, drone, goal):
        """step_towards once obstacles are known: the first step of a shortest flight round them, then round other drones."""
        x, y = drone.position
        drone.route = []
        if (x, y) == goal:
            return
        field = self.flight_field(goal)
        here = field[y, x]
        if not np.isfinite(here):
            return
        options = []
        for dx, dy, cost in clearance.moves(self.eightWay):
            n = (x + dx, y + dy)
            if not self.flyable(n) or (dx and dy and not (self.flyable((x + dx, y)) and self.flyable((x, y + dy)))):
                continue
            if field[n[1], n[0]] + cost <= here + 1e-9:  # on a shortest flight
                gap = abs(goal[0] - x) if dx else abs(goal[1] - y)
                options.append(((not (dx and dy), -gap), n))  # a diagonal first, then the bigger gap, as step_towards
        if not options:
            return
        options = [n for _, n in sorted(options)]
        occupied = {d.position for d in self.drones if d is not drone}
        free = [n for n in options if n not in occupied]
        if not free and drone.blockedTicks >= self.SIDESTEP_AFTER + drone.index and not self.leaving(options[0], drone, occupied):
            order = NEIGHBOURS + (tuple(clearance.DIAGONALS) if self.eightWay else ())
            around = self.step_around(drone.position, goal, occupied, order, full=True)
            if around:
                drone.detour = (goal, options[0], tuple([drone.position] + around))
            free = [around[0]] if around else [(x + dx, y + dy) for dx, dy in NEIGHBOURS
                                               if self.flyable((x + dx, y + dy)) and (x + dx, y + dy) not in occupied]
        drone.route = [free[0] if free else options[0]]
        self.keep_detour(drone, goal, occupied)

    def step_around(self, start, goal, occupied, order=NEIGHBOURS, full=False):
        """First step of the shortest cardinal route from start to goal that avoids `occupied` cells; None if there is none.

        `order` is the order neighbours are tried in, which decides between equally short routes. `full`: the whole
        route (start excluded) instead of its first step.
        """
        noFly = self.grid.noFly
        if goal in occupied or goal in noFly:
            return None
        cameFrom = {start: None}
        queue = collections.deque([start])
        while queue:
            cell = queue.popleft()
            if cell == goal:
                route = [cell]
                while cameFrom[cell] != start:
                    cell = cameFrom[cell]
                    route.append(cell)
                return route[::-1] if full else cell
            for dx, dy in order:
                nxt = (cell[0] + dx, cell[1] + dy)
                if nxt not in cameFrom and nxt not in occupied and self.grid.in_bounds(*nxt):
                    if noFly and (nxt in noFly or (dx and dy and ((cell[0] + dx, cell[1]) in noFly or (cell[0], cell[1] + dy) in noFly))):
                        continue
                    cameFrom[nxt] = cell
                    queue.append(nxt)
        return None

    def resolve_moves(self):
        """Lets a drone step unless its next cell is held by a drone staying put, already claimed, or a swap."""
        if self.grid.noFly:
            self.make_way()
        # a turning drone stays put this tick, and so does one still building up time for a slow (or diagonal) step
        wants = {d: d.route[0] for d in self.drones if d.route and not d.turning and d.ready and not d.paused}
        at = {d.position: d for d in self.drones}
        moving = set(wants)
        changed = True
        while changed:
            changed = False
            entering = set()
            for drone in sorted(moving, key=lambda d: d.index):
                cell = wants[drone]
                occupant = at.get(cell)
                swap = occupant in moving and wants[occupant] == drone.position
                if cell in entering or (occupant not in (None, drone) and (occupant not in moving or swap)):
                    moving.discard(drone)
                    changed = True
                    break
                entering.add(cell)
        if self.minSep > 1:
            moving = self.space_out(moving, wants)
        return moving

    def space_out(self, moving, wants):
        """minSep: holds back any mover that would end closer than minSep to another drone and closer than it was."""
        changed = True
        while changed:
            changed = False
            final = {d: wants[d] if d in moving else d.position for d in self.drones}
            for drone in sorted(moving, key=lambda d: d.index):
                if any(cheb(final[drone], final[o]) < self.minSep and cheb(final[drone], final[o]) < cheb(drone.position, o.position)
                       for o in self.drones if o is not drone):
                    moving.discard(drone)
                    changed = True
                    break
        return moving


    def make_way(self):
        """Obstacles: a drone with no route that blocks a waiting drone steps to a free side cell, since the only way
        past may be a one-cell gap between obstacles (with no obstacles there is always room to go round). With
        minSep > 1 that includes a parked drone whose spacing zone holds the waiting drone back."""
        at = {d.position: d for d in self.drones}
        for drone in self.drones:
            blocker = at.get(drone.route[0]) if drone.route else None
            if blocker is None and drone.route and self.minSep > 1:  # held back by a parked drone's spacing zone
                step = drone.route[0]
                blocker = next((d for d in self.drones if d is not drone and not d.route
                                and cheb(d.position, step) < self.minSep and cheb(d.position, step) < cheb(d.position, drone.position)), None)
            if blocker is None or blocker is drone or blocker.route or drone.blockedTicks < self.SIDESTEP_AFTER:
                continue
            bx, by = blocker.position
            sides = [(bx + dx, by + dy) for dx, dy in NEIGHBOURS]
            sides = [c for c in sides if self.flyable(c) and c not in at]
            if sides:  # farthest from the waiting drone, so it clears the way rather than stepping into it
                blocker.route = [max(sides, key=lambda c: (abs(c[0] - drone.position[0]) + abs(c[1] - drone.position[1]), c))]
                blocker.ready = True
                at[blocker.route[0]] = blocker


def cheb(a, b):
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))



def steps_between(a, b, eight=False):
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    return max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy) if eight else dx + dy


class Inflate(BasePlanner):
    """Bottom-up mine inflation, ported from the Minefield Scan Planner artifact ("inflate until disconnected, back off one").

    Kopt is the widest level that still connects on the optimistic map; Lexp the
    widest level whose whole band (cells within k - 1 of the path) has been seen
    and found clear. While Lexp < Kopt the drones explore level k, picked by
    bisecting the range Lexp + 1 .. Kopt: plan the shortest level-k path on the
    optimistic map and scan every unseen cell of its band. A mine turning up
    replans; a band seen all clear raises Lexp. Once Lexp reaches Kopt, the
    level above is already cut by seen mines, so Lexp is the optimum.

    With perfect sensing the artifact's prove and certify phases have nothing
    left to do (a seen cell is certain), so they are folded into that stop. Its
    one-drone fallback team is left out.

    Drones pick work with the artifact's leg planner (planNeedLeg): from each of
    the CANDIDATES nearest open band cells, and from where the drone is, try a
    straight leg in each direction, extended until LEG_GAP cells in a row add
    nothing, and fly the best-scoring one, claiming the cells it will see.
    Three settings (see SETTINGS) change how:

    SCORE      "artifact": cells the leg sees / (leg ticks + 1), ignoring the trip there.
               "travel": cells seen on the trip and the leg / (trip + leg ticks + 1). The trip
               takes whichever of its two L-shaped routes sees more open cells.
    SHARE      how drones split the band:
               "greedy"  each drone that runs out of work takes its best leg, in index order
               "global"  among the drones out of work, the best (drone, leg) pair goes first, repeatedly
               "finish"  global, then all four drones' jobs are re-matched if that brings the
                         last finish forward by more than the cost of the switches
               "slabs"   drone i owns rows [i*H/4, (i+1)*H/4) for the whole run
               "zones"   the band is cut into four equal stretches along the path, re-cut when the path changes
               "blocks"  BLOCK_ROWS-row blocks handed out from the start end, one per drone at a time
               In the last three a drone with nothing left in its share helps anywhere.
               "halves"  each side of the path (see SIDE_WEIGHT) is cut in two along the path; of the two
                         drones on that side, the one nearer the start takes the near stretch
    HOLD_PATH  keep the current path while its level is unchanged and no mine lies in its band,
               instead of re-running A* on every new mine.
    SIDE_WEIGHT  None: off. Otherwise drones 0 and 1 belong to the left side and 2 and 3 to the right,
               and cells on the other side count only this much in a leg's value. A drone with
               nothing left on its own side helps anywhere at full weight.
    SIDE_MODE  what the sides are: "path" takes a cell's side against the path cell nearest it,
               facing along the path; "map" splits the field at its middle column.
    LEVEL      which level to test next between Lexp + 1 and Kopt: "bisect" (the artifact's default,
               the middle), "top" (Kopt first: optimistic) or "bottom" (Lexp + 1: cautious).
    EXPLORE    only matters when cells need more than one clean pass (passesNeeded > 1):
               "one"  one clean pass counts a cell as clear while bisecting levels; once the
                      width is settled, only the final path's band is re-flown to passesNeeded
               "all"  a level only counts as explored once its whole band has passesNeeded passes
               A mine found on a later pass can cut a level already counted as explored; Lexp
               then drops back to the widest level that still connects.

    Limited comms (comms.py): orders get through every few ticks, so a drone that finishes a short
    leg hovers until the next one arrives. Three settings keep it busy (all off by default):
    QUEUE      legs per order: after its first leg a drone gets QUEUE - 1 more, each picked
               greedily from where the one before ends, claiming its cells.
    REFILL     tops the queue back up to QUEUE legs as the planner learns (from readings) that
               a queued leg is done, appending to the order instead of replacing it, so the
               drone never sees its work run out.
    FALLBACK   unclaimed legs over the drone's own share (see SHARE) appended after its claimed
               legs: once its claimed work is done the drone keeps scanning its share from what
               the planner knew when it sent the order, instead of hovering. Another drone may
               be given the same cells; the planner only counts what reports bring back.
    """

    CANDIDATES = 14    # artifact default `candidates`
    LEG_GAP = 6        # artifact default `legGap`
    SWITCH_COST = 2    # "finish" sharing: ticks charged per drone that changes job
    BLOCK_ROWS = 15    # "blocks" sharing (artifact default `blockRows`)

    SCORE = "artifact"
    SHARE = "greedy"
    HOLD_PATH = False
    SIDE_WEIGHT = None
    SIDE_MODE = "path"
    EXPLORE = "one"
    LEVEL = "bisect"
    QUEUE = 1
    REFILL = False
    FALLBACK = 0
    SETTINGS = {
        "SCORE": ("artifact", "travel"),
        "SHARE": ("greedy", "global", "finish", "slabs", "zones", "blocks", "halves"),
        "HOLD_PATH": (False, True),
        "SIDE_WEIGHT": (None, 0.0, 0.05, 0.1, 0.2, 0.25, 0.5),
        "SIDE_MODE": ("path", "map"),
        "EXPLORE": ("one", "all"),
        "LEVEL": ("bisect", "top", "bottom"),
        "QUEUE": (1, 2, 3, 4, 6),
        "REFILL": (False, True),
        "FALLBACK": (0, 2, 4, 8),
    }
    # For the visualizer: setting -> (title, what it does, {option: (shown as, what that option does)})
    SETTING_HELP = {
        "SCORE": ("score", "How a drone ranks the legs it could fly next.", {
            "artifact": ("artifact", "New cells per tick of the leg itself. The trip there costs nothing."),
            "travel": ("travel", "New cells per tick, counting the trip there and the cells seen on the way."),
        }),
        "SHARE": ("sharing", "How the four drones split the band.", {
            "greedy": ("greedy", "An idle drone takes its best leg. Lower-numbered drones pick first."),
            "global": ("global", "Idle drones bid, and the best drone-and-leg pair goes out first."),
            "finish": ("finish", "Like global, then all four swap jobs if that brings the last finish forward."),
            "slabs": ("slabs", "Each drone owns a fixed quarter of the rows for the whole run."),
            "zones": ("zones", "The band is cut into four equal stretches along the path, re-cut when the path moves."),
            "blocks": ("blocks", "Drones claim 15-row blocks one at a time, starting from the start end."),
            "halves": ("halves", "Each side of the path is cut in two along its length, one drone per piece."),
        }),
        "HOLD_PATH": ("hold path", "Whether a new mine that misses the path still triggers a fresh A* search.", {
            False: ("off", "Search again on every new mine."),
            True: ("on", "Keep the path until a mine lands in its band or the level changes."),
        }),
        "SIDE_WEIGHT": ("side weight", "Drones 0 and 1 favour the left side of the path, drones 2 and 3 the right.", {
            None: ("off", "No preference. Either side counts the same."),
            0.0: ("0", "A drone ignores the other side until its own side runs out."),
            0.05: ("0.05", "Cells on the other side count a twentieth as much."),
            0.1: ("0.1", "Cells on the other side count a tenth as much."),
            0.2: ("0.2", "Cells on the other side count a fifth as much."),
            0.25: ("0.25", "Cells on the other side count a quarter as much."),
            0.5: ("0.5", "Cells on the other side count half as much."),
        }),
        "SIDE_MODE": ("sides by", "What left and right mean for side weight and halves.", {
            "path": ("path", "Left or right of the path, facing the way it heads at the nearest path cell."),
            "map": ("map", "The left or right half of the field, split at the middle column."),
        }),
        "EXPLORE": ("explore", "How many clean passes a band needs while testing levels. Only matters with noisy sensing.", {
            "one": ("one", "One pass while testing levels, then re-fly only the final path's band."),
            "all": ("all", "Every band tested gets the full number of passes."),
        }),
        "LEVEL": ("level", "Which clearance to test next, between the widest proven and the widest still possible.", {
            "bisect": ("bisect", "The middle of the range, halving it each time."),
            "top": ("top", "The widest still possible, hoping it holds."),
            "bottom": ("bottom", "One above the widest proven, climbing step by step."),
        }),
        "QUEUE": ("queue", "Legs sent to a drone in one order. More legs keep it busy when orders get through rarely.", {
            1: ("1", "One leg at a time, as before."),
            2: ("2", "Two legs per order, the second picked from where the first ends."),
            3: ("3", "Three legs per order."),
            4: ("4", "Four legs per order."),
            6: ("6", "Six legs per order."),
        }),
        "REFILL": ("refill", "Whether the planner tops up a drone's queue as legs finish, instead of waiting for it to run dry.", {
            False: ("off", "A new order only once the drone has finished or lost all its legs."),
            True: ("on", "Add a leg to the end of the order each time the reports show one is done."),
        }),
        "FALLBACK": ("fallback", "Unclaimed legs over the drone's own share, flown when its claimed legs are done.", {
            0: ("off", "A drone with no claimed legs left hovers until a new order arrives."),
            2: ("2", "Two extra legs over its share."),
            4: ("4", "Four extra legs over its share."),
            8: ("8", "Eight extra legs over its share."),
        }),
    }

    def __init__(self, grid, drones, mines):
        super().__init__(grid, drones, mines)
        self.Kopt = 0
        self.Lexp = 0
        self.k = 0
        self.need = set()     # unseen cells in the band of the level-k path
        self.claims = {}      # need cell -> index of the drone whose leg will see it
        self.legs = {}        # drone index -> cells still to fly to (trip corner, leg start, leg end)
        self.legStart = {}    # drone index -> where its leg's scanning starts
        self.mineCount = 0    # mine set version at the last decide(); a change means replan
        self.zoneOf = {}      # "zones": need cell -> zone
        self.droneZone = {}   # "zones": drone index -> zone
        self.droneBlock = {}  # "blocks": drone index -> block it is sweeping
        self.trips = {}       # drone index -> cells of its latest trip to a leg, oldest first (for the visualizer)
        self.sideOf = {}      # band cell -> -1 left of the path, 1 right of it, 0 on it
        self.progress = {}    # band cell -> index of the path cell nearest it
        self.halfOf = {}      # "halves": band cell -> drone index
        self.certifying = False  # re-flying the final path's band to passesNeeded (EXPLORE "one")
        self.legFlags = {}    # QUEUE / FALLBACK: drone index -> scan flag of each cell in legs (see orders())
        self.queue = {}       # QUEUE / FALLBACK: drone index -> cells claimed by each leg of its order, in flying order

    def queued(self):
        """True when orders can hold several legs (QUEUE, REFILL or FALLBACK on)."""
        return self.QUEUE > 1 or self.FALLBACK > 0 or self.REFILL

    def assign(self):
        self.decide()
        if not self.done:
            self.move_drones()

    def parked(self, drone):
        return not self.legs.get(drone.index)

    # ---------------- Levels and the path

    def decide(self):
        """Re-picks the level to explore and its path, or declares the answer."""
        self.mineCount = self.mine_version()
        self.replans += 1
        optimistic = self.optimistic_dist()
        eight = self.eightWay
        self.Kopt = self.capped(clearance.max_width(optimistic, self.start, eight))
        if self.Lexp:  # a mine found on a later pass can cut a level already counted as explored
            explored = self.pessimistic_dist(self.explore_passes())
            while self.Lexp and not clearance.connects(explored, self.Lexp, self.start, eight):
                self.Lexp -= 1
        self.certifying = False
        oldPath = self.path
        while True:
            if self.Lexp >= self.Kopt:
                if self.Kopt and self.explore_passes() < self.passesNeeded and self.start_certifying():
                    break
                self.finish(self.Kopt)
                return
            k = {"top": self.Kopt, "bottom": self.Lexp + 1}.get(self.LEVEL, math.ceil((self.Lexp + 1 + self.Kopt) / 2))
            keep = self.HOLD_PATH and self.path and k == self.k and all(optimistic[y, x] >= k for x, y in self.path)
            if not keep:
                self.path = clearance.shortest_path(optimistic, k, self.start, eight)
            self.k = self.pathWidth = k
            self.need = self.band_need(self.explore_passes())
            if self.need:
                break
            self.Lexp = k  # the band is already all seen and clear
        # Drones keep flying their legs, as in the artifact; one whose claimed cells all drop out picks a new leg
        self.claims = {cell: i for cell, i in self.claims.items() if cell in self.need}
        if self.path != oldPath or not self.sideOf:
            self.map_band()
            if self.SHARE == "zones":
                self.split_zones()
            if self.SHARE == "halves":
                self.split_halves()

    def explore_passes(self):
        """Clean passes a band needs while levels are being tested."""
        return 1 if self.EXPLORE == "one" else self.passesNeeded

    def band_need(self, passes):
        """Cells of the current path's band with fewer than `passes` clean readings."""
        band = clearance.band(self.path, self.k, self.grid.width, self.grid.height, self.eightWay)
        return {cell for cell in band if self.looks(cell) < passes}

    def start_certifying(self):
        """EXPLORE "one", width settled at Kopt: re-fly the band of a path explored clear at that level. False if nothing is left to fly."""
        path = clearance.shortest_path(self.pessimistic_dist(1), self.Kopt, self.start, self.eightWay)
        if not path:
            return False
        self.path, self.k, self.pathWidth = path, self.Kopt, self.Kopt
        self.need = self.band_need(self.passesNeeded)
        self.certifying = bool(self.need)
        return self.certifying

    def plan(self, tick=0):
        if self.done:
            return
        if self.mine_version() != self.mineCount:
            self.decide()
        else:
            passes = self.passesNeeded if self.certifying else self.explore_passes()
            self.need = {cell for cell in self.need if self.looks(cell) < passes}
            self.claims = {cell: i for cell, i in self.claims.items() if cell in self.need}
            if not self.need:
                if not self.certifying:
                    self.Lexp = self.k
                self.decide()
        if not self.done:
            self.move_drones()

    # ---------------- Handing out work

    def drone_died(self, drone):
        """A dead drone's claimed cells go back to the pool."""
        self.claims = {cell: i for cell, i in self.claims.items() if i != drone.index}
        self.legs.pop(drone.index, None)
        self.legFlags.pop(drone.index, None)
        self.queue.pop(drone.index, None)
        super().drone_died(drone)

    def move_drones(self):
        busy = {i for i in self.claims.values()}
        needy, refill = [], []
        soft = {}  # FALLBACK: drone index -> (legs, flags, queue) of an order with only unclaimed legs left, kept if nothing new turns up
        for drone in self.drones:
            points = self.legs.get(drone.index, [])
            while points and self.reached(drone, points[0]):
                points.pop(0)
            flags = self.legFlags.get(drone.index)
            if flags is not None and len(flags) > len(points):
                del flags[:len(flags) - len(points)]
            stalled = self.stalled(drone)
            if not points or drone.index not in busy or stalled:  # a stalled drone's claims go back to the pool
                if points and self.FALLBACK and not stalled:
                    soft[drone.index] = (points, flags, self.queue.get(drone.index))
                self.claims = {cell: i for cell, i in self.claims.items() if i != drone.index}
                self.legs[drone.index] = []
                self.legFlags.pop(drone.index, None)
                self.queue.pop(drone.index, None)
                if not (stalled or drone.paused):  # a pausing drone gets no new work
                    needy.append(drone)
            elif self.REFILL:
                refill.append(drone)
        if needy:
            self.hand_out(needy)
            if self.queued():
                self.queue_up(needy, soft)
        for drone in refill:  # top the order back up to QUEUE claimed legs, appending to it
            records = [r for r in self.queue.get(drone.index, []) if any(self.claims.get(c) == drone.index for c in r)]
            self.queue[drone.index] = records
            if len(records) < self.QUEUE:
                self.extend_order(drone, self.QUEUE - len(records), claim=True)
        for drone in self.drones:  # extend each drone's trip while it is still on its way to its leg
            points = self.legs.get(drone.index)
            if points and self.legStart.get(drone.index) in points:
                trip = self.trips.setdefault(drone.index, [])
                if not trip or trip[-1] != drone.position:
                    trip.append(drone.position)
        for drone in self.drones:
            points = self.legs.get(drone.index)
            flags = self.legFlags.get(drone.index)
            if self.scanSlow > 1 and points and flags is not None and len(flags) == len(points):  # a queued order: per-cell flags
                near = max(abs(drone.position[0] - points[0][0]), abs(drone.position[1] - points[0][1])) == 1
                drone.set_scanning(flags[0] is True or (flags[0] == "enter" and near))
            elif self.scanSlow > 1:  # the trip to a leg is blind; the step into the leg's start and the leg itself scan
                start = self.legStart.get(drone.index)
                entering = bool(points) and points[0] == start and max(abs(drone.position[0] - start[0]), abs(drone.position[1] - start[1])) == 1
                drone.set_scanning(bool(points) and (start not in points or entering))
            if points:
                self.step_towards(drone, points[0])
            else:
                drone.route = []

    def hand_out(self, needy):
        if self.SHARE in ("global", "finish"):
            left = list(needy)
            while left:
                offers = [(leg["score"], -d.index, d, leg) for d in left for leg in [self.best_leg(d, self.open_cells(d))] if leg]
                if not offers:
                    break
                _, _, drone, leg = max(offers, key=lambda o: (o[0], o[1]))
                self.take(drone, leg)
                left.remove(drone)
            if self.SHARE == "finish":
                self.rematch()
        else:
            for drone in needy:
                leg = self.best_leg(drone, self.open_cells(drone))
                if leg:
                    self.take(drone, leg)

    def orders(self, drone):
        points = self.legs.get(drone.index) or []
        flags = self.legFlags.get(drone.index)
        if flags is not None and len(flags) == len(points):  # a queued order carries a flag per cell
            return list(zip(points, flags))
        start = self.legStart.get(drone.index)
        if start not in points:
            return [(cell, True) for cell in points]
        k = points.index(start)
        return [(cell, False if j < k else "enter" if j == k else True) for j, cell in enumerate(points)]

    def appends(self):
        """True if this planner may lengthen a drone's order in place (REFILL): the comms link then keeps its order id."""
        return bool(self.REFILL)

    def order_done(self, drone):
        self.legs[drone.index] = []
        self.legFlags.pop(drone.index, None)
        self.queue.pop(drone.index, None)

    def take(self, drone, leg):
        drone.new_pass()  # a fresh leg is a fresh pass, as in the artifact
        drone.orderCount += 1
        for cell in leg["seen"]:
            self.claims[cell] = drone.index
        points = []
        for cell in (leg["corner"], leg["start"], leg["end"]):
            if cell is not None and cell != drone.position and (not points or points[-1] != cell):
                points.append(cell)
        self.legs[drone.index] = points
        self.legStart[drone.index] = leg["start"]
        if self.queued():
            self.legFlags[drone.index] = [scan for _, scan in self.orders_of(points, leg["start"])]
            self.queue[drone.index] = [set(leg["seen"])]
        if leg["start"] != drone.position:
            self.trips[drone.index] = [drone.position]  # a new trip begins; a leg starting here keeps the last one

    @staticmethod
    def orders_of(points, start):
        """[(cell, scan)] for one leg's points: blind on the trip, "enter" at the leg's start, scanning along the leg."""
        if start not in points:
            return [(cell, True) for cell in points]
        k = points.index(start)
        return [(cell, False if j < k else "enter" if j == k else True) for j, cell in enumerate(points)]

    # ---------------- Queued orders (QUEUE, REFILL, FALLBACK)

    def queue_up(self, needy, soft):
        """After hand_out: each needy drone that got a leg gets QUEUE - 1 more claimed legs, then FALLBACK unclaimed ones.
        One that got nothing keeps its old unclaimed legs (FALLBACK), or gets fresh unclaimed legs over its share."""
        for drone in needy:
            i = drone.index
            if self.legs.get(i):
                if i not in self.legFlags:  # "finish" re-matched it onto another drone's leg
                    self.legFlags[i] = [scan for _, scan in self.orders_of(self.legs[i], self.legStart.get(i))]
                    self.queue[i] = [{c for c, j in self.claims.items() if j == i}]
                self.extend_order(drone, self.QUEUE - 1, claim=True)
                self.extend_order(drone, self.FALLBACK, claim=False)
            elif i in soft:
                points, flags, records = soft[i]
                self.legs[i] = points
                if flags is not None:
                    self.legFlags[i] = flags
                if records is not None:
                    self.queue[i] = records
            elif self.FALLBACK and not drone.paused:
                self.legFlags[i], self.queue[i] = [], []
                self.extend_order(drone, self.FALLBACK, claim=False)
                if self.legs.get(i):
                    drone.new_pass()
                    drone.orderCount += 1
                    self.legStart[i] = None
                else:
                    self.legFlags.pop(i, None)
                    self.queue.pop(i, None)

    def next_leg(self, drone, exclude):
        """The leg a drone would take next over its open cells, leaving out `exclude` (queued orders)."""
        return self.best_leg(drone, self.open_cells(drone) - exclude)

    def extend_order(self, drone, n, claim):
        """Appends up to n legs to the drone's order, each picked greedily from where the order so far ends.
        claim: the legs claim the cells they will see; else they are fallback legs that claim nothing."""
        if n <= 0:
            return
        i = drone.index
        points = self.legs.setdefault(i, [])
        flags = self.legFlags.setdefault(i, [scan for _, scan in self.orders_of(points, self.legStart.get(i))])
        records = self.queue.setdefault(i, [])
        saved, taken = drone.position, set()
        try:
            drone.position = points[-1] if points else saved  # plan from where the drone will be
            for _ in range(n):
                leg = self.next_leg(drone, taken)
                if not leg:
                    break
                for cell, scan in ((leg["corner"], False), (leg["start"], "enter"), (leg["end"], True)):
                    if cell is not None and cell != drone.position and (not points or points[-1] != cell):
                        points.append(cell)
                        flags.append(scan)
                if claim:
                    for cell in leg["seen"]:
                        self.claims[cell] = i
                    records.append(set(leg["seen"]))
                else:
                    taken |= leg["seen"]
                drone.position = leg["end"]
        finally:
            drone.position = saved

    def open_cells(self, drone):
        """Unclaimed need cells this drone should work on: its share, or everything open if its share is done."""
        open_ = {cell for cell in self.need if cell not in self.claims}
        if self.SHARE == "slabs":
            n = len(self.drones)
            lo, hi = drone.index * self.grid.height // n, (drone.index + 1) * self.grid.height // n
            mine = {c for c in open_ if lo <= c[1] < hi}
        elif self.SHARE == "zones":
            zone = self.droneZone.get(drone.index)
            mine = {c for c in open_ if self.zoneOf.get(c) == zone}
        elif self.SHARE == "blocks":
            mine = self.block_cells(drone, open_)
        elif self.SHARE == "halves":
            side = self.drone_side(drone)
            mine = {c for c in open_ if self.halfOf.get(c) == drone.index} or {c for c in open_ if self.side_of(c) == side}
        else:
            return open_
        return mine or open_

    def map_band(self):
        """For every band cell, the nearest path cell and which side of the path it is on."""
        h = self.k - 1
        nearest = {}  # cell -> (distance, path index)
        for i, (x, y) in enumerate(self.path):
            for yy in range(y - h, y + h + 1):
                reach = h if self.eightWay else h - abs(yy - y)
                for xx in range(x - reach, x + reach + 1):
                    d = max(abs(xx - x), abs(yy - y)) if self.eightWay else abs(xx - x) + abs(yy - y)
                    if (xx, yy) not in nearest or d < nearest[(xx, yy)][0]:
                        nearest[(xx, yy)] = (d, i)
        last = len(self.path) - 1
        self.sideOf, self.progress = {}, {}
        for cell, (_, i) in nearest.items():
            ax, ay = self.path[max(0, i - 1)]
            bx, by = self.path[min(last, i + 1)]
            px, py = self.path[i]
            cross = (bx - ax) * (cell[1] - py) - (by - ay) * (cell[0] - px)  # > 0: right of the way the path heads (y grows down)
            self.sideOf[cell] = (cross > 0) - (cross < 0)
            self.progress[cell] = i

    def side_of(self, cell):
        """-1 left, 1 right, 0 on the line: against the path's local heading, or the field's middle column (SIDE_MODE)."""
        if self.SIDE_MODE == "map":
            return -1 if cell[0] < self.grid.width // 2 else 1
        return self.sideOf.get(cell, 0)

    def drone_side(self, drone):
        return -1 if drone.index < len(self.drones) // 2 else 1

    def split_halves(self):
        """"halves": each side's band cells cut at the middle of the path; the pair's drone nearer the start takes the near part."""
        self.halfOf = {}
        for side in (-1, 1):
            pair = [d for d in self.drones if self.drone_side(d) == side]
            cells = sorted((c for c in self.need if self.side_of(c) in (side, 0)), key=lambda c: (self.progress.get(c, 0), c))
            if not cells or not pair:
                continue

            def along(drone):
                return min(range(len(self.path)), key=lambda i: self.steps(self.path[i], drone.position))
            pair.sort(key=lambda d: (along(d), d.index))
            for i, cell in enumerate(cells):
                self.halfOf.setdefault(cell, pair[min(len(pair) - 1, i * len(pair) // len(cells))].index)

    def split_zones(self):
        """Cuts the band into one stretch per drone along the path, equal in unseen cells, and matches drones to them in order."""
        h = self.k - 1
        progress = {}
        for i, (x, y) in enumerate(self.path):
            for yy in range(y - h, y + h + 1):
                reach = h if self.eightWay else h - abs(yy - y)
                for xx in range(x - reach, x + reach + 1):
                    progress.setdefault((xx, yy), i)
        cells = sorted(self.need, key=lambda c: (progress.get(c, 0), c))
        n = len(self.drones)
        self.zoneOf = {cell: min(n - 1, i * n // max(1, len(cells))) for i, cell in enumerate(cells)}

        def along(drone):  # index of the path cell nearest the drone
            return min(range(len(self.path)), key=lambda i: self.steps(self.path[i], drone.position))
        for zone, drone in enumerate(sorted(self.drones, key=lambda d: (along(d), d.index))):
            self.droneZone[drone.index] = zone

    def block_cells(self, drone, open_):
        """"blocks": the open cells of the block this drone is sweeping, claiming the next one from the start end when it is done."""
        rows = self.BLOCK_ROWS
        counts = collections.Counter(c[1] // rows for c in open_)
        block = self.droneBlock.get(drone.index)
        if block is None or not counts.get(block):
            owned = {b for i, b in self.droneBlock.items() if i != drone.index}
            order = sorted(counts, reverse=True)  # the start is the bottom row, so higher block numbers come first
            free = [b for b in order if b not in owned]
            block = free[0] if free else (max(counts, key=lambda b: (counts[b], b)) if counts else None)
            self.droneBlock[drone.index] = block
        return {c for c in open_ if c[1] // rows == block}

    def rematch(self):
        """"finish": re-matches every drone to the jobs in hand if that brings the last finish forward.

        A job is a drone's remaining work: from its leg's start if it is still on
        the way there, else from where it is now, through the rest of the leg. A
        drone's finish is its trip to the job plus the job, plus SWITCH_COST if
        it is not the job's owner.
        """
        jobs = []  # (owner index, resume cell, cells after it, length from the resume cell)
        for drone in self.drones:
            points = self.legs.get(drone.index)
            if not points:
                continue
            start = self.legStart[drone.index]
            if start in points:
                rest = points[points.index(start) + 1:]
                resume = start
            else:
                rest, resume = points, drone.position
            length = sum(self.steps(a, b) for a, b in zip([resume] + rest, rest))
            jobs.append((drone.index, resume, rest, length))
        if not jobs:
            return
        byIndex = {d.index: d for d in self.drones}
        current = max(self.steps(byIndex[o].position, r) + length for o, r, _, length in jobs)
        best, bestTime = None, current
        for drones in itertools.permutations(self.drones, len(jobs)):
            # a job whose every remaining point is where the new drone already stands would leave it nothing to fly
            # (it would then sit still and never re-read those cells), so a hand-over like that isn't allowed
            if any(d.index != o and all(c == d.position for c in [r] + rest) for d, (o, r, rest, _) in zip(drones, jobs)):
                continue
            time = max(self.steps(d.position, r) + length + (self.SWITCH_COST if d.index != o else 0)
                       for d, (o, r, _, length) in zip(drones, jobs))
            if time < bestTime:
                best, bestTime = drones, time
        if best is None:
            return
        owned = collections.defaultdict(list)
        for cell, i in self.claims.items():
            owned[i].append(cell)
        newLegs, newStarts, newClaims = {}, {}, {}
        for drone, (owner, resume, rest, _) in zip(best, jobs):
            newLegs[drone.index] = [c for c in [resume] + rest if c != drone.position] or []
            newStarts[drone.index] = resume
            for cell in owned[owner]:
                newClaims[cell] = drone.index
        self.legs = {d.index: newLegs.get(d.index, []) for d in self.drones}
        self.legStart = newStarts
        self.claims = newClaims
        if self.queued():  # queued orders were swapped whole: one record of claims per drone, flags from the leg start
            self.legFlags, self.queue = {}, {}

    # ---------------- Scoring legs

    def best_leg(self, drone, cells):
        """The best leg for the drone over `cells`, as {score, corner, start, end, seen}; None if there is nothing to see."""
        if not cells:
            return None
        here = drone.position
        travel = self.SCORE == "travel"
        weight = {}  # cell -> its worth in a leg's value; cells not listed are worth 1
        if self.SIDE_WEIGHT is not None:
            side = self.drone_side(drone)
            other = {c for c in cells if self.side_of(c) == -side}
            if len(other) < len(cells):  # something left on its own side: the other side is discounted
                weight = dict.fromkeys(other, self.SIDE_WEIGHT)
        pool = [c for c in cells if c not in weight] or list(cells)  # start legs from own-side cells when there are any
        # never start a leg where another drone sits: it can't be reached, and "next to a parked drone" would count it
        # as flown without anything being read (a livelock once cells need more than one pass)
        occupied = self.blocked_cells(drone)  # with minSep > 1, also cells too close to another drone
        noFly = self.grid.noFly  # legs stop at known obstacles
        pool = [c for c in pool if c not in occupied and c not in noFly]
        nearest = sorted(pool, key=lambda c: (self.steps(here, c), c[1], c[0]))[:self.CANDIDATES]

        def value(found):
            return sum(weight.get(c, 1) for c in found)
        slow = max(1, self.scanSlow)  # ticks per cell along a leg
        best = None
        for start in nearest + [here]:
            trip, corner = self.steps(here, start), None
            seenOnTrip = set()
            if travel and trip and self.scanSlow <= 1:  # with slow scanning the trip is blind and sees nothing
                if self.eightWay:  # the drone flies diagonally first, then straight
                    seenOnTrip = self.seen_along([here, start], cells)
                else:
                    options = []
                    for c in {(start[0], here[1]), (here[0], start[1])}:
                        options.append((len(seen := self.seen_along([here, c, start], cells)), c, seen))
                    _, corner, seenOnTrip = max(options, key=lambda o: (o[0], o[1]))
            for ux, uy in NEIGHBOURS:
                x, y = start
                seen, k, last = set(), 0, 0
                # when cells may need re-reading, a leg stops short of another drone (else a leg ending on a parked drone
                # counts as flown without a reading and repeats forever); kept off otherwise so old results stay identical
                while self.grid.in_bounds(x, y) and (x, y) not in noFly and not (self.rereads and (x, y) in occupied):
                    gain = self.footprint(x, y) & cells - seen - seenOnTrip
                    if (x, y) == here and k == 0:
                        gain = set()  # cells around a drone that hasn't moved can't be read again
                    if gain:
                        seen |= gain
                        last = k
                    if k - last >= self.LEG_GAP:
                        break
                    k += 1
                    x, y = x + ux, y + uy
                if not seen and not seenOnTrip:
                    continue
                if travel:
                    score = (value(seen) + value(seenOnTrip)) / (trip + last * slow + 1)
                elif seen:
                    score = value(seen) / (last * slow + 1)  # the artifact scores a leg without its trip
                else:
                    continue
                if score <= 0:
                    continue
                if best is None or score > best["score"]:
                    best = {"score": score, "corner": corner, "start": start,
                            "end": (start[0] + ux * last, start[1] + uy * last), "seen": seen | seenOnTrip}
        return best

    def footprint(self, x, y):
        r = self.sight
        return {(xx, yy) for yy in range(y - r, y + r + 1) for xx in range(x - r, x + r + 1)}

    def seen_along(self, points, cells):
        """Cells of `cells` the drone sees flying straight from point to point."""
        seen = set()
        x, y = points[0]
        for tx, ty in points[1:]:
            while True:
                seen |= self.footprint(x, y) & cells
                if (x, y) == (tx, ty):
                    break
                x += (tx > x) - (tx < x)
                y += (ty > y) - (ty < y)
        return seen


class Sweeps:
    """Lawnmower sweeps, shared by Boustrophedon and SweepBand.

    The field is cut into lanes 3 cells wide (one drone's view), split into four
    contiguous groups, one per drone, left to right. Each drone flies its lanes
    end to end, snaking up one and down the next, nearest lane first. Waypoints
    are (cell, scan) pairs: the drone travels to a lane's first end and scans
    along it to the other (which only differs when scanning is slow).
    """

    def build_lanes(self):
        width = self.grid.width
        r = self.sight
        centres = sorted({min(cx, width - 1 - r) for cx in range(r, width + r, self.lane_pitch())})  # so the views tile the width
        n = len(self.drones)
        self.lanes = {}  # drone index -> lane centres it sweeps
        for k, drone in enumerate(sorted(self.drones, key=lambda d: d.position[0])):
            self.lanes[drone.index] = centres[k * len(centres) // n:(k + 1) * len(centres) // n]
        self.waypoints = {d.index: self.sweep(d) for d in self.drones}  # drone index -> (cell, scan) still to fly to

    def sweep(self, drone):
        """One sweep of the drone's lanes from where it is, nearest lane first."""
        lanes = self.lanes[drone.index]
        if abs(lanes[-1] - drone.position[0]) < abs(lanes[0] - drone.position[0]):
            lanes = lanes[::-1]
        height = self.grid.height
        points, y = [], drone.position[1]
        for cx in lanes:
            end = 0 if y > (height - 1) / 2 else height - 1
            points += [((cx, y), False), ((cx, end), True)]
            y = end
        return points

    def orders(self, drone):
        return list(self.waypoints.get(drone.index) or [])

    def order_done(self, drone):
        self.waypoints[drone.index] = []

    def drone_died(self, drone):
        """The dead drone's lanes and the rest of its sweep go to the nearest live drone."""
        self.hand_over(drone, lanes=True)
        super().drone_died(drone)

    def hand_over(self, drone, lanes=False):
        """Appends the rest of `drone`'s sweep (from where it is) to the nearest other drone that isn't pausing."""
        points = self.waypoints.get(drone.index)
        others = [d for d in self.drones if d is not drone]
        if not others:
            return
        heir = min(others, key=lambda d: (d.paused, self.steps(d.position, drone.position), d.index))
        if points and self.drift and (self.grid.noFly or self.belief) and self.waypoints.get(heir.index):
            # drift with mop-up (bous): pauses passed whole sweep lists back and forth between drones that stalled in
            # turn, each handover appending to a list that already held work, until one drone held ~1000 waypoints of
            # repeated sweeps and the rest re-swept on their own. The proof goes by readings, and mop_up sends drones
            # to whatever is left unread, so the rest of the stalled drone's sweep is dropped when the heir is busy.
            self.waypoints[drone.index] = []
            points = None
        if points:
            (ex, ey), scan = points[0]
            x, y = drone.position
            if scan and ex == x and ey != y:
                # part way along a lane, read up to here: the heir starts on the next lane cell (not the drone's own cell,
                # which it could only reach next to, a column off) and scans on to the lane's end
                points = [((x, y + (1 if ey > y else -1)), False)] + points
            self.waypoints[heir.index] += points
            self.waypoints[drone.index] = []
        if lanes:  # repeat sweeps (several passes) cover the dead drone's lanes too
            self.lanes[heir.index] = sorted(self.lanes[heir.index] + self.lanes.pop(drone.index, []))

    def fly_sweeps(self, again):
        """Moves each drone along its sweep; a drone that finishes starts another if `again`."""
        for drone in self.drones:
            if self.stalled(drone) and self.waypoints[drone.index]:
                self.hand_over(drone)
        for drone in self.drones:
            points = self.waypoints[drone.index]
            while points and self.reached(drone, points[0][0]):
                points.pop(0)
            if not points and again and not drone.paused and not self.stalled(drone):
                points += self.sweep(drone)
                drone.orderCount += 1
                while points and self.reached(drone, points[0][0]):
                    points.pop(0)
            if self.scanSlow > 1:
                drone.set_scanning(bool(points) and points[0][1])
            if points:
                self.step_towards(drone, points[0][0])
            else:
                drone.route = []


class Boustrophedon(Sweeps, BasePlanner):
    """Baseline lawnmower: no knowledge of the path is used to steer.

    Flies the sweeps in Sweeps, checking every tick whether the answer is
    proven and stopping as soon as it is. When cells need more than one clean
    pass, a drone that finishes its sweep starts another over the same lanes.
    """

    MOP_SHARE = 0.02  # belief: once fewer than this share of the field's cells are still uncertain, drones mop up instead of re-sweeping
    LINK_CHAIN = 8    # drift + limited comms: cells per one-at-a-time visit order (see chain())

    def __init__(self, grid, drones, mines):
        super().__init__(grid, drones, mines)
        self.waypoints = {}
        self.sweepCount = {}  # obstacles: drone index -> sweeps it has started
        self.mopping = {}     # obstacles / belief: drone index -> True once it visits unread cells one at a time
        self.sweepStart = {}  # obstacles and belief: drone index -> uncertain cells when it started its latest sweep

    def parked(self, drone):
        return not self.waypoints.get(drone.index)

    def assign(self):
        self.build_lanes()
        self.plan()

    def plan(self, tick=0):
        if self.done or self.check_proven():
            return
        mop = bool(self.grid.noFly) or self.belief
        if mop:
            self.mop_up()
        # with drift every drone can finish with no proof (cells unrecorded)
        self.fly_sweeps(again=(self.passesNeeded > 1 and not mop) or not any(self.waypoints.values()))

    def mop_up(self):
        """Obstacles: lanes detour round them and can miss cells, so once a drone has flown its passesNeeded sweeps it
        visits the nearest cell still short of readings, one at a time, until the answer is proven.

        Belief (Sim.detect): a cell can need many readings (a hard-region cell read at the footprint's edge gains little
        per reading) or lose its certification, so drones keep re-sweeping while many cells are uncertain, then mop up
        the last few (MOP_SHARE of the field) instead of re-flying the whole field for them."""
        uncertain = None
        for drone in self.drones:
            points = self.waypoints[drone.index]
            while points and self.reached(drone, points[0][0]):
                points.pop(0)
            if points or (self.drift and self.stalled(drone)):
                # a stalled drone gets no new work: fly_sweeps would hand it straight on to another drone, every tick
                # while it stays stalled (with limited comms its reported `stuck` is stale between reports), and two
                # drones stalling in turn passed ever-growing sweep lists back and forth, so nobody ever mopped up
                continue
            count = self.sweepCount.get(drone.index, 1)
            if not self.mopping.get(drone.index):
                if self.belief and uncertain is None:
                    mines = self.mine_mask()
                    uncertain = int(((self.looks_mask() < self.passesNeeded) & ~mines).sum())
                    unread = ~self.seen_mask() & ~mines
                if self.belief and unread.any():
                    # cells no sweep has read (its lanes detoured round an obstacle, and re-sweeps detour the same way): visit them
                    taken = {self.waypoints[d.index][0][0] for d in self.drones if d is not drone and self.waypoints[d.index]}
                    if self.chain() > 1:
                        targets = self.unread_chain(drone, unread.copy())
                        if targets:
                            points += [(c, True) for c in targets]
                            continue
                    target = self.nearest_unread(drone, taken, unread.copy())
                    if target:
                        points.append((target, True))
                        continue
                many = self.belief and uncertain > self.MOP_SHARE * self.grid.width * self.grid.height
                if many and self.grid.noFly and uncertain > 0.9 * self.sweepStart.get(drone.index, math.inf):
                    many = False  # its last sweep settled almost nothing: lanes detour round obstacles the same way every time
                if count < self.passesNeeded or many:
                    self.sweepCount[drone.index] = count + 1
                    if self.belief:
                        self.sweepStart[drone.index] = uncertain
                    points += self.sweep(drone)
                    continue
            self.mopping[drone.index] = True
            if self.chain() > 1:
                targets = self.unread_chain(drone, (self.looks_mask() < self.passesNeeded) & ~self.mine_mask())
                if targets:
                    points += [(c, True) for c in targets]
                    continue
            taken = {self.waypoints[d.index][0][0] for d in self.drones if d is not drone and self.waypoints[d.index]}
            target = self.nearest_unread(drone, taken)
            if target is None and self.looks(drone.position) < self.passesNeeded and drone.position not in self.mines:
                # the last uncertain cell is the one it sits on: step off and back to read it again
                target = next((c for c in ((drone.position[0] + dx, drone.position[1] + dy) for dx, dy in NEIGHBOURS)
                               if self.flyable(c) and c not in taken and all(d.position != c for d in self.drones)), None)
            if target:
                points.append((target, True))

    def chain(self):
        """Cells per one-at-a-time visit order. Drift with limited comms: drifted lanes leave cells scattered over the
        whole field unread, and one cell per order cost a report-and-order round trip each (drones sat idle most of
        the time and runs passed 20000 ticks), so an order holds a chain of LINK_CHAIN cells. Else 1 (as before)."""
        return self.LINK_CHAIN if self.linked and self.drift else 1

    def unread_chain(self, drone, want):
        """Up to chain() cells of the mask `want` (not held in another drone's order), each the nearest by flight to
        the one before, starting from the drone; a cell the drone's footprint will cover at a chosen one is skipped."""
        r = self.sight
        for d in self.drones:
            if d is not drone:
                for (x, y), _ in self.waypoints.get(d.index) or []:
                    want[y, x] = False
        x, y = drone.position
        want[y, x] = False
        out, pos = [], drone.position
        for _ in range(self.chain()):
            field = np.where(want, self.flight_field(pos), np.inf)
            i = int(field.argmin())
            y, x = divmod(i, self.grid.width)
            if not np.isfinite(field[y, x]):
                break
            out.append((x, y))
            want[max(0, y - r):y + r + 1, max(0, x - r):x + r + 1] = False
            pos = (x, y)
        return out

    def nearest_unread(self, drone, taken, want=None):
        """Nearest cell (by flight) with fewer than passesNeeded readings, not a known mine or obstacle, nor in `taken`
        (or the nearest cell of the mask `want`)."""
        if want is None:
            want = (self.looks_mask() < self.passesNeeded) & ~self.mine_mask()
        for x, y in taken | {drone.position}:
            want[y, x] = False
        field = np.where(want, self.flight_field(drone.position), np.inf)
        i = int(field.argmin())
        y, x = divmod(i, self.grid.width)
        return (x, y) if np.isfinite(field[y, x]) else None


class SweepBand(Sweeps, Inflate):
    """One full lawnmower sweep, then Inflate on that map: the drones fly only the
    band of the best path until it has passesNeeded clean passes, replanning
    when a mine turns up. Uses Inflate's settings for the second part.
    """

    def __init__(self, grid, drones, mines):
        super().__init__(grid, drones, mines)
        self.waypoints = {}
        self.sweeping = True

    def parked(self, drone):
        return not self.waypoints.get(drone.index) if self.sweeping else Inflate.parked(self, drone)

    def orders(self, drone):
        return Sweeps.orders(self, drone) if self.sweeping else Inflate.orders(self, drone)

    def order_done(self, drone):
        Sweeps.order_done(self, drone) if self.sweeping else Inflate.order_done(self, drone)

    def assign(self):
        self.build_lanes()
        self.plan()

    def plan(self, tick=0):
        if self.done:
            return
        if self.sweeping:
            if self.check_proven():
                return
            self.fly_sweeps(again=False)
            if any(self.waypoints.values()):
                return
            self.sweeping = False
            self.decide()
            if not self.done:
                self.move_drones()
            return
        Inflate.plan(self, tick)


ALGS = {"inflate": Inflate, "bous": Boustrophedon, "sweepband": SweepBand}


# Planners in their own modules, imported last because they build on the classes above.
from prunesweep import PruneSweep  # noqa: E402
from cuthunt import CutHunt  # noqa: E402


class PruneSweepFocus(PruneSweep):
    """PruneSweep that flies the best path's band first (its FOCUS="path"): the better variant when cells need several passes."""
    FOCUS = "path"


ALGS.update({"prunesweep": PruneSweep, "prunesweep-focus": PruneSweepFocus, "cuthunt": CutHunt})

# The best settings found so far for each algorithm, loaded by the visualizer when you switch to it. Class defaults stay
# as they were so old benchmark numbers still reproduce.
#   inflate / sweepband: btb-suite-v1 part B (42 configs x 12 scenarios): slabs + LEVEL top + artifact score ranked first;
#                        side weight 0.5 by map halves and EXPLORE all were fixed there (both near-neutral in screening).
#   prunesweep: btb-suite-v1 part C: PASSES band matters, FOCUS/GROUP_PENALTY/GAP within ~1%; FOCUS auto picks path
#               when cells need several passes (where it won locally).
#   cuthunt: its own benchmark (hunt cells weighted 2 in every drone's pool), EXPLORE all.
BEST_SETTINGS = {
    "inflate": {"SCORE": "artifact", "SHARE": "slabs", "LEVEL": "top", "EXPLORE": "all", "SIDE_WEIGHT": 0.5, "SIDE_MODE": "map"},
    "sweepband": {"SCORE": "artifact", "SHARE": "slabs", "LEVEL": "top", "EXPLORE": "all", "SIDE_WEIGHT": 0.5, "SIDE_MODE": "map"},
    "prunesweep": {"FOCUS": "auto", "PASSES": "band", "ASSIGN": "groups", "OVERLAP": True, "GROUP_PENALTY": 20, "GAP": 3},
    "prunesweep-focus": {"FOCUS": "path", "PASSES": "band"},
    "cuthunt": {"EXPLORE": "all", "HUNTERS": 0, "CUT_WEIGHT": 2.0, "MAX_MINES": 2},
    "bous": {},
}
