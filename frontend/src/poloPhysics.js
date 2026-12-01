export const POLO_FIELD = {
  width: 1200,
  height: 600,
  goalWidth: 120,
  ballRadius: 11,
  horseRadius: 25,
  winningGoals: 3,
};

const SWING_DURATION = 360;
const MAX_PLAYER_SPEED = 260;
const PLAYER_ACCELERATION = 310;
const PLAYER_TURN_RATE = 2.8;
const AI_SPEEDS = { easy: 145, medium: 205, hard: 265 };

export function createPoloGame() {
  return {
    player: { x: 250, y: 300, angle: 0, speed: 0 },
    opponent: { x: 950, y: 300, angle: Math.PI, speed: 0 },
    ball: { x: 600, y: 300, vx: 0, vy: 0 },
    score: { player: 0, opponent: 0 },
    status: "active",
    winner: null,
    playerSwingStart: null,
    playerSwingAvailableAt: 0,
    playerHasHit: false,
    opponentSwingStart: null,
    opponentSwingAvailableAt: 0,
    opponentHasHit: false,
  };
}

export function startPoloSwing(state, now) {
  if (state.status !== "active" || now < state.playerSwingAvailableAt) return state;
  return {
    ...state,
    playerSwingStart: now,
    playerSwingAvailableAt: now + SWING_DURATION + 200,
    playerHasHit: false,
  };
}

export function poloSwingOffset(swingStart, now) {
  if (swingStart === null) return null;
  const progress = (now - swingStart) / SWING_DURATION;
  if (progress < 0 || progress > 1) return null;
  return -0.9 + 1.8 * progress;
}

export function stepPoloGame(
  state,
  controls,
  deltaSeconds,
  now,
  difficulty = "medium",
  level = 1,
) {
  if (state.status !== "active") return state;
  const dt = Math.min(0.05, Math.max(0, deltaSeconds));
  if (dt === 0) return state;

  const next = {
    ...state,
    player: { ...state.player },
    opponent: { ...state.opponent },
    ball: { ...state.ball },
    score: { ...state.score },
  };

  movePlayer(next.player, controls, dt);
  moveOpponent(next, dt, now, difficulty, level);
  collideHorseAndBall(next.player, next.ball);
  collideHorseAndBall(next.opponent, next.ball);
  hitBall(next, "player", now);
  hitBall(next, "opponent", now);
  moveBall(next.ball, dt);

  if (isGoal(next.ball)) {
    return scoreGoal(next, next.ball.x > POLO_FIELD.width / 2 ? "player" : "opponent");
  }
  return next;
}

function movePlayer(player, controls, dt) {
  if (controls.left) player.angle -= PLAYER_TURN_RATE * dt;
  if (controls.right) player.angle += PLAYER_TURN_RATE * dt;
  if (controls.forward) {
    player.speed = Math.min(MAX_PLAYER_SPEED, player.speed + PLAYER_ACCELERATION * dt);
  } else if (controls.backward) {
    player.speed = Math.max(-MAX_PLAYER_SPEED * 0.45, player.speed - PLAYER_ACCELERATION * dt);
  } else {
    player.speed *= Math.exp(-2.2 * dt);
    if (Math.abs(player.speed) < 1) player.speed = 0;
  }
  moveHorse(player, dt);
}

function moveOpponent(state, dt, now, difficulty, level) {
  const horse = state.opponent;
  const dx = state.ball.x - horse.x;
  const dy = state.ball.y - horse.y;
  const distance = Math.hypot(dx, dy);
  const targetAngle = Math.atan2(dy, dx);
  const angleDifference = Math.atan2(
    Math.sin(targetAngle - horse.angle),
    Math.cos(targetAngle - horse.angle),
  );
  const turn = PLAYER_TURN_RATE * dt * 0.8;
  horse.angle += Math.max(-turn, Math.min(turn, angleDifference));

  const maxSpeed = Math.min(
    360,
    (AI_SPEEDS[difficulty] || AI_SPEEDS.medium) + Math.max(0, level - 1) * 1.2,
  );
  if (distance > 68 && Math.abs(angleDifference) < 1.1) {
    horse.speed = Math.min(maxSpeed, horse.speed + PLAYER_ACCELERATION * 0.75 * dt);
  } else {
    horse.speed *= Math.exp(-3.2 * dt);
    if (Math.abs(horse.speed) < 1) horse.speed = 0;
  }
  moveHorse(horse, dt);

  if (
    distance < 92
    && now >= state.opponentSwingAvailableAt
    && Math.abs(angleDifference) < 1.2
  ) {
    state.opponentSwingStart = now;
    state.opponentSwingAvailableAt = now + SWING_DURATION + 320;
    state.opponentHasHit = false;
  }
}

function moveHorse(horse, dt) {
  horse.x += Math.cos(horse.angle) * horse.speed * dt;
  horse.y += Math.sin(horse.angle) * horse.speed * dt;
  const margin = POLO_FIELD.horseRadius + 10;
  if (horse.x < margin || horse.x > POLO_FIELD.width - margin) {
    horse.x = Math.min(POLO_FIELD.width - margin, Math.max(margin, horse.x));
    horse.speed = 0;
  }
  if (horse.y < margin || horse.y > POLO_FIELD.height - margin) {
    horse.y = Math.min(POLO_FIELD.height - margin, Math.max(margin, horse.y));
    horse.speed = 0;
  }
}

function collideHorseAndBall(horse, ball) {
  const dx = ball.x - horse.x;
  const dy = ball.y - horse.y;
  const distance = Math.hypot(dx, dy);
  const minimumDistance = POLO_FIELD.horseRadius + POLO_FIELD.ballRadius;
  if (distance >= minimumDistance || distance === 0) return;

  const normalX = dx / distance;
  const normalY = dy / distance;
  ball.x = horse.x + normalX * minimumDistance;
  ball.y = horse.y + normalY * minimumDistance;
  const horseVelocity = horse.speed * (Math.cos(horse.angle) * normalX + Math.sin(horse.angle) * normalY);
  if (horseVelocity > 0) {
    ball.vx += normalX * horseVelocity * 0.65;
    ball.vy += normalY * horseVelocity * 0.65;
  }
}

function hitBall(state, side, now) {
  const isPlayer = side === "player";
  const horse = state[side === "player" ? "player" : "opponent"];
  const swingStart = state[isPlayer ? "playerSwingStart" : "opponentSwingStart"];
  const hasHitKey = isPlayer ? "playerHasHit" : "opponentHasHit";
  const offset = poloSwingOffset(swingStart, now);
  if (offset === null || state[hasHitKey]) return;

  const angle = horse.angle + offset;
  const tipX = horse.x + Math.cos(angle) * 55;
  const tipY = horse.y + Math.sin(angle) * 55;
  const distance = Math.hypot(state.ball.x - tipX, state.ball.y - tipY);
  if (distance > POLO_FIELD.ballRadius + 16) return;

  const impulse = 610 + Math.max(0, horse.speed) * 0.6;
  state.ball.vx = Math.cos(angle) * impulse;
  state.ball.vy = Math.sin(angle) * impulse;
  state[hasHitKey] = true;
}

function moveBall(ball, dt) {
  ball.x += ball.vx * dt;
  ball.y += ball.vy * dt;
  const friction = Math.exp(-1.25 * dt);
  ball.vx *= friction;
  ball.vy *= friction;

  if (ball.y < POLO_FIELD.ballRadius || ball.y > POLO_FIELD.height - POLO_FIELD.ballRadius) {
    ball.y = Math.min(POLO_FIELD.height - POLO_FIELD.ballRadius, Math.max(POLO_FIELD.ballRadius, ball.y));
    ball.vy *= -0.78;
  }
  if (
    ball.x < POLO_FIELD.ballRadius && !isInsideGoal(ball.y)
    || ball.x > POLO_FIELD.width - POLO_FIELD.ballRadius && !isInsideGoal(ball.y)
  ) {
    ball.x = Math.min(POLO_FIELD.width - POLO_FIELD.ballRadius, Math.max(POLO_FIELD.ballRadius, ball.x));
    ball.vx *= -0.78;
  }
  if (Math.abs(ball.vx) < 1) ball.vx = 0;
  if (Math.abs(ball.vy) < 1) ball.vy = 0;
}

function isGoal(ball) {
  return (
    (ball.x <= POLO_FIELD.ballRadius || ball.x >= POLO_FIELD.width - POLO_FIELD.ballRadius)
    && isInsideGoal(ball.y)
  );
}

function isInsideGoal(y) {
  return Math.abs(y - POLO_FIELD.height / 2) <= POLO_FIELD.goalWidth / 2;
}

function scoreGoal(state, scoringSide) {
  state.score[scoringSide] += 1;
  state.ball = { x: POLO_FIELD.width / 2, y: POLO_FIELD.height / 2, vx: 0, vy: 0 };
  state.player = { x: 250, y: 300, angle: 0, speed: 0 };
  state.opponent = { x: 950, y: 300, angle: Math.PI, speed: 0 };
  state.playerSwingStart = null;
  state.opponentSwingStart = null;
  state.playerHasHit = false;
  state.opponentHasHit = false;
  if (state.score[scoringSide] >= POLO_FIELD.winningGoals) {
    state.status = "finished";
    state.winner = scoringSide;
  }
  return state;
}
