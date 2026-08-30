import { uploadPdf, deleteDocument, fetchDocuments, fetchProfile } from "./api.js";
import { requireAuth } from "./shell.js";

const STUDENT_BLOCK_MESSAGE = "Only faculty or HOD accounts can upload or change department documents.";
let currentRole = "student";

function setText(selector, value) {
  const element = document.querySelector(selector);
  if (element) {
    element.textContent = value || "";
  }
}

function isStudentRole() {
  return String(currentRole || "").toLowerCase() === "student";
}

function showRagAdminLinks() {
  document.querySelectorAll("[data-rag-admin-link]").forEach((link) => {
    link.style.display = isStudentRole() ? "none" : "flex";
  });
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function normalizeDocumentList(body) {
  const docs = Array.isArray(body?.documents) ? body.documents : [];
  return docs.map((doc) => {
    if (typeof doc === "string") {
      return { filename: doc, visibility: "-", chunks_indexed: 0 };
    }
    return doc || {};
  }).filter((doc) => doc.filename);
}

async function handleDeleteByName(filename) {
  if (!filename || isStudentRole()) return;
  try {
    const body = await deleteDocument(filename);
    setText("#delete-status", body.answer || "Document deleted.");
    await loadDocumentList();
  } catch (error) {
    setText("#delete-status", error.message || "Delete failed. Please try again.");
  }
}

async function loadDocumentList() {
  const tbody = document.querySelector("#docs-list");
  if (!tbody) return;
  try {
    const body = await fetchDocuments();
    const docs = normalizeDocumentList(body);
    if (!docs.length) {
      tbody.innerHTML = `
        <tr>
          <td colspan="3" style="text-align:center; color:var(--text-secondary);">No documents indexed yet.</td>
        </tr>
      `;
      return;
    }

    tbody.innerHTML = docs.map((doc) => {
      const filename = escapeHtml(doc.filename);
      const visibility = escapeHtml(doc.visibility || "-");
      const chunks = Number(doc.chunks_indexed || 0);
      return `
        <tr>
          <td>
            ${filename}
            ${chunks ? `<span style="display:block; color:var(--text-secondary); font-size:12px;">${chunks} chunks indexed</span>` : ""}
          </td>
          <td>${visibility}</td>
          <td><button class="delete-doc-row-btn" type="button" data-file="${filename}">Delete</button></td>
        </tr>
      `;
    }).join("");

    tbody.querySelectorAll(".delete-doc-row-btn").forEach((button) => {
      button.addEventListener("click", () => handleDeleteByName(button.dataset.file));
    });
  } catch (error) {
    console.error("Failed to load documents:", error);
    tbody.innerHTML = `
      <tr>
        <td colspan="3" style="text-align:center; color:#ef4444;">Could not load documents.</td>
      </tr>
    `;
  }
}

async function handleUpload(event) {
  event.preventDefault();
  if (isStudentRole()) {
    setText("#upload-status", STUDENT_BLOCK_MESSAGE);
    return;
  }

  const fileInput = document.querySelector("#pdf-file");
  const visibilityInput = document.querySelector("#visibility");
  const file = fileInput?.files?.[0];
  const visibility = visibilityInput?.value || "student";

  if (!file) {
    setText("#upload-status", "Please select a supported document.");
    return;
  }

  setText("#upload-status", "Processing and indexing document...");
  const btn = document.querySelector("#btn-upload");
  if (btn) btn.disabled = true;

  try {
    const body = await uploadPdf(file, visibility);
    setText("#upload-status", body.answer || "Document successfully indexed!");
    await loadDocumentList();
    
    // Reset UI
    if (fileInput) fileInput.value = "";
  } catch (error) {
    const message = String(error.message || "");
    setText("#upload-status", message && !message.includes("PDF") ? message : "Upload failed. Please try again.");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function handleDelete(event) {
  event.preventDefault();
  if (isStudentRole()) {
    setText("#delete-status", STUDENT_BLOCK_MESSAGE);
    return;
  }

  const filename = (document.querySelector("#delete-file-name")?.value || "").trim();
  if (!filename) {
    setText("#delete-status", "Enter a file name like policy.pdf.");
    return;
  }

  try {
    await handleDeleteByName(filename);
  } catch (_) {}
}

async function initDocuments() {
  const form = document.querySelector("#upload-form");
  if (form) {
    form.addEventListener("submit", handleUpload);
  }
  const deleteBtn = document.querySelector("#btn-delete-doc");
  if (deleteBtn) {
    deleteBtn.addEventListener("click", handleDelete);
  }

  await requireAuth({
    async onReady() {
      try {
        const body = await fetchProfile();
        currentRole = (body.data?.role || "student").toLowerCase();
      } catch {
        currentRole = "student";
      }
      showRagAdminLinks();

      if (isStudentRole()) {
        window.location.assign("/dashboard");
        return;
      } else {
        setText("#upload-status", "");
      }
      await loadDocumentList();
    },
  });
}

initDocuments();
