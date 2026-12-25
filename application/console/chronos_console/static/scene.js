// The 3D map of the platform: its services, their copies, and the transactions that move between them.
import * as THREE from "./three.js";

const NAVY = "#14284b", STEEL = "#3d6a8f", SKY = "#8eabc3", ORANGE = "#b4532a", PALE = "#eef3f7", GOLD = "#d39b3a";
const colors = Object.fromEntries(Object.entries({ NAVY, STEEL, SKY, ORANGE, PALE, GOLD }).map(([k, v]) => [k, new THREE.Color(v)]));
export const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

function start(host, { shadows = true, fov = 32 } = {}) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "high-performance" });
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 1.75));
  renderer.shadowMap.enabled = shadows;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(fov, 1, 0.1, 200);
  const sun = new THREE.DirectionalLight("#fff4ea", 2.6);
  sun.position.set(7, 13, 9);
  sun.castShadow = shadows;
  sun.shadow.mapSize.set(2048, 2048);
  Object.assign(sun.shadow.camera, { left: -14, right: 14, top: 14, bottom: -14, near: 1, far: 40 });
  sun.shadow.bias = -0.0006;
  sun.shadow.normalBias = 0.03;
  scene.add(new THREE.HemisphereLight("#ffffff", "#9fb4c6", 2.1), sun);
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(90, 90), new THREE.ShadowMaterial({ color: NAVY, opacity: 0.16 }));
  floor.rotation.x = -Math.PI / 2;
  floor.receiveShadow = true;
  scene.add(floor);
  const canvas = renderer.domElement;
  canvas.setAttribute("aria-hidden", "true");
  host.prepend(canvas);
  return { renderer, scene, camera, floor, canvas };
}
function release({ renderer, scene, canvas }) {
  scene.traverse((node) => { node.geometry?.dispose(); node.material?.dispose?.(); });
  renderer.dispose();
  renderer.forceContextLoss();
  canvas.remove();
}


/** Place of each service (column, row) and the links between them. */
const SPOTS = { producer: [-6, 0], redpanda: [-3, 0], "inference-api": [0, 0], postgres: [3, 0], console: [6, 0],
  victoriametrics: [0, 4.4], forecaster: [-3.6, 4.4], "keda-operator": [3.6, 4.4] };
const LINKS = [["producer", "redpanda"], ["redpanda", "inference-api"], ["inference-api", "postgres"], ["postgres", "console"],
  ["inference-api", "victoriametrics"], ["victoriametrics", "forecaster"], ["victoriametrics", "keda-operator"], ["keda-operator", "inference-api"]];
const FLOW = 3; // the first links carry transactions, the others measurements
/**
 * The map of the services. `rows` has a name and a kind: good, warn, bad or off.
 * `now()` gives { rate, replicas, flagged }: the speed of the transactions, the copies that run, and whether frauds were found.
 */
export function platformMap(host, rows, label, now) {
  const stage = start(host, { fov: 23 }), { renderer, scene, camera } = stage;
  const kinds = new Map(rows.map((r) => [r.name, r.kind])), tint = { good: colors.STEEL, warn: colors.GOLD, bad: colors.ORANGE, off: colors.SKY };
  const block = new THREE.BoxGeometry(1.7, 0.8, 1.3), small = new THREE.BoxGeometry(0.8, 0.8, 0.6), nodes = [], copies = [];
  for (const [name, [x, z]] of Object.entries(SPOTS)) {
    const kind = kinds.get(name) || "off";
    const mesh = new THREE.Group();
    mesh.position.set(x, 0.4, z);
    // The detection service is drawn as its four possible copies.
    for (const [dx, dz] of name === "inference-api" ? [[-0.45, 0.35], [0.45, 0.35], [-0.45, -0.35], [0.45, -0.35]] : [[0, 0]]) {
      const part = new THREE.Mesh(name === "inference-api" ? small : block, new THREE.MeshStandardMaterial({ color: tint[kind], roughness: 0.6 }));
      part.position.set(dx, 0, dz);
      part.castShadow = part.receiveShadow = true;
      if (name === "inference-api") copies.push({ part, on: kind === "good" ? colors.NAVY : tint[kind] });
      mesh.add(part);
    }
    scene.add(mesh);
    nodes.push({ node: label(name, kind), mesh, at: new THREE.Vector3(x, 0.85, z), kind });
  }
  const bits = [], bit = new THREE.BoxGeometry(0.17, 0.17, 0.17), paint = Object.fromEntries([["pay", NAVY], ["fraud", ORANGE], ["measure", GOLD]].map(([name, color]) => [name, new THREE.MeshStandardMaterial({ color, roughness: 0.5 })]));
  LINKS.forEach(([from, to], link) => {
    const [ax, az] = SPOTS[from], [bx, bz] = SPOTS[to], length = Math.hypot(bx - ax, bz - az);
    const road = new THREE.Mesh(new THREE.BoxGeometry(length, 0.03, 0.12), new THREE.MeshStandardMaterial({ color: SKY }));
    road.position.set((ax + bx) / 2, 0.02, (az + bz) / 2);
    road.rotation.y = -Math.atan2(bz - az, bx - ax);
    road.receiveShadow = true;
    scene.add(road);
    if ([from, to].some((n) => (kinds.get(n) || "off") === "bad")) return; // nothing moves to or from a stopped service
    const pays = link < FLOW, amount = pays ? 5 : 2;
    for (let k = 0; k < amount; k++) {
      const fraud = link === FLOW - 1 && k === 0, mesh = new THREE.Mesh(bit, pays ? paint[fraud ? "fraud" : "pay"] : paint.measure);
      if (fraud) mesh.scale.setScalar(1.5);
      mesh.castShadow = true;
      scene.add(mesh);
      bits.push({ mesh, ax, az, bx, bz, shift: k / amount, pays, fraud });
    }
  });
  const point = new THREE.Vector3();
  let width = 0, height = 0, frame = 0, alive = true, moved = 0, before = 0;
  function draw(time) {
    const { rate, replicas, flagged } = now();
    // The transactions move faster when the measured rate is higher, and stop with it.
    moved += Math.min(0.1, time - before) * (rate ? 0.12 + Math.min(1, rate / 250) * 0.6 : 0);
    before = time;
    copies.forEach(({ part, on }, k) => { const runs = replicas == null || k < replicas; part.material.color.copy(runs ? on : colors.PALE); part.scale.y = runs ? 1 : 0.12; part.position.y = runs ? 0 : -0.35; });
    for (const { mesh, ax, az, bx, bz, shift, pays, fraud } of bits) {
      const u = ((pays ? moved : time * 0.16) + shift) % 1;
      mesh.visible = pays ? rate > 0 && (!fraud || flagged > 0) : true;
      mesh.position.set(ax + (bx - ax) * u, 0.15, az + (bz - az) * u);
    }
    for (const { mesh, kind } of nodes) mesh.position.y = kind === "bad" ? 0.4 + Math.abs(Math.sin(time * 2.4)) * 0.14 : 0.4;
    const sway = Math.sin(time * 0.18) * 0.9, far = Math.max(1, 2.05 / (width / height));
    camera.position.set(sway - 1.5, 11.5 * far, 12.5 * far + 1.9);
    camera.lookAt(0, 0.6, 1.9);
    renderer.render(scene, camera);
    for (const { node, at } of nodes) {
      point.copy(at).project(camera);
      node.style.transform = `translate(${((point.x + 1) / 2 * width).toFixed(1)}px, ${((1 - point.y) / 2 * height).toFixed(1)}px) translate(-50%, -100%)`;
    }
  }
  const watcher = new ResizeObserver(() => {
    width = host.clientWidth; height = host.clientHeight;
    if (!width || !height) return;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    draw(performance.now() / 1000);
  });
  watcher.observe(host);
  const loop = (at) => { if (!alive) return; frame = requestAnimationFrame(loop); if (width) draw(at / 1000); };
  if (!still()) frame = requestAnimationFrame(loop);
  return () => { alive = false; cancelAnimationFrame(frame); watcher.disconnect(); release(stage); };
}
export const has3d = () => {
  try { return Boolean(document.createElement("canvas").getContext("webgl2")); } catch { return false; }
};
