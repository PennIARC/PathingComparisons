/* BetterThanBous test history: hero timeline, story graph, current-pick strip, charts for chapters 0-8,
 * and the named numbers (BTB.nums) quoted in the chapter text. */
(function () {
  'use strict';
  const BTB = window.BTB;
  const d3 = window.d3;
  if (!BTB || !d3) { console.error('charts_early: BTB or d3 missing'); return; }
  const { ui, fmt } = BTB;
  const numbersTable = ui.numbersTable;
  const D = BTB.data || {};

  /* ======================= story graph (static, from the record) ======================= */
  // col = position along the story; row = lane (0 main, -1 branch above, 1 side nodes below)
  const STORY = {
    nodes: [
      { id: 'a', ch: 0, label: 'Artifact sim', col: 0, row: 0 },
      { id: 'c1', ch: 1, label: 'Simple sim', col: 1, row: 0 },
      { id: 'c2', ch: 2, label: 'Tune Inflate', col: 2, row: 0 },
      { id: 'c3', ch: 3, label: 'Ablation', col: 3, row: 0 },
      { id: 'c4', ch: 4, label: 'Rounds 1-2', col: 4, row: 0 },
      { id: 'c5', ch: 5, label: 'Morris v1, v2', col: 5, row: 0, os: true },
      { id: 'c6', ch: 6, label: 'suite-v1', col: 6, row: 0, os: true },
      { id: 'c7', ch: 7, label: 'Lane hybrid', col: 7, row: -1, dead: true },
      { id: 'c10', ch: 10, label: 'suite2', col: 8, row: -1, os: true },
      { id: 'c8', ch: 8, label: '2027 rules', col: 7, row: 0 },
      { id: 'c9', ch: 9, label: 'suite3', col: 8, row: 0, os: true },
      { id: 'c11', ch: 11, label: 'Fix-ups', col: 9, row: 0 },
      { id: 'c12', ch: 12, label: 'suite4', col: 10, row: 0, os: true },
      { id: 'c13', ch: 13, label: 'Drift bug hunt', col: 11, row: 0 },
      { id: 'c14', ch: 14, label: 'Morris rerun', col: 12, row: 0, os: true },
      { id: 'c15', ch: 15, label: 'Now', col: 13, row: 0 },
      // side nodes: bugs and dead-end fixes
      { id: 'b2', ch: 2, label: 'parked-drone hangs', col: 2, row: 1, bug: true },
      { id: 'b5', ch: 5, label: 'livelocks', col: 5, row: 1, bug: true },
      { id: 'b9', ch: 9, label: 'rare hangs', col: 8, row: 1, bug: true },
      { id: 'd1', ch: 11, label: 'spread belief', col: 9, row: 1, dead: true, small: true },
      { id: 'd2', ch: 11, label: 'mine candidates', col: 9, row: 1.6, dead: true, small: true },
      { id: 'b12', ch: 12, label: 'drift bugs', col: 10, row: 1, bug: true },
    ],
    edges: [
      ['a', 'c1'], ['c1', 'c2'], ['c2', 'c3'], ['c3', 'c4'], ['c4', 'c5'], ['c5', 'c6'],
      ['c6', 'c7', 'hybrid?'], ['c7', 'c10', 'static switch'], ['c6', 'c10', 'bad losses?'], ['c6', 'c8', 'real world?'],
      ['c8', 'c9'], ['c9', 'c11', 'hangs, comms, drift'], ['c10', 'c12', 'more seeds'], ['c11', 'c12'],
      ['c12', 'c13', 'part M broken'], ['c13', 'c14'], ['c14', 'c15'],
      ['c2', 'b2', null, 'side'], ['c5', 'b5', null, 'side'], ['c9', 'b9', null, 'side'], ['b9', 'c11', null, 'side'],
      ['c11', 'd1', null, 'side'], ['d1', 'd2', null, 'side'], ['c12', 'b12', null, 'side'], ['b12', 'c13', null, 'side'],
    ],
  };

  function goTo(ch) {
    const el = document.getElementById('ch-' + ch);
    if (el) el.scrollIntoView({ behavior: BTB.reducedMotion() ? 'auto' : 'smooth', block: 'start' });
  }

  BTB.chart('chart-story-graph', (el, { width }) => {
    const vertical = width < 620;
    const nodes = STORY.nodes.map((n) => Object.assign({}, n));
    const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
    const maxCol = d3.max(nodes, (n) => n.col);
    let W, H, px, py;
    if (!vertical) {
      W = Math.max(width, 980);
      const colW = (W - 120) / maxCol;
      H = 300;
      px = (n) => 60 + n.col * colW;
      py = (n) => 120 + n.row * (n.row > 0 ? 84 : 80);
    } else {
      W = width;
      const rowH = 54;
      H = maxCol * rowH + 70;
      px = (n) => (n.row === 0 ? W * 0.36 : n.row < 0 ? W * 0.14 : W * 0.7 + (n.row > 1 ? 0 : 0));
      py = (n) => 28 + n.col * rowH + (n.row > 1 ? 22 : 0);
    }
    nodes.forEach((n) => { n.x = px(n); n.y = py(n); });
    const holder = document.createElement('div');
    holder.className = vertical ? '' : 'scroll-x';
    el.appendChild(holder);
    const { svg, g } = ui.svgBox(holder, W, H, { top: 0, left: 0, right: 0, bottom: 0 });
    svg.attr('aria-label', 'Story graph: each test and the finding that prompted the next one.');
    const defs = svg.append('defs');
    defs.append('marker').attr('id', 'sg-arrow').attr('viewBox', '0 0 8 8').attr('refX', 7).attr('refY', 4)
      .attr('markerWidth', 7).attr('markerHeight', 7).attr('orient', 'auto')
      .append('path').attr('d', 'M0,0 L8,4 L0,8 z').attr('fill', 'var(--muted)');
    const eg = g.append('g');
    STORY.edges.forEach(([a, b, lab, kind]) => {
      const s = byId[a], t = byId[b];
      const side = kind === 'side';
      let d;
      if (!vertical) {
        const mx = (s.x + t.x) / 2;
        d = s.row === t.row ? `M${s.x},${s.y} L${t.x},${t.y}` : `M${s.x},${s.y} C${mx},${s.y} ${mx},${t.y} ${t.x},${t.y}`;
      } else {
        const my = (s.y + t.y) / 2;
        d = s.x === t.x ? `M${s.x},${s.y} L${t.x},${t.y}` : `M${s.x},${s.y} C${s.x},${my} ${t.x},${my} ${t.x},${t.y}`;
      }
      const p = eg.append('path').attr('d', d).attr('fill', 'none')
        .attr('stroke', side ? 'var(--line)' : t.dead ? 'var(--muted)' : 'var(--ink-2)')
        .attr('stroke-width', side ? 1.5 : 2).attr('stroke-dasharray', side || t.dead ? '4 3' : null)
        .attr('opacity', side ? 1 : 0.7);
      if (!side) p.attr('marker-end', 'url(#sg-arrow)');
      // shorten line end to node edge via path length trick
      const node = p.node();
      if (!side && node.getTotalLength) {
        const L = node.getTotalLength();
        p.attr('stroke-dasharray', t.dead ? '4 3' : `${Math.max(0, L - 14)} ${L}`);
      }
      if (lab) { t.why = (t.why ? t.why + '; ' : '') + lab; }
    });
    const ng = g.append('g').selectAll('g').data(nodes).join('g')
      .attr('transform', (n) => `translate(${n.x},${n.y})`).style('cursor', 'pointer')
      .attr('role', 'link').attr('aria-label', (n) => `Chapter ${n.ch}: ${n.label}`);
    ng.each(function (n) {
      const s = d3.select(this);
      if (n.bug) {
        s.append('rect').attr('x', -6).attr('y', -6).attr('width', 12).attr('height', 12).attr('rx', 2).attr('transform', 'rotate(45)')
          .attr('fill', 'var(--surface)').attr('stroke', 'var(--miss)').attr('stroke-width', 2);
        s.append('text').attr('y', 0).attr('dy', '0.35em').attr('text-anchor', 'middle').attr('fill', 'var(--miss)').style('font', '700 9px var(--font-mono)').text('!');
      } else if (n.small) {
        s.append('circle').attr('r', 5).attr('fill', 'var(--surface)').attr('stroke', 'var(--muted)').attr('stroke-width', 1.5).attr('stroke-dasharray', '2 2');
      } else {
        s.append('circle').attr('r', 13).attr('fill', n.dead ? 'var(--surface-2)' : n.os ? 'var(--accent)' : 'var(--surface)')
          .attr('stroke', n.dead ? 'var(--muted)' : 'var(--accent)').attr('stroke-width', 2).attr('stroke-dasharray', n.dead ? '3 2' : null);
        s.append('text').attr('dy', '0.35em').attr('text-anchor', 'middle')
          .attr('fill', n.os && !n.dead ? 'var(--surface)' : n.dead ? 'var(--muted)' : 'var(--accent)')
          .style('font', '600 11px var(--font-mono)').text(n.ch);
      }
      const t = s.append('text').attr('class', 'dlabel').style('font-size', n.bug || n.small ? '11px' : '12px')
        .style('fill', n.dead || n.small ? 'var(--muted)' : n.bug ? 'var(--miss)' : 'var(--ink)');
      if (n.dead && !n.small) t.style('text-decoration', 'line-through');
      if (vertical) t.attr('x', n.bug || n.small ? 12 : 20).attr('dy', '0.35em').attr('text-anchor', 'start');
      else if (n.row < 0) t.attr('y', -22).attr('text-anchor', 'middle');
      else if (n.bug || n.small) t.attr('y', 20).attr('text-anchor', 'middle');
      else t.attr('y', n.col % 2 ? 46 : 30).attr('text-anchor', 'middle');
      if (!vertical && n.row === 0 && n.col % 2) s.insert('line', ':first-child').attr('x1', 0).attr('x2', 0).attr('y1', 14).attr('y2', 35).attr('stroke', 'var(--line)');
      t.text(n.label);
      if (vertical && n.row < 0) t.attr('x', 0).attr('y', -18).attr('text-anchor', 'middle');
    });
    ng.attr('tabindex', 0).on('click', (ev, n) => goTo(n.ch)).on('keydown', (ev, n) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); goTo(n.ch); } });
    ui.hover(ng, (n) => `<b>Chapter ${n.ch}</b> · ${n.label}${n.dead ? '<br>dead end' : ''}${n.bug ? '<br>bug found and fixed' : ''}${n.os ? '<br>ran on OSPool' : ''}${n.why ? '<br>prompted by: ' + n.why : ''}`);
    // key
    const key = document.createElement('div');
    key.className = 'legend';
    key.innerHTML = '<span class="lg"><svg width="14" height="14"><circle cx="7" cy="7" r="6" fill="var(--accent)"/></svg>OSPool suite</span>' +
      '<span class="lg"><svg width="14" height="14"><circle cx="7" cy="7" r="6" fill="var(--surface)" stroke="var(--accent)" stroke-width="2"/></svg>local test or design</span>' +
      '<span class="lg"><svg width="14" height="14"><circle cx="7" cy="7" r="6" fill="var(--surface-2)" stroke="var(--muted)" stroke-width="2" stroke-dasharray="3 2"/></svg>dead end</span>' +
      '<span class="lg"><svg width="14" height="14"><rect x="3" y="3" width="8" height="8" transform="rotate(45 7 7)" fill="var(--surface)" stroke="var(--miss)" stroke-width="2"/></svg>bug found</span>';
    el.insertBefore(key, el.firstChild);
  });

  /* ======================= current pick strip ======================= */
  const PICKS = [
    { ch: 1, chs: 'Ch 1-2', method: 'bous', text: 'bous', why: 'perfect sensing, one pass per cell' },
    { ch: 3, chs: 'Ch 3', method: 'inflate', text: 'Inflate', why: 'when cells need 2+ passes' },
    { ch: 6, chs: 'Ch 5-6', method: 'prunesweep', text: 'prunesweep / Inflate', why: 'by cell cost: cheap or expensive sensing', split: 'inflate' },
    { ch: 10, chs: 'Ch 9-10', method: 'prunesweep', text: 'prunesweep', why: 'mildest worst case; robust default' },
    { ch: 14, chs: 'Ch 14', method: 'inflate-queued', text: 'queued Inflate', why: 'under combined real-world problems' },
  ];
  BTB.chart('chart-current-pick', (el) => {
    const ol = document.createElement('ol');
    ol.className = 'pick-strip';
    PICKS.forEach((p, i) => {
      const li = document.createElement('li');
      const sw = p.split
        ? `<span class="pk-sw" style="background:linear-gradient(90deg, var(--${BTB.baseMethod(p.method)}) 50%, var(--${p.split}) 50%)"></span>`
        : `<span class="pk-sw${BTB.isQueued(p.method) ? ' hollow' : ''}" style="--c:${BTB.colorVar(p.method)}"></span>`;
      li.innerHTML = `<a href="#ch-${p.ch}">${sw}<span class="pk-ch">${p.chs}</span><b>${p.text}</b><span class="pk-why">${p.why}</span></a>`;
      if (i === PICKS.length - 1) li.className = 'now';
      ol.appendChild(li);
    });
    el.appendChild(ol);
  });

  /* ======================= helpers ======================= */
  const has = (v) => v !== undefined && v !== null;
  function noData(el, what) {
    const p = document.createElement('p');
    p.className = 'no-data';
    p.textContent = 'Data for this chart is not in data.json yet' + (what ? ` (${what})` : '') + '.';
    el.appendChild(p);
  }
  /** Turn a columnar block {cols:[...], rows:[[...]]} or {key:[...]} into row objects. */
  function rowsOf(block) {
    if (!block) return [];
    if (Array.isArray(block)) return block;
    if (block.cols && block.rows) return block.rows.map((r) => Object.fromEntries(block.cols.map((c, i) => [c, r[i]])));
    const keys = Object.keys(block).filter((k) => Array.isArray(block[k]));
    if (!keys.length) return [];
    const n = block[keys[0]].length;
    return d3.range(n).map((i) => Object.fromEntries(keys.map((k) => [k, block[k][i]])));
  }
  BTB.rowsOf = BTB.rowsOf || rowsOf;

  /** Horizontal bar chart: rows [{label, key, value, sub?}] sharing one x scale. */
  function hbars(el, width, rows, o) {
    o = Object.assign({ barH: 22, gap: 10, labelW: 120, fmt: fmt.int, xType: 'linear', valueLabel: true, groupGap: 14 }, o || {});
    const labelW = ui.labelWidth(rows.map((r) => r.label), width, { max: o.labelW });
    let y = 0;
    const pos = rows.map((r) => { if (r.groupStart && y > 0) y += o.groupGap; const p = y; y += o.barH + o.gap; return p; });
    const H = y + 28;
    const { g, w } = ui.svgBox(el, width, H, { top: 4, left: labelW, right: 56, bottom: 24 });
    const max = o.max || d3.max(rows, (r) => r.value) * 1.05;
    const x = o.xType === 'log' ? d3.scaleLog().domain(o.domain || [d3.min(rows, (r) => r.value) * 0.8, max]).range([0, w])
      : d3.scaleLinear().domain([0, max]).nice().range([0, w]);
    if (o.xType === 'log') ui.logAxis(g, x, { orient: 'bottom', kind: o.kind || 'ticks', size: H - 28 });
    else ui.axis(g, d3.axisBottom(x).ticks(Math.max(3, Math.floor(w / 90))).tickFormat(o.tickFmt || fmt.int).tickSize(-(H - 28)).tickPadding(8), { y: H - 28 }).attr('class', 'axis grid-axis');
    if (o.limit !== false && o.xType !== 'log') ui.limitLine(g, x, { orient: 'bottom', size: H - 28 });
    const bg = g.selectAll('g.bar').data(rows).join('g').attr('class', 'bar').attr('transform', (r, i) => `translate(0,${pos[i]})`);
    const x0 = o.xType === 'log' ? 0 : x(0);
    bg.append('path').attr('d', (r) => roundedBar(x0, 0, Math.max(1, x(r.value) - x0), o.barH, 4))
      .attr('fill', (r) => (r.hollow ? 'var(--surface)' : r.color || BTB.colorVar(r.key)))
      .attr('stroke', (r) => (r.hollow ? r.color || BTB.colorVar(r.key) : 'none')).attr('stroke-width', 2)
      .attr('stroke-dasharray', (r) => (r.dash ? '4 3' : null));
    bg.append('text').attr('class', 'row-label').attr('x', -10).attr('y', o.barH / 2).attr('dy', '0.35em').attr('text-anchor', 'end').text((r) => r.label);
    if (o.valueLabel) bg.append('text').attr('class', 'val').attr('x', (r) => x(r.value) + 6).attr('y', o.barH / 2).attr('dy', '0.35em').text((r) => o.fmt(r.value));
    bg.append('rect').attr('x', -labelW).attr('y', -o.gap / 2).attr('width', w + labelW).attr('height', o.barH + o.gap).attr('fill', 'transparent');
    ui.hover(bg, o.tip || ((r) => `<b>${r.label}</b><br>${o.fmt(r.value)}${r.sub ? '<br>' + r.sub : ''}`));
    return { x, g, w };
  }
  /** Bar path with 4px rounded data end (right side), anchored at the baseline. */
  function roundedBar(x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    return `M${x},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h - r} Q${x + w},${y + h} ${x + w - r},${y + h} H${x} Z`;
  }
  BTB.ui.roundedBar = BTB.ui.roundedBar || roundedBar;
  BTB.ui.hbars = BTB.ui.hbars || hbars;

  const L = D.local || {};
  const S = D.sizes || {};
  const sum = (a) => a.reduce((x, y) => x + (y || 0), 0);
  const MAPNAME = { 'GridTesting (2.25%)': 'uniform 2.25%', 'dense (5%)': 'uniform 5%', 'clustered (5%)': 'clustered 5%' };
  const mapName = (m) => MAPNAME[m] || m;
  const methodsEnum = (D.enums && D.enums.method) || [];
  const densEnum = (D.enums && D.enums.density) || ['2.25%', '5%'];

  /** Controls row placed above a chart, kept across redraws by state captured in closures. */
  function controls(el) { const c = document.createElement('div'); c.className = 'controls'; el.appendChild(c); return c; }

  /* ======================= hero timeline ======================= */
  const parseT = d3.timeParse('%Y-%m-%d %H:%M');
  function heroEvents() {
    const ev = [];
    const add = (o) => { if (o.runs && o.t) ev.push(o); };
    const fb = L.firstBench || {};
    add({ ch: 1, label: 'first benchmark', t: '2026-11-21 15:30', runs: sum([fb.b_t0, fb.b_t2].map((b) => b && b.meta && b.meta.n)), local: true });
    add({ ch: 2, label: '361-config grid', t: '2026-11-21 17:30', runs: L.grid361 && L.grid361.meta.n, local: true });
    add({ ch: 3, label: 'ablation', t: '2026-11-21 21:00', runs: L.ablation && L.ablation.meta.n, local: true });
    const R = L.rounds || {};
    add({ ch: 4, label: 'round 1', t: '2026-11-21 21:20', runs: R.round1 && R.round1.meta.n, local: true });
    add({ ch: 4, label: 'round 2', t: '2026-11-21 21:45', runs: R.round2 && R.round2.meta.n, local: true });
    add({ ch: 7, label: 'round 3 (hybrid)', t: '2026-11-22 00:33', runs: R.round3 && R.round3.meta.n, local: true });
    const df = D.driftFix || {};
    add({ ch: 11, label: 'drift grid', t: '2026-11-22 18:30', runs: df.driftGrid && df.driftGrid.meta.n, local: true });
    if (df.reruns) add({ ch: 13, label: 'bug-hunt reruns', t: '2026-11-23 02:40', runs: sum(Object.keys(df.reruns).filter((k) => k !== 'meta').map((k) => df.reruns[k].n)), local: true });
    const OS = [['morris-v1', 5, 'Morris v1'], ['morris-v2', 5, 'Morris v2'], ['suite-v1', 6, 'suite-v1'], ['suite3-v1', 9, 'suite3'],
      ['suite2-v1', 10, 'suite2'], ['suite4-v1', 12, 'suite4'], ['suite4m-v2', 14, 'Morris rerun'], ['gapfill-v1', 2, 'gapfill']];
    OS.forEach(([k, ch, label]) => { const s = S[k]; if (s) add({ ch, label, t: s.submit, runs: s.rows, tasks: s.tasks, hours: s.usefulH, os: true, suite: k }); });
    ev.forEach((e) => { e.date = parseT(e.t); });
    return ev.filter((e) => e.date).sort((a, b) => a.date - b.date);
  }
  BTB.chart('chart-hero-timeline', (el, { width }) => {
    const ev = heroEvents();
    if (!ev.length) return noData(el, 'sizes');
    const narrow = width < 560;
    const H = narrow ? 300 : 290;
    const { g, w, h } = ui.svgBox(el, width, H, { top: narrow ? 110 : 70, left: 44, right: 12, bottom: 34 });
    const x = d3.scaleTime().domain([parseT('2026-11-21 14:00'), parseT('2026-11-23 15:00')]).range([0, w]);
    const y = d3.scaleLog().domain([50, 100000]).range([h, 0]);
    // y grid
    const yt = [100, 1000, 10000, 100000];
    const gg = g.append('g').attr('class', 'grid');
    yt.forEach((v) => gg.append('line').attr('x1', 0).attr('x2', w).attr('y1', y(v)).attr('y2', y(v)));
    g.append('g').attr('class', 'axis').selectAll('text').data(yt).join('text')
      .attr('x', -8).attr('y', (v) => y(v)).attr('dy', '0.35em').attr('text-anchor', 'end').text((v) => (v >= 1000 ? v / 1000 + 'k' : v));
    g.append('text').attr('class', 'axis-label').attr('x', -40).attr('y', -12).text('runs (log)');
    // night bands
    const nights = [['2026-11-21 19:00', '2026-11-22 07:00'], ['2026-11-22 19:00', '2026-11-23 07:00']];
    nights.forEach(([a, b]) => g.insert('rect', ':first-child').attr('x', x(parseT(a))).attr('width', x(parseT(b)) - x(parseT(a)))
      .attr('y', 0).attr('height', h).attr('fill', 'var(--surface-2)').attr('opacity', 0.55));
    // day ticks
    const ax = d3.axisBottom(x).ticks(d3.timeHour.every(narrow ? 12 : 6)).tickFormat((d) => (d.getHours() === 0 ? d3.timeFormat('%b %-d')(d) : d3.timeFormat('%H:%M')(d))).tickSize(4).tickPadding(6);
    ui.axis(g, ax, { y: h });
    // bars (nudge equal timestamps apart)
    const bw = narrow ? 6 : 9;
    const seen = {};
    ev.forEach((e) => { const k = Math.round(x(e.date) / bw); e.off = (seen[k] = (seen[k] || 0) + 1) - 1; e.px = x(e.date) + e.off * (bw + 2); });
    const bars = g.selectAll('g.tb').data(ev).join('g').attr('class', 'tb').style('cursor', 'pointer')
      .attr('transform', (e) => `translate(${e.px - bw / 2},0)`);
    bars.append('path').attr('d', (e) => {
      const top = y(e.runs), r = 3;
      return `M0,${h} V${top + r} Q0,${top} ${r},${top} H${bw - r} Q${bw},${top} ${bw},${top + r} V${h} Z`;
    }).attr('fill', (e) => (e.os ? 'var(--accent)' : 'var(--surface)')).attr('stroke', (e) => (e.os ? 'none' : 'var(--ink-2)')).attr('stroke-width', 1.5);
    bars.append('rect').attr('x', -4).attr('width', bw + 8).attr('y', 0).attr('height', h).attr('fill', 'transparent');
    bars.on('click', (ev_, e) => goTo(e.ch)).on('keydown', (ev_, e) => { if (ev_.key === 'Enter') goTo(e.ch); });
    ui.hover(bars, (e) => `<b>${e.label}</b> · chapter ${e.ch}<br>${fmt.int(e.runs)} runs${e.os ? ` on OSPool<br>${fmt.f1(e.hours)} useful CPU-hours` : ', local'}<br><span class="k">${d3.timeFormat('%b %-d, %H:%M')(e.date)}${e.local ? ' (approx.)' : ''}</span>`);
    // labels: OSPool suites and the bigger local tests, rotated
    const cand = ev.filter((e) => e.os || (!narrow && e.runs >= 1000 && !ev.some((o) => o.os && Math.abs(o.px - e.px) < 40)));
    const lab = [];
    cand.forEach((e) => {
      const last = lab[lab.length - 1];
      if (last && e.px - last.px < (narrow ? 14 : 30) && last.os === !!e.os) { last.text += ', ' + e.label.replace(/^Morris /, '').replace(/^round /, ''); if (e.runs > last.runs) last.runs = e.runs; }
      else lab.push({ px: e.px, runs: e.runs, os: !!e.os, text: e.label });
    });
    g.append('g').selectAll('text').data(lab).join('text').attr('class', 'dlabel')
      .attr('text-anchor', (e) => (!narrow && e.px > w - 150 ? 'end' : 'start'))
      .attr('transform', (e) => (narrow ? `translate(${e.px + 2},${y(e.runs) - 5}) rotate(-75)` : e.px > w - 150 ? `translate(${e.px - 3},${y(e.runs) - 6}) rotate(40)` : `translate(${e.px + 3},${y(e.runs) - 6}) rotate(-40)`))
      .style('font-size', narrow ? '10px' : '11.5px').style('fill', (e) => (e.os ? 'var(--ink)' : 'var(--ink-2)')).text((e) => e.text);
    const key = document.createElement('div');
    key.className = 'legend';
    key.innerHTML = '<span class="lg"><svg width="12" height="12"><rect x="1" y="1" width="10" height="10" rx="2" fill="var(--accent)"/></svg>OSPool suite</span>' +
      '<span class="lg"><svg width="12" height="12"><rect x="1.5" y="1.5" width="9" height="9" rx="2" fill="var(--surface)" stroke="var(--ink-2)" stroke-width="1.5"/></svg>local test (time approximate)</span>' +
      '<span class="lg"><svg width="12" height="12"><rect x="1" y="1" width="10" height="10" fill="var(--surface-2)"/></svg>night, 19:00 to 07:00</span>';
    el.insertBefore(key, el.firstChild);
    numbersTable(el, [{ key: 'label', label: 'Test' }, { key: 'ch', label: 'Chapter' }, { key: 'when', label: 'Started (CST)' },
      { key: 'runs', label: 'Runs', fmt: 'int' }, { key: 'where', label: 'Where' }],
    ev.map((e) => ({ label: e.label, ch: e.ch, when: e.t + (e.local ? ' (approx.)' : ''), runs: e.runs, where: e.os ? 'OSPool' : 'local' })));
  });

  /* ======================= Ch 1 ======================= */
  function benchRows(b) {
    if (!b) return [];
    return b.map.map((m, i) => ({ map: m, alg: b.alg[i], ticks: b.ticksAvg[i], optimal: b.optimal[i], of: b.of[i], p90: b.p90[i] }));
  }
  BTB.chart('chart-ch1-bench', (el, { width }) => {
    const fb = L.firstBench;
    if (!fb || !fb.b_t0) return noData(el, 'local.firstBench');
    const rows = benchRows(fb.b_t0);
    const order = ['bous', 'inflate'];
    const maps = [...new Set(rows.map((r) => r.map))];
    const bars = [];
    maps.forEach((m) => order.forEach((a, j) => {
      const r = rows.find((q) => q.map === m && q.alg === a);
      if (r) bars.push({ label: BTB.label(a), key: a, value: r.ticks, group: mapName(m), groupStart: j === 0, hollow: a === 'bous', sub: `${mapName(m)} · 90th percentile ${r.p90}` });
    }));
    groupedBars(el, width, bars, { fmt: fmt.int, limit: true });
    numbersTable(el, [{ key: 'map', label: 'Map', value: (r) => mapName(r.map) }, { key: 'alg', label: 'Planner' }, { key: 'ticks', label: 'Mean ticks', fmt: 'int' },
      { key: 'p90', label: '90th pct', fmt: 'int' }], rows, { caption: `${fb.b_t0.meta.seeds} seeds per row, turns free, 40x${fb.b_t0.meta.height} field` });
  });
  /** hbars with small group headings above each group. */
  function groupedBars(el, width, bars, o) {
    o = Object.assign({ barH: 20, gap: 6, groupGap: 30 }, o || {});
    const res = hbars(el, width, bars, o);
    const pos = [];
    let y = 0;
    bars.forEach((r) => { if (r.groupStart && y > 0) y += o.groupGap; else if (r.groupStart) y += 0; pos.push(y); y += o.barH + o.gap; });
    // group headings (shift whole chart down by heading space: done via groupGap; first group heading sits in top margin)
    const svg = d3.select(el).select('svg:last-of-type');
    const top = 18;
    svg.attr('height', +svg.attr('height') + top).attr('viewBox', `0 0 ${width} ${+svg.attr('height')}`);
    res.g.attr('transform', `translate(${res.g.attr('transform').match(/translate\(([^,]+)/)[1]},${4 + top})`);
    bars.forEach((r, i) => { if (r.groupStart) res.g.append('text').attr('class', 'axis-label').attr('x', 0).attr('y', pos[i] - 7).style('font-family', 'var(--font-mono)').text(r.group); });
    return res;
  }

  BTB.chart('chart-ch1-optimal', (el, { width }) => {
    const fb = L.firstBench;
    if (!fb || !fb.b_t0) return noData(el, 'local.firstBench');
    const rows = benchRows(fb.b_t0).sort((a, b) => (a.map === b.map ? (a.alg === 'bous' ? -1 : 1) : 0));
    const of = d3.max(rows, (r) => r.of);
    const labelW = 64;
    const cell = Math.max(4, Math.min(16, (width - labelW - 52) / of - 2));
    const rowH = cell + 10;
    const H = rows.length * rowH + (rows.length / 2) * 22 + 20;
    const { g } = ui.svgBox(el, width, H, { top: 8, left: labelW, right: 8, bottom: 8 });
    let lastMap = null;
    rows.forEach((r, i) => {
      const y = i * rowH + Math.floor(i / 2 + 1) * 22 - 6;
      if (r.map !== lastMap) g.append('text').attr('class', 'axis-label').attr('x', 0).attr('y', y - 8).style('font-family', 'var(--font-mono)').text(mapName(r.map));
      lastMap = r.map;
      const rg = g.append('g').attr('transform', `translate(0,${y})`).datum(r);
      rg.append('text').attr('class', 'row-label').attr('x', -10).attr('y', cell / 2).attr('dy', '0.35em').attr('text-anchor', 'end')
        .text(BTB.label(r.alg));
      for (let k = 0; k < r.of; k++) {
        const on = k < r.optimal;
        rg.append('rect').attr('x', k * (cell + 2)).attr('y', 0).attr('width', cell).attr('height', cell).attr('rx', 2)
          .attr('fill', on ? BTB.colorVar(r.alg) : 'var(--surface-2)')
          .attr('stroke', on && r.alg === 'bous' ? 'var(--surface)' : 'none');
      }
      rg.append('text').attr('class', 'val').attr('x', r.of * (cell + 2) + 6).attr('y', cell / 2).attr('dy', '0.35em').text(`${r.optimal}/${r.of}`);
      rg.append('rect').attr('x', -labelW).attr('y', -3).attr('width', labelW + r.of * (cell + 2) + 40).attr('height', cell + 6).attr('fill', 'transparent');
      ui.hover(rg, () => `<b>${BTB.label(r.alg)}</b>, ${mapName(r.map)}<br>optimal path on ${r.optimal} of ${r.of} seeds<br>every seed found the best width`);
    });
    numbersTable(el, [{ key: 'map', label: 'Map', value: (r) => mapName(r.map) }, { key: 'alg', label: 'Planner' }, { key: 'optimal', label: 'Optimal', fmt: 'int' }, { key: 'of', label: 'Seeds', fmt: 'int' }], rows,
      { note: 'Optimal = the widest path and the shortest among the widest. Both planners always found the widest width.' });
  });

  BTB.chart('chart-ch1-turn', (el, { width }) => {
    const fb = L.firstBench;
    if (!fb || !fb.b_t0 || !fb.b_t2) return noData(el, 'local.firstBench');
    const r0 = benchRows(fb.b_t0), r2 = benchRows(fb.b_t2);
    const rows = r0.map((r) => { const t = r2.find((q) => q.map === r.map && q.alg === r.alg); return { map: r.map, alg: r.alg, t0: r.ticks, t2: t ? t.ticks : null }; })
      .sort((a, b) => d3.ascending(a.alg, b.alg) || d3.ascending(a.map, b.map));
    const labelW = ui.labelWidth(rows.map((r) => mapName(r.map)), width, { max: 130 });
    const rowH = 30;
    const H = rows.length * rowH + 44;
    const { g, w } = ui.svgBox(el, width, H, { top: 10, left: labelW, right: 24, bottom: 32 });
    const ih = rows.length * rowH;
    const x = d3.scaleLog().domain([350, 1500]).range([0, w]);
    ui.logAxis(g, x, { orient: 'bottom', kind: 'ticks', size: ih, values: [400, 500, 700, 1000, 1500] });
    rows.forEach((r, i) => {
      const y = i * rowH + rowH / 2;
      const rg = g.append('g').datum(r);
      rg.append('text').attr('class', 'row-label').attr('x', -10).attr('y', y).attr('dy', '0.35em').attr('text-anchor', 'end').text(mapName(r.map));
      if (i === 0 || rows[i - 1].alg !== r.alg) g.append('text').attr('class', 'dlabel strong').attr('x', x(r.t0) - 10).attr('y', y).attr('dy', '0.35em').attr('text-anchor', 'end').style('fill', BTB.colorVar(r.alg)).text(BTB.label(r.alg));
      rg.append('line').attr('x1', x(r.t0)).attr('x2', x(r.t2) - 6).attr('y1', y).attr('y2', y).attr('stroke', BTB.colorVar(r.alg)).attr('stroke-width', 2);
      rg.append('path').attr('d', `M${x(r.t2)},${y} l-7,-4.5 v9 z`).attr('fill', BTB.colorVar(r.alg));
      rg.append('circle').attr('cx', x(r.t0)).attr('cy', y).attr('r', 4.5).attr('fill', 'var(--surface)').attr('stroke', BTB.colorVar(r.alg)).attr('stroke-width', 2);
      rg.append('text').attr('class', 'val').attr('x', x(r.t2) + 6).attr('y', y).attr('dy', '0.35em').text(`+${Math.round((r.t2 / r.t0 - 1) * 100)}%`);
      rg.append('rect').attr('x', -labelW).attr('y', y - rowH / 2).attr('width', labelW + w).attr('height', rowH).attr('fill', 'transparent');
      ui.hover(rg, () => `<b>${BTB.label(r.alg)}</b>, ${mapName(r.map)}<br>turns free: ${r.t0} ticks<br>turn penalty 2: ${r.t2} ticks`);
    });
    const lg = document.createElement('div');
    lg.className = 'legend';
    lg.innerHTML = '<span class="lg"><svg width="12" height="12"><circle cx="6" cy="6" r="4" fill="none" stroke="var(--ink-2)" stroke-width="2"/></svg>turns free</span><span class="lg"><svg width="14" height="12"><path d="M13,6 l-8,-5 v10 z" fill="var(--ink-2)"/></svg>turn penalty 2 ticks</span>';
    el.insertBefore(lg, el.firstChild);
    numbersTable(el, [{ key: 'alg', label: 'Planner' }, { key: 'map', label: 'Map', value: (r) => mapName(r.map) }, { key: 't0', label: 'Turns free', fmt: 'int' }, { key: 't2', label: 'Turn penalty 2', fmt: 'int' }], rows);
  });

  /* ======================= Ch 2 ======================= */
  BTB.chart('chart-ch2-grid361', (el, { width }) => {
    const G = L.grid361;
    if (!G) return noData(el, 'local.grid361');
    const rows = G.ticksAvg.map((t, i) => ({ t, dens: densEnum[G.density[i]], alg: methodsEnum[G.alg[i]], SCORE: G.SCORE[i], SHARE: G.SHARE[i], SIDE_MODE: G.SIDE_MODE[i], SIDE_WEIGHT: G.SIDE_WEIGHT[i], HOLD_PATH: G.HOLD_PATH[i], p90: G.ticksP90[i] }));
    const dens = densEnum.filter((d) => rows.some((r) => r.dens === d));
    const bandH = 116;
    const H = dens.length * bandH + 40;
    const labelW = ui.labelWidth(dens.map((d) => d + ' mines'), width, { max: 110 });
    const { g, w } = ui.svgBox(el, width, H, { top: 10, left: labelW, right: 16, bottom: 30 });
    const ih = dens.length * bandH;
    const x = d3.scaleLog().domain([200, d3.max(rows, (r) => r.t) * 1.05]).range([0, w]);
    ui.logAxis(g, x, { orient: 'bottom', kind: 'ticks', size: ih, limit: false });
    const rnd = d3.randomLcg(42);
    dens.forEach((d, di) => {
      const y0 = di * bandH;
      g.append('text').attr('class', 'row-label').attr('x', -10).attr('y', y0 + bandH / 2).attr('dy', '0.35em').attr('text-anchor', 'end').text(d + ' mines');
      const inf = rows.filter((r) => r.dens === d && r.alg !== 'bous');
      const b = rows.find((r) => r.dens === d && r.alg === 'bous');
      const best = d3.least(inf, (r) => r.t);
      if (b) {
        g.append('line').attr('x1', x(b.t)).attr('x2', x(b.t)).attr('y1', y0 + 8).attr('y2', y0 + bandH - 8).attr('stroke', 'var(--bous)').attr('stroke-width', 2).attr('stroke-dasharray', '5 3');
        g.append('text').attr('class', 'dlabel strong').attr('x', x(b.t) - 6).attr('y', y0 + 14).attr('text-anchor', 'end').text(`bous ${fmt.f1(b.t)}`);
      }
      const dots = g.append('g').selectAll('circle').data(inf).join('circle')
        .attr('cx', (r) => x(r.t)).attr('cy', () => y0 + 26 + rnd() * (bandH - 60)).attr('r', 3.5)
        .attr('fill', (r) => (r.SCORE === 'travel' ? 'var(--inflate)' : 'var(--surface)'))
        .attr('stroke', 'var(--inflate)').attr('stroke-width', 1.2).attr('opacity', 0.85);
      ui.hover(dots, (r) => `<b>Inflate</b> · ${r.dens} mines<br>${fmt.f1(r.t)} ticks (90th pct ${r.p90})<br><span class="k">SCORE ${r.SCORE} · SHARE ${r.SHARE}<br>SIDE ${r.SIDE_MODE} ${r.SIDE_WEIGHT ?? '–'} · HOLD ${r.HOLD_PATH}</span>`);
      if (best) {
        g.append('line').attr('x1', x(best.t)).attr('x2', x(best.t)).attr('y1', y0 + 26).attr('y2', y0 + bandH - 14).attr('stroke', 'var(--ink-2)').attr('stroke-width', 1);
        g.append('circle').attr('cx', x(best.t)).attr('cy', y0 + bandH - 14).attr('r', 5).attr('fill', 'var(--inflate)').attr('stroke', 'var(--surface)').attr('stroke-width', 1.5);
        const endA = x(best.t) > w * 0.55;
        g.append('text').attr('class', 'dlabel strong').attr('text-anchor', endA ? 'end' : 'start').attr('x', x(best.t) + (endA ? -8 : 8)).attr('y', y0 + bandH - 14).attr('dy', '0.35em').text(`best Inflate ${fmt.f1(best.t)} (+${Math.round((best.t / b.t - 1) * 100)}%)`);
      }
    });
    const lg = document.createElement('div');
    lg.className = 'legend';
    lg.innerHTML = '<span class="lg"><svg width="12" height="12"><circle cx="6" cy="6" r="4" fill="var(--inflate)"/></svg>Inflate, travel scoring</span>' +
      '<span class="lg"><svg width="12" height="12"><circle cx="6" cy="6" r="4" fill="none" stroke="var(--inflate)" stroke-width="1.5"/></svg>Inflate, Artifact scoring</span>' +
      '<span class="lg"><svg width="22" height="10"><line x1="1" x2="21" y1="5" y2="5" stroke="var(--bous)" stroke-width="2" stroke-dasharray="5 3"/></svg>bous</span>';
    el.insertBefore(lg, el.firstChild);
    const top = dens.flatMap((d) => rows.filter((r) => r.dens === d).sort((a, b) => a.t - b.t).slice(0, 8));
    numbersTable(el, [{ key: 'dens', label: 'Mines' }, { key: 'alg', label: 'Planner' }, { key: 'SCORE', label: 'SCORE' }, { key: 'SHARE', label: 'SHARE' },
      { key: 'SIDE_MODE', label: 'SIDE_MODE' }, { key: 'SIDE_WEIGHT', label: 'SIDE_WEIGHT' }, { key: 'HOLD_PATH', label: 'HOLD_PATH' }, { key: 't', label: 'Mean ticks', fmt: 'f1' }],
    top, { caption: 'The 8 fastest rows per density (bous included). All rows: results/benchmarks.json.', note: `${G.meta.seeds} seeds per configuration, 40x${G.meta.height} field, turns free.` });
  });

  let gfState = { part: 'G24', dens: '2.25%' };
  BTB.chart('chart-ch2-gapfill', (el, { width }) => {
    const GF = L.gapfill;
    if (!GF || !GF.G24) return noData(el, 'local.gapfill');
    const parts = ['G24', 'SW', 'MH'].filter((p) => GF[p]);
    const NAMES = { G24: '24-config grid', SW: 'side-weight grid', MH: 'map halves' };
    const c = controls(el);
    ui.toggle(c, parts.map((p) => ({ value: p, label: NAMES[p] })), gfState.part, (v) => { gfState.part = v; BTB.rerender('chart-ch2-gapfill'); }, { prepend: false, label: 'Grid' });
    ui.toggle(c, GF[parts[0]].densities.map((d) => ({ value: d, label: d + ' mines' })), gfState.dens, (v) => { gfState.dens = v; BTB.rerender('chart-ch2-gapfill'); }, { prepend: false, label: 'Mine density' });
    const blk = GF[gfState.part];
    const today = blk.today[gfState.dens], orig = blk.original[gfState.dens];
    let rows = blk.label.map((lb, i) => ({ label: lb, today: today.mean[i], orig: orig.ticksAvg[i], n: today.n[i], key: lb === 'bous' ? 'bous' : 'inflate' }));
    rows = rows.sort((a, b) => (a.key === 'bous' ? -1 : b.key === 'bous' ? 1 : a.today - b.today));
    const labelW = ui.labelWidth(rows.map((r) => r.label), width, { font: '11px "JetBrains Mono", monospace', max: 200, share: 0.55 });
    const rowH = 20;
    const H = rows.length * rowH + 40;
    const { g, w } = ui.svgBox(el, width, H, { top: 6, left: labelW, right: 20, bottom: 30 });
    const ih = rows.length * rowH;
    const vals = rows.flatMap((r) => [r.today, r.orig]).filter((v) => v != null);
    const x = d3.scaleLinear().domain([Math.min(0, d3.min(vals)), d3.max(vals) * 1.05]).nice().range([0, w]);
    ui.axis(g, d3.axisBottom(x).ticks(Math.max(3, Math.floor(w / 90))).tickSize(-ih).tickPadding(8), { y: ih }).attr('class', 'axis grid-axis');
    rows.forEach((r, i) => {
      const y = i * rowH + rowH / 2;
      const rg = g.append('g').datum(r);
      rg.append('text').attr('class', 'row-label').attr('x', -10).attr('y', y).attr('dy', '0.35em').attr('text-anchor', 'end').style('font-family', 'var(--font-mono)').style('font-size', '11px').text(r.label);
      if (r.orig != null) {
        rg.append('line').attr('x1', x(r.orig)).attr('x2', x(r.today)).attr('y1', y).attr('y2', y).attr('class', 'connector');
        rg.append('circle').attr('cx', x(r.orig)).attr('cy', y).attr('r', 5).attr('fill', 'none').attr('stroke', BTB.colorVar(r.key)).attr('stroke-width', 1.5);
      }
      rg.append('circle').attr('cx', x(r.today)).attr('cy', y).attr('r', 3.5).attr('fill', BTB.colorVar(r.key));
      rg.append('rect').attr('x', -labelW).attr('y', y - rowH / 2).attr('width', labelW + w).attr('height', rowH).attr('fill', 'transparent');
      ui.hover(rg, () => `<b>${r.label}</b><br>today: ${fmt.f1(r.today)} ticks<br>original: ${r.orig == null ? 'not saved' : fmt.int(r.orig)}`);
    });
    const lg = document.createElement('div');
    lg.className = 'legend';
    lg.innerHTML = '<span class="lg"><svg width="12" height="12"><circle cx="6" cy="6" r="3.5" fill="var(--inflate)"/></svg>re-run on today\'s code</span><span class="lg"><svg width="12" height="12"><circle cx="6" cy="6" r="4.5" fill="none" stroke="var(--inflate)" stroke-width="1.5"/></svg>original run (Nov 21)</span><span class="lg"><svg width="12" height="12"><circle cx="6" cy="6" r="3.5" fill="var(--bous)"/></svg>bous</span>';
    el.insertBefore(lg, c.nextSibling);
    ui.note(el, `${blk.reproduces}. 40x${blk.meta.height} field, ${blk.meta.seeds} seeds.`);
    numbersTable(el, [{ key: 'label', label: 'Config' }, { key: 'today', label: 'Today', fmt: 'f1' }, { key: 'orig', label: 'Original', fmt: 'int' }, { key: 'n', label: 'Runs', fmt: 'int' }], rows);
  });

  /* ======================= Ch 3 ======================= */
  const VARIANT = { artifact: 'Artifact preset', '-hitRate': 'no 0.9 hit rate', '-passesNeeded': 'no 2-pass rule', '-scanSlow': 'no slow scans',
    '-eightWay': 'no 8-way moves', '-hit,passes': 'no hit rate, no 2-pass', perfect: 'perfect sensing' };
  let abState = '2.25%';
  BTB.chart('chart-ch3-ablation', (el, { width }) => {
    const A = L.ablation;
    if (!A) return noData(el, 'local.ablation');
    const c = controls(el);
    ui.toggle(c, A.densities.map((d) => ({ value: d, label: d + ' mines' })), abState, (v) => { abState = v; BTB.rerender('chart-ch3-ablation'); }, { prepend: false, label: 'Mine density' });
    const nA = A.algs.length, nD = A.densities.length;
    const at = (vi, ai, di) => A.mean[vi * nA * nD + ai * nD + di];
    const di = A.densities.indexOf(abState);
    const rows = A.variants.map((v, vi) => ({ v, label: VARIANT[v] || v, bous: at(vi, 0, di), inflate: at(vi, 2, di), sweepband: at(vi, 1, di) }));
    ui.dumbbell(el, {
      width, labelW: 190, rowH: 32,
      x: { type: 'log', kind: 'ticks', limit: false },
      rows: rows.map((r) => ({ label: r.label, points: [{ key: 'bous', value: r.bous }, { key: 'inflate', value: r.inflate }] })),
      fmt: fmt.f1,
      tip: (row, p) => { const r = rows.find((q) => q.label === row.label); return `<b>${row.label}</b><br>bous ${fmt.f1(r.bous)} · Inflate ${fmt.f1(r.inflate)}<br>${r.bous < r.inflate ? 'bous' : 'Inflate'} wins by ${fmt.pct(Math.max(r.bous, r.inflate) / Math.min(r.bous, r.inflate) - 1)}`; },
    });
    // mark the winner side per row
    ui.legend(el, [{ key: 'bous' }, { key: 'inflate' }], { prepend: false });
    el.insertBefore(el.lastChild, c.nextSibling);
    numbersTable(el, [{ key: 'label', label: 'Sensing' }, { key: 'bous', label: 'bous', fmt: 'f1' }, { key: 'sweepband', label: 'sweepband', fmt: 'f1' }, { key: 'inflate', label: 'Inflate', fmt: 'f1' }], rows,
      { caption: `Mean ticks, ${abState} mines, 40x${A.meta.height} field, ${A.meta.seeds} seeds`, note: 'Inflate here explores all candidate cells (EXPLORE all).' });
  });

  /* ======================= Ch 4 ======================= */
  const R2ALG = ['bous', 'sweepband', 'inflate', 'cuthunt', 'prunesweep', 'prune-focus'];
  const R1ALG = ['bous', 'sweepband', 'inf1', 'inf2', 'inf3', 'inf4', 'inf5', 'inf1-one'];
  const algLabel = (a) => ({ 'prune-focus': 'prune-focus', inf1: 'Inflate v1', inf2: 'Inflate v2', inf3: 'Inflate v3', inf4: 'Inflate v4', inf5: 'Inflate v5', 'inf1-one': 'Inflate v1, one cell' }[a] || BTB.label(a));
  const algKey = (a) => (a.startsWith('inf') ? 'inflate' : a === 'prune-focus' ? 'prunesweep' : a);
  let rdState = { round: 'round2', sensing: 'perfect' };
  BTB.chart('chart-ch4-rounds', (el, { width }) => {
    const R = L.rounds;
    if (!R || !R.round2) return noData(el, 'local.rounds');
    const c = controls(el);
    ui.toggle(c, [{ value: 'round1', label: 'Round 1' }, { value: 'round2', label: 'Round 2' }], rdState.round, (v) => { rdState.round = v; BTB.rerender('chart-ch4-rounds'); }, { prepend: false, label: 'Round' });
    ui.toggle(c, [{ value: 'perfect', label: 'Perfect sensing' }, { value: 'artifact', label: 'Artifact sensing' }], rdState.sensing, (v) => { rdState.sensing = v; BTB.rerender('chart-ch4-rounds'); }, { prepend: false, label: 'Sensing' });
    const B = R[rdState.round];
    const rows = rowsOf({ map: B.map, alg: B.alg, sensing: B.sensing, n: B.n, mean: B.mean, p90: B.p90 });
    const algs = rdState.round === 'round2' ? R2ALG : R1ALG;
    const maps = rdState.round === 'round2' ? [...new Set(B.map)] : ['uni 2.25%', 'uni 5%', 'ramp 2->3%', 'lines default'];
    const sel = rows.filter((r) => r.sensing === rdState.sensing && maps.includes(r.map) && algs.includes(r.alg));
    const max = d3.max(sel, (r) => r.mean);
    const grid = document.createElement('div');
    grid.className = 'facets';
    el.appendChild(grid);
    const fw = width < 640 ? width : Math.floor((width - 24) / 2);
    maps.forEach((m) => {
      const f = document.createElement('div');
      f.className = 'facet';
      f.innerHTML = `<p class="facet-title">${m.replace('uni ', 'uniform ').replace('->', ' to ')}</p>`;
      grid.appendChild(f);
      const fr = algs.map((a) => sel.find((r) => r.map === m && r.alg === a)).filter(Boolean).sort((a, b) => a.mean - b.mean);
      const best = fr[0];
      hbars(f, fw, fr.map((r) => ({ label: algLabel(r.alg), key: algKey(r.alg), value: r.mean, hollow: r.alg === 'prune-focus' || r.alg === 'inf1-one' || r.alg === 'bous', sub: `${r.n} runs · 90th pct ${r.p90}${r === best ? '<br>fastest here' : ''}` })),
        { barH: 16, gap: 5, labelW: 110, max: max * 1.08, fmt: fmt.int, limit: false });
    });
    ui.note(el, `Mean ticks to proof, 40x${B.meta.height} field, ${B.meta.seeds} seeds per map. Bars sorted fastest first.`);
    numbersTable(el, [{ key: 'map', label: 'Map' }, { key: 'alg', label: 'Planner', value: (r) => algLabel(r.alg) }, { key: 'sensing', label: 'Sensing' }, { key: 'mean', label: 'Mean ticks', fmt: 'f1' }, { key: 'p90', label: '90th pct', fmt: 'int' }, { key: 'n', label: 'Runs', fmt: 'int' }],
      rows.filter((r) => algs.includes(r.alg)), { caption: `${rdState.round === 'round1' ? 'Round 1' : 'Round 2'}, every map` });
  });

  let dtState = 'perfect';
  BTB.chart('chart-ch4-drone-time', (el, { width }) => {
    const R = L.rounds;
    if (!R || !R.round2) return noData(el, 'local.rounds.round2');
    const c = controls(el);
    ui.toggle(c, [{ value: 'perfect', label: 'Perfect sensing' }, { value: 'artifact', label: 'Artifact sensing' }], dtState, (v) => { dtState = v; BTB.rerender('chart-ch4-drone-time'); }, { prepend: false, label: 'Sensing' });
    const B = R.round2;
    const rows = rowsOf({ map: B.map, alg: B.alg, sensing: B.sensing, blind: B.blind, wasted: B.wasted, n: B.n })
      .filter((r) => r.map === 'uni 2.25%' && r.sensing === dtState && R2ALG.includes(r.alg))
      .sort((a, b) => a.wasted - b.wasted);
    const labelW = ui.labelWidth(rows.map((r) => algLabel(r.alg)), width, { max: 120 });
    const narrow = width < 600;
    const panelW = narrow ? width - labelW : (width - labelW - 24) / 2;
    const rowH = 24;
    const H = rows.length * rowH + (narrow ? 2 * 34 + rows.length * rowH + 20 : 50);
    const { g } = ui.svgBox(el, width, H, { top: 24, left: labelW, right: 8, bottom: 8 });
    const panels = [{ key: 'wasted', title: 'reads that re-read a settled cell', seg: ['re-reads', 'new reads'] }, { key: 'blind', title: 'drone time flying blind', seg: ['blind travel', 'scanning and other'] }];
    panels.forEach((p, pi) => {
      const ox = narrow ? 0 : pi * (panelW + 24);
      const oy = narrow ? pi * (rows.length * rowH + 44) : 0;
      const pw = panelW - 44;
      const x = d3.scaleLinear().domain([0, 1]).range([0, pw]);
      const pg = g.append('g').attr('transform', `translate(${ox},${oy})`);
      pg.append('text').attr('class', 'axis-label').attr('x', 0).attr('y', -10).text('Share of ' + p.title);
      rows.forEach((r, i) => {
        const y = i * rowH;
        const v = r[p.key] || 0;
        const rg = pg.append('g').attr('transform', `translate(0,${y})`).datum(r);
        if (pi === 0 || narrow) rg.append('text').attr('class', 'row-label').attr('x', -10 - ox).attr('y', 8).attr('dy', '0.35em').attr('text-anchor', 'end').text(algLabel(r.alg));
        rg.append('rect').attr('x', 0).attr('y', 0).attr('width', pw).attr('height', 16).attr('rx', 3).attr('fill', 'var(--surface-2)');
        if (v > 0) rg.append('path').attr('d', roundedBar(0, 0, Math.max(2, x(v)), 16, 3)).attr('fill', r.alg === 'prune-focus' ? 'var(--surface)' : BTB.colorVar(algKey(r.alg)))
          .attr('stroke', r.alg === 'prune-focus' ? BTB.colorVar('prunesweep') : 'none').attr('stroke-width', 2);
        rg.append('text').attr('class', 'val').attr('x', pw + 6).attr('y', 8).attr('dy', '0.35em').text(fmt.pct(v));
        rg.append('rect').attr('x', 0).attr('y', -3).attr('width', pw + 40).attr('height', 22).attr('fill', 'transparent');
        ui.hover(rg, () => `<b>${algLabel(r.alg)}</b>, ${dtState} sensing<br>${p.seg[0]}: ${fmt.pct(v)}<br>${p.seg[1]}: ${fmt.pct(1 - v)}`);
      });
    });
    if (dtState === 'perfect') ui.note(el, 'With perfect sensing scans are as fast as flying, so no flight counts as blind travel.');
    ui.note(el, `Round 2, uniform 2.25% mines, 40x${B.meta.height} field, ${B.meta.seeds} seeds.`);
    numbersTable(el, [{ key: 'alg', label: 'Planner', value: (r) => algLabel(r.alg) }, { key: 'wasted', label: 'Re-read share', fmt: 'pct' }, { key: 'blind', label: 'Blind travel share', fmt: 'pct' }, { key: 'n', label: 'Runs', fmt: 'int' }], rows);
  });

  /* ======================= Ch 5 ======================= */
  const FACTOR = {
    rate: 'mine density', mapKind: 'map kind', hitRate: 'hit rate', passesNeeded: 'passes per cell', scanSlow: 'scan slowness', eightWay: '8-way moves',
    sight: 'sight', numDrones: 'number of drones', spawn: 'start positions', turn: 'turn penalty', cap: 'width cap', height: 'field length',
  };
  const factorLabel = (f) => {
    if (FACTOR[f]) return FACTOR[f];
    const m = f.match(/^(inf|ps|ch)\.(.+)$/);
    if (m) return { inf: 'Inflate', ps: 'prunesweep', ch: 'cuthunt' }[m[1]] + ' ' + m[2];
    return /^[A-Z_]+$/.test(f) ? 'Inflate ' + f : f;
  };
  const outLabel = (o) => (o.startsWith('log ') ? BTB.label(o.slice(4)) + ' speed' : o.includes('/') ? o.split('/').map(BTB.label).join(' vs ') : o);
  let mState = { v: 'morrisV1', out: 'inflate/bous' };
  BTB.chart('chart-ch5-morris', (el, { width }) => {
    if (!D.morrisV1) return noData(el, 'morrisV1');
    const c = controls(el);
    const vers = ['morrisV1', 'morrisV2'].filter((k) => D[k]);
    ui.toggle(c, vers.map((k) => ({ value: k, label: k === 'morrisV1' ? 'Morris v1' : 'Morris v2' })), mState.v, (v) => {
      mState.v = v;
      if (!D[v].outputs.includes(mState.out)) mState.out = 'inflate/bous';
      BTB.rerender('chart-ch5-morris');
    }, { prepend: false, label: 'Screen' });
    const M = D[mState.v];
    const outs = M.outputs.filter((o) => o.startsWith('log ') || o.includes('/'));
    ui.toggle(c, outs.map((o) => ({ value: o, label: outLabel(o) })), mState.out, (v) => { mState.out = v; BTB.rerender('chart-ch5-morris'); }, { prepend: false, label: 'Output' });
    const oi = M.outputs.indexOf(mState.out);
    let rows = M.factors.map((f, i) => ({ f, label: factorLabel(f), muStar: M.muStar[oi][i], mu: M.mu[oi][i], sigma: M.sigma[oi][i], n: M.n[oi][i] }))
      .filter((r) => r.muStar != null).sort((a, b) => b.muStar - a.muStar);
    const shown = rows.slice(0, width < 520 ? 10 : 14);
    const labelW = ui.labelWidth(shown.map((r) => r.label), width, { max: 190 });
    const rowH = 24;
    const H = shown.length * rowH + 44;
    const { g, w } = ui.svgBox(el, width, H, { top: 6, left: labelW, right: 30, bottom: 32 });
    const ih = shown.length * rowH;
    const lo = Math.min(1, d3.min(shown, (r) => Math.exp(r.mu)));
    const hi = d3.max(shown, (r) => Math.exp(r.muStar));
    const x = d3.scaleLog().domain([Math.min(lo * 0.95, 0.9), Math.max(hi * 1.08, 1.5)]).range([0, w]);
    ui.logAxis(g, x, { orient: 'bottom', kind: 'mult', size: ih });
    shown.forEach((r, i) => {
      const y = i * rowH + rowH / 2;
      const rg = g.append('g').datum(r);
      rg.append('text').attr('class', 'row-label').attr('x', -10).attr('y', y).attr('dy', '0.35em').attr('text-anchor', 'end').text(r.label)
        .style('font-weight', i < 3 ? 600 : 400).style('fill', i < 3 ? 'var(--ink)' : null);
      rg.append('line').attr('x1', x(Math.min(1, Math.exp(r.mu), Math.exp(r.muStar)))).attr('x2', x(Math.max(Math.exp(r.mu), Math.exp(r.muStar)))).attr('y1', y).attr('y2', y).attr('class', 'connector');
      rg.append('circle').attr('cx', x(Math.exp(r.muStar))).attr('cy', y).attr('r', 6.5).attr('fill', 'none').attr('stroke', 'var(--accent)').attr('stroke-width', 2);
      rg.append('circle').attr('cx', x(Math.exp(r.mu))).attr('cy', y).attr('r', 3.5).attr('fill', 'var(--ink)');
      rg.append('rect').attr('x', -labelW).attr('y', y - rowH / 2).attr('width', labelW + w).attr('height', rowH).attr('fill', 'transparent');
      ui.hover(rg, () => `<b>${r.label}</b><br>effect size mu* ${fmt.f3(r.muStar)} (x${fmt.f2(Math.exp(r.muStar))})<br>signed mean mu ${fmt.f3(r.mu)} (x${fmt.f2(Math.exp(r.mu))})<br>sigma ${fmt.f3(r.sigma)} · ${r.n} steps`);
    });
    const lg = document.createElement('div');
    lg.className = 'legend';
    lg.innerHTML = '<span class="lg"><svg width="14" height="14"><circle cx="7" cy="7" r="5.5" fill="none" stroke="var(--accent)" stroke-width="2"/></svg>effect size, any direction (mu*)</span><span class="lg"><svg width="12" height="12"><circle cx="6" cy="6" r="3.5" fill="var(--ink)"/></svg>signed mean effect (mu): left of 1x means raising the factor speeds things up</span>';
    el.insertBefore(lg, c.nextSibling);
    ui.note(el, `Effects are on log ticks, shown as time multipliers per step. ${outs.indexOf(mState.out) >= 0 && mState.out.includes('/') ? 'For a contest, a bigger effect means the factor moves the ratio between the two planners.' : ''} ${rows.length > shown.length ? `Top ${shown.length} of ${rows.length} factors shown; the table has all.` : ''} ${fmt.int(M.meta.n)} runs.`);
    numbersTable(el, [{ key: 'label', label: 'Factor' }, { key: 'muStar', label: 'mu*', fmt: 'f3' }, { key: 'mu', label: 'mu', fmt: 'f3' }, { key: 'sigma', label: 'sigma', fmt: 'f3' }, { key: 'n', label: 'Steps', fmt: 'int' }], rows,
      { caption: `${mState.v === 'morrisV1' ? 'Morris v1' : 'Morris v2'}, output: ${outLabel(mState.out)}` });
  });

  /* ======================= Ch 6 ======================= */
  BTB.chart('chart-ch6-winners', (el, { width }) => {
    const A = D.suiteV1 && D.suiteV1.A;
    if (!A) return noData(el, 'suiteV1.A');
    const maps = (D.enums && D.enums.map) || ['uniform', 'ramp', 'lines'];
    const cells = A.winner.map((wi, i) => ({ i, p: A.passes[i], s: A.scan[i], d: A.drones[i], map: maps[A.map[i]], sight: A.sight[i], win: A.methods[wi], tied: A.tied ? A.tied[i] : null, ru: A.runnerUpRatio[i], mean: A.mean[i] }));
    const tieN = cells.filter((c) => c.tied).length;
    const outright = (m) => cells.filter((c) => !c.tied && c.win === m).length;
    const P = [...new Set(A.passes)].sort(), Sc = [...new Set(A.scan)].sort(), Dr = [...new Set(A.drones)].sort((a, b) => a - b), Si = [...new Set(A.sight)].sort();
    const costRows = [];
    P.forEach((p) => Sc.forEach((s) => costRows.push([p, s])));
    costRows.sort((a, b) => a[0] * a[1] - b[0] * b[1] || a[0] - b[0]);
    const order = A.methods.map((m) => ({ m, wins: outright(m) })).filter((o) => o.wins > 0).sort((a, b) => b.wins - a.wins);
    const lgb = ui.legend(el, order.map((o) => ({ key: o.m, kind: 'swatch', label: `${BTB.label(o.m)} ${o.wins}` })), { prepend: false });
    if (tieN) { const sp = document.createElement('span'); sp.className = 'lg'; sp.innerHTML = `<svg width="12" height="12" aria-hidden="true"><path d="M0.5,0.5 H11.5 L0.5,11.5 Z" fill="var(--bous)"/><path d="M11.5,0.5 V11.5 H0.5 Z" fill="var(--sweepband)"/></svg><span>bous = sweepband tie ${tieN}</span>`; lgb.appendChild(sp); }
    const grid = document.createElement('div');
    grid.className = 'facets tiles';
    el.appendChild(grid);
    const cols = width >= 760 ? 3 : width >= 440 ? 2 : 1;
    const fw = Math.floor((width - (cols - 1) * 16) / cols);
    const labW = 58;
    const tile = Math.max(22, Math.min(34, Math.floor((fw - labW - 8) / Dr.length)));
    maps.forEach((m) => Si.forEach((si) => {
      const f = document.createElement('div');
      f.className = 'facet';
      f.innerHTML = `<p class="facet-title">${m} · sight ${si} (${si === 1 ? '3x3' : '5x5'})</p>`;
      grid.appendChild(f);
      const W = labW + Dr.length * tile + 8, H = costRows.length * tile + 22;
      const { g } = ui.svgBox(f, W, H, { top: 18, left: labW, right: 8, bottom: 4 });
      Dr.forEach((d, j) => g.append('text').attr('class', 'axis').attr('x', j * tile + tile / 2).attr('y', -6).attr('text-anchor', 'middle').style('font', '400 10px var(--font-mono)').attr('fill', 'var(--muted)').text(d + 'd'));
      costRows.forEach(([p, s], ri) => {
        g.append('text').attr('x', -6).attr('y', ri * tile + tile / 2).attr('dy', '0.35em').attr('text-anchor', 'end').style('font', '400 10px var(--font-mono)').attr('fill', 'var(--muted)').text(`${p}p ${s}x`);
        Dr.forEach((d, j) => {
          const c = cells.find((q) => q.map === m && q.sight === si && q.p === p && q.s === s && q.d === d);
          if (!c) return;
          const tg = g.append('g').attr('transform', `translate(${j * tile},${ri * tile})`).datum(c);
          tg.append('rect').attr('x', 1).attr('y', 1).attr('width', tile - 2).attr('height', tile - 2).attr('rx', 3).attr('fill', BTB.colorVar(c.tied ? c.tied[0] : c.win));
          if (c.tied) tg.append('path').attr('d', `M${tile - 1},1 V${tile - 1} H1 Z`).attr('fill', BTB.colorVar(c.tied[1]));
          else if (c.win === 'bous') tg.append('circle').attr('cx', tile / 2).attr('cy', tile / 2).attr('r', 3).attr('fill', 'var(--surface)');
          if (c.win === 'sweepband') tg.append('rect').attr('x', tile / 2 - 3).attr('y', tile / 2 - 3).attr('width', 6).attr('height', 6).attr('fill', 'var(--surface)');
          ui.hover(tg, () => {
            const ranked = A.methods.map((mm, k) => ({ mm, v: c.mean[k] })).filter((q) => q.v != null).sort((a, b) => a.v - b.v);
            return `<b>${c.tied ? c.tied.map(BTB.label).join(' = ') + '</b>, an exact tie' : BTB.label(c.win) + '</b> wins'}<br>${m}, sight ${si}, ${p} pass${p > 1 ? 'es' : ''}, scans ${s}x slower, ${d} drones<br>runner-up ${BTB.label(ranked[1] && ranked[1].mm)} at ${fmt.x(c.ru)}<br><span class="k">${ranked.map((q) => `${BTB.label(q.mm)} ${fmt.int(q.v)}`).join(' · ')}</span>`;
          });
        });
      });
    }));
    ui.note(el, `Rows: passes per cell (p) and scan slowness (x), cheapest sensor at the top. Columns: number of drones (d). ${A.meta.seeds} seeds per world, 40x${A.meta.height} field. Winner = lowest mean ticks.`);
    numbersTable(el, [{ key: 'map', label: 'Map' }, { key: 'sight', label: 'Sight', fmt: 'int' }, { key: 'p', label: 'Passes', fmt: 'int' }, { key: 's', label: 'Scan x', fmt: 'int' }, { key: 'd', label: 'Drones', fmt: 'int' },
      { key: 'win', label: 'Winner', value: (r) => (r.tied ? r.tied.map(BTB.label).join(' = ') + ' (tie)' : BTB.label(r.win)) }, { key: 'ru', label: 'Runner-up ratio', fmt: 'x' }], cells);
  });

  /* ======================= Ch 7 ======================= */
  const SENS = { '1p1s': '1 pass, full speed', '2p1s': '2 passes, full speed', '2p2s': '2 passes, half speed', '3p2s': '3 passes, half speed', '3p3s': '3 passes, third speed' };
  let hyState = 'both';
  function hybridRows(mapSel) {
    const B = L.rounds && L.rounds.round3;
    if (!B) return null;
    const rows = rowsOf({ map: B.map, alg: B.alg, sensing: B.sensing, n: B.n, mean: B.mean });
    const sens = [...new Set(B.sensing)];
    const out = sens.map((s) => {
      const r = { s, label: SENS[s] || s };
      for (const a of ['prunesweep', 'inflate-top', 'prune-band', 'cuthunt']) {
        const rs = rows.filter((q) => q.sensing === s && q.alg === a && (mapSel === 'both' || q.map === mapSel));
        const n = sum(rs.map((q) => q.n));
        r[a] = n ? sum(rs.map((q) => q.mean * q.n)) / n : null;
      }
      return r;
    });
    return out;
  }
  BTB.chart('chart-ch7-hybrid', (el, { width }) => {
    const rows = hybridRows(hyState);
    if (!rows) return noData(el, 'local.rounds.round3');
    const c = controls(el);
    ui.toggle(c, [{ value: 'both', label: 'Both maps' }, { value: 'uniform', label: 'Uniform' }, { value: 'lines', label: 'Lines' }], hyState, (v) => { hyState = v; BTB.rerender('chart-ch7-hybrid'); }, { prepend: false, label: 'Map' });
    ui.legend(el, [{ key: 'hybrid', label: 'lane hybrid' }, { key: 'prunesweep' }, { key: 'inflate', label: 'Inflate (top level)' }], { prepend: false });
    ui.dumbbell(el, {
      width, labelW: 170, rowH: 34, x: { type: 'log', kind: 'ticks', limit: false },
      rows: rows.map((r) => ({ label: r.label, points: [{ key: 'prunesweep', value: r.prunesweep }, { key: 'inflate', value: r['inflate-top'], label: 'Inflate' }, { key: 'hybrid', value: r['prune-band'], label: 'lane hybrid' }] })),
      fmt: fmt.int,
      tip: (row) => { const r = rows.find((q) => q.label === row.label); return `<b>${row.label}</b><br>lane hybrid ${fmt.int(r['prune-band'])}<br>prunesweep ${fmt.int(r.prunesweep)}<br>Inflate ${fmt.int(r['inflate-top'])}`; },
    });
    const B = L.rounds.round3;
    ui.note(el, `Mean ticks to proof, 40x${B.meta.height} field, ${B.meta.seeds} seeds per map and sensor.`);
    numbersTable(el, [{ key: 'label', label: 'Sensor' }, { key: 'prune-band', label: 'lane hybrid', fmt: 'f1' }, { key: 'prunesweep', label: 'prunesweep', fmt: 'f1' }, { key: 'inflate-top', label: 'Inflate', fmt: 'f1' }, { key: 'cuthunt', label: 'cuthunt', fmt: 'f1' }], rows);
  });

  /* ======================= numbers quoted in the text ======================= */
  const N = BTB.nums;
  const fbRow = (set, map, alg) => { const b = L.firstBench && L.firstBench[set]; if (!b) return undefined; const i = b.map.findIndex((m, k) => m === map && b.alg[k] === alg); return i < 0 ? undefined : { ticks: b.ticksAvg[i], optimal: b.optimal[i], of: b.of[i] }; };
  const U = 'GridTesting (2.25%)';
  const gridBest = (dens) => { const G = L.grid361; if (!G) return undefined; const di = densEnum.indexOf(dens); return d3.min(G.ticksAvg.filter((t, i) => G.density[i] === di && methodsEnum[G.alg[i]] !== 'bous')); };
  const gridBous = (dens) => { const G = L.grid361; if (!G) return undefined; const di = densEnum.indexOf(dens); const i = G.ticksAvg.findIndex((t, k) => G.density[k] === di && methodsEnum[G.alg[k]] === 'bous'); return i < 0 ? undefined : G.ticksAvg[i]; };
  const abl = (variant, alg, dens) => { const A = L.ablation; if (!A) return undefined; const vi = A.variants.indexOf(variant), ai = A.algs.findIndex((a) => a.startsWith(alg)), di = A.densities.indexOf(dens); return A.mean[vi * A.algs.length * A.densities.length + ai * A.densities.length + di]; };
  const r2 = (map, alg, sensing, key) => { const B = L.rounds && L.rounds.round2; if (!B) return undefined; const i = B.map.findIndex((m, k) => m === map && B.alg[k] === alg && B.sensing[k] === sensing); return i < 0 ? undefined : B[key][i]; };
  const rows = (k) => S[k] && S[k].rows;
  const s2 = (part, key, m) => { const b = D.suite2 && D.suite2[part]; if (!b) return undefined; const v = b.summary[key]; return Array.isArray(v) ? v[b.methods.indexOf(m)] : v; };
  const s3score = (base, f, lv, m) => { const b = D.suite3 && D.suite3.dose; if (!b) return undefined; const bi = b.bases.indexOf(base), di = b.doses.findIndex((d) => d[0] === f && d[1] === lv), mi = b.methods.indexOf(m); return b.score1200[bi * b.doses.length * b.methods.length + di * b.methods.length + mi]; };
  const q = (alg, Q, F, sensor, comms) => { const B = D.suite4 && D.suite4.Q; if (!B) return undefined; const dims = B.dims.map((d) => B[d]); const idx = [alg, Q, F, sensor, comms].map((v, i) => dims[i].indexOf(v)); let k = 0; idx.forEach((ix, i) => { k = k * dims[i].length + ix; }); return B.score1200[k]; };
  const rrep = (id) => BTB.replays.replays.find((r) => r.id === id);
  const rtrack = (id, label) => rrep(id).tracks.find((t) => t.label === label);
  const rank = (m) => { const r = D.suite4m && D.suite4m.ranking; return r ? r.geoMean[r.methods.indexOf(m)] : undefined; };
  Object.assign(N, {
    'hero.minRuns': () => d3.min(heroEvents(), (e) => e.runs),
    'c4.pruneWins': () => { const B = L.rounds.round2; const g = d3.group(d3.range(B.map.length), (i) => B.map[i] + '|' + B.sensing[i]); let w = 0; g.forEach((ix) => { const b = d3.least(ix, (i) => B.mean[i]); if (B.alg[b].startsWith('prune')) w++; }); return w; },
    'c4.combos': () => { const B = L.rounds.round2; return new Set(B.map.map((m, i) => m + '|' + B.sensing[i])).size; },
    'r.c1k4': () => BTB.replays.concept.maxWidth4,
    'r.c1k8': () => BTB.replays.concept.maxWidth8,
    'r.r1b1': () => rtrack('R1', 'bous, 1 pass').ticks,
    'r.r1i1': () => rtrack('R1', 'Inflate, 1 pass').ticks,
    'r.r1b2': () => rtrack('R1', 'bous, 2 passes').ticks,
    'r.r1i2': () => rtrack('R1', 'Inflate, 2 passes').ticks,
    'r.r1decl': () => rtrack('R1', 'Inflate, 2 passes').result.width,
    'r.r1true': () => rtrack('R1', 'Inflate, 2 passes').trueWidth,
    'r.r2inf': () => rtrack('R2', 'Inflate').ticks,
    'r.r2q': () => BTB.replays.replays.find((r) => r.id === 'R2').tracks.find((t) => /queued/i.test(t.label)).ticks,
    'r.r3cut': () => rtrack('R3', 'prunesweep').ticks,
    'r.r3inf': () => rtrack('R3', 'Inflate').ticks,
    'r.r3seeds': () => { const c = rrep('R3').seedPick.candidates; return c.every((x) => !x.metrics.prunesweep.finished) ? c.length : undefined; },
    'r.r4seeds': () => rrep('R4').seedPick.candidates.length,
    'r.r4no': () => rrep('R4').seedPick.candidates.filter((x) => x.metrics['prunesweep, no margin'].unsafe).length,
    'r.r4m': () => rrep('R4').seedPick.candidates.filter((x) => x.metrics['prunesweep, margin 1'].unsafe).length,
    'hero.maxRuns': () => d3.max(Object.keys(S).filter((k) => !k.startsWith('_')).map((k) => S[k].rows)),
    'hero.runs': () => D.meta.totals.rows,
    'hero.hours': () => D.meta.totals.usefulH,
    'meta.generated': () => D.meta.generated,
    'c1.seeds': () => L.firstBench.b_t0.meta.seeds,
    'c1.bous': () => fbRow('b_t0', U, 'bous').ticks,
    'c1.inflate': () => fbRow('b_t0', U, 'inflate').ticks,
    'c1.bousOpt': () => fbRow('b_t0', U, 'bous').optimal,
    'c1.turnInfPct': () => fbRow('b_t2', U, 'inflate').ticks / fbRow('b_t0', U, 'inflate').ticks - 1,
    'c1.turnBousPct': () => fbRow('b_t2', U, 'bous').ticks / fbRow('b_t0', U, 'bous').ticks - 1,
    'c2.configs': () => L.grid361.ticksAvg.filter((t, i) => L.grid361.density[i] === 0 && methodsEnum[L.grid361.alg[i]] !== 'bous').length,
    'c2.runs': () => L.grid361.meta.n,
    'c2.bestInf': () => gridBest('2.25%'),
    'c2.bous': () => gridBous('2.25%'),
    'c2.gap225': () => gridBest('2.25%') / gridBous('2.25%') - 1,
    'c2.gap5': () => gridBest('5%') / gridBous('5%') - 1,
    'c3.allBous': () => abl('artifact', 'bous', '2.25%'),
    'c3.allInf': () => abl('artifact', 'inflate', '2.25%'),
    'c3.no2Bous': () => abl('-passesNeeded', 'bous', '2.25%'),
    'c3.no2Inf': () => abl('-passesNeeded', 'inflate', '2.25%'),
    'c4.runs': () => L.rounds.round1.meta.n + L.rounds.round2.meta.n,
    'c4.pruneU225': () => r2('uni 2.25%', 'prunesweep', 'perfect', 'mean'),
    'c4.bousU225': () => r2('uni 2.25%', 'bous', 'perfect', 'mean'),
    'c4.infWasted': () => r2('uni 2.25%', 'inflate', 'perfect', 'wasted'),
    'c4.bousWasted': () => r2('uni 2.25%', 'bous', 'perfect', 'wasted'),
    'c5.runs': () => rows('morris-v1') + rows('morris-v2'),
    'c6.runs': () => rows('suite-v1'),
    'c6.worlds': () => D.suiteV1.A.winner.length,
    'c6.winPrune': () => D.suiteV1.A.wins[D.suiteV1.A.methods.indexOf('prunesweep')],
    'c6.winInf': () => D.suiteV1.A.wins[D.suiteV1.A.methods.indexOf('inflate')],
    'c6.winCut': () => D.suiteV1.A.wins[D.suiteV1.A.methods.indexOf('cuthunt')],
    'c6.winSweep': () => D.suiteV1.A.wins[D.suiteV1.A.methods.indexOf('sweepband')],
    'c6.ties': () => D.suiteV1.A.ties,
    'c7.runs': () => L.rounds.round3.meta.n,
    'c7.sensors': () => hybridRows('both').length,
    'c7.lostBoth': () => hybridRows('both').filter((r) => r['prune-band'] > r.prunesweep && r['prune-band'] > r['inflate-top']).length,
    'c7.hybExp': () => hybridRows('both').find((r) => r.s === '3p3s')['prune-band'],
    'c7.pruneExp': () => hybridRows('both').find((r) => r.s === '3p3s').prunesweep,
    'c7.infExp': () => hybridRows('both').find((r) => r.s === '3p3s')['inflate-top'],
    'c9.runs': () => rows('suite3-v1'),
    'c9.commsInf': () => s3score('cheap', 'comms', 'p10', 'inflate'),
    'c9.commsPrune': () => s3score('cheap', 'comms', 'p10', 'prunesweep'),
    'c10.runs': () => rows('suite2-v1'),
    'c10.worlds': () => D.suite2.H.meta.worlds,
    'c10.hInfWins': () => s2('H', 'wins', 'inflate'),
    'c10.hInfMean': () => s2('H', 'meanRatio', 'inflate'),
    'c10.tPruneWins': () => s2('T', 'wins', 'prunesweep'),
    'c10.tPruneMean': () => s2('T', 'meanRatio', 'prunesweep'),
    'c10.tInfMean': () => s2('T', 'meanRatio', 'inflate'),
    'c10.tInfWorst': () => s2('T', 'worstRatio', 'inflate'),
    'c10.wPruneWorst': () => s2('W', 'worstRatio', 'prunesweep'),
    'c10.wBousWorst': () => s2('W', 'worstRatio', 'bous'),
    'c10.wInfWorst': () => s2('W', 'worstRatio', 'inflate'),
    'c10.switchMean': () => D.suite2.H.summary.switch.mean,
    'c10.switchWorst': () => D.suite2.H.summary.switch.worst,
    'c12.runs': () => rows('suite4-v1'),
    'c12.sInfWins': () => D.suite4.S.summary.wins[D.suite4.S.methods.indexOf('inflate')],
    'c12.stPruneWins': () => D.suite4.ST.summary.wins[D.suite4.ST.methods.indexOf('prunesweep')],
    'c12.q1f0': () => q('inflate', 1, 0, 'cheap', 'p20'),
    'c12.q1f12': () => q('inflate', 1, 12, 'cheap', 'p20'),
    'c13.walkBefore': () => D.driftFix.problems.before[D.driftFix.problems.classes.indexOf('walk')],
    'c13.walkAfter': () => D.driftFix.problems.after[D.driftFix.problems.classes.indexOf('walk')],
    'c14.runs': () => rows('suite4m-v2'),
    'c14.rankQ': () => rank('inflate-q'),
    'c14.rankCut': () => rank('cuthunt'),
    'c14.rankInf': () => rank('inflate'),
    'c14.rankPrune': () => rank('prunesweep'),
    'c14.rankBous': () => rank('bous'),
  });

  BTB.early = { STORY, PICKS, rowsOf, hbars, groupedBars, noData, has };
})();
