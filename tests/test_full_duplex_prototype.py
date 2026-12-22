from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from voice.duplex_prototype import FRAME, RATE, DuplexFrame
from voice.full_duplex_prototype import MAX_UTTERANCE_FRAMES, FullDuplexTurn


class EchoCancellerStub:
    def __init__(self, **_):
        pass

    def process(self, capture, _):
        return capture


class FullDuplexTurnTests(TestCase):
    def make_turn(self, cancel):
        package = SimpleNamespace(EchoCanceller=EchoCancellerStub)
        self.enterContext(patch.dict("sys.modules", pywebrtc_audio=package))
        turn = FullDuplexTurn(None, cancel)
        turn.weights = np.zeros(1536, dtype=np.float32)
        self.enterContext(patch.object(turn.primary, "feed", side_effect=lambda block: float(block[0])))
        self.enterContext(patch.object(turn.residual_vad, "feed",
                                       side_effect=lambda block: .8 if block[0] >= .03 else 0.))
        return turn

    @staticmethod
    def frame(index, aec_score):
        at = index * FRAME
        return DuplexFrame(at / RATE, at / RATE, np.full(FRAME, aec_score, dtype=np.float32),
                           np.zeros(FRAME, dtype=np.float32), at)

    def test_cancels_before_endpoint_while_transcription_worker_is_busy(self):
        cancelled, release = Event(), Event()
        turn = self.make_turn(cancelled.set)
        with ThreadPoolExecutor(max_workers=1) as worker:
            busy = worker.submit(release.wait)
            try:
                self.assertIsNone(turn.feed(self.frame(0, .65)))
                self.assertIsNone(turn.feed(self.frame(1, .65)))
                self.assertTrue(cancelled.is_set())
                self.assertFalse(busy.done())
                for index in range(2, 71):
                    self.assertIsNone(turn.feed(self.frame(index, 0)))
                output = turn.feed(self.frame(71, 0))
                self.assertEqual(output.start, 0)
                self.assertEqual(len(output.pcm), 72 * FRAME * 2)
                self.assertIsNone(turn.feed(self.frame(72, 0)))
            finally:
                release.set()

    def test_gap_after_trigger_discards_incomplete_audio(self):
        calls = []
        turn = self.make_turn(lambda: calls.append("cancel"))
        turn.feed(self.frame(0, .65))
        turn.feed(self.frame(1, .65))
        self.assertIsNone(turn.feed(self.frame(3, 0)))
        self.assertTrue(turn.finished)
        self.assertEqual(turn.reference_losses, 1)
        self.assertEqual(calls, ["cancel"])
        self.assertEqual(turn.blocks, [])

    def test_residual_can_confirm_weak_aec_and_capture_stays_capped(self):
        cancelled = Event()
        turn = self.make_turn(cancelled.set)
        self.assertIsNone(turn.feed(self.frame(0, .01)))
        self.assertIsNone(turn.feed(self.frame(1, .2)))
        self.assertFalse(cancelled.is_set())
        self.assertIsNone(turn.feed(self.frame(2, .2)))
        self.assertTrue(cancelled.is_set())
        for index in range(3, MAX_UTTERANCE_FRAMES - 1):
            self.assertIsNone(turn.feed(self.frame(index, .65)))
        output = turn.feed(self.frame(MAX_UTTERANCE_FRAMES - 1, .65))
        self.assertTrue(output.limit_reached)
        self.assertEqual(len(output.pcm), MAX_UTTERANCE_FRAMES * FRAME * 2)
