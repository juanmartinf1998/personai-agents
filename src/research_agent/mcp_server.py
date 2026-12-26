"""MCP server: exposes the agents as tools for Claude Desktop or any other MCP client.

Claude Desktop configuration (claude_desktop_config.json):

    {
      "mcpServers": {
        "ai-agents": {
          "command": "/path/to/project/.venv/bin/agents-mcp",
          "env": {"ANTHROPIC_API_KEY": "sk-ant-...", "MCP_DOCS_DIR": "/path/to/my/notes"}
        }
      }
    }

On Windows the command is ...\\.venv\\Scripts\\agents-mcp.exe
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer

from .agent import ResearchAgent
from .finance import FinanceAgent, categorize, detect_mapping, normalize, read_table
from .minis import DEFAULT_SITES, SITES, MiniAgent, MiniSearcher
from .rag import DocStore, RagAgent, get_embedder
from .storage import Database

load_dotenv()
MODEL = os.environ.get("DEFAULT_MODEL", "claude-haiku-5-5")
DOC_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}

mcp = MCPServer(
    "ai-agents",
    instructions=(
        "Personal AI agents: cited web researcher, 3D tabletop miniature finder, questions about local "
        "documents (RAG) and bank statement analysis."
    ),
)
_searcher = MiniSearcher()
_docs: DocStore | None = None
_indexed: dict[str, float] = {}


def _doc_store(folder: str) -> DocStore:
    """Indexes (or re-indexes when changed) the folder's documents in an in-memory database."""
    global _docs
    if _docs is None:
        _docs = DocStore(Database(":memory:"), get_embedder())
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise ValueError(f"Folder not found: {root}")
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in DOC_EXTENSIONS or not path.is_file():
            continue
        key, mtime = str(path), path.stat().st_mtime
        if _indexed.get(key) == mtime:
            continue
        for doc in _docs.list("mcp"):
            if doc["name"] == key:
                _docs.delete("mcp", doc["id"])
        try:
            _docs.add("mcp", key, path.read_bytes())
            _indexed[key] = mtime
        except ValueError:
            continue
    return _docs


@mcp.tool()
def research(question: str) -> str:
    """Researches a question on the web (several sources) and returns a cited Markdown report."""
    return ResearchAgent(model=MODEL, max_steps=10).run(question).report


@mcp.tool()
def find_miniatures(request: str, printer: str = "Resin", budget: str = "Free only",
                    sites: list[str] | None = None) -> str:
    """Finds 3D tabletop miniatures (Printables, MyMiniFactory, Thingiverse, Cults3D…) and recommends the best.

    printer: "Resin" or "FDM (filament)". budget: "Free only", "Free or cheap (up to $5)" or "Any".
    sites: site keys (printables, myminifactory, thingiverse, cults3d, makerworld, thangs).
    """
    chosen = [s for s in (sites or DEFAULT_SITES) if s in SITES] or DEFAULT_SITES
    result = MiniAgent(sites=chosen, prefs={"printer": printer, "budget": budget},
                       searcher=_searcher, model=MODEL).run(request)
    rec = result.extra.get("recommendation") or {}
    lines = [rec.get("summary", "")]
    if rec.get("best"):
        m = rec["best"]["item"]
        lines.append(f"\n**Best pick:** [{m['title']}]({m['url']}) ({SITES[m['site']].name}) — "
                     f"{rec['best'].get('why', '')}")
    for entry in rec.get("ranking", []):
        m = entry["item"]
        lines.append(f"- [{m['title']}]({m['url']}) ({SITES[m['site']].name}, {entry.get('score', '?')}/10): "
                     f"{entry.get('why', '')}")
    for tip in rec.get("tips", []):
        lines.append(f"- 🖨️ {tip}")
    return "\n".join(lines).strip() or "No models found."


@mcp.tool()
def ask_documents(question: str, folder: str | None = None) -> str:
    """Answers a question using the PDF, DOCX, TXT or MD files in a local folder, citing sources.

    If no folder is given, uses the MCP_DOCS_DIR environment variable.
    """
    folder = folder or os.environ.get("MCP_DOCS_DIR")
    if not folder:
        return "Give a folder or set MCP_DOCS_DIR."
    store = _doc_store(folder)
    result = RagAgent(store=store, workspace="mcp", model=MODEL).run(question)
    sources = "\n".join(f"[{s['n']}] {Path(s['doc']).name}, p. {s['page']}" for s in result.extra.get("sources", []))
    return f"{result.report}\n\nSources:\n{sources}" if sources else result.report


@mcp.tool()
def analyze_finances(question: str, file: str) -> str:
    """Answers questions about a local bank statement (CSV or Excel): spending by category, month, etc."""
    path = Path(file).expanduser()
    df = read_table(path.name, path.read_bytes())
    result = normalize(df, detect_mapping(list(df.columns)))
    categorize(result.transactions)  # rules only: no tokens spent
    return FinanceAgent(result.transactions, model=MODEL).run(question).report


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
