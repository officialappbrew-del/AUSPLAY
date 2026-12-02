from math import atan2, hypot
from secrets import choice, randbelow
from typing import Any

import chess

from . import chess_game, golf, ludo, polo, snooker, whot


GAME_NAMES = {
    "chess": "Chess",
    "golf": "Golf",
    "ludo": "Ludo",
    "polo": "Polo",
    "snooker": "Snooker",
    "whot": "Whot",
}
MAX_LEVEL = 100
COMPUTER_TURN_LIMIT = 128
DIFFICULTY_LEVEL_RANGES = {
    "easy": (15, 35),
    "medium": (55, 75),
    "hard": (90, 100),
}
PIECE_VALUES = {
    chess.PAWN: 100,
    chess.KNIGHT: 320,
    chess.BISHOP: 330,
    chess.ROOK: 500,
    chess.QUEEN: 900,
    chess.KING: 0,
}


def initial_state(game_id: str, user_id: int) -> dict[str, Any]:
    computer_id = -user_id
    if game_id == "chess":
        return chess_game.initial_state(user_id, computer_id)
    if game_id == "golf":
        return golf.initial_state([user_id, computer_id])
    if game_id == "ludo":
        return ludo.initial_state([user_id, computer_id])
    if game_id == "polo":
        return polo.initial_state([user_id, computer_id])
    if game_id == "snooker":
        return snooker.initial_match_state([user_id, computer_id])
    if game_id == "whot":
        return whot.initial_state([user_id, computer_id])
    raise ValueError("Solo play is not available for this game")


def apply_player_action(
    game_id: str,
    state: dict[str, Any],
    user_id: int,
    level: int,
    action: dict[str, Any],
    difficulty: str = "medium",
) -> dict[str, Any]:
    if state["status"] != "active":
        raise ValueError("This solo game has finished")
    computer_level = _computer_level(level, difficulty)
    computer_id = -user_id
    action_type = action.get("action")

    if game_id == "chess":
        if action_type != "move" or not isinstance(action.get("uci"), str):
            raise ValueError("Choose a legal chess move")
        result = chess_game.apply_move(state, user_id, action["uci"])
        if result["status"] == "active" and result["turn_user_id"] == computer_id:
            result = chess_game.apply_move(
                result,
                computer_id,
                _choose_chess_move(result, computer_level, difficulty),
            )
        return result

    if game_id == "ludo":
        if action_type == "roll":
            result = ludo.roll_dice(
                state,
                user_id,
                [randbelow(6) + 1, randbelow(6) + 1],
            )
        elif (
            action_type == "token"
            and type(action.get("token_index")) is int
            and type(action.get("die_index")) is int
        ):
            result = ludo.move_token(
                state,
                user_id,
                action["token_index"],
                action["die_index"],
            )
        else:
            raise ValueError("Roll both dice or choose a token and die")
        return _play_ludo_computer_turns(result, computer_id, computer_level)

    if game_id == "whot":
        if action_type == "play_card":
            card_id = action.get("card_id")
            if not isinstance(card_id, str):
                raise ValueError("Choose a card from your hand")
            result = whot.play_card(
                state,
                user_id,
                card_id,
                action.get("chosen_suit"),
            )
        elif action_type == "draw":
            result = whot.draw_card(state, user_id)
        else:
            raise ValueError("Play a legal card or draw")
        return _play_whot_computer_turns(result, computer_id, computer_level)

    if game_id == "snooker":
        if action_type == "shot":
            angle = action.get("angle")
            power = action.get("power")
            if (
                isinstance(angle, bool)
                or not isinstance(angle, (int, float))
                or isinstance(power, bool)
                or not isinstance(power, (int, float))
            ):
                raise ValueError("Aim and choose a valid shot power")
            result = snooker.take_shot(
                state,
                user_id,
                float(angle),
                float(power),
                action.get("cue_x"),
                action.get("cue_y"),
            )
            for _ in range(8):
                if result["status"] != "active" or result["turn_user_id"] != computer_id:
                    break
                result = _computer_snooker_shot(result, computer_id, computer_level)
            return result
        if state.get("mode") == "table":
            raise ValueError("Take a shot on the Snooker table")

    if game_id == "golf":
        angle = action.get("angle")
        power = action.get("power")
        if (
            action_type != "shot"
            or isinstance(angle, bool)
            or not isinstance(angle, (int, float))
            or isinstance(power, bool)
            or not isinstance(power, (int, float))
        ):
            raise ValueError("Aim and take a Golf shot")
        result = golf.take_shot(
            state,
            user_id,
            float(angle),
            float(power),
            action.get("club"),
        )
        for _ in range(COMPUTER_TURN_LIMIT):
            if result["status"] != "active" or result["turn_user_id"] != computer_id:
                break
            result = _computer_golf_shot(result, computer_id, computer_level)
        return result

    value = action.get("value")
    if action_type != "score" or type(value) is not int:
        raise ValueError("Submit a valid score")
    if game_id == "polo":
        result = polo.submit_goals(state, user_id, value)
        if result["status"] == "active" and result["turn_user_id"] == computer_id:
            result = polo.submit_goals(
                result,
                computer_id,
                _computer_polo_goals(computer_level),
            )
        return result
    if game_id == "snooker":
        result = snooker.submit_frame_score(state, user_id, value)
        if result["status"] == "active" and result["turn_user_id"] == computer_id:
            result = snooker.submit_frame_score(
                result,
                computer_id,
                _computer_snooker_break(computer_level),
            )
        return result
    raise ValueError("Solo play is not available for this game")


def _computer_level(level: int, difficulty: str) -> int:
    level_range = DIFFICULTY_LEVEL_RANGES.get(difficulty)
    if level_range is None:
        raise ValueError("Choose Easy, Medium, or Hard difficulty")
    bounded_level = min(MAX_LEVEL, max(1, level))
    minimum, maximum = level_range
    progress = (bounded_level - 1) / (MAX_LEVEL - 1)
    return round(minimum + progress * (maximum - minimum))


def player_won(state: dict[str, Any], user_id: int) -> bool:
    winner_ids = state.get("winner_user_ids")
    if winner_ids is not None:
        return len(winner_ids) == 1 and winner_ids[0] == user_id
    return state.get("winner_user_id") == user_id


def _play_ludo_computer_turns(
    state: dict[str, Any], computer_id: int, level: int
) -> dict[str, Any]:
    for _ in range(COMPUTER_TURN_LIMIT):
        if state["status"] != "active" or state["turn_user_id"] != computer_id:
            return state
        if not ludo.pending_dice(state):
            state = ludo.roll_dice(
                state,
                computer_id,
                [randbelow(6) + 1, randbelow(6) + 1],
            )
            if not ludo.pending_dice(state):
                continue
        moves = ludo.legal_moves(state, computer_id)
        if not moves:
            raise ValueError("The computer has no legal move for its remaining dice")
        selected_move = _choose_ludo_move(moves, level)
        state = ludo.move_token(
            state,
            computer_id,
            selected_move["token_index"],
            selected_move["die_index"],
        )
    if state["status"] == "active" and state["turn_user_id"] == computer_id:
        raise ValueError("The computer took too many turns; submit your move again")
    return state


def _choose_ludo_move(moves: list[dict[str, Any]], level: int) -> dict[str, Any]:
    def score(move: dict[str, Any]) -> int:
        return (
            (1000 if move["to_progress"] == ludo.HOME_PROGRESS else 0)
            + len(move["captures"]) * 200
            + (80 if move["from_progress"] == ludo.BASE else 0)
            + move["to_progress"] * 10
            + move.get("die_value", 0)
        )

    scored = [(score(move), move) for move in moves]
    best = max(value for value, _ in scored)
    tolerance = (MAX_LEVEL - level) * 2
    candidates = [move for value, move in scored if value >= best - tolerance]
    return choice(candidates)


def _play_whot_computer_turns(
    state: dict[str, Any], computer_id: int, level: int
) -> dict[str, Any]:
    for _ in range(COMPUTER_TURN_LIMIT):
        if state["status"] != "active" or state["turn_user_id"] != computer_id:
            return state
        if whot.pending_draw_for(state, computer_id):
            state = whot.draw_card(state, computer_id)
            continue
        moves = whot.legal_moves(state, computer_id)
        if not moves:
            state = whot.draw_card(state, computer_id)
            continue
        card_id, chosen_suit = _choose_whot_card(state, computer_id, moves, level)
        state = whot.play_card(state, computer_id, card_id, chosen_suit)
    if state["status"] == "active" and state["turn_user_id"] == computer_id:
        raise ValueError("The computer took too many turns; submit your move again")
    return state


def _choose_whot_card(
    state: dict[str, Any],
    computer_id: int,
    moves: list[str],
    level: int,
) -> tuple[str, str | None]:
    hand = next(player["hand"] for player in state["players"] if player["user_id"] == computer_id)
    cards = {card["id"]: card for card in hand}
    suit_counts = {
        suit: sum(card["suit"] == suit for card in hand)
        for suit in whot.SUITS
    }

    def score(card_id: str) -> int:
        card = cards[card_id]
        action_value = {1: 20, 2: 35, 5: 40, 8: 25, 14: 45, 20: -5}.get(
            card["number"], 0
        )
        matching_cards = suit_counts.get(card["suit"], 0) if card["suit"] else 0
        return action_value + matching_cards * 4

    scored = [(score(card_id), card_id) for card_id in moves]
    best = max(value for value, _ in scored)
    tolerance = (MAX_LEVEL - level) // 2
    candidates = [card_id for value, card_id in scored if value >= best - tolerance]
    card_id = choice(candidates)
    card = cards[card_id]
    if card["number"] != 20:
        return card_id, None
    suit = max(whot.SUITS, key=lambda candidate: suit_counts[candidate])
    return card_id, suit


def _computer_golf_shot(
    state: dict[str, Any],
    computer_id: int,
    level: int,
) -> dict[str, Any]:
    golfer = next(
        player for player in state["players"] if player["user_id"] == computer_id
    )
    ball = golfer["ball"]
    hole = state["course"]["hole"]
    distance = hypot(hole["x"] - ball["x"], hole["y"] - ball["y"])
    if distance > 520:
        club, expected_distance = "driver", 680
    elif distance > 300:
        club, expected_distance = "iron", 520
    elif distance > 145:
        club, expected_distance = "wedge", 360
    else:
        club, expected_distance = "putter", 230

    angle = atan2(hole["y"] - ball["y"], hole["x"] - ball["x"])
    aim_error = max(0.035, 0.3 - level * 0.0025)
    angle += (randbelow(2001) / 1000 - 1) * aim_error
    power_error = max(0.06, 0.25 - level * 0.0018)
    power = min(
        1.0,
        max(
            0.1,
            distance / expected_distance
            + (randbelow(2001) / 1000 - 1) * power_error,
        ),
    )
    return golf.take_shot(state, computer_id, angle, power, club)


def _computer_polo_goals(level: int) -> int:
    expected_goals = 1 + round((level - 1) * 0.04)
    return min(20, max(0, expected_goals + randbelow(5) - 2))


def _computer_snooker_break(level: int) -> int:
    expected_break = 5 + round(level * 0.9)
    return min(155, max(0, expected_break + randbelow(61) - 30))


def _computer_snooker_shot(state: dict[str, Any], computer_id: int, level: int) -> dict[str, Any]:
    cue = next(ball for ball in state["balls"] if ball["id"] == "cue")
    target = state["ball_on"]
    target_balls = [
        ball
        for ball in state["balls"]
        if ball["color"] != "cue"
        and (
            ball["color"] == "red" if target == "red"
            else ball["color"] in snooker.COLOR_SPOTS if target == "any_color"
            else ball["color"] == target
        )
    ]
    if not target_balls:
        angle = randbelow(6283) / 1000 - 3.1415
        return snooker.take_shot(state, computer_id, angle, 0.4)

    nearest = min(
        target_balls,
        key=lambda ball: (ball["x"] - cue["x"]) ** 2 + (ball["y"] - cue["y"]) ** 2,
    )
    base_angle = atan2(
        nearest["y"] - cue["y"],
        nearest["x"] - cue["x"],
    )
    spread = 0.04 + (MAX_LEVEL - level) / MAX_LEVEL * 0.14
    candidates = []
    for offset in (-spread, 0, spread):
        angle = base_angle + offset
        result = snooker.take_shot(state, computer_id, angle, 0.55)
        computer_score = next(
            player["score"] for player in result["players"]
            if player["user_id"] == computer_id
        )
        human_score = next(
            player["score"] for player in result["players"]
            if player["user_id"] != computer_id
        )
        shot = result["last_shot"] or {}
        value = (computer_score - human_score) * 10
        value += 1 if result["turn_user_id"] == computer_id else 0
        value += len(shot.get("potted", []))
        candidates.append((value, result))
    best_value = max(value for value, _ in candidates)
    return choice([result for value, result in candidates if value == best_value])


def _choose_chess_move(state: dict[str, Any], level: int, difficulty: str) -> str:
    board = chess.Board(state["initial_fen"])
    for played in state["moves"]:
        board.push_uci(played["uci"])

    computer_color = chess.BLACK
    search_depth = {"easy": 1, "medium": 1, "hard": 2}[difficulty]
    scored_moves = []
    alpha = float("-inf")
    beta = float("inf")
    for move in list(board.legal_moves):
        board.push(move)
        score = _chess_minimax(board, computer_color, search_depth, alpha, beta)
        board.pop()
        scored_moves.append((score, move.uci()))
        alpha = max(alpha, score)
    if not scored_moves:
        raise ValueError("The computer has no legal chess move")

    best = max(score for score, _ in scored_moves)
    tolerance = (MAX_LEVEL - level) * 5
    candidates = [
        move for score, move in scored_moves if score >= best - tolerance
    ]
    return choice(candidates)


def _chess_minimax(
    board: chess.Board,
    computer_color: chess.Color,
    depth: int,
    alpha: float,
    beta: float,
) -> float:
    outcome = board.outcome(claim_draw=True)
    if outcome is not None:
        if outcome.winner is None:
            return 0
        return 100000 if outcome.winner == computer_color else -100000
    if depth == 0:
        return _evaluate_chess(board, computer_color)

    maximizing = board.turn == computer_color
    best = float("-inf") if maximizing else float("inf")
    for move in board.legal_moves:
        board.push(move)
        value = _chess_minimax(board, computer_color, depth - 1, alpha, beta)
        board.pop()
        if maximizing:
            best = max(best, value)
            alpha = max(alpha, best)
        else:
            best = min(best, value)
            beta = min(beta, best)
        if beta <= alpha:
            break
    return best


def _evaluate_chess(board: chess.Board, computer_color: chess.Color) -> float:
    score = 0
    for piece in board.piece_map().values():
        value = PIECE_VALUES[piece.piece_type]
        score += value if piece.color == computer_color else -value
    if board.is_check():
        score += -25 if board.turn == computer_color else 25
    return score
