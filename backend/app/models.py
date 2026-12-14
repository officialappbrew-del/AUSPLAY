from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def now():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    display_name: Mapped[str | None] = mapped_column(String(40), nullable=True)
    email: Mapped[str | None] = mapped_column(String(254), unique=True, index=True, nullable=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auth_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="player")  # player | host | admin
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AccountToken(Base):
    __tablename__ = "account_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(24), index=True)
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LedgerEntry(Base):
    """Append-only. Amounts are integer kobo. Balance = sum of entries per account."""
    __tablename__ = "ledger_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    account: Mapped[str] = mapped_column(String(24), default="available")  # available | locked
    amount: Mapped[int] = mapped_column(Integer)
    ref: Mapped[str] = mapped_column(String(64))  # e.g. deposit:123, match:45
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PracticeRoom(Base):
    __tablename__ = "practice_rooms"
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[str] = mapped_column(String(24), index=True)
    name: Mapped[str] = mapped_column(String(40))
    host_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    max_players: Mapped[int] = mapped_column(Integer)
    is_public: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    stake_kobo: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    game_round: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    game_restart: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    whot_rules: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PracticeRoomSeat(Base):
    __tablename__ = "practice_room_seats"
    __table_args__ = (
        Index(
            "uq_practice_room_active_seat_number",
            "room_id",
            "seat_number",
            unique=True,
            postgresql_where=text("left_at IS NULL"),
            sqlite_where=text("left_at IS NULL"),
        ),
        Index(
            "uq_practice_room_active_user",
            "room_id",
            "user_id",
            unique=True,
            postgresql_where=text("left_at IS NULL"),
            sqlite_where=text("left_at IS NULL"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    seat_number: Mapped[int] = mapped_column(Integer)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    left_round: Mapped[int | None] = mapped_column(Integer, nullable=True)


class PracticeRoomInvitation(Base):
    __tablename__ = "practice_room_invitations"
    __table_args__ = (UniqueConstraint("room_id", "invited_user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), index=True)
    invited_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    invited_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(
        String(16), default="pending", server_default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    responded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class RoomPredictionConsent(Base):
    __tablename__ = "room_prediction_consents"
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MatchPrediction(Base):
    __tablename__ = "match_predictions"
    __table_args__ = (
        UniqueConstraint("room_id", "user_id"),
        CheckConstraint(
            "(predicts_draw AND predicted_winner_user_id IS NULL) OR "
            "(NOT predicts_draw AND predicted_winner_user_id IS NOT NULL)",
            name="ck_match_predictions_outcome",
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    predicted_winner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    predicts_draw: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AdminWalletTopUp(Base):
    __tablename__ = "admin_wallet_topups"
    __table_args__ = (
        CheckConstraint("amount_kobo > 0", name="ck_admin_wallet_topup_amount"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    admin_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    amount_kobo: Mapped[int] = mapped_column(Integer)
    reference: Mapped[str] = mapped_column(String(80), unique=True)
    reason: Mapped[str] = mapped_column(String(240))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AdminUserAction(Base):
    __tablename__ = "admin_user_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    admin_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    target_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(String(24))
    changed_fields: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WalletWithdrawal(Base):
    __tablename__ = "wallet_withdrawals"
    __table_args__ = (
        CheckConstraint("amount_kobo > 0", name="ck_wallet_withdrawal_amount"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    amount_kobo: Mapped[int] = mapped_column(Integer)
    bank_code: Mapped[str] = mapped_column(String(16))
    recipient_code: Mapped[str] = mapped_column(String(80))
    reference: Mapped[str] = mapped_column(String(80), unique=True)
    transfer_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="processing", index=True)
    status_detail: Mapped[str | None] = mapped_column(String(240), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WalletDeposit(Base):
    __tablename__ = "wallet_deposits"
    __table_args__ = (
        CheckConstraint("amount_kobo > 0", name="ck_wallet_deposit_amount"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    amount_kobo: Mapped[int] = mapped_column(Integer)
    reference: Mapped[str] = mapped_column(String(80), unique=True)
    authorization_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    status_detail: Mapped[str | None] = mapped_column(String(240), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PracticeMatchSettlement(Base):
    __tablename__ = "practice_match_settlements"
    room_id: Mapped[int] = mapped_column(
        ForeignKey("practice_rooms.id"), primary_key=True
    )
    total_pot_kobo: Mapped[int] = mapped_column(Integer)
    commission_kobo: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    status: Mapped[str] = mapped_column(
        String(16), default="settled", server_default="settled"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PracticeMatchRoundSettlement(Base):
    __tablename__ = "practice_match_round_settlements"
    __table_args__ = (UniqueConstraint("room_id", "round_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), index=True)
    round_number: Mapped[int] = mapped_column(Integer)
    total_pot_kobo: Mapped[int] = mapped_column(Integer)
    commission_kobo: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    status: Mapped[str] = mapped_column(
        String(16), default="settled", server_default="settled"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class VirtualRound(Base):
    __tablename__ = "virtual_rounds"
    __table_args__ = (
        CheckConstraint("participant_count >= 2", name="ck_virtual_round_participant_count"),
        Index(
            "uq_virtual_rounds_single_open",
            "game_id",
            "participant_count",
            "slot_number",
            unique=True,
            postgresql_where=text("status = 'open'"),
            sqlite_where=text("status = 'open'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[str] = mapped_column(String(24), index=True)
    source_game_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_room_id: Mapped[int | None] = mapped_column(
        ForeignKey("practice_rooms.id"), nullable=True
    )
    participant_count: Mapped[int] = mapped_column(Integer)
    slot_number: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    outcome_key: Mapped[str] = mapped_column(String(16))
    odds: Mapped[dict[str, int]] = mapped_column(JSON)
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    commission_kobo: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    closes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VirtualBet(Base):
    __tablename__ = "virtual_bets"
    __table_args__ = (
        UniqueConstraint("round_id", "user_id"),
        CheckConstraint("stake_kobo >= 0", name="ck_virtual_bet_stake"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("virtual_rounds.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    outcome_key: Mapped[str] = mapped_column(String(16))
    stake_kobo: Mapped[int] = mapped_column(Integer)
    payout_kobo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class VirtualAccumulator(Base):
    __tablename__ = "virtual_accumulators"
    __table_args__ = (
        UniqueConstraint("user_id", "request_key"),
        CheckConstraint("stake_kobo >= 100", name="ck_virtual_accumulator_stake"),
        CheckConstraint(
            "combined_odds_milli > 0",
            name="ck_virtual_accumulator_odds",
        ),
        CheckConstraint(
            "potential_payout_kobo >= 0",
            name="ck_virtual_accumulator_potential_payout",
        ),
        CheckConstraint(
            "payout_kobo IS NULL OR payout_kobo >= 0",
            name="ck_virtual_accumulator_payout",
        ),
        Index(
            "ix_virtual_accumulators_user_created",
            "user_id",
            "created_at",
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    request_key: Mapped[str] = mapped_column(String(48))
    stake_kobo: Mapped[int] = mapped_column(Integer)
    combined_odds_milli: Mapped[int] = mapped_column(BigInteger)
    potential_payout_kobo: Mapped[int] = mapped_column(Integer)
    payout_kobo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VirtualAccumulatorSelection(Base):
    __tablename__ = "virtual_accumulator_selections"
    __table_args__ = (
        UniqueConstraint(
            "accumulator_id",
            "round_id",
            name="uq_virtual_accumulator_selection_round",
        ),
        CheckConstraint("odds_milli > 0", name="ck_virtual_accumulator_selection_odds"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    accumulator_id: Mapped[int] = mapped_column(
        ForeignKey("virtual_accumulators.id", ondelete="CASCADE"),
        index=True,
    )
    round_id: Mapped[int] = mapped_column(ForeignKey("virtual_rounds.id"), index=True)
    outcome_key: Mapped[str] = mapped_column(String(16))
    odds_milli: Mapped[int] = mapped_column(Integer)


class PracticeRoomMessage(Base):
    __tablename__ = "practice_room_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    content: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SoloDraughtsProgress(Base):
    __tablename__ = "solo_draughts_progress"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    highest_level: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SoloGameProgress(Base):
    __tablename__ = "solo_game_progress"
    __table_args__ = (UniqueConstraint("user_id", "game_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    game_id: Mapped[str] = mapped_column(String(24), index=True)
    highest_level: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SoloGameSession(Base):
    __tablename__ = "solo_game_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    game_id: Mapped[str] = mapped_column(String(24), index=True)
    level: Mapped[int] = mapped_column(Integer)
    difficulty: Mapped[str] = mapped_column(
        String(16), default="medium", server_default="medium"
    )
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class GuestSoloGameSession(Base):
    __tablename__ = "guest_solo_game_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    access_token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    game_id: Mapped[str] = mapped_column(String(24), index=True)
    level: Mapped[int] = mapped_column(Integer)
    difficulty: Mapped[str] = mapped_column(String(16))
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SiteVisitor(Base):
    __tablename__ = "site_visitors"
    visitor_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_visit_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_visit_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    page_views: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class SiteGamePresence(Base):
    __tablename__ = "site_game_presence"
    presence_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    visitor_hash: Mapped[str] = mapped_column(String(64), index=True)
    game_id: Mapped[str] = mapped_column(String(24))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class HostApplication(Base):
    __tablename__ = "host_applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    motivation: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    reviewed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RuleProposal(Base):
    __tablename__ = "rule_proposals"
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[str] = mapped_column(String(24), index=True)
    title: Mapped[str] = mapped_column(String(80))
    content: Mapped[str] = mapped_column(Text)
    created_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    reviewed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PublishedRulebook(Base):
    __tablename__ = "published_rulebooks"
    game_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    title: Mapped[str] = mapped_column(String(80))
    content: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ModerationReport(Base):
    __tablename__ = "moderation_reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    reporter_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    room_id: Mapped[int | None] = mapped_column(ForeignKey("practice_rooms.id"), nullable=True)
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    category: Mapped[str] = mapped_column(String(32))
    details: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open")
    reviewed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResponsiblePlaySettings(Base):
    __tablename__ = "responsible_play_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    break_reminder_minutes: Mapped[int] = mapped_column(Integer, default=60)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class GameDispute(Base):
    __tablename__ = "game_disputes"
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), index=True)
    game_id: Mapped[str] = mapped_column(String(24))
    reporter_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    game_version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    details: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open")
    reviewed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DraughtsGame(Base):
    __tablename__ = "draughts_games"
    __table_args__ = (
        Index(
            "ix_draughts_games_finished_updated_at",
            "updated_at",
            postgresql_where=text("status = 'finished'"),
            sqlite_where=text("status = 'finished'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), unique=True)
    red_player_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    black_player_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ChessGame(Base):
    __tablename__ = "chess_games"
    __table_args__ = (
        Index(
            "ix_chess_games_finished_updated_at",
            "updated_at",
            postgresql_where=text("status = 'finished'"),
            sqlite_where=text("status = 'finished'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), unique=True)
    white_player_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    black_player_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ChessGameEvent(Base):
    __tablename__ = "chess_game_events"
    __table_args__ = (UniqueConstraint("game_id", "sequence"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("chess_games.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class GolfGame(Base):
    __tablename__ = "golf_games"
    __table_args__ = (
        Index(
            "ix_golf_games_finished_updated_at",
            "updated_at",
            postgresql_where=text("status = 'finished'"),
            sqlite_where=text("status = 'finished'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), unique=True)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class GolfGameEvent(Base):
    __tablename__ = "golf_game_events"
    __table_args__ = (UniqueConstraint("game_id", "sequence"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("golf_games.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PoloGame(Base):
    __tablename__ = "polo_games"
    __table_args__ = (
        Index(
            "ix_polo_games_finished_updated_at",
            "updated_at",
            postgresql_where=text("status = 'finished'"),
            sqlite_where=text("status = 'finished'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), unique=True)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PoloGameEvent(Base):
    __tablename__ = "polo_game_events"
    __table_args__ = (UniqueConstraint("game_id", "sequence"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("polo_games.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SnookerGame(Base):
    __tablename__ = "snooker_games"
    __table_args__ = (
        Index(
            "ix_snooker_games_finished_updated_at",
            "updated_at",
            postgresql_where=text("status = 'finished'"),
            sqlite_where=text("status = 'finished'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), unique=True)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SnookerGameEvent(Base):
    __tablename__ = "snooker_game_events"
    __table_args__ = (UniqueConstraint("game_id", "sequence"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("snooker_games.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FootballGame(Base):
    __tablename__ = "football_games"
    __table_args__ = (
        Index(
            "ix_football_games_finished_updated_at",
            "updated_at",
            postgresql_where=text("status = 'finished'"),
            sqlite_where=text("status = 'finished'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), unique=True)
    home_player_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    away_player_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FootballGameEvent(Base):
    __tablename__ = "football_game_events"
    __table_args__ = (UniqueConstraint("game_id", "sequence"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("football_games.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PracticeGameEvent(Base):
    __tablename__ = "practice_game_events"
    __table_args__ = (UniqueConstraint("game_id", "sequence"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("draughts_games.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class LudoGame(Base):
    __tablename__ = "ludo_games"
    __table_args__ = (
        Index(
            "ix_ludo_games_finished_updated_at",
            "updated_at",
            postgresql_where=text("status = 'finished'"),
            sqlite_where=text("status = 'finished'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), unique=True)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class LudoGameEvent(Base):
    __tablename__ = "ludo_game_events"
    __table_args__ = (UniqueConstraint("game_id", "sequence"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("ludo_games.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WhotGame(Base):
    __tablename__ = "whot_games"
    __table_args__ = (
        Index(
            "ix_whot_games_finished_updated_at",
            "updated_at",
            postgresql_where=text("status = 'finished'"),
            sqlite_where=text("status = 'finished'"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("practice_rooms.id"), unique=True)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="active")
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WhotGameEvent(Base):
    __tablename__ = "whot_game_events"
    __table_args__ = (UniqueConstraint("game_id", "sequence"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("whot_games.id"), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
