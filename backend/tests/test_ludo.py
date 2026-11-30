import unittest

from app import ludo


class LudoEngineTests(unittest.TestCase):
    def setUp(self):
        self.state = ludo.initial_state([1, 2])

    def test_two_player_game_uses_opposite_colors_and_four_tokens(self):
        self.assertEqual(
            [(player["user_id"], player["color"]) for player in self.state["players"]],
            [(1, "red"), (2, "yellow")],
        )
        self.assertEqual(self.state["players"][0]["tokens"], [ludo.BASE] * 4)

    def test_six_can_leave_base_and_remaining_unusable_die_is_skipped(self):
        rolled = ludo.roll_dice(self.state, 1, [6, 4])
        self.assertEqual(
            [(move["die_index"], move["die_value"]) for move in ludo.legal_moves(rolled, 1)],
            [(0, 6)] * 4,
        )

        moved = ludo.move_token(rolled, 1, 0, 0)

        self.assertEqual(moved["players"][0]["tokens"][0], 0)
        self.assertEqual(moved["turn_user_id"], 2)
        self.assertEqual(moved["skipped_dice"], [1])
        self.assertEqual(ludo.pending_dice(moved), [])

    def test_both_dice_move_two_different_tokens_in_one_turn(self):
        self.state["players"][0]["tokens"] = [0, 5, ludo.BASE, ludo.BASE]
        rolled = ludo.roll_dice(self.state, 1, [6, 4])

        first_move = ludo.move_token(rolled, 1, 0, 0)
        self.assertEqual(first_move["players"][0]["tokens"][:2], [6, 5])
        self.assertEqual(ludo.pending_dice(first_move), [1])
        self.assertEqual(
            [move["token_index"] for move in ludo.legal_moves(first_move, 1, 1)],
            [1],
        )

        second_move = ludo.move_token(first_move, 1, 1, 1)

        self.assertEqual(second_move["players"][0]["tokens"][:2], [6, 9])
        self.assertEqual(second_move["turn_user_id"], 2)
        self.assertEqual(ludo.pending_dice(second_move), [])

    def test_unusable_die_is_skipped_while_other_die_can_finish_token(self):
        self.state["players"][0]["tokens"] = [56, ludo.BASE, ludo.BASE, ludo.BASE]
        rolled = ludo.roll_dice(self.state, 1, [2, 1])

        self.assertEqual(ludo.pending_dice(rolled), [1])
        self.assertEqual(rolled["skipped_dice"], [0])
        moved = ludo.move_token(rolled, 1, 0, 1)

        self.assertEqual(moved["players"][0]["tokens"][0], ludo.HOME_PROGRESS)
        self.assertEqual(moved["turn_user_id"], 2)

    def test_double_six_moves_two_tokens_then_grants_another_roll(self):
        rolled = ludo.roll_dice(self.state, 1, [6, 6])
        first_move = ludo.move_token(rolled, 1, 0, 0)
        second_move = ludo.move_token(first_move, 1, 1, 1)

        self.assertEqual(second_move["players"][0]["tokens"][:2], [0, 0])
        self.assertEqual(second_move["turn_user_id"], 1)
        self.assertTrue(second_move["extra_roll_available"])
        self.assertEqual(ludo.pending_dice(second_move), [])
        self.assertEqual(ludo.roll_dice(second_move, 1, [2, 3])["last_roll"], [2, 3])

    def test_double_six_grants_another_roll_even_when_no_token_can_move(self):
        self.state["players"][0]["tokens"] = [56] * 4
        rolled = ludo.roll_dice(self.state, 1, [6, 6])

        self.assertEqual(rolled["turn_user_id"], 1)
        self.assertEqual(rolled["last_result"], "no_legal_move")
        self.assertTrue(rolled["extra_roll_available"])

    def test_only_double_six_grants_an_extra_roll(self):
        self.state["players"][0]["tokens"] = [0, 5, ludo.BASE, ludo.BASE]
        rolled = ludo.roll_dice(self.state, 1, [4, 4])
        first_move = ludo.move_token(rolled, 1, 0, 0)
        second_move = ludo.move_token(first_move, 1, 1, 1)

        self.assertEqual(second_move["players"][0]["tokens"][:2], [4, 9])
        self.assertEqual(second_move["turn_user_id"], 2)
        self.assertFalse(second_move["extra_roll_available"])

    def test_no_legal_moves_passes_turn(self):
        rolled = ludo.roll_dice(self.state, 1, [2, 4])

        self.assertEqual(rolled["turn_user_id"], 2)
        self.assertEqual(rolled["last_result"], "no_legal_move")
        self.assertEqual(ludo.legal_moves(rolled, 1), [])

    def test_capture_sends_opponent_token_back_to_base(self):
        self.state["players"][0]["tokens"][0] = 8
        self.state["players"][1]["tokens"][0] = 35
        rolled = ludo.roll_dice(self.state, 1, [1, 2])

        moved = ludo.move_token(rolled, 1, 0, 0)

        self.assertEqual(moved["players"][0]["tokens"][0], 9)
        self.assertEqual(moved["players"][1]["tokens"][0], ludo.BASE)
        self.assertEqual(moved["last_result"], "captured")

    def test_safe_square_prevents_capture(self):
        self.state["players"][0]["tokens"][0] = 7
        self.state["players"][1]["tokens"][0] = 34
        rolled = ludo.roll_dice(self.state, 1, [1, 2])

        moved = ludo.move_token(rolled, 1, 0, 0)

        self.assertEqual(moved["players"][0]["tokens"][0], 8)
        self.assertEqual(moved["players"][1]["tokens"][0], 34)

    def test_blockade_prevents_passing(self):
        self.state["players"][0]["tokens"][0] = 0
        self.state["players"][1]["tokens"][0] = 29
        self.state["players"][1]["tokens"][1] = 29
        rolled = ludo.roll_dice(self.state, 1, [3, 4])

        self.assertEqual(rolled["turn_user_id"], 2)
        self.assertEqual(ludo.legal_moves(rolled, 1), [])

    def test_exact_roll_finishes_last_token_and_overshoot_is_rejected(self):
        self.state["players"][0]["tokens"] = [56, 57, 57, 57]
        rolled = ludo.roll_dice(self.state, 1, [1, 2])
        won = ludo.move_token(rolled, 1, 0, 0)
        self.assertEqual(won["status"], "finished")
        self.assertEqual(won["winner_user_id"], 1)

        self.state["players"][0]["tokens"] = [56, ludo.BASE, ludo.BASE, ludo.BASE]
        overshoot = ludo.roll_dice(self.state, 1, [2, 3])
        self.assertEqual(overshoot["turn_user_id"], 2)
        self.assertEqual(ludo.legal_moves(overshoot, 1), [])

    def test_rejects_reusing_a_token_or_an_unavailable_die(self):
        self.state["players"][0]["tokens"] = [0, 5, ludo.BASE, ludo.BASE]
        rolled = ludo.roll_dice(self.state, 1, [2, 3])
        first_move = ludo.move_token(rolled, 1, 0, 0)

        with self.assertRaisesRegex(ValueError, "cannot move"):
            ludo.move_token(first_move, 1, 0, 1)
        with self.assertRaisesRegex(ValueError, "cannot move"):
            ludo.move_token(first_move, 1, 1, 0)

    def test_pending_single_die_from_older_games_remains_playable(self):
        legacy_state = self.state.copy()
        for key in ("dice_values", "remaining_dice", "used_token_indices", "skipped_dice"):
            legacy_state.pop(key)
        legacy_state["die_value"] = 6

        moved = ludo.move_token(legacy_state, 1, 0)

        self.assertEqual(moved["players"][0]["tokens"][0], 0)
        self.assertEqual(moved["turn_user_id"], 1)
        self.assertTrue(moved["extra_roll_available"])

    def test_game_accepts_two_three_or_four_players(self):
        self.assertEqual(len(ludo.initial_state([1, 2, 3])["players"]), 3)
        self.assertEqual(len(ludo.initial_state([1, 2, 3, 4])["players"]), 4)
        with self.assertRaisesRegex(ValueError, "2-4"):
            ludo.initial_state([1])


if __name__ == "__main__":
    unittest.main()
