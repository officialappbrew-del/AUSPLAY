import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.db import Base
from app.fund_verified_wallets import (
    build_test_references,
    credit_verified_wallets,
    validate_test_environment,
)


class VerifiedWalletFundingScriptTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine, autoflush=False)
        with self.session_factory() as db:
            db.add_all([
                models.User(
                    username="ekenehanson1212",
                    password_hash="unused",
                ),
                models.User(username="timothy", password_hash="unused"),
                models.User(
                    username="funding_admin",
                    password_hash="unused",
                    role="admin",
                ),
            ])
            db.commit()
            self.admin_id = db.scalar(
                select(models.User.id).where(
                    models.User.username == "funding_admin"
                )
            )

    def tearDown(self):
        self.engine.dispose()

    def test_dry_run_does_not_change_wallets_and_apply_is_audited(self):
        references = {
            "ekenehanson1212": "verified-ekene-01",
            "timothy": "verified-timothy-01",
        }
        with self.session_factory() as db:
            preview = credit_verified_wallets(
                db,
                "funding_admin",
                references,
                "Verified transfer receipts",
                apply=False,
            )
            self.assertEqual(len(preview), 2)
            self.assertFalse(db.scalars(select(models.LedgerEntry)).all())
            self.assertFalse(db.scalars(select(models.AdminWalletTopUp)).all())

            applied = credit_verified_wallets(
                db,
                "funding_admin",
                references,
                "Verified transfer receipts",
                apply=True,
            )
            entries = db.scalars(select(models.LedgerEntry)).all()
            topups = db.scalars(select(models.AdminWalletTopUp)).all()

        self.assertEqual(
            [result["available_after_kobo"] for result in applied],
            [100_000_000, 100_000_000],
        )
        self.assertEqual(len(entries), 2)
        self.assertEqual(len(topups), 2)
        self.assertEqual(
            {topup.admin_user_id for topup in topups},
            {self.admin_id},
        )

    def test_reused_reference_is_rejected_without_duplicate_credit(self):
        references = {
            "ekenehanson1212": "verified-ekene-02",
            "timothy": "verified-timothy-02",
        }
        with self.session_factory() as db:
            credit_verified_wallets(
                db,
                "funding_admin",
                references,
                "Verified transfer receipts",
                apply=True,
            )
            with self.assertRaisesRegex(ValueError, "already used"):
                credit_verified_wallets(
                    db,
                    "funding_admin",
                    references,
                    "Verified transfer receipts",
                    apply=True,
                )
            self.assertEqual(len(db.scalars(select(models.LedgerEntry)).all()), 2)

    def test_paystack_deposit_reference_is_not_manually_credited(self):
        references = {
            "ekenehanson1212": "verified-ekene-03",
            "timothy": "verified-timothy-03",
        }
        with self.session_factory() as db:
            target_id = db.scalar(
                select(models.User.id).where(
                    models.User.username == "ekenehanson1212"
                )
            )
            db.add(
                models.WalletDeposit(
                    user_id=target_id,
                    amount_kobo=100_000_000,
                    reference=references["ekenehanson1212"],
                    status="success",
                )
            )
            db.commit()

            with self.assertRaisesRegex(ValueError, "Paystack wallet deposit"):
                credit_verified_wallets(
                    db,
                    "funding_admin",
                    references,
                    "Verified transfer receipts",
                    apply=True,
                )
            self.assertFalse(db.scalars(select(models.LedgerEntry)).all())
            self.assertFalse(db.scalars(select(models.AdminWalletTopUp)).all())

    def test_test_mode_allows_local_databases_and_rejects_remote_hosts(self):
        validate_test_environment("test", "sqlite", None)
        validate_test_environment("test", "postgresql", "localhost")
        validate_test_environment("development", "postgresql", "127.0.0.1")
        validate_test_environment(
            "staging",
            "postgresql",
            "staging.example.com",
            allow_remote_staging=True,
            expected_remote_host="staging.example.com",
        )
        references = build_test_references("wallet-test-01")
        self.assertTrue(
            all(
                reference.startswith("test-wallet-test-01-")
                for reference in references.values()
            )
        )
        with self.assertRaisesRegex(ValueError, "AUSPLAY_ENV"):
            validate_test_environment("production", "sqlite", None)
        with self.assertRaisesRegex(ValueError, "Remote test credits"):
            validate_test_environment("test", "postgresql", "db.example.com")
        with self.assertRaisesRegex(ValueError, "Remote test credits"):
            validate_test_environment(
                "staging",
                "postgresql",
                "staging.example.com",
                allow_remote_staging=True,
                expected_remote_host="production.example.com",
            )


if __name__ == "__main__":
    unittest.main()
