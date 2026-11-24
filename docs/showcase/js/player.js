/* BetterThanBous test history: replay player (R1-R5) and concept animations (C1-C3).
 * Reads window.BTB.replays (replays.json, see SPEC.md) and renders into div.replay#replay-<id>.
 * No chart library: canvas for the fields, a little SVG for C3. */
(() => {
  'use strict';

  const BTB = window.BTB || (window.BTB = {});
  const TICK_S = 0.35;          // seconds of mission time per tick
  const LIMIT = 1200;           // the 7-minute limit, in ticks
  const KEY_EVERY = 64;         // keyframe spacing for seeking
  const TRAIL = 60;             // ticks of drone trail
  const BASE_TPS = 30;          // ticks per second at 1x
  const MAX_CLEAR = 5;          // planners cap the width they aim for (algs.py maxClearance)
  const FFLATE = 'https://cdn.jsdelivr.net/npm/fflate@0.8.2/umd/index.js';
  const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ---------------- theme ---------------- */
  const isDark = () => {
    const t = document.documentElement.getAttribute('data-theme');
    if (t === 'dark' || t === 'light') return t === 'dark';
    return window.matchMedia('(prefers-color-scheme: dark)').matches;
  };
  const PLANNER_FALLBACK = {
    light: { sweepband: '#1b068d', inflate: '#7e03a8', cuthunt: '#c8417a', prunesweep: '#dd6a2a', bous: '#6e6a80' },
    dark: { sweepband: '#9aa0ff', inflate: '#b13fd0', cuthunt: '#e5578a', prunesweep: '#fca636', bous: '#a7a3bd' },
  };
  const NEUTRAL = {
    light: { unknown: '#d9d6e0', read: '#ebe9f0', cert: '#fbfbfd', ink: '#1d1b26', grid: '#c6c2d0', miss: '#c0262d', ev0: [217, 214, 224], ev1: [251, 251, 253] },
    dark: { unknown: '#26243a', read: '#4a4760', cert: '#8f8ca6', ink: '#f4f2fa', grid: '#4a4657', miss: '#ff6b6b', ev0: [38, 36, 58], ev1: [143, 140, 166] },
  };
  let palCache = null;
  function pal() {
    if (palCache) return palCache;
    const mode = isDark() ? 'dark' : 'light';
    const cs = getComputedStyle(document.documentElement);
    const tok = (n, fb) => (cs.getPropertyValue(n) || '').trim() || fb;
    const n = NEUTRAL[mode];
    palCache = {
      mode, ...n,
      ink: tok('--ink', n.ink),
      surface: tok('--surface', tok('--bg', mode === 'dark' ? '#16151c' : '#ffffff')),
      text: tok('--text', n.ink),
      muted: tok('--muted', mode === 'dark' ? '#a7a3bd' : '#5b5769'),
      miss: tok('--miss', n.miss),
      planner: (alg) => {
        const key = algKey(alg);
        if (typeof BTB.colors === 'function') { try { const c = BTB.colors(key); if (c) return c; } catch (e) { /* fall through */ } }
        return tok('--' + key, PLANNER_FALLBACK[mode][key]);
      },
    };
    return palCache;
  }
  const themeListeners = new Set();
  function onTheme() { palCache = null; themeListeners.forEach((f) => f()); }
  new MutationObserver(onTheme).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class'] });
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', onTheme);

  function algKey(alg) {
    const a = String(alg || '').toLowerCase();
    for (const k of ['sweepband', 'prunesweep', 'cuthunt', 'inflate', 'bous']) if (a.includes(k)) return k;
    if (a.includes('lawn') || a.includes('boustro')) return 'bous';
    return 'inflate';
  }
  const isQueued = (track) => /queue|q\d+f\d+/i.test(track.label || '') || !!(track.settings && (track.settings.QUEUE > 1 || track.settings.queue));

  /* ---------------- styles (scoped to the player) ---------------- */
  const STYLE = `
.btb-rp{font-family:var(--font-body,Inter,system-ui,sans-serif);color:var(--ink,inherit);}
.btb-rp-top{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 10px}
.btb-rp-seg{display:inline-flex;border:1px solid var(--line,#8884);border-radius:8px;overflow:hidden}
.btb-rp-seg button,.btb-rp-btn{font:500 12px/1 var(--font-mono,'JetBrains Mono',ui-monospace,monospace);background:transparent;color:inherit;border:0;padding:7px 10px;cursor:pointer;min-height:30px}
.btb-rp-seg button+button{border-left:1px solid var(--line,#8884)}
.btb-rp-seg button[aria-pressed=true]{background:var(--ink,#222);color:var(--bg,#fff)}
.btb-rp-btn{border:1px solid var(--line,#8884);border-radius:8px}
.btb-rp-btn:focus-visible,.btb-rp-seg button:focus-visible,.btb-rp:focus-visible{outline:2px solid var(--focus,#7e03a8);outline-offset:2px}
.btb-rp-stage{display:flex;gap:16px;justify-content:center;flex-wrap:nowrap}
.btb-rp-fig{margin:0;display:flex;flex-direction:column;align-items:center;gap:4px;min-width:0}
.btb-rp-lab{font:600 12px/1.3 var(--font-mono,'JetBrains Mono',monospace);display:flex;gap:6px;align-items:center;text-align:center}
.btb-rp-key{display:inline-block;width:14px;height:3px;border-radius:2px}
.btb-rp-cv{display:block;border-radius:4px;touch-action:pan-y}
.btb-rp-badge{font:500 11px/1.2 var(--font-mono,'JetBrains Mono',monospace);padding:3px 7px;border-radius:999px;border:1px solid var(--line,#8884);color:var(--muted,#666);min-height:18px}
.btb-rp-badge.done{color:var(--ink,#222);border-color:currentColor}
.btb-rp-badge.unsafe{color:var(--miss,#c0262d);border-color:currentColor;white-space:normal;text-align:center;max-width:100%}
.btb-rp-ctl{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}
.btb-rp-scrub{position:relative;flex:1 1 220px;min-width:160px;height:30px;margin-top:10px;display:flex;align-items:center}
.btb-rp-scrub input{width:100%;margin:0;accent-color:var(--accent,#333)}
.btb-rp-mark{position:absolute;top:0;bottom:0;width:0;border-left:2px dashed var(--muted,#888);pointer-events:none}
.btb-rp-mark span{position:absolute;top:-14px;left:-2px;font:500 10px/1 var(--font-mono,monospace);color:var(--muted,#666);white-space:nowrap;transform:translateX(-50%)}
.btb-rp-time{font:500 12px/1.2 var(--font-mono,'JetBrains Mono',monospace);font-variant-numeric:tabular-nums;min-width:12.5em}
.btb-rp-cap{font-size:13px;color:var(--muted,#666);margin:8px 0 0}
.btb-rp-legend{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12px;color:var(--muted,#666);margin-top:8px}
.btb-rp-legend i{display:inline-block;width:11px;height:11px;border-radius:2px;vertical-align:-1px;margin-right:4px;border:1px solid var(--line,#8884)}
.btb-rp-note{font:500 11px/1.3 var(--font-mono,monospace);color:var(--muted,#666)}
.btb-rp-err{font-size:13px;color:var(--muted,#666);padding:12px;border:1px dashed var(--line,#8884);border-radius:8px}
.btb-c-row{display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;margin:0 0 10px}
.btb-c-row label{font:500 12px/1 var(--font-mono,monospace);display:flex;gap:8px;align-items:center;white-space:nowrap}
.btb-c-row input[type=range]{width:min(180px,40vw);accent-color:var(--accent,#333)}
.btb-c-pair{display:flex;gap:16px;justify-content:center}
.btb-c3 svg{display:block;max-width:100%;height:auto;margin:0 auto}
@media (max-width:520px){.btb-rp-stage,.btb-c-pair{gap:10px}.btb-rp-time{min-width:0}}
`;
  function injectStyle() {
    if (document.getElementById('btb-player-style')) return;
    const s = document.createElement('style');
    s.id = 'btb-player-style';
    s.textContent = STYLE;
    document.head.appendChild(s);
  }

  /* ---------------- decoding ---------------- */
  function b64(s) {
    const bin = atob(s);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }
  let fflatePromise = null;
  function loadFflate() {
    if (window.fflate) return Promise.resolve(window.fflate);
    if (!fflatePromise) {
      fflatePromise = new Promise((res, rej) => {
        const s = document.createElement('script');
        s.src = FFLATE;
        s.onload = () => res(window.fflate);
        s.onerror = rej;
        document.head.appendChild(s);
      });
    }
    return fflatePromise;
  }
  async function gunzip(u8) {
    if (typeof DecompressionStream !== 'undefined') {
      const stream = new Blob([u8]).stream().pipeThrough(new DecompressionStream('gzip'));
      return new Uint8Array(await new Response(stream).arrayBuffer());
    }
    const ff = await loadFflate();
    return ff.gunzipSync(u8);
  }

  class Reader {
    constructor(u8, off = 0, end = u8.length) { this.u8 = u8; this.off = off; this.end = end; this.dv = new DataView(u8.buffer, u8.byteOffset, u8.byteLength); }
    u32() { const v = this.dv.getUint32(this.off, true); this.off += 4; return v; }
    byte() { return this.u8[this.off++]; }
    varint() { let v = 0, shift = 0, b; do { b = this.u8[this.off++]; v += (b & 127) * 2 ** shift; shift += 7; } while (b & 128); return v; }
    section() { const n = this.u32(); const start = this.off; this.off += n; return [start, start + n]; }
    get done() { return this.off >= this.end; }
  }

  /** Splits a cells-format section into per-tick record offsets. */
  function indexRecords(u8, start, end) {
    const r = new Reader(u8, start, end);
    const offs = [];
    while (r.off < end) {
      offs.push(r.off);
      const n = r.varint();
      for (let i = 0; i < n; i++) { r.varint(); r.off++; }
    }
    return Int32Array.from(offs);
  }
  /** Applies one tick's record to `state`; calls touch(idx) for every changed cell. */
  function applyRecord(u8, off, state, touch) {
    const r = new Reader(u8, off);
    const n = r.varint();
    let idx = -1; // the first delta of a tick is from -1
    for (let i = 0; i < n; i++) {
      idx += r.varint();
      state[idx] = r.byte();
      if (touch) touch(idx);
    }
  }

  async function decodeTrack(track, field) {
    const u8 = await gunzip(b64(track.data));
    const r = new Reader(u8);
    const W = field.w, H = field.h, N = W * H;
    const T = track.ticks;
    const [p0, p1] = r.section();
    const nd = Math.round((p1 - p0) / ((T + 1) * 3)) || 4;
    const pos = u8.subarray(p0, p1);
    const layerNames = ['cells', ...(track.layers || [])];
    const layers = {};
    for (const name of layerNames) {
      const [s, e] = r.section();
      if (name === 'truePos' || name === 'proxyPos') { layers[name] = u8.subarray(s, e); continue; }
      layers[name] = { recs: indexRecords(u8, s, e), keys: [] };
    }
    const [q0, q1] = r.section();
    const paths = [];
    {
      const pr = new Reader(u8, q0, q1);
      while (pr.off < q1) {
        const t = pr.varint(), k = pr.byte(), declared = pr.byte();
        let x = pr.byte(), y = pr.byte();
        const len = pr.varint();
        const cells = len ? [[x, y]] : [];
        for (let i = 0; i < len; i++) {
          const d = (u8[pr.off + (i >> 2)] >> ((i & 3) * 2)) & 3;
          if (d === 0) x++; else if (d === 1) x--; else if (d === 2) y++; else y--;
          cells.push([x, y]);
        }
        pr.off += Math.ceil(len / 4);
        paths.push({ t, k, declared: !!declared, cells });
      }
    }
    const scalarNames = track.scalars || ['U', 'L', 'Kopt', 'Lexp'];
    const scalars = {};
    if (!r.done) {
      const [s0, s1] = r.section();
      const n = Math.round((s1 - s0) / (T + 1)) || scalarNames.length;
      scalarNames.slice(0, n).forEach((name, j) => {
        const a = new Uint8Array(T + 1);
        for (let t = 0; t <= T; t++) a[t] = u8[s0 + t * n + j];
        scalars[name] = a;
      });
    }
    // keyframes: state after applying records 0..t for t = 0, 64, 128, ...
    for (const name of Object.keys(layers)) {
      const L = layers[name];
      if (!L.recs) continue;
      const st = new Uint8Array(N);
      for (let t = 0; t < L.recs.length; t++) {
        applyRecord(u8, L.recs[t], st, null);
        if (t % KEY_EVERY === 0) L.keys.push(st.slice());
      }
      L.final = st.slice();
    }
    const cur = paths.filter((p) => !p.declared), dec = paths.filter((p) => p.declared);
    return { u8, W, H, N, T, nd, pos, layers, cur, dec, scalars };
  }

  function decodeBits(s, N) {
    const bits = new Uint8Array(N);
    if (!s) return bits;
    if (Array.isArray(s)) { // list of [x, y] or flat 0/1 array or rows
      if (Array.isArray(s[0]) && s[0].length === 2 && s.length !== 0 && typeof s[0][0] === 'number' && s.length < N / 2) return null; // handled by caller
      return bits;
    }
    const u8 = b64(s);
    for (let i = 0; i < N; i++) bits[i] = (u8[i >> 3] >> (i & 7)) & 1;
    return bits;
  }
  /** Mine grid from any of: base64 bitset, flat 0/1 list, rows of 0/1, list of [x, y]. */
  function mineGrid(src, W, H) {
    const N = W * H, g = new Uint8Array(N);
    if (!src) return g;
    if (typeof src === 'string') return decodeBits(src, N);
    if (Array.isArray(src)) {
      if (src.length === N && typeof src[0] === 'number') { src.forEach((v, i) => { g[i] = v ? 1 : 0; }); return g; }
      if (src.length === H && Array.isArray(src[0]) && src[0].length === W) { src.forEach((row, y) => row.forEach((v, x) => { g[y * W + x] = v ? 1 : 0; })); return g; }
      src.forEach(([x, y]) => { g[y * W + x] = 1; });
    }
    return g;
  }
  /** Path from [[x,y],...] or {path:[...]} or {cells:[...]}. */
  const asPath = (p) => (!p ? null : Array.isArray(p) ? p : p.path || p.cells || null);

  /* ---------------- clearance (port of clearance.py) ---------------- */
  /** distance_to_mines: peel the free area one ring at a time; side walls blocked, top and bottom open. */
  function distanceToMines(blocked, W, H, eight) {
    let free = new Uint8Array(W * H);
    const dist = new Int32Array(W * H);
    let any = false;
    for (let i = 0; i < W * H; i++) { free[i] = blocked[i] ? 0 : 1; dist[i] = free[i]; any = any || !!free[i]; }
    const offs = eight ? [[-1, -1], [-1, 0], [-1, 1], [0, -1], [0, 0], [0, 1], [1, -1], [1, 0], [1, 1]] : [[0, 0], [-1, 0], [1, 0], [0, -1], [0, 1]];
    let k = 1;
    while (any) {
      const next = new Uint8Array(W * H);
      any = false;
      for (let y = 0; y < H; y++) {
        for (let x = 0; x < W; x++) {
          const i = y * W + x;
          if (!free[i]) continue;
          let ok = 1;
          for (const [dy, dx] of offs) {
            const xx = x + dx, yy = y + dy;
            if (xx < 0 || xx >= W) { ok = 0; break; }       // side walls
            if (yy < 0 || yy >= H) continue;                  // top and bottom are open
            if (!free[yy * W + xx]) { ok = 0; break; }
          }
          if (ok) { next[i] = 1; any = true; }
        }
      }
      free = next;
      k++;
      for (let i = 0; i < W * H; i++) if (free[i]) dist[i] = k;
    }
    return dist;
  }
  /** connects + the flood region: cells reachable from start through dist >= k. */
  function flood(dist, k, start, W, H, eight) {
    const seen = new Uint8Array(W * H);
    const s = start[1] * W + start[0];
    if (dist[s] < k) return { ok: false, seen };
    const steps = eight ? [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [1, -1], [-1, 1], [-1, -1]] : [[1, 0], [-1, 0], [0, 1], [0, -1]];
    const q = [s];
    seen[s] = 1;
    let ok = false;
    while (q.length) {
      const i = q.pop();
      const x = i % W, y = (i / W) | 0;
      if (y === 0) ok = true;
      for (const [dx, dy] of steps) {
        const xx = x + dx, yy = y + dy;
        if (xx < 0 || xx >= W || yy < 0 || yy >= H) continue;
        const j = yy * W + xx;
        if (!seen[j] && dist[j] >= k) { seen[j] = 1; q.push(j); }
      }
    }
    return { ok, seen };
  }
  function maxWidth(dist, start, W, H, eight) {
    let k = 0;
    while (flood(dist, k + 1, start, W, H, eight).ok) k++;
    return k;
  }
  /** shortest_path (Dijkstra; diagonal steps cost sqrt 2), only for when no recorded path exists. */
  function shortestPath(dist, k, start, W, H, eight) {
    const N = W * H, best = new Float64Array(N).fill(Infinity), from = new Int32Array(N).fill(-1);
    const s = start[1] * W + start[0];
    if (dist[s] < k) return null;
    const steps = [[1, 0, 1], [-1, 0, 1], [0, 1, 1], [0, -1, 1]].concat(eight ? [[1, 1, Math.SQRT2], [1, -1, Math.SQRT2], [-1, 1, Math.SQRT2], [-1, -1, Math.SQRT2]] : []);
    best[s] = 0;
    const heap = [[start[1], 0, s]];
    const push = (e) => { heap.push(e); let i = heap.length - 1; while (i > 0) { const p = (i - 1) >> 1; if (heap[p][0] <= heap[i][0]) break; [heap[p], heap[i]] = [heap[i], heap[p]]; i = p; } };
    const pop = () => { const top = heap[0], last = heap.pop(); if (heap.length) { heap[0] = last; let i = 0; for (;;) { const l = 2 * i + 1, r = l + 1; let m = i; if (l < heap.length && heap[l][0] < heap[m][0]) m = l; if (r < heap.length && heap[r][0] < heap[m][0]) m = r; if (m === i) break; [heap[m], heap[i]] = [heap[i], heap[m]]; i = m; } } return top; };
    while (heap.length) {
      const [, cost, i] = pop();
      if (cost > best[i]) continue;
      const x = i % W, y = (i / W) | 0;
      if (y === 0) { const p = []; for (let c = i; c !== -1; c = from[c]) p.push([c % W, (c / W) | 0]); return p.reverse(); }
      for (const [dx, dy, c] of steps) {
        const xx = x + dx, yy = y + dy;
        if (xx < 0 || xx >= W || yy < 0 || yy >= H) continue;
        const j = yy * W + xx;
        if (dist[j] < k) continue;
        const nc = cost + c;
        if (nc < best[j] - 1e-9) { best[j] = nc; from[j] = i; push([nc + yy, nc, j]); }
      }
    }
    return null;
  }
  BTB.clearance = { distanceToMines, flood, maxWidth, shortestPath };

  /* ---------------- small helpers ---------------- */
  const el = (tag, attrs = {}, kids = []) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === 'text') e.textContent = v;
      else if (k === 'class') e.className = v;
      else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v);
    }
    (Array.isArray(kids) ? kids : [kids]).forEach((c) => c != null && e.append(c));
    return e;
  };
  const fmtInt = (n) => (n == null ? '' : Math.round(n).toLocaleString('en-US'));
  const missionTime = (t) => { const s = Math.round(t * TICK_S); return `${Math.floor(s / 60)}m${String(s % 60).padStart(2, '0')}s`; };
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  function setupCanvas(cv, cssW, cssH) {
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.round(cssW * dpr);
    cv.height = Math.round(cssH * dpr);
    cv.style.width = cssW + 'px';
    cv.style.height = cssH + 'px';
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.imageSmoothingEnabled = false;
    return ctx;
  }
  const hex2rgb = (h) => {
    const m = String(h).trim().match(/^#?([0-9a-f]{6}|[0-9a-f]{3})$/i);
    if (!m) { const c = String(h).match(/\d+/g); return c ? c.slice(0, 3).map(Number) : [128, 128, 128]; }
    let s = m[1]; if (s.length === 3) s = s.split('').map((c) => c + c).join('');
    return [0, 2, 4].map((i) => parseInt(s.slice(i, i + 2), 16));
  };
  const rgba = (h, a) => { const [r, g, b] = hex2rgb(h); return `rgba(${r},${g},${b},${a})`; };
  function hatchPattern(ctx, color) {
    const c = document.createElement('canvas');
    c.width = c.height = 6;
    const g = c.getContext('2d');
    g.strokeStyle = color; g.lineWidth = 1;
    g.beginPath(); g.moveTo(0, 6); g.lineTo(6, 0); g.moveTo(-1, 1); g.lineTo(1, -1); g.moveTo(5, 7); g.lineTo(7, 5); g.stroke();
    return ctx.createPattern(c, 'repeat');
  }
  function legend(items) {
    return el('div', { class: 'btb-rp-legend', 'aria-hidden': 'true' }, items.map(([style, text]) => {
      const i = el('i'); Object.assign(i.style, style); return el('span', {}, [i, text]);
    }));
  }

  /* ---------------- captions from seedPick ---------------- */
  function caption(rep) {
    const sp = rep.seedPick;
    if (!sp || !sp.candidates || !sp.candidates.length) return '';
    const n = sp.of || sp.candidates.length;
    const chosen = sp.chosen;
    const f = (v) => (+v).toFixed(2);
    if (rep.id === 'R4' && sp.unsafeNoMargin != null) {
      return `Seed ${chosen}. Without a margin the declared path is unsafe in ${sp.unsafeNoMargin} of ${n} seeds; with margin 1, in ${sp.unsafeMargin} of ${n}.`;
    }
    if (Array.isArray(sp.range) && Array.isArray(sp.range[0])) {
      const parts = sp.range.map(([lo, hi], j) => {
        const lab = sp.ratioOf && sp.ratioOf[j] ? ` (${sp.ratioOf[j]})` : '';
        return `${f(lo)}-${f(hi)}${lab}`;
      });
      return `Seed ${chosen}; tick ratio ranged ${parts.join(', ')} over ${n} seeds.`;
    }
    if (Array.isArray(sp.range)) return `Seed ${chosen}; ticks ranged ${fmtInt(sp.range[0])}-${fmtInt(sp.range[1])} over ${n} seeds.`;
    return `Seed ${chosen}, picked from ${n} screened seeds.`;
  }

  /* ---------------- one field view (a track) ---------------- */
  class FieldView {
    constructor(track, rep, dec, cs) {
      this.track = track; this.rep = rep; this.d = dec; this.cs = cs;
      const { W, H } = dec;
      this.passes = (track.settings && (track.settings.passesNeeded || (track.settings.sensing && track.settings.sensing.passesNeeded))) ||
        (track.simArgs && (track.simArgs.passesNeeded || (track.simArgs.sensing && track.simArgs.sensing.passesNeeded))) ||
        (/2[- ]?pass/i.test(track.label || '') ? 2 : 1);
      const sa = track.simArgs || {};
      this.margin = (sa.comms && sa.comms.margin) || sa.mineMargin || (track.settings && track.settings.mineMargin) || 0;
      this.truth = mineGrid(rep.worldMines, W, H);
      this.state = {}; for (const n of Object.keys(dec.layers)) if (dec.layers[n].recs) this.state[n] = new Uint8Array(W * H);
      this.t = -1;
      this.off = document.createElement('canvas'); this.off.width = W; this.off.height = H;
      this.octx = this.off.getContext('2d');
      this.img = this.octx.createImageData(W, H);
      this.optimal = asPath(rep.optimal && (rep.optimal.path || rep.optimal));
      this.optimalK = rep.optimal && rep.optimal.k;
      this.bandCache = new WeakMap();
      this.fig = el('figure', { class: 'btb-rp-fig' });
      const key = el('span', { class: 'btb-rp-key' });
      this.keyEl = key;
      this.fig.append(el('figcaption', { class: 'btb-rp-lab' }, [key, track.label || track.alg]));
      this.cv = el('canvas', { class: 'btb-rp-cv', role: 'img', 'aria-label': `${track.label || track.alg}: ${track.finished ? 'proven at tick ' + track.ticks + (track.unsafe ? ', unsafe (true width ' + track.trueWidth + ')' : '') : 'still running at tick ' + track.ticks}` });
      this.fig.append(this.cv);
      this.ul = el('canvas', { class: 'btb-rp-cv', 'aria-hidden': 'true' });
      this.fig.append(this.ul);
      this.badge = el('span', { class: 'btb-rp-badge', 'aria-live': 'polite' });
      this.fig.append(this.badge);
      this.resize(cs);
    }
    resize(cs) {
      this.cs = cs;
      const { W, H } = this.d;
      this.ctx = setupCanvas(this.cv, W * cs, H * cs);
      this.ulctx = setupCanvas(this.ul, W * cs, 34);
      this.hatch = null;
    }
    color(layerName) { return pal().planner(this.track.alg); }
    /** Brings the cell state to tick t (seek via keyframes, or step forward). */
    seek(t) {
      const { u8, layers, W, H } = this.d;
      t = clamp(t, 0, this.d.T);
      let full = false;
      for (const [name, st] of Object.entries(this.state)) {
        const L = layers[name];
        const last = Math.min(t, L.recs.length - 1);
        const from = this.t;
        if (from >= 0 && last >= from && last - from <= KEY_EVERY) {
          for (let i = from + 1; i <= last; i++) applyRecord(u8, L.recs[i], st, (idx) => this.dirty.add(idx));
        } else {
          const ki = Math.floor(last / KEY_EVERY);
          st.set(L.keys[ki] || L.keys[L.keys.length - 1]);
          for (let i = ki * KEY_EVERY + 1; i <= last; i++) applyRecord(u8, L.recs[i], st, null);
          full = true;
        }
      }
      this.t = t;
      this.paint(full);
    }
    paint(full) {
      const p = pal(), { W, H, N } = this.d, px = this.img.data;
      const cells = this.state.cells, ev = this.state.evidence, work = this.state.work;
      const cols = this._cols || (this._cols = {});
      if (cols.mode !== p.mode) Object.assign(cols, { mode: p.mode, unknown: hex2rgb(p.unknown), read: hex2rgb(p.read), cert: hex2rgb(p.cert), ink: hex2rgb(p.ink) });
      const one = (i) => {
        const c = cells[i];
        let rgb;
        if (c & 4) rgb = cols.ink;
        else if (ev && ev[i]) { const f = ev[i] / 15; rgb = p.ev0.map((a, j) => a + (p.ev1[j] - a) * f); }
        else { const looks = c & 3; rgb = looks >= this.passes ? cols.cert : looks > 0 || (c & 8) ? cols.read : cols.unknown; }
        if (work && work[i] && !(c & 4)) rgb = rgb.map((v) => v * 0.86); // prunesweep relevance: slightly darker
        const o = i * 4; px[o] = rgb[0]; px[o + 1] = rgb[1]; px[o + 2] = rgb[2]; px[o + 3] = 255;
      };
      if (full || !this.dirty) { for (let i = 0; i < N; i++) one(i); } else this.dirty.forEach(one);
      this.dirty = new Set();
      this.octx.putImageData(this.img, 0, 0);
    }
    pathAt(list, t) { let best = null; for (const e of list) { if (e.t <= t) best = e; else break; } return best; }
    band(e) {
      if (this.bandCache.has(e)) return this.bandCache.get(e);
      const { W, H } = this.d, h = e.k - 1, set = new Uint8Array(W * H);
      if (h >= 0) for (const [x, y] of e.cells) for (let yy = Math.max(0, y - h); yy <= Math.min(H - 1, y + h); yy++) { const r = h - Math.abs(yy - y); for (let xx = Math.max(0, x - r); xx <= Math.min(W - 1, x + r); xx++) set[yy * W + xx] = 1; }
      this.bandCache.set(e, set);
      return set;
    }
    drawPath(ctx, cells, cs, style) {
      if (!cells || cells.length < 2) return;
      ctx.beginPath();
      cells.forEach(([x, y], i) => { const X = (x + 0.5) * cs, Y = (y + 0.5) * cs; if (i) ctx.lineTo(X, Y); else ctx.moveTo(X, Y); });
      Object.assign(ctx, style);
      ctx.stroke();
      ctx.setLineDash([]);
    }
    draw(showTruth) {
      const p = pal(), ctx = this.ctx, cs = this.cs, { W, H, T, nd, pos } = this.d, t = this.t;
      const col = this.color(), queued = isQueued(this.track);
      this.keyEl.style.background = col;
      this.keyEl.style.outline = queued ? `1px solid ${col}` : '';
      if (queued) this.keyEl.style.background = 'transparent', this.keyEl.style.borderTop = `3px dashed ${col}`;
      ctx.save();
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(this.off, 0, 0, W * cs, H * cs);
      const finished = t >= T;
      const truthOn = showTruth || finished;
      const cells = this.state.cells;
      // unreported cells (limited comms): read by a drone but not yet in the planner's copy
      const planner = this.state.planner;
      if (planner) {
        if (!this.hatch || this.hatchMode !== p.mode) { this.hatch = hatchPattern(ctx, rgba(p.ink, 0.55)); this.hatchMode = p.mode; }
        ctx.fillStyle = this.hatch;
        for (let i = 0; i < W * H; i++) if ((cells[i] & 15) !== (planner[i] & 15) && (cells[i] & 11)) ctx.fillRect((i % W) * cs, ((i / W) | 0) * cs, cs, cs);
      }
      // margin halo around recorded mines (drift fix)
      if (this.margin > 0) {
        ctx.fillStyle = rgba(p.ink, 0.16);
        const m = this.margin;
        for (let i = 0; i < W * H; i++) if (cells[i] & 4) { const x = i % W, y = (i / W) | 0; ctx.fillRect((x - m) * cs, (y - m) * cs, (2 * m + 1) * cs, (2 * m + 1) * cs); }
      }
      // band and paths
      const cur = this.pathAt(this.d.cur, t), dec = this.pathAt(this.d.dec, t);
      const showPath = dec || cur;
      if (showPath && showPath.k > 0) {
        const b = this.band(showPath);
        ctx.fillStyle = rgba(col, 0.14);
        for (let i = 0; i < W * H; i++) if (b[i]) ctx.fillRect((i % W) * cs, ((i / W) | 0) * cs, cs, cs);
      }
      const lw = Math.max(1.5, cs * 0.45);
      if (cur && !(dec && finished)) this.drawPath(ctx, cur.cells, cs, { strokeStyle: rgba(col, 0.75), lineWidth: lw, lineJoin: 'round', lineCap: 'round' });
      if (dec) { this.drawPath(ctx, dec.cells, cs, { strokeStyle: p.surface, lineWidth: lw + 2.5, lineJoin: 'round' }); this.drawPath(ctx, dec.cells, cs, { strokeStyle: col, lineWidth: lw + 0.5, lineJoin: 'round', lineCap: 'round' }); }
      if (truthOn && this.optimal) { ctx.setLineDash([cs * 1.2, cs * 0.9]); this.drawPath(ctx, this.optimal, cs, { strokeStyle: p.ink, lineWidth: Math.max(1, cs * 0.3), lineJoin: 'round' }); }
      // truth: false mines (X), missed mines (ring), still-hidden mines (faint dot)
      if (truthOn) {
        ctx.lineWidth = Math.max(1, cs * 0.3);
        for (let i = 0; i < W * H; i++) {
          const x = (i % W) * cs, y = ((i / W) | 0) * cs, c = cells[i], real = this.truth[i];
          if ((c & 4) && !real) { ctx.strokeStyle = p.surface; ctx.beginPath(); ctx.moveTo(x + 0.5, y + 0.5); ctx.lineTo(x + cs - 0.5, y + cs - 0.5); ctx.moveTo(x + cs - 0.5, y + 0.5); ctx.lineTo(x + 0.5, y + cs - 0.5); ctx.stroke(); }
          else if (real && !(c & 4)) {
            if ((c & 3) >= this.passes || (this.state.evidence && this.state.evidence[i] >= 15)) { ctx.strokeStyle = p.miss; ctx.beginPath(); ctx.arc(x + cs / 2, y + cs / 2, cs * 0.95, 0, 7); ctx.stroke(); }
            else { ctx.fillStyle = rgba(p.ink, 0.45); ctx.fillRect(x + cs * 0.25, y + cs * 0.25, cs * 0.5, cs * 0.5); }
          }
        }
      }
      // trails and drones
      const at = (tt, j) => { const o = (tt * nd + j) * 3; return [pos[o], pos[o + 1], pos[o + 2]]; };
      const tp = this.d.layers.truePos;
      for (let j = 0; j < nd; j++) {
        ctx.lineWidth = Math.max(1, cs * 0.35);
        ctx.lineCap = 'round';
        const t0 = Math.max(0, t - TRAIL);
        for (let tt = t0 + 1; tt <= t; tt++) {
          const [x0, y0] = at(tt - 1, j), [x1, y1] = at(tt, j);
          if (x0 === x1 && y0 === y1) continue;
          ctx.strokeStyle = rgba(col, 0.12 + 0.55 * (tt - t0) / TRAIL);
          ctx.beginPath(); ctx.moveTo((x0 + 0.5) * cs, (y0 + 0.5) * cs); ctx.lineTo((x1 + 0.5) * cs, (y1 + 0.5) * cs); ctx.stroke();
        }
        const [x, y, f] = at(t, j);
        const X = (x + 0.5) * cs, Y = (y + 0.5) * cs, R = Math.max(3.2, cs * 1.1);
        if (tp) { // drift: true position, hollow, tied to the believed one
          const o = (t * nd + j) * 2, tx = (tp[o] + 0.5) * cs, ty = (tp[o + 1] + 0.5) * cs;
          if (tx !== X || ty !== Y) { ctx.strokeStyle = p.ink; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(X, Y); ctx.lineTo(tx, ty); ctx.stroke(); }
          ctx.beginPath(); ctx.arc(tx, ty, R * 0.8, 0, 7); ctx.strokeStyle = p.ink; ctx.lineWidth = 1.5; ctx.stroke();
        }
        ctx.beginPath(); ctx.arc(X, Y, R + 1.5, 0, 7); ctx.fillStyle = p.surface; ctx.fill();
        ctx.beginPath(); ctx.arc(X, Y, R, 0, 7);
        if (f & 4) { ctx.strokeStyle = p.muted; ctx.lineWidth = 1.5; ctx.stroke(); ctx.beginPath(); ctx.moveTo(X - R, Y - R); ctx.lineTo(X + R, Y + R); ctx.moveTo(X + R, Y - R); ctx.lineTo(X - R, Y + R); ctx.stroke(); }
        else if (f & 1) { ctx.fillStyle = col; ctx.fill(); }
        else { ctx.fillStyle = p.surface; ctx.fill(); ctx.strokeStyle = col; ctx.lineWidth = 2; ctx.stroke(); }
        if (f & 2 && !(f & 4)) { ctx.fillStyle = p.ink; ctx.fillRect(X - R * 0.45, Y - R * 0.5, R * 0.3, R); ctx.fillRect(X + R * 0.15, Y - R * 0.5, R * 0.3, R); }
      }
      ctx.restore();
      // badge
      if (finished) {
        const tr = this.track, w = tr.result && tr.result.width;
        let txt = tr.finished ? `proven at tick ${fmtInt(T)}` : tr.cap && T >= tr.cap ? `still running at tick ${fmtInt(T)}` : `no proof by tick ${fmtInt(T)}`;
        if (tr.finished && tr.unsafe) txt += ` · unsafe: claimed width ${w}, true width ${tr.trueWidth}${tr.missed ? `, ${tr.missed} mine${tr.missed === 1 ? '' : 's'} in the band` : ''}`;
        this.badge.textContent = txt;
        this.badge.classList.add('done');
        this.badge.classList.toggle('unsafe', !!(tr.finished && tr.unsafe));
      } else { this.badge.textContent = ' '; this.badge.classList.remove('done'); }
      this.badge.style.visibility = finished ? 'visible' : 'hidden';
      this.drawUL();
    }
    drawUL() {
      const ctx = this.ulctx, p = pal(), { W, T } = this.d, w = W * this.cs, h = 34, t = this.t;
      const maxT = this.maxT || T;
      const U = this.d.scalars.U, L = this.d.scalars.L;
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = rgba(p.ink, 0.05); ctx.fillRect(0, 0, w, h);
      if (!U || !L) return;
      const top = 3, bot = h - 3, kmax = Math.max(1, ...U.slice(0, Math.min(U.length, 40)), ...L);
      const X = (tt) => (tt / maxT) * w, Y = (k) => bot - (k / kmax) * (bot - top);
      const col = this.color();
      ctx.fillStyle = rgba(col, 0.18);
      ctx.beginPath();
      for (let tt = 0; tt <= T; tt++) ctx.lineTo(X(tt), Y(Math.min(U[tt], kmax)));
      for (let tt = T; tt >= 0; tt--) ctx.lineTo(X(tt), Y(L[tt]));
      ctx.fill();
      const line = (a, dash) => { ctx.beginPath(); for (let tt = 0; tt <= T; tt++) { const x = X(tt), y = Y(Math.min(a[tt], kmax)); if (tt) ctx.lineTo(x, y); else ctx.moveTo(x, y); } ctx.setLineDash(dash); ctx.strokeStyle = col; ctx.lineWidth = 1.5; ctx.stroke(); ctx.setLineDash([]); };
      line(U, []); line(L, [3, 2]);
      if (LIMIT < maxT) { ctx.strokeStyle = p.muted; ctx.lineWidth = 1; ctx.setLineDash([2, 2]); ctx.beginPath(); ctx.moveTo(X(LIMIT), 0); ctx.lineTo(X(LIMIT), h); ctx.stroke(); ctx.setLineDash([]); }
      ctx.strokeStyle = p.ink; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.moveTo(X(Math.min(t, T)), 0); ctx.lineTo(X(Math.min(t, T)), h); ctx.stroke();
      ctx.font = '10px "JetBrains Mono", ui-monospace, monospace'; ctx.textBaseline = 'top';
      const tt = Math.min(t, T), lab = `U ${U[tt]} · L ${L[tt]}`;
      ctx.fillStyle = rgba(p.surface, 0.85); ctx.fillRect(1, 1, ctx.measureText(lab).width + 5, 13);
      ctx.fillStyle = p.ink; ctx.fillText(lab, 3, 2);
    }
  }

  /* ---------------- the replay player ---------------- */
  function cellSize(panelW, perRow) { return clamp(Math.floor(panelW / perRow / 40), 3, 5); }

  class Player {
    constructor(root, rep) {
      this.root = root; this.rep = rep;
      this.groups = groupTracks(rep.tracks);
      this.gi = 0; this.t = 0; this.speed = 1; this.playing = false; this.truth = false; this.views = [];
      this.decoded = new Map();
      root.classList.add('btb-rp');
      root.tabIndex = 0;
      root.setAttribute('role', 'group');
      root.setAttribute('aria-label', `${rep.title || rep.id} replay. Space plays or pauses, arrow keys step.`);
      this.build();
      root.addEventListener('keydown', (e) => this.key(e));
      themeListeners.add(() => { const n = this.makeLegend(); this.legendEl.replaceWith(n); this.legendEl = n; this.views.forEach((v) => { v.hatch = null; v.paint(true); }); this.render(); });
    }
    makeLegend() {
      const p = pal();
      return legend([
        [{ background: p.unknown }, 'unseen'], [{ background: p.read }, 'read, not yet certified'], [{ background: p.cert }, 'certified clear'],
        [{ background: p.ink }, 'known mine'], [{ background: 'transparent', borderRadius: '50%', borderColor: p.miss, borderWidth: '2px' }, 'missed mine (truth)'],
        [{ background: 'transparent', borderStyle: 'dashed', borderColor: p.ink }, 'optimal path (truth)'],
      ].concat(this.rep.tracks.some((t) => (t.layers || []).includes('planner')) ? [[{ background: `repeating-linear-gradient(135deg, ${p.ink} 0 1px, transparent 1px 4px)` }, 'read but not yet reported']] : [])
        .concat(this.rep.tracks.some((t) => (t.layers || []).includes('truePos')) ? [[{ background: 'transparent', borderRadius: '50%', borderColor: p.ink }, 'true drone position']] : []));
    }
    build() {
      const r = this.root, rep = this.rep;
      r.textContent = '';
      const top = el('div', { class: 'btb-rp-top' });
      if (this.groups.length > 1) {
        const seg = el('div', { class: 'btb-rp-seg', role: 'group', 'aria-label': 'Variant' });
        this.groupBtns = this.groups.map((g, i) => el('button', { type: 'button', 'aria-pressed': String(i === this.gi), text: g.name, onclick: () => this.setGroup(i) }));
        seg.append(...this.groupBtns);
        top.append(seg);
      }
      this.truthBtn = el('button', { type: 'button', class: 'btb-rp-btn', 'aria-pressed': 'false', text: 'Show truth', onclick: () => { this.truth = !this.truth; this.truthBtn.setAttribute('aria-pressed', String(this.truth)); this.truthBtn.textContent = this.truth ? 'Hide truth' : 'Show truth'; this.render(); } });
      top.append(this.truthBtn);
      r.append(top);
      this.stage = el('div', { class: 'btb-rp-stage' });
      r.append(this.stage);
      const ctl = el('div', { class: 'btb-rp-ctl' });
      this.playBtn = el('button', { type: 'button', class: 'btb-rp-btn', 'aria-label': 'Play', text: '▶ Play', onclick: () => this.toggle() });
      const back = el('button', { type: 'button', class: 'btb-rp-btn', 'aria-label': 'Step back', text: '◀︎', onclick: () => this.step(-1) });
      const fwd = el('button', { type: 'button', class: 'btb-rp-btn', 'aria-label': 'Step forward', text: '▶︎|', onclick: () => this.step(1) });
      const seg = el('div', { class: 'btb-rp-seg', role: 'group', 'aria-label': 'Speed' });
      this.speedBtns = [1, 2, 4, 8].map((s) => el('button', { type: 'button', 'aria-pressed': String(s === 1), text: s + 'x', onclick: () => { this.speed = s; this.speedBtns.forEach((b) => b.setAttribute('aria-pressed', String(b.textContent === s + 'x'))); } }));
      seg.append(...this.speedBtns);
      this.scrubWrap = el('div', { class: 'btb-rp-scrub' });
      this.scrub = el('input', { type: 'range', min: '0', max: '1', step: '1', value: '0', 'aria-label': 'Tick' });
      this.scrub.addEventListener('input', () => { this.autoplayed = true; this.pause(); this.setT(+this.scrub.value); });
      this.mark = el('div', { class: 'btb-rp-mark' }, el('span', { text: '7 min' }));
      this.scrubWrap.append(this.scrub, this.mark);
      this.timeEl = el('span', { class: 'btb-rp-time', 'aria-live': 'off' });
      ctl.append(this.playBtn, back, fwd, seg, this.scrubWrap, this.timeEl);
      r.append(ctl);
      this.legendEl = this.makeLegend();
      r.append(this.legendEl);
      // reserve the field height before decoding, so the page doesn't jump
      const n = this.groups[0].tracks.length, cs = cellSize((r.clientWidth || 600) - 16 * (n - 1), n);
      this.stage.style.minHeight = (rep.field.h * cs + 34 + 50) + 'px';
      const cap = caption(rep);
      if (cap) r.append(el('p', { class: 'btb-rp-cap', text: cap }));
    }
    async ensure(group) {
      await Promise.all(group.tracks.map(async (tr) => { if (!this.decoded.has(tr)) this.decoded.set(tr, await decodeTrack(tr, this.rep.field)); }));
    }
    async setGroup(i) {
      this.gi = i;
      if (this.groupBtns) this.groupBtns.forEach((b, j) => b.setAttribute('aria-pressed', String(j === i)));
      await this.mount();
    }
    async mount() {
      const g = this.groups[this.gi];
      await this.ensure(g);
      const panelW = this.root.clientWidth || 600;
      const cs = cellSize(panelW - 16 * (g.tracks.length - 1), g.tracks.length);
      this.stage.textContent = '';
      this.views = g.tracks.map((tr) => new FieldView(tr, this.rep, this.decoded.get(tr), cs));
      this.maxT = Math.max(...this.views.map((v) => v.d.T));
      this.views.forEach((v) => { v.maxT = this.maxT; this.stage.append(v.fig); });
      this.scrub.max = String(this.maxT);
      this.mark.style.display = LIMIT < this.maxT ? '' : 'none';
      // the range thumb travels inset by half its width; 8px is close enough for the marker
      this.mark.style.left = `calc(8px + (100% - 16px) * ${LIMIT / this.maxT})`;
      this.setT(Math.min(this.t, this.maxT), true);
    }
    resize() {
      if (!this.views.length) return;
      const panelW = this.root.clientWidth || 600;
      const cs = cellSize(panelW - 16 * (this.views.length - 1), this.views.length);
      if (cs === this.views[0].cs) return;
      this.views.forEach((v) => { v.resize(cs); v.t = -1; v.seek(this.t); });
      this.render();
    }
    setT(t, force) {
      if (!this.views.length || !isFinite(t)) return; // not mounted yet
      t = clamp(Math.round(t), 0, this.maxT || 0);
      if (t === this.t && !force && this.views.every((v) => v.t === Math.min(t, v.d.T))) return;
      this.t = t;
      this.views.forEach((v) => { const tt = Math.min(t, v.d.T); if (tt !== v.t || force) { if (force) v.t = -1; v.seek(tt); } });
      this.render();
    }
    render() {
      this.views.forEach((v) => v.draw(this.truth));
      this.scrub.value = String(this.t);
      const lim = this.t >= LIMIT ? ' · past 7 min' : '';
      this.timeEl.textContent = `tick ${fmtInt(this.t)} · ${missionTime(this.t)}${lim}`;
    }
    key(e) {
      if (e.target !== this.root && e.target.tagName === 'INPUT') return;
      this.autoplayed = true;
      if (e.key === ' ') { e.preventDefault(); this.toggle(); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); this.pause(); this.step(e.shiftKey ? 10 : 1); }
      else if (e.key === 'ArrowLeft') { e.preventDefault(); this.pause(); this.step(e.shiftKey ? -10 : -1); }
      else if (e.key === 'Home') { e.preventDefault(); this.setT(0); }
      else if (e.key === 'End') { e.preventDefault(); this.setT(this.maxT); }
    }
    step(d) { this.autoplayed = true; this.pause(); this.setT(this.t + d); }
    toggle() { this.autoplayed = true; if (this.playing) this.pause(); else this.play(); }
    play() {
      if (!this.views.length) return;
      if (this.t >= this.maxT) this.setT(0);
      this.playing = true;
      this.playBtn.textContent = '❚❚ Pause'; this.playBtn.setAttribute('aria-label', 'Pause');
      let last = performance.now(), acc = 0;
      const loop = (now) => {
        if (!this.playing) return;
        acc += ((now - last) / 1000) * BASE_TPS * this.speed;
        last = now;
        if (acc >= 1) { const n = Math.floor(acc); acc -= n; this.setT(this.t + n); }
        if (this.t >= this.maxT) { this.pause(); return; }
        this.raf = requestAnimationFrame(loop);
      };
      this.raf = requestAnimationFrame(loop);
    }
    pause() {
      this.playing = false;
      if (this.raf) cancelAnimationFrame(this.raf);
      this.playBtn.textContent = '▶ Play'; this.playBtn.setAttribute('aria-label', 'Play');
    }
  }

  /** Pairs tracks for synced dual players; more than two tracks become variants of pairs. */
  function groupTracks(tracks) {
    if (tracks.length <= 2) return [{ name: '', tracks }];
    const groups = [];
    // pair by shared non-planner words in the label (e.g. "1-pass" / "2-pass")
    const strip = (l) => String(l || '').toLowerCase().replace(/\b(bous|sweepband|inflate|queued|cuthunt|prunesweep)\b/g, '').replace(/[^\w.+-]+/g, ' ').trim();
    const byKey = new Map();
    tracks.forEach((t) => { const k = strip(t.label); if (!byKey.has(k)) byKey.set(k, []); byKey.get(k).push(t); });
    if ([...byKey.values()].every((g) => g.length >= 2)) byKey.forEach((ts, k) => groups.push({ name: k || `set ${groups.length + 1}`, tracks: ts }));
    else for (let i = 0; i < tracks.length; i += 2) groups.push({ name: `set ${i / 2 + 1}`, tracks: tracks.slice(i, i + 2) });
    return groups;
  }

  /* ---------------- lazy mounting ---------------- */
  function lazy(root, start, onHide) {
    let started = false;
    const io = new IntersectionObserver((ents) => {
      for (const e of ents) {
        if (e.isIntersecting && !started) { started = true; start(); }
        if (!e.isIntersecting && onHide) onHide();
      }
    }, { rootMargin: '300px 0px' });
    io.observe(root);
  }
  function fail(root, msg) { root.textContent = ''; root.append(el('div', { class: 'btb-rp-err', text: msg })); }

  function mountReplay(root, rep) {
    const pl = new Player(root, rep);
    let visibleIO = null;
    lazy(root, async () => {
      try {
        await pl.mount();
        if (reduceMotion()) pl.setT(pl.maxT, true);
        // autoplay once when the player is mostly on screen; pause whenever it leaves
        visibleIO = new IntersectionObserver((ents) => {
          for (const e of ents) {
            if (e.isIntersecting && !pl.autoplayed && !reduceMotion()) { pl.autoplayed = true; pl.play(); }
            if (!e.isIntersecting) pl.pause();
          }
        }, { threshold: 0.35 });
        visibleIO.observe(root);
        let rt = 0;
        new ResizeObserver(() => { clearTimeout(rt); rt = setTimeout(() => pl.resize(), 120); }).observe(root);
      } catch (err) {
        console.error('replay', rep.id, err);
        fail(root, `Replay ${rep.id} could not be decoded (${err.message}).`);
      }
    });
    return pl;
  }

  /* ---------------- C1: clearance slider ---------------- */
  function mountC1(root, concept) {
    root.classList.add('btb-rp');
    root.textContent = '';
    const W = concept.w || (concept.field && concept.field.w) || 40;
    const H = concept.h || (concept.field && concept.field.h) || 150;
    const mines = mineGrid(concept.mineMap, W, H);
    const start = concept.start || [W >> 1, H - 1];
    const state = { eight: false, k: 1 };
    const dists = { false: distanceToMines(mines, W, H, false), true: distanceToMines(mines, W, H, true) };
    const jsMax = { false: maxWidth(dists.false, start, W, H, false), true: maxWidth(dists.true, start, W, H, true) };
    const pyMax = { false: concept.maxWidth4, true: concept.maxWidth8 };
    const checks = [false, true].map((e) => ({ e, ok: pyMax[e] == null || pyMax[e] === jsMax[e] }));
    checks.forEach(({ e, ok }) => {
      console.assert(ok, `C1: JS max_width (${e ? '8' : '4'}-way) ${jsMax[e]} != Python ${pyMax[e]}`);
      if (!ok) console.error(`C1 clearance port mismatch (${e ? '8' : '4'}-way): JS ${jsMax[e]}, Python ${pyMax[e]}`);
    });
    const pathFor = (k, eight) => {
      const bucket = concept[eight ? 'pathsByK8' : 'pathsByK4'] || (eight ? null : concept.pathsByK);
      const p = bucket ? asPath(bucket[String(k)]) : null;
      return { path: p || shortestPath(dists[eight], k, start, W, H, eight), recorded: !!p };
    };

    const row = el('div', { class: 'btb-c-row' });
    const kOut = el('output', { class: 'btb-rp-note' });
    const slider = el('input', { type: 'range', min: '1', max: String(jsMax.false + 1), step: '1', value: '1', 'aria-label': 'Clearance k' });
    const seg = el('div', { class: 'btb-rp-seg', role: 'group', 'aria-label': 'Moves' });
    const b4 = el('button', { type: 'button', 'aria-pressed': 'true', text: '4-way' });
    const b8 = el('button', { type: 'button', 'aria-pressed': 'false', text: '8-way' });
    seg.append(b4, b8);
    const grow = el('button', { type: 'button', class: 'btb-rp-btn', text: 'Grow until it disconnects' });
    row.append(el('label', {}, ['clearance k', slider, kOut]), seg, grow);
    const cv = el('canvas', { class: 'btb-rp-cv', role: 'img' });
    const status = el('p', { class: 'btb-rp-note', 'aria-live': 'polite' });
    const verify = el('p', { class: 'btb-rp-note' });
    const mkLeg = () => { const p0 = pal(); return legend([[{ background: p0.ink }, 'mine'], [{ background: rgba(p0.ink, 0.25) }, 'too close to a mine or side wall for this k'], [{ background: rgba(p0.planner('inflate'), 0.3) }, 'reachable from the start'], [{ background: p0.planner('inflate') }, 'shortest path at this k']]); };
    let leg = mkLeg();
    themeListeners.add(() => { const n = mkLeg(); leg.replaceWith(n); leg = n; });
    root.append(row, el('div', { class: 'btb-rp-stage' }, cv), status, leg, verify);
    let cs = 4;
    const size = () => { cs = clamp(Math.floor((root.clientWidth || 400) / W), 3, 5); };
    const draw = () => {
      const p = pal(), e = state.eight, k = state.k, dist = dists[e];
      const ctx = setupCanvas(cv, W * cs, H * cs);
      const fl = flood(dist, k, start, W, H, e);
      const accent = p.planner('inflate');
      ctx.fillStyle = p.cert; ctx.fillRect(0, 0, W * cs, H * cs);
      for (let i = 0; i < W * H; i++) {
        const x = (i % W) * cs, y = ((i / W) | 0) * cs;
        if (mines[i]) { ctx.fillStyle = p.ink; ctx.fillRect(x, y, cs, cs); }
        else if (dist[i] < k) { ctx.fillStyle = rgba(p.ink, 0.25); ctx.fillRect(x, y, cs, cs); }
        else if (fl.seen[i]) { ctx.fillStyle = rgba(accent, 0.3); ctx.fillRect(x, y, cs, cs); }
      }
      const { path, recorded } = fl.ok ? pathFor(k, e) : { path: null };
      if (path) {
        ctx.beginPath();
        path.forEach(([x, y], i) => { const X = (x + 0.5) * cs, Y = (y + 0.5) * cs; if (i) ctx.lineTo(X, Y); else ctx.moveTo(X, Y); });
        ctx.strokeStyle = p.surface; ctx.lineWidth = cs * 0.6 + 2; ctx.lineJoin = 'round'; ctx.stroke();
        ctx.strokeStyle = accent; ctx.lineWidth = cs * 0.6; ctx.stroke();
      }
      ctx.beginPath(); ctx.arc((start[0] + 0.5) * cs, (start[1] + 0.5) * cs, cs * 1.2, 0, 7); ctx.fillStyle = accent; ctx.fill();
      kOut.textContent = `k = ${k}`;
      const mx = jsMax[e];
      status.textContent = fl.ok
        ? `k = ${k}: a path still gets through${k === mx ? ', and this is the widest one (max width ' + mx + ')' : ''}.${path && !recorded ? ' (Path drawn by the JS port.)' : ''}`
        : `k = ${k}: start and finish disconnect, so the max width is ${mx}.`;
      cv.setAttribute('aria-label', `Concept mine map, ${e ? '8' : '4'}-way moves, clearance ${k}: ${fl.ok ? 'connected' : 'disconnected'}; max width ${mx}.`);
      const c = checks.find((x) => x.e === e);
      verify.textContent = pyMax[e] == null ? `JS port max width ${mx}.` : c.ok ? `JS port max width ${mx} = Python's ${pyMax[e]} ✓` : `Mismatch: JS ${mx}, Python ${pyMax[e]}`;
    };
    const setEight = (e) => {
      state.eight = e;
      b4.setAttribute('aria-pressed', String(!e)); b8.setAttribute('aria-pressed', String(e));
      slider.max = String(jsMax[e] + 1);
      state.k = Math.min(state.k, jsMax[e] + 1); slider.value = String(state.k);
      draw();
    };
    b4.onclick = () => setEight(false);
    b8.onclick = () => setEight(true);
    slider.addEventListener('input', () => { state.k = +slider.value; draw(); });
    let timer = 0;
    grow.onclick = () => {
      clearInterval(timer);
      state.k = 1; slider.value = '1'; draw();
      timer = setInterval(() => {
        if (state.k > jsMax[state.eight]) { clearInterval(timer); return; }
        state.k++; slider.value = String(state.k); draw();
      }, reduceMotion() ? 250 : 700);
    };
    size(); draw();
    themeListeners.add(draw);
    new ResizeObserver(() => { const o = cs; size(); if (o !== cs) draw(); }).observe(root);
  }

  /* ---------------- C2: proof bounds from an R1 frame ---------------- */
  function mountC2(root, rep) {
    root.classList.add('btb-rp');
    const tr = rep.tracks.find((t) => /inflate/i.test(t.alg || t.label) && !/2[- ]?pass/i.test(t.label || '')) || rep.tracks[0];
    lazy(root, async () => {
      let d;
      try { d = await decodeTrack(tr, rep.field); } catch (err) { fail(root, `Concept C2 needs replay ${rep.id} (${err.message}).`); return; }
      const { W, H, T, u8 } = d;
      const view = new FieldView(tr, rep, d, 3); // reuse the decoder state and passes
      const start = [W >> 1, H - 1];
      root.textContent = '';
      const row = el('div', { class: 'btb-c-row' });
      const slider = el('input', { type: 'range', min: '0', max: String(T), step: '1', value: String(Math.round(T * 0.4)), 'aria-label': 'Tick' });
      const out = el('output', { class: 'btb-rp-note' });
      row.append(el('label', {}, ['tick', slider, out]));
      const mk = (title) => { const cv = el('canvas', { class: 'btb-rp-cv', role: 'img' }); const lab = el('figcaption', { class: 'btb-rp-lab' }); return { cv, lab, fig: el('figure', { class: 'btb-rp-fig' }, [lab, cv]), title }; };
      const A = mk('Unseen counted as clear'), B = mk('Unseen counted as mines');
      const status = el('p', { class: 'btb-rp-note', 'aria-live': 'polite' });
      const mkLeg = () => { const p0 = pal(); return legend([[{ background: p0.ink }, 'known mine'], [{ background: rgba(p0.ink, 0.55) }, 'not certified clear, counted as a mine'], [{ background: p0.cert }, 'free'], [{ background: p0.planner(tr.alg) }, 'widest path on this map']]); };
      let leg = mkLeg();
      themeListeners.add(() => { const n = mkLeg(); leg.replaceWith(n); leg = n; });
      root.append(row, el('div', { class: 'btb-c-pair' }, [A.fig, B.fig]), status, leg);
      const draw = () => {
        const t = +slider.value;
        view.seek(t);
        const cells = view.state.cells, passes = view.passes;
        const opt = new Uint8Array(W * H), pes = new Uint8Array(W * H);
        for (let i = 0; i < W * H; i++) { const m = cells[i] & 4; opt[i] = m ? 1 : 0; pes[i] = m || (cells[i] & 3) < passes ? 1 : 0; }
        pes[start[1] * W + start[0]] = 0; // the person stands there
        const dO = distanceToMines(opt, W, H, false), dP = distanceToMines(pes, W, H, false);
        const U = Math.min(maxWidth(dO, start, W, H, false), MAX_CLEAR), L = Math.min(maxWidth(dP, start, W, H, false), U);
        const rec = d.scalars.U ? [d.scalars.U[t], d.scalars.L[t]] : null;
        if (rec && (rec[0] !== U || rec[1] !== L)) console.warn(`C2 tick ${t}: JS U/L ${U}/${L}, recorded ${rec[0]}/${rec[1]}`);
        const panelW = root.clientWidth || 600;
        const cs = clamp(Math.floor((panelW - 16) / 2 / W), 2, 5);
        const p = pal(), col = p.planner(tr.alg);
        [[A, opt, dO, U], [B, pes, dP, L]].forEach(([V, blocked, dist, k]) => {
          const ctx = setupCanvas(V.cv, W * cs, H * cs);
          ctx.fillStyle = p.cert; ctx.fillRect(0, 0, W * cs, H * cs);
          for (let i = 0; i < W * H; i++) {
            if (!blocked[i]) continue;
            ctx.fillStyle = cells[i] & 4 ? p.ink : rgba(p.ink, 0.55);
            ctx.fillRect((i % W) * cs, ((i / W) | 0) * cs, cs, cs);
          }
          const path = k > 0 ? shortestPath(dist, k, start, W, H, false) : null;
          if (path) { ctx.beginPath(); path.forEach(([x, y], i) => { const X = (x + 0.5) * cs, Y = (y + 0.5) * cs; if (i) ctx.lineTo(X, Y); else ctx.moveTo(X, Y); }); ctx.strokeStyle = col; ctx.lineWidth = Math.max(1.5, cs * 0.6); ctx.lineJoin = 'round'; ctx.stroke(); }
          V.lab.textContent = `${V.title}: width ${k}`;
          V.cv.setAttribute('aria-label', `${V.title} at tick ${t}: widest path width ${k}.`);
        });
        out.textContent = `${fmtInt(t)} · ${missionTime(t)}`;
        status.textContent = U === L ? `Tick ${fmtInt(t)}: both maps agree on width ${U}, so the answer is proven.` : `Tick ${fmtInt(t)}: the true width is somewhere from ${L} to ${U}. Keep scanning.`;
      };
      slider.addEventListener('input', draw);
      themeListeners.add(draw);
      draw();
    });
  }

  /* ---------------- C3: the weak footprint edge ---------------- */
  function mountC3(root) {
    // detection.py: a clean reading moves a cell's log-odds by log((1 - fp) / (1 - hit)) with fp floored at 1e-6
    // and hit capped at 0.999. Centre (hit 1 -> 0.999) vs edge (hitEdge 0.6 -> hit 0.6).
    const FP = 1e-6, centre = Math.log((1 - FP) / (1 - 0.999)), edge = Math.log((1 - FP) / (1 - 0.6));
    const share = edge / centre;
    const need = Math.ceil(centre / edge);
    root.classList.add('btb-rp', 'btb-c3');
    const draw = () => {
      const narrow = (root.clientWidth || 600) < 440;
      const p = pal(), s = 64, gap = 4, ox = 4, oy = 34, gridW = 3 * s + 2 * gap;
      const w = narrow ? 340 : ox * 2 + gridW + 270, h = oy + gridW + (narrow ? 140 : 0) + 56;
      const cells = [];
      for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) {
        const isC = r === 1 && c === 1, x = ox + c * (s + gap), y = oy + r * (s + gap);
        const f = isC ? 1 : share;
        cells.push(`<g><rect x="${x}" y="${y}" width="${s}" height="${s}" rx="4" fill="${p.unknown}"/>` +
          `<rect x="${x}" y="${y + s * (1 - f)}" width="${s}" height="${s * f}" rx="${f > 0.9 ? 4 : 2}" fill="${rgba(p.planner('inflate'), isC ? 0.85 : 0.6)}"/>` +
          `<text x="${x + s / 2}" y="${y + s / 2 + 5}" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="14" font-weight="600" fill="${isC ? p.surface : p.text}">${isC ? '100%' : Math.round(share * 100) + '%'}</text></g>`);
      }
      const tx = narrow ? ox : ox + gridW + 24, ty = narrow ? oy + gridW + 4 : oy;
      root.innerHTML = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="A 3 by 3 footprint: one clean reading at the centre certifies a cell; one at the edge is worth ${Math.round(share * 100)}% of that, so the edge needs ${need} readings.">
<text x="${ox}" y="18" font-family="Inter, sans-serif" font-size="13" font-weight="600" fill="${p.text}">One clean reading, as a share of a certification</text>
${cells.join('')}
<g font-family="JetBrains Mono, monospace" font-size="12" fill="${p.text}">
<text x="${tx}" y="${ty + 18}">centre: ln((1-1e-6)/0.001) = ${centre.toFixed(2)}</text>
<text x="${tx}" y="${ty + 40}">edge:   ln((1-1e-6)/0.4)   = ${edge.toFixed(2)}</text>
<text x="${tx}" y="${ty + 70}" font-weight="600">edge / centre = ${(share * 100).toFixed(1)}%</text>
<text x="${tx}" y="${ty + 92}" fill="${p.muted}">${need} edge readings to certify</text>
<text x="${tx}" y="${ty + 114}" fill="${p.muted}">vs 1 at the centre</text>
</g>
<text x="${ox}" y="${h - 26}" font-family="Inter, sans-serif" font-size="12" fill="${p.muted}">Edge hit rate is 0.6 of the centre's (hitEdge 0.6).</text>
<text x="${ox}" y="${h - 10}" font-family="Inter, sans-serif" font-size="12" fill="${p.muted}">Log-odds per clean reading, as in detection.py.</text>
</svg>`;
    };
    draw();
    themeListeners.add(draw);
    let lastNarrow = (root.clientWidth || 600) < 440;
    new ResizeObserver(() => { const n = (root.clientWidth || 600) < 440; if (n !== lastNarrow) { lastNarrow = n; draw(); } }).observe(root);
  }

  /* ---------------- boot ---------------- */
  function boot() {
    injectStyle();
    const data = BTB.replays || (() => { const s = document.getElementById('replays'); try { return s ? JSON.parse(s.textContent) : null; } catch (e) { return null; } })();
    const reps = (data && data.replays) || [];
    const byId = Object.fromEntries(reps.map((r) => [r.id, r]));
    document.querySelectorAll('.replay[id^="replay-"]').forEach((root) => {
      const id = root.id.slice('replay-'.length);
      try {
        if (id === 'C1') { if (data && data.concept) mountC1(root, data.concept); else fail(root, 'Concept data missing.'); }
        else if (id === 'C2') { if (byId.R1) mountC2(root, byId.R1); else fail(root, 'Concept C2 needs replay R1.'); }
        else if (id === 'C3') mountC3(root);
        else if (byId[id]) mountReplay(root, byId[id]);
        else if (id !== 'R5') fail(root, `Replay ${id} is not in this build.`);
        else root.hidden = true;
      } catch (err) { console.error('replay', id, err); fail(root, `Replay ${id} failed: ${err.message}`); }
    });
  }
  BTB.player = { boot, decodeTrack, caption };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
