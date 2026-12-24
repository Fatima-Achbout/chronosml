import { t, has, language, setLanguage, alertText, counted, number, score, percent, clock, dateTime, duration } from "./i18n.js";
import { svg, timeline, lineChart } from "./charts.js";
import { story, platformMap, has3d } from "./scene.js";

const $ = (id) => document.getElementById(id);
const main = $("main");

/** Creates an element. Text is always inserted as text, never as HTML. */
function h(name, attributes = {}, ...children) {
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
class ApiError extends Error {
  constructor(code, message) { super(message); this.code = code; }
  get text() { return has("err_" + this.code) ? t("err_" + this.code, { message: this.message }) : t("err_internal_error"); }
}
async function api(path, options = {}) {
  let response, body;
  try {
    response = await fetch(path, { ...options, signal: AbortSignal.timeout(20000) });
    body = await response.json();
  } catch { throw new ApiError("offline", ""); }
  if (!response.ok) throw new ApiError(body?.error?.code || "internal_error", body?.error?.message || "");
  return body;
}
const query = (values) => new URLSearchParams(Object.entries(values).filter(([, v]) => v !== "" && v !== undefined && v !== null)).toString();
let settingsPromise;
const settings = () => (settingsPromise ??= api("/api/settings").catch((e) => { settingsPromise = undefined; throw e; }));

// --------------------------------------------------------------- elements
const ICONS = {
  good: "M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1Zm-1.2 10L3.9 8.1l1.3-1.3 1.6 1.6 4-4 1.3 1.3Z",
  warn: "M8 1 .7 14.5h14.6ZM7.1 6h1.8v4.4H7.1Zm0 5.4h1.8v1.7H7.1Z",
  bad: "M5.1 1h5.8L15 5.1v5.8L10.9 15H5.1L1 10.9V5.1Zm2 3v5h1.8V4Zm0 6.2V12h1.8v-1.8Z",
  off: "M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1ZM4 7.1h8v1.8H4Z",
};
const state = (kind, text) => h("span", { class: "state " + kind },
  svg("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" }, svg("path", { d: ICONS[kind], fill: "currentColor" })), text);
const decision = (value) => state(value === "fraud" ? "bad" : "good", t(value));
function meter(value, decided) {
  const fill = h("i");
  fill.style.width = Math.max(2, value * 100) + "%";
  return h("span", { class: "score" }, h("span", { class: "meter " + decided, "aria-hidden": "true" }, fill), score(value));
}
const heading = (title, lead, ...right) => h("div", { class: "head" },
  h("div", {}, h("h1", {}, title), lead && h("p", { class: "lead" }, lead)), right.length ? h("div", { class: "row" }, right) : null);
const empty = (title, help) => h("div", { class: "empty" }, h("strong", {}, title), help);
const facts = (rows) => h("dl", { class: "facts" }, rows.map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value))));
const failure = (error, retry) => h("div", { class: "panel empty" },
  h("strong", {}, error instanceof ApiError ? error.text : t("err_internal_error")), h("button", { class: "button", type: "button", onclick: retry }, t("retry")));
function choice(label, values, current, pick) {
  return h("div", { class: "choice", role: "group", "aria-label": label }, values.map(([value, text]) =>
    h("button", { type: "button", "aria-pressed": String(value === current), "data-key": "choice-" + value, onclick: () => pick(value) }, text)));
}
const periods = (list, current, pick) => choice(t("period"), list.map((p) => [p, t("p_" + p)]), current, pick);
const table = (columns, rows) => h("div", { class: "scroll" }, h("table", {},
  h("thead", {}, h("tr", {}, columns.map(([name, kind]) => h("th", { scope: "col", class: kind }, name)))), h("tbody", {}, rows)));

/** Replaces the page and keeps the keyboard focus on the same control. */
function show(...nodes) {
  const key = document.activeElement?.dataset?.key;
  main.replaceChildren(...nodes.flat().filter((n) => n !== null && n !== undefined && n !== false));
  if (key) main.querySelector(`[data-key="${CSS.escape(key)}"]`)?.focus({ preventScroll: true });
}
function announce(text) {
  $("notice").replaceChildren(...(text ? [h("p", {}, text)] : []));
}

// ----------------------------------------------------------------- detail
function openDetail(item) {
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

function decisionRow(item, columns) {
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

// ------------------------------------------------------------------- home
/** Each step: title, text, then its measured figures. The scenes of scene.js follow the same order. */
const STORY = [["s0_title", "s0_text"],
  ["s1_title", "s1_text", ["s1_n1", "s1_l1"], ["s1_n2", "s1_l2"]], ["s2_title", "s2_text", ["s2_n1", "s2_l1"], ["s2_n2", "s2_l2"]],
  ["s3_title", "s3_text", ["s3_n1", "s3_l1"], ["s3_n2", "s3_l2"]], ["s4_title", "s4_text", ["s4_n1", "s4_l1"], ["s4_n2", "s4_l2"]],
  ["s5_title", "s5_text", ["s5_n1", "s5_l1"], ["s5_n2", "s5_l2"]], ["s6_title", "s6_text"]];
const home = { measures: null, stop: null };
async function loadHome() { home.measures ??= await api("/static/measures.json"); }
function leaveHome() {
  home.stop?.();
  home.stop = null;
  document.body.classList.remove("telling");
}
function drawHome() {
  leaveHome();
  document.body.classList.add("telling");
  const stage = h("div", { class: "stage" }), last = STORY.length - 1;
  const actions = () => h("p", { class: "row" }, h("a", { class: "button main", href: "#live" }, t("open_console")), h("a", { class: "button", href: "#test" }, t("try_one")));
  const steps = STORY.map(([title, text, ...figures], k) => h("section", { class: "step", id: "step-" + k }, h("div", { class: "words" },
    h(k ? "h2" : "h1", {}, t(title)), h("p", { class: "lead" }, t(text)),
    figures.length > 0 && h("dl", { class: "figures" }, figures.map(([value, label]) => h("div", {}, h("dt", {}, t(label)), h("dd", {}, t(value))))),
    (k === 0 || k === last) && actions(), k === 0 && h("p", { class: "hint" }, t("scroll_hint")))));
  const squares = h("nav", { class: "squares", "aria-label": t("story_steps") }, STORY.map(([title], k) =>
    h("button", { type: "button", title: t(title), "aria-label": t(title), onclick: () => steps[k].scrollIntoView({ behavior: "smooth" }) })));
  show(h("div", { class: "story" }, stage, squares, steps));
  const position = () => Math.min(last, Math.max(0, -steps[0].getBoundingClientRect().top / steps[0].offsetHeight));
  const mark = () => {
    const now = position(), step = Math.round(now);
    stage.dataset.tone = now < 0.55 || now > last - 0.45 ? "navy" : "pale";
    steps.forEach((node, k) => { node.dataset.tone = k === 0 || k === last ? "navy" : "pale"; });
    [...squares.children].forEach((node, k) => node.setAttribute("aria-current", String(k === step)));
  };
  addEventListener("scroll", mark, { passive: true });
  mark();
  let end = null;
  if (has3d()) {
    end = story(stage, { measures: home.measures, position, note: (key) => {
      const node = h("span", { class: "note3d", hidden: true }, t(key));
      stage.append(node);
      return node;
    } });
  } else stage.append(h("p", { class: "hint no3d" }, t("no_3d")));
  home.stop = () => { end?.(); removeEventListener("scroll", mark); };
}

// ------------------------------------------------------------------- live
const live = { period: "15m", paused: false, asTable: false, data: null };
async function loadLive() {
  const [config, data, status, series] = await Promise.all([settings(), api("/api/live?period=" + live.period),
    api("/api/status"), api("/api/series?period=" + live.period).catch(() => null)]);
  live.data = { config, data, status, series, period: live.period, at: Date.now() };
}
function liveTable({ data }) {
  const rows = data.alerts.map((item) => decisionRow(item, ["time", "id", "score", "decision", "version"]));
  return rows.length ? table([[t("c_time")], [t("c_id")], [t("c_score")], [t("c_decision")], [t("c_version")]], rows)
    : empty(t("recent_none", { period: t("in_" + live.data.period) }));
}
function drawLive() {
  const { config, data, status, series, period, at } = live.data;
  const inPeriod = t("in_" + period), total = number(data.total);
  const title = !data.total ? t("live_title_none", { period: inPeriod })
    : !data.flagged ? t("live_title_zero", { total }) : data.flagged === 1 ? t("live_title_one", { total })
    : t("live_title", { total, flagged: number(data.flagged) });
  const alerts = status.alerts?.length || 0;
  const lead = !status.inference.ready ? t("live_down") : alerts ? counted("live_alerts", alerts, { period: inPeriod }) : t("live_ok", { period: inPeriod });
  const now = status.now || {}, missing = t("not_measured");
  const chart = h("div", { class: "chart" });
  const drawing = (kind) => ({
    flag: svg("path", { class: "flag", d: "M10,0l6,6l-6,6l-6,-6z" }), dot: svg("circle", { class: "dot", cx: 10, cy: 6, r: 3 }),
    rate: svg("path", { class: "line", d: "M1,6H19" }), forecast: svg("path", { class: "line forecast", d: "M1,6H19" }),
  })[kind];
  const key = (kind, text) => h("li", {}, svg("svg", { class: "key", viewBox: "0 0 20 12", "aria-hidden": "true" }, drawing(kind)), text);
  const draw = () => timeline(chart, { live: data, series: series?.series, now: series?.now ?? at / 1000,
    seconds: series?.seconds ?? { "5m": 300, "15m": 900, "1h": 3600 }[period], step: series?.step ?? 15, threshold: config.threshold,
    label: t("live_chart_label", { period: inPeriod }), open: openDetail });
  const update = async (change) => { Object.assign(live, change); await refresh(); };
  show(
    heading(title, lead, periods(["5m", "15m", "1h"], live.period, (p) => update({ period: p })),
      h("button", { class: "button", type: "button", "data-key": "pause", onclick: () => { live.paused = !live.paused; live.paused ? drawLive() : refresh(); } }, t(live.paused ? "resume" : "pause"))),
    h("section", { class: "strip-box" }, h("h2", {}, t("right_now")), h("dl", { class: "strip" }, [
      [t("f_rate"), now.rate == null ? missing : t("per_second", { n: number(now.rate, 1) })],
      [t("f_forecast"), now.forecast == null ? missing : t("per_second", { n: number(now.forecast, 1) })],
      [t("f_scoring"), now.scoring_p99 == null ? missing : duration(now.scoring_p99)],
      [t("f_lag"), now.lag == null ? missing : number(now.lag)],
      [t("f_replicas"), now.replicas == null ? missing : number(now.replicas)],
      [t("f_version"), status.inference.model_version || missing],
    ].map(([name, value]) => h("div", {}, h("dt", {}, name), h("dd", {}, value))))),
    h("div", { class: "panel" },
      h("div", { class: "row head" }, h("h2", {}, t("chart_scores")),
        h("button", { class: "button", type: "button", "data-key": "view", onclick: () => { live.asTable = !live.asTable; drawLive(); } }, t(live.asTable ? "chart_view" : "table_view"))),
      !data.total ? empty(t("live_title_none", { period: inPeriod }), t("live_empty_help"))
        : live.asTable ? liveTable(live.data)
        : [chart, h("ul", { class: "legend" }, key("flag", t("key_flag")),
          key("dot", data.sample_step > 1 ? t("key_dot_sample", { n: number(data.sample_step) }) : t("key_dot")),
          key("rate", t("key_rate")), key("forecast", t("key_forecast")))],
      !series && h("p", { class: "problem" }, t("err_metrics_unavailable"))),
    h("section", {}, h("h2", {}, t("recent")),
        data.alerts.length ? [table([[t("c_time")], [t("c_id")], [t("c_score")], [t("c_version")]],
          data.alerts.slice(0, 8).map((item) => decisionRow(item, ["time", "id", "score", "version"]))),
          h("p", {}, h("a", { href: "#decisions?" + query({ outcome: "fraud", period }) }, t("all_flagged")))]
          : h("p", { class: "note" }, t("recent_none", { period: inPeriod })),
      h("p", { class: "note" }, live.paused ? t("paused") + ". " : "", t("updated", { time: clock(at) }), ". ", t("p99_help"))));
  if (chart.isConnected) draw();
}

// -------------------------------------------------------------- decisions
const OUTCOMES = ["all", "fraud", "review", "legit", "missed", "false_alarm"], PERIODS = ["5m", "15m", "1h", "24h", "7d"];
const decisions = { filters: null, items: [], next: null, error: null, loading: false };
const cleanId = (value) => value.trim().toLowerCase();
const validId = (value) => value === "" || /^(?=.*[0-9a-f])[0-9a-f-]{1,36}$/.test(value) && value.replaceAll("-", "").length <= 32;
function readFilters(params) {
  const period = params.get("period"), outcome = params.get("outcome"), minimum = Number(params.get("min_score"));
  return { period: PERIODS.includes(period) ? period : "24h", outcome: OUTCOMES.includes(outcome) ? outcome : "all",
    q: cleanId(params.get("q") || "").slice(0, 36), min_score: minimum > 0 && minimum <= 1 ? String(minimum) : "" };
}
const filterQuery = (f) => query({ ...f, outcome: f.outcome === "all" ? "" : f.outcome });
async function loadDecisions(more = false) {
  const f = decisions.filters, mine = filterQuery(f);
  if (!validId(f.q)) { Object.assign(decisions, { items: [], next: null, error: null }); return; }
  const page = await api("/api/decisions?" + query({ ...f, before: more ? decisions.next : "" }));
  if (filterQuery(decisions.filters) !== mine) return; // the filters changed while this answer was on its way
  decisions.items = more ? decisions.items.concat(page.items) : page.items;
  decisions.next = page.next;
}
function setFilters(change) {
  const f = { ...decisions.filters, ...change };
  const target = "#decisions?" + filterQuery(f);
  if (location.hash !== target) location.replace(target);
}
let typing;
function drawDecisions() {
  const f = decisions.filters, bad = !validId(f.q);
  const search = h("input", { id: "q", type: "search", value: f.q, maxlength: 36, placeholder: t("search_hint"), autocomplete: "off", spellcheck: "false",
    "data-key": "q", "aria-invalid": bad && "true", "aria-describedby": bad && "q-problem",
    oninput: (e) => { clearTimeout(typing); const value = cleanId(e.target.value); typing = setTimeout(() => setFilters({ q: value }), 400); } });
  const select = h("select", { id: "outcome", "data-key": "outcome", onchange: (e) => setFilters({ outcome: e.target.value }) },
    OUTCOMES.map((o) => h("option", { value: o, selected: o === f.outcome }, t("o_" + o))));
  const minimum = h("select", { id: "min", "data-key": "min", onchange: (e) => setFilters({ min_score: e.target.value }) },
    [...new Set(["", "0.1", "0.5", "0.9", f.min_score])].map((v) => h("option", { value: v, selected: v === f.min_score }, number(Number(v), 3))));
  const selection = search === document.activeElement;
  const keep = document.activeElement?.id === "q" ? [document.activeElement.selectionStart, document.activeElement.value] : null;
  if (keep) search.value = keep[1];
  const filtered = f.q || f.min_score || f.outcome !== "all";
  const more = h("button", { class: "button", type: "button", "data-key": "more", onclick: async () => {
    more.disabled = true;
    try { await loadDecisions(true); drawDecisions(); announce(""); } catch (e) { more.disabled = false; announce(e.text || t("err_internal_error")); }
  } }, t("more"));
  show(
    heading(t("dec_title"), t("dec_lead"), !bad && decisions.items.length
      ? h("a", { class: "button", href: "/api/decisions.csv?" + filterQuery(f), download: "chronosml-decisions.csv", title: t("export_limit") }, t("export")) : null),
    h("div", { class: "filters" },
      h("div", { class: "field" }, h("span", {}, t("period")), periods(PERIODS, f.period, (p) => setFilters({ period: p }))),
      h("div", { class: "field" }, h("label", { for: "outcome" }, t("result")), select),
      h("div", { class: "field" }, h("label", { for: "min" }, t("min_score")), minimum),
      h("div", { class: "field" }, h("label", { for: "q" }, t("search")), search),
      filtered && h("button", { class: "button", type: "button", onclick: () => setFilters({ q: "", min_score: "", outcome: "all" }) }, t("reset"))),
    bad ? h("p", { class: "problem", id: "q-problem" }, t("bad_id"))
      : decisions.items.length ? [table([[t("c_time")], [t("c_id")], [t("c_score")], [t("c_decision")], [t("c_truth")], [t("c_version")]],
        decisions.items.map((item) => decisionRow(item, ["time", "id", "score", "decision", "truth", "version"]))),
        h("p", { class: "row" }, decisions.next && more, h("span", { class: "note" }, t("shown", { n: number(decisions.items.length) })))]
      : empty(t("dec_none"), t("dec_none_help")));
  if (keep && !selection) search.setSelectionRange(keep[0], keep[0]);
}

// ------------------------------------------------------------------- test
const V = Array.from({ length: 28 }, (_, i) => "V" + (i + 1));
const test = { samples: null, chosen: 0, values: null, open: false, result: null, stale: false, error: null, busy: false, bad: new Set() };
const pick = (index) => Object.assign(test, { chosen: index, values: Object.fromEntries(Object.entries({ Amount: test.samples[index].amount,
  ...test.samples[index].features }).map(([k, v]) => [k, String(v)])), stale: Boolean(test.result), bad: new Set() });
async function loadTest() {
  await settings();
  test.reviewScore = (await settings()).review_score;
  if (!test.samples) { test.samples = await api("/static/samples.json"); pick(0); }
}
const parse = (text) => { const clean = String(text).trim().replace(",", "."); return clean === "" ? NaN : Number(clean); };
function newId() {
  if (crypto.randomUUID) return crypto.randomUUID(); // only on https and localhost
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  return [...b].map((v, i) => ([4, 6, 8, 10].includes(i) ? "-" : "") + v.toString(16).padStart(2, "0")).join("");
}
async function analyse(event) {
  event.preventDefault();
  if (test.busy) return;
  const numbers = Object.fromEntries(Object.entries(test.values).map(([k, v]) => [k, parse(v)]));
  test.bad = new Set(Object.keys(numbers).filter((k) => !Number.isFinite(numbers[k]) || (k === "Amount" && numbers[k] < 0)));
  test.error = test.bad.size ? t("bad_number") : null;
  if (V.some((name) => test.bad.has(name))) test.open = true;
  if (test.bad.size) return drawTest();
  const { Amount: amount, ...features } = numbers;
  test.busy = true;
  drawTest();
  try {
    test.result = await api("/api/score", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ transaction_id: newId(), features, amount }) });
    test.stale = false;
  } catch (e) { test.error = e.text || t("err_internal_error"); test.result = null; }
  test.busy = false;
  if (route().name === "test") drawTest();
}
function resultView() {
  const r = test.result;
  if (!r) return h("div", { class: "panel" }, empty(t("res_none"), t("res_none_help")));
  const at = (value) => Math.min(100, Math.max(0, value * 100));
  const fill = h("div", { class: "fill" }), mark = h("div", { class: "mark" }, h("span", {}, t("threshold", { value: number(r.threshold, 2) })));
  const value = h("div", { class: "value" }, score(r.fraud_score));
  fill.style.width = at(r.fraud_score) + "%"; mark.style.left = at(r.threshold) + "%"; value.style.left = Math.min(96, Math.max(4, at(r.fraud_score))) + "%";
  const review = r.decision === "legit" && r.fraud_score >= test.reviewScore;
  const values = { score: score(r.fraud_score), threshold: number(r.threshold, 2) };
  return h("div", { class: "panel result" }, h("h2", {}, t(review ? "res_review" : "res_" + r.decision)),
    h("p", { class: "lead" }, t(review ? "res_review_help" : `res_${r.decision}_help`, values)),
    h("div", { class: "scale " + r.decision, "aria-hidden": "true" }, fill, mark, value),
    facts([[t("f_version"), r.model_version], [t("res_time"), duration(r.milliseconds / 1000)]]),
    test.stale && h("p", { class: "note" }, t("res_changed")));
}
function drawTest() {
  const field = (name, label) => h("div", { class: "field" }, h("label", { for: "f-" + name }, label),
    h("input", { id: "f-" + name, "data-key": "f-" + name, inputmode: "text", autocomplete: "off", value: test.values[name],
      "aria-invalid": test.bad.has(name) && "true", oninput: (e) => {
        test.values[name] = e.target.value;
        if (test.result && !test.stale) { test.stale = true; $("result").replaceChildren(resultView()); }
      } }));
  show(heading(t("test_title"), t("test_lead")),
    h("div", { class: "split" },
      h("section", {}, h("h2", {}, t("examples")),
        h("ul", { class: "samples" }, test.samples.map((s, i) => h("li", {}, h("button", { type: "button", class: "button", "data-key": "sample-" + i,
          "aria-pressed": String(i === test.chosen), onclick: () => { pick(i); test.error = null; drawTest(); } },
          h("span", {}, t(s.label ? "ex_fraud" : "ex_legit")), h("small", {}, t("amount") + " " + number(s.amount, 2)))))),
        h("form", { novalidate: true, onsubmit: analyse },
          h("div", { class: "two" }, field("Amount", t("amount")), field("Time", t("time"))),
          h("details", { open: test.open, ontoggle: (e) => { test.open = e.target.open; } }, h("summary", {}, t("advanced")),
            h("p", { class: "note" }, t("advanced_help")), h("div", { class: "features" }, V.map((name) => field(name, name)))),
          test.error && h("p", { class: "problem", role: "alert" }, test.error),
          h("button", { class: "button main", type: "submit", "data-key": "analyse", "aria-disabled": test.busy && "true" }, t(test.busy ? "analysing" : "analyse")))),
      h("section", { id: "result", "aria-live": "polite" }, resultView())));
}

// ------------------------------------------------------------------ model
const model = { period: "24h", data: null };
async function loadModel() {
  const [config, data, status] = await Promise.all([settings(), api("/api/model?period=" + model.period), api("/api/status")]);
  model.data = { config, data, status };
}
const toolLinks = (config, names) => {
  const links = names.filter((n) => config.links[n]);
  return links.length ? h("section", {}, h("h2", {}, t("tools")), h("p", { class: "row" }, links.map((n) =>
    h("a", { class: "button", href: config.links[n], target: "_blank", rel: "noreferrer" }, t("open_" + n))))) : null;
};
function drawModel() {
  const { config, data, status } = model.data, version = status.inference.model_version, q = data.quality;
  const share = (v) => (v === null ? t("none") : percent(v));
  show(heading(version ? t("model_title", { version }) : t("model_title_none"), t("model_lead", { threshold: number(config.threshold, 2) }),
      periods(["1h", "24h", "7d"], model.period, (p) => { model.period = p; refresh(); })),
    h("div", { class: "panel" }, h("h2", {}, t("versions")), h("p", { class: "note" }, t("versions_note")),
      data.versions.length ? table([[t("c_version")], [t("m_total"), "num"], [t("m_flagged"), "num"], [t("m_labelled"), "num"], [t("m_precision"), "num"],
        [t("m_recall"), "num"], [t("o_review"), "num"], [t("m_recall_review"), "num"], [t("o_false_alarm"), "num"], [t("o_missed"), "num"]], data.versions.map((v) => h("tr", {},
        h("td", {}, v.model_version, v.model_version === version ? ` (${t("in_service")})` : ""),
        [number(v.total), number(v.flagged), number(v.labelled), share(v.precision), share(v.recall), number(v.review), share(v.recall_with_review), number(v.false_alarms), number(v.missed)]
          .map((c) => h("td", { class: "num" }, c))))) : empty(t("live_title_none", { period: t("in_" + model.period) }))),
    h("section", {}, h("h2", {}, t("quality")),
      !q ? h("p", { class: "problem" }, t("err_metrics_unavailable"))
        : q.drift_last_run === null ? h("p", { class: "note" }, t("q_never"))
        : facts([
          [t("q_drift"), state(q.drift_detected ? "warn" : "good", t(q.drift_detected ? "q_drifted" : "q_none"))],
          ...(q.drift_share === null ? [] : [[t("q_share"), percent(q.drift_share)]]),
          [t("q_data"), q.data_quality_alerts === null ? t("none") : state(q.data_quality_alerts ? "warn" : "good", q.data_quality_alerts ? t("q_data_bad", { n: number(q.data_quality_alerts) }) : t("q_data_ok"))],
          [t("q_perf"), q.performance_alert === null ? t("none") : state(q.performance_alert ? "warn" : "good", t(q.performance_alert ? "q_perf_bad" : "q_perf_ok"))],
          [t("q_last"), dateTime(q.drift_last_run * 1000)],
        ])), toolLinks(config, ["mlflow", "prefect"]));
}

// --------------------------------------------------------------- platform
const platform = { period: "1h", data: null, map: null };
function leavePlatform() { platform.map?.stop(); platform.map = null; }
/** The 3D map is kept between two refreshes and drawn again only when a state or the language changes. */
function serviceMap(rows) {
  const key = language + rows.map((r) => r.name + r.kind).join();
  if (platform.map?.key === key) return platform.map.host;
  leavePlatform();
  const host = h("div", { class: "map" });
  const stop = platformMap(host, rows, (name, kind) => {
    const node = h("span", { class: "place " + kind }, h("b", {}, name), kind !== "good" && kind !== "off" ? state(kind, rows.find((r) => r.name === name).text) : null);
    host.append(node);
    return node;
  });
  platform.map = { key, host, stop };
  return host;
}
async function loadPlatform() {
  const [config, status, series] = await Promise.all([settings(), api("/api/status"), api("/api/series?period=" + platform.period).catch(() => null)]);
  platform.data = { config, status, series };
}
function serviceRows(status) {
  const rows = (status.services || []).map((s) => {
    const kind = s.up === s.total ? "good" : s.up ? "warn" : "bad";
    return { name: s.service, kind, text: s.total > 1 ? t("s_partial", s) : t(s.up ? "s_up" : "s_down") };
  });
  const api = rows.find((r) => r.name === "inference-api");
  if (!api) rows.push({ name: "inference-api", kind: status.inference.ready ? "good" : status.inference.reachable ? "warn" : "bad",
    text: t(status.inference.ready ? "s_up" : status.inference.reachable ? "s_not_ready" : "s_down") });
  else if (!status.inference.ready && api.kind === "good") Object.assign(api, { kind: "warn", text: t("s_not_ready") });
  if (!rows.some((r) => r.name === "postgres")) rows.push({ name: "postgres", kind: status.database ? "good" : "bad", text: t(status.database ? "s_up" : "s_down") });
  const queue = status.inference.checks?.redpanda;
  if (queue && !rows.some((r) => r.name === "redpanda")) rows.push({ name: "redpanda", kind: queue === "ok" ? "good" : "bad", text: t(queue === "ok" ? "s_up" : "s_down") });
  if (!status.services) rows.push({ name: "victoriametrics", kind: "bad", text: t("s_down") });
  return rows.sort((a, b) => a.name.localeCompare(b.name));
}
const role = (name) => { const key = "r_" + name.replaceAll("-", "_"); return has(key) ? t(key) : ""; };
function drawPlatform() {
  const { config, status, series } = platform.data, rows = serviceRows(status), wrong = rows.filter((r) => r.kind !== "good").length;
  const kinds = { critical: "bad", warning: "warn" };
  const charts = [
    ["rate", {}, (v) => number(v, 1)], ["latency", { limit: 0.02 }, (v) => duration(v)],
    ["lag", { limit: 1000 }, (v) => number(v)], ["replicas", { limit: 4 }, (v) => number(v, 1)],
  ].map(([name, options, format]) => {
    const host = h("div", { class: "chart" });
    return { host, node: h("div", {}, h("h3", {}, t("t_" + name)), h("p", {}, t(`t_${name}_d`)), host),
      draw: () => lineChart(host, { points: series.series[name === "latency" ? "latency_p99" : name], now: series.now, seconds: series.seconds,
        step: series.step, format, label: t("t_" + name), ...options }) };
  });
  show(heading(wrong ? counted("plat_bad", wrong) : t("plat_ok"), t("plat_lead")),
    has3d() && innerWidth >= 720 && h("section", { class: "map-box" }, h("h2", {}, t("platform_map")), serviceMap(rows)),
    h("div", { class: "split" },
      h("section", {}, h("h2", {}, t("services")), table([[t("c_service")], [t("c_role")], [t("c_state")]], rows.map((r) =>
        h("tr", {}, h("td", {}, r.name), h("td", {}, role(r.name)), h("td", {}, state(r.kind, r.text)))))),
      h("section", {}, h("h2", {}, t("alerts")), status.alerts === null ? h("p", { class: "problem" }, t("err_metrics_unavailable"))
        : status.alerts.length ? h("ul", { class: "alerts" }, status.alerts.map((a) => {
          const [title, help] = alertText(a.name);
          return h("li", {}, state(kinds[a.severity] || "off", ""), h("div", {}, h("strong", {}, title), h("p", {}, help, a.service ? ` (${t("of_service", { name: a.service })})` : "")));
        })) : h("p", { class: "note" }, t("alerts_none")))),
    h("section", {}, h("div", { class: "head" }, h("h2", {}, t("trends")), periods(["15m", "1h", "24h", "7d"], platform.period, (p) => { platform.period = p; refresh(); })),
      series ? h("div", { class: "multiples" }, charts.map((c) => c.node)) : h("p", { class: "problem" }, t("err_metrics_unavailable"))),
    toolLinks(config, ["grafana", "argocd", "prefect", "mlflow"]));
  if (series) charts.forEach((c) => c.draw());
}

// ----------------------------------------------------------------- router
const PAGES = {
  home: { load: loadHome, draw: drawHome, leave: leaveHome, ready: () => home.measures },
  live: { load: loadLive, draw: drawLive, every: 5000, idle: () => live.paused, ready: () => live.data },
  decisions: { load: loadDecisions, draw: drawDecisions, ready: () => decisions.filters, start: (params) => { decisions.filters = readFilters(params); } },
  test: { load: loadTest, draw: drawTest, ready: () => test.samples },
  model: { load: loadModel, draw: drawModel, every: 30000, ready: () => model.data },
  platform: { load: loadPlatform, draw: drawPlatform, leave: leavePlatform, every: 10000, ready: () => platform.data },
};
function route() {
  const [name, search = ""] = location.hash.slice(1).split("?");
  return { name: name in PAGES ? name : "home", params: new URLSearchParams(search) };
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
function chrome() {
  const { name } = route(), dark = document.documentElement.dataset.theme === "dark";
  document.documentElement.lang = language;
  document.title = t("nav_" + name) + " - ChronosML";
  $("skip").textContent = t("skip");
  $("footer").textContent = t("footer");
  $("language").textContent = t("other_language");
  $("language").lang = language === "fr" ? "en" : "fr";
  $("theme").textContent = t(dark ? "theme_light" : "theme_dark");
  $("nav").replaceChildren(...Object.keys(PAGES).map((p) => h("a", { href: "#" + p, "aria-current": p === name && "page" }, t("nav_" + p))));
}
function go() {
  const { name, params } = route(), changed = name !== shown;
  clearTimeout(typing);
  PAGES[name].start?.(params);
  chrome();
  announce("");
  if (changed) { PAGES[shown]?.leave?.(); shown = null; show(h("p", { class: "empty" }, t("loading"))); scrollTo(0, 0); }
  refresh();
}
function setTheme(value) { document.documentElement.dataset.theme = value; }
let stored = null;
try { stored = localStorage.getItem("chronosml-theme"); } catch { /* private window */ }
setTheme(stored === "dark" || stored === "light" ? stored : matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
$("theme").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  setTheme(next);
  try { localStorage.setItem("chronosml-theme", next); } catch { /* kept for this visit only */ }
  chrome();
});
$("language").addEventListener("click", () => {
  setLanguage(language === "fr" ? "en" : "fr");
  chrome();
  if (shown) PAGES[shown].draw(); else go();
});
$("skip").addEventListener("click", (event) => { event.preventDefault(); main.focus(); });
addEventListener("hashchange", go);
let resizing, width = innerWidth;
addEventListener("resize", () => {
  clearTimeout(resizing);
  resizing = setTimeout(() => { if (innerWidth !== width && (shown === "live" || shown === "platform")) PAGES[shown].draw(); width = innerWidth; }, 150);
});
go();
