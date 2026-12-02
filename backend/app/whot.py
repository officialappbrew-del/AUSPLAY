from copy import deepcopy
from secrets import SystemRandom
from typing import Any

SUITS = ("circle", "triangle", "cross", "square", "star")
SUIT_NUMBERS = {
    "circle": (1, 2, 3, 4, 5, 7, 8, 10, 11, 12, 13, 14),
    "triangle": (1, 2, 3, 4, 5, 7, 8, 10, 11, 12, 13, 14),
    "cross": (1, 2, 3, 5, 7, 10, 11, 13, 14),
    "square": (1, 2, 3, 5, 7, 10, 11, 13, 14),
    "star": (1, 2, 3, 4, 5, 7, 8),
}
HAND_SIZE = 5
DEFAULT_RULES = {
    "pick_2": True,
    "pick_5": True,
    "include_whot_20": True,
}


def build_deck(include_whot_20: bool = True) -> list[dict[str, Any]]:
    cards = [
        {"id": f"{suit}-{number}", "suit": suit, "number": number}
        for suit in SUITS
        for number in SUIT_NUMBERS[suit]
    ]
    if include_whot_20:
        cards.extend(
            {"id": f"whot-{copy}", "suit": None, "number": 20}
            for copy in range(1, 6)
        )
    return cards


def initial_state(
    player_ids: list[int],
    deck: list[dict[str, Any]] | None = None,
    rules: dict[str, bool] | None = None,
) -> dict[str, Any]:
    if len(player_ids) not in (2, 3, 4) or len(set(player_ids)) != len(player_ids):
        raise ValueError("Whot requires 2-4 different players")

    game_rules = {**DEFAULT_RULES, **(rules or {})}
    if set(game_rules) != set(DEFAULT_RULES) or any(
        not isinstance(value, bool) for value in game_rules.values()
    ):
        raise ValueError("Whot rules must define boolean values for every option")
    cards = (
        build_deck(game_rules["include_whot_20"])
        if deck is None
        else deepcopy(deck)
    )
    expected_ids = {
        card["id"] for card in build_deck(game_rules["include_whot_20"])
    }
    if len(cards) != len(expected_ids) or {card["id"] for card in cards} != expected_ids:
        raise ValueError("A Whot deck must contain each card exactly once")
    if deck is None:
        SystemRandom().shuffle(cards)

    players = [{"user_id": player_id, "hand": []} for player_id in player_ids]
    for player in players:
        player["hand"] = [cards.pop() for _ in range(HAND_SIZE)]

    discard_index = next(
        index for index, card in enumerate(cards) if card["number"] != 20
    )
    first_discard = cards.pop(discard_index)
    return {
        "players": players,
        "draw_pile": cards,
        "discard_pile": [first_discard],
        "current_suit": first_discard["suit"],
        "turn_user_id": player_ids[0],
        "status": "active",
        "winner_user_id": None,
        "last_result": None,
        "pending_draw": None,
        "rules": game_rules,
    }


def legal_moves(state: dict[str, Any], player_id: int) -> list[str]:
    if state["status"] != "active" or state["turn_user_id"] != player_id:
        return []
    if state.get("pending_draw"):
        return []
    player = _player(state, player_id)
    if player is None:
        return []
    top_card = state["discard_pile"][-1]
    return [
        card["id"]
        for card in player["hand"]
        if card["number"] == 20
        or card["suit"] == state["current_suit"]
        or card["number"] == top_card["number"]
    ]


def can_draw(state: dict[str, Any], player_id: int) -> bool:
    return (
        state["status"] == "active"
        and state["turn_user_id"] == player_id
        and (bool(state["draw_pile"]) or len(state["discard_pile"]) > 1)
    )


def play_card(
    state: dict[str, Any],
    player_id: int,
    card_id: str,
    chosen_suit: str | None = None,
) -> dict[str, Any]:
    if state["status"] != "active":
        raise ValueError("The game has finished")
    if state["turn_user_id"] != player_id:
        raise ValueError("It is not your turn")

    player = _player(state, player_id)
    if player is None:
        raise ValueError("Player is not part of this game")
    card = next((candidate for candidate in player["hand"] if candidate["id"] == card_id), None)
    if card is None:
        raise ValueError("That card is not in your hand")
    if card_id not in legal_moves(state, player_id):
        raise ValueError("That card does not match the current suit or number")
    if card["number"] == 20 and chosen_suit not in SUITS:
        raise ValueError("Choose a suit when playing a WHOT card")
    if card["number"] != 20 and chosen_suit is not None:
        raise ValueError("Only a WHOT card can choose a suit")

    result = deepcopy(state)
    result_player = _player(result, player_id)
    played_card = next(
        candidate for candidate in result_player["hand"] if candidate["id"] == card_id
    )
    result_player["hand"].remove(played_card)
    result["discard_pile"].append(played_card)
    result["current_suit"] = chosen_suit if played_card["number"] == 20 else played_card["suit"]
    result["last_result"] = "played"

    if not result_player["hand"]:
        result["status"] = "finished"
        result["winner_user_id"] = player_id
        result["last_result"] = "won"
        return result

    if played_card["number"] in (1, 8):
        _advance_turn(result, player_id, steps=2)
        result["last_result"] = "held" if played_card["number"] == 1 else "suspended"
    elif (
        played_card["number"] == 2 and result.get("rules", DEFAULT_RULES)["pick_2"]
    ) or (
        played_card["number"] == 5 and result.get("rules", DEFAULT_RULES)["pick_5"]
    ):
        penalty = 2 if played_card["number"] == 2 else 3
        next_player_id = _next_player_id(result, player_id)
        count = min(penalty, _available_draw_count(result))
        if count:
            result["pending_draw"] = {
                "source_user_id": player_id,
                "resume_turn_user_id": _next_player_id(result, next_player_id),
                "reason": f"pick_{penalty}",
                "targets": [{"user_id": next_player_id, "remaining": count}],
            }
            result["turn_user_id"] = next_player_id
            result["last_result"] = f"pick_{penalty}_pending"
        else:
            _advance_turn(result, next_player_id)
            result["last_result"] = "penalty_draw_unavailable"
    elif played_card["number"] == 14:
        targets = [
            {"user_id": target_id, "remaining": 1}
            for target_id in _next_player_ids(result, player_id)
        ][: _available_draw_count(result)]
        if targets:
            result["pending_draw"] = {
                "source_user_id": player_id,
                "resume_turn_user_id": player_id,
                "reason": "general_market",
                "targets": targets,
            }
            result["turn_user_id"] = targets[0]["user_id"]
            result["last_result"] = "general_market_pending"
        else:
            result["last_result"] = "general_market_empty"
    else:
        _advance_turn(result, player_id)
    return result


def draw_card(state: dict[str, Any], player_id: int) -> dict[str, Any]:
    if state["status"] != "active":
        raise ValueError("The game has finished")
    if state["turn_user_id"] != player_id:
        raise ValueError("It is not your turn")
    player = _player(state, player_id)
    if player is None:
        raise ValueError("Player is not part of this game")
    if not can_draw(state, player_id):
        raise ValueError("There are no cards left to draw")

    result = deepcopy(state)
    result_player = _player(result, player_id)
    pending = result.get("pending_draw")
    if pending:
        target = pending["targets"][0]
        draw_count = target["remaining"]
        for _ in range(draw_count):
            card = _take_card(result)
            if card is None:
                raise ValueError("There are no cards left to draw")
            result_player["hand"].append(card)
        pending["targets"].pop(0)
        if pending["targets"]:
            result["turn_user_id"] = pending["targets"][0]["user_id"]
            result["last_result"] = "penalty_card_drawn"
        else:
            result["turn_user_id"] = pending["resume_turn_user_id"]
            result["pending_draw"] = None
            result["last_result"] = "penalty_draw_complete"
    else:
        card = _take_card(result)
        if card is None:
            raise ValueError("There are no cards left to draw")
        result_player["hand"].append(card)
        result["last_result"] = "drew_card"
        _advance_turn(result, player_id)
    return result


def pending_draw_for(state: dict[str, Any], player_id: int) -> dict[str, Any] | None:
    pending = state.get("pending_draw")
    if not pending or state["turn_user_id"] != player_id:
        return None
    target = pending["targets"][0]
    if target["user_id"] != player_id:
        return None
    return {"reason": pending["reason"], "remaining": target["remaining"]}


def _available_draw_count(state: dict[str, Any]) -> int:
    return len(state["draw_pile"]) + max(0, len(state["discard_pile"]) - 1)


def _next_player_ids(state: dict[str, Any], current_player_id: int) -> list[int]:
    current_index = next(
        index
        for index, player in enumerate(state["players"])
        if player["user_id"] == current_player_id
    )
    player_count = len(state["players"])
    return [
        state["players"][(current_index + step) % player_count]["user_id"]
        for step in range(1, player_count)
    ]


def _take_card(state: dict[str, Any]) -> dict[str, Any] | None:
    if not state["draw_pile"] and len(state["discard_pile"]) > 1:
        top_card = state["discard_pile"].pop()
        recycled = state["discard_pile"]
        SystemRandom().shuffle(recycled)
        state["draw_pile"] = recycled
        state["discard_pile"] = [top_card]
    if not state["draw_pile"]:
        return None
    return state["draw_pile"].pop()


def _player(state: dict[str, Any], player_id: int) -> dict[str, Any] | None:
    return next(
        (player for player in state["players"] if player["user_id"] == player_id),
        None,
    )


def _next_player_id(state: dict[str, Any], current_player_id: int) -> int:
    return _next_player_ids(state, current_player_id)[0]


def _advance_turn(
    state: dict[str, Any],
    current_player_id: int,
    steps: int = 1,
) -> None:
    current_index = next(
        index
        for index, player in enumerate(state["players"])
        if player["user_id"] == current_player_id
    )
    next_index = (current_index + steps) % len(state["players"])
    state["turn_user_id"] = state["players"][next_index]["user_id"]
