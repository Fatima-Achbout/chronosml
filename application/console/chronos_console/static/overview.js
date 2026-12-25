// Overview: the figures of the moment, the frauds found, and the platform at work.
import { t, counted, number, percent, duration } from "./i18n.js";
import { lineChart } from "./charts.js";
import { h, api, settings, router, heading, state, show, waiting, panel, board, kpis, periods, table, decisionRow, empty, fate, outcomes, scoreChart, chartBox, legend, open } from "./core.js";
import { serviceRows, serviceMap, leaveMap, trafficLines } from "./infrastructure.js";

const view = { period: "1h", data: null };
export const leaveOverview = leaveMap;
export async function loadOverview() {
  const [config, status, stats, live, model, series] = await Promise.all([settings(), api("/api/status"), ...["stats?period=" + view.period, "live?period=1h", "model?period=24h", "series?period=" + view.period]
    .map((path) => api("/api/" + path).catch(() => null))]);
  view.data = { config, status, stats, live, model, series };
}
/** One line per dimension of the platform: its state, and the page that shows it. */
function dimensions({ status, model }, rows) {
  const quality = model?.quality, up = rows.filter((r) => r.kind === "good").length, alerts = status.alerts, version = status.inference.model_version, now = status.now || {};
  return [
    ["live", "dim_detection", state(status.inference.ready ? "good" : "bad", t(status.inference.ready ? "s_up" : "s_not_ready"))],
    ["versions", "dim_model", version ? state("good", t("ov_version", { version })) : state("off", t("not_measured"))],
    ["drift", "dim_data", !quality || quality.drift_last_run === null ? state("off", t("ov_not_checked")) : state(quality.drift_detected ? "warn" : "good", t(quality.drift_detected ? "q_drifted" : "q_none"))],
    ["services", "dim_services", state(up === rows.length ? "good" : "warn", t("ratio", { a: up, b: rows.length }))],
    ["scaling", "dim_copies", now.replicas == null ? state("off", t("not_measured")) : state("good", t("ratio", { a: number(now.replicas), b: 4 }))],
    ["alerts", "nav_alerts", alerts === null ? state("off", t("not_measured")) : state(alerts.length ? "warn" : "good", alerts.length ? number(alerts.length) : t("al_none"))],
  ];
}
export function drawOverview() {
  const { config, status, stats, live, series } = view.data, rows = serviceRows(status), now = status.now || {}, missing = t("not_measured");
  const wrong = rows.filter((r) => r.kind !== "good").length, alerts = status.alerts?.length || 0, line = (name) => series?.series[name].map((p) => p[1]);
  const health = wrong ? state("warn", counted("plat_bad", wrong)) : alerts ? state("warn", counted("al_title", alerts)) : waiting(status) ? state("warn", t("ov_waiting", { n: number(waiting(status)) })) : state("good", t("ov_ok"));
  const sum = stats?.totals, frauds = sum && sum.caught + sum.missed, charts = stats ? [outcomes(stats, 300), scoreChart(stats, config.threshold)] : [], traffic = series && trafficLines(series);
  const map = serviceMap(rows, status, sum?.flagged), none = () => empty(t("none"), t("err_database_unavailable"));
  show(heading(t("nav_overview"), health, periods(["15m", "1h", "24h", "7d"], view.period, (p) => { view.period = p; router.refresh(); })),
    kpis([
      [t("k_total"), sum ? number(sum.total) : missing, { spark: stats?.buckets.total, href: "#live" }],
      [t("k_flagged"), sum ? number(sum.flagged) : missing, { spark: stats?.buckets.flagged, style: "is-fraud", href: "#decisions?outcome=fraud&period=" + view.period }],
      [t("k_recall"), frauds ? percent((sum.caught + sum.review_frauds) / frauds) : missing, { help: frauds ? t("k_recall_help", { n: percent(sum.caught / frauds) }) : null, href: "#performance" }],
      [t("k_rate"), now.rate == null ? missing : t("per_second", { n: number(now.rate, 1) }), { spark: line("rate"), href: "#scaling" }],
      [t("k_p99"), now.scoring_p99 == null ? missing : duration(now.scoring_p99), { spark: line("scoring_p99"), href: "#services" }],
      [t("k_lag"), now.lag == null ? missing : number(now.lag), { spark: line("lag"), style: waiting(status) ? "is-fraud" : "is-blue", href: "#scaling" }],
    ]),
    h("ul", { class: "states" }, dimensions(view.data, rows).map(([page, name, value]) => h("li", {}, h("a", { href: "#" + page }, h("span", {}, t(name)), value)))),
    board(
      panel(8, t("ch_frauds"), stats ? charts[0].node : none()),
      panel(4, t("ch_fate"), frauds ? fate(stats) : !stats ? none() : empty(t("fate_none"), t("fate_none_help")), open("#performance", t("details"))),
      map && panel(8, t("ch_map"), map, open("#services", t("details"))),
      panel(map ? 4 : 12, t("ch_last"), live?.alerts.length ? table([[t("c_time")], [t("c_id")], [t("c_score")]], live.alerts.slice(0, 8).map((item) => decisionRow(item, ["time", "id", "score"]))) : live ? empty(t("recent_none"), "") : none(), open("#decisions?outcome=fraud", t("see_all"))),
      panel(6, t("ch_traffic"), traffic ? traffic.node : empty(t("none"), t("err_metrics_unavailable")), open("#scaling", t("details"))),
      panel(6, t("ch_scores"), stats ? charts[1].node : none())));
  [...charts, traffic].forEach((c) => c?.draw());
}
