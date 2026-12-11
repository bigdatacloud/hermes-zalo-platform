"""MỘT tài khoản Zalo = MỘT kết nối nhận tin — adapter chỉ được tạo ở Hermes home GIỮ tài khoản.

Ca gốc: ai đó bật `plugins.enabled: [zalo-user-platform]` trong config của một profile phụ. Gateway multiplex
quét lại profile đó và gọi tạo adapter `zalo-user` trong phạm vi profile; lần đó trả None chỉ vì plugin chưa được nạp cho phạm vi
ấy — tới lần khởi động lại kế tiếp plugin được nạp → adapter thứ hai + sidecar thứ hai + listener thứ hai trên CÙNG tài khoản →
đá listener của gateway → mất tin (FAILURE-MODES L-*). Chốt chặn: validate_config từ chối khi Hermes home hiện hành (contextvar
profile của Hermes, rồi HERMES_HOME) khác home giữ tài khoản (home có thư mục plugins/ chứa plugin này; đổi bằng
ZALO_USER_OWNER_HOME). Gửi chủ động (standalone sender, listen:false) KHÔNG đi qua validate_config nên không bị ảnh hưởng.

Chạy với Hermes thật (contextvar profile thật) trong container; ngoài container dùng HERMES_HOME:
  docker exec -u 10000 -w /opt/data/plugins/zalo-user hermes /opt/hermes/.venv/bin/python3 tests/test_owner_scope.py
"""
import _modules
import logging
import os
import sys
import tempfile
import types
from pathlib import Path
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin

ROOT = Path(__file__).resolve().parents[1]
HERMES = Path("/opt/hermes")
CO_HERMES = (HERMES / "hermes_constants.py").exists()
if CO_HERMES:
    sys.path.insert(0, str(HERMES))
else:   # ngoài container: dựng tối thiểu các module adapter.py import
    sys.path.insert(0, str(ROOT / "tests"))
    import test_adapter_policy  # noqa: F401,E402  (đăng ký module giả gateway.* / agent.*)
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="zalo-owner-"))
CHU = TMP / "home-goc"
(CHU / "profiles" / "tro-ly-hai").mkdir(parents=True)
(TMP / "cred.json").write_text("{}", encoding="utf-8")
os.environ["ZALO_USER_CRED_PATH"] = str(TMP / "cred.json")
os.environ["ZALO_USER_OWNER_HOME"] = str(CHU)
os.environ["HERMES_HOME"] = str(CHU)
os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH", str(TMP / "turn-policy.json"))
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_owner_scope.json"   # giám sát nhóm: KHÔNG đọc giam-sat.json / nhom-quet.json thật (gán thẳng — container có thể đã đặt biến)
os.environ["ZALO_CHAT_LOG_DB"] = str(TMP / "chat.db")   # gán thẳng — container có thể đã đặt biến trỏ sổ thật

if CO_HERMES:
    from gateway.config import Platform  # noqa: E402
    if "zalo-user" not in Platform._value2member_map_:
        _p = object.__new__(Platform)
        _p._value_, _p._name_ = "zalo-user", "ZALO_USER"
        Platform._value2member_map_["zalo-user"] = _p
        Platform._member_map_["ZALO_USER"] = _p

m = _modules.load("adapter", "zalo_user_adapter_owner_test")

dem = {"pass": 0, "fail": 0}


def ok(dk: bool, mo_ta: str) -> None:
    dem["pass" if dk else "fail"] += 1
    print(("PASS " if dk else "FAIL ") + mo_ta)


class BatLog(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.dong = []

    def emit(self, r):
        self.dong.append(r.getMessage())


def trong_pham_vi(home):
    """Chạy trong phạm vi profile như gateway multiplex (_profile_runtime_scope → set_hermes_home_override)."""
    class _Ctx:
        def __enter__(self):
            if CO_HERMES:
                from hermes_constants import set_hermes_home_override
                self.tok = set_hermes_home_override(str(home))
            else:
                self.cu = os.environ.get("HERMES_HOME")
                os.environ["HERMES_HOME"] = str(home)

        def __exit__(self, *a):
            if CO_HERMES:
                from hermes_constants import reset_hermes_home_override
                reset_hermes_home_override(self.tok)
            else:
                os.environ["HERMES_HOME"] = self.cu
    return _Ctx()


cfg = types.SimpleNamespace(extra={})
bat = BatLog()
logging.getLogger().addHandler(bat)
logging.getLogger().setLevel(logging.DEBUG)

ok(m.validate_config(cfg) is True, "home giữ tài khoản (gốc) → được tạo adapter")

bat.dong.clear()
with trong_pham_vi(CHU / "profiles" / "tro-ly-hai"):
    kq = m.validate_config(cfg)
ok(kq is False, "profile phụ bật plugin → TỪ CHỐI tạo adapter thứ hai")
ok(any("tro-ly-hai" in d and "second Zalo connection" in d for d in bat.dong),
   f"log nói rõ profile nào bị từ chối và vì sao — {bat.dong[-1:] if bat.dong else 'không có log'}")

lien_ket = TMP / "lien-ket-goc"
try:
    lien_ket.symlink_to(CHU, target_is_directory=True)
    with trong_pham_vi(lien_ket):
        ok(m.validate_config(cfg) is True, "cùng home qua đường dẫn liên kết (symlink) vẫn là chủ tài khoản")
except (OSError, NotImplementedError):
    print("SKIP symlink: hệ điều hành không cho tạo liên kết")

khac = TMP / "home-khac"
khac.mkdir()
os.environ["ZALO_USER_OWNER_HOME"] = str(khac)
ok(m.validate_config(cfg) is False, "ZALO_USER_OWNER_HOME trỏ home khác → home gốc cũ không còn là chủ (cấu hình được)")
with trong_pham_vi(khac):
    ok(m.validate_config(cfg) is True, "…và home được khai là chủ thì được tạo adapter")
os.environ.pop("ZALO_USER_OWNER_HOME")
ok(m._zalo_owner_home().resolve() == ROOT.resolve().parent.parent,
   "mặc định: chủ = home có thư mục plugins/ chứa plugin (credentials nằm cạnh plugin)")

print(f"== KẾT QUẢ test_owner_scope: {dem['pass']} PASS / {dem['fail']} FAIL")
sys.exit(1 if dem["fail"] else 0)
