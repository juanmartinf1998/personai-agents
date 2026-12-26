"use strict";
/* Settings (memory, collaboration, voice, tasks), notifications inbox and scheduling buttons. */

(() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const isOwner = () => role === "owner";

  // ---------- Settings ----------
  function renderMemory() {
    const list = memory.list();
    $("mem-list").innerHTML = list.map((m, i) => `<li><span>${esc(m)}</span><button class="link small" data-i="${i}" aria-label="Forget">Forget</button></li>`).join("")
      || `<li class="muted small">Nothing remembered yet. Tell an agent something like “I print with resin”.</li>`;
    $("mem-on").checked = memory.enabled();
  }
  $("mem-list").addEventListener("click", (e) => { if (e.target.dataset.i) memory.remove(Number(e.target.dataset.i)); });
  $("mem-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const v = $("mem-input").value.trim();
    if (v) { memory.add(v.slice(0, 160)); $("mem-input").value = ""; }
  });
  $("mem-on").addEventListener("change", () => store.set("memory_on", $("mem-on").checked));
  document.addEventListener("app:memory", renderMemory);

  [["collab-fin", "collab_fin", true], ["collab-minis", "collab_minis", false], ["voice-auto", "voice_auto", false]].forEach(([id, key, def]) => {
    $(id).checked = store.get(key, def);
    $(id).addEventListener("change", () => store.set(key, $(id).checked));
  });
  $("voice-support").textContent = [
    voice.canListen ? "🎙️ Dictation available: tap the mic in any text box." : "🎙️ This browser can't do dictation (try Chrome or Safari).",
    voice.canSpeak ? "" : "🔊 This browser can't read aloud.",
  ].filter(Boolean).join(" ");

  // ---------- Scheduled tasks ----------
  const EVERY = { 6: "every 6 h", 24: "daily", 168: "weekly" };
  async function loadTasks() {
    if (!isOwner()) return;
    try {
      const tasks = await (await api("/api/tasks")).json();
      $("tasks-empty").hidden = tasks.length > 0;
      $("tasks-list").innerHTML = tasks.map((t) => `
        <li>
          <div class="task-main">
            <strong>${t.kind === "minis_watch" ? "👀" : "📰"} ${esc(t.title)}</strong>
            <span class="small muted">${EVERY[t.every_hours] || `every ${t.every_hours} h`} · ${t.last_run ? `last: ${new Date(t.last_run * 1000).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })} (${esc(t.last_status || "")})` : "hasn't run yet"}</span>
          </div>
          <label class="switch" title="Enabled"><input type="checkbox" data-toggle="${t.id}" ${t.enabled ? "checked" : ""}><span></span></label>
          <button class="link small" data-run="${t.id}">Run now</button>
          <button class="link small" data-del="${t.id}">Delete</button>
        </li>`).join("");
    } catch { /* no permission or no network */ }
  }
  $("tasks-list").addEventListener("click", async (e) => {
    const { run, del } = e.target.dataset;
    if (run) {
      e.target.textContent = "Running…";
      try { const r = await (await api(`/api/tasks/${run}/run`, { method: "POST" })).json(); toast(`Task: ${r.status}`); } catch (err) { toast(err.message); }
      loadTasks(); loadMe().catch(() => {});
    }
    if (del && confirm("Delete this task?")) { await api(`/api/tasks/${del}`, { method: "DELETE" }).catch(() => {}); loadTasks(); }
  });
  $("tasks-list").addEventListener("change", async (e) => {
    const id = e.target.dataset.toggle;
    if (id) await api(`/api/tasks/${id}?enabled=${e.target.checked}`, { method: "PATCH" }).catch(() => {});
  });
  $("task-kind").addEventListener("change", () => {
    $("task-text").placeholder = $("task-kind").value === "minis_watch"
      ? "Search terms, e.g. owlbear presupported" : "Topic, e.g. news about resin 3D printers";
    $("task-every").value = $("task-kind").value === "minis_watch" ? "24" : "168";
  });
  async function createTask(body, okMsg) {
    try {
      await api("/api/tasks", { method: "POST", body: JSON.stringify(body) });
      toast(okMsg);
      loadTasks();
      return true;
    } catch (err) { if (err.message !== "401") toast(err.message); return false; }
  }
  $("task-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const kind = $("task-kind").value;
    const text = $("task-text").value.trim();
    const every = Number($("task-every").value);
    const body = kind === "minis_watch"
      ? { kind, title: text, every_hours: every, query: text, sites: store.get("minis_sites", []) }
      : { kind, title: text, every_hours: every, question: text };
    if (await createTask(body, "⏰ Task created. The first run has started.")) $("task-text").value = "";
  });

  // From Research: repeat the report weekly
  $("schedule-btn").addEventListener("click", () => {
    const q = $("run-question").textContent.trim();
    if (q) createTask({ kind: "research_digest", title: q.slice(0, 120), every_hours: 168, question: q },
      "🔁 Done: every week you'll get this report refreshed in 🔔");
  });
  $("speak-btn").addEventListener("click", () => voice.speak($("report").innerText));

  // ---------- Inbox ----------
  async function loadInbox() {
    try {
      const data = await (await api("/api/inbox")).json();
      $("inbox-empty").hidden = data.items.length > 0;
      $("inbox-list").innerHTML = data.items.map((n) => `
        <article class="note ${n.read ? "" : "unread"}">
          <header><strong>${esc(n.title)}</strong><span class="small muted">${new Date(n.ts * 1000).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</span></header>
          <div class="note-body" data-md="${esc(n.body)}"></div>
          ${n.items.length ? `<ul class="saved-list">${n.items.map((m) => `<li>${m.image ? `<img src="${esc(m.image)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : '<span class="ph">🎲</span>'}
            <a href="${esc(/^https?:/.test(m.url) ? m.url : "#")}" target="_blank" rel="noopener noreferrer">${esc(m.title)}</a></li>`).join("")}</ul>` : ""}
        </article>`).join("");
      $("inbox-list").querySelectorAll(".note-body").forEach((el) => renderMarkdownInto(el, el.dataset.md));
      if (data.unread) {
        await api("/api/inbox/read", { method: "POST" });
        $("inbox-badge").hidden = true;
      }
    } catch (err) { if (err.message !== "401") toast(err.message); }
  }

  // ---------- Sheets (dialog) ----------
  function openSheet(id) {
    const d = $(id);
    if (typeof d.showModal === "function") d.showModal(); else d.setAttribute("open", "");
  }
  $("settings-btn").addEventListener("click", () => {
    renderMemory();
    loadTasks();
    $("settings-user").textContent = role === "demo" ? "🧪 Demo user" : "Signed in as the owner";
    openSheet("settings");
  });
  $("inbox-btn").addEventListener("click", () => { openSheet("inbox"); loadInbox(); });
  ["settings", "inbox"].forEach((id) => $(id).addEventListener("click", (e) => { if (e.target === $(id)) $(id).close(); }));

  // Notification toasts while the app is open
  let lastUnread = 0;
  document.addEventListener("app:me", (e) => {
    const unread = e.detail.unread || 0;
    if (unread > lastUnread && lastUnread !== 0) toast("🔔 You have new notifications");
    lastUnread = unread;
  });
  setInterval(() => { if (isOwner() && !document.hidden && password) loadMe().catch(() => {}); }, 5 * 60 * 1000);
})();

// Modules load after app.js: announce the open tab again so they load their data.
document.dispatchEvent(new CustomEvent("app:mode", { detail: store.get("mode", "research") }));

// ---------- Answers: language and prompt enhancer (Settings) ----------
$("reply-language").value = store.get("reply_language", "auto");
$("reply-language").addEventListener("change", () => store.set("reply_language", $("reply-language").value));
$("improve-prompts").checked = store.get("improve_prompts", true);
$("improve-prompts").addEventListener("change", () => store.set("improve_prompts", $("improve-prompts").checked));
