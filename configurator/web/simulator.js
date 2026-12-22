// "Run simulation" in the connection bar: the ArduPilot simulator (SITL) with the airframe of the current build
import { tt } from "./i18n.js";
import { $, api, esc, loadJSON, saveJSON } from "./util.js";

const BUILD_KEY = "gcs-configurator-build-v2", HOME_KEY = "gcs-sim-home";
const HOME = { lat: 39.925018, lon: 32.836956, alt: 938 };

/** getBuild(): {components, options}; error(message); started(): the simulated vehicle is connected */
export function initSimulator({ getBuild, error, started }) {
  const btn = $("#btn-sim");
  const dlg = document.createElement("dialog");
  dlg.className = "sim-dialog";
  document.body.appendChild(dlg);
  const banner = document.createElement("div");
  banner.className = "sim-banner"; banner.hidden = true;
  document.body.appendChild(banner);
  let on = false, watching = false, runs = 0;
  const build = getBuild || (() => { const b = loadJSON(BUILD_KEY, null) || {}; return { components: b.components || {}, options: b.options || {} }; });

  let shown = "";
  const frame = (html, buttons) => {
    const key = buttons.map(([label]) => label).join("|");
    if (dlg.open && key === shown) return void (dlg.querySelector(".dlg-text").innerHTML = html);      // the buttons stay: a click takes longer than a redraw
    shown = key;
    dlg.innerHTML = `<div class="dlg-body"><h3>${tt("Simulation mode")}</h3><div class="dlg-text">${html}</div><div class="dlg-actions"></div></div>`;
    for (const [label, fn, cls] of buttons) {
      const b = document.createElement("button");
      b.textContent = label; b.className = cls || "ghost"; b.onclick = fn;
      dlg.querySelector(".dlg-actions").appendChild(b);
    }
    if (!dlg.open) dlg.showModal();
  };
  dlg.addEventListener("cancel", (e) => { if (watching) e.preventDefault(); });

  async function ask() {
    let s;
    try { s = await api("/api/simulator"); } catch (e) { return error(e.message); }
    if (s.phase !== "off" && s.phase !== "failed" && !s.running) return watch();
    const h = { ...HOME, ...loadJSON(HOME_KEY, {}) }, b = build();
    const vehicle = b.components?.vtol_frame?.length ? "plane" : "copter";
    const num = (id, label, v, min, max) => `<label>${label} <input type="number" step="any" id="${id}" value="${esc(v)}" min="${min}" max="${max}"></label>`;
    frame(`<p class="msg warn"><b>${tt("The ground station is switching to simulation mode.")}</b> ${tt("From now on every command goes to a simulated vehicle, not to a real one.")}</p>
      <p>${tt("ArduPilot itself runs on this computer. Parameters, reboots, missions, failsafes and logs work as on a real vehicle. Weight, propellers, battery and motor layout come from the Parts Configurator.")}</p>
      ${s.installed[vehicle] ? "" : `<p class="msg note">${tt("The simulator is not on this computer yet. It is downloaded once from firmware.ardupilot.org (about 7 to 20 MB).")}</p>`}
      <div class="sim-home">${num("sim-lat", tt("Latitude"), h.lat, -90, 90)}${num("sim-lon", tt("Longitude"), h.lon, -180, 180)}${num("sim-alt", tt("Altitude (m MSL)"), h.alt, -500, 6000)}</div>
      <label class="sim-fresh"><input type="checkbox" id="sim-fresh"> ${tt("Start with factory parameters (otherwise the simulated vehicle keeps what was written last time)")}</label>`,
      [[tt("Cancel"), () => dlg.close()], [tt("Start simulation"), () => start(b), "primary"]]);
  }

  async function start(b) {
    const inputs = ["lat", "lon", "alt"].map((k) => $(`#sim-${k}`));
    if (inputs.some((i) => i.value === "" || !i.reportValidity())) return;
    const [lat, lon, alt] = inputs.map((i) => Number(i.value)), fresh = $("#sim-fresh").checked;
    saveJSON(HOME_KEY, { lat, lon, alt });
    try { await api("/api/simulator/start", { method: "POST", body: { ...b, lat, lon, alt, fresh } }); }
    catch (e) { return fail(e.message); }
    watch();
  }

  const fail = (text) => { watching = false; frame(`<p class="msg error">${esc(text)}</p>`, [[tt("Close"), () => dlg.close()]]); };

  async function watch() {
    if (watching) return;
    watching = true;
    const run = ++runs, cancelled = () => !watching || run !== runs;
    const label = { downloading: tt("Downloading the simulator…"), starting: tt("Starting the simulator…"), connecting: tt("Connecting and reading the parameters…") };
    while (!cancelled()) {
      let s;
      try { s = await api("/api/simulator"); } catch (e) { return cancelled() ? undefined : fail(e.message); }
      if (cancelled()) return;          // the answer came after "Cancel"
      if (s.phase === "failed") return fail(s.error);
      if (s.phase === "off") { watching = false; dlg.close(); return; }
      if (s.phase === "running") {
        watching = false;
        frame(`<p>${tt("The simulated vehicle is connected.")} ${tt("Finding a position takes about half a minute; arming is refused until then, as on a real vehicle.")}</p>
          ${s.notes.length ? `<ul class="sim-notes">${s.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}`, [[tt("OK"), () => dlg.close(), "primary"]]);
        return started?.();
      }
      const pct = s.phase === "downloading" ? Math.round(100 * s.progress) : null;
      frame(`<p>${label[s.phase] || ""}${pct === null ? "" : ` ${pct} %`}</p><div class="progress"><div style="width:${pct ?? 100}%"></div></div>`, [[tt("Cancel"), stop]]);
      await new Promise((r) => setTimeout(r, 400));
    }
  }

  async function stop() {
    watching = false;
    try { await api("/api/simulator/stop", { method: "POST" }); } catch (e) { return error(e.message); }
    if (dlg.open) dlg.close();
  }

  btn.onclick = () => (on ? stop() : ask());
  return {
    /** simulated: is the connected vehicle the simulator? */
    show(simulated) {
      on = !!simulated;
      const text = on ? tt("Stop simulation") : tt("Run simulation");
      if (btn.textContent !== text) btn.textContent = text;
      btn.classList.toggle("sim-on", on);
      if (banner.hidden === on) { banner.hidden = !on; banner.textContent = tt("SIMULATION: no real vehicle"); }
      document.body.classList.toggle("simulated", on);
    },
  };
}
