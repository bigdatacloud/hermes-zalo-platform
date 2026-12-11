#!/usr/bin/env python3
"""Dọn thành viên nhóm Zalo theo yêu cầu nhóm quản trị.

Lệnh (chạy trong container, uid Hermes):
  lap --nhom "<tên nhóm>"            lập phiếu giữ / bỏ / chưa rõ (sổ giám sát chỉ đọc); người yêu cầu = tin gần nhất trong nhóm
                                    yêu cầu có tag trợ lý + chữ "dọn" (đúng dấu), trong 60 phút
  xem --ma <mã>                     in phiếu (không in mã Zalo)
  sua --ma <mã> [--bo 3,5] [--giu 7] chuyển người giữa các cột theo trả lời của người yêu cầu (không chuyển người được bảo vệ sang "bỏ")
  chot --ma <mã>                    đóng băng danh sách bỏ (băm), TỰ gửi bản chốt + câu xác nhận "xoá <mã>-<dấu>" vào nhóm yêu cầu
  thuc-hien --ma <mã> [--thu]       kiểm mọi chốt → đặt "đang xoá" → gọi script xoá của plugin (script hỏi lại `kiem-xoa`) → ghi sổ,
                                    TỰ gửi kết quả vào nhóm yêu cầu; --thu = chỉ in sẽ xoá ai
  kiem-xoa --ma <mã>                bộ kiểm cho script xoá của plugin: in JSON danh sách đã duyệt, chỉ khi phiếu đang ở bước "đang xoá"
  ra-nhom --nhom "<tên>" --nguoi "<tên>[, <tên>]"  LỆNH TRỰC TIẾP (nhận lệnh là làm ngay): tin mới nhất nhắc tên
                                    trong nhóm yêu cầu (15 phút) phải là lệnh cho ra → phiếu "lệnh" → xoá ngay, báo nhóm; không cần mã
  huy --ma <mã>                     người yêu cầu nhắn "huỷ <mã>" → phiếu không xoá được nữa
Không phụ thuộc hệ thống ngoài (danh bạ nhân sự…): người được bảo vệ → GIỮ, mọi người khác → CHƯA RÕ, người yêu cầu
quyết từng người.
Mọi đặc thù ở don-nhom.json cạnh skill (root, chỉ đọc). $DON_NHOM_CFG chỉ được dùng khi tệp đó cũng do root sở hữu, không ai khác ghi được.
Mô hình chỉ gọi lệnh; mọi chốt an toàn nằm ở đây.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

VN = timezone(timedelta(hours=7))
COT_TEN = {'giu': 'GIỮ', 'bo': 'BỎ', 'chua_ro': 'CHƯA RÕ'}
TRANG_THAI_DONG = {'xong': 'đã thực hiện trước đó', 'huy': 'đã huỷ', 'loi': 'đã lỗi lúc xoá (kết quả chưa rõ) — lập phiếu mới',
                   'dang_xoa': 'đang có một lượt xoá khác', 'nhap': 'chưa chốt'}
# Chữ lễ phép được phép đứng sau câu xác nhận (đã bỏ dấu). Chữ khác ("khong", "chua"…) → không tính là xác nhận.
LE_PHEP = {'nhe', 'nha', 'nhen', 'nghe', 'a', 'em', 'di', 'luon', 'giup', 'gium', 'chi', 'anh', 'voi', 'ok', 'nhe em', 'nha em'}
TAT = '⚠ Tính năng xoá đang tắt (công tắc "bat" trong cấu hình) — danh sách đã lưu, chưa xoá được ai.'
# Lệnh trực tiếp "cho X ra khỏi nhóm" (nhận lệnh là làm ngay). Chữ hành động / chữ ngăn — giữ dấu; bản không dấu chỉ tính
# khi người gõ không dấu cả chữ đó ("xoa", "giu"), để "bộ", "đúng" không bị hiểu nhầm.
HANH_DONG = {'xoá', 'xóa', 'kick', 'loại', 'đuổi', 'bỏ'}
HANH_DONG_KHONG_DAU = {'xoa', 'kick', 'loai', 'duoi'}
NGAN = {'không', 'đừng', 'chưa', 'giữ', 'khoan', 'huỷ', 'hủy'}
NGAN_KHONG_DAU = {'khong', 'dung', 'chua', 'giu', 'khoan', 'huy'}


# ------------------------------------------------------------------ thuần

def bo_dau(s: str) -> str:
    s = unicodedata.normalize('NFD', str(s or '')).replace('đ', 'd').replace('Đ', 'D')
    return ''.join(c for c in s if unicodedata.category(c) != 'Mn').casefold()


def tu(s: str) -> set[str]:
    return {t for t in re.split(r'[^0-9a-z]+', bo_dau(s)) if t}


def _bao_ve(d: dict, cfg: dict) -> str | None:
    uid = str(d['uid'])
    if d.get('vai_tro') == 'truong':
        return 'trưởng nhóm'
    if d.get('vai_tro') == 'pho':
        return 'phó nhóm'
    if uid == str(cfg['tai_khoan']):
        return 'tài khoản trợ lý'
    if cfg.get('quan_tri') and uid == str(cfg['quan_tri']):
        return str(cfg.get('ten_quan_tri') or 'người quản trị')
    if uid in {str(x) for x in cfg.get('bao_ve_ma') or []}:
        return 'danh sách bảo vệ'
    t = tu(d.get('ten'))
    for ten in cfg.get('bao_ve_ten') or []:
        if tu(ten) and tu(ten) <= t:
            return 'danh sách bảo vệ (theo tên)'
    return None


def phan_cot(thanh_vien: list[dict], cfg: dict) -> dict:
    """{giu, bo, chua_ro}: mỗi dòng {uid, ten, vai_tro, ly_do, bao_ve}. Người được bảo vệ → "giu"; mọi người khác → "chua_ro". Máy KHÔNG
    tự đề xuất bỏ ai và không đối chiếu hệ thống ngoài: người yêu cầu quyết từng người."""
    ra = {'giu': [], 'bo': [], 'chua_ro': []}
    for d in thanh_vien:
        dong = {'uid': str(d['uid']), 'ten': d.get('ten') or '', 'vai_tro': d.get('vai_tro') or '', 'bao_ve': False}
        bv = _bao_ve(d, cfg)
        if bv:
            ra['giu'].append(dict(dong, ly_do=bv, bao_ve=True))
        else:
            ra['chua_ro'].append(dict(dong, ly_do='chưa xác định — người yêu cầu quyết giữ / bỏ'))
    return ra


# ------------------------------------------------------------------ phiếu

def _duong_phieu(cfg: dict, ma: str, duoi: str = '.json') -> Path:
    if not re.fullmatch(r'[0-9a-f]{4}', ma or ''):
        raise ValueError(f'mã phiếu sai dạng: {ma!r}')
    return Path(cfg['thu_muc']) / 'phieu' / f'{ma}{duoi}'


def ghi_phieu(cfg: dict, p: dict) -> None:
    f = _duong_phieu(cfg, p['ma'])
    f.parent.mkdir(parents=True, exist_ok=True)
    tam = f.with_suffix('.tam')
    tam.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tam, f)


def doc_phieu(cfg: dict, ma: str) -> dict:
    f = _duong_phieu(cfg, ma)
    if not f.exists():
        raise ValueError(f'không có phiếu {ma}')
    return json.loads(f.read_text(encoding='utf-8'))


def tao_phieu(cfg: dict, nhom: dict, thanh_vien: list[dict], nguoi_yeu_cau: dict, luc: float) -> dict:
    cot = phan_cot(thanh_vien, cfg)
    dong = []
    for k in ('bo', 'chua_ro', 'giu'):
        for d in cot[k]:
            dong.append(dict(d, cot=k))
    for i, d in enumerate(dong, 1):
        d['stt'] = i
    while True:
        ma = secrets.token_hex(2)
        if not _duong_phieu(cfg, ma).exists():
            break
    p = {'ma': ma, 'nhom': {'ma': str(nhom['ma']), 'ten': nhom['ten']}, 'co_quyen': bool(nhom.get('vai_tro')),
         'tro_ly': cfg.get('ten_tai_khoan') or 'trợ lý', 'nguoi_yeu_cau': nguoi_yeu_cau, 'tao_luc': luc, 'trang_thai': 'nhap', 'dong': dong}
    ghi_phieu(cfg, p)
    return p


def sua(cfg: dict, ma: str, bo: list[int] = (), giu: list[int] = ()) -> dict:
    """Phiếu đã chốt (chưa xoá) sửa được ngay: mở lại thành nháp (bỏ băm — câu xác nhận cũ hết giá trị), sửa xong chốt lại."""
    p = doc_phieu(cfg, ma)
    if p['trang_thai'] == 'chot':
        p['trang_thai'] = 'nhap'
        for k in ('bam', 'chot_luc'):
            p.pop(k, None)
    if p['trang_thai'] != 'nhap':
        raise ValueError(f"phiếu {ma} {TRANG_THAI_DONG.get(p['trang_thai'], p['trang_thai'])} — sửa thì lập phiếu mới")
    theo = {d['stt']: d for d in p['dong']}
    for s in list(bo) + list(giu):
        if s not in theo:
            raise ValueError(f'không có STT {s}')
    for s in bo:
        if theo[s]['bao_ve'] or _bao_ve(theo[s], cfg):
            raise ValueError(f"STT {s} ({theo[s]['ten']}) được bảo vệ ({theo[s]['ly_do']}) — không bỏ được")
    for s in bo:
        theo[s]['cot'], theo[s]['ly_do'] = 'bo', theo[s]['ly_do'] + ' · người yêu cầu xác định bỏ'
    for s in giu:
        theo[s]['cot'], theo[s]['ly_do'] = 'giu', theo[s]['ly_do'] + ' · người yêu cầu xác định giữ'
    ghi_phieu(cfg, p)
    return p


def _bam(p: dict) -> str:
    bo = sorted(d['uid'] for d in p['dong'] if d['cot'] == 'bo')
    return hashlib.sha256(json.dumps([p['nhom']['ma'], bo]).encode()).hexdigest()


def ma_xac_nhan(p: dict) -> str:
    """Mã người yêu cầu phải nhắn: <mã phiếu>-<4 ký tự đầu băm danh sách bỏ> — danh sách đổi thì mã xác nhận đổi."""
    return f"{p['ma']}-{(p.get('bam') or _bam(p))[:4]}"


def _cam(p: dict, cfg: dict) -> list[str]:
    cam = {d['uid'] for d in p['dong'] if d['bao_ve']} | {str(cfg['tai_khoan'])} | {str(x) for x in cfg.get('bao_ve_ma') or []}
    if cfg.get('quan_tri'):
        cam.add(str(cfg['quan_tri']))
    return sorted(cam)


def _cac_phieu(cfg: dict):
    thu_muc = Path(cfg['thu_muc']) / 'phieu'
    for f in sorted(thu_muc.glob('*.json')) if thu_muc.exists() else []:
        try:
            yield json.loads(f.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue


def chot(cfg: dict, ma: str, luc: float) -> str:
    """Đóng băng danh sách bỏ (băm), huỷ phiếu cũ đang chờ của cùng nhóm. Trả bản chốt kèm câu xác nhận người yêu cầu phải nhắn."""
    p = doc_phieu(cfg, ma)
    if p['trang_thai'] != 'nhap':
        raise ValueError(f"phiếu {ma} đã {p['trang_thai']}")
    if not p['co_quyen']:
        raise ValueError(f"{p.get('tro_ly') or 'trợ lý'} chưa là trưởng / phó nhóm này — cần nâng quyền trước khi xoá")
    bo = [d for d in p['dong'] if d['cot'] == 'bo']
    if not bo:
        raise ValueError('danh sách bỏ đang rỗng — không có gì để xoá')
    if len(bo) > int(cfg['tran_moi_phieu']):
        raise ValueError(f"{len(bo)} người, quá trần {cfg['tran_moi_phieu']} mỗi phiếu — chia nhỏ")
    if any(d['bao_ve'] or _bao_ve(d, cfg) for d in bo):
        raise ValueError('danh sách bỏ có người được bảo vệ')
    for cu in _cac_phieu(cfg):
        if cu['ma'] != ma and cu['nhom']['ma'] == p['nhom']['ma'] and cu['trang_thai'] == 'chot':
            cu.update(trang_thai='huy', huy_luc=luc, ly_do_huy=f'có phiếu mới {ma} cho cùng nhóm')
            ghi_phieu(cfg, cu)
    p.update(trang_thai='chot', chot_luc=luc, bam=_bam(p))
    ghi_phieu(cfg, p)
    yc = p.get('yeu_cau_tin')
    dau = (f"Chốt bỏ {len(bo)} người khỏi nhóm «{p['nhom']['ten']}»" + (f" (yêu cầu: «{yc[:120]}»)" if yc else '') + ':\n'
           + '\n'.join(f"- {d['ten']} — {d['ly_do']}" for d in bo))
    if not cfg.get('bat'):
        return dau + f"\n{TAT}"
    return (dau + f"\nAnh/chị {p['nguoi_yeu_cau']['ten']} đồng ý thì nhắn đúng: xoá {ma_xac_nhan(p)}"
            + f"\n(đổi ý: nhắn «huỷ {ma}»; hết hạn sau {cfg['han_xac_nhan_gio']} giờ)")


def huy(cfg: dict, ma: str, luc: float) -> dict:
    """Người yêu cầu nhắn "huỷ <mã>": phiếu nháp / đã chốt → huỷ (không xoá được nữa). Đang xoá / đã xoá / lỗi → báo, không đổi."""
    p = doc_phieu(cfg, ma)
    if p['trang_thai'] == 'huy':
        return p
    if p['trang_thai'] not in ('nhap', 'chot'):
        raise ValueError(f"phiếu {ma} {TRANG_THAI_DONG.get(p['trang_thai'], p['trang_thai'])} — không huỷ được")
    p.update(trang_thai='huy', huy_luc=luc, ly_do_huy='người yêu cầu huỷ')
    ghi_phieu(cfg, p)
    return p


def chot_va_gui(cfg: dict, ma: str, luc: float, gui) -> tuple[str, bool]:
    chu = chot(cfg, ma, luc)
    return chu, bool(gui(chu))


def _cac_ten_goi(cfg: dict) -> list[str]:
    """Tên mà tag ``@<tên>`` tính là gọi trợ lý: ``ten_tai_khoan`` (tên tài khoản Zalo đang hiện) + ``ten_goi`` (tuỳ chọn — tên cũ người ta
    còn tag / gõ sau khi tài khoản đổi tên). Dài trước để ``@<tên dài>`` không bị cắt dở bởi tên ngắn là tiền tố của nó."""
    ds = [str(x).strip() for x in [cfg.get('ten_tai_khoan') or ''] + list(cfg.get('ten_goi') or [])]
    return sorted(dict.fromkeys(x for x in ds if x), key=len, reverse=True)


def _tach_tu(text: str, cfg: dict) -> list[str]:
    t = bo_dau(text).strip()
    for ten in _cac_ten_goi(cfg):
        tag = '@' + bo_dau(ten)
        if t.startswith(tag):
            t = t[len(tag):]
            break
    return [x for x in re.split(r'[\s.,!;:?]+', t) if x] + (['?'] if '?' in t else [])


def _la_xac_nhan(text: str, mxn: str, cfg: dict) -> bool:
    tk = _tach_tu(text, cfg)
    if len(tk) < 2 or tk[0] != 'xoa' or tk[1] != mxn:
        return False
    du = ' '.join(tk[2:])
    return all(x in LE_PHEP for x in tk[2:]) or du in LE_PHEP


def _la_huy(text: str, p: dict, cfg: dict) -> bool:
    tk = _tach_tu(text, cfg)
    return len(tk) >= 2 and tk[0] == 'huy' and tk[1] in (p['ma'], ma_xac_nhan(p))


def da_xac_nhan(p: dict, tin: list[dict], cfg: dict) -> bool:
    """Tin của CHÍNH người yêu cầu, sau lúc chốt, trong hạn, nội dung đúng "xoá <mã xác nhận>" (+ lời lễ phép); không có "huỷ <mã>"
    nào trong nhóm sau lúc chốt. ``tin`` = tin của nhóm yêu cầu, đọc từ sổ chat."""
    if p.get('trang_thai') not in ('chot', 'dang_xoa') or not p.get('chot_luc'):
        return False
    dau = int(p['chot_luc'] * 1000)
    cuoi = dau + int(float(cfg['han_xac_nhan_gio']) * 3_600_000)
    sau_chot = [m for m in tin if int(m['ts']) >= dau]
    if any(_la_huy(m['text'], p, cfg) for m in sau_chot):
        return False
    nguoi = str(p['nguoi_yeu_cau']['uid'])
    mxn = ma_xac_nhan(p)
    return any(m['sender_id'] == nguoi and nguoi != str(cfg['tai_khoan']) and int(m['ts']) <= cuoi and _la_xac_nhan(m['text'], mxn, cfg)
               for m in sau_chot)


# ------------------------------------------------------------------ lệnh trực tiếp "cho X ra khỏi nhóm"

def _chu(s: str) -> list[str]:
    return [w for w in re.split(r'[^\w]+', unicodedata.normalize('NFC', str(s or '')).casefold()) if w]


def _co(words: list[str], dau: set, khong_dau: set) -> bool:
    return any(w in dau or (w == bo_dau(w) and w in khong_dau) for w in words)


def _ngan(text: str) -> bool:
    return _co(_chu(text), NGAN, NGAN_KHONG_DAU)


def cho_ra(text: str, ten: str, cfg: dict) -> bool | None:
    """Tin có nhắc ``ten`` không (None = không nhắc); có thì vế câu nhắc tên có phải lệnh cho ra không. Vế = cắt theo . , ; ! ? xuống
    dòng. Một vế nhắc tên có chữ ngăn (giữ, không, đừng, chưa, khoan, huỷ) → False cả tin. Hành động: xoá / bỏ / loại / đuổi / kick,
    hoặc "ra" đi cùng "cho" / "khỏi" ("xuất ra danh sách X" không tính)."""
    t = str(text or '')
    for goi in _cac_ten_goi(cfg):
        t = re.sub(re.escape('@' + goi), ' ', t, flags=re.I)
    can = tu(ten)
    if not can:
        return None
    nhac, ra = False, False
    for ve in re.split(r'[.,;!?\n]+', t):
        if not can <= tu(ve):
            continue
        nhac = True
        w = _chu(ve)
        if _co(w, NGAN, NGAN_KHONG_DAU):
            return False
        if _co(w, HANH_DONG, HANH_DONG_KHONG_DAU) or ('ra' in w and ({'cho', 'khỏi'} & set(w) or 'khoi' in w)):
            ra = True
    return ra if nhac else None


def tim_lenh(cfg: dict, tin: list[dict], ten: str, tu_ms: int) -> dict:
    """Lệnh cho ``ten`` ra: tin MỚI NHẤT (người, không phải trợ lý, từ ``tu_ms``) nhắc tên phải là lệnh cho ra, và sau nó người đó không
    nhắn gì có chữ ngăn. Trả {uid, ten, ts, text}; không đạt → ValueError nói rõ lý do."""
    toi = str(cfg['tai_khoan'])
    nguoi = [m for m in tin if str(m['sender_id']) != toi and int(m['ts']) >= tu_ms]
    nhac = [m for m in nguoi if cho_ra(m['text'], ten, cfg) is not None]
    if not nhac:
        raise ValueError(f"không thấy lệnh cho «{ten}» ra trong nhóm yêu cầu {cfg.get('han_lenh_phut', 15)} phút qua — nhắn lại lệnh có tên")
    m = max(nhac, key=lambda x: int(x['ts']))
    if not cho_ra(m['text'], ten, cfg):
        raise ValueError(f"tin mới nhất nhắc «{ten}» không phải lệnh cho ra («{m['text'][:80]}») — không xoá «{ten}»")
    sau = [x for x in nguoi if str(x['sender_id']) == str(m['sender_id']) and int(x['ts']) > int(m['ts']) and _ngan(x['text'])]
    if sau:
        raise ValueError(f"sau lệnh có tin «{sau[-1]['text'][:80]}» — không xoá «{ten}», nhắn lại lệnh nếu vẫn cho ra")
    return {'uid': str(m['sender_id']), 'ten': m.get('sender_name') or '', 'ts': int(m['ts']), 'text': m['text']}


def chon_thanh_vien(thanh_vien: list[dict], ten: str, cfg: dict) -> dict:
    """Đúng MỘT thành viên mang tên ``ten``: trùng nguyên tên (bỏ dấu) trước, không có thì tên chứa mọi chữ. 0 / nhiều → hỏi lại."""
    tv = [d for d in thanh_vien if str(d['uid']) != str(cfg['tai_khoan'])]
    g = lambda s: ' '.join(bo_dau(s).split())  # noqa: E731
    dung = [d for d in tv if g(d.get('ten')) == g(ten)] or [d for d in tv if tu(ten) and tu(ten) <= tu(d.get('ten'))]
    if len(dung) != 1:
        raise ValueError(f"«{ten}»: " + (f"{len(dung)} người cùng tên trong nhóm — nói rõ hơn (họ tên đầy đủ trên Zalo)" if dung
                                          else 'không có ai tên này trong nhóm (theo lần quét nhóm gần nhất)'))
    return dung[0]


def ra_nhom(cfg: dict, nhom: dict, thanh_vien: list[dict], ten_ds: list[str], tin: list[dict], goi_xoa, gui, luc: float) -> dict:
    """Lệnh trực tiếp: kiểm (công tắc, quyền phó, lệnh, tên, bảo vệ) → phiếu nguồn "lệnh" đã chốt → thuc_hien (script xoá của plugin vẫn
    hỏi bộ kiểm). Không đạt → ValueError, chưa xoá ai."""
    if not cfg.get('bat'):
        raise ValueError(TAT)
    if not nhom.get('vai_tro'):
        raise ValueError(f"{cfg.get('ten_tai_khoan') or 'trợ lý'} chưa là trưởng / phó nhóm «{nhom['ten']}» — cần nâng lên phó trước")
    tu_ms = int((luc - float(cfg.get('han_lenh_phut', 15)) * 60) * 1000)
    chon, loi = [], []
    for ten in ten_ds:
        try:
            lenh = tim_lenh(cfg, tin, ten, tu_ms)
            d = chon_thanh_vien(thanh_vien, ten, cfg)
            bv = _bao_ve(d, cfg)
            if bv:
                raise ValueError(f"«{d['ten']}» được bảo vệ ({bv}) — không xoá")
            chon.append((ten, d, lenh))
        except ValueError as e:
            loi.append(str(e))
    if loi:
        raise ValueError('; '.join(loi))
    if not chon:
        raise ValueError('chưa nêu tên ai')
    p = tao_phieu(cfg, nhom, thanh_vien, {'uid': chon[0][2]['uid'], 'ten': chon[0][2]['ten']}, luc)
    p.update(nguon='lenh', yeu_cau_tin=chon[0][2]['text'], yeu_cau_ts=chon[0][2]['ts'])
    theo = {str(d['uid']): d for d in p['dong']}
    for ten, d, lenh in chon:
        r = theo[str(d['uid'])]
        r.update(cot='bo', ly_do=f"lệnh của {lenh['ten']}: «{lenh['text'][:100]}»", lenh=dict(lenh, ten_lenh=ten))
    ghi_phieu(cfg, p)
    chot(cfg, p['ma'], luc)
    return thuc_hien(cfg, p['ma'], tin, goi_xoa, gui, luc=luc)


def _duyet_lenh(cfg: dict, p: dict, tin: list[dict], luc: float) -> None:
    """Phiếu nguồn "lệnh": đọc lại tin — từng người bỏ vẫn có lệnh còn hiệu lực đúng tin đã ghi; phiếu chốt chưa quá 10 phút."""
    if luc > float(p['chot_luc']) + 600:
        raise ValueError(f"phiếu {p['ma']} (lệnh trực tiếp) quá 10 phút từ lúc chốt — nhắn lại lệnh")
    tu_ms = int((float(p['chot_luc']) - float(cfg.get('han_lenh_phut', 15)) * 60) * 1000)
    for d in p['dong']:
        if d['cot'] != 'bo':
            continue
        cu = d.get('lenh') or {}
        moi = tim_lenh(cfg, tin, cu.get('ten_lenh') or d['ten'], tu_ms)
        if (moi['uid'], moi['ts'], moi['text']) != (str(cu.get('uid')), int(cu.get('ts') or 0), cu.get('text')):
            raise ValueError(f"lệnh cho «{d['ten']}» ra đã đổi sau lúc chốt — không xoá")


def _tu_ms(p: dict) -> int:
    """Đọc tin nhóm yêu cầu từ lúc nào để kiểm phiếu: phiếu lệnh → từ tin lệnh sớm nhất; phiếu thường → từ lúc chốt."""
    ts = [int(d['lenh']['ts']) for d in p.get('dong') or [] if d.get('lenh')]
    chot_ms = int(float(p.get('chot_luc') or time.time()) * 1000)
    return min(ts + [chot_ms])


def duyet_xoa(cfg: dict, p: dict, tin: list[dict], luc: float, can: str) -> dict:
    """Mọi chốt trước khi xoá. Trả {group_id, uids, cam}; không đạt → ValueError kèm lý do."""
    if not cfg.get('bat'):
        raise ValueError('tính năng xoá đang tắt (công tắc "bat" trong cấu hình) — chưa xoá được ai')
    if p['trang_thai'] != can:
        raise ValueError(f"phiếu {p['ma']} {TRANG_THAI_DONG.get(p['trang_thai'], p['trang_thai'])}")
    if _bam(p) != p.get('bam'):
        raise ValueError('danh sách bỏ đã đổi sau lúc chốt — không xoá; lập phiếu mới')
    bo = [d for d in p['dong'] if d['cot'] == 'bo']
    # Tính lại bảo vệ từ cấu hình (root, chỉ đọc) — KHÔNG tin cờ bao_ve trong tệp phiếu (uid container ghi được).
    bv = [f"{d['ten']} ({_bao_ve(d, cfg)})" for d in bo if _bao_ve(d, cfg)]
    if bv:
        raise ValueError('danh sách bỏ có người được bảo vệ — không xoá: ' + ', '.join(bv))
    if not bo or len(bo) > int(cfg['tran_moi_phieu']):
        raise ValueError(f"danh sách bỏ rỗng hoặc quá trần {cfg['tran_moi_phieu']}")
    if p.get('nguon') == 'lenh':
        _duyet_lenh(cfg, p, tin, luc)
        return {'group_id': p['nhom']['ma'], 'uids': [d['uid'] for d in bo], 'cam': _cam(p, cfg)}
    if luc > float(p['chot_luc']) + float(cfg['han_xac_nhan_gio']) * 3600:
        raise ValueError(f"phiếu {p['ma']} quá hạn {cfg['han_xac_nhan_gio']} giờ — lập phiếu mới")
    if not da_xac_nhan(p, tin, cfg):
        raise ValueError(f"chưa thấy {p['nguoi_yeu_cau']['ten']} nhắn đúng «xoá {ma_xac_nhan(p)}» trong nhóm yêu cầu (hoặc đã có «huỷ {p['ma']}»)")
    return {'group_id': p['nhom']['ma'], 'uids': [d['uid'] for d in bo], 'cam': _cam(p, cfg)}


def kiem_xoa(cfg: dict, ma: str, tin: list[dict], luc: float) -> dict:
    """Bộ kiểm cho script xoá của plugin: chỉ duyệt phiếu đang ở bước "đang xoá" (do thuc_hien đặt)."""
    return duyet_xoa(cfg, doc_phieu(cfg, ma), tin, luc, can='dang_xoa')


def _ghi_so(cfg: dict, dong: list[dict]) -> None:
    so = Path(cfg['thu_muc']) / 'so-don-nhom.jsonl'
    so.parent.mkdir(parents=True, exist_ok=True)
    with open(so, 'a', encoding='utf-8') as f:
        for d in dong:
            f.write(json.dumps(d, ensure_ascii=False) + '\n')


def thuc_hien(cfg: dict, ma: str, tin: list[dict], goi_xoa, gui, thu: bool = False, luc: float | None = None) -> dict:
    """Kiểm mọi chốt → khoá phiếu + đặt "đang xoá" → ``goi_xoa(ma)`` (script plugin hỏi lại kiem_xoa) → ghi sổ, ``gui`` báo nhóm MỘT tin.
    Không đạt → {'da_xoa': False, 'ly_do'}. Lỗi giữa chừng → phiếu "lỗi", sổ ghi "khong_ro", vẫn báo."""
    luc = time.time() if luc is None else luc
    p = doc_phieu(cfg, ma)
    try:
        duyet_xoa(cfg, p, tin, luc, can='chot')
    except ValueError as e:
        return {'da_xoa': False, 'ly_do': str(e)}
    bo = [d for d in p['dong'] if d['cot'] == 'bo']
    if thu:
        return {'da_xoa': False, 'thu': True, 'se_xoa': [d['ten'] for d in bo]}
    khoa = _duong_phieu(cfg, ma, '.khoa')
    try:
        fd = os.open(khoa, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    except FileExistsError:
        return {'da_xoa': False, 'ly_do': f'phiếu {ma} đang có một lượt xoá khác'}
    goc = {'phieu': ma, 'nhom': p['nhom'], 'nguoi_yeu_cau': p['nguoi_yeu_cau']}
    try:
        p.update(trang_thai='dang_xoa', dang_xoa_luc=luc)
        ghi_phieu(cfg, p)
        try:
            kq = goi_xoa(ma)
            theo = {str(r['uid']): r for r in (kq or {}).get('ket_qua') or []}
        except ValueError as e:  # bộ kiểm từ chối TRƯỚC khi đăng nhập Zalo → chắc chắn chưa xoá ai
            p.update(trang_thai='huy', huy_luc=luc, ly_do_huy=f'bộ kiểm từ chối: {e}'[:300])
            ghi_phieu(cfg, p)
            return {'da_xoa': False, 'ly_do': f'bộ kiểm từ chối, chưa xoá ai: {e}'}
        except Exception as e:  # noqa: BLE001 — mọi lỗi khác: không biết đã xoá tới đâu
            p.update(trang_thai='loi', loi=f'{type(e).__name__}: {e}'[:300])
            ghi_phieu(cfg, p)
            _ghi_so(cfg, [dict(goc, luc=luc, uid=d['uid'], ten=d['ten'], ly_do=d['ly_do'], ket_qua='khong_ro', loi=p['loi']) for d in bo])
            bao = (f"Dọn nhóm «{p['nhom']['ten']}» (phiếu {ma}) gặp lỗi giữa chừng — kết quả chưa rõ, cần kiểm lại nhóm bằng tay: "
                   + ', '.join(d['ten'] for d in bo) + f". Lỗi: {p['loi'][:150]}")
            return {'da_xoa': False, 'ly_do': 'lỗi khi xoá, kết quả chưa rõ', 'bao': bao, 'da_gui': bool(gui(bao))}
        ok = [d['ten'] for d in bo if (theo.get(d['uid']) or {}).get('ok')]
        loi = [f"{d['ten']} ({(theo.get(d['uid']) or {}).get('loi') or 'không rõ'})" for d in bo if not (theo.get(d['uid']) or {}).get('ok')]
        p.update(trang_thai='xong', xong_luc=luc, ket_qua=kq)
        ghi_phieu(cfg, p)
        _ghi_so(cfg, [dict(goc, luc=luc, uid=d['uid'], ten=d['ten'], ly_do=d['ly_do'],
                           ket_qua='da_xoa' if (theo.get(d['uid']) or {}).get('ok') else ((theo.get(d['uid']) or {}).get('loi') or 'khong_ro'))
                      for d in bo])
        bao = (f"Đã dọn nhóm «{p['nhom']['ten']}» theo yêu cầu của {p['nguoi_yeu_cau']['ten']} (phiếu {ma}): xoá {len(ok)} người"
               + (': ' + ', '.join(ok) if ok else '') + ('. Chưa xoá được: ' + ', '.join(loi) if loi else '') + '.')
        return {'da_xoa': True, 'xoa': ok, 'loi': loi, 'bao': bao, 'da_gui': bool(gui(bao))}
    finally:
        try:
            khoa.unlink()
        except OSError:
            pass


def in_phieu(p: dict, cfg: dict | None = None) -> str:
    ra = [f"Phiếu dọn nhóm «{p['nhom']['ten']}» — mã {p['ma']} — {p['trang_thai']}"]
    if cfg is not None and not cfg.get('bat'):
        ra.append(TAT)
    if not p['co_quyen']:
        ra.append(f"⚠ {p.get('tro_ly') or 'Trợ lý'} chưa là trưởng / phó nhóm này: chưa xoá được — cần trưởng nhóm nâng lên phó trước.")
    for k in ('bo', 'chua_ro', 'giu'):
        ds = [d for d in p['dong'] if d['cot'] == k]
        ra.append(f'\n{COT_TEN[k]} ({len(ds)}):')
        ra += [f"{d['stt']}. {d['ten']} — {d['ly_do']}" for d in ds]
    return '\n'.join(ra)


# ------------------------------------------------------------------ nguồn dữ liệu (máy chủ)

def _cfg_tin_duoc(st) -> bool:
    """Tệp cấu hình chỉ tin khi root sở hữu và không ai khác ghi được (trợ lý chạy uid thường — không tự đổi danh sách bảo vệ)."""
    return st.st_uid == 0 and not (st.st_mode & 0o022)


def doc_cfg() -> dict:
    env = os.environ.get('DON_NHOM_CFG')
    p = Path(env) if env else Path(__file__).resolve().parent.parent / 'don-nhom.json'
    if env and not _cfg_tin_duoc(os.stat(p)):
        raise ValueError(f'DON_NHOM_CFG={env} không do root sở hữu (hoặc người khác ghi được) — không dùng')
    return kiem_cfg(json.loads(p.read_text(encoding='utf-8')))


def kiem_cfg(cfg: dict) -> dict:
    for k in ('tai_khoan', 'nhom_yeu_cau', 'thu_muc'):
        if not str(cfg.get(k) or '').strip() or str(cfg.get(k)).startswith('<'):
            raise ValueError(f'cấu hình don-nhom.json thiếu "{k}" (còn giá trị mẫu?)')
    if str(cfg.get('quan_tri') or '').startswith('<'):
        raise ValueError('cấu hình don-nhom.json: "quan_tri" còn giá trị mẫu — điền mã hoặc xoá khoá')
    return cfg


def tim_nhom(cfg: dict, ten: str) -> dict:
    sys.path.insert(0, cfg['thu_vien_danh_sach'])
    import danh_sach_nhom as DS
    ds = DS.danh_sach(cfg['giam_sat'], cfg['hermes_config'], ten)
    dung = [n for n in ds if bo_dau(n['ten']) == bo_dau(ten)]
    ds = dung or ds
    if len(ds) != 1:
        raise ValueError('cần đúng MỘT nhóm, khớp ' + str(len(ds)) + (': ' + '; '.join(n['ten'] for n in ds[:10]) if ds else ''))
    return ds[0]


def thanh_vien_so(cfg: dict, ma_nhom: str) -> list[dict]:
    g = json.loads(Path(cfg['giam_sat']).read_text(encoding='utf-8'))
    db = Path(g['thu_muc']) / 'giam_sat_nhom.db'
    c = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    try:
        return [{'uid': str(u), 'ten': t or '', 'vai_tro': v or ''} for u, t, v in
                c.execute('SELECT uid, ten, vai_tro FROM thanh_vien WHERE group_id = ? AND ra_luc IS NULL', (ma_nhom,))]
    finally:
        c.close()


def quyen_tro_ly(cfg: dict, ma_nhom: str) -> bool:
    """Trợ lý có là trưởng / phó nhóm không: lần quét nhóm cuối (lan_quet, 6 giờ một lần) + sự kiện add_admin / remove_admin của chính
    tài khoản trợ lý SAU lần quét đó (listener ghi ngay lúc đổi; sự kiện mới nhất thắng). Trưởng nhóm luôn có quyền. Chỉ là cổng sớm —
    lõi xoá của plugin vẫn hỏi Zalo trực tiếp ngay trước khi xoá."""
    g = json.loads(Path(cfg['giam_sat']).read_text(encoding='utf-8'))
    c = sqlite3.connect(f"file:{Path(g['thu_muc']) / 'giam_sat_nhom.db'}?mode=ro", uri=True)
    try:
        q = c.execute('SELECT luc, la_pho, la_truong FROM lan_quet WHERE group_id = ? ORDER BY luc DESC LIMIT 1', (str(ma_nhom),)).fetchone()
        luc, pho, truong = q if q else (0, 0, 0)
        if truong:
            return True
        co = bool(pho)
        toi = str(cfg['tai_khoan'])
        for loai, bi in c.execute("SELECT loai, nguoi_bi FROM su_kien WHERE group_id = ? AND ts > ? AND loai IN ('add_admin', 'remove_admin') "
                                  'ORDER BY ts, id', (str(ma_nhom), luc or 0)):
            try:
                ids = {str(x.get('id')) for x in json.loads(bi or '[]')}
            except (ValueError, AttributeError):
                continue
            if toi in ids:
                co = loai == 'add_admin'
        return co
    finally:
        c.close()


def lam_moi_quyen(cfg: dict, ma: str) -> dict:
    """Phiếu đang nháp: tính lại co_quyen theo quyen_tro_ly (người dùng vừa nâng trợ lý lên phó sau khi lập phiếu); đổi thì ghi lại."""
    p = doc_phieu(cfg, ma)
    if p['trang_thai'] == 'nhap':
        co = quyen_tro_ly(cfg, p['nhom']['ma'])
        if co != bool(p.get('co_quyen')):
            p['co_quyen'] = co
            ghi_phieu(cfg, p)
    return p


def tin_nhom_yeu_cau(cfg: dict, tu_ms: int) -> list[dict]:
    c = sqlite3.connect(f"file:{cfg['so_chat']}?mode=ro", uri=True)
    try:
        return [{'sender_id': str(s), 'sender_name': n, 'text': t or '', 'ts': int(ts)} for s, n, t, ts in
                c.execute('SELECT sender_id, sender_name, text, ts FROM zalo_messages WHERE group_id = ? AND ts >= ? ORDER BY ts',
                          (str(cfg['nhom_yeu_cau']), int(tu_ms)))]
    finally:
        c.close()


def nguoi_yeu_cau(cfg: dict, tin: list[dict]) -> dict | None:
    """Người gửi tin gần nhất có tag trợ lý VÀ chữ "dọn" đúng dấu (không lẫn "đơn", "đón") trong nhóm yêu cầu, không phải chính trợ lý."""
    tags = ['@' + bo_dau(ten) for ten in _cac_ten_goi(cfg)]
    for m in reversed(tin):
        if m['sender_id'] == str(cfg['tai_khoan']):
            continue
        chu = unicodedata.normalize('NFC', m['text'] or '').casefold()
        if any(tag in bo_dau(m['text']) for tag in tags) and 'dọn' in re.split(r'[^\w]+', chu):
            return {'uid': m['sender_id'], 'ten': m['sender_name'], 'tin': m['text'], 'ts': int(m['ts'])}
    return None


def goi_script_xoa(cfg: dict, ma: str) -> dict:
    """Script xoá một lần của plugin Zalo — chỉ đưa mã phiếu; script tự hỏi `kiem-xoa`. Lỗi → ném (thuc_hien ghi "kết quả chưa rõ")."""
    r = subprocess.run(['node', cfg['script_xoa']], input=json.dumps({'ma': ma}), capture_output=True, text=True, timeout=300,
                       cwd=cfg['sidecar_dir'])
    if r.returncode != 0:
        loi = (r.stderr or '').strip()
        if 'bộ kiểm từ chối' in loi or 'mã phiếu sai dạng' in loi:  # layDuyet ném trước khi đăng nhập Zalo
            raise ValueError(loi[:300])
        raise RuntimeError(f"script xoá lỗi: {loi[:300]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def gui_nhom(cfg: dict, chu: str) -> bool:
    """Gửi vào nhóm yêu cầu qua gui_zalo.py (route của chính trợ lý). True khi gửi được."""
    try:
        r = subprocess.run([sys.executable, cfg['gui_zalo'], '--to', str(cfg['nhom_yeu_cau'])], input=chu, capture_output=True,
                           text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest='lenh', required=True)
    a1 = sub.add_parser('lap'); a1.add_argument('--nhom', required=True)
    a2 = sub.add_parser('xem'); a2.add_argument('--ma', required=True)
    a3 = sub.add_parser('sua'); a3.add_argument('--ma', required=True); a3.add_argument('--bo', default=''); a3.add_argument('--giu', default='')
    a4 = sub.add_parser('chot'); a4.add_argument('--ma', required=True)
    a5 = sub.add_parser('thuc-hien'); a5.add_argument('--ma', required=True); a5.add_argument('--thu', action='store_true')
    a6 = sub.add_parser('kiem-xoa'); a6.add_argument('--ma', required=True)
    a7 = sub.add_parser('ra-nhom'); a7.add_argument('--nhom', required=True); a7.add_argument('--nguoi', required=True)
    a8 = sub.add_parser('huy'); a8.add_argument('--ma', required=True)
    a = ap.parse_args(argv)
    so = lambda s: [int(x) for x in re.split(r'[,\s]+', s.strip()) if x]  # noqa: E731
    try:
        cfg = doc_cfg()
        if a.lenh == 'lap':
            nyc = nguoi_yeu_cau(cfg, tin_nhom_yeu_cau(cfg, int((time.time() - 3600) * 1000)))
            if nyc is None:
                raise ValueError('không thấy yêu cầu (tin có tag trợ lý + chữ "dọn") trong nhóm yêu cầu 60 phút qua')
            n = tim_nhom(cfg, a.nhom)
            n = dict(n, vai_tro=(n.get('vai_tro') or 'phó nhóm') if quyen_tro_ly(cfg, n['ma']) else '')
            p = tao_phieu(cfg, n, thanh_vien_so(cfg, n['ma']), {'uid': nyc['uid'], 'ten': nyc['ten']}, time.time())
            p['yeu_cau_tin'], p['yeu_cau_ts'] = nyc['tin'], nyc['ts']
            ghi_phieu(cfg, p)
        elif a.lenh == 'xem':
            p = lam_moi_quyen(cfg, a.ma)
        elif a.lenh == 'chot':
            lam_moi_quyen(cfg, a.ma)
            chu, da_gui = chot_va_gui(cfg, a.ma, time.time(), lambda c: gui_nhom(cfg, c))
            print(('ĐÃ GỬI VÀO NHÓM (không gửi lại):\n' if da_gui else 'CHƯA GỬI ĐƯỢC VÀO NHÓM — gửi nguyên văn dưới đây:\n') + chu)
            return 0
        elif a.lenh == 'kiem-xoa':
            p0 = doc_phieu(cfg, a.ma)
            print(json.dumps(kiem_xoa(cfg, a.ma, tin_nhom_yeu_cau(cfg, _tu_ms(p0)), time.time())))
            return 0
        elif a.lenh == 'huy':
            p = huy(cfg, a.ma, time.time())
            print(f"ĐÃ HUỶ phiếu {a.ma} — không xoá ai theo phiếu này.")
            return 0
        elif a.lenh in ('thuc-hien', 'ra-nhom'):
            if a.lenh == 'ra-nhom':
                luc = time.time()
                n = tim_nhom(cfg, a.nhom)
                n = dict(n, vai_tro=(n.get('vai_tro') or 'phó nhóm') if quyen_tro_ly(cfg, n['ma']) else '')
                ten_ds = [x.strip() for x in re.split(r'[,;]', a.nguoi) if x.strip()]
                tin = tin_nhom_yeu_cau(cfg, int((luc - float(cfg.get('han_lenh_phut', 15)) * 60) * 1000))
                r = ra_nhom(cfg, n, thanh_vien_so(cfg, n['ma']), ten_ds, tin, lambda ma: goi_script_xoa(cfg, ma),
                            lambda c: gui_nhom(cfg, c), luc)
            else:
                p0 = doc_phieu(cfg, a.ma)
                tin = tin_nhom_yeu_cau(cfg, _tu_ms(p0))
                r = thuc_hien(cfg, a.ma, tin, lambda ma: goi_script_xoa(cfg, ma), lambda c: gui_nhom(cfg, c), thu=a.thu)
            if r.get('thu'):
                print('SẼ XOÁ: ' + ', '.join(r['se_xoa']))
                return 0
            if r.get('bao'):
                print(('ĐÃ GỬI VÀO NHÓM (không gửi lại):\n' if r.get('da_gui') else 'CHƯA GỬI ĐƯỢC VÀO NHÓM — gửi nguyên văn dưới đây:\n')
                      + r['bao'])
                return 0 if r.get('da_xoa') else 4
            print(f"CHƯA XOÁ: {r.get('ly_do')}")
            return 3
        else:
            lam_moi_quyen(cfg, a.ma)
            p = sua(cfg, a.ma, so(a.bo), so(a.giu))
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as e:
        print(f'KHÔNG LÀM ĐƯỢC: {e}', file=sys.stderr)
        return 2
    print(in_phieu(p, cfg))
    return 0


if __name__ == '__main__':
    sys.exit(main())
