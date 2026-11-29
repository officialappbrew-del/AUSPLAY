import assert from "node:assert/strict";
import test from "node:test";

import { createSoloDraughtsGame, legalSoloDraughtsMoves } from "./soloDraughts.js";

function gameWithPieces(pieces) {
  const game = createSoloDraughtsGame();
  game.board = Array.from({ length: 8 }, () => Array(8).fill("."));
  for (const [x, y, piece] of pieces) game.board[y][x] = piece;
  return game;
}

test("men may capture backwards", () => {
  const game = gameWithPieces([
    [3, 4, "r"],
    [2, 5, "b"],
    [7, 0, "b"],
  ]);

  assert.ok(legalSoloDraughtsMoves(game, "player").some((move) => (
    move.from_x === 3
    && move.from_y === 4
    && move.to_x === 1
    && move.to_y === 6
  )));
});

test("kings may slide over multiple clear squares", () => {
  const game = gameWithPieces([
    [3, 4, "R"],
    [7, 7, "b"],
  ]);

  assert.ok(legalSoloDraughtsMoves(game, "player").some((move) => (
    move.from_x === 3
    && move.from_y === 4
    && move.to_x === 7
    && move.to_y === 0
  )));
});

test("kings may land on any clear square beyond a captured piece", () => {
  const game = gameWithPieces([
    [2, 5, "R"],
    [4, 3, "b"],
  ]);

  const moves = legalSoloDraughtsMoves(game, "player");
  assert.deepEqual(
    moves.map(({ to_x, to_y }) => [to_x, to_y]).sort((a, b) => a[0] - b[0]),
    [[5, 2], [6, 1], [7, 0]],
  );
});
