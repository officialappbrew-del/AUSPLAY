export function mergeGameCatalogue(serverGames, localGames) {
  const serverGameIds = new Set(serverGames.map((game) => game.id));
  const localExtras = localGames.filter(
    (game) => (!game.playable || game.soloOnly) && !serverGameIds.has(game.id),
  );
  return [...serverGames, ...localExtras];
}
