import assert from "node:assert/strict";
import test from "node:test";
import { mergeGameCatalogue } from "../src/gameCatalogue.js";

test("keeps local coming-soon cards when the server game list is stale", () => {
  const serverGames = [{ id: "chess", name: "Chess", playable: true }];
  const localGames = [
    { id: "chess", name: "Chess", playable: true },
    { id: "future-game", name: "Future Game", playable: false },
  ];

  assert.deepEqual(mergeGameCatalogue(serverGames, localGames), [
    serverGames[0],
    localGames[1],
  ]);
});

test("does not duplicate a game already returned by the server", () => {
  const serverGames = [{ id: "chess", name: "Chess", playable: true }];

  assert.deepEqual(mergeGameCatalogue(serverGames, serverGames), serverGames);
});

test("keeps local solo-only games without advertising them as room games", () => {
  const serverGames = [{ id: "golf", name: "Golf", playable: true }];
  const localGames = [
    { id: "golf", name: "Golf", playable: true },
    { id: "penalty-shootout", name: "Football Penalty Shootout", playable: true, soloOnly: true },
  ];

  assert.deepEqual(mergeGameCatalogue(serverGames, localGames), [
    ...serverGames,
    localGames[1],
  ]);
});

test("hides the retired DualSense catalogue tile even if a stale server returns it", () => {
  const controller = { id: "ps5", name: "DualSense Controller", playable: false };

  assert.deepEqual(
    mergeGameCatalogue([controller], [controller]),
    [],
  );
});
