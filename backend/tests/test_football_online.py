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
    def test_initial_state_has_two_full_teams_and_server_owned_ball(self):
        state = football_online.initial_state(10, 20)

        self.assertEqual(len(state["players"]), 22)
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
