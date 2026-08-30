import { drawLogo } from "./logoShapes.js";

export class LogoAnimation {
  constructor(canvas, options = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.options = { size: 28, state: "idle", role: "faculty", mode: "rag", shapeType: "nodes", ...options };
    this.t = 0;
    this.streamPhase = 0;
    this.doneFrame = this.options.state === "done" ? 0 : 20;
    this.rafId = null;
    this.dpr = 0;
    this.loop = this.loop.bind(this);
    this.setupCanvas();
    this.rafId = requestAnimationFrame(this.loop);
  }

  setupCanvas() {
    const size = Number(this.options.size) || 28;
    const dpr = window.devicePixelRatio || 1;
    if (this.dpr === dpr && this.canvas.width === size * dpr && this.canvas.height === size * dpr) return;
    this.dpr = dpr;
    this.canvas.width = size * dpr;
    this.canvas.height = size * dpr;
    this.canvas.style.width = `${size}px`;
    this.canvas.style.height = `${size}px`;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  update(nextOptions = {}) {
    const previousState = this.options.state;
    this.options = { ...this.options, ...nextOptions };
    if (previousState !== this.options.state && this.options.state === "done") {
      this.doneFrame = 0;
    }
    this.setupCanvas();
  }

  isVisible() {
    return this.canvas.isConnected && !document.hidden && this.canvas.getClientRects().length > 0;
  }

  loop() {
    if (this.isVisible()) {
      const state = this.options.state || "idle";
      const size = Number(this.options.size) || 28;
      const doneScale = state === "done" ? Math.min(1, this.doneFrame / 20) : 1;

      drawLogo(this.ctx, {
        ...this.options,
        size,
        t: this.t,
        streamPhase: this.streamPhase,
        doneScale,
      });

      if (state === "idle") this.t += 0.025;
      else if (state === "thinking") this.t += 0.04;
      else if (state === "streaming") {
        this.t += 0.035;
        this.streamPhase += 0.05;
      } else if (state === "done") {
        this.t += 0.025;
        this.doneFrame = Math.min(20, this.doneFrame + 1);
      }
    }
    this.rafId = requestAnimationFrame(this.loop);
  }

  destroy() {
    if (this.rafId) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }
}

export function startLogoAnimation(canvas, options) {
  return new LogoAnimation(canvas, options);
}
