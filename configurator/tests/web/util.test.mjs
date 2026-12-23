import test from "node:test";
import assert from "node:assert/strict";
import { HOLD, loadPage, reply } from "./helpers.mjs";

const ID = "0123456789abcdef0123456789abcdef";
async function open({ answers = [reply({ ok: true })], observer = false, confirm = () => true, storage = {}, session = null, ...rest } = {}) {
  const calls = [], asked = [];
  const page = loadPage({ storage: { "gcs-client": ID, ...storage }, ...rest, globals: {
    fetch: async (url, init) => { calls.push({ url, ...init }); const a = answers[Math.min(calls.length, answers.length) - 1]; if (a instanceof Error) throw a; return a; } } });
  if (observer) page.document.body.dataset.observer = "1";
  if (session) page.window.sessionStorage.setItem("gcs-observer", session);
  globalThis.confirm = (m) => { asked.push(m); return confirm(m); };
  const refused = [];
  page.window.addEventListener("gcs-refused", (e) => refused.push(e.detail));
  return { ...page, calls, asked, refused, u: await page.mod("util.js") };
}
const need = (msg = "above the limit") => reply({ detail: { msg, need_confirm: true } }, { status: 409 });

// ------------------------------------------------------------------ esc / fmt
for (const [input, out] of [
  ["<img src=x onerror=alert(1)>", "&lt;img src=x onerror=alert(1)&gt;"], ['" onmouseover="x', "&quot; onmouseover=&quot;x"],
  ["a & b &amp;", "a &amp; b &amp;amp;"], ["", ""], [null, ""], [undefined, ""], [0, "0"], [false, "false"], ["\u011f\u00fc\u015f\u0130 ⚑", "\u011f\u00fc\u015f\u0130 ⚑"], [["<b>"], "&lt;b&gt;"],
]) test(`esc(${JSON.stringify(input)})`, async () => assert.equal((await open()).u.esc(input), out));

test("file names have the local time, with seconds", async () => {
  assert.equal((await open()).u.fileTime(new Date(2026, 0, 5, 7, 8, 9)), "20260105-070809");
});

test("text escaped by esc() creates no element and gives the same text back", async () => {
  const { document, u } = await open();
  for (const s of ['<script>x</script>', '"><svg onload=x>', "</td><td>", "&lt;b&gt;", "<!--", "a\u0000b".replace("\u0000", "")]) {
    document.body.innerHTML = `<p title="${u.esc(s)}">${u.esc(s)}</p>`;
    assert.equal(document.body.children.length, 1);
    assert.equal(document.body.firstChild.children.length, 0);
    assert.equal(document.body.firstChild.textContent, s);
    assert.equal(document.body.firstChild.title, s);
    assert.equal(document.body.firstChild.attributes.length, 1);
  }
});

test("fmt hides float32 noise, keeps integers and marks a missing value", async () => {
  const { u } = await open();
  for (const [v, out] of [[16.799999237060547, "16.8"], [0.13500000536441803, "0.135"], [-0.20000000298, "-0.2"], [0, "0"], [16777216, "16777216"],
    [33554433, "33554433"], [null, "—"], [undefined, "—"], [NaN, "NaN"], [0.1 + 0.2, "0.3"], ["1.50", "1.5"]]) assert.equal(u.fmt(v), out);
});

// ------------------------------------------------------------------ stored data
test("loadJSON: missing, null and corrupt values give the default", async () => {
  const { window, u } = await open();
  for (const raw of ["{", "undefined", "", "null", "NaN", "[1,2"]) {
    window.localStorage.setItem("k", raw);
    assert.deepEqual(u.loadJSON("k", { d: 1 }), { d: 1 }, raw);
  }
  assert.equal(u.loadJSON("never", 7), 7);
});
test("loadJSON keeps the stored falsy values", async () => {
  const { window, u } = await open();
  for (const v of [0, false, ""]) { window.localStorage.setItem("k", JSON.stringify(v)); assert.equal(u.loadJSON("k", "default"), v); }
});
test("saveJSON reports success, and failure when the storage is full", async () => {
  const { u } = await open();
  assert.equal(u.saveJSON("k", { a: [1] }), true);
  assert.deepEqual(u.loadJSON("k"), { a: [1] });
  globalThis.localStorage = { setItem() { throw Object.assign(new Error(), { name: "QuotaExceededError" }); } };
  assert.equal(u.saveJSON("k", 1), false);
});

// ------------------------------------------------------------------ identity of the browser
for (const bad of [null, 5, "short", "x".repeat(65), "has space 0123456789", { a: 1 }, "0123456789abcdef\n<script>"]) {
  test(`invalid stored client id ${JSON.stringify(bad)?.slice(0, 30)} is replaced by a random one`, async () => {
    const { u, calls, window } = await open({ storage: { "gcs-client": bad } });
    await u.api("/api/x");
    const id = calls[0].headers["X-GCS-Client"];
    assert.match(id, /^[0-9a-f]{32}$/);
    assert.equal(JSON.parse(window.localStorage.getItem("gcs-client")), id);
  });
}
test("a valid client id is kept (all tabs share the control)", async () => {
  const { u, calls } = await open();
  await u.api("/api/x");
  assert.equal(calls[0].headers["X-GCS-Client"], ID);
});
test("two new browsers get different ids", async () => {
  const ids = [];
  for (let i = 0; i < 2; i++) { const { u, calls } = await open({ storage: { "gcs-client": null } }); await u.api("/x"); ids.push(calls[0].headers["X-GCS-Client"]); }
  assert.notEqual(ids[0], ids[1]);
});
test("operator name: text of at most 40 characters", async () => {
  for (const [stored, out] of [[null, ""], ["Ay\u015fe", "Ay\u015fe"], ["x".repeat(60), "x".repeat(40)], [12, "12"], [0, ""]]) {
    assert.equal((await open({ storage: { "gcs-name": stored } })).u.operatorName(), out);
  }
});

// ------------------------------------------------------------------ requests
for (const lang of ["en", "tr"]) test(`headers of every request (${lang})`, async () => {
  const { u, calls } = await open({ storage: { "gcs-lang": lang, "gcs-name": "Ay\u015fe\r\nX: 1" } });
  await u.api("/api/flight");
  const h = calls[0].headers;
  assert.equal(calls[0].url, "/api/flight");
  assert.equal(h["X-GCS-Request"], "1");              // CSRF guard of the server
  assert.equal(h["Content-Type"], "application/json");
  assert.equal(h["X-GCS-Lang"], lang);
  assert.equal(h["X-GCS-Name"], "Ay%C5%9Fe%0D%0AX%3A%201");       // header values are ASCII without line breaks
  assert.equal(calls[0].body, undefined);
  assert.equal("X-GCS-Observer" in h, false);
});
test("the body is JSON; an empty object is sent, a missing body is not", async () => {
  const { u, calls } = await open();
  await u.api("/a", { method: "POST", body: { alt: 12.5, arm: false } });
  await u.api("/a", { method: "POST", body: {} });
  await u.api("/a", { method: "POST" });
  assert.deepEqual(calls.map((c) => c.body), ['{"alt":12.5,"arm":false}', "{}", undefined]);
  assert.equal(calls[0].method, "POST");
});
test("extra headers are added and do not remove the standard ones", async () => {
  const { u, calls } = await open();
  await u.api("/a", { headers: { "X-Extra": "1" } });
  assert.equal(calls[0].headers["X-Extra"], "1");
  assert.equal(calls[0].headers["X-GCS-Request"], "1");
});
test("JSON and text answers", async () => {
  const { u } = await open({ answers: [reply({ a: 1 }, { type: "application/json; charset=utf-8" }), reply("a,b\n", { type: "text/csv" }), reply("x", { type: null })] });
  assert.deepEqual(await u.api("/1"), { a: 1 });
  assert.equal(await u.api("/2"), "a,b\n");
  assert.equal(await u.api("/3"), "x");
});
test("time limit: 15 s by default, the given one otherwise, an own signal wins", async (t) => {
  const { u, calls } = await open();
  const seen = [];
  t.mock.method(AbortSignal, "timeout", (ms) => { seen.push(ms); return `signal${ms}`; });
  await u.api("/a"); await u.api("/a", { timeout: 1000 }); await u.api("/a", { signal: "mine" });
  assert.deepEqual(seen, [15000, 1000]);
  assert.deepEqual(calls.map((c) => c.signal), ["signal15000", "signal1000", "mine"]);
});
for (const e of [new TypeError("Failed to fetch"), Object.assign(new Error("timed out"), { name: "TimeoutError" })]) {
  test(`${e.name} of the network reaches the caller and nothing is repeated`, async () => {
    const { u, calls } = await open({ answers: [e] });
    await assert.rejects(u.api("/api/flight/arm", { method: "POST", body: { arm: true } }), e);
    assert.equal(calls.length, 1);
  });
}

// ------------------------------------------------------------------ view state
test("commands carry the mode and age the operator sees, reading does not", async () => {
  const { u, calls } = await open();
  u.setViewState(() => ({ mode: "LOITER", ageMs: 123.6 }));
  for (const o of [{ method: "POST" }, { method: "DELETE" }, { method: "GET" }, {}]) await u.api("/x", o);
  assert.deepEqual(calls.map((c) => [c.headers["X-GCS-Seen-Mode"], c.headers["X-GCS-Seen-Age-Ms"]]),
    [["LOITER", "124"], ["LOITER", "124"], [undefined, undefined], [undefined, undefined]]);
});
for (const [name, v, mode, age] of [["fresh view of age 0", { mode: "AUTO", ageMs: 0 }, "AUTO", "0"], ["no telemetry yet", { mode: undefined, ageMs: null }, undefined, undefined],
  ["no view", null, undefined, undefined]]) {
  test(`view state: ${name}`, async () => {
    const { u, calls } = await open();
    u.setViewState(() => v);
    await u.api("/x", { method: "POST" });
    assert.equal(calls[0].headers["X-GCS-Seen-Mode"], mode);
    assert.equal(calls[0].headers["X-GCS-Seen-Age-Ms"], age);
  });
}
test("the retry after a confirmation reports the view age of that moment, not of the first try", async () => {
  let age = 100;
  const { u, calls } = await open({ answers: [need(), reply({})], confirm: () => { age = 9000; return true; } });
  u.setViewState(() => ({ mode: "AUTO", ageMs: age }));
  await u.api("/x", { method: "POST", body: { a: 1 } });
  assert.deepEqual(calls.map((c) => c.headers["X-GCS-Seen-Age-Ms"]), ["100", "9000"]);
});

// ------------------------------------------------------------------ confirmation
test("confirmation: asked with the reason, repeated once with confirm:true and the same data", async () => {
  const { u, calls, asked } = await open({ answers: [need("150 m is above the limit"), reply({ ok: 1 })] });
  assert.deepEqual(await u.api("/api/flight/takeoff", { method: "POST", body: { alt: 150 }, headers: { "X-Extra": "1" } }), { ok: 1 });
  assert.equal(asked.length, 1);
  assert.match(asked[0], /^150 m is above the limit\n\n/);
  assert.equal(JSON.parse(calls[0].body).confirm, undefined);
  assert.deepEqual(JSON.parse(calls[1].body), { alt: 150, confirm: true });
  assert.deepEqual([calls[1].url, calls[1].method, calls[1].headers["X-Extra"]], ["/api/flight/takeoff", "POST", "1"]);
});
test("refused confirmation: nothing more is sent, the caller gets an error", async () => {
  const { u, calls } = await open({ answers: [need("too high"), reply({})], confirm: () => false });
  await assert.rejects(u.api("/x", { method: "POST", body: { alt: 150 } }), { message: "Cancelled: too high" });
  assert.equal(calls.length, 1);
});
test("a second confirmation demand is an error, not an endless loop", async () => {
  const { u, calls, asked } = await open({ answers: [need("first"), need("second"), reply({})] });
  await assert.rejects(u.api("/x", { method: "POST", body: {} }), { message: "second", status: 409 });
  assert.equal(calls.length, 2);
  assert.equal(asked.length, 1);
});
for (const [path, want] of [["/api/flight/mission", "/api/flight/mission?confirm=true"], ["/r?name=a", "/r?name=a&confirm=true"]]) {
  test(`DELETE ${path} is confirmed in the address, without a body`, async () => {
    const { u, calls } = await open({ answers: [need(), reply({})] });
    await u.api(path, { method: "DELETE" });
    assert.deepEqual([calls[1].url, calls[1].method, calls[1].body], [want, "DELETE", undefined]);
  });
}
test("POST without a body is confirmed with a body", async () => {
  const { u, calls } = await open({ answers: [need(), reply({})] });
  await u.api("/x", { method: "POST" });
  assert.deepEqual(JSON.parse(calls[1].body), { confirm: true });
});
test("the caller's body is not changed by the confirmation", async () => {
  const { u } = await open({ answers: [need(), reply({})] });
  const body = { alt: 150 };
  await u.api("/x", { method: "POST", body });
  assert.deepEqual(body, { alt: 150 });
});
test("reading never asks for a confirmation", async () => {
  const { u, asked } = await open({ answers: [need("no")] });
  await assert.rejects(u.api("/x"), { message: "no" });
  assert.equal(asked.length, 0);
});
test("a refusal without need_confirm is not offered for confirmation", async () => {
  const { u, asked, calls } = await open({ answers: [reply({ detail: { msg: "Vehicle is armed", need_confirm: false } }, { status: 409 })] });
  await assert.rejects(u.api("/x", { method: "POST" }), { message: "Vehicle is armed", status: 409 });
  assert.deepEqual([asked.length, calls.length], [0, 1]);
});
test("the confirmation is asked in Turkish", async () => {
  const { u, asked } = await open({ answers: [need("SEBEP"), reply({})], storage: { "gcs-lang": "tr" } });
  await u.api("/x", { method: "POST" });
  assert.ok(asked[0].startsWith("SEBEP") && !asked[0].includes("Continue"));
});

// ------------------------------------------------------------------ errors
for (const [name, answer, message] of [
  ["text detail", reply({ detail: "Vehicle not connected" }, { status: 409 }), "Vehicle not connected"],
  ["no JSON", { ...reply("oops", { status: 500, statusText: "Internal Server Error" }), json: async () => { throw new SyntaxError(); } }, "Internal Server Error"],
  ["validation", reply({ detail: [{ loc: ["body", "alt"], msg: "not a number" }, { loc: ["body", "items", 2, "lat"], msg: "missing" }, { msg: "bad" }] }, { status: 422 }),
    "alt: not a number; items.2.lat: missing; : bad"],
  ["object without text", reply({ detail: { code: 5 } }, { status: 400 }), '{"code":5}'],
]) test(`error message: ${name}`, async () => {
  const { u } = await open({ answers: [answer] });
  await assert.rejects(u.api("/x", { method: "POST" }), { message, status: answer.status });
});
for (const [status, observer, events] of [[423, false, [423]], [401, false, []], [401, true, [401]], [423, true, [423]], [409, true, []], [500, false, []]]) {
  test(`status ${status} ${observer ? "for an observer" : "for the operator"} announces ${JSON.stringify(events)}`, async () => {
    const { u, refused } = await open({ observer, answers: [reply({ detail: "x" }, { status })] });
    await assert.rejects(u.api("/x"), { status });
    assert.deepEqual(refused, events);
  });
}

// ------------------------------------------------------------------ observer
test("an observer never sends the secret id that owns the control", async () => {
  const { u, calls } = await open({ observer: true, session: "S1" });
  assert.equal(u.OBSERVER, true);
  await u.api("/x");
  assert.equal("X-GCS-Client" in calls[0].headers, false);
  assert.equal(calls[0].headers["X-GCS-Observer"], "S1");
});
test("observer session: none at first, then used and remembered", async () => {
  const { u, calls, window } = await open({ observer: true });
  await u.api("/x"); u.setObserverSession("S2"); await u.api("/x");
  assert.deepEqual(calls.map((c) => c.headers["X-GCS-Observer"]), [undefined, "S2"]);
  assert.equal(window.sessionStorage.getItem("gcs-observer"), "S2");
});
test("the operator page does not send an observer session left in the tab", async () => {
  const { u, calls } = await open({ session: "S1" });
  await u.api("/x");
  assert.equal("X-GCS-Observer" in calls[0].headers, false);
});

test("$ finds inside the given element", async () => {
  const { u, document } = await open({ html: '<p class="a">1</p><div id="d"><p class="a">2</p></div>' });
  assert.equal(u.$(".a").textContent, "1");
  assert.equal(u.$(".a", document.getElementById("d")).textContent, "2");
  assert.equal(u.$("#no"), null);
});
test("download offers the text under the given name and frees it", async () => {
  const { u, window } = await open();
  let blob, name, freed;
  URL.createObjectURL = (b) => { blob = b; return "blob:1"; };
  URL.revokeObjectURL = (x) => { freed = x; };
  window.HTMLAnchorElement.prototype.click = function () { name = this.download; };
  u.download("a.param", "X,1\n");
  assert.deepEqual([name, await blob.text(), freed], ["a.param", "X,1\n", "blob:1"]);
});

test("a name whose 40th character is half an emoji does not stop every request", async () => {
  const { u, calls } = await open({ storage: { "gcs-name": "x".repeat(39) + "🚁" } });
  await u.api("/api/flight");
  assert.equal(calls.length, 1);
});

// ------------------------------------------------------------------ questions in the page
test("a question shows its text as text; answers: OK, Cancel, a typed line", async () => {
  const { document, u } = await open({ confirm: () => HOLD });
  globalThis.prompt = () => HOLD;
  const box = () => document.querySelector("dialog.ask");
  let p = u.ask("<b>Sure?</b>\nline 2");
  assert.equal(box().querySelector("p").textContent, "<b>Sure?</b>\nline 2");
  assert.equal(document.activeElement, box().querySelector(".ghost"), "Enter alone must not agree");
  box().close("ok"); assert.equal(await p, true); assert.equal(box(), null);
  p = u.ask("Sure?"); box().querySelector(".ghost").click(); assert.equal(await p, false);
  p = u.askText("Name", "abc"); assert.equal(box().querySelector("input").value, "abc"); assert.equal(document.activeElement, box().querySelector("input"));
  box().querySelector("input").value = "x"; box().close("ok"); assert.equal(await p, "x");
  p = u.askText("Name"); box().close(); assert.equal(await p, null);
});

// ------------------------------------------------------------------ patch
test("patch keeps the elements, their focus and what is being typed", async () => {
  const { document, u } = await open();
  document.body.innerHTML = "<div id=x></div>"; const x = document.querySelector("#x");
  const html = (a, b, c) => `<p class="${a}">${a}</p><input value="${b}"><input type="checkbox" ${c ? "checked" : ""}><select><option value="1" ${c ? "" : "selected"}>1</option><option value="2" ${c ? "selected" : ""}>2</option></select>`;
  u.patch(x, html("one", "1", false));
  const [p, i, c, s] = x.children, node = p.firstChild;
  u.patch(x, html("two", "2", true));
  assert.deepEqual([...x.children], [p, i, c, s]); assert.equal(p.firstChild, node);
  assert.deepEqual([p.className, p.textContent, i.value, c.checked, s.value], ["two", "two", "2", true, "2"]);
  i.focus(); i.value = "typing"; u.patch(x, html("two", "3", false));
  assert.equal(i.value, "typing"); assert.equal(document.activeElement, i); assert.equal(c.checked, false);
  i.blur(); u.patch(x, html("two", "3", false)); assert.equal(i.value, "3");
  c.checked = true; u.patch(x, html("two", "3", false)); assert.equal(c.checked, false, "the page decides, not an old click");
});
test("patch gives the same result as innerHTML", async () => {
  const { document, u } = await open();
  const a = document.createElement("div"), b = document.createElement("div");
  for (const html of ["", "text", "<b>1</b><i>2</i>", "<i>2</i>", "x<b a=1>y</b>z", "<table><tbody><tr><td>1</td></tr></tbody></table>", "<b c=2></b><!--k-->", "&lt;b&gt;", ""]) {
    u.patch(a, html); b.innerHTML = html; assert.equal(a.innerHTML, b.innerHTML);
  }
});
