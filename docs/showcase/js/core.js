/* BetterThanBous test history: shared core.
 * window.BTB = { data, replays, colors, colorVar, marker, seq, fmt, get, chart, rerender,
 *                theme, onTheme, reducedMotion, ui: {...} }
 * Every chart registers through BTB.chart(id, render) so it redraws on resize and theme change.
 */
(function () {
  'use strict';
  const d3 = window.d3;

  // ---------- data ----------
  function readJSON(id) {
    const el = document.getElementById(id);
    if (!el) return null;
    const txt = el.textContent.trim();
    if (!txt || txt.startsWith('__')) return null;
    try { return JSON.parse(txt); } catch (e) { console.error('BTB: bad JSON in #' + id, e); return null; }
  }
  const data = readJSON('data') || {};
  const replays = readJSON('replays') || null;

  /** get('suite2.H.summary.inflate.mean') -> value or undefined. Array indices allowed: 'a.0.b'. */
  function get(path, root) {
    let cur = root === undefined ? data : root;
    for (const k of String(path).split('.')) {
      if (cur == null) return undefined;
      cur = cur[k];
    }
    return cur;
  }

  // ---------- formatting ----------
  const f0 = d3 ? d3.format(',.0f') : (v) => String(Math.round(v));
  const fmt = {
    int: (v) => (v == null || isNaN(v) ? '–' : f0(v)),
    f1: (v) => (v == null || isNaN(v) ? '–' : (+v).toFixed(1)),
    f2: (v) => (v == null || isNaN(v) ? '–' : (+v).toFixed(2)),
    f3: (v) => (v == null || isNaN(v) ? '–' : (+v).toFixed(3)),
    x: (v) => (v == null || isNaN(v) ? '–' : (+v).toFixed(2) + 'x'),
    x1: (v) => (v == null || isNaN(v) ? '–' : (+v).toFixed(1) + 'x'),
    pct: (v) => (v == null || isNaN(v) ? '–' : Math.round(v * 100) + '%'),
    pct1: (v) => (v == null || isNaN(v) ? '–' : (v * 100).toFixed(1) + '%'),
    k: (v) => (v == null || isNaN(v) ? '–' : (v >= 1e4 ? Math.round(v / 1000) + 'k' : f0(v))),
    ticks: (v) => (v == null || isNaN(v) ? '–' : f0(v) + ' ticks'),
    raw: (v) => (v == null ? '–' : String(v)),
  };
  fmt.auto = (v) => (typeof v === 'number' ? (Number.isInteger(v) ? fmt.int(v) : fmt.f2(v)) : fmt.raw(v));

  // ---------- theme ----------
  const root = document.documentElement;
  const mq = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  const rmq = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  function theme() {
    const t = root.getAttribute('data-theme');
    if (t === 'dark' || t === 'light') return t;
    return mq && mq.matches ? 'dark' : 'light';
  }
  const themeFns = [];
  function onTheme(fn) { themeFns.push(fn); }
  function fireTheme() { themeFns.forEach((fn) => { try { fn(theme()); } catch (e) { console.error(e); } }); }
  try {
    const saved = localStorage.getItem('btb-theme');
    if (saved === 'dark' || saved === 'light') root.setAttribute('data-theme', saved);
  } catch (e) { /* storage blocked */ }
  if (mq && mq.addEventListener) mq.addEventListener('change', () => { if (!root.hasAttribute('data-theme')) fireTheme(); });
  function setTheme(t) {
    root.setAttribute('data-theme', t);
    try { localStorage.setItem('btb-theme', t); } catch (e) { /* ignore */ }
    fireTheme();
  }
  const reducedMotion = () => !!(rmq && rmq.matches);

  // ---------- colours ----------
  const METHOD_ALIAS = {
    bous: 'bous', boustrophedon: 'bous', lawnmower: 'bous',
    sweepband: 'sweepband', inflate: 'inflate', cuthunt: 'cuthunt', prunesweep: 'prunesweep',
    'prunesweep-focus': 'prunesweep', prunefocus: 'prunesweep', hybrid: 'hybrid', lanehybrid: 'hybrid',
    oracle: 'ink', static: 'ink', switch: 'ink',
  };
  /** 'inflate', 'inflate-q', 'queued inflate', 'inflate_q1f12' -> base token name */
  function baseMethod(m) {
    const s = String(m || '').toLowerCase();
    if (METHOD_ALIAS[s]) return METHOD_ALIAS[s];
    if (s.includes('queue') || s.startsWith('qinf') || /inflate.?q/.test(s)) return 'inflate';
    for (const k of ['prunesweep', 'sweepband', 'cuthunt', 'inflate', 'bous', 'hybrid']) if (s.includes(k)) return k;
    if (s.startsWith('inf')) return 'inflate';
    return 'ink-2';
  }
  function isQueued(m) { const s = String(m || '').toLowerCase(); return s.includes('queue') || /inflate.?q|q\d+f\d+|qinf/.test(s); }
  function cssVar(name) { return getComputedStyle(root).getPropertyValue('--' + name).trim(); }
  /** Resolved colour string for a planner (reads the live CSS token). */
  function colors(method) { return cssVar(baseMethod(method)) || cssVar('ink-2'); }
  /** CSS var reference, theme-proof without re-render: 'var(--inflate)'. */
  function colorVar(method) { return 'var(--' + baseMethod(method) + ')'; }
  /** Marker spec: {shape: 'circle'|'square'|'ring', hollow, dash} */
  function marker(method) {
    const b = baseMethod(method);
    const q = isQueued(method);
    return {
      shape: b === 'sweepband' ? 'square' : b === 'bous' ? 'ring' : 'circle',
      hollow: q || b === 'bous',
      dash: b === 'sweepband' || b === 'bous' || q ? '5 3' : null,
    };
  }
  const LABEL = { bous: 'bous', sweepband: 'sweepband', inflate: 'Inflate', cuthunt: 'cuthunt', prunesweep: 'prunesweep', hybrid: 'lane hybrid' };
  function label(method) {
    const s = String(method || '');
    if (isQueued(s)) return 'queued Inflate';
    const low = s.toLowerCase();
    if (low === 'prunesweep-focus' || low === 'prunefocus') return 'prune-focus';
    return LABEL[low] || s;
  }
  /** Sequential plasma clipped per theme: t in [0,1]. */
  function seq(t) {
    const [a, b] = theme() === 'dark' ? [0.15, 1] : [0, 0.88];
    return d3.interpolatePlasma(a + (b - a) * Math.max(0, Math.min(1, t)));
  }
  /** Draw a planner marker into a d3 selection (g). */
  function drawMarker(g, method, x, y, r) {
    const m = marker(method);
    const col = colorVar(method);
    r = r || 5;
    let node;
    if (m.shape === 'square') node = g.append('rect').attr('x', x - r).attr('y', y - r).attr('width', 2 * r).attr('height', 2 * r).attr('rx', 1.5);
    else node = g.append('circle').attr('cx', x).attr('cy', y).attr('r', r);
    node.attr('fill', m.hollow ? 'var(--surface)' : col).attr('stroke', m.hollow ? col : 'var(--surface)').attr('stroke-width', m.hollow ? 2 : 1.5);
    return node;
  }

  // ---------- chart registry ----------
  const charts = new Map();
  /**
   * BTB.chart(id, render): render(el, ctx) where ctx = {width, theme, reduced, card}.
   * el is emptied before each render. Redraws on theme change and on width change.
   * If the render throws, the container shows a short error note instead of a blank.
   */
  function chart(id, render) {
    const el = document.getElementById(id);
    if (!el) { console.warn('BTB.chart: no container #' + id); return; }
    charts.set(id, { el, render, w: 0 });
    draw(id);
    if (window.ResizeObserver) {
      let raf = 0;
      new ResizeObserver(() => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => { const c = charts.get(id); if (c && Math.abs(c.el.clientWidth - c.w) > 8) draw(id); }); }).observe(el);
    }
  }
  function draw(id) {
    const c = charts.get(id);
    if (!c) return;
    const keep = c.el.querySelector(':scope > details.numbers');
    const wasOpen = keep && keep.open;
    c.el.innerHTML = '';
    c.w = c.el.clientWidth;
    const card = c.el.closest('.card');
    if (card && !c.el.getAttribute('aria-label')) {
      const h = card.querySelector('h3');
      if (h) c.el.setAttribute('aria-label', h.textContent.trim());
    }
    try {
      c.render(c.el, { width: Math.max(260, c.w || 600), theme: theme(), reduced: reducedMotion(), card });
      if (wasOpen) { const d = c.el.querySelector(':scope > details.numbers'); if (d) d.open = true; }
    } catch (e) {
      console.error('BTB chart #' + id, e);
      c.el.innerHTML = '<p class="chart-error">This chart could not be drawn (' + String(e.message || e).replace(/</g, '&lt;') + ').</p>';
    }
  }
  function rerender(id) { if (id) draw(id); else charts.forEach((_, k) => draw(k)); }
  onTheme(() => rerender());

  // ---------- svg basics ----------
  /** Create a responsive svg: returns {svg, g, w, h, m} with inner width/height. */
  function svgBox(el, width, height, m) {
    m = Object.assign({ top: 12, right: 16, bottom: 32, left: 48 }, m || {});
    const svg = d3.select(el).append('svg')
      .attr('viewBox', `0 0 ${width} ${height}`)
      .attr('width', width).attr('height', height)
      .attr('class', 'viz').attr('role', 'img');
    const lab = el.getAttribute('aria-label');
    if (lab) svg.attr('aria-label', lab);
    const g = svg.append('g').attr('transform', `translate(${m.left},${m.top})`);
    return { svg, g, w: width - m.left - m.right, h: height - m.top - m.bottom, m };
  }

  /** Log ticks for a ticks axis or a multiplier axis, restricted to domain. */
  function logTickValues(domain, kind) {
    const [lo, hi] = [Math.min(...domain), Math.max(...domain)];
    let cand;
    if (kind === 'mult') cand = [0.25, 0.33, 0.5, 0.67, 0.75, 1, 1.5, 2, 3, 5, 10, 20, 50];
    else {
      cand = [];
      for (let p = 1; p <= 1e6; p *= 10) for (const s of [1, 1.5, 2, 3, 5, 7]) cand.push(s * p);
    }
    let t = cand.filter((v) => v >= lo * 0.999 && v <= hi * 1.001);
    if (kind === 'mult') return t;
    if (t.length < 4) {
      const fine = [];
      for (let p = 1; p <= 1e6; p *= 10) for (const s of [1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 7, 8]) fine.push(s * p);
      t = fine.filter((v) => v >= lo * 0.999 && v <= hi * 1.001);
      if (t.length > 8) t = t.filter((v, i) => i % 2 === 0);
    }
    // thin out: keep 1,2,5 when too many
    if (t.length > 9) t = t.filter((v) => { const m = v / Math.pow(10, Math.floor(Math.log10(v))); return m === 1 || m === 2 || m === 5; });
    if (t.length > 9) t = t.filter((v) => { const m = v / Math.pow(10, Math.floor(Math.log10(v))); return m === 1; });
    return t;
  }
  /**
   * logAxis(g, scale, {orient='bottom'|'left', kind='ticks'|'mult', size (grid length), grid=true, limit=true, label})
   * Draws a recessive axis with log ticks (1x/1.5x/2x/3x for 'mult'; 100/150/200/300/500/700... for 'ticks'),
   * optional grid lines, and the 1,200-tick "7-minute limit" line when kind='ticks' and it is in range.
   */
  function logAxis(g, scale, o) {
    o = Object.assign({ orient: 'bottom', kind: 'ticks', size: 0, grid: true, limit: true, label: null, values: null }, o || {});
    let vals = o.values || logTickValues(scale.domain(), o.kind);
    // drop ticks closer than 34px to the previous one (keep 1x on multiplier axes)
    const kept = [];
    vals.forEach((v) => { const last = kept[kept.length - 1]; if (last === undefined || Math.abs(scale(v) - scale(last)) >= 34) kept.push(v); else if (o.kind === 'mult' && v === 1) kept[kept.length - 1] = v; });
    vals = kept;
    const tf = o.kind === 'mult' ? (v) => (v >= 1 ? (+v.toFixed(2)) + 'x' : (+v.toFixed(2)) + 'x') : (v) => f0(v);
    const ax = (o.orient === 'left' ? d3.axisLeft(scale) : d3.axisBottom(scale)).tickValues(vals).tickFormat(tf).tickSizeOuter(0).tickSize(0).tickPadding(8);
    const a = g.append('g').attr('class', 'axis');
    if (o.orient === 'bottom' && o.size) a.attr('transform', `translate(0,${o.size})`);
    a.call(ax);
    a.select('.domain').remove();
    if (o.grid && o.size) {
      const gg = g.insert('g', ':first-child').attr('class', 'grid');
      vals.forEach((v) => {
        const p = scale(v);
        if (o.orient === 'left') gg.append('line').attr('x1', 0).attr('x2', o.gridLen || 0).attr('y1', p).attr('y2', p);
        else gg.append('line').attr('x1', p).attr('x2', p).attr('y1', 0).attr('y2', o.size);
      });
      if (o.kind === 'mult' && scale.domain()[0] <= 1) {
        const p = scale(1);
        if (o.orient === 'left') gg.append('line').attr('class', 'base').attr('x1', 0).attr('x2', o.gridLen || 0).attr('y1', p).attr('y2', p);
        else gg.append('line').attr('class', 'base').attr('x1', p).attr('x2', p).attr('y1', 0).attr('y2', o.size);
      }
    }
    if (o.kind === 'ticks' && o.limit) limitLine(g, scale, { orient: o.orient, size: o.orient === 'left' ? (o.gridLen || 0) : o.size });
    if (o.label) {
      if (o.orient === 'left') a.append('text').attr('class', 'axis-label').attr('x', -8).attr('y', -6).attr('text-anchor', 'start').attr('transform', null).text(o.label).attr('x', 0 - 40);
      else a.append('text').attr('class', 'axis-label').attr('x', scale.range()[1]).attr('y', 30).attr('text-anchor', 'end').text(o.label);
    }
    return a;
  }
  /** The 1,200-tick "7-minute limit" reference line. orient: the axis that carries ticks. */
  function limitLine(g, scale, o) {
    o = Object.assign({ orient: 'bottom', size: 0, value: 1200, text: '7-minute limit' }, o || {});
    const [lo, hi] = d3.extent(scale.domain());
    if (o.value < lo || o.value > hi) return null;
    const p = scale(o.value);
    const l = g.append('g').attr('class', 'limit');
    if (o.orient === 'left') {
      l.append('line').attr('x1', 0).attr('x2', o.size).attr('y1', p).attr('y2', p);
      l.append('text').attr('x', o.size).attr('y', p - 5).attr('text-anchor', 'end').text(o.text);
    } else {
      l.append('line').attr('x1', p).attr('x2', p).attr('y1', -4).attr('y2', o.size);
      const nearEnd = p > d3.max(scale.range()) - 100;
      l.append('text').attr('x', nearEnd ? p - 4 : p + 4).attr('y', 6).attr('text-anchor', nearEnd ? 'end' : 'start').text(o.text);
    }
    return l;
  }
  /** Plain linear/band axis with the same recessive style. */
  function axis(g, ax, o) {
    o = o || {};
    const a = g.append('g').attr('class', 'axis');
    if (o.y != null) a.attr('transform', `translate(0,${o.y})`);
    if (o.x != null) a.attr('transform', `translate(${o.x},0)`);
    a.call(ax.tickSizeOuter(0));
    if (!o.keepDomain) a.select('.domain').remove();
    return a;
  }

  /** Width in px of the widest label (canvas measure). font defaults to 12px Inter. */
  let measureCtx = null;
  function textWidth(labels, font) {
    if (!measureCtx) measureCtx = document.createElement('canvas').getContext('2d');
    measureCtx.font = font || '12px Inter, system-ui, sans-serif';
    return Math.ceil(d3.max(labels, (s) => measureCtx.measureText(String(s)).width) || 0);
  }
  /** Label column width: fits the widest label (+pad) but never more than max or share of width. */
  function labelWidth(labels, width, o) {
    o = Object.assign({ font: null, pad: 14, max: 220, share: 0.45, min: 40 }, o || {});
    return Math.max(o.min, Math.min(textWidth(labels, o.font) + o.pad, o.max, width * o.share));
  }

  // ---------- tooltip ----------
  let tipEl = null;
  function tooltip() {
    if (!tipEl) {
      tipEl = document.createElement('div');
      tipEl.className = 'tip';
      tipEl.setAttribute('role', 'status');
      tipEl.hidden = true;
      document.body.appendChild(tipEl);
      window.addEventListener('scroll', () => { tipEl.hidden = true; }, { passive: true });
    }
    return {
      show(ev, html) {
        tipEl.innerHTML = html;
        tipEl.hidden = false;
        const pad = 12;
        const r = tipEl.getBoundingClientRect();
        let x = (ev.clientX != null ? ev.clientX : 0) + pad;
        let y = (ev.clientY != null ? ev.clientY : 0) + pad;
        if (ev.clientX == null && ev.target && ev.target.getBoundingClientRect) {
          const t = ev.target.getBoundingClientRect(); x = t.right + pad; y = t.top;
        }
        if (x + r.width > window.innerWidth - 8) x = Math.max(8, x - r.width - 2 * pad);
        if (y + r.height > window.innerHeight - 8) y = Math.max(8, y - r.height - 2 * pad);
        tipEl.style.left = x + 'px';
        tipEl.style.top = y + 'px';
      },
      hide() { tipEl.hidden = true; },
    };
  }
  /** Attach hover + focus tooltip to a d3 selection. html(d) returns the content. */
  function hover(sel, html) {
    const t = tooltip();
    sel.attr('tabindex', 0)
      .on('mouseenter mousemove', function (ev, d) { t.show(ev, html(d, this)); d3.select(this).classed('hot', true); })
      .on('mouseleave blur', function () { t.hide(); d3.select(this).classed('hot', false); })
      .on('focus', function (ev, d) { t.show({ target: this }, html(d, this)); d3.select(this).classed('hot', true); });
    return sel;
  }

  // ---------- legend / direct labels ----------
  /** legend(el, items=[{key, label?, kind?:'line'|'dot'|'swatch'}], {prepend=true}) -> HTML legend row. */
  function legend(el, items, o) {
    o = Object.assign({ prepend: true }, o || {});
    const box = document.createElement('div');
    box.className = 'legend';
    items.forEach((it) => {
      const m = marker(it.key);
      const span = document.createElement('span');
      span.className = 'lg';
      const col = it.color || colorVar(it.key);
      const sw = it.kind === 'line'
        ? `<svg width="22" height="10" aria-hidden="true"><line x1="1" x2="21" y1="5" y2="5" stroke="${col}" stroke-width="2" ${m.dash ? `stroke-dasharray="${m.dash}"` : ''}/></svg>`
        : it.kind === 'swatch'
          ? `<svg width="12" height="12" aria-hidden="true"><rect x="0.5" y="0.5" width="11" height="11" rx="3" fill="${col}"/></svg>`
          : `<svg width="12" height="12" aria-hidden="true">${m.shape === 'square' ? `<rect x="1.5" y="1.5" width="9" height="9" rx="1.5"` : `<circle cx="6" cy="6" r="4.5"`} fill="${m.hollow ? 'none' : col}" stroke="${col}" stroke-width="${m.hollow ? 2 : 0}"/></svg>`;
      span.innerHTML = sw + `<span>${it.label || label(it.key)}</span>`;
      box.appendChild(span);
    });
    if (o.prepend && el.firstChild) el.insertBefore(box, el.firstChild); else el.appendChild(box);
    return box;
  }
  /**
   * directLabels(g, items=[{x, y, text, key?}], {minGap=13, x0, anchor='start', top=0, bottom=Infinity})
   * Places labels at x, nudging y apart so they do not collide. Text uses ink tokens; a small
   * marker in the planner colour carries identity.
   */
  function directLabels(g, items, o) {
    o = Object.assign({ minGap: 13, anchor: 'start', top: -Infinity, bottom: Infinity, dx: 6, swatch: true }, o || {});
    const its = items.map((d) => Object.assign({ ty: d.y }, d)).sort((a, b) => a.y - b.y);
    for (let i = 1; i < its.length; i++) if (its[i].ty - its[i - 1].ty < o.minGap) its[i].ty = its[i - 1].ty + o.minGap;
    const over = its.length ? its[its.length - 1].ty - o.bottom : 0;
    if (over > 0) { its.forEach((d) => { d.ty -= over; }); for (let i = its.length - 2; i >= 0; i--) if (its[i + 1].ty - its[i].ty < o.minGap) its[i].ty = its[i + 1].ty - o.minGap; }
    const lg = g.append('g').attr('class', 'dlabels');
    its.forEach((d) => {
      const x = d.x + (o.anchor === 'end' ? -o.dx : o.dx);
      if (Math.abs(d.ty - d.y) > 2) lg.append('line').attr('class', 'leader').attr('x1', d.x).attr('x2', x).attr('y1', d.y).attr('y2', d.ty);
      lg.append('text').attr('x', x + (o.swatch && d.key && o.anchor !== 'end' ? 0 : 0)).attr('y', d.ty).attr('dy', '0.35em')
        .attr('text-anchor', o.anchor).attr('class', 'dlabel' + (d.strong ? ' strong' : '')).text(d.text);
    });
    return lg;
  }

  // ---------- numbers table ----------
  /**
   * numbersTable(el, columns=[{key, label, fmt?:fn|string, num?:bool}], rows=[{}], {summary='Show numbers', caption, note})
   * Appends a closed <details class="numbers"> with a scrollable table.
   */
  function numbersTable(el, columns, rows, o) {
    o = Object.assign({ summary: 'Show numbers' }, o || {});
    const det = document.createElement('details');
    det.className = 'numbers';
    const fmtOf = (c) => (typeof c.fmt === 'function' ? c.fmt : fmt[c.fmt] || fmt.auto);
    const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;');
    let h = `<summary>${esc(o.summary)}</summary><div class="table-wrap"><table>`;
    if (o.caption) h += `<caption>${esc(o.caption)}</caption>`;
    h += '<thead><tr>' + columns.map((c) => `<th scope="col"${c.num !== false && c.fmt ? ' class="num"' : ''}>${esc(c.label || c.key)}</th>`).join('') + '</tr></thead><tbody>';
    rows.forEach((r) => {
      h += '<tr>' + columns.map((c, i) => {
        const v = typeof c.value === 'function' ? c.value(r) : r[c.key];
        const txt = c.fmt ? fmtOf(c)(v) : v == null ? '–' : esc(v);
        return i === 0 ? `<th scope="row">${txt}</th>` : `<td${c.fmt ? ' class="num"' : ''}>${txt}</td>`;
      }).join('') + '</tr>';
    });
    h += '</tbody></table></div>';
    if (o.note) h += `<p class="note">${esc(o.note)}</p>`;
    det.innerHTML = h;
    el.appendChild(det);
    return det;
  }

  // ---------- controls ----------
  /**
   * toggle(el, options=[{value, label}], value, onChange, {label}) -> {el, set(v), get()}
   * Segmented control (radio-group semantics). Inserted at the top of el by default.
   */
  function toggle(el, options, value, onChange, o) {
    o = Object.assign({ prepend: true, label: 'View' }, o || {});
    const box = document.createElement('div');
    box.className = 'seg';
    box.setAttribute('role', 'radiogroup');
    box.setAttribute('aria-label', o.label);
    let cur = value;
    const btns = options.map((op) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = op.label;
      b.setAttribute('role', 'radio');
      b.addEventListener('click', () => { if (cur !== op.value) { set(op.value); onChange && onChange(op.value); } });
      box.appendChild(b);
      return [op.value, b];
    });
    function set(v) { cur = v; btns.forEach(([val, b]) => b.setAttribute('aria-checked', String(val === v))); }
    set(value);
    if (o.prepend && el.firstChild) el.insertBefore(box, el.firstChild); else el.appendChild(box);
    return { el: box, set, get: () => cur };
  }
  let sliderN = 0;
  /**
   * slider(el, {min, max, step=1, value, label, fmt:fn, onInput:fn(v), values?:array, play?:bool, interval=900})
   * values (optional) maps the integer index to arbitrary values. Returns {el, set(v), get(), input}.
   */
  function slider(el, o) {
    o = Object.assign({ step: 1, label: 'Value', fmt: (v) => v, prepend: true, interval: 900 }, o || {});
    const id = 'btb-sl-' + (++sliderN) + '-' + (el.id || 'x');
    const useVals = Array.isArray(o.values);
    const box = document.createElement('div');
    box.className = 'slider';
    const min = useVals ? 0 : o.min, max = useVals ? o.values.length - 1 : o.max;
    const start = useVals ? Math.max(0, o.values.indexOf(o.value)) : o.value;
    box.innerHTML = `<label for="${id}">${o.label}</label><input id="${id}" type="range" min="${min}" max="${max}" step="${useVals ? 1 : o.step}" value="${start}"><output for="${id}"></output>` +
      (o.play ? '<button type="button" class="play" aria-label="Play">Play</button>' : '');
    const input = box.querySelector('input');
    const out = box.querySelector('output');
    const val = () => (useVals ? o.values[+input.value] : +input.value);
    const show = () => { out.textContent = o.fmt(val()); };
    input.addEventListener('input', () => { show(); o.onInput && o.onInput(val()); });
    show();
    let timer = null;
    if (o.play) {
      const pb = box.querySelector('.play');
      const stop = () => { clearInterval(timer); timer = null; pb.textContent = 'Play'; pb.setAttribute('aria-label', 'Play'); };
      pb.addEventListener('click', () => {
        if (timer) return stop();
        pb.textContent = 'Pause'; pb.setAttribute('aria-label', 'Pause');
        if (+input.value >= max) input.value = min;
        const step = () => {
          const nv = +input.value + (useVals ? 1 : o.step);
          if (nv > max) return stop();
          input.value = nv; show(); o.onInput && o.onInput(val());
        };
        step();
        timer = setInterval(step, reducedMotion() ? o.interval * 1.5 : o.interval);
      });
    }
    if (o.prepend && el.firstChild) el.insertBefore(box, el.firstChild); else el.appendChild(box);
    return {
      el: box, input,
      set(v) { input.value = useVals ? Math.max(0, o.values.indexOf(v)) : v; show(); },
      get: val,
    };
  }

  // ---------- heatmap ----------
  /**
   * heatmap(el, {rows:[labels], cols:[labels], value:(ri,ci)=>number|null, color:(v)=>css, fmt:fn,
   *              tip:(ri,ci,v)=>html, width, cellMin=28, rowLabelW=120, colTitle, rowTitle, cellText=true,
   *              textColor:(v)=>css})
   * Returns {svg, cell(ri,ci) selection}. Cells keep a 2px surface gap.
   */
  function heatmap(el, o) {
    o = Object.assign({ cellMin: 28, rowLabelW: 120, fmt: fmt.f2, cellText: true, colLabelH: 34 }, o || {});
    const nc = o.cols.length, nr = o.rows.length;
    const avail = (o.width || el.clientWidth || 600) - o.rowLabelW - 8;
    const cw = Math.max(o.cellMin, Math.min(72, avail / nc));
    const ch = Math.max(o.cellMin, Math.min(40, cw));
    const W = o.rowLabelW + cw * nc + 8, H = o.colLabelH + ch * nr + (o.colTitle ? 4 : 0) + 4;
    const wrap = document.createElement('div');
    wrap.className = 'scroll-x';
    el.appendChild(wrap);
    const { svg, g } = svgBox(wrap, W, H, { top: o.colLabelH, left: o.rowLabelW, right: 8, bottom: 4 });
    const cols = g.append('g').attr('class', 'axis');
    o.cols.forEach((c, i) => cols.append('text').attr('x', i * cw + cw / 2).attr('y', -8).attr('text-anchor', 'middle').text(c));
    if (o.colTitle) g.append('text').attr('class', 'axis-label').attr('x', 0).attr('y', -o.colLabelH + 10).text(o.colTitle);
    const rows = g.append('g').attr('class', 'axis');
    o.rows.forEach((r, i) => rows.append('text').attr('x', -8).attr('y', i * ch + ch / 2).attr('dy', '0.35em').attr('text-anchor', 'end').text(r));
    const cells = [];
    for (let ri = 0; ri < nr; ri++) for (let ci = 0; ci < nc; ci++) cells.push({ ri, ci, v: o.value(ri, ci) });
    const cg = g.append('g');
    const sel = cg.selectAll('g.cell').data(cells).join('g').attr('class', 'cell')
      .attr('transform', (d) => `translate(${d.ci * cw},${d.ri * ch})`);
    sel.append('rect').attr('x', 1).attr('y', 1).attr('width', cw - 2).attr('height', ch - 2).attr('rx', 3)
      .attr('fill', (d) => (d.v == null || isNaN(d.v) ? 'var(--surface-2)' : o.color(d.v)));
    if (o.cellText && cw >= 30) {
      sel.append('text').attr('x', cw / 2).attr('y', ch / 2).attr('dy', '0.35em').attr('text-anchor', 'middle')
        .attr('class', 'cell-text').attr('fill', (d) => (o.textColor ? o.textColor(d.v) : autoText(d.v == null ? null : o.color(d.v))))
        .text((d) => (d.v == null || isNaN(d.v) ? '' : o.fmt(d.v)));
    }
    if (o.tip) hover(sel, (d) => o.tip(d.ri, d.ci, d.v));
    return { svg, sel, cw, ch };
  }
  /** Pick ink or inverse text for a fill colour. */
  function autoText(fill) {
    if (!fill) return 'var(--muted)';
    const c = d3.color(fill);
    if (!c) return 'var(--ink)';
    const { r, g, b } = c.rgb();
    const L = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
    return L > 0.55 ? '#0b1626' : '#ffffff';
  }

  // ---------- dumbbell ----------
  /**
   * dumbbell(el, {rows:[{label, points:[{key, value, label?}]}], x:{type:'log'|'linear', kind:'mult'|'ticks', domain?},
   *               width, rowH=30, labelW=130, fmt, tip, title, refLine})
   * One row per item; a thin connector spans min..max; each point is a planner marker.
   */
  function dumbbell(el, o) {
    o = Object.assign({ rowH: 30, labelW: 130, fmt: fmt.f2, x: { type: 'log', kind: 'mult' } }, o || {});
    const width = o.width || el.clientWidth || 600;
    const labelW = labelWidth(o.rows.map((r) => r.label), width, { max: o.labelW });
    const H = o.rows.length * o.rowH + 40;
    const { svg, g, w } = svgBox(el, width, H, { top: 8, left: labelW, right: 20, bottom: 30 });
    const all = o.rows.flatMap((r) => r.points.map((p) => p.value)).filter((v) => v != null && isFinite(v));
    let dom = o.x.domain || d3.extent(all);
    let x;
    if (o.x.type === 'log') {
      dom = o.x.domain || [Math.min(dom[0], o.x.kind === 'mult' ? 1 : dom[0]) * 0.92, dom[1] * 1.08];
      x = d3.scaleLog().domain(dom).range([0, w]);
    } else {
      x = d3.scaleLinear().domain(o.x.domain || [Math.min(0, dom[0]), dom[1]]).nice().range([0, w]);
    }
    const ih = o.rows.length * o.rowH;
    if (o.x.type === 'log') logAxis(g, x, { orient: 'bottom', kind: o.x.kind || 'mult', size: ih, label: o.x.label, limit: o.x.limit !== false });
    else { axis(g, d3.axisBottom(x).ticks(Math.max(3, Math.floor(w / 80))).tickSize(-ih).tickPadding(8), { y: ih }).attr('class', 'axis grid-axis'); }
    o.rows.forEach((r, i) => {
      const y = i * o.rowH + o.rowH / 2;
      const rg = g.append('g').attr('class', 'db-row');
      rg.append('text').attr('class', 'row-label').attr('x', -10).attr('y', y).attr('dy', '0.35em').attr('text-anchor', 'end').text(r.label);
      const vs = r.points.map((p) => p.value).filter((v) => v != null && isFinite(v));
      if (vs.length > 1) rg.append('line').attr('class', 'connector').attr('x1', x(d3.min(vs))).attr('x2', x(d3.max(vs))).attr('y1', y).attr('y2', y);
      r.points.forEach((p) => {
        if (p.value == null || !isFinite(p.value)) return;
        const pg = rg.append('g').attr('class', 'pt').datum({ row: r, p });
        pg.append('circle').attr('cx', x(p.value)).attr('cy', y).attr('r', 12).attr('fill', 'transparent');
        drawMarker(pg, p.key, x(p.value), y, 6);
        if (o.tip) hover(pg, () => o.tip(r, p));
        else hover(pg, () => `<b>${r.label}</b><br>${p.label || label(p.key)}: ${o.fmt(p.value)}`);
      });
    });
    return { svg, g, x, w };
  }

  // ---------- small helpers for chart code ----------
  /** Card subtitle tag like "40x75 field · 10 seeds" appended to a chart's card if missing. */
  function note(el, html) {
    const p = document.createElement('p');
    p.className = 'chart-note';
    p.innerHTML = html;
    el.appendChild(p);
    return p;
  }
  function transition(sel, ms) { return reducedMotion() ? sel : sel.transition().duration(ms || 600).ease(d3.easeCubicOut); }

  // ---------- numbers in text ----------
  /**
   * Fill <span data-num="path" data-fmt="int|f1|f2|x|pct|k|raw" data-scale="1"> from a data.json path, or
   * <span data-n="name"> from a named getter registered in BTB.nums[name] = (data, BTB) => value.
   */
  const nums = {};
  function fillNumbers(scope) {
    (scope || document).querySelectorAll('[data-num],[data-n]').forEach((el) => {
      const key = el.getAttribute('data-num') || el.getAttribute('data-n');
      let v;
      if (el.hasAttribute('data-n')) {
        const fn = nums[key];
        try { v = fn ? fn(data, window.BTB) : undefined; } catch (e) { v = undefined; }
        if (v === null) v = undefined;
      } else v = get(key);
      const sc = el.getAttribute('data-scale');
      if (typeof v === 'number' && sc) v *= +sc;
      const f = fmt[el.getAttribute('data-fmt') || 'auto'] || fmt.auto;
      if (v === undefined || (typeof v === 'number' && isNaN(v))) { v = undefined; el.classList.add('num-missing'); console.warn('BTB: missing number', key); }
      el.textContent = v === undefined ? '–' : f(v);
    });
  }

  // ---------- nav rail + chips ----------
  function initNav() {
    const links = Array.from(document.querySelectorAll('.rail a[href^="#"], .chips a[href^="#"]'));
    const targets = Array.from(new Set(links.map((a) => a.getAttribute('href').slice(1))))
      .map((id) => document.getElementById(id)).filter(Boolean);
    if (!targets.length || !window.IntersectionObserver) return;
    let current = null;
    const visible = new Map();
    const setCur = (id) => {
      if (id === current) return;
      current = id;
      links.forEach((a) => {
        const on = a.getAttribute('href') === '#' + id;
        a.classList.toggle('on', on);
        if (on) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
        if (on && a.closest('.chips')) {
          const strip = a.closest('.chips');
          const l = a.offsetLeft - strip.clientWidth / 2 + a.clientWidth / 2;
          strip.scrollTo({ left: l, behavior: reducedMotion() ? 'auto' : 'smooth' });
        }
      });
    };
    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => { if (e.isIntersecting) visible.set(e.target.id, e.target); else visible.delete(e.target.id); });
      let best = null, bestTop = Infinity;
      visible.forEach((el, id) => { const t = Math.abs(el.getBoundingClientRect().top); if (t < bestTop) { bestTop = t; best = id; } });
      if (best) setCur(best);
    }, { rootMargin: '-15% 0px -70% 0px' });
    targets.forEach((t) => io.observe(t));
  }

  // ---------- glossary popovers ----------
  function initGlossary() {
    const defs = {};
    document.querySelectorAll('#glossary dt[id]').forEach((dt) => {
      const dd = dt.nextElementSibling;
      defs[dt.id.replace(/^g-/, '')] = { term: dt.textContent.trim(), def: dd ? dd.innerHTML : '' };
    });
    const pop = document.createElement('div');
    pop.className = 'gpop';
    pop.setAttribute('role', 'tooltip');
    pop.id = 'gpop';
    pop.hidden = true;
    document.body.appendChild(pop);
    let pinned = null;
    const place = (el) => {
      const r = el.getBoundingClientRect();
      pop.hidden = false;
      const pr = pop.getBoundingClientRect();
      let x = Math.min(window.innerWidth - pr.width - 12, Math.max(12, r.left));
      let y = r.bottom + 8;
      if (y + pr.height > window.innerHeight - 8) y = r.top - pr.height - 8;
      pop.style.left = x + 'px';
      pop.style.top = y + 'px';
    };
    const show = (el) => {
      const d = defs[el.getAttribute('data-term')];
      if (!d) return;
      pop.innerHTML = `<b>${d.term}</b><span>${d.def}</span>`;
      place(el);
      el.setAttribute('aria-describedby', 'gpop');
    };
    const hide = () => { pop.hidden = true; pinned = null; };
    document.querySelectorAll('.term[data-term]').forEach((el) => {
      if (!defs[el.getAttribute('data-term')]) { console.warn('BTB: glossary term missing', el.getAttribute('data-term')); return; }
      el.setAttribute('tabindex', '0');
      el.setAttribute('role', 'button');
      el.addEventListener('mouseenter', () => { if (!pinned) show(el); });
      el.addEventListener('mouseleave', () => { if (!pinned) hide(); });
      el.addEventListener('focus', () => show(el));
      el.addEventListener('blur', () => { if (pinned !== el) hide(); });
      el.addEventListener('click', (e) => { e.stopPropagation(); if (pinned === el) hide(); else { pinned = el; show(el); } });
      el.addEventListener('keydown', (e) => { if (e.key === 'Escape') hide(); });
    });
    document.addEventListener('click', (e) => { if (pinned && !pop.contains(e.target)) hide(); });
    window.addEventListener('scroll', () => { if (!pop.hidden) hide(); }, { passive: true });
  }

  function initThemeToggle() {
    const b = document.getElementById('theme-toggle');
    if (!b) return;
    const sync = () => {
      const t = theme();
      b.setAttribute('aria-label', t === 'dark' ? 'Switch to light theme' : 'Switch to dark theme');
      b.setAttribute('data-mode', t);
    };
    b.addEventListener('click', () => { setTheme(theme() === 'dark' ? 'light' : 'dark'); sync(); });
    onTheme(sync);
    sync();
  }

  window.BTB = {
    data, replays, get, fmt,
    colors, colorVar, cssVar, marker, label, baseMethod, isQueued, seq, drawMarker, autoText,
    theme, setTheme, onTheme, reducedMotion,
    chart, rerender,
    ui: { svgBox, textWidth, labelWidth, axis, logAxis, logTickValues, limitLine, legend, tooltip, hover, directLabels, heatmap, dumbbell, numbersTable, toggle, slider, note, transition },
    fillNumbers, nums,
  };

  function boot() {
    fillNumbers();
    initNav();
    initGlossary();
    initThemeToggle();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
