import copy
import math
import random

from palette import DRONE_COLORS

NUM_DRONES = 4
SIGHT_RANGE = 1  # cells seen in every direction (including diagonals), plus the cell under the drone
CORNER_RADIUS = 0.3  # how far along each cell a trail's corner starts curving, as a fraction of a cell
TRAIL_LANES = 3      # most trail lines drawn side by side between two cells; further passes overlap these
TRAIL_SPACING = 0.22 # gap between side-by-side trail lines, as a fraction of a cell


def round_corners(points, radius, samples=8):
    """Replaces each sharp corner of a polyline with a short curve.

    The curve starts `radius` before the corner and ends `radius` after it.
    Right-angle corners (every corner on a grid path) become true quarter
    circles, so they all come out the same shape. Returns the new list of points.
    """
    if len(points) < 3:
        return list(points)
    out = [points[0]]
    for a, p, b in zip(points, points[1:], points[2:]):
        ax, ay, bx, by = a[0] - p[0], a[1] - p[1], b[0] - p[0], b[1] - p[1]
        la, lb = (ax * ax + ay * ay) ** 0.5, (bx * bx + by * by) ** 0.5
        if la == 0 or lb == 0 or abs(ax * by - ay * bx) < 1e-9:  # straight on (or a repeat): nothing to round
            out.append(p)
            continue
        r = min(radius, la / 2, lb / 2)
        p1 = (p[0] + ax / la * r, p[1] + ay / la * r)
        p2 = (p[0] + bx / lb * r, p[1] + by / lb * r)
        rightAngle = abs(ax * bx + ay * by) < 1e-9
        cx, cy = p1[0] + p2[0] - p[0], p1[1] + p2[1] - p[1]  # centre of the quarter circle
        for i in range(samples + 1):
            t = i / samples
            if rightAngle:
                c, s = math.cos(t * math.pi / 2), math.sin(t * math.pi / 2)
                out.append((cx + (p1[0] - cx) * c + (p2[0] - cx) * s, cy + (p1[1] - cy) * c + (p2[1] - cy) * s))
            else:
                out.append(((1 - t) ** 2 * p1[0] + 2 * t * (1 - t) * p[0] + t * t * p2[0],
                            (1 - t) ** 2 * p1[1] + 2 * t * (1 - t) * p[1] + t * t * p2[1]))
    out.append(points[-1])
    return out


class Drone:
    """One drone on the grid. All positions are (x, y) cell indices."""

    def __init__(self, index, color, position, mines, passCounts):
        self.index = index
        self.color = color
        self.position = tuple(position)  # (x, y) cell the drone is in

        self.mines = mines    # set of (x, y) mine cells seen so far, shared by every drone
        self.passCounts = passCounts  # {(cell, cell): times any drone has flown between those two cells}, shared

        self.seenCells = set()      # (x, y) of cells this drone has seen
        self.assignedCells = set()  # (x, y) of cells this drone is assigned to search
        self.visited = {self.position}  # (x, y) of cells this drone has flown over
        self.trail = [self.position]    # every cell the drone has been in, oldest first
        self.trailLanes = [None]  # for each trail entry, how many earlier flights there were along the step into it

        # Planning state, managed by the planner in algs.py
        self.targets = set()    # this drone's cells still to fly over
        self.route = []         # cell-by-cell steps to the cell it is heading for, next cell first
        self.blockedTicks = 0   # ticks in a row spent waiting behind another drone
        self.detour = None      # (goal, cell that blocked it, route) of its latest way round another drone (algs.keep_detour)

        # Turning, when the sim charges for it
        self.heading = None     # (dx, dy) of the last step; None until the first one
        self.turnDir = None     # direction the drone is turning towards, if it is part way through a turn
        self.turnLeft = 0       # ticks of that turn still to sit out
        self.turning = False    # spending this tick turning, so it stays put
        self.stopped = False    # waited or sat idle last tick, so starting again costs Sim.SENSING["restart"] ticks
        self.restartLeft = 0    # ticks of a restart still to sit out
        self.restartPaid = False  # the current stop's restart cost has been charged

        # Moving and sensing, when the sim models them (see Sim.py's hitRate, scanSlow and eightWay)
        self.scanning = True    # reading the cells under it; False means travelling blind at full speed
        self.clock = 0.0        # ticks banked towards the next step, which costs 1 (sqrt(2) diagonally), times scanSlow when scanning
        self.ready = True       # banked enough to step this tick
        self.passId = 0         # goes up on each new pass: a change of heading, or the planner starting a new scan leg
        self.moves = 0          # steps taken so far
        self.lastRead = {}      # (x, y) -> (passId, moves) when this drone last read that cell
        self.sight = SIGHT_RANGE  # footprint radius: the drone reads the (2 * sight + 1) square around it
        self.reads = 0          # readings taken, for diagnostics
        self.wasted = 0         # readings of cells that already had every pass they need
        self.ticks = dict.fromkeys(("scan", "travel", "turn", "charge", "wait", "idle", "pause"), 0)  # how each tick was spent
        self.outbox = None      # with limited comms (comms.py): readings (x, y, isMine) not yet reported to the planner
        self.orderCount = 0     # jobs (legs, lane segments) a planner has handed this drone, so comms can tell a new order from progress

        # Disturbances (Sim.py's `disturb`): all off by default
        self.alive = True       # False once it has died (landed): the sim drops it from the drone list
        self.launched = True    # False until its staggered launch tick: it sits on its spawn cell, not moving or sensing
        self.pauseLeft = 0      # ticks of a pause still to sit out: hovering in place, not moving or sensing
        self.paused = False     # not launched yet, or pausing: holds still and gets no new work
        self.stuck = 0          # ticks in a row spent pausing or waiting behind another drone (the planners' release rule)

    def clone(self):
        """A copy for the sim's undo history. The shared mine set and pass counts are re-linked by the sim."""
        other = copy.copy(self)
        for name, value in vars(self).items():
            if isinstance(value, (list, set, dict)):
                setattr(other, name, type(value)(value))
        return other

    def finished(self):
        return not self.targets

    def mark_visited(self):
        """Ticks the current cell off this drone's targets."""
        self.visited.add(self.position)
        self.targets.discard(self.position)

    def start_tick(self, turnPenalty, restart=0):
        """Works out whether the drone spends this tick turning: `turnPenalty` ticks per 90 degrees, a U-turn being two,
        and `restart` ticks to get going again after waiting or sitting idle (a multirotor must speed up again)."""
        self.turning = False
        if not self.route:
            return
        if restart and self.stopped and self.heading is not None and not self.restartPaid:
            self.restartLeft, self.restartPaid = restart, True
        if self.restartLeft > 0:
            self.restartLeft -= 1
            self.turning = True
            return
        direction = (self.route[0][0] - self.position[0], self.route[0][1] - self.position[1])
        if not turnPenalty or self.heading is None or direction == self.heading:
            self.turnDir = None
            return
        if self.turnDir != direction:  # a new turn (or a change of mind part way through one)
            uTurn = direction == (-self.heading[0], -self.heading[1])
            self.turnDir, self.turnLeft = direction, turnPenalty * (2 if uTurn else 1)
        if self.turnLeft > 0:
            self.turnLeft -= 1
            self.turning = True

    def set_scanning(self, scanning):
        """Switches between scanning and blind travel; starting to scan begins a new pass."""
        if scanning and not self.scanning:
            self.new_pass()
        self.scanning = scanning

    def new_pass(self):
        self.passId += 1

    def advance(self):
        """Moves one cell along the route."""
        previous = self.position
        self.position = self.route.pop(0)
        heading = (self.position[0] - previous[0], self.position[1] - previous[1])
        if heading != self.heading:
            self.new_pass()
        self.heading = heading
        self.moves += 1
        self.stopped, self.restartPaid = False, False
        self.turnDir = None
        self.trail.append(self.position)
        step = (min(previous, self.position), max(previous, self.position))
        self.trailLanes.append(self.passCounts.get(step, 0))
        self.passCounts[step] = self.passCounts.get(step, 0) + 1
        self.blockedTicks = 0
        self.mark_visited()

    def wait(self):
        """Stays put for a tick because another drone is in the way."""
        self.blockedTicks += 1

    def visible_cells(self, grid):
        """Cells within the drone's sight radius that are inside the grid."""
        px, py = self.position
        r = self.sight
        return [
            (x, y)
            for y in range(py - r, py + r + 1)
            for x in range(px - r, px + r + 1)
            if grid.in_bounds(x, y)
        ]

    def sense(self, world, liveMap, hitRate=1.0, seed=0, passesNeeded=1, offset=None):
        """Reads the cells around the drone and records the results on the live map.

        A drone reads each cell at most once per pass, and only after it has
        moved since its last reading of it, so hovering or turning on the spot
        gives no free looks. A mine is detected with chance `hitRate`; a
        detection is certain (there are no false alarms), and a miss reads as
        clear. Whether the n-th reading of a cell misses is fixed by (seed,
        cell, n), so every algorithm gets the same luck on the same map.

        `offset` (drift, see comms.py): readings of the true cells are recorded
        that many cells away, at the cell the drone believes it is reading.
        """
        if not self.scanning or self.paused:
            return
        hidden = world.noFly  # ground under a canopy or clutter can never be read
        ox, oy = offset or (0, 0)
        for tx, ty in self.visible_cells(world):
            if (tx, ty) in hidden:
                continue
            x, y = tx + ox, ty + oy
            if offset and not world.in_bounds(x, y):
                continue
            last = self.lastRead.get((x, y))
            if last and (last[0] == self.passId or last[1] == self.moves):
                continue
            self.lastRead[(x, y)] = (self.passId, self.moves)
            self.seenCells.add((x, y))
            known = liveMap.cells[y][x]
            self.reads += 1
            if known.isMine or known.looks >= passesNeeded:
                self.wasted += 1
            if known.isMine:
                continue
            isMine = world.cells[ty][tx].isMine and (hitRate >= 1 or random.Random(f"{seed},{x},{y},{known.looks}").random() < hitRate)
            known.looks += 1
            if isMine:
                self.mines.add((x, y))
            liveMap.set_cell(x, y, searched=True, isMine=isMine)
            if self.outbox is not None:
                self.outbox.append((x, y, isMine))

    # ---------------- Drawing. pygame is imported inside these so the rest of
    # this module works without it when the sim runs headless.

    def _cell_center(self, cell, origin, tile_size):
        return (origin[0] + (cell[0] + 0.5) * tile_size, origin[1] + (cell[1] + 0.5) * tile_size)

    def _step_shift(self, i, tile_size):
        """Sideways shift, in pixels, of the line for the step from trail[i - 1] to trail[i].

        A step between two cells flown once runs through their centres. Flown
        twice (by any drones, in either direction), the two lines straddle the
        centre; three times, they use the centre and both sides; a fourth
        flight onwards reuses those three positions.
        """
        a, b = self.trail[i - 1], self.trail[i]
        lanes = min(self.passCounts.get((min(a, b), max(a, b)), 1), TRAIL_LANES)
        return (self.trailLanes[i] % TRAIL_LANES % lanes - (lanes - 1) / 2) * TRAIL_SPACING * tile_size

    def _trail_points(self, origin, tile_size):
        """Pixel points of the trail, with each step shifted sideways into its own lane."""
        points = []
        last = len(self.trail) - 1
        for i, cell in enumerate(self.trail):
            cx, cy = self._cell_center(cell, origin, tile_size)
            # Each step in or out of this cell as (direction of travel, sideways shift)
            steps = []
            if i > 0:
                steps.append(((cell[0] - self.trail[i - 1][0], cell[1] - self.trail[i - 1][1]), self._step_shift(i, tile_size)))
            if i < last:
                steps.append(((self.trail[i + 1][0] - cell[0], self.trail[i + 1][1] - cell[1]), self._step_shift(i + 1, tile_size)))

            def shifted(direction, shift, along=0.0):
                # A sideways shift moves a left-right step up or down, and an up-down step left or right
                sx, sy = (0, shift) if direction[0] else (shift, 0)
                return (cx + sx + direction[0] * along, cy + sy + direction[1] * along)

            if not steps:
                points.append((cx, cy))
            elif len(steps) == 1:
                points.append(shifted(*steps[0]))
            else:
                (dirIn, shiftIn), (dirOut, shiftOut) = steps
                if bool(dirIn[0]) != bool(dirOut[0]):   # a corner: meet where the two shifted lines cross
                    sx = shiftIn if dirIn[1] else shiftOut
                    sy = shiftIn if dirIn[0] else shiftOut
                    points.append((cx + sx, cy + sy))
                elif shiftIn == shiftOut:
                    points.append(shifted(dirIn, shiftIn))
                elif dirIn == dirOut:                   # straight on, changing lane across the cell
                    points.append(shifted(dirIn, shiftIn, -tile_size / 4))
                    points.append(shifted(dirOut, shiftOut, tile_size / 4))
                else:                                   # turning back: a small U from one lane to the other
                    points.append(shifted(dirIn, shiftIn))
                    points.append(shifted(dirOut, shiftOut))
        return points

    def draw_trail(self, surface, origin, tile_size, width=1):
        """Draws line segments through every cell the drone has been in, with slightly curved corners."""
        import pygame

        if len(self.trail) < 2:
            return
        points = round_corners(self._trail_points(origin, tile_size), tile_size * CORNER_RADIUS)
        pygame.draw.lines(surface, self.color, False, points, width)
        # A dot on every point fills the notches pygame leaves where thick segments meet at an angle
        for point in points:
            pygame.draw.circle(surface, self.color, point, width / 2)

    def draw(self, surface, origin, tile_size):
        """Draws the drone as a circle centred on its cell.

        origin is the top-left pixel of the grid on `surface`; tile_size is the
        pixel size of one cell on that surface.
        """
        import pygame

        pygame.draw.circle(surface, self.color, self._cell_center(self.position, origin, tile_size), max(2, tile_size * 0.3))


SPAWNS = ("adjacent", "spread")


def spawn_drones(world, mines, passCounts, numDrones=NUM_DRONES, spawn="adjacent", sight=SIGHT_RANGE):
    """Drones on the bottom row: side by side in the middle ("adjacent"), or one per equal share of the width ("spread").

    `mines` (seen mine cells) and `passCounts` (flights between each pair of cells) are shared by all of them.
    """
    y = world.height - 1
    if spawn == "spread":
        xs = [int((i + 0.5) * world.width / numDrones) for i in range(numDrones)]
    else:
        first_x = (world.width - numDrones) // 2
        xs = [first_x + i for i in range(numDrones)]
    drones = [Drone(i, DRONE_COLORS[i % len(DRONE_COLORS)], (x, y), mines, passCounts) for i, x in enumerate(xs)]
    for drone in drones:
        drone.sight = sight
    return drones
