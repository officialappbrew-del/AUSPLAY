import assert from "node:assert/strict";
import test from "node:test";

import { isRoomPlayerPresent } from "./roomPlayerPresence.js";

test("a departed room player is not treated as seated", () => {
  const roomRound = {
    players: [{ user_id: 12, seat_number: 1 }],
  };

  assert.equal(isRoomPlayerPresent(roomRound, 12), true);
  assert.equal(isRoomPlayerPresent(roomRound, 34), false);
});

test("games without room-seat metadata preserve existing player display", () => {
  assert.equal(isRoomPlayerPresent(undefined, 34), true);
});
