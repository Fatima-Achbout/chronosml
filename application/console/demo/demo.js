// Online demonstration: answers the calls of the interface from a recording of the real platform.
// The recording is replayed in a loop and moved to the current time. Test transactions are really scored,
// in the browser, by the recorded model.
const WINDOW = 3600, SECONDS = { "5m": 300, "15m": 900, "1h": 3600, "24h": 86400, "7d": 604800 }, PAGE = 50, CALM = 1200, THRESHOLD = 0.5, REVIEW = 0.1;
const nativeFetch = window.fetch.bind(window), opened = Date.now() / 1000;
const ready = nativeFetch("static/record.json").then((r) => r.json());
/** A visit starts in a calm part of the recording (CALM seconds after the first full hour).
 * Time inside the recording, and what to add to it to get the time of the visitor. */
function clock(record) {
  const real = Date.now() / 1000, first = record.buckets[0][0] + WINDOW, now = first + ((CALM + real - opened) % (record.end - first));
  return { now, shift: real - now };
}
const iso = (seconds) => new Date(seconds * 1000).toISOString();
const between = (record, period) => {
  const { now, shift } = clock(record), from = now - SECONDS[period];
  return { now, shift, items: record.items.filter((i) => i[7] > from && i[7] <= now), buckets: record.buckets.filter((b) => b[0] > from && b[0] <= now) };
};
const asDecision = ([id, event, place, score, fraud, label, sent, made], shift) => ({ transaction_id: id, event_id: event, features_ref: "kafka:transactions:" + place,
  fraud_score: score, decision: fraud ? "fraud" : "legit", model_version: "1", label, event_timestamp: iso(sent + shift), created_at: iso(made + shift) });
const sum = (rows, k) => rows.reduce((total, row) => total + row[k], 0);

function live(record, query) {
  const { items, buckets, shift } = between(record, query.get("period") || "15m"), flagged = items.filter((i) => i[4]).reverse();
  const legit = items.filter((i) => !i[4] && !i[5] && i[3] < REVIEW);
  return { total: Math.max(sum(buckets, 1), items.length), flagged: flagged.length, sample_step: record.sample_step, alerts: flagged.map((i) => asDecision(i, shift)),
    others: legit.map((i) => [iso(i[7] + shift), i[3]]) };
}
function select(record, query) {
  const { items, shift } = between(record, query.get("period") || "24h"), outcome = query.get("outcome") || "all";
  const q = (query.get("q") || "").replaceAll("-", ""), minimum = Number(query.get("min_score")) || 0;
  const keep = { all: () => true, fraud: (i) => i[4], legit: (i) => !i[4], review: (i) => !i[4] && i[3] >= REVIEW, missed: (i) => !i[4] && i[5], false_alarm: (i) => i[4] && !i[5] }[outcome];
  return { shift, items: items.filter((i) => keep(i) && i[3] >= minimum && i[0].replaceAll("-", "").startsWith(q)).reverse() };
}
function decisions(record, query) {
  const { shift, items } = select(record, query), before = query.get("before"), start = before ? items.findIndex((i) => i[0] === before) + 1 : 0;
  const page = items.slice(start, start + PAGE);
  return { items: page.map((i) => asDecision(i, shift)), next: start + PAGE < items.length ? page.at(-1)[0] : null };
}
function model(record, query) {
  const { items, buckets, shift, now } = between(record, query.get("period") || "24h"), count = (test) => items.filter(test).length;
  const caught = count((i) => i[4] && i[5]), wrong = count((i) => i[4] && !i[5]), missed = count((i) => !i[4] && i[5]), total = sum(buckets, 1);
  return { versions: [{ model_version: "1", total, flagged: caught + wrong, labelled: total, caught, false_alarms: wrong, missed, last_decision: iso(now + shift),
    precision: caught / (caught + wrong), recall: caught / (caught + missed), review: count((i) => !i[4] && i[3] >= REVIEW),
    recall_with_review: (caught + count((i) => !i[4] && i[5] && i[3] >= REVIEW)) / (caught + missed) }],
  quality: { drift_detected: null, drift_share: null, drift_last_run: null, data_quality_alerts: null, performance_alert: null } };
}
const STEPS = [5, 10, 15, 30, 60, 120, 300, 600], BINS = 20;
/** Every fraud and every score of 0.1 or more is in the recording; the low scores are a sample, scaled to the real totals. */
function stats(record, query) {
  const { items, buckets: counted, now, shift } = between(record, query.get("period") || "1h"), start = Math.max(now - SECONDS[query.get("period") || "1h"], record.buckets[0][0]);
  const step = Math.max(15, STEPS.find((s) => (now - start) / s <= 47) || STEPS.at(-1)), origin = Math.floor((start + shift) / step) * step, size = Math.floor((now + shift - origin) / step) + 1;
  const names = ["total", "flagged", "labelled", "caught", "false_alarms", "missed", "review", "review_frauds"], buckets = Object.fromEntries(names.map((n) => [n, Array(size).fill(0)]));
  const slot = (at) => Math.min(size - 1, Math.max(0, Math.floor((at + shift - origin) / step))), scores = { legit: Array(BINS).fill(0), fraud: Array(BINS).fill(0), unknown: Array(BINS).fill(0) };
  for (const [at, count] of counted) { buckets.total[slot(at)] += count; buckets.labelled[slot(at)] += count; }
  let sampled = 0, delay = 0;
  for (const [, , , score, fraud, label, sent, made] of items) {
    const k = slot(made), high = score >= REVIEW;
    if (label || high) scores[label ? "fraud" : "legit"][Math.min(BINS - 1, Math.floor(score * BINS))] += 1; else sampled += 1;
    for (const [name, yes] of [["flagged", fraud], ["caught", fraud && label], ["false_alarms", fraud && !label], ["missed", !fraud && label], ["review", !fraud && high], ["review_frauds", !fraud && high && label]]) buckets[name][k] += yes ? 1 : 0;
    delay += made - sent;
  }
  const totals = Object.fromEntries(names.map((n) => [n, sum(buckets[n].map((v) => [v]), 0)])), rest = Math.max(0, totals.total - sum(scores.fraud.map((v, k) => [v + scores.legit[k]]), 0));
  for (const [, , , score, fraud, label] of items) if (!label && score < REVIEW) scores.legit[Math.floor(score * BINS)] += rest / sampled;
  scores.legit = scores.legit.map(Math.round);
  return { now: now + shift, from: origin, step, buckets, versions: { 1: buckets.total }, scores, totals, delay: items.length ? delay / items.length : null };
}
function history(record, query) {
  const { now, shift } = clock(record), seconds = SECONDS[query.get("period") || "1h"], step = seconds / 60, end = Math.floor((now + shift) / step) * step;
  const cells = Array.from({ length: 60 }, (_, k) => end - (59 - k) * step).filter((at) => at >= record.buckets[0][0] + shift);
  return { now: end, seconds, step, services: Object.fromEntries(record.services.map((s) => [s.service, cells.map((at) => [at, 1])])), alerts: {}, drift: [] };
}
function series(record, query) {
  const { now, shift } = clock(record), seconds = Math.min(WINDOW, SECONDS[query.get("period")] || WINDOW);
  const cut = ([name, points]) => [name, points.filter((p) => p[0] > now - seconds && p[0] <= now + (name === "forecast" ? 300 : 0)).map(([at, v]) => [at + shift, v])];
  return { now: now + shift, seconds, step: 15, series: Object.fromEntries(Object.entries(record.series).map(cut)) };
}
function status(record) {
  const { now } = clock(record), last = (name, at = now) => record.series[name].filter((p) => p[0] <= at).at(-1)?.[1] ?? null, replicas = last("replicas");
  return { inference: { reachable: true, ready: true, model_name: "chronosml-fraud", model_version: "1", checks: { model: "ok", postgres: "ok", redpanda: "ok" } },
    now: { rate: last("rate"), forecast: last("forecast", now + 300), latency_p99: null, scoring_p99: record.scoring_p99, lag: last("lag"), replicas },
    services: record.services.map((s) => (s.service === "inference-api" ? { ...s, up: replicas, total: replicas } : s)), alerts: [], database: true };
}
/** The trees of the XGBoost model, in 32-bit floats as in the library. */
export function predict(record, features, amount) {
  const row = [features.Time, ...Array.from({ length: 28 }, (_, i) => features["V" + (i + 1)]), amount].map(Math.fround);
  let margin = Math.log(record.base_score / (1 - record.base_score));
  for (const [left, right, index, value] of record.trees) {
    let node = 0;
    while (left[node] !== -1) node = row[index[node]] < Math.fround(value[node]) ? left[node] : right[node];
    margin += value[node];
  }
  return 1 / (1 + Math.exp(-margin));
}
function score(record, body) {
  const begun = performance.now(), value = predict(record, body.features, body.amount);
  return { transaction_id: body.transaction_id, fraud_score: value, decision: value >= THRESHOLD ? "fraud" : "legit", threshold: THRESHOLD, model_version: "1",
    scored_at: new Date().toISOString(), milliseconds: Math.max(0.1, performance.now() - begun) };
}
const settings = () => ({ threshold: THRESHOLD, review_score: REVIEW, links: {} });
const ROUTES = { settings, live, stats, history, decisions, model, series, status };

window.fetch = async (path, options = {}) => {
  if (!String(path).startsWith("/api/")) return nativeFetch(path, options);
  const url = new URL(path, location.origin), name = url.pathname.slice(5), record = await ready;
  return Response.json(name === "score" ? score(record, JSON.parse(options.body)) : ROUTES[name](record, url.searchParams));
};
/** The CSV is made here, there is no server to ask. */
document.addEventListener("click", async (event) => {
  const link = event.target.closest?.('a[href^="/api/decisions.csv"]');
  if (!link) return;
  event.preventDefault();
  const { items, shift } = select(await ready, new URL(link.href).searchParams), rows = items.map((i) => asDecision(i, shift));
  const file = URL.createObjectURL(new Blob([[Object.keys(rows[0]).join(), ...rows.map((r) => Object.values(r).join())].join("\n")], { type: "text/csv" }));
  Object.assign(document.createElement("a"), { href: file, download: "chronosml-decisions.csv" }).click();
  setTimeout(() => URL.revokeObjectURL(file), 1000);
}, true);

const TEXTS = {
  fr: "Démonstration en ligne : enregistrement réel de la plateforme (24 décembre 2026, transactions simulées), rejoué en boucle. La liste des décisions est un échantillon. Le test calcule un vrai score dans votre navigateur.",
  en: "Online demonstration: a real recording of the platform (24 December 2026, simulated transactions), replayed in a loop. The list of decisions is a sample. The test computes a real score in your browser.",
};
const note = document.createElement("p"), write = () => { note.textContent = TEXTS[document.documentElement.lang] || TEXTS.fr; };
note.className = "demo-note";
document.getElementById("footer").after(note);
new MutationObserver(write).observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });
write();
