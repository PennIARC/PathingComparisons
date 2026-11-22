# Real-world additions: design brief

Sources: the research agent's report (2026-11-22, summarised here), the 2027 IARC Mission 10 rules v3.1.3
(`~/Desktop/2027mission10rules_3.1.3.pdf`), and the user's answers to the open decisions.

## Facts from the 2027 rules
- Arena at most 100 yd (91.44 m) x 80 ft (24.38 m): with 2 ft cells, our 40 x 150 grid. 4 drones, each <= 1 lb.
- The minefield is assumed to extend far to either side: no valid path up the edges (our side walls).
- Mines must be avoided by a 1 ft radius. Mines are 3D-printed PFM-1 replicas detected optically by shape; the
  AprilTags of 2026 are eliminated in 2027. The arena contains inert objects meant to confuse the sensors
  (false positives), natural obstacles and cultural items (vehicle, building, road signs, pavement).
- Score = 150000 * W / [(1 + B) * L * (1 + 7A + 100N)]: W narrowest path width (ft), L centreline length (ft),
  A flight minutes to supply the answer (0-7; over 7 disqualifies), B missed mines within the path, N ounces over
  weight (0 for us). So width, length, time and missed mines all count; a missed mine at least halves the score.
- RTK is not allowed in 2027 (GPS, visual cues or magnetic headings only): position error of metres is realistic.
- Only onboard computing; no off-board data links (except the safety pilot). Drones must see and avoid each other,
  obstacles and the person; a collision that disables a drone ends the run.
- The person should be guided in real time while the drones survey (the "Seriah video"), not wait for the survey.

## User decisions (2026-11-22)
- D1 score: record both ticks-to-proof and the answer at the deadline (and the IARC score).
- D2 tree trunks (walk-blocking obstacles) count like mines for clearance, as the side walls do. Ground hidden
  under a canopy counts as a mine in both bounds (else the proof can never finish).
- D3 planning is central (runs on one drone, since only onboard computing is allowed); assume minimal and
  inconsistent communication, exact numbers unknown, so sweep them.
- D4 false positives are in scope.
- Always 4 drones.

## Ticks to time (estimate, not verified)
One tick is one 2 ft (0.61 m) step; at 1.5-2 m/s, 0.3-0.4 s per tick. The 7-minute limit is about 1000-1400 ticks.

## The 8 additions (research agent's priorities)
1. Deadline / anytime answer: at the deadline, declare the shortest path at the widest k that connects on the
   pessimistic map; score width, length, proven or not, and the IARC score.
2. Drone death and pauses, plus a release rule: a drone with no progress for ~15 ticks has its claims, legs or
   lanes handed back. Probe: one drone dying mid-run hung Inflate (0-1/5 finished), sweepband (0-3/5),
   cuthunt (2-3/5), bous (3/5); prunesweep finished 5/5 only by accident (its STALL timeout).
3. Detection: false positives per reading (0.001-0.005), hard regions (fraction of field with lower hit rate
   and more false positives), weaker hit rate at the footprint edge, and a per-cell belief (log-odds) replacing
   "a detection is certain" and the fixed pass count. Mines found can be retracted. Planners must re-plan on a
   change of the mine set (version counter), not on its size.
4. Obstacles: trees whose canopy blocks flight and hides the ground under it (no readings), whose trunk blocks
   walking (counts as a mine for clearance), plus clustered clutter (PathPlanning's generator). Obstacles are
   seen from ~3 cells. Every planner must route around them; lanes break at them.
5. Turn cost as slowing down and speeding up: turn penalty up to ~3-5 ticks per direction change, plus the same
   to start again after waiting.
6. Drift: position error (Ornstein-Uhlenbeck, sigma 0.3-1 cells with RTK; several cells without), readings are
   recorded at the believed cell. Fixes: a margin around every recorded mine, and/or overlapping lanes.
7. Communication: limited, lossy, delayed links between drones and the central planner (on a drone): drones fly
   waypoint orders and keep flying their last order when they hear nothing; the planner sees readings late.
8. Smaller: wind (one direction slower), minimum spacing between drones, staggered launch, altitude trading
   footprint size against hit rate, path turn count, planner compute time per tick.
