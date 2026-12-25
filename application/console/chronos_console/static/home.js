// The guided visit: the path of a transaction in 3D, in seven scenes that follow the scroll.
import { t } from "./i18n.js";
import { h, api, show } from "./core.js";
import { story, has3d } from "./scene.js";

/** Each step: title, text, then its measured figures. The scenes of scene.js follow the same order. */
const STORY = [["s0_title", "s0_text"],
  ["s1_title", "s1_text", ["s1_n1", "s1_l1"], ["s1_n2", "s1_l2"]], ["s2_title", "s2_text", ["s2_n1", "s2_l1"], ["s2_n2", "s2_l2"]],
  ["s3_title", "s3_text", ["s3_n1", "s3_l1"], ["s3_n2", "s3_l2"]], ["s4_title", "s4_text", ["s4_n1", "s4_l1"], ["s4_n2", "s4_l2"]],
  ["s5_title", "s5_text", ["s5_n1", "s5_l1"], ["s5_n2", "s5_l2"]], ["s6_title", "s6_text"]];
export const home = { measures: null, stop: null };
export async function loadHome() { home.measures ??= await api("static/measures.json"); }
export function leaveHome() {
  home.stop?.();
  home.stop = null;
  document.body.classList.remove("telling");
}
export function drawHome() {
  leaveHome();
  document.body.classList.add("telling");
  const stage = h("div", { class: "stage" }), last = STORY.length - 1;
  const actions = () => h("p", { class: "row" }, h("a", { class: "button main", href: "#overview" }, t("open_console")), h("a", { class: "button", href: "#test" }, t("try_one")));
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
