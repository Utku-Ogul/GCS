import { tt } from "./i18n.js";
import { LANG } from "./i18n.js";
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
      if (window.confirm(tt("{msg}\n\nContinue anyway?", { msg: detail.msg }))) {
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

export function download(name, text) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}
