"""Desktop version: local settings, key endpoints and launcher helpers (no network, no browser)."""

import json
import os

import pytest
from fastapi.testclient import TestClient
from test_server import FakeAgent

from research_agent import desktop
from research_agent.local_settings import LocalSettings
from research_agent.server import create_app


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "VOYAGE_API_KEY", "MMF_API_KEY", "THINGIVERSE_TOKEN", "LOCAL_MODE"):
        monkeypatch.delenv(var, raising=False)


def local_app(tmp_path, checker=lambda k: (True, "Key works.")):
    settings = LocalSettings(tmp_path / "settings.json")
    app = create_app(agent_factory=FakeAgent, local_settings=settings, key_checker=checker, web_dir=tmp_path)
    return TestClient(app), settings, {"Authorization": f"Bearer {settings.token}"}


def test_settings_token_is_created_once(tmp_path):
    s = LocalSettings(tmp_path / "settings.json")
    token = s.token
    assert len(token) > 30
    assert LocalSettings(tmp_path / "settings.json").token == token


def test_update_keys_sets_and_removes_env(tmp_path):
    s = LocalSettings(tmp_path / "settings.json")
    s.update_keys({"anthropic_api_key": " sk-ant-abc123 ", "unknown": "x"})
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-abc123"
    assert s.key_status()["anthropic_api_key"] == {"set": True, "hint": "…c123"}
    assert "unknown" not in json.loads((tmp_path / "settings.json").read_text())["keys"]
    s.update_keys({"anthropic_api_key": ""})
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_corrupt_settings_file_starts_fresh(tmp_path):
    (tmp_path / "settings.json").write_text("{not json")
    assert LocalSettings(tmp_path / "settings.json").data == {}


def test_local_mode_signs_in_with_token_and_reports_missing_key(tmp_path):
    c, _, auth = local_app(tmp_path)
    assert c.get("/api/config").json()["local"] is True
    assert c.get("/api/me", headers={"Authorization": "Bearer nope"}).status_code == 401
    me = c.get("/api/me", headers=auth).json()
    assert me["local"] is True and me["needs_key"] is True
    res = c.post("/api/research", json={"question": "hello there"}, headers=auth)
    assert res.status_code == 400 and "API key" in res.json()["detail"]


def test_saving_a_key_unlocks_the_agents(tmp_path):
    c, _, auth = local_app(tmp_path)
    res = c.post("/api/local/keys", json={"anthropic_api_key": "sk-ant-good1234"}, headers=auth).json()
    assert res["ok"] and res["checked"] and res["keys"]["anthropic_api_key"]["hint"] == "…1234"
    assert c.get("/api/me", headers=auth).json()["needs_key"] is False
    assert c.post("/api/research", json={"question": "hello there"}, headers=auth).status_code == 200
    # the key is never sent back whole
    assert "sk-ant-good1234" not in c.get("/api/local/keys", headers=auth).text


def test_rejected_key_is_not_saved(tmp_path):
    c, settings, auth = local_app(tmp_path, checker=lambda k: (False, "Anthropic rejected this key."))
    res = c.post("/api/local/keys", json={"anthropic_api_key": "sk-ant-bad"}, headers=auth)
    assert res.status_code == 400 and "rejected" in res.json()["detail"]
    assert not settings.key_status()["anthropic_api_key"]["set"]


def test_offline_check_still_saves(tmp_path):
    c, settings, auth = local_app(tmp_path, checker=lambda k: (None, "Saved, but couldn't reach Anthropic."))
    res = c.post("/api/local/keys", json={"anthropic_api_key": "sk-ant-x"}, headers=auth).json()
    assert res["ok"] and not res["checked"]
    assert settings.key_status()["anthropic_api_key"]["set"]


def test_optional_keys_and_removal(tmp_path):
    c, _, auth = local_app(tmp_path)
    c.post("/api/local/keys", json={"mmf_api_key": "mmf-1111"}, headers=auth)
    assert os.environ["MMF_API_KEY"] == "mmf-1111"
    c.post("/api/local/keys", json={"mmf_api_key": ""}, headers=auth)
    assert "MMF_API_KEY" not in os.environ


def test_heartbeat_updates_last_seen(tmp_path):
    c, _, auth = local_app(tmp_path)
    c.app.state.last_seen = 0
    assert c.post("/api/local/heartbeat", headers=auth).json() == {"ok": True}
    assert c.app.state.last_seen > 0


def test_key_endpoints_absent_on_the_hosted_server(tmp_path):
    c = TestClient(create_app(agent_factory=FakeAgent, password="secret", web_dir=tmp_path))
    auth = {"Authorization": "Bearer secret"}
    assert c.get("/api/config").json()["local"] is False
    assert c.post("/api/local/keys", json={"anthropic_api_key": "x"}, headers=auth).status_code in {404, 405}


def test_launcher_helpers(tmp_path, monkeypatch):
    assert (desktop.bundle_root() / "web" / "index.html").is_file()
    port = desktop.free_port()
    assert desktop.port_free(port)
    assert desktop.already_running(port) is False
    saved = dict(os.environ)
    try:
        os.environ["DEMO_PASSWORD"] = "x"
        desktop.configure_env(tmp_path, desktop.bundle_root())
        assert os.environ["LOCAL_MODE"] == "1" and "DEMO_PASSWORD" not in os.environ
        assert os.environ["LOCAL_SETTINGS"].endswith("settings.json")
    finally:
        os.environ.clear()
        os.environ.update(saved)


# ---------- Ollama ----------

def test_puller_tracks_progress():
    import time

    from research_agent.local_settings import OllamaPuller

    lines = [json.dumps({"status": "pulling manifest"}),
             json.dumps({"status": "downloading", "total": 200, "completed": 50}),
             json.dumps({"status": "downloading", "total": 200, "completed": 200}),
             json.dumps({"status": "success"})]
    p = OllamaPuller("http://x", http_post=lambda model: iter(lines))
    assert p.start("qwen2.5:7b")
    for _ in range(50):
        if not p.busy:
            break
        time.sleep(0.02)
    assert p.state["status"] == "done" and p.state["percent"] == 100


def test_puller_reports_errors():
    from research_agent.local_settings import OllamaPuller

    p = OllamaPuller("http://x", http_post=lambda model: iter([json.dumps({"error": "model not found"})]))
    p.start("nope")
    p._thread.join(2)
    assert p.state["status"] == "error" and "not found" in p.state["error"]


def test_detected_ollama_models_become_the_default_without_key(tmp_path, monkeypatch):
    import research_agent.llm as llm

    monkeypatch.setenv("OLLAMA_AUTODETECT", "1")
    monkeypatch.setattr(llm, "ollama_installed_models", lambda max_age=10.0: ["qwen2.5:7b"])
    c, _, auth = local_app(tmp_path)
    me = c.get("/api/me", headers=auth).json()
    assert "ollama/qwen2.5:7b" in me["models"]
    assert me["needs_key"] is False and me["default_model"] == "ollama/qwen2.5:7b"


def test_ollama_status_and_pull_endpoints(tmp_path, monkeypatch):
    import research_agent.server as server

    monkeypatch.setattr(server, "ollama_installed_models", lambda max_age=10.0: None)
    c, _, auth = local_app(tmp_path)
    st = c.get("/api/local/ollama", headers=auth).json()
    assert st["running"] is False and st["recommended"][0]["name"] == "qwen2.5:7b"
    assert c.post("/api/local/ollama/pull", json={"model": "qwen2.5:7b"}, headers=auth).status_code == 409
    assert c.post("/api/local/ollama/pull", json={"model": "bad name;rm"}, headers=auth).status_code == 422


def test_find_bundled_ollama(tmp_path):
    exe_name = "ollama.exe" if os.name == "nt" else "ollama"
    assert desktop.find_bundled_ollama(tmp_path) is None
    folder = tmp_path / "OLLAMA - free local AI models"
    folder.mkdir()
    (folder / exe_name).write_text("")
    assert desktop.find_bundled_ollama(tmp_path) == folder / exe_name


def test_shutdown_endpoint_and_build_id(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONAI_BUILD", "123")
    c, _, auth = local_app(tmp_path)
    assert c.get("/api/config").json()["build"] == "123"
    assert c.post("/api/local/shutdown").status_code == 401  # needs the private token
    assert c.post("/api/local/shutdown", headers=auth).json() == {"ok": True}
    assert c.app.state.shutdown_requested is True
    assert desktop.build_id(desktop.bundle_root()).isdigit()
