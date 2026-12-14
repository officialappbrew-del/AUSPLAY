from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from math import hypot
from typing import Any


FIELD_WIDTH = 1050
FIELD_HEIGHT = 680
MATCH_MINUTES = 90
PLAYER_SPEED = 190
FORMATION = [
    [42, 340],
    [190, 105], [155, 260], [155, 420], [190, 575],
    [350, 125], [385, 270], [385, 410], [350, 555],
    [585, 245], [585, 435],
]
PLAYER_ACTIONS = {"pass", "through", "shoot", "tackle", "switch"}


def _now_iso(now: datetime | None = None) -> str:
    timestamp = now or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.isoformat()


def initial_state(home_user_id: int, away_user_id: int) -> dict[str, Any]:
    players = []
    for team in ("home", "away"):
        for index, (x, y) in enumerate(FORMATION):
            if team == "away":
                x, y = FIELD_WIDTH - x, FIELD_HEIGHT - y
            players.append(
                {
                    "id": f"{team}-{index}",
                    "team": team,
                    "number": 1 if index == 0 else index + 1,
                    "position": "goalkeeper" if index == 0 else "outfield",
                    "facing": 0 if team == "home" else 3.141592653589793,
                    "yellowCards": 0,
                    "sentOff": False,
                    "x": x,
                    "y": y,
                    "baseX": x,
                    "baseY": y,
                }
            )
    match = {
        "players": players,
        "substitutes": [],
        "substitutionsUsed": {"home": 0, "away": 0},
        "ball": {
            "x": 525,
            "y": 340,
            "vx": 0,
            "vy": 0,
            "owner": None,
            "pickupCooldown": 0,
        },
        "score": {"home": 0, "away": 0},
        "selectedPlayerIds": {"home": "home-9", "away": "away-9"},
        "selectedPlayerId": "home-9",
        "kickoffTeam": "home",
        "celebration": 0,
        "finished": False,
        "elapsed": 0,
        "matchMinute": 0,
        "phase": "first-half",
        "halftimeRemaining": 0,
        "homeAttackDirection": 1,
        "setPiece": None,
        "restartRemaining": 0,
        "lastTouchTeam": "home",
        "pendingOffsidePlayerId": None,
        "pendingAdvantage": None,
        "penaltyPending": None,
        "fouls": {"home": 0, "away": 0},
        "tactics": {"home": "balanced", "away": "balanced"},
        "latestEvent": None,
        "eventSequence": 0,
        "status": "active",
        "home_player_id": home_user_id,
        "away_player_id": away_user_id,
        "winner_user_ids": None,
        "last_updated_at": _now_iso(),
        "controls": {
            "home": {"x": 0.0, "y": 0.0, "updated_at": _now_iso()},
            "away": {"x": 0.0, "y": 0.0, "updated_at": _now_iso()},
        },
    }
    _kickoff(match, "home")
    return match


def apply_input(
    current: dict[str, Any],
    team: str,
    controls: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    if team not in ("home", "away"):
        raise ValueError("Invalid team")
    state = deepcopy(current)
    updated_at = datetime.fromisoformat(state["last_updated_at"])
    timestamp = now or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    state["controls"][team] = {
        "x": _clamp(float(controls.get("x", 0)), -1, 1),
        "y": _clamp(float(controls.get("y", 0)), -1, 1),
        "updated_at": timestamp.isoformat(),
    }
    action = controls.get("action")
    if action is not None:
        if action not in PLAYER_ACTIONS:
            raise ValueError("Unsupported football action")
        if _act(state, team, action, _clamp(float(controls.get("aim_y", 0)), -1, 1)):
            _record_event(state, {"type": action, "team": team})

    delta = _clamp((timestamp - updated_at).total_seconds(), 0, 0.1)
    state["last_updated_at"] = timestamp.isoformat()
    for team_controls in state["controls"].values():
        last_input = datetime.fromisoformat(team_controls["updated_at"])
        if last_input.tzinfo is None:
            last_input = last_input.replace(tzinfo=timezone.utc)
        if (timestamp - last_input).total_seconds() > 0.3:
            team_controls["x"] = 0.0
            team_controls["y"] = 0.0
    _step(state, delta)
    return state


def _act(state: dict[str, Any], team: str, action: str, aim_y: float) -> bool:
    if state["status"] != "active" or state["phase"] == "halftime":
        return False
    player = _selected(state, team)
    if player is None or player["sentOff"]:
        return False
    ball = state["ball"]
    if action == "switch":
        candidates = [
            item for item in state["players"]
            if item["team"] == team
            and item["id"] != player["id"]
            and item["position"] == "outfield"
            and not item["sentOff"]
        ]
        if candidates:
            player = min(candidates, key=lambda item: _distance(item, ball))
            state["selectedPlayerIds"][team] = player["id"]
            return True
        return False
    owner = ball["owner"]
    if action == "tackle":
        if owner and owner["team"] != team:
            carrier = _player_by_id(state, owner["playerId"])
            if carrier and _distance(player, carrier) < 34:
                ball["owner"] = {"team": team, "playerId": player["id"]}
                ball["vx"] = ball["vy"] = 0
                state["lastTouchTeam"] = team
                state["pendingOffsidePlayerId"] = None
                return True
        elif owner is None and _distance(player, ball) < 34:
            ball["owner"] = {"team": team, "playerId": player["id"]}
            ball["vx"] = ball["vy"] = 0
            state["lastTouchTeam"] = team
            return True
        return False
    if not owner or owner["playerId"] != player["id"]:
        return False
    target = _pass_target(state, player, team, action == "through")
    if action == "shoot":
        direction = _attack_direction(state, team)
        target = {
            "x": FIELD_WIDTH if direction > 0 else 0,
            "y": FIELD_HEIGHT / 2 + aim_y * 65,
        }
    speed = 760 if action == "shoot" else 490 if action == "through" else 400
    _release_ball(state, player, target, speed, team)
    if action == "shoot":
        state["penaltyPending"] = None
    return True


def _step(state: dict[str, Any], delta: float) -> None:
    if state["status"] != "active" or delta <= 0:
        return
    if state["phase"] == "halftime":
        state["halftimeRemaining"] = max(0, state["halftimeRemaining"] - delta)
        if state["halftimeRemaining"] == 0:
            for player in state["players"]:
                player["x"] = FIELD_WIDTH - player["x"]
                player["baseX"] = FIELD_WIDTH - player["baseX"]
                player["facing"] = 3.141592653589793 - player["facing"]
            ball = state["ball"]
            ball["x"] = FIELD_WIDTH - ball["x"]
            ball["vx"] *= -1
            state["homeAttackDirection"] *= -1
            state["phase"] = "second-half"
            _kickoff(state, "away")
        return
    if state["celebration"] > 0:
        state["celebration"] = max(0, state["celebration"] - delta)
        if state["celebration"] == 0:
            _kickoff(state, state["kickoffTeam"])
        return

    next_minute = state["matchMinute"] + delta * 0.25
    if state["phase"] == "first-half" and next_minute >= MATCH_MINUTES / 2:
        state["matchMinute"] = MATCH_MINUTES / 2
        state["phase"] = "halftime"
        state["halftimeRemaining"] = 12
        _record_event(state, {"type": "halftime"})
        return
    if state["phase"] == "second-half" and next_minute >= MATCH_MINUTES:
        state["matchMinute"] = MATCH_MINUTES
        state["phase"] = "full-time"
        state["finished"] = True
        state["status"] = "finished"
        home, away = state["score"]["home"], state["score"]["away"]
        if home == away:
            state["winner_user_ids"] = []
        else:
            state["winner_user_ids"] = [
                state["home_player_id"] if home > away else state["away_player_id"]
            ]
        _record_event(state, {"type": "full-time"})
        return
    state["matchMinute"] = next_minute
    state["elapsed"] += delta

    owner = _player_by_id(state, (state["ball"]["owner"] or {}).get("playerId"))
    for team in ("home", "away"):
        selected = _selected(state, team)
        if selected and not selected["sentOff"]:
            controls = state["controls"][team]
            tactic = state["tactics"][team]
            multiplier = 1.12 if tactic == "attacking" else 0.9 if tactic == "defensive" else 1
            _move(
                selected,
                {
                    "x": selected["x"] + controls["x"] * PLAYER_SPEED * multiplier * delta,
                    "y": selected["y"] + controls["y"] * PLAYER_SPEED * multiplier * delta,
                },
                PLAYER_SPEED * multiplier * delta,
            )

    ball = state["ball"]
    owner = _player_by_id(state, (ball["owner"] or {}).get("playerId"))
    closest = {
        team: _closest_player(state, team, include_goalkeeper=False)
        for team in ("home", "away")
    }
    for player in state["players"]:
        if player["sentOff"] or player["position"] == "goalkeeper":
            continue
        if player["id"] in state["selectedPlayerIds"].values() or player is owner:
            continue
        if owner and player["team"] == owner["team"]:
            direction = _attack_direction(state, player["team"])
            _move(
                player,
                {
                    "x": player["baseX"] + direction * 55,
                    "y": player["baseY"] + _clamp(ball["y"] - player["baseY"], -90, 90) * 0.3,
                },
                75 * delta,
            )
        elif (owner or delta > 0) and player["id"] == closest[player["team"]]["id"]:
            _move(player, ball, PLAYER_SPEED * 0.78 * delta)
        else:
            direction = _attack_direction(state, player["team"])
            progress = direction * (ball["x"] - FIELD_WIDTH / 2)
            shift = _clamp(progress * 0.18, -80, 80) * direction
            _move(player, {"x": player["baseX"] + shift, "y": player["baseY"]}, 70 * delta)

    for keeper in (item for item in state["players"] if item["position"] == "goalkeeper"):
        _move(
            keeper,
            {"x": keeper["baseX"], "y": _clamp(ball["y"], 250, FIELD_HEIGHT - 250)},
            170 * delta,
        )

    ball = state["ball"]
    owner = _player_by_id(state, (ball["owner"] or {}).get("playerId"))
    for team in ("home", "away"):
        if team == (owner or {}).get("team"):
            continue
        challenger = closest[team]
        if (
            owner
            and _distance(challenger, ball) < 32
            and not _is_behind_carrier(state, challenger, owner)
        ):
            ball["owner"] = {"team": team, "playerId": challenger["id"]}
            state["lastTouchTeam"] = team
            owner = challenger
            break

    if ball["owner"]:
        carrier = _player_by_id(state, ball["owner"]["playerId"])
        ball["x"] = carrier["x"] + (18 if carrier["team"] == "home" else -18)
        ball["y"] = carrier["y"]
        ball["vx"] = ball["vy"] = 0
    else:
        ball["pickupCooldown"] = max(0, ball["pickupCooldown"] - delta)
        ball["x"] += ball["vx"] * delta
        ball["y"] += ball["vy"] * delta
        friction = 0.985 ** (delta * 60)
        ball["vx"] *= friction
        ball["vy"] *= friction
        if _resolve_bounds(state):
            return
        if ball["pickupCooldown"] == 0:
            nearest = min(
                (player for player in state["players"] if player["position"] != "goalkeeper" and not player["sentOff"]),
                key=lambda player: _distance(player, ball),
            )
            if _distance(nearest, ball) < 24:
                ball["owner"] = {"team": nearest["team"], "playerId": nearest["id"]}
                state["lastTouchTeam"] = nearest["team"]
                state["pendingOffsidePlayerId"] = None


def _resolve_bounds(state: dict[str, Any]) -> bool:
    ball = state["ball"]
    if 260 <= ball["y"] <= 420 and (ball["x"] >= FIELD_WIDTH - 22 or ball["x"] <= 22):
        side = "right" if ball["x"] >= FIELD_WIDTH - 22 else "left"
        defending = _defending_team(state, side)
        keeper = next(
            player for player in state["players"]
            if player["team"] == defending and player["position"] == "goalkeeper"
        )
        if hypot(keeper["x"] - ball["x"], keeper["y"] - ball["y"]) < 48:
            ball["x"] = FIELD_WIDTH - 30 if side == "right" else 30
            ball["vx"] = -230 if side == "right" else 230
            ball["vy"] = 0
            ball["pickupCooldown"] = 0.35
            return True
        scoring = "away" if defending == "home" else "home"
        state["score"][scoring] += 1
        state["kickoffTeam"] = defending
        state["celebration"] = 1.8
        ball["owner"] = None
        ball["vx"] = ball["vy"] = 0
        _record_event(state, {"type": "goal", "team": scoring})
        return True
    if ball["x"] < 14 or ball["x"] > FIELD_WIDTH - 14 or ball["y"] < 14 or ball["y"] > FIELD_HEIGHT - 14:
        team = "away" if state["lastTouchTeam"] == "home" else "home"
        player = _closest_player(state, team, include_goalkeeper=False)
        ball.update({"x": player["x"], "y": player["y"], "vx": 0, "vy": 0, "owner": {"team": team, "playerId": player["id"]}})
        state["lastTouchTeam"] = team
        return True
    return False


def _kickoff(state: dict[str, Any], team: str) -> None:
    direction = _attack_direction(state, team)
    forward = next(
        (player for player in state["players"] if player["team"] == team and player["number"] == 10),
        _closest_player(state, team, include_goalkeeper=False),
    )
    forward["x"] = 500 if direction > 0 else 550
    forward["y"] = 340
    state["ball"] = {
        "x": 525,
        "y": 340,
        "vx": 0,
        "vy": 0,
        "owner": {"team": team, "playerId": forward["id"]},
        "pickupCooldown": 0,
    }
    state["kickoffTeam"] = team
    state["lastTouchTeam"] = team
    state["celebration"] = 0
    state["setPiece"] = None


def _release_ball(
    state: dict[str, Any],
    player: dict[str, Any],
    target: dict[str, Any],
    speed: float,
    team: str,
) -> None:
    dx, dy = target["x"] - player["x"], target["y"] - player["y"]
    magnitude = hypot(dx, dy) or 1
    ball = state["ball"]
    ball.update(
        {
            "x": player["x"],
            "y": player["y"],
            "vx": dx / magnitude * speed,
            "vy": dy / magnitude * speed,
            "owner": None,
            "pickupCooldown": 0.45 if speed == 760 else 0.2,
        }
    )
    state["lastTouchTeam"] = team


def _pass_target(
    state: dict[str, Any], player: dict[str, Any], team: str, through: bool
) -> dict[str, Any]:
    direction = _attack_direction(state, team)
    teammates = [
        item for item in state["players"]
        if item["team"] == team and item["id"] != player["id"]
        and item["position"] != "goalkeeper" and not item["sentOff"]
        and direction * (item["x"] - player["x"]) > (35 if through else -40)
    ]
    return min(teammates, key=lambda item: _distance(item, player)) if teammates else {
        "x": _clamp(player["x"] + direction * 150, 0, FIELD_WIDTH),
        "y": player["y"],
    }


def _defending_team(state: dict[str, Any], side: str) -> str:
    home_attacks_right = state["homeAttackDirection"] > 0
    return "away" if (side == "right") == home_attacks_right else "home"


def _attack_direction(state: dict[str, Any], team: str) -> int:
    return state["homeAttackDirection"] if team == "home" else -state["homeAttackDirection"]


def _is_behind_carrier(state: dict[str, Any], tackler: dict[str, Any], carrier: dict[str, Any]) -> bool:
    return _attack_direction(state, carrier["team"]) * (tackler["x"] - carrier["x"]) < -5


def _selected(state: dict[str, Any], team: str) -> dict[str, Any] | None:
    return _player_by_id(state, state["selectedPlayerIds"][team])


def _player_by_id(state: dict[str, Any], player_id: str | None) -> dict[str, Any] | None:
    return next((player for player in state["players"] if player["id"] == player_id), None)


def _closest_player(
    state: dict[str, Any], team: str, include_goalkeeper: bool
) -> dict[str, Any]:
    candidates = [
        player for player in state["players"]
        if player["team"] == team and not player["sentOff"]
        and (include_goalkeeper or player["position"] != "goalkeeper")
    ]
    return min(candidates, key=lambda player: _distance(player, state["ball"]))


def _move(player: dict[str, Any], target: dict[str, Any], max_distance: float) -> None:
    dx, dy = target["x"] - player["x"], target["y"] - player["y"]
    distance = hypot(dx, dy)
    if distance:
        from math import atan2

        player["facing"] = atan2(dy, dx)
    if distance <= max_distance:
        player["x"], player["y"] = target["x"], target["y"]
    elif distance:
        player["x"] += dx / distance * max_distance
        player["y"] += dy / distance * max_distance
    player["x"] = _clamp(player["x"], 16, FIELD_WIDTH - 16)
    player["y"] = _clamp(player["y"], 16, FIELD_HEIGHT - 16)


def _distance(first: dict[str, Any], second: dict[str, Any]) -> float:
    return hypot(first["x"] - second["x"], first["y"] - second["y"])


def _record_event(state: dict[str, Any], event: dict[str, Any]) -> None:
    state["eventSequence"] += 1
    state["latestEvent"] = {**event, "sequence": state["eventSequence"]}


def _clamp(value: float, lower: float, upper: float) -> float:
    return min(upper, max(lower, value))
