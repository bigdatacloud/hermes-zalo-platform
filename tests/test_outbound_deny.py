"""Danh sách cuộc trò chuyện không nhận gì từ trợ lý (features/outbound_deny.py) + chỗ chặn ở kênh workchat và gui_zalo.py.

Chạy: python tests/test_outbound_deny.py  (không cần pytest)."""
import _co_lap_so_chat  # noqa: F401
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="outbound-deny-test-"))
for _k in [k for k in os.environ if k.startswith(("WORKCHAT_", "CHAT_NOIBO_"))]:
    del os.environ[_k]
os.environ["WORKCHAT_STATE_DIR"] = str(TMP / "state")
os.environ["ZALO_GROUP_GUARD_FILE"] = str(TMP / "group-guard.json")
DENY = TMP / "outbound-deny.json"
os.environ["CHAT_OUTBOUND_DENY_FILE"] = str(DENY)

from core.identity import IdentityMap  # noqa: E402
from features import outbound_deny as od  # noqa: E402
from transports.workchat import transport as workchat  # noqa: E402

NHOM = "1111111111111111111"     # ID nhóm (chat_id) bị chặn
CONV = "c_bi_chan"               # ID cuộc trò chuyện của kênh ứng với NHOM
KHAC = "2222222222222222222"     # nhóm khác — không bị chặn
(TMP / "identity-map.json").write_text(json.dumps({"groups": {NHOM: CONV, KHAC: "c_khac"}}), encoding="utf-8")


def viet(doc):
    DENY.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
    st = DENY.stat()
    os.utime(DENY, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))   # mtime đổi chắc chắn giữa hai lần ghi liền


def test_khong_co_tep_khong_chan():
    if DENY.exists():
        DENY.unlink()
    assert od.blocked("workchat", [NHOM]) is None


def test_chan_dung_nen_tang():
    viet({"version": 1, "platforms": {"workchat": {"chat_ids": [NHOM]}}})
    assert od.blocked("workchat", [NHOM]).startswith(od.REASON_PREFIX)
    assert od.blocked("workchat", [None, CONV]) is None, "ID không khai thì không chặn"
    assert od.blocked("zalo-user", [NHOM]) is None, "chỉ nền tảng được khai"
    assert od.blocked("workchat", [KHAC]) is None


def test_doc_lai_khi_doi_va_giu_ban_cu_khi_hong():
    viet({"version": 1, "platforms": {"workchat": {"chat_ids": [NHOM]}}})
    assert od.blocked("workchat", [NHOM])
    viet("{hỏng")
    assert od.blocked("workchat", [NHOM]), "tệp vừa hỏng: giữ danh sách trước"
    assert "hỏng" in od.load()["error"]
    viet({"version": 1, "platforms": {"workchat": {"chat_ids": [CONV]}}})
    assert od.blocked("workchat", [NHOM]) is None and od.blocked("workchat", [CONV])


def test_sai_dang_tu_dau_khong_chan():
    od._LOADED.update(path=None, sig=None, cfg=None)
    viet({"version": 2, "platforms": {}})
    assert od.blocked("workchat", [NHOM]) is None and od.load()["error"]


async def _transport():
    viet({"version": 1, "platforms": {"workchat": {"chat_ids": [NHOM]}}})
    t = workchat.WorkchatTransport("http://127.0.0.1:9", "khoa", state=TMP / "state", identity_map=IdentityMap(TMP / "identity-map.json"))
    await t.start()
    try:
        for req in ({"op": "send", "thread_id": NHOM, "message": "x"},
                    {"op": "send_attachment", "thread_id": NHOM, "paths": [], "caption": "x"},
                    {"op": "typing", "thread_id": NHOM}):
            r = await t.request(req, timeout=5)
            assert r.get("ok") is False and r.get("denied") is True and od.REASON_PREFIX in r.get("error", ""), (req["op"], r)
        mid = t.ids.msg("m_1", CONV)                 # tin của nhóm bị chặn → cảm xúc lên tin đó cũng bị chặn
        r = await t.request({"op": "react", "msg_id": mid, "icon": "like"}, timeout=5)
        assert r.get("denied") is True, r
        # khai bằng ID cuộc trò chuyện của kênh cũng chặn được
        viet({"version": 1, "platforms": {"workchat": {"chat_ids": [CONV]}}})
        r = await t.request({"op": "send", "thread_id": NHOM, "message": "x"}, timeout=5)
        assert r.get("denied") is True, r
        # nhóm khác vẫn đi tiếp tới máy chủ (máy chủ giả không có → lỗi mạng, KHÔNG phải bị chặn)
        try:
            r = await t.request({"op": "send", "thread_id": KHAC, "message": "x"}, timeout=20)
            assert not r.get("denied"), r
        except Exception:  # noqa: BLE001 — lỗi mạng tới máy chủ không có là đúng: lệnh đã đi qua chỗ chặn
            pass
    finally:
        await t.stop()


def test_kenh_workchat_chan_moi_duong_gui():
    asyncio.run(_transport())


def _gia_hermes():
    """Gói Hermes giả tối thiểu để nạp adapter ngoài container (như tests/test_chat_noibo_adapter.py); trong container giữ gói thật."""
    import types
    try:
        import gateway.platforms.base  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    ss = types.ModuleType("agent.secret_scope")
    ss.UnscopedSecretError = RuntimeError
    ss.get_secret = lambda name, default=None: default
    sys.modules.setdefault("agent", types.ModuleType("agent"))
    sys.modules["agent.secret_scope"] = ss
    base = types.ModuleType("gateway.platforms.base")
    base.BasePlatformAdapter = type("BasePlatformAdapter", (), {"__init__": lambda self, config=None, platform=None: None})
    base.SendResult = type("SendResult", (), {"__init__": lambda self, **kw: self.__dict__.update(kw)})
    base.MessageEvent = type("MessageEvent", (), {"__init__": lambda self, **kw: self.__dict__.update(kw)})
    base.MessageType = types.SimpleNamespace(TEXT="text")
    sys.modules.setdefault("gateway", types.ModuleType("gateway"))
    sys.modules.setdefault("gateway.platforms", types.ModuleType("gateway.platforms"))
    sys.modules["gateway.platforms.base"] = base
    cfg = types.ModuleType("gateway.config")
    cfg.Platform = type("Platform", (str,), {})
    sys.modules["gateway.config"] = cfg


def test_adapter_workchat_tra_ly_do():
    _gia_hermes()
    from transports.workchat.adapter import WorkchatAdapter
    viet({"version": 1, "platforms": {"workchat": {"chat_ids": [NHOM]}}})
    o = object.__new__(WorkchatAdapter)
    for path in ("send", "react", "typing", "tệp"):
        assert (WorkchatAdapter._outbound_block_reason(o, NHOM, path) or "").startswith(od.REASON_PREFIX), path
    assert WorkchatAdapter._outbound_block_reason(o, KHAC, "send") is None


def test_gui_zalo_bo_nen_tang_bi_chan():
    """gui_zalo.py: nhóm sinh đôi có nền tảng bị chặn → chỉ gửi nền tảng còn lại (không thành 'tới một phần')."""
    sys.path.insert(0, str(ROOT / "tools" / "gui-zalo"))
    import importlib
    gz = importlib.import_module("gui_zalo")
    viet({"version": 1, "platforms": {"workchat": {"chat_ids": [NHOM]}}})
    assert gz.bo_nen_tang_bi_chan(NHOM, ["zalo-user", "workchat"]) == (["zalo-user"], ["workchat"])
    assert gz.bo_nen_tang_bi_chan(KHAC, ["zalo-user", "workchat"]) == (["zalo-user", "workchat"], [])
    viet({"version": 2, "platforms": {"workchat": {"chat_ids": [NHOM]}}})
    assert gz.bo_nen_tang_bi_chan(NHOM, ["zalo-user", "workchat"]) == (["zalo-user", "workchat"], []), "sai dạng → không chặn"


def test_gui_zalo_cai_roi_tim_tep_o_plugin():
    """gui_zalo.py cài RỜI ở <home gốc>/tools/gui-zalo/ (không nằm trong plugin): không có CHAT_OUTBOUND_DENY_FILE thì vẫn tìm
    tệp chặn ở thư mục plugin cài theo README (<home gốc>/plugins/zalo-user/) — không thì nhóm bị chặn vẫn thử gửi rồi 'tới một phần'."""
    import shutil
    goc = TMP / "cai-roi"
    (goc / "tools" / "gui-zalo").mkdir(parents=True)
    (goc / "plugins" / "zalo-user").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "gui-zalo" / "gui_zalo.py", goc / "tools" / "gui-zalo" / "gui_zalo.py")
    (goc / "plugins" / "zalo-user" / "outbound-deny.json").write_text(
        json.dumps({"version": 1, "platforms": {"workchat": {"chat_ids": [NHOM]}}}), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("CHAT_OUTBOUND_DENY_FILE", "GUI_ZALO_PLUGIN_DIR")}
    env["GUI_ZALO_HOME_GOC"] = str(goc)
    ma = ("import sys; sys.path.insert(0, sys.argv[1]); import gui_zalo as g; "
          "print(g.bo_nen_tang_bi_chan(sys.argv[2], ['zalo-user', 'workchat']))")
    def chay(chat, **them):
        r = subprocess.run([sys.executable, "-I", "-c", ma, str(goc / "tools" / "gui-zalo"), chat], env={**env, **them},
                           capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()
    assert chay(NHOM) == "(['zalo-user'], ['workchat'])", "cài rời phải đọc tệp chặn ở thư mục plugin"
    assert chay(KHAC) == "(['zalo-user', 'workchat'], [])"
    # GUI_ZALO_PLUGIN_DIR trỏ chỗ khác (không có tệp) → không chặn; CHAT_OUTBOUND_DENY_FILE vẫn thắng mọi chỗ khác
    assert chay(NHOM, GUI_ZALO_PLUGIN_DIR=str(goc / "khong-co")) == "(['zalo-user', 'workchat'], [])"
    assert chay(NHOM, GUI_ZALO_PLUGIN_DIR=str(goc / "khong-co"),
                CHAT_OUTBOUND_DENY_FILE=str(goc / "plugins" / "zalo-user" / "outbound-deny.json")) == "(['zalo-user'], ['workchat'])"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("KẾT QUẢ: test_outbound_deny PASS")
