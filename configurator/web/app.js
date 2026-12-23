// GCS Parts Configurator — user interface (v2)
import { initSimulator } from "./simulator.js";
import { langSwitch, translateDom, tt } from "./i18n.js";
import { showVersion } from "./version.js";
import { $, ask, esc, fmt, api, download, loadJSON, patch } from "./util.js";
import { initOperator } from "./operator.js";
import { PartsForm, presetValues } from "./parts.js";
translateDom();
initOperator();
langSwitch($("#lang"));

const STORAGE_KEY = "gcs-configurator-build-v2";

// Wizard steps: each one covers one or more categories
const STEPS = [
  { id: "type", title: tt("Drone type"), sub: tt("Choose the class; typical parts are suggested"), cats: [] },
  { id: "frame", title: tt("Frame"), sub: tt("Frame class, motor layout, size"), cats: ["frame", "vtol_frame"] },
  { id: "fc", title: tt("Flight controller"), sub: tt("Board and port mapping"), cats: ["flight_controller"] },
  { id: "thrust", title: tt("Propulsion"), sub: tt("ESC, motor and propeller"), cats: ["esc", "motor", "propeller"] },
  { id: "power", title: tt("Power"), sub: tt("Battery and power module"), cats: ["battery", "power_module"] },
  { id: "sensors", title: tt("Position and sensors"), sub: tt("GPS, rangefinder, optical flow"), cats: ["gps", "rangefinder", "optical_flow"] },
  { id: "links", title: tt("Communication"), sub: tt("RC receiver, telemetry, companion computer"), cats: ["rc_receiver", "telemetry", "companion"] },
  { id: "options", title: tt("General options"), sub: tt("Failsafe, geofence, logging…"), cats: ["__options"] },
  { id: "preview", title: tt("Preview"), sub: tt("Check the warnings and write the parameters to the vehicle"), cats: [] },
];
const stepOfAlert = (a) => {
  if (!a.step) return "preview";
  const s = STEPS.find((x) => x.id === a.step || x.cats.includes(a.step) || (a.step === "options" && x.id === "options"));
  return s ? s.id : "preview";
};

const state = {
  catalog: null,
  build: { name: "", firmware: null },
  form: null,           // PartsForm: components + options
  result: null,
  vehicle: null,
  filter: "all",
  search: "",
  dirty: false,         // changes that are in no saved build
  step: Math.trunc(Number(localStorage.getItem("gcs-wizard-step"))) || 0,
};

const CATALOG_TEXT = new Set(["title", "label", "help", "name", "notes", "description", "unit", "hint"]);
function renderParts() { state.form.render(); }

// =============================================================== wizard
const alertsOf = (level, stepId) => (state.result?.alerts || []).filter((a) =>
  (!level || a.level === level) && (!stepId || stepOfAlert(a) === stepId));

function alertHTML(a, withStep = false) {
  const st = STEPS.find((x) => x.id === stepOfAlert(a));
  return `<div class="alert ${a.level}${a.blocking ? " blocking" : ""}">
    <span class="ic">${a.level === "critical" ? "⛔" : "⚠"}</span>
    <span class="tx">${esc(a.msg)}</span>
    ${a.blocking ? `<span class="tag">${tt("blocks the output")}</span>` : ""}
    ${withStep && st && st.id !== "preview" ? `<button class="ghost small" data-goto="${st.id}">${esc(st.title)} →</button>` : ""}</div>`;
}

function renderAlerts() {
  const step = STEPS[state.step];
  // warnings inside a step
  const here = step.id === "preview" ? [] : alertsOf(null, step.id);
  $("#step-alerts").innerHTML = here.map((a) => alertHTML(a)).join("");
  // preview board
  const crit = alertsOf("critical"), caut = alertsOf("caution");
  $("#alert-board").innerHTML = (!crit.length && !caut.length)
    ? `<div class="alert ok"><span class="ic">✓</span><span class="tx">${tt("No warnings — the build looks consistent.")}</span></div>`
    : `${crit.length ? `<div class="alert-group"><div class="ag-head critical">${tt("Critical ({crit})", { crit: crit.length })} <span>${tt("must be fixed before flying")}</span></div>${crit.map((a) => alertHTML(a, true)).join("")}</div>` : ""}
       ${caut.length ? `<div class="alert-group"><div class="ag-head caution">${tt("Caution ({caut})", { caut: caut.length })} <span>${tt("please check")}</span></div>${caut.map((a) => alertHTML(a, true)).join("")}</div>` : ""}`;
  renderStepper();
  renderFoot();
}

function renderStepper() {
  patch($("#stepper"), STEPS.map((s, i) => {
    const c = alertsOf("critical", s.id).length, w = alertsOf("caution", s.id).length;
    return `<button class="st ${i === state.step ? "on" : ""} ${i < state.step ? "past" : ""}" data-step="${i}">
      <span class="no">${i + 1}</span><span class="nm">${esc(s.title)}</span>
      ${c ? `<span class="bd critical" title="${tt("{n} critical", { n: c })}">${c}</span>` : ""}${w ? `<span class="bd caution" title="${tt("{n} caution", { n: w })}">${w}</span>` : ""}</button>`;
  }).join(""));
}

function renderFoot() {
  const c = alertsOf("critical").length, w = alertsOf("caution").length;
  const n = state.result?.params?.length ?? 0;
  $("#foot-mid").innerHTML = `<span>${tt("{n} parameters", { n })}</span>
    <span class="bd critical ${c ? "" : "zero"}">${tt("{n} critical", { n: c })}</span><span class="bd caution ${w ? "" : "zero"}">${tt("{n} caution", { n: w })}</span>`;
  $("#btn-prev").disabled = state.step === 0;
  const last = state.step === STEPS.length - 1;
  $("#btn-next").classList.toggle("hidden", last);
  $("#btn-next").textContent = state.step === STEPS.length - 2 ? tt("Preview →") : tt("Next →");
}

function goStep(i) {
  state.step = Math.max(0, Math.min(STEPS.length - 1, i));
  localStorage.setItem("gcs-wizard-step", state.step);
  const s = STEPS[state.step];
  $("#step-head").innerHTML = `<div class="kicker">${tt("Step {step} / {STEPS}", { step: state.step + 1, STEPS: STEPS.length })}</div><h2>${esc(s.title)}</h2><p>${esc(s.sub)}</p>`;
  $("#type-step").classList.toggle("hidden", s.id !== "type");
  $("#preview").classList.toggle("hidden", s.id !== "preview");
  $("#parts").classList.toggle("hidden", !s.cats.length);
  if (s.cats.length) { state.form.only = s.cats; renderParts(); }
  if (s.id === "type") renderTypes();
  if (s.id === "preview") renderPartSummary();
  renderAlerts();
  $("#wizard").scrollTop = 0;
}

// ---------------------------------------------------------------- drone type
function renderTypes() {
  const types = state.catalog.drone_types || [];
  const cur = state.form.options.drone_type || "";
  const rng = (v, u = "") => Array.isArray(v) ? `${v[0]}${v[0] !== v[1] ? `–${v[1]}` : ""}${u}` : esc(v ?? "");
  $("#type-grid").innerHTML = types.map((t) => {
    const ty = t.typical || {};
    const chips = [ty.prop_in && `${rng(ty.prop_in, '"')} ${tt("prop")}`, ty.wheelbase_mm && `${rng(ty.wheelbase_mm, " mm")}`,
      ty.cells && `${rng(ty.cells, "S")}`, ty.motor_kv && `${rng(ty.motor_kv, " KV")}`, ty.auw_g && `${rng(ty.auw_g, " g")}`,
      ty.flight_time_min && `${rng(ty.flight_time_min, " " + tt("min"))}`].filter(Boolean);
    return `<button class="type-card ${cur === t.id ? "on" : ""}" data-type="${esc(t.id)}">
      <div class="tn">${esc(t.name)}</div><div class="td">${esc(t.description || "")}</div>
      <div class="chips">${chips.map((c) => `<span>${c}</span>`).join("")}</div>
      ${Object.keys(t.apply || {}).length ? `<div class="ta">${tt("{apply} suggested part templates are applied", { apply: Object.keys(t.apply).length })}</div>` : ""}</button>`;
  }).join("") + `<button class="type-card ${cur ? "" : "on"}" data-type="">
      <div class="tn">${tt("Custom / without a type")}</div><div class="td">${tt("Choose all parts yourself. The class range check is not done.")}</div></button>` +
    (types.length ? "" : `<p class="help">${tt("No drone class data yet (catalog/research/drone_types.yaml).")}</p>`);
  const sel = types.find((t) => t.id === cur);
  if (sel?.notes) $("#type-grid").insertAdjacentHTML("beforeend", `<div class="type-notes"><b>${esc(sel.name)} — ${tt("notes")}</b><p>${esc(sel.notes)}</p>
    ${(sel.sources || []).length ? `<div class="src">${sel.sources.map((u) => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(u.replace(/^https?:\/\//, "").slice(0, 60))}</a>`).join("")}</div>` : ""}</div>`);
}

async function chooseType(id) {
  const t = (state.catalog.drone_types || []).find((x) => x.id === id);
  if (t && Object.keys(t.apply || {}).length) {
    const names = Object.entries(t.apply).map(([c, pid]) => {
      const cat = state.form.cat(c); const pr = cat?.presets.find((p) => p.id === pid);
      return `<li><b>${esc(cat?.title || c)}:</b> ${esc(pr?.name || pid)}</li>`;
    }).join("");
    const ok = await dialog(`${t.name}`, `<p>${tt("Apply the suggested parts for this class? The current selections in these categories will change.")}</p><ul>${names}</ul>`,
      [[tt("Select the type only"), "type"], [tt("Apply parts"), "apply", "primary"]]);
    if (ok === "apply") {
      for (const [c, pid] of Object.entries(t.apply)) {
        const cat = state.form.cat(c); if (cat) state.form.components[c] = [presetValues(cat, pid)];
      }
    }
    if (!ok) return;
  }
  if (t?.frame_values && state.form.components.frame?.[0]) Object.assign(state.form.components.frame[0], t.frame_values);
  state.form.options = { ...state.form.options, drone_type: id || undefined };
  if (!id) delete state.form.options.drone_type;
  renderTypes(); changed();
}

// ---------------------------------------------------------------- catalog texts
/** Translates the visible texts of the part catalog in place (the YAML files are English). */
function trCatalog(node) {
  if (Array.isArray(node)) node.forEach(trCatalog);
  else if (node && typeof node === "object") {
    for (const [k, v] of Object.entries(node)) {
      if (typeof v !== "string") trCatalog(v);
      else if (CATALOG_TEXT.has(k)) node[k] = tt(v);
    }
  }
  return node;
}

// ---------------------------------------------------------------- preview: part summary
function fieldText(f, v) {
  if (v === null || v === undefined || v === "") return null;
  if (f.type === "select") return f.options.find((o) => String(o.value) === String(v))?.label ?? v;
  if (f.type === "bool") return v ? tt("yes") : null;
  if (f.type === "motors") return tt("{n} motors", { n: v.length });
  return `${v}${f.unit ? " " + f.unit : ""}`;
}

function renderPartSummary() {
  const rows = [];
  for (const cat of state.catalog.categories) {
    if (cat.id === "frame" && state.form.vtol) continue;
    const items = state.form.components[cat.id] || [];
    const stepIdx = STEPS.findIndex((s) => s.cats.includes(cat.id));
    if (!items.length) {
      rows.push(`<div class="ps-row off"><div class="pc">${esc(cat.title)}</div><div class="pv">${cat.required ? `<span class="miss">${tt("MISSING")}</span>` : tt("not fitted")}</div>
        <button class="ghost small" data-step="${stepIdx}">${tt("Edit")}</button></div>`);
      continue;
    }
    items.forEach((v, i) => {
      const pr = cat.presets.find((p) => p.id === v._preset);
      const facts = cat.fields.filter((f) => !f.advanced && f.type !== "text" && f.type !== "port")
        .map((f) => [f.label, fieldText(f, v[f.id])]).filter(([, t]) => t !== null).slice(0, 5);
      rows.push(`<div class="ps-row"><div class="pc">${esc(cat.title)}${items.length > 1 ? ` #${i + 1}` : ""}</div>
        <div class="pv"><b>${esc(pr?.name || tt("Custom values"))}</b>${pr?.verify ? ` <span class="flag soft">${tt("not verified")}</span>` : ""}
          <div class="facts">${facts.map(([l, t]) => `<span>${esc(l)}: <b>${esc(t)}</b></span>`).join("")}</div></div>
        <button class="ghost small" data-step="${stepIdx}">${tt("Edit")}</button></div>`);
    });
  }
  const t = (state.catalog.drone_types || []).find((x) => x.id === state.form.options.drone_type);
  $("#part-summary").innerHTML = `<div class="ps-row"><div class="pc">${tt("Drone type")}</div><div class="pv"><b>${esc(t?.name || tt("Custom"))}</b></div>
    <button class="ghost small" data-step="0">${tt("Edit")}</button></div>` + rows.join("");
}

async function loadParamNames() {
  const v = $("#fw-select").value || state.vehicle?.metadata_version || state.catalog.default_version;
  try {
    const names = await api(`/api/param-names/${encodeURIComponent(v)}`);
    $("#param-names").innerHTML = names.map(([n, h]) => `<option value="${esc(n)}">${esc(h)}</option>`).join("");
  } catch {}
}

// =============================================================== generation
let genTimer = null;
function changed(dirty = true) {
  state.dirty = dirty;
  localStorage.setItem(STORAGE_KEY, JSON.stringify({ dirty, build: state.build, components: state.form.components, options: state.form.options }));
  clearTimeout(genTimer);
  genTimer = setTimeout(generate, 200);
}

function payload() {
  return { name: state.build.name, components: state.form.components, options: state.form.options,
           firmware: $("#fw-select").value || null };
}

let genSeq = 0;
async function generate() {
  const my = ++genSeq;                     // an old (slow) response must not overwrite the newer one (#22)
  let r;
  try {
    r = await api("/api/generate", { method: "POST", body: payload() });
  } catch (e) {                            // show the error text in the warning box (#9)
    r = { params: [], errors: [e.message], warnings: [], notes: [], files: [],
          alerts: [{ level: "critical", blocking: true, msg: tt("Parameters could not be generated: {message}", { message: e.message }) }] };
  }
  if (my !== genSeq) return;
  state.result = r;
  state.form.setDerived(r.derived);
  renderResult();
}

function renderResult() {
  const r = state.result;
  if (!r) return;
  const changedN = r.params.filter((p) => p.status === "changed" || p.status === "missing").length;
  const rebootN = r.params.filter((p) => p.reboot).length;
  $("#summary").innerHTML = `
    <div class="stat"><div class="n">${r.params.length}</div><div class="l">${tt("parameters · {firmware} {version}", { firmware: r.firmware || "", version: esc(r.version || "") })}</div></div>
    ${r.vehicle ? `<div class="stat chg"><div class="n">${changedN}</div><div class="l">${tt("will change on the vehicle")}</div></div>` : ""}
    <div class="stat rb"><div class="n">${rebootN}</div><div class="l">${tt("need a reboot")}</div></div>
    <div class="stat err"><div class="n">${alertsOf("critical").length}</div><div class="l">${tt("critical")}</div></div>
    <div class="stat warnc"><div class="n">${alertsOf("caution").length}</div><div class="l">${tt("caution")}</div></div>`;

  renderAlerts();
  $("#messages").innerHTML =
    r.notes.map((m) => `<div class="msg note">${esc(m)}</div>`).join("") +
    (r.files || []).map((f, k) => `<div class="msg file"><b>${tt("Extra file:")}</b> <code>${esc(f.name)}</code>
      <button class="ghost small" data-file="${k}">${tt("Download")}</button> <span>${esc(f.help || "")}</span>
      <details><summary>${tt("Show contents")}</summary><pre>${esc(f.content)}</pre></details></div>`).join("");

  const q = state.search.toUpperCase();
  const rows = r.params.filter((p) => {
    if (q && !p.name.includes(q) && !(p.title || "").toUpperCase().includes(q)) return false;
    if (state.filter === "changed") return p.status === "changed" || p.status === "missing" || p.status === "offline";
    if (state.filter === "reboot") return p.reboot;
    return true;
  });

  $("#params").classList.toggle("hide-cur", !r.vehicle);
  $("#params tbody").innerHTML = rows.length ? rows.map((p) => {
    const soft = p.issues.filter((i) => i.level === "soft").map((i) => i.msg).join("; ");
    const flags =
      (p.reboot ? `<span class="flag rb" title="${tt("The change takes effect after a reboot")}">${tt("reboot")}</span>` : "") +
      (!p.known ? `<span class="flag miss">${tt("not in this version")}</span>` : "") +
      (p.simulated ? `<span class="flag soft" title="${esc(p.simulated)}">${p.status === "kept" ? tt("not in the simulation") : tt("adapted for the simulation")}</span>` : "") +
      (p.status === "missing" ? `<span class="flag miss" title="${tt("Not in the vehicle's list yet; appears once the related parameter is enabled and the vehicle rebooted")}">${tt("not on vehicle")}</span>` : "") +
      (p.override ? `<span class="flag ovr" title="${tt("Custom parameter typed by the user")}">${tt("custom")}</span>` : "") +
      (soft ? `<span class="flag soft" title="${esc(soft)}">${tt("outside documented range")}</span>` : "");
    const cls = [p.status === "changed" || p.status === "missing" ? "changed" : "", p.known ? "" : "unknown"].join(" ");
    return `<tr class="${cls}">
      <td class="name" title="${esc(p.doc)}">${esc(p.name)}${flags}<span class="t">${esc(p.title)}</span></td>
      <td class="num val">${fmt(p.value)}${p.units ? ` <span class="t" style="display:inline">${esc(p.units)}</span>` : ""}</td>
      <td class="num cur-col">${fmt(p.current)}</td>
      <td class="src">${esc(p.source)}</td>
      <td class="why">${esc(p.reason)}</td></tr>`;
  }).join("") : `<tr><td colspan="5" class="empty">${r.errors.length ? tt("Fix the errors") : tt("No parameters")}</td></tr>`;

  updateButtons();
}

// =============================================================== vehicle
function updateButtons() {
  const v = state.vehicle;
  const ok = v?.connected && !v.armed;
  const hasErr = !state.result || state.result.errors.length > 0;
  $("#btn-write").disabled = !ok || hasErr || !state.result?.vehicle;
  $("#btn-reboot").disabled = !ok;
  $("#btn-export").disabled = hasErr;
}

function renderVehicle() {
  const v = state.vehicle || {};
  const pill = $("#veh-pill");
  if (v.params_loading) { pill.className = "pill busy"; pill.textContent = tt("Parameters {params_received}/{param_count}", { params_received: v.params_received, param_count: v.param_count || "?" }); }
  else if (v.connected && v.armed) { pill.className = "pill armed"; pill.textContent = tt("ARMED · {firmware}", { firmware: v.firmware || "" }); }
  else if (v.connected) { pill.className = "pill on"; pill.textContent = tt("Connected · {autopilot} {firmware} · {param_count} params", { autopilot: v.autopilot || "", firmware: v.firmware || "?", param_count: v.param_count }); }
  else if (v.link_open) { pill.className = "pill busy"; pill.textContent = tt("Waiting for heartbeat"); }
  else { pill.className = "pill off"; pill.textContent = tt("Not connected"); }
  $("#btn-connect").textContent = v.link_open ? tt("Disconnect") : tt("Connect");
  const fwSel = $("#fw-select");
  fwSel.disabled = !!v.connected;
  if (v.connected && v.metadata_version) fwSel.value = "";
  simulator?.show(v.simulated);
  updateButtons();
}

let simulator = null;
let lastConnected = null;
let pollSent = 0, pollShown = 0;
async function pollVehicle() {
  const seq = ++pollSent;
  let v = null;
  try { v = await api("/api/vehicle"); } catch {}
  if (seq < pollShown) return;          // a newer answer is already shown
  pollShown = seq; state.vehicle = v;
  renderVehicle();
  const key = `${state.vehicle?.connected}-${state.vehicle?.params_received}-${state.vehicle?.params_loading}`;
  if (key !== lastConnected) { lastConnected = key; if (!state.vehicle?.params_loading) generate(); }
}

async function toggleConnect() {
  const btn = $("#btn-connect");
  if (state.vehicle?.link_open) {
    if (state.vehicle.connected && state.vehicle.armed && !state.vehicle.simulated && !await dialog(tt("The vehicle is ARMED"),
      `<p>${tt("The vehicle is ARMED. Without this ground station there are no commands and no warnings, and its GCS failsafe may act (RTL or landing). Disconnect?")}</p>`,
      [[tt("Cancel"), false, "primary"], [tt("Disconnect"), true, "ghost danger"]])) return;
    try { await api("/api/vehicle/disconnect", { method: "POST" }); }
    catch (e) { dialog(tt("Could not disconnect"), `<p>${esc(e.message)}</p>`, [[tt("OK")]]); }
  } else {
    btn.disabled = true; btn.textContent = tt("Connecting…");
    try {
      await api("/api/vehicle/connect", { method: "POST", body: { url: $("#conn-url").value.trim() } });
      localStorage.setItem("gcs-conn-url", $("#conn-url").value.trim());
    } catch (e) { dialog(tt("Could not connect"), `<p>${esc(e.message)}</p>`, [[tt("OK")]]); }
    btn.disabled = false;
  }
  await pollVehicle();
}

let answer = null;          // answers the open dialog() with nothing
function dialog(title, html, buttons) {
  const dlg = $("#dlg");
  answer?.();
  $("#dlg-title").textContent = title;
  $("#dlg-content").innerHTML = html;
  const acts = $("#dlg-actions");
  acts.innerHTML = "";
  return new Promise((resolve) => {
    const finish = (value) => {
      if (answer !== none) return;
      answer = dlg.onclose = null;
      if (dlg.open) dlg.close();
      resolve(value);
    };
    const none = () => finish(undefined);
    answer = none;
    dlg.oncancel = null;
    dlg.onclose = () => { if (!dlg.open) none(); };   // Escape. The browser reports the closing of the dialog before this one only now
    for (const [label, value, cls] of buttons) {
      const b = document.createElement("button");
      b.textContent = label;
      b.className = cls || "ghost";
      b.onclick = () => finish(value);
      acts.appendChild(b);
    }
    dlg.showModal();
  });
}

async function writeToVehicle() {
  const r = state.result;
  const todo = r.params.filter((p) => p.status !== "same" && p.status !== "kept");
  const kept = r.params.filter((p) => p.status === "kept").length;
  const reboot = todo.filter((p) => p.reboot).length;
  const crit = (r.alerts || []).filter((a) => a.level === "critical" && !a.blocking);
  if (crit.length) {
    const go = await dialog(tt("There are critical warnings"), `<p>${tt("The parameters can be written, but these problems endanger the flight:")}</p>
      ${crit.map((a) => alertHTML(a)).join("")}`, [[tt("Go back"), false, "primary"], [tt("Continue anyway"), true, "ghost danger"]]);
    if (!go) return;
  }
  const ok = await dialog(tt("Write to the vehicle?"), `
    <p><b>${todo.length}</b> ${tt("parameters will be written ({todo} already have the same value).", { todo: r.params.length - todo.length - kept })}
    ${kept ? `<br>${tt("{kept} parameters describe hardware the simulator does not have and are left out.", { kept })}` : ""}
    ${reboot ? `<br><b>${reboot}</b> ${tt("of them need a reboot.")}` : ""}</p>
    <p style="color:var(--muted)">${tt("All parameters on the vehicle are backed up before writing. The operation stops if the vehicle is ARMED.")}</p>`,
    [[tt("Cancel"), false], [tt("Write"), true, "primary"]]);
  if (!ok) return;

  let job;
  try {
    job = await api("/api/vehicle/write", { method: "POST", body: { params: todo.map(({ name, value, bits }) => ({ name, value, bits })) } });
  } catch (e) { return dialog(tt("Writing could not be started"), `<p>${esc(e.message)}</p>`, [[tt("OK")]]); }

  const dlg = $("#dlg");
  answer?.();
  $("#dlg-title").textContent = tt("Writing parameters");
  $("#dlg-actions").innerHTML = "";
  let writing = true;
  dlg.oncancel = (e) => e.preventDefault();                  // Escape does not stop the writing, so it must not hide it either
  dlg.onclose = () => { if (writing && !dlg.open) dlg.showModal(); };     // a browser lets a second Escape through
  const closeProgress = () => { writing = false; dlg.oncancel = dlg.onclose = null; dlg.close(); };
  dlg.showModal();
  try {
    while (job.state === "running") {
      $("#dlg-content").innerHTML = `<p>${esc(job.phase)}… ${job.done}/${job.total}</p>
        <div class="progress"><div style="width:${job.total ? (100 * job.done) / job.total : 0}%"></div></div>`;
      await new Promise((res) => setTimeout(res, 400));
      job = await api(`/api/vehicle/jobs/${job.id}`);
    }
  } catch (e) {                            // the dialog must not hang if the progress cannot be read (#11)
    closeProgress();
    return dialog(tt("The write status could not be read"), `<p>${esc(e.message)}</p><p>${tt("Writing may still be in progress on the vehicle: check the connection and read the parameters again.")}</p>`, [[tt("OK")]]);
  }
  closeProgress();

  const label = { written: tt("written"), same: tt("same"), failed: tt("Error"), not_on_vehicle: tt("not on vehicle") };
  const counts = job.results.reduce((a, x) => ((a[x.status] = (a[x.status] || 0) + 1), a), {});
  const missing = counts.not_on_vehicle || 0;
  const backupName = job.backup ? job.backup.split(/[\\/]/).pop() : null;
  const html = job.state === "failed"
    ? `<div class="msg error">${esc(job.error)}</div>`
    : `<p>${Object.entries(counts).map(([k, n]) => `${label[k] || k}: <b>${n}</b>`).join(" · ")}</p>
       ${missing ? `<div class="msg warn">${tt("{missing} parameters are not visible on the vehicle. They usually appear once another parameter is enabled and the vehicle is rebooted (e.g. DShot → SERVO_BLH_*). Reboot and", { missing })} <b>${tt("write again")}</b>${tt(". If they are still missing, this board or firmware does not support the feature (e.g. no BLHeli in SITL).")}</div>` : ""}
       ${job.kept?.length ? `<details class="msg note"><summary>${tt("{n} parameters differ from a real vehicle", { n: job.kept.length })}</summary>${job.kept.map((k) => `<div>${esc(k.name)}: ${k.value === null ? tt("not written") : fmt(k.value)} — ${esc(k.reason)}</div>`).join("")}</details>` : ""}
       ${job.reboot_needed ? `<div class="msg note">${tt("Reboot the vehicle for the changes to take effect.")}</div>` : ""}
       <div class="result-list">${job.results.filter((x) => x.status !== "same").map((x) =>
         `<div class="st-${x.status}">${esc(x.name)}: ${fmt(x.old)} → ${fmt(x.new)} (${label[x.status] || x.status})${x.error ? " — " + esc(x.error) : ""}</div>`).join("")}</div>
       ${backupName ? `<p style="color:var(--muted)">${tt("Backup:")} <a href="/api/vehicle/backups/${encodeURIComponent(backupName)}" style="color:var(--accent)">${esc(backupName)}</a></p>` : ""}`;
  const buttons = job.reboot_needed && state.vehicle?.connected ? [[tt("Close"), false], [tt("Reboot"), true, "primary"]] : [[tt("Close"), false]];
  const doReboot = await dialog(job.state === "failed" ? tt("Writing failed") : tt("Writing finished"), html, buttons);
  if (doReboot) await rebootVehicle(true);
  await pollVehicle();
  generate();
}

async function rebootVehicle(skipConfirm = false) {
  if (!skipConfirm) {
    const ok = await dialog(tt("Reboot the vehicle?"), `<p>${tt("The connection drops briefly; then the parameters are read again.")}</p>`,
      [[tt("Cancel"), false], [tt("Reboot"), true, "primary"]]);
    if (!ok) return;
  }
  try { await api("/api/vehicle/reboot", { method: "POST" }); } catch (e) { return dialog(tt("Error"), `<p>${esc(e.message)}</p>`, [[tt("OK")]]); }
  // First wait for the link to drop (rebooting), then for the heartbeat to come back (#20)
  let dropped = false;
  for (let i = 0; i < 60; i++) {
    await new Promise((res) => setTimeout(res, 1000));
    await pollVehicle();
    if (!state.vehicle?.connected) dropped = true;
    else if (dropped || i >= 12) break;    // if the drop is never seen (very fast boot), continue after 12 s
  }
  // The server reads the parameters again by itself
  for (let i = 0; i < 90 && state.vehicle?.connected; i++) {
    const v = state.vehicle;
    if (v.param_count && !v.params_loading && v.params_received >= v.param_count) break;
    await new Promise((res) => setTimeout(res, 1000));
    await pollVehicle();
  }
}

// =============================================================== save / export
async function refreshBuildList() {
  const names = await api("/api/builds");
  $("#build-list").innerHTML = `<option value="">${tt("Saved builds…")}</option>` + names.map((n) => `<option>${esc(n)}</option>`).join("");
}

async function saveBuild() {
  const name = $("#build-name").value.trim();
  if (!name) return dialog(tt("A build name is required"), `<p>${tt("Type a name in the box at the top to save (e.g. X500-01).")}</p>`, [[tt("OK")]]);
  state.build.name = name;
  const body = structuredClone(payload());
  try {
    await api(`/api/builds/${encodeURIComponent(name)}`, { method: "PUT", body });
    changed(JSON.stringify(payload()) !== JSON.stringify(body));      // edited while it was being saved
    await refreshBuildList();
    $("#build-list").value = name;
  } catch (e) { dialog(tt("Could not save"), `<p>${esc(e.message)}</p>`, [[tt("OK")]]); }
}

async function deleteBuild() {
  const name = $("#build-list").value;
  if (!name) return dialog(tt("Could not delete"), `<p>${tt("Choose a saved build in the list first.")}</p>`, [[tt("OK")]]);
  if (!await ask(tt("Delete the saved build '{name}'? This cannot be undone.", { name }))) return;
  try {
    await api(`/api/builds/${encodeURIComponent(name)}`, { method: "DELETE" });
    await refreshBuildList();
    if (state.build.name === name) changed();          // what is on the screen is no longer saved anywhere
  } catch (e) { dialog(tt("Could not delete"), `<p>${esc(e.message)}</p>`, [[tt("OK")]]); }
}

const mayDiscard = () => !state.dirty || ask(tt("The changes to this build are not saved. Discard them?"));

async function loadBuild(name) {
  if (!name) return;
  if (!await mayDiscard()) { $("#build-list").value = ""; return; }
  let b;
  try { b = await api(`/api/builds/${encodeURIComponent(name)}`); }
  catch (e) { return dialog(tt("Could not load"), `<p>${esc(e.message)}</p>`, [[tt("OK")]]); }
  state.build = { name: b.name, firmware: b.firmware };
  if ($("#fw-select")) $("#fw-select").value = b.firmware || "";     // update the selector too (#10)
  state.form.components = partLists(b.components);
  state.form.options = b.options || {};
  $("#build-name").value = b.name;
  goStep(state.step); changed(false);
}

async function exportParam() {
  try {
    const text = await api("/api/export", { method: "POST", body: payload() });
    download((state.build.name || "gcs").replace(/[^\w.-]+/g, "_") + ".param", text);
  } catch (e) { dialog(tt("Could not export"), `<p>${esc(e.message)}</p>`, [[tt("OK")]]); }
}

/** Saved parts: a list per category (older builds have a single part). */
const partLists = (comps) => Object.fromEntries(Object.entries(comps || {})
  .map(([k, v]) => [k, (Array.isArray(v) ? v : [v]).filter((p) => p && typeof p === "object")]));

// =============================================================== start
function initialBuild() {
  // catalog.starter: example build (category -> preset). Otherwise the first preset of the required ones.
  const starter = state.catalog.starter || {};
  const comps = {};
  for (const cat of state.catalog.categories) {
    let pids = starter[cat.id] ?? (cat.required ? [cat.presets[0]?.id ?? null] : []);
    if (!Array.isArray(pids)) pids = [pids];
    comps[cat.id] = pids.map((pid) => presetValues(cat, pid));
  }
  state.form.components = comps;
  state.form.options = {};
}

async function main() {
  state.catalog = trCatalog(await api("/api/catalog"));
  $("#fw-select").innerHTML = `<option value="">${tt("automatic")}</option>` +
    state.catalog.versions.map((v) => `<option value="${v}">${v}</option>`).join("");

  state.form = new PartsForm($("#parts"), state.catalog, () => changed());
  const saved = loadJSON(STORAGE_KEY, null);
  if (saved?.components) {
    state.build = saved.build || state.build; state.dirty = saved.dirty !== false;
    state.form.components = partLists(saved.components);
    state.form.options = saved.options || {};
  } else initialBuild();
  $("#build-name").value = state.build.name || "";
  $("#fw-select").value = state.build.firmware || "";
  $("#conn-url").value = localStorage.getItem("gcs-conn-url") || $("#conn-url").value;

  goStep(Math.min(state.step, STEPS.length - 1));
  $("#btn-prev").onclick = () => goStep(state.step - 1);
  $("#btn-next").onclick = () => goStep(state.step + 1);
  $("#stepper").onclick = (e) => { const b = e.target.closest("[data-step]"); if (b) goStep(+b.dataset.step); };
  $("#type-grid").onclick = (e) => { const b = e.target.closest("[data-type]"); if (b) chooseType(b.dataset.type); };
  $("#wizard").addEventListener("click", (e) => {
    const g = e.target.closest("[data-goto]"); if (g) return goStep(STEPS.findIndex((s) => s.id === g.dataset.goto));
    const b = e.target.closest(".ps-row [data-step]"); if (b) goStep(+b.dataset.step);
  });
  $("#fw-select").addEventListener("change", (e) => { state.build.firmware = e.target.value || null; loadParamNames(); changed(); });
  $("#messages").addEventListener("click", (e) => {
    const k = e.target.dataset.file;
    if (k !== undefined) { const f = state.result.files[+k]; download(f.name.split("/").pop(), f.content); }
  });
  $("#build-name").addEventListener("input", (e) => { state.build.name = e.target.value; changed(); });
  $("#btn-connect").onclick = toggleConnect;
  simulator = initSimulator({ getBuild: () => ({ components: state.form.components, options: state.form.options }), started: pollVehicle,
    error: (m) => dialog(tt("Error"), `<p>${esc(m)}</p>`, [[tt("OK")]]) });
  $("#btn-write").onclick = writeToVehicle;
  $("#btn-reboot").onclick = () => rebootVehicle();
  $("#btn-export").onclick = exportParam;
  $("#btn-save").onclick = saveBuild;
  $("#btn-new").onclick = async () => {
    if (!await mayDiscard()) return;
    state.build = { name: "", firmware: null };
    initialBuild();
    $("#build-name").value = ""; $("#build-list").value = ""; $("#fw-select").value = "";
    goStep(0); changed(false);
  };
  $("#btn-delete").onclick = deleteBuild;
  $("#build-list").onchange = (e) => loadBuild(e.target.value);
  $("#search").oninput = (e) => { state.search = e.target.value; renderResult(); };
  $("#filter").onclick = (e) => {
    const f = e.target.dataset.f; if (!f) return;
    state.filter = f;
    for (const b of $("#filter").children) b.classList.toggle("on", b.dataset.f === f);
    renderResult();
  };

  await refreshBuildList();
  loadParamNames();
  await pollVehicle();
  setInterval(pollVehicle, 1500);
  generate();
}

main();

showVersion();
