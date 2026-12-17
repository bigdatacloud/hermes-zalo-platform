"""Hợp đồng plugin ↔ Hermes THẬT: mọi tên plugin import từ mã Hermes phải có thật trong bản Hermes đang chạy.

Gốc: adapter.py import gateway.status.set_platform_error (hàm không có ở bản Hermes nào) bên trong try/except → ImportError bị nuốt,
nhánh báo Zalo hỏng đăng nhập chưa từng chạy một lần. Test giả (gateway giả) không bắt được loại lỗi này; chỉ Hermes thật bắt được —
và nâng bản Hermes (0.21.6 xoá lớp tương thích plugin) thì đây là chỗ đỏ ĐẦU TIÊN.

Quét mọi file .py của plugin (kể cả import nằm trong hàm / try), import nào trỏ vào gói có trong /opt/hermes → tên đó phải tồn tại.
Thêm: các hàm nội bộ của BasePlatformAdapter mà plugin dựa vào để ghi trạng thái nền tảng.

Chạy (chỉ trong container; ngoài container thì bỏ qua):
  docker exec -u 10000 -w /opt/data/plugins/zalo-user hermes /opt/hermes/.venv/bin/python3 tests/test_hermes_contract.py
"""
import ast
import importlib
import importlib.util
import sys
from pathlib import Path

HERMES = Path("/opt/hermes")
if not (HERMES / "gateway" / "platforms" / "base.py").exists():
    print("SKIP test_hermes_contract: cần Hermes thật (chạy trong container hermes)")
    sys.exit(0)
sys.path.insert(0, str(HERMES))
ROOT = Path(__file__).resolve().parents[1]

dem = {"pass": 0, "fail": 0}


def ok(dk, ten):
    dem["pass" if dk else "fail"] += 1
    print(("PASS " if dk else "FAIL ") + ten)


def cua_hermes(mod: str) -> bool:
    top = mod.split(".")[0]
    return (HERMES / top).is_dir() or (HERMES / f"{top}.py").is_file()


nhap = []   # (file, dòng, module, tên)
# mã dùng Hermes nay nằm cả ở lõi core/ và bộ vận chuyển transports/ (cache_audio_from_url, agent.i18n, gateway.mirror…)
for f in sorted(list(ROOT.glob("*.py")) + list(ROOT.glob("scripts/*.py")) + list(ROOT.glob("core/*.py"))
                + list(ROOT.glob("transports/**/*.py"))):   # mã plugin + script chạy trong container
    for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"), str(f))):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and cua_hermes(node.module):
            nhap += [(f.name, node.lineno, node.module, a.name) for a in node.names]
        elif isinstance(node, ast.Import):
            nhap += [(f.name, node.lineno, a.name, None) for a in node.names if cua_hermes(a.name)]

ok(len(nhap) >= 5 and any(f.startswith("smoke-") for f, *_ in nhap), f"tìm thấy import vào Hermes trong plugin + scripts/ ({len(nhap)})")
ket = []
for ten_file, dong, mod, ten in nhap:
    try:
        m = importlib.import_module(mod)
        co = ten is None or hasattr(m, ten) or importlib.util.find_spec(f"{mod}.{ten}") is not None   # tên có thể là module con
    except Exception as exc:   # noqa: BLE001 — báo đúng chỗ hỏng
        co = False
        ten = f"{ten} ({type(exc).__name__}: {exc})"
    ket.append((co, ten_file, dong, mod, ten))
# Cùng một tên nhập theo hai chỗ (bản mới trước, `except ImportError` chỗ cũ): đạt khi MỘT trong hai có thật.
for co, ten_file, dong, mod, ten in ket:
    hai_cho = any(c and f == ten_file and str(t).split(" ")[0] == str(ten).split(" ")[0] and m != mod and 0 < abs(d - dong) <= 3 for c, f, d, m, t in ket)
    ok(co or hai_cho, f"{ten_file}:{dong} from {mod} import {ten}" + (" (chỗ kia có thật)" if hai_cho and not co else ""))

from gateway.platforms.base import BasePlatformAdapter  # noqa: E402

for ham in ("_write_runtime_status_safe", "_mark_connected", "_set_fatal_error"):
    ok(callable(getattr(BasePlatformAdapter, ham, None)), f"BasePlatformAdapter.{ham} có thật (plugin ghi trạng thái nền tảng qua nó)")

# _write_runtime_status_safe phải đi vào hàm ghi trạng thái của gateway.status với khoá nền tảng của adapter — chặn hàm ghi thật
# (không bao giờ đụng gateway_state.json đang chạy: watchdog đọc file đó, ghi bậy là báo động giả).
# Hermes 0.21 đi qua write_runtime_status (ghi đồng bộ), 0.22 qua publish_runtime_status (xếp hàng cho bộ ghi nền) — chặn mọi
# tên có mặt; hợp đồng thật: đúng MỘT lần gọi, đúng khoá nền tảng, đủ trường plugin gửi.
import gateway.status as gs  # noqa: E402
import inspect  # noqa: E402

TEN_GHI = [t for t in ("publish_runtime_status", "write_runtime_status") if callable(getattr(gs, t, None))]
ok(bool(TEN_GHI), f"gateway.status có hàm ghi trạng thái ({TEN_GHI})")
bat = []
goc = {t: getattr(gs, t) for t in TEN_GHI}
for t in TEN_GHI:
    setattr(gs, t, lambda _t=t, **kw: bat.append((_t, kw)))
try:
    class _A(BasePlatformAdapter):   # lớp con tối thiểu: BasePlatformAdapter là lớp trừu tượng
        connect = disconnect = get_chat_info = send = None

    a = _A.__new__(_A)
    a._runtime_status_platform_key = "zalo-user"
    a._write_runtime_status_safe("fatal", platform_state="fatal", error_code="auth_failed", error_message="thử")
finally:
    for t, f in goc.items():
        setattr(gs, t, f)
ok(len(bat) == 1 and bat[0][1] == {"platform": "zalo-user", "platform_state": "fatal", "error_code": "auth_failed",
                                    "error_message": "thử"},
   f"_write_runtime_status_safe → hàm ghi trạng thái (platform='zalo-user', …) đúng một lần (có {bat})")
# Trường plugin gửi phải nằm trong chữ ký thật của bộ gộp trạng thái — đổi tên trường = trạng thái rơi âm thầm.
ham_gop = getattr(gs, "_prepare_runtime_status_update", None)
if ham_gop is not None:
    ts = inspect.signature(ham_gop).parameters
    ok(all(k in ts for k in ("platform", "platform_state", "error_code", "error_message")),
       "_prepare_runtime_status_update nhận platform / platform_state / error_code / error_message")

# plugin đặt MessageEvent.reply_expected để trợ lý im hợp lệ với tin nhóm không gọi trợ lý. Hermes đổi tên / bỏ trường hay đổi
# nghĩa silence_allowed → plugin gán vào khoảng không, câu "silence marker" lại sinh ra mỗi lần trợ lý im (chỉ còn S-1 chặn) — đỏ ở đây.
import dataclasses  # noqa: E402
from gateway.platforms.event import MessageEvent as _ME  # noqa: E402
ok("reply_expected" in {f.name for f in dataclasses.fields(_ME)}, "MessageEvent có trường reply_expected (S-3)")
try:
    from gateway.response_filters import silence_allowed as _sa
    ok(_sa(None, False) is True and _sa(None, None) is False and _sa(None, True) is False,
       "silence_allowed: reply_expected False → được im; None / True → không (S-3)")
except ImportError as e:
    ok(False, f"gateway.response_filters.silence_allowed không còn ({e}) — xem lại S-3")

# file bị GROUP GUARD chặn → plugin ghi chú phiên qua gateway.mirror.mirror_to_session(platform, chat_id, text,
# source_label=, role=). Hermes đổi chữ ký → ghi chú rơi (chỉ WARNING), trợ lý lại nói đã gửi file — đỏ ở đây.
try:
    from gateway.mirror import mirror_to_session as _mts
    _ts = inspect.signature(_mts).parameters
    ok(list(_ts)[:3] == ["platform", "chat_id", "message_text"] and "role" in _ts and "source_label" in _ts,
       f"gateway.mirror.mirror_to_session(platform, chat_id, message_text, source_label=, role=) (U-19) {list(_ts)}")
except ImportError as e:
    ok(False, f"gateway.mirror.mirror_to_session không còn ({e}) — xem lại U-19")

print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
sys.exit(1 if dem["fail"] else 0)
