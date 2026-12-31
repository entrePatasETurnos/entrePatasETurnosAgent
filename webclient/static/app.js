"use strict";

// The whole sign-in story:
//   1. Google's button gives this page an ID token.
//   2. /session/google (server.py) swaps it for a session and returns a short-lived access token.
//   3. The access token is the first WebSocket frame: {"type":"auth","token":...}.
//   4. A minute before it expires, /session/refresh gets a new one and we send "auth" again.

const $ = (id) => document.getElementById(id);
const MAX_TURNS = 50; // the agent's AGENT_MAX_HISTORY_TURNS
const MAX_TURN_CHARS = 4000; // AGENT_MAX_MESSAGE_CHARS
const MAX_FRAME_BYTES = 60_000; // the agent closes above 64 KiB
const MAX_EVENTS = 200;

const PROBLEMS = {
  invalid_assertion: "Google sign-in was not accepted. Try again.",
  account_link_required: "This email already has an account that is not linked to Google.",
  account_unavailable: "This account is disabled.",
  provider_unavailable: "Google did not answer. Try again in a moment.",
  api_unreachable: "The Entre Patas API did not answer.",
};

let config;
let token = null; // memory only: never in localStorage, a URL or the event log
let refreshTimer, reconnectTimer;
let renewing = null;
let socket = null;
let ready = false;
let refused = 0; // 4401 in a row
let history = []; // sent with every message: the agent may have forgotten the session
let sessionId = crypto.randomUUID(); // this conversation; "new chat" starts another
let reply = null; // the running reply: {id, question, text, bubble, note}

// --- session ---------------------------------------------------------------------------------

async function post(path, body = {}) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  return { status: response.status, ok: response.ok, data };
}

function useSession(session) {
  token = session.accessToken;
  $("user").textContent = session.userName;
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(renew, Math.max(5, session.expiresIn - 60) * 1000);
  showSignedIn(true);
  if (socket?.readyState === WebSocket.OPEN) sendFrame({ type: "auth", token });
  else connect();
}

/** A new access token. A refresh token works once, so only one tab refreshes at a time. */
function renew() {
  renewing ??= navigator.locks.request("lab-session", refreshSession).finally(() => (renewing = null));
  return renewing;
}

async function refreshSession() {
  let result;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      result = await post("/session/refresh");
    } catch {
      result = { status: 0, ok: false, data: { error: "lab_unreachable" } };
    }
    if (result.ok) return useSession(result.data);
    if (result.status === 401) return signedOut();
    await new Promise((done) => setTimeout(done, 1500)); // a race (409) or a network failure
  }
  setStatus("Offline");
  showProblem(PROBLEMS[result.data.error] ?? "Could not renew your sign-in. Retrying…");
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(renew, 15_000);
}

async function onGoogle({ credential }) {
  showProblem("");
  setStatus("Signing in…");
  try {
    const { ok, data } = await post("/session/google", { idToken: credential });
    if (ok) return useSession(data);
    showProblem(PROBLEMS[data.error] ?? "Could not sign in. Try again.");
  } catch {
    showProblem("The lab server did not answer. Is docker compose running?");
  }
  setStatus("Signed out");
}

function signedOut() {
  token = null;
  refused = 0;
  clearTimeout(refreshTimer);
  disconnect();
  newChat();
  $("events").textContent = "";
  $("user").textContent = "";
  showProblem("");
  showSignedIn(false);
  setStatus("Signed out");
  loadGoogle();
}

function loadGoogle() {
  if (window.google?.accounts) return drawGoogleButton();
  if ($("gsi")) return;
  const script = document.createElement("script");
  script.id = "gsi";
  script.src = "https://accounts.google.com/gsi/client";
  script.onload = drawGoogleButton;
  script.onerror = () => {
    script.remove();
    showProblem("Could not load Google sign-in. Check your connection or ad blocker, then reload.");
  };
  document.head.append(script);
}

let googleReady = false;
function drawGoogleButton() {
  if (googleReady) return; // already drawn: the section is only hidden and shown
  googleReady = true;
  google.accounts.id.initialize({ client_id: config.googleClientId, callback: onGoogle, ux_mode: "popup" });
  google.accounts.id.renderButton($("google-button"), { type: "standard", size: "large", text: "continue_with", width: 300 });
}

// --- WebSocket -------------------------------------------------------------------------------

function sendFrame(frame) {
  socket.send(JSON.stringify(frame));
  logEvent("→", frame.type === "auth" ? { ...frame, token: "(hidden)" } : frame);
}

function disconnect() {
  clearTimeout(reconnectTimer);
  const old = socket;
  socket = null;
  ready = false;
  if (old) old.close();
  endReply();
  updateButtons();
}

function connect() {
  disconnect();
  if (!token) return;
  setStatus("Connecting…");
  const ws = (socket = new WebSocket(config.agentUrl));
  ws.onopen = () => ws === socket && sendFrame({ type: "auth", token });
  ws.onmessage = ({ data }) => ws === socket && onEvent(JSON.parse(data));
  ws.onclose = ({ code }) => ws === socket && onClose(code);
}

function onClose(code) {
  logEvent("×", `closed ${code}`);
  socket = null;
  ready = false;
  endReply("The connection closed.");
  updateButtons();
  if (code === 4408) {
    setStatus("Idle");
    return showProblem("Disconnected for inactivity. Reload the page to continue.");
  }
  if (code === 4401) {
    if (++refused > 1) {
      setStatus("Refused");
      return showProblem("The agent refused your sign-in. Run: docker compose logs agent");
    }
    return void renew(); // reconnects with a new token
  }
  setStatus("Agent offline, retrying…"); // e.g. docker compose is rebuilding it
  reconnectTimer = setTimeout(connect, 2000);
}

function onEvent(event) {
  logEvent("←", event);
  if (event.type === "ready") {
    ready = true;
    refused = 0;
    setStatus("Connected");
    showProblem("");
    updateButtons();
    return;
  }
  if (event.type === "error" && event.error.code === "token_expired") renew();
  if (!reply || (event.id && event.id !== reply.id)) {
    if (event.type === "error" && event.error.code !== "unauthorized") showProblem(event.error.message);
    return;
  }
  if (event.type === "activity") {
    reply.note.textContent = event.label;
  } else if (event.type === "delta") {
    reply.note.textContent = "";
    reply.text += event.text;
    reply.bubble.firstChild.textContent = reply.text;
    scrollDown();
  } else if (event.type === "done") {
    if (reply.text) remember(reply.question, reply.text);
    endReply(event.finish === "complete" ? "" : event.finish);
  } else if (event.type === "error") {
    endReply(`${event.error.code}: ${event.error.message}`);
  }
}

// --- chat ------------------------------------------------------------------------------------

function ask(question) {
  addBubble("user", question);
  const id = crypto.randomUUID();
  const bubble = addBubble("assistant", "");
  const note = document.createElement("span");
  note.className = "note";
  note.textContent = "Thinking…";
  bubble.append(note);
  reply = { id, question, text: "", bubble, note };

  const frame = { type: "chat", id, message: question, history, session_id: sessionId };
  while (frame.history.length && new TextEncoder().encode(JSON.stringify(frame)).length > MAX_FRAME_BYTES) {
    frame.history = frame.history.slice(2);
  }
  sendFrame(frame);
  updateButtons();
  scrollDown();
}

function remember(question, answer) {
  const cut = (text) => Array.from(text).slice(0, MAX_TURN_CHARS).join("");
  history = [...history, { role: "user", text: cut(question) }, { role: "assistant", text: cut(answer) }];
  history = history.slice(-MAX_TURNS);
}

function endReply(problem = "") {
  if (!reply) return;
  reply.note.textContent = problem;
  reply.note.classList.toggle("failed", Boolean(problem));
  if (!problem && !reply.text) reply.note.textContent = "(empty answer)";
  reply = null;
  updateButtons();
  scrollDown();
}

function newChat() {
  if (reply && ready) sendFrame({ type: "stop", id: reply.id });
  reply = null;
  history = [];
  sessionId = crypto.randomUUID();
  $("messages").replaceChildren();
  updateButtons();
}

// --- page ------------------------------------------------------------------------------------

function addBubble(role, text) {
  const bubble = document.createElement("div");
  bubble.className = `message ${role}`;
  bubble.append(document.createTextNode(text)); // text only: an answer is never run as HTML
  $("messages").append(bubble);
  return bubble;
}

function logEvent(arrow, data) {
  const line = `${arrow} ${typeof data === "string" ? data : JSON.stringify(data)}\n`;
  const log = $("events");
  log.append(line);
  while (log.childNodes.length > MAX_EVENTS) log.firstChild.remove();
  log.scrollTop = log.scrollHeight;
}

function showSignedIn(yes) {
  $("sign-in").hidden = yes;
  $("composer").hidden = !yes;
  $("new-chat").hidden = !yes;
  $("sign-out").hidden = !yes;
  if (yes && !reply) $("text").focus();
}

function updateButtons() {
  $("send").disabled = !ready || Boolean(reply);
  $("send").hidden = Boolean(reply);
  $("stop").hidden = !reply;
}

function setStatus(text) {
  $("status").textContent = text;
}

function showProblem(text) {
  $("problem").textContent = text;
  $("problem").hidden = !text;
}

function scrollDown() {
  const main = document.querySelector("main");
  main.scrollTop = main.scrollHeight;
}

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const question = $("text").value.trim();
  if (!question || !ready || reply) return;
  $("text").value = "";
  showProblem("");
  ask(question);
});

$("text").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("composer").requestSubmit();
  }
});

$("stop").addEventListener("click", () => {
  if (reply && ready) sendFrame({ type: "stop", id: reply.id });
});

$("new-chat").addEventListener("click", newChat);

$("sign-out").addEventListener("click", async () => {
  const result = await post("/session/end", { accessToken: token }).catch(() => null);
  if (!result?.ok) return showProblem("Could not sign out: the lab server did not answer.");
  window.google?.accounts?.id.disableAutoSelect();
  signedOut();
  if (!result.data.revoked) showProblem("Signed out here, but the API did not confirm it.");
});

(async () => {
  try {
    config = await (await fetch("/config")).json();
  } catch {
    return showProblem("The lab server did not answer. Reload the page.");
  }
  await renew(); // still signed in from last time?
})();
