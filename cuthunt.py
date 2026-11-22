"""CutHunt: Inflate plus a hunt for the cut that proves the upper bound (planar duality).

Inflate proves width K by certifying a level-K band (lower bound) and, as a side
effect of re-planning around mines, waiting until seen mines block level K + 1
(upper bound). Measured on the benchmark maps, that second part is slow: with
perfect sensing Inflate spends roughly a third of its run after its lower bound
already equals the optimum, rerouting its level K + 1 path one mine at a time.

On a planar grid, start and top row are disconnected at level k exactly when
cells blocked at level k (within k - 1 of a mine, or of a side wall) form a
chain from the left wall to the right wall: the min s-t cut is a shortest path
in the dual graph (Itai & Shiloach 1979; Reif 1983). An 8-connected chain blocks
4-way walkers, a 4-connected one blocks 8-way walkers. So the upper bound can
be attacked directly: run a 0-1 BFS across the field in the dual, where a
cell already blocked costs 0, a free cell that an unseen cell could still block
costs 1, and a free cell that nothing unseen can block is impassable. The
cheapest chain is the cut closest to completion; its free cells are the gaps,
and scanning the unseen cells within k - 1 of them either finds the mines
that close the cut (the upper bound drops) or shows that chain cannot close
(the BFS moves on to the next one). This is the LazySP "fail-fast" idea
(Dellin & Srinivasa 2016) turned around: test first what is most likely to
change the answer, here the gaps of the nearest cut rather than the cells of
the current path.

The hunt runs at level Kopt while Kopt > Lexp, and only while the cheapest
chain needs at most MAX_MINES more mines (gap cells / (2k - 1), a diamond's
span); otherwise level Kopt is probably open and the hunt is not worth it.
Settings on top of Inflate's:

HUNTERS     most drones that fly hunt legs at once; the rest work the band, and help the
            hunt only when the band has nothing open for them
CUT_WEIGHT  0: hunt cells are not in the band drones' pool. Above 0: hunt cells join every
            band drone's pool, each worth this much in a leg's value (band cells that are
            also hunt cells get it too), so band drones scan the gaps first
MAX_MINES   largest estimated number of missing mines for which the cut is hunted
"""
import collections
import math

import numpy as np
from scipy import ndimage

import clearance
from algs import Inflate
from Grid import NEIGHBOURS

INF = 10 ** 9


class CutHunt(Inflate):
    HUNTERS = 0      # best on 10 seeds (perfect sensing): the hunt cells join every drone's pool instead
    CUT_WEIGHT = 2.0
    MAX_MINES = 2
    SCORE = "travel"
    SETTINGS = {
        **Inflate.SETTINGS,
        "HUNTERS": (0, 1, 2, 3),
        "CUT_WEIGHT": (0.0, 1.0, 2.0, 4.0),
        "MAX_MINES": (1, 2, 3, 4),
    }
    SETTING_HELP = {
        **Inflate.SETTING_HELP,
        "HUNTERS": ("hunters", "Drones that only hunt the chain of mines that would cap the width.", {
            0: ("0", "No dedicated hunters: hunt cells join every drone's list instead."),
            1: ("1", "One drone hunts while the rest scan the band."),
            2: ("2", "Two drones hunt."),
            3: ("3", "Three drones hunt."),
        }),
        "CUT_WEIGHT": ("cut weight", "How much a hunt cell counts in a band drone's leg score.", {
            0.0: ("0", "Band drones ignore hunt cells."),
            1.0: ("1", "A hunt cell counts like a band cell."),
            2.0: ("2", "A hunt cell counts double."),
            4.0: ("4", "A hunt cell counts four times."),
        }),
        "MAX_MINES": ("max mines", "Hunt only when the chain is this few mines from closing.", {
            1: ("1", "Hunt only when one mine would close the chain."),
            2: ("2", "Hunt when up to two mines would close it."),
            3: ("3", "Hunt when up to three mines would close it."),
            4: ("4", "Hunt when up to four mines would close it."),
        }),
    }

    def __init__(self, grid, drones, mines):
        super().__init__(grid, drones, mines)
        self.cutNeed = set()   # unseen cells whose scan could close the nearest level-Kopt cut
        self.cutLevel = 0      # level the hunt is for
        self.gapCells = []     # free cells of the chain being hunted (for inspection)

    # ---------------- The dual: nearest cut at level k

    def find_cut(self, k):
        """(estimated missing mines, gap cells) of the cheapest left-to-right blocking chain at level k; (None, []) if none can form."""
        if k < 1:
            return None, []
        dist = self.optimistic_dist()
        blocked = dist < k
        unseen = (self.looks_mask() == 0) & ~self.mine_mask()
        if k == 1:
            blockable = unseen.copy()
        elif unseen.any():
            dU = ndimage.distance_transform_cdt(~unseen, metric="chessboard" if self.eightWay else "taxicab")
            blockable = dU <= k - 1
        else:
            blockable = np.zeros_like(unseen)
        h, w = blocked.shape
        cost = np.where(blocked, 0, np.where(blockable, 1, INF)).tolist()
        # dual adjacency: 8-connected chains block 4-way walkers, 4-connected chains block 8-way walkers
        steps = NEIGHBOURS if self.eightWay else NEIGHBOURS + tuple(clearance.DIAGONALS)

        def bfs(col):
            d = [[INF] * w for _ in range(h)]
            parent = {}
            dq = collections.deque()
            for y in range(h):
                c = cost[y][col]
                if c < INF:
                    d[y][col] = c
                    parent[(col, y)] = None
                    (dq.appendleft if c == 0 else dq.append)((c, col, y))
            while dq:
                dc, x, y = dq.popleft()
                if dc > d[y][x]:
                    continue
                for dx, dy in steps:
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < w and 0 <= ny < h:
                        c = cost[ny][nx]
                        if c >= INF:
                            continue
                        nd = dc + c
                        if nd < d[ny][nx]:
                            d[ny][nx] = nd
                            parent[(nx, ny)] = (x, y)
                            (dq.appendleft if c == 0 else dq.append)((nd, nx, ny))
            return d, parent

        dL, pL = bfs(0)
        dR, pR = bfs(w - 1)
        best, bestCell = INF, None
        for y in range(h):
            for x in range(w):
                if dL[y][x] < INF and dR[y][x] < INF:
                    g = dL[y][x] + dR[y][x] - cost[y][x]
                    if g < best or (g == best and bestCell and y > bestCell[1]):  # ties: nearer the drones
                        best, bestCell = g, (x, y)
        if bestCell is None or best == 0:
            return None, []
        chain = []
        for parent in (pL, pR):
            cell = bestCell
            while cell is not None:
                chain.append(cell)
                cell = parent[cell]
        gaps = sorted({c for c in chain if cost[c[1]][c[0]] == 1})
        return math.ceil(best / (2 * k - 1)), gaps

    def refresh_cut(self):
        """Re-picks the cut to hunt (at level Kopt) and the unseen cells to scan for it."""
        self.cutNeed, self.gapCells, self.cutLevel = set(), [], 0
        if self.done or self.Kopt <= self.Lexp:
            return
        k = self.Kopt
        mines, gaps = self.find_cut(k)
        if mines is None or mines > self.MAX_MINES:
            return
        self.cutLevel, self.gapCells = k, gaps
        cells = clearance.band(gaps, k, self.grid.width, self.grid.height, self.eightWay)  # cells within k - 1 of the gaps
        self.cutNeed = {c for c in cells if self.looks(c) == 0 and c not in self.mines}

    # ---------------- Levels, overridden to keep hunt claims

    def decide(self):
        kept = dict(self.claims)
        super().decide()
        if self.done:
            return
        self.refresh_cut()
        for cell, i in kept.items():
            if cell in self.cutNeed and cell not in self.claims:
                self.claims[cell] = i

    def plan(self, tick=0):
        if self.done:
            return
        if self.mine_version() != self.mineCount:
            self.decide()
        else:
            passes = self.passesNeeded if self.certifying else self.explore_passes()
            self.need = {cell for cell in self.need if self.looks(cell) < passes}
            hadCut = bool(self.cutNeed)
            self.cutNeed = {cell for cell in self.cutNeed if self.looks(cell) == 0}
            if hadCut and not self.cutNeed and self.Kopt > self.Lexp:  # chain scanned without closing: try the next one
                kept = dict(self.claims)
                self.refresh_cut()
                self.claims = kept
            live = self.need | self.cutNeed
            self.claims = {cell: i for cell, i in self.claims.items() if cell in live}
            if not self.need:
                if not self.certifying:
                    self.Lexp = self.k
                self.decide()
        if not self.done:
            self.move_drones()

    # ---------------- Handing out work

    def hunting(self):
        """Drone indices whose claims are hunt cells."""
        return {i for cell, i in self.claims.items() if cell in self.cutNeed and cell not in self.need}

    def hand_out(self, needy):
        hunters = self.hunting()
        for drone in sorted(needy, key=lambda d: d.index):
            cutOpen = {c for c in self.cutNeed if c not in self.claims}
            bandOpen = self.open_cells(drone)
            leg = None
            if cutOpen and len(hunters) < self.HUNTERS:
                leg = self.weighted_leg(drone, cutOpen, {})
                if leg:
                    hunters.add(drone.index)
            if leg is None:
                weight = {}
                pool = set(bandOpen)
                if self.CUT_WEIGHT > 0 and cutOpen:
                    pool |= cutOpen
                    weight = dict.fromkeys(cutOpen, self.CUT_WEIGHT)
                leg = self.weighted_leg(drone, pool, weight) if pool else None
                if leg is None and cutOpen:
                    leg = self.weighted_leg(drone, cutOpen, {})
            if leg:
                self.take(drone, leg)

    def next_leg(self, drone, exclude):
        """Queued orders (Inflate's QUEUE / FALLBACK): the next leg as a band drone picks it, hunt cells weighted."""
        cutOpen = {c for c in self.cutNeed if c not in self.claims} - exclude
        pool = self.open_cells(drone) - exclude
        weight = {}
        if self.CUT_WEIGHT > 0 and cutOpen:
            pool |= cutOpen
            weight = dict.fromkeys(cutOpen, self.CUT_WEIGHT)
        leg = self.weighted_leg(drone, pool, weight) if pool else None
        if leg is None and cutOpen:
            leg = self.weighted_leg(drone, cutOpen, {})
        return leg

    def weighted_leg(self, drone, cells, weight):
        """Inflate.best_leg with an explicit cell -> value map (cells not listed are worth 1)."""
        if not cells:
            return None
        here = drone.position
        travel = self.SCORE == "travel"
        occupied = self.blocked_cells(drone)  # see Inflate.best_leg
        noFly = self.grid.noFly  # legs stop at known obstacles
        nearest = sorted((c for c in cells if c not in occupied and c not in noFly), key=lambda c: (self.steps(here, c), c[1], c[0]))[:self.CANDIDATES]

        def value(found):
            return sum(weight.get(c, 1) for c in found)
        slow = max(1, self.scanSlow)
        best = None
        for start in nearest + [here]:
            trip, corner = self.steps(here, start), None
            seenOnTrip = set()
            if travel and trip and self.scanSlow <= 1:
                if self.eightWay:
                    seenOnTrip = self.seen_along([here, start], cells)
                else:
                    options = []
                    for c in {(start[0], here[1]), (here[0], start[1])}:
                        options.append((len(seen := self.seen_along([here, c, start], cells)), c, seen))
                    _, corner, seenOnTrip = max(options, key=lambda o: (o[0], o[1]))
            for ux, uy in NEIGHBOURS:
                x, y = start
                seen, k, last = set(), 0, 0
                while self.grid.in_bounds(x, y) and (x, y) not in noFly and not (self.passesNeeded > 1 and (x, y) in occupied):
                    gain = self.footprint(x, y) & cells - seen - seenOnTrip
                    if (x, y) == here and k == 0:
                        gain = set()
                    if gain:
                        seen |= gain
                        last = k
                    if k - last >= self.LEG_GAP:
                        break
                    k += 1
                    x, y = x + ux, y + uy
                if not seen and not seenOnTrip:
                    continue
                if travel:
                    score = (value(seen) + value(seenOnTrip)) / (trip + last * slow + 1)
                elif seen:
                    score = value(seen) / (last * slow + 1)
                else:
                    continue
                if score <= 0:
                    continue
                if best is None or score > best["score"]:
                    best = {"score": score, "corner": corner, "start": start,
                            "end": (start[0] + ux * last, start[1] + uy * last), "seen": seen | seenOnTrip}
        return best
