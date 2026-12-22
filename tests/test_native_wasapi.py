import ctypes as ct
import io
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest.mock import patch

from scripts import check_native_wasapi as wasapi


class MockNative:
    def __init__(self, failure=None):
        self.failure = failure
        self.events = []
        self.objects = {1: "enumerator"}
        self.ids = {name: ct.create_unicode_buffer(name) for name in ("mic", "speaker")}
        self.format = wasapi.WaveFormat(3, 2, 48000, 384000, 8, 32, 0)
        self.ole = SimpleNamespace(CoInitializeEx=lambda *_: 1, CoCreateInstance=self.create,
                                   CoTaskMemFree=self.free,
                                   CoUninitialize=lambda: self.events.append("uninitialize"))

    def create(self, *args):
        args[-1]._obj.value = 1
        return 0

    def free(self, pointer):
        self.events.append(("free", pointer.value))

    def release(self, pointer):
        self.events.append(("release", self.objects.pop(pointer.value)))

    def object(self, name, out):
        index = max(self.objects) + 1
        self.objects[index] = name
        out._obj.value = index

    def invoke(self, obj, slot, _, types, *args):
        name = self.objects[obj.value]
        if name == "enumerator" and slot == 5:
            self.object(args[0], args[-1])
        elif name in self.ids and slot == 5:
            args[0]._obj.value = ct.addressof(self.ids[name])
        elif name in self.ids and slot == 3:
            self.object(f"{name} client", args[-1])
        elif name.endswith(" client") and slot == 8:
            args[-1]._obj.value = ct.addressof(self.format)
        elif name.endswith(" client") and slot == 7:
            assert args[0] == wasapi.SHARED
            if self.failure == (name, slot):
                args[-1]._obj.value = ct.addressof(self.format)
                return 1
        elif name.endswith(" client") and slot == 9:
            args[0]._obj.value = 100000
            args[1]._obj.value = 30000
        elif name.endswith(" client") and slot == 3:
            assert args[:4] == (wasapi.SHARED, 0, 0, 0)
            if self.failure == (name, slot):
                return 0x88890008
        elif name.endswith(" client") and slot == 4:
            args[-1]._obj.value = 480
        elif name.endswith(" client") and slot == 14:
            self.object(f"{name} service", args[-1])
        else:
            raise AssertionError((name, slot))
        return 0


class NativeWasapiTests(unittest.TestCase):
    def test_both_endpoints_initialize_and_cleanup_in_reverse_order(self):
        native = MockNative()
        report = wasapi.diagnose(native, "mic", "speaker")
        self.assertTrue(report["initialized"])
        self.assertEqual(report["calls"][0]["hresult"], "0x00000001")
        for direction, endpoint_id in (("capture", "mic"), ("render", "speaker")):
            endpoint = report["endpoints"][direction]
            self.assertEqual(endpoint["endpoint_id"], endpoint_id)
            self.assertEqual(endpoint["allocated_buffer_frames"], 480)
            self.assertEqual(endpoint["mix_format"]["channels"], 2)
            self.assertEqual(endpoint["mix_format"]["sample_rate_hz"], 48000)
        self.assertEqual(native.events[-2:], [("release", "enumerator"), "uninitialize"])
        releases = [event[1] for event in native.events if event[0] == "release"]
        self.assertEqual(releases, ["speaker client service", "speaker client", "speaker",
                                    "mic client service", "mic client", "mic", "enumerator"])

    def test_negative_hresult_reports_exact_stage_and_releases_partial_setup(self):
        native = MockNative(("speaker client", 3))
        report = wasapi.diagnose(native, "mic", "speaker")
        self.assertFalse(report["initialized"])
        self.assertEqual(report["failure"], "render.Initialize")
        self.assertEqual(report["calls"][-1], {"stage": "render.Initialize", "hresult": "0x88890008"})
        self.assertEqual(native.objects, {})
        self.assertEqual(native.events[-1], "uninitialize")

    def test_format_substitution_is_reported_and_allocations_are_freed(self):
        native = MockNative(("mic client", 7))
        report = wasapi.diagnose(native, "mic", "speaker")
        self.assertFalse(report["initialized"])
        self.assertEqual(report["calls"][-1]["hresult"], "0x00000001")
        self.assertIn("closest_format", report["endpoints"]["capture"])
        self.assertEqual(native.events.count(("free", ct.addressof(native.format))), 2)
        self.assertEqual(native.objects, {})

    def test_consent_required_before_loading_native_interfaces(self):
        argv = ["--capture-id", "mic", "--render-id", "speaker"]
        with patch.object(wasapi, "Native") as native, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                wasapi.main(argv)
            self.assertEqual(error.exception.code, 2)
            native.assert_not_called()
