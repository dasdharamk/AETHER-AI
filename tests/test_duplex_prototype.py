import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from voice.duplex_prototype import FRAME, RATE, DuplexDetector, DuplexFrame, DuplexTransport, ReferenceTimeline


def frame(index, render, *, lead=0):
    return DuplexFrame(index * FRAME / RATE, (index * FRAME + lead) / RATE, render.copy(), render)


class DuplexPrototypeTests(unittest.TestCase):
    def test_callback_tracks_rendered_samples_and_both_hardware_timestamps(self):
        transport = DuplexTransport()
        render = np.linspace(-1, 1, FRAME, dtype=np.float32)
        capture = np.zeros((FRAME, 1), dtype=np.float32)
        output = np.empty((FRAME, 2), dtype=np.float32)
        host = SimpleNamespace(inputBufferAdcTime=1.1, outputBufferDacTime=1.13)
        transport.queue_render(render)
        transport.callback(capture, output, FRAME, host, False)
        packet = transport.frames.get_nowait()
        self.assertEqual((packet.adc_time, packet.dac_time), (1.1, 1.13))
        np.testing.assert_array_equal(packet.render, render)
        np.testing.assert_array_equal(output[:, 1], render)
        transport.callback(capture, output, FRAME, host, True)
        self.assertTrue(transport.fault.is_set())
        self.assertFalse(output.any())

    def test_hardware_constructor_is_explicit(self):
        with patch("voice.duplex_prototype.sd.Stream") as open_stream:
            transport = DuplexTransport()
            open_stream.assert_not_called()
            transport.stream(3, 4)
            self.assertEqual(open_stream.call_args.kwargs["device"], (3, 4))
            self.assertEqual(open_stream.call_args.kwargs["samplerate"], RATE)

    def test_alignment_handles_subframe_offset_and_rejects_clock_discontinuity(self):
        timeline = ReferenceTimeline()
        ramp = np.arange(FRAME * 4, dtype=np.float32)
        def at(index):
            return frame(index, ramp[index*FRAME:(index+1)*FRAME], lead=200)
        self.assertIsNone(timeline.align(at(0), 100))
        np.testing.assert_array_equal(timeline.align(at(1), 100), ramp[FRAME-300:2*FRAME-300])
        self.assertIsNone(timeline.align(at(3), 100))

    def test_preroll_keeps_opening_and_gap_resets_vad_state(self):
        vad = Mock()
        vad.feed.side_effect = [.1, .9, .9]
        detector = DuplexDetector(lambda capture, _: capture, vad, delay_samples=0)
        first = np.ones(FRAME, dtype=np.float32)
        self.assertIsNone(detector.feed(frame(0, first)))
        self.assertIsNone(detector.feed(frame(1, first * 2)))
        prefix = detector.feed(frame(2, first * 3))
        self.assertEqual(len(prefix), 3)
        np.testing.assert_array_equal(prefix[0][1], first)
        self.assertIsNone(detector.feed(frame(4, first)))
        vad.reset.assert_called_once()
        self.assertEqual(len(detector.preroll), 0)
