export function isRoomPlayerPresent(roomRound, userId) {
  const players = roomRound?.players;
  if (!Array.isArray(players)) return true;
  return players.some((player) => player.user_id === userId);
}
