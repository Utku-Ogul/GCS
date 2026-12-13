// Görev planlama (Mission Planner "Flight Plan" karşılığı): WP ekle/seç/sürükle/araya ekle, tüm komutlar,
// irtifa referansı, tarama (survey) ızgarası, .waypoints dosyası, araçtan oku/yaz, uçuşta hedef WP.
import { $, esc, loadJSON, saveJSON } from "./util.js";
import { U, label as uLabel, fmtU, fmtDist, readSI, toDisp, toSI } from "./units.js";

const FRAME_NAME = { 3: "Göreli", 10: "Arazi", 0: "MSL" };

// Tarayıcıda saklanan plan kurcalanmış olabilir: yalnız sayısal alanları al, sayı olmayanı at (RT-05)
const NUM_FIELDS = ["command", "frame", "lat", "lon", "alt", "p1", "p2", "p3", "p4"];
function cleanPlan(v) {
  if (!Array.isArray(v)) return [];
  return v.filter((it) => it && typeof it === "object").map((it) => {
    const o = {};
    for (const k of NUM_FIELDS) if (it[k] !== undefined && it[k] !== null && it[k] !== "") o[k] = Number(it[k]);
    return o;
  }).filter((o) => NUM_FIELDS.every((k) => o[k] === undefined || Number.isFinite(o[k])) && Number.isFinite(o.command ?? 16));
}

export function initPlan(C) {
  const { S, map, api, act, toast } = C;
  const P = {
    items: cleanPlan(loadJSON("gcs-plan", [])),
    sel: -1,
    commands: {},
    survey: null,          // {pts: [[lat,lon]...]}
    wpSpeed: null,
    lastCur: null,
  };
  const layer = L.layerGroup().addTo(map);
  const pathLine = L.polyline([], { color: "#f2b84b", weight: 3 }).addTo(map);
  const svLayer = L.layerGroup().addTo(map);

  const hasPos = (it) => P.commands[it.command]?.pos ?? true;
  const posItems = () => P.items.map((it, i) => [it, i]).filter(([it]) => hasPos(it) && (it.lat || it.lon));
  const save = () => { if (!saveJSON("gcs-plan", P.items)) C.toast?.("Plan tarayıcıya KAYDEDİLEMEDİ (depolama dolu?) — dosyaya kaydedin", "err"); };
  const newItem = (ll, command = 16) => ({
    command, frame: Number($("#def-frame").value), p1: 0, p2: 0, p3: 0, p4: 0,
    lat: ll ? ll.lat : 0, lon: ll ? ll.lng : 0, alt: readSI($("#def-alt")) || 30,
  });

  function select(i, pan = false) {
    P.sel = i;
    render();
    const it = P.items[i];
    if (pan && it && hasPos(it) && it.lat) map.panTo([it.lat, it.lon]);
    const row = $(`#wp-body tr[data-i="${i}"]`);
    row?.scrollIntoView({ block: "nearest" });
  }

  function addAt(ll, command) {
    const it = newItem(ll, command ?? ($("#def-spline").checked ? 82 : 16));
    if ($("#ins-after").checked && P.sel >= 0) { P.items.splice(P.sel + 1, 0, it); P.sel += 1; }
    else { P.items.push(it); P.sel = P.items.length - 1; }
    save(); render();
  }

  // ---------------------------------------------------------------- harita
  map.on("click", (e) => {
    if (!C.isPlanView() || S.measure || S.ctxClosed || S.geoDraw) return;
    if (P.survey) { P.survey.pts.push([e.latlng.lat, e.latlng.lng]); drawSurvey(); return; }
    addAt(e.latlng);
  });

  function iconFor(it, i) {
    const cur = S.st?.telemetry?.wp_current === i + 1 && S.st?.mode === "AUTO";
    const roi = [201, 195].includes(Number(it.command));
    const label = it.command == 22 ? "T" : it.command == 21 ? "L" : i + 1;
    return L.divIcon({ className: "", iconSize: [24, 24],
      html: `<div class="wp-icon ${roi ? "roi" : ""} ${cur ? "cur" : ""} ${P.sel === i ? "sel" : ""}">${label}</div>` });
  }

  function drawMap() {
    layer.clearLayers();
    const pts = [];
    const h = S.st?.home;
    if (h && h.lat) pts.push([h.lat, h.lon]);
    const edit = C.isPlanView();
    const pos = posItems();
    let prevForMid = h && h.lat ? { ll: [h.lat, h.lon], i: -1 } : null;
    for (const [it, i] of pos) {
      const ll = [it.lat, it.lon];
      const roi = [201, 195].includes(Number(it.command));
      if (!roi) {
        // araya ekleme tutamacı (iki ardışık nokta arası)
        if (edit && prevForMid) {
          const mid = [(prevForMid.ll[0] + ll[0]) / 2, (prevForMid.ll[1] + ll[1]) / 2];
          const at = i;
          L.marker(mid, { icon: L.divIcon({ className: "", html: `<div class="wp-mid" title="Araya nokta ekle">+</div>`, iconSize: [14, 14] }) })
            .on("click", (ev) => { L.DomEvent.stop(ev); const n = newItem({ lat: mid[0], lng: mid[1] }); n.alt = it.alt; P.items.splice(at, 0, n); P.sel = at; save(); render(); })
            .addTo(layer);
        }
        pts.push(ll);
        prevForMid = { ll, i };
      }
      const m = L.marker(ll, { draggable: edit, icon: iconFor(it, i), zIndexOffset: P.sel === i ? 500 : 0 }).addTo(layer);
      m.bindTooltip(`${i + 1}: ${P.commands[it.command]?.name || it.command} · ${fmtU("alt", it.alt, 0)} ${uLabel("alt")} ${FRAME_NAME[it.frame] ?? ""}`, { direction: "top" });
      m.on("click", (ev) => { L.DomEvent.stop(ev); select(i); });
      m.on("drag", (ev) => { const p = ev.target.getLatLng(); it.lat = p.lat; it.lon = p.lng; drawLines(); });
      m.on("dragend", () => { save(); render(); });
      if ([18, 19, 17].includes(Number(it.command)) && it.p3) {
        L.circle(ll, { radius: Math.abs(it.p3), color: "#f2b84b", weight: 1, fill: false }).addTo(layer);
      }
    }
    pathLine.setLatLngs(pts);
    // görevde RTL varsa son noktadan eve kesikli çizgi
    if (h && h.lat && P.items.some((x) => x.command == 20) && pts.length > 1) {
      L.polyline([pts[pts.length - 1], [h.lat, h.lon]], { color: "#f2b84b", weight: 2, dashArray: "6 6" }).addTo(layer);
    }
  }
  function drawLines() {
    const h = S.st?.home;
    const pts = (h && h.lat ? [[h.lat, h.lon]] : []).concat(posItems().filter(([it]) => ![201, 195].includes(Number(it.command))).map(([it]) => [it.lat, it.lon]));
    pathLine.setLatLngs(pts);
  }

  // ---------------------------------------------------------------- tablo
  function bearing(a, b) {
    const r = Math.PI / 180, y = Math.sin((b[1] - a[1]) * r) * Math.cos(b[0] * r);
    const x = Math.cos(a[0] * r) * Math.sin(b[0] * r) - Math.sin(a[0] * r) * Math.cos(b[0] * r) * Math.cos((b[1] - a[1]) * r);
    return (Math.atan2(y, x) / r + 360) % 360;
  }
  // her öğe için önceki konumlu noktadan mesafe, yön (azimut) ve eğim (MP: Dist / AZ / Grad)
  function legs() {
    const out = [];
    const h = S.st?.home;
    let prev = h && h.lat ? { ll: [h.lat, h.lon], alt: 0 } : null;
    let total = 0;
    for (const it of P.items) {
      if (hasPos(it) && (it.lat || it.lon) && ![201, 195].includes(Number(it.command))) {
        const ll = [it.lat, it.lon];
        if (prev) {
          const d = map.distance(prev.ll, ll);
          out.push({ d, az: bearing(prev.ll, ll), grad: d > 0.5 ? (Number(it.alt) - prev.alt) / d * 100 : null });
          total += d;
        } else out.push({ d: 0, az: null, grad: null });
        prev = { ll, alt: Number(it.alt) || 0 };
      } else out.push(null);
    }
    return { out, total };
  }

  const PCOLS = ["p1", "p2", "p3", "p4"];
  function render() {
    drawMap();
    const cmdOpts = (sel) => Object.entries(P.commands).map(([id, c]) =>
      `<option value="${id}" ${Number(id) === Number(sel) ? "selected" : ""}>${esc(c.name)}</option>`).join("");
    const { out: lg, total } = legs();
    const cur = S.st?.telemetry?.wp_current;
    const warnAlt = readSI($("#alt-warn")) || 0;
    // MP gibi: P1–P4 sütun başlıkları seçili satırın komutuna göre adlanır
    const hdef = P.commands[P.items[P.sel]?.command ?? 16]?.params || {};
    $("#wp-head").innerHTML = `<tr><th>#</th><th>Komut</th>${PCOLS.map((k, n) => `<th title="${esc(hdef[k] || "")}">${esc(hdef[k] || `P${n + 1}`)}</th>`).join("")}
      <th>Enlem</th><th>Boylam</th><th>İrtifa (${uLabel("alt")})</th><th>Ref</th><th>Eğim %</th><th>Mesafe</th><th>Yön</th><th></th></tr>`;
    $("#wp-body").innerHTML = P.items.map((it, i) => {
      const pdef = P.commands[it.command]?.params || {};
      const pos = hasPos(it);
      const showLL = pos && !(it.command == 22 && !it.lat && !it.lon);   // kalkış konumsuzsa: bulunduğu yerden
      const L_ = lg[i];
      const pc = PCOLS.map((k) => `<td class="p">${pdef[k] ? `<input type="number" step="any" data-k="${k}" value="${esc(it[k] ?? 0)}" title="${esc(pdef[k])}">` : ""}</td>`).join("");
      const low = pos && warnAlt > 0 && it.command != 21 && Number(it.alt) < warnAlt;
      return `<tr data-i="${i}" class="${P.sel === i ? "sel" : ""} ${cur === i + 1 ? "cur" : ""} ${low ? "low" : ""}">
        <td class="n" title="Seç ve haritada göster">${i + 1}</td>
        <td class="cmd"><select data-k="command">${cmdOpts(it.command)}</select></td>${pc}
        <td class="ll">${showLL ? `<input type="number" step="any" data-k="lat" value="${Number(it.lat).toFixed(7)}">` : ""}</td>
        <td class="ll">${showLL ? `<input type="number" step="any" data-k="lon" value="${Number(it.lon).toFixed(7)}">` : ""}</td>
        <td class="alt"><input type="number" step="any" data-k="alt" value="${esc(+fmtU("alt", it.alt, 2))}" ${pos || it.command == 22 ? "" : "disabled"}></td>
        <td class="fr"><select data-k="frame" ${pos ? "" : "disabled"}>${[3, 10, 0].map((f) => `<option value="${f}" ${Number(it.frame) === f ? "selected" : ""}>${FRAME_NAME[f]}</option>`).join("")}</select></td>
        <td class="d">${L_?.grad != null ? L_.grad.toFixed(1) : ""}</td>
        <td class="d">${L_ ? fmtDist(L_.d) : ""}</td>
        <td class="d">${L_?.az != null ? `${L_.az.toFixed(0)}°` : ""}</td>
        <td class="ops"><button class="ghost small" data-op="below" title="Altına nokta ekle">＋</button><button class="ghost small" data-op="up" title="Yukarı">↑</button><button class="ghost small" data-op="down" title="Aşağı">↓</button><button class="ghost small danger" data-op="del" title="Sil">✕</button></td></tr>`;
    }).join("") || `<tr><td colspan="15" class="empty">Plan boş — haritaya tıklayarak nokta ekleyin ya da "Araçtan oku" / "Dosyadan yükle".</td></tr>`;

    const h = S.st?.home;
    $("#plan-home").innerHTML = h && h.lat
      ? `<span>Enlem</span><span>${h.lat.toFixed(7)}</span><span>Boylam</span><span>${h.lon.toFixed(7)}</span><span>İrtifa (MSL)</span><span>${fmt(h.alt, 1)} m</span>`
      : `<span>—</span><span>araç bağlı değil / ev yok</span>`;
    const spd = P.wpSpeed || 10;
    const nWp = P.items.filter((x) => hasPos(x)).length;
    const maxAlt = Math.max(0, ...P.items.filter(hasPos).map((x) => Number(x.alt) || 0));
    const nLow = warnAlt > 0 ? P.items.filter((x) => hasPos(x) && x.command != 21 && Number(x.alt) < warnAlt).length : 0;
    $("#plan-stats").innerHTML = `<span>Öğe</span><span>${P.items.length} (${nWp} konumlu)</span>
      <span>Rota</span><span>${fmtDist(total)}</span>
      <span>Süre</span><span>~${(total / spd / 60).toFixed(1)} dk</span>
      <span>WP hızı</span><span>${fmtU("speed", spd)} ${uLabel("speed")}${P.wpSpeed ? "" : " (vars.)"}</span>
      <span>En yüksek</span><span>${fmtU("alt", maxAlt, 0)} ${uLabel("alt")}</span>` +
      (warnAlt > 0 ? `<span>Uyarı altı</span><span style="color:${nLow ? "var(--err)" : "inherit"}">${nLow} nokta &lt; ${fmtU("alt", warnAlt, 0)} ${uLabel("alt")}</span>` : "");
    drawProfile(lg);
    updateWpSelect();
  }
  const fmt = (v, d) => (Number.isFinite(Number(v)) ? Number(v).toFixed(d) : "—");

  // MP "Elevation graph" benzeri: rota boyunca görev irtifası (eve göre); arazi verisi yok
  function drawProfile(lg) {
    const cv = $("#alt-profile"); if (!cv || !cv.clientWidth) return;
    const dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
    cv.width = W * dpr; cv.height = H * dpr;
    const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    const pts = [[0, 0]]; let dist = 0;
    P.items.forEach((it, i) => { if (lg[i]) { dist += lg[i].d; pts.push([dist, Number(it.alt) || 0]); } });
    g.font = "10px system-ui"; g.fillStyle = "#8a93a0";
    if (pts.length < 2) { g.fillText("Rota yok", 8, H / 2); return; }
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
  function updateWpSelect() {
    const sel = $("#act-wp");
    const key = P.items.map((x) => x.command).join(",");
    if (sel.dataset.key === key) return;
    sel.dataset.key = key;
    sel.innerHTML = P.items.map((it, i) => `<option value="${i + 1}">${i + 1}: ${esc(P.commands[it.command]?.name || it.command)}</option>`).join("");
  }

  $("#wp-body").addEventListener("change", (e) => {
    const tr = e.target.closest("tr"); if (!tr) return;
    const it = P.items[+tr.dataset.i]; const k = e.target.dataset.k; if (!k) return;
    it[k] = k === "alt" ? toSI("alt", e.target.value) : Number(e.target.value);
    if (k === "command") {
      for (const p of ["p1", "p2", "p3", "p4"]) if (!P.commands[it.command]?.params?.[p]) it[p] = 0;
      if (hasPos(it) && !it.lat) {
        const prev = [...P.items.slice(0, +tr.dataset.i)].reverse().find((x) => x.lat);
        const c = map.getCenter();
        it.lat = prev?.lat ?? S.st?.telemetry?.lat ?? c.lat; it.lon = prev?.lon ?? S.st?.telemetry?.lon ?? c.lng;
      }
      if (!hasPos(it)) { it.lat = 0; it.lon = 0; }
    }
    save(); render();
  });
  $("#wp-body").addEventListener("click", (e) => {
    const tr = e.target.closest("tr"); if (!tr || tr.dataset.i === undefined) return;
    const i = +tr.dataset.i;
    const op = e.target.dataset.op;
    if (op === "del") { P.items.splice(i, 1); if (P.sel >= P.items.length) P.sel = P.items.length - 1; save(); return render(); }
    if (op === "below") {
      const a = P.items[i], b = P.items.slice(i + 1).find((x) => hasPos(x) && (x.lat || x.lon));
      const n = newItem(null, Number(a.command) === 82 ? 82 : 16);
      if (hasPos(a) && (a.lat || a.lon)) {
        n.lat = b ? (a.lat + b.lat) / 2 : a.lat + 0.0002; n.lon = b ? (a.lon + b.lon) / 2 : a.lon;
        n.alt = a.alt; n.frame = a.frame;
      } else { const c = map.getCenter(); n.lat = c.lat; n.lon = c.lng; }
      P.items.splice(i + 1, 0, n); P.sel = i + 1; save(); return render();
    }
    if (op === "up" && i > 0) { [P.items[i - 1], P.items[i]] = [P.items[i], P.items[i - 1]]; P.sel = i - 1; save(); return render(); }
    if (op === "down" && i < P.items.length - 1) { [P.items[i + 1], P.items[i]] = [P.items[i], P.items[i + 1]]; P.sel = i + 1; save(); return render(); }
    if (e.target.closest("td.n") || (!e.target.closest("input,select,button") && P.sel !== i)) select(i, true);
    else if (P.sel !== i && e.target.closest("input,select")) { P.sel = i; drawMap(); markSel(); }
  });
  document.addEventListener("keydown", (e) => {
    // açık pencere/diyalog ya da düğme odaktayken kısayol çalışmasın; Backspace hiç silmez (#15)
    if (!C.isPlanView() || e.target.closest("input,select,textarea,button,dialog") || document.querySelector("dialog[open]")) return;
    if (e.key === "Delete" && P.sel >= 0) { P.items.splice(P.sel, 1); P.sel = Math.min(P.sel, P.items.length - 1); save(); render(); }
    if (e.key === "ArrowDown" && P.sel < P.items.length - 1) select(P.sel + 1, true);
    if (e.key === "ArrowUp" && P.sel > 0) select(P.sel - 1, true);
  });

  // ---------------------------------------------------------------- araç çubuğu
  $("#btn-wp-takeoff").onclick = () => {
    const t = S.st?.telemetry || {}; const c = map.getCenter();
    P.items.unshift({ ...newItem({ lat: t.lat ?? c.lat, lng: t.lon ?? c.lng }, 22), lat: 0, lon: 0 });
    P.sel = 0; save(); render();
  };
  $("#btn-wp-rtl").onclick = () => { P.items.push({ ...newItem(null, 20), alt: 0 }); save(); render(); };
  $("#btn-wp-land").onclick = () => {
    const last = [...P.items].reverse().find((x) => x.lat);
    P.items.push({ ...newItem(last ? { lat: last.lat, lng: last.lon } : null, 21), alt: 0 }); save(); render();
  };
  $("#btn-wp-alt-all").onclick = () => {
    const alt = readSI($("#def-alt")), frame = Number($("#def-frame").value);
    for (const it of P.items) if (hasPos(it) && ![21].includes(Number(it.command))) { it.alt = alt; it.frame = frame; }
    save(); render(); toast(`Tüm noktalar ${$("#def-alt").value} ${uLabel("alt")} (${FRAME_NAME[frame]})`, "ok");
  };
  $("#btn-wp-reverse").onclick = () => {
    const keepFirst = P.items[0]?.command == 22 ? [P.items.shift()] : [];
    const keepLast = [20, 21].includes(Number(P.items[P.items.length - 1]?.command)) ? [P.items.pop()] : [];
    P.items = [...keepFirst, ...P.items.reverse(), ...keepLast]; save(); render();
  };
  $("#btn-wp-clear").onclick = () => { if (!P.items.length || confirm("Plan temizlensin mi?")) { P.items = []; P.sel = -1; save(); render(); } };
  $("#btn-wp-read").onclick = () => act(async () => {
    const r = await api("/api/flight/mission", { timeout: 120000 });
    P.items = r.result.items.map((x) => ({ command: x.command, frame: x.frame, p1: x.p1, p2: x.p2, p3: x.p3, p4: x.p4, lat: x.lat, lon: x.lon, alt: x.alt }));
    P.sel = -1; save(); render(); fit();
    return `${P.items.length} görev öğesi araçtan okundu`;
  });
  $("#btn-wp-write").onclick = () => act(async () => {
    if (!P.items.length) throw new Error("Plan boş");
    const bad = P.items.findIndex((it) => hasPos(it) && it.command != 22 && it.command != 21 && !it.lat && !it.lon);
    if (bad >= 0) throw new Error(`${bad + 1}. öğenin konumu yok`);
    const r = await api("/api/flight/mission", { method: "POST", body: { items: P.items }, timeout: 120000 });
    // geri okuma doğrulaması ve sunucu uyarıları gösterilsin (#2); kalkış uyarısı mesaja eklensin (#3)
    if (r.verified === false) throw new Error("Görev yazıldı ama araçtan geri okunan görev FARKLI — yeniden yazın ve kontrol edin");
    const notes = [...(r.warnings || [])];
    if (P.items[0].command != 22) notes.push("görev KALKIŞ ile başlamıyor (yerden AUTO için gerekli)");
    return `${r.result} görev öğesi araca yazıldı ve doğrulandı${notes.length ? ` — Uyarı: ${notes.join(" · ")}` : ""}`;
  });
  $("#btn-wp-clear-veh").onclick = () => {
    if (confirm("Araçtaki görev silinsin mi?")) act(() => api("/api/flight/mission", { method: "DELETE" }), "Araçtaki görev silindi");
  };

  // ---------------------------------------------------------------- dosya (.waypoints, QGC WPL 110)
  $("#btn-wp-save").onclick = () => {
    const h = S.st?.home || { lat: P.items.find((x) => x.lat)?.lat || 0, lon: P.items.find((x) => x.lat)?.lon || 0, alt: 0 };
    const rows = [[0, 1, 0, 16, 0, 0, 0, 0, h.lat, h.lon, h.alt, 1],
      ...P.items.map((it, i) => [i + 1, 0, it.frame ?? 3, it.command, it.p1, it.p2, it.p3, it.p4, it.lat, it.lon, it.alt, 1])];
    const text = "QGC WPL 110\n" + rows.map((r) => r.map((v, k) => (k >= 8 && k <= 9 ? Number(v).toFixed(8) : v)).join("\t")).join("\n") + "\n";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = `gorev_${new Date().toISOString().slice(0, 16).replace(/[:T]/g, "")}.waypoints`; a.click();
  };
  $("#wp-file").onchange = async (e) => {
    const f = e.target.files[0]; if (!f) return;
    const lines = (await f.text()).split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    if (!/^QGC WPL/.test(lines[0] || "")) return toast("Desteklenen biçim: QGC WPL 110 (.waypoints)", "err");
    const rows = lines.slice(1).map((l) => l.split(/\s+/).map(Number)).filter((r) => r.length >= 12);
    P.items = rows.filter((r) => r[0] !== 0).map((r) => ({ command: r[3], frame: r[2], p1: r[4], p2: r[5], p3: r[6], p4: r[7], lat: r[8], lon: r[9], alt: r[10] }));
    P.sel = -1; save(); render(); fit(); e.target.value = "";
    toast(`${P.items.length} öğe dosyadan yüklendi`, "ok");
  };

  // ---------------------------------------------------------------- nokta yarıçapları (araç parametreleri)
  const RADII = { wp: [["WP_RADIUS_M", 1], ["WPNAV_RADIUS", 100]], loiter: [["CIRCLE_RADIUS_M", 1], ["CIRCLE_RADIUS", 100]] };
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
    const out = [];
    for (const [k, id] of [["wp", "#wp-radius"], ["loiter", "#loiter-radius"]]) {
      const rp = radiusParams?.[k]; if (!rp) continue;
      const v = readSI($(id));
      if (!(v >= 0)) throw new Error("Geçersiz yarıçap");
      await api("/api/vehicle/param", { method: "POST", body: { name: rp[0], value: v * rp[1] } });
      out.push(`${rp[0]}=${v * rp[1]}`);
    }
    return `Yazıldı: ${out.join(", ")}`;
  });

  // ---------------------------------------------------------------- harita sağ tık (plan ekranı)
  function ctxMenu(ll) {
    const opts = [
      ["wp", "＋ Buraya nokta (WP)"], ["spline", "∿ Spline nokta"],
      ["loiter_unlim", "⟳ Loiter (süresiz)"], ["loiter_turns", "⟳ Loiter (tur sayısı)"], ["loiter_time", "⟳ Loiter (süre)"],
      ["land", "⤓ Buraya iniş"], ["roi", "◎ Buraya bak (ROI)"],
      ["takeoff", "⤒ Kalkış (başa)"], ["rtl", "⌂ RTL (sona)"], ["jump", "↺ Atla (DO_JUMP)…"],
      ["measure", "📏 Mesafe ölç (buradan)"], ["clear", "✕ Planı temizle"],
    ];
    const html = opts.map(([a, l]) => `<button data-a="${a}">${l}</button>`).join("");
    const run = (a) => {
      const at = (cmd, patch = {}) => { addAt(ll, cmd); Object.assign(P.items[P.sel], patch); save(); render(); };
      if (a === "wp") at(16);
      if (a === "spline") at(82);
      if (a === "loiter_unlim") at(17);
      if (a === "loiter_turns") { const n = Number(prompt("Kaç tur?", "3")); if (n > 0) at(18, { p1: n }); }
      if (a === "loiter_time") { const n = Number(prompt("Kaç saniye?", "30")); if (n > 0) at(19, { p1: n }); }
      if (a === "land") at(21, { alt: 0 });
      if (a === "roi") at(201);
      if (a === "takeoff") $("#btn-wp-takeoff").click();
      if (a === "rtl") $("#btn-wp-rtl").click();
      if (a === "jump") {
        const to = Number(prompt(`Hangi noktaya atlansın? (1–${P.items.length})`, "1"));
        if (!(to >= 1 && to <= P.items.length)) return toast("Geçersiz nokta numarası", "err");
        const rep = Number(prompt("Kaç kez tekrarlansın? (-1 = sonsuz)", "1"));
        if (!Number.isInteger(rep) || rep < -1) return toast("Geçersiz tekrar sayısı", "err");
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

  // ---------------------------------------------------------------- tarama (survey) ızgarası
  $("#btn-survey").onclick = () => {
    if (!C.isPlanView()) document.querySelector('#tabs [data-view="plan"]').click();
    P.survey = { pts: [] }; $("#survey").classList.remove("hidden"); drawSurvey();
    toast("Haritaya tıklayarak tarama alanının köşelerini çizin", "ok");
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
    $("#sv-info").textContent = pts.length < 3 ? `${pts.length} köşe (en az 3)`
      : `${lines.length} hat · ${fmtDist(len)} · alan ${fmtArea(polyArea(pts))}`;
  }

  function polyArea(pts) {          // yerel düzlemde ayakkabı bağı formülü (m²)
    const lat0 = pts.reduce((a, p) => a + p[0], 0) / pts.length, mLon = 111320 * Math.cos(lat0 * Math.PI / 180);
    const xy = pts.map(([la, lo]) => [lo * mLon, la * 111320]);
    let a = 0; for (let k = 0; k < xy.length; k++) { const [x1, y1] = xy[k], [x2, y2] = xy[(k + 1) % xy.length]; a += x1 * y2 - x2 * y1; }
    return Math.abs(a) / 2;
  }
  const fmtArea = (m2) => (m2 >= 10000 ? `${(m2 / 10000).toFixed(2)} ha` : `${m2.toFixed(0)} m²`);

  function surveyLines() {
    const pts = P.survey?.pts || [];
    const spacing = Number($("#sv-spacing").value), ang = Number($("#sv-angle").value) * Math.PI / 180;
    if (pts.length < 3 || !(spacing > 0)) return [];
    const lat0 = pts.reduce((a, p) => a + p[0], 0) / pts.length, lon0 = pts.reduce((a, p) => a + p[1], 0) / pts.length;
    const mLat = 111320, mLon = 111320 * Math.cos(lat0 * Math.PI / 180);
    const toXY = ([la, lo]) => { const x = (lo - lon0) * mLon, y = (la - lat0) * mLat;
      return [x * Math.cos(-ang) - y * Math.sin(-ang), x * Math.sin(-ang) + y * Math.cos(-ang)]; };
    const toLL = ([x, y]) => { const xx = x * Math.cos(ang) - y * Math.sin(ang), yy = x * Math.sin(ang) + y * Math.cos(ang);
      return [lat0 + yy / mLat, lon0 + xx / mLon]; };
    const poly = pts.map(toXY);
    const ys = poly.map((p) => p[1]);
    const out = [];
    let flip = false;
    for (let y = Math.min(...ys) + spacing / 2; y < Math.max(...ys); y += spacing) {
      const xs = [];
      for (let k = 0; k < poly.length; k++) {
        const [a, b] = [poly[k], poly[(k + 1) % poly.length]];
        if ((a[1] <= y && b[1] > y) || (b[1] <= y && a[1] > y)) xs.push(a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0]));
      }
      if (xs.length < 2) continue;
      xs.sort((p, q) => p - q);
      let seg = [[xs[0], y], [xs[xs.length - 1], y]];
      if (flip) seg = seg.reverse();
      flip = !flip;
      out.push(seg.map(toLL));
    }
    return out;
  }

  $("#sv-make").onclick = () => {
    const lines = surveyLines();
    if (!lines.length) return toast("Alan en az 3 köşe olmalı", "err");
    const trig = Number($("#sv-trig").value);
    const add = [];
    if (trig > 0) add.push({ ...newItem(null, 206), lat: 0, lon: 0, p1: trig });
    for (const l of lines) for (const p of l) add.push(newItem({ lat: p[0], lng: p[1] }));
    if (trig > 0) add.push({ ...newItem(null, 206), lat: 0, lon: 0, p1: 0 });
    P.items.push(...add);
    P.survey = null; svLayer.clearLayers(); $("#survey").classList.add("hidden");
    save(); render();
    toast(`Tarama: ${lines.length} hat, ${lines.length * 2} nokta eklendi`, "ok");
  };

  // ---------------------------------------------------------------- dış arayüz
  return {
    async init() {
      try { P.commands = await api("/api/flight/commands"); } catch {}
      render();
    },
    render,
    addAt: (ll) => addAt(ll),
    ctxMenu,
    onTelemetry() {
      const cur = `${S.st?.telemetry?.wp_current}|${S.st?.mode}|${S.st?.home?.lat}`;
      if (cur !== P.lastCur) {
        P.lastCur = cur;
        if (!document.activeElement?.closest?.("#wp-body")) render();
      }
      // araç parametreleri (WP hızı, yarıçaplar): liste TAMAMLANINCA bir kez; bağlantı/araç değişince yeniden (#7)
      const pkey = S.st?.connected && S.st?.params_complete ? `${S.st.firmware}|${S.st.params_complete}` : null;
      if (!pkey && P.paramKey) { P.paramKey = null; P.wpSpeed = null; loadRadii([]); render(); }
      if (pkey && P.paramKey !== pkey) {
        P.paramKey = pkey;
        api("/api/vehicle/params", { timeout: 20000 }).then((ps) => {
          const v47 = ps.find((p) => p.name === "WP_SPD");            // 4.7+: m/s
          const old = ps.find((p) => p.name === "WPNAV_SPEED");      // ≤4.6: cm/s
          P.wpSpeed = v47 ? v47.value : old ? old.value / 100 : null;
          loadRadii(ps);
          render();
        }).catch(() => { P.paramKey = null; });
      }
    },
  };
}
