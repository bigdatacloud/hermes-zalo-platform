"""Nhóm dùng chung MỘT phiên + Hermes THẬT đang bận một lượt.

Chạy với gateway.platforms.base THẬT của Hermes (chỉ có trong container; ngoài container thì bỏ qua):
  docker exec -u 10000 -w /opt/data/plugins/zalo-user hermes /opt/hermes/.venv/bin/python3 tests/test_hermes_busy.py

  H-1  trong lúc một lượt đang chạy, tin của ≥ 3 người khác nhau: Hermes `_queue_text_debounce` chỉ gộp tin CÙNG người gửi —
       người thứ ba (ví dụ câu hỏi có tag) bị BỎ, không log trên DEBUG.
  H-2  tin chờ chạy trong tác vụ con của lượt đầu nên thừa hưởng chính sách trả lời / im của lượt đầu: lượt im đang chạy + câu hỏi
       có tag → câu trả lời bị nuốt; lượt trả lời đang chạy + tin ambient → trợ lý lên tiếng ở tin phải im.
"""
import asyncio
import os
import sys
import types
from pathlib import Path
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin

HERMES = Path("/opt/hermes")
if not (HERMES / "gateway" / "platforms" / "base.py").exists():
    print("SKIP test_hermes_busy: cần Hermes thật (chạy trong container hermes)")
    sys.exit(0)
sys.path.insert(0, str(HERMES))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["ZALO_CHAT_LOG_DB"] = "/tmp/zalo-busy-test.db"

import _modules  # noqa: E402

from gateway.config import Platform, PlatformConfig  # noqa: E402

if "zalo-user" not in Platform._value2member_map_:   # như Hermes làm cho plugin đã đăng ký (gateway/config.py Platform._missing_)
    _pseudo = object.__new__(Platform)
    _pseudo._value_, _pseudo._name_ = "zalo-user", "ZALO_USER"
    Platform._value2member_map_["zalo-user"] = _pseudo
    Platform._member_map_["ZALO_USER"] = _pseudo

os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH", "/tmp/zalo-turn-policy-test_hermes_busy.json")   # KHÔNG ghi sổ chính sách lượt thật
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_hermes_busy.json"   # giám sát nhóm: KHÔNG đọc giam-sat.json / nhom-quet.json thật (gán thẳng — container có thể đã đặt biến)
module = _modules.load("adapter", "zalo_user_adapter_busy_test")

NHOM = "8000000000000000336"      # nhóm làm việc: chữ ambient → process_silent, có tag → process_reply
dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class FakeSidecar:
    async def request(self, payload, timeout=60):
        return {"ok": True, "msg_id": "m1"}


def mo():
    a = module.ZaloUserAdapter(PlatformConfig(enabled=True, extra={"pre_llm_policy_file": str(ROOT / "tests" / "fixtures" / "chinh-sach.mau.json")}))
    a._group_chat_ids = {NHOM}
    a._direct_chat_ids = set()
    a._sidecar = FakeSidecar()
    a._media_capture = types.SimpleNamespace(submit=lambda m: False)
    a._chat_log_submit = lambda m: None
    a._busy_text_mode = "queue"   # như cấu hình Hermes (busy_input_mode: queue)
    a.calls = []
    a.sources = []

    async def handler(event):   # một lượt LLM: ghi lại chữ nhận được + chính sách trả lời ĐANG áp
        a.calls.append((event.text, a._outbound_allowed.get()))
        a.sources.append(event.source)
        await asyncio.sleep(1.5)
        return None
    a.set_message_handler(handler) if hasattr(a, "set_message_handler") else setattr(a, "_message_handler", handler)
    return a


def tin(mid, sender, text, tag=False):
    return {"chat_id": NHOM, "chat_type": "group", "group_name": "Nhóm làm việc", "sender_id": sender, "sender_name": f"Người {sender}",
            "message_id": mid, "msg_type": "webchat", "text": text, "media": [], "is_self": False,
            "was_mentioned": tag, "implicit_mention": False, "quote": None}


async def cho_xong(a, n_luot, han=12.0):
    t = 0.0
    while t < han:
        await asyncio.sleep(0.2)
        t += 0.2
        if len(a.calls) >= n_luot and not getattr(a, "_active_sessions", {}):
            break


def luot_co(a, chu):
    return [(txt, allowed) for txt, allowed in a.calls if chu in (txt or "")]


async def h1_h2_im_roi_hoi():
    a = mo()
    await a._process_message(tin("a1", "111", "việc-A cập nhật tiến độ"))
    await asyncio.sleep(0.2)
    await a._process_message(tin("b1", "222", "việc-B đã xong"))
    await asyncio.sleep(0.05)
    await a._process_message(tin("c1", "333", "việc-C đang chờ vật tư"))
    await asyncio.sleep(0.05)
    await a._process_message(tin("d1", "444", "@trợ lý câu-hỏi-D hôm nay lắp được bao nhiêu?", tag=True))
    await cho_xong(a, 2)
    ok(luot_co(a, "việc-A") and luot_co(a, "việc-A")[0][1] is False, f"lượt đầu (ambient) chạy IM — {[(t[:40], x) for t, x in a.calls]}")
    d = luot_co(a, "câu-hỏi-D")
    ok(bool(d), f"H-1 câu hỏi có tag của người thứ 4 (tới lúc phiên bận) phải tới trợ lý — các lượt: {[(t[-60:], x) for t, x in a.calls]}")
    ok(bool(d) and d[0][1] is True, f"H-2 lượt chứa câu hỏi có tag được TRẢ LỜI (không thừa hưởng chính sách im của lượt đầu) — {[x for _, x in d]}")
    ok(bool(luot_co(a, "việc-B")) and bool(luot_co(a, "việc-C")), "H-1 tin của B, C không mất")


async def h2_hoi_roi_im():
    a = mo()
    await a._process_message(tin("e1", "555", "@trợ lý tổng hợp giúp số tổ 3", tag=True))
    await asyncio.sleep(0.2)
    await a._process_message(tin("f1", "666", "việc-F nói chuyện riêng trong nhóm"))
    await cho_xong(a, 2)
    f = luot_co(a, "việc-F")
    ok(bool(f) and f[0][1] is False, f"H-2 tin ambient tới lúc lượt CÓ TAG đang chạy → lượt của nó vẫn IM — {[(t[-50:], x) for t, x in a.calls]}")


async def tai_nhom_ban():
    """Tải: 3 nhóm, mỗi nhóm 15 người nhắn 30 tin dồn trong ~3 giây (tin có tag) trong khi mỗi lượt LLM chạy 1–3 giây.
    Mọi tin phải tới trợ lý đúng một lần; lượt có tin gắn tag thì được trả lời, lượt toàn tin ambient thì im."""
    import random
    nhoms = ["8000000000000000336", "8000000000000000326", "8000000000000000320"]
    a = mo()
    a._group_chat_ids = set(nhoms)
    rnd = random.Random(15)

    async def handler(event):
        a.calls.append((event.text, a._outbound_allowed.get()))
        await asyncio.sleep(rnd.uniform(1.0, 3.0))
        return None
    a._message_handler = handler
    ke = []
    for g in nhoms:
        for i in range(30):
            tag = rnd.random() < 0.2
            ke.append((rnd.uniform(0, 3.0), g, f"m-{g[-4:]}-{i}", str(1000 + rnd.randrange(15)), tag))
    ke.sort()
    t0 = asyncio.get_running_loop().time()
    for t, g, ma, sender, tag in ke:
        cho = t - (asyncio.get_running_loop().time() - t0)
        if cho > 0:
            await asyncio.sleep(cho)
        m = tin(ma, sender, f"{'@trợ lý ' if tag else ''}nội-dung {ma}#", tag=tag)
        m["chat_id"] = g
        await a._process_message(m)
    het = asyncio.get_running_loop().time() + 60
    while asyncio.get_running_loop().time() < het:
        await asyncio.sleep(0.3)
        if (not getattr(a, "_active_sessions", {}) and not getattr(a, "_pending_messages", {})
                and not a.__dict__.get("_text_debounce")):
            break
    dem_ma = {}
    sai = []
    for txt, allowed in a.calls:
        mas = [x.split("#")[0] for x in (txt or "").split("nội-dung ")[1:]]
        for x in mas:
            dem_ma[x] = dem_ma.get(x, 0) + 1
        co_tag = any(k[4] for k in ke if k[2] in mas)
        if bool(allowed) != co_tag:
            sai.append((mas, allowed))
    thieu = [k[2] for k in ke if dem_ma.get(k[2], 0) == 0]
    lap = [x for x, n in dem_ma.items() if n > 1]
    ok(not thieu and not lap, f"tải nhóm bận: {len(ke)} tin / 3 nhóm / 15 người → tới trợ lý đúng một lần (thiếu {len(thieu)}, lặp {len(lap)}) "
                              f"qua {len(a.calls)} lượt")
    ok(not sai, f"tải nhóm bận: lượt có tin gắn tag được trả lời, lượt toàn tin ambient thì im (sai {len(sai)}: {sai[:2]})")


async def w1_wake_khi_ban():
    """(trợ lý nhóm hỏi trợ lý điều phối): lượt ĐÁNH THỨC của Kanban (sự kiện nội bộ gateway, `gateway/wake.py` deliver_wake →
    MessageEvent internal=True, KHÔNG có zalo_reply_allowed) tới lúc phiên nhóm đang chạy một lượt IM → xếp hàng chạy trong tác vụ
    con của lượt im → thừa hưởng cổng im → câu trả lời của trợ lý điều phối bị nuốt. Sự kiện nội bộ không được thừa hưởng cổng của lượt trước."""
    from gateway.session import SessionSource
    from gateway.wake import deliver_wake
    a = mo()
    await a._process_message(tin("w0", "777", "việc-W ambient đang chạy"))
    await asyncio.sleep(0.2)
    src = SessionSource(platform=Platform("zalo-user"), chat_id=NHOM, chat_type="group",
                        thread_id=module.GROUP_SHARED_THREAD if a._group_context_for(NHOM) == "shared" else None)
    await deliver_wake(a, text="[kanban] Task t_test completed.\nResult: câu-trả-lời-của-sếp", source=src)
    await cho_xong(a, 2)
    w = luot_co(a, "câu-trả-lời-của-sếp")
    ok(bool(w), f"W-1 lượt đánh thức tới trợ lý khi phiên nhóm đang bận — {[(t[:40], x) for t, x in a.calls]}")
    ok(bool(w) and w[0][1] is not False, f"W-1 lượt đánh thức KHÔNG thừa hưởng cổng IM của lượt trước — {[x for _, x in w]}")


async def k1_nguon_nhom_co_parent():
    """phiên nhóm dùng thread chung "nhom". Kanban notifier của Hermes (kanban_watchers_notifier
    `_adapter_for_subscription`) KHÔNG giao báo / đánh thức cho đăng ký kiểu thread thiếu `parent_chat_id` ("has no parent_chat_id
    anchor … will not be delivered" — đo thật phiếu t_e1611654). `kanban_create` lấy parent từ nguồn phiên → nguồn tin nhóm phải
    mang parent_chat_id = chat_id, nếu không trợ lý nhóm hỏi trợ lý điều phối không bao giờ nhận được câu trả lời."""
    a = mo()
    await a._process_message(tin("k1", "888", "@trợ lý hỏi sếp giúp em", tag=True))
    await cho_xong(a, 1)
    src = a.sources[0] if a.sources else None
    ok(src is not None and src.thread_id == module.GROUP_SHARED_THREAD and src.parent_chat_id == NHOM,
       f"K-1 nguồn tin nhóm (thread chung) mang parent_chat_id = chat_id — thread={getattr(src, 'thread_id', None)!r} "
       f"parent={getattr(src, 'parent_chat_id', None)!r}")
    if src is not None:
        import dataclasses
        from gateway.session import build_session_key
        khong_parent = dataclasses.replace(src, parent_chat_id=None)
        ok(build_session_key(src) == build_session_key(khong_parent),
           f"K-1 neo parent KHÔNG đổi khoá phiên nhóm ({build_session_key(src)})")


async def c1_chay_tiep_giu_chinh_sach():
    """gateway chết giữa lượt (SIGKILL / OOM) → Hermes 0.22 tự CHẠY TIẾP lượt dở sau khi khởi động
    (run_startup._schedule_resume_pending_sessions: MessageEvent chữ RỖNG, internal=True, nguồn dựng lại từ origin). Sự kiện nội bộ
    không mang chính sách → bản W-1 mở cổng (None) → lượt IM bị ngắt (nhóm ambient) chạy tiếp lại được NÓI vào nhóm. Plugin phải nhớ
    chính sách của lượt đang chạy QUA lần chết (file) và áp lại cho lượt chạy tiếp; đánh thức Kanban (có chữ) giữ như W-1."""
    from gateway.platforms.base import MessageEvent, MessageType
    tep = Path("/tmp/zalo-turn-policy-test.json")
    tep.unlink(missing_ok=True)
    cu_tep = os.environ.get("ZALO_USER_TURN_POLICY_PATH")
    os.environ["ZALO_USER_TURN_POLICY_PATH"] = str(tep)
    a = mo()
    await a._process_message(tin("c1a", "901", "việc-C1 ambient đang làm"))
    await cho_xong(a, 1)
    src_im = a.sources[0] if a.sources else None
    b = mo()   # "khởi động lại": đối tượng adapter mới, chỉ còn file
    await b.handle_message(MessageEvent(text="", message_type=MessageType.TEXT, source=src_im, internal=True))
    await cho_xong(b, 1)
    ok(bool(b.calls) and b.calls[0][1] is False,
       f"C-1 chạy tiếp lượt IM bị ngắt → vẫn IM (không nói vào nhóm ambient) — {[x for _, x in b.calls]}")
    a2 = mo()
    await a2._process_message(tin("c1b", "902", "@trợ lý câu-hỏi-C1 tổng hợp giúp", tag=True))
    await cho_xong(a2, 1)
    b2 = mo()
    await b2.handle_message(MessageEvent(text="", message_type=MessageType.TEXT, source=a2.sources[0], internal=True))
    await cho_xong(b2, 1)
    ok(bool(b2.calls) and b2.calls[0][1] is not False,
       f"C-1 chạy tiếp lượt TRẢ LỜI bị ngắt → được trả lời — {[x for _, x in b2.calls]}")
    tep.unlink(missing_ok=True)
    b3 = mo()   # không có file (mất / lần đầu): nhóm → im cho chắc (mất một câu trả lời đỡ hơn nói bậy vào nhóm ambient)
    await b3.handle_message(MessageEvent(text="", message_type=MessageType.TEXT, source=src_im, internal=True))
    await cho_xong(b3, 1)
    ok(bool(b3.calls) and b3.calls[0][1] is False, f"C-1 không biết chính sách lượt dở của NHÓM → im — {[x for _, x in b3.calls]}")
    if cu_tep is not None:
        os.environ["ZALO_USER_TURN_POLICY_PATH"] = cu_tep   # các ca sau không được ghi vào sổ thật


class GhiSidecar(FakeSidecar):
    def __init__(self):
        self.gui = []

    async def request(self, payload, timeout=60):
        if payload.get("op") == "send":
            self.gui.append(payload.get("message"))
        return {"ok": True, "msg_id": f"m{len(self.gui)}"}


async def c1b_giao_lai_sau_chet_giu_chinh_sach():
    """gateway chết sau khi LƯU câu trả lời nhưng trước khi gửi → khởi động lại, Hermes giao lại câu đó từ sổ giao nhận
    (run_startup._ledger_crash_left_replies → _redeliver_claimed_obligations, đầu RECOVERED_MARKER) bằng adapter.send NGOÀI lượt →
    cổng H-2 không áp (None). Lượt IM ở nhóm ambient vẫn hay sinh chữ (316 lần cổng chặn trong gateway.log tới) → câu đó lọt
    vào nhóm. Plugin tra chính sách của lượt gần nhất TRƯỚC lần khởi động (sổ , chụp lúc tiến trình nạp sổ lần đầu)."""
    from gateway.delivery_ledger import RECONNECTED_MARKER, RECOVERED_MARKER
    tep = Path("/tmp/zalo-turn-policy-test-c1b.json")
    tep.unlink(missing_ok=True)
    cu_tep = os.environ.get("ZALO_USER_TURN_POLICY_PATH")
    os.environ["ZALO_USER_TURN_POLICY_PATH"] = str(tep)

    def tien_trinh_moi(sidecar):
        module._core._TURN_POLICY_AT_START = None   # tiến trình gateway mới: chưa chụp sổ
        b = mo()
        b._sidecar = sidecar
        return b

    a = mo()
    await a._process_message(tin("c1ba", "911", "việc-C1b ambient đang làm"))
    await cho_xong(a, 1)
    s = GhiSidecar()
    b = tien_trinh_moi(s)
    r = await b.send(NHOM, RECOVERED_MARKER + "Em đã ghi nhận báo cáo tiến độ.")
    ok(r.success and not s.gui, f"C-1b câu của lượt IM được giao lại sau khi chết → KHÔNG vào nhóm — đã gửi {s.gui}")
    await b._process_message(tin("c1bc", "913", "@trợ lý câu-hỏi-C1b-sau-khoi-dong", tag=True))   # lượt MỚI sau khởi động đổi sổ
    await cho_xong(b, 1)
    await b.send(NHOM, RECOVERED_MARKER + "Câu của lượt im trước khi chết.")
    ok(not s.gui, f"C-1b lượt mới sau khởi động (được nói) không làm câu của lượt IM cũ lọt — đã gửi {s.gui}")
    await b.send(NHOM, "Tin chủ động của máy chủ (báo cáo hẹn giờ).")
    await b.send(NHOM, RECONNECTED_MARKER + "Câu trả lời gửi hỏng lúc mất mạng.")
    ok(len(s.gui) == 2, f"tin chủ động ngoài lượt + giao lại khi nối lại (cùng tiến trình, đã qua cổng lúc đầu) vẫn đi — {len(s.gui)} tin")

    a2 = mo()
    await a2._process_message(tin("c1bb", "912", "@trợ lý câu-hỏi-C1b tổng hợp giúp", tag=True))
    await cho_xong(a2, 1)
    s2 = GhiSidecar()
    b2 = tien_trinh_moi(s2)
    await b2.send(NHOM, RECOVERED_MARKER + "Tổng hợp: 3 việc đã xong.")
    ok(len(s2.gui) == 1 and s2.gui[0].startswith(module._RECOVERED_PREFIX_TEXT) and "Tổng hợp" in s2.gui[0],
       f"C-1b câu của lượt ĐƯỢC NÓI được giao lại, đầu tiếng Việt — {s2.gui}")

    tep.unlink(missing_ok=True)
    s3 = GhiSidecar()
    b3 = tien_trinh_moi(s3)
    await b3.send(NHOM, RECOVERED_MARKER + "Không rõ lượt gốc.")
    await b3.send("u-c1b-dm", RECOVERED_MARKER + "Trả lời trong DM.")
    ok(len(s3.gui) == 1 and "DM" in s3.gui[0], f"C-1b không rõ chính sách: NHÓM im, DM vẫn giao — {s3.gui}")
    module._core._TURN_POLICY_AT_START = None
    if cu_tep is not None:
        os.environ["ZALO_USER_TURN_POLICY_PATH"] = cu_tep


async def t100_go_luot_chua_goi():
    """với Hermes THẬT: nhóm có luật process_reply cho tin KHÔNG tag (mô hình tự đánh giá có nên nói) — lượt đó
    không gửi "đang soạn tin" (Hermes _keep_typing gọi send_typing suốt lượt); lượt có tag vẫn gõ. Chuỗi hai chiều: lượt tin chờ chạy trong
    tác vụ con của lượt trước không thừa hưởng cờ giữ gõ / cờ gõ của lượt trước."""
    import json
    import tempfile
    import time as _t
    pol = Path(tempfile.mkdtemp(prefix="zalo-100-")) / "policy.json"
    pol.write_text(json.dumps({"version": 1, "default_action": "auto", "rules": [
        {"name": "t100-ambient-reply", "action": "process_reply", "when": {"chat_ids": [NHOM], "chat_types": ["group"]}}]}), encoding="utf-8")

    class DemGo:
        def __init__(self):
            self.go = []

        async def request(self, payload, timeout=60):
            if payload.get("op") == "typing":
                self.go.append(_t.monotonic())
            return {"ok": True, "msg_id": "m1"}

    def dung():
        a = module.ZaloUserAdapter(PlatformConfig(enabled=True, extra={"pre_llm_policy_file": str(pol)}))
        a._group_chat_ids = {NHOM}
        a._direct_chat_ids = set()
        a._sidecar = DemGo()
        a._media_capture = types.SimpleNamespace(submit=lambda m: False)
        a._chat_log_submit = lambda m: None
        a._busy_text_mode = "queue"
        a.luot = []

        async def handler(event):
            t0 = _t.monotonic()
            await asyncio.sleep(2.5)
            a.luot.append((event.text or "", t0, _t.monotonic()))
            return None
        a.set_message_handler(handler) if hasattr(a, "set_message_handler") else setattr(a, "_message_handler", handler)
        return a

    def go_trong(a, chu):
        return [sum(1 for g in a._sidecar.go if t0 - 0.05 <= g <= t1) for txt, t0, t1 in a.luot if chu in txt]

    a = dung()
    await a._process_message(tin("g1", "111", "việc-G1 cập nhật tiến độ"))
    await a._process_message(tin("g2", "222", "@trợ lý câu-hỏi-G2 hôm nay bao nhiêu?", tag=True))
    t = 0.0
    while t < 15 and len(a.luot) < 2:
        await asyncio.sleep(0.2)
        t += 0.2
    g1, g2 = go_trong(a, "việc-G1"), go_trong(a, "câu-hỏi-G2")
    ok(g1 == [0], f"lượt tin KHÔNG tag (luật cho nói, mô hình tự đánh giá): 0 lần gõ — {g1}")
    ok(bool(g2) and g2[0] >= 1, f"lượt có tag xếp sau lượt đánh giá (tác vụ con): vẫn gõ — {g2}")
    a = dung()
    await a._process_message(tin("h1", "333", "@trợ lý câu-hỏi-H1 tổng hợp giúp", tag=True))
    await a._process_message(tin("h2", "444", "việc-H2 nói chuyện trong nhóm"))
    t = 0.0
    while t < 15 and len(a.luot) < 2:
        await asyncio.sleep(0.2)
        t += 0.2
    h1, h2 = go_trong(a, "câu-hỏi-H1"), go_trong(a, "việc-H2")
    ok(bool(h1) and h1[0] >= 1, f"lượt có tag: gõ — {h1}")
    ok(h2 == [0], f"lượt không tag xếp sau lượt có tag: không thừa hưởng gõ — {h2}")


def canh_phien_ban_hermes():
    """Điểm phụ thuộc phiên bản (kiểm lại khi nâng Hermes): adapter ghi đè _can_merge_text_debounce_events (gộp tin nhiều người,
    HOẶC chính sách NGAY trong hàm — đúng vì mọi chỗ gọi trả True đều gộp thật) và _process_message_background (tin chờ đi qua đây).
    Hermes gọi ở chỗ khác → test đỏ → rà lại hai ghi đè."""
    import inspect
    import gateway.platforms.base as hb
    src = inspect.getsource(hb).splitlines()
    goi, ham = [], None
    for ln in src:
        st = ln.strip()
        if st.startswith("def ") or st.startswith("async def "):
            ham = st.split("def ", 1)[1].split("(", 1)[0]
        if "_can_merge_text_debounce_events(" in ln and not st.startswith("def "):
            goi.append(ham)
    # _pending_takes_text (Hermes 1.x): cùng phép hỏi cho tin chờ, chỉ gọi từ _queue_text_debounce và trả True là gộp thật
    ok(goi and set(goi) <= {"_queue_text_debounce", "_flush_text_debounce_now", "_pending_takes_text"},
       f"Hermes chỉ gọi _can_merge_text_debounce_events trong hai hàm debounce ({sorted(set(goi))})")
    ok(any("self._process_message_background(pending_event" in ln for ln in src),
       "tin chờ của Hermes đi qua self._process_message_background (ghi đè H-2 có hiệu lực)")
    # plugin nhận ra lượt CHẠY TIẾP sau khi chết nhờ hình dạng sự kiện Hermes dựng (internal + chữ rỗng) — Hermes đổi thì đỏ ở đây
    try:
        import gateway.run_startup as rs
        rsrc = inspect.getsource(rs)
    except Exception:  # noqa: BLE001
        rsrc = ""
    ok('MessageEvent(text="", message_type=MessageType.TEXT, source=source, internal=True)' in rsrc,
       "Hermes chạy tiếp lượt dở bằng MessageEvent chữ rỗng + internal=True (C-1 nhận dạng theo đó)")
    # plugin nhận ra câu GIAO LẠI SAU KHI GATEWAY CHẾT nhờ đầu RECOVERED_MARKER của sổ giao nhận (khác RECONNECTED / FLOOD)
    from gateway.delivery_ledger import FLOOD_MARKER, RECONNECTED_MARKER, RECOVERED_MARKER
    ok(bool(module._HERMES_RESTART_RECOVERED_RE.match(RECOVERED_MARKER))
       and not module._HERMES_RESTART_RECOVERED_RE.match(RECONNECTED_MARKER)
       and not module._HERMES_RESTART_RECOVERED_RE.match(FLOOD_MARKER)
       and all(module._HERMES_RECOVERED_RE.match(m) for m in (RECOVERED_MARKER, RECONNECTED_MARKER, FLOOD_MARKER)),
       "đầu giao lại sau khi chết của Hermes khớp mẫu C-1b, khác đầu nối lại / giới hạn tốc độ (S-2 vẫn đổi tiếng Việt cả ba)")


async def main() -> int:
    canh_phien_ban_hermes()
    await h1_h2_im_roi_hoi()
    await h2_hoi_roi_im()
    await w1_wake_khi_ban()
    await k1_nguon_nhom_co_parent()
    await c1_chay_tiep_giu_chinh_sach()
    await c1b_giao_lai_sau_chet_giu_chinh_sach()
    await w1_wake_khi_ban()   # sau đánh thức Kanban (có chữ) vẫn không thừa hưởng cổng im
    await tai_nhom_ban()
    await t100_go_luot_chua_goi()
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
