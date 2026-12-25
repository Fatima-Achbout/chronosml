// Fraud detection: live transactions, test of a transaction, decision history.
import { t, counted, number, percent, score, clock, duration } from "./i18n.js";
import { svg, timeline, gauge, profile } from "./charts.js";
import { h, api, query, settings, router, state, heading, empty, facts, periods, table, show, announce, openDetail, decisionRow, waiting, panel, board, kpis, chartBox, outcomes, fate, open } from "./core.js";

// ------------------------------------------------------------------- live
export const live = { period: "15m", paused: false, asTable: false, data: null, seen: null };
export async function loadLive() {
  const [config, data, status, series, stats] = await Promise.all([settings(), api("/api/live?period=" + live.period),
    api("/api/status"), ...["series", "stats"].map((name) => api(`/api/${name}?period=${live.period}`).catch(() => null))]);
  live.data = { config, data, status, series, stats, period: live.period, at: Date.now() };
}
export function drawLive() {
  const { config, data, status, series, stats, period, at } = live.data, inPeriod = t("in_" + period), alerts = status.alerts?.length || 0;
  const health = live.paused ? state("off", t("paused")) : !status.inference.ready ? state("bad", t("live_down")) : alerts ? state("warn", counted("al_title", alerts))
    : waiting(status) ? state("warn", t("ov_waiting", { n: number(waiting(status)) })) : state("good", t("live_ok"));
  const now = status.now || {}, missing = t("not_measured"), line = (name) => series?.series[name].map((p) => p[1]), chart = chartBox();
  const drawing = (kind) => ({
    flag: svg("path", { class: "flag", d: "M10,0l6,6l-6,6l-6,-6z" }), dot: svg("circle", { class: "dot", cx: 10, cy: 6, r: 3 }),
    rate: svg("path", { class: "line", d: "M1,6H19" }), forecast: svg("path", { class: "line forecast", d: "M1,6H19" }),
  })[kind];
  const key = (kind, text) => h("li", {}, svg("svg", { class: "swatch", viewBox: "0 0 20 12", "aria-hidden": "true" }, drawing(kind)), text);
  const update = async (change) => { Object.assign(live, change); await router.refresh(); };
  // A fraud that was not on the previous screen is lit for a moment.
  const known = live.seen, row = (columns) => (item) => { const node = decisionRow(item, columns); if (known && !known.has(item.transaction_id)) node.classList.add("fresh"); return node; };
  live.seen = new Set(data.alerts.map((item) => item.transaction_id));
  const none = () => empty(t("recent_none"), ""), bars = stats && outcomes(stats, 300), frauds = stats && stats.totals.caught + stats.totals.missed;
  const headings = (names) => names.map((name) => [t("c_" + name)]);
  show(
    heading(t("nav_live"), health, periods(["5m", "15m", "1h"], live.period, (p) => update({ period: p, seen: null })),
      h("button", { class: "button", type: "button", "data-key": "pause", onclick: () => { live.paused = !live.paused; live.paused ? drawLive() : router.refresh(); } }, t(live.paused ? "resume" : "pause"))),
    kpis([
      [t("k_total"), number(data.total), { spark: stats?.buckets.total }], [t("k_flagged"), number(data.flagged), { spark: stats?.buckets.flagged, style: "is-fraud", help: data.total ? t("k_share", { n: percent(data.flagged / data.total) }) : null }],
      [t("f_rate"), now.rate == null ? missing : t("per_second", { n: number(now.rate, 1) }), { spark: line("rate") }],
      [t("f_forecast"), now.forecast == null ? missing : t("per_second", { n: number(now.forecast, 1) }), { spark: line("forecast"), style: "is-forecast" }],
      [t("k_delay"), stats?.delay == null ? missing : duration(stats.delay)], [t("f_lag"), now.lag == null ? missing : number(now.lag), { spark: line("lag") }],
    ]),
    board(panel(8, t("chart_scores"), !data.total ? empty(t("live_title_none", { period: inPeriod }), t("live_empty_help"))
      : live.asTable ? (data.alerts.length ? table(headings(["time", "id", "score", "decision", "version"]), data.alerts.map(row(["time", "id", "score", "decision", "version"]))) : none())
      : [chart, h("ul", { class: "legend" }, key("flag", t("key_flag")), key("dot", data.sample_step > 1 ? t("key_dot_sample", { n: number(data.sample_step) }) : t("key_dot")), key("rate", t("key_rate")), key("forecast", t("key_forecast")))],
    h("button", { class: "button small", type: "button", "data-key": "view", onclick: () => { live.asTable = !live.asTable; drawLive(); } }, t(live.asTable ? "chart_view" : "table_view"))),
    panel(4, t("ch_last"), data.alerts.length ? table(headings(["time", "id", "score"]), data.alerts.slice(0, 10).map(row(["time", "id", "score"]))) : none(), open("#decisions?" + query({ outcome: "fraud", period }), t("see_all"))),
    stats && panel(8, t("ch_frauds"), bars.node), stats && panel(4, t("ch_fate"), frauds ? fate(stats) : empty(t("fate_none"), t("fate_none_help")))),
    h("p", { class: "note" }, t("updated", { time: clock(at) })));
  if (chart.isConnected) timeline(chart, { live: data, series: series?.series, now: series?.now ?? at / 1000, seconds: series?.seconds ?? { "5m": 300, "15m": 900, "1h": 3600 }[period], step: series?.step ?? 15,
    threshold: config.threshold, label: t("live_chart_label", { period: inPeriod }), open: openDetail });
  bars?.draw();
}

// -------------------------------------------------------------- decisions
const OUTCOMES = ["all", "fraud", "review", "legit", "missed", "false_alarm"], PERIODS = ["5m", "15m", "1h", "24h", "7d"];
export const decisions = { filters: null, items: [], next: null, stats: null };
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
  if (!validId(f.q)) { Object.assign(decisions, { items: [], next: null }); return; }
  const [page, stats] = await Promise.all([api("/api/decisions?" + query({ ...f, before: more ? decisions.next : "" })), more ? decisions.stats : api("/api/stats?period=" + f.period).catch(() => null)]);
  if (filterQuery(decisions.filters) !== mine) return; // the filters changed while this answer was on its way
  decisions.items = more ? decisions.items.concat(page.items) : page.items;
  Object.assign(decisions, { next: page.next, stats });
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
  const { stats } = decisions, sum = stats?.totals, counts = sum ? { all: sum.total, fraud: sum.flagged, review: sum.review, legit: sum.total - sum.flagged, missed: sum.missed, false_alarm: sum.false_alarms } : {};
  const tabs = h("div", { class: "tabs", role: "group", "aria-label": t("result") }, OUTCOMES.map((o) => h("button", { type: "button", "data-key": "o-" + o, "aria-pressed": String(o === f.outcome), onclick: () => setFilters({ outcome: o }) },
    h("span", {}, t("o_" + o)), h("b", {}, o in counts ? number(counts[o]) : ""))));
  const chart = sum?.total > 0 && outcomes(stats, 180);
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
    heading(t("nav_decisions"), null, periods(PERIODS, f.period, (p) => setFilters({ period: p })), !bad && decisions.items.length > 0
      && h("a", { class: "button", href: "/api/decisions.csv?" + filterQuery(f), download: "chronosml-decisions.csv", title: t("export_limit") }, t("export"))),
    tabs, board(chart && panel(12, t("ch_frauds"), chart.node),
      h("section", { class: "panel w12", "aria-label": t("nav_decisions") }, h("div", { class: "filters" },
        h("div", { class: "field" }, h("label", { for: "q" }, t("search")), search),
        h("div", { class: "field" }, h("label", { for: "min" }, t("min_score")), minimum),
        filtered && h("button", { class: "button", type: "button", onclick: () => setFilters({ q: "", min_score: "", outcome: "all" }) }, t("reset"))),
      bad ? h("p", { class: "problem", id: "q-problem" }, t("bad_id"))
        : decisions.items.length ? [table([[t("c_time")], [t("c_id")], [t("c_score")], [t("c_decision")], [t("c_truth")], [t("c_version")]],
          decisions.items.map((item) => decisionRow(item, ["time", "id", "score", "decision", "truth", "version"]))),
          h("p", { class: "row" }, decisions.next && more, h("span", { class: "note" }, t("shown", { n: number(decisions.items.length) })))]
        : empty(t("dec_none"), t("dec_none_help")))));
  if (chart) chart.draw();
  if (keep && !selection) search.setSelectionRange(keep[0], keep[0]);
}

// ------------------------------------------------------------------- test
const V = Array.from({ length: 28 }, (_, i) => "V" + (i + 1));
export const test = { samples: null, chosen: 0, values: null, open: false, result: null, stale: false, error: null, busy: false, bad: new Set(), past: [] };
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
    test.past = [{ at: Date.now(), amount, score: test.result.fraud_score, verdict: verdict(test.result) }, ...test.past].slice(0, 8);
  } catch (e) { test.error = e.text || t("err_internal_error"); test.result = null; }
  test.busy = false;
  if (router.current() === "test") drawTest();
}
const verdict = (r) => (r.decision === "legit" && r.fraud_score >= test.reviewScore ? "review" : r.decision);
const KIND = { fraud: "bad", review: "warn", legit: "good" }, STYLE = { fraud: "is-fraud", review: "is-forecast", legit: "is-review" };
function resultView() {
  const r = test.result;
  if (!r) return panel(12, t("res_title"), empty(t("res_none"), t("res_none_help")));
  const said = verdict(r);
  return panel(12, t("res_title"), [gauge(r.fraud_score, { style: STYLE[said], marks: [[test.reviewScore, number(test.reviewScore, 2)], [r.threshold, number(r.threshold, 2)]], figure: score(r.fraud_score), caption: t("c_score"), label: `${t("c_score")} ${score(r.fraud_score)}` }),
    h("p", { class: "verdict-line" }, state(KIND[said], t("res_" + said))), facts([[t("f_version"), r.model_version], [t("threshold_name"), number(r.threshold, 2)], [t("res_time"), duration(r.milliseconds / 1000)]]),
    test.stale && h("p", { class: "note" }, t("res_changed"))]);
}
export function drawTest() {
  const chart = chartBox(), drawProfile = () => profile(chart, { rows: V.map((name) => [name, parse(test.values[name])]), label: t("ch_profile") });
  const field = (name, label) => h("div", { class: "field" }, h("label", { for: "f-" + name }, label),
    h("input", { id: "f-" + name, "data-key": "f-" + name, inputmode: "text", autocomplete: "off", value: test.values[name],
      "aria-invalid": test.bad.has(name) && "true", oninput: (e) => {
        test.values[name] = e.target.value;
        drawProfile();
        if (test.result && !test.stale) { test.stale = true; document.getElementById("result").replaceChildren(resultView()); }
      } }));
  show(heading(t("nav_test"), null),
    board(
      h("form", { class: "panel w8", novalidate: true, onsubmit: analyse }, h("div", { class: "panel-head" }, h("h2", {}, t("examples"))),
        h("ul", { class: "samples" }, test.samples.map((s, i) => h("li", {}, h("button", { type: "button", class: "button", "data-key": "sample-" + i,
          "aria-pressed": String(i === test.chosen), onclick: () => { pick(i); test.error = null; drawTest(); } },
          state(s.label ? "bad" : "good", t(s.label ? "ex_fraud" : "ex_legit")), h("small", {}, number(s.amount, 2)))))),
        h("div", { class: "two" }, field("Amount", t("amount")), field("Time", t("time"))),
        h("h2", {}, t("ch_profile")), chart,
        h("details", { open: test.open, ontoggle: (e) => { test.open = e.target.open; } }, h("summary", {}, t("advanced")), h("div", { class: "features" }, V.map((name) => field(name, name)))),
        test.error && h("p", { class: "problem", role: "alert" }, test.error),
        h("button", { class: "button main", type: "submit", "data-key": "analyse", "aria-disabled": test.busy && "true" }, t(test.busy ? "analysing" : "analyse"))),
      h("div", { class: "w4 stack" }, h("div", { id: "result", "aria-live": "polite" }, resultView()),
        test.past.length > 0 && panel(12, t("res_past"), table([[t("c_time")], [t("amount"), "num"], [t("c_score"), "num"], [t("result")]], test.past.map((p) =>
          h("tr", {}, h("td", {}, clock(p.at)), h("td", { class: "num" }, number(p.amount, 2)), h("td", { class: "num" }, score(p.score)), h("td", {}, state(KIND[p.verdict], t("short_" + p.verdict))))))))));
  drawProfile();
}
