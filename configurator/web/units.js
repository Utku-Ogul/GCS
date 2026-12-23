// Display units (Settings > Units). Everything stays in SI (m, m/s) internally and SI is sent to the vehicle;
// the conversion happens only when showing a value and when reading a box the user typed in.
import { tt } from "./i18n.js";
import { loadJSON, saveJSON } from "./util.js";

export const UNIT_OPTS = {
  alt: { label: tt("Altitude"), opts: { m: ["m", 1], ft: ["ft", 3.280839895] } },
  dist: { label: tt("Distance"), opts: { m: ["m", 1], ft: ["ft", 3.280839895] } },
  speed: { label: tt("Speed"), opts: { ms: ["m/s", 1], kmh: [tt("km/h"), 3.6], kn: ["knot", 1.943844492], mph: ["mph", 2.236936292] } },
  vs: { label: tt("Vertical speed"), opts: { ms: ["m/s", 1], fpm: [tt("ft/min"), 196.8503937] } },
};
const DEF = { alt: "m", dist: "m", speed: "ms", vs: "ms" };
const saved = loadJSON("gcs-units", {});
export const U = { ...DEF };
for (const k of Object.keys(DEF)) if (saved && Object.hasOwn(UNIT_OPTS[k].opts, saved[k])) U[k] = saved[k];

const f = (kind) => UNIT_OPTS[kind].opts[U[kind]][1];
export const label = (kind) => UNIT_OPTS[kind].opts[U[kind]][0];
export const toDisp = (kind, si) => (si === null || si === undefined || !Number.isFinite(Number(si)) ? null : Number(si) * f(kind));
/** Telemetry values that are shown in the chosen units */
export const KIND = { alt: "alt", alt_amsl: "alt", groundspeed: "speed", airspeed: "speed", climb: "vs", home_dist: "dist", wp_dist: "dist" };
export const toSI = (kind, v) => Number(v) / f(kind);
/** Number without unit: "12.3" ("—" if there is no value) */
export const fmtU = (kind, si, d = 1) => { const v = toDisp(kind, si); return v === null ? "—" : v.toFixed(d); };
/** Long distances in km / mi */
export function fmtDist(si, d = 0) {
  if (si === null || si === undefined || !Number.isFinite(Number(si))) return "—";
  if (U.dist === "ft") return si >= 1609.344 ? `${(si / 1609.344).toFixed(2)} mi` : `${(si * 3.280839895).toFixed(d)} ft`;
  return si >= 1000 ? `${(si / 1000).toFixed(2)} km` : `${Number(si).toFixed(d)} m`;
}
/** SI value from a data-u="alt|dist|speed|vs" box */
export const readSI = (el) => toSI(el.dataset.u, el.value);

/** Update the unit labels (data-ul) */
export function applyLabels(root = document) {
  for (const el of root.querySelectorAll("[data-ul]")) el.textContent = label(el.dataset.ul);
}

/** Change a unit: convert the values in the data-u boxes, save, notify */
export function setUnits(patch) {
  const inputs = [...document.querySelectorAll("input[data-u]")].map((el) => [el, el.value === "" ? null : toSI(el.dataset.u, el.value)]);
  for (const [k, v] of Object.entries(patch)) if (Object.hasOwn(UNIT_OPTS, k) && Object.hasOwn(UNIT_OPTS[k].opts, v)) U[k] = v;
  saveJSON("gcs-units", U);
  for (const [el, si] of inputs) if (si !== null && Number.isFinite(si)) el.value = +toDisp(el.dataset.u, si).toFixed(2);
  applyLabels();
  window.dispatchEvent(new CustomEvent("gcs-units"));
}

/** At start-up: the default values in the HTML are SI → convert to the selected unit and write the labels */
export function initUnits() {
  for (const el of document.querySelectorAll("input[data-u]")) {
    if (el.value !== "") el.value = +toDisp(el.dataset.u, Number(el.value)).toFixed(2);
  }
  applyLabels();
}
