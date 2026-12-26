"use strict";
/* Minis section: 3D miniature finder. Uses $, store, api, readSSE, modelOptions and loadMe from app.js. */

(() => {
  const SITE_ICON = { printables: "🟠", myminifactory: "🔵", thingiverse: "🔷", cults3d: "🟣", makerworld: "🟢", thangs: "⚪" };
  let sites = [];
  let selected = store.get("minis_sites", null);
  let saved = store.get("minis_saved", []);
  let busy = false;
  let lastQueries = [];

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");
  // Pictures come through the app's own image proxy (/api/img?…), or straight from the site in older saved items.
  const safeImg = (u) => (/^\/api\/img\?/.test(u || "") || /^https?:\/\//i.test(u || "") ? u : "");
  const siteName = (key) => sites.find((s) => s.key === key)?.name || key;

  // ---------- Sites ----------
  async function loadSites() {
    try {
      sites = await (await api("/api/minis/sites")).json();
    } catch { return; }
    if (!selected) selected = sites.filter((s) => s.default).map((s) => s.key);
    selected = selected.filter((k) => sites.some((s) => s.key === k));
    if (!selected.length) selected = [sites[0].key];
    renderSites();
    renderSaved();
    const prev = store.get("minis_last", null);
    if (prev?.rec && !$("mini-run").hidden && !busy) showRecommendation(prev.rec, prev.meta);  // with site names
  }

  function renderSites() {
    $("mini-sites").innerHTML = sites.map((s) => `
      <button type="button" data-key="${s.key}" aria-pressed="${selected.includes(s.key)}"
        title="${s.mode === "api" ? "API search: brings images, likes and downloads" : "Site-restricted web search: less data"}">
        ${SITE_ICON[s.key] || "•"} ${esc(s.name)}<span class="mode">${s.mode === "api" ? "API" : "web"}</span>
      </button>`).join("");
  }

  $("mini-sites").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const key = b.dataset.key;
    selected = selected.includes(key) ? selected.filter((k) => k !== key) : [...selected, key];
    if (!selected.length) selected = [key];  // at least one site
    store.set("minis_sites", selected);
    renderSites();
  });

  // ---------- Preferences ----------
  const PREF_FIELDS = ["mini-system", "mini-scale", "mini-printer", "mini-price"];
  const savedPrefs = store.get("minis_prefs", {});
  PREF_FIELDS.forEach((id) => {
    if (savedPrefs[id] !== undefined) $(id).value = savedPrefs[id];
    $(id).addEventListener("change", savePrefs);
  });
  $("mini-presup").checked = !!savedPrefs.presup;
  $("mini-presup").addEventListener("change", savePrefs);
  function savePrefs() {
    const p = Object.fromEntries(PREF_FIELDS.map((id) => [id, $(id).value]));
    p.presup = $("mini-presup").checked;
    store.set("minis_prefs", p);
  }
  function prefs() {
    return {
      game: $("mini-system").value || null,
      scale: $("mini-scale").value || null,
      printer: $("mini-printer").value,
      budget: $("mini-price").value,
      presupported: $("mini-presup").checked ? "yes, preferred" : null,
    };
  }

  // ---------- Cards ----------
  function priceLabel(m) {
    if (m.free === true) return "Free";
    if (m.price != null) return `${m.currency || "USD"} ${m.price}`;
    return null;
  }

  function card(item, { best = false } = {}) {
    const m = item.item;
    const isSaved = saved.some((s) => s.url === m.url);
    const stats = [
      m.author && `by ${esc(m.author)}`,
      m.likes != null && `❤️ ${m.likes.toLocaleString("en-US")}`,
      m.downloads != null && `⬇️ ${m.downloads.toLocaleString("en-US")}`,
      m.source === "web" && "limited data",
    ].filter(Boolean).join("<span aria-hidden='true'> </span>");
    const price = priceLabel(m);
    const score = item.score;
    return `
      <article class="mini-card ${best ? "mini-best" : ""}">
        <div class="img">
          ${safeImg(m.image) ? `<img src="${esc(safeImg(m.image))}" alt="" loading="lazy" referrerpolicy="no-referrer"
            onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'ph',textContent:'🎲'}))">`
            : `<span class="ph">🎲</span>`}
          <div class="badges">
            <span class="badge">${SITE_ICON[m.site] || ""} ${esc(siteName(m.site))}</span>
            ${price ? `<span class="badge">${esc(price)}</span>` : ""}
            ${score ? `<span class="badge score">${score}/10</span>` : ""}
          </div>
        </div>
        <div class="body">
          ${best ? `<span class="crown">🏆 Best pick</span>` : ""}
          <h4><a href="${esc(safeUrl(m.url))}" target="_blank" rel="noopener noreferrer">${esc(m.title)}</a></h4>
          ${stats ? `<div class="stats">${stats}</div>` : ""}
          ${item.why ? `<p class="why">${esc(item.why)}</p>` : ""}
          ${item.ideal_if ? `<p class="ideal">Best if: ${esc(item.ideal_if)}</p>` : ""}
          <div class="card-actions">
            <a class="primary" href="${esc(safeUrl(m.url))}" target="_blank" rel="noopener noreferrer">View on ${esc(siteName(m.site))}</a>
            <button class="ghost save-btn" type="button" data-url="${esc(m.url)}" aria-pressed="${isSaved}">${isSaved ? "★ Saved" : "☆ Save"}</button>
          </div>
        </div>
      </article>`;
  }

  const modelsByUrl = new Map();

  function showRecommendation(rec, meta) {
    modelsByUrl.clear();
    const all = [rec.best, ...(rec.ranking || [])].filter(Boolean);
    all.forEach((i) => modelsByUrl.set(i.item.url, i.item));
    $("mini-summary").textContent = rec.summary || "";
    $("mini-summary").hidden = !rec.summary;
    $("mini-best").innerHTML = rec.best ? card(rec.best, { best: true }) : "";
    $("mini-ranking").innerHTML = (rec.ranking || []).map((i) => card(i)).join("");
    $("mini-alt-title").hidden = !(rec.ranking || []).length;
    $("mini-alt-title").textContent = rec.best ? "Other options" : "Most popular results";
    $("mini-tips").hidden = !(rec.tips || []).length;
    $("mini-tips").innerHTML = `<h3>🖨️ Printing tips</h3><ul>${(rec.tips || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`;
    $("mini-more").innerHTML = (rec.more_searches || []).length
      ? `<span class="small muted">Also try:</span> ` + rec.more_searches.map((q) => `<button type="button">${esc(q)}</button>`).join("")
      : "";
    if (meta) {
      const cost = meta.cost_usd != null ? ` · US$ ${meta.cost_usd.toFixed(4)}` : "";
      $("mini-meta").textContent = `${(meta.model || "").replace("claude-", "")} · ${meta.searches === 1 ? "1 search" : `${meta.searches ?? "?"} searches`} · ` +
        `${(meta.input_tokens || 0).toLocaleString()} + ${(meta.output_tokens || 0).toLocaleString()} tokens${cost}`;
    }
  }

  // ---------- Search ----------
  function addStep(text, cls = "") {
    const li = document.createElement("li");
    li.textContent = text;
    if (cls) li.className = cls;
    $("mini-steps").appendChild(li);
  }

  async function search(question) {
    if (busy) return;
    busy = true;
    $("mini-btn").disabled = true;
    $("mini-composer").hidden = true;
    $("mini-run").hidden = false;
    $("mini-run-q").textContent = question;
    $("mini-steps").innerHTML = "";
    $("mini-steps-box").hidden = false;
    $("mini-steps-box").open = true;
    $("mini-steps-title").textContent = "Searching…";
    $("mini-steps-title").classList.add("pulse");
    ["mini-best", "mini-ranking", "mini-more", "mini-meta", "mini-error"].forEach((id) => { $(id).innerHTML = ""; });
    $("mini-watch").hidden = true;
    $("mini-summary").hidden = true; $("mini-tips").hidden = true; $("mini-alt-title").hidden = true;
    window.scrollTo({ top: 0, behavior: "smooth" });
    let got = false;
    try {
      const res = await api("/api/minis/search", {
        method: "POST",
        body: JSON.stringify({ question, sites: selected, prefs: prefs(), model: $("mini-model").value,
          memory: memory.payload(), allow_web: store.get("collab_minis", false), ...requestOptions() }),
      });
      lastQueries = [];
      await readSSE(res, (ev) => {
        if (commonEvent(ev, addStep)) return;
        if (ev.type === "thinking") addStep(ev.text.slice(0, 220), "thinking");
        else if (ev.type === "tool_call" && ev.name === "search") {
          lastQueries.push(ev.input.query);
          addStep(`🔎 Searching “${ev.input.query}” on ${selected.map(siteName).join(", ")}`);
        }
        else if (ev.type === "tool_call" && ev.name === "recommend") addStep("⚖️ Comparing and picking the best");
        else if (ev.type === "results") {
          addStep(`   ${ev.count} new models${ev.errors?.length ? ` · no response: ${ev.errors.join(", ")}` : ""}`, ev.count ? "" : "err");
        } else if (ev.type === "tool_result" && ev.error) addStep(`⚠️ ${ev.preview.slice(0, 140)}`, "err");
        else if (ev.type === "error") $("mini-error").textContent = `Something went wrong: ${ev.message}`;
        else if (ev.type === "report") {
          got = true;
          const rec = ev.recommendation || { summary: "No models found for that search. Try other words or add more sites.", ranking: [] };
          showRecommendation(rec, ev);
          document.dispatchEvent(new CustomEvent("app:answer", { detail: rec.summary || "" }));
          $("mini-watch").hidden = !lastQueries.length;
          $("mini-watch").dataset.query = lastQueries[0] || "";
          $("mini-watch").dataset.title = question;
          store.set("minis_last", { question, rec, meta: { model: ev.model, searches: ev.searches, input_tokens: ev.input_tokens, output_tokens: ev.output_tokens, cost_usd: ev.cost_usd } });
          $("mini-steps-box").open = false;
          $("mini-steps-title").textContent = `Process: ${ev.searches === 1 ? "1 search" : `${ev.searches ?? 0} searches`}`;
        }
      });
    } catch (e) {
      if (e.message !== "401") $("mini-error").textContent = e.message === "Failed to fetch" ? "Can't reach the server." : e.message;
    } finally {
      busy = false;
      $("mini-btn").disabled = false;
      $("mini-steps-title").classList.remove("pulse");
      if (!got) $("mini-steps-title").textContent = "No result";
      loadMe().catch(() => {});
    }
  }

  $("mini-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("mini-q").value.trim();
    if (q.length >= 2) search(q);
  });
  $("mini-q").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("mini-form").requestSubmit();
  });
  $("mini-more").addEventListener("click", (e) => {
    if (e.target.tagName === "BUTTON") search(e.target.textContent);
  });
  $("mini-new").addEventListener("click", () => {
    $("mini-run").hidden = true;
    $("mini-composer").hidden = false;
    $("mini-q").focus();
  });

  // ---------- My list ----------
  function renderSaved() {
    $("mini-saved-box").hidden = saved.length === 0;
    $("mini-saved").innerHTML = saved.map((m, i) => `
      <li>
        ${safeImg(m.image) ? `<img src="${esc(safeImg(m.image))}" alt="" loading="lazy" referrerpolicy="no-referrer"
          onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'ph',textContent:'🎲'}))">` : `<span class="ph">🎲</span>`}
        <a href="${esc(safeUrl(m.url))}" target="_blank" rel="noopener noreferrer" title="${esc(m.title)}">${esc(m.title)}</a>
        <span class="small muted">${esc(siteName(m.site))}</span>
        <button class="ghost small-btn" data-i="${i}" aria-label="Remove from list">✕</button>
      </li>`).join("");
  }

  document.addEventListener("click", (e) => {
    const b = e.target.closest(".save-btn");
    if (!b) return;
    const url = b.dataset.url;
    const idx = saved.findIndex((s) => s.url === url);
    if (idx >= 0) saved.splice(idx, 1);
    else {
      const m = modelsByUrl.get(url);
      if (m) saved.unshift({ title: m.title, url: m.url, image: m.image, site: m.site });
    }
    store.set("minis_saved", saved);
    document.querySelectorAll(`.save-btn[data-url="${CSS.escape(url)}"]`).forEach((x) => {
      const on = idx < 0;
      x.setAttribute("aria-pressed", String(on));
      x.textContent = on ? "★ Saved" : "☆ Save";
    });
    renderSaved();
  });
  $("mini-saved").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-i]");
    if (!b) return;
    saved.splice(Number(b.dataset.i), 1);
    store.set("minis_saved", saved);
    renderSaved();
  });
  $("mini-copy").addEventListener("click", async () => {
    const text = saved.map((m) => `- ${m.title} (${siteName(m.site)}): ${m.url}`).join("\n");
    try { await navigator.clipboard.writeText(text); $("mini-copy").textContent = "Copied!"; }
    catch { $("mini-copy").textContent = "Couldn't copy"; }
    setTimeout(() => ($("mini-copy").textContent = "Copy list"), 1500);
  });

  // ---------- Integration ----------
  document.addEventListener("app:me", (e) => {
    $("mini-model").innerHTML = modelOptions(store.get("minis_model", e.detail.default_model));
    if (!sites.length) loadSites();
  });
  $("mini-model").addEventListener("change", () => store.set("minis_model", $("mini-model").value));

  const last = store.get("minis_last", null);
  if (last?.rec) {
    $("mini-composer").hidden = true;
    $("mini-run").hidden = false;
    $("mini-run-q").textContent = last.question;
    $("mini-steps-box").hidden = true;
    showRecommendation(last.rec, last.meta);
    $("mini-new").addEventListener("click", () => { $("mini-steps-box").hidden = false; }, { once: true });
  }
  // Used by the preset buttons (presets.js)
  window.minisAgent = {
    search,
    setPrefs(p) {
      if (p.game !== undefined) $("mini-system").value = p.game;
      if (p.scale !== undefined) $("mini-scale").value = p.scale;
      if (p.printer !== undefined) $("mini-printer").value = p.printer;
      if (p.budget !== undefined) $("mini-price").value = p.budget;
      if (p.presupported !== undefined) $("mini-presup").checked = p.presupported;
      savePrefs();
    },
  };

  if (appInfo.models.length) {
    $("mini-model").innerHTML = modelOptions(store.get("minis_model", appInfo.default_model));
    loadSites();
  }
  renderSaved();
})();

// Watch the search (scheduled task, no tokens)
document.getElementById("mini-watch").addEventListener("click", async (e) => {
  const b = e.currentTarget;
  try {
    await api("/api/tasks", { method: "POST", body: JSON.stringify({
      kind: "minis_watch", title: b.dataset.title.slice(0, 120), every_hours: 24, query: b.dataset.query,
      sites: store.get("minis_sites", []) }) });
    toast("👀 Done: I'll notify you in 🔔 when new models appear");
    b.hidden = true;
  } catch (err) { if (err.message !== "401") toast(err.message); }
});
