// Drag-and-drop window area: every window can be moved, resized, made transparent,
// pinned to a corner or sent to the background (full screen). The layout is stored in localStorage.
import { N_, tt } from "./i18n.js";
import { esc, loadJSON, saveJSON } from "./util.js";

const KEY = "gcs-fly-layout-v1", LOCK_KEY = "gcs-layout-lock";
const SNAP = 16;          // edge snapping distance (px)
const $src = () => document.getElementById("panel-src");      // panels that are in no window
const MIN_W = 160, MIN_H = 90;
const CLICK = 6;          // px: a shorter movement of the full-screen panel is a click, not a drag

export const PRESETS = {
  [N_("Main map")]: {
    map: { mode: "bg" },
    hud: { x: .01, y: .02, w: .28, h: .36, op: 1, pin: 1 },
    quick: { x: .01, y: .39, w: .28, h: .23, op: .92 },
    actions: { x: .01, y: .63, w: .28, h: .36, op: .92 },
    camera: { x: .70, y: .02, w: .29, h: .30, op: 1 },
    msgs: { x: .70, y: .74, w: .29, h: .24, op: .85, hidden: true },
  },
  [N_("Main camera")]: {
    camera: { mode: "bg" },
    hud: { x: .30, y: .15, w: .40, h: .55, op: 1, clear: true, pin: 1 },
    map: { x: .74, y: .66, w: .25, h: .32, op: .95 },
    quick: { x: .01, y: .02, w: .26, h: .26, op: .75, clear: true },
    actions: { x: .01, y: .63, w: .28, h: .36, op: .85 },
    msgs: { x: .01, y: .30, w: .26, h: .20, op: .7, clear: true, hidden: true },
  },
  [N_("Side by side")]: {
    map: { x: .30, y: 0, w: .70, h: 1, op: 1 },
    hud: { x: 0, y: 0, w: .30, h: .38, op: 1, pin: 1 },
    quick: { x: 0, y: .38, w: .30, h: .26, op: 1 },
    actions: { x: 0, y: .64, w: .30, h: .36, op: 1 },
    camera: { x: .74, y: .01, w: .25, h: .28, op: 1, hidden: true },
    msgs: { x: .74, y: .70, w: .25, h: .29, op: .9, hidden: true },
  },
};

export class Workspace {
  /** host: window area; defs: {id: {title, el}}; onChange(id) after a resize; popup: name of this separate window (windows.js) */
  constructor(host, defs, onChange, popup = null) {
    this.host = host;
    this.popup = popup;
    this.key = popup ? `${KEY}-${popup}` : KEY;
    this.out = {};                 // {panel: window} of the panels that are in a separate window now
    this.windows = null;           // set by windows.js
    this.notify = null;            // (text, undo): tells the operator about a panel that went away
    this.locked = !popup && loadJSON(LOCK_KEY, false) === true;
    host.classList.toggle("locked", this.locked);
    this.defs = defs;
    this.onChange = onChange || (() => {});
    this.layout = this.load();
    this.wins = {};
    if (!popup) for (const [id, d] of Object.entries(defs)) this.build(id, d);
    this.apply();
    new ResizeObserver(() => this.apply()).observe(host);
    document.addEventListener("pointerdown", (e) => {
      if (!e.target.closest(".wmenu, [data-wmenu]")) this.host.querySelectorAll(".wmenu").forEach((m) => m.remove());
    });
  }

  load() {
    try {
      const saved = loadJSON(this.key, null);
      if (saved && typeof saved === "object" && !Array.isArray(saved)) {          // only valid window entries (#8)
        const good = Object.fromEntries(Object.entries(saved).filter(([, c]) => c && typeof c === "object" && !Array.isArray(c)
          && ["x", "y", "w", "h", "op", "z", "pin"].every((k) => c[k] === undefined || Number.isFinite(c[k]))));
        return this.popup ? good : { ...structuredClone(PRESETS["Main map"]), ...good };
      }
    } catch {}
    if (this.popup) return {};
    return structuredClone(PRESETS["Main map"]);
  }

  save() { saveJSON(this.key, this.layout); }

  /** Locked: no panel can be moved, resized, closed or brought to the front by a click */
  setLock(on) {
    this.locked = on; saveJSON(LOCK_KEY, on);
    this.host.classList.toggle("locked", on);
    this.host.querySelectorAll(".wmenu").forEach((m) => m.remove());
  }

  /** Runs a change of the layout; the operator can take it back. also: called after an undo */
  undoable(text, change, also) {
    const before = structuredClone(this.layout);
    change();
    this.notify?.(text, () => { this.layout = before; this.save(); this.apply(); this.host.dispatchEvent(new CustomEvent("layout")); also?.(); });
  }

  // -------------------------------------------------------------- separate windows
  /** Main screen: these panels are shown elsewhere */
  setOut(out) {
    this.out = out;
    for (const id of Object.keys(this.wins)) this.wins[id].classList.toggle("out", !!out[id]);
    this.apply();
  }

  /** The panel is about to leave: it will come back visible, and its place counts as an empty slot */
  reserve(id) {
    const c = this.cfg(id);
    c.hidden = false;
    if (c.mode !== "bg") c.placed = true;
    this.save();
  }

  /** Separate window: show exactly these panels. The arrangement of the last time is kept if the panels are the same. */
  setPanels(ids, tile) {
    for (const id of Object.keys(this.wins)) {
      if (ids.includes(id)) continue;
      $src().appendChild(this.defs[id].el);
      this.wins[id].remove(); delete this.wins[id];
    }
    for (const id of ids) if (!this.wins[id]) this.build(id, this.defs[id]);
    if (Object.keys(this.layout).sort().join() !== [...ids].sort().join()) { this.layout = tile(ids); this.save(); }
    this.host.classList.toggle("single", ids.length === 1);
    this.apply();
  }

  preset(name) {
    const keep = this.layout;
    this.layout = structuredClone(PRESETS[name]);
    for (const id of Object.keys(this.wins)) {     // panels that are not in the preset keep their shown/hidden state
      if (!this.layout[id] && keep[id]) this.layout[id] = keep[id];
    }
    this.save(); this.apply();
  }

  // -------------------------------------------------------------- window skeleton
  build(id, d) {
    const w = document.createElement("div");
    w.className = "win";
    w.dataset.id = id;
    w.innerHTML = `<div class="whead">
        <span class="wtitle">${esc(d.title)}</span><span class="wpin"></span>
        <span class="wtools">
          <button data-wact="clear" title="${tt("Make the background transparent (overlay)")}">◐</button>
          <input type="range" min="0.15" max="1" step="0.05" title="${tt("Opacity")}" data-wact="op">
          <button data-wmenu title="${tt("Placement")}">⋮</button>
          ${this.popup ? `<button data-wact="full" title="${tt("Full screen")}">⛶</button><button data-wact="back" title="${tt("Back to the main window")}">↩</button>`
    : `<button data-wact="detach" title="${tt("Open in a separate window (second monitor)")}">⧉</button>`}
          <button data-wact="hide" title="${tt("Close")}">✕</button>
        </span></div>
      <div class="wbody"></div>
      ${["n", "s", "w", "e", "nw", "ne", "sw"].map((k) => `<div class="wedge" data-dir="${k}"></div>`).join("")}
      <div class="wresize" data-dir="se" title="${tt("Resize")}"></div>`;
    w.querySelector(".wbody").appendChild(d.el);
    this.host.appendChild(w);
    this.wins[id] = w;

    w.addEventListener("pointerdown", () => this.front(id));
    w.querySelector(".whead").addEventListener("pointerdown", (e) => {
      if (e.target.closest("button, input")) return;
      this.drag(e, id, "move");
    });
    for (const el of w.querySelectorAll("[data-dir]")) el.addEventListener("pointerdown", (e) => this.drag(e, id, el.dataset.dir));
    w.querySelector('[data-wact="op"]').addEventListener("input", (e) => {
      this.cfg(id).op = Number(e.target.value); this.style(id); this.save();
    });
    w.querySelector('[data-wact="clear"]').onclick = () => {
      this.cfg(id).clear = !this.cfg(id).clear; this.style(id); this.save(); this.onChange(id);
    };
    w.querySelector('[data-wact="hide"]').onclick = () =>
      this.undoable(tt("Panel closed: {title}", { title: d.title }), () => this.setVisible(id, false));
    w.querySelector("[data-wmenu]").onclick = (e) => this.menu(e, id);
    if (this.popup) {
      w.querySelector('[data-wact="back"]').onclick = () => this.windows.back([id]);
      w.querySelector('[data-wact="full"]').onclick = () =>
        (document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen()).catch(() => {});
    } else w.querySelector('[data-wact="detach"]').onclick = () => this.windows.detach(id);
  }

  cfg(id) { return (this.layout[id] ||= { x: .33, y: .12, w: .34, h: .6, op: 1, hidden: true }); }

  // -------------------------------------------------------------- layers
  // cfg.pin: 1 = always on top, -1 = always at the bottom, otherwise a click brings the window to the front. cfg.z: order within these groups
  /** Windows from the bottom to the top */
  order() {
    const pin = (id) => Math.sign(this.cfg(id).pin || 0), z = (id) => this.cfg(id).z || 0;
    return Object.keys(this.wins).sort((a, b) => pin(a) - pin(b) || z(a) - z(b));
  }

  stack() { this.order().forEach((id, i) => { this.wins[id].style.zIndex = this.cfg(id).mode === "bg" ? 1 : 10 + i; }); }

  setOrder(ids) { ids.forEach((id, i) => { this.cfg(id).z = i; }); this.stack(); this.save(); }

  /** A click on a pinned window does not change the order */
  front(id) {
    const c = this.cfg(id);
    if (this.locked || c.mode === "bg" || c.pin) return;
    const before = this.order(), group = before.filter((k) => !this.cfg(k).pin);
    if (group.at(-1) === id && c.z !== undefined) return;
    this.setOrder([...before.filter((k) => k !== id), id]);
  }

  /** pin: 1, -1 or 0. The window becomes the topmost one of its new group. */
  pin(id, pin) {
    this.cfg(id).pin = pin;
    this.setOrder([...this.order().filter((k) => k !== id), id]);
    this.style(id);
  }

  /** The next visible window above (1) or below (-1) in the same pinned group */
  neighbour(id, dir) {
    const c = this.cfg(id);
    if (!c.pin || c.mode === "bg") return undefined;
    const group = this.order().filter((k) => k === id || (this.cfg(k).pin === c.pin && this.cfg(k).mode !== "bg" && this.isVisible(k)));
    return group[group.indexOf(id) + dir];
  }

  shift(id, dir) {
    const other = this.neighbour(id, dir);
    if (!other) return;
    const ids = this.order().filter((k) => k !== id);
    ids.splice(ids.indexOf(other) + (dir > 0 ? 1 : 0), 0, id);
    this.setOrder(ids);
  }

  // -------------------------------------------------------------- apply the layout
  apply() {
    const W = this.host.clientWidth, H = this.host.clientHeight;
    if (!W) return;
    // there can be only one background window
    const bgs = Object.keys(this.wins).filter((id) => this.cfg(id).mode === "bg" && !this.cfg(id).hidden);
    for (const id of bgs.slice(1)) this.cfg(id).mode = "float";
    for (const id of Object.keys(this.wins)) {
      const c = this.cfg(id), w = this.wins[id];
      w.classList.toggle("hidden", !!c.hidden);
      w.classList.toggle("bg", c.mode === "bg");
      if (c.mode === "bg") {
        Object.assign(w.style, { left: "0px", top: "0px", width: `${W}px`, height: `${H}px` });
      } else {
        const ww = Math.max(MIN_W, c.w * W), hh = Math.max(MIN_H, c.h * H);
        Object.assign(w.style, {
          left: `${Math.min(Math.max(0, c.x * W), W - 60)}px`, top: `${Math.min(Math.max(0, c.y * H), H - 30)}px`,
          width: `${ww}px`, height: `${hh}px`,
        });
      }
      this.style(id);
    }
    this.stack();
    for (const id of Object.keys(this.wins)) this.onChange(id);
  }

  style(id) {
    const c = this.cfg(id), w = this.wins[id];
    w.style.setProperty("--op", c.op ?? 1);
    w.classList.toggle("clear", !!c.clear);
    w.querySelector('[data-wact="op"]').value = c.op ?? 1;
    w.querySelector('[data-wact="clear"]').classList.toggle("on", !!c.clear);
    const mark = w.querySelector(".wpin"), pin = c.mode === "bg" ? 0 : c.pin;
    mark.textContent = pin > 0 ? "⤒" : pin < 0 ? "⤓" : "";
    mark.title = pin > 0 ? tt("Always on top") : pin < 0 ? tt("Always at the bottom") : "";
  }

  setVisible(id, on) {
    if (this.popup && !this.wins[id]) return;
    if (this.out[id]) {
      if (on) return this.windows.focus(id);
      this.windows.back([id]);
    }
    if (!on && this.cfg(id).mode !== "bg") this.cfg(id).placed = true;   // a closed window leaves an empty slot
    this.cfg(id).hidden = !on;
    if (on) this.front(id);
    this.save(); this.apply();
    this.host.dispatchEvent(new CustomEvent("layout"));
  }

  // a window chosen in "also show" on the plan screen must be drawn even if it is closed in the normal layout
  isVisible(id) { return !this.out[id] && (!this.cfg(id).hidden || !!this.wins[id]?.classList.contains("plan-keep")); }

  // -------------------------------------------------------------- drag / resize
  /** kind: "move", or the edges that are pulled: "n", "se", … */
  drag(e, id, kind) {
    if (this.locked || e.button > 0) return;
    if (this.popup && Object.keys(this.wins).length < 2) return;        // a single panel fills its window
    const c = this.cfg(id);
    const W = this.host.clientWidth, H = this.host.clientHeight;
    const w = this.wins[id];
    if (c.mode === "bg") {          // dragging the background window turns it into a free window; a click does not
      if (kind !== "move") return;
      const from = (ev) => {
        if (ev.pointerId !== e.pointerId || Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) < CLICK) return;
        done();
        this.undoable(tt("{title} is a window now", { title: this.defs[id].title }), () => {
          Object.assign(c, { mode: "float", x: .25, y: .2, w: .5, h: .5 });
          this.apply(); this.front(id); this.save();
        });
        this.drag(ev, id, "move");
      };
      const ends = ["pointerup", "pointercancel"];
      const done = () => { document.removeEventListener("pointermove", from); for (const k of ends) document.removeEventListener(k, done); };
      document.addEventListener("pointermove", from);
      for (const k of ends) document.addEventListener(k, done);
      return;
    }
    e.preventDefault();
    w.setPointerCapture(e.pointerId);
    w.classList.add("dragging");
    const start = { x: e.clientX, y: e.clientY, l: w.offsetLeft, t: w.offsetTop, w: w.offsetWidth, h: w.offsetHeight };
    const slots = kind === "move" ? this.freeSlots(id) : [];
    const hr = this.host.getBoundingClientRect();
    let slot = null;
    const move = (ev) => {
      const dx = ev.clientX - start.x, dy = ev.clientY - start.y;
      if (kind === "move") {
        // over an empty slot (left by a closed window)? → dropping it takes the size of that slot
        const px = (ev.clientX - hr.left) / W, py = (ev.clientY - hr.top) / H;
        slot = slots.find((r) => px >= r.x && px <= r.x + r.w && py >= r.y && py <= r.y + r.h) || null;
        this.showSlot(slot);
        let l = start.l + dx, t = start.t + dy;
        if (Math.abs(l) < SNAP) l = 0;
        if (Math.abs(t) < SNAP) t = 0;
        if (Math.abs(l + start.w - W) < SNAP) l = W - start.w;
        if (Math.abs(t + start.h - H) < SNAP) t = H - start.h;
        w.style.left = `${l}px`; w.style.top = `${t}px`;
      } else {
        // [start, size] of one axis; the opposite edge stays where it is
        const pull = (from, size, d, low, high, min, max) => {
          let a = from, b = from + size;
          if (low) { a = from + d; if (a < SNAP) a = 0; a = Math.min(a, b - min); }
          if (high) { b += d; if (Math.abs(b - max) < SNAP) b = max; b = Math.max(b, a + min); }
          return [a, b - a];
        };
        const has = (k) => kind.includes(k);
        const [l, ww] = pull(start.l, start.w, dx, has("w"), has("e"), MIN_W, W), [t, hh] = pull(start.t, start.h, dy, has("n"), has("s"), MIN_H, H);
        Object.assign(w.style, { left: `${l}px`, top: `${t}px`, width: `${ww}px`, height: `${hh}px` });
        this.onChange(id);
      }
    };
    const ends = ["pointerup", "pointercancel", "lostpointercapture"];      // a touch or a lost window ends without "pointerup"
    const up = () => {
      w.removeEventListener("pointermove", move);
      for (const k of ends) w.removeEventListener(k, up);
      w.classList.remove("dragging");
      this.showSlot(null);
      const inside = (v, max) => Math.min(Math.max(0, v), max);      // the title must stay reachable
      if (slot) Object.assign(c, { mode: "float", x: slot.x, y: slot.y, w: slot.w, h: slot.h });
      else Object.assign(c, { mode: "float", x: inside(w.offsetLeft, W - 60) / W, y: inside(w.offsetTop, H - 30) / H, w: w.offsetWidth / W, h: w.offsetHeight / H });
      this.apply(); this.save();
    };
    w.addEventListener("pointermove", move);
    for (const k of ends) w.addEventListener(k, up);
  }

  // -------------------------------------------------------------- empty slots
  /** Last places of closed windows; those that do not overlap open windows (except the dragged one) count as slots. */
  freeSlots(dragId) {
    const ov = (a, b) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) *
                         Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
    const open = Object.keys(this.wins).filter((k) => k !== dragId && this.isVisible(k) && this.cfg(k).mode !== "bg").map((k) => this.cfg(k));
    const out = [];
    for (const k of Object.keys(this.wins)) {
      const r = this.cfg(k);
      if (k === dragId || this.isVisible(k) || r.mode === "bg" || !r.placed || !(r.w > 0 && r.h > 0)) continue;
      const rect = { x: r.x, y: r.y, w: r.w, h: r.h };
      if (open.every((o) => ov(rect, o) < 0.15 * rect.w * rect.h) &&
          !out.some((o) => ov(rect, o) > 0.5 * rect.w * rect.h)) out.push(rect);
    }
    return out;
  }

  showSlot(r) {
    let el = this.host.querySelector(".slot-hint");
    if (!r) { el?.remove(); return; }
    if (!el) { el = document.createElement("div"); el.className = "slot-hint"; el.innerHTML = `<span>${tt("Place here")}</span>`; this.host.appendChild(el); }
    Object.assign(el.style, { left: `${r.x * 100}%`, top: `${r.y * 100}%`, width: `${r.w * 100}%`, height: `${r.h * 100}%` });
  }

  // -------------------------------------------------------------- placement menu
  /** dock() by the operator: what goes to the background covers the whole area, so it can be taken back */
  place(id, where) {
    if (where === "bg") this.undoable(tt("{title} fills the background", { title: this.defs[id].title }), () => this.dock(id, where));
    else this.dock(id, where);
  }

  dock(id, where) {
    const c = this.cfg(id);
    const size = { w: .26, h: .30 };
    const pos = {
      tl: { x: 0, y: 0 }, tr: { x: 1 - size.w, y: 0 }, bl: { x: 0, y: 1 - size.h }, br: { x: 1 - size.w, y: 1 - size.h },
      left: { x: 0, y: 0, w: .3, h: 1 }, right: { x: .7, y: 0, w: .3, h: 1 },
    }[where];
    if (where === "bg") {
      for (const other of Object.keys(this.wins)) {
        if (other !== id && this.cfg(other).mode === "bg") this.dock(other, "br");
      }
      Object.assign(c, { mode: "bg", hidden: false });
    } else Object.assign(c, { mode: "float", hidden: false, ...size, ...pos });
    this.save(); this.apply(); this.front(id);
  }

  menu(e, id) {
    this.host.querySelectorAll(".wmenu").forEach((m) => m.remove());
    const m = document.createElement("div");
    m.className = "wmenu";
    m.innerHTML = `<button data-win="detach">${tt("⧉ Separate window")}</button><button data-win="share">${tt("⧉ Add to the shared separate window")}</button><div class="sep"></div>` + [["bg", tt("⛶ Send to background (full screen)")], ["tl", tt("◸ Top left corner")], ["tr", tt("◹ Top right corner")],
      ["bl", tt("◺ Bottom left corner")], ["br", tt("◿ Bottom right corner")], ["left", tt("▌ Left edge")], ["right", tt("▐ Right edge")]]
      .map(([k, l]) => `<button data-dock="${k}">${l}</button>`).join("") + this.layerHtml(id);
    const r = e.target.getBoundingClientRect(), hr = this.host.getBoundingClientRect();
    m.style.left = `${Math.min(r.left - hr.left, hr.width - 220)}px`;
    m.onclick = (ev) => {
      const { dock, win, pin, shift } = ev.target.dataset;
      if (pin) this.pin(id, Number(pin));
      if (shift) this.shift(id, Number(shift));
      if (dock) this.place(id, dock);
      if (win) this.windows[win](id);
      if (dock || win || pin || shift) m.remove();
    };
    this.host.appendChild(m);
    m.style.top = `${Math.max(4, Math.min(r.bottom - hr.top + 4, hr.height - m.offsetHeight - 4))}px`;      // also for a window at the lower edge
  }

  layerHtml(id) {
    const c = this.cfg(id), now = Math.sign(c.pin || 0), off = (x) => (x ? " disabled" : "");
    if (c.mode === "bg") return "";              // the background is below everything
    return `<div class="sep"></div><div class="h">${tt("Layer")}</div>` +
      [[1, "⤒", tt("Always on top")], [0, "↕", tt("Normal (a click brings it to the front)")], [-1, "⤓", tt("Always at the bottom")]]
        .map(([k, icon, l]) => `<button data-pin="${k}" class="${k === now ? "on" : ""}">${icon} ${l}${k === now ? " ✓" : ""}</button>`).join("") +
      (now ? `<button data-shift="1"${off(!this.neighbour(id, 1))}>↑ ${tt("One layer up")}</button><button data-shift="-1"${off(!this.neighbour(id, -1))}>↓ ${tt("One layer down")}</button>` : "");
  }
}
