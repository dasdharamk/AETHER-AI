import io
import subprocess
import sys
import threading
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch

import main
from core.diagnostics import collect_diagnostics
from core.ollama import OllamaProvider
from vision.session import CameraSession
from voice import listener


class DiagnosticsTests(unittest.TestCase):
    def test_read_only_diagnostics_does_not_open_devices_or_load_models(self):
        camera = CameraSession()
        provider = OllamaProvider()
        with (
            patch("core.diagnostics.compute_usage", return_value=(24.5, {"MemoryLoad": 62, "AvailPhys": 4 << 30})),
            patch.object(provider, "status", return_value="online, qwen2.5:3b installed and unloaded"),
            patch.object(listener.sd, "query_devices", return_value={"name": "Test microphone"}),
            patch.object(listener.sd, "RawInputStream") as input_stream,
            patch.object(listener, "_load_model") as whisper,
            patch.object(listener, "model_status", return_value="available, unloaded"),
            patch("cv2.VideoCapture") as capture,
        ):
            text = collect_diagnostics(camera, provider, None, False).text()
        for entry in ("CPU: 24.5%", "RAM: 62%", "Ollama: online", "Whisper: available", "Camera: off",
                      "Microphone: idle, Test microphone (awaiting consent)", "Active background threads"):
            self.assertIn(entry, text)
        input_stream.assert_not_called()
        capture.assert_not_called()
        whisper.assert_not_called()

    def test_ollama_status_uses_only_loopback_read_requests(self):
        responses = [Mock(status=200), Mock(status=200)]
        responses[0].read.return_value = b'{"models":[{"name":"qwen2.5:3b"}]}'
        responses[1].read.return_value = b'{"models":[]}'
        with patch("core.ollama.HTTPConnection") as connect:
            connection = connect.return_value
            connection.getresponse.side_effect = responses
            self.assertIn("installed and unloaded", OllamaProvider().status())
        self.assertEqual([call.args for call in connection.request.call_args_list], [
            ("GET", "/api/tags"), ("GET", "/api/ps")
        ])
        self.assertEqual(connection.close.call_count, 2)
        self.assertTrue(all(call.args == ("127.0.0.1", 11434) for call in connect.call_args_list))

    def test_terminal_help_and_diagnostics_never_invoke_chat(self):
        provider = Mock()
        with (
            patch("builtins.input", side_effect=["/help", "/diagnostics", "stop"]),
            patch("main.collect_diagnostics") as diagnostics,
            patch("main.speak_offline"),
            redirect_stdout(io.StringIO()) as output,
        ):
            diagnostics.return_value.text.return_value = "read-only diagnostic snapshot"
            main.command_loop(provider)
        self.assertIn("/mic use", output.getvalue())
        self.assertIn("read-only diagnostic snapshot", output.getvalue())
        provider.reply.assert_not_called()


class ResourceTests(unittest.TestCase):
    def test_silence_does_not_initialize_whisper(self):
        with (
            patch.object(listener, "_record", return_value=(bytes(32000), 16000)),
            patch.object(listener, "_load_model") as whisper,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(listener.listen(), ("", ""))
        whisper.assert_not_called()

    def test_callback_recording_is_bounded_and_stall_closes_stream(self):
        rate = 16000
        for stall in (False, True):
            with self.subTest(stall=stall):
                stream = Mock()

                def make_stream(**kwargs):
                    def enter():
                        if not stall:
                            frames = kwargs["blocksize"]
                            for _ in range(5):
                                kwargs["callback"](bytes(frames * 2), frames, None, SimpleNamespace(input_overflow=False))
                        return stream
                    stream.__enter__ = Mock(side_effect=enter)
                    stream.__exit__ = Mock(return_value=False)
                    return stream

                with (
                    patch.object(listener, "input_device", return_value={"name": "Synthetic", "default_samplerate": rate}),
                    patch.object(listener.sd, "RawInputStream", side_effect=make_stream),
                    patch.object(listener.msvcrt, "kbhit", return_value=False),
                    patch.object(listener, "monotonic", side_effect=[0, 2] if stall else None, return_value=0),
                    redirect_stdout(io.StringIO()),
                ):
                    if stall:
                        with self.assertRaisesRegex(RuntimeError, "stopped delivering audio"):
                            listener._record(None, 1)
                    else:
                        pcm, sample_rate = listener._record(3, 1)
                        self.assertEqual((len(pcm), sample_rate), (rate * 2, rate))
                stream.__exit__.assert_called_once()

    def test_repeated_camera_start_stop_reaps_metadata_threads(self):
        spawn = subprocess.Popen
        script = (
            "import json, sys, time; sys.stdin.buffer.read(1); "
            "print(json.dumps(dict(timestamp=time.monotonic(), faces=1)), flush=True); "
            "sys.stdin.buffer.read()"
        )
        def fake_preview(_, **kwargs):
            return spawn([sys.executable, "-u", "-c", script], **kwargs)

        with patch("vision.session.subprocess.Popen", side_effect=fake_preview):
            with CameraSession() as session:
                for _ in range(3):
                    session.start(0)
                    with self.assertRaisesRegex(RuntimeError, "already running"):
                        session.start(0)
                    self.assertTrue(session.stop())
                    self.assertIsNone(session.snapshot())
        self.assertFalse(any(thread.name == "AETHER camera metadata" for thread in threading.enumerate()))

    def test_whisper_released_for_approved_preview_and_voice_turn(self):
        active = False
        def start(*args, **kwargs):
            nonlocal active
            self.assertEqual(release.call_count, 1)
            active = True

        with (
            patch("builtins.input", side_effect=["/talk", "yes", "yes", "/talk", "stop"]),
            patch.object(listener, "listen", side_effect=[("Open camera", "en"), ("What can you see?", "en")]),
            patch.object(listener, "release_model") as release,
            patch.object(CameraSession, "running", side_effect=lambda: active),
            patch.object(CameraSession, "start", side_effect=start),
            patch("main.speak_offline"),
            patch("main.speak_localized") as speech,
            redirect_stdout(io.StringIO()),
        ):
            main.command_loop(Mock())
        speech.assert_called_once()
        self.assertEqual(release.call_count, 3)
