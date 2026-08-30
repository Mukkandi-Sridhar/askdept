import { getIdToken } from "https://www.gstatic.com/firebasejs/12.7.0/firebase-auth.js";
import { 
  collection, 
  query, 
  where, 
  orderBy, 
  onSnapshot 
} from "https://www.gstatic.com/firebasejs/12.7.0/firebase-firestore.js";
import { db } from "./firebase_app.js";

import { state } from "./session.js";


async function authHeaders(forceRefresh = false) {
  if (!state.user) {
    throw new Error("Please sign in first.");
  }

  try {
    const token = await getIdToken(state.user, forceRefresh);
    return {
      Authorization: `Bearer ${token}`,
    };
  } catch (err) {
    console.error("Token Retrieval Error:", err);
    throw new Error("Session expired. Please sign in again.");
  }
}


function triggerLogout() {
  localStorage.removeItem("authToken");
  // We can't easily trigger the Firebase sign out here without importing it
  // and causing circular deps, but clearing the token and redirecting works.
  window.location.href = "/login";
}


async function parseJsonResponse(response, fallbackMessage) {
  if (response.status === 401) {
    throw new Error("Authentication failed.");
  }

  let body = null;
  try {
    body = await response.json();
  } catch (_) {
    body = {};
  }
  if (response.ok && body?.status !== "error") {
    return body;
  }
  throw new Error(body.answer || body.detail || fallbackMessage);
}

async function fetchWithAuthRetry(url, options = {}, fallbackMessage) {
  const buildOptions = async (forceRefresh = false) => ({
    ...options,
    headers: {
      ...(options.headers || {}),
      ...(await authHeaders(forceRefresh)),
    },
  });

  let response = await fetch(url, await buildOptions(false));
  if (response.status === 401) {
    response = await fetch(url, await buildOptions(true));
  }
  if (response.status === 401) {
    triggerLogout();
  }
  return parseJsonResponse(response, fallbackMessage);
}


export async function fetchProfile(forceRefresh = false) {
  const response = await fetch("/me", {
    headers: await authHeaders(forceRefresh),
  });
  return parseJsonResponse(response, "Could not load profile.");
}


export async function fetchSessions() {
  return fetchWithAuthRetry("/session-history", {}, "Could not load sessions.");
}


export async function fetchSessionHistory(sessionId) {
  return fetchWithAuthRetry(`/session-history/${sessionId}`, {}, "Could not load session history.");
}


export function subscribeToSessions(uid, callback) {
  if (!uid) return () => {};
  
  const q = query(
    collection(db, "user_chats", uid, "sessions"),
    orderBy("updated_at", "desc")
  );
  
  return onSnapshot(q, (snapshot) => {
    const sessions = snapshot.docs.map(doc => ({
      id: doc.id,
      ...doc.data()
    }));
    callback(sessions);
  }, (error) => {
    console.error("Error listening to sessions:", error);
  });
}


export async function uploadPdf(file, visibility = "student") {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("visibility", visibility);

  return fetchWithAuthRetry("/api/upload_pdf", {
    method: "POST",
    body: formData,
  }, "Could not upload PDF.");
}

export async function fetchDocuments() {
  return fetchWithAuthRetry("/api/documents", {}, "Could not load documents.");
}

export async function deleteDocument(filename) {
  return fetchWithAuthRetry(`/api/documents/${encodeURIComponent(filename)}`, {
    method: "DELETE",
  }, "Could not delete document.");
}

export async function fetchDocumentsList() {
  return fetchDocuments();
}

export async function fetchDocumentStats() {
  return fetchWithAuthRetry("/api/documents/stats", {}, "Could not load document stats.");
}

export async function fetchTraces() {
  return fetchWithAuthRetry("/api/observability/traces", {}, "Could not load traces.");
}

export async function fetchAuditLog() {
  return fetchWithAuthRetry("/api/observability/audit", {}, "Could not load audit log.");
}

export async function uploadDocument(file, visibility = "student") {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("visibility", visibility);
  return fetchWithAuthRetry("/api/upload", {
    method: "POST",
    body: formData,
  }, "Upload failed.");
}
