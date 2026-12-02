export function getRestartGameOptions(game) {
  const compatibleGameIds = game?.room_round?.compatible_game_ids;
  if (!Array.isArray(compatibleGameIds)) return [];
  if (game.status !== "active") return compatibleGameIds;
  return compatibleGameIds.filter((gameId) => gameId !== game.game_id);
}
