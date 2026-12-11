#!/usr/bin/env python3
"""Test don_nhom.py (dọn thành viên nhóm Zalo, dữ liệu giả) trên dữ liệu giả — không đụng Zalo / máy chủ.
Chạy: python3 test_don_nhom.py"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import don_nhom as D  # noqa: E402

TOI, ANH, HR, NHOM = '900', '100', '777', '555'
LY = {'uid': '7197', 'ten': 'Ly Đỗ'}


class Nen(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        g = Path(self.tmp.name)
        self.cfg = {
            'tai_khoan': TOI, 'ten_tai_khoan': 'trợ lý', 'quan_tri': ANH, 'ten_quan_tri': 'người vận hành', 'nhom_yeu_cau': HR, 'tran_moi_phieu': 30,
            'han_xac_nhan_gio': 24, 'bat': True, 'bao_ve_ma': ['300'], 'bao_ve_ten': ['khoa nguyen', 'son'],
            'thu_muc': str(g / 'don-nhom'),
        }
        self.tv = [  # thành viên hiện tại của NHOM
            {'uid': '1', 'ten': 'Chủ Nhóm', 'vai_tro': 'truong'},
            {'uid': '2', 'ten': 'Phó Nhóm', 'vai_tro': 'pho'},
            {'uid': TOI, 'ten': 'trợ lý', 'vai_tro': 'pho'},
            {'uid': ANH, 'ten': 'An Đỗ', 'vai_tro': ''},
            {'uid': '300', 'ten': 'Ai Đó', 'vai_tro': ''},
            {'uid': '301', 'ten': 'Khoa Nguyễn', 'vai_tro': ''},          # bảo vệ theo tên (tài khoản phụ)
            {'uid': '302', 'ten': 'Phạm Sơn', 'vai_tro': ''},            # bảo vệ theo tên
            {'uid': '10', 'ten': 'An Nguyễn', 'vai_tro': ''},             # không bảo vệ → chưa rõ
            {'uid': '11', 'ten': 'Bình Trần', 'vai_tro': ''},             # không bảo vệ → chưa rõ
            {'uid': '12', 'ten': 'Cường Lê', 'vai_tro': ''},              # không bảo vệ → chưa rõ
            {'uid': '13', 'ten': 'Tuấn', 'vai_tro': ''},                  # một chữ → chưa rõ
            {'uid': '14', 'ten': 'Người Lạ Hoắc', 'vai_tro': ''},         # không khớp → chưa rõ
        ]

    def tearDown(self):
        self.tmp.cleanup()

    def cot(self):
        r = D.phan_cot(self.tv, self.cfg)
        return {k: [d['uid'] for d in v] for k, v in r.items()}

    def phieu(self, ma_nhom=NHOM, vai_tro='phó nhóm', luc=1000):
        """Phiếu mẫu: người yêu cầu đã chỉ định bỏ '10' (máy không tự đề xuất bỏ ai)."""
        p = D.tao_phieu(self.cfg, {'ma': ma_nhom, 'ten': 'nhóm mẫu', 'vai_tro': vai_tro}, self.tv, nguoi_yeu_cau=LY, luc=luc)
        return D.sua(self.cfg, p['ma'], bo=[d['stt'] for d in p['dong'] if d['uid'] == '10'], giu=[])


class PhanCot(Nen):
    def test_giu_chac(self):
        self.assertEqual(sorted(self.cot()['giu']), sorted(['1', '2', TOI, ANH, '300', '301', '302']))

    def test_khong_bao_gio_tu_de_xuat_bo(self):
        """máy không tự đề xuất bỏ ai — ai không được bảo vệ → CHƯA RÕ, người yêu cầu quyết."""
        r = D.phan_cot(self.tv, self.cfg)
        self.assertEqual(r['bo'], [])
        d10 = [d for d in r['chua_ro'] if d['uid'] == '10'][0]
        self.assertIn('người yêu cầu quyết', d10['ly_do'])

    def test_chua_ro(self):
        self.assertEqual(sorted(self.cot()['chua_ro']), ['10', '11', '12', '13', '14'])


class Phieu(Nen):
    def test_tao_phieu(self):
        p = self.phieu()
        self.assertRegex(p['ma'], r'^[0-9a-f]{4}$')
        self.assertEqual(p['trang_thai'], 'nhap')
        self.assertTrue((Path(self.cfg['thu_muc']) / 'phieu' / f"{p['ma']}.json").exists())
        self.assertEqual([d['stt'] for d in p['dong']], list(range(1, len(self.tv) + 1)))

    def test_nhom_khong_phai_pho_van_lap_nhung_bao(self):
        self.assertFalse(self.phieu(vai_tro='')['co_quyen'])

    def test_sua_khong_cho_bo_nguoi_bao_ve(self):
        p = self.phieu()
        stt = {d['uid']: d['stt'] for d in p['dong']}
        D.sua(self.cfg, p['ma'], bo=[stt['12'], stt['14']], giu=[stt['13']])
        p2 = D.doc_phieu(self.cfg, p['ma'])
        self.assertEqual(sorted(d['uid'] for d in p2['dong'] if d['cot'] == 'bo'), ['10', '12', '14'])
        with self.assertRaises(ValueError):
            D.sua(self.cfg, p['ma'], bo=[stt['301']])
        with self.assertRaises(ValueError):
            D.sua(self.cfg, p['ma'], bo=[stt['1']])


class ChotVaThucHien(Nen):
    def setUp(self):
        super().setUp()
        self.ma = self.phieu()['ma']
        self.chot = D.chot(self.cfg, self.ma, luc=2000)
        self.goi, self.gui = [], []

    @property
    def mxn(self):
        return D.ma_xac_nhan(D.doc_phieu(self.cfg, self.ma))

    def tin(self, nguoi='7197', chu=None, ts=2_500_000):
        return [{'sender_id': nguoi, 'sender_name': 'x', 'text': chu or f'xoá {self.mxn}', 'ts': ts}]

    def chay(self, tin, thu=False, luc=3000, hong=None):
        def goi_xoa(ma):  # giả script plugin: hỏi bộ kiểm như script thật rồi "xoá"
            self.trang_thai_luc_goi = D.doc_phieu(self.cfg, ma)['trang_thai']
            yc = D.kiem_xoa(self.cfg, ma, tin, luc)
            self.goi.append(yc)
            if hong:
                raise hong
            return {'group_id': yc['group_id'], 'ket_qua': [{'uid': u, 'ok': True, 'loi': None} for u in yc['uids']]}

        def gui(chu):
            self.gui.append(chu)
            return True
        return D.thuc_hien(self.cfg, self.ma, tin, goi_xoa, gui, thu=thu, luc=luc)

    def test_chot_in_cau_xac_nhan_co_dau_danh_sach(self):
        self.assertRegex(self.mxn, rf'^{self.ma}-[0-9a-f]{{4}}$')
        self.assertIn(f'xoá {self.mxn}', self.chot)

    def test_sua_phieu_da_chot_mo_lai_mot_buoc(self):
        """người vận hành  "Xóa Minh Bảo thôi. Hoa Tran giữ." sau khi đã chốt → sửa được ngay, không bắt huỷ rồi lập lại."""
        stt = {d['uid']: d['stt'] for d in D.doc_phieu(self.cfg, self.ma)['dong']}
        p = D.sua(self.cfg, self.ma, bo=[stt['14']], giu=[stt['10']])
        self.assertEqual(p['trang_thai'], 'nhap')
        self.assertNotIn('bam', p)
        self.assertEqual([d['uid'] for d in p['dong'] if d['cot'] == 'bo'], ['14'])
        D.chot(self.cfg, self.ma, luc=2100)
        self.assertEqual(D.doc_phieu(self.cfg, self.ma)['trang_thai'], 'chot')

    def test_huy_phieu(self):
        p = D.huy(self.cfg, self.ma, luc=2100)
        self.assertEqual(p['trang_thai'], 'huy')
        r = self.chay(self.tin())
        self.assertFalse(r['da_xoa'])
        self.assertEqual(self.goi, [])

    def test_huy_phieu_da_xoa_xong_thi_bao_khong_huy_duoc(self):
        self.chay(self.tin())
        with self.assertRaises(ValueError):
            D.huy(self.cfg, self.ma, luc=4000)

    def test_cong_tac_tat_thi_ban_chot_khong_co_cau_xac_nhan(self):
        self.cfg['bat'] = False
        chu = D.chot(self.cfg, self.phieu(ma_nhom='560')['ma'], luc=2000)
        self.assertNotIn('nhắn đúng', chu)
        self.assertIn('đang tắt', chu)
        self.assertIn('đang tắt', D.in_phieu(self.phieu(ma_nhom='561'), self.cfg))

    def test_chot_va_gui_tu_gui_vao_nhom(self):
        p = self.phieu(ma_nhom='556')
        gui = []
        chu, da_gui = D.chot_va_gui(self.cfg, p['ma'], 2000, lambda c: gui.append(c) or True)
        self.assertTrue(da_gui)
        self.assertEqual(gui, [chu])
        self.assertIn(D.ma_xac_nhan(D.doc_phieu(self.cfg, p['ma'])), chu)

    def test_xac_nhan_dung(self):
        p = D.doc_phieu(self.cfg, self.ma)
        for chu in (f'xoá {self.mxn}', f'@trợ lý Xóa {self.mxn.upper()} nhé', f'Xoá {self.mxn} ạ.', f'xóa {self.mxn} nha em'):
            self.assertTrue(D.da_xac_nhan(p, self.tin(chu=chu), self.cfg), chu)

    def test_xac_nhan_sai(self):
        p = D.doc_phieu(self.cfg, self.ma)
        self.assertFalse(D.da_xac_nhan(p, self.tin(nguoi='8888'), self.cfg), 'người khác')
        self.assertFalse(D.da_xac_nhan(p, self.tin(nguoi=TOI), self.cfg), 'chính trợ lý')
        self.assertFalse(D.da_xac_nhan(p, self.tin(ts=1_000_000), self.cfg), 'trước lúc chốt')
        self.assertFalse(D.da_xac_nhan(p, self.tin(ts=2_000_000 + 25 * 3_600_000), self.cfg), 'quá 24 giờ')
        self.assertFalse(D.da_xac_nhan(p, self.tin(chu='xoá ffff-0000'), self.cfg), 'sai mã')
        self.assertFalse(D.da_xac_nhan(p, self.tin(chu=f'xoá {self.ma}'), self.cfg), 'thiếu dấu danh sách')
        for chu in (f'đừng xoá {self.mxn}', f'Khoan, chưa xoá {self.mxn} nhé', f'không xoá {self.mxn}', f'xoá {self.mxn}x',
                    f'xoá {self.mxn} không?', f'chưa xoá {self.mxn}, để chị xem lại'):
            self.assertFalse(D.da_xac_nhan(p, self.tin(chu=chu), self.cfg), chu)

    def test_huy_sau_xac_nhan(self):
        p = D.doc_phieu(self.cfg, self.ma)
        tin = self.tin() + [{'sender_id': '8888', 'sender_name': 'y', 'text': f'huỷ {self.ma}', 'ts': 2_600_000}]
        self.assertFalse(D.da_xac_nhan(p, tin, self.cfg))

    def test_khong_xac_nhan_thi_khong_xoa(self):
        r = self.chay(self.tin(nguoi='8888'))
        self.assertFalse(r['da_xoa'])
        self.assertEqual(self.goi, [])

    def test_xoa_dung_danh_sach_bao_mot_lan_khong_xoa_lai(self):
        r = self.chay(self.tin())
        self.assertTrue(r['da_xoa'])
        self.assertTrue(r['da_gui'])
        self.assertEqual(self.goi, [{'group_id': NHOM, 'uids': ['10'], 'cam': sorted(['300', ANH, TOI, '1', '2', '301', '302'])}])
        self.assertEqual(len(self.gui), 1)
        self.assertEqual(D.doc_phieu(self.cfg, self.ma)['trang_thai'], 'xong')
        so = (Path(self.cfg['thu_muc']) / 'so-don-nhom.jsonl').read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(so), 1)
        r2 = self.chay(self.tin())
        self.assertFalse(r2['da_xoa'])
        self.assertEqual(len(self.goi), 1)

    def test_bang_lech_sau_chot_thi_tu_choi(self):
        f = Path(self.cfg['thu_muc']) / 'phieu' / f'{self.ma}.json'
        p = json.loads(f.read_text(encoding='utf-8'))
        for d in p['dong']:
            if d['uid'] == '14':
                d['cot'] = 'bo'
        f.write_text(json.dumps(p), encoding='utf-8')
        r = self.chay(self.tin())
        self.assertFalse(r['da_xoa'])
        self.assertEqual(self.goi, [])

    def test_giu_khong_goi_xoa(self):
        r = self.chay(self.tin(), thu=True)
        self.assertEqual(self.goi, [])
        self.assertEqual(r['se_xoa'], ['An Nguyễn'])
        self.assertEqual(D.doc_phieu(self.cfg, self.ma)['trang_thai'], 'chot')

    def test_qua_tran_khong_chot_duoc(self):
        self.cfg['tran_moi_phieu'] = 0
        with self.assertRaises(ValueError):
            D.chot(self.cfg, self.phieu(ma_nhom='558')['ma'], luc=2000)

    def test_khong_co_quyen_khong_chot(self):
        with self.assertRaises(ValueError):
            D.chot(self.cfg, self.phieu(ma_nhom='559', vai_tro='')['ma'], luc=2000)

    def test_sua_tay_phieu_bo_co_bao_ve_van_bi_chan_luc_thuc_hien(self):
        f = Path(self.cfg['thu_muc']) / 'phieu' / f'{self.ma}.json'
        p = json.loads(f.read_text(encoding='utf-8'))
        for d in p['dong']:
            if d['uid'] == '301':   # "Khoa Nguyễn" — bảo vệ theo tên; ai đó sửa tay tệp phiếu + băm lại
                d['cot'], d['bao_ve'] = 'bo', False
        p['bam'] = D._bam(p)
        f.write_text(json.dumps(p), encoding='utf-8')
        r = self.chay(self.tin(chu=f'xoá {D.ma_xac_nhan(p)}'))
        self.assertFalse(r['da_xoa'])
        self.assertEqual(self.goi, [])

    def test_qua_han_thi_khong_thuc_hien(self):
        r = self.chay(self.tin(), luc=2000 + 25 * 3600)
        self.assertFalse(r['da_xoa'])
        self.assertEqual(self.goi, [])

    def test_cong_tac_tat_thi_khong_xoa(self):
        self.cfg['bat'] = False
        r = self.chay(self.tin())
        self.assertFalse(r['da_xoa'])
        self.assertIn('tắt', r['ly_do'])
        self.assertEqual(self.goi, [])

    def test_phieu_moi_cung_nhom_huy_phieu_cu(self):
        p2 = self.phieu(luc=2100)
        D.chot(self.cfg, p2['ma'], luc=2200)
        self.assertEqual(D.doc_phieu(self.cfg, self.ma)['trang_thai'], 'huy')
        r = self.chay(self.tin())
        self.assertFalse(r['da_xoa'])
        self.assertEqual(self.goi, [])

    def test_kiem_xoa_chi_nhan_phieu_dang_xoa(self):
        with self.assertRaises(ValueError):   # gọi thẳng bộ kiểm khi phiếu mới "chốt" (bỏ qua thuc-hien) → từ chối
            D.kiem_xoa(self.cfg, self.ma, self.tin(), 3000)

    def test_dang_xoa_luc_goi_va_khoa_chay_doi(self):
        r = self.chay(self.tin())
        self.assertEqual(self.trang_thai_luc_goi, 'dang_xoa')
        self.assertTrue(r['da_xoa'])
        p = self.phieu(ma_nhom='557')
        D.chot(self.cfg, p['ma'], luc=2000)
        (Path(self.cfg['thu_muc']) / 'phieu' / f"{p['ma']}.khoa").write_text('x')
        self.ma = p['ma']
        goi_truoc = len(self.goi)
        r2 = self.chay(self.tin())
        self.assertFalse(r2['da_xoa'])
        self.assertEqual(len(self.goi), goi_truoc)

    def test_loi_giua_chung_ghi_so_chua_ro_va_bao(self):
        r = self.chay(self.tin(), hong=TimeoutError('hết giờ'))
        self.assertFalse(r['da_xoa'])
        self.assertEqual(D.doc_phieu(self.cfg, self.ma)['trang_thai'], 'loi')
        self.assertEqual(len(self.gui), 1)
        self.assertIn('chưa rõ', self.gui[0])
        so = [json.loads(x) for x in (Path(self.cfg['thu_muc']) / 'so-don-nhom.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual([x['ket_qua'] for x in so], ['khong_ro'])
        r2 = self.chay(self.tin())
        self.assertFalse(r2['da_xoa'])


class LenhTrucTiep(Nen):
    """"khi nhận lệnh là làm ngay" — lệnh đích danh của người trong NhomNhanSu là xoá luôn, không gõ mã (chọn
    "Bật, xoá ngay"). Chốt: tin MỚI NHẤT nhắc tên phải là lệnh cho ra, không có chữ giữ / không; tên khớp đúng một thành viên."""
    NOW = 10_000_000  # giây

    def setUp(self):
        super().setUp()
        self.cfg['han_lenh_phut'] = 15
        self.tv += [{'uid': '20', 'ten': 'Minh Bảo', 'vai_tro': ''}, {'uid': '21', 'ten': 'Hoa Tran', 'vai_tro': ''},
                    {'uid': '22', 'ten': 'Hồng Nhung', 'vai_tro': ''}, {'uid': '23', 'ten': 'Hồng Nhung', 'vai_tro': ''}]
        self.goi, self.gui = [], []

    def m(self, chu, phut_truoc=1, nguoi=ANH):
        return {'sender_id': nguoi, 'sender_name': 'An Đỗ', 'text': chu, 'ts': int((self.NOW - phut_truoc * 60) * 1000)}

    def ra(self, ten, tin, vai_tro='phó nhóm', tin_luc_kiem=None):
        def goi_xoa(ma):
            yc = D.kiem_xoa(self.cfg, ma, tin if tin_luc_kiem is None else tin_luc_kiem, self.NOW + 5)
            self.goi.append(yc)
            return {'group_id': yc['group_id'], 'ket_qua': [{'uid': u, 'ok': True, 'loi': None} for u in yc['uids']]}
        return D.ra_nhom(self.cfg, {'ma': NHOM, 'ten': 'Dự Án B', 'vai_tro': vai_tro}, self.tv, ten, tin, goi_xoa,
                         lambda c: self.gui.append(c) or True, luc=self.NOW)

    def test_cho_ra_doc_dung_tung_ve_cau(self):
        T = lambda chu, ten: D.cho_ra(chu, ten, self.cfg)  # noqa: E731
        self.assertTrue(T('Xóa Minh Bảo thôi. Hoa Tran giữ.', 'Minh Bảo'))
        self.assertFalse(T('Xóa Minh Bảo thôi. Hoa Tran giữ.', 'Hoa Tran'))
        self.assertTrue(T('em thử cho Minh Bảo ra khỏi nhóm thử', 'Minh Bảo'))
        self.assertTrue(T('@trợ lý cho Minh Bảo và Hoa Tran ra khỏi nhóm Dự án B', 'Hoa Tran'))
        self.assertTrue(T('xoa minh bao', 'Minh Bảo'))
        for chu in ('đừng xoá Minh Bảo', 'không cho Minh Bảo ra', 'Minh Bảo là ai vậy', 'xuất ra danh sách Minh Bảo',
                    'xoá Minh Bảo, à thôi giữ Minh Bảo', 'khoan xoá Minh Bảo'):
            self.assertFalse(T(chu, 'Minh Bảo'), chu)
        self.assertIsNone(T('giữ hai người đó lại trong nhóm', 'Minh Bảo'))
        self.assertIsNone(T('Hủy bd9b', 'Minh Bảo'))

    def test_lenh_dung_thi_xoa_ngay_mot_tin_bao(self):
        r = self.ra(['Minh Bảo'], [self.m('em cho Minh Bảo ra khỏi nhóm Dự án B')])
        self.assertTrue(r['da_xoa'], r)
        self.assertEqual([y['uids'] for y in self.goi], [['20']])
        self.assertEqual(len(self.gui), 1)
        self.assertIn('Minh Bảo', self.gui[0])
        p = [x for x in D._cac_phieu(self.cfg)][0]
        self.assertEqual((p['nguon'], p['trang_thai']), ('lenh', 'xong'))

    def test_chi_xoa_nguoi_duoc_neu_ten(self):
        tin = [self.m('em thử cho Hoa Tran ra khỏi nhóm a coi', 10), self.m('Xóa Minh Bảo thôi. Hoa Tran giữ.', 2)]
        with self.assertRaises(ValueError) as e:
            self.ra(['Hoa Tran'], tin)
        self.assertIn('Hoa Tran', str(e.exception))
        self.assertEqual(self.goi, [])
        self.assertTrue(self.ra(['Minh Bảo'], tin)['da_xoa'])
        self.assertEqual([y['uids'] for y in self.goi], [['20']])

    def test_sau_lenh_co_tin_giu_lai_thi_khong_xoa(self):
        tin = [self.m('cho Minh Bảo ra khỏi nhóm', 5), self.m('giữ hai người đó lại trong nhóm', 1)]
        with self.assertRaises(ValueError):
            self.ra(['Minh Bảo'], tin)
        self.assertEqual(self.goi, [])

    def test_khong_co_lenh_hoac_lenh_cu_hoac_cua_tro_ly_thi_khong_xoa(self):
        for tin in ([], [self.m('cho Minh Bảo ra khỏi nhóm', 30)], [self.m('cho Minh Bảo ra khỏi nhóm', 1, nguoi=TOI)]):
            with self.assertRaises(ValueError):
                self.ra(['Minh Bảo'], tin)
        self.assertEqual(self.goi, [])

    def test_ten_trung_hoac_khong_co_thi_hoi_lai(self):
        for ten in ('Hồng Nhung', 'Đăng Văn Lạ'):
            with self.assertRaises(ValueError):
                self.ra([ten], [self.m(f'cho {ten} ra khỏi nhóm')])
        self.assertEqual(self.goi, [])

    def test_nguoi_bao_ve_khong_pho_cong_tac_tat_thi_khong_xoa(self):
        with self.assertRaises(ValueError):
            self.ra(['Khoa Nguyễn'], [self.m('cho Khoa Nguyễn ra khỏi nhóm')])
        with self.assertRaises(ValueError):
            self.ra(['Minh Bảo'], [self.m('cho Minh Bảo ra khỏi nhóm')], vai_tro='')
        self.cfg['bat'] = False
        with self.assertRaises(ValueError) as e:
            self.ra(['Minh Bảo'], [self.m('cho Minh Bảo ra khỏi nhóm')])
        self.assertIn('tắt', str(e.exception))
        self.assertEqual(self.goi, [])

    def test_bo_kiem_doc_lai_tin_co_tin_giu_chen_vao_thi_tu_choi(self):
        lenh = self.m('cho Minh Bảo ra khỏi nhóm', 2)
        r = self.ra(['Minh Bảo'], [lenh], tin_luc_kiem=[lenh, self.m('khoan, giữ Minh Bảo', 0)])
        self.assertFalse(r['da_xoa'])
        self.assertEqual(self.goi, [])
        self.assertIn('không xoá', r['ly_do'])
        self.assertEqual(self.gui, [], 'bộ kiểm từ chối = chưa xoá ai, không báo nhóm "kết quả chưa rõ"')
        self.assertEqual([x['trang_thai'] for x in D._cac_phieu(self.cfg)], ['huy'])


class YeuCau(Nen):
    def test_chi_tin_tag_tro_ly_co_chu_don_dung_dau(self):
        tin = [
            {'sender_id': 'A', 'sender_name': 'Ly', 'text': '@trợ lý dọn nhóm nhóm mẫu giúp chị', 'ts': 1},
            {'sender_id': 'B', 'sender_name': 'Duyên', 'text': '@trợ lý chị ơi đơn nghỉ phép em gửi rồi', 'ts': 2},
            {'sender_id': 'C', 'sender_name': 'Hà', 'text': 'chiều nay dọn kho nhé', 'ts': 3},
            {'sender_id': TOI, 'sender_name': 'trợ lý', 'text': '@trợ lý dọn', 'ts': 4},
        ]
        r = D.nguoi_yeu_cau(self.cfg, tin)
        self.assertEqual((r['uid'], r['tin']), ('A', '@trợ lý dọn nhóm nhóm mẫu giúp chị'))

    def test_khong_co_yeu_cau(self):
        self.assertIsNone(D.nguoi_yeu_cau(self.cfg, [{'sender_id': 'B', 'sender_name': 'D', 'text': '@trợ lý đơn nghỉ', 'ts': 1}]))


class TenGoiKhac(Nen):
    """Tài khoản trợ lý đổi tên (ten_tai_khoan = tên mới) — người còn tag / gõ tên cũ (ten_goi) vẫn phải được nhận ở cả ba chỗ đọc tag."""
    def setUp(self):
        super().setUp()
        self.cfg['ten_tai_khoan'] = 'Tên Mới'
        self.cfg['ten_goi'] = ['Tên Mới', 'Tên Cũ']
        self.ma = self.phieu()['ma']
        D.chot(self.cfg, self.ma, luc=2000)
        self.mxn = D.ma_xac_nhan(D.doc_phieu(self.cfg, self.ma))

    def tin(self, chu):
        return [{'sender_id': '7197', 'sender_name': 'x', 'text': chu, 'ts': 2_500_000}]

    def test_yeu_cau_tag_ten_cu_hay_ten_moi_deu_nhan(self):
        for tag in ('@Tên Cũ', '@Tên Mới'):
            r = D.nguoi_yeu_cau(self.cfg, [{'sender_id': 'A', 'sender_name': 'Ly', 'text': f'{tag} dọn nhóm nhóm mẫu', 'ts': 1}])
            self.assertEqual(r and r['uid'], 'A', tag)

    def test_xac_nhan_co_tag_ten_cu(self):
        p = D.doc_phieu(self.cfg, self.ma)
        self.assertTrue(D.da_xac_nhan(p, self.tin(f'@Tên Cũ xoá {self.mxn}'), self.cfg))

    def test_tag_ten_cu_khong_tinh_la_nhac_thanh_vien(self):
        self.assertIsNone(D.cho_ra('@Tên Cũ xoá Minh Bảo', 'Tên Cũ', self.cfg))
        self.assertTrue(D.cho_ra('@Tên Cũ xoá Minh Bảo', 'Minh Bảo', self.cfg))

    def test_khong_khai_ten_goi_chi_nhan_ten_tai_khoan(self):
        del self.cfg['ten_goi']
        self.assertIsNone(D.nguoi_yeu_cau(self.cfg, [{'sender_id': 'A', 'sender_name': 'Ly', 'text': '@Tên Cũ dọn nhóm', 'ts': 1}]))


class CauHinh(unittest.TestCase):
    def test_chi_tin_cau_hinh_root_khong_ai_ghi_duoc(self):
        N = SimpleNamespace
        self.assertTrue(D._cfg_tin_duoc(N(st_uid=0, st_mode=0o100644)))
        self.assertFalse(D._cfg_tin_duoc(N(st_uid=10000, st_mode=0o100644)))
        self.assertFalse(D._cfg_tin_duoc(N(st_uid=0, st_mode=0o100666)))
        self.assertFalse(D._cfg_tin_duoc(N(st_uid=0, st_mode=0o100664)))

    def test_cau_hinh_mau_thi_dung(self):
        """Cấu hình mẫu chưa điền thì phải dừng."""
        tot = {'tai_khoan': '900', 'nhom_yeu_cau': '777', 'thu_muc': '/x', 'quan_tri': '100'}
        self.assertIs(D.kiem_cfg(dict(tot)).get('quan_tri'), '100')
        for xau, chu in ((dict(tot, tai_khoan='<mã Zalo tài khoản trợ lý>'), 'tai_khoan'), (dict(tot, quan_tri='<mã>'), 'quan_tri')):
            with self.assertRaisesRegex(ValueError, chu):
                D.kiem_cfg(xau)
        mau = json.loads((Path(__file__).resolve().parent.parent / 'don-nhom.json.mau').read_text(encoding='utf-8'))
        with self.assertRaises(ValueError):
            D.kiem_cfg(mau)   # chép mẫu mà chưa điền thì không chạy


class QuyenTroLy(Nen):
    """nâng trợ lý lên phó mà phiếu vẫn báo "chưa là phó" — lần quét nhóm 6 giờ một lần, sự kiện
    add_admin / remove_admin sau lần quét cuối phải được tính."""
    def so(self, quet, su_kien):
        import sqlite3
        self._lan = getattr(self, '_lan', 0) + 1
        db = Path(self.tmp.name) / f'gs{self._lan}'
        db.mkdir()
        c = sqlite3.connect(db / 'giam_sat_nhom.db')
        c.execute('CREATE TABLE lan_quet (luc, group_id, ten, so_thanh_vien, la_pho, la_truong, cho_duyet, loi)')
        c.execute('CREATE TABLE su_kien (id INTEGER PRIMARY KEY, group_id, loai, act, nguoi_lam, nguoi_bi, so_cho_duyet, ts, ghi_luc)')
        for luc, pho, truong in quet:
            c.execute('INSERT INTO lan_quet VALUES (?,?,?,?,?,?,0,NULL)', (luc, NHOM, 'Kho', 10, pho, truong))
        for ts, loai, ids in su_kien:
            c.execute('INSERT INTO su_kien (group_id, loai, act, nguoi_lam, nguoi_bi, ts) VALUES (?,?,?,?,?,?)',
                      (NHOM, loai, loai, ANH, json.dumps([{'id': i, 'ten': 'x'} for i in ids]), ts))
        c.commit(); c.close()
        g = Path(self.tmp.name) / 'giam-sat.json'
        g.write_text(json.dumps({'thu_muc': str(db)}), encoding='utf-8')
        self.cfg['giam_sat'] = str(g)

    def test_quet_chua_pho_su_kien_add_admin_sau_quet_la_co_quyen(self):
        self.so([(1000, 0, 0)], [(2000, 'add_admin', [TOI])])
        self.assertTrue(D.quyen_tro_ly(self.cfg, NHOM))

    def test_su_kien_truoc_lan_quet_cuoi_khong_tinh(self):
        self.so([(1000, 0, 0), (3000, 0, 0)], [(2000, 'add_admin', [TOI])])
        self.assertFalse(D.quyen_tro_ly(self.cfg, NHOM))

    def test_remove_admin_sau_quet_la_mat_quyen_va_su_kien_moi_nhat_thang(self):
        self.so([(1000, 1, 0)], [(2000, 'remove_admin', [TOI])])
        self.assertFalse(D.quyen_tro_ly(self.cfg, NHOM))
        self.so([(1000, 0, 0)], [(2000, 'remove_admin', [TOI]), (2500, 'add_admin', [TOI])])
        self.assertTrue(D.quyen_tro_ly(self.cfg, NHOM))

    def test_su_kien_nguoi_khac_khong_tinh_truong_nhom_luon_co_quyen(self):
        self.so([(1000, 0, 0)], [(2000, 'add_admin', ['2'])])
        self.assertFalse(D.quyen_tro_ly(self.cfg, NHOM))
        self.so([(1000, 0, 1)], [(2000, 'remove_admin', [TOI])])
        self.assertTrue(D.quyen_tro_ly(self.cfg, NHOM))

    def test_lam_moi_quyen_phieu_nhap_va_chot_duoc(self):
        p = self.phieu(vai_tro='')
        self.assertFalse(p['co_quyen'])
        self.so([(1000, 0, 0)], [(2000, 'add_admin', [TOI])])
        self.assertTrue(D.lam_moi_quyen(self.cfg, p['ma'])['co_quyen'])
        self.assertTrue(D.doc_phieu(self.cfg, p['ma'])['co_quyen'], 'phải ghi lại vào phiếu')
        D.sua(self.cfg, p['ma'], [], [])
        D.chot(self.cfg, p['ma'], 2000)  # không còn lỗi "chưa là trưởng / phó"


if __name__ == '__main__':
    unittest.main(verbosity=1)
