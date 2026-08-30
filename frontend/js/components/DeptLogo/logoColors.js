export const ROLE_THEMES = {
  student: {
    color: "#3b82f6",
    darkBg: "#0d1f3c",
    shapeType: "orbit",
    pillBg: "#3b82f622",
    pillColor: "#3b82f6",
    pillBorder: "#3b82f655",
  },
  faculty: {
    color: "#19c37d",
    darkBg: "#0d2b22",
    shapeType: "nodes",
    pillBg: "#19c37d22",
    pillColor: "#19c37d",
    pillBorder: "#19c37d55",
  },
  admin: {
    color: "#a855f7",
    darkBg: "#1e0d3c",
    shapeType: "shield",
    pillBg: "#a855f722",
    pillColor: "#a855f7",
    pillBorder: "#a855f755",
  },
};

export const MODE_THEMES = {
  rag: {
    label: "Academic RAG Mode",
    color: "#19c37d",
    background: "#19c37d",
    text: "#ffffff",
    shapeType: "brain",
  },
  docs: {
    label: "Document Mode",
    color: "#f59e0b",
    background: "#f59e0b",
    text: "#1a1a1a",
    shapeType: "book",
  },
  general: {
    label: "General Chat",
    color: "#60a5fa",
    background: "#60a5fa",
    text: "#0d1a2b",
    shapeType: "bolt",
  },
};

export function normalizeRole(role) {
  const value = String(role || "faculty").trim().toLowerCase();
  if (value === "hod" || value === "admin") return "admin";
  if (value === "student") return "student";
  return "faculty";
}

export function normalizeMode(mode) {
  const value = String(mode || "rag").trim().toLowerCase();
  if (value === "documents" || value === "document" || value === "docs") return "docs";
  if (value === "chat" || value === "general") return "general";
  return "rag";
}

export function getRoleTheme(role) {
  return ROLE_THEMES[normalizeRole(role)];
}

export function getModeTheme(mode) {
  return MODE_THEMES[normalizeMode(mode)];
}

export function resolveShapeType(shapeType, role, mode) {
  if (shapeType === "role") return getRoleTheme(role).shapeType;
  if (shapeType === "mode") return getModeTheme(mode).shapeType;
  return shapeType || getRoleTheme(role).shapeType;
}
