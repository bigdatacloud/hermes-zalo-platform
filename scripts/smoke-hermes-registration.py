"""Offline real-Hermes smoke: registration, factories, namespace isolation.

Run with a Hermes interpreter. Uses a temporary home, never connects or reads
production credentials. Unit tests use mocks; this checks the actual SDK.
"""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix='hermes-zalo-smoke-') as home:
        os.environ['HERMES_HOME'] = home
        os.environ['ZALO_BOT_ENABLED'] = 'true'
        os.environ.pop('ZALO_BOT_TOKEN', None)
        from hermes_cli.plugins import PluginContext, PluginManager, PluginManifest
        from gateway.config import Platform, PlatformConfig
        from gateway.platform_registry import platform_registry
        from gateway.session import SessionSource, build_session_key
        name = 'zalo_all_in_one_smoke'
        spec = importlib.util.spec_from_file_location(name, ROOT / '__init__.py', submodule_search_locations=[str(ROOT)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        ctx = PluginContext(PluginManifest(name='zalo-user-platform', kind='platform', path=str(ROOT)), PluginManager())
        module.register(ctx)
        entries = [platform_registry.get(key) for key in ('zalo-user', 'zalo')]
        assert all(entries), 'Both actual PlatformEntry registrations must exist'
        adapters = [entry.adapter_factory(PlatformConfig()) for entry in entries]
        assert adapters[0].platform == Platform('zalo-user')
        assert adapters[1].platform == Platform('zalo')
        assert adapters[0].platform != adapters[1].platform
        assert adapters[1].enforces_own_access_policy is True
        for kind in ('dm', 'group'):
            keys = [build_session_key(SessionSource(platform=adapter.platform,
                        chat_id='same-chat', chat_type=kind, user_id='same-user'),
                        profile='same-profile') for adapter in adapters]
            assert keys[0] != keys[1], 'Personal and Bot must never share a session key'
        print('Real Hermes registration/factories/platform isolation passed (offline, no credentials)')


if __name__ == '__main__':
    main()
