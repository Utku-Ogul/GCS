// Görüntü birimleri (Ayarlar > Birimler). İçeride her şey SI (m, m/s) kalır ve araca SI gider;
// dönüşüm yalnız ekranda gösterirken ve kullanıcının yazdığı kutudan okurken yapılır.
import { loadJSON, saveJSON } from "./util.js";

export const UNIT_OPTS = {
  alt: { label: "İrtifa", opts: { m: ["m", 1], ft: ["ft", 3.280839895] } },
  dist: { label: "Mesafe", opts: { m: ["m", 1], ft: ["ft", 3.280839895] } },
  speed: { label: "Hız", opts: { ms: ["m/s", 1], kmh: ["km/sa", 3.6], kn: ["knot", 1.943844492], mph: ["mph", 2.236936292] } },
  vs: { label: "Dikey hız", opts: { ms: ["m/s", 1], fpm: ["ft/dk", 196.8503937] } },
};
const DEF = { alt: "m", dist: "m", speed: "ms", vs: "ms" };
const saved = loadJSON("gcs-units", {});
export const U = { ...DEF };
for (const k of Object.keys(DEF)) if (saved && UNIT_OPTS[k].opts[saved[k]]) U[k] = saved[k];

const f = (kind) => UNIT_OPTS[kind].opts[U[kind]][1];
export const label = (kind) => UNIT_OPTS[kind].opts[U[kind]][0];
export const toDisp = (kind, si) => (si === null || si === undefined || !Number.isFinite(Number(si)) ? null : Number(si) * f(kind));
export const toSI = (kind, v) => Number(v) / f(kind);
/** Sayı + birim yok: "12.3" (değer yoksa "—") */
export const fmtU = (kind, si, d = 1) => { const v = toDisp(kind, si); return v === null ? "—" : v.toFixed(d); };
/** Uzun mesafeler km / mi */
export function fmtDist(si, d = 0) {
  if (si === null || si === undefined || !Number.isFinite(Number(si))) return "—";
  if (U.dist === "ft") return si >= 1609.344 ? `${(si / 1609.344).toFixed(2)} mi` : `${(si * 3.280839895).toFixed(d)} ft`;
  return si >= 1000 ? `${(si / 1000).toFixed(2)} km` : `${Number(si).toFixed(d)} m`;
}
/** data-u="alt|dist|speed|vs" kutusundan SI değer */
export const readSI = (el) => toSI(el.dataset.u, el.value);

/** Birim etiketlerini (data-ul) güncelle */
export function applyLabels(root = document) {
  for (const el of root.querySelectorAll("[data-ul]")) el.textContent = label(el.dataset.ul);
}

/** Birim değiştir: data-u kutularındaki değerleri yeni birime çevir, kaydet, haber ver */
export function setUnits(patch) {
  const inputs = [...document.querySelectorAll("input[data-u]")].map((el) => [el, el.value === "" ? null : toSI(el.dataset.u, el.value)]);
  for (const [k, v] of Object.entries(patch)) if (UNIT_OPTS[k]?.opts[v]) U[k] = v;
  saveJSON("gcs-units", U);
  for (const [el, si] of inputs) if (si !== null && Number.isFinite(si)) el.value = +toDisp(el.dataset.u, si).toFixed(2);
  applyLabels();
  window.dispatchEvent(new CustomEvent("gcs-units"));
}

/** Açılışta: HTML'deki varsayılan değerler SI yazılmıştır → seçili birime çevir, etiketleri yaz */
export function initUnits() {
  for (const el of document.querySelectorAll("input[data-u]")) {
    if (el.value !== "") el.value = +toDisp(el.dataset.u, Number(el.value)).toFixed(2);
  }
  applyLabels();
}
