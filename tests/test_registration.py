"""Credential-free entrypoint tests: no SDK or network required.

__init__.register: mỗi kênh đăng ký ĐỘC LẬP, trong khối bắt lỗi riêng: mã một kênh nạp lỗi chỉ làm MẤT kênh đó, có một dòng ERROR nêu kênh còn chạy.
Mô-đun adapter của từng kênh ở đây là bản giả; hàm bật kênh workchat là THẬT (gói transports/workchat). Bản chạy mã thật của cả hai kênh
(bẫy import, cây plugin không có mã Zalo): tests/test_channel_adapters.py.
"""
import importlib.util
import json
import logging
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin
import _modules  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CHANNEL_ENV = ('WORKCHAT_URL', 'WORKCHAT_TOKEN', 'CHAT_NOIBO_URL', 'CHAT_NOIBO_BOT_TOKEN')


class RegistrationTests(unittest.TestCase):
    def test_version_consistency(self):
        package = json.loads((ROOT / 'package.json').read_text())
        lock = json.loads((ROOT / 'package-lock.json').read_text())
        manifest_version = next(line.split(':', 1)[1].strip() for line in
                                (ROOT / 'plugin.yaml').read_text().splitlines()
                                if line.startswith('version:'))
        self.assertEqual(package['version'], manifest_version)
        self.assertEqual(package['version'], lock['version'])
        self.assertEqual(package['version'], lock['packages']['']['version'])

    def load_and_register(self, enabled='', workchat_env=None, broken=()):
        """workchat_env: biến môi trường của kênh workchat (None = không có khoá → kênh tắt). broken: kênh mà IMPORT mô-đun adapter ném lỗi
        ('zalo-user', 'workchat', 'zalo'), hoặc 'workchat-register' = nạp được nhưng register() ném lỗi. Trả (nền tảng đã đăng ký, dòng ERROR)."""
        registered = []
        name = 'unified_zalo_test'
        modules = {}
        for suffix, platform in [('transports.zalo.adapter', 'zalo-user'), ('bot_adapter', 'zalo'),
                                 ('transports.workchat.adapter', 'workchat')]:
            module_name = f'{name}.{suffix}'
            if platform in broken:
                modules[module_name] = None   # import ném ModuleNotFoundError — như mã kênh bị gỡ / hỏng
                continue
            module = types.ModuleType(module_name)
            module.register = lambda ctx, platform=platform: ctx.append(platform)
            if platform == 'workchat' and 'workchat-register' in broken:
                def boom(ctx):
                    raise ImportError('aiohttp')
                module.register = boom
            modules[module_name] = module
        spec = _modules.spec('package', name, package=True)
        entry = importlib.util.module_from_spec(spec)
        modules[name] = entry
        env = {'ZALO_BOT_ENABLED': enabled, **{k: '' for k in CHANNEL_ENV}, **(workchat_env or {})}
        errors = []

        class Grab(logging.Handler):
            def emit(self, record):
                if record.levelno >= logging.ERROR:
                    errors.append(record.getMessage())

        handler = Grab()
        logging.getLogger(name).addHandler(handler)
        try:
            with patch.dict(sys.modules, modules), patch.dict(os.environ, env):
                spec.loader.exec_module(entry)
                entry.register(registered)
        finally:
            logging.getLogger(name).removeHandler(handler)
        return registered, errors

    NEW_ENV = {'WORKCHAT_URL': 'https://chat.test', 'WORKCHAT_TOKEN': 'bot_x'}
    LEGACY_ENV = {'CHAT_NOIBO_URL': 'https://chat.test', 'CHAT_NOIBO_BOT_TOKEN': 'bot_x'}

    def test_register_workchat_name(self):
        self.assertEqual(self.load_and_register(workchat_env=self.NEW_ENV), (['zalo-user', 'workchat'], []))

    def test_legacy_env_enables_workchat(self):
        # .env còn tên cũ vẫn bật workchat
        self.assertEqual(self.load_and_register(workchat_env=self.LEGACY_ENV)[0], ['zalo-user', 'workchat'])

    def test_workchat_needs_url_and_token(self):
        for env in ({'WORKCHAT_URL': 'https://chat.test'}, {'WORKCHAT_TOKEN': 'bot_x'},
                    {'WORKCHAT_URL': 'https://chat.test', 'CHAT_NOIBO_BOT_TOKEN': ' '}):
            self.assertEqual(self.load_and_register(workchat_env=env)[0], ['zalo-user'], env)
        # tên mới + tên cũ trộn: mỗi biến tự rơi về tên cũ (như bộ vận chuyển đọc)
        self.assertEqual(self.load_and_register(workchat_env={'WORKCHAT_URL': 'https://chat.test', 'CHAT_NOIBO_BOT_TOKEN': 'bot_x'})[0],
                         ['zalo-user', 'workchat'])

    def test_workchat_load_failure_keeps_zalo(self):
        # mã workchat nạp lỗi (import hoặc register) không làm hỏng Zalo (gateway lẫn hermes send của lịch gửi).
        for broken in (('workchat',), ('workchat-register',)):
            registered, errors = self.load_and_register(workchat_env=self.NEW_ENV, broken=broken)
            self.assertEqual(registered, ['zalo-user'], broken)
            self.assertEqual(len(errors), 1, errors)
            self.assertTrue(errors[0].startswith('workchat: không nạp được') and errors[0].endswith('— zalo-user vẫn chạy'), errors)

    def test_zalo_load_failure_keeps_workchat(self):
        # import transports.zalo.adapter ném lỗi → workchat vẫn đăng ký, một dòng ERROR nêu kênh còn chạy.
        registered, errors = self.load_and_register(workchat_env=self.NEW_ENV, broken=('zalo-user',))
        self.assertEqual(registered, ['workchat'])
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(errors[0].startswith('zalo-user: không nạp được') and errors[0].endswith('— workchat vẫn chạy'), errors)

    def test_bot_load_failure_keeps_other_channels(self):
        registered, errors = self.load_and_register('true', workchat_env=self.NEW_ENV, broken=('zalo',))
        self.assertEqual(registered, ['zalo-user', 'workchat'])
        self.assertEqual(len(errors), 1, errors)

    def test_personal_unchanged_by_default(self):
        self.assertEqual(self.load_and_register(''), (['zalo-user'], []))

    def test_both_have_distinct_stable_platform_ids(self):
        self.assertEqual(self.load_and_register('true')[0], ['zalo-user', 'zalo'])

    def test_ambiguous_enable_value_stays_off(self):
        self.assertEqual(self.load_and_register('yes')[0], ['zalo-user'])

    def test_manifest_declares_workchat_env(self):
        """plugin.yaml khai các biến WORKCHAT_* (form cấu hình của Hermes) — và khai MỌI tên khoá trợ lý là mật (password: true): Hermes
        gỡ biến mật khai trong manifest khỏi môi trường tiến trình con (terminal, MCP). Tên cũ CHAT_NOIBO_BOT_TOKEN còn trên .env tới Task 11
        → phải khai, nếu không khoá lọt sang tiến trình con khi register() đã chuyển required_env sang tên mới."""
        try:
            import yaml
        except ImportError:
            self.skipTest('PyYAML không có')
        manifest = yaml.safe_load((ROOT / 'plugin.yaml').read_text(encoding='utf-8'))
        entries = {e['name']: e for e in manifest.get('optional_env') or [] if isinstance(e, dict)}
        for name in ('WORKCHAT_URL', 'WORKCHAT_TOKEN', 'WORKCHAT_HOME_CHANNEL', 'WORKCHAT_ALLOWED_USERS', 'WORKCHAT_ALLOW_ALL_USERS',
                     'WORKCHAT_ALLOWED_DIRECT_CHATS', 'WORKCHAT_PRIVILEGED_DIRECT_CHATS', 'WORKCHAT_STATE_DIR', 'WORKCHAT_IDENTITY_MAP'):
            self.assertIn(name, entries)
        for secret in ('WORKCHAT_TOKEN', 'CHAT_NOIBO_BOT_TOKEN'):
            self.assertIs(entries[secret].get('password'), True, secret)


if __name__ == '__main__':
    unittest.main()
