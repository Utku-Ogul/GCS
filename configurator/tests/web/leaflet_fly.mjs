// Test doubles for the flight and configurator pages: Leaflet, canvas, dialogs, the server and the clock.
// Own copy (not shared with the plan/geo tests). Node's timers are faked; `advance()` moves timers, Date and performance.now together.
import { mock } from "node:test";
import { loadPage, reply } from "./helpers.mjs";

const immediate = setImmediate;
/** Lets every already resolved promise chain finish. */
export const flush = async (n = 4) => { for (let i = 0; i < n; i++) await new Promise((r) => immediate(r)); };

export const T0 = Date.UTC(2026, 0, 15, 12, 0, 0);
export const clock = { now: 0 };
export async function advance(ms, step = 50) {
  for (let left = ms; left > 0; left -= step) {
    const d = Math.min(step, left);
    clock.now += d; mock.timers.tick(d);
    await flush(2);
  }
  await flush();
}

export function deferred() {
  let resolve, reject;
  const promise = new Promise((a, b) => { resolve = a; reject = b; });
  return { promise, resolve, reject };
}

// ---------------------------------------------------------------- server
/** An answer that is not 200: route: () => refuse(409, "text"). */
export const refuse = (status, detail) => reply({ detail }, { status, statusText: "error" });
export const need = (msg) => refuse(409, { msg, need_confirm: true });
/** A server that never answers; the request ends with its own timeout. */
export const HANG = Symbol("hang");
export const DOWN = () => { throw new TypeError("fetch failed"); };

export class Server {
  constructor(routes = {}) { this.routes = routes; this.calls = []; }
  fetch = async (url, opts = {}) => {
    const method = opts.method || "GET", body = opts.body === undefined ? undefined : JSON.parse(opts.body);
    const call = { method, path: url, body, headers: opts.headers };
    this.calls.push(call);
    const key = `${method} ${url}`;
    let r = key in this.routes ? this.routes[key] : method === "GET" ? {} : { ok: true };
    if (typeof r === "function") r = await r(body, call);
    if (r === HANG) return new Promise((_, rej) => opts.signal.addEventListener("abort", () => rej(opts.signal.reason)));
    return r && typeof r.json === "function" ? r : reply(r);
  };
  /** Requests that could change something; `path` filters. */
  sent(path) { return this.calls.filter((c) => c.method !== "GET" && c.path !== "/api/operator/take" && (!path || c.path === path)); }
  gets(path) { return this.calls.filter((c) => c.method === "GET" && c.path === path); }
  /** [method, path, body] of everything sent, for exact comparison. */
  get log() { return this.sent().map((c) => [c.method, c.path, c.body]); }
  clear() { this.calls.length = 0; }
}

// ---------------------------------------------------------------- canvas
class Ctx {
  constructor() { this.reset(); }
  reset() { this.texts = []; this.moves = []; this.lines = []; this.rotations = []; this.fills = []; this.rects = []; }
  clearRect() { this.reset(); }
  fillText(text, x, y) { this.texts.push({ text: String(text), x, y, color: this.fillStyle }); }
  measureText(t) { return { width: 8 * String(t).length }; }
  moveTo(x, y) { this.moves.push([x, y, this.fillStyle]); }
  lineTo(x, y) { this.lines.push([x, y]); }
  rotate(a) { this.rotations.push(a); }
  fillRect(...r) { this.rects.push([...r, this.fillStyle]); }
  fill() { this.fills.push(this.fillStyle); }
}
for (const m of ["setTransform", "save", "restore", "translate", "beginPath", "closePath", "stroke", "arc", "rect", "clip", "strokeRect", "setLineDash"]) Ctx.prototype[m] = () => {};

// ---------------------------------------------------------------- Leaflet
export const ll = (p) => (Array.isArray(p) ? { lat: p[0], lng: p[1] } : p);
function events(o) {
  o.handlers = {};
  o.on = (n, f) => { (o.handlers[n] ||= []).push(f); return o; };
  o.off = (n, f) => { o.handlers[n] = (o.handlers[n] || []).filter((x) => x !== f); return o; };
  o.fire = (n, e = {}) => { for (const f of [...(o.handlers[n] || [])]) f({ target: o, ...e }); return o; };
  return o;
}
export function leaflet(window) {
  const layers = [];
  const layer = (type, pos, opts = {}) => {
    const o = events({ type, pos, opts, parent: null, children: new Set(), tooltip: null, icon: opts.icon });
    layers.push(o);
    return Object.assign(o, {
      addTo(p) { o.parent = p; p.children.add(o); return o; },
      remove() { o.parent?.children.delete(o); o.parent = null; return o; },
      setLatLng(p) { o.pos = p; return o; }, getLatLng: () => ll(o.pos),
      setLatLngs(p) { o.pos = p; return o; }, getLatLngs: () => o.pos,
      setIcon(i) { o.icon = i; return o; }, setContent(t) { o.content = t; return o; },
      bindTooltip(t) { o.tooltip = t; return o; }, setTooltipContent(t) { o.tooltip = t; return o; },
      clearLayers() { for (const c of o.children) c.parent = null; o.children.clear(); return o; },
      setStyle() { return o; }, bringToFront() { return o; },
    });
  };
  let map = null;
  const rad = Math.PI / 180;
  return {
    layers, get theMap() { return map; },
    map(id) {
      map = events({ children: new Set(), view: null, zoom: 16, pans: [], inside: true });
      return Object.assign(map, {
        setView(c, z) { map.view = c; if (z !== undefined) map.zoom = z; return map; },
        panTo(c) { map.pans.push(c); return map; }, fitBounds() { return map; }, invalidateSize() { return map; },
        getCenter: () => ll(map.view), getZoom: () => map.zoom, hasLayer: (l) => map.children.has(l),
        getContainer: () => window.document.getElementById(id),
        getBounds: () => ({ pad: () => ({ contains: () => map.inside }) }),
        distance(a, b) {
          [a, b] = [ll(a), ll(b)];
          const s = Math.sin((b.lat - a.lat) * rad / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin((b.lng - a.lng) * rad / 2) ** 2;
          return 2 * 6371000 * Math.asin(Math.sqrt(s));
        },
      });
    },
    tileLayer: (u, o) => layer("tile", u, o), marker: (p, o) => layer("marker", p, o), polyline: (p, o) => layer("polyline", p, o),
    polygon: (p, o) => layer("polygon", p, o), circle: (p, o) => layer("circle", p, o), circleMarker: (p, o) => layer("circle", p, o),
    layerGroup: () => layer("group"), tooltip: (o) => layer("tooltip", null, o), divIcon: (o) => o, latLng: (a, b) => ({ lat: a, lng: b }),
    control: { layers: () => layer("control"), scale: () => layer("control") },
    DomEvent: { stop() {}, stopPropagation() {} },
  };
}

// ---------------------------------------------------------------- page
/** A page with a fake server, clock, dialogs, canvas and Leaflet. Nothing is imported yet: use `mod("x.js")`. */
export function page({ html = "fly.html", routes = {}, storage = {}, raw = {}, session = {}, observer = false, language, size = [1000, 800], hash = "" } = {}) {
  mock.timers.reset();
  mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"], now: T0 });
  clock.now = 10000;
  const server = new Server(routes);
  const dialogs = { asked: [], prompts: [], alerts: [], confirm: true, prompt: null };       // confirm/prompt: answer or function
  const answer = (v, a) => (typeof v === "function" ? v(...a) : v);
  const frames = [], downloads = [], blobs = [], observed = [];
  const P = loadPage({ html, storage, language });
  const { window, document } = P;
  for (const [k, v] of Object.entries(raw)) window.localStorage.setItem(k, v);
  for (const [k, v] of Object.entries(session)) window.sessionStorage.setItem(k, v);
  if (hash) window.location.hash = hash;
  if (observer) document.body.dataset.observer = "1";
  const L = leaflet(window), contexts = new Map();
  const define = (o, k, v) => Object.defineProperty(o, k, { value: v, configurable: true, writable: true });
  const E = window.HTMLElement.prototype;
  const px = (o, k, def) => Object.defineProperty(o, k, { configurable: true, get() { return this._px?.[k] ?? (this.style.width.endsWith("px") && k === "offsetWidth" ? parseFloat(this.style.width)
    : this.style.height.endsWith("px") && k === "offsetHeight" ? parseFloat(this.style.height) : k === "offsetLeft" ? parseFloat(this.style.left) || 0 : k === "offsetTop" ? parseFloat(this.style.top) || 0 : def); } });
  for (const k of ["clientWidth", "offsetWidth"]) px(E, k, size[0]);
  for (const k of ["clientHeight", "offsetHeight"]) px(E, k, size[1]);
  px(E, "offsetLeft", 0); px(E, "offsetTop", 0);
  define(E, "setPointerCapture", () => {});
  define(E, "scrollIntoView", () => {});
  define(window.HTMLCanvasElement.prototype, "getContext", function () { if (!contexts.has(this)) contexts.set(this, new Ctx()); return contexts.get(this); });
  define(window.HTMLMediaElement.prototype, "load", () => {});
  define(window.HTMLMediaElement.prototype, "play", async () => {});
  define(window.HTMLAnchorElement.prototype, "click", function () { downloads.push({ name: this.download, blob: blobs.at(-1) }); });
  class FakeURL extends URL { static createObjectURL(b) { blobs.push(b); return "blob:test"; } static revokeObjectURL() {} }
  class FakeResizeObserver { constructor(f) { this.f = f; } observe(el) { observed.push([el, this.f]); } disconnect() {} }
  const confirm = (t) => { dialogs.asked.push(t); return answer(dialogs.confirm, [t]); };
  const prompt = (t, d) => { dialogs.prompts.push([t, d]); return answer(dialogs.prompt, [t, d]); };
  // in a browser window and globalThis are the same object: a page that replaces window.confirm replaces confirm
  for (const k of ["confirm", "prompt"]) Object.defineProperty(window, k, { configurable: true, get: () => globalThis[k], set: (f) => { globalThis[k] = f; } });
  const globals = {
    L, fetch: server.fetch, confirm, prompt, alert: (t) => dialogs.alerts.push(t), history: window.history, FormData: window.FormData, URL: FakeURL,
    ResizeObserver: FakeResizeObserver, requestAnimationFrame: (f) => frames.push(f), devicePixelRatio: 1, performance: { now: () => clock.now },
    AbortSignal: { timeout(ms) { const c = new AbortController(); setTimeout(() => c.abort(new DOMException("timed out", "TimeoutError")), ms); return c.signal; } },
  };
  for (const [k, v] of Object.entries(globals)) define(globalThis, k, v);
  const $ = (s) => document.querySelector(s);
  const fire = (s, type, init = {}) => {
    const el = typeof s === "string" ? $(s) : s;
    const e = new window.Event(type, { bubbles: true, cancelable: true });
    for (const [k, v] of Object.entries(init)) Object.defineProperty(e, k, { value: v });
    el.dispatchEvent(e);
    return e;
  };
  return { ...P, $, $$: (s) => [...document.querySelectorAll(s)], server, dialogs, frames, downloads, observed, L, fire,
    ctx: (s) => contexts.get($(s)), text: (s) => $(s).textContent.replace(/\s+/g, " ").trim(),
    click: async (s) => { (typeof s === "string" ? $(s) : s).dispatchEvent(new window.MouseEvent("click", { bubbles: true, cancelable: true })); await flush(); },
    set: async (s, value, type = "change") => { const el = typeof s === "string" ? $(s) : s; if (el.type === "checkbox") el.checked = value; else el.value = value; fire(el, type); await flush(); } };
}

// ---------------------------------------------------------------- flight page
export const TELEMETRY = { lat: 39.925, lon: 32.836, alt: 12.34, alt_amsl: 950, groundspeed: 5, airspeed: 5.5, climb: 1.2, roll: 3, pitch: -2, yaw: 90, heading: 90,
  voltage: 15.8, current: 10.5, battery: 80, fix: 3, sats: 14, hdop: 0.8, throttle: 45, ekf_ok: true, home_dist: 120, wp_dist: 55, wp_current: 2, target_bearing: 100 };
export const MODES = ["ALT_HOLD", "AUTO", "BRAKE", "GUIDED", "LAND", "LOITER", "POSHOLD", "RTL", "SMART_RTL", "STABILIZE"];
export const state = (over = {}, tel = {}) => ({ connected: true, armed: false, mode: "LOITER", firmware: "4.6.3", autopilot: "ArduCopter", modes: MODES,
  telemetry: { ...TELEMETRY, ...tel }, home: { lat: 39.924, lon: 32.835, alt: 938 }, messages: [], link_age_s: 0.1, params_complete: true, other_gcs: [],
  signing: null, gcs_failsafe: null, link: null, recording: null, replay: null, traffic: null, simulated: false, ...over });

/** The whole flight screen (fly.js with all its modules) after its first answer. `st` can be changed at any time.
    noMap: the map library is "refused" or "silent" (a network that never answers). */
export async function openFly({ st = state(), status = {}, params = [], routes = {}, noMap = null, ...opts } = {}) {
  const F = { st, status, params };
  Object.assign(F, page({ ...opts, routes: {
    "GET /api/flight": () => F.st, "GET /api/flight/status": () => F.status, "GET /api/vehicle/params": () => F.params, "GET /api/vehicle/ports": [],
    "GET /api/vehicle/logs": { result: [] }, "GET /api/logs/files": [], "GET /api/replay/files": [], "GET /api/flight/mission": { items: [] },
    "GET /api/operator": { you: "operator", waiting: [], lock: true, free: false }, "GET /api/version": { version: "1.0.0", build: "", branch: "", release: true }, ...routes } }));
  if (noMap) {
    delete globalThis.L;
    F.document.head.prepend = (el) => { if (noMap === "refused") el.onerror(); };
  }
  const loaded = F.mod("fly.js");
  while (noMap === "silent" && !F.$(".no-map")) await advance(500);          // the module waits for its time limit
  await loaded;
  await flush(12);
  F.poll = () => advance(150);
  F.show = async (s) => { F.st = s; await F.poll(); };
  F.hud = () => { const f = F.frames.splice(0); for (const x of f) x(); return F.ctx("#hud"); };
  F.toast = () => ({ text: F.$("#toast").textContent, cls: F.$("#toast").className });
  F.menu = async (lat, lng) => { F.L.theMap.fire("contextmenu", { latlng: { lat, lng }, containerPoint: { x: 100, y: 100 } }); };
  F.server.clear();
  return F;
}
