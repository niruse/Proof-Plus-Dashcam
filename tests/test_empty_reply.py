"""An empty or unreadable cloud reply is a passing server fault, not a crash."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "proof_plus" / "api.py"
_SPEC = importlib.util.spec_from_file_location("proof_api", _PATH)
api = importlib.util.module_from_spec(_SPEC)
sys.modules["proof_api"] = api
_SPEC.loader.exec_module(api)


class Reply:
    """One HTTP reply; an empty body decodes to None, as aiohttp does."""

    def __init__(self, body: str, status: int = 200) -> None:
        self.body, self.status = body, status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def json(self, content_type=None):
        return json.loads(self.body) if self.body.strip() else None


class Session:
    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)

    def request(self, *_, **__):
        return self.replies.pop(0)

    def post(self, *_, **__):
        return self.replies.pop(0)


def client(*replies: Reply):
    made = api.ProofApiClient.__new__(api.ProofApiClient)
    made._session = Session(*replies)
    made._base_url = "https://cloud.invalid"
    made._username = "user"
    made._access_token = "token"
    made._refresh_token = "refresh"
    made._token_expires_at = time.time() + 86400
    made._token_lock = asyncio.Lock()
    made._on_tokens = None
    made.uid = made._im_ip = made._ws_port = None
    return made


CALLS = [
    lambda c: c.async_get_devices(),
    lambda c: c.async_get_account_config(),
    lambda c: c.async_get_files("1"),
    lambda c: c.async_get_profile(),
    lambda c: c.async_renew(),
    lambda c: c.async_send_code(),
]


@pytest.mark.parametrize("body", ["", "null", "[]", "<html>502 Bad Gateway</html>"])
@pytest.mark.parametrize("call", CALLS)
def test_unusable_reply_is_a_connection_error(call, body):
    with pytest.raises(api.ProofConnectionError):
        asyncio.run(call(client(Reply(body))))


def test_null_data_reads_as_empty():
    null = '{"success": true, "data": null}'
    assert asyncio.run(client(Reply(null)).async_get_devices()) == []
    assert asyncio.run(client(Reply(null)).async_get_account_config()) == {}


def test_normal_replies_still_work():
    devices = '{"success": true, "data": {"devs": [{"id": "1"}]}}'
    assert asyncio.run(client(Reply(devices)).async_get_devices()) == [{"id": "1"}]


def test_refused_session_is_still_an_auth_error():
    with pytest.raises(api.ProofAuthError):
        asyncio.run(client(Reply('{"error": "invalid_grant"}')).async_renew())
    # A 401 with an empty body goes through the renewal, which is refused here.
    with pytest.raises(api.ProofAuthError):
        asyncio.run(
            client(Reply("", 401), Reply('{"error": "invalid_grant"}')).async_get_devices()
        )
