#!/usr/bin/env python3
"""Đổi ảnh đại diện (avatar) nhóm Zalo theo LỆNH của người được phép trong nhóm.

Chạy trong container (uid Hermes):
  doi_avatar_nhom.py --tin <mã tin lệnh> [--nhom "<mã | tên nhóm đích>"] [--anh-chuan] [--thu]
  doi_avatar_nhom.py --kiem-cau-hinh

Mô hình CHỈ đưa mã tin lệnh (`message_id` của khối Ngữ cảnh Zalo) và, khi được nói, nhóm đích / "ảnh chuẩn". Mọi chốt nằm ở đây, đọc từ
SỔ CHAT (không tin tham số mô hình):
  1. tin lệnh có thật trong sổ; nhóm của tin đang route cho một trợ lý có mục trong cấu hình (`tro_ly`); trợ lý đang chạy (HERMES_HOME)
     phải là trợ lý đó;
  2. người gửi tin nằm trong `nguoi_duoc_lenh` của trợ lý đó; tin còn mới (`tin_toi_da_phut`); chữ tin có cụm lệnh (`cum_lenh`);
  3. một tin lệnh chỉ dùng được một lần (sổ nhật ký);
  4. nhóm đích = nhóm của tin lệnh; nêu nhóm khác chỉ được khi ra lệnh ở `nhom_quan_tri`; nhóm đích phải route cho chính trợ lý đó
     (hoặc trong `nhom_them`), không trong `nhom_cam`;
  5. ảnh: `--anh-chuan` = ảnh thư viện `*__<mã nhóm>.png|jpg`; không thì ảnh gửi kèm tin lệnh → ảnh trong tin được trích → ảnh người đó
     gửi ngay trước (`anh_truoc_toi_da_phut`). Ảnh qua mạng: chỉ https, máy chủ thuộc `may_chu_anh`, ≤ `anh_toi_da_mb`, nội dung PNG / JPEG.
     Ảnh chép vào `thu_muc_anh` (phải nằm dưới vùng media hộp gửi của plugin).
Rồi thả MỘT phiếu {op: change_group_avatar, chat_id, media:[ảnh]} vào hộp gửi của gateway (chính kết nối Zalo đang chạy — không đăng nhập
lần hai) và chờ biên nhận. Trước phiếu thật luôn dò gateway có lệnh đổi ảnh chưa (plugin < 0.16.0 sẽ hiểu phiếu là GỬI ẢNH vào nhóm).
Không thử lại khi không có biên nhận (Zalo có thể đã nhận). Lõi plugin (scripts/group-avatar-core.js) còn kiểm nhóm chỉ giám sát + vùng ảnh.

In ra MỘT dòng cho trợ lý: "ĐÃ ĐỔI: …" / "ĐÃ GỬI LỆNH: …" / "KHÔNG ĐỔI ĐƯỢC: …" / "XEM TRƯỚC: …". Mã thoát: 0 xong (hoặc --thu) ·
2 cấu hình / tham số sai · 3 bị từ chối (chốt phía mình) · 4 Zalo / gateway từ chối hoặc không có biên nhận.
Cấu hình: doi-avatar-nhom.json CẠNH thư mục skill (cài root sở hữu, container chỉ đọc); $DOI_AVATAR_CFG chỉ nhận tệp root sở hữu.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import fcntl
except ImportError:   # Windows (chỉ khi chạy test trên laptop)
    fcntl = None

PNG = b"\x89PNG\r\n\x1a\n"
JPG = b"\xff\xd8\xff"
MA_NHOM = re.compile(r"^\d{5,25}$")

# Chữ trả cho trợ lý (ghi đè được bằng khoá "chu" của cấu hình). {..} là biến.
CHU = {
    "khong_tin": "em không thấy tin lệnh {tin} trong sổ chat",
    "nhom_chua_bat": "nhóm này chưa bật việc đổi ảnh đại diện",
    "sai_tro_ly": "nhóm này do trợ lý khác phụ trách",
    "khong_duoc_lenh": "việc đổi ảnh nhóm cần {nguoi_duyet} ra lệnh ạ",
    "tin_cu": "tin lệnh đã cũ ({phut} phút) — nhờ anh / chị nhắn lại lệnh",
    "khong_phai_lenh": "tin này không phải lệnh đổi ảnh đại diện nhóm",
    "da_dung": "tin lệnh này đã được dùng một lần rồi",
    "nhom_khac_ngoai_quan_tri": "đổi ảnh nhóm khác chỉ làm khi ra lệnh ở {nhom_quan_tri}",
    "nhom_khong_quyen": "nhóm {nhom} không thuộc các nhóm em phụ trách",
    "nhom_khong_ro": "em chưa rõ nhóm nào: {ung_vien}",
    "nhom_khong_thay": "em không tìm thấy nhóm \"{nhom}\" trong các nhóm em phụ trách",
    "khong_anh": "em chưa có ảnh — anh / chị gửi kèm ảnh, trích ảnh, hoặc nói \"dùng ảnh avatar chuẩn\"",
    "khong_anh_chuan": "thư viện chưa có ảnh avatar chuẩn của nhóm {nhom}",
    "anh_khong_hop_le": "ảnh không dùng được ({ly_do})",
    "zalo_khong_quyen": "em chưa có quyền đổi ảnh nhóm {nhom} (cần là trưởng / phó nhóm)",
    "nhom_chi_giam_sat": "nhóm {nhom} em chỉ theo dõi, không đổi ảnh được",
    "gateway_cu": "máy chủ Zalo chưa có lệnh đổi ảnh, em chưa làm được",
    "khong_bien_nhan": "em đã gửi lệnh nhưng chưa nhận kết quả từ Zalo — anh / chị xem lại ảnh nhóm giúp em, em không gửi lại",
    "zalo_loi": "Zalo chưa nhận lệnh đổi ảnh ({loi})",
    "da_doi": "ảnh đại diện nhóm {nhom} đã đổi",
    "da_gui_chua_thay": "Zalo đã nhận lệnh đổi ảnh nhóm {nhom}, ảnh đọc lại chưa thấy khác (có thể chậm vài phút hoặc là ảnh cũ)",
}
MA_ZALO_KHONG_QUYEN = ("zalo_166", "zalo_112")   # mã Zalo trả khi tài khoản không phải trưởng / phó nhóm (14 nhóm mã 112)


class TuChoi(Exception):
    def __init__(self, khoa: str, ma: int = 3, **bien):
        super().__init__(khoa)
        self.khoa, self.ma, self.bien = khoa, ma, bien


def bo_dau(s: str) -> str:
    s = unicodedata.normalize("NFD", str(s or "").lower().replace("đ", "d"))
    return re.sub(r"\s+", " ", "".join(ch for ch in s if unicodedata.category(ch) != "Mn")).strip()


# ---------------------------------------------------------------- cấu hình
def _cfg_tin_duoc(st: os.stat_result) -> bool:
    return st.st_uid == 0 and not (st.st_mode & 0o022)


def doc_cfg() -> dict:
    env = os.environ.get("DOI_AVATAR_CFG")
    p = Path(env) if env else Path(__file__).resolve().parent.parent / "doi-avatar-nhom.json"
    if env and not _cfg_tin_duoc(os.stat(p)):
        raise TuChoi("cau_hinh", 2, loi=f"DOI_AVATAR_CFG={env} không do root sở hữu — không dùng")
    return kiem_cfg(json.loads(p.read_text(encoding="utf-8")))


def kiem_cfg(c: dict) -> dict:
    thieu = [k for k in ("so_chat", "route_tu", "hop_gui", "thu_muc_anh", "so_nhat_ky", "cum_lenh", "may_chu_anh", "tro_ly")
             if not c.get(k) or str(c.get(k)).startswith("<")]
    if thieu:
        raise TuChoi("cau_hinh", 2, loi="thiếu / còn giá trị mẫu: " + ", ".join(thieu))
    for ten, t in c["tro_ly"].items():
        if not t.get("nguoi_duoc_lenh"):
            raise TuChoi("cau_hinh", 2, loi=f"tro_ly.{ten}: thiếu nguoi_duoc_lenh")
        for k in ("nhom_quan_tri", "nhom_them", "nhom_cam"):
            if any(not MA_NHOM.match(str(x)) for x in t.get(k) or []):
                raise TuChoi("cau_hinh", 2, loi=f"tro_ly.{ten}.{k}: mã nhóm sai dạng")
    goc = Path(c.get("goc_media", "/opt/data")).resolve()
    try:
        Path(c["thu_muc_anh"]).resolve().relative_to(goc)
    except ValueError:
        raise TuChoi("cau_hinh", 2, loi="thu_muc_anh phải nằm dưới goc_media (vùng media hộp gửi)")
    return c


def chu(c: dict, khoa: str, **bien) -> str:
    mau = {**CHU, **(c.get("chu") or {})}.get(khoa, khoa)
    try:
        return mau.format(**bien)
    except (KeyError, IndexError):
        return mau


# ---------------------------------------------------------------- route + sổ chat
def doc_route(p: str) -> dict:
    """{(nền tảng, chat_id): profile} từ mục profile_routes của config.yaml gốc (đọc theo dòng, không cần PyYAML)."""
    ra, chat, nen, trong = {}, None, None, False
    try:
        dong_ds = Path(p).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    for d in dong_ds:
        if d.strip() == "profile_routes:":
            trong = True
            continue
        if trong and d and not d.startswith(" ") and not d.startswith("-"):
            break
        if not trong:
            continue
        x = d.strip()
        if x.startswith("- "):
            chat, nen = None, None
            x = x[2:].strip()
        if x.startswith("platform:"):
            nen = x.split(":", 1)[1].strip().strip("'\"")
        elif x.startswith("chat_id:"):
            chat = x.split(":", 1)[1].strip().strip("'\"")
        elif x.startswith("profile:") and chat:
            ra[(nen or "zalo-user", chat)] = x.split(":", 1)[1].strip().strip("'\"")
    return ra


def so(c: dict) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{c['so_chat']}?mode=ro", uri=True, timeout=5)


def doc_tin(con, msg_id: str) -> dict | None:
    r = con.execute("select m.msg_id, m.group_id, m.sender_id, m.sender_name, m.text, m.ts, "
                    "m.platform, mm.du_lieu, mm.msg_type "
                    "from zalo_messages m left join zalo_message_meta mm on mm.msg_id = m.msg_id where m.msg_id = ?",
                    (str(msg_id),)).fetchone()
    if not r:
        return None
    try:
        du = json.loads(r[7]) if r[7] else {}
    except ValueError:
        du = {}
    ts = r[5] / 1000 if r[5] and r[5] > 1e11 else (r[5] or 0)
    return {"msg_id": r[0], "group_id": str(r[1]), "sender_id": str(r[2]), "sender_name": r[3], "text": r[4] or "", "ts": ts,
            "platform": r[6] or "zalo-user", "du_lieu": du, "msg_type": r[8] or du.get("msg_type")}


def url_anh(tin: dict) -> str | None:
    if not tin or tin.get("msg_type") != "chat.photo":
        return None
    for m in tin["du_lieu"].get("media") or []:
        if m.get("type") in ("link", "photo", "image") and m.get("url"):
            return m["url"]
    for m in tin["du_lieu"].get("media") or []:
        if m.get("url"):
            return m["url"]
    return None


_QUET: dict = {}   # {mã nhóm: {ten, ten_cu}} — kết quả quét nhóm của plugin (`danh_sach_nhom`), nạp ở chay()


def nap_quet(c: dict) -> None:
    _QUET.clear()
    p = c.get("danh_sach_nhom")
    if not p:
        return
    try:
        _QUET.update({str(k): v for k, v in (json.loads(Path(p).read_text(encoding="utf-8")).get("nhom") or {}).items()})
    except (OSError, ValueError, AttributeError):
        pass


def cac_ten(con, gid: str) -> list[str]:
    """Tên hiện tại trước, rồi tên cũ: bản quét nhóm của plugin → tên trong sổ chat → mã nhóm."""
    q = _QUET.get(gid) or {}
    ra = [str(q["ten"]).strip()] if str(q.get("ten") or "").strip() else []
    ra += [str(t).strip() for t in q.get("ten_cu") or [] if str(t or "").strip()]
    r = con.execute("select group_name from zalo_messages where group_id=? and group_name is not null and group_name != '' "
                    "order by ts desc limit 1", (gid,)).fetchone()
    if r and r[0].strip() and r[0].strip() not in ra:
        ra.append(r[0].strip())
    return ra or [gid]


def ten_nhom(con, gid: str) -> str:
    return cac_ten(con, gid)[0]


# ---------------------------------------------------------------- nhật ký
def nhat_ky(c: dict) -> list[dict]:
    p = Path(c["so_nhat_ky"])
    if not p.exists():
        return []
    ra = []
    for d in p.read_text(encoding="utf-8").splitlines():
        try:
            ra.append(json.loads(d))
        except ValueError:
            pass
    return ra


def ghi_nhat_ky(c: dict, r: dict) -> None:
    p = Path(c["so_nhat_ky"])
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps({"luc": time.strftime("%Y-%m-%d %H:%M:%S"), **r}, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- ảnh
def kiem_noi_dung(b: bytes) -> str:
    if b.startswith(PNG):
        return "png"
    if b.startswith(JPG):
        return "jpg"
    raise TuChoi("anh_khong_hop_le", ly_do="không phải PNG / JPEG")


def tai_url(c: dict, url: str, tai=None) -> bytes:
    u = urllib.parse.urlparse(url)
    may = (u.hostname or "").lower()
    if u.scheme != "https" or not any(may == m or may.endswith("." + m) for m in c["may_chu_anh"]):
        raise TuChoi("anh_khong_hop_le", ly_do=f"nguồn ảnh không được phép: {may or url[:40]}")
    tran = int(float(c.get("anh_toi_da_mb", 5)) * 1024 * 1024)
    if tai:
        b = tai(url)
    else:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=int(c.get("tai_timeout_giay", 30))) as r:   # noqa: S310 (https + máy chủ đã kiểm)
            b = r.read(tran + 1)
    if len(b) > tran:
        raise TuChoi("anh_khong_hop_le", ly_do=f"ảnh lớn hơn {c.get('anh_toi_da_mb', 5)} MB")
    return b


def anh_chuan(c: dict, gid: str) -> Path | None:
    for d in c.get("thu_vien_anh") or []:
        p = Path(d)
        if not p.is_dir():
            continue
        for duoi in ("png", "jpg", "jpeg"):
            ds = sorted(p.glob(f"*__{gid}.{duoi}"))
            if ds:
                return ds[0]
    return None


def chon_anh(c: dict, con, tin: dict, dich: str, a, tai=None) -> tuple[bytes, str]:
    """Trả (nội dung ảnh, nguồn mô tả)."""
    if a.anh_chuan or any(bo_dau(k) in bo_dau(tin["text"]) for k in c.get("cum_anh_chuan") or []):
        p = anh_chuan(c, dich)
        if not p:
            raise TuChoi("khong_anh_chuan", nhom=dich)
        return p.read_bytes(), f"thu_vien:{p.name}"
    u = url_anh(tin)
    if u:
        return tai_url(c, u, tai), f"tin_lenh:{tin['msg_id']}"
    q = (tin["du_lieu"].get("quote") or {})
    if q.get("global_msg_id"):
        tq = doc_tin(con, str(q["global_msg_id"]))
        u = url_anh(tq)
        if u:
            return tai_url(c, u, tai), f"tin_trich:{tq['msg_id']}"
    phut = float(c.get("anh_truoc_toi_da_phut", 5))
    r = con.execute("select m.msg_id from zalo_messages m join zalo_message_meta mm on mm.msg_id = m.msg_id "
                    "where m.group_id=? and m.sender_id=? and mm.msg_type='chat.photo' and m.msg_id != ? "
                    "and m.ts <= ? and m.ts >= ? order by m.ts desc limit 1",
                    (tin["group_id"], tin["sender_id"], tin["msg_id"], int(tin["ts"] * 1000) + 1000,
                     int((tin["ts"] - phut * 60) * 1000))).fetchone()
    if r:
        tt = doc_tin(con, r[0])
        u = url_anh(tt)
        if u:
            return tai_url(c, u, tai), f"tin_truoc:{tt['msg_id']}"
    raise TuChoi("khong_anh")


def luu_anh(c: dict, dich: str, b: bytes) -> Path:
    duoi = kiem_noi_dung(b)
    d = Path(c["thu_muc_anh"])
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{dich}-{int(time.time() * 1000)}.{duoi}"
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(b)
    os.replace(tmp, p)
    return p


# ---------------------------------------------------------------- nhóm đích
def nhom_cho_phep(c: dict, t: dict, routes: dict, tro_ly: str) -> set[str]:
    ra = {chat for (nen, chat), pf in routes.items() if pf == tro_ly and nen == "zalo-user"}
    ra |= {str(x) for x in t.get("nhom_them") or []}
    return ra - {str(x) for x in t.get("nhom_cam") or []}


def chon_nhom(c: dict, con, t: dict, tin: dict, nhom_arg: str | None, cho_phep: set[str]) -> str:
    n = str(nhom_arg or "").strip()
    if not n or n == tin["group_id"]:
        dich = tin["group_id"]
    elif MA_NHOM.match(n):
        dich = n
    else:
        k = bo_dau(n)
        ung = sorted({g for g in cho_phep | {tin["group_id"]} if k and any(k in bo_dau(t) for t in cac_ten(con, g))})
        if not ung:
            raise TuChoi("nhom_khong_thay", nhom=n)
        if len(ung) > 1:
            bang = [g for g in ung if any(bo_dau(t) == k for t in cac_ten(con, g))]
            if len(bang) != 1:
                raise TuChoi("nhom_khong_ro", ung_vien=", ".join(ten_nhom(con, g) for g in ung[:8]))
            ung = bang
        dich = ung[0]
    if dich != tin["group_id"]:
        qt = [str(x) for x in t.get("nhom_quan_tri") or []]
        if tin["group_id"] not in qt:
            raise TuChoi("nhom_khac_ngoai_quan_tri", nhom_quan_tri=" / ".join(ten_nhom(con, g) for g in qt) or "nhóm quản trị")
    if dich not in cho_phep:
        raise TuChoi("nhom_khong_quyen", nhom=ten_nhom(con, dich))
    return dich


# ---------------------------------------------------------------- hộp gửi
def tha_phieu(c: dict, body: dict, cho_s: float) -> dict:
    box = Path(c["hop_gui"])
    ten = f"avt-{int(time.time() * 1000)}-{os.getpid()}"
    tmp = box / f"{ten}.tmp"
    tmp.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, box / f"{ten}.json")
    done = box / f"{ten}.done.json"
    han = time.time() + cho_s
    while time.time() < han:
        if done.exists():
            d = json.loads(done.read_text(encoding="utf-8"))
            try:
                done.unlink()
            except OSError:
                pass
            return d
        time.sleep(float(c.get("cho_buoc_giay", 1)))
    return {"ok": False, "khong_bien_nhan": True, "phieu": ten}


ten_nhom_dang_doi: dict = {}


def gateway_co_lenh(c: dict, chat_id: str) -> bool:
    """Phiếu dò: hai ảnh không có. Gateway có lệnh đổi ảnh trả 'cần đúng một ảnh'; bản cũ trả 'media not allowed'."""
    gia = [str(Path(c["thu_muc_anh"]) / "khong-co-1.png"), str(Path(c["thu_muc_anh"]) / "khong-co-2.png")]
    d = tha_phieu(c, {"op": "change_group_avatar", "chat_id": chat_id, "media": gia}, float(c.get("cho_do_giay", 60)))
    loi = str(d.get("error", ""))
    if "GIAM_SAT" in loi:   # gateway chặn mọi phiếu của nhóm chỉ giám sát trước khi xét lệnh
        raise TuChoi("nhom_chi_giam_sat", 4, nhom=ten_nhom_dang_doi.get("ten", chat_id))
    return "cần đúng một ảnh" in loi


# ---------------------------------------------------------------- chính
def chay(a, c: dict, tai=None) -> tuple[int, str]:
    con = so(c)
    nap_quet(c)
    tin = doc_tin(con, a.tin)
    if not tin:
        raise TuChoi("khong_tin", tin=a.tin)
    routes = doc_route(c["route_tu"])
    tro_ly = routes.get((tin["platform"], tin["group_id"])) or routes.get(("zalo-user", tin["group_id"]))
    if not tro_ly or tro_ly not in c["tro_ly"]:
        raise TuChoi("nhom_chua_bat")
    hh = os.environ.get("HERMES_HOME", "").rstrip("/")
    dang_chay = Path(hh).name if "/profiles/" in hh + "/" else None
    if dang_chay and dang_chay in c["tro_ly"] and dang_chay != tro_ly:
        raise TuChoi("sai_tro_ly")
    t = c["tro_ly"][tro_ly]
    chu_tin = bo_dau(tin["text"])
    if not any(bo_dau(k) in chu_tin for k in c["cum_lenh"]):
        raise TuChoi("khong_phai_lenh")
    duoc = {str(k): v for k, v in t["nguoi_duoc_lenh"].items()}
    if tin["sender_id"] not in duoc:
        raise TuChoi("khong_duoc_lenh", nguoi_duyet=t.get("goi_nguoi_duyet") or ", ".join(duoc.values()))
    phut = (time.time() - tin["ts"]) / 60
    if phut > float(c.get("tin_toi_da_phut", 30)):
        raise TuChoi("tin_cu", phut=int(phut))
    if any(r.get("tin") == tin["msg_id"] and r.get("trang_thai") in ("da_tha", "xong", "loi_zalo") for r in nhat_ky(c)):
        raise TuChoi("da_dung")
    cho_phep = nhom_cho_phep(c, t, routes, tro_ly)
    dich = chon_nhom(c, con, t, tin, a.nhom, cho_phep)
    ten = ten_nhom(con, dich)
    ten_nhom_dang_doi["ten"] = ten
    b, nguon = chon_anh(c, con, tin, dich, a, tai)
    kiem_noi_dung(b)
    vet = {"tro_ly": tro_ly, "tin": tin["msg_id"], "nhom_lenh": tin["group_id"], "nguoi": tin["sender_id"], "ten_nguoi": tin["sender_name"],
           "nhom": dich, "ten_nhom": ten, "nguon_anh": nguon}
    if a.thu:
        return 0, f"XEM TRƯỚC: sẽ đổi ảnh đại diện nhóm {ten} ({dich}) bằng ảnh {nguon}, lệnh của {tin['sender_name']} — chưa đổi gì."
    p = luu_anh(c, dich, b)
    vet["anh"] = str(p)
    if not gateway_co_lenh(c, dich):
        ghi_nhat_ky(c, {**vet, "trang_thai": "gateway_cu"})
        raise TuChoi("gateway_cu", 4)
    ghi_nhat_ky(c, {**vet, "trang_thai": "da_tha"})
    d = tha_phieu(c, {"op": "change_group_avatar", "chat_id": dich, "media": [str(p)]}, float(c.get("cho_bien_nhan_giay", 150)))
    if d.get("khong_bien_nhan"):
        ghi_nhat_ky(c, {**vet, "trang_thai": "khong_bien_nhan", "phieu": d.get("phieu")})
        raise TuChoi("khong_bien_nhan", 4)
    if not d.get("ok"):
        loi = str(d.get("error") or "")
        ghi_nhat_ky(c, {**vet, "trang_thai": "loi_zalo", "loi": loi[:200]})
        if any(loi.startswith(m) for m in MA_ZALO_KHONG_QUYEN):
            raise TuChoi("zalo_khong_quyen", 4, nhom=ten)
        if "nhom_chi_giam_sat" in loi or "GIAM_SAT" in loi:
            raise TuChoi("nhom_chi_giam_sat", 4, nhom=ten)
        raise TuChoi("zalo_loi", 4, loi=loi[:80])
    ghi_nhat_ky(c, {**vet, "trang_thai": "xong", "doi_that": d.get("doi_that")})
    if d.get("doi_that"):
        return 0, "ĐÃ ĐỔI: " + chu(c, "da_doi", nhom=ten) + "."
    return 0, "ĐÃ GỬI LỆNH: " + chu(c, "da_gui_chua_thay", nhom=ten) + "."


def main(argv=None, cfg: dict | None = None, tai=None) -> int:
    ap = argparse.ArgumentParser(description="Đổi ảnh đại diện nhóm Zalo theo lệnh trong nhóm")
    ap.add_argument("--tin", help="mã tin lệnh (message_id của khối Ngữ cảnh Zalo)")
    ap.add_argument("--nhom", help="nhóm đích (mã hoặc tên) — chỉ khi ra lệnh ở nhóm quản trị")
    ap.add_argument("--anh-chuan", action="store_true", help="dùng ảnh avatar chuẩn của nhóm trong thư viện")
    ap.add_argument("--thu", action="store_true", help="kiểm mọi chốt, không đổi gì")
    ap.add_argument("--kiem-cau-hinh", action="store_true")
    a = ap.parse_args(argv)
    c: dict = {}
    try:
        c = kiem_cfg(cfg) if cfg is not None else doc_cfg()
        if a.kiem_cau_hinh:
            print(f"OK: cấu hình hợp lệ — trợ lý: {', '.join(c['tro_ly'])}")
            return 0
        if not a.tin or not re.fullmatch(r"\d{5,25}", str(a.tin)):
            print("KHÔNG ĐỔI ĐƯỢC: thiếu --tin <mã tin lệnh> (số)")
            return 2
        ma, dong = chay(a, c, tai)
        print(dong)
        return ma
    except TuChoi as e:
        if e.khoa == "cau_hinh":
            print(f"KHÔNG ĐỔI ĐƯỢC: cấu hình sai — {e.bien.get('loi')}")
            return 2
        print("KHÔNG ĐỔI ĐƯỢC: " + chu(c, e.khoa, **e.bien) + ".")
        return e.ma
    except (OSError, sqlite3.Error, ValueError) as e:
        print(f"KHÔNG ĐỔI ĐƯỢC: lỗi máy — {str(e)[:160]}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
