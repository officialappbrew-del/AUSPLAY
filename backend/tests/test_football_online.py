import asyncio
from datetime import datetime, timedelta, timezone
import unittest

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import football_online, main, models
from app.db import Base


class OnlineFootballEngineTests(unittest.TestCase):
    def _send(self, state, team, controls, seconds=0.1):
        now = datetime.now(timezone.utc)
        state["last_updated_at"] = (now - timedelta(seconds=seconds)).isoformat()
        return football_online.apply_input(state, team, controls, now)

    def test_initial_state_has_two_full_teams_and_server_owned_ball(self):
        state = football_online.initial_state(10, 20)

        self.assertEqual(len(state["players"]), 22)
        self.assertEqual(len(state["substitutes"]), 10)
        self.assertEqual(
            {player["team"] for player in state["players"]},
            {"home", "away"},
        )
        self.assertEqual(state["ball"]["owner"], {"team": "home", "playerId": "home-9"})

    def test_input_moves_only_the_selected_player_for_its_assigned_team(self):
        state = football_online.initial_state(10, 20)
        updated_at = datetime.now(timezone.utc)
        state["last_updated_at"] = updated_at.isoformat()
        home_x = next(player for player in state["players"] if player["id"] == "home-9")["x"]
        away_x = next(player for player in state["players"] if player["id"] == "away-9")["x"]

        result = football_online.apply_input(
            state,
            "home",
            {"x": 1, "y": 0},
            updated_at + timedelta(seconds=0.1),
        )

        home_after = next(player for player in result["players"] if player["id"] == "home-9")
        away_after = next(player for player in result["players"] if player["id"] == "away-9")
        self.assertGreater(home_after["x"], home_x)
        self.assertEqual(away_after["x"], away_x)
        self.assertEqual(result["ball"]["owner"]["team"], "home")

    def test_server_simulates_goals_and_regulation_time(self):
        state = football_online.initial_state(10, 20)
        updated_at = datetime.now(timezone.utc)
        state["last_updated_at"] = updated_at.isoformat()
        state["ball"].update(
            {"x": 1026, "y": 410, "vx": 100, "vy": 0, "owner": None}
        )

        scored = football_online.apply_input(
            state,
            "home",
            {},
            updated_at + timedelta(seconds=0.1),
        )
        self.assertEqual(scored["score"]["home"], 1)
        self.assertEqual(scored["latestEvent"]["type"], "goal")

        state = football_online.initial_state(10, 20)
        state["matchMinute"] = 44.99
        state["last_updated_at"] = updated_at.isoformat()
        halftime = football_online.apply_input(
            state,
            "home",
            {},
            updated_at + timedelta(seconds=0.1),
        )
        self.assertEqual(halftime["phase"], "halftime")
        self.assertEqual(halftime["status"], "active")

        state["phase"] = "second-half"
        state["matchMinute"] = 89.99
        state["last_updated_at"] = updated_at.isoformat()
        full_time = football_online.apply_input(
            state,
            "away",
            {},
            updated_at + timedelta(seconds=0.1),
        )
        self.assertEqual(full_time["status"], "finished")
        self.assertEqual(full_time["winner_user_ids"], [])

    def test_offside_receiver_awards_indirect_free_kick(self):
        state = football_online.initial_state(10, 20)
        passer = next(player for player in state["players"] if player["id"] == "home-9")
        receiver = next(player for player in state["players"] if player["id"] == "home-10")
        for player in state["players"]:
            if player["team"] == "away":
                player["x"] = 1008 if player["position"] == "goalkeeper" else 600
                player["y"] = 340
            elif player["id"] != passer["id"]:
                player["x"] = 100 if player["id"] != receiver["id"] else 800
                player["y"] = 340
        passer["x"] = 350
        passer["y"] = 340
        state["ball"]["owner"] = {"team": "home", "playerId": passer["id"]}

        self.assertTrue(football_online._act(state, "home", "through", 0))
        self.assertEqual(state["pendingOffsidePlayerId"], receiver["id"])
        state["ball"].update(
            {
                "x": receiver["x"],
                "y": receiver["y"],
                "vx": 0,
                "vy": 0,
                "pickupCooldown": 0,
            }
        )

        football_online._step(state, 0.01)

        self.assertEqual(state["setPiece"]["type"], "offside")
        self.assertEqual(state["setPiece"]["team"], "away")

    def test_fouls_cards_penalties_and_advantage_are_server_enforced(self):
        state = football_online.initial_state(10, 20)
        tackler = next(player for player in state["players"] if player["id"] == "home-9")
        carrier = next(player for player in state["players"] if player["id"] == "away-9")
        tackler.update({"x": 525, "y": 340})
        carrier.update({"x": 510, "y": 340})
        state["kickoffGrace"] = 0
        state["ball"].update(
            {
                "x": carrier["x"],
                "y": carrier["y"],
                "owner": {"team": "away", "playerId": carrier["id"]},
            }
        )

        self.assertTrue(football_online._act(state, "home", "tackle", 0))
        self.assertEqual(state["setPiece"]["type"], "free-kick")
        self.assertEqual(state["setPiece"]["team"], "away")
        self.assertEqual(tackler["yellowCards"], 1)

        state["setPiece"] = None
        state["ball"]["owner"] = {"team": "away", "playerId": carrier["id"]}
        self.assertTrue(football_online._act(state, "home", "tackle", 0))
        self.assertTrue(tackler["sentOff"])
        self.assertEqual(tackler["yellowCards"], 2)
        self.assertNotEqual(state["selectedPlayerIds"]["home"], tackler["id"])
        self.assertEqual(state["fouls"]["home"], 2)

        penalty = football_online.initial_state(10, 20)
        penalty_tackler = next(
            player for player in penalty["players"] if player["id"] == "home-9"
        )
        penalty_carrier = next(
            player for player in penalty["players"] if player["id"] == "away-9"
        )
        penalty_tackler.update({"x": 120, "y": 340})
        penalty_carrier.update({"x": 110, "y": 340})
        penalty["ball"].update(
            {
                "x": 92,
                "y": 340,
                "owner": {"team": "away", "playerId": penalty_carrier["id"]},
            }
        )
        football_online._act(penalty, "home", "tackle", 0)
        self.assertEqual(penalty["setPiece"]["type"], "penalty")
        self.assertEqual(penalty["setPiece"]["team"], "away")

        advantage = football_online.initial_state(10, 20)
        advantage_tackler = next(
            player for player in advantage["players"] if player["id"] == "home-9"
        )
        advantage_carrier = next(
            player for player in advantage["players"] if player["id"] == "away-9"
        )
        advantage_tackler.update({"x": 310, "y": 340})
        advantage_carrier.update({"x": 300, "y": 340})
        advantage["ball"].update(
            {
                "x": 282,
                "y": 340,
                "owner": {"team": "away", "playerId": advantage_carrier["id"]},
            }
        )
        football_online._act(advantage, "home", "tackle", 0)
        self.assertEqual(advantage["pendingAdvantage"]["team"], "away")
        advantage["ball"]["owner"] = {"team": "home", "playerId": advantage_tackler["id"]}
        football_online._step(advantage, 0.01)
        self.assertEqual(advantage["setPiece"]["type"], "free-kick")
        self.assertEqual(advantage["setPiece"]["team"], "away")

    def test_halftime_substitutions_preserve_positions_and_are_capped(self):
        state = football_online.initial_state(10, 20)
        with self.assertRaises(ValueError):
            self._send(
                state,
                "home",
                {
                    "action": "substitute",
                    "outgoing_player_id": "home-9",
                    "substitute_id": "home-sub-1",
                },
            )

        state["phase"] = "halftime"
        state["halftimeRemaining"] = 12
        selected_id = state["selectedPlayerIds"]["home"]
        state = self._send(
            state,
            "home",
            {
                "action": "substitute",
                "outgoing_player_id": selected_id,
                "substitute_id": "home-sub-1",
            },
        )
        self.assertEqual(state["substitutionsUsed"]["home"], 1)
        self.assertEqual(state["selectedPlayerIds"]["home"], "home-sub-1")
        self.assertEqual(len([p for p in state["players"] if p["team"] == "home"]), 11)

        goalkeeper = next(
            player for player in state["players"]
            if player["team"] == "home" and player["position"] == "goalkeeper"
        )
        state = self._send(
            state,
            "home",
            {
                "action": "substitute",
                "outgoing_player_id": goalkeeper["id"],
                "substitute_id": "home-sub-2",
            },
        )
        replacement_keeper = next(
            player for player in state["players"]
            if player["team"] == "home" and player["position"] == "goalkeeper"
        )
        self.assertEqual(replacement_keeper["id"], "home-sub-2")

        for substitute_number in range(3, 6):
            outgoing = next(
                player for player in state["players"]
                if player["team"] == "home" and player["position"] == "outfield"
            )
            state = self._send(
                state,
                "home",
                {
                    "action": "substitute",
                    "outgoing_player_id": outgoing["id"],
                    "substitute_id": f"home-sub-{substitute_number}",
                },
            )
        with self.assertRaises(ValueError):
            self._send(
                state,
                "home",
                {
                    "action": "substitute",
                    "outgoing_player_id": "home-1",
                    "substitute_id": "home-sub-6",
                },
            )
        self.assertEqual(state["substitutionsUsed"]["home"], 5)

    def test_tactics_change_both_players_movement_speed(self):
        balanced = football_online.initial_state(10, 20)
        attacking = football_online.initial_state(10, 20)
        attacking["tactics"]["home"] = "attacking"
        updated_at = datetime.now(timezone.utc)
        for state in (balanced, attacking):
            state["last_updated_at"] = updated_at.isoformat()
        controls = {"x": 1}

        balanced_result = football_online.apply_input(
            balanced, "home", controls, updated_at + timedelta(seconds=0.1)
        )
        attacking_result = football_online.apply_input(
            attacking, "home", controls, updated_at + timedelta(seconds=0.1)
        )

        balanced_player = football_online._player_by_id(
            balanced_result, "home-9"
        )
        attacking_player = football_online._player_by_id(
            attacking_result, "home-9"
        )
        self.assertGreater(attacking_player["x"], balanced_player["x"])

    def test_ball_outcomes_award_corners_goal_kicks_and_throw_ins(self):
        corner = football_online.initial_state(10, 20)
        corner["ball"].update({"x": 1048, "y": 200, "vx": 200, "owner": None})
        corner["lastTouchTeam"] = "away"
        self.assertTrue(football_online._resolve_bounds(corner))
        self.assertEqual(corner["setPiece"]["type"], "corner")
        self.assertEqual(corner["setPiece"]["team"], "home")

        goal_kick = football_online.initial_state(10, 20)
        goal_kick["ball"].update({"x": 1048, "y": 200, "vx": 200, "owner": None})
        goal_kick["lastTouchTeam"] = "home"
        self.assertTrue(football_online._resolve_bounds(goal_kick))
        self.assertEqual(goal_kick["setPiece"]["type"], "goal-kick")
        self.assertEqual(goal_kick["setPiece"]["team"], "away")

        throw_in = football_online.initial_state(10, 20)
        throw_in["ball"].update({"x": 500, "y": 13, "vy": -200, "owner": None})
        throw_in["lastTouchTeam"] = "home"
        self.assertTrue(football_online._resolve_bounds(throw_in))
        self.assertEqual(throw_in["setPiece"]["type"], "throw-in")
        self.assertEqual(throw_in["setPiece"]["team"], "away")

    def test_penalty_restart_requires_the_awarded_team_to_shoot(self):
        state = football_online.initial_state(10, 20)
        football_online._begin_restart(state, "penalty", "away", 125, 340)
        state["restartRemaining"] = 0.01
        football_online._step(state, 0.02)
        self.assertEqual(state["penaltyPending"], "away")

        self.assertFalse(football_online._act(state, "home", "shoot", 0))
        self.assertFalse(football_online._act(state, "away", "pass", 0))
        self.assertTrue(football_online._act(state, "away", "shoot", 0))
        self.assertIsNone(state["penaltyPending"])
        self.assertIsNone(state["ball"]["owner"])
        self.assertLess(state["ball"]["vx"], 0)

    def test_existing_online_matches_receive_new_rule_state_defaults(self):
        state = football_online.initial_state(10, 20)
        state["substitutes"] = []
        del state["kickoffGrace"]
        now = datetime.fromisoformat(state["last_updated_at"])

        upgraded = football_online.apply_input(state, "home", {}, now)

        self.assertEqual(len(upgraded["substitutes"]), 10)
        self.assertEqual(upgraded["kickoffGrace"], 0)


class OnlineFootballRoomTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine, autoflush=False)
        with self.session_factory() as db:
            players = [
                models.User(username="home_player", password_hash="unused"),
                models.User(username="away_player", password_hash="unused"),
                models.User(username="outsider", password_hash="unused"),
            ]
            db.add_all(players)
            db.commit()
            self.player_ids = [player.id for player in players]

    def tearDown(self):
        self.engine.dispose()

    def _create_started_room(self, db):
        home = db.get(models.User, self.player_ids[0])
        room = main.create_practice_room(
            main.PracticeRoomCreate(
                game_id="football",
                name="Online football",
                max_players=2,
                is_public=True,
            ),
            home,
            db,
        )
        joined = asyncio.run(
            main.join_practice_room(
                room["id"],
                db.get(models.User, self.player_ids[1]),
                db,
            )
        )
        self.assertTrue(joined["game_started"])
        return room["id"]

    def test_players_get_assigned_sides_and_server_applies_inputs(self):
        with self.session_factory() as db:
            room_id = self._create_started_room(db)
            home = db.get(models.User, self.player_ids[0])
            away = db.get(models.User, self.player_ids[1])
            initial = main.get_practice_game(room_id, home, db)
            self.assertEqual(initial["viewer"]["side"], "home")
            self.assertEqual(initial["state"]["home_player_id"], home.id)
            self.assertEqual(initial["state"]["away_player_id"], away.id)
            self.assertEqual(len(initial["state"]["players"]), 22)

            game = db.scalar(
                select(models.FootballGame).where(
                    models.FootballGame.room_id == room_id
                )
            )
            updated_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            game.state = {**game.state, "last_updated_at": updated_at.isoformat()}
            db.commit()

            response = asyncio.run(
                main.submit_football_input(
                    room_id,
                    main.FootballInput(x=1),
                    home,
                    db,
                )
            )
            home_player = next(
                player for player in response["state"]["players"]
                if player["id"] == response["state"]["selectedPlayerIds"]["home"]
            )
            self.assertGreater(home_player["x"], 500)
            self.assertEqual(response["version"], 1)
            events = db.scalars(
                select(models.FootballGameEvent)
                .where(models.FootballGameEvent.game_id == game.id)
                .order_by(models.FootballGameEvent.sequence)
            ).all()
            self.assertEqual([event.event_type for event in events], ["game_started"])

            response = asyncio.run(
                main.submit_football_input(
                    room_id,
                    main.FootballInput(action="pass"),
                    home,
                    db,
                )
            )
            self.assertIsNone(response["state"]["ball"]["owner"])
            events = db.scalars(
                select(models.FootballGameEvent)
                .where(models.FootballGameEvent.game_id == game.id)
                .order_by(models.FootballGameEvent.sequence)
            ).all()
            self.assertEqual(
                [event.event_type for event in events],
                ["game_started", "pass"],
            )

            game.state = {
                **game.state,
                "last_updated_at": (
                    datetime.now(timezone.utc) - timedelta(seconds=1)
                ).isoformat(),
            }
            db.commit()
            away_before = next(
                player for player in response["state"]["players"]
                if player["id"] == response["state"]["selectedPlayerIds"]["away"]
            )["x"]
            away_response = asyncio.run(
                main.submit_football_input(
                    room_id,
                    main.FootballInput(x=-1),
                    away,
                    db,
                )
            )
            away_after = next(
                player for player in away_response["state"]["players"]
                if player["id"] == away_response["state"]["selectedPlayerIds"]["away"]
            )["x"]
            self.assertEqual(away_response["viewer"]["side"], "away")
            self.assertLess(away_after, away_before)
            tactic_response = asyncio.run(
                main.submit_football_input(
                    room_id,
                    main.FootballInput(action="tactic", tactic="attacking"),
                    away,
                    db,
                )
            )
            self.assertEqual(tactic_response["state"]["tactics"]["away"], "attacking")

            game.state = {
                **tactic_response["state"],
                "phase": "halftime",
                "halftimeRemaining": 12,
                "last_updated_at": (
                    datetime.now(timezone.utc) - timedelta(seconds=0.1)
                ).isoformat(),
            }
            db.commit()
            outgoing_id = tactic_response["state"]["selectedPlayerIds"]["away"]
            substitution_response = asyncio.run(
                main.submit_football_input(
                    room_id,
                    main.FootballInput(
                        action="substitute",
                        outgoing_player_id=outgoing_id,
                        substitute_id="away-sub-1",
                    ),
                    away,
                    db,
                )
            )
            self.assertEqual(
                substitution_response["state"]["substitutionsUsed"]["away"],
                1,
            )
            self.assertEqual(
                substitution_response["state"]["selectedPlayerIds"]["away"],
                "away-sub-1",
            )
            catalogue = {item["id"]: item for item in main.games()}
            self.assertTrue(catalogue["football"]["playable"])

    def test_non_player_cannot_control_match_and_positions_are_not_input_fields(self):
        with self.session_factory() as db:
            room_id = self._create_started_room(db)
            outsider = db.get(models.User, self.player_ids[2])
            with self.assertRaises(HTTPException) as error:
                asyncio.run(
                    main.submit_football_input(
                        room_id,
                        main.FootballInput(x=1),
                        outsider,
                        db,
                    )
                )

        self.assertEqual(error.exception.status_code, 403)
        input_fields = main.FootballInput.model_validate(
            {
                "x": 0,
                "y": 0,
                "positions": [{"id": "home-10", "x": 9999}],
                "score": {"home": 999, "away": 0},
            }
        ).model_dump()
        self.assertNotIn("positions", input_fields)
        self.assertNotIn("score", input_fields)
        self.assertEqual(
            main.FootballInput(
                action="tactic",
                tactic="attacking",
            ).tactic,
            "attacking",
        )
        with self.assertRaises(ValidationError):
            main.FootballInput(action="tactic", tactic="ultra")
        with self.assertRaises(ValidationError):
            main.FootballInput(x=2)

    def test_football_rooms_reject_stakes(self):
        with self.session_factory() as db:
            home = db.get(models.User, self.player_ids[0])
            with self.assertRaises(HTTPException) as create_error:
                main.create_practice_room(
                    main.PracticeRoomCreate(
                        game_id="football",
                        name="Staked football",
                        max_players=2,
                        stake_kobo=100,
                    ),
                    home,
                    db,
                )

            waiting_room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="football",
                    name="Free football",
                    max_players=2,
                ),
                home,
                db,
            )
            with self.assertRaises(HTTPException) as update_error:
                asyncio.run(
                    main.update_practice_room_stake(
                        waiting_room["id"],
                        main.PracticeRoomStakeUpdate(stake_kobo=100),
                        home,
                        db,
                    )
                )

        self.assertEqual(create_error.exception.status_code, 422)
        self.assertEqual(update_error.exception.status_code, 422)


if __name__ == "__main__":
    unittest.main()
