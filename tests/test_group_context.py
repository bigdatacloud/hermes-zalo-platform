"""Ngữ cảnh NHÓM chung / riêng + tin trích dẫn mang nội dung.

Ca gốc: một người trong nhóm hỏi, trợ lý gửi ảnh báo cáo; người khác trích lại ảnh hỏi "vì sao ít vậy?" thì trợ lý không hiểu:
(1) mỗi người một phiên (Hermes `group_sessions_per_user: true`), (2) tin trích một ẢNH chỉ báo `reply_to_assistant`, không có nội dung.
Chốt: trong một nhóm MẶC ĐỊNH dùng chung một ngữ cảnh; đổi bằng cấu hình (toàn bộ hoặc từng nhóm).
Cơ chế: Hermes coi "thread" trong nhóm là phiên chung mọi người (build_session_key bỏ user_id khi có thread_id) ⇒ plugin gắn
thread_id cố định cho nhóm dùng chung — mọi đường dựng khoá phiên trong gateway khớp nhau, user_id vẫn giữ để phân quyền.
Chạy: python tests/test_group_context.py
"""
import asyncio
import _modules
import os
import re
import sys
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH", "/tmp/zalo-turn-policy-test_group_context.json")   # KHÔNG ghi sổ chính sách lượt thật
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_group_context.json"   # giám sát nhóm: KHÔNG đọc giam-sat.json / nhom-quet.json thật (gán thẳng — container có thể đã đặt biến)
module = _modules.load("adapter", "zalo_user_adapter_group_ctx")


class FakeSidecar:
    def __init__(self):
        self.calls = []

    async def request(self, payload, timeout):
        self.calls.append((payload, timeout))
        return {"ok": True, "msg_id": "sent-1"}


class FakeCapture:
    def submit(self, message):
        return True


def adapter(extra=None):
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids = {"g-chung", "g-rieng"}
    a._direct_chat_ids = {"owner-1"}
    a._allowed_chats = {"g-chung", "g-rieng", "owner-1"}
    a._sidecar = FakeSidecar()
    a._outbound_allowed = module.ContextVar(f"t_{id(a)}", default=None)
    a._self_id = "tro-ly-1"
    a._ingress_policy = module.IngressPolicy.default()
    a._media_capture = FakeCapture()
    a._chat_log = None
    a._init_chat_log = lambda: None
    a.self_listen = False
    a.allow_all = True
    a.allowed_users = set()
    a.build_source = lambda **kw: kw
    if extra is not None:
        a._group_context, a._group_context_overrides = module._parse_group_context(extra)
    a.events = []

    async def nhan(event):
        a.events.append(event)

    a.handle_message = nhan
    return a


def tin(chat_id="g-chung", chat_type="group", sender="u-1", **kw):
    return {"chat_id": chat_id, "chat_type": chat_type, "sender_id": sender, "sender_name": f"Người {sender}",
            "text": "trợ lý ơi", "message_id": f"m-{sender}", "group_name": "Nhóm", "is_self": False,
            "was_mentioned": True, "implicit_mention": False, "quote": None, **kw}


async def main():
    # 1. MẶC ĐỊNH: nhóm dùng CHUNG một ngữ cảnh — mọi người cùng thread_id cố định; user_id vẫn giữ (phân quyền)
    a = adapter()   # chưa cấu hình gì
    await a._process_message(tin(sender="u-1"))
    await a._process_message(tin(sender="u-2"))
    s1, s2 = a.events[0].source, a.events[1].source
    assert s1["thread_id"] == s2["thread_id"] == module.GROUP_SHARED_THREAD, (s1, s2)
    assert (s1["user_id"], s2["user_id"]) == ("u-1", "u-2")
    assert "- group_context: shared\n" in a.events[0].text, a.events[0].text
    # DM không bị gắn thread
    await a._process_message(tin(chat_id="owner-1", chat_type="dm"))
    assert not a.events[-1].source.get("thread_id")

    # 2. Cấu hình: toàn bộ per_user, riêng một nhóm shared — và ngược lại
    a = adapter({"group_context": "per_user", "group_context_overrides": {"g-chung": "shared"}})
    await a._process_message(tin(chat_id="g-rieng"))
    await a._process_message(tin(chat_id="g-chung"))
    assert not a.events[0].source.get("thread_id") and "- group_context: per_user\n" in a.events[0].text
    assert a.events[1].source["thread_id"] == module.GROUP_SHARED_THREAD
    a = adapter({"group_context_overrides": {"g-rieng": "per_user"}})
    await a._process_message(tin(chat_id="g-rieng"))
    assert not a.events[0].source.get("thread_id")

    # 3. Biến môi trường ghi đè (giống các khoá ZALO_USER_* khác); giá trị lạ → mặc định shared
    os.environ["ZALO_USER_GROUP_CONTEXT"] = "per_user"
    os.environ["ZALO_USER_GROUP_CONTEXT_SHARED_CHATS"] = "g-chung"
    try:
        mode, ov = module._parse_group_context({})
        assert mode == "per_user" and ov == {"g-chung": "shared"}, (mode, ov)
    finally:
        del os.environ["ZALO_USER_GROUP_CONTEXT"], os.environ["ZALO_USER_GROUP_CONTEXT_SHARED_CHATS"]
    assert module._parse_group_context({"group_context": "lung tung"})[0] == "shared"
    assert module._parse_group_context({"group_context": "rieng"})[0] == "per_user"

    os.environ.pop("ZALO_USER_ASSISTANT_NAME", None)
    TEN_TRO_LY = "trợ lý"   # không khai ZALO_USER_ASSISTANT_NAME → gọi chung
    # 4. Trích dẫn ẢNH của trợ lý: nội dung (chú thích ảnh) đi kèm, người viết là "trợ lý", có mã tin được trích
    a = adapter()
    q = {"owner_id": "tro-ly-1", "msg": "", "global_msg_id": "8369992596574", "message_id": "c-1",
         "attach_kind": "Ảnh", "attach_title": "📊 Khu A — Việc chưa xong, đến hạn 20/10"}
    await a._process_message(tin(sender="u-y", text="@trợ lý vì sao ít vậy?", quote=q, implicit_mention=True))
    e = a.events[0]
    assert ('[Reply to tin nhắn của ' + TEN_TRO_LY + ']:' + '\n"[Ảnh] 📊 Khu A — Việc chưa xong, đến hạn 20/10"') in e.text, e.text
    assert e.reply_to_text == "[Ảnh] 📊 Khu A — Việc chưa xong, đến hạn 20/10"
    assert "- reply_to_assistant: true\n" in e.text and "- reply_to_message_id: 8369992596574\n" in e.text, e.text
    # khai tên trợ lý → nhãn mang đúng tên đó
    os.environ["ZALO_USER_ASSISTANT_NAME"] = "Vera"
    try:
        a = adapter()
        await a._process_message(tin(sender="u-y", text="@trợ lý vì sao ít vậy?", quote=q, implicit_mention=True))
        assert "[Reply to tin nhắn của Vera]:" in a.events[0].text, a.events[0].text
    finally:
        del os.environ["ZALO_USER_ASSISTANT_NAME"]
    # trích tin chữ của người khác: giữ như cũ (mã người viết), không có dòng mã tin khi trống
    a = adapter()
    await a._process_message(tin(quote={"owner_id": "u-9", "msg": "số hôm qua", "global_msg_id": "", "message_id": ""}))
    assert '[Reply to tin nhắn của u-9]:\n"số hôm qua"' in a.events[0].text
    assert "reply_to_message_id" not in a.events[0].text
    print("group context + quote tests passed")


asyncio.run(main())
