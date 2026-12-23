// Loads the map library (Leaflet). It comes from the internet, and in the field there may be none: then the flight screen starts without
// a map. The horizon, the commands and the heartbeat of the ground station must never depend on it.
import { tt } from "./i18n.js";

const URL = "https://unpkg.com/leaflet@1.9.4/dist/leaflet";
const CSS_HASH = "sha384-sHL9NAb7lN7rfvG5lfHpm643Xkcjzp4jFvuavGOndn6pjVqS6ny56CAt3nsEVT4H";
const JS_HASH = "sha384-cxOPjt7s7Iz04uaHJceBmS+qpjv2JkIHNVcuOrM+YHwZOmJGBXI00mdUXEq65HTH";
const WAIT_MS = 5000;          // a network without internet does not refuse, it just never answers

function load(tag, props) {
  return new Promise((resolve) => {
    const el = Object.assign(document.createElement(tag), props, { crossOrigin: "anonymous", onload: () => resolve(true), onerror: () => resolve(false) });
    setTimeout(() => resolve(false), WAIT_MS);
    document.head.prepend(el);          // before our own styles, which change some of its
  });
}

/** Stands in for the library: every call and property gives the same empty object. Its center is 0/0, which the plan treats as "no position". */
function noMap() {
  const special = { getCenter: () => ({ lat: 0, lng: 0 }), distance: () => NaN, then: undefined,
    [Symbol.toPrimitive]: () => NaN, [Symbol.iterator]: () => [][Symbol.iterator]() };
  const any = new Proxy(function () {}, {
    get: (_t, k) => (k in special ? special[k] : any), set: () => true, apply: () => any, construct: () => any,
  });
  return any;
}

if (!globalThis.L) {
  const [, ready] = await Promise.all([load("link", { rel: "stylesheet", href: `${URL}.css`, integrity: CSS_HASH }),
    load("script", { src: `${URL}.js`, integrity: JS_HASH })]);
  if (!ready || !globalThis.L) {
    globalThis.L = noMap();
    document.getElementById("map").innerHTML = `<div class="no-map">${tt("The map could not be loaded (no internet). Everything else works; reload the page to try again.")}</div>`;
  }
}
