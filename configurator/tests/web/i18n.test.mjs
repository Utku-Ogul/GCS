import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { loadPage, WEB } from "./helpers.mjs";
import TR from "../../web/locales/tr.js";

const open = async ({ lang, ...o } = {}) => { const p = loadPage({ ...o, storage: lang ? { "gcs-lang": lang } : {} }); return { ...p, i: await p.mod("i18n.js") }; };
const entries = Object.entries(TR);
/** Entries whose key and value differ in what f() extracts. */
const differing = (f) => entries.filter(([k, v]) => JSON.stringify(f(k)) !== JSON.stringify(f(v))).map(([k, v]) => `${k} => ${v}`);
const found = (re) => (s) => (s.match(re) || []).sort();

for (const [saved, browser, want] of [[null, "en-US", "en"], [null, "tr-TR", "tr"], [null, "TR", "tr"], [null, "de", "en"], [null, "", "en"], ["en", "tr-TR", "en"], ["tr", "en-US", "tr"],
  ["xx", "tr", "tr"], ["constructor", "en", "en"], ["__proto__", "en", "en"]]) {
  test(`language: saved ${saved}, browser "${browser}" -> ${want}`, async () => {
    const { i, document } = await open({ lang: saved, language: browser });
    assert.equal(i.LANG, want);
    assert.equal(document.documentElement.lang, want);
  });
}

// ------------------------------------------------------------------ tt
test("tt: English text stays, Turkish comes from the catalog", async () => {
  assert.equal((await open()).i.tt("Relative"), "Relative");
  const { i } = await open({ lang: "tr" });
  assert.equal(i.tt("Relative"), TR.Relative);
  assert.notEqual(i.tt("Relative"), "Relative");
});
test("tt: unknown text and names of object methods are returned as they are", async () => {
  const { i } = await open({ lang: "tr" });
  for (const s of ["no such text zz", "constructor", "toString", "__proto__", ""]) assert.equal(i.tt(s), s);
});
test("tt: placeholders", async () => {
  const { i } = await open();
  assert.equal(i.tt("{a}-{b}-{a}", { a: 1, b: null }), "1-null-1");
  assert.equal(i.tt("{a} {missing}", { a: 0 }), "0 {missing}");
  assert.equal(i.tt("{a} {toString}", { a: "x" }), "x {toString}");
  assert.equal(i.tt("{a}"), "{a}");
  assert.equal(i.tt("{a} {b}", { a: "{b}", b: "$&" }), "{b} $&");       // values are neither expanded again nor read as patterns
});
test("tt: values are filled into the Turkish text too", async () => {
  const { i } = await open({ lang: "tr" });
  const s = i.tt("{list} parameters read", { list: 812 });
  assert.ok(s.includes("812") && !s.includes("{list}"));
});
test("N_ only marks a text", async () => assert.equal((await open({ lang: "tr" })).i.N_("Relative"), "Relative"));

// ------------------------------------------------------------------ catalog
test("catalog: not empty, no empty translation", () => {
  assert.ok(entries.length > 1000);
  assert.deepEqual(entries.filter(([k, v]) => typeof v !== "string" || (k.trim() && !v.trim())).map(([k]) => k), []);
});
test("catalog: the placeholders are the same in both languages", () => assert.deepEqual(differing(found(/\{\w+\}/g)), []));
test("catalog: the HTML tags are the same in both languages", () => assert.deepEqual(differing(found(/<\/?[a-z][^>]*>/gi)), []));
test("catalog: spaces at the ends are kept (texts are joined)", () => assert.deepEqual(differing((s) => [/^\s/.test(s), /\s$/.test(s)]), []));
test("catalog: parameter names are not translated", () =>
  assert.deepEqual(differing((s) => found(/\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b/g)(s.replace(/^(PARAMETER_NAME|\w+_ADI)$/, ""))), []));
test("catalog: no replacement pattern ($) that String.replace would interpret", () => assert.deepEqual(entries.filter(([, v]) => /\$[$&`'\d]/.test(v)).map(([k]) => k), []));
test("catalog: no markup that runs code", () => assert.deepEqual(entries.filter(([, v]) => /<script|\son\w+=|javascript:/i.test(v)).map(([k]) => k), []));
const numbers = (s) => found(/\d+(?:[.,]\d+)*/g)(s);
const isAddress = ([k]) => k.startsWith("pymavlink address:");
test("catalog: every number (limits, voltages, ports) is the same in both languages", () =>
  assert.deepEqual(entries.filter((e) => !isAddress(e) && String(numbers(e[0])) !== String(numbers(e[1]))), []));
test("catalog: the example connection address is the same in both languages", () => {
  const e = entries.filter(isAddress);
  assert.equal(e.length, 1);
  assert.deepEqual(numbers(e[0][0]), numbers(e[0][1]));
});
test("translations used inside title=\"${tt(...)}\" contain no double quote", () => {
  const bad = [];
  for (const f of readdirSync(WEB).filter((x) => x.endsWith(".js"))) {
    for (const m of readFileSync(path.join(WEB, f), "utf8").matchAll(/(?:title|placeholder|label)="\$\{tt\("((?:[^"\\]|\\.)*)"/g)) {
      const key = JSON.parse(`"${m[1]}"`);
      assert.ok(Object.hasOwn(TR, key), key);
      if (key.includes('"') || TR[key].includes('"')) bad.push(`${f}: ${key}`);
    }
  }
  assert.deepEqual(bad, []);
});

// ------------------------------------------------------------------ setLang / switch
async function withReload(lang) {
  const p = await open({ lang });
  let n = 0;
  globalThis.location = { reload: () => n++ };
  return { ...p, reloads: () => n };
}
test("setLang stores the language and reloads", async () => {
  const p = await withReload("en");
  p.i.setLang("tr");
  assert.deepEqual([p.window.localStorage.getItem("gcs-lang"), p.reloads()], ["tr", 1]);
});
for (const l of ["en", "xx", "", undefined, "constructor"]) test(`setLang(${l}) does nothing in the English page`, async () => {
  const p = await withReload("en");
  p.i.setLang(l);
  assert.deepEqual([p.window.localStorage.getItem("gcs-lang"), p.reloads()], ["en", 0]);
});
test("language switch marks the current language and changes it on a click", async () => {
  const p = await withReload("tr");
  const el = p.document.createElement("div");
  p.i.langSwitch(el);
  assert.deepEqual([...el.children].map((b) => [b.dataset.lang, b.className, b.textContent]), [["en", "", "EN"], ["tr", "on", "TR"]]);
  el.click();
  assert.equal(p.reloads(), 0);
  el.children[0].click();
  assert.equal(p.window.localStorage.getItem("gcs-lang"), "en");
  assert.equal(p.reloads(), 1);
});
test("a page without a language switch", async () => { const { i } = await open(); assert.equal(i.langSwitch(null), undefined); });

// ------------------------------------------------------------------ translateDom
const PAGE = `<p id="a">  Relative \n</p><p id="b" title="Altitude" placeholder="no such zz">Relative <b>Altitude</b></p>
  <div data-no-i18n><i id="c">Relative</i></div><script id="s">Relative</script><option id="o" label="Altitude"></option><p id="v">Altitude 5</p>`;
test("translateDom translates texts and attributes, keeps the white space", async () => {
  const { i, document } = await open({ lang: "tr", html: PAGE });
  document.title = "Relative";
  i.translateDom();
  const $ = (s) => document.querySelector(s);
  assert.equal($("#a").textContent, `  ${TR.Relative} \n`);
  assert.equal($("#b").innerHTML, `${TR.Relative} <b>${TR.Altitude}</b>`);
  assert.equal($("#b").title, TR.Altitude);
  assert.equal($("#b").getAttribute("placeholder"), "no such zz");
  assert.equal($("#o").getAttribute("label"), TR.Altitude);
  assert.equal(document.title, TR.Relative);
  assert.deepEqual([$("#c").textContent, $("#s").textContent, $("#v").textContent], ["Relative", "Relative", "Altitude 5"]);
});
test("translateDom leaves the English page alone", async () => {
  const { i, document } = await open({ html: PAGE });
  const before = document.body.innerHTML;
  i.translateDom();
  assert.equal(document.body.innerHTML, before);
});
test("translateDom can translate one part only", async () => {
  const { i, document } = await open({ lang: "tr", html: "<p>Relative</p><div>Relative</div>" });
  i.translateDom(document.querySelector("div"));
  assert.equal(document.body.innerHTML, `<p>Relative</p><div>${TR.Relative}</div>`);
});
test("both pages can be translated completely without losing a control", async () => {
  for (const html of ["fly.html", "index.html"]) {
    const { i, document } = await open({ lang: "tr", html });
    const ids = () => [...document.querySelectorAll("[id]")].map((e) => `${e.tagName}#${e.id}`);
    const before = ids();
    i.translateDom();
    assert.deepEqual(ids(), before);
    assert.ok(document.body.textContent.match(/[\u011f\u0131\u015f\u00e7\u00f6\u00fc]/));
  }
});
