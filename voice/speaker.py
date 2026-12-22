import pyttsx3
from locale import windows_locale
from time import monotonic

from win32com.client import Dispatch

from core.controller import activity_notifier


def _matching_voice(voice, language):
    def matches(token):
        locales = (windows_locale.get(int(code, 16), "") for code in token.GetAttribute("Language").split(";")
                   if code.strip())
        return any(locale.split("_")[0].lower() == language for locale in locales)

    token = next((token for token in voice.GetVoices() if matches(token)), None)
    if token is None:
        raise RuntimeError(f"No installed offline Windows voice for {language}. The reply remains in chat.")
    return token


def _run_speech(engine, text: str) -> None:
    notify = activity_notifier()
    callbacks = []
    speaking = False

    def started(**_):
        nonlocal speaking
        speaking = True
        notify("speaking")

    def stopped(**_):
        nonlocal speaking
        if speaking:
            speaking = False
            notify(None)

    try:
        if notify is not None:
            callbacks.append(engine.connect("started-utterance", started))
            callbacks.append(engine.connect("finished-utterance", stopped))
        engine.say(text)
        engine.runAndWait()
    finally:
        stopped()
        for callback in callbacks:
            engine.disconnect(callback)


def speak(text: str) -> None:
    """Speak text using the default Windows voice and wait for it to finish."""
    _run_speech(pyttsx3.init(driverName="sapi5"), text)


def speak_localized(text: str, language: str) -> None:
    """Speak a vision reply offline without changing the default chat voice."""
    if language == "ne":
        # The caller already prints the localized reply. The portable runtime crashed.
        return
    engine = pyttsx3.init(driverName="sapi5")
    voice = next((
        voice for voice in engine.getProperty("voices")
        if any(code.replace("_", "-").casefold().split("-")[0] == language for code in voice.languages)
    ), None)
    if voice is None:
        raise RuntimeError(f"No installed Windows speech voice for {language}.")
    previous = engine.getProperty("voice")
    try:
        engine.setProperty("voice", voice.id)
        _run_speech(engine, text)
    finally:
        engine.setProperty("voice", previous)


def speak_conversation(text: str, language: str, stop) -> None:
    """Play plain text through a matching local SAPI voice at its normal rate."""
    if stop.is_set():
        return
    voice = Dispatch("SAPI.SpVoice")
    voice.Voice = _matching_voice(voice, language)
    voice.Rate = 0
    # Async plus plain text. Ollama output must never be interpreted as SAPI markup.
    if stop.is_set():
        return
    voice.Speak(text, 1 | 16)
    while not voice.WaitUntilDone(40):
        if stop.is_set():
            voice.Speak("", 1 | 2 | 16)
            return


class LocalSentenceVoice:
    sample_rate = 48_000

    def __init__(self, language):
        self.synthesizer = Dispatch("SAPI.SpVoice")
        self.player = Dispatch("SAPI.SpVoice")
        token = _matching_voice(self.synthesizer, language)
        self.synthesizer.Voice = token
        self.synthesizer.Rate = 1

    def render(self, text):
        stream = Dispatch("SAPI.SpMemoryStream")
        stream.Format.Type = 38  # 48 kHz, 16-bit mono PCM.
        self.synthesizer.AudioOutputStream = stream
        self.synthesizer.Speak(text, 16)  # Plain text even if the model emits markup.
        pcm = bytes(stream.GetData())
        if not pcm:
            raise RuntimeError("Windows speech synthesis returned no audio.")
        stream.Seek(0, 0)
        return stream, pcm

    def output_name(self):
        output = self.player.AudioOutput
        if output is None:
            raise RuntimeError("Windows has no speech output device selected.")
        return output.GetDescription()

    def play(self, stream, stop, on_started, poll):
        if stop.is_set():
            return
        started = False
        completed = False
        deadline = monotonic() + 60
        try:
            self.player.SpeakStream(stream, 1)
            while not stop.is_set():
                if not started and self.player.Status.RunningState == 2:
                    on_started()
                    started = True
                poll()
                if stop.is_set():
                    return
                if self.player.WaitUntilDone(20):
                    result = self.player.Status.LastHResult
                    if result & 0x80000000:
                        raise RuntimeError(f"Windows speech output failed (0x{result & 0xffffffff:08X}).")
                    completed = True
                    return
                if monotonic() >= deadline:
                    raise TimeoutError("Windows speech output did not finish.")
        finally:
            if not completed:
                try:
                    self.player.Speak("", 1 | 2 | 16)
                except Exception:
                    # Preserve the playback error if the device also fails during cleanup.
                    if stop.is_set():
                        raise
