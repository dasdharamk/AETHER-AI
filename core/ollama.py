"""Local-only Ollama conversation via its loopback HTTP endpoint."""

import json
import os
import socket
from http.client import HTTPConnection, HTTPException
from threading import Event, Thread

from core.conversation import ConversationError, Message


STARTUP_NOTICE = "AETHER_OLLAMA_STARTUP_NOTICE"
CATALOG_LIMIT = 128 * 1024


def catalog_names(response) -> set[str]:
    body = response.read(CATALOG_LIMIT + 1)
    if len(body) > CATALOG_LIMIT:
        raise ValueError("oversized catalog")
    models = json.loads(body)["models"]
    if not isinstance(models, list):
        raise ValueError("invalid model list")
    names = {record["name"] for record in models}
    if any(not isinstance(name, str) for name in names):
        raise ValueError("invalid model name")
    return names


class OllamaProvider:
    def __init__(self, model: str = "qwen2.5:3b", timeout: float = 45):
        self.model = model
        self.timeout = timeout

    def status(self) -> str:
        """Inspect the local model catalog without starting or loading a model."""
        def names(path: str) -> set[str]:
            connection = HTTPConnection("127.0.0.1", 11434, timeout=0.4)
            try:
                connection.request("GET", path)
                response = connection.getresponse()
                if response.status != 200:
                    raise ValueError(f"unexpected status {response.status}")
                return catalog_names(response)
            finally:
                connection.close()

        try:
            if self.model not in names("/api/tags"):
                return f"online, {self.model} missing"
            if self.model in names("/api/ps"):
                return f"online, {self.model} loaded"
            return f"online, {self.model} installed and unloaded"
        except (OSError, HTTPException):
            return "local server unreachable"
        except (ValueError, KeyError, TypeError):
            return "local server returned an invalid status response"

    def _check_after_failed_startup(self):
        if not os.environ.get(STARTUP_NOTICE):
            return
        connection = HTTPConnection("127.0.0.1", 11434, timeout=1)
        try:
            connection.request("GET", "/api/tags")
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ConversationError("server_unavailable")
                if self.model not in catalog_names(response):
                    raise ConversationError("model_missing")
        except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
            raise ConversationError("server_unavailable") from error
        finally:
            connection.close()

    def reply(self, messages: list[Message]) -> str:
        self._check_after_failed_startup()
        payload = json.dumps({
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": 0,
            "options": {"num_ctx": 2048, "num_predict": 160, "num_gpu": 0},
        }).encode("utf-8")
        connection = HTTPConnection("127.0.0.1", 11434, timeout=self.timeout)
        try:
            connection.request("POST", "/api/chat", payload, {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status == 404:
                raise ConversationError("model_missing")
            if response.status != 200:
                raise ConversationError("server_error")
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ConversationError("invalid_response")
        except TimeoutError as error:
            raise ConversationError("timeout") from error
        except (OSError, HTTPException) as error:
            raise ConversationError("server_unavailable") from error
        finally:
            connection.close()

        try:
            reply = json.loads(raw)["message"]["content"]
        except (ValueError, KeyError, TypeError) as error:
            raise ConversationError("invalid_response") from error
        if not isinstance(reply, str) or not reply.strip():
            raise ConversationError("invalid_response")
        return reply.strip()

    def stream(self, messages: list[Message], stop, *, warm: bool = False, structured: dict | None = None):
        """Yield bounded Ollama text chunks. Closing a turn interrupts the socket."""
        request = {
            "model": self.model, "messages": messages, "stream": True,
            "keep_alive": "30s" if warm else 0,
            "options": {"num_ctx": 2048, "num_predict": 384 if structured else 96, "num_gpu": 0},
        }
        if structured:
            request["format"] = structured
            request["options"]["temperature"] = 0
        payload = json.dumps(request).encode("utf-8")
        connection = HTTPConnection("127.0.0.1", 11434, timeout=self.timeout)
        finished = Event()
        watcher = None
        try:
            if stop.is_set():
                return
            self._check_after_failed_startup()
            if stop.is_set():
                return
            connection.connect()
            sock = connection.sock

            def interrupt():
                while not finished.wait(.04):
                    if stop.is_set():
                        try:
                            sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
                        return

            watcher = Thread(target=interrupt, daemon=True)
            watcher.start()
            connection.request("POST", "/api/chat", payload, {"Content-Type": "application/json"})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ConversationError("model_missing" if response.status == 404 else "server_error")
                received = 0
                while not stop.is_set():
                    line = response.readline(65_537)
                    if not line:
                        break
                    received += len(line)
                    if len(line) > 65_536 or received > 1024 * 1024:
                        raise ConversationError("invalid_response")
                    record = json.loads(line)
                    if not isinstance(record, dict) or record.get("error"):
                        raise ConversationError("server_error")
                    chunk = record.get("message", {}).get("content", "")
                    if not isinstance(chunk, str):
                        raise ConversationError("invalid_response")
                    if chunk:
                        yield chunk
                    if record.get("done") is True:
                        if structured and record.get("done_reason") == "length":
                            raise ConversationError("response_truncated")
                        return
                if not stop.is_set():
                    raise ConversationError("invalid_response")
        except TimeoutError as error:
            if not stop.is_set():
                raise ConversationError("timeout") from error
        except (OSError, HTTPException) as error:
            if not stop.is_set():
                raise ConversationError("server_unavailable") from error
        except (ValueError, AttributeError) as error:
            if not stop.is_set():
                raise ConversationError("invalid_response") from error
        finally:
            finished.set()
            connection.close()
            if watcher is not None:
                watcher.join()
