import { useEffect, useRef, useState } from "react";
import {
  aimFromAxes,
  chooseKeeperAim,
  createPenaltyShootout,
  movePenaltyAim,
  PENALTY_SHOT_LIMIT,
  resolvePenaltyShot,
} from "./penaltyShootout";

const GOAL = { x: 450, y: 190 };
const BALL = { x: 450, y: 440 };
const SHOT_ANIMATION_MS = 650;
const AIM_LANES = [-1, 0, 1];

function aimTargetLabel(xLane, yLane) {
  const vertical = yLane < 0 ? "High" : yLane > 0 ? "Low" : "Middle";
  const horizontal = xLane < 0 ? "left" : xLane > 0 ? "right" : "center";
  return `${vertical} ${horizontal}`;
}

export default function PenaltyShootoutGame({ playerName = "You", onClose }) {
  const [game, setGame] = useState(createPenaltyShootout);
  const [aim, setAim] = useState({ x: 0, y: 0 });
  const [flight, setFlight] = useState(null);
  const [controller, setController] = useState("");
  const [notice, setNotice] = useState("");
  const gameRef = useRef(game);
  const aimRef = useRef(aim);
  const flightRef = useRef(null);
  const flightTimerRef = useRef(null);
  const shootRef = useRef(null);
  const fieldRef = useRef(null);

  gameRef.current = game;
  aimRef.current = aim;
  flightRef.current = flight;

  function updateAim(nextAim) {
    aimRef.current = nextAim;
    setAim(nextAim);
  }

  function shoot() {
    const currentGame = gameRef.current;
    if (currentGame.status !== "active" || flightRef.current) return;

    const currentAim = { ...aimRef.current };
    const keeperAim = chooseKeeperAim();
    const targetX = GOAL.x + currentAim.x * 125;
    const targetY = GOAL.y + currentAim.y * 62;
    const nextFlight = { aim: currentAim, keeperAim, targetX, targetY };
    flightRef.current = nextFlight;
    setFlight(nextFlight);
    setNotice("");

    flightTimerRef.current = window.setTimeout(() => {
      const nextGame = resolvePenaltyShot(currentGame, currentAim, keeperAim);
      gameRef.current = nextGame;
      setGame(nextGame);
      flightRef.current = null;
      setFlight(null);
      setNotice(nextGame.lastShot.result === "goal" ? "Goal!" : "Saved by the keeper!");
      flightTimerRef.current = null;
    }, SHOT_ANIMATION_MS);
  }

  shootRef.current = shoot;

  useEffect(() => {
    fieldRef.current?.focus();
    return () => {
      if (flightTimerRef.current !== null) {
        window.clearTimeout(flightTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (typeof navigator.getGamepads !== "function") return undefined;

    let frameId = 0;
    let previousShootPressed = true;
    let activeIndex = null;
    let stickWasActive = false;

    function setConnectedController(gamepad) {
      activeIndex = gamepad?.index ?? null;
      setController(gamepad?.id || "");
    }

    function onConnected(event) {
      setConnectedController(event.gamepad);
      setNotice("Controller connected. Left stick to aim; ✕ / A to shoot.");
    }

    function onDisconnected(event) {
      if (event.gamepad.index !== activeIndex) return;
      const remaining = Array.from(navigator.getGamepads() || [])
        .find((gamepad) => gamepad?.connected);
      setConnectedController(remaining);
      previousShootPressed = false;
      stickWasActive = false;
    }

    function pollGamepad() {
      const gamepads = Array.from(navigator.getGamepads() || []);
      const gamepad = gamepads.find((candidate) => (
        candidate?.connected && (
          activeIndex === null || candidate.index === activeIndex
        )
      )) || gamepads.find((candidate) => candidate?.connected);

      if (gamepad) {
        if (gamepad.index !== activeIndex) setConnectedController(gamepad);
        const [horizontal = 0, vertical = 0] = gamepad.axes;
        const stickIsActive = Math.max(Math.abs(horizontal), Math.abs(vertical)) >= 0.18;
        if (stickIsActive) {
          const nextAim = aimFromAxes(horizontal, vertical);
          if (nextAim.x !== aimRef.current.x || nextAim.y !== aimRef.current.y) {
            updateAim(nextAim);
          }
        } else if (stickWasActive) {
          updateAim({ x: 0, y: 0 });
        }
        stickWasActive = stickIsActive;

        const shootPressed = Boolean(gamepad.buttons[0]?.pressed);
        if (shootPressed && !previousShootPressed) shootRef.current?.();
        previousShootPressed = shootPressed;
      } else {
        if (activeIndex !== null) setConnectedController(null);
        previousShootPressed = false;
        stickWasActive = false;
      }

      frameId = window.requestAnimationFrame(pollGamepad);
    }

    window.addEventListener("gamepadconnected", onConnected);
    window.addEventListener("gamepaddisconnected", onDisconnected);
    pollGamepad();

    return () => {
      window.removeEventListener("gamepadconnected", onConnected);
      window.removeEventListener("gamepaddisconnected", onDisconnected);
      window.cancelAnimationFrame(frameId);
    };
  }, []);

  function handleKeyDown(event) {
    const directionByKey = {
      arrowleft: "left",
      a: "left",
      arrowright: "right",
      d: "right",
      arrowup: "up",
      w: "up",
      arrowdown: "down",
      s: "down",
    };
    const direction = directionByKey[event.key.toLowerCase()];
    if (direction) {
      event.preventDefault();
      updateAim(movePenaltyAim(aimRef.current, direction));
    } else if (event.code === "Space") {
      event.preventDefault();
      if (!event.repeat) shootRef.current?.();
    } else if (event.key.toLowerCase() === "r" && gameRef.current.status === "finished") {
      event.preventDefault();
      resetShootout();
    }
  }

  function resetShootout() {
    if (flightTimerRef.current !== null) {
      window.clearTimeout(flightTimerRef.current);
      flightTimerRef.current = null;
    }
    flightRef.current = null;
    gameRef.current = createPenaltyShootout();
    setGame(gameRef.current);
    setFlight(null);
    setNotice("");
    updateAim({ x: 0, y: 0 });
  }

  const aimX = GOAL.x + aim.x * 125;
  const aimY = GOAL.y + aim.y * 62;
  const flightX = flight ? flight.targetX - BALL.x : 0;
  const flightY = flight ? flight.targetY - BALL.y : 0;
  const keeperAim = flight?.keeperAim || game.lastShot?.keeperAim || { x: 0, y: 0 };
  const keeperX = keeperAim ? GOAL.x + keeperAim.x * 125 : GOAL.x;
  const keeperY = keeperAim ? GOAL.y + keeperAim.y * 62 : GOAL.y + 55;
  const resultText = game.status === "finished"
    ? `${playerName}: ${game.goals} goal${game.goals === 1 ? "" : "s"} · ${game.saves} save${game.saves === 1 ? "" : "s"}`
    : `${playerName} · Shot ${Math.min(game.shotsTaken + 1, PENALTY_SHOT_LIMIT)} of ${PENALTY_SHOT_LIMIT}`;

  return (
    <section
      className="game-section solo-game-section penalty-game-section"
      aria-label="Football penalty shootout"
      onKeyDown={handleKeyDown}
    >
      <div className="game-toolbar">
        <div>
          <p className="eyebrow">CONTROLLER PROTOTYPE · LOCAL PRACTICE</p>
          <h2>Football Penalty Shootout</h2>
        </div>
        <button className="btn-secondary" type="button" onClick={onClose}>Back to games</button>
      </div>

      <div className="penalty-game-layout">
        <div className="card penalty-pitch-card">
          <div className="penalty-scorebar">
            <div>
              <span className="penalty-score-label">{resultText}</span>
              <strong>{game.goals} <small>GOALS</small></strong>
            </div>
            <div className={`penalty-controller-status${controller ? " connected" : ""}`} role="status">
              <span aria-hidden="true" />
              {controller
                ? `Connected: ${controller}`
                : "Controller optional · keyboard or touch controls"}
            </div>
          </div>

          <svg
            ref={fieldRef}
            className="penalty-field"
            viewBox="0 0 900 520"
            role="group"
            aria-label="Football penalty shootout. Aim at the goal and shoot."
            tabIndex={0}
          >
            <defs>
              <linearGradient id="penalty-grass" x2="0" y2="1">
                <stop offset="0" stopColor="#285f3e" />
                <stop offset="1" stopColor="#173c2c" />
              </linearGradient>
              <pattern id="penalty-net" width="18" height="18" patternUnits="userSpaceOnUse">
                <path d="M0 0H18M0 0V18" fill="none" stroke="#d7e5d7" strokeWidth="1" opacity=".55" />
              </pattern>
              <filter id="penalty-glow" x="-100%" y="-100%" width="300%" height="300%">
                <feGaussianBlur stdDeviation="7" result="blur" />
                <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
              </filter>
            </defs>
            <rect width="900" height="520" rx="14" fill="url(#penalty-grass)" />
            <path d="M0 350H900M0 405H900M0 460H900" stroke="#ffffff0b" strokeWidth="35" />
            <path d="M95 520L260 70H640L805 520" fill="none" stroke="#eef8eb" strokeWidth="3" opacity=".75" />
            <path d="M322 520L365 290H535L578 520" fill="#ffffff0b" stroke="#eef8eb" strokeWidth="3" opacity=".9" />
            <path d="M382 520L407 385H493L518 520" fill="none" stroke="#eef8eb" strokeWidth="3" opacity=".8" />
            <path d="M300 294H600L630 330H270Z" fill="#ffffff12" />

            <rect x="235" y="62" width="430" height="230" rx="3" fill="url(#penalty-net)" stroke="#f3f5e9" strokeWidth="10" />
            <path d="M235 292H665" stroke="#f3f5e9" strokeWidth="9" />
            <path d="M252 285H648" stroke="#ffffff" strokeWidth="2" opacity=".5" />

            {[-1, 0, 1].map((xLane) => [-1, 0, 1].map((yLane) => (
              <circle
                key={`${xLane}:${yLane}`}
                cx={GOAL.x + xLane * 125}
                cy={GOAL.y + yLane * 62}
                r="7"
                fill="#d9e8d2"
                opacity=".7"
              />
            )))}

            {keeperAim && (
              <g transform={`translate(${keeperX} ${keeperY})`} className="penalty-keeper">
                <ellipse cx="0" cy="12" rx="47" ry="15" fill="#10251c" opacity=".3" />
                <circle cx="0" cy="-35" r="15" fill="#e2b78f" />
                <path d="M-19 -18Q0 -30 19 -18L26 35H-26Z" fill="#edb943" stroke="#273044" strokeWidth="4" />
                <path d="M-17 33L-27 53M17 33L27 53" stroke="#18283b" strokeWidth="9" strokeLinecap="round" />
                <path d="M-20 -9L-43 8M20 -9L43 8" stroke="#e2b78f" strokeWidth="10" strokeLinecap="round" />
                <circle cx="-45" cy="8" r="9" fill="#f3f3e7" />
                <circle cx="45" cy="8" r="9" fill="#f3f3e7" />
              </g>
            )}

            {!flight && game.status === "active" && (
              <>
                <circle cx={aimX} cy={aimY} r="23" fill="#f4d15d30" stroke="#ffe27a" strokeWidth="3" filter="url(#penalty-glow)" />
                <path d={`M${BALL.x} ${BALL.y - 20}L${aimX} ${aimY + 28}`} stroke="#ffe27a" strokeWidth="3" strokeDasharray="8 8" opacity=".75" />
              </>
            )}
            {flight && (
              <path d={`M${BALL.x} ${BALL.y} Q${(BALL.x + flight.targetX) / 2 - 60} ${(BALL.y + flight.targetY) / 2} ${flight.targetX} ${flight.targetY}`} fill="none" stroke="#ffe27a" strokeWidth="4" strokeDasharray="7 9" opacity=".8" />
            )}
            <circle
              className={`penalty-ball${flight ? " flying" : ""}`}
              cx={BALL.x}
              cy={BALL.y}
              r="14"
              style={{
                "--flight-x": `${flightX}px`,
                "--flight-y": `${flightY}px`,
              }}
            />
            <path d="M436 453l9-8 9 8-3 13h-12z" fill="#1b2832" />
            <path d="M450 445l-7 11 8 10-4-9 10-5z" fill="#1b2832" />
          </svg>

          <div className="penalty-touch-aim" role="group" aria-label="Touch aiming targets">
            <span>Tap a target to aim</span>
            <div className="penalty-touch-grid">
              {AIM_LANES.map((yLane) => AIM_LANES.map((xLane) => {
                const target = { x: xLane, y: yLane };
                const label = aimTargetLabel(xLane, yLane);
                const isSelected = aim.x === xLane && aim.y === yLane;
                return (
                  <button
                    aria-label={`Aim ${label}`}
                    aria-pressed={isSelected}
                    className={isSelected ? "selected" : ""}
                    disabled={Boolean(flight) || game.status !== "active"}
                    key={`${xLane}:${yLane}`}
                    onClick={() => {
                      updateAim(target);
                      setNotice("");
                    }}
                    type="button"
                  >
                    {label}
                  </button>
                );
              }))}
            </div>
            <small>Then tap Shoot.</small>
          </div>

          <div className="penalty-controls">
            <div className="penalty-control-copy">
              <strong>{flight ? "Shot in flight…" : notice || "Aim for an open corner and take your shot."}</strong>
              <span>Controller: left stick to aim · ✕ / A to shoot</span>
              <span>Keyboard: arrows or WASD to aim · Space to shoot · R to restart</span>
              <span>Touch: tap a target above, then tap Shoot</span>
            </div>
            <div className="penalty-action-buttons">
              {game.status === "active" && (
                <button className="btn" type="button" onClick={shoot} disabled={Boolean(flight)}>
                  Shoot
                </button>
              )}
              {game.status === "finished" && (
                <button className="btn" type="button" onClick={resetShootout}>Play again</button>
              )}
            </div>
          </div>
        </div>

        <aside className="card penalty-scorecard">
          <h3>Shootout</h3>
          <p>Take five kicks. Aim with your controller or keyboard, then shoot.</p>
          <div className="penalty-shot-track" aria-label={`${game.shotsTaken} of ${PENALTY_SHOT_LIMIT} shots taken`}>
            {Array.from({ length: PENALTY_SHOT_LIMIT }, (_, index) => {
              const shot = game.shots[index];
              return (
                <span
                  className={`penalty-shot-dot${shot ? ` ${shot.result}` : ""}`}
                  key={index}
                  aria-label={shot ? `Shot ${index + 1}: ${shot.result}` : `Shot ${index + 1}: pending`}
                >
                  {shot ? (shot.result === "goal" ? "✓" : "×") : index + 1}
                </span>
              );
            })}
          </div>
          <div className="penalty-totals">
            <div><span>Goals</span><strong>{game.goals}</strong></div>
            <div><span>Saves</span><strong>{game.saves}</strong></div>
            <div><span>Kicks left</span><strong>{PENALTY_SHOT_LIMIT - game.shotsTaken}</strong></div>
          </div>
          {game.lastShot && !flight && (
            <p className={`penalty-last-result ${game.lastShot.result}`} role="status">
              {game.lastShot.result === "goal" ? "Goal scored" : "The keeper saved it"}
            </p>
          )}
          <p className="penalty-prototype-note">Prototype only: local practice, no stakes or payouts.</p>
        </aside>
      </div>
    </section>
  );
}
