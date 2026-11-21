# BetterThanBous

A grid sim for testing how several drones search a minefield together. Four drones sweep a 30 x 60 grid that has mines they can't see until they are one cell away.

The GUI, sim and benchmarks come from PathPlanning, with its lane-sweep planner taken out. `Pathing.py` is an empty stub: its docstring lists the interface `Sim.py` expects. Until a planner is written there, every run ends at tick 0.

| File | What it is |
|---|---|
| `main.py` | pygame visualizer: drone view, allocation and true mine map, with sliders for mine density, clustering and placement rounds |
| `Sim.py` | the headless simulation (`python3 Sim.py` runs one map to the end) |
| `Grid.py` | grid, cell and field-size constants |
| `Drones.py` | drones, sensing and trail drawing |
| `Pathing.py` | the planner (stub) |
| `stress_test.py` | runs the planner on many maps and checks it never breaks a movement rule |
| `groundTruth.py` | near-best plans with every mine known in advance (LKH via `elkai`), to compare a planner against |
| `palette.py`, `text.py`, `fontDict.py`, `calcs.py` | colours, text and drawing helpers |

## Setup

```
python3.13 -m venv .venv          # elkai does not build on 3.14 yet
.venv/bin/pip install -r requirements.txt
.venv/bin/python3 main.py --seed 0 --mines 0.08 --clustering 3 --rounds 3
```
