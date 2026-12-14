import asyncio
from copy import deepcopy
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import smtplib
import ssl
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from time import perf_counter
from typing import Any, Literal
from uuid import UUID

from fastapi import (
    Cookie,
    Depends,
    Header,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import httpx
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, delete, event, exists, func, insert, literal, or_, select, tuple_, union_all, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, aliased

from . import (
    chess_game,
    draughts,
    fair_dice,
    football_online,
    golf,
    ludo,
    models,
    polo,
    snooker,
    solo_games,
    whot,
)
from .db import SessionLocal, engine, get_db
from .realtime import RoomUpdateManager
from .security import hash_password, make_token, read_token, verify_password
from .security import read_token_version

app = FastAPI(title="AusPlay API")
logger = logging.getLogger(__name__)
room_updates = RoomUpdateManager()
SLOW_REQUEST_WARNING_MS = 500
SLOW_QUERY_WARNING_MS = 250


def _checked_out_connections() -> int:
    checkedout = getattr(engine.pool, "checkedout", None)
    return int(checkedout()) if callable(checkedout) else 0


def _start_query_timer(*event_args: Any) -> None:
    context = event_args[4]
    context._ausplay_query_started_at = perf_counter()


def _log_slow_query(*event_args: Any) -> None:
    context = event_args[4]
    started_at = getattr(context, "_ausplay_query_started_at", None)
    if started_at is None:
        return
    duration_ms = (perf_counter() - started_at) * 1000
    if duration_ms >= SLOW_QUERY_WARNING_MS:
        logger.warning(
            "Slow database statement duration_ms=%.1f pool_checked_out=%s",
            duration_ms,
            _checked_out_connections(),
        )


event.listen(engine, "before_cursor_execute", _start_query_timer)
event.listen(engine, "after_cursor_execute", _log_slow_query)
AUTH_COOKIE_NAME = "ausplay_session"
AUTH_COOKIE_MAX_AGE = 12 * 60 * 60
cors_origins = [
    origin.strip().rstrip("/")
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
]
cookie_secure_setting = os.getenv("AUTH_COOKIE_SECURE")
AUTH_COOKIE_SECURE = (
    cookie_secure_setting.lower() in {"1", "true", "yes"}
    if cookie_secure_setting is not None
    else any(origin.startswith("https://") for origin in cors_origins)
)
AUTH_COOKIE_SAMESITE = "none" if AUTH_COOKIE_SECURE else "lax"
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,
)
bearer = HTTPBearer(auto_error=False)


@app.middleware("http")
async def log_request_timing(request: Request, call_next):
    started_at = perf_counter()
    response = None
    try:
        response = await call_next(request)
        return response
    finally:
        duration_ms = (perf_counter() - started_at) * 1000
        status_code = response.status_code if response is not None else 500
        if duration_ms >= SLOW_REQUEST_WARNING_MS or status_code >= 500:
            route = request.scope.get("route")
            route_path = getattr(route, "path", request.url.path)
            logger.warning(
                "HTTP request method=%s route=%s status=%s duration_ms=%.1f "
                "pool_checked_out=%s",
                request.method,
                route_path,
                status_code,
                duration_ms,
                _checked_out_connections(),
            )


@app.middleware("http")
async def validate_cookie_request_origin(request: Request, call_next):
    if (
        request.method not in {"GET", "HEAD", "OPTIONS"}
        and request.cookies.get(AUTH_COOKIE_NAME)
        and request.headers.get("origin") not in cors_origins
    ):
        return JSONResponse(
            status_code=403,
            content={"detail": "Request origin is not allowed"},
        )
    return await call_next(request)


def _set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=AUTH_COOKIE_MAX_AGE,
        httponly=True,
        secure=AUTH_COOKIE_SECURE,
        samesite=AUTH_COOKIE_SAMESITE,
        path="/",
    )


def _clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(
        key=AUTH_COOKIE_NAME,
        httponly=True,
        secure=AUTH_COOKIE_SECURE,
        samesite=AUTH_COOKIE_SAMESITE,
        path="/",
    )


@app.get("/")
def api_root():
    return {
        "service": "AusPlay API",
        "status": "ok",
        "docs": "/docs",
    }


class Credentials(BaseModel):
    username: str
    password: str
    age_confirmed: bool = False
    display_name: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)


class PlayerProfileUpdate(BaseModel):
    display_name: str = Field(min_length=2, max_length=40)
    email: str | None = Field(default=None, max_length=254)


class AccountTokenSubmission(BaseModel):
    token: str = Field(min_length=20, max_length=100)


class PasswordResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class PasswordResetCompletion(AccountTokenSubmission):
    password: str = Field(min_length=8, max_length=128)


class WhotRulesSubmission(BaseModel):
    pick_2: bool = True
    pick_5: bool = True
    include_whot_20: bool = True


class PracticeRoomCreate(BaseModel):
    game_id: str
    name: str
    max_players: int
    stake_kobo: int = Field(default=0, ge=0, le=50_000_000)
    is_public: bool = False
    whot_rules: WhotRulesSubmission | None = None


class PracticeRoomStakeUpdate(BaseModel):
    stake_kobo: int = Field(ge=0, le=50_000_000)


class PracticeRoomInvitationCreate(BaseModel):
    username: str = Field(min_length=3, max_length=32)


class PracticeGameRestartRequest(BaseModel):
    game_id: str | None = None


class FootballInput(BaseModel):
    x: float = Field(default=0, ge=-1, le=1)
    y: float = Field(default=0, ge=-1, le=1)
    action: Literal[
        "pass", "through", "shoot", "tackle", "switch", "tactic", "substitute",
    ] | None = None
    aim_y: float = Field(default=0, ge=-1, le=1)
    tactic: Literal["balanced", "attacking", "defensive"] | None = None
    outgoing_player_id: str | None = Field(default=None, max_length=32)
    substitute_id: str | None = Field(default=None, max_length=32)


class VirtualBetSubmission(BaseModel):
    outcome_key: str = Field(min_length=1, max_length=16)
    stake_kobo: int = Field(ge=0, le=50_000_000)


class VirtualAccumulatorSelectionSubmission(BaseModel):
    round_id: int = Field(gt=0)
    outcome_key: str = Field(min_length=1, max_length=16)


class VirtualAccumulatorSubmission(BaseModel):
    stake_kobo: int = Field(ge=100, le=50_000_000)
    request_key: str = Field(min_length=16, max_length=48)
    selections: list[VirtualAccumulatorSelectionSubmission] = Field(
        min_length=1,
        max_length=150,
    )


class AdminWalletTopUpRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    amount_kobo: int = Field(ge=100, le=100_000_000)
    reference: str = Field(min_length=6, max_length=80)
    reason: str = Field(min_length=10, max_length=240)


class AdminUserUpdate(BaseModel):
    display_name: str = Field(min_length=2, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    role: Literal["player", "host", "admin"]


class AdminUserStatusUpdate(BaseModel):
    is_active: bool


class WalletWithdrawalRequest(BaseModel):
    amount_kobo: int = Field(ge=10_000, le=50_000_000)
    request_key: str = Field(
        min_length=16,
        max_length=48,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    account_name: str = Field(min_length=2, max_length=100)
    account_number: str = Field(pattern=r"^\d{10}$")
    bank_code: str = Field(min_length=2, max_length=16, pattern=r"^\d+$")


class WalletDepositRequest(BaseModel):
    amount_kobo: int = Field(ge=10_000, le=50_000_000)
    request_key: str = Field(
        min_length=16,
        max_length=48,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    email: str = Field(min_length=3, max_length=254)


class PaystackTransferOTP(BaseModel):
    otp: str = Field(min_length=4, max_length=10, pattern=r"^\d+$")


class DraughtsMove(BaseModel):
    from_x: int
    from_y: int
    to_x: int
    to_y: int


class ChessMove(BaseModel):
    uci: str = Field(min_length=4, max_length=5, pattern=r"^[a-h][1-8][a-h][1-8][qrbn]?$")


class GolfShotSubmission(BaseModel):
    angle: float = Field(ge=-3.141593, le=3.141593)
    power: float = Field(ge=0.05, le=1)
    club: Literal["driver", "iron", "wedge", "putter"]


class PoloGoalsSubmission(BaseModel):
    goals: int = Field(ge=0, le=polo.MAX_GOALS_PER_CHUKKA)


class SnookerFrameScoreSubmission(BaseModel):
    break_points: int = Field(ge=0, le=snooker.MAX_BREAK_POINTS)


class SnookerShotSubmission(BaseModel):
    angle: float = Field(ge=-3.141593, le=3.141593)
    power: float = Field(ge=0.05, le=1)
    cue_x: float | None = Field(default=None, ge=82.5, le=250)
    cue_y: float | None = Field(default=None, ge=112.5, le=487.5)


class SoloGameStart(BaseModel):
    level: int = Field(ge=1, le=solo_games.MAX_LEVEL)
    difficulty: Literal["easy", "medium", "hard"] = "medium"


class SiteVisitInput(BaseModel):
    visitor_id: UUID


class SiteGamePresenceInput(BaseModel):
    visitor_id: UUID
    presence_id: UUID
    game_id: Literal[
        "chess",
        "draughts",
        "golf",
        "ludo",
        "polo",
        "snooker",
        "whot",
        "penalty-shootout",
    ]


class SoloGameAction(BaseModel):
    action: Literal["move", "roll", "token", "play_card", "draw", "score", "shot"]
    uci: str | None = Field(default=None, min_length=4, max_length=5)
    token_index: int | None = Field(default=None, ge=0, le=3)
    die_index: int | None = Field(default=None, ge=0, le=1)
    card_id: str | None = Field(default=None, min_length=1, max_length=20)
    chosen_suit: str | None = None
    value: int | None = Field(default=None, ge=0, le=155)
    angle: float | None = Field(default=None, ge=-3.141593, le=3.141593)
    power: float | None = Field(default=None, ge=0.05, le=1)
    club: Literal["driver", "iron", "wedge", "putter"] | None = None
    cue_x: float | None = Field(default=None, ge=82.5, le=250)
    cue_y: float | None = Field(default=None, ge=112.5, le=487.5)


class LudoTokenMove(BaseModel):
    token_index: int
    die_index: int | None = Field(default=None, ge=0, le=1)


class LudoRoll(BaseModel):
    client_seed: str


class WhotCardPlay(BaseModel):
    card_id: str
    chosen_suit: str | None = None


GAME_PLAYER_LIMITS = {
    "ludo": (2, 4),
    "whot": (2, 4),
    "draughts": (2, 2),
    "chess": (2, 2),
    "golf": (2, 4),
    "polo": (2, 2),
    "snooker": (2, 2),
    "football": (2, 2),
}
PLAYABLE_GAME_IDS = {
    "draughts", "ludo", "whot", "chess", "golf", "polo", "snooker", "football",
}
HISTORICAL_GAME_MODELS = {
    "draughts": models.DraughtsGame,
    "ludo": models.LudoGame,
    "whot": models.WhotGame,
    "chess": models.ChessGame,
    "golf": models.GolfGame,
    "polo": models.PoloGame,
    "snooker": models.SnookerGame,
    "football": models.FootballGame,
}
PRACTICE_GAME_EVENT_MODELS = {
    "draughts": models.PracticeGameEvent,
    "ludo": models.LudoGameEvent,
    "whot": models.WhotGameEvent,
    "chess": models.ChessGameEvent,
    "golf": models.GolfGameEvent,
    "polo": models.PoloGameEvent,
    "snooker": models.SnookerGameEvent,
    "football": models.FootballGameEvent,
}
RULEBOOK_DEFAULTS = {
    "chess": {
        "title": "Standard Chess",
        "content": (
            "Standard chess rules apply, including castling, en passant, and pawn "
            "promotion. Checkmate wins; stalemate and automatic draws end in a draw."
        ),
    },
    "draughts": {
        "title": "AusPlay Draughts",
        "content": (
            "Men move forward and may capture in either direction. Kings may slide any "
            "distance along a clear diagonal and may land on any empty square beyond a "
            "captured piece. Captures are mandatory, and a capturing piece must continue "
            "a possible multi-jump."
        ),
    },
    "golf": {
        "title": "AusPlay 9-hole Golf",
        "content": (
            "Play nine holes by aiming and taking server-resolved shots. Choose a club and power; "
            "flight, bounce, terrain, water and out-of-bounds hazards affect each shot. Hazards add "
            "one penalty stroke and replay from the previous lie. Players pick up at 15 strokes "
            "on a hole; the lowest total score wins."
        ),
    },
    "ludo": {
        "title": "AusPlay Ludo",
        "content": (
            "Roll two dice and use each die to move a different token in the same turn. "
            "A six brings a token out of base; if a die has no legal move, it is skipped. "
            "Only double six earns another roll. Safe squares prevent captures, and tokens "
            "need an exact roll to finish."
        ),
    },
    "polo": {
        "title": "AusPlay Polo",
        "content": (
            "In solo play, ride with W/A/S/D or the arrow keys and press Space or Swing "
            "Mallet to strike the ball. Move it through the opponent's goal; first to three "
            "goals wins. On touch screens, hold the on-screen direction controls and tap "
            "Swing Mallet. Multiplayer Polo uses a four-chukka scorecard: each captain "
            "records their team's goals after each chukka, and the team with the most goals "
            "wins; a tie remains a draw."
        ),
    },
    "snooker": {
        "title": "AusPlay Best-of-Three Snooker",
        "content": (
            "Drag from the cue ball toward your aim and release to shoot; use the power control "
            "to adjust shot strength. Score by potting reds and colours in turn, then clearing "
            "the colours in order. Fouls award points to the opponent. Matches are best of three "
            "frames. Ball movement is simulated for friendly practice."
        ),
    },
    "whot": {
        "title": "AusPlay Whot",
        "content": (
            "On your turn, play a card that matches the current suit or number, or draw one "
            "card even if you have a playable card; drawing passes your turn. A 1 holds the "
            "next player, 2 makes the next player draw two cards, 5 makes them draw three, "
            "8 skips, 14 starts a general market where each opponent draws one card, and "
            "WHOT 20 chooses the next suit. One draw action takes all cards for a Pick 2 or "
            "Pick 3 penalty; penalty cards do not stack. The first player to empty their hand wins."
        ),
    },
}


class HostApplicationRequest(BaseModel):
    motivation: str = Field(min_length=30, max_length=1000)


class ReviewDecision(BaseModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=1000)


class RuleProposalRequest(BaseModel):
    game_id: str
    title: str = Field(min_length=3, max_length=80)
    content: str = Field(min_length=30, max_length=4000)


class ModerationReportRequest(BaseModel):
    room_id: int | None = None
    target_user_id: int | None = None
    category: Literal["cheating", "harassment", "inappropriate_content", "other"]
    details: str = Field(min_length=20, max_length=2000)


class ModerationReview(BaseModel):
    decision: Literal["resolve", "dismiss"]
    resolution: str = Field(min_length=10, max_length=1000)


class ResponsiblePlaySettingsRequest(BaseModel):
    break_reminder_minutes: Literal[0, 30, 60, 90, 120]


class GameDisputeRequest(BaseModel):
    details: str = Field(min_length=20, max_length=2000)


class PracticeRoomMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=500)


class SoloDraughtsLevelCompletion(BaseModel):
    level: int = Field(ge=1, le=100)


def _is_admin(user: models.User) -> bool:
    return user.role == "admin"


def _is_host(user: models.User) -> bool:
    return user.role in {"host", "admin"} or _is_admin(user)


def _effective_role(user: models.User) -> str:
    return "admin" if _is_admin(user) else user.role


def _require_admin(user: models.User) -> models.User:
    if not _is_admin(user):
        raise HTTPException(403, "Administrator access required")
    return user


def _require_host(user: models.User) -> models.User:
    if not _is_host(user):
        raise HTTPException(403, "Approved Host access required")
    return user


def _normalize_email(email: str) -> str:
    normalized = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized):
        raise HTTPException(422, "Enter a valid email address")
    return normalized


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _issue_account_token(
    db: Session,
    user: models.User,
    purpose: str,
    lifetime: timedelta,
) -> str:
    now = models.now()
    for existing in db.scalars(
        select(models.AccountToken).where(
            models.AccountToken.user_id == user.id,
            models.AccountToken.purpose == purpose,
            models.AccountToken.used_at.is_(None),
        )
    ):
        existing.used_at = now

    token = secrets.token_urlsafe(32)
    db.add(
        models.AccountToken(
            user_id=user.id,
            purpose=purpose,
            token_digest=_token_digest(token),
            expires_at=now + lifetime,
        )
    )
    db.flush()
    return token


def _consume_account_token(
    db: Session,
    token: str,
    purpose: str,
) -> tuple[models.AccountToken, models.User]:
    token_row = db.scalar(
        select(models.AccountToken).where(
            models.AccountToken.token_digest == _token_digest(token),
            models.AccountToken.purpose == purpose,
            models.AccountToken.used_at.is_(None),
        )
    )
    if token_row is None:
        raise HTTPException(400, "This link is invalid or has already been used")
    expires_at = token_row.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
        raise HTTPException(400, "This link has expired")
    user = db.get(models.User, token_row.user_id)
    if user is None:
        raise HTTPException(400, "This link is no longer valid")
    token_row.used_at = models.now()
    return token_row, user


def _send_account_email(recipient: str, subject: str, body: str) -> None:
    host = os.getenv("SMTP_HOST")
    sender = os.getenv("SMTP_FROM_EMAIL")
    if not host or not sender:
        raise HTTPException(503, "Email delivery is not configured")
    try:
        port = int(os.getenv("SMTP_PORT", "587"))
    except ValueError as exc:
        raise HTTPException(503, "SMTP_PORT must be a valid port number") from exc

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = recipient
    message.set_content(body)
    try:
        if port == 465:
            with smtplib.SMTP_SSL(
                host,
                port,
                timeout=15,
                context=ssl.create_default_context(),
            ) as smtp:
                _smtp_login(smtp)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=15) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                _smtp_login(smtp)
                smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        logger.exception("Could not deliver account email")
        raise HTTPException(503, "Could not send email; try again later") from exc


def _smtp_login(smtp: smtplib.SMTP) -> None:
    username = os.getenv("SMTP_USERNAME")
    password = os.getenv("SMTP_PASSWORD")
    if username:
        smtp.login(username, password or "")


def _send_email_verification(db: Session, user: models.User) -> None:
    if not user.email:
        raise HTTPException(409, "Add an email address before verifying it")
    now = models.now()
    most_recent = db.scalar(
        select(models.AccountToken.created_at)
        .where(
            models.AccountToken.user_id == user.id,
            models.AccountToken.purpose == "verify_email",
        )
        .order_by(models.AccountToken.created_at.desc())
        .limit(1)
    )
    if most_recent:
        if most_recent.tzinfo is None:
            most_recent = most_recent.replace(tzinfo=timezone.utc)
        if now - most_recent < timedelta(minutes=1):
            raise HTTPException(429, "Wait a minute before requesting another verification email")

    token = _issue_account_token(db, user, "verify_email", timedelta(minutes=30))
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
    _send_account_email(
        user.email,
        "Verify your AusPlay email",
        f"Verify your email within 30 minutes:\n\n{frontend_url}/?verify_email={token}",
    )


def current_user(
    cred: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
    session_cookie: str | None = Cookie(default=None, alias=AUTH_COOKIE_NAME),
) -> models.User:
    token = cred.credentials if cred else session_cookie
    uid = read_token(token) if isinstance(token, str) else None
    version = read_token_version(token) if isinstance(token, str) else None
    user = db.get(models.User, uid) if uid else None
    if not user or not user.is_active or version != user.auth_version:
        raise HTTPException(401, "Not authenticated")
    return user


@app.post("/auth/register")
def register(body: Credentials, response: Response, db: Session = Depends(get_db)):
    if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", body.username):
        raise HTTPException(422, "Username must be 3-32 letters, numbers or underscores")
    if len(body.password) < 8:
        raise HTTPException(422, "Password must be at least 8 characters")
    if not body.age_confirmed:
        raise HTTPException(422, "You must confirm that you are at least 18")
    display_name = body.display_name.strip() if body.display_name else None
    if display_name and len(display_name) < 2:
        raise HTTPException(422, "Display name must contain at least two characters")
    email_value = body.email.strip() if body.email else ""
    email = _normalize_email(email_value) if email_value else None
    if db.scalar(select(models.User).where(models.User.username == body.username.lower())):
        raise HTTPException(409, "Username already taken")
    if email and db.scalar(select(models.User).where(models.User.email == email)):
        raise HTTPException(409, "Email address already in use")
    user = models.User(
        username=body.username.lower(),
        display_name=display_name,
        email=email,
        password_hash=hash_password(body.password),
    )
    db.add(user)
    db.commit()

    email_verification_sent = False
    if user.email:
        try:
            _send_email_verification(db, user)
            db.commit()
            email_verification_sent = True
        except HTTPException as exc:
            db.rollback()
            logger.warning(
                "Account created for user id=%s but verification email could not be sent: %s",
                user.id,
                exc.detail,
            )
        except SQLAlchemyError:
            db.rollback()
            logger.exception(
                "Account created for user id=%s but verification token could not be saved",
                user.id,
            )
    token = make_token(user.id, user.auth_version)
    _set_auth_cookie(response, token)
    return {
        "token": token,
        "username": user.username,
        "display_name": user.display_name or user.username,
        "role": _effective_role(user),
        "email_verified": False,
        "email_verification_sent": email_verification_sent,
    }


@app.post("/auth/login")
def login(body: Credentials, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(models.User).where(models.User.username == body.username.lower()))
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Wrong username or password")
    if not user.is_active:
        raise HTTPException(403, "This account has been deactivated")
    token = make_token(user.id, user.auth_version)
    _set_auth_cookie(response, token)
    return {
        "token": token,
        "username": user.username,
        "display_name": user.display_name or user.username,
        "role": _effective_role(user),
        "email_verified": user.email_verified_at is not None,
    }


@app.post("/auth/logout")
def logout(response: Response):
    _clear_auth_cookie(response)
    return {"message": "Logged out"}


@app.post("/auth/verify-email")
def verify_email(body: AccountTokenSubmission, db: Session = Depends(get_db)):
    _, user = _consume_account_token(db, body.token, "verify_email")
    user.email_verified_at = models.now()
    db.commit()
    return {"email_verified": True}


@app.post("/auth/password-reset/request")
def request_password_reset(
    body: PasswordResetRequest,
    db: Session = Depends(get_db),
):
    email = _normalize_email(body.email)
    generic_message = "If an account with that verified email exists, recovery instructions will be sent."
    user = db.scalar(
        select(models.User).where(
            models.User.email == email,
            models.User.email_verified_at.is_not(None),
        )
    )
    if user is None:
        return {"message": generic_message}

    now = models.now()
    most_recent = db.scalar(
        select(models.AccountToken.created_at)
        .where(
            models.AccountToken.user_id == user.id,
            models.AccountToken.purpose == "password_reset",
        )
        .order_by(models.AccountToken.created_at.desc())
        .limit(1)
    )
    if most_recent:
        if most_recent.tzinfo is None:
            most_recent = most_recent.replace(tzinfo=timezone.utc)
        if now - most_recent < timedelta(minutes=1):
            return {"message": generic_message}

    token = _issue_account_token(db, user, "password_reset", timedelta(minutes=30))
    db.commit()
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
    try:
        _send_account_email(
            email,
            "Reset your AusPlay password",
            f"Reset your password within 30 minutes:\n\n{frontend_url}/?reset_password={token}",
        )
    except HTTPException as exc:
        logger.warning("Password reset email could not be sent: %s", exc.detail)
    return {"message": generic_message}


@app.post("/auth/password-reset/complete")
def complete_password_reset(
    body: PasswordResetCompletion,
    response: Response,
    db: Session = Depends(get_db),
):
    _, user = _consume_account_token(db, body.token, "password_reset")
    user.password_hash = hash_password(body.password)
    user.auth_version += 1
    db.commit()
    _clear_auth_cookie(response)
    return {"message": "Password reset. Please log in with your new password."}


@app.get("/me")
def me(user: models.User = Depends(current_user)):
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name or user.username,
        "role": _effective_role(user),
        "email_verified": user.email_verified_at is not None,
    }


@app.put("/me/profile")
def update_my_player_profile(
    body: PlayerProfileUpdate,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    display_name = body.display_name.strip()
    if len(display_name) < 2:
        raise HTTPException(422, "Display name must contain at least two characters")
    normalized_email = _normalize_email(body.email) if body.email else None
    if normalized_email and db.scalar(
        select(models.User).where(
            models.User.email == normalized_email,
            models.User.id != user.id,
        )
    ):
        raise HTTPException(409, "Email address already in use")

    email_changed = normalized_email != user.email
    user.display_name = display_name
    if email_changed:
        user.email = normalized_email
        user.email_verified_at = None
    try:
        db.flush()
        if email_changed and user.email:
            _send_email_verification(db, user)
        db.commit()
    except (HTTPException, SQLAlchemyError):
        db.rollback()
        raise
    return {
        "display_name": user.display_name,
        "email": user.email,
        "email_verified": user.email_verified_at is not None,
    }


@app.post("/me/email-verification")
def resend_email_verification(
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if user.email_verified_at is not None:
        return {"email_verified": True}
    try:
        _send_email_verification(db, user)
        db.commit()
    except (HTTPException, SQLAlchemyError):
        db.rollback()
        raise
    return {"email_verified": False, "message": "Verification email sent"}


def _player_match_result(user_id: int, state: dict[str, Any]) -> str:
    winner_user_ids = state.get("winner_user_ids")
    if winner_user_ids is None:
        winner_user_id = state.get("winner_user_id")
        winner_user_ids = [] if winner_user_id is None else [winner_user_id]

    if not winner_user_ids or (
        len(winner_user_ids) > 1 and user_id in winner_user_ids
    ):
        return "draw"
    return "win" if user_id in winner_user_ids else "loss"


def _admin_user_match_stats(
    db: Session,
    user_ids: list[int],
) -> dict[int, dict[str, Any]]:
    stats_by_user: dict[int, dict[str, Any]] = {
        user_id: {
            "played": 0,
            "wins": 0,
            "draws": 0,
            "losses": 0,
            "win_rate": 0,
            "games": {},
        }
        for user_id in user_ids
    }
    if not user_ids:
        return stats_by_user

    seat_pairs = (
        select(
            models.PracticeRoomSeat.room_id.label("room_id"),
            models.PracticeRoomSeat.user_id.label("user_id"),
        )
        .where(models.PracticeRoomSeat.user_id.in_(user_ids))
        .distinct()
        .subquery()
    )
    profile_games = (
        ("draughts", models.DraughtsGame),
        ("chess", models.ChessGame),
        ("golf", models.GolfGame),
        ("polo", models.PoloGame),
        ("snooker", models.SnookerGame),
        ("ludo", models.LudoGame),
        ("whot", models.WhotGame),
    )
    match_queries = [
        select(
            literal(game_id).label("game_id"),
            seat_pairs.c.user_id,
            game_model.state.label("state"),
        )
        .select_from(game_model)
        .join(seat_pairs, seat_pairs.c.room_id == game_model.room_id)
        .where(game_model.status == "finished")
        for game_id, game_model in profile_games
    ]
    completed_matches = union_all(*match_queries).subquery()
    for match in db.execute(
        select(
            completed_matches.c.game_id,
            completed_matches.c.user_id,
            completed_matches.c.state,
        )
    ).mappings().yield_per(500):
        state = match["state"]
        if state.get("status") != "finished":
            continue
        user_stats = stats_by_user[match["user_id"]]
        result = _player_match_result(match["user_id"], state)
        result_key = {"win": "wins", "draw": "draws", "loss": "losses"}[result]
        game_stats = user_stats["games"].setdefault(
            match["game_id"],
            {
                "played": 0,
                "wins": 0,
                "draws": 0,
                "losses": 0,
                "win_rate": 0,
            },
        )
        for stats in (user_stats, game_stats):
            stats["played"] += 1
            stats[result_key] += 1

    for user_stats in stats_by_user.values():
        for stats in (user_stats, *user_stats["games"].values()):
            if stats["played"]:
                stats["win_rate"] = round(
                    stats["wins"] / stats["played"] * 100,
                    1,
                )
    return stats_by_user


def _build_player_profile(user: models.User, db: Session) -> dict:
    profile_games = (
        ("draughts", "Draughts", models.DraughtsGame),
        ("chess", "Chess", models.ChessGame),
        ("golf", "Golf", models.GolfGame),
        ("polo", "Polo", models.PoloGame),
        ("snooker", "Snooker", models.SnookerGame),
        ("ludo", "Ludo", models.LudoGame),
        ("whot", "Whot", models.WhotGame),
    )
    match_queries = [
        select(
            literal(game_id).label("game_id"),
            models.PracticeRoom.id.label("room_id"),
            models.PracticeRoom.name.label("room_name"),
            game_model.state.label("state"),
            game_model.updated_at.label("completed_at"),
        )
        .join(models.PracticeRoom, models.PracticeRoom.id == game_model.room_id)
        .where(
            exists(
                select(models.PracticeRoomSeat.id).where(
                    models.PracticeRoomSeat.room_id == models.PracticeRoom.id,
                    models.PracticeRoomSeat.user_id == user.id,
                )
            ),
            game_model.status == "finished",
        )
        for game_id, _, game_model in profile_games
    ]
    completed_matches = union_all(*match_queries).subquery()
    match_rows = db.execute(
        select(completed_matches).order_by(
            completed_matches.c.completed_at.desc(),
            completed_matches.c.room_id.desc(),
        )
    ).mappings().yield_per(500)

    per_game = {
        game_id: {
            "game_id": game_id,
            "name": name,
            "played": 0,
            "wins": 0,
            "draws": 0,
            "losses": 0,
        }
        for game_id, name, _ in profile_games
    }
    recent_matches = []
    recent_room_ids = set()
    for match in match_rows:
        state = match["state"]
        if state.get("status") != "finished":
            continue
        result = _player_match_result(user.id, state)

        game_stats = per_game[match["game_id"]]
        game_stats["played"] += 1
        result_stat = {"win": "wins", "draw": "draws", "loss": "losses"}[result]
        game_stats[result_stat] += 1
        if len(recent_matches) < 20:
            game_name = per_game[match["game_id"]]["name"]
            recent_matches.append(
                {
                    "room_id": match["room_id"],
                    "room_name": match["room_name"],
                    "game_id": match["game_id"],
                    "game_name": game_name,
                    "result": result,
                    "completed_at": match["completed_at"],
                    "opponents": [],
                }
            )
            recent_room_ids.add(match["room_id"])

    if recent_room_ids:
        participants = db.execute(
            select(models.PracticeRoomSeat.room_id, models.User.username)
            .join(models.User, models.User.id == models.PracticeRoomSeat.user_id)
            .where(models.PracticeRoomSeat.room_id.in_(recent_room_ids))
            .order_by(
                models.PracticeRoomSeat.room_id,
                models.PracticeRoomSeat.seat_number,
            )
        ).all()
        opponents_by_room: dict[int, list[str]] = {}
        for room_id, username in participants:
            if username != user.username:
                opponents_by_room.setdefault(room_id, []).append(username)
        for match in recent_matches:
            match["opponents"] = opponents_by_room.get(match["room_id"], [])

    total_played = sum(game["played"] for game in per_game.values())
    wins = sum(game["wins"] for game in per_game.values())
    solo_progress = db.get(models.SoloDraughtsProgress, user.id)
    return {
        "user": {
            "id": user.id,
            "username": user.username,
            "display_name": user.display_name or user.username,
            "role": _effective_role(user),
            "member_since": user.created_at,
        },
        "stats": {
            "played": total_played,
            "wins": wins,
            "draws": sum(game["draws"] for game in per_game.values()),
            "losses": sum(game["losses"] for game in per_game.values()),
            "win_rate": round(wins / total_played * 100, 1) if total_played else 0,
        },
        "games": list(per_game.values()),
        "solo_draughts_highest_level": (
            solo_progress.highest_level if solo_progress else 1
        ),
        "recent_matches": recent_matches,
    }


@app.get("/me/profile")
def my_player_profile(
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    profile = _build_player_profile(user, db)
    profile["user"].update(
        email=user.email,
        email_verified=user.email_verified_at is not None,
    )
    return profile


@app.get("/players/{username}/profile")
def public_player_profile(username: str, db: Session = Depends(get_db)):
    user = db.scalar(
        select(models.User).where(models.User.username == username.lower())
    )
    if user is None:
        raise HTTPException(404, "Player profile not found")
    return _build_player_profile(user, db)


@app.get("/players/{username}/preview")
def player_profile_preview(username: str, db: Session = Depends(get_db)):
    player = db.execute(
        select(models.User.username, models.User.display_name).where(
            models.User.username == username.lower()
        )
    ).one_or_none()
    if player is None:
        raise HTTPException(404, "Player profile not found")
    return {
        "username": player.username,
        "display_name": player.display_name or player.username,
    }


@app.get("/rules")
def published_rulebooks(db: Session = Depends(get_db)):
    result = {}
    for game_id, default in RULEBOOK_DEFAULTS.items():
        published = db.get(models.PublishedRulebook, game_id)
        result[game_id] = (
            {
                "title": published.title,
                "content": published.content,
                "version": published.version,
            }
            if published
            else {**default, "version": 0}
        )
    return result


@app.get("/responsible-play/settings")
def get_responsible_play_settings(
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    settings = db.scalar(
        select(models.ResponsiblePlaySettings).where(
            models.ResponsiblePlaySettings.user_id == user.id
        )
    )
    return {
        "break_reminder_minutes": settings.break_reminder_minutes if settings else 60
    }


@app.put("/responsible-play/settings")
def update_responsible_play_settings(
    body: ResponsiblePlaySettingsRequest,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    settings = db.scalar(
        select(models.ResponsiblePlaySettings).where(
            models.ResponsiblePlaySettings.user_id == user.id
        )
    )
    if settings:
        settings.break_reminder_minutes = body.break_reminder_minutes
        settings.updated_at = models.now()
    else:
        settings = models.ResponsiblePlaySettings(
            user_id=user.id,
            break_reminder_minutes=body.break_reminder_minutes,
        )
        db.add(settings)
    db.commit()
    return {"break_reminder_minutes": settings.break_reminder_minutes}


@app.get("/rooms/{room_id}/disputes/me")
def get_my_game_dispute(
    room_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    _require_game_player(db, room_id, user.id)
    dispute = db.scalar(
        select(models.GameDispute)
        .where(
            models.GameDispute.room_id == room_id,
            models.GameDispute.reporter_user_id == user.id,
        )
        .order_by(models.GameDispute.created_at.desc())
    )
    if not dispute:
        return None
    return _game_dispute_response(dispute)


@app.post("/rooms/{room_id}/disputes", status_code=201)
def submit_game_dispute(
    room_id: int,
    body: GameDisputeRequest,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    _require_game_player(db, room_id, user.id)
    game_models = {
        "draughts": models.DraughtsGame,
        "chess": models.ChessGame,
        "golf": models.GolfGame,
        "polo": models.PoloGame,
        "snooker": models.SnookerGame,
        "ludo": models.LudoGame,
        "whot": models.WhotGame,
        "football": models.FootballGame,
    }
    game_model = game_models.get(room.game_id)
    if game_model is None:
        raise HTTPException(409, "This room has no supported game result")
    game = db.scalar(select(game_model).where(game_model.room_id == room_id))
    if (
        game is None
        or game.status != "finished"
        or game.state.get("status") != "finished"
    ):
        raise HTTPException(409, "A dispute can be filed only after the game is finished")
    details = body.details.strip()
    if len(details) < 20:
        raise HTTPException(422, "Dispute details must be at least 20 characters")
    existing = db.scalar(
        select(models.GameDispute.id).where(
            models.GameDispute.room_id == room_id,
            models.GameDispute.reporter_user_id == user.id,
            models.GameDispute.status == "open",
        )
    )
    if existing:
        raise HTTPException(409, "You already have an open dispute for this game")

    dispute = models.GameDispute(
        room_id=room_id,
        game_id=room.game_id,
        reporter_user_id=user.id,
        game_version=game.version,
        snapshot=_game_dispute_snapshot(room.game_id, game.state),
        details=details,
    )
    db.add(dispute)
    db.commit()
    return _game_dispute_response(dispute)


@app.get("/admin/disputes")
def admin_game_disputes(
    status: str = "open",
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    if status not in {"open", "resolved", "dismissed", "all"}:
        raise HTTPException(422, "Invalid dispute status")
    reporter = aliased(models.User)
    query = (
        select(models.GameDispute, reporter.username, models.PracticeRoom.name)
        .join(reporter, reporter.id == models.GameDispute.reporter_user_id)
        .join(models.PracticeRoom, models.PracticeRoom.id == models.GameDispute.room_id)
        .order_by(models.GameDispute.created_at)
    )
    if status != "all":
        query = query.where(models.GameDispute.status == status)
    return [
        {
            **_game_dispute_response(dispute),
            "reporter": username,
            "room_name": room_name,
        }
        for dispute, username, room_name in db.execute(query).all()
    ]


@app.post("/admin/disputes/{dispute_id}/review")
def review_game_dispute(
    dispute_id: int,
    body: ModerationReview,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    dispute = db.get(models.GameDispute, dispute_id)
    if not dispute:
        raise HTTPException(404, "Game dispute not found")
    if dispute.status != "open":
        raise HTTPException(409, "This game dispute has already been reviewed")
    dispute.status = "resolved" if body.decision == "resolve" else "dismissed"
    dispute.reviewed_by_user_id = user.id
    dispute.resolution = body.resolution.strip()
    dispute.reviewed_at = models.now()
    db.commit()
    return _game_dispute_response(dispute)


@app.get("/host/applications/me")
def my_host_application(
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    application = db.scalar(
        select(models.HostApplication).where(models.HostApplication.user_id == user.id)
    )
    if not application:
        return None
    return {
        "id": application.id,
        "motivation": application.motivation,
        "status": application.status,
        "review_note": application.review_note,
        "created_at": application.created_at,
    }


@app.post("/host/applications", status_code=201)
def request_host_role(
    body: HostApplicationRequest,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if _is_host(user):
        raise HTTPException(409, "Your account already has Host access")
    application = db.scalar(
        select(models.HostApplication).where(models.HostApplication.user_id == user.id)
    )
    if application and application.status == "pending":
        raise HTTPException(409, "Your Host application is already being reviewed")
    if application:
        application.motivation = body.motivation.strip()
        application.status = "pending"
        application.reviewed_by_user_id = None
        application.review_note = None
        application.created_at = models.now()
        application.reviewed_at = None
    else:
        application = models.HostApplication(
            user_id=user.id,
            motivation=body.motivation.strip(),
        )
        db.add(application)
    db.commit()
    return {
        "id": application.id,
        "status": application.status,
        "motivation": application.motivation,
    }


@app.get("/admin/host-applications")
def admin_host_applications(
    status: str = "pending",
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    if status not in {"pending", "approved", "rejected", "all"}:
        raise HTTPException(422, "Invalid application status")
    query = (
        select(models.HostApplication, models.User.username)
        .join(models.User, models.User.id == models.HostApplication.user_id)
        .order_by(models.HostApplication.created_at)
    )
    if status != "all":
        query = query.where(models.HostApplication.status == status)
    return [
        {
            "id": application.id,
            "user_id": application.user_id,
            "username": username,
            "motivation": application.motivation,
            "status": application.status,
            "created_at": application.created_at,
        }
        for application, username in db.execute(query).all()
    ]


@app.post("/admin/host-applications/{application_id}/review")
def review_host_application(
    application_id: int,
    body: ReviewDecision,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    application = db.get(models.HostApplication, application_id)
    if not application:
        raise HTTPException(404, "Host application not found")
    if application.status != "pending":
        raise HTTPException(409, "This Host application has already been reviewed")

    applicant = db.get(models.User, application.user_id)
    if applicant is None:
        raise HTTPException(409, "Applicant account no longer exists")
    application.status = "approved" if body.decision == "approve" else "rejected"
    application.reviewed_by_user_id = user.id
    application.review_note = body.note.strip() if body.note else None
    application.reviewed_at = models.now()
    if body.decision == "approve":
        applicant.role = "host"
    db.commit()
    return {
        "id": application.id,
        "username": applicant.username,
        "status": application.status,
        "role": applicant.role,
    }


@app.post("/rules/proposals", status_code=201)
def propose_rulebook(
    body: RuleProposalRequest,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_host(user)
    if body.game_id not in PLAYABLE_GAME_IDS:
        raise HTTPException(422, "Select a supported game")
    pending = db.scalar(
        select(models.RuleProposal.id).where(
            models.RuleProposal.created_by_user_id == user.id,
            models.RuleProposal.game_id == body.game_id,
            models.RuleProposal.status == "pending",
        )
    )
    if pending:
        raise HTTPException(409, "You already have a pending proposal for this game")
    proposal = models.RuleProposal(
        game_id=body.game_id,
        title=body.title.strip(),
        content=body.content.strip(),
        created_by_user_id=user.id,
    )
    db.add(proposal)
    db.commit()
    return {
        "id": proposal.id,
        "game_id": proposal.game_id,
        "title": proposal.title,
        "status": proposal.status,
    }


@app.get("/admin/rule-proposals")
def admin_rule_proposals(
    status: str = "pending",
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    if status not in {"pending", "approved", "rejected", "all"}:
        raise HTTPException(422, "Invalid proposal status")
    query = (
        select(models.RuleProposal, models.User.username)
        .join(models.User, models.User.id == models.RuleProposal.created_by_user_id)
        .order_by(models.RuleProposal.created_at)
    )
    if status != "all":
        query = query.where(models.RuleProposal.status == status)
    return [
        {
            "id": proposal.id,
            "game_id": proposal.game_id,
            "title": proposal.title,
            "content": proposal.content,
            "username": username,
            "status": proposal.status,
            "created_at": proposal.created_at,
        }
        for proposal, username in db.execute(query).all()
    ]


@app.post("/admin/rule-proposals/{proposal_id}/review")
def review_rule_proposal(
    proposal_id: int,
    body: ReviewDecision,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    proposal = db.get(models.RuleProposal, proposal_id)
    if not proposal:
        raise HTTPException(404, "Rule proposal not found")
    if proposal.status != "pending":
        raise HTTPException(409, "This rule proposal has already been reviewed")
    proposal.status = "approved" if body.decision == "approve" else "rejected"
    proposal.reviewed_by_user_id = user.id
    proposal.review_note = body.note.strip() if body.note else None
    proposal.reviewed_at = models.now()

    if body.decision == "approve":
        rulebook = db.get(models.PublishedRulebook, proposal.game_id)
        if rulebook:
            rulebook.title = proposal.title
            rulebook.content = proposal.content
            rulebook.version += 1
            rulebook.updated_by_user_id = user.id
            rulebook.updated_at = models.now()
        else:
            rulebook = models.PublishedRulebook(
                game_id=proposal.game_id,
                title=proposal.title,
                content=proposal.content,
                updated_by_user_id=user.id,
            )
            db.add(rulebook)
    db.commit()
    return {"id": proposal.id, "status": proposal.status}


@app.post("/reports", status_code=201)
def submit_moderation_report(
    body: ModerationReportRequest,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if body.room_id is None and body.target_user_id is None:
        raise HTTPException(422, "A room or user must be selected")
    if body.target_user_id == user.id:
        raise HTTPException(422, "You cannot report your own account")
    if body.room_id is not None and db.get(models.PracticeRoom, body.room_id) is None:
        raise HTTPException(404, "Practice room not found")
    if (
        body.target_user_id is not None
        and db.get(models.User, body.target_user_id) is None
    ):
        raise HTTPException(404, "Reported user not found")
    if body.room_id is not None and body.target_user_id is not None:
        is_room_player = db.scalar(
            select(models.PracticeRoomSeat.id).where(
                models.PracticeRoomSeat.room_id == body.room_id,
                models.PracticeRoomSeat.user_id == body.target_user_id,
                models.PracticeRoomSeat.left_at.is_(None),
            )
        )
        if not is_room_player:
            raise HTTPException(422, "The reported user is not a player in that room")

    report = models.ModerationReport(
        reporter_user_id=user.id,
        room_id=body.room_id,
        target_user_id=body.target_user_id,
        category=body.category,
        details=body.details.strip(),
    )
    db.add(report)
    db.commit()
    return {"id": report.id, "status": report.status}


@app.get("/admin/reports")
def admin_moderation_reports(
    status: str = "open",
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    if status not in {"open", "resolved", "dismissed", "all"}:
        raise HTTPException(422, "Invalid report status")
    reporter = aliased(models.User)
    target = aliased(models.User)
    query = (
        select(
            models.ModerationReport,
            reporter.username,
            models.PracticeRoom.name,
            target.username,
        )
        .join(reporter, reporter.id == models.ModerationReport.reporter_user_id)
        .outerjoin(models.PracticeRoom, models.PracticeRoom.id == models.ModerationReport.room_id)
        .outerjoin(target, target.id == models.ModerationReport.target_user_id)
        .order_by(models.ModerationReport.created_at.desc())
    )
    if status != "all":
        query = query.where(models.ModerationReport.status == status)
    return [
        {
            "id": report.id,
            "reporter": reporter_name,
            "room_id": report.room_id,
            "room_name": room_name,
            "target_user_id": report.target_user_id,
            "target_username": target_name,
            "category": report.category,
            "details": report.details,
            "status": report.status,
            "created_at": report.created_at,
        }
        for report, reporter_name, room_name, target_name in db.execute(query).all()
    ]


@app.post("/admin/reports/{report_id}/review")
def review_moderation_report(
    report_id: int,
    body: ModerationReview,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    report = db.get(models.ModerationReport, report_id)
    if not report:
        raise HTTPException(404, "Moderation report not found")
    if report.status != "open":
        raise HTTPException(409, "This report has already been reviewed")
    report.status = "resolved" if body.decision == "resolve" else "dismissed"
    report.reviewed_by_user_id = user.id
    report.resolution = body.resolution.strip()
    report.reviewed_at = models.now()
    db.commit()
    return {"id": report.id, "status": report.status}


@app.websocket("/ws/rooms/{room_id}")
async def room_game_updates(websocket: WebSocket, room_id: int) -> None:
    await websocket.accept()
    token = getattr(websocket, "cookies", {}).get(AUTH_COOKIE_NAME)
    if token:
        origin = websocket.headers.get("origin")
        if origin not in cors_origins:
            await websocket.close(code=4403)
            return
    else:
        try:
            message = json.loads(await asyncio.wait_for(websocket.receive_text(), timeout=10))
        except asyncio.TimeoutError:
            await websocket.close(code=4408)
            return
        except json.JSONDecodeError:
            await websocket.close(code=4400)
            return
        except WebSocketDisconnect:
            return
        token = message.get("token") if isinstance(message, dict) else None

    user_id = read_token(token) if isinstance(token, str) else None
    token_version = read_token_version(token) if isinstance(token, str) else None
    with SessionLocal() as db:
        user = db.get(models.User, user_id) if user_id else None
        if user and (not user.is_active or token_version != user.auth_version):
            user = None
        room = db.get(models.PracticeRoom, room_id)
        seat = (
            db.scalar(
                select(models.PracticeRoomSeat.id).where(
                    models.PracticeRoomSeat.room_id == room_id,
                    models.PracticeRoomSeat.user_id == user_id,
                    models.PracticeRoomSeat.left_at.is_(None),
                )
            )
            if user and room
            else None
        )
        version = (
            _room_game_version(db, room)
            if user is not None and room is not None and seat is not None
            else None
        )

    if user is None:
        await websocket.close(code=4401)
        return
    if room is None:
        await websocket.close(code=4404)
        return
    if seat is None:
        await websocket.close(code=4403)
        return
    if version is None and room.game_id not in PLAYABLE_GAME_IDS:
        await websocket.close(code=4409)
        return

    room_updates.connect(room_id, websocket, user.id)
    try:
        await websocket.send_json({"type": "connected", "version": version})
        while True:
            message = await websocket.receive_text()
            if message == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        room_updates.disconnect(room_id, websocket)


@app.get("/games")
def games():
    # Placeholder catalogue: confirm the launch games, then load these from the database.
    return [
        {"id": "ludo", "name": "Ludo", "players": "2-4", "playable": True},
        {"id": "whot", "name": "Whot", "players": "2-4", "playable": True},
        {"id": "draughts", "name": "Draughts", "players": "2", "playable": True},
        {"id": "golf", "name": "Golf", "players": "2-4", "playable": True},
        {"id": "chess", "name": "Chess", "players": "2", "playable": True},
        {"id": "polo", "name": "Polo", "players": "2", "playable": True},
        {
            "id": "football",
            "name": "Football",
            "players": "2",
            "playable": True,
            "description": "Play a full 11-a-side match against the computer or create a free online room.",
        },
        {
            "id": "ps5",
            "name": "DualSense Controller",
            "players": "1",
            "playable": False,
            "description": "Connect a DualSense controller to your computer to play AusPlay games in your browser.",
        },
        {"id": "snooker", "name": "Snooker", "players": "2", "playable": True},
    ]


def _site_visitor_hash(visitor_id: UUID) -> str:
    return hashlib.sha256(str(visitor_id).encode("ascii")).hexdigest()


@app.post("/analytics/visit", status_code=202)
def record_site_visit(
    body: SiteVisitInput,
    db: Session = Depends(get_db),
):
    visitor_hash = _site_visitor_hash(body.visitor_id)
    visited_at = models.now()
    visitor = db.get(models.SiteVisitor, visitor_hash)
    if visitor is None:
        visitor = models.SiteVisitor(
            visitor_hash=visitor_hash,
            first_visit_at=visited_at,
            last_visit_at=visited_at,
            page_views=1,
        )
        db.add(visitor)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            visitor = db.get(models.SiteVisitor, visitor_hash)
            if visitor is None:
                raise
            visitor.last_visit_at = visited_at
            visitor.page_views += 1
            db.commit()
    else:
        visitor.last_visit_at = visited_at
        visitor.page_views += 1
        db.commit()
    return {"recorded": True}


@app.post("/analytics/game-presence", status_code=202)
def update_site_game_presence(
    body: SiteGamePresenceInput,
    db: Session = Depends(get_db),
):
    visitor_hash = _site_visitor_hash(body.visitor_id)
    presence_hash = _site_visitor_hash(body.presence_id)
    presence = db.get(models.SiteGamePresence, presence_hash)
    if presence is None:
        db.add(
            models.SiteGamePresence(
                presence_hash=presence_hash,
                visitor_hash=visitor_hash,
                game_id=body.game_id,
                last_seen_at=models.now(),
            )
        )
    else:
        presence.visitor_hash = visitor_hash
        presence.game_id = body.game_id
        presence.last_seen_at = models.now()
    db.commit()
    return {"recorded": True}


@app.get("/admin/analytics")
def admin_site_analytics(
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    now = models.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    active_since = now - timedelta(seconds=90)
    active_games = db.execute(
        select(
            models.SiteGamePresence.game_id,
            func.count(func.distinct(models.SiteGamePresence.visitor_hash)),
        )
        .where(models.SiteGamePresence.last_seen_at >= active_since)
        .group_by(models.SiteGamePresence.game_id)
        .order_by(models.SiteGamePresence.game_id)
    ).all()
    active_game_counts = {
        game_id: count
        for game_id, count in active_games
    }
    active_players = db.scalar(
        select(
            func.count(func.distinct(models.SiteGamePresence.visitor_hash))
        ).where(models.SiteGamePresence.last_seen_at >= active_since)
    ) or 0
    game_names = {
        "chess": "Chess",
        "draughts": "Draughts",
        "golf": "Golf",
        "ludo": "Ludo",
        "polo": "Polo",
        "snooker": "Snooker",
        "whot": "Whot",
        "penalty-shootout": "Football",
    }
    return {
        "total_visitors": db.scalar(
            select(func.count(models.SiteVisitor.visitor_hash))
        ) or 0,
        "page_views": db.scalar(
            select(func.coalesce(func.sum(models.SiteVisitor.page_views), 0))
        ) or 0,
        "visitors_today": db.scalar(
            select(func.count(models.SiteVisitor.visitor_hash)).where(
                models.SiteVisitor.last_visit_at >= today_start
            )
        ) or 0,
        "active_game_players": active_players,
        "active_games": [
            {
                "game_id": game_id,
                "name": game_names.get(game_id, game_id),
                "players": count,
            }
            for game_id, count in active_game_counts.items()
        ],
        "active_window_seconds": 90,
    }


@app.get("/solo/draughts/progress")
def get_solo_draughts_progress(
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    progress = db.get(models.SoloDraughtsProgress, user.id)
    return {"highest_level": progress.highest_level if progress else 1}


@app.post("/solo/draughts/progress/complete")
def complete_solo_draughts_level(
    body: SoloDraughtsLevelCompletion,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    progress = db.scalar(
        select(models.SoloDraughtsProgress)
        .where(models.SoloDraughtsProgress.user_id == user.id)
        .with_for_update()
    )
    highest_level = progress.highest_level if progress else 1
    if body.level > highest_level:
        raise HTTPException(409, "Complete your currently unlocked level first")

    unlocked_level = min(100, max(highest_level, body.level + 1))
    if progress is None:
        progress = models.SoloDraughtsProgress(
            user_id=user.id,
            highest_level=unlocked_level,
        )
        db.add(progress)
    elif unlocked_level > progress.highest_level:
        progress.highest_level = unlocked_level
        progress.updated_at = models.now()
    db.commit()
    return {"highest_level": unlocked_level}


def _solo_game_progress(user_id: int, game_id: str, db: Session) -> dict:
    progress = db.scalar(
        select(models.SoloGameProgress).where(
            models.SoloGameProgress.user_id == user_id,
            models.SoloGameProgress.game_id == game_id,
        )
    )
    return {
        "game_id": game_id,
        "highest_level": progress.highest_level if progress else 1,
        "max_level": solo_games.MAX_LEVEL,
    }


def _require_solo_game(game_id: str) -> None:
    if game_id not in solo_games.GAME_NAMES:
        raise HTTPException(404, "Solo play is not available for this game")


def _player_display_names(db: Session, user_ids: list[int]) -> dict[int, str]:
    users = db.scalars(select(models.User).where(models.User.id.in_(user_ids))).all()
    return {
        user.id: user.display_name or user.username
        for user in users
    }


def _solo_game_response(
    solo_session: Any,
    user: models.User | None,
    guest_user_id: int | None = None,
) -> dict:
    if user is not None:
        player_id = user.id
        username = user.username
        display_name = user.display_name or user.username
    elif guest_user_id is not None:
        player_id = guest_user_id
        username = "Guest"
        display_name = "Guest"
    else:
        raise ValueError("A solo game response requires a player identity")
    state = (
        golf.prepare_state(solo_session.state)
        if solo_session.game_id == "golf"
        else solo_session.state
    )
    computer_id = -player_id
    computer_name = (
        f"Computer · {solo_session.difficulty.title()} · Level {solo_session.level}"
    )
    players = {
        str(player_id): username,
        str(computer_id): computer_name,
    }
    response = {
        "room_id": f"solo-{solo_session.id}",
        "solo_session_id": solo_session.id,
        "solo": True,
        "level": solo_session.level,
        "difficulty": solo_session.difficulty,
        "game_id": solo_session.game_id,
        "status": solo_session.status,
        "turn_started_at": state.get("turn_started_at") or solo_session.updated_at,
        "version": solo_session.version,
        "state": state,
        "players": players,
        "viewer": {
            "user_id": player_id,
            "is_turn": state["turn_user_id"] == player_id and solo_session.status == "active",
        },
    }
    if solo_session.game_id == "chess":
        response["players"] = {
            "white": username,
            "black": computer_name,
        }
        response["player_display_names"] = {
            "white": display_name,
            "black": computer_name,
        }
        response["viewer"]["side"] = "white"
        response["legal_moves"] = chess_game.legal_moves(state, player_id)
    elif solo_session.game_id == "ludo":
        viewer_player = next(
            player for player in state["players"] if player["user_id"] == player_id
        )
        response["players"] = {
            player["color"]: (
                username
                if player["user_id"] == player_id
                else computer_name
            )
            for player in state["players"]
        }
        response["viewer"]["color"] = viewer_player["color"]
        response["legal_moves"] = ludo.legal_moves(state, player_id)
        response["fairness"] = {"available": False, "solo": True, "rolls": []}
    elif solo_session.game_id == "whot":
        response["state"] = {
            "players": [
                {
                    "user_id": player["user_id"],
                    "card_count": len(player["hand"]),
                    "hand": player["hand"] if player["user_id"] == player_id else [],
                }
                for player in state["players"]
            ],
            "draw_pile_count": len(state["draw_pile"]),
            "discard_top": state["discard_pile"][-1],
            "current_suit": state["current_suit"],
            "turn_user_id": state["turn_user_id"],
            "status": state["status"],
            "winner_user_id": state["winner_user_id"],
            "last_result": state["last_result"],
            "pending_draw": whot.pending_draw_for(state, player_id),
            "rules": state.get("rules", whot.DEFAULT_RULES),
        }
        response["legal_moves"] = whot.legal_moves(state, player_id)
        response["can_draw"] = whot.can_draw(state, player_id)
    return response


@app.get("/solo/{game_id}/progress")
def get_solo_game_progress(
    game_id: str,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_solo_game(game_id)
    return _solo_game_progress(user.id, game_id, db)


@app.get("/solo/{game_id}/current")
def get_current_solo_game(
    game_id: str,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_solo_game(game_id)
    current = db.execute(
        select(
            models.SoloGameSession,
            func.coalesce(models.SoloGameProgress.highest_level, 1),
        )
        .outerjoin(
            models.SoloGameProgress,
            and_(
                models.SoloGameProgress.user_id == user.id,
                models.SoloGameProgress.game_id == game_id,
            ),
        )
        .where(
            models.SoloGameSession.user_id == user.id,
            models.SoloGameSession.game_id == game_id,
            models.SoloGameSession.status.in_(("active", "finished")),
        )
        .order_by(models.SoloGameSession.id.desc())
        .limit(1)
    ).first()
    if current:
        solo_session, highest_level = current
    else:
        solo_session = None
        highest_level = _solo_game_progress(user.id, game_id, db)["highest_level"]
    return {
        "session": (
            _solo_game_response(solo_session, user) if solo_session else None
        ),
        "progress": {
            "game_id": game_id,
            "highest_level": highest_level,
            "max_level": solo_games.MAX_LEVEL,
        },
    }


@app.post("/solo/{game_id}/sessions", status_code=201)
def start_solo_game(
    game_id: str,
    body: SoloGameStart,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_solo_game(game_id)
    progress = _solo_game_progress(user.id, game_id, db)
    if body.level > progress["highest_level"]:
        raise HTTPException(409, "Complete your currently unlocked level first")

    db.execute(
        update(models.SoloGameSession)
        .where(
            models.SoloGameSession.user_id == user.id,
            models.SoloGameSession.game_id == game_id,
            models.SoloGameSession.status == "active",
        )
        .values(status="abandoned", updated_at=models.now())
    )
    solo_session = models.SoloGameSession(
        user_id=user.id,
        game_id=game_id,
        level=body.level,
        difficulty=body.difficulty,
        state=solo_games.initial_state(game_id, user.id),
        status="active",
    )
    db.add(solo_session)
    db.commit()
    db.refresh(solo_session)
    return {
        "session": _solo_game_response(solo_session, user),
        "progress": progress,
    }


@app.post("/solo/{game_id}/sessions/{session_id}/actions")
def play_solo_game_action(
    game_id: str,
    session_id: int,
    body: SoloGameAction,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_solo_game(game_id)
    solo_session = db.scalar(
        select(models.SoloGameSession)
        .where(
            models.SoloGameSession.id == session_id,
            models.SoloGameSession.user_id == user.id,
            models.SoloGameSession.game_id == game_id,
        )
        .with_for_update()
    )
    if solo_session is None:
        raise HTTPException(404, "Solo game not found")
    if solo_session.status != "active":
        raise HTTPException(409, "This solo game has finished")
    if solo_session.state["turn_user_id"] != user.id:
        raise HTTPException(409, "It is not your turn")
    try:
        new_state = solo_games.apply_player_action(
            game_id,
            solo_session.state,
            user.id,
            solo_session.level,
            body.model_dump(exclude_none=True),
            solo_session.difficulty,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    if new_state["status"] == "active":
        new_state["turn_started_at"] = models.now().isoformat()

    new_version = solo_session.version + 1
    updated = db.execute(
        update(models.SoloGameSession)
        .where(
            models.SoloGameSession.id == solo_session.id,
            models.SoloGameSession.version == solo_session.version,
            models.SoloGameSession.status == "active",
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try again")

    if new_state["status"] == "finished" and solo_games.player_won(new_state, user.id):
        progress = db.scalar(
            select(models.SoloGameProgress)
            .where(
                models.SoloGameProgress.user_id == user.id,
                models.SoloGameProgress.game_id == game_id,
            )
            .with_for_update()
        )
        unlocked_level = min(
            solo_games.MAX_LEVEL,
            max(progress.highest_level if progress else 1, solo_session.level + 1),
        )
        if progress is None:
            db.add(
                models.SoloGameProgress(
                    user_id=user.id,
                    game_id=game_id,
                    highest_level=unlocked_level,
                )
            )
        elif unlocked_level > progress.highest_level:
            progress.highest_level = unlocked_level
            progress.updated_at = models.now()
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try again") from exc

    db.refresh(solo_session)
    return {
        "session": _solo_game_response(solo_session, user),
        "progress": _solo_game_progress(user.id, game_id, db),
    }


def _guest_solo_player_id(session_id: int) -> int:
    return 1_000_000_000 + session_id


def _guest_access_token_digest(access_token: str) -> str:
    return hashlib.sha256(access_token.encode("utf-8")).hexdigest()


@app.post("/solo/{game_id}/guest-sessions", status_code=201)
def start_guest_solo_game(
    game_id: str,
    body: SoloGameStart,
    db: Session = Depends(get_db),
):
    _require_solo_game(game_id)
    started_at = models.now()
    db.execute(
        delete(models.GuestSoloGameSession).where(
            models.GuestSoloGameSession.updated_at < started_at - timedelta(days=14)
        )
    )
    access_token = secrets.token_urlsafe(32)
    guest_session = models.GuestSoloGameSession(
        access_token_digest=_guest_access_token_digest(access_token),
        game_id=game_id,
        level=body.level,
        difficulty=body.difficulty,
        state={},
        status="active",
        version=0,
        created_at=started_at,
        updated_at=started_at,
    )
    db.add(guest_session)
    db.flush()
    guest_player_id = _guest_solo_player_id(guest_session.id)
    guest_session.state = solo_games.initial_state(game_id, guest_player_id)
    db.commit()
    db.refresh(guest_session)
    return {
        "session": _solo_game_response(
            guest_session,
            None,
            guest_user_id=guest_player_id,
        ),
        "progress": {
            "game_id": game_id,
            "highest_level": body.level,
            "max_level": solo_games.MAX_LEVEL,
        },
        "guest_token": access_token,
    }


@app.post("/solo/{game_id}/guest-sessions/{session_id}/actions")
def play_guest_solo_game_action(
    game_id: str,
    session_id: int,
    body: SoloGameAction,
    x_guest_token: str | None = Header(default=None, alias="X-Guest-Token"),
    db: Session = Depends(get_db),
):
    _require_solo_game(game_id)
    if not x_guest_token:
        raise HTTPException(401, "Guest game token required")
    guest_session = db.scalar(
        select(models.GuestSoloGameSession)
        .where(
            models.GuestSoloGameSession.id == session_id,
            models.GuestSoloGameSession.game_id == game_id,
            models.GuestSoloGameSession.access_token_digest
            == _guest_access_token_digest(x_guest_token),
        )
        .with_for_update()
    )
    if guest_session is None:
        raise HTTPException(404, "Guest game not found")
    last_active_at = guest_session.updated_at
    if last_active_at.tzinfo is None:
        last_active_at = last_active_at.replace(tzinfo=timezone.utc)
    if last_active_at < models.now() - timedelta(days=14):
        db.delete(guest_session)
        db.commit()
        raise HTTPException(410, "Guest game session expired. Start a new game to continue.")
    if guest_session.status != "active":
        raise HTTPException(409, "This solo game has finished")

    guest_player_id = _guest_solo_player_id(guest_session.id)
    if guest_session.state["turn_user_id"] != guest_player_id:
        raise HTTPException(409, "It is not your turn")
    try:
        new_state = solo_games.apply_player_action(
            game_id,
            guest_session.state,
            guest_player_id,
            guest_session.level,
            body.model_dump(exclude_none=True),
            guest_session.difficulty,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    if new_state["status"] == "active":
        new_state["turn_started_at"] = models.now().isoformat()
    new_version = guest_session.version + 1
    updated = db.execute(
        update(models.GuestSoloGameSession)
        .where(
            models.GuestSoloGameSession.id == guest_session.id,
            models.GuestSoloGameSession.version == guest_session.version,
            models.GuestSoloGameSession.status == "active",
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try again")

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try again") from exc

    db.refresh(guest_session)
    unlocked_level = guest_session.level
    if (
        guest_session.status == "finished"
        and solo_games.player_won(guest_session.state, guest_player_id)
    ):
        unlocked_level = min(solo_games.MAX_LEVEL, guest_session.level + 1)
    return {
        "session": _solo_game_response(
            guest_session,
            None,
            guest_user_id=guest_player_id,
        ),
        "progress": {
            "game_id": game_id,
            "highest_level": unlocked_level,
            "max_level": solo_games.MAX_LEVEL,
        },
    }


@app.get("/rooms")
def practice_rooms(
    cred: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
    session_cookie: str | None = Cookie(default=None, alias=AUTH_COOKIE_NAME),
):
    token = cred.credentials if cred else session_cookie
    viewer_id = read_token(token) if isinstance(token, str) else None
    if viewer_id is not None:
        viewer = db.get(models.User, viewer_id)
        token_version = read_token_version(token) if isinstance(token, str) else None
        if viewer is None or not viewer.is_active or token_version != viewer.auth_version:
            viewer_id = None
    rows = db.execute(
        select(
            models.PracticeRoom,
            models.User.username,
            func.count(models.PracticeRoomSeat.id),
            case(
                (models.PracticeRoom.game_id == "draughts", models.DraughtsGame.status),
                (models.PracticeRoom.game_id == "chess", models.ChessGame.status),
                (models.PracticeRoom.game_id == "golf", models.GolfGame.status),
                (models.PracticeRoom.game_id == "polo", models.PoloGame.status),
                (models.PracticeRoom.game_id == "snooker", models.SnookerGame.status),
                (models.PracticeRoom.game_id == "ludo", models.LudoGame.status),
                (models.PracticeRoom.game_id == "whot", models.WhotGame.status),
                else_=None,
            ),
            func.max(
                case(
                    (models.PracticeRoomSeat.user_id == viewer_id, 1),
                    else_=0,
                )
            ),
        )
        .join(models.User, models.User.id == models.PracticeRoom.host_user_id)
        .outerjoin(
            models.PracticeRoomSeat,
            and_(
                models.PracticeRoomSeat.room_id == models.PracticeRoom.id,
                models.PracticeRoomSeat.left_at.is_(None),
            ),
        )
        .outerjoin(models.DraughtsGame, models.DraughtsGame.room_id == models.PracticeRoom.id)
        .outerjoin(models.ChessGame, models.ChessGame.room_id == models.PracticeRoom.id)
        .outerjoin(models.GolfGame, models.GolfGame.room_id == models.PracticeRoom.id)
        .outerjoin(models.PoloGame, models.PoloGame.room_id == models.PracticeRoom.id)
        .outerjoin(models.SnookerGame, models.SnookerGame.room_id == models.PracticeRoom.id)
        .outerjoin(models.LudoGame, models.LudoGame.room_id == models.PracticeRoom.id)
        .outerjoin(models.WhotGame, models.WhotGame.room_id == models.PracticeRoom.id)
        .where(
            models.PracticeRoom.closed_at.is_(None),
        )
        .where(
            or_(
                models.PracticeRoom.is_public.is_(True),
                models.PracticeRoom.host_user_id == viewer_id,
                select(models.PracticeRoomSeat.id)
                .where(
                    models.PracticeRoomSeat.room_id == models.PracticeRoom.id,
                    models.PracticeRoomSeat.user_id == viewer_id,
                    models.PracticeRoomSeat.left_at.is_(None),
                )
                .correlate(models.PracticeRoom)
                .exists(),
            )
        )
        .group_by(
            models.PracticeRoom.id,
            models.User.username,
            models.DraughtsGame.status,
            models.ChessGame.status,
            models.GolfGame.status,
            models.PoloGame.status,
            models.SnookerGame.status,
            models.LudoGame.status,
            models.WhotGame.status,
        )
        .order_by(models.PracticeRoom.created_at.desc())
    ).all()

    active_user_ids_by_room: dict[int, list[int]] = {}
    if rows:
        for room_id, seat_user_id in db.execute(
            select(
                models.PracticeRoomSeat.room_id,
                models.PracticeRoomSeat.user_id,
            )
            .where(
                models.PracticeRoomSeat.room_id.in_([row[0].id for row in rows]),
                models.PracticeRoomSeat.left_at.is_(None),
            )
        ).all():
            active_user_ids_by_room.setdefault(room_id, []).append(seat_user_id)

    return [
        {
            "id": room.id,
            "game_id": room.game_id,
            "name": room.name,
            "host": host_username,
            "players": player_count,
            "max_players": room.max_players,
            "status": "full" if player_count >= room.max_players else "open",
            "game_status": game_status or "not_started",
            "viewer_is_seated": bool(viewer_is_seated),
            "viewer_is_host": room.host_user_id == viewer_id,
            "is_public": room.is_public,
            "stake_kobo": room.stake_kobo,
            "whot_rules": (
                _whot_rules_response(
                    room,
                    viewer_id,
                    active_user_ids_by_room.get(room.id, []),
                )
                if room.game_id == "whot"
                else None
            ),
        }
        for room, host_username, player_count, game_status, viewer_is_seated in rows
    ]


def _whot_rules_config(room: models.PracticeRoom) -> dict[str, bool]:
    stored = room.whot_rules or {}
    return {
        key: stored.get(key, default)
        for key, default in whot.DEFAULT_RULES.items()
    }


def _whot_rules_require_approval(room: models.PracticeRoom) -> bool:
    stored = room.whot_rules or {}
    return stored.get(
        "approval_required",
        _whot_rules_config(room) != whot.DEFAULT_RULES,
    )


def _whot_rules_response(
    room: models.PracticeRoom,
    viewer_id: int | None,
    player_ids: list[int],
) -> dict:
    config = _whot_rules_config(room)
    approved_user_ids = set((room.whot_rules or {}).get("approved_user_ids", []))
    approved_players = approved_user_ids.intersection(player_ids)
    return {
        **config,
        "approval_required": _whot_rules_require_approval(room),
        "approved_player_count": len(approved_players),
        "required_player_count": len(player_ids),
        "viewer_approved": viewer_id in approved_players,
    }


def _start_or_restart_room_game(
    db: Session,
    room: models.PracticeRoom,
    game_model: type,
    event_model: type,
    state: dict,
    payload: dict,
    game_fields: dict | None = None,
) -> None:
    game = db.scalar(
        select(game_model)
        .where(game_model.room_id == room.id)
        .with_for_update()
    )
    fields = game_fields or {}
    timestamp = models.now()
    if game is None:
        game = game_model(room_id=room.id, state=state, **fields)
        db.add(game)
        db.flush()
        sequence = 0
        event_type = "game_started"
    else:
        game.state = state
        game.status = state["status"]
        game.version += 1
        game.created_at = timestamp
        game.updated_at = timestamp
        for field, value in fields.items():
            setattr(game, field, value)
        sequence = game.version
        event_type = "game_restarted"

    db.add(
        event_model(
            game_id=game.id,
            sequence=sequence,
            actor_user_id=None,
            event_type=event_type,
            payload={**payload, "round_number": room.game_round},
            state=state,
        )
    )


def _start_room_game(
    db: Session,
    room: models.PracticeRoom,
    seats: list[models.PracticeRoomSeat] | None = None,
) -> None:
    if seats is None:
        seats = db.scalars(
            select(models.PracticeRoomSeat)
            .where(models.PracticeRoomSeat.room_id == room.id)
            .where(models.PracticeRoomSeat.left_at.is_(None))
            .order_by(models.PracticeRoomSeat.seat_number)
        ).all()
    player_ids = [seat.user_id for seat in seats]
    if room.game_id == "draughts":
        _start_or_restart_room_game(
            db,
            room,
            models.DraughtsGame,
            models.PracticeGameEvent,
            draughts.initial_state(player_ids[0], player_ids[1]),
            {"game_id": "draughts"},
            {"red_player_id": player_ids[0], "black_player_id": player_ids[1]},
        )
    elif room.game_id == "chess":
        _start_or_restart_room_game(
            db,
            room,
            models.ChessGame,
            models.ChessGameEvent,
            chess_game.initial_state(player_ids[0], player_ids[1]),
            {"game_id": "chess"},
            {"white_player_id": player_ids[0], "black_player_id": player_ids[1]},
        )
    elif room.game_id == "golf":
        _start_or_restart_room_game(
            db,
            room,
            models.GolfGame,
            models.GolfGameEvent,
            golf.initial_state(player_ids),
            {"game_id": "golf", "players": player_ids},
        )
    elif room.game_id == "polo":
        _start_or_restart_room_game(
            db,
            room,
            models.PoloGame,
            models.PoloGameEvent,
            polo.initial_state(player_ids),
            {"game_id": "polo", "teams": player_ids},
        )
    elif room.game_id == "snooker":
        _start_or_restart_room_game(
            db,
            room,
            models.SnookerGame,
            models.SnookerGameEvent,
            snooker.initial_match_state(player_ids),
            {"game_id": "snooker", "players": player_ids},
        )
    elif room.game_id == "football":
        _start_or_restart_room_game(
            db,
            room,
            models.FootballGame,
            models.FootballGameEvent,
            football_online.initial_state(player_ids[0], player_ids[1]),
            {"game_id": "football", "teams": player_ids},
            {
                "home_player_id": player_ids[0],
                "away_player_id": player_ids[1],
            },
        )
    elif room.game_id == "ludo":
        state = ludo.initial_state(player_ids)
        server_seed = fair_dice.new_server_seed()
        state["_fairness"] = {
            "server_seed": server_seed,
            "server_seed_hash": fair_dice.server_seed_commitment(server_seed),
        }
        _start_or_restart_room_game(
            db,
            room,
            models.LudoGame,
            models.LudoGameEvent,
            state,
            {
                "game_id": "ludo",
                "server_seed_hash": state["_fairness"]["server_seed_hash"],
            },
        )
    elif room.game_id == "whot":
        rules = _whot_rules_config(room)
        room.whot_rules = {
            **rules,
            "approval_required": False,
            "approved_user_ids": player_ids,
        }
        _start_or_restart_room_game(
            db,
            room,
            models.WhotGame,
            models.WhotGameEvent,
            whot.initial_state(player_ids, rules=rules),
            {"game_id": "whot", "rules": rules},
        )
    else:
        raise HTTPException(422, "This practice game cannot be restarted")


def _wallet_balance(db: Session, user_id: int, account: str = "available") -> int:
    return db.scalar(
        select(func.coalesce(func.sum(models.LedgerEntry.amount), 0)).where(
            models.LedgerEntry.user_id == user_id,
            models.LedgerEntry.account == account,
        )
    ) or 0


def _move_wallet_funds(
    db: Session,
    user_id: int,
    amount_kobo: int,
    source: str,
    destination: str,
    reference: str,
) -> None:
    db.add_all([
        models.LedgerEntry(
            user_id=user_id,
            account=source,
            amount=-amount_kobo,
            ref=reference,
        ),
        models.LedgerEntry(
            user_id=user_id,
            account=destination,
            amount=amount_kobo,
            ref=reference,
        ),
    ])


def _escrow_practice_room_stakes(db: Session, room: models.PracticeRoom) -> None:
    if room.stake_kobo <= 0:
        return
    seats = db.scalars(
        select(models.PracticeRoomSeat)
        .where(models.PracticeRoomSeat.room_id == room.id)
        .where(models.PracticeRoomSeat.left_at.is_(None))
        .order_by(models.PracticeRoomSeat.user_id)
        .with_for_update()
    ).all()
    player_ids = [seat.user_id for seat in seats]
    db.scalars(
        select(models.User)
        .where(models.User.id.in_(player_ids))
        .order_by(models.User.id)
        .with_for_update()
    ).all()
    for seat in seats:
        balance = _wallet_balance(db, seat.user_id)
        if balance < room.stake_kobo:
            player = db.get(models.User, seat.user_id)
            name = player.username if player else "A player"
            raise HTTPException(
                409,
                f"{name} does not have enough available NGN to cover the room stake",
            )
    for seat in seats:
        _move_wallet_funds(
            db,
            seat.user_id,
            room.stake_kobo,
            "available",
            "locked",
            f"match:{room.id}:{room.game_round}:stake",
        )


def _start_whot_room_if_ready(
    db: Session,
    room: models.PracticeRoom,
    seats: list[models.PracticeRoomSeat] | None = None,
) -> bool:
    if seats is None:
        seats = db.scalars(
            select(models.PracticeRoomSeat)
            .where(
                models.PracticeRoomSeat.room_id == room.id,
                models.PracticeRoomSeat.left_at.is_(None),
            )
            .order_by(models.PracticeRoomSeat.seat_number)
        ).all()
    player_ids = [seat.user_id for seat in seats]
    if len(player_ids) < 2:
        return False

    approved_user_ids = set((room.whot_rules or {}).get("approved_user_ids", []))
    if (
        _whot_rules_require_approval(room)
        and not set(player_ids).issubset(approved_user_ids)
    ):
        return False

    room.whot_rules = {
        **_whot_rules_config(room),
        "approval_required": False,
        "approved_user_ids": player_ids,
    }
    _escrow_practice_room_stakes(db, room)
    _start_room_game(db, room, seats)
    db.execute(
        update(models.PracticeRoomInvitation)
        .where(
            models.PracticeRoomInvitation.room_id == room.id,
            models.PracticeRoomInvitation.status == "pending",
        )
        .values(status="expired", responded_at=models.now())
    )
    return True


def _settle_practice_match(
    db: Session,
    room_id: int,
    state: dict,
) -> None:
    if state.get("status") != "finished":
        return
    room = db.get(models.PracticeRoom, room_id)
    if room is None or room.stake_kobo <= 0:
        return
    settlement = db.scalar(
        select(models.PracticeMatchRoundSettlement).where(
            models.PracticeMatchRoundSettlement.room_id == room_id,
            models.PracticeMatchRoundSettlement.round_number == room.game_round,
        )
    )
    if settlement is not None:
        return
    seats = db.scalars(
        select(models.PracticeRoomSeat)
        .where(models.PracticeRoomSeat.room_id == room_id)
        .where(
            or_(
                models.PracticeRoomSeat.left_at.is_(None),
                models.PracticeRoomSeat.left_round == room.game_round,
            )
        )
        .order_by(models.PracticeRoomSeat.seat_number)
        .with_for_update()
    ).all()
    player_ids = [seat.user_id for seat in seats]
    winners = state.get("winner_user_ids")
    if winners is None:
        winner = state.get("winner_user_id")
        winners = [] if winner is None else [winner]
    winning_ids = set(winners).intersection(player_ids)
    pot = room.stake_kobo * len(player_ids)
    commission = 0
    payouts: dict[int, int] = {}
    if len(winning_ids) == 1 and len(player_ids) > 1:
        winner_id = next(iter(winning_ids))
        commission = (room.stake_kobo * (len(player_ids) - 1)) // 10
        payouts[winner_id] = pot - commission
    else:
        payouts = {player_id: room.stake_kobo for player_id in player_ids}

    settlement = models.PracticeMatchRoundSettlement(
        room_id=room_id,
        round_number=room.game_round,
        total_pot_kobo=pot,
        commission_kobo=commission,
        status="settled",
    )
    db.add(settlement)
    for player_id in player_ids:
        db.add(
            models.LedgerEntry(
                user_id=player_id,
                account="locked",
                amount=-room.stake_kobo,
                ref=f"match:{room_id}:{room.game_round}:settlement",
            )
        )
    for player_id, payout in payouts.items():
        db.add(
            models.LedgerEntry(
                user_id=player_id,
                account="available",
                amount=payout,
                ref=f"match:{room_id}:{room.game_round}:payout",
            )
        )


def _refund_practice_match_stakes(
    db: Session,
    room: models.PracticeRoom,
    seats: list[models.PracticeRoomSeat],
) -> None:
    if room.stake_kobo <= 0:
        return
    settlement = db.scalar(
        select(models.PracticeMatchRoundSettlement).where(
            models.PracticeMatchRoundSettlement.room_id == room.id,
            models.PracticeMatchRoundSettlement.round_number == room.game_round,
        )
    )
    if settlement is not None:
        raise HTTPException(409, "This match stake has already been settled")

    round_seats = db.scalars(
        select(models.PracticeRoomSeat)
        .where(
            models.PracticeRoomSeat.room_id == room.id,
            or_(
                models.PracticeRoomSeat.left_at.is_(None),
                models.PracticeRoomSeat.left_round == room.game_round,
            ),
        )
        .order_by(models.PracticeRoomSeat.seat_number)
        .with_for_update()
    ).all()
    if not round_seats:
        round_seats = seats

    total_pot = room.stake_kobo * len(round_seats)
    db.add(
        models.PracticeMatchRoundSettlement(
            room_id=room.id,
            round_number=room.game_round,
            total_pot_kobo=total_pot,
            commission_kobo=0,
            status="refunded",
        )
    )
    for seat in round_seats:
        db.add(
            models.LedgerEntry(
                user_id=seat.user_id,
                account="locked",
                amount=-room.stake_kobo,
                ref=f"match:{room.id}:{room.game_round}:refund",
            )
        )
        db.add(
            models.LedgerEntry(
                user_id=seat.user_id,
                account="available",
                amount=room.stake_kobo,
                ref=f"match:{room.id}:{room.game_round}:refund",
            )
        )


@app.post("/rooms", status_code=201)
def create_practice_room(
    body: PracticeRoomCreate,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    limits = GAME_PLAYER_LIMITS.get(body.game_id)
    if not limits:
        raise HTTPException(422, "Select a supported game")
    if body.game_id not in PLAYABLE_GAME_IDS:
        raise HTTPException(422, "This game is not playable in practice rooms yet")
    if len(body.name.strip()) < 3 or len(body.name.strip()) > 40:
        raise HTTPException(422, "Room name must be 3-40 characters")
    if not limits[0] <= body.max_players <= limits[1]:
        raise HTTPException(
            422, f"{body.game_id.title()} rooms support {limits[0]}-{limits[1]} players"
        )
    if 0 < body.stake_kobo < 100:
        raise HTTPException(422, "A room stake must be at least NGN 1.00 per player")
    if body.game_id == "football" and body.stake_kobo:
        raise HTTPException(422, "Online football rooms are free practice matches")
    if body.stake_kobo and body.max_players < 2:
        raise HTTPException(422, "A wagered room must have at least two players")
    if body.stake_kobo and _wallet_balance(db, user.id) < body.stake_kobo:
        raise HTTPException(422, "Your available NGN balance is too low to host this room")
    if body.whot_rules is not None and body.game_id != "whot":
        raise HTTPException(422, "Whot rules can only be set for a Whot room")

    whot_config = (
        body.whot_rules.model_dump()
        if body.whot_rules is not None
        else whot.DEFAULT_RULES.copy()
    )
    room = models.PracticeRoom(
        game_id=body.game_id,
        name=body.name.strip(),
        host_user_id=user.id,
        max_players=body.max_players,
        is_public=body.is_public,
        stake_kobo=body.stake_kobo,
        whot_rules=(
            {
                **whot_config,
                "approval_required": whot_config != whot.DEFAULT_RULES,
                "approved_user_ids": [user.id],
            }
            if body.game_id == "whot"
            else None
        ),
    )
    db.add(room)
    db.flush()
    db.add(
        models.PracticeRoomSeat(
            room_id=room.id,
            user_id=user.id,
            seat_number=1,
        )
    )
    db.commit()
    return {
        "id": room.id,
        "name": room.name,
        "game_id": room.game_id,
        "is_public": room.is_public,
        "stake_kobo": room.stake_kobo,
        "whot_rules": (
            _whot_rules_response(room, user.id, [user.id])
            if room.game_id == "whot"
            else None
        ),
    }


@app.delete("/rooms/{room_id}")
async def delete_practice_room(
    room_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.scalar(
        select(models.PracticeRoom)
        .where(models.PracticeRoom.id == room_id)
        .with_for_update()
    )
    if room is None or room.closed_at is not None:
        raise HTTPException(404, "Practice room not found")
    if room.host_user_id != user.id:
        raise HTTPException(403, "Only the room host can delete this room")

    game_model = HISTORICAL_GAME_MODELS[room.game_id]
    game = db.scalar(
        select(game_model)
        .where(game_model.room_id == room.id)
        .with_for_update()
    )
    if game is not None and game.status == "active":
        raise HTTPException(409, "An active game cannot be deleted")

    room.closed_at = models.now()
    db.execute(
        update(models.PracticeRoomInvitation)
        .where(
            models.PracticeRoomInvitation.room_id == room.id,
            models.PracticeRoomInvitation.status == "pending",
        )
        .values(status="expired", responded_at=models.now())
    )
    db.commit()
    await room_updates.publish(room.id, game.version if game is not None else 0)
    return {"room_id": room.id, "deleted": True}


@app.patch("/rooms/{room_id}/stake")
async def update_practice_room_stake(
    room_id: int,
    body: PracticeRoomStakeUpdate,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.scalar(
        select(models.PracticeRoom)
        .where(models.PracticeRoom.id == room_id)
        .with_for_update()
    )
    if room is None:
        raise HTTPException(404, "Practice room not found")
    if room.host_user_id != user.id:
        raise HTTPException(403, "Only the room host can change its stake")

    game_model = HISTORICAL_GAME_MODELS[room.game_id]
    game_status = db.scalar(
        select(game_model.status).where(game_model.room_id == room.id)
    )
    if game_status is not None:
        raise HTTPException(409, "The room stake cannot be changed after the game starts")
    if 0 < body.stake_kobo < 100:
        raise HTTPException(422, "A room stake must be at least NGN 1.00 per player")
    if room.game_id == "football" and body.stake_kobo:
        raise HTTPException(422, "Online football rooms are free practice matches")
    if body.stake_kobo and _wallet_balance(db, user.id) < body.stake_kobo:
        raise HTTPException(422, "Your available NGN balance is too low to cover this room stake")

    room.stake_kobo = body.stake_kobo
    db.commit()
    await room_updates.publish(room.id, 0)
    return {"room_id": room.id, "stake_kobo": room.stake_kobo}


def _game_state_player_ids(state: dict) -> list[int]:
    player_ids = set()

    def collect(value: Any, key: str | None = None) -> None:
        if isinstance(value, dict):
            for child_key, child_value in value.items():
                if child_key == "user_id" or child_key.endswith("_player_id"):
                    if isinstance(child_value, int):
                        player_ids.add(child_value)
                elif child_key == "winner_user_ids" and isinstance(child_value, list):
                    player_ids.update(
                        item for item in child_value if isinstance(item, int)
                    )
                else:
                    collect(child_value, child_key)
        elif isinstance(value, list):
            for item in value:
                collect(item, key)

    collect(state)
    if isinstance(state.get("turn_user_id"), int):
        player_ids.add(state["turn_user_id"])
    return sorted(player_ids)


def _replace_player_identity(value: Any, old_user_id: int, new_user_id: int) -> Any:
    if isinstance(value, dict):
        replaced = {}
        for key, child in value.items():
            if (
                (key == "user_id" or key.endswith("_user_id") or key.endswith("_player_id"))
                and child == old_user_id
            ):
                replaced[key] = new_user_id
            elif key == "winner_user_ids" and isinstance(child, list):
                replaced[key] = [
                    new_user_id if item == old_user_id else item for item in child
                ]
            else:
                replaced[key] = _replace_player_identity(
                    child, old_user_id, new_user_id
                )
        return replaced
    if isinstance(value, list):
        return [
            _replace_player_identity(item, old_user_id, new_user_id)
            for item in value
        ]
    return value


def _replace_room_game_player(
    db: Session,
    room: models.PracticeRoom,
    game: Any,
    old_user_id: int,
    new_user_id: int,
) -> None:
    if old_user_id not in _game_state_player_ids(game.state):
        raise HTTPException(409, "The departed player is no longer in this match")
    game.state = _replace_player_identity(game.state, old_user_id, new_user_id)
    for field in (
        "red_player_id", "black_player_id", "white_player_id",
        "home_player_id", "away_player_id",
    ):
        if getattr(game, field, None) == old_user_id:
            setattr(game, field, new_user_id)
    game.version += 1
    game.updated_at = models.now()
    event_model = PRACTICE_GAME_EVENT_MODELS[room.game_id]
    db.add(
        event_model(
            game_id=game.id,
            sequence=game.version,
            actor_user_id=new_user_id,
            event_type="player_replaced",
            payload={
                "departed_user_id": old_user_id,
                "replacement_user_id": new_user_id,
                "round_number": room.game_round,
            },
            state=game.state,
        )
    )


def _join_room_for_user(
    room_id: int,
    user: models.User,
    db: Session,
    invitation: models.PracticeRoomInvitation | None = None,
) -> dict:
    room = db.scalar(
        select(models.PracticeRoom)
        .where(models.PracticeRoom.id == room_id)
        .with_for_update()
    )
    if not room:
        raise HTTPException(404, "Practice room not found")
    if room.closed_at is not None:
        raise HTTPException(409, "This practice room is closed")

    if invitation is not None and (
        invitation.room_id != room.id
        or invitation.invited_user_id != user.id
        or invitation.status != "pending"
        or invitation.invited_by_user_id != room.host_user_id
    ):
        raise HTTPException(404, "Room invitation not found")

    pending_invitation = invitation or db.scalar(
        select(models.PracticeRoomInvitation).where(
            models.PracticeRoomInvitation.room_id == room.id,
            models.PracticeRoomInvitation.invited_user_id == user.id,
            models.PracticeRoomInvitation.status == "pending",
        )
    )
    if (
        pending_invitation is not None
        and pending_invitation.invited_by_user_id != room.host_user_id
    ):
        raise HTTPException(409, "The room owner changed; request a new invitation")
    if (
        room.host_user_id != user.id
        and not room.is_public
        and pending_invitation is None
    ):
        raise HTTPException(403, "You need an invitation to join this private room")

    existing_seat = db.scalar(
        select(models.PracticeRoomSeat).where(
            models.PracticeRoomSeat.room_id == room.id,
            models.PracticeRoomSeat.user_id == user.id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
    )
    if existing_seat:
        raise HTTPException(409, "You are already in this room")

    game_model = HISTORICAL_GAME_MODELS[room.game_id]
    game_status = db.scalar(
        select(game_model.status).where(game_model.room_id == room.id)
    )
    if game_status == "active" and (
        room.stake_kobo > 0 or pending_invitation is None
    ):
        raise HTTPException(
            409,
            "An active game can only accept an owner-invited replacement in a free room",
        )
    if game_status == "finished" and pending_invitation is None:
        raise HTTPException(409, "The room owner must invite you to join the next match")
    if game_status not in (None, "active", "finished"):
        raise HTTPException(409, "This practice game cannot accept players")

    player_count = db.scalar(
        select(func.count(models.PracticeRoomSeat.id)).where(
            models.PracticeRoomSeat.room_id == room.id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
    )
    if game_status != "active" and player_count >= room.max_players:
        raise HTTPException(409, "This practice room is full")

    replacement_seat = None
    if game_status == "active":
        game = db.scalar(
            select(game_model)
            .where(game_model.room_id == room.id)
            .with_for_update()
        )
        active_player_ids = set(_game_state_player_ids(game.state))
        active_seat_ids = set(
            db.scalars(
                select(models.PracticeRoomSeat.user_id).where(
                    models.PracticeRoomSeat.room_id == room.id,
                    models.PracticeRoomSeat.left_at.is_(None),
                )
            ).all()
        )
        vacant_player_ids = active_player_ids - active_seat_ids
        if not vacant_player_ids:
            raise HTTPException(409, "A player must leave before a replacement can join")
        replacement_seat = db.scalar(
            select(models.PracticeRoomSeat)
            .where(
                models.PracticeRoomSeat.room_id == room.id,
                models.PracticeRoomSeat.user_id.in_(vacant_player_ids),
                models.PracticeRoomSeat.left_at.is_not(None),
            )
            .order_by(models.PracticeRoomSeat.seat_number)
            .with_for_update()
        )
        if replacement_seat is None:
            raise HTTPException(409, "The vacant player seat could not be found")
        _replace_room_game_player(
            db,
            room,
            game,
            replacement_seat.user_id,
            user.id,
        )

    if pending_invitation is not None:
        pending_invitation.status = "accepted"
        pending_invitation.responded_at = models.now()
    if replacement_seat is not None:
        db.add(
            models.PracticeRoomSeat(
                room_id=room.id,
                user_id=user.id,
                seat_number=replacement_seat.seat_number,
            )
        )
    else:
        open_numbers = set(
            db.scalars(
                select(models.PracticeRoomSeat.seat_number).where(
                    models.PracticeRoomSeat.room_id == room.id,
                    models.PracticeRoomSeat.left_at.is_(None),
                )
            ).all()
        )
        seat_number = next(
            number
            for number in range(1, room.max_players + 1)
            if number not in open_numbers
        )
        db.add(
            models.PracticeRoomSeat(
                room_id=room.id,
                user_id=user.id,
                seat_number=seat_number,
            )
        )
    db.flush()
    player_total = player_count if replacement_seat is not None else player_count + 1
    game_should_start = game_status == "active"
    if game_status is None and player_total >= 2:
        try:
            if room.game_id == "whot":
                game_should_start = _start_whot_room_if_ready(db, room)
            else:
                game_should_start = True
                _escrow_practice_room_stakes(db, room)
                _start_room_game(db, room)
                db.execute(
                    update(models.PracticeRoomInvitation)
                    .where(
                        models.PracticeRoomInvitation.room_id == room.id,
                        models.PracticeRoomInvitation.status == "pending",
                    )
                    .values(status="expired", responded_at=models.now())
                )
        except HTTPException:
            db.rollback()
            raise
    rules_pending = (
        game_status is None
        and room.game_id == "whot"
        and player_total >= 2
        and not game_should_start
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Room changed while joining; refresh and try again") from exc
    return {
        "room_id": room.id,
        "players": player_total,
        "max_players": room.max_players,
        "game_started": game_should_start,
        "replacement": replacement_seat is not None,
        "rules_pending": rules_pending,
    }


@app.post("/rooms/{room_id}/join")
async def join_practice_room(
    room_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    result = _join_room_for_user(room_id, user, db)
    await room_updates.publish(room_id, 0)
    return result


@app.patch("/rooms/{room_id}/whot-rules")
async def update_practice_room_whot_rules(
    room_id: int,
    body: WhotRulesSubmission,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.scalar(
        select(models.PracticeRoom)
        .where(models.PracticeRoom.id == room_id)
        .with_for_update()
    )
    if room is None:
        raise HTTPException(404, "Practice room not found")
    if room.game_id != "whot":
        raise HTTPException(409, "This practice room is not a Whot game")
    if room.host_user_id != user.id:
        raise HTTPException(403, "Only the room owner can propose Whot rules")
    game = db.scalar(
        select(models.WhotGame).where(models.WhotGame.room_id == room_id)
    )
    if game is not None:
        raise HTTPException(409, "Whot rules cannot be changed after the game starts")

    new_config = body.model_dump()
    approval_required = (
        _whot_rules_require_approval(room)
        or _whot_rules_config(room) != new_config
    )
    room.whot_rules = {
        **new_config,
        "approval_required": approval_required,
        "approved_user_ids": [user.id],
    }
    seats = db.scalars(
        select(models.PracticeRoomSeat)
        .where(
            models.PracticeRoomSeat.room_id == room_id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
        .order_by(models.PracticeRoomSeat.seat_number)
    ).all()
    try:
        game_started = _start_whot_room_if_ready(db, room, seats)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The Whot room changed; refresh and try again") from exc
    response = _whot_rules_response(room, user.id, [seat.user_id for seat in seats])
    await room_updates.publish(room_id, 0)
    return {**response, "game_started": game_started}


@app.post("/rooms/{room_id}/whot-rules/approve")
async def approve_practice_room_whot_rules(
    room_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.scalar(
        select(models.PracticeRoom)
        .where(models.PracticeRoom.id == room_id)
        .with_for_update()
    )
    if room is None:
        raise HTTPException(404, "Practice room not found")
    if room.game_id != "whot":
        raise HTTPException(409, "This practice room is not a Whot game")
    seats = db.scalars(
        select(models.PracticeRoomSeat)
        .where(
            models.PracticeRoomSeat.room_id == room_id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
        .order_by(models.PracticeRoomSeat.seat_number)
        .with_for_update()
    ).all()
    player_ids = [seat.user_id for seat in seats]
    if user.id not in player_ids:
        raise HTTPException(403, "You are not a player in this room")
    game = db.scalar(
        select(models.WhotGame)
        .where(models.WhotGame.room_id == room_id)
        .with_for_update()
    )
    if game is not None:
        raise HTTPException(409, "The Whot game has already started")
    if len(player_ids) < 2:
        raise HTTPException(409, "At least two players must join before agreeing")

    proposal = room.whot_rules or {
        **whot.DEFAULT_RULES,
        "approved_user_ids": [room.host_user_id],
    }
    approved_user_ids = set(proposal.get("approved_user_ids", []))
    approved_user_ids.add(user.id)
    room.whot_rules = {
        **_whot_rules_config(room),
        "approval_required": _whot_rules_require_approval(room),
        "approved_user_ids": sorted(approved_user_ids),
    }
    try:
        game_started = _start_whot_room_if_ready(db, room, seats)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The Whot room changed; refresh and try again") from exc
    response = {
        "room_id": room_id,
        "game_started": game_started,
        "whot_rules": _whot_rules_response(room, user.id, player_ids),
    }
    await room_updates.publish(room_id, 0)
    return response


def _remove_departing_multiplayer_player(
    game_id: str,
    state: dict,
    user_id: int,
) -> dict:
    next_state = deepcopy(state)
    if game_id == "whot":
        departed = next(
            (player for player in next_state["players"] if player["user_id"] == user_id),
            None,
        )
        if departed is None:
            raise HTTPException(409, "The departing player is not in this match")
        next_state["draw_pile"].extend(departed["hand"])
        next_state["players"].remove(departed)
        if next_state["turn_user_id"] == user_id:
            next_state["turn_user_id"] = next_state["players"][0]["user_id"]
    elif game_id == "ludo":
        players = next_state["players"]
        departed_index = next(
            (index for index, player in enumerate(players) if player["user_id"] == user_id),
            None,
        )
        if departed_index is None:
            raise HTTPException(409, "The departing player is not in this match")
        players.pop(departed_index)
        if next_state["turn_user_id"] == user_id:
            next_state["turn_user_id"] = players[departed_index % len(players)]["user_id"]
    elif game_id == "golf":
        try:
            next_state = golf.remove_player(next_state, user_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    elif game_id == "football":
        if user_id not in (next_state["home_player_id"], next_state["away_player_id"]):
            raise HTTPException(409, "The departing player is not in this match")
        winner_id = (
            next_state["away_player_id"]
            if user_id == next_state["home_player_id"]
            else next_state["home_player_id"]
        )
        next_state["status"] = "finished"
        next_state["finished"] = True
        next_state["phase"] = "full-time"
        next_state["winner_user_ids"] = [winner_id]
        next_state["controls"] = {
            "home": {"x": 0.0, "y": 0.0},
            "away": {"x": 0.0, "y": 0.0},
        }
    else:
        raise HTTPException(409, "This game does not support a multiplayer departure")
    return next_state


@app.post("/rooms/{room_id}/leave")
async def leave_practice_room(
    room_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.scalar(
        select(models.PracticeRoom)
        .where(models.PracticeRoom.id == room_id)
        .with_for_update()
    )
    if room is None or room.closed_at is not None:
        raise HTTPException(404, "Practice room not found")
    seat = db.scalar(
        select(models.PracticeRoomSeat)
        .where(
            models.PracticeRoomSeat.room_id == room_id,
            models.PracticeRoomSeat.user_id == user.id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
        .with_for_update()
    )
    if seat is None:
        raise HTTPException(403, "You are not an active player in this room")

    active_seats = db.scalars(
        select(models.PracticeRoomSeat)
        .where(
            models.PracticeRoomSeat.room_id == room_id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
        .order_by(models.PracticeRoomSeat.seat_number)
        .with_for_update()
    ).all()
    game_model = HISTORICAL_GAME_MODELS[room.game_id]
    game = db.scalar(
        select(game_model)
        .where(game_model.room_id == room.id)
        .with_for_update()
    )
    settlement_response = "left"
    seat.left_at = models.now()
    seat.left_round = (
        room.game_round if game is not None and game.status == "active" else None
    )
    db.flush()
    if game is not None and game.status == "active":
        if room.stake_kobo > 0 and len(active_seats) == 2:
            winner_id = next(
                active_seat.user_id
                for active_seat in active_seats
                if active_seat.user_id != user.id
            )
            next_state = deepcopy(game.state)
            next_state["status"] = "finished"
            next_state["turn_user_id"] = None
            if "winner_user_ids" in next_state:
                next_state["winner_user_ids"] = [winner_id]
            else:
                next_state["winner_user_id"] = winner_id
            game.state = next_state
            game.status = "finished"
            game.version += 1
            game.updated_at = models.now()
            db.add(
                PRACTICE_GAME_EVENT_MODELS[room.game_id](
                    game_id=game.id,
                    sequence=game.version,
                    actor_user_id=user.id,
                    event_type="player_forfeited",
                    payload={
                        "departed_user_id": user.id,
                        "winner_user_id": winner_id,
                        "round_number": room.game_round,
                    },
                    state=next_state,
                )
            )
            _settle_practice_match(db, room.id, next_state)
            settlement_response = "forfeited"
        elif room.stake_kobo > 0 and len(active_seats) > 2:
            next_state = _remove_departing_multiplayer_player(
                room.game_id,
                game.state,
                user.id,
            )
            game.state = next_state
            game.status = next_state["status"]
            game.version += 1
            game.updated_at = models.now()
            db.add(
                PRACTICE_GAME_EVENT_MODELS[room.game_id](
                    game_id=game.id,
                    sequence=game.version,
                    actor_user_id=user.id,
                    event_type="player_departed",
                    payload={
                        "departed_user_id": user.id,
                        "round_number": room.game_round,
                        "replacement_allowed": False,
                    },
                    state=next_state,
                )
            )
            if next_state["status"] == "finished":
                _settle_practice_match(db, room.id, next_state)
            settlement_response = "continued_without_replacement"

    room.game_restart = None
    remaining_seats = [active_seat for active_seat in active_seats if active_seat.id != seat.id]
    if room.host_user_id == user.id:
        if remaining_seats:
            room.host_user_id = remaining_seats[0].user_id
            db.execute(
                update(models.PracticeRoomInvitation)
                .where(
                    models.PracticeRoomInvitation.room_id == room.id,
                    models.PracticeRoomInvitation.status == "pending",
                )
                .values(status="expired", responded_at=models.now())
            )
        else:
            room.closed_at = models.now()
    db.commit()
    await room_updates.publish(room_id, game.version if game is not None else 0)
    return {
        "room_id": room_id,
        "status": settlement_response,
        "closed": room.closed_at is not None,
        "host_user_id": room.host_user_id,
    }


@app.post("/rooms/{room_id}/invitations", status_code=201)
def invite_player_to_practice_room(
    room_id: int,
    body: PracticeRoomInvitationCreate,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.get(models.PracticeRoom, room_id)
    if room is None:
        raise HTTPException(404, "Practice room not found")
    if room.closed_at is not None:
        raise HTTPException(409, "This practice room is closed")
    if room.host_user_id != user.id:
        raise HTTPException(403, "Only the room host can invite players")

    game_model = HISTORICAL_GAME_MODELS[room.game_id]
    game_status = db.scalar(
        select(game_model.status).where(game_model.room_id == room.id)
    )
    if game_status == "active" and room.stake_kobo > 0:
        raise HTTPException(
            409,
            "Replacement invitations are only available during free active games",
        )
    if game_status not in (None, "active", "finished"):
        raise HTTPException(409, "This practice game cannot accept players")

    player_count = db.scalar(
        select(func.count(models.PracticeRoomSeat.id)).where(
            models.PracticeRoomSeat.room_id == room.id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
    ) or 0
    if game_status != "active" and player_count >= room.max_players:
        raise HTTPException(409, "This practice room is full")

    username = body.username.strip().lower()
    invited_user = db.scalar(
        select(models.User).where(func.lower(models.User.username) == username)
    )
    if invited_user is None:
        raise HTTPException(404, "No user found with that username")
    if invited_user.id == user.id:
        raise HTTPException(422, "You cannot invite yourself")
    if db.scalar(
        select(models.PracticeRoomSeat.id).where(
            models.PracticeRoomSeat.room_id == room.id,
            models.PracticeRoomSeat.user_id == invited_user.id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
    ):
        raise HTTPException(409, "That player is already in this room")

    invitation = db.scalar(
        select(models.PracticeRoomInvitation)
        .where(
            models.PracticeRoomInvitation.room_id == room.id,
            models.PracticeRoomInvitation.invited_user_id == invited_user.id,
        )
        .with_for_update()
    )
    if invitation is not None and invitation.status == "pending":
        return {
            "id": invitation.id,
            "room_id": room.id,
            "username": invited_user.username,
            "status": invitation.status,
        }
    if invitation is None:
        invitation = models.PracticeRoomInvitation(
            room_id=room.id,
            invited_by_user_id=user.id,
            invited_user_id=invited_user.id,
        )
        db.add(invitation)
    else:
        invitation.invited_by_user_id = user.id
        invitation.status = "pending"
        invitation.created_at = models.now()
        invitation.responded_at = None
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The invitation changed; refresh and try again") from exc
    db.refresh(invitation)
    return {
        "id": invitation.id,
        "room_id": room.id,
        "username": invited_user.username,
        "status": invitation.status,
    }


@app.get("/room-invitations")
def get_room_invitations(
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        select(
            models.PracticeRoomInvitation,
            models.User.username,
            models.PracticeRoom,
            select(func.count(models.PracticeRoomSeat.id))
            .where(
                models.PracticeRoomSeat.room_id == models.PracticeRoom.id,
                models.PracticeRoomSeat.left_at.is_(None),
            )
            .scalar_subquery(),
        )
        .join(
            models.User,
            models.User.id == models.PracticeRoomInvitation.invited_by_user_id,
        )
        .join(
            models.PracticeRoom,
            models.PracticeRoom.id == models.PracticeRoomInvitation.room_id,
        )
        .where(
            models.PracticeRoomInvitation.invited_user_id == user.id,
            models.PracticeRoomInvitation.status == "pending",
            models.PracticeRoom.closed_at.is_(None),
        )
        .order_by(models.PracticeRoomInvitation.created_at.desc())
        .limit(50)
    ).all()
    return [
        {
            "id": invitation.id,
            "room_id": room.id,
            "room_name": room.name,
            "game_id": room.game_id,
            "invited_by": invited_by,
            "players": player_count,
            "max_players": room.max_players,
            "stake_kobo": room.stake_kobo,
            "created_at": invitation.created_at,
        }
        for invitation, invited_by, room, player_count in rows
    ]


@app.post("/room-invitations/{invitation_id}/accept")
async def accept_room_invitation(
    invitation_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    invitation = db.get(models.PracticeRoomInvitation, invitation_id)
    if (
        invitation is None
        or invitation.invited_user_id != user.id
        or invitation.status != "pending"
    ):
        raise HTTPException(404, "Room invitation not found")
    result = _join_room_for_user(
        invitation.room_id,
        user,
        db,
        invitation=invitation,
    )
    await room_updates.publish(result["room_id"], 0)
    return result


@app.post("/room-invitations/{invitation_id}/decline")
def decline_room_invitation(
    invitation_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    invitation = db.get(models.PracticeRoomInvitation, invitation_id)
    if (
        invitation is None
        or invitation.invited_user_id != user.id
        or invitation.status != "pending"
    ):
        raise HTTPException(404, "Room invitation not found")
    invitation.status = "declined"
    invitation.responded_at = models.now()
    db.commit()
    return {"id": invitation.id, "status": invitation.status}


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _completed_historical_records(db: Session) -> list[dict]:
    game_history = [
        select(
            literal(game_id).label("game_id"),
            game_model.id.label("source_game_id"),
            game_model.room_id.label("source_room_id"),
            game_model.state.label("state"),
            game_model.updated_at.label("updated_at"),
        )
        .where(game_model.status == "finished")
        .order_by(game_model.updated_at.desc())
        .limit(1000)
        .subquery(f"{game_id}_history")
        for game_id, game_model in HISTORICAL_GAME_MODELS.items()
        if game_id != "football"
    ]
    historical_games = db.execute(
        union_all(*(select(history) for history in game_history))
    ).mappings().all()
    room_ids = {game["source_room_id"] for game in historical_games}
    players_by_room: dict[int, list[int]] = {}
    if room_ids:
        seat_rows = db.execute(
            select(
                models.PracticeRoomSeat.room_id,
                models.PracticeRoomSeat.user_id,
                models.PracticeRoomSeat.seat_number,
            )
            .where(
                models.PracticeRoomSeat.room_id.in_(room_ids),
                models.PracticeRoomSeat.left_at.is_(None),
            )
            .order_by(models.PracticeRoomSeat.room_id, models.PracticeRoomSeat.seat_number)
        ).all()
        for room_id, player_id, _ in seat_rows:
            players_by_room.setdefault(room_id, []).append(player_id)

    records = []
    for game in historical_games:
        state = game["state"]
        if state.get("status") != "finished":
            continue
        player_ids = players_by_room.get(game["source_room_id"], [])
        if not 2 <= len(player_ids) <= 4:
            continue
        winner_user_ids = state.get("winner_user_ids")
        if winner_user_ids is None:
            winner_user_id = state.get("winner_user_id")
            winner_user_ids = [] if winner_user_id is None else [winner_user_id]
        winners = set(winner_user_ids)
        if len(winners) == 1:
            winner_id = next(iter(winners))
            if winner_id not in player_ids:
                continue
            outcome_key = f"player_{player_ids.index(winner_id) + 1}"
        else:
            outcome_key = "draw"
        records.append({
            "game_id": game["game_id"],
            "source_game_id": game["source_game_id"],
            "source_room_id": game["source_room_id"],
            "participant_count": len(player_ids),
            "outcome_key": outcome_key,
            "updated_at": game["updated_at"],
        })
    return records


def _round_odds(records: list[dict], source: dict) -> tuple[dict[str, int], int]:
    outcomes = [f"player_{index}" for index in range(1, source["participant_count"] + 1)]
    outcomes.append("draw")
    history = [
        record for record in records
        if record["game_id"] == source["game_id"]
        and record["participant_count"] == source["participant_count"]
        and record["source_game_id"] != source["source_game_id"]
    ]
    odds = _random_virtual_round_odds(outcomes)
    return odds, len(history)


def _random_virtual_round_odds(outcomes: list[str]) -> dict[str, int]:
    odds_count = (
        MAX_VIRTUAL_ROUND_ODDS_MILLI - MIN_VIRTUAL_ROUND_ODDS_MILLI
    ) // VIRTUAL_ROUND_ODDS_STEP_MILLI + 1
    return {
        outcome: (
            MIN_VIRTUAL_ROUND_ODDS_MILLI
            + secrets.randbelow(odds_count) * VIRTUAL_ROUND_ODDS_STEP_MILLI
        )
        for outcome in outcomes
    }


def _bound_virtual_round_odds(odds: dict[str, int] | None) -> dict[str, int]:
    return {
        outcome: min(
            max(odds_milli, MIN_VIRTUAL_ROUND_ODDS_MILLI),
            MAX_VIRTUAL_ROUND_ODDS_MILLI,
        )
        for outcome, odds_milli in (odds or {}).items()
    }


def _generated_round_odds(participant_count: int) -> dict[str, int]:
    outcomes = [
        *[f"player_{index}" for index in range(1, participant_count + 1)],
        "draw",
    ]
    return _random_virtual_round_odds(outcomes)


def _settle_virtual_round(
    db: Session,
    virtual_round: models.VirtualRound,
    bets: list[models.VirtualBet] | None = None,
) -> None:
    if virtual_round.status != "open":
        return
    now = models.now()
    if bets is None:
        bets = db.scalars(
            select(models.VirtualBet)
            .where(models.VirtualBet.round_id == virtual_round.id)
            .with_for_update()
        ).all()
    if virtual_round.is_demo:
        for bet in bets:
            bet.payout_kobo = 0
            bet.updated_at = now
        virtual_round.status = "settled"
        virtual_round.settled_at = now
        db.flush()
        _prune_settled_demo_rounds(db, virtual_round.game_id)
        return
    winning_bets = [
        bet for bet in bets if bet.outcome_key == virtual_round.outcome_key
    ]
    total_stake = sum(bet.stake_kobo for bet in bets)
    winning_stake = sum(bet.stake_kobo for bet in winning_bets)
    losing_stake = total_stake - winning_stake
    commission = losing_stake // 10 if winning_stake else 0
    distributable_profit = losing_stake - commission
    profit_shares = {
        bet.id: distributable_profit * bet.stake_kobo // winning_stake
        for bet in winning_bets
    } if winning_stake else {}
    if profit_shares:
        remainder = distributable_profit - sum(profit_shares.values())
        first_winner_id = min(profit_shares)
        profit_shares[first_winner_id] += remainder

    virtual_round.commission_kobo = commission
    for bet in bets:
        if not winning_stake:
            payout = bet.stake_kobo
        elif bet.outcome_key == virtual_round.outcome_key:
            payout = bet.stake_kobo + profit_shares[bet.id]
        else:
            payout = 0
        bet.payout_kobo = payout
        bet.updated_at = now
        db.add(
            models.LedgerEntry(
                user_id=bet.user_id,
                account="locked",
                amount=-bet.stake_kobo,
                ref=f"virtual-round:{virtual_round.id}:settlement",
            )
        )
        if payout:
            db.add(
                models.LedgerEntry(
                    user_id=bet.user_id,
                    account="available",
                    amount=payout,
                    ref=f"virtual-round:{virtual_round.id}:payout",
                )
            )
    virtual_round.status = "settled"
    virtual_round.settled_at = now


def _settle_virtual_accumulators_for_rounds(
    db: Session,
    round_ids: list[int],
) -> None:
    if not round_ids:
        return
    accumulator_ids = db.scalars(
        select(models.VirtualAccumulatorSelection.accumulator_id)
        .where(models.VirtualAccumulatorSelection.round_id.in_(round_ids))
        .distinct()
    ).all()
    if not accumulator_ids:
        return
    accumulators = db.scalars(
        select(models.VirtualAccumulator)
        .where(
            models.VirtualAccumulator.id.in_(accumulator_ids),
            models.VirtualAccumulator.status == "pending",
        )
        .order_by(models.VirtualAccumulator.id)
        .with_for_update()
    ).all()
    if not accumulators:
        return
    selections = db.execute(
        select(models.VirtualAccumulatorSelection, models.VirtualRound)
        .join(
            models.VirtualRound,
            models.VirtualRound.id == models.VirtualAccumulatorSelection.round_id,
        )
        .where(
            models.VirtualAccumulatorSelection.accumulator_id.in_(
                [accumulator.id for accumulator in accumulators]
            )
        )
        .order_by(
            models.VirtualAccumulatorSelection.accumulator_id,
            models.VirtualAccumulatorSelection.round_id,
        )
    ).all()
    selections_by_accumulator: dict[
        int, list[tuple[models.VirtualAccumulatorSelection, models.VirtualRound]]
    ] = {}
    for selection, round_row in selections:
        selections_by_accumulator.setdefault(selection.accumulator_id, []).append(
            (selection, round_row)
        )
    now = models.now()
    for accumulator in accumulators:
        accumulator_selections = selections_by_accumulator.get(accumulator.id, [])
        if not accumulator_selections or any(
            round_row.status != "settled"
            for _, round_row in accumulator_selections
        ):
            continue

        won = all(
            selection.outcome_key == round_row.outcome_key
            for selection, round_row in accumulator_selections
        )
        payout = accumulator.potential_payout_kobo if won else 0
        accumulator.payout_kobo = payout
        accumulator.status = "won" if won else "lost"
        accumulator.settled_at = now
        db.add(
            models.LedgerEntry(
                user_id=accumulator.user_id,
                account="locked",
                amount=-accumulator.stake_kobo,
                ref=f"virtual-accumulator:{accumulator.id}:settlement",
            )
        )
        if payout:
            db.add(
                models.LedgerEntry(
                    user_id=accumulator.user_id,
                    account="available",
                    amount=payout,
                    ref=f"virtual-accumulator:{accumulator.id}:payout",
                )
            )
    db.flush()


def _prune_settled_demo_rounds(db: Session, game_ids: str | set[str]) -> None:
    if isinstance(game_ids, str):
        game_ids = {game_ids}
    if not game_ids:
        return

    ranked_rounds = (
        select(
            models.VirtualRound.id.label("id"),
            func.row_number().over(
                partition_by=models.VirtualRound.game_id,
                order_by=(
                    models.VirtualRound.settled_at.desc(),
                    models.VirtualRound.id.desc(),
                ),
            ).label("position"),
        )
        .where(
            models.VirtualRound.is_demo.is_(True),
            models.VirtualRound.game_id.in_(game_ids),
            models.VirtualRound.status == "settled",
        )
        .subquery()
    )
    expired_round_ids = (
        select(ranked_rounds.c.id)
        .where(
            ranked_rounds.c.position > VIRTUAL_SET_COUNT,
            ~exists().where(
                models.VirtualAccumulatorSelection.round_id == ranked_rounds.c.id
            ),
        )
    )
    db.execute(
        delete(models.VirtualBet).where(
            models.VirtualBet.round_id.in_(expired_round_ids)
        )
    )
    db.execute(
        delete(models.VirtualRound).where(
            models.VirtualRound.id.in_(expired_round_ids)
        )
    )


def _public_virtual_round(
    virtual_round: models.VirtualRound,
    my_bet: models.VirtualBet | None,
) -> dict:
    closes_at = _as_utc(virtual_round.closes_at)
    simulation_ends_at = closes_at + timedelta(seconds=VIRTUAL_SIMULATION_SECONDS)
    now = _as_utc(models.now())
    options = [
        {
            "key": f"player_{index}",
            "label": _virtual_player_label(index, virtual_round),
            "historical_odds_milli": virtual_round.odds.get(f"player_{index}"),
        }
        for index in range(1, virtual_round.participant_count + 1)
    ]
    options.append({
        "key": "draw",
        "label": "Draw / tie",
        "historical_odds_milli": virtual_round.odds.get("draw"),
    })
    return {
        "id": virtual_round.id,
        "game_id": virtual_round.game_id,
        "slot_number": virtual_round.slot_number,
        "is_demo": virtual_round.is_demo,
        "participant_count": virtual_round.participant_count,
        "sample_size": virtual_round.sample_size,
        "opened_at": virtual_round.opened_at,
        "closes_at": virtual_round.closes_at,
        "simulation_ends_at": simulation_ends_at,
        "is_simulating": closes_at <= now < simulation_ends_at,
        "options": options,
        "my_bet": (
            {
                "outcome_key": my_bet.outcome_key,
                "stake_kobo": my_bet.stake_kobo,
            }
            if my_bet else None
        ),
    }


def _virtual_player_label(
    player_number: int,
    virtual_round: models.VirtualRound,
) -> str:
    if not 1 <= player_number <= 4:
        raise RuntimeError(f"Invalid virtual-round player number: {player_number}")
    username_set = VIRTUAL_PLAYER_NAME_SETS[
        (virtual_round.id - 1) % len(VIRTUAL_PLAYER_NAME_SETS)
    ]
    return username_set[player_number - 1]


def _virtual_outcome_label(
    outcome_key: str,
    virtual_round: models.VirtualRound,
) -> str:
    if outcome_key == "draw":
        return "Draw / tie"
    if outcome_key.startswith("player_"):
        try:
            player_number = int(outcome_key.removeprefix("player_"))
        except ValueError as exc:
            raise RuntimeError(f"Invalid virtual-round outcome: {outcome_key}") from exc
        return _virtual_player_label(player_number, virtual_round)
    raise RuntimeError(f"Invalid virtual-round outcome: {outcome_key}")


def _open_or_rotate_virtual_round(
    db: Session,
    game_id: str,
    participant_count: int,
    slot_number: int,
    records: list[dict],
    virtual_round: models.VirtualRound | None,
    open_source_ids_cache: dict[tuple[str, int], set[int | None]],
    source_usage_counts_cache: dict[tuple[str, int], dict[int | None, int]],
    next_demo_id_cache: dict[str, int],
) -> models.VirtualRound:
    cache_key = (game_id, participant_count)
    history = [
        record for record in records
        if record["game_id"] == game_id
        and record["participant_count"] == participant_count
    ]
    if virtual_round is not None:
        simulation_ends_at = (
            _as_utc(virtual_round.closes_at)
            + timedelta(seconds=VIRTUAL_SIMULATION_SECONDS)
        )
        if simulation_ends_at > _as_utc(models.now()):
            virtual_round.odds = _bound_virtual_round_odds(virtual_round.odds)
            return virtual_round
        _settle_virtual_round(db, virtual_round)
        if not virtual_round.is_demo and cache_key in open_source_ids_cache:
            open_source_ids_cache[cache_key].discard(virtual_round.source_game_id)

    if len(history) >= 10:
        if cache_key not in open_source_ids_cache:
            open_source_ids_cache[cache_key] = set(db.scalars(
                select(models.VirtualRound.source_game_id).where(
                    models.VirtualRound.status == "open",
                    models.VirtualRound.is_demo.is_(False),
                    models.VirtualRound.game_id == game_id,
                    models.VirtualRound.participant_count == participant_count,
                )
            ).all())
        available_history = [
            record for record in history
            if record["source_game_id"] not in open_source_ids_cache[cache_key]
        ]
    else:
        available_history = []

    if available_history:
        if cache_key not in source_usage_counts_cache:
            source_usage_counts_cache[cache_key] = {
                source_game_id: count
                for source_game_id, count in db.execute(
                    select(
                        models.VirtualRound.source_game_id,
                        func.count(models.VirtualRound.id),
                    )
                    .where(
                        models.VirtualRound.is_demo.is_(False),
                        models.VirtualRound.game_id == game_id,
                        models.VirtualRound.participant_count == participant_count,
                    )
                    .group_by(models.VirtualRound.source_game_id)
                ).all()
            }
        source_usage_counts = source_usage_counts_cache[cache_key]
        source = min(
            available_history,
            key=lambda record: (
                source_usage_counts.get(record["source_game_id"], 0),
                _as_utc(record["updated_at"]),
            ),
        )
        odds, sample_size = _round_odds(records, source)
        virtual_round = models.VirtualRound(
            game_id=source["game_id"],
            source_game_id=source["source_game_id"],
            source_room_id=source["source_room_id"],
            participant_count=source["participant_count"],
            slot_number=slot_number,
            outcome_key=source["outcome_key"],
            odds=odds,
            sample_size=sample_size,
            is_demo=False,
            status="open",
            opened_at=models.now(),
            closes_at=models.now() + timedelta(seconds=VIRTUAL_BETTING_SECONDS),
        )
        open_source_ids_cache[cache_key].add(source["source_game_id"])
        source_usage_counts[source["source_game_id"]] = (
            source_usage_counts.get(source["source_game_id"], 0) + 1
        )
    else:
        if game_id not in next_demo_id_cache:
            prior_demo_ids = db.scalars(
                select(models.VirtualRound.source_game_id).where(
                    models.VirtualRound.is_demo.is_(True),
                    models.VirtualRound.game_id == game_id,
                )
            ).all()
            next_demo_id_cache[game_id] = min(
                [0, *[demo_id or 0 for demo_id in prior_demo_ids]]
            ) - 1
        next_demo_id = next_demo_id_cache[game_id]
        next_demo_id_cache[game_id] -= 1
        demo_outcomes = [
            *[f"player_{index}" for index in range(1, participant_count + 1)],
            "draw",
        ]
        odds = _generated_round_odds(participant_count)
        virtual_round = models.VirtualRound(
            game_id=game_id,
            source_game_id=next_demo_id,
            source_room_id=None,
            participant_count=participant_count,
            slot_number=slot_number,
            outcome_key=demo_outcomes[secrets.randbelow(len(demo_outcomes))],
            odds=odds,
            sample_size=0,
            is_demo=True,
            status="open",
            opened_at=models.now(),
            closes_at=models.now() + timedelta(seconds=VIRTUAL_BETTING_SECONDS),
        )
    return virtual_round


def _insert_virtual_rounds(db: Session, virtual_rounds: list[models.VirtualRound]) -> None:
    new_rounds = [virtual_round for virtual_round in virtual_rounds if virtual_round.id is None]
    if not new_rounds:
        return

    db.flush()
    values = [
        {
            "game_id": virtual_round.game_id,
            "source_game_id": virtual_round.source_game_id,
            "source_room_id": virtual_round.source_room_id,
            "participant_count": virtual_round.participant_count,
            "slot_number": virtual_round.slot_number,
            "outcome_key": virtual_round.outcome_key,
            "odds": virtual_round.odds,
            "sample_size": virtual_round.sample_size,
            "is_demo": virtual_round.is_demo,
            "commission_kobo": virtual_round.commission_kobo or 0,
            "status": virtual_round.status,
            "opened_at": virtual_round.opened_at,
            "closes_at": virtual_round.closes_at,
            "settled_at": virtual_round.settled_at,
        }
        for virtual_round in new_rounds
    ]
    for offset in range(0, len(values), 40):
        db.execute(insert(models.VirtualRound).values(values[offset:offset + 40]))


VIRTUAL_GAME_LABELS = {
    "chess": "Chess",
    "draughts": "Draughts",
    "golf": "Golf",
    "ludo": "Ludo",
    "polo": "Polo",
    "snooker": "Snooker",
    "whot": "Whot",
}

VIRTUAL_BETTING_SECONDS = 60
VIRTUAL_SIMULATION_SECONDS = 15
VIRTUAL_SET_COUNT = 15
MIN_VIRTUAL_ROUND_ODDS_MILLI = 450
MAX_VIRTUAL_ROUND_ODDS_MILLI = 2550
VIRTUAL_ROUND_ODDS_STEP_MILLI = 10
MAX_VIRTUAL_ACCUMULATOR_SELECTIONS = 150
MAX_VIRTUAL_ACCUMULATOR_PAYOUT_KOBO = 2_000_000_000
VIRTUAL_PLAYER_NAME_SETS = (
    ("Ayo_Bello", "Chioma_23", "TundePlays", "Zara_Nwosu"),
    ("IfeomaK", "Musa_Adamu", "KemiOjo", "ChukaPlays"),
    ("Nneka_Arts", "Femi_Ade", "AmakaJ", "ObiPlays"),
    ("Sade_O", "Emeka_12", "TobiCreates", "AdaoraM"),
    ("Bisi_Johnson", "Kunle_88", "LadiPlays", "ChinyereC"),
    ("Farouk_A", "DamiT", "UcheWins", "Amina_S"),
    ("Tope_Ad", "ZainabM", "Ikechukwu9", "KosiPlays"),
    ("EfeOkoro", "Wale_24", "BolanleP", "NnamdiJ"),
    ("RukkyB", "SegunO", "Precious_7", "JidePlays"),
    ("Temi_A", "ChikaN", "Kayode_9", "OnomePlays"),
    ("HalimaB", "DeleT", "Uju_15", "FolaPlays"),
    ("BodeK", "IretiO", "Chisom_8", "AkinP"),
    ("Somto_A", "Remi_22", "AbdulM", "TeniPlays"),
    ("NosaB", "MoyoO", "Gabriel_6", "AishaK"),
    ("Ife_Dev", "Seyi_14", "NnekaP", "FemiPlays"),
    ("Adaeze_3", "KelechiM", "Tola_88", "NuraP"),
    ("Nkiru_9", "OlamideK", "IsmailA", "SimiPlays"),
)


@app.get("/virtual-games/catalogue")
def get_virtual_games_catalogue(db: Session = Depends(get_db)):
    records = _completed_historical_records(db)
    history_counts = Counter(
        (record["game_id"], record["participant_count"])
        for record in records
    )
    games = []
    for game_id, label in VIRTUAL_GAME_LABELS.items():
        eligible_player_counts = sorted(
            participant_count
            for (record_game_id, participant_count), count in history_counts.items()
            if record_game_id == game_id and count >= 10
        )
        games.append({
            "game_id": game_id,
            "name": label,
            "completed_matches": sum(
                count
                for (record_game_id, _), count in history_counts.items()
                if record_game_id == game_id
            ),
            "eligible_player_counts": eligible_player_counts,
            "demo_only": not eligible_player_counts,
        })
    return {"games": games}


@app.get("/virtual-games")
def get_virtual_games(
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    records = _completed_historical_records(db)
    history_counts = Counter(
        (record["game_id"], record["participant_count"])
        for record in records
    )
    eligible_pairs = {
        pair for pair, count in history_counts.items()
        if count >= 10
    }
    eligible_games = {game_id for game_id, _ in eligible_pairs}
    round_keys = [
        (game_id, participant_count, slot_number)
        for game_id, participant_count in sorted(eligible_pairs)
        for slot_number in range(1, VIRTUAL_SET_COUNT + 1)
    ]
    round_keys.extend(
        (game_id, 2, slot_number)
        for game_id in VIRTUAL_GAME_LABELS
        if game_id not in eligible_games
        for slot_number in range(1, VIRTUAL_SET_COUNT + 1)
    )
    existing_rounds = {
        (round_row.game_id, round_row.participant_count, round_row.slot_number): round_row
        for round_row in db.scalars(
            select(models.VirtualRound)
            .where(
                models.VirtualRound.status == "open",
                tuple_(
                    models.VirtualRound.game_id,
                    models.VirtualRound.participant_count,
                    models.VirtualRound.slot_number,
                ).in_(round_keys),
            )
            .order_by(
                models.VirtualRound.game_id,
                models.VirtualRound.participant_count,
                models.VirtualRound.slot_number,
            )
            .with_for_update()
        ).all()
    }
    now = _as_utc(models.now())
    expired_rounds = [
        round_row
        for round_row in existing_rounds.values()
        if _as_utc(round_row.closes_at)
        + timedelta(seconds=VIRTUAL_SIMULATION_SECONDS) <= now
    ]
    if expired_rounds:
        expired_demo_rounds = [
            round_row for round_row in expired_rounds if round_row.is_demo
        ]
        expired_demo_ids = [round_row.id for round_row in expired_demo_rounds]
        expired_demo_game_ids = {round_row.game_id for round_row in expired_demo_rounds}
        if expired_demo_ids:
            settled_at = models.now()
            db.execute(
                update(models.VirtualBet)
                .where(models.VirtualBet.round_id.in_(expired_demo_ids))
                .values(payout_kobo=0, updated_at=settled_at)
            )
            db.execute(
                update(models.VirtualRound)
                .where(
                    models.VirtualRound.id.in_(expired_demo_ids),
                    models.VirtualRound.status == "open",
                )
                .values(status="settled", settled_at=settled_at)
                .execution_options(synchronize_session="fetch")
            )

        expired_recorded_rounds = [
            round_row for round_row in expired_rounds if not round_row.is_demo
        ]
        expired_recorded_ids = [round_row.id for round_row in expired_recorded_rounds]
        expired_bets_by_round: dict[int, list[models.VirtualBet]] = {}
        if expired_recorded_ids:
            expired_bets = db.scalars(
                select(models.VirtualBet)
                .where(models.VirtualBet.round_id.in_(expired_recorded_ids))
                .order_by(models.VirtualBet.round_id, models.VirtualBet.id)
                .with_for_update()
            ).all()
            for bet in expired_bets:
                expired_bets_by_round.setdefault(bet.round_id, []).append(bet)
        for round_row in expired_recorded_rounds:
            _settle_virtual_round(
                db,
                round_row,
                expired_bets_by_round.get(round_row.id, []),
            )
        _settle_virtual_accumulators_for_rounds(
            db,
            [round_row.id for round_row in expired_rounds],
        )
        db.flush()
        _prune_settled_demo_rounds(db, expired_demo_game_ids)

    open_source_ids_cache: dict[tuple[str, int], set[int | None]] = {}
    source_usage_counts_cache: dict[tuple[str, int], dict[int | None, int]] = {}
    next_demo_id_cache: dict[str, int] = {}
    demo_games_to_open = {
        game_id
        for game_id, participant_count, slot_number in round_keys
        if history_counts[(game_id, participant_count)] < 10
        and (
            (game_id, participant_count, slot_number) not in existing_rounds
            or existing_rounds[(game_id, participant_count, slot_number)].status != "open"
        )
    }
    if demo_games_to_open:
        lowest_demo_ids = dict(db.execute(
            select(
                models.VirtualRound.game_id,
                func.min(models.VirtualRound.source_game_id),
            )
            .where(
                models.VirtualRound.is_demo.is_(True),
                models.VirtualRound.game_id.in_(demo_games_to_open),
            )
            .group_by(models.VirtualRound.game_id)
        ).all())
        next_demo_id_cache = {
            game_id: min(0, lowest_demo_ids.get(game_id) or 0) - 1
            for game_id in demo_games_to_open
        }
    try:
        virtual_rounds = [
            _open_or_rotate_virtual_round(
                db,
                game_id,
                participant_count,
                slot_number,
                records,
                existing_rounds.get((game_id, participant_count, slot_number)),
                open_source_ids_cache,
                source_usage_counts_cache,
                next_demo_id_cache,
            )
            for game_id, participant_count, slot_number in round_keys
        ]
        _insert_virtual_rounds(db, virtual_rounds)
        db.expire_on_commit = False
        db.commit()
        persisted_rounds = {
            (round_row.game_id, round_row.participant_count, round_row.slot_number): round_row
            for round_row in db.scalars(
                select(models.VirtualRound).where(
                    models.VirtualRound.status == "open",
                    tuple_(
                        models.VirtualRound.game_id,
                        models.VirtualRound.participant_count,
                        models.VirtualRound.slot_number,
                    ).in_(round_keys),
                )
            ).all()
        }
        virtual_rounds = [
            persisted_rounds[key]
            for key in round_keys
            if key in persisted_rounds
        ]
    except IntegrityError:
        logger.exception("Could not initialize virtual-game rounds")
        db.rollback()
        virtual_rounds = db.scalars(
            select(models.VirtualRound)
            .where(models.VirtualRound.status == "open")
            .order_by(models.VirtualRound.game_id, models.VirtualRound.participant_count)
        ).all()
        if not virtual_rounds:
            raise HTTPException(500, "Virtual rounds could not be initialized; try again shortly")

    my_bets = {
        bet.round_id: bet
        for bet in db.scalars(
            select(models.VirtualBet).where(
                models.VirtualBet.round_id.in_([round_row.id for round_row in virtual_rounds]),
                models.VirtualBet.user_id == user.id,
            )
        ).all()
    } if virtual_rounds else {}
    recent_bets = db.execute(
        select(models.VirtualBet, models.VirtualRound)
        .join(models.VirtualRound, models.VirtualRound.id == models.VirtualBet.round_id)
        .where(models.VirtualBet.user_id == user.id)
        .order_by(models.VirtualBet.updated_at.desc())
        .limit(20)
    ).all()
    recent_accumulators = db.scalars(
        select(models.VirtualAccumulator)
        .where(models.VirtualAccumulator.user_id == user.id)
        .order_by(models.VirtualAccumulator.created_at.desc())
        .limit(20)
    ).all()
    accumulator_selections = db.execute(
        select(models.VirtualAccumulatorSelection, models.VirtualRound)
        .join(
            models.VirtualRound,
            models.VirtualRound.id == models.VirtualAccumulatorSelection.round_id,
        )
        .where(
            models.VirtualAccumulatorSelection.accumulator_id.in_(
                [accumulator.id for accumulator in recent_accumulators]
            )
        )
        .order_by(
            models.VirtualAccumulatorSelection.accumulator_id,
            models.VirtualAccumulatorSelection.round_id,
        )
    ).all() if recent_accumulators else []
    selections_by_accumulator: dict[
        int, list[tuple[models.VirtualAccumulatorSelection, models.VirtualRound]]
    ] = {}
    for selection, round_row in accumulator_selections:
        selections_by_accumulator.setdefault(selection.accumulator_id, []).append(
            (selection, round_row)
        )
    recent_rounds = db.scalars(
        select(models.VirtualRound)
        .where(models.VirtualRound.status == "settled")
        .order_by(models.VirtualRound.settled_at.desc())
        .limit(VIRTUAL_SET_COUNT * len(VIRTUAL_GAME_LABELS))
    ).all()
    wallet_balances = dict(db.execute(
        select(
            models.LedgerEntry.account,
            func.coalesce(func.sum(models.LedgerEntry.amount), 0),
        )
        .where(
            models.LedgerEntry.user_id == user.id,
            models.LedgerEntry.account.in_(("available", "locked")),
        )
        .group_by(models.LedgerEntry.account)
    ).all())
    active_rounds = [
        _public_virtual_round(round_row, my_bets.get(round_row.id))
        for round_row in virtual_rounds
        if round_row.status == "open"
    ]
    return {
        "available_kobo": wallet_balances.get("available", 0),
        "locked_kobo": wallet_balances.get("locked", 0),
        "active_round": active_rounds[0] if active_rounds else None,
        "active_rounds": active_rounds,
        "recent_accumulators": [
            {
                "id": accumulator.id,
                "stake_kobo": accumulator.stake_kobo,
                "combined_odds_milli": accumulator.combined_odds_milli,
                "potential_payout_kobo": accumulator.potential_payout_kobo,
                "payout_kobo": accumulator.payout_kobo,
                "status": accumulator.status,
                "created_at": accumulator.created_at,
                "settled_at": accumulator.settled_at,
                "selections": [
                    {
                        "game_id": round_row.game_id,
                        "game_name": VIRTUAL_GAME_LABELS.get(
                            round_row.game_id,
                            round_row.game_id.title(),
                        ),
                        "slot_number": round_row.slot_number,
                        "outcome": _virtual_outcome_label(
                            selection.outcome_key,
                            round_row,
                        ),
                        "result": (
                            _virtual_outcome_label(
                                round_row.outcome_key,
                                round_row,
                            )
                            if round_row.status == "settled" else None
                        ),
                        "odds_milli": selection.odds_milli,
                    }
                    for selection, round_row in selections_by_accumulator.get(
                        accumulator.id,
                        [],
                    )
                ],
            }
            for accumulator in recent_accumulators
        ],
        "recent_bets": [
            {
                "round_id": bet.round_id,
                "game_id": round_row.game_id,
                "slot_number": round_row.slot_number,
                "is_demo": round_row.is_demo,
                "outcome": _virtual_outcome_label(bet.outcome_key, round_row),
                "result": (
                    _virtual_outcome_label(round_row.outcome_key, round_row)
                    if round_row.status == "settled" else None
                ),
                "stake_kobo": bet.stake_kobo,
                "payout_kobo": bet.payout_kobo,
                "status": (
                    "pending" if bet.payout_kobo is None
                    else "demo_correct" if round_row.is_demo and bet.outcome_key == round_row.outcome_key
                    else "demo_missed" if round_row.is_demo
                    else "won" if bet.outcome_key == round_row.outcome_key
                    else "refunded" if bet.payout_kobo == bet.stake_kobo
                    else "lost"
                ),
                "updated_at": bet.updated_at,
            }
            for bet, round_row in recent_bets
        ],
        "recent_rounds": [
            {
                "id": round_row.id,
                "game_id": round_row.game_id,
                "slot_number": round_row.slot_number,
                "game_name": VIRTUAL_GAME_LABELS.get(round_row.game_id, round_row.game_id.title()),
                "participant_count": round_row.participant_count,
                "result": _virtual_outcome_label(round_row.outcome_key, round_row),
                "is_demo": round_row.is_demo,
                "settled_at": round_row.settled_at,
            }
            for round_row in recent_rounds
        ],
    }


@app.post("/virtual-games/rounds/{round_id}/bets")
def place_virtual_bet(
    round_id: int,
    body: VirtualBetSubmission,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    virtual_round = db.scalar(
        select(models.VirtualRound)
        .where(models.VirtualRound.id == round_id)
        .with_for_update()
    )
    if virtual_round is None:
        raise HTTPException(404, "Virtual round not found")
    now = _as_utc(models.now())
    closes_at = _as_utc(virtual_round.closes_at)
    if virtual_round.status != "open" or closes_at <= now:
        if (
            virtual_round.status == "open"
            and closes_at + timedelta(seconds=VIRTUAL_SIMULATION_SECONDS) <= now
        ):
            _settle_virtual_round(db, virtual_round)
            _settle_virtual_accumulators_for_rounds(db, [virtual_round.id])
            db.commit()
        raise HTTPException(409, "Predictions are locked while this set is being simulated")
    if body.outcome_key not in virtual_round.odds:
        raise HTTPException(422, "Choose an outcome offered in this round")
    if virtual_round.is_demo:
        if body.stake_kobo != 0:
            raise HTTPException(409, "Demo rounds cannot accept NGN stakes")
        bet = db.scalar(
            select(models.VirtualBet)
            .where(
                models.VirtualBet.round_id == round_id,
                models.VirtualBet.user_id == user.id,
            )
            .with_for_update()
        )
        if bet is None:
            db.add(
                models.VirtualBet(
                    round_id=round_id,
                    user_id=user.id,
                    outcome_key=body.outcome_key,
                    stake_kobo=0,
                )
            )
        else:
            bet.outcome_key = body.outcome_key
            bet.payout_kobo = None
            bet.updated_at = models.now()
        db.commit()
        return {
            "available_kobo": _wallet_balance(db, user.id),
            "saved": True,
            "demo": True,
        }
    if body.stake_kobo < 100:
        raise HTTPException(422, "An NGN prediction stake must be at least NGN 1.00")
    if virtual_round.sample_size < 9:
        raise HTTPException(409, "This round does not have enough completed-match history for NGN stakes")
    wallet_user = db.scalar(
        select(models.User)
        .where(models.User.id == user.id)
        .with_for_update()
    )
    if wallet_user is None:
        raise HTTPException(401, "Not authenticated")
    bet = db.scalar(
        select(models.VirtualBet)
        .where(
            models.VirtualBet.round_id == round_id,
            models.VirtualBet.user_id == user.id,
        )
        .with_for_update()
    )
    available = _wallet_balance(db, user.id)
    if bet is not None:
        available += bet.stake_kobo
    if bet is not None and bet.outcome_key == body.outcome_key and bet.stake_kobo == body.stake_kobo:
        return {"available_kobo": _wallet_balance(db, user.id), "saved": True}
    if body.stake_kobo > available:
        raise HTTPException(422, "Your available NGN balance is too low for that stake")

    now = models.now()
    if bet is None:
        bet = models.VirtualBet(
            round_id=round_id,
            user_id=user.id,
            outcome_key=body.outcome_key,
            stake_kobo=body.stake_kobo,
        )
        db.add(bet)
    else:
        _move_wallet_funds(
            db,
            user.id,
            bet.stake_kobo,
            "locked",
            "available",
            f"virtual-round:{round_id}:replace",
        )
        bet.outcome_key = body.outcome_key
        bet.stake_kobo = body.stake_kobo
        bet.payout_kobo = None
        bet.updated_at = now
    _move_wallet_funds(
        db,
        user.id,
        body.stake_kobo,
        "available",
        "locked",
        f"virtual-round:{round_id}:stake",
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Your bet could not be saved; refresh and try again") from exc
    return {"available_kobo": _wallet_balance(db, user.id), "saved": True}


@app.post("/virtual-games/accumulators")
def place_virtual_accumulator(
    body: VirtualAccumulatorSubmission,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    round_ids = [selection.round_id for selection in body.selections]
    if len(round_ids) > MAX_VIRTUAL_ACCUMULATOR_SELECTIONS:
        raise HTTPException(422, "Choose no more than 150 prediction selections")
    if len(set(round_ids)) != len(round_ids):
        raise HTTPException(422, "Choose only one outcome from each round")

    wallet_user = db.scalar(
        select(models.User)
        .where(models.User.id == user.id)
        .with_for_update()
    )
    if wallet_user is None or not wallet_user.is_active:
        raise HTTPException(401, "Not authenticated")

    existing = db.scalar(
        select(models.VirtualAccumulator)
        .where(
            models.VirtualAccumulator.user_id == user.id,
            models.VirtualAccumulator.request_key == body.request_key,
        )
        .with_for_update()
    )
    requested_selections = sorted(
        (selection.round_id, selection.outcome_key)
        for selection in body.selections
    )
    if existing is not None:
        existing_selections = db.execute(
            select(
                models.VirtualAccumulatorSelection.round_id,
                models.VirtualAccumulatorSelection.outcome_key,
            )
            .where(
                models.VirtualAccumulatorSelection.accumulator_id == existing.id
            )
        ).all()
        if (
            existing.stake_kobo != body.stake_kobo
            or sorted(existing_selections) != requested_selections
        ):
            raise HTTPException(409, "This request key has already been used")
        return {
            "id": existing.id,
            "saved": True,
            "available_kobo": _wallet_balance(db, user.id),
            "stake_kobo": existing.stake_kobo,
            "combined_odds_milli": existing.combined_odds_milli,
            "potential_payout_kobo": existing.potential_payout_kobo,
        }

    round_rows = db.scalars(
        select(models.VirtualRound)
        .where(models.VirtualRound.id.in_(round_ids))
        .order_by(models.VirtualRound.id)
        .with_for_update()
    ).all()
    rounds_by_id = {round_row.id: round_row for round_row in round_rows}
    if len(rounds_by_id) != len(round_ids):
        raise HTTPException(404, "One or more selected rounds could not be found")

    now = _as_utc(models.now())
    odds_values = []
    for selection in body.selections:
        round_row = rounds_by_id[selection.round_id]
        if round_row.status != "open" or _as_utc(round_row.closes_at) <= now:
            raise HTTPException(409, "One or more selected rounds are no longer open")
        round_row.odds = _bound_virtual_round_odds(round_row.odds)
        if selection.outcome_key not in round_row.odds:
            raise HTTPException(422, "One or more selected outcomes are unavailable")
        if not round_row.is_demo and round_row.sample_size < 9:
            raise HTTPException(
                409,
                "A selected historical round is not eligible for wallet predictions",
            )

        odds_milli = round_row.odds.get(selection.outcome_key, 0)
        if odds_milli <= 0:
            raise HTTPException(409, "Odds are unavailable for one or more selections")
        odds_values.append(odds_milli)

    odds_numerator = 1
    for odds_milli in odds_values:
        odds_numerator *= odds_milli
    odds_denominator = 1000 ** len(odds_values)
    combined_odds_milli = (
        odds_numerator * 1000 + odds_denominator // 2
    ) // odds_denominator
    potential_payout_kobo = body.stake_kobo * combined_odds_milli // 1000
    if potential_payout_kobo > MAX_VIRTUAL_ACCUMULATOR_PAYOUT_KOBO:
        raise HTTPException(
            422,
            "The potential return exceeds the NGN 20,000,000 payout limit. "
            "Reduce the stake or remove selections.",
        )

    available = _wallet_balance(db, user.id)
    if body.stake_kobo > available:
        raise HTTPException(422, "Your available NGN balance is too low for this stake")

    accumulator = models.VirtualAccumulator(
        user_id=user.id,
        request_key=body.request_key,
        stake_kobo=body.stake_kobo,
        combined_odds_milli=combined_odds_milli,
        potential_payout_kobo=potential_payout_kobo,
        status="pending",
    )
    db.add(accumulator)
    db.flush()
    db.add_all([
        models.VirtualAccumulatorSelection(
            accumulator_id=accumulator.id,
            round_id=selection.round_id,
            outcome_key=selection.outcome_key,
            odds_milli=odds_milli,
        )
        for selection, odds_milli in zip(body.selections, odds_values)
    ])
    _move_wallet_funds(
        db,
        user.id,
        body.stake_kobo,
        "available",
        "locked",
        f"virtual-accumulator:{accumulator.id}:stake",
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            409,
            "Your prediction could not be saved; refresh and try again",
        ) from exc

    return {
        "id": accumulator.id,
        "saved": True,
        "available_kobo": _wallet_balance(db, user.id),
        "stake_kobo": accumulator.stake_kobo,
        "combined_odds_milli": accumulator.combined_odds_milli,
        "potential_payout_kobo": accumulator.potential_payout_kobo,
    }


@app.get("/rooms/{room_id}/game")
def get_practice_game(
    room_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    _require_game_player(db, room_id, user.id)
    if room.game_id == "whot":
        game = db.scalar(select(models.WhotGame).where(models.WhotGame.room_id == room_id))
        if not game:
            raise HTTPException(409, "The game starts when the room is full")
        return _whot_game_response(game, user, db)
    if room.game_id == "ludo":
        game = db.scalar(select(models.LudoGame).where(models.LudoGame.room_id == room_id))
        if not game:
            raise HTTPException(409, "The game starts when the room is full")
        return _ludo_game_response(game, user, db)
    if room.game_id == "chess":
        game = db.scalar(select(models.ChessGame).where(models.ChessGame.room_id == room_id))
        if not game:
            raise HTTPException(409, "The game starts when a second player joins")
        return _chess_game_response(game, user, db)
    if room.game_id == "golf":
        game = db.scalar(select(models.GolfGame).where(models.GolfGame.room_id == room_id))
        if not game:
            raise HTTPException(409, "The game starts when the room is full")
        return _golf_game_response(game, user, db)
    if room.game_id == "polo":
        game = db.scalar(select(models.PoloGame).where(models.PoloGame.room_id == room_id))
        if not game:
            raise HTTPException(409, "The game starts when the room is full")
        return _polo_game_response(game, user, db)
    if room.game_id == "snooker":
        game = db.scalar(
            select(models.SnookerGame).where(models.SnookerGame.room_id == room_id)
        )
        if not game:
            raise HTTPException(409, "The game starts when both players have joined")
        return _snooker_game_response(game, user, db)
    if room.game_id == "football":
        game = db.scalar(
            select(models.FootballGame).where(models.FootballGame.room_id == room_id)
        )
        if not game:
            raise HTTPException(409, "The game starts when both players have joined")
        return _football_game_response(game, user, db)
    game = db.scalar(
        select(models.DraughtsGame).where(models.DraughtsGame.room_id == room_id)
    )
    if not game:
        raise HTTPException(409, "The game starts when a second player joins")
    return _game_response(game, user, db)


@app.post("/rooms/{room_id}/football/input")
async def submit_football_input(
    room_id: int,
    body: FootballInput,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.get(models.PracticeRoom, room_id)
    if room is None:
        raise HTTPException(404, "Practice room not found")
    if room.game_id != "football":
        raise HTTPException(409, "This practice room is not a Football game")
    _require_game_player(db, room_id, user.id)
    game = db.scalar(
        select(models.FootballGame)
        .where(models.FootballGame.room_id == room_id)
        .with_for_update()
    )
    if game is None:
        raise HTTPException(409, "The game starts when both players have joined")
    if game.status != "active":
        raise HTTPException(409, "This Football match has finished")
    if user.id == game.home_player_id:
        team = "home"
    elif user.id == game.away_player_id:
        team = "away"
    else:
        raise HTTPException(403, "You are not assigned to a team in this match")

    previous_state = game.state
    try:
        next_state = football_online.apply_input(
            previous_state,
            team,
            body.model_dump(exclude_none=True),
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc

    new_version = game.version + 1
    updated = db.execute(
        update(models.FootballGame)
        .where(
            models.FootballGame.id == game.id,
            models.FootballGame.version == game.version,
        )
        .values(
            state=next_state,
            status=next_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The match changed; refresh and try again")

    event_state = next_state.get("latestEvent")
    if next_state.get("eventSequence") != previous_state.get("eventSequence"):
        db.add(
            models.FootballGameEvent(
                game_id=game.id,
                sequence=new_version,
                actor_user_id=user.id,
                event_type=(event_state or {}).get("type", body.action or "input"),
                payload={
                    "team": team,
                    "action": body.action,
                    "x": body.x,
                    "y": body.y,
                    "tactic": body.tactic,
                    "outgoing_player_id": body.outgoing_player_id,
                    "substitute_id": body.substitute_id,
                },
                state=next_state,
            )
        )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The match changed; refresh and try again") from exc
    db.refresh(game)
    response = _football_game_response(game, user, db)
    await room_updates.publish(room_id, game.version)
    return response


@app.post("/rooms/{room_id}/game/restart")
async def request_practice_game_restart(
    room_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
    body: PracticeGameRestartRequest | None = None,
):
    room = db.scalar(
        select(models.PracticeRoom)
        .where(models.PracticeRoom.id == room_id)
        .with_for_update()
    )
    if room is None:
        raise HTTPException(404, "Practice room not found")
    seats = db.scalars(
        select(models.PracticeRoomSeat)
        .where(
            models.PracticeRoomSeat.room_id == room_id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
        .order_by(models.PracticeRoomSeat.seat_number)
        .with_for_update()
    ).all()
    player_ids = [seat.user_id for seat in seats]
    if user.id not in player_ids:
        raise HTTPException(403, "You are not a player in this room")

    game_model = HISTORICAL_GAME_MODELS.get(room.game_id)
    if game_model is None:
        raise HTTPException(409, "This practice game cannot be restarted")
    game = db.scalar(
        select(game_model)
        .where(game_model.room_id == room_id)
        .with_for_update()
    )
    if game is None:
        raise HTTPException(409, "The game has not started yet")
    if game.status == "active":
        mode = "stop_and_restart"
    elif game.status == "finished":
        mode = "play_again"
    else:
        raise HTTPException(409, "This game cannot be restarted in its current state")

    current_request = room.game_restart
    if current_request and (
        current_request.get("round_number") != room.game_round
        or current_request.get("mode") != mode
    ):
        current_request = None
    if game.status == "active" and set(_game_state_player_ids(game.state)) != set(player_ids):
        raise HTTPException(409, "A replacement player must join before restarting")

    requested_game_id = body.game_id if body is not None else None
    if requested_game_id is not None:
        if room.host_user_id != user.id:
            raise HTTPException(403, "Only the room owner can choose the next game")
        if requested_game_id not in PLAYABLE_GAME_IDS:
            raise HTTPException(422, "Select a supported practice-room game")
        limits = GAME_PLAYER_LIMITS[requested_game_id]
        if not limits[0] <= len(seats) <= limits[1]:
            raise HTTPException(
                422,
                f"{requested_game_id.title()} does not support the current number of players",
            )

    if current_request is None:
        if room.host_user_id != user.id:
            raise HTTPException(409, "The room owner must choose the next game first")
        next_game_id = requested_game_id or room.game_id
        approved_user_ids = set()
    else:
        next_game_id = current_request.get("next_game_id", room.game_id)
        if requested_game_id is not None and requested_game_id != next_game_id:
            approved_user_ids = set()
            next_game_id = requested_game_id
        else:
            approved_user_ids = set(current_request.get("approved_user_ids", []))
    if requested_game_id is not None and requested_game_id != next_game_id:
        approved_user_ids = set()
        next_game_id = requested_game_id
    if not GAME_PLAYER_LIMITS[next_game_id][0] <= len(seats) <= GAME_PLAYER_LIMITS[next_game_id][1]:
        raise HTTPException(
            409,
            f"{next_game_id.title()} does not support the current number of players",
        )

    approved_user_ids.add(user.id)
    room.game_restart = {
        "round_number": room.game_round,
        "mode": mode,
        "next_game_id": next_game_id,
        "approved_user_ids": sorted(approved_user_ids),
    }

    try:
        if set(player_ids).issubset(approved_user_ids):
            if mode == "stop_and_restart":
                _refund_practice_match_stakes(db, room, seats)
                db.flush()
            if next_game_id != room.game_id:
                old_game_id = room.game_id
                game.state = {**game.state, "status": "stopped", "turn_user_id": None}
                game.status = "stopped"
                game.version += 1
                game.updated_at = models.now()
                db.add(
                    PRACTICE_GAME_EVENT_MODELS[old_game_id](
                        game_id=game.id,
                        sequence=game.version,
                        actor_user_id=user.id,
                        event_type="game_stopped",
                        payload={
                            "next_game_id": next_game_id,
                            "round_number": room.game_round,
                        },
                        state=game.state,
                    )
                )
                room.game_id = next_game_id
            room.game_round += 1
            room.game_restart = None
            db.flush()
            _escrow_practice_room_stakes(db, room)
            _start_room_game(db, room, seats)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try again") from exc

    response = get_practice_game(room_id, user, db)
    await room_updates.publish(room_id, response["version"])
    return response


@app.get("/rooms/{room_id}/chat")
def get_practice_room_chat(
    room_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
    before: int | None = None,
):
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    _require_game_player(db, room_id, user.id)
    statement = (
        select(models.PracticeRoomMessage, models.User.username)
        .join(models.User, models.User.id == models.PracticeRoomMessage.user_id)
        .where(models.PracticeRoomMessage.room_id == room_id)
    )
    if before is not None:
        statement = statement.where(models.PracticeRoomMessage.id < before)
    rows = db.execute(
        statement.order_by(models.PracticeRoomMessage.id.desc()).limit(101)
    ).all()
    has_more = len(rows) > 100
    messages = rows[:100]
    return {
        "messages": [
            _practice_room_message_response(message, username)
            for message, username in reversed(messages)
        ],
        "has_more": has_more,
    }


@app.post("/rooms/{room_id}/chat", status_code=201)
def send_practice_room_chat(
    room_id: int,
    body: PracticeRoomMessageRequest,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    _require_game_player(db, room_id, user.id)
    content = body.content.strip()
    if not content:
        raise HTTPException(422, "Message cannot be empty")
    message = models.PracticeRoomMessage(
        room_id=room_id,
        user_id=user.id,
        content=content,
    )
    db.add(message)
    db.commit()
    db.refresh(message)
    return _practice_room_message_response(message, user.username)


@app.post("/rooms/{room_id}/chess/moves")
async def play_chess_move(
    room_id: int,
    body: ChessMove,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    game = _get_chess_game(db, room_id, user.id)
    try:
        new_state = chess_game.apply_move(game.state, user.id, body.uci)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    _stamp_turn_started_at(game.state, new_state, game.created_at)
    new_version = game.version + 1
    updated = db.execute(
        update(models.ChessGame)
        .where(
            models.ChessGame.id == game.id,
            models.ChessGame.version == game.version,
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try your move again")

    db.add(
        models.ChessGameEvent(
            game_id=game.id,
            sequence=new_version,
            actor_user_id=user.id,
            event_type="move",
            payload={"uci": body.uci, "san": new_state["moves"][-1]["san"]},
            state=new_state,
        )
    )
    _settle_practice_match(db, room_id, new_state)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try your move again") from exc
    db.refresh(game)
    response = _chess_game_response(game, user, db)
    await room_updates.publish(room_id, game.version)
    return response


@app.post("/rooms/{room_id}/golf/shots")
async def submit_golf_shot(
    room_id: int,
    body: GolfShotSubmission,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    game = _get_golf_game(db, room_id, user.id)
    try:
        new_state = golf.take_shot(
            game.state,
            user.id,
            body.angle,
            body.power,
            body.club,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    _stamp_turn_started_at(game.state, new_state, game.created_at)
    new_version = game.version + 1
    updated = db.execute(
        update(models.GolfGame)
        .where(
            models.GolfGame.id == game.id,
            models.GolfGame.version == game.version,
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try your shot again")

    db.add(
        models.GolfGameEvent(
            game_id=game.id,
            sequence=new_version,
            actor_user_id=user.id,
            event_type="shot_taken",
            payload={
                "hole": game.state.get("current_hole", 1),
                "angle": body.angle,
                "power": body.power,
                "club": body.club,
            },
            state=new_state,
        )
    )
    _settle_practice_match(db, room_id, new_state)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try your shot again") from exc
    db.refresh(game)
    response = _golf_game_response(game, user, db)
    await room_updates.publish(room_id, game.version)
    return response


@app.post("/rooms/{room_id}/polo/scores")
async def submit_polo_score(
    room_id: int,
    body: PoloGoalsSubmission,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    game = _get_polo_game(db, room_id, user.id)
    try:
        new_state = polo.submit_goals(game.state, user.id, body.goals)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    _stamp_turn_started_at(game.state, new_state, game.created_at)
    new_version = game.version + 1
    updated = db.execute(
        update(models.PoloGame)
        .where(
            models.PoloGame.id == game.id,
            models.PoloGame.version == game.version,
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try your score again")

    db.add(
        models.PoloGameEvent(
            game_id=game.id,
            sequence=new_version,
            actor_user_id=user.id,
            event_type="chukka_score_submitted",
            payload={
                "chukka": game.state["current_chukka"],
                "goals": body.goals,
            },
            state=new_state,
        )
    )
    _settle_practice_match(db, room_id, new_state)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try your score again") from exc
    db.refresh(game)
    response = _polo_game_response(game, user, db)
    await room_updates.publish(room_id, game.version)
    return response


@app.post("/rooms/{room_id}/snooker/scores")
async def submit_snooker_frame_score(
    room_id: int,
    body: SnookerFrameScoreSubmission,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    game = _get_snooker_game(db, room_id, user.id)
    if game.state.get("mode") == "table":
        raise HTTPException(409, "Submit a shot on the Snooker table")
    try:
        new_state = snooker.submit_frame_score(game.state, user.id, body.break_points)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    _stamp_turn_started_at(game.state, new_state, game.created_at)
    new_version = game.version + 1
    updated = db.execute(
        update(models.SnookerGame)
        .where(
            models.SnookerGame.id == game.id,
            models.SnookerGame.version == game.version,
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The match changed; refresh and try your score again")

    db.add(
        models.SnookerGameEvent(
            game_id=game.id,
            sequence=new_version,
            actor_user_id=user.id,
            event_type="frame_score_submitted",
            payload={
                "frame": game.state["current_frame"],
                "break_points": body.break_points,
            },
            state=new_state,
        )
    )
    _settle_practice_match(db, room_id, new_state)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The match changed; refresh and try your score again") from exc
    db.refresh(game)
    response = _snooker_game_response(game, user, db)
    await room_updates.publish(room_id, game.version)
    return response


@app.post("/rooms/{room_id}/snooker/shots")
async def submit_snooker_shot(
    room_id: int,
    body: SnookerShotSubmission,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    game = _get_snooker_game(db, room_id, user.id)
    try:
        new_state = snooker.take_shot(
            game.state,
            user.id,
            body.angle,
            body.power,
            body.cue_x,
            body.cue_y,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    _stamp_turn_started_at(game.state, new_state, game.created_at)
    new_version = game.version + 1
    updated = db.execute(
        update(models.SnookerGame)
        .where(
            models.SnookerGame.id == game.id,
            models.SnookerGame.version == game.version,
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The match changed; refresh and try your shot again")

    db.add(
        models.SnookerGameEvent(
            game_id=game.id,
            sequence=new_version,
            actor_user_id=user.id,
            event_type="shot_taken",
            payload={
                "angle": body.angle,
                "power": body.power,
                "cue_x": body.cue_x,
                "cue_y": body.cue_y,
                "result": new_state["last_shot"],
            },
            state=new_state,
        )
    )
    _settle_practice_match(db, room_id, new_state)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The match changed; refresh and try your shot again") from exc
    db.refresh(game)
    response = _snooker_game_response(game, user, db)
    await room_updates.publish(room_id, game.version)
    return response


@app.post("/rooms/{room_id}/snooker/start-table")
async def start_snooker_table_match(
    room_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    game = _get_snooker_game(db, room_id, user.id)
    if game.status != "active":
        raise HTTPException(409, "Only an active match can be restarted as a table game")
    if game.state.get("mode") == "table":
        raise HTTPException(409, "This match already uses the Snooker table")
    room = db.get(models.PracticeRoom, room_id)
    if room is not None and room.stake_kobo > 0:
        raise HTTPException(409, "A staked match cannot be restarted")

    player_ids = [player["user_id"] for player in game.state["players"]]
    new_state = snooker.initial_match_state(player_ids)
    _stamp_turn_started_at(game.state, new_state, game.created_at)
    new_version = game.version + 1
    updated = db.execute(
        update(models.SnookerGame)
        .where(
            models.SnookerGame.id == game.id,
            models.SnookerGame.version == game.version,
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The match changed; refresh before starting the table")

    db.add(
        models.SnookerGameEvent(
            game_id=game.id,
            sequence=new_version,
            actor_user_id=user.id,
            event_type="table_match_started",
            payload={"game_id": "snooker", "restarted_from": "scorecard"},
            state=new_state,
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The match changed; refresh before starting the table") from exc
    db.refresh(game)
    response = _snooker_game_response(game, user, db)
    await room_updates.publish(room_id, game.version)
    return response


@app.post("/rooms/{room_id}/moves")
async def play_draughts_move(
    room_id: int,
    body: DraughtsMove,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    _require_game_player(db, room_id, user.id)
    if room.game_id != "draughts":
        raise HTTPException(409, "This room does not use Draughts moves")
    game = db.scalar(
        select(models.DraughtsGame).where(models.DraughtsGame.room_id == room_id)
    )
    if not game:
        raise HTTPException(409, "The game has not started")

    try:
        new_state = draughts.apply_move(
            game.state,
            user.id,
            body.from_x,
            body.from_y,
            body.to_x,
            body.to_y,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    _stamp_turn_started_at(game.state, new_state, game.created_at)
    new_version = game.version + 1
    updated = db.execute(
        update(models.DraughtsGame)
        .where(
            models.DraughtsGame.id == game.id,
            models.DraughtsGame.version == game.version,
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try your move again")

    db.add(
        models.PracticeGameEvent(
            game_id=game.id,
            sequence=new_version,
            actor_user_id=user.id,
            event_type="move",
            payload={
                "from_x": body.from_x,
                "from_y": body.from_y,
                "to_x": body.to_x,
                "to_y": body.to_y,
            },
            state=new_state,
        )
    )
    _settle_practice_match(db, room_id, new_state)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try your move again") from exc
    db.refresh(game)
    response = _game_response(game, user, db)
    await room_updates.publish(room_id, game.version)
    return response


@app.post("/rooms/{room_id}/roll")
async def roll_ludo_die(
    room_id: int,
    body: LudoRoll,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    game = _get_ludo_game(db, room_id, user.id)
    fairness = game.state.get("_fairness")
    nonces = [game.version * 2, game.version * 2 + 1]
    if fairness is None:
        values = [secrets.randbelow(6) + 1, secrets.randbelow(6) + 1]
        payload = {"values": values}
    else:
        try:
            values = [
                fair_dice.roll_value(fairness["server_seed"], body.client_seed, nonce)
                for nonce in nonces
            ]
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        payload = {
            "values": values,
            "client_seed": body.client_seed,
            "nonces": nonces,
        }
    try:
        new_state = ludo.roll_dice(game.state, user.id, values)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    response = _save_ludo_action(
        db,
        game,
        user,
        new_state,
        "die_rolled",
        payload,
    )
    await room_updates.publish(room_id, response["version"])
    return response


@app.post("/rooms/{room_id}/tokens/move")
async def move_ludo_token(
    room_id: int,
    body: LudoTokenMove,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    game = _get_ludo_game(db, room_id, user.id)
    if game.status != "active":
        raise HTTPException(409, "The game has finished")
    if game.state["turn_user_id"] != user.id or not ludo.pending_dice(game.state):
        raise HTTPException(409, "Roll both dice on your turn before moving a token")
    try:
        new_state = ludo.move_token(
            game.state,
            user.id,
            body.token_index,
            body.die_index,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    response = _save_ludo_action(
        db,
        game,
        user,
        new_state,
        "token_moved",
        {"token_index": body.token_index, "die_index": body.die_index},
    )
    await room_updates.publish(room_id, response["version"])
    return response


@app.post("/rooms/{room_id}/cards/play")
async def play_whot_card(
    room_id: int,
    body: WhotCardPlay,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    game = _get_whot_game(db, room_id, user.id)
    try:
        new_state = whot.play_card(game.state, user.id, body.card_id, body.chosen_suit)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    response = _save_whot_action(
        db,
        game,
        user,
        new_state,
        "card_played",
        {"card_id": body.card_id, "chosen_suit": body.chosen_suit},
    )
    await room_updates.publish(room_id, response["version"])
    return response


@app.post("/rooms/{room_id}/cards/draw")
async def draw_whot_card(
    room_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    game = _get_whot_game(db, room_id, user.id)
    try:
        new_state = whot.draw_card(game.state, user.id)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    response = _save_whot_action(
        db,
        game,
        user,
        new_state,
        "card_drawn",
        {},
    )
    await room_updates.publish(room_id, response["version"])
    return response


@app.get("/wallet")
def wallet(user: models.User = Depends(current_user), db: Session = Depends(get_db)):
    entries = db.scalars(
        select(models.LedgerEntry)
        .where(models.LedgerEntry.user_id == user.id)
        .order_by(models.LedgerEntry.created_at.desc(), models.LedgerEntry.id.desc())
        .limit(30)
    ).all()
    withdrawals = db.scalars(
        select(models.WalletWithdrawal)
        .where(models.WalletWithdrawal.user_id == user.id)
        .order_by(models.WalletWithdrawal.created_at.desc())
        .limit(10)
    ).all()
    deposits = db.scalars(
        select(models.WalletDeposit)
        .where(models.WalletDeposit.user_id == user.id)
        .order_by(models.WalletDeposit.created_at.desc())
        .limit(10)
    ).all()
    return {
        "currency": "NGN",
        "available_kobo": _wallet_balance(db, user.id),
        "locked_kobo": _wallet_balance(db, user.id, "locked"),
        "recent_entries": [
            {
                "account": entry.account,
                "amount_kobo": entry.amount,
                "reference": entry.ref,
                "created_at": entry.created_at,
            }
            for entry in entries
        ],
        "withdrawals": [
            {
                "id": withdrawal.id,
                "amount_kobo": withdrawal.amount_kobo,
                "reference": withdrawal.reference,
                "status": withdrawal.status,
                "status_detail": withdrawal.status_detail,
                "created_at": withdrawal.created_at,
            }
            for withdrawal in withdrawals
        ],
        "deposits": [
            {
                "reference": deposit.reference,
                "amount_kobo": deposit.amount_kobo,
                "status": deposit.status,
                "status_detail": deposit.status_detail,
                "created_at": deposit.created_at,
            }
            for deposit in deposits
        ],
    }


def _admin_user_payload(
    db: Session,
    target: models.User,
    balances: dict[str, int] | None = None,
) -> dict[str, Any]:
    balances = balances or {
        "available": _wallet_balance(db, target.id, "available"),
        "locked": _wallet_balance(db, target.id, "locked"),
    }
    return {
        "id": target.id,
        "username": target.username,
        "display_name": target.display_name or target.username,
        "email": target.email,
        "email_verified": target.email_verified_at is not None,
        "role": target.role,
        "is_active": target.is_active,
        "created_at": target.created_at,
        "available_kobo": balances.get("available", 0),
        "locked_kobo": balances.get("locked", 0),
    }


def _require_another_active_admin(db: Session, target: models.User) -> None:
    active_admins = db.scalar(
        select(func.count(models.User.id)).where(
            models.User.role == "admin",
            models.User.is_active.is_(True),
        )
    ) or 0
    if target.is_active and active_admins <= 1:
        raise HTTPException(409, "At least one active administrator must remain")


def _lock_active_admin_accounts(db: Session) -> None:
    db.scalars(
        select(models.User.id)
        .where(
            models.User.role == "admin",
            models.User.is_active.is_(True),
        )
        .order_by(models.User.id)
        .with_for_update()
    ).all()


@app.get("/admin/users")
def admin_users(
    search: str = Query(default="", max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    game_id: str | None = Query(default=None, max_length=24),
    min_win_rate: float | None = Query(default=None, ge=0, le=100),
    max_win_rate: float | None = Query(default=None, ge=0, le=100),
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    if game_id is not None and game_id not in {
        "draughts",
        "chess",
        "golf",
        "polo",
        "snooker",
        "ludo",
        "whot",
    }:
        raise HTTPException(422, "Invalid game filter")

    criteria = []
    search_term = search.strip().lower()
    if search_term:
        criteria.append(
            or_(
                func.lower(models.User.username).contains(
                    search_term, autoescape=True
                ),
                func.lower(func.coalesce(models.User.display_name, "")).contains(
                    search_term, autoescape=True
                ),
                func.lower(func.coalesce(models.User.email, "")).contains(
                    search_term, autoescape=True
                ),
            )
        )

    user_order = (models.User.created_at.desc(), models.User.id.desc())
    if (
        min_win_rate is not None
        and max_win_rate is not None
        and min_win_rate > max_win_rate
    ):
        raise HTTPException(422, "Minimum win rate cannot exceed maximum win rate")

    if (
        game_id is not None
        or min_win_rate is not None
        or max_win_rate is not None
    ):
        candidate_ids = db.scalars(
            select(models.User.id).where(*criteria).order_by(*user_order)
        ).all()
        all_match_stats = _admin_user_match_stats(db, candidate_ids)
        filtered_ids = []
        for candidate_id in candidate_ids:
            candidate_stats = all_match_stats[candidate_id]
            if game_id is not None:
                candidate_stats = candidate_stats["games"].get(game_id)
                if candidate_stats is None:
                    continue
            if (
                min_win_rate is not None
                and candidate_stats["win_rate"] < min_win_rate
            ):
                continue
            if (
                max_win_rate is not None
                and candidate_stats["win_rate"] > max_win_rate
            ):
                continue
            filtered_ids.append(candidate_id)

        total = len(filtered_ids)
        page_ids = filtered_ids[offset:offset + limit]
        targets = db.scalars(
            select(models.User)
            .where(models.User.id.in_(page_ids))
            .order_by(*user_order)
        ).all() if page_ids else []
        match_stats = {
            user_id: all_match_stats[user_id]
            for user_id in page_ids
        }
    else:
        total = db.scalar(
            select(func.count(models.User.id)).where(*criteria)
        ) or 0
        targets = db.scalars(
            select(models.User)
            .where(*criteria)
            .order_by(*user_order)
            .limit(limit)
            .offset(offset)
        ).all()
        match_stats = _admin_user_match_stats(
            db,
            [target.id for target in targets],
        )

    balances: dict[int, dict[str, int]] = {
        target.id: {"available": 0, "locked": 0}
        for target in targets
    }
    if balances:
        balance_rows = db.execute(
            select(
                models.LedgerEntry.user_id,
                models.LedgerEntry.account,
                func.coalesce(func.sum(models.LedgerEntry.amount), 0),
            )
            .where(
                models.LedgerEntry.user_id.in_(balances),
                models.LedgerEntry.account.in_(("available", "locked")),
            )
            .group_by(
                models.LedgerEntry.user_id,
                models.LedgerEntry.account,
            )
        ).all()
        for user_id, account, amount in balance_rows:
            balances[user_id][account] = int(amount)
    return {
        "users": [
            {
                **_admin_user_payload(db, target, balances[target.id]),
                "match_stats": match_stats[target.id],
            }
            for target in targets
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@app.get("/admin/users/{user_id}/stats")
def admin_user_stats(
    user_id: int,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    target = db.get(models.User, user_id)
    if target is None:
        raise HTTPException(404, "User account not found")
    return _build_player_profile(target, db)


@app.patch("/admin/users/{user_id}")
async def admin_update_user(
    user_id: int,
    body: AdminUserUpdate,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    _lock_active_admin_accounts(db)
    target = db.scalar(
        select(models.User).where(models.User.id == user_id).with_for_update()
    )
    if target is None:
        raise HTTPException(404, "User account not found")

    display_name = body.display_name.strip()
    if len(display_name) < 2:
        raise HTTPException(422, "Display name must contain at least two characters")
    email_value = body.email.strip() if body.email else ""
    normalized_email = _normalize_email(email_value) if email_value else None
    if normalized_email and db.scalar(
        select(models.User.id).where(
            models.User.email == normalized_email,
            models.User.id != target.id,
        )
    ):
        raise HTTPException(409, "Email address already in use")

    role_changed = target.role != body.role
    if role_changed:
        if target.id == user.id:
            raise HTTPException(409, "You cannot change your own administrator role")
        if body.role == "host":
            raise HTTPException(409, "Host access must be approved through the Host application queue")
        if target.role == "admin" and body.role != "admin":
            _require_another_active_admin(db, target)

    changed_fields = []
    if target.display_name != display_name:
        target.display_name = display_name
        changed_fields.append("display_name")
    if target.email != normalized_email:
        target.email = normalized_email
        target.email_verified_at = None
        changed_fields.append("email")
    if role_changed:
        target.role = body.role
        target.auth_version += 1
        changed_fields.append("role")

    if changed_fields:
        db.add(
            models.AdminUserAction(
                admin_user_id=user.id,
                target_user_id=target.id,
                action="role_changed" if "role" in changed_fields else "profile_updated",
                changed_fields=changed_fields,
            )
        )
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "Email address already in use") from exc
        if role_changed:
            await room_updates.disconnect_user(target.id)
    return _admin_user_payload(db, target)


@app.patch("/admin/users/{user_id}/status")
async def admin_update_user_status(
    user_id: int,
    body: AdminUserStatusUpdate,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    _lock_active_admin_accounts(db)
    target = db.scalar(
        select(models.User).where(models.User.id == user_id).with_for_update()
    )
    if target is None:
        raise HTTPException(404, "User account not found")
    if target.is_active == body.is_active:
        return _admin_user_payload(db, target)
    if not body.is_active:
        if target.id == user.id:
            raise HTTPException(409, "You cannot deactivate your own administrator account")
        if target.role == "admin":
            _require_another_active_admin(db, target)

    target.is_active = body.is_active
    target.auth_version += 1
    db.add(
        models.AdminUserAction(
            admin_user_id=user.id,
            target_user_id=target.id,
            action="reactivated" if body.is_active else "deactivated",
            changed_fields=["is_active"],
        )
    )
    db.commit()
    if not body.is_active:
        await room_updates.disconnect_user(target.id)
    return _admin_user_payload(db, target)


@app.post("/admin/wallet/topups", status_code=201)
def admin_wallet_topup(
    body: AdminWalletTopUpRequest,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    reference = body.reference.strip()
    if db.scalar(
        select(models.AdminWalletTopUp.id).where(
            models.AdminWalletTopUp.reference == reference
        )
    ):
        raise HTTPException(409, "That top-up reference has already been used")
    target = db.scalar(
        select(models.User)
        .where(models.User.username == body.username.lower())
        .with_for_update()
    )
    if target is None:
        raise HTTPException(404, "Player account not found")
    if not target.is_active:
        raise HTTPException(409, "Cannot top up a deactivated account")
    topup = models.AdminWalletTopUp(
        user_id=target.id,
        admin_user_id=user.id,
        amount_kobo=body.amount_kobo,
        reference=reference,
        reason=body.reason.strip(),
    )
    db.add(topup)
    db.add(
        models.LedgerEntry(
            user_id=target.id,
            account="available",
            amount=body.amount_kobo,
            ref=f"topup:{reference}",
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "That top-up reference has already been used") from exc
    return {
        "username": target.username,
        "amount_kobo": body.amount_kobo,
        "available_kobo": _wallet_balance(db, target.id),
        "reference": reference,
    }


@app.get("/admin/wallet/topups")
def admin_wallet_topups(
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    rows = db.execute(
        select(
            models.AdminWalletTopUp,
            models.User.username,
        )
        .join(models.User, models.User.id == models.AdminWalletTopUp.user_id)
        .order_by(models.AdminWalletTopUp.created_at.desc())
        .limit(100)
    ).all()
    return [
        {
            "username": username,
            "amount_kobo": topup.amount_kobo,
            "reference": topup.reference,
            "reason": topup.reason,
            "created_at": topup.created_at,
        }
        for topup, username in rows
    ]


class PaystackAPIError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class PaystackTransportError(Exception):
    pass


def _paystack_request(method: str, path: str, payload: dict | None = None):
    secret = os.getenv("PAYSTACK_SECRET_KEY")
    if not secret:
        raise HTTPException(503, "Paystack withdrawals are not configured")
    try:
        response = httpx.request(
            method,
            f"https://api.paystack.co{path}",
            headers={"Authorization": f"Bearer {secret}"},
            json=payload,
            timeout=20,
        )
    except (httpx.TimeoutException, httpx.RequestError) as exc:
        raise PaystackTransportError from exc
    try:
        response_body = response.json()
    except ValueError as exc:
        raise PaystackAPIError("Paystack returned an unreadable response") from exc
    if (
        not response.is_success
        or not isinstance(response_body, dict)
        or response_body.get("status") is not True
    ):
        message = (
            response_body.get("message")
            if isinstance(response_body, dict)
            else None
        )
        raise PaystackAPIError(
            message if isinstance(message, str) else "Paystack rejected the request"
        )
    return response_body.get("data")


def _finish_wallet_deposit(
    db: Session,
    deposit: models.WalletDeposit,
    status: str,
    detail: str | None = None,
) -> None:
    if deposit.status != "pending":
        return
    now = models.now()
    if status == "success":
        db.add(
            models.LedgerEntry(
                user_id=deposit.user_id,
                account="available",
                amount=deposit.amount_kobo,
                ref=f"deposit:{deposit.reference}:credit",
            )
        )
    deposit.status = status
    deposit.status_detail = detail
    deposit.updated_at = now
    deposit.settled_at = now


def _finish_wallet_withdrawal(
    db: Session,
    withdrawal: models.WalletWithdrawal,
    status: str,
    detail: str | None = None,
) -> None:
    if withdrawal.status != "processing":
        return
    now = models.now()
    db.add(
        models.LedgerEntry(
            user_id=withdrawal.user_id,
            account="locked",
            amount=-withdrawal.amount_kobo,
            ref=f"withdrawal:{withdrawal.reference}:settle",
        )
    )
    if status == "failed":
        db.add(
            models.LedgerEntry(
                user_id=withdrawal.user_id,
                account="available",
                amount=withdrawal.amount_kobo,
                ref=f"withdrawal:{withdrawal.reference}:refund",
            )
        )
    withdrawal.status = status
    withdrawal.status_detail = detail
    withdrawal.updated_at = now
    withdrawal.settled_at = now


@app.get("/payments/paystack/banks")
def paystack_banks(user: models.User = Depends(current_user)):
    del user
    try:
        banks = _paystack_request("GET", "/bank?country=nigeria&currency=NGN")
    except PaystackAPIError as exc:
        raise HTTPException(502, exc.message) from exc
    except PaystackTransportError as exc:
        raise HTTPException(503, "Could not reach Paystack; try again") from exc
    if not isinstance(banks, list):
        raise HTTPException(502, "Paystack returned an invalid bank list")
    return [
        {"name": bank["name"], "code": str(bank["code"])}
        for bank in banks
        if isinstance(bank, dict) and bank.get("name") and bank.get("code")
    ]


@app.post("/wallet/deposits", status_code=201)
def initialize_wallet_deposit(
    body: WalletDepositRequest,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if not os.getenv("PAYSTACK_SECRET_KEY"):
        raise HTTPException(503, "Paystack wallet funding is not configured")
    email = _normalize_email(body.email)
    reference = f"ausplay-deposit-{body.request_key}"
    existing = db.scalar(
        select(models.WalletDeposit).where(
            models.WalletDeposit.user_id == user.id,
            models.WalletDeposit.reference == reference,
        )
    )
    if existing is not None:
        if existing.amount_kobo != body.amount_kobo:
            raise HTTPException(409, "This payment request key was already used for a different amount")
        if existing.authorization_url:
            return {
                "reference": existing.reference,
                "status": existing.status,
                "authorization_url": existing.authorization_url,
            }
        raise HTTPException(409, "This payment request is already being processed; use a new request")

    deposit = models.WalletDeposit(
        user_id=user.id,
        amount_kobo=body.amount_kobo,
        reference=reference,
        status="pending",
    )
    db.add(deposit)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Payment request could not be created; try again") from exc

    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
    callback_url = f"{frontend_url}/?payment=wallet&reference={reference}#predictions"
    try:
        transaction = _paystack_request(
            "POST",
            "/transaction/initialize",
            {
                "email": email,
                "amount": body.amount_kobo,
                "currency": "NGN",
                "reference": reference,
                "callback_url": callback_url,
                "metadata": {
                    "user_id": user.id,
                    "purpose": "ausplay_wallet_funding",
                },
            },
        )
    except PaystackAPIError as exc:
        deposit.status = "failed"
        deposit.status_detail = exc.message[:240]
        deposit.updated_at = models.now()
        deposit.settled_at = models.now()
        db.commit()
        raise HTTPException(502, exc.message) from exc
    except PaystackTransportError as exc:
        deposit.status_detail = "Could not confirm checkout initialization; retry with a new payment request"
        deposit.updated_at = models.now()
        db.commit()
        raise HTTPException(503, deposit.status_detail) from exc
    if (
        not isinstance(transaction, dict)
        or transaction.get("reference") != reference
        or not isinstance(transaction.get("authorization_url"), str)
        or not transaction["authorization_url"].startswith("https://checkout.paystack.com/")
    ):
        deposit.status = "failed"
        deposit.status_detail = "Paystack returned an invalid checkout response"
        deposit.updated_at = models.now()
        deposit.settled_at = models.now()
        db.commit()
        raise HTTPException(502, deposit.status_detail)

    deposit.authorization_url = transaction["authorization_url"]
    deposit.updated_at = models.now()
    db.commit()
    return {
        "reference": reference,
        "status": deposit.status,
        "authorization_url": deposit.authorization_url,
    }


@app.post("/wallet/deposits/{reference}/verify")
def verify_wallet_deposit(
    reference: str,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    deposit = db.scalar(
        select(models.WalletDeposit)
        .where(
            models.WalletDeposit.reference == reference,
            models.WalletDeposit.user_id == user.id,
        )
        .with_for_update()
    )
    if deposit is None:
        raise HTTPException(404, "Wallet deposit not found")
    if deposit.status != "pending":
        return {
            "reference": deposit.reference,
            "status": deposit.status,
            "amount_kobo": deposit.amount_kobo,
        }
    try:
        transaction = _paystack_request("GET", f"/transaction/verify/{reference}")
    except PaystackAPIError as exc:
        raise HTTPException(502, exc.message) from exc
    except PaystackTransportError as exc:
        raise HTTPException(503, "Could not verify the payment with Paystack; try again") from exc
    if not isinstance(transaction, dict) or transaction.get("reference") != reference:
        raise HTTPException(502, "Paystack returned an invalid transaction verification response")
    provider_amount = transaction.get("amount")
    if (
        transaction.get("currency") != "NGN"
        or isinstance(provider_amount, bool)
        or provider_amount != deposit.amount_kobo
    ):
        raise HTTPException(409, "Paystack payment amount does not match the requested wallet funding")
    if transaction.get("status") == "success":
        _finish_wallet_deposit(db, deposit, "success")
    elif transaction.get("status") in {"failed", "abandoned"}:
        _finish_wallet_deposit(db, deposit, "failed", "Paystack payment was not completed")
    db.commit()
    return {
        "reference": deposit.reference,
        "status": deposit.status,
        "amount_kobo": deposit.amount_kobo,
    }


@app.post("/wallet/withdrawals", status_code=202)
def request_wallet_withdrawal(
    body: WalletWithdrawalRequest,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    reference = f"ausplay-withdraw-{body.request_key}"
    existing = db.scalar(
        select(models.WalletWithdrawal).where(
            models.WalletWithdrawal.reference == reference,
            models.WalletWithdrawal.user_id == user.id,
        )
    )
    if existing is not None:
        return {
            "reference": existing.reference,
            "status": existing.status,
            "amount_kobo": existing.amount_kobo,
        }
    if _wallet_balance(db, user.id) < body.amount_kobo:
        raise HTTPException(422, "Your available NGN balance is too low")
    try:
        recipient = _paystack_request(
            "POST",
            "/transferrecipient",
            {
                "type": "nuban",
                "name": body.account_name.strip(),
                "account_number": body.account_number,
                "bank_code": body.bank_code,
                "currency": "NGN",
            },
        )
    except PaystackAPIError as exc:
        raise HTTPException(422, exc.message) from exc
    except PaystackTransportError as exc:
        raise HTTPException(503, "Could not reach Paystack; no withdrawal was created") from exc
    if not isinstance(recipient, dict) or not recipient.get("recipient_code"):
        raise HTTPException(502, "Paystack did not return a transfer recipient")

    locked_user = db.scalar(
        select(models.User)
        .where(models.User.id == user.id)
        .with_for_update()
    )
    if locked_user is None:
        raise HTTPException(401, "Not authenticated")
    if _wallet_balance(db, user.id) < body.amount_kobo:
        raise HTTPException(422, "Your available NGN balance changed; refresh and try again")
    withdrawal = models.WalletWithdrawal(
        user_id=user.id,
        amount_kobo=body.amount_kobo,
        bank_code=body.bank_code,
        recipient_code=recipient["recipient_code"],
        reference=reference,
    )
    db.add(withdrawal)
    _move_wallet_funds(
        db,
        user.id,
        body.amount_kobo,
        "available",
        "locked",
        f"withdrawal:{reference}:request",
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        existing = db.scalar(
            select(models.WalletWithdrawal).where(
                models.WalletWithdrawal.reference == reference
            )
        )
        if existing and existing.user_id == user.id:
            return {
                "reference": existing.reference,
                "status": existing.status,
                "amount_kobo": existing.amount_kobo,
            }
        raise HTTPException(409, "Withdrawal request could not be created") from exc

    try:
        transfer = _paystack_request(
            "POST",
            "/transfer",
            {
                "source": "balance",
                "amount": body.amount_kobo,
                "recipient": withdrawal.recipient_code,
                "reason": "AusPlay wallet withdrawal",
                "reference": withdrawal.reference,
                "currency": "NGN",
            },
        )
    except PaystackAPIError as exc:
        _finish_wallet_withdrawal(db, withdrawal, "failed", exc.message[:240])
        db.commit()
        raise HTTPException(502, exc.message) from exc
    except PaystackTransportError:
        withdrawal.status_detail = "Transfer status is unknown; awaiting Paystack webhook confirmation"
        withdrawal.updated_at = models.now()
        db.commit()
        return {
            "reference": withdrawal.reference,
            "status": "processing",
            "amount_kobo": withdrawal.amount_kobo,
            "status_detail": withdrawal.status_detail,
        }

    if not isinstance(transfer, dict):
        withdrawal.status_detail = "Paystack returned an incomplete transfer response; awaiting webhook confirmation"
        withdrawal.updated_at = models.now()
        db.commit()
        return {
            "reference": withdrawal.reference,
            "status": "processing",
            "amount_kobo": withdrawal.amount_kobo,
            "status_detail": withdrawal.status_detail,
        }
    withdrawal.transfer_code = transfer.get("transfer_code")
    provider_status = transfer.get("status")
    if provider_status == "success":
        _finish_wallet_withdrawal(db, withdrawal, "success")
    elif provider_status == "failed":
        _finish_wallet_withdrawal(db, withdrawal, "failed", "Paystack transfer failed")
    else:
        withdrawal.status_detail = (
            "Paystack requires additional transfer approval"
            if provider_status == "otp"
            else "Awaiting Paystack transfer confirmation"
        )
        withdrawal.updated_at = models.now()
    db.commit()
    return {
        "reference": withdrawal.reference,
        "status": withdrawal.status,
        "amount_kobo": withdrawal.amount_kobo,
        "status_detail": withdrawal.status_detail,
    }


@app.post("/payments/paystack/webhook")
async def paystack_webhook(request: Request, db: Session = Depends(get_db)):
    secret = os.getenv("PAYSTACK_SECRET_KEY")
    if not secret:
        raise HTTPException(503, "Paystack webhook verification is not configured")
    raw_body = await request.body()
    supplied_signature = request.headers.get("x-paystack-signature", "")
    expected_signature = hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha512,
    ).hexdigest()
    if not hmac.compare_digest(supplied_signature, expected_signature):
        raise HTTPException(401, "Invalid Paystack webhook signature")
    try:
        event = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise HTTPException(400, "Invalid Paystack webhook payload") from exc
    if not isinstance(event, dict):
        raise HTTPException(400, "Invalid Paystack webhook payload")
    event_name = event.get("event")
    data = event.get("data")
    if event_name in {"charge.success", "charge.failed"}:
        reference = data.get("reference") if isinstance(data, dict) else None
        if not isinstance(reference, str):
            raise HTTPException(400, "Paystack payment webhook is missing its reference")
        deposit = db.scalar(
            select(models.WalletDeposit)
            .where(models.WalletDeposit.reference == reference)
            .with_for_update()
        )
        if deposit is None:
            logger.warning("Paystack payment webhook had unknown reference %s", reference)
            return {"received": True}
        if event_name == "charge.success":
            amount = data.get("amount")
            if (
                data.get("status") != "success"
                or data.get("currency") != "NGN"
                or isinstance(amount, bool)
                or amount != deposit.amount_kobo
            ):
                raise HTTPException(400, "Paystack payment webhook does not match the requested deposit")
            _finish_wallet_deposit(db, deposit, "success")
        else:
            _finish_wallet_deposit(
                db,
                deposit,
                "failed",
                "Paystack payment was not completed",
            )
        db.commit()
        return {"received": True}
    if event_name not in {"transfer.success", "transfer.failed", "transfer.reversed"}:
        return {"received": True}
    reference = data.get("reference") if isinstance(data, dict) else None
    if not isinstance(reference, str):
        raise HTTPException(400, "Paystack transfer webhook is missing its reference")
    withdrawal = db.scalar(
        select(models.WalletWithdrawal)
        .where(models.WalletWithdrawal.reference == reference)
        .with_for_update()
    )
    if withdrawal is None:
        logger.warning("Paystack transfer webhook had unknown reference %s", reference)
        return {"received": True}
    if event_name == "transfer.success":
        _finish_wallet_withdrawal(db, withdrawal, "success")
    elif event_name == "transfer.reversed" and withdrawal.status == "success":
        db.add(
            models.LedgerEntry(
                user_id=withdrawal.user_id,
                account="available",
                amount=withdrawal.amount_kobo,
                ref=f"withdrawal:{withdrawal.reference}:reversal",
            )
        )
        withdrawal.status = "reversed"
        withdrawal.status_detail = "Paystack reversed the transfer; funds were returned to your wallet"
        withdrawal.updated_at = models.now()
    else:
        _finish_wallet_withdrawal(
            db,
            withdrawal,
            "failed",
            "Paystack reported a failed transfer",
        )
    db.commit()
    return {"received": True}


@app.get("/admin/wallet/withdrawals")
def admin_wallet_withdrawals(
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    return [
        {
            "id": withdrawal.id,
            "username": username,
            "amount_kobo": withdrawal.amount_kobo,
            "reference": withdrawal.reference,
            "transfer_code": withdrawal.transfer_code,
            "status": withdrawal.status,
            "status_detail": withdrawal.status_detail,
            "created_at": withdrawal.created_at,
        }
        for withdrawal, username in db.execute(
            select(models.WalletWithdrawal, models.User.username)
            .join(models.User, models.User.id == models.WalletWithdrawal.user_id)
            .where(models.WalletWithdrawal.status == "processing")
            .order_by(models.WalletWithdrawal.created_at)
            .limit(100)
        ).all()
    ]


@app.post("/admin/wallet/withdrawals/{withdrawal_id}/finalize")
def finalize_paystack_withdrawal(
    withdrawal_id: int,
    body: PaystackTransferOTP,
    user: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    _require_admin(user)
    withdrawal = db.scalar(
        select(models.WalletWithdrawal)
        .where(models.WalletWithdrawal.id == withdrawal_id)
        .with_for_update()
    )
    if withdrawal is None:
        raise HTTPException(404, "Withdrawal not found")
    if withdrawal.status != "processing" or not withdrawal.transfer_code:
        raise HTTPException(409, "This withdrawal is not awaiting Paystack OTP approval")
    try:
        transfer = _paystack_request(
            "POST",
            "/transfer/finalize_transfer",
            {"transfer_code": withdrawal.transfer_code, "otp": body.otp},
        )
    except PaystackAPIError as exc:
        raise HTTPException(422, exc.message) from exc
    except PaystackTransportError as exc:
        raise HTTPException(503, "Could not reach Paystack; the transfer remains pending") from exc
    if not isinstance(transfer, dict):
        raise HTTPException(502, "Paystack returned an invalid transfer response")
    provider_status = transfer.get("status")
    if provider_status == "success":
        _finish_wallet_withdrawal(db, withdrawal, "success")
    elif provider_status == "failed":
        _finish_wallet_withdrawal(db, withdrawal, "failed", "Paystack transfer failed")
    else:
        withdrawal.status_detail = "Awaiting Paystack transfer confirmation"
        withdrawal.updated_at = models.now()
    db.commit()
    return {
        "id": withdrawal.id,
        "status": withdrawal.status,
        "status_detail": withdrawal.status_detail,
    }


def _require_game_player(db: Session, room_id: int, user_id: int) -> None:
    seat = db.scalar(
        select(models.PracticeRoomSeat).where(
            models.PracticeRoomSeat.room_id == room_id,
            models.PracticeRoomSeat.user_id == user_id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
    )
    if not seat:
        raise HTTPException(403, "You are not a player in this room")


def _practice_room_message_response(
    message: models.PracticeRoomMessage,
    username: str,
) -> dict:
    return {
        "id": message.id,
        "username": username,
        "content": message.content,
        "created_at": message.created_at,
    }


def _game_dispute_snapshot(game_id: str, state: dict) -> dict:
    if game_id == "ludo":
        return {key: value for key, value in state.items() if key != "_fairness"}
    if game_id == "whot":
        return {
            "players": [
                {"user_id": player["user_id"], "card_count": len(player["hand"])}
                for player in state["players"]
            ],
            "discard_top": state["discard_pile"][-1],
            "current_suit": state["current_suit"],
            "turn_user_id": state["turn_user_id"],
            "status": state["status"],
            "winner_user_id": state["winner_user_id"],
        }
    return state


def _game_dispute_response(dispute: models.GameDispute) -> dict:
    return {
        "id": dispute.id,
        "room_id": dispute.room_id,
        "game_id": dispute.game_id,
        "game_version": dispute.game_version,
        "snapshot": dispute.snapshot,
        "details": dispute.details,
        "status": dispute.status,
        "resolution": dispute.resolution,
        "created_at": dispute.created_at,
        "reviewed_at": dispute.reviewed_at,
    }


def _room_game_version(db: Session, room: models.PracticeRoom) -> int | None:
    game_models = {
        "draughts": models.DraughtsGame,
        "chess": models.ChessGame,
        "golf": models.GolfGame,
        "polo": models.PoloGame,
        "snooker": models.SnookerGame,
        "ludo": models.LudoGame,
        "whot": models.WhotGame,
        "football": models.FootballGame,
    }
    game_model = game_models.get(room.game_id)
    if game_model is None:
        return None
    return db.scalar(select(game_model.version).where(game_model.room_id == room.id))


def _stamp_turn_started_at(
    previous_state: dict[str, Any],
    next_state: dict[str, Any],
    game_created_at: datetime,
) -> None:
    if next_state.get("turn_user_id") != previous_state.get("turn_user_id"):
        next_state["turn_started_at"] = models.now().isoformat()
    else:
        next_state["turn_started_at"] = (
            previous_state.get("turn_started_at") or game_created_at.isoformat()
        )


def _turn_started_at(state: dict[str, Any], game_created_at: datetime) -> datetime | str:
    return state.get("turn_started_at") or game_created_at


def _practice_room_round_response(
    room_id: int,
    user_id: int,
    db: Session,
) -> dict:
    room = db.get(models.PracticeRoom, room_id)
    if room is None:
        raise HTTPException(404, "Practice room not found")
    seats = db.execute(
        select(
            models.PracticeRoomSeat.user_id,
            models.PracticeRoomSeat.seat_number,
            models.User.username,
        )
        .join(models.User, models.User.id == models.PracticeRoomSeat.user_id)
        .where(
            models.PracticeRoomSeat.room_id == room_id,
            models.PracticeRoomSeat.left_at.is_(None),
        )
        .order_by(models.PracticeRoomSeat.seat_number)
    ).all()
    player_ids = [seat.user_id for seat in seats]
    request = room.game_restart
    valid_request = (
        request
        if request and request.get("round_number") == room.game_round
        else None
    )
    approved_user_ids = (
        set(valid_request.get("approved_user_ids", [])).intersection(player_ids)
        if valid_request
        else set()
    )
    game_model = HISTORICAL_GAME_MODELS[room.game_id]
    game = db.scalar(
        select(game_model).where(game_model.room_id == room_id)
    )
    missing_player_ids = (
        set(_game_state_player_ids(game.state)) - set(player_ids)
        if game is not None and game.status == "active"
        else set()
    )
    return {
        "round_number": room.game_round,
        "game_id": room.game_id,
        "host_user_id": room.host_user_id,
        "viewer_is_host": room.host_user_id == user_id,
        "stake_kobo": room.stake_kobo,
        "replacement_pending": bool(missing_player_ids),
        "replacement_pending_count": len(missing_player_ids),
        "players": [
            {"user_id": seat.user_id, "seat_number": seat.seat_number, "username": seat.username}
            for seat in seats
        ],
        "compatible_game_ids": sorted(
            game_id
            for game_id, (minimum, maximum) in GAME_PLAYER_LIMITS.items()
            if minimum <= len(seats) <= maximum
        ),
        "restart_vote": (
            {
                "mode": valid_request["mode"],
                "next_game_id": valid_request.get("next_game_id", room.game_id),
                "approved_player_count": len(approved_user_ids),
                "required_player_count": len(seats),
                "viewer_approved": user_id in approved_user_ids,
            }
            if valid_request
            else None
        ),
    }


def _game_response(
    game: models.DraughtsGame,
    user: models.User,
    db: Session,
) -> dict:
    state = game.state
    side = "red" if user.id == game.red_player_id else "black"
    red_username = db.scalar(
        select(models.User.username).where(models.User.id == game.red_player_id)
    )
    black_username = db.scalar(
        select(models.User.username).where(models.User.id == game.black_player_id)
    )
    display_names = _player_display_names(
        db,
        [game.red_player_id, game.black_player_id],
    )
    return {
        "room_id": game.room_id,
        "game_id": "draughts",
        "status": game.status,
        "turn_started_at": _turn_started_at(state, game.created_at),
        "version": game.version,
        "state": state,
        "players": {"red": red_username, "black": black_username},
        "room_round": _practice_room_round_response(game.room_id, user.id, db),
        "player_display_names": {
            "red": display_names[game.red_player_id],
            "black": display_names[game.black_player_id],
        },
        "viewer": {
            "user_id": user.id,
            "side": side,
            "is_turn": state["turn_user_id"] == user.id and game.status == "active",
        },
        "legal_moves": draughts.legal_moves(state, user.id),
    }


def _football_game_response(
    game: models.FootballGame,
    user: models.User,
    db: Session,
) -> dict:
    side = "home" if user.id == game.home_player_id else "away"
    usernames = {
        "home": db.scalar(
            select(models.User.username).where(models.User.id == game.home_player_id)
        ),
        "away": db.scalar(
            select(models.User.username).where(models.User.id == game.away_player_id)
        ),
    }
    display_names = _player_display_names(
        db,
        [game.home_player_id, game.away_player_id],
    )
    return {
        "room_id": game.room_id,
        "game_id": "football",
        "status": game.status,
        "version": game.version,
        "state": game.state,
        "players": usernames,
        "player_display_names": {
            "home": display_names[game.home_player_id],
            "away": display_names[game.away_player_id],
        },
        "room_round": _practice_room_round_response(game.room_id, user.id, db),
        "viewer": {"user_id": user.id, "side": side},
    }


def _get_chess_game(db: Session, room_id: int, user_id: int) -> models.ChessGame:
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    if room.game_id != "chess":
        raise HTTPException(409, "This practice room is not a Chess game")
    _require_game_player(db, room_id, user_id)
    game = db.scalar(select(models.ChessGame).where(models.ChessGame.room_id == room_id))
    if not game:
        raise HTTPException(409, "The game starts when a second player joins")
    return game


def _chess_game_response(
    game: models.ChessGame,
    user: models.User,
    db: Session,
) -> dict:
    state = game.state
    side = "white" if user.id == game.white_player_id else "black"
    white_username = db.scalar(
        select(models.User.username).where(models.User.id == game.white_player_id)
    )
    black_username = db.scalar(
        select(models.User.username).where(models.User.id == game.black_player_id)
    )
    display_names = _player_display_names(
        db,
        [game.white_player_id, game.black_player_id],
    )
    return {
        "room_id": game.room_id,
        "game_id": "chess",
        "status": game.status,
        "turn_started_at": _turn_started_at(state, game.created_at),
        "version": game.version,
        "state": state,
        "players": {"white": white_username, "black": black_username},
        "room_round": _practice_room_round_response(game.room_id, user.id, db),
        "player_display_names": {
            "white": display_names[game.white_player_id],
            "black": display_names[game.black_player_id],
        },
        "viewer": {
            "user_id": user.id,
            "side": side,
            "is_turn": state["turn_user_id"] == user.id and game.status == "active",
        },
        "legal_moves": chess_game.legal_moves(state, user.id),
    }


def _get_golf_game(db: Session, room_id: int, user_id: int) -> models.GolfGame:
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    if room.game_id != "golf":
        raise HTTPException(409, "This practice room is not a Golf game")
    _require_game_player(db, room_id, user_id)
    game = db.scalar(select(models.GolfGame).where(models.GolfGame.room_id == room_id))
    if not game:
        raise HTTPException(409, "The game starts when the room is full")
    return game


def _golf_game_response(
    game: models.GolfGame,
    user: models.User,
    db: Session,
) -> dict:
    state = golf.prepare_state(game.state)
    player_names = {
        str(player["user_id"]): db.scalar(
            select(models.User.username).where(models.User.id == player["user_id"])
        )
        for player in state["players"]
    }
    return {
        "room_id": game.room_id,
        "game_id": "golf",
        "status": game.status,
        "turn_started_at": _turn_started_at(state, game.created_at),
        "version": game.version,
        "state": state,
        "players": player_names,
        "room_round": _practice_room_round_response(game.room_id, user.id, db),
        "viewer": {
            "user_id": user.id,
            "is_turn": state["turn_user_id"] == user.id and game.status == "active",
        },
    }


def _get_polo_game(db: Session, room_id: int, user_id: int) -> models.PoloGame:
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    if room.game_id != "polo":
        raise HTTPException(409, "This practice room is not a Polo game")
    _require_game_player(db, room_id, user_id)
    game = db.scalar(select(models.PoloGame).where(models.PoloGame.room_id == room_id))
    if not game:
        raise HTTPException(409, "The game starts when both teams have joined")
    return game


def _polo_game_response(
    game: models.PoloGame,
    user: models.User,
    db: Session,
) -> dict:
    state = game.state
    player_names = {
        str(team["user_id"]): db.scalar(
            select(models.User.username).where(models.User.id == team["user_id"])
        )
        for team in state["teams"]
    }
    return {
        "room_id": game.room_id,
        "game_id": "polo",
        "status": game.status,
        "turn_started_at": _turn_started_at(state, game.created_at),
        "version": game.version,
        "state": state,
        "players": player_names,
        "room_round": _practice_room_round_response(game.room_id, user.id, db),
        "viewer": {
            "user_id": user.id,
            "is_turn": state["turn_user_id"] == user.id and game.status == "active",
        },
    }


def _get_snooker_game(
    db: Session, room_id: int, user_id: int
) -> models.SnookerGame:
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    if room.game_id != "snooker":
        raise HTTPException(409, "This practice room is not a Snooker game")
    _require_game_player(db, room_id, user_id)
    game = db.scalar(
        select(models.SnookerGame).where(models.SnookerGame.room_id == room_id)
    )
    if not game:
        raise HTTPException(409, "The game starts when both players have joined")
    return game


def _snooker_game_response(
    game: models.SnookerGame,
    user: models.User,
    db: Session,
) -> dict:
    state = game.state
    player_names = {
        str(player["user_id"]): db.scalar(
            select(models.User.username).where(models.User.id == player["user_id"])
        )
        for player in state["players"]
    }
    return {
        "room_id": game.room_id,
        "game_id": "snooker",
        "status": game.status,
        "turn_started_at": _turn_started_at(state, game.created_at),
        "version": game.version,
        "state": state,
        "players": player_names,
        "room_round": _practice_room_round_response(game.room_id, user.id, db),
        "viewer": {
            "user_id": user.id,
            "is_turn": state["turn_user_id"] == user.id and game.status == "active",
        },
    }


def _get_ludo_game(db: Session, room_id: int, user_id: int) -> models.LudoGame:
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    if room.game_id != "ludo":
        raise HTTPException(409, "This practice room is not a Ludo game")
    _require_game_player(db, room_id, user_id)
    game = db.scalar(select(models.LudoGame).where(models.LudoGame.room_id == room_id))
    if not game:
        raise HTTPException(409, "The game starts when the room is full")
    return game


def _get_whot_game(db: Session, room_id: int, user_id: int) -> models.WhotGame:
    room = db.get(models.PracticeRoom, room_id)
    if not room:
        raise HTTPException(404, "Practice room not found")
    if room.game_id != "whot":
        raise HTTPException(409, "This practice room is not a Whot game")
    _require_game_player(db, room_id, user_id)
    game = db.scalar(select(models.WhotGame).where(models.WhotGame.room_id == room_id))
    if not game:
        raise HTTPException(409, "The game starts when the room is full")
    return game


def _save_ludo_action(
    db: Session,
    game: models.LudoGame,
    user: models.User,
    new_state: dict,
    event_type: str,
    payload: dict,
) -> dict:
    _stamp_turn_started_at(game.state, new_state, game.created_at)
    new_version = game.version + 1
    updated = db.execute(
        update(models.LudoGame)
        .where(
            models.LudoGame.id == game.id,
            models.LudoGame.version == game.version,
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try again")

    db.add(
        models.LudoGameEvent(
            game_id=game.id,
            sequence=new_version,
            actor_user_id=user.id,
            event_type=event_type,
            payload=payload,
            state=new_state,
        )
    )
    _settle_practice_match(db, game.room_id, new_state)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try again") from exc
    db.refresh(game)
    return _ludo_game_response(game, user, db)


def _save_whot_action(
    db: Session,
    game: models.WhotGame,
    user: models.User,
    new_state: dict,
    event_type: str,
    payload: dict,
) -> dict:
    _stamp_turn_started_at(game.state, new_state, game.created_at)
    new_version = game.version + 1
    updated = db.execute(
        update(models.WhotGame)
        .where(
            models.WhotGame.id == game.id,
            models.WhotGame.version == game.version,
        )
        .values(
            state=new_state,
            status=new_state["status"],
            version=new_version,
            updated_at=models.now(),
        )
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try again")

    db.add(
        models.WhotGameEvent(
            game_id=game.id,
            sequence=new_version,
            actor_user_id=user.id,
            event_type=event_type,
            payload=payload,
            state=new_state,
        )
    )
    _settle_practice_match(db, game.room_id, new_state)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "The game changed; refresh and try again") from exc
    db.refresh(game)
    return _whot_game_response(game, user, db)


def _ludo_game_response(
    game: models.LudoGame,
    user: models.User,
    db: Session,
) -> dict:
    state = game.state
    viewer = next(
        (player for player in state["players"] if player["user_id"] == user.id),
        None,
    )
    if viewer is None:
        raise HTTPException(403, "You are not a player in this game")
    players = {
        player["color"]: db.scalar(
            select(models.User.username).where(models.User.id == player["user_id"])
        )
        for player in state["players"]
    }
    private_fairness = state.get("_fairness")
    start_event = db.scalar(
        select(models.LudoGameEvent)
        .where(
            models.LudoGameEvent.game_id == game.id,
            models.LudoGameEvent.event_type.in_(("game_started", "game_restarted")),
        )
        .order_by(models.LudoGameEvent.sequence.desc())
        .limit(1)
    )
    roll_events = db.scalars(
        select(models.LudoGameEvent)
        .where(
            models.LudoGameEvent.game_id == game.id,
            models.LudoGameEvent.event_type == "die_rolled",
            models.LudoGameEvent.sequence > (start_event.sequence if start_event else -1),
        )
        .order_by(models.LudoGameEvent.sequence)
    ).all()
    committed_hash = (
        start_event.payload.get("server_seed_hash") if start_event else None
    )
    proof_available = private_fairness is not None and committed_hash is not None
    verified_rolls = []
    for event in roll_events:
        payload = event.payload
        if (
            isinstance(payload.get("values"), list)
            and isinstance(payload.get("nonces"), list)
            and "client_seed" in payload
        ):
            verified_rolls.extend(
                {
                    "nonce": nonce,
                    "client_seed": payload["client_seed"],
                    "value": value,
                }
                for nonce, value in zip(payload["nonces"], payload["values"])
            )
        elif "nonce" in payload and "client_seed" in payload and "value" in payload:
            verified_rolls.append({
                "nonce": payload["nonce"],
                "client_seed": payload["client_seed"],
                "value": payload["value"],
            })
    fairness_proof = {
        "available": proof_available,
        "algorithm": "HMAC-SHA256 with rejection sampling v1",
        "server_seed_hash": committed_hash,
        "server_seed": (
            private_fairness["server_seed"]
            if proof_available and game.status == "finished"
            else None
        ),
        "rolls": verified_rolls,
    }
    public_state = {key: value for key, value in state.items() if key != "_fairness"}
    return {
        "room_id": game.room_id,
        "game_id": "ludo",
        "status": game.status,
        "turn_started_at": _turn_started_at(state, game.created_at),
        "version": game.version,
        "state": public_state,
        "players": players,
        "room_round": _practice_room_round_response(game.room_id, user.id, db),
        "viewer": {
            "user_id": user.id,
            "color": viewer["color"],
            "is_turn": state["turn_user_id"] == user.id and game.status == "active",
        },
        "legal_moves": ludo.legal_moves(state, user.id),
        "fairness": fairness_proof,
    }


def _whot_game_response(
    game: models.WhotGame,
    user: models.User,
    db: Session,
) -> dict:
    state = game.state
    viewer = next(
        (player for player in state["players"] if player["user_id"] == user.id),
        None,
    )
    if viewer is None:
        raise HTTPException(403, "You are not a player in this game")

    player_names = {}
    visible_players = []
    for player in state["players"]:
        player_names[player["user_id"]] = db.scalar(
            select(models.User.username).where(models.User.id == player["user_id"])
        )
        visible_players.append(
            {
                "user_id": player["user_id"],
                "card_count": len(player["hand"]),
                "hand": player["hand"] if player["user_id"] == user.id else [],
            }
        )

    public_state = {
        "players": visible_players,
        "draw_pile_count": len(state["draw_pile"]),
        "discard_top": state["discard_pile"][-1],
        "current_suit": state["current_suit"],
        "turn_user_id": state["turn_user_id"],
        "status": state["status"],
        "winner_user_id": state["winner_user_id"],
        "last_result": state["last_result"],
        "pending_draw": whot.pending_draw_for(state, user.id),
        "rules": state.get("rules", whot.DEFAULT_RULES),
    }
    return {
        "room_id": game.room_id,
        "game_id": "whot",
        "status": game.status,
        "turn_started_at": _turn_started_at(state, game.created_at),
        "version": game.version,
        "state": public_state,
        "players": player_names,
        "room_round": _practice_room_round_response(game.room_id, user.id, db),
        "viewer": {
            "user_id": user.id,
            "is_turn": state["turn_user_id"] == user.id and game.status == "active",
        },
        "legal_moves": whot.legal_moves(state, user.id),
        "can_draw": whot.can_draw(state, user.id),
    }
