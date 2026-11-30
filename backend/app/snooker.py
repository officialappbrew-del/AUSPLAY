from copy import deepcopy
from math import cos, hypot, isfinite, sin
from typing import Any


FRAMES_PER_MATCH = 3
MAX_BREAK_POINTS = 155
FRAMES_TO_WIN = FRAMES_PER_MATCH // 2 + 1
BALL_RADIUS = 12.5
BALL_VALUES = {
    "red": 1,
    "yellow": 2,
    "green": 3,
    "brown": 4,
    "blue": 5,
    "pink": 6,
    "black": 7,
}
COLOR_SPOTS = {
    "yellow": (250.0, 400.0),
    "green": (250.0, 200.0),
    "brown": (250.0, 300.0),
    "blue": (600.0, 300.0),
    "pink": (825.0, 300.0),
    "black": (1050.0, 300.0),
}
POCKETS = (
    (70.0, 60.0),
    (600.0, 60.0),
    (1130.0, 60.0),
    (70.0, 540.0),
    (600.0, 540.0),
    (1130.0, 540.0),
)


def initial_state(player_ids: list[int]) -> dict[str, Any]:
    if len(player_ids) != 2 or len(set(player_ids)) != 2:
        raise ValueError("Snooker scorecard matches require two different players")

    return {
        "frames": FRAMES_PER_MATCH,
        "frames_to_win": FRAMES_TO_WIN,
        "players": [
            {"user_id": player_id, "scores": [None] * FRAMES_PER_MATCH, "frame_wins": 0}
            for player_id in player_ids
        ],
        "current_frame": 1,
        "turn_index": 0,
        "turn_user_id": player_ids[0],
        "status": "active",
        "winner_user_ids": [],
    }


def initial_match_state(player_ids: list[int]) -> dict[str, Any]:
    if len(player_ids) != 2 or len(set(player_ids)) != 2:
        raise ValueError("Snooker matches require two different players")

    return {
        "mode": "table",
        "frames": FRAMES_PER_MATCH,
        "frames_to_win": FRAMES_TO_WIN,
        "current_frame": 1,
        "players": [
            {
                "user_id": player_id,
                "score": 0,
                "scores": [None] * FRAMES_PER_MATCH,
                "frame_wins": 0,
            }
            for player_id in player_ids
        ],
        "balls": _initial_balls(),
        "reds_remaining": 15,
        "phase": "reds",
        "ball_on": "red",
        "ball_in_hand": False,
        "break_score": 0,
        "turn_user_id": player_ids[0],
        "status": "active",
        "winner_user_ids": [],
        "last_shot": None,
    }


def take_shot(
    state: dict[str, Any],
    player_id: int,
    angle: float,
    power: float,
    cue_x: float | None = None,
    cue_y: float | None = None,
) -> dict[str, Any]:
    if state.get("mode") != "table":
        raise ValueError("This match still uses the Snooker scorecard")
    if state["status"] != "active":
        raise ValueError("The match has finished")
    if state["turn_user_id"] != player_id:
        raise ValueError("It is not your turn")
    if not isfinite(angle):
        raise ValueError("Shot angle must be a finite number")
    if not isfinite(power) or not 0.05 <= power <= 1:
        raise ValueError("Shot power must be between 0.05 and 1")

    result = deepcopy(state)
    if result["ball_in_hand"] and (cue_x is not None or cue_y is not None):
        if cue_x is None or cue_y is None or not _inside_d(cue_x, cue_y):
            raise ValueError("Place the cue ball inside the D")
        cue_ball = next(ball for ball in result["balls"] if ball["id"] == "cue")
        if any(
            ball["id"] != "cue"
            and hypot(ball["x"] - cue_x, ball["y"] - cue_y) < BALL_RADIUS * 2
            for ball in result["balls"]
        ):
            raise ValueError("The cue ball cannot overlap another ball")
        cue_ball.update(x=cue_x, y=cue_y)

    first_contact, potted, cushion_after_contact = _simulate_shot(
        result["balls"], angle, power
    )
    target = result["ball_on"]
    target_value = BALL_VALUES.get(target, 4)
    target_balls = [ball for ball in potted if _is_on_ball(ball, target)]
    wrong_pots = [ball for ball in potted if not _is_on_ball(ball, target)]
    foul_reasons = []

    if first_contact is None:
        foul_reasons.append("No ball was hit")
    elif not _is_on_ball(first_contact, target):
        foul_reasons.append("The wrong ball was hit first")
    if any(ball["id"] == "cue" for ball in potted):
        foul_reasons.append("The cue ball was potted")
    if wrong_pots or (target == "any_color" and len(target_balls) > 1):
        foul_reasons.append("A ball not on was potted")
    if first_contact is not None and not potted and not cushion_after_contact:
        foul_reasons.append("No ball reached a cushion after contact")

    shooter = next(player for player in result["players"] if player["user_id"] == player_id)
    opponent = next(player for player in result["players"] if player["user_id"] != player_id)
    legal_points = sum(BALL_VALUES[ball["color"]] for ball in target_balls)
    foul = bool(foul_reasons)
    reds_potted = sum(ball["color"] == "red" for ball in potted)
    result["reds_remaining"] = max(0, result["reds_remaining"] - reds_potted)

    cue_potted = any(ball["id"] == "cue" for ball in potted)
    potted_ids = {ball["id"] for ball in potted}
    result["balls"] = [
        ball for ball in result["balls"] if ball["id"] not in potted_ids
    ]
    for ball in potted:
        if ball["color"] not in ("red", "cue") and (foul or result["reds_remaining"] > 0):
            _respot_ball(result["balls"], ball)

    if cue_potted:
        cue_ball = next(ball for ball in potted if ball["id"] == "cue")
        cue_ball.update(x=200.0, y=300.0)
        result["balls"].append(cue_ball)

    if foul:
        foul_points = max(
            [4, target_value]
            + [BALL_VALUES[ball["color"]] for ball in potted if ball["color"] != "cue"]
        )
        opponent["score"] += foul_points
        result["turn_user_id"] = opponent["user_id"]
        result["break_score"] = 0
        result["ball_in_hand"] = cue_potted
        if result["phase"] == "colors" and result["reds_remaining"] > 0:
            result["phase"] = "reds"
            result["ball_on"] = "red"
        elif result["phase"] == "reds":
            if reds_potted and result["reds_remaining"] == 0:
                result["phase"] = "colors"
                result["ball_on"] = "any_color"
            else:
                result["ball_on"] = "red"
    else:
        result["ball_in_hand"] = False
        shooter["score"] += legal_points
        result["break_score"] += legal_points
        if target_balls:
            _advance_target(result, target_balls)
        else:
            result["turn_user_id"] = opponent["user_id"]
            result["break_score"] = 0
            if result["phase"] == "colors" and result["reds_remaining"] > 0:
                result["phase"] = "reds"
                result["ball_on"] = "red"

    result["last_shot"] = {
        "player_id": player_id,
        "first_contact": first_contact["color"] if first_contact else None,
        "potted": [ball["color"] for ball in potted if ball["color"] != "cue"],
        "points": 0 if foul else legal_points,
        "foul_points": foul_points if foul else 0,
        "foul": foul,
        "foul_reasons": foul_reasons,
    }

    if not foul and result["phase"] == "clearance" and result["ball_on"] == "black":
        black_potted = any(ball["color"] == "black" for ball in target_balls)
        if black_potted:
            _finish_frame(result, player_id)

    return result


def _initial_balls() -> list[dict[str, Any]]:
    balls = [
        {"id": "cue", "color": "cue", "x": 200.0, "y": 300.0, "radius": BALL_RADIUS}
    ]
    for color, (x, y) in COLOR_SPOTS.items():
        balls.append({"id": color, "color": color, "x": x, "y": y, "radius": BALL_RADIUS})
    for column in range(5):
        for row in range(column + 1):
            balls.append({
                "id": f"red-{column}-{row}",
                "color": "red",
                "x": 870.0 + column * 25.0,
                "y": 300.0 + (row - column / 2) * 25.0,
                "radius": BALL_RADIUS,
            })
    return balls


def _inside_d(x: float, y: float) -> bool:
    return (
        isfinite(x)
        and isfinite(y)
        and 82.5 <= x <= 250.0
        and hypot(x - 250.0, y - 300.0) <= 85.0
    )


def _is_on_ball(ball: dict[str, Any], target: str) -> bool:
    if ball["color"] == "cue":
        return False
    if target == "red":
        return ball["color"] == "red"
    if target == "any_color":
        return ball["color"] in COLOR_SPOTS
    return ball["color"] == target


def _simulate_shot(
    balls: list[dict[str, Any]], angle: float, power: float
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool]:
    active = {ball["id"]: ball for ball in balls}
    velocities = {ball["id"]: [0.0, 0.0] for ball in balls}
    velocities["cue"] = [cos(angle) * power * 1150.0, sin(angle) * power * 1150.0]
    first_contact = None
    potted = []
    cushion_after_contact = False
    dt = 1 / 60

    for _ in range(600):
        if all(hypot(*velocity) < 1 for velocity in velocities.values()):
            break
        for ball in list(active.values()):
            velocity = velocities[ball["id"]]
            ball["x"] += velocity[0] * dt
            ball["y"] += velocity[1] * dt
            velocity[0] *= 0.985
            velocity[1] *= 0.985
            pocketed = next(
                (pocket for pocket in POCKETS if hypot(ball["x"] - pocket[0], ball["y"] - pocket[1]) < 27),
                None,
            )
            if pocketed:
                potted.append(ball)
                active.pop(ball["id"])
                velocities.pop(ball["id"])
                continue
            if ball["x"] < 82.5 or ball["x"] > 1117.5:
                ball["x"] = min(1117.5, max(82.5, ball["x"]))
                velocity[0] *= -0.82
                cushion_after_contact |= first_contact is not None
            if ball["y"] < 72.5 or ball["y"] > 527.5:
                ball["y"] = min(527.5, max(72.5, ball["y"]))
                velocity[1] *= -0.82
                cushion_after_contact |= first_contact is not None

        remaining = list(active.values())
        for index, first in enumerate(remaining):
            for second in remaining[index + 1:]:
                dx = second["x"] - first["x"]
                dy = second["y"] - first["y"]
                distance = hypot(dx, dy)
                diameter = BALL_RADIUS * 2
                if distance >= diameter or distance == 0:
                    continue
                nx, ny = dx / distance, dy / distance
                overlap = diameter - distance
                first["x"] -= nx * overlap / 2
                first["y"] -= ny * overlap / 2
                second["x"] += nx * overlap / 2
                second["y"] += ny * overlap / 2
                first_velocity = velocities[first["id"]]
                second_velocity = velocities[second["id"]]
                relative_speed = (
                    (second_velocity[0] - first_velocity[0]) * nx
                    + (second_velocity[1] - first_velocity[1]) * ny
                )
                if relative_speed >= 0:
                    continue
                impulse = -(1.91 * relative_speed) / 2
                first_velocity[0] -= impulse * nx
                first_velocity[1] -= impulse * ny
                second_velocity[0] += impulse * nx
                second_velocity[1] += impulse * ny
                if first_contact is None and first["id"] == "cue":
                    first_contact = second
                elif first_contact is None and second["id"] == "cue":
                    first_contact = first
    return first_contact, potted, cushion_after_contact


def _respot_ball(balls: list[dict[str, Any]], ball: dict[str, Any]) -> None:
    origin_x, origin_y = COLOR_SPOTS[ball["color"]]
    x = origin_x
    while any(
        other["id"] != ball["id"]
        and hypot(other["x"] - x, other["y"] - origin_y) < BALL_RADIUS * 2
        for other in balls
    ):
        x += BALL_RADIUS * 2.1
    ball.update(x=min(x, 1117.5), y=origin_y)
    if ball not in balls:
        balls.append(ball)


def _advance_target(
    state: dict[str, Any], potted: list[dict[str, Any]]
) -> None:
    if state["phase"] == "reds":
        reds_potted = sum(ball["color"] == "red" for ball in potted)
        if reds_potted:
            state["phase"] = "colors"
            state["ball_on"] = "any_color"
        return
    if state["phase"] == "colors":
        state["phase"] = "reds" if state["reds_remaining"] else "clearance"
        state["ball_on"] = "red" if state["reds_remaining"] else "yellow"
        return
    order = ("yellow", "green", "brown", "blue", "pink", "black")
    current_index = order.index(state["ball_on"])
    if current_index < len(order) - 1:
        state["ball_on"] = order[current_index + 1]


def _finish_frame(state: dict[str, Any], final_shot_player_id: int) -> None:
    players = state["players"]
    scores = [player["score"] for player in players]
    for player, score in zip(players, scores):
        player["scores"][state["current_frame"] - 1] = score
    if scores[0] == scores[1]:
        final_black_player = next(
            (player for player in players if player["user_id"] == final_shot_player_id),
            None,
        )
        if final_black_player is not None:
            final_black_player["score"] -= BALL_VALUES["black"]
            final_black_player["scores"][state["current_frame"] - 1] = final_black_player["score"]
        state["last_shot"]["points"] = 0
        black = next(
            (ball for ball in state["balls"] if ball["color"] == "black"),
            None,
        )
        if black is None:
            black = {
                "id": "black",
                "color": "black",
                "radius": BALL_RADIUS,
                **dict(zip(("x", "y"), COLOR_SPOTS["black"])),
            }
            state["balls"].append(black)
        else:
            black.update(x=COLOR_SPOTS["black"][0], y=COLOR_SPOTS["black"][1])
        state["ball_on"] = "black"
        state["phase"] = "clearance"
        state["turn_user_id"] = players[0]["user_id"] if final_shot_player_id == players[1]["user_id"] else players[1]["user_id"]
        state["last_shot"]["note"] = "Scores are tied; the black has been respotted."
        return

    frame_winner = players[0] if scores[0] > scores[1] else players[1]
    frame_winner["frame_wins"] += 1
    if frame_winner["frame_wins"] >= state["frames_to_win"] or state["current_frame"] == state["frames"]:
        state["status"] = "finished"
        best_wins = max(player["frame_wins"] for player in players)
        state["winner_user_ids"] = [
            player["user_id"] for player in players if player["frame_wins"] == best_wins
        ]
        state["turn_user_id"] = None
        return

    state["current_frame"] += 1
    state["balls"] = _initial_balls()
    state["reds_remaining"] = 15
    state["phase"] = "reds"
    state["ball_on"] = "red"
    state["ball_in_hand"] = False
    state["break_score"] = 0
    state["turn_user_id"] = players[(state["current_frame"] - 1) % 2]["user_id"]
    for player in players:
        player["score"] = 0


def submit_frame_score(
    state: dict[str, Any], player_id: int, break_points: int
) -> dict[str, Any]:
    if state["status"] != "active":
        raise ValueError("The match has finished")
    if type(break_points) is not int or not 0 <= break_points <= MAX_BREAK_POINTS:
        raise ValueError(f"Break points must be between 0 and {MAX_BREAK_POINTS}")
    if state["turn_user_id"] != player_id:
        raise ValueError("It is not your turn")

    result = deepcopy(state)
    player = result["players"][result["turn_index"]]
    if player["user_id"] != player_id:
        raise ValueError("Player is not part of this match")
    player["scores"][result["current_frame"] - 1] = break_points

    if result["turn_index"] == 0:
        result["turn_index"] = 1
        result["turn_user_id"] = result["players"][1]["user_id"]
        return result

    first_score = result["players"][0]["scores"][result["current_frame"] - 1]
    second_score = result["players"][1]["scores"][result["current_frame"] - 1]
    if first_score > second_score:
        result["players"][0]["frame_wins"] += 1
    elif second_score > first_score:
        result["players"][1]["frame_wins"] += 1

    if (
        max(player["frame_wins"] for player in result["players"]) >= result["frames_to_win"]
        or result["current_frame"] == result["frames"]
    ):
        best_wins = max(player["frame_wins"] for player in result["players"])
        result["winner_user_ids"] = [
            player["user_id"]
            for player in result["players"]
            if player["frame_wins"] == best_wins
        ]
        result["status"] = "finished"
        result["turn_user_id"] = None
        return result

    result["current_frame"] += 1
    result["turn_index"] = 0
    result["turn_user_id"] = result["players"][0]["user_id"]
    return result
