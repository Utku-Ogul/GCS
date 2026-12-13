// GCS Parça Yapılandırıcı — arayüz (v2)
import { showVersion } from "./version.js";
import { $, esc, fmt, api, download, loadJSON } from "./util.js";
import { PartsForm, presetValues } from "./parts.js";

const STORAGE_KEY = "gcs-configurator-build-v2";

// Sihirbaz adımları: her biri bir veya birkaç kategori
const STEPS = [
  { id: "type", title: "Drone tipi", sub: "Sınıfı seçin; tipik parçalar önerilir", cats: [] },
  { id: "frame", title: "Gövde", sub: "Gövde sınıfı, motor düzeni, boyut", cats: ["frame"] },
  { id: "fc", title: "Uçuş kontrolcüsü", sub: "Kart ve port eşlemesi", cats: ["flight_controller"] },
  { id: "thrust", title: "İtki sistemi", sub: "ESC, motor ve pervane", cats: ["esc", "motor", "propeller"] },
  { id: "power", title: "Güç", sub: "Batarya ve ölçüm modülü", cats: ["battery", "power_module"] },
  { id: "sensors", title: "Konum ve sensörler", sub: "GPS, mesafe sensörü, optik akış", cats: ["gps", "rangefinder", "optical_flow"] },
  { id: "links", title: "Haberleşme", sub: "RC alıcı, telemetri, yardımcı bilgisayar", cats: ["rc_receiver", "telemetry", "companion"] },
  { id: "options", title: "Genel seçenekler", sub: "Failsafe, geofence, kayıt…", cats: ["__options"] },
  { id: "preview", title: "Önizleme", sub: "Uyarıları kontrol edin, parametreleri araca yazın", cats: [] },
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
  step: Number(localStorage.getItem("gcs-wizard-step") || 0),
};

function renderParts() { state.form.render(); }

// =============================================================== sihirbaz
const alertsOf = (level, stepId) => (state.result?.alerts || []).filter((a) =>
  (!level || a.level === level) && (!stepId || stepOfAlert(a) === stepId));

function alertHTML(a, withStep = false) {
  const st = STEPS.find((x) => x.id === stepOfAlert(a));
  return `<div class="alert ${a.level}${a.blocking ? " blocking" : ""}">
    <span class="ic">${a.level === "critical" ? "⛔" : "⚠"}</span>
    <span class="tx">${esc(a.msg)}</span>
    ${a.blocking ? `<span class="tag">çıktıyı engeller</span>` : ""}
    ${withStep && st && st.id !== "preview" ? `<button class="ghost small" data-goto="${st.id}">${esc(st.title)} →</button>` : ""}</div>`;
}

function renderAlerts() {
  const step = STEPS[state.step];
  // adım içi uyarılar
  const here = step.id === "preview" ? [] : alertsOf(null, step.id);
  $("#step-alerts").innerHTML = here.map((a) => alertHTML(a)).join("");
  // önizleme panosu
  const crit = alertsOf("critical"), caut = alertsOf("caution");
  $("#alert-board").innerHTML = (!crit.length && !caut.length)
    ? `<div class="alert ok"><span class="ic">✓</span><span class="tx">Uyarı yok — yapı tutarlı görünüyor.</span></div>`
    : `${crit.length ? `<div class="alert-group"><div class="ag-head critical">Kritik (${crit.length}) <span>uçmadan önce çözülmeli</span></div>${crit.map((a) => alertHTML(a, true)).join("")}</div>` : ""}
       ${caut.length ? `<div class="alert-group"><div class="ag-head caution">Dikkat (${caut.length}) <span>kontrol edin</span></div>${caut.map((a) => alertHTML(a, true)).join("")}</div>` : ""}`;
  renderStepper();
  renderFoot();
}

function renderStepper() {
  $("#stepper").innerHTML = STEPS.map((s, i) => {
    const c = alertsOf("critical", s.id).length, w = alertsOf("caution", s.id).length;
    return `<button class="st ${i === state.step ? "on" : ""} ${i < state.step ? "past" : ""}" data-step="${i}">
      <span class="no">${i + 1}</span><span class="nm">${esc(s.title)}</span>
      ${c ? `<span class="bd critical" title="${c} kritik">${c}</span>` : ""}${w ? `<span class="bd caution" title="${w} dikkat">${w}</span>` : ""}</button>`;
  }).join("");
}

function renderFoot() {
  const c = alertsOf("critical").length, w = alertsOf("caution").length;
  const n = state.result?.params?.length ?? 0;
  $("#foot-mid").innerHTML = `<span>${n} parametre</span>
    <span class="bd critical ${c ? "" : "zero"}">${c} kritik</span><span class="bd caution ${w ? "" : "zero"}">${w} dikkat</span>`;
  $("#btn-prev").disabled = state.step === 0;
  const last = state.step === STEPS.length - 1;
  $("#btn-next").classList.toggle("hidden", last);
  $("#btn-next").textContent = state.step === STEPS.length - 2 ? "Önizleme →" : "İleri →";
}

function goStep(i) {
  state.step = Math.max(0, Math.min(STEPS.length - 1, i));
  localStorage.setItem("gcs-wizard-step", state.step);
  const s = STEPS[state.step];
  $("#step-head").innerHTML = `<div class="kicker">Adım ${state.step + 1} / ${STEPS.length}</div><h2>${esc(s.title)}</h2><p>${esc(s.sub)}</p>`;
  $("#type-step").classList.toggle("hidden", s.id !== "type");
  $("#preview").classList.toggle("hidden", s.id !== "preview");
  $("#parts").classList.toggle("hidden", !s.cats.length);
  if (s.cats.length) { state.form.only = s.cats; renderParts(); }
  if (s.id === "type") renderTypes();
  if (s.id === "preview") renderPartSummary();
  renderAlerts();
  $("#wizard").scrollTop = 0;
}

// ---------------------------------------------------------------- drone tipi
function renderTypes() {
  const types = state.catalog.drone_types || [];
  const cur = state.form.options.drone_type || "";
  const rng = (v, u = "") => Array.isArray(v) ? `${v[0]}${v[0] !== v[1] ? `–${v[1]}` : ""}${u}` : esc(v ?? "");
  $("#type-grid").innerHTML = types.map((t) => {
    const ty = t.typical || {};
    const chips = [ty.prop_in && `${rng(ty.prop_in, '"')} pervane`, ty.wheelbase_mm && `${rng(ty.wheelbase_mm, " mm")}`,
      ty.cells && `${rng(ty.cells, "S")}`, ty.motor_kv && `${rng(ty.motor_kv, " KV")}`, ty.auw_g && `${rng(ty.auw_g, " g")}`,
      ty.flight_time_min && `${rng(ty.flight_time_min, " dk")}`].filter(Boolean);
    return `<button class="type-card ${cur === t.id ? "on" : ""}" data-type="${esc(t.id)}">
      <div class="tn">${esc(t.name)}</div><div class="td">${esc(t.description || "")}</div>
      <div class="chips">${chips.map((c) => `<span>${c}</span>`).join("")}</div>
      ${Object.keys(t.apply || {}).length ? `<div class="ta">Önerilen ${Object.keys(t.apply).length} parça şablonu uygulanır</div>` : ""}</button>`;
  }).join("") + `<button class="type-card ${cur ? "" : "on"}" data-type="">
      <div class="tn">Özel / tip seçmeden</div><div class="td">Tüm parçaları kendiniz seçin. Sınıf aralığı kontrolü yapılmaz.</div></button>` +
    (types.length ? "" : `<p class="help">Drone sınıfı verisi henüz yok (catalog/research/drone_types.yaml).</p>`);
  const sel = types.find((t) => t.id === cur);
  if (sel?.notes) $("#type-grid").insertAdjacentHTML("beforeend", `<div class="type-notes"><b>${esc(sel.name)} — notlar</b><p>${esc(sel.notes)}</p>
    ${(sel.sources || []).length ? `<div class="src">${sel.sources.map((u) => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(u.replace(/^https?:\/\//, "").slice(0, 60))}</a>`).join("")}</div>` : ""}</div>`);
}

async function chooseType(id) {
  const t = (state.catalog.drone_types || []).find((x) => x.id === id);
  if (t && Object.keys(t.apply || {}).length) {
    const names = Object.entries(t.apply).map(([c, pid]) => {
      const cat = state.form.cat(c); const pr = cat?.presets.find((p) => p.id === pid);
      return `<li><b>${esc(cat?.title || c)}:</b> ${esc(pr?.name || pid)}</li>`;
    }).join("");
    const ok = await dialog(`${t.name}`, `<p>Bu sınıf için önerilen parçalar uygulansın mı? Mevcut seçimler bu kategorilerde değişir.</p><ul>${names}</ul>`,
      [["Yalnız tipi seç", "type"], ["Parçaları uygula", "apply", "primary"]]);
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

// ---------------------------------------------------------------- önizleme: parça özeti
function fieldText(f, v) {
  if (v === null || v === undefined || v === "") return null;
  if (f.type === "select") return f.options.find((o) => String(o.value) === String(v))?.label ?? v;
  if (f.type === "bool") return v ? "evet" : null;
  if (f.type === "motors") return `${v.length} motor`;
  return `${v}${f.unit ? " " + f.unit : ""}`;
}

function renderPartSummary() {
  const rows = [];
  for (const cat of state.catalog.categories) {
    const items = state.form.components[cat.id] || [];
    const stepIdx = STEPS.findIndex((s) => s.cats.includes(cat.id));
    if (!items.length) {
      rows.push(`<div class="ps-row off"><div class="pc">${esc(cat.title)}</div><div class="pv">${cat.required ? '<span class="miss">EKSİK</span>' : "takılı değil"}</div>
        <button class="ghost small" data-step="${stepIdx}">Düzenle</button></div>`);
      continue;
    }
    items.forEach((v, i) => {
      const pr = cat.presets.find((p) => p.id === v._preset);
      const facts = cat.fields.filter((f) => !f.advanced && f.type !== "text" && f.type !== "port")
        .map((f) => [f.label, fieldText(f, v[f.id])]).filter(([, t]) => t !== null).slice(0, 5);
      rows.push(`<div class="ps-row"><div class="pc">${esc(cat.title)}${items.length > 1 ? ` #${i + 1}` : ""}</div>
        <div class="pv"><b>${esc(pr?.name || "Özel değerler")}</b>${pr?.verify ? ' <span class="flag soft">doğrulanmadı</span>' : ""}
          <div class="facts">${facts.map(([l, t]) => `<span>${esc(l)}: <b>${esc(t)}</b></span>`).join("")}</div></div>
        <button class="ghost small" data-step="${stepIdx}">Düzenle</button></div>`);
    });
  }
  const t = (state.catalog.drone_types || []).find((x) => x.id === state.form.options.drone_type);
  $("#part-summary").innerHTML = `<div class="ps-row"><div class="pc">Drone tipi</div><div class="pv"><b>${esc(t?.name || "Özel")}</b></div>
    <button class="ghost small" data-step="0">Düzenle</button></div>` + rows.join("");
}

async function loadParamNames() {
  const v = $("#fw-select").value || state.vehicle?.metadata_version || state.catalog.default_version;
  try {
    const names = await api(`/api/param-names/${encodeURIComponent(v)}`);
    $("#param-names").innerHTML = names.map(([n, h]) => `<option value="${esc(n)}">${esc(h)}</option>`).join("");
  } catch {}
}

// =============================================================== üretim
let genTimer = null;
function changed() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify({ build: state.build, components: state.form.components, options: state.form.options }));
  clearTimeout(genTimer);
  genTimer = setTimeout(generate, 200);
}

function payload() {
  return { name: state.build.name, components: state.form.components, options: state.form.options,
           firmware: $("#fw-select").value || null };
}

let genSeq = 0;
async function generate() {
  const my = ++genSeq;                     // eski (yavaş) yanıt yenisinin üstüne yazmasın (#22)
  let r;
  try {
    r = await api("/api/generate", { method: "POST", body: payload() });
  } catch (e) {                            // hata metni uyarı kutusunda görünsün (#9)
    r = { params: [], errors: [e.message], warnings: [], notes: [], files: [],
          alerts: [{ level: "critical", blocking: true, msg: `Parametreler üretilemedi: ${e.message}` }] };
  }
  if (my !== genSeq) return;
  state.result = r;
  renderResult();
}

function renderResult() {
  const r = state.result;
  if (!r) return;
  const changedN = r.params.filter((p) => p.status === "changed" || p.status === "missing").length;
  const rebootN = r.params.filter((p) => p.reboot).length;
  $("#summary").innerHTML = `
    <div class="stat"><div class="n">${r.params.length}</div><div class="l">parametre · ArduCopter ${esc(r.version || "")}</div></div>
    ${r.vehicle ? `<div class="stat chg"><div class="n">${changedN}</div><div class="l">araçta değişecek</div></div>` : ""}
    <div class="stat rb"><div class="n">${rebootN}</div><div class="l">reboot gerektirir</div></div>
    <div class="stat err"><div class="n">${alertsOf("critical").length}</div><div class="l">kritik</div></div>
    <div class="stat warnc"><div class="n">${alertsOf("caution").length}</div><div class="l">dikkat</div></div>`;

  renderAlerts();
  $("#messages").innerHTML =
    r.notes.map((m) => `<div class="msg note">${esc(m)}</div>`).join("") +
    (r.files || []).map((f, k) => `<div class="msg file"><b>Ek dosya:</b> <code>${esc(f.name)}</code>
      <button class="ghost small" data-file="${k}">İndir</button> <span>${esc(f.help || "")}</span>
      <details><summary>İçeriği göster</summary><pre>${esc(f.content)}</pre></details></div>`).join("");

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
      (p.reboot ? `<span class="flag rb" title="Değişiklik yeniden başlatma sonrası etkin olur">reboot</span>` : "") +
      (!p.known ? `<span class="flag miss">bu sürümde yok</span>` : "") +
      (p.status === "missing" ? `<span class="flag miss" title="Araç listesinde henüz yok; bağlı parametre açılıp reboot edilince görünür">araçta yok</span>` : "") +
      (p.override ? `<span class="flag ovr" title="Kullanıcının yazdığı özel parametre">özel</span>` : "") +
      (soft ? `<span class="flag soft" title="${esc(soft)}">belge aralığı dışı</span>` : "");
    const cls = [p.status === "changed" || p.status === "missing" ? "changed" : "", p.known ? "" : "unknown"].join(" ");
    return `<tr class="${cls}">
      <td class="name" title="${esc(p.doc)}">${esc(p.name)}${flags}<span class="t">${esc(p.title)}</span></td>
      <td class="num val">${fmt(p.value)}${p.units ? ` <span class="t" style="display:inline">${esc(p.units)}</span>` : ""}</td>
      <td class="num cur-col">${fmt(p.current)}</td>
      <td class="src">${esc(p.source)}</td>
      <td class="why">${esc(p.reason)}</td></tr>`;
  }).join("") : `<tr><td colspan="5" class="empty">${r.errors.length ? "Hataları düzeltin" : "Parametre yok"}</td></tr>`;

  updateButtons();
}

// =============================================================== araç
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
  if (v.params_loading) { pill.className = "pill busy"; pill.textContent = `Parametreler ${v.params_received}/${v.param_count || "?"}`; }
  else if (v.connected && v.armed) { pill.className = "pill armed"; pill.textContent = `ARM · ${v.firmware || ""}`; }
  else if (v.connected) { pill.className = "pill on"; pill.textContent = `Bağlı · ArduCopter ${v.firmware || "?"} · ${v.param_count} param`; }
  else if (v.link_open) { pill.className = "pill busy"; pill.textContent = "Heartbeat bekleniyor"; }
  else { pill.className = "pill off"; pill.textContent = "Bağlı değil"; }
  $("#btn-connect").textContent = v.link_open ? "Kes" : "Bağlan";
  const fwSel = $("#fw-select");
  fwSel.disabled = !!v.connected;
  if (v.connected && v.metadata_version) fwSel.value = "";
  updateButtons();
}

let lastConnected = null;
async function pollVehicle() {
  try { state.vehicle = await api("/api/vehicle"); } catch { state.vehicle = null; }
  renderVehicle();
  const key = `${state.vehicle?.connected}-${state.vehicle?.params_received}-${state.vehicle?.params_loading}`;
  if (key !== lastConnected) { lastConnected = key; if (!state.vehicle?.params_loading) generate(); }
}

async function toggleConnect() {
  const btn = $("#btn-connect");
  if (state.vehicle?.link_open) {
    try { await api("/api/vehicle/disconnect", { method: "POST" }); }
    catch (e) { dialog("Bağlantı kesilemedi", `<p>${esc(e.message)}</p>`, [["Tamam"]]); }
  } else {
    btn.disabled = true; btn.textContent = "Bağlanıyor…";
    try {
      await api("/api/vehicle/connect", { method: "POST", body: { url: $("#conn-url").value.trim() } });
      localStorage.setItem("gcs-conn-url", $("#conn-url").value.trim());
    } catch (e) { dialog("Bağlantı kurulamadı", `<p>${esc(e.message)}</p>`, [["Tamam"]]); }
    btn.disabled = false;
  }
  await pollVehicle();
}

function dialog(title, html, buttons) {
  const dlg = $("#dlg");
  $("#dlg-title").textContent = title;
  $("#dlg-content").innerHTML = html;
  const acts = $("#dlg-actions");
  acts.innerHTML = "";
  return new Promise((resolve) => {
    for (const [label, value, cls] of buttons) {
      const b = document.createElement("button");
      b.textContent = label;
      b.className = cls || "ghost";
      b.onclick = () => { dlg.close(); resolve(value); };
      acts.appendChild(b);
    }
    dlg.showModal();
  });
}

async function writeToVehicle() {
  const r = state.result;
  const todo = r.params.filter((p) => p.status !== "same");
  const reboot = todo.filter((p) => p.reboot).length;
  const crit = (r.alerts || []).filter((a) => a.level === "critical" && !a.blocking);
  if (crit.length) {
    const go = await dialog("Kritik uyarılar var", `<p>Parametreler yazılabilir ama şu sorunlar uçuşu tehlikeye atar:</p>
      ${crit.map((a) => alertHTML(a)).join("")}`, [["Geri dön", false, "primary"], ["Yine de devam", true, "ghost danger"]]);
    if (!go) return;
  }
  const ok = await dialog("Araca yazılsın mı?", `
    <p><b>${todo.length}</b> parametre yazılacak (${r.params.length - todo.length} tanesi zaten aynı).
    ${reboot ? `<br><b>${reboot}</b> tanesi yeniden başlatma gerektirir.` : ""}</p>
    <p style="color:var(--muted)">Yazmadan önce araçtaki tüm parametrelerin yedeği alınır. Araç ARM edilirse işlem durur.</p>`,
    [["Vazgeç", false], ["Yaz", true, "primary"]]);
  if (!ok) return;

  let job;
  try {
    job = await api("/api/vehicle/write", { method: "POST", body: { params: todo.map(({ name, value, bits }) => ({ name, value, bits })) } });
  } catch (e) { return dialog("Yazma başlatılamadı", `<p>${esc(e.message)}</p>`, [["Tamam"]]); }

  const dlg = $("#dlg");
  $("#dlg-title").textContent = "Parametreler yazılıyor";
  $("#dlg-actions").innerHTML = "";
  dlg.showModal();
  try {
    while (job.state === "running") {
      $("#dlg-content").innerHTML = `<p>${esc(job.phase)}… ${job.done}/${job.total}</p>
        <div class="progress"><div style="width:${job.total ? (100 * job.done) / job.total : 0}%"></div></div>`;
      await new Promise((res) => setTimeout(res, 400));
      job = await api(`/api/vehicle/jobs/${job.id}`);
    }
  } catch (e) {                            // ilerleme alınamazsa pencere asılı kalmasın (#11)
    dlg.close();
    return dialog("Yazma durumu alınamadı", `<p>${esc(e.message)}</p><p>Yazma araçta sürüyor olabilir: bağlantıyı kontrol edip parametreleri yeniden okuyun.</p>`, [["Tamam"]]);
  }
  dlg.close();

  const label = { written: "yazıldı", same: "aynı", failed: "HATA", not_on_vehicle: "araçta yok" };
  const counts = job.results.reduce((a, x) => ((a[x.status] = (a[x.status] || 0) + 1), a), {});
  const missing = counts.not_on_vehicle || 0;
  const backupName = job.backup ? job.backup.split("/").pop() : null;
  const html = job.state === "failed"
    ? `<div class="msg error">${esc(job.error)}</div>`
    : `<p>${Object.entries(counts).map(([k, n]) => `${label[k] || k}: <b>${n}</b>`).join(" · ")}</p>
       ${missing ? `<div class="msg warn">${missing} parametre araçta görünmüyor. Bunlar genelde başka bir parametre açılıp
         araç yeniden başlatılınca görünür (ör. DShot → SERVO_BLH_*). Yeniden başlatıp <b>tekrar yazın</b>.
         Yine yoksa bu kart veya firmware o özelliği desteklemiyor (ör. SITL'de BLHeli yok).</div>` : ""}
       ${job.reboot_needed ? `<div class="msg note">Değişikliklerin etkin olması için aracı yeniden başlatın.</div>` : ""}
       <div class="result-list">${job.results.filter((x) => x.status !== "same").map((x) =>
         `<div class="st-${x.status}">${esc(x.name)}: ${fmt(x.old)} → ${fmt(x.new)} (${label[x.status] || x.status})${x.error ? " — " + esc(x.error) : ""}</div>`).join("")}</div>
       ${backupName ? `<p style="color:var(--muted)">Yedek: <a href="/api/vehicle/backups/${encodeURIComponent(backupName)}" style="color:var(--accent)">${esc(backupName)}</a></p>` : ""}`;
  const buttons = job.reboot_needed && state.vehicle?.connected ? [["Kapat", false], ["Yeniden başlat", true, "primary"]] : [["Kapat", false]];
  const doReboot = await dialog(job.state === "failed" ? "Yazma başarısız" : "Yazma tamamlandı", html, buttons);
  if (doReboot) await rebootVehicle(true);
  await pollVehicle();
  generate();
}

async function rebootVehicle(skipConfirm = false) {
  if (!skipConfirm) {
    const ok = await dialog("Araç yeniden başlatılsın mı?", "<p>Bağlantı kısa süre kopar; ardından parametreler yeniden okunur.</p>",
      [["Vazgeç", false], ["Yeniden başlat", true, "primary"]]);
    if (!ok) return;
  }
  try { await api("/api/vehicle/reboot", { method: "POST" }); } catch (e) { return dialog("Hata", `<p>${esc(e.message)}</p>`, [["Tamam"]]); }
  // Önce bağlantının düşmesini (yeniden başlama), sonra heartbeat'in geri gelmesini bekle (#20)
  let dropped = false;
  for (let i = 0; i < 60; i++) {
    await new Promise((res) => setTimeout(res, 1000));
    await pollVehicle();
    if (!state.vehicle?.connected) dropped = true;
    else if (dropped || i >= 12) break;    // düşüş hiç görülmezse (çok hızlı açılış) 12 sn sonra devam
  }
  if (state.vehicle?.connected) {
    await new Promise((res) => setTimeout(res, 2000));
    try { await api("/api/vehicle/refresh", { method: "POST" }); } catch {}
  }
  await pollVehicle();
}

// =============================================================== kayıt / dışa aktarma
async function refreshBuildList() {
  const names = await api("/api/builds");
  $("#build-list").innerHTML = `<option value="">Kayıtlı yapılar…</option>` + names.map((n) => `<option>${esc(n)}</option>`).join("");
}

async function saveBuild() {
  const name = $("#build-name").value.trim();
  if (!name) return dialog("Yapı adı gerekli", "<p>Kaydetmek için üstteki kutuya bir ad yazın (ör. X500-01).</p>", [["Tamam"]]);
  state.build.name = name;
  const body = payload();
  try {
    await api(`/api/builds/${encodeURIComponent(name)}`, { method: "PUT", body });
    await refreshBuildList();
    $("#build-list").value = name;
  } catch (e) { dialog("Kaydedilemedi", `<p>${esc(e.message)}</p>`, [["Tamam"]]); }
}

async function loadBuild(name) {
  if (!name) return;
  let b;
  try { b = await api(`/api/builds/${encodeURIComponent(name)}`); }
  catch (e) { return dialog("Yüklenemedi", `<p>${esc(e.message)}</p>`, [["Tamam"]]); }
  state.build = { name: b.name, firmware: b.firmware };
  if ($("#fw-select")) $("#fw-select").value = b.firmware || "";     // seçici de güncellensin (#10)
  state.form.components = Object.fromEntries(Object.entries(b.components || {})
    .map(([k, v]) => [k, v ? (Array.isArray(v) ? v : [v]) : []]));
  state.form.options = b.options || {};
  $("#build-name").value = b.name;
  goStep(state.step); changed();
}

async function exportParam() {
  try {
    const text = await api("/api/export", { method: "POST", body: payload() });
    download((state.build.name || "gcs").replace(/[^\w.-]+/g, "_") + ".param", text);
  } catch (e) { dialog("Dışa aktarılamadı", `<p>${esc(e.message)}</p>`, [["Tamam"]]); }
}

// =============================================================== başlat
function initialBuild() {
  // catalog.starter: örnek yapı (kategori -> preset). Yoksa zorunlular için ilk preset.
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
  state.catalog = await api("/api/catalog");
  $("#fw-select").innerHTML = `<option value="">otomatik</option>` +
    state.catalog.versions.map((v) => `<option value="${v}">${v}</option>`).join("");

  state.form = new PartsForm($("#parts"), state.catalog, changed);
  const saved = loadJSON(STORAGE_KEY, null);
  if (saved?.components) {
    state.build = saved.build || state.build;
    state.form.components = saved.components;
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
  $("#btn-write").onclick = writeToVehicle;
  $("#btn-reboot").onclick = () => rebootVehicle();
  $("#btn-export").onclick = exportParam;
  $("#btn-save").onclick = saveBuild;
  $("#btn-new").onclick = () => {
    state.build = { name: "", firmware: null };
    initialBuild();
    $("#build-name").value = ""; $("#build-list").value = "";
    goStep(0); changed();
  };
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
