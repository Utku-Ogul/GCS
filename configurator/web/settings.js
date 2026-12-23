// Settings: screen layout profiles. Each tab (Flight Data / Flight Plan) has built-in profiles and
// profiles saved by the user; the active profile and customisations are stored in the browser.
import { N_, tt } from "./i18n.js";
import { $, ask, askText, esc, loadJSON, saveJSON } from "./util.js";
import { U, UNIT_OPTS, setUnits } from "./units.js";

const KEY = "gcs-profiles-v1";

export const PLAN_PRESETS = {
  [N_("Mission Planner (classic)")]: { side: "right", sideW: 270, table: true, botH: 230, extra: [] },
  [N_("Wide map")]: { side: "right", sideW: 230, table: true, botH: 150, extra: [] },
  [N_("Vehicle box on the left")]: { side: "left", sideW: 270, table: true, botH: 230, extra: [] },
  [N_("Plan while watching the flight")]: { side: "right", sideW: 270, table: true, botH: 200, extra: ["hud", "msgs"] },
  [N_("Map only")]: { side: "hidden", sideW: 270, table: false, botH: 230, extra: [] },
};
const PLAN_DEFAULT = "Mission Planner (classic)";

// Take only the expected fields from saved/tampered data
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

export function initSettings({ ws, defs, PRESETS, map, toast, view, pages }) {          // pages: tabs drawn by other modules, tab name -> function(element)
  const ids = Object.keys(defs).filter((id) => id !== "map");
  let st = loadJSON(KEY, {});
  if (!st || typeof st !== "object" || Array.isArray(st)) st = {};                       // corrupt saved value (#8)
  for (const k of ["plan", "data"]) if (!st[k] || typeof st[k] !== "object" || Array.isArray(st[k])) st[k] = {};
  st.plan ||= {}; st.data ||= {};
  st.plan.custom = Object.fromEntries(Object.entries(st.plan.custom && typeof st.plan.custom === "object" ? st.plan.custom : {}).map(([n, c]) => [n, cleanPlanCfg(c, ids)]));
  st.data.custom = st.data.custom && typeof st.data.custom === "object" ? st.data.custom : {};
  if (!st.plan.active || !(st.plan.active in PLAN_PRESETS || st.plan.active in st.plan.custom)) st.plan.active = PLAN_DEFAULT;
  st.plan.cfg = cleanPlanCfg(st.plan.cfg || planProfile(st.plan.active), ids);
  if (!st.data.active || !(st.data.active in PRESETS || st.data.active in st.data.custom)) st.data.active = "Main map";
  const persist = () => saveJSON(KEY, st);

  function planProfile(name) { return structuredClone(PLAN_PRESETS[name] || st.plan.custom?.[name] || PLAN_PRESETS[PLAN_DEFAULT]); }
  const planModified = () => JSON.stringify(cleanPlanCfg(planProfile(st.plan.active), ids)) !== JSON.stringify(st.plan.cfg);

  // ---------------------------------------------------------------- apply the plan layout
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
    if (!Object.hasOwn(PRESETS, name) && !st.data.custom[name]) return;
    const before = st.data.active;
    ws.undoable(tt("Layout: {name}", { name: tt(name) }), () => {
      if (Object.hasOwn(PRESETS, name)) ws.preset(name);
      else { ws.layout = structuredClone(st.data.custom[name]); ws.save(); ws.apply(); }
    }, () => { st.data.active = before; persist(); });
    st.data.active = name; persist();
  }

  // the height of the bottom table is adjusted by dragging (marks the active profile as "modified")
  $("#plan-grip").addEventListener("pointerdown", (e) => {
    e.preventDefault();
    const y0 = e.clientY, h0 = $("#plan-bottom").offsetHeight, grip = e.target;
    grip.setPointerCapture(e.pointerId);
    const mv = (ev) => {
      st.plan.cfg.botH = Math.round(Math.min(Math.max(h0 - (ev.clientY - y0), 110), wsEl.clientHeight * 0.7));
      wsEl.style.setProperty("--bot-h", `${st.plan.cfg.botH}px`); map.invalidateSize();
    };
    const ends = ["pointerup", "pointercancel", "lostpointercapture"];
    const up = () => { grip.removeEventListener("pointermove", mv); for (const k of ends) grip.removeEventListener(k, up); setPlan({}); };
    grip.addEventListener("pointermove", mv); for (const k of ends) grip.addEventListener(k, up);
  });

  // ---------------------------------------------------------------- settings window
  const dlg = $("#settings");
  let tab = "plan";
  const opt = (name, active, custom) =>
    `<button class="prof ${name === active ? "on" : ""}" data-use="${esc(name)}">${esc(custom ? name : tt(name))}${custom ? `<span class="tag">${tt("own")}</span>` : ""}</button>`;

  function render() {
    const c = st.plan.cfg;
    const planList = Object.keys(PLAN_PRESETS).map((n) => opt(n, st.plan.active, false)).join("") +
      Object.keys(st.plan.custom).map((n) => opt(n, st.plan.active, true)).join("");
    const dataList = Object.keys(PRESETS).map((n) => opt(n, st.data.active, false)).join("") +
      Object.keys(st.data.custom).map((n) => opt(n, st.data.active, true)).join("");
    $("#set-body").onclick = $("#set-body").onchange = $("#set-body").onsubmit = null;
    if (Object.hasOwn(pages, tab)) {
      pages[tab]($("#set-body"));
      $("#set-actions").innerHTML = `<span class="spacer"></span><button class="primary" data-a="close">${tt("Close")}</button>`;
      for (const b of dlg.querySelectorAll(".set-tabs button")) b.classList.toggle("on", b.dataset.tab === tab);
      return;
    }
    if (tab === "units") {
      const PRE = { [N_("Metric (m, m/s)")]: { alt: "m", dist: "m", speed: "ms", vs: "ms" }, [N_("Metric (m, km/h)")]: { alt: "m", dist: "m", speed: "kmh", vs: "ms" },
        [N_("Aviation (ft, knot)")]: { alt: "ft", dist: "m", speed: "kn", vs: "fpm" }, [N_("Imperial (ft, mph)")]: { alt: "ft", dist: "ft", speed: "mph", vs: "fpm" } };
      $("#set-body").innerHTML = `<p class="help">${tt("Units shown on screen. The vehicle is always sent metres and m/s; the conversion is for display only.")}</p>
        <div class="profs">${Object.entries(PRE).map(([n, p]) => `<button class="prof ${Object.keys(p).every((k) => U[k] === p[k]) ? "on" : ""}" data-upre="${esc(JSON.stringify(p))}">${esc(tt(n))}</button>`).join("")}</div>
        <h4>${tt("Detailed")}</h4><div class="set-grid">${Object.entries(UNIT_OPTS).map(([k, o]) =>
          `<label>${esc(o.label)}</label><div class="seg" data-unit="${k}">${Object.entries(o.opts).map(([v, [l]]) =>
            `<button data-v="${v}" class="${U[k] === v ? "on" : ""}">${esc(l)}</button>`).join("")}</div>`).join("")}</div>`;
      $("#set-actions").innerHTML = `<span class="spacer"></span><button class="primary" data-a="close">${tt("Close")}</button>`;
      for (const b of dlg.querySelectorAll(".set-tabs button")) b.classList.toggle("on", b.dataset.tab === tab);
      return;
    }
    const isCustom = (tab === "plan" ? st.plan.custom : st.data.custom)[tab === "plan" ? st.plan.active : st.data.active];
    $("#set-body").innerHTML = tab === "plan" ? `
      <p class="help">${tt("Which layout should the Flight Plan tab use? Choose a built-in profile, or customise below and save your own.")}</p>
      <div class="profs">${planList}</div>
      <div class="set-status">${tt("Active:")} <b>${esc(tt(st.plan.active))}</b>${planModified() ? ` <span class="mod">${tt("· modified (not saved)")}</span>` : ""}</div>
      <h4>${tt("Customise")}</h4>
      <div class="set-grid">
        <label>${tt("Vehicle box")}</label>
        <div class="seg" data-k="side">${[["left", tt("On the left")], ["right", tt("On the right")], ["hidden", tt("Hidden")]].map(([v, l]) =>
          `<button data-v="${v}" class="${c.side === v ? "on" : ""}">${l}</button>`).join("")}</div>
        <label>${tt("Box width")}</label>
        <div class="rng"><input type="range" min="200" max="420" step="10" data-k="sideW" value="${c.sideW}" ${c.side === "hidden" ? "disabled" : ""}><span>${c.sideW} px</span></div>
        <label>${tt("WP table")}</label>
        <label class="chk"><input type="checkbox" data-k="table" ${c.table ? "checked" : ""}> ${tt("Show at the bottom")}</label>
        <label>${tt("Table height")}</label>
        <div class="rng"><input type="range" min="110" max="600" step="10" data-k="botH" value="${c.botH}" ${c.table ? "" : "disabled"}><span>${c.botH} px</span></div>
        <label>${tt("On the plan screen")}<br>${tt("also show")}</label>
        <div class="extras">${ids.map((id) => `<label class="chk"><input type="checkbox" data-extra="${id}" ${c.extra.includes(id) ? "checked" : ""}> ${esc(defs[id].title)}</label>`).join("")}</div>
      </div>` : `
      <p class="help">${tt("Window layout of the Flight Data tab. After moving and resizing the windows, create your own profile with \"Save current layout as profile\".")}</p>
      <div class="profs">${dataList}</div>
      <div class="set-status">${tt("Active:")} <b>${esc(tt(st.data.active))}</b></div>`;
    $("#set-actions").innerHTML = `
      ${isCustom ? `<button class="ghost danger" data-a="del">${tt("Delete this profile")}</button>` : ""}
      ${tab === "plan" && planModified() ? `<button class="ghost" data-a="reset">${tt("Undo changes")}</button>` : ""}
      <span class="spacer"></span>
      <button class="ghost" data-a="save">${tab === "plan" ? tt("Save as profile") : tt("Save current layout as profile")}</button>
      <button class="primary" data-a="close">${tt("Close")}</button>`;
    for (const b of dlg.querySelectorAll(".set-tabs button")) b.classList.toggle("on", b.dataset.tab === tab);
  }

  dlg.addEventListener("click", async (e) => {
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
      if (!await ask(tt("Delete the profile \"{active}\"?", { active: store.active }))) return;
      delete store.custom[store.active];
      if (tab === "plan") usePlan(PLAN_DEFAULT); else { st.data.active = "Main map"; persist(); }
      render();
    }
    if (a === "save") {
      const name = (await askText(tt("Profile name:"), tab === "plan" ? tt("My plan layout") : tt("My layout")) || "").trim().slice(0, 40);
      if (!name) return;
      if (Object.hasOwn(tab === "plan" ? PLAN_PRESETS : PRESETS, name)) return toast(tt("A built-in profile has the same name"), "err");
      if (name.startsWith("__") || name in Object.prototype) return toast(tt("This name cannot be used"), "err");      // (#19)
      if (tab === "plan") { st.plan.custom[name] = structuredClone(st.plan.cfg); st.plan.active = name; }
      else { st.data.custom[name] = structuredClone(ws.layout); st.data.active = name; }
      persist(); render(); toast(tt("Profile \"{name}\" saved", { name }), "ok");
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
