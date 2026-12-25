// External tools: what each one is for, a real screenshot, and how to open it.
import { t } from "./i18n.js";
import { h, settings, heading, show, shot, command, proofs, facts, REPOSITORY } from "./core.js";

const COMPOSE = "docker compose --profile ui up -d";
const TOOLS = {
  grafana: { address: "http://localhost:3000", start: COMPOSE, shots: ["grafana", "scaling"], source: "observability/grafana/dashboards" },
  mlflow: { address: "http://localhost:5000", start: COMPOSE, shots: ["mlflow"], source: "mlops/mlflow" },
  prefect: { address: "http://localhost:4200", start: COMPOSE, shots: ["prefect"], source: "mlops/flows" },
  argocd: { address: "https://localhost:8443", start: "kubectl port-forward -n argocd svc/argo-cd-argocd-server 8443:443", shots: [], source: "gitops/argocd" },
};
const view = { links: null, apps: null };
export async function loadTools() { view.links = (await settings()).links; view.apps = (await proofs()).apps; }
/** The applications that Argo CD deploys, wave after wave. */
const waves = () => h("ol", { class: "waves" }, [...new Set(view.apps.map((a) => a[1]))].map((wave) =>
  h("li", {}, h("span", {}, t("wave", { n: String(wave) })), h("ul", {}, view.apps.filter((a) => a[1] === wave).map(([name]) => h("li", {}, name))))));
export function drawTool(name) {
  const tool = TOOLS[name], link = view.links[name], title = t("nav_" + name);
  show(heading(title, t(name + "_role"), link && h("a", { class: "button main", href: link, target: "_blank", rel: "noreferrer" }, t("open_" + name))),
    name === "argocd" && h("section", { class: "first" }, h("h2", {}, t("waves")), h("p", { class: "note" }, t("waves_note")), waves()),
    tool.shots.length > 0 && h("section", { class: "first" }, h("p", { class: "note" }, t("shots_note")), h("div", { class: "gallery" + (tool.shots.length === 1 ? " one" : "") }, tool.shots.map(shot))),
    h("div", { class: "split" },
      h("section", {}, h("h2", {}, t("tool_use")), h("ul", { class: "plain" }, [1, 2, 3].map((k) => h("li", {}, t(`${name}_use${k}`))))),
      h("section", {}, h("h2", {}, t("tool_open")), h("p", { class: "text" }, t(link ? "tool_here" : "tool_elsewhere", { name: title })),
        !link && command(tool.start), facts([[t("tool_address"), link || tool.address],
          [t("tool_source"), h("a", { href: `${REPOSITORY}/tree/main/${tool.source}`, target: "_blank", rel: "noreferrer" }, tool.source)]]))));
}
