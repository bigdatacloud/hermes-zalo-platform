#!/usr/bin/env python3
"""Danh sách nhóm Zalo mà tài khoản trợ lý đang ở — đọc kết quả quét của plugin Zalo (giám sát nhóm, B1), CHỈ ĐỌC tệp, không mở kết nối Zalo.

Nguồn (không ghi cứng nơi dùng):
  --giam-sat  tệp cấu hình giám sát (mặc định $ZALO_GIAM_SAT_FILE, rồi /opt/data/plugins/zalo-user/giam-sat.json) → `thu_muc` chứa
              nhom-quet.json + hieu-luc.json, `loai_tru` (nhóm riêng tư), `loai_tru_profile` (trợ lý ngoài phạm vi), `so_thanh_vien_toi_thieu`.
  --config    config.yaml của Hermes (mặc định $HERMES_ROOT_CONFIG, rồi /opt/data/config.yaml) → gateway.profile_routes (nhóm nào đã có trợ lý).
Luôn bỏ: nhóm trong loai_tru, nhóm route sang trợ lý ngoài phạm vi, nhóm đã rời, nhóm ít hơn số người tối thiểu.
Không in tên trợ lý / profile — chỉ "có trợ lý" / "chưa gắn".
Chạy:  python3 danh_sach_nhom.py [--tim <chữ trong tên>] [--thanh-vien] [--json]
        --thanh-vien: tên người trong nhóm (đọc sổ giám sát giam_sat_nhom.db, chỉ đọc; không in mã người).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from pathlib import Path


class ChuaCoDuLieu(Exception):
    pass


def _bo_dau(s: str) -> str:
    s = unicodedata.normalize('NFD', str(s or '')).replace('đ', 'd').replace('Đ', 'D')
    return ''.join(c for c in s if unicodedata.category(c) != 'Mn').casefold()


def _doc_json(p: Path, ten: str):
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise ChuaCoDuLieu(f'chưa có {ten} ({p}) — plugin Zalo chưa quét nhóm hoặc chưa bật giám sát')


def _routes(config: str) -> dict:
    import yaml
    raw = yaml.safe_load(Path(config).read_text(encoding='utf-8')) or {}
    ra = {}
    for r in (raw.get('gateway') or {}).get('profile_routes') or []:
        if isinstance(r, dict) and str(r.get('platform', '')).lower() == 'zalo-user' and r.get('chat_id'):
            ra[str(r['chat_id'])] = str(r.get('profile') or '')
    return ra


def danh_sach(giam_sat: str, config: str, tim: str | None = None) -> list[dict]:
    cfg = _doc_json(Path(giam_sat), 'cấu hình giám sát nhóm')
    thu_muc = Path(cfg['thu_muc'])
    nhom = (_doc_json(thu_muc / 'nhom-quet.json', 'kết quả quét nhóm') or {}).get('nhom') or {}
    try:
        dang_gs = set(map(str, (_doc_json(thu_muc / 'hieu-luc.json', 'tập giám sát') or {}).get('giam_sat') or []))
    except ChuaCoDuLieu:
        dang_gs = set()
    loai = set(map(str, cfg.get('loai_tru') or {}))
    loai_p = set(cfg.get('loai_tru_profile') or [])
    toi_thieu = int(cfg.get('so_thanh_vien_toi_thieu') or 0)
    routes = _routes(config)
    can = _bo_dau(tim) if tim else None
    ra = []
    for ma, n in nhom.items():
        ma = str(ma)
        so = n.get('so_thanh_vien') or 0
        if ma in loai or routes.get(ma) in loai_p or n.get('roi_nhom') or so < toi_thieu:
            continue
        ten = str(n.get('ten') or '').strip() or '(không tên)'
        if can and can not in _bo_dau(ten):
            continue
        ra.append({'ma': ma, 'ten': ten, 'so_thanh_vien': so, 'tro_ly': 'có trợ lý' if ma in routes else 'chưa gắn',
                   'giam_sat': ma in dang_gs, 'vai_tro': 'trưởng nhóm' if n.get('la_truong') else ('phó nhóm' if n.get('la_pho') else '')})
    ra.sort(key=lambda x: _bo_dau(x['ten']))
    return ra


VAI_TRO = {'truong': 'trưởng nhóm', 'pho': 'phó nhóm'}
THU_TU_VAI = {'trưởng nhóm': 0, 'phó nhóm': 1}


def thanh_vien(giam_sat: str, config: str, tim: str | None = None) -> list[dict]:
    """Thành viên HIỆN TẠI (chưa rời) của các nhóm trong danh sách (cùng bộ lọc với danh_sach — nhóm riêng tư không bao giờ lộ), đọc từ
    sổ giám sát `giam_sat_nhom.db` (bảng thanh_vien, chế độ chỉ đọc). Nhóm chưa được quét người → thanh_vien None."""
    import sqlite3
    ds = danh_sach(giam_sat, config, tim)
    cfg = _doc_json(Path(giam_sat), 'cấu hình giám sát nhóm')
    db = Path(cfg['thu_muc']) / 'giam_sat_nhom.db'
    theo_nhom: dict[str, list] = {}
    if db.exists():
        c = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
        try:
            for gid, ten, vai in c.execute('SELECT group_id, ten, vai_tro FROM thanh_vien WHERE ra_luc IS NULL'):
                theo_nhom.setdefault(str(gid), []).append({'ten': str(ten or '').strip() or '(không tên)', 'vai_tro': VAI_TRO.get(vai, '')})
        finally:
            c.close()
    for n in ds:
        tv = theo_nhom.get(n['ma'])
        n['thanh_vien'] = sorted(tv, key=lambda x: (THU_TU_VAI.get(x['vai_tro'], 2), _bo_dau(x['ten']))) if tv else None
    return ds


def in_thanh_vien(ds: list[dict]) -> str:
    khoi = []
    for n in ds:
        tv = n.get('thanh_vien')
        if not tv:
            khoi.append(f'{n["ten"]} — {n["so_thanh_vien"]} người — chưa quét danh sách người (lượt quét sau sẽ có)')
            continue
        dong = [f'{n["ten"]} — {len(tv)} người:']
        dong += [f'{i}. {x["ten"]}' + (f' ({x["vai_tro"]})' if x['vai_tro'] else '') for i, x in enumerate(tv, 1)]
        khoi.append('\n'.join(dong))
    return '\n\n'.join(khoi) if khoi else 'Không có nhóm nào khớp.'


def in_bang(ds: list[dict]) -> str:
    dong = [f'Tài khoản đang ở {len(ds)} nhóm (đã bỏ nhóm riêng tư, nhóm quá ít người, nhóm đã rời):']
    for i, n in enumerate(ds, 1):
        phan = [f'{i}. {n["ten"]}', f'{n["so_thanh_vien"]} người', n['tro_ly']]
        if n['giam_sat']:
            phan.append('đang giám sát')
        if n['vai_tro']:
            phan.append(n['vai_tro'])
        dong.append(' — '.join(phan))
    return '\n'.join(dong)


def xuat_excel(ds: list[dict], ra: str, khuon_dir: str, ten_tk: str = 'trợ lý', ho_so: str | None = None) -> dict:
    """MỘT sheet ("gom làm 1 sheet là đủ") qua khuôn Excel gọn dùng chung (khuon_excel.py ở ``khuon_dir``): cột vai trò
    có bộ lọc nên không cần sheet riêng cho nhóm phó. Trả báo cáo vị trí của khuôn."""
    sys.path.insert(0, khuon_dir)
    os.environ.setdefault('KHUON_EXCEL_KHONG_NUMPY', '1')
    import khuon_excel as K
    so_pho = sum(1 for n in ds if n['vai_tro'])
    from datetime import datetime, timedelta, timezone
    tg = datetime.now(timezone(timedelta(hours=7))).strftime('%H:%M %d/%m/%Y')   # giờ Việt Nam (container chạy UTC)
    spec = {'sheets': [{
        'ten': 'Nhóm Zalo',
        'tieu_de': f'NHÓM ZALO {ten_tk.upper()} ĐANG Ở — {so_pho} / {len(ds)} nhóm {ten_tk} là phó nhóm — lấy số {tg}',
        'co_dinh_cot': 2,
        'cot': [{'ten': 'STT', 'kieu': 'so_nguyen', 'can': 'giua'}, {'ten': 'Tên nhóm Zalo'}, {'ten': 'Số người', 'kieu': 'so_nguyen'},
                {'ten': 'Trợ lý', 'can': 'giua'}, {'ten': 'Giám sát', 'can': 'giua'}, {'ten': f'Vai trò {ten_tk}', 'can': 'giua'}],
        'dong': [[i, n['ten'], n['so_thanh_vien'], n['tro_ly'], 'đang giám sát' if n['giam_sat'] else 'không',
                  (n['vai_tro'] or 'thành viên').capitalize()] for i, n in enumerate(ds, 1)],
        'ghi_chu': ['Trợ lý "chưa gắn": chưa trợ lý nào trả lời trong nhóm, trợ lý không gửi tin vào nhóm. "Đang giám sát": máy chủ ghi lặng tin + danh sách người.',
                    f'Vai trò "Phó nhóm": {ten_tk} có quyền quản trị nhóm. Lọc cột Vai trò để xem riêng nhóm phó.',
                    'Đã bỏ nhóm riêng tư, nhóm quá ít người, nhóm đã rời.'],
    }]}
    cau_hinh = K.nap_cau_hinh(ho_so) if ho_so and Path(ho_so).exists() else None   # hồ sơ thương hiệu của nơi dùng (màu, phông)
    return K.luu(spec, ra, cau_hinh) if cau_hinh is not None else K.luu(spec, ra)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--giam-sat', default=os.environ.get('ZALO_GIAM_SAT_FILE') or '/opt/data/plugins/zalo-user/giam-sat.json')
    ap.add_argument('--config', default=os.environ.get('HERMES_ROOT_CONFIG') or '/opt/data/config.yaml')
    ap.add_argument('--tim')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--thanh-vien', action='store_true', help='in danh sách người của từng nhóm (dùng kèm --tim để xem một nhóm)')
    ap.add_argument('--excel', help='ghi danh sách nhóm ra MỘT sheet Excel (khuôn Excel gọn) tại đường này')
    ap.add_argument('--khuon-excel', default=os.environ.get('KHUON_EXCEL_DIR') or '/opt/data/tools/khuon-excel')
    ap.add_argument('--ho-so-excel', default=os.environ.get('KHUON_EXCEL_PROFILE'), help='hồ sơ thương hiệu cho khuôn Excel (tuỳ chọn)')
    ap.add_argument('--ten-tai-khoan', default=os.environ.get('ZALO_TEN_TAI_KHOAN') or 'trợ lý', help='tên hiển thị của tài khoản Zalo')
    a = ap.parse_args(argv)
    try:
        ds = (thanh_vien if a.thanh_vien else danh_sach)(a.giam_sat, a.config, a.tim)
    except ChuaCoDuLieu as e:
        print(f'CHƯA CÓ DỮ LIỆU: {e}', file=sys.stderr)
        return 2
    if a.excel:
        xuat_excel(ds, a.excel, a.khuon_excel, a.ten_tai_khoan, a.ho_so_excel)
        print(a.excel)
        return 0
    print(json.dumps(ds, ensure_ascii=False) if a.json else (in_thanh_vien(ds) if a.thanh_vien else in_bang(ds)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
