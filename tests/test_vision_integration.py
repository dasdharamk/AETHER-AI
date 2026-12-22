import io
import json
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import AsyncMock, Mock, call, patch

import main
from voice.speaker import speak_localized
from vision.commands import recognize_camera
from vision.responses import vision_reply
from vision.session import CameraSession
from vision.state import MAX_AGE_SECONDS, VisionState


def event(timestamp, **data):
    return json.dumps({"timestamp": timestamp, **data}).encode("ascii") + b"\n"


class VisionStateTests(unittest.TestCase):
    def test_stale_object_results_do_not_refresh_when_face_updates(self):
        state = VisionState("objects")
        with patch("vision.state.time.monotonic", return_value=100.0) as clock:
            state.accept(event(100, objects=[["Person", 0.92], ["Person", 0.88], ["Book", 0.82]], faces=1))
            first = state.snapshot()
            self.assertEqual(vision_reply("people", first, "en"), "I detected 2 people.")
            self.assertIn("book (82%)", vision_reply("scene", first, "en"))
            self.assertIn("whose face", vision_reply("face", first, "en"))
            clock.return_value = 100 + MAX_AGE_SECONDS + 0.1
            state.accept(event(clock.return_value, faces=0))
            latest = state.snapshot()
            self.assertEqual(latest.faces.value, 0)
            self.assertIsNone(latest.objects)
            self.assertIn("recent detection", vision_reply("people", latest, "en"))

    def test_empty_results_invalid_data_and_modes(self):
        state = VisionState("hands")
        with patch("vision.state.time.monotonic", return_value=50.0):
            for invalid in (b"bad json", event(51, gesture="Open palm"), event(47, gesture="Open palm"),
                            event(50, gesture="/camera"), event(50, objects=[["Book", 0.9]])):
                state.accept(invalid)
            self.assertIsNone(state.snapshot().gesture)
            state.accept(event(50, gesture="Thumbs up"))
            self.assertIn("親指", vision_reply("gesture", state.snapshot(), "ja"))
            state.accept(event(49, gesture="Pinch"))
            self.assertEqual(state.snapshot().gesture.value, "Thumbs up")
            state.accept(event(50, gesture=None, faces=0))
            self.assertIn("हात देखिएन", vision_reply("gesture", state.snapshot(), "ne"))
            self.assertIn("Start object detection", vision_reply("people", state.snapshot(), "en"))

    def test_camera_pipe_transfers_only_current_session_and_stop_clears_state(self):
        with patch("vision.session.subprocess.Popen") as launch:
            child = launch.return_value
            child.poll.return_value = None
            child.stdout = io.BytesIO(event(time.monotonic(), objects=[["Bottle", 0.9]], faces=1))
            session = CameraSession()
            session.start(0, objects=True)
            session._reader.join(timeout=1)
            snapshot = session.snapshot()
            self.assertEqual(snapshot.objects.value[0].name, "Bottle")
            self.assertGreater(snapshot.objects.timestamp, 0)
            session.stop()
            self.assertIsNone(session.snapshot())
            child.stdout = io.BytesIO(event(time.monotonic(), faces=0))
            session.start(0)
            session._reader.join(timeout=1)
            self.assertIsNone(session.snapshot().objects)
            session.stop()


class VoiceVisionTests(unittest.TestCase):
    def test_nepali_fallback_never_launches_a_synthesizer(self):
        with patch("voice.speaker.pyttsx3.init") as sapi, patch("subprocess.Popen") as launch:
            for _ in range(3):
                speak_localized("क्यामेरा बन्द छ।", "ne")
        sapi.assert_not_called()
        launch.assert_not_called()

    def test_local_english_and_japanese_voice_selection_preserves_default(self):
        with patch("voice.speaker.pyttsx3.init") as sapi:
            engine = sapi.return_value
            engine.getProperty.side_effect = lambda name: (
                [Mock(id="english", languages=["en-US"]), Mock(id="japanese", languages=["ja-JP"])]
                if name == "voices" else "default"
            )
            speak_localized("The camera is off.", "en")
            speak_localized("カメラは停止しています。", "ja")
        self.assertEqual(engine.setProperty.call_args_list, [
            call("voice", "english"), call("voice", "default"),
            call("voice", "japanese"), call("voice", "default"),
        ])
        self.assertEqual(engine.runAndWait.call_count, 2)

    def test_required_commands_in_three_languages(self):
        samples = {
            "en": ("Open camera", "Close camera", "Detect objects", "What can you see?", "Can you see me?",
                   "How many people can you see?", "Start hand tracking", "What gesture am I showing?", "Stop hand tracking"),
            "ne": ("क्यामेरा खोल्नुहोस्", "क्यामेरा बन्द गर्नुहोस्", "वस्तु पहिचान सुरु गर्नुहोस्",
                   "तपाईं के देख्नुहुन्छ?", "मलाई देख्न सक्नुहुन्छ?", "कति जना देख्नुहुन्छ?",
                   "हात ट्र्याकिङ सुरु गर्नुहोस्", "मैले कुन इशारा देखाइरहेको छु?", "हात ट्र्याकिङ बन्द गर्नुहोस्"),
            "ja": ("カメラを開いて", "カメラを閉じて", "物体を検出して", "何が見えますか",
                   "私が見えますか", "何人見えますか", "手を追跡して", "ジェスチャーは何ですか",
                   "ハンドトラッキングを停止して"),
        }
        actions = ("start", "stop", "objects", "scene", "face", "people", "hands", "gesture", "stop")
        for language, phrases in samples.items():
            for phrase, expected in zip(phrases, actions, strict=True):
                for spoken in (False, True):
                    with self.subTest(phrase=phrase, spoken=spoken):
                        self.assertEqual(recognize_camera(phrase, language, spoken=spoken).action, expected)

    def test_voice_query_uses_actual_state_and_local_speech_only(self):
        provider = Mock()
        state = VisionState("objects")
        state.accept(event(time.monotonic(), objects=[["Book", 0.8]], faces=1))
        inputs = ["/cloud", "yes", "Detect objects", "yes", "/talk", "yes", "How many people can you see?", "stop"]
        with (
            patch("builtins.input", side_effect=inputs),
            patch("voice.listener.listen", return_value=("何が見えますか", "ja")),
            patch.object(CameraSession, "snapshot", side_effect=lambda: state.snapshot()),
            patch.object(CameraSession, "start") as start,
            patch("main.speak_localized") as local_voice,
            patch("main.speak_offline"),
            patch("voice.cloud_speaker.available_voices", new=AsyncMock(return_value={"en": "test", "ja": "test"})),
            patch("voice.cloud_speaker.speak_cloud") as cloud_voice,
            redirect_stdout(io.StringIO()) as output,
        ):
            main.command_loop(provider)
        start.assert_called_once_with(0, objects=True)
        self.assertEqual([call.args for call in local_voice.call_args_list], [
            ("検出した物体は本 (80%)です。", "ja"), ("I detected 0 people.", "en")
        ])
        self.assertIn("I detected 0 people.", output.getvalue())
        cloud_voice.assert_called_once_with("Goodbye!", "test")
        provider.reply.assert_not_called()

    def test_queries_while_off_do_not_turn_camera_on(self):
        with (
            patch("builtins.input", side_effect=["Can you see me?", "stop"]),
            patch.object(CameraSession, "start") as start,
            patch("main.speak_localized") as speech,
            patch("main.speak_offline"),
            redirect_stdout(io.StringIO()),
        ):
            main.command_loop(Mock())
        start.assert_not_called()
        speech.assert_called_once_with("The camera is off.", "en")
