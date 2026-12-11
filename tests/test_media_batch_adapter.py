"""Nối module media_batch vào adapter zalo-user.

  - tin của nhóm có cấu hình → adapter ĐƯA cho MediaBatch.xu_ly_tin (việc nền, không chặn đường nhận tin, lỗi không lan ra)
  - nhóm không cấu hình / không có tệp cấu hình → adapter không làm gì thêm
  - gửi tin / tệp của MediaBatch đi bằng CHÍNH send / send_document của adapter (GROUP GUARD vẫn áp), thành công = SendResult.success
  - khởi động: nạp media-batch.json (ZALO_MEDIA_BATCH_FILE), khôi phục đợt dở trên đĩa, chạy vòng tick; tắt: dừng vòng tick

Chạy: python tests/test_media_batch_adapter.py
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_outbox import DummySendResult, module  # noqa: E402 — nạp adapter.py với gateway giả

ROOT = Path(__file__).resolve().parents[1]
NHOM = "8000000000000000279"
dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class MbGia:
    """MediaBatch giả: ghi lại lời gọi."""

    def __init__(self, nhom=(NHOM,), loi=None):
        self.nhom, self.loi, self.tin, self.tick_n, self.khoi_phuc_n = set(nhom), loi, [], 0, 0
        self.go_n, self.loi_go = 0, None

    async def nhip_go(self):
        self.go_n += 1
        if self.loi_go:
            raise self.loi_go

    def co_nhom(self, chat_id):
        return str(chat_id) in self.nhom

    async def xu_ly_tin(self, m):
        self.tin.append(dict(m))
        if self.loi:
            raise self.loi
        return True

    async def tick(self):
        self.tick_n += 1

    async def khoi_phuc(self):
        self.khoi_phuc_n += 1


def adapter(mb=None):
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._media_batch = mb
    a._media_capture = types_capture()
    a._chat_log_submit = lambda m: None
    a._directory_group_name = lambda cid: ""
    return a


def types_capture():
    class C:
        def submit(self, m):
            return True
    return C()


def tin(chat=NHOM, mid="m1", media=True):
    return {"chat_id": chat, "chat_type": "group", "message_id": mid, "msg_type": "chat.photo" if media else "webchat",
            "text": "", "media": [{"type": "link", "url": "https://photo-stal-1.zdn.vn/a.jpg"}] if media else [], "is_self": False}


async def chuyen_tin() -> None:
    mb = MbGia()
    a = adapter(mb)
    a._capture_inbound(tin())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    ok(len(mb.tin) == 1 and mb.tin[0]["message_id"] == "m1", "tin nhóm có cấu hình → đưa cho MediaBatch.xu_ly_tin (đúng một lần)")
    a._capture_inbound(tin(chat="999"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    ok(len(mb.tin) == 1, "nhóm KHÔNG có cấu hình → không đưa (không sinh việc nền cho mọi tin)")
    mb2 = MbGia(loi=RuntimeError("hỏng"))
    b = adapter(mb2)
    try:
        b._capture_inbound(tin())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        ok(len(mb2.tin) == 1, "MediaBatch ném lỗi → đường nhận tin KHÔNG sập (việc nền nuốt lỗi)")
    except Exception as exc:  # noqa: BLE001
        ok(False, f"lỗi của MediaBatch lan ra đường nhận tin: {exc!r}")
    c = adapter(None)
    try:
        c._capture_inbound(tin())
        ok(True, "chưa cấu hình media-batch (_media_batch=None) → bỏ qua, không lỗi")
    except Exception as exc:  # noqa: BLE001
        ok(False, f"_media_batch=None làm hỏng _capture_inbound: {exc!r}")
    d = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)   # adapter dựng trước khi có thuộc tính (test cũ): không có _media_batch
    d._media_capture, d._chat_log_submit, d._directory_group_name = types_capture(), (lambda m: None), (lambda cid: "")
    try:
        d._capture_inbound(tin())
        ok(True, "adapter không có thuộc tính _media_batch (khởi tạo kiểu cũ) → bỏ qua, không lỗi")
    except Exception as exc:  # noqa: BLE001
        ok(False, f"thiếu thuộc tính _media_batch làm hỏng _capture_inbound: {exc!r}")


async def gui() -> None:
    a = adapter(None)
    goi = []

    async def send(chat_id, content, reply_to=None, metadata=None):
        goi.append(("send", chat_id, content))
        return DummySendResult(success=bool(a.tot))

    async def send_document(chat_id, file_path, caption=None, **kw):
        goi.append(("doc", chat_id, file_path, caption))
        return DummySendResult(success=bool(a.tot))
    a.send, a.send_document, a.tot = send, send_document, True
    s = module._MediaBatchSender(a)
    ok(await s.send_text(NHOM, "xin chào") is True and goi[-1] == ("send", NHOM, "xin chào"), "send_text → adapter.send, thành công = True")
    ok(await s.send_file(NHOM, "/x/a.pdf", "cap") is True and goi[-1] == ("doc", NHOM, "/x/a.pdf", "cap"), "send_file → adapter.send_document, thành công = True")
    a.tot = False
    ok(await s.send_text(NHOM, "x") is False and await s.send_file(NHOM, "/x/a.pdf", "c") is False, "SendResult thất bại → False (để MediaBatch hẹn thử lại)")


async def cho(dieu_kien, toi_da=5.0) -> None:
    """Chờ tới khi điều kiện đúng (không ngủ cố định — máy bận thì tick chậm, test không được flaky)."""
    han = asyncio.get_running_loop().time() + toi_da
    while not dieu_kien() and asyncio.get_running_loop().time() < han:
        await asyncio.sleep(0.01)


async def ngu_canh() -> None:
    """Tin gửi ra của MediaBatch là GIAO CHỦ ĐỘNG: không được thừa hưởng ngữ cảnh "im" (_outbound_allowed=False) của lượt nhóm ambient
    đã sinh ra việc nền (task sao chép ngữ cảnh lúc tạo) — nếu không, câu "Đã xóa N ảnh" / PDF bị nuốt mà MediaBatch vẫn tưởng đã gửi."""
    a = adapter(None)
    a._outbound_allowed = module.ContextVar("t_media_batch", default=None)
    thay = []

    async def send(chat_id, content, reply_to=None, metadata=None):
        thay.append(a._outbound_allowed.get())
        return DummySendResult(success=True)

    async def send_document(chat_id, file_path, caption=None, **kw):
        thay.append(a._outbound_allowed.get())
        return DummySendResult(success=True)
    a.send, a.send_document = send, send_document
    a._outbound_allowed.set(False)
    s = module._MediaBatchSender(a)
    await s.send_text(NHOM, "x")
    await s.send_file(NHOM, "/x/a.pdf", "c")
    ok(thay == [None, None], f"gửi ra thấy ngữ cảnh 'giao chủ động' (None), không phải 'im' (False): {thay}")
    ok(a._outbound_allowed.get() is False, "không làm đổi ngữ cảnh của bên gọi sau khi gửi xong")
    b = adapter(None)   # adapter dựng kiểu cũ, không có _outbound_allowed → vẫn gửi được
    b.send, b.send_document = send, send_document
    ok(await module._MediaBatchSender(b).send_text(NHOM, "x") is True, "adapter không có _outbound_allowed → vẫn gửi")


async def go_chu() -> None:
    """"Đang soạn tin" của MediaBatch là việc chủ động: đi bằng CHÍNH send_typing của adapter, ở ngữ cảnh 'giao chủ động' (send_typing bỏ qua khi
    _outbound_allowed=False — mà việc nền của MediaBatch được sinh từ lượt nhóm ambient nên sao chép ngữ cảnh 'im'). Lỗi gõ không lan ra."""
    a = adapter(None)
    a._outbound_allowed = module.ContextVar("t_go", default=None)
    thay = []

    async def send_typing(chat_id, metadata=None):
        thay.append((chat_id, a._outbound_allowed.get()))
    a.send_typing = send_typing
    a._outbound_allowed.set(False)
    s = module._MediaBatchSender(a)
    await s.typing(NHOM)
    ok(thay == [(NHOM, None)], f"typing → adapter.send_typing ở ngữ cảnh 'giao chủ động' (None), không phải 'im' (False): {thay}")
    ok(a._outbound_allowed.get() is False, "không làm đổi ngữ cảnh của bên gọi sau khi gõ xong")

    async def hong(chat_id, metadata=None):
        raise RuntimeError("sidecar chết")
    a.send_typing = hong
    try:
        await s.typing(NHOM)
        ok(True, "send_typing ném lỗi → bên gửi nuốt lỗi (gõ chỉ là phụ)")
    except Exception as exc:  # noqa: BLE001
        ok(False, f"lỗi gõ lan ra: {exc!r}")


async def vong_go() -> None:
    os.environ["ZALO_MEDIA_BATCH_TYPING_S"] = "0.01"
    try:
        a = adapter(None)
        gia = MbGia()
        a._media_batch_create = lambda: gia
        os.environ["ZALO_MEDIA_BATCH_TICK_S"] = "0.01"
        await a._media_batch_start()
        await cho(lambda: gia.go_n >= 3)
        ok(gia.go_n >= 3, f"vòng gõ chạy riêng theo ZALO_MEDIA_BATCH_TYPING_S ({gia.go_n} lần, nhịp 0,01 giây)")
        await a._media_batch_stop()
        ok(a.__dict__.get("_media_batch_typing_task") is None and a._media_batch_task is None, "tắt: cả vòng tick lẫn vòng gõ đã dừng")
        n = gia.go_n
        await asyncio.sleep(0.05)
        ok(gia.go_n == n, "sau khi tắt không còn gõ")
        b = adapter(None)
        hong = MbGia()
        hong.loi_go = RuntimeError("gõ hỏng")
        b._media_batch_create = lambda: hong
        await b._media_batch_start()
        await cho(lambda: hong.go_n >= 3)
        song = not b._media_batch_typing_task.done()
        await b._media_batch_stop()
        ok(song and hong.go_n >= 3, f"nhip_go ném lỗi → vòng gõ KHÔNG chết ({hong.go_n} lần)")
    finally:
        os.environ.pop("ZALO_MEDIA_BATCH_TYPING_S", None)
        os.environ.pop("ZALO_MEDIA_BATCH_TICK_S", None)


async def vong_doi() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cau = Path(tmp) / "media-batch.json"
        cau.write_text(json.dumps({"phien_ban": 1, "nhom": {NHOM: {
            "thu_muc": str(Path(tmp) / "mb"), "lenh": ["/bin/true", "{anh_dir}", "{ra_tien_to}"],
            "dong_y": ["ok"], "cdn_hop_le": [".zdn.vn"],
            "chu": {"gui_bao_cao": "g {n} {p}", "hoi_xoa": "h {n}", "da_xoa": "x {n}", "tu_xoa": "t {n}", "loi_gui": "l", "khong_tai_duoc": "k {k}"}}}}),
            encoding="utf-8")
        os.environ["ZALO_MEDIA_BATCH_FILE"], os.environ["ZALO_MEDIA_BATCH_TICK_S"] = str(cau), "0.01"
        try:
            a = adapter(None)
            await a._media_batch_start()
            ok(a._media_batch is not None and a._media_batch.co_nhom(NHOM), "khởi động: nạp media-batch.json → có nhóm cấu hình")
            ok(a.__dict__.get("_media_batch_task") is not None and not a._media_batch_task.done(), "khởi động: vòng tick đang chạy")
            await a._media_batch_stop()
            ok(a._media_batch_task is None, "tắt: vòng tick đã dừng")
            # có MediaBatch giả → khôi phục 1 lần + tick lặp
            b = adapter(None)
            gia = MbGia()
            b._media_batch_create = lambda: gia
            await b._media_batch_start()
            await cho(lambda: gia.tick_n >= 3)
            await b._media_batch_stop()
            ok(gia.khoi_phuc_n == 1, f"khởi động: khôi phục đợt dở trên đĩa đúng 1 lần ({gia.khoi_phuc_n})")
            ok(gia.tick_n >= 3, f"vòng tick lặp theo ZALO_MEDIA_BATCH_TICK_S (đủ {gia.tick_n} lần, nhịp 0,01 giây)")
            # tick ném lỗi → vòng KHÔNG chết
            c = adapter(None)
            hong = MbGia()

            async def tick_hong():
                hong.tick_n += 1
                raise RuntimeError("tick hỏng")
            hong.tick = tick_hong
            c._media_batch_create = lambda: hong
            await c._media_batch_start()
            await cho(lambda: hong.tick_n >= 3)
            sống = not c._media_batch_task.done()
            await c._media_batch_stop()
            ok(sống and hong.tick_n >= 3, f"tick ném lỗi → vòng vẫn chạy tiếp ({hong.tick_n} lần)")
        finally:
            os.environ.pop("ZALO_MEDIA_BATCH_FILE", None)
            os.environ.pop("ZALO_MEDIA_BATCH_TICK_S", None)
        # không có tệp cấu hình / không có nhóm → không bật gì
        os.environ["ZALO_MEDIA_BATCH_FILE"] = str(Path(tmp) / "khong-co.json")
        try:
            d = adapter(None)
            await d._media_batch_start()
            ok(d._media_batch is None and d.__dict__.get("_media_batch_task") is None, "thiếu tệp cấu hình → không bật gì (không vòng tick thừa)")
            await d._media_batch_stop()
            ok(True, "tắt khi chưa bật → không lỗi")
        finally:
            os.environ.pop("ZALO_MEDIA_BATCH_FILE", None)


async def main() -> None:
    await chuyen_tin()
    await gui()
    await ngu_canh()
    await go_chu()
    await vong_go()
    await vong_doi()


asyncio.run(main())
print(f"media batch adapter tests: {dem['pass']} pass / {dem['fail']} fail")
sys.exit(1 if dem["fail"] else 0)
