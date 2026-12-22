"""Compute bounded visual telemetry from one real microphone block."""

from dataclasses import dataclass

import numpy as np

QUIET_PEAK_DBFS = -60.0
WAVEFORM_BINS = 64


@dataclass(frozen=True)
class AudioLevel:
    envelope: tuple[tuple[float, float], ...]
    dbfs: float
    peak_dbfs: float
    elapsed: float
    duration: float
    device: str

    @property
    def signal(self) -> str:
        if self.peak_dbfs < QUIET_PEAK_DBFS:
            return "Quiet / silence"
        if self.peak_dbfs >= -1:
            return "Near clipping"
        if self.dbfs < -38:
            return "Low signal"
        return "Strong signal" if self.dbfs >= -14 else "Moderate signal"


def measure_block(block: np.ndarray, dbfs: float, elapsed: float, duration: float, device: str) -> AudioLevel:
    bins = min(WAVEFORM_BINS, block.size)
    edges = np.arange(bins, dtype=np.intp) * block.size // bins
    lows = np.minimum.reduceat(block, edges)
    highs = np.maximum.reduceat(block, edges)
    peak = max(-float(lows.min()), float(highs.max()), 1e-5)
    return AudioLevel(
        tuple(zip(lows.tolist(), highs.tolist(), strict=True)),
        dbfs, float(20 * np.log10(peak)), elapsed, duration, device,
    )
