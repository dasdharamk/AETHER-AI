"""Play Microsoft Edge speech using only in-memory audio."""

import asyncio
import io

import av
import edge_tts
import numpy as np
import sounddevice as sd

from core.controller import activity_scope

VOICE_CHOICES = {
    "ne": ("ne-NP", "ne-NP-HemkalaNeural"),
    "en": ("en-US", "en-US-AriaNeural"),
    "ja": ("ja-JP", "ja-JP-NanamiNeural"),
}


async def available_voices() -> dict[str, str]:
    """Find an available voice for each supported locale in the live catalog."""
    catalog = await asyncio.wait_for(edge_tts.list_voices(), timeout=15)
    selected = {}
    for language, (locale, preferred) in VOICE_CHOICES.items():
        names = sorted(voice["ShortName"] for voice in catalog if voice["Locale"] == locale)
        if names:
            selected[language] = preferred if preferred in names else names[0]
    return selected


async def _synthesize(text: str, voice: str) -> io.BytesIO:
    audio = io.BytesIO()
    async for chunk in edge_tts.Communicate(text, voice).stream():
        if chunk["type"] == "audio":
            audio.write(chunk["data"])
    audio.seek(0)
    return audio


def speak_cloud(text: str, voice: str) -> None:
    """Synthesize a reply and play it through the default audio output."""
    audio = asyncio.run(asyncio.wait_for(_synthesize(text, voice), timeout=20))
    with av.open(audio, format="mp3") as container:
        frames = [frame.to_ndarray().T for frame in container.decode(audio=0)]
        sample_rate = container.streams.audio[0].rate
    if not frames:
        raise RuntimeError("The speech service returned no audio.")
    with activity_scope("speaking"):
        sd.play(np.concatenate(frames), sample_rate, blocking=True)
