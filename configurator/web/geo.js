// Geofence and rally points (Mission Planner Flight Plan: "Geo-Fence" and "Rally Points").
// Shapes: inclusion/exclusion polygon, inclusion/exclusion circle, fence return point; rally points (with altitude).
// Exchanged with the vehicle through the FENCE (1) and RALLY (2) types of the MAVLink mission protocol.
import { tt } from "./i18n.js";
import { $, ask, esc, loadJSON, saveJSON } from "./util.js";
import { label as uLabel, fmtU, toSI, fmtDist } from "./units.js";

const CMD = { RET: 5000, POLY_IN: 5001, POLY_OUT: 5002, CIRC_IN: 5003, CIRC_OUT: 5004, RALLY: 5100 };
const num = (v) => Number.isFinite(Number(v));
// What the altitude of a rally point refers to: above home (3, not stored), above sea level (0) or above the ground (10)
const FRAME = { 0: "MSL", 5: "MSL", 10: tt("Terrain"), 11: tt("Terrain") };
const frameOf = (r) => (Number(r.frame) in FRAME && r.frame != null ? { frame: { 5: 0, 11: 10 }[r.frame] ?? Number(r.frame) } : {});
const refOf = (r) => FRAME[r.frame ?? 3] ?? tt("Relative");

// Data stored in the browser may have been tampered with: accept only the expected shape
function clean(v) {
  const out = { fence: [], rally: [] };
  if (!v || typeof v !== "object") return out;
  const ll = (p) => Array.isArray(p) && p.length === 2 && p.every(num) ? [Number(p[0]), Number(p[1])] : null;
  for (const s of Array.isArray(v.fence) ? v.fence : []) {
    if (!s || typeof s !== "object") continue;
    if (s.type === "poly" && Array.isArray(s.pts)) {
      const pts = s.pts.map(ll).filter(Boolean);
      if (pts.length >= 3) out.fence.push({ type: "poly", incl: !!s.incl, pts });
    } else if (s.type === "circle" && ll(s.c) && num(s.r) && s.r > 0) out.fence.push({ type: "circle", incl: !!s.incl, c: ll(s.c), r: Number(s.r) });
    else if (s.type === "return" && ll(s.c)) out.fence.push({ type: "return", c: ll(s.c) });
  }
  for (const r of Array.isArray(v.rally) ? v.rally : []) {
    if (r && num(r.lat) && num(r.lon) && num(r.alt)) out.rally.push({ lat: Number(r.lat), lon: Number(r.lon), alt: Number(r.alt), ...frameOf(r) });
  }
  return out;
}

export function toFenceItems(fence) {
  const items = [];
  for (const s of fence) {
    if (s.type === "poly") for (const [lat, lon] of s.pts) items.push({ command: s.incl ? CMD.POLY_IN : CMD.POLY_OUT, lat, lon, p1: s.pts.length });
    if (s.type === "circle") items.push({ command: s.incl ? CMD.CIRC_IN : CMD.CIRC_OUT, lat: s.c[0], lon: s.c[1], p1: s.r });
    if (s.type === "return") items.push({ command: CMD.RET, lat: s.c[0], lon: s.c[1], p1: 0 });
  }
  return items;
}

export function fromFenceItems(items) {
  const out = [];
  for (let i = 0; i < items.length;) {
    const it = items[i], cmd = Number(it.command);
    if (cmd === CMD.POLY_IN || cmd === CMD.POLY_OUT) {
      // a wrong corner count must not swallow the shape that follows
      const n = Math.max(1, Math.round(Number(it.p1)) || 1), pts = [];
      while (pts.length < n && i < items.length && Number(items[i].command) === cmd && Number(items[i].p1) === Number(it.p1)) pts.push([items[i].lat, items[i++].lon]);
      if (!pts.length) { pts.push([it.lat, it.lon]); i++; }
      out.push({ type: "poly", incl: cmd === CMD.POLY_IN, pts });
      continue;
    }
    if (cmd === CMD.CIRC_IN || cmd === CMD.CIRC_OUT) out.push({ type: "circle", incl: cmd === CMD.CIRC_IN, c: [it.lat, it.lon], r: Number(it.p1) });
    if (cmd === CMD.RET) out.push({ type: "return", c: [it.lat, it.lon] });
    i++;
  }
  return out;
}

export function initGeo(C) {
  const { S, map, api, act, toast } = C;
  const G = { ...clean(loadJSON("gcs-geo", {})), draw: null, sel: null };
  const layer = L.layerGroup().addTo(map);
  const drawLayer = L.layerGroup().addTo(map);
  const save = () => saveJSON("gcs-geo", { fence: G.fence, rally: G.rally });
  const edit = () => C.isPlanView();
  const STYLE = { in: { color: "#3ecf8e", weight: 2, dashArray: "6 4", fillOpacity: 0.04 }, out: { color: "#ff6b6b", weight: 2, fillOpacity: 0.18 } };

  window.addEventListener("storage", (e) => {          // changed in another window of this browser
    if (e.key === "gcs-geo") { Object.assign(G, clean(loadJSON("gcs-geo", {}))); render(); }
  });

  // ---------------------------------------------------------------- drawing
  function render() {
    layer.clearLayers();
    G.fence.forEach((s, k) => {
      const st = s.incl ? STYLE.in : STYLE.out;
      if (s.type === "poly") {
        L.polygon(s.pts, { ...st, interactive: false }).addTo(layer);
        if (edit()) s.pts.forEach((p, j) => vertex(p, s.incl, (ll) => { s.pts[j] = ll; }, () => {
          if (s.pts.length <= 3) return toast(tt("A polygon needs at least 3 corners — delete the shape from the list"), "err");
          s.pts.splice(j, 1); save(); render();
        }));
      }
      if (s.type === "circle") {
        L.circle(s.c, { ...st, radius: s.r, interactive: false }).addTo(layer);
        if (edit()) vertex(s.c, s.incl, (ll) => { s.c = ll; }, null);
      }
      if (s.type === "return") {
        const m = L.marker(s.c, { draggable: edit(), icon: L.divIcon({ className: "", html: `<div class="fret-icon" title="${tt("Fence return point")}">⚑</div>`, iconSize: [18, 18] }) }).addTo(layer);
        m.on("dragend", (e) => { const q = e.target.getLatLng(); s.c = [q.lat, q.lng]; save(); render(); });
      }
    });
    G.rally.forEach((r, k) => {
      const m = L.marker([r.lat, r.lon], { draggable: edit(), icon: L.divIcon({ className: "", html: `<div class="rally-icon">R${k + 1}</div>`, iconSize: [20, 20] }) }).addTo(layer);
      m.bindTooltip(`${tt("Rally {k} · {alt} {unit}", { k: k + 1, alt: fmtU("alt", r.alt, 0), unit: uLabel("alt") })} ${refOf(r)}`, { direction: "top" });
      m.on("dragend", (e) => { const q = e.target.getLatLng(); r.lat = q.lat; r.lon = q.lng; save(); render(); });
      m.on("contextmenu", (e) => { L.DomEvent.stop(e); if (edit()) { G.rally.splice(k, 1); save(); render(); } });
    });
    renderList();
  }
  function vertex(p, incl, onMove, onDelete) {
    const m = L.marker(p, { draggable: true, icon: L.divIcon({ className: "", html: `<div class="geo-vtx ${incl ? "" : "out"}"></div>`, iconSize: [10, 10] }) }).addTo(layer);
    m.on("drag", (e) => { const q = e.target.getLatLng(); onMove([q.lat, q.lng]); });
    m.on("dragend", () => { save(); render(); });
    if (onDelete) m.on("contextmenu", (e) => { L.DomEvent.stop(e); onDelete(); });
  }

  function renderList() {
    const name = (s) => s.type === "poly" ? `${s.incl ? tt("Allowed") : tt("Forbidden")} ${tt("polygon · {pts} corners", { pts: s.pts.length })}`
      : s.type === "circle" ? `${s.incl ? tt("Allowed") : tt("Forbidden")} ${tt("circle")}` : tt("Return point");
    $("#geo-list").innerHTML = G.fence.map((s, k) => `<div class="gi" data-f="${k}">
        <span class="sw" style="background:${s.type === "return" ? "#f2b84b" : s.incl ? "#3ecf8e" : "#ff6b6b"}"></span>
        <span class="t">${name(s)}</span>
        ${s.type === "circle" ? `<input type="number" min="1" data-r="${k}" value="${esc(+fmtU("dist", s.r, 0))}" title="${tt("Radius ({unit})", { unit: uLabel("dist") })}">` : ""}
        <button class="ghost small" data-zoom="f${k}" title="${tt("Show on map")}">⌖</button><button class="ghost small danger" data-del="f${k}" title="${tt("Delete")}">✕</button></div>`).join("") +
      G.rally.map((r, k) => `<div class="gi"><span class="sw" style="background:#c792ff"></span><span class="t">${tt("Rally {k}", { k: k + 1 })}</span>
        <input type="number" min="1" data-ralt="${k}" value="${esc(+fmtU("alt", r.alt, 0))}" title="${tt("Altitude ({unit})", { unit: uLabel("alt") })}"> <span class="ref">${refOf(r)}</span>
        <button class="ghost small" data-zoom="r${k}">⌖</button><button class="ghost small danger" data-del="r${k}">✕</button></div>`).join("")
      || `<div class="help">${tt("No fence or rally points. Choose a tool above and click the map.")}</div>`;
  }

  // ---------------------------------------------------------------- drawing modes
  function startDraw(mode) {
    if (!edit()) document.querySelector('#tabs [data-view="plan"]').click();
    cancelDraw();
    G.draw = { mode, pts: [] };
    S.geoDraw = true;
    for (const b of document.querySelectorAll("[data-geo]")) b.classList.toggle("on", b.dataset.geo === mode);
    const txt = { poly_in: tt("Click the corners of the allowed area, then Finish."), poly_out: tt("Click the corners of the forbidden area, then Finish."),
      circle_in: tt("Click the centre of the circle, then its edge."), circle_out: tt("Click the centre of the circle, then its edge."),
      rally: tt("Click the map to place rally points (you can add several), then Finish."), return: tt("Click the map to place the return point.") }[mode];
    $("#geo-draw-text").textContent = txt;
    $("#geo-draw").classList.remove("hidden");
    $("#geo-finish").classList.toggle("hidden", !mode.startsWith("poly") && mode !== "rally");
    map.getContainer().style.cursor = "crosshair";
  }
  function cancelDraw() {
    G.draw = null; S.geoDraw = false; drawLayer.clearLayers();
    for (const b of document.querySelectorAll("[data-geo]")) b.classList.remove("on");
    $("#geo-draw").classList.add("hidden");
  }
  function drawPreview() {
    drawLayer.clearLayers();
    const d = G.draw; if (!d) return;
    const st = d.mode.endsWith("_out") ? STYLE.out : STYLE.in;
    if (d.mode.startsWith("poly") && d.pts.length) {
      (d.pts.length >= 3 ? L.polygon(d.pts, st) : L.polyline(d.pts, st)).addTo(drawLayer);
      d.pts.forEach((p) => L.circleMarker(p, { radius: 4, color: st.color }).addTo(drawLayer));
    }
    if (d.mode.startsWith("circle") && d.pts.length) L.circleMarker(d.pts[0], { radius: 4, color: st.color }).addTo(drawLayer);
  }
  map.on("click", (e) => {
    const d = G.draw; if (!d || !edit()) return;
    const ll = [e.latlng.lat, e.latlng.lng];
    if (d.mode.startsWith("poly")) { d.pts.push(ll); drawPreview(); $("#geo-draw-text").textContent = tt("{pts} corners — continue or Finish (at least 3).", { pts: d.pts.length }); return; }
    if (d.mode.startsWith("circle")) {
      if (!d.pts.length) { d.pts.push(ll); drawPreview(); $("#geo-draw-text").textContent = tt("Now click the edge of the circle."); return; }
      const r = Math.round(map.distance(d.pts[0], ll));
      if (r < 1) return toast(tt("The radius is too small"), "err");
      G.fence.push({ type: "circle", incl: d.mode === "circle_in", c: d.pts[0], r });
      save(); cancelDraw(); render(); toast(tt("Circle added (radius {r})", { r: fmtDist(r) }), "ok"); return;
    }
    if (d.mode === "rally") {
      const alt = toSI("alt", $("#def-alt").value) || 30;
      G.rally.push({ lat: ll[0], lon: ll[1], alt, ...frameOf({ frame: $("#def-frame").value }) }); save(); render(); return;
    }
    if (d.mode === "return") {
      G.fence = G.fence.filter((s) => s.type !== "return");
      G.fence.push({ type: "return", c: ll }); save(); cancelDraw(); render();
    }
  });
  $("#geo-finish").onclick = () => {
    const d = G.draw; if (!d) return;
    if (d.mode.startsWith("poly")) {
      if (d.pts.length < 3) return toast(tt("A polygon needs at least 3 corners"), "err");
      G.fence.push({ type: "poly", incl: d.mode === "poly_in", pts: d.pts }); save();
    }
    cancelDraw(); render();
  };
  $("#geo-cancel").onclick = () => cancelDraw();
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && G.draw) cancelDraw(); });
  for (const b of document.querySelectorAll("[data-geo]")) b.onclick = () => startDraw(b.dataset.geo);

  $("#geo-list").addEventListener("click", (e) => {
    const del = e.target.dataset.del, zoom = e.target.dataset.zoom;
    if (del) { (del[0] === "f" ? G.fence : G.rally).splice(Number(del.slice(1)), 1); save(); render(); }
    if (zoom) {
      const k = Number(zoom.slice(1));
      if (zoom[0] === "r") map.setView([G.rally[k].lat, G.rally[k].lon], Math.max(map.getZoom(), 17));
      else { const s = G.fence[k]; s.type === "poly" ? map.fitBounds(s.pts, { padding: [40, 40] }) : map.setView(s.c, Math.max(map.getZoom(), 16)); }
    }
  });
  $("#geo-list").addEventListener("change", (e) => {
    const r = e.target.dataset.r, ra = e.target.dataset.ralt;
    const v = toSI(r !== undefined ? "dist" : "alt", e.target.value);
    if (!(v > 0)) { toast(tt("Enter a positive value"), "err"); return render(); }
    if (r !== undefined) G.fence[Number(r)].r = v;
    if (ra !== undefined) G.rally[Number(ra)].alt = v;
    save(); render();
  });
  $("#geo-clear").onclick = async () => {
    if ((G.fence.length || G.rally.length) && !await ask(tt("Clear the fence and rally points in the plan? (Those on the vehicle are not deleted; to delete them use 'Write to vehicle' afterwards.)"))) return;
    G.fence = []; G.rally = []; save(); render();
  };

  // ---------------------------------------------------------------- exchange with the vehicle
  $("#geo-read").onclick = () => act(async () => {
    const f = await api("/api/flight/fence", { timeout: 60000 });
    const r = await api("/api/flight/rally", { timeout: 60000 });
    G.fence = fromFenceItems(f.result.items); G.rally = r.result.items.map((x) => ({ lat: x.lat, lon: x.lon, alt: x.alt, ...frameOf(x) }));
    save(); render(); loadParams();
    return tt("Read from the vehicle: {fence} fence shapes, {rally} rally points", { fence: G.fence.length, rally: G.rally.length });
  });
  $("#geo-write").onclick = () => act(async () => {
    const fence = toFenceItems(G.fence), rally = G.rally.map((r) => ({ command: CMD.RALLY, lat: r.lat, lon: r.lon, alt: r.alt, p1: 0, frame: r.frame ?? 3 }));
    if (!await ask(tt("To be written to the vehicle:\n• {fence} fence shapes ({fence2} items)\n• {rally} rally points\n\nEmpty lists are DELETED on the vehicle. Continue?", { fence: G.fence.length, fence2: fence.length, rally: G.rally.length }))) throw new Error(tt("Cancelled"));
    const a = await api("/api/flight/fence", { method: "POST", body: { items: fence }, timeout: 60000 });
    const b = await api("/api/flight/rally", { method: "POST", body: { items: rally }, timeout: 60000 });
    if (a.verified === false || b.verified === false) throw new Error(tt("Written, but what was read back from the vehicle is different — read again and check"));
    const warn = [...(a.warnings || []), ...(b.warnings || [])];
    if (fence.length) await readParams().catch(() => {});          // is the fence switched on in THIS vehicle?
    const off = Number(P.params.FENCE_ENABLE ?? 1) === 0 && !P.params.FENCE_AUTOENABLE && fence.length;       // that one switches it on when the vehicle arms or takes off
    return `${tt("Fence and rally written to the vehicle and verified")}${warn.length ? ` ${tt("— Warning:")} ${warn.join(" · ")}` : ""}${off ? tt(" — ATTENTION: FENCE_ENABLE is off, the fence is not active") : ""}`;
  });

  // ---------------------------------------------------------------- fence parameters
  const P = { params: {}, meta: {} };
  const FP = ["FENCE_ENABLE", "FENCE_TYPE", "FENCE_ACTION", "FENCE_RADIUS", "FENCE_ALT_MAX", "FENCE_ALT_MIN", "FENCE_MARGIN", "FENCE_AUTOENABLE", "FENCE_ALT_MAX_TP", "FENCE_ALT_MIN_TP"];
  const COUNTED_FROM = { 0: tt("above sea level"), 2: tt("above the origin of the EKF"), 3: tt("above the ground") };       // 1: above home, as everywhere
  const TYPE_BITS = [[1, tt("Max altitude")], [2, tt("Circle (around home)")], [4, tt("Polygons/circles")], [8, tt("Min altitude")]];
  async function readParams() {
    P.params = {}; P.meta = {};
    if (!S.st?.connected || !S.st?.params_complete) return;
    for (const p of await api("/api/vehicle/params", { timeout: 20000 })) if (FP.includes(p.name)) { P.params[p.name] = p.value; P.meta[p.name] = p; }
  }
  async function loadParams() {
    if (!S.st?.connected || !S.st?.params_complete) { $("#geo-params").innerHTML = `<div class="help">${tt("Vehicle not connected / parameters are being read.")}</div>`; return; }
    try {
      await readParams();
      renderParams();
    } catch (e) { toast(e.message, "err"); }
  }
  function renderParams() {
    const p = P.params;
    if (!("FENCE_ENABLE" in p)) { $("#geo-params").innerHTML = `<div class="help">${tt("This vehicle has no fence parameters.")}</div>`; return; }
    const act = { ...P.meta.FENCE_ACTION?.v };
    if ("FENCE_ACTION" in p && !(p.FENCE_ACTION in act)) act[p.FENCE_ACTION] = p.FENCE_ACTION;       // the current value must stay selected
    const field = (n, kind, lab) => n in p ? `<label class="row">${lab} (<span>${uLabel(kind)}</span>) <input type="number" data-fp="${n}" data-kind="${kind}" value="${esc(+fmtU(kind, p[n], 1))}"></label>` : "";
    const alt = (n, lab) => field(n, "alt", `${lab}${COUNTED_FROM[p[`${n}_TP`]] ? `, ${COUNTED_FROM[p[`${n}_TP`]]}` : ""}`);
    $("#geo-params").innerHTML = `
      <label class="row chk"><input type="checkbox" data-fp="FENCE_ENABLE" ${p.FENCE_ENABLE ? "checked" : ""}> ${tt("Fence enabled (FENCE_ENABLE)")}</label>
      <div class="bits">${TYPE_BITS.map(([b, l]) => `<label class="chk"><input type="checkbox" data-bit="${b}" ${(p.FENCE_TYPE & b) ? "checked" : ""}> ${l}</label>`).join("")}</div>
      <label class="row">${tt("On breach")} <select data-fp="FENCE_ACTION">${Object.entries(act).map(([k, v]) => `<option value="${esc(k)}" ${Number(k) === p.FENCE_ACTION ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
      ${field("FENCE_RADIUS", "dist", tt("Circle radius"))}${alt("FENCE_ALT_MAX", tt("Max altitude"))}${alt("FENCE_ALT_MIN", tt("Min altitude"))}${field("FENCE_MARGIN", "dist", tt("Margin"))}
      <button class="primary small wide" id="geo-params-write">${tt("Write fence settings")}</button>`;
  }
  $("#geo-params").addEventListener("click", async (e) => {
    if (e.target.id !== "geo-params-write") return;
    const box = $("#geo-params"), want = {};
    want.FENCE_ENABLE = box.querySelector('[data-fp="FENCE_ENABLE"]').checked ? 1 : 0;
    want.FENCE_TYPE = [...box.querySelectorAll("[data-bit]")].reduce((a, el) => a | (el.checked ? Number(el.dataset.bit) : 0), 0);
    if (box.querySelector('[data-fp="FENCE_ACTION"]')) want.FENCE_ACTION = Number(box.querySelector('[data-fp="FENCE_ACTION"]').value);
    for (const el of box.querySelectorAll("input[data-kind]")) {
      if (el.value === el.defaultValue) continue;                 // not edited: the box only shows a rounded value
      if (el.value.trim() === "") return toast(tt("{name}: enter a valid number", { name: el.dataset.fp }), "err");
      want[el.dataset.fp] = toSI(el.dataset.kind, el.value);
    }
    const changes = Object.entries(want).filter(([n, v]) => n in P.params && Number.isFinite(v) && Math.abs(v - P.params[n]) > 1e-6);
    if (!changes.length) return toast(tt("No changes"), "ok");
    const now = { ...P.params, ...want };
    if (now.FENCE_ALT_MAX - now.FENCE_ALT_MIN <= 2 * (now.FENCE_MARGIN ?? 0))          // AC_Fence::pre_arm_check
      return toast(tt("The vehicle would not arm: the max altitude must be above the min altitude by more than twice the margin"), "err");
    if (want.FENCE_ENABLE && (want.FENCE_TYPE & 4) && !G.fence.some((s) => s.type !== "return"))
      toast(tt("Warning: the polygon/circle fence type is on, but if no shape is written to the vehicle only the other types work"), "err");
    if (!await ask(`${tt("Fence settings to be written:\n\n")}${changes.map(([n, v]) => `${n}: ${+P.params[n].toFixed(2)} → ${+v.toFixed(2)}`).join("\n")}${tt("\n\nDo you confirm?")}`)) return;
    act(async () => {
      const warn = [];
      for (const [name, value] of changes) { const r = await api("/api/vehicle/param", { method: "POST", body: { name, value } }); P.params[name] = r.value; if (r.warning) warn.push(r.warning); }
      renderParams();
      if (warn.length) throw new Error(`${tt("{changes} fence parameters written", { changes: changes.length })} ${tt("— Warning:")} ${warn.join(" · ")}`);
      return tt("{changes} fence parameters written", { changes: changes.length });
    });
  });
  window.addEventListener("gcs-units", () => { if ($("#geo-params-write")) renderParams(); });      // the boxes are read in the chosen unit
  document.querySelector(".geo-params").addEventListener("toggle", (e) => { if (e.target.open) loadParams(); });

  render();
  return {
    render,
    onView() { cancelDraw(); render(); },
    ctxClear() { return !!G.draw; },
  };
}
