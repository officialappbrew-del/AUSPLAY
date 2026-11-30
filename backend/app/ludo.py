from copy import deepcopy
from typing import Any

TRACK_SIZE = 52
HOME_PROGRESS = 57
BASE = -1
SAFE_SQUARES = {0, 8, 13, 21, 26, 34, 39, 47}
COLOR_STARTS = {"red": 0, "green": 13, "yellow": 26, "blue": 39}
COLOR_ORDERS = {
    2: ("red", "yellow"),
    3: ("red", "green", "yellow"),
    4: ("red", "green", "yellow", "blue"),
}
DOUBLE_SIX = [6, 6]


def initial_state(player_ids: list[int]) -> dict[str, Any]:
    if len(player_ids) not in COLOR_ORDERS or len(set(player_ids)) != len(player_ids):
        raise ValueError("Ludo requires 2-4 different players")

    players = [
        {
            "user_id": user_id,
            "color": color,
            "start_index": COLOR_STARTS[color],
            "tokens": [BASE, BASE, BASE, BASE],
        }
        for user_id, color in zip(player_ids, COLOR_ORDERS[len(player_ids)])
    ]
    return {
        "players": players,
        "turn_user_id": player_ids[0],
        "dice_values": None,
        "remaining_dice": [],
        "used_token_indices": [],
        "skipped_dice": [],
        "die_value": None,
        "last_roll": None,
        "last_result": None,
        "extra_roll_available": False,
        "status": "active",
        "winner_user_id": None,
    }


def pending_dice(state: dict[str, Any]) -> list[int]:
    return [die_index for die_index, _ in _available_dice(state)]


def legal_moves(
    state: dict[str, Any],
    player_id: int,
    die_index: int | None = None,
) -> list[dict[str, Any]]:
    if state["status"] != "active" or state["turn_user_id"] != player_id:
        return []

    player = _player(state, player_id)
    if player is None:
        return []

    used_tokens = set(state.get("used_token_indices", []))
    available_dice = _available_dice(state)
    if die_index is not None:
        available_dice = [
            (index, value) for index, value in available_dice if index == die_index
        ]

    moves = []
    for current_die_index, die_value in available_dice:
        for token_index, progress in enumerate(player["tokens"]):
            if token_index in used_tokens:
                continue
            destination = _destination(progress, die_value)
            if destination is None:
                continue
            if _path_has_blockade(state, player, token_index, progress, destination):
                continue
            captures = _captures_at_destination(state, player, destination)
            moves.append(
                {
                    "token_index": token_index,
                    "die_index": current_die_index,
                    "die_value": die_value,
                    "from_progress": progress,
                    "to_progress": destination,
                    "captures": captures,
                }
            )
    return moves


def roll_dice(
    state: dict[str, Any],
    player_id: int,
    values: list[int],
) -> dict[str, Any]:
    if state["status"] != "active":
        raise ValueError("The game has finished")
    if state["turn_user_id"] != player_id:
        raise ValueError("It is not your turn")
    if pending_dice(state):
        raise ValueError("Use the remaining dice before rolling again")
    if (
        not isinstance(values, list)
        or len(values) != 2
        or any(type(value) is not int or not 1 <= value <= 6 for value in values)
    ):
        raise ValueError("Roll two dice with values between 1 and 6")

    result = deepcopy(state)
    result["dice_values"] = list(values)
    result["remaining_dice"] = [0, 1]
    result["used_token_indices"] = []
    result["skipped_dice"] = []
    result["die_value"] = None
    result["last_roll"] = list(values)
    result["last_result"] = None
    result["extra_roll_available"] = False

    for die_index in (0, 1):
        if not legal_moves(result, player_id, die_index):
            result["remaining_dice"].remove(die_index)
            result["skipped_dice"].append(die_index)

    if not result["remaining_dice"]:
        result["last_result"] = "no_legal_move"
        if values == DOUBLE_SIX:
            result["extra_roll_available"] = True
        else:
            _advance_turn(result, player_id)
    elif result["skipped_dice"]:
        result["last_result"] = "some_dice_unavailable"
    return result


def move_token(
    state: dict[str, Any],
    player_id: int,
    token_index: int,
    die_index: int | None = None,
) -> dict[str, Any]:
    available_dice = _available_dice(state)
    if die_index is None and len(available_dice) == 1:
        die_index = available_dice[0][0]
    elif die_index is None and len(available_dice) > 1:
        raise ValueError("Choose which die to use for this token")
    move = next(
        (
            candidate
            for candidate in legal_moves(state, player_id, die_index)
            if candidate["token_index"] == token_index
        ),
        None,
    )
    if move is None:
        raise ValueError("That token cannot move with the selected die")

    legacy_single_die = "dice_values" not in state
    result = deepcopy(state)
    player = _player(result, player_id)
    if player is None:
        raise ValueError("Player is not part of this game")

    roll = move["die_value"]
    player["tokens"][token_index] = move["to_progress"]
    captured_count = 0
    for capture in move["captures"]:
        victim = _player(result, capture["user_id"])
        if victim is not None:
            victim["tokens"][capture["token_index"]] = BASE
            captured_count += 1

    if legacy_single_die:
        result["dice_values"] = [roll]
        result["last_roll"] = [roll]
        result["remaining_dice"] = []
        result["skipped_dice"] = []
    else:
        result["remaining_dice"] = [
            index for index in result["remaining_dice"] if index != die_index
        ]
    result["die_value"] = None
    result["used_token_indices"] = [
        *result.get("used_token_indices", []),
        token_index,
    ]
    result["extra_roll_available"] = False

    if all(progress == HOME_PROGRESS for progress in player["tokens"]):
        result["status"] = "finished"
        result["winner_user_id"] = player_id
        result["remaining_dice"] = []
        result["last_result"] = "won"
        return result

    for remaining_index in list(result["remaining_dice"]):
        if not legal_moves(result, player_id, remaining_index):
            result["remaining_dice"].remove(remaining_index)
            result.setdefault("skipped_dice", []).append(remaining_index)

    result["last_result"] = "captured" if captured_count else "moved"
    if not result["remaining_dice"]:
        extra_roll = result["dice_values"] == DOUBLE_SIX or (
            legacy_single_die and roll == 6
        )
        if extra_roll:
            result["extra_roll_available"] = True
        else:
            _advance_turn(result, player_id)
    elif result.get("skipped_dice"):
        result["last_result"] = "some_dice_unavailable"
    return result


def _available_dice(state: dict[str, Any]) -> list[tuple[int, int]]:
    values = state.get("dice_values")
    remaining = state.get("remaining_dice")
    if isinstance(values, list) and isinstance(remaining, list):
        return [
            (index, values[index])
            for index in remaining
            if type(index) is int
            and 0 <= index < len(values)
            and type(values[index]) is int
        ]
    legacy_value = state.get("die_value")
    if type(legacy_value) is int:
        return [(0, legacy_value)]
    return []


def _destination(progress: int, roll: int) -> int | None:
    if progress == BASE:
        return 0 if roll == 6 else None
    destination = progress + roll
    if progress >= HOME_PROGRESS or destination > HOME_PROGRESS:
        return None
    return destination


def _path_has_blockade(
    state: dict[str, Any],
    player: dict[str, Any],
    token_index: int,
    progress: int,
    destination: int,
) -> bool:
    for step in range(progress + 1, min(destination, TRACK_SIZE - 1) + 1):
        square = (player["start_index"] + step) % TRACK_SIZE
        occupants = 0
        for other_player in state["players"]:
            for other_index, other_progress in enumerate(other_player["tokens"]):
                if (
                    other_progress < 0
                    or other_progress >= TRACK_SIZE
                    or (other_player["user_id"] == player["user_id"] and other_index == token_index)
                ):
                    continue
                if (other_player["start_index"] + other_progress) % TRACK_SIZE == square:
                    occupants += 1
        if occupants >= 2:
            return True
    return False


def _captures_at_destination(
    state: dict[str, Any],
    player: dict[str, Any],
    destination: int,
) -> list[dict[str, int]]:
    if destination >= TRACK_SIZE:
        return []

    square = (player["start_index"] + destination) % TRACK_SIZE
    if square in SAFE_SQUARES:
        return []

    captures = []
    for other_player in state["players"]:
        if other_player["user_id"] == player["user_id"]:
            continue
        for other_index, other_progress in enumerate(other_player["tokens"]):
            if (
                other_progress >= 0
                and other_progress < TRACK_SIZE
                and (other_player["start_index"] + other_progress) % TRACK_SIZE == square
            ):
                captures.append(
                    {"user_id": other_player["user_id"], "token_index": other_index}
                )
    return captures


def _player(state: dict[str, Any], player_id: int) -> dict[str, Any] | None:
    return next(
        (player for player in state["players"] if player["user_id"] == player_id),
        None,
    )


def _advance_turn(state: dict[str, Any], current_player_id: int) -> None:
    current_index = next(
        index
        for index, player in enumerate(state["players"])
        if player["user_id"] == current_player_id
    )
    next_index = (current_index + 1) % len(state["players"])
    state["turn_user_id"] = state["players"][next_index]["user_id"]
    state["remaining_dice"] = []
    state["used_token_indices"] = []
    state["extra_roll_available"] = False
