"""Path width ("clearance") on the grid, shared by the algorithms and the optimal-path precompute.

A path has clearance k when every cell within k - 1 steps of every path cell
(Manhattan distance: side-by-side steps only, so mines grow as diamonds, as in
PennIARC/GridTesting) is mine-free. Equivalently every path cell is at
distance >= k from the nearest mine. GridTesting calls this width k - 1
(width 0: the path only has to avoid the mines themselves). The field's
left and right edges count as a wall of mines just outside the field; the top
and bottom edges do not. The person starts at the bottom-centre cell (where
the drones launch) and reaching any cell in the top row finishes the path.
People walk cardinally, one cell left, right, up or down per step.

Maps are numpy bool arrays indexed [y, x], True where a cell is blocked (a mine,
or for a pessimistic map, anything not yet seen).

Every function takes `eight`. With eight=True (the Claude artifact's model) the
person walks 8 ways, a diagonal step costing sqrt(2), and distance to mines is
Chebyshev, so mines grow as squares instead of diamonds.
"""
import heapq
import math

import numpy as np
from scipy import ndimage

from Grid import NEIGHBOURS

DIAGONALS = ((1, 1), (1, -1), (-1, 1), (-1, -1))
SQUARE = np.ones((3, 3), dtype=bool)  # ndimage structure joining cells that share a side or a corner


def start_cell(width, height):
    return width // 2, height - 1


def moves(eight=False):
    """(dx, dy, cost) of every step the person (or a drone) can take."""
    return [(dx, dy, 1) for dx, dy in NEIGHBOURS] + ([(dx, dy, math.sqrt(2)) for dx, dy in DIAGONALS] if eight else [])


def distance_to_mines(blocked, eight=False):
    """int array: each cell's Manhattan (or Chebyshev) distance to the nearest blocked cell or side wall (0 on blocked cells).

    Peels the free area one ring at a time: a cell survives a round if it and
    its 4 side neighbours (all 8 neighbours with eight=True) did, with the side
    walls counting as blocked and the top and bottom edges as free.
    """
    free = ~blocked
    dist = free.astype(np.int32)
    k = 1
    while free.any():
        padded = np.pad(free, ((1, 1), (0, 0)), constant_values=True)  # top and bottom edges are open
        padded = np.pad(padded, ((0, 0), (1, 1)), constant_values=False)  # side walls
        height, width = free.shape
        survived = np.ones_like(free)
        offsets = [(dy, dx) for dy in range(3) for dx in range(3)] if eight else ((1, 1), (0, 1), (2, 1), (1, 0), (1, 2))
        for dy, dx in offsets:
            survived &= padded[dy:dy + height, dx:dx + width]
        free = survived
        k += 1
        dist[free] = k
    return dist


def connects(dist, k, start, eight=False):
    """True if a walk from `start` to the top row exists through cells with dist >= k."""
    if dist[start[1], start[0]] < k:
        return False
    labels, _ = ndimage.label(dist >= k, structure=SQUARE if eight else None)  # default structure joins cells that share a side
    return labels[start[1], start[0]] in labels[0]


def max_width(dist, start, eight=False):
    """The largest k for which a path gets through: grow the mines ring by ring until none does."""
    k = 0
    while connects(dist, k + 1, start, eight):
        k += 1
    return k


def shortest_path(dist, k, start, eight=False):
    """Shortest path from `start` to the top row using only cells with dist >= k, or None.

    A* with the rows still to go as the heuristic (every step costs at least 1
    and climbs at most one row). Returns the cells from start to goal, both included.
    """
    steps = moves(eight)
    height, width = dist.shape
    ok = (dist >= k).tolist()
    if not ok[start[1]][start[0]]:
        return None
    best = {start: 0}
    cameFrom = {start: None}
    frontier = [(start[1], 0, start)]
    while frontier:
        _, cost, cell = heapq.heappop(frontier)
        if cost > best[cell]:
            continue
        if cell[1] == 0:
            path = []
            while cell is not None:
                path.append(cell)
                cell = cameFrom[cell]
            return path[::-1]
        for dx, dy, step in steps:
            x, y = cell[0] + dx, cell[1] + dy
            new = cost + step
            if 0 <= x < width and 0 <= y < height and ok[y][x] and new < best.get((x, y), float("inf")) - 1e-9:
                best[(x, y)] = new
                cameFrom[(x, y)] = cell
                heapq.heappush(frontier, (new + y, new, (x, y)))
    return None


def widest_path(dist, start, eight=False):
    """(clearance, path): the widest path, and the shortest of those; (0, None) if nothing gets through.

    Iterative A*: grow the mines one ring at a time (k = 1, 2, ...) until no path
    gets through, keeping the last level that did.
    """
    k = max_width(dist, start, eight)
    return (k, shortest_path(dist, k, start, eight)) if k else (0, None)


def band(path, k, width, height, eight=False):
    """Every cell within k - 1 steps (Manhattan, or Chebyshev) of the path: the cells that must be mine-free for clearance k."""
    h = k - 1
    cells = set()
    for x, y in path:
        for yy in range(max(0, y - h), min(height, y + h + 1)):
            reach = h if eight else h - abs(yy - y)
            for xx in range(max(0, x - reach), min(width, x + reach + 1)):
                cells.add((xx, yy))
    return cells


def path_width(path, mines, eight=False):
    """The width a path actually has on a map: the smallest mine distance along it."""
    dist = distance_to_mines(mines, eight)
    return int(min(dist[y, x] for x, y in path))


def path_length(path):
    """Walking length of a path: 1 per side step, sqrt(2) per diagonal one. None for no path."""
    if not path:
        return None
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(path, path[1:]))
