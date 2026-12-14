import unittest

from app.main import games


class GameCatalogueTests(unittest.TestCase):
    def test_dualsense_controller_is_not_listed_as_a_game(self):
        self.assertNotIn("ps5", {game["id"] for game in games()})
