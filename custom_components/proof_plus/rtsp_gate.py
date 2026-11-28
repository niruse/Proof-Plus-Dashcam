"""The login in front of the RTSP server.

go2rtc's RTSP server can ask for a user name and password, but only with Basic
authentication. Hikvision and HiLook recorders (and others) answer only a Digest
challenge, so with a login set they could not connect at all.

This gate listens on the RTSP port instead. It asks every new connection to log
in, offering both Digest and Basic, and once the login is right it connects the
recorder to go2rtc - which then listens only on this machine, without a login of
its own - and passes everything through untouched.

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

_LOGGER = logging.getLogger(__name__)

REALM = "Home Assistant"
# What is offered without a login, as RTSP servers do: it tells nothing about the cameras.
PUBLIC = "OPTIONS, DESCRIBE, SETUP, PLAY, PAUSE, TEARDOWN, GET_PARAMETER"
MAX_REQUEST = 16 * 1024      # an RTSP request before the login is small
MAX_TRIES = 6                # wrong logins on one connection before it is closed
LOGIN_SECONDS = 30           # a connection has this long to log in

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


def login_ok(authorization: str | None, method: str, username: str, password: str,
             nonce: str, realm: str = REALM) -> bool:
    """Whether an Authorization header proves the login - Digest or Basic."""
    if not authorization:
        return False
    scheme, _, rest = authorization.strip().partition(" ")
    if scheme.lower() == "basic":
        try:
            given = base64.b64decode(rest.strip(), validate=True)
        except (binascii.Error, ValueError):
            return False
        return hmac.compare_digest(given, f"{username}:{password}".encode())
    if scheme.lower() != "digest":
        return False
    fields = {m[1].lower(): (m[2] if m[2] is not None else m[3]) for m in _PAIR.finditer(rest)}
    if not _same(fields.get("username", ""), username):
        return False
    if not _same(fields.get("nonce", ""), nonce) or fields.get("realm") != realm:
        return False
    ha1 = _md5(f"{username}:{realm}:{password}")
    ha2 = _md5(f"{method}:{fields.get('uri', '')}")
    if fields.get("qop"):                       # not offered, but answered if a client insists
        want = _md5(f"{ha1}:{nonce}:{fields.get('nc', '')}:{fields.get('cnonce', '')}:{fields['qop']}:{ha2}")
    else:
        want = _md5(f"{ha1}:{nonce}:{ha2}")
    return _same(fields.get("response", "").lower(), want)


def reply(status: str, cseq: str | None, headers: list[tuple[str, str]] | None = None) -> bytes:
    lines = [f"RTSP/1.0 {status}"]
    if cseq:
        lines.append(f"CSeq: {cseq}")
    lines += [f"{name}: {value}" for name, value in headers or []]
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


class RtspGate:
    """Listens on the RTSP port, lets a connection through to go2rtc once it logged in."""

    def __init__(self, username: str, password: str, upstream_port: int,
                 upstream_host: str = "127.0.0.1") -> None:
        self._username, self._password = username, password
        self._upstream = (upstream_host, upstream_port)
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task] = set()
        self.refused = 0          # connections closed without a right login
        self.passed = 0           # connections let through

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

    async def _login(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> bytes | None:
        """Talk to the client until a request carries the right login; that request's bytes."""
        nonce = secrets.token_hex(16)
        tries = 0
        challenge = [("WWW-Authenticate", f'Digest realm="{REALM}", nonce="{nonce}"'),
                     ("WWW-Authenticate", f'Basic realm="{REALM}"')]
        for _ in range(MAX_TRIES * 3):
            head = await reader.readuntil(b"\r\n\r\n")
            if len(head) > MAX_REQUEST:
                return None
            parsed = parse_request(head[:-4])
            if parsed is None:
                return None
            method, _uri, headers = parsed
            try:
                length = int(headers.get("content-length") or 0)
            except ValueError:
                return None
            if not 0 <= length <= MAX_REQUEST:
                return None
            body = await reader.readexactly(length) if length else b""
            if login_ok(headers.get("authorization"), method, self._username, self._password, nonce):
                return head + body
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
        try:
            first = await asyncio.wait_for(self._login(reader, writer), LOGIN_SECONDS)
        except (TimeoutError, asyncio.TimeoutError):
            first = None
        if first is None:
            self.refused += 1
            peer = writer.get_extra_info("peername")
            _LOGGER.debug("RTSP connection from %s closed without a login", peer[0] if peer else "?")
            return
        self.passed += 1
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
