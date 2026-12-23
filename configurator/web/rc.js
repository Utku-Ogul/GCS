// RADIO tab (Mission Planner "Radio Calibration" + "Flight Modes" + RC options + radio failsafe).
// Every section shows the changes first (old → new) and writes them as parameters once confirmed. Only while DISARMED.
import { tt } from "./i18n.js";
import { $, ask, esc, patch } from "./util.js";

const N = 16;
// ArduCopter flight mode channel PWM thresholds → 6 positions
const slotOf = (pwm) => (pwm <= 1230 ? 1 : pwm <= 1360 ? 2 : pwm <= 1490 ? 3 : pwm <= 1620 ? 4 : pwm <= 1749 ? 5 : 6);
// ArduPilot ignores other pulses (RC_MIN_LIMIT_PWM, RC_MAX_LIMIT_PWM)
const valid = (pwm) => pwm > 800 && pwm < 2200;

export function initRc(C) {
  const { S, api, toast } = C;
  const R = { params: new Map(), meta: new Map(), cal: null, loadedKey: null };
  const pv = (n) => R.params.get(n);
  const rc = (ch) => { const v = Number(S.status?.[`RC_CHANNELS.chan${ch}_raw`]) || 0; return v === 65535 ? 0 : v; };      // 65535: channel not used
  const vehicle = () => `${!!S.st?.connected}|${S.st?.firmware}|${S.st?.params_complete}`;
  const modeCh = () => pv("FLTMODE_CH") ?? 5;          // 0: no channel switches the mode

  async function load() {
    try {
      const list = await api("/api/vehicle/params");
      R.params = new Map(list.map((p) => [p.name, p.value]));
      R.meta = new Map(list.map((p) => [p.name, p]));
      renderStatic();
    } catch (e) { toast(e.message, "err"); }
  }

  // ---------------------------------------------------------------- bulk write (confirmed)
  /** true if nothing is left to write */
  async function writeAll(changes, title) {
    const at = vehicle();
    const list = Object.entries(changes).filter(([n, v]) => R.params.has(n) && Number.isFinite(v) && v !== pv(n));
    if (!list.length) { toast(tt("No changes"), "ok"); return true; }
    if (S.st?.armed) return void toast(tt("Radio settings can only be written while DISARMED"), "err");
    const fmt = (v) => String(+Number(v).toPrecision(7));
    if (!await ask(`${tt("{title}: {list} parameters will be written\n\n", { title, list: list.length })}${list.map(([n, v]) => `${n}: ${fmt(pv(n))} → ${fmt(v)}`).join("\n")}${tt("\n\nDo you confirm?")}`)) return;
    if (vehicle() !== at) return void toast(tt("The connection was closed or changed meanwhile, stopped"), "err");
    let ok = 0; const fail = [];
    for (const [name, value] of list) {
      try { const r = await api("/api/vehicle/param", { method: "POST", body: { name, value } }); R.params.set(name, r.value); ok++; }
      catch (e) { fail.push(`${name}: ${e.message}`); }
    }
    renderStatic();
    toast(fail.length ? tt("{ok} written, {fail} failed: {fail2}", { ok, fail: fail.length, fail2: fail[0] }) : tt("{ok} parameters written", { ok }), fail.length ? "err" : "ok");
    return !fail.length;
  }

  // Loss of the radio: a copter has one action, a plane one for a short and one for a long loss
  const fsNames = () => {
    if (R.params.has("FS_THR_ENABLE")) return { on: "FS_THR_ENABLE", value: "FS_THR_VALUE", lo: 910, hi: 1100, more: [] };
    if (!R.params.has("THR_FAILSAFE")) return null;
    return { on: "THR_FAILSAFE", value: "THR_FS_VALUE", lo: 900, hi: 2200,
      more: [["FS_SHORT_ACTN", tt("Short loss")], ["FS_LONG_ACTN", tt("Long loss")], ["FS_LONG_TIMEOUT", tt("Long after (s)")]].filter(([n]) => R.params.has(n)) };
  };
  /** The threshold lies within what the throttle stick can give (or less than 10 from it). ArduPlane counts from above if the channel is reversed. */
  const fsTooClose = (f, v) => {
    const ch = pv("RCMAP_THROTTLE") || 3;
    return f.on === "THR_FAILSAFE" && pv(`RC${ch}_REVERSED`) ? v <= (pv(`RC${ch}_MAX`) ?? 2000) + 10 : v >= (pv(`RC${ch}_MIN`) ?? 1000) - 10;
  };

  // ---------------------------------------------------------------- static sections (depend on parameters)
  const roleOf = () => {
    const m = {};
    for (const [k, l] of [["RCMAP_ROLL", tt("Roll")], ["RCMAP_PITCH", tt("Pitch")], ["RCMAP_THROTTLE", tt("Throttle")], ["RCMAP_YAW", tt("Yaw")]]) if (pv(k)) m[pv(k)] = l;
    if (modeCh()) m[modeCh()] ||= tt("Mode");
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
    $("#rc-info").innerHTML = !S.st?.connected ? tt("Vehicle not connected.")
      : S.st?.armed ? `<span class="warn">${tt("The vehicle is ARMED — radio settings can only be changed on the ground (DISARMED).")}</span>`
      : tt("Turn the radio on; the bars should move as you move the sticks.");
    // flight modes
    const fch = modeCh();
    $("#rc-modes").innerHTML = !connected ? "" : `<div class="help">${fch ? `${tt("Mode switch channel:")} <b>CH${fch}</b> ${tt("(FLTMODE_CH). The active position lights up green.")}` : tt("No channel switches the flight mode (FLTMODE_CH = 0).")}</div>` +
      [1, 2, 3, 4, 5, 6].map((i) => `<div class="rc-mode" data-slot="${i}"><span>${tt("Position {i}", { i })}</span>${optSelect(`FLTMODE${i}`, pv(`FLTMODE${i}`))}</div>`).join("") +
      `<button class="primary small" data-w="modes">${tt("Write modes")}</button>`;
    // channel options
    const roles = roleOf();
    $("#rc-opts").innerHTML = !connected ? "" : `<table class="rc-opt-table"><thead><tr><th>${tt("Channel")}</th><th>${tt("Function / option (RCn_OPTION)")}</th><th>${tt("Reversed")}</th></tr></thead><tbody>` +
      Array.from({ length: N }, (_, k) => k + 1).filter((ch) => R.params.has(`RC${ch}_OPTION`)).map((ch) =>
        `<tr><td>CH${ch}${roles[ch] ? ` <span class="role">${roles[ch]}</span>` : ""}</td>
          <td>${roles[ch] ? `<span class="help">${roles[ch] === tt("Mode") ? tt("Flight mode switch (FLTMODE_CH)") : tt("{ch} channel (RCMAP)", { ch: roles[ch] })}</span>` : optSelect(`RC${ch}_OPTION`, pv(`RC${ch}_OPTION`))}</td>
          <td><input type="checkbox" data-rev="${ch}" ${pv(`RC${ch}_REVERSED`) ? "checked" : ""}></td></tr>`).join("") +
      `</tbody></table><button class="primary small" data-w="opts">${tt("Write options")}</button>`;
    // failsafe
    const f = fsNames();
    $("#rc-fs").innerHTML = !connected || !f ? "" : `
      <label class="row">${tt("On radio loss ({name}) {pv}", { name: f.on, pv: optSelect(f.on, pv(f.on)) })}</label>
      <label class="row">${tt("Threshold PWM ({name})", { name: f.value })} <input type="number" data-k="${f.value}" value="${esc(pv(f.value))}" min="${f.lo}" max="${f.hi}"></label>
      ${f.more.map(([n, label]) => `<label class="row">${label} (${n}) ${optSelect(n, pv(n))}</label>`).join("")}
      <div class="help" id="rc-fs-hint"></div>
      <button class="primary small" data-w="fs">${tt("Write failsafe")}</button>`;
    renderCalTable();
  }

  // ---------------------------------------------------------------- live bars + calibration
  function renderBars() {
    const roles = roleOf();
    const nCh = Math.max(8, Number(S.status?.["RC_CHANNELS.chancount"]) || 8);
    patch($("#rc-bars"), Array.from({ length: Math.min(nCh, N) }, (_, k) => k + 1).map((ch) => {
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
    }).join(""));
    if (R.cal) for (let ch = 1; ch <= N; ch++) {
      const v = rc(ch); if (v < 800 || v > 2200) continue;
      const c = (R.cal[ch] ||= { min: v, max: v });
      c.min = Math.min(c.min, v); c.max = Math.max(c.max, v);
    }
    // active mode position
    const fch = modeCh(), slot = fch && valid(rc(fch)) ? slotOf(rc(fch)) : 0;
    for (const el of document.querySelectorAll(".rc-mode")) el.classList.toggle("on", Number(el.dataset.slot) === slot);
    const h = $("#rc-fs-hint");
    if (h) {
      const f = fsNames(), thrCh = pv("RCMAP_THROTTLE") || 3, fsv = Number($(`#rc-fs [data-k="${f?.value}"]`)?.value), thrMin = pv(`RC${thrCh}_MIN`);
      h.innerHTML = `${tt("Current throttle PWM:")} <b>${rc(thrCh) || "—"}</b> · RC${thrCh}_MIN: ${thrMin ?? "—"}` +
        (fsv && thrMin && fsTooClose(f, fsv) ? ` · <span class="warn">${tt("The threshold must be at least 10 below the throttle MIN (otherwise the failsafe triggers in normal flight)")}</span>` : "");
    }
  }

  function renderCalTable() {
    const box = $("#rc-cal-result");
    if (!R.calDone) { box.innerHTML = ""; return; }
    const rows = Object.entries(R.calDone);
    box.innerHTML = `<table class="rc-opt-table"><thead><tr><th>${tt("Channel")}</th><th>MIN</th><th>TRIM</th><th>MAX</th></tr></thead><tbody>` +
      rows.map(([ch, c]) => `<tr><td>CH${ch}</td><td>${pv(`RC${ch}_MIN`)} → <b>${c.min}</b></td><td>${pv(`RC${ch}_TRIM`)} → <b>${c.trim}</b></td><td>${pv(`RC${ch}_MAX`)} → <b>${c.max}</b></td></tr>`).join("") +
      `</tbody></table><div class="act-row"><button class="primary small" data-w="cal">${tt("Write calibration")}</button><button class="ghost small" data-w="cal-cancel">${tt("Discard")}</button></div>`;
  }

  function endCal() { R.cal = null; $("#rc-cal").textContent = tt("Start calibration"); $("#rc-cal").classList.remove("armed"); }
  /** The recorded stick ends belong to one vehicle on the ground */
  function watchCal() {
    if (!R.cal || (S.st?.connected && !S.st.armed)) return;
    endCal(); toast(tt("Radio calibration stopped: the vehicle was armed or the connection was lost"), "err");
  }
  $("#rc-cal").onclick = async () => {
    if (S.st?.armed) return toast(tt("DISARM to calibrate"), "err");
    if (!R.cal) {
      if (!S.st?.connected) return toast(tt("Vehicle not connected."), "err");
      if (!await ask(tt("Radio calibration:\n\n1) Remove the propellers and turn the radio on.\n2) After pressing Start, move ALL sticks and switches to their end points.\n3) Centre the sticks, put the throttle at the bottom and press 'Finish'.\n\nStart?"))) return;
      R.cal = {}; R.calDone = null; renderCalTable();
      $("#rc-cal").textContent = tt("Finish (sticks centred, throttle down)"); $("#rc-cal").classList.add("armed");
      return;
    }
    const done = {};
    const thrCh = pv("RCMAP_THROTTLE") || 3;
    const lost = Object.entries(R.cal).filter(([ch, c]) => c.max - c.min >= 200 && !valid(rc(ch))).map(([ch]) => `CH${ch}`);
    const RECEIVER = 1 << 16, sensors = (k) => S.status?.[`SYS_STATUS.onboard_control_sensors_${k}`] ?? 0;          // after a loss the last pulses are repeated
    if (sensors("present") & RECEIVER && !(sensors("health") & RECEIVER)) return toast(tt("The vehicle receives no radio signal: turn the radio on, centre the sticks and press 'Finish' again"), "err");
    const off = ["ROLL", "PITCH", "YAW"].map((k, i) => pv(`RCMAP_${k}`) || [1, 2, 4][i]).filter((ch) => {
      const c = R.cal[ch]; return c && c.max - c.min >= 200 && Math.abs(rc(ch) - (c.min + c.max) / 2) > (c.max - c.min) / 4; }).map((ch) => `CH${ch}`);
    if (!lost.length && off.length) return toast(tt("Not centred: {list}. Centre the sticks and press 'Finish' again", { list: off.join(", ") }), "err");
    if (lost.length) return toast(tt("No radio signal on {list}: turn the radio on, centre the sticks and press 'Finish' again", { list: lost.join(", ") }), "err");   // the centre is measured now
    for (const [ch, c] of Object.entries(R.cal)) {
      if (c.max - c.min < 200) continue;          // channel that was not moved
      const now = rc(ch);
      done[ch] = { min: c.min, max: c.max, trim: Number(ch) === thrCh ? c.min : Math.min(c.max, Math.max(c.min, now)) };
    }
    endCal();
    if (!Object.keys(done).length) { toast(tt("No channel was moved enough (at least 200 µs range)"), "err"); return; }
    R.calDone = done; renderCalTable();
  };

  // ---------------------------------------------------------------- write buttons
  $("#rc-view").addEventListener("click", async (e) => {
    const w = e.target.closest("[data-w]")?.dataset.w; if (!w) return;
    const val = (sel) => Number($(`#rc-view [data-k="${sel}"]`)?.value);
    if (w === "modes") writeAll(Object.fromEntries([1, 2, 3, 4, 5, 6].map((i) => [`FLTMODE${i}`, val(`FLTMODE${i}`)])), tt("Flight modes"));
    if (w === "opts") {
      const ch = {};
      for (const el of document.querySelectorAll('#rc-opts [data-k^="RC"]')) ch[el.dataset.k] = Number(el.value);
      for (const el of document.querySelectorAll("#rc-opts [data-rev]")) ch[`RC${el.dataset.rev}_REVERSED`] = el.checked ? 1 : 0;
      writeAll(ch, tt("Channel options"));
    }
    if (w === "fs") {
      const f = fsNames(), v = val(f.value);
      if (v !== pv(f.value) && !(v >= f.lo && v <= f.hi)) return toast(tt("The threshold must be between {lo} and {hi}", { lo: f.lo, hi: f.hi }), "err");
      if (val(f.on) > 0 && fsTooClose(f, v) && !await ask(tt("The threshold is very close to the throttle MIN: the failsafe may trigger in normal flight. Write anyway?"))) return;
      writeAll({ [f.on]: val(f.on), [f.value]: v, ...Object.fromEntries(f.more.map(([n]) => [n, val(n)])) }, tt("Radio failsafe"));
    }
    if (w === "cal") {
      const ch = {};
      for (const [c, d] of Object.entries(R.calDone || {})) Object.assign(ch, { [`RC${c}_MIN`]: d.min, [`RC${c}_MAX`]: d.max, [`RC${c}_TRIM`]: d.trim });
      writeAll(ch, tt("Radio calibration")).then((done) => { if (done) { R.calDone = null; renderCalTable(); } });      // refused or failed: the measured values stay
    }
    if (w === "cal-cancel") { R.calDone = null; renderCalTable(); }
  });

  return {
    show() { const key = vehicle(); if (key !== R.loadedKey) { R.loadedKey = key; load(); } renderStatic(); renderBars(); },
    /** With every telemetry answer, whatever screen is shown */
    watch: watchCal,
    onTelemetry() {
      const key = vehicle();
      if (key !== R.loadedKey) {
        if (R.loadedKey && R.calDone) { R.calDone = null; renderCalTable(); }      // of the vehicle before
        R.loadedKey = key; load();
      }
      renderBars();
    },
  };
}
