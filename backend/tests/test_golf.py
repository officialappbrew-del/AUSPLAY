import asyncio
import tempfile
import unittest

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import golf, main, models
from app.db import Base


class GolfEngineTests(unittest.TestCase):
    def setUp(self):
        self.state = golf.initial_state([1, 2, 3])

    def test_shots_move_the_ball_and_pass_the_turn(self):
        state = self.state
        state["course"] = golf.course_for_hole(6)

        updated = golf.take_shot(state, 1, 0, 0.7, "driver")

        self.assertGreater(updated["players"][0]["ball"]["x"], state["course"]["tee"]["x"])
        self.assertEqual(updated["players"][0]["strokes_this_hole"], 1)
        self.assertEqual(updated["turn_user_id"], 2)
        self.assertEqual(updated["shot_count"], 1)
        self.assertGreater(len(updated["last_shot"]["trajectory"]), 1)

    def test_default_driver_shot_on_first_hole_is_playable(self):
        state = golf.initial_state([1, 2])

        updated = golf.take_shot(state, 1, 0, 0.7, "driver")

        self.assertIsNone(updated["last_shot"]["hazard"])
        self.assertNotEqual(updated["players"][0]["ball"], state["course"]["tee"])

    def test_shot_rejects_wrong_turn_invalid_power_and_unknown_club(self):
        with self.assertRaisesRegex(ValueError, "not your turn"):
            golf.take_shot(self.state, 2, 0, 0.5, "iron")
        with self.assertRaisesRegex(ValueError, "power"):
            golf.take_shot(self.state, 1, 0, 0, "iron")
        with self.assertRaisesRegex(ValueError, "valid golf club"):
            golf.take_shot(self.state, 1, 0, 0.5, "five_wood")

    def test_departing_turn_player_is_skipped_when_rebuilding_turn_order(self):
        state = golf.initial_state([1, 2, 3])
        state["players"][0]["holed"] = True
        state["players"][0]["scores"][0] = 1
        state["turn_index"] = 1
        state["turn_user_id"] = 2

        updated = main._remove_departing_multiplayer_player("golf", state, 2)

        self.assertEqual(updated["turn_user_id"], 3)
        self.assertEqual(updated["turn_index"], 1)

    def test_water_adds_a_penalty_and_replays_from_the_previous_lie(self):
        state = golf.initial_state([1, 2])
        player = state["players"][0]
        player["ball"] = {"x": 490.0, "y": 390.0}

        updated = golf.take_shot(state, 1, 0, 0.5, "putter")

        self.assertEqual(updated["players"][0]["ball"], player["ball"])
        self.assertEqual(updated["players"][0]["strokes_this_hole"], 2)
        self.assertEqual(updated["last_shot"]["hazard"], "water")

    def test_out_of_bounds_adds_a_penalty_and_replays_from_the_previous_lie(self):
        state = golf.initial_state([1, 2])
        player = state["players"][0]
        player["ball"] = {"x": 990.0, "y": 300.0}

        updated = golf.take_shot(state, 1, 0, 0.5, "putter")

        self.assertEqual(updated["players"][0]["ball"], player["ball"])
        self.assertEqual(updated["players"][0]["strokes_this_hole"], 2)
        self.assertEqual(updated["last_shot"]["hazard"], "out_of_bounds")

    def test_holing_out_advances_hole_after_each_player_finishes(self):
        state = golf.initial_state([1, 2])
        for player_id in (1, 2):
            player = next(item for item in state["players"] if item["user_id"] == player_id)
            player["ball"] = {
                "x": state["course"]["hole"]["x"] - 5,
                "y": state["course"]["hole"]["y"],
            }
            state = golf.take_shot(state, player_id, 0, 0.05, "putter")

        self.assertEqual(state["current_hole"], 2)
        self.assertEqual([player["scores"][0] for player in state["players"]], [1, 1])
        self.assertEqual(state["turn_user_id"], 1)
        self.assertEqual(state["players"][0]["ball"], state["course"]["tee"])

    def test_max_strokes_ends_hole_and_scores_are_compared_after_nine(self):
        state = golf.initial_state([1, 2])
        for hole_index in range(9):
            for player_id in (1, 2):
                player = next(item for item in state["players"] if item["user_id"] == player_id)
                player["ball"] = {
                    "x": state["course"]["hole"]["x"] - 5,
                    "y": state["course"]["hole"]["y"],
                }
                if hole_index == 0 and player_id == 2:
                    player["strokes_this_hole"] = 14
                    player["ball"] = dict(state["course"]["tee"])
                else:
                    player["strokes_this_hole"] = 0
                state = golf.take_shot(
                    state,
                    player_id,
                    0,
                    0.05,
                    "putter",
                )
                if hole_index == 0 and player_id == 2:
                    player_after = next(
                        item for item in state["players"] if item["user_id"] == player_id
                    )
                    self.assertEqual(player_after["scores"][0], 15)

        self.assertEqual(state["status"], "finished")
        self.assertEqual(state["winner_user_ids"], [1])
        self.assertIsNone(state["turn_user_id"])
        with self.assertRaisesRegex(ValueError, "finished"):
            golf.take_shot(state, 1, 0, 0.5, "iron")


class GolfRoomTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.engine = create_engine(
            f"sqlite:///{self.temp_dir.name}/test.db",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine, autoflush=False)
        with self.session_factory() as db:
            self.players = [
                models.User(username=f"golfer{index}", password_hash="unused")
                for index in range(1, 4)
            ]
            db.add_all(self.players)
            db.commit()
            self.player_ids = [player.id for player in self.players]

    def tearDown(self):
        self.engine.dispose()
        self.temp_dir.cleanup()

    def test_golf_room_starts_when_full_and_saves_server_resolved_shots(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.player_ids[0])
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="golf", name="Golf room", max_players=2, is_public=True
                ),
                host,
                db,
            )
            with self.assertRaises(HTTPException) as not_started:
                main.get_practice_game(room["id"], host, db)
            join_result = asyncio.run(
                main.join_practice_room(
                    room["id"],
                    db.get(models.User, self.player_ids[1]),
                    db,
                )
            )
            game = main.get_practice_game(room["id"], host, db)
            response = asyncio.run(
                main.submit_golf_shot(
                    room["id"],
                    main.GolfShotSubmission(angle=0, power=0.2, club="putter"),
                    host,
                    db,
                )
            )
            listed_room = next(
                item for item in main.practice_rooms(None, db) if item["id"] == room["id"]
            )
            stored = db.scalar(
                select(models.GolfGame).where(models.GolfGame.room_id == room["id"])
            )
            events = db.scalars(
                select(models.GolfGameEvent)
                .where(models.GolfGameEvent.game_id == stored.id)
                .order_by(models.GolfGameEvent.sequence)
            ).all()

        self.assertTrue(join_result["game_started"])
        self.assertEqual(not_started.exception.status_code, 409)
        self.assertEqual(game["game_id"], "golf")
        self.assertTrue(game["viewer"]["is_turn"])
        self.assertEqual(response["version"], 1)
        self.assertEqual(response["state"]["players"][0]["strokes_this_hole"], 1)
        self.assertEqual(listed_room["game_status"], "active")
        self.assertEqual([event.event_type for event in events], ["game_started", "shot_taken"])
        self.assertEqual(events[-1].payload["club"], "putter")
        self.assertTrue(next(item for item in main.games() if item["id"] == "golf")["playable"])

    def test_non_player_cannot_submit_a_shot(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.player_ids[0])
            db.add(
                models.PracticeRoom(
                    game_id="golf",
                    name="Golf room",
                    host_user_id=host.id,
                    max_players=2,
                )
            )
            db.flush()
            room = db.scalar(select(models.PracticeRoom))
            db.add(models.PracticeRoomSeat(room_id=room.id, user_id=host.id, seat_number=1))
            db.add(models.PracticeRoomSeat(
                room_id=room.id,
                user_id=self.player_ids[1],
                seat_number=2,
            ))
            db.add(models.GolfGame(room_id=room.id, state=golf.initial_state(self.player_ids[:2])))
            db.commit()
            outsider = db.get(models.User, self.player_ids[2])
            with self.assertRaises(HTTPException) as error:
                asyncio.run(
                    main.submit_golf_shot(
                        room.id,
                        main.GolfShotSubmission(angle=0, power=0.5, club="iron"),
                        outsider,
                        db,
                    )
                )

        self.assertEqual(error.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
