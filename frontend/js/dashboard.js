import { getIdToken } from "https://www.gstatic.com/firebasejs/12.7.0/firebase-auth.js";
import { fetchSessions, fetchSessionHistory, subscribeToSessions, fetchProfile } from "./api.js";
import { requireAuth } from "./shell.js";
import { state, currentUid } from "./session.js";
import {
  getCachedProfile,
  setCachedProfile,
  isProfileEqual,
  getCachedSessions,
  setCachedSessions,
} from "./cache.js";
import { createDeptLogoMarkup, hydrateDeptLogos } from "./components/DeptLogo/index.js";
import {
  LOGO_STATES,
  setLogoRole,
  setLogoState,
} from "./components/DeptLogo/logoState.js";
import { getRoleTheme, normalizeRole } from "./components/DeptLogo/logoColors.js";

const conversation = [];
let currentSessionId = null;
let unsubSessions = null;
let lastSessions = []; 
const BASE_STORAGE_KEY = "department_ai_v2_msg_";
function getStorageKey(uid) { return BASE_STORAGE_KEY + (uid || "anon"); }

// Global cached role for UI elements
let userRole = "student";
let activeAbortController = null;
let shouldAutoScroll = true;

const SEND_ICON = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><line x1="5" y1="12" x2="19" y2="12"></line><polyline points="12 5 19 12 12 19"></polyline></svg>';
const STOP_ICON = '<span class="stop-square" aria-hidden="true"></span>';
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function configureMarkdownRenderer() {
  if (!window.marked || window.marked.__departmentAiConfigured) return;
  const renderer = new window.marked.Renderer();
  renderer.code = (code, lang) => {
    const validLang = lang || 'text';
    const highlighted = window.hljs ? window.hljs.highlightAuto(code).value : code;
    return `
      <div class="code-block-container">
        <div class="code-block-header">
          <span class="code-lang">${validLang}</span>
          <button class="copy-btn" onclick="copyToClipboard(this, \`${btoa(code)}\`)">
             Copy code
          </button>
        </div>
        <div class="code-block-body">
          <pre><code class="hljs language-${validLang}">${highlighted}</code></pre>
        </div>
      </div>
    `;
  };
  window.marked.setOptions({ renderer, breaks: true, gfm: true });
  window.marked.__departmentAiConfigured = true;
}

window.copyToClipboard = (btn, base64Code) => {
  const code = atob(base64Code);
  navigator.clipboard.writeText(code).then(() => {
    const originalText = btn.innerHTML;
    btn.innerHTML = 'Copied!';
    setTimeout(() => { btn.innerHTML = originalText; }, 2000);
  });
};

function setText(selector, value) {
  const element = document.querySelector(selector);
  if (element) {
    element.textContent = value || "";
  }
}

function applyRoleTheme(role) {
  const normalized = normalizeRole(role);
  const theme = getRoleTheme(normalized);
  userRole = normalized;
  setLogoRole(normalized);
  document.documentElement.style.setProperty("--role-primary", theme.color);
  document.documentElement.style.setProperty("--role-dark-bg", theme.darkBg);
  document.documentElement.style.setProperty("--role-pill-bg", theme.pillBg);
  document.documentElement.style.setProperty("--role-pill-color", theme.pillColor);
  document.documentElement.style.setProperty("--role-pill-border", theme.pillBorder);
  document.body.dataset.userRole = normalized;
  hydrateDeptLogos(document);
}

function saveConversation() {
  const uid = state.user?.uid;
  if (!uid) return;
  const snapshot = conversation.filter(m => !m.pending).map(m => ({
    role: m.role,
    text: m.text,
    data: m.data || {},
    intent: m.intent || null,
    toolUsed: m.toolUsed || null,
    durationMs: m.durationMs || 0,
    traceId: m.traceId || "",
  }));
  sessionStorage.setItem(getStorageKey(uid), JSON.stringify(snapshot));
  if (currentSessionId) sessionStorage.setItem(`current_session_id_${uid}`, currentSessionId);
}

function loadConversation(uid) {
  if (!uid) return;
  const raw = sessionStorage.getItem(getStorageKey(uid));
  currentSessionId = sessionStorage.getItem(`current_session_id_${uid}`);
  if (!raw) return;
  try {
    const parsed = JSON.parse(raw);
    conversation.length = 0;
    parsed.forEach(item => {
      const text = String(item.text || "");
      if (item.role === "assistant" && text.includes("Department Alert (Faculty View)")) return;
      conversation.push({ id: crypto.randomUUID(), ...item });
    });
  } catch (e) {}
}

function loadTurnsIntoConversation(turns = []) {
  conversation.length = 0;
  turns.forEach(turn => {
    conversation.push({ id: crypto.randomUUID(), role: "user", text: turn.query || turn.message || "" });
    conversation.push({
      id: crypto.randomUUID(),
      role: "assistant",
      text: turn.answer || "",
      data: turn.data || {},
      intent: turn.intent || "agent",
      toolUsed: turn.tool_used || turn.toolUsed || null,
      durationMs: turn.duration_ms || turn.durationMs || 0,
      traceId: turn.trace_id || turn.traceId || "",
    });
  });
}

async function loadLatestConversationFromBackend(uid) {
  if (!uid) return false;
  try {
    const sessions = await fetchSessions();
    const sessionList = Array.isArray(sessions.data) ? sessions.data : [];
    refreshHistorySidebar(sessionList);
    if (!sessionList.length) return false;

    const latest = sessionList[0];
    const history = await fetchSessionHistory(latest.id);
    const turns = Array.isArray(history.data) ? history.data : [];
    if (!turns.length) return false;

    currentSessionId = latest.id;
    loadTurnsIntoConversation(turns);
    return true;
  } catch (error) {
    console.warn("Backend session restore failed, using local tab cache.", error);
    return false;
  }
}

function updateScrollButton() {
  const button = document.querySelector("#scroll-bottom-btn");
  if (button) button.hidden = shouldAutoScroll;
}

function scrollConversationToBottom(force = false) {
  const feed = document.querySelector("#conversation-feed");
  if (!feed) return;
  if (!force && !shouldAutoScroll) {
    updateScrollButton();
    return;
  }
  shouldAutoScroll = true;
  feed.scrollTo({ top: feed.scrollHeight, behavior: "smooth" });
  updateScrollButton();
}

function setupScrollBehavior() {
  const feed = document.querySelector("#conversation-feed");
  const button = document.querySelector("#scroll-bottom-btn");
  if (!feed) return;
  feed.addEventListener("scroll", () => {
    const distanceFromBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight;
    shouldAutoScroll = distanceFromBottom < 120;
    updateScrollButton();
  }, { passive: true });
  button?.addEventListener("click", () => scrollConversationToBottom(true));
}

function closeMobileSidebar() {
  document.body.classList.remove("sidebar-open");
  document.querySelector("#sidebar-backdrop")?.setAttribute("hidden", "");
  hideUserMenu();
}

function openMobileSidebar() {
  document.body.classList.add("sidebar-open");
  document.querySelector("#sidebar-backdrop")?.removeAttribute("hidden");
}

function hideUserMenu() {
  const userMenu = document.querySelector("#user-menu");
  if (userMenu) userMenu.style.display = "none";
}

function setupSidebarBehavior() {
  const mobileButton = document.querySelector("#mobile-menu-btn");
  const backdrop = document.querySelector("#sidebar-backdrop");
  const collapseButton = document.querySelector("#sidebar-collapse-btn");

  mobileButton?.addEventListener("click", openMobileSidebar);
  backdrop?.addEventListener("click", closeMobileSidebar);
  collapseButton?.addEventListener("click", () => {
    const collapsed = document.body.classList.toggle("sidebar-collapsed");
    collapseButton.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
    hideUserMenu();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeMobileSidebar();
  });
}

function getChatBody() {
  return document.querySelector("#chat-thread");
}

function setRagStatus(status = "connected") {
  const dot = document.querySelector(".rag-status-dot");
  if (!dot) return;
  dot.classList.remove("searching", "error");
  if (status === "searching") {
    dot.classList.add("searching");
    dot.title = "RAG is working";
  } else if (status === "error") {
    dot.classList.add("error");
    dot.title = "RAG connection needs attention";
  } else {
    dot.title = "RAG Connected";
  }
}

function setComposerBusy(isBusy) {
  const input = document.querySelector("#question");
  const sendButton = document.querySelector("#send-button");
  if (input) input.disabled = isBusy;
  if (!sendButton) return;

  sendButton.innerHTML = isBusy ? STOP_ICON : SEND_ICON;
  sendButton.disabled = isBusy ? false : !(input?.value.trim());
  sendButton.classList.toggle("is-stopping", isBusy);
  sendButton.classList.toggle("ready", isBusy || Boolean(input?.value.trim()));
  sendButton.setAttribute("aria-label", isBusy ? "Stop response" : "Send message");
}

function stopActiveRequest() {
  if (!activeAbortController) return;
  activeAbortController.abort();
  activeAbortController = null;
  setRagStatus("connected");
  setLogoState(LOGO_STATES.DONE);
  setComposerBusy(false);
}

function sanitizeHtml(html) {
  return window.DOMPurify ? window.DOMPurify.sanitize(html) : html;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function renderMarkdown(text) {
  configureMarkdownRenderer();
  if (!window.marked) {
    const p = document.createElement("p");
    p.textContent = text || "";
    return p.outerHTML;
  }
  return sanitizeHtml(window.marked.parse(text || ""));
}

function toolDisplayName(tool) {
  const names = {
    get_student_profile: "student profile",
    search_students: "student records",
    search_department_documents: "department documents",
    update_student_data: "student record update",
    get_audit_log: "audit log",
    list_documents: "uploaded documents",
  };
  return names[tool] || tool || "tool";
}

function toolSummaryLabel(tool) {
  const labels = {
    get_student_profile: "Fetched student profile",
    search_students: "Searched student records",
    search_department_documents: "Searched department documents",
    update_student_data: "Updated student record",
    get_audit_log: "Read audit log",
    list_documents: "Listed uploaded documents",
  };
  return labels[tool] || `Used ${toolDisplayName(tool)}`;
}

function normalizeActivityEvent(input, detail = "") {
  if (typeof input === "string") return { label: input, detail };
  return input || { label: "Working...", detail };
}

function insertThinkingCard() {
  const chatBody = getChatBody();
  if (!chatBody) return null;
  const row = document.createElement("div");
  row.className = "msg-row thinking-msg-row";
  row.innerHTML = `
    <div class="msg-avatar ai">${createDeptLogoMarkup({ size: 28, shapeType: "role", followGlobal: true })}</div>
    <div class="agent-activity is-live" data-has-tool="false">
      <p class="agent-thinking-text">Thinking about your question...</p>
    </div>
  `;
  const card = row.querySelector(".agent-activity");
  chatBody.appendChild(row);
  hydrateDeptLogos(row);
  scrollConversationToBottom();
  return card;
}

function setActivitySummary(card, label, meta = "") {
  if (!card) return;
  const text = card.querySelector(".agent-thinking-text");
  if (!text) return;
  const cleanLabel = label || "Working...";
  text.textContent = meta ? `${cleanLabel} ${meta}` : cleanLabel;
}

function addStep(card, input) {
  if (!card) return;
  const event = normalizeActivityEvent(input);
  if (event.tool) {
    card.dataset.hasTool = "true";
    card.dataset.lastTool = event.tool;
  }
  setActivitySummary(card, event.label || "Working...");
  scrollConversationToBottom();
}

function completeStep(card, input, fallbackDetail = "") {
  if (!card) return;
  const event = normalizeActivityEvent(input, fallbackDetail);
  if (event.tool) {
    card.dataset.hasTool = "true";
    card.dataset.lastTool = event.tool;
  }
  const detail = String(event.detail || fallbackDetail || "").trim();
  const label = detail && !detail.toLowerCase().startsWith("tool:") ? detail : event.label;
  if (card.classList.contains("is-live")) setActivitySummary(card, label || "Working...");
}

function finalizeThinkingCard(card, ms) {
  if (!card) return;
  const row = card.closest(".thinking-msg-row");
  const hasTool = card.dataset.hasTool === "true";
  if (!hasTool) {
    row?.remove();
    return;
  }
  card.classList.remove("is-live");
  card.classList.add("is-complete");
  const tool = card.dataset.lastTool || "";
  setActivitySummary(card, toolSummaryLabel(tool), ms ? `${ms}ms` : "");
}

function removeThinkingActivity(card) {
  if (!card) return;
  card.querySelector(".agent-thinking-text")?.remove();
  card.closest(".thinking-msg-row")?.remove();
}

function studentDataFromResponse(data) {
  if (!data || typeof data !== "object") return null;
  return data.student_context || data.academic || (data.reg_no || data.cgpa || data.backlogs ? data : null);
}

function cgpaClass(cgpa) {
  const value = Number(cgpa);
  if (Number.isNaN(value)) return "";
  if (value >= 8) return "good";
  if (value >= 6) return "warn";
  return "bad";
}

function riskClass(risk) {
  const value = String(risk || "").toLowerCase();
  if (value.includes("low")) return "good";
  if (value.includes("medium")) return "warn";
  if (value.includes("high")) return "bad";
  return "";
}

function humanizeFieldName(field) {
  return String(field || "")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

function formatStudentValue(value) {
  if (value === null || value === undefined || value === "") return "-";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function renderStudentDataCard(data) {
  const student = studentDataFromResponse(data);
  if (!student) return "";
  const backlogs = Number(student.backlogs || 0);
  const cgpa = student.cgpa ?? "-";
  const risk = student.risk || student.performance || "Low";
  const placement = student.placement || student.eligibility?.eligible && "Eligible" || "Not screened";
  const shownFields = new Set(["name", "reg_no", "cgpa", "backlogs", "risk", "performance", "placement", "eligibility"]);
  const dynamicFields = Object.entries(student)
    .filter(([key]) => !shownFields.has(key))
    .slice(0, 12);
  return `
    <div class="student-data-card">
      <div class="student-card-header">
        <strong>${escapeHtml(student.name || "Student")}</strong>
        <span>${escapeHtml(student.reg_no || "")}</span>
      </div>
      <div class="student-card-grid">
        <div><span>CGPA</span><strong class="${cgpaClass(cgpa)}">${escapeHtml(cgpa)}</strong></div>
        <div><span>Backlogs</span><strong class="${backlogs === 0 ? "good" : "bad"}">${backlogs === 0 ? "OK 0" : `X ${backlogs}`}</strong></div>
        <div><span>Risk</span><strong class="risk-pill ${riskClass(risk)}">${escapeHtml(risk)}</strong></div>
        <div><span>Placement</span><strong>${escapeHtml(placement)}</strong></div>
        ${dynamicFields.map(([key, value]) => `
          <div>
            <span>${escapeHtml(humanizeFieldName(key))}</span>
            <strong>${escapeHtml(formatStudentValue(value))}</strong>
          </div>
        `).join("")}
      </div>
    </div>
  `;
}

function messageMetaChips(intent, toolUsed, durationMs) {
  return [];
}

function renderAnswerMarkup(text, data, intent, toolUsed, durationMs, shouldAnimate = false) {
  const chips = messageMetaChips(intent, toolUsed, durationMs);
  return `
    <div class="answer-stack">
      <div class="answer-bubble">${shouldAnimate ? '<span class="blinking-cursor"></span>' : renderMarkdown(text)}</div>
      ${renderStudentDataCard(data)}
      ${chips.length ? `<div class="answer-chips">${chips.map(chip => `<span class="answer-chip">${escapeHtml(chip)}</span>`).join("")}</div>` : ""}
      <div class="answer-actions">
        <button type="button" class="answer-action-btn" data-action="copy"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>Copy</button>
        <button type="button" class="answer-action-btn" data-action="up"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3H14z"/><path d="M7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3"/></svg>Good</button>
        <button type="button" class="answer-action-btn" data-action="down"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3H10z"/><path d="M17 2h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17"/></svg>Bad</button>
        <button type="button" class="answer-action-btn" data-action="regenerate"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>Retry</button>
      </div>
    </div>
  `;
}

function bindAnswerActions(row, text) {
  row.querySelector('[data-action="copy"]')?.addEventListener("click", async (event) => {
    await navigator.clipboard.writeText(text || "");
    event.currentTarget.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>Copied`;
    setTimeout(() => { event.currentTarget.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>Copy`; }, 1400);
  });
  const feedbackButtons = row.querySelectorAll('[data-action="up"], [data-action="down"]');
  feedbackButtons.forEach((button) => {
    button.addEventListener("click", async (event) => {
      const selectedButton = event.currentTarget;
      const score = selectedButton.dataset.action === "up" ? 1 : 0;
      feedbackButtons.forEach((feedbackButton) => {
        feedbackButton.disabled = true;
        feedbackButton.setAttribute("aria-disabled", "true");
      });
      selectedButton.classList.add("feedback-active");
      selectedButton.setAttribute("aria-pressed", "true");
      await sendFeedback(row.dataset.traceId, score);
    });
  });
  row.querySelector('[data-action="regenerate"]')?.addEventListener("click", () => {
    const lastUser = [...conversation].reverse().find((msg) => msg.role === "user");
    if (!lastUser?.text) return;
    window.fillPrompt(lastUser.text);
    document.querySelector("#chat-form")?.requestSubmit();
  });
}

async function sendFeedback(traceId, score) {
  if (!traceId) return;
  try {
    const token = await getIdToken(state.user, false);
    await fetch("/feedback", {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ trace_id: traceId, score }),
    });
  } catch (e) {
    console.warn("Feedback failed", e);
  }
}

function showAnswerActions(row) {
  row?.querySelector(".answer-actions")?.classList.add("visible");
}

async function animateAnswerText(bubble, text) {
  const words = String(text || "").split(/(\s+)/);
  let accumulated = "";
  for (let index = 0; index < words.length; index += 1) {
    accumulated += words[index];
    if (index % 4 !== 0 && index < words.length - 1) continue;
    bubble.innerHTML = `${renderMarkdown(accumulated)}<span class="blinking-cursor"></span>`;
    scrollConversationToBottom();
    await delay(10);
  }
  bubble.innerHTML = renderMarkdown(text);
}

async function renderAnswer(text, data, intent, toolUsed, durationMs, options = {}) {
  const chatBody = getChatBody();
  if (!chatBody) return;
  const row = document.createElement("div");
  row.className = "msg-row answer-msg-row";
  row.dataset.traceId = options.traceId || "";
  const shouldAnimate = Boolean(options.animate) && String(text || "").length > 0 && String(text || "").length < 4500;
  row.innerHTML = `
    <div class="msg-avatar ai">${createDeptLogoMarkup({ size: 28, shapeType: "role", followGlobal: true })}</div>
    ${renderAnswerMarkup(text, data, intent, toolUsed, durationMs, shouldAnimate)}
  `;
  chatBody.appendChild(row);
  hydrateDeptLogos(row);
  const bubble = row.querySelector(".answer-bubble");
  if (bubble && shouldAnimate) {
    await animateAnswerText(bubble, text || "");
  }
  bindAnswerActions(row, text);
  if (options.showActions !== false) showAnswerActions(row);
  conversation.push({
    id: crypto.randomUUID(),
    role: "assistant",
    text: text || "",
    data: data || {},
    intent: intent || "agent",
    toolUsed: toolUsed || null,
    durationMs: durationMs || 0,
    traceId: options.traceId || "",
  });
  saveConversation();
  scrollConversationToBottom();
  return row;
}

function renderAlert(text) {
  if (!text) return;
  const chatBody = getChatBody();
  if (!chatBody) return;
  const row = document.createElement("div");
  row.className = "msg-row alert-msg-row";
  row.innerHTML = `
    <div class="msg-avatar ai">${createDeptLogoMarkup({ size: 28, shapeType: "role", followGlobal: true })}</div>
    <div class="alert-card">${renderMarkdown(text)}</div>
  `;
  chatBody.appendChild(row);
  hydrateDeptLogos(row);
  scrollConversationToBottom();
}

function createStreamingAnswerRow() {
  const chatBody = getChatBody();
  if (!chatBody) return null;
  const row = document.createElement("div");
  row.className = "msg-row answer-msg-row streaming-answer-row";
  row.innerHTML = `
    <div class="msg-avatar ai">${createDeptLogoMarkup({ size: 28, shapeType: "role", followGlobal: true })}</div>
    <div class="answer-stack">
      <div class="answer-bubble"><span class="blinking-cursor"></span></div>
    </div>
  `;
  chatBody.appendChild(row);
  hydrateDeptLogos(row);
  scrollConversationToBottom();
  return {
    row,
    bubble: row.querySelector(".answer-bubble"),
    text: "",
  };
}

function appendStreamingAnswer(stream, chunk) {
  if (!stream) return;
  stream.text += chunk || "";
  stream.bubble.innerHTML = `${renderMarkdown(stream.text)}<span class="blinking-cursor"></span>`;
  scrollConversationToBottom();
}

async function sendMessage(message, history = [], sessionId = null, signal = null) {
  if (!state.user) throw new Error("Please sign in first.");
  setRagStatus("searching");
  try {
    const buildRequest = async (forceRefresh = false) => ({
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${await getIdToken(state.user, forceRefresh)}`,
      },
      body: JSON.stringify({ message, history, session_id: sessionId, stream: true }),
      signal,
    });
    let response = await fetch("/chat", await buildRequest(false));
    if (response.status === 401) {
      response = await fetch("/chat", await buildRequest(true));
    }

    if (!response.ok || !response.body) {
      const text = await response.text();
      throw new Error(text || "Server error");
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let doneSeen = false;
    let firstSseSeen = false;
    let streamingAnswer = null;
    let finalAnswerRow = null;
    let answerReceived = false;
    const thinkingCard = insertThinkingCard();

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (const line of lines) {
        if (!line.startsWith("data: ")) continue;
        const raw = line.slice(6).trim();
        if (!raw) continue;
        if (raw === "[DONE]") {
          doneSeen = true;
          setLogoState(LOGO_STATES.DONE);
          if (finalAnswerRow) showAnswerActions(finalAnswerRow);
          if (streamingAnswer && !answerReceived) {
            removeThinkingActivity(thinkingCard);
            streamingAnswer.row.remove();
            finalAnswerRow = await renderAnswer(streamingAnswer.text || "", {}, "agent", null, 0);
          }
          break;
        }

        if (!firstSseSeen) {
          firstSseSeen = true;
          setLogoState(LOGO_STATES.STREAMING);
        }

        const event = JSON.parse(raw);
        if (event.type === "done") {
          doneSeen = true;
          setLogoState(LOGO_STATES.DONE);
          if (finalAnswerRow) showAnswerActions(finalAnswerRow);
          if (streamingAnswer && !answerReceived) {
            removeThinkingActivity(thinkingCard);
            streamingAnswer.row.remove();
            finalAnswerRow = await renderAnswer(streamingAnswer.text || "", {}, "agent", null, 0);
          }
          break;
        } else if (event.type === "step" && event.status === "start") {
          addStep(thinkingCard, event);
        } else if (event.type === "step" && event.status === "done") {
          completeStep(thinkingCard, event);
        } else if (event.type === "alert") {
          renderAlert(event.text || event.content || "");
        } else if (event.type === "chunk") {
          removeThinkingActivity(thinkingCard);
          if (!streamingAnswer) streamingAnswer = createStreamingAnswerRow();
          appendStreamingAnswer(streamingAnswer, event.content || event.text || "");
        } else if (event.type === "answer") {
          answerReceived = true;
          if (streamingAnswer) streamingAnswer.row.remove();
          removeThinkingActivity(thinkingCard);
          finalAnswerRow = await renderAnswer(event.text || "", event.data, event.intent, event.tool_used, event.duration_ms, {
            animate: !streamingAnswer,
            showActions: false,
            traceId: event.trace_id || "",
          });
        } else if (event.type === "error") {
          throw new Error(event.text || event.content || "Chat failed.");
        }
      }
      if (doneSeen) break;
    }
    if (!doneSeen) setLogoState(LOGO_STATES.DONE);
    setRagStatus("connected");
  } catch (err) {
    if (err?.name === "AbortError") {
      setRagStatus("connected");
      setLogoState(LOGO_STATES.DONE);
      throw err;
    }
    setRagStatus("error");
    throw err;
  }
}

function getRoleColor(role) {
  return getRoleTheme(role).color;
}

function _renderSidebarFallback() {
  // Use Firebase auth user as the data source
  const firebaseUser = state.user;

  const fallbackName = (firebaseUser?.displayName)
                    || (firebaseUser?.email?.split("@")[0])
                    || "Department User";

  const fallbackEmail = firebaseUser?.email || "";

  // Read role from the default already in the DOM
  // (it is already "Student" from hardcoded HTML)
  const roleEl = document.querySelector("#user-role-badge");
  const fallbackRole = roleEl?.textContent?.trim() || "Student";

  // Remove skeleton -- always, even on failure
  const nameEl = document.querySelector("#user-display-name");
  if (nameEl) {
    nameEl.classList.remove("user-name-skeleton");
    nameEl.textContent = fallbackName;
  }

  // Set avatar initial from fallback name
  const avatarEl = document.querySelector("#user-initials");
  if (avatarEl) {
    const parts = fallbackName.trim().split(" ");
    const initial = (
      (parts[0]?.[0] || "") + (parts[1]?.[0] || "")
    ).toUpperCase() || "U";
    avatarEl.textContent = initial;
  }

  // Apply role color theme using existing function
  const role = normalizeRole(fallbackRole.toLowerCase());
  applyRoleTheme(role);
  renderFacultyNav(role);

  console.warn(
    "Sidebar rendered from Firebase fallback (not /me).",
    { fallbackName, fallbackEmail, fallbackRole }
  );
}

function renderFacultyNav(role) {
  const slot = document.querySelector("#faculty-nav-slot");
  if (!slot) return;
  const normalizedRole = normalizeRole(role);
  if (normalizedRole === "faculty" || normalizedRole === "admin") {
    slot.innerHTML = `
      <a class="sidebar-nav-item" href="/documents">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none"
             stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
          <polyline points="14 2 14 8 20 8"></polyline>
        </svg>
        <span>Document Upload</span>
      </a>
      <a class="sidebar-nav-item" href="/rag-admin" data-rag-admin-link>
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none"
             stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <rect x="2" y="3" width="20" height="14" rx="2"></rect>
          <path d="M8 21h8M12 17v4"></path>
        </svg>
        <span>RAG Admin</span>
      </a>
      <a class="sidebar-nav-item" href="/observability">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none"
             stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <line x1="18" y1="20" x2="18" y2="10"/>
          <line x1="12" y1="20" x2="12" y2="4"/>
          <line x1="6" y1="20" x2="6" y2="14"/>
        </svg>
        <span>Observability</span>
      </a>`;
  } else {
    slot.innerHTML = "";
  }
}

function renderSidebarProfile(data) {
  const role = normalizeRole(data.role || "student");
  applyRoleTheme(role);
  renderFacultyNav(role);

  const name = data.academic?.name || data.name || "Department User";
  setText("#user-display-name", name);

  const nameEl = document.querySelector("#user-display-name");
  if (nameEl) nameEl.classList.remove("user-name-skeleton");

  setText("#user-role-badge", role.toUpperCase());

  const avatarEl = document.querySelector("#user-initials");
  if (avatarEl) {
    avatarEl.style.backgroundColor = getRoleColor(role);
    avatarEl.style.borderColor = getRoleColor(role);
    const parts = name.split(" ");
    avatarEl.textContent = (parts[0][0] + (parts[1]?.[0] || "")).toUpperCase();
  }

  updateEmptyStateGreeting(role);
  setupStarterGrid(role);
}

function updateEmptyStateGreeting(role) {
  const greetingEl = document.querySelector("#dynamic-greeting");
  if (!greetingEl) return;
  const normalized = normalizeRole(role);
  if (normalized === "faculty" || normalized === "admin") {
    greetingEl.textContent = "How can I assist you today?";
  } else {
    greetingEl.textContent = "What would you like to know?";
  }
}
function renderBrandMarks() {
  hydrateDeptLogos(document);
}

function renderConversation() {
  const thread = document.querySelector("#chat-thread");
  const welcome = document.querySelector("#welcome-screen");
  const composerArea = document.querySelector("#composer-area");
  const mainView = document.querySelector(".main-view");
  if (!thread) return;
  renderBrandMarks();

  const isEmpty = conversation.length === 0;
  if (welcome) {
    welcome.style.display = isEmpty ? "flex" : "none";
  }
  
  // Transition composer position
  if (composerArea) {
    if (isEmpty) composerArea.classList.add("floating");
    else composerArea.classList.remove("floating");
  }
  if (mainView) {
    if (isEmpty) mainView.classList.add("empty-state-active");
    else mainView.classList.remove("empty-state-active");
  }

  thread.querySelectorAll(".msg-row").forEach(n => n.remove());
  
  conversation.forEach(msg => {
    const row = document.createElement("div");
    row.className = "msg-row";
    row.dataset.traceId = msg.traceId || "";
    const inner = document.createElement("div");
    inner.className = "msg-content";

    if (msg.role === 'user') {
      row.classList.add("user-msg-row");
      inner.classList.add("user-bubble");
      const avatar = document.createElement("div");
      avatar.className = "msg-avatar user-circle";
      avatar.style.backgroundColor = getRoleColor(userRole);
      avatar.textContent = document.querySelector("#user-initials")?.textContent || "U";
      
      const p = document.createElement("p");
      p.textContent = msg.text || "";
      inner.appendChild(p);
      row.appendChild(inner);
      row.appendChild(avatar);
      row.style.justifyContent = "flex-end";
      row.style.textAlign = "right";
    } else {
      row.classList.add("assistant-msg-row");
      const avatar = document.createElement("div");
      avatar.className = "msg-avatar ai";
      avatar.innerHTML = createDeptLogoMarkup({
        size: 28,
        shapeType: "role",
        state: msg.pending ? LOGO_STATES.THINKING : LOGO_STATES.IDLE,
        followGlobal: Boolean(msg.pending),
      });
      let contentElement = inner;
      
      if (msg.pending && !msg.text) {
        inner.innerHTML = `<div class="thinking-container"><div class="dot"></div><div class="dot"></div><div class="dot"></div></div>`;
      } else {
        row.classList.add("answer-msg-row");
        const answerTemplate = document.createElement("template");
        answerTemplate.innerHTML = renderAnswerMarkup(
          msg.text || "",
          msg.data || {},
          msg.intent || "agent",
          msg.toolUsed || null,
          msg.durationMs || 0,
          false,
        );
        contentElement = answerTemplate.content.firstElementChild || inner;
        if (msg.pending) {
          const cursor = document.createElement("span");
          cursor.className = "blinking-cursor";
          contentElement.querySelector(".answer-bubble")?.appendChild(cursor);
        }
      }
      row.appendChild(avatar);
      row.appendChild(contentElement);
    }
    thread.appendChild(row);
    if (msg.role !== "user" && !msg.pending) {
      bindAnswerActions(row, msg.text || "");
      showAnswerActions(row);
    }
  });

  hydrateDeptLogos(thread);
  saveConversation();
  scrollConversationToBottom();
}

async function handleChat(e) {
  e.preventDefault();
  if (activeAbortController) {
    stopActiveRequest();
    return;
  }
  const input = document.querySelector("#question");
  const text = input?.value.trim() || "";
  if (!text) return;

  if (!currentSessionId) currentSessionId = crypto.randomUUID();

  const history = conversation.map(m => ({ role: m.role, content: m.text })).slice(-10);
  activeAbortController = new AbortController();
  shouldAutoScroll = true;
  setLogoState(LOGO_STATES.THINKING);
  conversation.push({ id: crypto.randomUUID(), role: "user", text });

  if (input) {
    input.value = "";
    input.style.height = "auto";
  }
  setComposerBusy(true);
  
  renderConversation();
  scrollConversationToBottom(true);

  try {
    await sendMessage(text, history, currentSessionId, activeAbortController.signal);
  } catch (err) {
    if (err?.name !== "AbortError") {
      await renderAnswer(`**Error:** ${err.message}`, {}, "error", null, 0);
    }
  } finally {
    activeAbortController = null;
    setComposerBusy(false);
    input?.focus();
  }
}

function refreshHistorySidebar(sessions) {
  if (sessions) lastSessions = sessions;
  const list = document.querySelector("#history-list");
  if (!list) return;

  const uid = currentUid();
  if (uid && sessions) setCachedSessions(uid, sessions);

  if (lastSessions.length === 0) {
    list.innerHTML = `<div style="padding:20px; text-align:center; font-size:12px; color:#676767;">No recent chats</div>`;
    return;
  }
  list.replaceChildren();
  lastSessions.forEach((s) => {
    const item = document.createElement("div");
    item.className = `history-item ${s.id === currentSessionId ? "active" : ""}`;
    item.textContent = s.title || "New Chat";
    item.addEventListener("click", () => window.selectSession(s.id));
    list.appendChild(item);
  });
}

function renderCachedSessions(uid) {
  const cached = getCachedSessions(uid);
  if (cached && cached.length > 0) {
    lastSessions = cached;
    refreshHistorySidebar();
  }
}

window.selectSession = async (id) => {
  if (id === currentSessionId) return;
  const res = await fetchSessionHistory(id);
  if (res.status === "answered") {
    currentSessionId = id;
    conversation.length = 0;
    (res.data || []).forEach(turn => {
      conversation.push({ id: crypto.randomUUID(), role: "user", text: turn.query });
      conversation.push({ id: crypto.randomUUID(), role: "assistant", text: turn.answer });
    });
    renderConversation();
    shouldAutoScroll = true;
    scrollConversationToBottom(true);
    refreshHistorySidebar();
    closeMobileSidebar();
  }
};

function setupInteractions() {
  const form = document.querySelector("#chat-form");
  const input = document.querySelector("#question");
  const sendBtn = document.querySelector("#send-button");
  const userRow = document.querySelector("#user-profile-row");
  const userMenu = document.querySelector("#user-menu");
  const settingsButton = document.querySelector("#settings-button");
  const attachFileButton = document.querySelector("#attach-file-button");
  const searchDocumentsButton = document.querySelector("#search-documents-button");

  if (form) form.onsubmit = handleChat;
  if (sendBtn) {
    sendBtn.addEventListener("click", (event) => {
      if (!activeAbortController) return;
      event.preventDefault();
      stopActiveRequest();
    });
  }
  if (input) {
    input.oninput = () => {
      input.style.height = "auto";
      input.style.height = input.scrollHeight + "px";
      if (activeAbortController) return;
      const hasText = input.value.trim() !== "";
      sendBtn.disabled = !hasText;
      if (hasText) sendBtn.classList.add("ready");
      else sendBtn.classList.remove("ready");
    };
    input.onkeydown = (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        form.requestSubmit();
      }
    };
  }
  if (userRow && userMenu) {
    userRow.onclick = (e) => {
      e.stopPropagation();
      userMenu.style.display = userMenu.style.display === "none" ? "block" : "none";
    };
    document.addEventListener("click", () => { userMenu.style.display = "none"; });
  }
  settingsButton?.addEventListener("click", () => {
    window.location.href = "/profile";
  });
  attachFileButton?.addEventListener("click", () => {
    window.location.href = "/documents";
  });
  searchDocumentsButton?.addEventListener("click", () => {
    window.fillPrompt("Search department documents for ");
  });

  const newChatBtn = document.querySelector("#new-chat-button");
  if (newChatBtn) {
    newChatBtn.onclick = () => {
      stopActiveRequest();
      currentSessionId = null;
      conversation.length = 0;
      const uid = state.user?.uid;
      if (uid) {
         sessionStorage.removeItem(getStorageKey(uid));
         sessionStorage.removeItem(`current_session_id_${uid}`);
      }
      renderConversation();
      shouldAutoScroll = true;
      scrollConversationToBottom(true);
      closeMobileSidebar();
      input?.focus();
    };
  }
}

function setupStarterGrid(role = userRole) {
  const grid = document.querySelector("#starter-grid");
  if (!grid) return;
  const normalizedRole = normalizeRole(role);
  const starters = normalizedRole === "faculty" || normalizedRole === "admin"
    ? [
        { title: "Top 5 students by CGPA", prompt: "Show top 5 students by CGPA" },
        { title: "Students with backlogs", prompt: "Which students have more than 2 backlogs?" },
        { title: "Attendance summary", prompt: "Show attendance summary for all students" },
        { title: "Upload a document", prompt: "How do I upload a department document?" },
      ]
    : [
        { title: "Do I have backlogs?", prompt: "Do I have backlogs?" },
        { title: "What is my CGPA?", prompt: "What is my CGPA?" },
        { title: "Am I placement ready?", prompt: "Am I placement ready?" },
        { title: "Show documents", prompt: "Show documents" },
      ];
  grid.replaceChildren();
  starters.forEach((s) => {
    const chip = document.createElement("div");
    chip.className = "starter-chip";
    chip.textContent = s.title;
    chip.addEventListener("click", () => {
      shouldAutoScroll = true;
      window.fillPrompt(s.prompt);
      document.querySelector("#chat-form")?.requestSubmit();
    });
    grid.appendChild(chip);
  });
}

window.fillPrompt = (text) => {
  const input = document.querySelector("#question");
  if (input) {
    input.value = text;
    input.dispatchEvent(new Event('input'));
    input.focus();
  }
};

async function init() {
  configureMarkdownRenderer();
  applyRoleTheme(userRole);
  renderBrandMarks();
  setRagStatus("connected");
  setupInteractions();
  setupScrollBehavior();
  setupSidebarBehavior();
  setupStarterGrid();

  requireAuth({
    async onReady(user) {
      if (!user) {
        if (unsubSessions) unsubSessions();
        return;
      }
      const restoredFromBackend = await loadLatestConversationFromBackend(user.uid);
      if (!restoredFromBackend) loadConversation(user.uid);
      renderConversation();

      const uid = user.uid;
      const cached = getCachedProfile(uid);

      // INSTANT RENDER: show cached profile immediately if available
      if (cached?.data) {
        renderSidebarProfile(cached.data);
        renderCachedSessions(uid);
      }

      // BACKGROUND REFRESH: fetch fresh data silently
      try {
        let profile;
        try {
          profile = await fetchProfile();
        } catch (e) {
          if (e.message.includes("Invalid Firebase token")) {
            console.warn("Stale token detected. Retrying with force refresh...");
            profile = await fetchProfile(true);
          } else {
            throw e;
          }
        }

        if (profile.status === "answered") {
          const freshData = profile.data || {};

          // Only update UI if data actually changed from cache
          if (!cached?.data || !isProfileEqual(cached.data, freshData)) {
            renderSidebarProfile(freshData);
            setupStarterGrid(freshData.role || userRole);
            renderConversation(); // Refresh avatars with color
          }

          // Always update cache with fresh data and timestamp
          setCachedProfile(uid, freshData);
          if (freshData.role === "student" && freshData.reg_no) {
            const { initResumeWidget } = await import("./resume_widget.js");
            await initResumeWidget(freshData, async () => ({
              Authorization: `Bearer ${await getIdToken(state.user, false)}`,
            }));
          }
        } else {
          // API returned status other than "answered"
          throw new Error("Profile status: " + (profile.status || "unknown"));
        }

        if (unsubSessions) unsubSessions();
        unsubSessions = subscribeToSessions(user.uid, sessions => refreshHistorySidebar(sessions));
      } catch (e) {
        console.error("Profile Error", e);
        if (e.message.includes("Invalid Firebase token") || e.message.includes("Session expired")) {
           // If even force refresh fails, or we got a session expired error, the user probably needs to log in again
           console.error("Critical Auth failure. Redirecting to login...");
           // Optional: Show a toast or message before redirect
           // window.location.href = "/login";
        }

        // FALLBACK: render from Firebase auth user directly
        // so skeleton is always removed regardless of /me result
        _renderSidebarFallback();
        setupStarterGrid(userRole);
      }

      // Safety net: if skeleton is still present after all
      // profile loading attempts, remove it unconditionally
      // after 5 seconds so it never shows forever
      setTimeout(() => {
        const nameEl = document.querySelector("#user-display-name");
        if (nameEl && nameEl.classList.contains("user-name-skeleton")) {
          console.warn("Skeleton timeout: force-removing after 5s");
          nameEl.classList.remove("user-name-skeleton");
          if (!nameEl.textContent.trim()) {
            const fb = state.user;
            nameEl.textContent = fb?.displayName
                              || fb?.email?.split("@")[0]
                              || "Department User";
          }
          const avatarEl = document.querySelector("#user-initials");
          if (avatarEl) {
            const parts = nameEl.textContent.trim().split(" ");
            avatarEl.textContent = (
              (parts[0]?.[0] || "") + (parts[1]?.[0] || "")
            ).toUpperCase() || "D";
          }
        }
      }, 5000);
    }
  });

}

init();
