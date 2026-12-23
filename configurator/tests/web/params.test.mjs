import test from "node:test";
import assert from "node:assert/strict";
import { reply } from "./helpers.mjs";
import { setup } from "./leaflet_plan.mjs";

const f32 = Math.fround;                 // values arrive from the vehicle as 32-bit floats
const LIST = [
  { name: "ACRO_YAW_P", value: 4.5, h: "Yaw rate gain", u: "", r: [1, 10], v: null },
  { name: "ATC_RAT_RLL_P", value: f32(0.135), h: "Roll rate P", u: "", r: ["0.01", "0.5"], v: null },
  { name: "BATT_LOW_VOLT", value: f32(16.8), h: "Low battery voltage", u: "V", r: null, v: null },
  { name: "FS_THR_ENABLE", value: 1, h: "Throttle failsafe", u: null, r: null, v: { 0: "Disabled", 1: "Always RTL", 2: "Continue", 10: "Ten" } },
  { name: "SERIAL1_BAUD", value: 57, h: null, u: null, r: null, v: { 57: "57600", 115: "115200" } },
  { name: "SERIAL2_BAUD", value: 33, h: null, u: null, r: null, v: { 57: "57600", 115: "115200" } },
];
const ST = { connected: true, params_complete: true, firmware: "4.6.0", armed: false };
const echo = (b) => ({ name: b.name, value: f32(b.value) });

async function page({ list = LIST, st = ST, ...o } = {}) {
  let served = structuredClone(list);
  const t = await setup({ ...o, st: { ...st }, routes: { "GET /api/vehicle/params": () => structuredClone(served), "POST /api/vehicle/param": echo, "POST /api/vehicle/refresh": { ok: true }, ...o.routes } });
  t.serve = (l) => { served = l; };
  t.p = (await t.mod("params.js")).initParams(t.ctx);
  t.S.view = "params"; t.p.show(); await t.settle();
  t.names = () => t.$$("#pv-body .nm").map((e) => e.textContent);
  t.box = (n) => t.$(`#pv-body [data-p="${n}"]`);
  t.set = (n, v) => t.type(`#pv-body [data-p="${n}"]`, v);
  t.press = async (sel) => { await t.$(sel).onclick(); await t.settle(); };
  t.written = () => t.sent("POST", "/api/vehicle/param").map((c) => [c.body.name, c.body.value]);
  t.gets = () => t.sent("GET", "/api/vehicle/params").length;
  return t;
}

// ------------------------------------------------------------------ list
test("the list shows every parameter, without float32 noise", async () => {
  const t = await page();
  assert.deepEqual(t.names(), LIST.map((p) => p.name));
  assert.deepEqual([t.box("ATC_RAT_RLL_P").value, t.box("BATT_LOW_VOLT").value, t.box("FS_THR_ENABLE").value], ["0.135", "16.8", "1"]);
  assert.match(t.$("#pv-info").textContent, /^6 \/ 6 parameters/);
});
test("values with names: selection, or a free number when the value is not in the list", async () => {
  const t = await page();
  assert.deepEqual([...t.box("FS_THR_ENABLE").options].map((o) => o.textContent), ["0: Disabled", "1: Always RTL", "2: Continue", "10: Ten"]);
  assert.equal(t.box("SERIAL2_BAUD").tagName, "INPUT");
  assert.equal(t.box("SERIAL2_BAUD").value, "33");
  assert.equal(t.$("#dl-SERIAL2_BAUD").children.length, 2);
});
for (const [q, want] of [["fs_", ["FS_THR_ENABLE"]], ["  LOW battery ", ["BATT_LOW_VOLT"]], ["rate", ["ACRO_YAW_P", "ATC_RAT_RLL_P"]], ["zzz", []], ["", LIST.map((p) => p.name)], ["(", []]]) {
  test(`search "${q}"`, async () => {
    const t = await page();
    t.type("#pv-q", q, "input");
    assert.deepEqual(t.names(), want);
  });
}
test("groups: numbered groups belong together", async () => {
  const t = await page();
  assert.deepEqual(t.$$("#pv-groups button").map((b) => b.textContent), ["All 6", "ACRO 1", "ATC 1", "BATT 1", "FS 1", "SERIAL 2"]);
  t.$('#pv-groups [data-g="SERIAL"]').click();
  assert.deepEqual(t.names(), ["SERIAL1_BAUD", "SERIAL2_BAUD"]);
  t.$('#pv-groups [data-g=""] span').click();
  assert.equal(t.names().length, 6);
});
test("favourites are kept in the browser", async () => {
  const t = await page();
  t.$('[data-fav="FS_THR_ENABLE"]').click(); t.$('[data-fav="ACRO_YAW_P"]').click(); t.$('[data-fav="ACRO_YAW_P"]').click();
  assert.deepEqual(t.stored("gcs-param-favs"), ["FS_THR_ENABLE"]);
  t.$("#pv-fav").checked = true; t.type("#pv-fav", "on");
  assert.deepEqual(t.names(), ["FS_THR_ENABLE"]);
});
for (const bad of ["x", { a: 1 }, 5, [1, null, { a: 1 }]]) test(`corrupt favourites ${JSON.stringify(bad)}`, async () => {
  const t = await page({ storage: { "gcs-param-favs": bad } });
  assert.equal(t.$$("#pv-body button.on").length, 0);
  assert.equal(t.names().length, 6);
});
test("a long list is cut to 500 rows, the rest can be searched", async () => {
  const t = await page({ list: Array.from({ length: 1200 }, (_, i) => ({ name: `P_${String(i).padStart(4, "0")}`, value: i })) });
  assert.equal(t.names().length, 500);
  assert.match(t.$("#pv-body").textContent, /First 500 results/);
  t.type("#pv-q", "P_1199", "input");
  assert.deepEqual(t.names(), ["P_1199"]);
});
test("texts of the vehicle description are escaped everywhere", async () => {
  const x = `"><img src=x onerror=alert(1)>`;
  const t = await page({ list: [{ name: x, value: 1, h: x, u: x, r: [x, x], v: { 1: x, 2: x } }, { name: `A${x}`, value: 9, v: { 1: x } }] });
  assert.equal(t.$("#pv-body img, #pv-groups img"), null);
  assert.equal(t.names()[0], x);
});

// ------------------------------------------------------------------ editing
test("an edit is pending only; nothing is sent", async () => {
  const t = await page();
  t.set("ACRO_YAW_P", "6");
  assert.equal(t.p.pendingCount(), 1);
  assert.deepEqual(t.written(), []);
  const row = t.box("ACRO_YAW_P").closest("tr");
  assert.ok(row.classList.contains("pend"));
  assert.match(row.textContent, /old: 4\.5/);
  assert.equal(t.$("#pv-write").textContent, "Write changes (1)");
  assert.equal(t.$("#pv-write").disabled, false);
  assert.equal(t.$('#pv-groups [data-g="ACRO"]').classList.contains("pend"), true);
});
test("typing the old value again removes the change", async () => {
  const t = await page();
  t.set("ATC_RAT_RLL_P", "0.2"); t.set("ATC_RAT_RLL_P", "0.135");
  t.set("FS_THR_ENABLE", "2"); t.set("FS_THR_ENABLE", "1");
  assert.equal(t.p.pendingCount(), 0);
  assert.equal(t.$("#pv-write").disabled, true);
});
test("small but real changes are kept", async () => {
  const t = await page();
  t.set("ATC_RAT_RLL_P", "0.13501");
  assert.equal(t.p.pendingCount(), 1);
});
for (const v of ["", "abc"]) test(`"${v}" is refused, the value stays`, async () => {
  const t = await page();
  t.set("ACRO_YAW_P", v);
  assert.deepEqual([t.p.pendingCount(), t.errors().length, t.box("ACRO_YAW_P").value], [0, 1, "4.5"]);
});
for (const [v, bad] of [["1", false], ["10", false], ["0.99", true], ["10.01", true], ["-1", true]]) test(`range 1..10: ${v} is ${bad ? "marked" : "accepted"}`, async () => {
  const t = await page();
  t.set("ACRO_YAW_P", v);
  assert.equal(t.box("ACRO_YAW_P").closest("tr").classList.contains("bad"), bad);
  await t.press("#pv-write");
  assert.equal(/OUT OF RANGE/.test(t.asked[0]), bad);
});
test("0 is a value", async () => {
  const t = await page();
  t.set("FS_THR_ENABLE", "0");
  await t.press("#pv-write");
  assert.deepEqual(t.written(), [["FS_THR_ENABLE", 0]]);
});
test("show only modified", async () => {
  const t = await page();
  t.set("BATT_LOW_VOLT", "17");
  t.$("#pv-mod").checked = true; t.type("#pv-mod", "on");
  assert.deepEqual(t.names(), ["BATT_LOW_VOLT"]);
});
for (const yes of [true, false]) test(`undo, answer ${yes}`, async () => {
  const t = await page({ confirm: yes });
  t.set("ACRO_YAW_P", "6"); await t.$("#pv-undo").onclick();
  assert.equal(t.p.pendingCount(), yes ? 0 : 1);
  assert.equal(t.box("ACRO_YAW_P").value, yes ? "4.5" : "6");
});
test("Enter leaves the field", async () => {
  const t = await page(), b = t.box("ACRO_YAW_P");
  b.focus(); t.key("Escape", b); assert.equal(t.document.activeElement, b);
  t.key("Enter", b); assert.notEqual(t.document.activeElement, b);
});

// ------------------------------------------------------------------ bit masks, description, reboot
const GNSS = { name: "GPS1_GNSS_MODE", value: 65, h: "GNSS system configuration", d: "Bitmask for what <GNSS> system to use", b: { 0: "GPS", 1: "SBAS", 6: "GLONASS", 31: "Last" }, rb: true };
test("a bit mask names what is set, and can be changed bit by bit", async () => {
  const t = await page({ list: [...LIST, GNSS] }), row = () => t.box("GPS1_GNSS_MODE").closest("tr");
  assert.match(row().querySelector(".pv-bits").textContent, /^GPS \+ GLONASS$/);
  assert.equal(row().querySelector(".ds").title, "Bitmask for what <GNSS> system to use");
  assert.match(row().querySelector(".ds").textContent, /after a reboot/);
  row().querySelector("[data-bits]").click();
  const bit = (k) => row().querySelector(`[data-bit="${k}"]`), flip = (k, on) => { bit(k).checked = on; bit(k).dispatchEvent(new t.window.Event("change", { bubbles: true })); };
  assert.deepEqual([...row().querySelectorAll("[data-bit]")].map((b) => b.checked), [true, false, true, false]);
  flip(1, true); assert.equal(t.box("GPS1_GNSS_MODE").value, "67");
  flip(0, false); assert.equal(t.box("GPS1_GNSS_MODE").value, "66");
  flip(31, true); assert.equal(t.box("GPS1_GNSS_MODE").value, String(66 - 2 ** 31));        // ArduPilot keeps signed numbers
  flip(31, false); flip(1, false); flip(0, true); assert.equal(t.p.pendingCount(), 0);
  t.box("GPS1_GNSS_MODE").closest("tr").querySelector("[data-bits]").click();
  assert.equal(row().querySelector("[data-bit]"), null);
});
for (const [v, text] of [[0, "nothing set"], [-1, "GPS + SBAS + GLONASS + Last"], [4, "nothing set"]]) test(`bit mask ${v}`, async () => {
  const t = await page({ list: [{ ...GNSS, value: v }] });
  assert.equal(t.$("#pv-body .pv-bits").textContent.trim(), text);
});
for (const [name, hint] of [["GPS1_GNSS_MODE", true], ["ACRO_YAW_P", false]]) test(`hint about a reboot after writing ${name}: ${hint}`, async () => {
  const t = await page({ list: [...LIST, GNSS] });
  t.set(name, "3"); await t.press("#pv-write");
  assert.equal(/after the autopilot is rebooted/.test(t.toasts.at(-1).text), hint);
});
test("a file never brings FORMAT_VERSION, which would erase all parameters", async () => {
  const t = await page({ list: [...LIST, { name: "FORMAT_VERSION", value: 120, h: null }] });
  await t.$("#pv-file").onchange({ target: { files: [new File(["FORMAT_VERSION,119\nACRO_YAW_P,6\n"], "a.param")] } });
  assert.equal(t.p.pendingCount(), 1);
  assert.match(t.toasts.at(-1).text, /FORMAT_VERSION is left out/);
});
test("changes that are not written yet survive a list that is only half there", async () => {
  const t = await page();
  t.set("ACRO_YAW_P", "6"); t.set("SERIAL2_BAUD", "57");
  t.serve([]); t.S.st.params_complete = false; t.S.st.params_loading = true; t.p.onTelemetry(); await t.settle();
  assert.equal(t.p.pendingCount(), 2);
  t.serve(LIST); t.S.st.params_complete = true; t.S.st.params_loading = false; t.p.onTelemetry(); await t.settle();
  assert.deepEqual([t.p.pendingCount(), t.box("ACRO_YAW_P").value], [2, "6"]);
});
test("an incomplete list that is not being read says so", async () => {
  const t = await page({ st: { ...ST, params_complete: false, params_loading: false } });
  assert.match(t.$("#pv-info").textContent, /not complete.*Re-read from vehicle/);
});

// ------------------------------------------------------------------ writing
test("write: exact values, one after the other, the list takes what the vehicle answers", async () => {
  const t = await page();
  t.set("ACRO_YAW_P", "6.123456789"); t.set("FS_THR_ENABLE", "2");
  await t.press("#pv-write");
  assert.deepEqual(t.written(), [["ACRO_YAW_P", 6.123456789], ["FS_THR_ENABLE", 2]]);
  assert.match(t.asked[0], /ACRO_YAW_P: 4\.5 → 6\.123457/);
  assert.match(t.asked[0], /FS_THR_ENABLE: 1 → 2/);
  assert.deepEqual([t.p.pendingCount(), t.$("#pv-write").disabled, t.box("ACRO_YAW_P").value], [0, true, "6.123457"]);
  assert.match(t.toasts.at(-1).text, /^2 parameters written/);
});
test("write refused in the question: nothing is sent, the changes stay", async () => {
  const t = await page({ confirm: false });
  t.set("ACRO_YAW_P", "6");
  await t.press("#pv-write");
  assert.deepEqual([t.written().length, t.p.pendingCount()], [0, 1]);
});
test("write without changes does not ask", async () => { const t = await page(); await t.press("#pv-write"); assert.equal(t.asked.length, 0); });
test("one refused parameter: the others are written, it stays pending and is named", async () => {
  const t = await page({ routes: { "POST /api/vehicle/param": (b) => (b.name === "BATT_LOW_VOLT" ? reply({ detail: "not verified" }, { status: 409 }) : echo(b)) } });
  t.set("ACRO_YAW_P", "6"); t.set("BATT_LOW_VOLT", "15"); t.set("FS_THR_ENABLE", "0");
  await t.press("#pv-write");
  assert.equal(t.written().length, 3);
  assert.equal(t.p.pendingCount(), 1);
  assert.match(t.errors()[0], /2 written, 1 failed — BATT_LOW_VOLT: not verified/);
  assert.equal(t.box("BATT_LOW_VOLT").value, "15");
  assert.equal(t.$("#pv-write").disabled, false);
});
test("the button is locked while writing", async () => {
  let release; const gate = new Promise((r) => { release = r; });
  const t = await page({ routes: { "POST /api/vehicle/param": async (b) => { await gate; return echo(b); } } });
  t.set("ACRO_YAW_P", "6");
  const done = t.$("#pv-write").onclick(); await new Promise((r) => setImmediate(r));
  assert.equal(t.$("#pv-write").disabled, true);
  t.type("#pv-q", "ACRO", "input");                 // a redraw must not unlock it
  assert.equal(t.$("#pv-write").disabled, true);
  release(); await done;
  assert.equal(t.written().length, 1);
});
test("the question lists 25 changes and counts the rest", async () => {
  const t = await page({ list: Array.from({ length: 30 }, (_, i) => ({ name: `P_${i}`, value: 0 })) });
  for (let i = 0; i < 30; i++) t.set(`P_${i}`, "1");
  await t.press("#pv-write");
  assert.equal(t.asked[0].match(/→/g).length, 25);
  assert.match(t.asked[0], /and 5 more/);
  assert.equal(t.written().length, 30);
});
for (const [n, note] of [["SERIAL1_BAUD", true], ["ACRO_YAW_P", false]]) test(`reboot note after ${n}: ${note}`, async () => {
  const t = await page({ list: LIST.map((p) => ({ ...p, rb: p.name === "SERIAL1_BAUD" })) });
  t.set(n, n === "SERIAL1_BAUD" ? "115" : "5");
  await t.press("#pv-write");
  assert.equal(t.toasts.some((x) => /rebooted/.test(x.text)), note);
});
for (const [name, st] of [["not connected", { connected: false }], ["list incomplete", { params_complete: false }]]) test(`writing is locked: ${name}`, async () => {
  const t = await page();
  t.set("ACRO_YAW_P", "6");
  Object.assign(t.S.st, st);
  t.type("#pv-q", "", "input");
  assert.equal(t.$("#pv-write").disabled, true);
});
test("an armed vehicle is mentioned", async () => assert.match((await page({ st: { ...ST, armed: true } })).$("#pv-info").textContent, /ARMED/));

// ------------------------------------------------------------------ connection
test("the list is read again when it completes or the firmware changes, not at every telemetry", async () => {
  const t = await page({ st: { ...ST, params_complete: false } });
  assert.equal(t.gets(), 1);
  t.p.onTelemetry(); t.p.show(); await t.settle(); assert.equal(t.gets(), 1);
  t.S.st.params_complete = true; t.p.onTelemetry(); t.p.onTelemetry(); await t.settle(); assert.equal(t.gets(), 2);
  t.S.st.firmware = "4.7.0"; t.p.onTelemetry(); await t.settle(); assert.equal(t.gets(), 3);
});
test("link lost: unwritten changes are discarded and never reach the next vehicle", async () => {
  const t = await page();
  t.set("ACRO_YAW_P", "6");
  t.S.st = { connected: false }; t.p.onTelemetry(); await t.settle();
  assert.equal(t.p.pendingCount(), 0);
  assert.equal(t.errors().length, 1);
  t.S.st = { ...ST }; t.p.onTelemetry(); await t.settle();
  assert.equal(t.p.pendingCount(), 0);
  assert.equal(t.names().length, 6);
  await t.press("#pv-write");
  assert.deepEqual(t.written(), []);
});
test("changes of parameters that no longer exist are dropped when the list is read again", async () => {
  const t = await page();
  t.set("ACRO_YAW_P", "6"); t.set("FS_THR_ENABLE", "2");
  t.serve(LIST.slice(1)); t.S.st.params_complete = false; t.p.onTelemetry(); await t.settle();
  t.S.st.params_complete = true; t.p.onTelemetry(); await t.settle();
  assert.equal(t.p.pendingCount(), 1);
});
test("a failed read is shown", async () => {
  const t = await page({ routes: { "GET /api/vehicle/params": reply({ detail: "no" }, { status: 500 }) } });
  assert.deepEqual(t.errors(), ["no"]);
});
test("re-read asks when there are changes, keeps them and reads the list again", async () => {
  const t = await page({ confirm: false });
  await t.press("#pv-reload");
  assert.deepEqual([t.asked.length, t.sent("POST", "/api/vehicle/refresh").length], [0, 1]);
  t.set("ACRO_YAW_P", "6");
  await t.press("#pv-reload");
  assert.deepEqual([t.asked.length, t.sent("POST", "/api/vehicle/refresh").length], [1, 1]);
  t.answers.confirm = true;
  await t.press("#pv-reload");
  assert.deepEqual([t.sent("POST", "/api/vehicle/refresh").length, t.p.pendingCount()], [2, 1]);
  const n = t.gets(); t.p.onTelemetry(); await t.settle();
  assert.equal(t.gets(), n + 1);
});

// ------------------------------------------------------------------ files
test("saved file: NAME,VALUE for every parameter", async () => {
  const t = await page();
  t.$("#pv-save").onclick();
  const lines = (await t.fileText()).trim().split("\n");
  assert.match(lines[0], /^#.*4\.6\.0/);
  assert.deepEqual(lines.slice(1), ["ACRO_YAW_P,4.5", "ATC_RAT_RLL_P,0.135", "BATT_LOW_VOLT,16.8", "FS_THR_ENABLE,1", "SERIAL1_BAUD,57", "SERIAL2_BAUD,33"]);
  assert.match(t.files[0].name, /\.param$/);
});
test("nothing to save", async () => { const t = await page({ list: [] }); t.$("#pv-save").onclick(); assert.deepEqual([t.files.length, t.errors().length], [0, 1]); });
test("loading the saved file changes nothing", async () => {
  const t = await page({ list: [...LIST, ...[1e-7, -0.0012345, 1048574, 0, 99999.9, 3.14159274, 1.1754944e-38].map((v, i) => ({ name: `T_${i}`, value: f32(v) }))] });
  t.$("#pv-save").onclick();
  await t.load("#pv-file", await t.fileText());
  assert.equal(t.p.pendingCount(), 0);
});
for (const [name, value] of [["bit mask 2^25", 2 ** 25], ["device id 13107458", 13107458], ["negative", -(2 ** 26)], ["2^31", 2 ** 31]]) {
  test(`large integers are shown and saved exactly: ${name}`, async () => {
    const t = await page({ list: [{ name: "CAN_D1_UC_ESC_BM", value }] });
    t.$("#pv-save").onclick();
    assert.equal((await t.fileText()).trim().split("\n")[1], `CAN_D1_UC_ESC_BM,${value}`);
    assert.equal(Number(t.box("CAN_D1_UC_ESC_BM").value), value);
  });
}
for (const [name, text, want] of [
  ["comma", "ACRO_YAW_P,6", 6], ["spaces", "ACRO_YAW_P   6.5", 6.5], ["tab", "ACRO_YAW_P\t6", 6], ["equals", "ACRO_YAW_P = 6", 6], ["lower case", "acro_yaw_p,6", 6], ["exponent", "ACRO_YAW_P,6.5e-1", 0.65],
  ["negative", "ACRO_YAW_P,-3", -3], ["comment after the value", "ACRO_YAW_P,6 # test", 6], ["Windows line ends", "# x\r\n\r\nACRO_YAW_P,6\r\n", 6], ["the last one counts", "ACRO_YAW_P,5\nACRO_YAW_P,6", 6],
]) test(`load: ${name}`, async () => {
  const t = await page();
  await t.load("#pv-file", text);
  assert.equal(t.p.pendingCount(), 1);
  assert.deepEqual(t.written(), []);                    // loading a file never writes
  assert.equal(t.$("#pv-mod").checked, true);
  await t.press("#pv-write");
  assert.deepEqual(t.written(), [["ACRO_YAW_P", want]]);
});
for (const text of ["", "# only\n#comments", "ACRO_YAW_P", "ACRO_YAW_P,", "ACRO_YAW_P,abc", "ACRO_YAW_P,1.2.3", "ACRO_YAW_P,-", "ACRO_YAW_P,nan", "ACRO_YAW_P,1e999", "=5", "<b>,5", "ACRO_YAW_P_TOO_LONG_NAME,5"]) {
  test(`load ignores ${JSON.stringify(text)}`, async () => {
    const t = await page();
    await t.load("#pv-file", text);
    assert.equal(t.p.pendingCount(), 0);
    assert.equal(t.toasts.at(-1).cls, "err");
  });
}
test("load reports different, equal and unknown parameters", async () => {
  const t = await page();
  await t.load("#pv-file", "ACRO_YAW_P,6\nATC_RAT_RLL_P,0.135\nNOT_HERE,1\nFS_THR_ENABLE,1");
  assert.match(t.toasts.at(-1).text, /1 different .*2 equal.*1 not on this vehicle \(NOT_HERE/);
  assert.equal(t.p.pendingCount(), 1);
});
test("a very large file is refused before it is read", async () => {
  const t = await page();
  await t.load("#pv-file", "ACRO_YAW_P,6", 2_000_001);
  assert.deepEqual([t.p.pendingCount(), t.errors().length], [0, 1]);
});
test("no file chosen", async () => { const t = await page(); await t.$("#pv-file").onchange({ target: { files: [] } }); assert.equal(t.toasts.length, 0); });
for (const [name, text] of [["the value of the vehicle", "ACRO_YAW_P,4.5"], ["first another, then the value of the vehicle", "ACRO_YAW_P,9\nACRO_YAW_P,4.5"]]) {
  test(`the file wins over an earlier edit: ${name}`, async () => {
    const t = await page();
    t.set("ACRO_YAW_P", "9");
    await t.load("#pv-file", text);
    assert.equal(t.p.pendingCount(), 0);
  });
}
for (const [text, wrong] of [["ACRO_YAW_P,4,7", 4], ["ACRO_YAW_P,0x10", 0]]) {
  test(`an unreadable number is not cut: ${text}`, async () => {
    const t = await page();
    t.set("ACRO_YAW_P", "8");
    await t.load("#pv-file", text);
    await t.press("#pv-write");
    assert.ok(!t.written().some(([, v]) => v === wrong), JSON.stringify(t.written()));
  });
}
test("Turkish page: same data", async () => {
  const t = await page({ language: "tr" });
  t.set("ACRO_YAW_P", "6");
  assert.doesNotMatch(t.$("#pv-write").textContent, /Write/);
  await t.press("#pv-write");
  assert.deepEqual(t.written(), [["ACRO_YAW_P", 6]]);
});
test("a failed re-read is reported", async () => {
  const t = await page({ routes: { "POST /api/vehicle/refresh": reply({ detail: "Vehicle not connected" }, { status: 409 }) } });
  await t.press("#pv-reload");
  assert.deepEqual(t.errors(), ["Vehicle not connected"]);
});

// ------------------------------------------------------------------ regressions of the corrections
for (const [name, st] of [["link lost", { connected: false }], ["another firmware", { ...ST, firmware: "4.5.7" }], ["another kind of vehicle", { ...ST, autopilot: "ArduPlane" }], ["a recording is played", { ...ST, replay: { file: "a" } }]]) {
  test(`on another screen, ${name}: the changes are discarded, nothing is loaded`, async () => {
    const t = await page();
    t.set("ACRO_YAW_P", "6"); t.S.view = "data";
    const n = t.gets();
    t.S.st = st; t.p.onTelemetry(); await t.settle();
    assert.deepEqual([t.p.pendingCount(), t.errors().length, t.gets()], [0, 1, n]);
    t.p.onTelemetry(); assert.equal(t.errors().length, 1);                          // told once
    t.S.st = { ...ST }; t.p.onTelemetry();
    t.serve([{ name: "ACRO_YAW_P", value: 9 }]); t.S.view = "params"; t.p.show(); await t.settle();
    assert.equal(t.box("ACRO_YAW_P").value, "9");                                  // values of the new vehicle, same firmware
    assert.equal(t.p.pendingCount(), 0);
  });
}
test("the changes stay on another screen, during a re-read and while the server does not answer", async () => {
  const t = await page();
  t.set("ACRO_YAW_P", "6"); t.S.view = "data";
  t.p.onTelemetry();
  t.S.st.params_complete = false; t.p.onTelemetry();
  t.S.st = null; t.p.onTelemetry();
  t.S.st = { ...ST }; t.p.onTelemetry();
  assert.equal(t.p.pendingCount(), 1);
});
test("link lost while writing: the rest is not sent", async () => {
  const t = await page({ routes: { "POST /api/vehicle/param": (b) => { t.S.st = { connected: false }; t.p.onTelemetry(); return echo(b); } } });
  t.set("ACRO_YAW_P", "6"); t.set("FS_THR_ENABLE", "0");
  await t.press("#pv-write");
  assert.deepEqual(t.written(), [["ACRO_YAW_P", 6]]);
  assert.match(t.errors().at(-1), /1 written, 1 failed/);
});
test("a change of 1 in a large bit mask is a change", async () => {
  const t = await page({ list: [{ name: "CAN_D1_UC_ESC_BM", value: 2 ** 23 }] });
  t.set("CAN_D1_UC_ESC_BM", String(2 ** 23 + 1));
  await t.press("#pv-write");
  assert.deepEqual(t.written(), [["CAN_D1_UC_ESC_BM", 2 ** 23 + 1]]);
});
test("lines that could not be read are counted", async () => {
  const t = await page();
  await t.load("#pv-file", "ACRO_YAW_P,6\nFS_THR_ENABLE,1,5\nBATT_LOW_VOLT,1.2.3");
  assert.match(t.toasts.at(-1).text, /2 lines could not be read/);
  assert.equal(t.p.pendingCount(), 1);
});
