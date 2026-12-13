// Geofence ve rally noktaları (Mission Planner Flight Plan: "Geo-Fence" ve "Rally Points").
// Şekiller: izin/yasak çokgen, izin/yasak daire, fence dönüş noktası; rally noktaları (irtifalı).
// Araçla MAVLink görev protokolünün FENCE (1) ve RALLY (2) türleriyle alışveriş yapılır.
import { $, esc, loadJSON, saveJSON } from "./util.js";
import { label as uLabel, fmtU, toSI, fmtDist } from "./units.js";

const CMD = { RET: 5000, POLY_IN: 5001, POLY_OUT: 5002, CIRC_IN: 5003, CIRC_OUT: 5004, RALLY: 5100 };
const num = (v) => Number.isFinite(Number(v));

// Tarayıcıda saklanan veri kurcalanmış olabilir: yalnız beklenen biçimi al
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
    if (r && num(r.lat) && num(r.lon) && num(r.alt)) out.rally.push({ lat: Number(r.lat), lon: Number(r.lon), alt: Number(r.alt) });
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
      const n = Math.max(1, Math.round(Number(it.p1)) || 1);
      out.push({ type: "poly", incl: cmd === CMD.POLY_IN, pts: items.slice(i, i + n).map((x) => [x.lat, x.lon]) });
      i += n; continue;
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

  // ---------------------------------------------------------------- çizim
  function render() {
    layer.clearLayers();
    G.fence.forEach((s, k) => {
      const st = s.incl ? STYLE.in : STYLE.out;
      if (s.type === "poly") {
        L.polygon(s.pts, { ...st, interactive: false }).addTo(layer);
        if (edit()) s.pts.forEach((p, j) => vertex(p, s.incl, (ll) => { s.pts[j] = ll; }, () => {
          if (s.pts.length <= 3) return toast("Çokgen en az 3 köşe — şekli listeden silin", "err");
          s.pts.splice(j, 1); save(); render();
        }));
      }
      if (s.type === "circle") {
        L.circle(s.c, { ...st, radius: s.r, interactive: false }).addTo(layer);
        if (edit()) vertex(s.c, s.incl, (ll) => { s.c = ll; }, null);
      }
      if (s.type === "return") {
        const m = L.marker(s.c, { draggable: edit(), icon: L.divIcon({ className: "", html: `<div class="fret-icon" title="Fence dönüş noktası">⚑</div>`, iconSize: [18, 18] }) }).addTo(layer);
        m.on("dragend", (e) => { const q = e.target.getLatLng(); s.c = [q.lat, q.lng]; save(); render(); });
      }
    });
    G.rally.forEach((r, k) => {
      const m = L.marker([r.lat, r.lon], { draggable: edit(), icon: L.divIcon({ className: "", html: `<div class="rally-icon">R${k + 1}</div>`, iconSize: [20, 20] }) }).addTo(layer);
      m.bindTooltip(`Rally ${k + 1} · ${fmtU("alt", r.alt, 0)} ${uLabel("alt")}`, { direction: "top" });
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
    const name = (s) => s.type === "poly" ? `${s.incl ? "İzin" : "Yasak"} çokgen · ${s.pts.length} köşe`
      : s.type === "circle" ? `${s.incl ? "İzin" : "Yasak"} daire` : "Dönüş noktası";
    $("#geo-list").innerHTML = G.fence.map((s, k) => `<div class="gi" data-f="${k}">
        <span class="sw" style="background:${s.type === "return" ? "#f2b84b" : s.incl ? "#3ecf8e" : "#ff6b6b"}"></span>
        <span class="t">${name(s)}</span>
        ${s.type === "circle" ? `<input type="number" min="1" data-r="${k}" value="${esc(+fmtU("dist", s.r, 0))}" title="Yarıçap (${uLabel("dist")})">` : ""}
        <button class="ghost small" data-zoom="f${k}" title="Haritada göster">⌖</button><button class="ghost small danger" data-del="f${k}" title="Sil">✕</button></div>`).join("") +
      G.rally.map((r, k) => `<div class="gi"><span class="sw" style="background:#c792ff"></span><span class="t">Rally ${k + 1}</span>
        <input type="number" min="1" data-ralt="${k}" value="${esc(+fmtU("alt", r.alt, 0))}" title="İrtifa (${uLabel("alt")}, eve göre)">
        <button class="ghost small" data-zoom="r${k}">⌖</button><button class="ghost small danger" data-del="r${k}">✕</button></div>`).join("")
      || `<div class="help">Fence ve rally yok. Yukarıdan bir araç seçip haritaya tıklayın.</div>`;
  }

  // ---------------------------------------------------------------- çizim modları
  function startDraw(mode) {
    if (!edit()) document.querySelector('#tabs [data-view="plan"]').click();
    cancelDraw();
    G.draw = { mode, pts: [] };
    S.geoDraw = true;
    for (const b of document.querySelectorAll("[data-geo]")) b.classList.toggle("on", b.dataset.geo === mode);
    const txt = { poly_in: "İzin alanının köşelerine tıklayın, sonra Bitir.", poly_out: "Yasak alanın köşelerine tıklayın, sonra Bitir.",
      circle_in: "Dairenin merkezine, sonra kenarına tıklayın.", circle_out: "Dairenin merkezine, sonra kenarına tıklayın.",
      rally: "Rally noktası için haritaya tıklayın (birden çok olabilir), sonra Bitir.", return: "Dönüş noktası için haritaya tıklayın." }[mode];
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
    if (d.mode.startsWith("poly")) { d.pts.push(ll); drawPreview(); $("#geo-draw-text").textContent = `${d.pts.length} köşe — devam edin ya da Bitir (en az 3).`; return; }
    if (d.mode.startsWith("circle")) {
      if (!d.pts.length) { d.pts.push(ll); drawPreview(); $("#geo-draw-text").textContent = "Şimdi dairenin kenarına tıklayın."; return; }
      const r = Math.round(map.distance(d.pts[0], ll));
      if (r < 1) return toast("Yarıçap çok küçük", "err");
      G.fence.push({ type: "circle", incl: d.mode === "circle_in", c: d.pts[0], r });
      save(); cancelDraw(); render(); toast(`Daire eklendi (yarıçap ${fmtDist(r)})`, "ok"); return;
    }
    if (d.mode === "rally") {
      const alt = toSI("alt", $("#def-alt").value) || 30;
      G.rally.push({ lat: ll[0], lon: ll[1], alt }); save(); render(); return;
    }
    if (d.mode === "return") {
      G.fence = G.fence.filter((s) => s.type !== "return");
      G.fence.push({ type: "return", c: ll }); save(); cancelDraw(); render();
    }
  });
  $("#geo-finish").onclick = () => {
    const d = G.draw; if (!d) return;
    if (d.mode.startsWith("poly")) {
      if (d.pts.length < 3) return toast("Çokgen için en az 3 köşe gerekli", "err");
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
    if (!(v > 0)) { toast("Pozitif bir değer girin", "err"); return render(); }
    if (r !== undefined) G.fence[Number(r)].r = v;
    if (ra !== undefined) G.rally[Number(ra)].alt = v;
    save(); render();
  });
  $("#geo-clear").onclick = () => {
    if ((G.fence.length || G.rally.length) && !confirm("Plandaki fence ve rally noktaları temizlensin mi? (Araçtakiler silinmez; silmek için sonra 'Araca yaz'.)")) return;
    G.fence = []; G.rally = []; save(); render();
  };

  // ---------------------------------------------------------------- araçla alışveriş
  $("#geo-read").onclick = () => act(async () => {
    const f = await api("/api/flight/fence", { timeout: 60000 });
    const r = await api("/api/flight/rally", { timeout: 60000 });
    G.fence = fromFenceItems(f.result.items); G.rally = r.result.items.map((x) => ({ lat: x.lat, lon: x.lon, alt: x.alt }));
    save(); render(); loadParams();
    return `Araçtan okundu: ${G.fence.length} fence şekli, ${G.rally.length} rally noktası`;
  });
  $("#geo-write").onclick = () => act(async () => {
    const fence = toFenceItems(G.fence), rally = G.rally.map((r) => ({ command: CMD.RALLY, lat: r.lat, lon: r.lon, alt: r.alt, p1: 0 }));
    if (!confirm(`Araca yazılacak:\n• ${G.fence.length} fence şekli (${fence.length} öğe)\n• ${G.rally.length} rally noktası\n\nBoş olanlar araçta SİLİNİR. Devam edilsin mi?`)) return "İptal edildi";
    const a = await api("/api/flight/fence", { method: "POST", body: { items: fence }, timeout: 60000 });
    const b = await api("/api/flight/rally", { method: "POST", body: { items: rally }, timeout: 60000 });
    if (a.verified === false || b.verified === false) throw new Error("Yazıldı ama araçtan geri okunan farklı — yeniden okuyup kontrol edin");
    const warn = [...(a.warnings || []), ...(b.warnings || [])];
    const off = Number(P.params.FENCE_ENABLE ?? 1) === 0 && fence.length;
    return `Fence ve rally araca yazıldı ve doğrulandı${warn.length ? ` — Uyarı: ${warn.join(" · ")}` : ""}${off ? " — DİKKAT: FENCE_ENABLE kapalı, fence etkin değil" : ""}`;
  });

  // ---------------------------------------------------------------- fence parametreleri
  const P = { params: {}, meta: {} };
  const FP = ["FENCE_ENABLE", "FENCE_TYPE", "FENCE_ACTION", "FENCE_RADIUS", "FENCE_ALT_MAX", "FENCE_ALT_MIN", "FENCE_MARGIN"];
  const TYPE_BITS = [[1, "Max irtifa"], [2, "Daire (ev merkezli)"], [4, "Çokgen/daireler"], [8, "Min irtifa"]];
  async function loadParams() {
    if (!S.st?.connected || !S.st?.params_complete) { $("#geo-params").innerHTML = `<div class="help">Araç bağlı değil / parametreler okunuyor.</div>`; return; }
    try {
      const list = await api("/api/vehicle/params", { timeout: 20000 });
      for (const p of list) if (FP.includes(p.name)) { P.params[p.name] = p.value; P.meta[p.name] = p; }
      renderParams();
    } catch (e) { toast(e.message, "err"); }
  }
  function renderParams() {
    const p = P.params;
    if (!("FENCE_ENABLE" in p)) { $("#geo-params").innerHTML = `<div class="help">Bu araçta fence parametreleri yok.</div>`; return; }
    const act = P.meta.FENCE_ACTION?.v || {};
    const field = (n, kind, lab) => n in p ? `<label class="row">${lab} (<span>${uLabel(kind)}</span>) <input type="number" data-fp="${n}" data-kind="${kind}" value="${esc(+fmtU(kind, p[n], 1))}"></label>` : "";
    $("#geo-params").innerHTML = `
      <label class="row chk"><input type="checkbox" data-fp="FENCE_ENABLE" ${p.FENCE_ENABLE ? "checked" : ""}> Fence etkin (FENCE_ENABLE)</label>
      <div class="bits">${TYPE_BITS.map(([b, l]) => `<label class="chk"><input type="checkbox" data-bit="${b}" ${(p.FENCE_TYPE & b) ? "checked" : ""}> ${l}</label>`).join("")}</div>
      <label class="row">İhlalde <select data-fp="FENCE_ACTION">${Object.entries(act).map(([k, v]) => `<option value="${esc(k)}" ${Number(k) === p.FENCE_ACTION ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>
      ${field("FENCE_RADIUS", "dist", "Daire yarıçapı")}${field("FENCE_ALT_MAX", "alt", "Max irtifa")}${field("FENCE_ALT_MIN", "alt", "Min irtifa")}${field("FENCE_MARGIN", "dist", "Pay")}
      <button class="primary small wide" id="geo-params-write">Fence ayarlarını yaz</button>`;
  }
  $("#geo-params").addEventListener("click", (e) => {
    if (e.target.id !== "geo-params-write") return;
    const box = $("#geo-params"), want = {};
    want.FENCE_ENABLE = box.querySelector('[data-fp="FENCE_ENABLE"]').checked ? 1 : 0;
    want.FENCE_TYPE = [...box.querySelectorAll("[data-bit]")].reduce((a, el) => a | (el.checked ? Number(el.dataset.bit) : 0), 0);
    if (box.querySelector('[data-fp="FENCE_ACTION"]')) want.FENCE_ACTION = Number(box.querySelector('[data-fp="FENCE_ACTION"]').value);
    for (const el of box.querySelectorAll("input[data-kind]")) want[el.dataset.fp] = toSI(el.dataset.kind, el.value);
    const changes = Object.entries(want).filter(([n, v]) => n in P.params && Number.isFinite(v) && Math.abs(v - P.params[n]) > 1e-6);
    if (!changes.length) return toast("Değişiklik yok", "ok");
    if (want.FENCE_ENABLE && (want.FENCE_TYPE & 4) && !G.fence.some((s) => s.type !== "return"))
      toast("Uyarı: çokgen/daire fence türü açık ama araca yazılmış şekil yoksa yalnız diğer türler çalışır", "err");
    if (!confirm(`Fence ayarları yazılacak:\n\n${changes.map(([n, v]) => `${n}: ${+P.params[n].toFixed(2)} → ${+v.toFixed(2)}`).join("\n")}\n\nOnaylıyor musunuz?`)) return;
    act(async () => {
      for (const [name, value] of changes) { const r = await api("/api/vehicle/param", { method: "POST", body: { name, value } }); P.params[name] = r.value; }
      renderParams();
      return `${changes.length} fence parametresi yazıldı`;
    });
  });
  document.querySelector(".geo-params").addEventListener("toggle", (e) => { if (e.target.open) loadParams(); });

  render();
  return {
    render,
    onView() { cancelDraw(); render(); },
    ctxClear() { return !!G.draw; },
  };
}
