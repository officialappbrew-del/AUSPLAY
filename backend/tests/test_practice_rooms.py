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

    def _join_and_approve_whot(self, room_id, user, db):
        joined = asyncio.run(main.join_practice_room(room_id, user, db))
        if not joined["game_started"]:
            approval = asyncio.run(
                main.approve_practice_room_whot_rules(room_id, user, db)
            )
            self.assertTrue(approval["game_started"])

    def test_default_whot_rules_start_without_a_vote(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="whot",
                    name="Default rules",
                    max_players=2,
                    is_public=True,
                ),
                host,
                db,
            )

            joined = asyncio.run(
                main.join_practice_room(room["id"], invited, db)
            )
            game = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room["id"]
                )
            )
            stored_room = db.get(models.PracticeRoom, room["id"])
            approval_required = main._whot_rules_require_approval(stored_room)

        self.assertTrue(joined["game_started"])
        self.assertFalse(joined["rules_pending"])
        self.assertEqual(game.state["rules"], main.whot.DEFAULT_RULES)
        self.assertFalse(approval_required)

    def test_changing_a_default_rule_requires_every_player_to_agree(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="whot",
                    name="Changed rules",
                    max_players=2,
                    is_public=True,
                ),
                host,
                db,
            )
            updated = asyncio.run(
                main.update_practice_room_whot_rules(
                    room["id"],
                    main.WhotRulesSubmission(
                        pick_2=False,
                        pick_5=True,
                        include_whot_20=True,
                    ),
                    host,
                    db,
                )
            )
            joined = asyncio.run(
                main.join_practice_room(room["id"], invited, db)
            )
            game_before_agreement = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room["id"]
                )
            )
            approved = asyncio.run(
                main.approve_practice_room_whot_rules(room["id"], invited, db)
            )
            game = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room["id"]
                )
            )

        self.assertTrue(updated["approval_required"])
        self.assertFalse(updated["game_started"])
        self.assertTrue(joined["rules_pending"])
        self.assertFalse(joined["game_started"])
        self.assertIsNone(game_before_agreement)
        self.assertTrue(approved["game_started"])
        self.assertFalse(game.state["rules"]["pick_2"])

    def test_whot_room_uses_proposed_rules_after_every_player_agrees(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="whot",
                    name="House rules",
                    max_players=2,
                    is_public=True,
                    whot_rules=main.WhotRulesSubmission(
                        pick_2=False,
                        pick_5=True,
                        include_whot_20=False,
                    ),
                ),
                host,
                db,
            )
            join_result = asyncio.run(
                main.join_practice_room(room["id"], invited, db)
            )
            game_before_approval = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room["id"]
                )
            )
            approval = asyncio.run(
                main.approve_practice_room_whot_rules(room["id"], invited, db)
            )
            game = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room["id"]
                )
            )
            game_response = main.get_practice_game(room["id"], host, db)
            cards = (
                game.state["draw_pile"]
                + game.state["discard_pile"]
                + [
                    card
                    for player in game.state["players"]
                    for card in player["hand"]
                ]
            )

        self.assertFalse(join_result["game_started"])
        self.assertTrue(join_result["rules_pending"])
        self.assertIsNone(game_before_approval)
        self.assertTrue(approval["game_started"])
        self.assertEqual(
            game.state["rules"],
            {
                "pick_2": False,
                "pick_5": True,
                "include_whot_20": False,
            },
        )
        self.assertEqual(game_response["state"]["rules"], game.state["rules"])
        self.assertEqual(len(cards), 49)
        self.assertFalse(any(card["number"] == 20 for card in cards))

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

    def test_owner_can_delete_finished_room_without_erasing_game_history(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="ludo",
                    name="Finished room",
                    max_players=4,
                    is_public=True,
                ),
                host,
                db,
            )
            asyncio.run(main.join_practice_room(room["id"], invited, db))
            game = db.scalar(
                select(models.LudoGame).where(
                    models.LudoGame.room_id == room["id"]
                )
            )
            game.status = "finished"
            game.state = {
                **game.state,
                "status": "finished",
                "winner_user_id": host.id,
            }
            db.commit()
            invitation = main.invite_player_to_practice_room(
                room["id"],
                main.PracticeRoomInvitationCreate(username="outsider"),
                host,
                db,
            )

            with self.assertRaises(HTTPException) as not_host:
                asyncio.run(main.delete_practice_room(room["id"], invited, db))
            self.assertEqual(not_host.exception.status_code, 403)

            deleted = asyncio.run(
                main.delete_practice_room(room["id"], host, db)
            )
            stored_room = db.get(models.PracticeRoom, room["id"])
            stored_game = db.get(models.LudoGame, game.id)
            stored_invitation = db.get(
                models.PracticeRoomInvitation, invitation["id"]
            )
            listed_room_ids = {
                listed["id"] for listed in main.practice_rooms(None, db)
            }

        self.assertTrue(deleted["deleted"])
        self.assertIsNotNone(stored_room.closed_at)
        self.assertEqual(stored_game.status, "finished")
        self.assertEqual(stored_invitation.status, "expired")
        self.assertNotIn(room["id"], listed_room_ids)

    def test_owner_cannot_delete_active_room(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="draughts",
                    name="Active room",
                    max_players=2,
                    is_public=True,
                ),
                host,
                db,
            )
            asyncio.run(main.join_practice_room(room["id"], invited, db))

            with self.assertRaises(HTTPException) as error:
                asyncio.run(main.delete_practice_room(room["id"], host, db))
            stored_room = db.get(models.PracticeRoom, room["id"])

        self.assertEqual(error.exception.status_code, 409)
        self.assertIsNone(stored_room.closed_at)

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

    def test_host_can_update_room_stake_before_game_starts(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="chess",
                    name="Stake editable",
                    max_players=2,
                ),
                host,
                db,
            )
            with self.assertRaises(HTTPException) as insufficient_balance:
                asyncio.run(
                    main.update_practice_room_stake(
                        room["id"],
                        main.PracticeRoomStakeUpdate(stake_kobo=500),
                        host,
                        db,
                    )
                )
            self.assertEqual(insufficient_balance.exception.status_code, 422)

            db.add(
                models.LedgerEntry(
                    user_id=host.id,
                    account="available",
                    amount=1_000,
                    ref="test:room-stake",
                )
            )
            db.commit()
            updated = asyncio.run(
                main.update_practice_room_stake(
                    room["id"],
                    main.PracticeRoomStakeUpdate(stake_kobo=500),
                    host,
                    db,
                )
            )
            stored_room = db.get(models.PracticeRoom, room["id"])
            available_balance = main._wallet_balance(db, host.id)

        self.assertEqual(updated["stake_kobo"], 500)
        self.assertEqual(stored_room.stake_kobo, 500)
        self.assertEqual(available_balance, 1_000)

    def test_only_host_can_update_stake_and_not_after_game_starts(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            outsider = db.get(models.User, self.outsider_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="chess",
                    name="Host controls stake",
                    max_players=2,
                    is_public=True,
                ),
                host,
                db,
            )
            with self.assertRaises(HTTPException) as not_host:
                asyncio.run(
                    main.update_practice_room_stake(
                        room["id"],
                        main.PracticeRoomStakeUpdate(stake_kobo=0),
                        outsider,
                        db,
                    )
                )
            self.assertEqual(not_host.exception.status_code, 403)

            result = asyncio.run(main.join_practice_room(room["id"], invited, db))
            self.assertTrue(result["game_started"])
            with self.assertRaises(HTTPException) as game_started:
                asyncio.run(
                    main.update_practice_room_stake(
                        room["id"],
                        main.PracticeRoomStakeUpdate(stake_kobo=0),
                        host,
                        db,
                    )
                )

        self.assertEqual(game_started.exception.status_code, 409)

    def test_active_game_restarts_only_after_all_players_agree(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="whot",
                    name="Restart together",
                    max_players=2,
                    is_public=True,
                ),
                host,
                db,
            )
            self._join_and_approve_whot(room["id"], invited, db)
            game = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room["id"]
                )
            )
            initial_version = game.version

            first_vote = asyncio.run(
                main.request_practice_game_restart(room["id"], host, db)
            )
            self.assertEqual(first_vote["status"], "active")
            self.assertEqual(first_vote["room_round"]["round_number"], 1)
            self.assertEqual(
                first_vote["room_round"]["restart_vote"]["approved_player_count"],
                1,
            )
            self.assertTrue(
                first_vote["room_round"]["restart_vote"]["viewer_approved"]
            )

            restarted = asyncio.run(
                main.request_practice_game_restart(room["id"], invited, db)
            )
            events = db.scalars(
                select(models.WhotGameEvent)
                .where(models.WhotGameEvent.game_id == game.id)
                .order_by(models.WhotGameEvent.sequence)
            ).all()

        self.assertEqual(restarted["status"], "active")
        self.assertEqual(restarted["room_round"]["round_number"], 2)
        self.assertIsNone(restarted["room_round"]["restart_vote"])
        self.assertEqual(restarted["version"], initial_version + 1)
        self.assertEqual(
            [(event.event_type, event.payload["round_number"]) for event in events],
            [("game_started", 1), ("game_restarted", 2)],
        )

    def test_room_owner_can_change_game_for_a_unanimous_rematch(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="whot",
                    name="Change game together",
                    max_players=2,
                    is_public=True,
                ),
                host,
                db,
            )
            self._join_and_approve_whot(room["id"], invited, db)

            first_vote = asyncio.run(
                main.request_practice_game_restart(
                    room["id"],
                    host,
                    db,
                    main.PracticeGameRestartRequest(game_id="ludo"),
                )
            )
            rematch = asyncio.run(
                main.request_practice_game_restart(room["id"], invited, db)
            )
            old_game = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room["id"]
                )
            )
            new_game = db.scalar(
                select(models.LudoGame).where(
                    models.LudoGame.room_id == room["id"]
                )
            )
            stopped_events = db.scalars(
                select(models.WhotGameEvent).where(
                    models.WhotGameEvent.game_id == old_game.id
                )
            ).all()

        self.assertEqual(
            first_vote["room_round"]["restart_vote"]["next_game_id"],
            "ludo",
        )
        self.assertEqual(rematch["game_id"], "ludo")
        self.assertEqual(rematch["room_round"]["round_number"], 2)
        self.assertEqual(old_game.status, "stopped")
        self.assertEqual(new_game.status, "active")
        self.assertTrue(
            any(event.event_type == "game_stopped" for event in stopped_events)
        )

    def test_owner_invitation_replaces_a_leaving_free_game_player(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            replacement = db.get(models.User, self.outsider_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="whot",
                    name="Replacement player",
                    max_players=2,
                    is_public=True,
                ),
                host,
                db,
            )
            self._join_and_approve_whot(room["id"], invited, db)
            invitation = main.invite_player_to_practice_room(
                room["id"],
                main.PracticeRoomInvitationCreate(username="outsider"),
                host,
                db,
            )
            asyncio.run(main.leave_practice_room(room["id"], invited, db))
            waiting_game = main.get_practice_game(room["id"], host, db)
            self.assertTrue(waiting_game["room_round"]["replacement_pending"])
            self.assertEqual(
                [player["user_id"] for player in waiting_game["room_round"]["players"]],
                [host.id],
            )
            self.assertIn(
                invited.id,
                [player["user_id"] for player in waiting_game["state"]["players"]],
            )
            joined = asyncio.run(
                main.accept_room_invitation(invitation["id"], replacement, db)
            )
            game = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room["id"]
                )
            )
            room_seats = db.scalars(
                select(models.PracticeRoomSeat)
                .where(models.PracticeRoomSeat.room_id == room["id"])
                .order_by(models.PracticeRoomSeat.seat_number)
            ).all()
            replacement_game = main.get_practice_game(room["id"], replacement, db)
            replacement_event = db.scalar(
                select(models.WhotGameEvent).where(
                    models.WhotGameEvent.game_id == game.id,
                    models.WhotGameEvent.event_type == "player_replaced",
                )
            )
            host_leave = asyncio.run(
                main.leave_practice_room(room["id"], host, db)
            )
            room_seats = db.scalars(
                select(models.PracticeRoomSeat)
                .where(models.PracticeRoomSeat.room_id == room["id"])
                .order_by(models.PracticeRoomSeat.seat_number)
            ).all()
            with self.assertRaises(HTTPException) as former_player_access:
                main.get_practice_game(room["id"], invited, db)

        self.assertTrue(joined["replacement"])
        self.assertEqual(
            [player["user_id"] for player in replacement_game["state"]["players"]],
            [self.host_id, self.outsider_id],
        )
        self.assertEqual(
            [(seat.user_id, seat.left_at is not None) for seat in room_seats],
            [(self.host_id, True), (self.invited_id, True), (self.outsider_id, False)],
        )
        self.assertIsNotNone(replacement_event)
        self.assertEqual(host_leave["host_user_id"], self.outsider_id)
        self.assertEqual(former_player_access.exception.status_code, 403)

    def test_leaving_a_staked_two_player_match_forfeits_to_opponent(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            db.add_all([
                models.LedgerEntry(
                    user_id=host.id,
                    account="available",
                    amount=20_000,
                    ref="test:forfeit-host-funds",
                ),
                models.LedgerEntry(
                    user_id=invited.id,
                    account="available",
                    amount=20_000,
                    ref="test:forfeit-invited-funds",
                ),
            ])
            db.commit()
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="whot",
                    name="Staked forfeit",
                    max_players=2,
                    stake_kobo=10_000,
                    is_public=True,
                ),
                host,
                db,
            )
            self._join_and_approve_whot(room["id"], invited, db)
            result = asyncio.run(main.leave_practice_room(room["id"], invited, db))
            settlement = db.scalar(
                select(models.PracticeMatchRoundSettlement).where(
                    models.PracticeMatchRoundSettlement.room_id == room["id"]
                )
            )
            game = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room["id"]
                )
            )
            host_balance = main._wallet_balance(db, host.id)
            invited_balance = main._wallet_balance(db, invited.id)

        self.assertEqual(result["status"], "forfeited")
        self.assertEqual(game.state["winner_user_id"], self.host_id)
        self.assertEqual(settlement.status, "settled")
        self.assertEqual(host_balance, 29_000)
        self.assertEqual(invited_balance, 10_000)

    def test_staked_multiplayer_departure_continues_without_replacement(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            departed = db.get(models.User, self.outsider_id)
            db.add_all(
                [
                    models.LedgerEntry(
                        user_id=player.id,
                        account="available",
                        amount=20_000,
                        ref=f"test:multiplayer-funds:{player.id}",
                    )
                    for player in (host, invited, departed)
                ]
            )
            db.commit()
            room_model = models.PracticeRoom(
                game_id="whot",
                name="Multiplayer departure",
                host_user_id=host.id,
                max_players=3,
                stake_kobo=10_000,
                is_public=True,
            )
            db.add(room_model)
            db.flush()
            seats = [
                models.PracticeRoomSeat(
                    room_id=room_model.id,
                    user_id=player.id,
                    seat_number=seat_number,
                )
                for seat_number, player in enumerate(
                    (host, invited, departed),
                    start=1,
                )
            ]
            db.add_all(seats)
            db.flush()
            main._escrow_practice_room_stakes(db, room_model)
            main._start_room_game(db, room_model, seats)
            db.commit()

            result = asyncio.run(
                main.leave_practice_room(room_model.id, departed, db)
            )
            game = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room_model.id
                )
            )
            self.assertNotIn(
                departed.id,
                [player["user_id"] for player in game.state["players"]],
            )
            self.assertEqual(
                len([player for player in game.state["players"]]),
                2,
            )
            game.state = {
                **game.state,
                "status": "finished",
                "winner_user_id": host.id,
            }
            game.status = "finished"
            db.commit()
            main._settle_practice_match(db, room_model.id, game.state)
            db.commit()
            settlement = db.scalar(
                select(models.PracticeMatchRoundSettlement).where(
                    models.PracticeMatchRoundSettlement.room_id == room_model.id
                )
            )

        self.assertEqual(result["status"], "continued_without_replacement")
        self.assertEqual(settlement.total_pot_kobo, 30_000)

    def test_finished_game_replay_also_requires_every_player(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="chess",
                    name="Replay together",
                    max_players=2,
                    is_public=True,
                ),
                host,
                db,
            )
            asyncio.run(main.join_practice_room(room["id"], invited, db))
            game = db.scalar(
                select(models.ChessGame).where(
                    models.ChessGame.room_id == room["id"]
                )
            )
            game.state = {**game.state, "status": "finished", "winner_user_id": host.id}
            game.status = "finished"
            db.commit()

            first_vote = asyncio.run(
                main.request_practice_game_restart(room["id"], host, db)
            )
            still_finished = asyncio.run(
                main.request_practice_game_restart(room["id"], invited, db)
            )

        self.assertEqual(first_vote["status"], "finished")
        self.assertEqual(
            first_vote["room_round"]["restart_vote"]["mode"],
            "play_again",
        )
        self.assertEqual(still_finished["status"], "active")
        self.assertEqual(still_finished["room_round"]["round_number"], 2)

    def test_every_supported_room_game_can_restart_without_losing_events(self):
        event_models = {
            "draughts": models.PracticeGameEvent,
            "ludo": models.LudoGameEvent,
            "whot": models.WhotGameEvent,
            "chess": models.ChessGameEvent,
            "golf": models.GolfGameEvent,
            "polo": models.PoloGameEvent,
            "snooker": models.SnookerGameEvent,
        }
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            for game_id in sorted(main.PLAYABLE_GAME_IDS):
                with self.subTest(game_id=game_id):
                    room = models.PracticeRoom(
                        game_id=game_id,
                        name=f"Restart {game_id}",
                        host_user_id=host.id,
                        max_players=2,
                        is_public=True,
                    )
                    db.add(room)
                    db.flush()
                    seats = [
                        models.PracticeRoomSeat(
                            room_id=room.id,
                            user_id=host.id,
                            seat_number=1,
                        ),
                        models.PracticeRoomSeat(
                            room_id=room.id,
                            user_id=invited.id,
                            seat_number=2,
                        ),
                    ]
                    db.add_all(seats)
                    db.flush()
                    main._start_room_game(db, room, seats)
                    db.flush()

                    room.game_round = 2
                    main._start_room_game(db, room, seats)
                    db.flush()
                    game_model = main.HISTORICAL_GAME_MODELS[game_id]
                    game = db.scalar(
                        select(game_model).where(game_model.room_id == room.id)
                    )
                    events = db.scalars(
                        select(event_models[game_id])
                        .where(event_models[game_id].game_id == game.id)
                        .order_by(event_models[game_id].sequence)
                    ).all()
                    response = main.get_practice_game(room.id, host, db)

                    self.assertEqual(game.status, "active")
                    self.assertEqual(game.version, 1)
                    self.assertEqual(response["room_round"]["round_number"], 2)
                    self.assertEqual(
                        [(event.event_type, event.sequence) for event in events],
                        [("game_started", 0), ("game_restarted", 1)],
                    )
                    self.assertEqual(events[-1].payload["round_number"], 2)
                    if game_id == "ludo":
                        self.assertTrue(response["fairness"]["available"])
                        self.assertEqual(response["fairness"]["rolls"], [])
                    elif game_id == "whot":
                        cards = (
                            game.state["draw_pile"]
                            + game.state["discard_pile"]
                            + [
                                card
                                for player in game.state["players"]
                                for card in player["hand"]
                            ]
                        )
                        self.assertCountEqual(
                            [card["id"] for card in cards],
                            [card["id"] for card in main.whot.build_deck()],
                        )
                        self.assertFalse(
                            any(card["number"] in (6, 9) for card in cards)
                        )
            db.rollback()

    def test_unanimous_active_stop_refunds_and_reescrows_each_stake(self):
        with self.session_factory() as db:
            host = db.get(models.User, self.host_id)
            invited = db.get(models.User, self.invited_id)
            db.add_all([
                models.LedgerEntry(
                    user_id=host.id,
                    account="available",
                    amount=20_000,
                    ref="test:host-funds",
                ),
                models.LedgerEntry(
                    user_id=invited.id,
                    account="available",
                    amount=20_000,
                    ref="test:invited-funds",
                ),
            ])
            db.commit()
            room = main.create_practice_room(
                main.PracticeRoomCreate(
                    game_id="whot",
                    name="Staked restart",
                    max_players=2,
                    stake_kobo=10_000,
                    is_public=True,
                ),
                host,
                db,
            )
            self._join_and_approve_whot(room["id"], invited, db)
            asyncio.run(main.request_practice_game_restart(room["id"], host, db))
            restarted = asyncio.run(
                main.request_practice_game_restart(room["id"], invited, db)
            )
            game = db.scalar(
                select(models.WhotGame).where(
                    models.WhotGame.room_id == room["id"]
                )
            )
            game.state = {
                **game.state,
                "status": "finished",
                "winner_user_id": host.id,
            }
            game.status = "finished"
            db.commit()
            main._settle_practice_match(db, room["id"], game.state)
            db.commit()
            asyncio.run(main.request_practice_game_restart(room["id"], host, db))
            replayed = asyncio.run(
                main.request_practice_game_restart(room["id"], invited, db)
            )
            settlements = db.scalars(
                select(models.PracticeMatchRoundSettlement)
                .where(
                    models.PracticeMatchRoundSettlement.room_id == room["id"]
                )
                .order_by(models.PracticeMatchRoundSettlement.round_number)
            ).all()
            available_balances = [
                main._wallet_balance(db, player_id)
                for player_id in (host.id, invited.id)
            ]
            locked_balances = [
                main._wallet_balance(db, player_id, "locked")
                for player_id in (host.id, invited.id)
            ]

        self.assertEqual(restarted["room_round"]["round_number"], 2)
        self.assertEqual(replayed["room_round"]["round_number"], 3)
        self.assertEqual(
            [(settlement.round_number, settlement.status) for settlement in settlements],
            [(1, "refunded"), (2, "settled")],
        )
        self.assertEqual(available_balances, [19_000, 0])
        self.assertEqual(locked_balances, [10_000, 10_000])


if __name__ == "__main__":
    unittest.main()
