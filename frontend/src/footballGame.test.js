import assert from "node:assert/strict";
import test from "node:test";
import {
  createFootballMatch,
  FOOTBALL_FIELD,
  FOOTBALL_HALF_MINUTES,
  FOOTBALL_MATCH_MINUTES,
  makeFootballSubstitution,
  performFootballAction,
  setFootballTactic,
  selectedFootballPlayer,
  stepFootballMatch,
  switchFootballPlayer,
} from "./footballGame.js";

test("starts a full 11-a-side match with the human team in possession", () => {
  const match = createFootballMatch();

  assert.equal(match.players.length, 22);
  assert.equal(match.players.filter((player) => player.team === "home").length, 11);
  assert.equal(match.players.filter((player) => player.team === "away").length, 11);
  assert.equal(match.ball.owner.team, "home");
  assert.ok(match.players.every((player) => player.speed === 0));
  assert.ok(match.players.every((player) => Number.isFinite(player.animPhase)));
  assert.equal(selectedFootballPlayer(match, "away").team, "away");
});

test("moves the selected player and keeps the ball with its carrier", () => {
  const match = createFootballMatch();
  const player = selectedFootballPlayer(match);
  const startX = player.x;
  const startAnimPhase = player.animPhase;

  stepFootballMatch(match, 0.05, { x: 1, y: 0 });

  assert.ok(player.x > startX);
  assert.ok(player.speed > 0 && player.speed <= 6);
  assert.notEqual(player.animPhase, startAnimPhase);
  assert.equal(player.facing, 0);
  assert.equal(match.ball.owner.playerId, player.id);
  assert.equal(match.ball.x, player.x + 18);
});

test("updates movement facing and animation phase for vertical movement", () => {
  const match = createFootballMatch();
  const player = selectedFootballPlayer(match);

  stepFootballMatch(match, 0.05, { x: 0, y: 1 });

  assert.ok(player.y > 340);
  assert.ok(Math.abs(player.facing - Math.PI / 2) < 0.001);
  assert.ok(player.animPhase > 0);
});

test("passes release possession and move the ball toward a teammate", () => {
  const match = createFootballMatch();

  performFootballAction(match, "pass");

  assert.equal(match.ball.owner, null);
  assert.ok(match.ball.vx > 0);
});

test("switches the controlled player and allows a nearby tackle", () => {
  const match = createFootballMatch();
  const originalPlayer = match.selectedPlayerId;
  switchFootballPlayer(match);
  assert.notEqual(match.selectedPlayerId, originalPlayer);

  const selected = selectedFootballPlayer(match);
  const opponent = match.players.find(
    (player) => player.team === "away" && player.number !== 1,
  );
  match.ball.x = selected.x;
  match.ball.y = selected.y;
  match.ball.owner = { team: "away", playerId: opponent.id };

  performFootballAction(match, "tackle");

  assert.deepEqual(match.ball.owner, { team: "home", playerId: selected.id });
});

test("the computer can press and win possession from a nearby carrier", () => {
  const match = createFootballMatch();
  const opponent = match.players.find(
    (player) => player.team === "away" && player.number !== 1,
  );
  opponent.x = match.ball.x + 4;
  opponent.y = match.ball.y;
  for (const player of match.players.filter(
    (candidate) => candidate.team === "away" && candidate.id !== opponent.id,
  )) {
    player.x = 600;
  }
  match.kickoffGrace = 0;

  stepFootballMatch(match, 0.016);

  assert.deepEqual(match.ball.owner, { team: "away", playerId: opponent.id });
});

test("the computer passes to a teammate when pressured away from goal", () => {
  const match = createFootballMatch();
  const carrier = match.players.find(
    (player) => player.team === "away" && player.number === 10,
  );
  const teammate = match.players.find(
    (player) => player.team === "away" && player.number === 11,
  );
  carrier.x = 700;
  carrier.y = 340;
  carrier.aiHold = 2.2;
  teammate.x = 500;
  teammate.y = 340;
  for (const player of match.players.filter((candidate) => candidate.team === "home")) {
    player.x = 400;
  }
  match.ball = {
    x: carrier.x - 18,
    y: carrier.y,
    vx: 0,
    vy: 0,
    owner: { team: "away", playerId: carrier.id },
    pickupCooldown: 0,
  };

  stepFootballMatch(match, 0.05);

  assert.equal(match.ball.owner, null);
  assert.equal(match.lastTouchTeam, "away");
  assert.ok(match.ball.vx < 0);
});

test("awards a goal when a shot crosses the goal line inside the goal mouth", () => {
  const match = createFootballMatch();
  match.players.find((player) => player.team === "away" && player.number === 1).y = 250;
  match.ball.owner = null;
  match.ball.x = 1015;
  match.ball.y = 340;
  match.ball.vx = 760;
  match.ball.vy = 0;
  match.ball.pickupCooldown = 1;

  stepFootballMatch(match, 0.05);

  assert.equal(match.score.home, 1);
  assert.equal(match.score.away, 0);
  assert.equal(match.celebration, 1.8);
});

test("the goalkeeper saves a shot aimed directly at their position", () => {
  const match = createFootballMatch();
  const goalkeeper = match.players.find(
    (player) => player.team === "away" && player.number === 1,
  );
  match.ball.owner = null;
  match.ball.x = 1015;
  match.ball.y = goalkeeper.y;
  match.ball.vx = 760;
  match.ball.vy = 0;
  match.ball.pickupCooldown = 1;

  stepFootballMatch(match, 0.05);

  assert.equal(match.score.home, 0);
  assert.ok(match.ball.vx < 0);
});

test("plays two timed halves, changes ends, and finishes at full time", () => {
  const match = createFootballMatch();
  const goalkeeper = match.players.find(
    (player) => player.team === "home" && player.number === 1,
  );
  const firstHalfGoalkeeperBaseX = goalkeeper.baseX;
  match.score.home = 3;

  while (match.phase === "first-half") stepFootballMatch(match, 0.05);

  assert.equal(match.matchMinute, FOOTBALL_HALF_MINUTES);
  assert.equal(match.phase, "halftime");
  assert.equal(match.finished, false);

  while (match.phase === "halftime") stepFootballMatch(match, 0.05);

  assert.equal(match.phase, "second-half");
  assert.equal(match.homeAttackDirection, -1);
  assert.equal(goalkeeper.baseX, FOOTBALL_FIELD.width - firstHalfGoalkeeperBaseX);
  assert.equal(match.kickoffTeam, "away");
  assert.equal(match.ball.owner.team, "away");
  assert.equal(match.tactics.away, "attacking");

  while (!match.finished) stepFootballMatch(match, 0.05);

  assert.equal(match.phase, "full-time");
  assert.equal(match.matchMinute, FOOTBALL_MATCH_MINUTES);
  assert.equal(match.finished, true);
  const finalScore = { ...match.score };
  stepFootballMatch(match, 0.05);
  assert.deepEqual(match.score, finalScore);
});

test("awards a goal to the correct team after the sides change ends", () => {
  const match = createFootballMatch();
  match.homeAttackDirection = -1;
  match.players.find((player) => player.team === "away" && player.number === 1).y = 250;
  match.ball.owner = null;
  match.ball.x = 35;
  match.ball.y = 340;
  match.ball.vx = -760;
  match.ball.vy = 0;
  match.ball.pickupCooldown = 1;

  stepFootballMatch(match, 0.05);

  assert.equal(match.score.home, 1);
  assert.equal(match.score.away, 0);
  assert.equal(match.kickoffTeam, "away");
});

test("through passes target the home team's current attacking direction", () => {
  const match = createFootballMatch();
  match.homeAttackDirection = -1;
  selectedFootballPlayer(match).x = 600;

  performFootballAction(match, "through");

  assert.ok(match.ball.vx < 0);
});

test("uses shot aim to change the ball's vertical direction", () => {
  const upward = createFootballMatch();
  const downward = createFootballMatch();
  selectedFootballPlayer(upward).y = 340;
  selectedFootballPlayer(downward).y = 340;

  performFootballAction(upward, "shoot", { y: -1 });
  performFootballAction(downward, "shoot", { y: 1 });

  assert.ok(upward.ball.vy < 0);
  assert.ok(downward.ball.vy > 0);
});

test("awards a penalty when a foul occurs in the defending team's box", () => {
  const match = createFootballMatch();
  const tackler = selectedFootballPlayer(match);
  const carrier = match.players.find(
    (player) => player.team === "away" && player.number === 10,
  );
  tackler.x = 120;
  tackler.y = 340;
  carrier.x = 110;
  carrier.y = 340;
  match.ball = {
    x: 92,
    y: 340,
    vx: 0,
    vy: 0,
    owner: { team: "away", playerId: carrier.id },
    pickupCooldown: 0,
  };

  performFootballAction(match, "tackle");
  assert.equal(match.setPiece.type, "penalty");
  assert.equal(match.setPiece.team, "away");

  while (match.setPiece) stepFootballMatch(match, 0.05);
  assert.equal(match.penaltyPending, "away");
  stepFootballMatch(match, 0.05);
  assert.equal(match.penaltyPending, null);
  assert.equal(match.ball.owner, null);
  assert.ok(match.ball.vx < 0);
});

test("awards a penalty when the computer fouls from behind inside the box", () => {
  const match = createFootballMatch();
  const carrier = selectedFootballPlayer(match);
  carrier.x = 900;
  carrier.y = 340;
  const tackler = match.players.find(
    (player) => player.team === "away" && player.position === "outfield",
  );
  for (const player of match.players.filter(
    (candidate) => candidate.team === "away" && candidate.id !== tackler.id,
  )) {
    player.x = 600;
  }
  tackler.x = 890;
  tackler.y = 340;
  match.ball = {
    x: 918,
    y: 340,
    vx: 0,
    vy: 0,
    owner: { team: "home", playerId: carrier.id },
    pickupCooldown: 0,
  };
  match.kickoffGrace = 0;

  stepFootballMatch(match, 0.016);

  assert.equal(match.setPiece.type, "penalty");
  assert.equal(match.setPiece.team, "home");
  assert.equal(tackler.yellowCards, 1);
});

test("requires the awarded team to shoot its penalty", () => {
  const match = createFootballMatch();
  const shooter = selectedFootballPlayer(match);
  match.penaltyPending = "home";
  match.ball.owner = { team: "home", playerId: shooter.id };

  performFootballAction(match, "pass");
  assert.equal(match.ball.owner.playerId, shooter.id);

  performFootballAction(match, "shoot");
  assert.equal(match.ball.owner, null);
  assert.equal(match.penaltyPending, null);
  assert.ok(match.ball.vx > 0);
});

test("plays advantage for a promising attack and awards the foul if possession is lost", () => {
  const match = createFootballMatch();
  const tackler = selectedFootballPlayer(match);
  const carrier = match.players.find(
    (player) => player.team === "away" && player.number === 10,
  );
  tackler.x = 310;
  tackler.y = 340;
  carrier.x = 300;
  carrier.y = 340;
  match.ball = {
    x: 282,
    y: 340,
    vx: 0,
    vy: 0,
    owner: { team: "away", playerId: carrier.id },
    pickupCooldown: 0,
  };

  performFootballAction(match, "tackle");
  assert.equal(match.pendingAdvantage.team, "away");
  assert.equal(match.setPiece, null);

  match.ball.owner = { team: "home", playerId: tackler.id };
  stepFootballMatch(match, 0.05);
  assert.equal(match.pendingAdvantage, null);
  assert.equal(match.setPiece.type, "free-kick");
  assert.equal(match.setPiece.team, "away");
});

test("a second yellow card sends the player off and selects an active teammate", () => {
  const match = createFootballMatch();
  const tackler = selectedFootballPlayer(match);
  const carrier = match.players.find(
    (player) => player.team === "away" && player.number === 10,
  );
  tackler.x = 525;
  tackler.y = 340;
  carrier.x = 510;
  carrier.y = 340;
  const commitFoul = () => {
    match.ball = {
      x: carrier.x,
      y: carrier.y,
      vx: 0,
      vy: 0,
      owner: { team: "away", playerId: carrier.id },
      pickupCooldown: 0,
    };
    match.setPiece = null;
    performFootballAction(match, "tackle");
  };

  commitFoul();
  assert.equal(tackler.yellowCards, 1);
  commitFoul();

  assert.equal(tackler.sentOff, true);
  assert.equal(tackler.yellowCards, 2);
  assert.notEqual(match.selectedPlayerId, tackler.id);
  assert.equal(match.fouls.home, 2);
  assert.equal(match.latestEvent.card, "red");
});

test("changes player movement speed when switching team tactics", () => {
  const balanced = createFootballMatch();
  const attacking = createFootballMatch();

  assert.equal(setFootballTactic(attacking, "attacking"), true);
  assert.equal(setFootballTactic(attacking, "invalid"), false);
  assert.equal(setFootballTactic(attacking, "defensive", "away"), true);
  assert.equal(attacking.tactics.away, "defensive");
  stepFootballMatch(balanced, 0.05, { x: 1 });
  stepFootballMatch(attacking, 0.05, { x: 1 });

  assert.ok(
    selectedFootballPlayer(attacking).x > selectedFootballPlayer(balanced).x,
  );
});

test("switches the currently selected player for the requested team", () => {
  const match = createFootballMatch();
  const oldAwayPlayer = selectedFootballPlayer(match, "away");

  switchFootballPlayer(match, "away");

  assert.notEqual(selectedFootballPlayer(match, "away").id, oldAwayPlayer.id);
  assert.equal(match.selectedPlayerId, selectedFootballPlayer(match).id);
});

test("awards throw-ins, corners, and goal kicks from the last touch", () => {
  const throwIn = createFootballMatch();
  throwIn.ball = { x: 500, y: 15, vx: 0, vy: -200, owner: null, pickupCooldown: 1 };
  throwIn.lastTouchTeam = "home";
  stepFootballMatch(throwIn, 0.05);
  assert.deepEqual(
    { type: throwIn.setPiece.type, team: throwIn.setPiece.team },
    { type: "throw-in", team: "away" },
  );
  while (throwIn.setPiece) stepFootballMatch(throwIn, 0.05);
  assert.equal(throwIn.ball.owner.team, "away");

  const corner = createFootballMatch();
  corner.ball = { x: 1048, y: 200, vx: 200, vy: 0, owner: null, pickupCooldown: 1 };
  corner.lastTouchTeam = "away";
  stepFootballMatch(corner, 0.05);
  assert.deepEqual(
    { type: corner.setPiece.type, team: corner.setPiece.team },
    { type: "corner", team: "home" },
  );

  const goalKick = createFootballMatch();
  goalKick.ball = { x: 1048, y: 200, vx: 200, vy: 0, owner: null, pickupCooldown: 1 };
  goalKick.lastTouchTeam = "home";
  stepFootballMatch(goalKick, 0.05);
  assert.deepEqual(
    { type: goalKick.setPiece.type, team: goalKick.setPiece.team },
    { type: "goal-kick", team: "away" },
  );
});

test("stops play for an offside receiver and restarts for the defending team", () => {
  const match = createFootballMatch();
  const passer = selectedFootballPlayer(match);
  const receiver = match.players.find(
    (player) => player.team === "home" && player.number === 11,
  );
  for (const player of match.players.filter((candidate) => candidate.team === "away")) {
    player.x = player.position === "goalkeeper" ? 1008 : 600;
    player.y = 340;
  }
  for (const player of match.players.filter(
    (candidate) => candidate.team === "home" && candidate.id !== passer.id,
  )) {
    player.x = 100;
    player.y = 340;
  }
  passer.x = 350;
  passer.y = 340;
  receiver.x = 800;
  receiver.y = 340;
  match.ball.owner = { team: "home", playerId: passer.id };

  performFootballAction(match, "through");
  assert.equal(match.pendingOffsidePlayerId, receiver.id);

  match.ball = { x: receiver.x, y: receiver.y, vx: 0, vy: 0, owner: null, pickupCooldown: 0 };
  stepFootballMatch(match, 0.016);

  assert.equal(match.setPiece.type, "offside");
  assert.equal(match.setPiece.team, "away");
});

test("calls a free kick for a foul tackle from behind", () => {
  const match = createFootballMatch();
  const tackler = selectedFootballPlayer(match);
  const carrier = match.players.find(
    (player) => player.team === "away" && player.number === 10,
  );
  tackler.x = 525;
  tackler.y = 340;
  carrier.x = 510;
  carrier.y = 340;
  match.ball = {
    x: carrier.x,
    y: carrier.y,
    vx: 0,
    vy: 0,
    owner: { team: "away", playerId: carrier.id },
    pickupCooldown: 0,
  };

  performFootballAction(match, "tackle");

  assert.deepEqual(
    { type: match.setPiece.type, team: match.setPiece.team },
    { type: "free-kick", team: "away" },
  );
});

test("limits halftime substitutions to five and preserves the replaced position", () => {
  const match = createFootballMatch();
  const outgoing = selectedFootballPlayer(match);
  const firstSubstitute = match.substitutes.find((player) => player.team === "home");

  assert.equal(makeFootballSubstitution(match, outgoing.id, firstSubstitute.id), false);
  match.phase = "halftime";
  assert.equal(makeFootballSubstitution(match, outgoing.id, firstSubstitute.id), true);
  assert.equal(selectedFootballPlayer(match).id, firstSubstitute.id);
  assert.equal(match.players.length, 22);
  assert.equal(match.players.filter((player) => player.team === "home").length, 11);
  assert.equal(match.substitutionsUsed.home, 1);

  for (let index = 1; index < 5; index += 1) {
    const nextOutgoing = match.players.find(
      (player) => player.team === "home" && player.position === "outfield",
    );
    const nextSubstitute = match.substitutes.find((player) => player.team === "home");
    assert.equal(makeFootballSubstitution(match, nextOutgoing.id, nextSubstitute.id), true);
  }
  const finalOutgoing = match.players.find((player) => player.team === "home");
  assert.equal(makeFootballSubstitution(match, finalOutgoing.id, "home-no-substitute"), false);
  assert.equal(match.substitutionsUsed.home, 5);
});

test("keeps the goalkeeper role when substituting the goalkeeper", () => {
  const match = createFootballMatch();
  match.phase = "halftime";
  const goalkeeper = match.players.find(
    (player) => player.team === "home" && player.position === "goalkeeper",
  );
  const substitute = match.substitutes.find((player) => player.team === "home");

  assert.equal(makeFootballSubstitution(match, goalkeeper.id, substitute.id), true);
  assert.equal(
    match.players.find((player) => player.team === "home" && player.position === "goalkeeper").id,
    substitute.id,
  );
});

test("allows up to five halftime substitutions for either team", () => {
  const match = createFootballMatch();
  match.phase = "halftime";
  const outgoing = selectedFootballPlayer(match, "away");
  const substitute = match.substitutes.find((player) => player.team === "away");
  match.ball.owner = { team: "away", playerId: outgoing.id };

  assert.equal(makeFootballSubstitution(match, outgoing.id, substitute.id), true);
  assert.equal(match.substitutionsUsed.away, 1);
  assert.equal(selectedFootballPlayer(match, "away").id, substitute.id);
  assert.equal(match.ball.owner.playerId, substitute.id);
});
