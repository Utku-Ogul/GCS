// Ayarlar: ekran düzeni profilleri. Her sekme (Uçuş Verisi / Uçuş Planı) için hazır profiller ve
// kullanıcının kendi kaydettiği profiller; etkin profil ve özelleştirmeler tarayıcıda saklanır.
import { $, esc, loadJSON, saveJSON } from "./util.js";
import { U, UNIT_OPTS, setUnits } from "./units.js";

const KEY = "gcs-profiles-v1";

export const PLAN_PRESETS = {
  "Mission Planner (klasik)": { side: "right", sideW: 270, table: true, botH: 230, extra: [] },
  "Geniş harita": { side: "right", sideW: 230, table: true, botH: 150, extra: [] },
  "Araç kutusu solda": { side: "left", sideW: 270, table: true, botH: 230, extra: [] },
  "Uçuşu izleyerek planla": { side: "right", sideW: 270, table: true, botH: 200, extra: ["hud", "msgs"] },
  "Yalnız harita": { side: "hidden", sideW: 270, table: false, botH: 230, extra: [] },
};
const PLAN_DEFAULT = "Mission Planner (klasik)";

// Kaydedilmiş/kurcalanmış veriden yalnız beklenen alanları al
function cleanPlanCfg(c, ids) {
  const d = PLAN_PRESETS[PLAN_DEFAULT];
  const num = (v, lo, hi, def) => (Number.isFinite(Number(v)) ? Math.min(Math.max(Number(v), lo), hi) : def);
  return {
    side: ["right", "left", "hidden"].includes(c?.side) ? c.side : d.side,
    sideW: num(c?.sideW, 200, 420, d.sideW),
    table: c?.table !== undefined ? !!c.table : d.table,
    botH: num(c?.botH, 110, 600, d.botH),
    extra: Array.isArray(c?.extra) ? c.extra.filter((x) => ids.includes(x)) : [],
  };
}

export function initSettings({ ws, defs, PRESETS, map, toast, view }) {
  const ids = Object.keys(defs).filter((id) => id !== "map");
  let st = loadJSON(KEY, {});
  if (!st || typeof st !== "object" || Array.isArray(st)) st = {};                       // bozuk kayıt (#8)
  for (const k of ["plan", "data"]) if (!st[k] || typeof st[k] !== "object" || Array.isArray(st[k])) st[k] = {};
  st.plan ||= {}; st.data ||= {};
  st.plan.custom = Object.fromEntries(Object.entries(st.plan.custom && typeof st.plan.custom === "object" ? st.plan.custom : {}).map(([n, c]) => [n, cleanPlanCfg(c, ids)]));
  st.data.custom = st.data.custom && typeof st.data.custom === "object" ? st.data.custom : {};
  if (!st.plan.active || !(st.plan.active in PLAN_PRESETS || st.plan.active in st.plan.custom)) st.plan.active = PLAN_DEFAULT;
  st.plan.cfg = cleanPlanCfg(st.plan.cfg || planProfile(st.plan.active), ids);
  st.data.active ||= "Harita ana";
  const persist = () => saveJSON(KEY, st);

  function planProfile(name) { return structuredClone(PLAN_PRESETS[name] || st.plan.custom?.[name] || PLAN_PRESETS[PLAN_DEFAULT]); }
  const planModified = () => JSON.stringify(cleanPlanCfg(planProfile(st.plan.active), ids)) !== JSON.stringify(st.plan.cfg);

  // ---------------------------------------------------------------- plan düzenini uygula
  const wsEl = $("#ws");
  function applyPlan() {
    const c = st.plan.cfg, on = view() === "plan";
    const H = wsEl.clientHeight || 800;
    wsEl.style.setProperty("--side-w", c.side === "hidden" ? "0px" : `${c.sideW}px`);
    wsEl.style.setProperty("--bot-h", c.table ? `${Math.round(Math.min(c.botH, H * 0.7))}px` : "0px");
    wsEl.classList.toggle("side-left", c.side === "left");
    wsEl.classList.toggle("side-hidden", c.side === "hidden");
    wsEl.classList.toggle("no-table", !c.table);
    for (const id of ids) ws.wins[id]?.classList.toggle("plan-keep", on && c.extra.includes(id));
    requestAnimationFrame(() => map.invalidateSize());
  }

  function setPlan(patch) {
    Object.assign(st.plan.cfg, patch);
    st.plan.cfg = cleanPlanCfg(st.plan.cfg, ids);
    persist(); applyPlan();
  }
  function usePlan(name) {
    st.plan.active = name; st.plan.cfg = cleanPlanCfg(planProfile(name), ids);
    persist(); applyPlan();
  }
  function useData(name) {
    if (name in PRESETS) ws.preset(name);
    else if (st.data.custom[name]) { ws.layout = structuredClone(st.data.custom[name]); ws.save(); ws.apply(); }
    else return;
    st.data.active = name; persist();
  }

  // alt tablo yüksekliği sürüklenerek ayarlanır (etkin profili "değiştirildi" yapar)
  $("#plan-grip").addEventListener("pointerdown", (e) => {
    e.preventDefault();
    const y0 = e.clientY, h0 = $("#plan-bottom").offsetHeight, grip = e.target;
    grip.setPointerCapture(e.pointerId);
    const mv = (ev) => {
      st.plan.cfg.botH = Math.round(Math.min(Math.max(h0 - (ev.clientY - y0), 110), wsEl.clientHeight * 0.7));
      wsEl.style.setProperty("--bot-h", `${st.plan.cfg.botH}px`); map.invalidateSize();
    };
    const up = () => { grip.removeEventListener("pointermove", mv); grip.removeEventListener("pointerup", up); setPlan({}); };
    grip.addEventListener("pointermove", mv); grip.addEventListener("pointerup", up);
  });

  // ---------------------------------------------------------------- ayarlar penceresi
  const dlg = $("#settings");
  let tab = "plan";
  const opt = (name, active, custom) =>
    `<button class="prof ${name === active ? "on" : ""}" data-use="${esc(name)}">${esc(name)}${custom ? `<span class="tag">kendi</span>` : ""}</button>`;

  function render() {
    const c = st.plan.cfg;
    const planList = Object.keys(PLAN_PRESETS).map((n) => opt(n, st.plan.active, false)).join("") +
      Object.keys(st.plan.custom).map((n) => opt(n, st.plan.active, true)).join("");
    const dataList = Object.keys(PRESETS).map((n) => opt(n, st.data.active, false)).join("") +
      Object.keys(st.data.custom).map((n) => opt(n, st.data.active, true)).join("");
    if (tab === "units") {
      const PRE = { "Metrik (m, m/s)": { alt: "m", dist: "m", speed: "ms", vs: "ms" }, "Metrik (m, km/sa)": { alt: "m", dist: "m", speed: "kmh", vs: "ms" },
        "Havacılık (ft, knot)": { alt: "ft", dist: "m", speed: "kn", vs: "fpm" }, "İmparatorluk (ft, mph)": { alt: "ft", dist: "ft", speed: "mph", vs: "fpm" } };
      $("#set-body").innerHTML = `<p class="help">Ekranda gösterilen birimler. Araca her zaman metre ve m/s gönderilir; dönüşüm yalnız ekranda yapılır.</p>
        <div class="profs">${Object.entries(PRE).map(([n, p]) => `<button class="prof ${Object.keys(p).every((k) => U[k] === p[k]) ? "on" : ""}" data-upre="${esc(JSON.stringify(p))}">${esc(n)}</button>`).join("")}</div>
        <h4>Ayrıntılı</h4><div class="set-grid">${Object.entries(UNIT_OPTS).map(([k, o]) =>
          `<label>${esc(o.label)}</label><div class="seg" data-unit="${k}">${Object.entries(o.opts).map(([v, [l]]) =>
            `<button data-v="${v}" class="${U[k] === v ? "on" : ""}">${esc(l)}</button>`).join("")}</div>`).join("")}</div>`;
      $("#set-actions").innerHTML = `<span class="spacer"></span><button class="primary" data-a="close">Kapat</button>`;
      for (const b of dlg.querySelectorAll(".set-tabs button")) b.classList.toggle("on", b.dataset.tab === tab);
      return;
    }
    const isCustom = (tab === "plan" ? st.plan.custom : st.data.custom)[tab === "plan" ? st.plan.active : st.data.active];
    $("#set-body").innerHTML = tab === "plan" ? `
      <p class="help">Uçuş Planı sekmesinde hangi düzen kullanılsın? Hazır bir profil seçin ya da aşağıdan değiştirip kendi profilinizi kaydedin.</p>
      <div class="profs">${planList}</div>
      <div class="set-status">Etkin: <b>${esc(st.plan.active)}</b>${planModified() ? ' <span class="mod">· değiştirildi (kaydedilmedi)</span>' : ""}</div>
      <h4>Özelleştir</h4>
      <div class="set-grid">
        <label>Araç kutusu</label>
        <div class="seg" data-k="side">${[["left", "Solda"], ["right", "Sağda"], ["hidden", "Gizli"]].map(([v, l]) =>
          `<button data-v="${v}" class="${c.side === v ? "on" : ""}">${l}</button>`).join("")}</div>
        <label>Kutu genişliği</label>
        <div class="rng"><input type="range" min="200" max="420" step="10" data-k="sideW" value="${c.sideW}" ${c.side === "hidden" ? "disabled" : ""}><span>${c.sideW} px</span></div>
        <label>WP tablosu</label>
        <label class="chk"><input type="checkbox" data-k="table" ${c.table ? "checked" : ""}> Altta göster</label>
        <label>Tablo yüksekliği</label>
        <div class="rng"><input type="range" min="110" max="600" step="10" data-k="botH" value="${c.botH}" ${c.table ? "" : "disabled"}><span>${c.botH} px</span></div>
        <label>Plan ekranında<br>ayrıca göster</label>
        <div class="extras">${ids.map((id) => `<label class="chk"><input type="checkbox" data-extra="${id}" ${c.extra.includes(id) ? "checked" : ""}> ${esc(defs[id].title)}</label>`).join("")}</div>
      </div>` : `
      <p class="help">Uçuş Verisi sekmesinin pencere düzeni. Pencereleri taşıyıp boyutlandırdıktan sonra "Mevcut düzeni profil olarak kaydet" ile kendi profilinizi oluşturun.</p>
      <div class="profs">${dataList}</div>
      <div class="set-status">Etkin: <b>${esc(st.data.active)}</b></div>`;
    $("#set-actions").innerHTML = `
      ${isCustom ? `<button class="ghost danger" data-a="del">Bu profili sil</button>` : ""}
      ${tab === "plan" && planModified() ? `<button class="ghost" data-a="reset">Değişiklikleri geri al</button>` : ""}
      <span class="spacer"></span>
      <button class="ghost" data-a="save">${tab === "plan" ? "Profil olarak kaydet" : "Mevcut düzeni profil olarak kaydet"}</button>
      <button class="primary" data-a="close">Kapat</button>`;
    for (const b of dlg.querySelectorAll(".set-tabs button")) b.classList.toggle("on", b.dataset.tab === tab);
  }

  dlg.addEventListener("click", (e) => {
    const t = e.target.closest("button"); if (!t) return;
    if (t.dataset.tab) { tab = t.dataset.tab; return render(); }
    if (t.dataset.upre) { setUnits(JSON.parse(t.dataset.upre)); return render(); }
    const useg = t.closest("[data-unit]");
    if (useg) { setUnits({ [useg.dataset.unit]: t.dataset.v }); return render(); }
    if (t.dataset.use) { tab === "plan" ? usePlan(t.dataset.use) : useData(t.dataset.use); return render(); }
    const seg = t.closest(".seg");
    if (seg) { setPlan({ [seg.dataset.k]: t.dataset.v }); return render(); }
    const a = t.dataset.a;
    if (a === "close") dlg.close();
    if (a === "reset") { usePlan(st.plan.active); render(); }
    if (a === "del") {
      const store = tab === "plan" ? st.plan : st.data;
      if (!confirm(`"${store.active}" profili silinsin mi?`)) return;
      delete store.custom[store.active];
      if (tab === "plan") usePlan(PLAN_DEFAULT); else { st.data.active = "Harita ana"; persist(); }
      render();
    }
    if (a === "save") {
      const name = (prompt("Profil adı:", tab === "plan" ? "Benim plan düzenim" : "Benim düzenim") || "").trim().slice(0, 40);
      if (!name) return;
      if (Object.hasOwn(tab === "plan" ? PLAN_PRESETS : PRESETS, name)) return toast("Hazır profillerle aynı ad kullanılamaz", "err");
      if (name.startsWith("__") || name in Object.prototype) return toast("Bu ad kullanılamaz", "err");      // (#19)
      if (tab === "plan") { st.plan.custom[name] = structuredClone(st.plan.cfg); st.plan.active = name; }
      else { st.data.custom[name] = structuredClone(ws.layout); st.data.active = name; }
      persist(); render(); toast(`"${name}" profili kaydedildi`, "ok");
    }
  });
  dlg.addEventListener("input", (e) => {
    const k = e.target.dataset.k;
    if (k === "sideW" || k === "botH") { setPlan({ [k]: Number(e.target.value) }); e.target.nextElementSibling.textContent = `${e.target.value} px`; }
  });
  dlg.addEventListener("change", (e) => {
    if (e.target.dataset.k === "table") { setPlan({ table: e.target.checked }); render(); }
    const x = e.target.dataset.extra;
    if (x) {
      const ex = new Set(st.plan.cfg.extra); e.target.checked ? ex.add(x) : ex.delete(x);
      setPlan({ extra: [...ex] }); render();
    }
    if (e.target.dataset.k === "sideW" || e.target.dataset.k === "botH") render();
  });

  applyPlan();

  function open(which) { tab = which || (view() === "plan" ? "plan" : "data"); render(); dlg.showModal(); }
  $("#btn-settings").onclick = () => open();

  return {
    applyPlan,
    open,
    planProfiles: () => ({ names: [...Object.keys(PLAN_PRESETS), ...Object.keys(st.plan.custom)], active: st.plan.active }),
    usePlan,
    dataActive: (name) => { if (name) { st.data.active = name; persist(); } return st.data.active; },
    dataCustom: () => Object.keys(st.data.custom),
    useData,
  };
}
