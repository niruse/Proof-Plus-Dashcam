"""A failed live-view start leaves no claim on the session (camera.py).

camera.py needs a Home Assistant installation to import, so the session class
and the two entity methods are taken from its source and run with stand-ins.
"""
from __future__ import annotations

import ast
import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_SOURCE = Path(__file__).resolve().parents[1] / "custom_components" / "proof_plus" / "camera.py"
_FLAGS = __import__("__future__").annotations.compiler_flag


class _Client:
    """Stands in for ProofWebRTCClient; ``outcomes`` says which starts fail."""

    outcomes: list[bool] = []
    gate: asyncio.Event | None = None

    def __init__(self, *_args: Any, camera_index: int = 0) -> None:
        self.camera_index = camera_index
        self.alive = False
        self.latest_frame = None
        self.stopped = False

    async def async_start(self) -> None:
        if _Client.gate is not None:
            await _Client.gate.wait()
        if not _Client.outcomes.pop(0):
            raise TimeoutError("No video within 30 s")
        self.alive = True

    async def async_stop(self) -> None:
        self.alive = False
        self.stopped = True


@pytest.fixture
def scope():
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"))
    session = next(
        n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "DeviceLiveSession"
    )
    entity = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ProofCamera")
    methods = [
        n
        for n in entity.body
        if isinstance(n, ast.AsyncFunctionDef)
        and n.name in ("_async_ensure_client", "_async_teardown")
    ]
    assert len(methods) == 2
    scheduled: list[tuple[float, Any]] = []

    def call_later(_hass: Any, delay: float, action: Any):
        scheduled.append((delay, action))
        return lambda: scheduled.remove((delay, action))

    names: dict = {
        "asyncio": asyncio,
        "Any": Any,
        "_LOGGER": logging.getLogger("test"),
        "async_call_later": call_later,
        "async_get_clientsession": lambda _hass: None,
        "ProofWebRTCClient": _Client,
        "SESSION_RETRY_DELAY": 0,
        "SESSION_LINGER_SECONDS": 90,
        "scheduled": scheduled,
    }
    module = ast.Module(body=[session, *methods], type_ignores=[])
    exec(compile(module, "camera.py", "exec", flags=_FLAGS, dont_inherit=True), names)  # noqa: S102
    _Client.outcomes = []
    _Client.gate = None
    return names


def _session(scope):
    coordinator = SimpleNamespace(client=None, stills={})
    return scope["DeviceLiveSession"](None, coordinator, "cam1")


def _entity(session, sessions=None):
    return SimpleNamespace(
        _session=session, _watch_key="cam1:0", _cam_index=0, _sessions=sessions or {}
    )


def test_failed_start_leaves_no_claim(scope):
    async def run():
        session = _session(scope)
        _Client.outcomes = [False, False]  # the start and its one retry
        assert await session.async_acquire_for("cam1:0", 0) is None
        assert session._watchers == set()
        assert session._opening == {}
        assert session.viewer_camera() is None
        assert session.watching_camera(0, "rtsp") is False
        assert session.last_failure == "TimeoutError: No video within 30 s"

        # The next user of the session gets it closed once it has finished.
        _Client.outcomes = [True]
        session.add_watcher("cam1:rtsp")
        client = await session.async_acquire(1)
        assert client is not None and session.current_camera == 1
        await session.async_release("cam1:rtsp")
        assert [delay for delay, _ in scope["scheduled"]] == [90]
        await scope["scheduled"][0][1]()
        assert client.stopped and session.client is None

    asyncio.run(run())


def test_successful_start_keeps_the_claim(scope):
    async def run():
        session = _session(scope)
        _Client.outcomes = [True]
        assert await session.async_acquire_for("cam1:0", 0) is not None
        assert session._watchers == {"cam1:0"}
        assert session.viewer_camera() == 0
        assert session._opening == {}
        # Still watched, so a release by somebody else closes nothing.
        await session.async_release("cam1:rtsp")
        assert scope["scheduled"] == []

    asyncio.run(run())


def test_claim_held_for_a_connected_browser_is_kept(scope):
    async def run():
        session = _session(scope)
        _Client.outcomes = [False, False]
        assert await session.async_acquire_for("cam1:0", 0, keep_claim=True) is None
        assert session._watchers == {"cam1:0"}

    asyncio.run(run())


def test_failed_attempt_does_not_drop_the_claim_of_one_still_running(scope):
    """Two requests for the same camera: the first fails, the second succeeds."""

    async def run():
        session = _session(scope)
        _Client.gate = asyncio.Event()
        _Client.outcomes = [False, False, True]
        first = asyncio.create_task(session.async_acquire_for("cam1:0", 0))
        second = asyncio.create_task(session.async_acquire_for("cam1:0", 0))
        await asyncio.sleep(0)
        assert session._opening == {"cam1:0": 2}
        _Client.gate.set()
        assert await first is None
        assert await second is not None
        assert session._watchers == {"cam1:0"}
        assert session._opening == {}

    asyncio.run(run())


def test_camera_entity_gives_the_claim_back(scope):
    async def run():
        session = _session(scope)
        ensure = scope["_async_ensure_client"]
        _Client.outcomes = [False, False]
        assert await ensure(_entity(session)) is None
        assert session._watchers == set()

        # With a browser connected the claim is the browser's, and stays.
        _Client.outcomes = [False, False]
        assert await ensure(_entity(session, {"browser": object()})) is None
        assert session._watchers == {"cam1:0"}

        _Client.outcomes = [True]
        assert await ensure(_entity(session)) is not None
        assert session._watchers == {"cam1:0"}

    asyncio.run(run())


def test_session_without_media_is_given_back():
    """The offer handler releases the claim when the session has no media."""
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"))
    entity = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ProofCamera")
    offer = next(
        n for n in entity.body
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "async_handle_async_webrtc_offer"
    )
    refused = next(
        n for n in offer.body
        if isinstance(n, ast.If) and "has_media" in ast.unparse(n.test)
    )
    assert "self._async_teardown()" in ast.unparse(refused)
    # The claim is taken in one place only, the one that gives it back.
    assert "add_watcher" not in ast.unparse(entity)
