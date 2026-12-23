// LOGS tab (Mission Planner "DataFlash Logs"): list, download, summarise and erase the .bin logs on the vehicle.
import { tt } from "./i18n.js";
import { $, ask, esc } from "./util.js";

const fmtSize = (b) => b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`;
const fmtDur = (sec) => {          // rounded once, before it is split
  if (!Number.isFinite(sec)) return "—";
  const s = Math.round(sec), m = Math.round(s / 60);
  return s < 60 ? `${s} ${tt("s")}` : s < 3600 ? `${Math.floor(s / 60)} ${tt("min")} ${s % 60} ${tt("s")}` : `${Math.floor(m / 60)} ${tt("h")} ${m % 60} ${tt("min")}`;
};
const fmtDate = (t) => t > 1e8 ? new Date(t * 1000).toISOString().replace("T", " ").slice(0, 19) : tt("— (no GPS time)");

export function initLogs(C) {
  const { S, api, toast } = C;
  const L = { list: [], sel: new Set(), busy: false, rate: Number(localStorage.getItem("gcs-log-rate")) || 0, done: new Set() };

  function estRate() {
    if (L.rate > 0) return L.rate;
    const url = S.st?.url || "";
    let baud = 57600;
    try { baud = Number(JSON.parse(localStorage.getItem("gcs-conn") || "{}").baud) || 57600; } catch {}
    if (url.startsWith("/dev/") || /^COM\d/i.test(url)) return 0.8 * baud / 10;   // serial: ~80% efficiency
    return 0;
  }
  function info() {
    const st = S.st || {};
    $("#lg-info").innerHTML = !st.connected ? `<span class="warn">${tt("Vehicle not connected — you can browse previously downloaded logs below.")}</span>`
      : st.armed ? `<span class="warn">${tt("The vehicle is ARMED: ArduPilot only allows log downloads while DISARMED.")}</span>`
      : tt("Logs are downloaded over MAVLink from the vehicle's SD card. This is slow over a telemetry radio (57600) — use a USB cable for large logs.");
    const off = !st.connected || st.armed || L.busy;
    $("#lg-list").disabled = off; $("#lg-erase").disabled = off || !L.list.length;
    $("#lg-dl").disabled = off || !L.sel.size;
  }
  function renderList() {
    const r = estRate();
    $("#lg-body").innerHTML = L.list.length ? L.list.map((e) => `<tr class="${L.done.has(e.id) ? "dl" : ""}">
        <td><input type="checkbox" data-id="${e.id}" ${L.sel.has(e.id) ? "checked" : ""}></td><td>${e.id}</td>
        <td>${esc(fmtDate(e.time_utc))}</td><td>${fmtSize(e.size)}</td><td>${r ? fmtDur(e.size / r) : "—"}</td></tr>`).join("")
      : `<tr><td colspan="5" class="help">${tt("No logs on the vehicle.")}</td></tr>`;
    $("#lg-all").checked = L.list.length > 0 && L.sel.size === L.list.length;
    info();
  }

  async function loadList() {
    L.busy = true; info();
    try {
      const r = await api("/api/vehicle/logs", { timeout: 30000 });
      L.list = r.result; L.sel = new Set([...L.sel].filter((id) => L.list.some((e) => e.id === id)));
      renderList();
    } catch (e) { toast(e.message, "err"); } finally { L.busy = false; info(); }
  }

  async function loadFiles() {
    try {
      const fs = await api("/api/logs/files");
      $("#lg-files").innerHTML = fs.length ? fs.map((f) => `<div class="lf"><span title="${esc(f.name)}">${esc(f.name)}</span>
          <small>${fmtSize(f.size)}</small><button class="ghost small" data-sum="${esc(f.name)}">${tt("Summary")}</button>
          <a href="/api/logs/files/${encodeURIComponent(f.name)}" download="${esc(f.name)}">${tt("Download")}</a></div>`).join("")
        : `<div class="help">${tt("No logs downloaded yet.")}</div>`;
    } catch (e) { toast(e.message, "err"); }
  }

  function showSummary(name, s) {
    if (s.error) { $("#lg-summary").innerHTML = `<b>${esc(name)}</b><p class="bad">${esc(s.error)}</p>`; return; }
    const v = s.vibe_max || [0, 0, 0], hiVib = Math.max(...v) > 30;
    const row = (k, val, bad) => `<dt>${k}</dt><dd class="${bad ? "bad" : ""}">${val}</dd>`;
    $("#lg-summary").innerHTML = `<b>${esc(name)}</b>
      <dl>${row(tt("Vehicle"), esc(s.vehicle || "—"))}${row(tt("Duration"), fmtDur(s.duration_s))}
        ${row(tt("Highest altitude"), s.max_alt_m == null ? "—" : `${s.max_alt_m} m`)}
        ${row(tt("Lowest voltage"), s.min_voltage == null ? "—" : `${s.min_voltage} V`)}
        ${row(tt("Highest current"), s.max_current == null ? "—" : `${s.max_current} A`)}
        ${row(tt("Consumed"), s.used_mah == null ? "—" : `${s.used_mah} mAh`)}
        ${(s.batteries || []).slice(1).map((b) => row(tt("Battery {n}", { n: b.n }), [b.min_voltage == null ? null : `${tt("lowest")} ${b.min_voltage} V`, b.max_current == null ? null : `${tt("highest")} ${b.max_current} A`,
          b.used_mah == null ? null : `${b.used_mah} mAh`].filter(Boolean).join(" · ") || "—")).join("")}
        ${row(tt("Most satellites"), s.max_sats || "—", s.max_sats && s.max_sats < 8)}
        ${row(tt("Vibration (X/Y/Z)"), `${v.join(" / ")} m/s²`, hiVib)}${row(tt("IMU clipping"), s.clip, s.clip > 0)}
        ${row(tt("Modes"), esc((s.modes || []).join(" → ") || "—"))}</dl>
      ${(s.notes || []).length ? `<ul>${s.notes.map((n) => `<li class="bad">${esc(n)}</li>`).join("")}</ul>` : ""}
      ${(s.errors || []).length ? `<p><b>${tt("Errors (ERR)")}</b></p><ul>${s.errors.map((x) => `<li class="bad">${esc(x)}</li>`).join("")}</ul>` : ""}
      ${(s.messages || []).length ? `<p><b>${tt("Notable messages")}</b></p><ul>${s.messages.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}`;
  }

  async function downloadSelected() {
    const ids = L.list.filter((e) => L.sel.has(e.id)).map((e) => e.id);
    if (!ids.length) return;
    const total = L.list.filter((e) => L.sel.has(e.id)).reduce((a, e) => a + e.size, 0);
    const r = estRate();
    if (r && total / r > 600 && !await ask(tt("The selected logs are {total}; over this link it takes about {r}. Continue?", { total: fmtSize(total), r: fmtDur(total / r) }))) return;
    await transfers(ids.length, ids.entries());
  }

  /** Runs the downloads one after the other. running: a download that is already going on in the server */
  async function transfers(n, list, running = null) {
    L.busy = true; info();
    $("#lg-progress").classList.remove("hidden"); $("#lg-cancel").classList.remove("hidden");
    try {
      for (const [k, id] of list) {
        let job = running || await api("/api/vehicle/logs/download", { method: "POST", body: { id } });
        while (job.state === "running") {
          await new Promise((res) => setTimeout(res, 500));
          job = await api(`/api/vehicle/logs/jobs/${job.id}`);
          const pct = job.total ? (100 * job.done) / job.total : 0;
          $("#lg-bar").style.width = `${pct}%`;
          $("#lg-ptext").textContent = tt("Log {id} ({k}/{ids}): {done} / {total} · {rate}/s", { id, k: k + 1, ids: n, done: fmtSize(job.done), total: fmtSize(job.total), rate: fmtSize(job.rate) })
            + (job.rate > 0 ? ` · ${tt("{t} left", { t: fmtDur((job.total - job.done) / job.rate) })}` : "");
        }
        if (job.state === "cancelled") { toast(tt("Download stopped"), "err"); break; }
        if (job.state !== "done") throw new Error(job.error || tt("Download failed"));
        if (job.rate > 0) { L.rate = job.rate; localStorage.setItem("gcs-log-rate", String(Math.round(job.rate))); }
        L.done.add(id); L.sel.delete(id);
        await loadFiles();
        showSummary(job.file, job.summary || {});
        toast(tt("Log {id} downloaded: {file}", { id, file: job.file }), "ok");
      }
    } catch (e) { toast(e.message, "err"); }
    finally {
      L.busy = false;
      $("#lg-progress").classList.add("hidden"); $("#lg-cancel").classList.add("hidden");
      renderList();
    }
  }

  /** After a reload of the page: the download goes on in the server, so its progress and "Stop" have to come back */
  async function resume() {
    try {
      const [job] = await api("/api/vehicle/logs/jobs");
      if (job && !L.busy) await transfers(1, [[0, job.log_id]], job);
    } catch {}
  }

  $("#lg-list").onclick = loadList;
  $("#lg-dl").onclick = downloadSelected;
  $("#lg-cancel").onclick = () => api("/api/vehicle/logs/cancel", { method: "POST" }).catch((e) => toast(e.message, "err"));
  $("#lg-files-reload").onclick = loadFiles;
  $("#lg-erase").onclick = async () => {
    if (!await ask(tt("ALL {list} logs on the vehicle will be permanently erased. This cannot be undone.\n\nHave you downloaded the important ones? Erase?", { list: L.list.length }))) return;
    L.busy = true; info();
    try {
      const r = await api("/api/vehicle/logs/erase", { method: "POST", body: { confirm: true }, timeout: 60000 });
      toast(r.result ? tt("{result} logs are still on the vehicle after erasing", { result: r.result }) : tt("Logs on the vehicle erased"), r.result ? "err" : "ok");
      L.sel.clear(); L.done.clear();
    } catch (e) { toast(e.message, "err"); }
    finally { L.busy = false; }
    await loadList();
  };
  $("#lg-body").addEventListener("change", (e) => {
    const id = Number(e.target.dataset.id); if (!Number.isFinite(id)) return;
    e.target.checked ? L.sel.add(id) : L.sel.delete(id); renderList();
  });
  $("#lg-all").onchange = (e) => { L.sel = e.target.checked ? new Set(L.list.map((x) => x.id)) : new Set(); renderList(); };
  $("#lg-files").addEventListener("click", async (e) => {
    const name = e.target.dataset.sum; if (!name) return;
    $("#lg-summary").textContent = tt("Creating summary…");
    try { showSummary(name, await api(`/api/logs/files/${encodeURIComponent(name)}/summary`, { timeout: 120000 })); }
    catch (err) { $("#lg-summary").innerHTML = `<p class="bad">${esc(err.message)}</p>`; }
  });

  let shownFor = null;
  function autoList() {   // read the list once when the link is (re-)established while the tab is open
    const key = `${S.st?.connected}|${S.st?.firmware}`;
    if (S.st?.connected && !S.st?.armed && shownFor !== key && !L.busy) { shownFor = key; resume().then(loadList); }
  }
  return {
    onTelemetry() { info(); autoList(); },
    show() { info(); loadFiles(); autoList(); C.hooks.recordings?.(); },
  };
}
