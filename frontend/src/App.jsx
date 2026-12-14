import { useEffect, useRef, useState } from "react";
import * as api from "./api";
import ErrorBoundary from "./ErrorBoundary";
import FootballGame from "./FootballMatchView.jsx";
import GolfGame from "./GolfGame";
import PoloGame from "./PoloGame";
import { SnookerScorecard, SnookerTable } from "./SnookerGame";
import { verifyLudoProof } from "./fairness";
import {
  applySoloDraughtsMove,
  chooseComputerMove,
  createSoloDraughtsGame,
  legalSoloDraughtsMoves,
} from "./soloDraughts";
import { findDirectionalTarget, getGamepadDirection } from "./gamepadNavigation";
import { mergeGameCatalogue } from "./gameCatalogue";
import { filterRooms, getRoomAvailability, uniqueRooms } from "./roomDiscovery";
import { isRoomPlayerPresent } from "./roomPlayerPresence";
import { getRestartGameOptions } from "./gameRestartOptions";

const formatNaira = (kobo = 0) => new Intl.NumberFormat("en-NG", {
  style: "currency",
  currency: "NGN",
  minimumFractionDigits: 2,
}).format(kobo / 100);

function nairaToKobo(amount) {
  const parsed = Number(amount);
  return Number.isFinite(parsed) ? Math.round(parsed * 100) : NaN;
}

function createRequestKey() {
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function createAnalyticsId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  const bytes = new Uint8Array(16);
  if (globalThis.crypto?.getRandomValues) {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    bytes.forEach((_, index) => {
      bytes[index] = Math.floor(Math.random() * 256);
    });
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function getOrCreateAnalyticsId(storageName, key) {
  try {
    const storage = window[storageName];
    const existing = storage.getItem(key);
    if (existing && /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(existing)) {
      return existing;
    }
    const generated = createAnalyticsId();
    storage.setItem(key, generated);
    return generated;
  } catch (error) {
    console.warn("Site analytics ID could not be stored; using a temporary ID.", error);
    return createAnalyticsId();
  }
}

const GAME_ARTWORK = {
  chess: "/game-art/chess.svg",
  draughts: "/game-art/draughts.svg",
  football: "/game-art/football.svg",
  "penalty-shootout": "/game-art/football.svg",
  golf: "/game-art/golf.svg",
  ludo: "/game-art/ludo.svg",
  polo: "/game-art/polo.svg",
  ps5: "/game-art/ps5.svg",
  snooker: "/game-art/snooker.svg",
  whot: "/game-art/whot.svg",
};

const RESUME_CONTEXT_PREFIX = "ausplay.resume.";
const GAME_STATE_CACHE_PREFIX = "ausplay.game-state.";
const SOLO_DRAUGHTS_STATE_PREFIX = "ausplay.solo-draughts.";
const ROOM_INVITATION_READ_PREFIX = "ausplay.room-invitations.read.";
const COMPUTER_DIFFICULTIES = ["easy", "medium", "hard"];
const RESUMABLE_SOLO_GAME_IDS = new Set([
  "chess",
  "draughts",
  "football",
  "golf",
  "ludo",
  "penalty-shootout",
  "polo",
  "snooker",
  "whot",
]);

function resumeContextKey(username) {
  return `${RESUME_CONTEXT_PREFIX}${username.toLowerCase()}`;
}

function saveResumeContext(username, context) {
  window.sessionStorage.setItem(resumeContextKey(username), JSON.stringify(context));
}

function readResumeContext(username) {
  const key = resumeContextKey(username);
  const serialized = window.sessionStorage.getItem(key);
  if (!serialized) return null;
  try {
    const context = JSON.parse(serialized);
    if (context?.kind === "room" && Number.isSafeInteger(context.roomId) && context.roomId > 0) {
      return context;
    }
    if (context?.kind === "solo" && RESUMABLE_SOLO_GAME_IDS.has(context.gameId)) {
      return context;
    }
  } catch {
    window.sessionStorage.removeItem(key);
    return null;
  }
  window.sessionStorage.removeItem(key);
  return null;
}

function clearResumeContext(username) {
  if (username) window.sessionStorage.removeItem(resumeContextKey(username));
}

function roomGameCacheKey(username, roomId) {
  return `${GAME_STATE_CACHE_PREFIX}${username.toLowerCase()}.room.${roomId}`;
}

function soloGameCacheKey(username, gameId) {
  return `${GAME_STATE_CACHE_PREFIX}${username.toLowerCase()}.solo.${gameId}`;
}

function roomInvitationReadStorageKey(username) {
  return `${ROOM_INVITATION_READ_PREFIX}${username.toLowerCase()}`;
}

function roomInvitationReadKey(invitation) {
  return `${invitation.id}:${invitation.created_at}`;
}

function readCachedGame(key, isValid) {
  const serialized = window.sessionStorage.getItem(key);
  if (!serialized) return null;
  try {
    const game = JSON.parse(serialized);
    if (game && typeof game === "object" && isValid(game)) return game;
  } catch {
    window.sessionStorage.removeItem(key);
    return null;
  }
  window.sessionStorage.removeItem(key);
  return null;
}

function readCachedRoomGame(username, roomId) {
  return readCachedGame(
    roomGameCacheKey(username, roomId),
    (game) => game.room_id === roomId,
  );
}

function saveCachedRoomGame(username, game) {
  if (Number.isSafeInteger(game?.room_id)) {
    window.sessionStorage.setItem(
      roomGameCacheKey(username, game.room_id),
      JSON.stringify(game),
    );
  }
}

function readCachedSoloGame(username, gameId) {
  return readCachedGame(
    soloGameCacheKey(username, gameId),
    (game) => game.solo === true
      && game.game_id === gameId
      && Number.isSafeInteger(game.solo_session_id),
  );
}

function saveCachedSoloGame(username, gameId, game) {
  if (game?.solo === true && game.game_id === gameId) {
    window.sessionStorage.setItem(
      soloGameCacheKey(username, gameId),
      JSON.stringify(game),
    );
  }
}

function soloDraughtsStateKey(username) {
  return `${SOLO_DRAUGHTS_STATE_PREFIX}${username.toLowerCase()}`;
}

function readSoloDraughtsState(username) {
  const key = soloDraughtsStateKey(username);
  const serialized = window.sessionStorage.getItem(key);
  if (!serialized) return null;
  try {
    const saved = JSON.parse(serialized);
    const game = saved?.game;
    if (
      !Array.isArray(game?.board)
      || game.board.length !== 8
      || game.board.some((row) => !Array.isArray(row) || row.length !== 8)
      || !["player", "system"].includes(game.turn)
      || !["active", "finished"].includes(game.status)
      || !Number.isInteger(saved.gameLevel)
      || saved.gameLevel < 1
    ) {
      window.sessionStorage.removeItem(key);
      return null;
    }
    if (saved.difficulty && !COMPUTER_DIFFICULTIES.includes(saved.difficulty)) {
      window.sessionStorage.removeItem(key);
      return null;
    }
    return { ...saved, difficulty: saved.difficulty || "medium" };
  } catch {
    window.sessionStorage.removeItem(key);
    return null;
  }
}

function ActionButton({ loading = false, disabled = false, onClick, children, ...props }) {
  const [clickPending, setClickPending] = useState(false);
  const pendingRef = useRef(false);
  const busy = loading || clickPending;

  async function handleClick(event) {
    if (!onClick || pendingRef.current) return;
    const result = onClick(event);
    if (!result || typeof result.then !== "function") return;
    pendingRef.current = true;
    setClickPending(true);
    try {
      await result;
    } finally {
      pendingRef.current = false;
      setClickPending(false);
    }
  }

  return (
    <button
      {...props}
      onClick={handleClick}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
    >
      {busy && <span className="button-spinner" aria-hidden="true" />}
      {children}
    </button>
  );
}

function ControllerNavigation({ disabled = false }) {
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (disabled || typeof navigator.getGamepads !== "function") return undefined;

    let animationFrame = null;
    let gamepadIndex = null;
    let lastDirectionTime = 0;
    let selectWasPressed = false;

    function focusables() {
      return Array.from(document.querySelectorAll(
        'button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [tabindex]:not([tabindex="-1"])',
      )).filter((element) => {
        if (element.getAttribute("aria-disabled") === "true" || element.closest('[aria-hidden="true"]')) {
          return false;
        }
        const style = window.getComputedStyle(element);
        const rect = element.getBoundingClientRect();
        return style.visibility !== "hidden" && rect.width > 0 && rect.height > 0;
      });
    }

    function moveFocus(direction) {
      const available = focusables();
      const target = findDirectionalTarget(document.activeElement, available, direction);
      target?.focus();
    }

    function poll() {
      animationFrame = null;
      const gamepads = Array.from(navigator.getGamepads() || []);
      const selectedPad = gamepadIndex === null ? null : gamepads[gamepadIndex];
      const gamepad = selectedPad?.connected
        ? selectedPad
        : gamepads.find((pad) => pad?.connected);

      if (!gamepad) {
        gamepadIndex = null;
        selectWasPressed = false;
        setConnected(false);
        return;
      }

      gamepadIndex = gamepad.index;
      const now = performance.now();
      const direction = getGamepadDirection(gamepad);
      if (direction && now - lastDirectionTime >= 200) {
        moveFocus(direction);
        lastDirectionTime = now;
      }

      const selectPressed = Boolean(gamepad.buttons[0]?.pressed);
      if (selectPressed && !selectWasPressed) {
        const activeElement = document.activeElement;
        if (activeElement !== document.body && typeof activeElement.click === "function") {
          activeElement.click();
        } else {
          focusables()[0]?.focus();
        }
      }
      selectWasPressed = selectPressed;
      animationFrame = window.requestAnimationFrame(poll);
    }

    function startPolling(gamepad) {
      gamepadIndex = gamepad.index;
      setConnected(true);
      if (animationFrame === null) animationFrame = window.requestAnimationFrame(poll);
    }

    function onConnected(event) {
      startPolling(event.gamepad);
    }

    function onDisconnected(event) {
      if (event.gamepad.index !== gamepadIndex) return;
      const remainingPad = Array.from(navigator.getGamepads() || [])
        .find((pad) => pad?.connected);
      if (remainingPad) {
        startPolling(remainingPad);
        return;
      }
      if (animationFrame !== null) window.cancelAnimationFrame(animationFrame);
      animationFrame = null;
      gamepadIndex = null;
      selectWasPressed = false;
      setConnected(false);
    }

    window.addEventListener("gamepadconnected", onConnected);
    window.addEventListener("gamepaddisconnected", onDisconnected);
    const connectedPad = Array.from(navigator.getGamepads() || [])
      .find((pad) => pad?.connected);
    if (connectedPad) startPolling(connectedPad);

    return () => {
      window.removeEventListener("gamepadconnected", onConnected);
      window.removeEventListener("gamepaddisconnected", onDisconnected);
      if (animationFrame !== null) window.cancelAnimationFrame(animationFrame);
    };
  }, [disabled]);

  if (disabled || !connected) return null;
  return (
    <div className="gamepad-help" role="status" aria-live="polite">
      Controller connected · D-pad/stick to move · ✕ / A to select
    </div>
  );
}

function AuthForm({ mode, onDone, onModeChange }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [ageConfirmed, setAgeConfirmed] = useState(false);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const formRef = useRef(null);
  const usernameRef = useRef(null);

  useEffect(() => {
    formRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    usernameRef.current?.focus({ preventScroll: true });
  }, [mode]);

  async function submit(e) {
    e.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      const session = mode === "signup"
        ? await api.register(username, password, ageConfirmed)
        : await api.login(username, password);
      onDone(session);
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  if (mode === "forgot-password") {
    return <ForgotPasswordForm onModeChange={onModeChange} />;
  }

  return (
    <form ref={formRef} className="card auth" onSubmit={submit}>
      <h2>{mode === "signup" ? "Create your account" : "Log in"}</h2>
      <label>
        Username
        <input
          ref={usernameRef}
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          minLength={3}
          maxLength={32}
          pattern="[A-Za-z0-9_]+"
          title="Use 3-32 letters, numbers, or underscores."
          autoComplete="username"
          required
        />
      </label>
      <label>
        Password
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          minLength={mode === "signup" ? 8 : undefined}
          autoComplete={mode === "signup" ? "new-password" : "current-password"}
          required
        />
      </label>
      {mode === "signup" && (
        <label className="age-confirmation">
          <input
            type="checkbox"
            checked={ageConfirmed}
            onChange={(e) => setAgeConfirmed(e.target.checked)}
            required
          />
          I confirm that I am at least 18 years old.
        </label>
      )}
      {error && <p className="error">{error}</p>}
      {submitting && (
        <p className="auth-request-status" role="status">
          Connecting to the server. It can take a little longer while the service starts.
        </p>
      )}
      <ActionButton className="btn" type="submit" loading={submitting}>
        {submitting
          ? mode === "signup" ? "Creating account..." : "Logging in..."
          : mode === "signup" ? "Sign up" : "Log in"}
      </ActionButton>
      <p className="login-prompt">
        {mode === "signup" ? "Already have an account? " : "Don't have an account? "}
        <button
          className="link auth-switch"
          type="button"
          onClick={() => onModeChange(mode === "signup" ? "login" : "signup")}
        >
          {mode === "signup" ? "Login" : "Create account"}
        </button>
      </p>
      {mode === "login" && (
        <button
          className="link auth-switch"
          type="button"
          onClick={() => onModeChange("forgot-password")}
        >
          Forgot password?
        </button>
      )}
    </form>
  );
}

function ForgotPasswordForm({ onModeChange }) {
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      const result = await api.requestPasswordReset(email);
      setMessage(result.message);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form className="card auth" onSubmit={submit}>
      <h2>Recover your account</h2>
      <p className="login-prompt">Enter your verified email address to receive a password reset link.</p>
      <label>
        Email address
        <input
          type="email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          autoComplete="email"
          required
        />
      </label>
      {message && <p role="status">{message}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <ActionButton className="btn" type="submit" loading={submitting}>
        Send recovery link
      </ActionButton>
      <button className="link auth-switch" type="button" onClick={() => onModeChange("login")}>
        Back to log in
      </button>
    </form>
  );
}

function mergeChatMessages(current, incoming) {
  const messagesById = new Map(current.map((message) => [message.id, message]));
  for (const message of incoming) messagesById.set(message.id, message);
  return [...messagesById.values()].sort((first, second) => first.id - second.id);
}

function RoomInvitationForm({ token, roomId }) {
  const [username, setUsername] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [playerPreview, setPlayerPreview] = useState(null);
  const [lookupState, setLookupState] = useState("idle");
  const [lookupError, setLookupError] = useState("");
  const [feedback, setFeedback] = useState("");
  const [feedbackIsError, setFeedbackIsError] = useState(false);
  const normalizedUsername = username.trim();
  const usernameIsValid = /^[A-Za-z0-9_]{3,32}$/.test(normalizedUsername);
  const previewMatchesUsername = playerPreview?.username.toLowerCase()
    === normalizedUsername.toLowerCase();

  useEffect(() => {
    let cancelled = false;
    setPlayerPreview(null);
    setLookupError("");
    setLookupState(usernameIsValid ? "checking" : "idle");
    if (!usernameIsValid) return () => { cancelled = true; };

    const timer = window.setTimeout(async () => {
      try {
        const preview = await api.getPlayerPreview(normalizedUsername);
        if (!cancelled) {
          setPlayerPreview(preview);
          setLookupState("found");
        }
      } catch (error) {
        if (!cancelled) {
          setPlayerPreview(null);
          setLookupState(error.status === 404 ? "not-found" : "error");
          setLookupError(error.message);
        }
      }
    }, 300);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [normalizedUsername, usernameIsValid]);

  async function invitePlayer(event) {
    event.preventDefault();
    if (!previewMatchesUsername) return;
    setSubmitting(true);
    setFeedback("");
    try {
      const invitation = await api.invitePracticeRoomPlayer(
        token,
        roomId,
        playerPreview.username,
      );
      setUsername("");
      setFeedback(`Invitation sent to @${invitation.username}.`);
      setFeedbackIsError(false);
    } catch (error) {
      setFeedback(`Could not send invitation: ${error.message}`);
      setFeedbackIsError(true);
    } finally {
      setSubmitting(false);
    }
  }

  const displayName = playerPreview?.display_name || playerPreview?.username || "";
  const avatarInitials = displayName
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0].toUpperCase())
    .join("");

  return (
    <form className="room-invite-form" onSubmit={invitePlayer}>
      <label>
        Invite by username
        <input
          value={username}
          onChange={(event) => {
            setUsername(event.target.value);
            setFeedback("");
          }}
          minLength={3}
          maxLength={32}
          pattern="[A-Za-z0-9_]+"
          title="Use 3-32 letters, numbers, or underscores."
          autoComplete="off"
          placeholder="Enter their username"
          required
        />
      </label>
      {lookupState === "checking" && (
        <p className="room-invite-lookup" role="status">Checking username...</p>
      )}
      {lookupState === "not-found" && (
        <p className="room-invite-lookup" role="status">No player found with that username.</p>
      )}
      {lookupState === "error" && (
        <p className="room-invite-lookup error" role="alert">
          Could not check this username: {lookupError}
        </p>
      )}
      {previewMatchesUsername && (
        <div className="room-invite-preview" role="status">
          <span className="avatar" aria-hidden="true">{avatarInitials || "A"}</span>
          <span>
            <strong>{displayName}</strong>
            <small>@{playerPreview.username}</small>
          </span>
        </div>
      )}
      <ActionButton
        className="btn room-join"
        type="submit"
        loading={submitting}
        disabled={!previewMatchesUsername}
      >
        Send invite
      </ActionButton>
      {feedback && (
        <p className={feedbackIsError ? "room-invite-feedback error" : "room-invite-feedback"} role={feedbackIsError ? "alert" : "status"}>
          {feedback}
        </p>
      )}
    </form>
  );
}

function RoomInvitationBell({ unreadCount, error, isOpen, onClick, className = "" }) {
  const label = error
    ? "Open room invitations; notifications could not be refreshed"
    : `Open room invitations${unreadCount ? `, ${unreadCount} unread` : ""}`;
  return (
    <button
      className={`room-invitation-bell ${className}`.trim()}
      type="button"
      aria-label={label}
      aria-expanded={isOpen}
      onClick={onClick}
    >
      <NavigationIcon name="bell" />
      {error ? (
        <span className="room-invitation-bell-badge error" aria-hidden="true">!</span>
      ) : unreadCount > 0 ? (
        <span className="room-invitation-bell-badge" aria-hidden="true">
          {unreadCount > 9 ? "9+" : unreadCount}
        </span>
      ) : null}
    </button>
  );
}

function RoomInvitationList({
  invitations,
  games,
  busyInvitation,
  readInvitationKeys,
  onAccept,
  onDecline,
  onMarkRead,
}) {
  if (!invitations.length) return null;
  return (
    <div className="room-invitation-list">
      {invitations.map((invitation) => {
        const gameName = games.find((game) => game.id === invitation.game_id)?.name
          || invitation.game_id;
        const isRead = readInvitationKeys.has(roomInvitationReadKey(invitation));
        return (
          <article className="room-invitation-card" key={invitation.id}>
            <div>
              <div className="room-invitation-card-heading">
                <strong>{invitation.room_name}</strong>
                <span className="room-invitation-active-label">Active · joinable</span>
                <span className={isRead ? "room-invitation-read-label" : "room-invitation-unread-label"}>
                  {isRead ? "Read" : "Unread"}
                </span>
              </div>
              <p>
                @{invitation.invited_by} invited you to play {gameName}.
                {" "}{invitation.players} of {invitation.max_players} players are in.
              </p>
              {invitation.stake_kobo > 0 && (
                <p>Stake: {formatNaira(invitation.stake_kobo)} per player.</p>
              )}
              <time dateTime={invitation.created_at}>
                Invited {new Date(invitation.created_at).toLocaleString()}
              </time>
            </div>
            <div className="room-invitation-actions">
              <ActionButton
                className="btn"
                onClick={() => onAccept(invitation)}
                loading={busyInvitation === invitation.id}
                disabled={busyInvitation !== null && busyInvitation !== invitation.id}
              >
                Join room
              </ActionButton>
              <ActionButton
                className="link"
                onClick={() => onDecline(invitation.id)}
                disabled={busyInvitation !== null}
              >
                Decline
              </ActionButton>
              {!isRead && (
                <ActionButton
                  className="link"
                  onClick={() => onMarkRead(invitation)}
                  disabled={busyInvitation !== null}
                >
                  Mark as read
                </ActionButton>
              )}
            </div>
          </article>
        );
      })}
    </div>
  );
}

function PracticeRoomChat({ token, roomId, username }) {
  const [messages, setMessages] = useState([]);
  const [hasOlderMessages, setHasOlderMessages] = useState(false);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState("");
  const [isOpen, setIsOpen] = useState(false);
  const [unreadCount, setUnreadCount] = useState(0);
  const messagesContainerRef = useRef(null);
  const messageInputRef = useRef(null);
  const loadingOlderRef = useRef(false);
  const lastMessageIdRef = useRef(0);
  const oldestMessageIdRef = useRef(0);
  const hasLoadedMessagesRef = useRef(false);
  const shouldScrollToBottomRef = useRef(false);
  const isOpenRef = useRef(isOpen);
  isOpenRef.current = isOpen;

  function isNearBottom() {
    const container = messagesContainerRef.current;
    return !container || container.scrollHeight - container.scrollTop - container.clientHeight < 48;
  }

  useEffect(() => {
    let stopped = false;
    let refreshing = false;
    const refresh = async () => {
      if (refreshing) return;
      refreshing = true;
      try {
        const result = await api.getPracticeRoomChat(token, roomId);
        if (!stopped) {
          const newestMessageId = result.messages[result.messages.length - 1]?.id || 0;
          if (!hasLoadedMessagesRef.current) {
            hasLoadedMessagesRef.current = true;
            oldestMessageIdRef.current = result.messages[0]?.id || 0;
            setHasOlderMessages(Boolean(result.has_more));
            if (isOpenRef.current) shouldScrollToBottomRef.current = true;
          } else {
            const incomingMessages = result.messages.filter(
              (message) => message.id > lastMessageIdRef.current && message.username !== username,
            );
            if (incomingMessages.length) {
              if (isOpenRef.current && isNearBottom()) {
                shouldScrollToBottomRef.current = true;
              } else {
                setUnreadCount((count) => count + incomingMessages.length);
              }
            }
            const firstLatestMessageId = result.messages[0]?.id;
            if (firstLatestMessageId && firstLatestMessageId <= oldestMessageIdRef.current) {
              setHasOlderMessages(Boolean(result.has_more));
            }
          }
          lastMessageIdRef.current = Math.max(lastMessageIdRef.current, newestMessageId);
          setHasOlderMessages(Boolean(result.has_more));
          setMessages((current) => mergeChatMessages(current, result.messages));
          setError("");
        }
      } catch (err) {
        if (!stopped) setError(err.message);
      } finally {
        refreshing = false;
      }
    };

    void refresh();
    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") void refresh();
    };
    const interval = window.setInterval(refreshWhenVisible, 2500);
    document.addEventListener("visibilitychange", refreshWhenVisible);
    return () => {
      stopped = true;
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
    };
  }, [token, roomId, username]);

  useEffect(() => {
    if (!shouldScrollToBottomRef.current || !messagesContainerRef.current) return;
    shouldScrollToBottomRef.current = false;
    messagesContainerRef.current.scrollTop = messagesContainerRef.current.scrollHeight;
  }, [messages]);

  useEffect(() => {
    if (!isOpen) return undefined;
    const frame = window.requestAnimationFrame(() => {
      if (messagesContainerRef.current) {
        messagesContainerRef.current.scrollTop = messagesContainerRef.current.scrollHeight;
      }
      messageInputRef.current?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [isOpen]);

  async function loadOlderMessages() {
    if (!hasOlderMessages || loadingOlderRef.current || !messages.length) return;
    const container = messagesContainerRef.current;
    if (!container) return;
    loadingOlderRef.current = true;
    setLoadingOlder(true);
    setError("");
    const previousHeight = container.scrollHeight;
    const previousTop = container.scrollTop;
    try {
      const result = await api.getPracticeRoomChat(token, roomId, messages[0].id);
      if (result.messages.length) {
        oldestMessageIdRef.current = result.messages[0].id;
      }
      setHasOlderMessages(Boolean(result.has_more));
      setMessages((current) => mergeChatMessages(result.messages, current));
      window.requestAnimationFrame(() => {
        container.scrollTop = previousTop + container.scrollHeight - previousHeight;
      });
    } catch (err) {
      setError(err.message);
    } finally {
      loadingOlderRef.current = false;
      setLoadingOlder(false);
    }
  }

  useEffect(() => {
    if (!isOpen) return undefined;
    function closeOnEscape(event) {
      if (event.key === "Escape") setIsOpen(false);
    }
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [isOpen]);

  async function sendMessage(event) {
    event.preventDefault();
    const content = draft.trim();
    if (!content || sending) return;
    setSending(true);
    setError("");
    try {
      const message = await api.sendPracticeRoomChat(token, roomId, content);
      lastMessageIdRef.current = Math.max(lastMessageIdRef.current, message.id);
      shouldScrollToBottomRef.current = true;
      setUnreadCount(0);
      setMessages((current) => mergeChatMessages(current, [message]));
      setDraft("");
    } catch (err) {
      setError(err.message);
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="chat-dock">
      {isOpen && (
        <section className="card chat-panel" id={`match-chat-${roomId}`} aria-label="Match chat">
          <div className="chat-panel-heading">
            <h3>Chat with players</h3>
            <button className="chat-close" type="button" onClick={() => setIsOpen(false)} aria-label="Close chat">
              ×
            </button>
          </div>
          <div
            className="chat-messages"
            ref={messagesContainerRef}
            onScroll={(event) => {
              if (event.currentTarget.scrollTop < 36) void loadOlderMessages();
            }}
            aria-live="polite"
            aria-relevant="additions"
          >
            {loadingOlder && <p className="chat-history-status" role="status">Loading earlier messages...</p>}
            {messages.length ? messages.map((message) => (
              <div className="chat-message" key={message.id}>
                <div className="chat-message-heading">
                  <strong><PlayerProfileLink username={message.username} /></strong>
                  <time dateTime={message.created_at}>
                    {new Date(message.created_at).toLocaleTimeString([], {
                      hour: "numeric",
                      minute: "2-digit",
                    })}
                  </time>
                </div>
                <p>{message.content}</p>
              </div>
            )) : (
              <p className="empty-state">No messages yet. Say hello to the other players.</p>
            )}
          </div>
          {unreadCount > 0 && (
            <button
              className="chat-jump-latest"
              type="button"
              onClick={() => {
                setUnreadCount(0);
                if (messagesContainerRef.current) {
                  messagesContainerRef.current.scrollTop = messagesContainerRef.current.scrollHeight;
                }
              }}
            >
              Jump to latest · {unreadCount} new
            </button>
          )}
          {error && <p className="error" role="alert">{error}</p>}
          <form className="chat-form" onSubmit={sendMessage}>
            <input
              ref={messageInputRef}
              aria-label="Chat message"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              maxLength={500}
              placeholder="Write a message..."
              required
            />
            <ActionButton
              className="btn"
              type="submit"
              disabled={!draft.trim()}
              loading={sending}
            >
              Send
            </ActionButton>
          </form>
        </section>
      )}
      <button
        className={`chat-bell${unreadCount ? " has-unread" : ""}`}
        type="button"
        aria-label={unreadCount ? `Open match chat, ${unreadCount} new messages` : "Open match chat"}
        aria-expanded={isOpen}
        aria-controls={isOpen ? `match-chat-${roomId}` : undefined}
        onClick={() => {
          if (!isOpen) setUnreadCount(0);
          setIsOpen((open) => !open);
        }}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M18 9a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" />
        </svg>
        <span>Chat</span>
        {unreadCount > 0 && (
          <span className="chat-unread-badge">{unreadCount > 99 ? "99+" : unreadCount}</span>
        )}
      </button>
    </div>
  );
}

function HostWorkspace({
  session,
  application,
  applicationLoading,
  onApplicationChange,
  onRoleChange,
  onNotice,
}) {
  const [motivation, setMotivation] = useState("");
  const [gameId, setGameId] = useState("draughts");
  const [ruleTitle, setRuleTitle] = useState("");
  const [ruleContent, setRuleContent] = useState("");
  const [formPending, setFormPending] = useState(false);

  async function applyForHost(event) {
    event.preventDefault();
    setFormPending(true);
    try {
      const submitted = await api.requestHostRole(session.token, motivation);
      onApplicationChange(submitted);
      setMotivation("");
      onNotice("Host application submitted for administrator review.");
    } catch (error) {
      onNotice(error.message);
    } finally {
      setFormPending(false);
    }
  }

  async function refreshAccess() {
    try {
      const profile = await api.getMe(session.token);
      onRoleChange({ ...session, role: profile.role });
      onApplicationChange(await api.getMyHostApplication(session.token));
    } catch (error) {
      onNotice(error.message);
    }
  }

  async function proposeRulebook(event) {
    event.preventDefault();
    setFormPending(true);
    try {
      await api.proposeRulebook(session.token, {
        game_id: gameId,
        title: ruleTitle,
        content: ruleContent,
      });
      setRuleTitle("");
      setRuleContent("");
      onNotice("Rulebook proposal submitted for administrator review.");
    } catch (error) {
      onNotice(error.message);
    } finally {
      setFormPending(false);
    }
  }

  return (
    <section className="workflow-section" aria-label="Host access and rule studio">
      {session.role !== "host" && applicationLoading ? (
        <div className="card workflow-card">
          <p role="status">Loading your Host application status...</p>
        </div>
      ) : session.role === "host" ? (
        <div className="card workflow-card">
          <p className="eyebrow">HOST WORKSPACE</p>
          <h2>Rulebook studio</h2>
          <p className="practice-note">
            Community Hosts can propose rulebook text for administrator review. Approved text
            updates published instructions only; game mechanics remain server-enforced.
          </p>
          <form className="workflow-form" onSubmit={proposeRulebook}>
            <label>
              Game
              <select value={gameId} onChange={(event) => setGameId(event.target.value)}>
                <option value="draughts">Draughts</option>
                <option value="chess">Chess</option>
                <option value="golf">Golf</option>
                <option value="ludo">Ludo</option>
                <option value="polo">Polo</option>
                <option value="snooker">Snooker</option>
                <option value="whot">Whot</option>
              </select>
            </label>
            <label>
              Rulebook title
              <input
                value={ruleTitle}
                onChange={(event) => setRuleTitle(event.target.value)}
                minLength={3}
                maxLength={80}
                required
              />
            </label>
            <label className="full-width">
              Proposed rules
              <textarea
                value={ruleContent}
                onChange={(event) => setRuleContent(event.target.value)}
                minLength={30}
                maxLength={4000}
                rows={4}
                required
              />
            </label>
            <ActionButton className="btn" type="submit" loading={formPending}>
              {formPending ? "Submitting..." : "Submit for review"}
            </ActionButton>
          </form>
        </div>
      ) : (
        <div className="card workflow-card">
          <p className="eyebrow">COMMUNITY HOSTS</p>
          <h2>Become an AusPlay Community Host</h2>
          <p className="host-intro">
            Signed-in players can apply. Hosts can propose game-rule updates for administrator
            review; approval does not change how games are enforced.
          </p>
          {application?.status === "pending" ? (
            <>
              <p role="status">Your application is awaiting administrator review.</p>
              <ActionButton className="link" onClick={refreshAccess}>Check application status</ActionButton>
            </>
          ) : application?.status === "approved" ? (
            <>
              <p>Your Host application was approved. Refresh access to continue.</p>
              <ActionButton className="btn" onClick={refreshAccess}>Refresh access</ActionButton>
            </>
          ) : (
            <>
              {application?.status === "rejected" && (
                <p className="error">
                  Previous application was not approved.
                  {application.review_note ? ` ${application.review_note}` : ""}
                </p>
              )}
              <form className="workflow-form" onSubmit={applyForHost}>
                <label className="full-width">
                  Why would you like to host?
                  <textarea
                    value={motivation}
                    onChange={(event) => setMotivation(event.target.value)}
                    minLength={30}
                    maxLength={1000}
                    rows={4}
                    required
                  />
                </label>
                <ActionButton className="btn" type="submit" loading={formPending}>
                  {formPending ? "Submitting..." : "Request Host access"}
                </ActionButton>
              </form>
            </>
          )}
        </div>
      )}
    </section>
  );
}

function AdminUsersWorkspace({ session }) {
  const [users, setUsers] = useState([]);
  const [totalUsers, setTotalUsers] = useState(0);
  const [search, setSearch] = useState("");
  const [gameFilter, setGameFilter] = useState("all");
  const [minimumWinRate, setMinimumWinRate] = useState("");
  const [maximumWinRate, setMaximumWinRate] = useState("");
  const [page, setPage] = useState(0);
  const [reloadVersion, setReloadVersion] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [selectedUserId, setSelectedUserId] = useState(null);
  const [playerStats, setPlayerStats] = useState(null);
  const [playerStatsLoading, setPlayerStatsLoading] = useState(false);
  const [playerStatsError, setPlayerStatsError] = useState("");
  const [playerStatsReload, setPlayerStatsReload] = useState(0);
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  const [statusPending, setStatusPending] = useState(false);
  const [confirmDeactivation, setConfirmDeactivation] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const pageSize = 25;

  useEffect(() => {
    let stopped = false;
    setLoading(true);
    setLoadError("");
    const timer = window.setTimeout(() => {
      api.getAdminUsers(
        session.token,
        search,
        pageSize,
        page * pageSize,
        gameFilter,
        minimumWinRate,
        maximumWinRate,
      )
        .then((result) => {
          if (stopped) return;
          setUsers(result.users);
          setTotalUsers(result.total);
        })
        .catch((error) => {
          if (!stopped) setLoadError(error.message);
        })
        .finally(() => {
          if (!stopped) setLoading(false);
        });
    }, 200);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [
    session.token,
    search,
    gameFilter,
    minimumWinRate,
    maximumWinRate,
    page,
    reloadVersion,
  ]);

  useEffect(() => {
    if (selectedUserId === null) {
      setPlayerStats(null);
      setPlayerStatsError("");
      setPlayerStatsLoading(false);
      return undefined;
    }

    let stopped = false;
    setPlayerStats(null);
    setPlayerStatsLoading(true);
    setPlayerStatsError("");
    api.getAdminPlayerStats(session.token, selectedUserId)
      .then((stats) => {
        if (!stopped) setPlayerStats(stats);
      })
      .catch((error) => {
        if (!stopped) setPlayerStatsError(error.message);
      })
      .finally(() => {
        if (!stopped) setPlayerStatsLoading(false);
      });

    return () => {
      stopped = true;
    };
  }, [session.token, selectedUserId, playerStatsReload]);

  const selectedUser = users.find((item) => item.id === selectedUserId);
  const pageCount = Math.max(1, Math.ceil(totalUsers / pageSize));
  const selectedGameName = INITIAL_GAMES.find((game) => game.id === gameFilter)?.name;

  function chooseUser(item) {
    setSelectedUserId(item.id);
    setDraft({
      display_name: item.display_name,
      email: item.email || "",
      role: item.role,
    });
    setFeedback(null);
    setConfirmDeactivation(false);
    if (window.matchMedia("(max-width: 1000px)").matches) {
      window.setTimeout(() => {
        document.getElementById("admin-user-details-heading")?.scrollIntoView({
          behavior: "smooth",
          block: "start",
        });
      }, 0);
    }
  }

  function replaceUser(updated) {
    setUsers((current) => current.map((item) => (
      item.id === updated.id ? updated : item
    )));
  }

  async function saveUser(event) {
    event.preventDefault();
    if (!selectedUser || !draft || saving) return;
    setSaving(true);
    setFeedback(null);
    try {
      const updated = await api.updateAdminUser(session.token, selectedUser.id, {
        display_name: draft.display_name.trim(),
        email: draft.email.trim() || null,
        role: draft.role,
      });
      replaceUser(updated);
      setDraft({
        display_name: updated.display_name,
        email: updated.email || "",
        role: updated.role,
      });
      setFeedback({ type: "success", message: "User details saved." });
    } catch (error) {
      setFeedback({ type: "error", message: `Could not save user details: ${error.message}` });
    } finally {
      setSaving(false);
    }
  }

  async function changeUserStatus(isActive) {
    if (!selectedUser || statusPending) return;
    setStatusPending(true);
    setFeedback(null);
    try {
      const updated = await api.updateAdminUserStatus(
        session.token,
        selectedUser.id,
        isActive,
      );
      replaceUser(updated);
      setConfirmDeactivation(false);
      setFeedback({
        type: "success",
        message: isActive
          ? `@${updated.username} is active again.`
          : `@${updated.username} was deactivated. Wallet and history records were retained.`,
      });
    } catch (error) {
      setFeedback({ type: "error", message: `Could not update account status: ${error.message}` });
    } finally {
      setStatusPending(false);
    }
  }

  return (
    <div className="admin-users">
      <div className="admin-users-intro">
        <div>
          <h3>Users</h3>
          <p>Search accounts, review balances, and manage profile access.</p>
        </div>
        <span className="admin-users-count">{totalUsers.toLocaleString()} accounts</span>
      </div>
      <div className="admin-users-toolbar">
        <label className="admin-users-search">
          Search users
          <input
            type="search"
            value={search}
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(0);
              setSelectedUserId(null);
              setDraft(null);
            }}
            placeholder="Username, display name, or email"
          />
        </label>
        <label>
          Game
          <select
            value={gameFilter}
            onChange={(event) => {
              setGameFilter(event.target.value);
              setPage(0);
              setSelectedUserId(null);
              setDraft(null);
            }}
          >
            <option value="all">All games</option>
            {INITIAL_GAMES.filter((game) => PLAYER_STATS_GAME_IDS.includes(game.id)).map((game) => (
              <option key={game.id} value={game.id}>{game.name}</option>
            ))}
          </select>
        </label>
        <label>
          Minimum win rate (%)
          <input
            type="number"
            min="0"
            max="100"
            step="0.1"
            value={minimumWinRate}
            onChange={(event) => {
              setMinimumWinRate(event.target.value);
              setPage(0);
              setSelectedUserId(null);
              setDraft(null);
            }}
            placeholder="Any"
          />
        </label>
        <label>
          Maximum win rate (%)
          <input
            type="number"
            min="0"
            max="100"
            step="0.1"
            value={maximumWinRate}
            onChange={(event) => {
              setMaximumWinRate(event.target.value);
              setPage(0);
              setSelectedUserId(null);
              setDraft(null);
            }}
            placeholder="Any"
          />
        </label>
        <span>Page {page + 1} of {pageCount}</span>
      </div>
      <div className="admin-users-layout">
        <div className="admin-users-list">
      {loadError && (
        <div className="admin-users-error">
          <p role="alert">Could not load users: {loadError}</p>
          <ActionButton
            className="link"
            onClick={() => setReloadVersion((current) => current + 1)}
          >
            Try again
          </ActionButton>
        </div>
      )}
      {loading && <p className="login-prompt" role="status">Loading users...</p>}
      {!loading && !loadError && users.length === 0 && (
        <p className="empty-state">No users matched the current search and performance filters.</p>
      )}
      {!loading && !loadError && users.length > 0 && (
        <>
          <div className="admin-table-scroll admin-users-table-scroll" role="region" aria-label="Platform users" tabIndex={0}>
            <table className="admin-data-table admin-users-table">
              <thead>
                <tr>
                  <th scope="col">User</th>
                  <th scope="col">Role</th>
                  <th scope="col">Status</th>
                  <th scope="col">
                    {gameFilter === "all" ? "Matches" : `${selectedGameName} matches`}
                  </th>
                  <th scope="col">{gameFilter === "all" ? "Wins" : `${selectedGameName} wins`}</th>
                  <th scope="col">{gameFilter === "all" ? "Losses" : `${selectedGameName} losses`}</th>
                  <th scope="col">{gameFilter === "all" ? "Win rate" : `${selectedGameName} win rate`}</th>
                  <th scope="col">Available</th>
                  <th scope="col">Locked</th>
                  <th scope="col">Joined</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {users.map((item) => {
                  const rowStats = gameFilter === "all"
                    ? item.match_stats
                    : item.match_stats?.games?.[gameFilter];
                  return (
                  <tr
                    key={item.id}
                    className={selectedUserId === item.id ? "selected" : ""}
                    aria-selected={selectedUserId === item.id}
                    onClick={() => chooseUser(item)}
                  >
                    <td>
                      <button
                        type="button"
                        className="admin-user-select"
                        aria-pressed={selectedUserId === item.id}
                        onClick={(event) => {
                          event.stopPropagation();
                          chooseUser(item);
                        }}
                      >
                        {item.display_name}
                      </button>
                      <span className="admin-user-identity">@{item.username}</span>
                      <span className="admin-user-identity">{item.email || "No email address"}</span>
                    </td>
                    <td><span className={`admin-role-badge ${item.role}`}>{item.role}</span></td>
                    <td>
                      <span className={`admin-status-badge ${item.is_active ? "active" : "inactive"}`}>
                        {item.is_active ? "Active" : "Deactivated"}
                      </span>
                    </td>
                    <td>{rowStats?.played ?? "—"}</td>
                    <td>{rowStats?.wins ?? "—"}</td>
                    <td>{rowStats?.losses ?? "—"}</td>
                    <td>{rowStats ? `${rowStats.win_rate}%` : "—"}</td>
                    <td>{formatNaira(item.available_kobo)}</td>
                    <td>{formatNaira(item.locked_kobo)}</td>
                    <td>{new Date(item.created_at).toLocaleDateString()}</td>
                    <td>
                      <ActionButton
                        className="link"
                        onClick={(event) => {
                          event.stopPropagation();
                          chooseUser(item);
                        }}
                      >
                        Manage
                      </ActionButton>
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="admin-users-pagination">
            <ActionButton
              className="link"
              disabled={page === 0}
              onClick={() => setPage((current) => Math.max(0, current - 1))}
            >
              Previous
            </ActionButton>
            <span>{totalUsers === 0 ? 0 : page * pageSize + 1}–{Math.min((page + 1) * pageSize, totalUsers)} of {totalUsers}</span>
            <ActionButton
              className="link"
              disabled={page + 1 >= pageCount}
              onClick={() => setPage((current) => Math.min(pageCount - 1, current + 1))}
            >
              Next
            </ActionButton>
          </div>
        </>
      )}
        </div>
        <div className="admin-users-details-column">
      {selectedUser && draft && (
        <section className="card admin-user-details" aria-labelledby="admin-user-details-heading">
          <div className="admin-user-details-heading">
            <div>
              <p className="eyebrow">ACCOUNT DETAILS</p>
              <h3 id="admin-user-details-heading">@{selectedUser.username}</h3>
            </div>
            <span className={`admin-status-badge ${selectedUser.is_active ? "active" : "inactive"}`}>
              {selectedUser.is_active ? "Active" : "Deactivated"}
            </span>
          </div>
          <p className="admin-user-member-since">
            Joined {new Date(selectedUser.created_at).toLocaleString()}
            {" · "}
            {selectedUser.email_verified ? "Email verified" : "Email not verified"}
          </p>
          <div className="admin-user-wallet-summary">
            <div><span>Available balance</span><strong>{formatNaira(selectedUser.available_kobo)}</strong></div>
            <div><span>Locked balance</span><strong>{formatNaira(selectedUser.locked_kobo)}</strong></div>
          </div>
          <section className="admin-player-performance" aria-labelledby="admin-player-performance-heading">
            <h4 id="admin-player-performance-heading">Player performance</h4>
            {playerStatsLoading && <p role="status">Loading match stats...</p>}
            {playerStatsError && (
              <div className="admin-player-stats-error">
                <p role="alert">Could not load player stats: {playerStatsError}</p>
                <ActionButton
                  className="link"
                  onClick={() => setPlayerStatsReload((current) => current + 1)}
                >
                  Retry
                </ActionButton>
              </div>
            )}
            {playerStats && (
              <>
                <div className="admin-player-performance-stats">
                  <div><span>Matches</span><strong>{playerStats.stats.played}</strong></div>
                  <div><span>Wins</span><strong>{playerStats.stats.wins}</strong></div>
                  <div><span>Draws</span><strong>{playerStats.stats.draws}</strong></div>
                  <div><span>Losses</span><strong>{playerStats.stats.losses}</strong></div>
                  <div><span>Win rate</span><strong>{playerStats.stats.win_rate}%</strong></div>
                </div>
                <h5>Results by game</h5>
                {playerStats.stats.played > 0 ? (
                  <div
                    className="admin-table-scroll admin-player-game-stats"
                    role="region"
                    aria-label={`Match results by game for ${selectedUser.username}`}
                    tabIndex={0}
                  >
                    <table className="admin-data-table">
                      <thead>
                        <tr>
                          <th scope="col">Game</th>
                          <th scope="col">Played</th>
                          <th scope="col">Wins</th>
                          <th scope="col">Losses</th>
                          <th scope="col">Draws</th>
                          <th scope="col">Win rate</th>
                        </tr>
                      </thead>
                      <tbody>
                        {playerStats.games.filter((game) => game.played > 0).map((game) => (
                          <tr key={game.game_id}>
                            <td>{game.name}</td>
                            <td>{game.played}</td>
                            <td>{game.wins}</td>
                            <td>{game.losses}</td>
                            <td>{game.draws}</td>
                            <td>
                              {game.played
                                ? `${(game.wins / game.played * 100).toFixed(1)}%`
                                : "—"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : <p>No completed matches recorded for this player.</p>}
              </>
            )}
          </section>
          <form className="admin-user-edit-form" onSubmit={saveUser}>
            <label>
              Display name
              <input
                value={draft.display_name}
                onChange={(event) => setDraft((current) => ({
                  ...current,
                  display_name: event.target.value,
                }))}
                minLength={2}
                maxLength={40}
                required
              />
            </label>
            <label>
              Recovery email
              <input
                type="email"
                value={draft.email}
                onChange={(event) => setDraft((current) => ({
                  ...current,
                  email: event.target.value,
                }))}
                maxLength={254}
              />
            </label>
            <label>
              Role
              <select
                value={draft.role}
                onChange={(event) => setDraft((current) => ({
                  ...current,
                  role: event.target.value,
                }))}
              >
                <option value="player">Player</option>
                <option value="host" disabled={selectedUser.role !== "host"}>
                  Host (application-managed)
                </option>
                <option value="admin">Administrator</option>
              </select>
            </label>
            <p className="admin-user-role-note">
              Host access is granted through the Host application review, not this form.
            </p>
            <div className="queue-actions">
              <ActionButton className="btn" type="submit" loading={saving}>
                {saving ? "Saving..." : "Save changes"}
              </ActionButton>
              {selectedUser.is_active ? (
                <ActionButton
                  className="link admin-danger"
                  type="button"
                  onClick={() => setConfirmDeactivation(true)}
                >
                  Deactivate account
                </ActionButton>
              ) : (
                <ActionButton
                  className="btn-secondary"
                  type="button"
                  loading={statusPending}
                  onClick={() => changeUserStatus(true)}
                >
                  Reactivate account
                </ActionButton>
              )}
            </div>
          </form>
          {confirmDeactivation && (
            <div className="admin-user-confirmation" role="alert">
              <strong>Deactivate @{selectedUser.username}?</strong>
              <p>
                They will lose access. Wallet funds, match history, payments, and audit records will be retained; you can reactivate the account later.
              </p>
              <div className="queue-actions">
                <ActionButton
                  className="link"
                  type="button"
                  onClick={() => setConfirmDeactivation(false)}
                >
                  Cancel
                </ActionButton>
                <ActionButton
                  className="btn admin-danger"
                  type="button"
                  loading={statusPending}
                  onClick={() => changeUserStatus(false)}
                >
                  Confirm deactivation
                </ActionButton>
              </div>
            </div>
          )}
          {feedback && (
            <p
              className={`admin-user-feedback ${feedback.type}`}
              role={feedback.type === "error" ? "alert" : "status"}
            >
              {feedback.message}
            </p>
          )}
        </section>
      )}
        {!selectedUser && (
          <div className="card admin-user-empty">
            <h4>Select an account</h4>
            <p>Choose Manage in the users table to review balances and update account settings.</p>
          </div>
        )}
        </div>
      </div>
    </div>
  );
}

function AdminWorkspace({ session, onCloseFocus, onRulebooksChange, onNotice }) {
  const [adminTab, setAdminTab] = useState("users");
  const [applications, setApplications] = useState([]);
  const [proposals, setProposals] = useState([]);
  const [reports, setReports] = useState([]);
  const [disputes, setDisputes] = useState([]);
  const [resolutions, setResolutions] = useState({});
  const [walletTopups, setWalletTopups] = useState([]);
  const [walletWithdrawals, setWalletWithdrawals] = useState([]);
  const [siteAnalytics, setSiteAnalytics] = useState(null);
  const [siteAnalyticsLoading, setSiteAnalyticsLoading] = useState(false);
  const [siteAnalyticsError, setSiteAnalyticsError] = useState("");
  const [siteAnalyticsReload, setSiteAnalyticsReload] = useState(0);
  const [topup, setTopup] = useState({
    username: "",
    amount: "",
    reference: "",
    reason: "",
  });
  const [topupPending, setTopupPending] = useState(false);
  const [topupFeedback, setTopupFeedback] = useState(null);
  const [withdrawalOtps, setWithdrawalOtps] = useState({});

  function handleAdminTabKeyDown(event) {
    const tabs = ["users", "operations", "reviews", "analytics"];
    const selectedIndex = tabs.indexOf(adminTab);
    let nextIndex = -1;
    if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = tabs.length - 1;
    else if (event.key === "ArrowRight") nextIndex = (selectedIndex + 1) % tabs.length;
    else if (event.key === "ArrowLeft") nextIndex = (selectedIndex + tabs.length - 1) % tabs.length;
    if (nextIndex < 0) return;
    event.preventDefault();
    const nextTab = tabs[nextIndex];
    setAdminTab(nextTab);
    window.requestAnimationFrame(() => {
      document.getElementById(`admin-${nextTab}-tab`)?.focus();
    });
  }

  async function refreshQueues() {
    const [
      hostApplications,
      ruleProposals,
      moderationReports,
      gameDisputes,
      recentTopups,
      pendingWithdrawals,
    ] = await Promise.all([
      api.getAdminHostApplications(session.token),
      api.getAdminRuleProposals(session.token),
      api.getAdminReports(session.token),
      api.getAdminDisputes(session.token),
      api.getAdminWalletTopups(session.token),
      api.getAdminWalletWithdrawals(session.token),
    ]);
    setApplications(hostApplications);
    setProposals(ruleProposals);
    setReports(moderationReports);
    setDisputes(gameDisputes);
    setWalletTopups(recentTopups);
    setWalletWithdrawals(pendingWithdrawals);
  }

  useEffect(() => {
    if (!["operations", "reviews"].includes(adminTab)) return;
    refreshQueues().catch((error) => onNotice(error.message));
  }, [session.token, adminTab]);

  useEffect(() => {
    if (adminTab !== "analytics") return undefined;
    let stopped = false;
    let timer;
    const refreshAnalytics = async () => {
      setSiteAnalyticsLoading(true);
      setSiteAnalyticsError("");
      try {
        const result = await api.getAdminSiteAnalytics(session.token);
        if (!stopped) setSiteAnalytics(result);
      } catch (error) {
        if (!stopped) setSiteAnalyticsError(error.message);
      } finally {
        if (!stopped) {
          setSiteAnalyticsLoading(false);
          timer = window.setTimeout(refreshAnalytics, 30000);
        }
      }
    };
    void refreshAnalytics();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [session.token, adminTab, siteAnalyticsReload]);

  async function reviewHost(applicationId, decision) {
    try {
      await api.reviewHostApplication(session.token, applicationId, decision);
      await refreshQueues();
      onNotice(`Host application ${decision === "approve" ? "approved" : "rejected"}.`);
    } catch (error) {
      onNotice(error.message);
    }
  }

  async function reviewRules(proposalId, decision) {
    try {
      await api.reviewRuleProposal(session.token, proposalId, decision);
      if (decision === "approve") onRulebooksChange(await api.getRulebooks());
      await refreshQueues();
      onNotice(`Rulebook proposal ${decision === "approve" ? "approved" : "rejected"}.`);
    } catch (error) {
      onNotice(error.message);
    }
  }

  async function reviewReport(reportId, decision) {
    const reportResolution = resolutions[reportId]?.trim() || "Dismissed after review.";
    try {
      await api.reviewModerationReport(
        session.token,
        reportId,
        decision,
        reportResolution,
      );
      setResolutions((current) => ({ ...current, [reportId]: "" }));
      await refreshQueues();
      onNotice(`Moderation report ${decision === "resolve" ? "resolved" : "dismissed"}.`);
    } catch (error) {
      onNotice(error.message);
    }
  }

  async function reviewDispute(disputeId, decision) {
    const resolution = resolutions[`dispute-${disputeId}`]?.trim();
    if (!resolution || resolution.length < 10) {
      onNotice("Enter a resolution note with at least 10 characters.");
      return;
    }
    try {
      await api.reviewGameDispute(session.token, disputeId, decision, resolution);
      setResolutions((current) => ({ ...current, [`dispute-${disputeId}`]: "" }));
      await refreshQueues();
      onNotice(`Game dispute ${decision === "resolve" ? "resolved" : "dismissed"}.`);
    } catch (error) {
      onNotice(error.message);
    }
  }

  async function submitTopup(event) {
    event.preventDefault();
    if (topupPending) return;
    const amountKobo = nairaToKobo(topup.amount);
    if (!Number.isInteger(amountKobo) || amountKobo < 100) {
      setTopupFeedback({
        type: "error",
        message: "Enter a top-up amount of at least NGN 1.00.",
      });
      return;
    }
    setTopupPending(true);
    setTopupFeedback(null);
    try {
      const result = await api.createAdminWalletTopup(session.token, {
        username: topup.username.trim(),
        amount_kobo: amountKobo,
        reference: topup.reference.trim(),
        reason: topup.reason.trim(),
      });
      setTopup({ username: "", amount: "", reference: "", reason: "" });
      try {
        await refreshQueues();
        setTopupFeedback({
          type: "success",
          message: `Top-up recorded for ${result.username}. Available balance: ${formatNaira(result.available_kobo)}.`,
        });
      } catch (error) {
        setTopupFeedback({
          type: "warning",
          message: `Top-up recorded for ${result.username}, but recent top-ups could not refresh: ${error.message}`,
        });
      }
    } catch (error) {
      setTopupFeedback({
        type: "error",
        message: `Top-up failed: ${error.message}`,
      });
    } finally {
      setTopupPending(false);
    }
  }

  async function finalizeWithdrawal(withdrawalId) {
    const otp = withdrawalOtps[withdrawalId]?.trim();
    if (!otp) {
      onNotice("Enter the Paystack transfer OTP.");
      return;
    }
    try {
      await api.finalizeWalletWithdrawal(session.token, withdrawalId, otp);
      setWithdrawalOtps((current) => ({ ...current, [withdrawalId]: "" }));
      await refreshQueues();
      onNotice("Paystack transfer confirmation submitted.");
    } catch (error) {
      onNotice(error.message);
    }
  }

  return (
    <section id="admin" className="workflow-section admin-workspace" aria-label="Administrator tools">
      <div className="admin-workspace-heading">
        <div>
          <p className="eyebrow">ADMINISTRATION</p>
          <h2>Admin workspace</h2>
          <p className="admin-workspace-description">
            Manage platform accounts, wallets, and community activity.
          </p>
        </div>
        <ActionButton className="link" onClick={onCloseFocus}>
          Back to AusPlay
        </ActionButton>
      </div>
      <div className="admin-workspace-tabs" role="tablist" aria-label="Administration sections">
        <button
          type="button"
          id="admin-users-tab"
          className={`admin-workspace-tab${adminTab === "users" ? " selected" : ""}`}
          role="tab"
          aria-selected={adminTab === "users"}
          aria-controls="admin-users-panel"
          tabIndex={adminTab === "users" ? 0 : -1}
          onClick={() => setAdminTab("users")}
          onKeyDown={handleAdminTabKeyDown}
        >
          Users
        </button>
        <button
          type="button"
          id="admin-operations-tab"
          className={`admin-workspace-tab${adminTab === "operations" ? " selected" : ""}`}
          role="tab"
          aria-selected={adminTab === "operations"}
          aria-controls="admin-operations-panel"
          tabIndex={adminTab === "operations" ? 0 : -1}
          onClick={() => setAdminTab("operations")}
          onKeyDown={handleAdminTabKeyDown}
        >
          Wallets &amp; operations
        </button>
        <button
          type="button"
          id="admin-reviews-tab"
          className={`admin-workspace-tab${adminTab === "reviews" ? " selected" : ""}`}
          role="tab"
          aria-selected={adminTab === "reviews"}
          aria-controls="admin-reviews-panel"
          tabIndex={adminTab === "reviews" ? 0 : -1}
          onClick={() => setAdminTab("reviews")}
          onKeyDown={handleAdminTabKeyDown}
        >
          Reports &amp; disputes ({reports.length + disputes.length})
        </button>
        <button
          type="button"
          id="admin-analytics-tab"
          className={`admin-workspace-tab${adminTab === "analytics" ? " selected" : ""}`}
          role="tab"
          aria-selected={adminTab === "analytics"}
          aria-controls="admin-analytics-panel"
          tabIndex={adminTab === "analytics" ? 0 : -1}
          onClick={() => setAdminTab("analytics")}
          onKeyDown={handleAdminTabKeyDown}
        >
          Site analytics
        </button>
      </div>
      <div
        id="admin-users-panel"
        role="tabpanel"
        aria-labelledby="admin-users-tab"
        hidden={adminTab !== "users"}
      >
        <AdminUsersWorkspace session={session} />
      </div>
      <div
        id="admin-operations-panel"
        role="tabpanel"
        aria-labelledby="admin-operations-tab"
        hidden={adminTab !== "operations"}
      >
      <h3 className="admin-operations-title">Wallets and operations</h3>
      <p className="section-note">
        Review wallet transactions, host applications, and rulebook proposals.
      </p>
      <div className="admin-queues">
        <form className="card workflow-card" onSubmit={submitTopup}>
          <h3>Top up a player wallet</h3>
          <p>Only credit a wallet after you have verified the off-platform funding.</p>
          <label>
            Player username
            <input
              minLength="3"
              maxLength="32"
              required
              value={topup.username}
              onChange={(event) => {
                setTopup((current) => ({ ...current, username: event.target.value }));
                setTopupFeedback(null);
              }}
            />
          </label>
          <label>
            Amount (NGN)
            <input
              type="number"
              min="1"
              step="0.01"
              required
              value={topup.amount}
              onChange={(event) => {
                setTopup((current) => ({ ...current, amount: event.target.value }));
                setTopupFeedback(null);
              }}
            />
          </label>
          <label>
            Funding reference
            <input
              minLength="6"
              maxLength="80"
              required
              value={topup.reference}
              onChange={(event) => {
                setTopup((current) => ({ ...current, reference: event.target.value }));
                setTopupFeedback(null);
              }}
            />
          </label>
          <label>
            Audit reason
            <input
              minLength="10"
              maxLength="240"
              required
              value={topup.reason}
              onChange={(event) => {
                setTopup((current) => ({ ...current, reason: event.target.value }));
                setTopupFeedback(null);
              }}
            />
          </label>
          <ActionButton className="btn" type="submit" loading={topupPending}>
            {topupPending ? "Recording top-up..." : "Record top-up"}
          </ActionButton>
          {topupFeedback && (
            <p
              className={`wallet-topup-feedback ${topupFeedback.type}`}
              role={topupFeedback.type === "error" ? "alert" : "status"}
              aria-live={topupFeedback.type === "error" ? "assertive" : "polite"}
            >
              {topupFeedback.message}
            </p>
          )}
        </form>
        <div className="card workflow-card">
          <h3>Pending Paystack withdrawals ({walletWithdrawals.length})</h3>
          {walletWithdrawals.length ? walletWithdrawals.map((item) => (
            <article className="queue-item" key={item.id}>
              <strong>{item.username} · {formatNaira(item.amount_kobo)}</strong>
              <p>{item.reference} · {item.status_detail || item.status}</p>
              {item.transfer_code && (
                <label>
                  Paystack transfer OTP
                  <input
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    value={withdrawalOtps[item.id] || ""}
                    onChange={(event) => setWithdrawalOtps((current) => ({
                      ...current,
                      [item.id]: event.target.value,
                    }))}
                  />
                </label>
              )}
              {item.transfer_code && (
                <ActionButton className="btn" onClick={() => finalizeWithdrawal(item.id)}>
                  Confirm transfer
                </ActionButton>
              )}
            </article>
          )) : <p>No withdrawals are waiting for transfer approval.</p>}
        </div>
      </div>
      <section className="card admin-topup-history" aria-labelledby="admin-topup-history-heading">
        <div className="admin-topup-history-heading">
          <h3 id="admin-topup-history-heading">Recent top-ups</h3>
          <span>{walletTopups.length} records</span>
        </div>
        {walletTopups.length ? (
          <div className="admin-table-scroll" role="region" aria-label="Recent wallet top-ups" tabIndex={0}>
            <table className="admin-data-table">
              <thead>
                <tr>
                  <th scope="col">Date</th>
                  <th scope="col">Username</th>
                  <th scope="col">Amount</th>
                  <th scope="col">Reference</th>
                  <th scope="col">Audit reason</th>
                </tr>
              </thead>
              <tbody>
                {walletTopups.map((item) => (
                  <tr key={item.reference}>
                    <td>
                      <time dateTime={item.created_at}>
                        {new Date(item.created_at).toLocaleString()}
                      </time>
                    </td>
                    <td>{item.username}</td>
                    <td>{formatNaira(item.amount_kobo)}</td>
                    <td className="admin-table-long-text">{item.reference}</td>
                    <td className="admin-table-long-text">{item.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p>No wallet top-ups recorded.</p>}
      </section>
      <div className="admin-queues">
        <div className="card workflow-card">
          <h3>Host applications ({applications.length})</h3>
          {applications.length ? applications.map((application) => (
            <article className="queue-item" key={application.id}>
              <strong>{application.username}</strong>
              <p>{application.motivation}</p>
              <div className="queue-actions">
                <ActionButton className="btn" onClick={() => reviewHost(application.id, "approve")}>
                  Approve
                </ActionButton>
                <ActionButton className="link" onClick={() => reviewHost(application.id, "reject")}>
                  Reject
                </ActionButton>
              </div>
            </article>
          )) : <p>No pending Host applications.</p>}
        </div>
        <div className="card workflow-card">
          <h3>Rulebook proposals ({proposals.length})</h3>
          {proposals.length ? proposals.map((proposal) => (
            <article className="queue-item" key={proposal.id}>
              <strong>{proposal.title} · {proposal.game_id}</strong>
              <p>Submitted by {proposal.username}</p>
              <p>{proposal.content}</p>
              <div className="queue-actions">
                <ActionButton className="btn" onClick={() => reviewRules(proposal.id, "approve")}>
                  Publish
                </ActionButton>
                <ActionButton className="link" onClick={() => reviewRules(proposal.id, "reject")}>
                  Reject
                </ActionButton>
              </div>
            </article>
          )) : <p>No pending rulebook proposals.</p>}
        </div>
      </div>
      </div>
      <div
        id="admin-reviews-panel"
        role="tabpanel"
        aria-labelledby="admin-reviews-tab"
        hidden={adminTab !== "reviews"}
      >
        <h3 className="admin-operations-title">Reports and disputes</h3>
        <p className="section-note">
          Review each case and record a resolution or dismissal. These actions do not automatically
          suspend accounts or change match results.
        </p>
        <AdminReviewQueues
          reports={reports}
          disputes={disputes}
          resolutions={resolutions}
          setResolutions={setResolutions}
          onReviewReport={reviewReport}
          onReviewDispute={reviewDispute}
        />
      </div>
      <div
        id="admin-analytics-panel"
        role="tabpanel"
        aria-labelledby="admin-analytics-tab"
        hidden={adminTab !== "analytics"}
      >
        <div className="admin-analytics-heading">
          <div>
            <h3 className="admin-operations-title">Site activity</h3>
            <p className="section-note">
              Anonymous browser estimates. Active players are browsers seen playing within the last
              90 seconds; counts refresh automatically.
            </p>
          </div>
          <ActionButton
            className="link"
            onClick={() => setSiteAnalyticsReload((current) => current + 1)}
            disabled={siteAnalyticsLoading}
          >
            {siteAnalyticsLoading ? "Refreshing..." : "Refresh"}
          </ActionButton>
        </div>
        {siteAnalyticsError && (
          <div className="admin-users-error">
            <p role="alert">Could not load site analytics: {siteAnalyticsError}</p>
            <ActionButton
              className="link"
              onClick={() => setSiteAnalyticsReload((current) => current + 1)}
            >
              Try again
            </ActionButton>
          </div>
        )}
        {siteAnalyticsLoading && !siteAnalytics && (
          <p role="status">Loading site activity...</p>
        )}
        {siteAnalytics && (
          <>
            <div className="admin-analytics-stats">
              <article className="card admin-analytics-stat">
                <span>Unique visitors · all time</span>
                <strong>{siteAnalytics.total_visitors.toLocaleString()}</strong>
              </article>
              <article className="card admin-analytics-stat">
                <span>Unique visitors · today</span>
                <strong>{siteAnalytics.visitors_today.toLocaleString()}</strong>
              </article>
              <article className="card admin-analytics-stat">
                <span>Page views · all time</span>
                <strong>{siteAnalytics.page_views.toLocaleString()}</strong>
              </article>
              <article className="card admin-analytics-stat">
                <span>Playing now</span>
                <strong>{siteAnalytics.active_game_players.toLocaleString()}</strong>
              </article>
            </div>
            <section className="card admin-analytics-games" aria-labelledby="admin-analytics-games-heading">
              <h4 id="admin-analytics-games-heading">Active players by game</h4>
              {siteAnalytics.active_games.length ? (
                <div className="admin-analytics-game-list">
                  {siteAnalytics.active_games.map((game) => (
                    <div className="admin-analytics-game-row" key={game.game_id}>
                      <span>{game.name}</span>
                      <strong>{game.players.toLocaleString()}</strong>
                    </div>
                  ))}
                </div>
              ) : (
                <p>No active game sessions right now.</p>
              )}
            </section>
          </>
        )}
      </div>
    </section>
  );
}

function AdminReviewQueues({
  reports,
  disputes,
  resolutions,
  setResolutions,
  onReviewReport,
  onReviewDispute,
}) {
  return (
    <div className="admin-queues admin-review-queues">
      <div className="card workflow-card">
        <h3>Moderation reports ({reports.length})</h3>
        {reports.length ? reports.map((report) => (
          <article className="queue-item" key={report.id}>
            <strong>{report.category.replaceAll("_", " ")}</strong>
            <p>
              Reported by {report.reporter}
              {report.room_name ? ` · Room: ${report.room_name}` : ""}
              {report.target_username ? ` · User: ${report.target_username}` : ""}
            </p>
            <p>{report.details}</p>
            <label>
              Resolution note
              <textarea
                value={resolutions[report.id] || ""}
                onChange={(event) => setResolutions((current) => ({
                  ...current,
                  [report.id]: event.target.value,
                }))}
                minLength={10}
                maxLength={1000}
                rows={2}
              />
            </label>
            <div className="queue-actions">
              <ActionButton
                className="btn"
                disabled={(resolutions[report.id] || "").trim().length < 10}
                onClick={() => onReviewReport(report.id, "resolve")}
              >
                Resolve
              </ActionButton>
              <ActionButton className="link" onClick={() => onReviewReport(report.id, "dismiss")}>
                Dismiss
              </ActionButton>
            </div>
          </article>
        )) : <p>No open moderation reports.</p>}
      </div>
      <div className="card workflow-card">
        <h3>Game disputes ({disputes.length})</h3>
        {disputes.length ? disputes.map((dispute) => (
          <article className="queue-item" key={dispute.id}>
            <strong>{dispute.game_id} · {dispute.room_name}</strong>
            <p>Submitted by {dispute.reporter} · game version {dispute.game_version}</p>
            <p>{dispute.details}</p>
            <details className="dispute-snapshot">
              <summary>Review recorded game snapshot</summary>
              <pre>{JSON.stringify(dispute.snapshot, null, 2)}</pre>
            </details>
            <label>
              Resolution note
              <textarea
                value={resolutions[`dispute-${dispute.id}`] || ""}
                onChange={(event) => setResolutions((current) => ({
                  ...current,
                  [`dispute-${dispute.id}`]: event.target.value,
                }))}
                minLength={10}
                maxLength={1000}
                rows={2}
              />
            </label>
            <div className="queue-actions">
              <ActionButton
                className="btn"
                disabled={(resolutions[`dispute-${dispute.id}`] || "").trim().length < 10}
                onClick={() => onReviewDispute(dispute.id, "resolve")}
              >
                Resolve
              </ActionButton>
              <ActionButton
                className="link"
                onClick={() => onReviewDispute(dispute.id, "dismiss")}
              >
                Dismiss
              </ActionButton>
            </div>
          </article>
        )) : <p>No open game disputes.</p>}
      </div>
    </div>
  );
}

function RoomReportForm({ token, roomId, onCancel, onSubmitted, onNotice }) {
  const [category, setCategory] = useState("other");
  const [details, setDetails] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setSubmitting(true);
    try {
      await api.submitModerationReport(token, {
        room_id: roomId,
        category,
        details,
      });
      setDetails("");
      onSubmitted();
      onNotice("Room report submitted to the moderation queue.");
    } catch (error) {
      onNotice(error.message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form className="report-form" onSubmit={submit}>
      <label>
        Report category
        <select value={category} onChange={(event) => setCategory(event.target.value)}>
          <option value="cheating">Cheating</option>
          <option value="harassment">Harassment</option>
          <option value="inappropriate_content">Inappropriate content</option>
          <option value="other">Other</option>
        </select>
      </label>
      <label>
        What happened?
        <textarea
          value={details}
          onChange={(event) => setDetails(event.target.value)}
          minLength={20}
          maxLength={2000}
          rows={3}
          required
        />
      </label>
      <div className="queue-actions">
        <ActionButton className="btn" type="submit" loading={submitting}>
          {submitting ? "Submitting..." : "Submit report"}
        </ActionButton>
        <ActionButton className="link" type="button" onClick={onCancel}>Cancel</ActionButton>
      </div>
    </form>
  );
}

function ResponsiblePlaySettings({ token, reminderMinutes, onReminderChange, onNotice }) {
  const [saving, setSaving] = useState(false);

  async function saveReminder(event) {
    const minutes = Number(event.target.value);
    try {
      setSaving(true);
      const saved = await api.saveResponsiblePlaySettings(token, minutes);
      onReminderChange(saved.break_reminder_minutes);
      onNotice(
        minutes === 0
          ? "Break reminders are turned off."
          : `Break reminder set for every ${minutes} minutes of active play.`,
      );
    } catch (error) {
      onNotice(error.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="workflow-section" aria-label="Responsible play settings">
      <div className="card workflow-card responsible-card">
        <p className="eyebrow">YOUR WELLBEING</p>
        <h2>Break reminders</h2>
        <p>
          Reminders count time while AusPlay is visible. They are optional and do not limit
          access to free practice games.
        </p>
        <label className="reminder-setting">
          Remind me to take a break
          <select
            value={reminderMinutes}
            onChange={saveReminder}
            disabled={saving}
          >
            <option value={30}>Every 30 minutes</option>
            <option value={60}>Every hour</option>
            <option value={90}>Every 90 minutes</option>
            <option value={120}>Every 2 hours</option>
            <option value={0}>Turn reminders off</option>
          </select>
        </label>
      </div>
    </section>
  );
}

function GameDisputePanel({ token, roomId, onNotice }) {
  const [dispute, setDispute] = useState(undefined);
  const [details, setDetails] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [filingAnother, setFilingAnother] = useState(false);

  useEffect(() => {
    let stopped = false;
    api.getMyGameDispute(token, roomId)
      .then((result) => {
        if (!stopped) setDispute(result);
      })
      .catch((error) => {
        if (!stopped) onNotice(error.message);
      });
    return () => {
      stopped = true;
    };
  }, [token, roomId]);

  async function submit(event) {
    event.preventDefault();
    setSubmitting(true);
    try {
      const created = await api.submitGameDispute(token, roomId, details);
      setDispute(created);
      setDetails("");
      setFilingAnother(false);
      onNotice("Game result dispute submitted for administrator review.");
    } catch (error) {
      onNotice(error.message);
    } finally {
      setSubmitting(false);
    }
  }

  const showForm = !dispute || filingAnother;
  return (
    <div className="card dispute-panel">
      <p className="eyebrow">MATCH REVIEW</p>
      <h3>Dispute this result</h3>
      <p>
        Disputes are reviewed against the recorded game history. Submitting one does not
        automatically change the result.
      </p>
      {dispute && !filingAnother && (
        <div className="dispute-status">
          <strong>Status: {dispute.status}</strong>
          <p>{dispute.details}</p>
          {dispute.resolution && <p>Review note: {dispute.resolution}</p>}
          {dispute.status !== "open" && (
            <ActionButton className="link" onClick={() => setFilingAnother(true)}>
              File another dispute
            </ActionButton>
          )}
        </div>
      )}
      {showForm && (
        <form className="report-form" onSubmit={submit}>
          <label>
            Explain what seems wrong with the result
            <textarea
              value={details}
              onChange={(event) => setDetails(event.target.value)}
              minLength={20}
              maxLength={2000}
              rows={4}
              required
            />
          </label>
          <ActionButton className="btn" type="submit" loading={submitting}>
            {submitting ? "Submitting..." : "Submit dispute"}
          </ActionButton>
        </form>
      )}
    </div>
  );
}

const LUDO_TRACK_CELLS = [
  [6, 0],
  ...Array.from({ length: 5 }, (_, index) => [6, index + 1]),
  ...Array.from({ length: 6 }, (_, index) => [5 - index, 6]),
  [0, 7],
  [0, 8],
  ...Array.from({ length: 5 }, (_, index) => [index + 1, 8]),
  ...Array.from({ length: 6 }, (_, index) => [6, index + 9]),
  [7, 14],
  [8, 14],
  ...Array.from({ length: 5 }, (_, index) => [8, 13 - index]),
  ...Array.from({ length: 6 }, (_, index) => [index + 9, 8]),
  [14, 7],
  [14, 6],
  ...Array.from({ length: 5 }, (_, index) => [13 - index, 6]),
  ...Array.from({ length: 6 }, (_, index) => [8, 5 - index]),
  [7, 0],
];

const LUDO_HOME_CELLS = {
  red: [[7, 1], [7, 2], [7, 3], [7, 4], [7, 5]],
  green: [[1, 7], [2, 7], [3, 7], [4, 7], [5, 7]],
  yellow: [[7, 13], [7, 12], [7, 11], [7, 10], [7, 9]],
  blue: [[13, 7], [12, 7], [11, 7], [10, 7], [9, 7]],
};

const LUDO_HOME_GOALS = {
  red: [7, 6],
  green: [6, 7],
  yellow: [7, 8],
  blue: [8, 7],
};

const LUDO_BASE_TOKEN_SLOTS = {
  red: [[1, 1], [1, 4], [4, 1], [4, 4]],
  green: [[1, 10], [1, 13], [4, 10], [4, 13]],
  yellow: [[10, 10], [10, 13], [13, 10], [13, 13]],
  blue: [[10, 1], [10, 4], [13, 1], [13, 4]],
};

const LUDO_SAFE_SQUARES = new Set([0, 8, 13, 21, 26, 34, 39, 47]);
const LUDO_DIE_PIPS = {
  1: [4],
  2: [0, 8],
  3: [0, 4, 8],
  4: [0, 2, 6, 8],
  5: [0, 2, 4, 6, 8],
  6: [0, 2, 3, 5, 6, 8],
};

function LudoBoard({ game, onRoll, onMove, actionPending }) {
  const { state, legal_moves: legalMoves, viewer, players } = game;
  const [fairnessStatus, setFairnessStatus] = useState("");
  const [selectedDieIndex, setSelectedDieIndex] = useState(0);
  const [boardRotated, setBoardRotated] = useState(false);
  useEffect(() => setFairnessStatus(""), [game.room_id]);
  const remainingDice = Array.isArray(state.remaining_dice)
    ? state.remaining_dice
    : state.die_value == null ? [] : [0];
  const storedDice = Array.isArray(state.dice_values)
    ? state.dice_values
    : state.die_value == null ? [] : [state.die_value];
  const previousDice = Array.isArray(state.last_roll)
    ? state.last_roll
    : Number.isInteger(state.last_roll) ? [state.last_roll] : [];
  const displayDice = (storedDice.length ? storedDice : previousDice)
    .concat([null, null])
    .slice(0, 2);
  const remainingDiceKey = remainingDice.join(",");
  useEffect(() => {
    if (remainingDice.length && !remainingDice.includes(selectedDieIndex)) {
      setSelectedDieIndex(remainingDice[0]);
    } else if (!remainingDice.length) {
      setSelectedDieIndex(0);
    }
  }, [game.version, remainingDiceKey]);
  const currentPlayer = state.players.find((player) => player.user_id === state.turn_user_id);
  const canRoll = viewer.is_turn && remainingDice.length === 0 && state.status === "active";
  const selectedDieMoves = legalMoves.filter(
    (move) => (move.die_index ?? 0) === selectedDieIndex,
  );
  const currentPlayerName = currentPlayer ? players[currentPlayer.color] : "";
  const skippedDice = state.skipped_dice?.length > 0;
  const resultMessage = state.last_result === "no_legal_move"
    ? state.extra_roll_available
      ? "No token can move. Double six: roll again."
      : "No legal move. Turn passed."
    : state.last_result === "some_dice_unavailable"
      ? "No legal move for one die. Use the other die."
    : state.last_result === "captured"
      ? skippedDice
        ? "Token captured and sent back to base. The other die had no legal move."
        : "Token captured and sent back to base."
    : skippedDice
      ? state.extra_roll_available
        ? "One die had no legal move. Double six: roll again."
        : "One die had no legal move and was skipped."
      : state.extra_roll_available
        ? "Double six! Roll both dice again."
        : "";
  const trackIndexByCell = new Map(
    LUDO_TRACK_CELLS.map(([row, column], index) => [`${row}-${column}`, index]),
  );
  const homeColorByCell = new Map(
    Object.entries(LUDO_HOME_CELLS).flatMap(([color, coordinates]) =>
      coordinates.map(([row, column]) => [`${row}-${column}`, color])),
  );
  const goalColorByCell = new Map(
    Object.entries(LUDO_HOME_GOALS).map(([color, [row, column]]) => [`${row}-${column}`, color]),
  );
  const baseSlotByCell = new Map(
    Object.entries(LUDO_BASE_TOKEN_SLOTS).flatMap(([color, coordinates]) =>
      coordinates.map(([row, column], tokenIndex) => [
        `${row}-${column}`,
        { color, tokenIndex },
      ])),
  );
  const tokensByCell = new Map();
  state.players.forEach((player) => {
    player.tokens.forEach((progress, tokenIndex) => {
      let coordinates;
      if (progress === -1) {
        coordinates = LUDO_BASE_TOKEN_SLOTS[player.color][tokenIndex];
      } else if (progress === 57) {
        coordinates = LUDO_HOME_GOALS[player.color];
      } else if (progress >= 52) {
        coordinates = LUDO_HOME_CELLS[player.color][progress - 52];
      } else {
        coordinates = LUDO_TRACK_CELLS[(player.start_index + progress) % LUDO_TRACK_CELLS.length];
      }
      const key = `${coordinates[0]}-${coordinates[1]}`;
      const stack = tokensByCell.get(key) || [];
      stack.push({ player, progress, tokenIndex });
      tokensByCell.set(key, stack);
    });
  });
  const boardCells = Array.from({ length: 15 * 15 }, (_, index) => {
    const row = Math.floor(index / 15);
    const column = index % 15;
    const key = `${row}-${column}`;
    const trackIndex = trackIndexByCell.get(key);
    const baseColor = row < 6 && column < 6
      ? "red"
      : row < 6 && column > 8
        ? "green"
        : row > 8 && column > 8
          ? "yellow"
          : row > 8 && column < 6
            ? "blue"
            : "";
    const baseSlot = baseSlotByCell.get(key);
    const color = baseColor
      || homeColorByCell.get(key)
      || goalColorByCell.get(key)
      || baseSlot?.color
      || "";
    const isCenter = row === 7 && column === 7;
    const isSafe = trackIndex != null && LUDO_SAFE_SQUARES.has(trackIndex);
    const startPlayer = trackIndex == null
      ? null
      : state.players.find((player) => player.start_index === trackIndex);
    const classes = ["ludo-square"];
    if (baseColor) classes.push("base", baseColor);
    else if (homeColorByCell.has(key)) classes.push("home-lane", color);
    else if (goalColorByCell.has(key)) classes.push("home-goal", color);
    else if (trackIndex != null) classes.push("track");
    else if (row >= 6 && row <= 8 && column >= 6 && column <= 8) classes.push("center");
    if (baseSlot) classes.push("base-token-slot");
    if (isSafe) classes.push("safe");
    if (startPlayer) classes.push("start", startPlayer.color);
    if (isCenter) classes.push("center-star");
    const tokens = tokensByCell.get(key) || [];
    return (
      <div
        className={classes.join(" ")}
        key={key}
        role="gridcell"
        aria-label={`${color || "Track"} square${isSafe ? ", safe" : ""}`}
      >
        {baseSlot && <span className="ludo-base-pad" aria-hidden="true" />}
        {isSafe && <span className="ludo-safe-star" aria-hidden="true">★</span>}
        {startPlayer && (
          <span className={`ludo-start-arrow ${startPlayer.color}`} aria-hidden="true">
            {startPlayer.color === "red" ? "→"
              : startPlayer.color === "green" ? "↓"
                : startPlayer.color === "yellow" ? "←" : "↑"}
          </span>
        )}
        {isCenter && <span className="ludo-center-mark" aria-hidden="true">★</span>}
        {tokens.length > 0 && (
          <span className={`ludo-token-stack${tokens.length > 1 ? " stacked" : ""}`}>
            {tokens.map(({ player, progress, tokenIndex }) => {
              const canMove = viewer.is_turn
                && player.user_id === viewer.user_id
                && selectedDieMoves.some((move) => move.token_index === tokenIndex);
              const position = progress === -1
                ? "in base"
                : progress === 57
                  ? "home"
                  : progress >= 52
                    ? `home lane ${progress - 51} of 6`
                    : `track square ${(player.start_index + progress) % 52 + 1}`;
              return (
                <button
                  type="button"
                  className={`ludo-token-piece ${player.color}${canMove ? " movable" : ""}${progress === 57 ? " finished" : ""}`}
                  key={`${player.user_id}-${tokenIndex}`}
                  onClick={() => onMove(tokenIndex, selectedDieIndex)}
                  disabled={!canMove || actionPending}
                  aria-label={`${players[player.color]} ${player.color} token ${tokenIndex + 1}, ${position}`}
                  title={`${player.color} token ${tokenIndex + 1}`}
                >
                  {tokenIndex + 1}
                </button>
              );
            })}
          </span>
        )}
      </div>
    );
  });

  async function verifyFairness() {
    setFairnessStatus("Verifying recorded rolls...");
    try {
      const verified = await verifyLudoProof(game.fairness);
      setFairnessStatus(
        verified
          ? `Verified ${game.fairness.rolls.length} recorded rolls.`
          : "Verification failed. Do not rely on these rolls.",
      );
    } catch (error) {
      setFairnessStatus(`Could not verify rolls: ${error.message}`);
    }
  }

  function renderPlayerChip(color) {
    const player = state.players.find((candidate) => candidate.color === color);
    if (!player) return null;

    const isTurn = player.user_id === state.turn_user_id;
    const homeCount = player.tokens.filter((progress) => progress === 57).length;
    const trackCount = player.tokens.filter((progress) => progress >= 0 && progress < 57).length;
    const name = players[player.color];
    return (
      <div className={`ludo-player-chip ${color}${isTurn ? " active" : ""}`}>
        <div className="ludo-player-chip-heading">
          <strong>
            <TurnIndicator
              playerName={name}
              isTurn={isTurn}
              gameActive={state.status === "active"}
              turnStartedAt={game.turn_started_at}
            />
            <PlayerProfileLink username={name}>{name}</PlayerProfileLink>
          </strong>
          {player.user_id === viewer.user_id && <span className="ludo-player-you">You</span>}
        </div>
        <span className="ludo-player-chip-meta">
          {color} · {trackCount} out · {homeCount} home
        </span>
      </div>
    );
  }

  return (
    <div className="ludo-layout">
      <div className="ludo-board-area">
        <div className="ludo-board-toolbar">
          <div className="ludo-board-actions">
            <RotateBoardButton
              rotated={boardRotated}
              onClick={() => setBoardRotated((rotated) => !rotated)}
            />
            <ActionButton
              className="btn ludo-roll-button"
              onClick={onRoll}
              disabled={!canRoll || actionPending}
            >
              {actionPending ? "Rolling..." : "Roll both dice"}
            </ActionButton>
          </div>
          <div
            className="ludo-dice-row"
            role="group"
            aria-label="Dice rolled. Choose one die to move a token."
          >
            {displayDice.map((value, dieIndex) => {
              const dieAvailable = remainingDice.includes(dieIndex);
              const skipped = state.skipped_dice?.includes(dieIndex);
              return (
                <button
                  type="button"
                  className={`ludo-die-choice${dieAvailable ? " available" : ""}${selectedDieIndex === dieIndex && dieAvailable ? " selected" : ""}${skipped ? " skipped" : ""}`}
                  key={dieIndex}
                  onClick={() => setSelectedDieIndex(dieIndex)}
                  disabled={!dieAvailable || !viewer.is_turn || actionPending}
                  aria-pressed={selectedDieIndex === dieIndex && dieAvailable}
                  aria-label={
                    value
                      ? `Die ${dieIndex + 1} shows ${value}${skipped ? ", no legal move" : ""}`
                      : `Die ${dieIndex + 1}, not rolled`
                  }
                  title={dieAvailable ? `Select die ${dieIndex + 1}` : `Die ${dieIndex + 1}`}
                >
                  <span className="ludo-die-label">DIE {dieIndex + 1}</span>
                  <span className={`ludo-die-face${value ? "" : " empty"}`} aria-hidden="true">
                    {Array.from({ length: 9 }, (_, index) => (
                      <span
                        className={LUDO_DIE_PIPS[value]?.includes(index) ? "pip" : ""}
                        key={index}
                      />
                    ))}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
        <div className={`ludo-board-stage${boardRotated ? " rotated" : ""}`}>
          <div className="ludo-player-position red">{renderPlayerChip("red")}</div>
          <div className="ludo-player-position green">{renderPlayerChip("green")}</div>
          <div className="ludo-board-wrap">
            <div className="ludo-board" role="grid" aria-label="Ludo board">
              {boardCells}
            </div>
          </div>
          <div className="ludo-player-position blue">{renderPlayerChip("blue")}</div>
          <div className="ludo-player-position yellow">{renderPlayerChip("yellow")}</div>
        </div>
      </div>
      <aside className="ludo-sidebar">
        <div className="ludo-controls card">
          <div className="ludo-turn-heading">
            <div>
              <span className="eyebrow">{state.status === "finished" ? "GAME OVER" : "CURRENT TURN"}</span>
              <strong>{currentPlayerName || "Waiting for player"}</strong>
            </div>
          </div>
          <p>
            {state.status === "finished"
              ? state.winner_user_id === viewer.user_id
                ? "You won the game!"
                : `${players[currentPlayer?.color]} won the game.`
              : viewer.is_turn
                ? remainingDice.length
                  ? `Choose a die, then move one highlighted token by its value. ${remainingDice.length} ${remainingDice.length === 1 ? "move" : "moves"} left.`
                  : "Roll both dice. A six brings a token out of base."
                : `Waiting for ${currentPlayerName} to roll both dice.`}
          </p>
          {resultMessage && <p className="ludo-result">{resultMessage}</p>}
          {game.fairness?.available && (
            <details className="fairness-info">
              <summary>Roll fairness</summary>
              <p>Server-seed commitment (SHA-256)</p>
              <code>{game.fairness.server_seed_hash}</code>
              {game.fairness.server_seed ? (
                <>
                  <p>Revealed server seed</p>
                  <code>{game.fairness.server_seed}</code>
                  <ActionButton className="link" onClick={verifyFairness}>Verify recorded rolls</ActionButton>
                  <details className="fairness-rolls">
                    <summary>Show roll proof data ({game.fairness.rolls.length})</summary>
                    <ol>
                      {game.fairness.rolls.map((roll) => (
                        <li key={roll.nonce}>
                          Roll {roll.nonce}: {roll.value} · client seed <code>{roll.client_seed}</code>
                        </li>
                      ))}
                    </ol>
                  </details>
                  {fairnessStatus && <p role="status">{fairnessStatus}</p>}
                </>
              ) : game.solo ? null : (
                <p>Seed reveal is available after the match is finished.</p>
              )}
            </details>
          )}
        </div>
      </aside>
    </div>
  );
}

function PlayerProfileLink({ username, children }) {
  if (!username || username.startsWith("Computer")) return children || username;
  return (
    <a
      className="player-profile-link"
      href={`/?player=${encodeURIComponent(username)}`}
      target="_blank"
      rel="noreferrer"
    >
      {children || username}
    </a>
  );
}

function TurnIndicator({ playerName, isTurn, gameActive = true, turnStartedAt }) {
  const state = !gameActive ? "finished" : isTurn ? "active" : "waiting";
  const label = !gameActive
    ? `${playerName}: game finished`
    : isTurn
      ? `${playerName}: to move`
      : `${playerName}: waiting`;
  return (
    <span className="turn-indicator-group">
      <span className={`turn-indicator ${state}`} role="img" aria-label={label} title={label} />
      {isTurn && gameActive && turnStartedAt && (
        <TurnElapsedTime startedAt={turnStartedAt} />
      )}
    </span>
  );
}

function TurnElapsedTime({ startedAt }) {
  const [clock, setClock] = useState(Date.now());
  const [timerStartedAt, setTimerStartedAt] = useState(Date.now());

  useEffect(() => {
    if (!Number.isFinite(Date.parse(startedAt))) return undefined;
    const now = Date.now();
    setTimerStartedAt(now);
    setClock(now);
    const updateClockWhenVisible = () => {
      if (document.visibilityState === "visible") setClock(Date.now());
    };
    const timer = window.setInterval(updateClockWhenVisible, 1000);
    document.addEventListener("visibilitychange", updateClockWhenVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", updateClockWhenVisible);
    };
  }, [startedAt]);

  if (!Number.isFinite(Date.parse(startedAt))) return null;
  const elapsedSeconds = Math.max(0, Math.floor((clock - timerStartedAt) / 1000));
  const hours = Math.floor(elapsedSeconds / 3600);
  const minutes = Math.floor((elapsedSeconds % 3600) / 60);
  const seconds = elapsedSeconds % 60;
  const elapsed = hours
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
    : `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;

  return (
    <time className="turn-elapsed-time" aria-label={`${elapsed} on turn`}>
      {elapsed}
    </time>
  );
}

function ConfirmDialog({
  title,
  message,
  confirmLabel,
  onConfirm,
  onCancel,
  confirmClassName = "btn",
  confirmDisabled = false,
  cancelDisabled = false,
}) {
  const dialogRef = useRef(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return undefined;
    if (!dialog.open) dialog.showModal();
    return () => {
      if (dialog.open) dialog.close();
    };
  }, []);

  return (
    <dialog
      className="confirm-dialog"
      ref={dialogRef}
      aria-labelledby="confirm-dialog-title"
      aria-describedby="confirm-dialog-message"
      onCancel={(event) => {
        event.preventDefault();
        onCancel();
      }}
    >
      <h2 id="confirm-dialog-title">{title}</h2>
      <p id="confirm-dialog-message">{message}</p>
      <div className="confirm-dialog-actions">
        <button
          className="link"
          type="button"
          onClick={onCancel}
          disabled={cancelDisabled}
        >
          Cancel
        </button>
        <button
          className={confirmClassName}
          type="button"
          onClick={onConfirm}
          disabled={confirmDisabled}
        >
          {confirmLabel}
        </button>
      </div>
    </dialog>
  );
}

function CongratulationsDialog({
  gameName,
  level,
  nextLevel,
  isFinalLevel,
  saving = false,
  busyLabel = "Saving progress...",
  errorMessage = "",
  errorPrefix = "Could not continue: ",
  retryLabel = "Retry",
  continueDisabled = false,
  onRetry,
  onContinue,
  onClose,
}) {
  const dialogRef = useRef(null);
  const confettiColors = ["#f3c64e", "#73c78c", "#e06a5f", "#6db3e8", "#b487e8"];

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return undefined;
    if (!dialog.open) dialog.showModal();
    return () => {
      if (dialog.open) dialog.close();
    };
  }, []);

  return (
    <dialog
      className="confirm-dialog congratulations-dialog"
      ref={dialogRef}
      aria-labelledby="congratulations-title"
      aria-describedby="congratulations-message"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <div className="congratulations-confetti" aria-hidden="true">
        {Array.from({ length: 18 }, (_, index) => (
          <span
            key={index}
            style={{
              "--confetti-left": `${(index * 37) % 100}%`,
              "--confetti-delay": `${(index % 6) * -0.22}s`,
              "--confetti-color": confettiColors[index % confettiColors.length],
            }}
          />
        ))}
      </div>
      <div className="congratulations-badge" aria-hidden="true">🏆</div>
      <p className="eyebrow">LEVEL {level} COMPLETE</p>
      <h2 id="congratulations-title">Congratulations!</h2>
      <p id="congratulations-message">
        You beat {gameName} on level {level}.
        {isFinalLevel
          ? " You have completed every level!"
          : ` Ready for level ${nextLevel}?`}
      </p>
      {saving && <p className="congratulations-saving" role="status">{busyLabel}</p>}
      {errorMessage && (
        <div className="congratulations-error">
          <p role="alert">{errorPrefix}{errorMessage}</p>
          {onRetry && (
            <button className="link" type="button" onClick={onRetry}>{retryLabel}</button>
          )}
        </div>
      )}
      <div className="confirm-dialog-actions">
        <button className="link" type="button" onClick={onClose}>Stay here</button>
        <button
          className="btn"
          type="button"
          disabled={saving || Boolean(errorMessage) || continueDisabled}
          onClick={onContinue}
        >
          {saving
            ? "Saving..."
            : isFinalLevel
              ? `Play level ${level} again`
              : `Continue to level ${nextLevel}`}
        </button>
      </div>
    </dialog>
  );
}

function GameActionIcon({ action }) {
  return (
    <svg
      aria-hidden="true"
      focusable="false"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {action === "help" ? (
        <>
          <circle cx="12" cy="12" r="9" />
          <path d="M9.7 9a2.4 2.4 0 1 1 4.1 1.7c-1 .9-1.8 1.2-1.8 2.8" />
          <path d="M12 17h.01" />
        </>
      ) : action === "rotate" ? (
        <>
          <path d="M3 12a9 9 0 0 1 15-6l2 2M20 3v5h-5" />
          <path d="M21 12a9 9 0 0 1-15 6l-2-2M4 21v-5h5" />
        </>
      ) : action === "quit" ? (
        <>
          <path d="M12 3v9" />
          <path d="M6.34 6.34a8 8 0 1 0 11.32 0" />
        </>
      ) : (
        <>
          <path d="M20 11a8 8 0 1 1-2.34-5.66" />
          <path d="M20 4v5h-5" />
        </>
      )}
    </svg>
  );
}

function NavigationIcon({ name }) {
  const paths = {
    home: <path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1V10Z" />,
    games: <path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z" />,
    play: <path d="M8 5.5v13l10-6.5-10-6.5Z" />,
    bell: <><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9" /><path d="M10 21h4" /></>,
    predict: <><circle cx="12" cy="12" r="8" /><circle cx="12" cy="12" r="3" /><path d="M12 2v3M22 12h-3M12 22v-3M2 12h3" /></>,
    profile: <><circle cx="12" cy="8" r="3.5" /><path d="M5 20a7 7 0 0 1 14 0" /></>,
    admin: <><circle cx="12" cy="12" r="3" /><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.93 4.93l1.42 1.42M17.65 17.65l1.42 1.42M19.07 4.93l-1.42 1.42M6.35 17.65l-1.42 1.42" /></>,
  };
  return (
    <svg
      aria-hidden="true"
      focusable="false"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {paths[name]}
    </svg>
  );
}

function VirtualGamesWorkspace({ session, games, onLogin, isFocused, onCloseFocus }) {
  const [data, setData] = useState(null);
  const [wallet, setWallet] = useState(null);
  const [catalogue, setCatalogue] = useState([]);
  const [catalogueLoading, setCatalogueLoading] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [outcomes, setOutcomes] = useState({});
  const [accumulatorStake, setAccumulatorStake] = useState("10");
  const [saving, setSaving] = useState(false);
  const [predictionView, setPredictionView] = useState("board");
  const accumulatorRequestKeyRef = useRef("");
  const [fundingOpen, setFundingOpen] = useState(false);
  const [funding, setFunding] = useState({ amount: "", email: "" });
  const [fundingPending, setFundingPending] = useState(false);
  const [withdrawalOpen, setWithdrawalOpen] = useState(false);
  const [banks, setBanks] = useState([]);
  const [withdrawal, setWithdrawal] = useState({
    amount: "",
    account_name: "",
    account_number: "",
    bank_code: "",
  });
  const [withdrawing, setWithdrawing] = useState(false);
  const [clock, setClock] = useState(Date.now());
  const [selectedPredictionGame, setSelectedPredictionGame] = useState("");

  useEffect(() => {
    if (!session) {
      setData(null);
      setWallet(null);
      setLoading(false);
      setError("");
      setCatalogueLoading(true);
      let stopped = false;
      api.getVirtualGamesCatalogue()
        .then((result) => {
          if (!stopped) setCatalogue(result.games);
        })
        .catch((requestError) => {
          if (!stopped) setError(requestError.message);
        })
        .finally(() => {
          if (!stopped) setCatalogueLoading(false);
        });
      return () => {
        stopped = true;
      };
    }

    let stopped = false;
    let refreshing = false;
    const refresh = async (silent = false) => {
      if (refreshing) return;
      refreshing = true;
      if (!silent) setLoading(true);
      try {
        const latest = await api.getVirtualGames(session.token);
        if (!stopped) {
          setData(latest);
          setWallet((current) => ({
            ...current,
            currency: "NGN",
            available_kobo: latest.available_kobo,
            locked_kobo: latest.locked_kobo,
          }));
          setError("");
          const rounds = latest.active_rounds
            || (latest.active_round ? [latest.active_round] : []);
          setOutcomes((current) => Object.fromEntries(rounds.map((round) => [
            round.id,
            Object.prototype.hasOwnProperty.call(current, round.id)
              ? current[round.id]
              : "",
          ])));
        }
      } catch (requestError) {
        if (!stopped) setError(requestError.message);
      } finally {
        refreshing = false;
        if (!stopped && !silent) setLoading(false);
      }
    };

    void refresh();
    api.getWallet(session.token)
      .then((latestWallet) => {
        if (!stopped) setWallet(latestWallet);
      })
      .catch((requestError) => {
        if (!stopped) setError(requestError.message);
      });
    const paymentParams = new URLSearchParams(window.location.search);
    const paymentReference = paymentParams.get("reference");
    if (paymentParams.get("payment") === "wallet" && paymentReference) {
      window.history.replaceState({}, "", `${window.location.pathname}#predictions`);
      setMessage("Confirming your Paystack payment...");
      api.verifyWalletDeposit(session.token, paymentReference)
        .then(async (result) => {
          if (stopped) return;
          setMessage(result.status === "success"
            ? `Wallet funded with ${formatNaira(result.amount_kobo)}.`
            : `Payment status: ${result.status}.`);
          await refresh(true);
          const latestWallet = await api.getWallet(session.token);
          if (!stopped) setWallet(latestWallet);
        })
        .catch((requestError) => {
          if (!stopped) setError(requestError.message);
        });
    }
    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") {
        setClock(Date.now());
        void refresh(true);
      }
    };
    const refreshTimer = window.setInterval(() => {
      if (document.visibilityState === "visible") void refresh(true);
    }, 5000);
    const clockTimer = window.setInterval(() => {
      if (document.visibilityState === "visible") setClock(Date.now());
    }, 1000);
    document.addEventListener("visibilitychange", refreshWhenVisible);
    return () => {
      stopped = true;
      window.clearInterval(refreshTimer);
      window.clearInterval(clockTimer);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
    };
  }, [session?.token]);

  async function submitAccumulator() {
    if (!selectedPredictions.length) {
      setError("Choose at least one outcome before placing your prediction.");
      return;
    }
    if (
      !validAccumulatorStake
      || accumulatorStakeKobo > (data?.available_kobo ?? 0)
    ) {
      setError("Enter a stake of at least NGN 1.00 within your available balance.");
      return;
    }
    if (accumulatorPayoutExceeded) {
      setError("The potential return exceeds the NGN 20,000,000 payout limit. Reduce the stake or remove selections.");
      return;
    }
    setSaving(true);
    setError("");
    setMessage("");
    try {
      if (!accumulatorRequestKeyRef.current) {
        accumulatorRequestKeyRef.current = createRequestKey();
      }
      const result = await api.placeVirtualAccumulator(session.token, {
        stake_kobo: accumulatorStakeKobo,
        request_key: accumulatorRequestKeyRef.current,
        selections: selectedPredictions.map(({ round, outcomeKey }) => ({
          round_id: round.id,
          outcome_key: outcomeKey,
        })),
      });
      accumulatorRequestKeyRef.current = "";
      setMessage(
        `Prediction submitted. ${formatNaira(result.stake_kobo)} deducted. `
        + `Combined odds ${(result.combined_odds_milli / 1000).toFixed(3)}; `
        + `potential return ${formatNaira(result.potential_payout_kobo)}.`,
      );
      setOutcomes((current) => {
        const remaining = { ...current };
        selectedPredictions.forEach(({ round }) => {
          delete remaining[round.id];
        });
        return remaining;
      });
      setAccumulatorStake("10");
      const [latest, latestWallet] = await Promise.all([
        api.getVirtualGames(session.token),
        api.getWallet(session.token),
      ]);
      setData(latest);
      setWallet(latestWallet);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setSaving(false);
    }
  }

  async function submitFunding(event) {
    event.preventDefault();
    const amountKobo = nairaToKobo(funding.amount);
    if (!Number.isInteger(amountKobo) || amountKobo < 10000 || amountKobo > 50_000_000) {
      setError("Enter an amount between NGN 100.00 and NGN 500,000.00.");
      return;
    }
    setFundingPending(true);
    setError("");
    setMessage("");
    try {
      const result = await api.initializeWalletDeposit(session.token, {
        amount_kobo: amountKobo,
        email: funding.email.trim(),
        request_key: createRequestKey(),
      });
      if (!result.authorization_url) {
        throw new Error("Paystack did not provide a checkout link. Please try again.");
      }
      window.location.assign(result.authorization_url);
    } catch (requestError) {
      setError(requestError.message);
      setFundingPending(false);
    }
  }

  async function openWithdrawalForm() {
    setError("");
    setWithdrawalOpen(true);
    if (banks.length) return;
    try {
      const availableBanks = await api.getPaystackBanks(session.token);
      setBanks(availableBanks);
    } catch (requestError) {
      setError(requestError.message);
    }
  }

  async function submitWithdrawal(event) {
    event.preventDefault();
    const amountKobo = nairaToKobo(withdrawal.amount);
    if (!Number.isInteger(amountKobo) || amountKobo < 10000) {
      setError("The minimum withdrawal is NGN 100.00.");
      return;
    }
    if (amountKobo > (wallet?.available_kobo ?? 0)) {
      setError("Your available NGN balance is too low for that withdrawal.");
      return;
    }
    setWithdrawing(true);
    setError("");
    setMessage("");
    try {
      const result = await api.requestWalletWithdrawal(session.token, {
        amount_kobo: amountKobo,
        account_name: withdrawal.account_name.trim(),
        account_number: withdrawal.account_number,
        bank_code: withdrawal.bank_code,
        request_key: createRequestKey(),
      });
      setMessage(`Withdrawal ${result.status}: ${formatNaira(result.amount_kobo)}.`);
      setWithdrawalOpen(false);
      setWithdrawal({ amount: "", account_name: "", account_number: "", bank_code: "" });
      const [latest, latestWallet] = await Promise.all([
        api.getVirtualGames(session.token),
        api.getWallet(session.token),
      ]);
      setData(latest);
      setWallet(latestWallet);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setWithdrawing(false);
    }
  }

  const gameNames = Object.fromEntries(games.map((game) => [game.id, game.name]));
  const virtualCatalogue = catalogue;
  const rounds = data?.active_rounds
    || (data?.active_round ? [data.active_round] : []);
  const groupedRounds = rounds.reduce((grouped, round) => {
    if (!grouped[round.game_id]) grouped[round.game_id] = [];
    grouped[round.game_id].push(round);
    return grouped;
  }, {});
  const roundGroups = Object.entries(groupedRounds).sort(([firstGame], [secondGame]) => (
    (gameNames[firstGame] || firstGame).localeCompare(gameNames[secondGame] || secondGame)
  ));
  const activeRoundGroup = roundGroups.find(([gameId]) => (
    gameId === selectedPredictionGame
  )) || roundGroups[0] || null;
  useEffect(() => {
    const closedRoundIds = new Set(
      rounds
        .filter((round) => clock >= new Date(round.closes_at).getTime())
        .map((round) => round.id),
    );
    if (!closedRoundIds.size) return;
    setOutcomes((current) => {
      let changed = false;
      const next = { ...current };
      closedRoundIds.forEach((roundId) => {
        if (Object.prototype.hasOwnProperty.call(next, roundId)) {
          delete next[roundId];
          changed = true;
        }
      });
      return changed ? next : current;
    });
  }, [clock, data]);
  const selectedPredictions = rounds.flatMap((round) => {
    const outcomeKey = outcomes[round.id];
    const option = round.options.find((item) => item.key === outcomeKey);
    const oddsMilli = Number(option?.historical_odds_milli || 0);
    const roundIsOpen = clock < new Date(round.closes_at).getTime();
    return outcomeKey && roundIsOpen && Number.isInteger(oddsMilli) && oddsMilli > 0
      ? [{ round, option, outcomeKey, oddsMilli }]
      : [];
  });
  const oddsNumerator = selectedPredictions.reduce(
    (product, selection) => product * BigInt(selection.oddsMilli),
    1n,
  );
  const oddsDenominator = 1000n ** BigInt(selectedPredictions.length);
  const combinedOddsMilli = selectedPredictions.length
    ? (oddsNumerator * 1000n + oddsDenominator / 2n) / oddsDenominator
    : 0n;
  const accumulatorStakeKobo = nairaToKobo(accumulatorStake);
  const validAccumulatorStake = Number.isInteger(accumulatorStakeKobo)
    && accumulatorStakeKobo >= 100
    && accumulatorStakeKobo <= 50_000_000;
  const potentialPayoutKobo = validAccumulatorStake
    ? BigInt(accumulatorStakeKobo) * combinedOddsMilli / 1000n
    : 0n;
  const accumulatorPayoutExceeded = potentialPayoutKobo > 2_000_000_000n;
  const centralTimer = rounds
    .map((round) => {
      const closesAt = new Date(round.closes_at).getTime();
      const simulationEndsAt = new Date(round.simulation_ends_at).getTime();
      const isSimulating = clock >= closesAt;
      return {
        deadline: isSimulating ? simulationEndsAt : closesAt,
        isSimulating,
      };
    })
    .filter((timer) => Number.isFinite(timer.deadline) && timer.deadline > clock)
    .sort((first, second) => first.deadline - second.deadline)[0] || null;
  const centralTimerSeconds = centralTimer
    ? Math.max(0, Math.ceil((centralTimer.deadline - clock) / 1000))
    : 0;

  function movePredictionTab(event, currentIndex) {
    let nextIndex;
    if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % roundGroups.length;
    else if (event.key === "ArrowLeft") {
      nextIndex = (currentIndex - 1 + roundGroups.length) % roundGroups.length;
    } else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = roundGroups.length - 1;
    else return;

    event.preventDefault();
    const [nextGameId] = roundGroups[nextIndex];
    setSelectedPredictionGame(nextGameId);
    document.getElementById(`prediction-game-tab-${nextGameId}`)?.focus();
  }

  function renderRoundRow(round, rowIndex) {
    const outcomeKey = outcomes[round.id] || "";
    const closesAt = new Date(round.closes_at).getTime();
    const isSimulating = clock >= closesAt;

    return (
      <tr key={round.id}>
        <th scope="row">
          <strong>{rowIndex + 1}</strong>
        </th>
        <td>
          <fieldset className="prediction-table-outcomes" disabled={isSimulating}>
            <legend className="sr-only">Predict the result for set {round.slot_number}</legend>
            {round.options.map((option) => (
              <label
                className={`prediction-table-outcome${outcomeKey === option.key ? " selected" : ""}`}
                key={option.key}
              >
                <input
                  type="radio"
                  name={`virtual-round-${round.id}`}
                  value={option.key}
                  checked={outcomeKey === option.key}
                  disabled={isSimulating || !(option.historical_odds_milli > 0)}
                  onChange={() => {
                    accumulatorRequestKeyRef.current = "";
                    setOutcomes((current) => ({
                      ...current,
                      [round.id]: option.key,
                    }));
                  }}
                />
                <span>{option.label}</span>
                <small>
                  {option.historical_odds_milli > 0
                    ? `${(option.historical_odds_milli / 1000).toFixed(2)} odds`
                    : "Odds unavailable"}
                </small>
              </label>
            ))}
          </fieldset>
        </td>
      </tr>
    );
  }

  return (
    <section className="predictions-section" id="predictions">
      <div className="section-heading">
        <div>
          <p className="eyebrow">VIRTUAL GAME ROUNDS</p>
          <h2>Predict a past match</h2>
        </div>
        <p className="section-note">Completed AusPlay matches, replayed as a timed simulation.</p>
        {isFocused && (
          <ActionButton className="link" onClick={onCloseFocus}>
            Back to AusPlay
          </ActionButton>
        )}
      </div>
      {!session ? (
        <>
          <div className="card prediction-empty">
            <p>Browse the virtual game catalogue below. Sign in to view a round, place predictions, and fund your wallet.</p>
            <ActionButton className="btn" onClick={onLogin}>Log in or sign up</ActionButton>
          </div>
          {error && <p className="error prediction-feedback" role="alert">{error}</p>}
          {catalogueLoading && !virtualCatalogue.length && (
            <p className="login-prompt" role="status">Loading virtual game catalogue...</p>
          )}
          {virtualCatalogue.length > 0 && <div className="virtual-game-catalogue">
            {virtualCatalogue.map((game) => (
              <article className="card virtual-game-tile" key={game.game_id}>
                <img
                  src={GAME_ARTWORK[game.game_id]}
                  alt=""
                  loading="lazy"
                  decoding="async"
                />
                <div>
                  <h3>{game.name}</h3>
                  <span className={game.demo_only ? "generated-label" : "historical-label"}>
                    {game.demo_only ? "Generated rounds available" : "Historical rounds available"}
                  </span>
                  <p>{game.completed_matches} completed AusPlay matches recorded</p>
                  <small>
                    {game.demo_only
                      ? "Generated outcomes use equal-probability odds."
                      : `Eligible player counts: ${game.eligible_player_counts.join(", ")}.`}
                  </small>
                </div>
              </article>
            ))}
          </div>}
          {!catalogueLoading && !error && !virtualCatalogue.length && (
            <p className="empty-state">There are no virtual games in the catalogue yet.</p>
          )}
        </>
      ) : (
        <>
          <div className="prediction-summary">
            <div className="prediction-points">
              <span>Balance</span>
              <strong>{formatNaira(wallet?.available_kobo)}</strong>
            </div>
            <ActionButton className="btn" onClick={() => setFundingOpen((open) => !open)}>
              Fund wallet
            </ActionButton>
            <ActionButton className="btn" onClick={openWithdrawalForm}>
              Withdraw to bank
            </ActionButton>
            <ActionButton
              className="link"
              onClick={async () => {
                try {
                  const [latest, latestWallet] = await Promise.all([
                    api.getVirtualGames(session.token),
                    api.getWallet(session.token),
                  ]);
                  setData(latest);
                  setWallet(latestWallet);
                } catch (requestError) {
                  setError(requestError.message);
                }
              }}
              disabled={loading}
            >
              Refresh
            </ActionButton>
          </div>
          {fundingOpen && (
            <form className="card wallet-funding-form" onSubmit={submitFunding}>
              <h3>Fund your AusPlay wallet</h3>
              <p>Pay securely with Paystack. Your wallet is credited after Paystack confirms payment.</p>
              <label>
                Amount (NGN)
                <input
                  type="number"
                  min="100"
                  max="500000"
                  step="0.01"
                  required
                  value={funding.amount}
                  onChange={(event) => setFunding({ ...funding, amount: event.target.value })}
                />
              </label>
              <label>
                Email for Paystack receipt
                <input
                  type="email"
                  autoComplete="email"
                  maxLength="254"
                  required
                  value={funding.email}
                  onChange={(event) => setFunding({ ...funding, email: event.target.value })}
                />
              </label>
              <div className="queue-actions">
                <ActionButton className="btn" type="submit" loading={fundingPending}>
                  Continue to Paystack
                </ActionButton>
                <ActionButton className="link" onClick={() => setFundingOpen(false)}>
                  Cancel
                </ActionButton>
              </div>
            </form>
          )}
          {withdrawalOpen && (
            <form className="card wallet-withdrawal-form" onSubmit={submitWithdrawal}>
              <h3>Withdraw to a Nigerian bank</h3>
              <p>Paystack processes the transfer. Your balance is reserved while it is pending.</p>
              <label>
                Amount (NGN)
                <input
                  type="number"
                  min="100"
                  step="0.01"
                  max={(wallet?.available_kobo ?? 0) / 100}
                  required
                  value={withdrawal.amount}
                  onChange={(event) => setWithdrawal({ ...withdrawal, amount: event.target.value })}
                />
              </label>
              <label>
                Account holder name
                <input
                  autoComplete="name"
                  maxLength="120"
                  required
                  value={withdrawal.account_name}
                  onChange={(event) => setWithdrawal({ ...withdrawal, account_name: event.target.value })}
                />
              </label>
              <label>
                Account number
                <input
                  inputMode="numeric"
                  pattern="[0-9]{10}"
                  maxLength="10"
                  required
                  value={withdrawal.account_number}
                  onChange={(event) => setWithdrawal({ ...withdrawal, account_number: event.target.value })}
                />
              </label>
              <label>
                Bank
                <select
                  required
                  value={withdrawal.bank_code}
                  onChange={(event) => setWithdrawal({ ...withdrawal, bank_code: event.target.value })}
                >
                  <option value="">Select a bank</option>
                  {banks.map((bank) => (
                    <option key={bank.code} value={bank.code}>{bank.name}</option>
                  ))}
                </select>
              </label>
              <div className="queue-actions">
                <ActionButton className="btn" type="submit" loading={withdrawing}>
                  Request withdrawal
                </ActionButton>
                <ActionButton className="link" onClick={() => setWithdrawalOpen(false)}>
                  Cancel
                </ActionButton>
              </div>
            </form>
          )}
          {predictionView === "board" && wallet?.withdrawals?.length > 0 && (
            <div className="prediction-history">
              <h3>Recent withdrawals</h3>
              <div className="prediction-history-list">
                {wallet.withdrawals.map((item) => (
                  <article className="prediction-history-item" key={item.id}>
                    <div>
                      <strong>{formatNaira(item.amount_kobo)} · {item.status}</strong>
                      <span>{item.reference}</span>
                      {item.status_detail && <span>{item.status_detail}</span>}
                    </div>
                    <span>{new Date(item.created_at).toLocaleString()}</span>
                  </article>
                ))}
              </div>
            </div>
          )}
          {predictionView === "board" && wallet?.deposits?.length > 0 && (
            <div className="prediction-history">
              <h3>Recent wallet funding</h3>
              <div className="prediction-history-list">
                {wallet.deposits.map((deposit) => (
                  <article className="prediction-history-item" key={deposit.reference}>
                    <div>
                      <strong>{formatNaira(deposit.amount_kobo)} · {deposit.status}</strong>
                      <span>{deposit.reference}</span>
                      {deposit.status_detail && <span>{deposit.status_detail}</span>}
                    </div>
                    <span>{new Date(deposit.created_at).toLocaleString()}</span>
                  </article>
                ))}
              </div>
            </div>
          )}
          <div className="prediction-view-switch" role="group" aria-label="Prediction pages">
            <button
              type="button"
              className={predictionView === "board" ? "selected" : ""}
              aria-pressed={predictionView === "board"}
              onClick={() => setPredictionView("board")}
            >
              Prediction board
            </button>
            <button
              type="button"
              className={predictionView === "history" ? "selected" : ""}
              aria-pressed={predictionView === "history"}
              onClick={() => setPredictionView("history")}
            >
              Prediction history
            </button>
          </div>
          {error && <p className="error prediction-feedback" role="alert">{error}</p>}
          {message && <p className="success prediction-feedback" role="status">{message}</p>}
          {predictionView === "board" ? (
            loading && !data ? (
              <p className="login-prompt" role="status">Loading virtual game...</p>
            ) : roundGroups.length ? (
              <div className="virtual-game-selector">
                <div
                  className="prediction-game-tabs"
                  role="tablist"
                  aria-label="Select a game prediction table"
                >
                  {roundGroups.map(([gameId, gameRounds], index) => {
                    const isSelected = gameId === activeRoundGroup[0];
                    return (
                      <button
                        type="button"
                        role="tab"
                        id={`prediction-game-tab-${gameId}`}
                        aria-controls="prediction-game-panel"
                        aria-selected={isSelected}
                        tabIndex={isSelected ? 0 : -1}
                        className={`prediction-game-tab${isSelected ? " selected" : ""}`}
                        onClick={() => setSelectedPredictionGame(gameId)}
                        onKeyDown={(event) => movePredictionTab(event, index)}
                        key={gameId}
                      >
                        <span>{gameNames[gameId] || gameId}</span>
                        <small>{gameRounds.length}</small>
                      </button>
                    );
                  })}
                </div>
                <div
                  className="virtual-game-tab-panel"
                  id="prediction-game-panel"
                  role="tabpanel"
                  aria-labelledby={`prediction-game-tab-${activeRoundGroup[0]}`}
                  tabIndex={0}
                >
                  <section className="card virtual-game-table-card">
                    <div className="virtual-game-table-heading">
                      <div>
                        <p className="eyebrow">PREDICTION BOARD</p>
                        <h3>{gameNames[activeRoundGroup[0]] || activeRoundGroup[0]}</h3>
                      </div>
                      <div className="prediction-board-timer" role="timer">
                        <strong>
                          {centralTimer
                            ? centralTimer.isSimulating ? "Result reveal in" : "Next lock in"
                            : "Waiting for next round"}
                        </strong>
                        {centralTimer && (
                          <span>
                            {String(Math.floor(centralTimerSeconds / 60)).padStart(2, "0")}
                            :
                            {String(centralTimerSeconds % 60).padStart(2, "0")}
                          </span>
                        )}
                      </div>
                      <strong>{activeRoundGroup[1].length} sets</strong>
                    </div>
                    <div className="virtual-game-table-scroll">
                      <table className="virtual-game-table">
                        <thead>
                          <tr>
                            <th scope="col">S/No</th>
                            <th scope="col">Choose an outcome · odds</th>
                          </tr>
                        </thead>
                        <tbody>{activeRoundGroup[1].map(renderRoundRow)}</tbody>
                      </table>
                    </div>
                  </section>
                </div>
                <section className="card prediction-slip" aria-labelledby="prediction-slip-heading">
                  <div className="prediction-slip-heading">
                    <div>
                      <p className="eyebrow">ACCUMULATOR</p>
                      <h3 id="prediction-slip-heading">
                        {selectedPredictions.length} selected
                      </h3>
                    </div>
                    <div className="prediction-slip-totals">
                      <span>Combined odds</span>
                      <strong>
                        {selectedPredictions.length
                          ? `${combinedOddsMilli / 1000n}.${String(combinedOddsMilli % 1000n).padStart(3, "0")}`
                          : "—"}
                      </strong>
                      <span>Potential return</span>
                      <strong>
                        {accumulatorPayoutExceeded
                          ? "Above payout limit"
                          : formatNaira(Number(potentialPayoutKobo))}
                      </strong>
                    </div>
                  </div>
                  {selectedPredictions.length > 0 ? (
                    <ul className="prediction-slip-selections">
                      {selectedPredictions.map(({ round, option, oddsMilli }) => (
                        <li key={round.id}>
                          <span>
                            {gameNames[round.game_id] || round.game_id}
                            {" · Set "}{round.slot_number}
                            {" · "}{option.label}
                          </span>
                          <strong>{(oddsMilli / 1000).toFixed(2)}</strong>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p>Select an outcome from each round you want to include.</p>
                  )}
                  <div className="prediction-slip-submit">
                    <label>
                      Stake (NGN)
                      <input
                        type="number"
                        min="1"
                        max={Math.min(500_000, (data?.available_kobo ?? 0) / 100)}
                        step="0.01"
                        required
                        value={accumulatorStake}
                        onChange={(event) => {
                          accumulatorRequestKeyRef.current = "";
                          setAccumulatorStake(event.target.value);
                        }}
                      />
                    </label>
                    <ActionButton
                      className="btn"
                      onClick={submitAccumulator}
                      disabled={
                        saving
                        || !selectedPredictions.length
                        || !validAccumulatorStake
                        || accumulatorStakeKobo > (data?.available_kobo ?? 0)
                        || accumulatorPayoutExceeded
                      }
                      loading={saving}
                    >
                      Predict
                    </ActionButton>
                  </div>
                  <small>
                    Your stake is deducted once. All selected outcomes must be correct to receive
                    the potential return.
                  </small>
                </section>
              </div>
            ) : data && !error ? (
              <p className="empty-state">
                No prediction sets are available right now. Refresh in a moment.
              </p>
            ) : null
          ) : (
            <section className="card prediction-history-page">
              <div className="prediction-history-page-heading">
                <div>
                  <p className="eyebrow">PREDICTION HISTORY</p>
                  <h3>Your predictions &amp; results</h3>
                </div>
              </div>
              <div className="prediction-history-section">
                <h4>Your prediction sets</h4>
                {data?.recent_accumulators?.length > 0 ? (
                  <div className="prediction-history-list">
                    {data.recent_accumulators.map((accumulator) => (
                      <details className="prediction-history-accumulator" key={accumulator.id}>
                        <summary>
                          <span className="prediction-history-accumulator-title">
                            <strong>Prediction set · {new Date(accumulator.created_at).toLocaleString()}</strong>
                            <span>
                              {accumulator.selections.length} games
                              {" · Stake "}{formatNaira(accumulator.stake_kobo)}
                              {" · Odds "}{(accumulator.combined_odds_milli / 1000).toFixed(3)}
                            </span>
                          </span>
                          <span className={`prediction-result ${accumulator.status}`}>
                            <strong>
                              {accumulator.status === "pending"
                                ? "Pending"
                                : accumulator.status === "won" ? "Won" : "Lost"}
                            </strong>
                          </span>
                        </summary>
                        <div className="prediction-history-accumulator-details">
                          <ul className="prediction-history-selections">
                            {accumulator.selections.map((selection) => {
                              const hasResult = selection.result !== null;
                              const correct = hasResult && selection.outcome === selection.result;
                              return (
                                <li key={`${accumulator.id}-${selection.game_id}-${selection.slot_number}`}>
                                  <span
                                    className={`prediction-history-mark ${
                                      hasResult ? correct ? "correct" : "failed" : "pending"
                                    }`}
                                    aria-label={
                                      hasResult ? correct ? "Correct pick" : "Incorrect pick" : "Result pending"
                                    }
                                  >
                                    {hasResult ? correct ? "✓" : "✕" : "·"}
                                  </span>
                                  <span className="prediction-history-selection-copy">
                                    <strong>{selection.game_name} · Set {selection.slot_number}</strong>
                                    <span>Your pick: {selection.outcome}</span>
                                    <span>
                                      {selection.result
                                        ? `Result: ${selection.result}`
                                        : "Result: Awaiting reveal"}
                                    </span>
                                  </span>
                                  <strong className="prediction-history-selection-odds">
                                    {(selection.odds_milli / 1000).toFixed(2)}
                                  </strong>
                                </li>
                              );
                            })}
                          </ul>
                          <div className="prediction-history-accumulator-total">
                            <span>
                              {accumulator.payout_kobo === null
                                ? `Potential return ${formatNaira(accumulator.potential_payout_kobo)}`
                                : `Payout ${formatNaira(accumulator.payout_kobo)}`}
                            </span>
                            <span>{new Date(accumulator.created_at).toLocaleString()}</span>
                          </div>
                        </div>
                      </details>
                    ))}
                  </div>
                ) : <p>No predictions have been placed yet.</p>}
              </div>
              {data?.recent_bets?.length > 0 && (
                <div className="prediction-history-section">
                  <h4>Earlier single predictions</h4>
                  <div className="prediction-history-list">
                    {data.recent_bets.map((bet) => (
                      <article className="prediction-history-item" key={bet.round_id}>
                        <div>
                          <strong>
                            {gameNames[bet.game_id] || bet.game_id}
                            {bet.is_demo ? " · Generated round" : " · Historical prediction"}
                          </strong>
                          <span>Your pick: {bet.outcome}</span>
                          {bet.result && <span>Result: {bet.result}</span>}
                        </div>
                        <div className={`prediction-result ${bet.status}`}>
                          {bet.result && (
                            <span
                              className={`prediction-history-mark ${
                                bet.outcome === bet.result ? "correct" : "failed"
                              }`}
                              aria-label={bet.outcome === bet.result ? "Correct pick" : "Incorrect pick"}
                            >
                              {bet.outcome === bet.result ? "✓" : "✕"}
                            </span>
                          )}
                          <span>
                            {bet.status === "pending"
                              ? "Awaiting reveal"
                              : bet.status === "won" || bet.status === "demo_correct"
                                ? "Won"
                                : bet.status === "refunded" ? "Refunded" : "Not won"}
                          </span>
                          <strong>
                            {bet.is_demo
                              ? "No previous stake"
                              : bet.payout_kobo === null
                                ? formatNaira(bet.stake_kobo)
                                : formatNaira(bet.payout_kobo)}
                          </strong>
                        </div>
                      </article>
                    ))}
                  </div>
                </div>
              )}
              <div className="prediction-history-section">
                <h4>Recently revealed results</h4>
                {data?.recent_rounds?.length > 0 ? (
                  <div className="prediction-history-list">
                    {data.recent_rounds.map((pastRound) => (
                      <article className="prediction-history-item" key={pastRound.id}>
                        <div>
                          <strong>
                            {pastRound.game_name}
                            {pastRound.is_demo ? " · Generated round" : " · Historical match"}
                          </strong>
                          <span>{pastRound.participant_count} outcomes · {pastRound.settled_at
                            ? new Date(pastRound.settled_at).toLocaleString()
                            : ""}</span>
                        </div>
                        <div className="prediction-result">
                          <span>Result</span>
                          <strong>{pastRound.result}</strong>
                        </div>
                      </article>
                    ))}
                  </div>
                ) : <p>No results have been revealed yet.</p>}
              </div>
            </section>
          )}
        </>
      )}
    </section>
  );
}

function orientBoard180(board, rotated) {
  return rotated ? [...board].reverse().map((row) => [...row].reverse()) : board;
}

function RotateBoardButton({ rotated, onClick, degrees = 180 }) {
  return (
    <ActionButton
      className="game-icon-button board-rotate-button"
      type="button"
      aria-label={`Rotate board ${degrees} degrees`}
      aria-pressed={rotated}
      title={`Rotate board ${degrees}°`}
      onClick={onClick}
    >
      <GameActionIcon action="rotate" />
    </ActionButton>
  );
}

function GameHelpButton({ gameId, gameName, rulebook }) {
  const [open, setOpen] = useState(false);
  const dialogRef = useRef(null);
  const titleId = `game-help-title-${gameId}`;

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    else if (!open && dialog.open) dialog.close();
  }, [open]);

  return (
    <>
      <ActionButton
        className="game-icon-button"
        type="button"
        aria-label={`How to play ${gameName}`}
        title="How to play"
        onClick={() => setOpen(true)}
      >
        <GameActionIcon action="help" />
      </ActionButton>
      <dialog
        className="game-help-dialog"
        ref={dialogRef}
        aria-labelledby={titleId}
        onCancel={(event) => {
          event.preventDefault();
          setOpen(false);
        }}
        onClose={() => setOpen(false)}
      >
        <h2 id={titleId}>{rulebook?.title || `${gameName} rules`}</h2>
        <p className="game-help-content">
          {rulebook?.content || "Game instructions are unavailable right now."}
        </p>
        <div className="game-help-actions">
          <ActionButton className="btn" type="button" onClick={() => setOpen(false)}>
            Close
          </ActionButton>
        </div>
      </dialog>
    </>
  );
}

function BoardPlayerLabel({
  name,
  username = name,
  side,
  isTurn,
  playerId,
  roomRound,
  gameActive = true,
  turnStartedAt,
}) {
  const isPresent = playerId == null || isRoomPlayerPresent(roomRound, playerId);
  const displayedName = isPresent ? name : "Open seat";
  return (
    <div className="board-player-label">
      <strong>
        <TurnIndicator
          playerName={displayedName}
          isTurn={isPresent && isTurn}
          gameActive={gameActive}
          turnStartedAt={turnStartedAt}
        />
        <PlayerProfileLink username={isPresent ? username : null}>
          {displayedName}
        </PlayerProfileLink>
      </strong>
      <span>{side}</span>
    </div>
  );
}

function ChessBoard({
  game,
  selectedSquare,
  onSquareClick,
  actionPending,
  pendingSquare,
  boardRotated: externalBoardRotated,
  onRotateBoard,
  rotateButtonInToolbar = false,
}) {
  const { state, legal_moves: legalMoves, viewer, players } = game;
  const [localBoardRotated, setLocalBoardRotated] = useState(false);
  const boardRotated = externalBoardRotated ?? localBoardRotated;
  const rotateBoard = onRotateBoard || (() => {
    setLocalBoardRotated((rotated) => !rotated);
  });
  const boardRows = orientBoard180(state.board, boardRotated);
  const topPlayerColor = boardRotated ? "white" : "black";
  const bottomPlayerColor = boardRotated ? "black" : "white";
  const activePlayerColor = state.turn_user_id === state.white_player_id ? "white" : "black";
  const topPlayerId = state[`${topPlayerColor}_player_id`];
  const bottomPlayerId = state[`${bottomPlayerColor}_player_id`];
  const activePlayer = players[activePlayerColor];
  const glyphs = {
    K: "♔", Q: "♕", R: "♖", B: "♗", N: "♘", P: "♙",
    k: "♚", q: "♛", r: "♜", b: "♝", n: "♞", p: "♟",
  };
  const targets = selectedSquare
    ? legalMoves.filter((move) => (
      move.from_x === selectedSquare.x && move.from_y === selectedSquare.y
    ))
    : [];
  const result = game.room_round?.replacement_pending
    ? "Waiting for a replacement player to join before play can continue."
    : state.status === "finished"
    ? state.winner_user_id
      ? `${players[state.winner_user_id === state.white_player_id ? "white" : "black"]} wins by checkmate.`
      : `Draw${state.result ? ` (${state.result})` : ""}.`
    : viewer.is_turn
      ? state.check ? "Your move. You are in check." : "Your move."
      : `Waiting for ${activePlayer}${state.check ? " — in check" : ""}.`;

  return (
    <div className="game-layout">
      <div className="board-with-players">
        {!rotateButtonInToolbar && (
          <div className="board-tools">
            <RotateBoardButton rotated={boardRotated} onClick={rotateBoard} />
          </div>
        )}
        <BoardPlayerLabel
          name={game.player_display_names?.[topPlayerColor] || players[topPlayerColor]}
          username={players[topPlayerColor]}
          side={topPlayerColor === "white" ? "White" : "Black"}
          isTurn={state.turn_user_id === topPlayerId}
          playerId={topPlayerId}
          roomRound={game.room_round}
          gameActive={state.status === "active"}
          turnStartedAt={game.turn_started_at}
        />
        <div className="chess-board" role="grid" aria-label="Chess board">
          {boardRows.flatMap((row, displayY) => row.map((piece, displayX) => {
            const x = boardRotated ? 7 - displayX : displayX;
            const y = boardRotated ? 7 - displayY : displayY;
            const isSelected = selectedSquare?.x === x && selectedSquare?.y === y;
            const isTarget = targets.some((move) => move.to_x === x && move.to_y === y);
            const shade = (x + y) % 2 === 1 ? "dark" : "light";
            return (
              <ActionButton
                className={`square ${shade}${isSelected ? " selected" : ""}${isTarget ? " target" : ""}`}
                key={`${x}-${y}`}
                role="gridcell"
                aria-label={`${piece === "." ? "Empty" : `${piece === piece.toUpperCase() ? "White" : "Black"} ${({
                  k: "king", q: "queen", r: "rook", b: "bishop", n: "knight", p: "pawn",
                })[piece.toLowerCase()]}`} ${"abcdefgh"[x]}${8 - y}`}
                onClick={() => onSquareClick(x, y)}
                loading={pendingSquare?.x === x && pendingSquare?.y === y}
                disabled={
                  actionPending
                  || !viewer.is_turn
                  || state.status !== "active"
                  || Boolean(game.room_round?.replacement_pending)
                }
              >
                {piece !== "." && (
                  <span className={`chess-piece ${piece === piece.toUpperCase() ? "white" : "black"}`}>
                    {glyphs[piece]}
                  </span>
                )}
              </ActionButton>
            );
          }))}
        </div>
        <BoardPlayerLabel
          name={game.player_display_names?.[bottomPlayerColor] || players[bottomPlayerColor]}
          username={players[bottomPlayerColor]}
          side={bottomPlayerColor === "white" ? "White" : "Black"}
          isTurn={state.turn_user_id === bottomPlayerId}
          playerId={bottomPlayerId}
          roomRound={game.room_round}
          gameActive={state.status === "active"}
          turnStartedAt={game.turn_started_at}
        />
      </div>
      <div className="game-info card">
        <p aria-live="polite">{result}</p>
        {state.moves.length > 0 && (
          <details className="chess-history">
            <summary>Move history ({state.moves.length})</summary>
            <ol>
              {Array.from({ length: Math.ceil(state.moves.length / 2) }, (_, index) => (
                <li key={index}>
                  {state.moves[index * 2]?.san}
                  {state.moves[index * 2 + 1] ? ` · ${state.moves[index * 2 + 1].san}` : ""}
                </li>
              ))}
            </ol>
          </details>
        )}
      </div>
    </div>
  );
}

function GolfScorecard({ game, onTakeShot, actionPending, TurnIndicator, PlayerProfileLink }) {
  return (
    <GolfGame
      game={game}
      onTakeShot={onTakeShot}
      actionPending={actionPending}
      TurnIndicator={TurnIndicator}
      PlayerProfileLink={PlayerProfileLink}
    />
  );
}

function PoloScorecard({ game, onSubmitScore, actionPending }) {
  const { state, players, viewer } = game;
  const [goals, setGoals] = useState(0);
  const teamOnTurn = state.teams.find((team) => team.user_id === state.turn_user_id);
  const winners = state.winner_user_ids.map((userId) => players[userId]);

  useEffect(() => {
    setGoals(0);
  }, [game.room_id, state.current_chukka, state.turn_user_id]);

  const status = state.status === "finished"
    ? winners.length > 1
      ? `Match tied between ${winners.join(" and ")}.`
      : `${winners[0]} wins the match.`
    : viewer.is_turn
      ? `Your turn to enter your team's goals for chukka ${state.current_chukka}.`
      : `Waiting for ${players[teamOnTurn?.user_id]} to enter their goals for chukka ${state.current_chukka}.`;

  return (
    <div className="golf-layout">
      <div className="card golf-scorecard-wrap">
        <h3>Polo scorecard</h3>
        <div className="golf-scorecard-scroll">
          <table className="golf-scorecard">
            <thead>
              <tr>
                <th scope="col">Team captain</th>
                {Array.from({ length: state.chukkas }, (_, index) => (
                  <th scope="col" key={index}>C{index + 1}</th>
                ))}
                <th scope="col">Total</th>
              </tr>
            </thead>
            <tbody>
              {state.teams.map((team, index) => {
                const recordedGoals = team.goals.filter((score) => score != null);
                const total = recordedGoals.reduce((sum, score) => sum + score, 0);
                const isOnTurn = team.user_id === state.turn_user_id && state.status === "active";
                return (
                  <tr className={isOnTurn ? "golf-player-on-turn" : ""} key={team.user_id}>
                    <th scope="row">
                      <TurnIndicator
                        playerName={players[team.user_id]}
                        isTurn={isOnTurn}
                        gameActive={state.status === "active"}
                        turnStartedAt={game.turn_started_at}
                      />
                      Team {index === 0 ? "A" : "B"} · <PlayerProfileLink username={players[team.user_id]} />
                      {team.user_id === viewer.user_id ? " (you)" : ""}
                    </th>
                    {team.goals.map((score, scoreIndex) => (
                      <td key={scoreIndex}>{score ?? "—"}</td>
                    ))}
                    <td>{recordedGoals.length ? total : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
      <div className="game-info card golf-controls">
        <strong aria-live="polite">{status}</strong>
        <p>
          {state.status === "active"
            ? `Chukka ${state.current_chukka} of ${state.chukkas}`
            : `${state.chukkas} chukkas completed`}
        </p>
        {viewer.is_turn && state.status === "active" && (
          <form onSubmit={(event) => {
            event.preventDefault();
            onSubmitScore(Number(goals));
          }}>
            <label>
              Goals scored by Team {state.turn_index === 0 ? "A" : "B"} this chukka
              <input
                type="number"
                min="0"
                max="20"
                step="1"
                value={goals}
                onChange={(event) => setGoals(event.target.value)}
                required
              />
            </label>
            <ActionButton
              className="btn"
              type="submit"
              loading={actionPending}
              disabled={actionPending || !Number.isInteger(Number(goals)) || Number(goals) < 0 || Number(goals) > 20}
            >
              {actionPending ? "Submitting..." : "Submit chukka score"}
            </ActionButton>
          </form>
        )}
      </div>
    </div>
  );
}

const WHOT_SUIT_NAMES = {
  circle: "Circle",
  triangle: "Triangle",
  cross: "Cross",
  square: "Square",
  star: "Star",
};

const WHOT_ACTION_LABELS = {
  2: "Pick two",
  5: "Pick three",
};
const WHOT_HAND_PAGE_SIZE = 12;

function actionLabelForWhotCard(number, rules) {
  if ((number === 2 && rules?.pick_2 === false)
    || (number === 5 && rules?.pick_5 === false)) {
    return "";
  }
  return WHOT_ACTION_LABELS[number] || "";
}

function WhotSuitSymbol({ suit, style }) {
  let shape;
  switch (suit) {
    case "circle":
      shape = <circle cx="24" cy="24" r="15" />;
      break;
    case "triangle":
      shape = <path d="M24 7 42 39H6L24 7Z" />;
      break;
    case "cross":
      shape = (
        <path
          d="M18 5h12v13h13v12H30v13H18V30H5V18h13V5Z"
          fill="currentColor"
          stroke="none"
        />
      );
      break;
    case "square":
      shape = <rect x="9" y="9" width="30" height="30" rx="2" />;
      break;
    case "star":
      shape = <path d="m24 5 5.7 12 13.2 1.6-9.7 9.1 2.6 13-11.8-6.5-11.8 6.5 2.6-13-9.7-9.1L18.3 17 24 5Z" />;
      break;
    default:
      return null;
  }

  return (
    <svg
      className={`whot-suit-symbol whot-suit-${suit}`}
      viewBox="0 0 48 48"
      aria-hidden="true"
      style={style}
    >
      {shape}
    </svg>
  );
}

function WhotCardFace({ number, suit, rules }) {
  const actionLabel = actionLabelForWhotCard(number, rules);
  const caption = number === 20
    ? "Whot"
    : number === 1 || number === 8 || number === 14
      ? ""
      : actionLabel || WHOT_SUIT_NAMES[suit];
  return (
    <>
      <span className="whot-card-corner whot-card-corner-top">
        <b>{number}</b>
        {suit && <WhotSuitSymbol suit={suit} />}
      </span>
      <span className="whot-card-art">
        {suit && <WhotSuitSymbol suit={suit} />}
        {caption && <strong className="whot-card-caption">{caption}</strong>}
      </span>
      <span className="whot-card-corner whot-card-corner-bottom">
        <b>{number}</b>
        {suit && <WhotSuitSymbol suit={suit} />}
      </span>
    </>
  );
}

function WhotBoard({ game, onPlay, onDraw, actionPending }) {
  const { state, legal_moves: legalMoves, viewer, players, can_draw: canDraw } = game;
  const [chosenSuit, setChosenSuit] = useState("");
  const [pendingWhotCardId, setPendingWhotCardId] = useState(null);
  const whotChoiceDialogRef = useRef(null);
  const [handPage, setHandPage] = useState(0);
  const viewerPlayer = state.players.find((player) => player.user_id === viewer.user_id);
  const viewerHand = viewerPlayer?.hand || [];
  const handPageCount = Math.ceil(viewerHand.length / WHOT_HAND_PAGE_SIZE);
  const visibleHandPage = Math.min(handPage, Math.max(0, handPageCount - 1));
  useEffect(() => {
    setHandPage((page) => Math.min(page, Math.max(0, handPageCount - 1)));
  }, [handPageCount]);
  useEffect(() => {
    const dialog = whotChoiceDialogRef.current;
    if (!dialog) return;
    if (pendingWhotCardId && !dialog.open) dialog.showModal();
    else if (!pendingWhotCardId && dialog.open) dialog.close();
  }, [pendingWhotCardId]);
  const activePlayerName = players[state.turn_user_id];
  const pendingDraw = state.pending_draw;
  let resultMessage = "";
  if (pendingDraw?.reason === "general_market") {
    resultMessage = `General market: draw 1 card (${pendingDraw.remaining} remaining).`;
  } else if (pendingDraw) {
    const penalty = pendingDraw.reason === "pick_2" ? "2" : "3";
    resultMessage = `Pick ${penalty}: draw all ${pendingDraw.remaining} cards at once.`;
  } else if (state.last_result === "general_market_pending") {
    resultMessage = "General market: opponents draw one card each.";
  } else if (state.last_result === "general_market_empty") {
    resultMessage = "General market: no cards were available.";
  } else if (state.last_result === "penalty_card_drawn") {
    resultMessage = "Penalty card drawn.";
  } else if (state.last_result === "penalty_draw_complete") {
    resultMessage = "Penalty draws complete.";
  } else if (state.last_result === "penalty_draw_unavailable") {
    resultMessage = "No cards were available for the penalty.";
  } else if (state.last_result === "held") {
    resultMessage = "Next player held.";
  } else if (state.last_result === "suspended") {
    resultMessage = "Next player skipped.";
  } else if (state.last_result === "drew_card") {
    resultMessage = "Card drawn.";
  }

  return (
    <div className="whot-layout">
      <div className="whot-main">
        <div className="whot-table card">
          <div className="whot-table-header">
            <div className="whot-status" aria-live="polite">
              <strong>
                {state.status === "finished"
                  ? `${players[state.winner_user_id]} won`
                  : viewer.is_turn
                    ? "Your turn"
                    : `Waiting for ${activePlayerName} to play`}
              </strong>
              <span className="whot-status-meta">
                <span
                  className="whot-current-suit"
                  role="img"
                  aria-label={`Current suit: ${WHOT_SUIT_NAMES[state.current_suit]}`}
                  title={WHOT_SUIT_NAMES[state.current_suit]}
                >
                  <WhotSuitSymbol suit={state.current_suit} />
                </span>
                <span>Deck {state.draw_pile_count}</span>
              </span>
            </div>
            <p className="whot-rules-summary">
              2: {state.rules?.pick_2 === false ? "no pick penalty" : "pick 2"}
              {" · "}
              5: {state.rules?.pick_5 === false ? "no pick penalty" : "pick 3"}
              {" · "}
              Whot 20: {state.rules?.include_whot_20 === false ? "off" : "on"}
            </p>
            <div className="whot-discard">
              <span
                className={`whot-card ${state.discard_top.suit || "whot-wild"}`}
                role="img"
                aria-label={`Top card: ${state.discard_top.suit
                  ? WHOT_SUIT_NAMES[state.discard_top.suit]
                  : "Whot"} ${state.discard_top.number}`}
              >
                <WhotCardFace
                  number={state.discard_top.number}
                  suit={state.discard_top.suit}
                  rules={state.rules}
                />
              </span>
            </div>
            <div className="whot-table-controls">
              {resultMessage && <p className="whot-result" role="status">{resultMessage}</p>}
              {canDraw && (
                <ActionButton
                  className="btn whot-draw-button"
                  aria-label={pendingDraw
                    ? pendingDraw.reason === "general_market"
                      ? "Draw general market card"
                      : `Draw all ${pendingDraw.remaining} penalty cards`
                    : "Draw a card"}
                  onClick={onDraw}
                  disabled={actionPending}
                >
                  {actionPending
                    ? "Drawing..."
                    : pendingDraw
                      ? pendingDraw.reason === "general_market"
                        ? "Draw"
                        : `Draw ${pendingDraw.remaining}`
                      : "Draw"}
                </ActionButton>
              )}
            </div>
          </div>
        </div>
        {viewerPlayer && (
          <div className="card whot-player whot-own-player">
            <strong>
              <TurnIndicator
                playerName={players[viewerPlayer.user_id]}
                isTurn={viewerPlayer.user_id === state.turn_user_id}
                gameActive={state.status === "active"}
                turnStartedAt={game.turn_started_at}
              />
              <span>{players[viewerPlayer.user_id]} (You) — Your cards</span>
            </strong>
            <div className="whot-hand-controls">
              {handPageCount > 1 && (
                <ActionButton
                  className="link whot-page-arrow"
                  onClick={() => setHandPage(Math.max(0, visibleHandPage - 1))}
                  disabled={visibleHandPage === 0}
                  aria-label="Show previous twelve cards"
                  title="Previous twelve cards"
                >
                  ←
                </ActionButton>
              )}
              <span>{viewerPlayer.card_count} cards</span>
              {handPageCount > 1 && (
                <ActionButton
                  className="link whot-page-arrow"
                  onClick={() => setHandPage(Math.min(handPageCount - 1, visibleHandPage + 1))}
                  disabled={visibleHandPage >= handPageCount - 1}
                  aria-label="Show next twelve cards"
                  title="Next twelve cards"
                >
                  →
                </ActionButton>
              )}
            </div>
            <div
              className={`whot-hand whot-hand-color-${state.discard_top.suit || "wild"}`}
              aria-label="Your hand"
            >
              {viewerHand
                .slice(
                  visibleHandPage * WHOT_HAND_PAGE_SIZE,
                  (visibleHandPage + 1) * WHOT_HAND_PAGE_SIZE,
                )
                .map((card) => {
                  const playable = viewer.is_turn && legalMoves.includes(card.id);
                  return (
                    <ActionButton
                      className={`whot-card ${card.suit || "whot-wild"}${playable ? " playable" : ""}`}
                      key={card.id}
                      disabled={!playable || actionPending}
                      onClick={() => {
                        if (card.number === 20) {
                          setChosenSuit("");
                          setPendingWhotCardId(card.id);
                          return;
                        }
                        onPlay(card.id);
                      }}
                      aria-label={`${card.suit ? WHOT_SUIT_NAMES[card.suit] : "Whot"} ${card.number}${card.number === 20 ? ", choose a suit for your opponent" : actionLabelForWhotCard(card.number, state.rules) ? `, ${actionLabelForWhotCard(card.number, state.rules)}` : ""}`}
                    >
                      <WhotCardFace
                        number={card.number}
                        suit={card.suit}
                        rules={state.rules}
                      />
                    </ActionButton>
                  );
                })}
            </div>
          </div>
        )}
      </div>
      <div className="whot-players" aria-label="Other players">
        {state.players.filter((player) => player.user_id !== viewer.user_id).map((player) => (
          <div className="card whot-player whot-opponent" key={player.user_id}>
            <strong>
              <TurnIndicator
                playerName={players[player.user_id]}
                isTurn={player.user_id === state.turn_user_id}
                gameActive={state.status === "active"}
                turnStartedAt={game.turn_started_at}
              />
              <PlayerProfileLink username={players[player.user_id]} />
            </strong>
            <span>{player.card_count} cards</span>
          </div>
        ))}
      </div>
      <dialog
        className="game-help-dialog"
        ref={whotChoiceDialogRef}
        aria-labelledby="whot-suit-dialog-title"
        onCancel={(event) => {
          event.preventDefault();
          setPendingWhotCardId(null);
        }}
        onClose={() => setPendingWhotCardId(null)}
      >
        <h2 id="whot-suit-dialog-title">Play WHOT 20</h2>
        <p className="game-help-content">Which suit do you need your opponent to play?</p>
        <div className="whot-suit-choices" role="group" aria-label="Choose a suit">
          {["circle", "triangle", "cross", "square", "star"].map((suit, index) => (
            <button
              className={`whot-suit-choice${chosenSuit === suit ? " selected" : ""}`}
              key={suit}
              type="button"
              aria-label={WHOT_SUIT_NAMES[suit]}
              aria-pressed={chosenSuit === suit}
              title={WHOT_SUIT_NAMES[suit]}
              autoFocus={index === 0}
              onClick={() => setChosenSuit(suit)}
            >
              <WhotSuitSymbol suit={suit} />
            </button>
          ))}
        </div>
        <div className="game-help-actions">
          <ActionButton
            className="btn-secondary"
            type="button"
            onClick={() => setPendingWhotCardId(null)}
            disabled={actionPending}
          >
            Cancel
          </ActionButton>
          <ActionButton
            className="btn"
            type="button"
            onClick={() => {
              if (!pendingWhotCardId || !chosenSuit) return;
              const cardId = pendingWhotCardId;
              setPendingWhotCardId(null);
              onPlay(cardId, chosenSuit);
            }}
            disabled={!pendingWhotCardId || !chosenSuit || actionPending}
          >
            Play WHOT 20
          </ActionButton>
        </div>
      </dialog>
    </div>
  );
}

function SoloDraughts({ token, username, displayName, rulebook, onClose, isGuest = false }) {
  const [savedSoloState] = useState(() => readSoloDraughtsState(username));
  const [game, setGame] = useState(() => savedSoloState?.game || createSoloDraughtsGame());
  const [turnStartedAt, setTurnStartedAt] = useState(
    () => savedSoloState?.turnStartedAt || Date.now(),
  );
  const lastTurn = useRef({ round: 0, turn: game.turn });
  const [selectedSquare, setSelectedSquare] = useState(
    () => savedSoloState?.selectedSquare || null,
  );
  const [boardRotated, setBoardRotated] = useState(
    () => savedSoloState?.boardRotated || false,
  );
  const [thinking, setThinking] = useState(false);
  const [level, setLevel] = useState(() => savedSoloState?.level || savedSoloState?.gameLevel || 1);
  const [gameLevel, setGameLevel] = useState(() => savedSoloState?.gameLevel || 1);
  const [difficulty, setDifficulty] = useState(() => savedSoloState?.difficulty || "medium");
  const [highestLevel, setHighestLevel] = useState(
    () => (isGuest ? savedSoloState?.highestLevel || 1 : 1),
  );
  const [progressLoaded, setProgressLoaded] = useState(false);
  const [progressLoading, setProgressLoading] = useState(true);
  const [progressSaving, setProgressSaving] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [saveError, setSaveError] = useState("");
  const [progressMessage, setProgressMessage] = useState("");
  const [showCongratulations, setShowCongratulations] = useState(false);
  const [confirmation, setConfirmation] = useState(null);
  const [pendingLevel, setPendingLevel] = useState(null);
  const [pendingDifficulty, setPendingDifficulty] = useState(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [saveAttempt, setSaveAttempt] = useState(0);
  const [round, setRound] = useState(0);
  const recordedRound = useRef(null);
  const legalMoves = legalSoloDraughtsMoves(game, "player");
  const captureMoves = legalMoves.filter((move) => move.capture_x != null);
  const hasMandatoryCapture = game.turn === "player"
    && game.status === "active"
    && captureMoves.length > 0;
  const captureSourceKeys = new Set(
    captureMoves.map((move) => `${move.from_x},${move.from_y}`),
  );
  const selectedCaptureSource = selectedSquare
    && captureSourceKeys.has(`${selectedSquare.x},${selectedSquare.y}`);
  const boardRows = orientBoard180(game.board, boardRotated);

  useEffect(() => {
    window.sessionStorage.setItem(soloDraughtsStateKey(username), JSON.stringify({
      game,
      turnStartedAt,
      selectedSquare,
      boardRotated,
      level,
      gameLevel,
      difficulty,
      highestLevel,
    }));
  }, [
    game,
    turnStartedAt,
    selectedSquare,
    boardRotated,
    level,
    gameLevel,
    difficulty,
    highestLevel,
    username,
  ]);

  useEffect(() => {
    if (lastTurn.current.round !== round || lastTurn.current.turn !== game.turn) {
      lastTurn.current = { round, turn: game.turn };
      setTurnStartedAt(Date.now());
    }
  }, [game.turn, round]);

  useEffect(() => {
    let stopped = false;
    if (isGuest) {
      const savedHighestLevel = savedSoloState?.highestLevel || 1;
      setHighestLevel(savedHighestLevel);
      setLevel(savedSoloState?.level || savedSoloState?.gameLevel || savedHighestLevel);
      setGameLevel(savedSoloState?.gameLevel || savedHighestLevel);
      setProgressLoaded(true);
      setProgressLoading(false);
      setLoadError("");
      return () => {
        stopped = true;
      };
    }
    setProgressLoading(true);
    setLoadError("");
    api.getSoloDraughtsProgress(token)
      .then(({ highest_level: savedLevel }) => {
        if (stopped) return;
        setHighestLevel(savedLevel);
        if (savedSoloState) {
          setLevel(savedSoloState.level || savedSoloState.gameLevel);
        } else {
          setLevel(savedLevel);
          setGameLevel(savedLevel);
        }
        setProgressLoaded(true);
      })
      .catch((err) => {
        if (!stopped) setLoadError(err.message);
      })
      .finally(() => {
        if (!stopped) setProgressLoading(false);
      });
    return () => {
      stopped = true;
    };
  }, [token, loadAttempt, isGuest]);

  useEffect(() => {
    if (
      !progressLoaded
      || game.turn !== "system"
      || game.status !== "active"
    ) {
      setThinking(false);
      return undefined;
    }

    setThinking(true);
    const timer = window.setTimeout(() => {
      setGame((current) => {
        const move = chooseComputerMove(current, gameLevel, difficulty);
        return move ? applySoloDraughtsMove(current, "system", move) : current;
      });
      setThinking(false);
    }, 450);
    return () => window.clearTimeout(timer);
  }, [game, gameLevel, difficulty, progressLoaded]);

  useEffect(() => {
    if (
      !progressLoaded
      || game.status !== "finished"
      || game.winner !== "player"
      || recordedRound.current === round
    ) {
      return undefined;
    }

    recordedRound.current = round;
    if (isGuest) {
      const unlockedLevel = Math.min(100, Math.max(highestLevel, gameLevel + 1));
      setHighestLevel(unlockedLevel);
      setProgressMessage(
        gameLevel === 100
          ? "You completed the final level!"
          : `Level ${gameLevel} completed.`,
      );
      setProgressSaving(false);
      setSaveError("");
      return undefined;
    }
    let stopped = false;
    setProgressSaving(true);
    setSaveError("");
    api.completeSoloDraughtsLevel(token, gameLevel)
      .then(({ highest_level: savedLevel }) => {
        if (stopped) return;
        setHighestLevel(savedLevel);
        if (gameLevel === 100) {
          setProgressMessage("You completed the final level!");
        } else {
          setProgressMessage(`Level ${gameLevel} completed.`);
        }
      })
      .catch((err) => {
        if (!stopped) setSaveError(err.message);
      })
      .finally(() => {
        if (!stopped) setProgressSaving(false);
      });
    return () => {
      stopped = true;
    };
  }, [
    game.status,
    game.winner,
    gameLevel,
    progressLoaded,
    round,
    saveAttempt,
    token,
    isGuest,
    highestLevel,
  ]);

  useEffect(() => {
    if (game.status === "finished" && game.winner === "player") {
      setShowCongratulations(true);
    }
  }, [game.status, game.winner]);

  function chooseSquare(x, y) {
    if (
      !progressLoaded
      || game.turn !== "player"
      || game.status !== "active"
      || thinking
    ) return;
    const move = selectedSquare && legalMoves.find(
      (candidate) =>
        candidate.from_x === selectedSquare.x
        && candidate.from_y === selectedSquare.y
        && candidate.to_x === x
        && candidate.to_y === y,
    );
    if (move) {
      setGame((current) => applySoloDraughtsMove(current, "player", move));
      setSelectedSquare(null);
      return;
    }

    if (legalMoves.some((candidate) => candidate.from_x === x && candidate.from_y === y)) {
      setSelectedSquare({ x, y });
    } else {
      setSelectedSquare(null);
    }
  }

  function startNewGame() {
    setShowCongratulations(false);
    setGame(createSoloDraughtsGame());
    setGameLevel(level);
    setSelectedSquare(null);
    setThinking(false);
    setProgressMessage("");
    setSaveError("");
    setRound((current) => current + 1);
  }

  function applyDifficultyChoice(selectedDifficulty) {
    setDifficulty(selectedDifficulty);
    setShowCongratulations(false);
    setGame(createSoloDraughtsGame());
    setGameLevel(level);
    setSelectedSquare(null);
    setThinking(false);
    setProgressMessage("");
    setSaveError("");
    setRound((current) => current + 1);
  }

  function applyLevelChoice(selectedLevel) {
    setShowCongratulations(false);
    setLevel(selectedLevel);
    setGameLevel(selectedLevel);
    setGame(createSoloDraughtsGame());
    setSelectedSquare(null);
    setThinking(false);
    setProgressMessage("");
    setSaveError("");
    setRound((current) => current + 1);
  }

  function chooseLevel(event) {
    const selectedLevel = Number(event.target.value);
    if (game.status === "active") {
      setPendingLevel(selectedLevel);
      setConfirmation("change-level");
      return;
    }
    applyLevelChoice(selectedLevel);
  }

  function chooseDifficulty(event) {
    const selectedDifficulty = event.target.value;
    if (selectedDifficulty === difficulty) return;
    if (game.status === "active") {
      setPendingDifficulty(selectedDifficulty);
      setConfirmation("change-difficulty");
      return;
    }
    setDifficulty(selectedDifficulty);
  }

  const statusMessage = game.status === "finished"
    ? game.winner === "player" ? `You beat level ${gameLevel}!` : `The system wins. Try level ${gameLevel} again.`
    : progressLoading ? "Loading your saved level progress..."
      : !progressLoaded ? "Your levels could not be loaded."
    : thinking ? "The system is thinking..."
      : game.turn === "player"
        ? "Your turn. Select a piece, then a highlighted destination."
        : "The system's turn.";
  const soloTurnStartedAt = new Date(turnStartedAt).toISOString();

  return (
    <section
      className="game-section solo-game-section"
      id="solo-practice"
      aria-label="Solo Draughts"
    >
      <div className="game-toolbar">
        <div className="solo-game-heading">
          <h2>{username} vs Computer</h2>
          <label className="solo-difficulty-picker">
            <span>Difficulty</span>
            <select
              aria-label="Computer difficulty"
              value={difficulty}
              onChange={chooseDifficulty}
              disabled={!progressLoaded || progressSaving}
            >
              {COMPUTER_DIFFICULTIES.map((option) => (
                <option key={option} value={option}>
                  {option[0].toUpperCase() + option.slice(1)}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="room-actions">
          <ActionButton
            className="game-icon-button"
            aria-label="Start a new game"
            title="New game"
            onClick={() => setConfirmation("new-game")}
            disabled={progressSaving}
          >
            <GameActionIcon action="new-game" />
          </ActionButton>
          <ActionButton
            className="game-icon-button quit-game-button"
            aria-label="Quit game"
            title="Quit game"
            onClick={() => setConfirmation("quit")}
          >
            <GameActionIcon action="quit" />
          </ActionButton>
          {progressLoaded && (
            <label className="solo-level-picker solo-draughts-level">
              <span>Level</span>
              <select
                aria-label="Select Draughts level"
                value={level}
                onChange={chooseLevel}
                disabled={progressSaving}
              >
                {Array.from({ length: highestLevel }, (_, index) => index + 1).map((unlocked) => (
                  <option key={unlocked} value={unlocked}>{unlocked}</option>
                ))}
              </select>
            </label>
          )}
          <RotateBoardButton
            rotated={boardRotated}
            onClick={() => setBoardRotated((rotated) => !rotated)}
          />
          <GameHelpButton gameId="draughts" gameName="Draughts" rulebook={rulebook} />
        </div>
      </div>
      <div className="solo-draughts-layout">
        <div className="board-with-players">
          <p className="sr-only" role="status" aria-live="polite">
            {statusMessage}
            {progressSaving ? " Saving your level progress." : ""}
            {progressMessage ? ` ${progressMessage}` : ""}
          </p>
          {loadError && (
            <div>
              <p className="error" role="alert">Could not load your levels: {loadError}</p>
              <ActionButton className="link" onClick={() => setLoadAttempt((attempt) => attempt + 1)}>
                Retry
              </ActionButton>
            </div>
          )}
          {saveError && (
            <div>
              <p className="error" role="alert">Could not save your level progress: {saveError}</p>
              <ActionButton
                className="link"
                onClick={() => {
                  recordedRound.current = null;
                  setSaveAttempt((attempt) => attempt + 1);
                }}
              >
                Retry saving
              </ActionButton>
            </div>
          )}
          <BoardPlayerLabel
            name={boardRotated ? displayName || username : "Computer"}
            username={boardRotated ? username : undefined}
            side={boardRotated ? "Red · You" : "Black"}
            isTurn={boardRotated ? game.turn === "player" : game.turn === "computer"}
            gameActive={game.status === "active"}
            turnStartedAt={soloTurnStartedAt}
          />
          {hasMandatoryCapture && (
            <p className="draughts-capture-hint" role="status">
              <strong>Capture required.</strong>{" "}
              {selectedCaptureSource
                ? "Choose a highlighted landing square."
                : game.forcedPiece
                  ? "Continue capturing with the highlighted piece."
                  : "Select a highlighted piece, then jump an opponent."}
            </p>
          )}
          <div className="draughts-board" aria-label="Solo Draughts board">
            {boardRows.flatMap((row, displayY) =>
              row.map((piece, displayX) => {
                const x = boardRotated ? 7 - displayX : displayX;
                const y = boardRotated ? 7 - displayY : displayY;
                const isSelected = selectedSquare?.x === x && selectedSquare?.y === y;
                const isTarget = selectedSquare && legalMoves.some(
                  (move) =>
                    move.from_x === selectedSquare.x
                    && move.from_y === selectedSquare.y
                    && move.to_x === x
                    && move.to_y === y,
                );
                const shade = (x + y) % 2 === 1 ? "dark" : "light";
                const owner = piece === "." ? "Empty" : piece.toLowerCase() === "r" ? "Your" : "System";
                const isCaptureSource = hasMandatoryCapture && captureSourceKeys.has(`${x},${y}`);
                return (
                  <ActionButton
                    className={`square ${shade}${isSelected ? " selected" : ""}${isTarget ? " target" : ""}${isCaptureSource ? " mandatory-capture-source" : ""}`}
                    key={`${x}-${y}`}
                    aria-label={`${owner} square ${x + 1}, ${y + 1}${isCaptureSource ? " — capture required" : ""}`}
                    onClick={() => chooseSquare(x, y)}
                    disabled={
                      !progressLoaded
                      || game.turn !== "player"
                      || game.status !== "active"
                      || thinking
                    }
                  >
                    {piece !== "." && (
                      <span className={`piece ${piece.toLowerCase() === "r" ? "red-piece" : "black-piece"}${piece === "R" || piece === "B" ? " king" : ""}`}>
                        {piece === "R" || piece === "B" ? "K" : ""}
                      </span>
                    )}
                  </ActionButton>
                );
              })
            )}
          </div>
          <BoardPlayerLabel
            name={boardRotated ? "Computer" : displayName || username}
            username={boardRotated ? undefined : username}
            side={boardRotated ? "Black" : "Red · You"}
            isTurn={boardRotated ? game.turn === "computer" : game.turn === "player"}
            gameActive={game.status === "active"}
            turnStartedAt={soloTurnStartedAt}
          />
        </div>
      </div>
      {showCongratulations && (
        <CongratulationsDialog
          gameName="Draughts"
          level={gameLevel}
          nextLevel={gameLevel + 1}
          isFinalLevel={gameLevel >= 100}
          saving={
            progressSaving
            || !progressLoaded
            || (recordedRound.current !== round && !saveError)
          }
          busyLabel="Saving your level progress..."
          errorMessage={saveError}
          errorPrefix="Your win could not be saved: "
          retryLabel="Retry saving"
          onRetry={() => {
            recordedRound.current = null;
            setSaveAttempt((attempt) => attempt + 1);
          }}
          onContinue={() => {
            if (gameLevel >= 100) {
              startNewGame();
            } else {
              applyLevelChoice(gameLevel + 1);
            }
          }}
          onClose={() => setShowCongratulations(false)}
        />
      )}
      {confirmation && (
        <ConfirmDialog
          title={confirmation === "quit"
            ? "Quit this game?"
            : confirmation === "change-level"
              ? "Change level?"
              : confirmation === "change-difficulty"
                ? "Change difficulty?"
              : "Start a new game?"}
          message={confirmation === "quit"
            ? "Your current solo round will end; only your unlocked level progress is saved."
            : confirmation === "change-level"
              ? "Changing level will end this round and start a fresh board at the selected level. Your unlocked progress will remain saved."
              : confirmation === "change-difficulty"
                ? "Changing difficulty will end this round and start a fresh board at the current level."
              : "This will end the current round and deal a fresh board at the selected level. Your unlocked progress will remain saved."}
          confirmLabel={confirmation === "quit"
            ? "Quit game"
            : confirmation === "change-level"
              ? "Change level"
              : confirmation === "change-difficulty"
                ? "Change difficulty"
              : "Start new game"}
          onCancel={() => {
            setConfirmation(null);
            setPendingLevel(null);
            setPendingDifficulty(null);
          }}
          onConfirm={() => {
            const action = confirmation;
            setConfirmation(null);
            if (action === "quit") {
              onClose();
            } else if (action === "change-level" && pendingLevel != null) {
              applyLevelChoice(pendingLevel);
              setPendingLevel(null);
            } else if (action === "change-difficulty" && pendingDifficulty != null) {
              applyDifficultyChoice(pendingDifficulty);
              setPendingDifficulty(null);
            } else {
              startNewGame();
            }
          }}
        />
      )}
    </section>
  );
}

function SoloGame({ token, gameId, username, rulebook, onClose, isGuest = false }) {
  const [initialGame] = useState(() => (
    isGuest ? null : readCachedSoloGame(username, gameId)
  ));
  const [game, setGame] = useState(initialGame);
  const [guestToken, setGuestToken] = useState("");
  const [difficulty, setDifficulty] = useState(initialGame?.difficulty || "medium");
  const [level, setLevel] = useState(1);
  const [highestLevel, setHighestLevel] = useState(1);
  const [loading, setLoading] = useState(!initialGame);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [selectedSquare, setSelectedSquare] = useState(null);
  const [boardRotated, setBoardRotated] = useState(false);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [confirmation, setConfirmation] = useState(null);
  const [showCongratulations, setShowCongratulations] = useState(false);
  const gameName = gameId.charAt(0).toUpperCase() + gameId.slice(1);

  useEffect(() => {
    document.getElementById("solo-practice")?.scrollIntoView({ behavior: "smooth" });
  }, []);

  useEffect(() => {
    let stopped = false;
    if (isGuest) {
      setHighestLevel(1);
      setLevel(1);
      setDifficulty("medium");
      setError("");
      if (gameId === "whot") {
        setLoading(true);
        void startGame(1, "medium");
      } else {
        setGame(null);
        setLoading(false);
        setPending(false);
      }
      return () => {
        stopped = true;
      };
    }
    if (!game) setLoading(true);
    setPending(Boolean(game));
    setError("");
    api.getCurrentSoloGame(token, gameId)
      .then(async ({ session: current, progress }) => {
        if (stopped) return;
        setHighestLevel(progress.highest_level);
        if (gameId === "whot" && current?.status !== "active") {
          if (!current) {
            window.sessionStorage.removeItem(soloGameCacheKey(username, gameId));
          }
          await startGame(
            current?.level || progress.highest_level,
            current?.difficulty || "medium",
          );
          return;
        }
        setLevel(current?.status === "active" ? current.level : progress.highest_level);
        setDifficulty(current?.difficulty || "medium");
        setGame(current);
        if (!current) {
          window.sessionStorage.removeItem(soloGameCacheKey(username, gameId));
        }
      })
      .catch((err) => {
        if (!stopped) setError(err.message);
      })
      .finally(() => {
        if (!stopped) {
          setLoading(false);
          setPending(false);
        }
      });
    return () => {
      stopped = true;
    };
  }, [token, gameId, loadAttempt, isGuest]);

  useEffect(() => {
    if (isGuest) return;
    saveCachedSoloGame(username, gameId, game);
  }, [game, gameId, username, isGuest]);

  async function startGame(selectedLevel = level, selectedDifficulty = difficulty) {
    setPending(true);
    setError("");
    try {
      const result = isGuest
        ? await api.startGuestSoloGame(gameId, selectedLevel, selectedDifficulty)
        : await api.startSoloGame(token, gameId, selectedLevel, selectedDifficulty);
      if (isGuest) setGuestToken(result.guest_token);
      setHighestLevel(result.progress.highest_level);
      setLevel(selectedLevel);
      setDifficulty(selectedDifficulty);
      setGame(result.session);
      setSelectedSquare(null);
      setShowCongratulations(false);
    } catch (err) {
      setError(err.message);
    } finally {
      setPending(false);
      setLoading(false);
    }
  }

  function requestNewGame() {
    if (game?.status === "active") {
      setConfirmation({ type: "new-game", level, difficulty });
    } else {
      void startGame(level);
    }
  }

  function chooseDifficulty(event) {
    const selectedDifficulty = event.target.value;
    if (selectedDifficulty === difficulty) return;
    if (game?.status === "active") {
      setConfirmation({ type: "change-difficulty", level, difficulty: selectedDifficulty });
      return;
    }
    setDifficulty(selectedDifficulty);
  }

  async function submitAction(action) {
    if (!game) return;
    setPending(true);
    setError("");
    try {
      const result = isGuest
        ? await api.submitGuestSoloGameAction(
          gameId,
          game.solo_session_id,
          action,
          guestToken,
        )
        : await api.submitSoloGameAction(
          token,
          gameId,
          game.solo_session_id,
          action,
        );
      setGame(result.session);
      setHighestLevel(result.progress.highest_level);
      setLevel(result.session.level);
      setSelectedSquare(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setPending(false);
    }
  }

  function chooseChessSquare(x, y) {
    if (!game || !game.viewer.is_turn || pending) return;
    const targetMoves = selectedSquare && game.legal_moves.filter(
      (move) => move.from_x === selectedSquare.x
        && move.from_y === selectedSquare.y
        && move.to_x === x
        && move.to_y === y,
    );
    if (targetMoves?.length) {
      const move = targetMoves.find((candidate) => candidate.uci.endsWith("q")) || targetMoves[0];
      void submitAction({ action: "move", uci: move.uci });
      return;
    }
    const canMovePiece = game.legal_moves.some(
      (move) => move.from_x === x && move.from_y === y,
    );
    setSelectedSquare(canMovePiece ? { x, y } : null);
  }

  const scorecardProps = {
    game,
    actionPending: pending,
    onSubmitScore: (value) => void submitAction({ action: "score", value }),
    onStartTableMatch: game?.state?.mode !== "table" ? requestNewGame : undefined,
  };
  const playerWon = Boolean(
    game?.status === "finished"
    && (
      game.state.winner_user_id === game.viewer.user_id
      || (
        Array.isArray(game.state.winner_user_ids)
        && game.state.winner_user_ids.length === 1
        && game.state.winner_user_ids[0] === game.viewer.user_id
      )
    ),
  );
  const nextLevel = (game?.level || level) + 1;
  const isFinalLevel = (game?.level || level) >= 100;

  useEffect(() => {
    if (playerWon) setShowCongratulations(true);
  }, [playerWon]);

  return (
    <section
      className="game-section solo-game-section"
      id="solo-practice"
      aria-label={`Solo ${gameName}`}
    >
      <div className="game-toolbar">
        <div className="solo-game-heading">
          <h2>{username} vs Computer</h2>
          <label className="solo-difficulty-picker">
            <span>Difficulty</span>
            <select
              aria-label="Computer difficulty"
              value={difficulty}
              onChange={chooseDifficulty}
              disabled={loading || pending}
            >
              {COMPUTER_DIFFICULTIES.map((option) => (
                <option key={option} value={option}>
                  {option[0].toUpperCase() + option.slice(1)}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="room-actions">
          {game?.status === "active" && (
            <ActionButton
              className="game-icon-button"
              aria-label="Start a new game"
              title="New game"
              onClick={requestNewGame}
              disabled={pending}
            >
              <GameActionIcon action="new-game" />
            </ActionButton>
          )}
          <ActionButton
            className="game-icon-button quit-game-button"
            aria-label="Quit game"
            title="Quit game"
            onClick={() => setConfirmation({ type: "quit" })}
          >
            <GameActionIcon action="quit" />
          </ActionButton>
          {!loading && (
            <label className="solo-level-picker solo-draughts-level">
              <span>Level</span>
              <select
                aria-label={`Select ${gameName} level`}
                value={level}
                onChange={(event) => setLevel(Number(event.target.value))}
                disabled={pending}
              >
                {Array.from({ length: highestLevel }, (_, index) => index + 1).map((unlocked) => (
                  <option key={unlocked} value={unlocked}>{unlocked}</option>
                ))}
              </select>
            </label>
          )}
          {gameId === "chess" && (
            <RotateBoardButton
              rotated={boardRotated}
              onClick={() => setBoardRotated((rotated) => !rotated)}
            />
          )}
          <GameHelpButton gameId={gameId} gameName={gameName} rulebook={rulebook} />
        </div>
      </div>

      {loading ? (
        <p className="login-prompt">Loading your saved solo game...</p>
      ) : !game || game.status !== "active" ? (
        <div className="solo-level-controls">
          <p>Start level {level} to play {gameName} against the computer.</p>
          <ActionButton
            className="btn"
            aria-label={`Start ${gameName} level ${level}`}
            onClick={() => void startGame()}
            disabled={pending}
          >
            {pending ? "Starting game..." : `Start level ${level}`}
          </ActionButton>
        </div>
      ) : (
        <>
          {gameId === "chess" ? (
            <ChessBoard
              game={game}
              selectedSquare={selectedSquare}
              onSquareClick={chooseChessSquare}
              actionPending={pending}
              pendingSquare={null}
              boardRotated={boardRotated}
              onRotateBoard={() => setBoardRotated((rotated) => !rotated)}
              rotateButtonInToolbar
            />
          ) : gameId === "ludo" ? (
            <LudoBoard
              game={game}
              onRoll={() => void submitAction({ action: "roll" })}
              onMove={(tokenIndex, dieIndex) => void submitAction({
                action: "token",
                token_index: tokenIndex,
                die_index: dieIndex,
              })}
              actionPending={pending}
            />
          ) : gameId === "whot" ? (
            <WhotBoard
              game={game}
              onPlay={(cardId, chosenSuit) => void submitAction({
                action: "play_card",
                card_id: cardId,
                chosen_suit: chosenSuit,
              })}
              onDraw={() => void submitAction({ action: "draw" })}
              actionPending={pending}
            />
          ) : gameId === "snooker" && game.state.mode === "table" ? (
            <SnookerTable
              game={game}
              onTakeShot={(shot) => void submitAction({ action: "shot", ...shot })}
              actionPending={pending}
              TurnIndicator={TurnIndicator}
              PlayerProfileLink={PlayerProfileLink}
              RotateBoardButton={RotateBoardButton}
            />
          ) : gameId === "golf" ? (
            <GolfScorecard
              game={game}
              onTakeShot={(shot) => void submitAction({ action: "shot", ...shot })}
              actionPending={pending}
            />
          ) : gameId === "polo" ? (
            <PoloGame
              key={game.solo_session_id}
              playerName={username}
              difficulty={difficulty}
              level={game.level}
            />
          ) : (
            <SnookerScorecard
              {...scorecardProps}
              ActionButton={ActionButton}
              TurnIndicator={TurnIndicator}
              PlayerProfileLink={PlayerProfileLink}
            />
          )}
        </>
      )}
      {error && (
        <div>
          <p className="error" role="alert">{error}</p>
          {!game && (
            <ActionButton className="link" onClick={() => setLoadAttempt((attempt) => attempt + 1)}>
              Retry
            </ActionButton>
          )}
          <ActionButton className="link" onClick={() => window.location.reload()}>
            Reload page
          </ActionButton>
        </div>
      )}
      {showCongratulations && playerWon && (
        <CongratulationsDialog
          gameName={gameName}
          level={game.level}
          nextLevel={nextLevel}
          isFinalLevel={isFinalLevel}
          saving={pending}
          busyLabel="Starting the next level..."
          errorMessage={error}
          errorPrefix="Could not start the next level: "
          continueDisabled={pending}
          onRetry={() => {
            void startGame(isFinalLevel ? game.level : nextLevel);
          }}
          onContinue={() => {
            void startGame(isFinalLevel ? game.level : nextLevel);
          }}
          onClose={() => setShowCongratulations(false)}
        />
      )}
      {confirmation && (
        <ConfirmDialog
          title={confirmation.type === "quit"
            ? "Leave this solo game?"
            : confirmation.type === "change-difficulty"
              ? "Change difficulty?"
              : "Start a new game?"}
          message={confirmation.type === "quit"
            ? "Your current solo game will stay saved, and you can return to it later."
            : confirmation.type === "change-difficulty"
              ? "Changing difficulty will abandon the current game and start a fresh one. Your unlocked level progress will remain saved."
              : "Starting a new game will abandon the current solo game and replace it. Your unlocked level progress will remain saved."}
          confirmLabel={confirmation.type === "quit"
            ? "Leave game"
            : confirmation.type === "change-difficulty"
              ? "Change difficulty"
              : "Start new game"}
          onCancel={() => setConfirmation(null)}
          onConfirm={() => {
            const action = confirmation;
            setConfirmation(null);
            if (action.type === "quit") {
              onClose();
            } else if (action.type === "change-difficulty") {
              void startGame(action.level, action.difficulty);
            } else {
              void startGame(action.level, action.difficulty || difficulty);
            }
          }}
        />
      )}
    </section>
  );
}

function PlayerProfile({ token, initialProfile, initialProfileLoading, onProfileChange }) {
  const [profile, setProfile] = useState(initialProfile || null);
  const [loading, setLoading] = useState(!initialProfile);
  const [error, setError] = useState("");
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [profileMessage, setProfileMessage] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);
  const [sendingVerification, setSendingVerification] = useState(false);

  useEffect(() => {
    document.getElementById("player-profile")?.scrollIntoView({ behavior: "smooth" });
  }, []);

  useEffect(() => {
    let stopped = false;
    if (initialProfile) {
      setProfile(initialProfile);
      setLoading(false);
      setError("");
      return () => {
        stopped = true;
      };
    }
    if (initialProfileLoading) {
      setLoading(true);
      return () => {
        stopped = true;
      };
    }
    setLoading(true);
    setError("");
    api.getPlayerProfile(token)
      .then((result) => {
        if (!stopped) setProfile(result);
      })
      .catch((err) => {
        if (!stopped) setError(err.message);
      })
      .finally(() => {
        if (!stopped) setLoading(false);
      });
    return () => {
      stopped = true;
    };
  }, [token, loadAttempt, initialProfile, initialProfileLoading]);

  useEffect(() => {
    if (!profile) return;
    setDisplayName(profile.user.display_name || profile.user.username);
    setEmail(profile.user.email || "");
  }, [profile]);

  async function saveProfile(event) {
    event.preventDefault();
    setSavingProfile(true);
    setProfileMessage("");
    try {
      const updated = await api.updatePlayerProfile(token, displayName, email || null);
      setProfile((current) => ({
        ...current,
        user: { ...current.user, ...updated },
      }));
      onProfileChange?.({
        ...profile,
        user: { ...profile.user, ...updated },
      });
      setProfileMessage(
        updated.email && !updated.email_verified
          ? "Profile saved. Check your email to verify it for account recovery."
          : "Profile saved.",
      );
    } catch (saveError) {
      setProfileMessage(saveError.message);
    } finally {
      setSavingProfile(false);
    }
  }

  async function sendVerification() {
    setSendingVerification(true);
    setProfileMessage("");
    try {
      await api.resendEmailVerification(token);
      setProfileMessage("Verification email sent. Check your inbox.");
    } catch (verificationError) {
      setProfileMessage(verificationError.message);
    } finally {
      setSendingVerification(false);
    }
  }

  return (
    <section className="workflow-section profile-section" id="player-profile">
      <div className="section-heading">
        <div>
          <p className="eyebrow">YOUR AUSPLAY ACCOUNT</p>
          <h2>Player profile</h2>
        </div>
        {profile && (
          <p className="profile-member">
            Member since {new Date(profile.user.member_since).toLocaleDateString()}
          </p>
        )}
      </div>
      {loading && <p className="login-prompt" role="status">Loading your profile...</p>}
      {error && (
        <div className="card profile-card">
          <p className="error" role="alert">Could not load your profile: {error}</p>
          <ActionButton
            className="link"
            onClick={() => setLoadAttempt((attempt) => attempt + 1)}
          >
            Retry
          </ActionButton>
        </div>
      )}
      {profile && !loading && (
        <div className="card profile-card">
          <div className="profile-heading">
            <div>
              <h3>{profile.user.display_name || profile.user.username}</h3>
              <p>@{profile.user.username}</p>
              <span className="role-badge">{profile.user.role}</span>
            </div>
            <p>Your email is private. Your match history is visible on your public player profile.</p>
          </div>
          <form className="profile-edit-form" onSubmit={saveProfile}>
            <label>
              Display name
              <input
                value={displayName}
                onChange={(event) => setDisplayName(event.target.value)}
                minLength={2}
                maxLength={40}
                required
              />
            </label>
            <label>
              Recovery email (private)
              <input
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                maxLength={254}
              />
            </label>
            <div className="queue-actions">
              <ActionButton className="btn" type="submit" loading={savingProfile}>
                Save profile
              </ActionButton>
              {profile.user.email && !profile.user.email_verified && (
                <ActionButton
                  className="link"
                  type="button"
                  onClick={sendVerification}
                  loading={sendingVerification}
                >
                  Resend verification
                </ActionButton>
              )}
            </div>
            {profile.user.email && (
              <span className={profile.user.email_verified ? "profile-verified" : "profile-unverified"}>
                {profile.user.email_verified ? "Email verified" : "Email not verified"}
              </span>
            )}
            {profileMessage && <p role="status">{profileMessage}</p>}
          </form>
          <div className="profile-stats">
            {[
              ["Matches", profile.stats.played],
              ["Wins", profile.stats.wins],
              ["Draws", profile.stats.draws],
              ["Losses", profile.stats.losses],
              ["Win rate", `${profile.stats.win_rate}%`],
            ].map(([label, value]) => (
              <div className="profile-stat" key={label}>
                <strong>{value}</strong>
                <span>{label}</span>
              </div>
            ))}
          </div>
          <div className="profile-solo-level">
            <strong>Solo Draughts</strong>
            <span>Level {profile.solo_draughts_highest_level} unlocked</span>
          </div>
          <div className="profile-game-stats">
            <h3>Results by game</h3>
            {profile.games.some((game) => game.played > 0) ? (
              <div className="grid">
                {profile.games.filter((game) => game.played > 0).map((game) => (
                  <div className="profile-game-stat" key={game.game_id}>
                    <strong>{game.name}</strong>
                    <span>{game.played} played</span>
                    <small>{game.wins} wins · {game.draws} draws · {game.losses} losses</small>
                  </div>
                ))}
              </div>
            ) : (
              <p className="login-prompt">Finish a practice match to start building your stats.</p>
            )}
          </div>
          <div className="profile-history">
            <h3>Recent matches</h3>
            {profile.recent_matches.length ? (
              <div className="profile-match-list">
                {profile.recent_matches.map((match) => (
                  <article className="profile-match" key={match.room_id}>
                    <div className="profile-match-info">
                      <strong>{match.game_name} · {match.room_name}</strong>
                      <span>
                        {match.opponents.length
                          ? `Played with ${match.opponents.join(", ")}`
                          : "No opponent recorded"}
                      </span>
                    </div>
                    <div className="profile-match-result">
                      <span className={`profile-result ${match.result}`}>{match.result}</span>
                      <time dateTime={match.completed_at}>
                        {new Date(match.completed_at).toLocaleString()}
                      </time>
                    </div>
                  </article>
                ))}
              </div>
            ) : (
              <p className="login-prompt">Your completed matches will appear here.</p>
            )}
            {profile.recent_matches.length === 20 && (
              <p className="profile-history-note">Showing your 20 most recent completed matches.</p>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

const PLAYER_STATS_GAME_IDS = [
  "chess",
  "draughts",
  "football",
  "golf",
  "ludo",
  "polo",
  "snooker",
  "whot",
];

const INITIAL_GAMES = [
  { id: "chess", name: "Chess", players: "2", playable: true },
  { id: "draughts", name: "Draughts", players: "2", playable: true },
  {
    id: "football",
    name: "Football",
    players: "2",
    playable: true,
    description: "Play a full 11-a-side match against the computer or create a free online room.",
  },
  { id: "golf", name: "Golf", players: "2-4", playable: true },
  { id: "ludo", name: "Ludo", players: "2-4", playable: true },
  { id: "polo", name: "Polo", players: "2", playable: true },
  {
    id: "ps5",
    name: "DualSense Controller",
    players: "1",
    playable: false,
    description: "Connect a DualSense controller to your computer to play AusPlay games in your browser.",
  },
  { id: "snooker", name: "Snooker", players: "2", playable: true },
  { id: "whot", name: "Whot", players: "2-4", playable: true },
];

const GAME_DESCRIPTIONS = {
  chess: "Plan ahead in a classic strategy match.",
  draughts: "Capture pieces and crown your kings.",
  football: "Play a full 11-a-side match against the computer or create a free online room.",
  golf: "Aim, choose your club and master a physics-driven nine-hole course.",
  ludo: "Race your tokens home with fair server-rolled dice.",
  polo: "Ride, swing your mallet, and score in a real-time Polo match.",
  snooker: "Aim, control power and pot balls in a best-of-three match.",
  whot: "Match suits, play action cards, and empty your hand.",
};

const ROOM_AVAILABILITY_LABELS = {
  waiting: "Waiting",
  full: "Full",
  "in-progress": "In progress",
  completed: "Completed",
};

function PublicPlayerProfile({ username }) {
  const [profile, setProfile] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let stopped = false;
    api.getPublicPlayerProfile(username)
      .then((result) => {
        if (!stopped) setProfile(result);
      })
      .catch((requestError) => {
        if (!stopped) setError(requestError.message);
      });
    return () => {
      stopped = true;
    };
  }, [username]);

  return (
    <main className="public-profile">
      <a className="link" href="/">Back to AusPlay</a>
      {error && <p className="error" role="alert">{error}</p>}
      {!profile && !error && <p role="status">Loading player profile...</p>}
      {profile && (
        <section className="workflow-section profile-section">
          <div className="section-heading">
            <div>
              <p className="eyebrow">AUSPLAY PLAYER</p>
              <h1>{profile.user.display_name}</h1>
              <p className="profile-member">@{profile.user.username} · Member since {new Date(profile.user.member_since).toLocaleDateString()}</p>
            </div>
            <span className="role-badge">{profile.user.role}</span>
          </div>
          <div className="card profile-card">
            <div className="profile-stats">
              {[
                ["Matches", profile.stats.played],
                ["Wins", profile.stats.wins],
                ["Draws", profile.stats.draws],
                ["Losses", profile.stats.losses],
                ["Win rate", `${profile.stats.win_rate}%`],
              ].map(([label, value]) => (
                <div className="profile-stat" key={label}>
                  <strong>{value}</strong>
                  <span>{label}</span>
                </div>
              ))}
            </div>
            <div className="profile-game-stats">
              <h3>Results by game</h3>
              {profile.games.some((game) => game.played > 0) ? (
                <div className="grid">
                  {profile.games.filter((game) => game.played > 0).map((game) => (
                    <div className="profile-game-stat" key={game.game_id}>
                      <strong>{game.name}</strong>
                      <span>{game.played} played</span>
                      <small>{game.wins} wins · {game.draws} draws · {game.losses} losses</small>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="login-prompt">No completed matches yet.</p>
              )}
            </div>
            <div className="profile-history">
              <h3>Recent matches</h3>
              {profile.recent_matches.map((match) => (
                <article className="profile-match" key={match.room_id}>
                  <div className="profile-match-info">
                    <strong>{match.game_name} · {match.room_name}</strong>
                    <span>{match.opponents.length ? `Played with ${match.opponents.join(", ")}` : "No opponent recorded"}</span>
                  </div>
                  <div className="profile-match-result">
                    <span className={`profile-result ${match.result}`}>{match.result}</span>
                    <time dateTime={match.completed_at}>{new Date(match.completed_at).toLocaleString()}</time>
                  </div>
                </article>
              ))}
              {!profile.recent_matches.length && <p className="login-prompt">No completed matches yet.</p>}
            </div>
          </div>
        </section>
      )}
    </main>
  );
}

function EmailVerificationPage({ token }) {
  const [message, setMessage] = useState("Verifying your email...");
  const [error, setError] = useState("");

  useEffect(() => {
    let stopped = false;
    api.verifyEmail(token)
      .then(() => {
        if (!stopped) setMessage("Your email is verified and can now be used for account recovery.");
      })
      .catch((verificationError) => {
        if (!stopped) setError(verificationError.message);
      });
    return () => {
      stopped = true;
    };
  }, [token]);

  return (
    <main className="card auth">
      <h2>Email verification</h2>
      {error ? <p className="error" role="alert">{error}</p> : <p role="status">{message}</p>}
      <a className="link" href="/">Return to AusPlay</a>
    </main>
  );
}

function PasswordResetPage({ token }) {
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError("");
    if (password !== confirmPassword) {
      setError("Passwords do not match");
      return;
    }
    setSubmitting(true);
    try {
      const result = await api.completePasswordReset(token, password);
      setMessage(result.message);
    } catch (resetError) {
      setError(resetError.message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form className="card auth" onSubmit={submit}>
      <h2>Choose a new password</h2>
      {!message ? (
        <>
          <label>
            New password
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              minLength={8}
              maxLength={128}
              autoComplete="new-password"
              required
            />
          </label>
          <label>
            Confirm new password
            <input
              type="password"
              value={confirmPassword}
              onChange={(event) => setConfirmPassword(event.target.value)}
              minLength={8}
              maxLength={128}
              autoComplete="new-password"
              required
            />
          </label>
          {error && <p className="error" role="alert">{error}</p>}
          <ActionButton className="btn" type="submit" loading={submitting}>
            Reset password
          </ActionButton>
        </>
      ) : (
        <>
          <p role="status">{message}</p>
          <a className="btn" href="/?login=1">Log in</a>
        </>
      )}
    </form>
  );
}

function HomeApp() {
  const [session, setSession] = useState(null); // { token, username }
  const [siteVisitorId] = useState(
    () => getOrCreateAnalyticsId("localStorage", "ausplay.analytics.visitor"),
  );
  const [gamePresenceId] = useState(
    () => getOrCreateAnalyticsId("sessionStorage", "ausplay.analytics.presence"),
  );
  const [mode, setMode] = useState(
    () => new URLSearchParams(window.location.search).get("login") === "1" ? "login" : null,
  ); // "signup" | "login" | null
  const [toastMessage, setToastMessage] = useState("");
  const [profileOpen, setProfileOpen] = useState(false);
  const [profileSummary, setProfileSummary] = useState(null);
  const [profileSummaryLoading, setProfileSummaryLoading] = useState(false);
  const [profileSummaryError, setProfileSummaryError] = useState("");
  const [games, setGames] = useState(INITIAL_GAMES);
  const [rulebooks, setRulebooks] = useState({});
  const [rooms, setRooms] = useState([]);
  const [roomsLoading, setRoomsLoading] = useState(true);
  const [roomsError, setRoomsError] = useState("");
  const [roomSearch, setRoomSearch] = useState("");
  const [roomAvailabilityFilter, setRoomAvailabilityFilter] = useState("all");
  const [roomGameFilter, setRoomGameFilter] = useState("all");
  const [hostApplication, setHostApplication] = useState(null);
  const [hostApplicationLoading, setHostApplicationLoading] = useState(false);
  const [breakReminderMinutes, setBreakReminderMinutes] = useState(60);
  const [activeSeconds, setActiveSeconds] = useState(0);
  const [nextReminderSeconds, setNextReminderSeconds] = useState(60 * 60);
  const [activeGame, setActiveGame] = useState(null);
  const [gameApiError, setGameApiError] = useState("");
  const [gameRefreshPending, setGameRefreshPending] = useState(false);
  const [gameConnectionStatus, setGameConnectionStatus] = useState("offline");
  const [confirmQuitGame, setConfirmQuitGame] = useState(false);
  const [confirmLeaveRoom, setConfirmLeaveRoom] = useState(null);
  const [confirmDeleteRoom, setConfirmDeleteRoom] = useState(null);
  const [deletingRoomId, setDeletingRoomId] = useState(null);
  const [dismissedReplacementInviteKey, setDismissedReplacementInviteKey] = useState("");
  const [selectedRestartGameId, setSelectedRestartGameId] = useState("");
  const [soloGameOpen, setSoloGameOpen] = useState(false);
  const [soloGameId, setSoloGameId] = useState("draughts");
  const [soloGameGuest, setSoloGameGuest] = useState(false);
  const [startRoomsAfterAuth, setStartRoomsAfterAuth] = useState(false);
  const [virtualGamesFocused, setVirtualGamesFocused] = useState(() => (
    window.location.hash === "#predictions"
    || new URLSearchParams(window.location.search).get("payment") === "wallet"
  ));
  const [practiceRoomsFocused, setPracticeRoomsFocused] = useState(
    () => window.location.hash === "#practice-rooms",
  );
  const [adminWorkspaceFocused, setAdminWorkspaceFocused] = useState(
    () => window.location.hash === "#admin",
  );
  const authRedirectTimer = useRef(null);
  const activeGameRef = useRef(activeGame);
  const activeGameRequestId = useRef(0);
  const restoredResumeUsername = useRef("");
  const [selectedSquare, setSelectedSquare] = useState(null);
  const [draughtsBoardRotated, setDraughtsBoardRotated] = useState(false);
  const [notice, setNotice] = useState("");
  const [roomName, setRoomName] = useState("");
  const [gameId, setGameId] = useState("draughts");
  const [whotRoomRules, setWhotRoomRules] = useState({
    pick_2: true,
    pick_5: true,
    include_whot_20: true,
  });
  const [waitingWhotRulesDraft, setWaitingWhotRulesDraft] = useState(null);
  const [waitingRoomId, setWaitingRoomId] = useState(null);
  const [selectedGameFilter, setSelectedGameFilter] = useState(null);
  const [showSelectedGameOptions, setShowSelectedGameOptions] = useState(false);
  const [maxPlayers, setMaxPlayers] = useState(2);
  const [roomStake, setRoomStake] = useState("0");
  const [roomStakeEdits, setRoomStakeEdits] = useState({});
  const [savingRoomStake, setSavingRoomStake] = useState(null);
  const [roomIsPublic, setRoomIsPublic] = useState(false);
  const [busyRoom, setBusyRoom] = useState(null);
  const [roomInvitations, setRoomInvitations] = useState([]);
  const [roomInvitationsError, setRoomInvitationsError] = useState("");
  const [busyInvitation, setBusyInvitation] = useState(null);
  const [invitationCenterOpen, setInvitationCenterOpen] = useState(false);
  const [roomInvitationsLoaded, setRoomInvitationsLoaded] = useState(false);
  const [readInvitationKeys, setReadInvitationKeys] = useState(() => new Set());
  const [invitationReadStateError, setInvitationReadStateError] = useState("");
  const [creatingRoom, setCreatingRoom] = useState(false);
  const [reportRoomId, setReportRoomId] = useState(null);
  const [gameActionPending, setGameActionPending] = useState(false);
  const [pendingSquare, setPendingSquare] = useState(null);
  const roomsRequestId = useRef(0);
  const invitationRequestId = useRef(0);
  const invitationDialogRef = useRef(null);
  const profileRequestId = useRef(0);
  const loadedResults = useRef("");
  const siteVisitTracked = useRef(false);
  const waitingRoom = rooms.find((room) => room.id === waitingRoomId) || null;
  const invitationModalOpen = Boolean(session && invitationCenterOpen);
  const gameFocus = Boolean(activeGame || soloGameOpen);
  const playingGameId = activeGame?.status === "active"
    ? activeGame.game_id
    : soloGameOpen
      ? soloGameId
      : null;
  const roomFocus = Boolean(
    session && waitingRoom && !activeGame && !soloGameOpen,
  );
  const practiceRoomsFocus = Boolean(
    practiceRoomsFocused
    && !activeGame
    && !soloGameOpen
    && !roomFocus
    && !virtualGamesFocused,
  );
  const predictionFocus = Boolean(
    virtualGamesFocused
    && !activeGame
    && !soloGameOpen
    && !roomFocus
    && !practiceRoomsFocus,
  );
  const adminFocus = Boolean(
    session?.role === "admin"
    && adminWorkspaceFocused
    && !gameFocus
    && !roomFocus
    && !practiceRoomsFocus
    && !predictionFocus,
  );
  const unreadInvitations = roomInvitations.filter(
    (invitation) => !readInvitationKeys.has(roomInvitationReadKey(invitation)),
  );
  const notificationError = roomInvitationsError || invitationReadStateError;
  const waitingRoomKey = session && !activeGame
    ? rooms
      .filter((room) => room.viewer_is_seated && room.game_status === "not_started")
      .map((room) => room.id)
      .sort((a, b) => a - b)
      .join(",")
    : "";

  useEffect(() => {
    activeGameRef.current = activeGame;
  }, [activeGame]);

  useEffect(() => {
    if (!waitingRoom?.whot_rules) {
      setWaitingWhotRulesDraft(null);
      return;
    }
    setWaitingWhotRulesDraft({
      pick_2: waitingRoom.whot_rules.pick_2,
      pick_5: waitingRoom.whot_rules.pick_5,
      include_whot_20: waitingRoom.whot_rules.include_whot_20,
    });
  }, [
    waitingRoom?.id,
    waitingRoom?.whot_rules?.pick_2,
    waitingRoom?.whot_rules?.pick_5,
    waitingRoom?.whot_rules?.include_whot_20,
  ]);

  useEffect(() => {
    const options = getRestartGameOptions(activeGame);
    const voteTarget = activeGame?.room_round?.restart_vote?.next_game_id;
    const defaultTarget = activeGame?.status === "active"
      ? options[0]
      : activeGame?.game_id;
    setSelectedRestartGameId(
      options.includes(voteTarget)
        ? voteTarget
        : options.includes(defaultTarget)
          ? defaultTarget
          : options[0] || "",
    );
  }, [
    activeGame?.room_id,
    activeGame?.game_id,
    activeGame?.status,
    activeGame?.room_round?.round_number,
    activeGame?.room_round?.restart_vote?.next_game_id,
    activeGame?.room_round?.players?.length,
  ]);

  useEffect(() => {
    api.getGames()
      .then((serverGames) => setGames(mergeGameCatalogue(serverGames, INITIAL_GAMES)))
      .catch((err) => setNotice(err.message));
  }, []);
  useEffect(() => {
    if (siteVisitTracked.current) return;
    siteVisitTracked.current = true;
    api.recordSiteVisit(siteVisitorId).catch((error) => {
      console.error("Site visit analytics could not be recorded.", error);
    });
  }, [siteVisitorId]);
  useEffect(() => {
    if (!playingGameId) return undefined;
    let stopped = false;
    const recordPresence = () => {
      api.updateSiteGamePresence(siteVisitorId, gamePresenceId, playingGameId)
        .catch((error) => {
          if (!stopped) console.error("Game presence analytics could not be recorded.", error);
        });
    };
    recordPresence();
    const interval = window.setInterval(recordPresence, 20000);
    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") recordPresence();
    };
    document.addEventListener("visibilitychange", refreshWhenVisible);
    return () => {
      stopped = true;
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
    };
  }, [siteVisitorId, gamePresenceId, playingGameId]);
  useEffect(() => {
    let stopped = false;
    api.getMe()
      .then((user) => {
        if (!stopped) setSession({ ...user, token: "" });
      })
      .catch((err) => {
        if (!stopped && err.status !== 401) {
          setNotice(`Could not restore your session: ${err.message}`);
        }
      });
    return () => {
      stopped = true;
    };
  }, []);
  useEffect(() => {
    const username = session?.username;
    const normalizedUsername = username?.toLowerCase();
    if (!username || restoredResumeUsername.current === normalizedUsername) return undefined;
    restoredResumeUsername.current = normalizedUsername;
    const resumeContext = readResumeContext(username);
    if (!resumeContext) return undefined;
    if (resumeContext.kind === "solo") {
      setSoloGameId(resumeContext.gameId);
      setSoloGameOpen(true);
      return undefined;
    }

    let stopped = false;
    const cachedGame = readCachedRoomGame(username, resumeContext.roomId);
    if (cachedGame) {
      setActiveGame(cachedGame);
      setGameActionPending(true);
    }
    const isCurrentRoomContext = () => {
      const currentContext = readResumeContext(username);
      return currentContext?.kind === "room" && currentContext.roomId === resumeContext.roomId;
    };
    api.getPracticeGame(session.token, resumeContext.roomId)
      .then((game) => {
        if (!stopped && isCurrentRoomContext()) {
          setActiveGame(game);
          setSelectedSquare(null);
        }
      })
      .catch((err) => {
        if (!stopped && isCurrentRoomContext()) {
          setNotice(`Could not resume your game: ${err.message}`);
        }
      })
      .finally(() => {
        if (!stopped) setGameActionPending(false);
      });
    return () => {
      stopped = true;
    };
  }, [session?.token, session?.username]);
  useEffect(() => {
    if (!session) return;
    if (authRedirectTimer.current !== null) {
      window.clearTimeout(authRedirectTimer.current);
      authRedirectTimer.current = null;
    }
    setToastMessage("");
    if (startRoomsAfterAuth) {
      setStartRoomsAfterAuth(false);
      window.setTimeout(() => openPracticeRooms(), 0);
    }
  }, [session, startRoomsAfterAuth]);
  useEffect(() => () => {
    if (authRedirectTimer.current !== null) {
      window.clearTimeout(authRedirectTimer.current);
    }
  }, []);
  useEffect(() => {
    if (soloGameOpen) {
      document.getElementById("solo-practice")?.scrollIntoView({ behavior: "smooth" });
    }
  }, [soloGameOpen]);
  useEffect(() => {
    if (!activeGame) return undefined;
    const timer = window.setTimeout(() => {
      document.getElementById("active-game")?.scrollIntoView({ behavior: "smooth" });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [activeGame?.room_id]);
  useEffect(() => {
    if (session?.username) saveCachedRoomGame(session.username, activeGame);
  }, [activeGame, session?.username]);
  useEffect(() => {
    api.getRulebooks().then(setRulebooks).catch((err) => setNotice(err.message));
  }, []);
  useEffect(() => {
    reloadRooms().catch(() => {});
  }, [session?.token]);
  useEffect(() => {
    if (roomFocus) window.scrollTo({ top: 0, behavior: "smooth" });
  }, [roomFocus]);
  useEffect(() => {
    if (practiceRoomsFocus) window.scrollTo({ top: 0, behavior: "smooth" });
  }, [practiceRoomsFocus]);
  useEffect(() => {
    if (predictionFocus) window.scrollTo({ top: 0, behavior: "smooth" });
  }, [predictionFocus]);
  useEffect(() => {
    if (!session?.username) {
      setReadInvitationKeys(new Set());
      setInvitationReadStateError("");
      return;
    }
    try {
      const serialized = window.localStorage.getItem(
        roomInvitationReadStorageKey(session.username),
      );
      const storedKeys = serialized ? JSON.parse(serialized) : [];
      if (!Array.isArray(storedKeys) || storedKeys.some((key) => typeof key !== "string")) {
        throw new Error("Saved room invitation read status has an invalid format.");
      }
      setReadInvitationKeys(new Set(storedKeys));
      setInvitationReadStateError("");
    } catch (error) {
      setReadInvitationKeys(new Set());
      setInvitationReadStateError(`Could not load saved read status: ${error.message}`);
    }
  }, [session?.username]);
  useEffect(() => {
    if (!invitationModalOpen) return undefined;
    const previousOverflow = document.body.style.overflow;
    const handleKeyDown = (event) => {
      if (event.key === "Escape") setInvitationCenterOpen(false);
    };
    invitationDialogRef.current?.focus();
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [invitationModalOpen]);
  useEffect(() => {
    if (!session) {
      invitationRequestId.current += 1;
      setRoomInvitations([]);
      setRoomInvitationsError("");
      setRoomInvitationsLoaded(false);
      setInvitationCenterOpen(false);
      return undefined;
    }

    setRoomInvitationsLoaded(false);
    let refreshing = false;
    let stopped = false;
    let retryDelay = 5000;
    let timer = null;
    const scheduleRefresh = (delay) => {
      if (stopped) return;
      if (timer !== null) window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        if (document.visibilityState === "visible") refresh();
        else scheduleRefresh(retryDelay);
      }, delay);
    };
    const refresh = () => {
      if (refreshing || stopped) return;
      refreshing = true;
      reloadInvitations()
        .then(() => {
          retryDelay = 5000;
        })
        .catch(() => {
          retryDelay = Math.min(retryDelay * 2, 60000);
        })
        .finally(() => {
          refreshing = false;
          scheduleRefresh(retryDelay);
        });
    };
    const onVisibilityChange = () => {
      if (document.visibilityState !== "visible") return;
      if (timer !== null) window.clearTimeout(timer);
      refresh();
    };
    refresh();
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      stopped = true;
      invitationRequestId.current += 1;
      if (timer !== null) window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [session?.token]);
  useEffect(() => {
    if (!session) {
      setProfileSummary(null);
      setProfileSummaryError("");
      setProfileSummaryLoading(false);
      return undefined;
    }
    let stopped = false;
    const requestId = ++profileRequestId.current;
    setProfileSummaryLoading(true);
    setProfileSummaryError("");
    api.getPlayerProfile(session.token)
      .then((profile) => {
        if (!stopped && requestId === profileRequestId.current) setProfileSummary(profile);
      })
      .catch((err) => {
        if (!stopped && requestId === profileRequestId.current) {
          setProfileSummaryError(err.message);
        }
      })
      .finally(() => {
        if (!stopped && requestId === profileRequestId.current) {
          setProfileSummaryLoading(false);
        }
      });
    return () => {
      stopped = true;
    };
  }, [session?.token, session?.username]);
  useEffect(() => {
    const resultKey = activeGame?.status === "finished" && session
      ? `${activeGame.room_id}:${activeGame.room_round?.round_number || 1}:${activeGame.state.status}`
      : "";
    if (!resultKey || loadedResults.current === resultKey) return;
    loadedResults.current = resultKey;
    let stopped = false;
    const requestId = ++profileRequestId.current;
    api.getPlayerProfile(session.token)
      .then((profile) => {
        if (!stopped && requestId === profileRequestId.current) setProfileSummary(profile);
      })
      .catch((err) => {
        if (!stopped && requestId === profileRequestId.current) setProfileSummaryError(err.message);
      });
    return () => {
      stopped = true;
    };
  }, [activeGame?.room_id, activeGame?.status, activeGame?.state?.status, session?.token, session?.username]);
  useEffect(() => {
    let stopped = false;
    if (session) {
      setHostApplicationLoading(true);
      api.getMyHostApplication(session.token)
        .then((application) => {
          if (!stopped) setHostApplication(application);
        })
        .catch((err) => {
          if (!stopped) setNotice(`Could not load Host application status: ${err.message}`);
        })
        .finally(() => {
          if (!stopped) setHostApplicationLoading(false);
        });
    } else {
      setHostApplication(null);
      setHostApplicationLoading(false);
      clearActiveGame();
    }
    return () => {
      stopped = true;
    };
  }, [session]);
  useEffect(() => {
    let stopped = false;
    if (!session?.token) {
      setBreakReminderMinutes(60);
      setActiveSeconds(0);
      return () => {
        stopped = true;
      };
    }
    api.getResponsiblePlaySettings(session.token)
      .then((settings) => {
        if (!stopped) setBreakReminderMinutes(settings.break_reminder_minutes);
      })
      .catch((err) => {
        if (!stopped) setNotice(err.message);
      });
    return () => {
      stopped = true;
    };
  }, [session?.token]);
  useEffect(() => {
    if (!session?.token) return undefined;
    let elapsed = 0;
    let lastTick = Date.now();
    const tick = () => {
      const now = Date.now();
      if (document.visibilityState === "visible") {
        elapsed += (now - lastTick) / 1000;
      }
      lastTick = now;
      setActiveSeconds(elapsed);
    };
    const timer = window.setInterval(tick, 1000);
    const updateVisibility = () => {
      lastTick = Date.now();
    };
    document.addEventListener("visibilitychange", updateVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", updateVisibility);
    };
  }, [session?.token]);
  useEffect(() => {
    if (!session?.token || breakReminderMinutes === 0) {
      setNextReminderSeconds(Number.POSITIVE_INFINITY);
      return;
    }
    setNextReminderSeconds(activeSeconds + breakReminderMinutes * 60);
  }, [breakReminderMinutes, session?.token]);
  useEffect(() => {
    if (!session || activeGame?.room_id == null) return undefined;
    let stopped = false;
    let connected = false;
    let reconnectDelay = 500;
    let reconnectTimer;
    let socket;
    const roomId = activeGame.room_id;
    setGameConnectionStatus("connecting");
    const refresh = async () => {
      try {
        const latest = await api.getPracticeGame(session.token, roomId);
        if (!stopped) {
          applyRoomGameUpdate(latest);
          setGameApiError("");
        }
      } catch (err) {
        if (!stopped) setGameApiError(err.message);
      }
    };
    const scheduleReconnect = () => {
      if (stopped || document.visibilityState !== "visible") return;
      reconnectTimer = window.setTimeout(connect, reconnectDelay);
      reconnectDelay = Math.min(reconnectDelay * 2, 10000);
    };
    const connect = () => {
      if (stopped || document.visibilityState !== "visible") return;
      let connection;
      try {
        connection = api.connectRoomUpdates(session.token, roomId);
      } catch (err) {
        setGameConnectionStatus("reconnecting");
        setNotice(`Live updates unavailable: ${err.message}`);
        scheduleReconnect();
        return;
      }
      socket = connection;
      connection.addEventListener("message", (event) => {
        let update;
        try {
          update = JSON.parse(event.data);
        } catch {
          if (!stopped) setNotice("Received an invalid live update.");
          return;
        }
        if (update.type === "connected") {
          connected = true;
          setGameConnectionStatus("connected");
          reconnectDelay = 500;
          void refresh();
        } else if (update.type === "game_updated") {
          void refresh();
        }
      });
      connection.addEventListener("close", () => {
        connected = false;
        if (!stopped) setGameConnectionStatus("reconnecting");
        scheduleReconnect();
      });
      connection.addEventListener("error", () => connection.close());
    };
    const handleVisibilityChange = () => {
      if (document.visibilityState !== "visible") return;
      if (connected) {
        void refresh();
      } else {
        window.clearTimeout(reconnectTimer);
        connect();
      }
    };
    connect();
    const interval = window.setInterval(() => {
      if (!connected && document.visibilityState === "visible") void refresh();
    }, 2000);
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      stopped = true;
      window.clearInterval(interval);
      window.clearTimeout(reconnectTimer);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      socket?.close();
    };
  }, [session, activeGame?.room_id]);

  useEffect(() => {
    setGameApiError("");
  }, [activeGame?.room_id]);

  useEffect(() => {
    if (!session || activeGame || !waitingRoomKey) return undefined;
    let stopped = false;
    const roomIds = waitingRoomKey.split(",").map(Number);
    const connectedRooms = new Set();
    const sockets = new Map();
    const reconnectTimers = new Map();
    const reconnectDelays = new Map(roomIds.map((roomId) => [roomId, 500]));

    const refreshRoomsAndOpenStartedGame = async () => {
      try {
        const latestRooms = await api.getRooms(session.token);
        if (stopped) return;
        setRooms(uniqueRooms(latestRooms));
        const startedRoom = latestRooms.find(
          (room) => roomIds.includes(room.id) && room.game_status !== "not_started",
        );
        if (!startedRoom) return;
        const game = await api.getPracticeGame(session.token, startedRoom.id);
        if (!stopped) {
          saveResumeContext(session.username, { kind: "room", roomId: startedRoom.id });
          setActiveGame(game);
          setSelectedSquare(null);
        }
      } catch (err) {
        if (!stopped) setNotice(err.message);
      }
    };

    const scheduleReconnect = (roomId) => {
      if (stopped || document.visibilityState !== "visible") return;
      const delay = reconnectDelays.get(roomId) || 500;
      reconnectTimers.set(roomId, window.setTimeout(() => connect(roomId), delay));
      reconnectDelays.set(roomId, Math.min(delay * 2, 10000));
    };

    const connect = (roomId) => {
      if (stopped || document.visibilityState !== "visible") return;
      let connection;
      try {
        connection = api.connectRoomUpdates(session.token, roomId);
      } catch (err) {
        setNotice(`Live updates unavailable: ${err.message}`);
        scheduleReconnect(roomId);
        return;
      }
      sockets.set(roomId, connection);
      connection.addEventListener("message", (event) => {
        let update;
        try {
          update = JSON.parse(event.data);
        } catch {
          if (!stopped) setNotice("Received an invalid live update.");
          return;
        }
        if (update.type === "connected") {
          connectedRooms.add(roomId);
          reconnectDelays.set(roomId, 500);
          void refreshRoomsAndOpenStartedGame();
        } else if (update.type === "game_updated") {
          void refreshRoomsAndOpenStartedGame();
        }
      });
      connection.addEventListener("close", () => {
        connectedRooms.delete(roomId);
        scheduleReconnect(roomId);
      });
      connection.addEventListener("error", () => connection.close());
    };

    const handleVisibilityChange = () => {
      if (document.visibilityState !== "visible") {
        reconnectTimers.forEach((timer) => window.clearTimeout(timer));
        reconnectTimers.clear();
        return;
      }
      void refreshRoomsAndOpenStartedGame();
      roomIds.forEach((roomId) => {
        if (!connectedRooms.has(roomId)) {
          window.clearTimeout(reconnectTimers.get(roomId));
          connect(roomId);
        }
      });
    };

    roomIds.forEach(connect);
    const interval = window.setInterval(() => {
      if (
        document.visibilityState === "visible"
        && connectedRooms.size < roomIds.length
      ) {
        void refreshRoomsAndOpenStartedGame();
      }
    }, 2000);
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      stopped = true;
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      reconnectTimers.forEach((timer) => window.clearTimeout(timer));
      sockets.forEach((socket) => socket.close());
    };
  }, [session, activeGame?.room_id, waitingRoomKey]);

  async function reloadRooms() {
    const requestId = ++roomsRequestId.current;
    setRoomsLoading(true);
    setRoomsError("");
    try {
      const latestRooms = await api.getRooms(session?.token);
      if (requestId === roomsRequestId.current) setRooms(uniqueRooms(latestRooms));
    } catch (error) {
      if (requestId === roomsRequestId.current) setRoomsError(error.message);
      throw error;
    } finally {
      if (requestId === roomsRequestId.current) setRoomsLoading(false);
    }
  }

  async function reloadInvitations() {
    const requestId = ++invitationRequestId.current;
    setRoomInvitationsError("");
    try {
      const invitations = await api.getRoomInvitations(session.token);
      if (requestId === invitationRequestId.current) {
        setRoomInvitations(invitations);
        setRoomInvitationsLoaded(true);
      }
      return invitations;
    } catch (error) {
      if (requestId === invitationRequestId.current) {
        setRoomInvitationsError(error.message);
        setRoomInvitationsLoaded(true);
      }
      throw error;
    }
  }

  function saveReadInvitationKeys(nextKeys) {
    try {
      window.localStorage.setItem(
        roomInvitationReadStorageKey(session.username),
        JSON.stringify([...nextKeys]),
      );
    } catch (error) {
      setInvitationReadStateError(`Could not save read status: ${error.message}`);
      return false;
    }
    setReadInvitationKeys(nextKeys);
    setInvitationReadStateError("");
    return true;
  }

  function markRoomInviteRead(invitation) {
    const nextKeys = new Set(readInvitationKeys);
    nextKeys.add(roomInvitationReadKey(invitation));
    saveReadInvitationKeys(nextKeys);
  }

  function markAllRoomInvitationsRead() {
    const nextKeys = new Set(readInvitationKeys);
    roomInvitations.forEach((invitation) => {
      nextKeys.add(roomInvitationReadKey(invitation));
    });
    saveReadInvitationKeys(nextKeys);
  }

  function clearActiveGame() {
    activeGameRequestId.current += 1;
    activeGameRef.current = null;
    setActiveGame(null);
  }

  function applyRoomGameUpdate(game) {
    const current = activeGameRef.current;
    if (!current || current.room_id !== game.room_id) return current;
    if (
      Number.isFinite(current.version)
      && current.version > game.version
    ) {
      return current;
    }
    activeGameRef.current = game;
    setActiveGame(game);
    return game;
  }

  async function openGame(room) {
    const requestId = ++activeGameRequestId.current;
    setNotice("");
    const cachedGame = readCachedRoomGame(session.username, room.id);
    if (cachedGame) {
      activeGameRef.current = cachedGame;
      setActiveGame(cachedGame);
    }
    setGameActionPending(true);
    try {
      const game = await api.getPracticeGame(session.token, room.id);
      if (requestId !== activeGameRequestId.current) return;
      saveResumeContext(session.username, { kind: "room", roomId: room.id });
      activeGameRef.current = game;
      setActiveGame(game);
      setSelectedSquare(null);
    } catch (err) {
      if (requestId === activeGameRequestId.current) setNotice(err.message);
    } finally {
      if (requestId === activeGameRequestId.current) setGameActionPending(false);
    }
  }

  async function leavePracticeRoom(roomId) {
    setGameActionPending(true);
    setNotice("");
    try {
      const result = await api.leavePracticeRoom(session.token, roomId);
      clearResumeContext(session?.username);
      clearActiveGame();
      setWaitingRoomId(null);
      setConfirmLeaveRoom(null);
      const leaveMessage = result.status === "forfeited"
        ? "You left the room. The match was awarded to the remaining player."
        : result.status === "continued_without_replacement"
          ? "You left the room. The staked match continues without a replacement."
          : result.closed
            ? "You left the room; it was closed because no players remained."
            : "You left the practice room.";
      setNotice(leaveMessage);
      try {
        await reloadRooms();
      } catch (error) {
        setNotice(`${leaveMessage} Room list refresh failed: ${error.message}`);
      }
    } catch (error) {
      setNotice(`Could not leave the practice room: ${error.message}`);
      setConfirmLeaveRoom((current) => (
        current ? { ...current, error: error.message } : current
      ));
    } finally {
      setGameActionPending(false);
    }
  }

  async function deletePracticeRoomFromList(roomToDelete) {
    const { id: roomId, name: roomNameToDelete } = roomToDelete;
    setDeletingRoomId(roomId);
    setNotice("");
    try {
      await api.deletePracticeRoom(session.token, roomId);
      setConfirmDeleteRoom(null);
      setRooms((currentRooms) => currentRooms.filter((room) => room.id !== roomId));
      const deleteMessage = `Practice room "${roomNameToDelete}" deleted.`;
      setNotice(deleteMessage);
      try {
        await reloadRooms();
      } catch (error) {
        setNotice(`${deleteMessage} Room list refresh failed: ${error.message}`);
      }
    } catch (error) {
      setNotice(`Could not delete the practice room: ${error.message}`);
      setConfirmDeleteRoom((current) => (
        current?.id === roomId ? { ...current, error: error.message } : current
      ));
    } finally {
      setDeletingRoomId(null);
    }
  }

  function requestRoomDeletion(room) {
    if (room.game_status === "active" || !room.viewer_is_host || deletingRoomId !== null) {
      return;
    }
    setConfirmDeleteRoom({ id: room.id, name: room.name, error: "" });
  }

  function requestRoomLeave(roomId) {
    if (!roomId || gameActionPending) return;
    const room = rooms.find((candidate) => candidate.id === roomId);
    setConfirmLeaveRoom({
      roomId,
      stakeKobo: activeGame?.room_id === roomId
        ? activeGame.room_round?.stake_kobo || 0
        : room?.stake_kobo || 0,
      playerCount: activeGame?.room_id === roomId
        ? activeGame.room_round?.players.length || 0
        : room?.players || 0,
      error: "",
    });
  }

  function enterWaitingRoom(roomId) {
    openPracticeRooms();
    setWaitingRoomId(roomId);
  }

  function closeWaitingRoom() {
    setWaitingRoomId(null);
  }

  function openPracticeRooms(event) {
    if (event) event.preventDefault();
    setPracticeRoomsFocused(true);
    setVirtualGamesFocused(false);
    setAdminWorkspaceFocused(false);
    window.history.replaceState(
      {},
      "",
      `${window.location.pathname}${window.location.search}#practice-rooms`,
    );
  }

  function closePracticeRooms() {
    setPracticeRoomsFocused(false);
    window.history.replaceState(
      {},
      "",
      `${window.location.pathname}${window.location.search}`,
    );
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function openVirtualGames(event) {
    event.preventDefault();
    setVirtualGamesFocused(true);
    setPracticeRoomsFocused(false);
    setAdminWorkspaceFocused(false);
    window.history.replaceState(
      {},
      "",
      `${window.location.pathname}${window.location.search}#predictions`,
    );
  }

  function closeVirtualGames() {
    setVirtualGamesFocused(false);
    window.history.replaceState(
      {},
      "",
      `${window.location.pathname}${window.location.search}`,
    );
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function openAdminWorkspace(event) {
    if (event) event.preventDefault();
    if (session?.role !== "admin") return;
    setAdminWorkspaceFocused(true);
    setPracticeRoomsFocused(false);
    setVirtualGamesFocused(false);
    window.history.replaceState(
      {},
      "",
      `${window.location.pathname}${window.location.search}#admin`,
    );
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function closeAdminWorkspace() {
    setAdminWorkspaceFocused(false);
    window.history.replaceState(
      {},
      "",
      `${window.location.pathname}${window.location.search}`,
    );
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function openInvitationCenter() {
    setInvitationCenterOpen(true);
    reloadInvitations().catch(() => {});
  }

  function closeInvitationCenter() {
    setInvitationCenterOpen(false);
  }

  async function createRoom(e) {
    e.preventDefault();
    setNotice("");
    const stakeKobo = gameId === "football" ? 0 : nairaToKobo(roomStake);
    if (!Number.isInteger(stakeKobo) || stakeKobo < 0 || (stakeKobo > 0 && stakeKobo < 100)) {
      setNotice("Enter 0 for a free room or a stake of at least NGN 1.00 per player.");
      return;
    }
    setCreatingRoom(true);
    try {
      const room = await api.createPracticeRoom(session.token, {
        game_id: gameId,
        name: roomName,
        max_players: maxPlayers,
        stake_kobo: stakeKobo,
        is_public: roomIsPublic,
        whot_rules: gameId === "whot" ? whotRoomRules : undefined,
      });
      setRoomName("");
      setRoomStake("0");
      setRoomIsPublic(false);
      setWhotRoomRules({
        pick_2: true,
        pick_5: true,
        include_whot_20: true,
      });
      setRoomSearch("");
      setRoomAvailabilityFilter("all");
      setRoomGameFilter(gameId);
      setSelectedGameFilter(gameId);
      await reloadRooms();
      enterWaitingRoom(room.id);
      setNotice(
        `Practice room "${room.name}" created. You are in the waiting room; invite players or keep it open while they join.`,
      );
    } catch (err) {
      setNotice(err.message);
    } finally {
      setCreatingRoom(false);
    }
  }

  async function saveRoomStake(e, room) {
    e.preventDefault();
    const stakeInput = roomStakeEdits[room.id] ?? (room.stake_kobo / 100).toFixed(2);
    const stakeKobo = nairaToKobo(stakeInput);
    if (
      !stakeInput.trim()
      || !Number.isInteger(stakeKobo)
      || stakeKobo < 0
      || stakeKobo > 50_000_000
      || (stakeKobo > 0 && stakeKobo < 100)
    ) {
      setNotice("Enter 0 for a free room or a stake of at least NGN 1.00 per player, up to NGN 500,000.");
      return;
    }

    setSavingRoomStake(room.id);
    setNotice("");
    try {
      const updatedRoom = await api.updatePracticeRoomStake(
        session.token,
        room.id,
        stakeKobo,
      );
      setRooms((currentRooms) => currentRooms.map((currentRoom) => (
        currentRoom.id === room.id
          ? { ...currentRoom, stake_kobo: updatedRoom.stake_kobo }
          : currentRoom
      )));
      setRoomStakeEdits((currentEdits) => ({
        ...currentEdits,
        [room.id]: (updatedRoom.stake_kobo / 100).toFixed(2),
      }));
      try {
        await reloadRooms();
        setNotice(`Room stake updated to ${formatNaira(updatedRoom.stake_kobo)} per player.`);
      } catch (error) {
        setNotice(`Stake updated, but the room list could not be refreshed: ${error.message}`);
      }
    } catch (error) {
      setNotice(error.message);
    } finally {
      setSavingRoomStake(null);
    }
  }

  async function saveWaitingWhotRules(event) {
    event.preventDefault();
    if (!waitingRoom || !waitingWhotRulesDraft) return;
    setGameActionPending(true);
    setNotice("");
    try {
      const result = await api.updatePracticeRoomWhotRules(
        session.token,
        waitingRoom.id,
        waitingWhotRulesDraft,
      );
      await reloadRooms();
      if (result.game_started) {
        await openGame(waitingRoom);
      } else if (result.approval_required) {
        setNotice("Whot rules updated. All players must agree before the game starts.");
      } else {
        setNotice("Default Whot rules are ready. The game starts when another player joins.");
      }
    } catch (error) {
      setNotice(error.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function approveWaitingWhotRules() {
    if (!waitingRoom) return;
    setGameActionPending(true);
    setNotice("");
    try {
      const result = await api.approvePracticeRoomWhotRules(
        session.token,
        waitingRoom.id,
      );
      await reloadRooms();
      if (result.game_started) {
        await openGame(waitingRoom);
      } else {
        setNotice("You agreed to the Whot rules. Waiting for the other players.");
      }
    } catch (error) {
      setNotice(error.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function joinRoom(room) {
    if (
      room.stake_kobo > 0
      && !window.confirm(
        `This room stakes ${formatNaira(room.stake_kobo)} per player. Your stake is held when the game starts. Join?`,
      )
    ) return;
    setBusyRoom(room.id);
    setNotice("");
    try {
      const result = await api.joinPracticeRoom(session.token, room.id);
      await reloadRooms();
      if (result.game_started) {
        await openGame(room);
      } else {
        enterWaitingRoom(room.id);
        setNotice(`You joined "${room.name}" (${result.players}/${result.max_players} players).`);
      }
    } catch (err) {
      setNotice(err.message);
    } finally {
      setBusyRoom(null);
    }
  }

  async function acceptRoomInvite(invitation) {
    if (
      invitation.stake_kobo > 0
      && !window.confirm(
        `This room stakes ${formatNaira(invitation.stake_kobo)} per player. Your stake is held when the game starts. Join?`,
      )
    ) return;
    setBusyInvitation(invitation.id);
    setNotice("");
    try {
      const result = await api.acceptRoomInvitation(session.token, invitation.id);
      await Promise.all([reloadRooms(), reloadInvitations()]);
      if (result.game_started) {
        await openGame({ id: invitation.room_id, name: invitation.room_name });
      } else {
        enterWaitingRoom(invitation.room_id);
        setNotice(
          `You joined "${invitation.room_name}" (${result.players}/${result.max_players}). Waiting for players.`,
        );
      }
    } catch (error) {
      setNotice(`Could not join the invited room: ${error.message}`);
    } finally {
      setBusyInvitation(null);
    }
  }

  async function declineRoomInvite(invitationId) {
    setBusyInvitation(invitationId);
    setNotice("");
    try {
      await api.declineRoomInvitation(session.token, invitationId);
      await reloadInvitations();
      setNotice("Room invitation declined.");
    } catch (error) {
      setNotice(`Could not decline the invitation: ${error.message}`);
    } finally {
      setBusyInvitation(null);
    }
  }

  function chooseSquare(x, y) {
    if (!activeGame || !activeGame.viewer.is_turn || gameActionPending) return;
    const move = selectedSquare && activeGame.legal_moves.find(
      (candidate) =>
        candidate.from_x === selectedSquare.x &&
        candidate.from_y === selectedSquare.y &&
        candidate.to_x === x &&
        candidate.to_y === y
    );
    if (move) {
      setSelectedSquare(null);
      setPendingSquare({ x, y });
      setGameActionPending(true);
      return api.submitDraughtsMove(session.token, activeGame.room_id, move)
        .then((game) => {
          setActiveGame(game);
          setGameApiError("");
        })
        .catch((err) => setGameApiError(err.message))
        .finally(() => {
          setPendingSquare(null);
          setGameActionPending(false);
        });
    }
    const piece = activeGame.state.board[y][x];
    const ownPiece = activeGame.viewer.side === "red"
      ? piece === "r" || piece === "R"
      : piece === "b" || piece === "B";
    const canMovePiece = activeGame.legal_moves.some(
      (candidate) => candidate.from_x === x && candidate.from_y === y
    );
    setSelectedSquare(ownPiece && canMovePiece ? { x, y } : null);
  }

  function chooseChessSquare(x, y) {
    if (!activeGame || !activeGame.viewer.is_turn || gameActionPending) return;
    const targetMoves = selectedSquare && activeGame.legal_moves.filter(
      (move) => move.from_x === selectedSquare.x
        && move.from_y === selectedSquare.y
        && move.to_x === x
        && move.to_y === y,
    );
    if (targetMoves?.length) {
      const move = targetMoves.find((candidate) => candidate.uci.endsWith("q")) || targetMoves[0];
      setSelectedSquare(null);
      setPendingSquare({ x, y });
      setGameActionPending(true);
      return api.submitChessMove(session.token, activeGame.room_id, move.uci)
        .then((game) => {
          setActiveGame(game);
          setGameApiError("");
        })
        .catch((err) => setGameApiError(err.message))
        .finally(() => {
          setPendingSquare(null);
          setGameActionPending(false);
        });
    }

    const canMovePiece = activeGame.legal_moves.some(
      (move) => move.from_x === x && move.from_y === y,
    );
    setSelectedSquare(canMovePiece ? { x, y } : null);
  }

  async function rollLudo() {
    setGameActionPending(true);
    setNotice("");
    setGameApiError("");
    try {
      setActiveGame(await api.rollLudoDie(session.token, activeGame.room_id));
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function moveLudoToken(tokenIndex, dieIndex) {
    setGameActionPending(true);
    setNotice("");
    setGameApiError("");
    try {
      setActiveGame(await api.moveLudoToken(
        session.token,
        activeGame.room_id,
        tokenIndex,
        dieIndex,
      ));
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function takeGolfShot(shot) {
    setGameActionPending(true);
    setNotice("");
    setGameApiError("");
    try {
      setActiveGame(await api.submitGolfShot(session.token, activeGame.room_id, shot));
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function submitPoloScore(goals) {
    setGameActionPending(true);
    setNotice("");
    setGameApiError("");
    try {
      setActiveGame(await api.submitPoloScore(session.token, activeGame.room_id, goals));
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function submitSnookerFrameScore(breakPoints) {
    setGameActionPending(true);
    setNotice("");
    setGameApiError("");
    try {
      setActiveGame(await api.submitSnookerFrameScore(
        session.token,
        activeGame.room_id,
        breakPoints,
      ));
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function takeSnookerShot(shot) {
    setGameActionPending(true);
    setNotice("");
    setGameApiError("");
    try {
      setActiveGame(await api.submitSnookerShot(
        session.token,
        activeGame.room_id,
        shot,
      ));
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function startSnookerTableMatch() {
    if (!activeGame) return;
    if (!window.confirm(
      "Start a new table-based Snooker match in this room? The current scorecard match will end, but its event history will be retained.",
    )) return;
    setGameActionPending(true);
    setNotice("");
    setGameApiError("");
    try {
      setActiveGame(await api.startSnookerTableMatch(
        session.token,
        activeGame.room_id,
      ));
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function playWhotCard(cardId, chosenSuit) {
    setGameActionPending(true);
    setNotice("");
    setGameApiError("");
    try {
      setActiveGame(await api.playWhotCard(
        session.token,
        activeGame.room_id,
        cardId,
        chosenSuit,
      ));
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function drawWhotCard() {
    setGameActionPending(true);
    setNotice("");
    setGameApiError("");
    try {
      setActiveGame(await api.drawWhotCard(session.token, activeGame.room_id));
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function requestPracticeGameRestart(gameId = selectedRestartGameId) {
    if (!activeGame) return;
    setGameActionPending(true);
    setNotice("");
    setGameApiError("");
    try {
      setActiveGame(await api.requestPracticeGameRestart(
        session.token,
        activeGame.room_id,
        activeGame.room_round?.viewer_is_host ? gameId : undefined,
      ));
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameActionPending(false);
    }
  }

  async function refreshActiveGame() {
    if (!activeGame || !session) return;
    setGameRefreshPending(true);
    try {
      const latest = await api.getPracticeGame(session.token, activeGame.room_id);
      applyRoomGameUpdate(latest);
      setGameApiError("");
    } catch (err) {
      setGameApiError(err.message);
    } finally {
      setGameRefreshPending(false);
    }
  }

  function exitActiveGameView() {
    clearResumeContext(session?.username);
    clearActiveGame();
    setSelectedSquare(null);
  }

  const playerOptions = ["draughts", "chess", "polo", "snooker", "football"].includes(gameId)
    ? [2]
    : [2, 3, 4];
  const selectedGame = games.find((game) => game.id === selectedGameFilter);
  const canInviteReplacement = Boolean(
    activeGame?.room_round?.viewer_is_host
    && (
      activeGame.status === "finished"
      || (activeGame.status === "active" && activeGame.room_round.stake_kobo === 0)
    ),
  );
  const replacementInviteKey = activeGame
    ? `${activeGame.room_id}:${activeGame.room_round?.round_number || 1}:${activeGame.status}`
    : "";
  const replacementInviteDismissed = dismissedReplacementInviteKey === replacementInviteKey;
  const filteredRooms = filterRooms(rooms, {
    search: roomSearch,
    gameId: roomGameFilter,
    availability: roomAvailabilityFilter,
  });
  const sortedGames = [...games].sort((first, second) =>
    first.name.localeCompare(second.name, undefined, { sensitivity: "base" }),
  );
  const activeGameName = activeGame
    ? games.find((game) => game.id === activeGame.game_id)?.name || activeGame.game_id
    : "";
  const expectedRestartMode = activeGame?.status === "finished"
    ? "play_again"
    : "stop_and_restart";
  const restartGameOptions = getRestartGameOptions(activeGame);
  const pendingRestartVote = activeGame?.room_round?.restart_vote;
  const restartVote = pendingRestartVote?.mode === expectedRestartMode
    && (activeGame.status !== "active" || pendingRestartVote.next_game_id !== activeGame.game_id)
    ? pendingRestartVote
    : null;
  const defaultRestartGameId = activeGame?.status === "active"
    ? restartGameOptions[0]
    : activeGame?.game_id;
  const restartGameId = restartGameOptions.includes(selectedRestartGameId)
    ? selectedRestartGameId
    : restartGameOptions.includes(restartVote?.next_game_id)
      ? restartVote.next_game_id
      : restartGameOptions.includes(defaultRestartGameId)
        ? defaultRestartGameId
        : restartGameOptions[0] || "";
  const restartGameName = games.find((game) => game.id === restartGameId)?.name
    || restartGameId;
  const restartLabel = activeGame?.status === "finished"
    ? `Play again as ${restartGameName}`
    : `Stop and restart as ${restartGameName}`;
  const restartButtonLabel = restartVote?.viewer_approved
    ? `Waiting for players (${restartVote.approved_player_count}/${restartVote.required_player_count})`
    : restartVote?.approved_player_count
      ? `${restartLabel} (${restartVote.approved_player_count}/${restartVote.required_player_count})`
      : restartLabel;
  const draughtsCaptureMoves = activeGame?.game_id === "draughts"
    ? activeGame.legal_moves.filter((move) => move.capture_x != null)
    : [];
  const hasMandatoryDraughtsCapture = Boolean(
    activeGame?.game_id === "draughts"
    && activeGame.status === "active"
    && activeGame.viewer.is_turn
    && draughtsCaptureMoves.length,
  );
  const draughtsCaptureSourceKeys = new Set(
    draughtsCaptureMoves.map((move) => `${move.from_x},${move.from_y}`),
  );
  const selectedDraughtsCaptureSource = selectedSquare
    && draughtsCaptureSourceKeys.has(`${selectedSquare.x},${selectedSquare.y}`);

  function scrollToSection(sectionId) {
    document.getElementById(sectionId)?.scrollIntoView({ behavior: "smooth" });
  }

  function requestAuthenticationForRooms() {
    setStartRoomsAfterAuth(true);
    setToastMessage("Please log in or create an account to play.");
    if (authRedirectTimer.current !== null) {
      window.clearTimeout(authRedirectTimer.current);
    }
    authRedirectTimer.current = window.setTimeout(() => {
      authRedirectTimer.current = null;
      setToastMessage("");
      setMode((currentMode) => currentMode || "signup");
      window.setTimeout(() => {
        document.querySelector(".auth")?.scrollIntoView({
          behavior: "smooth",
          block: "center",
        });
      }, 0);
    }, 1800);
  }

  function openProfile() {
    if (!session) {
      setMode("login");
      return;
    }
    setProfileOpen(true);
    window.setTimeout(() => scrollToSection("player-profile"), 0);
  }

  function selectGame(game) {
    if (!game.playable) {
      setNotice(`${game.name} is coming soon.`);
      return;
    }
    setGameId(game.id);
    setMaxPlayers(2);
    if (game.id === "football") setRoomStake("0");
    setSelectedGameFilter(game.id);
    setRoomGameFilter(game.id);
    setShowSelectedGameOptions(true);
    setNotice(
      session
        ? `${game.name} selected. Create a room or join an open room below.`
        : "",
    );
  }

  function playSelectedGameWithOthers() {
    setShowSelectedGameOptions(false);
    if (!session) {
      requestAuthenticationForRooms();
      return;
    }
    openPracticeRooms();
  }

  function openSoloGame(selectedGameId) {
    setShowSelectedGameOptions(false);
    setSoloGameId(selectedGameId);
    setSoloGameGuest(!session);
    if (session) {
      saveResumeContext(session.username, { kind: "solo", gameId: selectedGameId });
    }
    setSoloGameOpen(true);
  }

  function takeBreak() {
    clearResumeContext(session?.username);
    clearActiveGame();
    setSelectedSquare(null);
    setNextReminderSeconds(activeSeconds + 10 * 60);
    setNotice("Game view closed for your break; you can return to the room whenever you’re ready.");
  }

  function quitSoloGame() {
    clearResumeContext(session?.username);
    setSoloGameOpen(false);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function logOut() {
    try {
      await api.logout(session?.token);
    } catch (err) {
      setNotice(`Could not log out: ${err.message}`);
      return;
    }
    setSession(null);
    setAdminWorkspaceFocused(false);
    setProfileSummary(null);
    setProfileOpen(false);
    setNotice("");
    clearResumeContext(session?.username);
    clearActiveGame();
    setSoloGameOpen(false);
  }

  const profileDisplayName = profileSummary?.user.display_name || session?.display_name || session?.username || "";
  const profileInitials = profileDisplayName
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0].toUpperCase())
    .join("");

  return (
    <div id="home" className={`page${showSelectedGameOptions && selectedGame ? " has-mobile-game-options" : ""}${gameFocus ? " game-focus" : ""}${roomFocus ? " room-focus" : ""}${practiceRoomsFocus ? " practice-rooms-focus" : ""}${predictionFocus ? " prediction-focus" : ""}${adminFocus ? " admin-focus" : ""}`}>
      <ControllerNavigation disabled={Boolean(soloGameOpen || activeGame)} />
      <nav className="site-nav">
        <a className="logo" href="#home" aria-label="AusPlay home">
          <img src="/GoldenAusPlay%20AppLogo.png" alt="AusPlay" />
        </a>
        <div className="primary-nav" aria-label="Main navigation">
          <a className="nav-anchor" href="#home">Home</a>
          <a className="nav-anchor" href="#games">Games</a>
          <a className="nav-anchor" href="#practice-rooms" onClick={openPracticeRooms}>Practice Rooms</a>
          <a className="nav-anchor" href="#predictions" onClick={openVirtualGames}>Virtual Games</a>
          {session?.role === "admin" && (
            <a className="nav-anchor" href="#admin" onClick={openAdminWorkspace}>Administration</a>
          )}
        </div>
        <div className="nav-links">
          {session ? (
            <>
              <ActionButton
                className="profile-menu-button"
                aria-expanded={profileOpen}
                aria-controls="player-profile"
                aria-label={`View ${session.username}'s profile and game history`}
                onClick={openProfile}
              >
                <span className="avatar avatar-small" aria-hidden="true">{profileInitials || "A"}</span>
                <span>{profileDisplayName}</span>
              </ActionButton>
              <RoomInvitationBell
                unreadCount={unreadInvitations.length}
                error={Boolean(notificationError)}
                isOpen={invitationModalOpen}
                onClick={openInvitationCenter}
              />
              <ActionButton className="link" onClick={logOut}>
                Log out
              </ActionButton>
            </>
          ) : (
            <>
              <ActionButton className="link" onClick={() => setMode("login")}>Log in</ActionButton>
              <ActionButton className="btn" onClick={() => setMode("signup")}>Sign up</ActionButton>
            </>
          )}
        </div>
      </nav>
      <nav className={`mobile-bottom-nav${session?.role === "admin" ? " has-admin-link" : ""}`} aria-label="Mobile navigation">
        <a href="#home" aria-label="Home">
          <NavigationIcon name="home" />
          <small>Home</small>
        </a>
        <a href="#games" aria-label="Games">
          <NavigationIcon name="games" />
          <small>Games</small>
        </a>
        <button type="button" onClick={playSelectedGameWithOthers} aria-label="Play">
          <NavigationIcon name="play" />
          <small>Play</small>
        </button>
        <a href="#predictions" aria-label="Virtual Games" onClick={openVirtualGames}>
          <NavigationIcon name="predict" />
          <small>Virtual</small>
        </a>
        {session?.role === "admin" && (
          <a href="#admin" aria-label="Administration" onClick={openAdminWorkspace}>
            <NavigationIcon name="admin" />
            <small>Admin</small>
          </a>
        )}
        <button type="button" onClick={openProfile} aria-label="Profile">
          <NavigationIcon name="profile" />
          <small>Profile</small>
        </button>
      </nav>
      {session && (gameFocus || roomFocus || practiceRoomsFocus || predictionFocus || adminFocus) && (
        <RoomInvitationBell
          unreadCount={unreadInvitations.length}
          error={Boolean(notificationError)}
          isOpen={invitationModalOpen}
          onClick={openInvitationCenter}
          className="room-invitation-bell-floating"
        />
      )}

      {toastMessage && (
        <div className="toast-notification" role="status" aria-live="polite" aria-atomic="true">
          {toastMessage}
        </div>
      )}
      {mode && !session ? (
        <AuthForm
          mode={mode}
          onDone={(s) => {
            setSession({ ...s, role: s.role || "player" });
            setMode(null);
            if (mode === "signup" && s.email_verification_sent) {
              setNotice("Account created. Check your email to verify it and enable account recovery.");
            } else if (mode === "signup") {
              setNotice("Account created. Add or verify an email in your profile later to enable account recovery.");
            }
          }}
          onModeChange={setMode}
        />
      ) : (
        <header className="hero">
          <p className="eyebrow">PLAY FAIR. PLAY TOGETHER.</p>
          <h1>Your next match<br />starts here.</h1>
          <p>Challenge friends, meet new players, and enjoy free practice games.</p>
          <div className="hero-actions">
            <ActionButton className="btn big" onClick={() => scrollToSection("games")}>
              Play Now
            </ActionButton>
            <ActionButton className="btn-secondary" onClick={playSelectedGameWithOthers}>
              Play with Friends
            </ActionButton>
            <ActionButton className="link hero-link" onClick={openPracticeRooms}>
              Browse Practice Rooms
            </ActionButton>
          </div>
        </header>
      )}

      <section className="games-section" id="games">
        <div className="section-heading">
          <div>
            <p className="eyebrow">CHOOSE YOUR GAME</p>
            <h2>Games</h2>
          </div>
          <p className="section-note">Choose a free practice room or one with an optional NGN stake.</p>
        </div>
        <div className="grid">
          {sortedGames.map((g) => (
            <article
              className={`card game-card${g.playable ? " selectable" : ""}${selectedGameFilter === g.id ? " selected" : ""}`}
              key={g.id}
              aria-label={`${g.name}${g.id === "football"
                ? ", choose computer or online room"
                : g.soloOnly
                  ? ", solo practice"
                  : g.playable
                    ? `, ${g.players} players`
                    : ", coming soon"}`}
            >
              <div className="game-card-art" aria-hidden="true">
                {GAME_ARTWORK[g.id] ? (
                  <img src={GAME_ARTWORK[g.id]} alt="" loading="lazy" decoding="async" />
                ) : (
                  <span className="game-card-art-fallback">{g.name.slice(0, 1)}</span>
                )}
              </div>
              <span className={`game-availability ${g.playable ? "ready" : ""}`}>
                {g.id === "football"
                  ? "11-a-side · choose your mode"
                  : g.soloOnly
                    ? "Solo practice"
                    : g.playable
                      ? "Playable now"
                      : "Coming soon"}
              </span>
              <div className="game-card-copy">
                <h3>{g.name}</h3>
                <span className="game-player-count">
                  {g.id === "football"
                    ? "11 players per team · vs computer or online"
                    : g.soloOnly
                      ? "Solo practice"
                      : g.playable
                        ? `${g.players} players`
                        : "Not playable yet"}
                </span>
                <p>{g.description || GAME_DESCRIPTIONS[g.id] || "Explore this practice game."}</p>
              </div>
              <ActionButton
                className={g.playable ? "game-card-action" : "game-card-action unavailable"}
                onClick={g.playable ? () => (
                  g.soloOnly ? openSoloGame(g.id) : selectGame(g)
                ) : undefined}
                disabled={!g.playable}
              >
                {g.id === "football"
                  ? "Choose Football mode"
                  : g.soloOnly
                    ? "Play solo"
                    : g.playable
                      ? "Play"
                      : "Coming soon"}
              </ActionButton>
            </article>
          ))}
        </div>
        {selectedGame && showSelectedGameOptions && (
          <div className="selected-game-options">
            <div>
              <p className="eyebrow">
                {selectedGame.id === "football"
                  ? "CHOOSE FOOTBALL MODE"
                  : `PLAY ${selectedGame.name.toUpperCase()}`}
              </p>
              <p>
                {selectedGame.id === "football"
                  ? "Play a quick match against the computer or create/join a free online room."
                  : "Choose how you want to play this game."}
              </p>
            </div>
            <div className="selected-game-buttons">
              {selectedGame.id === "football" ? (
                <>
                  <ActionButton
                    className="btn"
                    onClick={() => openSoloGame("football")}
                  >
                    Play vs computer
                  </ActionButton>
                  <ActionButton className="btn" onClick={playSelectedGameWithOthers}>
                    Create or join online room
                  </ActionButton>
                </>
              ) : (
                <>
                  <ActionButton className="btn" onClick={playSelectedGameWithOthers}>
                    Play with others
                  </ActionButton>
                  <ActionButton className="btn" onClick={() => openSoloGame(selectedGame.id)}>
                    Play {selectedGame.name} solo vs computer
                  </ActionButton>
                </>
              )}
            </div>
          </div>
        )}
      </section>

      {session && (
        <section className="dashboard-section" aria-label="Player progress">
          {profileSummaryLoading && !profileSummary ? (
            <p className="login-prompt" role="status">Loading your player summary...</p>
          ) : profileSummaryError && !profileSummary ? (
            <div className="dashboard-error">
              <p role="alert">Could not load your match summary: {profileSummaryError}</p>
              <ActionButton className="link" onClick={() => {
                setProfileSummaryError("");
                setProfileSummaryLoading(true);
                api.getPlayerProfile(session.token)
                  .then(setProfileSummary)
                  .catch((error) => setProfileSummaryError(error.message))
                  .finally(() => setProfileSummaryLoading(false));
              }}>
                Retry
              </ActionButton>
            </div>
          ) : profileSummary ? (
            <div className="dashboard-panel">
              <div className="dashboard-heading">
                <div className="dashboard-player">
                  <span className="avatar" aria-hidden="true">{profileInitials || "A"}</span>
                  <div>
                    <p className="eyebrow">YOUR PROGRESS</p>
                    <h2>Welcome back, {profileDisplayName}</h2>
                  </div>
                </div>
                <ActionButton className="link" onClick={openProfile}>View profile</ActionButton>
              </div>
              <div className="dashboard-stats">
                {[
                  ["Matches", profileSummary.stats.played],
                  ["Wins", profileSummary.stats.wins],
                  ["Draws", profileSummary.stats.draws],
                  ["Losses", profileSummary.stats.losses],
                  ["Win rate", `${profileSummary.stats.win_rate}%`],
                ].map(([label, value]) => (
                  <div className="dashboard-stat" key={label}>
                    <strong>{value}</strong>
                    <span>{label}</span>
                  </div>
                ))}
              </div>
              {profileSummary.recent_matches.length > 0 && (
                <div className="dashboard-recent">
                  <div className="dashboard-recent-heading">
                    <h3>Recently played</h3>
                    <ActionButton className="link" onClick={openProfile}>All results</ActionButton>
                  </div>
                  <div className="recent-match-grid">
                    {profileSummary.recent_matches.slice(0, 3).map((match) => (
                      <article className="recent-match-card" key={match.room_id}>
                        <div className="recent-match-art">
                          <img
                            src={GAME_ARTWORK[match.game_id]}
                            alt=""
                            loading="lazy"
                            decoding="async"
                          />
                        </div>
                        <div className="recent-match-info">
                          <strong>{match.game_name}</strong>
                          <span>{match.opponents.length ? match.opponents.join(", ") : "Practice match"}</span>
                        </div>
                        <span className={`profile-result ${match.result}`}>{match.result}</span>
                        <time dateTime={match.completed_at}>
                          {new Date(match.completed_at).toLocaleDateString()}
                        </time>
                      </article>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : null}
        </section>
      )}

      {soloGameOpen && (
        <ErrorBoundary
          key={`solo-${soloGameGuest ? "guest" : session?.username}-${soloGameId}`}
          onExit={quitSoloGame}
        >
          {soloGameId === "football" || soloGameId === "penalty-shootout" ? (
            <FootballGame
              playerName={
                soloGameGuest
                  ? "Guest"
                  : session?.display_name || session?.username || "Player"
              }
              onClose={quitSoloGame}
            />
          ) : soloGameId === "draughts" ? (
            <SoloDraughts
              token={session?.token || ""}
              username={soloGameGuest ? "Guest" : session?.username || "Player"}
              displayName={soloGameGuest ? "Guest" : session?.display_name || session?.username}
              rulebook={rulebooks.draughts}
              onClose={quitSoloGame}
              isGuest={soloGameGuest}
            />
          ) : (
            <SoloGame
              key={`${soloGameGuest ? "guest" : session?.username}:${soloGameId}`}
              token={session?.token || ""}
              gameId={soloGameId}
              username={soloGameGuest ? "Guest" : session?.username || "Player"}
              rulebook={rulebooks[soloGameId]}
              onClose={quitSoloGame}
              isGuest={soloGameGuest}
            />
          )}
        </ErrorBoundary>
      )}

      {notice && (
        <div
          className={`${gameFocus || roomFocus || practiceRoomsFocus ? "toast-notification" : "notice"} dismissible-notice`}
          role="status"
          aria-live="polite"
        >
          <span>{notice}</span>
          <button
            className="notice-dismiss"
            type="button"
            aria-label="Dismiss message"
            onClick={() => setNotice("")}
          >
            ×
          </button>
        </div>
      )}

      {session && profileOpen && (
        <PlayerProfile
          token={session.token}
          initialProfile={profileSummary}
          initialProfileLoading={profileSummaryLoading}
          onProfileChange={setProfileSummary}
        />
      )}

      {session && (
        <ResponsiblePlaySettings
          token={session.token}
          reminderMinutes={breakReminderMinutes}
          onReminderChange={setBreakReminderMinutes}
          onNotice={setNotice}
        />
      )}
      {session && breakReminderMinutes > 0 && activeSeconds >= nextReminderSeconds && (
        <div className="break-reminder" role="alert">
          <strong>Time for a break?</strong>
          <p>You’ve been playing for a while. A short break is always okay.</p>
          <div className="queue-actions">
            <ActionButton className="btn" onClick={takeBreak}>Close game view and take a break</ActionButton>
            <ActionButton
              className="link"
              onClick={() => setNextReminderSeconds(activeSeconds + 15 * 60)}
            >
              Remind me in 15 minutes
            </ActionButton>
          </div>
        </div>
      )}

      {session && session.role !== "admin" && (
        <HostWorkspace
          session={session}
          application={hostApplication}
          applicationLoading={hostApplicationLoading}
          onApplicationChange={setHostApplication}
          onRoleChange={setSession}
          onNotice={setNotice}
        />
      )}
      {session?.role === "admin" && adminFocus && (
        <AdminWorkspace
          session={session}
          onCloseFocus={closeAdminWorkspace}
          onRulebooksChange={setRulebooks}
          onNotice={setNotice}
        />
      )}

      <VirtualGamesWorkspace
        session={session}
        games={games}
        onLogin={() => setMode("signup")}
        isFocused={predictionFocus}
        onCloseFocus={closeVirtualGames}
      />

      <section className="rooms-section" id="practice-rooms">
        <div className="section-heading">
          <div>
            <p className="eyebrow">PLAY WITH OTHERS</p>
            <h2>Practice rooms</h2>
          </div>
          <div className="room-heading-actions">
            {practiceRoomsFocus && (
              <ActionButton className="link" onClick={closePracticeRooms}>
                Back to home
              </ActionButton>
            )}
            <p className="section-note">Rooms are private unless the host chooses to make one public.</p>
            <ActionButton className="link" onClick={() => reloadRooms().catch((err) => setNotice(err.message))}>
              {roomsLoading ? "Refreshing..." : "Refresh"}
            </ActionButton>
            {roomGameFilter !== "all" && (
              <ActionButton
                className="link"
                onClick={() => {
                  setSelectedGameFilter(null);
                  setRoomGameFilter("all");
                  setShowSelectedGameOptions(false);
                }}
              >
                Clear game filter
              </ActionButton>
            )}
          </div>
        </div>
        {session && roomInvitations.length > 0 && (
          <section className="room-invitations" aria-label="Practice room invitations">
            <div className="room-invitations-heading">
              <h3>Room invitations</h3>
              <span className="room-invitation-count">{roomInvitations.length} active</span>
            </div>
            <RoomInvitationList
              invitations={roomInvitations}
              games={games}
              busyInvitation={busyInvitation}
              readInvitationKeys={readInvitationKeys}
              onAccept={acceptRoomInvite}
              onDecline={declineRoomInvite}
              onMarkRead={markRoomInviteRead}
            />
            <ActionButton className="link" onClick={openInvitationCenter}>
              View all invitations
            </ActionButton>
          </section>
        )}
        {session ? (
          <form className="card room-form" onSubmit={createRoom}>
            <h3>Create a practice room</h3>
            <label>
              Room name
              <input
                value={roomName}
                onChange={(e) => setRoomName(e.target.value)}
                minLength={3}
                maxLength={40}
                placeholder="Friday night game"
                required
              />
            </label>
            <label>
              Game
              <select value={gameId} onChange={(e) => {
                setGameId(e.target.value);
                setMaxPlayers(2);
                if (e.target.value === "football") setRoomStake("0");
                setSelectedGameFilter(e.target.value);
                setRoomGameFilter(e.target.value);
                setShowSelectedGameOptions(false);
              }}>
                {games.filter((game) => game.playable && !game.soloOnly).map((game) => (
                  <option key={game.id} value={game.id}>{game.name}</option>
                ))}
              </select>
            </label>
            {gameId === "whot" && (
              <fieldset className="whot-room-rules">
                <legend>Whot house rules</legend>
                <label>
                  Card 2
                  <select
                    value={whotRoomRules.pick_2 ? "pick" : "normal"}
                    onChange={(event) => setWhotRoomRules((rules) => ({
                      ...rules,
                      pick_2: event.target.value === "pick",
                    }))}
                  >
                    <option value="pick">Pick 2 cards</option>
                    <option value="normal">No pick penalty</option>
                  </select>
                </label>
                <label>
                  Card 5
                  <select
                    value={whotRoomRules.pick_5 ? "pick" : "normal"}
                    onChange={(event) => setWhotRoomRules((rules) => ({
                      ...rules,
                      pick_5: event.target.value === "pick",
                    }))}
                  >
                    <option value="pick">Pick 3 cards</option>
                    <option value="normal">No pick penalty</option>
                  </select>
                </label>
                <label className="room-public-toggle">
                  <input
                    type="checkbox"
                    checked={whotRoomRules.include_whot_20}
                    onChange={(event) => setWhotRoomRules((rules) => ({
                      ...rules,
                      include_whot_20: event.target.checked,
                    }))}
                  />
                  <span>Include the five Whot 20 cards</span>
                </label>
                <p className="section-note">
                  The other players must agree to these rules before the match starts.
                </p>
              </fieldset>
            )}
            <label>
              Max players
              <select value={maxPlayers} onChange={(e) => setMaxPlayers(Number(e.target.value))}>
                {playerOptions.map((count) => <option key={count} value={count}>{count} players</option>)}
              </select>
            </label>
            <label>
              {gameId === "football" ? "Online football is free to play" : "Stake per player (NGN; 0 for free)"}
              <input
                type="number"
                min="0"
                max="500000"
                step="0.01"
                value={roomStake}
                disabled={gameId === "football"}
                onChange={(event) => setRoomStake(event.target.value)}
              />
            </label>
            <label className="room-public-toggle">
              <input
                type="checkbox"
                checked={roomIsPublic}
                onChange={(event) => setRoomIsPublic(event.target.checked)}
              />
              <span>Make this room public so any player can find and join it</span>
            </label>
            <p className="section-note">
              {gameId === "football"
                ? "Online Football is always free. Create a public room or invite one other player; each of you controls a full team."
                : "Private by default. Invite players by username after creating. Default Whot rules start when a second player joins; changing any Whot rule requires everyone to agree. Other matches start when a second player joins. Stakes are reserved when the match starts."}
            </p>
            <ActionButton className="btn" type="submit" loading={creatingRoom}>
              {creatingRoom ? "Creating..." : "Create room"}
            </ActionButton>
          </form>
        ) : (
          <p className="login-prompt">Log in or sign up to create a practice room and join other players.</p>
        )}
        <div className="room-filters" role="group" aria-label="Filter practice rooms">
          <label className="room-search">
            Search rooms
            <input
              type="search"
              value={roomSearch}
              onChange={(event) => setRoomSearch(event.target.value)}
              placeholder="Room name or host"
            />
          </label>
          <label>
            Game
            <select
              value={roomGameFilter}
              onChange={(event) => {
                setRoomGameFilter(event.target.value);
                setSelectedGameFilter(event.target.value === "all" ? null : event.target.value);
              }}
            >
              <option value="all">All games</option>
              {games.filter((game) => game.playable && !game.soloOnly).map((game) => (
                <option key={game.id} value={game.id}>{game.name}</option>
              ))}
            </select>
          </label>
          <label>
            Availability
            <select
              value={roomAvailabilityFilter}
              onChange={(event) => setRoomAvailabilityFilter(event.target.value)}
            >
              <option value="all">All rooms</option>
              <option value="waiting">Waiting for players</option>
              <option value="full">Full</option>
              <option value="in-progress">In progress</option>
              <option value="completed">Completed</option>
            </select>
          </label>
        </div>
        {roomsLoading && rooms.length === 0 && (
          <p className="login-prompt" role="status">Loading practice rooms...</p>
        )}
        {roomsError && (
          <div className="rooms-error">
            <p role="alert">Could not load practice rooms: {roomsError}</p>
            <ActionButton className="link" onClick={() => reloadRooms().catch((err) => setNotice(err.message))}>
              Try again
            </ActionButton>
          </div>
        )}
        {filteredRooms.length ? (
          <div className="grid room-grid">
            {filteredRooms.map((room) => {
              const availability = getRoomAvailability(room);
              const gameName = games.find((game) => game.id === room.game_id)?.name || room.game_id;
              const canEditStake = Boolean(
                session
                && room.viewer_is_host
                && room.game_status === "not_started"
                && room.game_id !== "football",
              );
              return (
                <div
                  className="card room-card"
                  id={`practice-room-${room.id}`}
                  key={room.id}
                >
                  <div className="room-card-heading">
                    <div className="room-card-title">
                      <h3>{room.name}</h3>
                      <p className="room-card-meta">
                        <span>{gameName}</span>
                        <span aria-hidden="true">·</span>
                        <span>@<PlayerProfileLink username={room.host} /></span>
                        <span aria-hidden="true">·</span>
                        <span>{room.is_public ? "Public" : "Private"}</span>
                      </p>
                    </div>
                    <div className="room-card-state">
                      <span className={`room-status ${availability}`}>
                        {ROOM_AVAILABILITY_LABELS[availability]}
                      </span>
                      <span className="room-capacity" aria-label={`${room.players} of ${room.max_players} players`}>
                        <span aria-hidden="true">♟ </span>{room.players}/{room.max_players}
                      </span>
                    </div>
                  </div>
                  {room.stake_kobo > 0 && !canEditStake && (
                    <p className="room-card-stake">
                      {formatNaira(room.stake_kobo)} / player
                    </p>
                  )}
                  {canEditStake && (
                    <form
                      className="room-stake-editor"
                      onSubmit={(event) => saveRoomStake(event, room)}
                    >
                      <label htmlFor={`room-stake-${room.id}`}>
                        Stake (NGN, 0 = free)
                        <input
                          id={`room-stake-${room.id}`}
                          type="number"
                          min="0"
                          max="500000"
                          step="0.01"
                          required
                          value={roomStakeEdits[room.id] ?? (room.stake_kobo / 100).toFixed(2)}
                          onChange={(event) => setRoomStakeEdits((currentEdits) => ({
                            ...currentEdits,
                            [room.id]: event.target.value,
                          }))}
                        />
                      </label>
                      <ActionButton
                        className="btn"
                        type="submit"
                        loading={savingRoomStake === room.id}
                        disabled={savingRoomStake !== null && savingRoomStake !== room.id}
                      >
                        Save
                      </ActionButton>
                    </form>
                  )}
                  <div className="room-card-actions">
                    {session && room.viewer_is_seated && (
                      room.game_status === "active" || room.game_status === "finished"
                    ) && (
                      <ActionButton className="btn room-join" onClick={() => openGame(room)}>
                        {room.game_status === "active" ? "Open" : "Result"}
                      </ActionButton>
                    )}
                    {session && availability === "waiting" && !room.viewer_is_seated && (
                      <ActionButton
                        className="btn room-join"
                        onClick={() => joinRoom(room)}
                        disabled={busyRoom === room.id}
                      >
                        {busyRoom === room.id ? "Joining..." : "Join"}
                      </ActionButton>
                    )}
                    {session && room.viewer_is_seated && room.game_status === "not_started" && (
                      <ActionButton
                        className="btn room-join"
                        onClick={() => enterWaitingRoom(room.id)}
                      >
                        Open room
                      </ActionButton>
                    )}
                    {!session && availability === "waiting" && (
                      <p className="room-unavailable">Log in to join.</p>
                    )}
                    {session && (
                      <ActionButton
                        className="link report-toggle"
                        onClick={() => setReportRoomId(reportRoomId === room.id ? null : room.id)}
                      >
                        {reportRoomId === room.id ? "Cancel" : "Report"}
                      </ActionButton>
                    )}
                    {session && room.viewer_is_host && room.game_status !== "active" && (
                      <ActionButton
                        className="link admin-danger"
                        onClick={() => requestRoomDeletion(room)}
                        disabled={deletingRoomId !== null}
                      >
                        Delete
                      </ActionButton>
                    )}
                  </div>
                  {session && reportRoomId === room.id && (
                    <RoomReportForm
                      token={session.token}
                      roomId={room.id}
                      onCancel={() => setReportRoomId(null)}
                      onSubmitted={() => setReportRoomId(null)}
                      onNotice={setNotice}
                    />
                  )}
                </div>
              );
            })}
          </div>
        ) : !roomsLoading && !roomsError ? (
          <p className="empty-state">
            {rooms.length
              ? "No rooms match those filters. Try changing your search or availability."
              : selectedGame
                ? `No ${selectedGame.name} rooms yet. Create one above and invite your friends.`
                : "No practice rooms yet. Start one and invite your friends."}
          </p>
        ) : null}
      </section>

      {invitationModalOpen && (
        <div
          className="room-invitation-modal-backdrop"
          onClick={(event) => {
            if (event.target === event.currentTarget) closeInvitationCenter();
          }}
        >
          <section
            id="room-invitation-dialog"
            className="room-invitation-center"
            role="dialog"
            aria-modal="true"
            aria-labelledby="room-invitation-dialog-title"
            tabIndex={-1}
            ref={invitationDialogRef}
          >
            <div className="room-invitation-center-header">
              <div>
                <p className="eyebrow">PRACTICE ROOMS</p>
                <h2 id="room-invitation-dialog-title">Room invitations</h2>
                <p>Active invitations can be joined until the game starts.</p>
              </div>
              <div className="room-invitation-center-actions">
                {unreadInvitations.length > 0 && (
                  <ActionButton className="link" onClick={markAllRoomInvitationsRead}>
                    Mark all read
                  </ActionButton>
                )}
                <ActionButton className="link" onClick={() => reloadInvitations().catch(() => {})}>
                  Refresh
                </ActionButton>
                <ActionButton className="link" onClick={closeInvitationCenter}>
                  Close
                </ActionButton>
              </div>
            </div>
            {roomInvitationsError && (
              <div className="rooms-error">
                <p role="alert">Could not load room invitations: {roomInvitationsError}</p>
                <ActionButton className="link" onClick={() => reloadInvitations().catch(() => {})}>
                  Try again
                </ActionButton>
              </div>
            )}
            {invitationReadStateError && (
              <div className="rooms-error">
                <p role="alert">{invitationReadStateError}</p>
              </div>
            )}
            {!roomInvitationsLoaded && !roomInvitationsError ? (
              <p className="empty-state" role="status">Loading your invitations...</p>
            ) : roomInvitations.length ? (
              <RoomInvitationList
                invitations={roomInvitations}
                games={games}
                busyInvitation={busyInvitation}
                readInvitationKeys={readInvitationKeys}
                onAccept={acceptRoomInvite}
                onDecline={declineRoomInvite}
                onMarkRead={markRoomInviteRead}
              />
            ) : !roomInvitationsError ? (
              <p className="empty-state">You have no active room invitations.</p>
            ) : null}
          </section>
        </div>
      )}

      {session && waitingRoom && (
        <section className="room-lobby-section" aria-label="Practice room waiting room">
          <div className="room-lobby-header">
            <div>
              <p className="eyebrow">PRACTICE ROOM</p>
              <h1>{waitingRoom.name}</h1>
              <p>
                {games.find((game) => game.id === waitingRoom.game_id)?.name || waitingRoom.game_id}
                {" · Hosted by "}{waitingRoom.host}
              </p>
            </div>
            <ActionButton className="link" onClick={closeWaitingRoom}>
              Back to practice rooms
            </ActionButton>
            <ActionButton
              className="link"
              onClick={() => requestRoomLeave(waitingRoom.id)}
              disabled={gameActionPending}
            >
              Leave room
            </ActionButton>
          </div>
          <div className="card room-lobby-card">
            <div className="room-lobby-status-heading">
              <h2>{waitingRoom.game_status === "not_started" ? "Waiting for players" : "Game ready"}</h2>
              <span>
                {waitingRoom.players} of {waitingRoom.max_players} players
              </span>
            </div>
            <div className="room-lobby-details">
              <span>{waitingRoom.is_public ? "Public room" : "Private room"}</span>
              <span>
                Stake: {waitingRoom.stake_kobo > 0
                  ? `${formatNaira(waitingRoom.stake_kobo)} per player`
                  : "Free"}
              </span>
            </div>
            {waitingRoom.game_status === "not_started" ? (
              <>
                <p className="room-lobby-waiting" role="status">
                  {waitingRoom.game_id === "whot"
                    ? waitingRoom.whot_rules?.approval_required
                      ? "Everyone must agree to the changed Whot rules before the match starts."
                      : "Default Whot rules are ready; the match starts when a second player joins."
                    : waitingRoom.players < waitingRoom.max_players
                      ? "This room is open. Keep this view open while players join."
                      : "The room is full. The game will start shortly."}
                </p>
                {waitingRoom.game_id === "whot"
                  && waitingRoom.whot_rules && (
                    <div className="whot-room-rules room-rules-vote">
                      <h3>Proposed Whot rules</h3>
                      <ul>
                        <li>
                          Card 2: {waitingRoom.whot_rules.pick_2 ? "Pick 2 cards" : "No pick penalty"}
                        </li>
                        <li>
                          Card 5: {waitingRoom.whot_rules.pick_5 ? "Pick 3 cards" : "No pick penalty"}
                        </li>
                        <li>
                          Whot 20 cards: {waitingRoom.whot_rules.include_whot_20 ? "Included" : "Removed"}
                        </li>
                      </ul>
                      {waitingRoom.whot_rules.approval_required && (
                        <p role="status">
                          {waitingRoom.whot_rules.approved_player_count}
                          {" of "}
                          {waitingRoom.whot_rules.required_player_count}
                          {" players have agreed."}
                        </p>
                      )}
                      {waitingRoom.viewer_is_host && waitingWhotRulesDraft && (
                        <form onSubmit={saveWaitingWhotRules}>
                          <label>
                            Card 2
                            <select
                              value={waitingWhotRulesDraft.pick_2 ? "pick" : "normal"}
                              onChange={(event) => setWaitingWhotRulesDraft((rules) => ({
                                ...rules,
                                pick_2: event.target.value === "pick",
                              }))}
                            >
                              <option value="pick">Pick 2 cards</option>
                              <option value="normal">No pick penalty</option>
                            </select>
                          </label>
                          <label>
                            Card 5
                            <select
                              value={waitingWhotRulesDraft.pick_5 ? "pick" : "normal"}
                              onChange={(event) => setWaitingWhotRulesDraft((rules) => ({
                                ...rules,
                                pick_5: event.target.value === "pick",
                              }))}
                            >
                              <option value="pick">Pick 3 cards</option>
                              <option value="normal">No pick penalty</option>
                            </select>
                          </label>
                          <label className="room-public-toggle">
                            <input
                              type="checkbox"
                              checked={waitingWhotRulesDraft.include_whot_20}
                              onChange={(event) => setWaitingWhotRulesDraft((rules) => ({
                                ...rules,
                                include_whot_20: event.target.checked,
                              }))}
                            />
                            <span>Include the five Whot 20 cards</span>
                          </label>
                          <ActionButton
                            className="btn"
                            type="submit"
                            loading={gameActionPending}
                          >
                            Update proposed rules
                          </ActionButton>
                        </form>
                      )}
                      {!waitingRoom.viewer_is_host
                        && waitingRoom.players >= 2
                        && waitingRoom.whot_rules.approval_required && (
                        <ActionButton
                          className="btn"
                          onClick={approveWaitingWhotRules}
                          disabled={
                            gameActionPending
                            || waitingRoom.whot_rules.viewer_approved
                          }
                        >
                          {waitingRoom.whot_rules.viewer_approved
                            ? "You agreed"
                            : "Agree to rules"}
                        </ActionButton>
                      )}
                    </div>
                  )}
                {waitingRoom.viewer_is_host ? (
                  <RoomInvitationForm
                    key={waitingRoom.id}
                    token={session.token}
                    roomId={waitingRoom.id}
                  />
                ) : waitingRoom.game_id !== "whot" || waitingRoom.players < 2 ? (
                  <p className="room-lobby-waiting">
                    The host will start the game when the next player joins.
                  </p>
                ) : null}
              </>
            ) : (
              <>
                <p className="room-lobby-waiting" role="status">
                  {waitingRoom.game_status === "active"
                    ? "The game has started. You can enter the board now."
                    : "This game is complete. Open it to view the result."}
                </p>
                <ActionButton
                  className="btn room-join"
                  onClick={() => openGame(waitingRoom)}
                  loading={gameActionPending}
                >
                  {waitingRoom.game_status === "active" ? "Open game" : "View result"}
                </ActionButton>
              </>
            )}
          </div>
        </section>
      )}

      {activeGame && (
        <ErrorBoundary
          key={`room-${activeGame.room_id}`}
          onExit={exitActiveGameView}
        >
          <section
            id="active-game"
            className="game-section"
            aria-label={`${activeGameName} game`}
          >
          <div className="game-toolbar">
            <div>
              <h2>{activeGameName}</h2>
              <p className={`game-connection ${gameConnectionStatus}`} role="status" aria-live="polite">
                <span aria-hidden="true" />
                {gameConnectionStatus === "connected"
                  ? "Live updates connected"
                  : gameConnectionStatus === "reconnecting"
                    ? "Reconnecting to live updates"
                    : "Connecting to live updates"}
              </p>
            </div>
            <div className="room-actions">
              {activeGame.room_round?.viewer_is_host
                && restartGameOptions.length > 1 && (
                  <label className="restart-game-picker">
                    Next match
                    <select
                      value={restartGameId}
                      onChange={(event) => setSelectedRestartGameId(event.target.value)}
                      disabled={gameActionPending || restartVote?.viewer_approved}
                    >
                      {restartGameOptions.map((candidateId) => (
                        <option key={candidateId} value={candidateId}>
                          {games.find((game) => game.id === candidateId)?.name || candidateId}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
              {restartGameOptions.length > 0 && (
                <ActionButton
                  className="btn"
                  onClick={() => requestPracticeGameRestart(restartGameId)}
                  disabled={
                    gameActionPending
                    || restartVote?.viewer_approved
                    || (!activeGame.room_round?.viewer_is_host && !restartVote)
                    || activeGame.room_round?.replacement_pending
                  }
                  title={activeGame.status === "finished"
                    ? "The room owner chooses the game; all players must agree to play again"
                    : "The room owner chooses the next game; all players must agree to stop and restart"}
                >
                  {restartButtonLabel}
                </ActionButton>
              )}
              {canInviteReplacement && replacementInviteDismissed && (
                <ActionButton
                  className="link"
                  onClick={() => setDismissedReplacementInviteKey("")}
                >
                  {activeGame.status === "active" ? "Invite replacement" : "Invite player"}
                </ActionButton>
              )}
              <ActionButton
                className="btn"
                onClick={() => requestRoomLeave(activeGame.room_id)}
                disabled={gameActionPending}
              >
                Leave room
              </ActionButton>
              <GameHelpButton
                gameId={activeGame.game_id}
                gameName={activeGameName}
                rulebook={rulebooks[activeGame.game_id]}
              />
              <ActionButton
                className="game-icon-button quit-game-button"
                aria-label="Quit game"
                title="Quit game"
                onClick={() => setConfirmQuitGame(true)}
              >
                <GameActionIcon action="quit" />
              </ActionButton>
            </div>
          </div>
          {gameApiError && (
            <div className="game-api-error" role="alert">
              <p>A game request failed: {gameApiError}</p>
              <div className="game-error-actions">
                <ActionButton
                  className="btn-secondary"
                  onClick={() => void refreshActiveGame()}
                  disabled={gameRefreshPending}
                >
                  {gameRefreshPending ? "Refreshing..." : "Refresh game"}
                </ActionButton>
                <ActionButton
                  className="link"
                  onClick={() => window.location.reload()}
                >
                  Reload page
                </ActionButton>
              </div>
            </div>
          )}
          {canInviteReplacement && !replacementInviteDismissed && (
            <div className="room-replacement-invite">
              <div className="room-replacement-invite-heading">
                <p>
                  {activeGame.status === "active"
                    ? "Invite a replacement. They can take the open seat after its player leaves."
                    : "Invite a new player for the next match. Everyone must agree before it starts."}
                </p>
                <button
                  className="link"
                  type="button"
                  onClick={() => setDismissedReplacementInviteKey(replacementInviteKey)}
                >
                  Cancel
                </button>
              </div>
              <RoomInvitationForm
                key={`active-${activeGame.room_id}`}
                token={session.token}
                roomId={activeGame.room_id}
              />
            </div>
          )}
          {activeGame.game_id === "football" ? (
            <FootballGame
              online
              onlineMatch={activeGame.state}
              onlineTeam={activeGame.viewer.side}
              playerName={
                activeGame.player_display_names?.[activeGame.viewer.side]
                || activeGame.players[activeGame.viewer.side]
              }
              opponentName={
                activeGame.player_display_names?.[
                  activeGame.viewer.side === "home" ? "away" : "home"
                ]
                || activeGame.players[
                  activeGame.viewer.side === "home" ? "away" : "home"
                ]
              }
              onOnlineInput={(input) => api.submitFootballInput(
                session.token,
                activeGame.room_id,
                input,
              ).then((updated) => {
                applyRoomGameUpdate(updated);
                setGameApiError("");
                return updated;
              }).catch((error) => {
                setGameApiError(error.message);
                throw error;
              })}
            />
          ) : activeGame.game_id === "snooker" ? (
            activeGame.state.mode === "table" ? (
              <SnookerTable
                game={activeGame}
                onTakeShot={takeSnookerShot}
                actionPending={gameActionPending}
                RotateBoardButton={RotateBoardButton}
              />
            ) : (
              <SnookerScorecard
                game={activeGame}
                onSubmitScore={submitSnookerFrameScore}
                onStartTableMatch={startSnookerTableMatch}
                actionPending={gameActionPending}
                ActionButton={ActionButton}
                TurnIndicator={TurnIndicator}
                PlayerProfileLink={PlayerProfileLink}
              />
            )
          ) : activeGame.game_id === "polo" ? (
            <PoloScorecard
              game={activeGame}
              onSubmitScore={submitPoloScore}
              actionPending={gameActionPending}
            />
          ) : activeGame.game_id === "golf" ? (
            <GolfScorecard
              game={activeGame}
              onTakeShot={takeGolfShot}
              actionPending={gameActionPending}
              TurnIndicator={TurnIndicator}
              PlayerProfileLink={PlayerProfileLink}
            />
          ) : activeGame.game_id === "chess" ? (
            <ChessBoard
              game={activeGame}
              selectedSquare={selectedSquare}
              onSquareClick={chooseChessSquare}
              actionPending={gameActionPending}
              pendingSquare={pendingSquare}
            />
          ) : activeGame.game_id === "ludo" ? (
            <LudoBoard
              game={activeGame}
              onRoll={rollLudo}
              onMove={moveLudoToken}
              actionPending={gameActionPending}
            />
          ) : activeGame.game_id === "whot" ? (
            <WhotBoard
              game={activeGame}
              onPlay={playWhotCard}
              onDraw={drawWhotCard}
              actionPending={gameActionPending}
            />
          ) : (
          <div className="game-layout">
            <div className="board-with-players">
              <div className="board-tools">
                <RotateBoardButton
                  rotated={draughtsBoardRotated}
                  onClick={() => setDraughtsBoardRotated((rotated) => !rotated)}
                />
              </div>
              <BoardPlayerLabel
                name={draughtsBoardRotated
                  ? activeGame.player_display_names?.red || activeGame.players.red
                  : activeGame.player_display_names?.black || activeGame.players.black}
                username={draughtsBoardRotated
                  ? activeGame.players.red
                  : activeGame.players.black}
                side={draughtsBoardRotated ? "Red" : "Black"}
                isTurn={activeGame.state.turn_user_id === (
                    draughtsBoardRotated
                      ? activeGame.state.red_player_id
                      : activeGame.state.black_player_id
                  )}
                playerId={draughtsBoardRotated
                  ? activeGame.state.red_player_id
                  : activeGame.state.black_player_id}
                roomRound={activeGame.room_round}
                gameActive={activeGame.state.status === "active"}
                turnStartedAt={activeGame.turn_started_at}
              />
              {hasMandatoryDraughtsCapture && (
                <p className="draughts-capture-hint" role="status">
                  <strong>Capture required.</strong>{" "}
                  {selectedDraughtsCaptureSource
                    ? "Choose a highlighted landing square."
                    : activeGame.state.forced_piece
                      ? "Continue capturing with the highlighted piece."
                      : "Select a highlighted piece, then jump an opponent."}
                </p>
              )}
              <div className="draughts-board" aria-label="Draughts board">
                {orientBoard180(activeGame.state.board, draughtsBoardRotated)
                  .flatMap((row, displayY) => row.map((piece, displayX) => {
                    const x = draughtsBoardRotated ? 7 - displayX : displayX;
                    const y = draughtsBoardRotated ? 7 - displayY : displayY;
                    const isSelected = selectedSquare?.x === x && selectedSquare?.y === y;
                    const isTarget = selectedSquare && activeGame.legal_moves.some(
                      (move) =>
                        move.from_x === selectedSquare.x &&
                        move.from_y === selectedSquare.y &&
                        move.to_x === x &&
                        move.to_y === y
                    );
                    const shade = (x + y) % 2 === 1 ? "dark" : "light";
                    const isCaptureSource = hasMandatoryDraughtsCapture
                      && draughtsCaptureSourceKeys.has(`${x},${y}`);
                    return (
                      <ActionButton
                        className={`square ${shade}${isSelected ? " selected" : ""}${isTarget ? " target" : ""}${isCaptureSource ? " mandatory-capture-source" : ""}`}
                        key={`${x}-${y}`}
                        aria-label={`${piece === "." ? "Empty" : piece === "r" || piece === "R" ? "Red" : "Black"} square ${x + 1}, ${y + 1}${isCaptureSource ? " — capture required" : ""}`}
                        onClick={() => chooseSquare(x, y)}
                        loading={pendingSquare?.x === x && pendingSquare?.y === y}
                        disabled={
                          gameActionPending
                          || !activeGame.viewer.is_turn
                          || activeGame.status !== "active"
                          || Boolean(activeGame.room_round?.replacement_pending)
                        }
                      >
                        {piece !== "." && (
                          <span className={`piece ${piece.toLowerCase() === "r" ? "red-piece" : "black-piece"}${piece === "R" || piece === "B" ? " king" : ""}`}>
                            {piece === "R" || piece === "B" ? "K" : ""}
                          </span>
                        )}
                      </ActionButton>
                    );
                  })
                )}
              </div>
              <BoardPlayerLabel
                name={draughtsBoardRotated
                  ? activeGame.player_display_names?.black || activeGame.players.black
                  : activeGame.player_display_names?.red || activeGame.players.red}
                username={draughtsBoardRotated
                  ? activeGame.players.black
                  : activeGame.players.red}
                side={draughtsBoardRotated ? "Black" : "Red"}
                isTurn={activeGame.state.turn_user_id === (
                    draughtsBoardRotated
                      ? activeGame.state.black_player_id
                      : activeGame.state.red_player_id
                  )}
                playerId={draughtsBoardRotated
                  ? activeGame.state.black_player_id
                  : activeGame.state.red_player_id}
                roomRound={activeGame.room_round}
                gameActive={activeGame.state.status === "active"}
                turnStartedAt={activeGame.turn_started_at}
              />
            </div>
            <div className="game-info card">
              <p>
                {activeGame.status === "finished"
                  ? activeGame.state.winner_user_id === activeGame.viewer.user_id
                    ? "You won!"
                    : "Match finished."
                  : activeGame.room_round?.replacement_pending
                    ? "Waiting for a replacement player to join before play can continue."
                  : activeGame.viewer.is_turn
                    ? "Your turn. Select one of your highlighted pieces, then a destination."
                    : `Waiting for ${activeGame.players[activeGame.state.turn_user_id === activeGame.state.red_player_id ? "red" : "black"]} to move.`}
              </p>
            </div>
          </div>
          )}
          <PracticeRoomChat
            key={activeGame.room_id}
            token={session.token}
            roomId={activeGame.room_id}
            username={session.username}
          />
          {activeGame.status === "finished" && (
            <GameDisputePanel
              token={session.token}
              roomId={activeGame.room_id}
              onNotice={setNotice}
            />
          )}
          {confirmQuitGame && (
            <ConfirmDialog
              title="Leave this game?"
              message="This closes the game view, but your room and match remain available. You can reopen the game from your practice rooms."
              confirmLabel="Leave game"
              onCancel={() => setConfirmQuitGame(false)}
              onConfirm={() => {
                setConfirmQuitGame(false);
                clearResumeContext(session?.username);
                clearActiveGame();
                setSelectedSquare(null);
                window.scrollTo({ top: 0, behavior: "smooth" });
              }}
            />
          )}
          </section>
        </ErrorBoundary>
      )}

      {confirmLeaveRoom && (
        <ConfirmDialog
          title="Leave this practice room?"
          message={`${confirmLeaveRoom.stakeKobo > 0
            ? confirmLeaveRoom.playerCount === 2
              ? "Leaving a two-player staked match forfeits the match to the other player."
              : "The staked match continues without you, and no replacement can join this round."
            : "You will leave your seat. In an active free match, the room owner can invite a replacement to take it over."}${confirmLeaveRoom.error ? ` Could not leave: ${confirmLeaveRoom.error}` : ""}`}
          confirmLabel={gameActionPending ? "Leaving..." : "Leave room"}
          confirmDisabled={gameActionPending}
          cancelDisabled={gameActionPending}
          onCancel={() => {
            if (!gameActionPending) setConfirmLeaveRoom(null);
          }}
          onConfirm={async () => {
            const roomId = confirmLeaveRoom.roomId;
            await leavePracticeRoom(roomId);
          }}
        />
      )}

      {confirmDeleteRoom && (
        <ConfirmDialog
          title="Delete this practice room?"
          message={`"${confirmDeleteRoom.name}" will be removed from room listings for everyone. Its saved match history and completed settlement records will be retained. Active games cannot be deleted.${confirmDeleteRoom.error ? ` Could not delete: ${confirmDeleteRoom.error}` : ""}`}
          confirmLabel={deletingRoomId === confirmDeleteRoom.id ? "Deleting..." : "Delete room"}
          confirmClassName="btn admin-danger"
          confirmDisabled={deletingRoomId === confirmDeleteRoom.id}
          cancelDisabled={deletingRoomId === confirmDeleteRoom.id}
          onCancel={() => {
            if (deletingRoomId !== confirmDeleteRoom.id) setConfirmDeleteRoom(null);
          }}
          onConfirm={() => deletePracticeRoomFromList(confirmDeleteRoom)}
        />
      )}

      <footer>
        AusPlay is developed by appBrew for Aus Tech Limited as an Adults 18+ only game. The Games are for entertainment and a little betting, or wagering is offered.
        All games use virtual and not real money play for now, deposits, and prizes will be available soon.
      </footer>
    </div>
  );
}

export default function App() {
  const params = new URLSearchParams(window.location.search);
  const verificationToken = params.get("verify_email");
  const resetToken = params.get("reset_password");
  const playerUsername = params.get("player");

  if (verificationToken) return <EmailVerificationPage token={verificationToken} />;
  if (resetToken) return <PasswordResetPage token={resetToken} />;
  if (playerUsername) return <PublicPlayerProfile username={playerUsername} />;
  return <HomeApp />;
}
