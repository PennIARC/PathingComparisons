/* BetterThanBous test history: charts for chapters 9-15 and the OSPool sidebar.
 * D3 7.9.0 through window.BTB (core.js). Every chart: a result title, an aria-label, direct labels and a
 * closed "Show numbers" table. Adapters at the top turn data.json blocks into plain row arrays. */
(function () {
  'use strict';
  const d3 = window.d3;
  const BTB = window.BTB;
  if (!d3 || !BTB) { console.error('charts_late: d3 or BTB missing'); return; }
  const { ui, fmt } = BTB;
  const DATA = BTB.data || {};
  const METHODS = ['bous', 'inflate', 'cuthunt', 'prunesweep'];
  const LIMIT = 1200;

  /* ================= data adapters ================= */
  /** Columnar block -> array of row objects. Accepts {cols:{a:[..]}} / {columns:[..], rows:[[..]]} / {a:[..], b:[..]} / [rows]. */
  function rowsOf(block, enumsHint) {
    if (!block) return [];
    if (Array.isArray(block)) return block;
    const enums = Object.assign({}, DATA.enums || {}, block.enums || {}, enumsHint || {});
    let cols = null;
    if (block.cols && !Array.isArray(block.cols)) cols = block.cols;
    else if (block.data && !Array.isArray(block.data) && typeof block.data === 'object') cols = block.data;
    else if (Array.isArray(block.columns) && Array.isArray(block.rows)) {
      return block.rows.map((r) => Object.fromEntries(block.columns.map((c, i) => [c, decode(c, r[i], enums)])));
    } else if (Array.isArray(block.rows)) return block.rows;
    else {
      const arrs = Object.entries(block).filter(([, v]) => Array.isArray(v));
      if (arrs.length) cols = Object.fromEntries(arrs);
    }
    if (!cols) return [];
    const keys = Object.keys(cols).filter((k) => Array.isArray(cols[k]));
    const n = Math.max(0, ...keys.map((k) => cols[k].length));
    const out = [];
    for (let i = 0; i < n; i++) { const r = {}; keys.forEach((k) => { r[k] = decode(k, cols[k][i], enums); }); out.push(r); }
    return out;
  }
  function decode(col, v, enums) {
    const e = enums[col];
    return Array.isArray(e) && typeof v === 'number' && Number.isInteger(v) && e[v] !== undefined ? e[v] : v;
  }
  const num = (v) => (v == null || v === '' || isNaN(+v) ? null : +v);
  /** Flat arrays in dims order -> rows. lists: one array of labels per dim; fields: names of the flat value arrays. */
  function flatRows(block, dims, lists, fields) {
    if (!block) return [];
    const sizes = lists.map((l) => l.length), out = [];
    const total = sizes.reduce((a, b) => a * b, 1);
    for (let i = 0; i < total; i++) {
      const r = {};
      let rem = i;
      for (let d = dims.length - 1; d >= 0; d--) { r[dims[d]] = lists[d][rem % sizes[d]]; rem = Math.floor(rem / sizes[d]); }
      fields.forEach((f) => { r[f] = block[f] ? num(block[f][i]) : null; });
      out.push(r);
    }
    return out;
  }
  const STYLE = `
.chart > .chart-title{font:500 12px/1.45 var(--font-mono);color:var(--ink-2);margin:0 0 10px;max-width:var(--text-w)}
.chart > .seg,.chart > .slider,.chart > .legend{margin:0 0 10px}
.chart .facet-title{fill:var(--ink);font:600 12px var(--font-body)}
.chart .axis-tick{fill:var(--muted);font:400 11px var(--font-mono)}
.chart .limit-line{stroke:var(--limit);stroke-width:1.5;stroke-dasharray:4 3}
.chart .limit-text{fill:var(--limit);font:500 11px var(--font-mono)}
.chart .glyph{pointer-events:none;opacity:.85}
.chart .facet-row{display:flex;flex-wrap:wrap;gap:0 24px}
.chart .pt:focus,.chart rect[tabindex]:focus,.chart g[tabindex]:focus{outline:none}
.chart .pt:focus-visible circle,.chart .pt:focus-visible rect,.chart rect[tabindex]:focus-visible,.chart g[tabindex]:focus-visible rect{stroke:var(--ink);stroke-width:2}
.chart .hot rect,.chart rect.hot{stroke:var(--ink);stroke-width:1.5}
`;
  (function injectStyle() {
    if (document.getElementById('btb-late-style')) return;
    const s = document.createElement('style');
    s.id = 'btb-late-style';
    s.textContent = STYLE;
    document.head.appendChild(s);
  })();

  /* ================= shared bits ================= */
  const css = (n) => BTB.cssVar(n);
  const LBL = (m) => BTB.label(m);
  function setAria(el, text) { el.setAttribute('aria-label', text); el.querySelectorAll('svg.viz').forEach((s) => s.setAttribute('aria-label', text)); }
  /** Result title above the chart. If the card already has an h3, this adds the number-driven line under it. */
  function resultTitle(el, text) {
    const p = document.createElement('p');
    p.className = 'chart-title';
    p.textContent = text;
    el.insertBefore(p, el.firstChild);
    el.setAttribute('aria-label', text);
    return p;
  }
  function missing(el, what) {
    el.innerHTML = `<p class="chart-error">No data for this chart yet (${what}).</p>`;
  }
  function cols(width, minW, max) { return Math.max(1, Math.min(max || 99, Math.floor(width / minW))); }
  function lineStyle(sel, m) {
    const mk = BTB.marker(m);
    sel.attr('stroke', BTB.colorVar(m)).attr('stroke-width', 2).attr('fill', 'none').attr('stroke-linejoin', 'round').attr('stroke-linecap', 'round');
    if (mk.dash) sel.attr('stroke-dasharray', mk.dash);
    return sel;
  }
  const T = (sel, ms) => ui.transition(sel, ms);
  const plasma = (t) => BTB.seq(t);

  /* ================= Ch 9: suite3 dose-response ================= */
  // levels in display order per factor; "off" is the shared baseline
  const DOSE_ORDER = {
    turn: ['1', '3', '5'], comms: ['p3', 'p5', 'p10', 'p20'], drift: ['0.5', '1.0', '2.0'],
    death: ['t400', 't250', 't100', 'rate.001'], pause: ['light', 'heavy', 'heavy,release5', 'heavy,release30'],
    fp: ['0.001', '0.002', '0.005', '0.002,mineP.97'], edge: ['0.6+belief', 'realistic'], altitude: ['low', 'mid', 'high'],
    obstacles: ['trees2', 'trees4', 'clutter.03', 'clutter.06', 'both'], wind: ['+x1.5', '+y1.5', '+y2'],
    minSep: ['2', '3'], stagger: ['10', '30'], hard: ['fp.002+0.15', 'fp.005+0.15'],
  };
  const FACTOR_NAME = {
    turn: 'turn penalty', comms: 'comms: report period', drift: 'drift (cells)', death: 'drone loss', pause: 'pauses', fp: 'false positives',
    edge: 'weak footprint edge', altitude: 'altitude', obstacles: 'obstacles', wind: 'wind', minSep: 'min separation', stagger: 'staggered launch',
    hard: 'hard regions', scanSlow: 'slow scanning', sight: 'sight 2', map: 'map', rate: 'mine rate', restart: 'restart', 'turn+restart': 'turn + restart',
  };
  function doseData() {
    const b = BTB.get('suite3.dose');
    if (!b || !b.doses) return null;
    const rows = flatRows(b, ['base', 'dose', 'method'], [b.bases, b.doses, b.methods], ['n', 'meanTicks', 'score1200', 'proven', 'missed', 'problems'])
      .map((r) => ({ base: r.base, factor: r.dose[0], level: String(r.dose[1]), method: r.method, ticks: r.meanTicks, score: r.score1200, proven: r.proven, missed: r.missed, problems: r.problems, n: r.n }));
    const by = new Map(rows.map((r) => [[r.base, r.factor, r.level, r.method].join('|'), r]));
    const val = (base, f, l, m) => (l === 'off' ? by.get([base, 'baseline', '-', m].join('|')) : by.get([base, f, l, m].join('|')));
    const seenLevels = (f) => Array.from(new Set(b.doses.filter((d) => d[0] === f).map((d) => String(d[1]))));
    // dose facets: factors with an ordered list of 2+ levels; everything else is a one-off
    const facets = Object.keys(DOSE_ORDER).filter((f) => DOSE_ORDER[f].filter((l) => seenLevels(f).includes(l)).length >= 2)
      .map((f) => ({ f, levels: DOSE_ORDER[f].filter((l) => seenLevels(f).includes(l)) }));
    const inFacet = new Set(facets.flatMap((F) => F.levels.map((l) => F.f + '|' + l)));
    const oneOffs = b.doses.filter((d) => d[0] !== 'baseline' && !inFacet.has(d[0] + '|' + d[1])).map((d) => ({ f: d[0], l: String(d[1]) }));
    return { rows, val, facets, oneOffs, bases: b.bases, CHEAP: b.bases[0], TWO: b.bases[1] || b.bases[0], meta: b.meta || {} };
  }
  const sensorName = (b) => (/2/.test(b) ? '2-pass sensor' : '1-pass sensor');
  const levelName = (f, l) => {
    if (f === 'comms') return 'every ' + l.slice(1);
    if (f === 'turn') return '+' + l;
    if (f === 'drift' && /margin|overlap/.test(l)) return l.replace('+margin', ' + margin ').replace('+overlap', ' + overlap');
    return l;
  };
  const SHORT = { 'heavy,release5': 'h+r5', 'heavy,release30': 'h+r30', heavy: 'heavy', 'rate.001': 'rate', '0.002,mineP.97': '.002m', '0.001': '.001', '0.002': '.002', '0.005': '.005',
    'clutter.03': 'cl3', 'clutter.06': 'cl6', trees2: 'tr2', trees4: 'tr4', '0.6+belief': '0.6', realistic: 'real', 'fp.002+0.15': '.002', 'fp.005+0.15': '.005' };
  function shortLevel(l) { return SHORT[l] || String(l); }
  function renderDose(el, ctx) {
    const D = doseData();
    if (!D) return missing(el, 'suite3.dose');
    const { val, facets, CHEAP, TWO } = D;
    let cur = CHEAP;
    const ip10 = val(CHEAP, 'comms', 'p10', 'inflate'), pp10 = val(CHEAP, 'comms', 'p10', 'prunesweep');
    const title = ip10 && pp10
      ? `Reports every 10 ticks slow Inflate to ${fmt.int(ip10.ticks)} ticks (score ${fmt.int(ip10.score)}); prunesweep needs ${fmt.int(pp10.ticks)} (score ${fmt.int(pp10.score)})`
      : 'Real-world settings one at a time';
    resultTitle(el, title);
    const tog = ui.toggle(el, [{ value: CHEAP, label: '1-pass sensor' }, { value: TWO, label: '2-pass sensor' }], cur, (v) => { cur = v; update(true); }, { label: 'Sensor', prepend: false });
    ui.legend(el, METHODS.map((m) => ({ key: m, kind: 'line' })), { prepend: false });

    const W = ctx.width, nc = cols(W, 200, 4), gap = 16;
    const fw = Math.floor((W - gap * (nc - 1)) / nc), fh = 158;
    const m = { top: 24, right: 8, bottom: 30, left: 40 };
    const iw = fw - m.left - m.right, ih = fh - m.top - m.bottom;
    const nr = Math.ceil(facets.length / nc);
    const allTicks = D.rows.map((r) => r.ticks).filter((v) => v > 0);
    const y = d3.scaleLog().domain([Math.min(200, d3.min(allTicks)) * 0.95, Math.max(2000, d3.max(allTicks)) * 1.05]).range([ih, 0]);
    const svg = d3.select(el).append('svg').attr('class', 'viz').attr('role', 'img').attr('viewBox', `0 0 ${W} ${nr * (fh + 6)}`).attr('width', W).attr('height', nr * (fh + 6));
    const yv = [300, 1000, 3000, 10000].filter((v) => v >= y.domain()[0] && v <= y.domain()[1]);
    const tip = ui.tooltip();
    const FS = facets.map((F, i) => {
      const levels = ['off', ...F.levels];
      const x = d3.scalePoint().domain(levels).range([0, iw]).padding(0.3);
      const g = svg.append('g').attr('transform', `translate(${(i % nc) * (fw + gap) + m.left},${Math.floor(i / nc) * (fh + 6) + m.top})`);
      g.append('text').attr('class', 'facet-title').attr('x', -m.left + 2).attr('y', -10).text(FACTOR_NAME[F.f] || F.f);
      const gg = g.append('g').attr('class', 'grid');
      yv.forEach((v) => gg.append('line').attr('x1', 0).attr('x2', iw).attr('y1', y(v)).attr('y2', y(v)));
      const ya = g.append('g').attr('class', 'axis');
      yv.forEach((v) => ya.append('text').attr('x', -6).attr('y', y(v)).attr('dy', '0.35em').attr('text-anchor', 'end').text(v >= 1000 ? v / 1000 + 'k' : v));
      g.append('line').attr('class', 'limit-line').attr('x1', 0).attr('x2', iw).attr('y1', y(LIMIT)).attr('y2', y(LIMIT));
      if (i === 0) g.append('text').attr('class', 'limit-text').attr('x', 2).attr('y', y(LIMIT) - 4).attr('text-anchor', 'start').text('7-minute limit');
      const xa = g.append('g').attr('class', 'axis').attr('transform', `translate(0,${ih})`);
      levels.forEach((l) => xa.append('text').attr('x', x(l)).attr('y', 15).attr('text-anchor', 'middle').text(l === 'off' ? 'off' : shortLevel(l)));
      const lines = {}, dots = {};
      METHODS.forEach((meth) => { lines[meth] = lineStyle(g.append('path'), meth); dots[meth] = g.append('g'); });
      return { ...F, levels, x, g, lines, dots, i };
    });
    function update(animate) {
      FS.forEach((F) => {
        const endPts = [];
        METHODS.forEach((meth) => {
          const pts = F.levels.map((l) => ({ l, r: val(cur, F.f, l, meth) })).filter((p) => p.r && p.r.ticks > 0);
          const line = d3.line().x((p) => F.x(p.l)).y((p) => y(p.r.ticks));
          const path = F.lines[meth].datum(pts);
          (animate ? T(path, 600) : path).attr('d', line);
          const mk = BTB.marker(meth);
          const ds = F.dots[meth].selectAll('circle').data(pts, (p) => p.l)
            .join((en) => en.append('circle').attr('r', 3.5).attr('cx', (p) => F.x(p.l)).attr('cy', (p) => y(p.r.ticks)).attr('tabindex', 0))
            .attr('fill', mk.hollow ? 'var(--surface)' : BTB.colorVar(meth)).attr('stroke', mk.hollow ? BTB.colorVar(meth) : 'var(--surface)').attr('stroke-width', mk.hollow ? 1.5 : 1);
          (animate ? T(ds, 600) : ds).attr('cx', (p) => F.x(p.l)).attr('cy', (p) => y(p.r.ticks));
          ds.on('mouseenter focus', (ev, p) => tip.show(ev.type === 'focus' ? { target: ev.target } : ev,
            `<b>${LBL(meth)}</b>, ${FACTOR_NAME[F.f] || F.f}: ${p.l === 'off' ? 'off' : levelName(F.f, p.l)}<br>${fmt.int(p.r.ticks)} ticks · score ${fmt.int(p.r.score)} · proven by 7 min ${fmt.pct(p.r.proven)}`))
            .on('mouseleave blur', () => tip.hide());
          if (pts.length) { const last = pts[pts.length - 1]; endPts.push({ x: F.x(last.l), y: y(last.r.ticks), text: LBL(meth), key: meth }); }
        });
        if (F.f === 'edge') { // direct labels where the lines spread apart
          F.g.selectAll('.dlabels').remove();
          ui.directLabels(F.g, endPts.map((p) => ({ ...p, y: p.y - 8 })), { minGap: 12, top: 0, bottom: ih, anchor: 'end', dx: 6 });
        }
      });
      svg.attr('aria-label', `${title}. Mean ticks to proof per setting level, ${sensorName(cur)}; log scale.`);
    }
    update(false);
    const tbl = [];
    [CHEAP, TWO].forEach((b) => [{ f: 'baseline', levels: ['off'] }].concat(facets).forEach((F) => F.levels.forEach((l) => {
      const r = { setting: F.f === 'baseline' ? 'baseline' : `${FACTOR_NAME[F.f] || F.f}: ${levelName(F.f, l)}`, sensor: sensorName(b) };
      METHODS.forEach((meth) => { const v = val(b, F.f, l, meth); r[meth] = v ? v.ticks : null; r[meth + 'S'] = v ? v.score : null; });
      tbl.push(r);
    })));
    ui.numbersTable(el, [{ key: 'setting', label: 'Setting' }, { key: 'sensor', label: 'Sensor' }]
      .concat(METHODS.flatMap((meth) => [{ key: meth, label: `${LBL(meth)} ticks`, fmt: 'int' }, { key: meth + 'S', label: `${LBL(meth)} score`, fmt: 'int' }])), tbl,
    { note: `Mean ticks to proof over ${D.meta.seeds || 20} seeds (hung runs counted at 20,000) and mean IARC score at 1,200 ticks. 40x150 field.` });
  }
  function renderOneOff(el, ctx) {
    const D = doseData();
    if (!D) return missing(el, 'suite3.dose');
    const { val, CHEAP, TWO } = D;
    const items = [{ f: 'baseline', l: 'off' }].concat(D.oneOffs);
    let cur = CHEAP;
    const nm = (it) => (it.f === 'baseline' ? 'baseline (nothing on)' : it.f === 'map' ? `${it.l} map` : it.f === 'drift' ? `drift ${levelName(it.f, it.l)}`
      : `${FACTOR_NAME[it.f] || it.f}${['scanSlow', 'sight', 'restart', 'turn+restart'].includes(it.f) ? '' : ' ' + levelName(it.f, it.l)}`);
    const sl = val(CHEAP, 'sight', '2', 'bous'), b0 = val(CHEAP, 'baseline', 'off', 'bous');
    const title = sl && b0 ? `Sight 2 lifts bous from a score of ${fmt.int(b0.score)} to ${fmt.int(sl.score)}; slow scanning roughly halves every score` : 'One-off settings';
    resultTitle(el, title);
    ui.toggle(el, [{ value: CHEAP, label: '1-pass sensor' }, { value: TWO, label: '2-pass sensor' }], cur, (v) => { cur = v; draw(true); }, { label: 'Sensor', prepend: false });
    ui.legend(el, METHODS.map((m) => ({ key: m })), { prepend: false });
    const W = ctx.width, rowH = 26, m = { top: 10, right: 16, bottom: 34, left: W < 480 ? 116 : 170 };
    const H = items.length * rowH + m.top + m.bottom;
    const { svg, g, w } = ui.svgBox(el, W, H, m);
    const all = [CHEAP, TWO].flatMap((b) => items.flatMap((it) => METHODS.map((meth) => val(b, it.f, it.l, meth)))).filter(Boolean).map((r) => r.score);
    const x = d3.scaleLinear().domain([0, d3.max(all)]).nice().range([0, w]);
    ui.axis(g, d3.axisBottom(x).ticks(Math.max(3, Math.floor(w / 80))).tickSize(-items.length * rowH).tickPadding(8), { y: items.length * rowH }).attr('class', 'axis grid-axis');
    g.append('text').attr('class', 'axis-label').attr('x', w).attr('y', items.length * rowH + 30).attr('text-anchor', 'end').text('IARC score at 7 minutes →');
    const tip = ui.tooltip();
    const rowsG = items.map((it, i) => {
      const rg = g.append('g').attr('transform', `translate(0,${i * rowH + rowH / 2})`);
      rg.append('text').attr('class', 'row-label' + (it.f === 'baseline' ? ' strong' : '')).attr('x', -10).attr('dy', '0.35em').attr('text-anchor', 'end').text(nm(it));
      rg.append('line').attr('class', 'connector').attr('y1', 0).attr('y2', 0);
      return rg;
    });
    function draw(animate) {
      items.forEach((it, i) => {
        const pts = METHODS.map((meth) => ({ meth, r: val(cur, it.f, it.l, meth) })).filter((p) => p.r);
        const c = rowsG[i].select('line.connector');
        (animate ? T(c, 600) : c).attr('x1', x(d3.min(pts, (p) => p.r.score))).attr('x2', x(d3.max(pts, (p) => p.r.score)));
        const sel = rowsG[i].selectAll('g.pt').data(pts, (p) => p.meth).join((en) => {
          const pg = en.append('g').attr('class', 'pt').attr('tabindex', 0);
          pg.each(function (p) { BTB.drawMarker(d3.select(this), p.meth, 0, 0, 5); });
          return pg;
        });
        (animate ? T(sel, 600) : sel).attr('transform', (p) => `translate(${x(p.r.score)},0)`);
        sel.on('mouseenter focus', (ev, p) => tip.show(ev.type === 'focus' ? { target: ev.target } : ev, `<b>${LBL(p.meth)}</b>, ${nm(it)}<br>score ${fmt.int(p.r.score)} · ${fmt.int(p.r.ticks)} ticks · proven by 7 min ${fmt.pct(p.r.proven)}`)).on('mouseleave blur', () => tip.hide());
      });
      svg.attr('aria-label', `${title}. ${sensorName(cur)}.`);
    }
    draw(false);
    const tbl = [];
    [CHEAP, TWO].forEach((b) => items.forEach((it) => { const r = { s: nm(it), b: sensorName(b) }; METHODS.forEach((meth) => { const v = val(b, it.f, it.l, meth); r[meth] = v ? v.score : null; }); tbl.push(r); }));
    ui.numbersTable(el, [{ key: 's', label: 'Setting' }, { key: 'b', label: 'Sensor' }].concat(METHODS.map((meth) => ({ key: meth, label: `${LBL(meth)} score`, fmt: 'int' }))), tbl,
      { note: 'suite3: mean IARC score of the answer at 1,200 ticks over 20 seeds. 40x150 field.' });
  }

  /* ================= Ch 10, 12: winner tiles + ratio dumbbells ================= */
  function worldRows(block) {
    if (!block || !block.mean) return [];
    const ms = block.methods, c = block.cells || {}, maps = (DATA.enums && DATA.enums.map) || [];
    return block.mean.map((mean, i) => {
      const ticks = {}, ratio = {};
      ms.forEach((m, j) => { ticks[m] = num(mean[j]); ratio[m] = block.ratio ? num(block.ratio[i][j]) : null; });
      const mp = c.map ? c.map[i] : '';
      return { map: typeof mp === 'number' ? maps[mp] || String(mp) : String(mp), sight: String(c.sight ? c.sight[i] : ''), passes: String(c.passesNeeded ? c.passesNeeded[i] : ''),
        scanSlow: String(c.scanSlow ? c.scanSlow[i] : ''), winner: block.winner != null ? ms[block.winner[i]] : null, ticks, ratio, seeds: block.seeds ? block.seeds[i] : null };
    });
  }
  function summaryOf(block) {
    const s = (block && block.summary) || {}, out = {};
    (block.methods || []).forEach((m, j) => { out[m] = { mean: num(s.meanRatio && s.meanRatio[j]), worst: num(s.worstRatio && s.worstRatio[j]), wins: num(s.wins && s.wins[j]) }; });
    out._switch = s.switch; out._oracle = s.oracle;
    return out;
  }
  function renderTiles(el, ctx, freeKey, penKey, name) {
    const free = BTB.get(freeKey), pen = BTB.get(penKey);
    if (!free || !pen) return missing(el, `${freeKey} / ${penKey}`);
    const views = { free: worldRows(free), pen: worldRows(pen) };
    const winnerOf = (w) => {
      if (w.winner != null) return String(w.winner);
      let best = null; METHODS.forEach((m) => { if (w.ticks[m] != null && (best == null || w.ticks[m] < w.ticks[best])) best = m; });
      return best;
    };
    const keyOf = (w) => [w.map, w.sight, w.passes, w.scanSlow].join('|');
    const S = { free: summaryOf(free), pen: summaryOf(pen) };
    const wins = (v) => { const c = {}; views[v].forEach((w) => { const k = winnerOf(w); c[k] = (c[k] || 0) + 1; }); return c; };
    const wf = wins('free'), wp = wins('pen');
    const topF = METHODS.slice().sort((a, b) => (wf[b] || 0) - (wf[a] || 0))[0], topP = METHODS.slice().sort((a, b) => (wp[b] || 0) - (wp[a] || 0))[0];
    const n = views.free.length;
    const title = `Turns free: ${LBL(topF)} wins ${wf[topF]} of ${n} worlds. Turn penalty 3: ${LBL(topP)} wins ${wp[topP]}`;
    resultTitle(el, title);
    let cur = 'free';
    const tog = ui.toggle(el, [{ value: 'free', label: 'Turns free' }, { value: 'pen', label: 'Turn penalty 3' }], cur, (v) => { cur = v; paint(true); }, { label: 'Turn cost', prepend: false });
    tog.el.classList.add('chart-controls');
    ui.legend(el, METHODS.map((m) => ({ key: m, kind: 'swatch' })), { prepend: false });
    const maps = Array.from(new Set(views.free.map((w) => w.map))), sights = Array.from(new Set(views.free.map((w) => w.sight))).sort();
    const passes = Array.from(new Set(views.free.map((w) => w.passes))).sort(), slows = Array.from(new Set(views.free.map((w) => w.scanSlow))).sort((a, b) => a - b);
    const W = ctx.width, nc = cols(W, 145, maps.length * sights.length > 4 ? 3 : 2);
    const gap = 16, fw = Math.floor((W - gap * (nc - 1)) / nc);
    const lab = 54, top = 34;
    const cell = Math.max(28, Math.min(46, Math.floor((fw - lab - 4) / slows.length)));
    const fh = top + cell * passes.length + 22;
    const facets = [];
    maps.forEach((mp) => sights.forEach((sg) => facets.push({ mp, sg })));
    const nr = Math.ceil(facets.length / nc);
    const svg = d3.select(el).append('svg').attr('class', 'viz').attr('role', 'img').attr('viewBox', `0 0 ${W} ${nr * fh}`).attr('width', W).attr('height', nr * fh);
    const tip = ui.tooltip();
    const free2 = new Map(views.free.map((w) => [keyOf(w), w])), pen2 = new Map(views.pen.map((w) => [keyOf(w), w]));
    const tiles = [];
    facets.forEach((F, i) => {
      const g = svg.append('g').attr('transform', `translate(${(i % nc) * (fw + gap)},${Math.floor(i / nc) * fh})`);
      g.append('text').attr('class', 'facet-title').attr('x', 0).attr('y', 12).text(`${F.mp} map · sight ${F.sg}`);
      const tight = cell < 44;
      if (tight) g.append('text').attr('class', 'axis-tick').attr('x', lab - 6).attr('y', top - 6).attr('text-anchor', 'end').text('slow');
      slows.forEach((s, ci) => g.append('text').attr('class', 'axis-tick').attr('x', lab + ci * cell + cell / 2).attr('y', top - 6).attr('text-anchor', 'middle').text(tight ? s : `slow ${s}`));
      passes.forEach((p, ri) => {
        g.append('text').attr('class', 'axis-tick').attr('x', lab - 6).attr('y', top + ri * cell + cell / 2).attr('dy', '0.35em').attr('text-anchor', 'end').text(`${p} pass${p === '1' ? '' : 'es'}`);
        slows.forEach((s, ci) => {
          const k = [F.mp, F.sg, p, s].join('|');
          if (!free2.has(k)) return;
          const t = g.append('rect').attr('x', lab + ci * cell + 1).attr('y', top + ri * cell + 1).attr('width', cell - 2).attr('height', cell - 2).attr('rx', 4).attr('tabindex', 0);
          tiles.push({ t, k, order: i * 9 + ri * 3 + ci });
        });
      });
    });
    function tipHtml(w) {
      const best = d3.min(METHODS, (m) => w.ticks[m]);
      return `<b>${w.map} · sight ${w.sight} · ${w.passes} pass · slow ${w.scanSlow}</b><br>` +
        METHODS.slice().sort((a, b) => w.ticks[a] - w.ticks[b]).map((m) => `${LBL(m)}: ${fmt.int(w.ticks[m])} ticks (${fmt.x(w.ticks[m] / best)})`).join('<br>');
    }
    function paint(animate) {
      const src = cur === 'free' ? free2 : pen2;
      tiles.forEach(({ t, k, order }) => {
        const w = src.get(k);
        const win = w ? winnerOf(w) : null;
        const s = animate && !BTB.reducedMotion() ? t.transition().delay(order * 6).duration(300) : t;
        s.attr('fill', win ? BTB.colorVar(win) : 'var(--surface-2)');
        t.on('mouseenter focus', (ev) => w && tip.show(ev.type === 'focus' ? { target: ev.target } : ev, tipHtml(w))).on('mouseleave blur', () => tip.hide());
      });
      svg.attr('aria-label', `${title}. Showing ${cur === 'free' ? 'turns free' : 'turn penalty 3'}.`);
    }
    paint(false);
    // numbers
    const rowsT = Array.from(free2.keys()).map((k) => {
      const a = free2.get(k), b = pen2.get(k);
      return { world: `${a.map}, sight ${a.sight}, ${a.passes} pass, slow ${a.scanSlow}`, wf: LBL(winnerOf(a)), wp: b ? LBL(winnerOf(b)) : null };
    });
    ui.numbersTable(el, [{ key: 'world', label: 'World' }, { key: 'wf', label: 'Winner, turns free' }, { key: 'wp', label: 'Winner, turn penalty 3' }], rowsT,
      { note: `${name}. Winner = lowest mean ticks to proof over the seeds. 40x150 field.` });
  }
  function renderRatioDumbbells(el, ctx, freeKey, penKey, name) {
    const free = BTB.get(freeKey), pen = BTB.get(penKey);
    if (!free || !pen) return missing(el, `${freeKey} / ${penKey}`);
    const S = { free: summaryOf(free), pen: summaryOf(pen) };
    const g2 = (s, m, k) => num(s[m] && (s[m][k] ?? s[m][k === 'mean' ? 'meanRatio' : 'worstRatio']));
    const bestF = METHODS.slice().sort((a, b) => g2(S.free, a, 'mean') - g2(S.free, b, 'mean'))[0];
    const bestP = METHODS.slice().sort((a, b) => g2(S.pen, a, 'mean') - g2(S.pen, b, 'mean'))[0];
    const title = `Turns free, ${LBL(bestF)} averages ${fmt.x(g2(S.free, bestF, 'mean'))} the best time; with turn penalty 3, ${LBL(bestP)} does best at ${fmt.x(g2(S.pen, bestP, 'mean'))} (worst ${fmt.x(g2(S.pen, bestP, 'worst'))})`;
    resultTitle(el, title);
    const all = ['free', 'pen'].flatMap((v) => METHODS.flatMap((m) => [g2(S[v], m, 'mean'), g2(S[v], m, 'worst')])).filter((v) => v);
    const x0 = d3.scaleLog().domain([1, d3.max(all) * 1.1]);
    const W = ctx.width, two = W >= 560, gap = 24;
    const pw = two ? Math.floor((W - gap) / 2) : W;
    const rowH = 30, m = { top: 26, right: 34, bottom: 30, left: 88 };
    const holder = document.createElement('div');
    holder.className = 'facet-row';
    el.appendChild(holder);
    const keyRow = document.createElement('div');
    keyRow.className = 'legend';
    keyRow.innerHTML = '<span class="lg"><svg width="12" height="12" aria-hidden="true"><circle cx="6" cy="6" r="4.5" fill="var(--ink-2)"/></svg><span>mean ratio to best</span></span><span class="lg"><svg width="12" height="12" aria-hidden="true"><circle cx="6" cy="6" r="4" fill="none" stroke="var(--ink-2)" stroke-width="2"/></svg><span>worst world</span></span>';
    el.insertBefore(keyRow, holder);
    const tip = ui.tooltip();
    ['free', 'pen'].forEach((v) => {
      const box = document.createElement('div');
      box.style.display = 'inline-block';
      box.style.width = pw + 'px';
      box.style.verticalAlign = 'top';
      holder.appendChild(box);
      const H = METHODS.length * rowH + m.top + m.bottom;
      const { g, w } = ui.svgBox(box, pw, H, m);
      const x = x0.copy().range([0, w]);
      ui.logAxis(g, x, { orient: 'bottom', kind: 'mult', size: METHODS.length * rowH, values: [1, 1.5, 2, 3, 5].filter((t) => t <= x.domain()[1]) });
      g.append('text').attr('class', 'facet-title').attr('x', -m.left + 2).attr('y', -10).text(v === 'free' ? 'Turns free' : 'Turn penalty 3');
      const order = METHODS.slice().sort((a, b) => g2(S.free, a, 'mean') - g2(S.free, b, 'mean'));
      order.forEach((meth, i) => {
        const yy = i * rowH + rowH / 2, mean = g2(S[v], meth, 'mean'), worst = g2(S[v], meth, 'worst');
        g.append('text').attr('class', 'row-label').attr('x', -10).attr('y', yy).attr('dy', '0.35em').attr('text-anchor', 'end').text(LBL(meth));
        if (mean == null) return;
        g.append('line').attr('class', 'connector').attr('x1', x(mean)).attr('x2', x(worst)).attr('y1', yy).attr('y2', yy).attr('stroke', BTB.colorVar(meth)).attr('stroke-opacity', 0.45).attr('stroke-width', 3);
        const pg = g.append('g').attr('class', 'pt');
        BTB.drawMarker(pg, meth, x(mean), yy, 6).attr('fill', BTB.colorVar(meth));
        pg.append('circle').attr('cx', x(worst)).attr('cy', yy).attr('r', 5).attr('fill', 'var(--surface)').attr('stroke', BTB.colorVar(meth)).attr('stroke-width', 2);
        g.append('text').attr('class', 'dlabel').attr('x', x(worst) + 9).attr('y', yy).attr('dy', '0.35em').text(fmt.x(worst));
        ui.hover(pg, () => `<b>${LBL(meth)}</b>, ${v === 'free' ? 'turns free' : 'turn penalty 3'}<br>mean ${fmt.x(mean)} · worst ${fmt.x(worst)} · wins ${fmt.int(S[v][meth] && S[v][meth].wins)}`);
      });
    });
    setAria(el, title);
    ui.numbersTable(el, [{ key: 'm', label: 'Method' }, { key: 'fm', label: 'Mean, turns free', fmt: 'x' }, { key: 'fw', label: 'Worst, turns free', fmt: 'x' }, { key: 'fn', label: 'Wins, turns free', fmt: 'int' },
      { key: 'pm', label: 'Mean, penalty 3', fmt: 'x' }, { key: 'pw', label: 'Worst, penalty 3', fmt: 'x' }, { key: 'pn', label: 'Wins, penalty 3', fmt: 'int' }],
    METHODS.map((meth) => ({ m: LBL(meth), fm: g2(S.free, meth, 'mean'), fw: g2(S.free, meth, 'worst'), fn: num(S.free[meth] && S.free[meth].wins), pm: g2(S.pen, meth, 'mean'), pw: g2(S.pen, meth, 'worst'), pn: num(S.pen[meth] && S.pen[meth].wins) })),
    { note: `${name}. Ratio to best = a method's mean ticks on a world divided by the fastest method's; mean and worst over the worlds.` });
  }

  /* ================= Ch 11: drift fix arrows ================= */
  function driftRows() {
    const g = BTB.get('driftFix.driftGrid');
    if (!g || !g.alg) return [];
    return g.alg.map((a, i) => {
      const [steer, mode, size] = String(g.drift[i]).split('/');
      const fix = String(g.fix[i]);
      return { alg: a, sensor: g.sensor[i], steer, mode, size, fix, margin: fix === 'none' ? 0 : fix === 'margin1' ? 1 : fix === 'margin2' ? 2 : null,
        missed: num(g.missed1200[i]), score: num(g.score1200[i]), noPath: num(g.noPath1200[i]), ticks: num(g.meanTicks[i]), n: num(g.n[i]) };
    });
  }
  function renderDriftArrows(el, ctx) {
    const all = driftRows();
    if (!all.length) return missing(el, 'driftFix.driftGrid');
    const seeds = BTB.get('driftFix.driftGrid.meta.seeds') || 6;
    const rows = all.filter((r) => r.steer === 'belief' && r.sensor === 's1' && r.margin != null);
    const modes = ['rtk', 'ou'].filter((md) => rows.some((r) => r.mode === md));
    const sizes = Array.from(new Set(rows.map((r) => r.size))).sort((a, b) => a - b);
    const MODE = { rtk: 'faulty RTK', ou: 'always-on drift' };
    const algs = ['prunesweep', 'inflate'].filter((a) => rows.some((r) => r.alg === a));
    const f = (md, sz, a, mg) => rows.find((r) => r.mode === md && r.size === sz && r.alg === a && r.margin === mg);
    const r0 = f('rtk', '1.0', 'prunesweep', 0), r1 = f('rtk', '1.0', 'prunesweep', 1), o0 = f('ou', '1.0', 'prunesweep', 0), o1 = f('ou', '1.0', 'prunesweep', 1);
    const title = r0 && r1 && o0 && o1
      ? `Under faulty RTK with 1-cell drift, margin 1 takes prunesweep from ${fmt.int(r0.missed)} missed mines to ${fmt.int(r1.missed)}; with always-on drift it goes from ${fmt.int(o0.missed)} to ${fmt.int(o1.missed)}`
      : 'Margins trade score for fewer missed mines';
    resultTitle(el, title);
    ui.legend(el, algs.map((m) => ({ key: m })), { prepend: false });
    const W = ctx.width, nc = W >= 600 ? sizes.length : 1, gap = 18;
    const fw = Math.floor((W - gap * (nc - 1)) / nc), fh = nc === 1 ? 176 : 200, m = { top: 26, right: 14, bottom: 40, left: 40 };
    const iw = fw - m.left - m.right, ih = fh - m.top - m.bottom;
    const panels = [];
    modes.forEach((md) => sizes.forEach((sz) => panels.push({ md, sz })));
    const nr = Math.ceil(panels.length / nc);
    const svg = d3.select(el).append('svg').attr('class', 'viz').attr('role', 'img').attr('viewBox', `0 0 ${W} ${nr * fh}`).attr('width', W).attr('height', nr * fh);
    const defs = svg.append('defs');
    algs.forEach((meth) => defs.append('marker').attr('id', `arr-${meth}-${el.id}`).attr('viewBox', '0 0 8 8').attr('refX', 7).attr('refY', 4).attr('markerWidth', 6).attr('markerHeight', 6).attr('orient', 'auto')
      .append('path').attr('d', 'M0,0 L8,4 L0,8 z').attr('fill', BTB.colorVar(meth)));
    const x = d3.scaleLinear().domain([0, d3.max(rows, (r) => r.missed) * 1.05]).nice().range([0, iw]);
    const y = d3.scaleLinear().domain([0, d3.max(rows, (r) => r.score) * 1.08]).nice().range([ih, 0]);
    panels.forEach((P, i) => {
      const g = svg.append('g').attr('transform', `translate(${(i % nc) * (fw + gap) + m.left},${Math.floor(i / nc) * fh + m.top})`);
      g.append('text').attr('class', 'facet-title').attr('x', -m.left + 2).attr('y', -10).text(`${MODE[P.md] || P.md}, drift ${P.sz} cell${+P.sz === 1 ? '' : 's'}`);
      ui.axis(g, d3.axisBottom(x).ticks(4).tickSize(-ih).tickPadding(8), { y: ih }).attr('class', 'axis grid-axis');
      ui.axis(g, d3.axisLeft(y).ticks(4).tickSize(-iw).tickPadding(6), {}).attr('class', 'axis grid-axis');
      if (i === panels.length - 1 || i % nc === nc - 1) g.append('text').attr('class', 'axis-label').attr('x', iw).attr('y', ih + 32).attr('text-anchor', 'end').text(`missed mines (${seeds} seeds) →`);
      if (i % nc === 0) g.append('text').attr('class', 'axis-label').attr('x', 4).attr('y', 8).text('score at 7 min ↑');
      const labels = [];
      algs.forEach((meth) => {
        const pts = [0, 1, 2].map((mg) => f(P.md, P.sz, meth, mg)).filter(Boolean);
        for (let j = 1; j < pts.length; j++) {
          const a = pts[j - 1], b = pts[j];
          const dx = x(b.missed) - x(a.missed), dy = y(b.score) - y(a.score), L = Math.hypot(dx, dy);
          if (L < 8) continue;
          g.append('line').attr('x1', x(a.missed) + (dx / L) * 5).attr('y1', y(a.score) + (dy / L) * 5).attr('x2', x(b.missed) - (dx / L) * 5).attr('y2', y(b.score) - (dy / L) * 5)
            .attr('stroke', BTB.colorVar(meth)).attr('stroke-width', 1.5).attr('stroke-opacity', 0.8).attr('marker-end', `url(#arr-${meth}-${el.id})`);
        }
        pts.forEach((p) => {
          const pg = g.append('g').attr('class', 'pt');
          pg.append('circle').attr('cx', x(p.missed)).attr('cy', y(p.score)).attr('r', 12).attr('fill', 'transparent');
          BTB.drawMarker(pg, meth, x(p.missed), y(p.score), p.margin === 0 ? 5 : 3.5);
          ui.hover(pg, () => `<b>${LBL(meth)}</b>, ${MODE[P.md]}, drift ${P.sz}, ${p.margin ? 'margin ' + p.margin : 'no fix'}<br>${fmt.int(p.missed)} missed mines · score ${fmt.int(p.score)} · no path declared ${fmt.pct(p.noPath)}`);
        });
        if (pts[0] && i === 0) labels.push({ x: x(pts[0].missed), y: y(pts[0].score), text: `${LBL(meth)}, no fix`, key: meth });
      });
      if (labels.length) ui.directLabels(g, labels, { minGap: 12, top: 0, bottom: ih });
    });
    setAria(el, title);
    const tbl = all.filter((r) => r.margin != null).sort((a, b) => (a.steer + a.mode + a.size + a.alg + a.sensor).localeCompare(b.steer + b.mode + b.size + b.alg + b.sensor) || a.margin - b.margin)
      .map((r) => ({ d: `${MODE[r.mode] || r.mode} ${r.size}${r.steer === 'true' ? ' (true-position steering)' : ''}`, a: LBL(r.alg), s: r.sensor === 's1' ? '1-pass' : '2-pass', fix: r.fix, missed: r.missed, score: r.score, noPath: r.noPath }));
    ui.numbersTable(el, [{ key: 'd', label: 'Drift' }, { key: 'a', label: 'Method' }, { key: 's', label: 'Sensor' }, { key: 'fix', label: 'Fix' }, { key: 'missed', label: 'Missed mines', fmt: 'int' }, { key: 'score', label: 'Score at 1,200', fmt: 'int' }, { key: 'noPath', label: 'No path declared', fmt: 'pct' }], tbl,
      { note: `Local drift grid, ${seeds} seeds per row, 40x150 field. Arrows go no fix -> margin 1 -> margin 2 (1-pass sensor shown). Missed mines = mines inside the declared path's band at 1,200 ticks, summed over the seeds.` });
  }

  /* ================= Ch 12 Q: QUEUE x FALLBACK heatmaps ================= */
  const COMMS_ORDER = ['none', 'p3', 'p5', 'p10', 'p20'];
  const COMMS_LABEL = { none: 'instant reports', p3: 'every 3 ticks', p5: 'every 5 ticks', p10: 'every 10 ticks', p20: 'every 20 ticks' };
  function qRows() {
    const q = BTB.get('suite4.Q');
    if (!q || !q.dims) return [];
    return flatRows(q, q.dims, q.dims.map((d) => q[d]), ['score1200', 'ticks', 'proven', 'n'])
      .map((r) => ({ alg: r.alg, Q: r.QUEUE, F: r.FALLBACK, sensor: r.sensor, comms: r.comms, score: r.score1200, ticks: r.ticks, proven: r.proven, n: r.n }));
  }
  function renderQ(el, ctx) {
    const rows = qRows();
    if (!rows.length) return missing(el, 'suite4.Q');
    const commsLv = COMMS_ORDER.filter((c) => rows.some((r) => r.comms === c)).concat(Array.from(new Set(rows.map((r) => r.comms))).filter((c) => !COMMS_ORDER.includes(c)));
    const Qs = Array.from(new Set(rows.map((r) => r.Q))).sort((a, b) => a - b), Fs = Array.from(new Set(rows.map((r) => r.F))).sort((a, b) => a - b);
    const sensors = Array.from(new Set(rows.map((r) => r.sensor)));
    const algs = ['inflate', 'cuthunt'].filter((a) => rows.some((r) => r.alg === a));
    const at = new Map(rows.map((r) => [[r.alg, r.Q, r.F, r.sensor, r.comms].join('|'), r]));
    const v = (a, q, f, s, c) => at.get([a, q, f, s, c].join('|'));
    const cheap = sensors.find((s) => /cheap|1/.test(s)) || sensors[0];
    const c10 = commsLv.includes('p10') ? 'p10' : commsLv[Math.floor(commsLv.length / 2)];
    const c20 = commsLv.includes('p20') ? 'p20' : commsLv[commsLv.length - 1];
    const a0 = v('inflate', 1, 0, cheap, c20), a1 = v('inflate', 1, 12, cheap, c20);
    const title = a0 && a1 ? `With reports every 20 ticks, a fallback of 12 lifts Inflate's score from ${fmt.int(a0.score)} to ${fmt.int(a1.score)}` : 'FALLBACK is the lever under limited comms';
    resultTitle(el, title);
    let cur = c10;
    const max = d3.max(rows, (r) => r.score);
    const color = (s) => plasma(s / max);
    const W = ctx.width, nc = W >= 640 ? 4 : W >= 340 ? 2 : 1, gap = 14;
    const pw = Math.floor((W - gap * (nc - 1)) / nc);
    const lab = 30, top = 36, cw = Math.max(28, Math.floor((pw - lab - 4) / Fs.length)), ch = Math.max(28, Math.min(cw, 36));
    const ph = top + ch * Qs.length + 26;
    const panels = [];
    algs.forEach((a) => sensors.forEach((s) => panels.push({ a, s })));
    const nr = Math.ceil(panels.length / nc);
    const sl = ui.slider(el, { values: commsLv, value: cur, label: 'Comms', fmt: (c) => COMMS_LABEL[c] || c, play: true, interval: 1100, prepend: false, onInput: (c) => { cur = c; paint(true); } });
    sl.el.classList.add('chart-controls');
    const svg = d3.select(el).append('svg').attr('class', 'viz').attr('role', 'img').attr('viewBox', `0 0 ${W} ${nr * ph + 40}`).attr('width', W).attr('height', nr * ph + 40);
    const tip = ui.tooltip();
    const cells = [];
    panels.forEach((P, i) => {
      const g = svg.append('g').attr('transform', `translate(${(i % nc) * (pw + gap)},${Math.floor(i / nc) * ph})`);
      g.append('text').attr('class', 'facet-title').attr('x', 0).attr('y', 12).text(`${LBL(P.a)} · ${/2/.test(P.s) ? '2-pass' : '1-pass'}`);
      Fs.forEach((f, ci) => g.append('text').attr('class', 'axis-tick').attr('x', lab + ci * cw + cw / 2).attr('y', top - 6).attr('text-anchor', 'middle').text(`F${f}`));
      Qs.forEach((q, ri) => {
        g.append('text').attr('class', 'axis-tick').attr('x', lab - 6).attr('y', top + ri * ch + ch / 2).attr('dy', '0.35em').attr('text-anchor', 'end').text(`Q${q}`);
        Fs.forEach((f, ci) => {
          const cg = g.append('g').attr('transform', `translate(${lab + ci * cw},${top + ri * ch})`).attr('tabindex', 0);
          const rect = cg.append('rect').attr('x', 1).attr('y', 1).attr('width', cw - 2).attr('height', ch - 2).attr('rx', 3);
          const txt = cw >= 30 ? cg.append('text').attr('class', 'cell-text').attr('x', cw / 2).attr('y', ch / 2).attr('dy', '0.35em').attr('text-anchor', 'middle') : null;
          cells.push({ P, q, f, cg, rect, txt });
        });
      });
    });
    // shared scale legend
    const lg = svg.append('g').attr('transform', `translate(0,${nr * ph + 6})`);
    const gid = 'qgrad-' + el.id;
    const grad = svg.append('defs').append('linearGradient').attr('id', gid);
    d3.range(0, 1.01, 0.1).forEach((t) => grad.append('stop').attr('offset', t).attr('stop-color', plasma(t)));
    const lw = Math.min(260, W - 120);
    lg.append('text').attr('class', 'axis-tick').attr('x', 0).attr('y', 12).text('score at 7 min');
    lg.append('rect').attr('x', 96).attr('y', 3).attr('width', lw).attr('height', 10).attr('rx', 3).attr('fill', `url(#${gid})`);
    lg.append('text').attr('class', 'axis-tick').attr('x', 96).attr('y', 28).text('0');
    lg.append('text').attr('class', 'axis-tick').attr('x', 96 + lw).attr('y', 28).attr('text-anchor', 'end').text(fmt.int(max));
    function paint(animate) {
      cells.forEach((c, i) => {
        const r = v(c.P.a, c.q, c.f, c.P.s, cur);
        const fill = r ? color(r.score) : 'var(--surface-2)';
        (animate ? T(c.rect, 400) : c.rect).attr('fill', fill);
        if (c.txt) c.txt.style('fill', r ? BTB.autoText(fill) : 'var(--muted)').text(r ? fmt.int(r.score) : '–');
        c.cg.on('mouseenter focus', (ev) => tip.show(ev.type === 'focus' ? { target: ev.target } : ev, `<b>${LBL(c.P.a)} Q${c.q} F${c.f}</b>, ${/2/.test(c.P.s) ? '2-pass' : '1-pass'}, reports ${COMMS_LABEL[cur] || cur}<br>score ${r ? fmt.int(r.score) : '–'} · ticks ${r ? fmt.int(r.ticks) : '–'}`)).on('mouseleave blur', () => tip.hide());
      });
      svg.attr('aria-label', `${title}. Mean IARC score at 1,200 ticks by QUEUE (rows) and FALLBACK (columns), reports ${COMMS_LABEL[cur] || cur}.`);
    }
    paint(false);
    const tbl = [];
    algs.forEach((a) => sensors.forEach((s) => Qs.forEach((q) => Fs.forEach((f) => {
      const r = { cfg: `${LBL(a)} Q${q} F${f}`, s: /2/.test(s) ? '2-pass' : '1-pass' };
      commsLv.forEach((c) => { const x = v(a, q, f, s, c); r[c] = x ? x.score : null; });
      tbl.push(r);
    }))));
    ui.numbersTable(el, [{ key: 'cfg', label: 'Config' }, { key: 's', label: 'Sensor' }].concat(commsLv.map((c) => ({ key: c, label: COMMS_LABEL[c] || c, fmt: 'int' }))), tbl,
      { note: 'suite4 part Q: mean IARC score at 1,200 ticks, 20 seeds per cell. QUEUE = legs each drone holds; FALLBACK = spare legs. 40x150 field.' });
  }
  function renderQLines(el, ctx) {
    const rows = qRows();
    if (!rows.length) return missing(el, 'suite4.Q');
    const commsLv = COMMS_ORDER.filter((c) => rows.some((r) => r.comms === c));
    const sensors = Array.from(new Set(rows.map((r) => r.sensor)));
    const cfgs = [{ q: 1, f: 0, key: 'inflate', name: 'Q1 F0 (plain)' }, { q: 1, f: 12, key: 'inflate-q', name: 'Q1 F12' }, { q: 8, f: 12, key: 'inflate-q', name: 'Q8 F12', dash: '2 3', square: true }];
    const at = new Map(rows.filter((r) => r.alg === 'inflate').map((r) => [[r.Q, r.F, r.sensor, r.comms].join('|'), r]));
    const v = (q, f, s, c) => at.get([q, f, s, c].join('|'));
    const cheap = sensors.find((s) => /cheap|1/.test(s)) || sensors[0];
    const a = v(1, 0, cheap, 'p10'), b = v(1, 12, cheap, 'p10');
    const title = a && b ? `At reports every 10 ticks, plain Inflate scores ${fmt.int(a.score)}; queued Q1 F12 keeps ${fmt.int(b.score)}` : 'Score vs comms delay';
    resultTitle(el, title);
    const legend = document.createElement('div');
    legend.className = 'legend';
    legend.innerHTML = cfgs.map((c) => `<span class="lg"><svg width="26" height="12" aria-hidden="true"><line x1="1" x2="25" y1="6" y2="6" stroke="var(--inflate)" stroke-width="2" ${c.key === 'inflate' ? '' : `stroke-dasharray="${c.dash || '5 3'}"`}/>${c.square ? '<rect x="9" y="2" width="8" height="8" rx="1.5"' : '<circle cx="13" cy="6" r="4"'} fill="${c.key === 'inflate' ? 'var(--inflate)' : 'var(--surface)'}" stroke="var(--inflate)" stroke-width="2"/></svg><span>${c.name}</span></span>`).join('');
    el.appendChild(legend);
    const W = ctx.width, nc = W >= 560 ? sensors.length : 1, gap = 24;
    const fw = Math.floor((W - gap * (nc - 1)) / nc), fh = 226, m = { top: 26, right: 78, bottom: 40, left: 40 };
    const iw = fw - m.left - m.right, ih = fh - m.top - m.bottom, nr = Math.ceil(sensors.length / nc);
    const svg = d3.select(el).append('svg').attr('class', 'viz').attr('role', 'img').attr('viewBox', `0 0 ${W} ${nr * fh}`).attr('width', W).attr('height', nr * fh);
    const x = d3.scalePoint().domain(commsLv).range([0, iw]).padding(0.2);
    const y = d3.scaleLinear().domain([0, d3.max(rows.filter((r) => r.alg === 'inflate'), (r) => r.score)]).nice().range([ih, 0]);
    const tip = ui.tooltip();
    sensors.forEach((s, i) => {
      const g = svg.append('g').attr('transform', `translate(${(i % nc) * (fw + gap) + m.left},${Math.floor(i / nc) * fh + m.top})`);
      g.append('text').attr('class', 'facet-title').attr('x', -m.left + 2).attr('y', -10).text(`Inflate · ${/2/.test(s) ? '2-pass' : '1-pass'} sensor`);
      ui.axis(g, d3.axisLeft(y).ticks(4).tickSize(-iw).tickPadding(6), {}).attr('class', 'axis grid-axis');
      const xa = g.append('g').attr('class', 'axis').attr('transform', `translate(0,${ih})`);
      const narrow = iw < 330;
      commsLv.forEach((c) => xa.append('text').attr('x', x(c)).attr('y', 16).attr('text-anchor', 'middle').text(c === 'none' ? (narrow ? '0' : 'instant') : c.replace('p', narrow ? '' : 'every ')));
      if (narrow) xa.append('text').attr('class', 'axis-label').attr('x', iw).attr('y', 30).attr('text-anchor', 'end').text('ticks between reports');
      const ends = [];
      cfgs.forEach((c) => {
        const pts = commsLv.map((lv) => ({ lv, r: v(c.q, c.f, s, lv) })).filter((p) => p.r);
        g.append('path').datum(pts).attr('d', d3.line().x((p) => x(p.lv)).y((p) => y(p.r.score))).attr('fill', 'none').attr('stroke', 'var(--inflate)').attr('stroke-width', 2)
          .attr('stroke-dasharray', c.key === 'inflate' ? null : c.dash || '5 3');
        pts.forEach((p) => {
          const pg = g.append('g').attr('class', 'pt');
          const node = c.square ? pg.append('rect').attr('x', x(p.lv) - 4).attr('y', y(p.r.score) - 4).attr('width', 8).attr('height', 8).attr('rx', 1.5) : pg.append('circle').attr('cx', x(p.lv)).attr('cy', y(p.r.score)).attr('r', 4);
          node.attr('fill', c.key === 'inflate' ? 'var(--inflate)' : 'var(--surface)').attr('stroke', 'var(--inflate)').attr('stroke-width', 2);
          ui.hover(pg, () => `<b>Inflate ${c.name}</b>, reports ${COMMS_LABEL[p.lv]}<br>score ${fmt.int(p.r.score)} · ticks ${fmt.int(p.r.ticks)}`);
        });
        if (pts.length) { const l = pts[pts.length - 1]; ends.push({ x: x(l.lv), y: y(l.r.score), text: `${c.name} ${fmt.int(l.r.score)}` }); }
      });
      ui.directLabels(g, ends, { minGap: 12, top: 0, bottom: ih, dx: 8 });
    });
    setAria(el, title);
    const tbl = [];
    sensors.forEach((s) => cfgs.forEach((c) => { const r = { cfg: `Inflate ${c.name}`, s: /2/.test(s) ? '2-pass' : '1-pass' }; commsLv.forEach((lv) => { const x2 = v(c.q, c.f, s, lv); r[lv] = x2 ? x2.score : null; }); tbl.push(r); }));
    ui.numbersTable(el, [{ key: 'cfg', label: 'Config' }, { key: 's', label: 'Sensor' }].concat(commsLv.map((c) => ({ key: c, label: COMMS_LABEL[c], fmt: 'int' }))), tbl,
      { note: 'suite4 part Q, mean IARC score at 1,200 ticks, 20 seeds per point.' });
  }

  /* ================= Ch 13: drift bug hunt, before / after ================= */
  function renderBugHunt(el, ctx) {
    const p = BTB.get('driftFix.problems');
    if (!p || !p.classes) return missing(el, 'driftFix.problems');
    const NAME = { walk: ['walk crossings', 'declared path crosses an obstacle'], noAnswer: ['hangs', 'no answer by 20,000 ticks'], noPath: ['"no path" answers', 'declared no path though one exists (an outcome, not a bug)'] };
    const items = p.classes.map((k, i) => ({ k, name: (NAME[k] || [k])[0], desc: (NAME[k] || [k, ''])[1], before: num(p.before[i]), after: num(p.after[i]) })).filter((d) => NAME[d.k]);
    const w0 = items.find((d) => d.k === 'walk'), h0 = items.find((d) => d.k === 'noAnswer');
    const title = w0 && h0 ? `Walk crossings fell from ${fmt.int(w0.before)} to ${fmt.int(w0.after)} and hangs from ${fmt.int(h0.before)} to ${fmt.int(h0.after)}` : 'Drift fixes, before and after';
    resultTitle(el, title);
    const lg = document.createElement('div');
    lg.className = 'legend';
    lg.innerHTML = '<span class="lg"><svg width="12" height="12" aria-hidden="true"><rect x="0.5" y="0.5" width="11" height="11" rx="3" fill="var(--muted)" fill-opacity="0.55"/></svg><span>before (suite4 part M)</span></span><span class="lg"><svg width="12" height="12" aria-hidden="true"><rect x="0.5" y="0.5" width="11" height="11" rx="3" fill="var(--ink)"/></svg><span>after (the rerun)</span></span>';
    el.appendChild(lg);
    const W = ctx.width, rowH = 24, groupH = rowH * 2 + 14, m = { top: 6, right: 70, bottom: 28, left: W < 480 ? 100 : 130 };
    const H = items.length * groupH + m.top + m.bottom;
    const { g, w } = ui.svgBox(el, W, H, m);
    const x = d3.scaleLinear().domain([0, d3.max(items, (d) => Math.max(d.before || 0, d.after || 0))]).nice().range([0, w]);
    ui.axis(g, d3.axisBottom(x).ticks(Math.max(2, Math.floor(w / 80))).tickFormat(w < 300 ? d3.format('~s') : d3.format(',')).tickSize(-items.length * groupH).tickPadding(8), { y: items.length * groupH }).attr('class', 'axis grid-axis');
    items.forEach((d, i) => {
      const gy = i * groupH;
      g.append('text').attr('class', 'row-label').attr('x', -10).attr('y', gy + rowH).attr('dy', '0.35em').attr('text-anchor', 'end').text(d.name);
      [['before', 'var(--muted)', 0.55], ['after', 'var(--ink)', 0.9]].forEach(([key, col, op], j) => {
        const val = d[key] || 0, bh = 16, by = gy + j * rowH + (rowH - bh) / 2;
        const bw = Math.max(1.5, x(val));
        const bar = g.append('path').attr('d', barPath(0, by, bw, bh, 4)).attr('fill', col).attr('fill-opacity', op).attr('tabindex', 0);
        ui.hover(bar, () => `<b>${d.name}</b> ${key}: ${fmt.int(val)}<br>${d.desc}`);
        g.append('text').attr('class', 'dlabel' + (key === 'after' ? ' strong' : '')).attr('x', bw + 6).attr('y', by + bh / 2).attr('dy', '0.35em').text(fmt.int(val));
      });
    });
    setAria(el, title);
    ui.numbersTable(el, [{ key: 'name', label: 'Problem' }, { key: 'desc', label: 'Meaning' }, { key: 'before', label: 'Before (suite4 part M)', fmt: 'int' }, { key: 'after', label: 'After (suite4m-v2)', fmt: 'int' }], items,
      { note: `Problem runs out of ${fmt.int(BTB.get('driftFix.problems.meta.nBefore'))} (before) and ${fmt.int(BTB.get('driftFix.problems.meta.n'))} (after) part M runs.` });
  }
  /** Horizontal bar: square at the baseline, 4px rounded data end. */
  function barPath(x, y, w, h, r) {
    r = Math.min(r, w, h / 2);
    return `M${x},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h - r}Q${x + w},${y + h} ${x + w - r},${y + h}H${x}Z`;
  }

  /* ================= Ch 14: suite4m Morris heatmap + ranking ================= */
  const M_METHODS = ['bous', 'prunesweep', 'cuthunt', 'cuthunt-q', 'inflate', 'inflate-q'];
  function mRows() {
    const M = BTB.get('suite4m.M');
    if (!M || !M.methods) return [];
    const out = [];
    M.methods.forEach((m, i) => M.factors.forEach((f, j) => out.push({ method: m, factor: f, abs: num(M.tickMultAbs[i][j]), ori: num(M.tickMultOriented[i][j]), muStar: num(M.scoreMuStar[i][j]), mu: num(M.scoreMu[i][j]), n: num(M.n[i][j]) })));
    return out;
  }
  const mLabel = (m) => (m === 'inflate-q' ? 'queued Inflate' : m === 'cuthunt-q' ? 'queued cuthunt' : LBL(m));
  const mShort = (m) => (m === 'inflate-q' ? 'q. Inflate' : m === 'cuthunt-q' ? 'q. cuthunt' : m === 'prunesweep' ? 'prune' : LBL(m));
  function renderMorris(el, ctx) {
    const rows = mRows();
    if (!rows.length) return missing(el, 'suite4m.M');
    const methods = M_METHODS.filter((m) => rows.some((r) => r.method === m)).concat(Array.from(new Set(rows.map((r) => r.method))).filter((m) => !M_METHODS.includes(m)));
    const at = new Map(rows.map((r) => [r.method + '|' + r.factor, r]));
    const factors = Array.from(new Set(rows.map((r) => r.factor)))
      .sort((a, b) => d3.mean(methods, (m) => (at.get(m + '|' + b) || {}).abs || 1) - d3.mean(methods, (m) => (at.get(m + '|' + a) || {}).abs || 1));
    const ce = at.get('prunesweep|edge'), ie = at.get('inflate|edge'), ic = at.get('inflate|comms'), qc = at.get('inflate-q|comms');
    const title = ce && ie && ic && qc
      ? `The weak edge slows prunesweep x${ce.abs.toFixed(1)} but Inflate x${ie.abs.toFixed(1)}; limited comms costs Inflate x${ic.abs.toFixed(2)}, queued Inflate x${qc.abs.toFixed(2)}`
      : 'Which real-world factors cost each method the most time';
    resultTitle(el, title);
    let mode = 'ticks';
    const box = document.createElement('div');
    const tog = ui.toggle(el, [{ value: 'ticks', label: 'Time multiplier' }, { value: 'score', label: 'Score effect' }], mode, (v) => { mode = v; draw(); }, { label: 'Measure', prepend: false });
    tog.el.classList.add('chart-controls');
    const keyP = document.createElement('p');
    keyP.className = 'chart-note';
    el.appendChild(keyP);
    el.appendChild(box);
    function draw() {
      box.innerHTML = '';
      const ticks = mode === 'ticks';
      const vals = rows.map((r) => (ticks ? r.abs : r.muStar)).filter((v) => v != null);
      const lo = ticks ? 1 : 0, hi = d3.max(vals);
      const tnorm = ticks ? (v) => Math.log(v) / Math.log(hi) : (v) => v / hi;
      keyP.textContent = ticks
        ? 'Cell: mean factor by which one step of the setting multiplies ticks to proof. ▲ the setting slows the method on average, ▼ it speeds it up (oriented effect below 1x).'
        : 'Cell: mean absolute change in IARC score at 7 minutes per step (mu*). ▲ the score goes up on average, ▼ it goes down.';
      ui.heatmap(box, {
        rows: factors, cols: methods.map(ctx.width < 600 ? mShort : mLabel), width: ctx.width, rowLabelW: ctx.width < 480 ? 74 : 96, cellMin: 28, colLabelH: ctx.width < 600 ? 62 : 34,
        value: (ri, ci) => { const r = at.get(methods[ci] + '|' + factors[ri]); return r ? (ticks ? r.abs : r.muStar) : null; },
        color: (v) => plasma(Math.max(0, Math.min(1, tnorm(Math.max(lo, v))))),
        fmt: (v) => (ticks ? v.toFixed(1) + 'x' : v.toFixed(0)),
        tip: (ri, ci, v) => { const r = at.get(methods[ci] + '|' + factors[ri]) || {}; return `<b>${mLabel(methods[ci])}, ${factors[ri]}</b><br>time x${fmt.f2(r.abs)} (oriented x${fmt.f2(r.ori)})<br>score mu* ${fmt.f1(r.muStar)}, mu ${fmt.f1(r.mu)}`; },
      });
      // ▲/▼ glyphs in the top-right corner of each cell
      const svg = d3.select(box).select('svg');
      if (ctx.width < 600) { // rotate the column labels so they don't collide
        svg.select('g.axis').selectAll('text').each(function () { const t = d3.select(this); t.attr('text-anchor', 'start').attr('transform', `rotate(-45,${t.attr('x')},${t.attr('y')})`); });
      } else {
        svg.select('g.axis').selectAll('text').each(function (d, i) { const t = d3.select(this), words = t.text().split(' '); if (words.length > 1) { t.text(null); words.forEach((wd, k) => t.append('tspan').attr('x', t.attr('x')).attr('dy', k ? '1.1em' : `${-(words.length - 1) * 1.1}em`).text(wd)); } });
      }
      svg.selectAll('text.cell-text').each(function () { const t = d3.select(this); t.style('fill', t.attr('fill')); });
      svg.selectAll('g.cell').each(function (d) {
        const r = at.get(methods[d.ci] + '|' + factors[d.ri]);
        if (!r) return;
        const up = ticks ? r.ori > 1.0001 : r.mu > 0;
        const g = d3.select(this), rect = g.select('rect');
        const cw = +rect.attr('width');
        const fill = rect.attr('fill');
        g.append('text').attr('class', 'glyph').attr('x', cw - 2).attr('y', 9).attr('text-anchor', 'end').attr('font-size', 8).style('fill', BTB.autoText(fill)).text(up ? '▲' : '▼');
      });
      svg.attr('aria-label', `${title}. ${ticks ? 'Time multipliers' : 'Score effects'}: 13 factors by 6 methods.`);
    }
    draw();
    const tbl = factors.map((f) => { const r = { f }; methods.forEach((m) => { const x = at.get(m + '|' + f) || {}; r[m] = x.abs; r[m + 'o'] = x.ori; r[m + 's'] = x.muStar; }); return r; });
    ui.numbersTable(el, [{ key: 'f', label: 'Factor' }].concat(methods.flatMap((m) => [{ key: m, label: `${mLabel(m)} time x`, fmt: 'f2' }, { key: m + 'o', label: `${mLabel(m)} oriented`, fmt: 'f2' }, { key: m + 's', label: `${mLabel(m)} score mu*`, fmt: 'f1' }])), tbl,
      { note: 'suite4m-v2 Morris screening, 40 trajectories per method. Time multiplier = exp(mean |log ratio|) per step; oriented keeps the sign.' });
  }
  function renderRanking(el, ctx) {
    const rk = BTB.get('suite4m.ranking');
    if (!rk) return missing(el, 'suite4m.ranking');
    const list = (rk.methods || []).map((m, i) => ({ method: m, geo: num(rk.geoMean[i]), p90: num(rk.p90[i]), fastest: num(rk.fastest[i]), score: num(rk.meanScore1200 && rk.meanScore1200[i]) }))
      .filter((r) => r.geo != null).sort((a, b) => a.geo - b.geo);
    if (!list.length) return missing(el, 'suite4m.ranking per method');
    const best = list[0], worst = list[list.length - 1];
    const title = `Ranked by geometric-mean ratio to the best, ${mLabel(best.method)} leads at ${fmt.x(best.geo)}; ${mLabel(worst.method)} trails at ${fmt.x(worst.geo)}`;
    resultTitle(el, title);
    const keyRow = document.createElement('div');
    keyRow.className = 'legend';
    keyRow.innerHTML = '<span class="lg"><svg width="12" height="12" aria-hidden="true"><circle cx="6" cy="6" r="4.5" fill="var(--ink-2)"/></svg><span>geometric mean ratio to best</span></span><span class="lg"><svg width="12" height="12" aria-hidden="true"><circle cx="6" cy="6" r="4" fill="none" stroke="var(--ink-2)" stroke-width="2"/></svg><span>90th percentile</span></span>';
    el.appendChild(keyRow);
    const W = ctx.width, rowH = 32, narrow = W < 480, m = { top: 22, right: narrow ? 64 : 120, bottom: 30, left: narrow ? 104 : 124 };
    const H = list.length * rowH + m.top + m.bottom;
    const { g, w } = ui.svgBox(el, W, H, m);
    const x = d3.scaleLog().domain([1, d3.max(list, (d) => d.p90) * 1.1]).range([0, w]);
    ui.logAxis(g, x, { orient: 'bottom', kind: 'mult', size: list.length * rowH });
    g.append('text').attr('class', 'axis-tick').attr('x', w + 12).attr('y', -8).attr('text-anchor', 'start').text(narrow ? 'fastest' : 'fastest runs');
    list.forEach((d, i) => {
      const yy = i * rowH + rowH / 2, col = BTB.colorVar(d.method), q = /-q$/.test(d.method);
      g.append('text').attr('class', 'row-label').attr('x', -10).attr('y', yy).attr('dy', '0.35em').attr('text-anchor', 'end').text(mLabel(d.method));
      g.append('line').attr('x1', x(d.geo)).attr('x2', x(d.p90)).attr('y1', yy).attr('y2', yy).attr('stroke', col).attr('stroke-opacity', 0.5).attr('stroke-width', 3).attr('stroke-dasharray', q || d.method === 'bous' ? '5 3' : null);
      const pg = g.append('g').attr('class', 'pt');
      BTB.drawMarker(pg, d.method === 'inflate-q' ? 'queued inflate' : d.method, x(d.geo), yy, 6);
      pg.append('circle').attr('cx', x(d.p90)).attr('cy', yy).attr('r', 5).attr('fill', 'var(--surface)').attr('stroke', col).attr('stroke-width', 2);
      g.append('text').attr('class', 'dlabel').attr('x', x(d.geo)).attr('y', yy - 11).attr('text-anchor', 'middle').text(fmt.x(d.geo));
      g.append('text').attr('class', 'dlabel').attr('x', w + 12).attr('y', yy).attr('dy', '0.35em').text(fmt.int(d.fastest));
      ui.hover(pg, () => `<b>${mLabel(d.method)}</b><br>geometric mean ${fmt.x(d.geo)} · 90th percentile ${fmt.x(d.p90)}<br>fastest in ${fmt.int(d.fastest)} runs`);
    });
    setAria(el, title);
    ui.numbersTable(el, [{ key: 'm', label: 'Method' }, { key: 'geo', label: 'Geometric mean ratio', fmt: 'x' }, { key: 'p90', label: '90th percentile ratio', fmt: 'x' }, { key: 'fastest', label: 'Fastest runs', fmt: 'int' }],
      list.map((d) => ({ m: mLabel(d.method), geo: d.geo, p90: d.p90, fastest: d.fastest })), { note: `suite4m-v2 part M: ${fmt.int(rk.pairs)} world and seed pairs where all six methods have a run; ratio = ticks / the fastest method's ticks on that pair. ${rk.ties} ties for fastest go to the first method listed.` });
  }

  /* ================= OSPool sidebar ================= */
  const SUITE_ORDER = ['morris-v1', 'morris-v2', 'suite-v1', 'suite3-v1', 'suite2-v1', 'suite4-v1', 'suite4m-v2', 'gapfill-v1'];
  function suiteSizes() {
    const s = BTB.get('sizes') || {};
    return Object.keys(s).filter((k) => !k.startsWith('_') && s[k] && typeof s[k] === 'object')
      .sort((a, b) => String(s[a].submit).localeCompare(String(s[b].submit)) || SUITE_ORDER.indexOf(a) - SUITE_ORDER.indexOf(b))
      .map((k) => Object.assign({ suite: k }, s[k]));
  }
  /** 10th and 90th percentile from 60 s bins (last bin open-ended), linear inside a bin. */
  function histQ(h, p, bin) {
    const tot = d3.sum(h);
    if (!tot) return null;
    let acc = 0;
    for (let i = 0; i < h.length; i++) {
      if (acc + h[i] >= p * tot) return (i + (p * tot - acc) / h[i]) * bin;
      acc += h[i];
    }
    return h.length * bin;
  }
  function renderOsJobs(el, ctx) {
    const sz = suiteSizes().filter((s) => s.workMedianS != null);
    if (!sz.length) return missing(el, 'sizes[suite].workMedianS');
    const budget = 840, bin = 60;
    sz.forEach((s) => { s.lo = Array.isArray(s.workHist) ? histQ(s.workHist, 0.1, bin) : null; s.hi = Array.isArray(s.workHist) ? Math.min(histQ(s.workHist, 0.9, bin), s.workMaxS) : null; });
    const s3 = sz.find((s) => s.suite === 'suite3-v1'), s4 = sz.find((s) => s.suite === 'suite4-v1');
    const title = s3 && s4 ? `suite3 jobs worked a median of ${fmt.int(s3.workMedianS)} s of the ${budget} s budget; suite4 jobs, ${fmt.int(s4.workMedianS)} s` : `Job work time per suite against the ${budget} s budget`;
    resultTitle(el, title);
    const lg = document.createElement('div');
    lg.className = 'legend';
    lg.innerHTML = `<span class="lg"><svg width="22" height="10" aria-hidden="true"><line x1="1" x2="21" y1="5" y2="5" stroke="${plasma(0.3)}" stroke-width="6" stroke-opacity="0.45" stroke-linecap="round"/></svg><span>middle 80% of jobs</span></span><span class="lg"><svg width="12" height="12" aria-hidden="true"><circle cx="6" cy="6" r="4.5" fill="${plasma(0.3)}"/></svg><span>median</span></span><span class="lg"><svg width="12" height="12" aria-hidden="true"><line x1="6" x2="6" y1="1" y2="11" stroke="var(--ink-2)" stroke-width="2"/></svg><span>longest job</span></span>`;
    el.appendChild(lg);
    const W = ctx.width, rowH = 26, m = { top: 18, right: 20, bottom: 32, left: W < 480 ? 86 : 100 };
    const H = sz.length * rowH + m.top + m.bottom;
    const { g, w } = ui.svgBox(el, W, H, m);
    const x = d3.scaleLinear().domain([0, Math.max(budget * 1.1, d3.max(sz, (d) => d.workMaxS) * 1.03)]).nice().range([0, w]);
    ui.axis(g, d3.axisBottom(x).ticks(Math.max(3, Math.floor(w / 90))).tickSize(-sz.length * rowH).tickPadding(8).tickFormat((v) => v + ' s'), { y: sz.length * rowH }).attr('class', 'axis grid-axis');
    g.append('line').attr('class', 'limit-line').attr('x1', x(budget)).attr('x2', x(budget)).attr('y1', -8).attr('y2', sz.length * rowH);
    g.append('text').attr('class', 'limit-text').attr('x', x(budget) - 4).attr('y', -6).attr('text-anchor', 'end').text(`${budget} s budget`);
    const col = plasma(0.3);
    sz.forEach((d, i) => {
      const yy = i * rowH + rowH / 2;
      g.append('text').attr('class', 'row-label').attr('x', -10).attr('y', yy).attr('dy', '0.35em').attr('text-anchor', 'end').text(d.suite);
      const pg = g.append('g').attr('class', 'pt').attr('tabindex', 0);
      pg.append('rect').attr('x', 0).attr('y', yy - rowH / 2).attr('width', w).attr('height', rowH).attr('fill', 'transparent');
      if (d.lo != null) pg.append('line').attr('x1', x(d.lo)).attr('x2', x(d.hi)).attr('y1', yy).attr('y2', yy).attr('stroke', col).attr('stroke-width', 8).attr('stroke-linecap', 'round').attr('stroke-opacity', 0.45);
      pg.append('line').attr('x1', x(d.workMaxS)).attr('x2', x(d.workMaxS)).attr('y1', yy - 6).attr('y2', yy + 6).attr('stroke', 'var(--ink-2)').attr('stroke-width', 2);
      pg.append('circle').attr('cx', x(d.workMedianS)).attr('cy', yy).attr('r', 5).attr('fill', col).attr('stroke', 'var(--surface)').attr('stroke-width', 2);
      ui.hover(pg, () => `<b>${d.suite}</b> (${fmt.int(d.jobs)} jobs)<br>median ${fmt.int(d.workMedianS)} s · middle 80% ${fmt.int(d.lo)}-${fmt.int(d.hi)} s · longest ${fmt.int(d.workMaxS)} s`);
    });
    setAria(el, title);
    ui.numbersTable(el, [{ key: 'suite', label: 'Suite' }, { key: 'submit', label: 'Submitted (CST)' }, { key: 'jobs', label: 'Jobs', fmt: 'int' }, { key: 'lo', label: '10th pct (s)', fmt: 'int' }, { key: 'workMedianS', label: 'Median (s)', fmt: 'int' }, { key: 'hi', label: '90th pct (s)', fmt: 'int' }, { key: 'workMaxS', label: 'Longest (s)', fmt: 'int' }], sz,
      { note: 'Seconds each job spent running sims, from the job summaries (smoke jobs left out). Percentiles are read from 60 s bins.' });
  }
  function renderOsTime(el, ctx) {
    const sz = suiteSizes().filter((s) => s.workH != null && s.usefulH != null && (s.logs || s.jobs)).map((s) => {
      const n = s.logs || s.jobs + (s.smokeJobs || 0);
      return { suite: s.suite, work: (s.workH * 3600) / n, over: Math.max(0, ((s.usefulH - s.workH) * 3600) / n), n, workH: s.workH, usefulH: s.usefulH };
    });
    if (!sz.length) return missing(el, 'sizes[suite].workH / usefulH');
    sz.forEach((d) => { d.share = d.over / (d.work + d.over); });
    const worst = sz.slice().sort((a, b) => b.share - a.share)[0], best = sz.slice().sort((a, b) => a.share - b.share)[0];
    const title = `Transfer and start-up took ${fmt.pct(worst.share)} of each slot's time in ${worst.suite}, ${fmt.pct(best.share)} in ${best.suite}`;
    resultTitle(el, title);
    const shades = { work: plasma(0.3), over: plasma(0.78) };
    const lg = document.createElement('div');
    lg.className = 'legend';
    lg.innerHTML = [['work', 'running sims'], ['over', 'file transfer and start-up']].map(([k, n]) => `<span class="lg"><svg width="12" height="12" aria-hidden="true"><rect x="0.5" y="0.5" width="11" height="11" rx="3" fill="${shades[k]}"/></svg><span>${n}</span></span>`).join('');
    el.appendChild(lg);
    const W = ctx.width, rowH = 26, m = { top: 8, right: 58, bottom: 32, left: W < 480 ? 86 : 100 };
    const H = sz.length * rowH + m.top + m.bottom;
    const { g, w } = ui.svgBox(el, W, H, m);
    const x = d3.scaleLinear().domain([0, d3.max(sz, (d) => d.work + d.over)]).nice().range([0, w]);
    ui.axis(g, d3.axisBottom(x).ticks(Math.max(3, Math.floor(w / 90))).tickSize(-sz.length * rowH).tickPadding(8).tickFormat((v) => v + ' s'), { y: sz.length * rowH }).attr('class', 'axis grid-axis');
    sz.forEach((d, i) => {
      const bh = 16, yy = i * rowH + (rowH - bh) / 2;
      g.append('text').attr('class', 'row-label').attr('x', -10).attr('y', yy + bh / 2).attr('dy', '0.35em').attr('text-anchor', 'end').text(d.suite);
      const pg = g.append('g').attr('class', 'pt').attr('tabindex', 0);
      const xw = x(d.work), xt = x(d.work + d.over);
      pg.append('rect').attr('x', 0).attr('y', yy).attr('width', Math.max(1, xw - (d.over > 0 ? 1 : 0))).attr('height', bh).attr('fill', shades.work);
      if (xt - xw > 2) pg.append('path').attr('d', barPath(xw + 1, yy, xt - xw - 1, bh, 4)).attr('fill', shades.over);
      g.append('text').attr('class', 'dlabel').attr('x', xt + 6).attr('y', yy + bh / 2).attr('dy', '0.35em').text(fmt.pct(d.share));
      ui.hover(pg, () => `<b>${d.suite}</b><br>per job: ${fmt.int(d.work)} s of sims + ${fmt.int(d.over)} s of transfer and start-up`);
    });
    setAria(el, title);
    ui.numbersTable(el, [{ key: 'suite', label: 'Suite' }, { key: 'n', label: 'Jobs incl. smoke', fmt: 'int' }, { key: 'work', label: 'Sims per job (s)', fmt: 'int' }, { key: 'over', label: 'Transfer + start-up per job (s)', fmt: 'int' }, { key: 'share', label: 'Overhead share', fmt: 'pct' }, { key: 'usefulH', label: 'Useful wall hours', fmt: 'f1' }], sz,
      { note: 'Per job averages. Useful wall hours run from the last input transfer to the end of the job; the gap to the sim seconds is transfer and start-up. Time waiting in the queue is not in the job logs data, so it is not shown.' });
  }

  /* ================= registration ================= */
  const REG = [
    ['chart-ch9-dose', renderDose],
    ['chart-ch9-oneoff', renderOneOff],
    ['chart-ch10-winners', (el, c) => renderTiles(el, c, 'suite2.H', 'suite2.T', 'suite2 parts H and T')],
    ['chart-ch10-ratios', (el, c) => renderRatioDumbbells(el, c, 'suite2.H', 'suite2.T', 'suite2 parts H and T')],
    ['chart-ch11-drift', renderDriftArrows],
    ['chart-ch12-winners', (el, c) => renderTiles(el, c, 'suite4.S', 'suite4.ST', 'suite4 parts S and ST')],
    ['chart-ch12-ratios', (el, c) => renderRatioDumbbells(el, c, 'suite4.S', 'suite4.ST', 'suite4 parts S and ST')],
    ['chart-ch12-queue-heatmap', renderQ],
    ['chart-ch12-comms', renderQLines],
    ['chart-ch13-bugs', renderBugHunt],
    ['chart-ch14-heatmap', renderMorris],
    ['chart-ch14-ranking', renderRanking],
    ['chart-ospool-jobs', renderOsJobs],
    ['chart-ospool-time', renderOsTime],
  ];
  function boot() { REG.forEach(([id, fn]) => { if (document.getElementById(id)) BTB.chart(id, fn); }); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
