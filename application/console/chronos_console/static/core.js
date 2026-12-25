// What every page shares: elements, calls to the API, tables, and the panel of one decision.
import { t, has, clock, dateTime, duration, number, percent, score } from "./i18n.js";
import { svg } from "./charts.js";

const $ = (id) => document.getElementById(id);
export const main = $("main");
export const REPOSITORY = "https://github.com/Fatima-Achbout/chronosml";
/** Set by the router (app.js): draw the page again, and the name of the page on screen. */
export const router = { refresh: null, current: null };

/** Creates an element. Text is always inserted as text, never as HTML. */
export function h(name, attributes = {}, ...children) {
  const node = document.createElement(name);
  for (const [key, value] of Object.entries(attributes)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "value") node.value = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

// ------------------------------------------------------------------ data
export class ApiError extends Error {
  constructor(code, message) { super(message); this.code = code; }
  get text() { return has("err_" + this.code) ? t("err_" + this.code, { message: this.message }) : t("err_internal_error"); }
}
export async function api(path, options = {}) {
  let response, body;
  try {
    response = await fetch(path, { ...options, signal: AbortSignal.timeout(20000) });
    body = await response.json();
  } catch { throw new ApiError("offline", ""); }
  if (!response.ok) throw new ApiError(body?.error?.code || "internal_error", body?.error?.message || "");
  return body;
}
export const query = (values) => new URLSearchParams(Object.entries(values).filter(([, v]) => v !== "" && v !== undefined && v !== null)).toString();
let settingsPromise;
export const settings = () => (settingsPromise ??= api("/api/settings").catch((e) => { settingsPromise = undefined; throw e; }));

// --------------------------------------------------------------- elements
export const ICONS = {
  good: "M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1Zm-1.2 10L3.9 8.1l1.3-1.3 1.6 1.6 4-4 1.3 1.3Z",
  warn: "M8 1 .7 14.5h14.6ZM7.1 6h1.8v4.4H7.1Zm0 5.4h1.8v1.7H7.1Z",
  bad: "M5.1 1h5.8L15 5.1v5.8L10.9 15H5.1L1 10.9V5.1Zm2 3v5h1.8V4Zm0 6.2V12h1.8v-1.8Z",
  wait: "M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1Zm0 1.8a5.2 5.2 0 1 1 0 10.4A5.2 5.2 0 0 1 8 2.8Z",
  off: "M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1ZM4 7.1h8v1.8H4Z",
};
export const svgIcon = (kind) => svg("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" }, svg("path", { d: ICONS[kind], fill: "currentColor" }));
export const state = (kind, text) => h("span", { class: "state " + kind }, svgIcon(kind), text);
export const decision = (value) => state(value === "fraud" ? "bad" : "good", t(value));
export function meter(value, decided) {
  const fill = h("i");
  fill.style.width = Math.max(2, value * 100) + "%";
  return h("span", { class: "score" }, h("span", { class: "meter " + decided, "aria-hidden": "true" }, fill), score(value));
}
export const heading = (title, lead, ...right) => h("div", { class: "head" },
  h("div", {}, h("h1", {}, title), lead && h("p", { class: "lead" }, lead)), right.length ? h("div", { class: "row" }, right) : null);
export const empty = (title, help) => h("div", { class: "empty" }, h("strong", {}, title), help);
export const facts = (rows) => h("dl", { class: "facts" }, rows.map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value))));
export const failure = (error, retry) => h("div", { class: "panel empty" },
  h("strong", {}, error instanceof ApiError ? error.text : t("err_internal_error")), h("button", { class: "button", type: "button", onclick: retry }, t("retry")));
export function choice(label, values, current, pick) {
  return h("div", { class: "choice", role: "group", "aria-label": label }, values.map(([value, text]) =>
    h("button", { type: "button", "aria-pressed": String(value === current), "data-key": "choice-" + value, onclick: () => pick(value) }, text)));
}
export const periods = (list, current, pick) => choice(t("period"), list.map((p) => [p, t("p_" + p)]), current, pick);
export const table = (columns, rows) => h("div", { class: "scroll" }, h("table", {},
  h("thead", {}, h("tr", {}, columns.map(([name, kind]) => h("th", { scope: "col", class: kind }, name)))), h("tbody", {}, rows)));

/** Replaces the page and keeps the keyboard focus on the same control. */
export function show(...nodes) {
  const key = document.activeElement?.dataset?.key;
  main.replaceChildren(...nodes.flat().filter((n) => n !== null && n !== undefined && n !== false));
  if (key) main.querySelector(`[data-key="${CSS.escape(key)}"]`)?.focus({ preventScroll: true });
}
export function announce(text) {
  $("notice").replaceChildren(...(text ? [h("p", {}, text)] : []));
}

// ----------------------------------------------------------------- detail
export function openDetail(item) {
  const box = $("detail");
  const verdict = item.label === null ? null
    : item.label === 1 ? (item.decision === "fraud" ? "v_caught" : "v_missed") : (item.decision === "fraud" ? "v_false" : "v_ok");
  const copy = h("button", { class: "button", type: "button", onclick: async () => {
    try { await navigator.clipboard.writeText(item.transaction_id); copy.textContent = t("copied"); }
    catch { getSelection().selectAllChildren(box.querySelector("dd")); }
  } }, t("copy"));
  box.replaceChildren(
    h("div", { class: "dialog-head" }, h("h2", { id: "detail-title" }, t("d_title")),
      h("button", { class: "button", type: "button", onclick: () => box.close() }, t("close"))),
    h("p", {}, decision(item.decision)), verdict && h("p", { class: "lead" }, t(verdict)),
    facts([
      [t("d_id"), item.transaction_id], [t("c_score"), meter(item.fraud_score, item.decision)], [t("c_version"), item.model_version],
      [t("d_truth"), item.label === null ? t("d_no_truth") : t(item.label ? "fraud" : "legit")],
      [t("d_sent"), dateTime(item.event_timestamp)], [t("d_created"), dateTime(item.created_at)],
      [t("d_delay"), duration(Math.max(0, (Date.parse(item.created_at) - Date.parse(item.event_timestamp)) / 1000))],
      [t("d_event"), item.event_id], [t("d_ref"), item.features_ref],
    ]), h("p", {}, copy));
  box.showModal();
}
$("detail").addEventListener("click", (event) => { if (event.target === $("detail")) $("detail").close(); });

export function decisionRow(item, columns) {
  const cells = {
    time: () => h("td", {}, columns.includes("truth") ? dateTime(item.created_at) : clock(item.created_at)),
    id: () => h("td", {}, h("button", { class: "link", type: "button", "data-key": item.transaction_id, title: item.transaction_id,
      onclick: (e) => { e.stopPropagation(); openDetail(item); } }, item.transaction_id.slice(0, 8))),
    score: () => h("td", {}, meter(item.fraud_score, item.decision)),
    decision: () => h("td", {}, decision(item.decision)),
    truth: () => h("td", {}, item.label === null ? t("unknown") : t(item.label ? "fraud" : "legit")),
    version: () => h("td", {}, item.model_version),
  };
  return h("tr", { class: "open", onclick: () => openDetail(item) }, columns.map((c) => cells[c]()));
}

// ---------------------------------------------------------------- figures
/** A bar from 0 to 100 %, with an optional limit. */
export function track(share, kind, limit) {
  const fill = h("i", { class: kind }), line = limit === undefined ? null : h("u");
  fill.style.width = Math.min(100, share * 100) + "%";
  if (line) line.style.left = limit * 100 + "%";
  return h("span", { class: "track", "aria-hidden": "true" }, fill, line);
}
export const bars = (rows) => h("dl", { class: "bars" }, rows.map(([name, value, ...tracks]) =>
  h("div", {}, h("dt", {}, name, h("b", {}, value)), h("dd", {}, tracks))));
export const marks = (rows) => h("ul", { class: "marks" }, rows.map(([kind, text]) => h("li", {}, h("i", { class: kind }), text)));
/** A screenshot that opens in full size. */
export const shot = (name) => h("figure", { class: "shot" },
  h("a", { href: `static/shot-${name}.webp`, target: "_blank" },
    h("img", { src: `static/shot-${name}.webp`, alt: t("shot_open", { name: t("shot_" + name) }), width: 1280, height: 800, loading: "lazy" })),
  h("figcaption", {}, t(`shot_${name}_text`)));
/** The recorded tests of docs/evidence/runs, read once. */
let proofsPromise;
export const proofs = () => (proofsPromise ??= api("static/proofs.json").catch((e) => { proofsPromise = undefined; throw e; }));
/** The folder of the repository that holds the proof of a figure. */
export const evidence = (run) => h("a", { href: `${REPOSITORY}/tree/main/docs/evidence/runs/${run}`, target: "_blank", rel: "noreferrer" }, run);
export const command = (text) => h("pre", { class: "command", tabindex: 0 }, h("code", {}, text));
export const strip = (rows) => h("dl", { class: "strip" }, rows.map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value))));
/** Transactions that may wait before the state sentence says it: the limit of the ConsumerLagHigh alert, without its 5 minutes. */
export const LAG_LIMIT = 1000;
export const waiting = (status) => (status.now?.lag > LAG_LIMIT ? status.now.lag : 0);
/** What became of the known frauds of a version: flagged, left to a person, or missed. */
export function fate(v) {
  const frauds = v.caught + v.missed;
  if (!frauds) return null;
  const review = Math.max(0, Math.round((v.recall_with_review ?? 0) * frauds) - v.caught);
  const parts = [["", "fate_caught", v.caught], ["review", "fate_review", review], ["over", "fate_missed", v.missed - review]];
  return h("div", { class: "fate-box" }, h("div", { class: "fate", "aria-hidden": "true" }, parts.filter((p) => p[2]).map(([kind, , n]) => {
    const part = h("i", { class: kind }); part.style.flex = n; return part; })),
    marks(parts.map(([kind, name, n]) => [kind, t(name, { n: number(n) })])));
}
