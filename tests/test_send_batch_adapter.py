"""Gom các tin của MỘT lần gửi do kênh khai báo — đường adapter: chính sách THẬT, sổ chat thật (thư mục tạm).

Bất biến:
    G1  chữ + nhiều ảnh cùng mã lần gửi → đúng MỘT lượt, đủ mọi phần, theo thứ tự gửi (dù tới lệch thứ tự); KHÔNG cần tệp cấu hình
    G2  tin không khai báo đi y hệt cũ (kênh Zalo, app cũ không gắn mã)
    G3  thiếu phần: hết hạn thì xả phần đã có; phần tới muộn đi riêng
    G4  quyết định gộp không được yếu hơn tin lẻ (nhóm chặn ảnh: tin chữ vẫn được trả lời)
    G5  loại tin cho chính sách: có ảnh = "image"; chữ + tệp = "file"
    G6  dừng gateway: bỏ đợt đang giữ, có WARNING
    G7  đợt ảnh trần đang giữ của bộ gộp được xả TRƯỚC lượt "một lần gửi" (không đảo thứ tự, không lồng tin gộp)

Chạy như script (container không có pytest): in PASS / FAIL, mã thoát 1 khi có FAIL.
"""
import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_image_text_merge_adapter import (Moi, anh, chu, dung, ghi_lai, gui, meta, mids, xlb, KHO, SX)  # noqa: E402

LAN = "a1b2c3d4e5f6"
NHOM_K = "8000000000000000306"


def phan(m, index, total=3, bid=LAN):
    m["batch"] = {"id": bid, "index": index, "total": total}
    return m


def anh_chu_thich(chat, mid, chu_thich):
    m = anh(chat, mid)
    m["text"] = chu_thich + "\n" + m["text"]
    return m


def tep(chat, mid, ten="bao-cao.pdf", **them):
    url = f"https://chat.example/api/files/{mid}"
    m = chu(chat, mid, text=f"{ten}\n{url}", **them)
    m.update(msg_type="share.file", media=[{"type": "link", "url": url}], tep={"ten": ten, "duoi": "pdf", "co": 1000})
    return m


class MoiLan(Moi):
    def __enter__(self):
        c = super().__enter__()
        c.a._send_batch_now = lambda: c.dong_ho[0]
        return c


async def tick_lan(c, them_s):
    c.dong_ho[0] += them_s
    c.a._send_batch_tick()
    await asyncio.sleep(0.05)


async def dung_lan(c):
    c.a._send_batch_stop()
    await dung(c)


# ---- G1 ---------------------------------------------------------------------------------------------------------------------------
def test_g1_chu_va_anh_mot_lan_gui_mot_luot(tmp):
    with MoiLan(tmp, nhom=None) as c:      # KHÔNG có image-text-merge.json: gom theo khai báo bật sẵn
        async def chay():
            await gui(c.a, phan(anh_chu_thich(KHO, "9100000000003", "phiếu 2"), 2))     # ảnh tải song song: tới trước
            assert c.a.events == [], "chưa đủ phần: đang giữ"
            await gui(c.a, phan(chu(KHO, "9100000000001", "anh xem giúp hai phiếu", was_mentioned=True), 0),
                      phan(anh(KHO, "9100000000002"), 1))
            await dung_lan(c)
        asyncio.run(chay())
        assert len(c.a.events) == 1, f"đúng MỘT lượt cho một lần gửi ({len(c.a.events)})"
        ev = c.a.events[0]
        dau, _, than = ev.text.partition("[Nội dung tin nhắn]")
        assert "- gop_tin: 3" in dau and "- was_mentioned: true" in dau, dau
        assert ev.message_id == "9100000000003", "tin gốc = phần cuối theo thứ tự gửi"
        assert "[MỘT lần gửi của cùng người gửi gồm 3 phần: 1 tin chữ, 2 ảnh" in than and "chưa tới" not in than, than
        vi_tri = [than.index(x) for x in ("anh xem giúp hai phiếu", "9100000000002.jpg", "phiếu 2")]
        assert vi_tri == sorted(vi_tri), "các phần theo thứ tự gửi, không theo thứ tự tới"
        dong = than.split("\n")
        assert xlb.message_id_line("9100000000001") in dong and xlb.message_id_line("9100000000002") in dong, than
        assert "--- Phần 1/3 · chữ" in dong and "--- Phần 3/3 · ảnh có chú thích" in dong, than
        assert len(ev.raw_message["media"]) == 2, "tệp của CẢ lượt"
        for mid in ("9100000000001", "9100000000002", "9100000000003"):
            assert meta(c, mid)["goi_llm"] == 1, (mid, meta(c, mid))
        assert c.cap.co(f"send batch chat={KHO} parts=3 reason=complete")


# ---- G2 ---------------------------------------------------------------------------------------------------------------------------
def test_g2_khong_khai_bao_y_het_cu(tmp):
    with MoiLan(tmp, nhom=None) as c:
        rec = ghi_lai(c)
        c.a._dispatch_inbound(chu(KHO, "9200000000001"))
        c.a._dispatch_inbound(anh(KHO, "9200000000002"))
        hong = anh(KHO, "9200000000003")
        hong["batch"] = {"id": "x", "index": 0, "total": 2}      # khai báo hỏng: không đoán, đi như cũ
        c.a._dispatch_inbound(hong)
        assert mids(rec) == ["9200000000001", "9200000000002", "9200000000003"]
        assert c.a.__dict__.get("_sb_handle") is None and not c.a.__dict__.get("_sb")


# ---- G3 ---------------------------------------------------------------------------------------------------------------------------
def test_g3_thieu_phan_het_han_roi_phan_muon_di_rieng(tmp):
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            await gui(c.a, phan(chu(KHO, "9300000000001", "ba ảnh đây", was_mentioned=True), 0, total=4),
                      phan(anh(KHO, "9300000000002"), 1, total=4))
            await tick_lan(c, 44.0)
            assert c.a.events == [], "chưa hết hạn chờ"
            await tick_lan(c, 1.5)
            assert len(c.a.events) == 1
            than = c.a.events[0].text.partition("[Nội dung tin nhắn]")[2]
            assert "gồm 2 phần" in than and "chọn 4 phần, 2 phần chưa tới" in than, than
            assert c.cap.co(f"send batch chat={KHO} parts=2 reason=timeout")
            await gui(c.a, phan(anh(KHO, "9300000000003"), 2, total=4))
            assert len(c.a.events) == 2 and c.a.events[1].message_id == "9300000000003", "phần muộn đi riêng, không chờ"
            assert "MỘT lần gửi" not in c.a.events[1].text
            await dung_lan(c)
        asyncio.run(chay())


def test_g3_app_cu_khong_co_tong_gom_theo_khoang_lang(tmp):
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            await gui(c.a, phan(anh(KHO, "9310000000002"), 1, total=None), phan(anh(KHO, "9310000000001"), 0, total=None))
            await tick_lan(c, 7.0)
            assert c.a.events == []
            await tick_lan(c, 1.5)
            await dung_lan(c)
        asyncio.run(chay())
        assert len(c.a.events) == 1 and "gồm 2 phần: 2 ảnh" in c.a.events[0].text, c.a.events[0].text
        assert c.a.events[0].message_id == "9310000000002"


def test_g3_mot_phan_het_han_di_nguyen(tmp):
    with MoiLan(tmp, nhom=None) as goc:
        async def chay0():
            await gui(goc.a, chu(KHO, "9320000000001", "chỉ có chữ tới", ts=1795571358772, was_mentioned=True))
            await dung_lan(goc)
        asyncio.run(chay0())
        mau = goc.a.events[0].text
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            await gui(c.a, phan(chu(KHO, "9320000000001", "chỉ có chữ tới", ts=1795571358772, was_mentioned=True), 0))
            await tick_lan(c, 46.0)
            await dung_lan(c)
        asyncio.run(chay())
        assert len(c.a.events) == 1 and c.a.events[0].text == mau, "một phần: lượt y hệt tin thường"


# ---- G4 ---------------------------------------------------------------------------------------------------------------------------
def test_g4_nhom_chan_anh_tin_chu_van_duoc_tra_loi(tmp):
    with MoiLan(tmp, nhom=None) as c:
        c.a._group_chat_ids.add(NHOM_K)   # nhóm này: ảnh chỉ vào dạng bỏ tệp (strip_media), chữ vào nguyên
        async def chay():
            await gui(c.a, phan(chu(NHOM_K, "9400000000001", "cho em hỏi máy in", was_mentioned=True), 0, total=2),
                      phan(anh(NHOM_K, "9400000000002"), 1, total=2))
            await dung_lan(c)
        asyncio.run(chay())
        assert c.cap.co("reason=weaker-decision"), "lượt gộp bị bỏ tệp mà tin chữ lẻ thì không: xử lý từng tin"
        chu_ev = [e for e in c.a.events if e.message_id == "9400000000001"]
        assert chu_ev and "MỘT lần gửi" not in chu_ev[0].text, [e.message_id for e in c.a.events]

def test_g4b_nhom_cho_chu_thi_luot_gop_duoc_tra_loi(tmp):
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            await gui(c.a, phan(chu(SX, "9410000000001", "cho em hỏi tiến độ", was_mentioned=True), 0, total=2),
                      phan(anh(SX, "9410000000002"), 1, total=2))
            await dung_lan(c)
        asyncio.run(chay())
        assert [e.message_id for e in c.a.events] == ["9410000000002"] and "MỘT lần gửi" in c.a.events[0].text


# ---- G5 ---------------------------------------------------------------------------------------------------------------------------
def test_g5_loai_tin_cho_chinh_sach(tmp):
    with MoiLan(tmp, nhom=None) as c:
        thay = []
        goc = c.a._ingress_policy.decide
        c.a._ingress_policy = type("P", (), {"decide": staticmethod(lambda ev: (thay.append(dict(ev)), goc(ev))[1])})()

        async def chay():
            await gui(c.a, phan(chu(KHO, "9500000000001", "báo cáo tuần", was_mentioned=True), 0, total=2),
                      phan(tep(KHO, "9500000000002"), 1, total=2))
            gop = [e for e in thay if e["has_media"] and e["was_mentioned"]]
            assert gop and gop[0]["message_kind"] == "file" and gop[0]["has_text"] is True, thay
            thay.clear()
            await gui(c.a, phan(tep(KHO, "9510000000001"), 0, total=2, bid="b1b2c3d4e5f6"),
                      phan(anh(KHO, "9510000000002", was_mentioned=True), 1, total=2, bid="b1b2c3d4e5f6"))
            assert any(e["message_kind"] == "image" and e["has_media"] and e["was_mentioned"] for e in thay), thay
            await dung_lan(c)
        asyncio.run(chay())
        than = c.a.events[0].text.partition("[Nội dung tin nhắn]")[2]
        assert "1 tin chữ, 1 tệp" in than and "--- Phần 2/2 · tệp" in than.split("\n"), than


# ---- G6 ---------------------------------------------------------------------------------------------------------------------------
def test_g6_dung_gateway_bo_dot_dang_giu(tmp):
    with MoiLan(tmp, nhom=None) as c:
        async def chay():
            await gui(c.a, phan(chu(KHO, "9600000000001", was_mentioned=True), 0))
            assert c.a.__dict__.get("_sb_handle") is not None
            await dung_lan(c)
        asyncio.run(chay())
        assert c.a.events == [] and c.a.__dict__.get("_sb_handle") is None
        assert c.cap.co("send batch: stopping with 1 held part(s)")


# ---- G7 ---------------------------------------------------------------------------------------------------------------------------
def test_g7_dot_anh_tran_dang_giu_duoc_xa_truoc(tmp):
    with MoiLan(tmp, nhom=[KHO]) as c:
        async def chay():
            await gui(c.a, anh(KHO, "9700000000001"))                 # ảnh trần không khai báo: bộ gộp giữ
            assert c.a.events == []
            await gui(c.a, phan(chu(KHO, "9700000000002", "hai tin một lần", was_mentioned=True), 0, total=2),
                      phan(anh(KHO, "9700000000003"), 1, total=2))
            await dung_lan(c)
        asyncio.run(chay())
        assert [e.message_id for e in c.a.events] == ["9700000000001", "9700000000003"], [e.message_id for e in c.a.events]
        assert "MỘT lần gửi" not in c.a.events[0].text and "- gop_tin: 2" in c.a.events[1].text


def _chay_het() -> int:
    ds = [(ten, f) for ten, f in sorted(globals().items()) if ten.startswith("test_") and callable(f)]
    dat = truot = 0
    for ten, f in ds:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            try:
                f(Path(tmp)) if f.__code__.co_argcount else f()
                dat += 1
                print("PASS", ten)
            except Exception as exc:  # noqa: BLE001
                truot += 1
                import traceback
                print("FAIL", ten, "—", repr(exc))
                traceback.print_exc(limit=3)
    print(f"== {dat} PASS / {truot} FAIL")
    return 1 if truot else 0


if __name__ == "__main__":
    raise SystemExit(_chay_het())
