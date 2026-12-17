"""Gộp ảnh trần + tin chữ của cùng người gửi — đường adapter: chính sách THẬT (pre-llm-policy.json), sổ chat thật (thư mục tạm),
bộ dò xử lý bù trên state.db giả. bất biến B1–B11.

Chạy như script (container không có pytest): in PASS / FAIL, mã thoát 1 khi có FAIL.
"""
import asyncio
import json
import logging
import os
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_xu_ly_bu import (module, xlb, m_log, moi_truong, state_db, luot, tin, TRA_LOI, KHO, NGUOI)  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
G2, GS = "8000000000000000344", "800000000000000345"
BA_NHOM = {KHO: "mot", G2: "hai", GS: "ba"}
SX = "8000000000000000314"   # nhóm mẫu: luật ảnh → im (skip), chữ → trả lời
NGUOI2 = "200000000000000009"
ENV = "CHAT_BRIDGE_IMAGE_TEXT_MERGE_FILE"


def anh(chat, mid, *, sender=NGUOI, ts=None, **them):
    url = f"https://photo-stal-2.zdn.vn/gr/jpg/{mid}.jpg"
    return tin(chat, mid, text=url, ts=ts, sender_id=sender, msg_type="chat.photo", media=[{"type": "link", "url": url}], **them)


def chu(chat, mid, text="xuất 12 bộ cho cont 5", *, sender=NGUOI, **them):
    return tin(chat, mid, text=text, sender_id=sender, **them)


class Moi:
    """Môi trường test_xu_ly_bu + tệp gộp ảnh + đồng hồ giả."""

    def __init__(self, tmp, nhom=None, xlb_nhom=None):
        self.ctx = moi_truong(tmp)
        self.tmp, self.nhom, self.xlb_nhom = tmp, nhom, xlb_nhom

    def __enter__(self):
        c = self.ctx.__enter__()
        c.a._group_chat_ids |= {G2, GS, SX}
        c.gop = self.tmp / "image-text-merge.json"
        self._cu = os.environ.get(ENV)
        os.environ[ENV] = str(c.gop)
        if self.nhom is not None:
            c.gop.write_text(json.dumps({"version": 1, "utc_offset": "+07:00", "groups": {g: {} for g in self.nhom}}), encoding="utf-8")
        nhom_bu = self.xlb_nhom if self.xlb_nhom is not None else (self.nhom or [])
        c.xlb.write_text(json.dumps({"version": 1, "mode": "dry_run", "groups": {g: {"state_db": str(c.state)} for g in nhom_bu}}),
                         encoding="utf-8")
        c.dong_ho = [1000.0]
        c.a._image_text_merge_now = lambda: c.dong_ho[0]
        return c

    def __exit__(self, *exc):
        if self._cu is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = self._cu
        return self.ctx.__exit__(*exc)


async def gui(a, *ds):
    for m in ds:
        a._dispatch_inbound(m)
    await asyncio.sleep(0.05)


async def tick(c, them_s):
    c.dong_ho[0] += them_s
    c.a._image_text_merge_tick()
    await asyncio.sleep(0.05)


async def dung(c):
    c.a._image_text_merge_stop()
    c.a._running = False
    await module.ZaloUserAdapter._stop_inbound_workers(c.a)


def meta(c, mid):
    pool = c.a.__dict__.get("_chat_log_pool")
    if pool is not None:
        pool.submit(lambda: None).result(timeout=5)
    return m_log.ChatLog(str(c.mac_dinh)).meta_of(mid)


def ghi_lai(c):
    rec = []
    c.a._enqueue_inbound = lambda m: rec.append(m) or True
    return rec


def mids(rec):
    return [m["message_id"] for m in rec]


# ---- B1 + B3: chính sách thật, đúng một lượt ---------------------------------------------------------------------------------
def test_b1_chinh_sach_that_ba_nhom_mot_luot(tmp):
    with Moi(tmp, nhom=list(BA_NHOM)) as c:
        async def chay():
            for i, (chat, ten) in enumerate(BA_NHOM.items()):
                truoc = len(c.a.events)
                a_mid, c_mid = f"81{i}0000000001", f"81{i}0000000002"
                q = {"message_id": "5550001", "owner_id": "999", "msg": "anh gửi ảnh phiếu nhé", "global_msg_id": "7770001"}
                await gui(c.a, anh(chat, a_mid, was_mentioned=True), chu(chat, c_mid, quote=q))
                ev = c.a.events[truoc:]
                assert len(ev) == 1, f"{ten}: đúng MỘT lượt cho ảnh + chữ ({len(ev)})"
                ev = ev[0]
                assert ev.message_id == c_mid and ev.reply_to_message_id == "5550001", (ev.message_id, ev.reply_to_message_id)
                dau, _, than = ev.text.partition("[Nội dung tin nhắn]")
                assert xlb.message_id_line(c_mid) in dau and "- gop_tin: 2" in dau and "- reply_to_message_id: 7770001" in dau, dau
                assert "- tra_loi:" in dau, "luật nhóm trích + tag vẫn áp ở lượt gộp"
                assert "- was_mentioned: true" in dau, "cờ gọi tên = HOẶC (ảnh có tag, chữ không)"
                assert xlb.message_id_line(a_mid) in than.split("\n") and f"{a_mid}.jpg" in than and "xuất 12 bộ" in than, than
                assert c.a._turn_record(ev)["reply_allowed"] is True and not getattr(ev, "metadata", None)
                rule = f"nhom-h-{ten}-goi"
                dong = [m for m in c.cap.co("ingress decision") if f"chat={chat}" in m]
                assert dong and f"rule={rule}" in dong[-1] and "strip_media=1" not in dong[-1], dong
                for mid in (a_mid, c_mid):
                    x = meta(c, mid)
                    assert x["goi_llm"] == 1 and x["luat"] == rule, (ten, mid, x)
                assert c.cap.co(f"image-text merge chat={chat} parts=2 images=1 reason=text")
            # ảnh có chú thích cũng đóng đợt
            truoc = len(c.a.events)
            cap = anh(KHO, "8190000000002")
            cap["text"] = "phiếu nhập lô 7\n" + cap["text"]
            await gui(c.a, anh(KHO, "8190000000001"), cap)
            assert len(c.a.events) == truoc + 1 and "ảnh có chú thích" in c.a.events[-1].text
            await dung(c)
        asyncio.run(chay())


# ---- B2: xử lý bù thấy mọi tin của lượt gộp ------------------------------------------------------------------------------------
def test_b2_xu_ly_bu_thay_moi_tin(tmp):
    with Moi(tmp, nhom=[KHO]) as c:
        async def chay():
            await gui(c.a, anh(KHO, "8200000000001"), anh(KHO, "8200000000002"), chu(KHO, "8200000000003"))
            await dung(c)
        asyncio.run(chay())
        assert len(c.a.events) == 1
        db = state_db(c.state)
        luot(db, KHO, ("user", c.a.events[0].text, {"pmid": "8200000000003"}), TRA_LOI)
        for mid in ("8200000000001", "8200000000002", "8200000000003"):
            assert xlb.classify(db, KHO, mid, time.time() + 3600, 600.0).state == "xong", mid
            assert meta(c, mid)["goi_llm"] == 1, mid
        # đối chứng: thiếu dòng mã tin riêng thì ảnh bị coi là chưa tới (bộ dò không đoán)
        luot(db, "100000000000000077", ("user", "[Nội dung tin nhắn]\nkhông có mã", {"pmid": "9"}), TRA_LOI)
        assert xlb.classify(db, KHO, "8200009999999", time.time() + 3600, 600.0).state == "chua_toi"


# ---- B4: không bật = y hệt cũ --------------------------------------------------------------------------------------------------
def test_b4_tat_y_het_cu(tmp):
    with Moi(tmp, nhom=None) as c:
        rec = ghi_lai(c)
        c.a._dispatch_inbound(anh(KHO, "8400000000001"))
        assert mids(rec) == ["8400000000001"] and c.a.__dict__.get("_itm_handle") is None and c.a.__dict__.get("_itm") is None
    with Moi(tmp, nhom=[KHO]) as c:
        rec = ghi_lai(c)
        c.a._dispatch_inbound(anh(G2, "8400000000002"))
        assert mids(rec) == ["8400000000002"], "nhóm không có trong tệp: đi thẳng"
        c.a._dispatch_inbound(chu(KHO, "8400000000003"))
        assert mids(rec) == ["8400000000002", "8400000000003"], "tin chữ không có đợt: đi thẳng"


# ---- B5: hết giờ ----------------------------------------------------------------------------------------------------------------
def test_b5_het_gio_mot_anh_di_nguyen(tmp):
    with Moi(tmp, nhom=None) as goc:
        async def chay0():
            await gui(goc.a, anh(KHO, "8500000000001", ts=1795571358772))
            await dung(goc)
        asyncio.run(chay0())
        mau = goc.a.events[0].text
    with Moi(tmp, nhom=[KHO]) as c:
        async def chay():
            await gui(c.a, anh(KHO, "8500000000001", ts=1795571358772))
            assert c.a.events == [], "ảnh trần đang giữ"
            await tick(c, 29.0)
            assert c.a.events == [], "chưa tới 30 s"
            await tick(c, 1.5)
            await dung(c)
        asyncio.run(chay())
        assert len(c.a.events) == 1 and c.a.events[0].text == mau, "một ảnh hết giờ: lượt y hệt khi không có tính năng"
        assert c.cap.co(f"image-text merge chat={KHO} released=1 reason=timeout")


def test_b5_het_gio_nhieu_anh_gop_mot_luot(tmp):
    with Moi(tmp, nhom=[KHO]) as c:
        async def chay():
            await gui(c.a, anh(KHO, "8510000000001"))
            c.dong_ho[0] += 20
            await gui(c.a, anh(KHO, "8510000000002"))
            await tick(c, 29.0)
            assert c.a.events == [], "ảnh thứ hai gia hạn từ ảnh cuối"
            await tick(c, 1.5)
            await dung(c)
        asyncio.run(chay())
        assert len(c.a.events) == 1
        ev = c.a.events[0]
        dau, _, than = ev.text.partition("[Nội dung tin nhắn]")
        assert ev.message_id == "8510000000002" and "- gop_tin: 2" in dau
        assert "2 ảnh" in than and xlb.message_id_line("8510000000001") in than.split("\n"), than
        for mid in ("8510000000001", "8510000000002"):
            assert meta(c, mid)["goi_llm"] == 1 and meta(c, mid)["luat"] == "nhom-h-mot-anh", meta(c, mid)


def test_b5_cham_tran_so_anh(tmp):
    with Moi(tmp, nhom=None) as c:
        c.gop.write_text(json.dumps({"version": 1, "groups": {KHO: {"max_images": 2}}}), encoding="utf-8")
        rec = ghi_lai(c)
        c.a._dispatch_inbound(anh(KHO, "8520000000001"))
        assert rec == []
        c.a._dispatch_inbound(anh(KHO, "8520000000002"))
        assert mids(rec) == ["8520000000002"] and [p["message_id"] for p in rec[0]["_gop_truoc"]] == ["8520000000001"]


# ---- B6: loại khác, người khác, lệnh quản trị -----------------------------------------------------------------------------------
def test_b6_loai_khac_nguoi_khac_lenh(tmp):
    with Moi(tmp, nhom=[KHO]) as c:
        rec = ghi_lai(c)
        c.a._dispatch_inbound(anh(KHO, "8600000000001"))
        c.a._dispatch_inbound(chu(KHO, "8600000000002", "tin người khác", sender=NGUOI2))
        assert mids(rec) == ["8600000000002"], "người khác nhắn: đi thẳng, đợt của người gửi ảnh còn nguyên"
        c.a._dispatch_inbound(tin(KHO, "8600000000003", text='{"id":1}', sender_id=NGUOI, msg_type="chat.sticker"))
        assert mids(rec) == ["8600000000002", "8600000000001", "8600000000003"], "sticker: xả ảnh trước, sticker đi riêng"
        assert "_gop_truoc" not in rec[1]
        tep = tin(KHO, "8600000000004", text="anh.jpg\nhttps://f/a", sender_id=NGUOI, msg_type="share.file",
                  media=[{"type": "link", "url": "https://f/a"}])
        c.a._dispatch_inbound(tep)
        assert mids(rec)[-1] == "8600000000004" and c.a._itm.held_count() == 0, "ảnh gửi dạng tệp: không giữ"
        os.environ["ZALO_USER_GROUP_ADMIN_IDS"] = NGUOI
        try:
            c.a._dispatch_inbound(anh(KHO, "8600000000005"))
            c.a._dispatch_inbound(chu(KHO, "8600000000006", "/new"))
        finally:
            del os.environ["ZALO_USER_GROUP_ADMIN_IDS"]
        assert mids(rec)[-2:] == ["8600000000005", "8600000000006"], "lệnh slash của quản trị: xả ảnh trước, lệnh đi riêng"
        assert all("_gop_truoc" not in m for m in rec[-2:])


# ---- B7: không lách luật chặn ảnh, không gộp khi quyết định yếu hơn -------------------------------------------------------------
def test_b7_nhom_chan_anh_khong_giu(tmp):
    with Moi(tmp, nhom=[SX]) as c:
        rec = ghi_lai(c)
        c.a._dispatch_inbound(anh(SX, "8700000000001"))
        assert mids(rec) == ["8700000000001"] and (c.a._itm is None or c.a._itm.held_count() == 0), "luật ảnh → skip: không giữ"


def test_b7_quyet_dinh_yeu_hon_thi_xu_ly_tung_tin(tmp):
    with Moi(tmp, nhom=[KHO]) as c:
        def decide(ev):
            im = ev.get("message_kind") == "image" and ev.get("has_text")   # tin gộp → chỉ được chạy im
            return types.SimpleNamespace(action="process_silent" if im else "process_reply", rule_name="gia", call_llm=True,
                                         reply_allowed=not im, react_allowed=False, reply_quote=False, reply_tag="none", strip_media=False)
        c.a._ingress_policy = types.SimpleNamespace(decide=decide)

        async def chay():
            await gui(c.a, anh(KHO, "8710000000001"), chu(KHO, "8710000000002"))
            await dung(c)
        asyncio.run(chay())
        assert [e.message_id for e in c.a.events] == ["8710000000001", "8710000000002"], [e.message_id for e in c.a.events]
        assert all("- gop_tin:" not in e.text for e in c.a.events)
        assert c.cap.co("reason=weaker-decision")


# ---- B8 + B9: nhóm bận, dừng gateway -------------------------------------------------------------------------------------------
def test_b8_b9_ban_va_dung(tmp):
    with Moi(tmp, nhom=[KHO]) as c:
        cu = (time.time() - 20 * 60) * 1000
        async def chay():
            await gui(c.a, anh(KHO, "8900000000001", ts=cu))
            assert KHO in c.a._busy_chats(), "đang giữ ảnh: xử lý bù không phát lại nhóm này"
            assert c.a.__dict__.get("_itm_handle") is not None
            c.a._image_text_merge_stop()
            assert c.a.__dict__.get("_itm_handle") is None and KHO not in c.a._busy_chats()
            c.a._image_text_merge_tick()
            await asyncio.sleep(0.05)
            await dung(c)
        asyncio.run(chay())
        assert c.a.events == [] and c.cap.co("stopping with 1 held message(s) in 1 chat(s)")
        rows = m_log.ChatLog(str(c.mac_dinh)).recovery_candidates(KHO, 0, int(time.time() * 1000))
        x = [r for r in rows if r["msg_id"] == "8900000000001"]
        assert x and x[0]["goi_llm"] is None, x
        cfg = xlb.parse_config({"version": 1, "mode": "replay", "groups": {KHO: {"state_db": str(c.state)}}})
        lc = xlb.select_replays(x, lambda d: xlb.Outcome("chua_toi"), time.time(), cfg)
        assert [d["msg_id"] for d, _ in lc.replay] == ["8900000000001"], "ảnh đang giữ lúc dừng được xử lý bù chọn phát lại"


# ---- B11: cấu hình ---------------------------------------------------------------------------------------------------------------
def test_b5_dong_ho_that_xa_anh_le(tmp):
    """Đường đồng hồ THẬT (loop.call_later, time.monotonic): ảnh lẻ không ai nói thêm phải tự được xả — nếu đồng hồ không chạy, ảnh không
    bao giờ được trả lời và nhóm bị coi là "bận" (xử lý bù bỏ qua) mãi."""
    with Moi(tmp, nhom=None) as c:
        c.gop.write_text(json.dumps({"version": 1, "groups": {KHO: {"wait_seconds": 1, "max_hold_seconds": 1}}}), encoding="utf-8")
        del c.a._image_text_merge_now   # bỏ đồng hồ giả của Moi: dùng time.monotonic thật

        async def chay():
            await gui(c.a, anh(KHO, "8530000000001"))
            assert c.a.events == [] and KHO in c.a._busy_chats()
            await asyncio.sleep(1.4)
            assert [e.message_id for e in c.a.events] == ["8530000000001"], "đồng hồ thật xả ảnh lẻ sau wait_seconds"
            assert KHO not in c.a._busy_chats() and c.a.__dict__.get("_itm_handle") is None
            await dung(c)
        asyncio.run(chay())


def test_b11_cau_hinh(tmp):
    with Moi(tmp, nhom=[KHO], xlb_nhom=[]) as c:
        assert c.a._image_text_merge_config().for_chat(KHO) is not None
        assert c.cap.co(f"chat {KHO} has no reply recovery")
        c.gop.write_text("{hỏng", encoding="utf-8")
        assert c.a._image_text_merge_config() is None and c.cap.co("invalid")
        rec = ghi_lai(c)
        c.a._dispatch_inbound(anh(KHO, "8110000000001"))
        assert mids(rec) == ["8110000000001"], "tệp hỏng = tắt, tin đi thẳng"
        c.gop.write_text(json.dumps({"version": 1, "groups": {G2: {}}}), encoding="utf-8")
        cfg = c.a._image_text_merge_config()
        assert cfg is not None and set(cfg.groups) == {G2}, "đổi tệp tự nạp lại"
        c.gop.unlink()
        assert c.a._image_text_merge_config() is None


def _chay_het() -> int:
    ds = [(ten, f) for ten, f in sorted(globals().items()) if ten.startswith("test_") and callable(f)]
    dat = truot = 0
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
                traceback.print_exc()
    print(f"== {dat} PASS / {truot} FAIL")
    return 1 if truot else 0


if __name__ == "__main__":
    raise SystemExit(_chay_het())
