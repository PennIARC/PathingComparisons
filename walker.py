"""Early walking: the person starts across the field before the survey is done (Simulation's `walk` dict).

The person never changes what the drones do. They read the planner's map and decide when to step and where; at the
end a person succeeds only if no cell they walked on held a real mine. Many people (configs) can ride along on one
sim run, since none of them affects the drones or each other.

Movement: cardinal steps; a step takes `move` ticks and the person then stands at least `dwell` ticks in the new
cell (defaults 2 + 2 = 4 ticks per cell, about 1.4 ft/s at 0.35 s per tick). The step is chosen when it starts.

Per config:
  route      "plan": follow the planner's current best route (widest k on the optimistic map, shortest on ties);
             off it (after the route changes), walk the shortest way back to it through allowed cells.
             "safe": the route to the top row with the lowest total mine risk (sum of -log P(clear), plus a small cost
             per step) through allowed cells, ignoring width.
  threshold  a cell is allowed if the person has walked it, or it isn't a known mine (or known walk-blocked) and its
             P(clear) from the mine belief is at least this. Unseen cells sit at 1 - prior (0.9775 at 2.25%), so a
             threshold below that lets the person walk onto unscanned ground.
  start      a tick (int): start walking then; "stable<N>": once the planner's best route hasn't changed for N ticks;
             "commit": the baseline, start at the commit tick and walk the committed path.

Commit: when the planner proves its answer, or at `deadline` (1,200 ticks, the 7-minute survey limit) with the
answer it could declare then, whichever comes first (no answer at the deadline: wait for the proof). From then on
the map is frozen (the drones are done), the plan route is the committed path, and the committed path's cells are
allowed whatever their confidence (the team has given its answer).

Needs the per-cell belief (Simulation.detect with belief on); P(clear) is read from the detector's belief directly,
so with limited comms the person sees readings sooner than the planner does.
"""
import math

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

import clearance

DEFAULTS = {"move": 2, "dwell": 2, "deadline": 1200, "stepCost": 1e-4, "maxTicks": 20000}
STARTS = (0, 150, 300, 600, "stable50", "stable150")
THRESHOLDS = (0.97, 0.99, 0.999, 0.9999)
ROUTES = ("plan", "safe")


def default_configs():
    """Every route x start x threshold, plus the baseline (start at commit)."""
    configs = [{"route": r, "start": s, "threshold": t} for r in ROUTES for s in STARTS for t in THRESHOLDS]
    return configs + [{"route": "plan", "start": "commit", "threshold": 0.0}]


def config_name(c):
    return "baseline" if c["start"] == "commit" else f"{c['route']}|{c['start']}|{c['threshold']}"


class Person:
    def __init__(self, config, start):
        self.c = config
        self.name = config_name(config)
        self.pos = start
        self.walked = [start]           # every cell stood on, in order (backtracks repeat cells)
        self.seen = {start}
        self.started = None             # tick the person set off
        self.arrived = None             # tick they reached the top row
        self.stepTo, self.stepDone = None, None  # step in progress: target cell, tick it lands
        self.readyAt = None             # earliest tick the next step may start (after the dwell)
        self.waits = 0                  # ticks spent ready but not allowed to step
        self.backtracks = 0             # steps onto a cell already walked
        self.logClear = 0.0             # sum of log P(clear) of each new cell at the moment it was entered
        self.mineSteps = []             # (tick, cell) of real mines stepped on

    def done(self):
        return self.arrived is not None


class Walkers:
    def __init__(self, sim, walk):
        self.sim = sim
        self.s = {**DEFAULTS, **{k: v for k, v in walk.items() if k != "configs"}}
        configs = walk.get("configs") or default_configs()
        w, h = sim.world.width, sim.world.height
        self.w, self.h = w, h
        self.start = clearance.start_cell(w, h)
        self.people = [Person(c, self.start) for c in configs]
        self.commitTick, self.commitPath, self.proofTick = None, None, None
        self.routeTick, self.route, self.routeIndex = None, None, {}
        self.stableSince = 0
        self.frozen = None   # (P(clear) array, blocked array) at commit
        self.fieldCache = {}  # (tick, threshold) -> distance-to-goal array for "safe"
        idx = np.arange(w * h).reshape(h, w)
        src, dst = [], []
        for a, b in ((idx[:, :-1], idx[:, 1:]), (idx[:-1, :], idx[1:, :])):
            src += [a.ravel(), b.ravel()]
            dst += [b.ravel(), a.ravel()]
        self.src, self.dst = np.concatenate(src), np.concatenate(dst)
        self.tick = 0

    # ---------------- what the person knows

    def p_clear(self):
        if self.frozen:
            return self.frozen[0]
        det = self.sim.detector
        L = np.full((self.h, self.w), det.L0)
        if det.L:
            cells = np.array(list(det.L.keys()))
            L[cells[:, 1], cells[:, 0]] = list(det.L.values())
        return 1 - 1 / (1 + np.exp(-L))

    def blocked(self):
        """Cells the person may never enter: known mines and known walk-blocked cells (the planner's map)."""
        if self.frozen:
            return self.frozen[1]
        p = self.sim.planner
        b = np.zeros((self.h, self.w), dtype=bool)
        for x, y in p.mines:
            b[y, x] = True
        for x, y in getattr(self.sim.liveMap, "noWalk", ()):
            b[y, x] = True
        b[self.start[1], self.start[0]] = False
        return b

    def allowed(self, threshold, pc, blocked):
        ok = (pc >= threshold) & ~blocked
        if self.commitPath:
            for x, y in self.commitPath:
                ok[y, x] = True
        return ok

    def plan_route(self):
        if self.routeTick == self.tick:
            return self.route
        if self.commitPath:
            route = self.commitPath
        else:
            p = self.sim.planner
            opt = p.optimistic_dist()
            k = p.capped(clearance.max_width(opt, p.start, p.eightWay))
            route = clearance.shortest_path(opt, k, p.start, p.eightWay) if k else None
        if route != self.route:
            self.stableSince = self.tick
            self.routeIndex = {c: i for i, c in enumerate(route or [])}
        self.route, self.routeTick = route, self.tick
        return route

    def safe_field(self, threshold, pc, blocked):
        """Each cell's cheapest risk cost to the top row through allowed cells (inf if none)."""
        key = (self.tick if not self.frozen else -1, threshold)
        if key in self.fieldCache:
            return self.fieldCache[key]
        if len(self.fieldCache) > 16:
            self.fieldCache.clear()
        ok = self.allowed(threshold, pc, blocked).ravel()
        cost = (-np.log(np.clip(pc, 1e-12, 1)) + self.s["stepCost"]).ravel()
        keep = ok[self.src] & ok[self.dst]
        n = self.w * self.h
        # reversed edges (dst -> src) weighted by entering src, so distances run from the top row back
        g = csr_matrix((cost[self.src[keep]] + 1e-12, (self.dst[keep], self.src[keep])), shape=(n, n))
        top = np.flatnonzero(ok[: self.w])
        field = dijkstra(g, indices=top, min_only=True) if len(top) else np.full(n, np.inf)
        field = field.reshape(self.h, self.w)
        self.fieldCache[key] = field
        return field

    # ---------------- the person's choices

    def neighbours(self, cell):
        x, y = cell
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if 0 <= x + dx < self.w and 0 <= y + dy < self.h:
                yield x + dx, y + dy

    def next_step(self, person, pc, blocked):
        """The cell to step to now, or None to wait."""
        c = person.c
        if c["start"] == "commit":
            i = self.routeIndex.get(person.pos)
            return self.route[i + 1] if i is not None and i + 1 < len(self.route) else None
        ok = self.allowed(c["threshold"], pc, blocked)

        def free(cell):
            return cell in person.seen or ok[cell[1], cell[0]]

        if c["route"] == "safe":
            field = self.safe_field(c["threshold"], pc, blocked)
            best, bestCost = None, field[person.pos[1], person.pos[0]]
            for n in self.neighbours(person.pos):
                if free(n) and field[n[1], n[0]] < bestCost - 1e-12:
                    best, bestCost = n, field[n[1], n[0]]
            if best is not None:
                return best
            if not math.isinf(bestCost):
                return None
            return self.bfs_step(person, free, lambda cell: cell[1] == 0)  # field ignores walked cells: fall back
        route = self.plan_route()
        if not route:
            return None
        i = self.routeIndex.get(person.pos)
        if i is not None:
            nxt = route[i + 1] if i + 1 < len(route) else None
            return nxt if nxt and free(nxt) else None
        return self.bfs_step(person, free, lambda cell: cell in self.routeIndex)

    def bfs_step(self, person, free, goal):
        """First step of the shortest walk through free cells to a goal cell, or None."""
        start = person.pos
        came = {start: None}
        frontier = [start]
        while frontier:
            nxt = []
            for cell in frontier:
                if cell != start and goal(cell):
                    while came[cell] != start:
                        cell = came[cell]
                    return cell
                for n in self.neighbours(cell):
                    if n not in came and free(n):
                        came[n] = cell
                        nxt.append(n)
            frontier = nxt
        return None

    def should_start(self, person):
        s = person.c["start"]
        if s == "commit":
            return self.commitTick is not None
        if isinstance(s, str) and s.startswith("stable"):
            if self.commitTick is not None:
                return True
            self.plan_route()
            return self.route is not None and self.tick - self.stableSince >= int(s[6:])
        return self.tick >= s

    # ---------------- ticking

    def check_commit(self):
        if self.commitTick is not None:
            return
        sim = self.sim
        path = None
        if sim.finished():
            self.proofTick = sim.tick
            path = sim.planner.result["path"]
        elif sim.tick >= self.s["deadline"]:
            p = sim.planner
            pess = p.pessimistic_dist()
            k = p.capped(clearance.max_width(pess, p.start, p.eightWay))
            path = clearance.shortest_path(pess, k, p.start, p.eightWay) if k else None
            if not path:
                return
        else:
            return
        self.frozen = (self.p_clear(), self.blocked())
        self.commitTick, self.commitPath = sim.tick, path or [self.start]
        self.routeTick = None
        self.plan_route()

    def update(self):
        """Called once per sim tick, after the drones moved and sensed."""
        self.tick = self.sim.tick
        if self.sim.finished() and self.proofTick is None and self.commitTick is not None:
            self.proofTick = self.sim.tick
        self.check_commit()
        pc = blocked = None
        for person in self.people:
            if person.done():
                continue
            if person.stepTo is not None:
                if self.tick < person.stepDone:
                    continue
                self.land(person)
                if person.done():
                    continue
            if person.started is None:
                if not self.should_start(person):
                    continue
                person.started = self.tick
                person.readyAt = self.tick
            if self.tick < person.readyAt:
                continue
            if pc is None:
                pc, blocked = self.p_clear(), self.blocked()
            nxt = self.next_step(person, pc, blocked)
            if nxt is None:
                person.waits += 1
                continue
            if nxt not in person.seen:
                person.logClear += math.log(max(pc[nxt[1], nxt[0]], 1e-12))
            person.stepTo, person.stepDone = nxt, self.tick + self.s["move"]

    def land(self, person):
        cell = person.stepTo
        person.stepTo = None
        person.backtracks += cell in person.seen
        person.pos = cell
        person.walked.append(cell)
        person.seen.add(cell)
        if self.sim.world.cells[cell[1]][cell[0]].isMine:
            person.mineSteps.append((self.tick, cell))
        person.readyAt = self.tick + self.s["dwell"]
        if cell[1] == 0:
            person.arrived = self.tick

    def finish(self):
        """After the sim stops: keep the people walking on the frozen map until all arrive or maxTicks."""
        if self.commitTick is None:
            self.proofTick = self.proofTick or (self.sim.tick if self.sim.finished() else None)
            if not self.sim.finished():
                return
            self.check_commit()
        while not all(p.done() for p in self.people) and self.tick < self.s["maxTicks"]:
            self.tick += 1
            self.update_frozen()

    def update_frozen(self):
        saved = self.sim.tick
        try:
            self.sim.tick = self.tick  # update() reads sim.tick
            self.update()
        finally:
            self.sim.tick = saved

    # ---------------- results

    def report(self):
        """Per config name: outcome of that person."""
        mines = np.array([[c.isMine for c in row] for row in self.sim.world.cells])
        base = next((p for p in self.people if p.c["start"] == "commit"), None)
        out = {"commitTick": self.commitTick, "proofTick": self.proofTick,
               "commitLen": len(self.commitPath) - 1 if self.commitPath else None, "people": {}}
        for p in self.people:
            out["people"][p.name] = {
                "ok": not p.mineSteps,
                "arrived": p.arrived,
                "started": p.started,
                "saved": (base.arrived - p.arrived) if base and base.arrived is not None and p.arrived is not None else None,
                "waits": p.waits,
                "backtracks": p.backtracks,
                "steps": len(p.walked) - 1,
                "trueWidth": clearance.path_width(p.walked, mines) if p.arrived is not None else None,
                "pSuccess": round(math.exp(p.logClear), 5),
                "mineAt": p.mineSteps[0] if p.mineSteps else None,
            }
        return out
