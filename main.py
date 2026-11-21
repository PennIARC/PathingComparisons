import argparse
import ctypes
import glob
import os
import time

import pygame

from Sim import Simulation
import clearance
from algs import ALGS
from palette import (BACKGROUND_COLOR, BUTTON_COLOR, BUTTON_HOVER_COLOR, CURSOR_COLOR, DONE_PATH_COLOR, FPS_COLOR, MINE_COLOR,
                     OPTIMAL_COLOR, PATH_COLOR, SEEN_COLOR, SLIDER_HANDLE_COLOR, TEXT_COLOR, UNSEEN_COLOR)
from text import drawText
from fontDict import fonts

# ---------------- Configuration
FPS = 60
WINDOW_AREA = 0.95      # share of the free screen area (not under the menu bar or dock) the window fills
TITLE_BAR_H = 28        # px the window's own title bar takes on macOS, counted as part of the window
SCALE_DOWN_FACTOR = 1   # draw at full resolution: the 40 x 150 field needs every pixel
PADDING = 20            # px (in scaled-down space) kept clear around each grid
TITLE_H = 16            # px above each grid for its title
BAR_H = 64              # px at the bottom for the two rows of controls
TILE_GAP = 1            # px between cells, which is what makes the grid visible
STEPS_PER_SECOND = 40   # auto-step speed while playing
BAND_OPACITY = 0.3         # how strongly a path's clearance band tints its cells
MAX_MINE_RATE = 0.1        # right-hand end of the mine slider
MINE_RATE_STEP = 0.0025    # the slider moves in steps of this size (0.25%)
MAX_CLUSTER_WEIGHT = 20.0  # right-hand end of the clustering slider; its left-hand end is 1x (no clustering)
CLUSTER_WEIGHT_STEP = 0.5
MAX_MINE_ROUNDS = 12   # right-hand end of the rounds slider; its left-hand end is 1 round
TURN_PENALTIES = (0, 1, 2)   # values the turn penalty's - / + buttons step through
CLEARANCE_CAPS = (1, 20)     # range of the clearance cap's - / + buttons (20 is the most a 40-wide field allows)
HOLD_DELAY = 0.2           # seconds an arrow key or the Step / Back button must be held before it starts repeating
TRAIL_SUPERSAMPLE = 2      # trails and drones are drawn this many times larger, then shrunk, to smooth their edges
TRAIL_WIDTH = 1.5          # trail thickness, in scaled-down px
DEFAULT_SEED = 0           # every combination of slider settings starts on this mine layout; Randomize changes it
TRAIL_OPACITY = 0.55       # how strongly a trail shows over the grid


def blend(base, over, opacity):
    return [int(base[i] + (over[i] - base[i]) * opacity) for i in range(3)]


# ---------------- Cell colours, one function per grid
def drone_view_color(sim, x, y):
    """Left grid: lighter where a drone has seen the cell, purple for mines the drones have found."""
    cell = sim.liveMap.cells[y][x]
    if cell.isMine:
        return MINE_COLOR
    return SEEN_COLOR if cell.searched else UNSEEN_COLOR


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


# (title, cell colour function, optional function that draws extra detail on top of each cell)
VIEWS = [
    ("Drone view", drone_view_color, None),
    ("Plan", plan_color, None),
    ("Mines + best path", mines_color, None),
]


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
    for (title, color_fn, detail_fn), (ox, oy) in zip(VIEWS, positions):
        drawText(surface, TEXT_COLOR, font, ox + width * tile_size / 2, oy - TITLE_H, title, justify="center")
        for y in range(height):
            for x in range(width):
                rect = pygame.Rect(ox + x * tile_size, oy + y * tile_size, fill, fill)
                pygame.draw.rect(surface, color_fn(sim, x, y), rect)
                if detail_fn:
                    detail_fn(surface, sim, x, y, rect)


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
    surface.blit(pygame.transform.smoothscale(layer, size), area)


def result_text(sim):
    """One line comparing the algorithm's answer (or current aim) with the best path on the true map."""
    best = sim.optimal
    bestLength = len(best["path"]) - 1 if best["path"] else "-"
    planner = sim.planner
    if sim.finished():
        result = planner.result
        length = len(result["path"]) - 1 if result["path"] else "-"
        return (f"{sim.alg} done in {sim.tick} ticks: clearance {result['width']} (best {best['width']}), "
                f"length {length} (best {bestLength})")
    aim = f"aiming at clearance {planner.pathWidth}" if planner.path else "sweeping"
    return f"{sim.alg} running, {aim} | best: clearance {best['width']}, length {bestLength}"


class Button:
    def __init__(self, rect, label):
        self.rect = pygame.Rect(rect)
        self.label = label

    def hit(self, pos):
        return self.rect.collidepoint(pos)

    def draw(self, surface, font, mouse_pos):
        pygame.draw.rect(surface, BUTTON_HOVER_COLOR if self.hit(mouse_pos) else BUTTON_COLOR, self.rect, 0, 3)
        pygame.draw.rect(surface, BUTTON_HOVER_COLOR, self.rect, 1, 3)
        drawText(surface, TEXT_COLOR, font, self.rect.centerx, self.rect.centery - font.get_height() / 2, self.label, justify="center")


class Slider:
    """Horizontal slider. `value` runs from min_value at the left end to max_value at the right, in multiples of step.

    `apply(value)` is called while dragging and returns True if the value changed something;
    `label()` gives the text shown to the right of the slider.
    """

    def __init__(self, rect, value, min_value, max_value, step, apply, label):
        self.rect = pygame.Rect(rect)
        self.value = value
        self.min_value = min_value
        self.max_value = max_value
        self.step = step
        self.apply = apply
        self.label = label
        self.dragging = False

    def hit(self, pos):
        return self.rect.inflate(8, 8).collidepoint(pos)

    def drag_to(self, x):
        """Moves the handle to pixel x. Returns the new value."""
        fraction = max(0.0, min(1.0, (x - self.rect.left) / self.rect.width))
        span = self.max_value - self.min_value
        self.value = self.min_value + round(fraction * span / self.step) * self.step
        return self.value

    def draw(self, surface):
        track_y = self.rect.centery
        handle_x = self.rect.left + self.rect.width * (self.value - self.min_value) / (self.max_value - self.min_value)
        pygame.draw.line(surface, BUTTON_HOVER_COLOR, (self.rect.left, track_y), (self.rect.right, track_y), 2)
        pygame.draw.line(surface, TEXT_COLOR, (self.rect.left, track_y), (handle_x, track_y), 2)
        pygame.draw.circle(surface, SLIDER_HANDLE_COLOR, (handle_x, track_y), 4)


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
    font_small = fonts["regular13"]

    # Optional starting map, e.g. to replay one that benchmark.py flagged
    parser = argparse.ArgumentParser(description="Path planning visualizer")
    parser.add_argument("--seed", type=int, help="mine layout every slider setting starts on (default 0)")
    parser.add_argument("--mines", type=float, help="share of cells that are mines, e.g. 0.2")
    parser.add_argument("--clustering", type=float, help="clustering multiplier, e.g. 10")
    parser.add_argument("--rounds", type=int, help="mine placement rounds, e.g. 8")
    parser.add_argument("--alg", choices=list(ALGS), help="search algorithm to start with (default inflate)")
    parser.add_argument("--turn", type=int, choices=TURN_PENALTIES, help="extra ticks per 90 degree turn (default 0)")
    parser.add_argument("--cap", type=int, help="widest clearance the algorithms aim for (default 5)")
    args = parser.parse_args()
    options = {"seed": DEFAULT_SEED if args.seed is None else args.seed, "mineRate": args.mines, "clusterWeight": args.clustering,
               "mineRounds": args.rounds, "alg": args.alg, "turnPenalty": args.turn, "maxClearance": args.cap}
    sim = Simulation(keepHistory=True, **{name: value for name, value in options.items() if value is not None})
    tile_size, positions = layout_grids((screen_width, screen_height), sim.world.width, sim.world.height, len(VIEWS))
    drone_layer_scale = tile_size * SCALE_DOWN_FACTOR * TRAIL_SUPERSAMPLE
    drone_layer = pygame.Surface((sim.world.width * drone_layer_scale, sim.world.height * drone_layer_scale)).convert()
    trail_layer = drone_layer.copy()

    # ---------------- Bottom bar, two rows. Top: Play, Back, Step, Reset, Randomize, algorithm, the turn penalty and
    # clearance cap steppers, then the tick counter. Bottom: the three mine sliders.
    button_h, gap = 22, 6
    widths = [44, 44, 44, 46, 74, 96]
    slider_w, status_w = 56, 60

    def step_turn(delta):
        i = TURN_PENALTIES.index(sim.turnPenalty) + delta
        if 0 <= i < len(TURN_PENALTIES):
            sim.set_turn_penalty(TURN_PENALTIES[i])

    def step_cap(delta):
        cap = sim.maxClearance + delta
        if CLEARANCE_CAPS[0] <= cap <= CLEARANCE_CAPS[1]:
            sim.set_max_clearance(cap)

    # (label text, what to call with -1 / +1, label width)
    stepper_specs = [(lambda: f"turn penalty {sim.turnPenalty}", step_turn, 94), (lambda: f"cap {sim.maxClearance}", step_cap, 46)]
    # (start value, left end, right end, step, what to call while dragging, label text, label width)
    slider_specs = [
        (sim.mineRate, 0.0, MAX_MINE_RATE, MINE_RATE_STEP, sim.set_mine_rate,
         lambda: f"mines {sim.mineRate * 100:.2f}%", 84),
        (sim.clusterWeight, 1.0, MAX_CLUSTER_WEIGHT, CLUSTER_WEIGHT_STEP, sim.set_cluster_weight,
         lambda: f"clustering {sim.clusterWeight:.1f}x", 106),
        (sim.mineRounds, 1, MAX_MINE_ROUNDS, 1, sim.set_mine_rounds,
         lambda: f"rounds {sim.mineRounds}", 64),
    ]
    row1_y = screen_height - BAR_H + 4
    row2_y = row1_y + button_h + 8

    row1_w = sum(widths) + gap * len(widths) + sum(2 * button_h + 12 + label_w + gap for _, _, label_w in stepper_specs) + status_w
    x = (screen_width - row1_w) // 2
    buttons = []
    for label, w in zip(["Play", "Back", "Step", "Reset", "Randomize", ""], widths):
        buttons.append(Button((x, row1_y, w, button_h), label))
        x += w + gap
    play_button, back_button, step_button, reset_button, randomize_button, alg_button = buttons
    steppers = []  # (minus button, plus button, label function, x of the label, apply)
    for label, apply, label_w in stepper_specs:
        minus = Button((x + 6, row1_y, button_h, button_h), "-")
        plus = Button((minus.rect.right + 6 + label_w, row1_y, button_h, button_h), "+")
        steppers.append((minus, plus, label, minus.rect.right + 6, apply))
        x = plus.rect.right + gap
    status_x = x + 6
    text_y = row1_y + (button_h - font_small.get_height()) / 2

    row2_w = sum(slider_w + gap + 10 + spec[-1] for spec in slider_specs)
    x = (screen_width - row2_w) // 2
    sliders = []  # (slider, x of its label)
    for value, low, high, step, apply, label, label_w in slider_specs:
        slider = Slider((x + 6, row2_y, slider_w, button_h), value, low, high, step, apply, label)
        sliders.append((slider, slider.rect.right + gap + 2))
        x = slider.rect.right + gap + 4 + label_w
    slider_text_y = row2_y + (button_h - font_small.get_height()) / 2

    pygame.mouse.set_visible(False)
    playing = False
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
                    playing = not playing and not sim.finished()
                    step_timer = 0.0
                elif event.key in (pygame.K_RIGHT, pygame.K_LEFT):  # step forward / back; hold to repeat
                    playing = False
                    held_action = sim.step_back if event.key == pygame.K_LEFT else sim.step
                    held_action()
                    hold_time, step_timer = 0.0, 0.0
            if event.type == pygame.KEYUP and event.key in (pygame.K_RIGHT, pygame.K_LEFT):
                held_action = None
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if play_button.hit((mx, my)):
                    playing = not playing and not sim.finished()
                    step_timer = 0.0
                elif step_button.hit((mx, my)) or back_button.hit((mx, my)):
                    playing = False
                    held_action = sim.step if step_button.hit((mx, my)) else sim.step_back
                    held_action()
                    hold_time, step_timer = 0.0, 0.0
                elif reset_button.hit((mx, my)):
                    sim.reset()
                    playing = False
                elif randomize_button.hit((mx, my)):
                    sim.randomize()
                    playing = False
                elif any(m.hit((mx, my)) or p.hit((mx, my)) for m, p, _, _, _ in steppers):
                    for minus, plus, _, _, apply in steppers:
                        if minus.hit((mx, my)) or plus.hit((mx, my)):
                            apply(-1 if minus.hit((mx, my)) else 1)
                    playing = False
                elif alg_button.hit((mx, my)):  # next algorithm, same map
                    names = list(ALGS)
                    sim.set_alg(names[(names.index(sim.alg) + 1) % len(names)])
                    playing = False
                else:
                    for slider, _ in sliders:
                        slider.dragging = slider.hit((mx, my))
            if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                for slider, _ in sliders:
                    slider.dragging = False
                held_action = None

        # Dragging a slider changes the mines, which puts the drones back at the start
        for slider, _ in sliders:
            if slider.dragging and slider.apply(slider.drag_to(mx)):
                playing = False

        # ---------------- Simulation: auto-step while playing, or repeat a step once it has been held long enough
        if held_action:
            hold_time += dt
        if playing or (held_action and hold_time >= HOLD_DELAY):
            step_timer += dt
            while step_timer >= 1 / STEPS_PER_SECOND:
                step_timer -= 1 / STEPS_PER_SECOND
                (held_action or sim.step)()
            if sim.finished():
                playing = False
        play_button.label = "Pause" if playing else "Play"
        alg_button.label = f"alg: {sim.alg}"

        # ---------------- Grids: redraw and rescale only when the sim changed
        version = (sim.version, sim.world.version, sim.liveMap.version)
        if version != drawn_version:
            draw_grids(screen2, sim, tile_size, positions, font_small)
            pygame.transform.scale(screen2, screen.get_size(), screen2_scaled)
            draw_drones(screen2_scaled, drone_layer, trail_layer, sim, tile_size, positions[0])
            drawn_version = version

        # ---------------- UI overlay (redrawn every frame)
        screenUI.fill((0, 0, 0, 0))
        for button in buttons:
            button.draw(screenUI, font_small, (mx, my))
        for minus, plus, label, label_x, _ in steppers:
            minus.draw(screenUI, font_small, (mx, my))
            plus.draw(screenUI, font_small, (mx, my))
            drawText(screenUI, TEXT_COLOR, font_small, label_x, text_y, label())
        for slider, label_x in sliders:
            slider.draw(screenUI)
            drawText(screenUI, TEXT_COLOR, font_small, label_x, slider_text_y, slider.label())
        drawText(screenUI, TEXT_COLOR, font_small, status_x, text_y, f"tick {sim.tick}" + ("  done" if sim.finished() else ""))
        drawText(screenUI, TEXT_COLOR, font_small, PADDING, 4, result_text(sim))
        drawText(screenUI, FPS_COLOR, font_regular, 5, screen_height - 30 / (SCALE_DOWN_FACTOR ** (1 / 1.8)),
                 str(round(clock.get_fps())), BACKGROUND_COLOR, 1, antiAliasing=False)
        pygame.draw.circle(screenUI, BACKGROUND_COLOR, (mx + 1, my + 1), 2, 1)
        pygame.draw.circle(screenUI, CURSOR_COLOR, (mx, my), 2, 1)

        screen.blit(screen2_scaled, (0, 0))
        screen.blit(pygame.transform.scale(screenUI, screen.get_size()), (0, 0))

        pygame.display.update()
        clock.tick(FPS)

    pygame.quit()


if __name__ == "__main__":
    main()
