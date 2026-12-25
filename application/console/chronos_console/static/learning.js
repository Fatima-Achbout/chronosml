// Machine learning: performance of the model in service, its versions, and the watch on the data.
import { t, number, percent, dateTime } from "./i18n.js";
import { h, api, settings, state, router, heading, empty, facts, periods, table, show, track, bars, marks, fate, shot, proofs, evidence } from "./core.js";

const view = { period: "24h", data: null };
export async function loadLearning() {
  const [config, data, status, tests] = await Promise.all([settings(), api("/api/model?period=" + view.period), api("/api/status"), proofs()]);
  view.data = { config, data, status, tests };
}
const period = () => periods(["1h", "24h", "7d"], view.period, (p) => { view.period = p; router.refresh(); });
const share = (value) => (value === null ? t("none") : percent(value));

export function drawPerformance() {
  const { config, data, status } = view.data, version = status.inference.model_version;
  const row = data.versions.find((v) => v.model_version === version), judged = row && row.caught + row.missed;
  const measure = (name, value, help) => h("div", { class: "measure" }, h("dt", {}, name), h("dd", {}, value), h("dd", { class: "help" }, help));
  show(heading(version ? t("model_title", { version }) : t("model_title_none"), t("model_lead", { threshold: number(config.threshold, 2) }), period()),
    !row ? h("div", { class: "panel" }, empty(t("live_title_none", { period: t("in_" + view.period) }), t("live_empty_help"))) : [
      h("div", { class: "panel" }, judged ? [h("h2", {}, t("fate", { n: number(judged), version })), h("p", { class: "note" }, t("fate_note")), fate(row)]
        : empty(t("fate_none"), t("fate_none_help"))),
      h("section", {}, h("h2", {}, t("measures")), h("dl", { class: "measures" },
        measure(t("m_precision"), share(row.precision), t("m_precision_d")), measure(t("m_recall"), share(row.recall), t("m_recall_d")),
        measure(t("m_recall_review"), share(row.recall_with_review), t("m_recall_review_d")), measure(t("o_false_alarm"), number(row.false_alarms), t("m_false_d")),
        measure(t("m_total"), number(row.total), t("m_total_d")), measure(t("m_labelled"), number(row.labelled), t("m_labelled_d")))),
      h("p", { class: "row" }, h("a", { class: "button", href: "#decisions?outcome=missed&period=" + view.period }, t("see_missed")),
        h("a", { class: "button", href: "#decisions?outcome=false_alarm&period=" + view.period }, t("see_false")))],
    h("section", {}, h("h2", {}, t("limits")), h("p", { class: "text" }, t("model_limits"))));
}

/** Version 1 against version 2, on the same data (run SC2-20261224-03). */
export const comparison = ({ models }) => [bars([["recall", "m_recall"], ["precision", "m_precision"], ["pr_auc", "pr_auc"]].map(([name, text]) =>
  [t(text), models[name].map(percent).join(" → "), track(models[name][0], "old"), track(models[name][1], "")])), marks([["old", t("v1")], ["", t("v2")]])];
export function drawVersions() {
  const { config, data, status, tests } = view.data, version = status.inference.model_version, link = config.links.mlflow;
  const columns = ["m_total", "m_flagged", "m_labelled", "m_precision", "m_recall", "o_review", "m_recall_review", "o_false_alarm", "o_missed"];
  show(heading(t("ver_title"), t("ver_lead"), period()),
    h("div", { class: "panel" }, h("h2", {}, t("versions")), h("p", { class: "note" }, t("versions_note")),
      data.versions.length ? table([[t("c_version")], ...columns.map((c) => [t(c), "num"])], data.versions.map((v) => h("tr", {},
        h("td", {}, h("b", {}, v.model_version), v.model_version === version ? ` (${t("in_service")})` : ""),
        [number(v.total), number(v.flagged), number(v.labelled), share(v.precision), share(v.recall), number(v.review), share(v.recall_with_review), number(v.false_alarms), number(v.missed)]
          .map((c) => h("td", { class: "num" }, c))))) : empty(t("live_title_none", { period: t("in_" + view.period) }))),
    h("div", { class: "split" },
      h("section", {}, h("h2", {}, t("cmp_title")), h("p", { class: "note" }, t("cmp_note"), " ", evidence("SC2-20261224-03")), comparison(tests)),
      h("section", {}, h("h2", {}, t("gate_title")), h("ol", { class: "plain" }, ["gate1", "gate2", "gate3", "gate4", "gate5"].map((k) => h("li", {}, t(k)))),
        h("p", {}, h("a", { class: "button", href: "#demo-drift" }, t("see_drift"))))),
    h("section", {}, h("h2", {}, t("shot_mlflow")), h("div", { class: "gallery" }, shot("mlflow")),
      link && h("p", {}, h("a", { class: "button", href: link, target: "_blank", rel: "noreferrer" }, t("open_mlflow")))));
}

/** The variables tested by the drift check; `upto` limits how many are already tested (Demonstration Center). */
export const variables = (columns, upto = columns.length) => h("ul", { class: "cells" }, columns.map(([name, changed], k) => {
  const kind = k >= upto ? "wait" : changed ? "changed" : "same";
  return h("li", { class: kind }, h("b", {}, name === "Amount" ? t("amount") : name), h("span", {}, t("cell_" + kind)));
}));
export function drawDrift() {
  const { data, tests: { drift } } = view.data, q = data.quality, ran = q && q.drift_last_run !== null;
  const title = !q ? "dr_unknown" : !ran ? "dr_never" : q.drift_detected ? "q_drifted" : "q_none";
  show(heading(t(title), t("dr_lead")),
    h("div", { class: "panel" }, h("h2", {}, t("dr_live")),
      !q ? h("p", { class: "problem" }, t("err_metrics_unavailable")) : !ran ? h("p", { class: "note" }, t("q_never")) : facts([
        [t("q_drift"), state(q.drift_detected ? "warn" : "good", t(q.drift_detected ? "q_drifted" : "q_none"))],
        ...(q.drift_share === null ? [] : [[t("q_share"), percent(q.drift_share)]]),
        [t("q_data"), q.data_quality_alerts === null ? t("none") : state(q.data_quality_alerts ? "warn" : "good", q.data_quality_alerts ? t("q_data_bad", { n: number(q.data_quality_alerts) }) : t("q_data_ok"))],
        [t("q_perf"), q.performance_alert === null ? t("none") : state(q.performance_alert ? "warn" : "good", t(q.performance_alert ? "q_perf_bad" : "q_perf_ok"))],
        [t("q_last"), dateTime(q.drift_last_run * 1000)]])),
    h("section", {}, h("h2", {}, t("dr_check")), h("p", { class: "note" }, t("dr_check_note"), " ", evidence("SC2-20261224-03")),
      bars([[t("q_share"), t("with_limit", { value: percent(drift.changed / drift.tested), limit: percent(drift.limit) }), track(drift.changed / drift.tested, "over", drift.limit)]]),
      marks([["over", t("cell_changed")], ["limit", t("limit")]]), variables(drift.columns)),
    h("section", {}, h("h2", {}, t("dr_then")), h("p", { class: "text" }, t("dr_then_text")),
      h("p", {}, h("a", { class: "button", href: "#demo-drift" }, t("see_drift")))));
}
