import test from "node:test";
import assert from "node:assert/strict";
import {
  aimFromAxes,
  chooseKeeperAim,
  createPenaltyShootout,
  movePenaltyAim,
  PENALTY_SHOT_LIMIT,
  resolvePenaltyShot,
} from "./penaltyShootout.js";

test("aim input is clamped and keyboard movement stays in the goal grid", () => {
  assert.deepEqual(aimFromAxes(-1.5, 0.4), { x: -1, y: 1 });
  assert.deepEqual(aimFromAxes(0.2, -0.2), { x: 0, y: 0 });
  assert.deepEqual(aimFromAxes(0.5, -0.5), { x: 1, y: -1 });
  assert.deepEqual(movePenaltyAim({ x: 0, y: 0 }, "left"), { x: -1, y: 0 });
  assert.deepEqual(movePenaltyAim({ x: -1, y: 0 }, "left"), { x: -1, y: 0 });
  assert.deepEqual(movePenaltyAim({ x: 0, y: 0 }, "up"), { x: 0, y: -1 });
});

test("a shot scores or is saved based on whether the keeper reaches its lane", () => {
  const first = resolvePenaltyShot(
    createPenaltyShootout(),
    { x: -1, y: 1 },
    { x: 1, y: 1 },
  );
  assert.equal(first.goals, 1);
  assert.equal(first.saves, 0);
  assert.equal(first.lastShot.result, "goal");

  const second = resolvePenaltyShot(
    first,
    { x: 0, y: 0 },
    { x: 0, y: 0 },
  );
  assert.equal(second.goals, 1);
  assert.equal(second.saves, 1);
  assert.equal(second.lastShot.result, "saved");
});

test("the shootout finishes after five shots and rejects another kick", () => {
  let state = createPenaltyShootout();
  for (let shot = 0; shot < PENALTY_SHOT_LIMIT; shot += 1) {
    state = resolvePenaltyShot(state, { x: -1, y: -1 }, { x: 1, y: 1 });
  }

  assert.equal(state.status, "finished");
  assert.equal(state.shotsTaken, PENALTY_SHOT_LIMIT);
  assert.throws(
    () => resolvePenaltyShot(state, { x: 0, y: 0 }, { x: 1, y: 1 }),
    /shootout is finished/,
  );
});

test("keeper aim uses the supplied random source", () => {
  assert.deepEqual(chooseKeeperAim(() => 0), { x: -1, y: -1 });
  assert.deepEqual(chooseKeeperAim(() => 0.99), { x: 1, y: 1 });
});
