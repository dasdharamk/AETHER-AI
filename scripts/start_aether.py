"""Start the local model server when needed and open the Windows dashboard."""

import argparse
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path

import win32event

from core.ollama import STARTUP_NOTICE, catalog_names

ROOT = Path(__file__).resolve().parents[1]
MODEL = "qwen2.5:3b"
PORT = 11434
EXISTING_TIMEOUT = 12
STARTUP_TIMEOUT = 35
CONNECT_TIMEOUT = 3
PROBE_TIMEOUT = 1
POLL_INTERVAL = .35


class StartupError(Exception):
    pass


class ProbePending(StartupError):
    """The loopback listener may still become ready."""


def catalog():
    """Return model names, or None if nothing accepts the loopback connection."""
    connection = HTTPConnection("127.0.0.1", PORT, timeout=CONNECT_TIMEOUT)
    try:
        try:
            connection.connect()
        except ConnectionRefusedError:
            return None
        # Windows can take about two seconds to report a refused loopback connection.
        connection.sock.settimeout(PROBE_TIMEOUT)
        connection.request("GET", "/api/tags")
        with connection.getresponse() as response:
            if response.status in (429, 502, 503, 504):
                raise ProbePending(f"Ollama catalog temporarily returned HTTP {response.status}.")
            if response.status != 200:
                raise StartupError(f"Port {PORT} returned HTTP {response.status} for /api/tags. "
                                   "Check which local app owns the port and close it normally if appropriate.")
            return catalog_names(response)
    except (OSError, HTTPException) as error:
        raise ProbePending(f"/api/tags at 127.0.0.1:{PORT} did not respond: {error}") from error
    except (ValueError, KeyError, TypeError) as error:
        raise StartupError(f"Port {PORT} did not return a valid Ollama catalog. "
                           "Check which local app owns the port and close it normally if appropriate.") from error
    finally:
        connection.close()


@contextmanager
def startup_lock():
    lock = win32event.CreateMutex(None, False, r"Local\AETHER-Ollama-Startup")
    try:
        state = win32event.WaitForSingleObject(lock, (EXISTING_TIMEOUT + STARTUP_TIMEOUT + 10) * 1000)
        if state not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
            raise StartupError("Another AETHER launch is still checking Ollama. Try again shortly.")
        try:
            yield
        finally:
            win32event.ReleaseMutex(lock)
    finally:
        lock.Close()


def progress(message):
    print(f"AETHER startup | {message}", flush=True)


def wait_for_catalog(timeout, *, server=None):
    """Retry transient responses while distinguishing a vacant port."""
    deadline = time.monotonic() + timeout
    last_error = "No listener has answered /api/tags."
    next_update = time.monotonic() + 4
    while True:
        try:
            models = catalog()
        except ProbePending as error:
            last_error = str(error)
        else:
            if models is not None or server is None:
                return models
            last_error = "No listener has answered /api/tags."
        exit_code = server.poll() if server is not None else None
        if exit_code is not None:
            raise StartupError(f"The workspace Ollama process exited with code {exit_code}. {last_error}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise StartupError(f"Local Ollama did not become ready within {timeout} seconds. {last_error} "
                               f"Check the local app listening on port {PORT} and retry.")
        if time.monotonic() >= next_update:
            progress(f"Waiting for /api/tags on port {PORT}. {remaining:.0f} seconds remaining.")
            next_update = time.monotonic() + 4
        time.sleep(min(POLL_INTERVAL, remaining))


def require_model(models):
    if MODEL not in models:
        raise StartupError(f"The local Ollama catalog lacks {MODEL}. Close the server normally if it is "
                           f"using a different model folder, then rerun start-aether.cmd.")


def ensure_ollama(root=ROOT):
    progress(f"Checking local Ollama on 127.0.0.1:{PORT}...")
    with startup_lock():
        models = wait_for_catalog(EXISTING_TIMEOUT)
        if models is not None:
            require_model(models)
            return "Reusing local Ollama"
        runtime = root / ".models" / "ollama-runtime" / "ollama.exe"
        storage = root / ".models" / "ollama"
        manifest = storage / "manifests" / "registry.ollama.ai" / "library" / "qwen2.5" / "3b"
        for required in (runtime, manifest):
            if not required.is_file():
                raise StartupError(f"Required workspace file is missing: {required}. "
                                   "Check that the E: workspace and its existing model files are accessible.")
        env = os.environ | {
            "OLLAMA_HOST": f"127.0.0.1:{PORT}", "OLLAMA_MODELS": str(storage),
            "OLLAMA_NO_CLOUD": "1", "OLLAMA_KEEP_ALIVE": "0", "OLLAMA_CONTEXT_LENGTH": "2048",
            "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_VULKAN": "0", "CUDA_VISIBLE_DEVICES": "-1", "HIP_VISIBLE_DEVICES": "-1",
        }
        log_path = runtime.with_name("startup.log")
        progress(f"Starting workspace Ollama with cloud disabled. Log: {log_path}")
        with log_path.open("ab") as log:
            server = subprocess.Popen([str(runtime), "serve"], cwd=root, env=env,
                                      stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                      creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS)
        ready = False
        try:
            models = wait_for_catalog(STARTUP_TIMEOUT, server=server)
            require_model(models)
            ready = True
            if server.poll() is not None:
                return "Reusing local Ollama"
            return "Started workspace Ollama with cloud disabled"
        except StartupError as error:
            raise StartupError(f"{error} See {log_path}") from error
        finally:
            if not ready and server.poll() is None:
                try:
                    server.terminate()
                    server.wait(timeout=5)
                except (OSError, subprocess.SubprocessError) as error:
                    progress(f"Could not clean up the Ollama process started by this launch: {error}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--server-only", action="store_true", help="Check or start Ollama without opening the dashboard")
    mode.add_argument("--build-info", action="store_true", help="Report the code the dashboard imports, then exit")
    args = parser.parse_args(argv)
    dashboard = [sys.executable, str(ROOT / "gui.py")]
    if args.build_info:
        return subprocess.call([*dashboard, "--build-info"], cwd=ROOT)
    env = os.environ.copy()
    env.pop(STARTUP_NOTICE, None)
    try:
        progress(f"{ensure_ollama()}. {MODEL} is available.")
    except (StartupError, OSError, subprocess.SubprocessError) as error:
        if args.server_only:
            print(f"AETHER startup failed: {error}", file=sys.stderr, flush=True)
            return 1
        env[STARTUP_NOTICE] = (f"Ollama was unavailable at startup. Fixed-answer lessons and workplace roleplay "
                               f"are available. {error}")
        progress(env[STARTUP_NOTICE])
    if args.server_only:
        return 0
    progress("Opening the dashboard...")
    try:
        return subprocess.call(dashboard, cwd=ROOT, env=env)
    except OSError as error:
        print(f"AETHER could not open the dashboard: {error}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
