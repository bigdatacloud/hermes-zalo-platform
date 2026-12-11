"""Contract tests: real transport logic, mocked HTTP only; no live messages."""
import asyncio
import importlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture
def api():
    assert (ROOT / "bot_api.py").exists(), "Bot API transport is not implemented"
    return importlib.import_module("bot_api")


class HTTP:
    """aiohttp boundary double; records actual URL/payload sent by transport."""
    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = []

    def session(self):
        owner = self

        class Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            def post(self, url, **kwargs):
                owner.calls.append((url, kwargs))
                response = next(owner.replies)
                if isinstance(response, Exception):
                    raise response
                status, body = response

                class Response:
                    async def __aenter__(self):
                        return self

                    async def __aexit__(self, *args):
                        return False

                    async def text(self):
                        return body

                result = Response()
                result.status = status
                return result

        return Session()


def test_poll_flat_envelope_and_normal_timeout(api, monkeypatch):
    import aiohttp
    flat = {"ok": True, "event_name": "message.text.received", "message": {
        "message_id": "9007199254740993123", "text": "hello"}}
    http = HTTP([(200, json.dumps(flat)), (200, '{"ok":false,"error_code":408}'),
                 (408, '<html>timeout</html>')])
    monkeypatch.setattr(aiohttp, "ClientSession", http.session)
    assert asyncio.run(api.call("test-token", "getUpdates", {"timeout": "30"}, timeout=45)) == flat
    assert asyncio.run(api.call("test-token", "getUpdates"))["error_code"] == 408
    assert asyncio.run(api.call("test-token", "getUpdates"))["error_code"] == 408
    url, args = http.calls[0]
    assert url == "https://bot-api.zaloplatforms.com/bottest-token/getUpdates"
    assert args["json"] == {"timeout": "30"}
    assert args["timeout"].total == 45
    assert args["allow_redirects"] is False


@pytest.mark.parametrize("reply,code,retryable", [
    (OSError("https://host/botSECRET/sendMessage"), "transport", True),
    ((503, "SECRET proxy error /opt/data/key"), "http_503", True),
    ((429, '{"ok":false,"description":"SECRET"}'), "http_429", True),
    ((200, '{"ok":false,"error_code":401,"description":"SECRET"}'), "api_401", False),
    ((200, '["SECRET"]'), "invalid_response", False),
    ((200, '{"ok":"true","description":"SECRET"}'), "invalid_response", False),
    ((302, '{"ok":true}'), "http_302", False),
])
def test_errors_are_sanitized_and_never_retried(api, monkeypatch, reply, code, retryable):
    import aiohttp
    http = HTTP([reply])
    monkeypatch.setattr(aiohttp, "ClientSession", http.session)
    with pytest.raises(api.BotAPIError) as raised:
        asyncio.run(api.call("SECRET", "sendMessage", {"chat_id": "123", "text": "hello"}))
    assert raised.value.code == code
    assert raised.value.retryable is retryable
    assert "SECRET" not in str(raised.value)
    assert "SECRET" not in repr(raised.value)
    assert raised.value.__suppress_context__
    assert len(http.calls) == 1


def test_unknown_methods_rejected_without_http(api, monkeypatch):
    import aiohttp
    http = HTTP([])
    monkeypatch.setattr(aiohttp, "ClientSession", http.session)
    with pytest.raises(api.BotAPIError):
        asyncio.run(api.call("SECRET", "sendDocument"))
    assert http.calls == []


@pytest.mark.parametrize('method,payload', [
    ('sendPhoto', {'chat_id': 'zgr-team', 'photo': 'https://cdn.example/x.png', 'caption': 'image'}),
    ('sendChatAction', {'chat_id': 'zgr-team', 'action': 'typing'}),
])
def test_documented_photo_and_typing_methods(api, monkeypatch, method, payload):
    import aiohttp
    http = HTTP([(200, '{"ok":true,"result":{"message_id":"photo-id"}}')])
    monkeypatch.setattr(aiohttp, 'ClientSession', http.session)
    assert asyncio.run(api.call('test-token', method, payload))['ok'] is True
    assert http.calls[0][1]['json'] == payload
