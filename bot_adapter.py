"""Official Zalo Bot transport for Hermes, registered under stable ID ``zalo``.

This is not the personal-account transport. Polling is opt-in, route membership
is mandatory in both directions, and DMs require a second explicit allowlist.
Group delivery is limited by Zalo to mentions/replies; no ambient capture.
"""
import asyncio
from collections import OrderedDict
import os
from pathlib import Path
import re
from urllib.parse import urlsplit


def _https_url(value):
    if not isinstance(value, str) or any(c.isspace() for c in value):
        return False
    try:
        url = urlsplit(value)
        return (url.scheme == 'https' and bool(url.hostname)
                and not url.username and not url.password and '\\' not in value)
    except ValueError:
        return False


def _text(value):
    return value if isinstance(value, str) else ''

from agent.secret_scope import UnscopedSecretError, get_secret
from gateway.config import Platform
from gateway.platforms.base import BasePlatformAdapter, MessageEvent, MessageType, SendResult

try:
    from . import bot_api
except ImportError:  # Hermes can load a plugin module directly by filename.
    import bot_api

MAX_MESSAGE_LENGTH = 1900


def _token():
    try:
        value = get_secret('ZALO_BOT_TOKEN')
    except UnscopedSecretError:
        value = os.getenv('ZALO_BOT_TOKEN')
    return value.strip() if isinstance(value, str) else ''


def check_requirements():
    return os.getenv('ZALO_BOT_ENABLED', '').strip().lower() == 'true' and bool(_token())


def validate_config(config):
    return check_requirements()


def is_connected(config):
    # Configuration is not evidence that a listener is running.
    return False


def _configured_route_chats(config_path=None):
    try:
        from hermes_cli.config import load_config, read_user_config_raw
        config = read_user_config_raw(config_path) if config_path else load_config()
        routes = config.get('gateway', {}).get('profile_routes', [])
        return {str(r['chat_id']) for r in routes if isinstance(r, dict)
                and r.get('platform') == 'zalo' and r.get('chat_id') and r.get('profile')}
    except Exception:
        return set()


def _policy(config_path=None, direct=None):
    routed = _configured_route_chats(config_path)
    if direct is None:
        direct = {s.strip() for s in os.getenv('ZALO_BOT_ALLOWED_DIRECT_CHATS', '').split(',') if s.strip()}
    return {s for s in routed if s.startswith('zgr-')}, {s for s in routed & direct if not s.startswith('zgr-')}


def _env_enablement():
    if not check_requirements():
        return None
    groups, direct = _policy()
    return {'group_policy': 'allowlist', 'dm_policy': 'allowlist',
            'allowed_chats': sorted(groups | direct), 'group_chat_ids': sorted(groups),
            'direct_chat_ids': sorted(direct),
            'groups': {chat: {'allow_from': ['*']} for chat in sorted(groups)}}


def _id(value):
    # Python ints preserve provider JSON integers; floats/bools never identify a chat.
    return str(value) if type(value) in (str, int) and str(value) else ''


def _dict(value):
    return value if isinstance(value, dict) else {}


def _allowed(chat_id, kind=None, policy=None):
    groups, direct = (policy or _policy)()
    if kind == 'GROUP':
        return chat_id in groups
    if kind in {'PRIVATE', 'DM', 'DIRECT'}:
        return chat_id in direct
    return kind is None and chat_id in groups | direct


def _chunks(content):
    """Plain text, conservatively bounded in UTF-16 units too."""
    if not isinstance(content, str) or not content.strip():
        return []
    chunks, current, size = [], [], 0
    for char in content:
        width = 2 if ord(char) > 0xffff else 1
        if size + width > MAX_MESSAGE_LENGTH:
            chunks.append(''.join(current))
            current, size = [], 0
        current.append(char)
        size += width
    if current:
        chunks.append(''.join(current))
    return chunks


async def _send_request(token, chat_id, method, fields, *, receipt=True, policy=None):
    chat_id = _id(chat_id)
    if not _allowed(chat_id, policy=policy):
        return {'success': False, 'error': 'Zalo Bot destination is not authorized'}
    if os.getenv('ZALO_BOT_ENABLED', '').strip().lower() != 'true' or not token:
        return {'success': False, 'error': 'Zalo Bot is disabled or missing credentials'}
    try:
        response = await bot_api.call(token, method, {'chat_id': chat_id, **fields},
                                      timeout=10 if method == 'sendChatAction' else 30)
        message_id = _id(_dict(response.get('result')).get('message_id'))
        if response.get('ok') is not True or (receipt and not message_id):
            return {'success': False, 'error': 'Zalo Bot delivery unconfirmed; do not automatically retry'}
        return {'success': True, 'message_id': message_id or None}
    except Exception:
        return {'success': False, 'error': 'Zalo Bot send failed; delivery may be ambiguous, do not automatically retry'}


def _blocked_media_text(content):
    return isinstance(content, str) and bool(re.search(r'(?im)^\s*media\s*:|file://', content))


async def _send_text(token, chat_id, content, *, policy=None):
    if _blocked_media_text(content):
        return {'success': False, 'error': 'Zalo Bot local media delivery is unsupported'}
    if isinstance(content, str) and content.strip() in {'NO_REPLY', 'SILENT', 'SKIP'}:
        return {'success': True}
    chunks = _chunks(content)
    if not chunks:
        return {'success': False, 'error': 'Zalo Bot text must not be empty'}
    result = None
    for chunk in chunks:
        result = await _send_request(token, chat_id, 'sendMessage', {'text': chunk}, policy=policy)
        if not result['success']:
            return result
    return result


async def _send_photo(token, chat_id, photo, caption=None, *, policy=None):
    if _blocked_media_text(caption):
        return {'success': False, 'error': 'Zalo Bot local media delivery is unsupported'}
    if not _https_url(photo):
        return {'success': False, 'error': 'Zalo Bot photos require an HTTPS URL; local uploads are unsupported'}
    fields = {'photo': photo}
    if caption:
        if not isinstance(caption, str) or len(caption.encode('utf-16-le')) // 2 > 2000:
            return {'success': False, 'error': 'Zalo Bot photo caption exceeds the supported limit'}
        fields['caption'] = caption
    return await _send_request(token, chat_id, 'sendPhoto', fields, policy=policy)


class ZaloBotAdapter(BasePlatformAdapter):
    def __init__(self, config, **kwargs):
        super().__init__(config=config, platform=Platform('zalo'))
        self.token = _token()
        from hermes_constants import get_hermes_home
        # Re-read routes from the owning gateway home, not the routed profile.
        # Credential and DM-allowlist changes require adapter recreation.
        self._owner_config = Path(get_hermes_home()) / 'config.yaml'
        self._direct_allowlist = {s.strip() for s in os.getenv('ZALO_BOT_ALLOWED_DIRECT_CHATS', '').split(',') if s.strip()}
        self._group_chat_ids, self._direct_chat_ids = self._policy()
        self._group_policy = self._dm_policy = 'allowlist'
        self._groups = {chat: {'allow_from': ['*']} for chat in self._group_chat_ids}
        self._bot_user_id = None
        self._seen = OrderedDict()
        self._receive_lock = asyncio.Lock()
        self._lifecycle_lock = asyncio.Lock()
        self._lock_key = None
        self._poll_task = None
        self._can_join_groups = None
        self.poll_timeout = 30

    def _policy(self):
        return _policy(self._owner_config, self._direct_allowlist)

    def _enabled(self):
        return bool(self.token) and os.getenv('ZALO_BOT_ENABLED', '').strip().lower() == 'true'

    async def connect(self, *, is_reconnect=False):
        async with self._lifecycle_lock:
            if self._running and self._poll_task and not self._poll_task.done():
                return True
            if not self._enabled():
                self._set_fatal_error('config_missing', 'Zalo Bot is disabled or missing credentials', retryable=False)
                return False
            if self._lock_key:
                self._set_fatal_error('lock_unreleased', 'Zalo Bot lock requires cleanup', retryable=False)
                return False
            import hashlib
            key = hashlib.sha256(self.token.encode()).hexdigest()[:16]
            try:
                from gateway.status import acquire_scoped_lock
                acquired, _ = acquire_scoped_lock('zalo', key)
                if acquired is not True:
                    self._set_fatal_error('lock_conflict', 'Zalo Bot token already in use', retryable=False)
                    return False
                self._lock_key = key
            except Exception:
                self._set_fatal_error('lock_unavailable', 'Zalo Bot token lock unavailable', retryable=False)
                return False
            connected = False
            try:
                response = await bot_api.call(self.token, 'getMe', timeout=20)
                me = _dict(response.get('result'))
                self._bot_user_id = _id(me.get('id'))
                if not self._bot_user_id:
                    raise bot_api.BotAPIError('invalid_identity')
                self._can_join_groups = me.get('can_join_groups') is True
                # Never deleteWebhook here: changing another listener requires
                # a separate, explicit operator action.
                self._mark_connected()
                self._poll_task = asyncio.create_task(self._poll_loop())
                connected = True
                return True
            except bot_api.BotAPIError as exc:
                self._set_fatal_error('connect_failed', 'Zalo Bot identity request failed', retryable=exc.retryable)
                return False
            except Exception:
                self._set_fatal_error('connect_failed', 'Zalo Bot connection failed', retryable=False)
                return False
            finally:
                if not connected:
                    self._running = False
                    self._release_lock()

    def _release_lock(self):
        if self._lock_key:
            try:
                try:
                    from gateway.status_scoped_locks import release_scoped_lock   # Hermes 1.x
                except ImportError:
                    from gateway.status import release_scoped_lock
                release_scoped_lock('zalo', self._lock_key)
            except Exception:
                self._set_fatal_error('lock_release_failed', 'Zalo Bot lock cleanup failed', retryable=False)
                return
            self._lock_key = None

    async def disconnect(self):
        async with self._lifecycle_lock:
            self._running = False
            task, self._poll_task = self._poll_task, None
            try:
                if task and task is not asyncio.current_task():
                    task.cancel()
                    try:
                        await task
                    except (asyncio.CancelledError, Exception):
                        pass
            finally:
                self._mark_disconnected()
                self._release_lock()

    async def _poll_loop(self):
        """Single poller, no Telegram cursor; keep failed local handoffs pending.

        The provider documents no replay/ack guarantee. This memory-only pending
        slot and bounded dedupe protect a running process, not crash recovery or
        completion of Hermes's subsequently scheduled agent task.
        """
        backoff, pending = 2.0, None
        try:
            while self._running:
                if not self._enabled():
                    self._set_fatal_error('disabled', 'Zalo Bot was disabled', retryable=False)
                    break
                if pending is None:
                    try:
                        pending = await bot_api.call(
                            self.token, 'getUpdates', {'timeout': str(self.poll_timeout)},
                            timeout=self.poll_timeout + 15,
                        )
                    except bot_api.BotAPIError as exc:
                        if not exc.retryable:
                            self._set_fatal_error('poll_rejected', 'Zalo Bot polling rejected; check credentials and webhook configuration', retryable=False)
                            break
                        await asyncio.sleep(backoff)
                        backoff = min(backoff * 2, 60.0)
                        continue
                    except Exception:
                        await asyncio.sleep(backoff)
                        backoff = min(backoff * 2, 60.0)
                        continue
                try:
                    await self._process_update(pending)
                except Exception:
                    # Do not log exception strings or raw event data.
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, 60.0)
                    continue
                pending = None
                backoff = 2.0
                # Also bound request rate if idle responses arrive immediately.
                await asyncio.sleep(0.1)
        finally:
            self._running = False
            self._release_lock()

    async def _process_update(self, update):
        """Normalize both envelopes; dedupe only after successful host handoff.

        Optional quotes are best-effort compatibility data, not a documented
        provider guarantee. A group event from this authenticated transport is
        already provider-directed; do not invent mention heuristics.
        """
        event = _dict(update)
        for _ in range(3):
            if 'ok' in event and event['ok'] is not True:
                return
            if 'message' in event:
                break
            event = _dict(event.get('result'))
        msg = _dict(event.get('message'))
        chat, sender = _dict(msg.get('chat')), _dict(msg.get('from'))
        chat_id, user_id = _id(chat.get('id')), _id(sender.get('id'))
        kind = chat.get('chat_type')
        if (not self._enabled() or not user_id or not isinstance(kind, str)
                or not _allowed(chat_id, kind, self._policy) or user_id == self._bot_user_id
                or sender.get('is_bot') is True):
            return
        message_id = _id(msg.get('message_id'))
        if not message_id:
            return
        key = (chat_id, message_id)
        async with self._receive_lock:
            if key in self._seen:
                return
            media_urls, media_types = [], []
            for field, media_type in [('photo', 'image'), ('voice_url', 'audio')]:
                if _https_url(msg.get(field)):
                    media_urls.append(msg[field])
                    media_types.append(media_type)
            text = _text(msg.get('text')) or _text(msg.get('caption'))
            if not text and not media_urls:
                return
            quote = _dict(msg.get('quote')) or _dict(msg.get('reply_to_message'))
            author = _dict(quote.get('from'))
            quote_id = _id(quote.get('message_id') or quote.get('globalMsgId')
                           or quote.get('global_msg_id'))
            author_id = _id(quote.get('ownerId') or quote.get('owner_id') or author.get('id'))
            source = self.build_source(
                chat_id=chat_id, chat_type='group' if kind == 'GROUP' else 'dm',
                user_id=user_id, user_name=_text(sender.get('display_name')) or user_id,
                chat_name=chat_id,
            )
            normalized = MessageEvent(
                text=text or ('[image]' if 'image' in media_types else '[audio]'),
                message_type=(MessageType.PHOTO if 'image' in media_types else
                              MessageType.VOICE if 'audio' in media_types else MessageType.TEXT),
                source=source, raw_message=event, message_id=message_id,
                media_urls=media_urls, media_types=media_types,
                reply_to_message_id=quote_id or None,
                reply_to_text=_text(quote.get('msg')) or _text(quote.get('text')) or None,
                reply_to_author_name=_text(quote.get('owner_name')) or _text(author.get('display_name')) or None,
                reply_to_is_own_message=bool(author_id and author_id == self._bot_user_id),
            )
            await self.handle_message(normalized)
            self._seen[key] = None
            if len(self._seen) > 2048:
                self._seen.popitem(last=False)

    async def send(self, chat_id, content, reply_to=None, metadata=None):
        # No undocumented native reply parameter is sent.
        return SendResult(**await _send_text(self.token, chat_id, content, policy=self._policy))

    async def send_text(self, chat_id, content, reply_to=None, metadata=None):
        return await self.send(chat_id, content, reply_to, metadata)

    async def send_image(self, chat_id, image_url, caption=None, reply_to=None, metadata=None):
        return SendResult(**await _send_photo(self.token, chat_id, image_url, caption, policy=self._policy))

    async def send_typing(self, chat_id, metadata=None):
        await _send_request(self.token, chat_id, 'sendChatAction', {'action': 'typing'}, receipt=False, policy=self._policy)

    async def get_chat_info(self, chat_id):
        chat_id = _id(chat_id)
        if not _allowed(chat_id, policy=self._policy):
            return {'name': 'Unauthorized chat', 'type': 'unknown'}
        groups, _ = self._policy()
        return {'name': chat_id, 'type': 'group' if chat_id in groups else 'dm'}

    async def _unsupported_media(self, chat_id, *args, **kwargs):
        return SendResult(success=False, error='Zalo Bot does not support this media upload; use text or an HTTPS photo URL')

    send_document = _unsupported_media
    send_image_file = _unsupported_media
    send_voice = _unsupported_media
    send_video = _unsupported_media
    send_animation = _unsupported_media

    @property
    def enforces_own_access_policy(self):
        return True

    @property
    def authorization_is_upstream(self):
        """Như ChatAdapter (core/adapter.py): Hermes >= 1.0 chỉ nhận cờ này ở lần kiểm quyền lúc ghi bản ghi bền."""
        return self._group_policy == self._dm_policy == 'allowlist'


async def _standalone_send(pconfig, chat_id, message, *, thread_id=None, media_files=None, force_document=False):
    token = _token()
    if not check_requirements() or not _allowed(_id(chat_id)):
        return {'success': False, 'error': 'Zalo Bot is disabled, missing credentials or destination is unauthorized'}
    if force_document or _blocked_media_text(message):
        return {'success': False, 'error': 'Zalo Bot document/local media delivery is unsupported'}
    photos = []
    for descriptor in media_files or []:
        value = descriptor[0] if isinstance(descriptor, (list, tuple)) and descriptor else descriptor
        media_type = descriptor[1] if isinstance(descriptor, (list, tuple)) and len(descriptor) > 1 else None
        if not _https_url(value) or (media_type and media_type not in {'image', 'photo', 'image/jpeg', 'image/png', 'image/webp'}):
            return {'success': False, 'error': 'Zalo Bot supports HTTPS photo URLs only; local uploads are unsupported'}
        photos.append(value)
    if not photos:
        return await _send_text(token, chat_id, message)
    if message and (not isinstance(message, str) or len(message.encode('utf-16-le')) // 2 > 2000):
        return {'success': False, 'error': 'Zalo Bot photo caption exceeds the supported limit'}
    result = None
    for index, photo in enumerate(photos):
        result = await _send_photo(token, chat_id, photo, message if index == 0 else None)
        if not result['success']:
            return result
    return result


def register(ctx):
    ctx.register_platform(
        name='zalo', label='Zalo Bot', adapter_factory=lambda cfg: ZaloBotAdapter(cfg),
        check_fn=check_requirements, validate_config=validate_config, is_connected=is_connected,
        required_env=['ZALO_BOT_TOKEN'], install_hint='Requires aiohttp (included with Hermes)',
        env_enablement_fn=_env_enablement, cron_deliver_env_var='ZALO_HOME_CHANNEL',
        standalone_sender_fn=_standalone_send, allowed_users_env='ZALO_ALLOWED_USERS',
        allow_all_env='ZALO_ALLOW_ALL_USERS', max_message_length=MAX_MESSAGE_LENGTH,
        emoji='💬', pii_safe=False, allow_update_command=False,
        platform_hint='Zalo Bot API: plain text, HTTPS photo URLs and typing. Groups receive mention/reply events, not ambient capture. Local document/media uploads are unsupported; never emit filesystem paths or fall back to personal delivery.',
    )
