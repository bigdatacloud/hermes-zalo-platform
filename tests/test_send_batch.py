"""Gom các tin của MỘT lần gửi do kênh khai báo — module thuần features/send_batch.py, đồng hồ giả.

Chạy như script (container không có pytest): in PASS / FAIL, mã thoát 1 khi có FAIL.
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _modules  # noqa: E402

sb = _modules.load("send_batch", "send_batch_test")
S = sb.settings()
K = ("100000000000000001", "200000000000000001")
K2 = ("100000000000000001", "200000000000000002")


def tin(mid, bid="a1b2c3d4e5f6", index=0, total=3):
    return {"message_id": mid, "chat_id": K[0], "sender_id": K[1], "text": mid, "media": [],
            "batch": {"id": bid, "index": index, "total": total}}


def ids(r):
    return ([m["message_id"] for m in r.parts], r.reason)


def test_tin_khong_khai_bao_khong_di_qua_bo_gom():
    g = sb.SendBatcher()
    for m in ({"message_id": "x"}, {"message_id": "x", "batch": None}, {"message_id": "x", "batch": "a1b2"},
              {"message_id": "x", "batch": {"id": "", "index": 0, "total": 2}},
              {"message_id": "x", "batch": {"id": "a b", "index": 0, "total": 2}},
              {"message_id": "x", "batch": {"id": "abcd", "index": -1, "total": 2}},
              {"message_id": "x", "batch": {"id": "abcd", "index": 2, "total": 2}},
              {"message_id": "x", "batch": {"id": "abcd", "index": 0, "total": 1}},
              {"message_id": "x", "batch": {"id": "abcd", "index": True, "total": 2}},
              {"message_id": "x", "batch": {"id": "abcd", "index": 0, "total": "2"}}):
        assert g.offer(K, m, S, 0.0) is None, m
    assert g.held_count() == 0 and g.next_deadline() is None


def test_du_tong_so_thi_xa_ngay_theo_thu_tu_gui():
    g = sb.SendBatcher()
    assert g.offer(K, tin("anh2", index=2), S, 0.0) == []      # tải song song: tới lệch thứ tự
    assert g.offer(K, tin("chu", index=0), S, 1.0) == []
    assert g.held_count() == 2 and g.next_deadline() == 1.0 + S.wait_s
    out = g.offer(K, tin("anh1", index=1), S, 2.0)
    assert [ids(r) for r in out] == [(["chu", "anh1", "anh2"], "complete")]
    assert out[0].batch_id == "a1b2c3d4e5f6" and out[0].total == 3
    assert g.held_count() == 0 and g.next_deadline() is None and g.due(10_000.0) == []


def test_het_han_xa_phan_da_co_va_phan_muon_di_rieng():
    g = sb.SendBatcher()
    g.offer(K, tin("chu", index=0), S, 0.0)
    g.offer(K, tin("anh1", index=1), S, 10.0)
    assert g.due(10.0 + S.wait_s - 0.1) == []
    assert [ids(r) for r in g.due(10.0 + S.wait_s)] == [(["chu", "anh1"], "timeout")]
    out = g.offer(K, tin("anh2", index=2), S, 500.0)            # tệp tải lại sau: không mở đợt mới, không chờ
    assert [ids(r) for r in out] == [(["anh2"], "late")] and g.held_count() == 0


def test_tran_tong_thoi_gian_va_tran_so_phan():
    g = sb.SendBatcher()
    st = sb.settings({"wait_s": "40", "max_hold_s": "60", "max_parts": "3"})
    g.offer(K, tin("p0", index=0, total=10), st, 0.0)
    g.offer(K, tin("p1", index=1, total=10), st, 35.0)
    assert g.next_deadline() == 60.0, "gia hạn không vượt trần tính từ phần đầu"
    out = g.offer(K, tin("p2", index=2, total=10), st, 36.0)
    assert [ids(r) for r in out] == [(["p0", "p1", "p2"], "cap")]


def test_khong_biet_tong_thi_het_khoang_lang_la_xa():
    g = sb.SendBatcher()                                          # app cũ: chỉ có mã nhóm ảnh, không có tổng
    g.offer(K, tin("a1", index=1, total=None), S, 0.0)
    g.offer(K, tin("a0", index=0, total=None), S, 3.0)
    assert g.next_deadline() == 3.0 + S.open_wait_s
    assert [ids(r) for r in g.due(3.0 + S.open_wait_s)] == [(["a0", "a1"], "timeout")]


def test_khoa_theo_chat_nguoi_gui_va_ma_lan_gui():
    g = sb.SendBatcher()
    g.offer(K, tin("k-a", index=0, total=2), S, 0.0)
    g.offer(K2, tin("k2-a", index=0, total=2), S, 0.0)            # người khác, trùng mã: đợt riêng
    g.offer(K, tin("lan2-a", bid="ffffffffffff", index=0, total=2), S, 0.0)
    assert g.held_count() == 3
    assert [ids(r) for r in g.offer(K2, tin("k2-b", index=1, total=2), S, 1.0)] == [(["k2-a", "k2-b"], "complete")]
    assert [ids(r) for r in g.offer(K, tin("k-b", index=1, total=2), S, 1.0)] == [(["k-a", "k-b"], "complete")]
    assert g.held_count() == 1 and g.drop_all() == (1, 1) and g.held_count() == 0


def test_cung_thu_tu_gui_hai_lan_khong_tinh_la_du():
    g = sb.SendBatcher()
    g.offer(K, tin("p0", index=0, total=2), S, 0.0)
    assert g.offer(K, tin("p0-lap", index=0, total=2), S, 1.0) == [], "hai tin cùng thứ tự không làm đợt đủ"
    assert [ids(r) for r in g.offer(K, tin("p1", index=1, total=2), S, 2.0)] == [(["p0", "p0-lap", "p1"], "complete")]


def test_cau_hinh():
    assert (S.wait_s, S.open_wait_s, S.max_hold_s, S.max_parts) == (45.0, 8.0, 180.0, 40)
    assert sb.settings({"wait_s": "", "max_parts": None}) == S, "bỏ trống = mặc định"
    for sai in ({"wait_s": "abc"}, {"wait_s": "0"}, {"max_hold_s": "301"}, {"max_parts": "1"}, {"la": "1"},
                {"wait_s": "100", "max_hold_s": "50"}):
        try:
            sb.settings(sai)
        except ValueError:
            continue
        raise AssertionError(f"phải từ chối {sai}")


def test_dong_mo_dau_luot():
    d = sb.turn_header(["text", "caption", "image", "file"], 4)
    assert d.startswith("[MỘT lần gửi") and "4 phần: 1 tin chữ, 2 ảnh, 1 tệp" in d and "chưa tới" not in d, d
    d = sb.turn_header(["text", "image"], 5)
    assert "gồm 2 phần" in d and "chọn 5 phần, 3 phần chưa tới" in d, d
    assert "chưa tới" not in sb.turn_header(["image", "image"], None)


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
                traceback.print_exc()
    print(f"== {dat} PASS / {truot} FAIL")
    return 1 if truot else 0


if __name__ == "__main__":
    raise SystemExit(_chay_het())
