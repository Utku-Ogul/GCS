// KUMANDA sekmesi (Mission Planner "Radio Calibration" + "Flight Modes" + RC seçenekleri + kumanda failsafe).
// Her bölüm değişiklikleri önce gösterir (eski → yeni), onaylanınca parametre olarak yazar. Yalnız DISARM iken.
import { $, esc } from "./util.js";

const N = 16;
// ArduCopter uçuş modu kanalı PWM eşikleri → 6 konum
const slotOf = (pwm) => (pwm <= 1230 ? 1 : pwm <= 1360 ? 2 : pwm <= 1490 ? 3 : pwm <= 1620 ? 4 : pwm <= 1749 ? 5 : 6);

export function initRc(C) {
  const { S, api, toast } = C;
  const R = { params: new Map(), meta: new Map(), cal: null, loadedKey: null };
  const pv = (n) => R.params.get(n);
  const rc = (ch) => Number(S.status?.[`RC_CHANNELS.chan${ch}_raw`]) || 0;

  async function load() {
    try {
      const list = await api("/api/vehicle/params");
      R.params = new Map(list.map((p) => [p.name, p.value]));
      R.meta = new Map(list.map((p) => [p.name, p]));
      renderStatic();
    } catch (e) { toast(e.message, "err"); }
  }

  // ---------------------------------------------------------------- toplu yazma (onaylı)
  async function writeAll(changes, title) {
    const list = Object.entries(changes).filter(([n, v]) => R.params.has(n) && Number.isFinite(v) && v !== pv(n));
    if (!list.length) return toast("Değişiklik yok", "ok");
    if (S.st?.armed) return toast("Kumanda ayarları yalnız DISARM iken yazılır", "err");
    const fmt = (v) => String(+Number(v).toPrecision(7));
    if (!confirm(`${title}: ${list.length} parametre yazılacak\n\n${list.map(([n, v]) => `${n}: ${fmt(pv(n))} → ${fmt(v)}`).join("\n")}\n\nOnaylıyor musunuz?`)) return;
    let ok = 0; const fail = [];
    for (const [name, value] of list) {
      try { const r = await api("/api/vehicle/param", { method: "POST", body: { name, value } }); R.params.set(name, r.value); ok++; }
      catch (e) { fail.push(`${name}: ${e.message}`); }
    }
    renderStatic();
    toast(fail.length ? `${ok} yazıldı, ${fail.length} hata: ${fail[0]}` : `${ok} parametre yazıldı`, fail.length ? "err" : "ok");
  }

  // ---------------------------------------------------------------- statik bölümler (parametreye bağlı)
  const roleOf = () => {
    const m = {};
    for (const [k, l] of [["RCMAP_ROLL", "Roll"], ["RCMAP_PITCH", "Pitch"], ["RCMAP_THROTTLE", "Gaz"], ["RCMAP_YAW", "Yaw"]]) if (pv(k)) m[pv(k)] = l;
    m[pv("FLTMODE_CH") || 5] = m[pv("FLTMODE_CH") || 5] || "Mod";
    return m;
  };
  const optSelect = (name, cur) => {
    const v = R.meta.get(name)?.v;
    if (!v) return `<input type="number" data-k="${esc(name)}" value="${esc(cur)}">`;
    const keys = Object.keys(v).sort((a, b) => Number(a) - Number(b));
    const known = keys.some((k) => Number(k) === Number(cur));
    return `<select data-k="${esc(name)}">${known ? "" : `<option value="${esc(cur)}" selected>${esc(cur)}</option>`}` +
      keys.map((k) => `<option value="${esc(k)}" ${Number(k) === Number(cur) ? "selected" : ""}>${esc(v[k])}</option>`).join("") + `</select>`;
  };

  function renderStatic() {
    const connected = !!S.st?.connected && R.params.size;
    $("#rc-info").innerHTML = !S.st?.connected ? "Araç bağlı değil."
      : S.st?.armed ? `<span class="warn">Araç ARM durumda — kumanda ayarları yalnız yerde (DISARM) değiştirilir.</span>`
      : "Kumandayı açın; çubukları oynattıkça çubuklar hareket etmeli.";
    // uçuş modları
    const fch = pv("FLTMODE_CH") || 5;
    $("#rc-modes").innerHTML = !connected ? "" : `<div class="help">Mod anahtarı kanalı: <b>CH${fch}</b> (FLTMODE_CH). Etkin konum yeşil yanar.</div>` +
      [1, 2, 3, 4, 5, 6].map((i) => `<div class="rc-mode" data-slot="${i}"><span>Konum ${i}</span>${optSelect(`FLTMODE${i}`, pv(`FLTMODE${i}`))}</div>`).join("") +
      `<button class="primary small" data-w="modes">Modları yaz</button>`;
    // kanal seçenekleri
    const roles = roleOf();
    $("#rc-opts").innerHTML = !connected ? "" : `<table class="rc-opt-table"><thead><tr><th>Kanal</th><th>Görev / seçenek (RCn_OPTION)</th><th>Ters</th></tr></thead><tbody>` +
      Array.from({ length: N }, (_, k) => k + 1).filter((ch) => R.params.has(`RC${ch}_OPTION`)).map((ch) =>
        `<tr><td>CH${ch}${roles[ch] ? ` <span class="role">${roles[ch]}</span>` : ""}</td>
          <td>${roles[ch] ? `<span class="help">${roles[ch] === "Mod" ? "Uçuş modu anahtarı (FLTMODE_CH)" : `${roles[ch]} kanalı (RCMAP)`}</span>` : optSelect(`RC${ch}_OPTION`, pv(`RC${ch}_OPTION`))}</td>
          <td><input type="checkbox" data-rev="${ch}" ${pv(`RC${ch}_REVERSED`) ? "checked" : ""}></td></tr>`).join("") +
      `</tbody></table><button class="primary small" data-w="opts">Seçenekleri yaz</button>`;
    // failsafe
    $("#rc-fs").innerHTML = !connected || !R.params.has("FS_THR_ENABLE") ? "" : `
      <label class="row">Kumanda kaybında (FS_THR_ENABLE) ${optSelect("FS_THR_ENABLE", pv("FS_THR_ENABLE"))}</label>
      <label class="row">Eşik PWM (FS_THR_VALUE) <input type="number" data-k="FS_THR_VALUE" value="${esc(pv("FS_THR_VALUE"))}" min="910" max="1100"></label>
      <div class="help" id="rc-fs-hint"></div>
      <button class="primary small" data-w="fs">Failsafe'i yaz</button>`;
    renderCalTable();
  }

  // ---------------------------------------------------------------- canlı çubuklar + kalibrasyon
  function renderBars() {
    const roles = roleOf();
    const nCh = Math.max(8, Number(S.status?.["RC_CHANNELS.chancount"]) || 8);
    $("#rc-bars").innerHTML = Array.from({ length: Math.min(nCh, N) }, (_, k) => k + 1).map((ch) => {
      const v = rc(ch), lo = pv(`RC${ch}_MIN`) ?? 1000, hi = pv(`RC${ch}_MAX`) ?? 2000, tr = pv(`RC${ch}_TRIM`) ?? 1500;
      const pos = (x) => `${Math.min(100, Math.max(0, (x - 800) / 1400 * 100))}%`;
      const c = R.cal?.[ch];
      return `<div class="rc-ch"><span class="lab">CH${ch}${roles[ch] ? ` · ${roles[ch]}` : ""}</span>
        <div class="rc-bar">
          ${c ? `<i class="cal" style="left:${pos(c.min)};width:calc(${pos(c.max)} - ${pos(c.min)})"></i>` : ""}
          <i class="mm" style="left:${pos(lo)}" title="MIN ${lo}"></i><i class="mm" style="left:${pos(hi)}" title="MAX ${hi}"></i>
          <i class="tr" style="left:${pos(tr)}" title="TRIM ${tr}"></i>
          <b style="left:${pos(v)}" class="${v ? "" : "none"}"></b></div>
        <span class="val">${v || "—"}</span></div>`;
    }).join("");
    if (R.cal) for (let ch = 1; ch <= N; ch++) {
      const v = rc(ch); if (v < 800 || v > 2200) continue;
      const c = (R.cal[ch] ||= { min: v, max: v });
      c.min = Math.min(c.min, v); c.max = Math.max(c.max, v);
    }
    // aktif mod konumu
    const fch = pv("FLTMODE_CH") || 5, slot = rc(fch) ? slotOf(rc(fch)) : 0;
    for (const el of document.querySelectorAll(".rc-mode")) el.classList.toggle("on", Number(el.dataset.slot) === slot);
    const h = $("#rc-fs-hint");
    if (h) {
      const thrCh = pv("RCMAP_THROTTLE") || 3, fsv = Number($('#rc-fs [data-k="FS_THR_VALUE"]')?.value), thrMin = pv(`RC${thrCh}_MIN`);
      h.innerHTML = `Şu anki gaz PWM: <b>${rc(thrCh) || "—"}</b> · RC${thrCh}_MIN: ${thrMin ?? "—"}` +
        (fsv && thrMin && fsv >= thrMin - 10 ? ` · <span class="warn">Eşik, gaz MIN değerinin en az 10 altında olmalı (yoksa normal uçuşta failsafe tetiklenir)</span>` : "");
    }
  }

  function renderCalTable() {
    const box = $("#rc-cal-result");
    if (!R.calDone) { box.innerHTML = ""; return; }
    const rows = Object.entries(R.calDone);
    box.innerHTML = `<table class="rc-opt-table"><thead><tr><th>Kanal</th><th>MIN</th><th>TRIM</th><th>MAX</th></tr></thead><tbody>` +
      rows.map(([ch, c]) => `<tr><td>CH${ch}</td><td>${pv(`RC${ch}_MIN`)} → <b>${c.min}</b></td><td>${pv(`RC${ch}_TRIM`)} → <b>${c.trim}</b></td><td>${pv(`RC${ch}_MAX`)} → <b>${c.max}</b></td></tr>`).join("") +
      `</tbody></table><div class="act-row"><button class="primary small" data-w="cal">Kalibrasyonu yaz</button><button class="ghost small" data-w="cal-cancel">Vazgeç</button></div>`;
  }

  $("#rc-cal").onclick = () => {
    if (S.st?.armed) return toast("Kalibrasyon için DISARM edin", "err");
    if (!R.cal) {
      if (!confirm("Kumanda kalibrasyonu:\n\n1) Pervaneleri sökün, kumandayı açın.\n2) Başlata bastıktan sonra TÜM çubukları ve anahtarları uç noktalarına götürün.\n3) Çubukları ortaya, gazı en alta alıp 'Bitir'e basın.\n\nBaşlatılsın mı?")) return;
      R.cal = {}; R.calDone = null; renderCalTable();
      $("#rc-cal").textContent = "Bitir (çubuklar ortada, gaz altta)"; $("#rc-cal").classList.add("armed");
      return;
    }
    const done = {};
    const thrCh = pv("RCMAP_THROTTLE") || 3;
    for (const [ch, c] of Object.entries(R.cal)) {
      if (c.max - c.min < 200) continue;          // oynatılmayan kanal
      const now = rc(ch);
      done[ch] = { min: c.min, max: c.max, trim: Number(ch) === thrCh ? c.min : Math.min(c.max, Math.max(c.min, now)) };
    }
    R.cal = null; $("#rc-cal").textContent = "Kalibrasyonu başlat"; $("#rc-cal").classList.remove("armed");
    if (!Object.keys(done).length) { toast("Hiçbir kanal yeterince oynatılmadı (en az 200 µs aralık)", "err"); return; }
    R.calDone = done; renderCalTable();
  };

  // ---------------------------------------------------------------- yazma düğmeleri
  $("#rc-view").addEventListener("click", (e) => {
    const w = e.target.closest("[data-w]")?.dataset.w; if (!w) return;
    const val = (sel) => Number($(`#rc-view [data-k="${sel}"]`)?.value);
    if (w === "modes") writeAll(Object.fromEntries([1, 2, 3, 4, 5, 6].map((i) => [`FLTMODE${i}`, val(`FLTMODE${i}`)])), "Uçuş modları");
    if (w === "opts") {
      const ch = {};
      for (const el of document.querySelectorAll('#rc-opts [data-k^="RC"]')) ch[el.dataset.k] = Number(el.value);
      for (const el of document.querySelectorAll("#rc-opts [data-rev]")) ch[`RC${el.dataset.rev}_REVERSED`] = el.checked ? 1 : 0;
      writeAll(ch, "Kanal seçenekleri");
    }
    if (w === "fs") {
      const thrCh = pv("RCMAP_THROTTLE") || 3, v = val("FS_THR_VALUE");
      if (val("FS_THR_ENABLE") > 0 && v >= (pv(`RC${thrCh}_MIN`) ?? 1000) - 10 && !confirm("Eşik gaz MIN değerine çok yakın: normal uçuşta failsafe tetiklenebilir. Yine de yazılsın mı?")) return;
      writeAll({ FS_THR_ENABLE: val("FS_THR_ENABLE"), FS_THR_VALUE: v }, "Kumanda failsafe");
    }
    if (w === "cal") {
      const ch = {};
      for (const [c, d] of Object.entries(R.calDone || {})) Object.assign(ch, { [`RC${c}_MIN`]: d.min, [`RC${c}_MAX`]: d.max, [`RC${c}_TRIM`]: d.trim });
      writeAll(ch, "Kumanda kalibrasyonu").then(() => { R.calDone = null; renderCalTable(); });
    }
    if (w === "cal-cancel") { R.calDone = null; renderCalTable(); }
  });

  return {
    show() { const key = `${S.st?.firmware}|${S.st?.params_complete}`; if (key !== R.loadedKey) { R.loadedKey = key; load(); } renderStatic(); renderBars(); },
    onTelemetry() {
      const key = `${S.st?.firmware}|${S.st?.params_complete}`;
      if (key !== R.loadedKey) { R.loadedKey = key; load(); }
      renderBars();
    },
  };
}
