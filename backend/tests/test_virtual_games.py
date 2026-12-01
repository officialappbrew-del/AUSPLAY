import asyncio
import hashlib
import hmac
import json
import os
import unittest
from datetime import timedelta
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app import main, models
from app.db import Base


class VirtualGameTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine, autoflush=False)
        with self.session_factory() as db:
            self.player_a = models.User(username="virtual_player_a", password_hash="unused")
            self.player_b = models.User(username="virtual_player_b", password_hash="unused")
            self.predictor = models.User(username="virtual_predictor", password_hash="unused")
            self.admin = models.User(
                username="virtual_admin",
                password_hash="unused",
                role="admin",
            )
            db.add_all([self.player_a, self.player_b, self.predictor, self.admin])
            db.flush()
            self.player_a_id = self.player_a.id
            self.player_b_id = self.player_b.id
            self.predictor_id = self.predictor.id
            self.admin_id = self.admin.id
            db.commit()

    def tearDown(self):
        self.engine.dispose()

    def _fund(self, db, user_id, amount_kobo):
        db.add(models.LedgerEntry(
            user_id=user_id,
            account="available",
            amount=amount_kobo,
            ref=f"test-funding:{user_id}:{amount_kobo}",
        ))
        db.flush()

    def _create_completed_chess(self, db, winner, updated_at):
        room = models.PracticeRoom(
            game_id="chess",
            name="Historical match",
            host_user_id=self.player_a_id,
            max_players=2,
        )
        db.add(room)
        db.flush()
        db.add_all([
            models.PracticeRoomSeat(
                room_id=room.id,
                user_id=self.player_a_id,
                seat_number=1,
            ),
            models.PracticeRoomSeat(
                room_id=room.id,
                user_id=self.player_b_id,
                seat_number=2,
            ),
            models.ChessGame(
                room_id=room.id,
                white_player_id=self.player_a_id,
                black_player_id=self.player_b_id,
                state={
                    "status": "finished",
                    "winner_user_ids": winner if isinstance(winner, list) else (
                        [winner] if winner is not None else []
                    ),
                },
                status="finished",
                updated_at=updated_at,
            ),
        ])
        db.flush()
        return room.id

    def _seed_completed_chess(self, db, count=10, winner=None):
        winner = self.player_a_id if winner is None else winner
        now = models.now()
        for index in range(count):
            self._create_completed_chess(
                db,
                winner,
                now - timedelta(days=count - index),
            )
        db.commit()

    def _open_round(self, db, user_id=None):
        player = db.get(models.User, user_id or self.predictor_id)
        return main.get_virtual_games(player, db)["active_round"]

    def test_accounts_start_with_zero_balance_and_demo_round_rejects_stakes(self):
        with self.session_factory() as db:
            feed = main.get_virtual_games(db.get(models.User, self.predictor_id), db)
            round_data = feed["active_round"]
            balance = main._wallet_balance(db, self.predictor_id)
            demo_pick = main.place_virtual_bet(
                round_data["id"],
                main.VirtualBetSubmission(
                    outcome_key="player_1",
                    stake_kobo=0,
                ),
                db.get(models.User, self.predictor_id),
                db,
            )
            with self.assertRaises(HTTPException) as result:
                main.place_virtual_bet(
                    round_data["id"],
                    main.VirtualBetSubmission(
                        outcome_key="player_1",
                        stake_kobo=100,
                    ),
                    db.get(models.User, self.predictor_id),
                    db,
                )

        self.assertEqual(balance, 0)
        self.assertTrue(round_data["is_demo"])
        self.assertTrue(demo_pick["demo"])
        self.assertEqual(result.exception.status_code, 409)

    def test_accumulator_stakes_generated_round_and_settles_return(self):
        stake_kobo = 500
        request_key = "generated-accumulator-request-01"
        with self.session_factory() as db:
            player = db.get(models.User, self.predictor_id)
            self._fund(db, self.predictor_id, 10_000)
            feed = main.get_virtual_games(player, db)
            round_data = feed["active_round"]
            virtual_round = db.get(models.VirtualRound, round_data["id"])
            selected_outcome = virtual_round.outcome_key
            selected_odds_milli = virtual_round.odds[selected_outcome]

            request = main.VirtualAccumulatorSubmission(
                stake_kobo=stake_kobo,
                request_key=request_key,
                selections=[
                    main.VirtualAccumulatorSelectionSubmission(
                        round_id=virtual_round.id,
                        outcome_key=selected_outcome,
                    )
                ],
            )
            result = main.place_virtual_accumulator(request, player, db)
            self.assertEqual(result["combined_odds_milli"], selected_odds_milli)
            expected_payout = stake_kobo * selected_odds_milli // 1000
            self.assertEqual(result["potential_payout_kobo"], expected_payout)
            self.assertEqual(main._wallet_balance(db, self.predictor_id), 9_500)
            self.assertEqual(
                main._wallet_balance(db, self.predictor_id, "locked"),
                stake_kobo,
            )

            repeated = main.place_virtual_accumulator(request, player, db)
            self.assertEqual(repeated["id"], result["id"])
            self.assertEqual(main._wallet_balance(db, self.predictor_id), 9_500)

            virtual_round.closes_at = models.now() - timedelta(seconds=16)
            db.commit()
            settled_feed = main.get_virtual_games(player, db)
            accumulator = settled_feed["recent_accumulators"][0]
            final_available = main._wallet_balance(db, self.predictor_id)
            final_locked = main._wallet_balance(db, self.predictor_id, "locked")

        self.assertEqual(accumulator["status"], "won")
        self.assertEqual(accumulator["payout_kobo"], expected_payout)
        self.assertEqual(final_available, 10_000 - stake_kobo + expected_payout)
        self.assertEqual(final_locked, 0)

    def test_accumulator_multiplies_odds_across_selected_rounds(self):
        with self.session_factory() as db:
            player = db.get(models.User, self.predictor_id)
            self._fund(db, self.predictor_id, 5_000)
            feed = main.get_virtual_games(player, db)
            generated_rounds = [
                round_data
                for round_data in feed["active_rounds"]
                if round_data["is_demo"]
            ][:2]
            selected_odds = [
                db.get(models.VirtualRound, round_data["id"]).odds["player_1"]
                for round_data in generated_rounds
            ]
            selections = [
                main.VirtualAccumulatorSelectionSubmission(
                    round_id=round_data["id"],
                    outcome_key="player_1",
                )
                for round_data in generated_rounds
            ]
            result = main.place_virtual_accumulator(
                main.VirtualAccumulatorSubmission(
                    stake_kobo=1_000,
                    request_key="multi-round-accumulator-001",
                    selections=selections,
                ),
                player,
                db,
            )
            final_locked = main._wallet_balance(db, self.predictor_id, "locked")

        expected_combined_odds = (
            selected_odds[0] * selected_odds[1] + 500
        ) // 1000
        self.assertEqual(result["combined_odds_milli"], expected_combined_odds)
        self.assertEqual(
            result["potential_payout_kobo"],
            1_000 * expected_combined_odds // 1000,
        )
        self.assertEqual(result["available_kobo"], 4_000)
        self.assertEqual(final_locked, 1_000)

    def test_existing_historical_round_odds_stay_within_requested_range(self):
        with self.session_factory() as db:
            self._seed_completed_chess(db, count=10)
            feed = main.get_virtual_games(db.get(models.User, self.predictor_id), db)
            chess_round = next(
                round_data for round_data in feed["active_rounds"]
                if round_data["game_id"] == "chess" and round_data["participant_count"] == 2
            )
            initial_odds = [
                option["historical_odds_milli"] for option in chess_round["options"]
            ]
            self.assertTrue(all(
                450 <= odd <= 2550 and odd % 10 == 0
                for odd in initial_odds
            ))
            virtual_round = db.get(models.VirtualRound, chess_round["id"])
            virtual_round.odds = {"player_1": 3000, "player_2": 4000, "draw": 5000}
            db.commit()
            refreshed_feed = main.get_virtual_games(db.get(models.User, self.predictor_id), db)

        refreshed_chess_round = next(
            round_data for round_data in refreshed_feed["active_rounds"]
            if round_data["id"] == chess_round["id"]
        )
        odds = [option["historical_odds_milli"] for option in refreshed_chess_round["options"]]
        self.assertTrue(all(450 <= odd <= 2550 for odd in odds))

    def test_open_generated_round_odds_remain_stable_across_refresh(self):
        with self.session_factory() as db:
            player = db.get(models.User, self.predictor_id)
            feed = main.get_virtual_games(player, db)
            round_data = feed["active_round"]
            virtual_round = db.get(models.VirtualRound, round_data["id"])
            odds_before_refresh = dict(virtual_round.odds)
            refreshed_feed = main.get_virtual_games(player, db)

        refreshed_round = refreshed_feed["active_round"]
        self.assertEqual(refreshed_round["id"], round_data["id"])
        self.assertEqual(
            {
                option["key"]: option["historical_odds_milli"]
                for option in refreshed_round["options"]
            },
            odds_before_refresh,
        )

    def test_accumulator_rejects_insufficient_wallet_balance_without_wager(self):
        with self.session_factory() as db:
            player = db.get(models.User, self.predictor_id)
            feed = main.get_virtual_games(player, db)
            round_data = feed["active_round"]
            with self.assertRaises(HTTPException) as result:
                main.place_virtual_accumulator(
                    main.VirtualAccumulatorSubmission(
                        stake_kobo=100,
                        request_key="insufficient-accumulator-001",
                        selections=[
                            main.VirtualAccumulatorSelectionSubmission(
                                round_id=round_data["id"],
                                outcome_key="player_1",
                            )
                        ],
                    ),
                    player,
                    db,
                )
            wager_count = db.scalar(
                select(func.count(models.VirtualAccumulator.id)).where(
                    models.VirtualAccumulator.user_id == self.predictor_id
                )
            )

        self.assertEqual(result.exception.status_code, 422)
        self.assertEqual(wager_count, 0)
        self.assertEqual(main._wallet_balance(db, self.predictor_id), 0)

    def test_demo_pick_settles_without_touching_wallet(self):
        with self.session_factory() as db:
            player = db.get(models.User, self.predictor_id)
            feed = main.get_virtual_games(player, db)
            round_data = feed["active_round"]
            virtual_round = db.get(models.VirtualRound, round_data["id"])
            main.place_virtual_bet(
                virtual_round.id,
                main.VirtualBetSubmission(
                    outcome_key=virtual_round.outcome_key,
                    stake_kobo=0,
                ),
                player,
                db,
            )
            virtual_round.closes_at = models.now() - timedelta(seconds=16)
            db.commit()
            settled_feed = main.get_virtual_games(player, db)
            bet = db.scalar(
                select(models.VirtualBet).where(
                    models.VirtualBet.round_id == virtual_round.id,
                    models.VirtualBet.user_id == self.predictor_id,
                )
            )
            demo_labels = {
                option["key"]: option["label"]
                for option in round_data["options"]
            }
            wallet_balance = main._wallet_balance(db, self.predictor_id)
            locked_balance = main._wallet_balance(db, self.predictor_id, "locked")
            ledger_count = db.scalar(
                select(func.count(models.LedgerEntry.id)).where(
                    models.LedgerEntry.user_id == self.predictor_id,
                )
            )

        self.assertEqual(bet.payout_kobo, 0)
        self.assertEqual(settled_feed["recent_bets"][0]["status"], "demo_correct")
        self.assertEqual(
            settled_feed["recent_bets"][0]["outcome"],
            demo_labels[bet.outcome_key],
        )
        self.assertEqual(
            settled_feed["recent_rounds"][0]["result"],
            demo_labels[virtual_round.outcome_key],
        )
        self.assertEqual(wallet_balance, 0)
        self.assertEqual(locked_balance, 0)
        self.assertEqual(ledger_count or 0, 0)

    def test_no_history_opens_demo_rounds_for_all_supported_games(self):
        with self.session_factory() as db:
            feed = main.get_virtual_games(db.get(models.User, self.predictor_id), db)

        self.assertEqual(
            len(feed["active_rounds"]),
            len(main.VIRTUAL_GAME_LABELS) * main.VIRTUAL_SET_COUNT,
        )
        self.assertEqual(
            {round_data["game_id"] for round_data in feed["active_rounds"]},
            set(main.VIRTUAL_GAME_LABELS),
        )
        self.assertTrue(all(round_data["is_demo"] for round_data in feed["active_rounds"]))
        for game_id in main.VIRTUAL_GAME_LABELS:
            game_rounds = [
                round_data for round_data in feed["active_rounds"]
                if round_data["game_id"] == game_id
            ]
            self.assertEqual(len(game_rounds), main.VIRTUAL_SET_COUNT)
            self.assertEqual(
                {round_data["slot_number"] for round_data in game_rounds},
                set(range(1, main.VIRTUAL_SET_COUNT + 1)),
            )
        chess_round = next(
            round_data for round_data in feed["active_rounds"]
            if round_data["game_id"] == "chess"
        )
        expected_names = main.VIRTUAL_PLAYER_NAME_SETS[
            (chess_round["id"] - 1) % len(main.VIRTUAL_PLAYER_NAME_SETS)
        ]
        self.assertEqual(
            [option["label"] for option in chess_round["options"]],
            [*expected_names[:2], "Draw / tie"],
        )
        self.assertFalse(chess_round["is_simulating"])
        self.assertTrue(all(
            main.MIN_VIRTUAL_ROUND_ODDS_MILLI
            <= option["historical_odds_milli"]
            <= main.MAX_VIRTUAL_ROUND_ODDS_MILLI
            and option["historical_odds_milli"] % main.VIRTUAL_ROUND_ODDS_STEP_MILLI == 0
            for option in chess_round["options"]
        ))
        self.assertEqual(
            (
                main._as_utc(chess_round["simulation_ends_at"])
                - main._as_utc(chess_round["closes_at"])
            ).total_seconds(),
            main.VIRTUAL_SIMULATION_SECONDS,
        )

    def test_virtual_round_bootstrap_uses_bounded_database_statements(self):
        statement_count = 0

        def count_statement(*statement_args: object):
            nonlocal statement_count
            if len(statement_args) > 2 and statement_args[2]:
                statement_count += 1

        with self.session_factory() as db:
            player = db.get(models.User, self.predictor_id)
            event.listen(self.engine, "before_cursor_execute", count_statement)
            try:
                feed = main.get_virtual_games(player, db)
                initial_statement_count = statement_count
                statement_count = 0
                refreshed_feed = main.get_virtual_games(player, db)
            finally:
                event.remove(self.engine, "before_cursor_execute", count_statement)

        self.assertEqual(
            len(feed["active_rounds"]),
            len(main.VIRTUAL_GAME_LABELS) * main.VIRTUAL_SET_COUNT,
        )
        self.assertEqual(len(refreshed_feed["active_rounds"]), len(feed["active_rounds"]))
        self.assertLess(initial_statement_count, 60)
        self.assertLess(statement_count, 30)

    def test_completed_history_reads_all_game_tables_in_two_statements(self):
        with self.session_factory() as db:
            self._seed_completed_chess(db, count=3)
            statement_count = 0

            def count_statement(*statement_args: object):
                nonlocal statement_count
                if len(statement_args) > 2 and statement_args[2]:
                    statement_count += 1

            event.listen(self.engine, "before_cursor_execute", count_statement)
            try:
                records = main._completed_historical_records(db)
            finally:
                event.remove(self.engine, "before_cursor_execute", count_statement)

        self.assertEqual(len(records), 3)
        self.assertTrue(all(record["game_id"] == "chess" for record in records))
        self.assertTrue(all(record["participant_count"] == 2 for record in records))
        self.assertEqual(statement_count, 2)

    def test_expired_virtual_rounds_settle_without_per_round_bet_queries(self):
        with self.session_factory() as db:
            player = db.get(models.User, self.predictor_id)
            main.get_virtual_games(player, db)
            expired_at = models.now() - timedelta(
                seconds=main.VIRTUAL_SIMULATION_SECONDS + 1
            )
            for virtual_round in db.scalars(
                select(models.VirtualRound).where(models.VirtualRound.status == "open")
            ).all():
                virtual_round.closes_at = expired_at
            db.commit()

            statement_count = 0

            def count_statement(*statement_args: object):
                nonlocal statement_count
                if len(statement_args) > 2 and statement_args[2]:
                    statement_count += 1

            event.listen(self.engine, "before_cursor_execute", count_statement)
            try:
                feed = main.get_virtual_games(player, db)
            finally:
                event.remove(self.engine, "before_cursor_execute", count_statement)

        self.assertEqual(
            len(feed["active_rounds"]),
            len(main.VIRTUAL_GAME_LABELS) * main.VIRTUAL_SET_COUNT,
        )
        self.assertLess(statement_count, 25)

    def test_round_locks_during_simulation_then_reveals_and_rotates_players(self):
        with self.session_factory() as db:
            player = db.get(models.User, self.predictor_id)
            feed = main.get_virtual_games(player, db)
            first_round = next(
                item for item in feed["active_rounds"] if item["game_id"] == "chess"
            )
            first_names = [option["label"] for option in first_round["options"]]
            virtual_round = db.get(models.VirtualRound, first_round["id"])
            virtual_round.closes_at = models.now() - timedelta(seconds=1)
            db.commit()

            simulating_feed = main.get_virtual_games(player, db)
            simulating_round = next(
                item for item in simulating_feed["active_rounds"]
                if item["game_id"] == "chess"
            )
            self.assertEqual(simulating_round["id"], first_round["id"])
            self.assertTrue(simulating_round["is_simulating"])
            self.assertEqual(virtual_round.status, "open")
            with self.assertRaises(HTTPException) as result:
                main.place_virtual_bet(
                    virtual_round.id,
                    main.VirtualBetSubmission(
                        outcome_key="player_1",
                        stake_kobo=0,
                    ),
                    player,
                    db,
                )
            self.assertEqual(result.exception.status_code, 409)

            virtual_round.closes_at = models.now() - timedelta(seconds=16)
            db.commit()
            revealed_feed = main.get_virtual_games(player, db)
            next_round = next(
                item for item in revealed_feed["active_rounds"]
                if item["game_id"] == "chess"
            )
            revealed_result = next(
                item for item in revealed_feed["recent_rounds"]
                if item["id"] == first_round["id"]
            )

        self.assertNotEqual(next_round["id"], first_round["id"])
        self.assertNotEqual(
            [option["label"] for option in next_round["options"]],
            first_names,
        )
        self.assertTrue(revealed_result["result"])

    def test_fifteen_sets_use_distinct_historical_matches_when_available(self):
        with self.session_factory() as db:
            self._seed_completed_chess(db, count=10)
            feed = main.get_virtual_games(
                db.get(models.User, self.predictor_id),
                db,
            )
            chess_rounds = [
                item for item in feed["active_rounds"] if item["game_id"] == "chess"
            ]
            real_round_ids = [
                round_data["id"] for round_data in chess_rounds
                if not round_data["is_demo"]
            ]
            real_source_ids = db.scalars(
                select(models.VirtualRound.source_game_id).where(
                    models.VirtualRound.id.in_(real_round_ids)
                )
            ).all()

        real_rounds = [round_data for round_data in chess_rounds if not round_data["is_demo"]]
        sample_rounds = [round_data for round_data in chess_rounds if round_data["is_demo"]]
        self.assertEqual(len(chess_rounds), main.VIRTUAL_SET_COUNT)
        self.assertEqual(len(real_rounds), 10)
        self.assertEqual(len(sample_rounds), 5)
        self.assertEqual(len(set(real_source_ids)), len(real_rounds))

    def test_all_fifteen_game_sets_are_revealed_and_retained(self):
        with self.session_factory() as db:
            player = db.get(models.User, self.predictor_id)
            feed = main.get_virtual_games(player, db)
            chess_rounds = [
                item for item in feed["active_rounds"] if item["game_id"] == "chess"
            ]
            for round_data in chess_rounds:
                virtual_round = db.get(models.VirtualRound, round_data["id"])
                virtual_round.closes_at = models.now() - timedelta(seconds=16)
            db.commit()

            revealed_feed = main.get_virtual_games(player, db)
            revealed_rounds = [
                item for item in revealed_feed["recent_rounds"]
                if item["game_id"] == "chess"
            ]
            retained_demos = db.scalar(
                select(func.count(models.VirtualRound.id)).where(
                    models.VirtualRound.is_demo.is_(True),
                    models.VirtualRound.game_id == "chess",
                    models.VirtualRound.status == "settled",
                )
            )

        self.assertEqual(len(revealed_rounds), main.VIRTUAL_SET_COUNT)
        self.assertEqual(
            {round_data["slot_number"] for round_data in revealed_rounds},
            set(range(1, main.VIRTUAL_SET_COUNT + 1)),
        )
        self.assertEqual(retained_demos, main.VIRTUAL_SET_COUNT)

    def test_public_catalogue_lists_games_and_actual_history_counts(self):
        with self.session_factory() as db:
            self._seed_completed_chess(db, count=3)
            catalogue = main.get_virtual_games_catalogue(db)["games"]

        self.assertEqual(len(catalogue), len(main.VIRTUAL_GAME_LABELS))
        chess = next(game for game in catalogue if game["game_id"] == "chess")
        self.assertEqual(chess["completed_matches"], 3)
        self.assertEqual(chess["eligible_player_counts"], [])
        self.assertTrue(chess["demo_only"])
        self.assertTrue(all("outcome" not in game for game in catalogue))

    def test_paystack_deposit_initialization_uses_server_config_and_ngn(self):
        body = main.WalletDepositRequest(
            amount_kobo=25000,
            request_key="funding-request-123456",
            email="player@example.com",
        )
        reference = f"ausplay-deposit-{body.request_key}"
        with self.session_factory() as db, patch.dict(
            os.environ,
            {
                "PAYSTACK_SECRET_KEY": "test-paystack-secret",
                "FRONTEND_URL": "https://ausplay.example",
            },
        ), patch(
            "app.main._paystack_request",
            return_value={
                "reference": reference,
                "authorization_url": "https://checkout.paystack.com/test",
            },
        ) as paystack_request:
            result = main.initialize_wallet_deposit(
                body,
                db.get(models.User, self.predictor_id),
                db,
            )
            deposit = db.scalar(
                select(models.WalletDeposit).where(
                    models.WalletDeposit.reference == reference,
                )
            )

        payload = paystack_request.call_args.args[2]
        self.assertEqual(result["authorization_url"], "https://checkout.paystack.com/test")
        self.assertEqual(deposit.status, "pending")
        self.assertEqual(payload["amount"], body.amount_kobo)
        self.assertEqual(payload["currency"], "NGN")
        self.assertEqual(payload["callback_url"], (
            f"https://ausplay.example/?payment=wallet&reference={reference}#predictions"
        ))

    def test_paystack_deposit_verification_credits_once_and_checks_amount(self):
        reference = "ausplay-deposit-verify-request"
        with self.session_factory() as db:
            db.add(models.WalletDeposit(
                user_id=self.predictor_id,
                amount_kobo=20000,
                reference=reference,
                status="pending",
            ))
            db.commit()
            player = db.get(models.User, self.predictor_id)
            mismatch = {"reference": reference, "status": "success", "amount": 19999, "currency": "NGN"}
            with patch("app.main._paystack_request", return_value=mismatch):
                with self.assertRaises(HTTPException) as result:
                    main.verify_wallet_deposit(reference, player, db)
            self.assertEqual(result.exception.status_code, 409)
            self.assertEqual(main._wallet_balance(db, self.predictor_id), 0)

            valid = {"reference": reference, "status": "success", "amount": 20000, "currency": "NGN"}
            with patch("app.main._paystack_request", return_value=valid) as paystack_request:
                first = main.verify_wallet_deposit(reference, player, db)
                second = main.verify_wallet_deposit(reference, player, db)
            credit_count = db.scalar(
                select(func.count(models.LedgerEntry.id)).where(
                    models.LedgerEntry.ref == f"deposit:{reference}:credit",
                )
            )
            balance = main._wallet_balance(db, self.predictor_id)

        self.assertEqual(first["status"], "success")
        self.assertEqual(second["status"], "success")
        self.assertEqual(paystack_request.call_count, 1)
        self.assertEqual(credit_count, 1)
        self.assertEqual(balance, 20000)

    def test_signed_paystack_deposit_webhook_is_idempotent(self):
        reference = "ausplay-deposit-webhook-request"
        secret = "test-paystack-secret"
        with self.session_factory() as db:
            db.add(models.WalletDeposit(
                user_id=self.predictor_id,
                amount_kobo=15000,
                reference=reference,
                status="pending",
            ))
            db.commit()
            payload = json.dumps({
                "event": "charge.success",
                "data": {
                    "reference": reference,
                    "status": "success",
                    "amount": 15000,
                    "currency": "NGN",
                },
            }).encode()
            signature = hmac.new(secret.encode(), payload, hashlib.sha512).hexdigest()

            async def receive():
                return {"type": "http.request", "body": payload, "more_body": False}

            request = Request(
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/payments/paystack/webhook",
                    "headers": [(b"x-paystack-signature", signature.encode())],
                },
                receive,
            )
            with patch.dict(os.environ, {"PAYSTACK_SECRET_KEY": secret}):
                asyncio.run(main.paystack_webhook(request, db))
                asyncio.run(main.paystack_webhook(request, db))
            balance = main._wallet_balance(db, self.predictor_id)
            credit_count = db.scalar(
                select(func.count(models.LedgerEntry.id)).where(
                    models.LedgerEntry.ref == f"deposit:{reference}:credit",
                )
            )

        self.assertEqual(balance, 15000)
        self.assertEqual(credit_count, 1)

    def test_requires_ten_completed_matches_for_real_money_round(self):
        with self.session_factory() as db:
            self._seed_completed_chess(db, count=9)
            round_data = self._open_round(db)

        self.assertTrue(round_data["is_demo"])
        self.assertEqual(round_data["sample_size"], 0)

    def test_real_history_replaces_demos_and_recycles_without_creating_more(self):
        with self.session_factory() as db:
            demo_round = self._open_round(db)
            self.assertTrue(demo_round["is_demo"])
            self._seed_completed_chess(db, count=10)

            demo_model = db.get(models.VirtualRound, demo_round["id"])
            demo_model.closes_at = models.now() - timedelta(seconds=16)
            db.commit()
            round_data = self._open_round(db)
            self.assertFalse(round_data["is_demo"])
            for _ in range(11):
                current = db.get(models.VirtualRound, round_data["id"])
                current.closes_at = models.now() - timedelta(seconds=16)
                db.commit()
                round_data = self._open_round(db)
                self.assertFalse(round_data["is_demo"])

            chess_demo_count = db.scalar(
                select(func.count(models.VirtualRound.id)).where(
                    models.VirtualRound.is_demo.is_(True),
                    models.VirtualRound.game_id == "chess",
                )
            )
            other_demo_count = db.scalar(
                select(func.count(models.VirtualRound.id)).where(
                    models.VirtualRound.is_demo.is_(True),
                    models.VirtualRound.game_id != "chess",
                )
            )
            real_rounds = db.scalars(
                select(models.VirtualRound).where(models.VirtualRound.is_demo.is_(False))
            ).all()

        self.assertEqual(chess_demo_count or 0, main.VIRTUAL_SET_COUNT)
        self.assertEqual(other_demo_count, (len(main.VIRTUAL_GAME_LABELS) - 1) * main.VIRTUAL_SET_COUNT)
        self.assertGreater(len(real_rounds), 10)

    def test_pooled_prediction_pays_winner_and_records_ten_percent_commission_once(self):
        with self.session_factory() as db:
            self._fund(db, self.predictor_id, 50000)
            self._fund(db, self.player_b_id, 50000)
            self._seed_completed_chess(db, count=10)
            round_data = self._open_round(db)
            self.assertFalse(round_data["is_demo"])
            self.assertEqual(round_data["sample_size"], 9)

            main.place_virtual_bet(
                round_data["id"],
                main.VirtualBetSubmission(outcome_key="player_1", stake_kobo=10000),
                db.get(models.User, self.predictor_id),
                db,
            )
            main.place_virtual_bet(
                round_data["id"],
                main.VirtualBetSubmission(outcome_key="player_2", stake_kobo=20000),
                db.get(models.User, self.player_b_id),
                db,
            )
            virtual_round = db.get(models.VirtualRound, round_data["id"])
            virtual_round.closes_at = models.now() - timedelta(seconds=16)
            db.commit()

            feed = main.get_virtual_games(db.get(models.User, self.predictor_id), db)
            bet = db.scalar(
                select(models.VirtualBet).where(
                    models.VirtualBet.round_id == round_data["id"],
                    models.VirtualBet.user_id == self.predictor_id,
                )
            )
            locked_balance = main._wallet_balance(db, self.predictor_id, "locked")
            winner_balance = main._wallet_balance(db, self.predictor_id)
            loser_balance = main._wallet_balance(db, self.player_b_id)

            main._settle_virtual_round(db, virtual_round)
            db.commit()
            winner_balance_after_repeat = main._wallet_balance(db, self.predictor_id)
            commission_kobo = virtual_round.commission_kobo
            payout_kobo = bet.payout_kobo

        self.assertEqual(commission_kobo, 2000)
        self.assertEqual(payout_kobo, 28000)
        self.assertEqual(locked_balance, 0)
        self.assertEqual(winner_balance, 68000)
        self.assertEqual(loser_balance, 30000)
        self.assertEqual(winner_balance_after_repeat, winner_balance)
        self.assertEqual(feed["recent_bets"][0]["status"], "won")

    def test_no_winning_pool_refunds_stakes_without_commission(self):
        with self.session_factory() as db:
            self._fund(db, self.predictor_id, 50000)
            self._seed_completed_chess(db)
            round_data = self._open_round(db)
            main.place_virtual_bet(
                round_data["id"],
                main.VirtualBetSubmission(outcome_key="player_2", stake_kobo=10000),
                db.get(models.User, self.predictor_id),
                db,
            )
            virtual_round = db.get(models.VirtualRound, round_data["id"])
            virtual_round.closes_at = models.now() - timedelta(seconds=16)
            db.commit()
            main.get_virtual_games(db.get(models.User, self.predictor_id), db)
            balance = main._wallet_balance(db, self.predictor_id)

        self.assertEqual(virtual_round.commission_kobo, 0)
        self.assertEqual(balance, 50000)

    def test_replacing_prediction_releases_old_stake_and_locks_new_stake(self):
        with self.session_factory() as db:
            self._fund(db, self.predictor_id, 50000)
            self._seed_completed_chess(db)
            round_data = self._open_round(db)
            player = db.get(models.User, self.predictor_id)
            main.place_virtual_bet(
                round_data["id"],
                main.VirtualBetSubmission(outcome_key="player_1", stake_kobo=30000),
                player,
                db,
            )
            main.place_virtual_bet(
                round_data["id"],
                main.VirtualBetSubmission(outcome_key="player_2", stake_kobo=20000),
                player,
                db,
            )
            available = main._wallet_balance(db, self.predictor_id)
            locked = main._wallet_balance(db, self.predictor_id, "locked")

        self.assertEqual(available, 30000)
        self.assertEqual(locked, 20000)

    def test_room_stake_escrow_and_settlement_apply_commission(self):
        with self.session_factory() as db:
            self._fund(db, self.player_a_id, 50000)
            self._fund(db, self.player_b_id, 50000)
            room = models.PracticeRoom(
                game_id="chess",
                name="Staked practice",
                host_user_id=self.player_a_id,
                max_players=2,
                stake_kobo=10000,
            )
            db.add(room)
            db.flush()
            db.add_all([
                models.PracticeRoomSeat(room_id=room.id, user_id=self.player_a_id, seat_number=1),
                models.PracticeRoomSeat(room_id=room.id, user_id=self.player_b_id, seat_number=2),
            ])
            db.flush()
            main._escrow_practice_room_stakes(db, room)
            db.commit()
            main._settle_practice_match(
                db,
                room.id,
                {"status": "finished", "winner_user_id": self.player_a_id},
            )
            db.commit()
            settlement = db.scalar(
                select(models.PracticeMatchRoundSettlement).where(
                    models.PracticeMatchRoundSettlement.room_id == room.id,
                    models.PracticeMatchRoundSettlement.round_number == 1,
                )
            )
            winner_balance = main._wallet_balance(db, self.player_a_id)
            loser_balance = main._wallet_balance(db, self.player_b_id)
            locked = main._wallet_balance(db, self.player_a_id, "locked")

        self.assertEqual(settlement.total_pot_kobo, 20000)
        self.assertEqual(settlement.commission_kobo, 1000)
        self.assertEqual(winner_balance, 59000)
        self.assertEqual(loser_balance, 40000)
        self.assertEqual(locked, 0)

    def test_admin_topup_is_audited_and_uses_kobo(self):
        with self.session_factory() as db:
            result = main.admin_wallet_topup(
                main.AdminWalletTopUpRequest(
                    username="virtual_predictor",
                    amount_kobo=12500,
                    reference="verified-fund-123",
                    reason="Verified cash transfer receipt",
                ),
                db.get(models.User, self.admin_id),
                db,
            )
            entries = db.scalars(
                select(models.LedgerEntry).where(
                    models.LedgerEntry.user_id == self.predictor_id
                )
            ).all()

        self.assertEqual(result["available_kobo"], 12500)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].amount, 12500)

    def test_paystack_withdrawal_otp_and_reversal_webhook_are_idempotent(self):
        with self.session_factory() as db:
            self._fund(db, self.predictor_id, 50000)
            with patch(
                "app.main._paystack_request",
                side_effect=[
                    {"recipient_code": "RCP_test"},
                    {"status": "otp", "transfer_code": "TRF_test"},
                ],
            ):
                withdrawal = main.request_wallet_withdrawal(
                    main.WalletWithdrawalRequest(
                        amount_kobo=10000,
                        request_key="1234567890abcdef",
                        account_name="Virtual Player",
                        account_number="0123456789",
                        bank_code="001",
                    ),
                    db.get(models.User, self.predictor_id),
                    db,
                )
            row = db.scalar(
                select(models.WalletWithdrawal).where(
                    models.WalletWithdrawal.reference == withdrawal["reference"]
                )
            )
            self.assertEqual(main._wallet_balance(db, self.predictor_id), 40000)
            self.assertEqual(main._wallet_balance(db, self.predictor_id, "locked"), 10000)
            with patch(
                "app.main._paystack_request",
                return_value={"status": "success"},
            ):
                main.finalize_paystack_withdrawal(
                    row.id,
                    main.PaystackTransferOTP(otp="123456"),
                    db.get(models.User, self.admin_id),
                    db,
                )
            self.assertEqual(row.status, "success")

            payload = json.dumps({
                "event": "transfer.reversed",
                "data": {"reference": row.reference},
            }).encode()
            secret = "test-paystack-secret"
            signature = hmac.new(secret.encode(), payload, hashlib.sha512).hexdigest()

            async def receive():
                return {"type": "http.request", "body": payload, "more_body": False}

            request = Request(
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/payments/paystack/webhook",
                    "headers": [(b"x-paystack-signature", signature.encode())],
                },
                receive,
            )
            with patch.dict(os.environ, {"PAYSTACK_SECRET_KEY": secret}):
                asyncio.run(main.paystack_webhook(request, db))
                asyncio.run(main.paystack_webhook(request, db))
            balance_after_reversals = main._wallet_balance(db, self.predictor_id)
            withdrawal_status = row.status

        self.assertEqual(withdrawal_status, "reversed")
        self.assertEqual(balance_after_reversals, 50000)


if __name__ == "__main__":
    unittest.main()
