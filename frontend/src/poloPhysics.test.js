import assert from "node:assert/strict";
import test from "node:test";

import {
  createPoloGame,
  startPoloSwing,
  stepPoloGame,
} from "./poloPhysics.js";

const noControls = {
  forward: false,
  backward: false,
  left: false,
  right: false,
};

test("the player accelerates in the direction the horse faces", () => {
  const game = createPoloGame();
  const next = stepPoloGame(
    game,
    { ...noControls, forward: true },
    0.05,
    50,
  );

  assert.ok(next.player.x > game.player.x);
  assert.equal(next.player.y, game.player.y);
  assert.ok(next.player.speed > 0);
});

test("the ball rebounds from the field boundary outside the goal mouth", () => {
  const game = createPoloGame();
  game.ball = { x: 14, y: 80, vx: -150, vy: 0 };
  const next = stepPoloGame(game, noControls, 0.05, 50);

  assert.equal(next.score.player, 0);
  assert.equal(next.ball.x, 11);
  assert.ok(next.ball.vx > 0);
});

test("a ball crossing the goal mouth awards a goal and resets play", () => {
  const game = createPoloGame();
  game.ball = { x: 1186, y: 300, vx: 150, vy: 0 };
  const next = stepPoloGame(game, noControls, 0.05, 50);

  assert.equal(next.score.player, 1);
  assert.deepEqual(next.ball, { x: 600, y: 300, vx: 0, vy: 0 });
  assert.equal(next.status, "active");
});

test("the match finishes when a side reaches three goals", () => {
  const game = createPoloGame();
  game.score.player = 2;
  game.ball = { x: 1186, y: 300, vx: 150, vy: 0 };
  const next = stepPoloGame(game, noControls, 0.05, 50);

  assert.equal(next.score.player, 3);
  assert.equal(next.status, "finished");
  assert.equal(next.winner, "player");
  assert.equal(stepPoloGame(next, noControls, 0.05, 100), next);
});

test("a timed mallet swing strikes the ball in front of the player", () => {
  const game = createPoloGame();
  game.player = { x: 300, y: 300, angle: 0, speed: 0 };
  game.ball = { x: 355, y: 300, vx: 0, vy: 0 };
  const swinging = startPoloSwing(game, 0);
  const next = stepPoloGame(swinging, noControls, 0.016, 180);

  assert.ok(next.ball.vx > 500);
  assert.equal(next.playerHasHit, true);
});
