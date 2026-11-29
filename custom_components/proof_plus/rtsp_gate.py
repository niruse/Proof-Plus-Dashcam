"""The login in front of the RTSP server.

go2rtc's RTSP server can ask for a user name and password, but only with Basic
authentication. Hikvision and HiLook recorders (and others) answer only a Digest
challenge, so with a login set they could not connect at all.

This gate listens on the RTSP port instead. It asks every new connection to log
in, offering both Digest and Basic, and once the login is right it connects the
recorder to go2rtc - which then listens only on this machine, without a login of
its own - and passes everything through untouched.

A recorder whose login does not match is refused, and that used to be silent: the
recorder only says "stream failed". So the gate keeps who was refused and why
(never the password, nor anything made from it), logs it, and tells whoever
asked to be told, so that Home Assistant can raise a repair.

Nothing here needs Home Assistant: plain asyncio, so the tests run it alone.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import logging
import re
import secrets
import time
from collections import deque
from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)

REALM = "Home Assistant"
# What is offered without a login, as RTSP servers do: it tells nothing about the cameras.
PUBLIC = "OPTIONS, DESCRIBE, SETUP, PLAY, PAUSE, TEARDOWN, GET_PARAMETER"
MAX_REQUEST = 16 * 1024      # an RTSP request before the login is small
MAX_TRIES = 6                # wrong logins on one connection before it is closed
LOGIN_SECONDS = 30           # a connection has this long to log in
NONCE_SECONDS = 60           # a challenge can be answered this long, on any connection
LOG_EVERY = 60               # seconds between two log lines about one refused address
REFUSED_WINDOW = 600         # an address refused REFUSED_TIMES in this long, and not let
REFUSED_TIMES = 5            # through since, has a login that does not match
MAX_PEERS = 32               # addresses remembered

# Why a login was not accepted. Said in the log, in diagnostics and in the repair.
NO_LOGIN = "it sent no user name and password"
OTHER_USER = "its user name is not the one set here"
WRONG_PASSWORD = "its password does not match"
STALE = "it answered an old challenge"
MALFORMED = "its login could not be read"

_PAIR = re.compile(r'(\w+)\s*=\s*(?:"([^"]*)"|([^\s,]+))')


def _same(given: str, wanted: str) -> bool:
    """Compare without telling, by the time taken, how much was right."""
    return hmac.compare_digest(given.encode(), wanted.encode())


def _md5(text: str) -> str:
    return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()  # noqa: S324 - RFC 2617


def parse_request(raw: bytes) -> tuple[str, str, dict[str, str]] | None:
    """(method, address, headers with lower-case names) of an RTSP request head."""
    try:
        lines = raw.decode("utf-8", "replace").split("\r\n")
        method, uri, version = lines[0].split(" ", 2)
    except ValueError:
        return None
    if not version.startswith("RTSP/") or not method.isalpha():
        return None
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if sep:
            headers[name.strip().lower()] = value.strip()
    return method.upper(), uri, headers


def login_fault(authorization: str | None, method: str, username: str, password: str,
                nonce_known: Callable[[str], bool], realm: str = REALM) -> str:
    """What is wrong with an Authorization header - Digest or Basic. "" when it proves the login.

    nonce_known: whether a nonce is one this gate handed out and can still be answered.
    """
    if not authorization:
        return NO_LOGIN
    scheme, _, rest = authorization.strip().partition(" ")
    if scheme.lower() == "basic":
        try:
            given = base64.b64decode(rest.strip(), validate=True)
        except (binascii.Error, ValueError):
            return MALFORMED
        if hmac.compare_digest(given, f"{username}:{password}".encode()):
            return ""
        user = given.partition(b":")[0]
        return WRONG_PASSWORD if hmac.compare_digest(user, username.encode()) else OTHER_USER
    if scheme.lower() != "digest":
        return MALFORMED
    fields = {m[1].lower(): (m[2] if m[2] is not None else m[3]) for m in _PAIR.finditer(rest)}
    if not _same(fields.get("username", ""), username):
        return OTHER_USER
    nonce = fields.get("nonce", "")
    if not nonce_known(nonce) or fields.get("realm") != realm:
        return STALE
    ha1 = _md5(f"{username}:{realm}:{password}")
    ha2 = _md5(f"{method}:{fields.get('uri', '')}")
    if fields.get("qop"):                       # not offered, but answered if a client insists
        want = _md5(f"{ha1}:{nonce}:{fields.get('nc', '')}:{fields.get('cnonce', '')}:{fields['qop']}:{ha2}")
    else:
        want = _md5(f"{ha1}:{nonce}:{ha2}")
    return "" if _same(fields.get("response", "").lower(), want) else WRONG_PASSWORD


def login_ok(authorization: str | None, method: str, username: str, password: str,
             nonce: str, realm: str = REALM) -> bool:
    """Whether an Authorization header proves the login, for the one nonce given."""
    return not login_fault(authorization, method, username, password,
                           lambda given: _same(given, nonce), realm)


def reply(status: str, cseq: str | None, headers: list[tuple[str, str]] | None = None) -> bytes:
    lines = [f"RTSP/1.0 {status}"]
    if cseq:
        lines.append(f"CSeq: {cseq}")
    lines += [f"{name}: {value}" for name, value in headers or []]
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


class RtspGate:
    """Listens on the RTSP port, lets a connection through to go2rtc once it logged in."""

    def __init__(self, username: str, password: str, upstream_port: int,
                 upstream_host: str = "127.0.0.1",
                 on_event: Callable[[], None] | None = None) -> None:
        self._username, self._password = username, password
        self._upstream = (upstream_host, upstream_port)
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task] = set()
        self._on_event = on_event          # called after a connection was refused or let through
        self._nonces: dict[str, float] = {}
        self._peers: dict[str, dict] = {}  # address -> {"refused": deque of times, "why", "logged"}
        self.refused = 0          # connections closed without a right login
        self.passed = 0           # connections let through
        self.last_refused: dict | None = None    # {"address", "why", "at"}

    # -- challenges ---------------------------------------------------------------------
    def _new_nonce(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        for old in [n for n, at in self._nonces.items() if now - at > NONCE_SECONDS]:
            del self._nonces[old]
        nonce = secrets.token_hex(16)
        self._nonces[nonce] = now
        return nonce

    def _nonce_known(self, nonce: str, now: float | None = None) -> bool:
        """A recorder may answer a challenge on a new connection: any recent one counts."""
        now = time.time() if now is None else now
        at = self._nonces.get(nonce)
        return at is not None and now - at <= NONCE_SECONDS

    # -- who was refused ----------------------------------------------------------------
    def _note(self, address: str, why: str, now: float | None = None) -> None:
        """A connection ended: refused for `why`, or let through (why "")."""
        now = time.time() if now is None else now
        peer = self._peers.get(address)
        if peer is None:
            if len(self._peers) >= MAX_PEERS:
                oldest = min(self._peers, key=lambda a: self._peers[a]["seen"])
                del self._peers[oldest]
            peer = self._peers[address] = {"refused": deque(maxlen=64), "why": "", "logged": 0.0, "seen": now}
        peer["seen"] = now
        if not why:
            self.passed += 1
            if peer["refused"]:
                _LOGGER.info("RTSP login from %s accepted", address)
            peer["refused"].clear()
            peer["why"] = ""
        else:
            self.refused += 1
            peer["refused"].append(now)
            peer["why"] = why
            self.last_refused = {"address": address, "why": why, "at": now}
            if now - peer["logged"] >= LOG_EVERY:
                peer["logged"] = now
                _LOGGER.info("RTSP login from %s refused: %s (%d refused connections so far)",
                             address, why, self.refused)
        if self._on_event is not None:
            try:
                self._on_event()
            except Exception:  # noqa: BLE001 - the listener's trouble is not the connection's
                _LOGGER.debug("RTSP gate listener failed", exc_info=True)

    def refused_peers(self, now: float | None = None) -> list[tuple[str, str]]:
        """[(address, why)] of the addresses whose login keeps being refused."""
        now = time.time() if now is None else now
        out = []
        for address, peer in self._peers.items():
            recent = [at for at in peer["refused"] if now - at <= REFUSED_WINDOW]
            if len(recent) >= REFUSED_TIMES:
                out.append((address, peer["why"]))
        return out

    def summary(self) -> dict:
        """For diagnostics: counts and the last refusal. No login details."""
        return {"passed": self.passed, "refused": self.refused,
                "last_refused": dict(self.last_refused) if self.last_refused else None,
                "refused_now": [{"address": a, "why": w} for a, w in self.refused_peers()]}

    async def async_start(self, port: int, host: str = "0.0.0.0") -> int:  # noqa: S104 - an NVR is another machine
        self._server = await asyncio.start_server(self._accept, host, port)
        return self._server.sockets[0].getsockname()[1]

    async def async_stop(self) -> None:
        if self._server is not None:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), 5)
            except (TimeoutError, asyncio.TimeoutError):
                pass
            self._server = None
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        try:
            await self._serve(reader, writer)
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError,
                TimeoutError, asyncio.TimeoutError):
            pass
        finally:
            if task is not None:
                self._tasks.discard(task)
            writer.close()

    async def _login(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                     said: dict) -> bytes | None:
        """Talk to the client until a request carries the right login; that request's bytes.

        said["why"] is kept up to date with what was wrong with the last login tried,
        so it is known also when the client just hangs up.
        """
        nonce = self._new_nonce()
        tries = 0
        challenge = [("WWW-Authenticate", f'Digest realm="{REALM}", nonce="{nonce}"'),
                     ("WWW-Authenticate", f'Basic realm="{REALM}"')]
        for _ in range(MAX_TRIES * 3):
            head = await reader.readuntil(b"\r\n\r\n")
            if len(head) > MAX_REQUEST:
                return None
            parsed = parse_request(head[:-4])
            if parsed is None:
                said["why"] = MALFORMED
                return None
            method, _uri, headers = parsed
            try:
                length = int(headers.get("content-length") or 0)
            except ValueError:
                return None
            if not 0 <= length <= MAX_REQUEST:
                return None
            body = await reader.readexactly(length) if length else b""
            fault = login_fault(headers.get("authorization"), method, self._username, self._password,
                                self._nonce_known)
            if not fault:
                return head + body
            if "authorization" in headers or said["why"] == NO_LOGIN:
                said["why"] = fault
            if method == "OPTIONS" and "authorization" not in headers:
                writer.write(reply("200 OK", headers.get("cseq"), [("Public", PUBLIC)]))
            else:
                if "authorization" in headers:
                    tries += 1
                    if tries >= MAX_TRIES:
                        return None
                writer.write(reply("401 Unauthorized", headers.get("cseq"), challenge))
            await writer.drain()
        return None

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        address = str(peer[0]) if peer else "?"
        said = {"why": NO_LOGIN}
        try:
            first = await asyncio.wait_for(self._login(reader, writer, said), LOGIN_SECONDS)
        except (TimeoutError, asyncio.TimeoutError, OSError, asyncio.IncompleteReadError,
                asyncio.LimitOverrunError):
            first = None                   # it gave up, or hung up after a 401
        if first is None:
            self._note(address, said["why"])
            return
        self._note(address, "")
        up_reader, up_writer = await asyncio.open_connection(*self._upstream)
        up_writer.write(first)
        await up_writer.drain()

        async def pipe(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
            try:
                while True:
                    data = await source.read(65536)
                    if not data:
                        break
                    sink.write(data)
                    await sink.drain()
            except (OSError, asyncio.CancelledError):
                pass
            finally:
                sink.close()

        both = [asyncio.ensure_future(pipe(reader, up_writer)), asyncio.ensure_future(pipe(up_reader, writer))]
        try:
            await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for side in both:
                side.cancel()
            up_writer.close()
