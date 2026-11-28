"""The "Debug logs" option: what it switches on, and what it keeps.

With the option on, everything this integration logs at debug level goes to
the Home Assistant log, and the newest lines are also kept here for the
diagnostics download. The reason for a failed live connection is logged at
debug level only (a dashcam that is parked out of coverage fails all day, and
that must not fill the log of an installation that did not ask for it).

Nothing here imports Home Assistant, so it can be tested on its own.
"""
from __future__ import annotations

import logging
import re
import time
from collections import deque

#: Every module of the integration logs below this name.
LOGGER_NAME = __name__.rsplit(".", 1)[0]
#: How many of the newest lines the diagnostics download carries.
KEEP_LINES = 500
#: One line is cut to this length: a traceback or a pushed report can be long.
MAX_LINE = 2000

# What must not reach a log that people attach to an issue.
_SECRETS = (
    # The feed key go2rtc is given, the cloud session, the signalling address.
    (re.compile(r"\b(key|access_token|refresh_token|token)=[^&\s\"']+", re.I), r"\1=**REDACTED**"),
    # A login written into an address: rtsp://user:password@host.
    (re.compile(r"(://[^/\s:@]+):[^@\s/]+@"), r"\1:**REDACTED**@"),
    # A token as a JSON field.
    (
        re.compile(r"([\"'](?:access_token|refresh_token|token|password)[\"']\s*:\s*[\"'])[^\"']+", re.I),
        r"\1**REDACTED**",
    ),
)


def redact(text: str) -> str:
    """Take logins and session tokens out of a log line."""
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


class _Keeper(logging.Handler):
    """Keeps the newest lines in memory."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: deque[str] = deque(maxlen=KEEP_LINES)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                error = record.exc_info[1]
                text = f"{text} [{type(error).__name__}: {error}]"
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.created))
            module = record.name.rsplit(".", 1)[-1]
            line = f"{stamp}.{int(record.msecs):03d} {record.levelname} {module}: {text}"
            self.lines.append(redact(line)[:MAX_LINE])
        except Exception:  # noqa: BLE001 - a log line must never break the caller
            self.handleError(record)


_keeper = _Keeper()
_enabled_for: set[str] = set()


def apply(entry_id: str, enabled: bool) -> bool:
    """Switch debug logging on or off for one config entry.

    The log level belongs to the whole integration, so it is debug while any
    entry asks for it. Returns whether debug logging is on afterwards.
    """
    if enabled:
        _enabled_for.add(entry_id)
    else:
        _enabled_for.discard(entry_id)
    logger = logging.getLogger(LOGGER_NAME)
    if _enabled_for:
        if _keeper not in logger.handlers:
            logger.addHandler(_keeper)
        logger.setLevel(logging.DEBUG)
    else:
        logger.removeHandler(_keeper)
        # NOTSET hands the level back to Home Assistant's logger settings.
        logger.setLevel(logging.NOTSET)
    return bool(_enabled_for)


def enabled() -> bool:
    """Whether any entry has debug logging on."""
    return bool(_enabled_for)


def lines() -> list[str]:
    """The kept lines, oldest first, already redacted."""
    return list(_keeper.lines)
