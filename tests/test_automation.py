import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import win32gui

import main
from automation import windows
from automation.commands import Action, execute_action, recognize_action
from memory.store import MemoryStore


class AutomationTests(unittest.TestCase):
    def test_all_actions_match_in_three_languages(self):
        phrases = {
            "en": ("Open Chrome!", "Please launch VS Code.", "Open calculator", "Open Notepad",
                   "Open File Explorer", "Open the AETHER project folder", "System status", "Take a screenshot"),
            "ne": ("क्रोम खोल्नुहोस्।", "भिएस कोड खोल", "क्याल्कुलेटर खोल", "नोटप्याड खोल",
                   "फाइल एक्सप्लोरर खोल", "एथर परियोजनाको फोल्डर खोल", "सिस्टमको स्थिति", "स्क्रिनसट लिनुहोस्"),
            "ja": ("クロームを開いて。", "VS Codeを起動して", "電卓を開いて", "メモ帳を開いて",
                   "エクスプローラーを開いて", "AETHERのプロジェクトフォルダーを開いて",
                   "システムの状態", "スクリーンショットを撮ってください。"),
        }
        for language, commands in phrases.items():
            for action, text in zip(Action, commands, strict=True):
                with self.subTest(language=language, text=text):
                    self.assertIs(recognize_action(text, language), action)

    def test_reject_arguments_shell_payloads_and_quoted_requests(self):
        for language, text in (
            ("en", "open chrome https://example.com"),
            ("en", "open Chrome & shutdown /s"),
            ("en", "open notepad; delete my files"),
            ("en", "open explorer C:\\Windows"),
            ("en", "open PowerShell"),
            ("en", "run calc.exe"),
            ("en", "My friend said take a screenshot"),
            ("en", "Do not open Chrome"),
            ("ne", "क्रोम खोल्नुहोस् अनि फाइल मेटाउनुहोस्"),
            ("ja", "メモ帳を開いてから終了して"),
        ):
            with self.subTest(text=text):
                self.assertIsNone(recognize_action(text, language))
        with self.assertRaises(ValueError):
            execute_action("powershell", "en")
        with self.assertRaises(ValueError):
            windows.launch("cmd.exe")

    def test_launch_uses_fixed_arguments_without_shell(self):
        path = Path("C:/Windows/explorer.exe")
        with patch.object(windows, "executable", return_value=path), patch.object(windows.subprocess, "Popen") as start:
            windows.launch("project")
            windows.launch("explorer")
        first, second = start.call_args_list
        self.assertEqual(first.args, ([str(path), str(windows.PROJECT_ROOT)],))
        self.assertEqual(second.args, ([str(path)],))
        self.assertEqual(first.kwargs, {"executable": str(path), "shell": False})
        self.assertEqual(second.kwargs, first.kwargs)

    def test_reports_usage_and_handles_missing_apps(self):
        with patch.object(windows, "system_usage", return_value=(
            27.5, {"TotalPhys": 16 << 30, "AvailPhys": 5 << 30, "MemoryLoad": 69},
            {"BatteryLifePercent": 255}, {"E:\\": SimpleNamespace(total=100, used=40, free=60)},
        )):
            result = execute_action(Action.STATUS, "en")
        for text in ("CPU: 27.5%", "RAM: 69%", "Battery: unavailable", "Disk E: 40.0%"):
            self.assertIn(text, result)
        with patch.object(windows, "launch", side_effect=FileNotFoundError("Chrome missing")):
            self.assertIn("Chrome missing", execute_action(Action.CHROME, "en"))

    def test_screenshot_requires_fresh_confirmation(self):
        with patch.object(windows, "capture_primary_screen", return_value=Path("test.bmp")) as capture:
            for answer in ("", "no", "yes please"):
                with patch("builtins.input", return_value=answer):
                    self.assertEqual(execute_action(Action.SCREENSHOT, "en"), "Screenshot cancelled.")
            with patch("builtins.input", side_effect=KeyboardInterrupt):
                self.assertEqual(execute_action(Action.SCREENSHOT, "en"), "Screenshot cancelled.")
            capture.assert_not_called()
            with patch("builtins.input", return_value="はい"):
                self.assertIn("test.bmp", execute_action(Action.SCREENSHOT, "ja"))
            capture.assert_called_once_with()

    def test_screenshot_writer_with_blank_offscreen_bitmap(self):
        handle = win32gui.CreateCompatibleDC(0)
        # Match the real display's color format rather than the DC's default 1-bit bitmap.
        bitmap = win32gui.CreateBitmap(16, 16, 1, 32, None)
        self.addCleanup(win32gui.DeleteObject, bitmap)
        self.addCleanup(win32gui.DeleteDC, handle)
        win32gui.SelectObject(handle, bitmap)
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(windows, "SCREENSHOTS", Path(directory)),
            patch.object(windows.win32api, "EnumDisplaySettings", return_value=SimpleNamespace(PelsWidth=16, PelsHeight=16)),
            patch.object(windows.win32gui, "GetDC", return_value=handle),
            patch.object(windows.win32gui, "ReleaseDC"),
        ):
            path = windows.capture_primary_screen()
            self.assertEqual(path.parent, Path(directory))
            self.assertEqual(path.read_bytes()[:2], b"BM")

    def test_typed_and_spoken_actions_bypass_ai_and_cloud_voice(self):
        provider = Mock()
        provider.reply.return_value = "open chrome"
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("builtins.input", side_effect=["/cloud", "yes", "open notepad", "/talk", "yes", "/chat open chrome", "stop"]),
            patch("voice.listener.listen", return_value=("電卓を開いて", "ja")),
            patch("voice.listener.release_model"),
            patch("main.speak_offline"),
            patch("voice.cloud_speaker.available_voices", new=AsyncMock(return_value={"en": "test", "ja": "test"})),
            patch("voice.cloud_speaker.speak_cloud") as speak,
            patch.object(windows, "launch") as launch,
            redirect_stdout(io.StringIO()),
        ):
            main.command_loop(provider, memory_store=MemoryStore(Path(directory) / "memory.sqlite3"))
        self.assertEqual([call.args for call in launch.call_args_list], [("notepad",), ("calculator",)])
        provider.reply.assert_called_once()
        self.assertEqual([call.args[0] for call in speak.call_args_list], ["open chrome", "Goodbye!"])
