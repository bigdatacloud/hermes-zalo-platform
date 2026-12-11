"""Đường nhận tin trong nhóm:

  H-4  ảnh KHÔNG chú thích ở nhóm mẫu: chuỗi href ảnh bị coi là "có chữ" → luật has_text→trả lời gọi LLM cho mọi ảnh (sai "ảnh → im").
  H-3  thành viên thường gõ /new, /stop trong nhóm dùng chung phiên → xoá ngữ cảnh / giết câu trả lời của mọi người.
       Chỉ người quản trị (ZALO_USER_GROUP_ADMIN_IDS + DM đặc quyền) được lệnh điều khiển gateway trong nhóm.
  N-1  media capture + log chat phải chạy NGAY khi tin tới, không chờ sau lượt LLM của tin trước trong cùng chat.
  N-4  DB log chat hỏng: không thử mở lại cho TỪNG tin (mỗi lần một WARNING) — nhớ lỗi 10 phút.
"""
import asyncio
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_outbox import module  # noqa: E402 — nạp adapter.py với gateway giả

ROOT = Path(__file__).resolve().parents[1]
SX = "8000000000000000314"          # nhóm mẫu: luật has_text → trả lời, ảnh → im
ANH_Y = "8000000000000000312"
ANH = "https://photo-stal-2.zdn.vn/gr/jpg/a.jpg"
THUMB = "https://photo-stal-2.zdn.vn/gr/thumb/a.jpg"
dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class Capture:
    def __init__(self):
        self.messages = []

    def submit(self, m):
        self.messages.append(dict(m))
        return True


def mo(admin_dm=()):
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids, a._direct_chat_ids = {SX}, set(admin_dm)
    a._privileged_direct_chat_ids = set(admin_dm)
    a._running = True
    a._outbound_allowed = module.ContextVar("inbound_dispatch", default=None)
    a.allow_all, a.allowed_users, a.self_listen, a._self_id = True, set(), False, "999"
    a._group_context, a._group_context_overrides = "shared", {}
    a._ingress_policy = module.IngressPolicy.from_path(str(ROOT / "tests" / "fixtures" / "chinh-sach.mau.json"))
    a._media_capture = Capture()
    a.build_source = lambda **kw: types.SimpleNamespace(**kw)
    a.log_rows = []
    a._chat_log_submit = lambda m: a.log_rows.append(m.get("message_id"))
    a.events = []

    async def handle_message(event):
        a.events.append(event)
    a.handle_message = handle_message
    return a


def tin(mid, text, *, sender="123", media=None, msg_type="webchat"):
    return {"chat_id": SX, "chat_type": "group", "group_name": "nhóm mẫu", "sender_id": sender, "sender_name": "Tổ trưởng",
            "message_id": mid, "msg_type": msg_type, "text": text, "media": media or [], "is_self": False,
            "was_mentioned": False, "implicit_mention": False, "quote": None}


async def h4() -> None:
    a = mo()
    await a._process_message(tin("p1", ANH, media=[{"type": "link", "url": ANH}, {"type": "thumb", "url": THUMB}], msg_type="chat.photo"))
    ok(a.events == [], "H-4 ảnh KHÔNG chú thích ở nhóm mẫu → không gọi LLM (trước: href ảnh bị coi là có chữ)")
    await a._process_message(tin("p2", "lô 12 bị trầy\n" + ANH, media=[{"type": "link", "url": ANH}], msg_type="chat.photo"))
    ok(len(a.events) == 1, "H-4 ảnh CÓ chú thích → vẫn coi là có chữ (trả lời)")
    await a._process_message(tin("p3", "hôm nay được bao nhiêu bộ?"))
    ok(len(a.events) == 2, "H-4 tin chữ thường → trả lời như cũ")
    await a._process_message(tin("p4", '{"id":123,"catId":7,"type":7}', msg_type="chat.sticker"))
    ok(len(a.events) == 2, "H-4 sticker (nội dung JSON) → không coi là chữ")
    ok(module._policy_has_text(tin("f", "bang.xlsx\nhttps://file-stal-3.dlfl.vn/gr/a/b",
                                   media=[{"type": "link", "url": "https://file-stal-3.dlfl.vn/gr/a/b"}], msg_type="share.file")),
       "H-4 file: tên file vẫn là chữ")


async def h3() -> None:
    a = mo(admin_dm={ANH_Y})
    await a._process_message(tin("c1", "/new"))
    ev = a.events[-1] if a.events else None
    ok(ev is not None and getattr(ev, "allow_gateway_control", True) is False,
       f"H-3 thành viên thường gõ /new trong nhóm → không được điều khiển gateway "
       f"({getattr(ev, 'allow_gateway_control', 'không có trường') if ev else 'không có sự kiện'})")
    ok(ev is not None and ev.text.startswith("[Ngữ cảnh Zalo"), "H-3 /new của thành viên thường là chữ thường (có ngữ cảnh, không phải lệnh)")
    await a._process_message(tin("c2", "/new", sender=ANH_Y))
    ev = a.events[-1]
    ok(getattr(ev, "allow_gateway_control", True) is True and ev.text == "/new", "H-3 người quản trị (DM đặc quyền) gõ /new → vẫn là lệnh")
    module.os.environ["ZALO_USER_GROUP_ADMIN_IDS"] = "555"
    try:
        b = mo()
        await b._process_message(tin("c3", "/stop", sender="555"))
        ok(getattr(b.events[-1], "allow_gateway_control", True) is True, "H-3 ZALO_USER_GROUP_ADMIN_IDS → được lệnh")
    finally:
        del module.os.environ["ZALO_USER_GROUP_ADMIN_IDS"]


async def n1() -> None:
    a = mo()
    chan = asyncio.Event()
    goi = []

    async def cham(m, **kw):   # lượt LLM của tin trước trong cùng chat đang chạy rất lâu
        goi.append((m.get("message_id"), kw))
        await chan.wait()
    a._process_message = cham
    a._dispatch_inbound(tin("q1", ANH, media=[{"type": "link", "url": ANH}], msg_type="chat.photo"))
    a._dispatch_inbound(tin("q2", ANH, media=[{"type": "link", "url": ANH}], msg_type="chat.photo"))
    ok([m["message_id"] for m in a._media_capture.messages] == ["q1", "q2"],
       f"N-1 media capture chạy NGAY khi tin tới, không chờ lượt trước ({[m['message_id'] for m in a._media_capture.messages]})")
    ok(a.log_rows == ["q1", "q2"], f"N-1 log chat ghi NGAY khi tin tới ({a.log_rows})")
    await asyncio.sleep(0.05)
    ok(goi and goi[0][1].get("captured") is True, "N-1 worker không capture lại lần hai (captured=True)")
    chan.set()
    a._running = False
    await module.ZaloUserAdapter._stop_inbound_workers(a)
    c = mo()
    c._dispatch_inbound({**tin("s1", "tin của chính trợ lý"), "is_self": True})
    ok(c._media_capture.messages == [] and c.log_rows == [], "N-1 tin của chính trợ lý (is_self) không capture, không vào hàng")


async def n4() -> None:
    a = mo()
    del a._chat_log_submit
    goi = []

    def hong():
        goi.append(1)
        a._chat_log = None
    a._init_chat_log = hong
    a._chat_log = None
    for i in range(3):
        a._chat_log_write(tin(f"d{i}", "x"))
    ok(len(goi) == 1, f"N-4 DB log hỏng: chỉ thử mở lại một lần trong 10 phút (thử {len(goi)} lần)")


async def s3() -> None:
    """Hermes 0.22 MessageEvent.reply_expected — tin nhóm KHÔNG gọi trợ lý → False (trợ lý im hợp lệ, Hermes không sinh câu
    "The model returned only a silence marker…"); gọi trợ lý (tag / trích tin trợ lý / implicit) → True; DM → True; lượt chính sách im → False."""
    a = mo(admin_dm={ANH_Y})
    await a._process_message(tin("r1", "hôm nay được bao nhiêu bộ?"))
    ok(getattr(a.events[-1], "reply_expected", None) is False, "S-3 tin nhóm không tag / không trích trợ lý → reply_expected False")
    m = tin("r2", "@trợ lý hôm nay bao nhiêu?"); m["was_mentioned"] = True
    await a._process_message(m)
    ok(getattr(a.events[-1], "reply_expected", None) is True, "S-3 tag trợ lý → reply_expected True")
    m = tin("r3", "còn mã nào nữa?"); m["quote"] = {"owner_id": "999", "msg": "Mã A đã xong", "global_msg_id": "g1"}
    await a._process_message(m)
    ok(getattr(a.events[-1], "reply_expected", None) is True, "S-3 trích (trả lời) tin của trợ lý → reply_expected True")
    m = tin("r4", "thế còn hôm qua?"); m["implicit_mention"] = True
    await a._process_message(m)
    ok(getattr(a.events[-1], "reply_expected", None) is True, "S-3 implicit_mention → reply_expected True")
    m = tin("r5", "còn mã nào?"); m["quote"] = {"owner_id": "777", "msg": "tin người khác", "global_msg_id": "g2"}
    await a._process_message(m)
    ok(getattr(a.events[-1], "reply_expected", None) is False, "S-3 trích tin của NGƯỜI KHÁC → reply_expected False")
    d = tin("r6", "em ơi tổng hợp giúp anh", sender=ANH_Y); d.update(chat_id=ANH_Y, chat_type="dm", group_name="")
    await a._process_message(d)
    ok(getattr(a.events[-1], "reply_expected", None) is True, "S-3 DM → reply_expected True")
    # chính sách cho gọi LLM nhưng CẤM nói (process_silent) → trợ lý không được trả lời dù bị tag → False
    import types as _t
    a._ingress_policy = _t.SimpleNamespace(decide=lambda ctx: _t.SimpleNamespace(action="process_silent", rule_name="t", call_llm=True,
                                                                                   reply_allowed=False))
    m = tin("r7", "@trợ lý ghi nhận"); m["was_mentioned"] = True
    await a._process_message(m)
    ok(getattr(a.events[-1], "reply_expected", None) is False, "S-3 lượt chính sách IM (process_silent) dù bị tag → reply_expected False")


async def main() -> int:
    for f in (h4, h3, n1, n4, s3):
        await f()
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
