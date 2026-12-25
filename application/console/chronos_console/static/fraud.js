// Fraud detection: live transactions, test of a transaction, decision history.
import { t, counted, number, score, clock, duration } from "./i18n.js";
import { svg, timeline } from "./charts.js";
import { h, api, query, settings, router, heading, empty, facts, choice, periods, table, show, announce, openDetail, decisionRow, strip, waiting } from "./core.js";

// ------------------------------------------------------------------- live
export const live = { period: "15m", paused: false, asTable: false, data: null };
export async function loadLive() {
  const [config, data, status, series] = await Promise.all([settings(), api("/api/live?period=" + live.period),
    api("/api/status"), api("/api/series?period=" + live.period).catch(() => null)]);
  live.data = { config, data, status, series, period: live.period, at: Date.now() };
}
function liveTable({ data }) {
  const rows = data.alerts.map((item) => decisionRow(item, ["time", "id", "score", "decision", "version"]));
  return rows.length ? table([[t("c_time")], [t("c_id")], [t("c_score")], [t("c_decision")], [t("c_version")]], rows)
    : empty(t("recent_none", { period: t("in_" + live.data.period) }));
}
export function drawLive() {
  const { config, data, status, series, period, at } = live.data;
  const inPeriod = t("in_" + period), total = number(data.total);
  const title = !data.total ? t("live_title_none", { period: inPeriod })
    : !data.flagged ? t("live_title_zero", { total }) : data.flagged === 1 ? t("live_title_one", { total })
    : t("live_title", { total, flagged: number(data.flagged) });
  const alerts = status.alerts?.length || 0;
  const lead = !status.inference.ready ? t("live_down") : alerts ? counted("live_alerts", alerts, { period: inPeriod })
    : waiting(status) ? t("live_waiting", { period: inPeriod }) : t("live_ok", { period: inPeriod });
  const now = status.now || {}, missing = t("not_measured");
  const chart = h("div", { class: "chart" });
  const drawing = (kind) => ({
    flag: svg("path", { class: "flag", d: "M10,0l6,6l-6,6l-6,-6z" }), dot: svg("circle", { class: "dot", cx: 10, cy: 6, r: 3 }),
    rate: svg("path", { class: "line", d: "M1,6H19" }), forecast: svg("path", { class: "line forecast", d: "M1,6H19" }),
  })[kind];
  const key = (kind, text) => h("li", {}, svg("svg", { class: "swatch", viewBox: "0 0 20 12", "aria-hidden": "true" }, drawing(kind)), text);
  const draw = () => timeline(chart, { live: data, series: series?.series, now: series?.now ?? at / 1000,
    seconds: series?.seconds ?? { "5m": 300, "15m": 900, "1h": 3600 }[period], step: series?.step ?? 15, threshold: config.threshold,
    label: t("live_chart_label", { period: inPeriod }), open: openDetail });
  const update = async (change) => { Object.assign(live, change); await router.refresh(); };
  show(
    heading(title, lead, periods(["5m", "15m", "1h"], live.period, (p) => update({ period: p })),
      h("button", { class: "button", type: "button", "data-key": "pause", onclick: () => { live.paused = !live.paused; live.paused ? drawLive() : router.refresh(); } }, t(live.paused ? "resume" : "pause"))),
    h("section", { class: "strip-box" }, h("h2", {}, t("right_now")), strip([
      [t("f_rate"), now.rate == null ? missing : t("per_second", { n: number(now.rate, 1) })],
      [t("f_forecast"), now.forecast == null ? missing : t("per_second", { n: number(now.forecast, 1) })],
      [t("f_scoring"), now.scoring_p99 == null ? missing : duration(now.scoring_p99)],
      [t("f_lag"), now.lag == null ? missing : number(now.lag)],
      [t("f_replicas"), now.replicas == null ? missing : number(now.replicas)],
      [t("f_version"), status.inference.model_version || missing],
    ])),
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
export const decisions = { filters: null, items: [], next: null, error: null, loading: false };
const cleanId = (value) => value.trim().toLowerCase();
const validId = (value) => value === "" || /^(?=.*[0-9a-f])[0-9a-f-]{1,36}$/.test(value) && value.replaceAll("-", "").length <= 32;
export function readFilters(params) {
  const period = params.get("period"), outcome = params.get("outcome"), minimum = Number(params.get("min_score"));
  return { period: PERIODS.includes(period) ? period : "24h", outcome: OUTCOMES.includes(outcome) ? outcome : "all",
    q: cleanId(params.get("q") || "").slice(0, 36), min_score: minimum > 0 && minimum <= 1 ? String(minimum) : "" };
}
const filterQuery = (f) => query({ ...f, outcome: f.outcome === "all" ? "" : f.outcome });
export async function loadDecisions(more = false) {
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
export const stopTyping = () => clearTimeout(typing);
export function drawDecisions() {
  const f = decisions.filters, bad = !validId(f.q);
  const search = h("input", { id: "q", type: "search", value: f.q, maxlength: 36, placeholder: t("search_hint"), autocomplete: "off", spellcheck: "false",
    "data-key": "q", "aria-invalid": bad && "true", "aria-describedby": bad && "q-problem",
    oninput: (e) => { stopTyping(); const value = cleanId(e.target.value); typing = setTimeout(() => setFilters({ q: value }), 400); } });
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
export const test = { samples: null, chosen: 0, values: null, open: false, result: null, stale: false, error: null, busy: false, bad: new Set() };
const pick = (index) => Object.assign(test, { chosen: index, values: Object.fromEntries(Object.entries({ Amount: test.samples[index].amount,
  ...test.samples[index].features }).map(([k, v]) => [k, String(v)])), stale: Boolean(test.result), bad: new Set() });
export async function loadTest() {
  await settings();
  test.reviewScore = (await settings()).review_score;
  if (!test.samples) { test.samples = await api("static/samples.json"); pick(0); }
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
  if (router.current() === "test") drawTest();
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
export function drawTest() {
  const field = (name, label) => h("div", { class: "field" }, h("label", { for: "f-" + name }, label),
    h("input", { id: "f-" + name, "data-key": "f-" + name, inputmode: "text", autocomplete: "off", value: test.values[name],
      "aria-invalid": test.bad.has(name) && "true", oninput: (e) => {
        test.values[name] = e.target.value;
        if (test.result && !test.stale) { test.stale = true; document.getElementById("result").replaceChildren(resultView()); }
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
