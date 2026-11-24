"""Build docs/showcase/data.json for the test-history page from the raw results, and check it against the record.

    .venv/bin/python3 docs/showcase/build_data.py            # stream every results file once -> data.json
    .venv/bin/python3 docs/showcase/build_data.py --check    # spot checks + diff vs the old summaries -> check_report.txt
    .venv/bin/python3 docs/showcase/build_data.py --build --check

Every number is recomputed from the raw OSPool rows (deduplicated by task id: a job row wins, smoke rows only fill
gaps), results/rounds, results/benchmarks.json and results/local. Each suite's filter and formula is copied from its
ospool/*.py study(); labels come from the same modules' constants so they can't drift.
A new suite needs an entry in SUITES (and an aggregator if it is a new kind).
"""
import argparse
import collections
import contextlib
import datetime
import gzip
import importlib.util
import io
import itertools
import json
import math
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
OSP = os.path.join(os.path.dirname(os.path.dirname(REPO)), "OSPoolTesting")
JOBS = os.path.join(OSP, "jobs")
LOGSTATS = os.path.join(OSP, "runFindings", "tools", "logstats.py")
RES = os.path.join(REPO, "results")
OUT = os.path.join(HERE, "data.json")
REPORT = os.path.join(HERE, "check_report.txt")
MAX_BYTES = 2_000_000
HUNG = 20000  # benchmark cap: a run with no answer is recorded at 20,000 ticks
sys.path.insert(0, REPO)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


morris = load_module("btb_morris", os.path.join(REPO, "ospool", "morris.py"))
suite1 = load_module("btb_suite", os.path.join(REPO, "ospool", "suite.py"))
suite2 = load_module("btb_suite2", os.path.join(REPO, "ospool", "suite2.py"))
suite3 = load_module("btb_suite3", os.path.join(REPO, "ospool", "suite3.py"))
suite4 = load_module("btb_suite4", os.path.join(REPO, "ospool", "suite4.py"))
gapfill = load_module("btb_gapfill", os.path.join(REPO, "ospool", "gapfill.py"))

# suite -> where its rows live, its task list, field height and aggregator kind. Order matters: suite4-v1 before
# suite4m-v2 (the refills only fill ids suite4-v1 lacks).
SUITES = {
    "morris-v1": {"job": "btb-morris-v1", "kind": "morris", "height": "75/150", "date": "2026-11-21"},
    "morris-v2": {"job": "btb-morris-v2", "kind": "morris", "height": "75/150", "date": "2026-11-21"},
    "suite-v1": {"job": "btb-suite-v1", "kind": "suite1", "height": 75, "date": "2026-11-21"},
    "suite3-v1": {"job": "btb-suite3-v1", "kind": "suite3", "height": 150, "date": "2026-11-22"},
    "suite2-v1": {"job": "btb-suite2-v1", "kind": "suite2", "height": "150 (H, T) / 75 (W)", "date": "2026-11-22"},
    "suite4-v1": {"job": "btb-suite4-v1", "kind": "suite4", "height": 150, "date": "2026-11-22"},
    "suite4m-v2": {"job": "btb-suite4m-v2", "kind": "suite4m", "height": 150, "date": "2026-11-23"},
    "gapfill-v1": {"job": "btb-gapfill-v1", "kind": "gapfill", "height": "150 (G24) / 75 (SW, MH)", "date": "2026-11-23"},
}


# ---------------------------------------------------------------- helpers

def rnd(x, nd=3):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    if nd == 0:
        return int(round(x))
    return round(float(x), nd)


def rlist(xs, nd=3):
    return [rnd(x, nd) for x in xs]


def mean(xs):
    xs = list(xs)
    return statistics.mean(xs) if xs else None


def p90(xs):
    """The repo's p90 (gapfill.stats, benchmark): sorted[min(n-1, int(0.9 n))]."""
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(0.9 * len(xs)))] if xs else None


def tag(n, filt, source, height, **extra):
    return {"n": n, "filter": filt, "source": source, "height": height, **extra}


def git_head():
    try:
        h = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", "*.py"], cwd=REPO, capture_output=True, text=True).stdout.strip())
        return h, dirty
    except OSError:
        return None, None


def task_path(suite):
    for name in ("tasks.jsonl.gz", "tasks.jsonl"):
        p = os.path.join(RES, "ospool", suite, name)
        if os.path.exists(p):
            return p
    return None


def count_tasks(suite):
    p = task_path(suite)
    op = gzip.open if p.endswith(".gz") else open
    with op(p, "rt") as f:
        return sum(1 for _ in f)


def classify(problems):
    """Problem classes used in DECISIONS.md."""
    out = set()
    for p in problems or []:
        if "walk-blocking" in p:
            out.add("walk")
        elif "no answer" in p:
            out.add("noAnswer")
        elif "declared no path" in p:
            out.add("noPath")
        else:
            out.add("other")
    return out


# ---------------------------------------------------------------- streaming rows with dedupe

def result_files(suite):
    """Job dirs first (j), then smoke dirs (s), so a job row always wins over its smoke duplicate."""
    base = os.path.join(JOBS, SUITES[suite]["job"], "results")
    dirs = sorted(d for d in os.listdir(base) if d.startswith("outputs_") and os.path.isdir(os.path.join(base, d)))
    dirs.sort(key=lambda d: (0 if d.startswith("outputs_j") else 1, d))
    files = []
    for d in dirs:
        for f in sorted(os.listdir(os.path.join(base, d))):
            if f.startswith("results") and f.endswith(".jsonl"):
                files.append((d, os.path.join(base, d, f)))
    return files


class Progress:
    def __init__(self, total):
        self.total, self.done, self.t0, self.last = total, 0, time.time(), 0.0

    def tick(self):
        self.done += 1
        now = time.time()
        if self.done == self.total or self.done % max(1, self.total // 25) == 0 or now - self.last > 10:
            self.last = now
            print(f"{self.done}/{self.total} files | {now - self.t0:.0f}s elapsed", flush=True)


def iter_rows(suite, stats, progress, skip_ids=None):
    """Yields each task's row once. stats gets rows / smokeDup / smokeFill / smokeMismatch. skip_ids: ids to drop."""
    seen = {}
    for d, path in result_files(suite):
        smoke = d.startswith("outputs_s")
        with open(path) as f:
            for line in f:
                if not line.strip():
                    continue
                r = json.loads(line)
                i = r["id"]
                if i in seen:
                    if smoke:
                        stats["smokeDup"] += 1
                        if seen[i] != r.get("ticks"):
                            stats["smokeMismatch"] += 1
                    else:
                        stats["jobDup"] += 1
                    continue
                seen[i] = r.get("ticks")
                if smoke:
                    stats["smokeFill"] += 1
                if skip_ids is not None and i in skip_ids:
                    stats["skippedById"] += 1
                    continue
                stats["rows"] += 1
                if r.get("problems"):
                    stats["problems"] += 1
                yield r
        progress.tick()
    stats["ids"] = set(seen)


def job_summaries(suite):
    base = os.path.join(JOBS, SUITES[suite]["job"], "results")
    out = []
    for d in sorted(os.listdir(base)):
        p = os.path.join(base, d)
        if not (d.startswith("outputs_") and os.path.isdir(p)):
            continue
        for f in os.listdir(p):
            if f.startswith("summary") and f.endswith(".json"):
                s = json.load(open(os.path.join(p, f)))
                s["_smoke"] = d.startswith("outputs_s")
                out.append(s)
    return out


def log_stats(suite, logstats):
    """Per-suite timing from the HTCondor logs, with logstats.parse and its 'useful wall h' rule (final successful
    attempt: last input-transfer start -> terminate)."""
    logdir = os.path.join(JOBS, SUITES[suite]["job"], "logs")
    useful, sites, hosts, submits, clusters, outcomes = 0.0, set(), set(), [], collections.Counter(), collections.Counter()
    nlogs = 0
    for p in sorted(os.listdir(logdir)):
        if not p.endswith(".log"):
            continue
        ev = logstats.parse(os.path.join(logdir, p))
        if not ev:
            continue
        nlogs += 1
        clusters[p.split("_")[1]] += 1
        submits.append(ev[0]["t"])
        last_exec = None
        for e in ev:
            c = e["code"]
            if c == "040" and "Started transferring input" in e["head"]:
                last_exec = e["t"]
            elif c == "001":
                body = "\n".join(e["body"])
                m = re.search(r'GLIDEIN_ResourceName = "([^"]+)"', body)
                sites.add(m[1] if m else "?")
                h = re.search(r"SlotName: \S+@(\S+)", body)
                hosts.add(h[1] if h else "?")
            elif c == "005":
                outcomes["terminated"] += 1
                if last_exec:
                    useful += (e["t"] - last_exec).total_seconds() / 3600
            elif c == "009":
                outcomes["removed"] += 1
    return {"logs": nlogs, "clusters": dict(clusters), "usefulH": useful, "sites": len(sites), "hosts": len(hosts),
            "submit": min(submits).strftime("%Y-%m-%d %H:%M") if submits else None,
            "lastSubmit": max(submits).strftime("%Y-%m-%d %H:%M") if submits else None, "outcomes": dict(outcomes)}


# ---------------------------------------------------------------- aggregators

class MorrisAgg:
    """Writes slim deduplicated rows to a temp dir, then runs morris.study() on them (stdout silenced)."""
    KEEP = ("id", "point", "alg", "seed", "width", "problems", "droneTicks", "reads", "wastedReads", "ticks")

    def __init__(self, suite, tmp):
        self.suite = suite
        self.dir = os.path.join(tmp, suite)
        os.makedirs(self.dir, exist_ok=True)
        self.f = open(os.path.join(self.dir, "results_dedup.jsonl"), "w")
        self.n = self.bad = 0

    def add(self, r):
        self.n += 1
        if "width" not in r or r.get("problems"):
            self.bad += 1
        self.f.write(json.dumps({k: r[k] for k in self.KEEP if k in r}) + "\n")

    def result(self):
        self.f.close()
        designPath = os.path.join(RES, "ospool", self.suite, "design.json")
        design = json.load(open(designPath))
        with contextlib.redirect_stdout(io.StringIO()):
            effects = morris.study(self.dir, designPath)
        factors = list(design["factors"])
        outputs = list(effects)
        block = {"outputs": outputs, "factors": factors, "levels": {k: [str(v) for v in vs] for k, vs in design["factors"].items()},
                 "muStar": [], "mu": [], "sigma": [], "n": [], "mult": []}
        for o in outputs:
            ms, mu, sg, nn, mult = [], [], [], [], []
            isLog = not o.startswith(("blind", "wasted"))
            for fac in factors:
                es = effects[o].get(fac)
                if not es or statistics.mean(abs(e) for e in es) < 1e-9:
                    ms.append(None), mu.append(None), sg.append(None), nn.append(0), mult.append(None)
                    continue
                m_ = statistics.mean(abs(e) for e in es)
                ms.append(rnd(m_)), mu.append(rnd(statistics.mean(es))), sg.append(rnd(statistics.pstdev(es))), nn.append(len(es))
                mult.append(rnd(math.exp(m_)) if isLog else None)
            for k, v in (("muStar", ms), ("mu", mu), ("sigma", sg), ("n", nn), ("mult", mult)):
                block[k].append(v)
        block["meta"] = tag(self.n, "morris.study: rows with width and no problems; effects paired by seed",
                            f"jobs/btb-{self.suite}/results (deduplicated)", "75/150 (a factor)",
                            usable=self.n - self.bad, failedOrProblems=self.bad,
                            note="muStar/mu/sigma in log units for 'log X' and 'A/B' outputs (mult = exp(muStar)); "
                                 "share units for blind travel / wasted reads; null = factor not read by that output")
        return block


class Suite1Agg:
    """btb-suite-v1, suite.study(): part A winner map, B/C configs by mean log ticks vs each scenario's best."""

    def __init__(self):
        self.a = collections.defaultdict(list)
        self.bc = {"B": collections.defaultdict(list), "C": collections.defaultdict(list)}
        self.n = self.ok = 0

    def add(self, r):
        self.n += 1
        if "width" not in r or r.get("problems"):
            return
        self.ok += 1
        if r["part"] == "A":
            self.a[(json.dumps(r["cell"], sort_keys=True), r["method"])].append(r["ticks"])
        elif r["part"] in self.bc:
            self.bc[r["part"]][(r["scenario"], r["config"])].append(math.log(r["ticks"]))

    def result(self, enums):
        methods = list(suite1.METHODS)
        cells = sorted({c for c, _ in self.a})
        A = {"methods": methods, "passes": [], "scan": [], "drones": [], "map": [], "sight": [], "mean": [], "n": [],
             "winner": [], "runnerUpRatio": [], "tied": []}
        wins, ties = collections.Counter(), 0
        for ck in cells:
            cell = json.loads(ck)
            means = {m: statistics.mean(self.a[(ck, m)]) for m in methods if (ck, m) in self.a}
            best = min(means, key=means.get)  # ties: first in METHODS order
            tied = sum(v == means[best] for v in means.values()) > 1
            ties += tied
            A["tied"].append([m for m in methods if means.get(m) == means[best]] if tied else None)
            wins[best] += 1
            ordered = sorted(means.values())
            A["passes"].append(cell["passesNeeded"]), A["scan"].append(cell["scanSlow"]), A["drones"].append(cell["numDrones"])
            A["map"].append(enums.idx("map", cell["mapKind"])), A["sight"].append(cell["sight"])
            A["mean"].append([rnd(means.get(m), 1) for m in methods])
            A["n"].append([len(self.a.get((ck, m), [])) for m in methods])
            A["winner"].append(methods.index(best))
            A["runnerUpRatio"].append(rnd(ordered[1] / ordered[0]) if len(ordered) > 1 else None)
        A["wins"] = [wins[m] for m in methods]
        A["ties"] = ties
        A["meta"] = tag(sum(len(v) for v in self.a.values()), "width present and no problems (suite.study)",
                        "jobs/btb-suite-v1 part A", 75, cells=len(cells), seeds=20,
                        note="map is an index into enums.map; winner indexes methods (exact ties go to the first method in "
                             "methods order; tied lists the tied methods: with 1 pass sweepband's runs equal bous's); "
                             "mean ticks per cell x method")
        out = {"A": A}
        for part in ("B", "C"):
            g = self.bc[part]
            best = collections.defaultdict(lambda: math.inf)
            for (s, c), v in g.items():
                best[s] = min(best[s], statistics.mean(v))
            rel = collections.defaultdict(list)
            for (s, c), v in g.items():
                rel[c].append(statistics.mean(v) - best[s])
            ranked = sorted(rel.items(), key=lambda kv: statistics.mean(kv[1]))
            out[part] = {"config": [c for c, _ in ranked], "meanRel": [rnd(statistics.mean(v)) for _, v in ranked],
                         "worstRel": [rnd(max(v)) for _, v in ranked], "scenarios": [len(v) for _, v in ranked],
                         "meta": tag(sum(len(v) for v in g.values()), "width present and no problems",
                                     f"jobs/btb-suite-v1 part {part}", 75,
                                     configLabel="SHARE/LEVEL/SCORE" if part == "B" else "FOCUS/PASSES/GROUP_PENALTY/GAP",
                                     note="mean log-ticks above each scenario's best config (0 = best everywhere; 0.1 is ~10%)")}
        return out


def contest(runs, methods, cells, switch=None):
    """suite2.study / suite4.study S-ST: per world, mean over common seeds of ticks / per-seed best; winner by mean
    ticks (ties to the first method in order). Also the oracle and an optional static switch."""
    blk = {"methods": methods, "cell": [], "mean": [], "ratio": [], "winner": [], "seeds": [], "score1200": []}
    ratio = collections.defaultdict(list)
    wins, ties, oracle, sw = collections.Counter(), 0, [], []
    for c in cells:
        have = {m: runs.get((c, m), {}) for m in methods}
        seeds = [s for s in have[methods[0]] if all(s in have[m] for m in methods)]
        if not seeds:
            continue
        rat = {m: statistics.mean(have[m][s][0] / min(have[x][s][0] for x in methods) for s in seeds) for m in methods}
        mt = {m: statistics.mean(have[m][s][0] for s in seeds) for m in methods}
        best = min(methods, key=lambda m: mt[m])
        ties += sum(mt[m] == mt[best] for m in methods) > 1
        wins[best] += 1
        for m in methods:
            ratio[m].append(rat[m])
        oracle.append(rat[best])
        cell = json.loads(c)
        if switch:
            sw.append(rat[switch(cell)])
        blk["cell"].append(cell)
        blk["mean"].append([rnd(mt[m], 1) for m in methods])
        blk["ratio"].append([rnd(rat[m]) for m in methods])
        blk["winner"].append(methods.index(best))
        blk["seeds"].append(len(seeds))
        sc = [have[m][s][1] for m in methods for s in seeds]
        blk["score1200"].append([rnd(mean(have[m][s][1] for s in seeds), 1) if None not in sc else None for m in methods])
    blk["summary"] = {"meanRatio": [rnd(mean(ratio[m])) for m in methods], "worstRatio": [rnd(max(ratio[m]) if ratio[m] else None) for m in methods],
                      "wins": [wins[m] for m in methods], "ties": ties,
                      "oracle": {"mean": rnd(mean(oracle)), "worst": rnd(max(oracle) if oracle else None),
                                 "rule": "per-world winner by mean ticks; ties to the first method in order"}}
    if switch:
        blk["summary"]["switch"] = {"mean": rnd(mean(sw)), "worst": rnd(max(sw) if sw else None),
                                    "rule": "prunesweep when passesNeeded x scanSlow == 1 (cheap sensor), else inflate"}
    allScores = [x for row in blk["score1200"] if row for x in row]
    if allScores:
        blk["summary"]["meanScore1200"] = [rnd(mean(row[i] for row in blk["score1200"] if row), 1) for i in range(len(methods))]
    else:
        blk.pop("score1200")
    # compact the world dicts into columns
    keys = list(blk["cell"][0]) if blk["cell"] else []
    blk["cells"] = {k: [c[k] for c in blk["cell"]] for k in keys}
    del blk["cell"]
    return blk


def static_switch(cell):
    return "prunesweep" if cell["passesNeeded"] * cell["scanSlow"] == 1 else "inflate"


class Suite2Agg:
    def __init__(self):
        self.runs = collections.defaultdict(dict)
        self.n = self.bad = 0

    def add(self, r):
        self.n += 1
        if "width" not in r or r.get("problems"):
            self.bad += 1
            return
        sc = r.get("deadlines", {}).get("1200", {}).get("score")
        self.runs[(r["part"], json.dumps(r["cell"], sort_keys=True), r["method"])][r["seed"]] = (r["ticks"], sc)

    def result(self, enums):
        methods = list(suite2.METHODS)
        out = {}
        for part, h in (("H", 150), ("T", 150), ("W", 75)):
            sub = {(c, m): v for (p, c, m), v in self.runs.items() if p == part}
            cells = sorted({c for c, _ in sub})
            blk = contest(sub, methods, cells, static_switch if part in ("H", "T") else None)
            blk["cells"]["map"] = [enums.idx("map", x) for x in blk["cells"]["mapKind"]]
            del blk["cells"]["mapKind"]
            blk["meta"] = tag(sum(len(v) for v in sub.values()), "width present and no problems (suite2.study); seeds all 4 methods share",
                              f"jobs/btb-suite2-v1 part {part}", h, turn=3 if part == "T" else 0, worlds=len(blk["winner"]),
                              note="ratio = mean over seeds of ticks / that seed's fastest method; cells.map indexes enums.map")
            out[part] = blk
        out["meta"] = {"rowsRead": self.n, "failedOrProblems": self.bad}
        return out


class Suite3Agg:
    def __init__(self):
        self.g = collections.defaultdict(list)
        self.n = 0
        self.ticks = collections.defaultdict(list)

    def add(self, r):
        self.n += 1
        if "deadlines" not in r:
            return
        d = r["deadlines"]["1200"]
        self.g[(r["base"], r["factor"], r["level"], r["method"])].append(
            (r["ticks"], d["score"], bool(d["proven"]), d["missed"], bool(r.get("problems"))))
        self.ticks[(r["base"], r["factor"], r["level"], r["method"])].append((r["seed"], r["ticks"]))

    def result(self):
        methods, bases, doses = list(suite3.METHODS), list(suite3.BASES), [list(k) for k in suite3.DOSES]
        blk = {"bases": bases, "doses": doses, "methods": methods, "dims": ["base", "dose", "method"],
               "n": [], "meanTicks": [], "score1200": [], "proven": [], "missed": [], "problems": []}
        for base in bases:
            for f, lv in doses:
                for m in methods:
                    rs = self.g.get((base, f, lv, m), [])
                    blk["n"].append(len(rs))
                    blk["meanTicks"].append(rnd(mean(x[0] for x in rs), 1))
                    blk["score1200"].append(rnd(mean(x[1] for x in rs), 1))
                    blk["proven"].append(rnd(mean(x[2] for x in rs)))
                    blk["missed"].append(sum(x[3] for x in rs))
                    blk["problems"].append(sum(x[4] for x in rs))
        blk["meta"] = tag(sum(blk["n"]), "rows with deadlines (suite3.study; hung runs kept at 20,000 ticks)",
                          "jobs/btb-suite3-v1", 150, seeds=20,
                          note="flat arrays in base x dose x method order; score1200 = IARC score of the 1200-tick answer; "
                               "proven = share proven by 1200; missed = total missed mines over the seeds")
        return {"dose": blk}


class Suite4Agg:
    """suite4.study on S, ST, Q (and part M rows for the bugged 'before' view). Fed suite4-v1 rows, optionally refills."""

    def __init__(self):
        self.st = {"S": collections.defaultdict(dict), "ST": collections.defaultdict(dict)}
        self.q = collections.defaultdict(list)
        self.qseeds = collections.defaultdict(list)
        self.m = collections.defaultdict(dict)
        self.mprob = collections.Counter()
        self.mprobBy = collections.defaultdict(collections.Counter)
        self.n = collections.Counter()
        self.nM = 0

    def add(self, r):
        part = r["part"]
        self.n[part] += 1
        if part == "M":
            self.nM += 1
            cls = classify(r.get("problems"))
            for c in cls:
                self.mprob[c] += 1
                self.mprobBy[r["method"]][c] += 1
            if r.get("problems"):
                self.mprob["any"] += 1
        if "deadlines" not in r:
            return
        sc = r["deadlines"]["1200"]["score"]
        if part in self.st:
            self.st[part][(json.dumps(r["cell"], sort_keys=True), r["method"])][r["seed"]] = (r["ticks"], sc)
        elif part == "Q":
            c = r["cell"]
            k = (r["alg"], c["QUEUE"], c["FALLBACK"], c["sensor"], c["comms"])
            self.q[k].append((sc, r["ticks"], bool(r["deadlines"]["1200"]["proven"])))
            self.qseeds[k].append((r["seed"], sc))
        elif part == "M":
            self.m[(r["point"], r["method"])][r["seed"]] = (math.log(r["ticks"]), sc)

    def result(self, enums, design, source):
        methods = design["methods"]
        out = {}
        for part, turn in (("S", 0), ("ST", 3)):
            g = self.st[part]
            cells = sorted({c for c, _ in g})
            blk = contest(g, methods, cells, static_switch)
            blk["cells"]["map"] = [enums.idx("map", x) for x in blk["cells"]["mapKind"]]
            del blk["cells"]["mapKind"]
            blk["meta"] = tag(sum(len(v) for v in g.values()), "rows with deadlines (suite4.study; problem rows kept)", f"{source} part {part}",
                              150, turn=turn, worlds=len(blk["winner"]), seeds=100,
                              note="as suite2.H: ratio = mean over seeds of ticks / that seed's fastest method")
            out[part] = blk
        algs, Qs, Fs = ["inflate", "cuthunt"], suite4.Q_GRID["QUEUE"], suite4.Q_GRID["FALLBACK"]
        sensors, comms = ["cheap", "2pass"], list(suite4.COMMS_LEVELS)
        Q = {"dims": ["alg", "QUEUE", "FALLBACK", "sensor", "comms"], "alg": algs, "QUEUE": Qs, "FALLBACK": Fs,
             "sensor": sensors, "comms": comms, "score1200": [], "ticks": [], "proven": [], "n": []}
        for k in itertools.product(algs, Qs, Fs, sensors, comms):
            v = self.q.get(k, [])
            Q["n"].append(len(v))
            Q["score1200"].append(rnd(mean(x[0] for x in v), 1))
            Q["ticks"].append(rnd(mean(x[1] for x in v), 1))
            Q["proven"].append(rnd(mean(x[2] for x in v)))
        Q["meta"] = tag(sum(Q["n"]), "rows with deadlines (suite4.study)", f"{source} part Q", 150, seeds=20,
                        note="flat arrays in alg x QUEUE x FALLBACK x sensor x comms order (comms 'none' = ideal link)")
        out["Q"] = Q
        return out

    def m_effects(self, design):
        """suite4.study part M: oriented score effects (mu*, mu, vs first level) and oriented log-tick effects."""
        res = {}
        for m in design.get("methodsM", design["methods"]):
            eff, vsBase, tick = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)
            for st in design["steps"]:
                a, b = self.m.get((st["from"], m), {}), self.m.get((st["to"], m), {})
                common = set(a) & set(b)
                if not common:
                    continue
                order = design["factors"][st["factor"]]
                lo, hi = (order.index(lv) for lv in st["levels"])
                d = statistics.mean(b[s][1] - a[s][1] for s in common)
                eff[st["factor"]].append(d if hi > lo else -d)
                if order[0] in st["levels"]:
                    other = st["levels"][1] if st["levels"][0] == order[0] else st["levels"][0]
                    vsBase[(st["factor"], other)].append(d if st["levels"][0] == order[0] else -d)
                dt = statistics.mean(b[s][0] - a[s][0] for s in common)
                tick[st["factor"]].append(dt if hi > lo else -dt)
            res[m] = (eff, vsBase, tick)
        return res


def m_block(eff_by_method, design, source, n, height=150):
    methods = design.get("methodsM", design["methods"])
    factors = list(design["factors"])
    blk = {"methods": methods, "factors": factors, "levels": design["factors"],
           "tickMultAbs": [], "tickMultOriented": [], "scoreMuStar": [], "scoreMu": [], "n": [], "vsBase": []}
    for m in methods:
        eff, vsBase, tick = eff_by_method[m]
        row = {k: [] for k in ("tickMultAbs", "tickMultOriented", "scoreMuStar", "scoreMu", "n")}
        vb = []
        for f in factors:
            es, ts = eff.get(f, []), tick.get(f, [])
            row["tickMultAbs"].append(rnd(math.exp(statistics.mean(abs(e) for e in ts))) if ts else None)
            row["tickMultOriented"].append(rnd(math.exp(statistics.mean(ts))) if ts else None)
            row["scoreMuStar"].append(rnd(statistics.mean(abs(e) for e in es), 2) if es else None)
            row["scoreMu"].append(rnd(statistics.mean(es), 2) if es else None)
            row["n"].append(len(es))
            vb.append({lv: [rnd(statistics.mean(v), 1), len(v)] for (ff, lv), v in sorted(vsBase.items()) if ff == f})
        for k in row:
            blk[k].append(row[k])
        blk["vsBase"].append(vb)
    blk["meta"] = tag(n, "rows with deadlines (suite4.study part M); effects paired by seed", source, height,
                      note="tickMult = exp(mean log-tick effect per step), oriented later level minus earlier level in "
                           "levels[factor]; score effects in IARC score points; vsBase[method][factor] = {level: [mean effect "
                           "vs the first level, steps]}")
    return blk


class Suite4mAgg(Suite4Agg):
    def __init__(self):
        super().__init__()
        self.rank = collections.defaultdict(dict)  # (point, seed) -> method -> ticks
        self.scores = collections.defaultdict(list)
        self.nonM = 0

    def add(self, r):
        if r["part"] != "M":
            self.nonM += 1
            return
        super().add(r)
        if "deadlines" in r:
            self.rank[(r["point"], r["seed"])][r["method"]] = r["ticks"]
            self.scores[r["method"]].append(r["deadlines"]["1200"]["score"])


class GapfillAgg:
    def __init__(self):
        self.rows = []

    def add(self, r):
        keep = ("id", "parts", "labels", "density", "seed", "ticks", "width", "bestWidth", "length", "bestLength", "problems", "method", "rerunOn")
        self.rows.append({k: r[k] for k in keep if k in r})

    def result(self):
        rows = self.rows
        ok = [r for r in rows if "ticks" in r]
        orig = json.load(open(os.path.join(RES, "ospool", "gapfill-v1", "original.json")))
        g, bySeed = collections.defaultdict(list), {}
        for r in ok:
            for p in r["parts"]:
                g[(p, r["density"], r["labels"][p])].append(r)
                bySeed[(p, r["density"], r["labels"][p], r["seed"])] = r
        out = {}
        for part, (h, seeds, what) in gapfill.PARTS.items():
            labels = ["bous"] + [lb for lb, _ in gapfill.configs(part)]
            blk = {"reproduces": what, "densities": list(gapfill.DENSITIES), "label": labels, "today": {}, "original": {}}
            for dens in gapfill.DENSITIES:
                cols = {k: [] for k in ("n", "clean", "mean", "p90", "max", "bestWidth", "optimal", "extra")}
                oc = {k: [] for k in ("ticksAvg", "p90", "clean", "runs")}
                for lb in labels:
                    s = gapfill.stats(g.get((part, dens, lb), []))
                    for k in cols:
                        cols[k].append(rnd(s[k], 4 if k == "extra" else 1) if isinstance(s[k], float) else s[k])
                    o = orig.get(part, {}).get("rows", {}).get(dens, {}).get(lb)
                    for k in oc:
                        oc[k].append(o.get(k) if o else None)
                blk["today"][dens] = cols
                blk["original"][dens] = oc
            o = orig.get(part, {})
            blk["meta"] = tag(sum(sum(blk["today"][d]["n"]) for d in gapfill.DENSITIES), "all rows (gapfill.stats; mean over runs with a width)",
                              "jobs/btb-gapfill-v1 (re-run on today's code) + results/ospool/gapfill-v1/original.json", h,
                              seeds=seeds, originalCommit=o.get("commit"), originalCommand=o.get("command"),
                              originalRanAt=o.get("ranAt"), rerunOn=sorted({r.get("rerunOn") for r in rows} - {None}) or None)
            out[part] = blk
        # the study's summary lines
        same = total = 0
        for dens, score, share in itertools.product(gapfill.DENSITIES, ("artifact", "travel"), gapfill.G24_SHARES):
            a = [bySeed.get(("G24", dens, f"{score}/{share}/hold=off", s)) for s in range(20)]
            b = [bySeed.get(("G24", dens, f"{score}/{share}/hold=on", s)) for s in range(20)]
            if all(a) and all(b):
                total += 1
                same += all(x["ticks"] == y["ticks"] and x.get("length") == y.get("length") for x, y in zip(a, b))
        mt = lambda p, d, lb: gapfill.stats(g.get((p, d, lb), []))["mean"]
        wins = sum(mt("G24", d, f"travel/{sh}/hold=off") < mt("G24", d, f"artifact/{sh}/hold=off")
                   for d, sh in itertools.product(gapfill.DENSITIES, gapfill.G24_SHARES))
        summ = {"holdIdentical": [same, total], "travelBeatsArtifact": [wins, len(gapfill.DENSITIES) * len(gapfill.G24_SHARES)], "byDensity": {}}
        for dens in gapfill.DENSITIES:
            inf = min(gapfill.stats(rs)["mean"] for (p, d, lb), rs in g.items() if p == "G24" and d == dens and lb != "bous")
            b = gapfill.stats(g.get(("G24", dens, "bous"), []))
            summ["byDensity"][dens] = {"travelSlabs": rnd(mt("G24", dens, "travel/slabs/hold=off"), 1),
                                       "artifactGreedy": rnd(mt("G24", dens, "artifact/greedy/hold=off"), 1),
                                       "bous": rnd(b["mean"], 1), "bestInflate": rnd(inf, 1), "bousExtraLength": rnd(b["extra"], 4),
                                       "bousOptimal": [b["optimal"], b["n"]]}
        grid = {(sh, w): statistics.mean(mt("SW", d, f"{sh}/{gapfill.side(w)}") for d in gapfill.DENSITIES)
                for sh, w in itertools.product(gapfill.SHARES, gapfill.SW_WEIGHTS) if not (sh == "halves" and w is None)}
        byW = {w: statistics.mean(v for (sh, w2), v in grid.items() if w2 == w and sh != "halves") for w in gapfill.SW_WEIGHTS}
        bySh = {sh: statistics.mean(v for (sh2, w), v in grid.items() if sh2 == sh) for sh in gapfill.SHARES}
        summ["swSpreadAcrossWeights"] = rnd(max(byW.values()) - min(byW.values()), 1)
        summ["swSpreadAcrossShares"] = rnd(max(bySh.values()) - min(bySh.values()), 1)
        summ["problems"] = sum(bool(r.get("problems")) for r in rows)
        out["summary"] = summ
        return out


# ---------------------------------------------------------------- enums

class Enums:
    def __init__(self):
        self.t = {"method": ["bous", "sweepband", "inflate", "cuthunt", "prunesweep", "inflate-q", "cuthunt-q"],
                  "map": ["uniform", "ramp", "lines"]}

    def idx(self, name, value):
        lst = self.t.setdefault(name, [])
        if value not in lst:
            lst.append(value)
        return lst.index(value)


# ---------------------------------------------------------------- local data

def parse_bench_txt(path):
    rx = re.compile(r"^(.+?)\s{2,}(\w+)\s+(\d+)/(\d+) clean \| ticks avg\s+(\d+) p90\s+(\d+) \| best width (\d+)/(\d+) \| "
                    r"fully optimal (\d+)/(\d+) \| extra length\s+([\d.]+)% \| ([\d.]+) s/run")
    rows, problems = [], []
    for line in open(path):
        m = rx.match(line.rstrip())
        if m:
            rows.append({"map": m[1].strip(), "alg": m[2], "clean": int(m[3]), "runs": int(m[4]), "ticksAvg": int(m[5]),
                         "p90": int(m[6]), "bestWidth": int(m[7]), "optimal": int(m[9]), "of": int(m[10]),
                         "extraLength": float(m[11]) / 100, "secPerRun": float(m[12])})
        elif "PROBLEM" in line:
            problems.append(line.strip())
    return rows, problems


def local_blocks(enums):
    out = {}
    # first benchmark (simple sim, 40x150, 20 seeds)
    fb = {}
    for name, turn in (("b_t0", 0), ("b_t2", 2), ("bench20", 0)):
        rows, probs = parse_bench_txt(os.path.join(RES, "local", f"{name}.txt"))
        cols = {k: [r[k] for r in rows] for k in rows[0]}
        fb[name] = {**cols, "problems": probs,
                    "meta": tag(sum(r["runs"] for r in rows), "all runs (benchmark.py text output)", f"results/local/{name}.txt", 150,
                                turn=turn, seeds=20, note="bench20 = an earlier turn-0 run of the same benchmark (one Inflate hang)")}
    out["firstBench"] = fb
    # 361-config grid
    b = json.load(open(os.path.join(RES, "benchmarks.json")))
    rows = b["rows"]
    keys = ["SCORE", "SHARE", "SIDE_MODE", "SIDE_WEIGHT", "HOLD_PATH"]
    out["grid361"] = {"density": [enums.idx("density", "2.25%" if "2.25" in r["kind"] else "5%") for r in rows],
                      "alg": [enums.idx("method", r["alg"]) for r in rows],
                      **{k: [r["settings"].get(k) for r in rows] for k in keys},
                      "ticksAvg": [r["ticksAvg"] for r in rows], "ticksP90": [r["ticksP90"] for r in rows],
                      "clean": [r["clean"] for r in rows], "optimal": [r["optimal"] for r in rows], "bestWidth": [r["bestWidth"] for r in rows],
                      "meta": tag(sum(r["runs"] for r in rows), "all runs (aggregated by heuristic_grid.py)", "results/benchmarks.json", 75,
                                  seeds=b["seeds"], turn=b["turnPenalty"], configs=len(rows) // 2,
                                  note="one row per (density, config); density indexes enums.density, alg enums.method")}
    # ablation (alg index = ALGS order in results/local/ablate.py: bous, sweepband, inflate EXPLORE all, inflate EXPLORE one)
    ab = json.load(open(os.path.join(RES, "local", "ablate.json")))
    variants = ["artifact", "-hitRate", "-passesNeeded", "-scanSlow", "-eightWay", "-hit,passes", "perfect"]
    algs = ["bous", "sweepband", "inflate (EXPLORE all)", "inflate (EXPLORE one)"]
    A = {"variants": variants, "algs": algs, "densities": ["2.25%", "5%"], "dims": ["variant", "alg", "density"],
         "mean": [], "n": [], "problems": []}
    seeds = {}
    for v in variants:
        for ai in range(4):
            for rate in ("0.0225", "0.05"):
                rs = ab[f"{v}|{ai}|{rate}"]
                A["mean"].append(rnd(statistics.mean(r["ticks"] for r in rs), 1))
                A["n"].append(len(rs))
                A["problems"].append(sum(bool(r["problems"]) for r in rs))
                seeds[(v, ai, rate)] = [r["ticks"] for r in sorted(rs, key=lambda r: r["seed"])]
    A["meta"] = tag(sum(A["n"]), "all runs", "results/local/ablate.json", 75, seeds=10,
                    note="artifact sensing preset (hit 0.9, 2 passes, 2-tick scans, 8-way) with one setting reset to the perfect "
                         "sim; alg index checked: cols 0/1 and 2/3 coincide whenever passes = 1, as bous/sweepband and the two "
                         "EXPLORE modes must (results/local/ablate.py ALGS order; algs.ALGS at 20f7b6e had only 3 entries)")
    out["ablation"] = A
    # rounds
    R = {}
    for i in (1, 2, 3):
        d = json.load(open(os.path.join(RES, "rounds", f"round{i}.json")))
        g = collections.defaultdict(list)
        for r in d["runs"]:
            g[(r["map"], r["alg"], r["sensing"])].append(r)
        keys_ = sorted(g)
        blk = {"map": [], "alg": [], "sensing": [], "n": [], "mean": [], "p90": [], "bestShare": [], "blind": [], "wasted": [], "problems": []}
        for k in keys_:
            rs = g[k]
            done = [r for r in rs if "width" in r]
            blk["map"].append(k[0]), blk["alg"].append(k[1]), blk["sensing"].append(k[2])
            blk["n"].append(len(rs))
            blk["mean"].append(rnd(mean(r["ticks"] for r in done), 1))
            blk["p90"].append(p90([r["ticks"] for r in done]))
            blk["bestShare"].append(rnd(mean(r["width"] == r["bestWidth"] for r in done)))
            blk["problems"].append(sum(bool(r.get("problems")) for r in rs))
            if "droneTicks" in rs[0]:
                bl, wa = [], []
                for r in rs:
                    t = r.get("droneTicks", {})
                    bl.append((t.get("travel", 0) if t.get("scan", 0) or t.get("charge", 0) else 0) / (sum(t.values()) or 1))
                    wa.append(r.get("wastedReads", 0) / max(1, r.get("reads", 0)))
                blk["blind"].append(rnd(mean(bl))), blk["wasted"].append(rnd(mean(wa)))
            else:
                blk["blind"].append(None), blk["wasted"].append(None)
        blk["spec"] = d["spec"]
        blk["meta"] = tag(len(d["runs"]), "all runs; mean/p90 over runs with a width",
                          f"results/rounds/round{i}.json", d["spec"].get("height", 75), seeds=d["spec"].get("seeds"),
                          note="blind = travel share of drone-ticks when the run scans slowly (morris.study's rule); wasted = "
                               "re-reads of settled cells / all reads; round 3 = the lane hybrid test (prune-band)")
        R[f"round{i}"] = blk
    out["rounds"] = R
    return out, seeds


def summarize_fix_file(name):
    rows = [json.loads(l) for l in open(os.path.join(RES, "local", name)) if l.strip()]
    cls = collections.Counter()
    old = collections.Counter()
    for r in rows:
        for c in classify(r.get("problems")):
            cls[c] += 1
        for c in classify(r.get("old")):
            old[c] += 1
        if r.get("error"):
            cls["error"] += 1
    return {"n": len(rows), "clean": sum(not r.get("problems") and not r.get("error") for r in rows),
            "over20k": sum(r.get("ticks", 0) >= HUNG for r in rows), "problems": dict(cls), "oldProblems": dict(old) or None,
            "byMethod": dict(collections.Counter(r.get("method") for r in rows))}


def drift_grid_block():
    g = collections.defaultdict(list)
    for line in open(os.path.join(RES, "local", "drift_grid.jsonl")):
        r = json.loads(line)
        g[(r["alg"], r["sensor"], r["drift"], r["fix"])].append(r)
    keys = sorted(g)
    blk = {"alg": [], "sensor": [], "drift": [], "fix": [], "n": [], "missed1200": [], "score1200": [], "noPath1200": [],
           "proven1200": [], "meanTicks": [], "unfinished": []}
    for k in keys:
        rs = g[k]
        for name, v in zip(("alg", "sensor", "drift", "fix"), k):
            blk[name].append(v)
        blk["n"].append(len(rs))
        blk["missed1200"].append(sum(r["missed1200"] for r in rs))
        blk["score1200"].append(rnd(mean(r["score1200"] for r in rs), 1))
        blk["noPath1200"].append(rnd(mean(r["w1200"] == 0 for r in rs)))
        blk["proven1200"].append(rnd(mean(bool(r["proven1200"]) for r in rs)))
        blk["meanTicks"].append(rnd(mean(r["ticks"] for r in rs), 1))
        blk["unfinished"].append(sum(not r["finished"] for r in rs))
    blk["meta"] = tag(sum(blk["n"]), "all runs", "results/local/drift_grid.jsonl", 150, seeds=6,
                      note="drift = steer/mode/size (ou = always-on, rtk = faulty RTK spells); fix none/margin1/margin2/candidates; "
                           "missed1200 = total missed mines in the 1200-tick answer over the seeds")
    return blk


# ---------------------------------------------------------------- chapters

CHAPTERS = [
    # id, title, when (CST), where, blocks, commit, ledTo, extras
    (0, "Starting point: the Claude Artifact sim", "before 2026-11-21", "local", [], None, [1], {"noData": True}),
    (1, "Simple sim: does Inflate beat a lawnmower?", "2026-11-21 ~15-16h", "local", ["local.firstBench"], None, [2], {}),
    (2, "Can tuning close the gap?", "2026-11-21 17-18h", "local", ["local.grid361", "local.gapfill"], "7d1c0be", [3],
     {"note": "24-config grid, side-weight grid and map halves re-run on today's code in gapfill-v1 (2026-11-23)"}),
    (3, "Which artifact setting flips the winner?", "2026-11-21 ~21h", "local", ["local.ablation"], "20f7b6e", [4], {}),
    (4, "Rounds 1-2: new planners", "2026-11-21 21-22h", "local", ["local.rounds.round1", "local.rounds.round2"], "17e6c5a", [5], {}),
    (5, "Which settings matter? (Morris v1, v2)", "2026-11-21 22:11", "OSPool", ["morrisV1", "morrisV2"], "a92c7d4", [6],
     {"suites": ["morris-v1", "morris-v2"]}),
    (6, "Where does each planner win? (suite-v1)", "2026-11-21 23:21", "OSPool", ["suiteV1"], "2e1568a", [7, 10, 8], {"suites": ["suite-v1"]}),
    (7, "Dead end: the lane hybrid (round 3)", "2026-11-22 00:20-00:47", "local", ["local.rounds.round3"], "c86c3f1", [10], {"deadEnd": True}),
    (8, "Branch: the 2027 rules", "2026-11-22 ~01-02h", "local", [], "d213cfb", [9], {"noData": True}),
    (9, "Real world, one factor at a time (suite3)", "2026-11-22 13:41", "OSPool", ["suite3.dose", "driftFix.suite3Drift"], "57ef178", [11, 12],
     {"suites": ["suite3-v1"]}),
    (10, "Full field, turn cost, bad losses (suite2)", "2026-11-22 13:51", "OSPool", ["suite2.H", "suite2.T", "suite2.W"], "310ae44", [12],
     {"suites": ["suite2-v1"]}),
    (11, "Fix-up afternoon", "2026-11-22 16-21h", "local", ["driftFix.driftGrid"], "0d5ecb9", [12], {}),
    (12, "Everything at once, 100 seeds (suite4)", "2026-11-22 21:49", "OSPool", ["suite4.S", "suite4.ST", "suite4.Q", "suite4.Mbugged"],
     "7254ba1", [13], {"suites": ["suite4-v1"]}),
    (13, "Drift bug hunt", "2026-11-23 00:28-04:50", "local", ["driftFix"], "b6a6017", [14], {}),
    (14, "Morris rerun (suite4m-v2)", "2026-11-23 12:18", "OSPool", ["suite4m.M", "suite4m.ranking", "suite4m.score", "driftFix.problems"],
     "d4bf90b", [15], {"suites": ["suite4m-v2"]}),
    (15, "Where it stands", "2026-11-23", "-", ["sizes"], None, [], {}),
]


def chapters_block():
    out = {"id": [], "title": [], "date": [], "where": [], "commit": [], "blocks": [], "ledTo": [], "extra": []}
    for cid, title, when, where, blocks, commit, led, extra in CHAPTERS:
        out["id"].append(f"ch-{cid}"), out["title"].append(title), out["date"].append(when), out["where"].append(where)
        out["commit"].append(commit), out["blocks"].append(blocks), out["ledTo"].append([f"ch-{x}" for x in led]), out["extra"].append(extra)
    out["meta"] = {"source": "docs/showcase/CONTENT.md; OSPool dates are the first submit in the HTCondor logs (CST)",
                   "note": "suite3 and suite2 were submitted 13:41 / 13:51 CST on 2026-11-22 per the logs (CONTENT.md's "
                           "~02:50 for suite3 is the staging commit time, f396f36)"}
    return out


# ---------------------------------------------------------------- build

def build():
    t0 = time.time()
    logstats = load_module("logstats", LOGSTATS)
    enums = Enums()
    total = sum(len(result_files(s)) for s in SUITES)
    prog = Progress(total)
    print(f"streaming {total} results files from {len(SUITES)} suites", flush=True)
    data = {"sizes": {}}
    dists = {}
    tmp = tempfile.TemporaryDirectory()
    s4ids = None
    for suite, cfg in SUITES.items():
        st = collections.Counter()
        kind = cfg["kind"]
        if kind == "morris":
            agg = MorrisAgg(suite, tmp.name)
            for r in iter_rows(suite, st, prog):
                agg.add(r)
            data["morrisV1" if suite == "morris-v1" else "morrisV2"] = agg.result()
        elif kind == "suite1":
            agg = Suite1Agg()
            for r in iter_rows(suite, st, prog):
                agg.add(r)
            data["suiteV1"] = agg.result(enums)
        elif kind == "suite2":
            agg = Suite2Agg()
            for r in iter_rows(suite, st, prog):
                agg.add(r)
            data["suite2"] = agg.result(enums)
        elif kind == "suite3":
            agg = Suite3Agg()
            for r in iter_rows(suite, st, prog):
                agg.add(r)
            data["suite3"] = agg.result()
            s3 = agg
        elif kind == "suite4":
            design4 = json.load(open(os.path.join(RES, "ospool", suite, "design.json")))
            agg4, agg4merged = Suite4Agg(), Suite4Agg()
            for r in iter_rows(suite, st, prog):
                agg4.add(r)
                if r["part"] != "M":
                    agg4merged.add(r)
            s4ids = st["ids"]
            s4 = agg4.result(enums, design4, "jobs/btb-suite4-v1")
            eff = agg4.m_effects(design4)
            s4["Mbugged"] = {"problems": {k: agg4.mprob[k] for k in ("any", "walk", "noAnswer", "noPath", "other")},
                             "byMethod": {m: dict(agg4.mprobBy[m]) for m in design4["methodsM"]},
                             "effects": m_block(eff, design4, "jobs/btb-suite4-v1 part M (before the drift fixes)", agg4.nM),
                             "meta": tag(agg4.nM, "part M rows; problem classes from the problems strings", "jobs/btb-suite4-v1 part M", 150,
                                         note="shown only as 'before': 3,500+ problem runs, almost all with drift on")}
            data["suite4"] = s4
        elif kind == "suite4m":
            agg = Suite4mAgg()
            refill = collections.Counter()
            for r in iter_rows(suite, st, prog):
                agg.add(r)
                if r["part"] != "M":
                    if r["id"] in s4ids:
                        refill["dupOfV1"] += 1
                    else:
                        refill["filled"] += 1
                        agg4merged.add(r)
            merged = agg4merged.result(enums, design4, "jobs/btb-suite4-v1 + btb-suite4m-v2 refills")
            data["suite4"]["merged"] = {k: merged[k] for k in ("S", "ST", "Q")}
            data["suite4"]["merged"]["meta"] = {"refillRows": refill["filled"], "refillDupOfV1": refill["dupOfV1"],
                                               "note": "suite4m-v2 also re-ran suite4-v1's missing non-M tasks (same ids); "
                                                       "the page default is suite4-v1 only"}
            eff = agg.m_effects(design4)
            data["suite4m"] = {"M": m_block(eff, design4, "jobs/btb-suite4m-v2 part M", agg.nM)}
            data["suite4m"]["ranking"], dists["suite4mRatio"] = ranking(agg, design4)
            data["suite4m"]["score"] = score_block(agg, design4)
            data["driftFix"] = {"problems": {
                "classes": ["walk", "noAnswer", "noPath", "any"],
                "before": [data["suite4"]["Mbugged"]["problems"][k] for k in ("walk", "noAnswer", "noPath", "any")],
                "after": [agg.mprob[k] for k in ("walk", "noAnswer", "noPath", "any")],
                "afterByMethod": {m: dict(agg.mprobBy[m]) for m in design4["methodsM"]},
                "meta": tag(agg.nM, "part M rows, problem classes", "jobs/btb-suite4-v1 vs jobs/btb-suite4m-v2 part M", 150,
                            nBefore=agg4.nM, note="walk = path crosses a walk-blocking obstacle; noAnswer = no answer by 20,000 "
                                                  "ticks; noPath = declared no path but one exists (an outcome, not a bug)")}}
        elif kind == "gapfill":
            agg = GapfillAgg()
            for r in iter_rows(suite, st, prog):
                agg.add(r)
            gf = agg.result()
            dists["gapfillG24"] = {"groups": ["bous", "travel/slabs/hold=off"], "unit": "ticks", "height": 150,
                                   "values": [[r["ticks"] for r in sorted(agg.rows, key=lambda r: r["seed"])
                                               if r["density"] == "2.25%" and "G24" in r["parts"] and r["labels"]["G24"] == lb]
                                              for lb in ("bous", "travel/slabs/hold=off")],
                                   "source": "jobs/btb-gapfill-v1 G24, 2.25%, seeds 0-19"}
        # sizes
        sums = job_summaries(suite)
        work = [s["seconds"] for s in sums if not s["_smoke"]]
        ls = log_stats(suite, logstats)
        tasks = count_tasks(suite)
        uniq = len(st["ids"])
        data["sizes"][suite] = {
            "tasks": tasks, "rows": uniq, "smokeDup": st["smokeDup"], "smokeFill": st["smokeFill"], "smokeMismatch": st["smokeMismatch"],
            "skipped": sum(len(s.get("skipped", [])) for s in sums if not s["_smoke"]), "neverRan": tasks - uniq,
            "problems": st["problems"], "jobs": sum(not s["_smoke"] for s in sums), "smokeJobs": sum(s["_smoke"] for s in sums),
            "logs": ls["logs"], "workH": rnd(sum(s["seconds"] for s in sums) / 3600, 1), "usefulH": rnd(ls["usefulH"], 1),
            "sites": ls["sites"], "hosts": ls["hosts"], "submit": ls["submit"], "clusters": ls["clusters"],
            "workMedianS": rnd(statistics.median(work), 0) if work else None, "workMaxS": rnd(max(work), 0) if work else None,
            "workHist": hist(work, 60, 1080), "height": cfg["height"]}
        print(f"  {suite}: {uniq} rows of {tasks} tasks, {st['smokeDup']} smoke duplicates | {time.time() - t0:.0f}s elapsed", flush=True)
    tmp.cleanup()
    data["sizes"]["_meta"] = {"workHistBins": "60 s bins from 0; last bin = 1020 s and over; job summaries only (no smoke)",
                              "usefulH": "logstats rule: sum of final successful attempt (last input-transfer start -> terminate), all logs incl. smoke",
                              "workH": "sum of job summary seconds incl. smoke jobs", "submit": "first 'Job submitted' event in the logs (CST)",
                              "rows": "unique task ids returned (job rows, smoke rows only filling gaps)"}
    loc, ablSeeds = local_blocks(enums)
    loc["gapfill"] = gf
    data["local"] = loc
    # drift fix extras
    data["driftFix"]["driftGrid"] = drift_grid_block()
    fixFiles = sorted(f for f in os.listdir(os.path.join(RES, "local")) if f.startswith(("s4fix_", "hdeath_", "hrest_", "hcomms_")))
    data["driftFix"]["reruns"] = {f[:-6]: summarize_fix_file(f) for f in fixFiles}
    data["driftFix"]["reruns"]["meta"] = tag(None, "all rows", "results/local/{s4fix,hdeath,hrest,hcomms}_*.jsonl (see its README)", 150,
                                             note="clean = no problems and no error; over20k = ticks >= 20,000; oldProblems = the suite4-v1 problems")
    d3 = data["suite3"]["dose"]
    idx = [i for i, (f, lv) in enumerate(d3["doses"]) if f in ("drift", "baseline")]
    nd, nm = len(d3["doses"]), len(d3["methods"])
    sel = [b * nd * nm + i * nm + m for b in range(len(d3["bases"])) for i in idx for m in range(nm)]
    data["driftFix"]["suite3Drift"] = {"doses": [d3["doses"][i] for i in idx], "bases": d3["bases"], "methods": d3["methods"],
                                       "dims": ["base", "dose", "method"],
                                       **{k: [d3[k][j] for j in sel] for k in ("n", "meanTicks", "score1200", "proven", "missed", "problems")},
                                       "meta": tag(sum(d3["n"][j] for j in sel), "suite3 drift doses + baseline", "suite3.dose (subset)", 150)}
    # distributions for strip plots
    dists.update(make_dists(s3, agg4, ablSeeds))
    data["dists"] = dists
    data["chapters"] = chapters_block()
    head, dirty = git_head()
    data["meta"] = {"generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M CST"), "commit": head, "dirtyPy": dirty,
                    "builder": "docs/showcase/build_data.py", "hungTicks": HUNG, "tickSeconds": 0.35, "deadlineTicks": 1200,
                    "field": {"width": 40, "heights": [75, 150]},
                    "conventions": {"columnar": "blocks hold parallel arrays; flat arrays list their order in 'dims'",
                                    "enums": "integer fields named map/alg/density index into enums.<name>",
                                    "meta": "every block has meta {n, filter, source, height}",
                                    "rounding": "ticks 1 dp, ratios 3 dp, scores 1 dp, shares 3 dp",
                                    "suite4Default": "suite4.S/ST/Q = suite4-v1 rows only; suite4.merged adds suite4m-v2 refills",
                                    "oracle": "per-world winner by mean ticks; ties to the first method in order",
                                    "cpuHours": "sizes[suite].usefulH (logstats useful wall hours; all jobs are 1 CPU)"},
                    "totals": totals(data["sizes"])}
    data["enums"] = enums.t
    blob = encode(data)
    with open(OUT, "w") as f:
        f.write(blob)
    print(f"wrote {OUT}: {len(blob) / 1e6:.3f} MB | {time.time() - t0:.0f}s elapsed", flush=True)


def totals(sizes):
    main = [s for s in sizes if not s.startswith("_") and s != "gapfill-v1"]
    return {"mainSuites": main, "tasks": sum(sizes[s]["tasks"] for s in main), "rows": sum(sizes[s]["rows"] for s in main),
            "usefulH": rnd(sum(sizes[s]["usefulH"] for s in main), 1), "jobs": sum(sizes[s]["jobs"] for s in main),
            "withGapfill": {"tasks": sum(sizes[s]["tasks"] for s in sizes if not s.startswith("_")),
                            "rows": sum(sizes[s]["rows"] for s in sizes if not s.startswith("_")),
                            "usefulH": rnd(sum(sizes[s]["usefulH"] for s in sizes if not s.startswith("_")), 1)},
            "days": 3, "firstSubmit": min(sizes[s]["submit"] for s in sizes if not s.startswith("_")),
            "lastSubmit": max(sizes[s]["submit"] for s in sizes if not s.startswith("_"))}


def hist(xs, width, cap):
    nb = cap // width
    h = [0] * nb
    for x in xs:
        h[min(nb - 1, int(x // width))] += 1
    return h


def ranking(agg, design):
    """DECISIONS 'Ranking by ticks to proof': world x seed pairs where all 6 methods have a usable row; ratio to the
    pair's fastest; geometric mean, p90 and fastest count (ties to the first method in methodsM order)."""
    methods = design["methodsM"]
    pairs = sorted(k for k, v in agg.rank.items() if all(m in v for m in methods))
    ratios = {m: [] for m in methods}
    fastest, ties, matrix = collections.Counter(), 0, []
    for k in pairs:
        v = agg.rank[k]
        best = min(v[m] for m in methods)
        win = next(m for m in methods if v[m] == best)
        ties += sum(v[m] == best for m in methods) > 1
        fastest[win] += 1
        row = []
        for m in methods:
            ratios[m].append(v[m] / best)
            row.append(int(round(100 * v[m] / best)))
        matrix.append(row)

    def q90(xs):
        return statistics.quantiles(xs, n=10, method="inclusive")[-1]

    blk = {"methods": methods,
           "geoMean": [rnd(math.exp(statistics.mean(math.log(x) for x in ratios[m]))) for m in methods],
           "p90": [rnd(p90(ratios[m])) for m in methods], "p90Inclusive": [rnd(q90(ratios[m])) for m in methods],
           "fastest": [fastest[m] for m in methods], "ties": ties, "pairs": len(pairs),
           "meanScore1200": [rnd(mean(agg.scores[m]), 2) for m in methods],
           "meta": tag(len(pairs), "part M world x seed pairs where all 6 methods have a row with deadlines (problem rows kept, "
                                   "hung = 20,000 ticks)", "jobs/btb-suite4m-v2 part M", 150,
                       note="p90 = sorted[int(0.9 n)] (repo rule); p90Inclusive = statistics.quantiles inclusive; ties for "
                            "fastest go to the first method in methods order; dists.suite4mRatio holds ratio x 100 per pair")}
    dist = {"groups": methods, "unit": "ticks ratio to the pair's fastest x 100", "height": 150, "pairs": [list(k) for k in pairs],
            "values": [[row[i] for row in matrix] for i in range(len(methods))], "source": "jobs/btb-suite4m-v2 part M"}
    return blk, dist


def score_block(agg, design):
    methods = design["methodsM"]
    edges = [0, 1, 25, 50, 75, 100, 125, 150, 200, 250, 400]
    blk = {"methods": methods, "zeroShare": [], "mean": [], "n": [], "histEdges": edges, "hist": []}
    for m in methods:
        s = agg.scores[m]
        blk["zeroShare"].append(rnd(mean(x == 0 for x in s)))
        blk["mean"].append(rnd(mean(s), 2))
        blk["n"].append(len(s))
        h = [0] * (len(edges) - 1)
        for x in s:
            for i in range(len(edges) - 1):
                if edges[i] <= x < edges[i + 1] or (i == len(edges) - 2 and x >= edges[-2]):
                    h[i] += 1
                    break
        blk["hist"].append(h)
    blk["meta"] = tag(sum(blk["n"]), "part M rows with deadlines", "jobs/btb-suite4m-v2 part M", 150,
                      note="score = IARC score of the 1200-tick answer; hist bins [edges[i], edges[i+1]), first bin = exactly 0")
    return blk


def make_dists(s3, agg4, ablSeeds):
    out = {}
    levels = ["baseline", "p3", "p5", "p10", "p20"]
    groups, values = [], []
    for base in suite3.BASES:
        for lv in levels:
            f, l = ("baseline", "-") if lv == "baseline" else ("comms", lv)
            for m in suite3.METHODS:
                groups.append([base, lv, m])
                values.append([t for _, t in sorted(s3.ticks.get((base, f, l, m), []))])
    out["suite3Comms"] = {"groups": groups, "groupDims": ["base", "comms", "method"], "unit": "ticks to proof (hung = 20,000)",
                          "height": 150, "values": values, "source": "jobs/btb-suite3-v1 comms doses + baseline, seeds 8000-8019"}
    groups, values = [], []
    for cfg in ((1, 0), (1, 12), (8, 12)):
        for lv in suite4.COMMS_LEVELS:
            for sensor in ("cheap", "2pass"):
                k = ("inflate", cfg[0], cfg[1], sensor, lv)
                groups.append([f"Q{cfg[0]}F{cfg[1]}", lv, sensor])
                values.append([rnd(sc, 1) for _, sc in sorted(agg4.qseeds.get(k, []))])
    out["suite4Q"] = {"groups": groups, "groupDims": ["config", "comms", "sensor"], "unit": "IARC score at 1200 ticks",
                      "height": 150, "values": values, "source": "jobs/btb-suite4-v1 part Q, inflate, seeds 3000-3019"}
    variants = ["artifact", "-passesNeeded", "perfect"]
    groups, values = [], []
    for v in variants:
        for ai, name in ((0, "bous"), (2, "inflate (EXPLORE all)")):
            for rate in ("0.0225", "0.05"):
                groups.append([v, name, "2.25%" if rate == "0.0225" else "5%"])
                values.append(ablSeeds[(v, ai, rate)])
    out["ablation"] = {"groups": groups, "groupDims": ["variant", "alg", "density"], "unit": "ticks", "height": 75, "values": values,
                       "source": "results/local/ablate.json, seeds 0-9"}
    d = json.load(open(os.path.join(RES, "rounds", "round2.json")))
    g = collections.defaultdict(list)
    for r in d["runs"]:
        if r["map"] == "uni 2.25%" and "width" in r:
            g[(r["alg"], r["sensing"])].append((r["seed"], r["ticks"]))
    keys = sorted(g)
    out["round2"] = {"groups": [list(k) for k in keys], "groupDims": ["alg", "sensing"], "unit": "ticks", "height": 75,
                     "values": [[t for _, t in sorted(g[k])] for k in keys], "source": "results/rounds/round2.json, map uni 2.25%"}
    return out


def encode(data):
    def clean(x):
        if isinstance(x, float):
            return None if (math.isnan(x) or math.isinf(x)) else x
        if isinstance(x, dict):
            return {str(k): clean(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return [clean(v) for v in x]
        if isinstance(x, set):
            return sorted(x)
        return x
    blob = json.dumps(clean(data), separators=(",", ":"), allow_nan=False)
    assert len(blob) < MAX_BYTES, f"data.json is {len(blob)} bytes, over {MAX_BYTES}"
    return blob


# ---------------------------------------------------------------- checks and diff report

def get(d, path):
    for p in path.split("."):
        d = d[p]
    return d


def checks(D):
    """(name, expected, got, tolerance) -> PASS within tol."""
    res = []

    def within(exp, got, tol):
        if isinstance(exp, (list, tuple)):
            tols = tol if isinstance(tol, (list, tuple)) else [tol] * len(exp)
            return len(exp) == len(got) and all(g is not None and abs(e - g) <= t for e, g, t in zip(exp, got, tols))
        return got is not None and abs(exp - got) <= tol

    def add(name, exp, got, tol=0.0005, drift=None, why=None):
        """PASS within the printed precision; DRIFT within the drift tolerance (explained, e.g. a partial pull); else FAIL."""
        status = "PASS" if within(exp, got, tol) else ("DRIFT" if drift is not None and within(exp, got, drift) else "FAIL")
        res.append((name, exp, got, status, why if status == "DRIFT" else None))

    def msum(blk, m):
        i = blk["methods"].index(m)
        s = blk["summary"]
        return [s["meanRatio"][i], s["worstRatio"][i], s["wins"][i]]

    H = D["suite2"]["H"]
    for m, e in (("inflate", (1.127, 2.39, 39)), ("prunesweep", (1.402, 2.55, 15)), ("bous", (2.166, 5.46, 0))):
        add(f"suite2 H {m} mean/worst/wins", list(e), msum(H, m), 0.0051)
    add("suite2 H static switch mean/worst", [1.057, 1.40], [H["summary"]["switch"]["mean"], H["summary"]["switch"]["worst"]], 0.0051)
    add("suite4 S inflate mean/worst/wins", [1.130, 2.44, 38], msum(D["suite4"]["S"], "inflate"), 0.0051, 0.011,
        "published from 67,753 of today's 67,789 suite4-v1 rows")
    add("suite4 ST prunesweep mean/worst/wins", [1.224, 2.19, 25], msum(D["suite4"]["ST"], "prunesweep"), 0.0051)
    Q = D["suite4"]["Q"]

    def qrow(q, f, sensor="cheap", alg="inflate"):
        out = []
        for lv in Q["comms"]:
            i = ((((Q["alg"].index(alg) * len(Q["QUEUE"]) + Q["QUEUE"].index(q)) * len(Q["FALLBACK"]) + Q["FALLBACK"].index(f))
                  * len(Q["sensor"]) + Q["sensor"].index(sensor)) * len(Q["comms"]) + Q["comms"].index(lv))
            out.append(Q["score1200"][i])
        return out
    add("suite4 Q inflate cheap Q1F0", [181, 111, 56, 10, 0], qrow(1, 0), 0.5)
    add("suite4 Q inflate cheap Q1F12", [184, 166, 151, 145, 96], qrow(1, 12), 0.5)
    add("suite4 Q inflate cheap Q8F12", [161, 159, 151, 141, 112], qrow(8, 12), 0.5)
    d3 = D["suite3"]["dose"]

    def s3(base, f, lv, m, key):
        i = (d3["bases"].index(base) * len(d3["doses"]) + d3["doses"].index([f, lv])) * len(d3["methods"]) + d3["methods"].index(m)
        return d3[key][i]
    add("suite3 cheap baseline bous ticks/score", [475, 214], [s3("cheap", "baseline", "-", "bous", "meanTicks"),
                                                              s3("cheap", "baseline", "-", "bous", "score1200")], 0.5)
    add("suite3 cheap comms p10 score inflate/prunesweep", [14, 162], [s3("cheap", "comms", "p10", "inflate", "score1200"),
                                                                     s3("cheap", "comms", "p10", "prunesweep", "score1200")], 0.5)
    rk = D["suite4m"]["ranking"]
    for m, e in (("cuthunt", (1.48, 2.21, 383)), ("prunesweep", (1.74, 3.82, 524))):
        i = rk["methods"].index(m)
        add(f"suite4m ranking {m} geo/p90/fastest", list(e), [rk["geoMean"][i], rk["p90"][i], rk["fastest"][i]], 0.0051,
            [0.0051, 0.025, 10], "published from 17,025 rows (2,760 complete world x seed pairs); the full pull has 17,065 "
                                 f"rows ({rk['pairs']} pairs)")
    M = D["suite4m"]["M"]

    def mult(m, f):
        return M["tickMultAbs"][M["methods"].index(m)][M["factors"].index(f)]
    add("suite4m tick multiplier inflate comms", 1.83, mult("inflate", "comms"), 0.0051, 0.011,
        "published from 17,025 of 17,065 suite4m-v2 rows")
    add("suite4m tick multiplier bous edge", 3.08, mult("bous", "edge"), 0.0051)
    add("suite4m tick multiplier prunesweep edge", 3.30, mult("prunesweep", "edge"), 0.0051)
    pr = D["driftFix"]["problems"]
    add("M problems walk before/after", [595, 2], [pr["before"][0], pr["after"][0]], 0)
    add("M problems no answer before/after", [989, 218], [pr["before"][1], pr["after"][1]], 0, 2,
        "both suites now fully pulled (suite4-v1 67,789 rows, suite4m-v2 17,065); DECISIONS has 1,007 and ~990 for 'before'")
    mv = D["morrisV1"]
    add("morris-v1 log bous passesNeeded mu*", 1.224, mv["muStar"][mv["outputs"].index("log bous")][mv["factors"].index("passesNeeded")], 0.0005)
    A = D["suiteV1"]["A"]
    w = {m: A["wins"][A["methods"].index(m)] for m in A["methods"]}
    add("suite-v1 A wins prunesweep/inflate/cuthunt/(sweepband+bous)", [109, 57, 41, 9],
        [w["prunesweep"], w["inflate"], w["cuthunt"], w["sweepband"] + w["bous"]], 0, 1,
        f"{A['ties']} worlds are exact bous = sweepband ties (1 pass: identical runs), now given to bous by the tie rule "
        f"(bous {w['bous']}, sweepband {w['sweepband']}); the old study split them by row order (5 / 4). One world moved "
        "from prunesweep to inflate with the complete pull (30,576 rows vs 30,500) and smoke rows no longer double-counted")
    ab = D["local"]["ablation"]

    def abl(v, ai, di):
        return ab["mean"][(ab["variants"].index(v) * 4 + ai) * 2 + di]
    add("ablation -passesNeeded 2.25% bous vs inflate (EXPLORE all)", [442, 549], [abl("-passesNeeded", 0, 0), abl("-passesNeeded", 2, 0)], 0.5)
    add("ablation alg labelling: perfect cols 0=1 and 2=3 (bous/sweepband, EXPLORE all/one)", [0, 0],
        [abl("perfect", 0, 0) - abl("perfect", 1, 0), abl("perfect", 2, 0) - abl("perfect", 3, 0)], 0)
    G = D["local"]["gapfill"]["G24"]
    t = G["today"]["2.25%"]
    add("gapfill G24 2.25% bous / travel/slabs/hold=off", [463, 737],
        [t["mean"][G["label"].index("bous")], t["mean"][G["label"].index("travel/slabs/hold=off")]], 0.5)
    fb = D["local"]["firstBench"]["b_t0"]
    add("first bench b_t0 2.25% bous/inflate ticks", [511, 830], [fb["ticksAvg"][fb["alg"].index("bous")], fb["ticksAvg"][fb["alg"].index("inflate")]], 0)
    return res


# published numbers from the old summary files, parsed here so the diff covers whole tables
def parse_contest(path, header_rx):
    out, part = {}, None
    for line in open(path):
        m = re.match(header_rx, line)
        if m:
            part = m[1]
            continue
        m = re.match(r"^\s+(\S+)\s+([\d.]+) / ([\d.]+)\s+wins (\d+)", line)
        if m and part:
            out[(part, m[1])] = (float(m[2]), float(m[3]), int(m[4]))
    return out


def parse_q(path):
    out, cur = {}, None
    for line in open(path):
        m = re.match(r"^\s+(inflate|cuthunt) / (cheap|2pass):", line)
        if m:
            cur = (m[1], m[2])
            continue
        m = re.match(r"^\s+Q(\d+)F(\d+)\s+(.*)$", line)
        if m and cur:
            vals = m[3].split()
            for lv, v in zip(suite4.COMMS_LEVELS, vals):
                if v != "-":
                    out[(cur[0], int(m[1]), int(m[2]), cur[1], lv)] = float(v)
        elif not line.strip() or line.startswith("=="):
            cur = None if line.startswith("== S") else cur
    return out


def parse_suite3(path):
    out, base = {}, None
    for line in open(path):
        m = re.match(r"^== base (\S+):", line)
        if m:
            base = m[1]
            continue
        m = re.match(r"^  (\S+)\s+(\S+)\s+(bous.*)$", line)
        if m and base:
            cells = re.findall(r"(\w{4,5})\s+(\d+) \|\s+(\d+) \((\d+)%\) (\d+)", m[3])
            for name, t, s, p, miss in cells:
                meth = {"bous": "bous", "infla": "inflate", "cuthu": "cuthunt", "prune": "prunesweep"}[name]
                out[(base, m[1], m[2], meth)] = (float(t), float(s), float(p) / 100, int(miss))
    return out


def parse_morris(path):
    out, key = {}, None
    for line in open(path):
        m = re.match(r"^== (.+?): mu\*", line)
        if m:
            key = m[1]
            continue
        m = re.match(r"^\s+(\S+)\s+mu\*\s+([\d.]+)\s+mu ([+-][\d.]+)\s+sigma\s+([\d.]+)\s+n (\d+)", line)
        if m and key:
            out[(key, m[1])] = (float(m[2]), float(m[3]), float(m[4]), int(m[5]))
    return out


def parse_suite4m_m(path):
    ticks, score, meth = {}, {}, None
    for line in open(path):
        m = re.match(r"^== M: (\S+): ticks", line)
        if m:
            meth = m[1]
            continue
        m = re.match(r"^== M: (\S+): IARC", line)
        if m:
            meth = m[1]
            continue
        for f, a, o in re.findall(r"(\w+) ([\d.]+)/([\d.]+)", line) if line.startswith("  ") and "mu*" not in line else []:
            ticks[(meth, f)] = (float(a), float(o))
        m = re.match(r"^\s+(\w+)\s+mu\*\s+([\d.]+)\s+mu\s+([+-][\d.]+)\s+n (\d+)", line)
        if m and meth:
            score[(meth, m[1])] = (float(m[2]), float(m[3]), int(m[4]))
    return ticks, score


def parse_suite1(path):
    cells, wins = {}, None
    for line in open(path):
        m = re.match(r"^\s+(\d)p (\d)s (\d)d (\w+)\s+sight(\d)\s+(.*)->\s+(\w+)", line)
        if m:
            vals = dict((k, float(v)) for k, v in re.findall(r"(\w{6}|bous)\s+(\d+)", m[6]))
            cells[(int(m[1]), int(m[2]), int(m[3]), m[4], int(m[5]))] = (vals, m[7])
        if line.startswith("wins:"):
            wins = eval(line.split(":", 1)[1])  # a dict literal printed by suite.study
    return cells, wins


def diff_report(D):
    """Rows: (table, key, published, recomputed, |diff|, note). Only differences beyond the printed precision."""
    A = os.path.join(RES, "ospool", "analysis")
    rows, compared = [], collections.Counter()

    def cmp(table, key, old, new, tol, src):
        compared[table] += 1
        if new is None or abs(old - new) > tol:
            rows.append((table, key, old, new, None if new is None else round(new - old, 4), src))

    # suite2
    pub = parse_contest(os.path.join(A, "suite2-v1.txt"), r"^== part (\w+):")
    for (part, m), (mr, wr, w) in pub.items():
        blk = D["suite2"][part]
        i = blk["methods"].index(m)
        s = blk["summary"]
        cmp("suite2 mean ratio", f"{part} {m}", mr, s["meanRatio"][i], 0.0005, "AN/suite2-v1")
        cmp("suite2 worst ratio", f"{part} {m}", wr, s["worstRatio"][i], 0.005, "AN/suite2-v1")
        cmp("suite2 wins", f"{part} {m}", w, s["wins"][i], 0, "AN/suite2-v1")
    # suite4 S/ST and Q
    pub = parse_contest(os.path.join(A, "suite4-v1.txt"), r"^== (S|ST):")
    for (part, m), (mr, wr, w) in pub.items():
        blk = D["suite4"][part]
        i = blk["methods"].index(m)
        s = blk["summary"]
        cmp("suite4 mean ratio", f"{part} {m}", mr, s["meanRatio"][i], 0.0005, "AN/suite4-v1")
        cmp("suite4 worst ratio", f"{part} {m}", wr, s["worstRatio"][i], 0.005, "AN/suite4-v1")
        cmp("suite4 wins", f"{part} {m}", w, s["wins"][i], 0, "AN/suite4-v1")
    Q = D["suite4"]["Q"]
    qi = {k: j for j, k in enumerate(itertools.product(Q["alg"], Q["QUEUE"], Q["FALLBACK"], Q["sensor"], Q["comms"]))}
    for k, v in parse_q(os.path.join(A, "suite4-v1.txt")).items():
        cmp("suite4 Q score1200", "{} Q{}F{} {} {}".format(*k), v, Q["score1200"][qi[k]], 0.5, "AN/suite4-v1")
    # suite3
    d3 = D["suite3"]["dose"]
    for (base, f, lv, m), (t, s, p, miss) in parse_suite3(os.path.join(A, "suite3-v1.txt")).items():
        if [f, lv] not in d3["doses"]:
            continue
        i = (d3["bases"].index(base) * len(d3["doses"]) + d3["doses"].index([f, lv])) * len(d3["methods"]) + d3["methods"].index(m)
        key = f"{base} {f} {lv} {m}"
        cmp("suite3 mean ticks", key, t, d3["meanTicks"][i], 0.5, "AN/suite3-v1")
        cmp("suite3 score1200", key, s, d3["score1200"][i], 0.5, "AN/suite3-v1")
        cmp("suite3 proven share", key, p, d3["proven"][i], 0.005, "AN/suite3-v1")
        cmp("suite3 missed mines", key, miss, d3["missed"][i], 0, "AN/suite3-v1")
    # suite-v1 A
    cells, wins = parse_suite1(os.path.join(A, "suite-v1.txt"))
    SA = D["suiteV1"]["A"]
    enum_map = D["enums"]["map"]
    idx = {(SA["passes"][j], SA["scan"][j], SA["drones"][j], enum_map[SA["map"][j]], SA["sight"][j]): j for j in range(len(SA["passes"]))}
    for k, (vals, win) in cells.items():
        j = idx.get(k)
        for short, v in vals.items():
            m = next(mm for mm in SA["methods"] if mm.startswith(short[:6]))
            cmp("suite-v1 A mean ticks", f"{k} {m}", v, SA["mean"][j][SA["methods"].index(m)], 0.5, "AN/suite-v1")
        compared["suite-v1 A winner"] += 1
        if SA["methods"][SA["winner"][j]] != win:
            rows.append(("suite-v1 A winner", str(k), win, SA["methods"][SA["winner"][j]], None, "AN/suite-v1"))
    for m, w in (wins or {}).items():
        cmp("suite-v1 A wins", m, w, SA["wins"][SA["methods"].index(m)], 0, "AN/suite-v1")
    # morris
    for name, key in (("morris-v1", "morrisV1"), ("morris-v2", "morrisV2")):
        mv = D[key]
        for (out, fac), (ms, mu, sg, n) in parse_morris(os.path.join(A, f"{name}.txt")).items():
            if out not in mv["outputs"] or fac not in mv["factors"]:
                continue
            o, f = mv["outputs"].index(out), mv["factors"].index(fac)
            cmp(f"{name} mu*", f"{out} | {fac}", ms, mv["muStar"][o][f], 0.0005, f"AN/{name}")
            cmp(f"{name} n", f"{out} | {fac}", n, mv["n"][o][f], 0, f"AN/{name}")
    # suite4m M
    ticks, score = parse_suite4m_m(os.path.join(A, "suite4m-v2.txt"))
    M = D["suite4m"]["M"]
    for (m, f), (a, o) in ticks.items():
        if m in M["methods"] and f in M["factors"]:
            i, j = M["methods"].index(m), M["factors"].index(f)
            cmp("suite4m tick mult |effect|", f"{m} {f}", a, M["tickMultAbs"][i][j], 0.005, "AN/suite4m-v2")
            cmp("suite4m tick mult oriented", f"{m} {f}", o, M["tickMultOriented"][i][j], 0.005, "AN/suite4m-v2")
    for (m, f), (ms, mu, n) in score.items():
        if m in M["methods"] and f in M["factors"]:
            i, j = M["methods"].index(m), M["factors"].index(f)
            cmp("suite4m score mu*", f"{m} {f}", ms, M["scoreMuStar"][i][j], 0.05, "AN/suite4m-v2")
            cmp("suite4m score mu", f"{m} {f}", mu, M["scoreMu"][i][j], 0.05, "AN/suite4m-v2")
    # suite4-v1 M (bugged) score mu* only (the old study did not orient mu)
    _, score = parse_suite4m_m(os.path.join(A, "suite4-v1.txt"))
    MB = D["suite4"]["Mbugged"]["effects"]
    for (m, f), (ms, mu, n) in score.items():
        if m in MB["methods"] and f in MB["factors"]:
            cmp("suite4-v1 M score mu*", f"{m} {f}", ms, MB["scoreMuStar"][MB["methods"].index(m)][MB["factors"].index(f)], 0.05, "AN/suite4-v1")
    # DECISIONS.md numbers
    rk, H, T, W = D["suite4m"]["ranking"], D["suite2"]["H"], D["suite2"]["T"], D["suite2"]["W"]
    dec = [("static switch mean", 1.06, H["summary"]["switch"]["mean"], 0.005), ("static switch worst", 1.40, H["summary"]["switch"]["worst"], 0.005),
           ("oracle mean (H)", 1.04, H["summary"]["oracle"]["mean"], 0.005), ("oracle worst (H)", 1.22, H["summary"]["oracle"]["worst"], 0.005),
           ("T score1200 prunesweep", 71, T["summary"]["meanScore1200"][T["methods"].index("prunesweep")], 0.5),
           ("T score1200 inflate", 48, T["summary"]["meanScore1200"][T["methods"].index("inflate")], 0.5),
           ("W worst prunesweep", 1.76, W["summary"]["worstRatio"][W["methods"].index("prunesweep")], 0.005),
           ("ranking pairs", 2760, rk["pairs"], 0)]
    for m, (g, p, f) in {"inflate-q": (1.36, 2.14, 831), "cuthunt": (1.48, 2.21, 383), "inflate": (1.52, 2.61, 625),
                         "cuthunt-q": (1.54, 2.40, 291), "prunesweep": (1.74, 3.82, 524), "bous": (2.70, 5.56, 106)}.items():
        i = rk["methods"].index(m)
        dec += [(f"ranking {m} geo-mean", g, rk["geoMean"][i], 0.005), (f"ranking {m} p90", p, rk["p90"][i], 0.005),
                (f"ranking {m} fastest", f, rk["fastest"][i], 0)]
    for m, v in (("prunesweep", 8.5), ("inflate-q", 8.3)):
        dec.append((f"suite4m score1200 {m}", v, rk["meanScore1200"][rk["methods"].index(m)], 0.05))
    pr = D["driftFix"]["problems"]
    dec += [("suite4-v1 M problem runs", 3501, pr["before"][3], 0), ("suite4-v1 M walk crossings", 595, pr["before"][0], 0),
            ("suite4-v1 M no answer (DEC '1,007' / '~990')", 1007, pr["before"][1], 0), ("suite4-v1 M declared no path", 1917, pr["before"][2], 0),
            ("suite4m-v2 no answer", 218, pr["after"][1], 0), ("suite4m-v2 declared no path", 1959, pr["after"][2], 0),
            ("suite4m-v2 walk crossings", 2, pr["after"][0], 0)]
    sz = D["sizes"]
    dec += [("suite4-v1 rows back (DEC 67,753)", 67753, sz["suite4-v1"]["rows"], 0), ("suite4m-v2 rows back (DEC 17,025)", 17025, sz["suite4m-v2"]["rows"], 0),
            ("suite2-v1 rows (DEC 19,118)", 19118, sz["suite2-v1"]["rows"], 0), ("suite3-v1 rows (DEC 8,282)", 8282, sz["suite3-v1"]["rows"], 0)]
    for name, h in (("morris-v1", 20.7), ("morris-v2", 35.2), ("suite-v1", 26.6), ("suite2-v1", 36.2), ("suite3-v1", 20.0),
                    ("suite4-v1", 199.3), ("suite4m-v2", 93.7), ("gapfill-v1", 2.6)):
        dec.append((f"{name} useful wall h (RF)", h, sz[name]["usefulH"], 0.05))
    for label, old, new, tol in dec:
        cmp("DECISIONS/RF", label, old, new, tol, "DEC/RF")
    return rows, compared


def run_checks():
    D = json.load(open(OUT))
    res = checks(D)
    lines = [f"Showcase data checks ({D['meta']['generated']}, data.json from commit {D['meta']['commit']})", ""]
    cnt = collections.Counter(st for *_, st, _ in res)
    for name, exp, got, st, why in res:
        lines.append(f"{st:5}  {name}: expected {exp}, got {got}" + (f"\n       why: {why}" if why else ""))
    lines.append(f"\n{cnt['PASS']} PASS, {cnt['DRIFT']} DRIFT (explained, within the drift tolerance), {cnt['FAIL']} FAIL of {len(res)}")
    rows, compared = diff_report(D)
    lines.append("\n== Diff vs published numbers (only values that differ beyond the printed precision)")
    lines.append("Published = results/ospool/analysis/*.txt (AN), DECISIONS.md (DEC), runFindings (RF). Recomputed = data.json.")
    lines.append(f"compared {sum(compared.values())} values in {len(compared)} tables; {len(rows)} differ")
    for t in sorted(compared):
        nd = sum(r[0] == t for r in rows)
        lines.append(f"  {t:32} compared {compared[t]:5}  differ {nd:5}")
    lines.append("")
    lines.append(f"{'table':32} {'key':52} {'published':>10} {'recomputed':>11} {'diff':>9}  source")
    for t, k, old, new, d, src in sorted(rows, key=lambda r: (r[0], -abs(r[4] or 0) / (abs(r[2]) + 1e-9) if isinstance(r[2], (int, float)) else 0)):
        lines.append(f"{t:32} {str(k)[:52]:52} {str(old):>10} {str(new):>11} {str(d):>9}  {src}")
    sz = D["sizes"]
    lines.append("\n== Why numbers move: rows per suite (published analyses ran on the pull of the day)")
    for s in SUITES:
        z = sz[s]
        lines.append(f"  {s:11} tasks {z['tasks']:6}  rows {z['rows']:6}  never ran {z['neverRan']:4}  smoke duplicates {z['smokeDup']:4} "
                     f"(mismatched ticks {z['smokeMismatch']})  problems {z['problems']:5}")
    txt = "\n".join(lines) + "\n"
    open(REPORT, "w").write(txt)
    print(txt)
    return cnt["FAIL"] == 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="spot checks + diff report on the existing data.json")
    ap.add_argument("--build", action="store_true", help="with --check: rebuild first")
    a = ap.parse_args()
    if not a.check or a.build:
        build()
    if a.check:
        sys.exit(0 if run_checks() else 1)
