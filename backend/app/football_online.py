from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from math import hypot
from typing import Any


FIELD_WIDTH = 1050
FIELD_HEIGHT = 680
MATCH_MINUTES = 90
PLAYER_SPEED = 190
MAX_SUBSTITUTIONS = 5
HALFTIME_SECONDS = 12
SET_PIECE_DELAY_SECONDS = 1.25
FORMATION = [
    [42, 340],
    [190, 105], [155, 260], [155, 420], [190, 575],
    [350, 125], [385, 270], [385, 410], [350, 555],
    [585, 245], [585, 435],
]
PLAYER_ACTIONS = {"pass", "through", "shoot", "tackle", "switch"}
MANAGEMENT_ACTIONS = {"tactic", "substitute"}
TACTICS = {"balanced", "attacking", "defensive"}


def _now_iso(now: datetime | None = None) -> str:
    timestamp = now or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.isoformat()


def _make_substitutes(team: str) -> list[dict[str, Any]]:
    return [
        {
            "id": f"{team}-sub-{index + 1}",
            "team": team,
            "number": index + 12,
            "position": "outfield",
            "facing": 0 if team == "home" else 3.141592653589793,
            "yellowCards": 0,
            "sentOff": False,
            "x": 0,
            "y": 0,
            "baseX": 0,
            "baseY": 0,
        }
        for index in range(MAX_SUBSTITUTIONS)
    ]


def initial_state(home_user_id: int, away_user_id: int) -> dict[str, Any]:
    players = []
    substitutes = []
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
        substitutes.extend(_make_substitutes(team))
    match = {
        "players": players,
        "substitutes": substitutes,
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
        "kickoffGrace": 0,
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


def _upgrade_state(state: dict[str, Any]) -> None:
    state.setdefault("kickoffGrace", 0)
    state.setdefault("restartRemaining", 0)
    state.setdefault("substitutionsUsed", {"home": 0, "away": 0})
    state.setdefault(
        "selectedPlayerIds",
        {
            "home": state.get("selectedPlayerId", "home-9"),
            "away": "away-9",
        },
    )
    state.setdefault("selectedPlayerId", state["selectedPlayerIds"]["home"])
    state.setdefault("substitutes", [])
    if (
        not state["substitutes"]
        and state["substitutionsUsed"]["home"] == 0
        and state["substitutionsUsed"]["away"] == 0
    ):
        state["substitutes"] = _make_substitutes("home") + _make_substitutes("away")


def apply_input(
    current: dict[str, Any],
    team: str,
    controls: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    if team not in ("home", "away"):
        raise ValueError("Invalid team")
    state = deepcopy(current)
    _upgrade_state(state)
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
        if action not in PLAYER_ACTIONS | MANAGEMENT_ACTIONS:
            raise ValueError("Unsupported football action")
        previous_sequence = state["eventSequence"]
        if action in MANAGEMENT_ACTIONS:
            accepted = _manage(
                state,
                team,
                action,
                controls.get("tactic"),
                controls.get("outgoing_player_id"),
                controls.get("substitute_id"),
            )
        else:
            accepted = _act(
                state,
                team,
                action,
                _clamp(float(controls.get("aim_y", 0)), -1, 1),
            )
        if accepted and state["eventSequence"] == previous_sequence:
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
    if (
        state["status"] != "active"
        or state["phase"] == "halftime"
        or state["setPiece"] is not None
        or state["celebration"] > 0
    ):
        return False
    player = _selected(state, team)
    if player is None or player["sentOff"]:
        return False
    if state["penaltyPending"] and state["penaltyPending"] != team and action != "switch":
        return False
    if state["penaltyPending"] == team and action not in {"shoot", "switch"}:
        return False
    ball = state["ball"]
    if action == "switch":
        return _switch_player(state, team)
    owner = ball["owner"]
    if action == "tackle":
        if owner and owner["team"] != team:
            carrier = _player_by_id(state, owner["playerId"])
            if carrier and _distance(player, ball) < 48:
                if _distance(player, carrier) < 28 and _is_behind_carrier(state, player, carrier):
                    _call_foul(state, player, owner["team"], ball["x"], ball["y"])
                    return True
                ball["owner"] = {"team": team, "playerId": player["id"]}
                ball["vx"] = ball["vy"] = 0
                state["lastTouchTeam"] = team
                state["pendingOffsidePlayerId"] = None
                state["pendingAdvantage"] = None
                return True
        elif owner is None and _distance(player, ball) < 48:
            ball["owner"] = {"team": team, "playerId": player["id"]}
            ball["vx"] = ball["vy"] = 0
            state["lastTouchTeam"] = team
            state["pendingOffsidePlayerId"] = None
            state["pendingAdvantage"] = None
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
    state["pendingOffsidePlayerId"] = (
        target.get("id")
        if action != "shoot" and target.get("id")
        and _is_offside_position(state, player, target, team)
        else None
    )
    _release_ball(state, player, target, speed, team)
    if action == "shoot":
        state["penaltyPending"] = None
    return True


def _manage(
    state: dict[str, Any],
    team: str,
    action: str,
    tactic: Any,
    outgoing_player_id: Any,
    substitute_id: Any,
) -> bool:
    if state["status"] != "active":
        return False
    if action == "tactic":
        if tactic not in TACTICS:
            raise ValueError("Unsupported football tactic")
        state["tactics"][team] = tactic
        _record_event(state, {"type": "tactic", "team": team, "tactic": tactic})
        return True
    if state["phase"] != "halftime":
        raise ValueError("Substitutions are only available at half-time")
    outgoing_index = next(
        (
            index for index, player in enumerate(state["players"])
            if player["id"] == outgoing_player_id and player["team"] == team
        ),
        None,
    )
    outgoing = state["players"][outgoing_index] if outgoing_index is not None else None
    substitute_index = next(
        (
            index for index, player in enumerate(state["substitutes"])
            if player["id"] == substitute_id and player["team"] == team
        ),
        None,
    )
    if (
        outgoing is None
        or outgoing["sentOff"]
        or substitute_index is None
        or state["substitutionsUsed"][team] >= MAX_SUBSTITUTIONS
    ):
        if state["substitutionsUsed"][team] >= MAX_SUBSTITUTIONS:
            raise ValueError("No substitutions remain for this team")
        raise ValueError("Invalid football substitution")
    substitute = state["substitutes"][substitute_index]
    replacement = {
        **substitute,
        "position": outgoing["position"],
        "x": outgoing["x"],
        "y": outgoing["y"],
        "baseX": outgoing["baseX"],
        "baseY": outgoing["baseY"],
    }
    state["players"][outgoing_index] = replacement
    state["substitutes"].pop(substitute_index)
    state["substitutionsUsed"][team] += 1
    if state["selectedPlayerIds"][team] == outgoing_player_id:
        state["selectedPlayerIds"][team] = replacement["id"]
        if team == "home":
            state["selectedPlayerId"] = replacement["id"]
    if (state["ball"]["owner"] or {}).get("playerId") == outgoing_player_id:
        state["ball"]["owner"] = {"team": team, "playerId": replacement["id"]}
    _record_event(
        state,
        {
            "type": "substitution",
            "team": team,
            "outgoingPlayerId": outgoing_player_id,
            "outgoingNumber": outgoing["number"],
            "substituteId": substitute_id,
            "substituteNumber": replacement["number"],
        },
    )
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
    if state["setPiece"] is not None:
        state["restartRemaining"] = max(0, state["restartRemaining"] - delta)
        if state["restartRemaining"] == 0:
            _take_restart(state)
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
    state["kickoffGrace"] = max(0, state["kickoffGrace"] - delta)

    owner = _player_by_id(state, (state["ball"]["owner"] or {}).get("playerId"))
    advantage = state["pendingAdvantage"]
    if advantage:
        if owner and owner["team"] != advantage["team"]:
            _resolve_advantage(state)
            return
        advantage["remaining"] -= delta
        if advantage["remaining"] <= 0:
            state["pendingAdvantage"] = None
            _record_event(state, {"type": "advantage-played", "team": advantage["team"]})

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
    if owner and state["kickoffGrace"] == 0 and not state["pendingAdvantage"]:
        for team in ("home", "away"):
            if team == owner["team"]:
                continue
            challenger = closest[team]
            if _distance(challenger, ball) >= 32:
                continue
            if _is_behind_carrier(state, challenger, owner):
                _call_foul(state, challenger, owner["team"], ball["x"], ball["y"])
                if not state["pendingAdvantage"]:
                    return
                continue
            ball["owner"] = {"team": team, "playerId": challenger["id"]}
            ball["vx"] = ball["vy"] = 0
            state["lastTouchTeam"] = team
            state["pendingOffsidePlayerId"] = None
            owner = challenger
            if state["pendingAdvantage"] and state["pendingAdvantage"]["team"] != team:
                _resolve_advantage(state)
                return
            break

    for player in state["players"]:
        if player["sentOff"] or player["position"] == "goalkeeper":
            continue
        if player["id"] in state["selectedPlayerIds"].values() or player["id"] == (owner or {}).get("id"):
            continue
        if owner and player["team"] == owner["team"]:
            direction = _attack_direction(state, player["team"])
            tactic = state["tactics"][player["team"]]
            support_distance = 100 if tactic == "attacking" else 25 if tactic == "defensive" else 55
            _move(
                player,
                {
                    "x": player["baseX"] + direction * support_distance,
                    "y": player["baseY"] + _clamp(ball["y"] - player["baseY"], -90, 90) * 0.3,
                },
                75 * delta,
            )
        elif (
            player["id"] == closest[player["team"]]["id"]
            and (owner or state["kickoffGrace"] == 0)
        ):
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
            candidates = [
                player for player in state["players"]
                if player["position"] != "goalkeeper" and not player["sentOff"]
            ]
            nearest = min(candidates, key=lambda player: _distance(player, ball))
            if _distance(nearest, ball) < 24:
                if state["pendingOffsidePlayerId"] == nearest["id"]:
                    _begin_restart(
                        state,
                        "offside",
                        "away" if nearest["team"] == "home" else "home",
                        ball["x"],
                        ball["y"],
                    )
                    return
                ball["owner"] = {"team": nearest["team"], "playerId": nearest["id"]}
                state["lastTouchTeam"] = nearest["team"]
                state["pendingOffsidePlayerId"] = None
                if state["pendingAdvantage"] and state["pendingAdvantage"]["team"] != nearest["team"]:
                    _resolve_advantage(state)
                    return


def _resolve_bounds(state: dict[str, Any]) -> bool:
    ball = state["ball"]
    if 260 <= ball["y"] <= 420 and (ball["x"] >= FIELD_WIDTH - 22 or ball["x"] <= 22):
        side = "right" if ball["x"] >= FIELD_WIDTH - 22 else "left"
        defending = _defending_team(state, side)
        keeper = next(
            player for player in state["players"]
            if player["team"] == defending and player["position"] == "goalkeeper"
        )
        if abs(keeper["y"] - ball["y"]) < 48:
            ball["x"] = FIELD_WIDTH - 30 if side == "right" else 30
            ball["vx"] = -230 if side == "right" else 230
            ball["vy"] = 0
            ball["pickupCooldown"] = 0.35
            state["lastTouchTeam"] = defending
            return True
        scoring = "away" if defending == "home" else "home"
        state["score"][scoring] += 1
        state["kickoffTeam"] = defending
        state["celebration"] = 1.8
        ball["owner"] = None
        ball["vx"] = ball["vy"] = 0
        state["pendingAdvantage"] = None
        state["penaltyPending"] = None
        _record_event(state, {"type": "goal", "team": scoring})
        return True
    if ball["x"] < 14 or ball["x"] > FIELD_WIDTH - 14:
        side = "left" if ball["x"] < 14 else "right"
        defending = _defending_team(state, side)
        attacking = "away" if defending == "home" else "home"
        last_touch = state["lastTouchTeam"] or attacking
        if last_touch == attacking:
            _begin_restart(
                state,
                "goal-kick",
                defending,
                62 if side == "left" else FIELD_WIDTH - 62,
                FIELD_HEIGHT / 2,
            )
        else:
            _begin_restart(
                state,
                "corner",
                attacking,
                16 if side == "left" else FIELD_WIDTH - 16,
                16 if ball["y"] < FIELD_HEIGHT / 2 else FIELD_HEIGHT - 16,
            )
        return True
    if ball["y"] < 14 or ball["y"] > FIELD_HEIGHT - 14:
        _begin_restart(
            state,
            "throw-in",
            "away" if state["lastTouchTeam"] == "home" else "home",
            _clamp(ball["x"], 22, FIELD_WIDTH - 22),
            16 if ball["y"] < 14 else FIELD_HEIGHT - 16,
        )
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
    forward["facing"] = 0 if direction > 0 else 3.141592653589793
    state["selectedPlayerIds"][team] = forward["id"]
    if team == "home":
        state["selectedPlayerId"] = forward["id"]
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
    state["restartRemaining"] = 0
    state["kickoffGrace"] = 2
    state["pendingOffsidePlayerId"] = None
    state["pendingAdvantage"] = None
    state["penaltyPending"] = None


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


def _begin_restart(
    state: dict[str, Any],
    restart_type: str,
    team: str,
    x: float,
    y: float,
) -> None:
    state["setPiece"] = {"type": restart_type, "team": team, "x": x, "y": y}
    state["restartRemaining"] = SET_PIECE_DELAY_SECONDS
    state["ball"] = {
        "x": x,
        "y": y,
        "vx": 0,
        "vy": 0,
        "owner": None,
        "pickupCooldown": 0,
    }
    state["pendingOffsidePlayerId"] = None
    state["pendingAdvantage"] = None
    state["penaltyPending"] = None
    _record_event(state, {"type": "restart", "team": team, "restartType": restart_type})


def _take_restart(state: dict[str, Any]) -> None:
    restart = state["setPiece"]
    if not restart:
        return
    team = restart["team"]
    selected = _selected(state, team)
    if (
        restart["type"] == "penalty"
        and selected
        and not selected["sentOff"]
        and selected["position"] != "goalkeeper"
    ):
        taker = selected
    else:
        taker = _closest_player(state, team, include_goalkeeper=False)
    taker["x"] = restart["x"]
    taker["y"] = restart["y"]
    state["selectedPlayerIds"][team] = taker["id"]
    if team == "home":
        state["selectedPlayerId"] = taker["id"]
    state["ball"].update(
        {
            "x": restart["x"],
            "y": restart["y"],
            "vx": 0,
            "vy": 0,
            "owner": {"team": team, "playerId": taker["id"]},
        }
    )
    state["lastTouchTeam"] = team
    state["kickoffGrace"] = 0.6
    state["penaltyPending"] = team if restart["type"] == "penalty" else None
    state["setPiece"] = None
    state["restartRemaining"] = 0


def _call_foul(
    state: dict[str, Any],
    offender: dict[str, Any],
    fouled_team: str,
    x: float,
    y: float,
) -> None:
    state["fouls"][offender["team"]] += 1
    offender["yellowCards"] += 1
    card = "red" if offender["yellowCards"] >= 2 else "yellow"
    if card == "red":
        offender["sentOff"] = True
        if state["selectedPlayerIds"][offender["team"]] == offender["id"]:
            _switch_player(state, offender["team"])

    penalty = _is_inside_penalty_area(state, offender["team"], x, y)
    restart_type = "penalty" if penalty else "free-kick"
    restart_x, restart_y = (
        _penalty_spot(state, offender["team"]) if penalty else (x, y)
    )
    event = {
        "fouledTeam": fouled_team,
        "offenderId": offender["id"],
        "offenderNumber": offender["number"],
        "card": card,
        "restartType": restart_type,
    }
    if (
        not penalty
        and (state["ball"]["owner"] or {}).get("team") == fouled_team
        and _is_promising_attack(state, fouled_team, x)
    ):
        state["pendingAdvantage"] = {
            **event,
            "team": fouled_team,
            "x": restart_x,
            "y": restart_y,
            "remaining": 1.8,
        }
        _record_event(state, {**event, "type": "advantage"})
        return

    _begin_restart(state, restart_type, fouled_team, restart_x, restart_y)
    _record_event(state, {**event, "type": "foul"})


def _is_inside_penalty_area(
    state: dict[str, Any], defending_team: str, x: float, y: float
) -> bool:
    if y < 205 or y > 475:
        return False
    goal_on_left = _attack_direction(state, defending_team) > 0
    return x <= 160 if goal_on_left else x >= FIELD_WIDTH - 160


def _penalty_spot(state: dict[str, Any], defending_team: str) -> tuple[float, float]:
    goal_on_left = _attack_direction(state, defending_team) > 0
    return (125 if goal_on_left else FIELD_WIDTH - 125, FIELD_HEIGHT / 2)


def _is_promising_attack(state: dict[str, Any], team: str, x: float) -> bool:
    goal_x = FIELD_WIDTH if _attack_direction(state, team) > 0 else 0
    return abs(goal_x - x) <= 350


def _resolve_advantage(state: dict[str, Any]) -> None:
    advantage = state["pendingAdvantage"]
    if not advantage:
        return
    state["pendingAdvantage"] = None
    _begin_restart(
        state,
        advantage["restartType"],
        advantage["team"],
        advantage["x"],
        advantage["y"],
    )
    _record_event(state, {**advantage, "type": "advantage-ended"})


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


def _is_offside_position(
    state: dict[str, Any],
    passer: dict[str, Any],
    receiver: dict[str, Any],
    team: str,
) -> bool:
    direction = _attack_direction(state, team)
    if direction * (receiver["x"] - FIELD_WIDTH / 2) <= 0:
        return False
    if direction * (receiver["x"] - passer["x"]) <= 0:
        return False
    defenders = sorted(
        (player for player in state["players"] if player["team"] != team),
        key=lambda player: direction * player["x"],
        reverse=True,
    )
    second_last_defender = defenders[1] if len(defenders) > 1 else None
    return bool(
        second_last_defender
        and not receiver["sentOff"]
        and direction * (receiver["x"] - second_last_defender["x"]) > 0
    )


def _switch_player(state: dict[str, Any], team: str) -> bool:
    current = state["selectedPlayerIds"][team]
    candidates = [
        player for player in state["players"]
        if player["team"] == team
        and player["id"] != current
        and player["position"] == "outfield"
        and not player["sentOff"]
    ]
    if not candidates:
        return False
    player = min(candidates, key=lambda item: _distance(item, state["ball"]))
    state["selectedPlayerIds"][team] = player["id"]
    if team == "home":
        state["selectedPlayerId"] = player["id"]
    return True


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
