"use strict";
/* Agent intro cards: a short summary of what each agent does plus one-click preset actions. */

(() => {
  const AGENTS = {
    research: {
      icon: "🔎",
      title: "Web Researcher",
      tagline: "Searches the web, reads several sources, cross-checks them and writes a short report with citations.",
      how: ["Plans the search", "Reads 2–5 pages", "Flags disagreements", "Cites every claim"],
      presets: [
        { icon: "⚖️", title: "Compare two options", desc: "Side-by-side with pros and cons",
          prompt: "Compare Rust vs Go for building REST APIs: performance, learning curve, ecosystem and when to pick each." },
        { icon: "🧠", title: "Explain a topic simply", desc: "Plain-language explainer",
          prompt: "Explain how retrieval-augmented generation (RAG) works, in simple terms, with one concrete example." },
        { icon: "📰", title: "Latest developments", desc: "What changed recently",
          prompt: "What are the most important recent developments in consumer 3D printing?" },
        { icon: "🛒", title: "Buying guide", desc: "What to look for before buying",
          prompt: "What should I look for when buying my first resin 3D printer for tabletop miniatures?" },
        { icon: "✅", title: "Fact-check a claim", desc: "Is it true? What do sources say?",
          prompt: "Fact-check this claim with sources: \"Drinking coffee dehydrates you.\"" },
        { icon: "🗺️", title: "Plan a trip", desc: "Itinerary ideas with sources",
          prompt: "Plan a 3-day trip to Mendoza, Argentina: wineries, outdoor activities and where to eat." },
      ],
      run: (p) => { $("question").value = p.prompt; research(p.prompt); },
    },
    finance: {
      icon: "💰",
      title: "Personal Finance Assistant",
      tagline: "Import a bank statement (CSV or Excel), get every transaction categorized and ask questions in plain language. Your data never leaves this device.",
      how: ["Detects columns & formats", "Auto-categorizes", "Answers with SQL", "Draws charts"],
      presets: [
        { icon: "📊", title: "Where did my money go?", desc: "Last month by category, with a chart",
          prompt: "Where did my money go last month? Break it down by category with a chart." },
        { icon: "🔁", title: "Find subscriptions", desc: "Recurring charges and their total",
          prompt: "List my recurring subscriptions and how much they cost per month in total." },
        { icon: "📈", title: "Month vs month", desc: "Compare the last two months",
          prompt: "Compare my spending in the last two months by category. What changed the most?" },
        { icon: "🚨", title: "Unusual expenses", desc: "Spot outliers and one-offs",
          prompt: "Are there any unusual or unusually large expenses I should look at?" },
        { icon: "💡", title: "Where can I save?", desc: "Ideas based on your own data",
          prompt: "Based on my data, where could I realistically save money each month?" },
        { icon: "🍔", title: "Takeout trend", desc: "Dining & delivery over time",
          prompt: "How has my dining and delivery spending evolved month by month? Show a line chart." },
      ],
      async run(p) {
        if (!window.financeAgent.hasData()) {
          toast("No statement loaded yet: using the sample data");
          if (!(await window.financeAgent.loadSample())) return;
        }
        window.financeAgent.ask(p.prompt);
      },
    },
    minis: {
      icon: "🎲",
      title: "3D Miniature Finder",
      tagline: "Searches the 3D-printing sites you pick for tabletop miniatures, then tells you which one to print and why.",
      how: ["Searches in parallel", "Compares likes & downloads", "Respects budget & printer", "Gives printing tips"],
      presets: [
        { icon: "🐉", title: "Boss monster", desc: "A big centerpiece for D&D",
          prompt: "An adult red dragon boss for D&D", prefs: { game: "D&D / Pathfinder", scale: "32 mm", printer: "Resin" } },
        { icon: "💀", title: "Undead horde", desc: "Many cheap minions",
          prompt: "A set of skeleton warriors for a horde", prefs: { budget: "Free only" } },
        { icon: "🧝", title: "My character", desc: "A hero mini for your PC",
          prompt: "An elf ranger with a bow, heroic pose", prefs: { game: "D&D / Pathfinder", presupported: true } },
        { icon: "🤖", title: "Sci-fi mech", desc: "For wargames and cyberpunk",
          prompt: "A sci-fi mech for tabletop wargames", prefs: { game: "Sci-fi / cyberpunk" } },
        { icon: "🧵", title: "FDM-friendly", desc: "Sturdy models for filament printers",
          prompt: "A sturdy orc warrior that prints well without supports", prefs: { printer: "FDM (filament)" } },
        { icon: "🐙", title: "Eldritch horror", desc: "Creepy creature for horror games",
          prompt: "A tentacled eldritch horror creature", prefs: { game: "Horror / Call of Cthulhu" } },
      ],
      run(p) {
        if (p.prefs) window.minisAgent.setPrefs(p.prefs);
        $("mini-q").value = p.prompt;
        window.minisAgent.search(p.prompt);
      },
    },
    docs: {
      icon: "📚",
      title: "Document Q&A",
      tagline: "Upload PDFs, Word or text files and ask questions. Every answer cites the document and page it came from.",
      how: ["Splits into passages", "Keyword + meaning search", "Answers only from your files", "Tap a citation to see it"],
      presets: [
        { icon: "📝", title: "Summarize", desc: "The key points in 5 bullets",
          prompt: "Summarize the documents in 5 bullet points." },
        { icon: "🔑", title: "Key facts", desc: "Names, places, numbers, dates",
          prompt: "List the key names, places and numbers mentioned, with a short note on each." },
        { icon: "❓", title: "Quiz me", desc: "5 questions with answers",
          prompt: "Write a 5-question quiz about the documents, with the answers and their citations at the end." },
        { icon: "⚔️", title: "Specific detail", desc: "Find one precise answer",
          prompt: "What's the easiest way to beat the golem?" },
        { icon: "🧭", title: "Action items", desc: "What should I do next?",
          prompt: "What are the main tasks, steps or decisions described in the documents?" },
        { icon: "🚫", title: "Test honesty", desc: "Ask something that isn't there",
          prompt: "What is the name of the dragon in the crypt?" },
      ],
      run: (p) => window.docsAgent.ask(p.prompt),
    },
    panel: {
      icon: "📊",
      title: "Observability Dashboard",
      tagline: "See what your agents cost and how they behave: requests, latency, prompt-cache hits, a timeline of every run and eval results.",
      how: ["Per-run traces", "Cost by agent & model", "Cache hit rate", "Eval history"],
      presets: [
        { icon: "📅", title: "Today", desc: "Only today's activity", action: () => window.panelAgent.setDays(1) },
        { icon: "🗓️", title: "Last 7 days", desc: "The past week", action: () => window.panelAgent.setDays(7) },
        { icon: "🐢", title: "Slowest run", desc: "Open its timeline", action: () => window.panelAgent.openSlowest() },
        { icon: "⚠️", title: "Latest error", desc: "Open the last failed run", action: () => window.panelAgent.openLatestError() },
        { icon: "🧪", title: "How to run evals", desc: "Measure quality across models",
          action: () => {
            toast("Run “agents-evals” (or “agents-evals --model claude-haiku-5-5 --model ollama/llama3.2”) on your computer.");
            $("evals-title").scrollIntoView({ behavior: "smooth", block: "center" });
          } },
      ],
      run: (p) => p.action(),
    },
  };

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function render(key) {
    const a = AGENTS[key];
    const el = document.getElementById(`intro-${key}`);
    if (!a || !el) return;
    const collapsed = store.get(`intro_collapsed_${key}`, false);
    el.classList.toggle("collapsed", collapsed);
    el.innerHTML = `
      <div class="intro-head">
        <div class="intro-icon" aria-hidden="true">${a.icon}</div>
        <div>
          <h2>${esc(a.title)}</h2>
          <p class="tagline">${esc(a.tagline)}</p>
        </div>
        <button class="link small intro-toggle" type="button" aria-expanded="${!collapsed}">${collapsed ? "Show options" : "Hide"}</button>
      </div>
      <ul class="how">${a.how.map((h) => `<li>${esc(h)}</li>`).join("")}</ul>
      <div class="presets-title">Try one of these</div>
      <div class="presets">${a.presets.map((p, i) => `
        <button type="button" class="preset" data-i="${i}" title="${esc(p.prompt || p.desc)}">
          <span class="p-ico" aria-hidden="true">${p.icon}</span>
          <span class="p-title">${esc(p.title)}</span>
          <span class="p-desc">${esc(p.desc)}</span>
        </button>`).join("")}
      </div>`;
    el.querySelector(".intro-toggle").addEventListener("click", () => {
      store.set(`intro_collapsed_${key}`, !collapsed);
      render(key);
    });
    el.querySelectorAll(".preset").forEach((b) => b.addEventListener("click", () => {
      markPreset();  // English preset text: answer in the device's language, and don't rewrite it
      Promise.resolve(a.run(a.presets[Number(b.dataset.i)])).catch((e) => toast(e.message));
    }));
  }

  Object.keys(AGENTS).forEach(render);
})();
