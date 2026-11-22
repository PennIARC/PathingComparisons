"""Position-uncertainty-aware mine belief: the drift fix that replaces a blanket margin (comms["spread"], off by default).

Without RTK a drone records each reading at its believed cell, true cell + error e (comms.Drift). The drone knows its
own uncertainty (sigma, as a real filter knows its covariance), so instead of trusting the believed cell it keeps, per
cell c, the log-odds L(c) that a mine is there, and updates it from batches of readings ("windows") that share one
error:

  A window is one drone's readings over `spreadWindow` ticks (the error is strongly correlated over that span, so the
  whole window is treated as taken with a single unknown error e). It holds D, the believed cells that read "mine", and
  C, the believed cells that read clean. For each candidate error e (a rounded Gaussian kernel K, radius ceil(3 sigma))
  the window's likelihood given the current map belief p is
      G(e) = prod_{b in D} (h p(b - e) + fp) * prod_{b in C} (1 - h p(b - e) - fp)
  (with h, fp the model's hit and false-positive rates). A(e) = K(e) G(e) is then the posterior over the window's error:
  readings that line up with mines already believed in pull e towards that alignment (map matching), which is what
  lets repeated passes from different positions sharpen a mine's location and explain away its neighbours.
  For a cell c, with S_D(c) = sum_e A(e) [c + e in D], S_C likewise for C, S_O the rest (c + e unread):
      LR(c) = [S_D h / (h p_c + fp) + S_C (1 - h) / (1 - h p_c - fp) + S_O]
            / [S_D fp / (h p_c + fp) + S_C (1 - fp) / (1 - h p_c - fp) + S_O]
  (dividing out c's own factor of G), and L(c) += log LR(c). A detection raises a neighbourhood in proportion to the
  chance the mine is there; a clean window lowers a cell only as far as the chance the cell was really under the
  footprint (so lane-edge cells a drifted drone may have missed stay uncertified); and a mine read at the wrong cell
  does not certify its true cell clear, since the detection explains the clean reading there.

The belief drives the planner's map as detection.Detector's belief does: a cell is a known mine when p > spreadMineP,
and Cell.looks holds its evidence in clean-pass equivalents, floor(passesNeeded * (L0 - L) / (L0 - clearL)), so every
planner's "looks >= passesNeeded" test means "certified clear" without changing the planners.

Keys (comms dict):
  spread        True: use this belief (needs drift or bias to matter; with neither it still works, kernel = one cell)
  spreadSigma   sigma (cells) the drone believes its error has; None: comms["drift"]
  spreadWindow  ticks of readings fused as one window with one error (10)
  spreadClearP  belief below which a cell is certified clear; None: the belief left after passesNeeded clean windows
                that each covered spreadCover (0.99) of the cell's error kernel, at the model hit rate
  spreadCover   see spreadClearP
  spreadMineP   belief above which a cell is a known mine (0.9)
Limitations: the model uses one hit rate (the footprint centre's, outside hard regions) for every reading; the real
draws still use detection.Detector's per-cell rates if a detect group is on.
"""
import math
import random

import numpy as np
from scipy import ndimage

from detection import HIT_CAP, L_BOUND, Detector, logit

DEFAULTS = {"spread": False, "spreadSigma": None, "spreadWindow": 10, "spreadClearP": None, "spreadCover": 0.99,
            "spreadMineP": 0.9, "spreadMatch": False}


def settings(comms):
    return {**DEFAULTS, **{k: v for k, v in comms.items() if k in DEFAULTS}}


def spreading(comms):
    return bool(comms.get("spread"))


def kernel(sigma):
    """(R, K): K[(2R+1, 2R+1)] indexed [ey + R, ex + R], the chance the rounded error is (ex, ey); independent axes."""
    if sigma <= 0:
        return 0, np.ones((1, 1))
    R = max(1, math.ceil(3 * sigma))
    cdf = lambda v: 0.5 * (1 + math.erf(v / (sigma * math.sqrt(2))))
    axis = np.array([cdf(k + 0.5) - cdf(k - 0.5) for k in range(-R, R + 1)])
    axis /= axis.sum()
    return R, np.outer(axis, axis)


class SpreadBelief:
    def __init__(self, sim):
        c = settings(sim.comms)
        self.sim = sim
        sigma = c["spreadSigma"] if c["spreadSigma"] is not None else float(sim.comms.get("drift", 0.0))
        self.R, self.K = kernel(float(sigma))
        self.logK = np.log(np.maximum(self.K, 1e-300))
        self.window = max(1, int(c["spreadWindow"]))
        self.match = bool(c["spreadMatch"])
        s = sim.sensing
        self.passes, self.seed = s["passesNeeded"], sim.seed
        self.detector = sim.detector  # real per-cell rates (hard regions, edge) for the draws, if a detect group is on
        fpRate = self.detector.fp if self.detector else 0.0
        self.h, self.fp = Detector.model_rates(min(s["hitRate"], HIT_CAP), fpRate)
        prior = (self.detector.d["prior"] if self.detector else 0.0225)
        self.L0 = logit(prior)
        self.mineL = logit(c["spreadMineP"])
        if c["spreadClearP"] is None:
            cover = self.h * c["spreadCover"]
            self.clearL = self.L0 - self.passes * math.log((1 - self.fp) / (1 - cover))
        else:
            self.clearL = logit(c["spreadClearP"])
        self.span = self.L0 - self.clearL
        width, height = sim.size
        self.start = (width // 2, height - 1)
        self.L = np.full((height, width), self.L0)
        self.reads = {}    # believed cell -> readings recorded there, the noise key (as Detector's belief mode)
        self.windows = {}  # drone index -> (tick opened, {believed cell: detected})

    # ---------------- Readings

    def sense(self, drone, offset):
        """Drone.sense under the belief: the same once-per-pass rule; readings go into the drone's open window."""
        if not drone.scanning or drone.paused:
            return
        sim, world, liveMap = self.sim, self.sim.world, self.sim.liveMap
        px, py = drone.position
        ox, oy = offset or (0, 0)
        hidden = world.noFly
        opened, cells = self.windows.setdefault(drone.index, (sim.tick, {}))
        for tx, ty in drone.visible_cells(world):
            if (tx, ty) in hidden:
                continue
            x, y = tx + ox, ty + oy
            if not world.in_bounds(x, y):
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
            real = world.cells[ty][tx].isMine
            if self.detector:
                hit, fp = self.detector.rates((tx, ty), max(abs(tx - px), abs(ty - py)) == self.detector.sight)
            else:
                hit, fp = self.sim.sensing["hitRate"], 0.0
            n = self.reads.get((x, y), 0)
            self.reads[(x, y)] = n + 1
            if real and hit >= 1:
                detected = True
            else:
                draw = random.Random(f"{self.seed},{x},{y},{n}").random()
                detected = draw < (hit if real else fp)
            cells[(x, y)] = cells.get((x, y), False) or detected

    def flush(self, tick, force=False):
        """Fuses every window that is `spreadWindow` ticks old (all of them with force)."""
        for i in list(self.windows):
            opened, cells = self.windows[i]
            if force or tick - opened >= self.window:
                del self.windows[i]
                if cells:
                    self._fuse(i, cells)

    # ---------------- Fusing one window

    def _fuse(self, droneIndex, cells):
        R, h, fp = self.R, self.h, self.fp
        height, width = self.L.shape
        bx = np.array([c[0] for c in cells])
        by = np.array([c[1] for c in cells])
        det = np.array(list(cells.values()))
        p = 1 / (1 + np.exp(-self.L))
        padded = np.pad(p, R)  # no mines outside the field
        ey, ex = np.mgrid[-R:R + 1, -R:R + 1]
        ey, ex = ey.ravel(), ex.ravel()
        pt = padded[by[:, None] - ey[None, :] + R, bx[:, None] - ex[None, :] + R]  # belief of the true cell, per error
        if self.match:  # error posterior from the map (map matching)
            f = np.where(det[:, None], h * pt + fp, 1 - h * pt - fp)
            logA = self.logK.ravel() + np.log(f).sum(axis=0)
            A = np.exp(logA - logA.max()).reshape(2 * R + 1, 2 * R + 1)
        else:  # the prior error kernel: every window stands on its own
            A = self.K
        x0, x1 = max(0, bx.min() - R), min(width, bx.max() + R + 1)
        y0, y1 = max(0, by.min() - R), min(height, by.max() + R + 1)
        D = np.zeros((y1 - y0, x1 - x0))
        C = np.zeros_like(D)
        D[by[det] - y0, bx[det] - x0] = 1
        C[by[~det] - y0, bx[~det] - x0] = 1
        SD = ndimage.correlate(D, A, mode="constant")
        SC = ndimage.correlate(C, A, mode="constant")
        SO = np.maximum(A.sum() - SD - SC, 0)
        pc = p[y0:y1, x0:x1]
        gD, gC = h * pc + fp, 1 - h * pc - fp
        num = SD * h / gD + SC * (1 - h) / gC + SO
        den = SD * fp / gD + SC * (1 - fp) / gC + SO
        dL = np.log(np.maximum(num, 1e-300)) - np.log(np.maximum(den, 1e-300))
        patch = self.L[y0:y1, x0:x1]
        patch += dL
        np.clip(patch, -L_BOUND, L_BOUND, out=patch)
        self._publish(droneIndex, x0, x1, y0, y1, set(cells))

    def _publish(self, droneIndex, x0, x1, y0, y1, read):
        """Writes the belief of the fused patch onto the live map: known mines, and looks in clean-pass equivalents."""
        sim, liveMap, mines = self.sim, self.sim.liveMap, self.sim.knownMines
        hidden = liveMap.noFly
        drone = next((d for d in sim.fleet if d.index == droneIndex), None)
        outbox = drone.outbox if drone is not None else None
        rows = self.L[y0:y1, x0:x1].tolist()
        changed = False
        for yy, row in enumerate(rows):
            y = y0 + yy
            for xx, L in enumerate(row):
                x = x0 + xx
                if (x, y) in hidden:
                    continue
                isMine = L > self.mineL and (x, y) != self.start
                looks = 0 if isMine else max(0, math.floor(self.passes * (self.L0 - L) / self.span + 1e-9))
                cell = liveMap.cells[y][x]
                searched = cell.searched or (x, y) in read
                if cell.isMine == isMine and cell.looks == looks and cell.searched == searched:
                    continue
                cell.isMine, cell.looks, cell.searched = isMine, looks, searched
                changed = True
                if isMine:
                    mines.add((x, y))
                else:
                    mines.discard((x, y))
                if outbox is not None:
                    outbox.append((x, y, isMine, looks))
        if changed:
            liveMap.touch()

    def probability(self, cell):
        return 1 / (1 + math.exp(-self.L[cell[1], cell[0]]))
