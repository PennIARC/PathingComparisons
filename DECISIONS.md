# Decisions

Design decisions made with the user, newest section last. Each entry says what was decided and, where given, why.

## Project setup and workflow (2026-11-21)

- git init the folder, then read the Claude artifact (Inflate sim) as the reference.
- Copy the GUI and helper files from ../PathPlanning, everything except its pathing algorithm, and rename obstacles to mines.
- Copy PathPlanning's .gitignore (user approved).
- Docs come later; empty the README for now.
- Commit regularly, with one commit before any pathing code was written.
- For questions about the iterative A* optimum, use the GridTesting repo (github.com/PennIARC/GridTesting, local clone in PycharmProjects) as the reference implementation.
- The artifact may be cloned locally into a gitignored folder (saved under `reference/`).
- groundTruth.py (LKH coverage benchmark from PathPlanning) deleted: it measures coverage, not widest-path finding. benchmark.py plus the iterative-A* optimum replace it.

## Sim model (2026-11-21)

- A simpler version of the artifact sim: perfect sensing, 100% confidence in the 3x3 area around each drone, no false positives, no missed mines. (Noisy sensing was added later as settings; see "Noisy sensing" below.)
- Drones move cardinally only (no diagonals).
- Exactly 4 drones.
- Drones fly over mines freely, since they are airborne; only other drones block a drone. This differs from the old PathPlanning sim, where mines blocked drones.
- Every move costs 1 tick, plus a turn penalty setting: +/- buttons with a readout, values 0, 1 or 2, default 0. It counts extra ticks per 90 degree turn, a U-turn counting as two. The user chose this over keeping free turns or adopting the full artifact physics.

## Optimal path definition (2026-11-21)

- The optimal path is the widest path connecting the endpoints; equal widths are ranked by length, shortest wins.
- Precompute it per map with iterative A*, raising the width (growing mines outward as boundaries) until no path connects the endpoints.
- Endpoints: start at the bottom-centre cell (where drones launch), reaching any cell in the top row counts. Asked again when comparing with GridTesting (which goes fixed cell to fixed cell); the user kept cell to far edge.
- The field's left/right edges count as mine walls when measuring width. Asked again against GridTesting (no walls); kept, because a person can't walk off the field.
- Ranking stays width first, then length, not GridTesting's score W / ((1+B) * L).
- Mines grow as diamonds (Manhattan distance), like GridTesting, replacing the earlier squares (Chebyshev, as in the artifact). Consistent with cardinal moves.
- Width is shown as clearance k (every path cell at least k steps from a mine, k=1 just avoids mines), not GridTesting's width k-1.
- An alg stops once its width is proven, not once width and length are both proven. Ticks are the score; width and length against the optimum are a quality column, so a fast alg can trade a little length for time.
- When an alg proves its width it reports the shortest path at that width using only cells it has seen (proposed, not confirmed: the user asked what this meant and the next question moved on).

## Field, mines and drone launch (2026-11-21)

- Field is the IARC size, 40 x 150 (2 ft cells), like GridTesting. Default mines about 2.25% uniform (135 on the full field), with the 3 rows at each end kept clear. Density stays a slider. This replaced 30 x 60 with 8% clustered mines.
- Mine clustering and spawn rounds removed: uniform random spawning only.
- Drone launch: first answered "3 apart, like the artifact" (views tile with no overlap); the user then reversed it to 4 adjacent cells on the first row.

## Algorithms (2026-11-21)

- Port the core of the artifact's Inflate into one algs file.
- Baseline boustrophedon (lawnmower, "bous") added as an alg to compare against.
- Planned: an "intelligent boustrophedon" designed from scratch to compare with Inflate (not yet built).
- Scoring: "step count" means ticks until the alg declares its path (4 drones move in parallel, 1 cell per tick), not total drone moves.
- Clearance cap (artifact maxClear 5): made a GUI +/- setting, default 5, range 1 to 20 (20 is effectively no cap on a 40-wide field), with a matching benchmark flag. The user asked how the cap saved Inflate scanning before choosing.
- Inflate's fallback team (one drone certifying while the others explore) dropped: with perfect sensing there is nothing to certify, so all 4 drones share the band.

## Inflate heuristics (2026-11-21)

Goal from the user: use travel time between legs to improve Inflate.

- Leg score: cells seen / (transit + leg length + 1), a plain rate with no tuning knob ("travel"). The artifact score stays as an option.
- Turns are not counted in the leg score, keeping it independent of the turn setting.
- Cells seen on the trip count toward the leg's value, and the drone takes whichever of the two L-shaped trips sees more unclaimed band cells.
- Leg sharing: the user worked through cases where reassigning all drones beats, ties or loses to one idle drone picking. Decision: no reshuffling on every new mine, because one detection can be reversed by the next and that adds noise to the paths. Prioritise searching regions in swaths, and pick by benchmark.
- Swath modes: build all three (fixed row slabs, zones along the path, block pipeline) as settings and benchmark. Final sharing options: greedy, global, finish, slabs, zones, blocks, halves.
- Path hold (keep the path unless a mine falls in its band or k changes): built as a setting to benchmark against replanning on every mine.
- Left/right affinity, from the user's observation that the next search zone flips between sides and drones re-fly seen ground: drones 0-1 favour the left, 2-3 the right.
  - Left/right measured against the sides of the path.
  - Soft weight on other-side cells, picked by benchmark (w = 0, 0.25, 0.5 first).
  - How two drones on one side split it: benchmark all three options (near/far halves, side weight on the existing sharing modes, free within side). Built as the side weight plus a "halves" sharing mode.
  - Later the user asked for map-fixed halves too (SIDE_MODE "map"), tested at w = 0, 0.05, 0.1, 0.2, 0.5 with greedy and the best other settings.

## Benchmark findings that drove decisions (2026-11-21)

- Turn penalty 2 slows Inflate about 40%.
- First 24-config grid: path hold was identical to off in all 48 pairings (A* already returns the same path), so the grid was rerun with it fixed off; it defaults to off. Travel score beat the artifact score in almost every sharing mode; travel + slabs ran about 25% faster than the artifact setup. The lawnmower stayed well ahead, but its path came out 2-3% longer than the best.
- Hangs with travel + greedy (idle drones parked in a busy drone's way) led to parked-drone and head-on rerouting fixes; the 540-run side-weight grid then had 0 hangs.
- Path-side weighting gained nothing reliable; sharing mode mattered more than side weight.
- Map halves at w = 0 was the only clear win for greedy (about 6-7% faster, tighter worst case); any w above 0 behaved like no weight.
- Full grid (361 configs x 2 densities x 10 seeds): lawnmower wins by about 31%. Best Inflate is travel + slabs + map halves (w 0.2 to 0.5 about equal). Travel scoring takes every top Inflate spot. Hold path changed nothing on any map.

## Benchmarking conventions (2026-11-21)

- Score is ticks; benchmarks run at turn penalty 0 by default.
- Heuristic comparisons run as a full grid of every setting combination (not one setting at a time), on 4 worker processes at background priority.
- All future benchmarks use 10 seeds instead of 20 and a 75-row map instead of 150. The user then clarified that the GUI stays at 150 rows; only benchmarks use 75 (BENCH_HEIGHT).
- Full-grid results are saved to `results/benchmarks.json` and shown in the panel.

## GUI and side panel (2026-11-21)

- Playback speed doubled.
- Controls reorganised into a collapsible side panel on the right, with foldable sections (Playback, Map, Algorithm with the Inflate heuristics).
- A fourth grid, second from the left, draws Inflate's most recent trips between legs and its current leg allocations.
- Every setting is viewable and changeable in the panel, each option and setting with a short description (1-2 sentences, written with /humanize).
- Choice arrow buttons wrap around (later removed); -/+ steppers keep hard limits.
- Panel made wider so the font can be larger.
- Panel shows benchmark results for every settings combination, ordered by performance; clicking a row loads that config. Each setting shows all its options as short tabs (first 2-3 letters) so they are visible at a glance.
- With tabs in place, the `< >` arrow buttons were removed ("remove the arrow keys now that there are buttons"); the clearance cap keeps -/+.
- All sections start folded except Status and Algorithm.

## Fonts (2026-11-21)

- fontDict.py loads fonts lazily (a dict that builds a font on first lookup) so the GUI stays under macOS's default 256 open-file limit, with no change needed in main.py, so it drops into past projects.
- The user then asked for a minimal version with no comments and no abstruse methods; the custom get(), `in` check and key validation were dropped.

<!-- BACKFILL: earlier decisions go above this line -->

## Panel and maps (2026-11-21)

- Half a line (about 10px) of extra space above each setting in the side panel; notes stay tight under their control.
- Section titles are more distinct: top-level bold 19 with a 3px underline, nested bold 16 with 2px.
- Switching algorithm (and startup) loads that algorithm's fastest clean benchmarked settings.
- Two new map kinds besides uniform:
  - ramp: each cell is a mine by chance; the rate interpolates linearly from the bottom row (default 2%) to the top row (default 3%). Two sliders.
  - lines: 3-5 full-width horizontal lines at random rows, each with a 1-3 wide gap in the middle third, plus vertical lines 5-10 long scattered over the map. Four sliders: median gap width (spread 2, so median +-1), number of horizontal lines (median +-1, default 4), number of vertical lines (exact, default 12), median vertical length (spread 5, min length capped at 3).
  - "Spread" means the full range of values, matching the defaults the user gave.
- Planned: benchmark the ramp and lines maps on the top x configs from the full grid, with slider variations. x and the slider values are still to be given by the user.

## Noisy sensing, to explain why Inflate wins in the artifact but loses here (2026-11-21)

Goal: remove every confounder between this sim and the Claude artifact, so we can confirm why the lawnmower beats Inflate here.

- Structure: settings on the existing sim, not a separate fork. Defaults reproduce today's sim exactly (checked against the committed benchmark numbers); an "artifact-like" preset turns everything on.
- Detection: flat 90% hit rate over the whole 3x3 footprint, like the artifact (no Gaussian falloff).
- Hit rate and confidence are merged: a detection is certain (no false positives); a miss genuinely reports "clear", so a mine found on a later pass can change the best path and trigger a replan. False positives are left out because they only cause detours.
- A look is one reading per cell per pass (one straight scan leg), not per tick, matching the artifact.
- Certification is per cell: every cell in the final path's band (cells within k-1 of the path) needs N clean passes before the path can be submitted. N is a setting, default 2 (1% chance of missing a given mine). No prior or Bayes update: the user asked why a prior was needed, and a pass count is equivalent for a per-cell rule.
- Confounders made switchable, defaulting to the artifact's value:
  - scanning 2x slower than travel; a drone either scans (2 ticks per cell, reads) or travels (1 tick per cell, blind);
  - 8-way moves with Chebyshev clearance; diagonals cost sqrt(2) both in flight time (fractional time carried per drone) and in the path-length tiebreak.
- Not changed: turn cost stays the existing 0/1/2 setting (the artifact's 2 ticks per 45 degrees was not adopted); 4 drones and our densities stay.
- Algorithms:
  - bous re-sweeps the whole field and stops as soon as the band is certified;
  - a new sweep-then-band algorithm: one full sweep, then flies only the current best path's band until certified;
  - Inflate gets a setting with both options: "explore at 1" (one pass counts as provisionally clear while bisecting; only the final band is re-flown to N) and "N everywhere".
- Noise is keyed by (map seed, cell, look number) so every algorithm gets the same luck.
- Benchmarks keep ticks as the score and add columns for runs whose claimed clearance exceeds the true one and runs whose path crosses a mine.
- Implementation calls made without asking (change any of these if wrong):
  - a new pass starts on a heading change, on a new Inflate leg, or when a drone switches from travel to scanning; a drone also has to have moved since it last read a cell, so hovering or turning on the spot gives no free looks;
  - the step into an Inflate leg's start is a scanning step (otherwise a one-cell leg is reached blind and never read, which hung sweepband);
  - with 8-way moves the turn penalty charges a 45 degree turn the same as a 90 degree one;
  - sweepband uses Inflate's settings for its second phase (class defaults until it is benchmarked);
  - heuristic_grid only tries both EXPLORE options when passesNeeded > 1, since they behave the same with one pass.
- Finding (ablation, 10 seeds, 40x75): the confounder that decides bous vs Inflate is the number of passes each cell needs. With the artifact model minus passes (1 pass) bous wins 442 vs 549 ticks at 2.25%; minus any other single setting Inflate still wins. Hit rate on its own barely matters; what costs bous is having to sweep the whole field twice while Inflate re-flies only the band.

## Global CLAUDE.md (2026-11-21)

- Added a "Progress Logging for Long Scripts" rule: scripts expected to run over about 30s log units done / total and elapsed time (Claude computes the ETA), every 1-5% or 10-30s, flushed, with a bound when no total is known; tools Claude didn't write use their own progress flags or are left alone with a note that no ETA is possible. The user asked for no "not a line to measure" phrase, no rhetorical question, and no trailing periods on bullets.

## Benchmark rounds and new methods (2026-11-21, evening)

- The user asked for 2-3 hours of local rounds to decide what to run on OSPool, covering anything promising (not only the new maps), on the efficiency cores. Later: no plain grid searches over many parameters; use smarter searches; the goal is understanding why methods win or lose, not the last 0.1%.
- Chosen search: Morris screening (one-factor-at-a-time trajectories from random starting points) over world and algorithm factors together, with per-run diagnostics (how drone-ticks split into scan / travel / turn / slow-step / wait / idle, wasted readings, replans, cells looked at). Runs that a step can't change are shared.
- Added for the screening (defaults unchanged, 48-run regression identical): sensor footprint radius (sight), spawn layout (adjacent / spread), drone count, Inflate LEVEL policy (bisect / top / bottom), tuning constants settable through algSettings.
- New planners from two research agents:
  - prunesweep (coverage family: boustrophedon decomposition, DARP balancing, Burgard coordinated exploration): lanes that skip any cell farther than U-1 from the start's reachable region at the optimistic width U, since such cells can't change the answer. prunesweep-focus flies the best path's band first.
  - cuthunt (corridor family: planar-dual min cut, LazySP fail-fast): Inflate plus a hunt for the cheapest wall-to-wall chain that would cap the width.
- Findings (30 seeds, 40x75):
  - Perfect sensing: Inflate re-reads already-seen cells 62% of the time (bous 7%); it looks at fewer cells than bous (1855 vs 2713) but its legs overlap, so it takes 50% longer. prunesweep keeps bous's lanes and skips irrelevant cells: 244 / 212 vs bous 251 / 218.
  - Artifact sensing: Inflate spends 43% of drone-ticks travelling blind; prunesweep-focus 13%. prunesweep-focus wins on uniform maps (653 / 642 vs Inflate 689 / 664), plain prunesweep on walls-with-gaps maps (664 vs 724).
  - Walls with narrow gaps double Inflate's time under perfect sensing (537 vs bous 250); wider gaps shrink that.
  - The top 5 Inflate configs of the full grid are within noise of each other: side weight barely matters.

## OSPool results and the visualizer catch-up (2026-11-22, night)

- OSPool runs: btb-morris-v1 (18,900 runs) and v2 (23,100) screened 20-29 world and algorithm factors; btb-suite-v1 (30,576) mapped the winner over the decisive world factors and ranked Inflate and prunesweep settings. Analyses in results/ospool/analysis/.
- Findings:
  - No method wins everywhere. Cheap cells (1 pass or fast scanning): prunesweep wins. Expensive cells (3 passes and slow scanning): Inflate wins. More drones favour prunesweep; walls-with-gaps maps favour cuthunt.
  - Mean ticks relative to each world's best: prunesweep 1.15, inflate 1.21, cuthunt 1.26, sweepband 1.35, bous 1.77; every method is 2.5x off the best somewhere.
  - Miss rate on its own barely matters; having to look again (passes) does.
  - Inflate: LEVEL "top" beats the artifact's bisection in all of the top 12 configs; best slabs / top / artifact score. Prunesweep: PASSES "band" matters, the rest within ~1%.
- Bugs found by the OSPool runs and fixed: a finish re-match livelock, two multi-pass leg livelocks (Inflate and cuthunt), and 3x3 footprints hard-coded in prunesweep and cuthunt.
- Visualizer brought up to date: switching algorithm loads algs.BEST_SETTINGS (from the OSPool results; class defaults unchanged so old numbers reproduce); every algorithm with settings gets its own settings section (prunesweep and cuthunt now have help text); the sensing section is now "Drones and sensing" with sight, drone count and spawn layout.
- The user asked for buttons and tabs no wider than their text and a wider panel (380 -> 460 px).
- Open caveats before the next overnight run: part A ran Inflate with bisection (weaker); everything was on the 40x75 field, not 40x150; hit rate was tied to passes; 20 seeds per world.

## Next priorities (2026-11-22)

- Always 4 drones from now on (IARC specifies 4): no compute on other drone counts. The GUI drone-count tabs are removed.
- Most important next: (1) hybrid methods that get prunesweep's cheap-cell win and Inflate's expensive-cell win (and cuthunt's chain hunt on wall-like maps); (2) how often each method loses badly (the 2.5x worst cases): bad luck or systematic.
- After that, toward the real competition: obstacle detection and avoidance (reference: ../PathPlanning, which has obstacles but no mine logic); real-world disturbances (drift, slow or inexact turns, drones pausing or dying, regions with harder-to-detect mines or false positives); communication limits (few channels at low Hz, a drone going silent); other constraints.

## Robustness group: `disturb` (2026-11-22)

- Keys (Sim.DISTURB): deathTime / deathDrone / deathRate / maxDeaths, pauseRate / pauseLen, releaseAfter, minSep, launchStagger, wind. Empty dict: 48-run regression identical.
- A dead drone leaves `sim.drones` (the list the planner shares), so every planner loop skips it; `sim.fleet` keeps all four for diagnostics and drawing. Planners get `drone_died(drone)` to hand its work back. Pausing or not-yet-launched drones stay in the list (they occupy their cell) with `drone.paused`, and get no new work.
- Release rule: `drone.stuck` counts ticks pausing, waiting behind another drone, or stepping between the last few cells; at releaseAfter (default 15 when death or pauses are on) Inflate / sweepband / cuthunt drop the drone's claims and leg, prunesweep its job, bous hands the rest of its sweep to the nearest drone that isn't pausing (a dead drone's lanes too, for repeat passes).
- minSep: a drone never ends a tick closer than minSep (Chebyshev) to another and closer than it was, so drones that start adjacent can still part. With minSep > 1 a blocked drone routes round the spacing zones by BFS at once (a single sidestep made it oscillate). benchmark.run_one flags a pair that closes to under minSep.
- Wind: a step against the wind direction costs slowFactor times the ticks (Sim.step_cost).

## Real-world dose-response results (btb-suite3-v1, 2026-11-22)

8,282 runs: each real-world setting alone, 2 sensor baselines (1 pass; 2 passes at 90%), 4 methods, 20 seeds, 40 x 150,
4 drones. Score = the 2027 Mission 10 score of the answer at 1200 ticks (7 min). Full table: results/ospool/analysis/suite3-v1.txt.
- Prunesweep is the most robust: best or near-best score in most rows of both baselines. Bous ties it with a cheap
  sensor but collapses with 2 passes, pauses, false positives and hard regions (it re-sweeps the whole field).
- Inflate is fragile under limited comms and turn cost, the two things the 2027 rules make likely (onboard computing
  only, multirotor turning): with reports every 10 ticks it proves nothing in 7 min (score 14 vs prunesweep 162); turn
  penalty 5 cuts it to 15% proven. It is the best under detection noise (hard regions, weak footprint edge).
- Detection realism dominates everything: weak edge + false positives + hard regions leaves nobody proven in 7 min
  (scores 0-28). Detection quality matters more than the planner.
- Drift breaks safety for every method (20-160 missed mines per 20 runs at 0.5-2 cells); a margin trades it for width
  (2-cell margin: no path at all in ~85% of runs). Localisation without RTK is a top real-world risk.
- Wider footprint (sight 2) helps everyone a lot; altitude with a lower hit rate and only 1 pass misses mines.
- Small effects: drone spacing, launch stagger, restart penalty alone, 1-2 trees. Pauses and drone death hurt bous most;
  prunesweep handles them best. Wind against the drones costs ~50% for everyone.
- 8 real hangs in 8,282 runs (0.1%: bous with realistic edge detection, cuthunt with hard regions or wind).

## Hybrids, turn cost and bad losses on the full field (btb-suite2-v1, 2026-11-22)

19,118 runs on 40 x 150, 4 drones, best settings (Inflate with LEVEL top). Full output: results/ospool/analysis/suite2-v1.txt.
- No turn cost, ideal comms (54 worlds x 50 seeds): tuned Inflate wins 39 of 54 worlds (mean 1.13x the per-map best),
  prunesweep 15 (1.40x), cuthunt and bous none. The full-length field makes coverage costlier than the 75-row runs showed.
- Best hybrid found: a static switch on the known sensor, prunesweep when passes x scan time is 1 (the cheap sensor),
  tuned Inflate otherwise: 1.06x the per-map best on average, worst world 1.40x, close to the per-world oracle (1.04x / 1.22x).
- Turn penalty 3 flips it: prunesweep wins 25 worlds (1.21x), Inflate 14 (1.42x, worst 3.41x); IARC score at 1200 ticks
  prunesweep 71 vs Inflate 48.
- Bad-loss worlds with 100 seeds: prunesweep's worst world is 1.76x the best; Inflate's 4.07x, bous's 3.69x.
- Combined with suite3 (Inflate collapses under limited comms and turn cost, which the 2027 rules make likely),
  prunesweep is the robust default; switch to Inflate only if comms are fast and turns cheap and the sensor needs 2+ passes.

## Hang fixes for combined feature groups (2026-11-22)

Root causes of the "no answer after 20000 ticks" runs (item 1 of docs/next-plan.md), all fixed in the planners or sim:
- Leg ending on a parked drone (cuthunt with fp + hard regions; the combined comms/obstacles/detect runs): the old fix
  (legs stop short of other drones) was gated on passesNeeded > 1, but a belief, drift or late readings (comms) also
  leave a flown cell unsettled. Now gated on `BasePlanner.rereads` (passes > 1, belief, drift or comms link).
- Detour oscillation (sweepband with fp + hard): a drone blocked by parked drones took the first step of a BFS detour,
  then the greedy step led straight back. `keep_detour` keeps it on the detour while the cell that blocked it is still held
  and the greedy step would undo its last move.
- Head-on sidestep in step (cuthunt with wind): two drones meeting head-on sidestepped in the same tick to the same side and
  stepped back, forever; the index stagger broke ties only while both counted waiting from the same tick, and a slow step
  into the wind (charging ticks don't count as waiting) undid it. `leaving()`: a drone whose blocker has just been routed out
  of its cell this tick waits for it instead of sidestepping.
- Bous with a belief re-flew the whole field (~1500 ticks per sweep on 40 x 150) to settle a few slow cells (a hard-region
  cell read at the footprint edge gains ~0.4 log-odds per clean reading, needs ~16). It now mops up the last uncertain
  cells (under MOP_SHARE = 2% of the field) one at a time, as it already did with obstacles. Still ~12000 ticks on those
  worlds: the sensor model, not the planner, sets that. With obstacles too, lanes detour round them the same way on every
  re-sweep (step_round_obstacles keeps to the bigger gap, so a lane blocked at one cell is flown a column over to its end),
  so some cells were never or rarely read again: bous now first visits cells no sweep has read, and mops up once a drone's
  last sweep settled under 10% of the uncertain cells.
- Comms: the Pilot (drone side) ignored minSep; the planner's proxies never saw `stuck` / `paused`, so the release rule never
  fired (reports now carry them); a drone death indexed `sim.drones` by drone index and left the dead drone's proxy in the
  planner's list (Link.drone_died now removes it and hands its work back).
- minSep + obstacles: a parked drone whose spacing zone holds a waiting drone in a narrow gap now makes way (make_way).
Defaults (no feature groups) bit-identical: regress.py 48/48, plus all 6 algorithms x perfect/artifact x 3 seeds 36/36.
Stress test (6 algorithms x perfect/artifact x 5 seeds, height 75, BEST_SETTINGS) on all four groups at once, comms + death
at tick 200, obstacles + detect, comms + detect: 240/240 finished with 0 rule problems. Slowest: sweepband with all four
groups 18138 ticks (perfect sensing), bous with comms + detect 11271.

## Drift model v2 and mine candidates (2026-11-22)

- New `comms` keys (all off by default; the 48-row regression is identical):
  - `driftSteer` "belief": drones steer by their believed cell. `drone.truePos` moves at most one step per tick, and that step is refused off the field, into an obstacle, onto or through another drone's true cell, or when it breaks minSep there. The planner and Pilot see only `position` = truePos + error, clamped to the field. When the error jumps, the route is patched with steps back to its next waypoint. Benchmark rule checks use `sim.true_pos`.
  - `driftMode` "rtk": faulty RTK. The error is 0 except during spells: a spell starts with chance `rtkRate` 0.005 per tick, lasts a geometric number of ticks with mean `rtkLen` 40, and holds one non-zero offset round(N(0, drift)) per axis (a drone is off ~17% of the time). `rtkKnown` False: the drone believes its sd is 0 even in a spell.
  - `candidates`: every detection is kept as a candidate mine cell and grouped within `candRadius` (default max(1, ceil(2 drift))). An unconfirmed candidate is dropped only after clean readings worth `candClean` 2.0, each weighted 1/(1+4 s^2) by the reader's believed sd s, AND only if another candidate in its group has been confirmed by a repeat detection (another drone, or 20+ ticks later). Its speed is the same as no fix. This replaces the earlier spread/map-matching belief, which locked onto the first record of a mine.
- Test (40 x 150, 4 drones, BEST_SETTINGS, 6 seeds, prunesweep + inflate, cheap sensor and 2 passes at 0.9). Full table: scratchpad drift_grid.jsonl via drift_sum2.py.
  - Candidates are within noise of no fix in every cell. A drifted pass records the mine at the wrong cell AND records the true cell clean. With a single pass, or two passes that don't both detect, nothing ever confirms a candidate. So the fix never drops anything, and it never blocks the true cell either.
  - Faulty RTK (rtk, belief steer, drift 0.5-2): margin 1 gives 0-1 missed mines in 6 runs (one cell had 4, all in a single run) at score ~70-108, against no fix's 2-5 missed and score ~90-140. Margin 2 costs too much width (score ~20-40, some runs with no path).
  - OU drift (always on) with belief steer: no fix misses 7-54 mines per 6 runs. Margin 1 helps at 0.5 (0-4 missed). At 1-2, margin 1 still misses and margin 2 walls off the field (no path in 33-100% of runs). With an always-on error of 1+ cell and a 3x3 footprint, no recording-side fix works: localisation has to improve.
  - Belief steer vs true steer (rtk 1.0) is close; belief steer is slightly worse.
- Stress test: 420 runs (the 4 standard combos plus 3 belief-steer, rtk and candidates combos, all 6 planners), 0 hangs. The one problem was "declared no path, but one exists" under a margin: margins can wall off a path that exists, which is expected and the same as with margin 2 before.

## Every real-world factor at once, queued legs, 100 seeds (btb-suite4-v1, 2026-11-22)
68,000 runs on 40 x 150, 4 drones, BEST_SETTINGS (ospool/suite4.py; output in results/ospool/analysis/suite4-v1.txt).
67,753 came back (211 skipped by the job budget, 4 jobs still open at the pull).
- **Close contests, 100 seeds (part S/ST, suite2's 54 worlds):** confirms btb-suite2-v1 at twice the depth.
  - No turn cost: Inflate wins 38 of 54 worlds, mean 1.13x the per-world best (worst 2.44x); prunesweep 1.40x, 14 wins.
  - Turn penalty 3: prunesweep wins 25, mean 1.22x (worst 2.19x); Inflate 1.43x (worst 3.40x); bous 10 wins.
  - So the recommendation stands: prunesweep by default, Inflate only when turns are free.
- **Queued legs (part Q, 20 seeds):** FALLBACK (spare legs over a drone's own share) is the lever, not QUEUE.
  - Inflate, cheap sensor (score at 1200, comms none / p3 / p5 / p10 / p20):
    - Q1F0 (old default): 181 / 111 / 56 / 10 / 0.
    - Q1F12: 184 / 166 / 151 / 145 / 96.
    - Q8F12: 161 / 159 / 151 / 141 / 112.
    - FALLBACK costs nothing with perfect comms; a long queue does (QUEUE 8: 161).
  - Inflate, 2-pass sensor: Q1F12 is 142 / 133 / 125 / 111 / 55 against Q1F0's 158 / 27 / 0 / 0 / 0 (about 10% cost with perfect comms).
  - Cuthunt barely responds to either setting (it was already robust: 73 at p20 with Q1F0).
  - Candidate default: Inflate QUEUE 1, FALLBACK 12 whenever comms are limited (and with the cheap sensor, always).
- **Morris (part M) is NOT usable yet:** 3,501 of 16,800 runs had problems, 3,479 of them with drift on.
  - 595 "path crosses a walk-blocking obstacle": drift + no comms limits + trees and clutter.
  - ~990 no answer by the 20,000-tick cap: obstacles both, drone death, and drift.
  - 1,917 "declared no path, but one exists": drift mislocating mines or the margin walling off the field (an outcome, not a bug).
  - Being fixed (drift-fix branch); part M will be re-run.
  - Tentative pattern that the bugs shouldn't change: the weak footprint edge (detect hitEdge 0.6) is the biggest score factor for every method. Comms is Inflate's biggest, and queued Inflate is nearly insensitive to comms (mu* 2.7 vs 10.9).
## Suite4 drift problems: walk crossings and no-answer runs (2026-11-23)

btb-suite4-v1 part M had 3,501 problem runs: 595 paths crossing a walk-blocking obstacle, 1,007 with no answer at
20,000 ticks, and 1,917 that declared no path when one exists. Almost all of them had drift on.
- **Walk crossings** (all of them belief detection + drift + obstacles, no comms link). Root cause: in
  `Detector.sense` (belief mode) a drifted clean reading recorded on a known obstacle cell lowered that cell's
  log-odds and dropped it from the mines. The declared path could then cross a trunk or clutter. The same bug left
  canopy cells un-mined: their ground can never be read, so the planner waited on them for ever. That was most of the
  obstacles "both" no-answer hot spot. Fix: with an offset, readings recorded on `liveMap.noFly` are skipped. Without
  drift the recorded cell is the true one, which was already skipped.
  - Re-runs: 60 walk tasks, 0 crossings and 0 hangs (1 "declared no path" with margin 1). Before: 60/60 crossed.
  - The same fix cleared the non-bous death group (60/60 re-runs finish) and the obstacle/queued group (65/66).
- **Bous under drift** (drift only, `self.drift`):
  - Problem: pauses plus the release rule passed sweep lists back and forth. A stalled drone handed its sweep to the
    heir, then mop_up gave it new work at once (with a link its reported `stuck` stays stale until the next report),
    and it handed that on too. One drone ended up holding about 1,000 waypoints of repeated sweeps, and mop-up never
    started. Fix: a stalled drone gets no mop-up work, and its leftover sweep is dropped (not appended) when the heir
    already has work. Mop-up goes by readings, so nothing is lost.
  - Problem: with a link, drifted lanes leave unread cells all over the field. Each one-at-a-time visit cost a
    report-and-order round trip. Fix: drift + link orders chain `LINK_CHAIN` = 8 cells.
  - Result: 5 of 6 traced drift + link bous hangs now finish (7k-16k ticks).
- **Comms** (helper branch fix-comms, merged):
  - Readings carry a stamp, so a late report can't undo a newer cell state.
  - The Pilot treats a waypoint walled off by known obstacles, or boxed in by parked drones, as reached.
  - Found after the merge: when an order finished, the planner sometimes re-sent the same waypoints (bous mopping up
    the last cell), and the Link kept the old order id. The Pilot took it as done, and the drone hovered next to
    that cell for ever (stress comms+detect, bous seed 1). Fix: after `order_done` the next non-empty order gets a
    new id.
- **Expected-slow, not hung** (decision: the suite scores at 1,200 ticks, so these are recorded, not fixed):
  - Bous with belief detection (hard regions, edge hit 0.6, 2 passes, scanSlow 2), often with death, wind or limited
    comms. In a random 40 of the bous no-answer tasks, 16 still pass 20k. Of 8 of those re-run without drift, 6 still
    pass 20k. Uncertain cells fall steadily all the way to the cap (e.g. 5,500 at tick 3k, 626 at 18k): bous re-flies
    the whole field to settle slow belief cells. Under drift, cells next to real mines also swing back and forth as
    drifted detections land on them.
  - Prunesweep with OU drift 0.5: 13k-17.6k ticks (9.9k-12.8k without drift).
  - Inflate with 2-tick scans under always-on drift 1.0 and limited comms.
- **Default-world livelocks, left for a separate pass** (no drift, obstacles or detection; cuthunt, 2 passes):
  - 35734 (lines map): drone 0 is boxed in at the bottom edge by idle drones, and with no obstacles `make_way`
    never runs.
  - 64707 (QUEUE 1, FALLBACK 12): the last leg starts on a parked drone's cell, and `reached` only counts 4-way
    neighbours, so the drone sidesteps back and forth for ever.
  - 61993 (inflate-Q4F4, period 20 / loss 0.5 / latency 5).
- **"Declared no path" spot-check** (10 tasks, 98% of these runs are on lines maps): every blocking cell is a false
  mine exactly one cell from a real mine, i.e. a drifted detection filling a 1-3 cell gap, or a margin cell. None
  were off the field, on an obstacle, on the start cell, or on a drone's own cell. This is expected, not a bug.
- Checks:
  - Defaults bit-identical: regress 48/48.
  - Drift-off feature runs unchanged where there is no link (stress obst+detect 60/60 identical, comms+death 60/60).
    Comms + detection runs change through the comms fixes only.
  - Stress, 420 runs: 0 hangs; 1 expected "declared no path" under a margin (beliefrtk cuthunt).
  - Final re-run of 60 drift no-answer tasks (10 per method, merged branch): 46 finish, 1 declares no path, and
    13 still pass 20k. Before: 60/60 passed 20k. The 13 are 5 bous (the expected-slow class above) and 8 prunesweep
    with OU drift 1.0 plus a link (period 5-10, loss 0.3). 3 of those 8 still pass 20k with drift removed, so drift
    is not the cause. Not yet traced: prunesweep under limited comms with belief detection, slow or stuck (an
    earlier trace showed drones idle ~40% of ticks waiting for orders).

## Every real-world factor at once, after the drift fixes (btb-suite4m-v2, 2026-11-23)
A rerun of suite4's Morris part (same tasks, ids and seeds) after the drift-fix merge: 17,025 of 17,065 runs back, 0 skipped.
Output in results/ospool/analysis/suite4m-v2.txt. The study now orients mu (later level minus first) and adds time-to-proof effects.
- **Problems:** walk crossings 595 -> 2; no answer by 20k ticks ~990 -> 218 (140 bous, the known slow class); "declared no path but one exists" 1,959 (drift or margin false mines, an outcome).
- **With many factors at once, almost nothing is answerable by the 7-minute limit:** 70-79% of runs have no cleared corridor at 1200 ticks (score 0). Mean scores are 6-8.
- **Ranking by ticks to proof** (2,760 world x seed pairs, ratio to the best method per pair; geometric mean / 90th percentile / fastest):
  - inflate-q (QUEUE 6, FALLBACK 8): 1.36 / 2.14 / 831.
  - cuthunt: 1.48 / 2.21 / 383.
  - inflate: 1.52 / 2.61 / 625.
  - cuthunt-q: 1.54 / 2.40 / 291.
  - prunesweep: 1.74 / 3.82 / 524.
  - bous: 2.70 / 5.56 / 106.
  - Score at 1200: prunesweep 8.5 and inflate-q 8.3, the rest 6.0-7.1.
- **What drives time to proof** (x factor per step, oriented):
  - Weak footprint edge (hitEdge 0.6 + belief): bous x3.1, prunesweep x3.3, Inflate/cuthunt x1.8-2.0. It is the top factor for every method. Inflate's leg scoring copes with uncertain edge cells far better than whole-lane sweeps.
  - Limited comms: inflate x1.83, inflate-q x1.08 (the queue fixes Inflate's comms weakness), prunesweep x1.35.
  - Sight 2 (5x5 footprint): x0.53-0.70.
  - Turn penalty 3: x1.3-1.7.
  - Hard regions, wind, pauses, death, false positives: x1.1-1.4 each.
  - Obstacles: slightly faster to proof (x0.76-0.95), since obstacle cells count as mines and need no scanning.
  - Drift: averages x1.0-1.1, but |effect| x1.3-1.6, so it interacts strongly with the rest. The 9 drift levels mean few steps per level; per-level drift effects aren't reliable from this design.
- **Recommendation update:** under realistic combined conditions, queued Inflate is the most robust planner (fastest, best tail after cuthunt, near-best score). Prunesweep remains the pick for clean conditions with a turn cost (suite2/suite4 part ST).
- **Next:** test QUEUE 1-2 + FALLBACK 12 (best in part Q) in the combined worlds, with a drift design that fixes drift levels per arm instead of mixing 9 levels into Morris steps.

## Showcase data corrections (2026-11-23)
`docs/showcase/build_data.py` recomputes every number on the test-history page from the raw OSPool rows, now fully pulled, with each task id counted once (a job row wins; smoke rows only fill gaps). Full diff: `docs/showcase/check_report.txt`.
- Why numbers moved:
  - Smoke jobs re-ran job slices 0-2, and studies that collect rows in lists counted those runs twice: suite-v1 part A, suite3, suite4 part Q. Smoke ticks matched their job rows exactly, so this only re-weighted a few seeds.
  - Several analyses ran on partial pulls: suite-v1 30,500 of 30,576 rows, suite3 8,282 of 8,320, suite2 19,118 of 19,120, morris-v2 22,070 of 22,239, suite4-v1 67,753 of 67,789, suite4m-v2 17,025 of 17,065.
- What shifts (old -> new):
  - suite-v1 winner map: prunesweep 109 -> 108 wins, Inflate 57 -> 58. Bous 4 / sweepband 5 -> 8 / 1: all 8 of these worlds are exact ties (with 1 pass, sweepband's runs equal bous's). The old study split them by row order; ties now go to the first method in the methods list.
  - suite4m-v2 ranking: 2,760 -> 2,800 world x seed pairs. Fastest counts inflate-q 831 -> 846, cuthunt 383 -> 388, Inflate 625 -> 634, prunesweep 524 -> 530. p90 cuthunt 2.21 -> 2.22, prunesweep 3.82 -> 3.80, bous 5.56 -> 5.54. Geometric means hold at 2 dp (prunesweep is 1.735, on the rounding edge).
  - suite4m-v2 problems: no answer 218 -> 219, declared no path 1,959 -> 1,965. suite4-v1 part M: no answer 991 (was 1,007 / ~990), problem runs 3,501 -> 3,505. Walk crossings unchanged (595 -> 2).
  - Limited comms multiplier for Inflate: x1.83 -> x1.84.
  - suite4 S Inflate worst world 2.44x -> 2.45x. All other S/ST means and wins hold.
  - suite3: a few cells move by 1-3 score points, e.g. 2-pass baseline Inflate 136 -> 139, cheap death t400 Inflate 158 -> 155. Drift missed mines 2-pass drift 2.0 cuthunt 94 -> 86, cheap drift 1.0 prunesweep 113 -> 119. The headline numbers hold (bous 475 ticks / score 214; reports every 10 ticks: Inflate 14, prunesweep 162).
  - suite2, the static switch (1.06x / 1.40x), the oracle (1.04x / 1.22x) and part Q's headline rows are unchanged.
  - Timing: suite3 and suite2 were submitted at 13:41 and 13:51 CST on Nov 22 (HTCondor logs), not at ~02:50 (that is when suite3 was staged). Useful wall hours: 433.7 for the 7 main suites (was ~432); suite-v1 26.6 -> 27.1, suite4-v1 199.3 -> 200.3.

## Early walking: the person sets off before the survey is done (2026-12-05)
Goal: measure how much sooner the person reaches the far edge by starting before the path is proven, and what that costs in success rate. Code: `walker.py` (Simulation's `walk` dict, off by default), runner `walk_bench.py`.
- The person is fully independent: drones search and plan exactly as before; the person only reads the planner's map. A run succeeds if no cell the person walked on held a real mine, judged at the end of the run.
- Waiting for the full proof gives the path's own confidence (1 minus the chance every pass missed a mine on it) as the success ceiling; early walking trades some of that for time. Knobs: when the person starts, and the P(clear) a cell needs before they step onto it.
- Movement: cardinal, 4 ticks per cell (a 2-tick step plus at least 2 ticks standing), about 1.4 ft/s at 0.35 s per tick.
- Step rule: the next cell must be walked already, or not a known mine with P(clear) >= threshold (0.97 / 0.99 / 0.999 / 0.9999). P(clear) comes from the per-cell belief (`detect` belief on, prior = the map's mine rate). Unseen cells sit at 1 - prior, so 0.97 lets the person onto unscanned ground at 2.25% (a control); with hit rate 0.9, 0.99 needs about 1 clean reading, 0.999 about 2, 0.9999 about 3.
- Route (both tested): `plan` follows the planner's current best route (widest k on the optimistic map, shortest on ties), walking back to it if it changes; `safe` takes the lowest total mine risk route (sum of -log P(clear) plus 1e-4 per step) through allowed cells, ignoring width.
- Start (all tested): tick 0 / 150 / 300 / 600, or once the planner's best route is unchanged for 50 / 150 ticks. Baseline: start at commit and walk the committed path.
- Commit: the proof, or the 1,200-tick deadline answer if no proof by then (no answer at the deadline: wait for the proof). After commit the map is frozen, the plan route is the committed path, and its cells are allowed whatever their confidence.
- Defaults: the person reads the detector's belief directly (with limited comms they see readings sooner than the planner); drones ignore the person; a later mine mark behind the person changes nothing (they stood there); planners are unchanged (a planner that scans ahead of the person is a later test).
- First test: local, 5 planners x 2 mine rates (2.25%, 5%) x 2 sensors (hit 0.9 with 1 and 2 passes) x 10 seeds, 40x150, 4 drones, all 49 person configs per run. Then an OSPool suite with turn cost, limited comms, the weak edge and drift at 100 seeds.
