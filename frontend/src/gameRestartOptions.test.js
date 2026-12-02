import assert from "node:assert/strict";
import test from "node:test";

import { getRestartGameOptions } from "./gameRestartOptions.js";

test("active matches omit the current game but keep other compatible games", () => {
  const game = {
    game_id: "whot",
    status: "active",
    room_round: { compatible_game_ids: ["chess", "draughts", "whot"] },
  };

  assert.deepEqual(getRestartGameOptions(game), ["chess", "draughts"]);
});

test("finished matches can still be replayed as the same game", () => {
  const game = {
    game_id: "whot",
    status: "finished",
    room_round: { compatible_game_ids: ["chess", "whot"] },
  };

  assert.deepEqual(getRestartGameOptions(game), ["chess", "whot"]);
});
