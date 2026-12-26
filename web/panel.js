"use strict";
/* Dashboard (owner only): metrics, cost, cache, per-run traces and eval results. */

(() => {
  let chart = null;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const usd = (v) => `US$ ${(v || 0).toFixed(v >= 1 ? 2 : 4)}`;
  const ms = (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v || 0)} ms`);
  const AGENT_LABEL = { research: "🔎 Research", finance: "💰 Finance", minis: "🎲 Minis", docs: "📚 Docs" };
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();

  let lastLoad = 0;
  async function load(force = false) {
    if (!force && Date.now() - lastLoad < 800) return;  // avoids loading twice when the tab opens
    lastLoad = Date.now();
    const days = Number($("panel-days").value);
    try {
      const [stats, runs, evals] = await Promise.all([
        api(`/api/stats?days=${days}`).then((r) => r.json()),
        api("/api/traces?limit=30").then((r) => r.json()),
        api("/api/evals").then((r) => r.json()),
      ]);
      renderStats(stats);
      lastRuns = runs;
      renderRuns(runs);
      renderEvals(evals);
    } catch (e) { if (e.message !== "401") toast(e.message); }
  }

  let lastStats = null;
  function renderStats(s) {
    lastStats = s;
    $("p-runs").textContent = s.runs.toLocaleString("en-US");
    $("p-cost").textContent = usd(s.cost_usd);
    $("p-lat").textContent = ms(s.avg_ms);
    $("p-cache").textContent = `${Math.round(s.cache_hit_rate * 100)}%`;
    $("p-tokens").textContent = (s.input_tokens + s.output_tokens).toLocaleString("en-US");
    $("p-errors").textContent = s.errors;
    const days = [...new Set(s.by_day.map((d) => d.day))];
    const totals = days.map((d) => s.by_day.filter((x) => x.day === d).reduce((a, x) => a + x.cost, 0));
    chart?.destroy();
    chart = new Chart($("p-chart"), {
      type: "bar",
      data: { labels: days.map((d) => new Date(`${d}T12:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" })),
        datasets: [{ label: "Cost", data: totals, backgroundColor: css("--series-1"), borderRadius: 4, borderSkipped: "start", maxBarThickness: 28 }] },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => ` ${usd(c.parsed.y)}` } } },
        scales: {
          x: { grid: { display: false }, ticks: { color: css("--muted"), maxRotation: 0 } },
          y: { beginAtZero: true, grid: { color: css("--grid") }, border: { display: false },
            ticks: { color: css("--muted"), maxTicksLimit: 5, callback: (v) => `$${v}` } },
        },
      },
    });
    const table = (rows, key, label) => `<thead><tr><th>${label}</th><th class="num">Requests</th><th class="num">Cost</th><th class="num">Latency</th></tr></thead>
      <tbody>${rows.map((r) => `<tr><td>${esc(AGENT_LABEL[r[key]] || r[key])}</td><td class="num">${r.runs}</td><td class="num">${usd(r.cost)}</td><td class="num">${ms(r.avg_ms)}</td></tr>`).join("")
      || `<tr><td colspan="4" class="muted">No data yet.</td></tr>`}</tbody>`;
    $("p-agents").innerHTML = table(s.by_agent, "agent", "Agent");
    $("p-models").innerHTML = table(s.by_model, "model", "Model");
  }

  function renderRuns(runs) {
    $("p-runs-table").innerHTML = `<thead><tr><th>When</th><th>Agent</th><th>Question</th><th class="num">Time</th><th class="num">Cost</th></tr></thead>
      <tbody>${runs.map((r) => `
        <tr data-id="${r.id}" class="${r.status === "error" ? "err-row" : ""}">
          <td class="date">${new Date(r.ts * 1000).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</td>
          <td>${esc(AGENT_LABEL[r.agent] || r.agent)}${r.role === "demo" ? " 🧪" : ""}</td>
          <td class="desc" title="${esc(r.question)}">${esc(r.question)}</td>
          <td class="num">${ms(r.duration_ms)}</td>
          <td class="num">${usd(r.cost_usd)}</td>
        </tr>`).join("") || `<tr><td colspan="5" class="muted">No runs yet.</td></tr>`}</tbody>`;
  }

  async function showTrace(id) {
    const t = await (await api(`/api/traces/${id}`)).json();
    const total = Math.max(t.duration_ms, 1);
    const bars = t.spans.filter((s) => s.type !== "subagent").map((s) => {
      const left = (Math.max(0, s.start) / total) * 100;
      const width = Math.max(1.5, ((s.end - Math.max(0, s.start)) / total) * 100);
      const label = s.type === "llm"
        ? `🧠 Model (step ${s.step}) · ${s.input_tokens}+${s.output_tokens} tok${s.cache_read ? ` · ${s.cache_read} cached` : ""}${s.tools?.length ? ` → ${s.tools.join(", ")}` : ""}`
        : `🔧 ${s.name}${s.error ? " ⚠️" : ""}`;
      return `<div class="span-row"><div class="span-label">${esc(label)}</div>
        <div class="span-track"><div class="span-bar ${s.type}${s.error ? " error" : ""}" style="left:${left}%;width:${width}%"></div></div>
        <div class="span-ms">${ms(s.duration_ms)}</div></div>`;
    }).join("");
    $("p-trace").innerHTML = `
      <div class="table-head"><h4>${esc(AGENT_LABEL[t.agent] || t.agent)} · ${esc(t.model)}</h4><button class="link small" id="p-trace-x">Close</button></div>
      <p class="small">“${esc(t.question)}” · ${ms(t.duration_ms)} · ${t.llm_calls} model calls · ${t.tool_calls} tools · ${usd(t.cost_usd)}
        · tokens: ${t.input_tokens} input + ${t.cache_read} cache reads + ${t.cache_write} cache writes + ${t.output_tokens} output</p>
      ${t.error ? `<p class="error small">${esc(t.error)}</p>` : ""}
      <div class="spans">${bars || '<p class="muted small">No detail.</p>'}</div>`;
    $("p-trace").hidden = false;
    $("p-trace").scrollIntoView({ behavior: "smooth", block: "nearest" });
    $("p-trace-x").addEventListener("click", () => { $("p-trace").hidden = true; });
  }

  function renderEvals(list) {
    $("p-evals").innerHTML = `<thead><tr><th>Run</th><th>Model</th><th class="num">Passed</th><th class="num">Cost</th><th class="num">Latency</th></tr></thead>
      <tbody>${list.map((e) => `<tr><td class="date">${esc(e.started)}</td><td>${esc(e.model)}</td>
        <td class="num">${e.summary.passed}/${e.summary.total} (${Math.round(e.summary.pass_rate * 100)}%)</td>
        <td class="num">${usd(e.summary.cost_usd)}</td><td class="num">${e.summary.avg_latency_s} s</td></tr>`).join("")
      || `<tr><td colspan="5" class="muted">No evaluations run yet.</td></tr>`}</tbody>`;
  }

  $("p-runs-table").addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (tr) showTrace(tr.dataset.id).catch((err) => toast(err.message));
  });
  $("panel-days").addEventListener("change", () => load(true));

  // Used by the preset buttons (presets.js)
  let lastRuns = [];
  window.panelAgent = {
    setDays(days) { $("panel-days").value = String(days); return load(true); },
    async openSlowest() {
      await load(true);
      const slowest = [...lastRuns].sort((a, b) => b.duration_ms - a.duration_ms)[0];
      if (slowest) await showTrace(slowest.id); else toast("No runs yet: ask any agent something first.");
    },
    async openLatestError() {
      await load(true);
      const failed = lastRuns.find((r) => r.status === "error");
      if (failed) await showTrace(failed.id); else toast("No failed runs. 🎉");
    },
  };
  document.addEventListener("app:mode", (e) => { if (e.detail === "panel") load(); });
  document.addEventListener("app:theme", () => { if (lastStats) renderStats(lastStats); });
})();
