// Mission planning (counterpart of Mission Planner's "Flight Plan"): add/select/drag/insert WPs, all commands,
// altitude reference, survey grid, .waypoints files, read/write from/to the vehicle, target WP in flight.
import { tt } from "./i18n.js";
import { $, ask, askText, esc, fileTime, loadJSON, saveJSON } from "./util.js";
import { label as uLabel, fmtU, fmtDist, readSI, toDisp, toSI } from "./units.js";
import { reverseRoute } from "./planroute.js";
import { missionTime } from "./plantime.js";

const FRAME_NAME = { 3: tt("Relative"), 10: tt("Terrain"), 0: "MSL" };

// The plan stored in the browser may have been tampered with: take only numeric fields, drop non-numbers (RT-05)
const DEFAULTS = { command: 16, frame: 3, p1: 0, p2: 0, p3: 0, p4: 0 };
const NUM_FIELDS = ["command", "frame", "lat", "lon", "alt", "p1", "p2", "p3", "p4"];
function cleanPlan(v) {
  if (!Array.isArray(v)) return [];
  // a point without a position or altitude is damaged: a missing altitude must never become 0 m
  return v.filter((it) => it && typeof it === "object").map((it) => Object.fromEntries(NUM_FIELDS.map((k) => {
    const x = it[k] ?? DEFAULTS[k];
    return [k, typeof x === "number" || (typeof x === "string" && x.trim()) ? Number(x) : NaN];
  }))).filter((o) => NUM_FIELDS.every((k) => Number.isFinite(o[k])));
}
// The *_INT frames (5, 6, 11) mean the same altitude reference as 0, 3, 10; frame 2 (MISSION) belongs to items without a position
const FRAMES = { 5: 0, 6: 3, 11: 10 };
const withFrame = (it) => ({ ...it, frame: it.frame === 2 && !it.lat && !it.lon ? 3 : FRAMES[it.frame] ?? it.frame });
const ROI = [201, 195];               // looked at, not flown to
const ON_GROUND = [21, 85, 94];       // LAND, VTOL_LAND, PAYLOAD_PLACE: their altitude is not a flying altitude
const HERE = [17, 18, 19, 21, 22, 31, 84, 85, 94, 188, 189];      // without a position: where the vehicle is at that moment
const PHOTO = 203;
const isGround = (it) => ON_GROUND.includes(Number(it.command));
const FLOWN = [16, 17, 18, 19, 22, 31, 82, 84];      // points with a flying altitude: waypoints, loiter, takeoff
// The ground at a landing point or the new home. Always relative to home: 0 m above SEA LEVEL would be far below the field, and a plane
// that lands there flies into the ground.
const GROUND = { alt: 0, frame: 3 };
// DO_SET_HOME: with 30 m the home altitude would jump up by 30 m. Camera target: 30 m above the spot the camera looked at the horizon.
const hasGround = (it) => isGround(it) || Number(it.command) === 179 || ROI.includes(Number(it.command));
/** SI value of a data-u box; NaN if it is empty (an empty box must not count as 0) */
const boxSI = (el) => (el.value.trim() === "" ? NaN : readSI(el));

export function initPlan(C) {
  const { S, map, api, act, toast } = C;
  const stored = loadJSON("gcs-plan", []);
  const P = {
    items: cleanPlan(stored).map(withFrame),
    sel: -1,
    commands: {},
    survey: null,          // {pts: [[lat,lon]...]}
    v: {},                 // speeds and radius of the vehicle, see VALUES
    lastCur: null,
  };
  const lost = Array.isArray(stored) ? stored.length - P.items.length : 0;
  if (lost > 0) toast(tt("{n} damaged items of the saved plan were left out — check the plan", { n: lost }), "err");
  const layer = L.layerGroup().addTo(map);
  const pathLine = L.polyline([], { color: "#f2b84b", weight: 3 }).addTo(map);
  const svLayer = L.layerGroup().addTo(map);

  // A command that is not in the list stays as it was read; the usual waypoints need a position also before the list has arrived
  const hasPos = (it) => P.commands[it.command]?.pos ?? (Boolean(it.lat || it.lon) || [16, 17, 18, 19, 21, 22, 82].includes(Number(it.command)));
  const isPlane = () => S.st?.autopilot === "ArduPlane";
  /** Names of the fields that the vehicle uses; both kinds while none is connected. */
  function fields(cmd) {
    const c = P.commands[cmd]; if (!c) return {};
    if (!S.st?.connected) return { ...c.plane, ...c.params };
    return (isPlane() && c.plane) || c.params || {};
  }
  const offered = (c) => !c.only || !S.st?.connected || (c.only === "plane") === isPlane();
  /** Height above home; NaN for an altitude above sea level while home is not known. */
  const height = (it) => (Number(it.frame) === 0 ? Number(it.alt) - Number(S.st?.home?.alt ?? NaN) : Number(it.alt));
  const isLow = (it, warn) => warn > 0 && FLOWN.includes(Number(it.command)) && height(it) < warn;
  const posItems = () => P.items.map((it, i) => [it, i]).filter(([it]) => hasPos(it) && (it.lat || it.lon));
  const store = () => { if (!saveJSON("gcs-plan", P.items)) C.toast?.(tt("The plan could NOT BE SAVED in the browser (storage full?) — save it to a file"), "err"); };
  // Undo: the plan before each change
  const undo = [];
  let current = JSON.stringify(P.items);
  function save() {
    const now = JSON.stringify(P.items);
    if (now !== current) { undo.push(current); if (undo.length > 100) undo.shift(); current = now; }
    store();
  }
  function undoLast() {
    if (!undo.length) return;
    current = undo.pop(); P.items = JSON.parse(current); P.sel = Math.min(P.sel, P.items.length - 1);
    store(); render();
  }
  const newItem = (ll, command = 16) => ({
    command, frame: Number($("#def-frame").value), p1: 0, p2: 0, p3: 0, p4: 0,
    lat: ll ? ll.lat : 0, lon: ll ? ll.lng : 0, alt: readSI($("#def-alt")) || 30,
  });

  /** Change the order or number of items; DO_JUMP (177) targets keep pointing to the same item. */
  function reorder(fn) {
    const jumps = P.items.filter((it) => Number(it.command) === 177).map((it) => [it, P.items[it.p1 - 1]]);
    fn();
    for (const [it, target] of jumps) {
      if (!target || !P.items.includes(it)) continue;
      it.p1 = P.items.indexOf(target) + 1;       // 0 = the target was deleted; such a mission is not written
      if (!it.p1) toast(tt("The target of a jump (DO_JUMP) was deleted — enter a new target"), "err");
    }
  }
  const remove = (i) => reorder(() => {
    P.items.splice(i, 1);
    if (i < P.sel || P.sel >= P.items.length) P.sel -= 1;
  });

  function select(i, pan = false) {
    P.sel = i;
    render();
    const it = P.items[i];
    if (pan && it && hasPos(it) && it.lat) map.panTo([it.lat, it.lon]);
    const row = $(`#wp-body tr[data-i="${i}"]`);
    row?.scrollIntoView({ block: "nearest" });
  }

  // The same plan is shown in another window of this browser (separate map window)
  window.addEventListener("storage", (e) => {
    if (e.key !== "gcs-plan") return;
    const was = P.items, sel = JSON.stringify(was[P.sel]), box = document.activeElement?.closest?.("#wp-body") ? document.activeElement : null;
    const lost = P.dragging || (box && box.value !== box.defaultValue && box.tagName === "INPUT");
    P.items = cleanPlan(loadJSON("gcs-plan", []));
    current = JSON.stringify(P.items); undo.length = 0;       // the steps belong to the other window
    // The selection stays on its point: by its number, Delete removed the one that was inserted before it
    const same = P.items.map((it, i) => (JSON.stringify(it) === sel ? i : -1)).filter((i) => i >= 0).sort((a, b) => Math.abs(a - P.sel) - Math.abs(b - P.sel));
    P.sel = P.sel < 0 ? -1 : same[0] ?? (P.items.length === was.length ? P.sel : -1);
    P.dragging = false;
    render();
    if (lost) toast(tt("The plan was changed in the other window: what you were just changing here was not taken over"), "err");
  });

  function addAt(ll, command, patch = {}) {
    const it = { ...newItem(ll, command ?? ($("#def-spline").checked ? 82 : 16)), ...patch };
    if ($("#ins-after").checked && P.sel >= 0) { reorder(() => P.items.splice(P.sel + 1, 0, it)); P.sel += 1; }
    else { P.items.push(it); P.sel = P.items.length - 1; }
    save(); render();
  }

  // ---------------------------------------------------------------- map
  map.on("click", (e) => {
    if (!C.isPlanView() || S.measure || S.ctxClosed || S.geoDraw) return;
    if (P.survey) { P.survey.pts.push([e.latlng.lat, e.latlng.lng]); drawSurvey(); return; }
    addAt(e.latlng);
  });

  function iconFor(it, i) {
    const cur = S.st?.telemetry?.wp_current === i + 1 && S.st?.mode === "AUTO";
    const roi = ROI.includes(Number(it.command));
    const label = it.command == 22 ? "T" : it.command == 21 ? "L" : i + 1;
    return L.divIcon({ className: "", iconSize: [24, 24],
      html: `<div class="wp-icon ${roi ? "roi" : ""} ${cur ? "cur" : ""} ${P.sel === i ? "sel" : ""}">${label}</div>` });
  }

  function drawMap() {
    if (P.dragging) return drawLines();      // a new marker under the finger would end the drag
    layer.clearLayers();
    const pts = [];
    const h = S.st?.home;
    if (h && h.lat) pts.push([h.lat, h.lon]);
    const edit = C.isPlanView();
    const pos = posItems();
    let prevForMid = h && h.lat ? { ll: [h.lat, h.lon], i: -1 } : null;
    for (const [it, i] of pos) {
      const ll = [it.lat, it.lon];
      const roi = ROI.includes(Number(it.command));
      if (!roi) {
        // insert handle (between two consecutive points)
        if (edit && prevForMid) {
          const mid = [(prevForMid.ll[0] + ll[0]) / 2, (prevForMid.ll[1] + ll[1]) / 2];
          const at = i, src = [it, P.items[prevForMid.i]].find((x) => x && !isGround(x));      // altitude and reference belong together
          L.marker(mid, { icon: L.divIcon({ className: "", html: `<div class="wp-mid" title="${tt("Insert a point here")}">+</div>`, iconSize: [14, 14] }) })
            .on("click", (ev) => { L.DomEvent.stop(ev); const n = newItem({ lat: mid[0], lng: mid[1] }); if (src) { n.alt = src.alt; n.frame = src.frame; } reorder(() => P.items.splice(at, 0, n)); P.sel = at; save(); render(); })
            .addTo(layer);
        }
        pts.push(ll);
        prevForMid = { ll, i };
      }
      const m = L.marker(ll, { draggable: edit, icon: iconFor(it, i), zIndexOffset: P.sel === i ? 500 : 0 }).addTo(layer);
      m.bindTooltip(`${i + 1}: ${P.commands[it.command]?.name || it.command} · ${fmtU("alt", it.alt, 0)} ${uLabel("alt")} ${FRAME_NAME[it.frame] ?? ""}`, { direction: "top" });
      m.on("click", (ev) => { L.DomEvent.stop(ev); select(i); });
      m.on("dragstart", () => { P.dragging = true; });
      m.on("drag", (ev) => { const p = ev.target.getLatLng(); it.lat = p.lat; it.lon = p.lng; drawLines(); });
      m.on("dragend", () => { P.dragging = false; save(); render(); });
      if ([18, 19, 17].includes(Number(it.command)) && it.p3) {
        L.circle(ll, { radius: Math.abs(it.p3), color: "#f2b84b", weight: 1, fill: false }).addTo(layer);
      }
    }
    pathLine.setLatLngs(pts);
    // dashed line from the last point to home if the mission has RTL
    if (h && h.lat && P.items.some((x) => x.command == 20) && pts.length > 1) {
      L.polyline([pts[pts.length - 1], [h.lat, h.lon]], { color: "#f2b84b", weight: 2, dashArray: "6 6" }).addTo(layer);
    }
  }
  function drawLines() {
    const h = S.st?.home;
    const pts = (h && h.lat ? [[h.lat, h.lon]] : []).concat(posItems().filter(([it]) => !ROI.includes(Number(it.command))).map(([it]) => [it.lat, it.lon]));
    pathLine.setLatLngs(pts);
  }

  // ---------------------------------------------------------------- table
  function bearing(a, b) {
    const r = Math.PI / 180, y = Math.sin((b[1] - a[1]) * r) * Math.cos(b[0] * r);
    const x = Math.cos(a[0] * r) * Math.sin(b[0] * r) - Math.sin(a[0] * r) * Math.cos(b[0] * r) * Math.cos((b[1] - a[1]) * r);
    return (Math.atan2(y, x) / r + 360) % 360;
  }
  // distance, bearing (azimuth) and gradient from the previous positioned point for each item (MP: Dist / AZ / Grad)
  function legs() {
    const out = [];
    const h = S.st?.home;
    let prev = h && h.lat ? { ll: [h.lat, h.lon], alt: 0 } : null;
    let total = 0;
    for (const it of P.items) {
      if (hasPos(it) && (it.lat || it.lon) && !ROI.includes(Number(it.command))) {
        const ll = [it.lat, it.lon];
        if (prev) {
          const d = map.distance(prev.ll, ll);
          const grad = (height(it) - prev.alt) / d * 100;
          out.push({ d, az: bearing(prev.ll, ll), grad: d > 0.5 && Number.isFinite(grad) ? grad : null });
          total += d;
        } else out.push({ d: 0, az: null, grad: null });
        prev = { ll, alt: height(it) };
      } else out.push(null);
    }
    return { out, total };
  }

  const PCOLS = ["p1", "p2", "p3", "p4"];
  function render() {
    drawMap();
    const cmdOpts = (sel) => (P.commands[sel] ? "" : `<option value="${esc(sel)}" selected>MAV_CMD ${esc(sel)}</option>`) + Object.entries(P.commands).filter(([id, c]) => offered(c) || Number(id) === Number(sel)).map(([id, c]) =>
      `<option value="${id}" ${Number(id) === Number(sel) ? "selected" : ""}>${esc(c.name)}</option>`).join("");
    const { out: lg, total } = legs();
    const cur = S.st?.telemetry?.wp_current;
    const warnAlt = readSI($("#alt-warn")) || 0;
    // like MP: the P1–P4 column headers are named after the command of the selected row
    const hdef = fields(P.items[P.sel]?.command ?? 16);
    $("#wp-head").innerHTML = `<tr><th>#</th><th>${tt("Command")}</th>${PCOLS.map((k, n) => `<th title="${esc(hdef[k] || "")}">${esc(hdef[k] || `P${n + 1}`)}</th>`).join("")}
      <th>${tt("Latitude")}</th><th>${tt("Longitude")}</th><th>${tt("Altitude ({unit})", { unit: uLabel("alt") })}</th><th>${tt("Ref")}</th><th>${tt("Grad %")}</th><th>${tt("Distance")}</th><th>${tt("Bearing")}</th><th></th></tr>`;
    $("#wp-body").innerHTML = P.items.map((it, i) => {
      const pdef = fields(it.command);
      const pos = hasPos(it);
      const showLL = pos && !(HERE.includes(Number(it.command)) && !it.lat && !it.lon);   // without a position: where the vehicle is
      const p5 = pdef.p5 ? `<label class="inline">${esc(pdef.p5)} <input type="number" step="1" data-k="lat" value="${esc(it.lat)}"></label>` : "";
      const L_ = lg[i];
      const pc = PCOLS.map((k) => `<td class="p">${pdef[k] ? `<input type="number" step="any" data-k="${k}" value="${esc(it[k] ?? 0)}" title="${esc(pdef[k])}">` : ""}</td>`).join("");
      const low = isLow(it, warnAlt);
      return `<tr data-i="${i}" class="${P.sel === i ? "sel" : ""} ${cur === i + 1 ? "cur" : ""} ${low ? "low" : ""}">
        <td class="n" title="${tt("Select and show on map")}">${i + 1}</td>
        <td class="cmd"><select data-k="command">${cmdOpts(it.command)}</select></td>${pc}
        <td class="ll">${showLL ? `<input type="number" step="any" data-k="lat" value="${Number(it.lat).toFixed(7)}">` : p5}</td>
        <td class="ll">${showLL ? `<input type="number" step="any" data-k="lon" value="${Number(it.lon).toFixed(7)}">` : ""}</td>
        <td class="alt"><input type="number" step="any" data-k="alt" value="${esc(+fmtU("alt", it.alt, 2))}" ${pos || it.command == 22 ? "" : "disabled"}></td>
        <td class="fr"><select data-k="frame" ${pos ? "" : "disabled"}>${[3, 10, 0].map((f) => `<option value="${f}" ${Number(it.frame) === f ? "selected" : ""}>${FRAME_NAME[f]}</option>`).join("")}${FRAME_NAME[it.frame] ? "" : `<option value="${esc(it.frame)}" selected>MAV_FRAME ${esc(it.frame)}</option>`}</select></td>
        <td class="d">${L_?.grad != null ? L_.grad.toFixed(1) : ""}</td>
        <td class="d">${L_ ? fmtDist(L_.d) : ""}</td>
        <td class="d">${L_?.az != null ? `${L_.az.toFixed(0)}°` : ""}</td>
        <td class="ops"><button class="ghost small" data-op="below" title="${tt("Add a point below")}">＋</button><button class="ghost small" data-op="up" title="${tt("Up")}">↑</button><button class="ghost small" data-op="down" title="${tt("Down")}">↓</button><button class="ghost small danger" data-op="del" title="${tt("Delete")}">✕</button></td></tr>`;
    }).join("") || `<tr><td colspan="15" class="empty">${tt("The plan is empty — click the map to add points, or use \"Read from vehicle\" / \"Load from file\".")}</td></tr>`;

    const h = S.st?.home;
    $("#plan-home").innerHTML = h && h.lat
      ? `<span>${tt("Latitude")}</span><span>${h.lat.toFixed(7)}</span><span>${tt("Longitude")}</span><span>${h.lon.toFixed(7)}</span><span>${tt("Altitude (MSL)")}</span><span>${fmt(h.alt, 1)} m</span>`
      : `<span>—</span><span>${tt("vehicle not connected / no home")}</span>`;
    const spd = P.v.speed || 10;
    const nWp = P.items.filter((x) => hasPos(x)).length;
    const maxAlt = Math.max(0, ...P.items.filter((x) => FLOWN.includes(Number(x.command))).map((x) => height(x) || 0));
    const nLow = P.items.filter((x) => isLow(x, warnAlt)).length;
    const noHome = P.items.some((x) => hasPos(x) && Number.isNaN(height(x)));
    $("#plan-stats").innerHTML = `<span>${tt("Items")}</span><span>${tt("{items} ({n} with a position)", { items: P.items.length, n: nWp })}</span>
      <span>${tt("Route")}</span><span>${fmtDist(total)}</span>
      <span>${tt("Time")}</span><span>${flightTime()}</span>
      <span>${tt("WP speed")}</span><span>${fmtU("speed", spd)} ${uLabel("speed")}${P.v.speed ? "" : ` ${tt("(default)")}`}</span>
      <span>${tt("Highest")}</span><span>${fmtU("alt", maxAlt, 0)} ${uLabel("alt")}</span>` +
      (noHome ? `<span></span><span style="color:var(--err)">${tt("Altitudes above sea level cannot be compared: the altitude of home is not known")}</span>` : "") +
      (warnAlt > 0 ? `<span>${tt("Below warning")}</span><span style="color:${nLow ? "var(--err)" : "inherit"}">${tt("{n} points", { n: nLow })} &lt; ${fmtU("alt", warnAlt, 0)} ${uLabel("alt")}</span>` : "");
    $("#btn-wp-undo").disabled = !undo.length;
    drawProfile(lg);
  }
  function flightTime() {
    const v = P.v, plane = isPlane();
    const s = missionTime(P.items, { home: S.st?.home?.lat ? S.st.home : null, dist: (a, b) => map.distance(a, b), hasPos, plane, speed: v.speed || 10,
      height: (it) => (isGround(it) ? 0 : height(it) || 0), up: v.up || 2.5, down: v.down || 1.5, land: v.land || 0.5, landFrom: v.landFrom ?? 10,
      accel: v.accel || 2.5, radius: Math.abs(v.radius) || (plane ? 60 : 10), rtlAlt: v.rtlAlt });
    if (s === Infinity) return tt("no end (repeats or circles for ever)");
    return Number.isFinite(s) ? `~${(s / 60).toFixed(1)} ${tt("min")}` : "—";
  }
  const fmt = (v, d) => (Number.isFinite(Number(v)) ? Number(v).toFixed(d) : "—");

  // like MP's "Elevation graph": mission altitude along the route (relative to home); no terrain data
  function drawProfile(lg) {
    const cv = $("#alt-profile"); if (!cv || !cv.clientWidth) return;
    const dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
    cv.width = W * dpr; cv.height = H * dpr;
    const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    const pts = [[0, 0]]; let dist = 0;
    P.items.forEach((it, i) => { if (lg[i]) { dist += lg[i].d; if (Number.isFinite(height(it))) pts.push([dist, height(it)]); } });
    g.font = "10px system-ui"; g.fillStyle = "#8a93a0";
    if (pts.length < 2) { g.fillText(tt("No route"), 8, H / 2); return; }
    const maxD = Math.max(dist, 1), maxA = Math.max(...pts.map((p) => p[1]), 10) * 1.15;
    const X = (d) => 4 + d / maxD * (W - 8), Y = (a) => H - 14 - a / maxA * (H - 22);
    const warn = readSI($("#alt-warn")) || 0;
    if (warn > 0) { g.strokeStyle = "#ff6b6b88"; g.setLineDash([4, 4]); g.beginPath(); g.moveTo(0, Y(warn)); g.lineTo(W, Y(warn)); g.stroke(); g.setLineDash([]); }
    g.beginPath(); g.moveTo(X(0), Y(0)); for (const [d, a] of pts) g.lineTo(X(d), Y(a));
    g.lineTo(X(dist), H - 14); g.lineTo(X(0), H - 14); g.closePath();
    g.fillStyle = "#f2b84b33"; g.fill();
    g.beginPath(); pts.forEach(([d, a], k) => (k ? g.lineTo(X(d), Y(a)) : g.moveTo(X(d), Y(a)))); g.strokeStyle = "#f2b84b"; g.lineWidth = 2; g.stroke();
    g.fillStyle = "#f2b84b"; for (const [d, a] of pts.slice(1)) { g.beginPath(); g.arc(X(d), Y(a), 2.5, 0, 7); g.fill(); }
    g.fillStyle = "#8a93a0"; g.fillText(`${fmtU("alt", maxA / 1.15, 0)} ${uLabel("alt")}`, 6, 10); g.textAlign = "right"; g.fillText(fmtDist(dist), W - 4, H - 3); g.textAlign = "left";
  }
  $("#alt-warn").addEventListener("input", () => render());

  function markSel() {
    for (const tr of document.querySelectorAll("#wp-body tr")) tr.classList.toggle("sel", Number(tr.dataset.i) === P.sel);
  }
  // "Go to this WP": the items of the mission on the vehicle. The plan in the table can be another one, not written yet.
  async function updateWpSelect() {
    const m = S.st?.connected ? S.st.mission : null;
    const key = m && m.total !== 0 ? `${m.n}|${m.total}|${Object.keys(P.commands).length}` : "";
    if (key === P.wpKey) return;
    P.wpKey = key;
    const known = key ? await api("/api/flight/mission/known").catch(() => null) : null;        // without the commands the numbers are still right
    if (key !== P.wpKey) return;
    const sel = $("#act-wp"), was = sel.value;
    sel.innerHTML = Array.from({ length: key ? m.total ?? known?.commands?.length ?? 0 : 0 }, (_, i) => {
      const cmd = known?.commands?.[i];
      return `<option value="${i + 1}">${i + 1}${cmd == null ? "" : `: ${esc(P.commands[cmd]?.name || cmd)}`}</option>`;
    }).join("");
    if (Number(was) <= sel.options.length) sel.value = was;
  }

  $("#wp-body").addEventListener("change", (e) => {
    const tr = e.target.closest("tr"); if (!tr) return;
    const it = P.items[+tr.dataset.i]; const k = e.target.dataset.k; if (!k) return;
    if (e.target.value.trim() === "") { toast(tt("{name}: enter a valid number", { name: `#${+tr.dataset.i + 1}` }), "err"); return render(); }
    const was = hasGround(it);
    it[k] = k === "alt" ? toSI("alt", e.target.value) : Number(e.target.value);
    if (k === "command") {
      if (hasGround(it) && !was) Object.assign(it, GROUND);
      else if (was && !hasGround(it) && hasPos(it) && !it.alt) { const d = newItem(null); it.alt = d.alt; it.frame = d.frame; }
      for (const p of ["p1", "p2", "p3", "p4"]) if (!fields(it.command)[p]) it[p] = 0;
      if (hasPos(it) && !it.lat) {
        const prev = [...P.items.slice(0, +tr.dataset.i)].reverse().find((x) => x.lat && !ROI.includes(Number(x.command)));
        const c = map.getCenter();
        it.lat = prev?.lat ?? S.st?.telemetry?.lat ?? c.lat; it.lon = prev?.lon ?? S.st?.telemetry?.lon ?? c.lng;
        if (!it.alt && !hasGround(it)) { const d = newItem(null); it.alt = d.alt; it.frame = d.frame; }      // RTL has altitude 0
      }
      if (!hasPos(it)) { it.lat = it.command === PHOTO ? 1 : 0; it.lon = 0; }      // 1: takes a photo; the field has the place of the latitude
    }
    save(); render();
  });
  $("#wp-body").addEventListener("click", (e) => {
    const tr = e.target.closest("tr"); if (!tr || tr.dataset.i === undefined) return;
    const i = +tr.dataset.i;
    const op = e.target.dataset.op;
    if (op === "del") { remove(i); save(); return render(); }
    if (op === "below") {
      const a = P.items[i], b = P.items.slice(i + 1).find((x) => hasPos(x) && (x.lat || x.lon));
      const n = newItem(null, Number(a.command) === 82 ? 82 : 16);
      if (hasPos(a) && (a.lat || a.lon)) {
        n.lat = b ? (a.lat + b.lat) / 2 : a.lat + 0.0002; n.lon = b ? (a.lon + b.lon) / 2 : a.lon;
        if (!isGround(a)) { n.alt = a.alt; n.frame = a.frame; }
      } else { const c = map.getCenter(); n.lat = c.lat; n.lon = c.lng; }
      reorder(() => P.items.splice(i + 1, 0, n)); P.sel = i + 1; save(); return render();
    }
    if (op === "up" && i > 0) { reorder(() => { [P.items[i - 1], P.items[i]] = [P.items[i], P.items[i - 1]]; }); P.sel = i - 1; save(); return render(); }
    if (op === "down" && i < P.items.length - 1) { reorder(() => { [P.items[i + 1], P.items[i]] = [P.items[i], P.items[i + 1]]; }); P.sel = i + 1; save(); return render(); }
    if (e.target.closest("td.n") || (!e.target.closest("input,select,button") && P.sel !== i)) select(i, true);
    else if (P.sel !== i && e.target.closest("input,select")) { P.sel = i; drawMap(); markSel(); }
  });
  document.addEventListener("keydown", (e) => {
    // shortcuts must not work while a dialog is open or a button has focus; Backspace never deletes (#15)
    if (C.isPlanView() && (e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z" && !e.target.closest("input,textarea,dialog") && !document.querySelector("dialog[open]")) {
      e.preventDefault(); return undoLast();
    }
    if (!C.isPlanView() || e.target.closest("input,select,textarea,button,dialog") || document.querySelector("dialog[open]")) return;
    if (e.key === "Delete" && P.sel >= 0) { remove(P.sel); save(); render(); }
    if (e.key === "ArrowDown" && P.sel < P.items.length - 1) select(P.sel + 1, true);
    if (e.key === "ArrowUp" && P.sel > 0) select(P.sel - 1, true);
  });

  // ---------------------------------------------------------------- toolbar
  $("#btn-wp-takeoff").onclick = () => {
    const t = S.st?.telemetry || {}; const c = map.getCenter();
    reorder(() => P.items.unshift({ ...newItem({ lat: t.lat ?? c.lat, lng: t.lon ?? c.lng }, 22), lat: 0, lon: 0 }));
    P.sel = 0; save(); render();
  };
  $("#btn-wp-rtl").onclick = () => { P.items.push({ ...newItem(null, 20), alt: 0 }); save(); render(); };
  $("#btn-wp-land").onclick = () => {
    const last = [...P.items].reverse().find((x) => hasPos(x) && (x.lat || x.lon) && ![...ROI, 179].includes(Number(x.command)));      // 179: DO_SET_HOME
    P.items.push({ ...newItem(last ? { lat: last.lat, lng: last.lon } : null, 21), ...GROUND }); save(); render();
  };
  $("#btn-wp-alt-all").onclick = () => {
    const alt = boxSI($("#def-alt")), frame = Number($("#def-frame").value);
    if (!(alt > 0 || (frame === 0 && Number.isFinite(alt)))) return toast(tt("Enter a positive value"), "err");
    for (const it of P.items) if (FLOWN.includes(Number(it.command))) { it.alt = alt; it.frame = frame; }
    save(); render(); toast(tt("All points {alt} {unit} ({frame})", { alt: $("#def-alt").value, unit: uLabel("alt"), frame: FRAME_NAME[frame] }), "ok");
  };
  $("#btn-wp-reverse").onclick = () => {
    const it = (command, p) => ({ ...newItem(null, command), alt: 0, frame: 3, ...p });
    const r = reverseRoute(P.items, (kind) => (kind === "photos" ? it(206) : kind === "target" ? it(197) : P.v.speed ? it(178, { p1: isPlane() ? 0 : 1, p2: P.v.speed }) : null));
    if (r.bad !== undefined) {
      const c = P.items[r.bad].command;
      return toast(tt("The order was not changed: item {n} ({name}) would act in the wrong place — remove it first", { n: r.bad + 1, name: P.commands[c]?.name || c }), "err");
    }
    P.items = r.items; P.sel = -1;
    save(); render();
  };
  $("#btn-wp-undo").onclick = undoLast;
  $("#btn-wp-clear").onclick = async () => { if (!P.items.length || await ask(tt("Clear the plan?"))) { P.items = []; P.sel = -1; save(); render(); } };
  $("#btn-wp-read").onclick = () => act(async () => {
    const r = await api("/api/flight/mission", { timeout: 120000 });
    P.items = r.result.items.map((x) => withFrame({ command: x.command, frame: x.frame, p1: x.p1, p2: x.p2, p3: x.p3, p4: x.p4, lat: x.lat, lon: x.lon, alt: x.alt }));
    P.sel = -1; save(); render(); fit();
    return tt("{items} mission items read from the vehicle", { items: P.items.length });
  });
  $("#btn-wp-write").onclick = () => act(async () => {
    if (!P.items.length) throw new Error(tt("The plan is empty"));
    const bad = P.items.findIndex((it) => hasPos(it) && !HERE.includes(Number(it.command)) && !it.lat && !it.lon);
    if (bad >= 0) throw new Error(tt("Item {bad} has no position", { bad: bad + 1 }));
    const jump = P.items.findIndex((it) => Number(it.command) === 177 && !(Number.isInteger(it.p1) && it.p1 >= 1 && it.p1 <= P.items.length));
    if (jump >= 0) throw new Error(tt("Item {n}: the target of the jump does not exist", { n: jump + 1 }));
    const r = await api("/api/flight/mission", { method: "POST", body: { items: P.items }, timeout: 120000 });
    // show the read-back verification and the server warnings (#2); add the takeoff warning to the message (#3)
    if (r.verified === false) throw new Error(tt("Mission written, but the mission read back from the vehicle is DIFFERENT — write it again and check"));
    const notes = [...(r.warnings || [])];
    if (![22, 84].includes(Number(P.items[0].command))) notes.push(tt("the mission does not start with TAKEOFF (needed for AUTO from the ground)"));
    return `${tt("{result} mission items written to the vehicle and verified", { result: r.result })}${notes.length ? ` ${tt("— Warning:")} ${notes.join(" · ")}` : ""}`;
  });
  $("#btn-wp-clear-veh").onclick = async () => {
    if (await ask(tt("Delete the mission on the vehicle?"))) act(() => api("/api/flight/mission", { method: "DELETE" }), tt("Mission on the vehicle deleted"));
  };

  // ---------------------------------------------------------------- file (.waypoints, QGC WPL 110)
  $("#btn-wp-save").onclick = () => {
    const h = S.st?.home || { lat: P.items.find((x) => x.lat)?.lat || 0, lon: P.items.find((x) => x.lat)?.lon || 0, alt: 0 };
    const rows = [[0, 1, 0, 16, 0, 0, 0, 0, h.lat, h.lon, h.alt, 1],
      ...P.items.map((it, i) => [i + 1, 0, it.frame ?? 3, it.command, it.p1, it.p2, it.p3, it.p4, it.lat, it.lon, it.alt, 1])];
    const text = "QGC WPL 110\n" + rows.map((r) => r.map((v, k) => (k >= 8 && k <= 9 ? Number(v).toFixed(8) : v)).join("\t")).join("\n") + "\n";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = `mission_${fileTime()}.waypoints`; a.click();
  };
  $("#wp-file").onchange = async (e) => {
    const f = e.target.files[0]; e.target.value = ""; if (!f) return;
    const lines = (await f.text()).split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    if (!/^QGC WPL/.test(lines[0] || "")) return toast(tt("Supported format: QGC WPL 110 (.waypoints)"), "err");
    // a mission with a missing or unreadable point must not be flown: all lines or nothing
    const rows = lines.slice(1).map((l) => l.split(/\s+/).map(Number));
    const bad = rows.findIndex((r) => r.length < 12 || !r.slice(0, 11).every(Number.isFinite));
    if (bad >= 0) return toast(tt("The file is damaged: \"{line}\" cannot be read — nothing was loaded", { line: lines[bad + 1].slice(0, 60) }), "err");
    const items = rows.filter((r) => r[0] !== 0).map((r) => withFrame({ command: r[3], frame: r[2], p1: r[4], p2: r[5], p3: r[6], p4: r[7], lat: r[8], lon: r[9], alt: r[10] }));
    if (!items.length) return toast(tt("The file has no mission items"), "err");
    P.items = items;
    P.sel = -1; save(); render(); fit();
    toast(tt("{items} items loaded from the file", { items: P.items.length }), "ok");
  };

  // ---------------------------------------------------------------- point radii (vehicle parameters)
  // [parameter, how many of its units make one metre (per second)]; newer names first, then those of ArduPlane
  const RADII = { wp: [["WP_RADIUS_M", 1], ["WPNAV_RADIUS", 100], ["WP_RADIUS", 1]], loiter: [["CIRCLE_RADIUS_M", 1], ["CIRCLE_RADIUS", 100], ["WP_LOITER_RAD", 1]] };
  const VALUES = { speed: [["WP_SPD", 1], ["WPNAV_SPEED", 100], ["AIRSPEED_CRUISE", 1], ["TRIM_ARSPD_CM", 100]], up: [["WP_SPD_UP", 1], ["WPNAV_SPEED_UP", 100], ["TECS_CLMB_MAX", 1]],
    down: [["WP_SPD_DN", 1], ["WPNAV_SPEED_DN", 100], ["TECS_SINK_MIN", 1]], accel: [["WP_ACC", 1], ["WPNAV_ACCEL", 100]], land: [["LAND_SPD_MS", 1], ["LAND_SPEED", 100]],
    landFrom: [["LAND_ALT_LOW_M", 1], ["LAND_ALT_LOW", 100]], rtlAlt: [["RTL_ALT_M", 1], ["RTL_ALT", 100], ["RTL_ALTITUDE", 1], ["ALT_HOLD_RTL", 100]], radius: RADII.loiter };
  function loadValues(ps) {
    const have = new Map(ps.map((p) => [p.name, p.value])), plane = isPlane();
    const own = ([n]) => have.has(n) && !(plane && n.startsWith("WP_SPD"));
    P.v = Object.fromEntries(Object.entries(VALUES).map(([k, list]) => [k, list.find(own)]).filter(([, hit]) => hit).map(([k, [n, scale]]) => [k, have.get(n) / scale]));
  }
  let radiusParams = null;   // {wp: [name, scale], loiter: [...]}
  function loadRadii(ps) {
    const have = new Map(ps.map((p) => [p.name, p.value]));
    radiusParams = {};
    for (const [k, list] of Object.entries(RADII)) {
      const hit = list.find(([n]) => have.has(n));
      const inp = $(k === "wp" ? "#wp-radius" : "#loiter-radius");
      if (hit) { radiusParams[k] = hit; inp.value = +toDisp("dist", have.get(hit[0]) / hit[1]).toFixed(2); inp.disabled = false; inp.title = hit[0]; }
      else { inp.value = ""; inp.disabled = true; }
    }
    $("#btn-radius-write").disabled = !Object.keys(radiusParams).length;
  }
  $("#btn-radius-write").onclick = () => act(async () => {
    const out = [], todo = [["wp", "#wp-radius"], ["loiter", "#loiter-radius"]].filter(([k]) => radiusParams?.[k]).map(([k, id]) => [radiusParams[k], boxSI($(id))]);
    if (!todo.every(([[name], v]) => v >= 0 || (name === "WP_LOITER_RAD" && Number.isFinite(v)))) throw new Error(tt("Invalid radius"));
    for (const [rp, v] of todo) {
      await api("/api/vehicle/param", { method: "POST", body: { name: rp[0], value: v * rp[1] } });
      out.push(`${rp[0]}=${v * rp[1]}`);
    }
    return `${tt("Written:")} ${out.join(", ")}`;
  });

  // ---------------------------------------------------------------- map right click (plan screen)
  function ctxMenu(ll) {
    const opts = [
      ["wp", tt("＋ Point here (WP)")], ["spline", tt("∿ Spline point")],
      ["loiter_unlim", tt("⟳ Loiter (unlimited)")], ["loiter_turns", tt("⟳ Loiter (turns)")], ["loiter_time", tt("⟳ Loiter (time)")],
      ["land", tt("⤓ Land here")], ["roi", tt("◎ Point here (ROI)")],
      ["takeoff", tt("⤒ Takeoff (at start)")], ["rtl", tt("⌂ RTL (at end)")], ["jump", tt("↺ Jump (DO_JUMP)…")],
      ["measure", tt("📏 Measure distance (from here)")], ["clear", tt("✕ Clear plan")],
    ];
    const html = opts.map(([a, l]) => `<button data-a="${a}">${l}</button>`).join("");
    const run = async (a) => {
      const at = (cmd, patch) => addAt(ll, cmd, patch);
      if (a === "wp") at(16);
      if (a === "spline") at(82);
      if (a === "loiter_unlim") at(17);
      if (a === "loiter_turns") { const n = Number(await askText(tt("How many turns?"), "3")); if (n > 0) at(18, { p1: n }); }
      if (a === "loiter_time") { const n = Number(await askText(tt("How many seconds?"), "30")); if (n > 0) at(19, { p1: n }); }
      if (a === "land") at(21, GROUND);
      if (a === "roi") at(201, GROUND);
      if (a === "takeoff") $("#btn-wp-takeoff").click();
      if (a === "rtl") $("#btn-wp-rtl").click();
      if (a === "jump") {
        const target = await askText(tt("Jump to which point? (1–{items})", { items: P.items.length }), "1");
        if (target === null) return;
        const to = Number(target);
        if (!(Number.isInteger(to) && to >= 1 && to <= P.items.length)) return toast(tt("Invalid point number"), "err");
        const times = await askText(tt("How many times to repeat? (-1 = forever)"), "1");
        if (times === null) return;
        const rep = Number(times.trim() || NaN);      // an empty box is not 0
        if (!Number.isInteger(rep) || rep < -1) return toast(tt("Invalid repeat count"), "err");
        P.items.push({ ...newItem(null, 177), lat: 0, lon: 0, alt: 0, p1: to, p2: rep }); P.sel = P.items.length - 1; save(); render();
      }
      if (a === "measure") C.measureFrom?.(ll);
      if (a === "clear") $("#btn-wp-clear").click();
    };
    return { html, run };
  }

  function fit() {
    const pts = posItems().map(([it]) => [it.lat, it.lon]);
    if (pts.length) map.fitBounds(pts, { padding: [40, 40], maxZoom: 19 });
  }

  // ---------------------------------------------------------------- survey grid
  $("#btn-survey").onclick = () => {
    if (!C.isPlanView()) document.querySelector('#tabs [data-view="plan"]').click();
    P.survey = { pts: [] }; $("#survey").classList.remove("hidden"); drawSurvey();
    toast(tt("Click the map to draw the corners of the survey area"), "ok");
  };
  $("#sv-cancel").onclick = () => { P.survey = null; svLayer.clearLayers(); $("#survey").classList.add("hidden"); };
  for (const id of ["#sv-spacing", "#sv-angle"]) $(id).addEventListener("input", () => drawSurvey());

  function drawSurvey() {
    svLayer.clearLayers();
    if (!P.survey) return;
    const pts = P.survey.pts;
    if (pts.length) L.polygon(pts, { color: "#3aa0ff", weight: 2, fillOpacity: .12 }).addTo(svLayer);
    pts.forEach((p, k) => {
      L.marker(p, { draggable: true, icon: L.divIcon({ className: "", html: `<div class="sv-vertex"></div>`, iconSize: [12, 12] }) })
        .on("drag", (e) => { const q = e.target.getLatLng(); pts[k] = [q.lat, q.lng]; })
        .on("dragend", () => drawSurvey())
        .on("contextmenu", (e) => { L.DomEvent.stop(e); pts.splice(k, 1); drawSurvey(); })
        .addTo(svLayer);
    });
    const lines = surveyLines();
    if (lines.length) L.polyline(lines.flat(), { color: "#3ecf8e", weight: 1.5 }).addTo(svLayer);
    const len = lines.reduce((a, l) => a + map.distance(l[0], l[1]), 0);
    $("#sv-info").textContent = pts.length < 3 ? tt("{pts} corners (at least 3)", { pts: pts.length })
      : tt("{n} lines · {dist} · area {area}", { n: lines.length, dist: fmtDist(len), area: fmtArea(polyArea(pts)) });
  }

  function polyArea(pts) {          // shoelace formula on the local plane (m²)
    const lat0 = pts.reduce((a, p) => a + p[0], 0) / pts.length, mLon = 111320 * Math.cos(lat0 * Math.PI / 180);
    const xy = pts.map(([la, lo]) => [lo * mLon, la * 111320]);
    let a = 0; for (let k = 0; k < xy.length; k++) { const [x1, y1] = xy[k], [x2, y2] = xy[(k + 1) % xy.length]; a += x1 * y2 - x2 * y1; }
    return Math.abs(a) / 2;
  }
  const fmtArea = (m2) => (m2 >= 10000 ? `${(m2 / 10000).toFixed(2)} ha` : `${m2.toFixed(0)} m²`);

  function surveyLines() {
    const pts = P.survey?.pts || [];
    const spacing = Number($("#sv-spacing").value), ang = (90 - Number($("#sv-angle").value)) * Math.PI / 180;       // compass direction -> from east, against the clock
    if (pts.length < 3 || !(spacing > 0)) return [];
    const lat0 = pts.reduce((a, p) => a + p[0], 0) / pts.length, lon0 = pts.reduce((a, p) => a + p[1], 0) / pts.length;
    const mLat = 111320, mLon = 111320 * Math.cos(lat0 * Math.PI / 180);
    const toXY = ([la, lo]) => { const x = (lo - lon0) * mLon, y = (la - lat0) * mLat;
      return [x * Math.cos(-ang) - y * Math.sin(-ang), x * Math.sin(-ang) + y * Math.cos(-ang)]; };
    const toLL = ([x, y]) => { const xx = x * Math.cos(ang) - y * Math.sin(ang), yy = x * Math.sin(ang) + y * Math.cos(ang);
      return [lat0 + yy / mLat, lon0 + xx / mLon]; };
    const poly = pts.map(toXY);
    const ys = poly.map((p) => p[1]);
    // As many lines as the width needs, in its middle: no edge is farther from a line than half the spacing
    const low = Math.min(...ys), width = Math.max(...ys) - low, n = Math.max(1, Math.ceil(width / spacing - 0.05));
    const parts = [];                      // a line of an area with a bay has several pieces; the pieces of one arm are flown together
    for (let i = 0; i < n; i++) {
      const y = low + width / 2 + (i - (n - 1) / 2) * spacing;
      const xs = [];
      for (let k = 0; k < poly.length; k++) {
        const [a, b] = [poly[k], poly[(k + 1) % poly.length]];
        if ((a[1] <= y && b[1] > y) || (b[1] <= y && a[1] > y)) xs.push(a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0]));
      }
      if (xs.length < 2) continue;
      xs.sort((p, q) => p - q);
      const pieces = [];
      for (let k = 0; k + 1 < xs.length; k += 2) if (xs[k + 1] - xs[k] > 0.5) pieces.push([xs[k], xs[k + 1]]);
      const meets = (p) => parts.filter((q) => q.at === i - 1 && q.x[0] < p[1] && p[0] < q.x[1]);
      const next = pieces.map((p) => [p, meets(p)]);
      for (const [p, before] of next) {
        const own = before.length === 1 && next.filter(([, b]) => b.includes(before[0])).length === 1 ? before[0] : null;
        const part = own ?? { lines: [] };
        if (!own) parts.push(part);
        part.lines.push([[p[0], y], [p[1], y]]); part.at = i; part.x = p;
      }
    }
    const out = [];
    let at = null;
    for (const part of parts) {
      const ends = part.lines[0];
      let flip = at && Math.hypot(ends[1][0] - at[0], ends[1][1] - at[1]) < Math.hypot(ends[0][0] - at[0], ends[0][1] - at[1]);
      for (const [k, l] of part.lines.entries()) {
        const line = flip ? [l[1], l[0]] : l;
        flip = !flip; at = line[1];
        const ll = line.map(toLL);
        ll.first = k === 0;
        out.push(ll);
      }
    }
    return out;
  }

  $("#sv-make").onclick = () => {
    const lines = surveyLines();
    if (!lines.length) return toast(tt("The area must have at least 3 corners"), "err");
    const trig = Number($("#sv-trig").value);
    const add = [];
    const trigger = (p1) => ({ ...newItem(null, 206), lat: 0, lon: 0, p1 });
    if (trig > 0) add.push(trigger(trig));
    lines.forEach((l, k) => {
      if (trig > 0 && k && l.first) add.push(trigger(0));                      // no photos on the way to the other arm of the area
      add.push(newItem({ lat: l[0][0], lng: l[0][1] }));
      if (trig > 0 && k && l.first) add.push(trigger(trig));
      add.push(newItem({ lat: l[1][0], lng: l[1][1] }));
    });
    if (trig > 0) add.push(trigger(0));
    P.items.push(...add);
    P.survey = null; svLayer.clearLayers(); $("#survey").classList.add("hidden");
    save(); render();
    toast(tt("Survey: {lines} lines, {lines2} points added", { lines: lines.length, lines2: lines.length * 2 }), "ok");
  };

  // Refused while another browser has control: without the list no command can be chosen, so it is asked for again.
  let askedAt = -Infinity;
  async function loadCommands() {
    if (Object.keys(P.commands).length || performance.now() - askedAt < 2000) return;
    askedAt = performance.now();
    try { P.commands = await api("/api/flight/commands"); render(); } catch {}
  }

  // ---------------------------------------------------------------- external interface
  return {
    async init() {
      await loadCommands();
      render();
    },
    render,
    addAt: (ll) => addAt(ll),
    ctxMenu,
    onTelemetry() {
      updateWpSelect();
      const cur = `${S.st?.telemetry?.wp_current}|${S.st?.mode}|${S.st?.home?.lat}|${S.st?.home?.lon}|${S.st?.home?.alt}|${S.st?.connected}|${S.st?.autopilot}`;
      if (cur !== P.lastCur) {
        P.lastCur = cur;
        if (!document.activeElement?.closest?.("#wp-body")) render();
      }
      // vehicle parameters (WP speed, radii): once, when the list is COMPLETE; again when the link/vehicle changes (#7)
      const pkey = S.st?.connected && S.st?.params_complete ? `${S.st.firmware}|${S.st.params_complete}` : null;
      if (!pkey && P.paramKey) { P.paramKey = null; P.v = {}; loadRadii([]); render(); }
      loadCommands();
      if (pkey && P.paramKey !== pkey) {
        P.paramKey = pkey;
        api("/api/vehicle/params", { timeout: 20000 }).then((ps) => {
          loadValues(ps);
          loadRadii(ps);
          render();
        }).catch(() => { P.paramKey = null; });
      }
    },
  };
}
