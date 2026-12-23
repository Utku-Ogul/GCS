// Leaflet stub and page set-up for the tests of plan.js, geo.js, adsb.js and params.js.
// Layers remember what was drawn and can fire events; the map measures real distances (as Leaflet does, R = 6371 km).
import { loadPage, reply } from "./helpers.mjs";

const rad = Math.PI / 180;
export function haversine(a, b) {
  const [la1, lo1] = Array.isArray(a) ? a : [a.lat, a.lng], [la2, lo2] = Array.isArray(b) ? b : [b.lat, b.lng];
  const s = Math.sin((la2 - la1) * rad / 2) ** 2 + Math.cos(la1 * rad) * Math.cos(la2 * rad) * Math.sin((lo2 - lo1) * rad / 2) ** 2;
  return 2 * 6371000 * Math.atan2(Math.sqrt(s), Math.sqrt(1 - s));
}

class Evented {
  handlers = {};
  on(name, fn) { (this.handlers[name] ??= []).push(fn); return this; }
  fire(name, data = {}) { for (const fn of this.handlers[name] || []) fn({ target: this, originalEvent: {}, ...data }); return this; }
}
class Layer extends Evented {
  constructor(kind, at, opts = {}) { super(); this.kind = kind; this.at = at; this.opts = opts; this.icon = opts.icon; }
  addTo(parent) { this.parent = parent; parent.children?.add(this); return this; }
  remove() { this.parent?.children?.delete(this); return this; }
  setLatLngs(v) { this.at = v; return this; }
  setLatLng(v) { this.at = v; return this; }
  getLatLng() { return { lat: this.at[0], lng: this.at[1] }; }
  setIcon(i) { this.icon = i; this.iconChanges = (this.iconChanges || 0) + 1; return this; }
  bindTooltip(t) { this.tooltip = t; return this; }
  setTooltipContent(t) { this.tooltip = t; return this; }
  /** Drag the marker as Leaflet does: drag events, then dragend. */
  dragTo(lat, lng) { this.at = [lat, lng]; this.fire("drag"); this.fire("dragend"); }
  get html() { return this.icon?.html ?? ""; }
}
class Group extends Layer {
  children = new Set();
  constructor() { super("group"); }
  clearLayers() { this.children.clear(); return this; }
}

export function leaflet(center = { lat: 39.9, lng: 32.8 }) {
  const map = new Group();
  Object.assign(map, {
    kind: "map", calls: [], container: { style: {} },
    getContainer: () => map.container, getCenter: () => center, getZoom: () => 15, distance: haversine,
    panTo: (p) => map.calls.push(["panTo", p]), setView: (p, z) => map.calls.push(["setView", p, z]), fitBounds: (p, o) => map.calls.push(["fitBounds", p, o]),
    click: (lat, lng) => map.fire("click", { latlng: { lat, lng } }),
  });
  const L = {
    layerGroup: () => new Group(), divIcon: (o) => o, DomEvent: { stop() {} },
    ...Object.fromEntries(["marker", "polyline", "polygon", "circle", "circleMarker"].map((k) => [k, (at, o) => new Layer(k, at, o)])),
  };
  const all = (g = map) => [...g.children].flatMap((l) => [l, ...(l.children ? all(l) : [])]);
  return { L, map, layers: (kind, html = "") => all().filter((l) => l.kind === kind && l.html.includes(html)) };
}

/** Subset of MISSION_COMMANDS in app/flight.py, in the shape of GET /api/flight/commands. */
export const COMMANDS = {
  16: { name: "WAYPOINT", params: { p1: "Hold (s)" }, plane: { p2: "Reached within (m)", p3: "Fly past at (m)" }, pos: true }, 17: { name: "LOITER_UNLIM", params: {}, plane: { p3: "Radius (m)" }, pos: true },
  18: { name: "LOITER_TURNS", params: { p1: "Turns", p3: "Radius (m)" }, pos: true }, 19: { name: "LOITER_TIME", params: { p1: "Time (s)" }, pos: true },
  20: { name: "RETURN_TO_LAUNCH", params: {}, pos: false }, 21: { name: "LAND", params: {}, pos: true }, 22: { name: "TAKEOFF", params: {}, plane: { p1: "Lowest pitch (°)" }, pos: true },
  84: { name: "VTOL_TAKEOFF", params: {}, pos: true, only: "plane" }, 203: { name: "DO_DIGICAM_CONTROL", params: { p5: "Take a photo=1" }, pos: false },
  82: { name: "SPLINE_WAYPOINT", params: { p1: "Hold (s)" }, pos: true, only: "copter" }, 177: { name: "DO_JUMP", params: { p1: "Target WP", p2: "Repeat" }, pos: false },
  178: { name: "DO_CHANGE_SPEED", params: { p1: "Type", p2: "Speed (m/s)" }, pos: false }, 179: { name: "DO_SET_HOME", params: { p1: "Current position=1" }, pos: true }, 201: { name: "DO_SET_ROI", params: {}, pos: true },
  206: { name: "DO_SET_CAM_TRIGG_DIST", params: { p1: "Distance (m)", p3: "Trigger now=1" }, pos: false },
};

export const item = (lat, lon, alt = 30, more = {}) => ({ command: 16, frame: 3, p1: 0, p2: 0, p3: 0, p4: 0, lat, lon, alt, ...more });
export const rtl = () => item(0, 0, 0, { command: 20 });
export const jump = (to, times = 1) => item(0, 0, 0, { command: 177, p1: to, p2: times });

/**
 * fly.html with a fake server and the context fly.js gives to its modules.
 * routes: {"GET /api/x": body | (requestBody, init) => body | Response}. Every request is in `calls`, every toast in `toasts`.
 * answers: what the operator replies to confirm()/prompt() ("confirm": bool, "prompt": list of texts).
 */
export async function setup({ st = null, storage = {}, routes = {}, confirm = true, prompt = [], planView = true, language, html = "fly.html" } = {}) {
  const lf = leaflet(), calls = [], toasts = [], asked = [], files = [];
  const table = { "GET /api/flight/commands": COMMANDS, ...routes };
  const fetch = async (url, init = {}) => {
    const method = init.method || "GET", body = init.body === undefined ? undefined : JSON.parse(init.body);
    calls.push({ method, url, body, headers: init.headers });
    const r = table[`${method} ${url}`];
    if (r === undefined) return reply({ detail: `no route ${method} ${url}` }, { status: 404 });
    const v = typeof r === "function" ? await r(body, init) : r;
    return v && "ok" in v && "headers" in v ? v : reply(v);
  };
  const answers = { confirm, prompt: [...prompt] };
  const ask = (text) => { asked.push(text); return typeof answers.confirm === "function" ? answers.confirm(text) : answers.confirm; };
  const page = loadPage({ html, storage, language, globals: { fetch, L: lf.L, confirm: ask, alert: (t) => asked.push(t),
    prompt: (text) => { asked.push(text); return answers.prompt.length ? answers.prompt.shift() : null; } } });
  page.window.confirm = ask;
  page.window.HTMLElement.prototype.scrollIntoView = () => {};       // not in jsdom
  // files offered to the operator
  URL.createObjectURL = (b) => { files.push({ blob: b }); return "blob:test"; };
  URL.revokeObjectURL = () => {};
  page.window.HTMLAnchorElement.prototype.click = function () { files[files.length - 1].name = this.download; };
  const util = await page.mod("util.js"), units = await page.mod("units.js");
  units.initUnits();
  const pending = [];
  const S = { st, view: planView ? "plan" : "data" };
  const toast = (text, cls = "") => toasts.push({ text, cls });
  const act = (fn, okText) => {
    const p = (async () => {
      try { const r = await fn(); toast(typeof r === "string" ? r : okText || "OK", "ok"); return r; } catch (e) { toast(e.message, "err"); }
    })();
    pending.push(p); return p;
  };
  const ctx = { S, map: lf.map, api: util.api, act, toast, isPlanView: () => S.view === "plan", measureFrom: (ll) => asked.push(["measure", ll]) };
  const $ = (s) => page.document.querySelector(s);
  return {
    ...page, ...lf, ctx, S, calls, toasts, asked, answers, files, util, units, $,
    $$: (s) => [...page.document.querySelectorAll(s)],
    stored: (k) => JSON.parse(page.window.localStorage.getItem(k)),
    /** Waits for the running act() calls and the promises after them. */
    async settle() { await Promise.all(pending); for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); },
    type(sel, value, event = "change") {
      const el = typeof sel === "string" ? $(sel) : sel; el.value = value; el.dispatchEvent(new page.window.Event(event, { bubbles: true })); return el;
    },
    key(key, target = page.document.body) { target.dispatchEvent(new page.window.KeyboardEvent("keydown", { key, bubbles: true })); },
    sent: (method, url) => calls.filter((c) => c.method === method && c.url === url),
    errors: () => toasts.filter((t) => t.cls === "err").map((t) => t.text),
    load: (sel, text, size = text.length) => $(sel).onchange({ target: { files: [{ size, text: async () => text }], value: "x" } }),
    fileText: async (i = files.length - 1) => files[i].blob.text(),
  };
}

/** The mission editor, with the given items already in the browser. */
export async function planPage(items = [], opts = {}) {
  const t = await setup({ ...opts, storage: { ...(items ? { "gcs-plan": items } : {}), ...opts.storage } });
  t.plan = (await t.mod("plan.js")).initPlan(t.ctx);
  await t.plan.init();
  t.items = () => t.stored("gcs-plan") ?? [];
  t.cell = (row, k) => t.$(`#wp-body tr[data-i="${row}"] [data-k="${k}"]`);
  t.op = (row, name) => t.$(`#wp-body tr[data-i="${row}"] [data-op="${name}"]`).click();
  t.select = (row) => t.$(`#wp-body tr[data-i="${row}"] td.n`).click();
  t.selected = () => t.$$("#wp-body tr.sel").map((r) => Number(r.dataset.i));
  t.menu = (lat, lng, a) => t.plan.ctxMenu({ lat, lng }).run(a);
  /** Presses "Write to vehicle" and returns the items sent. */
  t.write = async () => { t.$("#btn-wp-write").click(); await t.settle(); return t.sent("POST", "/api/flight/mission").at(-1)?.body.items; };
  return t;
}
