// The 3D scene on the sign-in page: a scanner reads each sample, and the details it
// finds lift off the page. Pictures and positions come from scripts/make_scene.py.
import {
  BufferAttribute, BufferGeometry, CanvasTexture, DoubleSide, Group, LinearFilter, LinearMipmapLinearFilter, Mesh,
  PerspectiveCamera, PlaneGeometry, Points, AdditiveBlending, Scene, ShaderMaterial, TextureLoader, Vector2, Vector4, WebGLRenderer,
} from "/static/vendor/three.min.js";

// One document's turn, in seconds.
const TURN = 9.6, SCAN_FROM = 1.0, SCAN_TIME = 2.9, FLIGHT = 1.15, GATHER = 7.7;
const HEIGHT = 4.2; // of a portrait page, in scene units
const CHIP = { w: 2.3, h: 0.54, gap: 0.14 };
const MAX_FIELDS = 6;

const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const mix = (a, b, t) => a + (b - a) * t;
const smooth = (t) => { t = clamp(t); return t * t * (3 - 2 * t); };
const settle = (t) => 1 - (1 - clamp(t)) ** 4;

const PAGE_VERTEX = `
  uniform float uTime, uCurl; uniform vec2 uSize;
  varying vec2 vUv; varying vec3 vNormal2;
  float bend(vec2 p) {
    return uCurl * (0.055 * p.x * p.x + 0.05 * sin(p.y * 0.9 + p.x * 0.5 + uTime * 0.7) + 0.02 * sin(p.x * 1.8 - uTime * 0.9));
  }
  void main() {
    vUv = uv;
    vec3 p = vec3(position.xy * uSize, 0.0);
    p.z = bend(p.xy);
    float e = 0.02;
    vec3 n = normalize(vec3(bend(p.xy) - bend(p.xy + vec2(e, 0.0)), bend(p.xy) - bend(p.xy + vec2(0.0, e)), e));
    vNormal2 = normalize(normalMatrix * n);
    gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
  }`;
const PAGE_FRAGMENT = `
  uniform sampler2D uMap; uniform float uBeam, uBeamOn, uDim; uniform vec4 uBoxes[${MAX_FIELDS}]; uniform float uLit[${MAX_FIELDS}];
  varying vec2 vUv; varying vec3 vNormal2;
  void main() {
    vec3 color = gl_FrontFacing ? texture2D(uMap, vUv).rgb : vec3(0.93, 0.95, 0.94);
    vec2 at = vec2(vUv.x, 1.0 - vUv.y);
    for (int i = 0; i < ${MAX_FIELDS}; i++) {
      vec4 b = uBoxes[i];
      float inside = step(b.x, at.x) * step(at.x, b.x + b.z * uLit[i]) * step(b.y, at.y) * step(at.y, b.y + b.w);
      color *= mix(vec3(1.0), vec3(1.0, 0.86, 0.2), inside);
    }
    vec3 n = normalize(gl_FrontFacing ? vNormal2 : -vNormal2);
    float light = 0.72 + 0.36 * max(dot(n, normalize(vec3(-0.35, 0.55, 0.8))), 0.0);
    color *= light * mix(1.0, 0.62, uDim);
    float d = at.y - uBeam;
    float glow = uBeamOn * exp(-abs(d) * (d > 0.0 ? 26.0 : 9.0));
    color = mix(color, color * vec3(0.30, 1.0, 0.72), glow * 0.85);
    color += uBeamOn * vec3(0.85, 1.0, 0.94) * exp(-d * d * 60000.0);
    gl_FragColor = vec4(color, 1.0);
  }`;
const PLAIN_VERTEX = `
  varying vec2 vUv;
  void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;
const SHADOW_FRAGMENT = `
  uniform float uStrength; uniform vec2 uInner; varying vec2 vUv;
  void main() {
    vec2 d = max(abs(vUv - 0.5) - uInner, 0.0) / (0.5 - uInner);
    float a = 1.0 - smoothstep(0.0, 1.0, length(d));
    gl_FragColor = vec4(0.0, 0.10, 0.07, a * a * uStrength);
  }`;
const CHIP_FRAGMENT = `
  uniform sampler2D uPage, uCard; uniform vec4 uBox; uniform vec2 uSize; uniform float uMix, uAlpha; varying vec2 vUv;
  void main() {
    vec2 at = vec2(uBox.x + vUv.x * uBox.z, 1.0 - (uBox.y + (1.0 - vUv.y) * uBox.w));
    vec3 cut = texture2D(uPage, at).rgb * vec3(1.0, 0.86, 0.2);
    vec3 color = mix(cut, texture2D(uCard, vUv).rgb, uMix);
    float r = 0.09 * uMix;
    vec2 q = abs((vUv - 0.5) * uSize) - uSize * 0.5 + r;
    float edge = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
    float a = 1.0 - smoothstep(-fwidth(edge), 0.0, edge);
    gl_FragColor = vec4(color, a * uAlpha);
  }`;
const SHEET_FRAGMENT = `
  uniform float uOn; varying vec2 vUv;
  void main() {
    float sides = smoothstep(0.0, 0.12, vUv.x) * smoothstep(1.0, 0.88, vUv.x);
    gl_FragColor = vec4(vec3(0.45, 1.0, 0.78), uOn * sides * pow(1.0 - vUv.y, 2.2) * 0.55);
  }`;
const DUST_VERTEX = `
  uniform float uTime, uBeamY, uBeamOn, uScale; attribute float aSeed; varying float vLight;
  void main() {
    vec3 p = position;
    p.y = mod(p.y + uTime * (0.05 + aSeed * 0.08) + 3.5, 7.0) - 3.5;
    p.x += sin(uTime * 0.3 + aSeed * 40.0) * 0.25;
    vLight = 0.16 + uBeamOn * exp(-abs(p.y - uBeamY) * 3.0);
    vec4 view = modelViewMatrix * vec4(p, 1.0);
    gl_PointSize = uScale * (0.012 + aSeed * 0.022) * (0.7 + vLight) / -view.z;
    gl_Position = projectionMatrix * view;
  }`;
const DUST_FRAGMENT = `
  varying float vLight;
  void main() { float d = length(gl_PointCoord - 0.5); gl_FragColor = vec4(0.8, 1.0, 0.92, smoothstep(0.5, 0.05, d) * vLight); }`;

/** A label and value on highlighter yellow, drawn to match the page's type. */
function cardTexture(field) {
  const canvas = document.createElement("canvas");
  canvas.width = 1024;
  canvas.height = Math.round(1024 * CHIP.h / CHIP.w);
  const c = canvas.getContext("2d"), left = 44, room = canvas.width - left * 2;
  c.fillStyle = "#ffdc33";
  c.fillRect(0, 0, canvas.width, canvas.height);
  c.fillStyle = "#4d4413";
  c.font = '500 54px "Funnel Sans"';
  c.fillText(field.label, left, 88);
  let size = 88;
  c.fillStyle = "#0c2019";
  do c.font = `700 ${size}px "Funnel Display"`; while (c.measureText(field.value).width > room && --size > 40);
  c.fillText(field.value, left, 188);
  const texture = new CanvasTexture(canvas);
  texture.anisotropy = 8;
  return texture;
}

export async function startScene(canvas, stage, { still = false } = {}) {
  const renderer = new WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "low-power" });
  const kept = []; // everything with GPU memory to free
  const keep = (x) => (kept.push(x), x);
  const release = () => { kept.forEach((x) => x.dispose()); renderer.dispose(); };

  let docs;
  try {
    const list = await (await fetch("/static/scene/scene.json")).json();
    const loader = new TextureLoader();
    const [maps] = await Promise.all([
      Promise.all(list.map((d) => loader.loadAsync(`/static/scene/${d.image}`))),
      document.fonts.load('700 40px "Funnel Display"'), document.fonts.load('500 40px "Funnel Sans"'),
    ]);
    docs = list.map((d, i) => ({ ...d, map: keep(maps[i]) }));
  } catch (error) {
    release();
    throw error;
  }

  const scene = new Scene(), rig = new Group(), camera = new PerspectiveCamera(30, 1, 0.1, 60);
  camera.position.z = 13;
  scene.add(rig);
  const paper = keep(new PlaneGeometry(1, 1, 40, 40)), flat = keep(new PlaneGeometry(1, 1));

  const material = (vertexShader, fragmentShader, uniforms, extra = {}) =>
    keep(new ShaderMaterial({ vertexShader, fragmentShader, uniforms: Object.fromEntries(Object.entries(uniforms).map(([k, value]) => [k, { value }])), ...extra }));
  const see = { transparent: true, depthWrite: false };
  function shadow(w, h, spread, strength) {
    const W = w + spread * 2, H = h + spread * 2;
    const mesh = new Mesh(flat, material(PLAIN_VERTEX, SHADOW_FRAGMENT, { uStrength: strength, uInner: new Vector2((w * 0.42) / W, (h * 0.42) / H) }, see));
    mesh.scale.set(W, H, 1);
    return mesh;
  }

  for (const doc of docs) {
    doc.map.minFilter = LinearMipmapLinearFilter;
    doc.map.magFilter = LinearFilter;
    doc.map.anisotropy = renderer.capabilities.getMaxAnisotropy();
    doc.h = doc.aspect > 1 ? 2.5 : HEIGHT;
    doc.w = doc.h * doc.aspect;
    doc.group = new Group();
    const pad = 0.006;
    const boxes = Array.from({ length: MAX_FIELDS }, (_, i) => {
      const b = doc.fields[i]?.box;
      return b ? new Vector4(b[0] - pad, b[1] - pad, b[2] + pad * 2, b[3] + pad * 2) : new Vector4(-1, -1, 0, 0);
    });
    doc.page = new Mesh(paper, material(PAGE_VERTEX, PAGE_FRAGMENT, {
      uMap: doc.map, uTime: 0, uCurl: 1, uSize: new Vector2(doc.w, doc.h), uBeam: 0, uBeamOn: 0, uDim: 0, uBoxes: boxes, uLit: new Float32Array(MAX_FIELDS),
    }, { side: DoubleSide }));
    doc.page.frustumCulled = false;
    const under = shadow(doc.w, doc.h, 0.7, 0.5);
    under.position.set(0.16, -0.24, -0.3);
    doc.beam = new Mesh(flat, material(PLAIN_VERTEX, SHEET_FRAGMENT, { uOn: 0 }, { ...see, side: DoubleSide, blending: AdditiveBlending }));
    doc.beam.scale.set(doc.w * 1.12, 1.7, 1);
    doc.beam.rotation.x = Math.PI / 2; // stands straight out of the page
    doc.group.add(under, doc.page, doc.beam);
    rig.add(doc.group);

    // Details in reading order; each leaves the page as the beam passes it.
    const total = doc.fields.length * (CHIP.h + CHIP.gap) - CHIP.gap;
    doc.chips = doc.fields.map((field, i) => {
      const [x, y, w, h] = field.box, box = boxes[i];
      const group = new Group();
      const face = new Mesh(flat, material(PLAIN_VERTEX, CHIP_FRAGMENT, { uPage: doc.map, uCard: keep(cardTexture(field)), uBox: box, uSize: new Vector2(1, 1), uMix: 0, uAlpha: 0 }, see));
      const under = shadow(CHIP.w, CHIP.h, 0.28, 0);
      under.position.set(0.07, -0.12, -0.12);
      face.renderOrder = 3;
      under.renderOrder = 2;
      group.add(under, face);
      rig.add(group);
      return { group, face, under, at: y + h / 2, from: { x: (x + w / 2 - 0.5) * doc.w, y: (0.5 - y - h / 2) * doc.h, w: box.z * doc.w, h: box.w * doc.h }, to: { y: total / 2 - CHIP.h / 2 - i * (CHIP.h + CHIP.gap) } };
    });
  }

  const seeds = 90, spots = new Float32Array(seeds * 3), seed = new Float32Array(seeds);
  for (let i = 0; i < seeds; i++) {
    const r = (n) => { const v = Math.sin((i + 1) * n) * 43758.5453; return v - Math.floor(v); };
    spots.set([(r(12.98) - 0.5) * 10, (r(78.23) - 0.5) * 7, (r(37.71) - 0.4) * 5], i * 3);
    seed[i] = r(93.99);
  }
  const cloud = keep(new BufferGeometry());
  cloud.setAttribute("position", new BufferAttribute(spots, 3));
  cloud.setAttribute("aSeed", new BufferAttribute(seed, 1));
  const dust = new Points(cloud, material(DUST_VERTEX, DUST_FRAGMENT, { uTime: 0, uBeamY: 0, uBeamOn: 0, uScale: 1 }, { ...see, blending: AdditiveBlending }));
  dust.renderOrder = 4;
  dust.frustumCulled = false;
  rig.add(dust);

  // Where a page rests: being read, next in line, and just read.
  const SLOTS = [
    { x: -1.3, y: 0, z: 0, rx: -0.1, ry: 0.36, rz: 0.03 },
    { x: 1.7, y: 1.0, z: -3.4, rx: 0.05, ry: -0.42, rz: -0.12 },
    { x: -2.1, y: -1.0, z: -4.6, rx: 0.1, ry: 0.62, rz: 0.16 },
  ];
  const look = new Vector2(), aim = new Vector2();
  let width = 0, height = 0;

  function resize() {
    const area = canvas.parentElement.getBoundingClientRect(), box = stage.getBoundingClientRect();
    if (!area.width || !box.width) return false;
    width = area.width;
    height = area.height;
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    // Fit the page and its details inside the stage, wherever the layout puts it.
    const unit = (2 * Math.tan((camera.fov * Math.PI) / 360) * camera.position.z) / height;
    rig.scale.setScalar(Math.min((box.width * unit) / 6.9, (box.height * unit) / 5.3));
    rig.position.set((box.left + box.width * 0.485 - area.left - width / 2) * unit, (height / 2 - (box.top + box.height / 2 - area.top)) * unit, 0);
    dust.material.uniforms.uScale.value = renderer.domElement.height * 2.2;
    return true;
  }

  function draw(time) {
    if (!width && !resize()) return;
    const turn = Math.floor(time / TURN), t = time - turn * TURN, n = docs.length;
    let beamY = 0, beamOn = 0;
    docs.forEach((doc, i) => {
      const place = (((i - turn) % n) + n) % n; // 0 is being read
      const u = doc.page.material.uniforms, reading = place === 0;
      // The change of places starts at the end of one turn and finishes in the next.
      const move = smooth((t - (TURN - 1.0)) / 1.9), late = smooth((t + 1.0) / 1.9);
      const spot = {};
      for (const k in SLOTS[0]) {
        const now = SLOTS[place][k], next = SLOTS[(place + n - 1) % n][k], before = SLOTS[(place + 1) % n][k];
        spot[k] = t > TURN - 1.0 ? mix(now, next, move) : turn === 0 ? now : mix(before, now, late);
      }
      const changing = t > TURN - 1.0, passing = changing ? move : 1 - late;
      const leaving = changing ? reading : place === n - 1;
      const lift = Math.sin(Math.PI * passing) * (turn === 0 && t < TURN - 1.0 ? 0 : 1);
      doc.group.position.set(spot.x, spot.y + 0.05 * Math.sin(time * 0.8 + i * 2) + lift * (leaving ? -0.5 : 0.35), spot.z);
      doc.group.rotation.set(spot.rx + 0.015 * Math.sin(time * 0.6 + i), spot.ry + 0.03 * Math.sin(time * 0.45 + i * 1.7), spot.rz);
      u.uTime.value = time + i * 3;
      u.uCurl.value = 1 + lift * 1.6;
      u.uDim.value = clamp(-spot.z / 5);
      const scan = (t - SCAN_FROM) / SCAN_TIME, on = reading ? smooth(scan * 12 + 0.5) * smooth((1.05 - scan) * 12) : 0;
      u.uBeam.value = scan;
      u.uBeamOn.value = doc.beam.material.uniforms.uOn.value = on;
      doc.beam.visible = on > 0.001;
      doc.beam.position.set(0, (0.5 - scan) * doc.h, 0.85);
      if (reading) { beamY = (0.5 - scan) * doc.h; beamOn = on; }
      doc.group.updateMatrix();

      doc.chips.forEach((chip, k) => {
        const hit = SCAN_FROM + chip.at * SCAN_TIME;
        u.uLit.value[k] = reading ? settle((t - hit) / 0.45) : place === n - 1 && turn > 0 ? 1 - smooth(t / 0.9) : 0;
        const fly = clamp((t - hit - 0.35 - k * 0.07) / FLIGHT), leave = smooth((t - GATHER - k * 0.07) / 0.8);
        chip.group.visible = reading && fly > 0 && leave < 1;
        if (!chip.group.visible) return;
        const e = smooth(fly), { from, to } = chip, uniforms = chip.face.material.uniforms;
        chip.group.position.set(from.x, from.y, 0.12).applyMatrix4(doc.group.matrix);
        const p = chip.group.position, arc = Math.sin(Math.PI * e), sway = 0.03 * Math.sin(time * 1.1 + k * 0.9) * e;
        p.set(mix(p.x, 1.4, e) + leave * 1.2, mix(p.y, to.y, e) + arc * 0.25 + sway, mix(p.z, 1.15 + k * 0.05, e) + arc * 1.5 - leave * 1.4);
        const r = doc.group.rotation;
        chip.group.rotation.set(mix(r.x, 0.02, e) - arc * 0.5, mix(r.y, -0.2, e) + arc * 0.35 + leave * 0.9, mix(r.z, 0, e));
        const w = mix(from.w, CHIP.w, e), h = mix(from.h, CHIP.h, e);
        chip.face.scale.set(w, h, 1);
        uniforms.uSize.value.set(w, h);
        uniforms.uMix.value = smooth((fly - 0.25) / 0.45);
        uniforms.uAlpha.value = clamp(fly * 8) * (1 - leave);
        chip.under.scale.set(w + 0.56, h + 0.56, 1);
        chip.under.material.uniforms.uStrength.value = 0.42 * e * (1 - leave);
      });
    });
    const d = dust.material.uniforms;
    d.uTime.value = time;
    d.uBeamY.value = beamY;
    d.uBeamOn.value = beamOn;
    look.lerp(aim, 0.06);
    rig.rotation.set(look.y * 0.12, look.x * 0.2, 0);
    renderer.render(scene, camera);
  }

  // --- Running it: only while it can be seen ---
  const REST = 6.6; // everything found and laid out
  let clock = 0, last = 0, frame = 0, paused = still, seen = true, stopped = false;
  function tick(now) {
    frame = requestAnimationFrame(tick);
    clock += Math.min((now - last) / 1000, 0.05);
    last = now;
    draw(clock);
  }
  function run() {
    cancelAnimationFrame(frame);
    if (stopped || paused || !seen || document.hidden) return;
    last = performance.now();
    frame = requestAnimationFrame(tick);
  }
  const events = new AbortController(), signal = events.signal;
  addEventListener("pointermove", (e) => { if (e.pointerType === "mouse") aim.set((e.clientX / innerWidth) * 2 - 1, (e.clientY / innerHeight) * 2 - 1); }, { signal, passive: true });
  document.addEventListener("visibilitychange", run, { signal });
  const sizes = new ResizeObserver(() => { if (!stopped && resize()) draw(clock); });
  sizes.observe(canvas.parentElement);
  sizes.observe(stage);
  const sight = new IntersectionObserver(([entry]) => { seen = entry.isIntersecting; run(); });
  sight.observe(stage);

  if (still) clock = REST;
  resize();
  draw(clock);
  run();
  return {
    get paused() { return paused; },
    setPaused(yes) { paused = yes; run(); },
    show(seconds) { clock = seconds; draw(clock); },
    stop() {
      stopped = true;
      cancelAnimationFrame(frame);
      events.abort();
      sizes.disconnect();
      sight.disconnect();
      release();
      renderer.forceContextLoss();
    },
  };
}
