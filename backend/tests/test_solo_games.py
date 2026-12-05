from copy import deepcopy
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import main, models, snooker, solo_games, whot
class SoloGamesTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.engine = create_engine(
            f"sqlite:///{self.temp_dir.name}/test.db",
            connect_args={"check_same_thread": False},
        )
        models.User.__table__.create(self.engine)
        models.SoloGameProgress.__table__.create(self.engine)
        models.SoloGameSession.__table__.create(self.engine)
        models.GuestSoloGameSession.__table__.create(self.engine)
        self.session_factory = sessionmaker(bind=self.engine, autoflush=False)
        with self.session_factory() as db:
            user = models.User(username="solo-player", password_hash="unused")
            other_user = models.User(username="other-player", password_hash="unused")
            db.add_all([user, other_user])
            db.commit()
            self.user_id = user.id
            self.other_user_id = other_user.id

    def tearDown(self):
        self.engine.dispose()
        self.temp_dir.cleanup()

    def _user(self, db, user_id=None):
        return db.get(models.User, user_id or self.user_id)

    def _start(self, db, game_id, level=1, difficulty="medium", user_id=None):
        user = self._user(db, user_id)
        return main.start_solo_game(
            game_id,
            main.SoloGameStart(level=level, difficulty=difficulty),
            user,
            db,
        )

    def _action(self, db, game_id, solo_session, action, user_id=None):
        user = self._user(db, user_id)
        return main.play_solo_game_action(
            game_id,
            solo_session["solo_session_id"],
            main.SoloGameAction(**action),
            user,
            db,
        )

    def test_all_six_games_create_persisted_sessions(self):
        with self.session_factory() as db:
            for game_id in solo_games.GAME_NAMES:
                result = self._start(db, game_id)
                self.assertEqual(result["session"]["game_id"], game_id)
                self.assertEqual(result["session"]["status"], "active")
                self.assertEqual(result["session"]["difficulty"], "medium")

                current = main.get_current_solo_game(
                    game_id,
                    self._user(db),
                    db,
                )
                self.assertEqual(
                    current["session"]["solo_session_id"],
                    result["session"]["solo_session_id"],
                )
                if game_id == "snooker":
                    self.assertEqual(result["session"]["state"]["mode"], "table")
                    self.assertEqual(len(result["session"]["state"]["balls"]), 22)

    def test_guest_can_start_and_play_solo_without_creating_an_account(self):
        with self.session_factory() as db:
            result = main.start_guest_solo_game(
                "chess",
                main.SoloGameStart(level=1, difficulty="medium"),
                db,
            )
            player_id = result["session"]["viewer"]["user_id"]
            self.assertEqual(result["session"]["players"]["white"], "Guest")
            self.assertEqual(result["session"]["state"]["turn_user_id"], player_id)
            self.assertEqual(
                db.scalar(select(models.User).where(models.User.username == "guest")),
                None,
            )

            next_state = main.play_guest_solo_game_action(
                "chess",
                result["session"]["solo_session_id"],
                main.SoloGameAction(action="move", uci="e2e4"),
                x_guest_token=result["guest_token"],
                db=db,
            )

        self.assertEqual(len(next_state["session"]["state"]["moves"]), 2)
        self.assertTrue(next_state["session"]["viewer"]["is_turn"])

    def test_guest_whot_start_returns_cards_for_the_solo_board(self):
        with self.session_factory() as db:
            result = main.start_guest_solo_game(
                "whot",
                main.SoloGameStart(level=1, difficulty="medium"),
                db,
            )

        game = result["session"]
        guest_id = game["viewer"]["user_id"]
        guest = next(
            player for player in game["state"]["players"]
            if player["user_id"] == guest_id
        )
        computer = next(
            player for player in game["state"]["players"]
            if player["user_id"] != guest_id
        )
        self.assertEqual(game["game_id"], "whot")
        self.assertEqual(game["status"], "active")
        self.assertGreater(guest["card_count"], 0)
        self.assertEqual(len(guest["hand"]), guest["card_count"])
        self.assertEqual(computer["hand"], [])
        self.assertGreater(computer["card_count"], 0)
        self.assertIsNotNone(game["state"]["discard_top"])

    def test_guest_solo_actions_require_the_session_token(self):
        with self.session_factory() as db:
            result = main.start_guest_solo_game(
                "chess",
                main.SoloGameStart(level=1, difficulty="easy"),
                db,
            )
            with self.assertRaises(HTTPException) as missing_token:
                main.play_guest_solo_game_action(
                    "chess",
                    result["session"]["solo_session_id"],
                    main.SoloGameAction(action="move", uci="e2e4"),
                    x_guest_token=None,
                    db=db,
                )
            with self.assertRaises(HTTPException) as wrong_token:
                main.play_guest_solo_game_action(
                    "chess",
                    result["session"]["solo_session_id"],
                    main.SoloGameAction(action="move", uci="e2e4"),
                    x_guest_token="not-the-guest-token",
                    db=db,
                )

        self.assertEqual(missing_token.exception.status_code, 401)
        self.assertEqual(wrong_token.exception.status_code, 404)

    def test_selected_difficulty_is_persisted_and_returned(self):
        with self.session_factory() as db:
            started = self._start(db, "chess", difficulty="hard")
            current = main.get_current_solo_game(
                "chess",
                self._user(db),
                db,
            )
            persisted = db.get(
                models.SoloGameSession,
                started["session"]["solo_session_id"],
            )

        self.assertEqual(started["session"]["difficulty"], "hard")
        self.assertEqual(current["session"]["difficulty"], "hard")
        self.assertEqual(persisted.difficulty, "hard")

    def test_chess_computer_replies_and_state_is_persisted(self):
        with self.session_factory() as db:
            started = self._start(db, "chess")
            result = self._action(
                db,
                "chess",
                started["session"],
                {"action": "move", "uci": "e2e4"},
            )

        self.assertEqual(len(result["session"]["state"]["moves"]), 2)
        self.assertTrue(result["session"]["viewer"]["is_turn"])
        self.assertGreater(len(result["session"]["legal_moves"]), 0)

    def test_ludo_and_whot_computer_actions_preserve_public_game_state(self):
        with self.session_factory() as db:
            ludo_started = self._start(db, "ludo")
            with patch("app.solo_games.randbelow", return_value=0):
                ludo_result = self._action(
                    db,
                    "ludo",
                    ludo_started["session"],
                    {"action": "roll"},
                )

            whot_started = self._start(db, "whot")
            whot_state = db.get(
                models.SoloGameSession,
                whot_started["session"]["solo_session_id"],
            ).state
            user_moves = whot.legal_moves(whot_state, self.user_id)
            if user_moves:
                card_id = user_moves[0]
                card = next(
                    card for card in whot_state["players"][0]["hand"]
                    if card["id"] == card_id
                )
                action = {
                    "action": "play_card",
                    "card_id": card_id,
                    "chosen_suit": "circle" if card["number"] == 20 else None,
                }
            else:
                action = {"action": "draw"}
            whot_result = self._action(db, "whot", whot_started["session"], action)

        self.assertTrue(ludo_result["session"]["viewer"]["is_turn"])
        self.assertEqual(ludo_result["session"]["state"]["status"], "active")
        computer = next(
            player
            for player in whot_result["session"]["state"]["players"]
            if player["user_id"] != self.user_id
        )
        self.assertEqual(computer["hand"], [])
        self.assertGreater(computer["card_count"], 0)

    def test_solo_computer_draws_its_penalty_cards_but_leaves_human_penalty_pending(self):
        computer_id = -self.user_id
        state = whot.initial_state([self.user_id, computer_id])
        state["players"][0]["hand"] = [
            {"id": "triangle-9", "suit": "triangle", "number": 9}
        ]
        state["players"][1]["hand"] = [
            {"id": "circle-2", "suit": "circle", "number": 2},
            {"id": "square-9", "suit": "square", "number": 9},
        ]
        state["draw_pile"] = [
            {"id": f"cross-{number}", "suit": "cross", "number": number}
            for number in range(1, 6)
        ]
        state["discard_pile"] = [
            {"id": "circle-3", "suit": "circle", "number": 3}
        ]
        state["current_suit"] = "circle"
        state["turn_user_id"] = computer_id

        result = solo_games._play_whot_computer_turns(state, computer_id, 50)

        self.assertEqual(result["turn_user_id"], self.user_id)
        self.assertEqual(len(result["players"][0]["hand"]), 1)
        self.assertEqual(
            whot.pending_draw_for(result, self.user_id),
            {"reason": "pick_2", "remaining": 2},
        )

        result = whot.draw_card(result, self.user_id)
        self.assertEqual(len(result["players"][0]["hand"]), 3)
        self.assertIsNone(whot.pending_draw_for(result, self.user_id))
        self.assertEqual(result["turn_user_id"], computer_id)

    def test_solo_computer_pick_two_returns_manual_draw_prompt_to_player(self):
        with self.session_factory() as db:
            started = self._start(db, "whot")
            solo_session = db.get(
                models.SoloGameSession,
                started["session"]["solo_session_id"],
            )
            state = deepcopy(solo_session.state)
            computer_id = -self.user_id
            state["players"][0]["hand"] = [
                {"id": "circle-9", "suit": "circle", "number": 9},
                {"id": "triangle-6", "suit": "triangle", "number": 6},
            ]
            state["players"][1]["hand"] = [
                {"id": "circle-2", "suit": "circle", "number": 2},
                {"id": "square-9", "suit": "square", "number": 9},
            ]
            state["discard_pile"] = [
                {"id": "circle-3", "suit": "circle", "number": 3}
            ]
            state["current_suit"] = "circle"
            state["draw_pile"] = [
                {"id": f"cross-{number}", "suit": "cross", "number": number}
                for number in range(1, 7)
            ]
            state["turn_user_id"] = self.user_id
            solo_session.state = state
            db.commit()

            result = self._action(
                db,
                "whot",
                started["session"],
                {"action": "play_card", "card_id": "circle-9"},
            )
            penalty_result = self._action(
                db,
                "whot",
                started["session"],
                {"action": "draw"},
            )

        session = result["session"]
        self.assertTrue(session["viewer"]["is_turn"])
        self.assertTrue(session["can_draw"])
        self.assertEqual(
            session["state"]["pending_draw"],
            {"reason": "pick_2", "remaining": 2},
        )
        human = next(
            player
            for player in session["state"]["players"]
            if player["user_id"] == self.user_id
        )
        self.assertEqual(human["card_count"], 1)
        penalty_session = penalty_result["session"]
        self.assertIsNone(penalty_session["state"]["pending_draw"])
        player_after_penalty = next(
            player
            for player in penalty_session["state"]["players"]
            if player["user_id"] == self.user_id
        )
        self.assertEqual(player_after_penalty["card_count"], 3)

    def test_solo_golf_computer_takes_a_shot_and_polo_keeps_its_scorecard(self):
        with self.session_factory() as db:
            golf_started = self._start(db, "golf")
            golf_result = self._action(
                db,
                "golf",
                golf_started["session"],
                {"action": "shot", "angle": 0.1, "power": 0.5, "club": "iron"},
            )
            golf_computer = next(
                player
                for player in golf_result["session"]["state"]["players"]
                if player["user_id"] != self.user_id
            )

            polo_started = self._start(db, "polo")
            polo_result = self._action(
                db,
                "polo",
                polo_started["session"],
                {"action": "score", "value": 20},
            )
            polo_computer = next(
                team
                for team in polo_result["session"]["state"]["teams"]
                if team["user_id"] != self.user_id
            )

        self.assertGreaterEqual(golf_computer["strokes_this_hole"], 1)
        self.assertIsInstance(polo_computer["goals"][0], int)

    def test_solo_snooker_table_shot_is_applied_and_computer_replies(self):
        with self.session_factory() as db:
            started = self._start(db, "snooker")
            result = self._action(
                db,
                "snooker",
                started["session"],
                {"action": "shot", "angle": 0, "power": 0.1},
            )
        state = result["session"]["state"]
        self.assertEqual(state["mode"], "table")
        self.assertEqual(state["last_shot"]["player_id"], -self.user_id)
        self.assertTrue(result["session"]["viewer"]["is_turn"])

    def test_legacy_solo_snooker_scorecards_remain_supported(self):
        state = snooker.initial_state([self.user_id, -self.user_id])
        state = solo_games.apply_player_action(
            "snooker",
            state,
            self.user_id,
            1,
            {"action": "score", "value": 80},
        )
        self.assertNotIn("mode", state)
        self.assertEqual(state["players"][0]["scores"][0], 80)

    def test_winning_unlocks_next_level_only_for_that_game(self):
        with self.session_factory() as db:
            started = self._start(db, "polo")
            session = started["session"]
            result = None
            for _ in range(4):
                result = self._action(
                    db,
                    "polo",
                    session,
                    {"action": "score", "value": 20},
                )
                session = result["session"]

            self.assertEqual(session["status"], "finished")
            self.assertEqual(result["progress"]["highest_level"], 2)
            self.assertEqual(
                main.get_solo_game_progress("golf", self._user(db), db)["highest_level"],
                1,
            )
            self._start(db, "polo", level=2)
            with self.assertRaises(HTTPException) as error:
                self._start(db, "polo", level=3)

        self.assertEqual(error.exception.status_code, 409)

    def test_solo_sessions_are_private_to_their_owner(self):
        with self.session_factory() as db:
            started = self._start(db, "chess")
            with self.assertRaises(HTTPException) as error:
                self._action(
                    db,
                    "chess",
                    started["session"],
                    {"action": "move", "uci": "e2e4"},
                    user_id=self.other_user_id,
                )
            persisted = db.scalar(
                select(models.SoloGameSession).where(
                    models.SoloGameSession.id
                    == started["session"]["solo_session_id"]
                )
            )

        self.assertEqual(error.exception.status_code, 404)
        self.assertEqual(persisted.user_id, self.user_id)

    def test_non_golf_scorecard_opponents_scale_with_level(self):
        with patch("app.solo_games.randbelow", return_value=2):
            low_polo = solo_games._computer_polo_goals(1)
            high_polo = solo_games._computer_polo_goals(100)
            low_snooker = solo_games._computer_snooker_break(1)
            high_snooker = solo_games._computer_snooker_break(100)

        self.assertLess(low_polo, high_polo)
        self.assertLess(low_snooker, high_snooker)

    def test_difficulty_levels_change_computer_strength(self):
        easy = solo_games._computer_level(1, "easy")
        medium = solo_games._computer_level(1, "medium")
        hard = solo_games._computer_level(1, "hard")

        self.assertLess(easy, medium)
        self.assertLess(medium, hard)
        with patch("app.solo_games.randbelow", return_value=2):
            polo_scores = [
                solo_games._computer_polo_goals(skill)
                for skill in (easy, medium, hard)
            ]
        with patch("app.solo_games.randbelow", return_value=30):
            snooker_scores = [
                solo_games._computer_snooker_break(skill)
                for skill in (easy, medium, hard)
            ]

        self.assertLess(polo_scores[0], polo_scores[1])
        self.assertLess(polo_scores[1], polo_scores[2])
        self.assertLess(snooker_scores[0], snooker_scores[1])
        self.assertLess(snooker_scores[1], snooker_scores[2])

    def test_golf_computer_aiming_improves_with_level(self):
        state = solo_games.initial_state("golf", self.user_id)
        computer_id = -self.user_id
        state["turn_index"] = 1
        state["turn_user_id"] = computer_id
        with patch("app.solo_games.randbelow", return_value=2000):
            easy = solo_games._computer_golf_shot(state, computer_id, 15)
            hard = solo_games._computer_golf_shot(state, computer_id, 100)

        self.assertGreater(easy["last_shot"]["angle"], hard["last_shot"]["angle"])

    def test_hard_ludo_computer_prefers_the_highest_scoring_move(self):
        moves = [
            {
                "token_index": 0,
                "die_index": 0,
                "die_value": 1,
                "captures": [],
                "from_progress": 10,
                "to_progress": 11,
            },
            {
                "token_index": 1,
                "die_index": 1,
                "die_value": 1,
                "captures": [],
                "from_progress": 10,
                "to_progress": 20,
            },
        ]
        with patch("app.solo_games.choice", side_effect=lambda options: options[0]):
            easy_choice = solo_games._choose_ludo_move(
                moves,
                solo_games._computer_level(1, "easy"),
            )
            hard_choice = solo_games._choose_ludo_move(
                moves,
                solo_games._computer_level(1, "hard"),
            )

        self.assertEqual(easy_choice["token_index"], 0)
        self.assertEqual(hard_choice["token_index"], 1)

    def test_chess_search_depth_tracks_selected_difficulty(self):
        state = solo_games.initial_state("chess", self.user_id)
        state = main.chess_game.apply_move(state, self.user_id, "e2e4")
        expected_depths = {"easy": 1, "medium": 1, "hard": 2}

        for difficulty, expected_depth in expected_depths.items():
            with patch("app.solo_games._chess_minimax", return_value=0) as search:
                solo_games._choose_chess_move(
                    state,
                    solo_games._computer_level(1, difficulty),
                    difficulty,
                )
            self.assertEqual(
                {call.args[2] for call in search.call_args_list},
                {expected_depth},
            )


if __name__ == "__main__":
    unittest.main()
