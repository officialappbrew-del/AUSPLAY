import unittest

from app.main import games


class GameCatalogueTests(unittest.TestCase):
    def test_dualsense_controller_is_described_as_a_way_to_play_ausplay_games(self):
        controller = next(game for game in games() if game["id"] == "ps5")

        self.assertEqual(controller["name"], "DualSense Controller")
        self.assertFalse(controller["playable"])
        self.assertIn("AusPlay games", controller["description"])
        self.assertIn("browser", controller["description"])
