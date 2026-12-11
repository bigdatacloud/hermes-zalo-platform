"""TRÍCH + TAG khi trả lời trong nhóm, theo luật của từng nhóm. Luật nhóm (tệp chính sách tiền-LLM): reply_quote = câu trả lời trích tin đang trả lời; reply_tag =
sender | related (người gửi + người được tag trong tin). Chỉ câu trả lời ĐẦU TIÊN của lượt; nhóm không có luật thì như cũ.
Chạy: python tests/test_tra_loi_nhom.py
"""
import asyncio
import _modules
import os
import sys
import tempfile
import types
from dataclasses import dataclass
from pathlib import Path
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin


@dataclass
class DummySendResult:
    success: bool
    message_id: str | None = None
    error: str | None = None


class DummyBase:
    pass


class DummyPlatform:
    def __new__(cls, value):
        return value


class DummyEvent:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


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
config = types.ModuleType("gateway.config")
config.Platform = DummyPlatform
sys.modules["gateway.config"] = config

TMP = Path(tempfile.mkdtemp(prefix="zalo-tra-loi-"))
os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH", str(TMP / "turn-policy.json"))   # KHÔNG ghi sổ chính sách lượt thật
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_tra_loi_nhom.json"   # không đọc giam-sat.json thật
module = _modules.load("adapter", "zalo_user_adapter_tra_loi")
from features.ingress_policy import IngressPolicy, PolicyError  # noqa: E402

dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class GhiSidecar:
    """Ghi mọi lệnh; tin chứa HONG lần đầu → lỗi thử-lại-được (sidecar chưa nối)."""

    def __init__(self):
        self.calls = []
        self.da_hong = False

    async def request(self, payload, timeout):
        self.calls.append(dict(payload))
        if payload.get("op") == "send" and "HONG" in payload["message"] and not self.da_hong:
            self.da_hong = True
            return {"ok": False, "error": "not connected"}
        return {"ok": True, "msg_id": f"s{len(self.calls)}"}

    def lenh(self, op):
        return [c for c in self.calls if c.get("op") == op]


class FakeCapture:
    def submit(self, message):
        return True


LUAT = {"version": 1, "default_action": "process_reply", "rules": [
    {"name": "kho-goi", "action": "process_reply", "reply_quote": True, "reply_tag": "related", "when": {"chat_ids": ["111111"]}},
    {"name": "chi-tag", "action": "process_reply", "reply_tag": "sender", "when": {"chat_ids": ["333333"]}},
    {"name": "im", "action": "process_silent", "reply_quote": True, "reply_tag": "related", "when": {"chat_ids": ["444444"]}},
]}
NGUOI_GUI, KHAI = "555666777", "8000000000000000114"


def adapter(tra_loi):
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids = {"111111", "222222", "333333", "444444"}
    a._direct_chat_ids = {"555666777"}
    a._sidecar = GhiSidecar()
    a._outbound_allowed = module.ContextVar(f"t_{id(a)}", default=None)
    a._self_id = "999999"
    a._ingress_policy = IngressPolicy.from_dict(LUAT)
    a._media_capture = FakeCapture()
    a._chat_log = None
    a._init_chat_log = lambda: None
    a.self_listen = False
    a.allow_all = True
    a.allowed_users = set()
    a.build_source = lambda **kw: kw
    a._typing_after_outbound = lambda chat: None
    a.events, a.ket_qua = [], []

    async def nhan(event):
        a.events.append(event)
        for cau in tra_loi(event):
            a.ket_qua.append(await a.send(event.source["chat_id"], cau))

    a.handle_message = nhan
    return a


def tin(text, mid="7712345678901", chat="111111", chat_type="group", mentions=None, ten="Anh An"):
    return {"chat_id": chat, "chat_type": chat_type, "sender_id": NGUOI_GUI if chat_type == "group" else chat, "sender_name": ten,
            "text": text, "message_id": mid, "cli_msg_id": "1763540000123", "group_name": "nhóm mẫu", "is_self": False,
            "was_mentioned": True, "implicit_mention": False, "quote": None, "mentions": mentions or []}


# "@Khôi nhập 5 AB00067 vô A3" — Zalo đánh vị trí tag theo UTF-16; tag chính trợ lý (999999) phải bị bỏ
TIN_TAG = "@Khôi nhập 5 AB00067 vô A3"
TAG_KHAI = [{"uid": KHAI, "pos": 0, "len": 5}, {"uid": "999999", "pos": 0, "len": 1}]


async def main():
    # 1. Nhóm có luật (trích + tag related): câu đầu trích ĐÚNG tin mở lượt, tag người gửi + người được tag; câu sau thì không.
    a = adapter(lambda e: ["Dạ em ghi nhận, đang nhập.", "Đã nhập xong."])
    await a._process_message(tin(TIN_TAG, mentions=TAG_KHAI))
    gui = a._sidecar.lenh("send")
    ok(len(gui) == 2, f"hai câu: {gui}")
    ok(gui[0].get("quote_msg_id") == "7712345678901", f"câu đầu trích tin mở lượt: {gui[0]}")
    # tag đứng một dòng, nội dung (tiêu đề NHẬP / XUẤT…) bắt đầu ở đầu dòng sau
    ok(gui[0]["message"] == f"<@{NGUOI_GUI}:Anh An> <@{KHAI}:Khôi>\nDạ em ghi nhận, đang nhập.",
       f"tag người gửi + người được tag: {gui[0]['message']!r}")
    ok("quote_msg_id" not in gui[1] and gui[1]["message"] == "Đã nhập xong.", f"câu sau không trích, không tag: {gui[1]}")
    ok("- tra_loi: hệ thống tự trích dẫn tin này và tự tag Anh An, Khôi" in a.events[0].text, "khối ngữ cảnh báo trợ lý đừng tự tag lại")

    # 2. Trợ lý đã tự tag người gửi → không tag trùng; vẫn thêm người kia.
    a = adapter(lambda e: [f"Dạ <@{NGUOI_GUI}:người vận hành>, em làm ngay."])
    await a._process_message(tin(TIN_TAG, mentions=TAG_KHAI))
    m = a._sidecar.lenh("send")[0]["message"]
    ok(m.count(f"<@{NGUOI_GUI}:") == 1 and m.startswith(f"<@{KHAI}:Khôi>\nDạ"), f"bỏ trùng tag người gửi: {m!r}")

    # 2b. Trợ lý tự mở đầu bằng tag rồi tiêu đề trên CÙNG dòng → cả cụm tag một dòng, tiêu đề đầu dòng sau.
    a = adapter(lambda e: [f"<@{NGUOI_GUI}:người vận hành> **[green]NHẬP:[/green]**\n- SL: 3 thùng."])
    await a._process_message(tin(TIN_TAG, mentions=TAG_KHAI))
    m = a._sidecar.lenh("send")[0]["message"]
    ok(m == f"<@{KHAI}:Khôi> <@{NGUOI_GUI}:người vận hành>\n**[green]NHẬP:[/green]**\n- SL: 3 thùng.", f"tiêu đề đầu dòng sau tag: {m!r}")

    # 2c. Trợ lý đã tự tag đủ người, tag đứng đầu cùng dòng với chữ → vẫn tách dòng.
    a = adapter(lambda e: [f"<@{NGUOI_GUI}:người vận hành> <@{KHAI}:Khôi> **[red]XUẤT:[/red]**"])
    await a._process_message(tin(TIN_TAG, mentions=TAG_KHAI))
    m = a._sidecar.lenh("send")[0]["message"]
    ok(m == f"<@{NGUOI_GUI}:người vận hành> <@{KHAI}:Khôi>\n**[red]XUẤT:[/red]**", f"tự tag đủ vẫn tách dòng: {m!r}")

    # 3. Nhóm KHÔNG có luật → như cũ: không trích, không tag, không dòng tra_loi.
    a = adapter(lambda e: ["ok anh"])
    await a._process_message(tin(TIN_TAG, chat="222222", mentions=TAG_KHAI))
    g = a._sidecar.lenh("send")[0]
    ok(g["message"] == "ok anh" and "quote_msg_id" not in g and "- tra_loi:" not in a.events[0].text, f"nhóm không luật giữ nguyên: {g}")

    # 4. reply_tag sender, không trích: chỉ tag người gửi.
    a = adapter(lambda e: ["Dạ."])
    await a._process_message(tin(TIN_TAG, chat="333333", mentions=TAG_KHAI))
    g = a._sidecar.lenh("send")[0]
    ok(g["message"] == f"<@{NGUOI_GUI}:Anh An>\nDạ." and "quote_msg_id" not in g, f"chỉ tag người gửi: {g}")

    # 5. Lượt im (process_silent) dù luật ghi trích + tag → không gửi gì.
    a = adapter(lambda e: ["Dạ."])
    await a._process_message(tin(TIN_TAG, chat="444444", mentions=TAG_KHAI))
    ok(not a._sidecar.calls, f"lượt im: không gửi: {a._sidecar.calls}")

    # 6. Chat riêng → không áp (luật chỉ cho nhóm).
    a = adapter(lambda e: ["Dạ."])
    a._ingress_policy = IngressPolicy.from_dict({"version": 1, "default_action": "process_reply", "rules": [
        {"name": "dm", "action": "process_reply", "reply_quote": True, "reply_tag": "sender", "when": {"chat_types": ["dm"]}}]})
    await a._process_message(tin("chào em", chat="555666777", chat_type="dm"))
    g = a._sidecar.lenh("send")[0]
    ok(g["message"] == "Dạ." and "quote_msg_id" not in g, f"DM không trích / tag: {g}")

    # 7. Tên có ký tự cấm trong token (dấu :, *, [ ]) được làm sạch; tên rỗng sau khi làm sạch → không tag người đó.
    a = adapter(lambda e: ["Dạ."])
    await a._process_message(tin("hi", ten="**Kho: [XY]**"))
    m = a._sidecar.lenh("send")[0]["message"]
    ok(m == f"<@{NGUOI_GUI}:Kho XY>\nDạ.", f"tên làm sạch: {m!r}")
    a = adapter(lambda e: ["Dạ."])
    await a._process_message(tin("hi", ten="***"))
    ok(a._sidecar.lenh("send")[0]["message"] == "Dạ.", "tên rỗng → không tag")

    # 8. Đoạn đầu gửi hỏng (thử lại được) → lần gửi lại VẪN trích + tag.
    a = adapter(lambda e: ["HONG một chút"])
    await a._process_message(tin("hi"))
    gui = a._sidecar.lenh("send")
    ok(len(gui) == 2 and all(g.get("quote_msg_id") == "7712345678901" and g["message"].startswith(f"<@{NGUOI_GUI}:") for g in gui),
       f"gửi lại giữ trích + tag: {gui}")

    # 9. Ngoài lượt (cron / gửi tay vào nhóm có luật) → không trích, không tag.
    a = adapter(lambda e: [])
    await a.send("111111", "Báo cáo 8h")
    g = a._sidecar.lenh("send")[0]
    ok(g["message"] == "Báo cáo 8h" and "quote_msg_id" not in g, f"ngoài lượt giữ nguyên: {g}")

    # 10. Chính sách: reply_tag sai giá trị / reply_* trên skip / kiểu sai bị từ chối; bảng thật: hai nhóm Kho bật, Tổ kỹ thuật chưa.
    for luat in ({"name": "x", "action": "process_reply", "reply_tag": "all", "when": {"chat_types": ["group"]}},
                 {"name": "x", "action": "skip", "reply_quote": True, "when": {"chat_types": ["group"]}},
                 {"name": "x", "action": "process_reply", "reply_quote": "yes", "when": {"chat_types": ["group"]}}):
        try:
            IngressPolicy.from_dict({"version": 1, "rules": [luat]})
            ok(False, f"phải từ chối {luat}")
        except PolicyError:
            ok(True, f"từ chối {luat['action']} {luat.get('reply_tag') or luat.get('reply_quote')}")
    P = IngressPolicy.from_path(ROOT / "tests" / "fixtures" / "chinh-sach.mau.json")
    for KHO in ("8000000000000000301", "8000000000000000344"):
        d = P.decide(dict(chat_id=KHO, chat_type="group", sender_id="1", text="nhập 5 AB00067 vô A3"))
        ok((d.action, d.reply_quote, d.reply_tag) == ("process_reply", True, "related"), f"Kho {KHO[-4:]}: trích + tag related ({d})")
        d = P.decide(dict(chat_id=KHO, chat_type="group", sender_id="1", text="", has_media=True, has_text=False))
        ok(d.reply_quote and d.reply_tag == "related", f"Kho {KHO[-4:]} ảnh trần: trích + tag ({d.rule_name})")
    d = P.decide(dict(chat_id="8000000000000000322", chat_type="group", sender_id="1", text="ok"))
    ok(not d.reply_quote and d.reply_tag == "none", "Tổ kỹ thuật chưa bật")

    print(f"KẾT QUẢ: {dem['pass']} PASS, {dem['fail']} FAIL")
    return dem["fail"] == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
