# Build spec: shared contracts between the four builders

Read PLAN.md (decisions, page structure, visual system, chart list) and CONTENT.md (chapters, numbers, glossary) first.

## File layout and ownership (each builder touches only its own files)
```
docs/showcase/
  build_data.py        [DATA]    raw rows -> data.json, --check, diff report
  data.json            [DATA]    generated
  check_report.txt     [DATA]    generated: spot checks + diffs vs old summaries
  record_replays.py    [REPLAY]  sim traces -> replays.json
  replays.json         [REPLAY]  generated
  template.html        [SHELL]   page skeleton, CSS tokens, all chapter text, chart containers, script slots
  js/core.js           [SHELL]   data loading, theme, shared D3 helpers (axes, log axis, legend, tooltip, direct labels, heatmap, dumbbell, "Show numbers" tables), nav rail
  js/charts_early.js   [SHELL]   charts for Ch 0-8 + hero timeline + story graph
  js/charts_late.js    [LATE]    charts for Ch 9-15 + OSPool sidebar
  js/player.js         [LATE]    replay player + concept animations C1-C3
  build.py             [SHELL]   inlines data.json, replays.json and js/*.js into template.html -> docs/test-history.html
```
Commit only your own files (`git add <paths>`, never `git add -A`). Conventional commits, no Co-Authored-By / "Generated with" lines, no push.

## Template slots (SHELL defines, everyone uses)
- `<script id="data" type="application/json">__DATA__</script>`, `<script id="replays" type="application/json">__REPLAYS__</script>`
- `<script>__JS_CORE__</script>`, `__JS_EARLY__`, `__JS_LATE__`, `__JS_PLAYER__` in that order.
- Each chapter: `<section id="ch-N" class="chapter">` with chart containers `<div class="chart" id="chart-<name>"></div>` and replay containers `<div class="replay" id="replay-<id>"></div>`. SHELL creates every container listed in PLAN.md's chart table; LATE renders into the Ch 9-15 ones.
- `core.js` exposes `window.BTB = { data, replays, colors(method), fmt, ui: {heatmap, dumbbell, logAxis, legend, tooltip, numbersTable, directLabels, toggle, slider} }`. LATE codes against these; if a helper is missing, LATE writes it locally and tells SHELL in its report.

## data.json (DATA writes; keys others can rely on)
Columnar, rounded, with `enums` and per-block `{n, filter, source, height}`.
- `meta`, `enums`, `sizes[suite]` (tasks, rows, smokeDup, skipped, neverRan, problems, jobs, workH, usefulH, sites, hosts, submit, workHist)
- `local.firstBench` (b_t0/b_t2), `local.grid361`, `local.gapfill` (G24/SW/MH: today + original), `local.ablation`, `local.rounds` (per round, map, alg, sensing: n, mean, p90, bestShare, blind, wasted)
- `morrisV1`, `morrisV2` (per output x factor: muStar, mu, sigma, n, mult)
- `suiteV1.A` (216 cells x 5 methods: mean ticks, winner; win counts), `suiteV1.B`, `suiteV1.C`
- `suite2.H`, `suite2.T`, `suite2.W` (54 worlds x 4 methods: mean ticks, ratio to best, winner; summary mean/worst/wins; hybrid and oracle)
- `suite3.dose` (doses x bases x methods: n, meanTicks, score1200, proven, missed, problems)
- `suite4.S`, `suite4.ST` (as suite2), `suite4.Q` (alg x QUEUE x FALLBACK x sensor x comms: score1200, ticks, proven, n), `suite4.Mbugged` (problem counts)
- `suite4m.M` (method x factor: tickMultAbs, tickMultOriented, scoreMuStar, scoreMu, n), `suite4m.ranking` (per method: geoMean, p90, fastest; plus ratio matrix int x100), `suite4m.score` (zero share, histogram)
- `driftFix` (M problems before/after: walk, noAnswer, noPath; drift_grid cells; suite3 drift rows)
- `dists` (strip-plot samples), `chapters` (id, date, commit, blocks, ledTo)
Until data.json exists, SHELL/LATE may stub with a tiny fake object matching these keys, but must remove stubs before finishing.

## replays.json (REPLAY writes)
`{version, commit, dirty, generated, replays:[{id, title, findings, field:{w,h}, seedPick:{candidates:[{seed, metrics}], chosen}, worldMines (base64 bitset), optimal, tracks:[{label, alg, settings, simArgs, ticks, finished, result, trueWidth, diagnostics, layers, data (base64 gzip)}]}], concept:{mineMap, pathsByK, maxWidth4, maxWidth8}}`.
Track `data` decoded (gzip -> bytes), little-endian sections each prefixed by uint32 length:
1. `pos`: Uint8[T+1][4][3] = x, y, flags (bit0 scanning, bit1 paused, bit2 dead, bit3 hovering, bit4 turning).
2. `cells`: per tick: varint count, then (varint delta of sorted cell index y*w+x, uint8 code) pairs. code bits: 0-1 looks (clipped 0-3), bit2 isMine (known), bit3 searched.
3. optional layers in the same format, named in `layers`: `planner` (comms planner copy), `evidence` (0-15 belief progress), `work` (prunesweep relevance), `truePos` (Uint8[T+1][4][2], drift only).
4. `path`: events (varint tick, uint8 k, uint8 declared, uint8 sx, uint8 sy, varint len, packed 2-bit directions 0=+x 1=-x 2=+y 3=-y).
5. `scalars`: Uint8[T+1][n] with names in `scalars` (U, L, Kopt, Lexp).
Replays: R1 (bous vs inflate, 1-pass and 2-pass), R2 (inflate vs queued Inflate Q1F12, comms period 10 / loss 0.3 / latency 3), R3 (prunesweep vs inflate, hitEdge 0.6 + belief), R4 (prunesweep, rtk drift 1.0 belief steer, with/without margin 1; seed where unfixed path is unsafe, caption "unsafe in N of 10"), R5 optional (prunesweep work mask). 40x150, 4 drones, BEST_SETTINGS unless stated.

## Visual system (all builders)
See PLAN.md "Visual system". Planner colours are CSS tokens `--bous --sweepband --inflate --cuthunt --prunesweep` (queued variants reuse parent hue, hollow markers / dashed). Sequential = d3.interpolatePlasma (t 0-0.88 light, 0.15-1 dark). D3 7.9.0 from `https://cdnjs.cloudflare.com/ajax/libs/d3/7.9.0/d3.min.js`, no other chart library. Fonts: Outfit, Inter, JetBrains Mono (Google Fonts).
Artifact rules: one self-contained file; scripts only from cdnjs / jsdelivr / unpkg pinned versions; colour tokens on :root, redefined under `@media (prefers-color-scheme: dark)` guarded by `:root:not([data-theme="light"])` and again under `:root[data-theme="dark"]`; explicit body background; works at 375 px with 16 px gutters and no horizontal scroll; `<title>` 2-4 words ("Testing History"); total under 16 MB.

## Writing rules (all page text)
Concise. Plain verbs ("is", not "serves as"). Specific, checkable numbers from data.json only, never invented. Vary sentence length. Few dashes (commas or periods instead). No "delve / testament / landscape / realm / moreover / furthermore". Explain each technical term once in plain words (glossary hover on first use). Few acronyms, each spelled out once. Headings phrase the question the chapter answers. Every chart title states its result ("Inflate collapses when reports come every 10 ticks"), not its axes.
