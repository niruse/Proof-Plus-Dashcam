"""Live view camera for Proof dashcams.

The dashcam speaks WebRTC, and so does the Home Assistant frontend, so this
entity bridges the two: the browser's offer is answered locally by aiortc and
the device's H.264 video and Opus audio tracks are forwarded through untouched.
Nothing is transcoded, which keeps CPU use low and — unlike an MJPEG stream —
carries sound.

The session to the dashcam is opened on demand and closed again once nobody is
watching (after the configurable keep-alive), so the camera only uses its
cellular data while someone is actually looking at it.
"""
from __future__ import annotations

import asyncio
import io
import logging
from typing import Any

from homeassistant.components.camera import (
    Camera,
    CameraEntityFeature,
    WebRTCAnswer,
    WebRTCError,
    WebRTCSendMessage,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.event import async_call_later
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_LIVE_KEEPALIVE, DEFAULT_LIVE_KEEPALIVE, DOMAIN
from .coordinator import ProofCoordinator
from .entity import ProofEntity
from .webrtc import ProofWebRTCClient

_LOGGER = logging.getLogger(__name__)

# A cold capture has to negotiate WebRTC from scratch — ICE, TURN and the
# dashcam waking up — so this has to be generous or the very first picture
# after a restart gives up and the card shows nothing.
FRAME_WAIT_TIMEOUT = 45

# The dashcam needs a moment between sessions before it will accept a new one.
SESSION_RETRY_DELAY = 4
# Keep the dashcam session this long after the last viewer leaves. The dashcam
# announces every connect and disconnect out loud ("remote connection
# connected / disconnected"), and its users come and go constantly: a picture
# card refreshing every ~10 s, an NVR reconnecting, a viewer switching camera.
# Closing at once turned each of those into two announcements (2026-10-17).
SESSION_LINGER_SECONDS = 90


def _camera_count(device: dict[str, Any]) -> int:
    """Return how many cameras the dashcam exposes."""
    caps = (device.get("stats") or {}).get("caps") or {}
    return 2 if caps.get("bcamera") else 1


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up a live camera for each camera on each device."""
    coordinator: ProofCoordinator = hass.data[DOMAIN][entry.entry_id]
    keepalive = entry.options.get(CONF_LIVE_KEEPALIVE, DEFAULT_LIVE_KEEPALIVE)
    async_add_entities(
        ProofCamera(hass, coordinator, device_id, keepalive, index, count)
        for device_id, device in coordinator.data.items()
        for count in (_camera_count(device),)
        for index in range(count)
    )


_CAMERA_KEYS = {0: "live_front", 1: "live_rear"}


class DeviceLiveSession:
    """One live session per dashcam.

    The device streams a single camera at a time over one WebRTC session and
    refuses a second one, so the front and rear entities share this session and
    ask it to switch camera as needed.
    """

    def __init__(
        self, hass: HomeAssistant, coordinator: ProofCoordinator, device_id: str
    ) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._device_id = device_id
        self._client: ProofWebRTCClient | None = None
        self._current_camera = 0
        self._lock = asyncio.Lock()
        # Entities currently watching. The session is shared, so it must only
        # be torn down once the last of them has stopped.
        self._watchers: set[str] = set()
        # Attempts to open the session that are still running, per claim.
        self._opening: dict[str, int] = {}
        self._close_handle: Any = None
        # Why the last attempt to open the session failed, for the RTSP
        # status and the log; None after a success.
        self.last_failure: str | None = None

    @property
    def client(self) -> ProofWebRTCClient | None:
        """The running client, if any."""
        return self._client

    @property
    def current_camera(self) -> int:
        """Which camera the dashcam is streaming right now."""
        return self._current_camera

    @property
    def busy(self) -> bool:
        """Whether the session is being started, switched or closed right now."""
        return self._lock.locked()

    def add_watcher(self, key: str) -> None:
        """Note that an entity is watching."""
        self._watchers.add(key)
        self._cancel_close()

    def _cancel_close(self) -> None:
        if self._close_handle is not None:
            self._close_handle()
            self._close_handle = None

    def remove_watcher(self, key: str) -> bool:
        """Drop a watcher; True when nobody is left."""
        self._watchers.discard(key)
        return not self._watchers

    def watching_camera(self, cam_index: int, besides: str) -> bool:
        """Whether a viewer other than ``besides`` is watching that camera.

        Camera entities register as ``<device>:<camera>``; other users of the
        session (the RTSP stream, a settings read) use their own keys.
        """
        suffix = f":{cam_index}"
        return any(
            key != besides and key.endswith(suffix) for key in self._watchers
        )

    def viewer_camera(self) -> int | None:
        """The camera a viewer (a camera entity or a snapshot) is watching, if any.

        Their claims end in the camera number; the RTSP stream and the settings
        controls use keys that do not.
        """
        for key in self._watchers:
            tail = key.rsplit(":", 1)[-1]
            if tail.isdigit():
                return int(tail)
        return None

    async def async_acquire(self, cam_index: int | None) -> ProofWebRTCClient | None:
        """Return a client streaming the requested camera, starting it if needed.

        ``None`` takes the session on whichever camera it is already showing,
        for callers that only need the control channel (settings, storage).
        """
        self._cancel_close()
        async with self._lock:
            if self._client is not None and not self._client.alive:
                # The connection failed underneath us; start again rather
                # than hand out a dead session.
                await self._client.async_stop()
                self._client = None
            if cam_index is None:
                cam_index = self._current_camera if self._client else 0
            if self._client is None:
                # The dashcam refuses a new session while it still considers the
                # previous one open — which is exactly the situation right after
                # Home Assistant restarts. One retry after a short pause turns
                # that transient refusal into a picture instead of an error.
                client = None
                for attempt in range(2):
                    candidate = ProofWebRTCClient(
                        async_get_clientsession(self._hass),
                        self._coordinator.client,
                        self._device_id,
                        camera_index=cam_index,
                    )
                    _LOGGER.debug(
                        "Live view for %s: opening the session on camera %s, attempt %s of 2",
                        self._device_id, cam_index, attempt + 1,
                    )
                    try:
                        await candidate.async_start()
                    except Exception as err:  # noqa: BLE001
                        await candidate.async_stop()
                        self.last_failure = f"{type(err).__name__}: {err}"
                        if attempt == 0:
                            _LOGGER.debug(
                                "Live view for %s refused (%s); retrying",
                                self._device_id, err,
                            )
                            await asyncio.sleep(SESSION_RETRY_DELAY)
                            continue
                        _LOGGER.warning(
                            "Could not start live view for %s: %s",
                            self._device_id, err,
                        )
                        return None
                    client = candidate
                    self.last_failure = None
                    _LOGGER.debug("Live view for %s: session open", self._device_id)
                    break
                if client is None:
                    return None
                self._client = client
                self._current_camera = cam_index
            elif cam_index != self._current_camera:
                await self._async_keep_still()
                await self._client.async_select_camera(cam_index, self._current_camera)
                self._current_camera = cam_index
            return self._client

    async def async_acquire_for(
        self, key: str, cam_index: int | None, keep_claim: bool = False
    ) -> ProofWebRTCClient | None:
        """Claim the session for ``key`` and open it; no claim is left on a failure.

        A claim that outlives a failed start is never given back (nothing is
        watching, so nothing releases it), and the session the next user opens
        would then stay open, streaming over the dashcam's mobile data.
        ``keep_claim`` is for a caller that holds the claim for another reason
        (a browser still connected) and releases it itself.
        """
        self.add_watcher(key)
        self._opening[key] = self._opening.get(key, 0) + 1
        try:
            client = await self.async_acquire(cam_index)
        finally:
            left = self._opening[key] - 1
            if left:
                self._opening[key] = left
            else:
                del self._opening[key]
        if client is not None:
            # A failed attempt for the same claim may have given it back
            # while this one was still waiting.
            self.add_watcher(key)
            return client
        if not keep_claim and key not in self._opening:
            await self.async_release(key)
        return None

    async def _async_keep_still(self) -> None:
        """Make the newest live frame the camera card's picture.

        A card shows the still on hand (stills are never fetched from the dashcam
        on their own: that would cost its mobile data), so without this it kept
        showing the first picture ever taken -- a daytime frame at midnight --
        however much live video had been watched since. Called while the client
        is still streaming ``current_camera``: before a switch and before the
        session closes. ``latest_frame`` is cleared on every switch, so a frame
        here always belongs to the camera being shown.
        """
        client = self._client
        frame = client.latest_frame if client is not None else None
        if frame is None:
            return
        try:
            still = await self._hass.async_add_executor_job(_frame_to_jpeg, frame)
        except Exception as err:  # noqa: BLE001 - a bad frame must not block a switch
            _LOGGER.debug("Could not keep a still for %s: %s", self._device_id, err)
            return
        self._coordinator.stills.setdefault(self._device_id, {})[
            self._current_camera
        ] = still

    async def async_release(self, key: str) -> None:
        """Stop the session SESSION_LINGER_SECONDS after the last watcher has gone.

        Anyone who comes back in the meantime keeps the same session, so the
        dashcam sees one connection instead of a connect/disconnect per use.
        """
        async with self._lock:
            self._watchers.discard(key)
            if self._watchers or self._client is None:
                return
        self._cancel_close()
        self._close_handle = async_call_later(
            self._hass, SESSION_LINGER_SECONDS, self._async_close_if_idle
        )

    async def _async_close_if_idle(self, _now: Any = None) -> None:
        self._close_handle = None
        async with self._lock:
            if self._watchers or self._client is None:
                return
            _LOGGER.debug("Live session for %s idle for %ss; closing",
                          self._device_id, SESSION_LINGER_SECONDS)
            await self._async_keep_still()
            await self._client.async_stop()
            self._client = None

    async def async_restart(self) -> None:
        """Drop a session that has stopped delivering; the next acquire reopens it.

        Watchers keep their claims, so whoever still wants the picture gets a
        fresh session rather than none.
        """
        async with self._lock:
            if self._client is not None:
                await self._async_keep_still()
                await self._client.async_stop()
                self._client = None

    async def async_stop(self) -> None:
        """Close the session to the dashcam."""
        self._cancel_close()
        async with self._lock:
            if self._client is not None:
                await self._async_keep_still()
                await self._client.async_stop()
                self._client = None


class ProofCamera(ProofEntity, Camera):
    """Live WebRTC view of one camera on a Proof dashcam, with audio."""

    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: ProofCoordinator,
        device_id: str,
        keepalive: int,
        cam_index: int = 0,
        cam_count: int = 1,
    ) -> None:
        ProofEntity.__init__(self, coordinator, device_id)
        Camera.__init__(self)
        self.hass = hass
        self._keepalive = keepalive
        self._cam_index = cam_index
        # A single-camera dashcam keeps the plain "Live view" name.
        self._attr_translation_key = (
            _CAMERA_KEYS.get(cam_index, "live") if cam_count > 1 else "live"
        )
        self._attr_unique_id = (
            f"{device_id}_live" if cam_index == 0 else f"{device_id}_live_{cam_index}"
        )
        self._idle_handle: asyncio.TimerHandle | None = None
        # Browser peer connections, keyed by Home Assistant's session id.
        self._sessions: dict[str, Any] = {}
        self._session = coordinator.live_session(hass, device_id)
        self._watch_key = f"{device_id}:{cam_index}"
        # The last still we produced, and how many times we had to wake the
        # dashcam to get one. The counter is surfaced as an attribute so this
        # cannot silently start costing mobile data again.
        self._captures = 0

    # --- device session lifecycle ------------------------------------------

    async def _async_ensure_client(self) -> ProofWebRTCClient | None:
        """Get the shared device session, streaming this entity's camera."""
        # With no browser connected, a failed start gives the claim back.
        return await self._session.async_acquire_for(
            self._watch_key, self._cam_index, keep_claim=bool(self._sessions)
        )

    def _reset_idle_timer(self) -> None:
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None
        # A keep-alive of 0 means hold the stream open until it is closed.
        if self._keepalive <= 0 or self._sessions:
            return
        self._idle_handle = self.hass.loop.call_later(
            self._keepalive,
            lambda: self.hass.async_create_task(self._async_teardown()),
        )

    async def _async_teardown(self) -> None:
        """Release our claim; the session closes when the last entity lets go.

        The front and rear entities share one connection to the dashcam, so
        stopping it here unconditionally would cut off the other entity while
        somebody was still watching it.
        """
        if self._sessions:
            return
        await self._session.async_release(self._watch_key)

    # --- still images -------------------------------------------------------

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose how often the dashcam was woken for a still."""
        return {
            "captures": self._captures,
            "has_still": self._cached_snapshot() is not None,
        }

    def _cached_snapshot(self) -> bytes | None:
        """The still already on hand for this camera, if any.

        Prefer the snapshot entity's copy, since the refresh button and the
        auto-refresh switch keep that one current.
        """
        return (self.coordinator.stills.get(self._device_id) or {}).get(
            self._cam_index
        )

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return a current still frame (thumbnails, snapshots, automations)."""
        # A picture card asks for a still every few seconds for as long as it
        # is on screen. Answering each one from the device would hold the
        # stream open indefinitely over the dashcam's own mobile data, so a
        # still is always served from the picture already on hand. Freshness is
        # the user's call: the refresh button and the auto-refresh switch. Live
        # video is a separate path and is unaffected.
        # While the dashcam is streaming this camera anyway (a viewer, the RTSP
        # feed while driving), its newest frame is free: serve and keep that.
        session_client = self._session.client
        if (
            session_client is not None
            and session_client.alive
            # Not mid-switch: the frame in hand could already be the other camera.
            and not self._session.busy
            and self._session.current_camera == self._cam_index
            and (frame := session_client.latest_frame) is not None
        ):
            still = await self.hass.async_add_executor_job(_frame_to_jpeg, frame)
            self.coordinator.stills.setdefault(self._device_id, {})[
                self._cam_index
            ] = still
            return still
        if (cached := self._cached_snapshot()) is not None:
            return cached

        # Nothing on hand yet, so take one. Note the frame count first: if
        # acquiring switches camera it drops the cached frame, and we must not
        # hand back a picture decoded from the camera we switched away from.
        existing = self._session.client
        seq_before = existing.frame_seq if existing is not None else 0

        client = await self._async_ensure_client()
        if client is None:
            return None
        self._reset_idle_timer()
        deadline = self.hass.loop.time() + FRAME_WAIT_TIMEOUT
        while self.hass.loop.time() < deadline:
            frame = client.latest_frame
            if frame is not None and client.frame_seq > seq_before:
                still = await self.hass.async_add_executor_job(_frame_to_jpeg, frame)
                # Keep it: a picture card asks again every few seconds, and
                # without this every one of those would wake the dashcam.
                self.coordinator.stills.setdefault(self._device_id, {})[
                    self._cam_index
                ] = still
                self._captures += 1
                return still
            await asyncio.sleep(0.1)
        return None

    # --- native WebRTC ------------------------------------------------------

    async def async_handle_async_webrtc_offer(
        self, offer_sdp: str, session_id: str, send_message: WebRTCSendMessage
    ) -> None:
        """Answer the frontend's offer with the dashcam's own audio and video."""
        from aiortc import RTCPeerConnection, RTCSessionDescription

        client = await self._async_ensure_client()
        if client is None or not client.has_media:
            if client is not None and self._idle_handle is None:
                # A session without media is of no use to a viewer: give the
                # claim back (a running idle timer does that by itself).
                await self._async_teardown()
            send_message(WebRTCError("proof_plus", "Could not reach the dashcam"))
            return

        pc = RTCPeerConnection()
        self._sessions[session_id] = pc
        self._reset_idle_timer()

        @pc.on("connectionstatechange")
        async def _on_state() -> None:
            if pc.connectionState in ("failed", "closed", "disconnected"):
                await self._async_close_session(session_id)

        video, audio = client.subscribe()
        if video is not None:
            pc.addTrack(video)
        if audio is not None:
            pc.addTrack(audio)

        try:
            await pc.setRemoteDescription(
                RTCSessionDescription(sdp=offer_sdp, type="offer")
            )
            await pc.setLocalDescription(await pc.createAnswer())
        except Exception as err:  # noqa: BLE001
            _LOGGER.error("WebRTC negotiation failed for %s: %s", self._device_id, err)
            await self._async_close_session(session_id)
            send_message(WebRTCError("proof_plus", "Could not start the live stream"))
            return

        send_message(WebRTCAnswer(pc.localDescription.sdp))

    async def async_on_webrtc_candidate(
        self, session_id: str, candidate: Any
    ) -> None:
        """Add a trickled ICE candidate from the frontend."""
        from aiortc.sdp import candidate_from_sdp

        pc = self._sessions.get(session_id)
        if pc is None:
            return
        raw = getattr(candidate, "candidate", None)
        if not raw:
            return
        try:
            parsed = candidate_from_sdp(raw.split(":", 1)[1])
            parsed.sdpMid = getattr(candidate, "sdp_mid", None)
            parsed.sdpMLineIndex = getattr(candidate, "sdp_m_line_index", None)
            await pc.addIceCandidate(parsed)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Ignoring bad ICE candidate: %s", err)

    @callback
    def close_webrtc_session(self, session_id: str) -> None:
        """Called by Home Assistant when the viewer goes away."""
        self.hass.async_create_task(self._async_close_session(session_id))

    async def _async_close_session(self, session_id: str) -> None:
        pc = self._sessions.pop(session_id, None)
        if pc is not None:
            try:
                await pc.close()
            except Exception:  # noqa: BLE001
                pass
        self._reset_idle_timer()

    async def async_will_remove_from_hass(self) -> None:
        """Close everything when the entity goes away."""
        if self._idle_handle is not None:
            self._idle_handle.cancel()
        for session_id in list(self._sessions):
            await self._async_close_session(session_id)
        await self._session.async_stop()


def _frame_to_jpeg(frame: Any) -> bytes:
    """Convert an av.VideoFrame to JPEG bytes (CPU-bound; run in executor)."""
    image = frame.to_image()
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=80)
    return buffer.getvalue()
