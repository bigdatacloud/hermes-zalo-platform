"""Sổ chat TÁCH THEO KHÁCH (chat-log.json).

Một gateway phục vụ nhiều doanh nghiệp: tin của nhóm khách phải vào sổ RIÊNG của khách (hoặc không ghi sổ nào), KHÔNG được lọt vào
sổ chung. Cấu hình nằm ở tệp ``chat-log.json`` cạnh plugin (``ZALO_CHAT_LOG_FILE``):
    {"phien_ban": 1, "nhom": {"<chat_id>": {"db": "<đường dẫn tuyệt đối>" | null}}}

Hai cách chạy (cùng một tệp):
  pytest:  python -m pytest tests/test_chat_log_tenant.py -q            (dùng fixture tmp_path)
  script:  python tests/test_chat_log_tenant.py                          (như mọi test khác của repo — container Hermes KHÔNG có pytest,
           scripts/chay-toan-bo-test.sh chạy từng tệp bằng python; thiếu khối __main__ thì tệp này chạy "xanh" mà không kiểm gì)

Chỉ dùng thư mục tạm; không đụng sổ chat thật.
"""
import asyncio
import contextlib
import _modules
import json
import logging
import os
import sqlite3
import sys
import tempfile
import time
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin


# ---- gateway giả (cùng khuôn tests/test_send_outbox.py; KHÔNG import tệp đó vì nó chạy cả bộ test lúc import) ----------------------
@dataclass
class _DummySendResult:
    success: bool
    message_id: Optional[str] = None
    error: Optional[str] = None


class _DummyBase:
    pass


class _DummyPlatform:
    def __new__(cls, value):
        return value


class _DummyEvent:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


_secret_scope = types.ModuleType("agent.secret_scope")
_secret_scope.UnscopedSecretError = RuntimeError
_secret_scope.get_secret = lambda name, default=None: default
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules["agent.secret_scope"] = _secret_scope
_base = types.ModuleType("gateway.platforms.base")
_base.BasePlatformAdapter = _DummyBase
_base.SendResult = _DummySendResult
_base.MessageEvent = _DummyEvent
_base.MessageType = types.SimpleNamespace(TEXT="text")
sys.modules.setdefault("gateway", types.ModuleType("gateway"))
sys.modules.setdefault("gateway.platforms", types.ModuleType("gateway.platforms"))
sys.modules["gateway.platforms.base"] = _base
_config = types.ModuleType("gateway.config")
_config.Platform = _DummyPlatform
sys.modules["gateway.config"] = _config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH",   # KHÔNG ghi sổ chính sách lượt thật
                      str(Path(tempfile.gettempdir()) / "zalo-turn-policy-test_chat_log_tenant.json"))
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_chat_log_tenant.json"   # giám sát nhóm: KHÔNG đọc giam-sat.json / nhom-quet.json thật (gán thẳng — container có thể đã đặt biến)
module = _modules.load("adapter", "zalo_user_adapter_chat_log_tenant_test")

# id giả — KHÔNG phải nhóm thật
NHOM_A = "100000000000000001"   # nhóm của khách (có sổ riêng)
NHOM_B = "100000000000000002"   # nhóm nội bộ (sổ mặc định)
NHOM_C = "100000000000000003"
NHOM_D = "100000000000000004"
DM = "100000000000000009"
BIEN_MOI_TRUONG = ("ZALO_CHAT_LOG_FILE", "ZALO_CHAT_LOG_DB")
_GIO = [time.time_ns()]


# ---- đồ phụ -------------------------------------------------------------------------------------------------------------------
class _Cap(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.rows = []

    def emit(self, record):
        self.rows.append((record.levelno, record.getMessage()))

    def canh_bao(self, chua=""):
        return [m for lv, m in self.rows if lv >= logging.WARNING and chua in m]


def ghi_tep(duong, noi_dung):
    """Ghi tệp cấu hình; dict → JSON, str → nguyên văn (thử tệp hỏng). mtime tăng 1 giây mỗi lần: hệ thống tệp thô không phân biệt hai lần
    ghi sát nhau, mà bộ nạp so mtime + cỡ."""
    Path(duong).write_text(noi_dung if isinstance(noi_dung, str) else json.dumps(noi_dung), encoding="utf-8")
    _GIO[0] += 1_000_000_000
    os.utime(duong, ns=(_GIO[0], _GIO[0]))


def luat_tu(bang):
    """{chat_id: đường db | None} → nội dung chat-log.json hợp lệ."""
    return {"phien_ban": 1, "nhom": {cid: {"db": db} for cid, db in bang.items()}}


@contextlib.contextmanager
def moi_truong(tmp_path, cau_hinh=None, retention=None, bien_tep=True):
    """Đặt sổ mặc định + tệp luật trong tmp_path. cau_hinh: None = không có tệp; dict / str = nội dung tệp. bien_tep=True: đặt
    ZALO_CHAT_LOG_FILE TƯỜNG MINH trỏ vào tmp_path/chat-log.json (như Task 9 sẽ đặt trong .env); False: bỏ biến, tệp mặc định cạnh
    plugin (PLUGIN_DIR được trỏ vào tmp_path để máy dev có chat-log.json thật cũng không lẫn vào test). Trả về một object có
    .a (adapter), .mac_dinh (đường sổ mặc định), .tep (đường tệp luật), .cap (log bắt WARNING)."""
    tmp_path = Path(tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)
    cu = {k: os.environ.get(k) for k in BIEN_MOI_TRUONG}
    cu_ngay = module.CHAT_LOG_RETENTION_DAYS
    cu_plugin_dir = module.PLUGIN_DIR
    ctx = types.SimpleNamespace(mac_dinh=tmp_path / "mac-dinh" / "zalo_chat.db", tep=tmp_path / "chat-log.json", cap=_Cap())
    os.environ["ZALO_CHAT_LOG_DB"] = str(ctx.mac_dinh)
    module.PLUGIN_DIR = tmp_path
    if bien_tep:
        os.environ["ZALO_CHAT_LOG_FILE"] = str(ctx.tep)
    else:
        os.environ.pop("ZALO_CHAT_LOG_FILE", None)
    if cau_hinh is not None:
        ghi_tep(ctx.tep, cau_hinh)
    if retention is not None:
        module.CHAT_LOG_RETENTION_DAYS = retention
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids = {NHOM_A, NHOM_B, NHOM_C, NHOM_D}
    a._direct_chat_ids = {DM}
    a.self_listen = False
    a._chat_log = None
    a._running = True
    ctx.a = a
    module._core._CHAT_LOG_PURGE_OWNER = None   # mỗi môi trường = một tiến trình mới: khoá dọn sổ chưa ai giữ
    module.logger.addHandler(ctx.cap)
    try:
        yield ctx
    finally:
        module.logger.removeHandler(ctx.cap)
        pool = a.__dict__.pop("_chat_log_pool", None)
        if pool is not None:
            pool.shutdown(wait=True)
        module.CHAT_LOG_RETENTION_DAYS = cu_ngay
        module.PLUGIN_DIR = cu_plugin_dir
        for k, v in cu.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def tin(chat, mid, text="xin chào cả nhóm", loai="group", ts=None, sender="200000000000000001"):
    return {"chat_id": chat, "chat_type": loai, "message_id": mid, "text": text, "sender_id": sender,
            "ts": int(ts if ts is not None else time.time() * 1000)}


def so_dong(db, bang="zalo_messages", group_id=None):
    """Số dòng trong sổ; None nếu sổ chưa có (chưa từng được tạo)."""
    if not Path(db).exists():
        return None
    c = sqlite3.connect(str(db))
    try:
        if group_id is None:
            return c.execute(f"SELECT COUNT(*) FROM {bang}").fetchone()[0]
        return c.execute(f"SELECT COUNT(*) FROM {bang} WHERE group_id = ?", (group_id,)).fetchone()[0]
    finally:
        c.close()


def ma_tin(db):
    if not Path(db).exists():
        return set()
    c = sqlite3.connect(str(db))
    try:
        return {r[0] for r in c.execute("SELECT msg_id FROM zalo_messages")}
    finally:
        c.close()


# ---- 9 test theo đặc tả ---------------------------------------------------------------------------------------------------------
def test_khong_co_tep_giu_hanh_vi_cu(tmp_path):
    """Không có chat-log.json (ZALO_CHAT_LOG_FILE KHÔNG đặt, tệp mặc định cạnh plugin không có) → mọi chat (nhóm + DM) vào sổ mặc định như
    trước, không sinh sổ nào khác. (Biến ĐẶT tường minh mà tệp không có = hỏng: test_bien_tep_dat_tuong_minh_ma_tep_khong_co_chan_het.)"""
    with moi_truong(tmp_path, cau_hinh=None, bien_tep=False) as c:
        assert not c.tep.exists() and "ZALO_CHAT_LOG_FILE" not in os.environ
        for mid, chat, loai in (("m1", NHOM_A, "group"), ("m2", NHOM_B, "group"), ("m3", DM, "dm")):
            c.a._chat_log_write(tin(chat, mid, loai=loai))
        assert ma_tin(c.mac_dinh) == {"m1", "m2", "m3"}
        assert [p.name for p in Path(tmp_path).rglob("*.db")] == ["zalo_chat.db"], "không được sinh sổ nào khác"
        assert not c.a.__dict__.get("_chat_log_sinks"), "không có tệp thì không có sổ riêng nào được mở"
        assert not c.cap.canh_bao(), c.cap.rows


def test_nhom_khai_db_rieng_chi_vao_db_rieng(tmp_path):
    """Tin nhóm khách chỉ có ở sổ riêng; tin nhóm khác chỉ ở sổ mặc định; việc trích từ tin cũng theo sổ của nhóm."""
    rieng = tmp_path / "khach" / "zalo_chat.db"
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(rieng)})) as c:
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        c.a._chat_log_write(tin(NHOM_A, "a2", text="anh Tú phải hoàn thành báo cáo trước ngày 30/10 nhé"))
        c.a._chat_log_write(tin(NHOM_B, "b1"))
        assert ma_tin(rieng) == {"a1", "a2"}, ma_tin(rieng)
        assert ma_tin(c.mac_dinh) == {"b1"}, ma_tin(c.mac_dinh)
        assert so_dong(c.mac_dinh, group_id=NHOM_A) == 0 and so_dong(rieng, group_id=NHOM_B) == 0
        assert so_dong(rieng, "zalo_tasks") == 1 and so_dong(c.mac_dinh, "zalo_tasks") == 0, "việc trích ra cũng nằm ở sổ của nhóm"


def test_db_null_khong_ghi_o_dau_ca(tmp_path):
    """db: null → tin của nhóm đó không vào sổ nào (kể cả sổ mặc định); nhóm khác không bị ảnh hưởng."""
    with moi_truong(tmp_path, luat_tu({NHOM_A: None})) as c:
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        c.a._chat_log_write(tin(NHOM_B, "b1"))
        assert ma_tin(c.mac_dinh) == {"b1"}, ma_tin(c.mac_dinh)
        assert [p.name for p in Path(tmp_path).rglob("*.db")] == ["zalo_chat.db"], "db null thì không sinh sổ nào"
        assert not c.cap.canh_bao(), c.cap.rows


def test_dm_van_vao_so_mac_dinh(tmp_path):
    """Chat riêng (DM) không khai trong tệp → vẫn vào sổ mặc định dù tệp có luật cho nhóm khách."""
    rieng = tmp_path / "khach" / "zalo_chat.db"
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(rieng)})) as c:
        c.a._chat_log_write(tin(DM, "d1", loai="dm"))
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        assert ma_tin(c.mac_dinh) == {"d1"} and ma_tin(rieng) == {"a1"}


def test_dm_lo_khai_trong_tep_van_vao_so_mac_dinh(tmp_path):
    """Đặc tả: 'mọi DM → sổ mặc định'. DM lỡ nằm trong chat-log.json (gõ nhầm id) KHÔNG được đưa tin riêng của chủ vào sổ của khách — kể cả
    khi khai db: null. Tệp hỏng từ đầu thì DM vẫn bị chặn như mọi chat."""
    rieng = tmp_path / "khach" / "z.db"
    with moi_truong(tmp_path, luat_tu({DM: str(rieng), NHOM_A: None})) as c:
        c.a._chat_log_write(tin(DM, "d1", loai="dm"))
        ghi_tep(c.tep, luat_tu({DM: None}))
        c.a._chat_log_write(tin(DM, "d2", loai="dm"))
        assert ma_tin(c.mac_dinh) == {"d1", "d2"} and not rieng.exists(), (ma_tin(c.mac_dinh), rieng.exists())
        ghi_tep(c.tep, luat_tu({DM: str(rieng)}))
        c.a._chat_log_write(tin(NHOM_B, "b1"))                       # nhóm không khai vẫn về sổ mặc định
        assert ma_tin(c.mac_dinh) == {"d1", "d2", "b1"}


def test_tep_hong_luc_khoi_dong_khong_ghi_so_chat_nao(tmp_path):
    """Tệp có mà không đọc được ngay từ đầu → KHÔNG ghi sổ nào (nhóm, DM, nhóm không khai) — thà mất log còn hơn tin khách vào sổ chung."""
    with moi_truong(tmp_path, "{ không phải json", retention=30) as c:
        for mid, chat, loai in (("a1", NHOM_A, "group"), ("b1", NHOM_B, "group"), ("d1", DM, "dm")):
            c.a._chat_log_write(tin(chat, mid, loai=loai))
        assert ma_tin(c.mac_dinh) == set(), ma_tin(c.mac_dinh)
        assert [p.name for p in Path(tmp_path).rglob("*.db")] == [], "không sinh sổ nào"
        assert len(c.cap.canh_bao("chat-log.json")) == 1, c.cap.rows
        # bước DỌN cũng không được tạo sổ mặc định ở trạng thái chặn (mở = CREATE TABLE + đổi journal mode trên tệp)
        assert c.a._maybe_purge_chat_log(now=1_000_000) is True
        c.a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
        assert [p.name for p in Path(tmp_path).rglob("*.db")] == [] and not c.mac_dinh.parent.exists(), "dọn sổ tạo ra sổ ở trạng thái chặn"
    with moi_truong(tmp_path, {"phien_ban": 2, "nhom": {}}) as c:   # sai phien_ban = hỏng
        c.a._chat_log_write(tin(NHOM_B, "b1"))
        assert ma_tin(c.mac_dinh) == set() and c.cap.canh_bao("phien_ban")


def test_sua_hong_sau_khi_nap_giu_luat_cu(tmp_path):
    """Đã nạp tốt rồi mới sửa hỏng → giữ luật đã nạp (tin khách VẪN vào sổ riêng), có WARNING; sửa lại đúng thì nạp tiếp."""
    rieng = tmp_path / "khach" / "zalo_chat.db"
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(rieng)})) as c:
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        ghi_tep(c.tep, "{ sửa dở")
        c.a._chat_log_write(tin(NHOM_A, "a2"))
        c.a._chat_log_write(tin(NHOM_B, "b1"))
        assert ma_tin(rieng) == {"a1", "a2"} and ma_tin(c.mac_dinh) == {"b1"}, (ma_tin(rieng), ma_tin(c.mac_dinh))
        assert len(c.cap.canh_bao("giữ luật")) == 1, c.cap.rows
        ghi_tep(c.tep, luat_tu({NHOM_A: None}))   # sửa lại đúng → nạp luật mới
        c.a._chat_log_write(tin(NHOM_A, "a3"))
        assert ma_tin(rieng) == {"a1", "a2"} and "a3" not in ma_tin(c.mac_dinh)


def test_doi_tep_hop_le_tu_nap_lai(tmp_path):
    """Đổi tệp hợp lệ (mtime đổi) → tự nạp lại, không cần khởi động lại."""
    s1, s2 = tmp_path / "khach1" / "z.db", tmp_path / "khach2" / "z.db"
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(s1)})) as c:
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        ghi_tep(c.tep, luat_tu({NHOM_A: str(s2), NHOM_C: None}))
        c.a._chat_log_write(tin(NHOM_A, "a2"))
        c.a._chat_log_write(tin(NHOM_C, "c1"))
        c.a._chat_log_write(tin(NHOM_B, "b1"))
        assert ma_tin(s1) == {"a1"} and ma_tin(s2) == {"a2"} and ma_tin(c.mac_dinh) == {"b1"}, (ma_tin(s1), ma_tin(s2), ma_tin(c.mac_dinh))
        ghi_tep(c.tep, {"phien_ban": 1, "nhom": {}})   # bỏ hết luật → mọi chat về sổ mặc định
        c.a._chat_log_write(tin(NHOM_A, "a3"))
        assert ma_tin(c.mac_dinh) == {"b1", "a3"}


def test_hai_nhom_cung_db_dung_chung_mot_ket_noi(tmp_path):
    """Hai nhóm khai CÙNG một đường dẫn (kể cả viết khác nhau: có '..', '.') → MỘT đối tượng ChatLog, dùng lại cho mọi tin."""
    dung = tmp_path / "khach" / "z.db"
    khac_cach_viet = str(tmp_path / "khach" / "x" / ".." / "." / "z.db")
    mo = []
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(dung), NHOM_C: khac_cach_viet})) as c:
        goc = c.a._new_chat_log
        c.a._new_chat_log = lambda duong: (mo.append(duong), goc(duong))[1]
        for k in range(3):
            c.a._chat_log_write(tin(NHOM_A, f"a{k}"))
            c.a._chat_log_write(tin(NHOM_C, f"c{k}"))
        assert len(mo) == 1, f"mở {len(mo)} lần — mỗi đường dẫn khác nhau chỉ MỘT đối tượng: {mo}"
        assert len(c.a._chat_log_sinks) == 1, c.a._chat_log_sinks
        assert ma_tin(dung) == {f"a{k}" for k in range(3)} | {f"c{k}" for k in range(3)}
        assert ma_tin(c.mac_dinh) == set()


def test_don_so_ap_dung_cho_moi_so(tmp_path):
    """CHAT_LOG_RETENTION_DAYS = 30: dọn sổ mặc định + MỌI sổ riêng ĐÃ MỞ. Sổ khai trong tệp mà chưa mở (nhóm chưa có tin nào kể từ lúc
    khởi động) thì KHÔNG bị mở / tạo / đụng — mở một tệp SQLite lạ là CREATE TABLE IF NOT EXISTS + đổi journal mode (db cấu hình nhầm
    vào tệp khác sẽ bị sửa)."""
    rieng, rieng_chua_mo, rieng_chua_co = tmp_path / "khach" / "z.db", tmp_path / "khach2" / "z.db", tmp_path / "khach3" / "z.db"
    cu_ms = (time.time() - 40 * 86400) * 1000
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(rieng), NHOM_C: str(rieng_chua_mo), NHOM_D: str(rieng_chua_co)}), retention=30) as c:
        for chat, mid, ts in ((NHOM_A, "a-cu", cu_ms), (NHOM_A, "a-moi", None), (NHOM_B, "b-cu", cu_ms), (NHOM_B, "b-moi", None)):
            c.a._chat_log_write(tin(chat, mid, ts=ts))
        # sổ của NHOM_C đã có tin cũ từ trước, nhưng gateway mới khởi động nên chưa có tin nào của nhóm này để mở sổ
        m_log = _modules.load("chat_log", "zalo_chat_log_t")
        m_log.ChatLog(str(rieng_chua_mo)).log_message(tin(NHOM_C, "c-cu", ts=cu_ms))
        assert ma_tin(rieng_chua_mo) == {"c-cu"}
        assert c.a._maybe_purge_chat_log(now=1_000_000) is True
        c.a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
        assert ma_tin(rieng) == {"a-moi"}, ma_tin(rieng)
        assert ma_tin(c.mac_dinh) == {"b-moi"}, ma_tin(c.mac_dinh)
        assert ma_tin(rieng_chua_mo) == {"c-cu"}, "sổ riêng CHƯA MỞ không được đụng tới (kể cả khi đã có trên đĩa)"
        assert not rieng_chua_co.parent.exists(), "dọn sổ không được tạo sổ / thư mục mới cho nhóm chưa có tin"
        assert len(c.a._chat_log_sinks) == 1, "dọn sổ không được mở thêm sổ riêng nào"


# ---- thêm: các cạnh dễ lọt tin khách vào sổ chung ------------------------------------------------------------------------------
def test_tep_sai_luoc_do_deu_bi_tu_choi(tmp_path):
    """Mọi kiểu sai lược đồ = hỏng → không ghi sổ nào (không tự đoán ý người sửa)."""
    rieng = str(tmp_path / "khach" / "z.db")
    xau = [
        {"phien_ban": "1", "nhom": {}},                                  # sai kiểu
        {"phien_ban": True, "nhom": {}},                                 # True == 1 trong Python
        {"phien_ban": 1.5, "nhom": {}},
        {"nhom": {}},                                                    # thiếu phien_ban
        [1, 2, 3],                                                       # không phải object
        {"phien_ban": 1, "nhom": [NHOM_A]},                              # nhom phải là object
        {"phien_ban": 1, "nhom": None},
        {"phien_ban": 1},                                                # thiếu khoá nhom → trước đây coi là "không luật nào", mọi khách vào sổ chung
        {"phien_ban": 1, "nhóm": {NHOM_A: {"db": rieng}}},               # gõ sai khoá nhom (có dấu)
        {"phien_ban": 1, "group": {NHOM_A: {"db": rieng}}},
        {"phien_ban": 1, "Nhom": {NHOM_A: {"db": rieng}}},
        {"phien_ban": 1, "nhom": {}, "nhom_khach": {NHOM_A: {"db": rieng}}},   # khoá lạ cấp trên cùng (chỉ phien_ban, nhom, _…)
        {"phien_ban": 1, "nhom": {"group:" + NHOM_A: {"db": rieng}}},    # khoá không phải mã số → gõ nhầm sẽ lọt sổ chung
        {"phien_ban": 1, "nhom": {" " + NHOM_A: {"db": rieng}}},
        {"phien_ban": 1, "nhom": {NHOM_A: {}}},                          # thiếu db (gõ nhầm 'bd') → không âm thầm về sổ mặc định
        {"phien_ban": 1, "nhom": {NHOM_A: {"bd": rieng}}},
        {"phien_ban": 1, "nhom": {NHOM_A: rieng}},                       # thiếu lớp {"db": …}
        {"phien_ban": 1, "nhom": {NHOM_A: {"db": "khach/z.db"}}},        # đường dẫn tương đối
        {"phien_ban": 1, "nhom": {NHOM_A: {"db": ""}}},
        {"phien_ban": 1, "nhom": {NHOM_A: {"db": 5}}},
        '{"phien_ban": 1, "nhom": {"%s": {"db": null}, "%s": {"db": "%s"}}}' % (NHOM_A, NHOM_A, rieng.replace("\\", "\\\\")),   # khoá trùng
    ]
    for k, noi_dung in enumerate(xau):
        with moi_truong(tmp_path / f"t{k}", noi_dung) as c:
            c.a._chat_log_write(tin(NHOM_A, "a1"))
            c.a._chat_log_write(tin(NHOM_B, "b1"))
            assert ma_tin(c.mac_dinh) == set() and not list(Path(tmp_path / f"t{k}").rglob("*.db")), f"ca {k} {noi_dung!r}: vẫn ghi sổ"
            assert c.cap.canh_bao("chat-log.json"), f"ca {k} {noi_dung!r}: thiếu WARNING"


def test_tep_mau_dung_luoc_do(tmp_path):
    """chat-log.json.mau (ví dụ trong repo, id giả) phải nạp được — mẫu lệch lược đồ là mẫu hại người copy."""
    with moi_truong(tmp_path) as c:
        os.environ["ZALO_CHAT_LOG_FILE"] = str(ROOT / "chat-log.json.mau")
        r = c.a._chat_log_router()
        s1, s2, s3 = (r.sink_for(x) for x in ("100000000000000001", "100000000000000002", "100000000000000003"))
        assert isinstance(s1, str) and s1 == s2 and s1.endswith("zalo_chat.db") and s3 is None, (s1, s2, s3)
        assert r.sink_for("100000000000000077") is module._DEFAULT_SINK and not r.blocked and not c.cap.canh_bao(), c.cap.rows


def test_chat_id_so_nguyen_van_khop_khoa_chuoi(tmp_path):
    """JSON chỉ có khoá chuỗi; chat_id của tin có thể là số nguyên → vẫn khớp (nếu lệch, tin khách rơi vào sổ chung)."""
    rieng = tmp_path / "khach" / "z.db"
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(rieng)})) as c:
        c.a._chat_log_write(tin(int(NHOM_A), "a1"))
        assert ma_tin(rieng) == {"a1"} and ma_tin(c.mac_dinh) == set()


def test_canh_bao_hong_toi_da_moi_10_phut(tmp_path):
    """Tệp hỏng kéo dài: tin đến liên tục chỉ sinh MỘT WARNING mỗi 10 phút (không ngập log)."""
    with moi_truong(tmp_path, "###") as c:
        gio = [1000.0]
        c.a._chat_log_router().clock = lambda: gio[0]
        for k in range(20):
            c.a._chat_log_write(tin(NHOM_B, f"b{k}"))
        assert len(c.cap.canh_bao("chat-log.json")) == 1, c.cap.rows
        gio[0] += 599
        c.a._chat_log_write(tin(NHOM_B, "b-x"))
        assert len(c.cap.canh_bao("chat-log.json")) == 1
        gio[0] += 2
        c.a._chat_log_write(tin(NHOM_B, "b-y"))
        assert len(c.cap.canh_bao("chat-log.json")) == 2, c.cap.rows
        assert ma_tin(c.mac_dinh) == set()


def test_so_rieng_khong_mo_duoc_khong_roi_ve_so_mac_dinh(tmp_path):
    """Sổ riêng của khách không mở được (đường dẫn nằm dưới một TỆP) → bỏ tin đó + WARNING, tuyệt đối không ghi nhầm vào sổ chung;
    thử lại sau 10 phút chứ không thử cho từng tin."""
    chan = tmp_path / "la-mot-tep"
    chan.write_text("x")
    hong = str(chan / "con" / "z.db")
    with moi_truong(tmp_path, luat_tu({NHOM_A: hong})) as c:
        mo = []
        goc = c.a._new_chat_log
        c.a._new_chat_log = lambda duong: (mo.append(duong), goc(duong))[1]
        for k in range(5):
            c.a._chat_log_write(tin(NHOM_A, f"a{k}"))
        c.a._chat_log_write(tin(NHOM_B, "b1"))
        assert ma_tin(c.mac_dinh) == {"b1"}, ma_tin(c.mac_dinh)
        thu = [d for d in mo if os.path.normpath(d) == os.path.normpath(hong)]
        assert len(thu) == 1, f"phải thử mở sổ hỏng 1 lần rồi nghỉ (thử {len(thu)} lần)"
        assert c.cap.canh_bao("sổ chat"), c.cap.rows


def test_db_trung_so_mac_dinh_dung_chung_doi_tuong(tmp_path):
    """Nhóm khai db TRÙNG sổ mặc định → dùng đúng đối tượng sổ mặc định (không mở đối tượng thứ hai trên cùng một tệp)."""
    with moi_truong(tmp_path) as c:
        ghi_tep(c.tep, luat_tu({NHOM_A: str(c.mac_dinh)}))
        os.environ["ZALO_CHAT_LOG_DB"] = os.sep.join([str(c.mac_dinh.parent), "x", "..", "zalo_chat.db"])   # cùng tệp, viết khác
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        c.a._chat_log_write(tin(NHOM_B, "b1"))
        assert ma_tin(c.mac_dinh) == {"a1", "b1"} and not c.a.__dict__.get("_chat_log_sinks"), c.a.__dict__.get("_chat_log_sinks")


def test_xoa_tep_sau_khi_nap_van_giu_luat_cu(tmp_path):
    """Tệp bị XOÁ sau khi đã nạp tốt (xoá nhầm / deploy xoá-rồi-tạo) → KHÔNG quay về sổ mặc định: giữ luật đã nạp, WARNING nhắc mỗi 10 phút;
    tệp trở lại (nội dung mới) thì nạp lại và hết cảnh báo."""
    rieng = tmp_path / "khach" / "z.db"
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(rieng)})) as c:
        gio = [1000.0]
        c.a._chat_log_router().clock = lambda: gio[0]
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        c.tep.unlink()
        c.a._chat_log_write(tin(NHOM_A, "a2"))
        c.a._chat_log_write(tin(NHOM_B, "b1"))
        assert ma_tin(rieng) == {"a1", "a2"} and ma_tin(c.mac_dinh) == {"b1"}, (ma_tin(rieng), ma_tin(c.mac_dinh))
        assert len(c.cap.canh_bao("biến mất")) == 1, c.cap.rows
        gio[0] += 601
        c.a._chat_log_write(tin(NHOM_A, "a3"))
        assert len(c.cap.canh_bao("biến mất")) == 2 and ma_tin(rieng) == {"a1", "a2", "a3"}, c.cap.rows   # nhắc lại sau 10 phút
        ghi_tep(c.tep, luat_tu({NHOM_A: None}))                      # tệp trở lại với luật mới
        gio[0] += 601
        c.a._chat_log_write(tin(NHOM_A, "a4"))
        c.a._chat_log_write(tin(NHOM_B, "b2"))
        assert ma_tin(rieng) == {"a1", "a2", "a3"} and ma_tin(c.mac_dinh) == {"b1", "b2"}, "luật mới (db null) phải có hiệu lực"
        assert len(c.cap.canh_bao("biến mất")) == 2 and len(c.cap.canh_bao()) == 2, "tệp đã trở lại thì hết cảnh báo"


def test_bien_tep_dat_tuong_minh_ma_tep_khong_co_chan_het(tmp_path):
    """ZALO_CHAT_LOG_FILE ĐẶT tường minh mà tệp không có (xoá tệp rồi restart gateway) = HỎNG → không ghi sổ chat nào + WARNING mỗi 10 phút,
    kể cả bước dọn không tạo sổ. Chỉ khi biến KHÔNG đặt (đường mặc định cạnh plugin) thì 'không tệp = hành vi cũ'
    (test_khong_co_tep_giu_hanh_vi_cu)."""
    with moi_truong(tmp_path, cau_hinh=None, bien_tep=True, retention=30) as c:
        assert not c.tep.exists() and os.environ.get("ZALO_CHAT_LOG_FILE") == str(c.tep)
        gio = [1000.0]
        c.a._chat_log_router().clock = lambda: gio[0]
        for mid, chat, loai in (("a1", NHOM_A, "group"), ("b1", NHOM_B, "group"), ("d1", DM, "dm")):
            c.a._chat_log_write(tin(chat, mid, loai=loai))
        assert c.a._maybe_purge_chat_log(now=1_000_000) is True
        c.a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
        assert [p.name for p in Path(tmp_path).rglob("*.db")] == [] and not c.mac_dinh.parent.exists(), "không được sinh sổ nào"
        assert len(c.cap.canh_bao("chat-log.json")) == 1, c.cap.rows
        gio[0] += 601
        c.a._chat_log_write(tin(NHOM_B, "b2"))
        assert len(c.cap.canh_bao("chat-log.json")) == 2, c.cap.rows
        ghi_tep(c.tep, {"phien_ban": 1, "nhom": {}})                 # có tệp hợp lệ → hết chặn
        c.a._chat_log_write(tin(NHOM_B, "b3"))
        assert ma_tin(c.mac_dinh) == {"b3"}


def test_doi_noi_dung_cung_do_dai_va_mtime_van_nap_lai(tmp_path):
    """Sửa luật mà cỡ + mtime y nguyên (đổi nhóm A→C cùng độ dài id; tar -x / cp -p / rsync -a giữ mtime) vẫn phải nạp lại — nếu không nhóm khách
    mới vào sổ chung. Windows không giả được ctime nên ca này ghi lại tệp qua os.replace (đổi inode / file index); ca ghi đè tại chỗ + trả mtime
    (đổi ctime, không đổi inode) chỉ chạy trên POSIX — xem test_doi_noi_dung_tai_cho_giu_mtime_van_nap_lai."""
    s1 = tmp_path / "khach" / "z.db"
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(s1)})) as c:
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        cu = os.stat(c.tep)
        moi = json.dumps(luat_tu({NHOM_C: str(s1)}))
        assert len(moi) == cu.st_size, "tiền đề: nội dung mới cùng độ dài"
        tam = tmp_path / "chat-log.json.tam"
        tam.write_text(moi, encoding="utf-8")
        os.utime(tam, ns=(cu.st_atime_ns, cu.st_mtime_ns))
        os.replace(tam, c.tep)
        sau = os.stat(c.tep)
        assert sau.st_size == cu.st_size and sau.st_mtime_ns == cu.st_mtime_ns, "tiền đề: cỡ + mtime y nguyên"
        c.a._chat_log_write(tin(NHOM_A, "a2"))                       # A không còn trong luật → sổ mặc định
        c.a._chat_log_write(tin(NHOM_C, "c1"))                       # C mới vào sổ riêng
        assert ma_tin(s1) == {"a1", "c1"} and ma_tin(c.mac_dinh) == {"a2"}, (ma_tin(s1), ma_tin(c.mac_dinh))


def test_doi_noi_dung_tai_cho_giu_mtime_van_nap_lai(tmp_path):
    """Như trên nhưng ghi đè TẠI CHỖ (cùng inode) rồi trả mtime cũ — chỉ ctime đổi. Chỉ chạy trên POSIX (Windows: ctime = ngày tạo, không đổi)."""
    if os.name == "nt":
        return
    s1 = tmp_path / "khach" / "z.db"
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(s1)})) as c:
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        cu = os.stat(c.tep)
        time.sleep(0.05)   # ctime của nhân thô theo nhịp jiffy (4–10 ms): cần cách xa lần ghi đầu
        Path(c.tep).write_text(json.dumps(luat_tu({NHOM_C: str(s1)})), encoding="utf-8")
        os.utime(c.tep, ns=(cu.st_atime_ns, cu.st_mtime_ns))
        sau = os.stat(c.tep)
        assert (sau.st_size, sau.st_mtime_ns, sau.st_ino) == (cu.st_size, cu.st_mtime_ns, cu.st_ino), "tiền đề: chỉ ctime đổi"
        c.a._chat_log_write(tin(NHOM_A, "a2"))
        c.a._chat_log_write(tin(NHOM_C, "c1"))
        assert ma_tin(s1) == {"a1", "c1"} and ma_tin(c.mac_dinh) == {"a2"}, (ma_tin(s1), ma_tin(c.mac_dinh))


def test_so_mac_dinh_hong_khong_keo_theo_so_rieng(tmp_path):
    """Sổ mặc định không mở được thì nhóm khách vẫn ghi vào sổ riêng của họ (hai bên độc lập)."""
    chan = tmp_path / "la-mot-tep"
    chan.write_text("x")
    rieng = tmp_path / "khach" / "z.db"
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(rieng)})) as c:
        os.environ["ZALO_CHAT_LOG_DB"] = str(chan / "con" / "z.db")
        c.a._chat_log_write(tin(NHOM_B, "b1"))
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        assert ma_tin(rieng) == {"a1"}


def test_tin_bu_tra_dung_so_cua_nhom(tmp_path):
    """lấy bù: tin đã có trong sổ CỦA NHÓM mình → bỏ (không trả lời trùng). Tra ở sổ mặc định sẽ thấy 'chưa có' và trả lời lần hai
    trong nhóm khách sau mỗi lần restart gateway."""
    rieng = tmp_path / "khach" / "z.db"

    async def chay(c):
        di, cap = [], []
        c.a._dispatch_inbound = lambda m: di.append(m["message_id"])
        c.a._capture_inbound = lambda m: cap.append(m["message_id"])
        bay_gio = time.time() * 1000
        c.a._chat_log_write(tin(NHOM_A, "a-co"))                      # đã có ở sổ riêng của khách
        c.a._chat_log_write(tin(NHOM_B, "b-co"))                      # đã có ở sổ mặc định
        for mid, chat in (("a-co", NHOM_A), ("a-moi", NHOM_A), ("b-co", NHOM_B), ("b-moi", NHOM_B)):
            c.a._recovered_inbound({"message_id": mid, "chat_id": chat, "chat_type": "group", "ts": bay_gio - 30_000,
                                    "is_self": False, "recovered": True})
        for _ in range(100):
            if not c.a.__dict__.get("_recover_tasks"):
                break
            await asyncio.sleep(0.02)
        return di, cap
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(rieng)})) as c:
        di, cap = asyncio.run(chay(c))
        assert ma_tin(rieng) == {"a-co"} and ma_tin(c.mac_dinh) == {"b-co"}, "tiền đề: mỗi tin nằm đúng sổ của nhóm nó"
        assert sorted(di) == ["a-moi", "b-moi"] and cap == [], f"đường thường {di}, chỉ ghi {cap}"


def test_tin_bu_dm_tra_so_mac_dinh(tmp_path):
    """Tin bù của chat riêng tra ở sổ mặc định dù id DM có lỡ khai trong chat-log.json (nếu tra ở sổ khách: không thấy → trả lời trùng)."""
    rieng = tmp_path / "khach" / "z.db"

    async def chay(c):
        di, cap = [], []
        c.a._dispatch_inbound = lambda m: di.append(m["message_id"])
        c.a._capture_inbound = lambda m: cap.append(m["message_id"])
        c.a._chat_log_write(tin(DM, "d-co", loai="dm"))
        for mid in ("d-co", "d-moi"):
            c.a._recovered_inbound({"message_id": mid, "chat_id": DM, "chat_type": "dm", "ts": time.time() * 1000 - 30_000,
                                    "is_self": False, "recovered": True})
        for _ in range(100):
            if not c.a.__dict__.get("_recover_tasks"):
                break
            await asyncio.sleep(0.02)
        return di, cap
    with moi_truong(tmp_path, luat_tu({DM: str(rieng)})) as c:
        di, cap = asyncio.run(chay(c))
        assert di == ["d-moi"] and cap == [] and ma_tin(c.mac_dinh) == {"d-co"} and not rieng.exists(), (di, cap)


def test_tin_bu_nhom_db_null_khong_tra_loi_trung(tmp_path):
    """Nhóm db: null không có sổ để đối chiếu → như 'log chat không mở được': chỉ ghi (không có gì để ghi), KHÔNG đưa vào trợ lý."""
    async def chay(c):
        di, cap = [], []
        c.a._dispatch_inbound = lambda m: di.append(m["message_id"])
        c.a._capture_inbound = lambda m: cap.append(m["message_id"])
        c.a._recovered_inbound({"message_id": "a1", "chat_id": NHOM_A, "chat_type": "group", "ts": time.time() * 1000 - 30_000,
                                "is_self": False, "recovered": True})
        for _ in range(100):
            if not c.a.__dict__.get("_recover_tasks"):
                break
            await asyncio.sleep(0.02)
        return di, cap
    with moi_truong(tmp_path, luat_tu({NHOM_A: None})) as c:
        di, cap = asyncio.run(chay(c))
        assert di == [] and cap == ["a1"], (di, cap)


def test_do_tin_lac_tra_dung_so_cua_nhom(tmp_path):
    """Phép đo I-1/U-5 ('in_chat_log / missing'): tin nhóm khách tra ở sổ riêng của họ, không báo 'mất' oan vì sổ mặc định không có."""
    rieng = tmp_path / "khach" / "z.db"
    with moi_truong(tmp_path, luat_tu({NHOM_A: str(rieng), NHOM_C: None})) as c:
        c.a._chat_log_write(tin(NHOM_A, "a1"))
        c.a._chat_log_write(tin(NHOM_B, "b1"))
        muc = module.logger.level
        module.logger.setLevel(logging.INFO)
        try:
            c.a._old_messages_probe({"event": "old_messages_probe", "thread_type": "group", "count": 5, "seen_in_sidecar": 0, "items": [
                ["a1", NHOM_A, 1000, 0], ["a2", NHOM_A, 2000, 0], ["b1", NHOM_B, 3000, 0], ["c1", NHOM_C, 4000, 0]]})
            c.a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
        finally:
            module.logger.setLevel(muc)
        dong = [m for _, m in c.cap.rows if "old_messages probe" in m]
        assert dong and "routed=3" in dong[0] and "in_chat_log=2" in dong[0] and "missing=1" in dong[0], dong
        assert "newest_missing=2000" in dong[0], dong


def test_do_tin_lac_dm_tra_so_mac_dinh(tmp_path):
    """Phép đo cho chat riêng (thread_type 'user'): tra ở sổ mặc định dù id DM có lỡ khai trong chat-log.json."""
    rieng = tmp_path / "khach" / "z.db"
    with moi_truong(tmp_path, luat_tu({DM: str(rieng)})) as c:
        c.a._chat_log_write(tin(DM, "d1", loai="dm"))
        muc = module.logger.level
        module.logger.setLevel(logging.INFO)
        try:
            c.a._old_messages_probe({"event": "old_messages_probe", "thread_type": "user", "count": 1, "seen_in_sidecar": 0,
                                     "items": [["d1", DM, 1000, 0]]})
            c.a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
        finally:
            module.logger.setLevel(muc)
        dong = [m for _, m in c.cap.rows if "old_messages probe" in m]
        assert dong and "routed=1" in dong[0] and "in_chat_log=1" in dong[0] and "missing=0" in dong[0], dong
        assert not rieng.exists()


# ---- chạy như script (container Hermes không có pytest) ------------------------------------------------------------------------
def _chay_het() -> int:
    ds = [(ten, f) for ten, f in sorted(globals().items()) if ten.startswith("test_") and callable(f)]
    pass_, fail = 0, 0
    for ten, f in ds:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            try:
                f(Path(tmp))
                pass_ += 1
                print("PASS", ten)
            except Exception as exc:  # noqa: BLE001 — AssertionError và mọi lỗi khác đều là FAIL
                fail += 1
                import traceback
                print("FAIL", ten, "—", repr(exc))
                traceback.print_exc()
    print(f"== {pass_} PASS / {fail} FAIL")
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(_chay_het())
