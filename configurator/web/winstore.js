// Which panel is in which separate window. Pure functions without page access, so that they can be tested on their own.
export const SHARED = "shared";          // the window that holds several panels; every other window is named after its only panel

/** The stored value may be damaged or written by hand: keep only known panels, each in one window. */
export function cleanStore(v, known) {
  const out = {}, used = new Set();
  if (!v || typeof v !== "object" || Array.isArray(v)) return out;
  for (const key of [SHARED, ...known]) {
    const ids = Object.hasOwn(v, key) && Array.isArray(v[key]) ? v[key] : [];
    const good = [...new Set(ids)].filter((id) => known.includes(id) && !used.has(id) && (key === SHARED || id === key));
    good.forEach((id) => used.add(id));
    if (good.length) out[key] = good;
  }
  return out;
}

/** Put panels into a window; they leave the window they were in. */
export function assign(store, key, ids) {
  const out = release(store, ids);
  out[key] = ids.length ? [...new Set(ids)] : [];
  if (!out[key].length) delete out[key];
  return out;
}

export function release(store, ids) {
  const out = {};
  for (const [k, list] of Object.entries(store)) {
    const rest = list.filter((id) => !ids.includes(id));
    if (rest.length) out[k] = rest;
  }
  return out;
}

/** {panel: window} for the windows that are open now */
export function placed(store, open) {
  const out = {};
  for (const [k, list] of Object.entries(store)) if (open.has(k)) for (const id of list) out[id] = k;
  return out;
}

/** Fill a window with its panels: one fills it, more are laid out in rows; a short last row is stretched. */
export function tile(ids) {
  if (ids.length === 1) return { [ids[0]]: { mode: "bg" } };
  const cols = Math.ceil(Math.sqrt(ids.length)), rows = Math.ceil(ids.length / cols), out = {};
  ids.forEach((id, i) => {
    const r = Math.floor(i / cols), inRow = r === rows - 1 ? ids.length - r * cols : cols;
    out[id] = { x: (i % cols) / inRow, y: r / rows, w: 1 / inRow, h: 1 / rows, op: 1 };
  });
  return out;
}
