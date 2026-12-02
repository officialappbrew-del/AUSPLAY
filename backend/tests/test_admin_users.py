import asyncio
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi import HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import main, models
from app.db import Base
from app.security import make_token


class AdminUserManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.engine = create_engine(
            f"sqlite:///{self.temp_dir.name}/test.db",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(
            self.engine,
            tables=[
                models.User.__table__,
                models.LedgerEntry.__table__,
                models.AdminUserAction.__table__,
                models.AdminWalletTopUp.__table__,
                models.PracticeRoom.__table__,
                models.PracticeRoomSeat.__table__,
                models.DraughtsGame.__table__,
                models.ChessGame.__table__,
                models.GolfGame.__table__,
                models.PoloGame.__table__,
                models.SnookerGame.__table__,
                models.LudoGame.__table__,
                models.WhotGame.__table__,
            ],
        )
        self.session_factory = sessionmaker(bind=self.engine, autoflush=False)
        with self.session_factory() as db:
            admin = models.User(
                username="admin_user",
                password_hash="unused",
                role="admin",
            )
            player = models.User(
                username="managed_player",
                display_name="Managed Player",
                email="player@example.com",
                email_verified_at=datetime.now(timezone.utc),
                password_hash="unused",
            )
            db.add_all([admin, player])
            db.flush()
            db.add_all([
                models.LedgerEntry(
                    user_id=player.id,
                    account="available",
                    amount=12345,
                    ref="deposit:test",
                ),
                models.LedgerEntry(
                    user_id=player.id,
                    account="locked",
                    amount=2500,
                    ref="match:test",
                ),
            ])
            db.commit()
            self.admin_id = admin.id
            self.player_id = player.id

    def tearDown(self):
        self.engine.dispose()
        self.temp_dir.cleanup()

    def test_admin_search_returns_private_account_details_and_balances(self):
        with self.session_factory() as db:
            admin = db.get(models.User, self.admin_id)
            result = main.admin_users(
                search="managed",
                limit=25,
                offset=0,
                game_id=None,
                min_win_rate=None,
                max_win_rate=None,
                user=admin,
                db=db,
            )

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["users"][0]["username"], "managed_player")
        self.assertEqual(result["users"][0]["email"], "player@example.com")
        self.assertTrue(result["users"][0]["email_verified"])
        self.assertEqual(result["users"][0]["available_kobo"], 12345)
        self.assertEqual(result["users"][0]["locked_kobo"], 2500)
        self.assertNotIn("password_hash", result["users"][0])

    def test_non_admin_cannot_list_or_update_users(self):
        with self.session_factory() as db:
            player = db.get(models.User, self.player_id)
            with self.assertRaises(HTTPException) as list_error:
                main.admin_users(user=player, db=db)
            with self.assertRaises(HTTPException) as update_error:
                asyncio.run(
                    main.admin_update_user(
                        self.player_id,
                        main.AdminUserUpdate(
                            display_name="Changed Player",
                            email=None,
                            role="player",
                        ),
                        user=player,
                        db=db,
                    )
                )

        self.assertEqual(list_error.exception.status_code, 403)
        self.assertEqual(update_error.exception.status_code, 403)

    def test_admin_can_edit_profile_and_role_and_old_sessions_are_revoked(self):
        with self.session_factory() as db:
            admin = db.get(models.User, self.admin_id)
            old_token = make_token(self.player_id, 0)
            updated = asyncio.run(
                main.admin_update_user(
                    self.player_id,
                    main.AdminUserUpdate(
                        display_name="Updated Player",
                        email="updated@example.com",
                        role="admin",
                    ),
                    user=admin,
                    db=db,
                )
            )
            with self.assertRaises(HTTPException) as auth_error:
                main.current_user(
                    HTTPAuthorizationCredentials(
                        scheme="Bearer",
                        credentials=old_token,
                    ),
                    db,
                )
            audit = db.scalar(
                select(models.AdminUserAction).where(
                    models.AdminUserAction.target_user_id == self.player_id
                )
            )

        self.assertEqual(updated["display_name"], "Updated Player")
        self.assertEqual(updated["email"], "updated@example.com")
        self.assertEqual(updated["role"], "admin")
        self.assertFalse(updated["email_verified"])
        self.assertEqual(auth_error.exception.status_code, 401)
        self.assertEqual(audit.changed_fields, ["display_name", "email", "role"])

    def test_deactivation_revokes_sessions_and_keeps_wallet_history(self):
        with self.session_factory() as db:
            admin = db.get(models.User, self.admin_id)
            old_token = make_token(self.player_id, 0)
            result = asyncio.run(
                main.admin_update_user_status(
                    self.player_id,
                    main.AdminUserStatusUpdate(is_active=False),
                    user=admin,
                    db=db,
                )
            )
            entries = db.scalars(
                select(models.LedgerEntry).where(
                    models.LedgerEntry.user_id == self.player_id
                )
            ).all()
            audit = db.scalar(
                select(models.AdminUserAction).where(
                    models.AdminUserAction.target_user_id == self.player_id
                )
            )
            with self.assertRaises(HTTPException) as auth_error:
                main.current_user(
                    HTTPAuthorizationCredentials(
                        scheme="Bearer",
                        credentials=old_token,
                    ),
                    db,
                )
            with self.assertRaises(HTTPException) as login_error:
                with patch("app.main.verify_password", return_value=True):
                    main.login(
                        main.Credentials(
                            username="managed_player",
                            password="player-password",
                        ),
                        Response(),
                        db,
                    )
            with self.assertRaises(HTTPException) as topup_error:
                main.admin_wallet_topup(
                    main.AdminWalletTopUpRequest(
                        username="managed_player",
                        amount_kobo=10000,
                        reference="inactive-credit-01",
                        reason="Must not credit an inactive account",
                    ),
                    admin,
                    db,
                )

        self.assertFalse(result["is_active"])
        self.assertEqual(len(entries), 2)
        self.assertEqual(audit.action, "deactivated")
        self.assertEqual(auth_error.exception.status_code, 401)
        self.assertEqual(login_error.exception.status_code, 403)
        self.assertEqual(topup_error.exception.status_code, 409)

    def test_admin_cannot_deactivate_self_or_remove_last_admin(self):
        with self.session_factory() as db:
            admin = db.get(models.User, self.admin_id)
            with self.assertRaises(HTTPException) as self_error:
                asyncio.run(
                    main.admin_update_user_status(
                        self.admin_id,
                        main.AdminUserStatusUpdate(is_active=False),
                        user=admin,
                        db=db,
                    )
                )
            with self.assertRaises(HTTPException) as role_error:
                asyncio.run(
                    main.admin_update_user(
                        self.admin_id,
                        main.AdminUserUpdate(
                            display_name="Admin User",
                            email=None,
                            role="player",
                        ),
                        user=admin,
                        db=db,
                    )
                )

        self.assertEqual(self_error.exception.status_code, 409)
        self.assertEqual(role_error.exception.status_code, 409)


class AdminPlayerStatsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.engine = create_engine(
            f"sqlite:///{self.temp_dir.name}/test.db",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine, autoflush=False)
        with self.session_factory() as db:
            admin = models.User(
                username="stats_admin",
                password_hash="unused",
                role="admin",
            )
            player = models.User(username="stats_player", password_hash="unused")
            opponent = models.User(username="stats_opponent", password_hash="unused")
            db.add_all([admin, player, opponent])
            db.flush()
            won_room = models.PracticeRoom(
                game_id="draughts",
                name="Player win",
                host_user_id=opponent.id,
                max_players=2,
                is_public=True,
            )
            lost_room = models.PracticeRoom(
                game_id="chess",
                name="Player loss",
                host_user_id=opponent.id,
                max_players=2,
                is_public=True,
            )
            db.add_all([won_room, lost_room])
            db.flush()
            db.add_all([
                models.PracticeRoomSeat(
                    room_id=won_room.id,
                    user_id=player.id,
                    seat_number=1,
                ),
                models.PracticeRoomSeat(
                    room_id=won_room.id,
                    user_id=opponent.id,
                    seat_number=2,
                ),
                models.PracticeRoomSeat(
                    room_id=lost_room.id,
                    user_id=player.id,
                    seat_number=1,
                ),
                models.PracticeRoomSeat(
                    room_id=lost_room.id,
                    user_id=opponent.id,
                    seat_number=2,
                ),
            ])
            db.add_all([
                models.DraughtsGame(
                    room_id=won_room.id,
                    red_player_id=player.id,
                    black_player_id=opponent.id,
                    state={"status": "finished", "winner_user_id": player.id},
                    status="finished",
                ),
                models.ChessGame(
                    room_id=lost_room.id,
                    white_player_id=opponent.id,
                    black_player_id=player.id,
                    state={"status": "finished", "winner_user_id": opponent.id},
                    status="finished",
                ),
            ])
            db.commit()
            self.admin_id = admin.id
            self.player_id = player.id

    def tearDown(self):
        self.engine.dispose()
        self.temp_dir.cleanup()

    def test_admin_can_view_per_game_wins_losses_and_win_rate(self):
        with self.session_factory() as db:
            admin = db.get(models.User, self.admin_id)
            result = main.admin_user_stats(self.player_id, user=admin, db=db)
            users = main.admin_users(
                search="stats_player",
                limit=25,
                offset=0,
                game_id=None,
                min_win_rate=None,
                max_win_rate=None,
                user=admin,
                db=db,
            )
            game_filtered_users = main.admin_users(
                search="",
                limit=25,
                offset=0,
                game_id="draughts",
                min_win_rate=90,
                max_win_rate=None,
                user=admin,
                db=db,
            )
            game_filtered_losers = main.admin_users(
                search="",
                limit=25,
                offset=0,
                game_id="chess",
                min_win_rate=0,
                max_win_rate=0,
                user=admin,
                db=db,
            )

        self.assertEqual(result["stats"]["played"], 2)
        self.assertEqual(result["stats"]["wins"], 1)
        self.assertEqual(result["stats"]["losses"], 1)
        self.assertEqual(result["stats"]["win_rate"], 50.0)
        games = {game["game_id"]: game for game in result["games"]}
        self.assertEqual(games["draughts"]["wins"], 1)
        self.assertEqual(games["draughts"]["losses"], 0)
        self.assertEqual(games["chess"]["wins"], 0)
        self.assertEqual(games["chess"]["losses"], 1)
        row_stats = users["users"][0]["match_stats"]
        self.assertEqual(row_stats["played"], 2)
        self.assertEqual(row_stats["wins"], 1)
        self.assertEqual(row_stats["losses"], 1)
        self.assertEqual(row_stats["win_rate"], 50.0)
        self.assertEqual(game_filtered_users["total"], 1)
        self.assertEqual(
            game_filtered_users["users"][0]["username"],
            "stats_player",
        )
        self.assertEqual(
            game_filtered_users["users"][0]["match_stats"]["games"]["draughts"]["win_rate"],
            100.0,
        )
        self.assertEqual(game_filtered_losers["total"], 1)
        self.assertEqual(
            game_filtered_losers["users"][0]["username"],
            "stats_player",
        )

    def test_non_admin_cannot_view_player_stats(self):
        with self.session_factory() as db:
            player = db.get(models.User, self.player_id)
            with self.assertRaises(HTTPException) as error:
                main.admin_user_stats(self.player_id, user=player, db=db)

        self.assertEqual(error.exception.status_code, 403)
