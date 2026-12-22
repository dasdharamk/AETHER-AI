import tempfile
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch

from scripts import start_aether as launcher


class StartupTests(unittest.TestCase):
    def test_tcp_connect_budget_allows_windows_to_report_a_vacant_port(self):
        def connect(_host, _port, *, timeout):
            failure = ConnectionRefusedError if timeout > 2 else TimeoutError
            return Mock(connect=Mock(side_effect=failure))

        with patch.object(launcher, "HTTPConnection", side_effect=connect):
            self.assertIsNone(launcher.catalog())

    def test_slow_loopback_probe_retries_without_starting_another_server(self):
        class SlowCatalog(BaseHTTPRequestHandler):
            calls = 0

            def do_GET(self):
                type(self).calls += 1
                if type(self).calls == 1:
                    time.sleep(.25)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"models":[{"name":"qwen2.5:3b"}]}')

            def log_message(self, *_args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), SlowCatalog) as listener:
            worker = Thread(target=listener.serve_forever)
            worker.start()
            try:
                with (patch.object(launcher, "PORT", listener.server_port),
                      patch.object(launcher, "PROBE_TIMEOUT", .1),
                      patch.object(launcher, "POLL_INTERVAL", .01),
                      patch.object(launcher, "EXISTING_TIMEOUT", 2),
                      patch.object(launcher.subprocess, "Popen") as spawn):
                    self.assertIn("Reusing", launcher.ensure_ollama())
                    self.assertEqual(SlowCatalog.calls, 2)
                    spawn.assert_not_called()
            finally:
                listener.shutdown()
                worker.join()

    def test_persistent_timeout_opens_dashboard_and_server_only_still_fails(self):
        with (patch.object(launcher, "catalog", side_effect=launcher.ProbePending("timed out")),
              patch.object(launcher, "EXISTING_TIMEOUT", 0),
              patch.object(launcher.subprocess, "call", return_value=0) as dashboard,
              patch.object(launcher.subprocess, "Popen") as spawn):
            self.assertEqual(launcher.main([]), 0)
            self.assertIn("Fixed-answer", dashboard.call_args.kwargs["env"][launcher.STARTUP_NOTICE])
            self.assertEqual(launcher.main(["--server-only"]), 1)
            dashboard.assert_called_once()
            spawn.assert_not_called()

    def test_available_model_reuses_server_without_spawning(self):
        with (patch.object(launcher, "catalog", return_value={launcher.MODEL}),
              patch.object(launcher.subprocess, "Popen") as spawn):
            self.assertIn("Reusing", launcher.ensure_ollama())
        spawn.assert_not_called()

    def test_incompatible_or_missing_catalog_does_not_spawn_a_duplicate(self):
        for probe in (Mock(return_value={"another:model"}), Mock(side_effect=launcher.StartupError("occupied"))):
            with (patch.object(launcher, "catalog", probe),
                  patch.object(launcher.subprocess, "Popen") as spawn):
                with self.assertRaises(launcher.StartupError):
                    launcher.ensure_ollama()
            spawn.assert_not_called()

    def test_start_uses_offline_workspace_configuration_and_reuses_on_second_call(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runtime = root / ".models/ollama-runtime/ollama.exe"
            manifest = root / ".models/ollama/manifests/registry.ollama.ai/library/qwen2.5/3b"
            for file in (runtime, manifest):
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            server = Mock()
            server.poll.return_value = None
            with (patch.object(launcher, "catalog", side_effect=[None, {launcher.MODEL}, {launcher.MODEL}]),
                  patch.object(launcher.subprocess, "Popen", return_value=server) as spawn):
                self.assertIn("Started", launcher.ensure_ollama(root))
                self.assertIn("Reusing", launcher.ensure_ollama(root))
            spawn.assert_called_once()
            env = spawn.call_args.kwargs["env"]
            self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:11434")
            self.assertEqual(env["OLLAMA_NO_CLOUD"], "1")
            self.assertEqual(env["OLLAMA_MODELS"], str(root / ".models/ollama"))
            server.terminate.assert_not_called()
