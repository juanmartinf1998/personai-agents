"use strict";

const $ = (id) => document.getElementById(id);
// The demo user's data is stored separately ("demo:...") so it never mixes with yours.
const GLOBAL_KEYS = new Set(["password", "role", "mode", "device_id"]);
let role = (() => { try { return JSON.parse(localStorage.getItem("role")) || "owner"; } catch { return "owner"; } })();
const nsKey = (key) => (role === "demo" && !GLOBAL_KEYS.has(key) ? `demo:${key}` : key);
const store = {
  get(key, fallback) {
    try { return JSON.parse(localStorage.getItem(nsKey(key))) ?? fallback; } catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(nsKey(key), JSON.stringify(value)); } catch { /* storage unavailable */ }
  },
  del(key) { try { localStorage.removeItem(nsKey(key)); } catch { /* same */ } },
};

const HISTORY_MAX = 30;
let password = store.get("password", "");
let running = false;
let current = null; // report being shown

// ---------- Shared helpers (also used by the other modules) ----------
function renderMarkdownInto(el, md) {
  el.innerHTML = DOMPurify.sanitize(marked.parse(md || "_The model returned no text._"));
  el.querySelectorAll("a").forEach((a) => { a.target = "_blank"; a.rel = "noopener noreferrer"; });
}

// Reads a Server-Sent Events stream ("data: {...}\n\n") and calls onEvent for each event.
async function readSSE(res, onEvent) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      for (const line of chunk.split("\n")) {
        if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)));
      }
    }
  }
}

let appInfo = { models: [], default_model: "" };
const modelOptions = (selected) => appInfo.models
  .map((m) => `<option value="${m}" ${m === selected ? "selected" : ""}>${m.replace("claude-", "")}</option>`)
  .join("");

// This device's id (the demo user's documents are stored on the server under it)
const deviceId = (() => {
  let id = null;
  try { id = JSON.parse(localStorage.getItem("device_id")); } catch { /* ignore */ }
  if (!id) {
    id = (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2) + Date.now()).replace(/[^a-zA-Z0-9-]/g, "");
    try { localStorage.setItem("device_id", JSON.stringify(id)); } catch { /* ignore */ }
  }
  return id;
})();

// ---------- Toasts ----------
let toastTimer = null;
function toast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 3200);
}

// ---------- Memory (on this device) ----------
const memory = {
  list: () => store.get("memory", []),
  enabled: () => store.get("memory_on", true),
  payload() { return this.enabled() ? this.list() : null; },
  add(item) {
    const list = this.list();
    if (!item || list.some((m) => m.toLowerCase() === item.toLowerCase())) return;
    list.push(item);
    store.set("memory", list.slice(-30));
    document.dispatchEvent(new CustomEvent("app:memory"));
  },
  remove(i) {
    const list = this.list();
    list.splice(i, 1);
    store.set("memory", list);
    document.dispatchEvent(new CustomEvent("app:memory"));
  },
};
// Events shared by all agents
// ---------- Answer language and prompt enhancer (Settings → Answers) ----------
const DEVICE_LANGUAGE = ({ es: "Spanish", pt: "Portuguese", fr: "French", it: "Italian", de: "German", en: "English" })[
  (navigator.language || "en").slice(0, 2).toLowerCase()] || "English";
let fromPreset = false;  // set by presets.js for the next request
function markPreset() { fromPreset = true; }
function requestOptions() {
  const chosen = store.get("reply_language", "auto");
  const preset = fromPreset;
  fromPreset = false;
  // Presets are written in English: on "auto" they answer in the device's language instead.
  const language = chosen !== "auto" ? chosen : preset ? DEVICE_LANGUAGE : null;
  return { language, improve: !preset && store.get("improve_prompts", true) };
}

function commonEvent(ev, addStep) {
  if (ev.type === "enhanced") { addStep(`✨ Improved question: “${ev.text}”`); return true; }
  if (ev.type === "memory") { memory.add(ev.item); toast(`🧠 Remembered: ${ev.item}`); return true; }
  if (ev.type === "subagent") {
    if (ev.status === "start") addStep(`🤝 Asking the researcher for help: “${ev.question}”`);
    else if (ev.status === "tool") addStep(`   ↳ ${ev.name === "web_search" ? "🔎" : "📄"} ${ev.input.query || ev.input.url || ""}`);
    else if (ev.status === "done") addStep("   ↳ The researcher answered");
    return true;
  }
  return ev.type === "llm_call" || ev.type === "done";
}

// ---------- API ----------
async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: {
      ...(typeof options.body === "string" ? { "Content-Type": "application/json" } : {}),
      Authorization: `Bearer ${password}`,
      "X-Workspace": deviceId,
      ...(options.headers || {}),
    },
  });
  if (res.status === 401) { logout("Wrong password."); throw new Error("401"); }
  if (!res.ok) {
    let detail = `Error ${res.status}`;
    try { detail = (await res.json()).detail || detail; } catch { /* no JSON body */ }
    throw new Error(detail);
  }
  return res;
}

async function loadMe() {
  const me = await (await api("/api/me")).json();
  if (me.role !== role) {
    // The user changed (owner ↔ demo): reload to read that user's data.
    store.set("role", me.role);
    location.reload();
    await new Promise(() => {});
  }
  document.body.classList.toggle("is-demo", me.role === "demo");
  document.body.classList.toggle("is-owner", me.role === "owner");
  if ($("inbox-badge")) {
    $("inbox-badge").hidden = !me.unread;
    $("inbox-badge").textContent = me.unread > 9 ? "9+" : String(me.unread || "");
  }
  $("demo-banner").hidden = me.role !== "demo";
  $("demo-left").textContent = `${me.remaining_today} of ${me.daily_limit}`;
  $("remaining").textContent = `${me.remaining_today} left today`;
  appInfo = me;
  $("model").innerHTML = modelOptions(store.get("model", me.default_model));
  document.dispatchEvent(new CustomEvent("app:me", { detail: me }));
}

// ---------- Sign-in ----------
function showScreen(name) {
  $("login").hidden = name !== "login";
  $("app").hidden = name !== "app";
}

async function tryEnter() {
  try { await loadMe(); showScreen("app"); renderHistory(); $("question").focus(); }
  catch (e) { if (e.message !== "401") { showScreen("app"); showError(e.message); } }
}

function logout(msg = "") {
  if (role === "demo") {
    // Signing out of the demo wipes everything the guest loaded on this device.
    try {
      Object.keys(localStorage).filter((k) => k.startsWith("demo:")).forEach((k) => localStorage.removeItem(k));
    } catch { /* no storage */ }
  }
  password = ""; store.del("password");
  showScreen("login");
  $("login-error").textContent = msg;
  $("password").value = "";
}

async function login(pass) {
  password = pass;
  $("login-error").textContent = "";
  store.set("password", password);
  try { await loadMe(); showScreen("app"); renderHistory(); }
  catch (err) { if (err.message !== "401") $("login-error").textContent = err.message; }
}
$("login-form").addEventListener("submit", (e) => { e.preventDefault(); login($("password").value); });

// “Try the demo” button (only if the server has a public demo user)
fetch("/api/config").then((r) => r.json()).then((cfg) => {
  if (cfg.demo_enabled && cfg.demo_password) {
    $("demo-login").hidden = false;
    $("demo-login-btn").addEventListener("click", () => login(cfg.demo_password));
  }
}).catch(() => {});
$("logout-btn").addEventListener("click", () => logout());

// ---------- Research ----------
function addStep(text, cls = "") {
  const li = document.createElement("li");
  li.textContent = text;
  if (cls) li.className = cls;
  $("steps").appendChild(li);
  return li;
}

function showError(msg) { $("run-error").textContent = msg; }

function resetRunView(question) {
  $("composer").hidden = true;
  $("run").hidden = false;
  $("run-question").textContent = question;
  $("steps").innerHTML = "";
  $("steps-box").open = true;
  $("steps-title").textContent = "Researching…";
  $("steps-title").classList.add("pulse");
  $("report").hidden = true;
  $("meta").hidden = true;
  $("actions").hidden = true;
  showError("");
}

function handleEvent(ev, question) {
  if (commonEvent(ev, addStep)) return;
  switch (ev.type) {
    case "thinking":
      addStep(ev.text.slice(0, 280), "thinking");
      break;
    case "tool_call": {
      const isSearch = ev.name === "web_search";
      const arg = ev.input.query || ev.input.url || "";
      addStep(`${isSearch ? "🔎 Searching" : "📄 Reading"}: ${arg}`);
      break;
    }
    case "tool_result":
      if (ev.error) addStep(`⚠️ ${ev.preview.slice(0, 140)}`, "err");
      break;
    case "report": {
      const item = {
        id: Date.now().toString(36), question, date: new Date().toISOString(),
        report: ev.report, model: ev.model, input_tokens: ev.input_tokens,
        output_tokens: ev.output_tokens, cost_usd: ev.cost_usd, actions: ev.actions,
      };
      saveToHistory(item);
      showReport(item, { keepSteps: true });
      document.dispatchEvent(new CustomEvent("app:answer", { detail: ev.report }));
      break;
    }
    case "error":
      showError(`Something went wrong: ${ev.message}`);
      break;
  }
}

async function research(question) {
  if (running) return;
  running = true;
  $("ask-btn").disabled = true;
  resetRunView(question);
  try {
    const res = await api("/api/research", {
      method: "POST",
      body: JSON.stringify({ question, model: $("model").value, memory: memory.payload(), ...requestOptions() }),
    });
    await readSSE(res, (ev) => handleEvent(ev, question));
  } catch (e) {
    if (e.message !== "401") showError(e.message === "Failed to fetch" ? "Can't reach the server." : e.message);
  } finally {
    running = false;
    $("ask-btn").disabled = false;
    $("steps-title").classList.remove("pulse");
    if ($("report").hidden) { $("steps-title").textContent = "No report"; $("actions").hidden = false; }
    loadMe().catch(() => {});
  }
}

$("ask-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("question").value.trim();
  if (q.length >= 3) research(q);
});
$("question").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("ask-form").requestSubmit();
});
$("model").addEventListener("change", () => store.set("model", $("model").value));

// ---------- Showing a report ----------
function renderMarkdown(md) { renderMarkdownInto($("report"), md); }

function showReport(item, { keepSteps = false } = {}) {
  current = item;
  if (!keepSteps) {
    resetRunView(item.question);
    $("steps-box").hidden = true;
  } else {
    $("steps-box").hidden = false;
    $("steps-box").open = false;
    $("steps-title").textContent = `Process: ${item.actions} action${item.actions === 1 ? "" : "s"}`;
  }
  $("steps-title").classList.remove("pulse");
  renderMarkdown(item.report);
  $("report").hidden = false;
  const cost = item.cost_usd != null ? ` · US$ ${item.cost_usd.toFixed(4)}` : "";
  $("meta").textContent =
    `${item.model.replace("claude-", "")} · ${item.input_tokens.toLocaleString()} + ` +
    `${item.output_tokens.toLocaleString()} tokens${cost} · ${new Date(item.date).toLocaleString()}`;
  $("meta").hidden = false;
  $("actions").hidden = false;
  $("share-btn").hidden = !navigator.share;
  renderHistory();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function newResearch() {
  current = null;
  $("run").hidden = true;
  $("steps-box").hidden = false;
  $("composer").hidden = false;
  $("question").value = "";
  $("question").focus();
  closeHistory();
  renderHistory();
}

$("again-btn").addEventListener("click", newResearch);
$("new-btn").addEventListener("click", newResearch);
$("copy-btn").addEventListener("click", async () => {
  if (!current) return;
  try { await navigator.clipboard.writeText(current.report); $("copy-btn").textContent = "Copied!"; }
  catch { $("copy-btn").textContent = "Couldn't copy"; }
  setTimeout(() => ($("copy-btn").textContent = "Copy"), 1500);
});
$("download-btn").addEventListener("click", () => {
  if (!current) return;
  const blob = new Blob([current.report], { type: "text/markdown" });
  const a = Object.assign(document.createElement("a"), {
    href: URL.createObjectURL(blob),
    download: `report-${current.id}.md`,
  });
  a.click();
  URL.revokeObjectURL(a.href);
});
$("share-btn").addEventListener("click", () => {
  if (current) navigator.share({ title: current.question, text: current.report }).catch(() => {});
});

// ---------- History (stored only on this device) ----------
function saveToHistory(item) {
  const list = store.get("history", []);
  list.unshift(item);
  store.set("history", list.slice(0, HISTORY_MAX));
}

function renderHistory() {
  const list = store.get("history", []);
  $("history-empty").hidden = list.length > 0;
  const ul = $("history-list");
  ul.innerHTML = "";
  for (const item of list) {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    if (current && current.id === item.id) btn.className = "active";
    const q = document.createElement("span"); q.className = "q"; q.textContent = item.question;
    const d = document.createElement("span"); d.className = "d"; d.textContent = new Date(item.date).toLocaleDateString();
    btn.append(q, d);
    btn.addEventListener("click", () => { if (!running) { showReport(item); closeHistory(); } });
    li.appendChild(btn);
    ul.appendChild(li);
  }
}

function openHistory() { $("history").classList.add("open"); $("scrim").classList.add("open"); }
function closeHistory() { $("history").classList.remove("open"); $("scrim").classList.remove("open"); }
$("history-btn").addEventListener("click", openHistory);
$("scrim").addEventListener("click", closeHistory);

// ---------- Tabs ----------
const MODES = ["research", "finance", "minis", "docs", "panel"];
function setMode(mode) {
  if (!MODES.includes(mode)) mode = "research";
  if (mode === "panel" && role !== "owner") mode = "research";
  document.body.classList.toggle("mode-finance", mode === "finance");
  document.body.classList.toggle("no-drawer", mode !== "research");  // history belongs to the researcher only
  MODES.forEach((m) => { $(`view-${m}`).hidden = m !== mode; });
  document.querySelectorAll(".tabs button").forEach((b) => {
    b.setAttribute("aria-selected", String(b.dataset.mode === mode));
  });
  store.set("mode", mode);
  closeHistory();
  document.dispatchEvent(new CustomEvent("app:mode", { detail: mode }));
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
setMode(store.get("mode", "research"));

// ---------- Startup ----------
if ("serviceWorker" in navigator && location.protocol !== "file:") {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
// Desktop version: the launcher opens the app with its private key in the address (#key=…). Use it and hide it.
const launchKey = new URLSearchParams(location.hash.slice(1)).get("key");
if (launchKey) history.replaceState(null, "", location.pathname + location.search);
if (launchKey) login(launchKey);
else if (password) tryEnter(); else showScreen("login");
