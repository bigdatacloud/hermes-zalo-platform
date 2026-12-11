"""Cầu nối tự tải tệp đính kèm về máy trợ lý (kênh workchat) — đường adapter: chính sách THẬT, máy chủ HTTP giả.

Ca gốc: liên kết ký của máy chủ chat nằm trong chữ; mô hình tự tải bằng urllib → Cloudflare trả 403 "error code: 1010" (chặn User-Agent
``Python-urllib``). Máy chủ giả ở đây cũng trả 403 cho User-Agent đó, và ghi lại User-Agent nhận được.

Bất biến:
    T1  ảnh có dấu fetch=bridge → tải bằng User-Agent của cầu nối (không kèm khoá), giao PHOTO + media_urls tệp trên máy; liên kết không
        còn trong chữ; liên kết không có trong log
    T2  tệp PDF → DOCUMENT, media_types đúng MIME; tệp chữ (.csv) đánh dấu "chưa chép nội dung" (media_text_inlined False)
    T3  tải hỏng (404 / hết giờ / quá cỡ / ảnh hỏng) → vẫn giao tin, có dòng báo; liên kết không còn trong chữ, không có trong log
    T4  nhóm không cho đọc ảnh (strip_media) → KHÔNG tải
    T5  một lần gửi chữ + 2 ảnh + 1 PDF → một lượt, đủ 3 tệp theo thứ tự gửi; gộp ảnh trần + chữ cũng đủ tệp
    T6  mục không có dấu (Zalo, CDN) → không tải, y như cũ
    T7  bộ vận chuyển workchat đánh dấu ảnh / tệp, không đánh dấu tin thoại

Chạy như script: PYTHONIOENCODING=utf-8 python tests/test_attachment_fetch_adapter.py
"""
import asyncio
import os
import sys
import tempfile
import types
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_image_text_merge_adapter import Moi, chu, dung, gui  # noqa: E402
from test_send_batch_adapter import MoiLan, dung_lan, phan, NHOM_K  # noqa: E402
from test_xu_ly_bu import module, tin, KHO  # noqa: E402

from aiohttp import web  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 2000
PDF = b"%PDF-1.4\n" + b"0" * 500
module._core.MessageType = types.SimpleNamespace(TEXT="text", PHOTO="photo", DOCUMENT="document", VIDEO="video", VOICE="voice")
_EXT_MIME = {".jpg": "image/jpeg", ".png": "image/png", ".pdf": "application/pdf"}


class MayChu:
    """Máy chủ tệp giả: 403 "error code: 1010" cho User-Agent Python-urllib (như Cloudflare), ghi lại đầu HTTP nhận được."""

    def __init__(self):
        self.nhan = []

    async def tep(self, req):
        ua = req.headers.get("User-Agent", "")
        self.nhan.append({"id": req.match_info["id"], "ua": ua, "auth": req.headers.get("Authorization")})
        if ua.startswith("Python-urllib"):
            return web.Response(status=403, text="error code: 1010")
        fid = req.match_info["id"]
        if fid.startswith("mat"):
            return web.Response(status=404, text="not found")
        if fid.startswith("cham"):
            await asyncio.sleep(3)
        if fid.startswith("hong"):
            return web.Response(body=b"<html>not an image</html>", content_type="image/jpeg")
        if fid.startswith("to"):
            return web.Response(body=JPEG * 200, content_type="image/jpeg")
        if fid.endswith("csv"):
            return web.Response(body=b"ma,ton\nA1,10\n", content_type="text/csv")
        if fid.endswith("pdf"):
            return web.Response(body=PDF, content_type="application/pdf")
        return web.Response(body=JPEG, content_type="image/jpeg")

    async def __aenter__(self):
        app = web.Application()
        app.router.add_get("/api/files/{id}", self.tep)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        await self.runner.cleanup()

    def url(self, fid):
        return f"http://127.0.0.1:{self.port}/api/files/{fid}?exp=1795571358&sig=bi-mat-khong-duoc-lo"


def anh_wc(srv, chat, mid, fid, ten="phieu.jpg", **them):
    """Tin ảnh như bộ vận chuyển workchat đưa ra (liên kết ký trong chữ + media có dấu fetch=bridge)."""
    url = srv.url(fid)
    return tin(chat, mid, text=url, msg_type="chat.photo", tep={"ten": ten, "duoi": ten.rsplit(".", 1)[-1], "co": len(JPEG)},
               media=[{"type": "link", "url": url, "fetch": "bridge", "name": ten, "mime": _EXT_MIME.get(Path(ten).suffix, ""), "size": None}],
               **them)


def tep_wc(srv, chat, mid, fid, ten="bao-cao.pdf", **them):
    url = srv.url(fid)
    return tin(chat, mid, text=f"{ten}\n{url}", msg_type="share.file", tep={"ten": ten, "duoi": "pdf", "co": len(PDF)},
               media=[{"type": "link", "url": url, "fetch": "bridge", "name": ten, "mime": "application/pdf", "size": len(PDF)}], **them)


class Cache:
    """Bộ lưu cache giả thay cache_media_bytes_async của gateway: ảnh không hợp lệ → None (như gateway)."""

    def __init__(self, tmp):
        self.dir = tmp / "cache"
        self.dir.mkdir()
        self.n = 0

    async def __call__(self, data, *, filename="", mime_type="", default_kind=None):
        ext = Path(filename).suffix.lower()
        mime = mime_type or _EXT_MIME.get(ext, "application/octet-stream")
        kind = "image" if mime.startswith("image/") else "document"
        if kind == "image" and not data.startswith(b"\xff\xd8"):
            return None
        self.n += 1
        p = self.dir / f"{self.n}_{filename}"
        p.write_bytes(data)
        return types.SimpleNamespace(path=str(p), media_type=mime, kind=kind)


def _lap(tmp):
    cache = Cache(tmp)
    module._core._cache_media_bytes_async = cache
    module._core._gateway_media_max_bytes = None
    return cache


def _khong_lo(c, ev, srv):
    lo = [m for _, m in c.cap.rows if "sig=" in m or str(srv.port) in m]
    assert not lo, f"liên kết lọt vào log: {lo}"
    assert "sig=" not in ev.text, ev.text


# ---- T1 ---------------------------------------------------------------------------------------------------------------------------
def test_t1_anh_tai_bang_ua_cau_noi(tmp):
    cache = _lap(tmp)
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            async with MayChu() as srv:
                # đối chứng: urllib (cách mô hình tự tải) bị máy chủ giả chặn y như Cloudflare
                def urllib_tai():
                    try:
                        urllib.request.urlopen(srv.url("a1"), timeout=5)
                        return 200
                    except urllib.error.HTTPError as e:
                        return e.code
                assert await asyncio.to_thread(urllib_tai) == 403
                srv.nhan.clear()
                await gui(c.a, anh_wc(srv, KHO, "7100000000001", "a1", was_mentioned=True))
                await dung_lan(c)
                assert [x["ua"] for x in srv.nhan] == ["chat-bridge/1.0"] and srv.nhan[0]["auth"] is None, srv.nhan
                ev = c.a.events[-1]
                assert ev.message_type == "photo", ev.message_type
                assert len(ev.media_urls) == 1 and Path(ev.media_urls[0]).read_bytes() == JPEG
                assert ev.media_types == ["image/jpeg"]
                assert "[Ảnh 1: phieu.jpg]" in ev.text, ev.text
                _khong_lo(c, ev, srv)
                assert c.cap.co(f"attachment fetch chat={KHO} ok=1 failed=0")
        asyncio.run(chay())
    assert cache.n == 1


def test_t1b_ua_cau_hinh_duoc(tmp):
    _lap(tmp)
    os.environ["CHAT_BRIDGE_ATTACHMENT_USER_AGENT"] = "example-bridge/2.0"
    try:
        with MoiLan(tmp, nhom=None) as c:
            async def chay():
                async with MayChu() as srv:
                    await gui(c.a, anh_wc(srv, KHO, "7110000000001", "a1", was_mentioned=True))
                    await dung_lan(c)
                    assert [x["ua"] for x in srv.nhan] == ["example-bridge/2.0"], srv.nhan
            asyncio.run(chay())
    finally:
        os.environ.pop("CHAT_BRIDGE_ATTACHMENT_USER_AGENT", None)


# ---- T2 ---------------------------------------------------------------------------------------------------------------------------
def test_t2_tep_pdf(tmp):
    _lap(tmp)
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            async with MayChu() as srv:
                await gui(c.a, tep_wc(srv, KHO, "7200000000001", "f-pdf", was_mentioned=True))
                await dung_lan(c)
                ev = c.a.events[-1]
                assert ev.message_type == "document" and ev.media_types == ["application/pdf"], (ev.message_type, ev.media_types)
                assert Path(ev.media_urls[0]).read_bytes() == PDF
                assert "[Tệp 1: bao-cao.pdf]" in ev.text, ev.text
                _khong_lo(c, ev, srv)
        asyncio.run(chay())


def test_t2b_tep_chu_khong_bao_da_chep_noi_dung(tmp):
    _lap(tmp)
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            async with MayChu() as srv:
                m = tep_wc(srv, KHO, "7210000000001", "f-csv", ten="bang-ke.csv", was_mentioned=True)
                m["media"][0]["mime"] = "text/csv"
                await gui(c.a, m)
                await dung_lan(c)
                ev = c.a.events[-1]
                assert ev.message_type == "document" and ev.media_types == ["text/csv"], (ev.message_type, ev.media_types)
                assert ev.media_text_inlined == [False], "nội dung KHÔNG chép vào chữ: gateway phải bảo mô hình tự đọc tệp"
        asyncio.run(chay())


# ---- T3 ---------------------------------------------------------------------------------------------------------------------------
def test_t3_tai_hong_van_giao_tin(tmp):
    _lap(tmp)
    os.environ["CHAT_BRIDGE_ATTACHMENT_TIMEOUT_S"] = "1"
    os.environ["CHAT_BRIDGE_ATTACHMENT_MAX_BYTES"] = "100000"
    try:
        for fid, mid in (("mat1", "7300000000001"), ("cham1", "7300000000002"), ("to1", "7300000000003"), ("hong1", "7300000000004")):
            with MoiLan(tmp / fid if (tmp / fid).mkdir() is None else tmp, nhom=None) as c:
                async def chay():
                    async with MayChu() as srv:
                        await gui(c.a, anh_wc(srv, KHO, mid, fid, was_mentioned=True))
                        await asyncio.sleep(1.5 if fid.startswith("cham") else 0)
                        await dung_lan(c)
                        assert len(c.a.events) == 1, (fid, "tin không được rơi")
                        ev = c.a.events[-1]
                        assert ev.message_type == "text" and ev.media_urls == [], (fid, ev.message_type)
                        assert "không tải được về máy trợ lý" in ev.text and "'phieu.jpg'" in ev.text, (fid, ev.text)
                        _khong_lo(c, ev, srv)
                        assert c.cap.co("attachment fetch failed"), fid
                asyncio.run(chay())
    finally:
        os.environ.pop("CHAT_BRIDGE_ATTACHMENT_TIMEOUT_S", None)
        os.environ.pop("CHAT_BRIDGE_ATTACHMENT_MAX_BYTES", None)


def test_t3b_gateway_thieu_ham_luu(tmp):
    _lap(tmp)
    module._core._cache_media_bytes_async = None
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            async with MayChu() as srv:
                await gui(c.a, anh_wc(srv, KHO, "7310000000001", "a1", was_mentioned=True))
                await dung_lan(c)
                assert "không tải được về máy trợ lý" in c.a.events[-1].text
        asyncio.run(chay())


# ---- T4 ---------------------------------------------------------------------------------------------------------------------------
def test_t4_strip_media_khong_tai(tmp):
    _lap(tmp)
    with MoiLan(tmp, nhom=None) as c:
        c.a._group_chat_ids.add(NHOM_K)
        async def chay():
            async with MayChu() as srv:
                m = anh_wc(srv, NHOM_K, "7400000000001", "a1", was_mentioned=True)
                m["text"] = "máy nén kêu to\n" + m["text"]
                await gui(c.a, m)
                await dung_lan(c)
                assert srv.nhan == [], f"nhóm không cho đọc ảnh mà vẫn tải: {srv.nhan}"
                assert c.cap.co("strip_media=1"), "ca này phải đi đường strip_media"
                for ev in c.a.events:
                    assert getattr(ev, "media_urls", []) == [] and "sig=" not in ev.text
        asyncio.run(chay())


# ---- T5 ---------------------------------------------------------------------------------------------------------------------------
def test_t5_mot_lan_gui_du_moi_tep(tmp):
    _lap(tmp)
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            async with MayChu() as srv:
                await gui(c.a, phan(tep_wc(srv, KHO, "7500000000004", "f-pdf"), 3, total=4),
                          phan(anh_wc(srv, KHO, "7500000000003", "a3", ten="b.jpg"), 2, total=4),
                          phan(chu(KHO, "7500000000001", "xem giúp hai ảnh và báo cáo", was_mentioned=True), 0, total=4),
                          phan(anh_wc(srv, KHO, "7500000000002", "a2", ten="a.jpg"), 1, total=4))
                await dung_lan(c)
                assert len(c.a.events) == 1, len(c.a.events)
                ev = c.a.events[0]
                assert sorted(x["id"] for x in srv.nhan) == ["a2", "a3", "f-pdf"] and {x["ua"] for x in srv.nhan} == {"chat-bridge/1.0"}
                assert ev.message_type == "photo" and ev.media_types == ["image/jpeg", "image/jpeg", "application/pdf"], ev.media_types
                assert [Path(p).name.split("_", 1)[1] for p in ev.media_urls] == ["a.jpg", "b.jpg", "bao-cao.pdf"], ev.media_urls
                than = ev.text.partition("[Nội dung tin nhắn]")[2]
                vi_tri = [than.index(x) for x in ("xem giúp", "[Ảnh 1: a.jpg]", "[Ảnh 2: b.jpg]", "[Tệp 3: bao-cao.pdf]")]
                assert vi_tri == sorted(vi_tri), than
                _khong_lo(c, ev, srv)
        asyncio.run(chay())


def test_t5b_gop_anh_tran_va_chu_139(tmp):
    _lap(tmp)
    with Moi(tmp, nhom=[KHO]) as c:
        async def chay():
            async with MayChu() as srv:
                await gui(c.a, anh_wc(srv, KHO, "7510000000001", "a1", ten="a.jpg"), anh_wc(srv, KHO, "7510000000002", "a2", ten="b.jpg"),
                          chu(KHO, "7510000000003", "hai phiếu nhập", was_mentioned=True))
                await dung(c)
                assert len(c.a.events) == 1, len(c.a.events)
                ev = c.a.events[0]
                assert "- gop_tin: 3" in ev.text and ev.message_type == "photo", ev.text
                assert [Path(p).name.split("_", 1)[1] for p in ev.media_urls] == ["a.jpg", "b.jpg"], ev.media_urls
                assert "[Ảnh 1: a.jpg]" in ev.text and "[Ảnh 2: b.jpg]" in ev.text
                _khong_lo(c, ev, srv)
        asyncio.run(chay())


# ---- T6 ---------------------------------------------------------------------------------------------------------------------------
def test_t6_khong_dau_y_het_cu(tmp):
    _lap(tmp)
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            async with MayChu() as srv:
                m = anh_wc(srv, KHO, "7600000000001", "a1", was_mentioned=True)
                m["media"] = [{"type": "link", "url": m["media"][0]["url"]}]   # như Zalo: không có dấu fetch
                await gui(c.a, m)
                await dung_lan(c)
                assert srv.nhan == []
                ev = c.a.events[-1]
                assert ev.message_type == "text" and ev.media_urls == [] and srv.url("a1") in ev.text
        asyncio.run(chay())


# ---- T7 ---------------------------------------------------------------------------------------------------------------------------
def test_t7_bo_van_chuyen_danh_dau(tmp):
    from transports.workchat import transport as wc

    class Api:
        async def call(self, method, path, **kw):
            return 200, {"url": "https://chat.test" + path.replace("/link", "?sig=x")}

    t = wc.WorkchatTransport.__new__(wc.WorkchatTransport)
    t.api, t._convs, t.self_user = Api(), {"c1": {"kind": "group", "name": "Kho"}}, "bot"
    t.ids = types.SimpleNamespace(chat=lambda x: "9" + "1" * 18, user=lambda x: "7" + "1" * 18, msg=lambda x, c: "8" + "1" * 18)

    async def khong_tag(*a, **k):
        return []
    t._inbound_mentions = khong_tag

    async def chay():
        out = {}
        for ten, f in (("anh", {"id": "f1", "name": "a.jpg", "mime": "image/jpeg", "size": 10}),
                       ("pdf", {"id": "f2", "name": "b.pdf", "mime": "application/pdf", "size": 20}),
                       ("thoai", {"id": "f3", "name": "v.m4a", "mime": "audio/mp4", "size": 30, "duration_ms": 1200})):
            out[ten] = await t.normalize({"id": "m" + ten, "conversation_id": "c1", "sender_id": "u1", "text": "", "file": f, "created_at": 1})
        return out
    out = asyncio.run(chay())
    assert out["anh"]["media"][0]["fetch"] == "bridge" and out["anh"]["media"][0]["mime"] == "image/jpeg"
    assert out["pdf"]["media"][0]["fetch"] == "bridge" and out["pdf"]["media"][0]["name"] == "b.pdf" and out["pdf"]["media"][0]["size"] == 20
    assert "fetch" not in out["thoai"]["media"][0], "tin thoại giữ đường tải của gateway"


def _chay_het() -> int:
    ds = [(ten, f) for ten, f in sorted(globals().items()) if ten.startswith("test_") and callable(f)]
    dat = truot = 0
    goc = module._core._cache_media_bytes_async, module._core._gateway_media_max_bytes
    for ten, f in ds:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            try:
                f(Path(tmp))
                dat += 1
                print("PASS", ten)
            except Exception as exc:  # noqa: BLE001
                truot += 1
                import traceback
                print("FAIL", ten, "—", repr(exc))
                traceback.print_exc(limit=4)
            finally:
                module._core._cache_media_bytes_async, module._core._gateway_media_max_bytes = goc
    print(f"== {dat} PASS / {truot} FAIL")
    return 1 if truot else 0


if __name__ == "__main__":
    raise SystemExit(_chay_het())
