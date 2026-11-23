# Local experiment data (copied from the session scratchpad, 2026-11-23)

| File | What it is |
|---|---|
| b_t0.txt, b_t2.txt, bench20.txt | First benchmark, simple sim: bous vs Inflate, 20 seeds, 40x150, turn penalty 0 and 2 (Nov 21) |
| ablate.py, ablate.json, ablate.txt | Confounder ablation: artifact sensing preset minus one setting at a time, 10 seeds, 40x75 (commit 20f7b6e era; alg index follows ALGS order then) |
| drift_grid.jsonl | Drift model v2 / mine candidates test: 672 runs, 40x150 (DECISIONS "Drift model v2") |
| q75_base/v1/v2.jsonl, q150.jsonl | Queued Inflate (QUEUE/FALLBACK) tests under limited comms, 40x75 and 40x150 |
| s4fix_walk_pre4.jsonl, s4fix_walk_post4.jsonl | Suite4 drift fix: 4 walk-crossing tasks before / after the `Detector.sense` noFly fix (each row also has `old` = the suite4-v1 problems) |
| s4fix_walk_s60.jsonl | The 60 walk-crossing re-runs (10 per method) after the fix: 0 crossings, 1 "declared no path"; `old`/`oldTicks` = suite4-v1 (60/60 crossed) |
| s4fix_na_walkfix.jsonl | 60 drift no-answer tasks re-run after the walk fix only (30 still pass 20k) |
| s4fix_na_d1.jsonl | Partial re-run of the 60 no-answer tasks during the bous fixes (stopped at 31 of 60) |
| s4fix_na_final.jsonl | Final re-run of the 60 drift no-answer tasks on the merged branch: 46 finish, 1 no path, 13 pass 20k (before: 60/60) |
| s4fix_bous_s1.jsonl | The random 40 of the bous no-answer tasks: 16 still pass 20k (DECISIONS "expected-slow") |
| s4fix_bous_fix1/2/3.jsonl | Traced bous drift + link hangs re-run after each bous fix step (8, then 6 and 6 tasks; 5 of 6 finish at the end) |
| hdeath_run60.jsonl | Drone-death group (non-bous): 60 suite4 problem tasks re-run on commit 17bf5ac, 60/60 finish |
| hrest_pre24.jsonl, hrest_post66.jsonl | Obstacle / queued group: 24 tasks before and 66 after the fixes (65/66 finish); `old` = suite4-v1 |
| hcomms_base.jsonl, hcomms_fix1.jsonl, hcomms_fix3.jsonl | Comms group (fix-comms branch): baseline re-run (27/27 no answer), then two partial fix runs (18 of 83 and 51 of 87 rows) |
