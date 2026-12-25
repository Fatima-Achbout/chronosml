// Charts drawn with SVG. Times are in seconds since 1970.
import { t, clock, day, number, score } from "./i18n.js";

const NS = "http://www.w3.org/2000/svg";
export function svg(name, attributes = {}, ...children) {
  const node = document.createElementNS(NS, name);
  for (const [key, value] of Object.entries(attributes)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

/** Round values from 0 that cover `max`, about `count` of them. */
export function niceTicks(max, count = 3) {
  if (!(max > 0)) return [0, 1];
  const raw = max / count, power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw - 1e-12);
  const ticks = [];
  for (let i = 0; i === 0 || ticks[i - 1] < max - 1e-12; i++) ticks.push(Number((i * step).toPrecision(12)));
  return ticks;
}

const STEPS = [60, 120, 300, 600, 900, 1800, 3600, 7200, 14400, 21600, 43200, 86400, 172800];
export function timeTicks(from, to, width) {
  const wanted = (to - from) / Math.max(2, Math.floor(width / 105));
  const step = STEPS.find((s) => s >= wanted) || STEPS.at(-1);
  const offset = new Date(from * 1000).getTimezoneOffset() * 60;
  const ticks = [];
  for (let x = Math.ceil((from - offset) / step) * step + offset; x <= to; x += step) ticks.push(x);
  return ticks;
}

/** Splits a series where measurements are missing, so that a gap stays visible as a gap. */
export function segments(points, step) {
  const result = [];
  let last = -Infinity;
  for (const point of points) {
    if (point[0] - last > step * 2.5) result.push([]);
    result.at(-1).push(point);
    last = point[0];
  }
  return result;
}

const nearest = (points, x, limit) => {
  let best = null;
  for (const p of points) if (!best || Math.abs(p[0] - x) < Math.abs(best[0] - x)) best = p;
  return best && Math.abs(best[0] - x) <= limit ? best : null;
};

function addSeries(root, points, step, x, y, name) {
  for (const part of segments(points, step)) {
    if (part.length === 1) root.append(svg("circle", { class: "dot", cx: x(part[0][0]), cy: y(part[0][1]), r: 2 }));
    else root.append(svg("path", { class: "line " + name, d: "M" + part.map((p) => `${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join("L") }));
  }
}

function addHover(host, root, area, onMove) {
  const cross = svg("line", { class: "cross", y1: area.top, y2: area.bottom, visibility: "hidden" });
  const tip = document.createElement("div");
  tip.className = "tip";
  tip.hidden = true;
  const hide = () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); };
  root.addEventListener("pointermove", (event) => {
    const box = root.getBoundingClientRect(), px = event.clientX - box.left;
    if (px < area.left || px > area.right) return hide();
    const lines = onMove(px, event.target);
    if (!lines) return hide();
    tip.replaceChildren(...lines.map(([strong, label]) => {
      const row = document.createElement("div"), bold = document.createElement("b");
      bold.textContent = strong;
      row.append(bold, label ? " " + label : "");
      return row;
    }));
    cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
    tip.hidden = false;
    const left = px + 16 + tip.offsetWidth > box.width ? px - tip.offsetWidth - 16 : px + 16;
    tip.style.left = Math.max(0, left) + "px";
    tip.style.top = Math.max(0, event.clientY - box.top - tip.offsetHeight - 8) + "px";
  });
  root.addEventListener("pointerleave", hide);
  root.append(cross);
  host.append(tip);
}

/**
 * The timeline: scores above, rate below, on the same clock. The right part is the next five minutes,
 * where only the forecast exists.
 */
export function timeline(host, { live, series, now, seconds, step, threshold, label, open }) {
  const width = Math.max(300, host.clientWidth), left = 40, right = width - 12;
  const from = now - seconds, to = now + 300;
  const top = 26, middle = 236, loadTop = 290, bottom = 392, height = 420;
  const x = (v) => left + ((v - from) / (to - from)) * (right - left);
  const yScore = (v) => middle - v * (middle - top);
  const inside = (points) => points.filter((p) => p[0] >= from && p[0] <= to);
  const rate = inside(series?.rate || []), forecast = inside(series?.forecast || []);
  const ticks = niceTicks(Math.max(1, ...rate.map((p) => p[1]), ...forecast.map((p) => p[1])), 2);
  const yLoad = (v) => bottom - (v / ticks.at(-1)) * (bottom - loadTop);
  const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img", "aria-label": label });

  root.append(
    svg("rect", { class: "future", x: x(now), y: top, width: right - x(now), height: middle - top }),
    svg("rect", { class: "future", x: x(now), y: loadTop, width: right - x(now), height: bottom - loadTop }));
  for (const v of [0, 0.5, 1]) {
    root.append(svg("line", { class: "grid", x1: left, x2: right, y1: yScore(v), y2: yScore(v) }),
      svg("text", { x: left - 8, y: yScore(v) + 4, "text-anchor": "end" }, number(v, 1)));
  }
  for (const v of ticks) {
    root.append(svg("line", { class: "grid", x1: left, x2: right, y1: yLoad(v), y2: yLoad(v) }),
      svg("text", { x: left - 8, y: yLoad(v) + 4, "text-anchor": "end" }, number(v, 1)));
  }
  for (const v of timeTicks(from, to, right - left)) {
    if (x(v) > left + 14 && x(v) < right - 14) root.append(svg("text", { x: x(v), y: bottom + 22, "text-anchor": "middle" }, clock(v * 1000, false)));
  }
  root.append(svg("text", { class: "strong", x: left, y: loadTop - 14 }, t("chart_load")));

  for (const [at, value] of live.others) {
    const time = Date.parse(at) / 1000;
    if (time >= from) root.append(svg("circle", { class: "dot", cx: x(Math.min(time, now)), cy: yScore(value), r: 2.5 }));
  }
  root.append(svg("line", { class: "limit", x1: left, x2: right, y1: yScore(threshold), y2: yScore(threshold) }),
    svg("text", { x: right, y: yScore(threshold) - 6, "text-anchor": "end" }, t("threshold_short", { value: number(threshold, 2) })));
  addSeries(root, forecast, step, x, yLoad, "forecast");
  addSeries(root, rate, step, x, yLoad, "rate");
  root.append(svg("line", { class: "nowline", x1: x(now), x2: x(now), y1: top - 6, y2: bottom }));
  const room = right - x(now) > 70;
  root.append(svg("text", { class: "strong", x: x(now) - 6, y: top - 10, "text-anchor": "end" }, t("now")));
  if (room) root.append(svg("text", { x: x(now) + 6, y: top - 10 }, t("next5")));
  const flags = new Map();
  for (const item of live.alerts.toReversed()) {
    const time = Date.parse(item.created_at) / 1000;
    if (time < from) continue;
    const cx = x(Math.min(time, now)), cy = yScore(item.fraud_score);
    const mark = svg("path", { class: "flag", d: `M${cx},${cy - 7}l7,7l-7,7l-7,-7z`, onclick: () => open(item) });
    flags.set(mark, item);
    root.append(mark);
  }
  host.replaceChildren(root);
  addHover(host, root, { left, right, top, bottom }, (px, target) => {
    const item = flags.get(target);
    if (item) return [[score(item.fraud_score), t("c_score").toLowerCase()], [clock(item.created_at), item.transaction_id.slice(0, 8)]];
    const time = from + ((px - left) / (right - left)) * (to - from);
    const a = nearest(rate, time, step * 2), b = nearest(forecast, time, step * 2);
    const lines = [[clock(time * 1000), ""]];
    if (a) lines.push([number(a[1], 1), t("rate").toLowerCase()]);
    if (b) lines.push([number(b[1], 1), t("forecast").toLowerCase()]);
    return lines;
  });
}

/**
 * One or several measurements on the same axis, with an optional limit line. `lines` is a list of [points, style, name].
 * The clock is the default axis; `axis` = { from, to, ticks, text } replaces it. Returns seek(x), which veils what comes after x.
 */
export function lineChart(host, { points, lines = [[points, "", ""]], now, seconds, step, limit, format, label, axis, height = 174 }) {
  if (!lines.some(([p]) => p.length)) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = t("none");
    host.replaceChildren(empty);
    return () => {};
  }
  const width = Math.max(240, host.clientWidth), left = 58, right = width - 10, top = 12, bottom = height - 26;
  const from = axis?.from ?? now - seconds, to = axis?.to ?? now, span = to - from;
  const inside = lines.map(([p, style, name]) => [p.filter((q) => q[0] >= from && q[0] <= to), style, name]);
  const ticks = niceTicks(Math.max(...inside.flatMap(([p]) => p.map((q) => q[1])), limit ?? 0) || 1, 3);
  const x = (v) => left + ((v - from) / span) * (right - left);
  const y = (v) => bottom - (v / ticks.at(-1)) * (bottom - top);
  const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img", "aria-label": label });
  for (const v of ticks) {
    root.append(svg("line", { class: "grid", x1: left, x2: right, y1: y(v), y2: y(v) }),
      svg("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end" }, format(v)));
  }
  const times = axis?.text ?? ((v) => (span > 90000 ? day(v * 1000).split(/[ ,] ?\d\d:/)[0] : clock(v * 1000, false)));
  for (const v of axis?.ticks ?? timeTicks(from, to, right - left)) {
    if (axis?.ticks || (x(v) > left + 14 && x(v) < right - 14)) root.append(svg("text", { x: x(v), y: bottom + 20, "text-anchor": x(v) > right - 14 ? "end" : "middle" }, times(v)));
  }
  if (now !== undefined && to > now) root.append(svg("line", { class: "nowline", x1: x(now), x2: x(now), y1: top, y2: bottom }));
  if (limit !== undefined) {
    root.append(svg("line", { class: "limit", x1: left, x2: right, y1: y(limit), y2: y(limit) }),
      svg("text", { x: right, y: y(limit) - 6, "text-anchor": "end" }, t("goal", { value: format(limit) })));
  }
  for (const [p, style] of inside) addSeries(root, p, step, x, y, style);
  const veil = svg("rect", { class: "veil", x: right + 3, y: top - 6, width: 0, height: bottom - top + 5 });
  root.append(veil);
  host.replaceChildren(root);
  addHover(host, root, { left, right, top, bottom }, (px) => {
    const at = from + ((px - left) / (right - left)) * span;
    const found = inside.map(([p, , name]) => [nearest(p, at, step * 2), name]).filter(([p]) => p);
    return found.length ? [...found.map(([p, name]) => [format(p[1]), name]), [axis?.text ? axis.text(at) : span > 86400 ? day(at * 1000) : clock(at * 1000), ""]] : null;
  });
  return (v) => { veil.setAttribute("x", x(v)); veil.setAttribute("width", Math.max(0, right + 3 - x(v))); };
}

// ------------------------------------------------------- bars and shapes
const dayStart = (v, span) => (span > 90000 ? day(v * 1000).split(/[ ,] ?\d\d:/)[0] : clock(v * 1000, false));
/** A path with the two upper corners rounded: the end of a bar that carries the value. */
const bar = (x, y, w, h, cls) => { const r = Math.min(3, w / 2, h); return svg("path", { class: cls, d: `M${x},${y + h}v${-(h - r)}q0,${-r} ${r},${-r}h${w - 2 * r}q${r},0 ${r},${r}v${h - r}z` }); };
/** Stacked bars over time. `stacks` is a list of [values, style, name], from the bottom to the top. */
export function columns(host, { from, step, stacks, label, height = 210, axis }) {
  const count = stacks[0][0].length, width = Math.max(240, host.clientWidth), left = 44, right = width - 6, top = 12, bottom = height - 26, span = count * step;
  const sums = Array.from({ length: count }, (_, k) => stacks.reduce((total, [values]) => total + values[k], 0));
  const ticks = niceTicks(Math.max(...sums, 1), 3).filter((v) => Number.isInteger(v)), high = Math.max(ticks.at(-1), ...sums), slot = (right - left) / count, gap = slot > 6 ? 2 : 0.5;
  const y = (v) => bottom - (v / high) * (bottom - top), x = (v) => left + ((v - from) / span) * (right - left);
  const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img", "aria-label": label });
  for (const v of ticks) root.append(svg("line", { class: "grid", x1: left, x2: right, y1: y(v), y2: y(v) }), svg("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end" }, number(v)));
  for (const v of timeTicks(from, from + span, right - left)) if (x(v) > left + 14 && x(v) < right - 14) root.append(svg("text", { x: x(v), y: bottom + 20, "text-anchor": "middle" }, dayStart(v, span)));
  const wide = Math.min(slot - gap, 42);
  for (let k = 0; k < count; k++) {
    let base = bottom;
    stacks.forEach(([values, style]) => {
      if (!values[k]) return;
      const tall = Math.max(2, (values[k] / high) * (bottom - top));
      root.append(bar(left + k * slot + (slot - wide) / 2, base - tall, wide, Math.max(1, tall - (base < bottom ? 1.5 : 0)), style));
      base -= tall;
    });
  }
  host.replaceChildren(root);
  addHover(host, root, { left, right, top, bottom }, (px) => {
    const k = Math.min(count - 1, Math.floor((px - left) / slot)), at = from + k * step;
    return [[`${span > 86400 ? day(at * 1000) : clock(at * 1000, step < 60)}`, ""], ...stacks.map(([values, , name]) => [number(values[k]), name])];
  });
}
/** Counts by score, on a logarithmic scale: a handful of frauds stays visible next to thousands of payments. */
export function histogram(host, { series, threshold, label, height = 230 }) {
  const bins = series[0][0].length, width = Math.max(240, host.clientWidth), left = 58, right = width - 8, top = 22, bottom = height - 26;
  const powers = Math.max(1, Math.ceil(Math.log10(Math.max(...series.flatMap(([v]) => v), 1)))), y = (v) => bottom - ((v > 0 ? Math.log10(v) + 0.25 : 0) / (powers + 0.25)) * (bottom - top);
  const x = (v) => left + v * (right - left), slot = (right - left) / bins, root = svg("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img", "aria-label": label });
  for (let p = 0; p <= powers; p++) root.append(svg("line", { class: "grid", x1: left, x2: right, y1: y(10 ** p), y2: y(10 ** p) }), svg("text", { x: left - 8, y: y(10 ** p) + 4, "text-anchor": "end" }, number(10 ** p)));
  root.append(svg("line", { class: "grid", x1: left, x2: right, y1: bottom, y2: bottom }));
  for (const v of [0, 0.25, 0.5, 0.75, 1]) root.append(svg("text", { x: x(v), y: bottom + 20, "text-anchor": v === 1 ? "end" : v ? "middle" : "start" }, number(v, 2)));
  const wide = Math.max(1.5, (slot - 4) / series.length);
  for (let k = 0; k < bins; k++) series.forEach(([values, style], n) => { if (values[k]) root.append(bar(x(k / bins) + 2 + n * wide, y(values[k]), Math.max(1, wide - 1), bottom - y(values[k]), style)); });
  root.append(svg("line", { class: "limit", x1: x(threshold), x2: x(threshold), y1: top - 6, y2: bottom }), svg("text", { x: x(threshold) + 6, y: top - 8 }, t("threshold_short", { value: number(threshold, 2) })));
  host.replaceChildren(root);
  addHover(host, root, { left, right, top, bottom }, (px) => {
    const k = Math.min(bins - 1, Math.floor((px - left) / slot));
    return [[`${number(k / bins, 2)} – ${number((k + 1) / bins, 2)}`, t("c_score").toLowerCase()], ...series.map(([values, , name]) => [number(values[k]), name])];
  });
}
/** A small line without an axis, for a figure of the moment. */
export function spark(values, style = "is-blue") {
  const shown = values.length > 2 ? values : [0, 0, 0], high = Math.max(...shown, 1e-9), last = shown.length - 1;
  const line = "M" + shown.map((v, k) => `${((k / last) * 100).toFixed(2)},${(27 - (v / high) * 24).toFixed(2)}`).join("L");
  return svg("svg", { class: "spark " + style, viewBox: "0 0 100 28", preserveAspectRatio: "none", "aria-hidden": "true" }, svg("path", { class: "under", d: line + "L100,28L0,28Z" }), svg("path", { class: "over", d: line }));
}
const polar = (cx, cy, r, turn) => [cx + r * Math.sin(turn * 2 * Math.PI), cy - r * Math.cos(turn * 2 * Math.PI)].map((v) => v.toFixed(2)).join();
const arc = (r, from, to, style, cx, cy) => svg("path", { class: "arc " + style, d: `M${polar(cx, cy, r, from)}A${r},${r} 0 ${to - from > 0.5 ? 1 : 0} 1 ${polar(cx, cy, r, to)}` });
/** A ring of parts [value, style], with a figure in its centre. */
export function ring(parts, figure, caption, label) {
  const total = parts.reduce((sum, [v]) => sum + v, 0), root = svg("svg", { class: "ring", viewBox: "0 0 200 200", role: "img", "aria-label": label }), gap = parts.filter(([v]) => v).length > 1 ? 0.004 : 0.0002;
  let at = 0;
  if (!total) root.append(arc(82, 0, 0.9999, "is-none", 100, 100));
  for (const [value, style] of parts) { const share = value / (total || 1); if (value) root.append(arc(82, at + gap, Math.max(at + gap + 0.002, at + share - gap), style, 100, 100)); at += share; }
  root.append(svg("text", { class: "figure", x: 100, y: 105, "text-anchor": "middle" }, figure), svg("text", { x: 100, y: 128, "text-anchor": "middle" }, caption));
  return root;
}
/** Half a dial from 0 to 1. `marks` is a list of [value, text]. */
export function gauge(value, { style, marks = [], figure, caption, label }) {
  const root = svg("svg", { class: "gauge", viewBox: "0 0 260 158", role: "img", "aria-label": label }), turn = (v) => -0.25 + Math.min(1, Math.max(0, v)) * 0.5;
  root.append(arc(96, turn(0), turn(1), "is-none", 130, 132));
  if (value > 0) root.append(arc(96, turn(0), turn(Math.max(0.006, value)), style, 130, 132));
  for (const [at, text] of marks) {
    const [x1, y1] = polar(130, 132, 84, turn(at)).split(","), [x2, y2] = polar(130, 132, 110, turn(at)).split(","), [x, y] = polar(130, 132, 119, turn(at)).split(",");
    root.append(svg("line", { class: "nowline", x1, y1, x2, y2 }), svg("text", { x, y: Number(y) + 3, "text-anchor": at < 0.45 ? "end" : at > 0.55 ? "start" : "middle" }, text));
  }
  root.append(svg("text", { class: "figure", x: 130, y: 122, "text-anchor": "middle" }, figure), svg("text", { x: 130, y: 146, "text-anchor": "middle" }, caption));
  return root;
}
/** Bars on both sides of zero, one for each [name, value]. */
export function profile(host, { rows, label, height = 190 }) {
  const width = Math.max(240, host.clientWidth), left = 30, right = width - 4, top = 8, bottom = height - 22, high = Math.max(4, ...rows.map(([, v]) => Math.abs(v) || 0)), slot = (right - left) / rows.length;
  const y = (v) => (top + bottom) / 2 - (v / high) * ((bottom - top) / 2), root = svg("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img", "aria-label": label });
  for (const v of [-high, 0, high]) root.append(svg("line", { class: v ? "grid" : "cross", x1: left, x2: right, y1: y(v), y2: y(v) }), svg("text", { x: left - 6, y: y(v) + 4, "text-anchor": "end" }, number(v)));
  rows.forEach(([name, v], k) => {
    if (Number.isFinite(v)) root.append(svg("rect", { class: Math.abs(v) >= 3 ? "is-fraud" : "is-blue", x: left + k * slot + 1.5, width: Math.max(1, slot - 3), y: Math.min(y(0), y(v)), height: Math.max(1, Math.abs(y(v) - y(0))), rx: 1.5 }));
    if (slot > 24 || k % 3 === 0) root.append(svg("text", { x: left + (k + 0.5) * slot, y: height - 6, "text-anchor": "middle" }, name));
  });
  host.replaceChildren(root);
  addHover(host, root, { left, right, top, bottom }, (px) => { const [name, v] = rows[Math.min(rows.length - 1, Math.floor((px - left) / slot))]; return [[number(v, 2), name]]; });
}
