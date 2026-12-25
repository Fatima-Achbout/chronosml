// Infrastructure: health of the services, predictive scaling, alerts.
import { t, has, counted, number, duration, language, alertText } from "./i18n.js";
import { lineChart } from "./charts.js";
import { h, api, settings, state, router, heading, periods, table, show, strip, marks, empty, LAG_LIMIT } from "./core.js";
import { platformMap, has3d } from "./scene.js";

const view = { period: "1h", data: null, map: null };
const setPeriod = (p) => { view.period = p; router.refresh(); };
export async function loadInfrastructure() {
  const [config, status, series] = await Promise.all([settings(), api("/api/status"), api("/api/series?period=" + view.period).catch(() => null)]);
  view.data = { config, status, series };
}
export async function loadAlerts() { view.data = { status: await api("/api/status") }; }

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
/** The 3D map is kept between two refreshes and drawn again only when a state or the language changes. */
function serviceMap(rows) {
  if (!has3d() || innerWidth < 720) return null;
  const key = language + rows.map((r) => r.name + r.kind).join();
  if (view.map?.key === key) return view.map.host;
  leaveMap();
  const host = h("div", { class: "map" });
  const stop = platformMap(host, rows, (name, kind) => {
    const row = rows.find((r) => r.name === name);
    const node = h("a", { class: "place " + kind, href: "#" + PLACES[name], title: role(name) }, h("b", {}, name),
      kind === "off" ? h("span", {}, t("s_off")) : kind !== "good" && state(kind, row.text));
    host.append(node);
    return node;
  });
  view.map = { key, host, stop };
  return host;
}

// ----------------------------------------------------------------- charts
const CHARTS = {
  rate: { format: (v) => number(v, 1) }, scoring_p99: { format: duration },
  lag: { format: (v) => number(v), limit: LAG_LIMIT }, replicas: { format: (v) => number(v, 1), limit: 4 },
};
function trend(name, series) {
  const host = h("div", { class: "chart" });
  return { node: h("div", {}, h("h3", {}, t("t_" + name)), h("p", {}, t(`t_${name}_d`)), host),
    draw: () => lineChart(host, { points: series.series[name], now: series.now, seconds: series.seconds, step: series.step, label: t("t_" + name), ...CHARTS[name] }) };
}
const trendsHead = () => h("div", { class: "head" }, h("h2", {}, t("trends")), periods(["15m", "1h", "24h", "7d"], view.period, setPeriod));
const noSeries = () => h("p", { class: "problem" }, t("err_metrics_unavailable"));

export function drawServices() {
  const { status, series } = view.data, rows = serviceRows(status), wrong = rows.filter((r) => r.kind !== "good").length;
  const charts = series ? ["rate", "scoring_p99", "lag", "replicas"].map((name) => trend(name, series)) : [];
  const map = serviceMap(rows);
  show(heading(wrong ? counted("plat_bad", wrong) : t("plat_ok"), t("plat_lead")),
    map && h("section", { class: "map-box" }, map, h("p", { class: "note" }, t("map_note"))),
    h("div", { class: "panel" }, table([[t("c_service")], [t("c_role")], [t("c_state")]], rows.map((r) =>
      h("tr", {}, h("td", {}, h("b", {}, r.name)), h("td", {}, role(r.name)), h("td", {}, state(r.kind, r.text)))))),
    h("section", {}, trendsHead(), series ? h("div", { class: "multiples" }, charts.map((c) => c.node)) : noSeries()));
  charts.forEach((c) => c.draw());
}

// ---------------------------------------------------------------- scaling
export function drawScaling() {
  const { status, series } = view.data, now = status.now || {}, missing = t("not_measured");
  const both = h("div", { class: "chart" }), charts = series ? ["replicas", "lag"].map((name) => trend(name, series)) : [];
  show(heading(now.replicas == null ? t("sc_title_none") : counted("sc_title", now.replicas), t("sc_lead")),
    strip([[t("f_rate"), now.rate == null ? missing : t("per_second", { n: number(now.rate, 1) })],
      [t("f_forecast"), now.forecast == null ? missing : t("per_second", { n: number(now.forecast, 1) })],
      [t("f_lag"), now.lag == null ? missing : number(now.lag)],
      [t("f_replicas"), now.replicas == null ? missing : t("sc_of", { n: number(now.replicas) })]]),
    h("section", {}, h("div", { class: "head" }, h("h2", {}, t("sc_chart")), periods(["15m", "1h", "24h", "7d"], view.period, setPeriod)),
      series ? h("div", { class: "panel" }, h("p", { class: "note" }, t("sc_chart_note")), both,
        marks([["", t("key_rate")], ["dash", t("key_forecast")]])) : noSeries()),
    series && h("section", {}, h("div", { class: "multiples" }, charts.map((c) => c.node))),
    h("section", {}, h("h2", {}, t("sc_rule")), h("ul", { class: "plain" }, ["sc_rule1", "sc_rule2", "sc_rule3", "sc_rule4"].map((k) => h("li", {}, t(k)))),
      h("p", {}, h("a", { class: "button", href: "#demo-spike" }, t("see_spike")))));
  if (!series) return;
  const { rate, forecast } = series.series;
  lineChart(both, { lines: [[rate, "", t("rate").toLowerCase()], [forecast, "forecast", t("forecast").toLowerCase()]], now: series.now, step: series.step,
    format: (v) => number(v, 1), label: t("sc_chart"), axis: { from: series.now - series.seconds, to: series.now + 300, ticks: undefined, text: undefined } });
  charts.forEach((c) => c.draw());
}

// ----------------------------------------------------------------- alerts
/** Severity of each rule of observability/alerts/chronosml-rules.yml. */
const RULES = { ChronosmlTargetDown: "critical", ModelInfoMissing: "critical", InferenceHighErrorRate: "warning", ConsumerLagHigh: "warning",
  ForecastStale: "warning", ForecastInvalid: "warning", DriftDetected: "warning", DataQualityAlert: "warning", ModelPerformanceDegraded: "warning",
  DriftMonitorStale: "warning", PromotionBlocked: "warning", InferenceLatencyP99AboveObjective: "info", DeadLetterEventsIncreasing: "info" };
const KINDS = { critical: "bad", warning: "warn", info: "off" };
export function drawAlerts() {
  const { alerts } = view.data.status, firing = new Set((alerts || []).map((a) => a.name));
  show(heading(alerts === null ? t("al_unknown") : alerts.length ? counted("al_title", alerts.length) : t("al_none"), t("al_lead")),
    alerts === null ? h("p", { class: "problem" }, t("err_metrics_unavailable"))
      : alerts.length ? h("div", { class: "panel" }, h("ul", { class: "alerts" }, alerts.map((a) => {
        const [title, help] = alertText(a.name);
        return h("li", {}, state(KINDS[a.severity] || "off", ""), h("div", {}, h("strong", {}, title),
          h("p", {}, help, a.service ? ` (${t("of_service", { name: a.service })})` : "")));
      }))) : h("div", { class: "panel" }, empty(t("al_none"), t("al_none_help"))),
    h("section", {}, h("h2", {}, t("al_rules", { n: number(Object.keys(RULES).length) })), h("p", { class: "note" }, t("al_rules_note")),
      table([[t("al_rule")], [t("al_level")], [t("al_action")], [t("c_state")]], Object.entries(RULES).map(([name, level]) => {
        const [title, help] = alertText(name);
        return h("tr", {}, h("td", {}, h("b", {}, title)), h("td", {}, state(KINDS[level], t("lv_" + level))), h("td", { class: "wide" }, help),
          h("td", {}, alerts === null ? t("not_measured") : firing.has(name) ? state("bad", t("al_on")) : state("good", t("al_off"))));
      }))));
}
