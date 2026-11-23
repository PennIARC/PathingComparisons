"""Imperfect mine detection (Simulation.detect): false positives, hard regions, a weaker footprint edge, a per-cell
mine belief, and an altitude knob. Absent keys are off; an empty dict never builds a Detector, so old results stay.

Keys:
  fpRate       chance one reading of a mine-free cell reads as a mine (false positive); above 0 turns the belief on
  hitEdge      hit rate on the footprint's edge (Chebyshev distance = sight) as a fraction of the centre's
  hardRegions  fraction of the field covered by a few seeded blobs (hardBlobs, default 3) where the hit rate is
               multiplied by hardHit (0.6) and the false-positive rate by hardFp (5); hardKnown (True): the belief
               knows which cells are hard (they look different, e.g. tall grass) and uses their rates
  belief       True: per-cell log-odds belief even with fpRate 0 (implied by fpRate > 0)
  prior        prior chance a cell is a mine (0.0225)
  mineP        belief above which a cell counts as a known mine (0.9): in the mine set and the optimistic map
  clearP       belief below which a cell counts as certified clear (the pessimistic map). Default: the belief left
               after passesNeeded clean readings at the footprint centre's rates, so with fpRate 0 and no edge or
               hard regions a cell is certified exactly when the old rule (passesNeeded clean passes) would
  altitude     "low" / "mid" / "high": overrides sensing sight and hitRate (see ALTITUDES)

With the belief on, Cell.looks holds the cell's evidence in clean-pass equivalents, floor(passesNeeded *
(L0 - L) / (L0 - logit(clearP))), so every planner's "looks >= passesNeeded" test means "certified clear" without
changing the planners. A false positive lowers it again, and a known mine can be retracted by later clean readings.
Whether the n-th reading of a cell detects is keyed by (seed, cell, n), so every algorithm gets the same luck.
"""
import math
import random

from Grid import NEIGHBOURS

ALTITUDES = {"low": (1, 0.95), "mid": (2, 0.85), "high": (3, 0.7)}  # altitude -> (sight, centre hit rate)
DEFAULTS = {"fpRate": 0.0, "hitEdge": 1.0, "hardRegions": 0.0, "hardHit": 0.6, "hardFp": 5.0, "hardBlobs": 3, "hardKnown": True,
            "belief": False, "prior": 0.0225, "mineP": 0.9, "clearP": None}
HIT_CAP = 0.999    # the belief never treats a reading as perfect (a hit rate of 1 would make a clean reading final)
FP_FLOOR = 1e-6    # ... nor a detection as certain (so even with fpRate 0 a mine could in principle be retracted)
L_BOUND = 30.0     # log-odds clamp, so evidence can always be outweighed


def logit(p):
    return math.log(p / (1 - p))


def apply_altitude(sensing, detect):
    """Overrides sensing's sight and hitRate from detect["altitude"], if set."""
    altitude = (detect or {}).get("altitude")
    if altitude:
        sensing["sight"], sensing["hitRate"] = ALTITUDES[altitude]


def hard_cells(fraction, blobs, seed, width, height):
    """About `fraction` of the field in `blobs` seeded random blobs grown cell by cell."""
    target = round(fraction * width * height)
    if target <= 0:
        return frozenset()
    rng = random.Random(f"{seed},hard")
    cells = set()
    per = math.ceil(target / blobs)
    for _ in range(blobs):
        seedCell = (rng.randrange(width), rng.randrange(height))
        blob, frontier = {seedCell}, [seedCell]
        while len(blob) < per and frontier:
            i = rng.randrange(len(frontier))
            cx, cy = frontier[i]
            options = [(cx + dx, cy + dy) for dx, dy in NEIGHBOURS
                       if 0 <= cx + dx < width and 0 <= cy + dy < height and (cx + dx, cy + dy) not in blob]
            if not options:
                frontier.pop(i)
                continue
            cell = rng.choice(options)
            blob.add(cell)
            frontier.append(cell)
        cells |= blob
    return frozenset(cells)


class Detector:
    def __init__(self, detect, sensing, seed, width, height, start):
        d = {**DEFAULTS, **detect}
        self.d = d
        self.seed, self.start = seed, start
        self.hit, self.sight, self.passes = sensing["hitRate"], sensing["sight"], sensing["passesNeeded"]
        self.fp, self.hitEdge = d["fpRate"], d["hitEdge"]
        self.belief = bool(d["belief"]) or self.fp > 0
        self.hard = hard_cells(d["hardRegions"], d["hardBlobs"], seed, width, height) if d["hardRegions"] else frozenset()
        self.L0 = logit(d["prior"])
        self.mineL = logit(d["mineP"])
        if d["clearP"] is None:
            hit, fp = self.model_rates(min(self.hit, HIT_CAP), self.fp)
            self.clearL = self.L0 - self.passes * math.log((1 - fp) / (1 - hit))
        else:
            self.clearL = logit(d["clearP"])
        self.span = self.L0 - self.clearL  # log-odds a cell must lose to be certified
        self.L = {}      # cell -> log-odds that it is a mine (belief mode)
        self.reads = {}  # cell -> readings taken of it (belief mode), the noise key

    @staticmethod
    def model_rates(hit, fp):
        hit, fp = min(hit, HIT_CAP), max(fp, FP_FLOOR)
        return max(hit, fp * 2), fp

    def rates(self, cell, edge, hard=True):
        """(hit rate, false-positive rate) of one reading of `cell`; `hard` False ignores the hard regions."""
        hit, fp = self.hit * (self.hitEdge if edge else 1), self.fp
        if hard and cell in self.hard:
            hit, fp = hit * self.d["hardHit"], fp * self.d["hardFp"]
        return hit, min(fp, 0.5)

    def misses_possible(self):
        """True if some reading can miss a mine even with hitRate 1 (weaker edge, or hard regions)."""
        return self.hitEdge < 1 or bool(self.hard and self.d["hardHit"] < 1)

    def probability(self, cell):
        """Belief that a cell is a mine (belief mode)."""
        return 1 / (1 + math.exp(-self.L.get(cell, self.L0)))

    def sense(self, drone, world, liveMap, offset=None):
        """Drone.sense with this detection model: same once-per-pass rule, per-cell rates, and the belief if on.

        `offset` (drift): readings of the true cells are recorded that many cells away. With limited comms each
        reading also goes into the drone's outbox as the cell's new state (looks, mine or not), since a belief can
        move either way."""
        if not drone.scanning:
            return
        px, py = drone.position
        ox, oy = offset or (0, 0)
        hidden = getattr(world, "noFly", ())  # ground under a canopy or clutter can never be read (obstacles)
        for tx, ty in drone.visible_cells(world):
            if (tx, ty) in hidden:
                continue
            x, y = tx + ox, ty + oy
            if offset and not world.in_bounds(x, y):
                continue
            # a drifted reading recorded on a known obstacle cell must not clear it: in belief mode it would lower the
            # cell's log-odds and drop it from the mines, so the person's path could cross a tree trunk or clutter.
            # (Without drift the recorded cell is the true one, which `hidden` already skips: no change there.)
            if offset and (x, y) in liveMap.noFly:
                continue
            last = drone.lastRead.get((x, y))
            if last and (last[0] == drone.passId or last[1] == drone.moves):
                continue
            drone.lastRead[(x, y)] = (drone.passId, drone.moves)
            drone.seenCells.add((x, y))
            known = liveMap.cells[y][x]
            drone.reads += 1
            if known.isMine or known.looks >= self.passes:
                drone.wasted += 1
            edge = max(abs(tx - px), abs(ty - py)) == self.sight
            hit, fp = self.rates((tx, ty), edge)
            real = world.cells[ty][tx].isMine
            if not self.belief:  # a detection is certain and final, as in Drone.sense
                if known.isMine:
                    continue
                isMine = real and (hit >= 1 or random.Random(f"{self.seed},{x},{y},{known.looks}").random() < hit)
                known.looks += 1
                if isMine:
                    drone.mines.add((x, y))
                liveMap.set_cell(x, y, searched=True, isMine=isMine)
                if drone.outbox is not None:
                    drone.outbox.append((x, y, isMine, known.looks))
                continue
            n = self.reads.get((x, y), 0)
            self.reads[(x, y)] = n + 1
            draw = random.Random(f"{self.seed},{x},{y},{n}").random()
            detected = draw < (hit if real else fp)
            mh, mf = self.model_rates(*self.rates((x, y), edge, self.d["hardKnown"]))
            L = self.L.get((x, y), self.L0) + (math.log(mh / mf) if detected else math.log((1 - mh) / (1 - mf)))
            L = self.L[(x, y)] = max(-L_BOUND, min(L_BOUND, L))
            isMine = L > self.mineL and (x, y) != self.start  # the person stands on the start cell
            if isMine:
                drone.mines.add((x, y))
            else:
                drone.mines.discard((x, y))
            looks = 0 if isMine else max(0, math.floor(self.passes * (self.L0 - L) / self.span + 1e-9))
            liveMap.set_cell(x, y, searched=True, isMine=isMine, looks=looks)
            if drone.outbox is not None:
                drone.outbox.append((x, y, isMine, looks))
