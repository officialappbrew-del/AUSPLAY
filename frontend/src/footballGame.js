export const FOOTBALL_FIELD = { width: 1050, height: 680 };
export const FOOTBALL_MATCH_MINUTES = 90;
export const FOOTBALL_HALF_MINUTES = FOOTBALL_MATCH_MINUTES / 2;

const HOME_FORMATION = [
  [42, 340],
  [190, 105], [155, 260], [155, 420], [190, 575],
  [350, 125], [385, 270], [385, 410], [350, 555],
  [585, 245], [585, 435],
];

const PLAYER_SPEED = 190;
const BALL_PICKUP_DISTANCE = 24;
const MATCH_MINUTES_PER_REAL_SECOND = 0.25;
const HALFTIME_SECONDS = 12;
const SET_PIECE_DELAY_SECONDS = 1.25;
const MAX_SUBSTITUTIONS = 5;
const FOOTBALL_TACTICS = new Set(["balanced", "attacking", "defensive"]);
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

function createTeam(team, formation) {
  return formation.map(([x, y], number) => ({
    id: `${team}-${number}`,
    team,
    number: number === 0 ? 1 : number + 1,
    position: number === 0 ? "goalkeeper" : "outfield",
    facing: team === "home" ? 0 : Math.PI,
    speed: 0,
    animPhase: Math.random() * Math.PI * 2,
    yellowCards: 0,
    sentOff: false,
    x,
    y,
    baseX: x,
    baseY: y,
  }));
}

function createSubstitutes(team) {
  return Array.from({ length: MAX_SUBSTITUTIONS }, (_, index) => ({
    id: `${team}-sub-${index + 1}`,
    team,
    number: index + 12,
    position: "outfield",
    facing: team === "home" ? 0 : Math.PI,
    speed: 0,
    animPhase: Math.random() * Math.PI * 2,
    yellowCards: 0,
    sentOff: false,
    x: 0,
    y: 0,
    baseX: 0,
    baseY: 0,
  }));
}

function kickoff(match, team) {
  const attackDirection = team === "home"
    ? match.homeAttackDirection
    : -match.homeAttackDirection;
  const forward = match.players.find((player) => player.team === team && player.number === 10)
    || match.players
      .filter((player) => player.team === team && player.position !== "goalkeeper")
      .sort((a, b) => attackDirection * (b.x - a.x))[0];
  if (!forward) return;
  forward.x = attackDirection > 0 ? 500 : 550;
  forward.y = 340;
  forward.facing = attackDirection > 0 ? 0 : Math.PI;
  match.selectedPlayerIds[team] = forward.id;
  match.ball = {
    x: 525,
    y: 340,
    vx: 0,
    vy: 0,
    owner: { team, playerId: forward.id },
    pickupCooldown: 0,
  };
  const selected = match.players.find(
    (player) => player.team === "home" && player.number === 10,
  ) || match.players.find((player) => player.id === match.selectedPlayerId && player.team === "home")
    || closestPlayer(match, "home", false);
  if (selected) {
    match.selectedPlayerId = selected.id;
    match.selectedPlayerIds.home = selected.id;
  }
  match.kickoffTeam = team;
  match.celebration = 0;
  match.kickoffGrace = 2;
  match.setPiece = null;
  match.restartRemaining = 0;
  match.lastTouchTeam = team;
  match.penaltyPending = null;
}

export function createFootballMatch() {
  const home = createTeam("home", HOME_FORMATION);
  const away = createTeam(
    "away",
    HOME_FORMATION.map(([x, y]) => [FOOTBALL_FIELD.width - x, FOOTBALL_FIELD.height - y]),
  );
  const match = {
    players: [...home, ...away],
    selectedPlayerIds: { home: home[10].id, away: away[10].id },
    substitutes: [...createSubstitutes("home"), ...createSubstitutes("away")],
    substitutionsUsed: { home: 0, away: 0 },
    ball: { x: 525, y: 340, vx: 0, vy: 0, owner: null, pickupCooldown: 0 },
    score: { home: 0, away: 0 },
    selectedPlayerId: home[10].id,
    kickoffTeam: "home",
    celebration: 0,
    finished: false,
    elapsed: 0,
    matchMinute: 0,
    phase: "first-half",
    halftimeRemaining: 0,
    homeAttackDirection: 1,
    setPiece: null,
    restartRemaining: 0,
    lastTouchTeam: null,
    pendingOffsidePlayerId: null,
    pendingAdvantage: null,
    penaltyPending: null,
    fouls: { home: 0, away: 0 },
    tactics: { home: "balanced", away: "balanced" },
    latestEvent: null,
    eventSequence: 0,
  };
  kickoff(match, "home");
  return match;
}

export function selectedFootballPlayer(match, team = "home") {
  const selectedId = match.selectedPlayerIds?.[team]
    ?? (team === "home" ? match.selectedPlayerId : undefined);
  return match.players.find((player) => player.id === selectedId);
}

export function makeFootballSubstitution(match, outgoingPlayerId, substituteId) {
  if (match.finished || match.phase !== "halftime") return false;
  const outgoingIndex = match.players.findIndex((player) => player.id === outgoingPlayerId);
  const outgoing = match.players[outgoingIndex];
  const substituteIndex = match.substitutes.findIndex(
    (player) => player.id === substituteId,
  );
  const substitute = match.substitutes[substituteIndex];
  const team = outgoing?.team;
  if (
    !outgoing
    || !["home", "away"].includes(team)
    || outgoing.sentOff
    || !substitute
    || substitute.team !== team
    || match.substitutionsUsed[team] >= MAX_SUBSTITUTIONS
  ) {
    return false;
  }

  const replacement = {
    ...substitute,
    position: outgoing.position,
    x: outgoing.x,
    y: outgoing.y,
    baseX: outgoing.baseX,
    baseY: outgoing.baseY,
  };
  match.players[outgoingIndex] = replacement;
  match.substitutes.splice(substituteIndex, 1);
  match.substitutionsUsed[team] += 1;
  const selectedPlayerIds = match.selectedPlayerIds || {
    home: match.selectedPlayerId,
    away: undefined,
  };
  match.selectedPlayerIds = selectedPlayerIds;
  if (selectedPlayerIds[team] === outgoingPlayerId) {
    selectedPlayerIds[team] = replacement.id;
  }
  if (team === "home" && match.selectedPlayerId === outgoingPlayerId) {
    match.selectedPlayerId = replacement.id;
  }
  if (match.ball.owner?.playerId === outgoingPlayerId) {
    match.ball.owner.playerId = replacement.id;
  }
  return true;
}

export function setFootballTactic(match, tactic, team = "home") {
  if (match.finished || !FOOTBALL_TACTICS.has(tactic) || !["home", "away"].includes(team)) {
    return false;
  }
  match.tactics[team] = tactic;
  return true;
}

export function switchFootballPlayer(match, team = "home") {
  if (!["home", "away"].includes(team)) return match;
  const selectedPlayerIds = match.selectedPlayerIds || {
    home: match.selectedPlayerId,
    away: undefined,
  };
  match.selectedPlayerIds = selectedPlayerIds;
  const selectedId = selectedPlayerIds[team]
    ?? (team === "home" ? match.selectedPlayerId : undefined);
  const candidates = match.players.filter(
    (player) => (
      player.team === team
      && player.position === "outfield"
      && !player.sentOff
    ),
  );
  const closest = candidates
    .filter((player) => player.id !== selectedId)
    .sort((a, b) => distance(a, match.ball) - distance(b, match.ball))[0];
  if (closest) {
    selectedPlayerIds[team] = closest.id;
    if (team === "home") match.selectedPlayerId = closest.id;
  }
  return match;
}

export function performFootballAction(match, action, aim = {}) {
  if (match.finished || match.celebration > 0 || match.phase === "halftime" || match.setPiece) {
    return match;
  }
  const player = selectedFootballPlayer(match);
  if (!player) return match;
  if (
    match.pendingAdvantage
    && match.ball.owner?.team
    && match.ball.owner.team !== match.pendingAdvantage.team
  ) {
    resolveAdvantage(match);
    return match;
  }
  const ownsBall = match.ball.owner?.playerId === player.id;
  if (player.sentOff) return match;
  if (match.penaltyPending && match.penaltyPending !== player.team && action !== "switch") return match;
  if (match.penaltyPending === player.team && action !== "shoot" && action !== "switch") return match;

  if (action === "switch") return switchFootballPlayer(match);
  if (action === "tackle") {
    const awayCarrier = match.ball.owner?.team === "away"
      ? match.players.find((candidate) => candidate.id === match.ball.owner.playerId)
      : null;
    if (awayCarrier && distance(player, match.ball) < 48) {
      if (distance(player, awayCarrier) < 28 && isBehindCarrier(match, player, awayCarrier)) {
        callFoul(match, player, "away", match.ball.x, match.ball.y);
        return match;
      }
      match.ball.owner = { team: "home", playerId: player.id };
      match.lastTouchTeam = "home";
      match.pendingOffsidePlayerId = null;
      match.pendingAdvantage = null;
      match.ball.vx = 0;
      match.ball.vy = 0;
    } else if (!match.ball.owner && distance(player, match.ball) < 48) {
      match.ball.owner = { team: "home", playerId: player.id };
      match.lastTouchTeam = "home";
      match.pendingOffsidePlayerId = null;
      match.pendingAdvantage = null;
      match.ball.vx = 0;
      match.ball.vy = 0;
    }
    return match;
  }
  if (!ownsBall || !["pass", "through", "shoot"].includes(action)) return match;

  const direction = action === "pass"
    ? findPassTarget(match, player)
    : action === "through"
      ? findThroughTarget(match, player)
      : {
        x: match.homeAttackDirection > 0 ? FOOTBALL_FIELD.width : 0,
        y: FOOTBALL_FIELD.height / 2 + clamp(aim.y || 0, -1, 1) * 65,
      };
  match.pendingOffsidePlayerId = action === "shoot"
    || !direction.id
    || !isOffsidePosition(match, player, direction, "home")
    ? null
    : direction.id;
  const speed = action === "shoot" ? 760 : action === "through" ? 490 : 400;
  const dx = direction.x - player.x;
  const dy = direction.y - player.y;
  const magnitude = Math.hypot(dx, dy) || 1;
  match.ball.x = player.x;
  match.ball.y = player.y;
  match.ball.vx = (dx / magnitude) * speed;
  match.ball.vy = (dy / magnitude) * speed;
  match.ball.owner = null;
  match.ball.pickupCooldown = action === "shoot" ? 0.45 : 0.2;
  match.lastTouchTeam = "home";
  if (action === "shoot") match.penaltyPending = null;
  return match;
}

export function stepFootballMatch(match, deltaSeconds, controls = {}) {
  if (match.finished) return match;

  const dt = clamp(deltaSeconds, 0, 0.05);
  const previousPositions = match.players.map(({ x, y }) => ({ x, y }));
  const finishStep = () => {
    match.players.forEach((player, index) => {
      const previous = previousPositions[index];
      const velocity = dt > 0
        ? Math.hypot(player.x - previous.x, player.y - previous.y) / dt
        : 0;
      player.speed = clamp((velocity / PLAYER_SPEED) * 6, 0, 6);
      player.animPhase = (
        (player.animPhase || 0) + dt * (2 + player.speed * 2)
      ) % (Math.PI * 2);
    });
    return match;
  };

  if (match.phase === "halftime") {
    match.halftimeRemaining = Math.max(0, match.halftimeRemaining - dt);
    if (match.halftimeRemaining === 0) {
      for (const player of match.players) {
        player.x = FOOTBALL_FIELD.width - player.x;
        player.baseX = FOOTBALL_FIELD.width - player.baseX;
        player.facing = Math.PI - player.facing;
      }
      match.ball.x = FOOTBALL_FIELD.width - match.ball.x;
      match.ball.vx *= -1;
      match.homeAttackDirection *= -1;
      match.phase = "second-half";
      match.tactics.away = match.score.away < match.score.home
        ? "attacking"
        : match.score.away > match.score.home
          ? "defensive"
          : "balanced";
      kickoff(match, "away");
    }
    return finishStep();
  }

  if (match.setPiece) {
    match.restartRemaining = Math.max(0, match.restartRemaining - dt);
    if (match.restartRemaining === 0) takeRestart(match);
    return finishStep();
  }

  if (match.celebration > 0) {
    match.celebration = Math.max(0, match.celebration - dt);
    if (match.celebration === 0 && !match.finished) kickoff(match, match.kickoffTeam);
    return finishStep();
  }

  const nextMinute = match.matchMinute + dt * MATCH_MINUTES_PER_REAL_SECOND;
  if (match.phase === "first-half" && nextMinute >= FOOTBALL_HALF_MINUTES) {
    if (match.pendingAdvantage) {
      resolveAdvantage(match);
      return finishStep();
    }
    match.matchMinute = FOOTBALL_HALF_MINUTES;
    match.phase = "halftime";
    match.halftimeRemaining = HALFTIME_SECONDS;
    return finishStep();
  }
  if (match.phase === "second-half" && nextMinute >= FOOTBALL_MATCH_MINUTES) {
    if (match.pendingAdvantage) {
      resolveAdvantage(match);
      return finishStep();
    }
    match.matchMinute = FOOTBALL_MATCH_MINUTES;
    match.phase = "full-time";
    match.finished = true;
    return finishStep();
  }
  match.matchMinute = nextMinute;
  match.elapsed += dt;
  match.kickoffGrace = Math.max(0, match.kickoffGrace - dt);
  if (match.pendingAdvantage) {
    if (
      match.ball.owner?.team
      && match.ball.owner.team !== match.pendingAdvantage.team
    ) {
      resolveAdvantage(match);
      return finishStep();
    }
    match.pendingAdvantage.remaining -= dt;
    if (match.pendingAdvantage.remaining <= 0) {
      match.pendingAdvantage = null;
      recordEvent(match, { type: "advantage-played" });
    }
  }
  const homePlayer = selectedFootballPlayer(match);
  if (homePlayer && !homePlayer.sentOff) {
    const homeSpeed = match.tactics.home === "attacking"
      ? PLAYER_SPEED * 1.12
      : match.tactics.home === "defensive"
        ? PLAYER_SPEED * 0.9
        : PLAYER_SPEED;
    moveToward(homePlayer, {
      x: homePlayer.x + clamp(controls.x || 0, -1, 1) * homeSpeed * dt,
      y: homePlayer.y + clamp(controls.y || 0, -1, 1) * homeSpeed * dt,
    }, homeSpeed * dt);
  }

  let owner = match.players.find((player) => player.id === match.ball.owner?.playerId);
  const closestAway = closestPlayer(match, "away", false);
  const closestHome = closestPlayer(match, "home", false);
  if (
    match.kickoffGrace === 0
    && owner?.team === "home"
    && closestAway
    && distance(closestAway, match.ball) < 32
  ) {
    if (isBehindCarrier(match, closestAway, owner)) {
      callFoul(match, closestAway, "home", match.ball.x, match.ball.y);
      if (!match.pendingAdvantage) return finishStep();
    } else {
      match.ball.owner = { team: "away", playerId: closestAway.id };
      match.lastTouchTeam = "away";
      match.pendingOffsidePlayerId = null;
      closestAway.aiHold = 0;
      owner = closestAway;
    }
  }

  for (const player of match.players) {
    if (player.sentOff) continue;
    if (player.position === "goalkeeper") {
      moveToward(player, {
        x: player.baseX,
        y: clamp(match.ball.y, 250, FOOTBALL_FIELD.height - 250),
      }, 170 * dt);
      continue;
    }
    if (player.id === homePlayer?.id || player.id === owner?.id) continue;
    if (owner && player.team === owner.team) {
      const direction = attackDirectionFor(match, player.team);
      const tactic = match.tactics[player.team];
      const supportDistance = tactic === "attacking" ? 100 : tactic === "defensive" ? 25 : 55;
      const supportTarget = {
        x: player.baseX + direction * supportDistance,
        y: player.baseY + clamp(match.ball.y - player.baseY, -90, 90) * 0.3,
      };
      moveToward(player, supportTarget, 75 * dt);
    } else if (
      player.id === (player.team === "home" ? closestHome?.id : closestAway?.id)
      && (owner || match.kickoffGrace === 0)
    ) {
      moveToward(player, match.ball, PLAYER_SPEED * 0.78 * dt);
    } else {
      const direction = attackDirectionFor(match, player.team);
      const ballProgress = direction * (match.ball.x - FOOTBALL_FIELD.width / 2);
      const shift = clamp(ballProgress * 0.18, -80, 80) * direction;
      moveToward(player, { x: player.baseX + shift, y: player.baseY }, 70 * dt);
    }
  }

  if (owner?.team === "away") {
    owner.aiHold = (owner.aiHold || 0) + dt;
    const awayAttackDirection = -match.homeAttackDirection;
    const targetX = awayAttackDirection > 0 ? FOOTBALL_FIELD.width - 120 : 120;
    moveToward(owner, { x: targetX, y: 340 }, PLAYER_SPEED * 0.35 * dt);
    const goalX = awayAttackDirection > 0 ? FOOTBALL_FIELD.width : 0;
    const distanceToGoal = Math.abs(goalX - owner.x);
    const nearestDefender = closestPlayer(match, "home", false);
    const passTarget = findPassTargetForTeam(match, owner, "away");
    const pressureDistance = match.tactics.away === "attacking" ? 130 : 105;
    const underPressure = nearestDefender && distance(nearestDefender, owner) < pressureDistance;
    if (match.penaltyPending === "away") {
      releaseBall(match, owner, { x: goalX, y: FOOTBALL_FIELD.height / 2 }, 620, "away");
      match.penaltyPending = null;
    } else if (
      passTarget
      && distanceToGoal > 250
      && (underPressure || owner.aiHold > 2.2)
    ) {
      releaseBall(match, owner, passTarget, 430, "away");
    } else if (owner.aiHold > 1.6) {
      releaseBall(match, owner, { x: goalX, y: FOOTBALL_FIELD.height / 2 }, 620, "away");
    }
  } else if (owner) {
    owner.aiHold = 0;
  }

  if (match.ball.owner) {
    const carrier = match.players.find((player) => player.id === match.ball.owner.playerId);
    if (carrier) {
      match.ball.x = carrier.x + (carrier.team === "home" ? 18 : -18);
      match.ball.y = carrier.y;
      match.ball.vx = 0;
      match.ball.vy = 0;
    }
  } else {
    match.ball.pickupCooldown = Math.max(0, match.ball.pickupCooldown - dt);
    match.ball.x += match.ball.vx * dt;
    match.ball.y += match.ball.vy * dt;
    match.ball.vx *= Math.pow(0.985, dt * 60);
    match.ball.vy *= Math.pow(0.985, dt * 60);
    const goalScored = updateBallBounds(match);
    if (goalScored) return finishStep();
    if (match.ball.pickupCooldown === 0) {
      const nearest = [...match.players].sort(
        (a, b) => distance(a, match.ball) - distance(b, match.ball),
      ).find((player) => player.position !== "goalkeeper");
      if (nearest && distance(nearest, match.ball) < BALL_PICKUP_DISTANCE) {
        if (match.pendingOffsidePlayerId === nearest.id) {
          beginRestart(
            match,
            "offside",
            nearest.team === "home" ? "away" : "home",
            match.ball.x,
            match.ball.y,
          );
          return finishStep();
        }
        match.ball.owner = { team: nearest.team, playerId: nearest.id };
        match.lastTouchTeam = nearest.team;
        match.pendingOffsidePlayerId = null;
        if (
          match.pendingAdvantage
          && match.pendingAdvantage.team !== nearest.team
        ) {
          resolveAdvantage(match);
          return finishStep();
        }
      }
    }
  }

  return finishStep();
}

function updateBallBounds(match) {
  const inGoalMouth = match.ball.y >= 260 && match.ball.y <= 420;
  if (inGoalMouth && match.ball.x >= FOOTBALL_FIELD.width - 22) {
    return resolveGoal(match, "right");
  }
  if (inGoalMouth && match.ball.x <= 22) {
    return resolveGoal(match, "left");
  }
  if (match.ball.x < 14 || match.ball.x > FOOTBALL_FIELD.width - 14) {
    const side = match.ball.x < 14 ? "left" : "right";
    const defendingTeam = defendingTeamAtGoal(match, side);
    const attackingTeam = defendingTeam === "home" ? "away" : "home";
    const lastTouchTeam = match.lastTouchTeam || attackingTeam;
    if (lastTouchTeam === attackingTeam) {
      beginRestart(
        match,
        "goal-kick",
        defendingTeam,
        side === "left" ? 62 : FOOTBALL_FIELD.width - 62,
        FOOTBALL_FIELD.height / 2,
      );
    } else {
      beginRestart(
        match,
        "corner",
        attackingTeam,
        side === "left" ? 16 : FOOTBALL_FIELD.width - 16,
        match.ball.y < FOOTBALL_FIELD.height / 2 ? 16 : FOOTBALL_FIELD.height - 16,
      );
    }
    return true;
  }
  if (match.ball.y < 14 || match.ball.y > FOOTBALL_FIELD.height - 14) {
    beginRestart(
      match,
      "throw-in",
      match.lastTouchTeam === "home" ? "away" : "home",
      clamp(match.ball.x, 22, FOOTBALL_FIELD.width - 22),
      match.ball.y < 14 ? 16 : FOOTBALL_FIELD.height - 16,
    );
    return true;
  }
  return false;
}

function defendingTeamAtGoal(match, side) {
  const homeAttacksRight = match.homeAttackDirection > 0;
  return (side === "right") === homeAttacksRight ? "away" : "home";
}

function resolveGoal(match, side) {
  const defendingTeam = defendingTeamAtGoal(match, side);
  const scoringTeam = defendingTeam === "home" ? "away" : "home";
  const keeper = match.players.find(
    (player) => player.team === defendingTeam && player.position === "goalkeeper",
  );
  if (keeper && Math.abs(keeper.y - match.ball.y) < 48) {
    match.ball.x = side === "right" ? FOOTBALL_FIELD.width - 30 : 30;
    match.ball.vx = side === "right" ? -230 : 230;
    match.ball.vy = 0;
    match.ball.pickupCooldown = 0.35;
    match.lastTouchTeam = defendingTeam;
    return true;
  }
  match.score[scoringTeam] += 1;
  match.pendingAdvantage = null;
  match.penaltyPending = null;
  afterGoal(match, defendingTeam);
  return true;
}

function afterGoal(match, kickoffTeam) {
  match.kickoffTeam = kickoffTeam;
  match.celebration = 1.8;
  match.ball.owner = null;
  match.ball.vx = 0;
  match.ball.vy = 0;
}

function beginRestart(match, type, team, x, y) {
  match.setPiece = { type, team, x, y };
  match.restartRemaining = SET_PIECE_DELAY_SECONDS;
  match.ball = { x, y, vx: 0, vy: 0, owner: null, pickupCooldown: 0 };
  match.pendingOffsidePlayerId = null;
  match.pendingAdvantage = null;
  match.penaltyPending = null;
}

function takeRestart(match) {
  const restart = match.setPiece;
  if (!restart) return;
  const selected = selectedFootballPlayer(match, restart.team);
  const taker = (
    restart.type === "penalty"
    && selected
    && !selected.sentOff
    && selected.position !== "goalkeeper"
  )
    ? selected
    : closestPlayer(match, restart.team, false);
  if (!taker) {
    throw new Error(`No outfield player available for ${restart.type} restart`);
  }
  taker.x = restart.x;
  taker.y = restart.y;
  match.selectedPlayerIds[restart.team] = taker.id;
  if (restart.team === "home") match.selectedPlayerId = taker.id;
  match.ball.owner = { team: restart.team, playerId: taker.id };
  match.ball.x = restart.x;
  match.ball.y = restart.y;
  match.lastTouchTeam = restart.team;
  taker.aiHold = 0;
  match.kickoffGrace = 0.6;
  match.penaltyPending = restart.type === "penalty" ? restart.team : null;
  match.setPiece = null;
  match.restartRemaining = 0;
}

function callFoul(match, offender, fouledTeam, x, y) {
  match.fouls[offender.team] += 1;
  offender.yellowCards += 1;
  const card = offender.yellowCards >= 2 ? "red" : "yellow";
  if (card === "red") {
    offender.sentOff = true;
    if (selectedFootballPlayer(match, offender.team)?.id === offender.id) {
      switchFootballPlayer(match, offender.team);
    }
  }

  const penalty = isInsidePenaltyArea(match, offender.team, x, y);
  const restartType = penalty ? "penalty" : "free-kick";
  const restartSpot = penalty ? penaltySpot(match, offender.team) : { x, y };
  const event = {
    fouledTeam,
    offenderId: offender.id,
    offenderNumber: offender.number,
    card,
    restartType,
  };
  if (
    !penalty
    && match.ball.owner?.team === fouledTeam
    && isPromisingAttack(match, fouledTeam, x)
  ) {
    match.pendingAdvantage = {
      ...event,
      team: fouledTeam,
      x: restartSpot.x,
      y: restartSpot.y,
      remaining: 1.8,
    };
    recordEvent(match, { ...event, type: "advantage" });
    return;
  }

  beginRestart(match, restartType, fouledTeam, restartSpot.x, restartSpot.y);
  recordEvent(match, { ...event, type: "foul" });
}

function isInsidePenaltyArea(match, defendingTeam, x, y) {
  if (y < 205 || y > 475) return false;
  const goalOnLeft = attackDirectionFor(match, defendingTeam) > 0;
  return goalOnLeft ? x <= 160 : x >= FOOTBALL_FIELD.width - 160;
}

function penaltySpot(match, defendingTeam) {
  const goalOnLeft = attackDirectionFor(match, defendingTeam) > 0;
  return {
    x: goalOnLeft ? 125 : FOOTBALL_FIELD.width - 125,
    y: FOOTBALL_FIELD.height / 2,
  };
}

function isPromisingAttack(match, team, x) {
  const direction = attackDirectionFor(match, team);
  const goalX = direction > 0 ? FOOTBALL_FIELD.width : 0;
  return Math.abs(goalX - x) <= 350;
}

function resolveAdvantage(match) {
  const advantage = match.pendingAdvantage;
  if (!advantage) return;
  match.pendingAdvantage = null;
  beginRestart(match, advantage.restartType, advantage.team, advantage.x, advantage.y);
  recordEvent(match, { ...advantage, type: "advantage-ended" });
}

function recordEvent(match, event) {
  match.eventSequence += 1;
  match.latestEvent = { ...event, sequence: match.eventSequence };
}

function attackDirectionFor(match, team) {
  return team === "home" ? match.homeAttackDirection : -match.homeAttackDirection;
}

function isBehindCarrier(match, tackler, carrier) {
  return attackDirectionFor(match, carrier.team) * (tackler.x - carrier.x) < -5;
}

function isOffsidePosition(match, passer, receiver, team) {
  const direction = attackDirectionFor(match, team);
  if (direction * (receiver.x - FOOTBALL_FIELD.width / 2) <= 0) return false;
  if (direction * (receiver.x - passer.x) <= 0) return false;
  const defenders = match.players
    .filter((player) => player.team !== team)
    .sort((a, b) => direction * (b.x - a.x));
  const secondLastDefender = defenders[1];
  return Boolean(
    secondLastDefender
    && !receiver.sentOff
    && direction * (receiver.x - secondLastDefender.x) > 0,
  );
}

function releaseBall(match, player, target, speed, team) {
  const dx = target.x - player.x;
  const dy = target.y - player.y;
  const magnitude = Math.hypot(dx, dy) || 1;
  match.ball.x = player.x;
  match.ball.y = player.y;
  match.ball.vx = (dx / magnitude) * speed;
  match.ball.vy = (dy / magnitude) * speed;
  match.ball.owner = null;
  match.ball.pickupCooldown = 0.2;
  match.lastTouchTeam = team;
  match.pendingOffsidePlayerId = target.id && isOffsidePosition(match, player, target, team)
    ? target.id
    : null;
}

function findPassTargetForTeam(match, player, team) {
  const direction = attackDirectionFor(match, team);
  const teammates = match.players.filter(
    (candidate) => (
      candidate.team === team
      && candidate.id !== player.id
      && candidate.position !== "goalkeeper"
      && !candidate.sentOff
    ),
  );
  return teammates
    .filter((candidate) => direction * (candidate.x - player.x) > -40)
    .sort((a, b) => distance(a, player) - distance(b, player))[0];
}

function findPassTarget(match, player) {
  return findPassTargetForTeam(match, player, "home")
    || { x: player.x + match.homeAttackDirection * 150, y: player.y };
}

function findThroughTarget(match, player) {
  const attackDirection = attackDirectionFor(match, "home");
  return match.players
    .filter((candidate) => (
      candidate.team === "home"
      && candidate.position !== "goalkeeper"
      && !candidate.sentOff
      && attackDirection * (candidate.x - player.x) > 35
    ))
    .sort((a, b) => distance(a, player) - distance(b, player))[0]
    || { x: attackDirection > 0 ? FOOTBALL_FIELD.width - 40 : 40, y: player.y };
}

function closestPlayer(match, team, includeGoalkeeper = true) {
  return match.players
    .filter((player) => (
      player.team === team
      && !player.sentOff
      && (includeGoalkeeper || player.position !== "goalkeeper")
    ))
    .sort((a, b) => distance(a, match.ball) - distance(b, match.ball))[0];
}

function moveToward(player, target, maxDistance) {
  const dx = target.x - player.x;
  const dy = target.y - player.y;
  const distanceToTarget = Math.hypot(dx, dy);
  if (distanceToTarget > 0) player.facing = Math.atan2(dy, dx);
  if (distanceToTarget <= maxDistance || distanceToTarget === 0) {
    player.x = target.x;
    player.y = target.y;
    return;
  }
  player.x += (dx / distanceToTarget) * maxDistance;
  player.y += (dy / distanceToTarget) * maxDistance;
  player.x = clamp(player.x, 16, FOOTBALL_FIELD.width - 16);
  player.y = clamp(player.y, 16, FOOTBALL_FIELD.height - 16);
}

function distance(a, b) {
  return Math.hypot(a.x - b.x, a.y - b.y);
}
