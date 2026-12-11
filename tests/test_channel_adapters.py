"""Lớp con của từng kênh: tính năng riêng nằm ở lớp con, không còn kiểu "lớp con tắt bớt".

- ``ZaloAdapter`` (transports/zalo/adapter.py) mang giám sát nhóm (``_group_monitor_*``), hộp thư gửi (``_outbox_*``), cảnh báo sidecar, đo tin cũ;
- ``WorkchatAdapter`` (transports/workchat/adapter.py) chỉ là ``ChatAdapter`` + bộ vận chuyển workchat: không có hàm Zalo nào, không ghi
  đè móc ``_on_*`` nào để tắt tính năng;
- tên cũ ``adapter.ZaloUserAdapter`` / ``chat_noibo_adapter.ChatNoiboAdapter`` vẫn trỏ đúng lớp mới;
- một kênh hỏng không kéo kênh kia chết: nạp
  ``transports.workchat.adapter`` trong tiến trình con có bẫy import chặn MỌI mã Zalo → vẫn nạp được, dựng được adapter và một tin DM giả
  đi hết connect() → vòng sự kiện → worker → handle_message. Chạy cả nạp phẳng lẫn nạp như gói (cách Hermes nạp plugin).

Chạy: ``python tests/test_channel_adapters.py`` (in PASS / FAIL; mã thoát khác 0 khi có FAIL).
"""
import _co_lap_so_chat  # noqa: F401 — sổ chat vào thư mục tạm; trước khi nạp mã plugin
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="channel-adapters-"))
for _k in [k for k in os.environ if k.startswith(("WORKCHAT_", "CHAT_NOIBO_"))]:
    del os.environ[_k]
os.environ["WORKCHAT_STATE_DIR"] = str(TMP / "state")
os.environ["HERMES_HOME"] = str(TMP / "hermes-home")   # container production: không bao giờ chạm /opt/data
os.environ["CHAT_BRIDGE_TURN_POLICY_PATH"] = str(TMP / "turn-policy.json")
os.environ["ZALO_GIAM_SAT_FILE"] = str(TMP / "khong-co" / "giam-sat.json")
os.environ["CHAT_BRIDGE_CHAT_TOOLSETS_FILE"] = str(TMP / "khong-co" / "chat-toolsets.json")

dem = {"pass": 0, "fail": 0}


def ok(dk: bool, mo_ta: str) -> None:
    dem["pass" if dk else "fail"] += 1
    print(("PASS " if dk else "FAIL ") + mo_ta, flush=True)


# ---- Hermes giả (như các test adapter khác): chỉ những gì lớp nền cần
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

GROUP = "1234567890123456789"
OTHER_GROUP = "8000000000000000307"
DM = "9000000000000000001"


def _load():
    from core.adapter import ChatAdapter
    from transports.zalo.adapter import ZaloAdapter
    from transports.workchat.adapter import WorkchatAdapter
    return ChatAdapter, ZaloAdapter, WorkchatAdapter


def test_workchat_has_no_zalo_features() -> None:
    ChatAdapter, ZaloAdapter, WorkchatAdapter = _load()
    ok(issubclass(WorkchatAdapter, ChatAdapter) and not issubclass(WorkchatAdapter, ZaloAdapter),
       "WorkchatAdapter là ChatAdapter, KHÔNG kế thừa lớp Zalo")
    ok(not hasattr(WorkchatAdapter, "_outbox_tick"), "WorkchatAdapter không có hộp thư gửi (_outbox_tick)")
    zalo_only = [n for n in dir(WorkchatAdapter) if n.startswith(("_giam_sat", "_group_monitor", "_outbox", "_sidecar_warning",
                                                                     "_old_messages_probe", "_poll_summary"))]
    ok(zalo_only == [], f"WorkchatAdapter không có hàm giám sát nhóm / hộp thư / sidecar nào ({zalo_only})")
    tat = [n for n in vars(WorkchatAdapter) if n.startswith("_on_")]
    ok(tat == [], f"WorkchatAdapter không ghi đè móc _on_* nào để tắt tính năng ({tat})")
    ok((WorkchatAdapter.platform_name, WorkchatAdapter.env_prefix) == ("workchat", "WORKCHAT"),
       f"WorkchatAdapter platform / env_prefix ({WorkchatAdapter.platform_name}, {WorkchatAdapter.env_prefix})")
    # Chữ đầu khối ngữ cảnh: SOUL các profile nhắc nguyên văn — workchat giữ ĐÚNG chữ của Zalo (đổi chữ = đổi SOUL cùng đợt)
    ok(WorkchatAdapter.context_header == ZaloAdapter.context_header, "khối ngữ cảnh workchat cùng chữ với Zalo (SOUL đọc nguyên văn)")
    # Kho dùng chung: sổ chat, biến tính năng, bảng vai, tên nhóm (ID workchat = ID Zalo cũ qua identity-map)
    ok(WorkchatAdapter.legacy_feature_env == ZaloAdapter.legacy_feature_env and WorkchatAdapter.legacy_feature_env,
       "biến tính năng dùng chung (sổ chat, xử lý bù, gom ảnh) cùng tên ở hai kênh")
    ok((WorkchatAdapter.roles_user_column, WorkchatAdapter.directory_platform) == ("zalo_id", "zalo-user"),
       "workchat tra vai theo cột zalo_id và tên nhóm theo danh bạ zalo-user (ID Zalo cũ)")
    # Kho sổ chat: MỘT nguồn (features/chat_log.py; tên cũ zalo_chat_log.py là shim — import qua tên cũ = CÙNG module) cho đường sổ mặc định, hạn dọn sổ, cách dựng sổ — một sổ mỗi tiến trình, một khoá dọn sổ
    import zalo_chat_log as store
    import transports.zalo.adapter as zalo_mod
    import transports.workchat.adapter as workchat_mod
    w, z = WorkchatAdapter.__new__(WorkchatAdapter), ZaloAdapter.__new__(ZaloAdapter)
    cu_db, cu_mac_dinh = os.environ.pop("ZALO_CHAT_LOG_DB", None), store.DEFAULT_DB_PATH
    try:   # _co_lap_so_chat đặt ZALO_CHAT_LOG_DB — bỏ biến để so ĐƯỜNG MẶC ĐỊNH; đổi mặc định ở kho → cả hai kênh cùng đổi
        store.DEFAULT_DB_PATH = str(TMP / "mac-dinh-thu.db")
        ok(w._default_chat_log_db() == z._default_chat_log_db() == store.DEFAULT_DB_PATH,
           "sổ chat mặc định (biến không đặt): hai kênh cùng đọc DEFAULT_DB_PATH của features/chat_log (một nguồn)")
    finally:
        store.DEFAULT_DB_PATH = cu_mac_dinh
        if cu_db is not None:
            os.environ["ZALO_CHAT_LOG_DB"] = cu_db
    ok(w._default_chat_log_db() == z._default_chat_log_db() == os.environ["ZALO_CHAT_LOG_DB"], "sổ chat theo ZALO_CHAT_LOG_DB: hai kênh như nhau")
    ok(workchat_mod.CHAT_LOG_RETENTION_DAYS == zalo_mod.CHAT_LOG_RETENTION_DAYS == store.retention_days_from_env()
       and w._chat_log_retention_days() == z._chat_log_retention_days(), "hạn dọn sổ: hai kênh đọc cùng hàm, cùng lúc nạp mô-đun")
    import logging
    cu_han = os.environ.get("ZALO_CHAT_LOG_RETENTION_DAYS")
    lines = []

    class Grab(logging.Handler):
        def emit(self, r):
            lines.append(r.getMessage())

    h = Grab()
    store.logger.addHandler(h)
    try:
        os.environ["ZALO_CHAT_LOG_RETENTION_DAYS"] = "7"
        ok(store.retention_days_from_env() == 7, "hạn dọn sổ đọc ZALO_CHAT_LOG_RETENTION_DAYS (tên biến giữ nguyên)")
        for sai in ("7d", "-3"):
            del lines[:]
            getattr(store, "_retention_warned", set()).clear()
            os.environ["ZALO_CHAT_LOG_RETENTION_DAYS"] = sai
            try:
                n = store.retention_days_from_env()
            except Exception as exc:  # noqa: BLE001
                n = f"{type(exc).__name__}: {exc}"
            ok(n == 0 and len([m for m in lines if "ZALO_CHAT_LOG_RETENTION_DAYS" in m]) == 1,
               f"hạn dọn sổ {sai!r} → 0 (TẮT) + một WARNING nêu tên biến, không ném ({n!r}, {lines})")
        try:
            store.retention_days_from_env()
        except Exception:  # noqa: BLE001
            pass
        ok(len([m for m in lines if "ZALO_CHAT_LOG_RETENTION_DAYS" in m]) == 1, "giá trị hỏng chỉ báo một lần mỗi tiến trình")
    finally:
        store.logger.removeHandler(h)
        if cu_han is None:
            os.environ.pop("ZALO_CHAT_LOG_RETENTION_DAYS", None)
        else:
            os.environ["ZALO_CHAT_LOG_RETENTION_DAYS"] = cu_han
    for gia_tri, mong in (("7", [7, 7]), ("7d", [0, 0])):
        res = _run_retention_child(gia_tri)
        ok(res.get("days") == mong, f"tiến trình con ZALO_CHAT_LOG_RETENTION_DAYS={gia_tri!r}: Zalo + workchat nạp được, "
                                    f"_chat_log_retention_days() = {mong} ({res})")
    db = str(TMP / "so-chung.db")
    ok(type(w._new_chat_log(db)).__module__ == type(z._new_chat_log(db)).__module__ == "chat_log",
       "hai kênh dựng sổ chat qua open_store của features/chat_log.py (nạp lại tệp theo đường thành mô-đun chat_log)")
    import features.chat_log as store_new
    ok(store is store_new and Path(store.__file__).name == "chat_log.py", "zalo_chat_log (đường cũ) là CHÍNH features.chat_log")
    goc_mo = store.open_store
    try:
        store.open_store = lambda duong: ("kho", duong)
        ok(w._new_chat_log("a") == z._new_chat_log("a") == ("kho", "a"), "_new_chat_log của hai kênh đi qua đúng một hàm của kho")
    finally:
        store.open_store = goc_mo
    lap = [f for f in ("transports/zalo/adapter.py", "transports/workchat/adapter.py")
           if any(k in (ROOT / f).read_text(encoding="utf-8") for k in ("zalo_chat.db", "ZALO_CHAT_LOG_RETENTION_DAYS", "ZALO_CHAT_LOG_DB",
                                                                         "spec_from_file_location"))]
    ok(lap == [], f"adapter không còn bản chép đường sổ / biến hạn dọn / cách nạp sổ ({lap})")
    # Chụp tin (features/media_capture.py): đầu tải ảnh do kênh khai — Zalo giữ Referer zalo.me như trước , workchat không mang tên kênh khác
    ok(ZaloAdapter.media_fetch_headers.get("Referer") == "https://zalo.me/" and "Referer" not in WorkchatAdapter.media_fetch_headers
       and WorkchatAdapter.media_fetch_headers == ChatAdapter.media_fetch_headers, "đầu tải ảnh khi chụp tin: Zalo có Referer, workchat theo lõi")
    # Nhãn ĐỔI có chủ ý (trước đây thừa hưởng của lớp Zalo): log, ghi chú phiên vào đúng phiên của nền tảng này, tên kênh trong câu báo
    ok((WorkchatAdapter.log_label, w._mirror_platform(), WorkchatAdapter.metadata_prefix, WorkchatAdapter.channel_display_name,
        WorkchatAdapter.guard_source_label) == ("workchat", "workchat", ChatAdapter.metadata_prefix, ChatAdapter.channel_display_name,
                                                 ChatAdapter.guard_source_label),
       f"nhãn riêng của workchat: log {WorkchatAdapter.log_label!r}, ghi chú phiên {w._mirror_platform()!r}, tên kênh mặc định của lõi")


RETENTION_CHILD = r'''
import json, sys, types
sys.path.insert(0, sys.argv[1])
for name in ("agent", "gateway", "gateway.platforms"):
    sys.modules.setdefault(name, types.ModuleType(name))
ss = types.ModuleType("agent.secret_scope"); ss.UnscopedSecretError = RuntimeError; ss.get_secret = lambda n, d=None: d
sys.modules["agent.secret_scope"] = ss
b = types.ModuleType("gateway.platforms.base")
b.BasePlatformAdapter, b.SendResult, b.MessageEvent = type("Base", (), {}), type("SendResult", (), {}), type("MessageEvent", (), {})
b.MessageType = types.SimpleNamespace(TEXT="text")
sys.modules["gateway.platforms.base"] = b
c = types.ModuleType("gateway.config"); c.Platform = type("Platform", (str,), {})
sys.modules["gateway.config"] = c
from transports.zalo.adapter import ZaloAdapter
from transports.workchat.adapter import WorkchatAdapter
print(json.dumps({"days": [cls.__new__(cls)._chat_log_retention_days() for cls in (ZaloAdapter, WorkchatAdapter)]}))
'''


def _run_retention_child(value: str) -> dict:
    """Nạp hai adapter trong tiến trình con với ZALO_CHAT_LOG_RETENTION_DAYS=value (hạn đọc lúc nạp mô-đun → phải là tiến trình mới)."""
    script = TMP / "child_retention.py"
    script.write_text(RETENTION_CHILD, encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", ZALO_CHAT_LOG_RETENTION_DAYS=value)
    r = subprocess.run([sys.executable, str(script), str(ROOT)], cwd=str(TMP), env=env, capture_output=True, text=True, encoding="utf-8",
                       timeout=120)
    try:
        return json.loads((r.stdout.strip().splitlines() or [""])[-1])
    except ValueError:
        return {"rc": r.returncode, "stderr": r.stderr[-400:]}


def test_workchat_platform_env() -> None:
    """Biến theo nền tảng của workchat: WORKCHAT_ > CHAT_NOIBO_ (WARNING deprecated) > ZALO_USER_ (thừa hưởng như bản cũ, WARNING
    "inherited env …" một lần mỗi tên mỗi tiến trình, không chữ "deprecated"). Danh sách chat riêng ĐƯỢC PHÉP (ALLOWED_DIRECT_CHATS) không
    bao giờ lấy của Zalo; chat riêng ĐẶC QUYỀN lấy ZALO_USER_PRIVILEGED_DIRECT_CHATS khi tên của kênh không cho chat nào (như bản cũ), có
    báo inherited env."""
    import logging
    from core import settings
    import transports.workchat.adapter as workchat_mod
    _, _, WorkchatAdapter = _load()
    keys = [f"{p}_{n}" for p in ("WORKCHAT", "CHAT_NOIBO", "ZALO_USER")
            for n in ("ALLOWED_USERS", "GROUP_ADMIN_IDS", "ALLOWED_DIRECT_CHATS", "PRIVILEGED_DIRECT_CHATS", "ALLOW_ALL_USERS")]
    saved = {k: os.environ.pop(k) for k in keys if k in os.environ}   # container có thể đã đặt biến thật
    lines = []

    class Grab(logging.Handler):
        def emit(self, r):
            lines.append(r.getMessage())

    h = Grab()
    loggers = [logging.getLogger(settings.__name__), workchat_mod.logger]
    for lg in loggers:
        lg.addHandler(h)
    settings.reset_warnings()
    workchat_mod._inherited_warned.clear()
    try:
        cfg = types.SimpleNamespace(extra={})
        os.environ.update(ZALO_USER_ALLOWED_USERS="u1", ZALO_USER_GROUP_ADMIN_IDS="555", ZALO_USER_ALLOWED_DIRECT_CHATS=DM)
        a = WorkchatAdapter(cfg)
        ok(a.allowed_users == {"u1"} and a._is_group_admin("555"), "chỉ có ZALO_USER_*: workchat thừa hưởng ALLOWED_USERS / GROUP_ADMIN_IDS")
        ok(a._direct_chat_ids == set(), f"chỉ có ZALO_USER_ALLOWED_DIRECT_CHATS: workchat KHÔNG mở chat riêng ({a._direct_chat_ids})")
        a._is_group_admin("555")
        WorkchatAdapter(cfg)
        thua = [m for m in lines if m.startswith("inherited env ")]
        ok(thua.count("inherited env ZALO_USER_ALLOWED_USERS (set WORKCHAT_ALLOWED_USERS to decouple)") == 1
           and thua.count("inherited env ZALO_USER_GROUP_ADMIN_IDS (set WORKCHAT_GROUP_ADMIN_IDS to decouple)") == 1,
           f"thừa hưởng tên Zalo: đúng MỘT WARNING 'inherited env …' mỗi tên mỗi tiến trình ({thua})")
        ok(not [m for m in lines if "ZALO_USER_" in m and "deprecated" in m], f"thừa hưởng tên Zalo không ghi 'deprecated' ({lines})")
        ok(not [m for m in lines if "ALLOWED_DIRECT_CHATS" in m], "danh sách chat riêng được phép (ALLOWED_DIRECT_CHATS) của Zalo không đọc, không báo")
        del lines[:]
        workchat_mod._inherited_warned.clear()
        os.environ["WORKCHAT_GROUP_ADMIN_IDS"] = "666"
        ok(WorkchatAdapter(cfg)._is_group_admin("666") and not [m for m in lines if "GROUP_ADMIN_IDS" in m],
           f"đặt WORKCHAT_GROUP_ADMIN_IDS → không còn dòng thừa hưởng cho tên đó ({lines})")
        os.environ["CHAT_NOIBO_ALLOWED_USERS"] = "c1"
        ok(WorkchatAdapter(cfg).allowed_users == {"c1"}, "CHAT_NOIBO_ thắng ZALO_USER_")
        ok("deprecated env CHAT_NOIBO_ALLOWED_USERS → WORKCHAT_ALLOWED_USERS" in lines, f"tên cũ CHAT_NOIBO_ có WARNING ({lines})")
        os.environ["WORKCHAT_ALLOWED_USERS"] = "w1"
        ok(WorkchatAdapter(cfg).allowed_users == {"w1"}, "WORKCHAT_ thắng mọi tên cũ")
        # Chat riêng đặc quyền (mang quyền: _is_group_admin gộp vào): thừa hưởng ZALO_USER_PRIVILEGED_DIRECT_CHATS như bản cũ, có báo
        P_ZALO = "inherited env ZALO_USER_PRIVILEGED_DIRECT_CHATS (set WORKCHAT_PRIVILEGED_DIRECT_CHATS to decouple)"
        os.environ.update(WORKCHAT_ALLOWED_DIRECT_CHATS=DM, ZALO_USER_PRIVILEGED_DIRECT_CHATS=DM)
        del lines[:]
        workchat_mod._inherited_warned.clear()
        b1, b2 = WorkchatAdapter(cfg), WorkchatAdapter(cfg)
        ok(b1._privileged_direct_chat_ids == b2._privileged_direct_chat_ids == {DM} and b1._is_group_admin(DM),
           "chỉ có ZALO_USER_PRIVILEGED_DIRECT_CHATS: workchat dùng nó (như bản cũ)")
        ok(lines.count(P_ZALO) == 1, f"đặc quyền thừa hưởng: đúng MỘT dòng '{P_ZALO}' ({lines})")
        del lines[:]
        workchat_mod._inherited_warned.clear()
        os.environ["WORKCHAT_PRIVILEGED_DIRECT_CHATS"] = DM
        ok(WorkchatAdapter(cfg)._privileged_direct_chat_ids == {DM} and not [m for m in lines if "PRIVILEGED" in m],
           f"đặt WORKCHAT_PRIVILEGED_DIRECT_CHATS → không còn dòng thừa hưởng ({lines})")
        del os.environ["WORKCHAT_PRIVILEGED_DIRECT_CHATS"]
        os.environ["CHAT_NOIBO_PRIVILEGED_DIRECT_CHATS"] = DM
        del lines[:]
        ok(WorkchatAdapter(cfg)._privileged_direct_chat_ids == {DM} and not [m for m in lines if m.startswith("inherited env ZALO_USER_PRIV")],
           f"tên cũ CHAT_NOIBO_PRIVILEGED_DIRECT_CHATS vẫn chạy, không thừa hưởng Zalo ({lines})")
    finally:
        for lg in loggers:
            lg.removeHandler(h)
        for k in keys:
            os.environ.pop(k, None)
        os.environ.update(saved)


def test_workchat_legacy_name_ignored_warning() -> None:
    """(kế hoạch: "Có cả biến mới lẫn biến cũ với giá trị khác nhau. Tên mới thắng; vẫn ghi WARNING cho tên cũ."): trên các
    đường đọc biến theo nền tảng của workchat, khi tên mới ĐÃ đặt mà tên cũ ``CHAT_NOIBO_<X>`` có giá trị KHÁC → đúng MỘT dòng
    ``deprecated env CHAT_NOIBO_<X> ignored (WORKCHAT_<X> set)`` mỗi tên mỗi tiến trình, chỉ nêu TÊN (không bao giờ giá trị); cùng giá trị
    thì im (script cấp khoá ghi cả hai tên). Tên Zalo ``ZALO_USER_<X>`` thừa hưởng KHÔNG phải tên cũ — kênh Zalo còn đọc nó — nên tách
    đôi (WORKCHAT_<X> đặt, ZALO_USER_<X> khác giá trị) là trạng thái bình thường: im, không dòng nào mang chữ deprecated."""
    import logging
    from core import settings
    import transports.workchat.adapter as workchat_mod
    _, _, WorkchatAdapter = _load()
    names = ("GROUP_ADMIN_IDS", "SELF_LISTEN", "STATUS_PATH", "ALLOWED_USERS", "ALLOW_ALL_USERS", "ALLOWED_DIRECT_CHATS", "PRIVILEGED_DIRECT_CHATS")
    keys = [f"{p}_{n}" for p in ("WORKCHAT", "CHAT_NOIBO", "ZALO_USER") for n in names]
    keys += ["WORKCHAT_URL", "WORKCHAT_TOKEN", "CHAT_NOIBO_URL", "CHAT_NOIBO_BOT_TOKEN"]
    saved = {k: os.environ.pop(k) for k in keys if k in os.environ}
    lines = []

    class Grab(logging.Handler):
        def emit(self, r):
            lines.append(r.getMessage())

    h = Grab()
    root = logging.getLogger()
    root.addHandler(h)

    def case(**values):
        for k in keys:
            os.environ.pop(k, None)
        os.environ.update(values)
        del lines[:]
        settings.reset_warnings()
        workchat_mod._inherited_warned.clear()

    def ignored(n):
        return f"deprecated env CHAT_NOIBO_{n} ignored (WORKCHAT_{n} set)"

    cfg = types.SimpleNamespace(extra={})
    try:
        # họ "present" (``key in os.environ``): GROUP_ADMIN_IDS / SELF_LISTEN / STATUS_PATH
        for n in ("GROUP_ADMIN_IDS", "SELF_LISTEN", "STATUS_PATH"):
            case(**{f"WORKCHAT_{n}": "val-new-1", f"CHAT_NOIBO_{n}": "val-old-2"})
            a = WorkchatAdapter(cfg)
            ok(a._platform_env(n) == "val-new-1" and a._platform_env(n) == "val-new-1", f"{n}: tên mới thắng")
            ok(lines == [ignored(n)], f"{n}: mới + cũ khác giá trị → đúng MỘT WARNING 'ignored' dù đọc lặp ({lines})")
            ok(not any("val-new-1" in m or "val-old-2" in m for m in lines), f"{n}: dòng cảnh báo không lộ giá trị")
            case(**{f"WORKCHAT_{n}": "same", f"CHAT_NOIBO_{n}": "same"})
            WorkchatAdapter(cfg)._platform_env(n)
            ok(lines == [], f"{n}: mới + cũ cùng giá trị → im ({lines})")
            case(**{f"WORKCHAT_{n}": "", f"CHAT_NOIBO_{n}": "old-nonempty"})
            ok(WorkchatAdapter(cfg)._platform_env(n) == "" and lines == [ignored(n)],
               f"{n}: tên mới đặt RỖNG (vẫn thắng) mà tên cũ có giá trị → báo ({lines})")
            case(**{f"CHAT_NOIBO_{n}": "old-only"})
            ok(WorkchatAdapter(cfg)._platform_env(n) == "old-only" and lines == [f"deprecated env CHAT_NOIBO_{n} → WORKCHAT_{n}"],
               f"{n}: chỉ tên cũ → dòng 'deprecated env … →' như trước, không 'ignored' ({lines})")
        # đường thừa hưởng: ZALO_USER_<X> không phải tên cũ → không bao giờ 'deprecated … ignored'
        case(WORKCHAT_GROUP_ADMIN_IDS="w", ZALO_USER_GROUP_ADMIN_IDS="z")
        ok(WorkchatAdapter(cfg)._platform_env("GROUP_ADMIN_IDS") == "w" and lines == [], f"tách đôi WORKCHAT_ + ZALO_USER_ khác giá trị: im ({lines})")
        case(CHAT_NOIBO_GROUP_ADMIN_IDS="c", ZALO_USER_GROUP_ADMIN_IDS="z")
        ok(WorkchatAdapter(cfg)._platform_env("GROUP_ADMIN_IDS") == "c"
           and lines == ["deprecated env CHAT_NOIBO_GROUP_ADMIN_IDS → WORKCHAT_GROUP_ADMIN_IDS"],
           f"tên cũ thắng tên Zalo: chỉ dòng của tên cũ, không nhắc ZALO_USER_ ({lines})")
        case(ZALO_USER_GROUP_ADMIN_IDS="z")
        ok(WorkchatAdapter(cfg)._platform_env("GROUP_ADMIN_IDS") == "z"
           and lines == ["inherited env ZALO_USER_GROUP_ADMIN_IDS (set WORKCHAT_GROUP_ADMIN_IDS to decouple)"],
           f"chỉ ZALO_USER_: dòng 'inherited env' như trước ({lines})")
        # cổng quyền (cùng tên Hermes đọc): sửa tên cũ khi tên mới đã có không thu hồi / cấp được ai — phải có dấu vết
        case(WORKCHAT_ALLOWED_USERS="user-new-1", CHAT_NOIBO_ALLOWED_USERS="user-old-2")
        a = WorkchatAdapter(cfg)
        ok(a.allowed_users == {"user-new-1"} and workchat_mod._authz_env_names()["ALLOWED_USERS"] == "WORKCHAT_ALLOWED_USERS",
           "ALLOWED_USERS: cổng quyền đọc tên mới")
        ok(lines == [ignored("ALLOWED_USERS")], f"ALLOWED_USERS: mới + cũ khác giá trị → đúng MỘT WARNING 'ignored' ({lines})")
        ok(not any("user-new-1" in m or "user-old-2" in m for m in lines), "ALLOWED_USERS: không lộ giá trị")
        case(WORKCHAT_ALLOWED_USERS="u", CHAT_NOIBO_ALLOWED_USERS="u")
        WorkchatAdapter(cfg)
        ok(lines == [], f"ALLOWED_USERS: cùng giá trị → im ({lines})")
        case(WORKCHAT_ALLOWED_USERS="u", WORKCHAT_ALLOW_ALL_USERS="false", CHAT_NOIBO_ALLOW_ALL_USERS="true")
        WorkchatAdapter(cfg)
        workchat_mod._authz_env_names()
        ok(lines == [ignored("ALLOW_ALL_USERS")], f"ALLOW_ALL_USERS: mới + cũ khác giá trị → đúng MỘT WARNING 'ignored' ({lines})")
        # danh sách chat riêng (đọc ở __init__ qua env()): cùng luật
        case(WORKCHAT_ALLOWED_DIRECT_CHATS=DM, CHAT_NOIBO_ALLOWED_DIRECT_CHATS=OTHER_GROUP, WORKCHAT_PRIVILEGED_DIRECT_CHATS=DM,
             CHAT_NOIBO_PRIVILEGED_DIRECT_CHATS=OTHER_GROUP)
        a = WorkchatAdapter(cfg)
        WorkchatAdapter(cfg)
        ok(a._direct_chat_ids == {DM} and a._privileged_direct_chat_ids == {DM}, "danh sách chat riêng: tên mới thắng")
        ok(sorted(lines) == sorted([ignored("ALLOWED_DIRECT_CHATS"), ignored("PRIVILEGED_DIRECT_CHATS")]),
           f"danh sách chat riêng: mỗi tên cũ khác giá trị đúng một dòng 'ignored' ({lines})")
        # tên mới đặt RỖNG ở hai danh sách chat riêng: __init__ đọc qua env() (rỗng = chưa đặt) nên tên cũ ĐANG ÁP — lõi vẫn gọi
        # _platform_env(...) với present-semantics, nhưng không được nói "ignored" (sai sự thật): chỉ dòng "deprecated env … →" của env()
        case(WORKCHAT_ALLOWED_DIRECT_CHATS="", CHAT_NOIBO_ALLOWED_DIRECT_CHATS=DM, WORKCHAT_PRIVILEGED_DIRECT_CHATS="",
             CHAT_NOIBO_PRIVILEGED_DIRECT_CHATS=DM)
        a = WorkchatAdapter(cfg)
        ok(a._direct_chat_ids == {DM} and a._privileged_direct_chat_ids == {DM}, "danh sách chat riêng: tên mới rỗng → tên cũ đang áp")
        ok(sorted(lines) == ["deprecated env CHAT_NOIBO_ALLOWED_DIRECT_CHATS → WORKCHAT_ALLOWED_DIRECT_CHATS",
                             "deprecated env CHAT_NOIBO_PRIVILEGED_DIRECT_CHATS → WORKCHAT_PRIVILEGED_DIRECT_CHATS"],
           f"danh sách chat riêng: tên mới rỗng + tên cũ có → chỉ dòng '→', không 'ignored' ({lines})")
        ok(a._platform_env("ALLOWED_DIRECT_CHATS") == "" and not [m for m in lines if "ignored" in m], "lõi đọc _platform_env(ALLOWED_DIRECT_CHATS): không 'ignored'")
        # khoá trợ lý (register → required_env): xoay khoá bằng script cũ sau khi đã có tên mới = sửa vào chỗ không ai đọc
        case(WORKCHAT_TOKEN="tok-new-secret", CHAT_NOIBO_BOT_TOKEN="tok-old-secret", WORKCHAT_URL="https://u.test", CHAT_NOIBO_URL="https://u.test")
        workchat_mod._required_env()
        workchat_mod._required_env()
        ok(lines == ["deprecated env CHAT_NOIBO_BOT_TOKEN ignored (WORKCHAT_TOKEN set)"], f"khoá trợ lý khác giá trị → một dòng 'ignored' ({lines})")
        ok(not any("tok-" in m for m in lines), "khoá trợ lý: dòng cảnh báo không lộ khoá")
    finally:
        root.removeHandler(h)
        for k in keys:
            os.environ.pop(k, None)
        os.environ.update(saved)
        settings.reset_warnings()
        workchat_mod._inherited_warned.clear()


def test_zalo_adapter_keeps_features() -> None:
    ChatAdapter, ZaloAdapter, _ = _load()
    for ten in ("_outbox_tick", "_outbox_recover_stale", "_group_monitor_start", "_group_monitor_receive", "_sidecar_warning", "_old_messages_probe"):
        ok(hasattr(ZaloAdapter, ten), f"ZaloAdapter có {ten}")
        ok(not hasattr(ChatAdapter, ten), f"ChatAdapter KHÔNG có {ten}")
    ok((ZaloAdapter.platform_name, ZaloAdapter.env_prefix) == ("zalo-user", "ZALO_USER"),
       f"ZaloAdapter platform / env_prefix ({ZaloAdapter.platform_name}, {ZaloAdapter.env_prefix})")


def test_legacy_class_names() -> None:
    import adapter as old_zalo
    import chat_noibo_adapter as old_workchat
    import transports.zalo.adapter as zalo_mod
    import transports.workchat.adapter as workchat_mod
    ok(old_zalo.ZaloUserAdapter is zalo_mod.ZaloAdapter, "adapter.ZaloUserAdapter is ZaloAdapter")
    ok(all(getattr(old_zalo, n) is getattr(zalo_mod, n) for n in ("register", "_SidecarProc", "_standalone_connect_request", "_standalone_send")),
       "adapter.py giữ register / _SidecarProc / _standalone_connect_request / _standalone_send")
    ok(old_workchat.ChatNoiboAdapter is workchat_mod.WorkchatAdapter, "chat_noibo_adapter.ChatNoiboAdapter is WorkchatAdapter")
    ok(all(getattr(old_workchat, n) is getattr(workchat_mod, n) for n in ("register", "validate_config", "_standalone_send", "_env_enablement",
                                                                          "_enabled")),
       "chat_noibo_adapter.py giữ register / validate_config / _standalone_send / _env_enablement / _enabled")


class _Monitor:
    def __init__(self):
        self.seen = []

    def receive_message(self, msg):
        self.seen.append(msg.get("chat_id"))


def test_unrouted_group_message_core_drops_zalo_monitors() -> None:
    ChatAdapter, ZaloAdapter, WorkchatAdapter = _load()

    class Bare(ChatAdapter):
        pass

    unrouted = {"chat_type": "group", "chat_id": OTHER_GROUP, "message_id": "m1", "text": "x", "sender_id": "1"}
    routed = {"chat_type": "group", "chat_id": GROUP, "message_id": "m2", "text": "y", "sender_id": "1"}
    for cls in (Bare, WorkchatAdapter):
        a = cls.__new__(cls)
        a._group_chat_ids, a._direct_chat_ids, a.self_listen = {GROUP}, set(), False
        dung = a._on_inbound_message(unrouted)
        a._dispatch_inbound(unrouted)   # đường thường: chat chưa route bị bỏ ngay, không sinh hàng đợi
        ok(dung is False and not a.__dict__.get("_inbound_queues"), f"{cls.__name__}: tin nhóm không route → lõi bỏ tin")
    z = ZaloAdapter.__new__(ZaloAdapter)
    z._group_chat_ids, z._direct_chat_ids = {GROUP}, set()
    z._group_monitor = _Monitor()
    ok(z._on_inbound_message(unrouted) is True and z._group_monitor.seen == [OTHER_GROUP],
       "ZaloAdapter: tin nhóm không route → giám sát nhóm nhận, dừng ở đó")
    ok(z._on_inbound_message(routed) is False and z._group_monitor.seen == [OTHER_GROUP, GROUP],
       "ZaloAdapter: tin nhóm có route → giám sát vẫn ghi sổ, tin đi tiếp đường thường")


# ------------------------------------------------------------------------------------------------ bẫy import
CHILD = r'''
import asyncio, importlib, importlib.abc, importlib.util, json, logging, os, sys, types
from dataclasses import dataclass
from pathlib import Path

ROOT, MODE, PKG = Path(sys.argv[1]), sys.argv[2], "wcpkg"
DM = "9000000000000000001"
blocked_exact = {"adapter", "chat_noibo_adapter", f"{PKG}.adapter", f"{PKG}.chat_noibo_adapter"}
blocked_prefix = ("transports.zalo", f"{PKG}.transports.zalo")
attempts = []
errors = []


class Errors(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.ERROR:
            errors.append(record.getMessage())


logging.getLogger().addHandler(Errors())
warnings = []


class Warns(logging.Handler):
    def emit(self, record):
        if record.levelno == logging.WARNING:
            warnings.append(record.getMessage())


logging.getLogger().addHandler(Warns())


def is_blocked(name):
    return name in blocked_exact or any(name == p or name.startswith(p + ".") for p in blocked_prefix)


class Trap(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if is_blocked(name):
            attempts.append(name)
            raise ImportError(f"import trap: {name} (Zalo code must not load for workchat)")
        return None


# register: đường Hermes thật (gói) — mặc định KHÔNG bẫy (nạp CẢ HAI kênh); CHILD_TRAP=1 bẫy cả ở đây (mã Zalo nạp lỗi lúc đăng ký).
if MODE != "register" or os.environ.get("CHILD_TRAP") == "1":
    sys.meta_path.insert(0, Trap())
# CHILD_BREAK=<mô-đun trong gói>: import mô-đun đó ném lỗi (vd features.outbound_guard — chốt chặn gửi của workchat hỏng).
for _broken in filter(None, os.environ.get("CHILD_BREAK", "").split(",")):
    sys.modules[f"{PKG}.{_broken}"] = None

@dataclass
class SendResult:
    success: bool
    message_id: str = None
    error: str = None


class Base:
    def __init__(self, config=None, platform=None):
        self.config, self.platform = config, platform
    def _mark_connected(self): self.connected = True
    def _mark_disconnected(self): self.connected = False
    def _set_fatal_error(self, code, message, retryable=False): self.fatal = (code, message, retryable)
    def build_source(self, **kw): return types.SimpleNamespace(**kw)


for name in ("agent", "gateway", "gateway.platforms"):
    sys.modules.setdefault(name, types.ModuleType(name))
ss = types.ModuleType("agent.secret_scope"); ss.UnscopedSecretError = RuntimeError; ss.get_secret = lambda n, d=None: d
sys.modules["agent.secret_scope"] = ss
b = types.ModuleType("gateway.platforms.base")
b.BasePlatformAdapter, b.SendResult = Base, SendResult
b.MessageEvent = type("MessageEvent", (), {"__init__": lambda self, **kw: self.__dict__.update(kw)})
b.MessageType = types.SimpleNamespace(TEXT="text")
sys.modules["gateway.platforms.base"] = b
c = types.ModuleType("gateway.config"); c.Platform = type("Platform", (str,), {})
sys.modules["gateway.config"] = c

FLAT_NAMES = {"core", "transports", "features", "adapter", "chat_noibo_adapter", "giam_sat", "ingress_policy", "capture_compat", "media_batch",
              "chat_toolsets", "group_guard", "xu_ly_bu", "chat_noibo", "zalo_chat_log",
              "zalo_knowledge"}


def flat_plugin_modules():
    return sorted(n for n in sys.modules if n.split(".")[0] in FLAT_NAMES)


class FakeTransport:
    def __init__(self):
        self.event_queue, self.proc, self.calls = asyncio.Queue(), None, []
    async def start(self): self.proc = types.SimpleNamespace(pid=1, returncode=None)
    async def stop(self): self.proc = None
    def alive(self): return self.proc is not None
    def is_current(self, pid): return True
    async def reap(self, timeout=2.0): return None
    async def request(self, payload, timeout=120.0):
        self.calls.append(payload.get("op"))
        if payload.get("op") == "connect":
            return {"ok": True, "self": {"uin": "111", "via": "fake"}}
        return {"ok": True, "msg_id": "m-out"}


async def deliver(a):
    """Một tin DM giả đi hết connect() → vòng sự kiện → worker → handle_message của adapter ``a`` (bộ vận chuyển giả)."""
    a.transport = FakeTransport()
    got = []
    done = asyncio.Event()
    async def handle_message(event):
        got.append(event)
        done.set()
    a.handle_message = handle_message
    connected = await a.connect()
    a.transport.event_queue.put_nowait({"event": "message", "message": {
        "chat_id": DM, "chat_type": "dm", "sender_id": "7000000000000000001", "sender_name": "Người thử", "message_id": "8000000000000000001",
        "cli_msg_id": "1763540000123", "msg_type": "webchat", "text": "xin chào trợ lý", "media": [], "is_self": False, "was_mentioned": False,
        "implicit_mention": False, "quote": None, "ts": 0}})
    try:
        await asyncio.wait_for(done.wait(), timeout=10)
    except asyncio.TimeoutError:
        pass
    try:   # trợ lý thả cảm xúc lên tin vừa nhận qua send() thật: tên cảm xúc phải tra được trong bảng của lõi (không tra được = không có lệnh react)
        await a.send(DM, "<react:like:8000000000000000001>")
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"react probe failed: {type(exc).__name__}: {exc}")
    calls = list(a.transport.calls) if a.transport else []
    await a.disconnect()
    return connected, got, calls


def try_import(name):
    try:
        return importlib.import_module(name)
    except Exception:  # noqa: BLE001 — cây plugin không có tệp đó (bản sao không có mã Zalo)
        return None


if MODE == "flat":
    sys.path.insert(0, str(ROOT))
    wa = importlib.import_module("transports.workchat.adapter")
else:   # như Hermes: plugin là một gói, gốc plugin KHÔNG nằm trên sys.path
    spec = importlib.util.spec_from_file_location(PKG, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[PKG] = pkg
    spec.loader.exec_module(pkg)
    if MODE == "register":   # đường Hermes thật: __init__.register(ctx) — mỗi kênh một khối bắt lỗi riêng
        seen = []

        class Ctx:
            def register_platform(self, **kw):
                seen.append(kw)

        pkg.register(Ctx())
        by_name = {kw["name"]: kw for kw in seen}
        za = sys.modules.get(f"{PKG}.transports.zalo.adapter")
        wm = sys.modules.get(f"{PKG}.transports.workchat.adapter")
        old_zalo, old_workchat = try_import(f"{PKG}.adapter"), try_import(f"{PKG}.chat_noibo_adapter")
        shims = {old: try_import(f"{PKG}.{old}") is try_import(f"{PKG}.features.{new}")
                 for old, new in (("ingress_policy", "ingress_policy"), ("chat_toolsets", "toolset_policy"), ("group_guard", "outbound_guard"))}
        wt = sys.modules.get(f"{PKG}.transports.workchat.transport")
        guard = wt._group_guard("100", True, ["/x/sai.xlsx"], "") if wt else None
        built = [type(kw["adapter_factory"](types.SimpleNamespace(extra={}))).__name__ for kw in seen]
        w = by_name.get("workchat") or {}
        out = {
            "names": [kw["name"] for kw in seen], "built": built,
            "workchat": {k: w.get(k) for k in ("label", "cron_deliver_env_var", "allowed_users_env", "allow_all_env", "required_env")},
            "zalo_check": by_name["zalo-user"]["check_fn"]() if "zalo-user" in by_name else None,
            "alias": bool(za and old_zalo and old_zalo.ZaloUserAdapter is za.ZaloAdapter),
            "shim": bool(wm and old_workchat and old_workchat.ChatNoiboAdapter is wm.WorkchatAdapter),
            "one_core": bool(za and wm and za._core is wm._core is sys.modules[f"{PKG}.core.adapter"]),
            "shims": shims, "guard": guard, "flat": flat_plugin_modules(), "leaked": sorted(n for n in sys.modules if is_blocked(n)),
        }
        if w:   # như Hermes: cấu hình nền tảng lấy từ env_enablement_fn (route trong config.yaml + danh sách chat riêng), rồi dựng adapter
            cfg = types.SimpleNamespace(extra=w["env_enablement_fn"]() or {})
            out["validate"] = w["validate_config"](cfg) if os.environ.get("CHILD_VALIDATE") == "1" else None
            connected, got, calls = asyncio.run(deliver(w["adapter_factory"](cfg)))
            out.update(connected=connected, events=len(got), text=getattr(got[0], "text", "") if got else "", ops=calls)
        core_mod = sys.modules.get(f"{PKG}.core.adapter")
        out["reaction"] = {
            "emoji": wt._emoji_for("like") if wt else None,
            "core_names": sorted(core_mod._reaction_table(None, ROOT)) if core_mod else None,
            "react_op": "react" in out.get("ops", []),
            "warnings": [m for m in warnings if any(k in m for k in ("cam-xuc", "reactions", "cảm xúc", "react", "thả"))],
        }
        out["errors"] = errors
        print(json.dumps(out, ensure_ascii=False))
        sys.exit(0)
    wa = importlib.import_module(f"{PKG}.transports.workchat.adapter")


cfg = types.SimpleNamespace(extra={"direct_chat_ids": [DM], "allowed_chats": [DM], "group_chat_ids": []})
a = wa.WorkchatAdapter(cfg)
connected, got, calls = asyncio.run(deliver(a))
guard = sys.modules[("transports.workchat.transport" if MODE == "flat" else f"{PKG}.transports.workchat.transport")]._group_guard(
    "100", True, ["/x/sai.xlsx"], "")
leaked = sorted(n for n in sys.modules if is_blocked(n))
flat_core = flat_plugin_modules() if MODE == "package" else []
before_control = list(attempts)
try:
    importlib.import_module("adapter" if MODE == "flat" else f"{PKG}.adapter")
    control = False
except ImportError:
    control = True
print(json.dumps({
    "connected": connected, "events": len(got), "text": getattr(got[0], "text", "") if got else "",
    "platform": a.platform_name, "ops": calls,
    "attempts": before_control, "leaked": leaked, "flat_core": flat_core, "control": control, "guard": guard,
}, ensure_ascii=False))
'''


def _child_guard_file() -> Path:
    """Chốt chặn nhóm giả cho tiến trình con: nhóm "100" chỉ nhận tệp ``bao-cao-*`` — thử gửi tệp sai tên phải bị chặn ở CẢ HAI chế độ nạp."""
    p = TMP / "child-guard.json"
    p.write_text(json.dumps({"phien_ban": 1, "nhom": {"100": {"ten": "Kho thử", "tep": ["^bao-cao"]}}}), encoding="utf-8")
    return p


def _child_env() -> dict:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("WORKCHAT_", "CHAT_NOIBO_", "QUALI" "PA_")) and k not in ("ZALO_USER_ALLOWED_USERS", "ZALO_USER_ALLOW_ALL_USERS")}
    env.update(
        PYTHONIOENCODING="utf-8",
        # chạy trong container production: mặc định thư mục trạng thái / home là thư mục tạm, KHÔNG bao giờ /opt/data
        HERMES_HOME=str(TMP / "child-home"),
        WORKCHAT_STATE_DIR=str(TMP / "child-state"),
        WORKCHAT_STATUS_PATH=str(TMP / "child-status.json"),
        CHAT_BRIDGE_TURN_POLICY_PATH=str(TMP / "child-turn-policy.json"),
        CHAT_BRIDGE_CHAT_TOOLSETS_FILE=str(TMP / "khong-co" / "chat-toolsets.json"),
        CHAT_BRIDGE_TYPING_JOB_DIRS="", ZALO_USER_TYPING_JOB_DIRS="",
        MEDIA_CAPTURE_PROFILE_ENV=str(TMP / "khong-co" / "profile.env"),
        ZALO_GIAM_SAT_FILE=str(TMP / "khong-co" / "giam-sat.json"),
        ZALO_GROUP_GUARD_FILE=str(_child_guard_file()),
        ZALO_BOT_ENABLED="",
        # sổ chat: _co_lap_so_chat đã trỏ ZALO_CHAT_LOG_DB / ZALO_CHAT_LOG_FILE vào thư mục tạm — tiến trình con thừa hưởng
    )
    return env


WORKCHAT_ENV = {"WORKCHAT_URL": "https://chat.test", "WORKCHAT_TOKEN": "bot_test", "WORKCHAT_ALLOWED_DIRECT_CHATS": DM}


COPY_DIRS = ("core", "features", "transports")   # mã Python của plugin; sidecar/ chỉ lấy tệp .js / .json NGUỒN (không zca-js, node_modules)


def _plugin_copy(tag: str, exclude=()) -> Path:
    """Bản sao MÃ plugin như lúc cài: ``<tạm>/<tag>/home/plugins/zalo-user/`` + ``home/config.yaml`` có route ``platform: workchat`` cho
    chat riêng DM. Chỉ chép theo danh sách (tệp .py ở gốc, plugin.yaml, core/ features/ transports/, tệp nguồn sidecar/) — gốc plugin đã cài
    chứa dữ liệu chạy thật (credentials.json, turn-policy.json, sổ, bản sao lưu) KHÔNG được chép ra /tmp. ``exclude``: đường (tính từ gốc
    plugin) bỏ khỏi bản sao — mô phỏng mã kênh bị gỡ. main() xoá cả thư mục tạm khi xong."""
    home = TMP / tag / "home"
    dest = home / "plugins" / "zalo-user"
    skip = {Path(e) for e in exclude}
    dest.mkdir(parents=True)
    for f in [*sorted(ROOT.glob("*.py")), ROOT / "plugin.yaml"]:
        if Path(f.name) not in skip:
            shutil.copy2(f, dest / f.name)
    for d in COPY_DIRS:
        if Path(d) in skip:
            continue
        shutil.copytree(ROOT / d, dest / d, ignore=lambda directory, names: [
            n for n in names if n == "__pycache__" or Path(directory, n).relative_to(ROOT) in skip])
    if Path("sidecar") not in skip:
        (dest / "sidecar").mkdir()
        for f in sorted((ROOT / "sidecar").glob("*")):
            if f.is_file() and f.suffix in (".js", ".json"):
                shutil.copy2(f, dest / "sidecar" / f.name)
    (home / "config.yaml").write_text(f"gateway:\n  profile_routes:\n  - {{platform: workchat, chat_id: '{DM}', profile: tro-ly-chinh}}\n",
                                      encoding="utf-8")
    return dest



def _run_child(root: Path, mode: str, env: dict) -> dict:
    script = TMP / "child_workchat.py"
    script.write_text(CHILD, encoding="utf-8")
    r = subprocess.run([sys.executable, str(script), str(root), mode], cwd=str(TMP), env=env, capture_output=True, text=True,
                       encoding="utf-8", timeout=180)
    try:
        return json.loads((r.stdout.strip().splitlines() or [""])[-1])
    except ValueError:
        return {"_failed": f"tiến trình con không chạy xong (rc={r.returncode}): {r.stderr[-1500:]}"}


def test_workchat_imports_no_zalo_code() -> None:
    for mode in ("flat", "package"):
        res = _run_child(ROOT, mode, _child_env())
        if "_failed" in res:
            ok(False, f"[{mode}] {res['_failed']}")
            continue
        ok(res["attempts"] == [] and res["leaked"] == [], f"[{mode}] không nạp mã Zalo nào (thử nạp: {res['attempts']}, đã nạp: {res['leaked']})")
        ok(res["control"] is True, f"[{mode}] đối chứng: bẫy import chặn được adapter.py của Zalo")
        ok(res["flat_core"] == [], f"[{mode}] không nạp lõi bản thứ hai theo đường phẳng ({res['flat_core']})")
        ok(res["connected"] is True and res["platform"] == "workchat" and "connect" in res["ops"],
           f"[{mode}] WorkchatAdapter connect() qua bộ vận chuyển giả ({res['connected']}, {res['platform']}, {res['ops']})")
        ok(res["events"] == 1 and "xin chào trợ lý" in res["text"],
           f"[{mode}] tin DM giả đi tới handle_message ({res['events']} sự kiện: {res['text'][:120]!r})")
        ok(str(res["guard"]).startswith("BLOCKED_BY_GROUP_GUARD: nhóm Kho thử không nhận file sai.xlsx"),
           f"[{mode}] chốt chặn nhóm của workchat nạp được và CHẶN tệp sai tên ({res['guard']!r})")


def _workchat_delivered(res: dict, tag: str) -> None:
    ok(res.get("connected") is True and res.get("events") == 1 and "xin chào trợ lý" in res.get("text", ""),
       f"[{tag}] workchat dựng từ adapter_factory + cấu hình env_enablement_fn, tin DM giả tới handle_message "
       f"({res.get('connected')}, {res.get('events')} sự kiện, ops {res.get('ops')})")


def _reaction_resolves(res: dict, tag: str) -> None:
    """Bảng cảm xúc tra được mà không cần sidecar: emoji của workchat, tên trong bảng của lõi (đọc theo gốc plugin của BẢN SAO), lệnh react
    đi ra bộ vận chuyển khi trợ lý thả ``<react:like:MSG>``, và không một dòng WARNING nào về cảm xúc."""
    r = res.get("reaction") or {}
    ok(r.get("emoji") == "👍", f"[{tag}] workchat tra được emoji của cảm xúc like ({r.get('emoji')!r})")
    ok(r.get("core_names") == ["angry", "cry", "haha", "heart", "like", "wow"], f"[{tag}] lõi đọc đủ 6 cảm xúc theo gốc plugin ({r.get('core_names')})")
    ok(r.get("react_op") is True, f"[{tag}] trợ lý thả <react:like:MSG> → bộ vận chuyển nhận lệnh react ({res.get('ops')})")
    ok(r.get("warnings") == [], f"[{tag}] không dòng WARNING nào về cảm xúc ({r.get('warnings')})")


def test_package_registers_both_channels() -> None:
    """Đường Hermes thật (gói, gốc plugin không nằm trên sys.path, KHÔNG bẫy): __init__.register nạp cả hai kênh qua nhánh import tương đối
    — Zalo lẫn workchat dựng được adapter, shim trỏ đúng lớp, hai kênh dùng CHUNG một lõi (một khoá dọn sổ chat — ). Chỉ đặt
    tên mới WORKCHAT_* (đặt tên mới thôi cũng phải bật kênh)."""
    root = _plugin_copy("both")
    res = _run_child(root, "register", dict(_child_env(), **WORKCHAT_ENV))
    if "_failed" in res:
        ok(False, f"[register] {res['_failed']}")
        return
    ok(res["names"] == ["zalo-user", "workchat"], f"[register] gói đăng ký zalo-user + workchat ({res['names']})")
    ok(res["built"] == ["ZaloAdapter", "WorkchatAdapter"], f"[register] adapter_factory dựng đúng lớp ({res['built']})")
    ok(res["workchat"] == {"label": "Workchat", "cron_deliver_env_var": "WORKCHAT_HOME_CHANNEL", "allowed_users_env": "WORKCHAT_ALLOWED_USERS",
                           "allow_all_env": "WORKCHAT_ALLOW_ALL_USERS", "required_env": ["WORKCHAT_URL", "WORKCHAT_TOKEN"]},
       f"[register] đăng ký workchat với tên biến mới ({res['workchat']})")
    ok(res["alias"] and res["shim"], "[register] shim adapter.py / chat_noibo_adapter.py trỏ đúng lớp mới trong gói")
    ok(res["one_core"], "[register] hai kênh dùng chung MỘT mô-đun lõi (một khoá dọn sổ chat)")
    ok(all(res["shims"].values()) and len(res["shims"]) == 3, f"[register] shim ingress_policy / chat_toolsets / group_guard trả CHÍNH module trong features/ ({res['shims']})")
    ok(str(res["guard"]).startswith("BLOCKED_BY_GROUP_GUARD: nhóm Kho thử không nhận file sai.xlsx"),
       f"[register] chốt chặn nhóm của workchat nạp được trong gói và CHẶN tệp sai tên ({res['guard']!r})")
    ok(res["flat"] == [], f"[register] không nạp bản phẳng nào của mã plugin ({res['flat']})")
    ok(res["errors"] == [], f"[register] không dòng ERROR nào ({res['errors']})")
    _workchat_delivered(res, "register")
    _reaction_resolves(res, "register")


def test_register_under_import_trap() -> None:
    """qua đường Hermes thật: mã Zalo nạp lỗi LÚC ĐĂNG KÝ (bẫy import chặn transports.zalo / adapter.py) → workchat vẫn đăng
    ký, nhận tin; đúng một dòng ERROR "zalo-user: không nạp được … — workchat vẫn chạy"."""
    root = _plugin_copy("trap")
    res = _run_child(root, "register", dict(_child_env(), CHILD_TRAP="1", **WORKCHAT_ENV))
    if "_failed" in res:
        ok(False, f"[trap] {res['_failed']}")
        return
    ok(res["names"] == ["workchat"] and res["leaked"] == [], f"[trap] chỉ workchat đăng ký, không mã Zalo nào nạp ({res['names']}, {res['leaked']})")
    ok(len(res["errors"]) == 1 and res["errors"][0].startswith("zalo-user: không nạp được") and res["errors"][0].endswith("— workchat vẫn chạy"),
       f"[trap] một dòng ERROR nêu kênh còn chạy ({res['errors']})")
    _workchat_delivered(res, "trap")


def test_plugin_tree_without_zalo_code() -> None:
    """Chứng minh mạnh nhất cho yêu cầu của người vận hành: cây plugin KHÔNG có adapter.py, transports/zalo/, sidecar/, chat_noibo_adapter.py,
    features/group_monitor.py, giam_sat.py (Zalo bị gỡ hẳn — kể cả giám sát nhóm và shim của nó), nạp như Hermes (gói, register(ctx) thật,
    validate_config thật) → workchat đăng ký, tin DM tới handle_message, bảng cảm xúc vẫn tra được (không WARNING), một dòng ERROR của Zalo. Thư mục trạng thái mặc định ``<HERMES_HOME>/workchat``: thư mục cũ ``<HERMES_HOME>/chat-noibo`` được dời sang (giữ con trỏ)."""
    root = _plugin_copy("no-zalo", exclude=("adapter.py", "transports/zalo", "sidecar", "chat_noibo_adapter.py",
                                            "features/group_monitor.py", "giam_sat.py"))
    home = root.parent.parent
    (home / "chat-noibo").mkdir()
    (home / "chat-noibo" / "con-tro.json").write_text('{"c_1": {"base": 7, "seen": []}}', encoding="utf-8")
    env = dict(_child_env(), HERMES_HOME=str(home), CHILD_VALIDATE="1", **WORKCHAT_ENV)
    env.pop("WORKCHAT_STATE_DIR")
    res = _run_child(root, "register", env)
    if "_failed" in res:
        ok(False, f"[no-zalo] {res['_failed']}")
        return
    ok(not (root / "transports" / "zalo").exists() and not (root / "adapter.py").exists() and not (root / "sidecar").exists()
       and not (root / "features" / "group_monitor.py").exists() and not (root / "giam_sat.py").exists(),
       "[no-zalo] bản sao thật sự không có mã Zalo (kể cả sidecar/, giám sát nhóm và shim giam_sat.py)")
    ok(res["names"] == ["workchat"] and res["built"] == ["WorkchatAdapter"], f"[no-zalo] workchat đăng ký ({res['names']}, {res['built']})")
    ok(res["validate"] is True, f"[no-zalo] validate_config của workchat đạt ({res['validate']})")
    ok(len(res["errors"]) == 1 and res["errors"][0].startswith("zalo-user: không nạp được") and res["errors"][0].endswith("— workchat vẫn chạy"),
       f"[no-zalo] đúng một dòng ERROR của Zalo ({res['errors']})")
    _workchat_delivered(res, "no-zalo")
    _reaction_resolves(res, "no-zalo")
    ok((home / "workchat" / "con-tro.json").exists() and not (home / "chat-noibo").exists(),
       "[no-zalo] thư mục trạng thái cũ chat-noibo dời sang workchat khi gateway dựng adapter")


def test_reaction_table_sources() -> None:
    """Bảng cảm xúc (core/reactions.py): bản gốc ``features/reactions.json`` trung lập kênh; ``sidecar/cam-xuc.json`` là bản chép cho sidecar Node.
    Hai tệp trùng từng byte (không hai nguồn sự thật lệch nhau); Python đọc bản gốc, chỉ thiếu bản gốc mới dùng bản chép; bản gốc hỏng thì báo
    lỗi (không lặng lẽ dùng bản chép); cache theo GỐC plugin (trước đây một biến toàn cục bỏ qua ``root`` sau lần đọc đầu); lỗi chỉ báo một lần."""
    import core.adapter as core_mod
    primary, mirror = ROOT / "features" / "reactions.json", ROOT / "sidecar" / "cam-xuc.json"
    ok(primary.read_bytes().replace(b"\r\n", b"\n") == mirror.read_bytes().replace(b"\r\n", b"\n"),
       "features/reactions.json và sidecar/cam-xuc.json trùng từng byte (sửa bảng thì sửa cả hai)")

    class Grab:
        def __init__(self):
            self.lines = []

        def warning(self, msg, *args):
            self.lines.append(msg % args if args else msg)

    def tree(tag, features=None, sidecar=None, raw_features=None):
        r = TMP / "reaction-src" / tag
        for rel, table in (("features/reactions.json", features), ("sidecar/cam-xuc.json", sidecar)):
            if table is not None:
                (r / rel).parent.mkdir(parents=True, exist_ok=True)
                (r / rel).write_text(json.dumps({"cam_xuc": table}), encoding="utf-8")
        if raw_features is not None:
            (r / "features").mkdir(parents=True, exist_ok=True)
            (r / "features" / "reactions.json").write_text(raw_features, encoding="utf-8")
        r.mkdir(parents=True, exist_ok=True)
        return r

    a, b = {"like": {"zca": "LIKE", "chu": "A"}}, {"heart": {"zca": "HEART", "chu": "B"}}
    lg = Grab()
    ok(core_mod._reaction_table(lg, tree("both", a, b)) == a and lg.lines == [], "có cả hai tệp: đọc bản gốc ở features/, không báo")
    lg = Grab()
    ok(core_mod._reaction_table(lg, tree("only-sidecar", None, b)) == b and lg.lines == [], "thiếu bản gốc: dùng bản chép sidecar/cam-xuc.json, không báo")
    lg = Grab()
    ok(core_mod._reaction_table(lg, tree("only-features", a)) == a and lg.lines == [], "chỉ có bản gốc (đã gỡ sidecar/): đọc bình thường, không báo")
    lg = Grab()
    r = tree("broken", None, b, raw_features="{không phải json")
    ok(core_mod._reaction_table(lg, r) == {} and len(lg.lines) == 1 and lg.lines[0].startswith("features/reactions.json không đọc được — không thả cảm xúc:"),
       f"bản gốc hỏng + bản chép lành: bảng rỗng và MỘT dòng WARNING nêu bản gốc, không lặng lẽ dùng bản chép ({lg.lines})")
    core_mod._reaction_table(lg, r)
    ok(len(lg.lines) == 1, "lỗi đọc chỉ báo một lần mỗi gốc (không lặp mỗi câu trả lời)")
    lg = Grab()
    ok(core_mod._reaction_table(lg, tree("none")) == {} and len(lg.lines) == 1 and lg.lines[0].startswith("features/reactions.json không đọc được"),
       f"không có tệp nào: bảng rỗng + một dòng WARNING nêu tệp cần có ({lg.lines})")
    ok(core_mod._reaction_table(Grab(), tree("both")) == a and core_mod._reaction_table(Grab(), tree("only-sidecar")) == b,
       "cache theo gốc plugin: hai gốc khác nhau cho hai bảng khác nhau, gốc đã nhớ không bị gốc khác ghi đè")


def test_workchat_reactions_without_sidecar_copy() -> None:
    """Cây plugin mới chưa mất sidecar nhưng thiếu ``features/reactions.json`` (chép dở / bản cũ): workchat vẫn tra được cảm xúc nhờ bản chép của
    sidecar — đường dự phòng chạy thật trong tiến trình con như Hermes nạp."""
    root = _plugin_copy("react-fallback", exclude=("features/reactions.json",))
    res = _run_child(root, "register", dict(_child_env(), **WORKCHAT_ENV))
    if "_failed" in res:
        ok(False, f"[react-fallback] {res['_failed']}")
        return
    ok(not (root / "features" / "reactions.json").exists() and (root / "sidecar" / "cam-xuc.json").exists(),
       "[react-fallback] bản sao thiếu features/reactions.json, còn sidecar/cam-xuc.json")
    _reaction_resolves(res, "react-fallback")


def test_zalo_disabled_workchat_only() -> None:
    """Zalo có mã nhưng không chạy được (không có sidecar / zca-js — như máy không cài node, hoặc tài khoản bị cấm nên gỡ sidecar): check_fn
    của Zalo trả False (Hermes không mở nền tảng đó) → workchat đăng ký và nhận tin như thường, không dòng ERROR."""
    root = _plugin_copy("zalo-off", exclude=("sidecar",))
    res = _run_child(root, "register", dict(_child_env(), **WORKCHAT_ENV))
    if "_failed" in res:
        ok(False, f"[zalo-off] {res['_failed']}")
        return
    ok(res["names"] == ["zalo-user", "workchat"] and res["zalo_check"] is False,
       f"[zalo-off] Zalo đăng ký nhưng check_fn False; workchat đăng ký ({res['names']}, check {res['zalo_check']})")
    ok(res["errors"] == [], f"[zalo-off] không dòng ERROR ({res['errors']})")
    _workchat_delivered(res, "zalo-off")


def test_outbound_guard_broken_keeps_zalo() -> None:
    """Chốt chặn gửi của workchat (features/outbound_guard) nạp lỗi → workchat KHÔNG đăng ký (đóng an toàn: không gửi khi không kiểm được
    luật nhóm), một dòng ERROR; Zalo vẫn đăng ký (không cả plugin sập)."""
    root = _plugin_copy("guard-broken")
    res = _run_child(root, "register", dict(_child_env(), CHILD_BREAK="features.outbound_guard", **WORKCHAT_ENV))
    if "_failed" in res:
        ok(False, f"[guard-broken] {res['_failed']}")
        return
    ok(res["names"] == ["zalo-user"], f"[guard-broken] chỉ Zalo đăng ký ({res['names']})")
    ok(len(res["errors"]) == 1 and res["errors"][0].startswith("workchat: không nạp được") and res["errors"][0].endswith("— zalo-user vẫn chạy"),
       f"[guard-broken] một dòng ERROR của workchat ({res['errors']})")


def main() -> int:
    tests = [test_workchat_has_no_zalo_features, test_zalo_adapter_keeps_features, test_legacy_class_names,
             test_unrouted_group_message_core_drops_zalo_monitors, test_workchat_imports_no_zalo_code, test_workchat_platform_env,
             test_workchat_legacy_name_ignored_warning,
             test_package_registers_both_channels, test_register_under_import_trap, test_plugin_tree_without_zalo_code,
             test_reaction_table_sources, test_workchat_reactions_without_sidecar_copy, test_zalo_disabled_workchat_only, test_outbound_guard_broken_keeps_zalo]
    try:
        for t in tests:
            try:
                t()
            except Exception as exc:  # noqa: BLE001 — một test lỗi không chặn các test sau
                ok(False, f"{t.__name__}: {type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)   # bản sao mã plugin, trạng thái, tiến trình con: không để lại gì trong /tmp
    print(f"KẾT QUẢ: {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
