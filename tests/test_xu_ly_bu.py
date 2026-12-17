"""log chat nhóm lưu ĐỦ + XỬ LÝ BÙ sau khi mô hình / gateway trục trặc.

  A. features/chat_log.py (tên cũ zalo_chat_log): phần ngoài chữ (zalo_message_meta) + dấu quyết định / chỉ ghi / số lần phát lại; dọn sổ chừa nhóm giu_mai_mai.
  B. chat-log.json: khoá giu_mai_mai, db không khai = sổ mặc định, khoá lạ = hỏng; bản cấu hình hợp lệ cho cả mã cũ lẫn mã mới.
  C. reply_recovery.classify trên sổ phiên kiểu Hermes 0.22 (bảng sessions + messages): chưa tới / xong (mã tin của lượt, tin gộp lúc bận,
     tin chen giữa lượt) / lỗi (failed_turn) / lỗi sau khi gọi công cụ ghi / đứt / đang chạy; dòng "reply_to_message_id" không tính.
  D. reply_recovery.select_replays: chỉ tin mô hình lẽ ra phải chạy, thời gian chờ, tuổi tối đa, giãn cách, hết lượt, nhóm bận.
  E. adapter: dòng mã tin trong "Ngữ cảnh Zalo" khớp bộ dò (hợp đồng), quyết định chính sách được ghi, lượt quét chế độ "do" không phát
     gì, chế độ "phat_lai" đưa tin vào lại hàng đợi đúng một lần mỗi giãn cách (đếm trước khi phát) và thôi khi sổ phiên có lượt xong.

Chạy:  python tests/test_xu_ly_bu.py   (container Hermes không có pytest) — hoặc python -m pytest tests/test_xu_ly_bu.py -q
Chỉ dùng thư mục tạm; không đụng sổ chat / sổ phiên thật.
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


# ---- gateway giả (khuôn tests/test_chat_log_tenant.py) -------------------------------------------------------------------------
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


if "gateway.platforms.base" not in sys.modules:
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
os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH", str(Path(tempfile.gettempdir()) / "zalo-turn-policy-test_xu_ly_bu.json"))
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_xu_ly_bu.json"
os.environ["ZALO_XU_LY_BU_FILE"] = "/khong-co-thu-muc-xu-ly-bu-test/xu-ly-bu.json"   # mặc định: tắt (test tự đặt khi cần)
module = _modules.load("adapter", "zalo_user_adapter_xu_ly_bu_test")
xlb = module._reply_recovery_lib
m_log = _modules.load("chat_log", "zalo_chat_log_xlb_test")

KHO = "8000000000000000301"   # nhóm có luật trong pre-llm-policy.json thật (mọi tin có chữ → mô hình)
KHAC = "100000000000000002"
NGUOI = "200000000000000001"
BIEN = ("ZALO_CHAT_LOG_FILE", "ZALO_CHAT_LOG_DB", "ZALO_XU_LY_BU_FILE")


# ---- sổ phiên kiểu Hermes 0.22 (chỉ các cột bộ dò đọc) ---------------------------------------------------------------------------
def state_db(duong):
    c = sqlite3.connect(str(duong))
    c.executescript("""
        CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, source TEXT NOT NULL, chat_id TEXT, started_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL,
            content TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL NOT NULL, finish_reason TEXT, platform_message_id TEXT,
            display_kind TEXT);""")
    c.commit()
    return c


def luot(c, chat, *dong, sid=None):
    """Thêm các dòng vào phiên của nhóm. dong: (role, content, {khác}) — khác: pmid, kind, tool_calls, tool, ts."""
    sid = sid or f"s-{chat}"
    c.execute("INSERT OR IGNORE INTO sessions (id, source, chat_id, started_at) VALUES (?,?,?,?)", (sid, "zalo-user", chat, 1.0))
    for role, content, k in dong:
        c.execute("INSERT INTO messages (session_id, role, content, tool_calls, tool_name, timestamp, platform_message_id, display_kind) "
                  "VALUES (?,?,?,?,?,?,?,?)", (sid, role, content, k.get("tool_calls"), k.get("tool"), k.get("ts", time.time()),
                                                k.get("pmid"), k.get("kind")))
    c.commit()


def nguoi(mid, chu="nhập 10 thùng rack A1", **k):
    return ("user", f"[Ngữ cảnh Zalo]\n- chat_id: {KHO}\n{xlb.message_id_line(mid)}\n[Nội dung tin nhắn]\n{chu}", k)


GOI_CONG_CU = ("assistant", "", {"tool_calls": json.dumps([{"id": "c1", "function": {"name": "x"}}])})
TRA_LOI = ("assistant", "Dạ em đã ghi.", {})


def kq(c, mid, now=None, cho=600.0, ghi=("kho_ghi_",)):
    return xlb.classify(c, KHO, mid, now if now is not None else time.time() + 3600, cho, ghi)


# ---- A. sổ chat ---------------------------------------------------------------------------------------------------------------
def tin(chat, mid, text="nhập 10 thùng rack A1", ts=None, **them):
    m = {"chat_id": chat, "chat_type": "group", "message_id": mid, "text": text, "sender_id": NGUOI, "sender_name": "Người gửi",
         "ts": int(ts if ts is not None else time.time() * 1000), "msg_type": "webchat", "media": [], "mentions": [], "quote": None}
    m.update(them)
    return m


def test_meta_luu_phan_ngoai_chu_va_dau_xu_ly(tmp):
    log = m_log.ChatLog(str(tmp / "c.db"))
    m = tin(KHO, "m1", msg_type="chat.photo", media=[{"type": "link", "url": "https://x/a.jpg"}],
            quote={"owner_id": "9", "message_id": "77", "global_msg_id": "88", "msg": "tin cũ"}, recovered=True, _rieng="bo")
    assert log.log_message(m) and log.log_meta(m, co_chu=True, loai_tin="image")
    assert log.log_meta(dict(m, msg_type="khac")) is False, "tin trùng giữ bản đầu"
    x = log.meta_of("m1")
    du = json.loads(x["du_lieu"])
    assert x["msg_type"] == "chat.photo" and x["loai_tin"] == "image" and x["co_chu"] == 1 and x["lay_bu"] == 1
    assert "text" not in du and "_rieng" not in du, "chữ đã ở zalo_messages; khoá '_' là dấu nội bộ"
    assert du["quote"]["global_msg_id"] == "88" and du["media"][0]["url"] == "https://x/a.jpg"
    assert x["goi_llm"] is None and x["bu_lan"] == 0
    log.note_decision("m1", "process_reply", "nhom-h-mot-goi", True)
    log.note_log_only("m1")
    assert log.note_replay("m1", 1000) == 1 and log.note_replay("m1", 2000) == 2
    x = log.meta_of("m1")
    assert (x["quyet_dinh"], x["luat"], x["goi_llm"], x["chi_ghi"], x["bu_luc"]) == ("process_reply", "nhom-h-mot-goi", 1, 1, 2000)
    log.log_message(tin(KHO, "khong-meta"))   # tin trước không có meta → không là ứng viên
    assert [d["msg_id"] for d in log.recovery_candidates(KHO, 0, int(time.time() * 1000) + 10)] == ["m1"]


def test_don_so_chua_nhom_giu_mai_mai(tmp):
    log = m_log.ChatLog(str(tmp / "c.db"))
    cu = int((time.time() - 40 * 86400) * 1000)
    for chat, mid in ((KHO, "k-cu"), (KHAC, "x-cu")):
        log.log_message(tin(chat, mid, ts=cu))
        log.log_meta(tin(chat, mid, ts=cu))
    log.log_message(tin(KHAC, "x-moi"))
    assert log.purge_old(30, giu_nhom=[KHO]) == 1
    c = sqlite3.connect(str(tmp / "c.db"))
    assert {r[0] for r in c.execute("SELECT msg_id FROM zalo_messages")} == {"k-cu", "x-moi"}
    assert {r[0] for r in c.execute("SELECT msg_id FROM zalo_message_meta")} == {"k-cu"}, "meta của tin bị dọn dọn theo"
    c.close()
    assert log.purge_old(30) == 1, "không truyền giu_nhom → hành vi cũ"


# ---- B. chat-log.json ---------------------------------------------------------------------------------------------------------
def _kiem(j):
    return module._ChatLogRoutes._validate(j)


def test_chat_log_json_giu_mai_mai_va_db_khong_khai(tmp):
    luat, giu = _kiem({"phien_ban": 1, "nhom": {KHO: {"giu_mai_mai": True}, KHAC: {"db": None, "giu_mai_mai": False},
                                                 "3": {"db": "/opt/x/z.db", "_ghi_chu": "khách"}}})
    assert giu == frozenset({KHO}) and KHO not in luat and luat[KHAC] is None and luat["3"] == os.path.normpath("/opt/x/z.db")
    for hong in ({KHO: {}}, {KHO: {"giu_mai": True}}, {KHO: {"giu_mai_mai": "true"}}, {KHO: {"_ghi_chu": "x"}}):
        try:
            _kiem({"phien_ban": 1, "nhom": hong})
        except ValueError:
            continue
        raise AssertionError(f"phải hỏng: {hong}")
    # bản triển khai  (db = sổ mặc định trong container + giu_mai_mai): hợp lệ cho mã mới, và mã CŨ chỉ kiểm "db" có mặt
    mac_dinh = "/opt/data/profiles/tro-ly-chinh/workspace/zalo_chat.db"
    luat, giu = _kiem({"phien_ban": 1, "nhom": {KHO: {"db": mac_dinh, "giu_mai_mai": True}}})
    assert giu == {KHO} and luat[KHO] == os.path.normpath(mac_dinh)


@contextlib.contextmanager
def moi_truong(tmp, cau_hinh=None, retention=None):
    cu = {k: os.environ.get(k) for k in BIEN}
    cu_ngay, cu_dir = module.CHAT_LOG_RETENTION_DAYS, module.PLUGIN_DIR
    ctx = types.SimpleNamespace(mac_dinh=tmp / "mac-dinh" / "zalo_chat.db", tep=tmp / "chat-log.json", xlb=tmp / "xu-ly-bu.json",
                                state=tmp / "state.db")
    os.environ["ZALO_CHAT_LOG_DB"] = str(ctx.mac_dinh)
    os.environ["ZALO_CHAT_LOG_FILE"] = str(ctx.tep)
    os.environ["ZALO_XU_LY_BU_FILE"] = str(ctx.xlb)
    module.PLUGIN_DIR = tmp
    ctx.tep.write_text(json.dumps(cau_hinh or {"phien_ban": 1, "nhom": {}}), encoding="utf-8")
    if retention is not None:
        module.CHAT_LOG_RETENTION_DAYS = retention
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids, a._direct_chat_ids, a._privileged_direct_chat_ids = {KHO, KHAC}, set(), set()
    a.self_listen, a._chat_log, a._running = False, None, True
    a._outbound_allowed = module.ContextVar("xlb", default=None)
    a.allow_all, a.allowed_users, a._self_id = True, set(), "999"
    a._group_context, a._group_context_overrides = "shared", {}
    a._ingress_policy = module.IngressPolicy.from_path(str(ROOT / "tests" / "fixtures" / "chinh-sach.mau.json"))
    a._media_capture = types.SimpleNamespace(submit=lambda m: True)
    a.build_source = lambda **kw: types.SimpleNamespace(**kw)
    a.events, a.xu_ly = [], []

    async def handle_message(event):
        a.events.append(event)
    a.handle_message = handle_message
    ctx.a = a
    module._core._CHAT_LOG_PURGE_OWNER = None   # mỗi môi trường = một tiến trình mới: khoá dọn sổ chưa ai giữ
    ctx.cap = _Cap()
    module.logger.addHandler(ctx.cap)
    muc = module.logger.level
    module.logger.setLevel(logging.DEBUG)
    try:
        yield ctx
    finally:
        module.logger.removeHandler(ctx.cap)
        module.logger.setLevel(muc)
        pool = a.__dict__.pop("_chat_log_pool", None)
        if pool is not None:
            pool.shutdown(wait=True)
        module.CHAT_LOG_RETENTION_DAYS, module.PLUGIN_DIR = cu_ngay, cu_dir
        for k, v in cu.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class _Cap(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.rows = []

    def emit(self, record):
        self.rows.append((record.levelno, record.getMessage()))

    def co(self, chua):
        return [m for _, m in self.rows if chua in m]


def _xong_pool(a):
    a.__dict__.pop("_chat_log_pool").shutdown(wait=True)


def test_adapter_don_so_chua_nhom_giu_mai_mai(tmp):
    cu = (time.time() - 40 * 86400) * 1000
    with moi_truong(tmp, {"phien_ban": 1, "nhom": {KHO: {"giu_mai_mai": True}}}, retention=30) as c:
        for chat, mid in ((KHO, "k-cu"), (KHAC, "x-cu")):
            c.a._chat_log_write(tin(chat, mid, ts=cu))
        assert c.a._maybe_purge_chat_log(now=1_000_000) is True
        _xong_pool(c.a)
        con = sqlite3.connect(str(c.mac_dinh))
        assert {r[0] for r in con.execute("SELECT msg_id FROM zalo_messages")} == {"k-cu"}, "nhóm giu_mai_mai không bị dọn"
        con.close()


# ---- C. phân loại ---------------------------------------------------------------------------------------------------------------
def test_phan_loai_cac_truong_hop(tmp):
    c = state_db(tmp / "state.db")
    assert kq(c, "100").state == "chua_toi"
    luot(c, KHO, nguoi("101", pmid="101"), TRA_LOI)                                         # lượt thường: mã tin ở platform_message_id
    assert kq(c, "101") == xlb.Outcome("xong", False)
    luot(c, KHO, ("user", nguoi("102")[1] + "\n" + nguoi("103")[1], {"pmid": "103"}), TRA_LOI)   # hai tin gộp lúc bận: tin đầu chỉ có dòng
    assert kq(c, "102").state == "xong" and kq(c, "103").state == "xong"
    luot(c, KHO, ("user", "[Ngữ cảnh Zalo]\n- reply_to_message_id: 104\n" + xlb.message_id_line("105"), {"pmid": "105"}), TRA_LOI)
    assert kq(c, "104").state == "chua_toi", "tin TRÍCH tin 104 không có nghĩa 104 đã xử lý"
    assert kq(c, "1050").state == "chua_toi", "mã tin phải khớp trọn (105 ≠ 1050)"
    # lỗi mô hình (khuôn hai lượt failed_turn đo trên tro-ly-it tool → steer → assistant failed_turn)
    luot(c, KHO, nguoi("106", pmid="106"), GOI_CONG_CU, ("tool", "{}", {"tool": "read_file"}), nguoi("107", kind="steer"),
         ("assistant", "This turn did not complete.", {"kind": "failed_turn"}))
    assert kq(c, "106") == xlb.Outcome("loi", False) and kq(c, "107") == xlb.Outcome("loi", False), "tin chen (steer) thuộc lượt đang chạy"
    luot(c, KHO, nguoi("108", pmid="108"), GOI_CONG_CU, ("tool", "{}", {"tool": "mcp__so_mau_mcp__kho_ghi_phat_sinh"}),
         ("assistant", "x", {"kind": "failed_turn"}))
    assert kq(c, "108") == xlb.Outcome("loi", True), "đã gọi công cụ ghi rồi mới hỏng → phải báo"
    luot(c, KHO, nguoi("109", pmid="109"), GOI_CONG_CU, ("tool", "{}", {"tool": "kho_tim_hang"}), nguoi("110", pmid="110"), TRA_LOI)
    assert kq(c, "109").state == "dut" and kq(c, "110").state == "xong", "lượt sau bắt đầu mà lượt 109 không có câu cuối"
    t = time.time()
    luot(c, KHO, nguoi("111", pmid="111", ts=t), GOI_CONG_CU, ("tool", "{}", {"tool": "kho_tim_hang", "ts": t + 5}))
    assert kq(c, "111", now=t + 60).state == "dang_chay" and kq(c, "111", now=t + 3600).state == "dut"
    luot(c, KHO, nguoi("112", pmid="112"), ("assistant", "x", {"kind": "failed_turn"}))
    luot(c, KHO, nguoi("112", pmid="112"), TRA_LOI)
    assert kq(c, "112").state == "xong", "lượt MỚI NHẤT chứa mã tin quyết định (hỏng rồi phát lại xong)"
    luot(c, KHAC, nguoi("113", pmid="113"), TRA_LOI)
    assert kq(c, "113").state == "chua_toi", "lượt của nhóm khác không tính"
    luot(c, KHO, nguoi("114", pmid="114"), ("assistant", "NO_REPLY", {"kind": "hidden"}))
    assert kq(c, "114").state == "xong", "lượt im (câu cuối ẩn) là xong"
    # (TPG2): dòng vai user KHÔNG mã tin giữa lượt (ghi chú tin máy chủ của mirror-profile-scope) không cắt lượt
    luot(c, KHO, nguoi("115", pmid="115"), GOI_CONG_CU, ("tool", "{}", {"tool": "kho_tra_ma_erp"}),
         ("user", "[Tin tự động do hệ thống gửi vào cuộc trò chuyện — không phải lượt trả lời của trợ lý]", {}), GOI_CONG_CU, TRA_LOI)
    assert kq(c, "115").state == "xong"
    # một mã tin ở nhiều dòng (Hermes chép lại dòng khi nén ngữ cảnh): có MỘT lượt xong là xong, dù dòng mới nhất "đứt"
    luot(c, KHO, nguoi("117", pmid="117"), TRA_LOI)
    luot(c, KHO, nguoi("117", pmid="117"), GOI_CONG_CU, nguoi("118", pmid="118"), TRA_LOI)
    assert kq(c, "117").state == "xong"
    # gui_ms: chỉ dò dòng ghi từ LECH_GIO_S trước giờ gửi (dòng cũ hơn của cùng mã không thể là lượt của tin này)
    t0 = time.time()
    luot(c, KHO, nguoi("116", pmid="116", ts=t0 - 7200), TRA_LOI)
    assert xlb.classify(c, KHO, "116", t0 + 3600, 600, (), sent_ms=t0 * 1000).state == "chua_toi"
    assert xlb.classify(c, KHO, "116", t0 + 3600, 600, (), sent_ms=(t0 - 7200) * 1000).state == "xong"
    c.close()


def test_hop_dong_hermes_failed_turn():
    """Hermes thật (chỉ khi chạy trong container, đọc MÃ NGUỒN — không import): các dấu bộ dò dựa vào còn nguyên."""
    goc = Path(os.environ.get("HERMES_SRC", "/opt/hermes"))
    if not (goc / "hermes_state.py").exists():
        print("SKIP hợp đồng Hermes (không có mã Hermes ở", goc, ")")
        return
    doc = lambda r: (goc / r).read_text(encoding="utf-8")   # noqa: E731
    assert 'FAILED_TURN_DISPLAY_KIND = "failed_turn"' in doc("agent/turn_failure_copy.py"), "lượt hỏng đổi mã hiển thị"
    assert 'STEER_DISPLAY_KIND = "steer"' in doc("agent/prompt_builder.py"), "tin chen giữa lượt đổi mã hiển thị"
    base = doc("gateway/platforms/base.py")
    assert "self._active_sessions:" in base and "self._pending_messages:" in base, "đổi tên sổ phiên đang chạy / tin chờ"
    moi = "persistence/sqlite/_schema_ddl.py"   # lược đồ state.db: Hermes 1.x ở đây, 0.22.x ở hermes_state_common.py
    st = doc(moi if (goc / moi).exists() else "hermes_state_common.py")
    for cot in ("chat_id TEXT", "platform_message_id TEXT", "display_kind TEXT", "tool_calls TEXT", "tool_name TEXT"):
        assert cot in st, f"state.db thiếu cột {cot}"
    print("hợp đồng Hermes: khớp")


# ---- D. chọn tin phát lại ---------------------------------------------------------------------------------------------------------
def _cfg(**k):
    j = {"phien_ban": 1, "che_do": "phat_lai", "nhom": {KHO: {"state_db": "/x/state.db"}}, "cho_toi_thieu_phut": 10,
         "tuoi_toi_da_gio": 24, "gian_cach_phut": [15, 60]}
    j.update(k)
    return xlb.parse_config(j)


def test_nap_cau_hinh():
    cfg = _cfg(cong_cu_ghi=["kho_ghi_"])
    assert cfg.max_attempts == 10 and cfg.min_wait_s == 600 and cfg.groups[KHO] == os.path.normpath("/x/state.db")
    assert [cfg.gap_after(n) for n in (1, 2, 3, 9)] == [900, 3600, 3600, 3600], "hết danh sách thì lặp khoảng cuối"
    for sai in ({"che_do": "bat"}, {"nhom": {KHO: {"state_db": "rel.db"}}}, {"nhom": {"g1": {"state_db": "/x"}}}, {"la": 1},
                {"gian_cach_phut": []}, {"cong_cu_ghi": [""]}, {"cho_toi_thieu_phut": 0}, {"phien_ban": 2}, {"so_lan_toi_da": 0},
                {"so_lan_toi_da": True}):
        try:
            _cfg(**sai)
        except ValueError:
            continue
        raise AssertionError(f"phải hỏng: {sai}")


def test_tep_mau_dung_luoc_do():
    assert xlb.load_file(str(ROOT / "reply-recovery.json.mau")).mode == "dry_run"
    nhom = {"state_db": "/opt/data/profiles/tro-ly/state.db"}
    c = xlb.parse_config({"phien_ban": 1, "che_do": "phat_lai", "chu_ky_phut": 5, "cho_toi_thieu_phut": 10, "tuoi_toi_da_gio": 24,
                          "gian_cach_phut": [15, 30, 60, 120], "so_lan_toi_da": 10, "cong_cu_ghi": ["kho_ghi_", "kho_sua_"],
                          "mui_gio": "+07:00", "nhom": {KHO: nhom, "1000000000000000002": nhom, "1000000000000000003": nhom}})
    assert c.mode == "replay" and len(c.groups) == 3 and KHO in c.groups and "kho_ghi_" in c.write_tools
    assert c.utc_offset is not None and c.utc_offset.utcoffset(None).total_seconds() == 7 * 3600
    luat, giu = _kiem(json.loads((ROOT / "chat-log.json.mau").read_text(encoding="utf-8")))
    assert giu == {"100000000000000001", "100000000000000004"} and "100000000000000004" not in luat


def test_chon_phat_lai():
    now = 1_800_000_000.0
    cfg = _cfg()

    so = {}   # tên đọc được → mã tin dạng số (adapter chỉ đánh dấu mã số); "ma-chu" giữ nguyên để thử bộ lọc

    def d(ten, phut_truoc, **k):
        mid = ten if ten == "ma-chu" else so.setdefault(ten, str(9000 + len(so)))
        x = {"msg_id": mid, "group_id": KHO, "ts": int((now - phut_truoc * 60) * 1000), "goi_llm": 1, "chi_ghi": 0, "co_chu": 1,
             "bu_lan": 0, "bu_luc": None}
        x.update(k)
        return x
    ten_cua = lambda r: next((t for t, m in so.items() if m == r["msg_id"]), r["msg_id"])   # noqa: E731
    trang = {"a": "chua_toi", "b": "loi", "c": "dut", "x": "xong", "y": "dang_chay"}
    ds = [d("a", 30), d("b", 20), d("c", 20), d("x", 20), d("y", 20), d("moi", 5), d("gia", 25 * 60), d("bo", 20, goi_llm=0),
          d("chua_quyet", 20, goi_llm=None), d("anh_tran", 20, goi_llm=None, co_chu=0),
          d("dang_gian", 20, bu_lan=1, bu_luc=now - 600), d("het_gian", 20, bu_lan=1, bu_luc=now - 1000), d("het", 20, bu_lan=2),
          d("ma-chu", 20)]
    lc = xlb.select_replays(ds, lambda r: xlb.Outcome(trang.get(ten_cua(r), "chua_toi")), now, cfg)
    # ảnh trần chưa từng được quyết (anh_tran) CŨNG phát lại — nhóm có luật đọc ảnh; chính sách quyết lại. Mã không phải số: bỏ
    chon = [ten_cua(r) for r, _ in lc.replay]
    assert chon == ["a", "b", "c", "chua_quyet", "anh_tran", "het_gian", "het"], chon
    assert not lc.exhausted and lc.waiting == 1, "mặc định 10 lần: 2 lần chưa hết"
    lc2 = xlb.select_replays(ds, lambda r: xlb.Outcome(trang.get(ten_cua(r), "chua_toi")), now, _cfg(so_lan_toi_da=2))
    assert [ten_cua(r) for r, _ in lc2.exhausted] == ["het"]
    lc = xlb.select_replays(ds, lambda r: xlb.Outcome("chua_toi"), now, cfg, busy_ids=[KHO])
    assert not lc.replay and lc.busy > 0, "nhóm đang bận: không phát lại lúc này"


def test_mo_hinh_hong_nhieu_gio_roi_chay_lai_van_phat_lai():
    """Anh An: "lỡ llm bị trục trặc, khi hoạt động trở lại vẫn dò lại". Mô hình hỏng 6 giờ: mỗi lần phát lại lúc còn hỏng tốn một lần;
    với cấu hình mặc định tin vẫn còn lượt khi mô hình chạy lại (không bị bỏ sau ~1,5 giờ như khi chỉ có ba lần 15 / 60 / 240)."""
    cfg = xlb.parse_config({"phien_ban": 1, "che_do": "phat_lai", "nhom": {KHO: {"state_db": "/x/s.db"}}})
    t0 = 1_800_000_000.0
    d = {"msg_id": "7001", "group_id": KHO, "ts": int(t0 * 1000), "goi_llm": 1, "co_chu": 1, "bu_lan": 0, "bu_luc": None}
    t = t0 + cfg.min_wait_s
    while t < t0 + 6 * 3600:   # 6 giờ mô hình hỏng: lượt quét mỗi 5 phút, phát được thì lượt đó hỏng
        lc = xlb.select_replays([d], lambda r: xlb.Outcome("loi"), t, cfg)
        assert not lc.exhausted, f"hết lượt sau {(t - t0) / 3600:.1f} giờ ({d['bu_lan']} lần)"
        if lc.replay:
            d["bu_lan"], d["bu_luc"] = d["bu_lan"] + 1, t
        t += cfg.interval_s
    lc = xlb.select_replays([d], lambda r: xlb.Outcome("loi"), t + 7200, cfg)
    assert [r["msg_id"] for r, _ in lc.replay] == ["7001"], "mô hình chạy lại: tin vẫn được phát lại"


def test_mo_ta_ngu_canh():
    s = xlb.describe_context(int(time.mktime((2026, 11, 22, 8, 5, 0, 0, 0, -1)) * 1000), xlb.Outcome("loi", True), 2)
    assert "08:05 22/11/2026" in s and "mô hình lỗi" in s and "ĐÃ GỌI công cụ ghi" in s and "lần 2" in s, s
    # container Hermes chạy UTC: tin gửi 06:30 giờ VN = 23:30 UTC — múi cấu hình phải cho đúng NGÀY VN (ngày ghi sổ)
    cfg = _cfg(mui_gio="+07:00")
    utc_ms = int(datetime_utc(2026, 11, 21, 23, 30).timestamp() * 1000)
    s = xlb.describe_context(utc_ms, xlb.Outcome("chua_toi"), 1, cfg.utc_offset)
    assert "06:30 22/11/2026 (+0700)" in s and "chưa tới trợ lý" in s, s
    for sai in ("7", "+7:00", "+15:00", 7):
        try:
            _cfg(mui_gio=sai)
        except ValueError:
            continue
        raise AssertionError(f"phải hỏng: {sai!r}")


def datetime_utc(*a):
    from datetime import datetime, timezone
    return datetime(*a, tzinfo=timezone.utc)


# ---- E. adapter ---------------------------------------------------------------------------------------------------------------
def test_dong_ma_tin_trong_ngu_canh_khop_bo_do_va_ghi_quyet_dinh(tmp):
    with moi_truong(tmp) as c:
        m = tin(KHO, "8516363045267", text="nhập 5 thùng ghế xanh rack B2")
        c.a._capture_inbound(m)   # như _dispatch_inbound: ghi sổ chat ngay khi tin tới (mở luồng log chat)
        asyncio.run(c.a._process_message(m, captured=True))
        assert c.a.events, "tin kho có chữ phải tới mô hình"
        noi_dung = c.a.events[0].text
        assert xlb._message_id_re("8516363045267").search(noi_dung), "bộ dò phải đọc được dòng mã tin adapter dựng (hợp đồng)"
        assert "- xu_ly_bu:" not in noi_dung, "tin thường không mang dòng xử lý bù"
        _xong_pool(c.a)
        x = m_log.ChatLog(str(c.mac_dinh)).meta_of("8516363045267")
        assert x["goi_llm"] == 1 and x["luat"] == "nhom-h-mot-goi" and x["co_chu"] == 1, x


def _ghi_tin(c, mid, phut_truoc, goi_llm=1):
    m = tin(KHO, mid, ts=(time.time() - phut_truoc * 60) * 1000)
    c.a._chat_log_write(m)
    log = m_log.ChatLog(str(c.mac_dinh))
    if goi_llm is not None:
        log.note_decision(mid, "process_reply", "nhom-h-mot-goi", bool(goi_llm))
    return log


def _quet(c, now=None):
    """Một lượt quét; trả các tin lượt đó đưa vào hàng đợi (bắt ở _enqueue_inbound — không chạy worker)."""
    ra = []
    c.a._enqueue_inbound = lambda m: ra.append(m) or True

    async def chay():
        cfg = c.a._reply_recovery_config()
        assert cfg is not None, c.cap.rows
        await c.a._reply_recovery_run(cfg, now or time.time())
    asyncio.run(chay())
    return ra


def _cfg_tep(c, che_do):
    c.xlb.write_text(json.dumps({"phien_ban": 1, "che_do": che_do, "nhom": {KHO: {"state_db": str(c.state)}},
                                 "cho_toi_thieu_phut": 10, "gian_cach_phut": [15, 60], "cong_cu_ghi": ["kho_ghi_"]}), encoding="utf-8")


def test_quet_che_do_do_khong_phat_gi(tmp):
    with moi_truong(tmp) as c:
        state_db(c.state).close()
        log = _ghi_tin(c, "201", 30)
        _cfg_tep(c, "do")
        assert _quet(c) == []
        assert log.meta_of("201")["bu_lan"] == 0, "chế độ đo không đếm lần phát"
        assert c.cap.co("CHỈ ĐO") and "201(chua_toi)" in c.cap.co("CHỈ ĐO")[0], c.cap.rows


def test_quet_phat_lai_dung_mot_lan_moi_gian_cach_roi_thoi_khi_xong(tmp):
    with moi_truong(tmp) as c:
        st = state_db(c.state)
        log = _ghi_tin(c, "301", 30)
        _ghi_tin(c, "302", 30, goi_llm=0)           # chính sách đã quyết không gọi mô hình → không bao giờ phát lại
        _ghi_tin(c, "303", 3)                       # còn trong thời gian chờ
        luot(st, KHO, nguoi("304", pmid="304"), TRA_LOI)
        _ghi_tin(c, "304", 30)                      # đã xử lý xong
        _cfg_tep(c, "phat_lai")
        ra = _quet(c)
        assert [m["message_id"] for m in ra] == ["301"], ra
        m = ra[0]
        assert m["text"] == "nhập 10 thùng rack A1" and m["sender_id"] == NGUOI and "chưa tới trợ lý" in m["_xu_ly_bu"]
        assert "lần 1" in m["_xu_ly_bu"] and abs(m["_xu_ly_bu_ts"] - (time.time() - 1800) * 1000) < 5000
        assert log.meta_of("301")["bu_lan"] == 1, "đếm TRƯỚC khi phát"
        assert _quet(c) == [], "trong giãn cách: không phát lần hai"
        # tin phát lại vào lượt rồi lượt đó hỏng → hết giãn cách thì phát lần 2
        luot(st, KHO, nguoi("301", pmid="301"), ("assistant", "x", {"kind": "failed_turn"}))
        ra = _quet(c, now=time.time() + 16 * 60)
        # (303 lúc này đã quá thời gian chờ → phát lần 1, theo giờ gửi sau 301)
        assert [m["message_id"] for m in ra] == ["301", "303"] and "mô hình lỗi" in ra[0]["_xu_ly_bu"] and "lần 2" in ra[0]["_xu_ly_bu"]
        # tin xử lý xong ở lượt sau → không phát nữa
        luot(st, KHO, nguoi("301", pmid="301"), TRA_LOI)
        assert "301" not in [m["message_id"] for m in _quet(c, now=time.time() + 120 * 60)]
        assert log.meta_of("301")["bu_lan"] == 2
        st.close()


def test_quet_phat_lai_tin_lay_bu_chi_ghi_va_bo_nhom_ban(tmp):
    with moi_truong(tmp) as c:
        state_db(c.state).close()
        log = _ghi_tin(c, "401", 30, goi_llm=None)   # tin lấy bù quá muộn: chỉ ghi sổ, chính sách chưa từng quyết
        log.note_log_only("401")
        _cfg_tep(c, "phat_lai")
        c.a._active_sessions = {f"agent:tro-ly-bon:zalo-user:group:{KHO}:nhom": object()}
        assert _quet(c) == [], "phiên của nhóm đang chạy: không phát lại"
        c.a._active_sessions = {}
        assert [m["message_id"] for m in _quet(c)] == ["401"]


def test_so_chat_ghi_nen_tang_cua_adapter(tmp):
    # Cách A: nhóm app sinh đôi dùng CHUNG chat_id với nhóm Zalo — sổ chat ghi nền tảng của kênh đã nhận tin.
    with moi_truong(tmp) as c:
        c.a._chat_log_write(tin(KHO, "551"))
        c.a.platform_name = "workchat"
        c.a._chat_log_write(tin(KHO, "552"))
        con = sqlite3.connect(str(c.mac_dinh))
        rows = dict(con.execute("SELECT msg_id, platform FROM zalo_messages WHERE group_id = ?", (KHO,)).fetchall())
        con.close()
        assert rows == {"551": "zalo-user", "552": "workchat"}, rows


def test_xu_ly_bu_chi_phat_tin_cua_nen_tang_minh(tmp):
    # Hai adapter (zalo-user + workchat) cùng quét MỘT cấu hình + MỘT sổ: tin Zalo không bao giờ phát lại vào app, và ngược lại.
    with moi_truong(tmp) as c:
        state_db(c.state).close()
        _ghi_tin(c, "561", 30)                    # tin Zalo
        c.a.platform_name = "workchat"
        _ghi_tin(c, "562", 30)                    # tin của nhóm app sinh đôi, cùng chat_id
        _cfg_tep(c, "phat_lai")
        assert [m["message_id"] for m in _quet(c)] == ["562"], "adapter workchat chỉ phát tin workchat"
        c.a.platform_name = "zalo-user"
        assert [m["message_id"] for m in _quet(c)] == ["561"], "adapter Zalo chỉ phát tin Zalo"
        log = m_log.ChatLog(str(c.mac_dinh))
        assert log.meta_of("561")["bu_lan"] == 1 and log.meta_of("562")["bu_lan"] == 1, "mỗi tin chỉ được đếm bởi kênh của nó"


def test_phat_lai_mang_dong_xu_ly_bu_va_gio_goc(tmp):
    with moi_truong(tmp) as c:
        ts = int((time.time() - 1800) * 1000)
        m = dict(tin(KHO, "501", ts=ts), _xu_ly_bu="tin gửi lúc …; phát lại lần 1", _xu_ly_bu_ts=ts)
        asyncio.run(c.a._process_message(m, captured=True))
        ev = c.a.events[0]
        assert "- xu_ly_bu: tin gửi lúc …; phát lại lần 1" in ev.text and xlb._message_id_re("501").search(ev.text)
        assert abs(ev.timestamp.timestamp() * 1000 - ts) < 1000, "Hermes nhận GIỜ GỬI gốc"


def test_khong_co_tep_cau_hinh_thi_tat(tmp):
    with moi_truong(tmp) as c:
        assert c.a._reply_recovery_config() is None
        assert c.a._maybe_reply_recovery(now=1000.0) is False and c.a._maybe_reply_recovery(now=1000.0 + 10_000) is False
        c.xlb.write_text("{hỏng", encoding="utf-8")
        assert c.a._reply_recovery_config() is None and c.cap.co("hỏng")


# ---- chạy như script ------------------------------------------------------------------------------------------------------------
def _chay_het() -> int:
    ds = [(ten, f) for ten, f in sorted(globals().items()) if ten.startswith("test_") and callable(f)]
    dat, truot = 0, 0
    for ten, f in ds:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            try:
                f(Path(tmp)) if f.__code__.co_argcount else f()
                dat += 1
                print("PASS", ten)
            except Exception as exc:  # noqa: BLE001
                truot += 1
                import traceback
                print("FAIL", ten, "—", repr(exc))
                traceback.print_exc()
    print(f"== {dat} PASS / {truot} FAIL")
    return 1 if truot else 0


if __name__ == "__main__":
    raise SystemExit(_chay_het())
