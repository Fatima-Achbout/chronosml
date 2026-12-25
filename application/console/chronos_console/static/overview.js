// Overview: the five dimensions of the platform in one picture, each with its state and its way in.
import { t, counted, number, percent, duration, language } from "./i18n.js";
import { h, api, heading, facts, state, show, proofs, fate, waiting } from "./core.js";
import { serviceRows } from "./infrastructure.js";
import { layersMap, has3d } from "./scene.js";

/** From top to bottom of the picture. The parts are the real components of the platform. */
const DIMENSIONS = [
  { name: "fraud", parts: ["producer", "Redpanda", "inference-api", "PostgreSQL", "console"], links: ["live", "test", "decisions"] },
  { name: "ml", parts: ["Evidently", "Prefect", "MLflow", "XGBoost"], links: ["performance", "versions", "drift"] },
  { name: "security", parts: ["Cleanlab", "ModelScan", "Cosign"], links: ["demo-poisoning", "alerts"] },
  { name: "infra", parts: ["VictoriaMetrics", "forecaster", "KEDA", "Grafana"], links: ["scaling", "services", "demo-spike"] },
  { name: "deploy", parts: ["Git", "Argo CD", "Argo Rollouts", "Kubernetes"], links: ["argocd", "demo-drift"] },
];
const view = { data: null, chosen: 0, scene: null };
export function leaveOverview() { view.scene?.stop(); view.scene = null; }
export async function loadOverview() {
  const [status, live, model, tests] = await Promise.all([api("/api/status"), api("/api/live?period=15m").catch(() => null), api("/api/model?period=24h").catch(() => null), proofs()]);
  view.data = { status, live, model, tests };
}
const choose = (k) => { view.chosen = k; drawOverview(); };
/** The picture is kept between two refreshes and built again only when the language changes. */
function picture() {
  if (!has3d() || innerWidth < 720) return null;
  if (view.scene?.language !== language) {
    leaveOverview();
    const host = h("div", { class: "map layers" });
    view.scene = { language, host, ...layersMap(host, DIMENSIONS.map((d) => ({ name: t("dim_" + d.name), parts: d.parts })), { pick: choose, label: (text, kind) => {
      const node = h("span", { class: "tag " + kind, "aria-hidden": "true" }, text);
      host.append(node);
      return node;
    } }) };
  }
  view.scene.choose(view.chosen);
  return view.scene.host;
}
/** For each dimension: the figure always shown, then the facts shown when it is open. */
function figures({ status, live, model, tests }) {
  const now = status.now || {}, missing = t("not_measured"), known = (value, write) => (value === null || value === undefined ? missing : write(value));
  const version = status.inference.model_version, row = model?.versions.find((v) => v.model_version === version), quality = model?.quality;
  const { poison, release, apps, spike } = tests, alerts = status.alerts?.length;
  const rate = (n) => t("per_second", { n: number(n, 1) }), limit = (value, max) => t("with_limit", { value: percent(value), limit: percent(max) });
  return {
    fraud: [known(now.rate, rate), [[t("ov_flagged"), known(live?.flagged, number)], [t("f_scoring"), known(now.scoring_p99, duration)], [t("f_lag"), known(now.lag, number)]]],
    ml: [version ? t("ov_version", { version }) : missing, [[t("m_recall_review"), known(row?.recall_with_review, percent)], [t("m_precision"), known(row?.precision, percent)],
      [t("q_drift"), !quality || quality.drift_last_run === null ? t("ov_not_checked") : state(quality.drift_detected ? "warn" : "good", t(quality.drift_detected ? "q_drifted" : "q_none"))]]],
    security: [t("ov_refused"), [[t("poisoning_all"), limit(poison.share, poison.limit)], [t("ov_skipped"), number(poison.steps.filter((s) => s[1] === "skipped").length)], [t("ov_gates"), t("ov_gates_value")]]],
    infra: [known(now.replicas, (n) => counted("ov_copies", n)), [[t("f_forecast"), known(now.forecast, rate)], [t("ov_queue"), t("ov_queue_value", { a: number(spike.with.max_lag), b: number(spike.without.max_lag) })],
      [t("nav_alerts"), known(alerts, (n) => state(n ? "warn" : "good", number(n)))]]],
    deploy: [t("ov_apps", { n: number(apps.length) }), [[t("ov_release"), release.steps.map(percent).join(" → ")], [t("lost"), t("ov_lost", { failed: number(release.failed), n: number(release.requests) })], [t("p99"), t("ms", { n: number(release.p99_ms, 2) })]]],
  };
}
export function drawOverview() {
  const { status, live, model, tests } = view.data, values = figures(view.data), rows = serviceRows(status);
  const wrong = rows.filter((r) => r.kind !== "good").length, alerts = status.alerts?.length || 0, version = status.inference.model_version;
  const row = model?.versions.find((v) => v.model_version === version), scene = picture();
  const lead = live ? t("ov_lead", { total: number(live.total), flagged: number(live.flagged) }) : t("err_database_unavailable");
  const dimension = ({ name, links, parts }, k) => {
    const open = k === view.chosen, [headline, details] = values[name];
    return h("li", { class: open && "open" }, h("h3", {}, h("button", { type: "button", "aria-expanded": String(open), "aria-controls": open && "dim-" + name, "data-key": "dim-" + name, onclick: () => choose(k) },
      h("span", {}, t("dim_" + name)), h("b", {}, headline))),
    open && h("div", { id: "dim-" + name }, h("p", {}, t("dim_" + name + "_text")), !scene && h("p", { class: "note" }, parts.join(", ")), facts(details),
      h("p", { class: "row" }, links.map((link) => h("a", { href: "#" + link }, t("nav_" + link.replaceAll("-", "_")))))));
  };
  show(heading(wrong ? counted("plat_bad", wrong) : alerts ? counted("al_title", alerts) : waiting(status) ? t("ov_waiting", { n: number(waiting(status)) }) : t("ov_ok"), lead),
    h("div", { class: "platform" + (scene ? "" : " flat") }, scene, h("section", { "aria-labelledby": "dims" }, h("h2", { id: "dims" }, t("ov_dimensions")), h("ul", { class: "dims" }, DIMENSIONS.map(dimension)))),
    h("section", {}, h("h2", {}, t("ov_chain")), h("p", { class: "note" }, t("ov_chain_note")), h("ol", { class: "chain" }, [1, 2, 3, 4, 5].map((k) => h("li", {}, h("strong", {}, t("chain" + k)), h("span", {}, t(`chain${k}_text`)))))),
    row && row.caught + row.missed > 0 && h("section", {}, h("h2", {}, t("fate", { n: number(row.caught + row.missed), version })), fate(row)),
    h("section", {}, h("h2", {}, t("ov_demos")), h("p", { class: "note" }, t("ov_demos_note")), h("ul", { class: "launch" }, [
      ["poisoning", t("ov_poisoning", { n: number(tests.poison.issues) })],
      ["drift", t("ov_drift", { changed: number(tests.drift.changed), tested: number(tests.drift.tested), n: number(tests.release.requests) })],
      ["spike", t("ov_spike", { a: number(tests.spike.with.max_lag), b: number(tests.spike.without.max_lag) })],
    ].map(([name, text]) => h("li", {}, h("div", {}, h("h3", {}, t("nav_demo_" + name)), h("p", {}, text)),
      h("a", { class: "button", href: "#demo-" + name, "aria-label": t("ov_open") + " : " + t("nav_demo_" + name) }, t("ov_open")))))));
}
