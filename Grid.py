GRID_WIDTH = 40    # cells across the field (80 ft at 2 ft per cell, the IARC field)
GRID_HEIGHT = 150  # cells along the field (300 ft); drones and the person start at the bottom, the goal is the top row

NEIGHBOURS = ((1, 0), (-1, 0), (0, -1), (0, 1))  # drones move one cell left, right, up or down per tick


class Cell:
    """One grid cell. Colouring in the visualizer is derived from these params."""

    __slots__ = ("droneAllocationIndex", "searched", "isMine", "visitedBy", "looks")

    def __init__(self):
        self.droneAllocationIndex = None  # index of the drone assigned to this cell, None if unassigned
        self.searched = False  # looked at at least once
        self.isMine = False
        self.looks = 0         # readings taken of this cell so far; on a cell not known to be a mine, every one came back clear
        self.visitedBy = []  # indices of the drones that have flown over this cell, in order of first visit


class Grid:
    """2D field grid. cells[y][x] is a Cell object.

    `version` goes up on every set_cell() so the visualizer knows when to redraw.
    After editing a Cell directly, bump it yourself with touch().
    """

    def __init__(self, width=GRID_WIDTH, height=GRID_HEIGHT):
        self.width = width
        self.height = height
        self.cells = [[Cell() for _ in range(width)] for _ in range(height)]
        self.version = 0
        # Obstacles (Sim.obstacles). On the real map: every obstacle cell. On the live map: the ones seen so far.
        self.noFly = set()   # (x, y) cells drones can't enter: tree canopies and clutter; their ground can't be read
        self.noWalk = set()  # (x, y) cells the person can't enter: tree trunks and clutter (a subset of noFly)
        self.obstacleVersion = 0  # goes up whenever noFly gains cells, so cached flight distances know to refresh

    def in_bounds(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height

    def cell(self, x, y):
        return self.cells[y][x]

    def set_cell(self, x, y, **params):
        """Sets cell params by name, e.g. set_cell(3, 2, searched=True)."""
        cell = self.cells[y][x]
        for name, value in params.items():
            setattr(cell, name, value)
        self.version += 1

    def touch(self):
        self.version += 1


def split_into_columns(width, numDrones):
    """Splits the field's width into one vertical strip per drone, as evenly as possible.

    Returns a list of x-index lists, e.g. width 8 and 4 drones -> [[0, 1], [2, 3], [4, 5], [6, 7]].
    """
    bounds = [round(i * width / numDrones) for i in range(numDrones + 1)]
    return [list(range(bounds[i], bounds[i + 1])) for i in range(numDrones)]


class MineSet(set):
    """The shared set of known mine cells, with `version` bumped whenever its contents change (an add of a new cell or a
    removal), so planners re-plan when the set changes, not only when its size does. Only add() and discard() bump it."""

    def __init__(self, cells=()):
        super().__init__(cells)
        self.version = len(self)

    def add(self, cell):
        if cell not in self:
            super().add(cell)
            self.version += 1

    def discard(self, cell):
        if cell in self:
            super().discard(cell)
            self.version += 1
