"""Read PortAudio input metadata without opening a capture stream."""

import sounddevice as sd


def input_inventory() -> list[tuple[int, str]]:
    host_apis = sd.query_hostapis()
    return [
        (index, f"{' '.join(device['name'].split())} · {host_apis[device['hostapi']]['name']}")
        for index, device in enumerate(sd.query_devices())
        if device["max_input_channels"] > 0
    ]
