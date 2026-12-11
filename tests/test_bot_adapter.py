"""Bot adapter contracts. Hermes host is stubbed; network is always mocked.

Transport parsing, access policy, lifecycle and event normalization are real.
Fixtures isolate host modules and use a temporary home; no live receipts.
"""
import asyncio
import _modules
import json
import sys
import types
from dataclasses import dataclass
from pathlib import Path

import pytest
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@dataclass
class Result:
    success: bool
    message_id: str | None = None
    error: str | None = None


class HostBase:
    def __init__(self, config, platform):
        self.config, self.platform = config, platform
        self.events = []
        self.fatal = None
        self._running = False

    def build_source(self, **kwargs):
        return kwargs

    async def handle_message(self, event):
        self.events.append(event)

    def _mark_connected(self):
        self._running = True
        self.fatal = None

    def _mark_disconnected(self):
        self._running = False

    def _set_fatal_error(self, code, message, *, retryable):
        self.fatal = (code, message, retryable)
        self._running = False


@pytest.fixture
def host(monkeypatch, tmp_path):
    for name in list(__import__('os').environ):
        if name.startswith('ZALO_'):
            monkeypatch.delenv(name)
    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    modules = {}
    for name in ('agent', 'agent.secret_scope', 'gateway', 'gateway.platforms',
                 'gateway.platforms.base', 'gateway.config', 'gateway.status',
                 'hermes_cli', 'hermes_cli.config', 'hermes_constants'):
        modules[name] = types.ModuleType(name)
        monkeypatch.setitem(sys.modules, name, modules[name])
    secret = modules['agent.secret_scope']
    secret.UnscopedSecretError = type('UnscopedSecretError', (Exception,), {})
    secret.get_secret = lambda name, default=None: __import__('os').getenv(name, default)
    base = modules['gateway.platforms.base']
    base.BasePlatformAdapter = HostBase
    base.SendResult = Result
    base.MessageEvent = types.SimpleNamespace
    base.MessageType = types.SimpleNamespace(TEXT='text', PHOTO='photo', VOICE='voice')
    modules['gateway.config'].Platform = lambda value: value
    routes = {'gateway': {'profile_routes': []}}
    modules['hermes_cli.config'].load_config = lambda: routes
    modules['hermes_cli.config'].read_user_config_raw = lambda path=None: routes
    modules['hermes_constants'].get_hermes_home = lambda: tmp_path
    locks = []
    modules['gateway.status'].acquire_scoped_lock = lambda *args: (locks.append(('acquire', args)) or (True, None))
    modules['gateway.status'].release_scoped_lock = lambda *args: locks.append(('release', args))
    assert (ROOT / 'bot_adapter.py').exists(), 'Bot adapter is not implemented'
    module = _modules.load("bot_adapter", "zalo_bot_contract")
    return types.SimpleNamespace(module=module, routes=routes, locks=locks, modules=modules, home=tmp_path)


def test_registration_requires_explicit_activation_and_seeds_routes(host, monkeypatch):
    m = host.module
    captured = {}
    m.register(types.SimpleNamespace(register_platform=lambda **kw: captured.update(kw)))
    assert captured['name'] == 'zalo'
    assert captured['standalone_sender_fn'] is m._standalone_send
    monkeypatch.setenv('ZALO_BOT_TOKEN', 'test-only-token')
    assert m._env_enablement() is None
    assert not m.check_requirements()
    monkeypatch.setenv('ZALO_BOT_ENABLED', 'true')
    host.routes['gateway']['profile_routes'] = [
        {'platform': 'zalo', 'chat_id': 'zgr-team', 'profile': 'work'},
        {'platform': 'zalo', 'chat_id': '9007199254740993123', 'profile': 'work'},
        {'platform': 'zalo-user', 'chat_id': 'personal', 'profile': 'work'},
    ]
    monkeypatch.setenv('ZALO_BOT_ALLOWED_DIRECT_CHATS', '9007199254740993123,unrouted')
    extra = m._env_enablement()
    assert extra['group_chat_ids'] == ['zgr-team']
    assert extra['direct_chat_ids'] == ['9007199254740993123']
    assert m.check_requirements()
    assert m.validate_config(types.SimpleNamespace(extra=extra))
    adapter = captured['adapter_factory'](types.SimpleNamespace(extra=extra))
    assert adapter.platform == 'zalo'
    assert adapter.enforces_own_access_policy is True
    assert adapter._groups == {'zgr-team': {'allow_from': ['*']}}
    assert m.is_connected(types.SimpleNamespace(extra=extra)) is False
    monkeypatch.delenv('ZALO_BOT_TOKEN')
    assert m._env_enablement() is None


def routed_adapter(host, monkeypatch):
    monkeypatch.setenv('ZALO_BOT_ENABLED', 'true')
    monkeypatch.setenv('ZALO_BOT_TOKEN', 'test-only-token')
    monkeypatch.setenv('ZALO_BOT_ALLOWED_DIRECT_CHATS', '9007199254740993123')
    host.routes['gateway']['profile_routes'] = [
        {'platform': 'zalo', 'chat_id': chat, 'profile': 'work'}
        for chat in ('zgr-team', '9007199254740993123', 'routed-but-not-direct')]
    return host.module.ZaloBotAdapter(types.SimpleNamespace(extra={'group_chat_ids': ['injected']}))


@pytest.mark.parametrize('chat,kind,allowed', [
    ('zgr-team', 'GROUP', True), ('zgr-other', 'GROUP', False),
    ('9007199254740993123', 'PRIVATE', True), ('routed-but-not-direct', 'PRIVATE', False),
    ('injected', 'GROUP', False), ('zgr-team', 'PRIVATE', False),
    ('9007199254740993123', 'GROUP', False), ('zgr-team', 'unknown', False),
])
def test_route_policy_gates_inbound_and_outbound(host, monkeypatch, chat, kind, allowed):
    a = routed_adapter(host, monkeypatch)
    monkeypatch.setenv('ZALO_ALLOW_ALL_USERS', 'true')  # never bypasses routes
    import aiohttp
    from test_bot_api import HTTP
    http = HTTP([(200, '{"ok":true,"result":{"message_id":9007199254740993124}}')])
    monkeypatch.setattr(aiohttp, 'ClientSession', http.session)
    message = {'message': {'chat': {'id': chat, 'chat_type': kind},
                          'from': {'id': 'someone'}, 'message_id': 'incoming', 'text': 'hello'}}
    asyncio.run(a._process_update(message))
    assert len(a.events) == int(allowed)
    # Outbound has no trusted type supplied by provider: policy classifies it.
    out_allowed = chat in {'zgr-team', '9007199254740993123'}
    result = asyncio.run(a.send(chat, 'reply', metadata={'chat_type': kind}))
    assert result.success is out_allowed
    assert len(http.calls) == int(out_allowed)
    if out_allowed:
        assert http.calls[0][1]['json'] == {'chat_id': chat, 'text': 'reply'}
        assert result.message_id == '9007199254740993124'


def test_quote_media_big_ids_and_deduplication(host, monkeypatch):
    a = routed_adapter(host, monkeypatch)
    a._bot_user_id = 'bot-id'
    event = {'ok': True, 'event_name': 'message.image.received', 'message': {
        'chat': {'id': 'zgr-team', 'chat_type': 'GROUP'}, 'from': {'id': 9007199254740993123},
        'message_id': 9007199254740993124, 'text': 'this one?',
        'photo': 'https://cdn.example/image.jpg', 'voice_url': 'https://cdn.example/voice.mp3',
        'quote': {'globalMsgId': 9007199254740993125, 'msg': 'original',
                  'ownerId': 'bot-id', 'owner_name': 'Bot'}}}
    asyncio.run(a._process_update(event))
    asyncio.run(a._process_update({'result': event}))
    assert len(a.events) == 1
    actual = a.events[0]
    assert actual.source['user_id'] == '9007199254740993123'
    assert actual.message_id == '9007199254740993124'
    assert actual.reply_to_message_id == '9007199254740993125'
    assert actual.reply_to_text == 'original'
    assert actual.reply_to_author_name == 'Bot'
    assert actual.reply_to_is_own_message
    assert actual.media_urls == ['https://cdn.example/image.jpg', 'https://cdn.example/voice.mp3']
    assert actual.media_types == ['image', 'audio']
    assert actual.text == 'this one?'
    assert actual.source['chat_type'] == 'group'


def test_empty_routes_and_self_messages_are_denied(host, monkeypatch):
    a = routed_adapter(host, monkeypatch)
    a._bot_user_id = 'self'
    asyncio.run(a._process_update({'message': {'chat': {'id': 'zgr-team', 'chat_type': 'GROUP'},
                         'from': {'id': 'self'}, 'message_id': 'm', 'text': 'self'}}))
    assert a.events == []
    host.routes.clear()
    assert not asyncio.run(a.send('zgr-team', 'must not send')).success
    assert not asyncio.run(a.send(9007199254740992.0, 'must not send')).success


def test_connect_poll_and_disconnect_use_separate_token_lock(host, monkeypatch):
    a = routed_adapter(host, monkeypatch)
    import aiohttp
    from test_bot_api import HTTP
    http = HTTP([(200, '{"ok":true,"result":{"id":"bot-id","account_name":"Bot","can_join_groups":true}}')])
    monkeypatch.setattr(aiohttp, 'ClientSession', http.session)
    started = asyncio.Event()

    async def poll():
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(a, '_poll_loop', poll, raising=False)

    async def run():
        assert await a.connect()
        await started.wait()
        assert a._bot_user_id == 'bot-id'
        assert a._can_join_groups is True
        assert a._running
        assert await a.connect()  # idempotent; no second lock or poller
        await a.disconnect()
        await a.disconnect()
        assert not a._running
        assert a._poll_task is None

    asyncio.run(run())
    assert len(http.calls) == 1  # no implicit deleteWebhook
    assert [action for action, _ in host.locks] == ['acquire', 'release']
    scope, identity = host.locks[0][1][:2]
    assert scope == 'zalo'
    assert identity and 'test-only-token' not in identity
    assert host.locks[1][1] == (scope, identity)


def incoming(message_id='m', chat_id='zgr-team', kind='GROUP'):
    return {'event_name': 'message.text.received', 'message': {
        'chat': {'id': chat_id, 'chat_type': kind},
        'from': {'id': 'someone'}, 'message_id': message_id, 'text': 'hello'}}


def test_poll_normalizes_backoff_caps_and_stops_on_auth_failure(host, monkeypatch):
    a = routed_adapter(host, monkeypatch)
    import aiohttp
    from test_bot_api import HTTP
    replies = [(200, '{"ok":false,"error_code":408}'),
               (200, json.dumps({'ok': True, **incoming('flat')})),
               (200, json.dumps({'ok': True, 'result': incoming('nested')}))]
    replies += [(200, '{"ok":false,"error_code":429}')] * 8
    replies += [(401, 'SECRET')]
    http = HTTP(replies)
    monkeypatch.setattr(aiohttp, 'ClientSession', http.session)
    delays = []

    async def sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(host.module.asyncio, 'sleep', sleep)
    a._running = True
    asyncio.run(a._poll_loop())
    assert [e.message_id for e in a.events] == ['flat', 'nested']
    assert [n for n in delays if n >= 1] == [2, 4, 8, 16, 32, 60, 60, 60]
    assert not a._running
    assert a.fatal and a.fatal[2] is False
    assert 'SECRET' not in str(a.fatal)
    for url, kwargs in http.calls:
        assert url.endswith('/getUpdates')
        assert kwargs['json'] == {'timeout': '30'}  # no invented offset
        assert kwargs['timeout'].total > 30


def test_poll_retries_pending_handoff_before_fetching_next_event(host, monkeypatch):
    a = routed_adapter(host, monkeypatch)
    calls, attempts = [], []

    async def api(token, method, payload=None, **kwargs):
        calls.append(method)
        if len(calls) == 1:
            return {'ok': True, 'result': incoming()}
        raise host.module.bot_api.BotAPIError('api_401')

    async def handler(event):
        attempts.append(event.message_id)
        if len(attempts) == 1:
            raise RuntimeError('SECRET')
        a.events.append(event)

    async def sleep(seconds):
        assert seconds <= 60

    monkeypatch.setattr(host.module.bot_api, 'call', api)
    monkeypatch.setattr(a, 'handle_message', handler)
    monkeypatch.setattr(host.module.asyncio, 'sleep', sleep)
    a._running = True
    asyncio.run(a._poll_loop())
    assert calls == ['getUpdates', 'getUpdates']
    assert attempts == ['m', 'm']
    assert len(a.events) == 1


def test_text_splitting_preserves_unicode_plain_content_and_receipts(host, monkeypatch):
    a = routed_adapter(host, monkeypatch)
    import aiohttp
    from test_bot_api import HTTP
    http = HTTP([(200, json.dumps({'ok': True, 'result': {'message_id': str(n)}})) for n in range(20)])
    monkeypatch.setattr(aiohttp, 'ClientSession', http.session)
    text = '**plain**\n' + '\U0001f600' * 2100 + ' end'
    result = asyncio.run(a.send_text('zgr-team', text))
    assert result.success
    chunks = [kwargs['json']['text'] for _, kwargs in http.calls]
    assert len(chunks) > 1
    assert ''.join(chunks) == text
    assert all(0 < len(c.encode('utf-16-le')) // 2 <= 2000 for c in chunks)
    assert result.message_id == str(len(chunks) - 1)
    assert all(set(kwargs['json']) == {'chat_id', 'text'} for _, kwargs in http.calls)


def test_photo_and_typing_have_native_payloads(host, monkeypatch):
    a = routed_adapter(host, monkeypatch)
    import aiohttp
    from test_bot_api import HTTP
    http = HTTP([(200, '{"ok":true,"result":{"message_id":"p"}}'), (200, '{"ok":true}')])
    monkeypatch.setattr(aiohttp, 'ClientSession', http.session)
    result = asyncio.run(a.send_image('zgr-team', 'https://cdn.example/x.jpg', caption='photo', reply_to='ignored'))
    assert result.success and result.message_id == 'p'
    asyncio.run(a.send_typing('zgr-team'))
    assert http.calls[0][0].endswith('/sendPhoto')
    assert http.calls[0][1]['json'] == {'chat_id': 'zgr-team', 'photo': 'https://cdn.example/x.jpg', 'caption': 'photo'}
    assert http.calls[1][0].endswith('/sendChatAction')
    assert http.calls[1][1]['json'] == {'chat_id': 'zgr-team', 'action': 'typing'}


def test_profile_scope_change_does_not_change_gateway_identity(host, monkeypatch):
    a = routed_adapter(host, monkeypatch)
    monkeypatch.setattr(host.modules['hermes_cli.config'], 'load_config', lambda: {})
    monkeypatch.setattr(host.modules['agent.secret_scope'], 'get_secret', lambda *args: None)
    calls = []
    async def call(token, method, payload=None, **kwargs):
        calls.append(token)
        return {'ok': True, 'result': {'message_id': 'receipt'}}
    monkeypatch.setattr(host.module.bot_api, 'call', call)
    assert asyncio.run(a.send('zgr-team', 'reply')).success
    asyncio.run(a._process_update(incoming()))
    assert len(a.events) == 1
    assert calls == ['test-only-token']
    host.routes.clear()
    assert not asyncio.run(a.send('zgr-team', 'revoked route')).success


def test_unsupported_media_and_legacy_directives_never_emit_paths(host, monkeypatch):
    a = routed_adapter(host, monkeypatch)
    calls = []
    async def call(*args, **kwargs):
        calls.append(args)
        return {'ok': True, 'result': {'message_id': 'unexpected'}}
    monkeypatch.setattr(host.module.bot_api, 'call', call)
    for method in ('send_document', 'send_image_file', 'send_video', 'send_voice', 'send_animation'):
        result = asyncio.run(getattr(a, method)('zgr-team', '/private/secret.pdf'))
        assert not result.success and '/private' not in result.error
    for text in ('MEDIA:/private/secret.pdf', 'media: file:///private/secret.pdf'):
        assert not asyncio.run(a.send('zgr-team', text)).success
    for sentinel in ('NO_REPLY', 'SILENT', 'SKIP'):
        asyncio.run(a.send('zgr-team', sentinel))
    assert not calls


def test_standalone_text_photo_and_media_preflight(host, monkeypatch):
    routed_adapter(host, monkeypatch)
    m = host.module
    calls = []
    async def call(token, method, payload=None, **kwargs):
        calls.append((method, payload))
        return {'ok': True, 'result': {'message_id': 'receipt'}}
    monkeypatch.setattr(m.bot_api, 'call', call)
    assert asyncio.run(m._standalone_send(None, 'zgr-team', 'text'))['success']
    assert asyncio.run(m._standalone_send(None, 'zgr-team', 'caption', media_files=[('https://cdn.example/x.jpg', 'image')]))['success']
    assert [x[0] for x in calls] == ['sendMessage', 'sendPhoto']
    count = len(calls)
    result = asyncio.run(m._standalone_send(None, 'zgr-team', 'text', media_files=['https://cdn.example/x.jpg', '/private/secret.pdf']))
    assert not result.get('success') and '/private' not in result['error']
    assert len(calls) == count, 'Preflight all media before sending anything'
