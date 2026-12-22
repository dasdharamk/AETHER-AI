"""Inspect shared-mode WASAPI initialization without starting either stream."""

import argparse
import ctypes as ct
import json
import sys
from contextlib import ExitStack
from uuid import UUID


class Guid(ct.Structure):
    _fields_ = [("data1", ct.c_uint32), ("data2", ct.c_uint16),
                ("data3", ct.c_uint16), ("data4", ct.c_ubyte * 8)]

    @classmethod
    def parse(cls, text):
        return cls.from_buffer_copy(UUID(text).bytes_le)


class WaveFormat(ct.Structure):
    _pack_ = 1
    _fields_ = [
        ("tag", ct.c_uint16), ("channels", ct.c_uint16), ("rate", ct.c_uint32),
        ("bytes_per_second", ct.c_uint32), ("block_align", ct.c_uint16),
        ("bits", ct.c_uint16), ("extra_size", ct.c_uint16),
    ]


class WaveFormatExtensible(ct.Structure):
    _pack_ = 1
    _fields_ = [
        ("base", WaveFormat), ("valid_bits", ct.c_uint16),
        ("channel_mask", ct.c_uint32), ("subformat", Guid),
    ]


ENUMERATOR_CLASS = Guid.parse("bcde0395-e52f-467c-8e3d-c4579291692e")
ENUMERATOR = Guid.parse("a95664d2-9614-4f35-a746-de8db63617e6")
AUDIO_CLIENT = Guid.parse("1cb9ad4c-dbfa-4c32-b178-c2f568a703b2")
CAPTURE_CLIENT = Guid.parse("c8adbd64-e71e-48a0-a4de-185c395cd317")
RENDER_CLIENT = Guid.parse("f294acfc-3146-4483-a7bf-addca7c260d2")
CLSCTX_INPROC_SERVER = 1
SHARED = 0


class DiagnosticFailure(Exception):
    pass


class Native:
    def __init__(self):
        self.ole = ct.WinDLL("ole32")
        signatures = {
            "CoInitializeEx": (ct.c_long, [ct.c_void_p, ct.c_uint32]),
            "CoCreateInstance": (ct.c_long, [ct.POINTER(Guid), ct.c_void_p, ct.c_uint32,
                                           ct.POINTER(Guid), ct.POINTER(ct.c_void_p)]),
            "CoTaskMemFree": (None, [ct.c_void_p]),
            "CoUninitialize": (None, []),
        }
        for name, (result, args) in signatures.items():
            method = getattr(self.ole, name)
            method.restype, method.argtypes = result, args

    @staticmethod
    def invoke(obj, slot, result, types, *args):
        vtable = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        method = ct.WINFUNCTYPE(result, ct.c_void_p, *types)(vtable[slot])
        return method(obj, *args)

    def release(self, obj):
        self.invoke(obj, 2, ct.c_uint32, [])


def describe_format(pointer):
    fmt = ct.cast(pointer, ct.POINTER(WaveFormat)).contents
    result = dict(tag=fmt.tag, channels=fmt.channels, sample_rate_hz=fmt.rate,
                  container_bits=fmt.bits, block_align=fmt.block_align)
    if fmt.tag == 0xFFFE and fmt.extra_size >= 22:
        ext = ct.cast(pointer, ct.POINTER(WaveFormatExtensible)).contents
        result.update(valid_bits=ext.valid_bits, channel_mask=ext.channel_mask,
                      subformat=str(UUID(bytes_le=bytes(ext.subformat))))
    return result


class Probe:
    def __init__(self, native, report):
        self.native = native
        self.report = report

    def check(self, stage, hr):
        code = hr & 0xFFFFFFFF
        self.report["calls"].append(dict(stage=stage, hresult=f"0x{code:08X}"))
        if code & 0x80000000:
            raise DiagnosticFailure(stage)
        return code

    def call(self, stage, obj, slot, types, *args):
        return self.check(stage, self.native.invoke(obj, slot, ct.c_long, types, *args))

    def endpoint(self, resources, enumerator, direction, endpoint_id, service_guid):
        details = self.report["endpoints"][direction] = {"requested_id": endpoint_id}
        device, returned_id, client, fmt, closest, service = [ct.c_void_p() for _ in range(6)]
        out = ct.POINTER(ct.c_void_p)
        guid = ct.POINTER(Guid)
        call = self.call
        call(f"{direction}.GetDevice", enumerator, 5, [ct.c_wchar_p, out], endpoint_id, ct.byref(device))
        resources.callback(self.native.release, device)
        call(f"{direction}.GetId", device, 5, [out], ct.byref(returned_id))
        resources.callback(self.native.ole.CoTaskMemFree, returned_id)
        details["endpoint_id"] = ct.wstring_at(returned_id)
        if details["endpoint_id"].casefold() != endpoint_id.casefold():
            raise DiagnosticFailure(f"{direction}.endpoint_id mismatch")
        call(f"{direction}.Activate", device, 3, [guid, ct.c_uint32, ct.c_void_p, out],
             ct.byref(AUDIO_CLIENT), CLSCTX_INPROC_SERVER, None, ct.byref(client))
        resources.callback(self.native.release, client)
        call(f"{direction}.GetMixFormat", client, 8, [out], ct.byref(fmt))
        resources.callback(self.native.ole.CoTaskMemFree, fmt)
        details["mix_format"] = describe_format(fmt)
        # Register the optional allocation before checking the HRESULT.
        resources.callback(lambda: self.native.ole.CoTaskMemFree(closest) if closest.value else None)
        supported = call(f"{direction}.IsFormatSupported", client, 7, [ct.c_int, ct.c_void_p, out],
                         SHARED, fmt, ct.byref(closest))
        if supported != 0:
            if closest.value:
                details["closest_format"] = describe_format(closest)
            raise DiagnosticFailure(f"{direction}.shared mix format rejected")
        default_period, minimum_period = ct.c_int64(), ct.c_int64()
        period = ct.POINTER(ct.c_int64)
        call(f"{direction}.GetDevicePeriod", client, 9, [period, period],
             ct.byref(default_period), ct.byref(minimum_period))
        details.update(default_period_100ns=default_period.value, minimum_period_100ns=minimum_period.value)
        # Initialize allocates the endpoint buffer. Zero duration requests the engine minimum.
        call(f"{direction}.Initialize", client, 3,
             [ct.c_int, ct.c_uint32, ct.c_int64, ct.c_int64, ct.c_void_p, guid],
             SHARED, 0, 0, 0, fmt, None)
        frames = ct.c_uint32()
        call(f"{direction}.GetBufferSize", client, 4, [ct.POINTER(ct.c_uint32)], ct.byref(frames))
        details["allocated_buffer_frames"] = frames.value
        call(f"{direction}.GetService", client, 14, [guid, out], ct.byref(service_guid), ct.byref(service))
        resources.callback(self.native.release, service)


def diagnose(native, capture_id, render_id):
    report = dict(shared_mode=True, stream_flags=0, requested_duration_100ns=0,
                  requested_periodicity_100ns=0, calls=[], endpoints={}, initialized=False)
    probe = Probe(native, report)
    try:
        with ExitStack() as resources:
            # Single-threaded apartment for the thread that first accesses IAudioClient.
            probe.check("CoInitializeEx", native.ole.CoInitializeEx(None, 2))
            resources.callback(native.ole.CoUninitialize)
            enumerator = ct.c_void_p()
            probe.check("CoCreateInstance", native.ole.CoCreateInstance(
                ct.byref(ENUMERATOR_CLASS), None, CLSCTX_INPROC_SERVER,
                ct.byref(ENUMERATOR), ct.byref(enumerator)))
            resources.callback(native.release, enumerator)
            probe.endpoint(resources, enumerator, "capture", capture_id, CAPTURE_CLIENT)
            probe.endpoint(resources, enumerator, "render", render_id, RENDER_CLIENT)
            report["initialized"] = True
    except DiagnosticFailure as exc:
        report["failure"] = str(exc)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-id", required=True)
    parser.add_argument("--render-id", required=True)
    parser.add_argument("--consent-initialize", action="store_true",
                        help="Confirm fresh approval to initialize both specified endpoints")
    args = parser.parse_args(argv)
    if not args.consent_initialize:
        parser.error("Fresh endpoint initialization consent is required")
    if sys.platform != "win32":
        parser.error("This diagnostic requires Windows")
    report = diagnose(Native(), args.capture_id, args.render_id)
    print(json.dumps(report))
    return 0 if report["initialized"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
