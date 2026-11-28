"""The "Debug logs" option (debug.py).

debug.py imports nothing from Home Assistant, so it is loaded straight from
its file: the package's __init__ needs a Home Assistant installation.
"""
from __future__ import annotations

import importlib.util
import logging
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "proof_plus" / "debug.py"


@pytest.fixture
def debug():
    name = "custom_components.proof_plus.debug"
    spec = importlib.util.spec_from_file_location(name, _PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    logger = logging.getLogger(module.LOGGER_NAME)
    before = (logger.level, list(logger.handlers), logger.propagate)
    logger.propagate = False  # keep the test's lines out of pytest's own capture
    yield module
    logger.setLevel(before[0])
    logger.handlers[:] = before[1]
    logger.propagate = before[2]
    sys.modules.pop(name, None)


def test_the_logger_is_the_integration_not_the_module(debug):
    """Every module logs below it. Kill: the level set on ...proof_plus.debug only."""
    assert debug.LOGGER_NAME == "custom_components.proof_plus"


def test_on_raises_the_level_and_off_hands_it_back(debug):
    """Kill: off leaving the logger at DEBUG (a temporary logger.set_level would stay for ever)."""
    logger = logging.getLogger(debug.LOGGER_NAME)
    assert debug.apply("a", True) is True
    assert logger.level == logging.DEBUG and debug.enabled()
    assert debug.apply("a", False) is False
    assert logger.level == logging.NOTSET and not debug.enabled()


def test_it_stays_on_while_any_entry_wants_it(debug):
    """Two accounts share one logger. Kill: the last call deciding for everyone."""
    logger = logging.getLogger(debug.LOGGER_NAME)
    debug.apply("a", True)
    debug.apply("b", True)
    debug.apply("a", False)
    assert logger.level == logging.DEBUG
    debug.apply("b", False)
    assert logger.level == logging.NOTSET


def test_lines_are_kept_only_while_it_is_on(debug):
    """Kill: the keeper attached at import, or never detached."""
    child = logging.getLogger(debug.LOGGER_NAME + ".rtsp")
    child.debug("before")
    debug.apply("a", True)
    child.debug("RTSP %s front: session %s", "123", "failed")
    debug.apply("a", False)
    child.debug("after")
    kept = debug.lines()
    assert len(kept) == 1
    assert kept[0].endswith("DEBUG rtsp: RTSP 123 front: session failed")


def test_switching_on_twice_keeps_each_line_once(debug):
    """A reload calls it again. Kill: a second handler added."""
    debug.apply("a", True)
    debug.apply("a", True)
    logging.getLogger(debug.LOGGER_NAME + ".webrtc").debug("one")
    assert len(debug.lines()) == 1


def test_an_error_is_kept_with_its_reason(debug):
    """The reason is the point of the option. Kill: exc_info dropped from the kept line."""
    debug.apply("a", True)
    try:
        raise TimeoutError("No video within 30 s")
    except TimeoutError as err:
        logging.getLogger(debug.LOGGER_NAME + ".rtsp").debug("opening the session raised", exc_info=err)
    assert "[TimeoutError: No video within 30 s]" in debug.lines()[0]


def test_only_the_newest_lines_are_kept(debug):
    """Kill: an unbounded list (memory grows for as long as the option is on)."""
    debug.apply("a", True)
    log = logging.getLogger(debug.LOGGER_NAME + ".coordinator")
    for number in range(debug.KEEP_LINES + 25):
        log.debug("line %s", number)
    kept = debug.lines()
    assert len(kept) == debug.KEEP_LINES
    assert kept[0].endswith("line 25") and kept[-1].endswith(f"line {debug.KEEP_LINES + 24}")


def test_a_very_long_line_is_cut(debug):
    debug.apply("a", True)
    logging.getLogger(debug.LOGGER_NAME + ".webrtc").debug("x" * 10_000)
    assert len(debug.lines()[0]) == debug.MAX_LINE


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        ("go2rtc: http://127.0.0.1:41000/feed/35/0?key=abcDEF123-_", "abcDEF123-_"),
        ("ws://10.0.0.5:8080/imclient?access_token=eyJhbGciOi.payload.sig", "eyJhbGciOi.payload.sig"),
        ("refresh failed: refresh_token=r3fr3sh&uid=7", "r3fr3sh"),
        ("NVR at rtsp://recorder:s3cr3t@192.168.1.20:8564/proof_1", "s3cr3t"),
        ('reply {"access_token": "tok-123", "expires": 5}', "tok-123"),
        ("login body {'password': 'hunter2'}", "hunter2"),
    ],
)
def test_logins_and_tokens_are_taken_out(debug, line, secret):
    """The download is attached to issues. Kill: any one of the patterns removed."""
    cleaned = debug.redact(line)
    assert secret not in cleaned and "**REDACTED**" in cleaned


def test_what_is_not_a_secret_is_left_alone(debug):
    """Kill: a pattern so wide it eats the useful part of a line."""
    line = "Live 123456789012345 +1.2s: the cloud answered: 2 ICE server(s), signalling at 10.1.2.3:8080"
    assert debug.redact(line) == line
    assert debug.redact("rtsp://192.168.1.20:8564/proof_1") == "rtsp://192.168.1.20:8564/proof_1"


def test_a_kept_line_is_already_redacted(debug):
    """Kill: redaction left to the reader of the buffer."""
    debug.apply("a", True)
    logging.getLogger(debug.LOGGER_NAME + ".rtsp").debug("feed http://127.0.0.1:1/feed/1/0?key=%s", "SECRETKEY")
    assert "SECRETKEY" not in debug.lines()[0]
