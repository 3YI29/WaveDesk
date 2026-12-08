"use strict";

const gravityTiers = ["1D", "1W", "1M", "3M", "12M"];
const gravityDefaults = {gravity_steps: 1, gravity_length: 60, gravity_lower: 10, gravity_upper: 90,
  gravity_minimum: 12};
for (const [i, tier] of gravityTiers.entries()) {
  gravityDefaults[`gravity_on_${tier}`] = true;
  gravityDefaults[`gravity_weight_${tier}`] = i + 1;
}

function gravityQuery(settings) {
  const params = new URLSearchParams();
  for (const key of ["gravity_steps", "gravity_length", "gravity_lower", "gravity_upper", "gravity_minimum"]) {
    params.set(key, settings[key]);
  }
  params.set("gravity_weights", gravityTiers.map(tier => settings[`gravity_on_${tier}`]
    ? settings[`gravity_weight_${tier}`] : 0).join(","));
  return params;
}

function waveQuery(settings) {
  const params = gravityQuery(settings);
  for (const [key, value] of Object.entries(settings)) {
    if (key !== "palette" && !key.startsWith("gravity_")) params.set(key, value);
  }
  return params.toString();
}

function addGravityControls() {
  const group = byId("gravity-weights");
  for (const tier of gravityTiers) {
    const row = element("div", "gravity-weight");
    const label = element("label", "check");
    const enabled = document.createElement("input");
    Object.assign(enabled, {type: "checkbox", name: `gravity_on_${tier}`});
    label.append(enabled, tier);
    const weight = document.createElement("input");
    Object.assign(weight, {type: "number", name: `gravity_weight_${tier}`, min: 1, max: 999999999, required: true});
    weight.setAttribute("aria-label", tier + " 权重");
    row.append(label, weight);
    group.append(row);
  }
}

function readGravityControls(values, form) {
  for (const key of Object.keys(gravityDefaults)) {
    const input = form.elements.namedItem(key);
    values[key] = input.type === "checkbox" ? input.checked : Number(input.value);
  }
}

function initGravity() {
  addGravityControls();
  const layout = document.querySelector(".layout");
  const toggles = document.querySelectorAll("[data-gravity-toggle]");
  function sync() {
    for (const toggle of toggles) toggle.checked = state.gravityEnabled;
    layout.dataset.gravity = state.gravityEnabled ? "on" : "off";
    if (state.gravityEnabled) {
      layout.dataset.rail = "open";
      byId("analysis-toggle").setAttribute("aria-pressed", "true");
    }
  }
  sync();
  for (const toggle of toggles) toggle.addEventListener("change", () => {
    state.gravityEnabled = toggle.checked;
    sync();
    render();
    save();
  });
}

function gravityFor(level) {
  return level.gravity || state.data?.gravity?.[level.level];
}

const gravityNumber = value => value == null ? "N/A" : (value > 0 ? "+" : "") + value.toFixed(2);
const gravityPercent = value => value == null ? "N/A" : gravityNumber(value) + "%";

function renderGravity(level) {
  const panel = byId("gravity-panel");
  panel.hidden = !state.gravityEnabled;
  if (panel.hidden) return;
  const data = gravityFor(level);
  byId("gravity-frame").textContent = level.level;
  byId("gravity-score").textContent = gravityNumber(data?.weighted_score);
  byId("gravity-direction").textContent = data?.valid_tiers ? `按档数${data.conclusion}` : "N/A";
  byId("gravity-counts").textContent = data?.valid_tiers
    ? `向上 ${data.up_count}/${data.valid_tiers} · 向下 ${data.down_count}/${data.valid_tiers}` : "暂无可计算周期";
  const states = {"2": "极度超跌", "1": "偏低", "0": "贴合均线", "-1": "偏高", "-2": "极度超涨"};
  const unavailable = {below_chart: "低于图表周期", insufficient: "样本不足", disabled: "已关闭"};
  byId("gravity-rows").replaceChildren(...(data?.rows || []).map((row, index) => {
    const tr = document.createElement("tr");
    const title = element("th", "", row.period);
    title.scope = "row";
    title.style.color = gravityColor(index);
    title.title = row.status === "ok" ? `${states[row.direction_score]} · 权重 ${row.weight}` : unavailable[row.status];
    const rank = row.pct_rank == null ? "N/A" : row.pct_rank.toFixed(2) + "%";
    const display = [row.forward_ma5 == null ? "N/A" : format(row.forward_ma5),
      gravityPercent(row.bias_pct), gravityPercent(row.revert_pct), rank];
    if (row.direction_score === 2 || row.direction_score === -2) tr.dataset.score = row.direction_score;
    tr.append(title, ...display.map(value => element("td", "", value)));
    return tr;
  }));
}

function gravityColor(index) {
  return (state.theme === "dark" ? ["#84bdfd", "#63c8ae", "#efb874", "#ce9ef8", "#fb9bb7"]
    : ["#2163af", "#087c68", "#a85c14", "#8245ab", "#ad3a62"])[index];
}

class GravityProjection {
  constructor() {
    this.lines = [];
    this.pane = {zOrder: () => "top", renderer: () => ({draw: target => this.draw(target)})};
  }

  attached({chart, series, requestUpdate}) {
    this.scale = chart.timeScale();
    this.series = series;
    this.repaint = requestUpdate;
  }

  paneViews() { return [this.pane]; }

  setData(data, bars, boundaryGroups) {
    this.latest = bars.at(-1)?.time;
    this.lastIndex = bars.length - 1;
    this.bounds = boundaryGroups;
    this.lines = (data?.rows || []).flatMap((row, index) => row.forward_ma5 == null ? [] : [{...row, index}]);
    this.repaint();
  }

  autoscaleInfo(start, end) {
    if (!this.lines.length || this.lastIndex + 1 < start || this.lastIndex - 1 > end) return null;
    const prices = this.lines.map(row => row.forward_ma5);
    return {priceRange: {minValue: Math.min(...prices), maxValue: Math.max(...prices)}};
  }

  draw(target) {
    if (!this.lines.length || !this.latest) return;
    target.useMediaCoordinateSpace(({context, mediaSize}) => {
      const left = this.scale.timeToCoordinate(axisTime(this.latest));
      const {width, height} = mediaSize;
      if (left == null || left < 0 || width - left < 48) return;
      const occupied = boundaryLabelLayout(this.bounds, this.series, height).map(item => item.center);
      context.save();
      context.font = '11px "Microsoft YaHei", sans-serif';
      context.textBaseline = "middle";
      for (const tier of this.lines) {
        const y = this.series.priceToCoordinate(tier.forward_ma5);
        if (y == null || y < 0 || y > height) continue;
        const text = `${tier.period} · ${format(tier.forward_ma5)}`;
        const labelWidth = Math.ceil(context.measureText(text).width) + 12;
        // Stagger endpoints and keep the price-scale edge clear for defense labels.
        const limit = width - 8;
        const end = Math.min(limit, left + (width - left) * (.43 + .115 * tier.index));
        const labelX = Math.max(left + 4, Math.min(limit - labelWidth, end - labelWidth));
        context.strokeStyle = gravityColor(tier.index);
        context.setLineDash([4, 4]);
        context.beginPath();
        context.moveTo(left + 2, y + .5);
        context.lineTo(Math.max(end, left + 12), y + .5);
        context.stroke();
        if (labelX + labelWidth > limit) continue;
        const candidate = [0, -18, 18, -36, 36, -54, 54, -72, 72, -90, 90]
          .map(offset => y + offset).find(center => center > 9 && center < height - 9
            && occupied.every(other => Math.abs(other - center) >= 17));
        if (candidate === undefined) continue;
        occupied.push(candidate);
        context.setLineDash([]);
        if (Math.abs(candidate - y) > 1) {
          context.beginPath();
          context.moveTo(labelX, y);
          context.lineTo(labelX, candidate);
          context.stroke();
        }
        context.fillStyle = color("sheet");
        context.fillRect(labelX, candidate - 8, labelWidth, 16);
        context.fillStyle = gravityColor(tier.index);
        context.fillText(text, labelX + 6, candidate);
      }
      context.restore();
    });
  }
}
