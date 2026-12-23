// PARAMETERS tab (counterpart of Mission Planner's "Full Parameter List"), for changing parameters by hand in the field.
// Changes are not written at once: they first go to a pending list (yellow), are reviewed old → new with
// "Write changes" and written in one go. Values loaded from a file also only become pending changes.
import { tt } from "./i18n.js";
import { $, ask, esc, fileTime, loadJSON, saveJSON } from "./util.js";

export function initParams(C) {
  const { S, api, toast } = C;
  const P = {
    list: [],                 // [{name, value, h, u, r, v}]
    byName: new Map(),
    pending: new Map(),       // name -> new value
    favs: new Set((() => { const f = loadJSON("gcs-param-favs", []); return Array.isArray(f) ? f.filter((x) => typeof x === "string") : []; })()),
    writing: false,
    group: "",
    bits: "",                 // bit mask that is shown bit by bit
    loadedKey: null,
    vehicle: null,            // connected vehicle seen last
  };
  const fmt = (v) => String(Number.isInteger(Number(v)) ? Number(v) : +Number(v).toPrecision(7));       // whole numbers exactly (bit masks, ids)
  const same = (a, b) => (Number.isInteger(a) && Number.isInteger(b) ? a === b : Math.abs(a - b) <= 1e-6 * Math.max(Math.abs(b), 1e-3));       // a file has 7 digits, as the vehicle itself
  const range = (p) => (Array.isArray(p.r) && p.r.length >= 2 ? [Number(p.r[0]), Number(p.r[1])] : null);
  const outOfRange = (p, v) => { const r = range(p); return r && (v < r[0] || v > r[1]); };
  const groupOf = (n) => n.split("_")[0].replace(/\d+$/, "") || n;

  async function load(force = false) {
    if (!S.st?.connected) { P.list = []; P.byName = new Map(); P.group = ""; render(); return; }
    try {
      P.list = await api("/api/vehicle/params");
      P.byName = new Map(P.list.map((p) => [p.name, p]));
      if (!P.list.some((p) => groupOf(p.name) === P.group)) P.group = "";       // not on this vehicle: the list would be empty
      if (S.st?.params_complete) for (const n of [...P.pending.keys()]) if (!P.byName.has(n)) P.pending.delete(n);      // not while the list is still arriving
      render();
      if (force) toast(tt("{list} parameters read", { list: P.list.length }), "ok");
    } catch (e) { toast(e.message, "err"); }
  }

  function filtered() {
    const q = $("#pv-q").value.trim().toUpperCase();
    const onlyMod = $("#pv-mod").checked, onlyFav = $("#pv-fav").checked;
    return P.list.filter((p) =>
      (!P.group || groupOf(p.name) === P.group) &&
      (!onlyMod || P.pending.has(p.name)) &&
      (!onlyFav || P.favs.has(p.name)) &&
      (!q || p.name.includes(q) || (p.h || "").toUpperCase().includes(q)));
  }

  function renderGroups() {
    const counts = new Map();
    for (const p of P.list) { const g = groupOf(p.name); counts.set(g, (counts.get(g) || 0) + 1); }
    const pend = new Set([...P.pending.keys()].map(groupOf));
    $("#pv-groups").innerHTML = `<button data-g="" class="${P.group ? "" : "on"}">${tt("All")} <span>${P.list.length}</span></button>` +
      [...counts.entries()].sort().map(([g, n]) =>
        `<button data-g="${esc(g)}" class="${P.group === g ? "on" : ""} ${pend.has(g) ? "pend" : ""}">${esc(g)} <span>${n}</span></button>`).join("");
  }

  // Bit masks: the number, the names of the bits that are set, and one box per bit on request
  const bitSet = (v, k) => (BigInt(Math.trunc(v)) >> BigInt(k)) & 1n;
  function bitsCell(p, v) {
    const keys = Object.keys(p.b).sort((a, b) => Number(a) - Number(b)), whole = Number.isInteger(v);
    const on = whole ? keys.filter((k) => bitSet(v, k)).map((k) => p.b[k]) : [];
    return `<input type="number" step="1" data-p="${esc(p.name)}" value="${esc(fmt(v))}"> <button class="ghost small" data-bits="${esc(p.name)}">${tt("Bits")}</button>
      <div class="pv-bits">${P.bits === p.name && whole ? keys.map((k) => `<label><input type="checkbox" data-bit="${esc(k)}" data-of="${esc(p.name)}" ${bitSet(v, k) ? "checked" : ""}> ${esc(k)}: ${esc(p.b[k])}</label>`).join("")
        : esc(on.length ? on.join(" + ") : tt("nothing set"))}</div>`;
  }

  function valueCell(p) {
    const v = P.pending.has(p.name) ? P.pending.get(p.name) : p.value;
    if (p.b && typeof p.b === "object" && Object.keys(p.b).length) return bitsCell(p, v);
    if (p.v && typeof p.v === "object" && Object.keys(p.v).length) {
      const keys = Object.keys(p.v).sort((a, b) => Number(a) - Number(b));
      const known = keys.some((k) => Number(k) === Number(v));
      if (known) return `<select data-p="${esc(p.name)}">` +
        keys.map((k) => `<option value="${esc(k)}" ${Number(k) === Number(v) ? "selected" : ""}>${esc(k)}: ${esc(p.v[k])}</option>`).join("") + `</select>`;
      // value not in the list (the list is only a suggestion): free number + suggestions
      const dl = `dl-${p.name}`;
      return `<input type="number" step="any" data-p="${esc(p.name)}" value="${esc(fmt(v))}" list="${esc(dl)}"><datalist id="${esc(dl)}">` +
        keys.map((k) => `<option value="${esc(k)}">${esc(p.v[k])}</option>`).join("") + `</datalist>`;
    }
    return `<input type="number" step="any" data-p="${esc(p.name)}" value="${esc(fmt(v))}">`;
  }

  function render() {
    renderGroups();
    const rows = filtered();
    const LIMIT = 500;
    const armed = !!S.st?.armed;
    $("#pv-info").innerHTML = !S.st?.connected ? tt("Vehicle not connected.")
      : !S.st?.params_complete ? (S.st.params_loading === false ? tt("The parameter list is not complete: new parameters are read as soon as nothing is being written. If nothing happens, press 'Re-read from vehicle'")
        : tt("Reading the parameter list from the vehicle… (writing is enabled when it is complete)"))
      : armed ? `<span class="warn">${tt("The vehicle is ARMED: frame/motor/sensor parameters cannot be written, others need confirmation.")}</span>`
      : tt("{n} / {total} parameters", { n: rows.length, total: P.list.length });
    $("#pv-body").innerHTML = rows.slice(0, LIMIT).map((p) => {
      const pend = P.pending.has(p.name);
      const nv = pend ? P.pending.get(p.name) : p.value;
      const r = range(p);
      const bad = outOfRange(p, nv);
      return `<tr class="${pend ? "pend" : ""} ${bad ? "bad" : ""}">
        <td class="fav"><button data-fav="${esc(p.name)}" class="${P.favs.has(p.name) ? "on" : ""}" title="${tt("Favourite")}">★</button></td>
        <td class="nm">${esc(p.name)}</td>
        <td class="val">${valueCell(p)}${pend ? `<div class="old">${tt("old")}: ${esc(fmt(p.value))}</div>` : ""}</td>
        <td class="un">${esc(p.u || "")}</td>
        <td class="rg">${r ? `${fmt(r[0])} … ${fmt(r[1])}` : ""}</td>
        <td class="ds" title="${esc(p.d || "")}">${esc(p.h || "")}${p.rb ? ` <small>${tt("· after a reboot")}</small>` : ""}${bad ? ` <b class="warn">${tt("· out of range")}</b>` : ""}</td></tr>`;
    }).join("") + (rows.length > LIMIT ? `<tr><td colspan="6" class="help">${tt("First {LIMIT} results — select a group or search.", { LIMIT })}</td></tr>` : "")
      + (!rows.length ? `<tr><td colspan="6" class="help">${P.list.length ? tt("No matching parameters.") : tt("No parameters — connect to a vehicle.")}</td></tr>` : "");
    const n = P.pending.size;
    $("#pv-write").textContent = tt("Write changes ({n})", { n });
    if (!P.writing) $("#pv-write").disabled = !n || !S.st?.connected || !S.st?.params_complete;   // no second click while writing (#24)
    $("#pv-undo").disabled = !n;
  }

  // Link lost or another vehicle: the values and the pending changes must not be used for the next one (#24)
  function followVehicle() {
    if (!S.st) return;                         // no answer from the server says nothing about the vehicle
    const vehicle = S.st.connected ? `${S.st.firmware}|${S.st.autopilot}|${S.st.replay ? "replay" : ""}` : null;
    if (P.vehicle && vehicle !== P.vehicle) {
      if (P.pending.size) toast(tt("Link lost — unwritten parameter changes were discarded"), "err");
      P.pending.clear(); P.list = []; P.byName = new Map(); P.loadedKey = null;
    }
    P.vehicle = vehicle;
  }

  function setPending(name, raw) {
    const p = P.byName.get(name); if (!p) return;
    const v = Number(raw);
    if (raw === "" || !Number.isFinite(v)) { toast(tt("{name}: enter a valid number", { name }), "err"); return render(); }
    if (same(v, p.value)) P.pending.delete(name);
    else P.pending.set(name, v);
    render();
  }

  // ---------------------------------------------------------------- events
  $("#pv-q").addEventListener("input", render);
  $("#pv-mod").addEventListener("change", render);
  $("#pv-fav").addEventListener("change", render);
  $("#pv-groups").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    P.group = b.dataset.g; render();
  });
  $("#pv-body").addEventListener("change", (e) => {
    const { p: n, bit, of } = e.target.dataset;
    if (n) setPending(n, e.target.value);
    if (of) {
      const v = BigInt(P.pending.has(of) ? P.pending.get(of) : P.byName.get(of).value), one = 1n << BigInt(bit);
      setPending(of, String(BigInt.asIntN(32, e.target.checked ? v | one : v & ~one)));
    }
  });
  $("#pv-body").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.dataset.p) e.target.blur(); });
  $("#pv-body").addEventListener("click", (e) => {
    const b = e.target.closest("[data-bits]")?.dataset.bits;
    if (b) { P.bits = P.bits === b ? "" : b; return render(); }
    const f = e.target.closest("[data-fav]")?.dataset.fav; if (!f) return;
    P.favs.has(f) ? P.favs.delete(f) : P.favs.add(f);
    saveJSON("gcs-param-favs", [...P.favs]); render();
  });
  $("#pv-undo").onclick = async () => { if (await ask(tt("Undo {size} pending changes?", { size: P.pending.size }))) { P.pending.clear(); render(); } };
  $("#pv-reload").onclick = async () => {
    if (P.pending.size && !await ask(tt("Pending changes are kept; re-read the values from the vehicle?"))) return;
    try { await api("/api/vehicle/refresh", { method: "POST" }); toast(tt("Re-reading the parameters from the vehicle…"), "ok"); P.loadedKey = null; }
    catch (e) { toast(e.message, "err"); }
  };

  $("#pv-write").onclick = async () => {
    const items = [...P.pending.entries()];
    if (!items.length) return;
    const lines = items.slice(0, 25).map(([n, v]) => `${n}: ${fmt(P.byName.get(n)?.value)} → ${fmt(v)}${outOfRange(P.byName.get(n), v) ? tt("  (OUT OF RANGE)") : ""}`);
    const more = items.length > 25 ? tt("\n… and {items} more", { items: items.length - 25 }) : "";
    if (!await ask(tt("{items} parameters will be written to the vehicle:\n\n{lines}{more}\n\nDo you confirm?", { items: items.length, lines: lines.join("\n"), more }))) return;
    const btn = $("#pv-write"); btn.disabled = true; P.writing = true;
    let ok = 0; const fail = [], warn = [];
    for (const [name, value] of items) {
      if (!P.pending.has(name)) { fail.push(`${name}: ${tt("Cancelled")}`); continue; }       // discarded meanwhile (link lost)
      btn.textContent = tt("Writing… {fail}/{items}", { fail: ok + fail.length + 1, items: items.length });
      try {
        const r = await api("/api/vehicle/param", { method: "POST", body: { name, value } });
        const p = P.byName.get(name); if (p) p.value = r.value;
        P.pending.delete(name); ok++;
        if (r.warning) warn.push(r.warning);
      } catch (e) { fail.push(`${name}: ${e.message}`); }
    }
    P.writing = false;
    render();
    if (warn.length) toast(warn.join(" · "), "err");
    if (fail.length) toast(`${tt("{ok} written, {fail} failed —", { ok, fail: fail.length })} ${fail.slice(0, 3).join(" · ")}`, "err");
    else {
      const reboot = items.some(([n]) => P.byName.get(n)?.rb);
      toast(tt("{ok} parameters written and verified on the vehicle", { ok }) + (reboot ? ` · ${tt("Some changes take effect after the autopilot is rebooted")}` : ""), "ok");
    }
  };

  // ---------------------------------------------------------------- file (.param: NAME,VALUE — Mission Planner format)
  $("#pv-save").onclick = () => {
    if (!P.list.length) return toast(tt("No parameters to save"), "err");
    const text = `# GCS parameter dump ${new Date().toISOString()} · ${S.st?.firmware || ""}\n` +
      P.list.map((p) => `${p.name},${fmt(p.value)}`).join("\n") + "\n";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = `parameters_${fileTime()}.param`; a.click();
  };
  $("#pv-file").onchange = async (e) => {
    const f = e.target.files[0]; e.target.value = ""; if (!f) return;
    if (f.size > 2_000_000) return toast(tt("The file is too large"), "err");
    let changed = 0, equal = 0, bad = 0, kept = ""; const unknown = [];
    for (const line of (await f.text()).split(/\r?\n/)) {
      const t = line.trim(); if (!t || t.startsWith("#")) continue;
      const m = t.match(/^([A-Za-z][A-Za-z0-9_]{0,15})[\s,=]+([\d.eE+-]+)(?=\s|#|$)/); if (!m) { bad++; continue; }
      const name = m[1].toUpperCase(), v = Number(m[2]);
      const p = P.byName.get(name);
      if (!Number.isFinite(v)) { bad++; continue; }
      if (!p) { unknown.push(name); continue; }
      if (name === "FORMAT_VERSION") { if (!same(v, p.value)) kept = tt(" · FORMAT_VERSION is left out: writing it would erase all parameters"); continue; }
      if (same(v, p.value)) { P.pending.delete(name); equal++; continue; }        // the file wins over an earlier edit
      P.pending.set(name, v); changed++;
    }
    $("#pv-mod").checked = changed > 0; render();
    toast(tt("File: {changed} different values added to the pending list (NOT WRITTEN yet), {same} equal", { changed, same: equal }) +
      (bad ? tt(", {bad} lines could not be read", { bad }) : "") +
      (unknown.length ? `${tt(", {unknown} not on this vehicle (", { unknown: unknown.length })}${unknown.slice(0, 4).join(", ")}…)` : "") + kept, changed ? "ok" : "err");
  };

  return {
    show() { followVehicle(); const key = `${S.st?.firmware}|${S.st?.params_complete}`; if (key !== P.loadedKey) { P.loadedKey = key; load(); } else render(); },
    /** Call with every telemetry answer, whatever screen is shown. */
    onTelemetry() {   // refresh when the parameter list completes / after reconnecting
      followVehicle();
      if (S.view !== "params") return;
      const key = `${S.st?.firmware}|${S.st?.params_complete}`;
      if (key !== P.loadedKey) { P.loadedKey = key; load(); }
    },
    pendingCount: () => P.pending.size,
  };
}
