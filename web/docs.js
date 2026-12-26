"use strict";
/* Documents section (RAG): upload files, choose which to query and ask with citations. */

(() => {
  let docs = [];
  let chat = store.get("docs_chat", []);
  let excluded = new Set(store.get("docs_excluded", []));
  let asking = false;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function load() {
    try {
      const data = await (await api("/api/docs")).json();
      docs = data.docs;
      $("docs-mode").textContent = `Search: ${data.mode}`;
      renderDocs();
    } catch (e) { if (e.message !== "401") $("docs-status").textContent = e.message; }
  }

  function renderDocs() {
    $("docs-empty").hidden = docs.length > 0;
    $("docs-list").innerHTML = docs.map((d) => `
      <li>
        <label class="check"><input type="checkbox" data-id="${d.id}" ${excluded.has(d.id) ? "" : "checked"}>
          <span class="name" title="${esc(d.name)}">📄 ${esc(d.name)}</span></label>
        <span class="small muted">${d.pages} pages · ${d.chunks} chunks</span>
        <button class="ghost small-btn" data-del="${d.id}" aria-label="Delete ${esc(d.name)}">✕</button>
      </li>`).join("");
  }

  $("docs-list").addEventListener("change", (e) => {
    const id = e.target.dataset.id;
    if (!id) return;
    if (e.target.checked) excluded.delete(id); else excluded.add(id);
    store.set("docs_excluded", [...excluded]);
  });
  $("docs-list").addEventListener("click", async (e) => {
    const id = e.target.dataset.del;
    if (!id || !confirm("Delete this document?")) return;
    await api(`/api/docs/${id}`, { method: "DELETE" }).catch(() => {});
    load();
  });

  async function upload(file) {
    $("docs-status").textContent = `Processing ${file.name}… (extracting and indexing the text)`;
    const fd = new FormData();
    fd.append("file", file);
    try {
      const doc = await (await api("/api/docs", { method: "POST", body: fd })).json();
      $("docs-status").textContent = `Done: ${doc.name} (${doc.pages} pages, ${doc.chunks} chunks).`;
      load();
    } catch (e) { if (e.message !== "401") $("docs-status").textContent = e.message; }
  }
  $("docs-file").addEventListener("change", () => {
    const f = $("docs-file").files[0];
    $("docs-file").value = "";
    if (f) upload(f);
  });
  $("docs-sample").addEventListener("click", async () => {
    $("docs-status").textContent = "Loading the sample PDF…";
    try {
      await api("/api/docs/sample", { method: "POST" });
      $("docs-status").textContent = "Done: “The Crypt of the Forgotten King”, a fictional 4-page RPG guide.";
      load();
    } catch (e) { if (e.message !== "401") $("docs-status").textContent = e.message; }
  });

  // ---------- Questions ----------
  function linkCitations(html, sources) {
    const byN = Object.fromEntries((sources || []).map((s) => [s.n, s]));
    return html.replace(/\[(\d+)\]/g, (m, n) => byN[n]
      ? `<button type="button" class="cite" data-n="${n}" title="${esc(byN[n].doc)}, p. ${byN[n].page}">${n}</button>`
      : m);
  }

  function turnEl(turn, live) {
    const el = document.createElement("div");
    el.className = "turn";
    el.innerHTML = `
      <p class="q"></p>
      <details class="steps" ${live ? "open" : ""}><summary><span class="steps-title ${live ? "pulse" : ""}">${live ? "Searching your documents…" : `Process: ${turn.searches ?? 0} searches`}</span></summary><ul></ul></details>
      <div class="answer"></div>
      <div class="sources"></div>
      <div class="meta"></div>`;
    el.querySelector(".q").textContent = turn.question;
    if (!live) fill(el, turn);
    return el;
  }

  function fill(el, turn) {
    const answer = el.querySelector(".answer");
    renderMarkdownInto(answer, turn.answer);
    answer.innerHTML = linkCitations(answer.innerHTML, turn.sources);
    el.querySelector(".sources").innerHTML = (turn.sources || []).map((s) => `
      <details class="source" data-n="${s.n}">
        <summary><span class="cite static">${s.n}</span> ${esc(s.doc)} · p. ${s.page}</summary>
        <p>${esc(s.text)}</p>
      </details>`).join("");
    const cost = turn.cost_usd != null ? ` · US$ ${turn.cost_usd.toFixed(4)}` : "";
    el.querySelector(".meta").innerHTML = `${esc((turn.model || "").replace("claude-", ""))} · ${(turn.input_tokens || 0).toLocaleString()} + ${(turn.output_tokens || 0).toLocaleString()} tokens${cost}
      <button class="link small speak-inline" type="button">🔊 Listen</button>`;
    el.querySelector(".speak-inline").addEventListener("click", () => voice.speak(turn.answer));
  }

  $("docs-thread").addEventListener("click", (e) => {
    const b = e.target.closest(".cite[data-n]");
    if (!b) return;
    const src = b.closest(".turn").querySelector(`.source[data-n="${b.dataset.n}"]`);
    if (src) { src.open = true; src.scrollIntoView({ behavior: "smooth", block: "center" }); src.classList.add("flash"); setTimeout(() => src.classList.remove("flash"), 1200); }
  });

  function renderThread() {
    $("docs-thread").innerHTML = "";
    chat.forEach((t) => $("docs-thread").appendChild(turnEl(t, false)));
  }

  async function ask(question) {
    if (asking) return;
    if (!docs.length) { $("docs-status").textContent = "Upload a document or use the sample PDF first."; return; }
    asking = true;
    $("docs-ask").disabled = true;
    const turn = { question };
    const el = turnEl(turn, true);
    $("docs-thread").appendChild(el);
    el.scrollIntoView({ behavior: "smooth", block: "start" });
    const steps = el.querySelector("ul");
    const title = el.querySelector(".steps-title");
    const addStep = (t, cls = "") => { const li = document.createElement("li"); li.textContent = t; if (cls) li.className = cls; steps.appendChild(li); };
    try {
      const doc_ids = docs.filter((d) => !excluded.has(d.id)).map((d) => d.id);
      const res = await api("/api/docs/ask", { method: "POST", body: JSON.stringify({
        question, model: $("docs-model").value, memory: memory.payload(), doc_ids, ...requestOptions() }) });
      await readSSE(res, (ev) => {
        if (commonEvent(ev, addStep)) return;
        if (ev.type === "tool_call" && ev.name === "search_documents") addStep(`🔎 Searching: “${ev.input.query}”`);
        else if (ev.type === "results") addStep(`   ${ev.count} passages found`);
        else if (ev.type === "tool_result" && ev.error) addStep(`⚠️ ${ev.preview.slice(0, 140)}`, "err");
        else if (ev.type === "error") addStep(`Something went wrong: ${ev.message}`, "err");
        else if (ev.type === "report") {
          Object.assign(turn, { answer: ev.report, sources: ev.sources, searches: ev.searches, model: ev.model,
            input_tokens: ev.input_tokens, output_tokens: ev.output_tokens, cost_usd: ev.cost_usd });
          chat = [...chat, turn].slice(-20);
          store.set("docs_chat", chat);
          fill(el, turn);
          el.querySelector("details").open = false;
          title.textContent = `Process: ${ev.searches} search${ev.searches === 1 ? "" : "es"}`;
          document.dispatchEvent(new CustomEvent("app:answer", { detail: ev.report }));
        }
      });
    } catch (e) {
      if (e.message !== "401") addStep(e.message, "err");
    } finally {
      asking = false;
      $("docs-ask").disabled = false;
      title.classList.remove("pulse");
      if (!turn.answer) title.textContent = "No answer";
      loadMe().catch(() => {});
    }
  }

  $("docs-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("docs-question").value.trim();
    if (q.length < 2) return;
    $("docs-question").value = "";
    ask(q);
  });
  $("docs-model").addEventListener("change", () => store.set("docs_model", $("docs-model").value));

  // Used by the preset buttons (presets.js): loads the sample PDF first if there are no documents
  window.docsAgent = {
    async ask(question) {
      if (!docs.length) await load();
      if (!docs.length) {
        $("docs-status").textContent = "No documents yet: loading the sample PDF…";
        await api("/api/docs/sample", { method: "POST" }).catch(() => {});
        await load();
      }
      return ask(question);
    },
  };

  document.addEventListener("app:me", (e) => {
    $("docs-model").innerHTML = modelOptions(store.get("docs_model", e.detail.default_model));
    $("docs-mode").textContent = `Search: ${e.detail.rag_mode}`;
  });
  document.addEventListener("app:mode", (e) => { if (e.detail === "docs") load(); });
  if (appInfo.models.length) $("docs-model").innerHTML = modelOptions(store.get("docs_model", appInfo.default_model));
  renderThread();
})();
