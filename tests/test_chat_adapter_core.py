"""Lõi ChatAdapter (core/adapter.py): không mang tên kênh / tổ chức, cấu hình theo nền tảng đọc theo env_prefix, cấu hình dùng chung đọc
được tên cũ, dọn sổ chat dùng chung đúng MỘT adapter mỗi tiến trình. Chạy: python tests/test_chat_adapter_core.py"""
import _co_lap_so_chat  # noqa: F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin
import _modules
import ast
import concurrent.futures
import os
import sys
import tempfile
import types
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="chat-adapter-core-"))
os.environ["ZALO_USER_TURN_POLICY_PATH"] = str(TMP / "turn-policy.json")
os.environ["ZALO_GIAM_SAT_FILE"] = str(TMP / "khong-co" / "giam-sat.json")
os.environ["ZALO_USER_CHAT_TOOLSETS_FILE"] = str(TMP / "khong-co" / "chat-toolsets.json")
for _k in [k for k in os.environ if k.startswith(("WORKCHAT_", "CHAT_BRIDGE_"))]:
    del os.environ[_k]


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

module = _modules.load("adapter", "zalo_user_adapter_core_test")
core = module._core   # ĐÚNG mô-đun lõi mà adapter đã nạp (không nạp bản thứ hai)

BANNED = ("zalo", "workchat", "chat_noibo", "noibo")
F = []


def chk(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        F.append(msg)


class FakeTransport:
    def __init__(self):
        import asyncio
        self.event_queue = asyncio.Queue()

    async def start(self):
        pass

    async def stop(self):
        pass

    def alive(self):
        return True

    def is_current(self, pid):
        return True

    async def reap(self, timeout):
        pass

    async def request(self, payload, timeout=120.0):
        return {"ok": True}


def _source_without_env_calls(path: Path) -> str:
    """Nguồn của tệp, các chuỗi hằng nằm trong lời gọi env(...) thay bằng khoảng trắng (tên biến môi trường cũ được phép)."""
    src = path.read_text(encoding="utf-8")
    lines = src.splitlines(keepends=True)
    spans = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "env":
            for arg in [*node.args, *(k.value for k in node.keywords)]:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    spans.append((arg.lineno, arg.col_offset, arg.end_lineno, arg.end_col_offset))
    enc = [s.encode("utf-8") for s in lines]   # col_offset của ast tính theo byte UTF-8
    for l1, c1, l2, c2 in sorted(spans, reverse=True):
        if l1 == l2:
            enc[l1 - 1] = enc[l1 - 1][:c1] + b" " * (c2 - c1) + enc[l1 - 1][c2:]
        else:
            enc[l1 - 1] = enc[l1 - 1][:c1] + b"\n"
            for i in range(l1, l2 - 1):
                enc[i] = b"\n"
            enc[l2 - 1] = b" " * c2 + enc[l2 - 1][c2:]
    return b"".join(enc).decode("utf-8")


def test_core_has_no_channel_names():
    files = sorted((ROOT / "core").glob("*.py"))
    chk(any(p.name == "adapter.py" for p in files), "core/adapter.py tồn tại")
    for p in files:
        src = _source_without_env_calls(p).lower()
        hits = [w for w in BANNED if w in src]
        chk(not hits, f"core/{p.name} không chứa tên kênh / tổ chức ({hits})")


def _adapter(prefix, **env):
    for k, v in env.items():
        os.environ[k] = v
    cfg = types.SimpleNamespace(extra={})
    return core.ChatAdapter(cfg, platform="chat-test", env_prefix=prefix, transport=FakeTransport())


def test_platform_env_prefix():
    a = _adapter("WORKCHAT", WORKCHAT_ALLOWED_DIRECT_CHATS="1,2")
    chk(a.platform_name == "chat-test" and a.env_prefix == "WORKCHAT", f"platform_name / env_prefix ({a.platform_name}, {a.env_prefix})")
    chk(a._direct_chat_ids == {"1", "2"}, f"WORKCHAT_ALLOWED_DIRECT_CHATS → _direct_chat_ids ({a._direct_chat_ids})")
    chk(isinstance(a.transport, FakeTransport) and a._sidecar is a.transport, "transport + bí danh _sidecar")
    del os.environ["WORKCHAT_ALLOWED_DIRECT_CHATS"]


def test_shared_env_legacy_name():
    os.environ.pop("CHAT_BRIDGE_PRIVILEGED_TOOLSETS", None)
    a = _adapter("WORKCHAT", ZALO_USER_PRIVILEGED_TOOLSETS="toolset_b,toolset_a")
    chk(a._privileged_toolsets == ["toolset_a", "toolset_b"], f"tên cũ ZALO_USER_PRIVILEGED_TOOLSETS vẫn nhận ({a._privileged_toolsets})")
    os.environ["CHAT_BRIDGE_PRIVILEGED_TOOLSETS"] = "toolset_new"
    b = _adapter("WORKCHAT")
    chk(b._privileged_toolsets == ["toolset_new"], f"tên mới CHAT_BRIDGE_PRIVILEGED_TOOLSETS thắng ({b._privileged_toolsets})")
    del os.environ["CHAT_BRIDGE_PRIVILEGED_TOOLSETS"], os.environ["ZALO_USER_PRIVILEGED_TOOLSETS"]


class FakeLog:
    def __init__(self):
        self.purged = []

    def purge_old(self, days, giu_nhom=None):
        self.purged.append(days)
        return 0


def test_purge_runs_once_per_process():
    class Retaining(core.ChatAdapter):
        def _chat_log_retention_days(self):
            return 30

        def _plugin_root(self):
            return TMP   # không có chat-log.json → mọi chat vào sổ mặc định (ở đây: sổ giả)

    core._CHAT_LOG_PURGE_OWNER = None
    adapters = []
    for _ in range(2):
        a = Retaining.__new__(Retaining)
        a._chat_log = FakeLog()   # sổ giả: không bao giờ mở sổ thật
        a._chat_log_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        adapters.append(a)
    ran = [a._maybe_purge_chat_log(now=1_000_000) for a in adapters]
    for a in adapters:
        a._chat_log_pool.shutdown(wait=True)
    chk(ran == [True, False], f"chỉ adapter đầu tiên giành khoá dọn ({ran})")
    chk([len(a._chat_log.purged) for a in adapters] == [1, 0], f"sổ chỉ dọn một lần ({[a._chat_log.purged for a in adapters]})")
    a2 = adapters[1]
    a2._chat_log_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    chk(a2._maybe_purge_chat_log(now=1_000_000 + 2 * 86400) is False, "adapter thứ hai vẫn không dọn ở ngày sau")
    a2._chat_log_pool.shutdown(wait=True)
    core._CHAT_LOG_PURGE_OWNER = None


def test_dm_heartbeat_generic():
    """Câu thay heartbeat Hermes trong DM là logic CHUNG: lớp con trần của ChatAdapter (không mã Zalo) cũng ra câu."""
    class Bare(core.ChatAdapter):
        pass

    for k in ("CHAT_BRIDGE_HEARTBEAT_DM_AFTER_MIN", "ZALO_USER_HEARTBEAT_DM_AFTER_MIN", "CHAT_BRIDGE_HEARTBEAT_DM_TEXT",
              "ZALO_USER_HEARTBEAT_DM_TEXT"):
        os.environ.pop(k, None)
    a = Bare.__new__(Bare)
    chk(a._dm_heartbeat_text("u1", "⏳ Working — 3 min — iteration 3/25") is None, "dưới ngưỡng 10 phút: bỏ")
    txt = a._dm_heartbeat_text("u1", "⏳ Working — 12 min — iteration 2/40")
    chk(isinstance(txt, str) and "12 phút" in txt and "Working" not in txt, f"lần đầu ≥ ngưỡng: một câu ({txt!r})")
    chk(a._dm_heartbeat_text("u1", "⏳ Working — 15 min") is None, "cùng lượt: bỏ")
    os.environ["CHAT_BRIDGE_HEARTBEAT_DM_TEXT"] = "vẫn làm {phut}p"
    chk(a._dm_heartbeat_text("u2", "⏳ Working — 11 min") == "vẫn làm 11p", "chữ theo CHAT_BRIDGE_HEARTBEAT_DM_TEXT")
    del os.environ["CHAT_BRIDGE_HEARTBEAT_DM_TEXT"]
    zalo = module.ZaloUserAdapter
    chk(all(n not in vars(zalo) for n in ("_dm_heartbeat_text", "_heartbeat_dm", "_restart_transport", "_restart_sidecar")),
        "lớp Zalo không còn bản riêng của heartbeat DM / khởi động lại bộ vận chuyển (một bản ở lõi)")


if __name__ == "__main__":
    for fn in (test_core_has_no_channel_names, test_platform_env_prefix, test_shared_env_legacy_name, test_purge_runs_once_per_process,
               test_dm_heartbeat_generic):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            chk(False, f"{fn.__name__}: {type(exc).__name__}: {exc}")
    print(f"KẾT QUẢ: {'PASS' if not F else f'{len(F)} FAIL'}")
    sys.exit(1 if F else 0)
