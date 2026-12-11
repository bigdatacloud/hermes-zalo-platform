"""Bộ quyền theo nhóm chat — chat-toolsets.json + BasePlatformAdapter.toolsets_for_source.

Một profile phục vụ nhiều nhóm, mỗi nhóm một bộ công cụ riêng. Hermes chỉ có
platform_toolsets theo PROFILE; điểm mở rộng toolsets_for_source cho adapter trả bộ riêng theo từng chat (gateway gọi mỗi lượt).
Chạy: python tests/test_chat_toolsets.py (container không có pytest; laptop: python -m pytest tests/test_chat_toolsets.py -q)
"""
import _modules
import json
import logging
import os
import sys
import tempfile
import time
import types
from dataclasses import dataclass
from pathlib import Path
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="zalo-chat-toolsets-"))
TEP = TMP / "chat-toolsets.json"
os.environ["ZALO_USER_CHAT_TOOLSETS_FILE"] = str(TEP)   # KHÔNG đọc tệp thật của máy (gán thẳng — container có thể đã đặt)

from features import toolset_policy as ct  # noqa: E402

GOC = {
    "phien_ban": 1,
    "_ghi_chu": "mẫu giả",
    "bo": {
        "nen": {"toolsets": ["kanban", "skills"]},
        "anh": {"toolsets": ["vision"]},
        "so-lieu": {"mcp": ["p-so-lieu", "p-so-hai"]},
        "ghi-du-lieu": {"mcp": ["p-ghi"]},
    },
    "nhom": {
        "100": {"ten": "Nhóm ghi", "bo": ["nen", "anh", "ghi-du-lieu"]},
        "200": {"ten": "Nhóm đọc", "bo": ["nen", "so-lieu"]},
        "300": {"ten": "Nhóm không MCP", "bo": ["nen"]},
    },
}


def ghi(j, tep=TEP):
    tmp = tep.with_suffix(".tmp")
    tmp.write_text(j if isinstance(j, str) else json.dumps(j, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, tep)
    t = time.time() + ghi.n   # mtime khác hẳn lần trước (hệ tệp có độ phân giải giây)
    ghi.n += 2
    os.utime(tep, (t, t))


ghi.n = 0


class BatLog(logging.Handler):
    def __init__(self):
        super().__init__()
        self.dong = []

    def emit(self, r):
        self.dong.append((r.levelno, r.getMessage()))


LOG = BatLog()
logging.getLogger(ct.__name__).addHandler(LOG)
logging.getLogger(ct.__name__).setLevel(logging.INFO)


def test_ghep_bo_va_ten_tran():
    b = ct.parse_toolsets(GOC)
    assert b["100"] == ["kanban", "skills", "vision", "p-ghi"], b["100"]
    assert b["200"] == ["kanban", "skills", "p-so-hai", "p-so-lieu"], b["200"]


def test_khong_mcp_thi_them_no_mcp():
    # Hermes coi "không ghi server nào" = MỌI server → bộ không có MCP phải mang no_mcp
    assert ct.parse_toolsets(GOC)["300"] == ["kanban", "skills", "no_mcp"]


def test_cam_tien_to_mcp_va_luoc_do_sai():
    sai = [
        {**GOC, "bo": {**GOC["bo"], "x": {"mcp": ["mcp-p-ghi"]}}},       # dạng tiền tố KHÔNG lọc → bật mọi server
        {**GOC, "bo": {**GOC["bo"], "x": {"toolsets": ["no_mcp"]}}},
        {**GOC, "nhom": {"1": {"bo": ["khong-co"]}}},
        {**GOC, "nhom": {"1": {"bo": ["so-lieu"]}}},                       # chỉ MCP, không toolset thường
        {**GOC, "nhom": {"1": {"bo": []}}},
        {**GOC, "phien_ban": 2},
        {**GOC, "nhóm": {}},
        {k: v for k, v in GOC.items() if k != "nhom"},
        {**GOC, "bo": {"x": {}}},
        {**GOC, "nhom": {"1": {"bo": ["nen"], "toolset": ["web"]}}},
    ]
    for j in sai:
        try:
            ct.parse_toolsets(j)
        except ct.ConfigError:
            continue
        raise AssertionError(f"phải từ chối: {j}")


def test_nap_lai_theo_mtime_va_tep_hong():
    LOG.dong.clear()
    if TEP.exists():
        TEP.unlink()
    n = ct.ToolsetPolicy()
    assert n.toolsets_for("100") is None                                # chưa có tệp → None (platform_toolsets của profile)
    ghi("{hỏng")
    assert n.toolsets_for("100") is None                                # hỏng NGAY lần đầu → None + WARNING
    assert any(lv == logging.WARNING and "hỏng" in m for lv, m in LOG.dong), LOG.dong
    ghi(GOC)
    assert n.toolsets_for("100") == ["kanban", "skills", "vision", "p-ghi"]
    assert n.toolsets_for("999") is None                                 # nhóm không khai → None
    ghi({**GOC, "nhom": {"100": {"bo": ["nen"]}}})              # đổi tệp → nạp lại, không restart
    assert n.toolsets_for("100") == ["kanban", "skills", "no_mcp"]
    ghi("{hỏng sau khi đã nạp tốt")
    assert n.toolsets_for("100") == ["kanban", "skills", "no_mcp"]      # sửa dở → giữ bản đã nạp
    TEP.unlink()
    assert n.toolsets_for("100") is None                                 # xoá tệp = công tắc tắt
    assert any("không có" in m for lv, m in LOG.dong if lv == logging.WARNING), LOG.dong
    ghi("{hỏng sau khi xoá")
    assert n.toolsets_for("100") is None                                 # bản cũ không quay lại sau công tắc tắt


def test_tra_ban_sao():
    ghi(GOC)
    n = ct.ToolsetPolicy()
    a = n.toolsets_for("100")
    a.append("terminal")
    assert "terminal" not in n.toolsets_for("100")


def test_kiem_cheo():
    routes = {"100": "p1", "200": "p1"}
    loi, ghi_chu = ct.cross_check(GOC, routes, {"p1": {"p-ghi", "p-so-lieu"}})
    assert any("p-so-hai" in x for x in loi), loi             # thiếu khoá ở profile của route → lỗi
    assert any(x.startswith("300") for x in ghi_chu), ghi_chu  # chưa route → ghi chú
    loi, _ = ct.cross_check(GOC, routes, {"p1": {"p-ghi", "p-so-lieu", "p-so-hai"}})
    assert loi == [], loi
    loi, _ = ct.cross_check({"phien_ban": 1}, routes, {})
    assert loi and "lược đồ" in loi[0]


# ---- nối adapter --------------------------------------------------------------------------------------------------------------

@dataclass
class DummySendResult:
    success: bool
    message_id: str | None = None
    error: str | None = None


def _nap_adapter():
    class DummyBase:
        pass

    class DummyPlatform:
        def __new__(cls, value):
            return value

    class DummyEvent:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    secret_scope = types.ModuleType("agent.secret_scope")
    secret_scope.UnscopedSecretError = RuntimeError
    secret_scope.get_secret = lambda name, default=None: default
    sys.modules.setdefault("agent", types.ModuleType("agent"))
    sys.modules["agent.secret_scope"] = secret_scope
    base = types.ModuleType("gateway.platforms.base")
    base.BasePlatformAdapter = DummyBase
    base.SendResult = DummySendResult
    base.MessageEvent = DummyEvent
    base.MessageType = types.SimpleNamespace(TEXT="text")
    sys.modules.setdefault("gateway", types.ModuleType("gateway"))
    sys.modules.setdefault("gateway.platforms", types.ModuleType("gateway.platforms"))
    sys.modules["gateway.platforms.base"] = base
    cfg = types.ModuleType("gateway.config")
    cfg.Platform = DummyPlatform
    sys.modules["gateway.config"] = cfg
    os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH", str(TMP / "turn-policy.json"))
    os.environ["ZALO_GIAM_SAT_FILE"] = str(TMP / "khong-co-giam-sat.json")
    m = _modules.load("adapter", "zalo_user_adapter_chat_toolsets")
    return m


def test_adapter_toolsets_for_source():
    m = _nap_adapter()
    a = m.ZaloUserAdapter.__new__(m.ZaloUserAdapter)   # như test_adapter_policy: không chạy __init__ (không cần sidecar)
    a._privileged_direct_chat_ids = {"owner-1"}
    a._privileged_toolsets = ["terminal", "web"]
    ghi({**GOC, "nhom": {**GOC["nhom"], "owner-1": {"bo": ["nen"]}}})
    s = types.SimpleNamespace
    assert a.toolsets_for_source(s(chat_id="owner-1", chat_type="dm")) == ["terminal", "web"]   # DM chủ giữ đặc quyền
    assert a.toolsets_for_source(s(chat_id="100", chat_type="group")) == ["kanban", "skills", "vision", "p-ghi"]
    assert a.toolsets_for_source(s(chat_id="200", chat_type="group")) == ["kanban", "skills", "p-so-hai", "p-so-lieu"]
    assert a.toolsets_for_source(s(chat_id="777", chat_type="group")) is None   # không khai → platform_toolsets
    assert a.toolsets_for_source(s(chat_id="", chat_type="group")) is None
    TEP.unlink()
    assert a.toolsets_for_source(s(chat_id="100", chat_type="group")) is None   # không tệp → y như trước tính năng


if __name__ == "__main__":
    ok = 0
    for ten, f in sorted((k, v) for k, v in dict(globals()).items() if k.startswith("test_") and callable(v)):
        f()
        ok += 1
        print("ĐẠT", ten)
    print(f"{ok} ca đạt")
