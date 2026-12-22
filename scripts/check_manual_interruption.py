"""Guide live dashboard interruption trials and print timing-only results."""

import json
import re
import sys
import tkinter as tk
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.controller import ApplicationController
from core.ollama import OllamaProvider
from gui import Dashboard
from main import command_loop
from voice import live, realtime


SEED = "Start with a short sentence, then explain in detail how a bicycle works."
FOLLOWUPS = (
    ("What day comes after Friday?", r"\bsaturday\b"),
    ("What color do you get when you mix red and white?", r"\bpink\b"),
    ("What is the capital of Japan?", r"\btokyo\b"),
)


def normalize(text):
    return re.findall(r"[a-z]+", text.lower())


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    provider = OllamaProvider()
    if "installed" not in (status := provider.status()) and "loaded" not in status:
        raise SystemExit(f"Local Ollama unavailable: {status}")

    state = SimpleNamespace(number=1, phase="seed", reply=None, seed=None, requested=None,
                            ready=None, shown=None, complete_request=False, result=None)
    original_reply = realtime.stream_reply
    original_stream = OllamaProvider.stream
    original_play = realtime.LocalSentenceVoice.play
    original_capture = realtime.capture_utterance
    original_recognized = realtime.recognized_speech
    original_assistant = realtime.assistant_reply
    original_status = live._status
    queue_type = realtime.Queue

    def observe_reply(*args, **kwargs):
        trace = SimpleNamespace(producing=False, cancelled=False, chunks=0, started=None,
                                stopped=None, plays=0, queue=None)
        state.reply = trace
        try:
            return original_reply(*args, **kwargs)
        finally:
            state.reply = None

    def observe_queue(*args, **kwargs):
        queue = queue_type(*args, **kwargs)
        state.reply.queue = queue
        return queue

    def observe_stream(self, messages, stop, *, warm=False):
        trace = state.reply
        trace.producing = True
        source = original_stream(self, messages, stop, warm=warm)
        try:
            for chunk in source:
                trace.chunks += 1
                yield chunk
        finally:
            source.close()
            trace.cancelled = stop.is_set()
            trace.producing = False

    def observe_play(self, stream, stop, on_started, poll):
        trace = state.reply
        trace.plays += 1

        def started():
            trace.started = monotonic()
            on_started()

        try:
            return original_play(self, stream, stop, started, poll)
        finally:
            trace.stopped = monotonic()

    def observe_capture(*args, on_ready=None, **kwargs):
        def ready(now):
            if state.phase == "finished":
                state.phase = "advance"
            if on_ready is not None:
                on_ready(now)

        captured = original_capture(*args, on_ready=ready, **kwargs)
        if captured is not None and state.phase == "recovery":
            state.recovery_attempts += 1
        return captured

    def observe_status(stage, detail):
        if stage == "Speak Now" and state.phase == "recovery":
            state.ready = monotonic()
        original_status(stage, detail)

    def observe_recognized(text, language):
        if state.phase == "recovery":
            phrase, _ = FOLLOWUPS[(state.number - 1) % len(FOLLOWUPS)]
            state.complete_request = language == "en" and normalize(text) == normalize(phrase)
        original_recognized(text, language)

    def observe_answer(text):
        original_assistant(text)
        if state.phase != "recovery":
            return
        _, expected = FOLLOWUPS[(state.number - 1) % len(FOLLOWUPS)]
        trace = state.seed
        requested = state.requested
        state.result = {
            "trial": state.number,
            "method": state.method,
            "expected_method": "button" if state.number <= 15 else "F8",
            "playback_active": trace.started is not None and trace.started <= requested <= trace.stopped
            if trace.stopped is not None else False,
            "software_purge_ms": round(1000 * (trace.stopped - requested), 1)
            if trace.stopped is not None and trace.stopped >= requested else None,
            "generation_active": state.generation_active,
            "generation_closed_with_stop": trace.cancelled,
            "queued_text_chunks_at_press": state.queued,
            "no_later_playback_calls": trace.plays == state.play_count,
            "capture_ready_ms": round(1000 * (state.ready - requested), 1) if state.ready else None,
            "speak_now_ms": round(1000 * (state.shown - requested), 1) if state.shown else None,
            "speak_now_after_ready": bool(state.ready and state.shown and state.shown >= state.ready),
            "exact_followup": state.complete_request,
            "recovery_utterances": state.recovery_attempts,
            "expected_answer_present": bool(re.search(expected, text, re.IGNORECASE)),
        }
        state.phase = "finished"

    class GuidedDashboard(Dashboard):
        source = "button"
        last_guided_stage = None

        def stop_speaking(self):
            trace = state.reply
            if trace is None or state.phase != "seed":
                return super().stop_speaking()
            requested = monotonic()
            active, plays = trace.producing, trace.plays
            queued = 0
            if trace.queue is not None:
                with trace.queue.mutex:
                    queued = sum(kind == "text" for kind, _ in trace.queue.queue)
            state.seed, state.requested, state.method = trace, requested, self.source
            state.generation_active, state.queued, state.play_count = active, queued, plays
            state.recovery_attempts = 0
            state.phase = "recovery"
            if not super().stop_speaking():
                state.phase = "seed"
                return False
            return True

        def _stop_speaking_shortcut(self, key):
            self.source = key
            try:
                return super()._stop_speaking_shortcut(key)
            finally:
                self.source = "button"

        def _show_live_state(self, stage, detail):
            super()._show_live_state(stage, detail)
            if stage == "Speak Now" and state.phase == "recovery" and state.shown is None:
                state.shown = monotonic()
            if stage != self.last_guided_stage:
                self.last_guided_stage = stage
                if stage in {"Thinking", "Speaking", "Interrupted", "Speak Now"}:
                    print(f"Trial {state.number}: {stage}", flush=True)

    root = tk.Tk()
    controller = ApplicationController(command_loop)
    dashboard = GuidedDashboard(root, controller)
    root.title("AETHER AI | Phase 8C.3A physical validation")
    guide = tk.Toplevel(root)
    guide.title("Phase 8C.3A instructions")
    guide.geometry("620x145+15+15")
    guide.attributes("-topmost", True)
    guide.protocol("WM_DELETE_WINDOW", dashboard.close)
    instruction = tk.StringVar(guide)
    tk.Label(guide, textvariable=instruction, wraplength=590, justify="left",
             font=("Segoe UI", 11), padx=12, pady=10).pack(fill="both", expand=True)

    def update_guide():
        if dashboard.closing:
            return
        if state.phase == "advance":
            state.result["automatic_resume_after_answer"] = True
            print(json.dumps(state.result), flush=True)
            state.number += 1
            state.phase = "seed"
            state.ready = state.shown = state.result = None
            state.complete_request = False
        if state.number > 30:
            instruction.set("All 30 trials recorded. Close the AETHER dashboard to end the test.")
            controller.stop_conversation()
            return
        method = "click Stop Speaking (F8) in the bottom audio bar" if state.number <= 15 else (
            "press F8 with the dashboard focused")
        if not dashboard.live_requested:
            message = "In AETHER, click Start Conversation and confirm local microphone use."
        elif state.phase == "seed":
            message = f'When Listening, say: “{SEED}”\nAs soon as you hear AETHER speak, {method}.'
        elif state.phase == "recovery":
            phrase, _ = FOLLOWUPS[(state.number - 1) % len(FOLLOWUPS)]
            message = f'Wait for Speak Now in AETHER, then say: “{phrase}”'
        else:
            message = "Wait while AETHER reopens listening after the follow-up reply."
        instruction.set(f"Trial {state.number}/30 — {method}\n\n{message}")
        root.after(80, update_guide)

    print(f"Ready: {Path(sys.modules[Dashboard.__module__].__file__).resolve()} "
          f"on {root.winfo_screenwidth()}x{root.winfo_screenheight()}; "
          "automatic acoustic interruption is off.", flush=True)
    with (
        patch.object(realtime, "stream_reply", observe_reply),
        patch.object(realtime, "Queue", observe_queue),
        patch.object(OllamaProvider, "stream", observe_stream),
        patch.object(realtime.LocalSentenceVoice, "play", observe_play),
        patch.object(realtime, "capture_utterance", observe_capture),
        patch.object(realtime, "recognized_speech", observe_recognized),
        patch.object(realtime, "assistant_reply", observe_answer),
        patch.object(live, "_status", observe_status),
    ):
        controller.start()
        root.after(0, update_guide)
        root.mainloop()
    if state.result is not None:
        state.result["automatic_resume_after_answer"] = state.phase == "advance"
        print(json.dumps(state.result), flush=True)


if __name__ == "__main__":
    main()
