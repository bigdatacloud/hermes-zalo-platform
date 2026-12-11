#!/usr/bin/env python3
"""Test doi_avatar_nhom.py. Chạy: python3 -I test_doi_avatar_nhom.py — sổ chat sqlite tạm, route tạm, hộp gửi giả
(luồng trả biên nhận như gateway), tải ảnh giả. Hai cấu hình: nơi dùng-giả (hai trợ lý) + nơi dùng thứ hai (tên trợ lý / nhóm / cụm lệnh
khác) — lõi không biết tên nơi dùng nào."""
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doi_avatar_nhom as D  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
NHOM_QT = "1000000000000000001"      # nhóm quản trị của trợ lý A
NHOM_B = "1000000000000000002"       # nhóm thường của trợ lý A
NHOM_C = "1000000000000000003"       # nhóm của trợ lý B
NHOM_LA = "1000000000000000009"      # nhóm không route
NHOM_Z = "1000000000000000008"       # nhóm route cho trợ lý không có trong cấu hình
SEP, NV, LA = "111111", "222222", "999999"


class Hop(threading.Thread):
    """Gateway giả: phiếu dò hai ảnh → 'cần đúng một ảnh'; phiếu thật → kết quả `ket_qua`."""

    def __init__(self, box: Path, ket_qua=None, co_lenh=True, im=False):
        super().__init__(daemon=True)
        self.box, self.ket_qua, self.co_lenh, self.im = box, ket_qua or {"ok": True, "doi_that": True}, co_lenh, im
        self.phieu, self.dung = [], False

    def run(self):
        while not self.dung:
            for p in list(self.box.glob("*.json")):
                if p.name.endswith(".done.json"):
                    continue
                body = json.loads(p.read_text(encoding="utf-8"))
                p.unlink()
                self.phieu.append(body)
                if len(body.get("media") or []) != 1:
                    kq = {"ok": False, "error": "change_group_avatar: cần đúng một ảnh trong media"} if self.co_lenh else \
                        {"ok": False, "error": "media not allowed: x (missing)"}
                elif self.im:
                    continue
                else:
                    kq = self.ket_qua
                (self.box / (p.stem + ".done.json")).write_text(json.dumps(kq), encoding="utf-8")
            time.sleep(0.02)


class Nen(unittest.TestCase):
    TRO_LY = {"tro-ly-a": {"nguoi_duoc_lenh": {SEP: "anh Sếp"}, "goi_nguoi_duyet": "anh Sếp", "nhom_quan_tri": [NHOM_QT]},
              "tro-ly-b": {"nguoi_duoc_lenh": {NV: "chị NV"}, "nhom_quan_tri": []}}
    CUM = ["đổi avatar", "ảnh đại diện"]
    MAY = ["zdn.vn"]

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "box").mkdir()
        (self.tmp / "tv").mkdir()
        self.db = self.tmp / "chat.db"
        con = sqlite3.connect(self.db)
        con.executescript("""
          CREATE TABLE zalo_messages (msg_id TEXT PRIMARY KEY, group_id TEXT, group_name TEXT, sender_id TEXT, sender_name TEXT, text TEXT,
            ts INTEGER, captured_at INTEGER, platform TEXT NOT NULL DEFAULT 'zalo-user');
          CREATE TABLE zalo_message_meta (msg_id TEXT PRIMARY KEY, group_id TEXT, msg_type TEXT, du_lieu TEXT, ghi_luc INTEGER);""")
        con.commit()
        con.close()
        self.route = self.tmp / "config.yaml"
        self.route.write_text(
            "gateway:\n  profile_routes:\n"
            f"    - name: a-qt\n      platform: zalo-user\n      chat_id: '{NHOM_QT}'\n      profile: tro-ly-a\n"
            f"    - name: a-qt-app\n      platform: workchat\n      chat_id: '{NHOM_QT}'\n      profile: tro-ly-a\n"
            f"    - name: a-b\n      platform: zalo-user\n      chat_id: '{NHOM_B}'\n      profile: tro-ly-a\n"
            f"    - name: b-c\n      platform: zalo-user\n      chat_id: '{NHOM_C}'\n      profile: tro-ly-b\n"
            f"    - name: z\n      platform: zalo-user\n      chat_id: '{NHOM_Z}'\n      profile: tro-ly-z\n"
            "other: 1\n", encoding="utf-8")
        self.cfg = {"so_chat": str(self.db), "route_tu": str(self.route), "hop_gui": str(self.tmp / "box"),
                    "goc_media": str(self.tmp), "thu_muc_anh": str(self.tmp / "anh"), "so_nhat_ky": str(self.tmp / "nk.jsonl"),
                    "thu_vien_anh": [str(self.tmp / "tv")], "cum_lenh": self.CUM, "may_chu_anh": self.MAY,
                    "tin_toi_da_phut": 30, "anh_truoc_toi_da_phut": 5, "cho_do_giay": 3, "cho_bien_nhan_giay": 3, "cho_buoc_giay": 0.02,
                    "cum_anh_chuan": ["ảnh chuẩn", "avatar chuẩn"], "tro_ly": json.loads(json.dumps(self.TRO_LY))}
        self.n = 0
        os.environ.pop("HERMES_HOME", None)
        self.hop = None

    def tearDown(self):
        if self.hop:
            self.hop.dung = True

    def tin(self, nhom, nguoi, chu, photo=None, quote=None, tuoi_phut=1.0, ten_nhom=None, platform="zalo-user"):
        self.n += 1
        mid = str(5000000 + self.n)
        ts = int((time.time() - tuoi_phut * 60) * 1000)
        du = {"msg_type": "chat.photo" if photo else "webchat", "media": [{"type": "link", "url": photo}] if photo else [],
              "quote": quote}
        con = sqlite3.connect(self.db)
        con.execute("insert into zalo_messages values (?,?,?,?,?,?,?,?,?)",
                    (mid, nhom, ten_nhom or f"Nhóm {nhom[-1]}", nguoi, f"người {nguoi}", chu, ts, ts, platform))
        con.execute("insert into zalo_message_meta values (?,?,?,?,?)", (mid, nhom, du["msg_type"], json.dumps(du), ts))
        con.commit()
        con.close()
        return mid

    def chay(self, *argv, hop=True, tai=None, **kw):
        if hop and not self.hop:
            self.hop = Hop(self.tmp / "box", **kw)
            self.hop.start()
        out = io.StringIO()
        with redirect_stdout(out):
            rc = D.main(list(argv), cfg=self.cfg, tai=tai or (lambda u: PNG))
        return rc, out.getvalue().strip()

    def phieu_that(self):
        return [p for p in (self.hop.phieu if self.hop else []) if len(p.get("media") or []) == 1]


class TestDoiAvatar(Nen):
    URL = "https://photo-stal-1.zdn.vn/gr/jpg/x.jpg"

    def test_doi_ngay_bang_anh_gui_kem(self):
        m = self.tin(NHOM_B, SEP, "@Trợ lý đổi avatar nhóm bằng ảnh này", photo=self.URL)
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.startswith("ĐÃ ĐỔI"), out)
        pt = self.phieu_that()
        self.assertEqual(len(pt), 1)
        self.assertEqual(pt[0]["op"], "change_group_avatar")
        self.assertEqual(pt[0]["chat_id"], NHOM_B)
        self.assertTrue(Path(pt[0]["media"][0]).read_bytes().startswith(b"\x89PNG"))
        nk = [json.loads(x) for x in Path(self.cfg["so_nhat_ky"]).read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["trang_thai"] for r in nk], ["da_tha", "xong"])
        self.assertEqual(nk[-1]["nguoi"], SEP)
        self.assertEqual(nk[-1]["tin"], m)

    def test_anh_trong_tin_trich(self):
        anh = self.tin(NHOM_B, NV, "", photo=self.URL)
        m = self.tin(NHOM_B, SEP, "đổi avatar nhóm thành ảnh này", quote={"global_msg_id": anh})
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.phieu_that()), 1)

    def test_anh_gui_ngay_truoc(self):
        self.tin(NHOM_B, SEP, "", photo=self.URL, tuoi_phut=2)
        m = self.tin(NHOM_B, SEP, "đổi ảnh đại diện nhóm như ảnh trên", tuoi_phut=1)
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 0, out)

    def test_anh_truoc_qua_cu_hoac_nguoi_khac_khong_tinh(self):
        self.tin(NHOM_B, SEP, "", photo=self.URL, tuoi_phut=20)
        self.tin(NHOM_B, NV, "", photo=self.URL, tuoi_phut=1)
        m = self.tin(NHOM_B, SEP, "đổi avatar nhóm", tuoi_phut=0.5)
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 3, out)
        self.assertIn("chưa có ảnh", out)

    def test_anh_chuan_thu_vien(self):
        (self.tmp / "tv" / f"nhom-b__{NHOM_B}.png").write_bytes(PNG)
        m = self.tin(NHOM_B, SEP, "dùng ảnh avatar chuẩn cho nhóm, đổi avatar")
        rc, out = self.chay("--tin", m, "--anh-chuan")
        self.assertEqual(rc, 0, out)
        rc2, out2 = self.chay("--tin", self.tin(NHOM_QT, SEP, "đổi avatar"), "--anh-chuan")
        self.assertEqual(rc2, 3, out2)
        self.assertIn("chưa có ảnh avatar chuẩn", out2)

    def test_noi_anh_chuan_khong_co_co_van_dung_thu_vien(self):
        # chị gửi ảnh chụp màn hình trước, rồi bảo "dùng ảnh chuẩn" mà trợ lý quên --anh-chuan → KHÔNG được lấy ảnh chụp màn hình
        (self.tmp / "tv" / f"nhom-b__{NHOM_B}.png").write_bytes(PNG)
        self.tin(NHOM_B, SEP, "", photo=self.URL, tuoi_phut=1)
        m = self.tin(NHOM_B, SEP, "đổi avatar nhóm, dùng ảnh avatar chuẩn", tuoi_phut=0.5)
        rc, out = self.chay("--tin", m, tai=lambda u: JPG)
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.phieu_that()[0]["media"][0].endswith(".png"), self.phieu_that())

    def test_nhom_chi_giam_sat_chan_o_phieu_do(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        self.hop = Hop(self.tmp / "box")
        self.hop.co_lenh = None
        orig = self.hop.run

        def run():
            while not self.hop.dung:
                for p in list(self.hop.box.glob("*.json")):
                    if p.name.endswith(".done.json"):
                        continue
                    self.hop.phieu.append(json.loads(p.read_text(encoding="utf-8")))
                    p.unlink()
                    (self.hop.box / (p.stem + ".done.json")).write_text(json.dumps(
                        {"ok": False, "error": "BLOCKED_BY_GIAM_SAT: nhóm chỉ giám sát, không gửi"}), encoding="utf-8")
                time.sleep(0.02)
        self.hop.run = run
        self.hop.start()
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 4)
        self.assertIn("chỉ theo dõi", out)
        self.assertEqual(self.phieu_that(), [])
        del orig

    def test_nhom_thuong_goi_ten_chinh_nhom_minh(self):
        self.tin(NHOM_B, NV, "x", ten_nhom="Đội Mua A")
        m = self.tin(NHOM_B, SEP, "đổi avatar nhóm Đội Mua A", photo=self.URL, ten_nhom="Đội Mua A")
        rc, out = self.chay("--tin", m, "--nhom", "Đội Mua A")
        self.assertEqual(rc, 0, out)

    def test_nguoi_khong_duoc_lenh(self):
        m = self.tin(NHOM_B, LA, "đổi avatar nhóm", photo=self.URL)
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 3)
        self.assertIn("cần anh Sếp ra lệnh", out)
        self.assertEqual(self.phieu_that(), [])

    def test_nguoi_cua_tro_ly_khac_khong_dung_duoc_o_day(self):
        m = self.tin(NHOM_B, NV, "đổi avatar nhóm", photo=self.URL)   # NV được lệnh ở trợ lý B, không ở A
        self.assertEqual(self.chay("--tin", m)[0], 3)

    def test_tin_khong_co_cum_lenh(self):
        m = self.tin(NHOM_B, SEP, "hôm nay mấy giờ họp", photo=self.URL)
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 3)
        self.assertIn("không phải lệnh", out)

    def test_cum_lenh_khong_dau_van_nhan(self):
        m = self.tin(NHOM_B, SEP, "doi avatar nhom nhe", photo=self.URL)
        self.assertEqual(self.chay("--tin", m)[0], 0)

    def test_tin_cu(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL, tuoi_phut=45)
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 3)
        self.assertIn("đã cũ", out)

    def test_khong_thay_tin(self):
        rc, out = self.chay("--tin", "777777777")
        self.assertEqual(rc, 3)
        self.assertIn("không thấy tin", out)

    def test_mot_tin_mot_lan(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        self.assertEqual(self.chay("--tin", m)[0], 0)
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 3)
        self.assertIn("đã được dùng", out)
        self.assertEqual(len(self.phieu_that()), 1)

    def test_nhom_khong_route(self):
        m = self.tin(NHOM_LA, SEP, "đổi avatar", photo=self.URL)
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 3)
        self.assertIn("chưa bật", out)

    def test_nhom_cua_tro_ly_chua_bat(self):
        m = self.tin(NHOM_Z, SEP, "đổi avatar", photo=self.URL)
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 3, out)
        self.assertIn("chưa bật", out)

    def test_nhom_khac_chi_tu_nhom_quan_tri(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar nhóm Q", photo=self.URL)
        rc, out = self.chay("--tin", m, "--nhom", NHOM_QT)
        self.assertEqual(rc, 3)
        self.assertIn("chỉ làm khi ra lệnh ở", out)

    def test_tu_nhom_quan_tri_doi_nhom_khac_theo_ten(self):
        self.tin(NHOM_B, NV, "chào", ten_nhom="Đội Hỗ Trợ Khu A")
        m = self.tin(NHOM_QT, SEP, "đổi avatar nhóm hỗ trợ khu 1", photo=self.URL)
        rc, out = self.chay("--tin", m, "--nhom", "ho tro khu a")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.phieu_that()[0]["chat_id"], NHOM_B)

    def test_ten_nhom_tu_ban_quet_ke_ca_ten_cu(self):
        q = self.tmp / "nhom-quet.json"
        q.write_text(json.dumps({"nhom": {NHOM_B: {"ten": "K1 Hỗ Trợ", "ten_cu": ["KHU 1 HỖ TRỢ"]}}}), encoding="utf-8")
        self.cfg["danh_sach_nhom"] = str(q)
        m = self.tin(NHOM_QT, SEP, "đổi avatar nhóm khu 1 hỗ trợ", photo=self.URL)
        rc, out = self.chay("--tin", m, "--nhom", "khu 1 hỗ trợ")
        self.assertEqual(rc, 0, out)
        self.assertIn("K1 Hỗ Trợ", out)
        self.assertEqual(self.phieu_that()[0]["chat_id"], NHOM_B)

    def test_tu_nhom_quan_tri_khong_doi_nhom_tro_ly_khac(self):
        m = self.tin(NHOM_QT, SEP, "đổi avatar nhóm C", photo=self.URL)
        rc, out = self.chay("--tin", m, "--nhom", NHOM_C)
        self.assertEqual(rc, 3)
        self.assertIn("không thuộc các nhóm em phụ trách", out)

    def test_nhom_cam(self):
        self.cfg["tro_ly"]["tro-ly-a"]["nhom_cam"] = [NHOM_B]
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        self.assertEqual(self.chay("--tin", m)[0], 3)

    def test_ten_nhom_mo_ho(self):
        self.tin(NHOM_B, NV, "x", ten_nhom="Đội Mua A")
        self.tin(NHOM_QT, NV, "x", ten_nhom="Đội Mua B")
        m = self.tin(NHOM_QT, SEP, "đổi avatar đội mua", photo=self.URL, ten_nhom="Đội Mua B")
        rc, out = self.chay("--tin", m, "--nhom", "đội mua")
        self.assertEqual(rc, 3)
        self.assertIn("chưa rõ nhóm nào", out)

    def test_may_chu_anh_la(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo="https://evil.example.com/a.png")
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 3)
        self.assertIn("nguồn ảnh không được phép", out)
        m2 = self.tin(NHOM_B, SEP, "đổi avatar", photo="http://photo.zdn.vn/a.png")
        self.assertEqual(self.chay("--tin", m2)[0], 3)
        m3 = self.tin(NHOM_B, SEP, "đổi avatar", photo="https://zdn.vn.evil.com/a.png")
        self.assertEqual(self.chay("--tin", m3)[0], 3)

    def test_noi_dung_khong_phai_anh(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        rc, out = self.chay("--tin", m, tai=lambda u: b"<html>")
        self.assertEqual(rc, 3)
        self.assertIn("không phải PNG", out)

    def test_anh_qua_lon(self):
        self.cfg["anh_toi_da_mb"] = 0.0001
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        rc, out = self.chay("--tin", m, tai=lambda u: PNG * 10)
        self.assertEqual(rc, 3)
        self.assertIn("lớn hơn", out)

    def test_jpeg_duoc(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        self.assertEqual(self.chay("--tin", m, tai=lambda u: JPG)[0], 0)
        self.assertTrue(self.phieu_that()[0]["media"][0].endswith(".jpg"))

    def test_xem_truoc_khong_tha_phieu(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        rc, out = self.chay("--tin", m, "--thu")
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith("XEM TRƯỚC"), out)
        time.sleep(0.1)
        self.assertEqual(self.hop.phieu, [])
        self.assertFalse(Path(self.cfg["so_nhat_ky"]).exists())

    def test_gateway_cu_khong_tha_phieu_that(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        rc, out = self.chay("--tin", m, co_lenh=False)
        self.assertEqual(rc, 4)
        self.assertIn("chưa có lệnh đổi ảnh", out)
        self.assertEqual(self.phieu_that(), [])

    def test_zalo_khong_quyen(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        rc, out = self.chay("--tin", m, ket_qua={"ok": False, "error": "zalo_166: Bạn không phải trưởng nhóm"})
        self.assertEqual(rc, 4)
        self.assertIn("chưa có quyền đổi ảnh nhóm", out)

    def test_nhom_chi_giam_sat(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        rc, out = self.chay("--tin", m, ket_qua={"ok": False, "error": "BLOCKED_BY_GIAM_SAT: nhóm chỉ giám sát, không gửi"})
        self.assertEqual(rc, 4)
        self.assertIn("chỉ theo dõi", out)

    def test_khong_bien_nhan_khong_tha_lai(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        rc, out = self.chay("--tin", m, im=True)
        self.assertEqual(rc, 4)
        self.assertIn("không gửi lại", out)
        self.assertEqual(self.chay("--tin", m)[0], 3)   # tin đã thả phiếu → không dùng lại

    def test_doi_that_false(self):
        m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
        rc, out = self.chay("--tin", m, ket_qua={"ok": True, "doi_that": False})
        self.assertEqual(rc, 0)
        self.assertTrue(out.startswith("ĐÃ GỬI LỆNH"), out)

    def test_tro_ly_dang_chay_khac_nhom(self):
        os.environ["HERMES_HOME"] = "/opt/data/profiles/tro-ly-b"
        try:
            m = self.tin(NHOM_B, SEP, "đổi avatar", photo=self.URL)
            rc, out = self.chay("--tin", m)
        finally:
            os.environ.pop("HERMES_HOME", None)
        self.assertEqual(rc, 3)
        self.assertIn("trợ lý khác", out)

    def test_lenh_tu_ban_app_cung_ma_nhom(self):
        m = self.tin(NHOM_QT, SEP, "đổi avatar", photo=self.URL, platform="workchat")
        self.assertEqual(self.chay("--tin", m)[0], 0)
        self.assertEqual(self.phieu_that()[0]["chat_id"], NHOM_QT)

    def test_tro_ly_b_doi_nhom_cua_minh(self):
        m = self.tin(NHOM_C, NV, "ảnh đại diện nhóm đổi thành ảnh này", photo=self.URL)
        self.assertEqual(self.chay("--tin", m)[0], 0)

    def test_cau_hinh_sai(self):
        self.cfg["thu_muc_anh"] = "/etc/x"
        rc, out = self.chay("--kiem-cau-hinh", hop=False)
        self.assertEqual(rc, 2)
        self.assertIn("goc_media", out)
        self.cfg["thu_muc_anh"] = str(self.tmp / "anh")
        del self.cfg["tro_ly"]["tro-ly-a"]["nguoi_duoc_lenh"]
        self.assertEqual(self.chay("--kiem-cau-hinh", hop=False)[0], 2)

    def test_tham_so_tin_sai(self):
        self.assertEqual(self.chay("--tin", "abc; rm -rf /", hop=False)[0], 2)


class TestNoiDungThuHai(Nen):
    """Nơi dùng thứ hai: tên trợ lý, nhóm, người, cụm lệnh, máy chủ ảnh, chữ trả lời khác — lõi không đổi."""
    TRO_LY = {"helper-x": {"nguoi_duoc_lenh": {"424242": "Boss"}, "goi_nguoi_duyet": "Boss", "nhom_quan_tri": [NHOM_QT]}}
    CUM = ["change group photo"]
    MAY = ["cdn.other.example"]

    def setUp(self):
        super().setUp()
        self.route.write_text(
            "gateway:\n  profile_routes:\n"
            f"    - name: x\n      platform: zalo-user\n      chat_id: '{NHOM_QT}'\n      profile: helper-x\n"
            f"    - name: y\n      platform: zalo-user\n      chat_id: '{NHOM_B}'\n      profile: helper-x\n", encoding="utf-8")
        self.cfg["chu"] = {"khong_duoc_lenh": "only {nguoi_duyet} may do this"}

    def test_chay_voi_cau_hinh_khac(self):
        m = self.tin(NHOM_QT, "424242", "please change group photo", photo="https://img.cdn.other.example/a.png")
        rc, out = self.chay("--tin", m, "--nhom", NHOM_B)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.phieu_that()[0]["chat_id"], NHOM_B)

    def test_cum_lenh_cua_noi_khac_khong_lan(self):
        m = self.tin(NHOM_QT, "424242", "đổi avatar", photo="https://img.cdn.other.example/a.png")
        self.assertEqual(self.chay("--tin", m)[0], 3)

    def test_chu_ghi_de(self):
        m = self.tin(NHOM_QT, SEP, "change group photo", photo="https://img.cdn.other.example/a.png")
        rc, out = self.chay("--tin", m)
        self.assertEqual(rc, 3)
        self.assertIn("only Boss may do this", out)

    def test_may_chu_zalo_khong_duoc_o_noi_nay(self):
        m = self.tin(NHOM_QT, "424242", "change group photo", photo="https://photo.zdn.vn/a.png")
        self.assertEqual(self.chay("--tin", m)[0], 3)


if __name__ == "__main__":
    unittest.main(verbosity=1)
