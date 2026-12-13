export const $ = (s, el = document) => el.querySelector(s);
export const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
// float32 gürültüsünü gizle (16.799999 -> 16.8)
export const fmt = (v) => (v === null || v === undefined ? "—" : Number.isInteger(v) ? String(v) : String(Number(Number(v).toPrecision(6))));

// Uçuş ekranı, operatörün o an gördüğü durumu bildirir (sunucu bayat görüntüyle verilen komutu reddeder)
let viewState = null;
export function setViewState(fn) { viewState = fn; }

// Bozuk/eksik localStorage verisi uygulamayı çökertmesin
export function loadJSON(key, fallback) {
  try {
    const v = JSON.parse(localStorage.getItem(key) ?? "null");
    return v ?? fallback;
  } catch {
    console.warn(`${key} bozuk, varsayılan kullanılıyor`);
    return fallback;
  }
}
export function saveJSON(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); return true; }
  catch (e) { console.warn(`${key} kaydedilemedi: ${e.name}`); return false; }
}

export async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", "X-GCS-Request": "1" };
  if (viewState && opts.method && opts.method !== "GET") {
    const v = viewState();
    if (v?.mode) headers["X-GCS-Seen-Mode"] = v.mode;
    if (v?.ageMs != null) headers["X-GCS-Seen-Age-Ms"] = String(Math.round(v.ageMs));
  }
  const res = await fetch(path, { ...opts, headers: { ...headers, ...(opts.headers || {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined, signal: opts.signal ?? AbortSignal.timeout(opts.timeout ?? 15000) });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail; } catch {}
    // Sunucu "onay gerekli" dediyse operatöre sor, evet derse confirm:true ile bir kez tekrar dene
    if (detail && typeof detail === "object" && detail.need_confirm && !opts._confirmed && opts.method) {
      if (window.confirm(`${detail.msg}\n\nYine de devam edilsin mi?`)) {
        const body = { ...(opts.body || {}), confirm: true };
        const url = opts.method === "DELETE" ? path + (path.includes("?") ? "&" : "?") + "confirm=true" : path;
        return api(url, { ...opts, body: opts.method === "DELETE" ? undefined : body, _confirmed: true });
      }
      throw new Error(`İptal edildi: ${detail.msg}`);
    }
    // Pydantic 422: [{loc:[..., "alan"], msg}] → okunur metin (#18)
    if (Array.isArray(detail)) detail = detail.map((d) => `${(d.loc || []).filter((x) => x !== "body").join(".")}: ${d.msg}`).join("; ");
    throw new Error(typeof detail === "string" ? detail : detail?.msg || JSON.stringify(detail));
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
