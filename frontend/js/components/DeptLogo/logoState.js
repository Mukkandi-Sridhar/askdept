import { normalizeMode, normalizeRole } from "./logoColors.js";

export const LOGO_STATES = {
  IDLE: "idle",
  THINKING: "thinking",
  STREAMING: "streaming",
  DONE: "done",
};

let logoState = LOGO_STATES.IDLE;
let logoRole = normalizeRole(localStorage.getItem("department_ai_role") || "faculty");
let logoMode = normalizeMode(localStorage.getItem("department_ai_mode") || "rag");
let doneTimer = null;

const stateListeners = new Set();
const configListeners = new Set();

function notifyState() {
  stateListeners.forEach((listener) => listener(logoState));
}

function notifyConfig() {
  configListeners.forEach((listener) => listener({ role: logoRole, mode: logoMode }));
}

export function getLogoState() {
  return logoState;
}

export function setLogoState(nextState) {
  const next = Object.values(LOGO_STATES).includes(nextState) ? nextState : LOGO_STATES.IDLE;
  if (doneTimer) {
    clearTimeout(doneTimer);
    doneTimer = null;
  }
  logoState = next;
  notifyState();
  if (next === LOGO_STATES.DONE) {
    doneTimer = setTimeout(() => {
      logoState = LOGO_STATES.IDLE;
      doneTimer = null;
      notifyState();
    }, 2000);
  }
}

export function subscribeLogoState(listener) {
  stateListeners.add(listener);
  listener(logoState);
  return () => stateListeners.delete(listener);
}

export function getLogoRole() {
  return logoRole;
}

export function setLogoRole(role) {
  const next = normalizeRole(role);
  if (next === logoRole) return;
  logoRole = next;
  localStorage.setItem("department_ai_role", next);
  notifyConfig();
}

export function getLogoMode() {
  return logoMode;
}

export function setLogoMode(mode) {
  const next = normalizeMode(mode);
  if (next === logoMode) return;
  logoMode = next;
  localStorage.setItem("department_ai_mode", next);
  notifyConfig();
}

export function subscribeLogoConfig(listener) {
  configListeners.add(listener);
  listener({ role: logoRole, mode: logoMode });
  return () => configListeners.delete(listener);
}
