"""Real loopback HTTP tests, not live Zalo API acceptance."""
import asyncio
import _modules
from aiohttp import web

api = _modules.load("bot_api", "bot_http_under_test")


def test_http_json_receipt_and_token_error_sanitization():
    async def scenario():
        requests = []
        async def handler(request):
            payload = await request.json()
            requests.append((request.method, request.path, payload))
            if request.path.endswith('/sendMessage'):
                return web.json_response({'ok': True, 'result': {'message_id': '9223372036854775807'}})
            return web.json_response({'ok': False, 'error_code': 401,
                                     'description': 'provider echoes FIXTURE_TOKEN /private/file.pdf'})
        app = web.Application()
        app.router.add_post('/{path:.*}', handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        original = api.API_BASE
        api.API_BASE = 'http://127.0.0.1:' + str(site._server.sockets[0].getsockname()[1])
        try:
            payload = {'chat_id': '9223372036854775806', 'text': 'Vietnamese test: Xin chào'}
            result = await api.call('FIXTURE_TOKEN', 'sendMessage', payload)
            assert result['result']['message_id'] == '9223372036854775807'
            assert requests[0] == ('POST', '/botFIXTURE_TOKEN/sendMessage', payload)
            try:
                await api.call('FIXTURE_TOKEN', 'getMe')
            except api.BotAPIError as exc:
                assert 'FIXTURE_TOKEN' not in str(exc)
                assert '/private/' not in str(exc)
                assert '401' in str(exc)
            else:
                raise AssertionError('Provider failure must not become a success')
            assert len(requests) == 2, 'No automatic HTTP retries'
        finally:
            api.API_BASE = original
            await runner.cleanup()
    asyncio.run(scenario())
