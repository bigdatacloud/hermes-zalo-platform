"""Tin đến đi qua CỔNG NHẬN THẬT của Hermes ≥ 1.0 (GatewayRunner + kho phiên bền + lượt chạy thật); chỉ mô hình và kênh là giả.

Vì sao cần: từ 1.0 mỗi tin phải lập được bản ghi bền (gateway/session_envelope.py) trước khi chạy — trường lạ nào cũng làm CẢ TIN bị từ chối
(`invalid_params`), và lượt chạy trong tác vụ của kho phiên trên sự kiện dựng lại từ bản ghi đó. test_hermes_busy.py thay hàm xử lý tin nên
không chạm tới cổng này. Hermes < 1.0 (không có session_envelope): các ca vẫn chạy trên đường cũ — cùng một kỳ vọng.

Chạy trong container Hermes: python tests/test_hermes_admission.py
"""
import asyncio
import base64
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import _co_lap_so_chat  # noqa: F401 — sổ chat vào thư mục tạm, trước khi nạp mã plugin

HERMES = Path(os.environ.get("HERMES_SRC", "/opt/hermes"))
if not (HERMES / "gateway" / "run.py").exists():
    print("SKIP test_hermes_admission: cần Hermes thật (chạy trong container hermes)")
    sys.exit(0)
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERMES), str(ROOT)]
HOME = Path(os.environ.get("THU_HOME") or tempfile.mkdtemp(prefix="hermes-admission-"))
os.environ.update(HERMES_HOME=str(HOME), HOME=str(HOME), ZALO_USER_TURN_POLICY_PATH=str(HOME / "turn-policy.json"),
                  ZALO_GIAM_SAT_FILE="/khong-co/giam-sat.json", ZALO_USER_CHAT_TOOLSETS_FILE="/khong-co/chat-toolsets.json",
                  OPENAI_API_KEY="khoa-gia",   # KHÔNG đặt ALLOW_ALL_USERS, không thay hàm kiểm quyền: quyền phải qua được cả cổng nhận thật
                  ZALO_USER_HOME_CHANNEL="9000000000000000009")
import _modules  # noqa: E402

NHOM = "8000000000000000336"      # chữ không tag → process_silent, có tag → process_reply
NHOM2 = "8000000000000000326"
NHOM3 = "8000000000000000777"     # nhóm trả lời cả tin không tag
QUAN_TRI = "9000000000000000009"
DM = "9000000000000000001"
TEP = {"/anh.png": base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="),
       "/so-lieu.csv": b"ma,so\nM-trongtep,1\n"}
dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class MoHinh(BaseHTTPRequestHandler):
    """Mô hình giả: trả `TRA-LOI <các mã M-… trong tin người dùng cuối>`, chậm TRE giây để tin sau rơi vào lúc phiên bận."""
    TRE = 1.2

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path in TEP:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            self.wfile.write(TEP[self.path])
            return
        self._json({"data": [{"id": "gia", "object": "model"}]})

    def _json(self, d):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(d).encode())

    def do_POST(self):
        import re
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        cuoi = next((m.get("content") for m in reversed(req.get("messages", [])) if m.get("role") == "user"), "")
        ma = sorted(set(re.findall(r"M-\w+", json.dumps(cuoi))))
        if "messages" in req:
            self.server.goi.append(ma)
            self.server.chu.append(json.dumps(cuoi, ensure_ascii=False))
        time.sleep(self.TRE)
        chu = "TRA-LOI " + " ".join(ma)
        goc = {"id": "c1", "model": "gia", "created": 1}
        dung = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        if not req.get("stream"):
            return self._json({**goc, "object": "chat.completion", "usage": dung, "choices": [
                {"index": 0, "message": {"role": "assistant", "content": chu}, "finish_reason": "stop"}]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta, xong in (({"role": "assistant", "content": chu}, None), ({}, "stop")):
            self.wfile.write(("data: " + json.dumps({**goc, "object": "chat.completion.chunk", "choices": [
                {"index": 0, "delta": delta, "finish_reason": xong}]}) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


class Kenh:
    def __init__(self):
        self.ops = []

    async def request(self, payload, timeout=60):
        self.ops.append(payload)
        return {"ok": True, "msg_id": f"m{len(self.ops)}"}

    def gui(self, chat):
        return [str(o.get("message")) for o in self.ops if o.get("op") == "send" and str(o.get("thread_id")) == chat]

    def go(self, chat):
        return [o for o in self.ops if o.get("op") == "typing" and str(o.get("thread_id")) == chat]


def tin(mid, sender, text, tag=False, chat=NHOM, loai="group", **kw):
    return {"chat_id": chat, "chat_type": loai, "group_name": "Nhóm" if loai == "group" else "", "sender_id": sender,
            "sender_name": f"Người {sender}", "message_id": mid, "msg_type": "webchat", "text": text, "media": [], "is_self": False,
            "was_mentioned": tag, "implicit_mention": False, "quote": None, **kw}


def co_tep(may, ten, mime):
    url = f"http://127.0.0.1:{may.server_port}/{ten}"
    return {"msg_type": "chat.photo" if mime.startswith("image/") else "share.file",
            "media": [{"type": "link", "url": url, "fetch": "bridge", "name": ten, "mime": mime, "size": len(TEP["/" + ten])}]}, url


async def cho(dk, han=25.0):
    het = time.monotonic() + han
    while time.monotonic() < het:
        if dk():
            return True
        await asyncio.sleep(0.05)
    return False


async def dung(may):
    mau = json.loads((ROOT / "tests" / "fixtures" / "chinh-sach.mau.json").read_text(encoding="utf-8"))
    mau["rules"].insert(0, {"name": "khong-can-tag", "action": "process_reply", "when": {"chat_ids": [NHOM3], "chat_types": ["group"], "has_text": True}})
    (HOME / "chinh-sach.json").write_text(json.dumps(mau), encoding="utf-8")
    from gateway.config import Platform, PlatformConfig
    if "zalo-user" not in Platform._value2member_map_:
        p = object.__new__(Platform)
        p._value_, p._name_ = "zalo-user", "ZALO_USER"
        Platform._value2member_map_["zalo-user"] = p
        Platform._member_map_["ZALO_USER"] = p
    module = _modules.load("adapter", "zalo_user_adapter_admission_test")
    from gateway.run import GatewayRunner
    runner = GatewayRunner()
    moi = importlib.util.find_spec("gateway.session_envelope") is not None
    if moi:
        from gateway.session_authority import initialize_session_authority
        await initialize_session_authority(runner, profile_id="default", instance_id="thu")
    print(f"Hermes {'≥ 1.0 (cổng bản ghi bền)' if moi else '< 1.0 (đường cũ)'}")
    nen = Platform("zalo-user")
    a = module.ZaloUserAdapter(PlatformConfig(enabled=True, extra={
        "pre_llm_policy_file": str(HOME / "chinh-sach.json")}))
    a._group_chat_ids, a._direct_chat_ids = {NHOM, NHOM2, NHOM3}, {DM, QUAN_TRI}
    a._allowed_chats = {NHOM, NHOM2, NHOM3, DM, QUAN_TRI}
    a._groups = {c: {"allow_from": ["*"]} for c in a._group_chat_ids}
    k = a.transport = a._sidecar = Kenh()
    a._media_capture = types.SimpleNamespace(submit=lambda m: False)
    quyet = HOME / "quyet-dinh.json"    # sổ chat rút gọn: chỉ dấu quyết định, bền qua tiến trình

    def ghi_dau(m, viec, *args):
        if viec == "note_decision":
            d0 = json.loads(quyet.read_text()) if quyet.exists() else {}
            quyet.write_text(json.dumps({**d0, str(m["message_id"]): args[0]}))
    a._chat_log_submit, a._chat_log_note = lambda m: None, ghi_dau
    a._chat_log_for = lambda *x: types.SimpleNamespace(decision=lambda mid: json.loads(quyet.read_text()).get(mid) if quyet.exists() else None)
    a._busy_text_mode = "queue"
    a.gateway_runner = runner
    runner.adapters[nen] = a
    if hasattr(runner, "_wire_adapter_handlers"):
        runner._wire_adapter_handlers(a)
    else:
        a.set_message_handler(runner._handle_message)
        a.set_busy_session_handler(runner._handle_active_session_busy_message)
        a.set_session_store(runner.session_store)

    def co(chat, ma):
        return any(ma in t for t in k.gui(chat))

    def da_goi(ma):
        return any(ma in x for x in may.goi)

    return types.SimpleNamespace(a=a, k=k, co=co, da_goi=da_goi, moi=moi, runner=runner, module=module)


async def chay(may):
    d = await dung(may)
    for ten in ("allow_all", "allowed_users"):
        ok(not getattr(d.a, ten), f"bài kiểm không mở cửa cho mọi người ({ten} rỗng)")
    a, k, co, da_goi, moi = d.a, d.k, d.co, d.da_goi, d.moi

    # 1. tin riêng và tin nhóm có tag: được trả lời
    await a._process_message(tin("101", "11", "chào M-dm", chat=DM, loai="dm"))
    ok(await cho(lambda: co(DM, "M-dm")), f"tin riêng → có câu trả lời ({k.gui(DM)})")
    await a._process_message(tin("102", "11", "@trợ lý M-tag", tag=True))
    ok(await cho(lambda: co(NHOM, "M-tag")), f"tin nhóm có tag → có câu trả lời ({k.gui(NHOM)})")
    ok(len([t for t in k.gui(NHOM) if "M-tag" in t]) == 1, "trả lời đúng một lần")
    await cho(lambda: not a._active_sessions, 10)

    # 1b. chat ngoài danh sách cho phép: không tới mô hình; chính sách mở cửa thì adapter không nhận quyền về mình
    await a._process_message(tin("190", "11", "@trợ lý M-la", tag=True, chat="8000000000000000999"))
    await a._process_message(tin("191", "19", "chào M-nguoila", chat="9000000000000000777", loai="dm"))
    await asyncio.sleep(2)
    ok(not da_goi("M-la") and not da_goi("M-nguoila"), "nhóm lạ, người lạ nhắn riêng → không tới mô hình")
    a._dm_policy = "open"
    ok(a.authorization_is_upstream is False, "chính sách không phải danh sách cho phép → không nhận quyền về mình")
    a._dm_policy = "allowlist"

    # 1c. câu báo lỗi của Hermes (chữ cũ lẫn mới) → tiếng Việt, không phải im
    for cau in ("Sorry, I encountered an error.", "⚠️ Something went wrong and I couldn't finish this reply. Use /retry to try again."):
        n_nhom, n_rieng = len(k.gui(NHOM)), len(k.gui(DM))
        await a.send(NHOM, cau)
        await a.send(DM, cau)
        ok(all("Em gặp lỗi" in t for t in (k.gui(NHOM)[n_nhom:] or [""]) + (k.gui(DM)[n_rieng:] or [""])), f"câu lỗi Hermes → tiếng Việt ({k.gui(NHOM)[n_nhom:]})")

    # 2. nhóm, không tag: mô hình chạy, không gửi gì, không hiện đang soạn
    truoc, go = len(k.gui(NHOM)), len(k.go(NHOM))
    await a._process_message(tin("103", "12", "nói chuyện riêng M-im"))
    ok(await cho(lambda: da_goi("M-im")), "tin nhóm không tag → mô hình vẫn chạy")
    await cho(lambda: not a._active_sessions, 10)
    await asyncio.sleep(1.0)
    ok(len(k.gui(NHOM)) == truoc and len(k.go(NHOM)) == go, f"tin nhóm không tag → không gửi, không gõ ({k.gui(NHOM)[truoc:]})")

    # 3. phiên bận: im đang chạy, người khác tag
    await a._process_message(tin("104", "13", "chuyện riêng M-im2"))
    await cho(lambda: da_goi("M-im2"), 10)
    await a._process_message(tin("105", "14", "@trợ lý M-hoi2", tag=True))
    cu = "" if moi else " [Hermes < 1.0: hạn chế đã biết, không tính]"   # bản cũ chạy tin chờ NỐI trong lượt đang chạy → dùng chính sách lượt đầu
    ok(await cho(lambda: co(NHOM, "M-hoi2"), 25 if moi else 5) or not moi, f"lượt im đang chạy, người khác tag → câu hỏi được trả lời{cu} ({k.gui(NHOM)})")
    await asyncio.sleep(1.0)
    ok(not any("M-im2" in t and "M-hoi2" not in t for t in k.gui(NHOM)), "câu trả lời của lượt im không lọt")
    await cho(lambda: not a._active_sessions, 10)

    # 4. phiên bận: lượt được hỏi đang chạy, người khác nói chuyện riêng
    await a._process_message(tin("106", "15", "@trợ lý M-hoi3", tag=True))
    await cho(lambda: da_goi("M-hoi3"), 10)
    await a._process_message(tin("107", "16", "chuyện riêng M-im3"))
    ok(await cho(lambda: co(NHOM, "M-hoi3")), "lượt được hỏi vẫn trả lời")
    ok(await cho(lambda: da_goi("M-im3")), "tin chuyện riêng tới lúc bận vẫn tới mô hình")
    await asyncio.sleep(2.5)
    ok(not co(NHOM, "M-im3") or not moi, f"chuyện riêng tới lúc bận → vẫn im{cu} ({k.gui(NHOM)})")

    # 5. ba người nối đuôi lúc bận: im, hỏi, im — mỗi lượt theo đúng chính sách của nó
    await a._process_message(tin("108", "17", "@trợ lý M-hoi4", tag=True))
    await cho(lambda: da_goi("M-hoi4"), 10)
    for mid, ng, chu, tag in (("109", "18", "chuyện riêng M-im4", False), ("110", "19", "@trợ lý M-hoi5", True),
                              ("111", "20", "chuyện riêng M-im5", False)):
        await a._process_message(tin(mid, ng, chu, tag=tag))
    ok(await cho(lambda: co(NHOM, "M-hoi4") and co(NHOM, "M-hoi5")), f"cả hai câu hỏi được trả lời ({k.gui(NHOM)[-4:]})")
    ok(await cho(lambda: da_goi("M-im4") and da_goi("M-im5")), "hai tin chuyện riêng đều tới mô hình")
    await asyncio.sleep(2.5)
    ok(not any(("M-im4" in t or "M-im5" in t) and "M-hoi" not in t for t in k.gui(NHOM)), "không lượt im nào nói ra nhóm")

    # 6. cùng một người: chuyện riêng rồi tag ngay (Hermes gộp hai tin) → được trả lời
    await a._process_message(tin("112", "21", "@trợ lý M-hoi6", tag=True))
    await cho(lambda: da_goi("M-hoi6"), 10)
    await a._process_message(tin("113", "22", "bổ sung M-a7"))
    await a._process_message(tin("114", "22", "@trợ lý M-b7", tag=True))
    ok(await cho(lambda: co(NHOM, "M-b7")), f"gộp tin của một người, có tag → được trả lời ({k.gui(NHOM)[-3:]})")

    # 7. ảnh, tệp, tin thoại, trích tin: bản ghi bền nhận được và nội dung tới mô hình
    for mid, ten, mime, ma in (("120", "anh.png", "image/png", "M-anh"), ("121", "so-lieu.csv", "text/csv", "M-tepden")):
        them, url = co_tep(may, ten, mime)
        await a._process_message(tin(mid, "11", f"xem giúp {ma}\n{url}", chat=DM, loai="dm", **them))
        ok(await cho(lambda: co(DM, ma)), f"tin có {ten} → có câu trả lời ({k.gui(DM)[-1:]})")
        thay = [c for c in may.chu if ma in c]
        ok(any(ten.split(".")[0] in c or "image" in c for c in thay) and not any(url in c for c in thay), f"{ten}: mô hình được giao tệp, không phải liên kết ({[c[:420] for c in thay]})")
    am = HOME / "thoai.ogg"
    am.write_bytes(b"OggS" + bytes(200))

    async def tai_thoai(url, ext=".ogg"):
        return str(am)
    d.module._cache_audio_from_url = tai_thoai
    await a._process_message(tin("122", "11", "ghi chú M-thoai", chat=DM, loai="dm", msg_type="chat.voice", media=[{"type": "link", "url": "https://x.test/a.ogg"}]))
    ok(await cho(lambda: co(DM, "M-thoai")), f"tin thoại → có câu trả lời ({k.gui(DM)[-1:]})")
    await a._process_message(tin("123", "11", "@trợ lý M-trich", tag=True, quote={"owner_id": "15", "msg": "câu gốc M-goc", "message_id": "106", "global_msg_id": "106"}))
    ok(await cho(lambda: co(NHOM, "M-trich")) and any("M-goc" in c and "M-trich" in c for c in may.chu), "tin trích tin khác → trả lời, mô hình thấy câu được trích")
    await cho(lambda: not a._active_sessions, 10)

    loi = [t for c in (NHOM, DM) for t in k.gui(c) if "refused" in t or "invalid_params" in t or "Sorry" in t]
    ok(not loi, f"không câu từ chối / lỗi nào của Hermes ra chat ({loi})")
    await cho(lambda: not a._active_sessions, 10)


async def chet_giua_chung(may):
    """Pha 1 (tiến trình con): hai lượt đang chạy — một có tag, một im — thì tiến trình bị giết."""
    d = await dung(may)
    await d.a._process_message(tin("201", "31", "@trợ lý M-matco tổng hợp giúp", tag=True))
    await d.a._process_message(tin("202", "32", "chuyện riêng M-matim", chat=NHOM2))
    await d.a._process_message(tin("205", "33", "hỏi không tag M-mathoi", chat=NHOM3))
    them, url = co_tep(may, "anh.png", "image/png")
    await d.a._process_message(tin("208", "11", f"đọc ảnh M-matanh\n{url}", chat=DM, loai="dm", **them))
    await cho(lambda: all(d.da_goi(m) for m in ("M-matco", "M-matim", "M-mathoi", "M-matanh")), 20)
    await d.a._process_message(tin("206", "34", "hỏi tiếp M-chohoi", chat=NHOM3))     # đang xếp hàng sau lượt sắp mất
    await d.a._process_message(tin("207", "35", "chuyện riêng M-choim", chat=NHOM2))
    await asyncio.sleep(0.2)
    sys.stdout.flush()
    os.kill(os.getpid(), 9)


async def sau_khi_chet(may):
    """Pha 2: tiến trình mới trên cùng kho phiên. Cuộc chat không được nằm im chờ người gõ /discard."""
    d = await dung(may)
    a, k = d.a, d.k
    a._reply_recovery_config = lambda: None
    ok(a._maybe_release_lost_turns() is False, "chưa tới nhịp thì chưa quét")
    # tin mới tới TRƯỚC nhịp quét: câu "paused" của Hermes phải kích hoạt mở lại, tin mới được trả lời
    await a._process_message(tin("203", "33", "@trợ lý M-moi", tag=True))
    ok(await cho(lambda: d.co(NHOM, "M-moi")), f"nhóm bị khoá: tin mới vẫn được trả lời, không cần /discard ({k.gui(NHOM)})")
    nhan = [t for t in k.gui(NHOM) if "ngắt giữa chừng" in t]
    ok(len(nhan) == 1 and "M-matco" in nhan[0], f"người hỏi bị lỡ được nhắn gửi lại, đúng một lần ({nhan})")
    ok(any(o.get("quote_id") == "201" or "201" in json.dumps(o.get("quote") or "") or "201" in json.dumps(o) for o in k.ops
           if o.get("op") == "send" and "ngắt giữa chừng" in str(o.get("message"))), "câu nhắn trích đúng tin bị lỡ")
    ok(not k.gui(NHOM2), f"nhóm có lượt IM bị lỡ: không nhắn gì vào nhóm ({k.gui(NHOM2)})")
    bao = k.gui(QUAN_TRI)
    ok(len(bao) == 1 and "4/4" in bao[0] and "M-matco" in bao[0], f"quản trị nhận đúng một cảnh báo gộp ({bao})")
    ok(not any("paused" in t or "discard" in t for c in (NHOM, NHOM2, QUAN_TRI) for t in k.gui(c)), "không câu tiếng Anh nào của Hermes ra chat")
    ok(sum("M-matco" in x and "M-moi" not in x for x in may.goi) == 0, f"lượt mất KHÔNG chạy lại ({may.goi})")
    n3 = k.gui(NHOM3)
    ok(await cho(lambda: d.co(NHOM3, "M-chohoi")), f"nhóm không cần tag: tin xếp hàng trước lúc chết vẫn được trả lời ({n3})")
    ok(len([t for t in k.gui(NHOM3) if "ngắt giữa chừng" in t and "M-mathoi" in t]) == 1, "nhóm không cần tag: người hỏi được nhắn gửi lại")
    ok(await cho(lambda: d.da_goi("M-choim")) and not d.co(NHOM2, "M-choim"), "nhóm có tin im xếp hàng trước lúc chết: chạy, không nói")
    await a._process_message(tin("204", "32", "@trợ lý M-nhom2", tag=True, chat=NHOM2))
    ok(await cho(lambda: d.co(NHOM2, "M-nhom2")), "nhóm kia cũng chạy tiếp được")
    # tin phát lại (xử lý bù) cùng mã với lượt đã mất: Hermes không được coi là gửi trùng
    await a._process_message(tin("201", "31", "@trợ lý M-phatlai tổng hợp giúp", tag=True, _xu_ly_bu="thử", _xu_ly_bu_lan=1))
    ok(await cho(lambda: d.co(NHOM, "M-phatlai")), "tin phát lại cùng mã vẫn tới trợ lý")
    ok(len([t for t in k.gui(DM) if "ngắt giữa chừng" in t and "M-matanh" in t and "http" not in t]) == 1, f"lượt có ảnh bị mất: người hỏi được nhắn gửi lại ({k.gui(DM)})")
    n_dm = len(k.gui(DM))
    # câu "không nhận được tin": nhóm im, quản trị được báo; chat riêng nhận câu tiếng Việt
    n = len(k.gui(QUAN_TRI))
    cau = "⚠️ Hermes refused this message (invalid_params), so it was not saved or answered. Ask the operator to check gateway.log."
    truoc = len(k.gui(NHOM))
    await a.send(NHOM, cau)
    await a.send(NHOM, cau)
    await a.send(DM, cau)
    ok(len(k.gui(NHOM)) == truoc and len(k.gui(QUAN_TRI)) == n + 2 and "không vào được trợ lý" in k.gui(QUAN_TRI)[-1],
       f"tin bị từ chối: quản trị được báo một lần mỗi chat ({k.gui(QUAN_TRI)[n:]})")
    ok(len(k.gui(DM)) == n_dm + 1 and "Hermes" not in k.gui(DM)[-1] and "nhắn lại" in k.gui(DM)[-1], f"chat riêng nhận câu tiếng Việt ({k.gui(DM)})")


def main() -> int:
    pha = os.environ.get("THU_PHA", "")
    may = ThreadingHTTPServer(("127.0.0.1", 0), MoHinh)
    may.goi, may.chu = [], []
    threading.Thread(target=may.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{may.server_port}/v1"
    os.environ["OPENAI_BASE_URL"] = url
    (HOME / "config.yaml").write_text(
        f"model:\n  default: gia\n  provider: custom\n  base_url: {url}\n  context_length: 200000\n"
        f"auxiliary:\n  title_generation:\n    enabled: false\nterminal:\n  cwd: {HOME}\n"
        "display:\n  busy_input_mode: queue\ngroup_sessions_per_user: false\n", encoding="utf-8")
    if pha == "chet":
        asyncio.run(chet_giua_chung(may))
        return 1
    if pha == "sau":
        asyncio.run(sau_khi_chet(may))
        print(f"== sau khi chết: {dem['pass']} PASS / {dem['fail']} FAIL")
        return 1 if dem["fail"] else 0
    asyncio.run(chay(may))
    if importlib.util.find_spec("gateway.session_envelope") is not None:
        import subprocess
        kho = tempfile.mkdtemp(prefix="hermes-admission-chet-")
        for p in ("chet", "sau"):
            r = subprocess.run([sys.executable, __file__], env={**os.environ, "THU_PHA": p, "THU_HOME": kho}, stdin=subprocess.DEVNULL, timeout=150)
            if p == "chet":
                ok(r.returncode == -9, f"tiến trình bị giết giữa lượt (rc={r.returncode})")
            else:
                ok(r.returncode == 0, "sau khi chết: mọi ca đạt")
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    rc = 1
    try:
        rc = main()
    finally:
        sys.stdout.flush()
        os._exit(rc)   # tác vụ nền của Hermes không được giữ tiến trình lại
