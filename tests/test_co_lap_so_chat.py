"""Canh gác: KHÔNG test nào được ghi vào sổ chat thật.

Gốc: chạy bộ test trong container Hermes → test_adapter_policy.py dựng adapter mà không đặt ZALO_CHAT_LOG_DB → adapter
dùng sổ mặc định /opt/data/workspace/zalo_chat.db (sổ THẬT) → 6 dòng zalo_message_meta + 6 dòng zalo_messages của
nhóm giả 'group-1' / 'owner-1' lọt vào sổ thật. Trên laptop không thấy (đường /opt/data/... không mở được trên Windows).

Luật: mọi test dựng adapter / sổ chat phải ``import _co_lap_so_chat`` TRƯỚC khi nạp mã plugin (tệp đó gán ZALO_CHAT_LOG_DB +
ZALO_CHAT_LOG_FILE vào thư mục tạm, gán thẳng — container có thể đã đặt biến).

Ba lớp canh:
  1. trong tiến trình: sau khi nạp adapter qua đường của test thật, sổ mặc định adapter phân giải phải nằm trong thư mục tạm;
  2. chạy THẬT từng tệp test như script (cách container chạy — container không có pytest) với ZALO_CHAT_LOG_DB / ZALO_CHAT_LOG_FILE trỏ
     vào sổ BẪY ngoài thư mục tạm của test (giả lập container đặt biến trỏ sổ thật): sổ bẫy không được sinh ra;
  3. tệp test nào nạp adapter.py / bot_adapter.py / zalo_chat_log.py / __init__.py phải import _co_lap_so_chat trước dòng nạp (lớp 2
     không chạy được hàm test kiểu pytest khi chạy như script).

Chạy: ``python tests/test_co_lap_so_chat.py`` hoặc ``python -m pytest tests/test_co_lap_so_chat.py -q``.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path.insert(0, str(TESTS))

TEN_TEP_NAY = Path(__file__).name
# mã plugin mà khi nạp có thể mở sổ chat (adapter của kênh — transports/<kênh>/adapter.py, shim adapter.py / chat_noibo_adapter.py —,
# qua __init__.py, bot_adapter.py dùng chung khuôn, hoặc lớp sổ):
# nạp bằng tên logic của tests/_modules.py (adapter, bot_adapter, chat_log, package), bằng spec_from_file_location tự ghép đường, hoặc import phẳng
_NAP_PLUGIN = re.compile(
    r"""_modules\.(?:load|spec)\(\s*["'](?:adapter|bot_adapter|chat_log|package)["']"""
    r"""|spec_from_file_location\([^)]*?(?:["'](?:adapter|bot_adapter|zalo_chat_log|chat_log|__init__)\.py["'])"""
    r"""|^\s*(?:import|from)\s+(?:adapter|bot_adapter|zalo_chat_log|features\.chat_log|chat_noibo_adapter|core\.adapter|transports\.\w+\.adapter)\b"""
    r"""|^\s*from\s+(?:core|transports\.\w+)\s+import\s+adapter\b"""
    r"""|^\s*from\s+features\s+import\s+(?:[\w ,]*,\s*)?chat_log\b""",   # sổ chat dời sang features/chat_log.py
    re.M | re.S,
)
_IMPORT_CO_LAP = re.compile(r"^\s*import\s+_co_lap_so_chat\b", re.M)
HAN_MOI_TEP_S = 600


def _trong(con: Path, cha: Path) -> bool:
    try:
        con.resolve().relative_to(cha.resolve())
        return True
    except ValueError:
        return False


def test_lop1_so_mac_dinh_nam_trong_thu_muc_tam():
    """Nạp adapter đúng đường các test dùng (test_send_outbox) → sổ mặc định + tệp luật nằm trong thư mục tạm của _co_lap_so_chat."""
    import _co_lap_so_chat as co_lap
    from test_send_outbox import module   # nạp adapter.py với gateway giả

    tam = Path(tempfile.gettempdir())
    so = Path(module._chat_log_db_mac_dinh())
    assert _trong(co_lap.THU_MUC, tam), co_lap.THU_MUC
    assert _trong(so, co_lap.THU_MUC), f"sổ chat mặc định của test ở ngoài thư mục tạm: {so}"
    assert _trong(Path(os.environ["ZALO_CHAT_LOG_FILE"]), co_lap.THU_MUC), os.environ["ZALO_CHAT_LOG_FILE"]


def _tep_test() -> list:
    return sorted(p for p in TESTS.glob("test_*.py") if p.name != TEN_TEP_NAY)


def _chay_voi_so_bay(tep: Path, goc_bay: Path) -> tuple:
    bay = goc_bay / tep.stem
    bay.mkdir()
    luat = bay / "chat-log.json"
    luat.write_text(json.dumps({"phien_ban": 1, "nhom": {}}), encoding="utf-8")   # mọi chat → sổ mặc định = sổ bẫy
    env = dict(os.environ, ZALO_CHAT_LOG_DB=str(bay / "zalo_chat.db"), ZALO_CHAT_LOG_FILE=str(luat), PYTHONIOENCODING="utf-8")
    try:
        r = subprocess.run([sys.executable, str(tep)], cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=HAN_MOI_TEP_S)
        ma = r.returncode
    except subprocess.TimeoutExpired:
        ma = "het-gio"
    sinh = sorted(p.name for p in bay.iterdir() if p.name.startswith("zalo_chat.db"))
    return tep.name, ma, sinh


def test_lop2_chay_that_khong_test_nao_ghi_so_bay():
    """Mã thoát của từng tệp KHÔNG xét ở đây (test_sidecar_lifecycle đỏ sẵn trên Windows) — chỉ xét sổ bẫy có bị tạo hay không."""
    with tempfile.TemporaryDirectory(prefix="zalo-so-bay-") as d:
        goc = Path(d)
        with ThreadPoolExecutor(max_workers=max(2, min(8, os.cpu_count() or 2))) as ex:
            kq = list(ex.map(lambda t: _chay_voi_so_bay(t, goc), _tep_test()))
    lot = [(ten, ma, sinh) for ten, ma, sinh in kq if sinh]
    assert not lot, "test ghi vào sổ chat ngoài thư mục tạm (sổ bẫy bị tạo): " + "; ".join(
        f"{ten} (mã thoát {ma}): {', '.join(sinh)}" for ten, ma, sinh in lot)


def test_lop3_tep_nap_plugin_deu_import_co_lap_truoc():
    thieu = []
    for tep in _tep_test():
        src = tep.read_text(encoding="utf-8")
        nap = _NAP_PLUGIN.search(src)
        if not nap:
            continue
        imp = _IMPORT_CO_LAP.search(src)
        if not imp or imp.start() > nap.start():
            thieu.append(tep.name)
    assert not thieu, "tệp test nạp mã plugin mà không import _co_lap_so_chat trước: " + ", ".join(thieu)


if __name__ == "__main__":
    loi = 0
    for ten, ham in list(globals().items()):
        if ten.startswith("test_") and callable(ham):
            try:
                ham()
                print("PASS", ten)
            except Exception as exc:   # noqa: BLE001 — in đủ để biết tệp nào
                loi += 1
                print("FAIL", ten, "-", exc)
    sys.exit(1 if loi else 0)
