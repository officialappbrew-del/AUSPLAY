import unittest
from datetime import datetime, timedelta, timezone

from app import main


class GameTurnClockTests(unittest.TestCase):
    def setUp(self):
        self.created_at = datetime.now(timezone.utc) - timedelta(minutes=5)

    def test_turn_start_is_preserved_during_same_player_continuation(self):
        previous = {
            "turn_user_id": 1,
            "turn_started_at": "2026-01-01T10:00:00+00:00",
        }
        next_state = {"turn_user_id": 1}

        main._stamp_turn_started_at(previous, next_state, self.created_at)

        self.assertEqual(next_state["turn_started_at"], previous["turn_started_at"])

    def test_turn_start_resets_when_the_active_player_changes(self):
        previous = {
            "turn_user_id": 1,
            "turn_started_at": "2026-01-01T10:00:00+00:00",
        }
        next_state = {"turn_user_id": 2}

        main._stamp_turn_started_at(previous, next_state, self.created_at)

        self.assertGreater(
            datetime.fromisoformat(next_state["turn_started_at"]),
            self.created_at,
        )

    def test_turn_start_falls_back_to_game_creation_time(self):
        previous = {"turn_user_id": 1}
        next_state = {"turn_user_id": 1}

        main._stamp_turn_started_at(previous, next_state, self.created_at)

        self.assertEqual(next_state["turn_started_at"], self.created_at.isoformat())


if __name__ == "__main__":
    unittest.main()
