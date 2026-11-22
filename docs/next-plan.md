# Next work: the 5 open items (2026-11-22)

Context: DECISIONS.md (newest sections at the end), docs/real-world-design.md, results/ospool/analysis/.
All OSPool runs so far are pulled and recorded (OSPoolTesting runs/ + runFindings/, git repo there too).

## Items and who does them
1. **Combination hangs** (subagent A, worktree): with comms + drift + obstacles + detection on together some
   sweepband / cuthunt runs never finish; plus 8 rare single-feature hangs from btb-suite3-v1 (bous with
   detect edge "realistic", cuthunt with hard regions or wind), and sweepband with fp 0.002 + hard 0.15 under
   perfect sensing. Goal: 0 hangs on a combined stress test of all groups, defaults bit-identical.
2. **All-factors Morris screening** (main session, after 1/3/4 merge): ospool/suite3.py had a Morris design for
   every real-world factor at once (removed for the one-at-a-time run); rebuild it as ospool/suite4.py part M.
3. **Better drift fix** (subagent B, worktree): instead of growing every mine by a margin (costs too much width:
   a 2-cell margin walls off the field), something like a position-uncertainty-aware belief: a reading spreads
   evidence over the cells it could have come from, so a mine is placed where readings agree. Compare against
   margin and no fix on missed mines AND width / IARC score.
4. **Inflate under limited comms** (subagent C, worktree): Inflate's central per-leg hand-out stalls when orders
   arrive rarely (score 0-14 at reports every 10 ticks vs prunesweep ~105-160). Queue several legs per drone
   (and/or let drones pick their own next leg from a shared plan) so it degrades gracefully. Same for cuthunt.
5. **Bigger jobs, more seeds** (main session): btb-suite3-v1 jobs did 55 s of work after 1-4 min of overhead.
   Time real tasks, aim for 5-10 min of work per job, and spend 100-200 CPU-h: 100+ seeds on the close contests
   (suite2-style worlds) plus the Morris screening.

## Order
A, B, C build in parallel; main merges each, re-runs the regression (scratchpad regress.py vs baseline.json, 48
rows) and a combined hang test of all groups, then stages suite4 (Morris + more seeds) for OSPool.
