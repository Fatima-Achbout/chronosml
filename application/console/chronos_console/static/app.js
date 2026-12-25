// Menu, router and settings of the interface. Each page lives in the module of its section.
import { t, language, setLanguage } from "./i18n.js";
import { h, api, ApiError, failure, router, show, announce, main } from "./core.js";
import { loadHome, drawHome, leaveHome } from "./home.js";
import { loadOverview, drawOverview, leaveOverview } from "./overview.js";
import { live, loadLive, drawLive, loadTest, drawTest, decisions, loadDecisions, drawDecisions, readFilters, stopTyping } from "./fraud.js";
import { loadLearning, drawPerformance, drawVersions, drawDrift } from "./learning.js";
import { loadInfrastructure, loadAlerts, leaveMap, drawServices, drawScaling, drawAlerts } from "./infrastructure.js";
import { loadDemos, leaveDemos, drawPoisoning, drawDriftDemo, drawSpike } from "./demos.js";
import { loadTools, drawTool } from "./tools.js";

const $ = (id) => document.getElementById(id);

// ----------------------------------------------------------------- pages
/** load: reads the data; draw: builds the page; every: refresh in ms; fluid: a chart depends on the width; leave: stops what moves. */
const learned = { load: loadLearning, every: 30000 }, measured = { load: loadInfrastructure, every: 10000, fluid: true }, replayed = { load: loadDemos, leave: leaveDemos };
const tool = (name) => ({ load: loadTools, draw: () => drawTool(name) });
const PAGES = {
  home: { load: loadHome, draw: drawHome, leave: leaveHome },
  overview: { load: loadOverview, draw: drawOverview, leave: leaveOverview, every: 10000, fluid: true },
  live: { load: loadLive, draw: drawLive, every: 5000, fluid: true, idle: () => live.paused },
  test: { load: loadTest, draw: drawTest },
  decisions: { load: loadDecisions, draw: drawDecisions, start: (params) => { decisions.filters = readFilters(params); } },
  performance: { ...learned, draw: drawPerformance },
  versions: { ...learned, draw: drawVersions },
  drift: { ...learned, draw: drawDrift },
  services: { ...measured, draw: drawServices, leave: leaveMap },
  scaling: { ...measured, draw: drawScaling },
  alerts: { load: loadAlerts, draw: drawAlerts, every: 10000 },
  "demo-poisoning": { ...replayed, draw: drawPoisoning },
  "demo-drift": { ...replayed, draw: drawDriftDemo },
  "demo-spike": { ...replayed, draw: drawSpike, fluid: true },
  grafana: tool("grafana"), mlflow: tool("mlflow"), prefect: tool("prefect"), argocd: tool("argocd"),
};
/** The menu, in the order of the screen. */
const MENU = [[null, ["overview"]], ["group_fraud", ["live", "test", "decisions"]], ["group_ml", ["performance", "versions", "drift"]],
  ["group_infra", ["services", "scaling", "alerts"]], ["group_demo", ["demo-poisoning", "demo-drift", "demo-spike"]],
  ["group_tools", ["grafana", "mlflow", "prefect", "argocd"]]];
/** Addresses of the previous version of the interface. */
const FORMER = { model: "performance", platform: "services" };
const pageName = (name) => t("nav_" + name.replaceAll("-", "_"));

// ---------------------------------------------------------------- router
function route() {
  const [asked, search = ""] = location.hash.slice(1).split("?"), name = FORMER[asked] || asked;
  return { name: Object.hasOwn(PAGES, name) ? name : "home", params: new URLSearchParams(search) };
}
let timer, turn = 0, shown = null;
async function refresh(automatic = false) {
  const { name } = route(), page = PAGES[name], mine = ++turn;
  clearTimeout(timer);
  try {
    await page.load();
    if (mine !== turn) return;
    // Do not redraw under the pointer or the keyboard while a detail or a chart readout is in use.
    if (!(automatic === true && ($("detail").open || main.querySelector(".tip:not([hidden])")))) { page.draw(); shown = name; }
    announce("");
  } catch (error) {
    if (mine !== turn) return;
    if (!(error instanceof ApiError)) console.error(error);
    if (automatic === true && shown === name) announce(error.text || t("err_internal_error"));
    else { shown = null; show(failure(error, () => refresh())); }
  }
  if (page.every) timer = setTimeout(tick, page.every);
}
function tick() {
  const page = PAGES[route().name];
  if (document.hidden || page.idle?.()) { timer = setTimeout(tick, 1000); return; }
  refresh(true);
}
router.refresh = refresh;
router.current = () => route().name;

// ---------------------------------------------------------------- chrome
let alerts = 0;
/** The number of current alerts stays in the menu, whatever the page. */
async function countAlerts() {
  if (!document.hidden) {
    const found = (await api("/api/status").catch(() => null))?.alerts?.length ?? alerts;
    if (found !== alerts) { alerts = found; menu(); }
  }
  setTimeout(countAlerts, 30000);
}
function menu() {
  const { name } = route(), link = (p) => h("li", {}, h("a", { href: "#" + p, "aria-current": p === name && "page" }, pageName(p),
    p === "alerts" && alerts > 0 && h("span", { class: "count", "aria-label": t("al_count", { n: alerts }) }, String(alerts))));
  $("nav").replaceChildren(...MENU.map(([title, pages]) => h("div", {}, title && h("h2", { id: title }, t(title)), h("ul", { "aria-labelledby": title }, pages.map(link)))));
}
function chrome() {
  const { name } = route(), dark = document.documentElement.dataset.theme === "dark";
  document.documentElement.lang = language;
  document.title = pageName(name) + " - ChronosML";
  $("skip").textContent = t("skip");
  $("footer").textContent = t("footer");
  $("language").textContent = t("other_language");
  $("language").lang = language === "fr" ? "en" : "fr";
  $("theme").textContent = t(dark ? "theme_light" : "theme_dark");
  $("menu").textContent = t("menu");
  $("nav").setAttribute("aria-label", t("menu"));
  Object.assign($("tour"), { textContent: t(name === "home" ? "open_console" : "tour"), href: name === "home" ? "#overview" : "#home" });
  menu();
}
function openMenu(open) {
  document.body.classList.toggle("menu-open", open);
  $("menu").setAttribute("aria-expanded", String(open));
}
function go() {
  const { name, params } = route(), changed = name !== shown, first = shown === null;
  stopTyping();
  PAGES[name].start?.(params);
  openMenu(false);
  chrome();
  announce("");
  if (changed) {
    PAGES[shown]?.leave?.();
    shown = null;
    show(h("p", { class: "empty" }, t("loading")));
    scrollTo(0, 0);
    if (!first) main.focus({ preventScroll: true });
  }
  refresh();
}
function setTheme(value) { document.documentElement.dataset.theme = value; }
let stored = null;
try { stored = localStorage.getItem("chronosml-theme"); } catch { /* private window */ }
setTheme(stored === "dark" || stored === "light" ? stored : matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
const redraw = () => { if (shown) PAGES[shown].draw(); };
$("theme").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  setTheme(next);
  try { localStorage.setItem("chronosml-theme", next); } catch { /* kept for this visit only */ }
  chrome();
  if (shown === "demo-poisoning") redraw(); // its canvas holds colours of the theme
});
$("language").addEventListener("click", () => {
  setLanguage(language === "fr" ? "en" : "fr");
  chrome();
  if (shown) redraw(); else go();
});
$("menu").addEventListener("click", () => openMenu(!document.body.classList.contains("menu-open")));
$("veil").addEventListener("click", () => openMenu(false));
addEventListener("keydown", (event) => { if (event.key === "Escape" && document.body.classList.contains("menu-open")) { openMenu(false); $("menu").focus(); } });
$("skip").addEventListener("click", (event) => { event.preventDefault(); main.focus(); });
addEventListener("hashchange", go);
let resizing, width = innerWidth;
addEventListener("resize", () => {
  clearTimeout(resizing);
  resizing = setTimeout(() => { if (innerWidth !== width && shown && PAGES[shown].fluid) redraw(); width = innerWidth; }, 150);
});
go();
countAlerts();
