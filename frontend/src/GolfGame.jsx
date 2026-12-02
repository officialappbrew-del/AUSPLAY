import { useEffect, useRef, useState } from "react";

const CLUBS = [
  ["driver", "Driver"],
  ["iron", "7 Iron"],
  ["wedge", "Wedge"],
  ["putter", "Putter"],
];
const BALL_COLORS = ["#fff", "#ff8c53", "#a9eaff", "#ff83ba"];

function pointOnPath(trajectory, progress) {
  if (!trajectory?.length) return null;
  const segment = progress * (trajectory.length - 1);
  const index = Math.floor(segment);
  const amount = segment - index;
  const from = trajectory[index];
  const to = trajectory[Math.min(index + 1, trajectory.length - 1)];
  return {
    x: from.x + (to.x - from.x) * amount,
    y: from.y + (to.y - from.y) * amount,
    z: from.z + (to.z - from.z) * amount,
  };
}

export default function GolfGame({
  game,
  onTakeShot,
  actionPending,
  TurnIndicator,
  PlayerProfileLink,
}) {
  const { state, players, viewer } = game;
  const [club, setClub] = useState("driver");
  const [power, setPower] = useState(0.7);
  const [aimPoint, setAimPoint] = useState(null);
  const [animation, setAnimation] = useState(null);
  const animationRef = useRef(null);
  const pendingShotsRef = useRef([]);
  const sessionKey = String(game.room_id);
  const sessionKeyRef = useRef(sessionKey);
  const seenShotSequenceRef = useRef(state.shot_count || 0);
  const currentCourse = state.course;
  const currentPar = state.pars[state.current_hole - 1] || 4;
  const viewerGolfer = state.players.find((player) => player.user_id === viewer.user_id);
  const golferOnTurn = state.players.find((player) => player.user_id === state.turn_user_id);
  const winners = state.winner_user_ids.map((userId) => players[userId]);
  const displayHole = animation?.shot.hole || state.current_hole;
  const displayPar = animation?.shot.course.par || currentPar;
  const canShoot = Boolean(
    viewer.is_turn && state.status === "active" && currentCourse && !actionPending && !animation,
  );
  const activeShot = animation?.shot;
  const ballPosition = pointOnPath(activeShot?.trajectory, animation?.progress || 0);
  const course = activeShot?.course || currentCourse;
  const fairwayPath = course?.fairway
    ?.map((point, index) => `${index === 0 ? "M" : "L"} ${point.x} ${point.y}`)
    .join(" ");

  useEffect(() => {
    if (sessionKeyRef.current !== sessionKey) {
      sessionKeyRef.current = sessionKey;
      seenShotSequenceRef.current = state.shot_count || 0;
      pendingShotsRef.current = [];
      animationRef.current = null;
      setAnimation(null);
      return;
    }

    const newShots = (state.recent_shots || []).filter(
      (shot) => shot.sequence > seenShotSequenceRef.current,
    );
    seenShotSequenceRef.current = state.shot_count || seenShotSequenceRef.current;
    if (!newShots.length) return;

    pendingShotsRef.current.push(...newShots);
    if (!animationRef.current) {
      const nextShot = pendingShotsRef.current.shift();
      animationRef.current = nextShot;
      setAnimation({ shot: nextShot, progress: 0 });
    }
  }, [sessionKey, state.shot_count]);

  useEffect(() => {
    if (!animation) return undefined;

    const shot = animation.shot;
    const duration = Math.max(850, Math.min(1800, shot.trajectory.length * 18));
    const startedAt = performance.now();
    let frameId;
    const animate = (now) => {
      const progress = Math.min(1, (now - startedAt) / duration);
      if (progress === 1) {
        animationRef.current = null;
        const nextShot = pendingShotsRef.current.shift();
        if (nextShot) {
          animationRef.current = nextShot;
          setAnimation({ shot: nextShot, progress: 0 });
        } else {
          setAnimation(null);
        }
        return;
      }

      setAnimation({ shot, progress });
      frameId = requestAnimationFrame(animate);
    };
    frameId = requestAnimationFrame(animate);
    return () => cancelAnimationFrame(frameId);
  }, [animation?.shot.sequence]);

  const status = state.status === "finished"
    ? winners.length > 1
      ? `Round complete. Tied winners: ${winners.join(", ")}.`
      : `${winners[0]} wins with the lowest total.`
    : viewer.is_turn
      ? `Your shot on hole ${state.current_hole}. Aim on the course, choose a club and power.`
      : `Waiting for ${players[golferOnTurn?.user_id]} to take a shot.`;
  const lastShot = state.last_shot?.hole === state.current_hole ? state.last_shot : null;
  const notice = lastShot?.hazard === "water"
    ? "Water hazard: 1 penalty stroke added. Replay from your previous lie."
    : lastShot?.hazard === "out_of_bounds"
      ? "Out of bounds: 1 penalty stroke added. Replay from your previous lie."
      : lastShot?.holed
        ? `${players[lastShot.player_id]} holed out in ${lastShot.strokes} stroke${lastShot.strokes === 1 ? "" : "s"}.`
        : "";

  function getPoint(event) {
    const bounds = event.currentTarget.getBoundingClientRect();
    return {
      x: (event.clientX - bounds.left) * (1000 / bounds.width),
      y: (event.clientY - bounds.top) * (600 / bounds.height),
    };
  }

  function startAim(event) {
    if (!canShoot || !viewerGolfer?.ball) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    setAimPoint(getPoint(event));
  }

  function finishAim(event) {
    if (!aimPoint || !viewerGolfer?.ball) return;
    const point = getPoint(event);
    const dx = point.x - viewerGolfer.ball.x;
    const dy = point.y - viewerGolfer.ball.y;
    setAimPoint(null);
    if (Math.hypot(dx, dy) < 12) return;
    onTakeShot({ angle: Math.atan2(dy, dx), power: Number(power), club });
  }

  return (
    <div className="golf-layout">
      <div className="golf-course-card card">
        <div className="golf-course-heading">
          <div>
            <h3>Hole {displayHole} <span>· Par {displayPar}</span></h3>
            <p>{status}</p>
          </div>
          <span className="golf-live-strokes">
            {animation && animation.shot.hole !== state.current_hole
              ? animation.shot.strokes
              : viewerGolfer?.strokes_this_hole || 0}
            <small> strokes</small>
          </span>
        </div>
        {course ? (
          <svg
            className="golf-course"
            viewBox="0 0 1000 600"
            role="img"
            aria-label={`Golf hole ${displayHole}, par ${displayPar}`}
            onPointerDown={startAim}
            onPointerMove={(event) => {
              if (aimPoint) setAimPoint(getPoint(event));
            }}
            onPointerUp={finishAim}
            onPointerCancel={() => setAimPoint(null)}
          >
            <defs>
              <linearGradient id="golf-course-ground" x1="0" x2="0" y1="0" y2="1">
                <stop offset="0" stopColor="#28583c" />
                <stop offset="1" stopColor="#173d30" />
              </linearGradient>
              <linearGradient id="golf-water" x1="0" x2="1" y1="0" y2="1">
                <stop offset="0" stopColor="#61c9d5" />
                <stop offset="1" stopColor="#18789b" />
              </linearGradient>
            </defs>
            <rect width="1000" height="600" fill="url(#golf-course-ground)" />
            <path
              d={fairwayPath}
              fill="none"
              stroke="#39794a"
              strokeWidth="178"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            <path
              d={fairwayPath}
              fill="none"
              stroke="#78b85a"
              strokeWidth="132"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            {course.water.map((zone, index) => (
              <ellipse
                key={`water-${index}`}
                cx={zone.cx}
                cy={zone.cy}
                rx={zone.rx}
                ry={zone.ry}
                fill="url(#golf-water)"
                stroke="#91e4df"
                strokeWidth="3"
              />
            ))}
            {course.sand.map((zone, index) => (
              <ellipse
                key={`sand-${index}`}
                cx={zone.cx}
                cy={zone.cy}
                rx={zone.rx}
                ry={zone.ry}
                fill="#d8c38b"
                stroke="#f1dfaa"
                strokeWidth="3"
              />
            ))}
            <ellipse
              cx={course.green.cx}
              cy={course.green.cy}
              rx={course.green.rx}
              ry={course.green.ry}
              fill="#9acb62"
              stroke="#c1df89"
              strokeWidth="3"
            />
            <circle cx={course.hole.x} cy={course.hole.y} r="14" fill="#10251c" />
            <line
              x1={course.hole.x}
              y1={course.hole.y}
              x2={course.hole.x}
              y2={course.hole.y - 62}
              stroke="#f4f4e8"
              strokeWidth="4"
            />
            <path
              d={`M ${course.hole.x} ${course.hole.y - 62} l 34 10 l -34 11 z`}
              fill="#e7564f"
            />
            <circle
              cx={course.tee.x}
              cy={course.tee.y}
              r="7"
              fill="#f3d16f"
              stroke="#fff4c9"
              strokeWidth="2"
            />
            {(!activeShot || activeShot.hole === state.current_hole) && state.players.map((golfer, index) => {
              const isBeingAnimated = activeShot?.player_id === golfer.user_id;
              if (isBeingAnimated || golfer.holed) return null;
              return (
                <g key={golfer.user_id}>
                  <circle
                    cx={golfer.ball.x}
                    cy={golfer.ball.y}
                    r="10"
                    fill={BALL_COLORS[index % BALL_COLORS.length]}
                    stroke="#173d30"
                    strokeWidth="3"
                  />
                  <text
                    x={golfer.ball.x}
                    y={golfer.ball.y + 4}
                    textAnchor="middle"
                    fill="#173d30"
                    fontSize="10"
                    fontWeight="bold"
                  >
                    {index + 1}
                  </text>
                </g>
              );
            })}
            {aimPoint && viewerGolfer?.ball && canShoot && (
              <line
                x1={viewerGolfer.ball.x}
                y1={viewerGolfer.ball.y}
                x2={aimPoint.x}
                y2={aimPoint.y}
                stroke="#fff6a8"
                strokeWidth="4"
                strokeDasharray="12 9"
              />
            )}
            {ballPosition && activeShot && (
              <>
                <polyline
                  points={activeShot.trajectory
                    .map((point) => `${point.x},${point.y - point.z * 0.45}`)
                    .join(" ")}
                  fill="none"
                  stroke={activeShot.hazard ? "#ef806d" : "#fff3a4"}
                  strokeWidth="3"
                  strokeDasharray="6 8"
                  opacity="0.8"
                />
                <ellipse
                  cx={ballPosition.x}
                  cy={ballPosition.y + 7}
                  rx="9"
                  ry="5"
                  fill="#10251c"
                  opacity="0.4"
                />
                <circle
                  cx={ballPosition.x}
                  cy={ballPosition.y - ballPosition.z * 0.45}
                  r="8"
                  fill="#fff"
                  stroke="#263b32"
                  strokeWidth="2"
                />
              </>
            )}
          </svg>
        ) : (
          <p>Loading course...</p>
        )}
        {notice && <p className="golf-notice" aria-live="polite">{notice}</p>}
        <div className="golf-shot-controls">
          <div className="golf-clubs" aria-label="Choose a club">
            {CLUBS.map(([key, label]) => (
              <button
                className={club === key ? "active" : ""}
                disabled={!canShoot}
                key={key}
                onClick={() => setClub(key)}
                type="button"
              >
                {label}
              </button>
            ))}
          </div>
          <label className="golf-power-control">
            Power <strong>{Math.round(power * 100)}%</strong>
            <input
              type="range"
              min="0.05"
              max="1"
              step="0.05"
              value={power}
              disabled={!canShoot}
              onChange={(event) => setPower(Number(event.target.value))}
            />
          </label>
          <p className="golf-help">
            {canShoot
              ? "Drag across the course to aim, then release to take your shot."
              : actionPending || animation
                ? "Shot in progress..."
                : "A shot is played by the golfer whose turn is highlighted."}
          </p>
        </div>
      </div>
      <div className="card golf-scorecard-wrap">
        <h3>Scorecard</h3>
        <div className="golf-scorecard-scroll">
          <table className="golf-scorecard">
            <thead>
              <tr>
                <th scope="col">Player</th>
                {state.pars.map((_, index) => (
                  <th scope="col" key={index}>{index + 1}</th>
                ))}
                <th scope="col">Total</th>
              </tr>
            </thead>
            <tbody>
              <tr className="golf-par-row">
                <th scope="row">Par</th>
                {state.pars.map((par, index) => <td key={index}>{par}</td>)}
                <td>{state.pars.reduce((sum, par) => sum + par, 0)}</td>
              </tr>
              {state.players.map((golfer) => {
                const recordedScores = golfer.scores.filter((score) => score != null);
                const currentStrokes = golfer.strokes_this_hole || 0;
                const total = recordedScores.reduce((sum, score) => sum + score, 0) + currentStrokes;
                const isOnTurn = golfer.user_id === state.turn_user_id && state.status === "active";
                return (
                  <tr className={isOnTurn ? "golf-player-on-turn" : ""} key={golfer.user_id}>
                    <th scope="row">
                      {TurnIndicator ? (
                        <TurnIndicator
                          playerName={players[golfer.user_id]}
                          isTurn={isOnTurn}
                          gameActive={state.status === "active"}
                          turnStartedAt={game.turn_started_at}
                        />
                      ) : (
                        <span className={`golf-turn-dot${isOnTurn ? " active" : ""}`} />
                      )}
                      {PlayerProfileLink
                        ? <PlayerProfileLink username={players[golfer.user_id]} />
                        : players[golfer.user_id]}
                      {golfer.user_id === viewer.user_id ? " (you)" : ""}
                    </th>
                    {golfer.scores.map((score, index) => (
                      <td key={index}>
                        {score ?? (index === state.current_hole - 1 && currentStrokes
                          ? `${currentStrokes}*`
                          : "—")}
                      </td>
                    ))}
                    <td>{total || "—"}{currentStrokes && !golfer.holed ? "*" : ""}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="golf-rules-note">
          Lowest total wins. Water and out-of-bounds shots add one penalty stroke and replay from the previous lie.
          Players pick up at 15 strokes on a hole.
        </p>
      </div>
    </div>
  );
}
