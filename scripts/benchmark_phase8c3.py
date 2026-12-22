"""Measure local Whisper on synthesized speech, without opening audio devices."""

import io
import os
import subprocess
import sys
import wave
from contextlib import redirect_stdout
from pathlib import Path
from time import perf_counter
from unicodedata import category, normalize

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("AETHER_BENCHMARK_SOURCE", str(ROOT)))

from voice import listener, model_files


CASES = (
    ("English", (("en", "Could you tell me what time the train leaves?"),)),
    ("Nepali", (("ne", "भोलि बिहान रेल कति बजे छुट्छ?"),)),
    ("Japanese N5", (("ja", "毎朝七時に起きます。"),)),
    ("Japanese N4", (("ja", "雨が降ったら、電車で行きます。"),)),
    ("Japanese N3", (("ja", "忘れないように、予定を手帳に書いておきます。"),)),
    ("Japanese N2", (("ja", "調査の結果に基づいて、計画を見直すことになりました。"),)),
    ("Japanese N1", (("ja", "本人の意向を顧みずに結論を下すのは、いささか性急ではないでしょうか。"),)),
    ("Formal Japanese", (("ja", "会議は午後三時より第二会議室にて行われます。"),)),
    ("Keigo", (("ja", "お手数をおかけしますが、ご確認いただけますでしょうか。"),)),
    ("Kansai wording", (("ja", "そんなん知らへんし、明日聞いたらええやん。"),)),
    ("Learner grammar", (("ja", "昨日、友達と駅に行くしました。"),)),
    ("Japanese to English", (("ja", "お願いがあります。"), ("en", "Please send me the meeting notes."))),
    ("Nepali to English", (("ne", "एउटा प्रश्न छ।"), ("en", "What time does the train leave?"))),
)

JAPANESE_READINGS = {
    "毎朝七時に起きます。": "まいあさ しちじに おきます。",
    "雨が降ったら、電車で行きます。": "あめが ふったら、でんしゃで いきます。",
    "忘れないように、予定を手帳に書いておきます。": "わすれないように、よていを てちょうに かいておきます。",
    "調査の結果に基づいて、計画を見直すことになりました。": "ちょうさの けっかに もとづいて、けいかくを みなおすことに なりました。",
    "本人の意向を顧みずに結論を下すのは、いささか性急ではないでしょうか。": (
        "ほんにんの いこうを かえりみずに けつろんを くだすのは、いささか せいきゅうでは ないでしょうか。"
    ),
    "会議は午後三時より第二会議室にて行われます。": "かいぎは ごご さんじより だいにかいぎしつにて おこなわれます。",
    "お手数をおかけしますが、ご確認いただけますでしょうか。": "おてすうを おかけしますが、ごかくにん いただけますでしょうか。",
    "そんなん知らへんし、明日聞いたらええやん。": "そんなん しらへんし、あした きいたら ええやん。",
    "昨日、友達と駅に行くしました。": "きのう、ともだちと えきに いくしました。",
    "お願いがあります。": "おねがいが あります。",
}


def render(language, text, *, words_per_minute=175):
    executable = next((ROOT / ".models/vision-tts/runtime").rglob("espeak-ng.exe"), None)
    if executable is None:
        raise FileNotFoundError("Local eSpeak NG runtime unavailable")
    result = subprocess.run(
        [str(executable), f"--path={executable.parent}", "-v", language, "-b", "1",
         "-s", str(words_per_minute), "--stdout", "--stdin"],
        input=JAPANESE_READINGS.get(text, text).encode("utf-8"), capture_output=True, check=True, timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    with wave.open(io.BytesIO(result.stdout), "rb") as audio:
        return audio.readframes(audio.getnframes()), audio.getframerate()


def error_rate(reference, transcript):
    def canonical(text):
        return "".join(char for char in normalize("NFKC", text).casefold() if category(char)[0] in "LMN")

    expected, actual = canonical(reference), canonical(transcript)
    row = list(range(len(actual) + 1))
    for count, want in enumerate(expected, 1):
        next_row = [count]
        for index, got in enumerate(actual, 1):
            next_row.append(min(row[index] + 1, next_row[-1] + 1, row[index - 1] + (want != got)))
        row = next_row
    return row[-1] / len(expected)


def main():
    listener.MODEL_DIR = model_files.MODEL_DIR = ROOT / ".models" / "faster-whisper-small"
    random = np.random.default_rng(83)
    for label, parts in CASES:
        try:
            clips = [listener._whisper_audio(*render(language, text)) for language, text in parts]
        except (OSError, subprocess.SubprocessError, wave.Error) as error:
            print(f"{label}: synthesis unavailable ({error})")
            continue
        silence = np.zeros(6400, dtype=np.float32)
        audio = np.concatenate([silence, *[np.concatenate((clip, silence)) for clip in clips]])
        reference = " ".join(text for _, text in parts)
        for condition in ("clean", "15 dB noise"):
            signal = audio
            if condition != "clean":
                rms = np.sqrt(np.mean(np.concatenate(clips) ** 2))
                signal = audio + random.normal(0, rms * 10 ** (-15 / 20), len(audio))
            if sys.argv[1:] and label not in sys.argv[1:]:
                continue
            pcm = (np.clip(signal, -.999, .999) * 32768).astype("<i2").tobytes()
            start = perf_counter()
            with redirect_stdout(io.StringIO()):
                text, language = listener.transcribe_pcm(pcm, 16_000, live=True)
            print(f"{label} | {condition} | {language or '-'} | {error_rate(reference, text):.0%} | "
                  f"{perf_counter() - start:.2f}s | {text}", flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
