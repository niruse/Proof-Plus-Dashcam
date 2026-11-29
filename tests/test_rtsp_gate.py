"""The login in front of the RTSP server (rtsp_gate.py): Digest and Basic.

The gate is plain asyncio, so it is loaded from its file and run against a
stand-in for go2rtc. The last test lets a real RTSP client (ffmpeg, when it is
installed) log in with Digest, the way a Hikvision / HiLook recorder does.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib.util
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

_FILE = next((Path(__file__).resolve().parents[1] / "custom_components").glob("*/rtsp_gate.py"))
_spec = importlib.util.spec_from_file_location("rtsp_gate", _FILE)
gate = importlib.util.module_from_spec(_spec)
sys.modules["rtsp_gate"] = gate
_spec.loader.exec_module(gate)

USER, PASSWORD = "nvr", "s3cret pass"
URL = "rtsp://127.0.0.1:8564/dashcam"


def md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()  # noqa: S324


def digest(method: str, uri: str, nonce: str, user: str = USER, password: str = PASSWORD,
           realm: str = gate.REALM) -> str:
    response = md5(f"{md5(f'{user}:{realm}:{password}')}:{nonce}:{md5(f'{method}:{uri}')}")
    return (f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", '
            f'response="{response}"')


def basic(user: str = USER, password: str = PASSWORD) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def test_parse_request():
    head = b"DESCRIBE rtsp://h/x RTSP/1.0\r\nCSeq: 2\r\nUser-Agent: NVR\r\nAuthorization: Basic abc"
    assert gate.parse_request(head) == ("DESCRIBE", "rtsp://h/x", {
        "cseq": "2", "user-agent": "NVR", "authorization": "Basic abc"})
    assert gate.parse_request(b"GET / HTTP/1.1\r\nHost: x") is None        # not RTSP
    assert gate.parse_request(b"nonsense") is None and gate.parse_request(b"") is None


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (lambda n: digest("DESCRIBE", URL, n), True),
        (lambda n: digest("DESCRIBE", URL, n).replace("Digest ", "digest "), True),
        (lambda n: basic(), True),
        (lambda n: digest("DESCRIBE", URL, n, password="wrong"), False),
        (lambda n: digest("DESCRIBE", URL, n, user="other"), False),
        (lambda n: digest("DESCRIBE", URL, "0" * 32), False),               # an old or invented nonce
        (lambda n: digest("SETUP", URL, n), False),                         # made for another request
        (lambda n: digest("DESCRIBE", URL, n, realm="elsewhere"), False),
        (lambda n: basic(password="wrong"), False),
        (lambda n: "Basic not-base64!", False),
        (lambda n: "Bearer token", False),
        (lambda n: "", False),
        (lambda n: None, False),
    ],
)
def test_login_ok(header, expected):
    nonce = "a" * 32
    assert gate.login_ok(header(nonce), "DESCRIBE", USER, PASSWORD, nonce) is expected


def test_login_with_qop_and_other_letters():
    nonce, uri = "b" * 32, URL
    ha1, ha2 = md5(f"{USER}:{gate.REALM}:{PASSWORD}"), md5(f"DESCRIBE:{uri}")
    response = md5(f"{ha1}:{nonce}:00000001:abcd:auth:{ha2}")
    header = (f'Digest username="{USER}", realm="{gate.REALM}", nonce="{nonce}", uri="{uri}", '
              f'qop=auth, nc=00000001, cnonce="abcd", response="{response}"')
    assert gate.login_ok(header, "DESCRIBE", USER, PASSWORD, nonce)
    # a password with letters outside ASCII must not break the comparison
    assert gate.login_ok(basic(password="סיסמה"), "DESCRIBE", USER, "סיסמה", nonce)
    assert not gate.login_ok(basic(password="סיסמה"), "DESCRIBE", USER, PASSWORD, nonce)


class Upstream:
    """Stands in for go2rtc: notes what reaches it and answers every request."""

    def __init__(self) -> None:
        self.seen: list[bytes] = []
        self.server: asyncio.Server | None = None

    async def start(self) -> int:
        async def handle(reader, writer):
            try:
                while True:
                    head = await reader.readuntil(b"\r\n\r\n")
                    self.seen.append(head)
                    cseq = gate.parse_request(head[:-4])[2].get("cseq")
                    writer.write(gate.reply("200 OK", cseq, [("Server", "upstream")]))
                    await writer.drain()
            except (asyncio.IncompleteReadError, OSError):
                pass
            finally:
                writer.close()

        self.server = await asyncio.start_server(handle, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]


async def ask(reader, writer, method: str, cseq: int, auth: str | None = None) -> tuple[str, dict]:
    lines = [f"{method} {URL} RTSP/1.0", f"CSeq: {cseq}"] + ([f"Authorization: {auth}"] if auth else [])
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
    await writer.drain()
    head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)).decode()
    status = head.split("\r\n")[0]
    headers: dict[str, list[str]] = {}
    for line in head.split("\r\n")[1:]:
        name, sep, value = line.partition(":")
        if sep:
            headers.setdefault(name.strip().lower(), []).append(value.strip())
    return status, headers


async def started() -> tuple[object, Upstream, int]:
    upstream = Upstream()
    the_gate = gate.RtspGate(USER, PASSWORD, await upstream.start())
    return the_gate, upstream, await the_gate.async_start(0, "127.0.0.1")


def nonce_of(headers: dict) -> str:
    offered = headers["www-authenticate"]
    assert offered[0].startswith("Digest ") and offered[1].startswith("Basic "), offered
    return offered[0].split('nonce="')[1].split('"')[0]


def test_digest_login_reaches_the_server():
    async def run():
        the_gate, upstream, port = await started()
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        status, headers = await ask(reader, writer, "OPTIONS", 1)
        assert status == "RTSP/1.0 200 OK" and headers["cseq"] == ["1"] and "DESCRIBE" in headers["public"][0]
        assert upstream.seen == []                                   # nothing passed before the login
        status, headers = await ask(reader, writer, "DESCRIBE", 2)
        assert status == "RTSP/1.0 401 Unauthorized" and headers["cseq"] == ["2"]
        nonce = nonce_of(headers)
        status, headers = await ask(reader, writer, "DESCRIBE", 3, digest("DESCRIBE", URL, nonce, password="no"))
        assert status == "RTSP/1.0 401 Unauthorized" and upstream.seen == []
        status, headers = await ask(reader, writer, "DESCRIBE", 4, digest("DESCRIBE", URL, nonce))
        assert status == "RTSP/1.0 200 OK" and headers["server"] == ["upstream"] and headers["cseq"] == ["4"]
        assert len(upstream.seen) == 1 and upstream.seen[0].startswith(b"DESCRIBE " + URL.encode())
        # from here on everything passes untouched, with or without a login on it
        status, headers = await ask(reader, writer, "SETUP", 5)
        assert status == "RTSP/1.0 200 OK" and headers["server"] == ["upstream"] and len(upstream.seen) == 2
        assert (the_gate.passed, the_gate.refused) == (1, 0)
        writer.close()
        await the_gate.async_stop()
        upstream.server.close()

    asyncio.run(run())


def test_basic_login_and_wrong_logins():
    async def run():
        the_gate, upstream, port = await started()
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        status, headers = await ask(reader, writer, "DESCRIBE", 1, basic())
        assert status == "RTSP/1.0 200 OK" and headers["server"] == ["upstream"]
        writer.close()
        # wrong again and again: the connection is closed, nothing reaches the server
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        seen_before = len(upstream.seen)
        closed = False
        for cseq in range(1, gate.MAX_TRIES + 3):
            try:
                status, _headers = await ask(reader, writer, "DESCRIBE", cseq, basic(password="guess"))
            except (asyncio.IncompleteReadError, ConnectionError, OSError):
                closed = True
                break
            assert status == "RTSP/1.0 401 Unauthorized"
        assert closed and len(upstream.seen) == seen_before and the_gate.refused == 1
        # not RTSP at all
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        await writer.drain()
        assert await asyncio.wait_for(reader.read(), 5) == b"" and the_gate.refused == 2
        writer.close()
        await the_gate.async_stop()
        upstream.server.close()

    asyncio.run(run())


def test_why_a_login_is_refused():
    known = lambda nonce: nonce == "abc"
    fault = lambda header: gate.login_fault(header, "DESCRIBE", USER, PASSWORD, known)
    assert fault(None) == gate.NO_LOGIN and fault("") == gate.NO_LOGIN
    assert fault(digest("DESCRIBE", URL, "abc")) == ""
    assert fault(digest("DESCRIBE", URL, "abc", password="old")) == gate.WRONG_PASSWORD
    assert fault(digest("DESCRIBE", URL, "abc", user="proof")) == gate.OTHER_USER
    assert fault(digest("DESCRIBE", URL, "gone")) == gate.STALE
    assert fault(digest("DESCRIBE", URL, "abc", realm="else")) == gate.STALE
    assert fault(basic()) == "" and fault(basic(password="old")) == gate.WRONG_PASSWORD
    assert fault(basic(user="proof")) == gate.OTHER_USER
    assert fault("Basic !!!") == gate.MALFORMED and fault("Bearer x") == gate.MALFORMED
    # the old yes/no still answers for one nonce
    assert gate.login_ok(digest("DESCRIBE", URL, "abc"), "DESCRIBE", USER, PASSWORD, "abc")
    assert not gate.login_ok(digest("DESCRIBE", URL, "abc"), "DESCRIBE", USER, PASSWORD, "abd")


def test_a_challenge_can_be_answered_on_another_connection():
    async def run():
        the_gate, upstream, port = await started()
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        status, headers = await ask(reader, writer, "DESCRIBE", 1)
        nonce = nonce_of(headers)
        writer.close()                                   # as some recorders do after a 401
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        status, headers = await ask(reader, writer, "DESCRIBE", 2, digest("DESCRIBE", URL, nonce))
        assert status == "RTSP/1.0 200 OK" and headers["server"] == ["upstream"]
        writer.close()
        # but not for ever
        assert the_gate._nonce_known(nonce) and not the_gate._nonce_known(nonce, time.time() + gate.NONCE_SECONDS + 1)
        fresh = the_gate._new_nonce(time.time() + gate.NONCE_SECONDS + 2)
        assert nonce not in the_gate._nonces and fresh in the_gate._nonces
        await the_gate.async_stop()
        upstream.server.close()

    asyncio.run(run())


def test_the_gate_says_who_was_refused_and_why(caplog):
    async def run():
        events = []
        the_gate, upstream, port = await started()
        the_gate._on_event = lambda: events.append(1)
        # a recorder with the old password: a 401, its answer, another 401, and it hangs up
        for _ in range(gate.REFUSED_TIMES):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            status, headers = await ask(reader, writer, "DESCRIBE", 1)
            status, headers = await ask(reader, writer, "DESCRIBE", 2,
                                        digest("DESCRIBE", URL, nonce_of(headers), password="old"))
            assert status == "RTSP/1.0 401 Unauthorized"
            writer.close()
            await writer.wait_closed()
            await asyncio.sleep(0.05)
        assert the_gate.refused == gate.REFUSED_TIMES and len(events) == gate.REFUSED_TIMES
        assert the_gate.last_refused["address"] == "127.0.0.1"
        assert the_gate.last_refused["why"] == gate.WRONG_PASSWORD
        assert the_gate.refused_peers() == [("127.0.0.1", gate.WRONG_PASSWORD)]
        assert the_gate.refused_peers(time.time() + gate.REFUSED_WINDOW + 1) == []      # it stopped trying
        summary = the_gate.summary()
        assert summary["refused"] == gate.REFUSED_TIMES and summary["passed"] == 0
        assert PASSWORD not in repr(summary) and "old" not in repr(summary)
        # one that never sends a login at all
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        await ask(reader, writer, "DESCRIBE", 1)
        writer.close()
        await writer.wait_closed()
        await asyncio.sleep(0.05)
        assert the_gate.last_refused["why"] == gate.NO_LOGIN
        # the right login clears it
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        status, headers = await ask(reader, writer, "DESCRIBE", 1)
        status, headers = await ask(reader, writer, "DESCRIBE", 2, digest("DESCRIBE", URL, nonce_of(headers)))
        assert status == "RTSP/1.0 200 OK" and the_gate.refused_peers() == [] and the_gate.passed == 1
        writer.close()
        await the_gate.async_stop()
        upstream.server.close()

    import logging
    with caplog.at_level(logging.INFO, logger="rtsp_gate"):
        asyncio.run(run())
    refused = [r.getMessage() for r in caplog.records if "refused:" in r.getMessage()]
    assert len(refused) == 1 and "127.0.0.1" in refused[0] and gate.WRONG_PASSWORD in refused[0]   # once a minute
    assert any("accepted" in r.getMessage() for r in caplog.records)
    assert not any(PASSWORD in r.getMessage() for r in caplog.records)


def test_only_so_many_addresses_are_remembered():
    the_gate = gate.RtspGate(USER, PASSWORD, 1)
    for n in range(gate.MAX_PEERS + 5):
        the_gate._note(f"10.0.0.{n}", gate.NO_LOGIN, now=1000.0 + n)
    assert len(the_gate._peers) == gate.MAX_PEERS and "10.0.0.0" not in the_gate._peers


def _ffmpeg() -> str | None:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return shutil.which("ffmpeg")


@pytest.mark.skipif(_ffmpeg() is None, reason="no ffmpeg to act as the recorder")
def test_a_real_client_logs_in_with_digest():
    """ffmpeg answers a Digest challenge the way recorders do; its DESCRIBE must get through."""
    async def run():
        the_gate, upstream, port = await started()
        url = f"rtsp://{USER}:{PASSWORD.replace(' ', '%20')}@127.0.0.1:{port}/dashcam"
        process = await asyncio.create_subprocess_exec(
            _ffmpeg(), "-v", "error", "-rtsp_transport", "tcp", "-i", url, "-t", "1", "-f", "null", "-",
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            await asyncio.wait_for(process.wait(), 20)
        except (TimeoutError, asyncio.TimeoutError):
            process.kill()
        assert the_gate.passed >= 1, "the client's login was not accepted"
        assert any(head.startswith(b"DESCRIBE ") and b"Digest" in head for head in upstream.seen), upstream.seen
        await the_gate.async_stop()
        upstream.server.close()

    asyncio.run(run())
