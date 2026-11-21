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
"""
import heapq

import numpy as np
from scipy import ndimage

from Grid import NEIGHBOURS


def start_cell(width, height):
    return width // 2, height - 1


def distance_to_mines(blocked):
    """int array: each cell's Manhattan distance to the nearest blocked cell or side wall (0 on blocked cells).

    Peels the free area one ring at a time: a cell survives a round if it and
    its 4 side neighbours did, with the side walls counting as blocked and the
    top and bottom edges as free.
    """
    free = ~blocked
    dist = free.astype(np.int32)
    k = 1
    while free.any():
        padded = np.pad(free, ((1, 1), (0, 0)), constant_values=True)  # top and bottom edges are open
        padded = np.pad(padded, ((0, 0), (1, 1)), constant_values=False)  # side walls
        height, width = free.shape
        survived = np.ones_like(free)
        for dy, dx in ((1, 1), (0, 1), (2, 1), (1, 0), (1, 2)):
            survived &= padded[dy:dy + height, dx:dx + width]
        free = survived
        k += 1
        dist[free] = k
    return dist


def connects(dist, k, start):
    """True if a cardinal walk from `start` to the top row exists through cells with dist >= k."""
    if dist[start[1], start[0]] < k:
        return False
    labels, _ = ndimage.label(dist >= k)  # default structure joins cells that share a side
    return labels[start[1], start[0]] in labels[0]


def max_width(dist, start):
    """The largest k for which a path gets through: grow the mines ring by ring until none does."""
    k = 0
    while connects(dist, k + 1, start):
        k += 1
    return k


def shortest_path(dist, k, start):
    """Shortest cardinal path from `start` to the top row using only cells with dist >= k, or None.

    A* with the rows still to go as the heuristic. Returns the cells from start to goal, both included.
    """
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
        for dx, dy in NEIGHBOURS:
            x, y = cell[0] + dx, cell[1] + dy
            if 0 <= x < width and 0 <= y < height and ok[y][x] and cost + 1 < best.get((x, y), float("inf")):
                best[(x, y)] = cost + 1
                cameFrom[(x, y)] = cell
                heapq.heappush(frontier, (cost + 1 + y, cost + 1, (x, y)))
    return None


def widest_path(dist, start):
    """(clearance, path): the widest path, and the shortest of those; (0, None) if nothing gets through.

    Iterative A*: grow the mines one ring at a time (k = 1, 2, ...) until no path
    gets through, keeping the last level that did.
    """
    k = max_width(dist, start)
    return (k, shortest_path(dist, k, start)) if k else (0, None)


def band(path, k, width, height):
    """Every cell within k - 1 steps (Manhattan) of the path: the cells that must be mine-free for clearance k."""
    h = k - 1
    cells = set()
    for x, y in path:
        for yy in range(max(0, y - h), min(height, y + h + 1)):
            reach = h - abs(yy - y)
            for xx in range(max(0, x - reach), min(width, x + reach + 1)):
                cells.add((xx, yy))
    return cells


def path_width(path, mines):
    """The width a path actually has on a map: the smallest mine distance along it."""
    dist = distance_to_mines(mines)
    return int(min(dist[y, x] for x, y in path))
