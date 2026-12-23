// Flight screen: commands that would end something the operator did not think of.
import test, { describe } from "node:test";
import assert from "node:assert/strict";
import { openFly, state } from "./leaflet_fly.mjs";

let F;
const goto = () => F.server.sent("/api/flight/goto").at(-1).body;

describe("changing the altitude", () => {
  test("sends the altitude alone: with a position a hovering QuadPlane flew away", async () => {
    F = await openFly({ st: state({ armed: true, mode: "GUIDED" }), routes: { "POST /api/flight/altitude": { ok: true } } });
    await F.set("#chg-alt", "40"); await F.click("#btn-chg-alt");
    assert.deepEqual(F.server.sent("/api/flight/altitude").map((x) => x.body), [{ alt: 40 }]);
    assert.equal(F.server.sent("/api/flight/goto").length, 0);
  });
});

describe("fly here", () => {
  const fly = async (aim_alt, alt) => {
    F = await openFly({ st: state({ armed: true, mode: "GUIDED", aim_alt }, { alt }), routes: { "POST /api/flight/goto": { ok: true } } });
    await F.menu(39.93, 32.84); await F.click('#ctx button[data-a="goto"]');
    return goto().alt;
  };
  test("while it climbs: at the altitude it was sent to", async () => assert.equal(await fly(30, 5), 30));
  test("no altitude ordered: at the height it has", async () => assert.equal(await fly(null, 22), 22));
  test("the suggestion for another altitude is the ordered one as well", async () => {
    F = await openFly({ st: state({ armed: true, mode: "GUIDED", aim_alt: 30 }, { alt: 5 }), routes: { "POST /api/flight/goto": { ok: true } } });
    F.dialogs.prompt = "45"; await F.menu(39.93, 32.84); await F.click('#ctx button[data-a="gotoalt"]');
    assert.equal(F.dialogs.prompts[0][1], "30"); assert.equal(goto().alt, 45);
  });
});

describe("disconnecting", () => {
  const press = async (st, answer) => {
    F = await openFly({ st, routes: { "POST /api/vehicle/disconnect": {} } }); F.dialogs.confirm = answer;
    await F.click("#btn-connect");
    return [F.dialogs.asked.length, F.server.sent("/api/vehicle/disconnect").length];
  };
  test("an armed vehicle: asks, and a no keeps the link", async () => assert.deepEqual(await press(state({ armed: true }), false), [1, 0]));
  test("an armed vehicle: yes", async () => assert.deepEqual(await press(state({ armed: true }), true), [1, 1]));
  test("a vehicle that is not armed, and the simulator: no question", async () => {
    assert.deepEqual(await press(state(), false), [0, 1]);
    assert.deepEqual(await press(state({ armed: true, simulated: true }), false), [0, 1]);
  });
});

describe("Restart mission", () => {
  const said = async (mode) => {
    F = await openFly({ st: state({ armed: true, mode }), routes: { "POST /api/flight/mission/current": { ok: true } } });
    await F.click("#btn-mission-restart");
    assert.deepEqual(F.server.sent("/api/flight/mission/current").at(-1).body, { seq: 1 });
    return F.document.body.textContent;
  };
  test("outside AUTO: says that nothing flies yet", async () => assert.match(await said("GUIDED"), /Mission restarted from point 1 — the vehicle flies there when you switch to AUTO/));
  test("in AUTO: no such note", async () => assert.doesNotMatch(await said("AUTO"), /when you switch to AUTO/));
});
