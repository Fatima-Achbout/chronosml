// Machine learning: performance of the model in service, its versions, and the watch on the data.
import { t, number, percent, dateTime } from "./i18n.js";
import { lineChart, columns, gauge } from "./charts.js";
import { h, api, settings, state, router, heading, empty, periods, table, show, track, bars, legend, proofs, panel, board, kpis, chartBox, outcomes, scoreChart, gantt, open, recorded } from "./core.js";

const view = { period: "24h", data: null, threshold: null }, BINS = 20;
export async function loadLearning() {
  const [config, data, stats, status, tests] = await Promise.all([settings(), api("/api/model?period=" + view.period), api("/api/stats?period=" + view.period), api("/api/status"), proofs()]);
  view.data = { config, data, stats, status, tests };
  view.threshold ??= Math.round(config.threshold * BINS);
}
const choosePeriod = () => periods(["1h", "24h", "7d"], view.period, (p) => { view.period = p; router.refresh(); });
const share = (value) => (value == null ? t("none") : percent(value));
const noData = () => h("div", { class: "panel" }, empty(t("live_title_none", { period: t("in_" + view.period) }), t("live_empty_help")));

/** What the model would have done with another threshold, from the scores already given. */
function atThreshold({ fraud, legit }, k) {
  const sum = (list) => list.reduce((a, b) => a + b, 0), caught = sum(fraud.slice(k)), wrong = sum(legit.slice(k)), all = sum(fraud);
  return { caught, wrong, missed: all - caught, precision: caught + wrong ? caught / (caught + wrong) : null, recall: all ? caught / all : null };
}
function explorer(scores) {
  const steps = Array.from({ length: BINS - 1 }, (_, k) => k + 1), curve = (name) => steps.map((k) => [k / BINS, atThreshold(scores, k)[name]]).filter((p) => p[1] !== null);
  const host = chartBox(), figures = h("dl", { class: "inline" }), lines = [[curve("precision"), "", t("m_precision").toLowerCase()], [curve("recall"), "without", t("m_recall").toLowerCase()]];
  const slider = h("input", { type: "range", min: 1, max: BINS - 1, step: 1, value: view.threshold, "data-key": "threshold", "aria-label": t("ch_threshold"), oninput: () => { view.threshold = Number(slider.value); draw(); } });
  function draw() {
    const at = atThreshold(scores, view.threshold);
    slider.setAttribute("aria-valuetext", number(view.threshold / BINS, 2));
    figures.replaceChildren(...[[t("th_value"), number(view.threshold / BINS, 2)], [t("fate_caught"), number(at.caught)], [t("fate_missed"), number(at.missed)], [t("o_false_alarm"), number(at.wrong)], [t("m_precision"), share(at.precision)], [t("m_recall"), share(at.recall)]]
      .map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value))));
    lineChart(host, { lines, now: view.threshold / BINS, step: 1 / BINS, height: 200, format: percent, label: t("ch_threshold"), axis: { from: 0, to: 1, ticks: [0, 0.25, 0.5, 0.75, 1], text: (v) => number(v, 2) } });
  }
  return { node: [figures, slider, host, legend([["is-blue", t("m_precision")], ["is-fraud", t("m_recall")]])], draw };
}
function confusion({ caught, missed, false_alarms: wrong, labelled }) {
  const right = labelled - caught - missed - wrong, cell = (value, name, kind) => h("td", { class: kind }, h("b", {}, number(value)), h("span", {}, t(name)));
  return h("table", { class: "confusion" }, h("thead", {}, h("tr", {}, h("td"), h("th", { scope: "col" }, t("said_fraud")), h("th", { scope: "col" }, t("said_legit")))),
    h("tbody", {}, h("tr", {}, h("th", { scope: "row" }, t("real_fraud")), cell(caught, "cm_caught", "right fraud"), cell(missed, "cm_missed", missed ? "wrong" : "")),
      h("tr", {}, h("th", { scope: "row" }, t("real_legit")), cell(wrong, "cm_false", wrong ? "wrong" : ""), cell(right, "cm_right", "right"))));
}
export function drawPerformance() {
  const { config, data, stats, status } = view.data, version = status.inference.model_version, row = data.versions.find((v) => v.model_version === version), totals = stats.totals;
  const title = heading(t("nav_performance"), version ? state("good", t("model_title", { version })) : state("bad", t("model_title_none")), choosePeriod());
  if (!row) return show(title, noData());
  const link = (outcome) => `#decisions?outcome=${outcome}&period=${view.period}`, known = totals.caught + totals.missed > 0, charts = [scoreChart(stats, config.threshold), outcomes(stats, 230), known && explorer(stats.scores)];
  show(title, kpis([[t("m_precision"), share(row.precision), { help: t("m_precision_d") }], [t("m_recall"), share(row.recall), { help: t("m_recall_d") }], [t("m_recall_review"), share(row.recall_with_review), { help: t("m_recall_review_d") }],
    [t("o_missed"), number(row.missed), { href: link("missed"), help: t("see_all") }], [t("o_false_alarm"), number(row.false_alarms), { href: link("false_alarm"), help: t("see_all") }], [t("m_total"), number(row.total)]]),
  board(panel(5, t("ch_confusion"), confusion(totals)), panel(7, t("ch_threshold"), known ? charts[2].node : empty(t("fate_none"), t("fate_none_help"))),
    panel(6, t("ch_scores"), charts[0].node), panel(6, t("ch_frauds"), charts[1].node)));
  charts.forEach((c) => c && c.draw());
}

// --------------------------------------------------------------- versions
/** Version 1 against version 2, on the same data (run SC2-20261224-03). */
export const comparison = (models) => [bars([["recall", "m_recall"], ["precision", "m_precision"], ["pr_auc", "pr_auc"]].map(([name, text]) =>
  [t(text), models[name].map(percent).join(" → "), track(models[name][0], "is-legit"), track(models[name][1], "is-review")])), legend([["is-legit", t("v1")], ["is-review", t("v2")]])];
export function drawVersions() {
  const { data, stats, status, tests } = view.data, version = status.inference.model_version, columnsShown = ["m_total", "m_flagged", "m_precision", "m_recall", "m_recall_review", "o_false_alarm", "o_missed"];
  const host = chartBox(), styles = ["is-review", "is-legit", "is-missed", "is-fraud"], names = Object.keys(stats.versions).sort((a, b) => Number(b) - Number(a)).slice(0, 4), stacks = names.map((name, k) => [stats.versions[name], styles[k], t("ov_version", { version: name })]);
  show(heading(t("nav_versions"), version ? state("good", t("model_title", { version })) : state("bad", t("model_title_none")), choosePeriod()), !data.versions.length ? noData() : null,
    board(data.versions.length > 0 && panel(12, t("versions"), table([[t("c_version")], ...columnsShown.map((c) => [t(c), "num"]), [t("c_state")]], data.versions.map((v) => h("tr", {}, h("td", {}, h("b", {}, v.model_version)),
      [number(v.total), number(v.flagged), share(v.precision), share(v.recall), share(v.recall_with_review), number(v.false_alarms), number(v.missed)].map((c) => h("td", { class: "num" }, c)),
      h("td", {}, v.model_version === version ? state("good", t("in_service")) : state("off", t("replaced"))))))),
    stacks.length > 0 && panel(7, t("ch_versions"), [host, legend(stacks.map(([, style, name]) => [style, name]))]),
    panel(stacks.length ? 5 : 12, t("cmp_title"), comparison(tests.models), recorded()),
    panel(7, t("ch_promotion"), gantt(tests.drift.steps.map(([name, end]) => [name, end, "good"])), recorded(), open("#demo-drift", t("replay"))),
    panel(5, t("ch_release"), [bars(tests.release.steps.map((part, k) => [t("stage", { n: k + 1 }), percent(part), track(part, "is-review")])), h("dl", { class: "inline" }, [[t("drift_requests"), number(tests.release.requests)], [t("lost"), number(tests.release.failed)], [t("p99"), t("ms", { n: number(tests.release.p99_ms, 2) })]]
      .map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value))))], recorded())));
  if (stacks.length) columns(host, { from: stats.from, step: stats.step, stacks, label: t("ch_versions"), height: 210 });
}

// ------------------------------------------------------------------ drift
/** The variables tested by the drift check; `upto` limits how many are already tested (Demonstration Center). */
export const variables = (list, upto = list.length) => h("ul", { class: "cells" }, list.map(([name, changed], k) => {
  const kind = k >= upto ? "wait" : changed ? "changed" : "same";
  return h("li", { class: kind }, h("b", {}, name === "Amount" ? t("amount") : name), h("span", {}, t("cell_" + kind)));
}));
export const driftGauge = (value, limit) => gauge(value, { style: value >= limit ? "is-fraud" : "is-review", marks: [[limit, percent(limit)]], figure: percent(value), caption: t("q_share_short"), label: t("with_limit", { value: percent(value), limit: percent(limit) }) });
export function drawDrift() {
  const { data, tests: { drift } } = view.data, q = data.quality, ran = q && q.drift_last_run !== null, power = (p) => -Math.log10(p), high = Math.max(...Object.values(drift.p_values).map(power));
  const status = !q ? state("off", t("dr_unknown")) : !ran ? state("off", t("dr_never")) : state(q.drift_detected ? "warn" : "good", t(q.drift_detected ? "q_drifted" : "q_none"));
  const ranked = Object.entries(drift.p_values).sort((a, b) => a[1] - b[1]);
  show(heading(t("nav_drift"), status, h("a", { class: "button", href: "#demo-drift" }, t("see_drift"))),
    ran && kpis([[t("q_share"), share(q.drift_share)], [t("q_data"), q.data_quality_alerts === null ? t("none") : q.data_quality_alerts ? number(q.data_quality_alerts) : t("q_data_ok")],
      [t("q_perf"), q.performance_alert === null ? t("none") : t(q.performance_alert ? "q_perf_bad" : "q_perf_ok")], [t("q_last"), dateTime(q.drift_last_run * 1000)]]),
    board(panel(4, t("dr_share"), [driftGauge(ran && q.drift_share !== null ? q.drift_share : drift.changed / drift.tested, drift.limit), !ran && h("p", { class: "note" }, recorded())]),
      panel(8, t("dr_strength"), [bars(ranked.map(([name, p]) => [name === "Amount" ? t("amount") : name, p < 0.001 ? "p < " + number(0.001, 3) : "p = " + number(p, 3), track(power(p) / high, p < drift.p_limit ? "is-fraud" : "is-legit")])),
        legend([["is-fraud", t("cell_changed")], ["is-legit", t("cell_same")]])], recorded()),
      panel(12, t("ch_promotion"), gantt(drift.steps.map(([name, end]) => [name, end, "good"])), recorded())));
}
