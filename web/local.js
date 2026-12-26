"use strict";
/* Desktop version (LOCAL_MODE): API keys in Settings, first-run welcome, heartbeat, no sign-out. */

(() => {
  let heartbeat = null;

  // Opened without the launcher's key (e.g. an old bookmark): explain instead of asking for a password.
  fetch("/api/config").then((r) => r.json()).then((cfg) => {
    if (!cfg.local) return;
    document.body.classList.add("is-local");
    $("login-text").textContent = "Open PersonAI Agents from its desktop or Start menu shortcut.";
    $("login-form").hidden = true;
  }).catch(() => {});

  function showStatus(el, text, kind = "") {
    el.textContent = text;
    el.className = `small ${kind === "error" ? "error" : kind === "ok" ? "status-ok" : "muted"}`;
  }

  async function loadKeys() {
    const data = await (await api("/api/local/keys")).json();
    renderHints(data.keys);
    $("data-dir").textContent = `Your data: ${data.data_dir}`;
  }

  function renderHints(keys) {
    document.querySelectorAll("#keys-form [data-hint]").forEach((el) => {
      const k = keys[el.dataset.hint];
      el.innerHTML = "";
      if (!k?.set) { el.textContent = "· not set"; return; }
      el.append(`· saved ${k.hint} `);
      const rm = document.createElement("button");
      rm.type = "button"; rm.className = "link small"; rm.textContent = "Remove";
      rm.addEventListener("click", () => saveKeys({ [el.dataset.hint]: "" }, $("keys-status")));
      el.append(rm);
    });
  }

  async function saveKeys(values, statusEl) {
    showStatus(statusEl, "Checking…");
    try {
      const res = await (await api("/api/local/keys", { method: "POST", body: JSON.stringify(values) })).json();
      renderHints(res.keys);
      showStatus(statusEl, res.message, res.checked ? "ok" : "");
      await loadMe();  // refreshes needs_key
      return true;
    } catch (e) {
      if (e.message !== "401") showStatus(statusEl, e.message, "error");
      return false;
    }
  }

  $("keys-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const values = {};
    e.target.querySelectorAll("input").forEach((i) => { if (i.value.trim()) values[i.name] = i.value.trim(); });
    if (!Object.keys(values).length) { showStatus($("keys-status"), "Paste a key first."); return; }
    if (await saveKeys(values, $("keys-status"))) e.target.reset();
  });

  $("welcome-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = $("welcome-key").value.trim();
    if (await saveKeys({ anthropic_api_key: key }, $("welcome-status"))) {
      $("welcome-key").value = "";
      setTimeout(() => $("welcome").close(), 700);
    }
  });
  $("welcome-later").addEventListener("click", () => {
    store.set("welcome_later", Date.now());
    $("welcome").close();
  });

  document.addEventListener("app:me", (e) => {
    const me = e.detail;
    document.body.classList.toggle("is-local", !!me.local);
    $("keys-section").hidden = !me.local;
    if (!me.local) return;
    loadKeys().catch(() => {});
    // The launcher stops the server a while after the last window closes; this tells it we're still here.
    if (!heartbeat) {
      const beat = () => api("/api/local/heartbeat", { method: "POST" }).catch(() => {});
      beat();
      heartbeat = setInterval(beat, 20000);
    }
    const snoozed = Date.now() - store.get("welcome_later", 0) < 12 * 3600 * 1000;
    if (me.needs_key && !snoozed && !$("welcome").open) $("welcome").showModal();
  });
})();

/* ---------- Free local models (Ollama) ---------- */
(() => {
  let polling = null;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function refresh() {
    let st;
    try { st = await (await api("/api/local/ollama")).json(); } catch { return null; }
    const state = $("ollama-state");
    if (!st.running) {
      state.innerHTML = "Ollama isn't running. Put the <b>OLLAMA</b> folder next to <code>PersonAI Agents.exe</code> and reopen the app, or install it from <a href=\"https://ollama.com/download\" target=\"_blank\" rel=\"noopener noreferrer\">ollama.com</a>.";
    } else {
      state.innerHTML = st.bundled_dir
        ? `✅ Ollama is running (from <code>${esc(st.bundled_dir)}</code>).`
        : "✅ Ollama is running.";
    }
    $("ollama-models").innerHTML = st.models.map((m) => `<li>ollama/${esc(m)}</li>`).join("")
      || (st.running ? '<li class="muted">No models yet: download one below.</li>' : "");
    const have = new Set(st.models);
    $("ollama-recommended").innerHTML = st.running ? st.recommended.filter((r) => !have.has(r.name)).map((r) =>
      `<button type="button" class="ghost" data-pull="${esc(r.name)}" ${st.pull.busy ? "disabled" : ""}>
        <span>⬇️ Download ${esc(r.label)} · ${esc(r.size)}</span><small>${esc(r.note)}</small></button>`).join("") : "";
    $("ollama-recommended").querySelectorAll("[data-pull]").forEach((b) => b.addEventListener("click", () => pull(b.dataset.pull)));

    const p = st.pull;
    const box = $("ollama-progress");
    box.hidden = p.status === "idle";
    box.querySelector(".bar span").style.width = `${p.percent || 0}%`;
    box.querySelector("p").textContent =
      p.status === "error" ? `Download failed: ${p.error}`
      : p.status === "done" ? `${p.model} is ready. Pick it in any agent's model list.`
      : `Downloading ${p.model}: ${p.percent || 0}% (${p.status})`;
    if (p.busy && !polling) polling = setInterval(refresh, 1500);
    if (!p.busy && polling) { clearInterval(polling); polling = null; loadMe().catch(() => {}); }
    return st;
  }

  async function pull(model) {
    try {
      await api("/api/local/ollama/pull", { method: "POST", body: JSON.stringify({ model }) });
      await refresh();
    } catch (e) { if (e.message !== "401") toast(e.message); }
  }

  document.addEventListener("app:me", async (e) => {
    const me = e.detail;
    $("ollama-section").hidden = !me.local;
    if (!me.local) return;
    const st = await refresh();
    $("welcome-ollama").hidden = !st?.running;
  });
  $("settings-btn").addEventListener("click", () => { if (!$("ollama-section").hidden) refresh(); });
  $("welcome-ollama").addEventListener("click", () => {
    store.set("welcome_later", Date.now());
    $("welcome").close();
    $("settings").showModal();
    $("ollama-section").scrollIntoView({ block: "start" });
  });
})();
