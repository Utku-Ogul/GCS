// Settings > Security: each protection is a separate switch. Also the MAVLink2 key, the operator and the observers.
import { tt } from "./i18n.js";
import { $, api, askText, esc } from "./util.js";
import { operator } from "./operator.js";

const SWITCHES = () => [
  [tt("Vehicle link"), [
    ["local_only", tt("Only this computer"), tt("MAVLink packets are accepted only from this computer. Turn it off if the vehicle or its telemetry reaches this computer over the network (Wi-Fi).")],
    ["source_lock", tt("Lock onto the vehicle's address"), tt("The first address that sends an autopilot heartbeat is the only one listened to and answered. The lock opens after 5 s of silence.")],
    ["flood_guard", tt("Packet flood guard"), tt("At most 2000 messages per second. Frequent telemetry is dropped first; warnings, command answers and parameters are kept.")],
  ]],
  [tt("Control"), [
    ["operator_lock", tt("Only one person controls"), tt("The first browser gets control. Others wait until it is handed over, released or silent for 10 s.")],
    ["observers", tt("Observers on other computers"), tt("Opens a separate read-only page for people on the same network. They need the access code and cannot send anything to the vehicle. The connection is not encrypted: use it on a trusted network.")],
  ]],
  [tt("Data"), [
    ["record_telemetry", tt("Record telemetry"), tt("Every connection is saved as a .tlog file on this computer. Play it back on the Logs tab.")],
    ["adsb", tt("Air traffic (ADS-B)"), tt("Shows aircraft on the map if the vehicle has an ADS-B receiver. Information only: many aircraft do not transmit, so an empty map does not mean an empty sky.")],
  ]],
];

export function initSecurity({ S, toast, act }) {
  let values = null, warnings = [], door = null, keys = [], el = null, timer = null;

  async function load() {
    try {
      ({ values, warnings } = await api("/api/settings"));
      door = values.observers ? await api("/api/observers") : null;
      keys = await api("/api/vehicle/signing/keys").catch(() => []);
    } catch (e) { toast(e.message, "err"); }
  }
  async function set(changes) {
    try { ({ values, warnings } = await api("/api/settings", { method: "POST", body: { changes } })); toast(tt("Saved"), "ok"); }
    catch (e) { toast(e.message, "err"); }
    await load(); draw();
  }

  const row = ([key, title, help]) => `<label class="sec-row"><input type="checkbox" data-set="${key}" ${values[key] ? "checked" : ""}>
      <span><b>${title}</b><small>${help}</small>${warnings.filter((w) => w.key === key).map((w) => `<small class="bad">⚠ ${esc(w.msg)}</small>`).join("")}</span></label>`;

  function linkHtml() {
    const l = S.st?.link;
    if (!l) return "";
    return `<p class="sec-info">${l.listening === false ? tt("Only packets from the address of this link are accepted") : l.locked ? tt("Locked onto {locked}", { locked: `<b>${esc(l.locked)}</b>` }) : tt("Not locked onto an address yet")} ·
      ${tt("foreign packets refused: {n}", { n: l.foreign_dropped })} · ${tt("dropped by the flood guard: {n}", { n: l.flood_dropped })}</p>`;
  }

  function operatorHtml() {
    const o = operator.st;
    if (!o?.lock) return "";
    return `<div class="sec-people"><button class="ghost small" data-op="release">${tt("Release control")}</button>
      ${o.waiting.length ? o.waiting.map((w) => `<button class="ghost small" data-give="${esc(w.id)}">${tt("Hand over to {name}", { name: esc(w.name) })}</button>`).join("")
        : `<small>${tt("Nobody is waiting for control.")}</small>`}</div>`;
  }

  function doorHtml() {
    if (!door?.open) return "";
    const urls = (door.addresses.length ? door.addresses : [tt("(address of this computer)")]).map((a) => `http://${a}:${door.port}/`);
    return `<div class="sec-people"><div>${tt("Address")}: <b>${esc(urls.join("  "))}</b> · ${tt("Access code")}: <b class="code">${esc(door.code)}</b></div>
      <label>${tt("At most")} <input type="number" min="1" max="10" data-max value="${values.max_observers}"> ${tt("observers")}</label>
      ${door.sessions.length ? door.sessions.map((s) => `<div>👁 ${esc(s.name)} <small>${esc(s.ip)}</small> <button class="ghost small danger" data-kick="${esc(s.id)}">${tt("Remove")}</button></div>`).join("")
        : `<small>${tt("Nobody is watching.")}</small>`}
      <small>${tt("Removing someone also changes the access code.")}</small></div>`;
  }

  // Keys on this computer: one that does not fit makes connecting impossible, so it can be removed without a connection
  function keysHtml() {
    if (!keys.length) return "";
    return `<div class="sec-people">${keys.map((k) => `<div>🔑 ${tt("Vehicle ID {n}", { n: k.system })}${k.label ? ` — <b>${esc(k.label)}</b>` : ""}
      <button class="ghost small danger" data-forget="${k.system}">${tt("Remove the stored key")}</button></div>`).join("")}
      <small>${tt("Remove a key only if it does not fit the vehicle any more: another vehicle with the same ID, or signing was changed on it.")}</small></div>`;
  }

  function signingHtml() {
    const sg = S.st?.connected && !S.st.replay ? S.st.signing : null;
    if (!sg) return `<p class="sec-info">${tt("Connect to a vehicle to set up signing.")}</p>${keysHtml()}`;
    if (sg.active) return `<p class="sec-info">${tt("Signing is ON for this vehicle")}${sg.label ? ` — <b>${esc(sg.label)}</b>` : ""}</p>
      <div class="sec-people"><button class="ghost small" data-sg="show">${tt("Show the key…")}</button><button class="ghost small danger" data-sg="off">${tt("Turn signing off")}</button></div>`;
    return `<form id="sg-form" class="set-grid">
      <label>${tt("Key")}</label><select name="source"><option value="random">${tt("Random (recommended)")}</option><option value="passphrase">${tt("My own passphrase")}</option><option value="hex">${tt("My own key (64 hex digits)")}</option></select>
      <label class="sg-secret" hidden>${tt("Passphrase / key")}</label><input class="sg-secret" name="secret" type="password" autocomplete="off" maxlength="200" hidden>
      <label>${tt("Label (vehicle or user)")}</label><input name="label" maxlength="40" value="${esc(sg.label || "")}">
      <span></span><button class="primary">${tt("Turn signing on")}</button></form>
      <p class="help">${tt("The key is sent to the vehicle once, so do this over USB. Afterwards the vehicle accepts only commands signed with this key (except over USB). A passphrase must have at least 12 characters; the same passphrase gives the same key on every computer and in Mission Planner.")}</p>`;
  }

  function draw() {
    if (!el?.isConnected || !values) return;
    el.innerHTML = `<p class="help">${tt("Each protection can be switched on its own. Changes are possible only while the vehicle is DISARMED.")}</p>` +
      SWITCHES().map(([h, rows]) => `<h4>${h}</h4>` + rows.map((r) => row(r) + (r[0] === "operator_lock" ? `<div data-live="op">${operatorHtml()}</div>` : r[0] === "observers" ? `<div data-live="door">${doorHtml()}</div>` : "")).join("") +
        (rows[0][0] === "local_only" ? `<div data-live="link">${linkHtml()}</div><h4>${tt("MAVLink2 signing")}</h4><div>${signingHtml()}</div>` : "")).join("");
  }
  async function live() {          // refresh only the changing parts, so a form being filled in stays as it is
    if (!el?.isConnected || !$("#settings").open) { clearInterval(timer); timer = null; return; }
    if (values?.observers) try { door = await api("/api/observers"); } catch {}
    for (const [k, fn] of [["link", linkHtml], ["op", operatorHtml], ["door", doorHtml]]) {
      const d = el.querySelector(`[data-live="${k}"]`);
      if (d && !d.contains(document.activeElement)) d.innerHTML = fn();
    }
  }

  async function signing(body, ok) {
    await act(() => api("/api/vehicle/signing", { method: "POST", body, timeout: 20000 }), ok);
    setTimeout(async () => { await load(); draw(); }, 400);
  }

  return async function render(target) {
    el = target; el.innerHTML = `<p class="help">${tt("Loading…")}</p>`;
    await load(); draw();
    clearInterval(timer); timer = setInterval(live, 2000);
    el.onchange = (e) => {
      const k = e.target.dataset.set;
      if (k) set({ [k]: e.target.checked });
      if (e.target.dataset.max !== undefined) set({ max_observers: Number(e.target.value) });
      if (e.target.name === "source") for (const x of el.querySelectorAll(".sg-secret")) x.hidden = e.target.value === "random";
    };
    el.onsubmit = (e) => {
      e.preventDefault();
      const f = new FormData(e.target);
      signing({ enable: true, source: f.get("source"), secret: f.get("source") === "random" ? "" : f.get("secret"), label: f.get("label") }, tt("Signing turned on: the vehicle sends signed packets"));
    };
    el.onclick = async (e) => {
      const d = e.target.dataset;
      if (d.op === "release") act(() => api("/api/operator/release", { method: "POST", body: {} }), tt("Control released"));
      if (d.give) act(() => api("/api/operator/give", { method: "POST", body: { to: d.give } }), tt("Control handed over"));
      if (d.kick) { await act(() => api("/api/observers/remove", { method: "POST", body: { id: d.kick } }), tt("Observer removed")); live(); }
      if (d.forget) { await act(() => api("/api/vehicle/signing/forget", { method: "POST", body: { system: Number(d.forget) } }), tt("Key removed: connect again")); await load(); draw(); }
      if (d.sg === "off") signing({ enable: false }, tt("Signing turned off"));
      if (d.sg === "show") {
        try { const r = await api("/api/vehicle/signing/export", { method: "POST", body: {} }); await askText(tt("Signing key of this vehicle (64 hex digits). Keep it secret:"), r.key); }
        catch (err) { toast(err.message, "err"); }
      }
    };
  };
}
