// External tools: what they hold, real screenshots, and the way to open them.
import { t, number, percent } from "./i18n.js";
import { h, settings, heading, state, show, shot, command, proofs, panel, board, kpis, bars, track, legend, gantt, table, recorded } from "./core.js";
import { comparison } from "./learning.js";

const COMPOSE = "docker compose --profile ui up -d";
const TOOLS = {
  grafana: { address: "http://localhost:3000", start: COMPOSE },
  mlflow: { address: "http://localhost:5000", start: COMPOSE },
  prefect: { address: "http://localhost:4200", start: COMPOSE },
  argocd: { address: "https://localhost:8443", start: "kubectl port-forward -n argocd svc/argo-cd-argocd-server 8443:443" },
};
const view = { links: null, tests: null };
export async function loadTools() { view.links = (await settings()).links; view.tests = await proofs(); }

const CONTENT = {
  grafana: () => [panel(6, t("shot_grafana"), shot("grafana"), recorded()), panel(6, t("shot_scaling"), shot("scaling"), recorded())],
  mlflow: ({ models, checks }) => [
    panel(5, t("cmp_title"), comparison(models), recorded()),
    panel(7, t("gate_checks"), table([[t("measure")], [t("minimum"), "num"], [t("v2"), "num"], [t("result")]], checks.map(([name, value, least]) => h("tr", {}, h("td", {}, t("chk_" + name)),
      h("td", { class: "num" }, percent(least)), h("td", { class: "num" }, h("b", {}, percent(value))), h("td", {}, state("good", t("ss_good")))))), recorded()),
    panel(12, t("shot_mlflow"), shot("mlflow"), recorded())],
  prefect: ({ poison, drift }) => [
    panel(6, t("run_retraining"), gantt(drift.steps.map(([name, end]) => [name, end, "good"])), recorded()),
    panel(6, t("run_refused"), gantt(poison.steps.map(([name, result, end]) => [name, end, { passed: "good", failed: "bad", skipped: "off" }[result]])), recorded()),
    panel(12, t("shot_prefect"), shot("prefect"), recorded())],
  argocd: ({ apps, release }) => [
    h("div", { class: "w12" }, kpis([[t("k_apps"), number(apps.length)], [t("drift_requests"), number(release.requests)], [t("lost"), number(release.failed)], [t("p99"), t("ms", { n: number(release.p99_ms, 2) })], [t("k_release"), t("sec", { n: number(release.seconds) })]])),
    panel(8, t("waves"), h("ol", { class: "waves" }, [...new Set(apps.map((a) => a[1]))].map((wave) =>
      h("li", {}, h("span", {}, t("wave", { n: String(wave) })), h("ul", {}, apps.filter((a) => a[1] === wave).map(([name]) => h("li", {}, name))))))),
    panel(4, t("ch_release"), [bars(release.steps.map((share, k) => [t("stage", { n: k + 1 }), percent(share), track(share, "is-review")])), legend([["is-review", t("v2")], ["is-none", t("v1")]])], recorded())],
};
export function drawTool(name) {
  const tool = TOOLS[name], link = view.links[name];
  show(heading(t("nav_" + name), link ? state("good", t("tool_here")) : null, link && h("a", { class: "button main", href: link, target: "_blank", rel: "noreferrer" }, t("open_" + name))),
    board(CONTENT[name](view.tests), !link && panel(12, t("tool_start", { address: tool.address }), command(tool.start))));
}
