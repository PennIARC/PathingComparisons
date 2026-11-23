# Local experiment data (copied from the session scratchpad, 2026-11-23)

| File | What it is |
|---|---|
| b_t0.txt, b_t2.txt, bench20.txt | First benchmark, simple sim: bous vs Inflate, 20 seeds, 40x150, turn penalty 0 and 2 (Nov 21) |
| ablate.py, ablate.json, ablate.txt | Confounder ablation: artifact sensing preset minus one setting at a time, 10 seeds, 40x75 (commit 20f7b6e era; alg index follows ALGS order then) |
| drift_grid.jsonl | Drift model v2 / mine candidates test: 672 runs, 40x150 (DECISIONS "Drift model v2") |
| q75_base/v1/v2.jsonl, q150.jsonl | Queued Inflate (QUEUE/FALLBACK) tests under limited comms, 40x75 and 40x150 |
