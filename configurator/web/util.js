import { LANG, N_, tt } from "./i18n.js";
export const $ = (s, el = document) => el.querySelector(s);
export const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
// hide float32 noise (16.799999 -> 16.8)
export const fmt = (v) => (v === null || v === undefined ? "—" : Number.isInteger(v) ? String(v) : String(Number(Number(v).toPrecision(6))));

// The flight screen reports the state the operator currently sees (the server rejects commands given on a stale view)
let viewState = null;
export function setViewState(fn) { viewState = fn; }

// Corrupt/missing localStorage data must not crash the application
export function loadJSON(key, fallback) {
  try {
    const v = JSON.parse(localStorage.getItem(key) ?? "null");
    return v ?? fallback;
  } catch {
    console.warn(`${key} is corrupt, using the default`);
    return fallback;
  }
}
export function saveJSON(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); return true; }
  catch (e) { console.warn(`${key} could not be saved: ${e.name}`); return false; }
}

const SHOWN = { attitude: N_("attitude"), position: N_("position and altitude"), speed: N_("speed"), gps: "GPS", ekf: "EKF", battery: N_("battery") };
/** Values that stopped although the vehicle is connected ({ what, age, picture }), or null. missing: those that never came instead.
    picture: the horizon or the position stands still. */
export function oldValues(st, missing = false) {
  const all = Object.entries(st?.connected && !st.replay ? st.silent || {} : {}).filter(([k, s]) => SHOWN[k] && (s == null) === missing);
  return all.length ? { what: all.map(([k]) => tt(SHOWN[k])).join(", "), age: Math.max(...all.map(([, s]) => s ?? 0)), picture: all.some(([k]) => k === "attitude" || k === "position") } : null;
}

// This page came from the observer door: read only, admitted with an access code
export const OBSERVER = document.body.dataset.observer === "1";
let observerSession = null;
try { observerSession = sessionStorage.getItem("gcs-observer"); } catch {}
export function setObserverSession(v) { observerSession = v; try { sessionStorage.setItem("gcs-observer", v); } catch {} }

// Secret id of this browser: control belongs to it, and all its tabs share it
const CLIENT = (() => {
  let v = loadJSON("gcs-client", null);
  if (typeof v !== "string" || !/^[\w-]{16,64}$/.test(v)) {
    v = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
    saveJSON("gcs-client", v);
  }
  return v;
})();
export const operatorName = () => String(loadJSON("gcs-name", "") || "").slice(0, 40).replace(/\p{Surrogate}/gu, "");       // no half emoji: it cannot be encoded

export async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", "X-GCS-Request": "1", "X-GCS-Lang": LANG, "X-GCS-Name": encodeURIComponent(operatorName()) };
  if (!OBSERVER) headers["X-GCS-Client"] = CLIENT;
  else if (observerSession) headers["X-GCS-Observer"] = observerSession;
  if (viewState && opts.method && opts.method !== "GET") {
    const v = await viewState(path);
    if (v?.mode) headers["X-GCS-Seen-Mode"] = v.mode;
    if (v?.ageMs != null) headers["X-GCS-Seen-Age-Ms"] = String(Math.round(v.ageMs));
  }
  const res = await fetch(path, { ...opts, headers: { ...headers, ...(opts.headers || {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined, signal: opts.signal ?? AbortSignal.timeout(opts.timeout ?? 15000) });
  if (!res.ok) {
    if (res.status === 423 || (OBSERVER && res.status === 401)) window.dispatchEvent(new CustomEvent("gcs-refused", { detail: res.status }));
    let detail = res.statusText;
    try { detail = (await res.json()).detail; } catch {}
    // If the server says "confirmation needed", ask the operator and retry once with confirm:true
    if (detail && typeof detail === "object" && detail.need_confirm && !opts._confirmed && opts.method) {
      if (await ask(tt("{msg}\n\nContinue anyway?", { msg: detail.msg }))) {
        const body = { ...(opts.body || {}), confirm: true };
        const url = opts.method === "DELETE" ? path + (path.includes("?") ? "&" : "?") + "confirm=true" : path;
        return api(url, { ...opts, body: opts.method === "DELETE" ? undefined : body, _confirmed: true });
      }
      throw new Error(tt("Cancelled: {msg}", { msg: detail.msg }));
    }
    // Pydantic 422: [{loc:[..., "field"], msg}] → readable text (#18)
    if (Array.isArray(detail)) detail = detail.map((d) => `${(d.loc || []).filter((x) => x !== "body").join(".")}: ${d.msg}`).join("; ");
    throw Object.assign(new Error(typeof detail === "string" ? detail : detail?.msg || JSON.stringify(detail)), { status: res.status });
  }
  const ct = res.headers.get("content-type") || "";
  return ct.includes("json") ? res.json() : res.text();
}

/** setInterval that also works while the page is minimised or behind another tab. There Chrome runs the normal one only once a minute after
    five minutes: the server would believe that the operator has left, and the GCS failsafe would end the flight. */
export function every(ms, fn) {
  try {
    const w = new Worker("/ticker.js");
    w.onmessage = () => fn();
    let normal = null;
    w.onerror = () => { normal ??= setInterval(fn, ms); };
    w.postMessage(ms);
  } catch { setInterval(fn, ms); }
}

// ---------------------------------------------------------------- questions
// The confirm() and prompt() of the browser stop the whole page: no telemetry, no heartbeat for the GCS failsafe, and a browser can
// switch them off for a page. These are drawn in the page, which goes on meanwhile.
let questionHook = null;
/** fn() is called when a question opens, the function it returns when it is answered (right before the asking code goes on). */
export function setQuestionHook(fn) { questionHook = fn; }

function question(text, { input = null, cancel = true } = {}) {
  return new Promise((resolve) => {
    const answered = questionHook?.();
    const d = document.createElement("dialog");
    d.className = "ask";
    d.innerHTML = `<form method="dialog"><p>${esc(text)}</p>${input === null ? "" : `<input type="text" autocomplete="off" spellcheck="false">`}
      <div class="ask-act">${cancel ? `<button type="button" class="ghost" value="">${esc(tt("Cancel"))}</button>` : ""}<button class="primary" value="ok">${esc(tt("OK"))}</button></div></form>`;
    document.body.append(d);
    const box = $("input", d), no = $("button.ghost", d);
    if (box) box.value = input;
    if (no) no.onclick = () => d.close("");
    d.addEventListener("cancel", () => { d.returnValue = ""; });
    d.addEventListener("close", () => {
      const ok = d.returnValue === "ok";
      d.remove(); answered?.();
      resolve(box ? (ok ? box.value : null) : ok);
    });
    d.showModal();
    if (box) { box.focus(); box.select(); } else (no || $("button", d)).focus();      // Enter alone never agrees to anything
  });
}
/** Yes or no: true only for OK. */
export const ask = (text) => question(text);
/** A line of text, null if cancelled. */
export const askText = (text, value = "") => question(text, { input: String(value) });
/** Shows a text until it is closed. */
export const tell = (text) => question(text, { cancel: false });

// ---------------------------------------------------------------- live lists
function morph(from, to) {
  const old = [...from.childNodes], now = [...to.childNodes];
  now.forEach((n, i) => {
    const o = old[i];
    if (!o) return from.appendChild(n);
    if (o.nodeName !== n.nodeName) return o.replaceWith(n);
    if (n.nodeType !== 1) { if (o.data !== n.data) o.data = n.data; return; }
    for (const { name } of [...o.attributes]) if (!n.hasAttribute(name)) o.removeAttribute(name);
    for (const { name, value } of [...n.attributes]) if (o.getAttribute(name) !== value) o.setAttribute(name, value);
    morph(o, n);
    if (o.matches("input[type=checkbox], input[type=radio]")) o.checked = n.checked;
    else if (o.matches("input, select, textarea") && o !== document.activeElement && o.value !== n.value) o.value = n.value;
  });
  for (const o of old.slice(now.length)) o.remove();
}
/** Like innerHTML = html, but what is already there stays: a click, a selected text or a box in use survives the next telemetry. */
export function patch(el, html) {
  const t = document.createElement("template");
  t.innerHTML = html;
  morph(el, t.content);
}

/** Local time for a file name: 20261223-141530 */
export function fileTime(d = new Date()) {
  const two = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}${two(d.getMonth() + 1)}${two(d.getDate())}-${two(d.getHours())}${two(d.getMinutes())}${two(d.getSeconds())}`;
}

export function download(name, text) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}
