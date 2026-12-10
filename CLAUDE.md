Test history and results (a snapshot; it may lag the code): https://claude.ai/artifact/W7EkFobqhyuMBssD6LDiLW

This is a grid simulator for IARC Mission 10. Four drones scan a minefield so that a person can cross it on the widest safe path. Planners are compared on how fast they find that path.

- **What "better" means.** A planner keeps two maps. The optimistic one treats unseen cells as clear; the pessimistic one treats them as mines. The path is proven once both give the same widest width. The main metric is ticks to proof. With real-world settings on, planners are also scored with the IARC formula on the answer they can give at the 7-minute deadline.
- **Always 4 drones.** Never test other drone counts.
- **Old results must reproduce.** Every new sim feature stays off by default, so a run with default settings gives exactly the same result as before.
- **Same luck for every planner.** All randomness is seeded so that every planner sees the same maps and sensor outcomes. Never add unseeded randomness.
- **Read DECISIONS.md before changing behaviour.** It is the dated log of past decisions and results, and the reasons behind them.
