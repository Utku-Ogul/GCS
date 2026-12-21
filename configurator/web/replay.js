// Telemetry recordings (.tlog): list on the Logs tab, and the playback bar shown on every tab while a recording is open.
import { tt } from "./i18n.js";
import { $, api, esc } from "./util.js";

const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

export function initReplay({ S, toast, onOpen }) {
  const bar = $("#replay-bar");
  let dragging = false;

  async function call(path, body) {
    try { const r = await api(path, { method: "POST", body, timeout: 60000 }); return r; }
    catch (e) { toast(e.message, "err"); return null; }
  }
  const control = (action, value) => call("/api/replay/control", value === undefined ? { action } : { action, value });

  async function list() {
    let fs = [];
    try { fs = await api("/api/replay/files"); } catch (e) { toast(e.message, "err"); }
    $("#rp-files").innerHTML = fs.length ? fs.map((f) => `<div class="lf"><span title="${esc(f.name)}">${esc(f.name)}</span><small>${(f.size / 1048576).toFixed(1)} MB</small>
        <button class="ghost small" data-play="${esc(f.name)}">▶ ${tt("Play")}</button><button class="ghost small danger" data-del="${esc(f.name)}" title="${tt("Delete")}">✕</button></div>`).join("")
      : `<div class="help">${tt("No recordings yet. Every connection is recorded unless it is switched off under Settings > Security.")}</div>`;
  }
  $("#rp-reload").onclick = list;
  $("#rp-files").addEventListener("click", async (e) => {
    const { play, del } = e.target.dataset;
    if (play && await call("/api/replay/open", { name: play })) { onOpen(); await control("play"); }
    if (del) { try { await api(`/api/replay/files/${encodeURIComponent(del)}`, { method: "DELETE" }); } catch (err) { toast(err.message, "err"); } list(); }
  });

  bar.innerHTML = `<b class="rp-mark">${tt("REPLAY")}</b><span id="rp-name"></span><button id="rp-play" class="small">▶</button>
    <input type="range" id="rp-pos" min="0" step="0.1" value="0" aria-label="${tt("Position")}"><span id="rp-time"></span>
    <select id="rp-speed" title="${tt("Speed")}">${[0.5, 1, 2, 5, 10, 20].map((x) => `<option value="${x}">${x}×</option>`).join("")}</select>
    <button id="rp-stop" class="ghost small">${tt("Close recording")}</button>`;
  $("#rp-play").onclick = () => control(S.st?.replay?.playing ? "pause" : "play");
  $("#rp-stop").onclick = async () => { await control("stop"); onOpen(); };
  $("#rp-speed").onchange = (e) => control("speed", Number(e.target.value));
  $("#rp-pos").addEventListener("input", () => { dragging = true; });
  $("#rp-pos").addEventListener("change", async (e) => { onOpen(); try { await control("seek", Number(e.target.value)); } finally { dragging = false; } });

  return {
    list,
    onTelemetry() {
      const r = S.st?.replay;
      bar.hidden = !r;
      document.body.classList.toggle("replay", !!r);
      if (!r) return;
      $("#rp-name").textContent = `${r.file} · ${new Date(r.time * 1000).toLocaleString()}`;
      $("#rp-play").textContent = r.playing ? "⏸" : "▶";
      $("#rp-pos").max = r.duration;
      if (!dragging) $("#rp-pos").value = r.position;
      $("#rp-time").textContent = `${clock(r.position)} / ${clock(r.duration)}`;
      if (document.activeElement !== $("#rp-speed")) $("#rp-speed").value = String(r.speed);
    },
  };
}
