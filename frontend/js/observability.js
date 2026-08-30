import { getIdToken } from "https://www.gstatic.com/firebasejs/12.7.0/firebase-auth.js";

import { fetchProfile } from "./api.js";
import { requireAuth } from "./shell.js";
import { state } from "./session.js";
import { getRoleTheme, normalizeRole } from "./components/DeptLogo/logoColors.js";

const EMPTY_TRACES_MESSAGE = "No traces recorded yet. Send a chat message first.";
const TOOL_PALETTE = ["var(--tool-0)", "var(--tool-1)", "var(--tool-2)", "var(--tool-3)", "var(--tool-4)"];
const TOOL_LABELS = {
  get_student_profile: "Student Profile",
  get_student_schema: "Student Schema",
  search_students: "Student Search",
  search_department_documents: "Document Search",
  list_documents: "List Documents",
  update_student_data: "Update Student",
  add_student: "Add Student",
  remove_student: "Remove Student",
  get_audit_log: "Audit Log",
  delete_department_document: "Delete Document",
};

let currentRole = "student";
let latestStats = { traces: [], summary: {}, tool_counts: {}, top_users: [] };
let timeRange = "today";
let roleFilter = "all";
let traceSearch = "";
let visibleTraceLimit = 20;
let topUserSort = { key: "trace_count", direction: "desc" };
let firstLoad = true;
let loading = false;

const els = {
  error: document.querySelector("#observability-error"),
  kpis: document.querySelector("#kpi-grid"),
  latencyChart: document.querySelector("#latency-chart"),
  latencyTrendLabel: document.querySelector("#latency-trend-label"),
  roleDonut: document.querySelector("#role-donut"),
  roleLegend: document.querySelector("#role-legend"),
  roleBreakdownLabel: document.querySelector("#role-breakdown-label"),
  traceSearch: document.querySelector("#trace-search"),
  roleTabs: document.querySelectorAll("[data-role]"),
  rangeButtons: document.querySelectorAll("[data-range]"),
  traceTableBody: document.querySelector("#trace-table-body"),
  traceCountLabel: document.querySelector("#trace-count-label"),
  loadMore: document.querySelector("#load-more-traces"),
  toolUsage: document.querySelector("#tool-usage-chart"),
  topUsersBody: document.querySelector("#top-users-table-body"),
  topUserHeaders: document.querySelectorAll(".top-users-table th[data-sort]"),
  refresh: document.querySelector("#observability-refresh"),
  exportCsv: document.querySelector("#export-csv"),
  lastRefresh: document.querySelector("#last-refresh"),
  autoRefresh: document.querySelector("#auto-refresh-indicator"),
  detailOverlay: document.querySelector("#trace-detail-overlay"),
  detailPanel: document.querySelector("#trace-detail-panel"),
  detailBody: document.querySelector("#trace-detail-body"),
  detailClose: document.querySelector("#trace-detail-close"),
};

function showError(message) {
  if (!els.error) return;
  els.error.textContent = message || "Could not load observability data.";
  els.error.hidden = false;
}

function clearError() {
  if (!els.error) return;
  els.error.textContent = "";
  els.error.hidden = true;
}

function setText(selector, value) {
  const element = document.querySelector(selector);
  if (element) element.textContent = value || "";
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function number(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function formatNumber(value) {
  return Math.round(number(value)).toLocaleString("en-US");
}

function formatCompact(value) {
  const n = number(value);
  if (n >= 1000000) return `${(n / 1000000).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k`;
  return formatNumber(n);
}

function formatPercent(value) {
  return `${(number(value) * 100).toFixed(1)}%`;
}

function formatMs(value) {
  const n = number(value);
  if (!n) return "-";
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 1 : 2)}s` : `${Math.round(n)}ms`;
}

function formatTime(value) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "-";
  return date.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function formatDateLabel(value) {
  const date = new Date(`${value}T00:00:00`);
  if (Number.isNaN(date.getTime())) return value || "-";
  return date.toLocaleDateString([], { month: "short", day: "numeric" });
}

function traceInputText(input) {
  if (typeof input === "string") return input;
  if (Array.isArray(input)) {
    const lastUserMessage = [...input].reverse().find((item) => item?.role === "user" && item?.content);
    if (lastUserMessage) return String(lastUserMessage.content);
  }
  if (input && typeof input === "object") {
    return String(input.query || input.message || input.input || JSON.stringify(input));
  }
  return "";
}

function payloadText(value) {
  if (value === null || value === undefined || value === "") return "";
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function traceQuery(trace) {
  return traceInputText(trace?.input);
}

function traceOutput(trace) {
  return payloadText(trace?.output);
}

function traceRole(trace) {
  const role = String(trace?.role || trace?.metadata?.role || "unknown").toLowerCase();
  if (role === "student") return "student";
  if (["faculty", "admin", "hod"].includes(role)) return "faculty";
  return "unknown";
}

function traceRoleLabel(trace) {
  return String(trace?.role || trace?.metadata?.role || "unknown").toLowerCase();
}

function traceTool(trace) {
  return String(trace?.tool_used || trace?.metadata?.tool_used || "").trim();
}

function traceUser(trace) {
  return String(trace?.metadata?.reg_no || trace?.user_id || trace?.userId || "unknown").trim() || "unknown";
}

function traceTokens(trace) {
  return number(trace?.usage?.total_tokens || trace?.usage?.totalTokens || trace?.total_tokens || trace?.totalTokens);
}

function traceStatus(trace) {
  return String(trace?.status || "").toLowerCase() === "error" || trace?.metadata?.error === true ? "error" : "success";
}

function toolLabel(tool) {
  return TOOL_LABELS[tool] || tool || "Direct";
}

function dateKey(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toISOString().slice(0, 10);
}

function startOfToday() {
  const date = new Date();
  date.setHours(0, 0, 0, 0);
  return date;
}

function rangeStart(range = timeRange) {
  const start = startOfToday();
  if (range === "7d") start.setDate(start.getDate() - 6);
  if (range === "30d") start.setDate(start.getDate() - 29);
  return start;
}

function tracesInRange(range = timeRange) {
  const start = rangeStart(range);
  return (latestStats.traces || []).filter((trace) => {
    const date = new Date(trace.timestamp);
    return !Number.isNaN(date.getTime()) && date >= start;
  });
}

function yesterdayTraces() {
  const start = startOfToday();
  const end = new Date(start);
  start.setDate(start.getDate() - 1);
  return (latestStats.traces || []).filter((trace) => {
    const date = new Date(trace.timestamp);
    return !Number.isNaN(date.getTime()) && date >= start && date < end;
  });
}

function trendMeta(current, previous, lowerIsBetter = false) {
  if (!previous && !current) return { arrow: "→", text: "No prior data", tone: "" };
  if (!previous) return { arrow: "↑", text: "New activity", tone: lowerIsBetter ? "warn" : "good" };
  const delta = current - previous;
  if (Math.abs(delta) < 0.01) return { arrow: "→", text: "Flat vs yesterday", tone: "" };
  const improved = lowerIsBetter ? delta < 0 : delta > 0;
  const percent = Math.abs(delta / previous * 100);
  return {
    arrow: delta > 0 ? "↑" : "↓",
    text: `${percent.toFixed(0)}% vs yesterday`,
    tone: improved ? "good" : "bad",
  };
}

function periodMetrics() {
  const current = tracesInRange();
  const yesterday = yesterdayTraces();
  const average = (items, getter) => items.length ? items.reduce((sum, item) => sum + getter(item), 0) / items.length : 0;
  const uniqueUsers = (items) => new Set(items.map(traceUser).filter((user) => user && user !== "unknown")).size;
  const zeroResults = (items) => items.filter((trace) => (trace.scores || []).some((score) => score.name === "rag-zero-result" && number(score.value) === 1)).length;
  const errors = (items) => items.filter((trace) => traceStatus(trace) === "error").length;
  return {
    current,
    yesterday,
    queries: current.length,
    queriesYesterday: yesterday.length,
    avgLatency: average(current, (trace) => number(trace.latency)),
    avgLatencyYesterday: average(yesterday, (trace) => number(trace.latency)),
    errorRate: current.length ? errors(current) / current.length : 0,
    errorRateYesterday: yesterday.length ? errors(yesterday) / yesterday.length : 0,
    zeroResults: zeroResults(current),
    zeroResultsYesterday: zeroResults(yesterday),
    tokens: current.reduce((sum, trace) => sum + traceTokens(trace), 0),
    tokensYesterday: yesterday.reduce((sum, trace) => sum + traceTokens(trace), 0),
    users: uniqueUsers(current),
    usersYesterday: uniqueUsers(yesterday),
  };
}

function iconSvg(name) {
  const icons = {
    chat: '<path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4z"></path>',
    clock: '<circle cx="12" cy="12" r="9"></circle><path d="M12 7v5l3 2"></path>',
    warning: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"></path><path d="M12 9v4"></path><path d="M12 17h.01"></path>',
    searchx: '<circle cx="11" cy="11" r="8"></circle><path d="M21 21l-4.3-4.3"></path><path d="m8.5 8.5 5 5"></path><path d="m13.5 8.5-5 5"></path>',
    zap: '<path d="M13 2 3 14h8l-1 8 10-12h-8l1-8z"></path>',
    users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"></path><circle cx="9" cy="7" r="4"></circle><path d="M22 21v-2a4 4 0 0 0-3-3.87"></path><path d="M16 3.13a4 4 0 0 1 0 7.75"></path>',
  };
  return `<svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name] || icons.chat}</svg>`;
}

function renderSkeletons() {
  if (els.kpis) {
    els.kpis.innerHTML = Array.from({ length: 6 }).map(() => `
      <article class="metric-card">
        <div class="skeleton" style="width:42%;height:14px"></div>
        <div class="skeleton" style="width:64%;height:30px;margin-top:24px"></div>
        <div class="skeleton" style="width:54%;height:12px;margin-top:14px"></div>
      </article>
    `).join("");
  }
  if (els.traceTableBody) {
    els.traceTableBody.innerHTML = Array.from({ length: 7 }).map(() => `
      <tr><td colspan="7"><div class="skeleton" style="height:18px"></div></td></tr>
    `).join("");
  }
  if (els.latencyChart) els.latencyChart.innerHTML = `<div class="skeleton" style="height:240px"></div>`;
  if (els.roleDonut) els.roleDonut.innerHTML = `<div class="skeleton" style="height:210px"></div>`;
  if (els.toolUsage) els.toolUsage.innerHTML = Array.from({ length: 5 }).map(() => `<div class="skeleton" style="height:26px"></div>`).join("");
  if (els.topUsersBody) els.topUsersBody.innerHTML = `<tr><td colspan="5"><div class="skeleton" style="height:18px"></div></td></tr>`;
}

function renderKpis() {
  if (!els.kpis) return;
  const metrics = periodMetrics();
  const cards = [
    {
      label: "Queries Today",
      value: formatNumber(metrics.queries),
      icon: "chat",
      tone: metrics.queries > 0 ? "good" : "",
      trend: trendMeta(metrics.queries, metrics.queriesYesterday),
    },
    {
      label: "Avg Latency",
      value: formatMs(metrics.avgLatency),
      icon: "clock",
      tone: metrics.avgLatency > 2000 ? "warn" : "good",
      trend: trendMeta(metrics.avgLatency, metrics.avgLatencyYesterday, true),
    },
    {
      label: "Error Rate",
      value: formatPercent(metrics.errorRate),
      icon: "warning",
      tone: metrics.errorRate > 0.05 ? "bad" : "good",
      trend: trendMeta(metrics.errorRate, metrics.errorRateYesterday, true),
    },
    {
      label: "Zero-Result RAG",
      value: formatNumber(metrics.zeroResults),
      icon: "searchx",
      tone: metrics.zeroResults > 0 ? "warn" : "good",
      trend: trendMeta(metrics.zeroResults, metrics.zeroResultsYesterday, true),
    },
    {
      label: "Tokens Today",
      value: formatCompact(metrics.tokens),
      icon: "zap",
      tone: "",
      trend: trendMeta(metrics.tokens, metrics.tokensYesterday),
    },
    {
      label: "Active Users",
      value: formatNumber(metrics.users),
      icon: "users",
      tone: "",
      trend: trendMeta(metrics.users, metrics.usersYesterday),
    },
  ];

  els.kpis.innerHTML = cards.map((card) => `
    <article class="metric-card">
      <div class="metric-top">
        <span class="metric-label">${escapeHtml(card.label)}</span>
        <span class="metric-icon ${card.tone}">${iconSvg(card.icon)}</span>
      </div>
      <div class="metric-value ${card.tone}">${escapeHtml(card.value)}</div>
      <div class="metric-trend"><span class="trend ${card.trend.tone}">${card.trend.arrow}</span> ${escapeHtml(card.trend.text)}</div>
    </article>
  `).join("");
}

function computeLatencyTrend() {
  if (Array.isArray(latestStats.latency_trend) && latestStats.latency_trend.length) return latestStats.latency_trend;
  const today = startOfToday();
  const buckets = [];
  for (let offset = 6; offset >= 0; offset -= 1) {
    const day = new Date(today);
    day.setDate(today.getDate() - offset);
    buckets.push({ date: day.toISOString().slice(0, 10), values: [] });
  }
  const map = new Map(buckets.map((bucket) => [bucket.date, bucket]));
  for (const trace of latestStats.traces || []) {
    const key = dateKey(trace.timestamp);
    if (map.has(key)) map.get(key).values.push(number(trace.latency));
  }
  return buckets.map((bucket) => ({
    date: bucket.date,
    avg_latency_ms: bucket.values.length ? Math.round(bucket.values.reduce((sum, item) => sum + item, 0) / bucket.values.length) : 0,
    count: bucket.values.length,
  }));
}

function renderSparkline() { /* LAYOUT FIX */
  if (!els.latencyChart) return; /* LAYOUT FIX */
  const trend = computeLatencyTrend(); /* LAYOUT FIX */
  const svgWidth = 600; /* LAYOUT FIX */
  const svgHeight = 300; /* LAYOUT FIX */
  const leftPad = 44; /* LAYOUT FIX */
  const rightPad = 16; /* LAYOUT FIX */
  const topPad = 20; /* LAYOUT FIX */
  const bottomPad = 36; /* LAYOUT FIX */
  const maxLatency = Math.max(1000, ...trend.map((item) => number(item.avg_latency_ms))); /* LAYOUT FIX */
  const chartWidth = svgWidth - leftPad - rightPad; /* LAYOUT FIX */
  const chartHeight = svgHeight - topPad - bottomPad; /* LAYOUT FIX */
  const xStep = trend.length > 1 ? chartWidth / (trend.length - 1) : 1; /* LAYOUT FIX */
  const points = trend.map((item, index) => { /* LAYOUT FIX */
    const x = leftPad + index * xStep; /* LAYOUT FIX */
    const y = topPad + chartHeight * (1 - number(item.avg_latency_ms) / maxLatency); /* LAYOUT FIX */
    return { ...item, x, y }; /* LAYOUT FIX */
  }); /* LAYOUT FIX */
  const first = points.find((item) => item.count > 0)?.avg_latency_ms || 0; /* LAYOUT FIX */
  const last = [...points].reverse().find((item) => item.count > 0)?.avg_latency_ms || 0; /* LAYOUT FIX */
  const tone = last && first && last > first ? "bad" : "good"; /* LAYOUT FIX */
  if (els.latencyTrendLabel) els.latencyTrendLabel.textContent = tone === "good" ? "Trending down or stable" : "Trending up"; /* LAYOUT FIX */

  const gridLines = [0, 0.25, 0.5, 0.75, 1].map((ratio) => { /* LAYOUT FIX */
    const y = topPad + chartHeight * ratio; /* LAYOUT FIX */
    const value = Math.round(maxLatency * (1 - ratio)); /* LAYOUT FIX */
    return `<line x1="${leftPad}" y1="${y}" x2="${svgWidth - rightPad}" y2="${y}" stroke="var(--border-subtle)" /><text class="axis-label" x="${leftPad - 6}" y="${y + 4}" text-anchor="end">${formatMs(value)}</text>`; /* LAYOUT FIX */
  }).join(""); /* LAYOUT FIX */
  const polyline = points.map((point) => `${point.x},${point.y}`).join(" "); /* LAYOUT FIX */
  const dots = points.map((point) => `<circle cx="${point.x}" cy="${point.y}" r="${point.count ? 4 : 2}" fill="var(--bg-sidebar)" stroke="currentColor" />`).join(""); /* LAYOUT FIX */
  const labels = points.map((point) => `<text class="axis-label" x="${point.x}" y="${svgHeight - 6}" text-anchor="middle">${escapeHtml(formatDateLabel(point.date))}</text>`).join(""); /* LAYOUT FIX */

  const svgMarkup = [ /* LAYOUT FIX */
    `<svg class="sparkline-svg" viewBox="0 0 ${svgWidth} ${svgHeight}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Average latency trend for last seven days">`, /* LAYOUT FIX */
    gridLines, /* LAYOUT FIX */
    `<polyline class="trend-line ${tone}" points="${polyline}" fill="none" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />`, /* LAYOUT FIX */
    `<g class="trend-line ${tone}">${dots}</g>`, /* LAYOUT FIX */
    labels, /* LAYOUT FIX */
    `</svg>`, /* LAYOUT FIX */
  ].join(""); /* LAYOUT FIX */
  els.latencyChart.innerHTML = svgMarkup; /* LAYOUT FIX */
} /* LAYOUT FIX */

function roleBreakdown() {
  const traces = tracesInRange();
  const counts = { student: 0, faculty: 0, unknown: 0 };
  for (const trace of traces) counts[traceRole(trace)] += 1;
  if (!traces.length && latestStats.role_breakdown) {
    counts.student = number(latestStats.role_breakdown.student);
    counts.faculty = number(latestStats.role_breakdown.faculty);
    counts.unknown = number(latestStats.role_breakdown.unknown);
  }
  return counts;
}

function donutSegment({ radius, circumference, offset, value, total, color }) {
  const dash = total ? (value / total) * circumference : 0;
  const gap = Math.max(0, circumference - dash);
  return `<circle cx="110" cy="110" r="${radius}" fill="none" stroke="${color}" stroke-width="24" stroke-dasharray="${dash} ${gap}" stroke-dashoffset="${offset}" transform="rotate(-90 110 110)" />`;
}

function renderRoleBreakdown() {
  if (!els.roleDonut || !els.roleLegend) return;
  const counts = roleBreakdown();
  const total = counts.student + counts.faculty + counts.unknown;
  const radius = 78;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;
  const segments = [
    { key: "student", label: "Student", color: "var(--tool-1)", value: counts.student },
    { key: "faculty", label: "Faculty", color: "var(--tool-0)", value: counts.faculty },
    { key: "unknown", label: "Unknown", color: "var(--tool-4)", value: counts.unknown },
  ].map((segment) => {
    const svg = donutSegment({ radius, circumference, offset: -offset, value: segment.value, total, color: segment.color });
    offset += total ? (segment.value / total) * circumference : 0;
    return { ...segment, svg };
  });
  const studentPct = total ? Math.round(counts.student / total * 100) : 0;
  const facultyPct = total ? Math.round(counts.faculty / total * 100) : 0;
  if (els.roleBreakdownLabel) els.roleBreakdownLabel.textContent = `${formatNumber(total)} traces`;
  els.roleDonut.innerHTML = `
    <svg class="donut-svg" viewBox="0 0 220 220" role="img" aria-label="Student versus faculty query mix">
      <circle cx="110" cy="110" r="${radius}" fill="none" stroke="var(--bg-composer)" stroke-width="24"></circle>
      ${segments.map((segment) => segment.svg).join("")}
      <text class="donut-center" x="110" y="104" text-anchor="middle">S ${studentPct}%</text>
      <text class="donut-sub" x="110" y="124" text-anchor="middle">F ${facultyPct}%</text>
    </svg>
  `;
  els.roleLegend.innerHTML = segments.map((segment) => `
    <div class="legend-row">
      <span class="legend-dot ${segment.key}"></span>
      <span>${escapeHtml(segment.label)}</span>
      <strong>${formatNumber(segment.value)} &middot; ${total ? Math.round(segment.value / total * 100) : 0}%</strong>
    </div>
  `).join("");
}

function filteredTraces() {
  const query = traceSearch.trim().toLowerCase();
  return tracesInRange().filter((trace) => {
    const role = traceRole(trace);
    if (roleFilter !== "all" && role !== roleFilter) return false;
    if (!query) return true;
    const haystack = [
      traceQuery(trace),
      traceUser(trace),
      traceTool(trace),
      traceStatus(trace),
      traceRoleLabel(trace),
    ].join(" ").toLowerCase();
    return haystack.includes(query);
  });
}

function renderTraceTable() {
  if (!els.traceTableBody) return;
  const traces = filteredTraces();
  const visible = traces.slice(0, visibleTraceLimit);
  if (els.traceCountLabel) els.traceCountLabel.textContent = `${formatNumber(visible.length)} of ${formatNumber(traces.length)} traces`;
  if (els.loadMore) {
    els.loadMore.hidden = traces.length < 20 || visible.length >= traces.length;
    els.loadMore.textContent = `Load more (${formatNumber(traces.length - visible.length)} remaining)`;
  }
  if (!visible.length) {
    els.traceTableBody.innerHTML = `<tr><td colspan="7" class="empty-state">${escapeHtml(EMPTY_TRACES_MESSAGE)}</td></tr>`;
    return;
  }
  els.traceTableBody.innerHTML = visible.map((trace) => {
    const role = traceRoleLabel(trace);
    const groupedRole = traceRole(trace);
    const status = traceStatus(trace);
    return `
      <tr data-trace-id="${escapeHtml(trace.id || "")}">
        <td>${escapeHtml(formatTime(trace.timestamp))}</td>
        <td><span class="role-badge ${escapeHtml(groupedRole)}">${escapeHtml(role)}</span></td>
        <td><div class="query-cell" title="${escapeHtml(traceQuery(trace))}">${escapeHtml(traceQuery(trace) || "-")}</div></td>
        <td>${escapeHtml(toolLabel(traceTool(trace)))}</td>
        <td>${escapeHtml(formatMs(trace.latency))}</td>
        <td>${escapeHtml(formatCompact(traceTokens(trace)))}</td>
        <td><span class="status-badge ${status}">${escapeHtml(status)}</span></td>
      </tr>
    `;
  }).join("");
  els.traceTableBody.querySelectorAll("[data-trace-id]").forEach((row) => {
    row.addEventListener("click", () => openTraceDetail(row.dataset.traceId));
  });
}

function renderToolUsage() {
  if (!els.toolUsage) return;
  const entries = Object.entries(latestStats.tool_counts || {})
    .map(([tool, count]) => [tool, number(count)])
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((sum, [, count]) => sum + count, 0);
  const max = Math.max(1, ...entries.map(([, count]) => count));
  if (!entries.length) {
    els.toolUsage.innerHTML = `<div class="empty-state">No tool calls in this trace window.</div>`;
    return;
  }
  els.toolUsage.innerHTML = entries.map(([tool, count], index) => {
    const pct = total ? count / total * 100 : 0;
    return `
      <div class="tool-row">
        <span title="${escapeHtml(tool)}">${escapeHtml(toolLabel(tool))}</span>
        <span class="tool-bar"><span class="tool-bar-fill" style="width:${Math.max(3, count / max * 100)}%;background:${TOOL_PALETTE[index % TOOL_PALETTE.length]}"></span></span>
        <span class="tool-percent">${pct.toFixed(1)}%</span>
      </div>
    `;
  }).join("");
}

function topUsers() {
  const users = Array.isArray(latestStats.top_users) && latestStats.top_users.length
    ? [...latestStats.top_users]
    : Array.from((latestStats.traces || []).reduce((map, trace) => {
        const key = traceUser(trace);
        const existing = map.get(key) || { reg_no: key, role: traceRole(trace), trace_count: 0, total_tokens: 0, latencies: [] };
        existing.trace_count += 1;
        existing.total_tokens += traceTokens(trace);
        if (trace.latency) existing.latencies.push(number(trace.latency));
        map.set(key, existing);
        return map;
      }, new Map()).values()).map((user) => ({
        ...user,
        avg_latency_ms: user.latencies.length ? user.latencies.reduce((sum, item) => sum + item, 0) / user.latencies.length : 0,
      }));
  users.sort((a, b) => {
    const key = topUserSort.key;
    const direction = topUserSort.direction === "asc" ? 1 : -1;
    const av = typeof a[key] === "number" ? a[key] : String(a[key] || "").toLowerCase();
    const bv = typeof b[key] === "number" ? b[key] : String(b[key] || "").toLowerCase();
    if (av < bv) return -1 * direction;
    if (av > bv) return 1 * direction;
    return 0;
  });
  return users.slice(0, 10);
}

function renderTopUsers() {
  if (!els.topUsersBody) return;
  const users = topUsers();
  if (!users.length) {
    els.topUsersBody.innerHTML = `<tr><td colspan="5" class="empty-state">No user activity yet.</td></tr>`;
    return;
  }
  els.topUsersBody.innerHTML = users.map((user) => `
    <tr>
      <td>${escapeHtml(user.reg_no || "unknown")}</td>
      <td><span class="role-badge ${escapeHtml(user.role || "unknown")}">${escapeHtml(user.role || "unknown")}</span></td>
      <td>${escapeHtml(formatNumber(user.trace_count))}</td>
      <td>${escapeHtml(formatCompact(user.total_tokens))}</td>
      <td>${escapeHtml(formatMs(user.avg_latency_ms))}</td>
    </tr>
  `).join("");
}

function renderAll() {
  renderKpis();
  renderSparkline(); /* LAYOUT FIX */
  renderRoleBreakdown();
  renderTraceTable();
  renderToolUsage();
  renderTopUsers();
}

function normalizeStatsPayload(stats = {}) {
  const traces = Array.isArray(stats.traces) ? [...stats.traces] : [];
  traces.sort((a, b) => new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime());
  return {
    ...stats,
    traces,
    summary: stats.summary || {},
    tool_counts: stats.tool_counts || {},
    top_users: Array.isArray(stats.top_users) ? stats.top_users : [],
    latency_trend: Array.isArray(stats.latency_trend) ? stats.latency_trend : [],
    role_breakdown: stats.role_breakdown || {},
  };
}

async function authHeaders(forceRefresh = false) {
  if (!state.user) throw new Error("Please sign in first.");
  const token = await getIdToken(state.user, forceRefresh);
  return { Authorization: `Bearer ${token}` };
}

async function parseJson(response) {
  try {
    return await response.json();
  } catch {
    return {};
  }
}

async function fetchObservabilityStats(forceRefresh = false) {
  let response = await fetch("/api/observability/stats", {
    headers: await authHeaders(forceRefresh),
  });
  if (response.status === 401 && !forceRefresh) {
    response = await fetch("/api/observability/stats", {
      headers: await authHeaders(true),
    });
  }
  const body = await parseJson(response);
  if (!response.ok) throw new Error(body.detail || "Could not load observability data.");
  return body;
}

function setLoading(isLoading, { auto = false } = {}) {
  loading = isLoading;
  if (els.refresh) els.refresh.disabled = isLoading;
  if (els.autoRefresh) els.autoRefresh.classList.toggle("visible", isLoading && auto);
}

async function loadStats(options = {}) {
  if (loading) return;
  clearError();
  if (firstLoad) renderSkeletons();
  setLoading(true, options);
  try {
    latestStats = normalizeStatsPayload(await fetchObservabilityStats(false));
    renderAll();
    if (els.lastRefresh) {
      els.lastRefresh.textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    }
  } catch (error) {
    showError(error.message || "Could not load observability data.");
    if (firstLoad) {
      latestStats = { traces: [], summary: {}, tool_counts: {}, top_users: [] };
      renderAll();
    }
  } finally {
    firstLoad = false;
    setLoading(false, options);
  }
}

async function fetchTraceDetail(traceId) {
  let response = await fetch(`/api/observability/trace/${encodeURIComponent(traceId)}`, {
    headers: await authHeaders(false),
  });
  if (response.status === 401) {
    response = await fetch(`/api/observability/trace/${encodeURIComponent(traceId)}`, {
      headers: await authHeaders(true),
    });
  }
  const body = await parseJson(response);
  if (!response.ok) throw new Error(body.detail || "Could not load trace detail.");
  return body;
}

function openPanelSkeleton(trace) {
  if (!els.detailOverlay || !els.detailPanel || !els.detailBody) return;
  els.detailOverlay.hidden = false;
  els.detailPanel.hidden = false;
  document.body.style.overflow = "hidden";
  els.detailBody.innerHTML = `
    <section class="detail-section">
      <h3>Overview</h3>
      <div class="overview-grid">
        ${Array.from({ length: 6 }).map(() => `<div class="overview-item"><div class="skeleton" style="height:12px"></div><div class="skeleton" style="height:16px;margin-top:8px"></div></div>`).join("")}
      </div>
    </section>
    <section class="detail-section"><h3>Query</h3><blockquote class="query-block">${escapeHtml(traceQuery(trace) || "Loading trace...")}</blockquote></section>
  `;
}

function closeTracePanel() {
  if (els.detailOverlay) els.detailOverlay.hidden = true;
  if (els.detailPanel) els.detailPanel.hidden = true;
  document.body.style.overflow = "";
}

function overviewItem(label, value) {
  return `<div class="overview-item"><span class="overview-label">${escapeHtml(label)}</span><span class="overview-value">${escapeHtml(value || "-")}</span></div>`;
}

function scorePills(scores = []) {
  if (!scores.length) return `<span class="score-pill">No scores</span>`;
  return scores.map((score) => {
    const value = number(score.value);
    const tone = value === 1 ? "good" : value === 0 ? "bad" : "";
    return `<span class="score-pill ${tone}">${escapeHtml(score.name || "score")}: ${escapeHtml(score.value ?? "-")}</span>`;
  }).join("");
}

function renderSpan(span, index, maxLatency) {
  const latency = number(span.latency || span.latency_ms || span.duration_ms);
  const width = Math.max(3, maxLatency ? latency / maxLatency * 100 : 0);
  const type = String(span.type || "span").toLowerCase();
  const badge = type.includes("generation") ? "generation" : type.includes("tool") ? "tool" : "span";
  return `
    <div class="span-item" data-span-index="${index}">
      <div class="span-summary">
        <span class="span-title" title="${escapeHtml(span.name || "span")}">${escapeHtml(span.name || "span")}</span>
        <span class="span-type">${escapeHtml(badge)}</span>
        <span>${escapeHtml(formatMs(latency))}</span>
        <span class="timeline-track"><span class="timeline-fill" style="width:${width}%"></span></span>
      </div>
      <div class="span-payloads">
        <pre class="payload-block">${escapeHtml(payloadText(span.input) || "No input stored.")}</pre>
        <pre class="payload-block">${escapeHtml(payloadText(span.output) || "No output stored.")}</pre>
      </div>
    </div>
  `;
}

function renderTraceDetail(trace, detail = {}) {
  if (!els.detailBody) return;
  const detailTrace = { ...trace, ...(detail.trace || {}) };
  const spans = Array.isArray(detail.spans) ? detail.spans : [];
  const tokens = traceTokens(detailTrace);
  const role = traceRoleLabel(detailTrace);
  const status = traceStatus(detailTrace);
  const maxLatency = Math.max(1, ...spans.map((span) => number(span.latency || span.latency_ms || span.duration_ms)));
  els.detailBody.innerHTML = `
    <section class="detail-section">
      <h3>Overview</h3>
      <div class="overview-grid">
        ${overviewItem("Status", status)}
        ${overviewItem("Role", role)}
        ${overviewItem("Model", detailTrace.model || detailTrace.metadata?.model || "-")}
        ${overviewItem("Latency", formatMs(detailTrace.latency))}
        ${overviewItem("Tokens", formatNumber(tokens))}
        ${overviewItem("Timestamp", formatTime(detailTrace.timestamp))}
      </div>
    </section>
    <section class="detail-section">
      <h3>Query</h3>
      <blockquote class="query-block">${escapeHtml(traceQuery(detailTrace) || "-")}</blockquote>
    </section>
    <section class="detail-section">
      <h3>Response</h3>
      <pre class="response-block">${escapeHtml(traceOutput(detailTrace) || "-")}</pre>
    </section>
    <section class="detail-section">
      <h3>Spans</h3>
      ${spans.length ? spans.map((span, index) => renderSpan(span, index, maxLatency)).join("") : `<div class="empty-state">No spans recorded for this trace.</div>`}
    </section>
    <section class="detail-section">
      <h3>Scores</h3>
      <div class="score-list">${scorePills(detailTrace.scores || [])}</div>
    </section>
  `;
  els.detailBody.querySelectorAll(".span-item").forEach((item) => {
    item.querySelector(".span-summary")?.addEventListener("click", () => item.classList.toggle("open"));
  });
}

async function openTraceDetail(traceId) {
  const trace = (latestStats.traces || []).find((item) => item.id === traceId);
  if (!trace) return;
  openPanelSkeleton(trace);
  try {
    const detail = await fetchTraceDetail(traceId);
    renderTraceDetail(trace, detail);
  } catch (error) {
    renderTraceDetail(trace, { trace });
    showError(error.message || "Could not load trace detail.");
  }
}

async function exportCsv() {
  try {
    let response = await fetch("/api/observability/export", { headers: await authHeaders(false) });
    if (response.status === 401) {
      response = await fetch("/api/observability/export", { headers: await authHeaders(true) });
    }
    if (!response.ok) throw new Error("Could not export traces.");
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "traces.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  } catch (error) {
    showError(error.message || "Could not export traces.");
  }
}

function roleColor(role) {
  return getRoleTheme(role).color;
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
      <a class="sidebar-nav-item active" href="/observability">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none"
             stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M3 3v18h18"></path>
          <rect x="7" y="11" width="3" height="6" rx="1"></rect>
          <rect x="12" y="7" width="3" height="10" rx="1"></rect>
          <rect x="17" y="4" width="3" height="13" rx="1"></rect>
        </svg>
        <span>Observability</span>
      </a>`;
  } else {
    slot.innerHTML = "";
  }
}

function renderSidebarProfile(profile = {}) {
  const role = normalizeRole(profile.role || "student");
  currentRole = role;
  document.body.dataset.userRole = role;
  renderFacultyNav(role);

  const name = profile.academic?.name || profile.name || state.user?.displayName || state.user?.email?.split("@")[0] || "Department User";
  setText("#user-display-name", name);
  document.querySelector("#user-display-name")?.classList.remove("user-name-skeleton");
  setText("#user-role-badge", role.toUpperCase());

  const avatar = document.querySelector("#user-initials");
  if (avatar) {
    const parts = name.trim().split(/\s+/);
    avatar.textContent = ((parts[0]?.[0] || "") + (parts[1]?.[0] || "")).toUpperCase() || "U";
    avatar.style.backgroundColor = roleColor(role);
    avatar.style.borderColor = roleColor(role);
  }
}

function renderSidebarFallback() {
  const fallbackName = state.user?.displayName || state.user?.email?.split("@")[0] || "Department User";
  renderSidebarProfile({ name: fallbackName, role: "student" });
}

function hideUserMenu() {
  const menu = document.querySelector("#user-menu");
  if (menu) menu.style.display = "none";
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

function setupSidebarBehavior() {
  document.querySelector("#mobile-menu-btn")?.addEventListener("click", openMobileSidebar);
  document.querySelector("#sidebar-backdrop")?.addEventListener("click", closeMobileSidebar);
  document.querySelector("#sidebar-collapse-btn")?.addEventListener("click", () => {
    const collapsed = document.body.classList.toggle("sidebar-collapsed");
    document.querySelector("#sidebar-collapse-btn")?.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
    hideUserMenu();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeMobileSidebar();
      closeTracePanel();
    }
  });

  const userRow = document.querySelector("#user-profile-row");
  const menu = document.querySelector("#user-menu");
  userRow?.addEventListener("click", (event) => {
    event.stopPropagation();
    if (menu) menu.style.display = menu.style.display === "none" ? "block" : "none";
  });
  document.addEventListener("click", hideUserMenu);
}

function setupActions() {
  document.querySelector("#new-chat-button")?.addEventListener("click", () => {
    window.location.href = "/dashboard";
  });
  document.querySelector("#settings-button")?.addEventListener("click", () => {
    window.location.href = "/profile";
  });
  els.refresh?.addEventListener("click", () => loadStats({ auto: false }));
  els.exportCsv?.addEventListener("click", exportCsv);
  els.traceSearch?.addEventListener("input", (event) => {
    traceSearch = event.currentTarget.value || "";
    visibleTraceLimit = 20;
    renderTraceTable();
  });
  els.roleTabs.forEach((button) => {
    button.addEventListener("click", () => {
      roleFilter = button.dataset.role || "all";
      els.roleTabs.forEach((tab) => tab.classList.toggle("active", tab === button));
      visibleTraceLimit = 20;
      renderTraceTable();
    });
  });
  els.rangeButtons.forEach((button) => {
    button.addEventListener("click", () => {
      timeRange = button.dataset.range || "today";
      els.rangeButtons.forEach((rangeButton) => rangeButton.classList.toggle("active", rangeButton === button));
      visibleTraceLimit = 20;
      renderAll();
    });
  });
  els.loadMore?.addEventListener("click", () => {
    visibleTraceLimit += 20;
    renderTraceTable();
  });
  els.topUserHeaders.forEach((header) => {
    header.addEventListener("click", () => {
      const key = header.dataset.sort;
      if (topUserSort.key === key) {
        topUserSort.direction = topUserSort.direction === "asc" ? "desc" : "asc";
      } else {
        topUserSort = { key, direction: key === "reg_no" || key === "role" ? "asc" : "desc" };
      }
      renderTopUsers();
    });
  });
  els.detailClose?.addEventListener("click", closeTracePanel);
  els.detailOverlay?.addEventListener("click", closeTracePanel);
  const history = document.querySelector("#history-list");
  if (history) {
    history.innerHTML = `<div style="padding:20px; text-align:center; font-size:12px; color:var(--text-secondary);">No recent chats</div>`;
  }
}

async function loadAuthorizedProfile() {
  try {
    const body = await fetchProfile();
    const profile = body.data || {};
    const role = normalizeRole(profile.role || "student");
    renderSidebarProfile(profile);
    if (role !== "faculty" && role !== "admin") {
      window.location.assign("/dashboard");
      return false;
    }
    return true;
  } catch (error) {
    renderSidebarFallback();
    showError(error.message || "Could not load your profile.");
    window.location.assign("/dashboard");
    return false;
  }
}

async function init() {
  renderSkeletons();
  setupSidebarBehavior();
  setupActions();

  await requireAuth({
    async onReady() {
      const allowed = await loadAuthorizedProfile();
      if (!allowed || currentRole === "student") return;
      await loadStats({ auto: false });
      setInterval(() => loadStats({ auto: true }), 60000);
    },
  });
}

init();
