// 3D scenes of the interface: small cubes, one per transaction, that change place as the page scrolls.
import * as THREE from "./three.js";

const NAVY = "#14284b", STEEL = "#3d6a8f", SKY = "#8eabc3", ORANGE = "#b4532a", PEACH = "#f6b28b", GREEN = "#4e7d5b", PALE = "#eef3f7", GOLD = "#d39b3a";
const colors = Object.fromEntries(Object.entries({ NAVY, STEEL, SKY, ORANGE, PEACH, GREEN, PALE, GOLD }).map(([k, v]) => [k, new THREE.Color(v)]));
export const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const clamp = (v) => Math.min(1, Math.max(0, v));
const ease = (v) => v * v * (3 - 2 * v);
/** The same "random" numbers at every visit: a cube always has the same place. */
const noise = (i, salt = 0) => { const s = Math.sin(i * 127.1 + salt * 311.7) * 43758.5453; return s - Math.floor(s); };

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

// ------------------------------------------------------------------ story
const COUNT = 1500, LANES = [-1.5, 0, 1.5];
const out = { x: 0, y: 0, z: 0, s: 0, c: colors.SKY };
const put = (x, y, z, s, c) => { out.x = x; out.y = y; out.z = z; out.s = s; out.c = c; };
const hide = () => put(0, -1, 0, 0, colors.SKY);
const blue = (i) => [colors.NAVY, colors.STEEL, colors.SKY][Math.floor(noise(i, 9) * 3)];

/** Where each cube stands in each scene. `p` is the progress inside the scene, `time` is in seconds. */
function places(measures) {
  const { scores, rate, forecast, pods } = measures, peak = 25;
  // Scene "scale": one column of cubes for each measurement, one cube for 25 transactions per second.
  const columns = [];
  rate.forEach((value, k) => {
    for (let n = 0; n < Math.round(value / peak); n++) columns.push([k, n, 0]);
    for (let n = 0; n < Math.round(forecast[k] / peak); n++) columns.push([k, n, 1]);
    for (let n = 0; n < pods[k]; n++) columns.push([k, n, 2]);
  });
  return [
    // 0. The mosaic of the cover page.
    (i, p, time) => {
      const ring = 2.3 + 2.7 * Math.sqrt(noise(i, 1)), angle = noise(i, 2) * Math.PI * 2 + time * 0.05 * (1.6 - ring / 5);
      if (i > 620) return hide();
      put(Math.cos(angle) * ring, 3.6 + Math.sin(angle) * ring, (noise(i, 3) - 0.5) * 2.4 + Math.sin(time * 0.7 + i) * 0.12,
        0.1 + noise(i, 4) * 0.19, i % 17 === 0 ? colors.ORANGE : [colors.SKY, colors.STEEL, colors.PALE][i % 3]);
    },
    // 1. The stream: three lanes, as the three Kafka partitions.
    (i, p, time) => {
      if (i >= 900) return hide();
      const lane = i % 3, u = (noise(i, 1) + time * 0.035) % 1;
      const edge = clamp(Math.min(u, 1 - u) * 12);
      put(-5.8 + u * 12.8, 0.35 + noise(i, 2) * 0.85 + Math.sin(u * 9 + lane) * 0.12, LANES[lane] + (noise(i, 3) - 0.5) * 0.85, 0.17 * edge,
        i % 97 === 0 ? colors.ORANGE : blue(i));
    },
    // 2. The height of a cube is its real score.
    (i, p, time) => {
      if (i >= scores.length) return hide();
      const u = (noise(i, 1) + time * 0.012) % 1, value = scores[i], rise = ease(clamp(p * 2.2));
      put(-5.6 + u * 11.2, 0.12 + value * 5.6 * rise, (noise(i, 3) - 0.5) * 4.4, (value >= 0.5 ? 0.27 : 0.15) * clamp(Math.min(u, 1 - u) * 14),
        value >= 0.5 ? colors.ORANGE : value >= 0.1 ? colors.GOLD : blue(i));
    },
    // 3. Poisoned data stops at the gate, the approved model stays behind it.
    (i, p, time) => {
      if (i < 512) {
        const a = i % 8, b = Math.floor(i / 8) % 8, c = Math.floor(i / 64), push = ease(clamp(p * 2)) * 1.6;
        const shake = p > 0.45 ? Math.sin(time * 9) * 0.02 : 0;
        return put(-5.6 + push + a * 0.34 + shake, 0.18 + b * 0.34, -1.19 + c * 0.34, 0.31, noise(i, 5) < 0.05 ? colors.ORANGE : colors.SKY);
      }
      if (i < 1024) {
        const k = i - 512, a = k % 8, b = Math.floor(k / 8) % 8, c = Math.floor(k / 64);
        return put(3.2 + a * 0.34, 0.18 + b * 0.34, -1.19 + c * 0.34, 0.31, k % 5 === 0 ? colors.STEEL : colors.NAVY);
      }
      const k = i - 1024;
      if (k >= 4 * 44) return hide();
      const gate = Math.floor(k / 44), n = k % 44, side = n < 14 ? 0 : n < 28 ? 1 : 2;
      const y = side === 2 ? 4.62 : 0.17 + (n % 14) * 0.33, z = side === 0 ? -2.4 : side === 1 ? 2.4 : -2.4 + (n - 28) * 0.32;
      put(-0.8 + gate * 1.05, y, z, 0.29, gate === 0 ? colors.ORANGE : colors.GREEN);
    },
    // 4. The new version replaces the old one: 25 %, 50 %, then 100 % of the pods.
    (i, p) => {
      if (i >= 1000) return hide();
      const pod = i % 4, k = Math.floor(i / 4), a = k % 5, b = Math.floor(k / 25), c = Math.floor(k / 5) % 5;
      const at = [0.12, 0.42, 0.68, 0.68][pod], done = clamp((p - at) / 0.16) > b / 10;
      put(-5.1 + pod * 3 + a * 0.33, 0.18 + b * 0.33, -0.66 + c * 0.33, 0.3, done ? colors.GREEN : k % 4 ? colors.STEEL : colors.SKY);
    },
    // 5. The real measurements of the forecast test.
    (i, p) => {
      if (i >= columns.length) return hide();
      const [k, n, row] = columns[i], shown = clamp(p * 1.7 * 1.15 - (k / rate.length) * 1.0 + 0.12) * 8;
      if (row === 2) return put(-6 + k * 0.3, 0.14 + n * 0.3, 2.1, 0.26 * clamp(shown), colors.GREEN);
      put(-6 + k * 0.3, 0.14 + n * 0.27, row ? -1.5 : 0.3, 0.25 * clamp(shown), row ? colors.ORANGE : colors.STEEL);
    },
    // 6. A calm floor of tiles.
    (i, p, time) => {
      const side = 38, a = i % side, b = Math.floor(i / side), d = Math.hypot(a - side / 2, (b - 19) * 1.0);
      put((a - side / 2) * 0.46, 0.4 + Math.sin(d * 0.55 - time * 0.9) * 0.34, (b - 22) * 0.46, 0.38,
        i % 53 === 0 ? colors.ORANGE : [colors.STEEL, colors.NAVY, colors.SKY][Math.floor(noise(i, 7) * 3)]);
    },
  ];
}
const VIEWS = [
  { eye: [0, 3.9, 20], at: [0, 3.6, 0] }, { eye: [-9, 9.5, 21], at: [0, 0.8, 0] }, { eye: [7, 7.4, 21.5], at: [0, 2.7, 0] },
  { eye: [-7.5, 8.2, 20.5], at: [0.2, 2.2, 0] }, { eye: [6.6, 8, 20], at: [0, 1.7, 0] }, { eye: [-4.2, 8, 22.5], at: [0, 2, 0] },
  { eye: [0, 7.4, 15.5], at: [0, 3.6, -1.5] },
];
/** Notes written in the scene, at a point of the 3D space. */
export const NOTES = [
  [], [["note_producer", [-4.6, 2.2, 0]], ["note_partitions", [0, 2.2, 0]], ["note_model", [5.6, 2.2, 0]]],
  [["note_threshold", [-4.6, 3.35, 2.2]], ["note_flagged", [3.8, 5.9, 0]], ["note_passed", [3.6, 1.0, 2.2]]],
  [["note_poisoned", [-3.2, 3.7, 0]], ["note_gate", [-0.8, 5.5, 0]], ["note_active", [4.4, 3.7, 0]]],
  [["note_pod1", [-4.44, 4.1, 0]], ["note_pod2", [-1.44, 4.1, 0]], ["note_pod34", [3.06, 4.1, 0]]],
  [["note_forecast", [1.2, 5.4, -1.5]], ["note_rate", [3.6, 3.5, 0.3]], ["note_pods", [4.2, 1.7, 2.1]]], [],
];

/** Part of a scene that must be played before its notes appear: a note never comes before what it names. */
const NOTED = [0, 0.05, 0.4, 0.05, 0.05, 0.6, 0];

/** The scrolled story. `position()` gives the scene as a number: 2.4 is 40 % after the start of scene 2. */
export function story(host, { measures, position, note }) {
  const stage = start(host), { renderer, scene, camera, floor } = stage;
  const cubes = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshStandardMaterial({ roughness: 0.55, metalness: 0.05 }), COUNT);
  cubes.castShadow = cubes.receiveShadow = true;
  cubes.frustumCulled = false;
  cubes.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  const plane = new THREE.Mesh(new THREE.PlaneGeometry(12, 5), new THREE.MeshBasicMaterial({ color: ORANGE, transparent: true, opacity: 0, side: THREE.DoubleSide, depthWrite: false }));
  plane.rotation.x = -Math.PI / 2;
  plane.position.y = 0.12 + 0.5 * 5.6;
  scene.add(cubes, plane);
  const scenes = places(measures), notes = NOTES.map((list) => list.map(([key, at]) => ({ node: note(key), at: new THREE.Vector3(...at) })));
  const matrix = new THREE.Matrix4(), color = new THREE.Color(), eye = new THREE.Vector3(), look = new THREE.Vector3(), point = new THREE.Vector3();
  const a = { x: 0, y: 0, z: 0, s: 0, c: null };
  let width = 0, height = 0, now = position(), frame = 0, begun = performance.now(), last = begun, alive = true, held = -1, since = 0;

  function draw(time) {
    // The position is approached slowly from below: the small margin lets a scene begin where the scroll stops.
    const base = Math.min(scenes.length - 1, Math.floor(now + 0.004)), local = Math.max(0, now - base);
    if (base !== held) { held = base; since = time; }
    // A scene stays for the first 60 % of its scroll, then the cubes leave for the next one.
    const next = Math.min(scenes.length - 1, base + 1), move = next === base ? 0 : clamp((local - 0.6) / 0.4), played = still() ? 1 : (time - since) / 2.4;
    // The scene also plays by itself for a reader who has stopped on it.
    const inside = clamp(Math.max(local / 0.6, played));
    for (let i = 0; i < COUNT; i++) {
      scenes[base](i, inside, time);
      let { x, y, z, s } = out;
      color.copy(out.c);
      const own = ease(clamp(move * 1.6 - noise(i, 6) * 0.6));
      if (own > 0) {
        Object.assign(a, out);
        scenes[next](i, 0, time);
        if (a.s === 0) { a.x = out.x; a.y = -0.5; a.z = out.z; }
        const tx = out.s ? out.x : a.x, ty = out.s ? out.y : -0.5, tz = out.s ? out.z : a.z;
        x = a.x + (tx - a.x) * own; z = a.z + (tz - a.z) * own;
        y = a.y + (ty - a.y) * own + Math.sin(own * Math.PI) * (a.s && out.s ? 0.9 + noise(i, 8) * 1.6 : 0);
        s = a.s + (out.s - a.s) * own;
        color.lerp(out.c, own);
      }
      matrix.makeScale(s, s, s);
      matrix.setPosition(x, y, z);
      cubes.setMatrixAt(i, matrix);
      cubes.setColorAt(i, color);
    }
    cubes.instanceMatrix.needsUpdate = true;
    cubes.instanceColor.needsUpdate = true;
    const turn = ease(move), from = VIEWS[base], to = VIEWS[next], narrow = width < 900;
    eye.fromArray(from.eye).lerp(point.fromArray(to.eye), turn);
    look.fromArray(from.at).lerp(point.fromArray(to.at), turn);
    eye.sub(look).multiplyScalar(narrow ? Math.max(1.05, 1.02 / (width / height)) : Math.max(1.08, 1.9 / (width / height))).add(look);
    camera.position.copy(eye);
    camera.lookAt(look);
    // The text is on the left (or below on a phone): the subject moves to the free part.
    const middle = 1 - clamp(now - (scenes.length - 2) - 0.5) ;
    if (narrow) camera.setViewOffset(width, height, 0, height * (0.21 * middle - 0.34 * (1 - middle)), width, height);
    else camera.setViewOffset(width, height, -width * 0.215 * middle, 0, width, height);
    const seen = (k) => clamp(1 - Math.abs(now - (k + 0.3)) * 2.6 + 0.5);
    plane.material.opacity = 0.17 * seen(2);
    plane.visible = plane.material.opacity > 0.005;
    floor.visible = now > 0.6;
    renderer.render(scene, camera);
    notes.forEach((list, k) => list.forEach(({ node, at }) => {
      const strength = k === base ? clamp(seen(k) * 2 - 0.6) * clamp((inside - NOTED[k]) * 6) : 0;
      node.style.opacity = strength;
      node.hidden = strength < 0.02;
      if (node.hidden) return;
      point.copy(at).project(camera);
      node.style.transform = `translate(${((point.x + 1) / 2 * width).toFixed(1)}px, ${((1 - point.y) / 2 * height).toFixed(1)}px) translate(-50%, -100%)`;
    }));
  }
  function size() {
    width = host.clientWidth; height = host.clientHeight;
    if (!width || !height) return;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
  }
  const watcher = new ResizeObserver(() => { size(); if (still()) { now = position(); draw(6); } });
  watcher.observe(host);
  size();
  function loop(at) {
    if (!alive) return;
    frame = requestAnimationFrame(loop);
    const step = Math.min(0.1, (at - last) / 1000);
    last = at;
    now += (position() - now) * (1 - Math.exp(-step * 7));
    draw((at - begun) / 1000);
  }
  const jump = () => { now = position(); draw(6); };
  if (still()) { jump(); addEventListener("scroll", jump, { passive: true }); } else frame = requestAnimationFrame(loop);
  return () => { alive = false; cancelAnimationFrame(frame); removeEventListener("scroll", jump); watcher.disconnect(); release(stage); };
}

// --------------------------------------------------------------- platform
/** Place of each service (column, row) and the links between them. */
const SPOTS = { producer: [-6, 0], redpanda: [-3, 0], "inference-api": [0, 0], postgres: [3, 0], console: [6, 0],
  victoriametrics: [0, 2.7], forecaster: [-3, 2.7], "keda-operator": [3, 2.7] };
const LINKS = [["producer", "redpanda"], ["redpanda", "inference-api"], ["inference-api", "postgres"], ["postgres", "console"],
  ["inference-api", "victoriametrics"], ["victoriametrics", "forecaster"], ["victoriametrics", "keda-operator"], ["keda-operator", "inference-api"]];
/** The map of the services. `rows` has a name and a kind: good, warn, bad or off. */
export function platformMap(host, rows, label) {
  const stage = start(host, { fov: 23 }), { renderer, scene, camera } = stage;
  const kinds = new Map(rows.map((r) => [r.name, r.kind])), tint = { good: colors.STEEL, warn: colors.GOLD, bad: colors.ORANGE, off: colors.SKY };
  const block = new THREE.BoxGeometry(1.7, 0.8, 1.3), nodes = [];
  for (const [name, [x, z]] of Object.entries(SPOTS)) {
    const kind = kinds.get(name) || "off";
    const mesh = new THREE.Mesh(block, new THREE.MeshStandardMaterial({ color: name === "inference-api" && kind === "good" ? colors.NAVY : tint[kind], roughness: 0.6 }));
    mesh.position.set(x, 0.4, z);
    mesh.castShadow = mesh.receiveShadow = true;
    scene.add(mesh);
    nodes.push({ node: label(name, kind), mesh, at: new THREE.Vector3(x, 0.85, z), kind });
  }
  const bits = [], bit = new THREE.BoxGeometry(0.16, 0.16, 0.16), paint = new THREE.MeshStandardMaterial({ color: ORANGE, roughness: 0.5 });
  for (const [from, to] of LINKS) {
    const [ax, az] = SPOTS[from], [bx, bz] = SPOTS[to], length = Math.hypot(bx - ax, bz - az);
    const road = new THREE.Mesh(new THREE.BoxGeometry(length, 0.03, 0.12), new THREE.MeshStandardMaterial({ color: SKY }));
    road.position.set((ax + bx) / 2, 0.02, (az + bz) / 2);
    road.rotation.y = -Math.atan2(bz - az, bx - ax);
    road.receiveShadow = true;
    scene.add(road);
    if ([from, to].some((n) => (kinds.get(n) || "off") === "bad")) continue; // nothing moves to or from a stopped service
    for (let k = 0; k < 3; k++) {
      const mesh = new THREE.Mesh(bit, paint);
      mesh.castShadow = true;
      scene.add(mesh);
      bits.push({ mesh, ax, az, bx, bz, shift: k / 3 });
    }
  }
  const point = new THREE.Vector3();
  let width = 0, height = 0, frame = 0, alive = true;
  function draw(time) {
    for (const { mesh, ax, az, bx, bz, shift } of bits) {
      const u = (time * 0.22 + shift) % 1;
      mesh.position.set(ax + (bx - ax) * u, 0.14, az + (bz - az) * u);
    }
    for (const { mesh, kind } of nodes) mesh.position.y = kind === "bad" ? 0.4 + Math.abs(Math.sin(time * 2.4)) * 0.14 : 0.4;
    const sway = Math.sin(time * 0.18) * 0.9, far = Math.max(1, 2.6 / (width / height));
    camera.position.set(sway - 1.5, 8.6 * far, 13 * far + 1.3);
    camera.lookAt(0, 0.35, 1.3);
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
// --------------------------------------------------------------- overview
/**
 * The dimensions of the platform, one plate above the other. The chosen plate slides forward and shows its parts.
 * `layers` is a list of { name, parts }, from top to bottom. `label(text, kind)` makes a name on the picture.
 */
export function layersMap(host, layers, { label, pick }) {
  const stage = start(host, { fov: 25 }), { renderer, scene, camera, canvas } = stage;
  const GAP = 1.55, WIDTH = 10, DEPTH = 3.4, last = layers.length - 1;
  const plate = new THREE.BoxGeometry(WIDTH, 0.18, DEPTH), block = new THREE.BoxGeometry(1.15, 0.62, 1.05), bit = new THREE.BoxGeometry(0.15, 0.15, 0.15);
  const paint = new THREE.MeshStandardMaterial({ color: ORANGE, roughness: 0.5 });
  const floors = layers.map(({ name, parts }, k) => {
    const group = new THREE.Group(), base = new THREE.MeshStandardMaterial({ color: "#f4f7fa", roughness: 0.75 }), solid = new THREE.MeshStandardMaterial({ color: STEEL, roughness: 0.6 });
    const slab = new THREE.Mesh(plate, base);
    slab.castShadow = slab.receiveShadow = true;
    slab.userData.layer = k;
    group.add(slab);
    const at = parts.map((_, n) => (parts.length === 1 ? 0 : (n / (parts.length - 1) - 0.5) * (WIDTH - 2.2)));
    const names = parts.map((part, n) => {
      const mesh = new THREE.Mesh(block, solid);
      mesh.position.set(at[n], 0.4, 0);
      mesh.castShadow = mesh.receiveShadow = true;
      mesh.userData.layer = k;
      group.add(mesh);
      return { node: label(part, "part"), at: new THREE.Vector3(at[n], 0.8, 0) };
    });
    const bits = [0, 1, 2, 3].map((n) => {
      const mesh = new THREE.Mesh(bit, paint);
      group.add(mesh);
      return { mesh, shift: n / 4 };
    });
    scene.add(group);
    return { group, base, solid, names, bits, from: at[0], to: at.at(-1), title: { node: label(name, "title"), at: new THREE.Vector3(-WIDTH / 2 + 0.2, 0.1, DEPTH / 2) }, open: 0 };
  });
  // What ties the dimensions together: a stream that goes up on one side and down on the other.
  const stream = Array.from({ length: 14 }, (_, n) => {
    const mesh = new THREE.Mesh(bit, paint);
    scene.add(mesh);
    return { mesh, side: n % 2 ? 1 : -1, shift: n / 14 };
  });
  const point = new THREE.Vector3(), ray = new THREE.Raycaster(), pointer = new THREE.Vector2();
  let width = 0, height = 0, frame = 0, alive = true, chosen = 0, before = performance.now();
  const place = ({ node, at }, group) => {
    point.copy(at).add(group.position).project(camera);
    node.style.transform = `translate(${((point.x + 1) / 2 * width).toFixed(1)}px, ${((1 - point.y) / 2 * height).toFixed(1)}px)`;
  };
  function draw(at) {
    const time = at / 1000, step = still() ? 1 : 1 - Math.exp(-Math.min(0.1, (at - before) / 1000) * 8);
    before = at;
    const sway = still() ? 0 : Math.sin(time * 0.22) * 0.5, far = Math.max(1, 1.36 / (width / height));
    camera.position.set((5.5 + sway) * far, 3.4 + 6.2 * far, 18.5 * far);
    camera.lookAt(0, 3.4, 0.3);
    camera.updateMatrixWorld();
    floors.forEach((floor, k) => {
      floor.open += ((k === chosen ? 1 : 0) - floor.open) * step;
      const lift = k < chosen ? 0.75 : 0, { group, open } = floor;
      group.position.y += ((last - k) * GAP + 0.1 + lift - group.position.y) * step;
      group.position.z = open * 1.5;
      floor.solid.color.copy(colors.SKY).lerp(colors.NAVY, open);
      floor.base.color.set("#f4f7fa").lerp(colors.PEACH, open * 0.55);
      floor.bits.forEach(({ mesh, shift }) => { mesh.visible = open > 0.5; mesh.position.set(floor.from + (floor.to - floor.from) * ((time * 0.13 + shift) % 1), 0.17, 0.85); });
    });
    const top = floors[0].group.position.y;
    stream.forEach(({ mesh, side, shift }) => { const u = (time * 0.07 + shift) % 1; mesh.position.set(side * (WIDTH / 2 + 0.35), 0.1 + (side > 0 ? u : 1 - u) * top, -0.6); });
    renderer.render(scene, camera);
    floors.forEach((floor) => {
      place(floor.title, floor.group);
      floor.names.forEach((name) => { name.node.style.opacity = clamp(floor.open * 3 - 2); if (floor.open > 0.5) place(name, floor.group); });
    });
  }
  const hit = (event) => {
    const box = canvas.getBoundingClientRect();
    ray.setFromCamera(pointer.set((event.clientX - box.left) / box.width * 2 - 1, 1 - (event.clientY - box.top) / box.height * 2), camera);
    return ray.intersectObjects(floors.map((f) => f.group)).find((found) => found.object.userData.layer !== undefined)?.object.userData.layer;
  };
  canvas.addEventListener("pointermove", (event) => { canvas.style.cursor = hit(event) === undefined ? "" : "pointer"; });
  canvas.addEventListener("click", (event) => { const layer = hit(event); if (layer !== undefined) pick(layer); });
  const watcher = new ResizeObserver(() => {
    width = host.clientWidth; height = host.clientHeight;
    if (!width || !height) return;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    draw(performance.now());
  });
  watcher.observe(host);
  const loop = (at) => { if (!alive) return; frame = requestAnimationFrame(loop); if (width) draw(at); };
  if (!still()) frame = requestAnimationFrame(loop);
  return { choose: (k) => { chosen = k; if (still() && width) { draw(performance.now()); draw(performance.now()); } },
    stop: () => { alive = false; cancelAnimationFrame(frame); watcher.disconnect(); release(stage); } };
}

export const has3d = () => {
  try { return Boolean(document.createElement("canvas").getContext("webgl2")); } catch { return false; }
};
