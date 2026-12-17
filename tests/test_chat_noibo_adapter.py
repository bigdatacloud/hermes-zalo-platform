"""Nền tảng workchat (khoá nền tảng ``workchat`` thay ``chat-noibo`` ; tên lớp cũ ChatNoiboAdapter = WorkchatAdapter,
transports/workchat/adapter.py): đúng tên nền tảng, đúng bộ vận chuyển, KHÔNG có việc của bản Zalo (hộp thư gửi, giám sát nhóm — lớp không
còn các hàm đó, không chỉ tắt; dọn sổ chat lõi giữ khoá), route / chat riêng đọc theo platform workchat; route ``platform: chat-noibo`` còn
sót trong config.yaml bị BỎ kèm một dòng ERROR; register() đưa Hermes đúng TÊN biến đang đặt (Hermes tự đọc biến theo tên).
Chạy: python tests/test_chat_noibo_adapter.py"""
import _co_lap_so_chat  # noqa: F401
import asyncio
import logging
import os
import sys
import tempfile
import types
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="chat-noibo-adapter-"))
AUTHZ_ENV = ("ZALO_USER_ALLOWED_USERS", "ZALO_USER_ALLOW_ALL_USERS", "ZALO_USER_HOME_CHANNEL")   # container có thể đã đặt — gỡ cho sạch
# Môi trường SẠCH về cấu hình kênh trước khi đặt (container thật có thể đã đặt WORKCHAT_* / CHAT_NOIBO_*: tên mới thắng tên cũ nên sẽ ghi đè
# giá trị giả của test → nối máy chủ / thư mục trạng thái thật).
for _k in [k for k in os.environ if k.startswith(("WORKCHAT_", "CHAT_NOIBO_")) or k in AUTHZ_ENV]:
    del os.environ[_k]
os.environ["HERMES_HOME"] = str(TMP / "hermes-home")   # chạy trong container production: không bao giờ chạm /opt/data
os.environ["WORKCHAT_STATE_DIR"] = str(TMP / "state")
os.environ["ZALO_USER_TURN_POLICY_PATH"] = str(TMP / "turn-policy.json")
os.environ["ZALO_GIAM_SAT_FILE"] = str(TMP / "khong-co" / "giam-sat.json")
os.environ["ZALO_USER_CHAT_TOOLSETS_FILE"] = str(TMP / "khong-co" / "chat-toolsets.json")
os.environ["WORKCHAT_URL"] = "https://chat.test"
os.environ["WORKCHAT_TOKEN"] = "bot_test"
os.environ["WORKCHAT_ALLOWED_DIRECT_CHATS"] = "9000000000000000001"


@dataclass
class DummySendResult:
    success: bool
    message_id: str | None = None
    error: str | None = None


class DummyBase:
    def __init__(self, config=None, platform=None):
        self.config = config
        self.platform = platform


class DummyPlatform(str):
    pass


secret_scope = types.ModuleType("agent.secret_scope")
secret_scope.UnscopedSecretError = RuntimeError
secret_scope.get_secret = lambda name, default=None: default
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules["agent.secret_scope"] = secret_scope
base = types.ModuleType("gateway.platforms.base")
base.BasePlatformAdapter = DummyBase
base.SendResult = DummySendResult
base.MessageEvent = type("MessageEvent", (), {"__init__": lambda self, **kw: self.__dict__.update(kw)})
base.MessageType = types.SimpleNamespace(TEXT="text")
sys.modules.setdefault("gateway", types.ModuleType("gateway"))
sys.modules.setdefault("gateway.platforms", types.ModuleType("gateway.platforms"))
sys.modules["gateway.platforms.base"] = base
cfgmod = types.ModuleType("gateway.config")
cfgmod.Platform = DummyPlatform
sys.modules["gateway.config"] = cfgmod

import chat_noibo  # noqa: E402
import chat_noibo_adapter as can  # noqa: E402 — shim đường cũ: tên cũ phải còn
import transports.workchat.adapter as wa  # noqa: E402 — mô-đun thật (vá PLUGIN_DIR ở đây: mã đọc tên của mô-đun nó)

GROUP = "1234567890123456789"
DM = "9000000000000000001"


class _Logs(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def at(self, level):
        return [r.getMessage() for r in self.records if r.levelno == level]


def _grab() -> _Logs:
    h = _Logs()
    logging.getLogger().addHandler(h)
    return h


def _register_kwargs() -> dict:
    seen = []
    can.register(types.SimpleNamespace(register_platform=lambda **kw: seen.append(kw)))
    assert len(seen) == 1, seen
    return seen[0]


def _reset_warnings() -> None:
    from core import settings
    settings.reset_warnings()
    wa._inherited_warned.clear()


def test_routes_and_adapter(home: Path) -> None:
    # Route: chỉ các dòng platform workchat; chat riêng phải có cả route lẫn danh sách chat riêng.
    (home / "config.yaml").write_text(
        "gateway:\n  profile_routes:\n"
        f"  - {{platform: workchat, chat_id: '{GROUP}', profile: tro-ly-bon}}\n"
        f"  - {{platform: workchat, chat_id: '{DM}', profile: tro-ly-chinh}}\n"
        "  - {platform: zalo-user, chat_id: '5555555555555555555', profile: tro-ly-hai}\n"
        "  - {platform: workchat, chat_id: '9000000000000000777', profile: tro-ly-chinh}\n", encoding="utf-8")
    os.environ["WORKCHAT_ALLOWED_DIRECT_CHATS"] = DM
    en = can._env_enablement()
    assert en["direct_chat_ids"] == [DM], en
    assert set(en["group_chat_ids"]) == {GROUP, "9000000000000000777"} and "5555555555555555555" not in en["allowed_chats"], en
    print("ok route theo platform workchat")

    cfg = types.SimpleNamespace(extra=en)
    a = can.ChatNoiboAdapter(cfg)
    assert a.platform == "workchat" == wa.PLATFORM, a.platform
    assert isinstance(a._sidecar, chat_noibo.ChatNoiboTransport)
    assert a._direct_chat_ids == {DM} and GROUP in a._group_chat_ids and DM in a._allowed_chats
    print("ok lớp con: nền tảng, bộ vận chuyển, danh sách chat")

    # Không có việc của bản Zalo: lớp KHÔNG có hàm hộp thư / giám sát nhóm (không còn kiểu ghi đè rỗng để tắt).
    zalo_only = [n for n in dir(a) if n.startswith(("_outbox", "_giam_sat", "_group_monitor"))]
    assert not zalo_only, zalo_only
    # móc của lõi giữ mặc định: tin nhóm không route không bị giữ lại, không chặn gửi, vòng định kỳ không có việc riêng của kênh
    assert a._on_inbound_message({"chat_type": "group", "chat_id": "1"}) is False and a._outbound_block_reason(GROUP, "gửi") is None
    asyncio.run(a._on_maintenance_tick())
    # dọn sổ chat dùng chung: không còn ghi đè ở lớp con — lõi giữ khoá _CHAT_LOG_PURGE_OWNER (một adapter dọn mỗi tiến trình)
    assert "_maybe_purge_chat_log" not in vars(can.ChatNoiboAdapter)
    print("ok không nhận vé hộp thư Zalo, không giám sát nhóm Zalo, không dọn sổ lần hai")


def test_obsolete_route_logged(home: Path) -> None:
    """route ``platform: chat-noibo`` còn trong config.yaml sau khi đổi khoá → workchat KHÔNG nhận route đó (chat riêng / nhóm
    đó không được mở) và ghi một dòng ERROR nêu đúng việc phải làm — không im lặng bỏ tin. Một dòng mỗi tiến trình (Hermes gọi lại nhiều lần)."""
    (home / "config.yaml").write_text(
        "gateway:\n  profile_routes:\n"
        f"  - {{name: tro-ly-chinh-chat-noibo-{DM}, platform: chat-noibo, chat_id: '{DM}', profile: tro-ly-chinh}}\n"
        f"  - {{platform: workchat, chat_id: '{GROUP}', profile: tro-ly-bon}}\n", encoding="utf-8")
    os.environ["WORKCHAT_ALLOWED_DIRECT_CHATS"] = DM
    wa._obsolete_route_logged = False
    logs = _grab()
    try:
        en = can._env_enablement()
        can._env_enablement()
    finally:
        logging.getLogger().removeHandler(logs)
    assert en["allowed_chats"] == [GROUP] and en["direct_chat_ids"] == [] and DM not in en["group_chat_ids"], en
    errors = logs.at(logging.ERROR)
    assert len(errors) == 1 and "route platform 'chat-noibo' is obsolete — rename to 'workchat'" in errors[0], errors
    a = wa.WorkchatAdapter(types.SimpleNamespace(extra=en))
    assert DM not in a._allowed_chats and DM not in a._group_chat_ids, "chat riêng của route cũ không được mở"
    print("ok route chat-noibo cũ: bỏ + một dòng ERROR")


def test_register_kwargs() -> None:
    """register(): khoá nền tảng ``workchat``, nhãn ``Workchat``. Hermes tự đọc biến theo TÊN ta đưa lúc đăng ký (cổng quyền và kênh nhà của
    lịch gửi đọc phạm vi bí mật của profile dựng từ .env — chép giá trị sang os.environ không tới), nên register() đưa ĐÚNG tên đang đặt: tên
    mới, không có thì tên cũ (kèm WARNING), không có gì thì tên mới. Cổng quyền đóng an toàn (_authz_env_names): không bao giờ ghép danh sách
    của kênh với công tắc 'cho mọi người' của Zalo, và một giá trị đặt rõ ở kênh không làm rơi danh sách người dùng đang áp — không mở rộng
    ai được nói chuyện với trợ lý."""
    names = ("WORKCHAT_URL", "WORKCHAT_TOKEN", "CHAT_NOIBO_URL", "CHAT_NOIBO_BOT_TOKEN", "WORKCHAT_HOME_CHANNEL", "CHAT_NOIBO_HOME_CHANNEL",
             *[f"{p}_{n}" for p in ("WORKCHAT", "CHAT_NOIBO", "ZALO_USER") for n in ("ALLOWED_USERS", "ALLOW_ALL_USERS")],
             "ZALO_USER_HOME_CHANNEL")

    def case(**values):
        for n in names:
            os.environ.pop(n, None)
        os.environ.update(values)
        _reset_warnings()
        logs = _grab()
        try:
            kw = _register_kwargs()
            adapter = wa.WorkchatAdapter(types.SimpleNamespace(extra={}))
        finally:
            logging.getLogger().removeHandler(logs)
        return kw, adapter, logs.at(logging.WARNING)

    kw, a, warn = case(WORKCHAT_URL="https://chat.test", WORKCHAT_TOKEN="bot_test")
    assert (kw["name"], kw["label"]) == ("workchat", "Workchat"), kw
    assert kw["cron_deliver_env_var"] == "WORKCHAT_HOME_CHANNEL" and kw["required_env"] == ["WORKCHAT_URL", "WORKCHAT_TOKEN"], kw
    assert (kw["allowed_users_env"], kw["allow_all_env"]) == ("WORKCHAT_ALLOWED_USERS", "WORKCHAT_ALLOW_ALL_USERS"), kw
    assert kw["check_fn"]() is True and warn == [], warn
    print("ok register: tên mới")

    kw, a, warn = case(CHAT_NOIBO_URL="https://chat.test", CHAT_NOIBO_BOT_TOKEN="bot_test", CHAT_NOIBO_HOME_CHANNEL=DM)
    assert kw["required_env"] == ["CHAT_NOIBO_URL", "CHAT_NOIBO_BOT_TOKEN"] and kw["cron_deliver_env_var"] == "CHAT_NOIBO_HOME_CHANNEL", kw
    assert (kw["allowed_users_env"], kw["allow_all_env"]) == ("WORKCHAT_ALLOWED_USERS", "WORKCHAT_ALLOW_ALL_USERS"), kw
    assert kw["check_fn"]() is True
    assert "deprecated env CHAT_NOIBO_HOME_CHANNEL → WORKCHAT_HOME_CHANNEL" in warn, warn
    assert "deprecated env CHAT_NOIBO_BOT_TOKEN → WORKCHAT_TOKEN" in warn, warn
    print("ok register: chỉ tên cũ CHAT_NOIBO_* — Hermes đọc đúng tên cũ")

    kw, a, warn = case(WORKCHAT_URL="https://chat.test", WORKCHAT_TOKEN="bot_test", ZALO_USER_ALLOWED_USERS="u1", ZALO_USER_HOME_CHANNEL=GROUP)
    assert (kw["allowed_users_env"], kw["allow_all_env"]) == ("ZALO_USER_ALLOWED_USERS", "ZALO_USER_ALLOW_ALL_USERS"), kw
    assert a.allowed_users == {"u1"}, a.allowed_users
    assert kw["cron_deliver_env_var"] == "WORKCHAT_HOME_CHANNEL", "kênh nhà của Zalo KHÔNG thừa hưởng (bản cũ cũng không)"
    assert not a._platform_env("HOME_CHANNEL", ""), "cảnh báo cho quản trị không được gửi tới mã chat của Zalo qua kênh này"
    assert "inherited env ZALO_USER_ALLOWED_USERS (set WORKCHAT_ALLOWED_USERS to decouple)" in warn, warn
    print("ok register: chỉ có danh sách người dùng của Zalo → Hermes đọc đúng danh sách đang áp hôm nay (thừa hưởng, có báo)")

    kw, a, warn = case(WORKCHAT_URL="https://chat.test", WORKCHAT_TOKEN="bot_test", WORKCHAT_ALLOWED_USERS="w1", ZALO_USER_ALLOW_ALL_USERS="true")
    assert (kw["allowed_users_env"], kw["allow_all_env"]) == ("WORKCHAT_ALLOWED_USERS", "WORKCHAT_ALLOW_ALL_USERS"), kw
    assert a.allowed_users == {"w1"} and a._platform_env("ALLOW_ALL_USERS") is None, "không ghép công tắc 'cho mọi người' của Zalo"
    print("ok register: danh sách của kênh + công tắc mở của Zalo → không ghép (đóng an toàn)")

    kw, a, warn = case(WORKCHAT_URL="https://chat.test", WORKCHAT_TOKEN="bot_test", CHAT_NOIBO_ALLOW_ALL_USERS="false", ZALO_USER_ALLOWED_USERS="u1")
    assert (kw["allowed_users_env"], kw["allow_all_env"]) == ("ZALO_USER_ALLOWED_USERS", "CHAT_NOIBO_ALLOW_ALL_USERS"), kw
    assert a.allowed_users == {"u1"} and a._platform_env("ALLOW_ALL_USERS") == "false", a.allowed_users
    print("ok register: công tắc đóng đặt rõ ở tên cũ của kênh KHÔNG làm mất danh sách người dùng đang áp (không mở rộng)")

    kw, a, warn = case(WORKCHAT_URL="https://chat.test", WORKCHAT_TOKEN="bot_test", WORKCHAT_ALLOW_ALL_USERS="false", ZALO_USER_ALLOW_ALL_USERS="true")
    assert (kw["allowed_users_env"], kw["allow_all_env"]) == ("WORKCHAT_ALLOWED_USERS", "WORKCHAT_ALLOW_ALL_USERS"), kw
    print("ok register: 'không cho mọi người' đặt rõ ở kênh chặn thừa hưởng công tắc mở của Zalo")

    kw, a, warn = case(WORKCHAT_URL="https://chat.test", WORKCHAT_TOKEN="bot_new", CHAT_NOIBO_BOT_TOKEN="bot_old")
    assert kw["required_env"] == ["WORKCHAT_URL", "WORKCHAT_TOKEN", "CHAT_NOIBO_BOT_TOKEN"], kw["required_env"]
    assert warn.count("deprecated env CHAT_NOIBO_BOT_TOKEN ignored (WORKCHAT_TOKEN set)") == 1, warn   # khoá khác giá trị: tên cũ bị bỏ qua, có dấu vết
    assert not any("bot_new" in m or "bot_old" in m for m in warn), warn   # chỉ nêu tên khoá, không lộ giá trị
    print("ok register: có cả hai tên khoá → required_env nêu cả hai (Hermes gỡ cả hai khỏi tiến trình con)")
    for n in names:
        os.environ.pop(n, None)
    _reset_warnings()


def test_legacy_env_still_enables() -> None:
    # Tên cũ CHAT_NOIBO_* vẫn chạy khi không có tên mới (lúc triển khai .env còn tên cũ): bật + danh sách chat riêng + chat riêng đặc quyền.
    for k in ("WORKCHAT_URL", "WORKCHAT_TOKEN", "WORKCHAT_ALLOWED_DIRECT_CHATS"):
        os.environ.pop(k, None)
    assert can._env_enablement() is None and not can._enabled()
    os.environ.update(CHAT_NOIBO_URL="https://chat.test", CHAT_NOIBO_BOT_TOKEN="bot_test", CHAT_NOIBO_ALLOWED_DIRECT_CHATS=DM,
                      CHAT_NOIBO_PRIVILEGED_DIRECT_CHATS=DM)
    assert can._enabled() and can._env_enablement()["direct_chat_ids"] == [DM]
    assert can.ChatNoiboAdapter(types.SimpleNamespace(extra={}))._privileged_direct_chat_ids == {DM}
    print("ok tên cũ CHAT_NOIBO_* vẫn bật workchat")

    # Tắt khi thiếu khoá.
    os.environ.pop("CHAT_NOIBO_BOT_TOKEN")
    assert can._env_enablement() is None and not can._enabled()


def main():
    home = TMP / "home"
    (home / "plugins" / "zalo-user").mkdir(parents=True)
    wa.PLUGIN_DIR = home / "plugins" / "zalo-user"
    test_routes_and_adapter(home)
    test_obsolete_route_logged(home)
    (home / "config.yaml").write_text(f"gateway:\n  profile_routes:\n  - {{platform: workchat, chat_id: '{DM}', profile: tro-ly-chinh}}\n",
                                      encoding="utf-8")
    test_register_kwargs()
    test_legacy_env_still_enables()
    print("KẾT QUẢ: test_chat_noibo_adapter PASS")


if __name__ == "__main__":
    main()
