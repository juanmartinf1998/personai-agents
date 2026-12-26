"""Usage: research-agent "your question" [--model claude-sonnet-5-5] [--out report.md]"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.markdown import Markdown

from .agent import ResearchAgent


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Agent that researches the web and writes a report.")
    parser.add_argument("question", help="Question to research")
    parser.add_argument("--model", default="claude-haiku-5-5")
    parser.add_argument("--max-steps", type=int, default=12)
    parser.add_argument("--out", type=Path, help="Save the report to a .md file")
    args = parser.parse_args(argv)

    console = Console()

    def on_event(kind: str, data: dict) -> None:
        if kind == "thinking":
            console.print(f"[dim]💭 {data['text'][:200]}[/dim]")
        elif kind == "tool_call":
            arg = data["input"].get("query") or data["input"].get("url")
            icon = "🔎" if data["name"] == "web_search" else "📄"
            console.print(f"[cyan]{icon} Step {data['step']}: {data['name']}[/cyan] {arg}")
        elif kind == "tool_result" and data["error"]:
            console.print(f"[red]   ⚠ {data['preview'][:120]}[/red]")

    agent = ResearchAgent(model=args.model, max_steps=args.max_steps)
    with console.status("Researching..."):
        result = agent.run(args.question, on_event=on_event)

    console.rule("Report")
    console.print(Markdown(result.report))
    cost = result.cost_usd
    console.rule()
    console.print(
        f"[dim]Tokens: {result.usage.total_input:,} in / {result.usage.output_tokens:,} out"
        + (f" · approx. cost US$ {cost:.4f}" if cost is not None else "")
        + "[/dim]"
    )
    if args.out:
        args.out.write_text(result.report, encoding="utf-8")
        console.print(f"Saved to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
