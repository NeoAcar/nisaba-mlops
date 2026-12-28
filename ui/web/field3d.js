// The digital twin as a scene. Everything that carries meaning comes from /twin:
// soil shade = row moisture (now or forecast), fruit colours = the row's green / turning / ripe shares,
// sun and sky = field time at the field's coordinates. The barn, trees and hills are scenery.
import * as THREE from "./vendor/three.min.js";

const ROW_GAP = 1.6, BED_W = 0.92, BED_H = 0.26;
const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t); };
const ease = t => t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
const C = h => new THREE.Color(h);

function rng(seed) { return () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
const hash = (x, y) => { const s = Math.sin(x * 127.1 + y * 311.7) * 43758.5453; return s - Math.floor(s); };
function noise(x, y) {
  const i = Math.floor(x), j = Math.floor(y), u = x - i, v = y - j, a = u * u * (3 - 2 * u), b = v * v * (3 - 2 * v);
  return lerp(lerp(hash(i, j), hash(i + 1, j), a), lerp(hash(i, j + 1), hash(i + 1, j + 1), a), b);
}
const fbm = (x, y, o = 4) => { let s = 0, a = 0.5, n = 0; for (let k = 0; k < o; k++) { s += a * noise(x, y); n += a; x = x * 2.03 + 17; y = y * 2.03 + 9; a *= 0.5; } return s / n; };

// ---------------------------------------------------------------- textures painted at start-up

function canvas(w, h, paint) { const c = document.createElement("canvas"); c.width = w; c.height = h; paint(c.getContext("2d"), w, h); return c; }

function soilTexture() {
  const t = new THREE.CanvasTexture(canvas(256, 256, (g, w, h) => {
    const im = g.createImageData(w, h);
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      // tileable: blend the noise with itself across the edges
      const s = (px, py) => 0.55 * fbm(px / 26, py / 26, 4) + 0.45 * noise(px / 3.1, py / 3.1);
      const fx = x / w, fy = y / h;
      const n = lerp(lerp(s(x, y), s(x + w, y), 1 - fx), lerp(s(x, y + h), s(x + w, y + h), 1 - fx), 1 - fy);
      const v = 255 * clamp(0.42 + (n - 0.5) * 2.1 + 0.28, 0.25, 1), i = (y * w + x) * 4;
      im.data[i] = im.data[i + 1] = im.data[i + 2] = v; im.data[i + 3] = 255;
    }
    g.putImageData(im, 0, 0);
  }));
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.anisotropy = 8;
  return t;
}

// one compound tomato leaf: rachis, terminal leaflet, three lobed pairs and the small ones between
function leafTextures() {
  const S = 512;
  const leaflet = (g, x, y, len, wid, ang, fill, vein) => {
    g.save(); g.translate(x, y); g.rotate(ang);
    g.beginPath(); g.moveTo(0, 0);
    const lobes = 5, side = s => { for (let k = 1; k <= lobes; k++) { const a = k / lobes, w = wid * Math.sin(Math.PI * Math.pow(a, 0.72)) * (1 - 0.16 * a);
      g.quadraticCurveTo(s * (w + wid * 0.24), -len * (a - 0.13), s * w * 0.8, -len * a); } };
    side(1); g.lineTo(0, -len * 1.06); g.moveTo(0, 0); side(-1); g.lineTo(0, -len * 1.06); g.closePath(); g.fillStyle = fill; g.fill();
    if (vein) { g.strokeStyle = vein; g.lineWidth = 3; g.beginPath(); g.moveTo(0, 0); g.lineTo(0, -len); g.stroke(); g.lineWidth = 1.6;
      for (let k = 1; k < 5; k++) for (const s of [-1, 1]) { g.beginPath(); g.moveTo(0, -len * k / 5.4); g.lineTo(s * wid * 0.72, -len * (k / 5.4 + 0.16)); g.stroke(); } }
    g.restore();
  };
  const paint = (g, colour) => {
    const f = i => colour ? ["#5f9440", "#558a3a", "#6a9d47", "#4d8035"][i % 4] : "#fff", v = colour ? "#93bb6c" : null;
    g.strokeStyle = colour ? "#7ba455" : "#fff"; g.lineWidth = 9; g.beginPath(); g.moveTo(256, 512); g.lineTo(256, 150); g.stroke();
    leaflet(g, 256, 178, 160, 60, 0, f(0), v);
    [[210, 132, 48], [300, 150, 54], [392, 124, 44]].forEach(([y, l, w], i) => { leaflet(g, 256, y, l, w, 1.12, f(i + 1), v); leaflet(g, 256, y + 10, l, w, -1.12, f(i + 2), v); });
    [[262, 48, 20], [350, 46, 20], [440, 44, 18]].forEach(([y, l, w], i) => { leaflet(g, 256, y, l, w, 1.35, f(i), null); leaflet(g, 256, y, l, w, -1.35, f(i + 3), null); });
  };
  const map = new THREE.CanvasTexture(canvas(S, S, (g, w, h) => { g.fillStyle = "#588d3b"; g.fillRect(0, 0, w, h); paint(g, true); }));
  const alpha = new THREE.CanvasTexture(canvas(S, S, (g, w, h) => { g.fillStyle = "#000"; g.fillRect(0, 0, w, h); paint(g, false); }));
  map.colorSpace = THREE.SRGBColorSpace; map.anisotropy = alpha.anisotropy = 4;
  return { map, alpha };
}

// ---------------------------------------------------------------- geometry

// a leaf card that arches away from the stem; aPivot lets the shader fold it back to the stem
function plantGeometry(seed) {
  const r = rng(seed), H = 1.18;
  const pos = [], nor = [], uv = [], col = [], piv = [], idx = [];
  const n = 22;
  for (let k = 0; k < n; k++) {
    const f = k / (n - 1), h = lerp(0.16, H, f), az = k * 2.4 + r() * 0.7, len = lerp(0.46, 0.22, Math.pow(f, 2.4)) * lerp(0.85, 1.15, r()) * (f < 0.12 ? 0.75 : 1), wid = len * 0.86;
    const up = lerp(0.25, 0.95, f), droop = lerp(1.25, 0.6, f), dx = Math.cos(az), dz = Math.sin(az), shade = lerp(0.5, 1.12, Math.pow(f, 0.7)), base = pos.length / 3;
    let x = 0.03, y = h, ang = up;
    for (let s = 0; s <= 4; s++) {
      if (s) { x += Math.cos(ang) * len / 4; y += Math.sin(ang) * len / 4; ang -= droop / 4 * 1.5; }
      for (const w of [-1, 0, 1]) {
        const ox = dx * x - dz * w * wid / 2, oz = (dz * x + dx * w * wid / 2) * 0.82, oy = y + (w ? 0.035 * len / 0.4 : 0);
        pos.push(ox, oy, oz); uv.push((w + 1) / 2, s / 4); piv.push(0, h, 0);
        const nx = ox * 1.4, ny = 0.55 + (oy - 0.6) * 0.5, nz = oz * 1.4, l = Math.hypot(nx, ny, nz); nor.push(nx / l, ny / l, nz / l);
        const c = shade * lerp(0.72, 1.08, s / 4); col.push(c, c, c * 0.92);
      }
    }
    for (let s = 0; s < 4; s++) for (let w = 0; w < 2; w++) { const a = base + s * 3 + w; idx.push(a, a + 1, a + 3, a + 1, a + 4, a + 3); }
  }
  const leaf = new THREE.BufferGeometry();
  leaf.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); leaf.setAttribute("normal", new THREE.Float32BufferAttribute(nor, 3));
  leaf.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2)); leaf.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
  leaf.setAttribute("aPivot", new THREE.Float32BufferAttribute(piv, 3)); leaf.setIndex(idx);
  const path = new THREE.CatmullRomCurve3([0, 0.35, 0.75, H + 0.04].map((y, i) => new THREE.Vector3(i ? (r() - 0.5) * 0.07 : 0, y, i ? (r() - 0.5) * 0.07 : 0)));
  return { leaf, stem: new THREE.TubeGeometry(path, 5, 0.013, 4) };
}

function bedGeometry(L) {
  const nx = 170, prof = [[-0.5, 0], [-0.4, 0.55], [-0.24, 0.94], [0, 1], [0.24, 0.94], [0.4, 0.55], [0.5, 0]], pos = [], uv = [], idx = [];
  for (let i = 0; i <= nx; i++) for (const [z, y] of prof) {
    const x = (i / nx - 0.5) * L, end = smooth(0, 0.5, L / 2 - Math.abs(x)), e = y ? (fbm(x * 2.2, z * 5 + 3, 3) - 0.5) * 0.09 : 0;
    pos.push(x, (y * BED_H + e) * end - (y ? 0 : 0.03), z * BED_W * lerp(0.6, 1, end) + (fbm(x * 1.3, z * 3, 2) - 0.5) * 0.09); uv.push(x / 1.7, z * BED_W / 1.7 + 0.5);
  }
  const m = prof.length;
  for (let i = 0; i < nx; i++) for (let j = 0; j < m - 1; j++) { const a = i * m + j; idx.push(a, a + 1, a + m, a + 1, a + m + 1, a + m); }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2)); g.setIndex(idx); g.computeVertexNormals();
  return g;
}

// ---------------------------------------------------------------- sun

export function sunAngles(ms, lat, lon) {
  const d = ms / 864e5 - 10957.5, rad = Math.PI / 180;
  const g = (357.529 + 0.98560028 * d) * rad, q = 280.459 + 0.98564736 * d, l = (q + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * rad, e = 23.439 * rad;
  const ra = Math.atan2(Math.cos(e) * Math.sin(l), Math.cos(l)), dec = Math.asin(Math.sin(e) * Math.sin(l));
  const ha = ((280.46062 + 360.98564737 * d + lon) % 360) * rad - ra, p = lat * rad;
  const el = Math.asin(Math.sin(p) * Math.sin(dec) + Math.cos(p) * Math.cos(dec) * Math.cos(ha));
  return { el, az: Math.atan2(-Math.sin(ha), Math.tan(dec) * Math.cos(p) - Math.sin(p) * Math.cos(ha)) };
}

// light by sun height in degrees
const LIGHT = [
  { e: -16, top: "#0c1a34", hor: "#26395a", sun: "#b4caf5", i: 2.3, amb: 1.5, night: 1 },
  { e: -6, top: "#22406e", hor: "#a1788a", sun: "#b4caf5", i: 1.5, amb: 1.4, night: 0.5 },
  { e: 0, top: "#3c689f", hor: "#f0b184", sun: "#ff9a55", i: 1.7, amb: 1.35, night: 0 },
  { e: 9, top: "#4a86c2", hor: "#f0d6b4", sun: "#ffc98c", i: 3.6, amb: 1.25, night: 0 },
  { e: 26, top: "#3f83c8", hor: "#c9e0ee", sun: "#ffe4bd", i: 4.6, amb: 1.35, night: 0 },
  { e: 60, top: "#2f76c4", hor: "#bfdcf0", sun: "#fff3df", i: 4.7, amb: 1.35, night: 0 },
].map(k => ({ ...k, top: C(k.top), hor: C(k.hor), sun: C(k.sun) }));
function lightAt(deg) {
  let i = 0; while (i < LIGHT.length - 2 && deg > LIGHT[i + 1].e) i++;
  const a = LIGHT[i], b = LIGHT[i + 1], t = clamp((deg - a.e) / (b.e - a.e)), mix = k => a[k].clone().lerp(b[k], t);
  return { top: mix("top"), hor: mix("hor"), sun: mix("sun"), i: lerp(a.i, b.i, t), amb: lerp(a.amb, b.amb, t), night: lerp(a.night, b.night, t) };
}

const SKY_V = `varying vec3 vDir; void main(){ vDir = normalize(position); vec4 p = projectionMatrix * modelViewMatrix * vec4(position, 1.0); gl_Position = p.xyww; }`;
const SKY_F = `
varying vec3 vDir; uniform vec3 top, hor, sunCol, sunDir; uniform float cloud, night, time;
float h(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float n(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3.0-2.0*f); return mix(mix(h(i), h(i+vec2(1,0)), f.x), mix(h(i+vec2(0,1)), h(i+vec2(1,1)), f.x), f.y); }
float fb(vec2 p){ float s = 0.0, a = 0.5; for (int k = 0; k < 5; k++){ s += a*n(p); p = p*2.03 + 11.0; a *= 0.5; } return s; }
void main(){
  vec3 d = normalize(vDir); float y = max(d.y, 0.0);
  vec3 c = mix(hor, top, pow(smoothstep(0.0, 0.62, y), 0.62));
  float s = max(dot(d, sunDir), 0.0);
  c += sunCol * (pow(s, 6.0) * 0.16 + pow(s, 60.0) * 0.3) * (1.0 - night * 0.7);
  c += sunCol * smoothstep(0.99935, 0.9997, s) * mix(7.0, 1.6, night);
  if (d.y > 0.0) {
    vec2 q = d.xz / (d.y + 0.16) * 1.15 + time * 0.004;
    float f = fb(q), m = smoothstep(0.62 - cloud * 0.34, 0.9 - cloud * 0.22, f) * smoothstep(0.0, 0.16, d.y);
    vec3 lit = mix(hor, sunCol, 0.35) * mix(1.12, 0.5, cloud * 0.55) + 0.06;
    c = mix(c, lit * mix(1.0, 0.75, fb(q + sunDir.xz * 0.25)), m * 0.8 * mix(1.0, 0.45, night));
    vec2 g = d.xz / (d.y + 0.4) * 90.0; float st = step(0.9965, h(floor(g))) * smoothstep(0.32, 0.0, length(fract(g) - 0.5));
    c += st * night * 0.9 * (1.0 - m);
  }
  gl_FragColor = vec4(c, 1.0);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
}`;

// ---------------------------------------------------------------- scene

export class Field3D {
  constructor(el, { onSelect, onHover, onFrame }) {
    Object.assign(this, { el, onSelect, onHover, onFrame, mode: "natural", selected: null, hovered: null, rows: [], tweens: new Set(), pad: { l: 0, r: 0, t: 0, b: 0 }, active: true });
    const R = this.renderer = new THREE.WebGLRenderer({ canvas: el, antialias: true, powerPreference: "high-performance" });
    R.toneMapping = THREE.NeutralToneMapping; R.toneMappingExposure = 1.0;
    R.shadowMap.enabled = true; R.shadowMap.type = THREE.PCFShadowMap; R.shadowMap.autoUpdate = false;
    this.ratio = Math.min(devicePixelRatio || 1, 2);
    this.scene = new THREE.Scene(); this.scene.fog = new THREE.Fog(0xffffff, 95, 430);
    this.camera = new THREE.PerspectiveCamera(34, 1, 0.3, 900);
    this.controls = new THREE.OrbitControls(this.camera, el);
    Object.assign(this.controls, { enableDamping: true, dampingFactor: 0.07, minDistance: 3.2, maxDistance: 74, maxPolarAngle: 1.47, zoomToCursor: true, enablePan: true, screenSpacePanning: false });
    this.controls.addEventListener("start", () => { this.fly?.cancel(); this.fly = null; });
    this.u = { time: { value: 0 }, leaf: { value: 1 }, plant: { value: 1 }, fruit: { value: 1 }, wind: { value: reduced ? 0 : 1 }, grey: { value: 0 }, glow: { value: new THREE.Color(0) }, selZ: { value: 0 }, dim: { value: 0 } };
    this.sun = new THREE.DirectionalLight(0xffffff, 3); this.sun.castShadow = true; this.sun.shadow.mapSize.set(2048, 2048);
    Object.assign(this.sun.shadow.camera, { near: 10, far: 130 }); this.sun.shadow.bias = -0.0006; this.sun.shadow.normalBias = 0.035;
    this.scene.add(this.sun, this.sun.target);
    this.buildSky(); this.pmrem = new THREE.PMREMGenerator(R);
    this.soilTex = soilTexture(); this.leafTex = leafTextures();
    this.last = performance.now(); this.frameMs = []; this.ray = new THREE.Raycaster();
    this.bindPointer();
    new ResizeObserver(() => this.resize()).observe(el.parentElement); this.resize();
    R.setAnimationLoop(() => this.frame());
  }

  tween(ms, step, done) {
    if (reduced) ms = 1;
    const t = { cancel: () => this.tweens.delete(t), start: performance.now(), ms, step, done }; this.tweens.add(t); return t;
  }

  buildSky() {
    this.skyU = { top: { value: C("#3f83c8") }, hor: { value: C("#c9e0ee") }, sunCol: { value: C("#fff") }, sunDir: { value: new THREE.Vector3(0, 1, 0) }, cloud: { value: 0.25 }, night: { value: 0 }, time: { value: 0 } };
    const mat = new THREE.ShaderMaterial({ uniforms: this.skyU, vertexShader: SKY_V, fragmentShader: SKY_F, side: THREE.BackSide, depthWrite: false, depthTest: true });
    const dome = new THREE.Mesh(new THREE.SphereGeometry(400, 40, 24), mat); dome.renderOrder = -1; dome.frustumCulled = false; this.dome = dome; this.scene.add(dome);
    this.envScene = new THREE.Scene(); const d2 = new THREE.Mesh(new THREE.SphereGeometry(50, 32, 16), new THREE.ShaderMaterial({ uniforms: this.skyU, vertexShader: SKY_V.replace("gl_Position = p.xyww", "gl_Position = p"), fragmentShader: SKY_F.replace("#include <tonemapping_fragment>", "").replace("#include <colorspace_fragment>", ""), side: THREE.BackSide }));
    this.envScene.add(d2);
    this.envGround = new THREE.Mesh(new THREE.CircleGeometry(49, 24), new THREE.MeshBasicMaterial({ color: "#6d7a4a" })); this.envGround.rotation.x = -Math.PI / 2; this.envGround.position.y = -3; this.envScene.add(this.envGround);
  }

  // wind, folding leaves and the two view modes share one vertex patch
  patch(mat, { leaf = false, sway = 1, fruit = false, tree = false } = {}) {
    mat.customProgramCacheKey = () => `nisaba-${leaf}-${sway}-${fruit}-${tree}`; // three would otherwise share one program between them
    mat.onBeforeCompile = s => {
      Object.assign(s.uniforms, { uTime: this.u.time, uLeaf: this.u.leaf, uPlant: this.u.plant, uFruit: this.u.fruit, uWind: this.u.wind, uGrey: this.u.grey, uGlow: this.u.glow, uSelZ: this.u.selZ, uDim: this.u.dim });
      s.vertexShader = s.vertexShader.replace("#include <common>", `#include <common>\nuniform float uTime, uLeaf, uPlant, uFruit, uWind, uSelZ, uDim; varying float vDim;${leaf ? "\nattribute vec3 aPivot;" : ""}`)
        .replace("#include <begin_vertex>", `#include <begin_vertex>
          vDim = ${tree ? "0.0" : "uDim * step(0.4, abs(modelMatrix[3].z - uSelZ))"};
          ${leaf ? "transformed = mix(aPivot, transformed, uLeaf);" : ""}
          ${tree ? "" : fruit ? `float warm = 0.0;
#ifdef USE_INSTANCING_COLOR
warm = step(0.12, instanceColor.r - instanceColor.g);
#endif
transformed *= uFruit < 1.0 ? uFruit : mix(1.0 + (uFruit - 1.0) * 0.1, uFruit, warm);` : "transformed.y *= uPlant; transformed.xz *= mix(0.7, 1.0, uPlant);"}
          #ifdef USE_INSTANCING
            vec2 wp = instanceMatrix[3].xz; float wh = ${fruit ? "instanceMatrix[3].y" : "transformed.y"};
            float gust = sin(uTime * 1.1 + wp.x * 0.35 + wp.y * 0.2) + 0.5 * sin(uTime * 2.7 + wp.x * 1.3);
            transformed.x += gust * 0.018 * ${sway.toFixed(2)} * uWind * wh * wh; ${leaf ? "transformed.y += sin(uTime * 3.1 + wp.x * 5.0 + position.x * 9.0 + position.z * 7.0) * 0.008 * uWind;" : ""}
          #endif`);
      s.fragmentShader = s.fragmentShader.replace("#include <common>", "#include <common>\nuniform float uGrey; uniform vec3 uGlow; varying float vDim;")
        .replace("#include <color_fragment>", `#include <color_fragment>\n{ float g = dot(diffuseColor.rgb, vec3(0.3, 0.6, 0.1)); diffuseColor.rgb = mix(diffuseColor.rgb, vec3(g) * 1.3, ${tree ? "0.0" : "uGrey"}); diffuseColor.rgb = mix(diffuseColor.rgb, vec3(g * 0.55, g * 0.62, g * 0.55), vDim * 0.72); }`);
      if (leaf || tree) s.fragmentShader = s.fragmentShader.replace("#include <emissivemap_fragment>", "#include <emissivemap_fragment>\ntotalEmissiveRadiance += diffuseColor.rgb * uGlow;")
        .replace("#include <normal_fragment_begin>", THREE.ShaderChunk.normal_fragment_begin.replace("gl_FrontFacing ? 1.0 : - 1.0", "1.0"));
    };
    return mat;
  }

  build(twin) {
    if (this.world) this.scene.remove(this.world);
    const F = twin.field, L = F.row_length_m, n = F.rows, W = this.world = new THREE.Group(); this.L = L; this.n = n;
    this.lat = 22.6; this.lon = 88.32; this.depth = n * ROW_GAP; this.shape = `${n}|${L}|${F.plants_per_row}`;
    this.scene.add(W);
    this.buildGround(W, L, this.depth);
    this.buildScenery(W, L, this.depth);
    const bed = bedGeometry(L), geos = [plantGeometry(5), plantGeometry(23)], r = rng(77);
    const leafMat = this.patch(new THREE.MeshStandardMaterial({ map: this.leafTex.map, alphaMap: this.leafTex.alpha, alphaTest: 0.45, side: THREE.DoubleSide, roughness: 0.62, vertexColors: true, envMapIntensity: 0.75 }), { leaf: true });
    const leafDepth = this.patch(new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking, alphaMap: this.leafTex.alpha, alphaTest: 0.45, side: THREE.DoubleSide }), {});
    leafDepth.onBeforeCompile = s => { s.uniforms.uLeaf = this.u.leaf; s.uniforms.uPlant = this.u.plant;
      s.vertexShader = s.vertexShader.replace("#include <common>", "#include <common>\nuniform float uLeaf, uPlant; attribute vec3 aPivot;").replace("#include <begin_vertex>", "#include <begin_vertex>\ntransformed = mix(aPivot, transformed, uLeaf); transformed.y *= uPlant;"); };
    const stemMat = this.patch(new THREE.MeshStandardMaterial({ color: "#6b8a45", roughness: 0.8 }));
    const fruitGeo = new THREE.SphereGeometry(0.046, 9, 7); fruitGeo.scale(1.06, 0.92, 1.06);
    this.fruitMat = this.patch(new THREE.MeshStandardMaterial({ roughness: 0.24, envMapIntensity: 1.1 }), { fruit: true });
    this.hits = new THREE.Group(); this.rows = [];
    const perRow = Math.round(clamp(F.plants_per_row, 10, 140)), M = new THREE.Matrix4(), Q = new THREE.Quaternion(), P = new THREE.Vector3(), Sc = new THREE.Vector3(), up = new THREE.Vector3(0, 1, 0), tint = new THREE.Color();
    for (let k = 1; k <= n; k++) {
      const z = (k - (n + 1) / 2) * ROW_GAP, g = new THREE.Group(); g.position.z = z; W.add(g);
      const soil = new THREE.MeshStandardMaterial({ map: this.soilTex, bumpMap: this.soilTex, bumpScale: 2.2, roughness: 1, color: "#8a6443" });
      const mesh = new THREE.Mesh(bed, soil); mesh.receiveShadow = true; mesh.castShadow = true; g.add(mesh);
      const plants = Array.from({ length: perRow }, (_, i) => ({ x: ((i + 0.5) / perRow - 0.5) * (L - 0.8) + (r() - 0.5) * 0.08, z: (r() - 0.5) * 0.07, s: lerp(0.86, 1.14, r()), a: r() * 6.28 }));
      geos.forEach((geo, v) => {
        const mine = plants.filter((_, i) => i % 2 === v), leaf = new THREE.InstancedMesh(geo.leaf, leafMat, mine.length), stem = new THREE.InstancedMesh(geo.stem, stemMat, mine.length);
        mine.forEach((p, i) => {
          M.compose(P.set(p.x, BED_H * 0.86, p.z), Q.setFromAxisAngle(up, p.a < 3.14 ? p.a * 0.12 : Math.PI + p.a * 0.12), Sc.setScalar(p.s)); leaf.setMatrixAt(i, M); stem.setMatrixAt(i, M);
          leaf.setColorAt(i, tint.setHSL(0.27 + (r() - 0.5) * 0.035, 0.25 + r() * 0.2, 0.76 + r() * 0.18));
        });
        leaf.castShadow = leaf.receiveShadow = true; leaf.customDepthMaterial = leafDepth; stem.receiveShadow = true; g.add(leaf, stem);
      });
      // two fruits stand for a truss; lower trusses are older, so they ripen first
      const trusses = 6, spots = [];
      plants.forEach(p => { for (let t = 0; t < trusses; t++) { const a = (t % 2 ? 1 : -1) * Math.PI / 2 + (r() - 0.5) * 1.5; for (let q = 0; q < 2; q++) spots.push({ x: p.x + Math.cos(a) * 0.15 + (q - 0.5) * 0.075, y: BED_H + 0.17 + t * 0.145 * p.s - q * 0.055, z: p.z + Math.sin(a) * lerp(0.17, 0.25, r()), s: lerp(0.8, 1.18, r()), key: t / trusses + r() * 0.42 }); } });
      spots.sort((a, b) => a.key - b.key);
      const fruit = new THREE.InstancedMesh(fruitGeo, this.fruitMat, spots.length);
      spots.forEach((s, i) => fruit.setMatrixAt(i, M.compose(P.set(s.x, s.y, s.z), Q.identity(), Sc.setScalar(s.s)))); fruit.receiveShadow = true; g.add(fruit);
      const hit = new THREE.Mesh(new THREE.BoxGeometry(L + 1.6, 1.5, ROW_GAP * 0.98)); hit.position.set(0, 0.7, z); hit.userData.row = k; hit.updateMatrixWorld(); this.hits.add(hit);
      this.rows.push({ k, z, group: g, soil, fruit, count: spots.length, moist: null });
    }
    this.buildProps(W, L, n); this.buildMarkers(W, L); this.buildFx(W);
    const D = Math.max(L, this.depth) / 2 + 4; Object.assign(this.sun.shadow.camera, { left: -D, right: D, top: D * 0.78, bottom: -D * 0.78 }); this.sun.shadow.camera.updateProjectionMatrix();
    this.home(true);
  }

  buildGround(W, L, D) {
    const hx = L / 2 + 2.6, hz = D / 2 + 1.6;
    const grass = [C("#7d9a3c"), C("#a3b256"), C("#5f8334")], earth = [C("#a5835a"), C("#8b6b47")], patch = [C("#8a9a45"), C("#c2ab5a"), C("#56752f"), C("#9a8a52"), C("#6f8f3d")], c = new THREE.Color(), e = new THREE.Color();
    const colour = (x, z) => {
      const a = fbm(x * 0.06, z * 0.06), b = fbm(x * 0.5 + 40, z * 0.5);
      c.copy(grass[0]).lerp(grass[1], smooth(0.3, 0.75, a)).lerp(grass[2], smooth(0.5, 0.85, b) * 0.65);
      const far = smooth(46, 62, Math.max(Math.abs(x) * 0.9, Math.abs(z) * 1.35)); // neighbouring plots
      if (far > 0) { const gx = Math.floor((x + z * 0.18) / 37), gz = Math.floor((z - x * 0.12) / 29), v = hash(gx, gz); if (v > 0.28) c.lerp(patch[Math.floor(v * 97) % 5], far * 0.72); }
      const q = Math.max(Math.abs(x) - hx, Math.abs(z) - hz) + (b - 0.5) * 2.4, road = Math.abs(z - hz - 3.4 - (fbm(x * 0.05, 3) - 0.5) * 1.6), bare = Math.max(1 - smooth(-0.5, 1.1, q), (1 - smooth(0.9, 1.7, road + (b - 0.5) * 0.8)) * 0.85);
      return c.lerp(e.copy(earth[0]).lerp(earth[1], b), bare);
    };
    const height = (x, z) => { const d = Math.hypot(x * 0.8, z); return smooth(48, 210, d) * (fbm(x * 0.011 + 5, z * 0.011) * 26 - 5) + (d < 60 ? (fbm(x * 0.4, z * 0.4, 2) - 0.5) * 0.09 : 0); };
    this.groundAt = height;
    const plane = (w, h, sx, sz, drop) => {
      const g = new THREE.PlaneGeometry(w, h, sx, sz); g.rotateX(-Math.PI / 2); const p = g.attributes.position, col = new Float32Array(p.count * 3);
      for (let i = 0; i < p.count; i++) { const x = p.getX(i), z = p.getZ(i), inner = Math.abs(x) < 40 && Math.abs(z) < 28; p.setY(i, height(x, z) - (drop && inner ? 0.5 : 0)); const k = colour(x, z); col.set([k.r, k.g, k.b], i * 3); }
      g.setAttribute("color", new THREE.BufferAttribute(col, 3)); g.computeVertexNormals(); return g;
    };
    const tex = this.soilTex.clone(); tex.repeat.set(34, 24);
    const near = new THREE.Mesh(plane(84, 60, 280, 200), new THREE.MeshStandardMaterial({ vertexColors: true, map: tex, roughness: 1 })); near.receiveShadow = true;
    const tex2 = this.soilTex.clone(); tex2.repeat.set(120, 120);
    const far = new THREE.Mesh(plane(760, 760, 190, 190, true), new THREE.MeshStandardMaterial({ vertexColors: true, map: tex2, roughness: 1 }));
    W.add(near, far);
    // grass
    const blade = new THREE.BufferGeometry(), bp = [], bc = [], r = rng(9);
    for (let i = 0; i < 9; i++) { const a = r() * 6.28, x = (r() - 0.5) * 0.3, z = (r() - 0.5) * 0.3, h = 0.13 + r() * 0.2, w = 0.013, lx = (r() - 0.5) * 0.15, lz = (r() - 0.5) * 0.15; bp.push(x - Math.cos(a) * w, 0, z - Math.sin(a) * w, x + Math.cos(a) * w, 0, z + Math.sin(a) * w, x + lx, h, z + lz); bc.push(0.7, 0.72, 0.55, 0.7, 0.72, 0.55, 1.3, 1.3, 0.95); }
    blade.setAttribute("position", new THREE.Float32BufferAttribute(bp, 3)); blade.setAttribute("color", new THREE.Float32BufferAttribute(bc, 3)); blade.setAttribute("normal", new THREE.Float32BufferAttribute(bp.map((_, i) => i % 3 === 1 ? 1 : 0), 3));
    const N = 15000, mesh = new THREE.InstancedMesh(blade, new THREE.MeshStandardMaterial({ vertexColors: true, side: THREE.DoubleSide, roughness: 0.9 }), N), M = new THREE.Matrix4(), k = new THREE.Color(); let m = 0;
    this.patch(mesh.material, { sway: 9 });
    while (m < N) { const x = (r() - 0.5) * 82, z = (r() - 0.5) * 58, q = Math.max(Math.abs(x) - hx, Math.abs(z) - hz), road = Math.abs(z - hz - 3.4); if (q < 0.5 + r() * 0.8 || (road < 1.5 && r() < 0.93) || fbm(x * 0.2, z * 0.2) < 0.28) continue;
      const s = 0.7 + r() * 0.9; M.makeRotationY(r() * 6.28).scale(new THREE.Vector3(s, s, s)).setPosition(x, height(x, z), z); mesh.setMatrixAt(m, M); mesh.setColorAt(m, k.copy(colour(x, z)).multiplyScalar(1.35)); m++; }
    mesh.receiveShadow = true; W.add(mesh); this.grass = mesh;
  }

  buildScenery(W, L, D) {
    const std = (color, o = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.9, ...o }), add = (g, m, x, y, z, ry = 0, parent = W) => { const o = new THREE.Mesh(g, m); o.position.set(x, y, z); o.rotation.y = ry; o.castShadow = o.receiveShadow = true; parent.add(o); return o; };
    // barn and tank past the far end of the rows
    const bx = L / 2 + 15, bz = -D / 2 + 1, barn = new THREE.Group(); barn.position.set(bx, 0, bz); barn.rotation.y = -Math.PI / 2 + 0.42; W.add(barn);
    const gable = new THREE.Shape([[-3.4, 0], [3.4, 0], [3.4, 3], [0, 5], [-3.4, 3]].map(p => new THREE.Vector2(...p)));
    const body = new THREE.ExtrudeGeometry(gable, { depth: 9, bevelEnabled: false }); body.rotateY(Math.PI / 2); add(body, std("#efe9dc"), -4.5, 0, 0, 0, barn);
    for (const s of [-1, 1]) { const roof = add(new THREE.BoxGeometry(9.9, 0.14, 4.25), std("#a5604a", { roughness: 0.75 }), 0, 4.06, s * 1.8, 0, barn); roof.rotation.x = s * 0.53; }
    this.glow = std("#39423c", { emissive: "#ffb75e", emissiveIntensity: 0 });
    add(new THREE.BoxGeometry(2.2, 2.4, 0.1), std("#7b5a3b"), 0, 1.2, 3.42, 0, barn); for (const x of [-2.9, 2.9]) add(new THREE.BoxGeometry(0.95, 0.95, 0.1), this.glow, x, 1.8, 3.42, 0, barn);
    const tank = add(new THREE.CylinderGeometry(1.4, 1.4, 2.5, 28), std("#7fa3b5", { roughness: 0.45 }), L / 2 + 6.5, 1.25, bz + 1); add(new THREE.ConeGeometry(1.46, 0.45, 28), std("#6b8fa1", { roughness: 0.45 }), 0, 1.47, 0, 0, tank);
    // tree crowns: leaf cards on a lumpy ball, lit as one round volume
    const crown = seed => {
      const r = rng(seed), pos = [], nor = [], uv = [], col = [], idx = [], v = new THREE.Vector3(), t = new THREE.Vector3(), b = new THREE.Vector3();
      for (let i = 0; i < 150; i++) {
        const y = 1 - 1.75 * (i + 0.5) / 150, a = i * 2.39996, q = Math.sqrt(Math.max(0, 1 - y * y)); v.set(Math.cos(a) * q, y, Math.sin(a) * q);
        const rad = 0.72 + 0.5 * fbm(v.x * 2 + seed, v.y * 2 + v.z * 2, 2), s = 0.3 + r() * 0.2; t.set(r() - 0.5, r() - 0.5, r() - 0.5).cross(v).normalize(); b.copy(v).cross(t).addScaledVector(v, (r() - 0.3) * 0.9).normalize();
        const o = pos.length / 3, sh = lerp(0.42, 1.2, clamp((v.y + 0.9) / 1.8)) * lerp(0.85, 1.1, r());
        for (const [x, z, U, V] of [[-1, -1, 0, 0], [1, -1, 1, 0], [1, 1, 1, 1], [-1, 1, 0, 1]]) { pos.push(v.x * rad + (t.x * x + b.x * z) * s, v.y * rad * 0.92 + (t.y * x + b.y * z) * s, v.z * rad + (t.z * x + b.z * z) * s); nor.push(v.x, v.y * 0.8 + 0.25, v.z); uv.push(U, V); col.push(sh, sh, sh * 0.9); }
        idx.push(o, o + 1, o + 2, o, o + 2, o + 3);
      }
      const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute("normal", new THREE.Float32BufferAttribute(nor, 3)); g.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2)); g.setAttribute("color", new THREE.Float32BufferAttribute(col, 3)); g.setIndex(idx); return g;
    };
    const r = rng(31), spots = [], ok = (x, z) => Math.hypot(x - bx, z - bz) > 9 && !(Math.abs(x) < L / 2 + 8 && Math.abs(z) < D / 2 + 9);
    let guard = 0;
    while (spots.length < 150 && guard++ < 6000) {
      const kind = spots.length < 34 ? 0 : spots.length < 60 ? 1 : 2; let x, z;
      if (kind === 0) { x = L / 2 + 22 + r() * 16; z = (r() - 0.5) * 120; } else if (kind === 1) { x = (r() - 0.5) * 110; z = (r() < 0.62 ? -1 : 1) * (D / 2 + 20 + r() * 14); } else { x = 60 + r() * 190; z = (r() - 0.5) * 300; }
      if (x < -10 && Math.abs(z) < 34) continue; if (ok(x, z)) spots.push({ x, z, s: lerp(1.5, 2.9, r()) });
    }
    const leafy = this.patch(std("#ffffff", { vertexColors: true, map: this.leafTex.map, alphaMap: this.leafTex.alpha, alphaTest: 0.4, side: THREE.DoubleSide, envMapIntensity: 0.7 }), { sway: 0, tree: true }), trunkMat = std("#6d543a"), M = new THREE.Matrix4(), Q = new THREE.Quaternion(), tint = new THREE.Color();
    [crown(1), crown(8)].forEach((g, v) => { const mine = spots.filter((_, i) => i % 2 === v), a = new THREE.InstancedMesh(g, leafy, mine.length * 3), t = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.09, 0.16, 1, 6), trunkMat, mine.length);
      mine.forEach((p, i) => { const y = this.groundAt(p.x, p.z), h = p.s; t.setMatrixAt(i, M.compose(new THREE.Vector3(p.x, y + h * 0.5, p.z), Q.identity(), new THREE.Vector3(h * 0.6, h * 1.1, h * 0.6)));
        for (let j = 0; j < 3; j++) { const o = j * 2.1 + r(); a.setMatrixAt(i * 3 + j, M.compose(new THREE.Vector3(p.x + Math.cos(o) * h * 0.42, y + h * (1.3 + j * 0.3), p.z + Math.sin(o) * h * 0.42), Q.setFromEuler(new THREE.Euler(0, r() * 6, 0)), new THREE.Vector3(1, 0.95, 1).multiplyScalar(h * lerp(0.95, 0.68, j / 2)))); a.setColorAt(i * 3 + j, tint.setHSL(0.22 + r() * 0.07, 0.3 + r() * 0.2, 0.62 + r() * 0.25)); } });
      W.add(a, t); });
  }

  buildProps(W, L, n) {
    const wood = new THREE.MeshStandardMaterial({ color: "#9a7a55", roughness: 0.9 }), wire = new THREE.LineBasicMaterial({ color: "#d9d6c8", transparent: true, opacity: 0.28 }), hose = new THREE.MeshStandardMaterial({ color: "#23272a", roughness: 0.6 });
    const per = 7, posts = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.03, 0.035, 1.75, 6), wood, per * n), M = new THREE.Matrix4(), lines = [], hoseGeo = new THREE.CylinderGeometry(0.013, 0.013, L, 5); hoseGeo.rotateZ(Math.PI / 2);
    for (const row of this.rows) {
      for (let i = 0; i < per; i++) posts.setMatrixAt((row.k - 1) * per + i, M.makeTranslation((i / (per - 1) - 0.5) * (L - 0.2), 0.85, row.z));
      for (const y of [1.62]) lines.push(-L / 2 + 0.1, y, row.z, L / 2 - 0.1, y, row.z);
      const h = new THREE.Mesh(hoseGeo, hose); h.position.set(0, BED_H + 0.02, row.z + 0.12); W.add(h);
      // numbered sign at the west end
      const tex = new THREE.CanvasTexture(canvas(128, 96, g => { g.fillStyle = "#f7f7f1"; g.fillRect(0, 0, 128, 96); g.fillStyle = "#1d2a1f"; g.font = "700 74px Bricolage, sans-serif"; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(row.k, 64, 53); })); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 8;
      const sign = new THREE.Group(); sign.position.set(-L / 2 - 0.75, 0, row.z); sign.rotation.y = -0.62;
      const stake = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.8, 0.03), wood); stake.position.y = 0.4; const plate = new THREE.Mesh(new THREE.BoxGeometry(0.62, 0.46, 0.03), [wood, wood, wood, wood, new THREE.MeshStandardMaterial({ map: tex, roughness: 0.7 }), wood]); plate.position.y = 0.86; plate.castShadow = stake.castShadow = true; sign.add(stake, plate); W.add(sign);
    }
    posts.castShadow = true; W.add(posts, new THREE.LineSegments(new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute(lines, 3)), wire));
    // main water line along the east end
    const main = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.035, n * ROW_GAP + 6, 8), hose); main.rotation.x = Math.PI / 2; main.position.set(L / 2 + 0.5, 0.05, -3); W.add(main);
    // the one soil probe, with its solar panel
    const mast = new THREE.Group(), metal = new THREE.MeshStandardMaterial({ color: "#cfd4d6", metalness: 0.6, roughness: 0.35 }); mast.position.set(L * 0.17, 0, (n % 2 ? ROW_GAP / 2 : 0)); this.mast = mast;
    const add = (g, m, y, z = 0) => { const o = new THREE.Mesh(g, m); o.position.set(0, y, z); o.castShadow = true; mast.add(o); return o; };
    add(new THREE.CylinderGeometry(0.03, 0.03, 2.5, 8), metal, 1.25); add(new THREE.BoxGeometry(0.26, 0.34, 0.15), new THREE.MeshStandardMaterial({ color: "#f3f4f0", roughness: 0.5 }), 1.55, 0.1);
    const panel = add(new THREE.BoxGeometry(0.72, 0.03, 0.46), new THREE.MeshStandardMaterial({ color: "#16305a", metalness: 0.4, roughness: 0.2 }), 2.45, 0.08); panel.rotation.x = 0.55;
    this.led = add(new THREE.SphereGeometry(0.03, 10, 8), new THREE.MeshBasicMaterial({ color: "#46e08a" }), 1.64, 0.19); W.add(mast);
  }

  buildMarkers(W, L) {
    const frame = (t, o) => { const a = L / 2 + 0.5, b = ROW_GAP * 0.47, s = new THREE.Shape(), h = new THREE.Path(), rr = (p, x, z, r) => { p.moveTo(-x + r, -z); p.lineTo(x - r, -z); p.absarc(x - r, -z + r, r, -Math.PI / 2, 0); p.lineTo(x, z - r); p.absarc(x - r, z - r, r, 0, Math.PI / 2); p.lineTo(-x + r, z); p.absarc(-x + r, z - r, r, Math.PI / 2, Math.PI); p.lineTo(-x, -z + r); p.absarc(-x + r, -z + r, r, Math.PI, Math.PI * 1.5); };
      rr(s, a, b, 0.3); rr(h, a - t, b - t, 0.24); s.holes.push(h); const g = new THREE.ShapeGeometry(s, 8); g.rotateX(-Math.PI / 2);
      const m = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ color: "#ffffff", transparent: true, opacity: 0, depthWrite: false, toneMapped: false })); m.position.y = 0.07; m.userData.max = o; m.renderOrder = 3; W.add(m); return m; };
    this.selMark = frame(0.055, 1); this.hovMark = frame(0.05, 0.75);
  }

  buildFx(W) {
    const N = 900, p = new Float32Array(N * 3), g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.BufferAttribute(p, 3));
    this.drops = new THREE.Points(g, new THREE.PointsMaterial({ color: "#9fd4ff", size: 0.05, transparent: true, opacity: 0, depthWrite: false })); this.drops.frustumCulled = false; this.dropSeed = Array.from({ length: N }, () => [Math.random(), Math.random(), Math.random() - 0.5]); W.add(this.drops);
    const R = 2600, q = new Float32Array(R * 6), rg = new THREE.BufferGeometry(); this.rainSeed = Array.from({ length: R }, () => [(Math.random() - 0.5) * 80, Math.random() * 24, (Math.random() - 0.5) * 60]);
    rg.setAttribute("position", new THREE.BufferAttribute(q, 3)); this.rain = new THREE.LineSegments(rg, new THREE.LineBasicMaterial({ color: "#c5d6e4", transparent: true, opacity: 0.42 })); this.rain.visible = false; this.rain.frustumCulled = false; W.add(this.rain);
  }

  // ---------------------------------------------------------------- data in

  setTwin(twin) {
    const key = `${twin.field.rows}|${twin.field.row_length_m}|${twin.field.plants_per_row}`;
    if (this.shape !== key) this.build(twin);
    this.twin = twin; this.thr = twin.moisture.review_threshold_pct ?? 10;
    const ripe = C("#cf2413"), half = C("#ee8a2c"), green = C("#8fb04a"), c = new THREE.Color(), r = rng(3);
    for (const row of this.rows) {
      const f = twin.rows[row.k - 1].fruit, t = f.total || 1, a = Math.round(row.count * f.ripe / t), b = a + Math.round(row.count * f.half_ripe / t);
      for (let i = 0; i < row.count; i++) row.fruit.setColorAt(i, c.copy(i < a ? ripe : i < b ? half : green).offsetHSL((r() - 0.5) * 0.02, 0, (r() - 0.5) * 0.05));
      row.fruit.count = f.total ? row.count : 0; row.fruit.instanceColor.needsUpdate = true;
    }
  }

  // moisture per row (percent), for now or a forecast hour
  setMoisture(values, animate = 0) {
    this.values = values;
    for (const row of this.rows) {
      const m = values[row.k - 1], to = this.soilLook(m), from = { c: row.soil.color.clone(), e: row.soil.emissive.clone(), r: row.soil.roughness };
      row.tw?.cancel();
      if (!animate) { row.soil.color.copy(to.c); row.soil.emissive.copy(to.e); row.soil.roughness = to.r; continue; }
      row.tw = this.tween(animate, t => { row.soil.color.lerpColors(from.c, to.c, t); row.soil.emissive.lerpColors(from.e, to.e, t); row.soil.roughness = lerp(from.r, to.r, t); });
    }
  }

  static moistureColour(m, thr) {
    if (m == null) return C("#b9bdb6");
    if (m < thr) return C("#e2601b");
    return C("#cfe4f4").lerp(C("#0b4f9c"), Math.pow(clamp((m - thr) / 6), 0.8));
  }

  soilLook(m) {
    const t = m == null ? 0.4 : clamp((m - this.thr + 0.6) / 5.2);
    if (this.mode === "moisture") { const c = Field3D.moistureColour(m, this.thr); return { c: c.clone().multiplyScalar(0.42), e: c.clone().multiplyScalar(0.42), r: 1 }; }
    return { c: C("#d3a877").lerp(C("#553722"), Math.pow(t, 0.75)), e: C("#000000"), r: lerp(1, 0.62, t) };
  }

  setMode(mode) {
    if (mode === this.mode) return; this.mode = mode;
    const to = { natural: [1, 1, 1, 0], moisture: [0.55, 0.2, 0, 0.6], harvest: [0.32, 1, 3, 0.2] }[mode], u = this.u, from = [u.leaf.value, u.plant.value, u.fruit.value, u.grey.value];
    this.modeTw?.cancel();
    this.modeTw = this.tween(900, t => { u.leaf.value = lerp(from[0], to[0], t); u.plant.value = lerp(from[1], to[1], t); u.fruit.value = lerp(from[2], to[2], t); u.grey.value = lerp(from[3], to[3], t); this.shadow = true; });
    this.setMoisture(this.values, 900);
  }

  // field time in ms, rain in mm/h
  setTime(ms, rain = 0) {
    const { el, az } = sunAngles(ms, this.lat ?? 22.6, this.lon ?? 88.32), deg = el * 57.2958, L = lightAt(deg), cloud = rain > 0.1 ? 0.95 : 0.22;
    const day = deg > -4, e = day ? Math.max(el, 0.1) : 0.75, a = day ? az : az + 2.2, dir = new THREE.Vector3(Math.cos(e) * Math.sin(a), Math.sin(e), -Math.cos(e) * Math.cos(a));
    this.sun.position.copy(dir).multiplyScalar(62); this.sun.color.copy(L.sun); this.sun.intensity = L.i * (rain > 0.1 ? 0.35 : 1);
    const s = this.skyU; s.top.value.copy(L.top); s.hor.value.copy(L.hor); if (rain > 0.1) { s.top.value.lerp(C("#7c8b98"), 0.75 * (1 - L.night)); s.hor.value.lerp(C("#b9c2c8"), 0.75 * (1 - L.night)); }
    s.sunCol.value.copy(L.sun); s.sunDir.value.copy(day ? new THREE.Vector3(Math.cos(el) * Math.sin(az), Math.sin(el), -Math.cos(el) * Math.cos(az)) : dir); s.cloud.value = cloud; s.night.value = L.night;
    this.scene.fog.color.copy(s.hor.value).lerp(s.top.value, 0.12); this.envGround.material.color.copy(C("#6d7a4a")).multiplyScalar(lerp(1, 0.3, L.night));
    this.u.glow.value.copy(L.sun).multiplyScalar(this.sun.intensity * 0.085); this.scene.environmentIntensity = L.amb * lerp(1, 2.6, L.night); this.glowTo = clamp(1 - deg / 6) * 2.2; if (this.glow) this.glow.emissiveIntensity = this.glowTo;
    if (this.rain) this.rain.visible = rain > 0.1; this.shadow = true; this.envDirty = true;
  }

  water(k) {
    const row = this.rows[k - 1]; if (!row) return; const pos = this.drops.geometry.attributes.position, L = this.L;
    this.tween(reduced ? 1 : 3600, (_, raw) => { this.dropSeed.forEach(([a, b, c], i) => { const t = (raw * 6 + b) % 1, dir = c < 0 ? -1 : 1; pos.setXYZ(i, (a - 0.5) * L, BED_H + 0.08 + 1.5 * t - 2 * t * t, row.z + 0.12 + dir * t * (0.12 + Math.abs(c) * 0.5)); }); pos.needsUpdate = true; this.drops.material.opacity = Math.sin(Math.PI * raw) * 0.95; }, () => { this.drops.material.opacity = 0; });
  }

  // ---------------------------------------------------------------- camera and picking

  // panels cover part of the canvas; the scene glides to the middle of what is left
  setPadding(p) {
    const from = { ...this.pad }, to = { ...this.pad, ...p }; if (Object.keys(to).every(k => to[k] === from[k])) return; this.padTw?.cancel();
    if (!this.world) { this.pad = to; return this.resize(); } this.padFree = to;
    this.padTw = this.tween(900, t => { for (const k in to) this.pad[k] = lerp(from[k], to[k], t); this.offset(); });
  }
  offset() { const { l, r, t, b } = this.pad, { w, h } = this; this.camera.aspect = w / h; this.camera.setViewOffset(w, h, -(l - r) / 2, -(t - b) / 2, w, h); this.camera.updateProjectionMatrix(); }
  free() { const p = this.padFree ?? this.pad; return Math.max(0.35, (this.w - p.l - p.r) / this.h); }
  resize() {
    const b = this.el.parentElement.getBoundingClientRect(), w = Math.max(1, b.width), h = Math.max(1, b.height); this.w = w; this.h = h;
    this.renderer.setPixelRatio(this.ratio); this.renderer.setSize(w, h, false); this.offset();
  }

  flyTo(pos, target, ms = 1500) {
    const p0 = this.camera.position.clone(), t0 = this.controls.target.clone(); this.fly?.cancel();
    this.fly = this.tween(ms, t => { this.camera.position.lerpVectors(p0, pos, t); this.controls.target.lerpVectors(t0, target, t); }, () => { this.fly = null; });
  }
  home(first = false) {
    const free = this.free(), k = clamp((free < 1.2 ? 1.55 : 1.25) / free, 1.03, 2.6) * this.L / 40;
    const pos = new THREE.Vector3(-41, 10, 9).multiplyScalar(k), target = new THREE.Vector3(-3, 0.6, -1.4);
    if (first) { this.camera.position.set(-26 * k, 2.2 * k, 3.4 * k); this.controls.target.set(-6, 1.2, 1); this.flyTo(pos, target, 2600); } else this.flyTo(pos, target);
  }
  focus(k) {
    const row = this.rows[k - 1]; if (!row) return; const free = this.free(), s = clamp(1.3 / free, 1, 2.2);
    this.flyTo(new THREE.Vector3(-this.L / 2 - 7.4 * s, 4.1 * s, row.z + 2.9 * s), new THREE.Vector3(-this.L / 2 + 5, 0.1, row.z - 0.1));
  }

  select(k, move = true) {
    this.selected = k; const row = this.rows[(k ?? 0) - 1], m = this.selMark; if (!m) return;
    if (row) m.position.z = row.z; this.selTw?.cancel(); const o0 = m.material.opacity, o1 = row ? 1 : 0; const d0 = this.u.dim.value; if (row) this.u.selZ.value = row.z;
    this.selTw = this.tween(500, t => { m.material.opacity = lerp(o0, o1, t); this.u.dim.value = lerp(d0, o1, t); });
    if (move) row ? this.focus(k) : this.home();
  }
  hover(k) { if (k === this.hovered) return; this.hovered = k; const row = this.rows[(k ?? 0) - 1]; this.hovMark.material.opacity = row && k !== this.selected ? 0.75 : 0; if (row) this.hovMark.position.z = row.z; this.el.style.cursor = k ? "pointer" : "grab"; this.onHover?.(k); }

  pick(e) {
    const b = this.el.getBoundingClientRect(), v = new THREE.Vector2((e.clientX - b.left) / b.width * 2 - 1, 1 - (e.clientY - b.top) / b.height * 2);
    this.ray.setFromCamera(v, this.camera); return this.hits ? this.ray.intersectObjects(this.hits.children)[0]?.object.userData.row ?? null : null;
  }
  bindPointer() {
    let down = null; const el = this.el;
    el.addEventListener("pointerdown", e => { down = [e.clientX, e.clientY]; });
    el.addEventListener("pointermove", e => { if (!e.buttons && e.pointerType === "mouse") this.hover(this.pick(e)); });
    el.addEventListener("pointerleave", () => this.hover(null));
    el.addEventListener("pointerup", e => { if (down && Math.hypot(e.clientX - down[0], e.clientY - down[1]) < 6) { const k = this.pick(e); if (k) this.onSelect?.(k); } down = null; });
  }

  // screen position of a point above a row (x: -1 west end .. 1 east end)
  project(k, x = 0, y = 1.9) { const row = this.rows[k - 1]; return row ? this.screen(new THREE.Vector3(x * this.L / 2, y, row.z)) : null; }
  projectMast() { return this.mast ? this.screen(this.mast.position.clone().setY(2.75)) : null; }
  screen(v) { v.project(this.camera); return { x: (v.x + 1) / 2 * this.w, y: (1 - v.y) / 2 * this.h, ok: v.z < 1 }; }

  frame() {
    if (!this.active || document.hidden || !this.world) return;
    const now = performance.now(), dt = Math.min(0.1, (now - this.last) / 1000); this.last = now;
    for (const t of [...this.tweens]) { const raw = clamp((now - t.start) / t.ms); t.step(ease(raw), raw); if (raw >= 1) { this.tweens.delete(t); t.done?.(); } }
    this.u.time.value += dt; this.skyU.time.value = reduced ? 0 : this.u.time.value; this.controls.update(); this.camera.position.y = Math.max(this.camera.position.y, 0.6); this.dome.position.copy(this.camera.position);
    if (this.led) this.led.visible = reduced || (now % 2000) < 1500;
    if (this.rain?.visible) { const p = this.rain.geometry.attributes.position; this.rainSeed.forEach(([x, y, z], i) => { const yy = 24 - ((this.u.time.value * 15 + y) % 24); p.setXYZ(i * 2, x, yy, z); p.setXYZ(i * 2 + 1, x + 0.05, yy + 0.6, z); }); p.needsUpdate = true; }
    if (this.envDirty && now - (this.envAt || 0) > 160) { this.envAt = now; this.envDirty = false; const rt = this.pmrem.fromScene(this.envScene, 0, 0.1, 100); this.scene.environment = rt.texture; this.envRt?.dispose(); this.envRt = rt; }
    if (this.shadow) { this.renderer.shadowMap.needsUpdate = true; this.shadow = false; }
    this.renderer.render(this.scene, this.camera); this.onFrame?.();
    // keep it smooth on weaker machines: lower the resolution, then drop the grass
    this.frameMs.push(dt * 1000);
    if (this.frameMs.length === 60) { const mid = this.frameMs.sort((a, b) => a - b)[30]; this.frameMs = []; this.medianMs = mid; if (mid > 30 && this.ratio > 0.8) { this.ratio = Math.max(0.75, this.ratio * 0.75); this.resize(); } else if (mid > 45 && this.grass) this.grass.visible = false; }
  }
}
