"""What the diagnostics download must not name: the dashcam and the house.

The cloud's device id is part of the RTSP address (``proof_<device id>``) and
of the log lines, and the address carries Home Assistant's own IP. The
download is made to be attached to a public issue, so every device id is
swapped for a label (``device_1``, ``device_2``, ...) and the IP for
``<home-assistant-ip>``, wherever they stand: keys, values, addresses, log
lines.

Nothing here imports Home Assistant, so it can be tested on its own.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

HOST_LABEL = "<home-assistant-ip>"


def device_labels(device_ids: Iterable[Any]) -> dict[str, str]:
    """device_1..N for the device ids, in the order they are given."""
    labels: dict[str, str] = {}
    for device_id in device_ids:
        text = str(device_id)
        if text and text not in labels:
            labels[text] = f"device_{len(labels) + 1}"
    return labels


def scrub(data: Any, device_ids: Iterable[Any], host: str | None = None) -> Any:
    """A copy of ``data`` without the device ids and without the host."""
    names = device_labels(device_ids)
    if host:
        names[str(host)] = HOST_LABEL
    if not names:
        return data
    # The longest first, so an id that starts another one does not cut it. A
    # name counts only as a whole word ("_" is not a letter here: the stream is
    # proof_<device id>_rear), so a short id does not eat part of a number.
    pattern = re.compile(
        r"(?<![0-9A-Za-z])(?:"
        + "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
        + r")(?![0-9A-Za-z])"
    )

    def clean(value: Any) -> Any:
        if isinstance(value, str):
            return pattern.sub(lambda match: names[match.group(0)], value)
        if isinstance(value, dict):
            return {clean(key): clean(item) for key, item in value.items()}
        if isinstance(value, (list, tuple, set, frozenset)):
            return [clean(item) for item in value]
        if isinstance(value, int) and not isinstance(value, bool) and str(value) in names:
            return names[str(value)]
        return value

    return clean(data)
