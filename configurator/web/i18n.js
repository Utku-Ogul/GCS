// Interface language (English / Turkish).
//
// English is the source language: every user-visible string is written in English in the code,
// wrapped in tt("..."), and web/locales/tr.js maps it to Turkish. Static text in the HTML pages is
// translated by translateDom() at start-up. The chosen language is sent to the server with every
// API request (X-GCS-Lang) so server messages come back in the same language.
// Changing the language reloads the page so every view is rendered again.
import TR from "./locales/tr.js";

const KEY = "gcs-lang";
export const LANGS = { en: "English", tr: "Türkçe" };
const CATALOGS = { tr: TR };

export const LANG = (() => {
  const saved = localStorage.getItem(KEY);
  if (saved && Object.hasOwn(LANGS, saved)) return saved;
  return (navigator.language || "").toLowerCase().startsWith("tr") ? "tr" : "en";
})();
document.documentElement.lang = LANG;

/** Translate an English source string; {name} placeholders are filled from params. */
export function tt(s, params) {
  const cat = CATALOGS[LANG];
  let out = cat && Object.hasOwn(cat, s) ? cat[s] : s;
  if (params) out = out.replace(/\{(\w+)\}/g, (m, k) => (Object.hasOwn(params, k) ? String(params[k]) : m));
  return out;
}

/** Marks a string for translation without translating it (names used as stored keys; shown with tt()). */
export const N_ = (s) => s;

export function setLang(lang) {
  if (!Object.hasOwn(LANGS, lang) || lang === LANG) return;
  localStorage.setItem(KEY, lang);
  location.reload();
}

const ATTRS = ["title", "placeholder", "aria-label", "label", "data-title"];
/** Translate static text nodes and attributes of the page (run once at start-up). */
export function translateDom(root = document.body) {
  const cat = CATALOGS[LANG];
  if (!cat) return;
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (n.parentElement?.closest("script,style,[data-no-i18n]") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const raw = n.nodeValue, key = raw.trim();
    if (key && Object.hasOwn(cat, key)) n.nodeValue = raw.replace(key, cat[key]);
  }
  for (const el of root.querySelectorAll(ATTRS.map((a) => `[${a}]`).join(","))) {
    for (const a of ATTRS) {
      const v = el.getAttribute(a);
      if (v && Object.hasOwn(cat, v)) el.setAttribute(a, cat[v]);
    }
  }
  if (document.title && Object.hasOwn(cat, document.title)) document.title = cat[document.title];
}

/** Language switch buttons (TR | EN) for the header. */
export function langSwitch(el) {
  if (!el) return;
  el.innerHTML = Object.keys(LANGS).map((l) =>
    `<button type="button" data-lang="${l}" class="${l === LANG ? "on" : ""}" title="${LANGS[l]}">${l.toUpperCase()}</button>`).join("");
  el.addEventListener("click", (e) => { const l = e.target.dataset?.lang; if (l) setLang(l); });
}
