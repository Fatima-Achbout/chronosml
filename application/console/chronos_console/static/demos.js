// Demonstration Center: three recorded tests, replayed from the measurements kept in docs/evidence/runs.
import { t, number, percent, duration } from "./i18n.js";
import { lineChart } from "./charts.js";
import { h, svgIcon, heading, facts, show, proofs, evidence, command, marks, track, bars, table } from "./core.js";
import { comparison, variables } from "./learning.js";

const view = { data: null, stop: null };
export async function loadDemos() { view.data = await proofs(); }
export function leaveDemos() { view.stop?.(); view.stop = null; }

// ----------------------------------------------------------------- player
/** Buttons and a slider that move `draw(share)` from 0 to 1 in `seconds`. `text(share)` says where the test is. */
function player(seconds, text, draw) {
  leaveDemos();
  let share = 0, frame = 0, last = 0;
  const main = h("button", { class: "button main", type: "button", "data-key": "play", onclick: () => (frame ? pause() : play()) });
  const again = h("button", { class: "button", type: "button", "data-key": "again", onclick: () => { share = 0; play(); } }, t("restart"));
  const slider = h("input", { type: "range", min: 0, max: 1000, step: 1, value: 0, "aria-label": t("position"), oninput: () => { share = slider.value / 1000; pause(); } });
  const where = h("output", {});
  function update() {
    slider.value = Math.round(share * 1000);
    slider.setAttribute("aria-valuetext", text(share));
    where.textContent = text(share);
    main.textContent = t(frame ? "pause" : share === 0 ? "run_demo" : share === 1 ? "replay" : "resume");
    again.disabled = share === 0;
    draw(share);
  }
  function step(at) {
    share = Math.min(1, share + Math.min(0.1, (at - last) / 1000) / seconds);
    last = at;
    frame = share < 1 ? requestAnimationFrame(step) : 0;
    update();
  }
  function pause() { cancelAnimationFrame(frame); frame = 0; update(); }
  function play() { if (share === 1) share = 0; cancelAnimationFrame(frame); last = performance.now(); frame = requestAnimationFrame(step); update(); }
  view.stop = () => cancelAnimationFrame(frame);
  return { node: h("div", { class: "player" }, main, again, slider, where), update };
}
/** A list of steps whose state changes during the replay: wait, run, good, bad or skip. */
function rail(names) {
  const items = names.map((name) => ({ item: h("li", {}), name, kind: null }));
  return { node: h("ol", { class: "rail" }, items.map((i) => i.item)), set: (kinds) => items.forEach((entry, k) => {
    if (entry.kind === kinds[k]) return;
    entry.kind = kinds[k];
    entry.item.className = kinds[k];
    entry.item.replaceChildren(svgIcon({ good: "good", bad: "bad", skip: "off" }[kinds[k]] || "wait"), h("span", {}, entry.name), h("small", {}, t("ss_" + kinds[k])));
  }) };
}
const clamp = (v) => Math.min(1, Math.max(0, v));
/** Share of the phase [from, to] already played. */
const phase = (share, from, to) => clamp((share - from) / (to - from));

/** The frame shared by the three demonstrations. */
function stage({ name, control, scene, results, limits, run, runs }) {
  show(heading(t(name + "_title"), t(name + "_lead")),
    h("div", { class: "panel theatre" }, h("p", { class: "note" }, t("replay_note")), control.node, scene),
    h("div", { class: "split" },
      h("section", {}, h("h2", {}, t("result_title")), results),
      h("section", {}, h("h2", {}, t("limits")), h("p", { class: "text" }, t(limits)))),
    h("section", {}, h("h2", {}, t("again_title")), h("p", { class: "text" }, t("again_text"), " ", runs.flatMap((r, k) => [k ? ", " : "", evidence(r)]), "."), command(run)));
}

// ------------------------------------------------------------- poisoning
const COLUMNS = 80, ROWS = 20, PER_SQUARE = 10;
export function drawPoisoning() {
  const { poison } = view.data, squares = COLUMNS * ROWS, bad = new Set();
  for (let seed = 7; bad.size < Math.round(poison.issues / PER_SQUARE);) { seed = (seed * 48271) % 2147483647; bad.add(seed % squares); }
  const steps = rail(poison.steps.map(([name]) => t("st_" + name))), canvas = h("canvas", { width: COLUMNS * 12, height: ROWS * 12, role: "img", "aria-label": t("poisoning_canvas") });
  const brush = canvas.getContext("2d"), counter = h("p", { class: "counter" }), verdict = h("div", { class: "verdict", role: "status" });
  const prepared = poison.steps[0][2], checked = poison.steps[1][2];
  let seen = -1, told = null;
  const paint = (upto) => {
    if (upto === seen) return;
    seen = upto;
    const style = getComputedStyle(document.documentElement), color = (name) => style.getPropertyValue(name);
    brush.clearRect(0, 0, canvas.width, canvas.height);
    for (let k = 0; k < squares; k++) {
      brush.fillStyle = color(k >= upto ? "--wash" : bad.has(k) ? "--accent" : "--faint");
      brush.fillRect((k % COLUMNS) * 12, Math.floor(k / COLUMNS) * 12, 10, 10);
    }
    counter.textContent = t("poisoning_count", { n: number(upto * PER_SQUARE), issues: number([...bad].filter((k) => k < upto).length * PER_SQUARE) });
  };
  const draw = (share) => {
    const over = share >= 0.8;
    paint(Math.floor(phase(share, 0.2, 0.8) * squares));
    steps.set(poison.steps.map((s, k) => (k === 0 ? (share >= 0.2 ? "good" : share ? "run" : "wait") : k === 1 ? (over ? "bad" : share >= 0.2 ? "run" : "wait") : over ? "skip" : "wait")));
    if (told !== over) { told = over; verdict.replaceChildren(...(over ? [h("strong", {}, t("poisoning_verdict")), h("p", {}, t("poisoning_verdict_text"))] : [])); }
  };
  const control = player(9, (share) => t("elapsed", { time: number(share < 0.2 ? phase(share, 0, 0.2) * prepared : prepared + phase(share, 0.2, 0.8) * (checked - prepared), 1) }), draw);
  const LONGEST = 20, over = (value, limit) => track(value / limit / LONGEST, "over", 1 / LONGEST), against = (value, limit) => t("with_limit", { value: percent(value), limit: percent(limit) });
  stage({ name: "poisoning", control, limits: "poisoning_limits", run: ".\\security\\scenarios\\scenario1.ps1 -Mode stack", runs: ["SC1-20261224-02"],
    scene: h("div", { class: "scene" }, steps.node, h("div", {}, h("h3", {}, t("poisoning_scene")), canvas, counter,
      marks([["old", t("poisoning_sound")], ["over", t("poisoning_suspect")]]), h("p", { class: "note" }, t("poisoning_scene_note")), verdict)),
    results: [bars([[t("poisoning_all"), against(poison.share, poison.limit), over(poison.share, poison.limit)],
      [t("poisoning_fraud"), against(poison.fraud_share, poison.fraud_limit), over(poison.fraud_share, poison.fraud_limit)]]),
      marks([["limit", t("poisoning_key")]]), h("p", { class: "text" }, t("poisoning_result", { issues: number(poison.issues), rows: number(poison.rows) }))] });
  control.update();
}

// ----------------------------------------------------------------- drift
export function drawDriftDemo() {
  const { drift, models, release } = view.data;
  const phases = rail(["drift_step1", "drift_step2", "drift_step3", "drift_step4"].map((k) => t(k)));
  const cells = h("div", {}), training = rail(drift.steps.map(([name]) => t("st_" + name))), copies = h("div", { class: "copies" }), shareText = h("p", { class: "counter" });
  const parts = [[h("h3", {}, t("drift_part1")), cells], [h("h3", {}, t("drift_part2")), training.node],
    [h("h3", {}, t("drift_part3")), comparison({ models })], [h("h3", {}, t("drift_part4")), copies, shareText, marks([["old", t("v1")], ["", t("v2")]])]]
    .map((content) => h("div", { class: "part" }, content.flat()));
  training.node.classList.add("small");
  const LIMITS = [0, 0.26, 0.6, 0.74, 1], total = drift.steps.at(-1)[1];
  let tested = -1, served = -1;
  const draw = (share) => {
    const current = share === 1 ? 4 : LIMITS.findLastIndex((limit) => share >= limit);
    phases.set([0, 1, 2, 3].map((k) => (share === 0 ? "wait" : k < current ? "good" : k === current ? "run" : "wait")));
    parts.forEach((part, k) => part.classList.toggle("later", share === 0 || k > current));
    const count = Math.floor(phase(share, 0, LIMITS[1] - 0.02) * drift.tested);
    if (count !== tested) { tested = count; cells.replaceChildren(variables(drift.columns, count)); }
    const at = phase(share, LIMITS[1], LIMITS[2]) * total;
    training.set(drift.steps.map(([, end], k) => (at >= end ? "good" : at > 0 && at >= (drift.steps[k - 1]?.[1] ?? 0) ? "run" : "wait")));
    const advance = phase(share, LIMITS[3], 0.98), part = advance === 0 ? 0 : release.steps[Math.min(2, Math.floor(advance * 3))];
    if (part !== served) {
      served = part;
      copies.replaceChildren(...[0, 1, 2, 3].map((k) => h("i", { class: k < part * 4 && "new" })));
      shareText.textContent = t("drift_share", { share: percent(part) });
    }
  };
  const control = player(16, (share) => t(share === 0 ? "ready_to_run" : share === 1 ? "finished" : "drift_step" + (LIMITS.findLastIndex((limit) => share >= limit) + 1)), draw);
  stage({ name: "drift", control, limits: "drift_limits", run: ".\\mlops\\demo\\scenario2.ps1 -Mode stack", runs: ["SC2-20261224-03"],
    scene: h("div", { class: "scene" }, phases.node, h("div", { class: "parts" }, parts)),
    results: facts([[t("q_share"), t("with_limit", { value: percent(drift.changed / drift.tested), limit: percent(drift.limit) })], [t("drift_time"), duration(total)],
      [t("m_recall"), models.recall.map(percent).join(" → ")], [t("m_precision"), models.precision.map(percent).join(" → ")],
      [t("drift_requests"), number(release.requests)], [t("lost"), number(release.failed)], [t("p99"), t("ms", { n: number(release.p99_ms, 2) })]]) });
  control.update();
}

// ----------------------------------------------------------------- spike
export function drawSpike() {
  const { spike } = view.data, step = spike.step, length = (spike.with.rate.length - 1) * step, timed = (list) => list.map((v, k) => [k * step, v]);
  const minutes = (v) => `${Math.floor(v / 60)}:${String(Math.round(v % 60)).padStart(2, "0")}`;
  const rows = ["with", "without"].map((name) => {
    const boxes = [0, 1, 2, 3].map(() => h("i", {})), waiting = h("b", {}), copies = h("b", {});
    return { name, boxes, waiting, copies, node: h("div", { class: "lane" }, h("h3", {}, t("spike_" + name)), h("div", { class: "copies", "aria-hidden": "true" }, boxes),
      h("p", {}, t("spike_copies"), " ", copies, h("br", {}), t("spike_waiting"), " ", waiting)) };
  });
  const lagChart = h("div", { class: "chart" }), rateChart = h("div", { class: "chart" });
  let seek = [];
  const draw = (share) => {
    const at = share * length, k = Math.floor(at / step + 1e-9);
    for (const { name, boxes, waiting, copies } of rows) {
      boxes.forEach((box, n) => { box.className = n < spike[name].replicas[k] ? "new" : ""; });
      waiting.textContent = number(spike[name].lag[k]);
      copies.textContent = t("sc_of", { n: number(spike[name].replicas[k]) });
    }
    seek.forEach((move) => move(share === 0 ? 0 : at));
  };
  const control = player(15, (share) => t("spike_clock", { time: minutes(share * length) }), draw);
  const line = (name) => (name === "with" ? "" : "without");
  const both = (label, value) => h("tr", {}, h("td", {}, label), h("td", { class: "num" }, value(spike.with)), h("td", { class: "num" }, value(spike.without)));
  stage({ name: "spike", control, limits: "spike_limits", run: "python infrastructure/scripts/capture_scaling_evidence.py --vm-url http://127.0.0.1:8428 --start <start> --end <end> --step 15s --test-id <test-id> --out-dir reports/<test-id>",
    runs: ["SC3-20261224-08", "SC3-20261224-06"],
    scene: h("div", {}, h("div", { class: "lanes" }, rows.map((r) => r.node)), h("div", { class: "multiples" },
      h("div", {}, h("h3", {}, t("spike_lag")), h("p", {}, t("spike_lag_note")), lagChart, marks([["", t("spike_with")], ["over", t("spike_without")]])),
      h("div", {}, h("h3", {}, t("spike_rate")), h("p", {}, t("spike_rate_note")), rateChart, marks([["", t("rate")], ["dash", t("forecast")]])))),
    results: table([[t("measure")], [t("spike_with"), "num"], [t("spike_without"), "num"]], [
      both(t("spike_first"), (r) => t("sec", { n: number(r.first) })), both(t("spike_max"), (r) => number(r.max_lag)),
      both(t("p99"), (r) => t("ms", { n: number(r.p99_ms, 2) })), both(t("drift_requests"), (r) => number(r.requests)), both(t("lost"), (r) => number(r.failed))]) });
  const axis = { from: 0, to: length, ticks: [0, 120, 240, 360, 480, 600], text: minutes }, options = { step, axis, format: (v) => number(v) };
  seek = [lineChart(lagChart, { ...options, label: t("spike_lag"), lines: ["without", "with"].map((n) => [timed(spike[n].lag), line(n), t("spike_" + n).toLowerCase()]) }),
    lineChart(rateChart, { ...options, label: t("spike_rate"), lines: [[timed(spike.with.rate), "", t("rate").toLowerCase()], [timed(spike.with.forecast), "forecast", t("forecast").toLowerCase()]] })];
  control.update();
}
