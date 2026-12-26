"""Desktop launcher: double-click and the app opens, no commands.

What it does:
  1. Keeps its data (settings, database, documents, logs) in the user's data folder.
  2. Starts the server on this computer only (127.0.0.1), signed in with a random private token.
  3. Opens the app in its own window (Microsoft Edge or Chrome in "app" mode; the default browser if
     neither is found).
  4. Stops the server when the window is closed.
  5. Free local models: if an "OLLAMA…" folder with ollama.exe sits next to the app, starts that Ollama too
     (models are kept inside that folder) and stops it at the end. An Ollama you installed yourself also works.

If the app is already running, a second double-click just opens another window.
Windows installer: see packaging/windows. Also runs on macOS/Linux: `personai-agents`.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP_NAME = "PersonAI Agents"
DEFAULT_PORT = 8765
OLLAMA_PORT = 11434
IDLE_LIMIT_S = 90  # browser fallback: stop when the page has sent no heartbeat for this long

log = logging.getLogger("personai.desktop")


# ---------- Paths ----------

def bundle_root() -> Path:
    """Folder with web/, evals/ and examples/: next to the package in a source checkout or the bundle."""
    here = Path(__file__).resolve()
    for candidate in (here.parents[2], here.parent / "_app", Path(sys.prefix).parent / "app"):
        if (candidate / "web" / "index.html").is_file():
            return candidate
    return here.parents[2]


def setup_logging(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    log_file = data_dir / "personai.log"
    try:  # keep the log small: start over when it passes 1 MB
        if log_file.stat().st_size > 1_000_000:
            log_file.unlink()
    except OSError:
        pass
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8")],
    )
    # pythonw.exe (no console) has no stdout/stderr: send stray prints to the log instead of crashing.
    if sys.stdout is None or sys.stderr is None:
        stream = open(log_file, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - lives for the whole run
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream


# ---------- Server ----------

def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if sys.platform != "win32":  # like the server: a just-closed port (TIME_WAIT) counts as free
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get_json(url: str, timeout: float = 2.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as res:
            return json.loads(res.read().decode("utf-8"))
    except Exception:
        return None


def build_id(root: Path) -> str:
    """Changes whenever the app's files change (an update): newest modification time of code and web app."""
    newest = 0.0
    for folder, pattern in ((Path(__file__).parent, "**/*.py"), (root / "web", "*.*")):
        for f in folder.glob(pattern):
            try:
                newest = max(newest, f.stat().st_mtime)
            except OSError:
                pass
    return str(int(newest))


def running_build(port: int) -> str | None:
    """The build of our app answering on this port (local mode), "" if it's an old one, None if none."""
    cfg = get_json(f"http://127.0.0.1:{port}/api/config")
    if not (cfg and cfg.get("local")):
        return None
    return str(cfg.get("build") or "")


def already_running(port: int) -> bool:
    """True if our own app (in local mode) is answering on this port."""
    return running_build(port) is not None


def stop_old_instance(port: int, token: str) -> bool:
    """Asks an outdated copy of the app to close (it answers only to our private token)."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/local/shutdown", method="POST",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        urllib.request.urlopen(req, timeout=3).close()
    except Exception:
        return False
    end = time.time() + 15
    while time.time() < end:
        if running_build(port) is None and port_free(port):
            return True
        time.sleep(0.3)
    return False


def wait_until_up(port: int, timeout: float = 60) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if get_json(f"http://127.0.0.1:{port}/api/health", timeout=1):
            return True
        time.sleep(0.25)
    return False


def configure_env(data_dir: Path, root: Path) -> None:
    os.environ["LOCAL_MODE"] = "1"
    os.environ["PERSONAI_BUILD"] = build_id(root)
    os.environ["LOCAL_SETTINGS"] = str(data_dir / "settings.json")
    os.environ["DATA_DIR"] = str(data_dir / "data")
    os.environ["WEB_DIR"] = str(root / "web")
    os.environ["EVALS_DIR"] = str(root / "evals")
    os.environ.setdefault("DAILY_LIMIT", "500")  # your own key: the limit is only a safety net
    os.environ.pop("DEMO_PASSWORD", None)  # no demo user on the desktop


def start_server(port: int):
    """Starts uvicorn in a background thread and returns (server, app)."""
    import uvicorn

    from .server import create_app

    app = create_app()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False,
                            lifespan="on")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, name="server", daemon=True).start()
    return server, app


# ---------- Ollama (free local models) ----------

def install_dir() -> Path:
    """Folder that holds "PersonAI Agents.exe" (the bundle), or the project folder in a source checkout."""
    bundled = Path(sys.prefix).parent
    return bundled if (bundled / "runtime").is_dir() else bundle_root()


def find_bundled_ollama(base: Path) -> Path | None:
    """An "OLLAMA…" folder next to the app with ollama.exe (or ollama) inside."""
    exe_name = "ollama.exe" if sys.platform == "win32" else "ollama"
    try:
        folders = sorted(p for p in base.iterdir() if p.is_dir() and p.name.lower().startswith("ollama"))
    except OSError:
        return None
    for folder in folders:
        for exe in (folder / exe_name, folder / "bin" / exe_name):
            if exe.is_file():
                return exe
    return None


def start_ollama(data_dir: Path) -> subprocess.Popen | None:
    """Uses an Ollama that's already running, or starts the bundled one. Returns the process we started."""
    os.environ["OLLAMA_AUTODETECT"] = "1"
    os.environ.setdefault("OLLAMA_URL", f"http://127.0.0.1:{OLLAMA_PORT}")
    if get_json(f"http://127.0.0.1:{OLLAMA_PORT}/api/tags") is not None:
        log.info("Using the Ollama that's already running")
        return None
    exe = find_bundled_ollama(install_dir())
    if exe is None:
        return None
    folder = exe.parent if exe.parent.name != "bin" else exe.parent.parent
    os.environ["PERSONAI_OLLAMA_DIR"] = str(folder)
    env = {**os.environ,
           "OLLAMA_HOST": f"127.0.0.1:{OLLAMA_PORT}",
           "OLLAMA_MODELS": str(folder / "models"),  # models stay inside the OLLAMA folder
           "OLLAMA_CONTEXT_LENGTH": os.environ.get("OLLAMA_CONTEXT_LENGTH", "16384")}  # room for web pages
    try:
        out = open(data_dir / "ollama.log", "a", encoding="utf-8")  # noqa: SIM115 - handed to the process
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.Popen([str(exe), "serve"], env=env, stdout=out, stderr=out, creationflags=flags)
    except OSError:
        log.exception("Couldn't start Ollama at %s", exe)
        return None
    log.info("Started the bundled Ollama: %s", exe)
    return proc


def stop(proc: subprocess.Popen | None) -> None:
    if proc is not None and proc.poll() is None:
        if sys.platform == "win32":  # also ends the model runners Ollama started, freeing the GPU
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW, check=False)
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


# ---------- Window ----------

def find_browser() -> str | None:
    """Edge (always on Windows 10/11) or Chrome, for a window without tabs or address bar."""
    if sys.platform == "win32":
        bases = [os.environ.get(v, "") for v in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
        rel = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"]
        for r in rel:
            for b in bases:
                if b and (Path(b) / r).is_file():
                    return str(Path(b) / r)
        return None
    if sys.platform == "darwin":
        for app in ("Microsoft Edge", "Google Chrome", "Chromium"):
            p = Path(f"/Applications/{app}.app/Contents/MacOS/{app}")
            if p.is_file():
                return str(p)
        return None
    for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        if shutil.which(name):
            return shutil.which(name)
    return None


def open_window(url: str, data_dir: Path) -> subprocess.Popen | None:
    """Opens the app window. Returns the browser process when it's ours to watch, else None."""
    browser = find_browser()
    if browser:
        # Its own profile: a separate browser process that ends when the window is closed,
        # and the app's data stays apart from your normal browsing.
        args = [browser, f"--app={url}", f"--user-data-dir={data_dir / 'window'}", "--window-size=1280,860",
                "--no-first-run", "--no-default-browser-check", "--disable-sync",
                "--disable-features=msEdgeSignInPrompt,msImplicitSignin,Translate"]
        try:
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            return subprocess.Popen(args, creationflags=flags)
        except OSError:
            log.exception("Couldn't start %s", browser)
    webbrowser.open(url)
    return None


def show_error(message: str) -> None:
    log.error(message)
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x10)
    else:
        print(message, file=sys.stderr)


# ---------- Main ----------

def main() -> int:
    from .local_settings import LocalSettings, default_data_dir

    data_dir = Path(os.environ.get("PERSONAI_HOME") or default_data_dir())
    setup_logging(data_dir)
    root = bundle_root()
    settings = LocalSettings(data_dir / "settings.json")
    port = int(settings.data.get("port") or DEFAULT_PORT)
    url = f"http://127.0.0.1:{port}/#key={settings.token}"

    current = build_id(root)
    running = running_build(port)
    if running is not None:
        if running == current:
            log.info("Already running: opening another window")
            open_window(url, data_dir)
            return 0
        # An older version is still open (e.g. after an update): close it and start the new one.
        log.info("Restarting: running build %r, installed build %r", running, current)
        if not stop_old_instance(port, settings.token):
            show_error(f"An older {APP_NAME} window is still open. Close it (or wait a minute) and open the app again.")
            return 1
    if not port_free(port):
        port = free_port()
        url = f"http://127.0.0.1:{port}/#key={settings.token}"
        log.info("Port in use, using %s", port)

    configure_env(data_dir, root)
    ollama = start_ollama(data_dir)
    try:
        return run(port, url, data_dir)
    finally:
        stop(ollama)


def run(port: int, url: str, data_dir: Path) -> int:
    try:
        server, app = start_server(port)
    except Exception as exc:
        log.exception("Server didn't start")
        show_error(f"{APP_NAME} couldn't start:\n\n{exc}\n\nDetails in {data_dir / 'personai.log'}")
        return 1
    if not wait_until_up(port):
        show_error(f"{APP_NAME} took too long to start. Details in {data_dir / 'personai.log'}")
        return 1
    log.info("Running on port %s (data in %s)", port, data_dir)

    started = time.time()
    proc = open_window(url, data_dir)

    def watch_shutdown() -> None:  # a newer copy of the app asked this one to close
        while not getattr(app.state, "shutdown_requested", False):
            time.sleep(0.5)
        log.info("Closing for an update")
        server.should_exit = True
        if proc is not None and proc.poll() is None:
            proc.terminate()

    threading.Thread(target=watch_shutdown, name="shutdown-watch", daemon=True).start()
    if proc is not None:
        proc.wait()
        # A window that closes within seconds was handed to a browser that was already running: from here on,
        # fall back to the heartbeat the page sends.
        if time.time() - started > 8:
            log.info("Window closed: stopping")
            server.should_exit = True
            time.sleep(1)
            return 0
    while (time.time() - app.state.last_seen < IDLE_LIMIT_S or time.time() - started < IDLE_LIMIT_S) \
            and not getattr(app.state, "shutdown_requested", False):
        time.sleep(1)
    log.info("No window open for a while: stopping")
    server.should_exit = True
    time.sleep(1)
    return 0

if __name__ == "__main__":
    sys.exit(main())
