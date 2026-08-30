import { getModeTheme, getRoleTheme, normalizeMode, normalizeRole, resolveShapeType } from "./logoColors.js";
import {
  getLogoMode,
  getLogoRole,
  getLogoState,
  subscribeLogoConfig,
  subscribeLogoState,
} from "./logoState.js";
import { startLogoAnimation } from "./useLogoAnimation.js";

const mounted = new WeakMap();

function boolAttr(value, fallback = true) {
  if (value === undefined || value === null || value === "") return fallback;
  return String(value).toLowerCase() !== "false";
}

function readDataset(element) {
  return {
    size: Number(element.dataset.size || 28),
    shapeType: element.dataset.shape || "role",
    role: element.dataset.role || undefined,
    mode: element.dataset.mode || undefined,
    state: element.dataset.state || undefined,
    followGlobal: boolAttr(element.dataset.followGlobal, true),
    className: element.dataset.className || "",
  };
}

export class DeptLogo {
  constructor(target, options = {}) {
    this.root = target;
    this.options = { ...readDataset(target), ...options };
    this.canvas = document.createElement("canvas");
    this.canvas.className = "dept-logo-canvas";
    this.canvas.setAttribute("aria-hidden", "true");
    this.root.classList.add("dept-logo");
    if (this.options.className) this.root.classList.add(this.options.className);
    this.root.replaceChildren(this.canvas);
    this.animation = startLogoAnimation(this.canvas, this.resolvedOptions());
    this.unsubState = subscribeLogoState(() => this.refresh());
    this.unsubConfig = subscribeLogoConfig(() => this.refresh());
    this.refresh();
  }

  resolvedOptions() {
    const role = normalizeRole(this.options.role || getLogoRole());
    const mode = normalizeMode(this.options.mode || getLogoMode());
    const state = this.options.followGlobal ? getLogoState() : (this.options.state || "idle");
    const shapeType = resolveShapeType(this.options.shapeType, role, mode);
    const roleTheme = getRoleTheme(role);
    const usesModeColor = this.options.shapeType === "mode";
    const modeTheme = getModeTheme(mode);

    return {
      size: this.options.size,
      state,
      role,
      mode,
      shapeType,
      color: usesModeColor ? modeTheme.color : roleTheme.color,
      darkBg: roleTheme.darkBg,
    };
  }

  update(nextOptions = {}) {
    this.options = { ...this.options, ...nextOptions };
    this.refresh();
  }

  refresh() {
    const resolved = this.resolvedOptions();
    this.root.dataset.resolvedShape = resolved.shapeType;
    this.root.dataset.resolvedRole = resolved.role;
    this.root.dataset.resolvedMode = resolved.mode;
    this.root.dataset.resolvedState = resolved.state;
    this.root.style.setProperty("--dept-logo-color", resolved.color);
    this.root.style.setProperty("--dept-logo-dark-bg", resolved.darkBg);
    this.animation.update(resolved);
  }

  destroy() {
    this.unsubState?.();
    this.unsubConfig?.();
    this.animation.destroy();
    mounted.delete(this.root);
  }

  static mount(target, options = {}) {
    const existing = mounted.get(target);
    if (existing) {
      existing.update({ ...readDataset(target), ...options });
      return existing;
    }
    const instance = new DeptLogo(target, options);
    mounted.set(target, instance);
    return instance;
  }

  static hydrate(root = document) {
    root.querySelectorAll("[data-dept-logo]").forEach((element) => DeptLogo.mount(element));
  }
}

export function createDeptLogoMarkup({
  size = 28,
  shapeType = "role",
  role = "",
  mode = "",
  state = "idle",
  followGlobal = true,
  className = "",
} = {}) {
  return `
    <span
      class="dept-logo-placeholder ${className}"
      data-dept-logo
      data-size="${size}"
      data-shape="${shapeType}"
      data-role="${role}"
      data-mode="${mode}"
      data-state="${state}"
      data-follow-global="${followGlobal ? "true" : "false"}"
    ></span>
  `;
}

export function hydrateDeptLogos(root = document) {
  DeptLogo.hydrate(root);
}
