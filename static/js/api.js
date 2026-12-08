/* Isolated per-tab session client with in-flight AbortController protection */

function getOrCreateSessionId() {
  const key = "reliefswarm_session_id";
  let sid = sessionStorage.getItem(key);
  if (!sid) {
    const rand = typeof crypto !== "undefined" && crypto.randomUUID
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 16)
      : Math.random().toString(36).slice(2, 14);
    sid = `rs-${rand}`;
    sessionStorage.setItem(key, sid);
  }
  return sid;
}

const SESSION_ID = getOrCreateSessionId();
let stepController = null;

export async function apiRequest(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-Session-ID": SESSION_ID,
      ...(options.headers || {}),
    },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `HTTP ${res.status}`);
  }
  return res.json();
}

export async function stepSwarmExclusive() {
  if (stepController) {
    return null; // Prevent overlapping auto-ticks on slow networks
  }
  stepController = new AbortController();
  try {
    return await apiRequest("/api/swarm/step", {
      method: "POST",
      signal: stepController.signal,
    });
  } finally {
    stepController = null;
  }
}
