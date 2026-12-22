"""Interactive, in-memory speaker and microphone checks for Phase 8C.3."""

import argparse
import re
import sys
import tkinter as tk
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread, Timer
from time import monotonic, process_time
from tkinter import messagebox, ttk
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pythoncom
import sounddevice as sd
import win32process

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_phase8c3 import error_rate, render
from scripts.benchmark_nepali_refinement import system_usage
from core.conversation import Conversation
from core.ollama import OllamaProvider
from voice import listener, live, realtime


PHRASES = {
    "en": "Could you tell me what time the train leaves?",
    "ne": "भोलि बिहान रेल कति बजे छुट्छ?",
    "ja": "明日の朝、電車は何時に出ますか？",
}
EXTENDED_PHRASES = {
    "en-2": "Please remind me to call my friend tomorrow.",
    "ne-2": "आज बेलुका हामी घरमा खाना खान्छौँ।",
    "ja-2": "お手数ですが、もう一度説明していただけますか？",
    "ja-en": "お願いがあります。 Please send me the meeting notes.",
    "ne-en": "एउटा प्रश्न छ। What time does the train leave?",
    "ja-formal": "会議は午後三時より第二会議室にて行われます。",
    "ja-keigo": "お手数をおかけしますが、ご確認いただけますでしょうか。",
    "ja-kansai": "そんなん知らへんし、明日聞いたらええやん。",
    "ja-learner": "昨日、友達と駅に行くしました。",
    "noise": PHRASES["en"],
}
STABILIZATION_CASES = (
    ("English · Conversation", (("en", "I put the spare keys in the kitchen drawer."),)),
    ("Nepali · Conversation", (("ne", "हामी भोलि बिहान बसमा जान्छौँ।"),)),
    ("Japanese · Conversation", (("ja", "明日の午後、駅の前で会いましょう。"),)),
    ("English · Deliberate grammar mistake", (("en", "My brother don't like coffee, but he drink tea."),)),
    ("Nepali · Conversation", (("ne", "के तपाईं मलाई बाटो देखाउन सक्नुहुन्छ?"),)),
    ("Japanese · Deliberate grammar mistake", (("ja", "昨日、図書館で本を読むしました。"),)),
    ("Japanese to English", (("ja", "明日の予定を確認します。"), ("en", "Please leave the door open."))),
    ("Nepali to English", (("ne", "मलाई एउटा कुरा सोध्नु छ।"), ("en", "Where did you put my bag?"))),
)
STABILIZATION_TRIALS = {f"stabilize-{i}": case for i, case in enumerate(STABILIZATION_CASES, 1)}
TARGETED_TRIALS = {
    "target-ja-en": ("Japanese to English", (("ja", "窓を閉めてください。"), ("en", "It is getting cold outside."))),
    "target-ne-en": ("Nepali to English", (("ne", "मलाई अलि समय दिनुहोस्।"), ("en", "I am almost ready."))),
    "target-unclear": ("Deliberately unclear first clause", (("ne", "कृपया मलाई फेरि भन्नुहोस्।"),
                                                               ("en", "Please bring the red notebook."))),
    "target-grammar": ("English · Deliberate grammar mistake",
                       (("en", "Yesterday my sister go to the market and buy apples."),)),
}
STABILIZATION_TRIALS.update(TARGETED_TRIALS)


def mixed_errors(phrases, text):
    english = re.search(r"[A-Za-z]", text)
    boundary = english.start() if english else len(text)
    return (error_rate(phrases[0][1], text[:boundary]), error_rate(phrases[1][1], text[boundary:]))
TTS_PHRASE = "नमस्ते। तपाईंलाई आज कस्तो छ?"
INTERRUPTION = "Excuse me, please stop for a moment."
RECOVERY = "Could you tell me what time the train leaves?"
OLLAMA_REQUEST = "What is seventeen plus twenty-five?"
OLLAMA_FOLLOWUP = "What is six times seven?"
TARGET_INTERRUPTS = {
    "ollama-interrupt-a": ("Please calculate nine plus fourteen.", "What is eight plus five?", r"23|twenty[- ]three"),
    "ollama-interrupt-b": ("Tell me the answer to six times eight.", "What is twenty minus seven?", r"48|forty[- ]eight"),
}
FOCUSED_INTERRUPTS = {
    "focus-a": ("Can you add twelve and nineteen for me?", "What is five plus five?", r"31|thirty[- ]one"),
    "focus-b": ("Please tell me what seven times nine is.", "What is four plus eight?", r"63|sixty[- ]three"),
    "focus-c": ("How much is fifty minus seventeen?", "What is nine plus nine?", r"33|thirty[- ]three"),
    "focus-d": ("Could you divide eighty-four by seven?", "What is six plus seven?", r"12|twelve"),
    "focus-e": ("What do I get if I add twenty-six and eighteen?", "What is five times four?", r"44|forty[- ]four"),
}
RESUME_INTERRUPTS = {
    "resume-a": (
        "Wait, how long is a ninety-minute movie in hours?",
        "What day comes after Friday?",
        r"1[.]5|one and a half|an hour and a half|one hour and thirty minutes",
    ),
    "resume-b": (
        "Hold on, how many slices do we get from two pizzas cut into eight slices each?",
        "How many minutes are in half an hour?",
        r"16|sixteen",
    ),
    "resume-c": (
        "Actually, if we leave at ten and drive for two hours, when do we arrive?",
        "How many days are in a week?",
        r"12(?::00)?|twelve|noon",
    ),
}
FOCUSED_REVIEW = {
    "review-repeat": ("Unclear speech · Default repeat", (("en", "Please tell me what time the library closes."),)),
    "review-decline": ("Uncertain speech · Decline transcript", (("en", "Could you tell me today's date?"),)),
    "review-accept": ("Uncertain speech · Approve transcript", (("en", "What time is it right now?"),)),
    "review-grammar": ("Learner grammar · Preserve wording", (("en", "My friend go home early and cook dinner yesterday."),)),
}
STABILIZATION_TRIALS.update(FOCUSED_REVIEW)
INTERRUPTION_TRIALS = TARGET_INTERRUPTS | FOCUSED_INTERRUPTS | RESUME_INTERRUPTS


def output(samples, source_rate):
    device = sd.default.device[1]
    rate = int(sd.query_devices(device, kind="output")["default_samplerate"])
    if source_rate != rate:
        samples = np.interp(np.arange(round(len(samples) * rate / source_rate)) * source_rate / rate,
                            np.arange(len(samples)), samples)
    stereo = np.repeat(samples.astype("float32")[:, None], 2, axis=1)
    sd.play(stereo, rate, device=device, blocking=True)


def cue(start):
    rate = 44_100
    frequency = 880 if start else 520
    t = np.arange(round(rate * .35)) / rate
    envelope = np.minimum(1, np.minimum(t, t[-1] - t) / .025)
    tone = .32 * envelope * np.sin(2 * np.pi * frequency * t)
    output(np.concatenate((tone, np.zeros(round(rate * .14)), tone)) if start else tone, rate)


def background_noise():
    device = sd.default.device[1]
    rate = int(sd.query_devices(device, kind="output")["default_samplerate"])
    rng = np.random.default_rng(83)
    random = rng.normal(size=rate)
    # Repeating, band-limited noise at a fixed digital level.
    spectrum = np.fft.rfft(random)
    spectrum[650:] = 0
    band = np.fft.irfft(spectrum, n=rate)
    samples = (band / np.std(band) * .025).astype("float32")
    sd.play(np.repeat(samples[:, None], 2, axis=1), rate, device=device, loop=True)


def interruption_check(stop, notices, rate, device_name):
    class LocalReply:
        def stream(self, messages, turn, *, warm):
            yield ("Aether is reading aloud so you can interrupt this sentence whenever you are ready. "
                   "This test continues for a little while so there is time to speak over the voice, "
                   "and the laptop will return to listening once the voice has stopped.")

    measures = {}
    resumed = []

    def handoff(prefix, read, purged_at):
        notices.put("Interrupted · finish your first phrase, then pause")
        return live.capture_utterance(stop, None, rate, device_name, prefix=prefix, read_block=read,
                                      on_ready=lambda now: resumed.append((now - purged_at) * 1000))

    notices.put("AETHER is about to speak. Once you hear the voice, interrupt with the first phrase.")
    pythoncom.CoInitialize()
    try:
        _, prefix, first_audio, _, _, _ = realtime.stream_reply(
            SimpleNamespace(provider=LocalReply()), [], stop, language="en", device_id=None,
            input_rate=rate, warm=False, handoff=handoff, metrics=measures,
        )
    finally:
        pythoncom.CoUninitialize()
    if first_audio is None:
        return "AETHER playback did not start. Interruption and recovery could not be measured."

    findings = ["Interruption not detected"]
    if prefix:
        delay = (measures["playback_end"] - measures["interruption_onset"]) * 1000
        findings = [f"Interruption detected · playback stopped in {delay:.0f} ms"]
        if resumed:
            findings.append(f"same-stream listening {resumed[0]:.0f} ms")
        if utterance := measures.pop("utterance", None):
            notices.put("Checking interruption phrase locally")
            text, detected = listener.transcribe_pcm(utterance.pcm, rate, live=True, should_stop=stop.is_set)
            findings.append(f"interrupt Auto {detected or 'none'} · error {error_rate(INTERRUPTION, text):.0%}")
        else:
            findings.append("no completed interruption clip")
    if screening := measures.get("barge_screening"):
        screened, echo, voiced, longest, gaps = screening
        findings.append(f"screened {screened} · echo/guard {echo} · qualified {voiced} · longest run {longest} · resets {gaps}")
    if stop.is_set():
        return " · ".join(findings + ["recovery window timed out"])
    notices.put("Playback stopped. Wait for Speak now, then say the second phrase.")
    end = measures.get("playback_end", monotonic())
    if stop.wait(.08 if prefix else live.ECHO_GUARD):
        return " · ".join(findings + ["recovery window timed out"])

    def ready(now):
        findings.append(f"new listening stream {(now - end) * 1000:.0f} ms after playback")
        notices.put(("armed", None))

    followup = live.capture_utterance(stop, None, rate, device_name, on_ready=ready)
    if followup:
        notices.put("Microphone closed · checking follow-up locally")
        text, detected = listener.transcribe_pcm(followup.pcm, rate, live=True, should_stop=stop.is_set)
        findings.append(f"follow-up Auto {detected or 'none'} · error {error_rate(RECOVERY, text):.0%}")
    else:
        findings.append("no completed follow-up")
    return " · ".join(findings)


def realtime_validation(trial, stop, notices, rate, device_name):
    request, followup, expected = INTERRUPTION_TRIALS.get(trial, (OLLAMA_REQUEST, OLLAMA_FOLLOWUP, r"42|forty[- ]two"))
    class EchoReply:
        def stream(self, messages, turn, *, warm):
            yield ("Aether is reading a longer sentence for the speaker echo test, and it will keep reading "
                   "for a few seconds while you stay quiet and wait for the listening indicator.")

    class TrackedOllama(OllamaProvider):
        def stream(self, messages, turn, *, warm=False):
            self.cancelled = False
            self.chunks = 0
            try:
                with_stream = super().stream(messages, turn, warm=warm)
                try:
                    for chunk in with_stream:
                        self.chunks += 1
                        yield chunk
                finally:
                    with_stream.close()
            finally:
                self.cancelled = turn.cancelled.is_set()

    echo_only = trial == "echo"
    provider = EchoReply() if echo_only else TrackedOllama()
    chat = Conversation(provider)
    measurements = {}
    recovery = []
    start_time, start_cpu = monotonic(), process_time()
    initial_usage = system_usage()
    peak_system_ram = initial_usage[2]
    sampling_done = Event()

    def sample_ram():
        nonlocal peak_system_ram
        while not sampling_done.wait(.25):
            peak_system_ram = max(peak_system_ram, system_usage()[2])

    sampler = Thread(target=sample_ram, name="AETHER system resource sampler", daemon=True)
    sampler.start()

    def handoff(prefix, read, purged_at):
        notices.put("Playback interrupted · finish the question and pause")
        return live.capture_utterance(stop, None, rate, device_name, prefix=prefix, read_block=read,
                                      on_ready=lambda now: recovery.append((now - purged_at) * 1000))

    def play(messages, metrics, collect=None):
        return realtime.stream_reply(chat, messages, stop, language="en", device_id=None,
                                     input_rate=rate, warm=False, handoff=collect, metrics=metrics)

    pythoncom.CoInitialize()
    try:
        if echo_only:
            notices.put("Echo-only playback · stay quiet")
            _, prefix, first_audio, _, playback, _ = play([], measurements)
            if first_audio is None:
                return "Playback did not start. Echo rejection is unverified."
            if prefix:
                result = f"False interruption during {playback / 1000:.2f} s playback"
            else:
                notices.put("Stay quiet · observing recovery for four seconds")
                stop.wait(live.ECHO_GUARD)
                if stop.is_set():
                    return "Echo-only test stopped"
                deadline = Timer(4, stop.set)
                deadline.start()
                try:
                    extra = live.capture_utterance(stop, None, rate, device_name,
                                                   on_ready=lambda now: recovery.append(
                                                       (now - measurements["playback_end"]) * 1000))
                finally:
                    deadline.cancel()
                result = (f"{playback / 1000:.2f} s playback · no false interruption · "
                          f"{'unexpected endpoint' if extra else 'no false endpoint'} in 4 s after playback")
                if recovery:
                    result += f" · listening reopened {recovery[0]:.0f} ms after playback"
        else:
            status = provider.status()
            if "installed" not in status and "loaded" not in status:
                return f"Local Ollama unavailable · {status}"
            seed = [
                {"role": "system", "content": "Read aloud for a speech interruption test. Start with one short "
                 "complete sentence, then write a long continuous paragraph in English."},
                {"role": "user", "content": "Explain how a bicycle works in as much detail as possible."},
            ]
            notices.put("Waiting for real local Ollama speech · interrupt as soon as you hear the voice")
            _, prefix, first_audio, _, _, _ = play(seed, measurements, handoff)
            if first_audio is None:
                return "Ollama playback did not start. Physical interruption is unverified."
            if not prefix:
                result = "No interruption detected · Ollama stream finished normally"
            else:
                onset = measurements["interruption_onset"]
                result = (f"Playback stopped {(measurements['playback_end']-onset)*1000:.0f} ms after onset"
                          f" · active Ollama stream {'cancelled' if provider.cancelled else 'already finished'}")
                if recovery:
                    result += f" · same-stream listening {recovery[0]:.0f} ms after playback"
                utterance = measurements.pop("utterance", None)
                if utterance:
                    notices.put("Checking interrupted request locally")
                    text, detected = listener.transcribe_pcm(utterance.pcm, rate, live=True,
                                                              should_stop=stop.is_set)
                    request_error = error_rate(request, text)
                    onset_words = re.findall(r"[a-z]+", text.lower())[:2] == re.findall(r"[a-z]+", request.lower())[:2]
                    result += (f" · interrupted request {detected or 'none'} / {request_error:.0%} error"
                               f" · opening words {'yes' if onset_words else 'no'}"
                               f" · complete reference match {'yes' if request_error == 0 else 'no'}")
                    if text and detected == "en" and not stop.is_set():
                        listener.release_model()
                        messages, _ = chat.messages(text, detected, spoken=True)
                        notices.put("Playing Ollama’s answer to the captured request")
                        answer_metrics = {}
                        answer, _, output_start, _, _, _ = play(messages, answer_metrics)
                        answer_check = re.search(rf"\b(?:{expected})\b", answer, re.IGNORECASE)
                        result += f" · expected answer present: {'yes' if answer_check else 'no'}"
                        result += f" · response playback {'started' if output_start is not None else 'unverified'}"
                        if trial in RESUME_INTERRUPTS:
                            notices.put(("answer", answer))
                        if output_start is not None:
                            measurements["playback_end"] = answer_metrics["playback_end"]
                else:
                    result += " · interrupted request not captured"
            if not stop.is_set() and not stop.wait(live.ECHO_GUARD):
                reopened = []

                def ready(now):
                    reopened.append((now - measurements["playback_end"]) * 1000)
                    notices.put(("armed", None))

                notices.put("After playback · wait for Speak now, then say the second question")
                utterance = live.capture_utterance(stop, None, rate, device_name, on_ready=ready)
                if reopened:
                    result += f" · listening reopened {reopened[0]:.0f} ms after playback"
                if utterance:
                    notices.put("Checking recovery question locally")
                    text, detected = listener.transcribe_pcm(utterance.pcm, rate, live=True,
                                                              should_stop=stop.is_set)
                    result += f" · follow-up {detected or 'none'} / {error_rate(followup, text):.0%} error"
                else:
                    result += " · no complete follow-up"
    finally:
        pythoncom.CoUninitialize()
        sampling_done.set()
        sampler.join()
    if counts := measurements.get("barge_screening"):
        result += f" · screened/echo/qualified/longest/gaps {counts}"
    if resets := measurements.get("barge_candidate_resets"):
        result += f" · echo/weak/window resets {resets}"
    memory = win32process.GetProcessMemoryInfo(win32process.GetCurrentProcess())
    final_usage = system_usage()
    system_cpu = (final_usage[0] - initial_usage[0]) / max(1, final_usage[1] - initial_usage[1])
    return (f"{result} · wall {monotonic()-start_time:.2f} s · Python CPU {process_time()-start_cpu:.2f} s"
            f" · Python peak RAM {memory['PeakWorkingSetSize'] / 2**20:.0f} MiB"
            f" · total system CPU {system_cpu:.0%} · sampled system peak RAM {peak_system_ram / 2**30:.2f} GiB")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", choices=("speaker", "levels", *PHRASES, *EXTENDED_PHRASES,
                                          *STABILIZATION_TRIALS, "interrupt", "guided", "extended", "final",
                                          "stabilization", "echo", "ollama-interrupt", *INTERRUPTION_TRIALS,
                                          "realtime-validation", "targeted-validation", "targeted-retry", "focused",
                                          "resume-physical"))
    parser.add_argument("--from", dest="resume_at", help="Start the guided sequence at this trial")
    parser.add_argument("--prior", choices=tuple(PHRASES), help="Last accepted language when resuming")
    args = parser.parse_args()
    previous = {"language": args.prior}
    root = tk.Tk()
    root.title("AETHER AI · Local audio validation")
    root.geometry("710x460")
    root.attributes("-topmost", True)
    try:
        if args.trial not in ("guided", "extended", "final", "stabilization", "realtime-validation",
                              "targeted-validation", "targeted-retry", "focused", "resume-physical"):
            run_trial(root, args.trial)
            return
        sequence = ["levels", *PHRASES]
        if args.trial == "extended":
            sequence += ["en-2", "ne-2", "ja-2", "ja-en", "ne-en"]
        if args.trial == "final":
            sequence += [*EXTENDED_PHRASES, "interrupt", "speaker"]
        if args.trial == "stabilization":
            sequence = [key for key in STABILIZATION_TRIALS if key.startswith("stabilize-")]
        if args.trial == "realtime-validation":
            sequence = ["echo", "ollama-interrupt"]
        if args.trial == "targeted-validation":
            sequence = ["echo", *TARGET_INTERRUPTS, *TARGETED_TRIALS]
        if args.trial == "targeted-retry":
            sequence = ["target-ja-en", "target-grammar"]
        if args.trial == "focused":
            sequence = ["echo", *FOCUSED_INTERRUPTS, *FOCUSED_REVIEW]
        if args.trial == "resume-physical":
            sequence = [*RESUME_INTERRUPTS, *FOCUSED_REVIEW]
        if args.resume_at is not None:
            if args.resume_at not in sequence:
                parser.error(f"{args.resume_at!r} is not in this sequence")
            sequence = sequence[sequence.index(args.resume_at):]
        for index, trial in enumerate(sequence):
            if not run_trial(root, trial, has_next=index < len(sequence) - 1, previous=previous):
                break
    finally:
        root.destroy()


def run_trial(root, trial, *, has_next=False, previous=None):
    stop = Event()
    notices = SimpleQueue()
    advance = False
    worker_thread = None
    poll_id = None
    speak_prompt_id = None
    panel = ttk.Frame(root, padding=24)
    panel.pack(fill="both", expand=True)
    title = {"speaker": "Speaker and Nepali voice", "levels": "Microphone level check", "en": "English recognition",
             "ne": "Nepali recognition", "ja": "Japanese recognition", "en-2": "English follow-up",
             "ne-2": "Nepali follow-up", "ja-2": "Japanese follow-up", "ja-en": "Japanese to English",
             "ne-en": "Nepali to English", "ja-formal": "Japanese · Formal speech",
             "ja-keigo": "Japanese · Keigo", "ja-kansai": "Japanese · Kansai wording",
             "ja-learner": "Japanese · Learner grammar", "noise": "English · Background noise",
             "interrupt": "Real-time interruption and listening recovery", "echo": "Speaker echo only",
             "ollama-interrupt": "Live Ollama interruption and recovery"}.get(trial)
    stabilization = STABILIZATION_TRIALS.get(trial)
    ollama_trial = trial == "ollama-interrupt" or trial in INTERRUPTION_TRIALS
    if ollama_trial and title is None:
        title = "Live Ollama interruption " + trial[-1].upper()
    if stabilization:
        title = stabilization[0]
    ttk.Label(panel, text=title, font=("Segoe UI", 21, "bold")).pack(anchor="w")
    instructions = {
        "speaker": "Click Start. Listen for two high tones, then the same Nepali sentence at normal speed (A) "
                   "and slower speed (B). A low tone ends the test. The microphone stays closed.",
        "levels": "Click Start. After the first cue, stay quiet while the screen says Quiet. "
                  "When the screen says Speak, count from one to five at a normal volume.",
        "noise": "The laptop will play low steady noise. Wait silently during the noise-only interval. "
                 "When the screen says Speak now, read the sentence once.",
        "interrupt": "Once AETHER starts talking, say the first line over its speech. Pause after that line. "
                     "When the screen says Speak now, say the second line.",
        "echo": "Stay silent for the whole trial, including the four seconds after playback. "
                "The microphone will screen the built-in speakers for echo.",
        "ollama-interrupt": "As soon as you hear AETHER start speaking, ask the first question over its voice. "
                            "Pause for the answer. When the screen says Speak now, ask the second question.",
    }.get("ollama-interrupt" if ollama_trial else trial, "Click Start. After the two high tones, wait for Speak now. Say the sentence once "
                 "and pause. A low tone means the microphone has closed.")
    if trial in RESUME_INTERRUPTS:
        instructions = ("After the two high tones, wait for AETHER to speak. Let it say a few words, then say "
                        "the first line while it is still speaking. Finish your question and pause. When "
                        "Speak now appears, say the second line. The low tone marks the end of the test.")
    if trial in ("ja-en", "ne-en") or (stabilization and len(stabilization[1]) > 1):
        instructions += " Pause for about three quarters of a second where the language changes."
    if trial == "ja-learner":
        instructions += " Keep the grammar as written."
    if trial == "target-unclear":
        instructions += " Deliberately mumble the first clause, then say the English clause clearly."
    if trial in ("target-grammar", "review-grammar"):
        instructions += " Keep the grammar as written."
    if trial in ("review-repeat", "review-decline", "review-accept"):
        instructions += " Mumble the middle words deliberately, while keeping your usual speaking volume."
    if trial == "review-decline":
        instructions += " If a transcript appears, choose Decline."
    if trial == "review-accept":
        instructions += " If a transcript appears, choose Approve for this diagnostic only."
    ttk.Label(panel, text=instructions, font=("Segoe UI", 12), wraplength=650).pack(anchor="w", pady=10)
    phrase = TTS_PHRASE if trial == "speaker" else PHRASES.get(trial, EXTENDED_PHRASES.get(trial, ""))
    if trial == "interrupt":
        phrase = f"During playback · {INTERRUPTION}\nAfter recovery · {RECOVERY}"
    if ollama_trial:
        question, followup, _ = INTERRUPTION_TRIALS.get(trial, (OLLAMA_REQUEST, OLLAMA_FOLLOWUP, ""))
        phrase = f"During playback · {question}\nAfter recovery · {followup}"
    if stabilization:
        phrase = " ".join(text for _, text in stabilization[1])
    ttk.Label(panel, text=phrase, font=("Segoe UI", 15), wraplength=650).pack(anchor="w")
    status = tk.StringVar(value="Ready")
    ttk.Label(panel, textvariable=status, font=("Segoe UI", 13, "bold"),
              wraplength=650).pack(anchor="w", pady=18)

    review_choices = []
    playback_answers = []

    def approve_candidate(prompt):
        ready = Event()
        answer = []
        notices.put(("review", (prompt, ready, answer)))
        while not stop.is_set():
            if ready.wait(.1):
                choice = answer[0]
                review_choices.append(choice)
                return "yes" if choice else "no"
        return "no"

    def worker():
        try:
            for seconds in range(5, 0, -1):
                notices.put(f"Starting in {seconds}…")
                if stop.wait(1):
                    return
            notices.put("Listen for the cue")
            play_cue(True)
            if trial == "speaker":
                for label, speed in (("A · Normal", 175), ("B · Slower", 135)):
                    if stop.is_set():
                        return
                    notices.put(label)
                    if stop.wait(.45):
                        return
                    pcm, rate = render("ne", TTS_PHRASE, words_per_minute=speed)
                    output(np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768, rate)
                play_cue(False)
                notices.put("Choose which sample was clearer, or select Neither / unheard.")
                notices.put(("rating", None))
                return
            else:
                device = listener.input_device()
                rate = int(device["default_samplerate"])
                if stop.wait(.25):
                    return
                if trial == "levels":
                    chunks = SimpleQueue()

                    def measure(pcm, *_):
                        data = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
                        chunks.put((float(np.std(data)), float(np.max(np.abs(data)))))

                    notices.put("Quiet · measuring ambient sound")
                    with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16",
                                           blocksize=round(rate * .05), callback=measure):
                        if stop.wait(2):
                            return
                        quiet = drain(chunks)
                        notices.put("Speak · count from one to five")
                        if stop.wait(5):
                            return
                        speaking = drain(chunks)
                    play_cue(False)
                    ambient = listener._dbfs(np.median([level for level, _ in quiet])) if quiet else None
                    vocal = listener._dbfs(max(level for level, _ in speaking)) if speaking else None
                    peak = listener._dbfs(max(level for _, level in speaking)) if speaking else None
                    summary = (f"{rate} Hz mono · ambient {ambient:.1f} dBFS · max speech RMS {vocal:.1f} dBFS"
                               f" · peak {peak:.1f} dBFS") if quiet and speaking else "No input blocks arrived."
                elif trial in ("interrupt", "echo") or ollama_trial:
                    deadline = Timer(120 if ollama_trial else 40, stop.set)
                    deadline.start()
                    try:
                        if trial == "interrupt":
                            summary = interruption_check(stop, notices, rate, device["name"])
                        else:
                            summary = realtime_validation(trial, stop, notices, rate, device["name"])
                    finally:
                        deadline.cancel()
                    play_cue(False)
                else:
                    deadline = Timer(15, stop.set)
                    deadline.start()
                    room_started = []

                    def armed(now):
                        room_started.append(now)
                        notices.put(("armed", None))

                    try:
                        if trial == "noise":
                            background_noise()
                        utterance = live.capture_utterance(stop, None, rate, device["name"],
                                                           on_ready=armed)
                    finally:
                        deadline.cancel()
                        if trial == "noise":
                            sd.stop()
                    play_cue(False)
                    summary = "No complete utterance in 15 seconds."
                    if utterance is not None:
                        notices.put("Microphone closed · transcribing locally")
                        prior = previous.get("language") if previous is not None else None
                        captured = np.frombuffer(utterance.pcm, dtype="<i2").astype("float32") / 32768
                        rms = listener._dbfs(float(np.sqrt(np.mean(captured ** 2))))
                        peak = listener._dbfs(float(np.max(np.abs(captured))))
                        start_time, start_cpu = monotonic(), process_time()
                        if trial in ("review-decline", "review-accept"):
                            token = listener.transcript_review.set(True)
                            try:
                                with patch.object(listener, "confirm", side_effect=approve_candidate):
                                    text, detected = listener.transcribe_pcm(
                                        utterance.pcm, rate, live=True, prior_language=prior, should_stop=stop.is_set)
                            finally:
                                listener.transcript_review.reset(token)
                        else:
                            text, detected = listener.transcribe_pcm(utterance.pcm, rate, live=True,
                                                                      prior_language=prior, should_stop=stop.is_set)
                        auto_time, auto_cpu = monotonic() - start_time, process_time() - start_cpu
                        if previous is not None and text and detected in live.LANGUAGES:
                            previous["language"] = detected
                        duration = (utterance.ended_at - utterance.last_speech_at) * 1000
                        summary = (f"Auto {detected or 'none'} · character error {error_rate(phrase, text):.0%} "
                                   f"· endpoint {duration:.0f} ms")
                        explicit_text = ""
                        if (stabilization and len(stabilization[1]) == 1
                                and trial not in ("review-repeat", "review-decline", "review-accept")
                                and not stop.is_set()):
                            notices.put("Microphone closed · comparing explicit language locally")
                            code = stabilization[1][0][0]
                            start_time, start_cpu = monotonic(), process_time()
                            explicit_text, _ = listener.transcribe_pcm(utterance.pcm, rate, code, live=True,
                                                                       should_stop=stop.is_set)
                            summary += (f" · explicit {code} error {error_rate(phrase, explicit_text):.0%}"
                                        f", {monotonic()-start_time:.2f} s / {process_time()-start_cpu:.2f} CPU s")
                        if stabilization and len(stabilization[1]) == 2 and text:
                            first_error, second_error = mixed_errors(stabilization[1], text)
                            summary += f" · clause errors {first_error:.0%} / {second_error:.0%}"
                        if not text:
                            summary += " · no transcript, please repeat"
                        if trial in ("target-grammar", "review-grammar"):
                            def kept_grammar(value):
                                words = " ".join(re.findall(r"[a-z]+", value.lower()))
                                if trial == "review-grammar":
                                    return "friend go" in words and "and cook" in words
                                return "sister go" in words and "and buy" in words
                            summary += (f" · both deliberate grammar forms retained Auto {kept_grammar(text)}"
                                        f" / explicit {kept_grammar(explicit_text)}")
                        if trial in ("review-decline", "review-accept"):
                            choice = ("approved" if review_choices[0] else "declined") if review_choices else "not offered"
                            summary += f" · review {choice} · routing eligibility {'yes' if text and detected in live.LANGUAGES else 'no'}"
                        if stabilization:
                            memory = win32process.GetProcessMemoryInfo(win32process.GetCurrentProcess())
                            summary += (f" · Auto {auto_time:.2f} s / {auto_cpu:.2f} CPU s · peak RAM "
                                        f"{memory['PeakWorkingSetSize'] / 2**20:.0f} MiB"
                                        f" · raw RMS {rms:.1f}, peak {peak:.1f} dBFS")
                        if trial == "noise" and room_started:
                            summary += (" · noise-only false endpoint" if utterance.ended_at < room_started[0] + 3
                                        else " · no endpoint during the 3 s noise-only interval")
                        difference = f"\nExplicit: {explicit_text}" if explicit_text else ""
                        notices.put(f"{summary}\n{text}{difference}")
            print(f"{trial}: {summary}", flush=True)
            notices.put(("done", summary))
        except Exception as error:
            print(f"Audio check failed: {error}", flush=True)
            notices.put(("done", f"Audio check failed: {error}"))

    def drain(queue):
        values = []
        while not queue.empty():
            values.append(queue.get_nowait())
        return values

    def play_cue(starting):
        try:
            cue(starting)
        except sd.PortAudioError as error:
            print(f"{trial}: cue unavailable ({error})", flush=True)

    def begin():
        nonlocal worker_thread
        start.configure(state="disabled")
        worker_thread = Thread(target=worker, name="AETHER audio validation")
        worker_thread.start()

    def update():
        nonlocal poll_id, speak_prompt_id
        try:
            while True:
                message = notices.get_nowait()
                if isinstance(message, tuple):
                    if message[0] == "answer":
                        playback_answers.append(message[1])
                        continue
                    if message[0] == "review":
                        prompt, ready, answer = message[1]
                        answer.append(messagebox.askyesno("Review uncertain transcript", prompt, parent=root))
                        ready.set()
                        continue
                    if message[0] == "armed":
                        status.set("Stay quiet while the microphone checks room level")
                        speak_prompt_id = root.after(3000 if trial == "noise" else 550, show_speak_prompt)
                        continue
                    if message[0] == "rating":
                        for rating in ("A · Normal", "B · Slower", "Both clear", "Neither / unheard"):
                            ttk.Button(rating_buttons, text=rating,
                                       command=lambda value=rating: submit_rating(value)).pack(side="left", padx=3)
                        rating_buttons.pack(anchor="w", pady=8)
                        continue
                    if not status.get().startswith(message[1]):
                        status.set(message[1])
                    if playback_answers:
                        status.set(f"{status.get()}\nLocal answer: {playback_answers[-1]}")
                    close.configure(text="Close")
                    if has_next:
                        start.configure(text="Next test", state="normal", command=next_trial)
                        start.focus_set()
                else:
                    status.set(message)
        except Empty:
            poll_id = root.after(60, update)

    def show_speak_prompt():
        nonlocal speak_prompt_id
        speak_prompt_id = None
        if status.get().startswith("Stay quiet"):
            status.set("Speak now")

    def exit_window():
        stop.set()
        sd.stop()
        if poll_id is not None:
            root.after_cancel(poll_id)
        if speak_prompt_id is not None:
            root.after_cancel(speak_prompt_id)
        root.quit()

    def next_trial():
        nonlocal advance
        advance = True
        exit_window()

    def submit_rating(value):
        print(f"speaker: clarity rating {value}", flush=True)
        rating_buttons.destroy()
        status.set(f"Playback feedback recorded · {value}")
        close.configure(text="Close")

    rating_buttons = ttk.Frame(panel)
    start = ttk.Button(panel, text="Start test", command=begin)
    start.pack(side="left")
    close = ttk.Button(panel, text="Stop and close", command=exit_window)
    close.pack(side="left", padx=10)
    root.protocol("WM_DELETE_WINDOW", exit_window)
    update()
    root.mainloop()
    if worker_thread is not None:
        worker_thread.join()
    panel.destroy()
    return advance


if __name__ == "__main__":
    main()
