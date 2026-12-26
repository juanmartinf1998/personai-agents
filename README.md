# 🤖 PersonAI Agents: researcher, finance, 3D miniatures and documents

A private app with four AI agents built on the Claude API, plus the "LLM engineering" pieces used in production: RAG, evals, tracing, prompt caching, local models and an MCP server.

| Agent | What it does |
|---|---|
| **🔎 Web Researcher** | Searches the web, reads several sources, cross-checks them and writes a cited report. |
| **💰 Personal Finance** | Imports your bank statement (CSV or Excel), categorizes every transaction and answers questions like "where did my money go last month?", with charts. |
| **🎲 3D Miniature Finder** | Searches preselected 3D-printing sites for tabletop miniatures (any game system) and tells you which one to print and why. |
| **📚 Document Q&A (RAG)** | Upload PDFs, Word or text files and ask questions; every answer cites the document and page. |

Each agent opens with a short summary of what it does and **one-click preset actions** (e.g. "Find my subscriptions", "Boss monster for D&D", "Summarize the document"), so anyone can try it in seconds.

It runs as a **Windows app you install with a double-click** (no commands, no server), a **web page**, an **installable phone app** (PWA) and a **desktop app** (Windows, macOS and Linux). The agent loop is written from scratch, with no frameworks, to show how it works under the hood. Agents reply in the language of the question (English by default).

> 🎥 _Demo: [add your GIF or video here]_

## What's inside

| Piece | What it does | Where |
|---|---|---|
| **Agent loop** | Tool calling, step limit, error recovery, terminal tools, events for the UI | `agent.py` |
| **Hybrid RAG** | BM25 + embeddings (Voyage, Ollama or local) with RRF fusion and per-passage citations | `rag/` |
| **Evals** | 15 cases with objective checks and an LLM judge; compares models and flags regressions | `evals.py`, `evals/` |
| **Multiple models** | Claude or local Ollama models behind one interface | `llm.py` |
| **Prompt caching** | Claude's automatic caching; cost accounts for cache reads and writes | `llm.py`, `agent.py` |
| **Tracing & metrics** | Every model call and tool with timing, tokens and cost; dashboard with a timeline | `storage.py`, Dashboard tab |
| **Memory** | User preferences stored on their device; agents use them and add new ones | `agent.py`, Settings |
| **Collaboration** | Finance and Minis can ask the researcher for web data (sub-agent) | `agent.py` |
| **Voice** | Dictation and read-aloud with the browser's Web Speech API (free) | `web/voice.js` |
| **Scheduled tasks** | Watch miniature searches (0 tokens) and recurring reports, with a 🔔 inbox | `scheduler.py` |
| **MCP server** | The agents as tools for Claude Desktop | `mcp_server.py` |

## Architecture

```mermaid
flowchart LR
    subgraph Clients
      W[Browser]
      M[Phone · PWA]
      D[Desktop · Tauri]
    end
    W & M & D -- HTTPS + password --> S[FastAPI server]
    S -- live events (SSE) --> W & M & D
    S --> A[Agents]
    A <--> C[Claude API / Ollama]
    A --> T[Tools: web, SQL, site search, document search]
    S --> DB[(SQLite: traces, tasks, documents)]
```

- **Private server (FastAPI):** holds your API key, requires a password and streams every agent step live (Server-Sent Events).
- **Web app (PWA):** one interface for every device, with local history, copy/download/share and a theme picker (System / Light / Dark, with a true-black dark mode for OLED screens; 🌙 button in the top bar).
- **Desktop app (Tauri):** a lightweight native window that opens your server. GitHub Actions builds the installers.

### How the researcher works

1. Claude gets the question and decides what to search.
2. It calls `web_search` (DuckDuckGo, free) and reads the best pages with `fetch_page`.
3. If a page fails, the error goes back to the model, which tries another source.
4. On the last step the tools are removed and the model has to write the report.

### How the finance assistant works

1. **Import:** finds the header row even when the bank adds title rows, detects the delimiter (`,` `;` tab), the number format (`1,234.56`, `1.234,56`, `(500)`, `120.00 DR`) and the date order (MM/DD vs DD/MM), with separate debit/credit columns or a single amount column. If it can't recognize the columns, it asks Claude to map them.
2. **Categorization:** keyword rules first (Walmart, DoorDash, PG&E, Netflix… plus common Argentine merchants), which are free; only unknown descriptions go to Claude, in batches.
3. **Questions:** the agent has two tools: `run_sql`, **read-only** SQLite queries on an in-memory database, and `make_chart`, bar or line charts built from the results.

**Privacy:** transactions are stored only on the device (localStorage). With each question they are sent to the server, which builds a temporary in-memory database. Claude only sees a summary (count, months, categories) and the results of the queries the agent runs — never the full statement.

To try it without real data there's a **"Use sample data"** button and a fictitious statement in `examples/sample-statement.csv` / `.xlsx` (generated with `python tools/make_samples.py`).

### How the miniature finder works

Searching costs no tokens: the code does it. Claude only decides **what** to search and **compares**.

1. Claude turns the request ("an owlbear for D&D, presupported") into 1–3 short English searches.
2. The code queries the chosen sites in parallel and returns a compact list with ids (`r1`, `r2`…), likes, downloads, price and creator.
3. Claude calls `recommend` with the best pick, a scored ranking, the reasons, printing tips and follow-up searches. That tool ends the run: no wasted rounds.

| Site | How it's queried | Data |
|---|---|---|
| Printables | Public GraphQL API (no key, not officially documented) | image, likes, downloads, creator |
| MyMiniFactory | Official API with `MMF_API_KEY`; otherwise site-restricted web search | image, likes, price, tags |
| Thingiverse | Official API with `THINGIVERSE_TOKEN`; otherwise site-restricted web search | image, likes, downloads (all free) |
| Cults3D, MakerWorld, Thangs | DuckDuckGo restricted to the site (`site:`) | title, link and snippet |

Also: filters for game, scale, printer (resin or FDM), budget and presupported; a 6-hour cache per search; tolerance to sites being down; validated ids (Claude can't recommend a made-up model); and a **print list** saved on the device that copies with one tap. Approximate cost: 5,000–7,000 tokens per request, **~$0.001 with Haiku**.

### How the document agent works (RAG)

1. **Ingestion:** extracts the text (PDF with `pypdf`, Word with `python-docx`), joins broken lines and splits it into ~900-character passages with overlap, respecting sentences and keeping the page number.
2. **Index:** each passage is stored in SQLite with its embedding (if a provider is configured).
3. **Hybrid search:** BM25 (keywords) + cosine similarity (meaning), combined with *Reciprocal Rank Fusion*. Without embeddings it works with BM25 alone.
4. **Answer:** the agent searches 1–4 times and answers citing `[n]`; in the app each citation can be tapped to show the original passage.

Each demo-user device gets its own document space, wiped after 24 hours. A fictional sample PDF ("The Crypt of the Forgotten King") is included.

### Models: Claude or Ollama

`llm.py` translates Claude's format to Ollama's (OpenAI-compatible) and back, so the four agents work the same with a local model. With `OLLAMA_MODELS=llama3.2,qwen2.5` they show up in the picker as `ollama/llama3.2`. Cost: $0. Small models are worse at tool use — measuring exactly how much is what the evals are for.

### Prompt caching

Every agent round resends the tools, instructions and earlier messages. With Claude's automatic caching, that repeated part is billed at a fraction of the price. The cost shown in the app accounts for it (writes 1.25x; reads 0.1x, or 0.05x on Sonnet and Opus 5.5), and the Dashboard shows the share of tokens served from the cache.

### Tracing and the Dashboard

Each run saves a trace: model calls (duration, tokens, cache, tools requested) and tools (duration, errors). The **📊 Dashboard** tab (owner only) shows requests, cost, latency, cache usage, a breakdown by agent and model, a timeline per run and the eval results.

### Memory and collaboration

- **Memory:** if you say "I print with resin", the agent can save it with the `remember` tool. It is stored on your device (Settings → Memory) and sent with each question. You can view, add and delete memories, or turn memory off.
- **Collaboration:** Finance ("how much would printing 20 minis cost given what I spend on resin?") and Minis can call the `ask_researcher` tool, which runs the researcher as a sub-agent. Its cost is added to the request. Toggle it in Settings.

### Scheduled tasks

- **👀 Watch a miniature search:** checks the sites daily and notifies you in 🔔 when new models appear. No AI: 0 tokens. Create it from the button on Minis results.
- **📰 Recurring report:** the researcher repeats a question every week ("Repeat weekly" button in Research). Uses your daily quota.
- **📅 Your week:** Finance shows a summary of the last 7 days versus the week before, computed on the device (no AI).

On Render's free plan the server sleeps when idle: overdue tasks catch up when it wakes. For on-time runs, ping `/api/health` every 10 minutes (e.g. with cron-job.org) or use a paid plan with a persistent disk (`DATA_DIR`).

### Spending protections

- Required password, constant-time comparison
- Daily request limit (`DAILY_LIMIT`, shared by all agents) and at most 2 at a time
- Allow-listed models, page text truncation and capped SQL results
- Tokens and cost shown for every answer

> Also set a **spending limit** in the Claude Console.

## Demo user

You can enable a second user to show the app to others without sharing your password:

| Variable | What it does |
|---|---|
| `DEMO_PASSWORD` | The demo user's password (must differ from `APP_PASSWORD`) |
| `DEMO_DAILY_LIMIT` | Requests per day for the demo (default 10), separate from yours |
| `DEMO_PUBLIC` | `true` shows a **"Try the demo"** button on the sign-in screen, no password needed |

The demo user only uses `claude-haiku-5-5` (about $0.001 per question), sees a "Demo mode" banner, has the **sample Excel** (`web/samples/sample-statement.xlsx`) one tap away, and keeps its data separate from yours — wiped from the device on sign-out.

**2-minute demo script:** Try the demo → Finance → Download sample Excel → Upload CSV or Excel → look at the summary and table → tap "Where did my money go?" → Docs → "Specific detail" → Minis → "Boss monster" → Research → any preset.

## 0. Windows app (no commands)

1. Download **`PersonAI-Agents-Setup.exe`** (from the Releases page, or build it: see below) and double-click it.
   Windows may warn that the app is unrecognized: click **More info → Run anyway** (it isn't code-signed).
2. Open **PersonAI Agents** from the desktop or Start menu.
3. The first time, paste your **Claude API key** ([platform.claude.com](https://platform.claude.com/)). Done.

Everything runs on your computer: the app starts its own server in the background (only reachable from your
PC), opens in its own window and stops when you close it. There's no password: the launcher signs you in.
Keys, documents and history live in `%LOCALAPPDATA%\PersonAI Agents`; change keys in **Settings → API keys**.
No administrator rights needed, and it uninstalls from *Settings → Apps* (you choose whether to keep your data).
Prefer not to install? **`PersonAI-Agents-Portable.zip`**: unzip anywhere and double-click `PersonAI Agents.exe`.

**Free local models (no API key):** put Ollama's Windows build (`ollama-windows-amd64.zip` from
[its releases](https://github.com/ollama/ollama/releases), unzipped) in a folder whose name starts with `OLLAMA`
next to `PersonAI Agents.exe`, e.g. `OLLAMA - free local AI models\ollama.exe`. The app starts it in the
background (models are stored inside that folder) and stops it on exit; an Ollama you installed yourself also
works. Then download a model from **Settings → Free local models**: *Qwen 2.5 7B* (4.7 GB) handles the agents'
tools best and fits an 8 GB GPU. Without a Claude key, the app picks the local model by default.

> Scheduled tasks only run while the app is open. To use it from your phone, deploy the server (section 2).

**How it's built:** `packaging/windows/build.sh` (runs on Linux) bundles a standalone Python 3.12 with the
Windows builds of every library, the web app and a tiny native launcher (`launcher.c`), and packs them with NSIS.
On GitHub, **Actions → Windows app → Run workflow** builds it for you; a `v*` tag attaches it to a Release.
The launcher itself is `src/research_agent/desktop.py` (also works on macOS/Linux: `personai-agents`).

## 1. Run it on your computer (developers)

```bash
git clone https://github.com/YOUR_USER/ai-agents.git
cd ai-agents
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env        # fill in ANTHROPIC_API_KEY and APP_PASSWORD
uvicorn research_agent.server:app --reload
```

Open http://localhost:8000, enter your password and pick an agent.

You can also use the researcher from the terminal: `research-agent "your question"`.

## 2. Deploy it (to use it from your phone)

**Render (free):**

1. Push the repo to GitHub.
2. On [render.com](https://render.com) choose **New → Blueprint** and select the repo (it uses `render.yaml`).
3. Enter `ANTHROPIC_API_KEY` and `APP_PASSWORD` when asked.

The free plan sleeps when idle, so the first request may take about 30 seconds. The `Dockerfile` also works on Railway, Fly.io or any Docker host.

**Install it on your phone:**

- **Android (Chrome):** ⋮ menu → *Install app*
- **iPhone (Safari):** Share button → *Add to Home Screen*

## 3. Desktop app for your deployed server

This is a window for the server you deployed in section 2 (it doesn't run the agents itself). For a fully local app, use the Windows app in section 0.

**Automatic installers (recommended):**

1. On GitHub: **Settings → Secrets and variables → Actions → Variables**, create `SERVER_URL` with your server URL.
2. Create a tag: `git tag v0.1.0 && git push --tags`
3. A draft **Release** appears with the `.exe`/`.msi`, the `.dmg` and the `.AppImage`/`.deb`.

> The installers aren't signed. On Windows click *More info → Run anyway*; on macOS, right-click → *Open*.

**Build it yourself** (requires [Rust](https://rustup.rs) and Node):

```bash
cd desktop
npm install
# set app.windows[0].url in src-tauri/tauri.conf.json to your server URL
npm run build
```

## Evals

```bash
agents-evals                               # every case with Haiku
agents-evals --agent docs                  # a single agent
agents-evals --model claude-haiku-5-5 --model ollama/llama3.2   # compare models
agents-evals --live                        # add cases that hit the real web
```

The cases (`evals/cases.json`) use fixed data: the sample finances, a recorded miniature catalog (`evals/fixtures/minis.json`) and the sample PDF. There are objective checks (amounts computed with SQL, expected text, citations, tool used, max cost, "don't pick a bust") and an **LLM judge** with a rubric for subjective ones (e.g. "don't invent data that isn't there", "reply in Spanish when asked in Spanish"). Each run is saved to `evals/results/`, flags regressions against the previous one and shows up in the Dashboard. A full run with Haiku costs about $0.02.

## MCP server (Claude Desktop)

Exposes four tools: `research`, `find_miniatures`, `ask_documents` (over a folder on your computer) and `analyze_finances` (over a local CSV or Excel file). In `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ai-agents": {
      "command": "/path/to/ai-agents/.venv/bin/agents-mcp",
      "env": { "ANTHROPIC_API_KEY": "sk-ant-...", "MCP_DOCS_DIR": "/path/to/my/notes" }
    }
  }
}
```

On Windows the command is `C:\\path\\ai-agents\\.venv\\Scripts\\agents-mcp.exe`. Restart Claude Desktop and you can ask it to "find an owlbear miniature with my agents".

## Tests

The tests fake Claude, the web and the agents, so they run with no network or API key. GitHub Actions runs them on every push.

```bash
pytest -v
```

## Project layout

```
src/research_agent/
├── agent.py       # agent loop, memory, sub-agents, events
├── tools.py       # web_search and fetch_page with their JSON schemas
├── llm.py         # Claude or Ollama behind one interface, prices and caching
├── server.py      # private API + event streaming
├── storage.py     # SQLite: traces, tasks, inbox, documents
├── scheduler.py   # scheduled tasks and notifications
├── evals.py       # evaluation runner
├── mcp_server.py  # MCP server
├── cli.py         # terminal usage
├── desktop.py     # double-click launcher: local server + app window
├── local_settings.py  # desktop version: API keys entered in the app
├── finance/
│   ├── parsing.py     # CSV/Excel reading, columns, amounts and dates
│   ├── categorize.py  # rules + Claude categorization
│   └── agent.py       # agent with read-only SQL and charts
├── minis/
│   ├── sources.py     # per-site connectors, site-restricted search and cache
│   └── agent.py       # agent that searches and recommends (structured final tool)
└── rag/
    ├── index.py       # extraction, chunking, BM25, embeddings and hybrid search
    └── agent.py       # agent that answers with citations
web/             # PWA: app.js, presets.js, finance.js, minis.js, docs.js, panel.js, voice.js, extras.js, theme.js, local.js
web/samples/     # sample finance data, Excel statement and PDF (all fictitious)
desktop/         # Tauri desktop app (window for a deployed server)
packaging/windows/  # Windows installer: build.sh, launcher.c, installer.nsi
tests/           # tests for every agent and the server
evals/           # cases, recorded catalog and eval results
examples/        # fictitious statement (CSV and Excel) and PDF to try imports
tools/           # sample data generators
.github/workflows/  # tests and desktop installers
Dockerfile, render.yaml
```

## Approximate costs

| Model | Research report (≈40k + 3k tokens) | Finance question (≈8k + 0.8k tokens) |
|---|---|---|
| `claude-haiku-5-5` | ~$0.006 | ~$0.001 |
| `claude-sonnet-5-5` | ~$0.11 | ~$0.02 |

Categorizing a 500-transaction statement with AI costs less than a cent with Haiku, because rules handle most of it. Check current prices on the [official page](https://platform.claude.com/docs/en/about-claude/pricing).

## Ideas for next steps

- [ ] Run tools in parallel
- [ ] Cache already-read pages
- [ ] A verifier that checks each citation appears in its source
- [ ] Server-synced history (SQLite)
- [ ] Finance: per-category budgets with alerts
- [ ] Finance: multi-currency support
- [ ] Minis: "encounter mode" (a list of monsters → one miniature each)
- [ ] Minis: search by reference photo

## License

MIT
