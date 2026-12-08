"use strict";

const byId = (id) => document.getElementById(id);
const presets = {
  fine: {k3m: 1.2, k1m: 1.3, k1w: 1.4, k1d: 1.5, k4h: 1.5, k1h: 1.6, min_gap: 1},
  standard: {k3m: 1.4, k1m: 1.5, k1w: 1.6, k1d: 1.8, k4h: 1.8, k1h: 2, min_gap: 2},
  macro: {k3m: 1.8, k1m: 2, k1w: 2.2, k1d: 2.5, k4h: 2.2, k1h: 2.5, min_gap: 2},
};
const defaults = {...presets.standard, ...gravityDefaults, etf_overlap: false, palette: "us"};
const legacy = {k3m: 1.5, k1m: 1.8, k1w: 2, k1d: 2.2, min_gap: 2};
const frames = {"3M": "季线", "1M": "月线", "1W": "周线", "1D": "日线", "4H": "4 小时", "1H": "1 小时"};
const frameShort = {"3M": "季", "1M": "月", "1W": "周", "1D": "日", "4H": "4时", "1H": "1时"};
const isHourly = (level) => level.endsWith("H");
const marketFormatter = (timeZone) => new Intl.DateTimeFormat("sv-SE", {timeZone, year: "numeric",
  month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
let timeFormat = marketFormatter("America/New_York");
let loadedTimezone = "";
const marketTime = (time) => typeof time === "string" && time.length === 10
  ? time : timeFormat.format(axisTime(time) * 1000);
const localizeTimes = (text) => text.replace(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z/g, marketTime);
const quick = ["SPY", "QQQ", "DIA", "IWM"];
const names = {SPY: "标普 500 ETF", QQQ: "纳斯达克 100 ETF", DIA: "道琼斯 ETF", IWM: "罗素 2000 ETF"};
const state = {symbol: "SPY", frame: "1D", settings: {...defaults}, theme: "light", shown: [true, true, true],
  data: null, rangeMode: "cycle", skeleton: true, fibonacci: true, gravityEnabled: false};
const iconPaths = {
  search: "M15 15l4 4 M17 11a6 6 0 1 1-12 0 6 6 0 0 1 12 0Z",
  star: "m12 3 2.7 5.7 6.3.9-4.5 4.4 1 6.2-5.5-2.9-5.5 2.9 1-6.2L3 9.6l6.3-.9Z",
  list: "M9 6h11M9 12h11M9 18h11M4 6h.1M4 12h.1M4 18h.1",
  focus: "M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5m8-6v6m-3-3h6",
  cycle: "M3 19V5m0 14h18M6 14l4-5 4 3 6-6m-12 13v-3m8 3v-2",
  history: "M4 5v15h16M7 16l4-5 3 2 5-6",
  refresh: "M20 10a8 8 0 0 0-13-4L4 9m0-5v5h5m-5 5a8 8 0 0 0 13 4l3-3m0 5v-5h-5",
  camera: "M4 7h4l2-3h4l2 3h4a1 1 0 0 1 1 1v11H3V8a1 1 0 0 1 1-1 Z M15.5 13a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0Z",
  settings: "M4 6h16M4 12h16M4 18h16M8 4v4m8 2v4m-5 2v4",
  moon: "M20 15.3A8.4 8.4 0 0 1 8.7 4a8.5 8.5 0 1 0 11.3 11.3Z",
  sun: "M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19m11-7a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z",
  rail: "M4 4h16v16H4zm11 0v16m2-12h1m-1 4h1m-1 4h1",
  pin: "M8 4h8m-7 0v6l-3 3v2h12v-2l-3-3V4m-3 11v6",
};
const usd = new Intl.NumberFormat("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const quoteFormatters = new Map([[2, usd]]);
const pricePrecision = () => state.data?.price_precision || 2;
function format(n) {
  if (!Number.isFinite(n)) return "—";
  const digits = pricePrecision();
  if (!quoteFormatters.has(digits)) {
    quoteFormatters.set(digits, new Intl.NumberFormat("en-US", {minimumFractionDigits: digits, maximumFractionDigits: digits}));
  }
  return quoteFormatters.get(digits).format(n);
}
const quotePrice = (n) => state.data?.currency === "USDT" ? format(n) + " USDT"
  : (state.data?.currency === "CNY" ? "¥" : "$") + format(n);
const root = document.documentElement;
const form = byId("config");
let view;
let requestId = 0;
const backgroundRefreshes = new Map();
let rangeToRestore = null;
let managedSession = false;
let saveQueue = Promise.resolve();
let noticeTimer;

function restorePreferences(saved) {
  if (!saved || typeof saved !== "object") return;
  state.settings = {...defaults, ...saved.settings};
  if (!saved.waveSettingsVersion && Object.keys(legacy).every(k => state.settings[k] === legacy[k])) {
    Object.assign(state.settings, presets.standard);
  }
  state.skeleton = saved.skeleton !== false;
  state.fibonacci = saved.fibonacci !== false;
  state.gravityEnabled = saved.gravityEnabled === true;
  if (saved.theme === "dark") state.theme = "dark";
  if (Object.hasOwn(frames, saved.frame)) state.frame = saved.frame;
  if (stockCode(saved.symbol)) state.symbol = saved.symbol;
}

function save() {
  const preferences = {settings: {...state.settings}, theme: state.theme, symbol: state.symbol,
    frame: state.frame, skeleton: state.skeleton, fibonacci: state.fibonacci, gravityEnabled: state.gravityEnabled, waveSettingsVersion: 1};
  if (managedSession) {
    saveQueue = saveQueue.then(() => fetch("/api/session/preferences", {
      method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(preferences),
    })).catch(() => {});
  }
  try {
    localStorage.setItem("wavedesk", JSON.stringify(preferences));
  } catch (_) { /* optional preferences */ }
}

function stockCode(input) {
  return typeof input === "string" && input.length <= 32 && /^(?:(?:CRYPTO|US):)?[A-Z0-9]+(?:[.=-][A-Z0-9]+)*$/.test(input);
}

function setIcon(node, name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.7");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", iconPaths[name]);
  svg.append(path);
  node.replaceChildren(svg);
}

function element(tag, classes, value) {
  const node = document.createElement(tag);
  if (classes) node.className = classes;
  if (value != null) node.textContent = value;
  return node;
}

function button(value, action) {
  const node = element("button", "", value);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function color(name) {
  return getComputedStyle(root).getPropertyValue("--" + name).trim();
}

function scenarioColors() {
  return [color("blue"), color("amber"), color("red")];
}

// A LineSeries accepts a single point per time. A primitive preserves each pivot
// at its real candle and price, including the vertical leg between same-bar extremes.
class WavePath {
  constructor(dashed = false, width = 2, opacity = 1) {
    this.dashed = dashed;
    this.points = [];
    this.width = width;
    this.opacity = opacity;
    this.stroke = color("wave");
    this.pane = {zOrder: () => "top", renderer: () => this};
  }

  attached({chart, series, requestUpdate}) {
    this.scale = chart.timeScale();
    this.series = series;
    this.repaint = requestUpdate;
  }

  paneViews() {
    return [this.pane];
  }

  setData(points) {
    this.points = points;
    this.repaint();
  }

  setColor(stroke) {
    this.stroke = stroke;
    this.repaint();
  }

  draw(target) {
    if (this.points.length < 2) return;
    target.useMediaCoordinateSpace(({context}) => {
      context.save();
      context.strokeStyle = this.stroke;
      context.lineWidth = this.width;
      context.globalAlpha = this.opacity;
      context.setLineDash(this.dashed ? [5, 4] : []);
      context.beginPath();
      let connected = false;
      for (const point of this.points) {
        const x = point ? this.scale.timeToCoordinate(axisTime(point.time)) : null;
        const y = point ? this.series.priceToCoordinate(point.value) : null;
        if (x === null || y === null) {
          connected = false;
          continue;
        }
        if (connected) context.lineTo(x, y);
        else context.moveTo(x, y);
        connected = true;
      }
      context.stroke();
      context.restore();
    });
  }
}

class WaveMarks {
  constructor(major) {
    this.major = major;
    this.marks = [];
    this.pane = {zOrder: () => "top", renderer: () => this};
  }

  attached({chart, series, requestUpdate}) {
    this.scale = chart.timeScale();
    this.series = series;
    this.repaint = requestUpdate;
  }

  paneViews() { return [this.pane]; }

  setData(marks) {
    this.marks = marks;
    this.repaint();
  }

  draw(target) {
    target.useMediaCoordinateSpace(({context, mediaSize}) => {
      context.save();
      context.font = (this.major ? "600 14px" : "550 12px") + ' "IBM Plex Sans", "Microsoft YaHei", sans-serif';
      context.textAlign = "center";
      context.textBaseline = "middle";
      const boxes = [];
      for (const mark of this.marks) {
        const x = this.scale.timeToCoordinate(axisTime(mark.time));
        const y = this.series.priceToCoordinate(mark.value);
        if (x === null || y === null || x < 1 || x > mediaSize.width - 1 || y < 0 || y > mediaSize.height) continue;
        const size = Math.ceil(context.measureText(mark.label).width) + (this.major ? 14 : 6);
        const span = this.major ? 21 : 14;
        if (!this.major) {
          context.fillStyle = color("blue");
          context.beginPath();
          context.arc(x, y, 3, 0, Math.PI * 2);
          context.fill();
        }
        const nearby = this.major ? [[0, 39], [0, 60]] : [[0, 13], [9, 14], [-9, 14], [0, 25]];
        const slot = nearby.map(([dx, dy]) => [x + dx, y - mark.kind * dy]).find(([lx, ly]) =>
          ly > span / 2 && ly < mediaSize.height - span / 2 && lx > size / 2 && lx < mediaSize.width - size / 2 &&
          !boxes.some(([px, py, w]) => Math.abs(lx - px) < (w + size) / 2 + 2 && Math.abs(ly - py) < span));
        if (!slot) continue;
        const [labelX, labelY] = slot;
        boxes.push([labelX, labelY, size]);
        if (!this.major) {
          context.fillText(mark.label, labelX, labelY);
          continue;
        }
        context.beginPath();
        context.roundRect(labelX - size / 2, labelY - 10, size, 20, 4);
        context.fillStyle = color("sheet");
        context.fill();
        context.strokeStyle = color("wave");
        context.stroke();
        context.fillStyle = color("wave");
        context.fillText(mark.label, labelX, labelY);
      }
      context.restore();
    });
  }
}

function boundaryLabelLayout(groups, series, height) {
  const labels = groups.map((group) => ({...group, y: series.priceToCoordinate(group.price)}))
    .filter(({y}) => y !== null && y >= 0 && y <= height).sort((a, b) => a.y - b.y);
  let previous = -12;
  return labels.map((label, i) => {
    const center = Math.max(previous + 21, Math.min(label.y, height - 10 - (labels.length - i - 1) * 21));
    previous = center;
    return {...label, center};
  });
}

class BoundaryLabels {
  constructor() {
    this.groups = [];
    this.pane = {zOrder: () => "top", renderer: () => this};
  }

  attached({chart, series, requestUpdate}) {
    this.scale = chart.timeScale();
    this.series = series;
    this.repaint = requestUpdate;
  }

  paneViews() {
    return [this.pane];
  }

  setData(groups) {
    this.groups = groups;
    this.repaint();
  }

  draw(target) {
    target.useMediaCoordinateSpace(({context, mediaSize}) => {
      const height = mediaSize.height;
      const x = this.scale.width() - 5;
      const labels = boundaryLabelLayout(this.groups, this.series, height);
      if (!labels.length) return;
      context.save();
      context.font = '12px "IBM Plex Sans", "Microsoft YaHei", sans-serif';
      context.textBaseline = "middle";
      labels.forEach((label) => {
        const center = label.center;
        const text = label.title + " " + format(label.price);
        const width = Math.ceil(context.measureText(text).width) + 12;
        context.fillStyle = color("sheet");
        context.fillRect(x - width, center - 9, width, 18);
        context.strokeStyle = color(label.recovery ? "red" : label.inherited ? "amber" : "wave");
        context.strokeRect(x - width + .5, center - 8.5, width - 1, 17);
        context.fillStyle = context.strokeStyle;
        context.fillText(text, x - width + 6, center);
      });
      context.restore();
    });
  }
}

class FibonacciRuler {
  constructor() {
    this.data = null;
    this.views = [false, true].map((labels) => ({
      zOrder: () => labels ? "top" : "bottom",
      renderer: () => ({draw: (target) => this.draw(target, labels)}),
    }));
  }

  attached({chart, series, requestUpdate}) {
    this.scale = chart.timeScale();
    this.series = series;
    this.repaint = requestUpdate;
  }

  paneViews() { return this.views; }

  setData(data, latest, future, bounds, hideLabels) {
    Object.assign(this, {data, latest, future, bounds, hideLabels});
    this.repaint();
  }

  draw(target, labels) {
    if (!this.data || !this.future || (labels && this.hideLabels)) return;
    target.useMediaCoordinateSpace(({context, mediaSize}) => {
      const height = mediaSize.height;
      const start = this.scale.timeToCoordinate(axisTime(this.data.start.chart_time));
      const lastCandle = this.scale.timeToCoordinate(axisTime(this.latest));
      const lastFuture = this.scale.timeToCoordinate(axisTime(this.future));
      if (start === null || lastFuture === null || lastCandle === null) return;
      const left = Math.max(0, start);
      const right = Math.min(lastFuture, mediaSize.width) - 5;
      if (right <= left) return;
      const skin = color("fib");
      const levels = this.data.levels.filter(line => line.price > 0).map((line) => ({
        ...line, y: this.series.priceToCoordinate(line.price),
        key: line.kind === "retracement" && line.ratio >= .382 && line.ratio <= .618,
      })).filter(line => line.y !== null);
      context.save();
      context.strokeStyle = skin;
      context.fillStyle = skin;
      if (!labels) {
        const golden = levels.filter(line => line.key).map(line => line.y);
        if (golden.length > 1) {
          const top = Math.max(0, Math.min(...golden));
          const bottom = Math.min(height, Math.max(...golden));
          context.globalAlpha = .055;
          if (top < bottom) context.fillRect(left, top, right - left, bottom - top);
        }
        for (const line of levels) {
          if (line.y < 0 || line.y > height) continue;
          context.globalAlpha = line.key ? .37 : .21;
          context.setLineDash(line.key ? [] : [3, 4]);
          context.beginPath();
          const y = Math.floor(line.y) + .5;
          context.moveTo(left, y);
          context.lineTo(right, y);
          context.stroke();
        }
      } else {
        const occupied = boundaryLabelLayout(this.bounds, this.series, height).map(item => item.center);
        context.font = '12px "IBM Plex Sans", "Microsoft YaHei", sans-serif';
        context.textBaseline = "middle";
        const visible = levels.filter(line => line.y > 11 && line.y < height - 11)
          .sort((a, b) => Number(b.key) - Number(a.key) || a.y - b.y);
        for (const line of visible) {
          const value = "Fib " + line.ratio.toFixed(3) + " · " + format(line.price);
          const width = Math.ceil(context.measureText(value).width) + 12;
          if (right - width < Math.max(lastCandle, left) + 7) continue;
          const center = [0, -17, 17, -34, 34].map(offset => Math.round(line.y) + offset)
            .find(y => y >= 9 && y <= height - 9 && occupied.every(used => Math.abs(used - y) > 18));
          if (center === undefined) continue;
          occupied.push(center);
          context.fillStyle = color("sheet");
          context.fillRect(right - width, center - 8, width, 16);
          context.fillStyle = skin;
          context.fillText(value, right - width + 6, center);
          if (Math.abs(center - line.y) > 2) {
            context.globalAlpha = .48;
            context.beginPath();
            context.moveTo(right - width - 7, line.y);
            context.lineTo(right - width, center);
            context.stroke();
            context.globalAlpha = 1;
          }
        }
      }
      context.restore();
    });
  }
}

function theme() {
  root.dataset.theme = state.theme;
  const dark = state.theme === "dark";
  setIcon(byId("theme"), dark ? "sun" : "moon");
  byId("theme").setAttribute("aria-pressed", String(dark));
  if (view) applyChartTheme(view);
}

function applyChartTheme(surface) {
  const up = color(state.settings.palette === "cn" ? "red" : "green");
  const down = color(state.settings.palette === "cn" ? "green" : "red");
  surface.chart.applyOptions({
    layout: {background: {color: color("sheet")}, textColor: color("muted")},
    grid: {vertLines: {color: color("grid")}, horzLines: {color: color("grid")}},
    rightPriceScale: {borderColor: color("line")},
    timeScale: {borderColor: color("line")},
    crosshair: {vertLine: {labelBackgroundColor: color("wave")}, horzLine: {labelBackgroundColor: color("wave")}},
  });
  surface.candles.applyOptions({upColor: up, downColor: down, borderUpColor: up, borderDownColor: down, wickUpColor: up, wickDownColor: down});
  surface.confirmed.setColor(color("blue"));
  surface.skeletonPath.setColor(color("wave"));
  surface.technical.setColor(color("wave"));
  surface.pending.setColor(color("wave"));
  surface.paths.forEach((path, i) => path.applyOptions({color: scenarioColors()[i]}));
}

function initChart() {
  const lib = window.LightweightCharts;
  if (!lib) {
    byId("chart-message").textContent = "图表组件读取失败，请检查本地 frontend/vendor 目录。";
    return;
  }
  view = makeChart(byId("chart"), true);
  const {chart, candles} = view;
  chart.timeScale().subscribeVisibleLogicalRangeChange(positionAnchor);
  chart.subscribeCrosshairMove((event) => {
    const row = event.seriesData.get(candles);
    const bar = Number.isFinite(row?.close) ? row : null;
    showChartReadout("ohlc", bar || current()?.bars.at(-1), bar ? event.time : undefined);
  });
  new ResizeObserver(positionAnchor).observe(byId("chart"));
  theme();
}

function makeChart(host, autoSize) {
  const lib = window.LightweightCharts;
  const timeline = {virtual: new Set(), slots: 0};
  const chart = lib.createChart(host, {
    autoSize, width: host.clientWidth, height: host.clientHeight,
    layout: {fontFamily: '"IBM Plex Sans", "Microsoft YaHei", sans-serif', fontSize: 12, attributionLogo: true},
    localization: {locale: "zh-CN", priceFormatter: format,
      timeFormatter: (time) => timeline.hourly ? marketTime(time) : new Date(time * 1000).toISOString().slice(0, 10)},
    rightPriceScale: {minimumWidth: 72, alignLabels: true, scaleMargins: {top: .14, bottom: .09}},
    timeScale: {rightOffset: 1, barSpacing: 10, minBarSpacing: .025,
      tickMarkFormatter: (time, type) => {
        if (timeline.virtual.has(time)) return "";
        if (!timeline.hourly) return null;
        const label = marketTime(time);
        return type <= lib.TickMarkType.DayOfMonth ? label.slice(5, 10) : label.slice(-5);
      }},
    crosshair: {mode: lib.CrosshairMode.Normal},
  });
  const candles = chart.addSeries(lib.CandlestickSeries, {priceLineVisible: false, lastValueVisible: false, priceFormat: {type: "price", precision: 2, minMove: .01}});
  const line = (opts = {}) => chart.addSeries(lib.LineSeries, {
    lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, ...opts,
  });
  const fibonacci = new FibonacciRuler();
  candles.attachPrimitive(fibonacci);
  const gravity = new GravityProjection();
  candles.attachPrimitive(gravity);
  const skeletonPath = new WavePath(true, 3.5, .48);
  const technical = new WavePath(false, 1.2, .40);
  const confirmed = new WavePath(false, 1.8);
  const pending = new WavePath(true);
  candles.attachPrimitive(skeletonPath);
  candles.attachPrimitive(technical);
  candles.attachPrimitive(confirmed);
  candles.attachPrimitive(pending);
  const skeletonMarks = new WaveMarks(true);
  candles.attachPrimitive(skeletonMarks);
  const detailMarks = new WaveMarks(false);
  candles.attachPrimitive(detailMarks);
  const boundaryLabels = new BoundaryLabels();
  candles.attachPrimitive(boundaryLabels);
  const paths = Array.from({length: 3}, () => line({lineStyle: lib.LineStyle.LargeDashed}));
  return {lib, chart, candles, confirmed, pending, fibonacci, gravity, skeletonPath, skeletonMarks, detailMarks, technical,
    paths, timeline, boundaryLabels, hardLines: [], boundaryGroups: []};
}

function current() {
  return state.data?.levels[state.frame];
}

function showChartReadout(id, bar, time) {
  const date = typeof time === "number" && !isHourly(state.frame)
    ? new Date(time * 1000).toISOString().slice(0, 10)
    : bar ? marketTime(bar.time ?? time) : "";
  byId(id).textContent = bar ? [
    date, "开 " + format(bar.open), "高 " + format(bar.high),
    "低 " + format(bar.low), "收 " + format(bar.close),
  ].join("   ") : "";
}

function positionAnchor() {
  if (!view) return;
  const parent = current()?.parent;
  const pin = byId("anchor");
  const x = parent?.chart_time ? view.chart.timeScale().timeToCoordinate(axisTime(parent.chart_time)) : null;
  pin.hidden = x === null || x < 0 || x > view.chart.timeScale().width() - 4;
  if (!pin.hidden) {
    pin.style.left = Math.round(x) + "px";
    pin.firstElementChild.textContent = frames[parent.level] + "起点 " + marketTime(parent.child_anchor_time || parent.anchor_start_time);
  }
}

const axisTime = (time) => typeof time === "number" ? time : Date.parse(time) / 1000;

function cycleStart(level) {
  if (!level.coverage || level.level === "3M") return Math.max(0, level.bars.length - 30);
  return Math.max(0, level.bars.findIndex((bar) => bar.time >= level.coverage.display_from));
}

function futureSlots(level, timeline) {
  timeline.virtual.clear();
  timeline.slots = 0;
  const n = level.bars.length;
  if (!n || !level.future_dates.length) return [];
  const recent = n - cycleStart(level);
  const focus = n - activeStart(level);
  const density = state.rangeMode === "cycle" ? recent : state.rangeMode === "focus" && isHourly(level.level) ? focus : 0;
  const step = Math.max(1, Math.round(density * .39 / level.future_dates.length));
  const all = [];
  let prior = axisTime(level.bars.at(-1).time);
  // Interpolated slots are empty chart spacing. Real scenario timestamps and prices are unchanged.
  for (const date of level.future_dates) {
    const end = axisTime(date);
    for (let j = 1; j < step; j++) {
      const time = Math.round(prior + (end - prior) * j / step);
      if (time <= prior || time >= end) continue;
      all.push({time});
      timeline.virtual.add(time);
    }
    all.push({time: end});
    prior = end;
  }
  timeline.slots = all.length;
  return all;
}

function focusWindow(level, surface) {
  const n = level.bars.length;
  if (!n) return;
  const future = surface.timeline.slots || (state.gravityEnabled ? Math.max(8, Math.ceil((n - cycleStart(level)) * .18)) : 0);
  const scale = surface.chart.timeScale();
  const isFocus = state.rangeMode === "focus";
  // The end of the plotted 11-slot scenario sits about 27% of the pane to the right.
  const history = Math.max(18, Math.round((future - 1) * .73 / .27));
  scale.applyOptions({rightOffset: isFocus ? 1 : 0});
  const from = state.rangeMode === "cycle" ? cycleStart(level) - 1
    : isFocus ? Math.max(-1, Math.min(n - 1 - history, isHourly(level.level) ? activeStart(level) - 1 : n)) : -1;
  scale.setVisibleLogicalRange({from, to: n - 1 + future + (isFocus ? 1 : 0)});
  positionAnchor();
  requestAnimationFrame(positionAnchor);
}

function activeStart(level) {
  const time = level.active?.chart_time || level.focus_time;
  return time ? Math.max(0, level.bars.findIndex((bar) => bar.time >= time)) : cycleStart(level);
}

function boundaryText(bound) {
  if (!bound) return "—";
  return (bound.breach === "below" ? "跌破 " : "突破 ") + format(bound.price);
}

function boundaryGroups(level) {
  const bounds = [...(level.constraints || [])];
  if (level.recovery) bounds.push(level.recovery);
  const digits = pricePrecision();
  const recoveryPrice = level.recovery?.price.toFixed(digits);
  const groups = new Map();
  for (const bound of bounds) {
    const key = bound.price.toFixed(digits);
    if (!groups.has(key)) groups.set(key, {price: Number(key), degrees: new Set()});
    groups.get(key).degrees.add(bound.level);
  }
  return [...groups.values()].map(({price, degrees}) => {
    const recovery = price.toFixed(digits) === recoveryPrice;
    const names = [...degrees].map((degree) => frameShort[degree]);
    const title = (names.length === 1 ? frames[[...degrees][0]] : names.join("/")) + "防守线";
    return {price, title: recovery ? "红线解除价" : title, recovery,
      inherited: [...degrees].some((degree) => degree !== level.level)};
  });
}

function drawChart(surface, level) {
  const {candles, confirmed, pending, paths, lib} = surface;
  const precision = pricePrecision();
  candles.applyOptions({priceFormat: {type: "price", precision, minMove: 10 ** -precision}});
  surface.chart.applyOptions({localization: {priceFormatter: format}});
  // Release line data before candle times are reindexed for another symbol or period.
  const slotMode = state.rangeMode;
  if (surface.plottedBars !== level.bars || surface.slotMode !== slotMode) {
    for (const line of paths) line.setData([]);
    surface.plottedBars = level.bars;
    surface.slotMode = slotMode;
  }
  surface.timeline.hourly = isHourly(level.level);
  surface.chart.timeScale().applyOptions({timeVisible: surface.timeline.hourly, secondsVisible: false});
  const bars = level.bars.map((bar) => {
    const data = {...bar, time: axisTime(bar.time)};
    if (bar.is_forming) Object.assign(data, {color: color("wave"), wickColor: color("wave"), borderColor: color("wave")});
    return data;
  });
  bars.push(...futureSlots(level, surface.timeline));
  candles.setData(bars);
  const visibleGroups = level.sub_waves || [];
  const selected = [];
  const context = [];
  for (const group of visibleGroups) {
    for (let i = 1; i < group.path.length; i++) {
      const bucket = group.path[i].state === "counted" ? selected : context;
      bucket.push(group.path[i - 1], group.path[i], null);
    }
  }
  confirmed.setData(visibleGroups.length ? selected : level.confirmed_path);
  surface.technical.setData(context);
  const skeleton = state.skeleton ? level.parent_skeleton || [] : [];
  surface.skeletonPath.setData(skeleton.flatMap(({path}) => [...path, null]));
  surface.skeletonMarks.setData(skeleton.flatMap(({mark}) => mark ? [mark] : []));
  pending.setData(level.pending_path);
  const details = visibleGroups.length ? visibleGroups.flatMap(group => group.marks) : level.wave_marks;
  surface.detailMarks.setData(details);
  paths.forEach((path, i) => {
    const plan = level.scenarios[i];
    path.setData(plan?.points.map(point => ({...point, time: axisTime(point.time)})) || []);
    path.applyOptions({visible: Boolean(state.shown[i] && plan?.visible)});
  });

  for (const line of surface.hardLines) candles.removePriceLine(line);
  surface.boundaryGroups = boundaryGroups(level);
  surface.hardLines = surface.boundaryGroups.map((group) => candles.createPriceLine({
    price: group.price, color: color(group.recovery ? "red" : group.inherited ? "amber" : "wave"), lineWidth: 1,
    lineStyle: lib.LineStyle.Dashed, axisLabelVisible: false,
  }));
  surface.boundaryLabels.setData(surface.boundaryGroups);
  const matrix = state.gravityEnabled ? gravityFor(level) : null;
  surface.fibonacci.setData(state.fibonacci ? level.fibonacci : null,
    level.bars.at(-1)?.time, level.future_dates.at(-1), surface.boundaryGroups, Boolean(matrix?.valid_tiers));
  surface.gravity.setData(matrix, level.bars, surface.boundaryGroups);
}

function draw() {
  const level = current();
  if (!level || !view) return;
  renderGravity(level);
  const layer = byId("chart-message");
  layer.hidden = level.bars.length > 0;
  if (!layer.hidden) layer.textContent = "此周期暂无可显示行情。";
  drawChart(view, level);
  showChartReadout("ohlc", level.bars.at(-1));
  if (rangeToRestore) view.chart.timeScale().setVisibleLogicalRange(rangeToRestore);
  else focusWindow(level, view);
  rangeToRestore = null;
}

function waveHeading(degree, name) {
  if (degree.skipped) return name + " · 样本不足，暂不参考";
  const active = degree.active;
  const status = {complete: "这波已经走完", insufficient: "行情还不够", blocked: "先等大一级定方向",
    invalidated: "防守线已破", conflict: "这段要重新数"};
  if (!active) return name + " · " + (status[degree.status] || "等走势走清楚");
  const trending = active.direction > 0 ? "上涨" : "下跌";
  const wave = /^[1-5]$/.test(active.label) ? "第 " + active.label + " 浪" : active.label + " 浪";
  if (degree.status === "provisional") {
    const move = active.direction > 0 ? "反弹" : "回调";
    const phrase = active.phase === "after_subdivision" && degree.level === "1D"
      ? "疑似开启" + move : "疑似走 " + wave + move;
    return name + " · " + phrase + "（待确认）";
  }
  return name + " · " + wave + trending + "中" + (status[degree.status] ? " · " + status[degree.status] : "");
}

function renderRuler(level) {
  const toggle = byId("show-fibonacci");
  const ruler = level.fibonacci;
  toggle.disabled = !ruler;
  toggle.checked = state.fibonacci;
  byId("fib-summary").hidden = !ruler || !state.fibonacci;
  if (!ruler) return;
  const note = ruler.confirmed ? "" : ruler.direction > 0 ? "（高点暂定）" : "（低点暂定）";
  const sameYear = ruler.start.time.slice(0, 4) === ruler.end.time.slice(0, 4);
  const anchor = byId("fib-anchor");
  const desc = localizeTimes(ruler.anchor_desc);
  anchor.title = desc + note;
  anchor.textContent = (sameYear ? desc.replace(/\b\d{4}-(?=\d{2}-\d{2}\b)/g, "") : desc) + note;
  byId("fib-position").textContent = ruler.position_desc;
}

function renderPeriod() {
  const info = state.data;
  if (!info) return;
  const startingHint = {"1W": "（上市较短）", "1D": "（短波段参考）", "4H": "（小时级参考）", "1H": "（小时级参考）"};
  byId("highest").textContent = "从" + frames[info.highest_level] + "开始看"
    + (startingHint[info.highest_level] || "");
  byId("scenario-frame").textContent = frames[state.frame] + " " + state.frame;
  byId("hierarchy-title").textContent = info.levels["1H"] ? "六级串联" : "四级串联";
  const nodes = [];
  for (const [key, name] of Object.entries(frames)) {
    const degree = info.levels[key];
    if (!degree) continue;
    const active = degree.active;
    const entry = button("", () => selectFrame(key, true));
    entry.setAttribute("aria-pressed", String(state.frame === key));
    const details = element("span", "details");
    details.append(element("strong", "", waveHeading(degree, name)));
    const knot = active || degree.parent;
    details.append(element("small", "", knot ? marketTime(knot.anchor_start_time) + " · " + format(knot.anchor_start_price) : degree.message));
    const hard = element("span", "hard");
    if (active) hard.append(element("small", "", active.invalidation.breach === "below" ? "防守线" : "上方压力线"),
      element("span", "number", boundaryText(active.invalidation)));
    entry.append(element("span", "degree", key), details, hard);
    nodes.push(entry);
  }
  byId("hierarchy").replaceChildren(...nodes);
  const level = current();
  const coverage = byId("coverage");
  coverage.hidden = !level.coverage || !(level.coverage.counted || level.coverage.technical);
  if (!coverage.hidden) coverage.textContent = "近段已标出 " + level.coverage.counted + " 段波浪"
    + (level.coverage.technical ? "（另有 " + level.coverage.technical + " 段还看不清浪型）" : "");
  const skeleton = byId("show-skeleton");
  skeleton.disabled = !level.parent_skeleton?.length;
  skeleton.checked = state.skeleton;
  renderRuler(level);
  const transition = level.transition;
  const status = byId("chart-label");
  status.textContent = localizeTimes(transition || level.recovery ? level.message : (level.status === "active" ? "" : level.message));
  status.hidden = !status.textContent;
  const cards = level.scenarios.map((scenario, i) => {
    const card = element("article", "scenario");
    const title = element("label", "", "方案 " + (i + 1) + " · " + scenario.name);
    const visibility = document.createElement("input");
    visibility.type = "checkbox";
    visibility.checked = state.shown[i] && scenario.visible;
    visibility.disabled = !scenario.visible;
    visibility.addEventListener("change", () => {
      state.shown[i] = visibility.checked;
      view?.paths[i].applyOptions({visible: visibility.checked});
    });
    title.prepend(visibility);
    card.append(title);
    if (scenario.targets) {
      const values = element("p", "targets");
      const target = element("span");
      const failure = element("span");
      target.append(element("b", "", "目标"), scenario.targets.map(format).join("–"));
      const edgeName = i === 2 ? "红线何时收起" : scenario.invalidation.breach === "below" ? "防守线" : "上方压力线";
      failure.append(element("b", "", edgeName), boundaryText(scenario.invalidation));
      values.append(target, failure);
      card.append(values);
    }
    card.append(element("p", "condition", localizeTimes(scenario.trigger)));
    if (i === 2 && scenario.visible) {
      const impact = transition ? scenario.parent_impact.replace(transition, "").trim() : scenario.parent_impact;
      if (impact) card.append(element("p", "impact", impact));
    }
    return card;
  });
  byId("scenarios").replaceChildren(...cards);
}

function render() {
  const info = state.data;
  if (!info) return;
  byId("ticker").textContent = info.symbol;
  if (loadedTimezone !== info.timezone) {
    loadedTimezone = info.timezone;
    timeFormat = marketFormatter(loadedTimezone || "UTC");
  }
  byId("security-name").textContent = names[info.symbol] || "";
  const hourly = isHourly(state.frame);
  const last = current()?.bars.at(-1);
  byId("price").textContent = last ? quotePrice(last.close) : "—";
  const cached = hourly ? info.hourly_cached : info.cached;
  byId("as-of").textContent = last ? marketTime(last.time) + " · " + (info.currency === "CNY" ? "北京时间" : info.timezone) + " · " +
    (cached ? "本地缓存" : "已读取") + " · " + info.source : "";
  const forming = byId("forming");
  forming.hidden = !last?.is_forming;
  forming.textContent = frames[state.frame] + "未收盘";
  byId("chain").textContent = info.chain || "等待确认浪型";
  const hourSource = byId("hourly-source");
  const coverage = info.hourly_coverage;
  hourSource.hidden = !hourly && !info.source_note;
  const nightSources = coverage?.overnight_sources || [];
  const nightLabels = [];
  if (nightSources.some(source => source !== "futures_proxy")) nightLabels.push("含原生夜盘");
  if (coverage?.futures_proxy) nightLabels.push("空档含期货补位");
  hourSource.textContent = info.source_note || (nightLabels.length ? nightLabels.join(" · ") : "按数据源显示已有时段");
  for (const node of byId("quick").children) node.setAttribute("aria-pressed", String(node.dataset.symbol === state.symbol));
  for (const node of byId("frames").children) {
    const key = node.dataset.frame;
    node.setAttribute("aria-pressed", String(key === state.frame));
    node.setAttribute("aria-disabled", String(!info.levels[key]));
    node.title = info.levels[key] ? frames[key] : (info.source_note || "此数据源未提供该周期");
  }
  renderPeriod();
  draw();
}

function notice(message, error = false, timeout = 0) {
  clearTimeout(noticeTimer);
  const node = byId("notice");
  node.hidden = !message;
  node.dataset.error = String(error);
  node.textContent = message || "";
  if (timeout) noticeTimer = setTimeout(() => notice(), timeout);
}

async function requestWaves(symbol, query, refresh = false, ifStale = false) {
  const params = new URLSearchParams(query);
  if (!refresh) params.set("cache_first", "true");
  if (ifStale) params.set("if_stale", "true");
  const path = "/api/waves/" + encodeURIComponent(symbol) + (refresh ? "/refresh" : "");
  const response = await fetch(path + "?" + params, {method: refresh ? "POST" : "GET"});
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "请求失败，请检查参数。");
  return data;
}

function waveWarnings(data) {
  return [data.warning, data.hourly_warning,
    data.omitted_periods ? "已跳过 " + data.omitted_periods + " 个缺少日线的周期。" : null,
    data.hourly_omitted_periods ? "已跳过 " + data.hourly_omitted_periods + " 根缺少小时行情的 4 小时柱。" : null]
    .filter(Boolean).join(" ");
}

function refreshRange(data) {
  const range = view?.chart.timeScale().getVisibleLogicalRange();
  const oldBars = current()?.bars;
  const newBars = data.levels[state.frame]?.bars;
  if (!range || !oldBars?.length || !newBars?.length) return range;
  const atEnd = range.to >= oldBars.length - 1;
  const index = atEnd ? oldBars.length - 1 : Math.max(0, Math.floor(range.from));
  const mapped = newBars.findIndex(bar => bar.time >= oldBars[index].time);
  if (mapped < 0) return range;
  const shift = atEnd ? newBars.length - oldBars.length : mapped - index;
  return {from: range.from + shift, to: range.to + shift};
}

async function refreshSilently(snapshot, query, token) {
  const symbol = snapshot.symbol;
  let entry = backgroundRefreshes.get(symbol);
  if (!entry) {
    entry = {query, result: requestWaves(symbol, query, true, true)
      .finally(() => backgroundRefreshes.delete(symbol))};
    backgroundRefreshes.set(symbol, entry);
  }
  try {
    const refreshed = await entry.result;
    if (token !== requestId) return;
    const advanced = ["observed_at", "hourly_observed_at"].some(key =>
      refreshed[key] && (!snapshot[key] || Date.parse(refreshed[key]) > Date.parse(snapshot[key])));
    if (!advanced && refreshed.source === snapshot.source) {
      if (refreshed.auto_refresh_due || refreshed.warning || refreshed.hourly_warning) {
        notice("自动刷新未完成，继续显示已缓存行情。", false, 6000);
      }
      return;
    }
    const data = query === entry.query ? refreshed : await requestWaves(symbol, query);
    if (token !== requestId) return;
    rangeToRestore = data.levels[state.frame] ? refreshRange(data) : null;
    state.data = data;
    if (!data.levels[state.frame]) {
      state.frame = "1D";
      setRange("cycle", false);
    }
    render();
    notice(waveWarnings(refreshed));
  } catch (_) {
    if (token === requestId) notice("自动刷新失败，继续显示已缓存行情。", false, 6000);
  }
}

async function fetchWaves(symbol, refresh = false, keepRange = false, requestedSettings = state.settings) {
  const token = ++requestId;
  const previousSymbol = state.data?.symbol;
  byId("refresh").disabled = true;
  const node = byId("chart-message");
  if (!state.data && view) {
    node.hidden = false;
    node.textContent = "正在计算 " + symbol + "…";
  }
  notice((refresh ? "正在刷新 " : "正在读取 ") + symbol + " 行情…");
  try {
    const parameters = new URLSearchParams(waveQuery(requestedSettings));
    const hourly = isHourly(state.frame);
    parameters.set("hourly", String(hourly));
    let query = parameters.toString();
    let data = await requestWaves(symbol, query, refresh);
    if (token !== requestId) return;
    if (data.currency === "USDT" && data.hourly_deferred && isHourly(data.highest_level)) {
      parameters.set("hourly", "true");
      query = parameters.toString();
      data = await requestWaves(symbol, query);
    }
    if (token !== requestId) return;
    if (keepRange && symbol === state.symbol) rangeToRestore = refreshRange(data);
    state.symbol = data.symbol;
    state.data = data;
    if (previousSymbol !== data.symbol && data.currency === "USDT" && isHourly(data.highest_level)
        && data.levels[state.frame]?.skipped && data.levels[data.highest_level]?.bars.length) {
      state.frame = data.highest_level;
      rangeToRestore = null;
      setRange("cycle", false);
    } else if (!data.levels[state.frame]) {
      state.frame = "1D";
      rangeToRestore = null;
      setRange("cycle", false);
    }
    state.settings = requestedSettings;
    byId("symbol").value = data.symbol;
    theme();
    render();
    save();
    notice(waveWarnings(data));
    if (!refresh && data.auto_refresh_due
        && (previousSymbol !== data.symbol || backgroundRefreshes.has(data.symbol))) {
      void refreshSilently(data, query, token);
    }
  } catch (error) {
    if (token !== requestId) return;
    notice(error.message, true);
    if (!state.data && view) node.textContent = "加载失败。请重试或选择其他代码。";
  } finally {
    if (token === requestId) byId("refresh").disabled = false;
  }
}

function selectFrame(key, focus) {
  if (!state.data?.levels[key]) return;
  state.frame = key;
  setRange(focus ? "focus" : "cycle", false);
  if (isHourly(key) && state.data.hourly_deferred) {
    void fetchWaves(state.symbol);
    return;
  }
  render();
  save();
}

function setRange(mode, redraw = true) {
  state.rangeMode = mode;
  byId("focus").setAttribute("aria-pressed", String(mode === "focus"));
  byId("cycle").setAttribute("aria-pressed", String(mode === "cycle"));
  byId("history").setAttribute("aria-pressed", String(mode === "history"));
  if (redraw && view && current()) draw();
}

async function exportChart() {
  const level = current();
  if (!view || !level?.bars.length) return;
  const action = byId("export");
  action.disabled = true;
  const source = view;
  const shownRange = source.chart.timeScale().getVisibleLogicalRange();
  const pane = byId("chart");
  const host = element("div", "export-host");
  host.setAttribute("aria-hidden", "true");
  const scale = Math.max(1.5, 1920 / pane.clientWidth);
  const height = Math.round(pane.clientHeight * scale);
  const width = Math.round(pane.clientWidth * scale);
  host.style.width = width + "px";
  host.style.height = height + "px";
  document.body.append(host);
  let copy;
  try {
    copy = makeChart(host, false);
    applyChartTheme(copy);
    copy.chart.applyOptions({layout: {fontSize: 16}});
    drawChart(copy, level);
    copy.chart.timeScale().setVisibleLogicalRange(shownRange);
    const priceRange = source.chart.priceScale("right").getVisibleRange?.();
    if (priceRange) copy.chart.priceScale("right").setVisibleRange?.(priceRange);
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const canvas = copy.chart.takeScreenshot(true, false);
    const context = canvas.getContext("2d");
    const density = canvas.width / width;
    context.scale(density, density);
    const parent = level.parent;
    const x = parent ? copy.chart.timeScale().timeToCoordinate(axisTime(parent.chart_time)) : null;
    if (x !== null && x >= 0 && x < copy.chart.timeScale().width()) {
      context.strokeStyle = color("wave");
      context.setLineDash([5, 4]);
      context.beginPath();
      context.moveTo(x, 0);
      context.lineTo(x, height - 35);
      context.stroke();
    }
    const title = [state.symbol, names[state.symbol], state.frame, quotePrice(state.data.latest_close)].filter(Boolean).join("  ");
    context.font = '600 23px "IBM Plex Sans", "Microsoft YaHei", sans-serif';
    context.fillStyle = color("sheet");
    context.fillRect(17, 12, Math.max(context.measureText(title).width + 25, 380), 70);
    context.fillStyle = color("ink");
    context.fillText(title, 24, 41);
    context.font = '15px "IBM Plex Sans", "Microsoft YaHei", sans-serif';
    context.fillStyle = color("blue");
    context.fillText(state.data.chain || level.message, 24, 68);
    const filename = ["WaveDesk", state.symbol, state.frame, state.data.latest_date].join("_") + ".png";
    const png = canvas.toDataURL("image/png").split(",")[1];
    if (!png) throw new Error("无法编码 PNG");
    const response = await fetch("/api/export/chart", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({filename, png}),
    });
    if (!response.ok) throw new Error("保存失败");
    notice("图表已保存到 " + (await response.json()).path, false, 8000);
  } catch (_) {
    notice("图表导出失败，请检查 WaveDesk 的数据目录是否可写。", true);
  } finally {
    copy?.chart.remove();
    host.remove();
    action.disabled = false;
  }
}

function fillSettings(values) {
  for (const [key, value] of Object.entries(values)) {
    const input = form.elements.namedItem(key);
    if (input.type === "checkbox") input.checked = value;
    else input.value = value;
  }
  for (const node of document.querySelectorAll("[data-preset]")) {
    const preset = presets[node.dataset.preset];
    node.setAttribute("aria-pressed", String(Object.keys(preset).every(key => values[key] === preset[key])));
  }
}

for (const node of document.querySelectorAll("[data-icon]")) setIcon(node, node.dataset.icon);
for (const [key, name] of Object.entries(frames)) {
  const node = button(frameShort[key] + " " + key, () => selectFrame(key, false));
  node.title = name;
  node.dataset.frame = key;
  byId("frames").append(node);
}
for (const symbol of quick) {
  const shortcut = button(symbol, () => fetchWaves(symbol));
  shortcut.dataset.symbol = symbol;
  byId("quick").append(shortcut);
}
byId("theme").addEventListener("click", () => {
  state.theme = state.theme === "light" ? "dark" : "light";
  rangeToRestore = view?.chart.timeScale().getVisibleLogicalRange();
  theme();
  draw();
  save();
});
byId("refresh").addEventListener("click", () => {
  fetchWaves(state.symbol, true, true);
});
byId("focus").addEventListener("click", () => setRange("focus"));
byId("cycle").addEventListener("click", () => setRange("cycle"));
byId("history").addEventListener("click", () => setRange("history"));
byId("show-skeleton").addEventListener("change", (event) => {
  state.skeleton = event.currentTarget.checked;
  if (view && current()) {
    rangeToRestore = view?.chart.timeScale().getVisibleLogicalRange();
    draw();
  }
  save();
});
byId("show-fibonacci").addEventListener("change", (event) => {
  state.fibonacci = event.currentTarget.checked;
  if (view && current()) {
    renderRuler(current());
    rangeToRestore = view?.chart.timeScale().getVisibleLogicalRange();
    draw();
  }
  save();
});
byId("export").addEventListener("click", exportChart);
byId("analysis-toggle").addEventListener("click", (event) => {
  const layout = document.querySelector(".layout");
  const open = layout.dataset.rail !== "open";
  layout.dataset.rail = open ? "open" : "closed";
  event.currentTarget.setAttribute("aria-pressed", String(open));
});
byId("symbol-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const code = byId("symbol").value.trim().toUpperCase();
  if (stockCode(code)) fetchWaves(code);
  else notice("请输入有效标的代码。", true);
});
byId("settings-open").addEventListener("click", () => {
  fillSettings(state.settings);
  byId("settings").showModal();
});
byId("settings-close").addEventListener("click", () => byId("settings").close());
byId("reset").addEventListener("click", () => fillSettings(defaults));
for (const node of document.querySelectorAll("[data-preset]")) {
  node.addEventListener("click", () => {
    const settings = {...state.settings, ...presets[node.dataset.preset]};
    byId("settings").close();
    fetchWaves(state.symbol, false, false, settings);
  });
}
form.addEventListener("submit", (event) => {
  event.preventDefault();
  const values = Object.fromEntries(new FormData(form));
  readGravityControls(values, form);
  for (const key of ["k3m", "k1m", "k1w", "k1d", "min_gap"]) values[key] = Number(values[key]);
  values.etf_overlap = form.elements.namedItem("etf_overlap").checked;
  byId("settings").close();
  fetchWaves(state.symbol, false, true, values);
});

document.addEventListener("keydown", (event) => {
  if (event.repeat || event.altKey || event.metaKey || document.querySelector("dialog[open]")) return;
  const key = event.key.toLowerCase();
  if (event.ctrlKey && key === "k") {
    event.preventDefault();
    byId("symbol").focus();
    byId("symbol").select();
    return;
  }
  if (event.ctrlKey || event.target.closest?.("input, textarea, select, [contenteditable]")) return;
  const degree = Object.keys(frames)[Number(key) - 1];
  const control = {f: "focus", r: "refresh", d: "theme"}[key];
  if (!degree && !control) return;
  event.preventDefault();
  if (degree) selectFrame(degree, false);
  else byId(control).click();
});

function manageTabs() {
  const exit = byId("exit-service");
  let connection;
  let retry;
  let leaving = false;
  let stopped = false;

  function connect() {
    if (leaving || stopped || connection) return;
    const url = new URL("/api/session/tab", location.href);
    url.protocol = "ws:";
    connection = new WebSocket(url);
    connection.addEventListener("close", () => {
      connection = undefined;
      if (!leaving && !stopped) retry = setTimeout(connect, 1000);
    });
  }

  window.addEventListener("pagehide", () => {
    leaving = true;
    clearTimeout(retry);
    connection?.close();
  });
  window.addEventListener("pageshow", () => {
    leaving = false;
    connect();
  });
  exit.addEventListener("click", async () => {
    exit.disabled = true;
    try {
      const response = await fetch("/api/shutdown", {method: "POST"});
      if (!response.ok) throw new Error();
      stopped = true;
      clearTimeout(retry);
      connection?.close();
      exit.textContent = "服务已退出";
      byId("notice").textContent = "WaveDesk 已退出。重新启动 WaveDesk 即可继续看盘。";
      byId("notice").hidden = false;
    } catch (_) {
      exit.disabled = false;
      byId("notice").textContent = "退出未确认。可以关闭全部 WaveDesk 标签页。";
      byId("notice").hidden = false;
    }
  });
  exit.hidden = false;
  connect();
}

async function start() {
  let local = {};
  try {
    local = JSON.parse(localStorage.getItem("wavedesk") || "{}");
  } catch (_) { /* preferences are optional */ }
  try {
    const response = await fetch("/api/session", {cache: "no-store"});
    if (response.ok) {
      const {preferences} = await response.json();
      managedSession = true;
      manageTabs();
      local = {...local, ...preferences};
    }
  } catch (_) { /* direct API development can run without a managed session */ }
  restorePreferences(local);
  initGravity();
  initChart();
  setRange("cycle", false);
  fetchWaves(state.symbol);
}

start();
