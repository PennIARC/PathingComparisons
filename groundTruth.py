"""Near-best plans for the four drones when every mine is known in advance, to compare the planner against.

    .venv/bin/python3 groundTruth.py --open                   # columns method on the default map, seed 0
    .venv/bin/python3 groundTruth.py --method free --seed 1 --mines 0.3 --clustering 20 --rounds 12
    .venv/bin/python3 groundTruth.py --demo                   # the two three-map pictures used in the README

It prints how many ticks the plan takes next to the planner's own result on
the same map, and saves a picture of the routes (ground_truth.png by default).

Both methods use LKH, a heuristic solver for the travelling-salesman problem
(the shortest route through a set of points) that comes with the `elkai`
package. Distances are real step counts around the mines.

  columns  Every drone keeps a strip that runs the length of the field, as
           the planner's columns do. This is the plan a drone could follow
           without knowing the map: nobody is sent to "the top quarter",
           which needs a known way in.
           1. The cells are cut into four vertical strips of equal size.
           2. Small pockets of a strip that open only sideways go to the
              neighbouring strip.
           3. LKH solves each strip from its drone's start cell.
           4. Neighbours shift their boundary, a few rows at a time, until
              the four routes are about the same length.

  free     No shape is imposed, so a drone may get any blob of the field.
           The lower of the two on maps with large mine clusters.
           1. LKH finds one short round trip over every free cell.
           2. The trip is cut into four consecutive pieces so that the
              longest piece, with the flight out to it, is as short as
              possible.
           3. LKH re-solves each piece from its drone's start cell.
           4. Cells on the edge of the longest route move one at a time into
              a neighbour's route wherever that shortens the longest route.
              Steps 3 and 4 repeat a few times.

Either way the routes are then flown together, longest first. Where a drone
would enter a cell another is in or is entering, or swap places with one, it
waits a tick or steps round instead. A drone that has finished counts as out
of the way, as in the planner, where a parked drone steps aside.

Neither is a proven optimum. Finding one is not feasible at this size.

The printed lower bound is exact: a drone flies over at most one new cell per
tick, so no plan can finish in fewer than (cells to cover) / (drones) ticks.

Tried and dropped:
  - Google OR-Tools' routing solver. Given 120 seconds a map against LKH's 20
    to 40, its plans were 20 to 45% longer.
  - Making sideways steps cost more in the free method's round trip, to pull
    its pieces into strips. It cost nothing in ticks but only gave full-length
    strips on sparse maps.

LKH is free for academic and non-commercial use only.
"""
import argparse
import collections
import math
import os
import subprocess
import time

import elkai

from Grid import NEIGHBOURS
from Sim import CLUSTER_WEIGHT, MINE_RATE, MINE_ROUNDS, Simulation

FAR = 1_000_000      # distance used to pin the end marker to the start cell; larger than any real route
SPLIT_ROTATIONS = 300  # how many places to try starting the first piece when cutting the round trip
BALANCE_TRIES = 40     # column method: most boundary shifts tried while evening out the routes
POCKET_MAX = 30        # column method: a cut-off part of a strip larger than this many cells stays with its strip
SWAP_ROUNDS = 3        # times the routes are re-solved and edge cells moved again



def steps_from(source, free):
    """Steps from `source` to every reachable cell in `free`, moving one cell left, right, up or down at a time."""
    steps = {source: 0}
    queue = collections.deque([source])
    while queue:
        cell = queue.popleft()
        for dx, dy in NEIGHBOURS:
            nxt = (cell[0] + dx, cell[1] + dy)
            if nxt in free and nxt not in steps:
                steps[nxt] = steps[cell] + 1
                queue.append(nxt)
    return steps


class GroundTruth:
    """Holds one map and solves it."""

    def __init__(self, sim, log=print):
        self.sim = sim
        self.log = log
        world = sim.world
        self.starts = [drone.position for drone in sim.drones]
        free = {(x, y) for y in range(world.height) for x in range(world.width) if not world.cells[y][x].isMine}
        self.free = set(steps_from(self.starts[0], free))  # only cells that can actually be reached
        self.cells = sorted(self.free - set(self.starts))  # cells to share out
        self.stepsCache = {}  # cell -> steps from it to every other cell
        self.lkhCalls = 0

    def steps(self, cell):
        if cell not in self.stepsCache:
            self.stepsCache[cell] = steps_from(cell, self.free)
        return self.stepsCache[cell]

    def matrix(self, nodes):
        return [[fromA[b] for b in nodes] for fromA in (self.steps(a) for a in nodes)]

    def lower_bound(self):
        """No plan can beat this: each drone flies over at most one new cell per tick."""
        return math.ceil(len(self.cells) / len(self.starts))

    def length(self, order):
        """Steps needed to fly over the cells of `order` in that order."""
        return sum(self.steps(a)[b] for a, b in zip(order, order[1:]))

    def fly(self, order):
        """Turns an order of cells into a cell-by-cell route (not including the first cell), using shortest paths between them."""
        route = []
        for a, b in zip(order, order[1:]):
            toB = self.steps(b)
            cell = a
            while cell != b:
                cell = next(n for n in ((cell[0] + dx, cell[1] + dy) for dx, dy in NEIGHBOURS) if toB.get(n, FAR) == toB[cell] - 1)
                route.append(cell)
        return route

    def fly_together(self, orders):
        """Cell-by-cell paths for every drone, one entry per tick including the start, with no two drones colliding.

        Drones are taken longest route first. Each flies its order of cells,
        but every hop is searched over cells and ticks together: it may wait,
        and it may not be in a cell an earlier drone is in on that tick, nor
        swap places with one. Earlier drones stop counting once they finish.
        Returns (paths, hops that could not be made safe and were flown as planned).
        """
        taken = collections.defaultdict(set)  # tick -> cells held by drones already planned
        moves = collections.defaultdict(set)  # tick -> (from, to) steps arriving on that tick
        paths, unsafe = [None] * len(orders), 0
        for drone in sorted(range(len(orders)), key=lambda i: -self.length(orders[i])):
            path = [orders[drone][0]]
            for goal in orders[drone][1:]:
                if goal in path[-1:]:
                    continue
                hop = self.safe_hop(path[-1], goal, len(path) - 1, taken, moves)
                if hop is None:  # boxed in: fly it as planned and own up to it
                    hop = self.fly([path[-1], goal])
                    unsafe += 1
                path.extend(hop)
            for tick in range(1, len(path)):
                taken[tick].add(path[tick])
                moves[tick].add((path[tick - 1], path[tick]))
            taken[0].add(path[0])
            paths[drone] = path
        return paths, unsafe

    def safe_hop(self, start, goal, tick, taken, moves, patience=40):
        """Shortest list of cells (waits repeat a cell) from `start` at `tick` to `goal` that avoids the planned drones; None if there is none."""
        limit = tick + self.steps(start)[goal] + patience
        cameFrom = {(start, tick): None}
        layer = [start]
        while layer and tick < limit:
            tick += 1
            nextLayer = []
            for cell in layer:
                for nxt in [(cell[0] + dx, cell[1] + dy) for dx, dy in NEIGHBOURS] + [cell]:
                    if nxt not in self.free or (nxt, tick) in cameFrom or nxt in taken[tick] or (nxt, cell) in moves[tick]:
                        continue
                    cameFrom[(nxt, tick)] = cell
                    if nxt == goal:
                        hop, at = [], (nxt, tick)
                        while cameFrom[at] is not None:
                            hop.append(at[0])
                            at = (cameFrom[at], at[1] - 1)
                        return hop[::-1]
                    nextLayer.append(nxt)
            layer = nextLayer
        return None

    def clashes(self, paths):
        """Ticks on which two drones still flying are in the same cell or swap places. A check on fly_together."""
        count = 0
        for i in range(len(paths)):
            for j in range(i + 1, len(paths)):
                for tick in range(1, min(len(paths[i]), len(paths[j]))):
                    sameCell = paths[i][tick] == paths[j][tick]
                    swap = paths[i][tick] == paths[j][tick - 1] and paths[j][tick] == paths[i][tick - 1] and paths[i][tick] != paths[i][tick - 1]
                    count += sameCell or swap
        return count

    # ---------------- Solving

    def solve_free(self):
        """Returns one order per drone (the cells to fly over, starting with its start cell), with no shape imposed."""
        trip = self.round_trip(self.cells)
        self.log(f"  one round trip over all {len(trip)} cells: {self.length(trip + trip[:1])} steps")
        orders = [[start] + piece for start, piece in zip(self.starts, self.cut_in_pieces(trip))]
        self.log(f"  cut into pieces: route lengths {[self.length(o) for o in orders]}")
        for attempt in range(SWAP_ROUNDS):
            solved = [self.best_order(order[0], order[1:]) for order in orders]
            orders = [new if self.length(new) < self.length(old) else old for new, old in zip(solved, orders)]
            self.log(f"  each piece re-solved: route lengths {[self.length(o) for o in orders]}")
            moved = self.move_edge_cells(orders)
            self.log(f"  {moved} edge cells moved: route lengths {[self.length(o) for o in orders]}")
            if not moved:
                break
        return orders

    # ---------------- Solving in columns

    def solve_columns(self):
        """Like solve(), but every drone keeps a strip that runs the length of the field, as the planner's columns do.

        1. The cells are cut into four vertical strips with the same number of cells.
        2. Any small part of a strip that is cut off from the rest of it (a
           pocket that opens only sideways, up to POCKET_MAX cells) goes to
           the neighbouring strip it touches.
        3. LKH solves each strip from its drone's start cell.
        4. Then the routes are evened out: the pair of neighbours whose routes
           differ most shift their boundary, the longer one giving up its
           edge cells in as many rows as should close half the gap, furthest
           up the field first. Both are re-solved and the shift is kept if
           the longer of the two got shorter; otherwise half as many rows are
           tried. This repeats up to BALANCE_TRIES times.
        """
        drones = len(self.starts)
        byColumn = sorted(self.cells)
        cuts = [round(i * len(byColumn) / drones) for i in range(drones + 1)]
        strips = [set(byColumn[cuts[i]:cuts[i + 1]]) for i in range(drones)]
        self.hand_over_pockets(strips)
        orders = [self.best_order(start, sorted(strip)) for start, strip in zip(self.starts, strips)]
        lengths = [self.length(order) for order in orders]
        self.log(f"  four columns: cells {[len(s) for s in strips]}, route lengths {lengths}")
        blocked = set()  # (longer, shorter) pairs that could not be improved since anything last changed
        for attempt in range(BALANCE_TRIES):
            pairs = sorted(((abs(lengths[i] - lengths[i + 1]), i) for i in range(drones - 1)), reverse=True)
            choice = next(((gap, i) for gap, i in pairs if gap > 1 and (i, lengths[i] > lengths[i + 1]) not in blocked), None)
            if choice is None:
                break
            gap, i = choice
            long, short = (i, i + 1) if lengths[i] > lengths[i + 1] else (i + 1, i)
            edge = sorted((cell for cell in strips[long] if any((cell[0] + dx, cell[1] + dy) in strips[short] for dx, dy in NEIGHBOURS)),
                          key=lambda cell: (cell[1], cell[0]))
            rows = max(1, round(gap / 2 / (lengths[long] / len(strips[long]))))
            kept = False
            while rows >= 1 and edge:
                moving = set(edge[:rows])
                trial = [strips[long] - moving, strips[short] | moving]
                solved = [self.best_order(self.starts[d], sorted(cells)) for d, cells in zip((long, short), trial)]
                if max(self.length(o) for o in solved) < lengths[long]:
                    for d, cells, order in zip((long, short), trial, solved):
                        strips[d], orders[d], lengths[d] = cells, order, self.length(order)
                    kept = True
                    break
                rows //= 2
            if kept:
                blocked.clear()
                self.log(f"  boundary {i} shifted by {len(moving)} cells: route lengths {lengths}")
            else:
                blocked.add((i, long == i))
        return orders

    def hand_over_pockets(self, strips):
        """Gives each part of a strip that is cut off from its main part to a neighbouring strip it touches. Edits `strips` in place."""
        for _ in range(len(strips) * 2):  # a pocket handed on can join another pocket, so go round a few times
            changed = False
            for i, strip in enumerate(strips):
                parts, left = [], set(strip)
                while left:
                    stack = [left.pop()]
                    part = set(stack)
                    while stack:
                        cell = stack.pop()
                        for dx, dy in NEIGHBOURS:
                            nxt = (cell[0] + dx, cell[1] + dy)
                            if nxt in left:
                                left.discard(nxt)
                                part.add(nxt)
                                stack.append(nxt)
                    parts.append(part)
                parts.sort(key=len, reverse=True)
                for part in parts[1:]:
                    if len(part) > POCKET_MAX:
                        continue  # too big to be a pocket: the strip is just split by a wall, and its drone flies round
                    touching = [j for j in (i - 1, i + 1) if 0 <= j < len(strips)
                                and any((x + dx, y + dy) in strips[j] for x, y in part for dx, dy in NEIGHBOURS)]
                    if touching:
                        j = max(touching, key=lambda j: sum((x + dx, y + dy) in strips[j] for x, y in part for dx, dy in NEIGHBOURS))
                        strip -= part
                        strips[j] |= part
                        changed = True
            if not changed:
                break

    def lkh(self, matrix):
        self.lkhCalls += 1
        return elkai.DistanceMatrix(matrix).solve_tsp(runs=1)[:-1]  # the last entry repeats the first

    def round_trip(self, cells):
        """The order LKH picks for one round trip over `cells`."""
        return [cells[i] for i in self.lkh(self.matrix(cells))]

    def best_order(self, start, cells):
        """The order LKH picks for flying over `cells` from `start`, as a list of cells that begins with `start`.

        LKH looks for round trips, but a drone does not need to come back. So
        an extra end marker is added that costs nothing to reach from the
        start cell and FAR from anywhere else. The cheapest round trip then
        always passes start -> marker, and cutting the marker out leaves the
        shortest one-way route from the start.
        """
        nodes = [start] + list(cells)
        if len(nodes) < 3:
            return nodes
        marker = len(nodes)
        matrix = [row + [FAR] for row in self.matrix(nodes)]
        matrix[0][marker] = 0
        matrix.append([0] + [FAR] * (len(nodes) - 1) + [0])
        tour = self.lkh(matrix)
        at = tour.index(marker)
        tour = tour[at + 1:] + tour[:at]  # the round trip with the marker cut out
        if tour[0] != 0:
            tour.reverse()
        if tour[0] != 0:
            raise RuntimeError("LKH did not keep the end marker next to the start cell")
        return [nodes[i] for i in tour]

    def cut_in_pieces(self, trip):
        """Cuts a round trip into one run of consecutive cells per drone so the longest is as short as possible.

        A drone's cost for a piece is the steps along it plus the flight from
        its start cell to whichever end of the piece is nearer. For each of
        SPLIT_ROTATIONS places to begin the first piece, the smallest limit
        that lets four pieces cover the whole trip is found by trying limits
        (a binary search), giving each drone in turn the longest piece that
        fits under the limit.
        """
        count, drones = len(trip), len(self.starts)
        fromStart = [[self.steps(start)[cell] for cell in trip] for start in self.starts]
        best = None
        for rotation in range(0, count, max(1, count // SPLIT_ROTATIONS)):
            order = list(range(rotation, count)) + list(range(rotation))
            along = [0]  # steps along the trip from the first cell of this rotation to each later one
            for a, b in zip(order, order[1:]):
                along.append(along[-1] + self.steps(trip[a])[trip[b]])

            def pieces(limit):
                cuts, first = [], 0
                for drone in range(drones):
                    out = fromStart[drone]
                    last = first - 1
                    for end in range(first, count):
                        inside = along[end] - along[first]
                        if inside > limit:
                            break
                        if inside + min(out[order[first]], out[order[end]]) <= limit:
                            last = end
                    cuts.append((first, last + 1))
                    first = last + 1
                    if first >= count:
                        break
                return cuts if first >= count else None

            low, high = count // drones, along[-1] + max(max(out) for out in fromStart)
            if best is not None:
                if pieces(best[0] - 1) is None:
                    continue  # this rotation cannot beat the best so far
                high = best[0] - 1
            while low < high:
                middle = (low + high) // 2
                if pieces(middle) is None:
                    low = middle + 1
                else:
                    high = middle
            best = (low, [[trip[i] for i in order[a:b]] for a, b in pieces(low)])
        result = best[1] + [[] for _ in range(drones - len(best[1]))]
        # A piece is flown from whichever end is nearer the drone's start
        return [piece if not piece or self.steps(start)[piece[0]] <= self.steps(start)[piece[-1]] else piece[::-1]
                for start, piece in zip(self.starts, result)]

    def move_edge_cells(self, orders):
        """Moves single cells out of the longest route into a neighbouring drone's route while that shortens the longest route.

        Only cells that touch another drone's cells are tried. A cell is put
        into the other route at the place where it adds the fewest steps.
        Edits `orders` in place and returns how many cells moved.
        """
        lengths = [self.length(order) for order in orders]
        moved = 0
        while True:
            a = max(range(len(orders)), key=lambda i: lengths[i])
            owner = {cell: i for i, order in enumerate(orders) for cell in order[1:]}
            source = orders[a]
            best = None
            for at in range(1, len(source)):
                cell = source[at]
                toCell = self.steps(cell)
                others = {owner.get((cell[0] + dx, cell[1] + dy), a) for dx, dy in NEIGHBOURS} - {a}
                if not others:
                    continue
                before, after = source[at - 1], source[at + 1] if at + 1 < len(source) else None
                saved = toCell[before] + (toCell[after] - self.steps(before)[after] if after else 0)
                for b in others:
                    target = orders[b]
                    added, place = toCell[target[-1]], len(target)  # on the end
                    for i in range(1, len(target)):
                        extra = toCell[target[i - 1]] + toCell[target[i]] - self.steps(target[i - 1])[target[i]]
                        if extra < added:
                            added, place = extra, i
                    worst = max(lengths[a] - saved, lengths[b] + added)
                    if worst < lengths[a] and (best is None or (worst, added - saved) < best[0]):
                        best = ((worst, added - saved), at, b, place, saved, added)
            if best is None:
                return moved
            _, at, b, place, saved, added = best
            orders[b].insert(place, source.pop(at))
            lengths[a] -= saved
            lengths[b] += added
            moved += 1

def render(sim, routes, tile=12):
    """The drone view of a finished plan, drawn the way the visualizer draws it. Flies the routes on `sim`."""
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")  # no window needed
    import pygame

    pygame.init()
    if pygame.display.get_surface() is None:
        pygame.display.set_mode((1, 1))
    import main
    from palette import BACKGROUND_COLOR

    for row, worldRow in zip(sim.liveMap.cells, sim.world.cells):  # everything is known in advance
        for known, real in zip(row, worldRow):
            known.searched, known.isMine = True, real.isMine
    for drone, route in zip(sim.drones, routes):  # fly the routes so the trails are recorded
        drone.route = [cell for previous, cell in zip([drone.position] + list(route), route) if cell != previous]  # waits leave no trail
        while drone.route:
            drone.advance()
    main.TRAIL_WIDTH = 1.5
    scale = main.SCALE_DOWN_FACTOR
    width, height = sim.world.width, sim.world.height
    small = pygame.Surface((width * tile, height * tile))
    small.fill(BACKGROUND_COLOR)
    fill = tile - main.TILE_GAP
    for y in range(height):
        for x in range(width):
            pygame.draw.rect(small, main.drone_view_color(sim, x, y), (x * tile, y * tile, fill, fill))
    image = pygame.transform.scale(small, (width * tile * scale, height * tile * scale))
    for drone in sim.drones:  # a ring on each drone's start cell, so the direction of its trail can be read
        cx = (drone.trail[0][0] + 0.5) * tile * scale - main.TILE_GAP
        cy = (drone.trail[0][1] + 0.5) * tile * scale - main.TILE_GAP
        pygame.draw.circle(image, drone.color, (cx, cy), tile * scale * 0.36, 2)
    layerScale = tile * scale * main.TRAIL_SUPERSAMPLE
    layer = pygame.Surface((width * layerScale, height * layerScale))
    main.draw_drones(image, layer, layer.copy(), sim, tile, (0, 0))
    return image


def side_by_side(pictures, path):
    """Saves the pictures in one row, each under its caption. `pictures` is a list of (caption, surface)."""
    import pygame

    from palette import BACKGROUND_COLOR, TEXT_COLOR

    font = pygame.font.SysFont("Arial", 20)
    gap, header = 24, 44
    width = sum(surface.get_width() for _, surface in pictures) + gap * (len(pictures) + 1)
    sheet = pygame.Surface((width, max(surface.get_height() for _, surface in pictures) + header + gap))
    sheet.fill(BACKGROUND_COLOR)
    x = gap
    for caption, surface in pictures:
        sheet.blit(font.render(caption, True, TEXT_COLOR), (x, 12))
        sheet.blit(surface, (x, header))
        x += surface.get_width() + gap
    pygame.image.save(sheet, path)


# name -> mine settings for the picture in the README
DEMO_MAPS = {
    "default": dict(mineRate=0.08, clusterWeight=3, mineRounds=3, seed=0),
    "dense, clustered": dict(mineRate=0.2, clusterWeight=10, mineRounds=8, seed=0),
    "every slider at its maximum": dict(mineRate=0.3, clusterWeight=20, mineRounds=12, seed=1),
}
DEMO_PATHS = {"columns": os.path.join("docs", "near_optimal_columns.png"), "free": os.path.join("docs", "near_optimal_free.png")}


def solve_map(settings, method):
    """Solves one map with "columns" or "free" and prints the result. Returns (ticks, planner's ticks, lower bound, picture)."""
    truth = GroundTruth(Simulation(**settings))
    planner = Simulation(**settings)
    while planner.step():
        pass
    print(f"{truth.sim.world.width} x {truth.sim.world.height} field, {len(truth.cells) + len(truth.starts)} reachable free cells")
    began = time.perf_counter()
    orders = truth.solve_columns() if method == "columns" else truth.solve_free()
    alone = [truth.length(order) for order in orders]
    paths, unsafe = truth.fly_together(orders)
    routes = [path[1:] for path in paths]
    ticks = max(len(route) for route in routes)
    print(f"known-map plan:  {ticks} ticks (routes {[len(r) for r in routes]}; {max(alone)} before keeping the drones apart, "
          f"{sum(len(r) for r in routes) - sum(alone)} ticks added, {truth.clashes(paths) + unsafe} clashes left)")
    print(f"planner:         {planner.tick} ticks, finding the mines as it goes ({planner.tick / ticks - 1:+.1%})")
    print(f"lower bound:     {truth.lower_bound()} ticks")
    print(f"time:            {time.perf_counter() - began:.0f} s, {truth.lkhCalls} LKH runs")
    return ticks, planner.tick, truth.lower_bound(), render(Simulation(**settings), routes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Near-best plan with every mine known in advance")
    parser.add_argument("--method", choices=["columns", "free"], default="columns", help="see the top of this file")
    parser.add_argument("--seed", type=int, default=0, help="mine layout (default 0, the visualizer's starting map)")
    parser.add_argument("--mines", type=float, default=MINE_RATE, help="share of cells that are mines, e.g. 0.2")
    parser.add_argument("--clustering", type=float, default=CLUSTER_WEIGHT, help="clustering multiplier, e.g. 10")
    parser.add_argument("--rounds", type=int, default=MINE_ROUNDS, help="mine placement rounds, e.g. 8")
    parser.add_argument("--width", type=int, help="cells across (default: the usual field)")
    parser.add_argument("--height", type=int, help="cells along (default: the usual field)")
    parser.add_argument("--demo", action="store_true", help="solve the three README maps with both methods and save one picture per method in docs/")
    parser.add_argument("--out", default="ground_truth.png", help="where to save the picture")
    parser.add_argument("--open", action="store_true", help="open the picture when done (macOS)")
    args = parser.parse_args()

    single = {"plan": dict(mineRate=args.mines, clusterWeight=args.clustering, mineRounds=args.rounds, seed=args.seed,
                           width=args.width, height=args.height)}
    jobs = [(method, DEMO_MAPS, path) for method, path in DEMO_PATHS.items()] if args.demo else [(args.method, single, args.out)]
    for method, maps, out in jobs:
        pictures = []
        for name, settings in maps.items():
            print(f"--- {method}: {name}")
            ticks, plannerTicks, bound, picture = solve_map(settings, method)
            pictures.append((f"{name}: {ticks} ticks (planner {plannerTicks}, bound {bound})", picture))
        side_by_side(pictures, out)
        print(f"picture saved to {out}")
        if args.open:
            subprocess.run(["open", out])
