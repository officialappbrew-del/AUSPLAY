import unittest

from app import whot


def card(suit, number, copy=1):
    card_id = f"whot-{copy}" if number == 20 else f"{suit}-{number}"
    return {"id": card_id, "suit": None if number == 20 else suit, "number": number}


def state(hands, current_suit="circle", top_card=None, draw_pile=None):
    return {
        "players": [
            {"user_id": player_id, "hand": hand}
            for player_id, hand in enumerate(hands, start=1)
        ],
        "draw_pile": list(draw_pile or []),
        "discard_pile": [top_card or card(current_suit, 3)],
        "current_suit": current_suit,
        "turn_user_id": 1,
        "status": "active",
        "winner_user_id": None,
        "last_result": None,
    }


class WhotEngineTests(unittest.TestCase):
    def test_initial_state_deals_five_cards_and_keeps_a_non_whot_discard(self):
        game = whot.initial_state([1, 2, 3], whot.build_deck())

        self.assertEqual([len(player["hand"]) for player in game["players"]], [5, 5, 5])
        self.assertNotEqual(game["discard_pile"][0]["number"], 20)
        self.assertEqual(game["current_suit"], game["discard_pile"][0]["suit"])
        self.assertEqual(
            len(game["draw_pile"])
            + sum(len(player["hand"]) for player in game["players"])
            + 1,
            54,
        )
        deck = whot.build_deck()
        self.assertEqual(len(deck), 54)
        self.assertEqual(
            {
                suit: {card["number"] for card in deck if card["suit"] == suit}
                for suit in whot.SUITS
            },
            {
                "circle": {1, 2, 3, 4, 5, 7, 8, 10, 11, 12, 13, 14},
                "triangle": {1, 2, 3, 4, 5, 7, 8, 10, 11, 12, 13, 14},
                "cross": {1, 2, 3, 5, 7, 10, 11, 13, 14},
                "square": {1, 2, 3, 5, 7, 10, 11, 13, 14},
                "star": {1, 2, 3, 4, 5, 7, 8},
            },
        )
        wild_cards = [card for card in deck if card["number"] == 20]
        self.assertEqual(len(wild_cards), 5)
        self.assertTrue(all(card["suit"] is None for card in wild_cards))

    def test_house_rules_can_disable_pick_cards_and_remove_whot_cards(self):
        rules = {
            "pick_2": False,
            "pick_5": False,
            "include_whot_20": False,
        }
        game = whot.initial_state([1, 2], rules=rules)
        deck = (
            game["draw_pile"]
            + game["discard_pile"]
            + [card for player in game["players"] for card in player["hand"]]
        )

        self.assertEqual(game["rules"], rules)
        self.assertEqual(len(deck), 49)
        self.assertFalse(any(card["number"] == 20 for card in deck))
        for number in (2, 5):
            with self.subTest(number=number):
                playing_state = state(
                    [
                        [card("circle", number), card("triangle", 4)],
                        [card("star", 7)],
                    ],
                    top_card=card("circle", 3),
                )
                playing_state["rules"] = rules

                updated = whot.play_card(playing_state, 1, f"circle-{number}")

                self.assertIsNone(updated.get("pending_draw"))
                self.assertEqual(updated["turn_user_id"], 2)

    def test_legal_moves_match_suit_number_or_whot(self):
        game = state(
            [[
                card("triangle", 3),
                card("square", 7),
                card(None, 20),
                card("circle", 14),
            ], []],
            top_card=card("circle", 3),
        )

        self.assertEqual(
            whot.legal_moves(game, 1),
            ["triangle-3", "whot-1", "circle-14"],
        )
        self.assertEqual(whot.legal_moves(game, 2), [])

    def test_whot_requires_and_applies_a_chosen_suit(self):
        game = state([[card(None, 20), card("circle", 4)], [card("square", 9)]])

        with self.assertRaisesRegex(ValueError, "Choose a suit"):
            whot.play_card(game, 1, "whot-1")

        updated = whot.play_card(game, 1, "whot-1", "star")
        self.assertEqual(updated["current_suit"], "star")
        self.assertEqual(updated["turn_user_id"], 2)
        self.assertEqual(game["players"][0]["hand"], [card(None, 20), card("circle", 4)])

    def test_hold_and_suspension_skip_the_next_player(self):
        for number, expected_turn, result in ((1, 3, "held"), (8, 3, "suspended")):
            with self.subTest(number=number):
                game = state(
                    [
                        [card("circle", number), card("square", 9)],
                        [card("triangle", 6)],
                        [card("star", 7)],
                    ],
                    top_card=card("circle", 3),
                )

                updated = whot.play_card(game, 1, f"circle-{number}")

                self.assertEqual(updated["turn_user_id"], expected_turn)
                self.assertEqual(updated["last_result"], result)

    def test_hold_returns_the_turn_to_the_same_player_in_a_two_player_game(self):
        game = state(
            [[card("circle", 1), card("square", 9)], [card("triangle", 6)]],
            top_card=card("circle", 3),
        )

        updated = whot.play_card(game, 1, "circle-1")

        self.assertEqual(updated["turn_user_id"], 1)

    def test_one_draw_action_takes_all_pick_penalty_cards(self):
        for number, penalty in ((2, 2), (5, 3)):
            with self.subTest(number=number):
                draw_pile = [card("square", value) for value in range(1, penalty + 1)]
                game = state(
                    [
                        [card("circle", number), card("square", 9)],
                        [card("triangle", 6)],
                        [card("star", 7)],
                    ],
                    top_card=card("circle", 3),
                    draw_pile=draw_pile,
                )

                updated = whot.play_card(game, 1, f"circle-{number}")

                self.assertEqual(len(updated["players"][1]["hand"]), 1)
                self.assertEqual(updated["turn_user_id"], 2)
                self.assertEqual(updated["pending_draw"]["targets"][0]["remaining"], penalty)
                self.assertEqual(whot.pending_draw_for(updated, 2)["remaining"], penalty)
                self.assertEqual(whot.legal_moves(updated, 2), [])

                updated = whot.draw_card(updated, 2)
                self.assertEqual(len(updated["players"][1]["hand"]), 1 + penalty)
                self.assertEqual(updated["turn_user_id"], 3)
                self.assertIsNone(updated["pending_draw"])

    def test_general_market_lets_each_opponent_draw_manually_then_returns_turn(self):
        game = state(
            [
                [card("circle", 14), card("square", 9)],
                [card("triangle", 6)],
                [card("star", 7)],
            ],
            top_card=card("circle", 3),
            draw_pile=[card("square", 4), card("cross", 11)],
        )

        updated = whot.play_card(game, 1, "circle-14")

        self.assertEqual([len(player["hand"]) for player in updated["players"]], [1, 1, 1])
        self.assertEqual(updated["turn_user_id"], 2)
        self.assertEqual(updated["last_result"], "general_market_pending")

        updated = whot.draw_card(updated, 2)
        self.assertEqual(updated["turn_user_id"], 3)
        self.assertEqual(len(updated["players"][1]["hand"]), 2)
        self.assertEqual(len(updated["players"][2]["hand"]), 1)

        updated = whot.draw_card(updated, 3)
        self.assertEqual(updated["turn_user_id"], 1)
        self.assertIsNone(updated["pending_draw"])
        self.assertEqual([len(player["hand"]) for player in updated["players"]], [1, 2, 2])

    def test_computer_pick_penalty_waits_for_human_to_draw(self):
        game = whot.initial_state([1, 2])
        game["players"][0]["hand"] = [card("triangle", 9)]
        game["players"][1]["hand"] = [card("circle", 2), card("square", 9)]
        game["discard_pile"] = [card("circle", 3)]
        game["current_suit"] = "circle"
        game["draw_pile"] = [card("square", number) for number in range(1, 6)]
        game["turn_user_id"] = 2

        updated = whot.play_card(game, 2, "circle-2")

        self.assertEqual(len(updated["players"][0]["hand"]), 1)
        self.assertEqual(updated["turn_user_id"], 1)
        self.assertEqual(whot.pending_draw_for(updated, 1), {"reason": "pick_2", "remaining": 2})

        updated = whot.draw_card(updated, 1)
        self.assertEqual(len(updated["players"][0]["hand"]), 3)
        self.assertIsNone(whot.pending_draw_for(updated, 1))
        self.assertEqual(updated["turn_user_id"], 2)
    def test_draw_is_available_with_a_legal_play_and_passes_after_drawing(self):
        game = state(
            [[card("circle", 9)], [card("square", 7)]],
            draw_pile=[card("cross", 10)],
        )
        game["current_suit"] = "circle"

        self.assertTrue(whot.can_draw(game, 1))
        updated = whot.draw_card(game, 1)

        self.assertEqual(len(updated["players"][0]["hand"]), 2)
        self.assertEqual(updated["turn_user_id"], 2)
        self.assertEqual(updated["last_result"], "drew_card")

    def test_draw_is_unavailable_when_no_cards_remain(self):
        game = state([[card("triangle", 9)], [card("square", 7)]])
        game["current_suit"] = "circle"

        self.assertFalse(whot.can_draw(game, 1))
        with self.assertRaisesRegex(ValueError, "no cards left"):
            whot.draw_card(game, 1)

    def test_draw_recycles_the_discard_pile_without_the_top_card(self):
        top_card = card("circle", 3)
        game = state(
            [[card("triangle", 9)], [card("square", 7)]],
            top_card=top_card,
        )
        game["current_suit"] = "circle"
        game["discard_pile"] = [card("triangle", 4), top_card]

        updated = whot.draw_card(game, 1)

        self.assertEqual(updated["players"][0]["hand"][-1], card("triangle", 4))
        self.assertEqual(updated["discard_pile"], [top_card])

    def test_playing_the_last_card_wins(self):
        game = state([[card("circle", 9)], [card("square", 7)]])

        updated = whot.play_card(game, 1, "circle-9")

        self.assertEqual(updated["status"], "finished")
        self.assertEqual(updated["winner_user_id"], 1)
        self.assertEqual(updated["last_result"], "won")


if __name__ == "__main__":
    unittest.main()
