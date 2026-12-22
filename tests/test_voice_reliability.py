import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

import main
from automation import windows
from automation.commands import Action, recognize_action
from voice import listener


class VoiceReliabilityTests(unittest.TestCase):
    rate = 16000

    def test_whisper_prompt_applies_only_to_explicit_nepali_in_both_capture_modes(self):
        for language in ("ne", "ja", "en"):
            for live in (False, True):
                with (
                    self.subTest(language=language, live=live),
                    patch.object(listener, "_prepare_audio", return_value=(np.zeros(self.rate), 0, 10)),
                    patch.object(listener, "get_speech_timestamps", return_value=[{"start": 0, "end": self.rate}]),
                    patch.object(listener, "_load_model") as load,
                    redirect_stdout(io.StringIO()),
                ):
                    decoder = load.return_value.transcribe
                    decoder.return_value = ([SimpleNamespace(text="verified", avg_logprob=-.2)],
                                            SimpleNamespace(language=language))
                    result = listener.transcribe_pcm(bytes(self.rate * 2), self.rate, language, live=live)
                    self.assertEqual(result, ("verified", language))
                    options = decoder.call_args.kwargs
                    self.assertEqual(options["language"], language)
                    self.assertEqual(options["beam_size"], 1)
                    self.assertEqual(options.get("initial_prompt"),
                                     listener.NEPALI_TRANSCRIPTION_PROMPT if language == "ne" else None)

    def test_aliases_are_strict_and_multilingual(self):
        for language, text, action in (
            ("en", "Open my project", Action.PROJECT),
            ("en", "Open my AETHER project folder", Action.PROJECT),
            ("en", "Please bring up calc.", Action.CALCULATOR),
            ("en", "Can you take a screenshot, please?", Action.SCREENSHOT),
            ("ne", "मेरो प्रोजेक्ट खोल्नुहोस्।", Action.PROJECT),
            ("ja", "私のプロジェクトを開いてくれる？", Action.PROJECT),
            ("en", "Open my project & restart", None),
            ("en", "Open my project C:\\Windows", None),
            ("en", "She said open my project", None),
        ):
            with self.subTest(text=text):
                self.assertIs(recognize_action(text, language), action)

    def test_project_alias_launches_once_and_bypasses_ai(self):
        provider = Mock()
        with (
            patch("builtins.input", side_effect=["Open my project", "stop"]),
            patch("main.speak_offline"),
            patch.object(windows, "launch") as launch,
            redirect_stdout(io.StringIO()),
        ):
            main.command_loop(provider)
        launch.assert_called_once_with("project")
        provider.reply.assert_not_called()

    def test_quiet_audio_is_boosted_with_float32_headroom(self):
        time = np.arange(self.rate, dtype=np.float32) / self.rate
        burst = 0.01 * np.sin(2 * np.pi * 220 * time)
        burst[:4000] = 0
        burst[-4000:] = 0
        audio, gain, contrast = listener._prepare_audio(burst)
        self.assertEqual(audio.dtype, np.float32)
        self.assertGreater(gain, 3)
        self.assertLessEqual(gain, 20)
        self.assertGreater(contrast, 8)
        self.assertLessEqual(float(np.max(np.abs(audio))), 0.841)

    def test_silence_dc_and_steady_noise_never_reach_whisper(self):
        rng = np.random.default_rng(7)
        for pcm in (
            np.zeros(self.rate, dtype=np.int16),
            np.full(self.rate, 1000, dtype=np.int16),
            rng.integers(-900, 900, self.rate, dtype=np.int16),
        ):
            with (
                self.subTest(peak=abs(pcm).max()),
                patch.object(listener, "_load_model") as model,
                patch.object(listener, "_record", return_value=(pcm.tobytes(), self.rate)),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(listener.listen(), ("", ""))
                model.return_value.transcribe.assert_not_called()

    def test_normalized_audio_still_requires_vad(self):
        pcm = np.zeros(self.rate, dtype=np.int16)
        pcm[self.rate // 4:self.rate // 2] = np.random.default_rng(1).integers(
            -400, 400, self.rate // 4, dtype=np.int16
        )
        with (
            patch.object(listener, "_load_model") as model,
            patch.object(listener, "_record", return_value=(pcm.tobytes(), self.rate)),
            patch.object(listener, "get_speech_timestamps", return_value=[]) as vad,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(listener.listen("ne", device_id=4), ("", ""))
            self.assertEqual(vad.call_count, 2)
            model.return_value.transcribe.assert_not_called()

    def test_device_selection_and_calibration_require_recording_consent(self):
        with (
            patch("builtins.input", side_effect=[
                "/mic use 4", "/mic test", "no", "/mic test", "yes", "/talk", "/mic default", "/talk", "stop",
            ]),
            patch.object(listener, "input_device", return_value={"name": "Headset"}) as validate,
            patch.object(listener, "calibrate") as calibrate,
            patch.object(listener, "listen", return_value=("", "")) as listen,
            patch("main.speak_offline"),
            redirect_stdout(io.StringIO()),
        ):
            main.command_loop(Mock())
        validate.assert_called_once_with(4)
        calibrate.assert_called_once_with(4)
        self.assertEqual(listen.call_args_list[0].kwargs, {"device_id": 4})
        self.assertEqual(listen.call_args_list[1].kwargs, {})

    def test_calibration_reports_levels_without_whisper(self):
        pcm = np.repeat([10, -10, 900, -900], [8000, 8000, 24000, 24000]).astype(np.int16)
        with (
            patch.object(listener, "_record", return_value=(pcm.tobytes(), self.rate)) as record,
            patch.object(listener, "_load_model") as model,
            redirect_stdout(io.StringIO()) as output,
        ):
            listener.calibrate(9)
        record.assert_called_once_with(9, 4, quiet_first=True)
        model.assert_not_called()
        self.assertIn("Ambient", output.getvalue())
        self.assertIn("Speaking peak", output.getvalue())
