/* The site's graphs: TradingView's Lightweight Charts (Apache 2.0), plus what the plans need on top of it.
   Time: day d is one bar. Its closing price is known 24 hours after it starts, so every position is measured in CLOSING time.
   That keeps the view still when the bars change from a day to 4 hours, 1 hour or 15 minutes. */
"use strict";
const GRAPH_DAY = 86400, GRAPH_API = "https://data-api.binance.vision/api/v3/klines", GRAPH_FROM = Date.UTC(2017, 7, 18) / 1000;
// Bars get finer as you zoom in: used when the view is no longer than `max` days. `keep` stops it flipping back and forth.
const GRAPH_LEVELS = [{ key: "15m", name: "15 minutes", step: 900, max: 3 }, { key: "1h", name: "1 hour", step: 3600, max: 14 }, { key: "4h", name: "4 hours", step: 14400, max: 60 }];
const GRAPH_KEEP = 1.25;

class Graph {
  constructor(el, label) {
    this.el = el; this.level = null; this.style = "line"; this.log = true; this.fine = null; this.ohlc = null; this.asked = 0; this.down = 0; this.home = null; this.note = "";
    const css = getComputedStyle(document.documentElement); this.css = k => css.getPropertyValue("--" + k).trim();
    el.classList.add("gr");
    el.innerHTML = `<div class="gb" role="toolbar" aria-label="Graph controls"><button data-g="in" aria-label="Zoom in" title="Zoom in">+</button><button data-g="out" aria-label="Zoom out" title="Zoom out">−</button><button data-g="home" disabled>Reset</button><span class="gs"></span><button data-g="candle" aria-pressed="false">Candles</button><button data-g="log" aria-pressed="true" title="Equal percentages take equal height">Log</button><button data-g="full" aria-pressed="false" aria-label="Full screen"><svg viewBox="0 0 18 18" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M2 6V2h4M12 2h4v4M16 12v4h-4M6 16H2v-4"/></svg><span>Full screen</span></button></div>
<div class="gm" tabindex="0" role="group" aria-label="${label} Use plus and minus to zoom and the arrow keys to move."><div class="gc"></div><div class="tip"></div></div><div class="gn"><canvas aria-hidden="true"></canvas></div><p class="gh soft"><span aria-live="polite"></span> <a href="https://www.tradingview.com/" target="_blank" rel="noopener">Charts by TradingView</a></p>`;
    this.q = s => el.querySelector(s); this.main = this.q(".gm"); this.tip = this.q(".tip"); this.nav = this.q(".gn canvas");
    const L = LightweightCharts, C = this.css;
    this.chart = L.createChart(this.q(".gc"), {
      autoSize: true,
      layout: { background: { color: C("bg") }, textColor: C("soft"), fontFamily: '"Hanken Grotesk",system-ui,sans-serif', fontSize: 13, attributionLogo: false, panes: { separatorColor: C("line"), separatorHoverColor: C("line"), enableResize: false } },
      grid: { vertLines: { visible: false }, horzLines: { color: C("line") } },
      rightPriceScale: { borderVisible: false, mode: 1, scaleMargins: { top: .12, bottom: .06 } },
      timeScale: { borderVisible: false, fixLeftEdge: true, fixRightEdge: true, minBarSpacing: .01, maxBarSpacing: 5000, timeVisible: true, secondsVisible: false, lockVisibleTimeRangeOnResize: true },
      crosshair: { mode: 0, vertLine: { color: C("soft"), labelBackgroundColor: "#3a506f" }, horzLine: { color: C("soft"), labelBackgroundColor: "#3a506f" } },
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false }, handleScale: { mouseWheel: false, pinch: false, axisPressedMouseMove: true, axisDoubleClickReset: true },
      kineticScroll: { touch: true, mouse: false }, localization: { locale: "en-GB" }
    });
    this.chart.timeScale().subscribeVisibleLogicalRangeChange(() => { this.paintNav(); this.settle() });
    this.chart.subscribeCrosshairMove(p => this.showTip(p));
    this.wire();
  }

  static usd(p) { return "$" + (Math.abs(p) >= 1000 ? Math.round(p).toLocaleString("en-US") : Math.abs(p) >= 100 ? p.toFixed(0) : p.toFixed(p < 1 ? 3 : 1)) }

  /* ---------- what to draw ----------
     c: t0 (seconds of day 0), first and last day with a close, end (last day shown, can be in the future), close[], color(d) css name of the bar of day d,
     average[], size(d) signed % for the bar of day d, sizeMax, bottom (share of the height kept free under the price), under/over(ctx, view) to paint, tip(d, bar), live, lines[] for a plain graph */
  set(c) {
    const range = this.c ? this.range() : null; this.c = c;
    if (!this.price) this.addSeries();
    this.chart.priceScale("right").applyOptions({ scaleMargins: { top: c.top || .12, bottom: c.bottom || .06 } });
    this.fill(); if (range) this.go(...range, true); return this;
  }
  addSeries() {
    const L = LightweightCharts, c = this.c, off = { priceLineVisible: false, lastValueVisible: false, priceFormat: { type: "custom", minMove: .01, formatter: Graph.usd } };
    if (c.lines) { this.multi = c.lines.map(q => this.chart.addSeries(L.LineSeries, { ...off, color: this.css(q.color), lineWidth: 3 })); this.price = this.multi[0]; this.q('[data-g=candle]').hidden = true; this.q('[data-g=log]').hidden = true; this.log = false; this.chart.priceScale("right").applyOptions({ mode: 0 }); return }
    if (c.average) this.avg = this.chart.addSeries(L.LineSeries, { ...off, color: this.css("ink") + "b0", lineWidth: 2, lineStyle: 2, crosshairMarkerVisible: false, autoscaleInfoProvider: f => this.level ? null : f() });
    this.candles = this.chart.addSeries(L.CandlestickSeries, { ...off, visible: false });
    this.price = this.chart.addSeries(L.LineSeries, { ...off, lineWidth: 3, crosshairMarkerRadius: 5 });
    if (c.size) {
      this.sizes = this.chart.addSeries(L.HistogramSeries, { ...off, base: 0, priceFormat: { type: "custom", minMove: 1, formatter: q => Math.round(Math.abs(q)) + "%" } }, 1);
      this.sizes.priceScale().applyOptions({ mode: 0, scaleMargins: { top: .28, bottom: .04 } }); this.sizes.attachPrimitive({ paneViews: () => [{ zOrder: () => "top", renderer: () => ({ draw: t => t.useMediaCoordinateSpace(({ context, mediaSize }) => this.paintSizes(context, this.view(mediaSize))) }) }] }); this.chart.panes()[0].setStretchFactor(5); this.chart.panes()[1].setStretchFactor(1.3);
    }
    const layer = (z, k) => ({ paneViews: () => [{ zOrder: () => z, renderer: () => ({ draw: t => t.useMediaCoordinateSpace(({ context, mediaSize }) => { if (this.c[k]) { context.save(); this.c[k](context, this.view(mediaSize)); context.restore() } }) }) }] });
    this.price.attachPrimitive(layer("bottom", "under")); this.price.attachPrimitive(layer("top", "over"));
  }
  /* the size of each trade as solid blocks: the bars themselves would leave gaps */
  paintSizes(x, q) {
    const c = this.c, zero = this.sizes.priceToCoordinate(0); if (zero == null) return; const to = Math.min(Math.ceil(q.to) + 1, c.last + 1);
    for (let d = Math.max(c.first + 1, Math.floor(q.from)); d <= to;) { const v = c.size(d); let e = d; while (e < to && c.size(e + 1) === v) e++; if (v) { const a = q.X(d - 1), y = this.sizes.priceToCoordinate(v); x.fillStyle = this.css(v > 0 ? "B" : "S"); x.fillRect(a, Math.min(y, zero), Math.max(1, q.X(e) - a), Math.abs(y - zero)) } d = e + 1 }
    x.fillStyle = this.css("soft"); x.fillRect(0, zero - .5, q.W, 1); x.font = '600 13px "Hanken Grotesk",system-ui,sans-serif'; x.textBaseline = "top"; x.lineWidth = 5; x.lineJoin = "round"; x.strokeStyle = this.css("bg"); x.strokeText("Size of the trade", 4, 5); x.fillStyle = this.css("ink"); x.fillText("Size of the trade", 4, 5);
  }
  /* coordinates for the painters */
  view(m) {
    const ts = this.chart.timeScale(), x = t => ts.logicalToCoordinate(this.lAt(t)), day = d => x(this.c.t0 + (d + 1) * GRAPH_DAY), r = this.range();
    return { W: m.width, H: m.height, small: m.width < 640, X: day, Y: p => this.price.priceToCoordinate(p), from: (r[0] - this.c.t0) / GRAPH_DAY - 1, to: (r[1] - this.c.t0) / GRAPH_DAY - 1, days: (r[1] - r[0]) / GRAPH_DAY, css: this.css };
  }

  /* ---------- bars ---------- */
  dayOf(t) { return Math.floor((t - this.c.t0) / GRAPH_DAY) }
  daily() {
    const c = this.c, B = [];
    for (let d = c.first; d <= c.last; d++) { const t = c.t0 + d * GRAPH_DAY, k = this.ohlc && this.ohlc.get(t), q = c.close[d], o = d ? c.close[d - 1] : q; B.push(k ? { ...k, c: q, h: Math.max(k.h, q), l: Math.min(k.l, q) } : { t, o, h: Math.max(o, q), l: Math.min(o, q), c: q }) }
    if (c.live && c.end >= c.last) { const t = c.t0 + (c.last + 1) * GRAPH_DAY, k = this.ohlc && this.ohlc.get(t), o = c.close[c.last]; B.push({ t, o, h: Math.max(o, c.live, k ? k.h : 0), l: Math.min(o, c.live, k ? k.l : 1e12), c: c.live, now: true }) }
    return B;
  }
  fill() {
    const c = this.c;
    if (c.lines) {
      this.step = GRAPH_DAY; this.bars = c.times.map(t => ({ t })); this.T = c.times;
      c.lines.forEach((q, j) => this.multi[j].setData(c.times.map((t, i) => q.values[i] == null ? { time: t } : { time: t, value: q.values[i] }))); return;
    }
    const fine = this.level && this.fine, B = this.bars = fine ? this.fine.bars : this.daily(), step = this.step = fine ? this.level.step : GRAPH_DAY, T = B.map(b => b.t);
    const candle = this.style === "candle", col = {}, C = k => col[k] || (col[k] = this.css(k)), bg = this.css("bg"), space = [];
    if (!fine) for (let d = this.dayOf(T[T.length - 1]) + 1; d <= c.end; d++) { T.push(c.t0 + d * GRAPH_DAY); space.push({ time: T[T.length - 1] }) }
    this.T = T; const hue = b => C(c.color(this.dayOf(b.t)));
    // A point's colour paints the line from that point to the NEXT one, so each point takes the colour of the bar after it
    this.price.setData(B.map((b, i) => ({ time: b.t, value: b.c, color: candle ? "transparent" : hue(B[i + 1] || b) })).concat(space)); this.price.applyOptions({ crosshairMarkerVisible: !candle });
    this.candles.applyOptions({ visible: candle }); this.candles.setData(candle ? B.map(b => { const k = hue(b); return { time: b.t, open: b.o, high: b.h, low: b.l, close: b.c, color: b.c >= b.o ? bg : k, borderColor: k, wickColor: k } }) : []);
    const ends = b => (b.t + step - c.t0) % GRAPH_DAY === 0;               // the last bar of a day carries that day's average
    if (this.avg) this.avg.setData(B.filter(b => ends(b) && c.average[this.dayOf(b.t)]).map(b => ({ time: b.t, value: c.average[this.dayOf(b.t)] })));
    if (this.sizes) { this.sizes.setData(B.map(b => ({ time: b.t, value: c.size(this.dayOf(b.t)), color: "transparent" }))) }
    this.chart.applyOptions({ timeScale: { fixLeftEdge: !fine, fixRightEdge: !fine && !space.length, timeVisible: !!fine } });
  }

  /* ---------- time and position ---------- */
  lAt(t) {
    const T = this.T, s = this.step, n = T.length, q = t - s; if (q <= T[0]) return (q - T[0]) / s; if (q >= T[n - 1]) return n - 1 + (q - T[n - 1]) / s;
    let a = 0, b = n - 1; while (b - a > 1) { const m = (a + b) >> 1; T[m] <= q ? a = m : b = m } return a + (q - T[a]) / (T[b] - T[a]);
  }
  tAt(l) { const T = this.T, s = this.step, n = T.length; if (l <= 0) return T[0] + l * s + s; if (l >= n - 1) return T[n - 1] + (l - n + 1) * s + s; const a = Math.floor(l); return T[a] + (T[a + 1] - T[a]) * (l - a) + s }
  range() { const r = this.chart.timeScale().getVisibleLogicalRange(); return r ? [this.tAt(r.from), this.tAt(r.to)] : this.want || [this.c.t0, this.c.t0 + GRAPH_DAY] }
  extent() { const c = this.c; return c.lines ? [this.T[0] + this.step, this.T[this.T.length - 1] + this.step] : [c.t0 + (c.first + 1) * GRAPH_DAY, c.t0 + (Math.max(c.end, c.last + (c.live ? 1 : 0)) + 1) * GRAPH_DAY] }
  clamp(a, b) { const [x, y] = this.extent(), w = Math.min(y - x, Math.max(b - a, this.c.lines ? 2 * GRAPH_DAY : 6 * 3600)), m = Math.max(x, Math.min(y - w, (a + b) / 2 - w / 2)); return [m, m + w] }
  go(a, b, still) {
    [a, b] = this.clamp(a, b); this.want = [a, b];
    if (this.level && !this.covers(a, b)) { this.level = null; this.fill() }
    this.chart.timeScale().setVisibleLogicalRange({ from: this.lAt(a), to: this.lAt(b) }); if (!still) this.settle();
  }
  glide(a, b) {
    [a, b] = this.clamp(a, b); const [x, y] = this.range(), t0 = performance.now(), my = this.gl = {}; if (matchMedia("(prefers-reduced-motion:reduce)").matches) return this.go(a, b);
    const f = t => { if (this.gl !== my) return; const k = Math.min(1, (t - t0) / 220), e = 1 - (1 - k) ** 3; this.go(x + (a - x) * e, y + (b - y) * e); if (k < 1) requestAnimationFrame(f) }; requestAnimationFrame(f);
  }
  zoom(k) { const [a, b] = this.range(), [, y] = this.extent(), end = b >= y - (b - a) * .02, m = end ? b : (a + b) / 2, w = (b - a) * k; end ? this.glide(b - w, b) : this.glide(m - w / 2, m + w / 2) }
  move(k) { const [a, b] = this.range(), w = (b - a) * k; this.glide(a + w, b + w) }
  setHome(a, b) { this.home = this.clamp(a, b); this.gl = null; this.go(...this.home) }
  atHome() { if (!this.home) return true; const [a, b] = this.range(), w = this.home[1] - this.home[0]; return Math.abs(a - this.home[0]) < w * .02 && Math.abs(b - this.home[1]) < w * .02 }

  /* ---------- finer prices when you zoom in ---------- */
  covers(a, b) { const f = this.fine; return f && a >= f.from - 1 && b <= f.to + 1 }
  settle() {
    clearTimeout(this.st); this.st = setTimeout(() => {
      if (!this.c || !this.main.offsetWidth) return; if (this.down) return this.settle();
      const [a, b] = this.range(), [x, y] = this.clamp(a, b), off = Math.max(Math.abs(a - x), Math.abs(b - y)); if (off > (b - a) * .01) return this.glide(x, y);      // dragged past the end: slide back
      this.q("[data-g=home]").disabled = this.atHome(); if (this.onview) this.onview(); if (!this.c.lines) this.detail(); this.hint();
    }, 160);
  }
  pickLevel(days, a, b) { if (b < GRAPH_FROM || a < GRAPH_FROM) return null; for (const L of GRAPH_LEVELS) if (days <= L.max * (this.level === L ? GRAPH_KEEP : 1)) return L; return null }
  async detail() {
    const [a, b] = this.range(), w = b - a, L = this.c.t0 % GRAPH_DAY ? null : this.pickLevel(w / GRAPH_DAY, a, b), now = Date.now() / 1000;
    if (!L) { this.asked++; this.note = w / GRAPH_DAY <= 60 && a < GRAPH_FROM ? "Hourly prices start in August 2017, so this shows daily closes." : ""; if (this.level) { this.level = null; this.fill(); this.go(a, b, true) } return }
    const far = (x, y) => { const [e0, e1] = [GRAPH_FROM, now]; return a - x < w * .3 && x > e0 + 2 * L.step || y - b < w * .3 && y < e1 - 2 * L.step };
    if (this.level === L && this.fine && !far(this.fine.from, this.fine.to)) return;
    const my = ++this.asked, span = Math.max(w * 1.5, L.max * GRAPH_DAY), x = Math.max(GRAPH_FROM, Math.floor((a - span) / L.step) * L.step), y = Math.min(now, b + span); this.busy = true; this.hint();
    let bars; try { bars = await this.fetchBars(L.key, x, y, L.step) } catch (e) { bars = null }
    if (my !== this.asked) return; this.busy = false;
    if (!bars || bars.length < 5) { this.note = "Finer prices could not be loaded just now, so this shows daily closes."; if (this.level) { const r = this.range(); this.level = null; this.fill(); this.go(...r, true) } this.hint(); return }
    const put = () => { if (my !== this.asked) return; if (this.down) return setTimeout(put, 120); const r = this.range(); this.note = ""; this.level = L; this.fine = { bars, from: bars[0].t, to: bars[bars.length - 1].t + L.step }; if (this.fine.to > now - 2 * L.step) this.fine.to = Math.max(this.fine.to, this.extent()[1]); this.fill(); this.go(...r, true); this.hint() }; put();
  }
  async fetchBars(key, from, to, step) {
    from = Math.floor(from); to = Math.floor(to);
    const J = []; for (let t = from; t < to; t += 1000 * step) J.push(t); const R = await Promise.all(J.map(async t => { const r = await fetch(`${GRAPH_API}?symbol=BTCUSDT&interval=${key}&startTime=${t * 1000}&endTime=${Math.min(to, t + 1000 * step) * 1000 - 1}&limit=1000`); if (!r.ok) throw Error(r.status); return r.json() }));
    const M = new Map(); R.flat().forEach(k => M.set(k[0] / 1000, { t: k[0] / 1000, o: +k[1], h: +k[2], l: +k[3], c: +k[4] })); return [...M.values()].sort((p, q) => p.t - q.t);
  }
  /* a new live price, once a minute */
  live(p) {
    if (!this.c || this.c.lines || !p || this.down) return; this.c.live = p; const r = this.atHome() && this.home ? this.home : this.range();
    if (this.level && this.fine) { const B = this.fine.bars, z = B[B.length - 1], t = Math.floor(Date.now() / 1000 / this.step) * this.step; if (t - z.t > 3 * this.step) return; if (t > z.t) B.push({ t, o: z.c, h: Math.max(z.c, p), l: Math.min(z.c, p), c: p }); else { z.c = p; z.h = Math.max(z.h, p); z.l = Math.min(z.l, p) } }
    this.fill(); this.go(...r, true);
  }
  async setCandles(on) {
    this.style = on ? "candle" : "line"; this.q("[data-g=candle]").setAttribute("aria-pressed", on);
    if (on && !this.ohlc) { this.busy = true; this.hint(); try { this.ohlc = new Map((await this.fetchBars("1d", GRAPH_FROM, Date.now() / 1000, GRAPH_DAY)).map(k => [k.t, k])) } catch (e) { this.note = "The highs and lows could not be loaded, so each candle runs from one close to the next." } this.busy = false }
    const r = this.range(); this.fill(); this.go(...r, true); this.hint();
  }

  /* ---------- controls ---------- */
  hint() {
    const touch = matchMedia("(pointer:coarse)").matches, bar = this.c.lines ? "" : `Each ${this.style === "candle" ? "candle" : "point"} is ${this.level ? this.level.name : "1 day"}. `;
    this.q(".gh span").textContent = this.busy ? "Loading finer prices…" : (this.note ? this.note + " " : bar) + (touch ? "Pinch to zoom, drag to move, press and hold to read a price." : "Scroll to zoom, drag to move, double-click to reset.");
  }
  full(on) {
    if (on === this.isFull) return; const r = this.range(); this.isFull = on; this.el.classList.toggle("full", on); document.documentElement.classList.toggle("lock", on); const b = this.q("[data-g=full]"); b.setAttribute("aria-pressed", on); b.setAttribute("aria-label", on ? "Close full screen" : "Full screen"); b.querySelector("span").textContent = on ? "Close" : "Full screen";
    if (on) { const f = this.el.requestFullscreen && this.el.requestFullscreen(); if (f) f.catch(() => { }) } else if (document.fullscreenElement) document.exitFullscreen().catch(() => { });
    requestAnimationFrame(() => requestAnimationFrame(() => { this.go(...r, true); this.paintNav() }));
  }
  wire() {
    const E = this.el, m = this.main; let armed = false;
    this.q(".gb").onclick = e => { const b = e.target.closest("button"); if (!b) return; ({ in: () => this.zoom(.5), out: () => this.zoom(2), home: () => this.home && this.glide(...this.home), candle: () => this.setCandles(this.style !== "candle"), full: () => this.full(!this.isFull), log: () => { this.log = !this.log; b.setAttribute("aria-pressed", this.log); this.chart.priceScale("right").applyOptions({ mode: this.log ? 1 : 0 }) } })[b.dataset.g]() };
    // Scrolling down the page must not get stuck on a graph: the wheel zooms only after the pointer has moved on the graph itself
    m.addEventListener("pointermove", () => armed = true); m.addEventListener("pointerleave", () => armed = false); addEventListener("scroll", () => { if (!this.isFull) armed = false }, { passive: true });
    m.addEventListener("wheel", e => {
      this.gl = null; const side = Math.abs(e.deltaX) > Math.abs(e.deltaY) && !e.ctrlKey, k = e.deltaMode ? 30 : 1; if (!armed && !e.ctrlKey && !this.isFull) return e.stopImmediatePropagation(); if (side) return;
      const [a, b] = this.range(), [x, y] = this.extent(); e.stopImmediatePropagation(); if (e.deltaY > 0 && b - a >= (y - x) * .995 && !e.ctrlKey && !this.isFull) return; e.preventDefault();
      const f = Math.exp(Math.max(-150, Math.min(150, e.deltaY * k)) * (e.ctrlKey ? .01 : .0022)), W = m.clientWidth - this.chart.priceScale("right").width(), p = Math.max(0, Math.min(1, (e.clientX - m.getBoundingClientRect().left) / W)), t = a + (b - a) * p, w = Math.max((b - a) * f, 6 * 3600); this.go(t - w * p, t + w * (1 - p));
    }, { capture: true, passive: false });
    m.addEventListener("pointerdown", () => { this.gl = null; this.down++ }, true); const up = () => { if (this.down) { this.down = 0; this.settle() } }; addEventListener("pointerup", up); addEventListener("pointercancel", up);
    // Two fingers: the point between them stays under the fingers, so one movement can zoom and move at the same time
    let z = null; const two = e => { const [a, b] = e.touches, W = m.clientWidth - this.chart.priceScale("right").width(), left = m.getBoundingClientRect().left; return { d: Math.max(24, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)), p: ((a.clientX + b.clientX) / 2 - left) / W } };
    m.addEventListener("touchstart", e => { if (e.touches.length !== 2) return; if (e.cancelable) e.preventDefault(); e.stopPropagation(); this.gl = null; const [a, b] = this.range(), q = two(e); z = { d: q.d, t: a + (b - a) * q.p, w: b - a }; this.chart.clearCrosshairPosition() }, { capture: true, passive: false });
    m.addEventListener("touchmove", e => { if (!z) return; if (e.cancelable) e.preventDefault(); e.stopPropagation(); if (e.touches.length < 2) return; const q = two(e), w = Math.max(z.w * z.d / q.d, 6 * 3600); this.go(z.t - w * q.p, z.t + w * (1 - q.p)) }, { capture: true, passive: false });
    m.addEventListener("touchend", e => { if (z && !e.touches.length) z = null }); m.addEventListener("touchcancel", () => z = null); m.addEventListener("gesturestart", e => e.preventDefault());
    m.addEventListener("dblclick", e => { if (this.home && e.offsetX < m.clientWidth - 60) this.glide(...this.home) });
    m.addEventListener("keydown", e => { const f = { "+": () => this.zoom(.5), "=": () => this.zoom(.5), "-": () => this.zoom(2), ArrowLeft: () => this.move(-.25), ArrowRight: () => this.move(.25), Home: () => this.home && this.glide(...this.home) }[e.key]; if (f) { e.preventDefault(); f() } });
    document.addEventListener("keydown", e => { if (e.key === "Escape" && this.isFull) this.full(false) }); document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && this.isFull) this.full(false) });
    // The strip under the graph: the whole history, with the part in view. Drag it, or drag its ends
    const n = this.nav, at = e => { const [x, y] = this.extent(), r = n.getBoundingClientRect(); return x + (y - x) * (e.clientX - r.left) / r.width }; let g = null;
    n.onpointerdown = e => { this.gl = null; n.setPointerCapture(e.pointerId); const [a, b] = this.range(), t = at(e), [x, y] = this.extent(), px = (y - x) / n.clientWidth, k = e.pointerType === "mouse" ? 8 : 18, wide = (b - a) / px > 3 * k; this.down++; if (wide && Math.abs(t - a) < k * px || !wide && t < a && a - t < k * px) g = ["a", b]; else if (wide && Math.abs(t - b) < k * px || !wide && t > b && t - b < k * px) g = ["b", a]; else { const w = b - a; if (t < a || t > b) { g = ["m", w / 2, w]; this.go(t - w / 2, t + w / 2) } else g = ["m", t - a, w] } };
    n.onpointermove = e => { if (!g) return; const t = at(e), min = GRAPH_DAY; if (g[0] === "a") this.go(Math.min(t, g[1] - min), g[1]); else if (g[0] === "b") this.go(g[1], Math.max(t, g[1] + min)); else this.go(t - g[1], t - g[1] + g[2]) };
    n.onpointerup = n.onpointercancel = () => g = null; new ResizeObserver(() => this.paintNav()).observe(n);
  }
  paintNav() {
    const n = this.nav, W = n.clientWidth, H = n.clientHeight, c = this.c; if (!W || !c || !this.T) return; const k = devicePixelRatio || 1, x = n.getContext("2d"); if (n.width !== Math.round(W * k)) { n.width = Math.round(W * k); n.height = Math.round(H * k) }
    x.setTransform(k, 0, 0, k, 0, 0); x.clearRect(0, 0, W, H); const [a, b] = this.extent(), X = t => (t - a) / (b - a) * W, S = c.lines ? c.lines.map(q => [q.color, c.times.map((t, i) => [t + GRAPH_DAY, q.values[i]]).filter(q => q[1])]) : null;
    if (S) { const V = S.flatMap(q => q[1].map(z => z[1])), lo = Math.min(...V), hi = Math.max(...V); S.forEach(([col, P]) => { x.strokeStyle = this.css(col); x.beginPath(); P.forEach(([t, z]) => x.lineTo(X(t), H - 5 - (z - lo) / (hi - lo || 1) * (H - 10))); x.stroke() }) }
    else { const V = c.close.slice(c.first, c.last + 1), lo = Math.log(Math.min(...V)), hi = Math.log(Math.max(...V)), s = Math.max(1, Math.floor(V.length / W)); x.lineWidth = 1.5; x.lineJoin = "round"; let was = null, old = null; for (let d = c.first; d <= c.last; d += s) { const q = c.color(d), px = X(c.t0 + (d + 1) * GRAPH_DAY), py = H - 5 - (Math.log(c.close[d]) - lo) / (hi - lo) * (H - 10); if (q !== was) { if (was) x.stroke(); x.beginPath(); x.strokeStyle = this.css(q); if (old) x.lineTo(...old); was = q } x.lineTo(px, py); old = [px, py] } x.stroke() }
    const [p, q] = this.range(), l = Math.max(0, X(p)), r = Math.min(W, Math.max(X(q), l + 4)); x.fillStyle = this.css("bg") + "b8"; x.fillRect(0, 0, l, H); x.fillRect(r, 0, W - r, H); x.strokeStyle = this.css("soft"); x.lineWidth = 1.5; x.strokeRect(l + .75, .75, r - l - 1.5, H - 1.5); x.fillStyle = this.css("ink"); [l, r - 4].forEach(z => { x.beginPath(); x.roundRect(z, H / 2 - 9, 4, 18, 2); x.fill() });
  }
  showTip(p) {
    const t = this.tip, c = this.c; if (!p.point || p.logical == null || !this.bars) return t.style.opacity = 0; const i = Math.round(p.logical), b = this.bars[i]; if (!b) return t.style.opacity = 0;
    t.innerHTML = c.lines ? c.tip(i) : c.tip(this.dayOf(b.t), b, { fine: !!this.level, candle: this.style === "candle", closes: this.step === GRAPH_DAY || (b.t + this.step - c.t0) % GRAPH_DAY === 0 }); t.style.opacity = 1;
    const W = this.main.clientWidth - 62, x = p.point.x, w = t.offsetWidth; t.style.left = Math.max(0, x + 18 + w < W ? x + 18 : x - 18 - w) + "px"; t.style.top = (c.tipTop || 8) + "px";
  }
  remove() { this.chart.remove() }
}
window.Graph = Graph;
