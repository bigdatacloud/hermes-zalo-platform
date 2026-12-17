""""đang soạn tin" chỉ hiện khi trợ lý THẬT SỰ sắp trả lời.

Máy chạy thật (Hermes 0.22.2 base.py): `_process_message_background` tạo `_keep_typing` bằng asyncio.create_task (task SAO CHÉP ngữ cảnh lúc
tạo) rồi gọi `adapter.send_typing` mỗi 2 giây SUỐT lượt; trước khi gửi câu trả lời cuối thì `pause_typing_for_chat`. Luật nhóm
`process_reply` cho tin KHÔNG tag (`*-ambient-reply`, `*-chu`, `…`) cho mô hình chạy với quyền nói, mô hình tự đánh giá rồi phần
lớn im (NO_REPLY) — nhóm thấy "đang soạn tin" cả phút rồi không có gì.

Ranh giới: lượt NHÓM được nói (`zalo_reply_allowed`) mà tin KHÔNG gọi tới trợ lý (`reply_expected is False` — không tag, không trích tin
trợ lý, không implicit) = lượt đang đánh giá → KHÔNG gõ. Lượt đó gửi ra tin thật đầu tiên (đã quyết nói) → mở gõ cho phần còn lại của lượt.
DM, nhóm có tag / trích, sự kiện nội bộ (Kanban, chạy tiếp lượt dở), MediaBatch, gõ theo phiếu máy chủ: giữ như cũ.
Công tắc: ZALO_USER_TYPING_UNADDRESSED=always → hành vi cũ.

Chạy: python tests/test_typing_luot_chua_goi.py (không cần Hermes thật; ca Hermes thật nằm ở tests/test_hermes_busy.py).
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


class DummyEvent:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class DummyBase:
    """Bắt chước đúng phần Hermes 0.22.2 base.py liên quan: _process_message_background tạo task gõ (create_task — sao chép ngữ cảnh)
    gọi send_typing theo nhịp suốt lượt, chạy handler, dừng gõ (pause) TRƯỚC khi gửi câu trả lời cuối."""
    NHIP = 0.05

    async def _keep_typing(self, chat_id, stop):
        while not stop.is_set():
            if chat_id not in self._typing_paused:
                await self.send_typing(chat_id)
            await asyncio.sleep(self.NHIP)

    async def _process_message_background(self, event, session_key):
        chat = event.source.chat_id
        self.__dict__.setdefault("_typing_paused", set()).discard(chat)
        stop = asyncio.Event()
        task = asyncio.create_task(self._keep_typing(chat, stop))
        try:
            reply = await self._handler(event)
            if reply:
                self._typing_paused.add(chat)          # base.py: pause_typing_for_chat trước lần gửi đầu
                await self.send(chat, reply)
        finally:
            stop.set()
            await task
            self._typing_paused.discard(chat)


class DummyPlatform:
    def __new__(cls, value):
        return value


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
_TMP = tempfile.mkdtemp(prefix="zalo-typing-chua-goi-")
os.environ["ZALO_USER_TURN_POLICY_PATH"] = str(Path(_TMP) / "turn-policy.json")   # KHÔNG ghi sổ chính sách lượt thật
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_typing_luot_chua_goi.json"
os.environ["ZALO_USER_CHAT_TOOLSETS_FILE"] = "/khong-co-thu-muc-chat-toolsets-test/chat-toolsets.json"
os.environ.pop("ZALO_USER_TYPING_UNADDRESSED", None)
module = _modules.load("adapter", "zalo_user_adapter_typing_chua_goi_test")

NHOM = "group-1"
DM = "user-1"
dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class FakeSidecar:
    def __init__(self):
        self.ops = []   # (op, thread_id, mốc: "truoc" | "sau" tin thật đầu tiên)
        self.da_gui = False

    async def request(self, payload, timeout=60):
        op = payload.get("op")
        if op == "send":
            self.da_gui = True
        self.ops.append((op, payload.get("thread_id"), "sau" if self.da_gui else "truoc"))
        return {"ok": True, "msg_id": "m1"}

    def go(self, khi=None):
        return [o for o in self.ops if o[0] == "typing" and (khi is None or o[2] == khi)]


def mo(handler):
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids = {NHOM}
    a._direct_chat_ids = {DM}
    a._sidecar = FakeSidecar()
    a._outbound_allowed = module.ContextVar(f"t_outbound_{id(a)}", default=None)
    a._typing_paused = set()
    a._handler = handler
    module._core.TYPING_MIN_GAP_S = 0.0     # không giãn cách: mỗi nhịp gõ của "Hermes" đều tới sidecar nếu cổng cho
    module._core.TYPING_MAX_PER_S = 1000.0
    return a


def su_kien(a, chat, chat_type, reply_allowed, reply_expected, mid="1"):
    src = types.SimpleNamespace(chat_id=chat, chat_type=chat_type, thread_id=None)
    ev = DummyEvent(text="tin", source=src, message_id=mid)
    if reply_expected is not None:
        ev.reply_expected = reply_expected
    a._register_turn(ev, reply_allowed=reply_allowed, turn={"a": id(a), "chat": chat, "mid": mid, "react": False, "quote": False, "tags": [], "da_ap": False})
    return ev


async def lam_viec(giay=0.3):
    await asyncio.sleep(giay)


async def ca_danh_gia_roi_im():
    """Tin nhóm không tag, luật cho nói, mô hình đánh giá ~0,3 giây rồi NO_REPLY → 0 lần gõ (ĐỎ ở bản cũ: ~6 lần)."""
    async def handler(ev):
        await lam_viec()
        return None
    a = mo(handler)
    await a._process_message_background(su_kien(a, NHOM, "group", True, False), "s1")
    ok(a._sidecar.go() == [], f"lượt đánh giá rồi im: 0 lần gõ — có {len(a._sidecar.go())}")


async def ca_danh_gia_roi_tra_loi_mot_tin():
    """Lượt đánh giá rồi trả lời MỘT tin cuối → vẫn 0 lần gõ trước tin (Hermes dừng gõ ngay trước khi gửi) và tin vẫn đi."""
    async def handler(ev):
        await lam_viec()
        return "câu trả lời"
    a = mo(handler)
    await a._process_message_background(su_kien(a, NHOM, "group", True, False), "s1")
    ok(a._sidecar.go("truoc") == [], f"lượt đánh giá: không gõ trước tin — có {len(a._sidecar.go('truoc'))}")
    ok(any(o[0] == "send" for o in a._sidecar.ops), "câu trả lời vẫn được gửi")


async def ca_danh_gia_roi_noi_giua_luot():
    """Lượt đánh giá gửi một tin thật GIỮA lượt (đã quyết nói, còn làm tiếp) → từ đó gõ lại bình thường."""
    async def handler(ev):
        await lam_viec(0.2)
        await a.send(NHOM, "em đang tra số, chờ em chút")
        await lam_viec(0.3)
        return None
    a = mo(handler)
    await a._process_message_background(su_kien(a, NHOM, "group", True, False), "s1")
    ok(a._sidecar.go("truoc") == [], f"trước tin đầu: 0 lần gõ — có {len(a._sidecar.go('truoc'))}")
    ok(len(a._sidecar.go("sau")) >= 2, f"sau tin đầu: gõ lại — có {len(a._sidecar.go('sau'))}")


async def ca_cam_xuc_khong_mo_go():
    """Chỉ thả cảm xúc (không chữ) không phải 'đã quyết nói' → vẫn không gõ."""
    async def handler(ev):
        await lam_viec(0.15)
        await a.send(NHOM, "<react:like>")
        await lam_viec(0.25)
        return None
    a = mo(handler)
    a._send_reactions = lambda chat, cx: asyncio.sleep(0, result=[])
    await a._process_message_background(su_kien(a, NHOM, "group", True, False), "s1")
    ok(a._sidecar.go() == [], f"chỉ thả cảm xúc: vẫn 0 lần gõ — có {len(a._sidecar.go())}")


async def ca_co_tag_giu_nhu_cu():
    async def handler(ev):
        await lam_viec()
        return "trả lời"
    a = mo(handler)
    await a._process_message_background(su_kien(a, NHOM, "group", True, True), "s1")
    ok(len(a._sidecar.go("truoc")) >= 3, f"nhóm có tag: gõ suốt lượt như cũ — có {len(a._sidecar.go('truoc'))}")


async def ca_dm_giu_nhu_cu():
    async def handler(ev):
        await lam_viec()
        return "trả lời"
    a = mo(handler)
    await a._process_message_background(su_kien(a, DM, "dm", True, True), "s1")
    ok(len(a._sidecar.go("truoc")) >= 3, f"DM: gõ suốt lượt như cũ — có {len(a._sidecar.go('truoc'))}")


async def ca_noi_bo_khong_thua_huong():
    """Sự kiện nội bộ (đánh thức Kanban, có chữ) xếp sau lượt đánh giá chạy trong tác vụ con của lượt đó — không được thừa hưởng
    cờ giữ gõ của lượt trước."""
    a = None

    async def handler(ev):
        await lam_viec(0.2)
        return None
    a = mo(handler)
    hold = module._TURN_TYPING.set({"a": id(a), "chat": NHOM, "giu": True, "bo": 0, "mo": False})   # ngữ cảnh thừa hưởng từ lượt trước
    try:
        ev = DummyEvent(text="kanban xong", source=types.SimpleNamespace(chat_id=NHOM, chat_type="group", thread_id=None),
                        message_id=None, internal=True)
        await a._process_message_background(ev, "s1")
    finally:
        module._TURN_TYPING.reset(hold)
    ok(len(a._sidecar.go()) >= 2, f"sự kiện nội bộ: gõ như cũ — có {len(a._sidecar.go())}")


async def ca_lien_tiep_hai_chieu():
    """Lượt đánh giá rồi lượt có tag (và ngược lại) trong CÙNG chuỗi tác vụ (tin chờ chạy trong tác vụ con của lượt trước)."""
    async def handler(ev):
        await lam_viec(0.25)
        return None
    a = mo(handler)

    async def chuoi(dau, sau):
        await a._process_message_background(dau, "s1")
        n1 = len(a._sidecar.go())
        await a._process_message_background(sau, "s1")
        return n1, len(a._sidecar.go()) - n1
    n1, n2 = await asyncio.create_task(chuoi(su_kien(a, NHOM, "group", True, False), su_kien(a, NHOM, "group", True, True, "2")))
    ok(n1 == 0 and n2 >= 2, f"đánh giá → có tag: lượt 1 không gõ, lượt 2 gõ — {n1}, {n2}")
    a2 = mo(handler)
    a = a2
    n1, n2 = await asyncio.create_task(chuoi(su_kien(a, NHOM, "group", True, True), su_kien(a, NHOM, "group", True, False, "2")))
    ok(n1 >= 2 and n2 == 0, f"có tag → đánh giá: lượt 1 gõ, lượt 2 không gõ — {n1}, {n2}")


async def ca_cong_tac_always():
    async def handler(ev):
        await lam_viec()
        return None
    goc = module._core.TYPING_UNADDRESSED
    module._core.TYPING_UNADDRESSED = "always"
    try:
        a = mo(handler)
        await a._process_message_background(su_kien(a, NHOM, "group", True, False), "s1")
    finally:
        module._core.TYPING_UNADDRESSED = goc
    ok(len(a._sidecar.go()) >= 3, f"công tắc always: hành vi cũ (gõ suốt lượt) — có {len(a._sidecar.go())}")


async def ca_media_batch_van_go():
    """MediaBatch (nhóm bao_dang_soan) gõ qua _MediaBatchSender.typing — không bị cờ giữ của lượt ảnh hưởng."""
    a = mo(None)
    hold = module._TURN_TYPING.set({"a": id(a), "chat": NHOM, "giu": True, "bo": 0, "mo": False})
    try:
        await module._MediaBatchSender(a).typing(NHOM)
        await asyncio.sleep(0.01)
    finally:
        module._TURN_TYPING.reset(hold)
    ok(len(a._sidecar.go()) == 1, f"MediaBatch gõ được dù ngữ cảnh mang cờ giữ — có {len(a._sidecar.go())}")


async def ca_log_dong_tom_tat():
    """Nghiệm thu bằng log: mỗi lượt đánh giá có MỘT dòng INFO tóm tắt (log 'typing OK' bị nén 60 giây / chat nên không dùng được)."""
    import logging

    class Bat(logging.Handler):
        def __init__(self):
            super().__init__()
            self.dong = []

        def emit(self, r):
            self.dong.append(r.getMessage())
    bat = Bat()
    module.logger.addHandler(bat)
    module.logger.setLevel(logging.INFO)

    async def handler(ev):
        await lam_viec(0.2)
        return None
    try:
        a = mo(handler)
        await a._process_message_background(su_kien(a, NHOM, "group", True, False), "s1")
    finally:
        module.logger.removeHandler(bat)
    dong = [d for d in bat.dong if "typing giữ" in d]
    ok(len(dong) == 1 and f"chat={NHOM}" in dong[0] and "bỏ=" in dong[0], f"một dòng 'typing giữ … bỏ=N' cho lượt — {dong}")


async def main() -> int:
    await ca_danh_gia_roi_im()
    await ca_danh_gia_roi_tra_loi_mot_tin()
    await ca_danh_gia_roi_noi_giua_luot()
    await ca_cam_xuc_khong_mo_go()
    await ca_co_tag_giu_nhu_cu()
    await ca_dm_giu_nhu_cu()
    await ca_noi_bo_khong_thua_huong()
    await ca_lien_tiep_hai_chieu()
    await ca_cong_tac_always()
    await ca_media_batch_van_go()
    await ca_log_dong_tom_tat()
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
