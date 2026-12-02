export const PENALTY_SHOT_LIMIT = 5;

const AIM_LANES = [-1, 0, 1];

export function createPenaltyShootout() {
  return {
    shotsTaken: 0,
    goals: 0,
    saves: 0,
    shots: [],
    status: "active",
    lastShot: null,
  };
}

export function aimFromAxes(horizontal, vertical) {
  return {
    x: quantizeAxis(horizontal),
    y: quantizeAxis(vertical),
  };
}

export function movePenaltyAim(aim, direction) {
  const changes = {
    left: [-1, 0],
    right: [1, 0],
    up: [0, -1],
    down: [0, 1],
  }[direction];
  if (!changes) return aim;

  return {
    x: nearestLane(aim.x + changes[0]),
    y: nearestLane(aim.y + changes[1]),
  };
}

export function chooseKeeperAim(random = Math.random) {
  return {
    x: AIM_LANES[Math.floor(random() * AIM_LANES.length)],
    y: AIM_LANES[Math.floor(random() * AIM_LANES.length)],
  };
}

export function resolvePenaltyShot(state, aim, keeperAim) {
  if (state.status !== "active" || state.shotsTaken >= PENALTY_SHOT_LIMIT) {
    throw new Error("This shootout is finished");
  }
  if (
    !Number.isFinite(aim.x)
    || !Number.isFinite(aim.y)
    || !Number.isFinite(keeperAim.x)
    || !Number.isFinite(keeperAim.y)
  ) {
    throw new Error("Choose a valid shot target");
  }

  const saved = nearestLane(aim.x) === nearestLane(keeperAim.x)
    && nearestLane(aim.y) === nearestLane(keeperAim.y);
  const shotsTaken = state.shotsTaken + 1;
  const goals = state.goals + Number(!saved);
  const saves = state.saves + Number(saved);
  const lastShot = {
    aim: { ...aim },
    keeperAim: { ...keeperAim },
    result: saved ? "saved" : "goal",
    number: shotsTaken,
  };

  return {
    shotsTaken,
    goals,
    saves,
    shots: [...state.shots, lastShot],
    status: shotsTaken === PENALTY_SHOT_LIMIT ? "finished" : "active",
    lastShot,
  };
}

function quantizeAxis(value) {
  if (!Number.isFinite(value)) return 0;
  if (value < -0.35) return -1;
  if (value > 0.35) return 1;
  return 0;
}

function nearestLane(value) {
  if (value < -0.5) return -1;
  if (value > 0.5) return 1;
  return 0;
}
