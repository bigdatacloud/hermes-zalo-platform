"""Gộp ảnh trần + tin chữ của cùng người gửi — module thuần features/image_text_merge.py, đồng hồ giả.

 Chạy như script (container không có pytest): in PASS / FAIL, mã thoát 1 khi có FAIL.
"""
import json
import sys
import tempfile
from datetime import timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _modules  # noqa: E402

itm = _modules.load("image_text_merge", "image_text_merge_test")
ROOT = Path(__file__).resolve().parents[1]
G = itm.GroupSettings(wait_s=30.0, max_hold_s=120.0, max_images=10)
K = ("100000000000000001", "200000000000000001")
K2 = ("100000000000000001", "200000000000000002")


def anh(mid, ts=0):
    return {"message_id": mid, "chat_id": K[0], "sender_id": K[1], "msg_type": "chat.photo", "text": f"https://x/{mid}.jpg",
            "media": [{"type": "link", "url": f"https://x/{mid}.jpg"}], "ts": ts}


def chu(mid, text="xuất 12 bộ"):
    return {"message_id": mid, "chat_id": K[0], "sender_id": K[1], "msg_type": "webchat", "text": text, "media": []}


def ids(r):
    return ([m["message_id"] for m in r.images], r.closer["message_id"] if r.closer else None, r.reason)


# ---- B5 / B6: luật giữ / gộp / xả ---------------------------------------------------------------------------------------------
def test_khong_co_dot_thi_tin_di_thang():
    g = itm.ImageTextMerger()
    out = g.offer(K, chu("c1"), itm.CLOSE, G, now=0.0)
    assert [ids(r) for r in out] == [([], "c1", "pass")]
    out = g.offer(K, chu("o1"), itm.OTHER, G, now=0.0)
    assert [ids(r) for r in out] == [([], "o1", "pass")]
    assert g.next_deadline() is None and g.held_count() == 0


def test_anh_roi_chu_gop_va_xa_ngay():
    g = itm.ImageTextMerger()
    assert g.offer(K, anh("a1"), itm.HOLD, G, now=0.0) == []
    assert g.next_deadline() == 30.0 and g.held_count() == 1 and g.held_chats() == {K[0]}
    out = g.offer(K, chu("c1"), itm.CLOSE, G, now=10.0)
    assert [ids(r) for r in out] == [(["a1"], "c1", "text")]
    assert g.held_count() == 0 and g.next_deadline() is None and g.due(1000.0) == []


def test_het_gio_mot_anh_va_nhieu_anh():
    g = itm.ImageTextMerger()
    g.offer(K, anh("a1"), itm.HOLD, G, now=0.0)
    assert g.due(29.9) == []
    assert [ids(r) for r in g.due(30.0)] == [(["a1"], None, "timeout")]
    g.offer(K, anh("b1"), itm.HOLD, G, now=100.0)
    g.offer(K, anh("b2"), itm.HOLD, G, now=110.0)
    assert g.next_deadline() == 140.0, "ảnh sau gia hạn từ ảnh cuối"
    assert [ids(r) for r in g.due(140.0)] == [(["b1", "b2"], None, "timeout")]


def test_gia_han_khong_qua_tran_tong():
    g = itm.ImageTextMerger()
    for i, t in enumerate((0.0, 25.0, 50.0, 75.0, 100.0)):
        g.offer(K, anh(f"a{i}"), itm.HOLD, G, now=t)
    assert g.next_deadline() == 120.0, f"trần tổng 120 s tính từ ảnh đầu ({g.next_deadline()})"


def test_cham_tran_so_anh_thi_xa_ngay():
    g = itm.ImageTextMerger()
    nho = itm.GroupSettings(wait_s=30.0, max_hold_s=120.0, max_images=3)
    assert g.offer(K, anh("a1"), itm.HOLD, nho, now=0.0) == []
    assert g.offer(K, anh("a2"), itm.HOLD, nho, now=1.0) == []
    out = g.offer(K, anh("a3"), itm.HOLD, nho, now=2.0)
    assert [ids(r) for r in out] == [(["a1", "a2", "a3"], None, "cap")] and g.held_count() == 0


def test_loai_khac_xa_dot_truoc_roi_di_rieng():
    g = itm.ImageTextMerger()
    g.offer(K, anh("a1"), itm.HOLD, G, now=0.0)
    out = g.offer(K, chu("v1"), itm.OTHER, G, now=5.0)
    assert [ids(r) for r in out] == [(["a1"], None, "other-kind"), ([], "v1", "pass")], [ids(r) for r in out]


def test_nguoi_khac_khong_dong_toi_dot():
    g = itm.ImageTextMerger()
    g.offer(K, anh("a1"), itm.HOLD, G, now=0.0)
    out = g.offer(K2, chu("x1"), itm.CLOSE, G, now=5.0)
    assert [ids(r) for r in out] == [([], "x1", "pass")]
    assert g.held_count() == 1
    out = g.offer(K, chu("c1"), itm.CLOSE, G, now=6.0)
    assert [ids(r) for r in out] == [(["a1"], "c1", "text")]


def test_bo_het_khi_dung():
    g = itm.ImageTextMerger()
    g.offer(K, anh("a1"), itm.HOLD, G, now=0.0)
    g.offer(K, anh("a2"), itm.HOLD, G, now=1.0)
    g.offer(K2, anh("b1"), itm.HOLD, G, now=1.0)
    assert g.drop_all() == (3, 2)
    assert g.held_count() == 0 and g.next_deadline() is None and g.due(1e9) == []


def test_dot_giu_cau_hinh_cua_no():
    """Gia hạn dùng cấu hình lúc MỞ đợt (đổi tệp giữa đợt không làm đợt kẹt / mất)."""
    g = itm.ImageTextMerger()
    g.offer(K, anh("a1"), itm.HOLD, G, now=0.0)
    g.offer(K, anh("a2"), itm.HOLD, itm.GroupSettings(wait_s=5.0, max_hold_s=5.0, max_images=10), now=1.0)
    assert g.next_deadline() == 31.0


# ---- tin gộp + chữ lượt -------------------------------------------------------------------------------------------------------
def test_dung_tin_gop():
    a1, a2, c = anh("a1"), anh("a2"), chu("c1")
    c["quote"] = {"owner_id": "999", "msg": "tin trước"}
    m = itm.merged_message([a1, a2, c])
    assert m["message_id"] == "c1" and m["quote"] == c["quote"] and m["text"] == "xuất 12 bộ"
    assert [p["message_id"] for p in m[itm.PARTS_KEY]] == ["a1", "a2"]
    assert m["media"] == [] and [x["url"] for x in itm.all_media(m)] == ["https://x/a1.jpg", "https://x/a2.jpg"]
    assert "_gop_truoc" not in c, "không sửa tin gốc"
    m2 = itm.merged_message([anh("b1"), anh("b2")])
    assert m2["message_id"] == "b2" and [p["message_id"] for p in m2[itm.PARTS_KEY]] == ["b1"]


def test_chu_luot_gop_co_dong_ma_tin_rieng():
    tz = timezone(timedelta(hours=7))
    ts1 = 1795571358772   # 18 giờ VN
    phan = [itm.TurnPart(kind="image", message_id="7012", ts_ms=ts1, text="https://x/a.jpg"),
            itm.TurnPart(kind="text", message_id="7013", ts_ms=ts1 + 18000, text="xuất 12 bộ")]
    s = itm.turn_text(phan, lambda mid: f"- message_id: {mid}", tz)
    dong = s.split("\n")
    assert dong[0].startswith("[Gộp 2 tin liên tiếp của cùng người gửi: 1 ảnh gửi trước, rồi tin chữ"), dong[0]
    assert "--- Tin 1/2 · ảnh · 08:49:18" in dong and "--- Tin 2/2 · chữ · 08:49:36" in dong, dong
    assert "- message_id: 7012" in dong, "ảnh có dòng mã tin riêng, đứng một mình"
    assert "- message_id: 7013" not in dong, "tin gốc đã có dòng mã tin ở khối ngữ cảnh"
    assert s.rstrip().endswith("xuất 12 bộ")
    s2 = itm.turn_text([itm.TurnPart("image", "1", ts1, "u1"), itm.TurnPart("image", "2", ts1, "u2")], lambda mid: f"- message_id: {mid}", None)
    assert s2.split("\n")[0].startswith("[Gộp 2 tin liên tiếp của cùng người gửi: 2 ảnh"), s2


# ---- Giữ chữ đi trước chờ ảnh ----------------------------------------------------
GT = itm.GroupSettings(wait_s=30.0, max_hold_s=120.0, max_images=10, text_wait_s=20.0, text_rules=frozenset({"luat-im"}))


def test_gt_chu_roi_anh_gop_ngay_tin_goc_la_anh():
    g = itm.ImageTextMerger()
    assert g.offer(K, chu("c1", "Phiếu 1 #2"), itm.HOLD_TEXT, GT, now=0.0) == []
    assert g.held_count() == 1 and g.held_chats() == {K[0]} and g.next_deadline() == 20.0, "giữ chữ, hạn = text_wait_s"
    out = g.offer(K, anh("a1"), itm.HOLD, GT, now=4.0)
    assert [ids(r) for r in out] == [(["c1"], "a1", "image")], "ảnh đóng đợt chữ NGAY — không giữ ảnh thêm 30 s"
    assert g.held_count() == 0 and g.next_deadline() is None
    gop = itm.merged_message(out[0].parts())
    assert gop["message_id"] == "a1" and [p["message_id"] for p in gop[itm.PARTS_KEY]] == ["c1"]


def test_gt_het_gio_chu_di_mot_minh():
    g = itm.ImageTextMerger()
    g.offer(K, chu("c1"), itm.HOLD_TEXT, GT, now=0.0)
    assert g.due(19.9) == []
    assert [ids(r) for r in g.due(20.0)] == [(["c1"], None, "text-timeout")]
    assert g.held_count() == 0


def test_gt_tin_khac_xa_chu_truoc_roi_phan_loai_lai():
    g = itm.ImageTextMerger()
    g.offer(K, chu("c1"), itm.HOLD_TEXT, GT, now=0.0)
    out = g.offer(K, chu("c2", "#8904 0,0228kg/5m"), itm.CLOSE, GT, now=2.0)
    assert [ids(r) for r in out] == [(["c1"], None, "other-kind"), ([], "c2", "pass")]
    g.offer(K, chu("c3"), itm.HOLD_TEXT, GT, now=3.0)
    out = g.offer(K, chu("c4"), itm.HOLD_TEXT, GT, now=5.0)
    assert [ids(r) for r in out] == [(["c3"], None, "other-kind")] and g.held_count() == 1, "chữ mẫu thứ hai: xả cái trước, giữ cái mới"
    assert g.next_deadline() == 25.0
    out = g.offer(K, chu("o1"), itm.OTHER, GT, now=6.0)
    assert [ids(r) for r in out] == [(["c4"], None, "other-kind"), ([], "o1", "pass")]


def test_gt_nguoi_khac_khong_dong_dot_chu():
    g = itm.ImageTextMerger()
    g.offer(K, chu("c1"), itm.HOLD_TEXT, GT, now=0.0)
    out = g.offer(K2, dict(anh("x1"), sender_id=K2[1]), itm.HOLD, GT, now=1.0)
    assert out == [] and g.held_count() == 2, "ảnh người khác mở đợt ảnh của riêng họ"
    out = g.offer(K, anh("a1"), itm.HOLD, GT, now=2.0)
    assert [ids(r) for r in out] == [(["c1"], "a1", "image")]


def test_gt_khong_bat_text_first_thi_chu_di_thang():
    g = itm.ImageTextMerger()
    assert [ids(r) for r in g.offer(K, chu("c1"), itm.HOLD_TEXT, G, now=0.0)] == [([], "c1", "pass")]
    assert [ids(r) for r in g.offer(K, chu("c2"), itm.HOLD_TEXT, None, now=0.0)] == [([], "c2", "pass")]


def test_gt_dot_anh_dang_giu_thi_chu_mau_dong_dot_nhu_cu():
    g = itm.ImageTextMerger()
    g.offer(K, anh("a1"), itm.HOLD, GT, now=0.0)
    out = g.offer(K, chu("c1"), itm.HOLD_TEXT, GT, now=3.0)
    assert [ids(r) for r in out] == [(["a1"], "c1", "text")], "ảnh → chữ (ca 1/10): chữ đóng đợt ảnh như "


def test_gt_hold_images_tat_thi_anh_tran_di_thang():
    g = itm.ImageTextMerger()
    tat = itm.GroupSettings(30.0, 120.0, 10, hold_images=False, text_wait_s=20.0, text_rules=frozenset({"x"}))
    assert [ids(r) for r in g.offer(K, anh("a1"), itm.HOLD, tat, now=0.0)] == [([], "a1", "pass")]
    g.offer(K, chu("c1"), itm.HOLD_TEXT, tat, now=1.0)
    assert [ids(r) for r in g.offer(K, anh("a2"), itm.HOLD, tat, now=2.0)] == [(["c1"], "a2", "image")], "vẫn đóng được đợt chữ"


def test_gt_flush_va_bo_het_gom_ca_chu():
    g = itm.ImageTextMerger()
    g.offer(K, chu("c1"), itm.HOLD_TEXT, GT, now=0.0)
    assert ids(g.flush(K)) == (["c1"], None, "other-kind")
    g.offer(K, chu("c2"), itm.HOLD_TEXT, GT, now=0.0)
    assert g.drop_all() == (1, 1) and g.held_count() == 0


def test_gt_chu_luot_gop_chu_roi_anh():
    tz = timezone(timedelta(hours=7))
    ts1 = 1796633000000
    s = itm.turn_text([itm.TurnPart("text", "1", ts1, "Phiếu 1 #2"), itm.TurnPart("image", "2", ts1 + 4000, "u2")],
                      lambda mid: f"- message_id: {mid}", tz)
    dau = s.split(chr(10))[0]
    assert dau.startswith("[Gộp 2 tin liên tiếp của cùng người gửi: 1 tin chữ gửi trước, rồi ảnh"), dau
    assert "- message_id: 1" in s.split(chr(10)) and "Phiếu 1 #2" in s


def test_gt_cau_hinh_khoa_moi():
    cfg = itm.parse_config({"version": 1, "groups": {"1": {"text_first": {"wait_seconds": 25, "rules": ["a", "b"]}, "hold_images": False},
                                                     "2": {}}})
    g1 = cfg.for_chat("1")
    assert g1.text_wait_s == 25.0 and g1.text_rules == frozenset({"a", "b"}) and g1.hold_images is False
    g2 = cfg.for_chat("2")
    assert g2.text_wait_s is None and g2.text_rules == frozenset() and g2.hold_images is True
    assert cfg.for_chat("2") == itm.GroupSettings(30.0, 120.0, 10), "tệp cũ / nhóm không khoá mới: y hệt "
    d = itm.parse_config({"version": 1, "defaults": {"text_first": {"wait_seconds": 10, "rules": ["r"]}}, "groups": {"1": {"text_first": None}}})
    assert d.for_chat("1").text_wait_s is None, "nhóm ghi null = tắt dù defaults bật"
    hong = [{"text_first": {"wait_seconds": 10}}, {"text_first": {"wait_seconds": 10, "rules": []}},
            {"text_first": {"wait_seconds": 0, "rules": ["r"]}}, {"text_first": {"wait_seconds": 301, "rules": ["r"]}},
            {"text_first": {"wait_seconds": 10, "rules": [""]}}, {"text_first": {"wait_seconds": 10, "rules": "r"}},
            {"text_first": {"wait_seconds": 10, "rules": ["r"], "la": 1}}, {"text_first": 5}, {"hold_images": 1}]
    for raw in hong:
        try:
            itm.parse_config({"version": 1, "groups": {"1": raw}})
        except ValueError:
            continue
        raise AssertionError(f"phải từ chối: {raw}")


# ---- B11: cấu hình ------------------------------------------------------------------------------------------------------------
def test_cau_hinh_hop_le_va_mac_dinh():
    cfg = itm.parse_config({"version": 1, "utc_offset": "+07:00", "defaults": {"wait_seconds": 30},
                            "groups": {"1": {}, "2": {"wait_seconds": 10, "max_images": 2}}, "_notes": "x"})
    assert cfg.for_chat("1") == itm.GroupSettings(30.0, 120.0, 10)
    assert cfg.for_chat("2") == itm.GroupSettings(10.0, 120.0, 2)
    assert cfg.for_chat("3") is None
    assert cfg.utc_offset == timezone(timedelta(hours=7))
    assert itm.parse_config({"version": 1, "groups": {}}).utc_offset is None


def test_cau_hinh_hong_bi_tu_choi():
    hong = [
        [], {"groups": {}}, {"version": 2, "groups": {}}, {"version": 1}, {"version": 1, "groups": {}, "la": 1},
        {"version": 1, "groups": {"abc": {}}}, {"version": 1, "groups": {"1": {"wait": 3}}},
        {"version": 1, "groups": {"1": {"wait_seconds": 0}}}, {"version": 1, "groups": {"1": {"wait_seconds": 301}}},
        {"version": 1, "groups": {"1": {"wait_seconds": 60, "max_hold_seconds": 30}}},
        {"version": 1, "groups": {"1": {"max_hold_seconds": 400}}}, {"version": 1, "groups": {"1": {"max_images": 0}}},
        {"version": 1, "groups": {"1": {"max_images": 51}}}, {"version": 1, "groups": {"1": {"max_images": 2.5}}},
        {"version": 1, "groups": {"1": {"wait_seconds": True}}}, {"version": 1, "utc_offset": "7", "groups": {}},
        {"version": 1, "defaults": {"x": 1}, "groups": {}},
    ]
    for j in hong:
        try:
            itm.parse_config(j)
        except ValueError:
            continue
        raise AssertionError(f"phải từ chối: {j}")


def test_tep_mau_dung_luoc_do():
    mau = itm.load_file(str(ROOT / "image-text-merge.json.mau"))
    assert mau.groups, "tệp mẫu có ít nhất một nhóm"


def test_nhieu_nhom_mot_nhom_giu_chu():
    """Nhóm thường lấy mặc định; nhóm khai text_first giữ thêm tin chữ theo tên luật."""
    c = itm.parse_config({"version": 1, "utc_offset": "+07:00", "defaults": {"wait_seconds": 30, "max_hold_seconds": 120, "max_images": 10},
                          "groups": {"1000000000000000001": {}, "1000000000000000002": {},
                                     "100000000000000003": {"text_first": {"wait_seconds": 30, "rules": ["nhom-day-chi-neu-phieu"]}}}})
    assert all(c.groups[k] == itm.GroupSettings(30.0, 120.0, 10) for k in ("1000000000000000001", "1000000000000000002")), c.groups
    assert c.groups["100000000000000003"] == itm.GroupSettings(30.0, 120.0, 10, text_wait_s=30.0, text_rules=frozenset({"nhom-day-chi-neu-phieu"}))
    assert c.utc_offset == timezone(timedelta(hours=7))


def test_resolve_duong_tep(tmp):
    assert itm.resolve_config_path(None, tmp) == tmp / itm.FILE_NAME
    assert itm.resolve_config_path(str(tmp / "x.json"), tmp) == tmp / "x.json"
    (tmp / "y.json").write_text(json.dumps({"version": 1, "groups": {}}), encoding="utf-8")
    assert itm.load_file(str(tmp / "y.json")).groups == {}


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
