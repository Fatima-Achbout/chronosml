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
export function lineChart(host, { points, lines = [[points, "", ""]], now, seconds, step, limit, format, label, axis }) {
  if (!lines.some(([p]) => p.length)) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = t("none");
    host.replaceChildren(empty);
    return () => {};
  }
  const width = Math.max(260, host.clientWidth), left = 58, right = width - 10, top = 12, bottom = 148;
  const from = axis?.from ?? now - seconds, to = axis?.to ?? now, span = to - from;
  const inside = lines.map(([p, style, name]) => [p.filter((q) => q[0] >= from && q[0] <= to), style, name]);
  const ticks = niceTicks(Math.max(...inside.flatMap(([p]) => p.map((q) => q[1])), limit ?? 0) || 1, 3);
  const x = (v) => left + ((v - from) / span) * (right - left);
  const y = (v) => bottom - (v / ticks.at(-1)) * (bottom - top);
  const root = svg("svg", { viewBox: `0 0 ${width} 174`, height: 174, role: "img", "aria-label": label });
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
