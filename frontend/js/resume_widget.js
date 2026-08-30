const MAX_RESUME_BYTES = 5 * 1024 * 1024;

function toast(message, type = "info") {
  window.dispatchEvent(new CustomEvent("dept-toast", {
    detail: { message, type },
  }));
}

function style(element, rules) {
  element.style.cssText = rules;
  return element;
}

function button(label) {
  const node = document.createElement("button");
  node.type = "button";
  node.textContent = label;
  style(node, [
    "border:1px solid var(--accent-green, #19c37d)",
    "border-radius:8px",
    "background:transparent",
    "color:var(--text-main)",
    "cursor:pointer",
    "font:inherit",
    "font-size:12px",
    "min-height:30px",
    "padding:0 10px",
  ].join(";"));
  return node;
}

function mutedText(text) {
  const node = document.createElement("div");
  node.textContent = text;
  style(node, [
    "color:var(--text-secondary)",
    "font-size:12px",
    "line-height:1.35",
    "overflow:hidden",
    "text-overflow:ellipsis",
    "white-space:nowrap",
  ].join(";"));
  return node;
}

function ensureSlot() {
  let slot = document.querySelector("#resume-widget-slot");
  if (slot) return slot;

  slot = document.createElement("div");
  slot.id = "resume-widget-slot";
  style(slot, "padding:0 12px 12px");

  const search = document.querySelector(".sidebar-search-container");
  if (search?.parentNode) {
    search.insertAdjacentElement("afterend", slot);
  } else {
    document.querySelector("#app-sidebar")?.appendChild(slot);
  }
  return slot;
}

async function parseResponse(response, fallback) {
  let body = {};
  try {
    body = await response.json();
  } catch (_) {
    body = {};
  }
  if (response.ok) return body;
  throw new Error(body.detail || body.answer || fallback);
}

async function resumeFetch(path, options, authHeadersFn, fallback) {
  const headers = await authHeadersFn();
  const response = await fetch(path, {
    ...options,
    headers: {
      ...(options?.headers || {}),
      ...headers,
    },
  });
  return parseResponse(response, fallback);
}

function makeCard() {
  const card = document.createElement("div");
  style(card, [
    "background:var(--bg-composer)",
    "border:1px solid var(--border-subtle)",
    "border-radius:10px",
    "padding:12px",
    "display:grid",
    "gap:8px",
    "box-sizing:border-box",
  ].join(";"));
  return card;
}

function renderHeader(card, uploaded) {
  const header = document.createElement("div");
  style(header, [
    "display:flex",
    "align-items:center",
    "justify-content:space-between",
    "gap:8px",
    "min-width:0",
  ].join(";"));

  const title = document.createElement("strong");
  title.textContent = "Your Resume";
  style(title, [
    "color:var(--text-main)",
    "font-size:13px",
    "font-weight:650",
    "min-width:0",
  ].join(";"));

  header.appendChild(title);
  if (uploaded) {
    const badge = document.createElement("span");
    badge.textContent = "Uploaded";
    style(badge, [
      "border:1px solid var(--accent-green, #19c37d)",
      "border-radius:999px",
      "color:var(--accent-green, #19c37d)",
      "font-size:11px",
      "font-weight:650",
      "padding:2px 7px",
      "white-space:nowrap",
    ].join(";"));
    header.appendChild(badge);
  }
  card.appendChild(header);
}

async function fetchStatus(authHeadersFn) {
  return resumeFetch("/api/resume/mine", {}, authHeadersFn, "Could not load resume status.");
}

async function uploadResume(file, authHeadersFn) {
  if (!file) return null;
  if (file.type && file.type !== "application/pdf") {
    throw new Error("Only PDF resumes are supported.");
  }
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    throw new Error("Only PDF resumes are supported.");
  }
  if (file.size > MAX_RESUME_BYTES) {
    throw new Error("Resume must be 5MB or smaller.");
  }

  const formData = new FormData();
  formData.append("file", file);
  return resumeFetch(
    "/api/resume/upload",
    { method: "POST", body: formData },
    authHeadersFn,
    "Could not upload resume.",
  );
}

async function deleteResume(authHeadersFn) {
  return resumeFetch(
    "/api/resume/mine",
    { method: "DELETE" },
    authHeadersFn,
    "Could not delete resume.",
  );
}

export async function initResumeWidget(profile, authHeadersFn) {
  if (String(profile?.role || "").toLowerCase() !== "student" || !profile?.reg_no) return;
  if (typeof authHeadersFn !== "function") return;

  const slot = ensureSlot();
  let status = { has_resume: false, filename: null, uploaded_at: null };
  let busy = false;

  const setBusy = (value) => {
    busy = value;
    render();
  };

  const refresh = async () => {
    status = await fetchStatus(authHeadersFn);
    render();
  };

  const chooseFile = () => {
    if (busy) return;
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".pdf,application/pdf";
    input.addEventListener("change", async () => {
      const file = input.files?.[0];
      if (!file) return;
      try {
        setBusy(true);
        await uploadResume(file, authHeadersFn);
        toast("Resume uploaded and indexed", "success");
        await refresh();
      } catch (error) {
        toast(error?.message || "Resume upload failed.", "error");
      } finally {
        setBusy(false);
      }
    }, { once: true });
    input.click();
  };

  const remove = async () => {
    if (busy) return;
    if (!window.confirm("Delete your uploaded resume?")) return;
    try {
      setBusy(true);
      await deleteResume(authHeadersFn);
      toast("Resume deleted", "success");
      await refresh();
    } catch (error) {
      toast(error?.message || "Resume delete failed.", "error");
    } finally {
      setBusy(false);
    }
  };

  function render() {
    slot.replaceChildren();
    const card = makeCard();
    const hasResume = Boolean(status?.has_resume);
    renderHeader(card, hasResume);
    card.appendChild(mutedText(busy ? "Uploading..." : hasResume ? (status.filename || `${profile.reg_no}.pdf`) : "Not uploaded yet"));

    const actions = document.createElement("div");
    style(actions, "display:flex;gap:8px;flex-wrap:wrap");

    if (hasResume) {
      const replaceButton = button(busy ? "Uploading..." : "Replace");
      replaceButton.disabled = busy;
      replaceButton.addEventListener("click", chooseFile);
      const deleteButton = button("Delete");
      deleteButton.disabled = busy;
      deleteButton.addEventListener("click", remove);
      actions.append(replaceButton, deleteButton);
    } else {
      const uploadButton = button(busy ? "Uploading..." : "Upload Resume");
      uploadButton.disabled = busy;
      uploadButton.addEventListener("click", chooseFile);
      actions.appendChild(uploadButton);
    }

    card.appendChild(actions);
    slot.appendChild(card);
  }

  render();
  try {
    await refresh();
  } catch (error) {
    toast(error?.message || "Could not load resume status.", "error");
  }
}
