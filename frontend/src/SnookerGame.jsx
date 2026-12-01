import { useEffect, useRef, useState } from "react";
import "./snooker.css";

const POCKET_POSITIONS = [
  [70, 60], [600, 60], [1130, 60],
  [70, 540], [600, 540], [1130, 540],
];

const BALL_COLORS = {
  cue: "#fff",
  red: "#bd2d32",
  yellow: "#f4d532",
  green: "#21864c",
  brown: "#704226",
  blue: "#2775d2",
  pink: "#ef8eb0",
  black: "#151a1e",
};

function SnookerPlayerBadge({ player, name, position, isCurrent }) {
  if (!player) return null;
  return (
    <div className={`snooker-player-badge ${position}${isCurrent ? " snooker-player-current" : ""}`}>
      <span>{name}</span>
      <small>{player.frame_wins} frames</small>
      <strong>{player.score}</strong>
    </div>
  );
}

export function SnookerTable({
  game,
  onTakeShot,
  actionPending,
  RotateBoardButton,
}) {
  const { state, players, viewer } = game;
  const screenRef = useRef(null);
  const tableRef = useRef(null);
  const [landscapeError, setLandscapeError] = useState("");
  const [boardRotated, setBoardRotated] = useState(false);
  const [aimPoint, setAimPoint] = useState(null);
  const [power, setPower] = useState(0.65);
  const [cuePlacement, setCuePlacement] = useState(null);
  const [cuePlaced, setCuePlaced] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [shotMotion, setShotMotion] = useState(null);
  const [animatedBalls, setAnimatedBalls] = useState(null);
  const [shotAnimationFinished, setShotAnimationFinished] = useState(false);
  const [shotResultReceived, setShotResultReceived] = useState(false);
  const [shotRequestStarted, setShotRequestStarted] = useState(false);
  const currentPlayer = state.players.find(
    (player) => player.user_id === state.turn_user_id,
  );
  const viewerPlayer = state.players.find(
    (player) => player.user_id === viewer.user_id,
  );
  const opponentPlayer = state.players.find(
    (player) => player.user_id !== viewer.user_id,
  );
  const cue = state.balls.find((ball) => ball.id === "cue");
  const cueX = cuePlacement?.x ?? cue?.x ?? 190;
  const cueY = cuePlacement?.y ?? cue?.y ?? 355;
  const isFinished = state.status === "finished";
  const targetName = state.ball_on === "any_color"
    ? "any colour"
    : `the ${state.ball_on}`;
  const status = isFinished
    ? state.winner_user_ids.length > 1
      ? "The match is tied."
      : `${players[state.winner_user_ids[0]]} wins the match.`
    : viewer.is_turn
      ? state.ball_in_hand && !cuePlaced
        ? "Place the cue ball inside the D."
        : `Your shot · on ${targetName}.`
      : `Waiting for ${players[currentPlayer?.user_id]} · on ${targetName}.`;

  async function enterLandscape() {
    const gameScreen = screenRef.current;
    const orientation = window.screen.orientation;
    if (!gameScreen?.requestFullscreen || typeof orientation?.lock !== "function") {
    setLandscapeError("Landscape mode is not supported by this browser.");
    return;
    }

    try {
    await gameScreen.requestFullscreen();
    await orientation.lock("landscape");
    setLandscapeError("");
    } catch (error) {
    let message = error instanceof Error
      ? error.message
      : "The browser denied the landscape request.";
    if (document.fullscreenElement === gameScreen) {
      try {
        await document.exitFullscreen();
      } catch (exitError) {
        const exitMessage = exitError instanceof Error
          ? exitError.message
          : "Fullscreen could not be closed.";
        message = `${message} ${exitMessage}`;
      }
    }
    setLandscapeError(`Could not switch to landscape: ${message}`);
    }
  }

  useEffect(() => {
    setAimPoint(null);
    setCuePlacement(null);
    setCuePlaced(false);
    setDragging(false);
    if (shotMotion && game.version !== shotMotion.version) {
      setShotResultReceived(true);
    }
  }, [game.version, shotMotion]);

  useEffect(() => {
    if (!shotMotion) return undefined;
    let animationFrame;
    const activeBalls = new Map(
      shotMotion.balls.map((ball) => [ball.id, { ...ball }]),
    );
    const velocities = new Map(
      shotMotion.balls.map((ball) => [ball.id, [0, 0]]),
    );
    velocities.set("cue", [
      Math.cos(shotMotion.angle) * shotMotion.power * 1150,
      Math.sin(shotMotion.angle) * shotMotion.power * 1150,
    ]);
    const stepDuration = 1000 / 60;
    let previousTimestamp = null;
    let accumulator = 0;
    let steps = 0;

    const simulateFrame = (timestamp) => {
      if (previousTimestamp !== null) {
        accumulator += Math.min(timestamp - previousTimestamp, 100);
      }
      previousTimestamp = timestamp;

      while (accumulator >= stepDuration && steps < 600) {
        const balls = Array.from(activeBalls.values());
        if (balls.every((ball) => {
          const velocity = velocities.get(ball.id);
          return Math.hypot(velocity[0], velocity[1]) < 1;
        })) {
          steps = 600;
          break;
        }

        balls.forEach((ball) => {
          const velocity = velocities.get(ball.id);
          ball.x += velocity[0] / 60;
          ball.y += velocity[1] / 60;
          velocity[0] *= 0.985;
          velocity[1] *= 0.985;

          const isPocketed = POCKET_POSITIONS.some(
            ([x, y]) => Math.hypot(ball.x - x, ball.y - y) < 27,
          );
          if (isPocketed) {
            activeBalls.delete(ball.id);
            velocities.delete(ball.id);
            return;
          }
          if (ball.x < 82.5 || ball.x > 1117.5) {
            ball.x = Math.min(1117.5, Math.max(82.5, ball.x));
            velocity[0] *= -0.82;
          }
          if (ball.y < 72.5 || ball.y > 527.5) {
            ball.y = Math.min(527.5, Math.max(72.5, ball.y));
            velocity[1] *= -0.82;
          }
        });

        const movingBalls = Array.from(activeBalls.values());
        for (let firstIndex = 0; firstIndex < movingBalls.length; firstIndex += 1) {
          const first = movingBalls[firstIndex];
          for (let secondIndex = firstIndex + 1; secondIndex < movingBalls.length; secondIndex += 1) {
            const second = movingBalls[secondIndex];
            const dx = second.x - first.x;
            const dy = second.y - first.y;
            const distance = Math.hypot(dx, dy);
            const diameter = first.radius + second.radius;
            if (distance >= diameter || distance === 0) continue;

            const normalX = dx / distance;
            const normalY = dy / distance;
            const overlap = diameter - distance;
            first.x -= normalX * overlap / 2;
            first.y -= normalY * overlap / 2;
            second.x += normalX * overlap / 2;
            second.y += normalY * overlap / 2;

            const firstVelocity = velocities.get(first.id);
            const secondVelocity = velocities.get(second.id);
            const relativeSpeed = (
              (secondVelocity[0] - firstVelocity[0]) * normalX
              + (secondVelocity[1] - firstVelocity[1]) * normalY
            );
            if (relativeSpeed >= 0) continue;
            const impulse = -(1.91 * relativeSpeed) / 2;
            firstVelocity[0] -= impulse * normalX;
            firstVelocity[1] -= impulse * normalY;
            secondVelocity[0] += impulse * normalX;
            secondVelocity[1] += impulse * normalY;
          }
        }

        accumulator -= stepDuration;
        steps += 1;
      }

      setAnimatedBalls(Array.from(activeBalls.values()).map((ball) => ({ ...ball })));
      const allStopped = Array.from(velocities.values()).every(
        (velocity) => Math.hypot(velocity[0], velocity[1]) < 1,
      );
      if (!allStopped && steps < 600) {
        animationFrame = requestAnimationFrame(simulateFrame);
      } else {
        setShotAnimationFinished(true);
      }
    };
    animationFrame = requestAnimationFrame(simulateFrame);
    return () => cancelAnimationFrame(animationFrame);
  }, [shotMotion]);

  useEffect(() => {
    if (actionPending && shotMotion) {
      setShotRequestStarted(true);
    }
    if (
      shotResultReceived && shotAnimationFinished
      || shotRequestStarted && !actionPending && shotMotion
        && game.version === shotMotion.version
    ) {
      setShotMotion(null);
      setAnimatedBalls(null);
      setShotAnimationFinished(false);
      setShotResultReceived(false);
      setShotRequestStarted(false);
    }
  }, [
    actionPending,
    game.version,
    shotAnimationFinished,
    shotMotion,
    shotRequestStarted,
    shotResultReceived,
  ]);

  function getPoint(event) {
    const bounds = tableRef.current?.getBoundingClientRect();
    if (!bounds) return null;
    if (boardRotated) {
      return {
        x: (event.clientY - bounds.top) * (1200 / bounds.height),
        y: (bounds.right - event.clientX) * (600 / bounds.width),
      };
    }
    const x = (event.clientX - bounds.left) * (1200 / bounds.width);
    const y = (event.clientY - bounds.top) * (600 / bounds.height);
    return { x, y };
  }

  function handlePointerDown(event) {
    if (!viewer.is_turn || actionPending || shotMotion || isFinished) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const point = getPoint(event);
    if (!point) return;
    if (state.ball_in_hand && !cuePlaced) {
      if (
        point.x < 82.5
        || point.x > 250
        || Math.hypot(point.x - 250, point.y - 300) > 85
      ) return;
      setCuePlacement(point);
      setCuePlaced(true);
      return;
    }
    setDragging(true);
    setAimPoint(point);
  }

  function handlePointerMove(event) {
    if (!dragging || !viewer.is_turn || actionPending) return;
    const point = getPoint(event);
    if (point) setAimPoint(point);
  }

  function handlePointerUp(event) {
    if (!dragging) return;
    const point = getPoint(event);
    setDragging(false);
    if (!point) return;
    const angle = Math.atan2(point.y - cueY, point.x - cueX);
    if (Math.hypot(point.x - cueX, point.y - cueY) < 18) return;
    setAimPoint(null);
    const shotBalls = state.balls.map((ball) => (
      ball.id === "cue" ? { ...ball, x: cueX, y: cueY } : { ...ball }
    ));
    setAnimatedBalls(shotBalls);
    setShotAnimationFinished(false);
    setShotResultReceived(false);
    setShotRequestStarted(false);
    setShotMotion({
      version: game.version,
      balls: shotBalls,
      angle,
      power,
    });
    onTakeShot({
      angle,
      power,
      ...(state.ball_in_hand && cuePlacement
        ? { cue_x: cuePlacement.x, cue_y: cuePlacement.y }
        : {}),
    });
  }

  const lastShot = state.last_shot;

  return (
    <div className="snooker-game" ref={screenRef}>
      <div className="card snooker-table-card">
        <div className="snooker-table-heading">
          <div>
            <h3>Snooker table</h3>
            <p>{status}</p>
          </div>
          <div className="snooker-table-heading-actions">
            <RotateBoardButton
              rotated={boardRotated}
              degrees={90}
              onClick={() => setBoardRotated((rotated) => !rotated)}
            />
            <span className="snooker-frame-tag">
              Frame {state.current_frame} of {state.frames}
            </span>
            <button
              className="snooker-landscape-button"
              type="button"
              onClick={enterLandscape}
            >
              Landscape
            </button>
          </div>
        </div>
        <SnookerPlayerBadge
          player={opponentPlayer}
          name={players[opponentPlayer?.user_id]}
          position="snooker-player-opponent"
          isCurrent={opponentPlayer?.user_id === state.turn_user_id && !isFinished}
        />
        <div className={`snooker-table-stage${boardRotated ? " rotated" : ""}`}>
          <svg
            ref={tableRef}
            className={`snooker-table${viewer.is_turn && !isFinished ? " snooker-table-active" : ""}${boardRotated ? " rotated" : ""}`}
            viewBox="0 0 1200 600"
            preserveAspectRatio="xMidYMid meet"
            role="img"
            aria-label="Snooker table. Drag from the cue ball toward your aim, then release to shoot."
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={() => setDragging(false)}
          >
          <rect x="12" y="12" width="1176" height="576" rx="20" fill="#5c3a21" stroke="#321d10" strokeWidth="8" />
          <rect x="30" y="30" width="1140" height="540" rx="12" fill="#8b5a31" stroke="#382110" strokeWidth="8" />
          <rect x="50" y="50" width="1100" height="500" rx="5" fill="#0b6623" stroke="#183d20" strokeWidth="8" />
          <rect x="70" y="60" width="1060" height="480" fill="#0b6623" />
          <line x1="250" y1="60" x2="250" y2="540" stroke="#e5f1dd88" strokeWidth="2" />
          <path d="M250 215 A85 85 0 0 0 250 385" fill="none" stroke="#e5f1dd99" strokeWidth="2" />
          {POCKET_POSITIONS.map(([x, y]) => (
            <circle key={`${x}-${y}`} cx={x} cy={y} r="23" fill="#101315" stroke="#090b0c" strokeWidth="5" />
          ))}
          {aimPoint && viewer.is_turn && !state.ball_in_hand && (
            <line
              x1={cueX}
              y1={cueY}
              x2={aimPoint.x}
              y2={aimPoint.y}
              stroke="#fff9cf"
              strokeWidth="2"
              strokeDasharray="9 7"
              pointerEvents="none"
            />
          )}
          {state.balls.map((ball) => {
            const animatedBall = animatedBalls?.find(
              (candidate) => candidate.id === ball.id,
            );
            if (animatedBalls && !animatedBall) return null;
            const isCue = ball.id === "cue";
            const x = animatedBall?.x ?? (isCue ? cueX : ball.x);
            const y = animatedBall?.y ?? (isCue ? cueY : ball.y);
            return (
              <g key={ball.id} pointerEvents="none">
                <circle
                  cx={x + 1.5}
                  cy={y + 2}
                  r={ball.radius + 1}
                  fill="#07120b66"
                />
                <circle
                  cx={x}
                  cy={y}
                  r={ball.radius}
                  fill={BALL_COLORS[ball.color]}
                  stroke={ball.color === "cue" ? "#f5f5f5" : "#101315"}
                  strokeWidth="1"
                />
                <circle cx={x - 3.5} cy={y - 4} r="3" fill="#ffffff70" />
              </g>
            );
          })}
          </svg>
        </div>
        <SnookerPlayerBadge
          player={viewerPlayer}
          name={`${players[viewerPlayer?.user_id]} (you)`}
          position="snooker-player-viewer"
          isCurrent={viewer.is_turn && !isFinished}
        />
        <div className="snooker-table-instructions" aria-live="polite">
          {state.ball_in_hand && !cuePlaced
            ? "Click inside the D to place the cue ball, then drag to aim."
            : viewer.is_turn
              ? "Drag from the cue ball to aim, then release to shoot."
              : "Waiting for your opponent's shot."}
        </div>
        {landscapeError && (
          <p className="snooker-landscape-error" role="alert">
            {landscapeError}
          </p>
        )}
      </div>
      <aside className="card snooker-controls">
        <h3>Shot controls</h3>
        <p className="snooker-target">
          {isFinished ? "Match complete" : `Ball on: ${targetName}`}
          {state.reds_remaining > 0 && ` · ${state.reds_remaining} reds left`}
          {state.break_score > 0 && ` · break ${state.break_score}`}
        </p>
        {viewer.is_turn && !isFinished && (
          <label className="snooker-power-control">
            Shot power <strong>{Math.round(power * 100)}%</strong>
            <input
              type="range"
              min="0.05"
              max="1"
              step="0.05"
              value={power}
              onChange={(event) => setPower(Number(event.target.value))}
              disabled={actionPending || Boolean(shotMotion)}
            />
          </label>
        )}
        {actionPending && <p className="snooker-pending">Simulating shot…</p>}
        {lastShot && (
          <div className={`snooker-last-shot${lastShot.foul ? " snooker-foul" : ""}`} role="status">
            <strong>{lastShot.foul ? "Foul" : `${players[lastShot.player_id]} played`}</strong>
            <span>
              {lastShot.note
                ? lastShot.note
                : lastShot.foul
                  ? `${lastShot.foul_reasons.join(". ")}. ${lastShot.foul_points} points to opponent.`
                  : lastShot.potted.length
                    ? `Potted ${lastShot.potted.join(", ")} · ${lastShot.points} point${lastShot.points === 1 ? "" : "s"}`
                    : "No ball potted."}
            </span>
          </div>
        )}
        <details className="snooker-rules-note">
          <summary>Rules and controls</summary>
          <p>
            Pot reds and colours in turn; after the reds, clear the colours in order.
            A foul awards points to your opponent. Drag from the cue ball to aim and release to shoot.
          </p>
        </details>
      </aside>
    </div>
  );
}

export function SnookerScorecard({
  game,
  onSubmitScore,
  onStartTableMatch,
  actionPending,
  ActionButton,
  TurnIndicator,
  PlayerProfileLink,
}) {
  const { state, players, viewer } = game;
  const [breakPoints, setBreakPoints] = useState(0);
  const currentPlayer = state.players.find(
    (player) => player.user_id === state.turn_user_id,
  );
  const winners = state.winner_user_ids.map((userId) => players[userId]);
  const winner = state.players.find(
    (player) => player.user_id === state.winner_user_ids[0],
  );
  const runnerUp = state.players.find(
    (player) => player.user_id !== state.winner_user_ids[0],
  );

  useEffect(() => {
    setBreakPoints(0);
  }, [game.room_id, state.current_frame, state.turn_user_id]);

  const status = state.status === "finished"
    ? winners.length > 1
      ? `Match tied after ${state.frames} frames.`
      : `${winners[0]} wins ${winner.frame_wins}-${runnerUp.frame_wins}.`
    : viewer.is_turn
      ? `Your turn to enter your points for frame ${state.current_frame}.`
      : `Waiting for ${players[currentPlayer?.user_id]} to enter their points for frame ${state.current_frame}.`;

  return (
    <div className="golf-layout">
      <div className="card golf-scorecard-wrap">
        <h3>Snooker scorecard</h3>
        <div className="golf-scorecard-scroll">
          <table className="golf-scorecard">
            <thead>
              <tr>
                <th scope="col">Player</th>
                {Array.from({ length: state.frames }, (_, index) => (
                  <th scope="col" key={index}>Frame {index + 1}</th>
                ))}
                <th scope="col">Frames won</th>
              </tr>
            </thead>
            <tbody>
              {state.players.map((player) => {
                const isOnTurn = player.user_id === state.turn_user_id && state.status === "active";
                return (
                  <tr className={isOnTurn ? "golf-player-on-turn" : ""} key={player.user_id}>
                    <th scope="row">
                      <TurnIndicator
                        playerName={players[player.user_id]}
                        isTurn={isOnTurn}
                        gameActive={state.status === "active"}
                        turnStartedAt={game.turn_started_at}
                      />
                      <PlayerProfileLink username={players[player.user_id]} />
                      {player.user_id === viewer.user_id ? " (you)" : ""}
                    </th>
                    {player.scores.map((score, index) => (
                      <td key={index}>{score ?? "—"}</td>
                    ))}
                    <td>{player.frame_wins}</td>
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
            ? `Frame ${state.current_frame} of ${state.frames} · first to ${state.frames_to_win} frame wins`
            : `${state.frames} frames maximum`}
        </p>
        {viewer.is_turn && state.status === "active" && (
          <form onSubmit={(event) => {
            event.preventDefault();
            onSubmitScore(Number(breakPoints));
          }}>
            <label>
              Your frame points (0-155)
              <input
                type="number"
                min="0"
                max="155"
                step="1"
                value={breakPoints}
                onChange={(event) => setBreakPoints(event.target.value)}
                required
              />
            </label>
            <ActionButton
              className="btn"
              type="submit"
              loading={actionPending}
              disabled={actionPending || !Number.isInteger(Number(breakPoints)) || Number(breakPoints) < 0 || Number(breakPoints) > 155}
            >
              {actionPending ? "Submitting..." : "Submit frame score"}
            </ActionButton>
          </form>
        )}
        {onStartTableMatch && state.status === "active" && (
          <div className="snooker-legacy-upgrade">
            <p>This saved match still uses the old scorecard. Start a fresh table match to play with shots.</p>
            <ActionButton
              className="btn-secondary"
              onClick={onStartTableMatch}
              loading={actionPending}
              disabled={actionPending}
            >
              Start table game
            </ActionButton>
          </div>
        )}
      </div>
    </div>
  );
}
