"""Artifact preset with each confounder switched back to the perfect sim, one at a time."""
import json, os, statistics, sys, time, multiprocessing
sys.path.insert(0, ".")
from benchmark import run_one
from Sim import ARTIFACT_SENSING, SENSING
BEST = {"SCORE": "travel", "SHARE": "slabs", "SIDE_WEIGHT": 0.5, "SIDE_MODE": "map"}
ALGS = [("bous", {}), ("sweepband", {}), ("inflate", {**BEST, "EXPLORE": "all"}), ("inflate", {**BEST, "EXPLORE": "one"})]
VARIANTS = {"artifact": {}, **{f"-{k}": {k: SENSING[k]} for k in ("hitRate", "passesNeeded", "scanSlow", "eightWay")},
            "-hit,passes": {"hitRate": 1.0, "passesNeeded": 1}, "perfect": dict(SENSING)}
def job(j):
    v, ai, rate, seed = j
    a, s = ALGS[ai]
    return j, run_one(a, rate, seed, settings=s, sensing={**ARTIFACT_SENSING, **VARIANTS[v]})
if __name__ == "__main__":
    jobs = [(v, ai, r, seed) for v in VARIANTS for ai in range(len(ALGS)) for r in (0.0225, 0.05) for seed in range(10)]
    t, res, every = time.time(), {}, len(jobs) // 50
    with multiprocessing.Pool(4, initializer=os.nice, initargs=(10,)) as pool:
        for n, (j, out) in enumerate(pool.imap_unordered(job, jobs), 1):
            res.setdefault(j[:3], []).append(out)
            if n % every == 0 or n == len(jobs): print(f"{n}/{len(jobs)} runs | {time.time()-t:.0f}s elapsed", flush=True)
    names = ["bous", "sweepband", "infl all", "infl one"]
    print(f"{'variant':14}" + "".join(f"{n:>12}" for n in names) + "   (mean ticks, 2.25% / 5%)")
    for v in VARIANTS:
        cells = []
        for ai in range(len(ALGS)):
            m = [statistics.mean(r["ticks"] for r in res[(v, ai, rate)]) for rate in (0.0225, 0.05)]
            bad = sum(bool(r["problems"]) for rate in (0.0225, 0.05) for r in res[(v, ai, rate)])
            cells.append(f"{m[0]:.0f}/{m[1]:.0f}" + ("*" if bad else ""))
        print(f"{v:14}" + "".join(f"{c:>12}" for c in cells))
    json.dump({f"{k[0]}|{k[1]}|{k[2]}": v for k, v in res.items()}, open(sys.argv[1], "w"))
