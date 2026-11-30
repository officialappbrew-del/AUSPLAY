import argparse
import os
import re

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models
from .db import SessionLocal, engine

TARGET_USERNAMES = ("ekenehanson1212", "timothy")
TOPUP_AMOUNT_KOBO = 100_000_000
TEST_TOPUP_REASON = "TEST ONLY; no real payment received."


def validate_test_environment(
    environment: str | None,
    dialect: str,
    host: str | None,
    *,
    allow_remote_staging: bool = False,
    expected_remote_host: str | None = None,
) -> None:
    normalized_environment = (environment or "").strip().lower()
    if normalized_environment not in {"development", "test", "staging"}:
        raise ValueError(
            "Test credits require AUSPLAY_ENV=test, development, or staging."
        )
    local_postgres_hosts = {"localhost", "127.0.0.1", "::1"}
    normalized_host = (host or "").strip().lower().rstrip(".")
    if dialect == "sqlite":
        return
    if dialect != "postgresql":
        raise ValueError("Test credits require SQLite or PostgreSQL.")
    if normalized_host in local_postgres_hosts:
        return
    expected_host = (expected_remote_host or "").strip().lower().rstrip(".")
    if (
        normalized_environment == "staging"
        and allow_remote_staging
        and expected_host
        and normalized_host == expected_host
    ):
        return
    raise ValueError(
        "Remote test credits require AUSPLAY_ENV=staging, "
        "--allow-remote-staging-test-credits, and "
        "AUSPLAY_TEST_DATABASE_HOST matching the DATABASE_URL host."
    )


def build_test_references(run_id: str) -> dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,36}", run_id):
        raise ValueError("Test run IDs may contain 1-36 letters, numbers, _ or -.")
    return {
        "ekenehanson1212": f"test-{run_id}-ekene",
        "timothy": f"test-{run_id}-timothy",
    }


def credit_verified_wallets(
    db: Session,
    admin_username: str,
    references: dict[str, str],
    reason: str,
    *,
    apply: bool,
) -> list[dict[str, int | str]]:
    if set(references) != set(TARGET_USERNAMES):
        raise ValueError("Provide one payment reference for each target username.")

    normalized_references = {
        username: references[username].strip()
        for username in TARGET_USERNAMES
    }
    if any(
        len(reference) < 6 or len(reference) > 58
        for reference in normalized_references.values()
    ):
        raise ValueError("Each payment reference must be 6-58 characters.")
    if len(set(normalized_references.values())) != len(TARGET_USERNAMES):
        raise ValueError("Each user must have a different payment reference.")

    normalized_reason = reason.strip()
    if len(normalized_reason) < 10 or len(normalized_reason) > 240:
        raise ValueError("The audit reason must be 10-240 characters.")

    admin = db.scalar(
        select(models.User).where(
            models.User.username == admin_username.strip().lower()
        )
    )
    if admin is None or admin.role != "admin":
        raise ValueError("The specified account must be an existing administrator.")

    targets = {
        user.username: user
        for user in db.scalars(
            select(models.User)
            .where(models.User.username.in_(TARGET_USERNAMES))
            .with_for_update()
        )
    }
    missing = set(TARGET_USERNAMES) - set(targets)
    if missing:
        raise ValueError(f"Player account not found: {', '.join(sorted(missing))}")

    used_references = set(
        db.scalars(
            select(models.AdminWalletTopUp.reference).where(
                models.AdminWalletTopUp.reference.in_(
                    normalized_references.values()
                )
            )
        )
    )
    if used_references:
        raise ValueError(
            "Funding reference already used: "
            + ", ".join(sorted(used_references))
        )

    deposit_references = set(
        db.scalars(
            select(models.WalletDeposit.reference).where(
                models.WalletDeposit.reference.in_(
                    normalized_references.values()
                )
            )
        )
    )
    if deposit_references:
        raise ValueError(
            "Reference already exists as a Paystack wallet deposit; "
            "check its status instead of manually topping it up: "
            + ", ".join(sorted(deposit_references))
        )

    results = []
    for username in TARGET_USERNAMES:
        target = targets[username]
        available_before = db.scalar(
            select(func.coalesce(func.sum(models.LedgerEntry.amount), 0)).where(
                models.LedgerEntry.user_id == target.id,
                models.LedgerEntry.account == "available",
            )
        )
        results.append({
            "username": username,
            "reference": normalized_references[username],
            "available_before_kobo": int(available_before or 0),
            "available_after_kobo": int(available_before or 0) + TOPUP_AMOUNT_KOBO,
            "amount_kobo": TOPUP_AMOUNT_KOBO,
        })

    if apply:
        for result in results:
            db.add(
                models.AdminWalletTopUp(
                    user_id=targets[result["username"]].id,
                    admin_user_id=admin.id,
                    amount_kobo=TOPUP_AMOUNT_KOBO,
                    reference=result["reference"],
                    reason=normalized_reason,
                )
            )
            db.add(
                models.LedgerEntry(
                    user_id=targets[result["username"]].id,
                    account="available",
                    amount=TOPUP_AMOUNT_KOBO,
                    ref=f"topup:{result['reference']}",
                )
            )
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise ValueError(
                "A funding reference conflicted with another top-up; no credits were recorded."
            ) from exc

    return results


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Record two verified NGN 1,000,000 wallet top-ups. "
            "Dry-run is the default; use --apply only after verifying both payments. "
            "Local test credits require --test-mode."
        )
    )
    parser.add_argument("--admin", required=True, help="Existing administrator username")
    parser.add_argument("--reference-ekenehanson1212")
    parser.add_argument("--reference-timothy")
    parser.add_argument("--reason", help="Audit reason for both top-ups")
    parser.add_argument("--test-mode", action="store_true")
    parser.add_argument("--test-run-id")
    parser.add_argument(
        "--allow-remote-staging-test-credits",
        action="store_true",
        help="Explicitly allow test credits to the configured remote staging host",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit the audited wallet credits; omitted means dry-run only",
    )
    args = parser.parse_args()

    if args.test_mode:
        if (
            args.reference_ekenehanson1212 is not None
            or args.reference_timothy is not None
            or args.reason is not None
        ):
            parser.error("Do not supply payment references or a reason with --test-mode.")
        if args.test_run_id is None:
            parser.error("--test-mode requires --test-run-id.")
        try:
            validate_test_environment(
                os.getenv("AUSPLAY_ENV"),
                engine.dialect.name,
                engine.url.host,
                allow_remote_staging=args.allow_remote_staging_test_credits,
                expected_remote_host=os.getenv("AUSPLAY_TEST_DATABASE_HOST"),
            )
            references = build_test_references(args.test_run_id)
        except ValueError as exc:
            parser.error(str(exc))
        reason = TEST_TOPUP_REASON
    else:
        if args.test_run_id is not None or args.allow_remote_staging_test_credits:
            parser.error(
                "--test-run-id and --allow-remote-staging-test-credits "
                "can only be used with --test-mode."
            )
        if (
            args.reference_ekenehanson1212 is None
            or args.reference_timothy is None
            or args.reason is None
        ):
            parser.error(
                "Provide both payment references and --reason, or use --test-mode "
                "with an isolated local SQLite database."
            )
        references = {
            "ekenehanson1212": args.reference_ekenehanson1212,
            "timothy": args.reference_timothy,
        }
        reason = args.reason

    try:
        with SessionLocal() as db:
            results = credit_verified_wallets(
                db,
                args.admin,
                references,
                reason,
                apply=args.apply,
            )
    except ValueError as exc:
        parser.error(str(exc))

    if args.test_mode:
        mode = "TEST CREDIT APPLIED" if args.apply else "TEST DRY RUN"
    else:
        mode = "APPLIED" if args.apply else "DRY RUN"
    for result in results:
        print(
            f"{mode}: {result['username']} NGN 1,000,000.00; "
            f"available before {result['available_before_kobo'] / 100:,.2f}; "
            f"after {result['available_after_kobo'] / 100:,.2f}; "
            f"reference {result['reference']}"
        )
    if not args.apply:
        print("No changes were committed. Add --apply to record the top-ups.")


if __name__ == "__main__":
    main()
