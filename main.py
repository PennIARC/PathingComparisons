import argparse
import ctypes
import glob
import json
import os
import time

import pygame

import panel
from Sim import ARTIFACT_SENSING, MAP_KINDS, SENSING, Simulation
import clearance
from algs import ALGS, BEST_SETTINGS, Inflate
from palette import (BACKGROUND_COLOR, CURSOR_COLOR, DONE_PATH_COLOR, FPS_COLOR, MINE_COLOR, OPTIMAL_COLOR, PATH_COLOR, SEEN_COLOR,
                     TEXT_COLOR, UNSEEN_COLOR)
from text import drawText
from fontDict import fonts

# ---------------- Configuration
FPS = 60
WINDOW_AREA = 0.95      # share of the free screen area (not under the menu bar or dock) the window fills
TITLE_BAR_H = 28        # px the window's own title bar takes on macOS, counted as part of the window
SCALE_DOWN_FACTOR = 1   # draw at full resolution: the 40 x 150 field needs every pixel
PADDING = 20            # px (in scaled-down space) kept clear around each grid
TITLE_H = 16            # px above each grid for its title
BAR_H = 20              # px kept clear below the grids
PANEL_W = 460           # width of the control panel on the right
TILE_GAP = 1            # px between cells, which is what makes the grid visible
STEPS_PER_SECOND = 80   # auto-step speed while playing
BAND_OPACITY = 0.3         # how strongly a path's clearance band tints its cells
CLAIM_OPACITY = 0.55       # Legs grid: how strongly a drone's colour tints the cells its current leg will see
MAX_MINE_RATE = 0.1        # right-hand end of the mine slider
MINE_RATE_STEP = 0.0025    # the slider moves in steps of this size (0.25%)
GAP_WIDTHS = (2, 10)       # lines map slider ranges (low, high)
H_LINES = (1, 10)
V_LINES = (0, 40)
V_LENGTHS = (5, 20)        # 5 is the lowest median that keeps the shortest line at 3
MAP_HELP = {  # what each map kind does, shown under the map picker
    "uniform": "A fixed number of mines, each on a random cell.",
    "ramp": "Each cell is a mine by chance, and the chance changes steadily from the bottom row to the top.",
    "lines": "Walls across the whole field, each with one gap in its middle third, plus short vertical walls.",
}
TURN_PENALTIES = (0, 1, 2)   # values the turn penalty's tabs offer
SENSING_OPTIONS = {  # SENSING setting -> (title, tabs, what it does)
    "hitRate": ("hit rate", (1.0, 0.9, 0.8), "Chance one reading spots a mine in the 3x3 under the drone. A miss reads as clear."),
    "passesNeeded": ("passes", (1, 2, 3), "Clean passes every cell near the final path needs before it can be declared."),
    "scanSlow": ("scan speed", (1, 2), "Ticks per cell while scanning. At 2, drones fly blind at full speed between scans."),
    "eightWay": ("moves", (False, True), "4-way moves with diamond clearance, or 8-way with square clearance (diagonals cost 1.41)."),
    "sight": ("sight", (1, 2), "How far a drone sees: 1 reads the 3x3 around it, 2 reads 5x5."),
}
CLEARANCE_CAPS = (1, 20)     # range of the clearance cap's - / + buttons (20 is the most a 40-wide field allows)
ALG_TABS = {"inflate": "infl", "bous": "bous", "sweepband": "swpb", "prunesweep": "prun", "prunesweep-focus": "prnF", "cuthunt": "cut"}
ALG_HELP = {  # what each algorithm does, shown under the algorithm picker
    "inflate": "Tries ever wider paths and scans only the strip around the one it is testing.",
    "bous": "Sweeps the whole field in 3-cell lanes and stops as soon as the widest path is proven.",
    "sweepband": "One full sweep, then Inflate flies only the best path's band until it has every pass it needs.",
    "prunesweep": "Lawnmower lanes that skip every cell too far from the start's reachable area to change the answer.",
    "prunesweep-focus": "Prunesweep that flies the best path's band first, then gives the rest one pass.",
    "cuthunt": "Inflate that also hunts the cheapest wall-to-wall chain of mines that would cap the width.",
}
HOLD_DELAY = 0.2           # seconds an arrow key or the Step / Back button must be held before it starts repeating
TRAIL_SUPERSAMPLE = 2      # trails and drones are drawn this many times larger, then shrunk, to smooth their edges
TRAIL_WIDTH = 1.5          # trail thickness, in scaled-down px
DEFAULT_SEED = 0           # every combination of slider settings starts on this mine layout; Randomize changes it
TRAIL_OPACITY = 0.55       # how strongly a trail shows over the grid


def blend(base, over, opacity):
    return [int(base[i] + (over[i] - base[i]) * opacity) for i in range(3)]


# ---------------- Cell colours, one function per grid
def drone_view_color(sim, x, y):
    """Left grid: lighter where a drone has seen the cell (half-lit until it has every pass it needs), purple for found mines."""
    cell = sim.liveMap.cells[y][x]
    if cell.isMine:
        return MINE_COLOR
    if cell.looks >= sim.sensing["passesNeeded"]:
        return SEEN_COLOR
    return blend(UNSEEN_COLOR, SEEN_COLOR, 0.5) if cell.looks else UNSEEN_COLOR


_overlay_cache = {}


def path_overlay(sim, which):
    """(path cells, band cells) for the planner's current path ("plan") or the true optimum ("best"), cached per sim version."""
    key = (id(sim), sim.version, which)
    if key not in _overlay_cache:
        _overlay_cache.clear()
        if which == "plan":
            path, k = sim.planner.path, sim.planner.pathWidth
        else:
            path, k = sim.optimal["path"] or [], sim.optimal["width"]
        cells = set(path)
        _overlay_cache[key] = (cells, clearance.band(path, k, sim.world.width, sim.world.height) - cells if path else set())
    return _overlay_cache[key]


def plan_color(sim, x, y):
    """Middle grid: what the drones know, with the path the algorithm has in mind (its answer, once done) and its band."""
    cell = sim.liveMap.cells[y][x]
    if cell.isMine:
        return MINE_COLOR
    base = SEEN_COLOR if cell.searched else UNSEEN_COLOR
    path, band = path_overlay(sim, "plan")
    color = DONE_PATH_COLOR if sim.finished() else PATH_COLOR
    if (x, y) in path:
        return color
    return blend(base, color, BAND_OPACITY) if (x, y) in band else base


def mines_color(sim, x, y):
    """Right grid: every mine on the real map, with the best path (widest, then shortest) and its band."""
    if sim.world.cells[y][x].isMine:
        return MINE_COLOR
    path, band = path_overlay(sim, "best")
    if (x, y) in path:
        return OPTIMAL_COLOR
    return blend(UNSEEN_COLOR, OPTIMAL_COLOR, BAND_OPACITY) if (x, y) in band else UNSEEN_COLOR


def legs_color(sim, x, y):
    """Legs grid: what the drones know, with each cell a current leg will see tinted in that drone's colour."""
    cell = sim.liveMap.cells[y][x]
    if cell.isMine:
        return MINE_COLOR
    base = SEEN_COLOR if cell.searched else UNSEEN_COLOR
    owner = sim.planner.claims.get((x, y))
    return blend(base, sim.fleet[owner].color, CLAIM_OPACITY) if owner is not None else base


def draw_legs(surface, sim, tile_size, origin):
    """Legs grid: each drone's latest trip to a leg as a thin line, and its route still to fly (trip and leg) as a thick one."""
    def centre(cell):
        return origin[0] + (cell[0] + 0.5) * tile_size, origin[1] + (cell[1] + 0.5) * tile_size
    planner = sim.planner
    for drone in sim.drones:
        trip = planner.trips.get(drone.index, [])
        if len(trip) > 1:
            pygame.draw.lines(surface, blend(drone.color, BACKGROUND_COLOR, 0.35), False, [centre(c) for c in trip], 1)
        ahead = [drone.position] + planner.legs.get(drone.index, [])
        if len(ahead) > 1:
            pygame.draw.lines(surface, drone.color, False, [centre(c) for c in ahead], 2)
        pygame.draw.circle(surface, drone.color, centre(drone.position), max(2, tile_size * 0.4))


# (title, cell colour function, optional function that draws over the whole grid once its cells are drawn)
VIEWS = [
    ("Drone view", drone_view_color, None),
    ("Legs", legs_color, draw_legs),
    ("Plan", plan_color, None),
    ("Mines + best path", mines_color, None),
]


def views_for(sim):
    """The grids to show: the Legs grid only for algorithms that fly legs."""
    return [view for view in VIEWS if view[0] != "Legs" or hasattr(sim.planner, "legs")]


def layout_grids(surface_size, grid_w, grid_h, count):
    """Splits the surface into equal-width columns, one per grid, left to right.

    Returns the shared tile size and the top-left position of each grid,
    leaving room for titles above and the button bar below.
    """
    column_w = surface_size[0] // count
    avail_w = column_w - PADDING * 2
    avail_h = surface_size[1] - PADDING * 2 - TITLE_H - BAR_H
    tile_size = int(max(2, min(avail_w / grid_w, avail_h / grid_h)))
    w, h = grid_w * tile_size, grid_h * tile_size
    top = PADDING + TITLE_H + (avail_h - h) // 2
    return tile_size, [(i * column_w + (column_w - w) // 2, top) for i in range(count)]


def draw_grids(surface, sim, tile_size, positions, font):
    """Draws all three grids and their titles at the scaled-down resolution."""
    surface.fill(BACKGROUND_COLOR)
    fill = tile_size - TILE_GAP
    width, height = sim.world.width, sim.world.height
    for (title, color_fn, overlay_fn), (ox, oy) in zip(views_for(sim), positions):
        drawText(surface, TEXT_COLOR, font, ox + width * tile_size / 2, oy - TITLE_H, title, justify="center")
        for y in range(height):
            for x in range(width):
                pygame.draw.rect(surface, color_fn(sim, x, y), pygame.Rect(ox + x * tile_size, oy + y * tile_size, fill, fill))
        if overlay_fn:
            overlay_fn(surface, sim, tile_size, (ox - TILE_GAP / 2, oy - TILE_GAP / 2))


def draw_drones(surface, layer, trail_layer, sim, tile_size, position):
    """Draws trails and drones over the left grid of the full-size surface.

    The grid is copied onto `layer` enlarged, the trails and drones are drawn
    on top, and the result is shrunk back with smoothing. That anti-aliases
    them so every curved corner looks the same. Both layers are opaque on
    purpose: a per-pixel transparent one comes out solid white on the macOS
    display. Trails get their opacity by drawing them on a second copy of the
    grid and fading that whole copy over the first.
    """
    scale = SCALE_DOWN_FACTOR * TRAIL_SUPERSAMPLE
    size = (layer.get_width() // TRAIL_SUPERSAMPLE, layer.get_height() // TRAIL_SUPERSAMPLE)
    area = pygame.Rect((position[0] * SCALE_DOWN_FACTOR, position[1] * SCALE_DOWN_FACTOR), size)
    pygame.transform.scale(surface.subsurface(area), layer.get_size(), layer)
    # Cell centres are offset by half the gap, since each cell is drawn one gap short of its tile
    origin = (-TILE_GAP / 2 * scale, -TILE_GAP / 2 * scale)
    trail_layer.blit(layer, (0, 0))
    for drone in sim.drones:
        drone.draw_trail(trail_layer, origin, tile_size * scale, width=round(TRAIL_WIDTH * scale))
    trail_layer.set_alpha(round(TRAIL_OPACITY * 255))
    layer.blit(trail_layer, (0, 0))
    for drone in sim.drones:
        drone.draw(layer, origin, tile_size * scale)
    if sim.walkers:  # early walking: the first person (--walk) as a white ring with a white trail, red if they hit a mine
        ts = tile_size * scale
        person = sim.walkers.people[0]
        pts = [(origin[0] + (x + 0.5) * ts, origin[1] + (y + 0.5) * ts) for x, y in person.walked]
        color = (230, 60, 60) if person.mineSteps else (255, 255, 255)
        if len(pts) > 1:
            pygame.draw.lines(layer, color, False, pts, max(1, round(TRAIL_WIDTH * scale)))
        pygame.draw.circle(layer, color, pts[-1], max(3, ts * 0.45), max(2, round(ts * 0.15)))
    surface.blit(pygame.transform.smoothscale(layer, size), area)


def abbreviate(label):
    """A tab's text: numbers lose their leading zero (0.25 -> .25), long words keep their first 3 letters."""
    if label.replace(".", "", 1).isdigit():
        return label[1:] if label.startswith("0.") else label
    return label if len(label) <= 4 else label[:3]


BENCHMARK_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "benchmarks.json")
BENCHMARK_ROWS = 25  # ranked configurations listed in the panel (the current one is added if it ranks lower)


def load_benchmarks():
    """Ranked configurations from heuristic_grid.py's JSON, fastest first by mean ticks over the map kinds; None if absent."""
    try:
        with open(BENCHMARK_FILE) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    configs = {}
    for row in data["rows"]:
        key = (row["alg"], tuple(sorted(row["settings"].items())))
        configs.setdefault(key, {})[row["kind"]] = row
    ranked = []
    for (alg, settings), kinds in configs.items():
        ticks = [r["ticksAvg"] for r in kinds.values() if r["ticksAvg"] is not None]
        clean = all(r["clean"] == r["runs"] for r in kinds.values())
        ranked.append({"alg": alg, "settings": dict(settings), "kinds": kinds, "clean": clean,
                       "score": sum(ticks) / len(ticks) if ticks else float("inf")})
    ranked.sort(key=lambda c: (not c["clean"], c["score"]))
    data["ranked"] = ranked
    return data


def config_label(config):
    """Short text for one configuration, e.g. "tra fin side .25 map"."""
    if config["alg"] != "inflate":
        return config["alg"]
    s, help_ = config["settings"], Inflate.SETTING_HELP

    def short(name):
        return abbreviate(help_[name][2][s[name]][0])
    parts = [short("SCORE"), short("SHARE")]
    if s.get("HOLD_PATH"):
        parts.append("hold")
    if s.get("SIDE_WEIGHT") is not None:
        parts += ["side", short("SIDE_WEIGHT"), short("SIDE_MODE")]
    return " ".join(parts)


def benchmark_note(results):
    if results is None:
        return "No results yet. Run heuristic_grid.py --json results/benchmarks.json to fill this in."
    return (f"Average ticks over {results['seeds']} maps per density on a 40 x 75 field, turn penalty {results['turnPenalty']}, "
            f"cap 5. Ranked by the mean of both. Click a row to load it. * = some runs failed.")


def benchmark_rows(results, sim, stopped):
    if results is None:
        return []
    current = (sim.alg, {name: getattr(sim.planner, name) for name in Inflate.SETTINGS} if sim.alg == "inflate" else {})

    def is_current(config):
        return config["alg"] == current[0] and (config["alg"] != "inflate" or all(current[1].get(k) == v for k, v in config["settings"].items()))

    def load(config):
        def apply():
            sim.algSettings.update(config["settings"])
            sim.alg = config["alg"]
            stopped(sim.reset)()
        return apply

    rows = []
    shown = [(i, c) for i, c in enumerate(results["ranked"]) if i < BENCHMARK_ROWS or is_current(c)]
    for i, config in shown:
        cells = [str(i + 1), config_label(config) + ("" if config["clean"] else " *")]
        for kind in ("GridTesting (2.25%)", "dense (5%)"):
            row = config["kinds"].get(kind)
            cells.append(f"{row['ticksAvg']:.0f}" if row and row["ticksAvg"] is not None else "-")
        rows.append((cells, is_current(config), load(config)))
    return rows


def status_lines(sim):
    """The panel's status: tick, and the algorithm's answer (or current aim) against the best path on the true map."""
    best = sim.optimal
    bestLength = len(best["path"]) - 1 if best["path"] else "-"
    planner = sim.planner
    lines = [f"{sim.alg}, tick {sim.tick}" + ("  (done)" if sim.finished() else "")]
    if sim.finished():
        result = planner.result
        length = len(result["path"]) - 1 if result["path"] else "-"
        lines.append(f"answer: clearance {result['width']}, length {length}")
    else:
        lines.append(f"aiming at clearance {planner.pathWidth}" if planner.path else "sweeping")
    lines.append(f"best: clearance {best['width']}, length {bestLength}")
    return lines


def free_screen_rect():
    """(x, y, width, height) of the screen area a window can use: everything but the menu bar and dock.

    pygame does not report this, so it is asked of the SDL library pygame ships
    with. If that fails the whole screen is returned.
    """
    width, height = pygame.display.get_desktop_sizes()[0]
    try:
        folder = os.path.dirname(pygame.__file__)
        library = (glob.glob(os.path.join(folder, ".dylibs", "libSDL2-2*.dylib")) + glob.glob(os.path.join(folder, "SDL2.dll"))
                   + glob.glob(os.path.join(folder, "..", "pygame.libs", "libSDL2-2*.so*")))[0]
        bounds = (ctypes.c_int * 4)()  # an SDL_Rect: x, y, w, h
        if ctypes.CDLL(library).SDL_GetDisplayUsableBounds(0, bounds) == 0 and bounds[2] > 0 and bounds[3] > 0:
            return tuple(bounds)
    except Exception:
        pass
    return 0, 0, width, height


def open_window():
    """Opens a normal window, centred, that fills WINDOW_AREA of the free screen area, title bar included."""
    x, y, width, height = free_screen_rect()
    side = WINDOW_AREA ** 0.5  # shrinking both sides by this much shrinks the area by WINDOW_AREA
    frame_w, frame_h = int(width * side), int(height * side)
    left, top = x + (width - frame_w) // 2, y + (height - frame_h) // 2 + TITLE_BAR_H
    os.environ["SDL_VIDEO_WINDOW_POS"] = f"{left},{top}"
    pygame.display.set_caption("Path planning")
    return pygame.display.set_mode((frame_w, frame_h - TITLE_BAR_H))


def main():
    pygame.init()
    screen = open_window()
    clock = pygame.time.Clock()

    screen_width = int(screen.get_width() / SCALE_DOWN_FACTOR)
    screen_height = int(screen.get_height() / SCALE_DOWN_FACTOR)
    screen2 = pygame.Surface((screen_width, screen_height)).convert()
    screen2_scaled = pygame.Surface(screen.get_size()).convert()  # full-size copy, rebuilt only when the sim changes
    screenUI = pygame.Surface((screen_width, screen_height)).convert_alpha()
    font_regular = fonts["regular18"]
    font_small = fonts["regular13"]  # grid titles
    font_panel = fonts["regular16"]

    # Optional starting map, e.g. to replay one that benchmark.py flagged
    parser = argparse.ArgumentParser(description="Path planning visualizer")
    parser.add_argument("--seed", type=int, help="mine layout every slider setting starts on (default 0)")
    parser.add_argument("--mines", type=float, help="share of cells that are mines, e.g. 0.2")
    parser.add_argument("--map", choices=MAP_KINDS, help="how mines are placed (default uniform)")
    parser.add_argument("--artifact", action="store_true", help="start with the Claude artifact's sensing and movement model")
    parser.add_argument("--alg", choices=list(ALGS), help="search algorithm to start with (default inflate)")
    parser.add_argument("--turn", type=int, choices=TURN_PENALTIES, help="extra ticks per 90 degree turn (default 0)")
    parser.add_argument("--cap", type=int, help="widest clearance the algorithms aim for (default 5)")
    parser.add_argument("--walk", help="show an early-walking person: route,start,threshold, e.g. plan,0,0.99 (walker.py); "
                                       "turns on the mine belief, and the sensor needs hitRate < 1 for it to matter")
    args = parser.parse_args()
    options = {"seed": DEFAULT_SEED if args.seed is None else args.seed, "mineRate": args.mines, "alg": args.alg, "turnPenalty": args.turn, "maxClearance": args.cap,
               "mapKind": args.map, "sensing": ARTIFACT_SENSING if args.artifact else None}
    if args.walk:
        route, start, threshold = args.walk.split(",")
        options["walk"] = {"configs": [{"route": route, "start": int(start) if start.isdigit() else start, "threshold": float(threshold)}]}
    sim = Simulation(keepHistory=True, **{name: value for name, value in options.items() if value is not None})
    grid_area = (screen_width - PANEL_W, screen_height)
    layout = {}

    def relayout():
        """Fits the grids to the panel-free area; redone when the number of grids changes (switching algorithm)."""
        count = len(views_for(sim))
        if layout.get("count") == count:
            return
        tile, positions = layout_grids(grid_area, sim.world.width, sim.world.height, count)
        scale = tile * SCALE_DOWN_FACTOR * TRAIL_SUPERSAMPLE
        drone_layer = pygame.Surface((sim.world.width * scale, sim.world.height * scale)).convert()
        layout.update(count=count, tile=tile, positions=positions, drone_layer=drone_layer, trail_layer=drone_layer.copy())

    ui = {"playing": False}

    def toggle_play():
        ui["playing"] = not ui["playing"] and not sim.finished()

    def stopped(change):
        """Wraps a settings change: it resets the sim, so playback stops."""
        def run(*args):
            change(*args)
            ui["playing"] = False
        return run

    def step_cap(delta):
        cap = sim.maxClearance + delta
        if CLEARANCE_CAPS[0] <= cap <= CLEARANCE_CAPS[1]:
            stopped(sim.set_max_clearance)(cap)

    def described(control, what, option=None):
        """A control with its notes underneath: what the setting does, then what the selected option does."""
        widgets = [control, panel.Note(what)]
        if option:
            widgets.append(panel.Note(option, panel.OPTION_NOTE_COLOR))
        return widgets

    def set_sensing(values):
        sim.sensing.update(values)
        sim.reset()

    def sensing_setting(name):
        """A described Choice over one of the sim's SENSING settings."""
        title, options, what = SENSING_OPTIONS[name]
        moves = {False: "4-way", True: "8-way"}

        def shown(value):
            return moves[value] if name == "eightWay" else str(value)
        return described(panel.Choice(lambda: f"{title}: {shown(sim.sensing[name])}", list(options), lambda: sim.sensing[name],
                                      lambda value: stopped(sim.set_sensing)(name, value), shown), what)

    def map_slider(name, label, low, high, step, what):
        """A described Slider over one of the Simulation's mapParams."""
        return described(panel.Slider(lambda: label(sim.mapParams[name]), sim.mapParams[name], low, high, step,
                                      lambda value: stopped(sim.set_map_param)(name, value)), what)

    def alg_setting(cls, name):
        """A described Choice over one of an algorithm's SETTINGS (shown only while that algorithm runs)."""
        title, what, options = cls.SETTING_HELP[name]
        choice = panel.Choice(lambda: f"{title}: {options[getattr(sim.planner, name)][0]}", list(cls.SETTINGS[name]),
                              lambda: getattr(sim.planner, name), lambda value: stopped(sim.set_alg_setting)(name, value),
                              lambda value: abbreviate(options[value][0]))
        return described(choice, what, lambda: options[getattr(sim.planner, name)][1])

    results = load_benchmarks()

    def best_settings(alg):
        """algs.BEST_SETTINGS for `alg`, else the fastest clean config in the benchmark table, else {}."""
        if alg in BEST_SETTINGS:
            return dict(BEST_SETTINGS[alg])
        ranked = results["ranked"] if results else []
        return next((dict(c["settings"]) for c in ranked if c["alg"] == alg and c["clean"]), {})

    def switch_alg(alg):
        """Switches algorithm and loads its best benchmarked settings."""
        sim.algSettings.update(best_settings(alg))
        sim.set_alg(alg)

    sim.algSettings.update(best_settings(sim.alg))
    sim.reset()
    controls = panel.Panel((screen_width - PANEL_W, 0, PANEL_W, screen_height), [
        panel.Section("Status", [panel.Text(lambda: status_lines(sim))]),
        panel.Section("Playback", [
            panel.Row(panel.Button(lambda: "Pause" if ui["playing"] else "Play", toggle_play),
                      panel.Button("Reset", stopped(sim.reset))),
            *described(panel.Row(panel.Button("Back", lambda: sim.step_back), panel.Button("Step", lambda: sim.step)),
                       "Back and Step move one tick. Hold either to keep going. Reset puts the drones back on the same map."),
        ], open=False),
        panel.Section("Map", [
            *described(panel.Button("Randomize", stopped(sim.randomize)), "A new mine layout with the same settings."),
            *described(panel.Choice(lambda: f"map: {sim.mapKind}", list(MAP_KINDS), lambda: sim.mapKind, stopped(sim.set_map_kind)),
                       "How the mines are placed. The 3 rows at each end always stay clear.", lambda: MAP_HELP[sim.mapKind]),
            panel.Section(None, [
                *described(panel.Slider(lambda: f"mines {sim.mineRate * 100:.2f}%", sim.mineRate, 0.0, MAX_MINE_RATE,
                                        MINE_RATE_STEP, stopped(sim.set_mine_rate)),
                           "Share of cells holding a mine."),
            ], visible=lambda: sim.mapKind == "uniform"),
            panel.Section(None, [
                *map_slider("rampBottom", lambda v: f"bottom {v * 100:.2f}%", 0.0, MAX_MINE_RATE, MINE_RATE_STEP,
                            "Mine rate on the bottom row, where the drones start."),
                *map_slider("rampTop", lambda v: f"top {v * 100:.2f}%", 0.0, MAX_MINE_RATE, MINE_RATE_STEP,
                            "Mine rate on the top row. Rows in between blend linearly."),
            ], visible=lambda: sim.mapKind == "ramp"),
            panel.Section(None, [
                *map_slider("gapWidth", lambda v: f"gap {max(1, v - 1)}-{v + 1} wide", *GAP_WIDTHS, 1,
                            "Median width of the gap in each horizontal line. Each gap is within 1 of it."),
                *map_slider("hLines", lambda v: f"{max(0, v - 1)}-{v + 1} across", *H_LINES, 1,
                            "Median number of horizontal lines. The real count is within 1 of it."),
                *map_slider("vLines", lambda v: f"{v} upright", *V_LINES, 1,
                            "How many vertical lines get scattered over the field."),
                *map_slider("vLength", lambda v: f"length {v - 2}-{v + 3}", *V_LENGTHS, 1,
                            "Median length of a vertical line. Lengths run from 2 below it to 3 above."),
            ], visible=lambda: sim.mapKind == "lines"),
        ], open=False),
        panel.Section("Drones and sensing", [
            *described(panel.Row(panel.Button("Perfect", stopped(lambda: set_sensing(SENSING))),
                                 panel.Button("Artifact", stopped(lambda: set_sensing(ARTIFACT_SENSING)))),
                       "Perfect is this sim's original model. Artifact copies the Claude artifact: 90% hits, 2 passes, slow scans, 8-way moves."),
            *[w for name in SENSING_OPTIONS for w in sensing_setting(name)],
            *described(panel.Choice(lambda: f"start: {sim.spawn}", ["adjacent", "spread"], lambda: sim.spawn, stopped(sim.set_spawn)),
                       "Where the drones start on the bottom row: side by side in the middle, or spread evenly across it."),
        ], open=False),
        panel.Section("Algorithm", [
            *described(panel.Choice(lambda: f"alg: {sim.alg}", list(ALGS), lambda: sim.alg, stopped(switch_alg), ALG_TABS.get),
                       "Which search flies the drones. Switching loads its best settings found so far.", lambda: ALG_HELP[sim.alg]),
            *described(panel.Choice(lambda: f"turn penalty {sim.turnPenalty}", list(TURN_PENALTIES), lambda: sim.turnPenalty,
                                    stopped(sim.set_turn_penalty), str),
                       "Extra ticks a drone sits still for each 90-degree turn. A U-turn costs double."),
            *described(panel.Stepper(lambda: f"clearance cap {sim.maxClearance}", step_cap),
                       "The widest clearance either algorithm aims for. A wider real path gets reported at this width."),
            *[panel.Section(f"{alg} settings", [w for name in cls.SETTINGS for w in alg_setting(cls, name)],
                            visible=lambda alg=alg: sim.alg == alg)
              for alg, cls in ALGS.items() if getattr(cls, "SETTINGS", None) and getattr(cls, "SETTING_HELP", None)],
        ]),
        panel.Section("Benchmarks", [
            panel.Note(lambda: benchmark_note(results)),
            panel.Table([("#", 0.09, "left"), ("settings", 0.55, "left"), ("2.25%", 0.18, "right"), ("5%", 0.18, "right")],
                        lambda: benchmark_rows(results, sim, stopped)),
        ], open=False),
        panel.Section("Keys", [panel.Text(lambda: ["space: play / pause", "left / right: step back / forward (hold to repeat)",
                                                   "esc: quit"])], open=False),
    ], font_panel, fonts["regular14"], [fonts["bold19"], fonts["bold16"]])

    pygame.mouse.set_visible(False)
    step_timer = 0.0
    held_action = None  # sim.step or sim.step_back while its key or button is held down
    hold_time = 0.0     # how long it has been held
    drawn_version = None
    last_time = time.time()

    running = True
    while running:
        now = time.time()
        dt = now - last_time
        last_time = now

        mx, my = pygame.mouse.get_pos()
        mx, my = mx / SCALE_DOWN_FACTOR, my / SCALE_DOWN_FACTOR

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    running = False
                if event.key == pygame.K_SPACE:  # play / pause
                    toggle_play()
                    step_timer = 0.0
                elif event.key in (pygame.K_RIGHT, pygame.K_LEFT):  # step forward / back; hold to repeat
                    ui["playing"] = False
                    held_action = sim.step_back if event.key == pygame.K_LEFT else sim.step
                    held_action()
                    hold_time, step_timer = 0.0, 0.0
            if event.type == pygame.KEYUP and event.key in (pygame.K_RIGHT, pygame.K_LEFT):
                held_action = None
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                result = controls.mouse_down((event.pos[0] / SCALE_DOWN_FACTOR, event.pos[1] / SCALE_DOWN_FACTOR))
                if callable(result):  # Step or Back: take one step now, repeat while held
                    ui["playing"] = False
                    held_action = result
                    held_action()
                    hold_time, step_timer = 0.0, 0.0
            if event.type == pygame.MOUSEWHEEL:
                controls.wheel(event.y)
            if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                controls.mouse_up()
                held_action = None
        controls.mouse_move((mx, my))

        # ---------------- Simulation: auto-step while playing, or repeat a step once it has been held long enough
        if held_action:
            hold_time += dt
        if ui["playing"] or (held_action and hold_time >= HOLD_DELAY):
            step_timer += dt
            while step_timer >= 1 / STEPS_PER_SECOND:
                step_timer -= 1 / STEPS_PER_SECOND
                (held_action or sim.step)()
            if sim.finished():
                ui["playing"] = False

        # ---------------- Grids: redraw and rescale only when the sim changed
        version = (sim.version, sim.world.version, sim.liveMap.version)
        if version != drawn_version:
            relayout()
            draw_grids(screen2, sim, layout["tile"], layout["positions"], font_small)
            pygame.transform.scale(screen2, screen.get_size(), screen2_scaled)
            draw_drones(screen2_scaled, layout["drone_layer"], layout["trail_layer"], sim, layout["tile"], layout["positions"][0])
            drawn_version = version

        # ---------------- UI overlay (redrawn every frame)
        screenUI.fill((0, 0, 0, 0))
        controls.draw(screenUI, (mx, my))
        drawText(screenUI, FPS_COLOR, font_regular, 5, screen_height - 24, str(round(clock.get_fps())), BACKGROUND_COLOR, 1,
                 antiAliasing=False)
        pygame.draw.circle(screenUI, BACKGROUND_COLOR, (mx + 1, my + 1), 2, 1)
        pygame.draw.circle(screenUI, CURSOR_COLOR, (mx, my), 2, 1)

        screen.blit(screen2_scaled, (0, 0))
        screen.blit(pygame.transform.scale(screenUI, screen.get_size()), (0, 0))

        pygame.display.update()
        clock.tick(FPS)

    pygame.quit()


if __name__ == "__main__":
    main()
