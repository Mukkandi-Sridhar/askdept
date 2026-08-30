import {
  fetchDocumentStats,
  fetchDocuments,
  fetchDocumentsList,
  deleteDocument,
  uploadDocument,
  fetchTraces,
  fetchAuditLog,
  fetchProfile,
} from "./api.js";
import { requireAuth } from "./shell.js";

let allDocs = [];
let allTraces = [];
let allAudit = [];
let docStats = {};
let activeTab = "documents";
let visFilter = "all";
let traceFilter = "all";
let auditFilter = "all";
let docSearch = "";
let traceSearch = "";
let auditSearch = "";
let selectedUploadFile = null;
let chartRefs = {};
const loaded = { documents: false, vectors: false, traces: false, audit: false };

const els = {
  error: document.querySelector("#rag-admin-error"),
  status: document.querySelector("#upload-status"),
  modal: document.querySelector("#detail-modal"),
  modalBody: document.querySelector("#detail-modal-body"),
  modalTitle: document.querySelector("#detail-modal-title"),
  modalClose: document.querySelector("#detail-modal-close"),
};

function qs(selector, root = document) {
  return root.querySelector(selector);
}

function qsa(selector, root = document) {
  return [...root.querySelectorAll(selector)];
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

function formatBytes(value) {
  const bytes = number(value);
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024 / 1024).toFixed(1)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${Math.round(bytes)} B`;
}

function formatTime(value) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "-";
  return date.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function dateKey(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toISOString().slice(0, 10);
}

function docExtension(doc) {
  return String(doc.extension || doc.filename?.split(".").pop() || "").toLowerCase();
}

function docVisibility(doc) {
  const visibility = String(doc.visibility || "").toLowerCase();
  return visibility === "faculty" ? "faculty" : "student";
}

function showError(message) {
  if (!els.error) return;
  els.error.textContent = message || "";
  els.error.hidden = !message;
}

function setStatus(message, tone = "") {
  if (!els.status) return;
  els.status.textContent = message || "";
  els.status.dataset.tone = tone;
}

function kpiMarkup(items) {
  return items.map((item) => `
    <article class="rag-kpi-card">
      <span>${escapeHtml(item.label)}</span>
      <strong>${escapeHtml(item.value)}</strong>
      ${item.detail ? `<small>${escapeHtml(item.detail)}</small>` : ""}
    </article>
  `).join("");
}

function destroyChart(key) {
  if (chartRefs[key]) {
    chartRefs[key].destroy();
    chartRefs[key] = null;
  }
}

function makeChart(key, canvasId, config) {
  if (!window.Chart) return;
  const canvas = qs(`#${canvasId}`);
  if (!canvas) return;
  destroyChart(key);
  chartRefs[key] = new window.Chart(canvas, config);
}

function chartColors() {
  return ["#19c37d", "#3b82f6", "#f59e0b", "#a855f7", "#ef4444", "#14b8a6"];
}

function normalizeDocs(body) {
  const docs = Array.isArray(body?.documents) ? body.documents : [];
  return docs.map((doc) => typeof doc === "string" ? { filename: doc } : doc)
    .filter((doc) => doc?.filename)
    .map((doc) => ({
      filename: doc.filename,
      extension: docExtension(doc),
      visibility: doc.visibility || "student",
      chunks_indexed: number(doc.chunks_indexed),
      size_bytes: number(doc.size_bytes),
      latest_upload: doc.latest_upload || doc.version_timestamp || "",
      uploaded_by: doc.uploaded_by || "local",
      sample_chunk: doc.sample_chunk || "",
      metadata: doc.metadata || {},
    }));
}

function filteredDocs() {
  const query = docSearch.trim().toLowerCase();
  return allDocs.filter((doc) => {
    const ext = docExtension(doc);
    const visibility = docVisibility(doc);
    if (visFilter === "student" && visibility !== "student") return false;
    if (visFilter === "faculty" && visibility !== "faculty") return false;
    if (visFilter.startsWith(".") && `.${ext}` !== visFilter) return false;
    if (query && !doc.filename.toLowerCase().includes(query)) return false;
    return true;
  });
}

async function loadDocuments(force = false) {
  if (loaded.documents && !force) return;
  showError("");
  try {
    const [docsBody, statsBody] = await Promise.all([
      fetchDocumentsList ? fetchDocumentsList() : fetchDocuments(),
      fetchDocumentStats(),
    ]);
    allDocs = normalizeDocs(docsBody);
    docStats = statsBody.stats || {};
    loaded.documents = true;
    renderDocuments();
    renderVectors();
    renderUploadHistory();
  } catch (error) {
    showError(error.message || "Could not load documents.");
  }
}

async function loadVectors() {
  if (!loaded.documents) await loadDocuments();
  renderVectors();
}

async function loadTraces(force = false) {
  if (loaded.traces && !force) return;
  showError("");
  try {
    const body = await fetchTraces();
    allTraces = Array.isArray(body.traces) ? body.traces : [];
    loaded.traces = true;
    renderTraces();
    renderAnalytics();
  } catch (error) {
    showError(error.message || "Could not load traces.");
  }
}

async function loadAudit(force = false) {
  if (loaded.audit && !force) return;
  showError("");
  try {
    const body = await fetchAuditLog();
    allAudit = Array.isArray(body.audit) ? body.audit : [];
    loaded.audit = true;
    renderAudit();
  } catch (error) {
    showError(error.message || "Could not load audit log.");
  }
}

async function switchTab(name) {
  activeTab = name;
  qsa(".rag-tab").forEach((tab) => tab.classList.toggle("active", tab.dataset.tab === name));
  qsa(".tab-panel").forEach((panel) => panel.hidden = panel.id !== `tab-${name}`);
  if (name === "documents") await loadDocuments();
  if (name === "vectors") await loadVectors();
  if (name === "upload") await loadDocuments();
  if (name === "traces") await loadTraces();
  if (name === "audit") await loadAudit();
  if (name === "analytics") {
    await loadTraces();
    renderAnalytics();
  }
}

function renderDocuments() {
  const stats = docStats || {};
  const docs = filteredDocs();
  const maxChunks = Math.max(1, ...allDocs.map((doc) => number(doc.chunks_indexed)));
  const kpis = qs("#doc-kpis");
  if (kpis) {
    kpis.innerHTML = kpiMarkup([
      { label: "Total Docs", value: formatNumber(stats.total_docs || allDocs.length) },
      { label: "Total Chunks", value: formatNumber(stats.total_chunks || allDocs.reduce((sum, doc) => sum + number(doc.chunks_indexed), 0)) },
      { label: "Student Visible", value: formatNumber(stats.student_docs || allDocs.filter((doc) => docVisibility(doc) === "student").length) },
      { label: "Faculty Only", value: formatNumber(stats.faculty_docs || allDocs.filter((doc) => docVisibility(doc) === "faculty").length) },
      { label: "Store Size", value: formatBytes(stats.total_bytes || allDocs.reduce((sum, doc) => sum + number(doc.size_bytes), 0)) },
    ]);
  }

  const tbody = qs("#docs-table-body");
  if (!tbody) return;
  if (!docs.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="rag-empty">No documents match the current filters.</td></tr>`;
    return;
  }
  tbody.innerHTML = docs.map((doc) => {
    const pct = Math.max(3, number(doc.chunks_indexed) / maxChunks * 100);
    return `
      <tr>
        <td>${escapeHtml(doc.filename)}</td>
        <td>${escapeHtml(docExtension(doc) || "-")}</td>
        <td><span class="rag-pill ${docVisibility(doc)}">${escapeHtml(docVisibility(doc))}</span></td>
        <td>
          <div class="chunk-cell"><span>${formatNumber(doc.chunks_indexed)}</span><span class="mini-bar"><span style="width:${pct}%"></span></span></div>
        </td>
        <td>${escapeHtml(formatBytes(doc.size_bytes))}</td>
        <td>${escapeHtml(formatTime(doc.latest_upload))}</td>
        <td class="table-actions">
          <button type="button" data-view-doc="${escapeHtml(doc.filename)}" title="View document">&#128065;</button>
          <button type="button" data-delete-doc="${escapeHtml(doc.filename)}" title="Delete document">&#128465;</button>
        </td>
      </tr>
    `;
  }).join("");
  qsa("[data-view-doc]", tbody).forEach((button) => {
    button.addEventListener("click", () => openDocModal(button.dataset.viewDoc));
  });
  qsa("[data-delete-doc]", tbody).forEach((button) => {
    button.addEventListener("click", () => handleDelete(button.dataset.deleteDoc));
  });
}

function renderVectors() {
  const stats = docStats || {};
  const totalChunks = stats.total_chunks || allDocs.reduce((sum, doc) => sum + number(doc.chunks_indexed), 0);
  const avgChunkSize = totalChunks ? Math.round(allDocs.reduce((sum, doc) => sum + number(doc.size_bytes), 0) / totalChunks) : 0;
  const kpis = qs("#vector-kpis");
  if (kpis) {
    kpis.innerHTML = kpiMarkup([
      { label: "Total Vectors", value: formatNumber(totalChunks) },
      { label: "Avg Chunk Size", value: formatBytes(avgChunkSize) },
      { label: "Embedding Model", value: "text-embedding-3-small" },
      { label: "Collection", value: "department_docs" },
      { label: "Chunk Config", value: "1000 / 200" },
    ]);
  }
  renderChunkChart(allDocs);
  renderVisDonut(allDocs);
  const topDocs = [...allDocs].sort((a, b) => number(b.chunks_indexed) - number(a.chunks_indexed)).slice(0, 6);
  const recentDocs = [...allDocs].sort((a, b) => new Date(b.latest_upload) - new Date(a.latest_upload)).slice(0, 5);
  const topList = qs("#top-chunk-docs");
  if (topList) topList.innerHTML = topDocs.map((doc) => `<li><span>${escapeHtml(doc.filename)}</span><strong>${formatNumber(doc.chunks_indexed)}</strong></li>`).join("") || `<li>No indexed chunks yet.</li>`;
  const recentList = qs("#recent-docs");
  if (recentList) recentList.innerHTML = recentDocs.map((doc) => `<li><span>${escapeHtml(doc.filename)}</span><strong>${escapeHtml(formatTime(doc.latest_upload))}</strong></li>`).join("") || `<li>No uploads yet.</li>`;
}

function renderChunkChart(docs) {
  const sorted = [...docs].sort((a, b) => number(b.chunks_indexed) - number(a.chunks_indexed)).slice(0, 12);
  makeChart("chunks", "chunks-chart", {
    type: "bar",
    data: {
      labels: sorted.map((doc) => doc.filename),
      datasets: [{ label: "Chunks", data: sorted.map((doc) => number(doc.chunks_indexed)), backgroundColor: chartColors()[1] }],
    },
    options: { responsive: true, plugins: { legend: { display: false } }, scales: { x: { ticks: { color: "#9ca3af" } }, y: { ticks: { color: "#9ca3af" } } } },
  });
}

function renderVisDonut(docs) {
  const counts = docs.reduce((acc, doc) => {
    acc[docVisibility(doc)] += number(doc.chunks_indexed);
    return acc;
  }, { student: 0, faculty: 0 });
  makeChart("visibility", "visibility-chart", {
    type: "doughnut",
    data: {
      labels: ["Student", "Faculty"],
      datasets: [{ data: [counts.student, counts.faculty], backgroundColor: [chartColors()[0], chartColors()[3]] }],
    },
    options: { responsive: true, plugins: { legend: { labels: { color: "#d1d5db" } } } },
  });
}

function renderUploadHistory() {
  const history = JSON.parse(sessionStorage.getItem("rag_admin_uploads") || "[]");
  const tbody = qs("#upload-history-body");
  if (!tbody) return;
  tbody.innerHTML = history.length ? history.map((item) => `
    <tr>
      <td>${escapeHtml(item.filename)}</td>
      <td>${escapeHtml(item.visibility)}</td>
      <td>${escapeHtml(formatNumber(item.chunks_indexed))}</td>
      <td>${escapeHtml(formatTime(item.version_timestamp))}</td>
    </tr>
  `).join("") : `<tr><td colspan="4" class="rag-empty">No uploads in this browser session.</td></tr>`;
}

function traceInput(trace) {
  return String(trace.full_input || trace.input || "");
}

function traceStatus(trace) {
  return String(trace.status || "").toLowerCase() === "error" || trace.metadata?.error === true ? "error" : "success";
}

function filteredTraces() {
  const query = traceSearch.trim().toLowerCase();
  return allTraces.filter((trace) => {
    if (traceFilter !== "all") {
      if (traceFilter === "errors" && traceStatus(trace) !== "error") return false;
      if (traceFilter !== "errors" && trace.type !== traceFilter) return false;
    }
    if (query && !traceInput(trace).toLowerCase().includes(query)) return false;
    return true;
  });
}

function renderTraces() {
  const traces = filteredTraces();
  const totalLatency = traces.reduce((sum, trace) => sum + number(trace.latency), 0);
  const toolCounts = countBy(allTraces.map((trace) => trace.tool_used || "Direct"));
  const kpis = qs("#trace-kpis");
  if (kpis) {
    kpis.innerHTML = kpiMarkup([
      { label: "Total Traces", value: formatNumber(allTraces.length) },
      { label: "Avg Latency", value: `${formatNumber(traces.length ? totalLatency / traces.length : 0)} ms` },
      { label: "RAG Hits", value: formatNumber(allTraces.filter((trace) => trace.type === "rag").length) },
      { label: "Errors", value: formatNumber(allTraces.filter((trace) => traceStatus(trace) === "error").length) },
      { label: "Tool Uses", value: formatNumber(Object.values(toolCounts).reduce((sum, value) => sum + value, 0)) },
    ]);
  }
  const list = qs("#trace-list");
  if (list) {
    list.innerHTML = traces.length ? traces.map((trace) => `
      <button class="trace-row" type="button" data-trace-id="${escapeHtml(trace.id)}">
        <span class="trace-dot ${escapeHtml(traceStatus(trace) === "error" ? "error" : trace.type || "chat")}"></span>
        <span><strong>${escapeHtml(traceInput(trace) || trace.name || "Trace")}</strong><small>${escapeHtml(trace.userId || "unknown")}</small></span>
        <span>${escapeHtml(formatNumber(trace.latency))} ms</span>
        <span>${escapeHtml(trace.tool_used || "-")}</span>
        <span>${escapeHtml(formatTime(trace.timestamp))}</span>
      </button>
    `).join("") : `<div class="rag-empty">No traces match the current filters.</div>`;
    qsa("[data-trace-id]", list).forEach((row) => row.addEventListener("click", () => openTraceModal(row.dataset.traceId)));
  }
  renderTraceLatencyChart(allTraces);
  renderToolUsageList(toolCounts, "#trace-tool-usage");
}

function countBy(values) {
  return values.reduce((acc, value) => {
    const key = String(value || "unknown");
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});
}

function renderTraceLatencyChart(traces) {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const labels = [];
  const buckets = {};
  for (let offset = 6; offset >= 0; offset -= 1) {
    const date = new Date(today);
    date.setDate(today.getDate() - offset);
    const key = date.toISOString().slice(0, 10);
    labels.push(key);
    buckets[key] = [];
  }
  traces.forEach((trace) => {
    const key = dateKey(trace.timestamp);
    if (buckets[key]) buckets[key].push(number(trace.latency));
  });
  makeChart("traceLatency", "trace-latency-chart", {
    type: "line",
    data: {
      labels,
      datasets: [{
        label: "Avg latency",
        data: labels.map((key) => buckets[key].length ? buckets[key].reduce((sum, item) => sum + item, 0) / buckets[key].length : 0),
        borderColor: chartColors()[0],
        tension: 0.35,
      }],
    },
    options: { responsive: true, plugins: { legend: { labels: { color: "#d1d5db" } } }, scales: { x: { ticks: { color: "#9ca3af" } }, y: { ticks: { color: "#9ca3af" } } } },
  });
}

function renderToolUsageList(counts, selector) {
  const target = qs(selector);
  if (!target) return;
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 8);
  target.innerHTML = entries.length ? entries.map(([tool, count]) => `<li><span>${escapeHtml(tool)}</span><strong>${formatNumber(count)}</strong></li>`).join("") : `<li>No tool usage yet.</li>`;
}

function filteredAudit() {
  const query = auditSearch.trim().toLowerCase();
  return allAudit.filter((item) => {
    const action = String(item.action || "").toLowerCase();
    if (auditFilter === "uploads" && !action.includes("upload")) return false;
    if (auditFilter === "deletes" && !action.includes("delete")) return false;
    if (auditFilter === "students" && !String(item.filename || "").match(/[0-9].*[a-z]/i)) return false;
    if (query && !Object.values(item).join(" ").toLowerCase().includes(query)) return false;
    return true;
  });
}

function renderAudit() {
  const rows = filteredAudit();
  const tbody = qs("#audit-table-body");
  if (!tbody) return;
  tbody.innerHTML = rows.length ? rows.map((item) => `
    <tr>
      <td>${escapeHtml(item.action || "-")}</td>
      <td>${escapeHtml(item.faculty_name || item.faculty_uid || "-")}</td>
      <td>${escapeHtml(item.filename || "-")}</td>
      <td>${escapeHtml(item.role || "faculty")}</td>
      <td><span class="rag-pill ${escapeHtml(item.status || "success")}">${escapeHtml(item.status || "success")}</span></td>
      <td>${escapeHtml(formatTime(item.timestamp))}</td>
    </tr>
  `).join("") : `<tr><td colspan="6" class="rag-empty">No audit entries match.</td></tr>`;
}

function renderAnalytics() {
  const todayKey = new Date().toISOString().slice(0, 10);
  const todayTraces = allTraces.filter((trace) => dateKey(trace.timestamp) === todayKey);
  const users = countBy(allTraces.map((trace) => trace.userId || "unknown"));
  const tools = countBy(allTraces.map((trace) => trace.tool_used || "Direct"));
  const topTool = Object.entries(tools).sort((a, b) => b[1] - a[1])[0]?.[0] || "-";
  const tokenEstimate = allTraces.length * 900;
  const kpis = qs("#analytics-kpis");
  if (kpis) {
    kpis.innerHTML = kpiMarkup([
      { label: "Queries Today", value: formatNumber(todayTraces.length) },
      { label: "Unique Users", value: formatNumber(Object.keys(users).length) },
      { label: "Most Used Tool", value: topTool },
      { label: "Est. Tokens", value: formatNumber(tokenEstimate) },
    ]);
  }
  renderQueryVolumeChart(allTraces);
  renderTopUsers(users);
  renderMostQueriedDocuments();
}

function renderQueryVolumeChart(traces) {
  const counts = countBy(traces.map((trace) => dateKey(trace.timestamp)).filter(Boolean));
  const labels = Object.keys(counts).sort().slice(-14);
  makeChart("queryVolume", "query-volume-chart", {
    type: "line",
    data: { labels, datasets: [{ label: "Queries", data: labels.map((key) => counts[key]), borderColor: chartColors()[1], tension: 0.3 }] },
    options: { responsive: true, plugins: { legend: { labels: { color: "#d1d5db" } } }, scales: { x: { ticks: { color: "#9ca3af" } }, y: { ticks: { color: "#9ca3af" } } } },
  });
}

function renderTopUsers(users) {
  const target = qs("#analytics-top-users");
  if (!target) return;
  const entries = Object.entries(users).sort((a, b) => b[1] - a[1]).slice(0, 5);
  target.innerHTML = entries.length ? entries.map(([user, count]) => `<li><span>${escapeHtml(user)}</span><strong>${formatNumber(count)}</strong></li>`).join("") : `<li>No users yet.</li>`;
}

function renderMostQueriedDocuments() {
  const target = qs("#queried-docs");
  if (!target) return;
  const docMentions = {};
  allTraces
    .filter((trace) => String(trace.tool_used || "").includes("search_department_documents"))
    .forEach((trace) => {
      allDocs.forEach((doc) => {
        if (traceInput(trace).toLowerCase().includes(doc.filename.toLowerCase())) {
          docMentions[doc.filename] = (docMentions[doc.filename] || 0) + 1;
        }
      });
    });
  const entries = Object.entries(docMentions).sort((a, b) => b[1] - a[1]).slice(0, 5);
  target.innerHTML = entries.length ? entries.map(([doc, count]) => `<li><span>${escapeHtml(doc)}</span><strong>${formatNumber(count)}</strong></li>`).join("") : `<li>No document mentions detected.</li>`;
}

async function handleUpload() {
  if (!selectedUploadFile) {
    setStatus("Choose a file first.", "error");
    return;
  }
  const visibility = qs("#upload-visibility")?.value || "student";
  const progress = qs("#upload-progress span");
  const uploadButton = qs("#btn-upload-document");
  if (uploadButton) uploadButton.disabled = true;
  setStatus("Uploading and indexing document...", "");
  let current = 8;
  const timer = setInterval(() => {
    current = Math.min(current + 12, 92);
    if (progress) progress.style.width = `${current}%`;
  }, 180);
  try {
    const result = await uploadDocument(selectedUploadFile, visibility);
    clearInterval(timer);
    if (progress) progress.style.width = "100%";
    setStatus(`Indexed ${formatNumber(result.chunks_indexed)} chunks as ${result.visibility}.`, "success");
    const history = JSON.parse(sessionStorage.getItem("rag_admin_uploads") || "[]");
    history.unshift({
      filename: result.filename || selectedUploadFile.name,
      visibility: result.visibility || visibility,
      chunks_indexed: result.chunks_indexed || 0,
      version_timestamp: result.version_timestamp || new Date().toISOString(),
    });
    sessionStorage.setItem("rag_admin_uploads", JSON.stringify(history.slice(0, 10)));
    selectedUploadFile = null;
    qs("#selected-file-name").textContent = "No file selected";
    loaded.documents = false;
    await loadDocuments(true);
  } catch (error) {
    clearInterval(timer);
    if (progress) progress.style.width = "0%";
    setStatus(error.message || "Upload failed.", "error");
  } finally {
    if (uploadButton) uploadButton.disabled = false;
  }
}

async function handleDelete(filename) {
  const target = String(filename || "").trim();
  if (!target) {
    setStatus("Enter a filename to delete.", "error");
    return;
  }
  if (!window.confirm(`Delete ${target}? This removes the file and indexed chunks.`)) return;
  try {
    await deleteDocument(target);
    setStatus(`Deleted ${target}.`, "success");
    loaded.documents = false;
    await loadDocuments(true);
  } catch (error) {
    setStatus(error.message || "Delete failed.", "error");
  }
}

function exportCsv(data, filename) {
  const rows = Array.isArray(data) ? data : [];
  const keys = [...new Set(rows.flatMap((row) => Object.keys(row || {})))];
  const csvRows = [keys.join(",")].concat(rows.map((row) => keys.map((key) => `"${String(row?.[key] ?? "").replaceAll('"', '""')}"`).join(",")));
  const blob = new Blob([csvRows.join("\n")], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function openModal(title, body) {
  if (!els.modal || !els.modalBody || !els.modalTitle) return;
  els.modalTitle.textContent = title;
  els.modalBody.innerHTML = body;
  els.modal.hidden = false;
}

function closeModal() {
  if (els.modal) els.modal.hidden = true;
}

function openDocModal(filename) {
  const doc = allDocs.find((item) => item.filename === filename);
  if (!doc) return;
  openModal(doc.filename, `
    <div class="detail-grid">
      <div><span>Type</span><strong>${escapeHtml(docExtension(doc))}</strong></div>
      <div><span>Visibility</span><strong>${escapeHtml(docVisibility(doc))}</strong></div>
      <div><span>Chunks</span><strong>${formatNumber(doc.chunks_indexed)}</strong></div>
      <div><span>Size</span><strong>${escapeHtml(formatBytes(doc.size_bytes))}</strong></div>
      <div><span>Uploaded</span><strong>${escapeHtml(formatTime(doc.latest_upload))}</strong></div>
      <div><span>Source</span><strong>${escapeHtml(doc.metadata?.source || doc.filename)}</strong></div>
    </div>
    <h3>Metadata</h3>
    <pre>${escapeHtml(JSON.stringify(doc.metadata || {}, null, 2))}</pre>
    <h3>Sample Chunk</h3>
    <pre>${escapeHtml(doc.sample_chunk || "No sample chunk available.")}</pre>
  `);
}

function openTraceModal(traceId) {
  const trace = allTraces.find((item) => item.id === traceId);
  if (!trace) return;
  openModal(trace.name || "Trace Detail", `
    <div class="detail-grid">
      <div><span>Type</span><strong>${escapeHtml(trace.type || "chat")}</strong></div>
      <div><span>Status</span><strong>${escapeHtml(traceStatus(trace))}</strong></div>
      <div><span>Latency</span><strong>${formatNumber(trace.latency)} ms</strong></div>
      <div><span>User</span><strong>${escapeHtml(trace.userId || "-")}</strong></div>
      <div><span>Tool</span><strong>${escapeHtml(trace.tool_used || "-")}</strong></div>
      <div><span>Time</span><strong>${escapeHtml(formatTime(trace.timestamp))}</strong></div>
    </div>
    <h3>Input</h3>
    <pre>${escapeHtml(trace.full_input || trace.input || "-")}</pre>
    <h3>Scores</h3>
    <pre>${escapeHtml(JSON.stringify(trace.scores || [], null, 2))}</pre>
  `);
}

function bindControls() {
  qsa(".rag-tab").forEach((tab) => tab.addEventListener("click", () => switchTab(tab.dataset.tab)));
  qs("#doc-search")?.addEventListener("input", (event) => {
    docSearch = event.target.value || "";
    renderDocuments();
  });
  qsa("[data-doc-filter]").forEach((button) => button.addEventListener("click", () => {
    visFilter = button.dataset.docFilter || "all";
    qsa("[data-doc-filter]").forEach((item) => item.classList.toggle("active", item === button));
    renderDocuments();
  }));
  qs("#trace-search")?.addEventListener("input", (event) => {
    traceSearch = event.target.value || "";
    renderTraces();
  });
  qsa("[data-trace-filter]").forEach((button) => button.addEventListener("click", () => {
    traceFilter = button.dataset.traceFilter || "all";
    qsa("[data-trace-filter]").forEach((item) => item.classList.toggle("active", item === button));
    renderTraces();
  }));
  qs("#audit-search")?.addEventListener("input", (event) => {
    auditSearch = event.target.value || "";
    renderAudit();
  });
  qsa("[data-audit-filter]").forEach((button) => button.addEventListener("click", () => {
    auditFilter = button.dataset.auditFilter || "all";
    qsa("[data-audit-filter]").forEach((item) => item.classList.toggle("active", item === button));
    renderAudit();
  }));
  qs("#export-audit")?.addEventListener("click", () => exportCsv(filteredAudit(), "audit_log.csv"));
  qs("#btn-upload-document")?.addEventListener("click", handleUpload);
  qs("#btn-delete-by-name")?.addEventListener("click", () => handleDelete(qs("#delete-file-name")?.value || ""));
  els.modalClose?.addEventListener("click", closeModal);
  els.modal?.addEventListener("click", (event) => {
    if (event.target === els.modal) closeModal();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeModal();
  });

  const dropzone = qs("#upload-dropzone");
  const fileInput = qs("#upload-file-input");
  dropzone?.addEventListener("click", () => fileInput?.click());
  dropzone?.addEventListener("dragover", (event) => {
    event.preventDefault();
    dropzone.classList.add("dragging");
  });
  dropzone?.addEventListener("dragleave", () => dropzone.classList.remove("dragging"));
  dropzone?.addEventListener("drop", (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragging");
    setSelectedFile(event.dataTransfer?.files?.[0]);
  });
  fileInput?.addEventListener("change", () => setSelectedFile(fileInput.files?.[0]));
}

function setSelectedFile(file) {
  selectedUploadFile = file || null;
  qs("#selected-file-name").textContent = selectedUploadFile ? selectedUploadFile.name : "No file selected";
  const progress = qs("#upload-progress span");
  if (progress) progress.style.width = "0%";
}

function showRagAdminLinks(role) {
  qsa("[data-rag-admin-link]").forEach((link) => {
    link.style.display = role === "student" ? "none" : "flex";
  });
}

async function init() {
  bindControls();
  await requireAuth({
    async onReady() {
      const profile = await fetchProfile();
      const role = (profile?.data?.role || "student").toLowerCase();
      showRagAdminLinks(role);
      if (role === "student") {
        window.location.assign("/dashboard");
        return;
      }
      await loadDocuments();
      await switchTab("documents");
    },
  });
}

init();
