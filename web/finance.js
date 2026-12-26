"use strict";
/* Finance section. Uses helpers from app.js: $, store, api, readSSE, renderMarkdownInto, modelOptions. */

(() => {
  const PAGE = matchMedia("(max-width: 560px)").matches ? 30 : 100;
  const CHAT_MAX = 20;

  let tx = store.get("fin_tx", []);
  let meta = store.get("fin_meta", { source: "", warnings: [] });
  let chat = store.get("fin_chat", []);
  let categories = store.get("fin_categories", []);
  let shown = PAGE;
  let asking = false;
  const charts = {};

  // ---------- Formats ----------
  // Currency: detected when a file is imported (the server reads codes, symbols and local merchants),
  // and changeable from the selector next to the period. Amounts are shown the way that country writes them.
  const CURRENCY_LOCALE = { ARS: "es-AR", USD: "en-US", EUR: "es-ES", BRL: "pt-BR", MXN: "es-MX", CLP: "es-CL",
    COP: "es-CO", UYU: "es-UY", PEN: "es-PE", GBP: "en-GB" };
  let money0, money2, num, compactFmt;
  const currency = () => (CURRENCY_LOCALE[meta.currency] ? meta.currency : "USD");
  function setFormats() {
    const loc = CURRENCY_LOCALE[currency()];
    money0 = new Intl.NumberFormat(loc, { style: "currency", currency: currency(), maximumFractionDigits: 0 });
    money2 = new Intl.NumberFormat(loc, { style: "currency", currency: currency() });
    num = new Intl.NumberFormat(loc, { maximumFractionDigits: 2 });
    compactFmt = new Intl.NumberFormat(loc, { notation: "compact", maximumFractionDigits: 1,
      compactDisplay: loc.startsWith("en") ? "short" : "long" });
  }
  setFormats();
  const monthLabel = (ym) => {
    const [y, m] = ym.split("-").map(Number);
    const s = new Date(y, m - 1, 1).toLocaleDateString("en-US", { month: "long", year: "numeric" });
    return s.charAt(0).toUpperCase() + s.slice(1);
  };
  const shortMonth = (ym) => {
    const [y, m] = ym.split("-").map(Number);
    return new Date(y, m - 1, 1).toLocaleDateString("en-US", { month: "short" }) + ` ’${String(y).slice(2)}`;
  };
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  // ---------- Saving ----------
  function saveTx() {
    store.set("fin_tx", tx);
    store.set("fin_meta", meta);
    store.set("fin_categories", categories);
  }
  function setData(list, source, warnings = [], cats = null, cur = null) {
    tx = list.map((t, i) => ({ ...t, id: i }));
    meta = { source, warnings, currency: cur || meta.currency || "USD" };
    setFormats();
    if (cats) categories = cats;
    if (!categories.length) categories = [...new Set(tx.map((t) => t.category))];
    shown = PAGE;
    saveTx();
    render();
  }

  // ---------- Filters ----------
  const period = () => $("fin-period").value || "all";
  const inPeriod = (t) => period() === "all" || t.date.startsWith(period());
  const months = () => [...new Set(tx.map((t) => t.date.slice(0, 7)))].sort();

  // ---------- Render ----------
  function render() {
    const has = tx.length > 0;
    $("fin-empty").hidden = has;
    $("fin-data").hidden = !has;
    if (!has) return;

    const current = period();
    const ms = months();
    $("fin-period").innerHTML = `<option value="all">All (${ms.length} months)</option>` +
      ms.slice().reverse().map((m) => `<option value="${m}">${monthLabel(m)}</option>`).join("");
    $("fin-period").value = ms.includes(current) ? current : "all";
    $("fin-source").textContent = meta.source || "";
    $("fin-currency").value = currency();
    $("fin-warnings").hidden = !meta.warnings?.length;
    $("fin-warnings").textContent = (meta.warnings || []).join(" ");
    $("fin-invert").hidden = !(meta.warnings || []).some((w) => w.includes("Invertir"));

    const cats = [...new Set([...categories, ...tx.map((t) => t.category)])];
    const sel = $("fin-cat-filter").value;
    $("fin-cat-filter").innerHTML = `<option value="">All categories</option>` +
      cats.map((c) => `<option>${escapeHtml(c)}</option>`).join("");
    $("fin-cat-filter").value = cats.includes(sel) ? sel : "";

    renderSummary();
    renderTable();
    renderThread();
    renderWeek();
  }

  // ---------- Your week (automatic summary, no AI or tokens) ----------
  function renderWeek() {
    const box = $("fin-week");
    const last = tx.reduce((m, t) => (t.date > m ? t.date : m), "");
    if (!last) { box.hidden = true; return; }
    const end = new Date(`${last}T12:00:00`);
    const iso = (d) => d.toISOString().slice(0, 10);
    const shift = (days) => { const d = new Date(end); d.setDate(d.getDate() - days); return iso(d); };
    const weekKey = shift(0);
    if (store.get("fin_week_dismissed", "") === weekKey) { box.hidden = true; return; }
    const sumBy = (from, to) => {
      const out = {};
      tx.forEach((t) => { if (t.amount < 0 && t.date > from && t.date <= to) out[t.category] = (out[t.category] || 0) - t.amount; });
      return out;
    };
    const cur = sumBy(shift(7), shift(0));
    const prev = sumBy(shift(14), shift(7));
    const total = (o) => Object.values(o).reduce((a, b) => a + b, 0);
    const tc = total(cur), tp = total(prev);
    const diff = tp ? Math.round(((tc - tp) / tp) * 100) : null;
    const moves = Object.keys({ ...cur, ...prev })
      .map((c) => [c, (cur[c] || 0) - (prev[c] || 0)])
      .filter(([, d]) => Math.abs(d) > 0)
      .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
      .slice(0, 3);
    box.innerHTML = `
      <div class="table-head"><h3>📅 Your last week</h3><button class="link small" id="fin-week-x">Hide</button></div>
      <p>You spent <strong>${money0.format(tc)}</strong> in the 7 days up to ${new Date(`${weekKey}T12:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" })}${
        diff === null ? "." : `, <strong>${Math.abs(diff)}% ${diff >= 0 ? "more" : "less"}</strong> than the week before.`}</p>
      ${moves.length ? `<ul class="small">${moves.map(([c, d]) => `<li>${escapeHtml(c)}: ${d > 0 ? "+" : "−"}${money0.format(Math.abs(d))}</li>`).join("")}</ul>` : ""}`;
    box.hidden = false;
    $("fin-week-x").addEventListener("click", () => { store.set("fin_week_dismissed", weekKey); box.hidden = true; });
  }

  function renderSummary() {
    const list = tx.filter(inPeriod);
    const income = list.filter((t) => t.amount > 0).reduce((a, t) => a + t.amount, 0);
    const expense = -list.filter((t) => t.amount < 0).reduce((a, t) => a + t.amount, 0);
    $("t-income").textContent = money0.format(income);
    $("t-expense").textContent = money0.format(expense);
    $("t-balance").textContent = money0.format(income - expense);
    $("t-count").textContent = list.length.toLocaleString("en-US");
    if (!$("view-finance").hidden) drawCharts(list);
  }

  // ---------- Charts ----------
  function baseOptions(format, horizontal = false, legend = false) {
    const fmt = (v) => (format === "number" ? num.format(v) : money0.format(v));
    const grid = { color: css("--grid"), drawTicks: false };
    const ticks = { color: css("--muted"), font: { size: 11 } };
    const valueAxis = {
      beginAtZero: true, grid, border: { display: false },
      ticks: { ...ticks, maxTicksLimit: horizontal ? 4 : 5, maxRotation: 0, callback: (v) => compact(v, format) },
    };
    const catAxis = { grid: { display: false }, border: { color: css("--line") }, ticks: { ...ticks, autoSkip: !horizontal, maxRotation: 0 } };
    return {
      responsive: true,
      maintainAspectRatio: false,
      indexAxis: horizontal ? "y" : "x",
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: legend, position: "top", align: "start",
          labels: { color: css("--text"), boxWidth: 10, boxHeight: 10, useBorderRadius: true, borderRadius: 2 } },
        tooltip: { callbacks: { label: (c) => ` ${c.dataset.label}: ${fmt(c.parsed[horizontal ? "x" : "y"])}` } },
      },
      scales: horizontal ? { x: valueAxis, y: catAxis } : { x: catAxis, y: valueAxis },
    };
  }

  function compact(v, format) {
    // "65 mil" / "2,4 M" in Spanish, "65K" / "2.4M" in English: never a bare "65" for 65,000.
    const s = compactFmt.format(v);
    if (format === "number") return s;
    const symbol = money0.formatToParts(0).find((p) => p.type === "currency")?.value || "$";
    return CURRENCY_LOCALE[currency()].startsWith("en") ? `${symbol}${s}` : `${symbol} ${s}`;
  }

  function barDataset(label, data, color, line = false) {
    return line
      ? { label, data, borderColor: color, backgroundColor: color, borderWidth: 2, pointRadius: 4, pointHoverRadius: 6, tension: 0.25 }
      : { label, data, backgroundColor: color, borderRadius: 4, borderSkipped: "start", maxBarThickness: 28, categoryPercentage: 0.7 };
  }

  function drawCharts(list) {
    // Spending by category (ranking: horizontal bars, a single color)
    const byCat = {};
    for (const t of list) if (t.amount < 0) byCat[t.category] = (byCat[t.category] || 0) - t.amount;
    const catEntries = Object.entries(byCat).sort((a, b) => b[1] - a[1]);
    $("box-cat").style.height = `${Math.max(160, catEntries.length * 30 + 40)}px`;
    charts.cat?.destroy();
    charts.cat = new Chart($("c-cat"), {
      type: "bar",
      data: { labels: catEntries.map((e) => e[0]), datasets: [barDataset("Expenses", catEntries.map((e) => e[1]), css("--series-2"))] },
      options: baseOptions("currency", true),
    });

    // Income and expenses by month (always every month, for context)
    const ms = months();
    const inc = ms.map((m) => tx.filter((t) => t.date.startsWith(m) && t.amount > 0).reduce((a, t) => a + t.amount, 0));
    const exp = ms.map((m) => -tx.filter((t) => t.date.startsWith(m) && t.amount < 0).reduce((a, t) => a + t.amount, 0));
    charts.month?.destroy();
    charts.month = new Chart($("c-month"), {
      type: "bar",
      data: {
        labels: ms.map(shortMonth),
        datasets: [barDataset("Income", inc, css("--series-1")), barDataset("Expenses", exp, css("--series-2"))],
      },
      options: baseOptions("currency", false, true),
    });
  }

  function drawAnswerChart(container, spec) {
    const title = document.createElement("div");
    title.className = "chart-title";
    title.textContent = spec.title;
    const box = document.createElement("div");
    box.className = "chart-box";
    const canvas = document.createElement("canvas");
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", spec.title);
    box.appendChild(canvas);
    container.append(title, box);
    const horizontal = spec.type === "hbar";
    const line = spec.type === "line";
    if (horizontal) box.style.height = `${Math.max(160, spec.labels.length * 28 + 40)}px`;
    const colors = [css("--series-1"), css("--series-2"), css("--series-3")];
    new Chart(canvas, {
      type: line ? "line" : "bar",
      data: {
        labels: spec.labels,
        datasets: spec.series.map((s, i) => barDataset(s.name, s.values, colors[i % 3], line)),
      },
      options: baseOptions(spec.format, horizontal, spec.series.length > 1),
    });
  }

  // ---------- Table ----------
  function filteredRows() {
    const q = $("fin-search").value.trim().toLowerCase();
    const cat = $("fin-cat-filter").value;
    return tx
      .filter((t) => inPeriod(t) && (!cat || t.category === cat) && (!q || t.description.toLowerCase().includes(q)))
      .sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : b.id - a.id));
  }

  function renderTable() {
    const rows = filteredRows();
    const cats = [...new Set([...categories, ...tx.map((t) => t.category)])];
    const options = (selected) => cats.map((c) => `<option ${c === selected ? "selected" : ""}>${escapeHtml(c)}</option>`).join("");
    $("fin-rows").innerHTML = rows.slice(0, shown).map((t) => `
      <tr>
        <td class="date">${new Date(`${t.date}T12:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })}</td>
        <td class="desc" title="${escapeHtml(t.description)}">${escapeHtml(t.description)}</td>
        <td class="cat"><select data-id="${t.id}" aria-label="Category">${options(t.category)}</select></td>
        <td class="num">${t.amount > 0 ? "+" : "−"}${money2.format(Math.abs(t.amount))}</td>
      </tr>`).join("") || `<tr><td colspan="4" class="muted">No transactions for this filter.</td></tr>`;
    $("fin-more").hidden = rows.length <= shown;
    $("fin-more").textContent = `Show more (${rows.length - shown} left)`;
  }

  $("fin-rows").addEventListener("change", (e) => {
    if (e.target.tagName !== "SELECT") return;
    const t = tx.find((x) => x.id === Number(e.target.dataset.id));
    if (!t) return;
    t.category = e.target.value;
    saveTx();
    renderSummary();
  });
  $("fin-more").addEventListener("click", () => { shown += PAGE; renderTable(); });
  $("fin-search").addEventListener("input", () => { shown = PAGE; renderTable(); });
  $("fin-cat-filter").addEventListener("change", () => { shown = PAGE; renderTable(); });
  $("fin-period").addEventListener("change", () => { shown = PAGE; renderSummary(); renderTable(); });

  // ---------- Import ----------
  const status = (msg, isError = false) => {
    $("fin-import-status").textContent = msg;
    $("fin-import-status").className = isError ? "error small" : "muted small";
  };

  $("fin-file").addEventListener("change", async () => {
    const file = $("fin-file").files[0];
    $("fin-file").value = "";
    if (!file) return;
    if (!tx.length || confirm("Replace the current transactions with the ones in this file?")) {
      setMode("finance");
      $("fin-empty").hidden = false;
      $("fin-data").hidden = true;
      status(`Reading ${file.name}…${$("fin-ai").checked ? " (categorizing with AI)" : ""}`);
      const fd = new FormData();
      fd.append("file", file);
      fd.append("use_ai", String($("fin-ai").checked));
      try {
        const data = await (await api("/api/finance/import", { method: "POST", body: fd })).json();
        status("");
        chat = [];
        store.set("fin_chat", chat);
        setData(data.transactions, file.name, data.warnings, data.categories, data.currency);
        if (data.currency) toast(`Currency: ${data.currency} (${data.currency_reason}). You can change it next to the period.`);
        else toast("Couldn't tell the currency from the file: pick it next to the period.");
        loadMe().catch(() => {});
      } catch (e) {
        if (e.message !== "401") status(e.message, true);
        if (tx.length) render();
      }
    }
  });

  async function loadSample() {
    try {
      const data = await (await fetch("samples/sample-finance.json")).json();
      chat = [];
      store.set("fin_chat", chat);
      setData(data, "Sample data (fictitious)", [], null, "USD");
      return true;
    } catch {
      status("Couldn't load the sample data.", true);
      return false;
    }
  }
  $("fin-sample").addEventListener("click", loadSample);
  $("fin-currency").addEventListener("change", () => {
    meta.currency = $("fin-currency").value;
    saveTx();
    setFormats();
    render();
  });
  $("fin-ai").checked = store.get("fin_ai", true);
  $("fin-ai").addEventListener("change", () => store.set("fin_ai", $("fin-ai").checked));
  $("fin-replace").addEventListener("click", () => $("fin-file").click());
  $("fin-clear").addEventListener("click", () => {
    if (!confirm("Delete all transactions and the conversation from this device?")) return;
    tx = []; chat = []; meta = { source: "", warnings: [] };
    store.del("fin_tx"); store.del("fin_meta"); store.del("fin_chat");
    status("");
    render();
  });
  $("fin-invert").addEventListener("click", () => {
    tx.forEach((t) => { t.amount = -t.amount; });
    meta.warnings = (meta.warnings || []).filter((w) => !w.includes("Flip signs"));
    saveTx();
    render();
  });

  // ---------- Questions ----------
  function stepText(ev) {
    if (ev.name === "run_sql") return `🧮 Querying: ${ev.input.query.replace(/\s+/g, " ").slice(0, 140)}`;
    if (ev.name === "make_chart") return `📊 Drawing chart: ${ev.input.title || ""}`;
    if (ev.name === "remember") return `🧠 Saving to memory: ${ev.input.fact || ""}`;
    if (ev.name === "ask_researcher") return "🤝 Asking the researcher";
    return `🔧 ${ev.name}`;
  }

  function turnElement(turn, live = false) {
    const el = document.createElement("div");
    el.className = "turn";
    const q = document.createElement("p");
    q.className = "q";
    q.textContent = turn.question;
    el.appendChild(q);
    const details = document.createElement("details");
    details.className = "steps";
    details.open = live;
    details.innerHTML = `<summary><span class="steps-title ${live ? "pulse" : ""}">${live ? "Analyzing…" : `Process: ${turn.actions || 0} actions`}</span></summary><ul></ul>`;
    el.appendChild(details);
    const answer = document.createElement("div");
    answer.className = "answer report-like";
    el.appendChild(answer);
    const chartsBox = document.createElement("div");
    el.appendChild(chartsBox);
    const metaEl = document.createElement("div");
    metaEl.className = "meta";
    el.appendChild(metaEl);
    if (!live) fillTurn(el, turn);
    return el;
  }

  function fillTurn(el, turn) {
    renderMarkdownInto(el.querySelector(".answer"), turn.answer);
    const chartsBox = el.children[3];
    chartsBox.innerHTML = "";
    (turn.charts || []).forEach((c) => drawAnswerChart(chartsBox, c));
    const cost = turn.cost_usd != null ? ` · US$ ${turn.cost_usd.toFixed(4)}` : "";
    el.querySelector(".meta").textContent =
      `${(turn.model || "").replace("claude-", "")} · ${(turn.input_tokens || 0).toLocaleString()} + ` +
      `${(turn.output_tokens || 0).toLocaleString()} tokens${cost}`;
  }

  function renderThread() {
    const box = $("fin-thread");
    box.innerHTML = "";
    chat.forEach((turn) => box.appendChild(turnElement(turn)));
    $("fin-clear-chat").hidden = chat.length === 0;
  }

  async function ask(question) {
    if (asking || !tx.length) return;
    asking = true;
    $("fin-ask").disabled = true;
    const turn = { question };
    const el = turnElement(turn, true);
    $("fin-thread").appendChild(el);
    const steps = el.querySelector("ul");
    const title = el.querySelector(".steps-title");
    const addStep = (text, cls = "") => {
      const li = document.createElement("li");
      li.textContent = text;
      if (cls) li.className = cls;
      steps.appendChild(li);
    };
    el.scrollIntoView({ behavior: "smooth", block: "start" });
    let liveCharts = 0;
    try {
      const res = await api("/api/finance/ask", {
        method: "POST",
        body: JSON.stringify({
          question,
          model: $("fin-model").value,
          transactions: tx.map(({ date, description, amount, category }) => ({ date, description, amount, category })),
          previous: chat.slice(-3).map((t) => ({ question: t.question, answer: (t.answer || "").slice(0, 5000) })),
          memory: memory.payload(),
          allow_web: store.get("collab_fin", true),
          currency: currency(),
          ...requestOptions(),
        }),
      });
      await readSSE(res, (ev) => {
        if (commonEvent(ev, addStep)) return;
        if (ev.type === "thinking") addStep(ev.text.slice(0, 240), "thinking");
        else if (ev.type === "tool_call") addStep(stepText(ev));
        else if (ev.type === "tool_result" && ev.error) addStep(`⚠️ ${ev.preview.slice(0, 160)}`, "err");
        else if (ev.type === "chart") { drawAnswerChart(el.children[3], ev.chart); liveCharts += 1; }
        else if (ev.type === "error") addStep(`Something went wrong: ${ev.message}`, "err");
        else if (ev.type === "report") {
          Object.assign(turn, {
            answer: ev.report, charts: ev.charts || [], model: ev.model, actions: ev.actions,
            input_tokens: ev.input_tokens, output_tokens: ev.output_tokens, cost_usd: ev.cost_usd,
            date: new Date().toISOString(),
          });
          chat.push(turn);
          chat = chat.slice(-CHAT_MAX);
          store.set("fin_chat", chat);
          fillTurn(el, turn);
          document.dispatchEvent(new CustomEvent("app:answer", { detail: ev.report }));
          el.querySelector("details").open = false;
          title.textContent = `Process: ${ev.actions} actions`;
        }
      });
    } catch (e) {
      if (e.message !== "401") addStep(e.message === "Failed to fetch" ? "Can't reach the server." : e.message, "err");
    } finally {
      asking = false;
      $("fin-ask").disabled = false;
      title.classList.remove("pulse");
      if (!turn.answer) title.textContent = "No answer";
      $("fin-clear-chat").hidden = chat.length === 0;
      loadMe().catch(() => {});
    }
  }

  $("fin-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("fin-question").value.trim();
    if (q.length < 3) return;
    $("fin-question").value = "";
    ask(q);
  });
  $("fin-question").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("fin-form").requestSubmit();
  });
  $("fin-clear-chat").addEventListener("click", () => { chat = []; store.set("fin_chat", chat); renderThread(); });
  $("fin-model").addEventListener("change", () => store.set("fin_model", $("fin-model").value));

  // ---------- App integration ----------
  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  document.addEventListener("app:me", (e) => {
    $("fin-demo-steps").hidden = e.detail.role !== "demo";
    $("fin-model").innerHTML = modelOptions(store.get("fin_model", e.detail.default_model));
  });
  document.addEventListener("app:mode", (e) => { if (e.detail === "finance") render(); });
  document.addEventListener("app:theme", () => { if (tx.length) render(); });
  // Used by the preset buttons (presets.js)
  window.financeAgent = { ask, loadSample, hasData: () => tx.length > 0 };

  if (appInfo.models.length) $("fin-model").innerHTML = modelOptions(store.get("fin_model", appInfo.default_model));
  render();
})();
