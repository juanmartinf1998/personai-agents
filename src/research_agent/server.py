"""Private server: exposes the agents over HTTP and serves the web app.

Environment variables:
  ANTHROPIC_API_KEY  your Claude API key (required)
  APP_PASSWORD       password to use the app (required)
  DAILY_LIMIT        requests allowed per day (default 30)
  DEFAULT_MODEL      default model (default claude-haiku-5-5)
  WEB_DIR            web app folder (default ./web)
  LOCAL_MODE         1 = desktop version (set by the launcher): no password screen, keys entered in the app
  LOCAL_SETTINGS     settings.json used in LOCAL_MODE

Run: uvicorn research_agent.server:app --reload
"""


import asyncio
import hmac
import json
import os
import re
import threading
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import ResearchAgent
from .finance import (
    CATEGORIES,
    FinanceAgent,
    categorize,
    detect_currency,
    detect_mapping,
    map_columns_with_llm,
    normalize,
    read_table,
)
from .llm import (
    available_models,
    caching_enabled,
    forget_ollama_models,
    is_local,
    local_models,
    make_client,
    ollama_installed_models,
    ollama_url,
    reset_client,
)
from .local_settings import KEY_FIELDS, RECOMMENDED_OLLAMA, LocalSettings, OllamaPuller
from .minis import DEFAULT_SITES, SITES, MiniAgent, MiniSearcher, describe_sites
from .minis.imageproxy import ImageProxy
from .rag import DocStore, RagAgent, get_embedder
from .rag.index import MAX_DOC_BYTES
from .scheduler import DEMO_TTL_S, Scheduler
from .storage import Database, Trace, trace_stats

load_dotenv()

DEFAULT_WEB_DIR = Path(__file__).resolve().parents[2] / "web"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
DEMO_MODEL = "claude-haiku-5-5"
SAMPLE_DOC = "crypt-guide.pdf"


class PullIn(BaseModel):
    model: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,79}$")


class KeysIn(BaseModel):
    """API keys sent from the desktop app's Settings. A field left out is not changed; "" removes it."""
    anthropic_api_key: str | None = Field(default=None, max_length=400)
    voyage_api_key: str | None = Field(default=None, max_length=400)
    mmf_api_key: str | None = Field(default=None, max_length=400)
    thingiverse_token: str | None = Field(default=None, max_length=400)


def check_anthropic_key(key: str) -> tuple[bool | None, str]:
    """Checks a Claude API key without spending tokens (lists models). None = couldn't tell (offline)."""
    import anthropic

    try:
        anthropic.Anthropic(api_key=key, timeout=15, max_retries=1).models.list(limit=1)
        return True, "Key works."
    except anthropic.AuthenticationError:
        return False, "Anthropic rejected this key. Check that you copied all of it."
    except anthropic.PermissionDeniedError:
        return False, "This key doesn't have permission to use the API."
    except Exception:  # offline, proxy, etc.: save it and let the first request tell
        return None, "Saved, but couldn't reach Anthropic to check it. Check your internet connection."


MemoryList = Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=30)]


Language = Literal["English", "Spanish", "Portuguese", "French", "Italian", "German"]


class AgentOptions(BaseModel):
    """Options every agent request accepts."""
    language: Language | None = None  # force the reply language; None = the language of the question
    improve: bool = False  # rewrite the question with the prompt enhancer before starting


class ResearchRequest(AgentOptions):
    question: str = Field(min_length=3, max_length=1000)
    model: str | None = None
    memory: MemoryList | None = None
    max_steps: int = Field(default=12, ge=3, le=20)


class Transaction(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    description: str = Field(max_length=300)
    amount: float
    category: str | None = Field(default=None, max_length=60)


class PreviousTurn(BaseModel):
    question: str = Field(max_length=1000)
    answer: str = Field(max_length=6000)


class FinanceRequest(AgentOptions):
    question: str = Field(min_length=3, max_length=1000)
    transactions: list[Transaction] = Field(min_length=1, max_length=20_000)
    previous: list[PreviousTurn] = Field(default_factory=list, max_length=5)
    model: str | None = None
    memory: MemoryList | None = None
    allow_web: bool = True
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class MinisRequest(AgentOptions):
    question: str = Field(min_length=2, max_length=600)
    sites: list[str] = Field(default_factory=list, max_length=10)
    prefs: dict[str, str | bool | None] = Field(default_factory=dict, max_length=10)
    model: str | None = None
    memory: MemoryList | None = None
    allow_web: bool = False


class DocsRequest(AgentOptions):
    question: str = Field(min_length=2, max_length=1000)
    model: str | None = None
    memory: MemoryList | None = None
    doc_ids: list[str] = Field(default_factory=list, max_length=30)


class TaskRequest(BaseModel):
    kind: str
    title: str = Field(min_length=2, max_length=120)
    every_hours: int = Field(ge=1, le=24 * 30)
    query: str | None = Field(default=None, max_length=200)
    sites: list[str] = Field(default_factory=list, max_length=10)
    question: str | None = Field(default=None, max_length=600)
    model: str | None = None


class DailyCounter:
    """Counts requests per day to cap spending if something goes wrong."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.day = date.today()
        self.count = 0
        self.lock = threading.Lock()

    def take(self) -> bool:
        with self.lock:
            today = date.today()
            if today != self.day:
                self.day, self.count = today, 0
            if self.count >= self.limit:
                return False
            self.count += 1
            return True

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.count) if self.day == date.today() else self.limit


def _jsonable(data: dict[str, Any]) -> dict[str, Any]:
    out = dict(data)
    if "usage" in out:
        u = out["usage"]
        out["usage"] = u.as_dict() if hasattr(u, "as_dict") else {"input_tokens": u.input_tokens,
                                                                   "output_tokens": u.output_tokens}
    return out


@dataclass
class User:
    role: str  # "owner" (you) or "demo" (test user)
    password: str
    counter: DailyCounter
    models: list[str]


def create_app(
    agent_factory: Callable[..., Any] = ResearchAgent,
    finance_agent_factory: Callable[..., Any] = FinanceAgent,
    client_factory: Callable[[], Any] = make_client,
    minis_agent_factory: Callable[..., Any] = MiniAgent,
    minis_searcher: Any = None,
    password: str | None = None,
    daily_limit: int | None = None,
    web_dir: Path | None = None,
    demo_password: str | None = None,
    demo_daily_limit: int | None = None,
    demo_public: bool | None = None,
    rag_agent_factory: Callable[..., Any] = RagAgent,
    db: Database | None = None,
    embedder: Any = "auto",
    start_scheduler: bool | None = None,
    evals_dir: Path | None = None,
    local_settings: LocalSettings | None = None,
    key_checker: Callable[[str], tuple[bool | None, str]] = check_anthropic_key,
    image_proxy: ImageProxy | None = None,
) -> FastAPI:
    if local_settings is None and os.environ.get("LOCAL_MODE", "").lower() in {"1", "true", "yes"}:
        local_settings = LocalSettings(Path(os.environ.get("LOCAL_SETTINGS", "settings.json")))
    local = local_settings is not None
    if local:
        local_settings.apply_to_env()
        password = password or local_settings.token
    password = password if password is not None else os.environ.get("APP_PASSWORD", "")
    if not password:
        raise RuntimeError("Set APP_PASSWORD in the environment or in .env")
    default_model = os.environ.get("DEFAULT_MODEL", "claude-haiku-5-5")
    users = [User("owner", password, DailyCounter(daily_limit or int(os.environ.get("DAILY_LIMIT", "30"))),
                  available_models())]
    db = db or Database()
    docs = DocStore(db, get_embedder() if embedder == "auto" else embedder)
    evals_dir = evals_dir or Path(os.environ.get("EVALS_DIR", DEFAULT_WEB_DIR.parent / "evals"))

    # Test user: optional, with its own quota and only the cheapest model.
    demo_password = demo_password if demo_password is not None else os.environ.get("DEMO_PASSWORD", "")
    if demo_password:
        if hmac.compare_digest(demo_password.encode(), password.encode()):
            raise RuntimeError("DEMO_PASSWORD must be different from APP_PASSWORD")
        limit = demo_daily_limit or int(os.environ.get("DEMO_DAILY_LIMIT", "10"))
        users.append(User("demo", demo_password, DailyCounter(limit), [DEMO_MODEL]))
    if demo_public is None:
        demo_public = os.environ.get("DEMO_PUBLIC", "false").lower() in {"1", "true", "yes"}

    busy = threading.Semaphore(2)  # at most 2 tasks at a time
    web_dir = web_dir or Path(os.environ.get("WEB_DIR", DEFAULT_WEB_DIR))

    app = FastAPI(title="PersonAI Agents", docs_url=None, redoc_url=None)

    def check_auth(authorization: str = Header(default="")) -> User:
        token = authorization.removeprefix("Bearer ").strip().encode()
        match = None
        for user in users:  # compare against all of them so timing leaks nothing
            if hmac.compare_digest(token, user.password.encode()):
                match = user
        if match is None:
            time.sleep(0.5)  # slows down password guessing
            raise HTTPException(status_code=401, detail="Wrong password")
        return match

    Auth = Annotated[User, Depends(check_auth)]

    def refresh_models(user: User) -> None:
        """Desktop: Ollama models can appear or disappear while the app runs."""
        if local and user.role == "owner":
            user.models = available_models()

    def default_for(user: User) -> str:
        if local and not os.environ.get("ANTHROPIC_API_KEY"):
            ollama = [m for m in user.models if is_local(m)]
            if ollama:
                return ollama[0]  # no Claude key yet: start with a free local model
        return default_model if default_model in user.models else user.models[0]

    def model_for(user: User, requested: str | None, need_key: bool = True) -> str:
        refresh_models(user)
        model = requested or default_for(user)
        if model not in user.models:
            raise HTTPException(status_code=400, detail=f"Model not allowed: {model}")
        if need_key and local and not is_local(model) and not os.environ.get("ANTHROPIC_API_KEY"):
            raise HTTPException(status_code=400, detail="Add your Claude API key in Settings (⚙️) first.")
        return model

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        """Public data for the sign-in screen."""
        demo = next((u for u in users if u.role == "demo"), None)
        return {
            "demo_enabled": demo is not None,
            "demo_password": demo.password if (demo and demo_public) else None,
            "local": local,
            "build": os.environ.get("PERSONAI_BUILD", "") if local else "",
        }

    def workspace_for(user: User, x_workspace: str) -> str:
        """Server data space: "owner" for you; one per device for the demo user."""
        if user.role == "owner":
            return "owner"
        if not re.fullmatch(r"[a-zA-Z0-9-]{8,40}", x_workspace or ""):
            raise HTTPException(status_code=400, detail="Missing device identifier.")
        return f"demo:{x_workspace}"

    def workspace_dep(user: Auth, x_workspace: str = Header(default="")) -> str:
        return workspace_for(user, x_workspace)

    Workspace = Annotated[str, Depends(workspace_dep)]

    def owner_only(user: Auth) -> User:
        if user.role != "owner":
            raise HTTPException(status_code=403, detail="Only available to the app owner.")
        return user

    Owner = Annotated[User, Depends(owner_only)]

    @app.get("/api/me")
    def me(user: Auth) -> dict[str, Any]:
        refresh_models(user)
        return {
            "role": user.role,
            "remaining_today": user.counter.remaining,
            "daily_limit": user.counter.limit,
            "models": user.models,
            "default_model": model_for(user, None, need_key=False),
            "unread": scheduler.unread("owner") if user.role == "owner" else 0,
            "rag_mode": docs.mode,
            "caching": caching_enabled(),
            "local": local,
            "needs_key": local and not os.environ.get("ANTHROPIC_API_KEY") and not local_models(),
        }

    def stream_agent(
        run: Callable[[Callable[[str, dict[str, Any]], None]], dict[str, Any]],
        agent: str = "", user: User | None = None, model: str = "", question: str = "",
    ) -> StreamingResponse:
        """Runs the agent in another thread, streams its events (SSE) and saves the trace for the dashboard."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        trace = Trace(agent, user.role if user else "", model, question)

        def push(kind: str, data: dict[str, Any]) -> None:
            trace.record(kind, data)
            loop.call_soon_threadsafe(queue.put_nowait, {"type": kind, **_jsonable(data)})

        def worker() -> None:
            report = None
            try:
                report = run(push)
                push("report", report)
            except Exception as exc:  # reported to the client instead of cutting the stream
                push("error", {"message": f"{type(exc).__name__}: {exc}"})
            finally:
                busy.release()
                try:
                    trace.save(db, report)
                except Exception:  # tracing must never break the response
                    pass
                loop.call_soon_threadsafe(queue.put_nowait, None)

        threading.Thread(target=worker, daemon=True).start()

        async def stream() -> AsyncIterator[str]:
            yield ": start\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": still working\n\n"  # keeps proxies from closing the connection
                    continue
                if event is None:
                    break
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def reserve(user: User) -> None:
        """Reserves a slot: the user's daily quota and at most 2 tasks at a time."""
        if not busy.acquire(blocking=False):
            raise HTTPException(status_code=429, detail="Other tasks are running. Try again in a moment.")
        if not user.counter.take():
            busy.release()
            detail = "You reached the daily request limit."
            if user.role == "demo":
                detail = f"The demo allows {user.counter.limit} requests per day. Come back tomorrow."
            raise HTTPException(status_code=429, detail=detail)

    def configure(agent: Any, req: AgentOptions) -> Any:
        agent.reply_language = req.language
        agent.enhance = req.improve
        return agent

    def summary(result: Any, model: str) -> dict[str, Any]:
        return {
            "report": result.report,
            "model": model,
            "input_tokens": result.usage.input_tokens,
            "output_tokens": result.usage.output_tokens,
            "cache_read_tokens": getattr(result.usage, "cache_read_input_tokens", 0),
            "cache_write_tokens": getattr(result.usage, "cache_creation_input_tokens", 0),
            "cost_usd": result.cost_usd,
            "actions": len(result.steps),
            "charts": result.charts,
            **result.extra,
        }

    @app.post("/api/research")
    async def research(req: ResearchRequest, user: Auth) -> StreamingResponse:
        model = model_for(user, req.model)
        reserve(user)

        def run(push: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            kwargs: dict[str, Any] = {"model": model, "max_steps": req.max_steps}
            if req.memory is not None:
                kwargs["memory"] = req.memory
            agent = configure(agent_factory(**kwargs), req)
            return summary(agent.run(req.question, on_event=push), model)

        return stream_agent(run, "research", user, model, req.question)

    # ---------- Finance ----------

    @app.post("/api/finance/import")
    def finance_import(
        user: Auth, file: Annotated[UploadFile, File()], use_ai: Annotated[bool, Form()] = True
    ) -> dict[str, Any]:
        model = model_for(user, None, need_key=False)
        if local and not is_local(model) and not os.environ.get("ANTHROPIC_API_KEY"):
            use_ai = False  # no key yet: import with the built-in rules only
        data = file.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="The file is larger than 5 MB.")
        try:
            df = read_table(file.filename or "statement.csv", data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not read the file: {exc}") from exc

        mapping = detect_mapping(list(df.columns))
        usage = {"input_tokens": 0, "output_tokens": 0}
        client = None
        if use_ai:
            reserve(user)  # AI categorization counts as one request
            busy.release()  # short synchronous call: doesn't hold a concurrency slot
            client = client_factory() if not is_local(model) else make_client(model)
        try:
            if not mapping.complete and client is not None:
                mapping, u = map_columns_with_llm(client, model, df)
                usage["input_tokens"] += u.input_tokens
                usage["output_tokens"] += u.output_tokens
            result = normalize(df, mapping)
        except ValueError as exc:
            cols = ", ".join(map(str, df.columns))
            raise HTTPException(status_code=400, detail=f"{exc} Columns found: {cols}") from exc
        u = categorize(result.transactions, client=client, model=model)
        usage["input_tokens"] += u["input_tokens"]
        usage["output_tokens"] += u["output_tokens"]
        currency, currency_reason = detect_currency(
            [file.filename or "", *map(str, df.columns), *(str(v) for v in df.attrs.get("title_rows", [])),
             *(t["description"] for t in result.transactions[:400])])
        return {
            "currency": currency,
            "currency_reason": currency_reason,
            "transactions": result.transactions,
            "mapping": result.mapping.as_dict(),
            "warnings": result.warnings,
            "usage": usage,
            "categories": CATEGORIES,
        }

    @app.post("/api/finance/ask")
    async def finance_ask(req: FinanceRequest, user: Auth) -> StreamingResponse:
        model = model_for(user, req.model)
        reserve(user)
        question = req.question
        if req.previous:
            context = "\n\n".join(f"Question: {p.question}\nAnswer: {p.answer[:1500]}" for p in req.previous[-3:])
            question = f"Previous conversation (for context):\n{context}\n\nCurrent question: {req.question}"
        transactions = [t.model_dump() for t in req.transactions]

        def run(push: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            kwargs: dict[str, Any] = {"transactions": transactions, "model": model}
            if req.currency:
                kwargs["currency"] = req.currency
            if req.memory is not None:
                kwargs["memory"] = req.memory
            if req.allow_web:
                kwargs["research_factory"] = agent_factory
            agent = configure(finance_agent_factory(**kwargs), req)
            return summary(agent.run(question, on_event=push), model)

        return stream_agent(run, "finance", user, model, req.question)

    # ---------- 3D miniatures ----------

    searcher = minis_searcher or MiniSearcher()  # shared, so the cache helps everyone
    # Stable key (derived from the password) so pictures saved in "My list" keep working after a restart.
    images = image_proxy or ImageProxy(hmac.new(password.encode(), b"image-proxy", "sha256").digest())

    @app.get("/api/img")
    def proxied_image(u: str, s: str) -> Response:
        """Miniature pictures, fetched by the server (see minis/imageproxy.py). Signed URLs only."""
        if len(u) > 2000 or not images.valid(u, s):
            raise HTTPException(status_code=403, detail="Invalid image link.")
        got = images.fetch(u)
        if got is None:
            raise HTTPException(status_code=404, detail="Image not available.")
        data, kind = got
        return Response(data, media_type=kind, headers={"Cache-Control": "private, max-age=86400",
                                                         "X-Content-Type-Options": "nosniff"})

    def cleanup_demo() -> None:
        old = time.time() - DEMO_TTL_S
        for row in db.query("SELECT DISTINCT workspace FROM rag_docs WHERE workspace LIKE 'demo:%' AND ts < ?",
                            (old,)):
            docs.delete_workspace(row["workspace"])

    scheduler = Scheduler(db, searcher, agent_factory, can_spend=users[0].counter.take,
                          default_model=default_model, on_tick=cleanup_demo)
    if start_scheduler if start_scheduler is not None else os.environ.get("SCHEDULER", "1") not in {"0", "false"}:
        scheduler.start()
    app.state.scheduler = scheduler
    app.state.db = db

    @app.get("/api/minis/sites")
    def minis_sites(user: Auth) -> list[dict[str, Any]]:
        return describe_sites()

    @app.post("/api/minis/search")
    async def minis_search(req: MinisRequest, user: Auth) -> StreamingResponse:
        model = model_for(user, req.model)
        sites = [s for s in req.sites if s in SITES] or DEFAULT_SITES
        prefs = {k[:30]: (str(v)[:80] if isinstance(v, str) else v) for k, v in req.prefs.items()}
        reserve(user)

        def run(push: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            kwargs: dict[str, Any] = {"sites": sites, "prefs": prefs, "searcher": searcher, "model": model}
            if req.memory is not None:
                kwargs["memory"] = req.memory
            if req.allow_web:
                kwargs["research_factory"] = agent_factory
            agent = configure(minis_agent_factory(**kwargs), req)
            return images.rewrite(summary(agent.run(req.question, on_event=push), model))

        return stream_agent(run, "minis", user, model, req.question)

    # ---------- Documents (RAG) ----------

    @app.get("/api/docs")
    def docs_list(ws: Workspace) -> dict[str, Any]:
        return {"docs": docs.list(ws), "mode": docs.mode}

    @app.post("/api/docs")
    def docs_upload(ws: Workspace, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
        data = file.file.read(MAX_DOC_BYTES + 1)
        try:
            return docs.add(ws, file.filename or "document.txt", data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not process the file: {exc}") from exc

    @app.post("/api/docs/sample")
    def docs_sample(ws: Workspace) -> dict[str, Any]:
        sample = web_dir / "samples" / SAMPLE_DOC
        if not sample.exists():
            raise HTTPException(status_code=404, detail="The sample document is missing.")
        existing = next((d for d in docs.list(ws) if d["name"] == SAMPLE_DOC), None)
        return existing or docs.add(ws, SAMPLE_DOC, sample.read_bytes())

    @app.delete("/api/docs/{doc_id}")
    def docs_delete(ws: Workspace, doc_id: str) -> dict[str, bool]:
        return {"deleted": docs.delete(ws, doc_id)}

    @app.post("/api/docs/ask")
    async def docs_ask(req: DocsRequest, user: Auth, ws: Workspace) -> StreamingResponse:
        model = model_for(user, req.model)
        if not docs.list(ws):
            raise HTTPException(status_code=400, detail="Upload at least one document first.")
        reserve(user)

        def run(push: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            agent = configure(rag_agent_factory(store=docs, workspace=ws, model=model, memory=req.memory,
                                                doc_ids=req.doc_ids or None), req)
            return summary(agent.run(req.question, on_event=push), model)

        return stream_agent(run, "docs", user, model, req.question)

    # ---------- Dashboard: traces, metrics and evals (owner only) ----------

    @app.get("/api/stats")
    def stats(user: Owner, days: int = 30) -> dict[str, Any]:
        return trace_stats(db, max(1, min(days, 365)))

    @app.get("/api/traces")
    def traces(user: Owner, limit: int = 50, agent: str | None = None) -> list[dict[str, Any]]:
        sql = ("SELECT id, ts, role, agent, model, question, status, duration_ms, llm_calls, tool_calls, "
               "input_tokens, output_tokens, cache_read, cache_write, cost_usd, error FROM traces")
        params: list[Any] = []
        if agent:
            sql += " WHERE agent=?"
            params.append(agent)
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(max(1, min(limit, 200)))
        return db.query(sql, params)

    @app.get("/api/traces/{trace_id}")
    def trace_detail(user: Owner, trace_id: str) -> dict[str, Any]:
        row = db.one("SELECT * FROM traces WHERE id=?", (trace_id,))
        if not row:
            raise HTTPException(status_code=404, detail="Trace not found.")
        row["spans"] = json.loads(row["spans"] or "[]")
        return row

    @app.get("/api/evals")
    def evals_results(user: Owner) -> list[dict[str, Any]]:
        out = []
        for path in sorted((evals_dir / "results").glob("*.json"), reverse=True)[:12]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                out.append({"file": path.name, **{k: data.get(k) for k in ("started", "model", "summary")}})
            except (OSError, json.JSONDecodeError):
                continue
        return out

    # ---------- Scheduled tasks and inbox (owner only) ----------

    @app.get("/api/tasks")
    def tasks_list(user: Owner) -> list[dict[str, Any]]:
        return scheduler.list("owner")

    @app.post("/api/tasks")
    def tasks_create(user: Owner, req: TaskRequest) -> dict[str, Any]:
        if req.kind == "minis_watch":
            if not req.query:
                raise HTTPException(status_code=400, detail="Missing the search to watch.")
            params: dict[str, Any] = {"query": req.query, "sites": [s for s in req.sites if s in SITES] or
                                      DEFAULT_SITES}
        elif req.kind == "research_digest":
            if not req.question:
                raise HTTPException(status_code=400, detail="Missing the topic to research.")
            params = {"question": req.question, "model": model_for(user, req.model)}
        else:
            raise HTTPException(status_code=400, detail="Unknown task kind.")
        try:
            task = scheduler.create("owner", req.kind, req.title, params, req.every_hours)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        threading.Thread(target=scheduler.run_task, args=(task["id"],), daemon=True).start()  # first run
        return task

    @app.patch("/api/tasks/{task_id}")
    def tasks_toggle(user: Owner, task_id: str, enabled: bool) -> dict[str, Any]:
        scheduler.update("owner", task_id, enabled)
        return scheduler.get("owner", task_id) or {}

    @app.post("/api/tasks/{task_id}/run")
    def tasks_run(user: Owner, task_id: str) -> dict[str, str]:
        if not scheduler.get("owner", task_id):
            raise HTTPException(status_code=404, detail="Task not found.")
        return {"status": scheduler.run_task(task_id)}

    @app.delete("/api/tasks/{task_id}")
    def tasks_delete(user: Owner, task_id: str) -> dict[str, bool]:
        scheduler.delete("owner", task_id)
        return {"deleted": True}

    @app.get("/api/inbox")
    def inbox(user: Owner) -> dict[str, Any]:
        return images.rewrite({"items": scheduler.inbox("owner"), "unread": scheduler.unread("owner")})

    @app.post("/api/inbox/read")
    def inbox_read(user: Owner, ids: list[str] | None = None) -> dict[str, int]:
        scheduler.mark_read("owner", ids)
        return {"unread": scheduler.unread("owner")}

    # ---------- Desktop version: keys and heartbeat ----------
    app.state.last_seen = time.time()
    if local:
        @app.get("/api/local/keys")
        def local_keys(user: Owner) -> dict[str, Any]:
            return {"keys": local_settings.key_status(), "data_dir": str(local_settings.path.parent)}

        @app.post("/api/local/keys")
        def local_keys_save(user: Owner, body: KeysIn) -> dict[str, Any]:
            values = {f: getattr(body, f) for f in body.model_fields_set if f in KEY_FIELDS}
            ok, message = True, "Saved."
            new_key = (values.get("anthropic_api_key") or "").strip()
            if new_key:
                ok, message = key_checker(new_key)
                if ok is False:
                    raise HTTPException(status_code=400, detail=message)
            local_settings.update_keys(values)
            reset_client()
            return {"ok": ok is not False, "checked": ok is True, "message": message,
                    "keys": local_settings.key_status()}

        puller = OllamaPuller(ollama_url())

        @app.get("/api/local/ollama")
        def ollama_status(user: Owner) -> dict[str, Any]:
            installed = ollama_installed_models(max_age=0 if puller.busy else 3)
            return {
                "running": installed is not None,
                "models": installed or [],
                "bundled_dir": os.environ.get("PERSONAI_OLLAMA_DIR", ""),
                "recommended": RECOMMENDED_OLLAMA,
                "pull": {**puller.state, "busy": puller.busy},
            }

        @app.post("/api/local/ollama/pull")
        def ollama_pull(user: Owner, body: PullIn) -> dict[str, Any]:
            if ollama_installed_models(max_age=0) is None:
                raise HTTPException(status_code=409, detail="Ollama isn't running.")
            if not puller.start(body.model):
                raise HTTPException(status_code=409, detail="A download is already in progress.")
            forget_ollama_models()
            return {"ok": True}

        @app.post("/api/local/shutdown")
        def shutdown(user: Owner) -> dict[str, bool]:
            """Used by the launcher of a newer version to close this one."""
            app.state.shutdown_requested = True
            return {"ok": True}

        @app.post("/api/local/heartbeat")
        def heartbeat(user: Owner) -> dict[str, bool]:
            app.state.last_seen = time.time()
            return {"ok": True}

    if web_dir.is_dir():
        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(web_dir / "index.html")

        app.mount("/", StaticFiles(directory=web_dir), name="web")

    return app


def _app_or_error() -> FastAPI:
    try:
        return create_app()
    except RuntimeError as exc:  # lets the module be imported (e.g. in tests) without a password set
        message = str(exc)
        err = FastAPI()

        @err.get("/{path:path}")
        def missing(path: str) -> dict[str, str]:
            raise HTTPException(status_code=500, detail=message)

        return err


app = _app_or_error()
