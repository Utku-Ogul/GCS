// GCS uçuş ekranı: pencere sistemi + HUD + harita + göstergeler + eylemler
import { showVersion } from "./version.js";
import { $, esc, api, setViewState, loadJSON, saveJSON } from "./util.js";
import { Workspace, PRESETS } from "./widgets.js";
import { initPlan } from "./plan.js";
import { initGeo } from "./geo.js";
import { initPanels } from "./panels.js";
import { initSettings } from "./settings.js";
import { initParams } from "./params.js";
import { initRc } from "./rc.js";
import { initLogs } from "./logs.js";
import { U, label as uLabel, fmtU, fmtDist, readSI, toDisp, initUnits } from "./units.js";
initUnits();

export const fmtN = (v, d = 1) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(d));

const S = { view: "data", st: null, trail: [], following: true, status: {}, lastOk: 0 };
// Sunucuya operatörün gördüğü mod + telemetri yaşı gönderilir; bayat görüntüyle verilen komut reddedilir
setViewState(() => ({ mode: S.st?.mode, ageMs: S.lastOk ? performance.now() - S.lastOk : null }));

// ======================================================================= yardımcılar
function toast(text, cls = "") {
  const el = $("#toast");
  el.textContent = text; el.className = `toast ${cls}`;
  clearTimeout(toast._t); toast._t = setTimeout(() => el.classList.add("hidden"), 4500);
}
async function act(fn, okText) {
  try {
    const r = await fn();
    toast(typeof r === "string" ? r : okText || "Tamam", "ok");
    return r;
  } catch (e) { toast(e.message, "err"); }
}
const command = (cmd, params = [], okText) =>
  act(() => api("/api/flight/command", { method: "POST", body: { command: cmd, params } }), okText);

// ======================================================================= pencereler
const defs = {};
for (const el of document.querySelectorAll("#panel-src > [data-panel]")) {
  defs[el.dataset.panel] = { title: el.dataset.title, el };
}
const hooks = { resize: {}, show: {} };
const ws = new Workspace($("#ws"), defs, (id) => {
  hooks.resize[id]?.();
});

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
  const clear = !!ws.cfg("hud").clear;          // kamera üstünde bindirme modu: gök/yer boyanmaz
  const cx = W / 2, cy = H / 2;
  const roll = (t.roll || 0) * Math.PI / 180, pitch = t.pitch || 0;
  const ppd = H / 45;

  g.save();
  g.translate(cx, cy); g.rotate(-roll); g.translate(0, pitch * ppd);
  if (!clear) {
    g.globalAlpha = ws.cfg("hud").op ?? 1;       // pencere saydamlığı gök/yer boyasına da uygulanır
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
  g.shadowColor = "#000"; g.shadowBlur = clear ? 3 : 0;

  const R = Math.min(W, H) * 0.38;
  g.strokeStyle = "#fff"; g.lineWidth = 1.5;
  g.beginPath(); g.arc(cx, cy, R, (-150) * Math.PI / 180, (-30) * Math.PI / 180); g.stroke();
  for (const a of [-60, -45, -30, -20, -10, 0, 10, 20, 30, 45, 60]) {
    const r2 = R + (a % 30 === 0 ? 12 : 7), ang = (a - 90) * Math.PI / 180;
    g.beginPath(); g.moveTo(cx + R * Math.cos(ang), cy + R * Math.sin(ang)); g.lineTo(cx + r2 * Math.cos(ang), cy + r2 * Math.sin(ang)); g.stroke();
  }
  g.save(); g.translate(cx, cy); g.rotate(-roll);
  g.fillStyle = "#ffd400"; g.beginPath(); g.moveTo(0, -R + 2); g.lineTo(-7, -R + 14); g.lineTo(7, -R + 14); g.fill();
  g.restore();

  g.strokeStyle = "#ffd400"; g.lineWidth = 4; g.lineCap = "round";
  g.beginPath(); g.moveTo(cx - 70, cy); g.lineTo(cx - 25, cy); g.lineTo(cx - 12, cy + 10);
  g.moveTo(cx + 70, cy); g.lineTo(cx + 25, cy); g.lineTo(cx + 12, cy + 10); g.stroke();
  g.fillStyle = "#ffd400"; g.beginPath(); g.arc(cx, cy, 3, 0, 7); g.fill();

  const hdg = t.heading ?? t.yaw ?? 0;
  if (!clear) { g.fillStyle = "rgba(0,0,0,.45)"; g.fillRect(0, 0, W, 26); }
  g.save(); g.beginPath(); g.rect(0, 0, W, 26); g.clip();
  g.fillStyle = "#fff"; g.strokeStyle = "#fff"; g.lineWidth = 1; g.font = "12px system-ui"; g.textAlign = "center";
  const pph = W / 90;
  for (let h = Math.floor(hdg - 50); h <= hdg + 50; h++) {
    if (h % 5) continue;
    const x = cx + (h - hdg) * pph, hh = ((h % 360) + 360) % 360;
    g.beginPath(); g.moveTo(x, 26); g.lineTo(x, h % 10 ? 21 : 17); g.stroke();
    if (h % 30 === 0) g.fillText({ 0: "K", 90: "D", 180: "G", 270: "B" }[hh] ?? String(hh), x, 9);
  }
  g.restore();
  g.fillStyle = "#000"; g.fillRect(cx - 22, 26, 44, 18); g.fillStyle = "#fff"; g.font = "bold 13px system-ui";
  g.textAlign = "center"; g.fillText(String(Math.round(hdg)).padStart(3, "0"), cx, 36);
  // hedef WP yönü
  if (t.target_bearing != null && st.mode === "AUTO") {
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
  box(6, "YER HIZI", fmtU("speed", t.groundspeed), uLabel("speed"), "left");
  box(W - 84, "İRTİFA", fmtU("alt", t.alt), uLabel("alt"), "right");
  g.fillStyle = "#fff"; g.font = "12px system-ui"; g.textAlign = "right";
  g.fillText(`↕ ${fmtU("vs", t.climb, U.vs === "fpm" ? 0 : 1)} ${uLabel("vs")}`, W - 8, cy + 38);
  if (st.mode === "AUTO" && t.wp_dist != null) { g.textAlign = "left"; g.fillText(`WP${t.wp_current ?? ""} ${fmtDist(t.wp_dist)}`, 8, cy + 38); }

  const warns = [];
  if (st.connected) {
    if (t.ekf_ok === false) warns.push("EKF HATASI");
    if ((t.fix ?? 0) < 3 && t.fix != null) warns.push("GPS YOK");
    if (t.battery != null && t.battery < 20) warns.push("DÜŞÜK BATARYA");
    if (st.link_age_s > 2) warns.push("TELEMETRİ GECİKİYOR");
  }
  if (warns.length) {
    g.font = "bold 15px system-ui"; g.textAlign = "center";
    const txt = warns.join(" · "), tw = g.measureText(txt).width + 16;
    if (Math.floor(performance.now() / 600) % 2 === 0) {          // MP gibi yanıp söner
      g.fillStyle = "rgba(198,40,40,.85)"; g.fillRect(cx - tw / 2, cy + 48, tw, 22);
      g.fillStyle = "#fff"; g.fillText(txt, cx, cy + 64);
    }
  }
  if (!clear) { g.fillStyle = "rgba(0,0,0,.55)"; g.fillRect(0, H - 40, W, 40); }
  g.textAlign = "left"; g.font = "bold 16px system-ui";
  g.fillStyle = st.armed ? "#ff6b6b" : "#3ecf8e";
  g.fillText(st.connected ? (st.armed ? "ARMED" : "DISARMED") : "BAĞLANTI YOK", 8, H - 26);
  g.fillStyle = "#fff"; g.fillText(st.mode || "—", 8, H - 9);
  g.textAlign = "right"; g.font = "13px system-ui";
  const bat = t.voltage != null ? `${fmtN(t.voltage, 2)} V  ${fmtN(t.current, 1)} A  ${t.battery ?? "—"}%` : "Batarya —";
  g.fillStyle = t.battery != null && t.battery < 25 ? "#ff6b6b" : "#fff"; g.fillText(bat, W - 8, H - 26);
  const fixName = ["Yok", "Yok", "2D", "3D", "DGPS", "RTK Float", "RTK Fixed"][t.fix ?? 0] || "?";
  g.fillStyle = (t.fix ?? 0) >= 3 ? "#fff" : "#f2b84b";
  g.fillText(`GPS ${fixName}  ${t.sats ?? "—"} uydu  HDOP ${fmtN(t.hdop, 1)}`, W - 8, H - 9);
  g.shadowBlur = 0;
}

// ======================================================================= harita
const map = L.map("map", { zoomControl: true }).setView([39.925, 32.837], 16);
const sat = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
  { maxZoom: 21, maxNativeZoom: 19, attribution: "Esri World Imagery" }).addTo(map);
const osm = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 21, maxNativeZoom: 19, attribution: "© OpenStreetMap" });
L.control.layers({ "Uydu": sat, "Harita": osm }, {}, { position: "topright" }).addTo(map);
L.control.scale({ imperial: false }).addTo(map);
hooks.resize.map = () => map.invalidateSize();
new ResizeObserver(() => map.invalidateSize()).observe($("#map"));
const settings = initSettings({ ws, defs, PRESETS, map, toast, view: () => S.view });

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
  else if (map.hasLayer(homeMarker)) homeMarker.remove();          // başka araca bağlanınca eski ev kalmasın (#13)
  $("#map-overlay").innerHTML = t.lat != null ? `
    <span class="chip">${fmtN(t.lat, 7)}, ${fmtN(t.lon, 7)}</span>
    ${t.home_dist != null ? `<span class="chip">Eve ${fmtDist(t.home_dist)}</span>` : ""}
    <span class="chip">${fmtU("alt", t.alt)} ${uLabel("alt")} · ${fmtU("speed", t.groundspeed)} ${uLabel("speed")}</span>
    ${!S.following ? `<span class="chip" style="pointer-events:auto;cursor:pointer" id="follow">⌖ Aracı takip et</span>` : ""}` : "";
  const f = $("#follow"); if (f) f.onclick = () => { S.following = true; updateMap(); };
}

// sağ tık menüsü
const ctx = $("#ctx");
function placeCtx(p) {          // menü harita alanından taşmasın (altta tablo, sağda kutu)
  const mc = map.getContainer(), W = mc.clientWidth, H = mc.clientHeight;
  const w = ctx.offsetWidth, h = ctx.offsetHeight;
  ctx.style.left = `${Math.max(4, Math.min(p.x, W - w - 4))}px`;
  ctx.style.top = `${Math.max(4, p.y + h > H - 4 ? p.y - h : p.y)}px`;
  ctx.style.maxHeight = `${H - 8}px`; ctx.style.overflowY = "auto";
}
map.on("contextmenu", (e) => {
  const p = e.containerPoint;
  ctx.style.left = `${p.x}px`; ctx.style.top = `${p.y}px`;
  if (S.view === "plan") {
    const m = plan.ctxMenu(e.latlng);
    ctx.innerHTML = `<div class="h">${e.latlng.lat.toFixed(7)}, ${e.latlng.lng.toFixed(7)}</div>${m.html}`;
    ctx.classList.remove("hidden"); placeCtx(p);
    ctx.onclick = (ev) => { const a = ev.target.closest("button")?.dataset.a; ctx.classList.add("hidden"); if (a) m.run(a); };
    return;
  }
  ctx.innerHTML = `<div class="h">${e.latlng.lat.toFixed(7)}, ${e.latlng.lng.toFixed(7)}</div>
    <button data-a="goto">✈ Buraya uç (Guided)</button>
    <button data-a="gotoalt">✈ Buraya uç — irtifa seç…</button>
    <button data-a="wp">＋ Görev noktası ekle</button>
    <button data-a="roi">◎ Buraya bak (ROI)</button>
    <button data-a="home">⌂ Evi buraya ayarla</button>
    <button data-a="copy">⧉ Koordinatı kopyala</button>
    <button data-a="measure">📏 Mesafe ölç (buradan)</button>
    <button data-a="cleartrail">⌫ Uçuş izini temizle</button>`;
  ctx.classList.remove("hidden"); placeCtx(p);
  ctx.onclick = async (ev) => {
    const a = ev.target.dataset.a; ctx.classList.add("hidden");
    const { lat, lng } = e.latlng;
    if (a === "goto" || a === "gotoalt") {
      const cur = Number(S.st?.telemetry?.alt);
      let alt = cur > 2 ? cur : readSI($("#to-alt"));
      if (a === "gotoalt") {
        const v = Number(prompt(`Hedef irtifa (${uLabel("alt")}, eve göre):`, toDisp("alt", alt).toFixed(0)));
        alt = v / (toDisp("alt", 1) || 1);
        if (!(alt > 0 && alt <= 1000)) return toast("Geçersiz irtifa", "err");
      }
      const tl = S.st?.telemetry;
      if (tl?.lat == null || tl?.lon == null) return toast("Aracın konumu yok — önce GPS konumu gelmeli", "err");   // (#14)
      targetLine.setLatLngs([[tl.lat, tl.lon], [lat, lng]]);
      act(() => api("/api/flight/goto", { method: "POST", body: { lat, lon: lng, alt } }), `Hedefe gidiliyor (${fmtU("alt", alt, 0)} ${uLabel("alt")})`);
    }
    if (a === "wp") plan.addAt(e.latlng);
    if (a === "roi") command(195, [0, 0, 0, 0, lat, lng, 0], "ROI ayarlandı");      // DO_SET_ROI_LOCATION
    if (a === "home" && confirm("Ev (RTL) konumu buraya ayarlansın mı?")) command(179, [0, 0, 0, 0, lat, lng, S.st?.home?.alt ?? 0], "Ev konumu ayarlandı");
    if (a === "copy") navigator.clipboard?.writeText(`${lat.toFixed(7)}, ${lng.toFixed(7)}`);
    if (a === "measure") measureFrom(e.latlng);
    if (a === "cleartrail") clearTrail();
  };
});
map.on("click", () => {
  // menüyü kapatan tık plan ekranında nokta eklemesin (#4)
  if (!ctx.classList.contains("hidden")) { S.ctxClosed = true; setTimeout(() => { S.ctxClosed = false; }); }
  ctx.classList.add("hidden");
});

// Mesafe ölçme (MP "Measure Distance"): başlangıçtan imlece canlı çizgi, tıklayınca sabitlenir; Esc / tekrar tık siler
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
  toast("Ölçmek için hedefe tıklayın (Esc: iptal)", "ok");
}
map.on("click", (e) => {
  if (!S.measure) return;
  if (S.measure.active) { measureMove(e); S.measure.active = false; map.off("mousemove", measureMove); }
  else { measureEnd(); S.measure = { done: true }; setTimeout(() => { S.measure = null; }); }   // bu tık nokta eklemesin
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && S.measure) measureEnd(); });
function clearTrail() { S.trail = []; trailLine.setLatLngs([]); toast("Uçuş izi temizlendi", "ok"); }

// ======================================================================= hızlı göstergeler
const QUICK_DEFAULT = ["alt", "groundspeed", "climb", "yaw", "home_dist", "wp_dist", "voltage", "current", "battery", "sats", "hdop", "throttle"];
const QUICK_META = {
  alt: ["İrtifa", "m", 1], groundspeed: ["Yer hızı", "m/s", 1], airspeed: ["Hava hızı", "m/s", 1], climb: ["Dikey hız", "m/s", 1],
  yaw: ["Yön", "°", 0], home_dist: ["Eve mesafe", "m", 0], wp_dist: ["WP mesafe", "m", 0], wp_current: ["Hedef WP", "", 0],
  voltage: ["Gerilim", "V", 2], current: ["Akım", "A", 1], battery: ["Batarya", "%", 0], sats: ["Uydu", "", 0],
  hdop: ["HDOP", "", 2], throttle: ["Gaz", "%", 0], roll: ["Roll", "°", 1], pitch: ["Pitch", "°", 1], alt_amsl: ["İrtifa (MSL)", "m", 1],
  rssi: ["RSSI", "", 0],
};
// bozuk kayıt ekranı çökertmesin (#8)
let quickFields = (() => { const q = loadJSON("gcs-quick", null); return Array.isArray(q) && q.every((x) => typeof x === "string") ? q : [...QUICK_DEFAULT]; })();

function quickValue(key) {
  if (key.includes(".")) return { label: key, unit: "", val: fmtN(S.status[key], 2) };
  const [label, unit, d] = QUICK_META[key] || [key, "", 2];
  const t = S.st?.telemetry || {};
  const kind = { alt: "alt", alt_amsl: "alt", groundspeed: "speed", airspeed: "speed", climb: "vs", home_dist: "dist", wp_dist: "dist" }[key];
  if (kind) return { label, unit: uLabel(kind), val: fmtU(kind, t[key], kind === "dist" || U[kind] === "fpm" ? 0 : d) };
  return { label, unit, val: t[key] === undefined || t[key] === null ? "—" : typeof t[key] === "number" ? fmtN(t[key], d) : t[key] };
}
function renderQuick() {
  const t = S.st?.telemetry || {};
  $("#quick").innerHTML = quickFields.map((k, i) => {
    const q = quickValue(k);
    let cls = "";
    if (k === "battery" && t.battery != null) cls = t.battery < 20 ? "err" : t.battery < 35 ? "warn" : "ok";
    if (k === "sats") cls = (t.fix ?? 0) >= 3 ? "ok" : "warn";
    if (k === "hdop" && t.hdop > 2) cls = "warn";
    return `<div class="q ${cls}" data-i="${i}" title="Çift tık: değiştir"><div class="l">${esc(q.label)}</div><div class="v">${q.val}<span class="u">${q.unit}</span></div></div>`;
  }).join("");
}
$("#quick").addEventListener("dblclick", (e) => {
  const i = e.target.closest(".q")?.dataset.i; if (i === undefined) return;
  const options = [...Object.keys(QUICK_META), ...Object.keys(S.status)];
  const cur = quickFields[+i];
  const v = prompt(`Gösterilecek değer (ör. ${Object.keys(QUICK_META).slice(0, 6).join(", ")} veya VIBRATION.vibration_x). Silmek için boş bırakın:`, cur);
  if (v === null) return;
  if (!v.trim()) quickFields.splice(+i, 1);
  else if (options.includes(v.trim())) quickFields[+i] = v.trim();
  else return toast(`Bilinmeyen değer: ${v}`, "err");
  localStorage.setItem("gcs-quick", JSON.stringify(quickFields));
  renderQuick();
});

// ======================================================================= mesajlar, durum
function renderMsgs() {
  const m = S.st?.messages || [];
  $("#msgs").innerHTML = m.slice().reverse().map((x) =>
    `<div class="${x.sev}"><span class="t">${new Date(x.t * 1000).toLocaleTimeString()}</span>${esc(x.text)}</div>`).join("");
}

let lastModes = "";
function renderStatus() {
  const st = S.st || {};
  const pill = $("#veh-pill");
  if (st.connected) { pill.className = `pill ${st.armed ? "armed" : "on"}`; pill.textContent = `${st.armed ? "ARM" : "Bağlı"} · ${st.mode || "?"} · ArduCopter ${st.firmware || ""}`; }
  else { pill.className = "pill off"; pill.textContent = "Bağlı değil"; }
  $("#btn-connect").textContent = st.connected ? "Kes" : "Bağlan";
  for (const id of ["#conn-type", "#conn-port", "#conn-refresh", "#conn-baud", "#conn-host", "#conn-url"]) $(id).disabled = !!st.connected;
  const modes = (st.modes || []).join(",");
  if (modes !== lastModes) {
    lastModes = modes;
    $("#mode-select").innerHTML = (st.modes || []).map((m) => `<option>${esc(m)}</option>`).join("");
  }
  if (st.mode && document.activeElement !== $("#mode-select")) $("#mode-select").value = st.mode;
  const arm = $("#btn-arm");
  arm.textContent = st.armed ? "DISARM" : "ARM";
  arm.classList.toggle("armed", !!st.armed);
}

// ======================================================================= eylemler
const setMode = (mode) => act(() => api("/api/flight/mode", { method: "POST", body: { mode } }), `Mod: ${mode}`);
document.querySelectorAll("[data-mode]").forEach((b) => { b.onclick = () => setMode(b.dataset.mode); });
$("#btn-mode").onclick = () => setMode($("#mode-select").value);
$("#btn-arm").onclick = () => {
  const arm = !S.st?.armed;
  if (!arm && (S.st?.telemetry?.alt ?? 0) > 1 && !confirm("Araç havada görünüyor. DISARM denensin mi?\n(Uçuştaysa araç reddeder; motorları zorla durdurmak için ayrı ACİL DURDUR düğmesini kullanın.)")) return;
  act(() => api("/api/flight/arm", { method: "POST", body: { arm } }), arm ? "ARM edildi" : "DISARM edildi");
};
// Zorlamalı disarm: araç düşer. İki adım: onay + ifadeyi aynen yazma. Normal DISARM asla buna yükseltilmez.
$("#btn-estop").onclick = () => {
  if (!confirm("ACİL DURDUR: motorlar HAVADA DA durur ve araç düşer. Devam?")) return;
  const phrase = prompt("Onaylamak için aynen yazın: MOTORLARI DURDUR");
  if (phrase === null) return;
  act(() => api("/api/flight/emergency-stop", { method: "POST", body: { confirm: phrase.trim() } }), "Motorlar durduruldu");
};
$("#btn-takeoff").onclick = () => act(() => api("/api/flight/takeoff", { method: "POST", body: { alt: readSI($("#to-alt")) } }),
  `Kalkış: ${$("#to-alt").value} ${uLabel("alt")}`);
$("#btn-mission-start").onclick = () => act(() => api("/api/flight/mission/start", { method: "POST" }), "Görev başlatıldı (AUTO)");
$("#btn-mission-restart").onclick = () => act(() => api("/api/flight/mission/current", { method: "POST", body: { seq: 1 } }), "Görev 1. noktadan");
$("#btn-set-wp").onclick = () => act(() => {
  const seq = Number($("#act-wp").value);
  if (!(seq >= 1)) throw new Error("Önce görev planını araçtan okuyun / bir nokta seçin");   // (#12)
  return api("/api/flight/mission/current", { method: "POST", body: { seq } });
},
  `Hedef WP ${$("#act-wp").value}`);
$("#btn-chg-alt").onclick = () => {
  const t = S.st?.telemetry || {};
  if (S.st?.mode !== "GUIDED") return toast("İrtifa değiştirme Guided modda yapılır", "err");
  act(() => api("/api/flight/goto", { method: "POST", body: { lat: t.lat, lon: t.lon, alt: readSI($("#chg-alt")) } }), "İrtifa değişiyor");
};
$("#btn-chg-spd").onclick = () => command(178, [1, readSI($("#chg-spd")), -1, 0], `Hız ${$("#chg-spd").value} ${uLabel("speed")}`);
$("#btn-clear-trail").onclick = () => clearTrail();
$("#btn-home-here").onclick = () => { if (confirm("Ev konumu aracın şu anki konumu yapılsın mı?")) command(179, [1], "Ev konumu güncellendi"); };
$("#btn-reboot").onclick = () => {
  if (S.st?.armed) return toast("ARM iken yeniden başlatılamaz", "err");
  if (confirm("Otopilot yeniden başlatılsın mı?")) act(() => api("/api/vehicle/reboot", { method: "POST" }), "Yeniden başlatılıyor");
};

// ======================================================================= üst menüler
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
  const render = () => `<div class="h">Paneller (aç / kapa)</div>` + Object.entries(defs).map(([id, d]) =>
    `<label><input type="checkbox" data-p="${id}" ${ws.isVisible(id) ? "checked" : ""}> ${esc(d.title)}</label>`).join("") +
    `<div class="sep"></div><div class="h">Arka plana al</div>` + Object.entries(defs).map(([id, d]) =>
    `<button data-bg="${id}">⛶ ${esc(d.title)}</button>`).join("");
  dropdown(e.currentTarget, render(), (ev) => {
    const p = ev.target.dataset.p, bg = ev.target.dataset.bg;
    if (p) ws.setVisible(p, ev.target.checked);
    if (bg) { ws.dock(bg, "bg"); dd.classList.add("hidden"); }
  });
};
$("#btn-layouts").onclick = (e) => {
  const btn = e.currentTarget;
  if (S.view === "plan") {          // plan sekmesinde: plan düzeni profilleri
    const { names, active } = settings.planProfiles();
    dropdown(btn, `<div class="h">Plan düzeni</div>` +
      names.map((n) => `<button data-l="${esc(n)}">${n === active ? "✓ " : ""}${esc(n)}</button>`).join("") +
      `<div class="sep"></div><button data-l="__settings">⚙ Özelleştir…</button>`,
    (ev) => {
      const l = ev.target.dataset.l; if (!l) return;
      dd.classList.add("hidden");
      l === "__settings" ? settings.open("plan") : settings.usePlan(l);
    });
    return;
  }
  const active = settings.dataActive();
  dropdown(btn, `<div class="h">Hazır düzenler</div>` +
    [...Object.keys(PRESETS), ...settings.dataCustom()].map((n) => `<button data-l="${esc(n)}">${n === active ? "✓ " : ""}${esc(n)}</button>`).join("") +
    `<div class="sep"></div><button data-l="__settings">⚙ Profilleri yönet…</button><button data-l="__save">Düzeni dosyaya kaydet</button><button data-l="__load">Düzeni dosyadan yükle</button>`,
  (ev) => {
    const l = ev.target.dataset.l; if (!l) return;
    dd.classList.add("hidden");
    if (l === "__settings") settings.open("data");
    else if (l === "__save") {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify(ws.layout, null, 1)], { type: "application/json" }));
      a.download = "gcs-duzen.json"; a.click();
    } else if (l === "__load") {
      const inp = document.createElement("input"); inp.type = "file"; inp.accept = ".json";
      inp.onchange = async () => {
        try {
          const lay = JSON.parse(await inp.files[0].text());
          const ok = lay && typeof lay === "object" && !Array.isArray(lay) && Object.values(lay).every((c) => c && typeof c === "object"
            && ["x", "y", "w", "h"].every((k) => c[k] === undefined || Number.isFinite(c[k])));
          if (!ok) throw new Error();
          ws.layout = { ...ws.layout, ...lay }; ws.apply(); ws.save();
        } catch { toast("Düzen dosyası geçersiz", "err"); }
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
  // Plan sekmesi: yalnız harita + sağ işlem kutusu + alt WP tablosu (diğer pencereler gizli, düzenleri korunur)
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
  hooks.view?.();          // geofence/rally katmanı (düzenleme yalnız plan ekranında)
}

// Bağlantı kutusu (Mission Planner gibi): tür + port/adres + baud
const CONN_DEF = { type: "udpin", port: "", baud: 57600, host: { udpin: "0.0.0.0:14551", udpout: "127.0.0.1:14550", tcp: "127.0.0.1:5760" }, url: "udpin:0.0.0.0:14551" };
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
    if (!$("#conn-port").value) throw new Error("Seri port seçin (otopilotu USB ile takın ya da ⟳ ile yeniden tarayın)");
    return { url: $("#conn-port").value, baud: Number($("#conn-baud").value) };
  }
  if (t === "url") return { url: $("#conn-url").value.trim(), baud: Number($("#conn-baud").value) };
  if (!/^[\w.\-]+:\d{1,5}$/.test(host)) throw new Error("Adres:port biçiminde girin (ör. 0.0.0.0:14550)");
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
    ? ports.map((p) => `<option value="${esc(p.device)}" ${p.device === conn.port ? "selected" : ""}>${esc(p.device)}${p.hint ? ` · ${esc(p.hint)}` : ""} — ${esc(p.description)}</option>`).join("")
    : `<option value="">Port bulunamadı</option>`;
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
$("#conn-port").onchange = () => {    // MP gibi: tipik baud önerisi
  const txt = $("#conn-port").selectedOptions[0]?.textContent || "";
  if (/otopilot/.test(txt)) $("#conn-baud").value = "115200"; else if (/telemetri/.test(txt)) $("#conn-baud").value = "57600";
};

$("#btn-connect").onclick = async () => {
  const btn = $("#btn-connect");
  if (S.st?.connected) { await api("/api/vehicle/disconnect", { method: "POST" }); return; }
  btn.disabled = true; btn.textContent = "Bağlanıyor…";
  try {
    const c = connTarget();
    await api("/api/vehicle/connect", { method: "POST", body: c, timeout: 30000 });
    saveConn();
    S.trail = []; trailLine.setLatLngs([]); centered = false;
    toast("Bağlandı", "ok");
  } catch (e) { toast(e.message, "err"); }
  btn.disabled = false;
};

// ======================================================================= modüller
const ctxObj = { S, map, ws, api, act, toast, command, hooks, fmtN, isPlanView: () => S.view === "plan", measureFrom: (ll) => measureFrom(ll) };
const plan = initPlan(ctxObj);
const geo = initGeo(ctxObj);
hooks.view = () => geo.onView();
hooks.logsShow = () => logs.show();
const params = initParams(ctxObj);
const rc = initRc(ctxObj);
const logs = initLogs(ctxObj);
const panels = initPanels(ctxObj);

// ======================================================================= döngü
let tick = 0;
let polling = false;
async function poll() {
  if (polling) return;            // istekler üst üste binmesin (yavaş sunucu/askıdaki PC)
  polling = true;
  try { S.st = await api("/api/flight", { timeout: 1000 }); S.lastOk = performance.now(); }
  catch { /* son veriyi bayat olarak göster, komut verme */ }
  finally { polling = false; }
  renderLink();
  renderStatus();
  renderSigning();
  updateMap();
  if (ws.isVisible("quick")) renderQuick();
  if (ws.isVisible("msgs")) renderMsgs();
  plan.onTelemetry();
  if (S.view === "params") params.onTelemetry();
  if (++tick % (S.view === "rc" ? 1 : 3) === 0 && !S.statusBusy) {      // kumanda ekranında kanallar her turda
    S.statusBusy = true;
    try { S.status = await api("/api/flight/status", { timeout: 2000 }); } catch {} finally { S.statusBusy = false; }
    panels.onStatus();
    if (S.view === "rc") rc.onTelemetry();
    if (S.view === "logs") logs.onTelemetry();
  }
}

// Bağlantı/bayatlık bandı: sunucuya ulaşılamıyor, araç bağlantısı koptu ya da ekran bayat
function renderLink() {
  const age = S.lastOk ? (performance.now() - S.lastOk) / 1000 : Infinity;
  const st = S.st || {};
  let msg = "", cls = "warn";
  if (age > 1.5) { msg = `GCS SUNUCUSUNA ULAŞILAMIYOR — veriler ${isFinite(age) ? age.toFixed(0) + " sn" : ""} eski. Komutlar kapalı.`; cls = "crit"; }
  else if (st.connected === false && st.link_age_s != null) { msg = `ARAÇ BAĞLANTISI KOPTU — son veri ${st.link_age_s.toFixed(0)} sn önce`; cls = "crit"; }
  else if (st.connected && st.signing?.vehicle_signed && !st.signing?.key_stored) {
    msg = "Araç MAVLink imzalı ama bu bilgisayarda anahtarı yok: komutlarınız (USB dışı bağlantıda) reddedilir"; cls = "crit"; }
  else if (st.connected && st.signing?.active && !st.signing?.vehicle_signed)
    msg = "İmza anahtarı var ama araç imzasız gönderiyor — araçta imzalama kapatılmış olabilir";
  else if (st.connected && st.signing?.bad_signatures > 0)
    msg = `Hatalı imzalı ${st.signing.bad_signatures} paket reddedildi — bağlantıda sahte/yanlış anahtarlı gönderici var`;
  else if (st.other_gcs?.length) msg = `Bağlantıda başka bir GCS var (sysid ${st.other_gcs.join(", ")}) — komutlar çakışabilir`;
  else if (st.connected && st.params_complete === false) msg = "Parametreler yükleniyor — ARM/kalkış/yazma bekletiliyor";
  else if (st.connected && st.gcs_failsafe && !st.gcs_failsafe.enabled)
    msg = "Araçta GCS failsafe KAPALI (FS_GCS_ENABLE=0): bu ekran/bağlantı koparsa araç tepki vermez";
  else if (st.connected && st.gcs_failsafe && !st.gcs_failsafe.watches_us)
    msg = `GCS failsafe ${st.gcs_failsafe.watched_sysid} kimlikli istasyonu izliyor, bu GCS ${st.gcs_failsafe.our_sysid}: bu ekran kapanınca araç fark etmez`;
  const el = $("#link-banner");
  el.textContent = msg; el.className = `link-banner ${cls}`; el.hidden = !msg;
  document.body.classList.toggle("stale", age > 1.5);
}

// MAVLink2 imzalama durumu: rozet + tıklayınca aç/kapat
function renderSigning() {
  const sg = S.st?.connected ? S.st.signing : null;
  const b = $("#sig-pill");
  b.hidden = !sg;
  if (!sg) return;
  if (sg.active && sg.vehicle_signed) { b.className = "pill on"; b.textContent = "🔒 İmzalı"; }
  else if (sg.vehicle_signed && !sg.key_stored) { b.className = "pill armed"; b.textContent = "🔒 Anahtar yok"; }
  else if (sg.active && !sg.vehicle_signed) { b.className = "pill busy"; b.textContent = "🔓 Araç imzasız"; }
  else { b.className = "pill off"; b.textContent = "🔓 İmzasız"; }
  b.title = `MAVLink2 imzalama · reddedilen imzasız paket: ${sg.rejected} · hatalı imza: ${sg.bad_signatures}`;
}
$("#sig-pill").onclick = async () => {
  const sg = S.st?.signing || {};
  if (S.st?.armed) return toast("İmzalama yalnız yerde (DISARM) değiştirilir", "err");
  if (!sg.active) {
    if (!confirm("MAVLink2 imzalama açılsın mı?\n\n• Araca yeni bir gizli anahtar gönderilir; araç bundan sonra (USB dışında) yalnız bu anahtarla imzalı komutları kabul eder.\n• Anahtar bu bilgisayarda saklanır (~/.config/gcs-configurator/signing_keys.json). Kaybederseniz araca yalnız USB ile bağlanıp imzalamayı kapatabilirsiniz.\n• İlk kurulumu USB ile yapın; telemetri radyosundan araç anahtarı kabul etmeyebilir.")) return;
    act(() => api("/api/vehicle/signing", { method: "POST", body: { enable: true, confirm: true } }), "İmzalama açıldı: araç imzalı paket gönderiyor");
  } else {
    if (!confirm("İmzalama kapatılsın mı? Araçtaki anahtar sıfırlanır ve bağlantı yeniden sahte paketlere açık olur.")) return;
    act(() => api("/api/vehicle/signing", { method: "POST", body: { enable: false, confirm: true } }), "İmzalama kapatıldı");
  }
};

// Araç ARM iken sekme/tarayıcı kapanırsa uyar (kapanınca heartbeat ~3 sn içinde kesilir → araçta GCS failsafe)
window.addEventListener("beforeunload", (e) => {
  if (S.st?.armed || params.pendingCount()) { e.preventDefault(); e.returnValue = ""; }   // ARM ya da yazılmamış parametre
});
// Sekme arka plandan dönünce hemen tazele; tazelenene kadar görüntü bayat sayılır
document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });

function frame() {
  if (ws.isVisible("hud")) drawHUD(S.st?.telemetry, S.st || {});
  panels.onFrame?.();
  requestAnimationFrame(frame);
}

(async function main() {
  loadConn();
  await plan.init();
  if (["#plan", "#params", "#rc", "#logs"].includes(location.hash)) setView(location.hash.slice(1));
  await poll();
  setInterval(poll, 150);
  requestAnimationFrame(frame);
})();

// birim değişince yeniden çiz
window.addEventListener("gcs-units", () => { renderQuick(); plan.render(); geo.render(); updateMap(); });

showVersion();
