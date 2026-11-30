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
