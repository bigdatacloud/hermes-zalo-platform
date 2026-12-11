"""Giám sát nhóm Zalo — cấu hình ``group-monitor.json`` (tên cũ ``giam-sat.json``) + tập hiệu lực; sổ giám sát + điều phối ``MonitorLedger`` / ``GroupMonitor``.

Chạy: ``python tests/test_group_monitor.py`` (như mọi test của repo — container Hermes không có pytest; in PASS / FAIL, mã thoát khác 0 khi có FAIL).
Chỉ dùng thư mục tạm; không đụng tệp cấu hình thật.
"""
import asyncio
import copy
import itertools
import json
import logging
import os
import sqlite3
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from features import group_monitor as gs  # noqa: E402

dem = {"pass": 0, "fail": 0}
ENV = "ZALO_GIAM_SAT_FILE"
TIEN_TO_LOG = "Zalo-user: giám sát:"


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


def la_value_error(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except ValueError:
        return True
    except Exception:  # noqa: BLE001 — sai loại lỗi cũng là FAIL
        return False
    return False


def tho(**them):
    raw = {"phien_ban": 1, "mac_dinh": "bat", "thu_muc": "/tmp/gs"}
    raw.update(them)
    return raw


class BatLog(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append((record.levelno, record.getMessage()))

    def warnings_seen(self):
        return [m for lv, m in self.records if lv >= logging.WARNING]


# ---------------------------------------------------------------------------------------------------------------------- tap_hieu_luc


def t_tap_hieu_luc():
    cfg = gs.parse_config({"phien_ban": 1, "mac_dinh": "bat", "thu_muc": "/tmp/gs", "so_thanh_vien_toi_thieu": 3,
                           "loai_tru": {"30": "nhóm gia đình"}, "loai_tru_profile": ["tro-ly-nha"]})
    q = {"10": {"so_thanh_vien": 12, "roi_nhom": False}, "20": {"so_thanh_vien": 2, "roi_nhom": False},
         "30": {"so_thanh_vien": 9, "roi_nhom": False}, "40": {"so_thanh_vien": 9, "roi_nhom": False},
         "50": {"so_thanh_vien": 9, "roi_nhom": True}, "60": {"so_thanh_vien": 9, "roi_nhom": False}}
    giam_sat, chi = gs.effective_sets(q, {"40": "tro-ly-nha", "60": "tro-ly-hai"}, cfg)
    ok(giam_sat == {"10", "60"}, "mặc định bật: trừ <3 người, loại trừ, profile ngoài phạm vi, đã rời nhóm")
    ok(chi == {"10", "50"}, "chỉ giám sát = nhóm trong phạm vi mà không có route, KỂ CẢ nhóm đã rời (50): chặn gửi vào nhóm mình không còn ở "
                            "là vô hại, còn mở chặn vì list_groups trả thiếu thì lộ việc giám sát (soát cuối Important 3)")
    ok(gs.effective_sets(q, {"40": "tro-ly-nha", "50": "tro-ly-hai", "60": "tro-ly-hai"}, cfg)[1] == {"10"} and gs.effective_sets(q, {}, gs.parse_config(tho(loai_tru={"50": "x"})))[1] == {"10", "30", "40", "60"},
       "nhóm đã rời mà có route / nằm trong loai_tru → không thuộc chi_giam_sat")
    ok(isinstance(giam_sat, frozenset) and isinstance(chi, frozenset), "kết quả là frozenset")

    cfg_tat = gs.parse_config({"phien_ban": 1, "mac_dinh": "tat", "thu_muc": "/tmp/gs", "chi_gom": ["10", "20"]})
    ok(gs.effective_sets(q, {}, cfg_tat)[0] == {"10"}, "mac_dinh tat: chỉ chi_gom, vẫn trừ <3 người")
    ok(gs.effective_sets(q, {}, cfg_tat)[1] == {"10"}, "mac_dinh tat: chi_gom không route → chỉ giám sát")
    ok(gs.effective_sets(q, {"10": "p"}, cfg_tat) == (frozenset({"10"}), frozenset()), "nhóm có route thì không thuộc chi_giam_sat")

    cfg_tat2 = gs.parse_config(tho(mac_dinh="tat", chi_gom=["10", "30", "50", "99"], loai_tru={"30": "x"}))
    ok(gs.effective_sets(q, {}, cfg_tat2)[0] == {"10"},
       "mac_dinh tat: chi_gom trừ loai_tru (30), đã rời (50), và mã chưa quét thấy (99)")
    ok(gs.effective_sets(q, {}, gs.parse_config(tho(mac_dinh="tat")))[0] == frozenset(), "mac_dinh tat không chi_gom → không nhóm nào")
    ok(gs.effective_sets({}, {}, cfg) == (frozenset(), frozenset()), "chưa quét nhóm nào → tập rỗng")

    ranh = gs.parse_config(tho(so_thanh_vien_toi_thieu=3))
    bien = {"a1": {"so_thanh_vien": 3, "roi_nhom": False}, "a2": {"so_thanh_vien": 2, "roi_nhom": False}}
    ok(gs.effective_sets(bien, {}, ranh)[0] == {"a1"}, "đúng bằng ngưỡng thì vào, thiếu một người thì không")

    thieu = {"b1": {"roi_nhom": False}, "b2": {"so_thanh_vien": None, "roi_nhom": False},
             "b3": {"so_thanh_vien": "9", "roi_nhom": False}, "b4": {"so_thanh_vien": 9},
             "b5": {"so_thanh_vien": 9, "roi_nhom": "false"}}
    ok(gs.effective_sets(thieu, {}, ranh)[0] == {"b4"},
       "không biết số thành viên / kiểu lạ → không giám sát; thiếu roi_nhom = chưa rời; roi_nhom kiểu lạ truthy → loại")

    ok(gs.effective_sets({"10": {"so_thanh_vien": 5, "roi_nhom": False}}, {10: "p"}, ranh)[1] == frozenset(),
       "khoá route kiểu số vẫn nhận ra là có route (không chặn nhầm nhóm đang trả lời)")
    ok(gs.effective_sets(q, {"60": "tro-ly-nha"}, cfg)[0] == {"10", "40"},
       "đổi route: 60 sang profile ngoài phạm vi → loại; 40 hết route đó → vào lại (tập tính lại theo route hiện tại)")


# ---------------------------------------------------------------------------------------------------------------------- doc_cau_hinh


def t_doc_cau_hinh():
    c = gs.parse_config(tho())
    ok((c.default_mode, c.directory, c.min_members, c.scan_interval_hours, c.scan_batch, c.retention_days) == ("on", "/tmp/gs", 3, 6.0, 20, 180),
       "mặc định khi thiếu khoá: 3 người, 6 giờ, lô 20, giữ 180 ngày")
    ok(c.excluded == {} and c.excluded_profiles == frozenset() and c.collect_only == frozenset(), "loai_tru / loai_tru_profile / chi_gom mặc định rỗng")
    ok(isinstance(c.collect_only, frozenset) and isinstance(c.excluded_profiles, frozenset) and isinstance(c.scan_interval_hours, float),
       "kiểu kết quả: frozenset, chu_ky_quet_gio là float")
    d = gs.parse_config(tho(mac_dinh="tat", so_thanh_vien_toi_thieu=5, chu_ky_quet_gio=0.5, lo_quet=7, giu_ngay=30,
                            loai_tru={"1": "a", "2": "b"}, loai_tru_profile=["p1", "p2", "p1"], chi_gom=["7", "8", "7"], _ghi_chu="bỏ qua"))
    ok((d.default_mode, d.min_members, d.scan_interval_hours, d.scan_batch, d.retention_days) == ("off", 5, 0.5, 7, 30), "đọc đủ số")
    ok(d.excluded == {"1": "a", "2": "b"} and d.excluded_profiles == {"p1", "p2"} and d.collect_only == {"7", "8"},
       "đọc loai_tru / loai_tru_profile / chi_gom (trùng thì gộp)")
    ok(gs.parse_config(tho(chu_ky_quet_gio=12)).scan_interval_hours == 12.0, "chu_ky_quet_gio nhận số nguyên")
    ok(gs.parse_config(tho()) == gs.parse_config(tho()), "hai cấu hình giống nhau so sánh bằng")
    with_dict = tho(loai_tru={"5": "x"})
    c2 = gs.parse_config(with_dict)
    with_dict["loai_tru"]["6"] = "y"
    ok(c2.excluded == {"5": "x"}, "cấu hình không dùng chung dict với đầu vào")

    ok(la_value_error(gs.parse_config, tho(nhom={})), 'khoá lạ ở cấp trên ("nhom") → ValueError')
    ok(la_value_error(gs.parse_config, tho(Chi_Gom=["1"])), "khoá lạ hoa thường khác → ValueError")
    ok(la_value_error(gs.parse_config, tho(loai_tru={"group:10": "x"})), '"group:10" trong loai_tru → ValueError')
    ok(la_value_error(gs.parse_config, tho(chi_gom=["group:10"])), '"group:10" trong chi_gom → ValueError')
    ok(la_value_error(gs.parse_config, tho(chi_gom=["-5"])), "mã nhóm có dấu trừ → ValueError (chỉ chữ số)")
    ok(la_value_error(gs.parse_config, tho(chi_gom=[10])), "mã nhóm kiểu số → ValueError (phải là chuỗi)")
    ok(la_value_error(gs.parse_config, tho(chi_gom=["١٢"])), "chữ số Unicode không phải 0-9 → ValueError")
    ok(la_value_error(gs.parse_config, tho(thu_muc="gs/du-lieu")), "thu_muc tương đối → ValueError")
    ok(la_value_error(gs.parse_config, tho(thu_muc="")), "thu_muc rỗng → ValueError")
    ok(la_value_error(gs.parse_config, tho(thu_muc=None)), "thu_muc không phải chuỗi → ValueError")
    ok(la_value_error(gs.parse_config, tho(mac_dinh="yes")), "mac_dinh ngoài {bat, tat} → ValueError")
    ok(la_value_error(gs.parse_config, tho(mac_dinh=True)), "mac_dinh kiểu bool → ValueError")
    ok(la_value_error(gs.parse_config, tho(phien_ban=2)), "phien_ban 2 → ValueError")
    ok(la_value_error(gs.parse_config, tho(phien_ban="1")), 'phien_ban "1" (chuỗi) → ValueError')
    ok(la_value_error(gs.parse_config, tho(phien_ban=True)), "phien_ban true → ValueError")
    ok(la_value_error(gs.parse_config, tho(phien_ban=1.0)), "phien_ban 1.0 → ValueError")
    for khoa in ("phien_ban", "mac_dinh", "thu_muc"):
        raw = tho()
        del raw[khoa]
        ok(la_value_error(gs.parse_config, raw), f"thiếu khoá bắt buộc {khoa} → ValueError")
    ok(la_value_error(gs.parse_config, []) and la_value_error(gs.parse_config, "x") and la_value_error(gs.parse_config, None),
       "đầu vào không phải object → ValueError")
    ok(la_value_error(gs.parse_config, tho(loai_tru_profile="tro-ly-nha")), "loai_tru_profile là chuỗi (không phải mảng) → ValueError")
    ok(la_value_error(gs.parse_config, tho(loai_tru_profile=[""])), "loai_tru_profile có phần tử rỗng → ValueError")
    ok(la_value_error(gs.parse_config, tho(loai_tru_profile=[3])), "loai_tru_profile có phần tử không phải chuỗi → ValueError")
    ok(la_value_error(gs.parse_config, tho(chi_gom="10")), "chi_gom là chuỗi → ValueError")
    ok(la_value_error(gs.parse_config, tho(loai_tru=["10"])), "loai_tru là mảng → ValueError")
    ok(la_value_error(gs.parse_config, tho(loai_tru={"10": 3})), "lý do loai_tru không phải chuỗi → ValueError")
    for khoa, xau in (("so_thanh_vien_toi_thieu", (0, -1, True, "3", 2.5)), ("lo_quet", (0, True, "20")), ("giu_ngay", (0, -5, 1.5))):
        ok(all(la_value_error(gs.parse_config, tho(**{khoa: v})) for v in xau), f"{khoa}: 0 / âm / bool / chuỗi / số lẻ → ValueError")
    ok(all(la_value_error(gs.parse_config, tho(chu_ky_quet_gio=v)) for v in (0, -1, True, "6", float("nan"), float("inf"))),
       "chu_ky_quet_gio: 0 / âm / bool / chuỗi / NaN / vô cực → ValueError")


# ---------------------------------------------------------------------------------------------------------------------- NguonCauHinh


def ghi_tep(p, noi_dung, giay):
    """Ghi tệp rồi đặt mtime cố định (khác nhau giữa các lần) — kiểm đổi tệp không phụ thuộc độ phân giải đồng hồ tệp."""
    if isinstance(noi_dung, dict):
        noi_dung = json.dumps(noi_dung, ensure_ascii=False)
    Path(p).write_bytes(noi_dung if isinstance(noi_dung, bytes) else noi_dung.encode("utf-8"))
    os.utime(p, ns=(giay * 10**9, giay * 10**9))


def t_nguon_cau_hinh():
    bat = BatLog()
    gs.logger.addHandler(bat)
    cu = os.environ.get(ENV)
    try:
        with tempfile.TemporaryDirectory() as d:
            tep = Path(d) / "giam-sat.json"
            os.environ[ENV] = str(tep)
            gio = {"t": 1000.0}
            source = gs.GroupMonitorSource()
            source.warner.clock = lambda: gio["t"]

            ok(source.config_file() == tep, "ZALO_GIAM_SAT_FILE đặt → dùng đường đó")
            ok(source.refresh() is None, "không có tệp → None (không giám sát nhóm nào)")
            w0 = bat.warnings_seen()
            ok(len(w0) == 1 and w0[0].startswith(TIEN_TO_LOG) and ENV in w0[0], "biến đặt tường minh mà tệp không có → một WARNING nhắc biến")
            bat.records.clear()

            ghi_tep(tep, tho(so_thanh_vien_toi_thieu=4), 10)
            c1 = source.refresh()
            ok(c1 is not None and c1.min_members == 4, "tệp tốt → nạp")
            ok(source.refresh() is c1, "tệp không đổi → trả lại đúng đối tượng cũ (không đọc lại)")

            ghi_tep(tep, "{ hỏng", 11)
            ok(source.refresh() is c1, "tốt rồi hỏng → giữ cấu hình cũ")
            w = bat.warnings_seen()
            ok(len(w) == 1 and w[0].startswith(TIEN_TO_LOG) and "giữ" in w[0], "hỏng sau khi tốt → một WARNING mở đầu 'Zalo-user: giám sát:' nói giữ luật cũ")
            gio["t"] += 30
            ok(source.refresh() is c1 and len(bat.warnings_seen()) == 1, "hỏng kéo dài: trong 10 phút không cảnh báo lại")
            gio["t"] += gs.WARN_EVERY_S
            source.refresh()
            ok(len(bat.warnings_seen()) == 2, "hỏng kéo dài: quá 10 phút thì nhắc lại")

            ghi_tep(tep, tho(so_thanh_vien_toi_thieu=5), 12)
            c2 = source.refresh()
            ok(c2 is not None and c2 is not c1 and c2.min_members == 5, "sửa tốt → nạp lại")
            ok(source.problem is None, "sửa tốt → hết trạng thái lỗi")

            # R6: XOÁ tệp = công tắc tắt của người vận hành (thiếu giam-sat.json = không giám sát nhóm nào); khác với tệp HỎNG (giữ luật cũ)
            tep.unlink()
            n_truoc = len(bat.warnings_seen())
            ok(source.refresh() is None, "tốt rồi tệp bị xoá → None (thôi giám sát, không giữ cấu hình cũ)")
            ok(source.good is None, "tốt rồi tệp bị xoá → không còn cấu hình nào được giữ")
            ok(len(bat.warnings_seen()) == n_truoc + 1 and bat.warnings_seen()[-1].startswith(TIEN_TO_LOG), "tệp bị xoá → một WARNING mở đầu 'Zalo-user: giám sát:'")
            gio["t"] += 30
            ok(source.refresh() is None and len(bat.warnings_seen()) == n_truoc + 1, "tệp còn thiếu: trong 10 phút không cảnh báo lại, vẫn None")
            gio["t"] += gs.WARN_EVERY_S
            ok(source.refresh() is None and len(bat.warnings_seen()) == n_truoc + 2, "tệp còn thiếu: quá 10 phút thì nhắc lại, vẫn None")
            ghi_tep(tep, tho(so_thanh_vien_toi_thieu=6), 13)
            c3 = source.refresh()
            ok(c3 is not None and c3.min_members == 6, "tệp trở lại (nội dung mới) → nạp")

            ghi_tep(tep, json.dumps(tho(chi_gom=["1"])).encode("utf-8").replace(b'"chi_gom"', b'"chi_gom": ["1"], "chi_gom"'), 14)
            ok(source.refresh() is c3, "khoá trùng trong tệp JSON → coi là hỏng, giữ cấu hình cũ")
            ghi_tep(tep, tho(nhom={}), 15)
            ok(source.refresh() is c3, "khoá lạ ở cấp trên → hỏng, giữ cấu hình cũ")
            ghi_tep(tep, b"\xef\xbb\xbf" + json.dumps(tho(so_thanh_vien_toi_thieu=7)).encode("utf-8"), 16)
            c4 = source.refresh()
            ok(c4 is not None and c4.min_members == 7, "tệp có BOM UTF-8 (Windows) vẫn đọc được")

            # tệp hỏng NGAY TỪ ĐẦU: không giám sát nhóm nào, sửa xong thì nạp
            moi = gs.GroupMonitorSource()
            moi.warner.clock = lambda: gio["t"]
            ghi_tep(tep, "không phải json", 20)
            ok(moi.refresh() is None, "tệp hỏng lần đầu → None (không giám sát nhóm nào)")
            ok(moi.refresh() is None, "gọi lại vẫn None")
            ghi_tep(tep, tho(), 21)
            ok(moi.refresh() is not None, "sửa tệp hỏng-từ-đầu thành tốt → nạp")

            # tệp có mà là thư mục → hỏng
            thu = Path(d) / "la-thu-muc"
            thu.mkdir()
            os.environ[ENV] = str(thu)
            ok(gs.GroupMonitorSource().refresh() is None, "đường là thư mục → None, không ném lỗi")

            # đổi biến môi trường sang tệp khác → bỏ trạng thái cũ
            tep2 = Path(d) / "khac.json"
            ghi_tep(tep2, tho(giu_ngay=9), 30)
            os.environ[ENV] = str(tep2)
            ok(source.refresh() is not None and source.refresh().retention_days == 9, "đổi ZALO_GIAM_SAT_FILE → nạp tệp mới, không giữ cấu hình của tệp cũ")
            os.environ[ENV] = str(Path(d) / "khong-co.json")
            ok(source.refresh() is None, "đổi sang tệp không tồn tại → None (không giữ cấu hình của tệp cũ)")

            # đường mặc định cạnh plugin
            os.environ.pop(ENV, None)
            ok(gs.GroupMonitorSource().config_file() == ROOT / "group-monitor.json",
               "không đặt biến → <thư mục gốc plugin>/group-monitor.json (module nằm ở features/, gốc plugin là thư mục cha)")
    finally:
        gs.logger.removeHandler(bat)
        if cu is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = cu


# ---------------------------------------------------------------------------------------------------------------------- ghi / đọc tệp


def doc_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def quyen_600(p):
    return os.name == "nt" or stat.S_IMODE(os.stat(p).st_mode) == 0o600


def t_ghi_doc_tep():
    bat = BatLog()
    gs.logger.addHandler(bat)
    try:
        with tempfile.TemporaryDirectory() as d:
            thu = os.path.join(d, "chua", "co")   # chưa tồn tại → ghi_* tự tạo
            ok(gs.read_scanned_groups(thu) == {}, "doc_nhom_quet: thư mục / tệp chưa có → {}")
            ok(bat.warnings_seen() == [], "chưa có tệp là bình thường, không cảnh báo")

            nhom = {"10": {"id": "10", "ten": "Nhóm Việt 🙂 test", "so_thanh_vien": 12, "roi_nhom": False, "lan_dau": 1, "lan_cuoi": 2,
                           "cho_duyet": None, "loi": None, "ten_cu": ["Tên cũ"]},
                    "20": {"id": "20", "ten": "B", "so_thanh_vien": 2, "roi_nhom": True}}
            gs.write_scanned_groups(thu, nhom)
            p = Path(thu) / "nhom-quet.json"
            ok(p.is_file() and quyen_600(p), "ghi_nhom_quet: tạo thư mục + tệp nhom-quet.json quyền 600")
            ok(gs.read_scanned_groups(thu) == nhom, "ghi rồi đọc lại: giữ nguyên (tiếng Việt, emoji, null, mảng)")
            ok(doc_json(p).get("phien_ban") == 1 and "nhom" in doc_json(p), "nhom-quet.json có phien_ban 1 + nhom")
            gs.write_scanned_groups(thu, {"30": {"so_thanh_vien": 9, "roi_nhom": False}})
            ok(gs.read_scanned_groups(thu) == {"30": {"so_thanh_vien": 9, "roi_nhom": False}}, "ghi đè thay hẳn nội dung cũ")
            ok(sorted(os.listdir(thu)) == ["nhom-quet.json"], "không để tệp tạm lại")

            # ghi hỏng giữa chừng → tệp cũ còn nguyên, không còn tệp tạm
            that = os.replace
            try:
                def hong(*a, **kw):
                    raise OSError("đĩa đầy giả")
                gs.os.replace = hong
                loi = False
                try:
                    gs.write_scanned_groups(thu, {"99": {"so_thanh_vien": 5, "roi_nhom": False}})
                except OSError:
                    loi = True
            finally:
                gs.os.replace = that
            ok(loi, "lỗi ghi được ném cho người gọi (họ tự cảnh báo)")
            ok(gs.read_scanned_groups(thu) == {"30": {"so_thanh_vien": 9, "roi_nhom": False}}, "ghi lỗi giữa chừng → tệp cũ còn nguyên")
            ok(sorted(os.listdir(thu)) == ["nhom-quet.json"], "ghi lỗi giữa chừng → dọn tệp tạm")

            # đọc tệp hỏng → {} + cảnh báo, không ném
            p.write_text("{ hỏng", encoding="utf-8")
            ok(gs.read_scanned_groups(thu) == {}, "nhom-quet.json hỏng → {} (lượt quét sau ghi lại)")
            ok(any(m.startswith(TIEN_TO_LOG) for m in bat.warnings_seen()), "nhom-quet.json hỏng → WARNING mở đầu 'Zalo-user: giám sát:'")
            p.write_text(json.dumps({"phien_ban": 2, "nhom": {"1": {}}}), encoding="utf-8")
            ok(gs.read_scanned_groups(thu) == {}, "nhom-quet.json sai phien_ban → {}")
            p.write_text(json.dumps({"phien_ban": 1, "nhom": {"1": {"so_thanh_vien": 4}, "x": {"so_thanh_vien": 4}, "2": 7}}), encoding="utf-8")
            ok(gs.read_scanned_groups(thu) == {"1": {"so_thanh_vien": 4}}, "dòng sai (mã không phải chữ số / không phải object) bị bỏ, dòng đúng giữ")

            # hieu-luc.json
            gs.write_effective(thu, frozenset({"20", "10", "3"}), frozenset({"3"}), 1763200000123)
            hp = Path(thu) / "hieu-luc.json"
            j = doc_json(hp)
            ok(j == {"phien_ban": 1, "luc": 1763200000123, "giam_sat": ["10", "20", "3"], "chi_giam_sat": ["3"]},
               "hieu-luc.json đúng lược đồ (phien_ban, luc, giam_sat, chi_giam_sat); danh sách sắp xếp ổn định")
            ok(quyen_600(hp), "hieu-luc.json quyền 600")
            gs.write_effective(thu, [], [], 5)
            ok(doc_json(hp) == {"phien_ban": 1, "luc": 5, "giam_sat": [], "chi_giam_sat": []}, "ghi tập rỗng + ghi đè")
            ok(sorted(os.listdir(thu)) == ["hieu-luc.json", "nhom-quet.json"], "không để tệp tạm lại (hieu-luc)")
    finally:
        gs.logger.removeHandler(bat)


# ---------------------------------------------------------------------------------------------------------------------- gop_nhom_quet


def t_gop_nhom_quet():
    gop = gs.merge_scan
    cfg = gs.parse_config(tho(so_thanh_vien_toi_thieu=3))

    # nhóm mới
    r1 = gop({}, [{"id": "10", "ten": "A", "so_thanh_vien": 12, "la_pho": False, "nguoi_lap": "u1", "so_quan_tri": 2},
                  {"id": "20", "ten": "B", "so_thanh_vien": 5}], 1000)
    g = r1["10"]
    ok(set(r1) == {"10", "20"}, "nhóm mới: mỗi nhóm của lượt quét có một dòng, khoá là mã nhóm")
    ok((g["ten"], g["so_thanh_vien"], g["la_pho"], g["nguoi_lap"], g["so_quan_tri"]) == ("A", 12, False, "u1", 2), "nhóm mới: lấy mọi trường của lượt quét")
    ok((g["lan_dau"], g["lan_cuoi"], g["roi_nhom"], g["ten_cu"]) == (1000, 1000, False, []), "nhóm mới: lan_dau = lan_cuoi = luc, roi_nhom False, ten_cu rỗng")

    # thấy lại: giữ lan_dau, cập nhật lan_cuoi + trường mới
    r2 = gop(r1, [{"id": "10", "ten": "A", "so_thanh_vien": 13, "la_pho": True, "nguoi_lap": "u1", "so_quan_tri": 2},
                  {"id": "20", "ten": "B", "so_thanh_vien": 5}], 2000)
    ok((r2["10"]["lan_dau"], r2["10"]["lan_cuoi"], r2["10"]["so_thanh_vien"], r2["10"]["la_pho"]) == (1000, 2000, 13, True),
       "thấy lại: giữ lan_dau, lan_cuoi = luc, trường mới ghi đè")

    # vắng ở lượt quét: roi_nhom True, giữ lịch sử, lan_cuoi = lần cuối còn thấy
    r3 = gop(r2, [{"id": "20", "ten": "B", "so_thanh_vien": 5}], 3000)
    v = r3["10"]
    ok(v["roi_nhom"] is True and v["lan_cuoi"] == 2000 and v["lan_dau"] == 1000, "vắng ở lượt quét: roi_nhom True, lan_cuoi giữ nguyên (lần cuối còn thấy), lan_dau giữ")
    ok(v["ten"] == "A" and v["so_thanh_vien"] == 13 and v["ten_cu"] == [], "vắng ở lượt quét: các trường cũ (lịch sử) còn nguyên")
    ok(r3["20"]["roi_nhom"] is False and r3["20"]["lan_cuoi"] == 3000, "nhóm còn thấy không bị ảnh hưởng")
    ok(gop(r3, [{"id": "20", "ten": "B", "so_thanh_vien": 5}], 3500)["10"]["lan_cuoi"] == 2000, "vắng nhiều lượt liền: lan_cuoi vẫn là lần cuối còn thấy")
    ok(gop({}, [], 1) == {} and gop(r1, [], 9)["10"]["roi_nhom"] is True, "lượt quét rỗng: không có gì thì {}; nhóm đã biết đều thành roi_nhom")

    # quay lại nhóm
    r4 = gop(r3, [{"id": "10", "ten": "A", "so_thanh_vien": 4}, {"id": "20", "ten": "B", "so_thanh_vien": 5}], 4000)
    ok((r4["10"]["roi_nhom"], r4["10"]["lan_cuoi"], r4["10"]["lan_dau"]) == (False, 4000, 1000), "nhóm quay lại: roi_nhom False, lan_cuoi mới, lan_dau cũ")

    # end-to-end tập hiệu lực trên kết quả gộp
    ok(gs.effective_sets(r2, {}, cfg)[0] == {"10", "20"}, "tập hiệu lực trên kết quả gộp: cả hai nhóm còn thấy")
    ok(gs.effective_sets(r3, {}, cfg)[0] == {"20"}, "tập hiệu lực trên kết quả gộp: nhóm vắng (roi_nhom) bị loại → thôi ghi")
    ok(gs.effective_sets(r4, {}, cfg)[0] == {"10", "20"}, "tập hiệu lực trên kết quả gộp: nhóm quay lại vào lại")

    # đổi tên: giữ theo mã, tên cũ vào ten_cu (mới nhất cuối, không trùng)
    r = gop({}, [{"id": "7", "ten": "A", "so_thanh_vien": 5}], 1)
    r = gop(r, [{"id": "7", "ten": "A", "so_thanh_vien": 5}], 2)
    ok(r["7"]["ten_cu"] == [], "tên không đổi → ten_cu không thêm")
    r = gop(r, [{"id": "7", "ten": "B", "so_thanh_vien": 5}], 3)
    ok(list(r) == ["7"] and r["7"]["ten"] == "B" and r["7"]["ten_cu"] == ["A"] and r["7"]["lan_dau"] == 1,
       "đổi tên: vẫn một dòng theo mã, ten mới, ten_cu có tên cũ, lan_dau giữ")
    r = gop(r, [{"id": "7", "ten": "C", "so_thanh_vien": 5}], 4)
    ok(r["7"]["ten_cu"] == ["A", "B"], "đổi tên hai lần: giữ cả hai tên cũ, mới nhất cuối")
    r = gop(r, [{"id": "7", "ten": "B", "so_thanh_vien": 5}], 5)
    ok(r["7"]["ten"] == "B" and r["7"]["ten_cu"] == ["A", "B", "C"], "đổi về tên cũ: tên vừa bỏ (C) vào ten_cu")
    r = gop(r, [{"id": "7", "ten": "C", "so_thanh_vien": 5}], 6)
    ok(r["7"]["ten_cu"] == ["A", "B", "C"], "đổi qua lại giữa hai tên đã có trong ten_cu → không trùng")
    r = gop({"8": {"id": "8", "ten": "X", "so_thanh_vien": 5, "ten_cu": ["Z"], "roi_nhom": False, "lan_dau": 1, "lan_cuoi": 1}},
            [{"id": "8", "ten": "Y", "so_thanh_vien": 5}], 2)
    ok(r["8"]["ten_cu"] == ["Z", "X"], "đổi tên: giữ ten_cu đã có, thêm tên cũ vào cuối")

    # không sửa đầu vào, kết quả không dùng chung đối tượng con với đầu vào
    cu = {"10": {"id": "10", "ten": "A", "so_thanh_vien": 12, "ten_cu": ["Q"], "roi_nhom": False, "lan_dau": 1, "lan_cuoi": 2},
          "30": {"id": "30", "ten": "D", "so_thanh_vien": 7, "ten_cu": [], "roi_nhom": False, "lan_dau": 1, "lan_cuoi": 2}}
    moi = [{"id": "10", "ten": "A2", "so_thanh_vien": 12, "extra": ["x"]}, {"id": "40", "ten": "N", "so_thanh_vien": 3, "extra": ["y"]}]
    cu_truoc, moi_truoc = copy.deepcopy(cu), copy.deepcopy(moi)
    kq = gop(cu, moi, 5)
    ok(cu == cu_truoc and moi == moi_truoc, "không sửa đầu vào cu / moi (kể cả nhóm đổi tên và nhóm vắng)")
    kq["10"]["ten_cu"].append("z")
    kq["40"]["extra"].append("z")
    kq["30"]["ten_cu"].append("z")
    ok(cu == cu_truoc and moi == moi_truoc, "sửa kết quả sau đó cũng không động tới đầu vào (không dùng chung đối tượng con)")

    # dòng lượt quét hỏng một phần (loi): trường nó thiếu / None giữ giá trị đã lưu
    nen = gop({}, [{"id": "10", "ten": "A", "so_thanh_vien": 12, "cho_duyet": 3, "la_pho": True}], 100)
    h1 = gop(nen, [{"id": "10", "loi": "lệnh đọc nhóm lỗi"}], 200)["10"]
    ok((h1["ten"], h1["so_thanh_vien"], h1["cho_duyet"], h1["la_pho"]) == ("A", 12, 3, True), "dòng chỉ có id + loi: giữ ten / so_thanh_vien / cho_duyet / la_pho đã lưu")
    ok(h1["loi"] == "lệnh đọc nhóm lỗi" and h1["roi_nhom"] is False and h1["lan_cuoi"] == 200 and h1["lan_dau"] == 100,
       "dòng hỏng vẫn tính là còn thấy nhóm (nằm trong lượt quét): ghi loi, roi_nhom False, lan_cuoi = luc")
    h2 = gop(nen, [{"id": "10", "ten": "A", "so_thanh_vien": 14, "cho_duyet": None, "loi": "166"}], 200)["10"]
    ok(h2["so_thanh_vien"] == 14 and h2["cho_duyet"] == 3 and h2["loi"] == "166", "hỏng một phần (cho_duyet None): trường đọc được thì lấy mới, trường None giữ cũ")
    h3 = gop(nen, [{"id": "10", "ten": None, "so_thanh_vien": None, "loi": "x"}], 200)["10"]
    ok((h3["ten"], h3["so_thanh_vien"], h3["ten_cu"]) == ("A", 12, []), "dòng hỏng có ten / so_thanh_vien None: giữ cũ, không tính là đổi tên")
    h4 = gop(gop(nen, [{"id": "10", "loi": "x"}], 200), [{"id": "10", "ten": "A", "so_thanh_vien": 12, "cho_duyet": None}], 300)["10"]
    ok(h4["loi"] is None and h4["cho_duyet"] is None, "lượt quét tốt sau đó xoá loi (và cho_duyet None của dòng tốt là giá trị thật)")
    moi_loi = gop({}, [{"id": "99", "loi": "không đọc được"}], 50)["99"]
    ok((moi_loi["lan_dau"], moi_loi["roi_nhom"], moi_loi["loi"]) == (50, False, "không đọc được") and "so_thanh_vien" not in moi_loi,
       "nhóm mới mà dòng quét hỏng hẳn: có dòng (id + loi + mốc), chưa có số thành viên")
    ok(gs.effective_sets({"99": moi_loi}, {}, cfg)[0] == frozenset(), "nhóm chưa biết số thành viên → chưa giám sát")

    # dòng quét không có mã nhóm hợp lệ bị bỏ, không làm hỏng lượt gộp
    kq = gop(r1, [{"id": 5, "ten": "n"}, {"ten": "không mã"}, {"id": "x1", "ten": "n"}, "rác", {"id": "10", "ten": "A", "so_thanh_vien": 12}], 7)
    ok(set(kq) == {"10", "20"} and kq["10"]["lan_cuoi"] == 7 and kq["20"]["roi_nhom"] is True, "dòng quét sai mã / sai kiểu bị bỏ; dòng đúng vẫn được gộp")


# ---------------------------------------------------------------------------------------------------------------------- tệp mẫu


def t_mau():
    mau = json.loads((ROOT / "group-monitor.json.mau").read_text(encoding="utf-8"))
    c = gs.parse_config(mau)
    ok(c.default_mode == "off" and c.directory.startswith("/"), "group-monitor.json.mau qua được parse_config (mẫu bảo thủ: default off)")
    ok("_notes" in mau, "group-monitor.json.mau có khoá _notes giải thích")
    ok(all(i.startswith("1000000") for i in c.collect_only | set(c.excluded)),
       "group-monitor.json.mau chỉ có mã nhóm giả")


# ====================================================================================================================== Task 5
# sổ giám sát (SoGiamSat) + điều phối (GiamSat) + chan_gui_tu_tep


SELF = "999"
_MTIME = itertools.count(1000)


class MoiTruong:
    """Một ca: thư mục tạm + giam-sat.json (ZALO_GIAM_SAT_FILE) + thư mục dữ liệu ``thu``. ``with`` đóng mọi GiamSat đã mở rồi mới xoá thư
    mục (Windows không xoá được tệp SQLite còn mở)."""

    def __init__(self, cau_hinh=True, **them):
        self._cau_hinh, self._them = cau_hinh, them
        self.mo = []

    def __enter__(self):
        self._td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        d = Path(self._td.name)
        self.thu = d / "du-lieu"
        self.tep = d / "giam-sat.json"
        self._env_cu = os.environ.get(ENV)
        os.environ[ENV] = str(self.tep)
        if self._cau_hinh:
            self.ghi_cau_hinh(**self._them)
        return self

    def ghi_cau_hinh(self, **them):
        raw = {"phien_ban": 1, "mac_dinh": "bat", "thu_muc": str(self.thu), "so_thanh_vien_toi_thieu": 3}
        raw.update(them)
        ghi_tep(self.tep, raw, next(_MTIME))

    def nhom_quet(self, nhom):
        gs.write_scanned_groups(str(self.thu), nhom)

    def giam_sat(self, routes=None, **kw):
        g = gs.GroupMonitor(routes or {}, **kw)
        self.mo.append(g)
        g._pool.submit(g._load).result(timeout=10)
        return g

    def from_environment(self, routes=None):
        g = gs.GroupMonitor.from_environment(routes or {})
        if g is not None:
            self.mo.append(g)
        return g

    def db(self):
        return self.thu / gs.LEDGER_FILE_NAME

    def dem(self, bang, where="1=1", args=()):
        if not self.db().exists():
            return 0
        c = sqlite3.connect(str(self.db()))
        try:
            return c.execute(f"SELECT COUNT(*) FROM {bang} WHERE {where}", args).fetchone()[0]
        finally:
            c.close()

    def hang(self, sql, args=()):
        c = sqlite3.connect(str(self.db()))
        c.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in c.execute(sql, args)]
        finally:
            c.close()

    def __exit__(self, *exc):
        for g in self.mo:
            try:
                g.close()
            except Exception:  # noqa: BLE001
                pass
        if self._env_cu is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = self._env_cu
        self._td.cleanup()
        return False


def nhom(**ds):
    """``nhom(g10=5, g20=2)`` → dòng nhom-quet.json cho từng mã (số thành viên)."""
    return {k[1:]: {"id": k[1:], "ten": f"Nhóm {k[1:]}", "so_thanh_vien": v, "roi_nhom": False, "lan_dau": 1, "lan_cuoi": 1, "ten_cu": []}
            for k, v in ds.items()}


def tin(gid, mid, **them):
    m = {"chat_id": gid, "chat_type": "group", "sender_id": "5", "sender_name": "Người 5", "message_id": mid, "msg_type": "webchat",
         "tep": None, "is_self": False, "text": f"chào {mid}", "media": [], "ts": 1763200000000}
    m.update(them)
    return m


def su_kien(gid, loai="join", ts=1763200000000, **them):
    ev = {"loai": loai, "act": loai, "group_id": gid, "group_name": "N", "nguoi_lam": "5", "nguoi_bi": [{"id": "6", "ten": "Sáu"}],
          "la_minh": False, "so_cho_duyet": None, "ts": ts}
    ev.update(them)
    return ev


def nhom_zalo(ten, so, nguoi_lap="1", quan_tri=(), thanh_vien=None):
    return {"ten": ten, "so_thanh_vien": so, "nguoi_lap": nguoi_lap, "quan_tri": list(quan_tri),
            "thanh_vien": list(thanh_vien) if thanh_vien is not None else [str(100 + i) for i in range(so)]}


class Zalo:
    """``goi`` giả cho GiamSat.quet: trả lời bốn lệnh đọc theo bảng; ghi lại mọi lệnh."""

    def __init__(self, nhom_ds, cho_duyet=None, ten=None, list_loi=None):
        self.nhom = nhom_ds           # mã → nhom_zalo(...)
        self.cho_duyet = cho_duyet or {}   # mã → danh sách người | dict lỗi
        self.ten = ten if ten is not None else {}
        self.list_loi = list_loi
        self.lenh = []

    async def __call__(self, req):
        self.lenh.append(copy.deepcopy(req))
        op = req["op"]
        if op == "list_groups":
            return self.list_loi or {"ok": True, "ids": list(self.nhom)}
        if op == "group_info_batch":
            return {"ok": True, "groups": {i: copy.deepcopy(self.nhom[i]) for i in req["ids"] if i in self.nhom}}
        if op == "group_members":
            return {"ok": True, "profiles": {u: {"ten": self.ten.get(u, f"Người {u}")} for u in req["ids"]}}
        if op == "pending_members":
            v = self.cho_duyet.get(req["thread_id"], [])
            return v if isinstance(v, dict) else {"ok": True, "users": v}
        return {"ok": False, "error": "lệnh lạ"}

    def dem(self, op, **dk):
        return sum(1 for r in self.lenh if r["op"] == op and all(r.get(k) == v for k, v in dk.items()))


class ZaloInfoLoi(Zalo):
    """Như Zalo nhưng group_info_batch của lô có mã trong ``loi_ids`` trả lỗi (sidecar rớt giữa lượt)."""

    def __init__(self, nhom_ds, loi_ids, **kw):
        super().__init__(nhom_ds, **kw)
        self.loi_ids = set(loi_ids)

    async def __call__(self, req):
        if req["op"] == "group_info_batch" and self.loi_ids & set(req["ids"]):
            self.lenh.append(copy.deepcopy(req))
            return {"ok": False, "error": "not connected"}
        return await super().__call__(req)


def chay(co):
    return asyncio.run(co)


def t_loai_tin_va_chu():
    bang = {"webchat": "chu", "chat.photo": "anh", "chat.doodle": "anh", "share.file": "tep", "chat.video.msg": "video",
            "chat.voice": "thoai", "chat.sticker": "sticker", "chat.gif": "sticker", "chat.recommended": "danh_thiep",
            "chat.link": "lien_ket", "chat.location.new": "khac", "chat.todo": "khac", "": "khac", None: "khac", 5: "khac"}
    sai = {k: gs.message_kind(k) for k, v in bang.items() if gs.message_kind(k) != v}
    ok(not sai, f"loai_tin: bảng msgType của zca-js → loại (sai: {sai})")
    ok({gs.message_kind(k) for k in bang} <= {"chu", "anh", "tep", "video", "thoai", "sticker", "danh_thiep", "lien_ket", "khac"},
       "loai_tin chỉ trả chín loại đã định")

    url = "https://f21-zpc.zdn.vn/x/bao-cao.xlsx?sig=abc123&exp=99"
    ok(gs.strip_media_paths(f"bao-cao.xlsx\n{url}", [{"type": "link", "url": url}]) == "bao-cao.xlsx",
       "chu_bo_duong_dan: bỏ dòng trùng url của media (đường tải có chữ ký)")
    ok(gs.strip_media_paths("xin chào\nhttps://vi.wikipedia.org", []) == "xin chào\nhttps://vi.wikipedia.org", "không có media → giữ nguyên chữ")
    ok(gs.strip_media_paths(f"a\n{url[:40]}… [cắt bớt 9 ký tự]", [{"type": "link", "url": url}]) == "a",
       "dòng url bị sidecar cắt bớt (tiền tố của url media) cũng bỏ")
    ok(gs.strip_media_paths(f"  {url}  \nb", [{"type": "thumb", "url": url}]) == "b", "dòng có khoảng trắng hai đầu vẫn nhận ra")
    ok(gs.strip_media_paths(None, [{"url": url}]) == "" and gs.strip_media_paths("x", None) == "x" and gs.strip_media_paths("x", [None, {"url": 5}]) == "x",
       "đầu vào lạ không ném lỗi")


def t_chu_khong_giu_duong_dan():
    """Soát cuối Important 2 — ràng buộc chung "sổ giám sát KHÔNG lưu đường tải tệp có chữ ký": kiểm cột ``tin.chu`` ĐÃ GHI (qua ghi_tin).
    Lọt ở hai dạng: (a) nội dung không có title / description / href → sidecar ghi JSON.stringify(content) (có thumb, params.hd); (b) đường dẫn
    nằm GIỮA dòng (chu_bo_duong_dan chỉ bỏ dòng trùng url của media). Mọi http(s) còn lại → "[liên kết: <tên máy>]" (giữ tên máy cho bộ
    đánh giá đếm dịch vụ chia sẻ ngoài, bỏ đường + tham số); tin không có đường dẫn giữ nguyên."""
    thumb = "https://f21-zpc.zdn.vn/jpg/123/abc.jpg?sig=SECRET1&exp=99"
    hd = "https://f22.zdn.vn/hd.jpg?sig=SECRET2"
    href = "https://f21-group-zf.zdn.vn/file/xyz?sig=SECRET3"
    ca = [
        ("json", tin("10", "j1", msg_type="chat.photo", text=json.dumps({"thumb": thumb, "params": json.dumps({"hd": hd})}),
                     media=[{"type": "thumb", "url": thumb}]), None),
        ("json-cat", tin("10", "j2", msg_type="chat.sticker", text='{"id":1,"thumb":"' + thumb[:30] + "… [cắt bớt 80 ký tự]", media=[]), None),
        ("json-dong", tin("10", "j3", msg_type="chat.recommended", text='Nguyễn A\n{"qrCodeUrl":"' + thumb + '","phone":"09"}', media=[]),
         "Nguyễn A"),
        ("giua-dong", tin("10", "g1", msg_type="share.file", text=f"Bang luong\nxem tai {href}", media=[{"type": "link", "url": href}]),
         "Bang luong\nxem tai [liên kết: f21-group-zf.zdn.vn]"),
        ("chu-thuong", tin("10", "c1", text="xem https://drive.google.com/file/d/ABC/view?usp=sharing nhé\nvà http://x.vn/a?b=1"),
         "xem [liên kết: drive.google.com] nhé\nvà [liên kết: x.vn]"),
        ("thoat", tin("10", "t1", msg_type="chat.link", text="Ảnh gốc\nhd=https:\\/\\/f22.zdn.vn\\/hd.jpg?sig=SECRET4", media=[]),
         "Ảnh gốc\nhd=[liên kết: f22.zdn.vn]"),
        ("mat-khau-url", tin("10", "u1", text="vào HTTPS://admin:MatKhau9@Example.COM/x?k=SECRET5"), "vào [liên kết: example.com]"),
        ("khong-url", tin("10", "k1", text="  Đội mua báo cáo:\n- 12 bộ\n- thiếu keo  "), "  Đội mua báo cáo:\n- 12 bộ\n- thiếu keo  "),
        ("json-go-tay", tin("10", "k2", text='{"so_bo": 12}'), '{"so_bo": 12}'),
        ("chu-thich-ngoac-vuong", tin("10", "k3", msg_type="chat.photo", text="[GHI CHU] lỗi bàn\n" + thumb, media=[{"type": "link", "url": thumb}]),
         "[GHI CHU] lỗi bàn"),   # chú thích ảnh mở đầu "[" KHÔNG phải bản JSON (JSON.stringify của object luôn mở đầu "{")
    ]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        so = gs.MonitorLedger(os.path.join(d, "so.db"))
        try:
            for ten, m, mong in ca:
                so.record_message(m)
                chu = so._conn().execute("SELECT chu FROM tin WHERE msg_id = ?", (m["message_id"],)).fetchone()[0]
                ok(chu == mong, f"chu đã ghi ({ten}): {chu!r} == {mong!r}")
            con = so._conn().execute("SELECT COUNT(*) FROM tin WHERE chu LIKE '%://%' OR chu LIKE '%:\\/\\/%' OR chu LIKE '%SECRET%' "
                                     "OR chu LIKE '%sig=%'").fetchone()[0]
            ok(con == 0, f"không dòng nào của sổ còn đường dẫn / chữ ký ({con})")
        finally:
            so.close()


def t_so_giam_sat():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        p = os.path.join(d, "con", "so.db")
        so = gs.MonitorLedger(p)
        try:
            ok(os.path.isfile(p) and quyen_600(p), "SoGiamSat: tạo tệp sổ (và thư mục cha) quyền 600")
            c = so._conn()
            ok(c.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal", "sổ chạy WAL")
            ok(c.execute("PRAGMA busy_timeout").fetchone()[0] == 5000, "busy_timeout 5000")
            url = "https://f21-zpc.zdn.vn/x/bao-cao.xlsx?sig=abc123"
            m = tin("10", "m1", msg_type="share.file", text=f"bao-cao.xlsx\n{url}", media=[{"type": "link", "url": url}],
                    tep={"ten": "bao-cao.xlsx", "duoi": "xlsx", "co": 12345}, recovered=True)
            ok(so.record_message(m) is True, "ghi_tin: lần đầu → True")
            ok(so.record_message(dict(m, text="khác")) is False, "ghi_tin: trùng msg_id → False lần hai (tin lấy bù trùng thì bỏ)")
            r = so._conn().execute("SELECT * FROM tin").fetchall()
            cot = [x[0] for x in so._conn().execute("SELECT * FROM tin").description]
            h = dict(zip(cot, r[0]))
            ok(len(r) == 1 and h["loai_tin"] == "tep" and h["duoi_tep"] == "xlsx" and h["ten_tep"] == "bao-cao.xlsx" and h["co_tep"] == 12345,
               "ghi_tin tệp: loai_tin tep, duoi xlsx, ten_tep, co_tep")
            ok("https://" not in (h["chu"] or "") and h["chu"] == "bao-cao.xlsx", "ghi_tin tệp: chu KHÔNG còn dòng https://… của media")
            ok(h["lay_bu"] == 1 and h["la_minh"] == 0 and h["group_id"] == "10" and h["ts"] == 1763200000000, "lay_bu / la_minh / group_id / ts (ms)")
            ok(set(cot) == {"msg_id", "group_id", "sender_id", "sender_name", "la_minh", "loai_tin", "chu", "ten_tep", "duoi_tep", "co_tep", "ts",
                            "lay_bu", "ghi_luc"}, "bảng tin đúng các cột của brief")
            ok(so.record_message(tin("10", "")) is False and so.record_message(tin("group:10", "m9")) is False, "thiếu msg_id / mã nhóm sai → không ghi")
            so.record_message(tin("10", "m2", is_self=True, ts=1763200))
            h2 = so._conn().execute("SELECT la_minh, ts FROM tin WHERE msg_id='m2'").fetchone()
            ok(h2 == (1, 1763200000), "is_self → la_minh 1; ts tính bằng giây được đổi sang ms")

            # su_kien: chống trùng kể cả khi nguoi_lam null
            ok(so.record_event(su_kien("10", nguoi_lam=None)) is True and so.record_event(su_kien("10", nguoi_lam=None)) is False,
               "ghi_su_kien: trùng (nhóm, loại, người làm null, người bị, ts) → False lần hai")
            ok(so.record_event(su_kien("10", nguoi_bi=[{"ten": "Sáu", "id": "6"}], nguoi_lam=None)) is False,
               "ghi_su_kien: nguoi_bi chuẩn hoá (thứ tự khoá không làm thành sự kiện mới)")
            ok(so.record_event(su_kien("10", ts=1763200000001)) is True, "ghi_su_kien: khác ts → sự kiện mới")
            ok(so.record_event({"loai": "join"}) is False, "ghi_su_kien: thiếu mã nhóm → False")
            hs = so._conn().execute("SELECT nguoi_bi, nguoi_lam FROM su_kien ORDER BY id").fetchall()
            ok(json.loads(hs[0][0]) == [{"id": "6", "ten": "Sáu"}] and hs[0][1] == "", "nguoi_bi lưu JSON; nguoi_lam không rõ lưu ''")

            # thanh_vien
            ok(so.update_members("10", [{"uid": "a1", "ten": "A"}, {"uid": "b1", "ten": "B"}], 1000) == (0, 0),
               "cap_nhat_thanh_vien: uid không phải chữ số bị bỏ")
            ok(so.update_members("10", [{"uid": "1", "ten": "A", "vai_tro": "truong"}, {"uid": "2", "ten": "B"}], 1000) == (2, 0),
               "cap_nhat_thanh_vien: lần 1 [a, b] → (2, 0)")
            ok(so.update_members("10", [{"uid": "2", "ten": ""}, {"uid": "3", "ten": "C"}], 2000) == (1, 1), "lần 2 [b, c] → (1, 1)")
            tv = {r[0]: r[1:] for r in so._conn().execute("SELECT uid, ten, vai_tro, thay_dau, thay_cuoi, ra_luc FROM thanh_vien WHERE group_id='10'")}
            ok(tv["1"][4] == 2000 and tv["2"][4] is None and tv["3"][4] is None, "a có ra_luc; b, c chưa ra")
            ok(tv["2"][0] == "B" and tv["2"][2:4] == (1000, 2000), "b: tên rỗng lần sau không xoá tên đã biết; thay_dau giữ, thay_cuoi mới")
            ok(so.update_members("10", [{"uid": "3"}], 3000, complete=False) == (0, 0),
               "danh sách thiếu (day_du False) → không đánh dấu ai ra")
            ok(so.update_members("10", [], 3000) == (0, 0), "danh sách rỗng → không đánh dấu ai ra")
            ok(so._conn().execute("SELECT ra_luc FROM thanh_vien WHERE uid='2'").fetchone()[0] is None, "b vẫn chưa ra sau hai lần trên")
            ok(so.update_members("10", [{"uid": "1"}, {"uid": "2"}, {"uid": "3"}], 4000) == (1, 0),
               "a quay lại → tính là người mới, ra_luc xoá")
            ok(so.known_names(["1", "2", "3", "77"]) == {"1": "A", "2": "B", "3": "C"}, "ten_da_biet: chỉ uid đã có tên")

            # lan_quet
            so.record_scan([{"id": "10", "ten": "T", "so_thanh_vien": 5, "la_pho": True, "la_truong": False, "cho_duyet": 2, "loi": None},
                             {"id": "20", "ten": "U", "so_thanh_vien": 3, "loi": "x"}], 5000)
            so.record_scan([{"id": "10", "ten": "T2", "so_thanh_vien": 6}], 5000)
            lq = {r[0]: r[1:] for r in so._conn().execute("SELECT group_id, ten, so_thanh_vien, la_pho, la_truong, cho_duyet, loi FROM lan_quet")}
            ok(lq["10"] == ("T2", 6, None, None, None, None) and lq["20"][-1] == "x", "ghi_lan_quet: một dòng (luc, nhóm); cùng luc thì ghi đè; không biết → NULL")

            # xoa_chu_cu
            so.record_message(tin("20", "c1", ts=1700000000000, msg_type="share.file", text="hoa-don.pdf", tep={"ten": "hoa-don.pdf", "duoi": "pdf", "co": 9}))
            so.record_message(tin("20", "c2", ts=1763200000000))
            ok(so.delete_old_text(1750000000000) >= 1, "xoa_chu_cu: trả số tin đã xoá chữ")
            r1 = so._conn().execute("SELECT chu, ten_tep, duoi_tep, ts, loai_tin FROM tin WHERE msg_id='c1'").fetchone()
            ok(r1 == (None, "hoa-don.pdf", "pdf", 1700000000000, "tep"), "xoa_chu_cu: tin cũ hơn mốc → chu NULL; ten_tep / duoi_tep / ts / loai_tin còn")
            ok(so._conn().execute("SELECT chu FROM tin WHERE msg_id='c2'").fetchone()[0] == "chào c2", "tin mới hơn mốc giữ chữ")
            ok(so.delete_old_text(1750000000000) == 0, "xoa_chu_cu lần hai → 0")

            # xoa_nhom
            n = so.delete_group("10")
            con = [so._conn().execute(f"SELECT COUNT(*) FROM {b} WHERE group_id='10'").fetchone()[0] for b in ("tin", "su_kien", "thanh_vien", "lan_quet")]
            ok(n == 2 and con == [0, 0, 0, 0], "xoa_nhom: xoá tin + su_kien + thanh_vien + lan_quet của nhóm, trả số tin")
            ok(so._conn().execute("SELECT COUNT(*) FROM tin WHERE group_id='20'").fetchone()[0] == 2, "xoa_nhom không đụng nhóm khác")
        finally:
            so.close()
        so2 = gs.MonitorLedger(p)   # mở lại tệp có sẵn: không mất dữ liệu, không lỗi lược đồ
        try:
            ok(so2._conn().execute("SELECT COUNT(*) FROM tin").fetchone()[0] == 2, "mở lại sổ có sẵn: dữ liệu còn")
        finally:
            so2.close()


def t_giam_sat_ghi_tin():
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5, g20=2, g30=4))
        g = mt.giam_sat(routes={"30": "tro-ly-hai"})
        ok(g.sets() == (frozenset({"10", "30"}), frozenset({"10"})), "tập hiệu lực: 10, 30 giám sát; 10 chỉ giám sát (30 có route)")
        g.receive_message(tin("10", "dm1", chat_type="dm"))
        g.receive_message(tin("20", "n20"))
        g.receive_message(tin("40", "n40"))
        g.receive_message(tin("10", "n10"))
        g.receive_message(tin("30", "n30", is_self=True))
        g.wait_idle()
        ok(mt.dem("tin", "msg_id='dm1'") == 0, "DM (chat_type dm) qua nhan_tin → 0 dòng, kể cả mã trùng nhóm giám sát")
        ok(mt.dem("tin", "group_id IN ('20','40')") == 0, "nhóm ngoài tập giám sát (ít người / chưa quét) → 0 dòng")
        ok(mt.dem("tin", "group_id='10'") == 1, "nhóm trong tập → 1 dòng")
        ok(mt.dem("tin", "group_id='30' AND la_minh=1") == 1, "tin is_self của nhóm giám sát (có route) → 1 dòng, la_minh 1")
        ok(g.blocks_send("10") is True and g.blocks_send("30") is False and g.blocks_send("20") is False and g.blocks_send(None) is False,
           "chan_gui: True với nhóm chỉ giám sát, False với nhóm có route / ngoài tập / mã lạ")
        h = json.loads((mt.thu / gs.EFFECTIVE_FILE_NAME).read_text(encoding="utf-8"))
        ok(h["giam_sat"] == ["10", "30"] and h["chi_giam_sat"] == ["10"], "hieu-luc.json ghi tập vừa tính")


def t_review_focus_1():
    with MoiTruong() as mt:
        g = mt.giam_sat()
        ok(g.sets() == (frozenset(), frozenset()), "RF1: không có nhom-quet.json → tập rỗng (không giám sát nhóm nào tới lượt quét đầu)")
        g.receive_message(tin("10", "x"))
        g.wait_idle()
        ok(mt.dem("tin") == 0, "RF1: chưa quét lần nào → không ghi tin")
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5, g20=6))
        g = mt.from_environment()
        ok(g is not None and g.sets()[0] == {"10", "20"}, "RF1: GiamSat mới, chưa quét, có nhom-quet.json cũ → tập nạp từ tệp ngay khi dựng")


def t_su_kien_va_lich_quet():
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5, g20=2))
        gio = {"t": 1_000_000.0}
        g = mt.giam_sat(clock=lambda: gio["t"])
        g.receive_event(su_kien("10"))
        g.receive_event(su_kien("10"))
        g.receive_event(su_kien("10", loai="new_pin_topic"))
        g.receive_event(su_kien("20"))
        g.receive_event(su_kien("55", la_minh=True))
        g.receive_event(None)
        g.receive_event({"loai": "join", "group_id": "group:9"})
        g.wait_idle()
        ok(mt.dem("su_kien", "group_id='10'") == 1, "sự kiện nhóm giám sát → 1 dòng (trùng bỏ; loại không cần ghi bỏ)")
        ok(mt.dem("su_kien", "group_id IN ('20','55')") == 0, "nhóm ngoài tập / chưa có trong nhom-quet → không ghi su_kien")
        ok(g.scan_due(gio["t"]) is True and g.pending_scan_groups(gio["t"]) is None, "chưa quét lần nào → đến hạn quét toàn bộ (None)")

        z = Zalo({"10": nhom_zalo("A", 5), "20": nhom_zalo("B", 2)})
        chay(g.scan(z, SELF))
        ok(g.pending_scan_groups(gio["t"]) is None or "55" not in g.pending_scan_groups(gio["t"]), "quét toàn bộ xong → bỏ hẹn nhóm 55 (lượt toàn bộ đã phủ)")
        ok(g.scan_due(gio["t"] + 60) is False, "vừa quét xong, không có hẹn → chưa đến hạn")
        g.receive_event(su_kien("55", la_minh=True))
        g.wait_idle()
        ok(mt.dem("su_kien", "group_id='55'") == 0, "nhóm lạ: không ghi su_kien")
        ok(g.scan_due(gio["t"] + 60) is True and g.pending_scan_groups(gio["t"] + 60) == ["55"],
           "nhan_su_kien với nhóm KHÔNG có trong nhom-quet → hẹn quet(chi=[nhóm])")
        z.nhom["55"] = nhom_zalo("Mới", 7)
        tom = chay(g.scan(z, SELF, only=g.pending_scan_groups(gio["t"] + 60)))
        ok(tom["so_nhom"] == 1 and tom["moi"] == 1 and z.dem("list_groups") == 1, "quét một phần: chỉ đọc nhóm hẹn, không gọi list_groups")
        ok(g.scan_due(gio["t"] + 120) is False and g.sets()[0] == {"10", "55"}, "quét một phần xong → hết hẹn; nhóm mới vào tập")
        nq = gs.read_scanned_groups(str(mt.thu))
        ok(nq["10"]["roi_nhom"] is False and nq["20"]["roi_nhom"] is False, "quét một phần không đánh roi_nhom cho các nhóm khác")
        ok(g.scan_due(gio["t"] + 6 * 3600 + 1) is True and g.pending_scan_groups(gio["t"] + 6 * 3600 + 1) is None,
           "quá chu_ky_quet_gio → đến hạn quét toàn bộ")

        gio["t"] += 7 * 3600
        hl_truoc = (mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes()
        nq_truoc = (mt.thu / gs.SCANNED_FILE_NAME).read_bytes()
        tom = chay(g.scan(Zalo({}, list_loi={"ok": False, "error": "not connected"}), SELF))
        ok(tom["loi"] >= 1 and (mt.thu / gs.SCANNED_FILE_NAME).read_bytes() == nq_truoc and (mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes() == hl_truoc,
           "list_groups lỗi → lượt hỏng, không ghi nhom-quet.json / hieu-luc.json")
        ok(g.scan_due(gio["t"] + 60) is False and g.scan_due(gio["t"] + gs.SCAN_RETRY_AFTER_ERROR_S + 1) is True,
           "lượt hỏng → chờ QUET_LAI_SAU_LOI_S rồi mới đến hạn lại (không quét dồn mỗi vòng)")
        tom = chay(g.scan(Zalo({}), SELF))
        ok(tom["loi"] >= 1 and (mt.thu / gs.SCANNED_FILE_NAME).read_bytes() == nq_truoc and g.sets()[0] == {"10", "55"},
           "list_groups trả RỖNG trong khi đã biết nhóm đang ở → coi là lỗi, không đánh rời nhóm, tập giữ")

        async def ném(req):
            raise RuntimeError("sidecar chết")
        ok(chay(g.scan(ném, SELF))["loi"] >= 1, "goi ném lỗi → quet không ném, đếm loi")


def t_quet_doc_loi_la_luot_hong():
    """Fix round 1: lượt mà lệnh đọc nhóm lỗi KHÔNG được tính là lượt xong (P1 quét một phần, P2 quét toàn bộ)."""
    # P1: sự kiện của nhóm lạ 55 → hẹn quet(chi=['55']); group_info_batch lỗi → không ghi dòng cụt, giữ hẹn, chờ back-off, thử lại
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5))
        gio = {"t": 2_000_000.0}
        g = mt.giam_sat(clock=lambda: gio["t"])
        chay(g.scan(Zalo({"10": nhom_zalo("A", 5)}), SELF))
        g.receive_event(su_kien("55", la_minh=True))
        g.wait_idle()
        ok(g.pending_scan_groups(gio["t"] + 1) == ["55"], "P1: sự kiện nhóm lạ → hẹn 55")
        nq_truoc = (mt.thu / gs.SCANNED_FILE_NAME).read_bytes()
        z = ZaloInfoLoi({"10": nhom_zalo("A", 5), "55": nhom_zalo("Mới", 7)}, ["55"])
        tom = chay(g.scan(z, SELF, only=g.pending_scan_groups(gio["t"] + 1)))
        ok(tom["loi"] >= 1 and (mt.thu / gs.SCANNED_FILE_NAME).read_bytes() == nq_truoc and "55" not in gs.read_scanned_groups(str(mt.thu)),
           "P1: đọc 55 lỗi → lượt hỏng, KHÔNG ghi dòng cụt {id, loi} cho 55")
        ok(g.scan_due(gio["t"] + 60) is False, "P1: lượt hỏng → chờ back-off (không quét dồn mỗi vòng)")
        ok(g.scan_due(gio["t"] + gs.SCAN_RETRY_AFTER_ERROR_S + 1) is True and g.pending_scan_groups(gio["t"] + gs.SCAN_RETRY_AFTER_ERROR_S + 1) == ["55"],
           "P1: hết back-off → 55 vẫn còn hẹn (không bị bỏ)")
        g.receive_event(su_kien("55", la_minh=True, ts=1763200000999))
        g.wait_idle()
        ok(mt.dem("su_kien", "group_id='55'") == 0 and g.pending_scan_groups(gio["t"] + gs.SCAN_RETRY_AFTER_ERROR_S + 1) == ["55"],
           "P1: sự kiện thứ hai của 55 → vẫn không ghi, vẫn một hẹn (không trùng)")
        for vong in range(3):   # lỗi mãi: mỗi vòng back-off thử lại một lần, không bỏ, không phình
            gio["t"] += gs.SCAN_RETRY_AFTER_ERROR_S + 1
            chay(g.scan(z, SELF, only=g.pending_scan_groups(gio["t"])))
        ok(g.pending_scan_groups(gio["t"] + 1) == ["55"] and g.scan_due(gio["t"] + 60) is False,
           "P1: 55 lỗi mãi → vẫn một hẹn, mỗi lần chờ back-off")
        gio["t"] += gs.SCAN_RETRY_AFTER_ERROR_S + 1
        z.loi_ids.clear()
        tom = chay(g.scan(z, SELF, only=g.pending_scan_groups(gio["t"])))
        ok(tom["so_nhom"] == 1 and gs.read_scanned_groups(str(mt.thu))["55"]["so_thanh_vien"] == 7 and g.pending_scan_groups(gio["t"] + 1) == []
           and g.scan_due(gio["t"] + 60) is False, "P1: đọc được → ghi 55, hết hẹn, không back-off thừa")

    # P1b: quét một phần lẫn lộn — 56 đọc được thì ghi, 55 lỗi thì giữ hẹn + back-off
    with MoiTruong(lo_quet=1) as mt:
        mt.nhom_quet(nhom(g10=5))
        gio = {"t": 3_000_000.0}
        g = mt.giam_sat(clock=lambda: gio["t"])
        chay(g.scan(Zalo({"10": nhom_zalo("A", 5)}), SELF))
        g.receive_event(su_kien("55"))
        g.receive_event(su_kien("56"))
        g.wait_idle()
        chay(g.scan(ZaloInfoLoi({"55": nhom_zalo("X", 5), "56": nhom_zalo("Y", 5)}, ["55"]), SELF, only=g.pending_scan_groups(gio["t"] + 1)))
        nq = gs.read_scanned_groups(str(mt.thu))
        ok("56" in nq and "55" not in nq and g.pending_scan_groups(gio["t"] + gs.SCAN_RETRY_AFTER_ERROR_S + 1) == ["55"] and g.scan_due(gio["t"] + 60) is False,
           "P1b: một phần lỗi → nhóm đọc được ghi, nhóm lỗi giữ hẹn, chờ back-off")

    # quét một phần với chi do người gọi đưa (không có trong hàng hẹn) mà đọc lỗi → nhóm đó vào hàng hẹn, thử lại sau back-off
    with MoiTruong(lo_quet=1) as mt:
        mt.nhom_quet(nhom(g10=5))
        gio = {"t": 3_500_000.0}
        g = mt.giam_sat(clock=lambda: gio["t"])
        chay(g.scan(Zalo({"10": nhom_zalo("A", 5)}), SELF))
        chay(g.scan(ZaloInfoLoi({"57": nhom_zalo("Z", 5)}, ["57"]), SELF, only=["57"]))
        ok(g.pending_scan_groups(gio["t"] + 1) == ["57"] and g.scan_due(gio["t"] + 60) is False
           and g.scan_due(gio["t"] + gs.SCAN_RETRY_AFTER_ERROR_S + 1) is True, "chi do người gọi đưa, đọc lỗi → vào hàng hẹn, chờ back-off")
        gio["t"] += gs.SCAN_RETRY_AFTER_ERROR_S + 1
        chay(g.scan(ZaloInfoLoi({"57": nhom_zalo("Z", 5), "58": nhom_zalo("W", 5)}, ["59"]), SELF, only=["58", "59"]))
        ok(g.pending_scan_groups(gio["t"] + 1) == ["57", "59"] and "58" in gs.read_scanned_groups(str(mt.thu)),
           "chi do người gọi đưa, một phần lỗi → nhóm đọc được ghi, nhóm lỗi (59) vào hàng hẹn, hẹn cũ (57) còn")

    # P2: quét toàn bộ — list_groups tốt rồi MỌI lô group_info_batch lỗi → lượt hỏng (không đặt _quet_luc), thử lại sau back-off
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5))
        gio = {"t": 4_000_000.0}
        g = mt.giam_sat(clock=lambda: gio["t"])
        chay(g.scan(Zalo({"10": nhom_zalo("A", 5)}), SELF))
        gio["t"] += 7 * 3600
        nq_truoc = (mt.thu / gs.SCANNED_FILE_NAME).read_bytes()
        tom = chay(g.scan(ZaloInfoLoi({"10": nhom_zalo("A", 5), "70": nhom_zalo("Kho", 4)}, ["10", "70"]), SELF))
        ok(tom["loi"] >= 1 and (mt.thu / gs.SCANNED_FILE_NAME).read_bytes() == nq_truoc, "P2: mọi lô lỗi → lượt hỏng, không ghi nhom-quet.json (không dòng cụt 70)")
        ok(g.scan_due(gio["t"] + 60) is False, "P2: chờ back-off")
        ok(g.scan_due(gio["t"] + gs.SCAN_RETRY_AFTER_ERROR_S + 1) is True and g.pending_scan_groups(gio["t"] + gs.SCAN_RETRY_AFTER_ERROR_S + 1) is None,
           "P2: hết back-off → quét TOÀN BỘ lại (không phải đợi 6 giờ)")

    # P2b: quét toàn bộ, một lô lỗi → lượt được ghi; nhóm mới đọc lỗi (loi, chưa có số thành viên) vào hẹn, thử lại sau back-off
    with MoiTruong(lo_quet=1) as mt:
        mt.nhom_quet(nhom(g10=5))
        gio = {"t": 5_000_000.0}
        g = mt.giam_sat(clock=lambda: gio["t"])
        chay(g.scan(ZaloInfoLoi({"10": nhom_zalo("A", 5), "70": nhom_zalo("Kho", 4)}, ["70"]), SELF))
        nq = gs.read_scanned_groups(str(mt.thu))
        ok(nq["10"]["lan_cuoi"] == int(gio["t"] * 1000) and nq["70"].get("loi"), "P2b: lượt toàn bộ một phần lỗi → vẫn ghi (10 mới, 70 dòng có loi)")
        ok(g.scan_due(gio["t"] + 60) is False and g.pending_scan_groups(gio["t"] + gs.SCAN_RETRY_AFTER_ERROR_S + 1) == ["70"],
           "P2b: nhóm mới đọc lỗi → hẹn quét lại riêng nhóm đó sau back-off")
        gio["t"] += gs.SCAN_RETRY_AFTER_ERROR_S + 1
        chay(g.scan(Zalo({"10": nhom_zalo("A", 5), "70": nhom_zalo("Kho", 4)}), SELF, only=g.pending_scan_groups(gio["t"])))
        ok(gs.read_scanned_groups(str(mt.thu))["70"]["so_thanh_vien"] == 4 and g.sets()[0] == {"10", "70"} and g.pending_scan_groups(gio["t"] + 1) == [],
           "P2b: lần thử lại đọc được → 70 vào tập, hết hẹn")

    # dòng cụt (loi, chưa có số thành viên) còn trong nhom-quet.json, vd sau restart: sự kiện của nhóm đó → hẹn quét, không ghi
    with MoiTruong() as mt:
        mt.nhom_quet({"70": {"id": "70", "loi": "group_info_batch: x", "roi_nhom": False, "lan_dau": 1, "lan_cuoi": 1, "ten_cu": []}})
        g = mt.giam_sat()
        g.receive_event(su_kien("70"))
        g.wait_idle()
        ok(mt.dem("su_kien") == 0 and "70" in (g.pending_scan_groups(0.0) or []) + sorted(g._scan_pending), "dòng cụt có loi + chưa có số thành viên → sự kiện hẹn quét")

    # trần hàng hẹn
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5))
        bat = BatLog()
        gs.logger.addHandler(bat)
        cu = gs.SCAN_QUEUE_MAX
        gs.SCAN_QUEUE_MAX = 3
        try:
            g = mt.giam_sat()
            for i in range(6):
                g.receive_event(su_kien(str(60 + i)))
            g.wait_idle()
            ok(len(g._scan_pending) == 3 and len(bat.warnings_seen()) == 1, "hàng hẹn quét có trần (TOI_DA_CHO_QUET) + một WARNING")
        finally:
            gs.SCAN_QUEUE_MAX = cu
            gs.logger.removeHandler(bat)


def t_quet():
    with MoiTruong(lo_quet=1) as mt:
        g = mt.giam_sat()
        z = Zalo({"10": nhom_zalo("Đội Mua", 5, nguoi_lap="1", quan_tri=[SELF], thanh_vien=["1", "2", "3", "4", SELF]),
                  "70": nhom_zalo("Kho", 4, nguoi_lap="5", quan_tri=["6", SELF], thanh_vien=["5", "6", "7", SELF]),
                  "80": nhom_zalo("Ngoài", 3, nguoi_lap="5", quan_tri=[], thanh_vien=["5", "8", SELF])},
                 cho_duyet={"10": {"ok": False, "error": "không phải phó nhóm", "code": 166},
                            "70": [{"uid": "31", "ten": "X"}, {"uid": "32", "ten": "Y"}]})
        tom = chay(g.scan(z, SELF))
        nq = gs.read_scanned_groups(str(mt.thu))
        ok(tom == {"so_nhom": 3, "moi": 3, "roi": 0, "loi": 1}, f"quet: tóm tắt so_nhom / moi / roi / loi ({tom})")
        ok(nq["70"]["la_pho"] is True and nq["70"]["cho_duyet"] == 2 and nq["70"]["loi"] is None, "nhom-quet: 70 la_pho True, cho_duyet 2")
        ok("166" in (nq["10"]["loi"] or "") and nq["10"]["la_pho"] is True and nq["10"].get("cho_duyet") is None,
           "nhom-quet: pending_members lỗi 166 → loi của 10 chứa '166'; lượt quét không dừng (Review Focus 5)")
        ok(nq["80"]["la_pho"] is False and z.dem("pending_members", thread_id="80") == 0, "nhóm tài khoản không là phó / trưởng → không gọi pending_members")
        ok(all(nq[i]["lan_dau"] == nq[i]["lan_cuoi"] and nq[i]["lan_cuoi"] > 10**12 for i in nq), "lan_dau / lan_cuoi tính bằng ms, một luc cho cả lượt")
        ok(len({nq[i]["lan_cuoi"] for i in nq}) == 1, "cả lượt dùng chung một luc")
        ok(z.dem("group_info_batch") == 3 and all(len(r["ids"]) == 1 for r in z.lenh if r["op"] == "group_info_batch"), "group_info_batch theo lô lo_quet (1)")
        tv = {(r["group_id"], r["uid"]): r for r in mt.hang("SELECT * FROM thanh_vien")}
        ok(len([k for k in tv if k[0] == "10"]) == 5 and tv[("10", "1")]["vai_tro"] == "truong" and tv[("10", SELF)]["vai_tro"] == "pho"
           and tv[("10", "2")]["vai_tro"] == "thanh_vien", "thanh_vien: ghi đủ người, vai trò trưởng / phó / thành viên")
        ok(tv[("70", "7")]["ten"] == "Người 7", "thanh_vien: tên lấy từ group_members")
        ok(mt.dem("lan_quet") == 3, "lan_quet: một dòng mỗi nhóm của lượt")
        h = json.loads((mt.thu / gs.EFFECTIVE_FILE_NAME).read_text(encoding="utf-8"))
        ok(h["giam_sat"] == ["10", "70", "80"] and h["chi_giam_sat"] == ["10", "70", "80"], "hieu-luc.json sau lượt quét")

        # lượt hai: thiếu 10 → roi_nhom; tên đã biết không đọc lại
        del z.nhom["10"]
        so_members_truoc = z.dem("group_members")
        z.nhom["70"]["thanh_vien"].append("33")
        z.nhom["70"]["so_thanh_vien"] = 5
        tom2 = chay(g.scan(z, SELF))
        nq2 = gs.read_scanned_groups(str(mt.thu))
        ok(nq2["10"]["roi_nhom"] is True and nq2["70"]["roi_nhom"] is False and tom2["roi"] == 1, "quet lần hai thiếu 10 → nhom-quet['10'].roi_nhom True")
        ok(nq2["10"]["lan_dau"] == nq["10"]["lan_dau"], "nhóm đã rời giữ lịch sử (lan_dau)")
        hoi_ten = [r["ids"] for r in z.lenh if r["op"] == "group_members"]
        ok(z.dem("group_members") == so_members_truoc + 1 and hoi_ten[-1] == ["33"],
           "chỉ hỏi tên uid chưa biết")
        ok(g.sets()[0] == {"70", "80"}, "tập hiệu lực bỏ nhóm đã rời")

    # nhóm lớn: thành viên > 50 → group_members theo lô ≤ 50; memVerList thiếu → không đánh ai ra
    with MoiTruong() as mt:
        g = mt.giam_sat()
        uids = [str(1000 + i) for i in range(120)]
        z = Zalo({"10": nhom_zalo("Lớn", 120, thanh_vien=uids)})
        chay(g.scan(z, SELF))
        lo = [len(r["ids"]) for r in z.lenh if r["op"] == "group_members"]
        ok(lo == [50, 50, 20], f"group_members theo lô ≤ 50 ({lo})")
        z.nhom["10"]["thanh_vien"] = uids[:10]   # zca trả thiếu (hasMoreMember)
        chay(g.scan(z, SELF))
        ok(mt.dem("thanh_vien", "ra_luc IS NOT NULL") == 0, "danh sách thành viên thiếu so với so_thanh_vien → không đánh dấu ai ra")
        z.nhom["10"]["thanh_vien"] = []
        z.nhom["10"]["ten"] = ""
        z.nhom["10"]["so_thanh_vien"] = 0
        chay(g.scan(z, SELF))
        nq = gs.read_scanned_groups(str(mt.thu))
        ok(nq["10"]["ten"] == "Lớn" and nq["10"]["so_thanh_vien"] == 120 and g.sets()[0] == {"10"},
           "sidecar trả tên rỗng / số 0 (không biết) → giữ giá trị đã lưu, nhóm không rơi khỏi tập")


def t_list_groups_thieu():
    """Soát cuối Important 3: list_groups trả THIẾU (không rỗng) → nhóm vắng thành roi_nhom, thôi ghi; nhưng cả ba lớp chặn gửi (GiamSat.chan_gui,
    hieu-luc.json của sidecar, chan_gui_tu_tep của tiến trình gửi một lần) KHÔNG được mở cho nhóm đó. Vắng ĐỘT NGỘT (≥ 2 nhóm và hơn nửa số
    nhóm đã biết) → lượt đó chưa đánh roi_nhom, WARNING, quét toàn bộ lại sau back-off; lượt toàn bộ kế tiếp vẫn vắng đúng các nhóm đó → nhận."""
    with MoiTruong() as mt:
        g = mt.giam_sat()
        z = Zalo({"10": nhom_zalo("A", 5), "20": nhom_zalo("B", 5)})
        chay(g.scan(z, SELF))
        ok(g.blocks_send("10") is True and gs.is_monitor_only_from_files("10", {}) is True, "list thiếu: trước đó 10 là nhóm chỉ giám sát (chặn)")
        del z.nhom["10"]
        chay(g.scan(z, SELF))
        nq = gs.read_scanned_groups(str(mt.thu))
        h = json.loads((mt.thu / gs.EFFECTIVE_FILE_NAME).read_text(encoding="utf-8"))
        ok(nq["10"]["roi_nhom"] is True and g.sets()[0] == {"20"}, "list thiếu 10 (1/2 nhóm) → 10 roi_nhom, tập GHI bỏ 10")
        ok(g.blocks_send("10") is True, "… GiamSat.chan_gui('10') vẫn True — cổng chặn không mở")
        ok("10" in h["chi_giam_sat"], f"… hieu-luc.json vẫn chặn 10 cho sidecar ({h['chi_giam_sat']})")
        ok(gs.is_monitor_only_from_files("10", {}) is True, "… chan_gui_tu_tep('10') vẫn True (hermes send một lần)")
        g.receive_message(tin("10", "sau-roi"))
        g.wait_idle()
        ok(mt.dem("tin", "group_id='10'") == 0, "… nhóm đã rời không ghi tin")

    bat = BatLog()
    gs.logger.addHandler(bat)
    try:
        with MoiTruong() as mt:
            g = mt.giam_sat()
            ma = [str(10 * i) for i in range(1, 7)]
            z = Zalo({m: nhom_zalo(f"N{m}", 5) for m in ma})
            chay(g.scan(z, SELF))
            vang = ["30", "40", "50", "60"]
            for m in vang:
                del z.nhom[m]
            t = time.time()
            chay(g.scan(z, SELF))
            nq = gs.read_scanned_groups(str(mt.thu))
            ok(all(nq[m]["roi_nhom"] is False for m in vang), "vắng đột ngột 4/6 nhóm → lượt này CHƯA đánh roi_nhom")
            ok(g.sets()[0] == set(ma), "… vẫn giám sát đủ 6 nhóm")
            ok(any(m.startswith(TIEN_TO_LOG) and "vắng" in m for m in bat.warnings_seen()), "… một WARNING 'Zalo-user: giám sát: … vắng …'")
            sau = t + gs.SCAN_RETRY_AFTER_ERROR_S + 5
            ok(g.scan_due(t + 1) is False and g.scan_due(sau) is True and g.pending_scan_groups(sau) is None,
               "… chờ back-off rồi quét TOÀN BỘ lại để xác nhận")
            chay(g.scan(z, SELF))
            nq = gs.read_scanned_groups(str(mt.thu))
            ok(all(nq[m]["roi_nhom"] is True for m in vang) and g.sets()[0] == {"10", "20"},
               "lượt toàn bộ thứ hai vẫn vắng đúng các nhóm đó → nhận là đã rời")
            ok(all(g.blocks_send(m) for m in vang), "nhóm đã rời vẫn bị chặn gửi")

        with MoiTruong() as mt:   # vắng đột ngột rồi quay lại → không đánh dấu ai; lần vắng sau là lần "đầu" mới (không xác nhận bằng lần cũ)
            g = mt.giam_sat()
            complete = {m: nhom_zalo(f"N{m}", 5) for m in ("10", "20", "30", "40")}
            z = Zalo(copy.deepcopy(complete))
            chay(g.scan(z, SELF))
            z.nhom = {"10": complete["10"]}
            chay(g.scan(z, SELF))
            z.nhom = copy.deepcopy(complete)
            chay(g.scan(z, SELF))
            z.nhom = {"10": complete["10"]}
            chay(g.scan(z, SELF))
            nq = gs.read_scanned_groups(str(mt.thu))
            ok(all(nq[m]["roi_nhom"] is False for m in ("20", "30", "40")),
               "vắng → quay lại → vắng: lần vắng sau là lần đầu mới, chưa đánh roi_nhom")
    finally:
        gs.logger.removeHandler(bat)


def t_mot_luong_ghi():
    nhat_ky = []

    class SoGhiLuong(gs.MonitorLedger):
        pass

    for ten in ("record_message", "record_event", "update_members", "record_scan", "delete_group", "delete_old_text", "known_names", "groups_with_data",
                "truncate_wal_if_pending"):
        def boc(self, *a, _ten=ten, **kw):
            nhat_ky.append((_ten, threading.get_ident()))
            return getattr(gs.MonitorLedger, _ten)(self, *a, **kw)
        setattr(SoGhiLuong, ten, boc)

    ghi_nq, ghi_hl = gs.write_scanned_groups, gs.write_effective

    def boc_nq(*a, **kw):
        nhat_ky.append(("write_scanned_groups", threading.get_ident()))
        return ghi_nq(*a, **kw)

    def boc_hl(*a, **kw):
        nhat_ky.append(("write_effective", threading.get_ident()))
        return ghi_hl(*a, **kw)

    try:
        with MoiTruong() as mt:
            mt.nhom_quet(nhom(g10=5, g20=5))
            gs.write_scanned_groups, gs.write_effective = boc_nq, boc_hl
            g = mt.giam_sat(ledger_factory=SoGhiLuong)
            g.receive_message(tin("10", "a"))
            g.receive_event(su_kien("10"))
            chay(g.scan(Zalo({"10": nhom_zalo("A", 5), "20": nhom_zalo("B", 5)}), SELF))
            mt.ghi_cau_hinh(loai_tru={"20": "thử"})
            g.tick(time.time())
            g.wait_idle()
        ten_goi = {t for t, _ in nhat_ky}
        luong = {i for _, i in nhat_ky}
        ok({"record_message", "record_event", "update_members", "record_scan", "delete_group", "delete_old_text", "write_scanned_groups", "write_effective"} <= ten_goi,
           f"đã đi qua mọi lệnh ghi ({sorted(ten_goi)})")
        ok(len(luong) == 1 and threading.get_ident() not in luong, "mọi lệnh ghi sổ + ghi tệp chạy trên ĐÚNG MỘT luồng (không phải luồng gọi)")
    finally:
        gs.write_scanned_groups, gs.write_effective = ghi_nq, ghi_hl


def t_review_focus_2():
    bat = BatLog()
    gs.logger.addHandler(bat)
    try:
        with MoiTruong() as mt:
            mt.nhom_quet(nhom(g10=5, g20=5))
            g = mt.giam_sat()
            g.receive_message(tin("10", "truoc"))
            g.receive_event(su_kien("10"))
            g.wait_idle()
            g._pool.submit(lambda: g._open_ledger().update_members("10", [{"uid": "1", "ten": "A"}], 5)).result()
            ok(mt.dem("tin", "group_id='10'") == 1 and mt.dem("su_kien", "group_id='10'") == 1, "RF2: có dữ liệu của 10 trước khi loại trừ")
            cho = threading.Event()
            g._pool.submit(cho.wait, 10)         # giữ luồng ghi: tin dưới đây nằm trên hàng đợi TRƯỚC khi sửa tệp
            g.receive_message(tin("10", "tren-hang-doi"))
            mt.ghi_cau_hinh(loai_tru={"10": "gia đình"})
            cho.set()
            g.receive_message(tin("10", "ngay-sau"))
            g.tick(time.time())
            g.wait_idle()
            ok(all(mt.dem(b, "group_id='10'") == 0 for b in ("tin", "su_kien", "thanh_vien", "lan_quet")),
               "RF2: thêm 10 vào loai_tru → sau tick không còn dòng nào của 10 (tin, su_kien, thanh_vien), kể cả tin đang trên hàng đợi")
            ok(any("đã loại trừ" in m and "10" in m for _, m in bat.records), "RF2: một dòng nhật ký 'đã loại trừ, đã xoá n tin'")
            g.receive_message(tin("10", "sau-nua"))
            g.receive_message(tin("20", "nhom-khac"))
            g.wait_idle()
            ok(mt.dem("tin", "group_id='10'") == 0 and mt.dem("tin", "group_id='20'") == 1, "RF2: sau đó tin của 10 vẫn bỏ; nhóm khác vẫn ghi")
            ok(g.blocks_send("10") is False, "nhóm loại trừ không còn là 'chỉ giám sát'")

        # sửa tệp rồi restart: lượt tick đầu của tiến trình mới vẫn xoá
        with MoiTruong() as mt:
            mt.nhom_quet(nhom(g10=5))
            g = mt.giam_sat()
            g.receive_message(tin("10", "a"))
            g.wait_idle()
            g.close()
            mt.ghi_cau_hinh(loai_tru={"10": "x"})
            g2 = mt.giam_sat()
            g2.tick(time.time())
            g2.wait_idle()
            ok(mt.dem("tin", "group_id='10'") == 0, "RF2: sửa loai_tru rồi restart → tick đầu của tiến trình mới vẫn xoá")
    finally:
        gs.logger.removeHandler(bat)


def t_loai_tru_moi_nhip():
    """Soát cuối Important 4 — "loại trừ là xoá" không được có lỗ: (a) bỏ nhóm khỏi loai_tru rồi thêm lại trong cùng một nhịp 60 giây → dòng
    ghi được ở giữa vẫn bị xoá; (b) nhóm đã ghi rồi chuyển route sang profile trong loai_tru_profile → dòng cũ bị xoá (tiêu chí thất bại 1, §2).
    Rẻ: không còn dòng nào thì tick không gọi lệnh xoá; tick không tạo sổ rỗng khi chưa có sổ."""
    dem_xoa = []

    class SoDem(gs.MonitorLedger):
        def xoa_nhom(self, group_id):
            dem_xoa.append(group_id)
            return super().delete_group(group_id)

    with MoiTruong() as mt:   # (a)
        mt.nhom_quet(nhom(g10=5, g20=5))
        g = mt.giam_sat(ledger_factory=SoDem)
        g.receive_message(tin("10", "a"))
        g.wait_idle()
        mt.ghi_cau_hinh(loai_tru={"10": "x"})
        g.tick(time.time())
        g.wait_idle()
        ok(mt.dem("tin", "group_id='10'") == 0, "(a) thêm 10 vào loai_tru → tick xoá")
        mt.ghi_cau_hinh(loai_tru={})
        g.receive_message(tin("10", "giua"))
        g.wait_idle()
        ok(mt.dem("tin", "group_id='10'") == 1, "(a) bỏ 10 khỏi loai_tru → tin của 10 được ghi lại")
        mt.ghi_cau_hinh(loai_tru={"10": "x"})   # thêm lại TRƯỚC nhịp kế tiếp (không có tick nào thấy loai_tru rỗng)
        g.tick(time.time())
        g.wait_idle()
        ok(mt.dem("tin", "group_id='10'") == 0, "(a) thêm lại 10 trong cùng một nhịp → tick kế tiếp vẫn xoá dòng ghi ở giữa")
        so_lan = len(dem_xoa)
        for k in range(3):
            g.tick(time.time() + k)
        g.wait_idle()
        ok(len(dem_xoa) == so_lan, f"không còn dòng nào của nhóm loại trừ → tick không gọi lệnh xoá ({len(dem_xoa) - so_lan} lần thừa)")

    with MoiTruong(loai_tru_profile=["tro-ly-nha"]) as mt:   # (b)
        mt.nhom_quet(nhom(g10=5, g20=5))
        g = mt.giam_sat()
        g.receive_message(tin("10", "gia-dinh"))
        g.receive_message(tin("20", "xuong"))
        g.receive_event(su_kien("10"))
        g.wait_idle()
        g._pool.submit(lambda: g._open_ledger().update_members("10", [{"uid": "1", "ten": "A"}], 5)).result()
        g._pool.submit(lambda: g._open_ledger().record_scan([{"id": "10", "so_thanh_vien": 5}], 5)).result()
        ok(mt.dem("tin", "group_id='10'") == 1 and mt.dem("su_kien", "group_id='10'") == 1, "(b) có dữ liệu của 10 khi 10 chưa có route")
        g.close()
        g2 = mt.giam_sat(routes={"10": "tro-ly-nha"})   # restart: 10 nay route sang profile ngoài phạm vi
        g2.tick(time.time())
        g2.wait_idle()
        ok(all(mt.dem(b, "group_id='10'") == 0 for b in ("tin", "su_kien", "thanh_vien", "lan_quet")),
           "(b) nhóm chuyển route sang profile trong loai_tru_profile → tick xoá mọi dòng cũ của nhóm")
        ok(mt.dem("tin", "group_id='20'") == 1, "(b) nhóm khác không bị đụng")

    with MoiTruong(loai_tru={"10": "x"}) as mt:   # chưa có sổ: tick không tạo sổ rỗng chỉ để dọn
        mt.nhom_quet(nhom(g10=5))
        g = mt.giam_sat()
        g.tick(time.time())
        g.wait_idle()
        ok(not mt.db().exists(), "chưa có sổ → tick (dọn loại trừ, xoá chữ cũ) không tạo sổ rỗng")


BI_MAT = "MATKHAU_XYZ_123"


def co_chu(p, chu=BI_MAT):
    try:
        with open(p, "rb") as f:
            return chu.encode() in f.read()
    except FileNotFoundError:
        return False


def t_cat_wal_ban():
    """Soát cuối Minor (riêng tư): ``wal_checkpoint(TRUNCATE)`` trả cờ busy khi một kết nối đọc đang giữ giao dịch → chữ đã xoá còn nằm
    trong tệp -wal. Phải đọc cờ, giữ cờ "chờ cắt" và thử lại ở nhịp sau; một WARNING; không chặn luồng ghi 5 giây busy_timeout."""
    bat = BatLog()
    gs.logger.addHandler(bat)
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            p = os.path.join(d, "so.db")
            so = gs.MonitorLedger(p)
            doc = None
            try:
                so.record_message(tin("30", "w1", text=BI_MAT))
                doc = sqlite3.connect(p)
                doc.execute("BEGIN")
                doc.execute("SELECT COUNT(*) FROM tin").fetchone()   # giữ một ảnh chụp đọc
                t0 = time.monotonic()
                so.delete_group("30")
                tre = time.monotonic() - t0
                ok(getattr(so, "wal_truncate_pending", None) is True, "kết nối đọc giữ giao dịch → chưa cắt được WAL → cờ chờ cắt")
                ok(co_chu(p + "-wal"), "… (chữ đã xoá còn trong -wal — đúng lý do phải thử lại)")
                ok(tre < 2.0, f"lần cắt bận không chặn luồng ghi tới busy_timeout 5 giây ({tre:.2f} giây)")
                w = [m for m in bat.warnings_seen() if "WAL" in m]
                ok(len(w) == 1 and w[0].startswith(TIEN_TO_LOG), f"một WARNING 'Zalo-user: giám sát: … WAL …' ({w})")
                r = getattr(so, "truncate_wal_if_pending", lambda: None)()
                ok(r is False and so.wal_truncate_pending is True and len([m for m in bat.warnings_seen() if "WAL" in m]) == 1,
                   "còn bận → vẫn chờ, không WARNING lần hai")
                doc.rollback()
                doc.close()
                doc = None
                ok(so.truncate_wal_if_pending() is True and so.wal_truncate_pending is False, "kết nối đọc xong → lần thử sau cắt được, bỏ cờ")
                ok(not co_chu(p + "-wal") and not co_chu(p), "chữ đã xoá không còn trong -wal lẫn tệp sổ")
                ok(so.truncate_wal_if_pending() is None, "không chờ cắt → cat_wal_neu_con không làm gì")
                ok(so._conn().execute("PRAGMA busy_timeout").fetchone()[0] == 5000, "busy_timeout trả về 5000 sau lần cắt")
            finally:
                if doc is not None:
                    doc.close()
                so.close()

        with MoiTruong() as mt:   # GiamSat: tick thử cắt lại ở nhịp sau
            mt.nhom_quet(nhom(g10=5))
            g = mt.giam_sat()
            g.receive_message(tin("10", "b1", text=BI_MAT))
            g.wait_idle()
            doc = sqlite3.connect(str(mt.db()))
            try:
                doc.execute("BEGIN")
                doc.execute("SELECT COUNT(*) FROM tin").fetchone()
                mt.ghi_cau_hinh(loai_tru={"10": "x"})
                g.tick(time.time())
                g.wait_idle()
                ok(mt.dem("tin", "group_id='10'") == 0 and co_chu(str(mt.db()) + "-wal"), "GiamSat: xoá xong nhưng -wal còn chữ (đang có người đọc)")
            finally:
                doc.rollback()
                doc.close()
            g.tick(time.time())
            g.wait_idle()
            ok(not co_chu(str(mt.db()) + "-wal") and not co_chu(str(mt.db())), "GiamSat: nhịp sau cắt được WAL — chữ đã xoá biến khỏi đĩa")
    finally:
        gs.logger.removeHandler(bat)


def t_thieu_cau_hinh_khong_xoa():
    """b: refresh() None (giam-sat.json bị xoá) → không ghi gì nữa nhưng KHÔNG xoá dữ liệu đã có."""
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5))
        g = mt.giam_sat()
        g.receive_message(tin("10", "a", ts=1000))
        g.wait_idle()
        mt.tep.unlink()
        g.receive_message(tin("10", "b"))
        g.receive_event(su_kien("10"))
        g.tick(time.time())
        g.wait_idle()
        ok(mt.dem("tin") == 1 and mt.dem("su_kien") == 0, "thiếu cấu hình: tin mới bỏ, dữ liệu cũ còn nguyên (tick không xoá)")
        ok(g.sets() == (frozenset(), frozenset()) and g.blocks_send("10") is False and g.scan_due(time.time()) is False,
           "thiếu cấu hình: không giám sát, không chặn gửi, không quét")
        mt.ghi_cau_hinh(giu_ngay=1)
        g.receive_message(tin("10", "c"))
        g.wait_idle()
        ok(mt.dem("tin") == 2 and mt.dem("tin", "msg_id='a'") == 1, "cấu hình trở lại → ghi tiếp, không cần restart")


def t_nhom_quet_hong():
    """c: nhom-quet.json hỏng → không ghi đè hieu-luc.json / nhom-quet.json từ kết quả đọc hỏng."""
    bat = BatLog()
    gs.logger.addHandler(bat)
    try:
        with MoiTruong() as mt:
            mt.thu.mkdir(parents=True)
            gs.write_effective(str(mt.thu), ["10", "20"], ["10", "20"], 5)
            hl_truoc = (mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes()
            (mt.thu / gs.SCANNED_FILE_NAME).write_bytes(b"{ hong")
            g = mt.giam_sat(routes={"20": "tro-ly-hai"})
            ok((mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes() == hl_truoc, "nhom-quet hỏng: khởi động KHÔNG ghi lại hieu-luc.json (sidecar giữ chặn)")
            ok(g.sets()[0] == frozenset(), "nhom-quet hỏng: chưa giám sát nhóm nào")
            ok(g.blocks_send("10") is True and g.blocks_send("20") is False, "nhom-quet hỏng: chan_gui dùng chi_giam_sat của hieu-luc.json cũ, trừ nhóm có route")
            g.receive_message(tin("10", "x"))
            g.tick(time.time())
            g.wait_idle()
            ok(mt.dem("tin") == 0 and (mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes() == hl_truoc, "tin / tick khi nhom-quet hỏng: không ghi")
            ok(g.scan_due(time.time()) is True and g.pending_scan_groups(time.time()) is None, "nhom-quet hỏng: cần quét toàn bộ")
            z = Zalo({"10": nhom_zalo("A", 5), "30": nhom_zalo("C", 4)})
            chay(g.scan(z, SELF, only=["30"]))
            ok(z.dem("list_groups") == 1, "nhom-quet hỏng: lượt quét một phần được nâng thành quét toàn bộ (không gộp một phần với {})")
            hong = sorted(p.name for p in mt.thu.iterdir() if p.name.startswith(gs.SCANNED_FILE_NAME + ".hong-"))
            ok(len(hong) == 1 and (mt.thu / hong[0]).read_bytes() == b"{ hong", "quét toàn bộ thành công: bản hỏng đổi tên sang nhom-quet.json.hong-<ms>, giữ nguyên nội dung")
            nq = gs.read_scanned_groups(str(mt.thu))
            ok(set(nq) == {"10", "30"} and g.sets()[0] == {"10", "30"}, "dựng lại nhom-quet.json từ lượt quét toàn bộ; giám sát lại")
            ok(any("hỏng" in m for lv, m in bat.records if lv >= logging.WARNING), "nhom-quet hỏng → WARNING")

        # quét toàn bộ mà list_groups lỗi → tệp hỏng không bị đụng
        with MoiTruong() as mt:
            mt.thu.mkdir(parents=True)
            (mt.thu / gs.SCANNED_FILE_NAME).write_bytes(b"[1,2")
            g = mt.giam_sat()
            chay(g.scan(Zalo({}, list_loi={"ok": False, "error": "x"}), SELF))
            chay(g.scan(Zalo({}), SELF))
            ok((mt.thu / gs.SCANNED_FILE_NAME).read_bytes() == b"[1,2" and not any(".hong-" in p.name for p in mt.thu.iterdir()),
               "nhom-quet hỏng + list_groups lỗi / rỗng → không đổi tên, không ghi đè")

        # nhom-quet hỏng + list_groups tốt nhưng group_info_batch lỗi (toàn bộ / một lô) → không dựng lại, không gỡ chặn
        for ten_ca, loi_ids in (("mọi lô group_info_batch lỗi", ["10", "20"]), ("một lô group_info_batch lỗi", ["20"])):
            with MoiTruong(lo_quet=1) as mt:
                mt.thu.mkdir(parents=True)
                gs.write_effective(str(mt.thu), ["10", "20"], ["10", "20"], 5)
                hl_truoc = (mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes()
                (mt.thu / gs.SCANNED_FILE_NAME).write_bytes(b"{ hong")
                g = mt.giam_sat()
                tom = chay(g.scan(ZaloInfoLoi({"10": nhom_zalo("A", 5), "20": nhom_zalo("B", 5)}, loi_ids), SELF))
                ok(tom["loi"] >= 1 and (mt.thu / gs.SCANNED_FILE_NAME).read_bytes() == b"{ hong" and (mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes() == hl_truoc
                   and not any(".hong-" in p.name for p in mt.thu.iterdir()) and g.blocks_send("10") is True and g.blocks_send("20") is True,
                   f"nhom-quet hỏng + {ten_ca} → không dựng lại, nhom-quet / hieu-luc giữ nguyên byte, vẫn chặn")
                ok(g.scan_due(time.time()) is False, f"nhom-quet hỏng + {ten_ca} → lượt hỏng, chờ trước khi quét lại")

        # đổi tên bản hỏng không được → không ghi đè
        with MoiTruong() as mt:
            mt.thu.mkdir(parents=True)
            (mt.thu / gs.SCANNED_FILE_NAME).write_bytes(b"{")
            g = mt.giam_sat()
            that = gs.os.replace

            def hong_replace(a, b, *k, **kw):
                if ".hong-" in str(b):
                    raise OSError("không đổi tên được")
                return that(a, b, *k, **kw)
            gs.os.replace = hong_replace
            try:
                chay(g.scan(Zalo({"10": nhom_zalo("A", 5)}), SELF))
            finally:
                gs.os.replace = that
            ok((mt.thu / gs.SCANNED_FILE_NAME).read_bytes() == b"{", "đổi tên bản hỏng thất bại → bỏ ghi, giữ nguyên tệp hỏng")

        # thiếu nhom-quet.json mà hieu-luc.json còn chặn nhóm → coi như hỏng
        with MoiTruong() as mt:
            mt.thu.mkdir(parents=True)
            gs.write_effective(str(mt.thu), ["10"], ["10"], 5)
            hl_truoc = (mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes()
            g = mt.giam_sat()
            ok((mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes() == hl_truoc and g.blocks_send("10") is True,
               "thiếu nhom-quet.json nhưng hieu-luc.json còn danh sách → không ghi hieu-luc rỗng, vẫn chặn")

        # cài mới (không có cả hai tệp) → ghi hieu-luc.json rỗng là bình thường
        with MoiTruong() as mt:
            g = mt.giam_sat()
            h = json.loads((mt.thu / gs.EFFECTIVE_FILE_NAME).read_text(encoding="utf-8"))
            ok(h["giam_sat"] == [] and h["chi_giam_sat"] == [], "cài mới: hieu-luc.json rỗng")

        # hieu-luc.json trên đĩa đã khớp tập vừa tính → khởi động không ghi lại ("chỉ ghi khi đổi" so với bản trên đĩa)
        with MoiTruong() as mt:
            mt.nhom_quet(nhom(g10=5, g20=5))
            gs.write_effective(str(mt.thu), ["10", "20"], ["10"], 5)
            truoc = (mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes()
            mt.giam_sat(routes={"20": "tro-ly-bon"})
            ok((mt.thu / gs.EFFECTIVE_FILE_NAME).read_bytes() == truoc, "hieu-luc.json đã khớp → khởi động không ghi lại")

        # route mới qua restart: hieu-luc.json cũ chặn nhóm giờ đã có route → khởi động ghi lại
        with MoiTruong() as mt:
            mt.nhom_quet(nhom(g10=5, g20=5))
            gs.write_effective(str(mt.thu), ["10", "20"], ["10", "20"], 5)
            g = mt.giam_sat(routes={"20": "tro-ly-bon"})
            h = json.loads((mt.thu / gs.EFFECTIVE_FILE_NAME).read_text(encoding="utf-8"))
            ok(h["chi_giam_sat"] == ["10"], "nhóm vừa có route qua restart → hieu-luc.json ghi lại, sidecar thôi chặn nhóm đó")
            m1 = (mt.thu / gs.EFFECTIVE_FILE_NAME).stat().st_mtime_ns
            g.receive_message(tin("10", "x"))
            g.tick(time.time())
            g.wait_idle()
            ok((mt.thu / gs.EFFECTIVE_FILE_NAME).stat().st_mtime_ns == m1, "tập không đổi → không ghi lại hieu-luc.json")
            (mt.thu / gs.EFFECTIVE_FILE_NAME).unlink()
            g.tick(time.time())
            g.wait_idle()
            ok((mt.thu / gs.EFFECTIVE_FILE_NAME).is_file(), "hieu-luc.json bị xoá → tick ghi lại")
    finally:
        gs.logger.removeHandler(bat)


def t_gop_ten_cu_sai_kieu():
    """d: dòng sửa tay có ten_cu không phải mảng → lượt quét không chết."""
    bat = BatLog()
    gs.logger.addHandler(bat)
    try:
        with MoiTruong() as mt:
            mt.nhom_quet({"10": {"id": "10", "ten": "A", "so_thanh_vien": 5, "roi_nhom": False, "lan_dau": 7, "lan_cuoi": 7, "ten_cu": 5}})
            g = mt.giam_sat()
            tom = chay(g.scan(Zalo({"10": nhom_zalo("B", 5)}), SELF))
            nq = gs.read_scanned_groups(str(mt.thu))
            ok(nq["10"]["ten"] == "B" and nq["10"]["ten_cu"] == ["A"] and nq["10"]["lan_dau"] == 7, "ten_cu sai kiểu → sửa về mảng, gộp tiếp, giữ lan_dau")
            ok(isinstance(tom, dict) and any("ten_cu" in m for lv, m in bat.records if lv >= logging.WARNING), "ten_cu sai kiểu → WARNING")
    finally:
        gs.logger.removeHandler(bat)


def t_chan_gui_tu_tep():
    """e (R10): lớp chặn của tiến trình gửi một lần tự tính từ giam-sat.json + nhom-quet.json + route — KHÔNG đọc hieu-luc.json."""
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5, g20=5, g30=2))
        r = {"20": "tro-ly-hai"}
        ok(gs.is_monitor_only_from_files("10", r) is True, "chan_gui_tu_tep: nhóm chỉ giám sát → True")
        ok(gs.is_monitor_only_from_files("20", r) is False and gs.is_monitor_only_from_files("30", r) is False and gs.is_monitor_only_from_files("99", r) is False,
           "nhóm có route / ít người / lạ → False")
        gs.write_effective(str(mt.thu), ["30"], ["30"], 5)
        ok(gs.is_monitor_only_from_files("10", r) is True and gs.is_monitor_only_from_files("30", r) is False, "hieu-luc.json nói khác → KHÔNG ảnh hưởng (không đọc tệp đó)")
        (mt.thu / gs.EFFECTIVE_FILE_NAME).write_bytes(b"{ hong")
        ok(gs.is_monitor_only_from_files("10", r) is True, "hieu-luc.json hỏng → vẫn chặn đúng")
        ok(gs.is_monitor_only_from_files("10", None) is False, "routes None (nạp route lỗi) → False")

        dem_doc = []
        that = gs._read_scanned

        def dem(*a, **kw):
            dem_doc.append(1)
            return that(*a, **kw)
        gs._read_scanned = dem
        try:
            gs.is_monitor_only_from_files("10", r)
            gs.is_monitor_only_from_files("10", r)
            ok(len(dem_doc) == 0, "gọi lại khi tệp không đổi → không đọc lại nhom-quet.json (nhớ theo chữ ký tệp)")
            mt.nhom_quet(nhom(g10=5, g20=5, g30=2, g40=6))
            ok(gs.is_monitor_only_from_files("40", r) is True and len(dem_doc) == 1, "nhom-quet.json đổi → đọc lại")
            ok(gs.is_monitor_only_from_files("40", {"20": "tro-ly-hai", "40": "p"}) is False, "route đổi → tính lại")
        finally:
            gs._read_scanned = that

        (mt.thu / gs.SCANNED_FILE_NAME).write_bytes(b"{ hong")
        ok(gs.is_monitor_only_from_files("10", r) is False, "nhom-quet.json hỏng → False")
        (mt.thu / gs.SCANNED_FILE_NAME).unlink()
        ok(gs.is_monitor_only_from_files("10", r) is False, "nhom-quet.json thiếu → False")
        mt.nhom_quet(nhom(g10=5))
        ok(gs.is_monitor_only_from_files("10", r) is True, "nhom-quet.json trở lại → chặn lại")
        mt.tep.unlink()
        ok(gs.is_monitor_only_from_files("10", r) is False, "giam-sat.json thiếu → False")


def t_tu_moi_truong():
    """f: thiếu giam-sat.json không phải lý do trả None; sổ mở lười khi có cấu hình."""
    with MoiTruong(cau_hinh=False) as mt:
        g = mt.from_environment()
        ok(isinstance(g, gs.GroupMonitor), "tu_moi_truong: thiếu giam-sat.json → vẫn trả GiamSat (chưa giám sát nhóm nào)")
        g.receive_message(tin("10", "a"))
        g.wait_idle()
        ok(not mt.db().exists(), "chưa có cấu hình → chưa tạo sổ")
        mt.ghi_cau_hinh()
        mt.nhom_quet(nhom(g10=5))
        g.tick(time.time())
        g.receive_message(tin("10", "b"))
        g.wait_idle()
        ok(mt.db().exists() and mt.dem("tin") == 1, "cấu hình xuất hiện → giám sát ngay, không cần restart; sổ mở lười trong thu_muc")
        ok(quyen_600(mt.db()), "sổ giám sát quyền 600")
    ok(gs.GroupMonitor.from_environment(["không phải mapping"]) is None, "tu_moi_truong: routes không phải mapping → None")
    that = gs.concurrent.futures.ThreadPoolExecutor

    def hong(*a, **kw):
        raise RuntimeError("can't start new thread")
    gs.concurrent.futures.ThreadPoolExecutor = hong
    try:
        ok(gs.GroupMonitor.from_environment({}) is None, "tu_moi_truong: không tạo được luồng ghi → None")
    finally:
        gs.concurrent.futures.ThreadPoolExecutor = that


def t_khong_chan_luong_goi():
    """g: nhan_tin / nhan_su_kien chỉ đẩy vào pool; không I/O ở luồng gọi; không bao giờ ném."""
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5))
        g = mt.giam_sat()
        luong_refresh = []
        that = g._source.refresh

        def refresh():
            luong_refresh.append(threading.get_ident())
            return that()
        g._source.refresh = refresh
        cho = threading.Event()
        g._pool.submit(cho.wait, 10)
        t0 = time.monotonic()
        for i in range(50):
            g.receive_message(tin("10", f"m{i}"))
            g.receive_event(su_kien("10", ts=1763200000000 + i))
        tre = time.monotonic() - t0
        ok(tre < 1.0, f"nhan_tin / nhan_su_kien trở về ngay khi luồng ghi đang bận ({tre:.3f}s cho 100 lần)")
        ok(threading.get_ident() not in luong_refresh, "luồng gọi không đọc tệp cấu hình")
        loi = None
        try:
            for x in (None, "x", 5, {"chat_type": "group"}, {"chat_type": "group", "chat_id": object()}, []):
                g.receive_message(x)
                g.receive_event(x)
        except Exception as exc:  # noqa: BLE001
            loi = exc
        ok(loi is None, "đầu vào rác → không ném")
        cho.set()
        g.wait_idle()
        ok(mt.dem("tin") == 50 and mt.dem("su_kien") == 50, "xong việc → đủ 50 tin + 50 sự kiện")
        g.close()
        try:
            g.receive_message(tin("10", "sau-dong"))
            g.receive_event(su_kien("10"))
            g.tick(time.time())
            sau = True
        except Exception:  # noqa: BLE001
            sau = False
        ok(sau, "sau khi đóng: nhan_tin / nhan_su_kien / tick không ném")
        ok(g.blocks_send("10") is True or g.blocks_send("10") is False, "chan_gui sau khi đóng không ném")

    with MoiTruong() as mt:   # hàng đợi đầy → bỏ việc + một WARNING, không ném
        mt.nhom_quet(nhom(g10=5))
        g = mt.giam_sat()
        bat = BatLog()
        gs.logger.addHandler(bat)
        cu = gs.WRITE_QUEUE_MAX
        gs.WRITE_QUEUE_MAX = 3
        try:
            cho = threading.Event()
            g._pool.submit(cho.wait, 10)
            for i in range(10):
                g.receive_message(tin("10", f"q{i}"))
            cho.set()
            g.wait_idle()
            ok(mt.dem("tin") == 3 and len(bat.warnings_seen()) == 1, "hàng đợi đầy → bỏ phần thừa, một WARNING")
        finally:
            gs.WRITE_QUEUE_MAX = cu
            gs.logger.removeHandler(bat)


def t_giu_ngay_tick():
    with MoiTruong(giu_ngay=1) as mt:
        mt.nhom_quet(nhom(g10=5))
        g = mt.giam_sat()
        bay_gio = 1_763_200_000.0
        g.receive_message(tin("10", "cu", ts=int((bay_gio - 2 * 86400) * 1000)))
        g.receive_message(tin("10", "moi", ts=int((bay_gio - 3600) * 1000)))
        g.wait_idle()
        g.tick(bay_gio)
        g.wait_idle()
        h = {r["msg_id"]: r["chu"] for r in mt.hang("SELECT msg_id, chu FROM tin")}
        ok(h == {"cu": None, "moi": "chào moi"}, "tick: xoá chữ tin cũ hơn giu_ngay (giây → ms đúng đơn vị)")
        g.receive_message(tin("10", "cu2", ts=int((bay_gio - 2 * 86400) * 1000)))
        g.wait_idle()
        g.tick(bay_gio + 3600)
        g.wait_idle()
        ok(mt.hang("SELECT chu FROM tin WHERE msg_id='cu2'")[0]["chu"] == "chào cu2", "xoa_chu_cu mỗi ngày một lần (chưa đủ ngày thì chưa chạy lại)")
        g.tick(bay_gio + 86400 + 1)
        g.wait_idle()
        ok(mt.hang("SELECT chu FROM tin WHERE msg_id='cu2'")[0]["chu"] is None, "đủ một ngày → chạy lại")


def t_dong_qua_han():
    """dong(timeout): hàng ghi chạy lâu hơn hạn → trả về đúng hạn (adapter gọi lúc disconnect, Hermes chỉ cho 5 giây), WARNING ghi số việc
    còn; việc còn trên hàng chạy nốt ở nền rồi mới đóng sổ (không mất khi tiến trình còn sống)."""
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5))
        g = mt.giam_sat()
        cho = threading.Event()
        g._enqueue(cho.wait, 10)
        g.receive_message(tin("10", "sau-dong"))
        bat = BatLog()
        gs.logger.addHandler(bat)
        try:
            t0 = time.monotonic()
            g.close(timeout=0.2)
            tre = time.monotonic() - t0
        finally:
            gs.logger.removeHandler(bat)
        ok(tre < 1.5, f"dong(timeout=0.2) với hàng ghi treo → trả về đúng hạn ({tre:.2f} giây)")
        canh = [m for m in bat.warnings_seen() if "đóng sổ quá" in m]
        ok(canh and canh[0].startswith(TIEN_TO_LOG) and "2 việc ghi" in canh[0],
           f"quá hạn → WARNING 'Zalo-user: giám sát: đóng sổ quá …' kèm số việc còn trên hàng ({canh[:1]})")
        cho.set()
        g._pool.shutdown(wait=True)
        ok(g._ledger is None and mt.dem("tin", "msg_id='sau-dong'") == 1, "việc còn trên hàng chạy nốt ở nền rồi mới đóng sổ")


def t_log_giam_sat():
    """Mọi dòng log của module mở đầu 'Zalo-user: giám sát:' và không có 'chat capture failed'."""
    ok(all(m.startswith(TIEN_TO_LOG) for m in _LOG_TOAN_BO), f"mọi dòng log mở đầu '{TIEN_TO_LOG}' ({len(_LOG_TOAN_BO)} dòng)")
    ok(not any("chat capture failed" in m for m in _LOG_TOAN_BO), "không dòng nào chứa 'chat capture failed'")


def t_cap_nhat_routes():
    """ gateway chỉ nạp route lúc khởi động — trợ lý điều phối gắn trợ lý vào nhóm đang 'chỉ giám sát' (route mới trên đĩa) thì
    cổng chặn phải mở ở nhịp sau, không đợi restart. Route bớt đi (nhóm thôi gắn) → lại thành 'chỉ giám sát'."""
    with MoiTruong() as mt:
        mt.nhom_quet(nhom(g10=5, g30=4))
        g = mt.giam_sat(routes={"30": "tro-ly-hai"})
        ok(g.blocks_send("10") is True, "trước: 10 chưa route → chỉ giám sát (chặn)")
        g.update_routes({"30": "tro-ly-hai", "10": "tro-ly-bay"})
        g.tick(time.time())
        g.wait_idle()
        ok(g.blocks_send("10") is False, "route mới cho 10 → nhịp sau mở cổng chặn, không cần restart")
        h = json.loads((mt.thu / gs.EFFECTIVE_FILE_NAME).read_text(encoding="utf-8"))
        ok(h["chi_giam_sat"] == [] and h["giam_sat"] == ["10", "30"], "hieu-luc.json (sidecar đọc) cũng bỏ 10 khỏi chi_giam_sat")
        g.update_routes({"30": "tro-ly-hai"})
        g.tick(time.time())
        g.wait_idle()
        ok(g.blocks_send("10") is True, "route 10 bị gỡ → lại chỉ giám sát")
        g.update_routes(None)
        g.update_routes("khong-phai-mapping")
        g.tick(time.time())
        g.wait_idle()
        ok(g.blocks_send("10") is True and g.blocks_send("30") is False, "routes None / sai kiểu → giữ route đang có, không ném")


_LOG_TOAN_BO = []


class _GomLog(logging.Handler):
    def emit(self, record):
        _LOG_TOAN_BO.append(record.getMessage())


def main() -> int:
    gom = _GomLog(level=logging.DEBUG)
    gs.logger.addHandler(gom)
    gs.logger.setLevel(logging.DEBUG)
    for f in (t_tap_hieu_luc, t_doc_cau_hinh, t_nguon_cau_hinh, t_ghi_doc_tep, t_gop_nhom_quet, t_mau,
              t_loai_tin_va_chu, t_chu_khong_giu_duong_dan, t_so_giam_sat, t_giam_sat_ghi_tin, t_review_focus_1, t_su_kien_va_lich_quet, t_quet_doc_loi_la_luot_hong, t_quet, t_list_groups_thieu, t_mot_luong_ghi,
              t_review_focus_2, t_loai_tru_moi_nhip, t_cat_wal_ban, t_thieu_cau_hinh_khong_xoa, t_nhom_quet_hong, t_gop_ten_cu_sai_kieu, t_chan_gui_tu_tep, t_tu_moi_truong,
              t_khong_chan_luong_goi, t_giu_ngay_tick, t_dong_qua_han, t_log_giam_sat, t_cap_nhat_routes):
        try:
            f()
        except Exception as exc:  # noqa: BLE001 — một ca ném lỗi không được che các ca sau
            import traceback
            traceback.print_exc()
            ok(False, f"{f.__name__} ném {type(exc).__name__}: {exc}")
    gs.logger.removeHandler(gom)
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
