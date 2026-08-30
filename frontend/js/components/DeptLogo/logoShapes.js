import { getModeTheme, getRoleTheme, resolveShapeType } from "./logoColors.js";

const TAU = Math.PI * 2;

function alpha(hex, opacity) {
  const clean = hex.replace("#", "");
  const bigint = parseInt(clean, 16);
  const r = (bigint >> 16) & 255;
  const g = (bigint >> 8) & 255;
  const b = bigint & 255;
  return `rgba(${r}, ${g}, ${b}, ${Math.max(0, Math.min(1, opacity))})`;
}

function line(ctx, from, to, color, opacity, width = 1.4) {
  ctx.beginPath();
  ctx.moveTo(from.x, from.y);
  ctx.lineTo(to.x, to.y);
  ctx.strokeStyle = alpha(color, opacity);
  ctx.lineWidth = width;
  ctx.lineCap = "round";
  ctx.stroke();
}

function circle(ctx, x, y, radius, color, opacity = 1, fill = true, width = 1.5) {
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, TAU);
  if (fill) {
    ctx.fillStyle = alpha(color, opacity);
    ctx.fill();
  } else {
    ctx.strokeStyle = alpha(color, opacity);
    ctx.lineWidth = width;
    ctx.stroke();
  }
}

function polygonPoints(size, count, radius, rotation = -Math.PI / 2) {
  const center = size / 2;
  return Array.from({ length: count }, (_, i) => {
    const angle = rotation + (TAU * i) / count;
    return {
      x: center + Math.cos(angle) * radius,
      y: center + Math.sin(angle) * radius,
    };
  });
}

function drawStateOverlays(ctx, size, color, state, t, streamPhase, doneScale) {
  const center = size / 2;
  if (state === "streaming") {
    for (let k = 0; k < 3; k += 1) {
      const age = (streamPhase * 0.4 + k / 3) % 1;
      circle(ctx, center, center, size * 0.08 + age * size * 0.4, color, (1 - age) * 0.35, false, 1.4);
    }
  }

  if (state === "done") {
    ctx.save();
    ctx.translate(center, center);
    ctx.scale(doneScale, doneScale);
    ctx.translate(-center, -center);
    circle(ctx, center, center, size * 0.44, color, 0.25 + 0.08 * Math.sin(t * 1.5), false, 1.5);
    ctx.restore();
  }
}

function drawNodeSystem(ctx, size, color, state, t, streamPhase, doneScale) {
  const center = size / 2;
  const radius = size * 0.28;
  const nodeRadius = size * 0.07;
  const scale = state === "done" ? doneScale : 0.95 + 0.05 * ((Math.sin(t * 0.7) + 1) / 2);
  const outer = polygonPoints(size, 3, radius);
  const middle = { x: center, y: center };
  const nodes = [...outer, middle];
  const edges = [
    [outer[0], outer[1]],
    [outer[1], outer[2]],
    [outer[2], outer[0]],
    [middle, outer[0]],
    [middle, outer[1]],
    [middle, outer[2]],
  ];

  drawStateOverlays(ctx, size, color, state, t, streamPhase, doneScale);
  ctx.save();
  ctx.translate(center, center);
  ctx.scale(scale, scale);
  ctx.translate(-center, -center);

  edges.forEach(([from, to]) => {
    const lineOpacity = state === "thinking" ? 0.32 : 0.18 + 0.07 * ((Math.sin(t * 0.7) + 1) / 2);
    line(ctx, from, to, color, lineOpacity, size * 0.035);
  });

  if (state === "thinking") {
    edges.forEach(([from, to], i) => {
      const p = (t * 0.4 + i * 0.3) % 1;
      const x = from.x + (to.x - from.x) * p;
      const y = from.y + (to.y - from.y) * p;
      circle(ctx, x, y, size * 0.022, color, 0.85);
    });
  }

  nodes.forEach((node, i) => {
    const pulse = state === "thinking"
      ? 0.7 + 0.2 * ((Math.sin(t * 2.4 + i) + 1) / 2)
      : 0.55 + 0.35 * ((Math.sin(t * 0.9 + i * 0.9) + 1) / 2);
    circle(ctx, node.x, node.y, nodeRadius, color, pulse);
  });

  ctx.restore();

  if (state === "thinking") {
    for (let i = 0; i < 3; i += 1) {
      const angle = t * 2 + (TAU * i) / 3;
      circle(ctx, center + Math.cos(angle) * size * 0.4, center + Math.sin(angle) * size * 0.4, size * 0.055, color, 0.65);
    }
  }
}

function drawBrain(ctx, size, color, state, t, streamPhase, doneScale) {
  const center = size / 2;
  const outer = polygonPoints(size, 5, size * 0.28, -Math.PI / 2 + t * 0.04);
  const middle = { x: center, y: center };
  const scale = state === "done" ? doneScale : 1;

  drawStateOverlays(ctx, size, color, state, t, streamPhase, doneScale);
  ctx.save();
  ctx.translate(center, center);
  ctx.scale(scale, scale);
  ctx.translate(-center, -center);

  outer.forEach((point, i) => {
    line(ctx, point, outer[(i + 1) % outer.length], color, 0.28, size * 0.025);
    line(ctx, point, outer[(i + 2) % outer.length], color, 0.12, size * 0.018);
    line(ctx, point, middle, color, 0.2, size * 0.02);
  });
  outer.forEach((point, i) => {
    const pulse = 0.55 + 0.25 * ((Math.sin(t * 1.2 + i) + 1) / 2);
    circle(ctx, point.x, point.y, size * 0.05, color, pulse, false, size * 0.025);
  });
  circle(ctx, center, center, size * 0.07, color, 0.9);
  ctx.restore();
}

function drawHex(ctx, size, color, state, t, streamPhase, doneScale) {
  const center = size / 2;
  const rotationBoost = state === "thinking" ? 1.8 : state === "streaming" ? 1.3 : 1;
  const outer = polygonPoints(size, 6, size * 0.38, t * 0.2 * rotationBoost);
  const inner = polygonPoints(size, 6, size * 0.25, -t * 0.15 * rotationBoost + Math.PI / 6);

  drawStateOverlays(ctx, size, color, state, t, streamPhase, doneScale);
  ctx.beginPath();
  inner.forEach((point, i) => i ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y));
  ctx.closePath();
  ctx.fillStyle = alpha(color, 0.5);
  ctx.fill();

  [outer, inner].forEach((points, i) => {
    ctx.beginPath();
    points.forEach((point, j) => j ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y));
    ctx.closePath();
    ctx.strokeStyle = alpha(color, i === 0 ? 0.92 : 0.65);
    ctx.lineWidth = i === 0 ? size * 0.045 : size * 0.03;
    ctx.stroke();
  });
}

function drawOrbit(ctx, size, color, state, t, streamPhase, doneScale) {
  const center = size / 2;
  const scale = state === "done" ? doneScale : 1;
  drawStateOverlays(ctx, size, color, state, t, streamPhase, doneScale);
  ctx.save();
  ctx.translate(center, center);
  ctx.scale(scale, scale);
  ctx.translate(-center, -center);
  circle(ctx, center, center, size * 0.12, color, 0.9);

  [
    { rx: size * 0.28, ry: size * 0.16, speed: 1.0, offset: 0 },
    { rx: size * 0.38, ry: size * 0.22, speed: 0.7, offset: Math.PI / 3 },
  ].forEach((orbit) => {
    ctx.save();
    ctx.translate(center, center);
    ctx.rotate(orbit.offset);
    ctx.beginPath();
    ctx.ellipse(0, 0, orbit.rx, orbit.ry, 0, 0, TAU);
    ctx.strokeStyle = alpha(color, 0.3);
    ctx.lineWidth = size * 0.022;
    ctx.stroke();
    const a = t * orbit.speed;
    circle(ctx, Math.cos(a) * orbit.rx, Math.sin(a) * orbit.ry, size * 0.04, color, 0.85);
    ctx.restore();
  });
  ctx.restore();
}

function drawShield(ctx, size, color, state, t, streamPhase, doneScale) {
  const center = size / 2;
  const s = size;
  const pulse = state === "done" ? doneScale : 0.92 + 0.08 * ((Math.sin(t * 1.2) + 1) / 2);
  drawStateOverlays(ctx, size, color, state, t, streamPhase, doneScale);
  ctx.save();
  ctx.translate(center, center);
  ctx.scale(pulse, pulse);
  ctx.beginPath();
  ctx.moveTo(0, -0.38 * s);
  ctx.lineTo(0.28 * s, -0.18 * s);
  ctx.lineTo(0.28 * s, 0.08 * s);
  ctx.quadraticCurveTo(0.28 * s, 0.38 * s, 0, 0.42 * s);
  ctx.quadraticCurveTo(-0.28 * s, 0.38 * s, -0.28 * s, 0.08 * s);
  ctx.lineTo(-0.28 * s, -0.18 * s);
  ctx.closePath();
  ctx.strokeStyle = alpha(color, 0.9);
  ctx.lineWidth = size * 0.045;
  ctx.stroke();
  ctx.fillStyle = alpha(color, 0.16);
  ctx.fill();
  ctx.font = `${Math.max(10, size * 0.34)}px Inter, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillStyle = alpha(color, 0.95);
  ctx.fillText("D", 0, size * 0.03);
  ctx.restore();
}

function drawBook(ctx, size, color, state, t) {
  const center = size / 2;
  const width = size * 0.5;
  const height = size * 0.38;
  const left = center - width / 2;
  const top = center - height / 2;
  const lift = Math.sin(t) * size * 0.025;

  ctx.strokeStyle = alpha(color, 0.95);
  ctx.lineWidth = size * 0.06;
  ctx.lineJoin = "round";
  ctx.strokeRect(left, top - lift, width, height + lift);
  line(ctx, { x: center, y: top + size * 0.08 }, { x: center, y: top + height - size * 0.08 }, color, 0.9, size * 0.04);
  line(ctx, { x: left + size * 0.08, y: top + height * 0.38 }, { x: center - size * 0.06, y: top + height * 0.38 }, color, 0.65, size * 0.025);
  line(ctx, { x: left + size * 0.08, y: top + height * 0.62 }, { x: center - size * 0.06, y: top + height * 0.62 }, color, 0.65, size * 0.025);
}

function drawBolt(ctx, size, color, state, t) {
  const center = size / 2;
  const scale = 0.85 + 0.15 * ((Math.sin(t * 2) + 1) / 2);
  ctx.save();
  ctx.translate(center, center);
  ctx.scale(scale, scale);
  ctx.translate(-center, -center);
  ctx.beginPath();
  ctx.moveTo(size * 0.62, size * 0.08);
  ctx.lineTo(size * 0.36, size * 0.48);
  ctx.lineTo(size * 0.55, size * 0.48);
  ctx.lineTo(size * 0.36, size * 0.92);
  ctx.lineTo(size * 0.68, size * 0.42);
  ctx.lineTo(size * 0.48, size * 0.42);
  ctx.closePath();
  ctx.fillStyle = alpha(color, 0.95);
  ctx.fill();
  ctx.restore();
}

function drawRing(ctx, size, color, state, t, streamPhase, doneScale) {
  drawStateOverlays(ctx, size, color, state, t, streamPhase, doneScale);
  circle(ctx, size / 2, size / 2, size * 0.32, color, 0.8, false, size * 0.055);
  circle(ctx, size / 2, size / 2, size * 0.12, color, 0.8);
}

function drawDiamond(ctx, size, color, state, t, streamPhase, doneScale) {
  drawStateOverlays(ctx, size, color, state, t, streamPhase, doneScale);
  const points = polygonPoints(size, 4, size * 0.34, Math.PI / 4 + t * 0.1);
  ctx.beginPath();
  points.forEach((point, i) => i ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y));
  ctx.closePath();
  ctx.strokeStyle = alpha(color, 0.9);
  ctx.lineWidth = size * 0.045;
  ctx.stroke();
  circle(ctx, size / 2, size / 2, size * 0.08, color, 0.85);
}

export function drawLogo(ctx, options) {
  const {
    size,
    state = "idle",
    role = "faculty",
    mode = "rag",
    shapeType = "nodes",
    t = 0,
    streamPhase = 0,
    doneScale = 1,
  } = options;
  const modeTheme = getModeTheme(mode);
  const roleTheme = getRoleTheme(role);
  const resolvedShape = resolveShapeType(shapeType, role, mode);
  const color = shapeType === "mode" ? modeTheme.color : roleTheme.color;

  ctx.clearRect(0, 0, size, size);
  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  if (resolvedShape === "hex") drawHex(ctx, size, color, state, t, streamPhase, doneScale);
  else if (resolvedShape === "brain") drawBrain(ctx, size, color, state, t, streamPhase, doneScale);
  else if (resolvedShape === "book") drawBook(ctx, size, color, state, t);
  else if (resolvedShape === "bolt") drawBolt(ctx, size, color, state, t);
  else if (resolvedShape === "orbit") drawOrbit(ctx, size, color, state, t, streamPhase, doneScale);
  else if (resolvedShape === "shield") drawShield(ctx, size, color, state, t, streamPhase, doneScale);
  else if (resolvedShape === "ring") drawRing(ctx, size, color, state, t, streamPhase, doneScale);
  else if (resolvedShape === "diamond") drawDiamond(ctx, size, color, state, t, streamPhase, doneScale);
  else drawNodeSystem(ctx, size, color, state, t, streamPhase, doneScale);
}
