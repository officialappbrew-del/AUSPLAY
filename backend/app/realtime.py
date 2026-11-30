from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect


class RoomUpdateManager:
    def __init__(self) -> None:
        self._connections: dict[int, set[WebSocket]] = {}
        self._user_connections: dict[int, set[tuple[int, WebSocket]]] = {}
        self._socket_users: dict[WebSocket, int] = {}

    def connect(
        self,
        room_id: int,
        websocket: WebSocket,
        user_id: int | None = None,
    ) -> None:
        self._connections.setdefault(room_id, set()).add(websocket)
        if user_id is not None:
            self._user_connections.setdefault(user_id, set()).add((room_id, websocket))
            self._socket_users[websocket] = user_id

    def disconnect(self, room_id: int, websocket: WebSocket) -> None:
        connections = self._connections.get(room_id)
        if connections is not None:
            connections.discard(websocket)
            if not connections:
                del self._connections[room_id]
        user_id = self._socket_users.pop(websocket, None)
        if user_id is not None:
            user_connections = self._user_connections.get(user_id)
            if user_connections is None:
                return
            user_connections.discard((room_id, websocket))
            if not user_connections:
                del self._user_connections[user_id]

    async def disconnect_user(self, user_id: int) -> None:
        for room_id, websocket in tuple(self._user_connections.get(user_id, ())):
            self.disconnect(room_id, websocket)
            try:
                await websocket.close(code=4403)
            except (OSError, RuntimeError, WebSocketDisconnect):
                pass

    async def publish(self, room_id: int, version: int) -> None:
        message = {"type": "game_updated", "room_id": room_id, "version": version}
        for websocket in tuple(self._connections.get(room_id, ())):
            try:
                await websocket.send_json(message)
            except (OSError, RuntimeError, WebSocketDisconnect):
                self.disconnect(room_id, websocket)
