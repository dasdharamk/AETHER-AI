"""Whisper model paths and availability checks without loading voice libraries."""

from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parents[1] / ".models" / "faster-whisper-small"
MODEL_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")


def missing_model_files() -> list[str]:
    return [name for name in MODEL_FILES if not (MODEL_DIR / name).is_file()]
