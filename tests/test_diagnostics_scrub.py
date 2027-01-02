"""What the diagnostics download names (diagnostics_scrub.py).

The module imports nothing from Home Assistant, so it is loaded straight from
its file. The data is made up, in the shape diagnostics.py hands over.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components" / "proof_plus" / "diagnostics_scrub.py"
)
_SPEC = importlib.util.spec_from_file_location("proof_diagnostics_scrub", _PATH)
scrubber = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(scrubber)

FIRST, SECOND = "A1B2C3D4E5", "A1B2C3D4E5F6"  # the second starts with the first
HOST = "192.0.2.15"


def payload() -> dict:
    return {
        "entry": {"username": "**REDACTED**"},
        "devices": {
            FIRST: {"id": FIRST, "name": "Car", "stats": {"curDis": 1200000}},
            SECOND: {"id": SECOND, "name": "Van", "owner": {"device": SECOND}},
        },
        "rtsp": {
            "running": True,
            "streams": {
                FIRST: {
                    "url": f"rtsp://{HOST}:8564/proof_{FIRST}",
                    "rear_url": f"rtsp://{HOST}:8564/proof_{FIRST}_rear",
                    "cameras": ["front", "rear"],
                },
                SECOND: {"url": f"rtsp://{HOST}:8564/proof_{SECOND}", "rear_url": None},
            },
            "go2rtc_log": [f"[streams] start producer url=http://127.0.0.1/feed?name=proof_{SECOND}_rear"],
        },
        "debug_log": [f"2027-01-01 10:00:00.000 DEBUG webrtc: {FIRST}: call to the dashcam"],
    }


def test_no_device_id_and_no_host_anywhere():
    result = scrubber.scrub(payload(), [FIRST, SECOND], HOST)
    text = json.dumps(result)
    assert FIRST not in text
    assert HOST not in text


def test_each_device_keeps_one_label_everywhere():
    result = scrubber.scrub(payload(), [FIRST, SECOND], HOST)
    assert set(result["devices"]) == {"device_1", "device_2"}
    assert result["devices"]["device_2"] == {
        "id": "device_2", "name": "Van", "owner": {"device": "device_2"},
    }
    streams = result["rtsp"]["streams"]
    assert streams["device_1"]["url"] == "rtsp://<home-assistant-ip>:8564/proof_device_1"
    assert streams["device_1"]["rear_url"] == "rtsp://<home-assistant-ip>:8564/proof_device_1_rear"
    assert streams["device_2"]["url"] == "rtsp://<home-assistant-ip>:8564/proof_device_2"
    assert result["rtsp"]["go2rtc_log"][0].endswith("name=proof_device_2_rear")
    assert result["debug_log"][0].endswith("webrtc: device_1: call to the dashcam")


def test_the_rest_is_left_alone_and_the_input_is_not_changed():
    data = payload()
    result = scrubber.scrub(data, [FIRST, SECOND], HOST)
    assert data == payload()
    assert result["entry"] == {"username": "**REDACTED**"}
    assert result["devices"]["device_1"]["stats"] == {"curDis": 1200000}
    assert result["rtsp"]["running"] is True
    assert result["rtsp"]["streams"]["device_1"]["cameras"] == ["front", "rear"]


def test_a_numeric_id_is_labelled_but_not_inside_another_number():
    data = {77: {"id": 77, "stats": {"curDis": 7700, "port": "8577"}}, "log": ["proof_77 live"]}
    result = scrubber.scrub(data, [77])
    assert result == {
        "device_1": {"id": "device_1", "stats": {"curDis": 7700, "port": "8577"}},
        "log": ["proof_device_1 live"],
    }


def test_without_devices_or_host_nothing_changes():
    data = payload()
    assert scrubber.scrub(data, [], None) == data
