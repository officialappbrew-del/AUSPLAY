import { useEffect, useRef, useState } from "react";
import {
  createFootballMatch,
  FOOTBALL_FIELD,
  makeFootballSubstitution,
  performFootballAction,
  setFootballTactic,
  selectedFootballPlayer,
  stepFootballMatch,
} from "./footballGame.js";

const FIELD = FOOTBALL_FIELD;

function drawField(context, match) {
  const { width, height } = FIELD;
  context.clearRect(0, 0, width, height);
  context.fillStyle = "#24663d";
  context.fillRect(0, 0, width, height);
  for (let index = 0; index < 10; index += 1) {
    context.fillStyle = index % 2 ? "#ffffff08" : "#00000008";
    context.fillRect(index * (width / 10), 0, width / 10, height);
  }

  context.strokeStyle = "#e8f4e8cc";
  context.lineWidth = 3;
  context.strokeRect(14, 14, width - 28, height - 28);
  context.beginPath();
  context.moveTo(width / 2, 14);
  context.lineTo(width / 2, height - 14);
  context.stroke();
  context.beginPath();
  context.arc(width / 2, height / 2, 82, 0, Math.PI * 2);
  context.stroke();
  context.fillStyle = "#e8f4e8cc";
  context.beginPath();
  context.arc(width / 2, height / 2, 4, 0, Math.PI * 2);
  context.fill();

  for (const side of ["left", "right"]) {
    const goalX = side === "left" ? 14 : width - 14;
    const areaX = side === "left" ? 14 : width - 160;
    const smallAreaX = side === "left" ? 14 : width - 72;
    context.strokeRect(areaX, 205, 146, 270);
    context.strokeRect(smallAreaX, 270, 58, 140);
    context.strokeRect(goalX - (side === "left" ? 14 : 0), 278, 14, 124);
  }

  for (const player of match.players) {
    if (player.sentOff) continue;
    const selectedId = match.selectedPlayerIds?.[player.team] || match.selectedPlayerId;
    drawFootballer(context, player, player.id === selectedId);
  }

  context.beginPath();
  context.arc(match.ball.x, match.ball.y, 8, 0, Math.PI * 2);
  context.fillStyle = "#ffffff";
  context.fill();
  context.lineWidth = 2;
  context.strokeStyle = "#17232a";
  context.stroke();
  context.beginPath();
  context.arc(match.ball.x, match.ball.y, 2.5, 0, Math.PI * 2);
  context.fillStyle = "#17232a";
  context.fill();
}

function drawFootballer(context, player, selected) {
  const isHome = player.team === "home";
  const isGoalkeeper = player.position === "goalkeeper";
  const jersey = isGoalkeeper
    ? isHome ? "#2ac082" : "#ff765f"
    : isHome ? "#f2c64a" : "#e9eef2";
  const shorts = isHome ? "#182b46" : "#263e57";
  const socks = isHome ? "#f5d875" : "#e8edf2";
  const skinTones = ["#8b563c", "#a96c4b", "#bd8059", "#d39a72"];
  const hairTones = ["#211a18", "#34251f", "#59402d", "#191d24"];
  const paletteIndex = (player.number + (isHome ? 0 : 2)) % skinTones.length;
  const skin = skinTones[paletteIndex];
  const hair = hairTones[(player.number * 3 + (isHome ? 1 : 0)) % hairTones.length];
  const trim = isHome ? "#fff0a8" : "#8fa2b2";
  const shirtHighlight = isGoalkeeper
    ? isHome ? "#63d9a8" : "#ff9a86"
    : isHome ? "#ffdc68" : "#ffffff";
  const shirtShadow = isGoalkeeper
    ? isHome ? "#177a60" : "#bd4c3a"
    : isHome ? "#c99728" : "#aebac5";
  const bootColor = isHome ? "#f4f4f4" : "#1a1a1a";
  const bootAccent = isHome ? "#f2c64a" : "#e9eef2";

  // Animation: use player.speed if available, else a subtle idle bob
  const speed = typeof player.speed === "number" ? Math.max(0, Math.min(player.speed, 6)) : 0;
  const anim = (player.animPhase || 0) + performance.now() * 0.012 * (0.4 + speed * 0.35);
  const legSwing = Math.sin(anim) * (2 + speed * 1.6);
  const armSwing = Math.sin(anim + Math.PI) * (1.5 + speed * 1.2);
  const bob = Math.cos(anim * 2) * (0.4 + speed * 0.3);

  context.save();
  context.translate(player.x, player.y);
  context.rotate(player.facing || 0);

  // Ground shadow (soft, layered)
  const outerShadow = context.createRadialGradient(-2, 10, 2, -2, 10, 21);
  outerShadow.addColorStop(0, "rgba(4, 16, 10, 0.38)");
  outerShadow.addColorStop(1, "rgba(4, 16, 10, 0)");
  context.fillStyle = outerShadow;
  context.beginPath();
  context.ellipse(-2, 10, 21, 9.5, 0, 0, Math.PI * 2);
  context.fill();
  const innerShadow = context.createRadialGradient(-2, 11, 1, -2, 11, 15);
  innerShadow.addColorStop(0, "rgba(4, 16, 10, 0.28)");
  innerShadow.addColorStop(1, "rgba(4, 16, 10, 0)");
  context.fillStyle = innerShadow;
  context.beginPath();
  context.ellipse(-2, 11, 15, 6, 0, 0, Math.PI * 2);
  context.fill();

  // Selection ring
  if (selected) {
    context.save();
    context.strokeStyle = "rgba(255, 240, 168, 0.95)";
    context.lineWidth = 5;
    context.shadowColor = "rgba(255, 240, 168, 0.55)";
    context.shadowBlur = 9;
    context.beginPath();
    context.ellipse(-1, 2, 24, 16, 0, 0, Math.PI * 2);
    context.stroke();
    context.shadowBlur = 0;
    context.lineWidth = 2;
    context.setLineDash([5, 3]);
    context.beginPath();
    context.ellipse(-1, 2, 24, 16, 0, 0, Math.PI * 2);
    context.stroke();
    context.setLineDash([]);
    context.restore();
  }

  context.lineCap = "round";
  context.lineJoin = "round";

  // ---- LEGS (behind body) ----
  const drawLeg = (side, swing) => {
    const hipX = -4;
    const hipY = side * 4.5;
    const kneeX = -9 - swing * 0.35;
    const kneeY = side * 6.5;
    const ankleX = -14 - swing * 0.6;
    const ankleY = side * 7.2;

    // Thigh (shorts)
    context.strokeStyle = shorts;
    context.lineWidth = 5.2;
    context.beginPath();
    context.moveTo(hipX, hipY);
    context.quadraticCurveTo((hipX + kneeX) / 2, (hipY + kneeY) / 2 - side * 0.6, kneeX, kneeY);
    context.stroke();

    // Sock
    context.strokeStyle = socks;
    context.lineWidth = 3.6;
    context.beginPath();
    context.moveTo(kneeX, kneeY);
    context.lineTo(ankleX, ankleY);
    context.stroke();

    // Sock trim
    context.strokeStyle = trim;
    context.lineWidth = 0.9;
    context.beginPath();
    context.moveTo(kneeX + 0.5, kneeY);
    context.lineTo(kneeX - 1.5, kneeY + side * 0.4);
    context.stroke();

    // Boot
    context.fillStyle = bootColor;
    context.beginPath();
    context.ellipse(ankleX - 2.2, ankleY + side * 0.3, 3.4, 2.1, side * 0.25, 0, Math.PI * 2);
    context.fill();
    context.strokeStyle = "rgba(0,0,0,0.45)";
    context.lineWidth = 0.8;
    context.stroke();
    // Boot accent
    context.strokeStyle = bootAccent;
    context.lineWidth = 0.9;
    context.beginPath();
    context.moveTo(ankleX - 3.8, ankleY + side * 0.3);
    context.lineTo(ankleX - 0.8, ankleY + side * 0.2);
    context.stroke();
  };

  drawLeg(-1, legSwing);
  drawLeg(1, -legSwing);

  // ---- ARMS (behind torso, slightly offset) ----
  const drawArm = (side, swing) => {
    const shoulderX = 1;
    const shoulderY = side * 5.2;
    const elbowX = -2.5 - swing * 0.3;
    const elbowY = side * 8.6;
    const handX = -6 - swing * 0.5;
    const handY = side * 10.2;

    // Sleeve
    context.strokeStyle = jersey;
    context.lineWidth = 3.2;
    context.beginPath();
    context.moveTo(shoulderX, shoulderY);
    context.lineTo(elbowX, elbowY);
    context.stroke();

    // Sleeve cuff
    context.strokeStyle = trim;
    context.lineWidth = 1.1;
    context.beginPath();
    context.moveTo(elbowX, elbowY);
    context.lineTo(elbowX - 1.2, elbowY + side * 0.6);
    context.stroke();

    // Forearm (skin)
    context.strokeStyle = skin;
    context.lineWidth = 2.6;
    context.beginPath();
    context.moveTo(elbowX, elbowY);
    context.lineTo(handX, handY);
    context.stroke();

    // Hand
    context.fillStyle = skin;
    context.beginPath();
    context.arc(handX, handY, 1.6, 0, Math.PI * 2);
    context.fill();
    context.strokeStyle = "rgba(0,0,0,0.25)";
    context.lineWidth = 0.5;
    context.stroke();
  };

  drawArm(-1, armSwing);
  drawArm(1, -armSwing);

  // ---- TORSO ----
  const torsoGrad = context.createLinearGradient(-8, -8, 6, 8);
  torsoGrad.addColorStop(0, shirtShadow);
  torsoGrad.addColorStop(0.35, jersey);
  torsoGrad.addColorStop(0.65, shirtHighlight);
  torsoGrad.addColorStop(1, jersey);
  context.fillStyle = torsoGrad;
  context.beginPath();
  context.moveTo(4, -4.2);
  context.quadraticCurveTo(3.4, -8.4, -0.6, -8.6);
  context.quadraticCurveTo(-4, -8.2, -6.2, -6.6);
  context.lineTo(-9.2, -4.2);
  context.lineTo(-7.4, 0);
  context.lineTo(-9.2, 4.2);
  context.lineTo(-6.2, 6.6);
  context.quadraticCurveTo(-4, 8.2, -0.6, 8.6);
  context.quadraticCurveTo(3.4, 8.4, 4, 4.2);
  context.closePath();
  context.fill();
  context.strokeStyle = isHome ? "#8a6a1c" : "#5f7181";
  context.lineWidth = 1;
  context.stroke();

  // Jersey stripes / kit pattern
  context.save();
  context.beginPath();
  context.moveTo(4, -4.2);
  context.quadraticCurveTo(3.4, -8.4, -0.6, -8.6);
  context.quadraticCurveTo(-4, -8.2, -6.2, -6.6);
  context.lineTo(-9.2, -4.2);
  context.lineTo(-7.4, 0);
  context.lineTo(-9.2, 4.2);
  context.lineTo(-6.2, 6.6);
  context.quadraticCurveTo(-4, 8.2, -0.6, 8.6);
  context.quadraticCurveTo(3.4, 8.4, 4, 4.2);
  context.closePath();
  context.clip();

  // Vertical stripes (subtle)
  context.strokeStyle = isHome ? "rgba(255,255,255,0.10)" : "rgba(0,0,0,0.06)";
  context.lineWidth = 1.2;
  for (let i = -6; i <= 2; i += 2) {
    context.beginPath();
    context.moveTo(i, -9);
    context.lineTo(i - 1.5, 9);
    context.stroke();
  }

  // Collar
  context.strokeStyle = trim;
  context.lineWidth = 1.3;
  context.beginPath();
  context.moveTo(1.4, -6.2);
  context.quadraticCurveTo(-0.8, -7.4, -2.6, -5.6);
  context.moveTo(1.4, 6.2);
  context.quadraticCurveTo(-0.8, 7.4, -2.6, 5.6);
  context.stroke();

  // Chest sponsor block
  context.fillStyle = "rgba(255,255,255,0.16)";
  context.beginPath();
  context.roundRect(-5.2, -2.6, 4.2, 5.2, 1.1);
  context.fill();
  context.strokeStyle = "rgba(0,0,0,0.18)";
  context.lineWidth = 0.6;
  context.stroke();

  context.restore();

  // Number on chest/back
  context.fillStyle = trim;
  context.font = "700 5.4px system-ui, sans-serif";
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.fillText(String(player.number), -2.2, 0.4);

  // ---- HEAD ----
  const headY = bob;
  // Neck
  context.strokeStyle = skin;
  context.lineWidth = 3.2;
  context.beginPath();
  context.moveTo(5.4, headY);
  context.lineTo(7.4, headY);
  context.stroke();

  // Head base
  const headGrad = context.createRadialGradient(11.5, -1.4 + headY, 0.5, 10.4, headY, 5.4);
  headGrad.addColorStop(0, "#ffffff30");
  headGrad.addColorStop(0.35, skin);
  headGrad.addColorStop(1, "#00000022");
  context.fillStyle = headGrad;
  context.beginPath();
  context.ellipse(10.4, headY, 5.3, 4.8, 0, 0, Math.PI * 2);
  context.fill();
  context.strokeStyle = "rgba(40, 24, 18, 0.7)";
  context.lineWidth = 0.7;
  context.stroke();

  // Ear
  context.fillStyle = skin;
  context.beginPath();
  context.ellipse(7.6, headY + 0.2, 1.2, 1.6, 0, 0, Math.PI * 2);
  context.fill();
  context.strokeStyle = "rgba(40,24,18,0.4)";
  context.lineWidth = 0.4;
  context.stroke();

  // Hair (top-back cap)
  context.fillStyle = hair;
  context.beginPath();
  context.moveTo(6.4, -3.4 + headY);
  context.quadraticCurveTo(8.2, -6.4 + headY, 11.2, -4.4 + headY);
  context.quadraticCurveTo(14.6, -2.6 + headY, 14.2, 0.4 + headY);
  context.quadraticCurveTo(11.6, -1.4 + headY, 9.8, -1.2 + headY);
  context.quadraticCurveTo(7.8, -1.0 + headY, 6.4, -3.4 + headY);
  context.fill();
  // Hair highlight
  context.strokeStyle = "rgba(255,255,255,0.22)";
  context.lineWidth = 0.7;
  context.beginPath();
  context.moveTo(8.2, -3.8 + headY);
  context.quadraticCurveTo(10.2, -4.6 + headY, 12.2, -3.2 + headY);
  context.stroke();

  // Face features (subtle, top-down)
  context.fillStyle = "rgba(20, 14, 10, 0.75)";
  // Eyes (small dots, slightly forward-facing)
  context.beginPath();
  context.arc(12.6, -1.2 + headY, 0.55, 0, Math.PI * 2);
  context.arc(12.6, 1.2 + headY, 0.55, 0, Math.PI * 2);
  context.fill();
  // Brows
  context.strokeStyle = "rgba(20, 14, 10, 0.55)";
  context.lineWidth = 0.5;
  context.beginPath();
  context.moveTo(12.0, -2.0 + headY);
  context.lineTo(13.2, -1.8 + headY);
  context.moveTo(12.0, 2.0 + headY);
  context.lineTo(13.2, 1.8 + headY);
  context.stroke();
  // Mouth
  context.strokeStyle = "rgba(90, 40, 30, 0.7)";
  context.lineWidth = 0.55;
  context.beginPath();
  context.moveTo(12.9, 0.1 + headY);
  context.lineTo(12.9, 0.9 + headY);
  context.stroke();

  // Yellow card indicator (floating above)
  if (player.yellowCards > 0) {
    context.save();
    context.translate(-2, -15);
    context.fillStyle = "#ffd23f";
    context.beginPath();
    context.roundRect(-2.6, -3.6, 5.2, 7.2, 1);
    context.fill();
    context.strokeStyle = "#17202a";
    context.lineWidth = 0.8;
    context.stroke();
    context.fillStyle = "#17202a";
    context.font = "700 4px system-ui, sans-serif";
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillText(String(player.yellowCards), 0, 0.2);
    context.restore();
  }

  context.restore();
}

export default function FootballGame({
  playerName = "You",
  opponentName = "Computer",
  onClose,
  online = false,
  onlineMatch = null,
  onlineTeam = "home",
  onOnlineInput,
}) {
  const canvasRef = useRef(null);
  const matchRef = useRef(onlineMatch || createFootballMatch());
  const onlineInputRef = useRef(onOnlineInput);
  const onlineSendPendingRef = useRef(false);
  const pendingActionRef = useRef([]);
  const lastOnlineSendRef = useRef(0);
  const keysRef = useRef(new Set());
  const previousButtonsRef = useRef([]);
  const hasPossessionRef = useRef(true);
  const shotAimRef = useRef(0);
  const [controller, setController] = useState("");
  const [score, setScore] = useState(matchRef.current.score);
  const [finished, setFinished] = useState(false);
  const [notice, setNotice] = useState("");
  const [hasPossession, setHasPossession] = useState(true);
  const [matchMinute, setMatchMinute] = useState(0);
  const [phase, setPhase] = useState(matchRef.current.phase);
  const [tactic, setTactic] = useState(matchRef.current.tactics.home);
  const [outgoingPlayerId, setOutgoingPlayerId] = useState(
    selectedFootballPlayer(matchRef.current, onlineTeam)?.id || "",
  );
  const [substituteId, setSubstituteId] = useState(
    matchRef.current.substitutes.find((player) => player.team === onlineTeam)?.id || "",
  );
  const [selectedPlayerNumber, setSelectedPlayerNumber] = useState(10);
  const [shotAim, setShotAim] = useState(0);

  useEffect(() => {
    onlineInputRef.current = onOnlineInput;
  }, [onOnlineInput]);

  useEffect(() => {
    if (!online || !onlineMatch) return;
    matchRef.current = onlineMatch;
    setScore(onlineMatch.score);
    setFinished(onlineMatch.status === "finished");
    setMatchMinute(Math.floor(onlineMatch.matchMinute));
    setPhase(onlineMatch.phase);
    setTactic(onlineMatch.tactics?.[onlineTeam] || "balanced");
    const activePlayers = onlineMatch.players.filter(
      (player) => player.team === onlineTeam && !player.sentOff,
    );
    const teamSubstitutes = onlineMatch.substitutes.filter(
      (player) => player.team === onlineTeam,
    );
    const selectedPlayerId = selectedFootballPlayer(onlineMatch, onlineTeam)?.id
      || activePlayers[0]?.id
      || "";
    setOutgoingPlayerId((current) => (
      activePlayers.some((player) => player.id === current) ? current : selectedPlayerId
    ));
    setSubstituteId((current) => (
      teamSubstitutes.some((player) => player.id === current) ? current : teamSubstitutes[0]?.id || ""
    ));
    const hasTeamPossession = onlineMatch.ball.owner?.team === onlineTeam;
    hasPossessionRef.current = hasTeamPossession;
    setHasPossession(hasTeamPossession);
    setSelectedPlayerNumber(
      selectedFootballPlayer(onlineMatch, onlineTeam)?.number || 10,
    );
  }, [online, onlineMatch, onlineTeam]);

  function act(action) {
    if (online) {
      pendingActionRef.current.push({ action });
      return;
    }
    performFootballAction(matchRef.current, action, { y: shotAimRef.current });
    setSelectedPlayerNumber(selectedFootballPlayer(matchRef.current)?.number || 10);
    hasPossessionRef.current = matchRef.current.ball.owner?.team === "home";
    setHasPossession(hasPossessionRef.current);
  }

  function restart() {
    if (online) return;
    matchRef.current = createFootballMatch();
    previousButtonsRef.current = [];
    setScore(matchRef.current.score);
    setFinished(false);
    setMatchMinute(0);
    setPhase(matchRef.current.phase);
    setTactic(matchRef.current.tactics.home);
    setOutgoingPlayerId(matchRef.current.selectedPlayerId);
    setSubstituteId(matchRef.current.substitutes.find((player) => player.team === "home")?.id || "");
    hasPossessionRef.current = true;
    setHasPossession(true);
    setSelectedPlayerNumber(10);
    shotAimRef.current = 0;
    setShotAim(0);
    setNotice("");
  }

  function substitutePlayer() {
    if (online) {
      pendingActionRef.current.push({
        action: "substitute",
        outgoing_player_id: outgoingPlayerId,
        substitute_id: substituteId,
      });
      return;
    }
    if (!makeFootballSubstitution(matchRef.current, outgoingPlayerId, substituteId)) {
      setNotice("Substitutions are available at half-time, up to five per match.");
      return;
    }
    const nextSubstitute = matchRef.current.substitutes.find((player) => player.team === "home");
    setOutgoingPlayerId(matchRef.current.selectedPlayerId);
    setSubstituteId(nextSubstitute?.id || "");
    setSelectedPlayerNumber(selectedFootballPlayer(matchRef.current)?.number || 10);
    setNotice("Substitution made.");
  }

  function changeTactic(event) {
    const nextTactic = event.target.value;
    if (online) {
      setTactic(nextTactic);
      pendingActionRef.current.push({ action: "tactic", tactic: nextTactic });
      return;
    }
    if (!setFootballTactic(matchRef.current, nextTactic)) return;
    setTactic(nextTactic);
  }

  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context) return undefined;
    canvas.focus();

    let frameId;
    let previousTime = performance.now();
    let previousScore = { ...matchRef.current.score };
    let wasFinished = false;
    let previousMinute = -1;
    let previousPhase = matchRef.current.phase;
    let previousSetPiece = "";
    let previousEventSequence = 0;
    let currentController = "";

    const onKeyDown = (event) => {
      if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", " "].includes(event.key)) {
        event.preventDefault();
      }
      if (event.repeat || event.target instanceof HTMLButtonElement) return;
      const actions = {
        x: "pass",
        c: "shoot",
        z: "tackle",
        v: "through",
        tab: "switch",
      };
      if (actions[event.key.toLowerCase()] && !event.repeat) {
        event.preventDefault();
        act(actions[event.key.toLowerCase()]);
      }
      if (event.key.toLowerCase() === "q" || event.key.toLowerCase() === "e") {
        event.preventDefault();
        const adjustment = event.key.toLowerCase() === "q" ? -0.5 : 0.5;
        shotAimRef.current = Math.max(-1, Math.min(1, shotAimRef.current + adjustment));
        setShotAim(shotAimRef.current);
      }
      keysRef.current.add(event.key.toLowerCase());
    };
    const onKeyUp = (event) => keysRef.current.delete(event.key.toLowerCase());
    const onConnected = (event) => {
      currentController = event.gamepad.id;
      setController(currentController);
      setNotice("Controller connected: left stick to move, ✕ pass, ○ shoot.");
    };
    const onDisconnected = (event) => {
      const remaining = Array.from(navigator.getGamepads?.() || [])
        .find((gamepad) => gamepad?.connected);
      currentController = remaining?.id || "";
      setController(currentController);
      if (!currentController) setNotice("Controller disconnected. Keyboard controls are still available.");
    };

    function pollGamepad() {
      const gamepads = Array.from(navigator.getGamepads?.() || []);
      const gamepad = gamepads.find((candidate) => candidate?.connected);
      if (gamepad) {
        if (gamepad.id !== currentController) {
          currentController = gamepad.id;
          setController(currentController);
        }
        const pressed = (index) => Boolean(gamepad.buttons[index]?.pressed);
        const actions = [
          [0, "pass"],
          [1, "shoot"],
          [2, "tackle"],
          [3, "switch"],
          [4, "through"],
        ];
        for (const [index, action] of actions) {
          if (pressed(index) && !previousButtonsRef.current[index]) act(action);
        }
        previousButtonsRef.current = gamepad.buttons.map((button) => button.pressed);
        const rightStickY = gamepad.axes[3] || 0;
        if (Math.abs(rightStickY) > 0.2 && Math.abs(rightStickY - shotAimRef.current) > 0.12) {
          shotAimRef.current = Math.max(-1, Math.min(1, rightStickY));
          setShotAim(shotAimRef.current);
        }
        return {
          x: Math.abs(gamepad.axes[0] || 0) > 0.12 ? gamepad.axes[0] : 0,
          y: Math.abs(gamepad.axes[1] || 0) > 0.12 ? gamepad.axes[1] : 0,
        };
      }
      if (currentController) {
        currentController = "";
        setController("");
      }
      previousButtonsRef.current = [];
      return null;
    }

    function frame(time) {
      const deltaSeconds = Math.min((time - previousTime) / 1000, 0.05);
      previousTime = time;
      const gamepadInput = pollGamepad();
      const keys = keysRef.current;
      const keyX = Number(keys.has("arrowright") || keys.has("d"))
        - Number(keys.has("arrowleft") || keys.has("a"));
      const keyY = Number(keys.has("arrowdown") || keys.has("s"))
        - Number(keys.has("arrowup") || keys.has("w"));
      const magnitude = Math.hypot(keyX, keyY) || 1;
      const input = gamepadInput || {
        x: keyX / magnitude,
        y: keyY / magnitude,
      };
      if (online) {
        if (
          time - lastOnlineSendRef.current >= 100
          && !onlineSendPendingRef.current
          && onlineInputRef.current
          && matchRef.current.status === "active"
        ) {
          lastOnlineSendRef.current = time;
          onlineSendPendingRef.current = true;
          const command = pendingActionRef.current.shift() || {};
          Promise.resolve(onlineInputRef.current({
            ...input,
            ...command,
            aim_y: shotAimRef.current,
          }))
            .catch((error) => setNotice(`Online input failed: ${error.message}`))
            .finally(() => {
              onlineSendPendingRef.current = false;
            });
        }
      } else {
        stepFootballMatch(matchRef.current, deltaSeconds, input);
      }

      const rect = canvas.getBoundingClientRect();
      const pixelRatio = window.devicePixelRatio || 1;
      const canvasWidth = Math.max(1, Math.round(rect.width * pixelRatio));
      const canvasHeight = Math.max(1, Math.round(rect.height * pixelRatio));
      if (canvas.width !== canvasWidth || canvas.height !== canvasHeight) {
        canvas.width = canvasWidth;
        canvas.height = canvasHeight;
      }
      context.setTransform(canvasWidth / FIELD.width, 0, 0, canvasHeight / FIELD.height, 0, 0);
      drawField(context, matchRef.current);

      const currentScore = matchRef.current.score;
      const previousHomeScore = previousScore.home;
      if (
        currentScore.home !== previousScore.home
        || currentScore.away !== previousScore.away
      ) {
        previousScore = { ...currentScore };
        setScore(previousScore);
        const scoringTeam = currentScore.home > previousHomeScore ? "home" : "away";
        setNotice(online
          ? (scoringTeam === onlineTeam ? "Your team scored!" : `${opponentName} scored.`)
          : scoringTeam === "home" ? "Goal!" : "The computer scored.");
      }
      if (matchRef.current.finished !== wasFinished) {
        wasFinished = matchRef.current.finished;
        setFinished(wasFinished);
      }
      const currentMinute = Math.floor(matchRef.current.matchMinute);
      if (currentMinute !== previousMinute) {
        previousMinute = currentMinute;
        setMatchMinute(currentMinute);
      }
      if (matchRef.current.phase !== previousPhase) {
        previousPhase = matchRef.current.phase;
        setPhase(previousPhase);
        if (previousPhase === "halftime") setNotice("Half-time. The teams are changing ends.");
        if (previousPhase === "second-half") setNotice("The second half has started.");
        if (previousPhase === "full-time") setNotice("");
      }
      const currentSetPiece = matchRef.current.setPiece;
      const setPieceKey = currentSetPiece
        ? `${currentSetPiece.type}:${currentSetPiece.team}`
        : "";
      if (setPieceKey !== previousSetPiece) {
        previousSetPiece = setPieceKey;
        if (currentSetPiece) {
          const teamName = online
            ? currentSetPiece.team === onlineTeam ? "Your team" : opponentName
            : currentSetPiece.team === "home" ? "Your team" : "Computer";
          const restartNames = {
            "throw-in": "throw-in",
            corner: "corner kick",
            "goal-kick": "goal kick",
            "free-kick": "free kick",
            penalty: "penalty kick",
            offside: "indirect free kick for offside",
          };
          setNotice(`${teamName} ${restartNames[currentSetPiece.type]} · play resumes shortly.`);
        } else if (previousSetPiece) {
          setNotice("");
        }
      }
      const currentEvent = matchRef.current.latestEvent;
      const eventSequence = currentEvent?.sequence || 0;
      if (eventSequence !== previousEventSequence) {
        previousEventSequence = eventSequence;
        if (currentEvent?.type === "foul" || currentEvent?.type === "advantage") {
          const fouledTeam = online
            ? currentEvent.fouledTeam === onlineTeam ? "Your team" : opponentName
            : currentEvent.fouledTeam === "home" ? "Your team" : "Computer";
          const restartName = currentEvent.restartType === "penalty" ? "penalty" : "free kick";
          const cardNotice = currentEvent.card === "red"
            ? `Second yellow and red card for #${currentEvent.offenderNumber}.`
            : `Yellow card for #${currentEvent.offenderNumber}.`;
          setNotice(currentEvent.type === "advantage"
            ? `Advantage to ${fouledTeam}. ${cardNotice}`
            : `${cardNotice} ${fouledTeam} awarded a ${restartName}.`);
        } else if (currentEvent?.type === "advantage-ended") {
          const fouledTeam = online
            ? currentEvent.fouledTeam === onlineTeam ? "Your team" : opponentName
            : currentEvent.fouledTeam === "home" ? "Your team" : "Computer";
          const restartName = currentEvent.restartType === "penalty" ? "penalty" : "free kick";
          setNotice(`Advantage over. ${fouledTeam} awarded a ${restartName}.`);
        } else if (currentEvent?.type === "advantage-played") {
          setNotice("Advantage played.");
        } else if (currentEvent?.type === "tactic") {
          const teamName = currentEvent.team === onlineTeam ? "Your" : `${opponentName}'s`;
          setNotice(`${teamName} tactics changed to ${currentEvent.tactic}.`);
        } else if (currentEvent?.type === "substitution") {
          const teamName = currentEvent.team === onlineTeam ? "Your team" : opponentName;
          setNotice(`${teamName} substituted #${currentEvent.outgoingNumber} for #${currentEvent.substituteNumber}.`);
        }
      }
      const hasTeamPossession = matchRef.current.ball.owner?.team === (
        online ? onlineTeam : "home"
      );
      if (hasTeamPossession !== hasPossessionRef.current) {
        hasPossessionRef.current = hasTeamPossession;
        setHasPossession(hasTeamPossession);
      }
      frameId = window.requestAnimationFrame(frame);
    }

    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("gamepadconnected", onConnected);
    window.addEventListener("gamepaddisconnected", onDisconnected);
    frameId = window.requestAnimationFrame(frame);
    return () => {
      window.cancelAnimationFrame(frameId);
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("gamepadconnected", onConnected);
      window.removeEventListener("gamepaddisconnected", onDisconnected);
    };
  }, [online, onlineTeam]);

  const selectedPlayer = selectedFootballPlayer(
    matchRef.current,
    online ? onlineTeam : "home",
  );
  const homeYellows = matchRef.current.players
    .filter((player) => player.team === "home")
    .reduce((total, player) => total + player.yellowCards, 0);
  const awayYellows = matchRef.current.players
    .filter((player) => player.team === "away")
    .reduce((total, player) => total + player.yellowCards, 0);
  const onlineWinnerIds = matchRef.current.winner_user_ids || [];
  const onlineWinnerLabel = onlineWinnerIds.length === 0
    ? "Full time · Draw."
    : onlineWinnerIds.includes(matchRef.current[`${onlineTeam}_player_id`])
      ? "Full time · You win!"
      : `Full time · ${opponentName} wins.`;
  const homeName = online && onlineTeam === "away" ? opponentName : playerName;
  const awayName = online && onlineTeam === "away" ? playerName : opponentName;
  const controlledTeam = online ? onlineTeam : "home";
  const controlledSubstitutions = matchRef.current.substitutionsUsed[controlledTeam] || 0;
  const controlledSubstitutes = matchRef.current.substitutes
    .filter((player) => player.team === controlledTeam);
  const controlledPlayers = matchRef.current.players
    .filter((player) => player.team === controlledTeam);
  const displayHomeTeam = online ? onlineTeam : "home";
  const displayAwayTeam = displayHomeTeam === "home" ? "away" : "home";

  return (
    <section
      className={`game-section ${online ? "football-room-game-section" : "solo-game-section"} football-game-section`}
      aria-label="11-a-side football"
    >
      <div className="game-toolbar">
        <div>
          <p className="eyebrow">
            {online ? "ONLINE 1V1 · FULL TEAM" : "11-A-SIDE · VS COMPUTER"}
          </p>
          <h2>
            {homeName} {score.home} – {score.away} {awayName}
          </h2>
        </div>
        {!online && (
          <div className="room-actions">
            <button className="btn-secondary" type="button" onClick={restart}>Restart match</button>
            <button className="btn-secondary" type="button" onClick={onClose}>Back to games</button>
          </div>
        )}
      </div>
      <div className="football-status-row" role="status" aria-live="polite">
        <span>{controller ? `Controller: ${controller}` : "Controller not detected"}</span>
        <span>{hasPossession ? "Your team has the ball" : "Defend and win the ball"}</span>
        <span className="football-match-clock">{String(matchMinute).padStart(2, "0")}&apos;</span>
        <span>
          {phase === "first-half" ? "First half" : phase === "second-half" ? "Second half" : phase === "halftime" ? "Half-time" : "Full time"}
        </span>
        <label className="football-tactic-control">
          Tactics
          <select
            value={tactic}
            onChange={changeTactic}
            aria-label="Team tactics"
            disabled={finished}
          >
            <option value="balanced">Balanced</option>
            <option value="attacking">Attacking</option>
            <option value="defensive">Defensive</option>
          </select>
        </label>
        <span>Fouls: {matchRef.current.fouls[displayHomeTeam]}–{matchRef.current.fouls[displayAwayTeam]}</span>
        <span>Yellow cards: {displayHomeTeam === "home" ? homeYellows : awayYellows}–{displayAwayTeam === "home" ? homeYellows : awayYellows}</span>
        <span>Shot aim: {shotAim < -0.2 ? "high" : shotAim > 0.2 ? "low" : "center"}</span>
      </div>
      <canvas
        ref={canvasRef}
        className="football-pitch"
        aria-label="Top-down 11-a-side football pitch. Move your selected player and use the controller or keyboard."
        tabIndex={0}
      />
      {phase === "halftime" && (
        <div className="football-match-result football-half-time" role="status">
          <strong>Half-time · The teams are changing ends.</strong>
          <div className="football-substitution-controls">
            <label>
              Replace
              <select
                value={outgoingPlayerId}
                onChange={(event) => setOutgoingPlayerId(event.target.value)}
                disabled={controlledSubstitutions >= 5}
              >
                {controlledPlayers
                  .filter((player) => !player.sentOff)
                  .map((player) => (
                    <option key={player.id} value={player.id}>#{player.number}</option>
                  ))}
              </select>
            </label>
            <label>
              With
              <select
                value={substituteId}
                onChange={(event) => setSubstituteId(event.target.value)}
                disabled={!controlledSubstitutes.length || controlledSubstitutions >= 5}
              >
                {controlledSubstitutes.map((player) => (
                  <option key={player.id} value={player.id}>#{player.number}</option>
                ))}
              </select>
            </label>
            <button
              className="btn-secondary"
              type="button"
              disabled={
                !outgoingPlayerId
                || !substituteId
                || !controlledSubstitutes.length
                || controlledSubstitutions >= 5
                || finished
              }
              onClick={substitutePlayer}
            >
              Substitute ({5 - controlledSubstitutions} left)
            </button>
          </div>
        </div>
      )}
      {finished && (
        <div className="football-match-result" role="status">
          <strong>
            {online
              ? onlineWinnerLabel
              : score.home === score.away
              ? "Full time · Draw."
              : score.home > score.away
                ? "Full time · You win!"
                : "Full time · The computer wins."}
          </strong>
          {!online && <button className="btn" type="button" onClick={restart}>Play again</button>}
        </div>
      )}
      <div className="football-match-controls">
        <strong>
          {notice || (matchRef.current.penaltyPending === onlineTeam
            ? "Penalty kick: press Circle or C to shoot."
            : hasPossession
              ? online
                ? `Move your ${onlineTeam} team into space and attack the current goal.`
                : "Move into space and attack the current goal."
              : "Move close and press Square to tackle.")}
        </strong>
        <span>PS4 pad: left stick move · right stick aim · ✕ pass · ○ shoot · △ switch · □ tackle · L1 through pass</span>
        <span>Keyboard: WASD/arrows move · X pass · Q/E aim · C shoot · V through pass · Z tackle · Tab switch</span>
        {selectedPlayer && <span>Selected player: #{selectedPlayerNumber}</span>}
      </div>
    </section>
  );
}