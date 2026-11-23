# Test-history page: build plan

One self-contained HTML page that tells the story of every BetterThanBous test, from the original Claude Artifact sim to the latest Morris rerun.
It is saved as `docs/test-history.html` and published as a private claude.ai Artifact.
Merged from four planning reports (story, visual design, data, replays), 2026-11-23.

## Decisions
| Decision | Choice | Who |
|---|---|---|
| Where the page lives | One self-contained HTML in `docs/`, also a private Artifact | user |
| Scratch-only data | Copied to `results/local/` (commit a594205) | user |
| Numbers that differ from old summaries | Recompute everything from deduplicated raw rows; the build writes a diff report; DECISIONS.md gets a correction note | user |
| Replay field size | 40 x 150 everywhere (the real field) | default |
| Drift replay seed | A seed where the unfixed path is unsafe, captioned "unsafe in N of 10 seeds" | default |
| Queued Inflate in replays | QUEUE 1, FALLBACK 12 (part Q's best) | default |
| Times | CST throughout | default |
| CPU-hours | "Useful wall hours" from logstats (all jobs are 1 CPU) | default |
| suite4 S/ST/Q | suite4-v1 rows only (exact match to the record); suite4m-v2 refills available behind a flag | default |

## Files
```
docs/showcase/
  build_data.py      raw results -> data.json (~0.75 MB), with --check spot checks and a diff report
  record_replays.py  real sim traces -> data/replays.json (~0.3-0.6 MB), read-only recorder
  template.html      page source with __DATA__ and __REPLAYS__ placeholders
  build.py           inlines both blobs -> docs/test-history.html (fails over 16 MB)
```
A full rebuild takes about 10 s for data (streams every OSPool results file once, peak 0.6 GB) plus a few minutes for the replays. New suites need a registry entry in `build_data.py`.

## Page structure
- **Hero.** The name, one sentence of thesis ("No planner wins everywhere: queued Inflate holds up best when everything goes wrong"), and a timeline of suite sizes. The timeline is also the navigation: one column per test on a real time axis, height = runs, each linking to its chapter. Three figures underneath: about 185k OSPool runs, about 432 CPU-hours, 3 days.
- **Chapters** in date order, grouped into four parts, then an epilogue:
  1. *Local rounds:* the Artifact start (Ch 0), the simple sim (Ch 1), tuning Inflate (Ch 2), the confounder (Ch 3), rounds 1-2 and new planners (Ch 4).
  2. *Screening:* Morris v1 and v2 (Ch 5).
  3. *Mapping winners:* suite-v1 (Ch 6), the lane hybrid dead end (Ch 7), suite2 (Ch 10).
  4. *Real world:* the 2027 rules (Ch 8), suite3 (Ch 9), the fix-up afternoon (Ch 11), suite4 (Ch 12), the drift bug hunt (Ch 13), the Morris rerun (Ch 14).
  - *Epilogue (Ch 15):* the current pick, what's open, and the compute used.
- **Chapter template:** mono eyebrow (date, local or OSPool, runs), the question as the heading, 2-3 sentences, chart cards, a "What we learned" callout, and a "Next question" link into the next chapter.
- **Story graph** near the top: tests as nodes, "finding prompted test" as edges, dead ends greyed, bug fixes as small side nodes.
- **"Current pick" strip:** bous, then Inflate for 2+ passes, then prunesweep/Inflate by cell cost, then prunesweep, then queued Inflate.
- **Glossary** as hover/tap definitions on first use of each term, plus a collapsible list at the end (about 30 terms, one plain line each).
- **OSPool sidebar:** job timing, holds, sizing lessons (kept out of the main story).

## Visual system
- **Library:** D3 7.9.0 from cdnjs (about 280 KB). Plasma comes built in, SVG reads CSS colour tokens, and transitions handle the sliders.
- **Planner colours (light / dark):** sweepband #1b068d / #9aa0ff (dashed, squares), inflate #7e03a8 / #b13fd0, cuthunt #c8417a / #e5578a, prunesweep #dd6a2a / #fca636, bous grey #6e6a80 / #a7a3bd (dashed, rings). Queued variants keep the parent hue with hollow markers.
- **Scales:** plasma for sequential data (t 0-0.88 light, 0.15-1 dark); diverging only for two-planner comparisons, with the planners' own colours as poles. Status red for missed mines, always with an icon.
- **Type:** Outfit (display), Inter (body), JetBrains Mono (numbers, settings, eyebrows). Text column 65 characters; charts up to 960 px.
- **Rules everywhere:** speed on a log axis with a "7-minute limit" line at 1,200 ticks. Direct labels, not legends alone. Every chart has a closed "Show numbers" table and an aria-label stating the result. Reduced motion turns tweens off.
- **Phone:** sticky chip strip instead of the side rail, 16 px gutters, small multiples drop to 1-2 columns, heatmap cells at least 28 px.

## Charts, by chapter
| Ch | Visual | Interaction |
|---|---|---|
| 0-1 | Bars: bous 511 vs Inflate 830 ticks; optimal-path share 10/20 vs 20/20; turn penalty moves Inflate 830 -> 1178, bous 511 -> 523 | none |
| 2 | Strip of 361 Inflate configs (log ticks) with bous as a reference line | hover a config |
| 3 | Ablation dumbbells: each artifact setting removed, bous vs Inflate | none |
| 4 | Rounds 1-2: per-map bars; stacked bars of drone time (scan / blind travel / re-reads) | sensing toggle |
| 5 | Morris dot plot: effect size (ring) vs signed mean (dot) per factor, as time multipliers | method chips |
| 6 | Winner tiles: 216 worlds faceted by map x sight, tile = winning planner's colour | hover = runner-up ratio |
| 7 | Dumbbell: hybrid vs both parents for cheap and expensive sensors | none |
| 9 | Dose-response small multiples (log ticks vs level, one line per planner) plus a dot strip of one-off settings | cheap / 2-pass sensor toggle, 600 ms tween |
| 10, 12 S/ST | Winner tiles for 54 worlds; dumbbells of mean and worst ratio to the best, with turns free and turn penalty 3 side by side | turn-cost toggle recolours tiles |
| 11 | Drift fix arrows: missed mines vs score, no fix -> margin 1 -> margin 2, small multiples by drift size | none |
| 12 Q | QUEUE x FALLBACK heatmaps (inflate and cuthunt, two sensors) plus a line chart of score vs comms delay | comms slider with Play, defaults to "reports every 10 ticks" |
| 13 | Before/after bars of problem runs (595 -> 2 walk crossings, 989 -> 218 hangs) | none |
| 14 | Factor x method heatmap of time multipliers (13 x 6) plus a ranking dumbbell (geometric mean, 90th percentile, fastest-run count) | ticks / score toggle |
| sidebar | OSPool job ranges vs the 840 s budget; stacked bars of queue / transfer / work | none |

## Interactive replays (recorded from the real sim)
Recorded read-only by `record_replays.py` (no behaviour changes; each track re-run bare to assert the same result). Seeds chosen as the median of 10 screened seeds, with the range in the caption. Canvas player: vertical field, play/scrub/speed, synced dual players, a 1,200-tick marker, U/L proof-bounds strip, lazy decode, keyframes every 64 ticks.

| Id | What it shows | Tracks | Placed in |
|---|---|---|---|
| C1 | Clearance: grow mines until start and finish disconnect | JS slider over k on a real mine map, 4-way vs 8-way toggle | Ch 0/1 |
| C2 | Proof bounds: unseen as clear vs unseen as mines | JS, tick slider | Ch 1 |
| R1 | Why the sensor decides: bous vs Inflate | bous / inflate, 1-pass and 2-pass sensors (seed 8000 probe: 510 vs 662, then 1207 vs 604) | Ch 3 |
| R2 | Limited comms: Inflate stalls, queued Inflate doesn't | reports every 10 ticks (probe: 1900 vs 653 ticks, 5334 vs 105 idle drone-ticks) | Ch 9/12 |
| C3 | The weak footprint edge: one edge reading is worth about 13% of a centre reading | static 3x3 diagram | Ch 14 |
| R3 | The weak edge in motion: prunesweep vs Inflate | hitEdge 0.6 with belief (probe: Inflate proves at 961, prunesweep unproven at 2500) | Ch 14 |
| R4 | Drift: believed vs true positions, misplaced mines, margin halo | prunesweep, faulty RTK drift 1, with and without margin 1 | Ch 11 |
| R5 | (optional) Prunesweep's relevance mask | prunesweep, perfect sensing | Ch 4 |

## Data and accuracy
- Every number on the page comes from `data.json`, which is built from raw OSPool rows (deduplicated by id; smoke rows only fill gaps), `results/rounds/*.json`, `results/benchmarks.json` and `results/local/`.
- `build_data.py --check` runs about 11 spot checks against the record, for example suite2 H inflate 1.127 / 2.39 / 39 wins and part Q Q1F12 184/166/151/145/96. It writes a diff report wherever recomputed numbers differ from the old summaries.
- Known caveats shown on the page: mixed field sizes (40x75 for early tests, 40x150 later, tagged per chart), hung runs counted at 20,000 ticks in suite3/suite4 means, the bugged suite4-v1 Morris shown only as "before", per-level drift effects not shown (too few steps).
- Numbers mentioned in DECISIONS.md with no data behind them (the 24-config grid, the 540-run side-weight grid) are quoted as text only, marked "no saved data".

## Build order
1. `build_data.py` + `--check` (data first; it fixes the numbers the text will quote).
2. `record_replays.py` (independent; can run in parallel with step 1).
3. `template.html`: layout, tokens, chapter text (humanized, concise), then the charts chapter by chapter, then the replay player.
4. `build.py`, then a review pass at desktop and phone widths in both themes.
5. DECISIONS.md correction note, commit, publish the Artifact.

Suggested split for subagents: one for steps 1 and 5, one for step 2, two for step 3 (shell + text + chapters 0-8; chapters 9-15 + player), with the main session merging and reviewing.
