// Infrastructure: health of the services, predictive scaling, alerts.
import { t, has, counted, number, percent, duration, language, alertText } from "./i18n.js";
import { lineChart } from "./charts.js";
import { h, api, settings, state, router, heading, periods, table, show, empty, LAG_LIMIT, waiting, panel, board, kpis, chartBox, legend, cells } from "./core.js";
import { platformMap, has3d } from "./scene.js";

const view = { period: "1h", data: null, map: null }, PERIODS = ["15m", "1h", "24h", "7d"], PER_COPY = 100;
const choosePeriod = () => periods(PERIODS, view.period, (p) => { view.period = p; router.refresh(); });
export async function loadInfrastructure() {
  const [config, status, series, history] = await Promise.all([settings(), api("/api/status"), ...["series", "history"].map((name) => api(`/api/${name}?period=${view.period}`).catch(() => null))]);
  view.data = { config, status, series, history };
}

/** One row per service: its state, from the measurements and from the answers of the services themselves. */
export function serviceRows(status) {
  const rows = (status.services || []).map((s) => {
    const kind = s.up === s.total ? "good" : s.up ? "warn" : "bad";
    return { name: s.service, kind, text: s.total > 1 ? t("s_partial", s) : t(s.up ? "s_up" : "s_down") };
  });
  const detection = rows.find((r) => r.name === "inference-api");
  if (!detection) rows.push({ name: "inference-api", kind: status.inference.ready ? "good" : status.inference.reachable ? "warn" : "bad",
    text: t(status.inference.ready ? "s_up" : status.inference.reachable ? "s_not_ready" : "s_down") });
  else if (!status.inference.ready && detection.kind === "good") Object.assign(detection, { kind: "warn", text: t("s_not_ready") });
  if (!rows.some((r) => r.name === "postgres")) rows.push({ name: "postgres", kind: status.database ? "good" : "bad", text: t(status.database ? "s_up" : "s_down") });
  const queue = status.inference.checks?.redpanda;
  if (queue && !rows.some((r) => r.name === "redpanda")) rows.push({ name: "redpanda", kind: queue === "ok" ? "good" : "bad", text: t(queue === "ok" ? "s_up" : "s_down") });
  if (!status.services) rows.push({ name: "victoriametrics", kind: "bad", text: t("s_down") });
  return rows.sort((a, b) => a.name.localeCompare(b.name));
}
const role = (name) => { const key = "r_" + name.replaceAll("-", "_"); return has(key) ? t(key) : ""; };

// -------------------------------------------------------------------- map
/** The page that shows the work of each service. */
const PLACES = { producer: "live", redpanda: "scaling", "inference-api": "performance", postgres: "decisions", console: "services",
  victoriametrics: "services", forecaster: "scaling", "keda-operator": "scaling" };
export function leaveMap() { view.map?.stop(); view.map = null; }
/** The figure written on each service of the map. */
function figures({ now, inference }, flagged) {
  const known = (value, write) => (value == null ? "" : write(value));
  return { producer: known(now?.rate, (n) => t("per_second", { n: number(n, 1) })), redpanda: known(now?.lag, (n) => t("map_lag", { n: number(n) })), "inference-api": known(now?.replicas, (n) => counted("map_copies", n)),
    postgres: known(flagged, (n) => t("map_flagged", { n: number(n) })), console: known(inference.model_version, (version) => t("ov_version", { version })), victoriametrics: known(now?.scoring_p99, (v) => "p99 " + duration(v)),
    forecaster: known(now?.forecast, (n) => t("map_forecast", { n: t("per_second", { n: number(n, 1) }) })), "keda-operator": known(now?.replicas, (n) => t("ratio", { a: number(n), b: 4 })) };
}
/** The 3D map is kept between two refreshes: only its figures change, unless a state or the language does. */
export function serviceMap(rows, status, flagged) {
  if (!has3d() || innerWidth < 720) return null;
  const key = language + rows.map((r) => r.name + r.kind).join(), values = figures(status, flagged);
  if (view.map?.key !== key) {
    leaveMap();
    const host = h("div", { class: "map" }), notes = {}, moment = {};
    const stop = platformMap(host, rows, (name, kind) => {
      notes[name] = h("span", {});
      const node = h("a", { class: "place " + kind, href: "#" + PLACES[name], title: role(name) }, h("b", {}, name), kind === "off" ? h("span", {}, t("s_off")) : kind === "good" ? notes[name] : state(kind, rows.find((r) => r.name === name).text));
      host.append(node);
      return node;
    }, () => moment);
    view.map = { key, host, stop, notes, moment };
  }
  for (const [name, note] of Object.entries(view.map.notes)) note.textContent = values[name];
  Object.assign(view.map.moment, { rate: status.now?.rate ?? 0, replicas: status.now?.replicas, flagged: flagged ?? 1 });
  return view.map.host;
}

// ----------------------------------------------------------------- charts
const CHARTS = {
  rate: { format: (v) => number(v, 1) }, scoring_p99: { format: duration },
  lag: { format: (v) => number(v), limit: LAG_LIMIT }, replicas: { format: (v) => number(v, 1), limit: 4 },
};
function trend(name, series, span) {
  const host = chartBox();
  return { node: panel(span, t("t_" + name), host),
    draw: () => lineChart(host, { points: series.series[name], now: series.now, seconds: series.seconds, step: series.step, label: t("t_" + name), ...CHARTS[name] }) };
}
/** Measured rate against the forecast, and with `capacity` what the copies in service can take. */
export function trafficLines(series, { capacity = false, height } = {}) {
  const host = chartBox(), { rate, forecast, replicas } = series.series, lines = [[rate, "", t("rate").toLowerCase()], [forecast, "forecast", t("forecast").toLowerCase()]];
  if (capacity) lines.unshift([replicas.map(([at, n]) => [at, n * PER_COPY]), "capacity", t("capacity").toLowerCase()]);
  return { node: [host, legend([["is-blue", t("key_rate")], ["dash", t("key_forecast")], ...(capacity ? [["capacity", t("capacity")]] : [])])],
    draw: () => lineChart(host, { lines, now: series.now, step: series.step, height: height ?? 230, format: (v) => number(v, 1), label: t("ch_traffic"), axis: { from: series.now - series.seconds, to: series.now + 300 } }) };
}
const noSeries = () => panel(12, t("ch_traffic"), empty(t("none"), t("err_metrics_unavailable")));

export function drawServices() {
  const { status, series, history } = view.data, rows = serviceRows(status), wrong = rows.filter((r) => r.kind !== "good").length;
  const charts = series ? ["rate", "scoring_p99", "lag", "replicas"].map((name) => trend(name, series, 6)) : [], map = serviceMap(rows, status);
  const mean = (points) => points.reduce((sum, p) => sum + p[1], 0) / points.length;
  show(heading(t("nav_services"), wrong ? state("warn", counted("plat_bad", wrong)) : state("good", t("plat_ok")), choosePeriod()),
    board(map && panel(12, t("ch_map"), map),
      panel(12, t("ch_uptime"), h("ul", { class: "rows" }, rows.map((r) => {
        const points = history?.services[r.name];
        return h("li", { title: role(r.name) }, h("b", {}, r.name), state(r.kind, r.text), !points?.length ? h("span", { class: "note" }, t("s_off")) : cells(points, history, (v) => (v >= 0.999 ? "good" : v > 0 ? "warn" : "bad")), h("span", { class: "num" }, points?.length ? percent(mean(points)) : ""));
      }))),
      series ? charts.map((c) => c.node) : noSeries()));
  charts.forEach((c) => c.draw());
}

// ---------------------------------------------------------------- scaling
export function drawScaling() {
  const { status, series } = view.data, now = status.now || {}, missing = t("not_measured"), line = (name) => series?.series[name].map((p) => p[1]);
  const traffic = series && trafficLines(series, { capacity: true, height: 290 }), charts = series ? ["replicas", "lag"].map((name) => trend(name, series, 6)) : [];
  const rate = (n) => (n == null ? missing : t("per_second", { n: number(n, 1) })), change = now.rate && now.forecast != null ? now.forecast / now.rate - 1 : null, room = now.replicas ? now.rate / (now.replicas * PER_COPY) : null;
  const copies = h("div", { class: "copies big", "aria-hidden": "true" }, [0, 1, 2, 3].map((k) => h("i", { class: k < (now.replicas ?? 0) ? "is-review" : "" })));
  show(heading(t("nav_scaling"), waiting(status) ? state("warn", t("ov_waiting", { n: number(waiting(status)) })) : now.lag == null ? null : state("good", t("sc_ok")), choosePeriod()),
    kpis([[t("f_rate"), rate(now.rate), { spark: line("rate") }], [t("f_forecast"), rate(now.forecast), { spark: line("forecast"), style: "is-forecast", help: change === null ? null : (change > 0 ? "+" : "") + percent(change) }],
      [t("f_lag"), now.lag == null ? missing : number(now.lag), { spark: line("lag") }], [t("k_load"), room === null ? missing : percent(room), { help: t("k_load_help") }]]),
    board(series ? panel(8, t("ch_traffic"), traffic.node) : noSeries(),
      series && panel(4, t("f_replicas"), [h("p", { class: "huge" }, now.replicas == null ? missing : t("ratio", { a: number(now.replicas), b: 4 })), copies]),
      charts.map((c) => c.node)));
  [traffic, ...charts].forEach((c) => c?.draw());
}

// ----------------------------------------------------------------- alerts
/** Severity of each rule of observability/alerts/chronosml-rules.yml. */
const RULES = { ChronosmlTargetDown: "critical", ModelInfoMissing: "critical", InferenceHighErrorRate: "warning", ConsumerLagHigh: "warning",
  ForecastStale: "warning", ForecastInvalid: "warning", DriftDetected: "warning", DataQualityAlert: "warning", ModelPerformanceDegraded: "warning",
  DriftMonitorStale: "warning", PromotionBlocked: "warning", InferenceLatencyP99AboveObjective: "info", DeadLetterEventsIncreasing: "info" };
const KINDS = { critical: "bad", warning: "warn", info: "off" };
export function drawAlerts() {
  const { status: { alerts }, history } = view.data, firing = new Set((alerts || []).map((a) => a.name)), count = (level) => (alerts === null ? t("not_measured") : number(alerts.filter((a) => a.severity === level).length));
  const raised = history && Object.values(history.alerts).filter((points) => points.length).length;
  show(heading(t("nav_alerts"), alerts === null ? state("off", t("al_unknown")) : alerts.length ? state("warn", counted("al_title", alerts.length)) : state("good", t("al_none")), choosePeriod()),
    kpis([...["critical", "warning", "info"].map((level) => [t("lv_" + level), count(level)]), [t("k_raised"), history ? t("ratio", { a: raised, b: Object.keys(RULES).length }) : t("not_measured")]]),
    board(alerts?.length > 0 && panel(12, t("al_now"), h("ul", { class: "alerts" }, alerts.map((a) => {
      const [title, help] = alertText(a.name);
      return h("li", {}, state(KINDS[a.severity] || "off", ""), h("div", {}, h("strong", {}, title), h("p", {}, help, a.service ? ` (${a.service})` : "")));
    }))),
    panel(12, t("al_rules"), h("ul", { class: "rows alarm" }, Object.entries(RULES).map(([name, level]) => {
      const [title, help] = alertText(name), points = history?.alerts[name];
      return h("li", { title: help }, h("b", {}, title), state(KINDS[level], t("lv_" + level)), history && cells(points, history, () => KINDS[level] === "off" ? "warn" : KINDS[level]),
        alerts === null ? h("span", {}, t("not_measured")) : firing.has(name) ? state("bad", t("al_on")) : state("good", t("al_off")));
    })))));
}
