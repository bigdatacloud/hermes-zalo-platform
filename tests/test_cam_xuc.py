"""THẢ CẢM XÚC: thả vào đúng tin (theo msg_id) thay cho gửi một tin xác nhận, kể cả ở lượt im (tin tag người khác).
Trợ lý viết <react:TÊN> (tin của lượt) hoặc <react:TÊN:MSG_ID>; adapter thả qua lệnh react của sidecar, bỏ token khỏi chữ.
Chạy: python tests/test_cam_xuc.py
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

TMP = Path(tempfile.mkdtemp(prefix="zalo-cam-xuc-"))
os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH", str(TMP / "turn-policy.json"))   # KHÔNG ghi sổ chính sách lượt thật
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_cam_xuc.json"   # không đọc giam-sat.json thật
module = _modules.load("adapter", "zalo_user_adapter_cam_xuc")
from features.ingress_policy import IngressPolicy, PolicyError  # noqa: E402

dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class GhiSidecar:
    """Ghi mọi lệnh; react theo msg_id: '9…' = Zalo từ chối, '8…' = hết giờ (ném TimeoutError), còn lại ok."""

    def __init__(self):
        self.calls = []

    async def request(self, payload, timeout):
        self.calls.append(dict(payload))
        if payload.get("op") == "react":
            mid = payload["msg_id"]
            if mid.startswith("9"):
                return {"ok": False, "error": "Invalid message"}
            if mid.startswith("8"):
                raise asyncio.TimeoutError()
        return {"ok": True, "msg_id": f"s{len(self.calls)}"}

    def lenh(self, op):
        return [c for c in self.calls if c.get("op") == op]


class FakeCapture:
    def submit(self, message):
        return True


TAG_KHAC = r"(?:^|[\s(\[])@[^\s@]"
# Luật kiểu Tổ kỹ thuật: gọi trợ lý → trả lời; tag người KHÁC → im nhưng được thả cảm xúc; nhóm 222222: tag người khác → im, KHÔNG thả.
LUAT = {"version": 1, "default_action": "process_reply", "rules": [
    {"name": "goi", "action": "process_reply", "when": {"chat_types": ["group"], "directed": True}},
    {"name": "tag-khac-111111", "action": "process_silent", "react_allowed": True, "when": {"chat_ids": ["111111"], "text_regex": TAG_KHAC}},
    {"name": "tag-khac", "action": "process_silent", "when": {"text_regex": TAG_KHAC}},
]}


def adapter(tra_loi):
    """tra_loi(event) -> các câu trợ lý gửi trong lượt (gọi a.send TRONG handle_message — cùng ngữ cảnh như Hermes)."""
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids = {"111111", "222222"}
    a._direct_chat_ids = set()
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


def tin(text, mid, chat="111111", mention=False, cli="1763540000123"):
    return {"chat_id": chat, "chat_type": "group", "sender_id": "555666", "sender_name": "Anh An", "text": text, "message_id": mid,
            "cli_msg_id": cli, "group_name": "Tổ kỹ thuật", "is_self": False, "was_mentioned": mention, "implicit_mention": False,
            "quote": None, "mentions": []}


async def main():
    # 1. Tách token: tên + id, trần 3, không trùng; chữ còn lại sạch; chú thích ảnh bỏ token; bảng = 6 icon nhanh của Zalo.
    con, ds = module._split_reactions("<react:like> Dạ em nhận <react:heart:7712345678901>\n<react:like>")
    ok(ds == [("like", ""), ("heart", "7712345678901")] and con == "Dạ em nhận", f"tách token: {ds} {con!r}")
    ok(len(module._split_reactions("a <react:like> <react:heart> <react:haha> <react:wow>")[1]) == 3, "trần 3 cảm xúc / câu")
    ok(module._split_reactions("so sánh a<b và <react:LIKE>")[1] == [], "token sai dạng (chữ hoa) không phải cảm xúc")
    ok(module._strip_markdown("Báo cáo <react:like>") == "Báo cáo ", "chú thích không mang token")
    bang = module._reaction_table()
    ok(set(bang) == {"like", "heart", "haha", "wow", "cry", "angry"} and bang["like"]["chu"] == "👍", "cam-xuc.json = 6 icon nhanh của Zalo")

    # 2. Gọi trợ lý giao việc → chỉ thả 👍 lên CHÍNH tin đó, không gửi tin nào; khối ngữ cảnh có - message_id.
    a = adapter(lambda e: ["<react:like>"])
    await a._process_message(tin("@trợ lý làm báo cáo PW", "7712345678901", mention=True))
    r = a._sidecar.lenh("react")
    ok(len(r) == 1 and r[0]["msg_id"] == "7712345678901" and r[0]["cli_msg_id"] == "1763540000123" and r[0]["icon"] == "like"
       and r[0]["thread_id"] == "111111" and r[0]["type"] == "group", f"thả like đúng tin của lượt: {r}")
    ok(not a._sidecar.lenh("send"), "không gửi tin chữ '👍'")
    ok("- message_id: 7712345678901\n" in a.events[0].text, "khối ngữ cảnh có - message_id")

    # 3. Tin giao việc TAG NGƯỜI KHÁC (lượt im) ở nhóm cho phép → vẫn thả cảm xúc, chữ thì không ra.
    a = adapter(lambda e: ["<react:like> Dạ em ghi nhận"])
    await a._process_message(tin("@Trung kiểm lại đơn AB00001", "7712345678902"))
    ok([c["msg_id"] for c in a._sidecar.lenh("react")] == ["7712345678902"] and not a._sidecar.lenh("send"),
       f"lượt im + react_allowed: thả, không chữ: {a._sidecar.calls}")

    # 4. Cùng loại tin ở nhóm KHÔNG cho phép → không thả, không chữ.
    a = adapter(lambda e: ["<react:like>"])
    await a._process_message(tin("@Trường kiểm lại", "7712345678903", chat="222222"))
    ok(not a._sidecar.calls, f"lượt im không react_allowed: không gì ra Zalo: {a._sidecar.calls}")

    # 5. Chọn cảm xúc theo nội dung + có chữ: thả tim lên tin theo id, chữ gửi không còn token.
    a = adapter(lambda e: ["Cảm ơn anh <react:heart:7712345678904>"])
    await a._process_message(tin("@trợ lý cảm ơn em nhé", "7712345678904", mention=True))
    ok([c["icon"] for c in a._sidecar.lenh("react")] == ["heart"], "thả tim theo id")
    ok([c["message"] for c in a._sidecar.lenh("send")] == ["Cảm ơn anh"], f"chữ không còn token: {a._sidecar.lenh('send')}")

    # 6. id của tin ở CHAT KHÁC → không thả; không còn chữ → gửi '👍' như trước (người giao việc vẫn thấy xác nhận).
    a = adapter(lambda e: ["<react:like:7712345678901>"])
    a._remember_reaction_target(tin("x", "7712345678901", chat="222222"))
    await a._process_message(tin("@trợ lý nhận việc", "7712345678905", mention=True))
    ok(not a._sidecar.lenh("react") and [c["message"] for c in a._sidecar.lenh("send")] == ["👍"],
       f"tin chat khác: không thả, gửi chữ dự phòng: {a._sidecar.calls}")

    # 7. Zalo từ chối → chữ dự phòng; hết giờ → KHÔNG chữ dự phòng (có thể đã thả); send() vẫn báo thành công.
    a = adapter(lambda e: ["<react:like>"])
    await a._process_message(tin("@trợ lý làm", "9712345678906", mention=True))
    ok([c["message"] for c in a._sidecar.lenh("send")] == ["👍"], "Zalo từ chối: gửi '👍'")
    a = adapter(lambda e: ["<react:like>"])
    await a._process_message(tin("@trợ lý làm", "8712345678907", mention=True))
    ok(len(a._sidecar.lenh("react")) == 1 and not a._sidecar.lenh("send"), "hết giờ: không gửi chữ dự phòng")
    ok(all(getattr(k, "success", False) for k in a.ket_qua), "send() báo thành công (Hermes không gửi lại)")

    # 8. Thả lặp cùng cảm xúc lên cùng tin (Hermes gửi lại) → chỉ một lần chạm Zalo.
    a = adapter(lambda e: ["<react:like>", "<react:like>"])
    await a._process_message(tin("@trợ lý làm", "7712345678908", mention=True))
    ok(len(a._sidecar.lenh("react")) == 1 and not a._sidecar.lenh("send"), "không thả lặp")

    # 9. Ngoài lượt (gửi tay / cron) token không kèm id → không thả; tên lạ → bỏ, không chữ.
    a = adapter(lambda e: [])
    await a.send("111111", "<react:like>")
    await a.send("111111", "<react:shit>")
    ok(not a._sidecar.calls, f"ngoài lượt / tên lạ: không gì ra Zalo: {a._sidecar.calls}")

    # 9b. TÊN KHÁC: mô hình viết <react:love:…> (tên Facebook) thay cho heart — trước đây bị bỏ
    # IM LẶNG ("bỏ cảm xúc lạ"), nhóm không thấy tim mà trợ lý nói đã thả. Tên khác khai ở "ten_khac" của bảng → quy về tên chuẩn
    # TRƯỚC khi tra bảng / ghi da_tha / gửi sidecar (sidecar chỉ biết tên chuẩn).
    ok("love" in (bang["heart"].get("ten_khac") or []), "bảng: heart có tên khác 'love'")
    a = adapter(lambda e: ["<react:love:7712345678911>"])
    await a._process_message(tin("Phiếu 11 số đo 11,7", "7712345678911", mention=True))
    r = a._sidecar.lenh("react")
    ok(len(r) == 1 and r[0]["icon"] == "heart" and r[0]["msg_id"] == "7712345678911", f"<react:love:id> → thả heart: {r}")
    ok(not a._sidecar.lenh("send"), "chỉ token: không gửi chữ")
    a = adapter(lambda e: ["<react:heart:7712345678912> <react:love:7712345678912>"])
    await a._process_message(tin("Phiếu 130831", "7712345678912", mention=True))
    ok(len(a._sidecar.lenh("react")) == 1, f"heart + love cùng tin = một lần: {a._sidecar.lenh('react')}")
    ok(module._canonical_reaction(bang, "thumbsup") == "like" and module._canonical_reaction(bang, "shit") is None
       and module._canonical_reaction(bang, "heart") == "heart", "quy tên: thumbsup→like, tên lạ → None, tên chuẩn giữ nguyên")
    # 9c. tên
    # tiếng Việt không dấu mô hình hay viết (token chỉ nhận a-z_) quy về angry / cry; số cân vượt / nhẹ = cảm xúc + chữ cảnh báo cùng lượt.
    ok(module._canonical_reaction(bang, "phan_no") == "angry" and module._canonical_reaction(bang, "khoc") == "cry"
       and module._canonical_reaction(bang, "tuc_gian") == "angry" and module._canonical_reaction(bang, "rage") == "angry",
       "quy tên: phan_no / tuc_gian / rage → angry, khoc → cry")
    a = adapter(lambda e: ["<react:phan_no:7712345678913>" + chr(10) + "**[red]⚠️ MÃ01 (phiếu 12) VƯỢT NGƯỠNG[/red]**"])
    await a._process_message(tin("Phiếu 130883,MÃ01 Dù 50mm", "7712345678913", mention=False))
    r, g = a._sidecar.lenh("react"), a._sidecar.lenh("send")
    ok(len(r) == 1 and r[0]["icon"] == "angry" and r[0]["msg_id"] == "7712345678913" and len(g) == 1 and "VƯỢT NGƯỠNG" in str(g[0])
       and "react" not in str(g[0]), f"vượt: thả angry + gửi chữ cảnh báo, token không ra chữ: {r} {g}")
    a = adapter(lambda e: ["<react:cry:7712345678914> **[orange]⚠️ MÃ01 DƯỚI NGƯỠNG[/orange]**"])
    await a._process_message(tin("Phiếu 130883,MÃ01", "7712345678914", mention=False))
    r = a._sidecar.lenh("react")
    ok(len(r) == 1 and r[0]["icon"] == "cry", f"nhẹ: thả cry: {r}")
    # Không tên khác nào trùng tên chuẩn / trùng nhau giữa hai cảm xúc (một tên một nghĩa).
    khac = [t for v in bang.values() for t in (v.get("ten_khac") or [])]
    ok(len(khac) == len(set(khac)) and not set(khac) & set(bang), f"tên khác không trùng: {khac}")

    # 10. Chính sách: react_allowed chỉ cho process_silent / auto; process_reply luôn thả được; bảng thật: Tổ kỹ thuật bật, BG + KT chưa.
    try:
        IngressPolicy.from_dict({"version": 1, "rules": [{"name": "x", "action": "skip", "react_allowed": True, "when": {"chat_types": ["group"]}}]})
        ok(False, "react_allowed trên skip phải bị từ chối")
    except PolicyError:
        ok(True, "react_allowed trên skip bị từ chối")
    P = IngressPolicy.from_path(ROOT / "tests" / "fixtures" / "chinh-sach.mau.json")
    TT, BG = "8000000000000000322", "8000000000000000331"

    def d(c, t, m=False):
        return P.decide(dict(chat_id=c, chat_type="group", sender_id="1", text=t, was_mentioned=m))

    ok((d(TT, "@Trường check lại").action, d(TT, "@Trường check lại").react_allowed) == ("process_silent", True), "Tổ kỹ thuật tag người khác: im + thả")
    ok(d(TT, "@trợ lý làm", True).react_allowed and d(TT, "ok anh").react_allowed, "Tổ kỹ thuật gọi trợ lý / tin thường: thả được")
    # (sửa trên máy chủ, kéo về repo): bật thả ở lượt im cho cả nhóm vận hành (Tổ kỹ thuật + BG + KT) và Ban quản lý
    ok(d(BG, "@Trường check lại").react_allowed, "Nhóm BG + KT: thả được ở lượt im")
    ok(d("800000000000000332", "@Trường check lại").react_allowed, "Ban quản lý: thả được ở lượt im")

    print(f"KẾT QUẢ: {dem['pass']} PASS, {dem['fail']} FAIL")
    return dem["fail"] == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
