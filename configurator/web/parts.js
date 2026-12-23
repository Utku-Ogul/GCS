// Parts form (v2): category cards, multiple instances, templates, custom parameters, custom frame
import { tt } from "./i18n.js";
import { $, askText, esc } from "./util.js";

export function visible(field, values) {
  if (!field.show_if) return true;
  return Object.entries(field.show_if).every(([k, exp]) =>
    (Array.isArray(exp) ? exp : [exp]).some((e) => String(e) === String(values[k])));
}

export function defaults(fields) {
  return Object.fromEntries(fields.map((f) => [f.id, structuredClone(f.default ?? null)]));
}

export function presetValues(cat, presetId) {
  const p = cat.presets.find((x) => x.id === presetId);
  const v = { ...defaults(cat.fields), ...(p ? structuredClone(p.values) : {}), _preset: p ? p.id : null, _overrides: "" };
  for (const f of p?.need_input || []) v[f] = null;   // no data found: do not silently use the default, let the user enter it
  return v;
}

const MINE = "gcs-my-parts";       // parts the user saved: {category: [{id, name, values}]}, only in this browser
const SHOWN = 80;                  // rows drawn at once in the part picker

function loadMine() {
  try { return JSON.parse(localStorage.getItem(MINE)) || {}; } catch { return {}; }
}

/** Every word of the query must occur in the name, vendor or values ("2207 1950", "gnb 6s 1300"). */
export function searchPresets(presets, query, vendor) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return presets.filter((p) => {
    if (vendor && p.vendor !== vendor) return false;
    const text = `${p.name} ${p.vendor || ""} ${Object.values(p.specs || {}).join(" ")} ${p.values?.hwdef || ""}`.toLowerCase();
    return words.every((w) => text.includes(w));
  });
}

/** The whole build: {category: [instance, ...]} */
export class PartsForm {
  constructor(host, catalog, onChange) {
    this.host = host;
    this.catalog = catalog;
    this.onChange = onChange;
    this.components = {};
    this.options = {};
    this.only = null;
    this.paramNames = [];
    this.open = new Set();   // "advanced" / "custom parameters" sections left open
    this.shut = new Set();   // sections open by default that the user closed
    this.pick = null;        // open part picker: {cat, i, q, vendor}
    this.derived = [];       // values the server calculated from the label fields
    const mine = loadMine();
    for (const c of catalog.categories) c.presets.unshift(...(Array.isArray(mine[c.id]) ? mine[c.id] : []).map((p) => ({ ...p, mine: true })));
    host.addEventListener("toggle", (e) => {
      const k = e.target.dataset?.key;
      if (k) e.target.open ? (this.open.add(k), this.shut.delete(k)) : (this.open.delete(k), this.shut.add(k));
    }, true);
    host.addEventListener("change", (e) => this.onInput(e, true));
    host.addEventListener("input", (e) => this.onInput(e, false));
    host.addEventListener("click", (e) => this.onClick(e));
    host.addEventListener("keydown", (e) => {
      if (!this.pick) return;
      if (e.key === "Escape") { this.closePick(); return; }
      if (e.key === "Enter" && e.target.dataset?.pickq !== undefined) {
        e.preventDefault();
        host.querySelector("[data-choose]:not([data-choose=''])")?.click();
      }
    });
  }

  cat(id) { return this.catalog.categories.find((c) => c.id === id); }

  /** A QuadPlane airframe takes the place of the copter frame. */
  get vtol() { return !!this.components.vtol_frame?.length; }

  fcPorts() {
    const fc = this.components.flight_controller?.[0];
    return (fc?.ports || "").split(/[,;]/).map((p) => p.split("=")[0].trim().toUpperCase()).filter(Boolean);
  }

  // ---------------------------------------------------------------- render
  render() {
    const scroll = this.host.scrollTop;
    const focus = document.activeElement?.id;
    const only = this.only;   // wizard step: only these categories (null = all)
    this.host.innerHTML = this.catalog.categories.filter((c) => (!only || only.includes(c.id)) && !(c.id === "frame" && this.vtol)).map((c) => this.cardHTML(c)).join("") +
      (!only || only.includes("__options") ? this.optionsHTML() : "");
    this.host.scrollTop = scroll;
    if (focus && document.getElementById(focus)) document.getElementById(focus).focus();
    for (const svg of this.host.querySelectorAll("svg[data-motors]")) this.drawMotors(svg);
    this.showDerived();
  }

  /** Values calculated on the server from the label fields: shown at the field they fill. */
  setDerived(list) {
    this.derived = list || [];
    this.showDerived();
  }

  showDerived() {
    for (const el of this.host.querySelectorAll(".derived")) {
      const box = el.closest(".field");
      if (el.missing) { box.classList.add("missing"); box.append(el.missing); }     // calculated no longer: required again
      el.remove();
    }
    for (const d of this.derived) {
      const input = document.getElementById(`f-${d.cat}-${d.i}-${d.field}`);
      const box = input?.closest(".field");
      if (!box) continue;
      const f = this.cat(d.cat).fields.find((x) => x.id === d.field);
      const opt = f.options?.find((o) => String(o.value) === String(d.value));
      const note = document.createElement("span");
      note.missing = box.querySelector(".need");
      note.missing?.remove();
      box.classList.remove("missing");
      note.className = "derived";
      note.textContent = `${tt("Calculated:")} ${opt ? opt.label : d.value}${f.unit ? ` ${f.unit}` : ""} — ${d.how}`;
      box.append(note);
    }
  }

  // ---------------------------------------------------------------- part picker
  pickerHTML(cat, i, preset) {
    const open = this.pick?.cat === cat.id && this.pick.i === i;
    const button = `<div class="preset-row"><button type="button" class="pick-btn" data-pick="${cat.id}" data-i="${i}" aria-expanded="${open}">
      <span>${preset ? `${esc(preset.name)}${preset.verify ? " ⚠" : ""}` : tt("No-name part / own values")}</span>
      <span class="count">${tt("Search {n} parts", { n: cat.presets.length })} ▾</span></button></div>`;
    if (!open) return button;
    const vendors = [...new Set(cat.presets.map((p) => p.vendor).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    return `${button}<div class="picker">
      <div class="pick-tools"><input type="search" id="pick-q" data-pickq placeholder="${tt("Name, size, KV, cells…")}" value="${esc(this.pick.q)}" autocomplete="off" spellcheck="false">
        <select data-pickv aria-label="${tt("Manufacturer")}"><option value="">${tt("All manufacturers")}</option>${vendors.map((v) =>
          `<option ${v === this.pick.vendor ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>
      <div class="pick-list">${this.pickListHTML(cat, preset)}</div></div>`;
  }

  pickListHTML(cat, preset) {
    const found = searchPresets(cat.presets, this.pick.q, this.pick.vendor);
    const row = (p) => `<button type="button" class="pick-item${p.id === preset?.id ? " on" : ""}" data-choose="${esc(p.id)}">
      <span>${esc(p.name)}${p.verify ? " ⚠" : ""}</span><span class="count">${p.mine ? tt("my part") : p.extended || p.verify ? "" : tt("checked")}</span></button>`;
    return `<button type="button" class="pick-item own" data-choose="">${tt("No-name part / own values")}</button>
      ${found.slice(0, SHOWN).map(row).join("")}
      <p class="help">${found.length > SHOWN ? tt("{n} more — type more of the name", { n: found.length - SHOWN })
        : found.length ? "" : tt("Nothing found. Choose \"No-name part\" and enter what is on the label.")}</p>`;
  }

  closePick() {
    const p = this.pick;
    this.pick = null;
    this.render();
    if (p) this.host.querySelector(`[data-pick="${p.cat}"][data-i="${p.i}"]`)?.focus();
  }

  choose(id) {
    const { cat: catId, i } = this.pick;
    const cat = this.cat(catId);
    const old = this.components[catId][i];
    this.components[catId][i] = { ...presetValues(cat, id || null), _overrides: old?._overrides || "" };
    this.pick = null;
    this.open.delete(`lbl:${catId}:${i}`);
    this.shut.delete(`lbl:${catId}:${i}`);
    if (catId === "flight_controller") this.fixPorts();
    this.commit(true);
  }

  async saveMine(catId, i) {
    const cat = this.cat(catId);
    const name = (await askText(tt("Name of this part")))?.trim();
    if (!name) return;
    const { _preset, _overrides, ...values } = structuredClone(this.components[catId][i]);
    const part = { id: `my_${Date.now().toString(36)}`, name: name.slice(0, 80), values };
    const mine = loadMine();
    mine[catId] = [...(Array.isArray(mine[catId]) ? mine[catId] : []), part];
    try { localStorage.setItem(MINE, JSON.stringify(mine)); } catch { return; }
    cat.presets.unshift({ ...part, mine: true });
    this.components[catId][i]._preset = part.id;
    return true;
  }

  forgetMine(catId, i) {
    const cat = this.cat(catId), id = this.components[catId][i]._preset;
    const mine = loadMine();
    mine[catId] = (mine[catId] || []).filter((p) => p.id !== id);
    try { localStorage.setItem(MINE, JSON.stringify(mine)); } catch { return; }
    cat.presets = cat.presets.filter((p) => p.id !== id);
    for (const inst of this.components[catId]) if (inst._preset === id) inst._preset = null;     // the values stay
  }

  /** Fields for what is printed on the part; the server calculates the real fields from them. */
  labelHTML(cat, i, values, preset) {
    const fields = cat.fields.filter((f) => f.helper && visible(f, values));
    if (!fields.length) return "";
    const key = `lbl:${cat.id}:${i}`;
    const filled = fields.some((f) => values[f.id] !== null && values[f.id] !== undefined && values[f.id] !== "");
    const open = this.open.has(key) || ((!preset || filled) && !this.shut.has(key));
    return `<details class="adv label" data-key="${key}" ${open ? "open" : ""}>
      <summary>${tt("Calculate from the label or a measurement")}</summary>
      <p class="help">${tt("Fill in only what you know. The fields above are calculated from it; a value you typed there yourself is kept.")}</p>
      <div class="fields">${fields.map((f) => this.fieldHTML(cat.id, i, f, values, false)).join("")}</div></details>`;
  }

  cardHTML(cat) {
    const items = this.components[cat.id] || [];
    const on = cat.required || items.length > 0;
    const head = `<div class="card-head">
        <h4>${esc(cat.title)}${cat.max_instances > 1 && items.length > 1 ? ` <span class="count">×${items.length}</span>` : ""}</h4>
        ${cat.required ? `<span class="badge req">${tt("required")}</span>`
          : `<label class="switch" title="${tt("Fitted?")}"><input type="checkbox" data-toggle="${cat.id}" ${on ? "checked" : ""}><span></span></label>`}
      </div>`;
    if (!on) return `<div class="card disabled" data-cat="${cat.id}">${head}</div>`;
    const body = items.map((v, i) => this.instanceHTML(cat, v, i, items.length)).join("");
    const add = items.length < cat.max_instances
      ? `<button class="ghost small add" data-add="${cat.id}">+ ${esc(tt("Add {part}", { part: cat.title.split(" (")[0].split(" /")[0] }))}</button>` : "";
    return `<div class="card" data-cat="${cat.id}">${head}<div class="card-body">${body}${add}</div></div>`;
  }

  instanceHTML(cat, values, i, total) {
    const preset = cat.presets.find((p) => p.id === values._preset);
    const need = new Set(preset?.need_input || []);
    const fields = cat.fields.filter((f) => visible(f, values) && !f.advanced && !f.helper);
    const adv = cat.fields.filter((f) => visible(f, values) && f.advanced);
    const advSet = adv.filter((f) => values[f.id] !== null && values[f.id] !== undefined && values[f.id] !== "").length;
    const advKey = `adv:${cat.id}:${i}`;
    return `<div class="instance" data-i="${i}">
      ${total > 1 || !cat.required ? `<div class="inst-head"><span>${total > 1 ? `#${i + 1}` : ""}</span>
        <button class="ghost small danger" data-remove="${cat.id}" data-i="${i}" title="${tt("Remove this part")}">${tt("Remove")}</button></div>` : ""}
      ${this.pickerHTML(cat, i, preset)}
      ${preset ? this.presetInfoHTML(preset) : ""}
      <div class="fields">${fields.map((f) => this.fieldHTML(cat.id, i, f, values, need.has(f.id))).join("")}</div>
      ${this.labelHTML(cat, i, values, preset)}
      ${adv.length ? `<details class="adv" data-key="${advKey}" ${this.open.has(advKey) ? "open" : ""}>
        <summary>${tt("Advanced settings")} <span class="count">${tt("{n} fields", { n: adv.length })}${advSet ? ` · ${tt("{n} filled in", { n: advSet })}` : ""}</span></summary>
        <p class="help">${tt("Fields left empty are not written to the vehicle; the current value on the vehicle is kept.")}</p>
        <div class="fields">${adv.map((f) => this.fieldHTML(cat.id, i, f, values, need.has(f.id))).join("")}</div></details>` : ""}
      ${this.overridesHTML(cat.id, i, values._overrides || "")}
      <div class="mine-row">${preset?.mine ? `<button type="button" class="ghost small danger" data-forget="${cat.id}" data-i="${i}">${tt("Delete from my parts")}</button>`
        : `<button type="button" class="ghost small" data-save="${cat.id}" data-i="${i}">${tt("Save as my part")}</button>`}</div>
    </div>`;
  }

  presetInfoHTML(p) {
    const specs = Object.entries(p.specs || {}).map(([k, v]) => `<span class="spec"><b>${esc(k)}</b> ${esc(v)}</span>`).join("");
    const src = (p.sources || []).filter(Boolean).map((u, k) =>
      /^https?:/.test(u) ? `<a href="${esc(u)}" target="_blank" rel="noopener">${tt("source {n}", { n: k + 1 })}</a>` : `<span>${esc(u)}</span>`).join(" · ");
    if (!specs && !p.notes && !src && !p.verify && !(p.need_input || []).length) return "";
    return `<details class="pinfo" ${p.verify || (p.need_input || []).length ? "open" : ""}>
      <summary>${esc(p.vendor || "")} ${esc(p.name)} ${p.verify ? `<span class="flag soft">${tt("please verify")}</span>` : ""}
        ${(p.need_input || []).length ? `<span class="flag miss">${tt("{need_input} values missing", { need_input: p.need_input.length })}</span>` : ""}</summary>
      ${specs ? `<div class="specs">${specs}</div>` : ""}
      ${p.notes ? `<p class="pnote">${esc(p.notes)}</p>` : ""}
      ${src ? `<p class="psrc">${src}</p>` : ""}
    </details>`;
  }

  fieldHTML(catId, i, f, values, needInput) {
    const id = `f-${catId}-${i}-${f.id}`;
    const v = values[f.id];
    const data = `data-cat="${catId}" data-i="${i}" data-field="${f.id}"`;
    const missing = (needInput || f.required) && (v === null || v === undefined || v === "");
    const cls = `field${missing ? " missing" : ""}${["portmap", "motors", "bitmask"].includes(f.type) ? " wide" : ""}`;
    const hint = missing ? `<span class="need">${needInput ? tt("No data found for this part — please enter it") : tt("Required")}</span>` : "";
    const pname = f.param ? f.param.replace("{n}", i + 1).replace("{b}", i ? String(i + 1) : "").replace("{s}", "n") : "";
    const lbl = `<label for="${id}">${esc(f.label)}${pname ? ` <code>${esc(pname)}</code>` : ""}</label>`;

    if (f.type === "bool") {
      return `<div class="field bool"><label class="switch"><input type="checkbox" id="${id}" ${data} ${v ? "checked" : ""}><span></span></label>
        <label for="${id}">${esc(f.label)}</label></div>`;
    }
    if (f.type === "bitmask") {
      const val = v === null || v === undefined ? null : Number(v);
      const boxes = f.bits.map((b) => `<label class="bit"><input type="checkbox" ${data} data-bit="${b.bit}"
          ${val !== null && val & (1 << b.bit) ? "checked" : ""}> ${esc(b.label)}</label>`).join("");
      return `<div class="${cls}">${lbl}<div class="bits">${boxes}</div>
        <span class="help">${val === null ? tt("None selected → the default is kept") : tt("Value: {val}", { val })}</span></div>`;
    }
    if (f.type === "motors") return `<div class="${cls}">${lbl}${this.motorsHTML(catId, i, v || [])}
      ${f.help ? `<span class="help">${esc(f.help)}</span>` : ""}</div>`;

    let input;
    if (f.type === "select") {
      const opts = (f.default === null ? [`<option value="" ${v === null ? "selected" : ""}>${tt("— default —")}</option>`] : [])
        .concat(f.options.map((o) => `<option value="${esc(o.value)}" ${v !== null && v !== undefined && String(o.value) === String(v) ? "selected" : ""}>${esc(o.label)}</option>`));
      input = `<select id="${id}" ${data}>${opts.join("")}</select>`;
    } else if (f.type === "port") {
      const ports = this.fcPorts();
      const list = !v || ports.includes(String(v).toUpperCase()) ? ports : [...ports, v];
      input = `<select id="${id}" ${data}>${v ? "" : `<option value="" selected>${tt("— select port —")}</option>`}${list.map((p) =>
        `<option ${String(p).toUpperCase() === String(v ?? "").toUpperCase() ? "selected" : ""}>${esc(p)}</option>`).join("")}</select>`;
    } else if (f.type === "number") {
      input = `<span class="unit-wrap"><input type="number" id="${id}" ${data} value="${esc(v ?? "")}" placeholder="${f.default === null ? "—" : ""}"
        ${f.min !== undefined ? `min="${f.min}"` : ""} ${f.max !== undefined ? `max="${f.max}"` : ""} step="${f.step ?? "any"}">
        ${f.unit ? `<span class="unit">${esc(f.unit)}</span>` : ""}</span>`;
    } else {
      input = `<input id="${id}" ${data} value="${esc(v ?? "")}" spellcheck="false">`;
    }
    return `<div class="${cls}">${lbl}${input}${hint}${f.help ? `<span class="help">${esc(f.help)}</span>` : ""}</div>`;
  }

  // ---------------------------------------------------------------- custom frame
  motorsHTML(catId, i, motors) {
    const rows = motors.map((m, k) => `<tr>
      <td>M${k + 1}</td>
      <td><input type="number" step="1" value="${esc(m.angle)}" data-motor="${k}" data-mf="angle" data-cat="${catId}" data-i="${i}"></td>
      <td><input type="number" step="0.05" min="0.05" value="${esc(m.dist ?? 1)}" data-motor="${k}" data-mf="dist" data-cat="${catId}" data-i="${i}"></td>
      <td><select data-motor="${k}" data-mf="dir" data-cat="${catId}" data-i="${i}">
        <option value="ccw" ${m.dir === "ccw" ? "selected" : ""}>CCW ↺</option><option value="cw" ${m.dir === "cw" ? "selected" : ""}>CW ↻</option></select></td>
      <td><input type="number" step="0.05" min="0" max="1" value="${esc(m.throttle ?? 1)}" data-motor="${k}" data-mf="throttle" data-cat="${catId}" data-i="${i}"></td>
      <td><button class="ghost small danger" data-motor-del="${k}" data-cat="${catId}" data-i="${i}">×</button></td></tr>`).join("");
    return `<div class="motors">
      <svg data-motors="${catId}:${i}" viewBox="-130 -130 260 260"></svg>
      <div><table class="mtable"><thead><tr><th>#</th><th>${tt("Angle°")}</th><th>${tt("Distance")}</th><th>${tt("Direction")}</th><th>${tt("Throttle ×")}</th><th></th></tr></thead>
        <tbody>${rows}</tbody></table>
        <div class="mtools">
          <button class="ghost small" data-motor-add="${catId}" data-i="${i}">${tt("+ Motor")}</button>
          <span>${tt("Even layout:")}</span>
          ${[3, 4, 6, 8].map((n) => `<button class="ghost small" data-motor-fill="${n}" data-cat="${catId}" data-i="${i}">${n}</button>`).join("")}
        </div></div></div>`;
  }

  drawMotors(svg) {
    const [cat, i] = svg.dataset.motors.split(":");
    const motors = this.components[cat]?.[+i]?.motors || [];
    const maxd = Math.max(1, ...motors.map((m) => m.dist || 1));
    let s = `<circle r="18" class="body"/><path d="M0,-34 L8,-20 L-8,-20Z" class="nose"/>`;
    motors.forEach((m, k) => {
      const a = (m.angle * Math.PI) / 180, r = (95 * (m.dist || 1)) / maxd;
      const x = Math.sin(a) * r, y = -Math.cos(a) * r;
      s += `<line x1="0" y1="0" x2="${x}" y2="${y}" class="arm"/>
        <circle cx="${x}" cy="${y}" r="17" class="prop ${m.dir}"/>
        <text x="${x}" y="${y + 4}" text-anchor="middle">${k + 1}</text>
        <text x="${x}" y="${y - 21}" text-anchor="middle" class="dir">${m.dir === "cw" ? "↻" : "↺"}</text>`;
    });
    svg.innerHTML = s;
  }

  // ---------------------------------------------------------------- custom parameters
  overridesHTML(catId, i, text) {
    const rows = text.split("\n").filter((l) => l.trim()).map((l) => l.split("="));
    const rowHTML = (name = "", val = "", k) => `<div class="ovr-row">
      <input list="param-names" placeholder="${tt("PARAMETER_NAME")}" value="${esc(name.trim())}" data-ovr="${k}" data-of="name" data-cat="${catId}" data-i="${i}" spellcheck="false">
      <input type="number" step="any" placeholder="${tt("value")}" value="${esc((val || "").trim())}" data-ovr="${k}" data-of="value" data-cat="${catId}" data-i="${i}">
      <button class="ghost small danger" data-ovr-del="${k}" data-cat="${catId}" data-i="${i}">×</button></div>`;
    const key = `ovr:${catId}:${i}`;
    return `<details class="ovr" data-key="${key}" ${rows.length || this.open.has(key) ? "open" : ""}>
      <summary>${tt("Custom parameters")}${rows.length ? ` (${rows.length})` : ""}</summary>
      <p class="help">${tt("Extra settings specific to this part. A value written here overrides the generated one.")}</p>
      ${rows.map(([n, v], k) => rowHTML(n, v, k)).join("")}
      <button class="ghost small" data-ovr-add="${catId}" data-i="${i}">${tt("+ Parameter")}</button>
    </details>`;
  }

  optionsHTML() {
    const opts = this.catalog.options;
    const values = { ...defaults(opts), ...this.options };
    return `<div class="card" data-cat="__options"><div class="card-head"><h4>${tt("General options")}</h4></div>
      <div class="card-body"><div class="fields">${opts.filter((f) => visible(f, values))
        .map((f) => this.fieldHTML("__options", 0, f, values, false)).join("")}</div></div></div>`;
  }

  // ---------------------------------------------------------------- events
  inst(el) { return this.components[el.dataset.cat][+el.dataset.i]; }

  onClick(e) {
    const t = e.target.closest("button");
    if (!t) return;
    const d = t.dataset;
    if (d.pick) {
      e.preventDefault();
      if (this.pick?.cat === d.pick && this.pick.i === +d.i) return this.closePick();
      this.pick = { cat: d.pick, i: +d.i, q: "", vendor: "" };
      this.render();
      $("#pick-q").focus();
      return;
    }
    if (d.choose !== undefined) { e.preventDefault(); return this.choose(d.choose); }
    if (d.save) { e.preventDefault(); return this.saveMine(d.save, +d.i).then((saved) => { if (saved) { this.render(); this.onChange(); } }); }
    if (d.forget) this.forgetMine(d.forget, +d.i);
    else if (d.add) {
      const cat = this.cat(d.add);
      (this.components[cat.id] ||= []).push(presetValues(cat, null));
    } else if (d.remove) {
      this.components[d.remove].splice(+d.i, 1);
      this.pick = null;
    } else if (d.motorAdd) {
      const inst = this.components[d.motorAdd][+d.i];
      (inst.motors ||= []).push({ angle: 0, dist: 1, dir: inst.motors.length % 2 ? "cw" : "ccw", throttle: 1 });
    } else if (d.motorDel !== undefined) {
      this.inst(t).motors.splice(+d.motorDel, 1);
    } else if (d.motorFill) {
      const n = +d.motorFill;
      // X layout: first motor front right, clockwise order, alternating directions
      this.inst(t).motors = Array.from({ length: n }, (_, k) => ({
        angle: Math.round((360 / n) * k + (n === 3 ? 0 : 180 / n)), dist: 1, dir: k % 2 ? "cw" : "ccw", throttle: 1 }));
    } else if (d.ovrAdd) {
      const inst = this.components[d.ovrAdd][+d.i];
      inst._overrides = (inst._overrides || "").trim() + "\n=";
    } else if (d.ovrDel !== undefined) {
      const inst = this.inst(t);
      const rows = (inst._overrides || "").split("\n").filter((l) => l.trim());
      rows.splice(+d.ovrDel, 1);
      inst._overrides = rows.join("\n");
    } else return;
    e.preventDefault();
    this.render();
    this.onChange();
  }

  onInput(e, committed) {
    const el = e.target;
    const d = el.dataset;
    if (d.toggle) {
      if (!committed) return;
      const cat = this.cat(d.toggle);
      this.pick = null;
      this.components[cat.id] = el.checked ? [presetValues(cat, cat.presets[0]?.id)] : [];
      return this.commit(true);
    }
    if (d.pickq !== undefined || d.pickv !== undefined) {
      if (d.pickq !== undefined) this.pick.q = el.value; else this.pick.vendor = el.value;
      const cat = this.cat(this.pick.cat);
      const id = this.components[cat.id][this.pick.i]._preset;
      this.host.querySelector(".pick-list").innerHTML = this.pickListHTML(cat, cat.presets.find((p) => p.id === id));
      return;
    }
    if (d.motor !== undefined) {
      const m = this.inst(el).motors[+d.motor];
      m[d.mf] = d.mf === "dir" ? el.value : Number(el.value);
      if (committed) return this.commit(true);
      for (const svg of this.host.querySelectorAll("svg[data-motors]")) this.drawMotors(svg);
      return this.onChange();
    }
    if (d.ovr !== undefined) {
      const inst = this.inst(el);
      const rows = (inst._overrides || "").split("\n").filter((l) => l.trim()).map((l) => l.split("="));
      const k = +d.ovr;
      rows[k] = rows[k] || ["", ""];
      rows[k][d.of === "name" ? 0 : 1] = d.of === "name" ? el.value.toUpperCase() : el.value;
      inst._overrides = rows.map(([n, v]) => `${n || ""}=${v || ""}`).join("\n");
      return this.onChange();
    }
    const { cat, field } = d;
    if (!cat || !field) return;
    let target, f;
    if (cat === "__options") {
      target = this.options;
      f = this.catalog.options.find((x) => x.id === field);
    } else {
      target = this.inst(el);
      f = this.cat(cat).fields.find((x) => x.id === field);
    }
    if (f.type === "bitmask") {
      const boxes = el.closest(".bits").querySelectorAll("input[data-bit]");
      const val = [...boxes].reduce((a, b) => a | (b.checked ? 1 << +b.dataset.bit : 0), 0);
      target[field] = val || null;
    } else if (el.type === "checkbox") target[field] = el.checked;
    else if (el.type === "number") target[field] = el.value === "" ? null : Number(el.value);
    else target[field] = el.value === "" ? null : el.value;
    if (cat !== "__options" && field !== "_overrides") target._preset = target._preset && committed ? target._preset : target._preset;
    // Conditional fields may change when a selection/switch changes -> redraw
    if (committed && field === "ports") this.fixPorts();
    const rerender = committed && (el.tagName === "SELECT" || el.type === "checkbox" || field === "ports");
    this.commit(rerender);
  }

  /** When the flight controller changes, clear port selections that no longer exist (the user picks again). */
  fixPorts() {
    const ports = new Set(this.fcPorts());
    const fixed = [];
    for (const cat of this.catalog.categories) {
      const portFields = cat.fields.filter((f) => f.type === "port");
      for (const [i, inst] of (this.components[cat.id] || []).entries()) {
        for (const f of portFields) {
          const v = inst[f.id];
          if (v && !ports.has(String(v).toUpperCase())) { inst[f.id] = null; fixed.push(`${cat.title.split(" (")[0]}${i ? ` #${i + 1}` : ""}`); }
        }
      }
    }
    return fixed;
  }

  commit(rerender) {
    if (rerender) this.render();
    this.onChange();
  }
}
