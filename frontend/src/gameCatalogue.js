export function mergeGameCatalogue(serverGames, localGames) {
  const availableServerGames = serverGames.filter((game) => game.id !== "ps5");
  const serverGameIds = new Set(availableServerGames.map((game) => game.id));
  const localExtras = localGames.filter(
    (game) => (
      game.id !== "ps5"
      && (!game.playable || game.soloOnly)
      && !serverGameIds.has(game.id)
    ),
  );
  return [...availableServerGames, ...localExtras];
}
