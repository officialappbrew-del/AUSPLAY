import { useEffect, useRef, useState } from "react";
import {
  createPoloGame,
  POLO_FIELD,
  poloSwingOffset,
  startPoloSwing,
  stepPoloGame,
} from "./poloPhysics";
import "./polo.css";

const EMPTY_CONTROLS = {
  forward: false,
  backward: false,
  left: false,
  right: false,
};

function PoloHorse({ horse, color, outline, malletOffset, label }) {
  const angleDegrees = (horse.angle * 180) / Math.PI;
  return (
    <g
      transform={`translate(${horse.x} ${horse.y}) rotate(${angleDegrees})`}
      aria-label={label}
    >
      <g transform={`rotate(${((malletOffset ?? 0) * 180) / Math.PI})`} pointerEvents="none">
        <line x1="10" y1="0" x2="53" y2="0" stroke="#f5c451" strokeWidth="5" strokeLinecap="round" />
        <rect x="47" y="-6" width="13" height="12" rx="3" fill="#704624" stroke="#f5c451" strokeWidth="2" />
      </g>
      <ellipse cx="-2" cy="0" rx="23" ry="15" fill={color} stroke={outline} strokeWidth="3" />
      <ellipse cx="22" cy="0" rx="11" ry="8" fill={color} stroke={outline} strokeWidth="2" />
      <circle cx="27" cy="-2" r="1.5" fill="#fff" />
      <path d="M-21 -7 L-29 -12 M-21 7 L-29 12" stroke={outline} strokeWidth="3" strokeLinecap="round" />
      <path d="M-3 -14 L4 -8 L-3 -3 L-10 -9 Z" fill="#f3d16f" opacity=".9" />
    </g>
  );
}

function HoldControl({ label, symbol, control, onPress, onRelease }) {
  return (
    <button
      className="polo-control-button"
      type="button"
      aria-label={label}
      onPointerDown={(event) => {
        event.preventDefault();
        event.currentTarget.setPointerCapture(event.pointerId);
        onPress(control);
      }}
      onPointerUp={() => onRelease(control)}
      onPointerCancel={() => onRelease(control)}
      onLostPointerCapture={() => onRelease(control)}
    >
      {symbol}
    </button>
  );
}

export default function PoloGame({
  playerName = "You",
  difficulty = "medium",
  level = 1,
}) {
  const [game, setGame] = useState(createPoloGame);
  const gameRef = useRef(game);
  const controlsRef = useRef({ ...EMPTY_CONTROLS });
  const fieldRef = useRef(null);

  useEffect(() => {
    let frameId;
    let previousTime = null;
    const update = (timestamp) => {
      const dt = previousTime === null ? 0 : (timestamp - previousTime) / 1000;
      previousTime = timestamp;
      const next = stepPoloGame(
        gameRef.current,
        controlsRef.current,
        dt,
        timestamp,
        difficulty,
        level,
      );
      if (next !== gameRef.current) {
        gameRef.current = next;
        setGame({
          ...next,
          player: { ...next.player },
          opponent: { ...next.opponent },
          ball: { ...next.ball },
          score: { ...next.score },
        });
      }
      frameId = requestAnimationFrame(update);
    };
    frameId = requestAnimationFrame(update);
    return () => cancelAnimationFrame(frameId);
  }, [difficulty, level]);

  useEffect(() => {
    const clearControls = () => {
      controlsRef.current = { ...EMPTY_CONTROLS };
    };
    window.addEventListener("blur", clearControls);
    return () => window.removeEventListener("blur", clearControls);
  }, []);

  function swing() {
    const next = startPoloSwing(gameRef.current, performance.now());
    if (next === gameRef.current) return;
    gameRef.current = next;
    setGame({ ...next });
  }

  function setControl(control, pressed) {
    controlsRef.current[control] = pressed;
  }

  function pressControl(control) {
    setControl(control, true);
  }

  function releaseControl(control) {
    setControl(control, false);
  }

  function handleKeyDown(event) {
    const key = event.key.toLowerCase();
    const controlByKey = {
      w: "forward",
      arrowup: "forward",
      s: "backward",
      arrowdown: "backward",
      a: "left",
      arrowleft: "left",
      d: "right",
      arrowright: "right",
    };
    if (controlByKey[key]) {
      event.preventDefault();
      setControl(controlByKey[key], true);
    } else if (event.code === "Space" && !event.repeat) {
      event.preventDefault();
      swing();
    }
  }

  function handleKeyUp(event) {
    const key = event.key.toLowerCase();
    const controlByKey = {
      w: "forward",
      arrowup: "forward",
      s: "backward",
      arrowdown: "backward",
      a: "left",
      arrowleft: "left",
      d: "right",
      arrowright: "right",
    };
    if (controlByKey[key]) setControl(controlByKey[key], false);
  }

  function handleBlur(event) {
    if (!event.currentTarget.contains(event.relatedTarget)) {
      controlsRef.current = { ...EMPTY_CONTROLS };
    }
  }

  function resetMatch() {
    const freshGame = createPoloGame();
    gameRef.current = freshGame;
    controlsRef.current = { ...EMPTY_CONTROLS };
    setGame(freshGame);
  }

  const currentTime = performance.now();
  const playerSwing = poloSwingOffset(game.playerSwingStart, currentTime);
  const opponentSwing = poloSwingOffset(game.opponentSwingStart, currentTime);
  const status = game.status === "finished"
    ? game.winner === "player" ? `${playerName} wins!` : "Computer wins."
    : "First to 3 goals wins";

  return (
    <div
      className="polo-match"
      onKeyDown={handleKeyDown}
      onKeyUp={handleKeyUp}
      onBlur={handleBlur}
    >
      <header className="polo-match-header">
        <div>
          <h3>Polo field</h3>
          <p>Ride, line up your shot, and swing to score.</p>
        </div>
        <div className="polo-scoreboard" aria-label="Match score" aria-live="polite">
          <span>{playerName}</span>
          <strong>{game.score.player}</strong>
          <span>Computer · {difficulty} · Level {level}</span>
          <strong>{game.score.opponent}</strong>
        </div>
      </header>
      <div className="polo-field-card">
        <svg
          ref={fieldRef}
          className="polo-field"
          viewBox={`0 0 ${POLO_FIELD.width} ${POLO_FIELD.height}`}
          role="img"
          aria-label="Polo field. Use the controls to ride and swing at the ball."
          tabIndex={0}
          onPointerDown={() => fieldRef.current?.focus()}
        >
          <rect width={POLO_FIELD.width} height={POLO_FIELD.height} fill="#317b43" />
          <path d="M0 0 H600 V600 H0 Z" fill="#ffffff08" />
          <path d="M600 0 H1200 V600 H600 Z" fill="#00000008" />
          <rect x="28" y="28" width="1144" height="544" rx="6" fill="none" stroke="#e9f2d9" strokeWidth="4" opacity=".75" />
          <line x1="600" y1="28" x2="600" y2="572" stroke="#e9f2d9" strokeWidth="4" opacity=".7" />
          <circle cx="600" cy="300" r="78" fill="none" stroke="#e9f2d9" strokeWidth="4" opacity=".7" />
          <circle cx="600" cy="300" r="5" fill="#e9f2d9" opacity=".8" />
          <rect x="0" y="240" width="32" height="120" fill="#f2e7c8" stroke="#422d1b" strokeWidth="4" />
          <rect x="1168" y="240" width="32" height="120" fill="#f2e7c8" stroke="#422d1b" strokeWidth="4" />
          <line x1="32" y1="240" x2="32" y2="360" stroke="#f2e7c8" strokeWidth="4" strokeDasharray="8 8" />
          <line x1="1168" y1="240" x2="1168" y2="360" stroke="#f2e7c8" strokeWidth="4" strokeDasharray="8 8" />
          <PoloHorse
            horse={game.opponent}
            color="#d85b54"
            outline="#642d32"
            malletOffset={opponentSwing}
            label="Computer horse"
          />
          <PoloHorse
            horse={game.player}
            color="#4d9ce0"
            outline="#183f68"
            malletOffset={playerSwing}
            label={`${playerName}'s horse`}
          />
          <circle
            cx={game.ball.x}
            cy={game.ball.y}
            r={POLO_FIELD.ballRadius}
            fill="#fffdf3"
            stroke="#26313a"
            strokeWidth="3"
          />
          <circle
            cx={game.ball.x - 3}
            cy={game.ball.y - 3}
            r="2"
            fill="#c6c0ad"
          />
        </svg>
        <div className="polo-field-status" role="status" aria-live="polite">{status}</div>
      </div>
      <div className="polo-controls">
        <div className="polo-drive-controls" aria-label="Horse movement controls">
          <HoldControl label="Turn left" symbol="←" control="left" onPress={pressControl} onRelease={releaseControl} />
          <HoldControl label="Move forward" symbol="↑" control="forward" onPress={pressControl} onRelease={releaseControl} />
          <HoldControl label="Turn right" symbol="→" control="right" onPress={pressControl} onRelease={releaseControl} />
          <HoldControl label="Move backward" symbol="↓" control="backward" onPress={pressControl} onRelease={releaseControl} />
        </div>
        <button className="polo-swing-button" type="button" onClick={swing} disabled={game.status !== "active"}>
          Swing mallet
        </button>
        {game.status === "finished" && (
          <button className="polo-rematch-button" type="button" onClick={resetMatch}>
            Play again
          </button>
        )}
      </div>
      <p className="polo-instructions">
        Keyboard: W/A/S/D or arrow keys to ride, Space to swing. On touch screens, use the field controls.
      </p>
    </div>
  );
}
