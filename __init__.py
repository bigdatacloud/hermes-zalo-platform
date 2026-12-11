"""One package, several chat channels — each a separate Hermes platform: personal Zalo (zalo-user), the internal work chat app
(workchat, opt-in) and the official Zalo Bot (zalo, opt-in).

Mỗi kênh đăng ký ĐỘC LẬP, trong khối bắt lỗi riêng; không mã kênh nào được nạp ở đầu mô-đun này. Mã một kênh nạp lỗi / bị gỡ / bị cấm chỉ
làm mất kênh đó, kênh khác vẫn đăng ký và chạy. Gateway lẫn ``hermes send`` của lịch gửi đều nạp gói này.
"""
import importlib
import logging
import os

logger = logging.getLogger(__name__)

# (khoá nền tảng, mô-đun adapter, gói hỏi "kênh có bật không" trước khi nạp adapter — None = luôn đăng ký, check_fn của kênh tự quyết)
_CHANNELS = (
    ("zalo-user", ".transports.zalo.adapter", None),
    ("workchat", ".transports.workchat.adapter", ".transports.workchat"),
)


def _register_channel(ctx, platform: str, module: str, gate=None) -> None:
    others = ", ".join(p for p, _m, _g in _CHANNELS if p != platform)
    try:
        if gate is not None and not gate():
            return
        importlib.import_module(module, __name__).register(ctx)
    except Exception as exc:  # noqa: BLE001 — một kênh hỏng không được kéo kênh khác theo
        logger.error("%s: không nạp được (%s: %s) — %s vẫn chạy", platform, type(exc).__name__, exc, others)


def _package_gate(package: str):
    """Hàm bật kênh của gói kênh (``enabled()``, nhẹ — chưa nạp adapter)."""
    return lambda: importlib.import_module(package, __name__).enabled()


def register(ctx):
    for platform, module, gate_package in _CHANNELS:
        _register_channel(ctx, platform, module, _package_gate(gate_package) if gate_package else None)
    # Explicit opt-in avoids taking over the pre-existing standalone Bot plugin.
    # Disable that plugin before enabling this transport; never run two pollers.
    if os.getenv('ZALO_BOT_ENABLED', '').strip().lower() == 'true':
        _register_channel(ctx, "zalo", ".bot_adapter")


__all__ = ["register"]
