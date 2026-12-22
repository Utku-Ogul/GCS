// Panels in windows of their own, for a second monitor. A separate window is the same page opened with ?window=<name>: it asks the
// server itself and shows only its panels. The windows find each other through a BroadcastChannel and share the list in localStorage.
import { tt } from "./i18n.js";
import { esc, loadJSON, saveJSON } from "./util.js";
import { SHARED, assign, cleanStore, placed, release, tile } from "./winstore.js";

const KEY = "gcs-windows", RECT_KEY = "gcs-windows-rect";
const SIZE = { hud: [640, 520], quick: [520, 420], actions: [480, 560], map: [1000, 760], camera: [960, 600], [SHARED]: [1100, 760] };
const name = new URLSearchParams(location.search).get("window");
/** Name of this separate window, null on the main screen */
export const POPUP = name && /^[a-z]{2,20}$/.test(name) ? name : null;
if (POPUP) document.body.classList.add("popup");

const hadOpener = POPUP && !!window.opener;
/** A separate window belongs to the flight screen that opened it. Alone it does not count as "somebody is at the controls": otherwise
    a forgotten window would keep the heartbeat alive and the vehicle would not notice that its operator has gone. */
export function mainAlive() {
  if (!POPUP) return true;
  try { return !!window.opener && !window.opener.closed && window.opener.location.origin === location.origin; } catch { return false; }
}

const channel = new BroadcastChannel("gcs-windows");
const num = (v, min, max) => Number.isFinite(v) && v >= min && v <= max;
function savedRect(key) {
  const r = loadJSON(RECT_KEY, {})?.[key];
  return r && num(r.x, -20000, 20000) && num(r.y, -20000, 20000) && num(r.w, 150, 10000) && num(r.h, 100, 10000) ? r : null;
}

/** onOut(id, away): a panel left the main screen or came back */
export function initWindows({ ws, defs, toast, onOut }) {
  const known = Object.keys(defs);
  const read = () => cleanStore(loadJSON(KEY, {}), known);
  const write = (s) => saveJSON(KEY, s);
  return POPUP ? popupSide({ ws, defs, read, write }) : mainSide({ ws, defs, toast, onOut, read, write });
}

function mainSide({ ws, defs, toast, onOut, read, write }) {
  const open = new Map(), handles = {};          // open: window name -> number of unanswered calls
  const sync = () => {
    const before = ws.out, now = placed(read(), open);
    ws.setOut(now);
    for (const id of Object.keys(defs)) if (!before[id] !== !now[id]) onOut(id, !!now[id]);
  };
  channel.onmessage = ({ data }) => {
    if (data?.here) { open.set(data.here, 0); sync(); }
    if (data?.bye) { open.delete(data.bye); sync(); }
  };
  addEventListener("storage", (e) => { if (e.key === KEY) sync(); });
  const call = () => channel.postMessage({ who: 1 });
  call();
  setInterval(() => {                            // a window that crashed says no goodbye
    for (const [k, missed] of open) {
      if (handles[k]?.closed || missed >= 3) { open.delete(k); delete handles[k]; sync(); } else open.set(k, missed + 1);
    }
    call();
  }, 2000);

  function focus(key) { handles[key] && !handles[key].closed ? handles[key].focus() : channel.postMessage({ focus: key }); }

  function show(key, ids) {
    const before = read();
    write(assign(before, key, ids));
    for (const id of ids) ws.reserve(id);        // it comes back visible, and its place can be used meanwhile
    if (open.has(key)) { sync(); return focus(key); }
    // Another monitor needs a permission of the browser. It is asked for with the same click, before the window uses that click up.
    const screens = window.screen.isExtended && window.getScreenDetails ? window.getScreenDetails().catch(() => null) : null;
    const [w, h] = SIZE[key] || [520, 480], r = savedRect(key) || { x: screenX + 80, y: screenY + 80, w, h };
    const win = window.open(`${location.pathname}?window=${key}`, `gcs-${key}`, `popup,width=${r.w},height=${r.h},left=${r.x},top=${r.y}`);
    if (!win) { write(before); return toast(tt("The browser blocked the window. Allow pop-ups for this address and try again."), "err"); }
    handles[key] = win;
    open.set(key, 0);
    sync();
    screens?.then((d) => {
      if (!d || win.closed) return;
      const other = d.screens.find((s) => s !== d.currentScreen), kept = savedRect(key);
      if (kept) win.moveTo(kept.x, kept.y);
      else if (other) win.moveTo(other.availLeft + Math.max(0, (other.availWidth - w) / 2), other.availTop + Math.max(0, (other.availHeight - h) / 2));
    });
  }

  const W = {
    detach: (id) => show(id, [id]),
    share: (id) => show(SHARED, [...(open.has(SHARED) ? read()[SHARED] || [] : []), id]),
    back: (ids) => { write(release(read(), ids)); sync(); },
    focus: (id) => focus(ws.out[id]),
    /** Entries for the Panels menu */
    menuHtml: () => {
      const last = !open.has(SHARED) && read()[SHARED];
      const away = Object.keys(ws.out);
      if (!last && !away.length) return "";
      return `<div class="sep"></div><div class="h">${tt("Separate windows")}</div>` +
        (last ? `<button data-w="again">⧉ ${tt("Open again: {panels}", { panels: esc(last.map((id) => defs[id].title).join(", ")) })}</button>` : "") +
        (away.length ? `<button data-w="all">↩ ${tt("Bring all back")}</button>` : "");
    },
    menuClick: (w) => { if (w === "again") show(SHARED, read()[SHARED]); if (w === "all") W.back(Object.keys(ws.out)); },
  };
  ws.windows = W;
  return W;
}

function popupSide({ ws, defs, read, write }) {
  const here = () => channel.postMessage({ here: POPUP });
  const refresh = () => {
    const ids = read()[POPUP] || [];
    if (!ids.length) { window.close(); location.replace(location.pathname); return; }      // nothing left to show
    ws.setPanels(ids, tile);
    document.title = `${ids.map((id) => defs[id].title).join(", ")} — GCS`;
  };
  ws.windows = {
    back: (ids) => { write(release(read(), ids)); refresh(); },
    focus: () => {},
  };
  channel.onmessage = ({ data }) => {
    if (data?.who) here();
    if (data?.focus === POPUP) window.focus();
  };
  addEventListener("storage", (e) => {
    if (e.key === KEY) refresh();
    if (e.key === "gcs-lang") location.reload();
  });
  addEventListener("pagehide", () => channel.postMessage({ bye: POPUP }));
  addEventListener("pageshow", here);
  let last = "";
  setInterval(() => {
    if (hadOpener && !mainAlive()) return window.close();
    if (document.fullscreenElement) return;
    const r = { x: screenX, y: screenY, w: innerWidth, h: innerHeight };
    if (JSON.stringify(r) !== last) { last = JSON.stringify(r); saveJSON(RECT_KEY, { ...loadJSON(RECT_KEY, {}), [POPUP]: r }); }
  }, 1000);
  refresh();
  here();
  return ws.windows;
}
