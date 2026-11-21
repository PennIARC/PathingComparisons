"""The pathing algorithm goes here. This is an empty stub with the interface Sim.py expects.

Sim.py calls, in order:
    Planner(grid, drones, mines)   grid is the live map, mines the shared set of (x, y) mine cells seen so far
    planner.assign()               once at tick 0: give drones their `targets` (cells to fly over)
    planner.plan(tick)             after every tick: set each drone's `route` (cells to step through, next cell first)
    planner.resolve_moves()        before every tick: return the set of drones allowed to take their next step

A drone counts as finished once its `targets` is empty, and the sim ends when every drone has finished.
As it stands no drone is given any targets, so a run ends at tick 0.
"""


class Planner:
    def __init__(self, grid, drones, mines):
        self.grid = grid
        self.drones = drones
        self.mines = mines

    def assign(self):
        pass

    def plan(self, tick=0):
        pass

    def resolve_moves(self):
        """Lets a drone step unless its next cell is held by a drone staying put, already claimed, or a swap."""
        wants = {d: d.route[0] for d in self.drones if d.route}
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
        return moving
