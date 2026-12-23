// Extra panels: camera, status, live graph, servo/relay, gimbal, pre-flight checklist, parameters, calibration
import { tt } from "./i18n.js";
import { $, ask, esc, loadJSON, patch } from "./util.js";
import { KIND, label as uLabel, toDisp } from "./units.js";

const COLORS = ["#3aa0ff", "#3ecf8e", "#f2b84b", "#ff6b6b", "#c792ff", "#4dd0e1", "#ff9e64", "#e0e0e0"];

/** Seconds by which the battery values are behind the other telemetry, 0 while they are current. */
export function battAge(t) {
  const age = t.batt_time == null ? 0 : Math.max(t.att_time ?? 0, t.pos_time ?? 0) - t.batt_time;
  return age > 10 ? age : 0;
}

export function initPanels(C) {
  const { S, ws, api, act, toast, command, hooks, fmtN } = C;
  const val = (key) => {
    const t = S.st?.telemetry || {};
    return key in t ? t[key] : S.status[key];
  };

  // ================================================================ camera
  const cam = { src: "device", url: "", device: "", ...loadJSON("gcs-cam", {}) };
  const video = $("#cam-video"), img = $("#cam-img");
  let stream = null, hls = null;
  $("#cam-src").value = cam.src; $("#cam-url").value = cam.url;
  const camUi = () => {
    const src = $("#cam-src").value;
    $("#cam-device").classList.toggle("hidden", src !== "device");
    $("#cam-url").classList.toggle("hidden", src === "device");
  };
  camUi();
  $("#cam-src").onchange = camUi;
  async function listDevices() {
    try {
      const devs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "videoinput");
      $("#cam-device").innerHTML = devs.map((d, i) => `<option value="${d.deviceId}" ${d.deviceId === cam.device ? "selected" : ""}>${esc(d.label || tt("Camera {i}", { i: i + 1 }))}</option>`).join("")
        || `<option value="">${tt("No camera found")}</option>`;
    } catch { $("#cam-device").innerHTML = `<option value="">${tt("No access")}</option>`; }
  }
  listDevices();
  function camStop() {
    stream?.getTracks().forEach((t) => t.stop()); stream = null;
    hls?.destroy(); hls = null;
    video.srcObject = null; video.removeAttribute("src"); video.load();
    img.removeAttribute("src");
    $(".cam-view iframe")?.remove();
    $("#cam-empty").classList.remove("hidden");
  }
  // http(s) addresses only; this server's own pages are never framed (no javascript:, data: or same origin)
  function mediaUrl(u, frame = false) {
    let url;
    try { url = new URL(u); } catch { throw new Error(tt("Invalid address")); }
    if (!/^https?:$/.test(url.protocol)) throw new Error(tt("Only http/https addresses"));
    if (frame && url.origin === location.origin) throw new Error(tt("A page of this server cannot be opened as a camera"));
    return url.href;
  }
  async function camStart() {
    camStop();
    Object.assign(cam, { src: $("#cam-src").value, url: $("#cam-url").value.trim(), device: $("#cam-device").value });
    localStorage.setItem("gcs-cam", JSON.stringify(cam));
    try {
      if (cam.src === "device") {
        stream = await navigator.mediaDevices.getUserMedia({ video: cam.device ? { deviceId: { exact: cam.device }, width: { ideal: 1920 } } : true, audio: false });
        video.srcObject = stream;
        listDevices();
      } else if (cam.src === "mjpeg") {
        if (!cam.url) throw new Error(tt("Enter a URL"));
        img.src = mediaUrl(cam.url);
      } else {
        if (!cam.url) throw new Error(tt("Enter a URL"));
        mediaUrl(cam.url);
        if (/\.m3u8(\?|$)/.test(cam.url) && !video.canPlayType("application/vnd.apple.mpegurl")) {
          if (!window.Hls) await new Promise((res, rej) => {
            const s = document.createElement("script"); s.src = "https://cdn.jsdelivr.net/npm/hls.js@1.7.5/dist/hls.min.js";
            s.integrity = "sha384-OYXwUsBNRex9vwWB4Qxhv5BJQXmysScivKT6Q/AC3xiCOcczxtUcVMrTZ4DbM7M2"; s.crossOrigin = "anonymous";   // pinned version + SRI (RT-04)
            s.onload = res; s.onerror = () => rej(new Error(tt("hls.js could not be loaded"))); document.head.appendChild(s);
          });
          hls = new window.Hls({ lowLatencyMode: true });
          hls.on?.("hlsError", (_e, d) => { if (d?.fatal) toast(tt("Camera: {message}", { message: tt("The video could not be opened") }), "err"); });
          hls.loadSource(cam.url); hls.attachMedia(video);
        } else if (/:8889\//.test(cam.url) || /\/(webrtc|whep)\/?$/.test(cam.url)) {
          const f = document.createElement("iframe");     // MediaMTX WebRTC page
          f.src = mediaUrl(cam.url, true); f.allow = "autoplay"; f.referrerPolicy = "no-referrer"; f.style.cssText = "position:absolute;inset:0;width:100%;height:100%;border:0";
          $(".cam-view").appendChild(f);
        } else { video.src = cam.url; await video.play().catch((e) => { if (e.name === "NotSupportedError") throw new Error(tt("The video could not be opened")); }); }
      }
      $("#cam-empty").classList.add("hidden");
    } catch (e) { toast(tt("Camera: {message}", { message: e.message }), "err"); }
  }
  $("#cam-start").onclick = camStart;
  $("#cam-stop").onclick = camStop;
  img.onerror = () => { if (img.getAttribute("src")) toast(tt("The MJPEG stream could not be opened"), "err"); };
  // A panel in another window: the picture moves with it
  const camUsed = () => !!(stream || hls || img.getAttribute("src") || video.getAttribute("src") || $(".cam-view iframe"));
  let resume = false;
  (hooks.out ||= {}).camera = (away) => {
    if (away) { resume = camUsed(); camStop(); } else if (resume) camStart();
  };
  if (ws.isVisible("camera") && (cam.src === "device" ? cam.device : ws.popup && cam.url)) camStart();

  // ================================================================ status
  function renderStatusGrid() {
    if (!ws.isVisible("status")) return;
    const q = $("#status-q").value.trim().toLowerCase();
    const rows = Object.entries(S.status).filter(([k]) => !q || k.toLowerCase().includes(q)).slice(0, 600);
    patch($("#status-grid"), rows.map(([k, v]) =>
      `<div><span title="${tt("Click: add to graph")}" data-k="${esc(k)}">${esc(k)}</span><span>${typeof v === "number" ? +v.toFixed(4) : esc(v)}</span></div>`).join(""));
  }
  $("#status-q").addEventListener("input", renderStatusGrid);
  $("#status-grid").addEventListener("click", (e) => {
    const k = e.target.dataset.k; if (!k) return;
    addGraph(k); if (!ws.isVisible("graph")) ws.setVisible("graph", true);
  });

  // ================================================================ graph
  const G = { fields: (() => { const f = loadJSON("gcs-graph", null); return Array.isArray(f) ? f : ["roll", "pitch"]; })(), data: {}, paused: false, last: 0, span: 30 };
  const gc = $("#graph"), gx = gc.getContext("2d");
  function addGraph(k) {
    if (!G.fields.includes(k)) G.fields.push(k);
    localStorage.setItem("gcs-graph", JSON.stringify(G.fields)); legend();
  }
  function legend() {
    $("#graph-legend").innerHTML = G.fields.map((f, i) =>
      `<span data-f="${esc(f)}" title="${tt("Click to remove")}"><b style="background:${COLORS[i % COLORS.length]}"></b>${esc(f)} <span id="gl-${i}"></span></span>`).join("");
  }
  legend();
  $("#graph-legend").onclick = (e) => {
    const f = e.target.closest("[data-f]")?.dataset.f; if (!f) return;
    G.fields = G.fields.filter((x) => x !== f); delete G.data[f];
    localStorage.setItem("gcs-graph", JSON.stringify(G.fields)); legend();
  };
  window.addEventListener("storage", (e) => {
    if (e.key !== "gcs-graph") return;
    const f = loadJSON("gcs-graph", null); if (Array.isArray(f)) { G.fields = f.filter((x) => typeof x === "string"); legend(); }
  });
  $("#graph-add-btn").onclick = () => { const v = $("#graph-add").value.trim(); if (v) { addGraph(v); $("#graph-add").value = ""; } };
  $("#graph-pause").onclick = (e) => { G.paused = !G.paused; e.target.textContent = G.paused ? tt("Resume") : tt("Pause"); };
  function sampleGraph(now) {
    if (G.paused || now - G.last < 100) return;
    G.last = now;
    for (const f of G.fields) {
      const v = Number(val(f) ?? NaN);          // null: not known, not 0
      if (!Number.isFinite(v)) continue;
      (G.data[f] ||= []).push([now, v]);
      while (G.data[f].length && G.data[f][0][0] < now - G.span * 1000) G.data[f].shift();
    }
  }
  function drawGraph(now) {
    const dpr = devicePixelRatio || 1, W = gc.clientWidth, H = gc.clientHeight;
    if (!W || !H) return;
    if (gc.width !== Math.round(W * dpr) || gc.height !== Math.round(H * dpr)) { gc.width = W * dpr; gc.height = H * dpr; }
    gx.setTransform(dpr, 0, 0, dpr, 0, 0); gx.clearRect(0, 0, W, H);
    const data = G.fields.map((f) => (KIND[f] ? (G.data[f] || []).map(([t, v]) => [t, toDisp(KIND[f], v)]) : G.data[f] || []));          // recorded in metres
    const all = data.flatMap((d) => d.map((p) => p[1]));
    if (!all.length) return;
    let lo = Math.min(...all), hi = Math.max(...all);
    if (hi - lo < 1e-6) { hi += 1; lo -= 1; }
    const pad = (hi - lo) * .08; lo -= pad; hi += pad;
    const tNow = G.paused ? G.last : now;
    const X = (t) => W - ((tNow - t) / (G.span * 1000)) * W, Y = (v) => H - ((v - lo) / (hi - lo)) * H;
    gx.strokeStyle = "#2a313b"; gx.lineWidth = 1; gx.fillStyle = "#8a94a3"; gx.font = "10px system-ui";
    for (let k = 0; k <= 4; k++) { const v = lo + (hi - lo) * k / 4, y = Y(v); gx.beginPath(); gx.moveTo(0, y); gx.lineTo(W, y); gx.stroke(); gx.fillText(v.toFixed(2), 4, y - 2); }
    G.fields.forEach((f, i) => {
      const d = data[i]; if (!d.length) return;
      gx.strokeStyle = COLORS[i % COLORS.length]; gx.lineWidth = 1.5; gx.beginPath();
      d.forEach(([t, v], k) => (k ? gx.lineTo(X(t), Y(v)) : gx.moveTo(X(t), Y(v)))); gx.stroke();
      const el = document.getElementById(`gl-${i}`); if (el) el.textContent = `${d[d.length - 1][1].toFixed(3)}${KIND[f] ? ` ${uLabel(KIND[f])}` : ""}`;
    });
  }

  // ================================================================ servo / relay
  function renderServo() {
    if (!ws.isVisible("servo")) return;
    const out = [];
    for (let n = 1; n <= 16; n++) {
      const v = S.status[`SERVO_OUTPUT_RAW.servo${n}_raw`];
      if (v === undefined) continue;                    // 0: no signal so far (free outputs, AUX), it starts with the first value sent
      out.push(`<span>OUT${n}</span><div class="bar"><div style="width:${Math.max(0, Math.min(100, (v - 800) / 14))}%"></div></div>
        <span><input type="number" min="800" max="2200" value="${v || ""}" placeholder="${tt("off")}" data-servo="${n}" title="${tt("Type a new PWM and press Enter (DO_SET_SERVO)")}" style="width:54px;padding:1px 3px;font-size:11px"></span>`);
    }
    for (let n = 1; n <= 8; n++) {
      const v = S.status[`RC_CHANNELS.chan${n}_raw`];
      if (v === undefined) continue;
      out.push(`<span>RC${n}</span><div class="bar"><div style="width:${Math.max(0, Math.min(100, (v - 800) / 14))}%;background:var(--ok)"></div></div><span>${v}</span>`);
    }
    patch($("#servo-table"), out.join("") || `<span class="help" style="grid-column:1/-1">${tt("No data")}</span>`);
  }
  $("#servo-table").addEventListener("change", async (e) => {
    const n = e.target.dataset.servo; if (!n) return;
    const pwm = Number(e.target.value);
    if (!(pwm >= 800 && pwm <= 2200)) {          // an empty box is 0: the output would switch off
      e.target.value = S.status[`SERVO_OUTPUT_RAW.servo${n}_raw`] ?? "";
      return toast(tt("The PWM must be between 800 and 2200"), "err");
    }
    if (await command(183, [Number(n), pwm], `OUT${n} = ${pwm}`) === undefined) e.target.value = S.status[`SERVO_OUTPUT_RAW.servo${n}_raw`] || "";          // refused
  });
  const relay = () => { const v = $("#relay-n").value.trim(); return /^\d{1,2}$/.test(v) && Number(v) <= 15 ? Number(v) : null; };      // an empty box is not relay 0
  document.querySelectorAll("[data-relay]").forEach((b) => {
    b.onclick = () => relay() === null ? toast(tt("Enter the number of the relay"), "err") : command(181, [relay(), Number(b.dataset.relay)], `${tt("Relay {n}:", { n: $("#relay-n").value })} ${b.dataset.relay === "1" ? tt("on") : tt("off")}`);
  });

  // ================================================================ gimbal
  const gimSync = () => { $("#gim-pitch-v").textContent = `${$("#gim-pitch").value}°`; $("#gim-yaw-v").textContent = `${$("#gim-yaw").value}°`; };
  $("#gim-pitch").oninput = gimSync; $("#gim-yaw").oninput = gimSync;
  const gimSend = () => command(205, [Number($("#gim-pitch").value), 0, Number($("#gim-yaw").value), 0, 0, 0, 2], tt("Gimbal command sent"));
  $("#gim-send").onclick = gimSend;
  $("#gim-center").onclick = () => { $("#gim-pitch").value = 0; $("#gim-yaw").value = 0; gimSync(); gimSend(); };
  $("#gim-down").onclick = () => { $("#gim-pitch").value = -90; $("#gim-yaw").value = 0; gimSync(); gimSend(); };
  $("#cam-shot").onclick = () => command(203, [0, 0, 0, 0, 1, 0, 0], tt("Photo triggered"));
  $("#cam-rec").onclick = () => command(2500, [0, 0], tt("Video recording started"));
  $("#cam-rec-stop").onclick = () => command(2501, [0], tt("Video recording stopped"));

  // ================================================================ pre-flight checklist
  const PREARM_BIT = 0x10000000;          // MAV_SYS_STATUS_PREARM_CHECK
  const MANUAL = [tt("Propellers tight and in the right direction"), tt("Battery secured, cables connected"), tt("Radio on, failsafe tested"),
    tt("Flying area safe / permissions in place"), tt("Weather (wind, rain) suitable"), tt("Mission and RTL altitude checked")];
  let manual = {};
  try { const m = JSON.parse(sessionStorage.getItem("gcs-check") || "{}"); if (m && typeof m === "object" && !Array.isArray(m)) manual = m; } catch {}
  function renderChecklist() {
    if (!ws.isVisible("checklist")) return;
    if (document.activeElement?.matches?.("#checklist input[type=text], #checklist textarea")) return;
    const st = S.st || {}, t = st.telemetry || {};
    const recent = (st.messages || []).filter((m) => Date.now() / 1000 - m.t < 30);
    const prearm = recent.filter((m) => /PreArm|Arm:/i.test(m.text));
    const health = S.status["SYS_STATUS.onboard_control_sensors_health"], known = S.status["SYS_STATUS.onboard_control_sensors_present"] & PREARM_BIT;
    const ready = prearm.length ? false : known ? !!(health & PREARM_BIT) : null;          // no message alone proves nothing
    const vibs = ["x", "y", "z"].map((a) => S.status[`VIBRATION.vibration_${a}`]).filter((v) => v != null);
    const vib = vibs.length ? Math.max(...vibs) : null, old = battAge(t);
    const bat = t.voltage != null ? `${fmtN(t.voltage, 2)} V · ${t.battery ?? "?"}%` : tt("no data");
    const auto = [
      [tt("Link"), st.connected, st.connected ? `${st.autopilot || ""} ${st.firmware}` : tt("none")],
      [tt("GPS 3D fix"), (t.fix ?? 0) >= 3, tt("{n} sats", { n: t.sats ?? "?" })],
      ...(t.fix2 == null ? [] : [[tt("GPS 2: 3D fix"), t.fix2 >= 3, tt("{n} sats", { n: t.sats2 ?? "?" })]]),
      ["HDOP < 2", t.hdop != null && t.hdop < 2, fmtN(t.hdop, 2)],
      [tt("EKF healthy"), t.ekf_ok === true, t.ekf_ok ? tt("good") : tt("waiting")],
      [tt("Home position"), !!st.home?.lat, st.home?.lat ? tt("set") : tt("none")],
      [tt("Battery ≥ 50%"), t.battery == null || (old && t.battery >= 50) ? null : t.battery >= 50, old ? tt("{value} · {age} s old", { value: bat, age: old.toFixed(0) }) : bat],
      [tt("No PreArm errors"), ready, prearm.length ? prearm[prearm.length - 1].text : ready === null ? tt("no data") : ready ? tt("none") : tt("the vehicle is not ready to arm")],
      [tt("Vibration < 30 m/s²"), vib === null ? null : vib < 30, vib === null ? tt("no data") : fmtN(vib, 1)],
    ].map((c, i) => (i && !st.connected ? [c[0], null, tt("no data")] : c));        // without a link the last values prove nothing
    patch($("#checklist"), `<div class="help">${tt("Automatic checks")}</div>` + auto.map(([l, ok, d]) =>
      `<div class="ck"><span class="s ${ok === null ? "warn" : ok ? "ok" : "bad"}">${ok === null ? "?" : ok ? "✓" : "✕"}</span>${esc(l)}<span class="d">${esc(d)}</span></div>`).join("") +
      `<div class="help" style="margin-top:8px">${tt("Manual checks")}</div>` + MANUAL.map((l, i) =>
      `<label class="ck"><input type="checkbox" data-m="${i}" ${manual[i] ? "checked" : ""}> ${esc(l)}</label>`).join(""));
  }
  $("#checklist").addEventListener("change", (e) => {
    const i = e.target.dataset.m; if (i === undefined) return;
    manual[i] = e.target.checked; sessionStorage.setItem("gcs-check", JSON.stringify(manual));
    ticks.postMessage(manual);
  });
  const ticks = new BroadcastChannel("gcs-check");          // the list may be open in a separate window
  ticks.onmessage = ({ data }) => {
    if (!data || typeof data !== "object") return;
    manual = { ...data }; sessionStorage.setItem("gcs-check", JSON.stringify(manual)); renderChecklist();
  };

  // ================================================================ parameters
  let params = [];
  const shown = (v) => (Number.isInteger(v) ? v : +Number(v).toPrecision(7));          // a bit mask has more than 7 digits
  async function loadParams() {
    try { params = await api("/api/vehicle/params"); renderParams(); } catch (e) { toast(e.message, "err"); }
  }
  function renderParams() {
    const q = $("#param-q").value.trim().toUpperCase();
    const rows = params.filter((p) => !q || p.name.includes(q) || (p.h || "").toUpperCase().includes(q)).slice(0, 400);
    $("#param-list").innerHTML = (params.length ? "" : `<div class="help">${tt("Vehicle not connected or parameters not read.")}</div>`) + rows.map((p) =>
      `<div class="pr"><span title="${esc(p.h || "")}">${esc(p.name)}</span>
        <input type="number" step="any" value="${shown(p.value)}" data-p="${esc(p.name)}" title="${esc([p.u, p.r ? tt("range {r}", { r: p.r }) : ""].filter(Boolean).join(" · "))}">
        <span class="h">${esc(p.h || "")}${p.u ? ` (${esc(p.u)})` : ""}</span></div>`).join("") +
      (rows.length === 400 ? `<div class="help">${tt("Showing the first 400 results — narrow the search.")}</div>` : "");
  }
  $("#param-q").addEventListener("input", renderParams);
  $("#param-reload").onclick = async () => {
    await act(() => api("/api/vehicle/refresh", { method: "POST" }), tt("Parameters re-read from the vehicle"));
    loadParams();
  };
  $("#param-list").addEventListener("input", (e) => e.target.dataset.p && e.target.classList.add("dirty"));
  $("#param-list").addEventListener("change", async (e) => {
    const name = e.target.dataset.p; if (!name) return;
    const old = params.find((x) => x.name === name)?.value, back = () => { e.target.value = shown(old); e.target.classList.remove("dirty"); };
    const raw = e.target.value;
    if (raw.trim() === "" || !Number.isFinite(Number(raw))) { toast(tt("{name}: enter a valid number", { name }), "err"); back(); return; }
    if (!await ask(tt("{name}: {old} → {target}\nWrite to the vehicle?\n(For bulk editing use the PARAMETERS tab at the top.)", { name, old, target: e.target.value }))) {
      return back();
    }
    const r = await act(() => api("/api/vehicle/param", { method: "POST", body: { name, value: Number(e.target.value) } }), tt("{name} written", { name }));
    if (r) { e.target.classList.remove("dirty"); const p = params.find((x) => x.name === name); if (p) p.value = r.value; if (r.warning) toast(r.warning, "err"); } else back();
  });
  let paramsLoadedFor = null;

  // ================================================================ calibration
  const CAL = {
    gyro: [241, [1, 0, 0, 0, 0, 0, 0], tt("Gyro calibration")],
    baro: [241, [0, 0, 1, 0, 0, 0, 0], tt("Barometer calibration")],
    level: [241, [0, 0, 0, 0, 2, 0, 0], tt("Level (AHRS trim) calibration")],
    accel: [241, [0, 0, 0, 0, 1, 0, 0], tt("Accelerometer calibration started")],
    compass: [42424, [0, 1, 1, 0, 0], tt("Compass calibration started — rotate the vehicle in all directions")],
    "compass-cancel": [42426, [0], tt("Compass calibration cancelled")],
  };
  let accelAsked = false;                // the positions stay visible between the start and the first question of the vehicle
  document.querySelectorAll("[data-cal]").forEach((b) => {
    b.onclick = () => {
      const k = b.dataset.cal;
      if (k === "esc") return toast(tt("Radio: calibrate it in the RADIO tab. ESC: DShot needs no calibration. With PWM, remove the propellers, set ESC_CALIBRATION to 3 under PARAMETERS and restart the vehicle with the battery connected."), "ok");
      if (S.st?.armed) return toast(tt("DISARM to calibrate"), "err");
      const [cmd, p, txt] = CAL[k];
      if (cmd === 241 && k !== "accel") toast(tt("Calibrating: do not move the vehicle…"));
      command(cmd, p, txt, 40000);
      if (k === "accel") accelAsked = true;
      renderCalib();
      if (!ws.isVisible("msgs")) ws.setVisible("msgs", true);
    };
  });
  document.querySelectorAll("[data-apos]").forEach((b) => {
    b.onclick = () => command(42429, [Number(b.dataset.apos)], tt("Position {textContent} confirmed", { textContent: b.textContent }));
  });
  function renderCalib() {
    if (!ws.isVisible("calib")) return;
    const { accel, compass = [], compass_started: started } = S.st?.calibration || {}, out = [], next = accel?.position;
    if (next || accel?.result || !S.st?.connected) accelAsked = false;
    $("#accel-pos").classList.toggle("hidden", !next && !accelAsked);
    for (const b of document.querySelectorAll("[data-apos]")) {
      const mine = Number(b.dataset.apos) === next;
      b.classList.toggle("next", mine); b.disabled = !!next && !mine;          // the vehicle refuses any other one
      if (mine) out.push(tt("Accelerometer: next position: {name}. Hold the vehicle still and press the marked button", { name: `<b>${esc(b.textContent)}</b>` }));
    }
    if (accel?.result) out.push(`${tt("Accelerometer result:")} ${accel.result === "success" ? tt("SUCCESS") : `<b class="bad">${tt("FAILED")}</b>`}`);
    for (const c of compass) {
      const n = c.id + 1, ok = c.result === 4;
      if (c.result == null) out.push(tt("Compass {n}: {pct}%", { n, pct: c.pct }) + (c.attempt > 1 ? ` · <b class="bad">${tt("attempt {k}, the one before failed", { k: c.attempt })}</b>` : "") +
        `<div class="bar"><div style="width:${c.pct}%"></div></div>`);
      else out.push(`${tt("Compass {n} result:", { n })} <b class="${ok ? "ok" : "bad"}">${[tt("Not started"), tt("Waiting"), tt("Step 1"), tt("Step 2"), tt("SUCCESS"), tt("FAILED"), tt("Bad orientation"), tt("Bad radius")][c.result] ?? c.result}</b>` +
        ` · fitness ${fmtN(c.fitness, 2)}${ok ? ` · ${c.saved ? tt("stored") : tt("NOT stored")}` : ""}`);
    }
    if (started && !compass.length) out.push(tt("Compass: waiting for the first progress report of the vehicle…"));
    if (compass.length && compass.every((c) => c.result != null)) out.push(tt("The compass calibration has ended. Reboot the autopilot before flying"));
    patch($("#calib-status"), out.join("<br>"));
  }

  // ================================================================ loops
  hooks.resize.graph = () => {};
  return {
    onStatus() {
      renderStatusGrid(); renderServo(); renderChecklist(); renderCalib();
      const key = `${S.st?.connected}|${S.st?.firmware}|${S.st?.params_complete}`;
      if (ws.isVisible("params") && S.st?.connected && S.st?.params_complete && paramsLoadedFor !== key) { paramsLoadedFor = key; loadParams(); }
      const dl = $("#graph-fields");
      if (dl.childElementCount < 10) dl.innerHTML = Object.keys(S.status).map((k) => `<option value="${esc(k)}">`).join("");
    },
    onFrame() {
      const now = performance.now();
      sampleGraph(now);
      if (ws.isVisible("graph")) drawGraph(now);
    },
  };
}
