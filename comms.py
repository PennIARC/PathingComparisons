"""Communication limits and position drift: the sim's `comms` settings (empty means off, so old results reproduce).

Communication (on when any of period / latency / loss is set). The central planner runs
on one drone and works from its own copy of the map, which only learns a drone's readings
when that drone's report gets through:
  period    ticks between a drone's report attempts (drone i tries when (tick + i) % period == 0)
  latency   ticks a message takes to arrive
  loss      chance a message is lost; a lost report's readings are re-sent with the next one
Each report also carries the drone's position, which is all the planner knows of where it
is. Orders go the other way on the same schedule: the planner's current waypoints for a
drone (its route, leg or lane). A drone keeps flying the last order it received and then
hovers; it avoids the other drones locally. The planner sees only what has arrived, so
its proof is declared from received readings only.

Drift (position error, RTK is not allowed or is faulty):
  drift      error scale in cells: the OU sigma per axis ("ou"), or the sd of an RTK spell's offset ("rtk"); 0 = off
  driftRho   "ou": the error's correlation from one tick to the next
  bias       (dx, dy) cells added to the error
  driftMode  "ou" (default): an Ornstein-Uhlenbeck error per drone and axis, always on.
             "rtk": faulty RTK. The error is exactly 0 except in spells: a spell starts with chance rtkRate per tick
             (default 0.005, one per ~200 ticks or ~70 s), lasts a geometric number of ticks with mean rtkLen (default 40,
             ~14 s), and holds one offset drawn per axis from round(N(0, drift)), redrawn until it is non-zero. So a
             drone is off about rtkRate * rtkLen / (1 + rtkRate * rtkLen) of the time (~17%).
  rtkKnown   "rtk": True if the drone knows when it is in a spell (its fix is flagged bad); default False
  driftSteer "true" (default): drones steer by their true cells and record each reading at true cell + error.
             "belief": drones steer so their BELIEVED position follows the waypoints. Each drone keeps a physical
             `truePos` that moves at most one step per tick; its `position` (all the planner and the Pilot see) is
             truePos + error, clamped to the field. A commanded step is flown as the same step from the true position,
             and is refused if the true cell is off the field, a flight-blocking obstacle, or taken by another drone's
             true cell (or breaks minSep there): drones see and avoid each other and obstacles physically. When the error
             changes the believed position jumps, and the route is patched with steps back to its next waypoint.
             Readings are of the true cells around truePos, recorded at true cell + error.
A drone's own uncertainty (Drift.believed_sigma): "ou" drift; "rtk" drift during a spell if rtkKnown, else 0 (a
faulty fix looks like a good one).
Fixes against drift:
  margin    cells added around every recorded mine in the planner's clearance maps
  lanePitch "tile": lanes 2 * sight + 1 apart (views tile the width); "overlap": 2 * sight apart
            (bous, sweepband and prunesweep lanes)
  candidates True: mine candidates (driftbelief.py): every detection is kept as a candidate cell grouped with nearby
            ones into one mine hypothesis, and dropped only when re-read clean and another member is confirmed
"""
import math
import random

from Drones import spawn_drones
from Grid import Grid, MineSet
from algs import BasePlanner, cheb

DEFAULTS = {"period": 1, "latency": 0, "loss": 0.0, "drift": 0.0, "driftRho": 0.95, "bias": (0, 0), "margin": 0, "lanePitch": "tile",
            "driftMode": "ou", "rtkRate": 0.005, "rtkLen": 40, "rtkKnown": False, "driftSteer": "true"}
LINK_KEYS = ("period", "latency", "loss")


def settings(comms):
    return {**DEFAULTS, **comms}


def linked(comms):
    return any(k in comms for k in LINK_KEYS)


def drifting(comms):
    c = settings(comms)
    return bool(c["drift"]) or any(c["bias"])


class Drift:
    """Per-drone position error; `offset[i]` is drone i's rounded error this tick (see driftMode)."""

    def __init__(self, sim):
        c = settings(sim.comms)
        self.sigma, self.rho, self.bias = float(c["drift"]), float(c["driftRho"]), tuple(c["bias"])
        self.mode = c["driftMode"]
        self.rtkRate, self.rtkLen, self.rtkKnown = float(c["rtkRate"]), float(c["rtkLen"]), bool(c["rtkKnown"])
        self.rng = random.Random(f"drift,{sim.seed}")
        self.err = {d.index: [0.0, 0.0] for d in sim.drones}  # drones are calibrated at launch
        self.spell = {d.index: 0 for d in sim.drones}  # "rtk": ticks left in the drone's current bad spell
        self.offset = {}
        self._round()

    def _round(self):
        self.offset = {i: (round(e[0] + self.bias[0]), round(e[1] + self.bias[1])) for i, e in self.err.items()}

    def update(self):
        if self.mode == "rtk":
            self._update_rtk()
            return
        kick = self.sigma * math.sqrt(1 - self.rho * self.rho)
        for e in self.err.values():
            for a in range(2):
                e[a] = e[a] * self.rho + (self.rng.gauss(0, kick) if kick else 0.0)
        self._round()

    def _update_rtk(self):
        """Faulty RTK: error 0, except spells holding one non-zero rounded offset. Every drone draws every tick."""
        rng = self.rng
        for i, e in self.err.items():
            start, stop = rng.random(), rng.random()
            if self.spell[i]:
                if stop < 1 / max(1.0, self.rtkLen):  # geometric length, mean rtkLen
                    self.spell[i] = 0
                    e[0], e[1] = 0.0, 0.0
            elif start < self.rtkRate and self.sigma > 0:
                offset = (0, 0)
                while offset == (0, 0):
                    offset = (round(rng.gauss(0, self.sigma)), round(rng.gauss(0, self.sigma)))
                e[0], e[1] = float(offset[0]), float(offset[1])
                self.spell[i] = 1
        self._round()

    def believed_sigma(self, i):
        """The error sd drone i believes it has: "ou" drift; "rtk" drift in a known spell, else 0 (a faulty fix looks good)."""
        if self.mode != "rtk":
            return self.sigma
        return self.sigma if (self.rtkKnown and self.spell[i]) else 0.0


class Pilot(BasePlanner):
    """What runs on each drone: flies its last received order, avoiding the other drones."""

    def __init__(self, grid, drones, eightWay):
        super().__init__(grid, drones, set())
        self.eightWay = eightWay
        self.orders = {d.index: (None, []) for d in drones}  # drone index -> (order id, [(cell, scan)])
        self.pos = {d.index: 0 for d in drones}               # drone index -> waypoints of that order reached

    def parked(self, drone):
        return self.pos[drone.index] >= len(self.orders[drone.index][1])

    def receive(self, drone, orderId, points):
        i = drone.index
        current, held = self.orders[i]
        if orderId == current:  # the same order with waypoints ticked off by the planner: skip ahead, never back
            n = len(held) - len(points)
            if n >= 0 and held[n:] == points:
                self.pos[i] = max(self.pos[i], n)
                return
            # the same order lengthened at its end (planner.appends()): it overlaps the tail of what is held, or follows it
            j = next((j for j in range(len(held) + 1) if points[:len(held) - j] == held[j:] and len(points) >= len(held) - j))
            self.orders[i] = (orderId, held[:j] + list(points))
            return
        self.orders[i] = (orderId, list(points))
        self.pos[i] = 0
        drone.new_pass()  # a fresh order is a fresh pass, as when a planner hands out a leg

    def reached(self, drone, point):
        """BasePlanner.reached, and also a waypoint that known obstacles wall off from the drone: a leg planned before
        the obstacle was seen can end inside a tree whose rim is now known but whose middle is out of obstacle sight,
        so the drone could never get there (it would hover and never report its order finished). Known obstacles only
        grow, so such a cell stays walled off. Not while the believed position is itself on an obstacle (drift)."""
        if super().reached(drone, point):
            return True
        noFly = self.grid.noFly
        return bool(noFly) and drone.position not in noFly and not math.isfinite(self.steps(drone.position, point))

    def drive(self, scanSlow):
        for drone in self.drones:
            i = drone.index
            points = self.orders[i][1]
            while self.pos[i] < len(points) and self.reached(drone, points[self.pos[i]][0]):
                self.pos[i] += 1
            if self.pos[i] >= len(points):
                drone.route = []
                if scanSlow > 1:
                    drone.set_scanning(False)
                continue
            target, scan = points[self.pos[i]]
            if scanSlow > 1:
                near = max(abs(drone.position[0] - target[0]), abs(drone.position[1] - target[1])) == 1
                drone.set_scanning(scan is True or (scan == "enter" and near))
            self.step_towards(drone, target)
            # a step straight back to the cell it just left undoes a sidestep round parked drones (they never move here, so
            # the drone would swing back and forth for ever): take the first step of the shortest way round them instead
            if drone.route and len(drone.trail) >= 2 and drone.route[0] == drone.trail[-2]:
                around = self.step_around(drone.position, target, self.blocked_cells(drone))
                if around:
                    drone.route = [around]
                elif any(cheb(d.position, target) < max(1, self.minSep) and self.parked(d) for d in self.drones if d is not drone):
                    # the waypoint is held by a parked drone and no way leads next to it (a cluster of parked drones round
                    # it; with 4-way moves a diagonal neighbour is not "next to"): it counts as reached, else the drone
                    # swings back and forth for ever and never reports its order finished
                    self.pos[i] += 1
                    drone.route = []


class Link:
    """The planner's view (its own map, mine set and stand-in drones) and the message queues to and from the drones."""

    def __init__(self, sim):
        c = settings(sim.comms)
        self.sim = sim
        self.period, self.latency, self.loss = max(1, int(c["period"])), int(c["latency"]), float(c["loss"])
        self.rng = random.Random(f"comms,{sim.seed}")
        self.plannerMap = Grid(*sim.size)
        self.plannerMines = MineSet()
        self.proxies = spawn_drones(self.plannerMap, self.plannerMines, {}, sim.numDrones, sim.spawn, sim.sensing["sight"])
        self.proxyOf = {p.index: p for p in self.proxies}  # drone index -> its stand-in (dead drones' proxies leave self.proxies)
        self.pilot = Pilot(sim.liveMap, sim.drones, sim.sensing["eightWay"])
        self.pilot.minSep = sim.minSep  # the drones keep their spacing themselves
        for d in sim.drones:
            d.outbox = []
        self.up = []    # (arrival tick, drone index, readings, position, id of the order it holds, finished that order)
        self.down = []  # (arrival tick, drone index, order id, waypoints)
        self.sent = {d.index: (0, None, 0) for d in sim.drones}  # drone index -> (order id, waypoints, jobs) last computed
        self.reports = self.lost = 0
        self.seq = 0         # stamps state readings in the order they changed the live map (see stamp())
        self.cellStamp = {}  # cell -> stamp of the newest state reading the planner has applied to it

    # ---------------- Uplink: readings and positions

    def sync_obstacles(self):
        """Obstacles are physical and seen from afar, so the planner learns them at once (not through the lossy link):
        it shares the live map's obstacle sets, and every flight-blocking cell counts as a known mine, as on the live map."""
        live, grid = self.sim.liveMap, self.plannerMap
        noFly = getattr(live, "noFly", None)
        if not noFly:
            return
        grid.noFly, grid.noWalk = live.noFly, live.noWalk
        if getattr(grid, "obstacleVersion", None) != live.obstacleVersion:
            grid.obstacleVersion = live.obstacleVersion
            for x, y in noFly:
                if (x, y) not in self.plannerMines:
                    self.plannerMines.add((x, y))
                    grid.set_cell(x, y, searched=True, isMine=True)

    def stamp(self):
        """After the drones' readings this tick: stamps each new state reading (x, y, isMine, looks) with a running
        number, in the order the readings changed the live map. Reports from different drones arrive out of order
        (a lost report's readings come with a later one), and a state reading replaces the planner's state of the
        cell: applied late it would undo a newer one, e.g. clear a mine another drone has since found, which nobody
        then reads again (a known mine is never re-read), so the planner waits for that cell forever."""
        for d in self.sim.drones:
            box = d.outbox
            k = len(box)
            while k and len(box[k - 1]) == 4:
                k -= 1
            for j in range(k, len(box)):
                self.seq += 1
                box[j] = box[j] + (self.seq,)

    def _apply(self, i, readings, position):
        grid = self.plannerMap
        for reading in readings:
            x, y, isMine = reading[:3]
            cell = grid.cells[y][x]
            if len(reading) >= 4:  # a detection-model reading carries the cell's new state, which can move either way
                if (x, y) in getattr(grid, "noFly", ()):
                    continue
                if len(reading) == 5:  # stamped (see stamp()): skip a state older than the one already applied
                    if reading[4] < self.cellStamp.get((x, y), 0):
                        continue
                    self.cellStamp[(x, y)] = reading[4]
                if isMine:
                    self.plannerMines.add((x, y))
                else:
                    self.plannerMines.discard((x, y))
                grid.set_cell(x, y, searched=True, isMine=isMine, looks=reading[3])
                continue
            if cell.isMine:
                continue
            cell.looks += 1
            if isMine:
                self.plannerMines.add((x, y))
            grid.set_cell(x, y, searched=True, isMine=isMine)
        self.proxyOf[i].position = position
        grid.touch()

    def drone_died(self, drone):
        """The drone landed: its stand-in leaves the planner's drone list (in place, the planner shares it) and the
        planner hands its work back. Messages already in flight from it still arrive; orders to it are dropped."""
        proxy = self.proxyOf[drone.index]
        if proxy in self.proxies:
            self.proxies.remove(proxy)
            self.sim.planner.drone_died(proxy)

    def _due(self, tick, i):
        return (tick + i) % self.period == 0

    def _lost(self):
        lost = self.loss > 0 and self.rng.random() < self.loss
        self.lost += lost
        return lost

    # ---------------- Downlink: orders

    def _order(self, i):
        """(order id, waypoints) the planner would send drone i now; the id changes when it is a new job, not just progress."""
        proxy = self.proxyOf[i]
        points = self.sim.planner.orders(proxy)
        orderId, prev, jobs = self.sent[i]
        if prev is None or proxy.orderCount != jobs or len(points) > len(prev) or prev[len(prev) - len(points):] != points:
            # a planner that lengthens orders in place (Inflate REFILL): still the same job if the new list picks up
            # somewhere inside the last one and only adds cells at its end
            if not (prev and proxy.orderCount == jobs and self.sim.planner.appends()
                    and any(points[:len(prev) - j] == prev[j:] and len(points) >= len(prev) - j for j in range(len(prev)))):
                orderId += 1
        self.sent[i] = (orderId, points, proxy.orderCount)
        return orderId, points

    # ---------------- Per tick

    def start(self):
        """Tick 0: the launch briefing gets through (initial readings and positions up, first orders down)."""
        for d in self.sim.drones:
            self._apply(d.index, d.outbox, d.position)
            d.outbox = []
        self.sim.planner.assign()
        if not self.sim.planner.done:
            for d in self.sim.drones:
                self.pilot.receive(d, *self._order(d.index))
        self.pilot.drive(self.sim.sensing["scanSlow"])

    def exchange(self, tick):
        sim = self.sim
        for d in sim.drones:
            if self._due(tick, d.index):
                if not self._lost():
                    self.up.append((tick + self.latency, d.index, d.outbox, d.position, self.pilot.orders[d.index][0], self.pilot.parked(d),
                                    d.stuck, d.paused))
                    d.outbox = []
        arrived = [m for m in self.up if m[0] <= tick]
        self.up = [m for m in self.up if m[0] > tick]
        for _, i, readings, position, orderId, finished, stuck, paused in arrived:
            self._apply(i, readings, position)  # a report sent before the drone died still carries its readings
            # the drone also reports whether it is pausing or making no progress, so the planner's release rule works
            self.proxyOf[i].stuck, self.proxyOf[i].paused = stuck, paused
            if finished and orderId == self.sent[i][0] and self.proxyOf[i] in self.proxies:  # it flew the planner's latest order to the end
                sim.planner.order_done(self.proxyOf[i])
                # whatever the planner sends next is a new job, even if it is the same waypoints again (bous mopping up
                # re-picks the one cell left that the drone just flew past): with the old id the Pilot took it as the
                # finished order and the drone hovered next to that cell for ever
                if self.sent[i][1]:
                    self.sent[i] = (self.sent[i][0], None, self.sent[i][2])
            self.reports += 1
        sim.planner.plan(tick)
        if sim.planner.done:
            return
        for d in sim.drones:
            if self._due(tick, d.index):
                order = self._order(d.index)
                if not self._lost():
                    self.down.append((tick + self.latency, d.index, *order))
        arrived = [m for m in self.down if m[0] <= tick]
        self.down = [m for m in self.down if m[0] > tick]
        live = {d.index: d for d in sim.drones}  # by index: sim.drones loses a drone that dies
        for _, i, orderId, points in arrived:
            if i in live:
                self.pilot.receive(live[i], orderId, points)
        self.pilot.drive(sim.sensing["scanSlow"])
