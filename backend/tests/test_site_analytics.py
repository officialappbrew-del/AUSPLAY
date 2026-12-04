import tempfile
import unittest
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import main, models


class SiteAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.engine = create_engine(
            f"sqlite:///{self.temp_dir.name}/test.db",
            connect_args={"check_same_thread": False},
        )
        models.User.__table__.create(self.engine)
        models.SiteVisitor.__table__.create(self.engine)
        models.SiteGamePresence.__table__.create(self.engine)
        self.session_factory = sessionmaker(bind=self.engine, autoflush=False)
        with self.session_factory() as db:
            admin = models.User(
                username="analytics_admin",
                password_hash="unused",
                role="admin",
            )
            player = models.User(username="analytics_player", password_hash="unused")
            db.add_all([admin, player])
            db.commit()
            self.admin_id = admin.id
            self.player_id = player.id

    def tearDown(self):
        self.engine.dispose()
        self.temp_dir.cleanup()

    def test_dashboard_counts_unique_visitors_and_active_game_players(self):
        first_visitor = UUID("8a8b710e-34e4-4909-8e8d-4c4a0b7df245")
        second_visitor = UUID("0118eaa4-887b-4ac8-bd43-47d36493cc70")
        first_tab = UUID("857b2881-dbe4-4a2d-b1ab-54c9571f4d94")
        second_tab = UUID("359d2e31-6179-4c27-aab7-e84e198874fe")
        third_tab = UUID("83cf2f53-b180-4c03-ae11-64640984fe10")
        with self.session_factory() as db:
            main.record_site_visit(main.SiteVisitInput(visitor_id=first_visitor), db)
            main.record_site_visit(main.SiteVisitInput(visitor_id=first_visitor), db)
            main.record_site_visit(main.SiteVisitInput(visitor_id=second_visitor), db)
            main.update_site_game_presence(
                main.SiteGamePresenceInput(
                    visitor_id=first_visitor,
                    presence_id=first_tab,
                    game_id="chess",
                ),
                db,
            )
            main.update_site_game_presence(
                main.SiteGamePresenceInput(
                    visitor_id=first_visitor,
                    presence_id=second_tab,
                    game_id="draughts",
                ),
                db,
            )
            main.update_site_game_presence(
                main.SiteGamePresenceInput(
                    visitor_id=second_visitor,
                    presence_id=third_tab,
                    game_id="draughts",
                ),
                db,
            )
            admin = db.get(models.User, self.admin_id)
            result = main.admin_site_analytics(user=admin, db=db)
            presence_rows = db.scalars(select(models.SiteGamePresence)).all()

        self.assertEqual(len(presence_rows), 3)
        self.assertEqual(result["total_visitors"], 2)
        self.assertEqual(result["page_views"], 3)
        self.assertEqual(result["visitors_today"], 2)
        self.assertEqual(result["active_game_players"], 2)
        games = {game["game_id"]: game["players"] for game in result["active_games"]}
        self.assertEqual(games, {"chess": 1, "draughts": 2})

    def test_non_admin_cannot_read_site_analytics(self):
        with self.session_factory() as db:
            player = db.get(models.User, self.player_id)
            with self.assertRaises(HTTPException) as error:
                main.admin_site_analytics(user=player, db=db)

        self.assertEqual(error.exception.status_code, 403)
