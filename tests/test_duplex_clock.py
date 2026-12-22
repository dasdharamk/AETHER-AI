import unittest

import numpy as np

from voice.duplex_prototype import FRAME, RATE, DuplexFrame, ReferenceTimeline, estimate_echo_delay


class DuplexClockTests(unittest.TestCase):
    def test_reference_tracks_fractional_offset_jitter_and_differential_clock_drift(self):
        timeline = ReferenceTimeline()
        samples = np.arange(280 * FRAME, dtype=np.float32)
        adc_scale, dac_scale = 1.00018, .99987
        lead, delay = 582.25, 360.5
        for index in range(280):
            start = index * FRAME
            jitter = (0., .0008, -.0008, 0.)[index % 4]
            block = samples[start:start + FRAME]
            aligned = timeline.align(DuplexFrame(start * adc_scale / RATE + jitter,
                                                  (start * dac_scale + lead) / RATE - jitter,
                                                  block, block, start), delay)
            if index >= 170:
                expected = (block * adc_scale - lead - delay) / dac_scale
                np.testing.assert_allclose(aligned, expected, rtol=0, atol=1.25)

    def test_sample_gap_and_invalid_timestamp_discard_reference_history(self):
        timeline = ReferenceTimeline()
        block = np.ones(FRAME, dtype=np.float32)
        def feed(index, position, adc=None):
            time = index * FRAME / RATE
            return timeline.align(DuplexFrame(time if adc is None else adc,
                                               time + .012, block, block, position), 0)

        self.assertIsNone(feed(0, 0))
        self.assertIsNone(feed(1, FRAME))
        self.assertIsNotNone(feed(2, 2 * FRAME))
        self.assertIsNone(feed(3, 4 * FRAME))
        self.assertIsNone(feed(4, 5 * FRAME))
        self.assertIsNotNone(feed(5, 6 * FRAME))
        self.assertIsNone(feed(6, 7 * FRAME, float("nan")))
        self.assertIsNone(feed(7, 8 * FRAME))

    def test_echo_delay_calibration_and_rejects_silence(self):
        reference = np.random.default_rng(29).normal(size=12000).astype(np.float32)
        capture = .5 * np.pad(reference, (360, 0))[:len(reference)]
        capture += .25 * np.pad(reference, (1050, 0))[:len(reference)]
        self.assertAlmostEqual(estimate_echo_delay(capture, reference, 1500), 360, delta=.1)
        self.assertIsNone(estimate_echo_delay(np.zeros_like(reference), reference, 1500))
