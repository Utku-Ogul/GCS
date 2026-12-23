// GCS flight screen: window system + HUD + map + gauges + actions
import "./maplib.js";          // first: the others use L
import { initSimulator } from "./simulator.js";
import { langSwitch, translateDom, tt } from "./i18n.js";
import { showVersion } from "./version.js";
import { $, esc, api, ask, askText, patch, setQuestionHook, setViewState, loadJSON, saveJSON, every, oldValues, OBSERVER } from "./util.js";
import { initOperator, operator } from "./operator.js";
import { initSecurity } from "./security.js";
import { initAlarms } from "./alarms.js";
import { initReplay } from "./replay.js";
import { initTraffic } from "./adsb.js";
import { Workspace, PRESETS } from "./widgets.js";
import { POPUP, initWindows, mainAlive } from "./windows.js";
import { initPlan } from "./plan.js";
import { initGeo } from "./geo.js";
import { initPanels, battAge } from "./panels.js";
import { initSettings } from "./settings.js";
import { initParams } from "./params.js";
import { initRc } from "./rc.js";
import { initLogs } from "./logs.js";
import { KIND, U, label as uLabel, fmtU, fmtDist, readSI, toDisp, initUnits, setUnits } from "./units.js";
translateDom();          // before the panels and units read the page texts
langSwitch($("#lang"));
initUnits();
initOperator();

export const fmtN = (v, d = 1) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(d));

const S = { view: "data", st: null, trail: [], following: true, status: {}, lastOk: 0 };
// The mode the operator sees and the telemetry age are sent to the server; commands given on a stale view are rejected
// A command after a question goes out with the mode that was on the screen when the question opened: if the vehicle changed the mode
// meanwhile, the server refuses.
const stateUrl = () => (mainAlive() ? "/api/flight" : "/api/flight?observer=1");      // a panel window alone is not an operator
let question = null;
setViewState(() => ({ mode: question ? question.mode : S.st?.mode, ageMs: S.lastOk ? performance.now() - S.lastOk : null }));
setQuestionHook(() => {
  const mode = S.st?.mode;
  return () => { question = { mode }; setTimeout(() => { question = null; }, 0); };      // the answer is used at once or never
});

// ======================================================================= helpers
/** undo: function of an "Undo" button; such a message stays longer. */
function toast(text, cls = "", undo = null) {
  const el = $("#toast");
  el.textContent = text; el.className = `toast ${cls}`;
  if (undo) {
    const b = document.createElement("button");
    b.className = "ghost small"; b.textContent = tt("Undo");
    b.onclick = () => { el.classList.add("hidden"); undo(); };
    el.append(" ", b);
  }
  clearTimeout(toast._t); toast._t = setTimeout(() => el.classList.add("hidden"), undo ? 12000 : 4500);
}
async function act(fn, okText) {
  try {
    const r = await fn();
    toast(typeof r === "string" ? r : okText || tt("OK"), "ok");
    return r;
  } catch (e) { toast(e.message, "err"); }
}
const command = (cmd, params = [], okText, timeout) =>
  act(() => api("/api/flight/command", { method: "POST", body: { command: cmd, params }, timeout }), okText);

// ======================================================================= windows
const defs = {};
for (const el of document.querySelectorAll("#panel-src > [data-panel]")) {
  defs[el.dataset.panel] = { title: el.dataset.title, el };
}
const hooks = { resize: {}, show: {} };
const ws = new Workspace($("#ws"), defs, (id) => {
  hooks.resize[id]?.();
}, POPUP);
ws.notify = (text, undo) => toast(text, "", undo);
const windows = initWindows({ ws, defs, toast, onOut: (id, away) => hooks.out?.[id]?.(away) });

// ======================================================================= HUD
const hud = $("#hud");
const g = hud.getContext("2d");

function drawHUD(t = {}, st = {}) {
  const dpr = window.devicePixelRatio || 1;
  const W = hud.clientWidth, H = hud.clientHeight;
  if (!W || !H) return;
  if (hud.width !== Math.round(W * dpr) || hud.height !== Math.round(H * dpr)) { hud.width = W * dpr; hud.height = H * dpr; }
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  const clear = !!ws.cfg("hud").clear;          // overlay mode on top of the camera: sky/ground are not painted
  const cx = W / 2, cy = H / 2;
  const level = t.roll != null && t.pitch != null;      // without attitude data no horizon: it would look like level flight
  const roll = (t.roll || 0) * Math.PI / 180, pitch = t.pitch || 0;
  const ppd = H / 45;

  if (level) {
    g.save();
    g.translate(cx, cy); g.rotate(-roll); g.translate(0, pitch * ppd);
    if (!clear) {
      g.globalAlpha = ws.cfg("hud").op ?? 1;       // window transparency also applies to the sky/ground paint
      g.fillStyle = "#2f7fd6"; g.fillRect(-W * 2, -H * 3, W * 4, H * 3);
      g.fillStyle = "#7a5a2e"; g.fillRect(-W * 2, 0, W * 4, H * 3);
      g.globalAlpha = 1;
    }
    g.strokeStyle = "#fff"; g.lineWidth = 2; g.shadowColor = "#000"; g.shadowBlur = clear ? 3 : 0;
    g.beginPath(); g.moveTo(-W * 2, 0); g.lineTo(W * 2, 0); g.stroke();
    g.font = "11px system-ui"; g.fillStyle = "#fff"; g.textAlign = "center"; g.textBaseline = "middle"; g.lineWidth = 1.5;
    for (let p = -90; p <= 90; p += 5) {
      if (!p) continue;
      const y = -p * ppd, w = p % 10 === 0 ? 50 : 25;
      if (Math.abs(y + pitch * ppd) > H / 2) continue;
      g.beginPath(); g.moveTo(-w, y); g.lineTo(w, y); g.stroke();
      if (p % 10 === 0) { g.fillText(String(p), -w - 14, y); g.fillText(String(p), w + 14, y); }
    }
    g.restore();
  } else if (st.connected) {
    g.fillStyle = "#f2b84b"; g.font = "bold 15px system-ui"; g.textAlign = "center"; g.fillText(tt("NO ATTITUDE DATA"), cx, cy - 34);
  }
  g.shadowColor = "#000"; g.shadowBlur = clear ? 3 : 0;

  const R = Math.min(W, H) * 0.38;
  g.strokeStyle = "#fff"; g.lineWidth = 1.5;
  g.beginPath(); g.arc(cx, cy, R, (-150) * Math.PI / 180, (-30) * Math.PI / 180); g.stroke();
  for (const a of [-60, -45, -30, -20, -10, 0, 10, 20, 30, 45, 60]) {
    const r2 = R + (a % 30 === 0 ? 12 : 7), ang = (a - 90) * Math.PI / 180;
    g.beginPath(); g.moveTo(cx + R * Math.cos(ang), cy + R * Math.sin(ang)); g.lineTo(cx + r2 * Math.cos(ang), cy + r2 * Math.sin(ang)); g.stroke();
  }
  if (level) {
    g.save(); g.translate(cx, cy); g.rotate(-roll);
    g.fillStyle = "#ffd400"; g.beginPath(); g.moveTo(0, -R + 2); g.lineTo(-7, -R + 14); g.lineTo(7, -R + 14); g.fill();
    g.restore();
  }

  g.strokeStyle = "#ffd400"; g.lineWidth = 4; g.lineCap = "round";
  g.beginPath(); g.moveTo(cx - 70, cy); g.lineTo(cx - 25, cy); g.lineTo(cx - 12, cy + 10);
  g.moveTo(cx + 70, cy); g.lineTo(cx + 25, cy); g.lineTo(cx + 12, cy + 10); g.stroke();
  g.fillStyle = "#ffd400"; g.beginPath(); g.arc(cx, cy, 3, 0, 7); g.fill();

  const hdg = t.heading ?? t.yaw ?? null;
  if (!clear) { g.fillStyle = "rgba(0,0,0,.45)"; g.fillRect(0, 0, W, 26); }
  g.save(); g.beginPath(); g.rect(0, 0, W, 26); g.clip();
  g.fillStyle = "#fff"; g.strokeStyle = "#fff"; g.lineWidth = 1; g.font = "12px system-ui"; g.textAlign = "center";
  const pph = W / 90;
  if (hdg !== null) for (let h = Math.floor(hdg - 50); h <= hdg + 50; h++) {
    if (h % 5) continue;
    const x = cx + (h - hdg) * pph, hh = ((h % 360) + 360) % 360;
    g.beginPath(); g.moveTo(x, 26); g.lineTo(x, h % 10 ? 21 : 17); g.stroke();
    if (h % 30 === 0) g.fillText({ 0: tt("N"), 90: tt("E"), 180: tt("S"), 270: tt("W") }[hh] ?? String(hh), x, 9);
  }
  g.restore();
  g.fillStyle = "#000"; g.fillRect(cx - 22, 26, 44, 18); g.fillStyle = "#fff"; g.font = "bold 13px system-ui";
  g.textAlign = "center"; g.fillText(hdg === null ? "—" : String(Math.round(hdg)).padStart(3, "0"), cx, 36);
  // target WP direction
  if (hdg !== null && t.target_bearing != null && st.mode === "AUTO") {
    const x = cx + (((t.target_bearing - hdg + 540) % 360) - 180) * pph;
    g.fillStyle = "#3ecf8e"; g.beginPath(); g.moveTo(x, 26); g.lineTo(x - 5, 18); g.lineTo(x + 5, 18); g.fill();
  }

  const box = (x, label, val, unit, align) => {
    g.fillStyle = clear ? "rgba(0,0,0,.35)" : "rgba(0,0,0,.55)"; g.fillRect(x, cy - 22, 78, 44);
    g.fillStyle = "#bbb"; g.font = "10px system-ui"; g.textAlign = align; const tx = align === "left" ? x + 6 : x + 72;
    g.fillText(label, tx, cy - 13);
    g.fillStyle = "#fff"; g.font = "bold 18px system-ui"; g.fillText(val, tx, cy + 4);
    g.fillStyle = "#bbb"; g.font = "10px system-ui"; g.fillText(unit, tx, cy + 17);
  };
  box(6, tt("GND SPEED"), fmtU("speed", t.groundspeed), uLabel("speed"), "left");
  box(W - 84, tt("ALTITUDE"), fmtU("alt", t.alt), uLabel("alt"), "right");
  g.fillStyle = "#fff"; g.font = "12px system-ui"; g.textAlign = "right";
  g.fillText(`↕ ${fmtU("vs", t.climb, U.vs === "fpm" ? 0 : 1)} ${uLabel("vs")}`, W - 8, cy + 38);
  if (st.mode === "AUTO" && t.wp_dist != null) { g.textAlign = "left"; g.fillText(`WP${t.wp_current ?? ""} ${fmtDist(t.wp_dist)}`, 8, cy + 38); }

  const warns = [];
  if (st.connected) {
    if (t.ekf_ok === false) warns.push(tt("EKF ERROR"));
    if ((t.fix ?? 0) < 3 && t.fix != null) warns.push(tt("NO GPS"));
    if (t.battery != null && t.battery < 20) warns.push(tt("LOW BATTERY"));
    if (oldValues(st)) warns.push(tt("OLD DATA"));
    else if (st.link_age_s > 2) warns.push(tt("TELEMETRY DELAYED"));
  }
  const slim = W < 300, foot = slim ? 72 : 40;          // a narrow HUD: battery and GPS get their own rows above the mode
  if (warns.length) {
    const top = cy + 72 > H - foot ? 46 : cy + 48;      // a low HUD: below the compass, not over the battery and GPS
    g.font = "bold 15px system-ui"; g.textAlign = "center";
    const txt = warns.join(" · "), tw = g.measureText(txt).width + 16;
    if (Math.floor(performance.now() / 600) % 2 === 0) {          // blinks like MP
      g.fillStyle = "rgba(198,40,40,.85)"; g.fillRect(cx - tw / 2, top, tw, 22);
      g.fillStyle = "#fff"; g.fillText(txt, cx, top + 16);
    }
  }
  if (!clear) { g.fillStyle = "rgba(0,0,0,.55)"; g.fillRect(0, H - foot, W, foot); }
  g.textAlign = "left"; g.font = "bold 16px system-ui";
  g.fillStyle = st.armed || !st.connected ? "#ff6b6b" : "#3ecf8e";
  g.fillText(st.connected ? (st.armed ? "ARMED" : "DISARMED") : tt("NO CONNECTION"), 8, H - 26);
  g.fillStyle = "#fff"; g.fillText(st.mode || "—", 8, H - 9);
  g.textAlign = "right"; g.font = "13px system-ui";
  const old = battAge(t);
  let bat = t.voltage != null ? `${fmtN(t.voltage, 2)} V  ${fmtN(t.current, 1)} A  ${t.battery ?? "—"}%` : tt("Battery —");
  if (old) bat = tt("{value} · {age} s old", { value: bat, age: old.toFixed(0) });
  g.fillStyle = t.battery != null && t.battery < 25 ? "#ff6b6b" : old ? "#f2b84b" : "#fff"; g.fillText(bat, W - 8, slim ? H - 58 : H - 26);
  const fixName = [tt("None"), tt("None"), "2D", "3D", "DGPS", "RTK Float", "RTK Fixed", "Static", "PPP"][t.fix ?? 0] || "?";
  g.fillStyle = (t.fix ?? 0) >= 3 ? "#fff" : "#f2b84b";
  g.fillText(tt("GPS {fixName}  {sats} sats  HDOP {hdop}", { fixName, sats: t.sats ?? "—", hdop: fmtN(t.hdop, 1) }), W - 8, slim ? H - 43 : H - 9);
  g.shadowBlur = 0;
}

// ======================================================================= map
const map = L.map("map", { zoomControl: true }).setView([39.925, 32.837], 16);
const sat = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
  { maxZoom: 21, maxNativeZoom: 19, attribution: 'Powered by <a href="https://www.esri.com" target="_blank" rel="noopener">Esri</a> | Esri, Maxar, Earthstar Geographics, GIS User Community' }).addTo(map);
const osm = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 21, maxNativeZoom: 19, referrerPolicy: "strict-origin-when-cross-origin", attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors' });
L.control.layers({ [tt("Satellite")]: sat, [tt("Map")]: osm }, {}, { position: "topright" }).addTo(map);
L.control.scale({ imperial: false }).addTo(map);
hooks.resize.map = () => map.invalidateSize();
new ResizeObserver(() => map.invalidateSize()).observe($("#map"));
const alarms = initAlarms({ S });
const settings = initSettings({ ws, defs, PRESETS, map, toast, view: () => S.view, pages: { security: initSecurity({ S, toast, act }), alarms: alarms.settings } });

const vehIcon = (yaw) => L.divIcon({
  className: "veh-icon", iconSize: [40, 40], iconAnchor: [20, 20],
  html: `<svg width="40" height="40" viewBox="-20 -20 40 40" style="transform:rotate(${yaw}deg)">
    <path d="M0,-17 L12,13 L0,6 L-12,13 Z" fill="#e53935" stroke="#fff" stroke-width="2"/></svg>`,
});
const vehMarker = L.marker([0, 0], { icon: vehIcon(0), interactive: false, zIndexOffset: 1000 });
const trailLine = L.polyline([], { color: "#c792ff", weight: 2, opacity: .9 }).addTo(map);
const homeMarker = L.marker([0, 0], { icon: L.divIcon({ className: "", html: `<div class="home-icon">H</div>`, iconSize: [22, 22] }) });
const targetLine = L.polyline([], { color: "#3ecf8e", weight: 2, dashArray: "4 4" }).addTo(map);
let lastYaw = null, centered = false;
map.on("dragstart", () => { S.following = false; });

function updateMap() {
  const t = S.st?.telemetry || {};
  if (t.lat != null && (t.lat !== 0 || t.lon !== 0)) {
    const ll = [t.lat, t.lon];
    if (!map.hasLayer(vehMarker)) vehMarker.addTo(map);
    if (!centered) { map.setView(ll, 18); centered = true; }
    vehMarker.setLatLng(ll);
    const yaw = Math.round(t.yaw ?? t.heading ?? 0);
    if (yaw !== lastYaw) { vehMarker.setIcon(vehIcon(yaw)); lastYaw = yaw; }
    const last = S.trail[S.trail.length - 1];
    if (!last || Math.abs(last[0] - ll[0]) + Math.abs(last[1] - ll[1]) > 2e-6) {
      S.trail.push(ll); if (S.trail.length > 5000) S.trail.shift();
      trailLine.setLatLngs(S.trail);
    }
    if (S.following && S.view === "data" && !map.getBounds().pad(-0.2).contains(ll)) map.panTo(ll);
  }
  const h = S.st?.home;
  if (h && h.lat) { homeMarker.setLatLng([h.lat, h.lon]); if (!map.hasLayer(homeMarker)) homeMarker.addTo(map); }
  else if (map.hasLayer(homeMarker)) homeMarker.remove();          // drop the old home when connecting to another vehicle (#13)
  if (S.target && (!S.st?.connected || (performance.now() - S.target > 3000 && S.st.mode !== "GUIDED"))) showTarget();
  patch($("#map-overlay"), t.lat != null ? `
    <span class="chip">${fmtN(t.lat, 7)}, ${fmtN(t.lon, 7)}</span>
    ${t.home_dist != null ? `<span class="chip">${tt("Home {home_dist}", { home_dist: fmtDist(t.home_dist) })}</span>` : ""}
    <span class="chip">${fmtU("alt", t.alt)} ${uLabel("alt")} · ${fmtU("speed", t.groundspeed)} ${uLabel("speed")}</span>
    ${!S.following ? `<span class="chip" style="pointer-events:auto;cursor:pointer" id="follow">${tt("⌖ Follow vehicle")}</span>` : ""}` : "");
}
$("#map-overlay").addEventListener("click", (e) => { if (e.target.id === "follow") { S.following = true; updateMap(); } });
/** Line to the target of "Fly here"; without points it goes away. */
function showTarget(points = []) { S.target = points.length ? performance.now() : 0; targetLine.setLatLngs(points); }

// right-click menu
const ctx = $("#ctx");
document.body.append(ctx);      // inside the map window it would lie below the other windows
function placeCtx(p) {          // keep the menu inside the map area (table below, box on the right)
  const mc = map.getContainer(), W = mc.clientWidth, H = mc.clientHeight, at = mc.getBoundingClientRect();
  const w = ctx.offsetWidth, h = ctx.offsetHeight;
  ctx.style.left = `${at.left + Math.max(4, Math.min(p.x, W - w - 4))}px`;
  ctx.style.top = `${at.top + Math.max(4, p.y + h > H - 4 ? p.y - h : p.y)}px`;
  ctx.style.maxHeight = `${H - 8}px`; ctx.style.overflowY = "auto";
}
map.on("contextmenu", (e) => {
  if (OBSERVER) return;
  const p = e.containerPoint;
  if (S.view === "plan") {
    const m = plan.ctxMenu(e.latlng);
    ctx.innerHTML = `<div class="h">${e.latlng.lat.toFixed(7)}, ${e.latlng.lng.toFixed(7)}</div>${m.html}`;
    ctx.classList.remove("hidden"); placeCtx(p);
    ctx.onclick = (ev) => { const a = ev.target.closest("button")?.dataset.a; ctx.classList.add("hidden"); if (a) m.run(a); };
    return;
  }
  ctx.innerHTML = `<div class="h">${e.latlng.lat.toFixed(7)}, ${e.latlng.lng.toFixed(7)}</div>
    <button data-a="goto">${tt("✈ Fly here (Guided)")}</button>
    <button data-a="gotoalt">${tt("✈ Fly here — choose altitude…")}</button>
    <button data-a="wp">${tt("＋ Add mission point")}</button>
    <button data-a="roi">${tt("◎ Point here (ROI)")}</button>
    <button data-a="home">${tt("⌂ Set home here")}</button>
    <button data-a="copy">${tt("⧉ Copy coordinates")}</button>
    <button data-a="measure">${tt("📏 Measure distance (from here)")}</button>
    <button data-a="cleartrail">${tt("⌫ Clear flight trail")}</button>`;
  ctx.classList.remove("hidden"); placeCtx(p);
  ctx.onclick = async (ev) => {
    const a = ev.target.dataset.a; ctx.classList.add("hidden");
    const { lat, lng } = e.latlng;
    if (a === "goto" || a === "gotoalt") {
      const cur = Number(S.st?.telemetry?.alt);
      let alt = S.st?.aim_alt ?? (cur > 2 ? cur : readSI($("#to-alt")));       // while it climbs: to the altitude it was sent to, not the one it has just now
      if (a === "gotoalt") {
        const v = await askText(tt("Target altitude ({unit}, relative to home):", { unit: uLabel("alt") }), toDisp("alt", alt).toFixed(0));
        if (v === null) return;
        alt = Number(v) / (toDisp("alt", 1) || 1);
        if (!(alt > 0 && alt <= 1000)) return toast(tt("Invalid altitude"), "err");
      }
      const tl = S.st?.telemetry;
      if (tl?.lat == null || tl?.lon == null) return toast(tt("Vehicle position unknown — a GPS position is needed first"), "err");   // (#14)
      const r = await act(() => api("/api/flight/goto", { method: "POST", body: { lat, lon: lng, alt } }), tt("Flying to target ({alt} {unit})", { alt: fmtU("alt", alt, 0), unit: uLabel("alt") }));
      if (r) showTarget([[tl.lat, tl.lon], [lat, lng]]);
    }
    if (a === "wp") plan.addAt(e.latlng);
    if (a === "roi") command(195, [0, 0, 0, 0, lat, lng, 0], S.st?.autopilot === "ArduPlane" || ["GUIDED", "AUTO"].includes(S.st?.mode) ? tt("ROI set")      // DO_SET_ROI_LOCATION
      : tt("ROI set. In this mode the nose does not turn to it, only in Guided and Auto"));
    if (a === "home" && S.st?.home?.alt == null) return toast(tt("The home altitude is not known yet — wait for a GPS position and try again"), "err");   // 0 would be sea level
    if (a === "home") {
      const { alt } = S.st.home;
      if (await ask(tt("Set the home (RTL) position here?"))) command(179, [0, 0, 0, 0, lat, lng, alt], tt("Home position set"));
    }
    if (a === "copy") {
      const text = `${lat.toFixed(7)}, ${lng.toFixed(7)}`;
      try { await navigator.clipboard.writeText(text); toast(tt("Copied: {text}", { text }), "ok"); }
      catch { toast(tt("The browser does not allow copying: {text}", { text }), "err"); }
    }
    if (a === "measure") measureFrom(e.latlng);
    if (a === "cleartrail") clearTrail();
  };
});
map.on("click", () => {
  // the click that closes the menu must not add a point on the plan screen (#4)
  if (!ctx.classList.contains("hidden")) { S.ctxClosed = true; setTimeout(() => { S.ctxClosed = false; }); }
  ctx.classList.add("hidden");
});

// Distance measurement (MP "Measure Distance"): live line from the start to the cursor, a click fixes it; Esc / another click clears it
const measure = { line: L.polyline([], { color: "#3aa0ff", weight: 2, dashArray: "6 6" }), tip: null };
function measureText(a, b) {
  const d = map.distance(a, b), r = Math.PI / 180;
  const y = Math.sin((b.lng - a.lng) * r) * Math.cos(b.lat * r);
  const x = Math.cos(a.lat * r) * Math.sin(b.lat * r) - Math.sin(a.lat * r) * Math.cos(b.lat * r) * Math.cos((b.lng - a.lng) * r);
  const az = (Math.atan2(y, x) / r + 360) % 360;
  return `${fmtDist(d, 1)} · ${az.toFixed(0)}°`;
}
function measureEnd() {
  S.measure = null; measure.line.remove(); measure.tip?.remove(); measure.tip = null;
  map.off("mousemove", measureMove); map.getContainer().style.cursor = S.view === "plan" ? "crosshair" : "";
}
function measureMove(ev) {
  if (!S.measure?.active) return;
  measure.line.setLatLngs([S.measure.from, ev.latlng]);
  measure.tip.setLatLng(ev.latlng).setContent(measureText(S.measure.from, ev.latlng));
}
function measureFrom(ll) {
  measureEnd();
  S.measure = { from: ll, active: true };
  measure.line.setLatLngs([ll, ll]).addTo(map);
  measure.tip = L.tooltip({ permanent: true, direction: "right", className: "measure-tip", offset: [12, 0] }).setLatLng(ll).setContent("0 m").addTo(map);
  map.on("mousemove", measureMove); map.getContainer().style.cursor = "crosshair";
  toast(tt("Click the target to measure (Esc: cancel)"), "ok");
}
map.on("click", (e) => {
  if (!S.measure) return;
  if (S.measure.active) { measureMove(e); S.measure.active = false; map.off("mousemove", measureMove); }
  else { measureEnd(); S.measure = { done: true }; setTimeout(() => { S.measure = null; }); }   // this click must not add a point
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && S.measure) measureEnd(); });
function clearTrail() { S.trail = []; trailLine.setLatLngs([]); toast(tt("Flight trail cleared"), "ok"); }

// ======================================================================= quick gauges
const QUICK_DEFAULT = ["alt", "groundspeed", "climb", "yaw", "home_dist", "wp_dist", "voltage", "current", "battery", "sats", "hdop", "throttle"];
const QUICK_META = {
  alt: [tt("Altitude"), "m", 1], groundspeed: [tt("Ground speed"), "m/s", 1], airspeed: [tt("Airspeed"), "m/s", 1], climb: [tt("Climb rate"), "m/s", 1],
  yaw: [tt("Heading"), "°", 0], home_dist: [tt("Dist. to home"), "m", 0], wp_dist: [tt("WP distance"), "m", 0], wp_current: [tt("Target WP"), "", 0],
  voltage: [tt("Voltage"), "V", 2], current: [tt("Current"), "A", 1], battery: [tt("Battery"), "%", 0], sats: [tt("Satellites"), "", 0], sats2: [tt("Satellites GPS 2"), "", 0],
  hdop: [tt("HDOP"), "", 2], throttle: [tt("Throttle"), "%", 0], roll: [tt("Roll"), "°", 1], pitch: [tt("Pitch"), "°", 1], alt_amsl: [tt("Altitude (MSL)"), "m", 1],
  rssi: [tt("RSSI"), "", 0],
};
// a corrupt saved value must not crash the screen (#8)
let quickFields = (() => { const q = loadJSON("gcs-quick", null); return Array.isArray(q) && q.every((x) => typeof x === "string") ? q : [...QUICK_DEFAULT]; })();

function quickValue(key) {
  if (key.includes(".")) return { label: key, unit: "", val: fmtN(S.status[key], 2) };
  const [label, unit, d] = QUICK_META[key] || [key, "", 2];
  const t = S.st?.telemetry || {};
  const kind = KIND[key];
  if (kind) return { label, unit: uLabel(kind), val: fmtU(kind, t[key], kind === "dist" || U[kind] === "fpm" ? 0 : d) };
  return { label, unit, val: t[key] === undefined || t[key] === null ? "—" : typeof t[key] === "number" ? fmtN(t[key], d) : t[key] };
}
function renderQuick() {
  const t = S.st?.telemetry || {}, old = battAge(t);
  patch($("#quick"), quickFields.map((k, i) => {
    const q = quickValue(k);
    let cls = "";
    if (k === "battery" && t.battery != null) cls = t.battery < 20 ? "err" : t.battery < 35 ? "warn" : "ok";
    if (old && ["voltage", "current", "battery"].includes(k)) {
      q.label = tt("{value} · {age} s old", { value: q.label, age: old.toFixed(0) });
      if (cls !== "err") cls = "warn";
    }
    if (k === "sats2") cls = (t.fix2 ?? 0) >= 3 ? "ok" : "warn";
    if (k === "sats") cls = (t.fix ?? 0) >= 3 ? "ok" : "warn";
    if (k === "hdop" && t.hdop > 2) cls = "warn";
    return `<div class="q ${cls}" data-i="${i}" title="${tt("Double-click: change")}"><div class="l">${esc(q.label)}</div><div class="v">${q.val}<span class="u">${q.unit}</span></div></div>`;
  }).join(""));
}
$("#quick").addEventListener("dblclick", async (e) => {
  const i = e.target.closest(".q")?.dataset.i; if (i === undefined) return;
  const options = [...Object.keys(QUICK_META), ...Object.keys(S.status)];
  const cur = quickFields[+i];
  const v = await askText(`${tt("Value to show (e.g.")} ${Object.keys(QUICK_META).slice(0, 6).join(", ")} ${tt("or VIBRATION.vibration_x). Leave empty to remove:")}`, cur);
  if (v === null) return;
  if (!v.trim()) quickFields.splice(+i, 1);
  else if (options.includes(v.trim())) quickFields[+i] = v.trim();
  else return toast(tt("Unknown value: {v}", { v }), "err");
  localStorage.setItem("gcs-quick", JSON.stringify(quickFields));
  renderQuick();
});
// Another window of this browser changed the gauges or the units
window.addEventListener("storage", (e) => {
  if (e.key === "gcs-quick") { const q = loadJSON("gcs-quick", null); if (Array.isArray(q) && q.every((x) => typeof x === "string")) { quickFields = q; renderQuick(); } }
  if (e.key === "gcs-units") setUnits(loadJSON("gcs-units", {}) || {});
});

// ======================================================================= messages, status
function renderMsgs() {
  const m = S.st?.messages || [];
  patch($("#msgs"), m.slice().reverse().map((x) =>
    `<div class="${x.sev}"><span class="t">${new Date(x.t * 1000).toLocaleTimeString()}</span>${esc(x.text)}</div>`).join(""));
}

let lastModes = "", lastMode;
function renderStatus() {
  const st = S.st || {};
  const pill = $("#veh-pill");
  pill.title = st.connected && st.system_id ? tt("Vehicle ID {n}", { n: st.system_id }) : "";
  if (st.replay) { st.modes = []; }
  if (st.connected) { pill.className = `pill ${st.armed ? "armed" : "on"}`; pill.textContent = `${st.armed ? "ARM" : tt("Connected")} · ${st.mode || "?"} · ${st.autopilot || ""} ${st.firmware || ""}`; }
  else { pill.className = "pill off"; pill.textContent = tt("Not connected"); }
  $("#btn-connect").textContent = st.connected && !st.replay ? tt("Disconnect") : tt("Connect");
  for (const id of ["#conn-type", "#conn-port", "#conn-refresh", "#conn-baud", "#conn-host", "#conn-url"]) $(id).disabled = !!st.connected && !st.replay;
  const modes = (st.modes || []).join(",");
  if (modes !== lastModes) {
    lastModes = modes;
    for (const b of document.querySelectorAll("button[data-mode]")) b.hidden = !!st.modes?.length && !st.modes.includes(b.dataset.mode);
    lastMode = undefined;
    $("#mode-select").innerHTML = (st.modes || []).map((m) => `<option>${esc(m)}</option>`).join("");
  }
  if (st.mode !== lastMode) {          // only when the vehicle changes the mode: the choice of the operator must stay until "Set mode"
    if (st.mode && document.activeElement !== $("#mode-select")) $("#mode-select").value = st.mode;
    lastMode = st.mode;
  }
  const arm = $("#btn-arm");
  arm.textContent = st.armed ? "DISARM" : "ARM";
  arm.classList.toggle("armed", !!st.armed);
}

// ======================================================================= actions
const setMode = (mode) => act(() => api("/api/flight/mode", { method: "POST", body: { mode } }), tt("Mode: {mode}", { mode }));
document.querySelectorAll("[data-mode]").forEach((b) => { b.onclick = () => setMode(b.dataset.mode); });
$("#btn-mode").onclick = () => setMode($("#mode-select").value);
$("#btn-arm").onclick = async () => {
  const arm = !S.st?.armed;
  if (!arm && (S.st?.telemetry?.alt ?? 0) > 1 && !await ask(tt("The vehicle seems to be in the air. Try to DISARM?\n(If it is flying the vehicle refuses; use the separate EMERGENCY STOP button to force the motors off.)"))) return;
  act(() => api("/api/flight/arm", { method: "POST", body: { arm } }), arm ? tt("ARMED") : tt("DISARMED"));
};
// Forced disarm: the vehicle falls. Two steps: confirmation + typing the phrase exactly. A normal DISARM is never escalated to this.
$("#btn-estop").onclick = async () => {
  if (!await ask(tt("EMERGENCY STOP: the motors stop EVEN IN THE AIR and the vehicle falls. Continue?"))) return;
  const PHRASE = "STOP MOTORS";          // the server expects this exact phrase in every language
  const phrase = await askText(tt("To confirm, type exactly: {phrase}", { phrase: PHRASE }));
  if (phrase === null) return;
  act(() => api("/api/flight/emergency-stop", { method: "POST", body: { confirm: phrase.trim() } }), tt("Motors stopped"));
};
$("#btn-takeoff").onclick = () => act(() => api("/api/flight/takeoff", { method: "POST", body: { alt: readSI($("#to-alt")) } }),
  tt("Takeoff: {alt} {unit}", { alt: $("#to-alt").value, unit: uLabel("alt") }));
$("#btn-mission-start").onclick = () => act(() => api("/api/flight/mission/start", { method: "POST" }), tt("Mission started (AUTO)"));
const inAuto = () => (S.st?.mode === "AUTO" ? "" : ` ${tt("— the vehicle flies there when you switch to AUTO")}`);
$("#btn-mission-restart").onclick = () => act(() => api("/api/flight/mission/current", { method: "POST", body: { seq: 1 } }), tt("Mission restarted from point 1") + inAuto());
$("#btn-set-wp").onclick = () => act(() => {
  const seq = Number($("#act-wp").value);
  if (!(seq >= 1)) throw new Error(tt("Read the mission from the vehicle / select a point first"));   // (#12)
  return api("/api/flight/mission/current", { method: "POST", body: { seq } });
},
  tt("Target WP {wp}", { wp: $("#act-wp").value }) + inAuto());
$("#btn-chg-alt").onclick = () => {
  if (S.st?.mode !== "GUIDED") return toast(tt("Altitude can only be changed in Guided mode"), "err");
  act(() => api("/api/flight/altitude", { method: "POST", body: { alt: readSI($("#chg-alt")) } }), tt("Changing altitude"));          // on the way to "Fly here" it goes on to that point
};
$("#btn-chg-spd").onclick = () => {
  const v = readSI($("#chg-spd"));
  if (!(v > 0)) return toast(tt("Enter a positive value"), "err");      // an empty box is not 0 m/s
  act(() => api("/api/flight/speed", { method: "POST", body: { speed: v } }), tt("Speed {spd} {unit}", { spd: $("#chg-spd").value, unit: uLabel("speed") }));
};
$("#btn-clear-trail").onclick = () => clearTrail();
$("#btn-home-here").onclick = async () => { if (await ask(tt("Set the home position to the vehicle's current position?"))) command(179, [1], tt("Home position updated")); };
$("#btn-reboot").onclick = async () => {
  if (S.st?.armed) return toast(tt("Cannot reboot while ARMED"), "err");
  if (await ask(tt("Reboot the autopilot?"))) act(() => api("/api/vehicle/reboot", { method: "POST" }), tt("Rebooting"));
};

// ======================================================================= top menus
const dd = $("#dropdown");
function dropdown(btn, html, onClick) {
  const r = btn.getBoundingClientRect();
  dd.style.left = `${r.left}px`; dd.style.top = `${r.bottom + 4}px`;
  dd.innerHTML = html; dd.classList.remove("hidden");
  dd.onclick = (e) => onClick(e);
}
document.addEventListener("pointerdown", (e) => {
  if (!e.target.closest("#dropdown, #btn-panels, #btn-layouts")) dd.classList.add("hidden");
});
$("#btn-panels").onclick = (e) => {
  const render = () => `<div class="h">${tt("Panels (show / hide)")}</div>` + Object.entries(defs).map(([id, d]) =>
    `<label><input type="checkbox" data-p="${id}" ${ws.isVisible(id) || ws.out[id] ? "checked" : ""}> ${esc(d.title)}${ws.out[id] ? ` <span class="away" title="${tt("In a separate window")}">⧉</span>` : ""}</label>`).join("") + windows.menuHtml() +
    `<div class="sep"></div><div class="h">${tt("Send to background")}</div>` + Object.entries(defs).map(([id, d]) =>
    `<button data-bg="${id}">⛶ ${esc(d.title)}</button>`).join("");
  dropdown(e.currentTarget, render(), (ev) => {
    const p = ev.target.dataset.p, bg = ev.target.dataset.bg, w = ev.target.dataset.w;
    if (w) { windows.menuClick(w); dd.classList.add("hidden"); }
    if (p) ws.setVisible(p, ev.target.checked);
    if (bg) { if (ws.out[bg]) windows.back([bg]); ws.place(bg, "bg"); dd.classList.add("hidden"); }
  });
};
$("#btn-layouts").onclick = (e) => {
  const btn = e.currentTarget;
  if (S.view === "plan") {          // on the plan tab: plan layout profiles
    const { names, active } = settings.planProfiles();
    dropdown(btn, `<div class="h">${tt("Plan layout")}</div>` +
      names.map((n) => `<button data-l="${esc(n)}">${n === active ? "✓ " : ""}${esc(tt(n))}</button>`).join("") +
      `<div class="sep"></div><button data-l="__settings">${tt("⚙ Customise…")}</button>`,
    (ev) => {
      const l = ev.target.dataset.l; if (!l) return;
      dd.classList.add("hidden");
      l === "__settings" ? settings.open("plan") : settings.usePlan(l);
    });
    return;
  }
  const active = settings.dataActive();
  dropdown(btn, `<div class="h">${tt("Preset layouts")}</div>` +
    [...Object.keys(PRESETS), ...settings.dataCustom()].map((n) => `<button data-l="${esc(n)}">${n === active ? "✓ " : ""}${esc(tt(n))}</button>`).join("") +
    `<div class="sep"></div><button data-l="__lock">${ws.locked ? "✓ " : ""}${tt("🔒 Lock the layout")}</button><button data-l="__settings">${tt("⚙ Manage profiles…")}</button><button data-l="__save">${tt("Save layout to file")}</button><button data-l="__load">${tt("Load layout from file")}</button>`,
  (ev) => {
    const l = ev.target.dataset.l; if (!l) return;
    dd.classList.add("hidden");
    if (l === "__settings") settings.open("data");
    else if (l === "__lock") {
      ws.setLock(!ws.locked);
      toast(ws.locked ? tt("Layout locked: the panels cannot be moved or closed by accident") : tt("Layout unlocked"), "ok");
    } else if (l === "__save") {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify(ws.layout, null, 1)], { type: "application/json" }));
      a.download = "gcs-layout.json"; a.click();
    } else if (l === "__load") {
      const inp = document.createElement("input"); inp.type = "file"; inp.accept = ".json";
      inp.onchange = async () => {
        try {
          const lay = JSON.parse(await inp.files[0].text());
          const ok = lay && typeof lay === "object" && !Array.isArray(lay) && Object.values(lay).every((c) => c && typeof c === "object"
            && ["x", "y", "w", "h", "op", "z", "pin"].every((k) => c[k] === undefined || Number.isFinite(c[k])));
          if (!ok) throw new Error();
          ws.undoable(tt("Layout loaded"), () => { ws.layout = { ...ws.layout, ...lay }; ws.apply(); ws.save(); });
        } catch { toast(tt("Invalid layout file"), "err"); }
      };
      inp.click();
    } else settings.useData(l);
  });
};

$("#tabs").onclick = (e) => {
  const v = e.target.closest("button")?.dataset.view; if (!v) return;
  setView(v);
};
function setView(v) {
  S.view = v;
  for (const b of $("#tabs").querySelectorAll("button")) b.classList.toggle("on", b.dataset.view === v);
  // Plan tab: only the map + right action box + WP table below (other windows are hidden, their layout is kept)
  $("#ws").classList.toggle("plan-mode", v === "plan");
  $("#ws").classList.toggle("params-mode", v === "params");
  $("#ws").classList.toggle("rc-mode", v === "rc");
  $("#ws").classList.toggle("logs-mode", v === "logs");
  $("#btn-panels").disabled = v !== "data";
  $("#btn-layouts").disabled = v === "params" || v === "rc" || v === "logs";
  if (v === "params") params.show();
  if (v === "rc") rc.show();
  if (v === "logs") hooks.logsShow?.();
  settings.applyPlan();
  history.replaceState(null, "", v === "data" ? location.pathname : `#${v}`);
  map.getContainer().style.cursor = v === "plan" ? "crosshair" : "";
  plan.render();
  hooks.view?.();          // geofence/rally layer (editable only on the plan screen)
}

// Connection box (like Mission Planner): type + port/address + baud
const CONN_DEF = { type: "udpin", port: "", baud: 57600, host: { udpin: "127.0.0.1:14551", udpout: "127.0.0.1:14550", tcp: "127.0.0.1:5760" }, url: "udpin:127.0.0.1:14551" };
const savedConn = loadJSON("gcs-conn", {});
let conn = { ...CONN_DEF, ...(savedConn && typeof savedConn === "object" && !Array.isArray(savedConn) ? savedConn : {}) };
if (typeof conn.host !== "object" || !conn.host) conn.host = { ...CONN_DEF.host };
function connUi() {
  const t = $("#conn-type").value;
  $("#conn-port").classList.toggle("hidden", t !== "serial"); $("#conn-refresh").classList.toggle("hidden", t !== "serial");
  $("#conn-baud").classList.toggle("hidden", t !== "serial");
  $("#conn-host").classList.toggle("hidden", !["udpin", "udpout", "tcp"].includes(t));
  $("#conn-url").classList.toggle("hidden", t !== "url");
  if (["udpin", "udpout", "tcp"].includes(t)) $("#conn-host").value = conn.host[t] || CONN_DEF.host[t];
}
function connTarget() {
  const t = $("#conn-type").value, host = $("#conn-host").value.trim();
  if (t === "serial") {
    if (!$("#conn-port").value) throw new Error(tt("Select a serial port (plug in the autopilot over USB or rescan with ⟳)"));
    return { url: $("#conn-port").value, baud: Number($("#conn-baud").value) };
  }
  if (t === "url") return { url: $("#conn-url").value.trim(), baud: Number($("#conn-baud").value) };
  if (!/^[\w.\-]+:\d{1,5}$/.test(host)) throw new Error(tt("Enter as address:port (e.g. 0.0.0.0:14550)"));
  return { url: `${t}:${host}`, baud: 115200 };
}
function saveConn() {
  const t = $("#conn-type").value;
  conn = { ...conn, type: t, port: $("#conn-port").value || conn.port, baud: Number($("#conn-baud").value), url: $("#conn-url").value.trim() };
  if (conn.host && ["udpin", "udpout", "tcp"].includes(t)) conn.host[t] = $("#conn-host").value.trim();
  saveJSON("gcs-conn", conn);
}
async function scanPorts() {
  let ports = [];
  try { ports = await api("/api/vehicle/ports"); } catch {}
  $("#conn-port").innerHTML = ports.length
    ? ports.map((p) => `<option value="${esc(p.device)}" data-hint="${esc(p.hint || "")}" ${p.device === conn.port ? "selected" : ""}>${esc(p.device)}${p.hint ? ` · ${esc({ autopilot: tt("autopilot"), telemetry: tt("telemetry") }[p.hint] ?? p.hint)}` : ""} — ${esc(p.description)}</option>`).join("")
    : `<option value="">${tt("No port found")}</option>`;
}
function loadConn() {
  const legacy = localStorage.getItem("gcs-conn-url");
  if (legacy && !localStorage.getItem("gcs-conn")) { conn.type = "url"; conn.url = legacy; }
  $("#conn-type").value = ["serial", "udpin", "udpout", "tcp", "url"].includes(conn.type) ? conn.type : "udpin";
  $("#conn-baud").value = String(conn.baud || 57600);
  $("#conn-url").value = conn.url || CONN_DEF.url;
  connUi(); scanPorts();
}
$("#conn-type").onchange = () => { connUi(); if ($("#conn-type").value === "serial") scanPorts(); };
$("#conn-refresh").onclick = () => scanPorts();
$("#conn-port").onchange = () => {    // like MP: suggest the typical baud rate
  const p = $("#conn-port").selectedOptions[0]?.dataset.hint || "";
  if (p.includes("autopilot")) $("#conn-baud").value = "115200"; else if (p.includes("telemetry")) $("#conn-baud").value = "57600";
};

$("#btn-connect").onclick = async () => {
  const btn = $("#btn-connect");
  if (S.st?.connected && !S.st.replay) {
    if (S.st.armed && !S.st.simulated && !await ask(tt("The vehicle is ARMED. Without this ground station there are no commands and no warnings, and its GCS failsafe may act (RTL or landing). Disconnect?"))) return;
    try { await api("/api/vehicle/disconnect", { method: "POST" }); } catch (e) { toast(e.message, "err"); }
    return;
  }
  btn.disabled = true; btn.textContent = tt("Connecting…");
  try {
    const c = connTarget();
    await api("/api/vehicle/connect", { method: "POST", body: c, timeout: 30000 });
    saveConn();
    S.trail = []; trailLine.setLatLngs([]); centered = false;
    toast(tt("Connected"), "ok");
  } catch (e) { toast(e.message, "err"); }
  btn.disabled = false;
};

// ======================================================================= modules
const ctxObj = { S, map, ws, api, act, toast, command, hooks, fmtN, isPlanView: () => S.view === "plan", measureFrom: (ll) => measureFrom(ll) };
const plan = initPlan(ctxObj);
const geo = initGeo(ctxObj);
hooks.view = () => geo.onView();
hooks.logsShow = () => logs.show();
const params = initParams(ctxObj);
const rc = initRc(ctxObj);
const logs = initLogs(ctxObj);
const panels = initPanels(ctxObj);
const newTrail = () => { S.trail = []; trailLine.setLatLngs([]); centered = false; };
const replay = initReplay({ S, toast, onOpen: () => { newTrail(); if (S.view === "logs" && S.st?.replay === null) setView("data"); } });
hooks.recordings = () => replay.list();
const simulator = initSimulator({ error: (m) => toast(m, "err"), started: newTrail });
const traffic = initTraffic({ S, map });
// The operator is told when somebody starts waiting for control
let waiting = 0;
operator.onChange = (o) => {
  const n = o.you === "operator" ? o.waiting.length : 0;
  if (n > waiting) toast(tt("{name} is waiting for control (Settings > Security)", { name: o.waiting[n - 1].name }));
  waiting = n;
};
// An observer sees the mission that was last read or written by the operator
const watched = OBSERVER ? L.polyline([], { color: "#ffd400", weight: 2 }).addTo(map) : null;
async function watchMission() {
  try {
    const { items } = await api("/api/flight/mission");
    watched.setLatLngs(items.filter((i) => i.lat || i.lon).map((i) => [i.lat, i.lon]));
  } catch {}
}

// ======================================================================= loop
let tick = 0;
let polling = false;
/** One part of the screen that fails must not stop the others: the map, the warnings and the horizon go on. */
function safely(part) { try { part(); } catch (e) { console.error(e); } }
async function poll() {
  if (polling) return;            // requests must not overlap (slow server / suspended PC)
  polling = true;
  const sent = performance.now();          // the age counts from the request: the answer may lie around while a question is open
  try { S.st = await api(stateUrl(), { timeout: 1000 }); S.lastOk = sent; S.refused = false; }
  catch (e) {
    S.refused = e.status === 423 || e.status === 401;          // the server answers, but we are not admitted
    if (S.refused) { S.st = null; S.lastOk = performance.now(); }
   /* show the last data as stale, do not allow commands */ }
  finally { polling = false; }
  for (const part of [renderLink, alarms.update, renderStatus, renderSigning, replay.onTelemetry, traffic.onTelemetry, updateMap,
    () => ws.isVisible("quick") && renderQuick(), () => ws.isVisible("msgs") && renderMsgs(), plan.onTelemetry,
    ...(OBSERVER ? [] : [params.onTelemetry, rc.watch])]) safely(part);      // params, rc on every view: pending changes must not go to another vehicle
  if (S.refused) return;
  if (OBSERVER && tick % 30 === 0) watchMission();
  if (++tick % (S.view === "rc" ? 1 : 3) === 0 && !S.statusBusy) {      // on the radio screen, channels every round
    S.statusBusy = true;
    try { S.status = await api("/api/flight/status", { timeout: 2000 }); } catch {} finally { S.statusBusy = false; }
    panels.onStatus();
    if (S.view === "rc") rc.onTelemetry();
    if (S.view === "logs") logs.onTelemetry();
  }
}

/** Packets with a bad signature within the last 30 s. The counter alone kept the warning on the screen until the next connection. */
const bad = { n: 0, at: -Infinity };
function forged(st) {
  const n = (st.connected && st.signing?.bad_signatures) || 0;
  if (n > bad.n) bad.at = performance.now();
  bad.n = n;
  return n > 0 && performance.now() - bad.at < 30000;
}

// Connection/staleness banner: server unreachable, vehicle link lost or stale view
function renderLink() {
  const age = S.lastOk ? (performance.now() - S.lastOk) / 1000 : Infinity;
  const st = S.st || {}, old = oldValues(st), never = oldValues(st, true);
  let msg = "", cls = "warn";
  if (age > 1.5) { msg = `${tt("GCS SERVER UNREACHABLE — the data is")} ${isFinite(age) ? age.toFixed(0) + " " + tt("s") : ""} ${tt("old. Commands are disabled.")}`; cls = "crit"; }
  else if (S.refused) msg = "";
  else if (!mainAlive()) { msg = tt("The main flight screen is closed: this window alone does not count as an operator"); cls = "crit"; }
  else if (st.connected === false && st.link_age_s != null) { msg = tt("VEHICLE LINK LOST — last data {link_age_s} s ago", { link_age_s: st.link_age_s.toFixed(0) }); cls = "crit";
    if (st.signing?.mismatch) msg += ` · ${tt("Packets arrive, but they are not signed with the key stored here: another vehicle with this ID, or signing was changed on it. See Settings > Security")}`; }
  else if (st.replay) msg = "";
  else if (old) { msg = tt("OLD DATA: {what} — the vehicle has sent nothing new for {age} s", { what: old.what, age: old.age.toFixed(0) }); cls = "crit"; }
  else if (st.connected && st.signing?.vehicle_signed && !st.signing?.key_stored) {
    msg = tt("The vehicle uses MAVLink signing but this computer has no key for it: your commands (except over USB) are rejected"); cls = "crit"; }
  else if (st.connected && st.signing?.active && !st.signing?.vehicle_signed)
    msg = tt("A signing key exists but the vehicle sends unsigned packets — signing may have been turned off on the vehicle");
  else if (st.connected && st.link?.flooding) msg = tt("Packet flood on the vehicle link: frequent telemetry is being dropped");
  else if (st.connected && st.recording?.error) msg = tt("Telemetry recording stopped: {error}", { error: st.recording.error });
  else {                                 // the first one must not hide the second
    const notes = [];
    if (forged(st)) notes.push(tt("{bad_signatures} packets with a bad signature rejected — a sender on the link is fake or uses the wrong key", { bad_signatures: st.signing.bad_signatures }));
    if (st.other_vehicles?.length) notes.push(tt("More than one vehicle on this link: this screen controls the vehicle with ID {n}, not {others}", { n: st.system_id, others: st.other_vehicles.join(", ") }));
    if (st.other_gcs?.length) notes.push(`${tt("Another GCS is on the link (sysid")} ${st.other_gcs.join(", ")}${tt(") — commands may conflict")}`);
    if (st.other_gcs?.includes(254)) notes.push(tt("A second copy of this program is connected: the vehicle does not notice when only one of the two closes"));
    if (never) notes.push(tt("Not received from the vehicle so far: {what}. It is asked for again; until then there is no alarm for it", { what: never.what }));
    if (st.connected && st.params_loading) notes.push(tt("Loading parameters — ARM/takeoff/writing are on hold"));
    else if (st.connected && st.params_complete === false) notes.push(tt("The parameter list is incomplete: limits of the vehicle cannot be checked. Load it again under PARAMETERS"));
    else if (st.connected && st.gcs_failsafe && !st.gcs_failsafe.enabled)
      notes.push(tt("GCS failsafe is OFF on the vehicle (FS_GCS_ENABLE=0): the vehicle does not react if this screen/link is lost"));
    else if (st.connected && st.gcs_failsafe && !st.gcs_failsafe.watches_us)
      notes.push(tt("GCS failsafe watches the station with ID {watched_sysid}, this GCS is {our_sysid}: the vehicle will not notice if this screen closes", { watched_sysid: st.gcs_failsafe.watched_last > st.gcs_failsafe.watched_sysid ? `${st.gcs_failsafe.watched_sysid}–${st.gcs_failsafe.watched_last}` : st.gcs_failsafe.watched_sysid ?? "?", our_sysid: st.gcs_failsafe.our_sysid }));
    msg = notes.join(" · ");
  }
  simulator.show(st.simulated);
  const el = $("#link-banner");
  el.textContent = msg; el.className = `link-banner ${cls}`; el.hidden = !msg;
  document.body.classList.toggle("stale", age > 1.5);
  // also after Disconnect: the values of the last vehicle stay on the screen, but they are not the present
  document.body.classList.toggle("lost", (st.connected === false && (st.link_age_s != null || Object.keys(st.telemetry || {}).length > 0)) || !!old?.picture);
}

// MAVLink2 signing state: badge + click to turn on/off
function renderSigning() {
  const sg = S.st?.connected ? S.st.signing : null;
  const b = $("#sig-pill");
  b.hidden = !sg;
  if (!sg) return;
  if (sg.active && sg.vehicle_signed) { b.className = "pill on"; b.textContent = tt("🔒 Signed"); }
  else if (sg.vehicle_signed && !sg.key_stored) { b.className = "pill armed"; b.textContent = tt("🔒 No key"); }
  else if (sg.active && !sg.vehicle_signed) { b.className = "pill busy"; b.textContent = tt("🔓 Vehicle unsigned"); }
  else { b.className = "pill off"; b.textContent = tt("🔓 Unsigned"); }
  b.title = tt("MAVLink2 signing · unsigned packets rejected: {rejected} · bad signatures: {bad_signatures}", { rejected: sg.rejected, bad_signatures: sg.bad_signatures });
}
$("#sig-pill").onclick = () => settings.open("security");

// Warn if the tab/browser is closed while the vehicle is ARMED (heartbeat stops within ~3 s of closing → GCS failsafe on the vehicle)
window.addEventListener("beforeunload", (e) => {
  if (OBSERVER || POPUP || S.st?.replay) return;
  if (S.st?.armed || params.pendingCount()) { e.preventDefault(); e.returnValue = ""; }   // ARMED or unwritten parameters
});
// Refresh at once when the tab comes back from the background; until then the view counts as stale
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });

function frame() {
  requestAnimationFrame(frame);          // first: an error while drawing must not freeze the horizon for good
  safely(() => ws.isVisible("hud") && drawHUD(S.st?.telemetry, S.st || {}));
  safely(() => panels.onFrame?.());
}

(async function main() {
  loadConn();
  await plan.init();
  const fromAddress = () => { const v = location.hash.slice(1) || "data"; if (!POPUP && v !== S.view && ["data", "plan", "params", "rc", "logs"].includes(v)) setView(v); };
  fromAddress(); addEventListener("hashchange", fromAddress);       // an edited address or a bookmark, without a new page load
  await poll();
  every(150, poll);
  requestAnimationFrame(frame);
})();

// redraw when the unit changes
window.addEventListener("gcs-units", () => { renderQuick(); plan.render(); geo.render(); updateMap(); });

showVersion();
