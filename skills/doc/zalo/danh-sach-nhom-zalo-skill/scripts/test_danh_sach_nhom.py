#!/usr/bin/env python3
"""Test danh_sach_nhom.py trên dữ liệu giả (không đụng máy chủ). Chạy: python3 test_danh_sach_nhom.py"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import danh_sach_nhom as D  # noqa: E402


class DanhSach(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        g = Path(self.tmp.name)
        self.thu_muc = g / 'sổ'
        self.thu_muc.mkdir()
        nhom = {
            '1': {'id': '1', 'ten': 'nhóm mẫu', 'so_thanh_vien': 8, 'roi_nhom': False, 'la_pho': True},
            '2': {'id': '2', 'ten': 'Gia đình', 'so_thanh_vien': 4, 'roi_nhom': False},      # route profile ngoài phạm vi
            '3': {'id': '3', 'ten': 'Nhóm ngân hàng', 'so_thanh_vien': 30, 'roi_nhom': False},  # loai_tru
            '4': {'id': '4', 'ten': 'Hai người', 'so_thanh_vien': 2, 'roi_nhom': False},       # dưới tối thiểu
            '5': {'id': '5', 'ten': 'Nhóm đã rời', 'so_thanh_vien': 9, 'roi_nhom': True},
            '6': {'id': '6', 'ten': 'Tuyển dụng', 'so_thanh_vien': 12, 'roi_nhom': False},     # chưa gắn trợ lý
        }
        (self.thu_muc / 'nhom-quet.json').write_text(json.dumps({'phien_ban': 1, 'nhom': nhom}), encoding='utf-8')
        (self.thu_muc / 'hieu-luc.json').write_text(json.dumps({'giam_sat': ['1'], 'chi_giam_sat': []}), encoding='utf-8')
        self.gs = g / 'giam-sat.json'
        self.gs.write_text(json.dumps({'thu_muc': str(self.thu_muc), 'loai_tru': {'3': 'riêng tư'},
                                       'loai_tru_profile': ['tro-ly-nha'], 'so_thanh_vien_toi_thieu': 3}), encoding='utf-8')
        self.cfg = g / 'config.yaml'
        self.cfg.write_text('gateway:\n  profile_routes:\n'
                            '    - {platform: zalo-user, chat_id: "1", profile: tro-ly-bon}\n'
                            '    - {platform: zalo-user, chat_id: "2", profile: tro-ly-nha}\n', encoding='utf-8')

        import sqlite3
        c = sqlite3.connect(str(self.thu_muc / 'giam_sat_nhom.db'))
        c.execute('CREATE TABLE thanh_vien (group_id TEXT, uid TEXT, ten TEXT, vai_tro TEXT, thay_dau INTEGER, thay_cuoi INTEGER, ra_luc INTEGER)')
        c.executemany('INSERT INTO thanh_vien VALUES (?,?,?,?,?,?,?)', [
            ('1', 'u1', 'Nguyễn Văn An', 'pho', 1, 2, None), ('1', 'u2', 'Trần Bình', 'thanh_vien', 1, 2, None),
            ('1', 'u3', 'Lê Đã Rời', 'thanh_vien', 1, 2, 5), ('6', 'u4', 'Phạm Cường', 'truong', 1, 2, None),
            ('1', 'u6', 'An Trưởng', 'truong', 1, 2, None),
            ('3', 'u5', 'Người nhóm riêng tư', 'thanh_vien', 1, 2, None)])
        c.commit(); c.close()

    def tearDown(self):
        self.tmp.cleanup()

    def ds(self, **kw):
        return D.danh_sach(str(self.gs), str(self.cfg), **kw)

    def test_loai_nhom_rieng_tu_nho_va_da_roi(self):
        self.assertEqual([n['ten'] for n in self.ds()], ['nhóm mẫu', 'Tuyển dụng'])

    def test_trang_thai_khong_lo_ten_profile(self):
        r = {n['ten']: n for n in self.ds()}
        self.assertEqual(r['nhóm mẫu']['tro_ly'], 'có trợ lý')
        self.assertEqual(r['Tuyển dụng']['tro_ly'], 'chưa gắn')
        self.assertTrue(r['nhóm mẫu']['giam_sat'])
        self.assertFalse(r['Tuyển dụng']['giam_sat'])
        self.assertNotIn('tro-ly', D.in_bang(self.ds()))

    def test_tim_theo_ten_khong_phan_biet_dau_hoa(self):
        self.assertEqual([n['ten'] for n in self.ds(tim='tuyen dung')], ['Tuyển dụng'])

    def test_in_bang_co_tong(self):
        bang = D.in_bang(self.ds())
        self.assertIn('2 nhóm', bang.splitlines()[0])
        self.assertIn('1. nhóm mẫu — 8 người — có trợ lý — đang giám sát', bang)

    def test_chua_quet_thi_bao_ro(self):
        (self.thu_muc / 'nhom-quet.json').unlink()
        with self.assertRaises(D.ChuaCoDuLieu):
            self.ds()

    def test_khong_co_cau_hinh_giam_sat_thi_bao_ro(self):
        self.gs.unlink()
        with self.assertRaises(D.ChuaCoDuLieu):
            self.ds()

    def test_thanh_vien_mot_nhom(self):
        tv = D.thanh_vien(str(self.gs), str(self.cfg), 'NHOM mẫu')
        self.assertEqual([(n['ten'], [x['ten'] for x in n['thanh_vien']]) for n in tv], [('nhóm mẫu', ['An Trưởng', 'Nguyễn Văn An', 'Trần Bình'])])
        self.assertEqual([x['vai_tro'] for x in tv[0]['thanh_vien']], ['trưởng nhóm', 'phó nhóm', ''])

    def test_thanh_vien_khong_lo_nhom_rieng_tu(self):
        self.assertEqual(D.thanh_vien(str(self.gs), str(self.cfg), 'ngân hàng'), [])

    def test_thanh_vien_moi_nhom_va_in(self):
        tv = D.thanh_vien(str(self.gs), str(self.cfg))
        self.assertEqual([n['ten'] for n in tv], ['nhóm mẫu', 'Tuyển dụng'])
        chu = D.in_thanh_vien(tv)
        self.assertIn('nhóm mẫu — 3 người', chu)
        self.assertIn('1. An Trưởng (trưởng nhóm)', chu)
        self.assertIn('2. Nguyễn Văn An (phó nhóm)', chu)
        self.assertNotIn('Lê Đã Rời', chu)
        self.assertNotIn('u1', chu)

    def test_thanh_vien_chua_quet_nguoi(self):
        tv = D.thanh_vien(str(self.gs), str(self.cfg), 'tuyen')
        self.assertEqual(tv[0]['thanh_vien'][0]['ten'], 'Phạm Cường')
        (self.thu_muc / 'giam_sat_nhom.db').unlink()
        self.assertIn('chưa quét', D.in_thanh_vien(D.thanh_vien(str(self.gs), str(self.cfg), 'tuyen')))

    def test_xuat_excel_mot_sheet(self):
        import os
        khuon = os.environ.get('KHUON_EXCEL_DIR')
        if not khuon:
            self.skipTest('đặt KHUON_EXCEL_DIR (thư mục khuon_excel.py) để chạy')
        import openpyxl
        ra = Path(self.tmp.name) / 'nhom.xlsx'
        bc = D.xuat_excel(self.ds(), str(ra), khuon, 'Mai Lan')   # tên tài khoản lấy từ cấu hình nơi dùng
        wb = openpyxl.load_workbook(ra)
        self.assertEqual(len(wb.worksheets), 1)
        ws = wb.worksheets[0]
        o = bc['sheets'][0]
        dau = [c.value for c in ws[o['dong_tieu_de_cot']]]
        self.assertEqual(dau, ['STT', 'Tên nhóm Zalo', 'Số người', 'Trợ lý', 'Giám sát', 'Vai trò Mai Lan'])
        du_lieu = [[c.value for c in r] for r in ws.iter_rows(min_row=o['dong_dau'], max_row=o['dong_cuoi'])]
        self.assertEqual([r[1] for r in du_lieu], ['nhóm mẫu', 'Tuyển dụng'])
        self.assertEqual([r[5] for r in du_lieu], ['Phó nhóm', 'Thành viên'])
        self.assertIn('1 / 2 nhóm Mai Lan là phó nhóm', ws.cell(1, 1).value)


if __name__ == '__main__':
    unittest.main(verbosity=1)
