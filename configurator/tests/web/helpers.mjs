// Loads the browser modules of configurator/web in jsdom.
// The modules read localStorage, document... at import time and keep state, so every loadPage() gives
// fresh globals, and fresh module instances through the `mod()` it returns (tests in one file run in sequence).
import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";
import path from "node:path";
import { JSDOM } from "jsdom";

export const WEB = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../web");
const WEB_URL = pathToFileURL(WEB).href + "/";
let generation = 0;

// Relative imports inside web/ inherit the ?g=N of the importing module
registerHooks({
  resolve(spec, ctx, next) {
    const r = next(spec, ctx);
    const g = ctx.parentURL?.startsWith(WEB_URL) && new URL(ctx.parentURL).searchParams.get("g");
    return g && r.url.startsWith(WEB_URL) && !r.url.includes("?") ? { ...r, url: `${r.url}?g=${g}`, format: "module" } : r;
  },
  load(url, ctx, next) {
    return url.startsWith(WEB_URL) ? { ...next(url, { ...ctx, format: "module" }), format: "module" } : next(url, ctx);
  },
});

const GLOBALS = ["window", "document", "localStorage", "sessionStorage", "location", "navigator", "CustomEvent", "Event",
  "NodeFilter", "Node", "HTMLElement", "MouseEvent", "KeyboardEvent", "PointerEvent", "DOMParser", "File", "FileReader"];

/** The other windows of the browser: nobody answers, `posted` shows what was sent. Node's own class would keep the test process alive. */
export class FakeChannel {
  static posted = [];
  constructor(name) { this.name = name; this.onmessage = null; }
  postMessage(data) { FakeChannel.posted.push([this.name, data]); }
  close() {}
}

/** html: file name in web/ ("fly.html") or markup of the body. storage: initial localStorage (values are JSON-encoded, except gcs-lang). */
export function loadPage({ html = "", storage = {}, language = "en-US", globals = {} } = {}) {
  const markup = html.endsWith(".html") ? readFileSync(path.join(WEB, html), "utf8") : `<!doctype html><html><head></head><body>${html}</body></html>`;
  const dom = new JSDOM(markup, { url: "http://127.0.0.1:8080/", pretendToBeVisual: true });   // scripts in the page are not run
  const { window } = dom;
  Object.defineProperty(window.navigator, "language", { value: language, configurable: true });
  for (const [k, v] of Object.entries(storage)) window.localStorage.setItem(k, k === "gcs-lang" ? v : JSON.stringify(v));
  const values = Object.fromEntries(GLOBALS.map((k) => [k, k === "window" ? window : window[k]]));
  values.addEventListener = window.addEventListener.bind(window);
  values.BroadcastChannel = FakeChannel;
  for (const [k, v] of Object.entries({ ...values, ...globals })) {
    Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true });
  }
  modalDialogs(window);
  const g = ++generation;
  return { dom, window, document: window.document, mod: (name) => import(`${WEB_URL}${name}?g=${g}`) };
}

/** Answer of a test that leaves the question open; the test clicks its buttons itself. */
export const HOLD = Symbol("hold");
const later = setImmediate;       // the real one, also while a test controls the clock
/** jsdom has no modal dialogs. The questions of util.js are answered by the global confirm, prompt and alert of the test, at once. */
export function modalDialogs(window) {
  const D = window.HTMLDialogElement.prototype, define = (k, value) => Object.defineProperty(D, k, { value, configurable: true, writable: true });
  define("close", function (v) { if (!this.open) return; if (v !== undefined) this.returnValue = v; this.open = false;
    const tell = () => this.dispatchEvent(new window.Event("close"));
    if (this.classList.contains("ask")) tell(); else later(tell);        // a browser sends it as a task of its own, when the next dialog may be open
  });
  window.addEventListener("submit", (e) => { if (e.target.getAttribute("method") === "dialog") { e.preventDefault(); e.target.closest("dialog").close(e.submitter?.value ?? ""); } });
  define("showModal", function () {
    this.open = true;
    if (!this.classList.contains("ask")) return;
    const text = this.querySelector("p").textContent, box = this.querySelector("input");
    if (box) { const v = globalThis.prompt(text, box.value); if (v === HOLD) return; if (v !== null && v !== undefined) box.value = v; this.close(v === null || v === undefined ? "" : "ok"); }
    else if (this.querySelector("button.ghost")) { const v = globalThis.confirm(text); if (v !== HOLD) this.close(v ? "ok" : ""); }
    else { globalThis.alert(text); this.close("ok"); }
  });
}

/** Minimal Response for a fake fetch. */
export const reply = (body, { status = 200, type = "application/json", statusText = "" } = {}) => ({
  ok: status >= 200 && status < 300, status, statusText, headers: { get: (k) => (k.toLowerCase() === "content-type" ? type : null) },
  json: async () => (typeof body === "string" ? JSON.parse(body) : body), text: async () => (typeof body === "string" ? body : JSON.stringify(body)),
});
