from copy import deepcopy
from math import cos, hypot, isfinite, sin
from typing import Any


BOARD_WIDTH = 1000
BOARD_HEIGHT = 600
BALL_RADIUS = 8
HOLE_RADIUS = 15
HOLE_CAPTURE_SPEED = 125
MAX_STROKES_PER_HOLE = 15
GRAVITY = 900
SIMULATION_STEP = 1 / 60
MAX_SIMULATION_STEPS = 900

CLUBS = {
    "driver": {"label": "Driver", "speed": 560.0, "loft": 0.28},
    "iron": {"label": "7 Iron", "speed": 480.0, "loft": 0.42},
    "wedge": {"label": "Wedge", "speed": 365.0, "loft": 0.65},
    "putter": {"label": "Putter", "speed": 340.0, "loft": 0.0},
}

TERRAIN_DECELERATION = {
    "fairway": 220.0,
    "green": 145.0,
    "rough": 390.0,
    "sand": 680.0,
}

COURSE_LAYOUTS = (
    {
        "par": 4,
        "tee": (90, 300),
        "waypoints": ((480, 300),),
        "hole": (910, 300),
        "water": ((490, 390, 58, 80),),
        "sand": ((735, 205, 58, 38), (755, 395, 52, 34)),
    },
    {
        "par": 4,
        "tee": (90, 480),
        "waypoints": ((465, 350),),
        "hole": (900, 145),
        "water": ((515, 420, 108, 40),),
        "sand": ((675, 245, 58, 42),),
    },
    {
        "par": 3,
        "tee": (115, 455),
        "waypoints": ((470, 330),),
        "hole": (835, 205),
        "water": ((480, 354, 72, 76),),
        "sand": ((680, 325, 48, 34),),
    },
    {
        "par": 5,
        "tee": (85, 145),
        "waypoints": ((370, 175), (650, 400)),
        "hole": (910, 475),
        "water": ((545, 290, 66, 104),),
        "sand": ((775, 375, 60, 38),),
    },
    {
        "par": 4,
        "tee": (90, 465),
        "waypoints": ((455, 430),),
        "hole": (865, 155),
        "water": ((570, 465, 68, 74),),
        "sand": ((710, 245, 54, 38),),
    },
    {
        "par": 3,
        "tee": (110, 300),
        "waypoints": ((480, 300),),
        "hole": (835, 300),
        "water": (),
        "sand": ((565, 205, 64, 42), (650, 390, 68, 44)),
    },
    {
        "par": 4,
        "tee": (90, 145),
        "waypoints": ((470, 255),),
        "hole": (900, 455),
        "water": ((640, 345, 90, 62),),
        "sand": ((425, 355, 60, 38),),
    },
    {
        "par": 5,
        "tee": (80, 520),
        "waypoints": ((365, 420), (665, 190)),
        "hole": (915, 140),
        "water": ((510, 305, 58, 110),),
        "sand": ((765, 255, 58, 38),),
    },
    {
        "par": 4,
        "tee": (90, 360),
        "waypoints": ((450, 260),),
        "hole": (900, 245),
        "water": ((475, 390, 66, 80),),
        "sand": ((710, 355, 58, 38),),
    },
)

HOLE_PARS = [layout["par"] for layout in COURSE_LAYOUTS]


def course_for_hole(hole_number: int) -> dict[str, Any]:
    if not 1 <= hole_number <= len(COURSE_LAYOUTS):
        raise ValueError("Invalid hole number")

    layout = COURSE_LAYOUTS[hole_number - 1]
    tee = {"x": float(layout["tee"][0]), "y": float(layout["tee"][1])}
    hole = {"x": float(layout["hole"][0]), "y": float(layout["hole"][1])}
    fairway = [
        {"x": float(x), "y": float(y)}
        for x, y in (layout["tee"], *layout["waypoints"], layout["hole"])
    ]
    return {
        "par": layout["par"],
        "tee": tee,
        "hole": hole,
        "fairway": fairway,
        "green": {"cx": hole["x"], "cy": hole["y"], "rx": 82.0, "ry": 66.0},
        "water": [
            {"cx": cx, "cy": cy, "rx": rx, "ry": ry}
            for cx, cy, rx, ry in layout["water"]
        ],
        "sand": [
            {"cx": cx, "cy": cy, "rx": rx, "ry": ry}
            for cx, cy, rx, ry in layout["sand"]
        ],
    }


def initial_state(player_ids: list[int]) -> dict[str, Any]:
    if not 2 <= len(player_ids) <= 4 or len(set(player_ids)) != len(player_ids):
        raise ValueError("Golf requires 2-4 different players")

    course = course_for_hole(1)
    return {
        "pars": HOLE_PARS[:],
        "course": course,
        "players": [
            {
                "user_id": user_id,
                "scores": [None] * len(HOLE_PARS),
                "ball": dict(course["tee"]),
                "strokes_this_hole": 0,
                "holed": False,
            }
            for user_id in player_ids
        ],
        "current_hole": 1,
        "turn_index": 0,
        "turn_user_id": player_ids[0],
        "shot_count": 0,
        "last_shot": None,
        "recent_shots": [],
        "status": "active",
        "winner_user_ids": [],
    }


def prepare_state(state: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(state)
    hole_number = result.get("current_hole", 1)
    result.setdefault("pars", HOLE_PARS[:])
    result.setdefault("shot_count", 0)
    result.setdefault("last_shot", None)
    result.setdefault("recent_shots", [])
    result.setdefault("winner_user_ids", [])
    if "course" not in result:
        result["course"] = course_for_hole(hole_number)

    tee = result["course"]["tee"]
    for player in result["players"]:
        scores = player.setdefault("scores", [None] * len(HOLE_PARS))
        existing_score = scores[hole_number - 1]
        player.setdefault("ball", dict(tee))
        player.setdefault("strokes_this_hole", existing_score or 0)
        player.setdefault("holed", existing_score is not None)
        if player["holed"]:
            player["ball"] = dict(result["course"]["hole"])
    return result


def take_shot(
    state: dict[str, Any],
    player_id: int,
    angle: float,
    power: float,
    club: str,
) -> dict[str, Any]:
    result = prepare_state(state)
    if result["status"] != "active":
        raise ValueError("The game has finished")
    if result["turn_user_id"] != player_id:
        raise ValueError("It is not your turn")
    if not isfinite(angle) or not -3.141593 <= angle <= 3.141593:
        raise ValueError("Shot angle must be a finite value between -pi and pi")
    if not isfinite(power) or not 0.05 <= power <= 1:
        raise ValueError("Shot power must be between 0.05 and 1")
    if club not in CLUBS:
        raise ValueError("Choose a valid golf club")

    player_index = result["turn_index"]
    player = result["players"][player_index]
    if player["user_id"] != player_id or player["holed"]:
        raise ValueError("Player is not ready to take a shot")

    start = dict(player["ball"])
    outcome = _simulate_shot(start, result["course"], angle, power, club)
    penalty = int(outcome["hazard"] is not None)
    player["strokes_this_hole"] += 1 + penalty
    player["ball"] = outcome["position"]
    player["holed"] = outcome["holed"] or (
        player["strokes_this_hole"] >= MAX_STROKES_PER_HOLE
    )
    if player["holed"]:
        player["strokes_this_hole"] = min(
            player["strokes_this_hole"], MAX_STROKES_PER_HOLE
        )
        player["scores"][result["current_hole"] - 1] = player["strokes_this_hole"]

    result["shot_count"] += 1
    shot = {
        "sequence": result["shot_count"],
        "player_id": player_id,
        "hole": result["current_hole"],
        "course": deepcopy(result["course"]),
        "start": start,
        "end": dict(player["ball"]),
        "trajectory": outcome["trajectory"],
        "club": club,
        "power": power,
        "angle": angle,
        "hazard": outcome["hazard"],
        "holed": outcome["holed"],
        "strokes": player["strokes_this_hole"],
    }
    result["last_shot"] = shot
    result["recent_shots"] = (result["recent_shots"] + [shot])[-2:]

    _advance_turn_or_hole(result, player_index)
    return result


def remove_player(state: dict[str, Any], player_id: int) -> dict[str, Any]:
    result = prepare_state(state)
    departed_index = next(
        (
            index
            for index, player in enumerate(result["players"])
            if player["user_id"] == player_id
        ),
        None,
    )
    if departed_index is None:
        raise ValueError("The departing player is not in this match")

    previous_turn_id = result["turn_user_id"]
    result["players"].pop(departed_index)
    if not result["players"]:
        result["status"] = "finished"
        result["turn_user_id"] = None
        result["winner_user_ids"] = []
        return result

    if all(player["holed"] for player in result["players"]):
        _advance_turn_or_hole(result, 0)
        return result

    if previous_turn_id == player_id:
        turn_index = min(departed_index, len(result["players"]) - 1)
    else:
        turn_index = result["turn_index"] - int(departed_index < result["turn_index"])

    for offset in range(len(result["players"])):
        candidate = (turn_index + offset) % len(result["players"])
        if not result["players"][candidate]["holed"]:
            result["turn_index"] = candidate
            result["turn_user_id"] = result["players"][candidate]["user_id"]
            return result

    raise ValueError("No golfer is ready to play")


def _simulate_shot(
    start: dict[str, float],
    course: dict[str, Any],
    angle: float,
    power: float,
    club: str,
) -> dict[str, Any]:
    club_config = CLUBS[club]
    launch_speed = club_config["speed"] * power
    vx = cos(angle) * launch_speed * cos(club_config["loft"])
    vy = sin(angle) * launch_speed * cos(club_config["loft"])
    vz = launch_speed * sin(club_config["loft"])
    x, y, z = start["x"], start["y"], 0.0
    trajectory = [{"x": x, "y": y, "z": z}]
    hazard = None
    holed = False

    for step in range(1, MAX_SIMULATION_STEPS + 1):
        x += vx * SIMULATION_STEP
        y += vy * SIMULATION_STEP
        z += vz * SIMULATION_STEP
        vz -= GRAVITY * SIMULATION_STEP

        if z < 0:
            z = 0
            if vz < -70:
                vz = -vz * 0.18
                vx *= 0.86
                vy *= 0.86
            else:
                vz = 0

        speed = hypot(vx, vy)
        if z == 0:
            terrain = _terrain_at(x, y, course)
            if terrain == "water":
                hazard = "water"
                trajectory.append({"x": x, "y": y, "z": z})
                break
            if x < BALL_RADIUS or x > BOARD_WIDTH - BALL_RADIUS or y < BALL_RADIUS or y > BOARD_HEIGHT - BALL_RADIUS:
                hazard = "out_of_bounds"
                trajectory.append({"x": x, "y": y, "z": z})
                break

            distance_to_hole = hypot(x - course["hole"]["x"], y - course["hole"]["y"])
            if distance_to_hole <= HOLE_RADIUS and speed <= HOLE_CAPTURE_SPEED:
                x, y = course["hole"]["x"], course["hole"]["y"]
                holed = True
                if step % 6:
                    trajectory.append({"x": x, "y": y, "z": z})
                break

            deceleration = TERRAIN_DECELERATION[terrain]
            next_speed = max(0.0, speed - deceleration * SIMULATION_STEP)
            if speed > 0:
                scale = next_speed / speed
                vx *= scale
                vy *= scale

        if step % 6 == 0:
            trajectory.append({"x": x, "y": y, "z": z})
        if speed < 2 and z == 0 and abs(vz) < 1:
            vx = vy = vz = 0
            break

    if hazard:
        position = dict(start)
    else:
        position = {"x": x, "y": y}
        last_point = trajectory[-1]
        if hypot(last_point["x"] - x, last_point["y"] - y) > 0.5:
            trajectory.append({"x": x, "y": y, "z": z})

    return {
        "position": position,
        "trajectory": trajectory,
        "hazard": hazard,
        "holed": holed,
    }


def _terrain_at(x: float, y: float, course: dict[str, Any]) -> str:
    if any(_inside_ellipse(x, y, zone) for zone in course["water"]):
        return "water"
    if any(_inside_ellipse(x, y, zone) for zone in course["sand"]):
        return "sand"
    if _inside_ellipse(x, y, course["green"]):
        return "green"
    fairway = course["fairway"]
    if any(
        _distance_to_segment(x, y, start, end) <= 72
        for start, end in zip(fairway, fairway[1:])
    ):
        return "fairway"
    return "rough"


def _inside_ellipse(x: float, y: float, zone: dict[str, float]) -> bool:
    return (
        ((x - zone["cx"]) / zone["rx"]) ** 2
        + ((y - zone["cy"]) / zone["ry"]) ** 2
        <= 1
    )


def _distance_to_segment(
    x: float,
    y: float,
    start: dict[str, float],
    end: dict[str, float],
) -> float:
    dx = end["x"] - start["x"]
    dy = end["y"] - start["y"]
    length_squared = dx * dx + dy * dy
    if length_squared == 0:
        return hypot(x - start["x"], y - start["y"])
    projection = max(
        0.0,
        min(1.0, ((x - start["x"]) * dx + (y - start["y"]) * dy) / length_squared),
    )
    closest_x = start["x"] + projection * dx
    closest_y = start["y"] + projection * dy
    return hypot(x - closest_x, y - closest_y)


def _advance_turn_or_hole(state: dict[str, Any], player_index: int) -> None:
    players = state["players"]
    if all(player["holed"] for player in players):
        if state["current_hole"] == len(state["pars"]):
            totals = [sum(player["scores"]) for player in players]
            best_score = min(totals)
            state["winner_user_ids"] = [
                player["user_id"]
                for player, total in zip(players, totals)
                if total == best_score
            ]
            state["status"] = "finished"
            state["turn_user_id"] = None
            return

        state["current_hole"] += 1
        state["course"] = course_for_hole(state["current_hole"])
        for player in players:
            player["ball"] = dict(state["course"]["tee"])
            player["strokes_this_hole"] = 0
            player["holed"] = False
        state["turn_index"] = 0
        state["turn_user_id"] = players[0]["user_id"]
        return

    for offset in range(1, len(players) + 1):
        next_index = (player_index + offset) % len(players)
        if not players[next_index]["holed"]:
            state["turn_index"] = next_index
            state["turn_user_id"] = players[next_index]["user_id"]
            return
