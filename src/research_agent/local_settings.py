"""Settings for the desktop (local) version: API keys and the app's private sign-in token.

The desktop launcher runs the server on this computer only (127.0.0.1). Instead of a .env file and a
password, everything lives in one JSON file in the user's data folder, and keys are entered from the
app's own Settings screen. The file never leaves the computer.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any

# Keys the user can enter from the app: JSON field -> environment variable the agents read.
KEY_FIELDS: dict[str, str] = {
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "voyage_api_key": "VOYAGE_API_KEY",
    "mmf_api_key": "MMF_API_KEY",
    "thingiverse_token": "THINGIVERSE_TOKEN",
}

_lock = threading.Lock()


def default_data_dir() -> Path:
    """Per-user data folder: %LOCALAPPDATA%\\PersonAI Agents on Windows, ~/.personai-agents elsewhere."""
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "PersonAI Agents"
    return Path.home() / ".personai-agents"


class LocalSettings:
    """Reads and writes settings.json; applies the saved keys to the environment."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.data: dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self.data, dict):
                self.data = {}
        except (OSError, ValueError):
            self.data = {}

    def save(self) -> None:
        with _lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    @property
    def token(self) -> str:
        """Random secret the launcher uses to sign the app in. Created on first run."""
        if not self.data.get("token"):
            self.data["token"] = secrets.token_urlsafe(32)
            self.save()
        return self.data["token"]

    def apply_to_env(self) -> None:
        for field, env in KEY_FIELDS.items():
            value = (self.data.get("keys") or {}).get(field)
            if value:
                os.environ[env] = value
            else:
                os.environ.pop(env, None)

    def update_keys(self, values: dict[str, str | None]) -> None:
        """Sets the given keys. A non-empty value saves it; None or "" removes it."""
        keys = dict(self.data.get("keys") or {})
        for field, value in values.items():
            if field not in KEY_FIELDS:
                continue
            value = (value or "").strip()
            if value:
                keys[field] = value
            else:
                keys.pop(field, None)
        self.data["keys"] = keys
        self.save()
        self.apply_to_env()

    def key_status(self) -> dict[str, dict[str, Any]]:
        """Which keys are set, with only the last 4 characters shown."""
        keys = self.data.get("keys") or {}
        return {
            field: {"set": bool(keys.get(field)), "hint": f"…{keys[field][-4:]}" if keys.get(field) else ""}
            for field in KEY_FIELDS
        }


# ---------- Free local models (Ollama) ----------

# Models offered with a one-click download. Picked because they handle tool calls well and fit in 8 GB of VRAM.
RECOMMENDED_OLLAMA = [
    {"name": "qwen2.5:7b", "label": "Qwen 2.5 7B", "size": "4.7 GB",
     "note": "Recommended: best at using the agents' tools"},
    {"name": "llama3.1:8b", "label": "Llama 3.1 8B", "size": "4.9 GB", "note": "Good alternative"},
]


class OllamaPuller:
    """Downloads a model through the local Ollama API in the background and keeps its progress."""

    def __init__(self, base_url: str, http_post: Any = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._post = http_post
        self.state: dict[str, Any] = {"model": "", "status": "idle", "percent": 0, "error": ""}
        self._thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, model: str) -> bool:
        if self.busy:
            return False
        self.state = {"model": model, "status": "starting", "percent": 0, "error": ""}
        self._thread = threading.Thread(target=self._run, args=(model,), name="ollama-pull", daemon=True)
        self._thread.start()
        return True

    def _lines(self, model: str):
        if self._post:  # tests
            yield from self._post(model)
            return
        import httpx

        with httpx.stream("POST", f"{self.base_url}/api/pull", json={"model": model, "stream": True},
                          timeout=httpx.Timeout(30, read=600)) as resp:
            resp.raise_for_status()
            yield from resp.iter_lines()

    def _run(self, model: str) -> None:
        try:
            for line in self._lines(model):
                if not line:
                    continue
                event = json.loads(line)
                if event.get("error"):
                    raise RuntimeError(event["error"])
                status = event.get("status", "")
                total, done = event.get("total"), event.get("completed")
                percent = round(done * 100 / total) if total and done else self.state["percent"]
                self.state.update(status=status, percent=percent)
            self.state.update(status="done", percent=100)
        except Exception as exc:  # shown in Settings
            self.state.update(status="error", error=str(exc)[:300])
