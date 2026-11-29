import asyncio
import tempfile
import unittest

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import main, models
from app.db import Base


class PracticeRoomPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.engine = create_engine(
            f"sqlite:///{self.temp_dir.name}/test.db",
            connect_args={"check_same_thread": False},
        )
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine, autoflush=False)
        with self.session_factory() as db:
            self.host = models.User(username="host", password_hash="unused")
            self.invited = models.User(username="invited", password_hash="unused")
            self.outsider = models.User(username="outsider", password_hash="unused")
            db.add_all([self.host, self.invited, self.outsider])
            db.commit()
            self.host_id = self.host.id
            self.invited_id = self.invited.id
            self.outsider_id = self.outsider.id

    def tearDown(self):
        self.engine.dispose()
        self.temp_dir.cleanup()

    def test_rooms_are_private_unless_host_makes_them_public(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            private_room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="chess",
                    name="Private room",
                    max_players=2,
                ),
                host,
                db,
            )
            public_room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="chess",
                    name="Public room",
                    max_players=2,
                    is_public=True,
                ),
                host,
                db,
            )
            listed_room_ids = {
                room["id"] for room in main.practice_rooms(None, db)
            }

        self.assertFalse(private_room["is_public"])
        self.assertTrue(public_room["is_public"])
        self.assertNotIn(private_room["id"], listed_room_ids)
        self.assertIn(public_room["id"], listed_room_ids)

    def test_private_room_invitation_notifies_and_allows_joining(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            outsider = db.get(models.User, self.outsider_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="draughts",
                    name="Invite only",
                    max_players=2,
                ),
                host,
                db,
            )
            with self.assertRaises(HTTPException) as error:
                asyncio.run(main.join_practice_room(room["id"], outsider, db))
            self.assertEqual(error.exception.status_code, 403)

            invitation = main.invite_player_to_practice_room(
                room["id"],
                main.PracticeRoomInvitationCreate(username=" Invited "),
                host,
                db,
            )
            notifications = main.get_room_invitations(invited, db)
            result = asyncio.run(
                main.accept_room_invitation(invitation["id"], invited, db)
            )
            stored_invitation = db.get(
                models.PracticeRoomInvitation, invitation["id"]
            )
            seat = db.scalar(
                select(models.PracticeRoomSeat).where(
                    models.PracticeRoomSeat.room_id == room["id"],
                    models.PracticeRoomSeat.user_id == invited.id,
                )
            )

        self.assertEqual(notifications[0]["room_name"], "Invite only")
        self.assertEqual(notifications[0]["invited_by"], "host")
        self.assertTrue(result["game_started"])
        self.assertIsNotNone(seat)
        self.assertEqual(stored_invitation.status, "accepted")

    def test_room_starts_when_second_player_joins_before_capacity(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            outsider = db.get(models.User, self.outsider_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="ludo",
                    name="Four player room",
                    max_players=4,
                    is_public=True,
                ),
                host,
                db,
            )
            result = asyncio.run(
                main.join_practice_room(room["id"], invited, db)
            )
            with self.assertRaises(HTTPException) as error:
                asyncio.run(main.join_practice_room(room["id"], outsider, db))

        self.assertTrue(result["game_started"])
        self.assertEqual(result["players"], 2)
        self.assertEqual(error.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
