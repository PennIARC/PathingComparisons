"""PruneSweep: boustrophedon lanes that skip every cell that can no longer change the proof.

Sources it adapts:
  - Boustrophedon cellular decomposition (Choset & Pignon 1998; Choset 2000): straight
    lanes one view wide, no overlap, snaking between lanes.
  - DARP (Kapoutsis, Chatzichristofis & Kosmatopoulos 2017, https://github.com/athakapo/DARP):
    split the work into contiguous, balanced regions, one per robot, re-split as it changes.
    Here: drones keep a contiguous lane group (like bous) and steal the nearest open lane
    segment when their own group runs dry, which re-balances as work disappears.
  - Coordinated multi-robot exploration (Burgard, Moors, Stachniss & Schneider 2005,
    https://www.ipb.uni-bonn.de/wp-content/papercite-data/pdf/burgard05tro.pdf): trade a
    target's utility against travel cost, and discount targets other robots already hold.
    Used by ASSIGN "rate" (cells per tick, trip included) and by the lane-row claims.

What is specific to us is the utility: a cell is worth visiting only if its reading
can still move one of the two bounds of the proof. Let U be the optimistic width and
S the cells joined to the start at level U on the optimistic map. U can only drop if a
mine turns up within U - 1 of S, and the certified width can only rise to U through the
band of a level-U path, which also lies within U - 1 of S. So every unread cell farther
than U - 1 from S is irrelevant and never needs flying, and once no relevant cell is left
the proof is complete. Lanes are cut down to the runs of relevant rows (split where more
than GAP rows in a row are irrelevant), and a drone drops a lane as soon as nothing
ahead of it in the lane is relevant any more.

Passes (only with passesNeeded > 1):
  PASSES "all"   relevant cells need passesNeeded clean readings, like Inflate EXPLORE "all".
  PASSES "band"  one clean reading makes a relevant cell done (tier 1); the extra passes are
                 flown only on the band of the current best level-U path (tier 2: the
                 shortest one on the 1-pass pessimistic map, else on the optimistic map,
                 held while it stays valid).
  OVERLAP        "band" only. True: a drone with no tier-1 segment left to take re-flies tier-2
                 cells while the others finish tier 1. False: tier 2 waits until tier 1 is empty.

FOCUS
  "none"    every relevant cell is worth the same (a pure pruned lawnmower).
  "path"    cells of the band of the current best level-U path that still lack passesNeeded
            readings come first (Inflate's target, flown as lane segments); the rest of the
            relevant region is flown by drones that find no band segment left to take.
  "auto"    "path" when cells need more than one pass, else "none" (each won in its own case).

ASSIGN (how an idle drone picks its next segment):
  "groups"  nearest segment, with GROUP_PENALTY ticks added for segments outside its own lane
            group (the drones split the lanes left to right, as in bous).
  "rate"    most relevant cells per tick (trip + scan time + 1), like Inflate's travel score.
"""
import math

import numpy as np
from scipy import ndimage

import clearance
from algs import BasePlanner

CROSS = ndimage.generate_binary_structure(2, 1)
SQUARE = np.ones((3, 3), dtype=bool)


class PruneSweep(BasePlanner):
    GAP = 3             # irrelevant rows in a row that split a lane into two segments
    GROUP_PENALTY = 20  # "groups": extra ticks charged for a segment outside the drone's own lane group
    STALL = 12          # ticks without moving before a drone drops its job

    ASSIGN = "groups"
    PASSES = "band"
    OVERLAP = True
    FOCUS = "none"
    COVER = "near"
    COST_SWITCH = 4     # COVER "auto": passesNeeded x scanSlow at or above which only the band is flown
    SETTINGS = {
        "FOCUS": ("none", "path", "auto"),
        "COVER": ("near", "band", "auto"),
        "ASSIGN": ("groups", "rate"),
        "PASSES": ("band", "all"),
        "OVERLAP": (True, False),
        "GROUP_PENALTY": (0, 5, 10, 20, 40),
        "GAP": (1, 3, 6, 12),
    }
    # For the visualizer: setting -> (title, what it does, {option: (shown as, what that option does)})
    SETTING_HELP = {
        "FOCUS": ("focus", "Whether the best path's band gets flown first.", {
            "none": ("none", "Every cell that could matter counts the same: a pruned lawnmower."),
            "path": ("path", "Band cells of the best path come first; the rest get one pass afterwards."),
            "auto": ("auto", "Path when cells need several passes, none when one look is enough."),
        }),
        "COVER": ("cover", "Which cells get flown at all.", {
            "near": ("near", "Every cell that could change the answer gets at least one look."),
            "band": ("band", "Only the band of the best path still possible, re-picked when a mine turns up (Inflate's target)."),
            "auto": ("auto", "Band when a cell costs 4+ ticks to clear (passes x scan time), near when cells are cheap."),
        }),
        "ASSIGN": ("assign", "How an idle drone picks its next lane segment.", {
            "groups": ("groups", "Nearest segment, with a penalty for leaving its own group of lanes."),
            "rate": ("rate", "The segment with the most cells per tick of flying, trip included."),
        }),
        "PASSES": ("passes", "Where cells get the extra passes they need.", {
            "band": ("band", "Only in the best path's band. Everywhere else one clean look is enough."),
            "all": ("all", "Every cell that could matter gets every pass."),
        }),
        "OVERLAP": ("overlap", "Whether extra passes can start before the first sweep ends.", {
            True: ("on", "Drones with nothing new to cover start re-flying straight away."),
            False: ("off", "Extra passes wait until every cell has had its first look."),
        }),
        "GROUP_PENALTY": ("group penalty", "Extra ticks charged for taking a segment outside a drone's own lanes.", {
            0: ("0", "Drones take the nearest segment anywhere."),
            5: ("5", "A slight preference for a drone's own lanes."),
            10: ("10", "A clear preference for a drone's own lanes."),
            20: ("20", "Drones mostly stay in their own lanes."),
            40: ("40", "Drones leave their own lanes only when those are done."),
        }),
        "GAP": ("gap", "Rows that can't matter, in a row, before a lane is split into two segments.", {
            1: ("1", "Split at any irrelevant row."),
            3: ("3", "Split at 3 irrelevant rows in a row."),
            6: ("6", "Split at 6 irrelevant rows in a row."),
            12: ("12", "Split only at long irrelevant stretches."),
        }),
    }

    def __init__(self, grid, drones, mines):
        super().__init__(grid, drones, mines)
        self.jobs = {}       # drone index -> {"lane", "entry", "end", "scan"}
        self.stall = {}      # drone index -> (position, ticks there with a job)
        self.candidate = None  # tier-2 path held between ticks
        self.work = None       # bool [y, x]: cells still worth reading (for the visualizer, too)

    def parked(self, drone):
        return drone.index not in self.jobs

    def drone_died(self, drone):
        """A dead drone's segment goes back to the pool (its rows are no longer claimed)."""
        self.jobs.pop(drone.index, None)
        self.stall.pop(drone.index, None)
        super().drone_died(drone)

    # ---------------- Lanes

    def build_lanes(self):
        width = self.grid.width
        r = self.sight  # lanes one footprint (2 * sight + 1 columns) apart, so the views tile the width
        self.centres = sorted({min(cx, width - 1 - r) for cx in range(r, width + r, self.lane_pitch())})
        self.laneCols = {c: [] for c in self.centres}
        for col in range(width):
            self.laneCols[min(self.centres, key=lambda c: (abs(c - col), c))].append(col)
        n = len(self.drones)
        self.groupOf = {}
        for k, drone in enumerate(sorted(self.drones, key=lambda d: d.position[0])):
            for c in self.centres[k * len(self.centres) // n:(k + 1) * len(self.centres) // n]:
                self.groupOf[c] = drone.index

    def assign(self):
        self.build_lanes()
        self.plan()

    # ---------------- What is still worth reading

    def compute_work(self):
        """Masks of cells still worth reading, highest priority first."""
        eight = self.eightWay
        optimistic = self.optimistic_dist()
        U = self.capped(clearance.max_width(optimistic, self.start, eight))
        mines = self.mine_mask()
        looks = self.looks_mask()
        labels, _ = ndimage.label(optimistic >= U, structure=SQUARE if eight else None)
        S = labels == labels[self.start[1], self.start[0]]
        near = ndimage.binary_dilation(S, structure=SQUARE if eight else CROSS, iterations=U - 1) if U > 1 else S
        P = self.passesNeeded
        first = 1 if (self.PASSES == "band" and P > 1) else P
        tier1 = near & ~mines & (looks < first)
        tier2 = np.zeros_like(tier1)
        if first < P and (self.OVERLAP or not tier1.any()):
            path = self.candidate_path(U, optimistic)
            if path:
                for x, y in clearance.band(path, U, self.grid.width, self.grid.height, eight):
                    if not mines[y, x] and first <= looks[y, x] < P:
                        tier2[y, x] = True
        self.pathWidth = U
        bandOnly = self.COVER == "band" or (self.COVER == "auto" and self.passesNeeded * max(1, self.scanSlow) >= self.COST_SWITCH)
        if bandOnly:  # hybrid: skip the wide first look and fly only the best path's band, as Inflate does
            focus = np.zeros_like(tier1)
            path = self.candidate_path(U, optimistic)
            if path:
                for x, y in clearance.band(path, U, self.grid.width, self.grid.height, eight):
                    if not mines[y, x] and looks[y, x] < P:
                        focus[y, x] = True
            return [focus]
        tiers = [tier1, tier2]
        if self.FOCUS == "path" or (self.FOCUS == "auto" and self.passesNeeded > 1):
            focus = np.zeros_like(tier1)
            path = self.candidate_path(U, optimistic)
            if path:
                for x, y in clearance.band(path, U, self.grid.width, self.grid.height, eight):
                    if not mines[y, x] and looks[y, x] < P:
                        focus[y, x] = True
            tiers.insert(0, focus)
        return tiers

    def candidate_path(self, U, optimistic):
        eight = self.eightWay
        pess = self.pessimistic_dist(1)
        for dist in (pess, optimistic):
            if self.candidate and self.candidate[0] == U and self.candidate[1] == (dist is pess) \
                    and all(dist[y, x] >= U for x, y in self.candidate[2]):
                return self.candidate[2]
            path = clearance.shortest_path(dist, U, self.start, eight)
            if path:
                self.candidate = (U, dist is pess, path)
                self.path = path
                return path
        return None

    def segments(self, mask, claimed):
        """[(lane, lo, hi, cells, spot)] runs of rows with work in each lane, minus rows other drones hold.

        spot is None for a lane run, or (entry, end) of a short flight for a row whose lane centre is an obstacle.
        """
        out = []
        noFly = self.grid.noFly
        for c in self.centres:
            cols = self.laneCols[c]
            counts = mask[:, cols].sum(axis=1)
            rows = [y for y in np.flatnonzero(counts) if (c, y) not in claimed]
            blocked = {y for x, y in noFly if x == c} if noFly else ()  # rows where the lane's centre is a known obstacle
            run = []
            for y in rows:
                if y in blocked:  # obstacles: this row's cells are read from a short flight next to the nearest one
                    spot = self.spot(mask, cols, c, int(y))
                    if spot:
                        out.append((c, int(y), int(y), int(counts[y]), spot))
                    continue
                if run and (y - run[-1] > self.GAP + 1 or any(r in blocked for r in range(run[-1] + 1, y))):  # lanes break at obstacles
                    out.append((c, run[0], run[-1], int(sum(counts[r] for r in run)), None))
                    run = []
                run.append(int(y))
            if run:
                out.append((c, run[0], run[-1], int(sum(counts[r] for r in run)), None))
        return out

    def spot(self, mask, cols, c, y):
        """(entry, end) of a one-step flight that reads row y's work cells nearest lane centre c, or None."""
        for x in sorted((x for x in cols if mask[y, x] and self.flyable((x, y))), key=lambda x: (abs(x - c), x)):
            for n in ((x, y - 1), (x, y + 1), (x - 1, y), (x + 1, y)):
                if self.flyable(n):
                    return (x, y), n
        return None

    # ---------------- Planning

    def plan(self, tick=0):
        if self.done or self.check_proven():
            return
        tiers = self.compute_work()
        work = np.logical_or.reduce(tiers)
        self.work = work
        height = self.grid.height
        # Finish or drop jobs with nothing left ahead of the drone
        for drone in self.drones:
            job = self.jobs.get(drone.index)
            if not job:
                continue
            pos = drone.position
            last, ticks = self.stall.get(drone.index, (None, 0))
            ticks = ticks + 1 if last == pos else 0
            self.stall[drone.index] = (pos, ticks)
            if job["scan"] is False and self.reached(drone, job["entry"]):
                job["scan"] = True
            ys = sorted((job["entry"][1], job["end"][1]))
            if job["scan"]:
                y = pos[1]
                ys = (y - 1, job["end"][1] + 1) if job["end"][1] >= y else (job["end"][1] - 1, y + 1)
            lo, hi = max(0, ys[0] - 1 if not job["scan"] else ys[0]), min(height - 1, ys[1] + (1 if not job["scan"] else 0))
            left = work[lo:hi + 1, self.laneCols[job["lane"]]].any()
            if not left or (job["scan"] and self.reached(drone, job["end"])) or ticks >= self.STALL or self.stalled(drone):
                del self.jobs[drone.index]
                self.stall.pop(drone.index, None)
        # Hand out segments to idle drones (not to one pausing or stalled)
        idle = [d for d in self.drones if d.index not in self.jobs and not d.paused and not self.stalled(d)]
        for drone in sorted(idle, key=lambda d: d.index):
            claimed = self.claimed_rows()
            segs = next((found for tier in tiers if (found := self.segments(tier, claimed))), None)
            if not segs:
                continue
            self.take(drone, self.pick(drone, segs))
        self.move()

    def claimed_rows(self):
        claimed = set()
        byIndex = {d.index: d for d in self.drones}
        for i, job in self.jobs.items():
            drone = byIndex[i]
            a = drone.position[1] if job["scan"] else job["entry"][1]
            b = job["end"][1]
            for y in range(min(a, b) - self.sight, max(a, b) + self.sight + 1):
                claimed.add((job["lane"], y))
        return claimed

    def flight(self, lo, hi):
        """Rows to fly so a (2 * sight + 1)-row view covers rows lo..hi, as (a, b) with a != b."""
        height, r = self.grid.height, self.sight
        if hi - lo >= 2 * r:
            a, b = lo + r, hi - r
        else:
            a = b = min(max((lo + hi) // 2, 0), height - 1)
        if a == b:
            b = a + 1 if a + 1 <= height - 1 else a - 1
        return a, b

    def pick(self, drone, segs):
        here = drone.position
        slow = max(1, self.scanSlow)
        best, bestKey = None, None
        for c, lo, hi, cells, spot in segs:
            a, b = self.flight(lo, hi)
            for entry, end in ((spot, spot[::-1]) if spot else (((c, a), (c, b)), ((c, b), (c, a)))):
                trip = self.steps(here, entry)
                scan = abs(end[1] - entry[1]) * slow
                if self.ASSIGN == "rate":
                    key = -cells / (trip + scan + 1)
                else:
                    key = trip + (self.GROUP_PENALTY if self.groupOf.get(c) != drone.index else 0)
                key = (key, -cells, abs(c - here[0]))
                if bestKey is None or key < bestKey:
                    best, bestKey = (c, entry, end), key
        return best

    def take(self, drone, seg):
        lane, entry, end = seg
        drone.new_pass()
        drone.orderCount += 1
        if drone.position == entry:
            # It has not read from here on this pass (and can't without moving): start one row further back, or fly
            # the short leg the other way round, so every row of the segment is read
            back = (entry[0], entry[1] + (1 if end[1] < entry[1] else -1))
            if self.flyable(back):
                entry = back
            else:
                entry, end = end, entry
        self.jobs[drone.index] = {"lane": lane, "entry": entry, "end": end, "scan": False}
        self.stall[drone.index] = (drone.position, 0)

    def orders(self, drone):
        job = self.jobs.get(drone.index)
        if not job:
            return []
        return [(job["end"], True)] if job["scan"] else [(job["entry"], "enter"), (job["end"], True)]

    def order_done(self, drone):
        self.jobs.pop(drone.index, None)
        self.stall.pop(drone.index, None)

    def move(self):
        for drone in self.drones:
            job = self.jobs.get(drone.index)
            if not job:
                drone.route = []
                if self.scanSlow > 1:
                    drone.set_scanning(False)
                continue
            target = job["end"] if job["scan"] else job["entry"]
            if self.scanSlow > 1:
                e = job["entry"]
                entering = not job["scan"] and max(abs(drone.position[0] - e[0]), abs(drone.position[1] - e[1])) == 1
                drone.set_scanning(job["scan"] or entering)
            self.step_towards(drone, target)
