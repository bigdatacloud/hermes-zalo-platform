"""Gom ảnh theo đợt trong nhóm chat → chạy MỘT lệnh đã cấu hình → gửi tệp lệnh tạo ra → hỏi dọn ảnh (module generic).

Lõi này chỉ biết các khái niệm chung: nhóm, ảnh, đợt, thời gian im lặng, lệnh, tệp kết quả, từ khóa đồng ý, TTL. Mọi đặc thù của
nơi dùng (id nhóm, thư mục, lệnh, tên tệp, chữ hiển thị, tên miền ảnh) nằm ở tệp cấu hình ``media-batch.json`` cạnh plugin
(đổi bằng biến môi trường ``ZALO_MEDIA_BATCH_FILE``; lược đồ xem ``examples/media-batch.example.json``). Thiếu / hỏng tệp = không gom
nhóm nào.

Tên cũ: ``media_batch.py`` ở gốc plugin (nay là shim —). Đổi tên: ``chay_lenh`` → ``run_command``,
``nap_cau_hinh`` → ``load_config``, ``tao_fetcher`` → ``make_fetcher`` (tên cũ còn là bí danh ở cuối tệp). Ngoài ba tên này, định danh, khoá
của ``media-batch.json``, khoá dict cấu hình đã chuẩn hoá['nhom'][…]['thu_muc']``…) và trạng
thái ``dot.json`` trên đĩa GIỮ NGUYÊN (chưa đổi sang tiếng Anh — đổi là đổi giao thức với nơi gọi ngoài và với đợt dở trên đĩa).

Vòng đời một đợt (trạng thái ghi ở ``<thu_muc>/<chat>/<yyyymmdd-hhmmss>/dot.json`` bằng tệp tạm + ``os.replace``):

    dang_gom  ảnh tới được tải NGAY về ``NNN.jpg`` (+ ``NNN.json`` = ``{"ts": <ms>}``). Nhóm im ``im_lang_giay`` thì đợt đóng
              (``dong: true``): chạy ``lenh`` (``{anh_dir}`` = thư mục đợt, ``{ra_tien_to}`` = tiền tố tệp đầu ra), gửi từng tệp
              lệnh trả về, xóa tệp tạm ngay sau khi gửi xong.
    da_gui    mọi tệp đã gửi, câu hỏi dọn ảnh chưa tới nhóm.
    da_hoi    đã hỏi (``hoi_luc``). Tin chữ khớp từ khóa đồng ý xóa MỌI đợt ``da_hoi`` của nhóm; quá ``ttl_gio`` kể từ ``hoi_luc``
              thì tự xóa. Đường lỗi (hết lượt thử lại) đặt ``bo_cuoc: true`` + ``loi_luc`` — KHÔNG bao giờ thành ``da_hoi``, nên chữ
              "đồng ý" không xóa được ảnh khi tệp chưa gửi tới; chỉ hết TTL tính từ ``loi_luc`` mới dọn.

Lệnh là chương trình bất kỳ, in MỘT dòng JSON ``{"<KHOA_TEP>":[{"file","trang","anh"}],"bo_qua":N,"loi":[…]}``; mỗi phần tử là một
tệp cần gửi (``file`` tuyệt đối, hoặc tương đối so với thư mục chứa ``{ra_tien_to}``; phải nằm trong thư mục đợt).

An toàn: chỉ xóa bên trong ``thu_muc`` (kiểm realpath, từ chối đường dẫn ngoài / liên kết tượng trưng); tải ảnh chỉ https + tên miền
trong ``cdn_hop_le``, trần ``anh_toi_da_mb``, không theo chuyển hướng ra ngoài danh sách; log chỉ ghi số đếm / loại lỗi — KHÔNG ghi
URL, tên người, nội dung tin. Mọi lỗi đĩa / gửi / lệnh đều bị chặn lại ở đây (không ném ra adapter).

Chỉ dùng thư viện chuẩn; chạy trên Python 3.10+.
"""

from __future__ import annotations

import asyncio
import http.client
import itertools
import json
import logging
import os
import re
import shutil
import signal
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path, PurePosixPath
from typing import Any, Awaitable, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

logger = logging.getLogger(__name__)

PLUGIN_DIR = Path(__file__).resolve().parent.parent   # gốc plugin (cha của features/) — media-batch.json mặc định nằm ở đây

PHIEN_BAN = 1
KHOA_TEP = "pdfs"   # khóa danh sách tệp trong phản hồi của lệnh (hợp đồng với lệnh cấu hình)
KHOA_CHU = ("gui_bao_cao", "hoi_xoa", "da_xoa", "tu_xoa", "loi_gui", "khong_tai_duoc")
TRANG_THAI = ("dang_gom", "da_gui", "da_hoi")
TEN_DOT_RE = re.compile(r"^\d{8}-\d{6}(?:-\d{1,3})?$")
CHAT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TEN_ANH_RE = re.compile(r"^(\d{3})\.(?:jpg|png|webp)$")
TEN_JSON_RE = re.compile(r"^(\d{3})\.json$")
MAU_RA_RE = re.compile(r"^[A-Za-z0-9_{}-][A-Za-z0-9._{}-]{0,79}$")
DUOI_ANH_RE = re.compile(r"\.(?:jpe?g|png|webp)$", re.IGNORECASE)
TEN_TEP_DOT = "dot.json"
TEN_TEP_DA_THAY = "seen.json"     # sổ chống trùng theo message_id, mỗi nhóm một tệp ngay dưới <thu_muc>/<chat>/
SO_ID_NHO = 500                   # số message_id gần nhất mỗi nhóm được nhớ
TEN_THU_MUC_RA = "ra"
CHAN_STDOUT_BYTE = 1024 * 1024    # trần stdout của lệnh con
ENV_LENH_CON = ("PATH", "LANG", "LC_ALL", "HOME", "TMPDIR", "TZ")   # chỉ các biến này được chuyển cho lệnh con
ENV_LENH_CON_WINDOWS = ("SYSTEMROOT", "TEMP", "TMP")                # Python trên Windows không khởi động nếu thiếu SYSTEMROOT
TOI_DA_ANH_MOI_DOT = 999          # NNN rộng 3 chữ số
SO_TAI_SONG_SONG = 4              # số ảnh tải đồng thời (toàn module)
GIAN_CACH_BAO_LOI_GIAY = 300.0    # lỗi đĩa: không báo nhóm dày hơn mức này
NGHI_SAU_LOI_BAT_NGO_GIAY = 60.0  # lỗi ngoài dự kiến khi xử lý một đợt: nghỉ rồi mới thử lại
MAC_DINH = {
    "im_lang_giay": 60.0,
    "ttl_gio": 24.0,
    "dong_y_toi_da_ky_tu": 30,
    "dong_y_tu_dem": [],              # từ đệm được phép đứng cạnh từ khóa đồng ý ("xóa ĐI", "ok ANH") — rỗng = chỉ nhận đúng từ khóa
    "bao_dang_soan": False,           # true = gõ "đang soạn tin" trong lúc gom ảnh / dựng tệp (nhóm bị bỏ qua trước LLM không có lượt nào gõ hộ)
    "anh_toi_da_mb": 20.0,
    "thu_lai_giay": [60.0, 180.0, 600.0],
    "lenh_het_gio_giay": 180.0,
    "lech_gio": 0.0,
    "mau_ra": "{dot}",
}

_DEM = itertools.count()


class LoiTaiAnh(Exception):
    """Tải ảnh bị từ chối vì lý do an toàn / kích cỡ (không thử lại)."""


class Sender(Protocol):
    async def send_text(self, chat_id: str, text: str) -> bool: ...

    async def send_file(self, chat_id: str, path: str, caption: str) -> bool: ...

    # Tùy chọn: ``async def typing(self, chat_id: str) -> None`` — báo "đang soạn tin" (bên gửi không có hàm này thì nhip_go bỏ qua).


# --------------------------------------------------------------------------- cấu hình


def _so(v: Any, mac_dinh: float, *, cho_am: bool = False) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return float(mac_dinh)
    if x != x or x in (float("inf"), float("-inf")):
        return float(mac_dinh)
    if x <= 0 and not (cho_am and x < 0):
        return float(mac_dinh) if x < 0 or not cho_am and x == 0 else x
    return x


def _tuyet_doi(p: str) -> bool:
    return os.path.isabs(p) or PurePosixPath(p).is_absolute()


def _cdn_chuan(ds: Any) -> List[str]:
    out: List[str] = []
    for s in ds if isinstance(ds, list) else []:
        if isinstance(s, str) and s.strip():
            s = s.strip().lower()
            out.append(s if s.startswith(".") else "." + s)
    return out


def _chuan_hoa_nhom(chat_id: str, raw: Any) -> Optional[Dict[str, Any]]:
    """Kiểm + điền mặc định kỹ thuật cho MỘT nhóm. Sai → None (bỏ nhóm đó, giữ nhóm khác)."""
    def bo(ly_do: str) -> None:
        logger.warning("media_batch: nhóm %s bị bỏ — %s", chat_id, ly_do)
        return None

    if not CHAT_ID_RE.match(chat_id):
        return bo("id nhóm không hợp lệ")
    if not isinstance(raw, dict):
        return bo("cấu hình nhóm không phải object")
    thu_muc = raw.get("thu_muc")
    if not isinstance(thu_muc, str) or not thu_muc.strip() or not _tuyet_doi(thu_muc.strip()):
        return bo("thu_muc phải là đường dẫn tuyệt đối")
    thu_muc = thu_muc.strip()
    if len(Path(thu_muc).parts) < 2:
        return bo("thu_muc không được là thư mục gốc")
    lenh = raw.get("lenh")
    if (not isinstance(lenh, list) or not lenh or not all(isinstance(a, str) and a for a in lenh)
            or not any("{anh_dir}" in a for a in lenh) or not any("{ra_tien_to}" in a for a in lenh)):
        return bo("lenh phải là danh sách chuỗi có {anh_dir} và {ra_tien_to}")
    chu = raw.get("chu")
    if not isinstance(chu, dict) or not all(isinstance(chu.get(k), str) and chu.get(k) for k in KHOA_CHU):
        return bo("chu thiếu khóa: cần " + ", ".join(KHOA_CHU))
    dong_y = raw.get("dong_y")
    if not isinstance(dong_y, list) or not any(isinstance(k, str) and _tu(k) for k in dong_y):
        return bo("dong_y phải là danh sách từ khóa không rỗng")
    cdn = _cdn_chuan(raw.get("cdn_hop_le"))
    if not cdn:
        return bo("cdn_hop_le phải là danh sách đuôi tên miền không rỗng")
    mau_ra = raw.get("mau_ra", MAC_DINH["mau_ra"])
    if not isinstance(mau_ra, str) or not MAU_RA_RE.match(mau_ra) or ".." in mau_ra:
        return bo("mau_ra không hợp lệ")
    lich = raw.get("thu_lai_giay")
    if isinstance(lich, list):
        lich = [float(x) for x in lich if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0]
    else:
        lich = list(MAC_DINH["thu_lai_giay"])
    lech = raw.get("lech_gio", MAC_DINH["lech_gio"])
    lech = float(lech) if isinstance(lech, (int, float)) and not isinstance(lech, bool) and abs(lech) <= 14 else 0.0
    return {
        "thu_muc": thu_muc,
        "im_lang_giay": _so(raw.get("im_lang_giay"), MAC_DINH["im_lang_giay"]),
        "ttl_gio": _so(raw.get("ttl_gio"), MAC_DINH["ttl_gio"]),
        "lenh": list(lenh),
        "dong_y": [k for k in dong_y if isinstance(k, str)],
        "dong_y_toi_da_ky_tu": max(1, int(_so(raw.get("dong_y_toi_da_ky_tu"), MAC_DINH["dong_y_toi_da_ky_tu"]))),
        "dong_y_tu_dem": ([k for k in raw["dong_y_tu_dem"] if isinstance(k, str)] if isinstance(raw.get("dong_y_tu_dem"), list)
                          else list(MAC_DINH["dong_y_tu_dem"])),
        "bao_dang_soan": raw.get("bao_dang_soan") is True,
        "cdn_hop_le": cdn,
        "anh_toi_da_mb": _so(raw.get("anh_toi_da_mb"), MAC_DINH["anh_toi_da_mb"]),
        "thu_lai_giay": lich,
        "lenh_het_gio_giay": _so(raw.get("lenh_het_gio_giay"), MAC_DINH["lenh_het_gio_giay"]),
        "lech_gio": lech,
        "mau_ra": mau_ra,
        "chu": {k: str(v) for k, v in chu.items() if isinstance(v, str)},
    }


def load_config(path: Optional[Path] = None) -> Dict[str, Any]:
    """Đọc media-batch.json → {"nhom": {chat_id: cấu hình đã chuẩn hóa}, "nguon": str}.

    Thiếu / hỏng / sai ``phien_ban`` → ``{"nhom": {}}`` (không sập). Từng nhóm sai bị bỏ riêng, nhóm tốt vẫn giữ.
    """
    duong = Path(path or os.getenv("ZALO_MEDIA_BATCH_FILE") or PLUGIN_DIR / "media-batch.json")
    rong: Dict[str, Any] = {"nhom": {}, "nguon": str(duong)}
    try:
        j = json.loads(duong.read_text(encoding="utf-8"))
        if not isinstance(j, dict) or j.get("phien_ban") != PHIEN_BAN or not isinstance(j.get("nhom"), dict):
            raise ValueError("cần phien_ban 1 + nhom{}")
    except FileNotFoundError:
        logger.info("media_batch: không có %s — không gom nhóm nào", duong)
        return rong
    except Exception as exc:  # noqa: BLE001 — cấu hình hỏng không được làm sập adapter
        logger.warning("media_batch: %s hỏng (%s) — không gom nhóm nào", duong, exc)
        return rong
    nhom: Dict[str, Any] = {}
    for cid, g in j["nhom"].items():
        c = _chuan_hoa_nhom(str(cid), g)
        if c is not None:
            nhom[str(cid)] = c
    return {"nhom": nhom, "nguon": str(duong)}


# --------------------------------------------------------------------------- tiện ích thuần


def _bo_dau(s: Any) -> str:
    s = unicodedata.normalize("NFD", str(s).casefold())
    return "".join(c for c in s if unicodedata.category(c) != "Mn").replace("đ", "d")


def _tu(s: Any) -> List[str]:
    return re.findall(r"[^\W_]+", _bo_dau(s))


def _bo_mention(text: str, mentions: Any) -> str:
    """Cắt các đoạn @mention (theo ``pos`` / ``len`` sidecar báo) khỏi tin. Thông tin mention hỏng / lệch → bỏ qua đoạn đó, không ném lỗi."""
    s = str(text or "")
    doan = []
    for m in mentions if isinstance(mentions, (list, tuple)) else []:
        if not isinstance(m, dict):
            continue
        pos, dai = m.get("pos"), m.get("len")
        if (isinstance(pos, int) and isinstance(dai, int) and not isinstance(pos, bool) and not isinstance(dai, bool)
                and pos >= 0 and dai > 0 and pos + dai <= len(s)):
            doan.append((pos, pos + dai))
    for a, b in sorted(doan, reverse=True):
        s = s[:a] + " " + s[b:]
    return s


def la_dong_y(text: str, cfg: Dict[str, Any], mentions: Any = None) -> bool:
    """True khi tin (sau khi cắt @mention, ≤ dong_y_toi_da_ky_tu ký tự) là một từ khóa đồng ý, kèm nhiều nhất các TỪ ĐỆM khai trong
    ``dong_y_tu_dem`` ("xóa đi", "ok anh") — không phân biệt hoa thường / dấu / dấu câu.

    Vẫn khắt khe: một từ lạ bất kỳ ("chưa", "không", "đừng", "hôm nay", "giữ ảnh 3"…) là KHÔNG — xóa nhầm đắt hơn trả lời thêm một lần.
    Không khai từ đệm = chỉ nhận đúng từ khóa (như bản đầu). Ca thật người dùng trả lời "@<tên trợ lý> xóa đi" bị bản đầu từ chối.
    """
    t = _bo_mention(text, mentions).strip()
    toi_da = cfg.get("dong_y_toi_da_ky_tu") or MAC_DINH["dong_y_toi_da_ky_tu"]
    if not t or len(t) > toi_da:
        return False
    tu = _tu(t)
    if not tu:
        return False
    dem = {w for k in cfg.get("dong_y_tu_dem") or [] for w in _tu(k)}
    for khoa in (_tu(k) for k in cfg.get("dong_y") or []):
        n = len(khoa)
        for i in range(len(tu) - n + 1) if n else ():
            if tu[i:i + n] == khoa and all(w in dem for w in tu[:i] + tu[i + n:]):
                return True
    return False


def _host_khop(host: Optional[str], cdn_hop_le: Optional[Sequence[str]]) -> bool:
    h = (host or "").lower().rstrip(".")
    if not h:
        return False
    for s in cdn_hop_le or ():
        s = str(s).strip().lower()
        if not s:
            continue
        if not s.startswith("."):
            s = "." + s
        if h == s[1:] or h.endswith(s):
            return True
    return False


def _chuan_url(url: Any, cdn_hop_le: Optional[Sequence[str]]) -> Optional[str]:
    """https + tên miền trong danh sách + không user:pass + cổng 443; ngược lại None."""
    if not isinstance(url, str):
        return None
    u = url.strip()
    if not u or len(u) > 2048 or re.search(r"[\s\x00-\x1f\x7f]", u):
        return None
    try:
        p = urllib.parse.urlsplit(u)
        host, port = p.hostname, p.port
    except ValueError:
        return None
    if p.scheme.lower() != "https" or not host or p.username is not None or p.password is not None:
        return None
    if port not in (None, 443):
        return None
    return u if _host_khop(host, cdn_hop_le) else None


def anh_url(m: Dict[str, Any], cdn_hop_le: Sequence[str]) -> Optional[str]:
    """URL ảnh cần tải của một tin, hoặc None.

    Tin ``msg_type == "chat.photo"``: url loại ``link`` (ảnh gốc), thiếu thì ``thumb``. Tin khác: chỉ nhận url có đuôi ảnh
    (jpg / jpeg / png / webp). Mọi url phải https + tên miền trong ``cdn_hop_le``.
    """
    if not isinstance(m, dict):
        return None
    media = [it for it in (m.get("media") or []) if isinstance(it, dict)]
    if str(m.get("msg_type") or "") == "chat.photo":
        for loai in ("link", "thumb"):
            for it in media:
                if str(it.get("type") or "").lower() == loai:
                    ok = _chuan_url(it.get("url"), cdn_hop_le)
                    if ok:
                        return ok
        return None
    for it in media:
        u = it.get("url")
        if not isinstance(u, str):
            continue
        try:
            duong = urllib.parse.urlsplit(u.strip()).path
        except ValueError:
            continue
        if DUOI_ANH_RE.search(duong):
            ok = _chuan_url(u, cdn_hop_le)
            if ok:
                return ok
    return None


def _duoi_anh(than: Any, content_type: str, toi_da_byte: int) -> str:
    """Đuôi tệp theo nội dung (ưu tiên chữ ký đầu tệp, rồi Content-Type). GIF / rỗng / quá cỡ / lạ → ValueError."""
    if not isinstance(than, (bytes, bytearray)) or not than:
        raise ValueError("rỗng")
    if len(than) > toi_da_byte:
        raise ValueError("quá cỡ")
    dau = bytes(than[:12])
    if dau[:6] in (b"GIF87a", b"GIF89a"):
        raise ValueError("gif")
    if dau[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if dau[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if dau[:4] == b"RIFF" and dau[8:12] == b"WEBP":
        return ".webp"
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    duoi = {"image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(ct)
    if not duoi:
        raise ValueError("không phải ảnh được hỗ trợ")
    return duoi


def _ten_loi(exc: BaseException) -> str:
    """Tên loại lỗi (+ mã HTTP / errno) — KHÔNG kèm thông điệp (thông điệp urllib hay chứa URL)."""
    ma = getattr(exc, "code", None) or getattr(exc, "errno", None)
    return f"{type(exc).__name__}:{ma}" if isinstance(ma, int) else type(exc).__name__


class _Rong(dict):
    def __missing__(self, k: str) -> str:
        return "{" + k + "}"


def _dinh_dang(mau: str, **kw: Any) -> str:
    try:
        return str(mau).format_map(_Rong(kw))
    except (ValueError, IndexError, KeyError, AttributeError):
        return str(mau)


def _so_nguyen(v: Any) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def _id_tin(m: Dict[str, Any]) -> str:
    """message_id của tin dạng chuỗi không rỗng, hoặc "" khi thiếu (thiếu → không chống trùng)."""
    v = m.get("message_id")
    if isinstance(v, bool):
        return ""
    if isinstance(v, int):
        v = str(v)
    v = v.strip() if isinstance(v, str) else ""
    return v if len(v) <= 200 else ""


# --------------------------------------------------------------------------- tệp / đĩa


def _ghi_nguyen_tu(duong: Path, du_lieu: bytes) -> None:
    tmp = duong.with_name(f"{duong.name}.{os.getpid()}.{next(_DEM)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(du_lieu)
        os.replace(tmp, duong)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _ghi_json(duong: Path, obj: Any) -> None:
    _ghi_nguyen_tu(duong, json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _doc_json(duong: Path) -> Any:
    try:
        return json.loads(Path(duong).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def trong_thu_muc(goc: Any, dich: Any) -> bool:
    """True khi ``dich`` (sau khi giải realpath) nằm BÊN TRONG ``goc`` và không trùng ``goc``."""
    try:
        g = os.path.normcase(os.path.realpath(str(goc)))
        d = os.path.normcase(os.path.realpath(str(dich)))
        return g != d and os.path.commonpath([g, d]) == g
    except (ValueError, OSError):
        return False


def _dot_moi(now: float) -> Dict[str, Any]:
    return {
        "phien_ban": PHIEN_BAN, "trang_thai": "dang_gom", "bat_dau": now, "anh_cuoi": now, "so_tiep": 1, "so_anh": 0,
        "bo_qua": 0, "bo_qua_lenh": 0, "lan_thu": 0, "hoi_luc": None, "dong": False, "bo_cuoc": False,
        "thu_lai_luc": None, "loi_luc": None,
    }


# --------------------------------------------------------------------------- tải ảnh thật


class _ChuyenHuong(urllib.request.HTTPRedirectHandler):
    """Chỉ theo chuyển hướng tới tên miền trong danh sách; không hạ https xuống http."""

    def __init__(self, cdn_hop_le: Optional[Sequence[str]], scheme_goc: str) -> None:
        super().__init__()
        self._cdn = list(cdn_hop_le or [])
        self._scheme_goc = scheme_goc

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        try:
            p = urllib.parse.urlsplit(newurl)
            host = p.hostname
        except ValueError:
            raise LoiTaiAnh("chuyển hướng không hợp lệ") from None
        if (p.scheme not in ("http", "https") or (p.scheme == "http" and self._scheme_goc != "http")
                or p.username is not None or not _host_khop(host, self._cdn)):
            raise LoiTaiAnh("chuyển hướng ra ngoài danh sách cho phép")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def tai_anh(url: str, toi_da_byte: int, cdn_hop_le: Optional[Sequence[str]] = None, *,
            thu_lai: int = 3, nghi_giay: float = 0.35, han_giay: float = 25.0, tong_giay: float = 90.0) -> Tuple[bytes, str]:
    """Tải một ảnh (ĐỒNG BỘ, chặn luồng — gọi qua ``tai_anh_bat_dong_bo`` / ``make_fetcher`` trong vòng asyncio).

    Trả (nội dung, content-type). Quá ``toi_da_byte`` → LoiTaiAnh. Chuyển hướng chỉ được tới tên miền trong ``cdn_hop_le``
    (rỗng / None = từ chối mọi chuyển hướng). Thử lại ``thu_lai`` lần với 5xx / 404 / 408 / 429 / lỗi mạng; 4xx khác thì dừng ngay.
    Việc kiểm https + tên miền của URL đầu vào thuộc ``anh_url`` — ở đây chỉ chặn giao thức ngoài http(s).
    """
    try:
        p = urllib.parse.urlsplit(str(url or "").strip())
        host = p.hostname
    except ValueError:
        raise LoiTaiAnh("địa chỉ không hợp lệ") from None
    if p.scheme not in ("http", "https") or not host:
        raise LoiTaiAnh("giao thức hoặc địa chỉ không hợp lệ")
    opener = urllib.request.build_opener(_ChuyenHuong(cdn_hop_le, p.scheme))
    han = time.monotonic() + tong_giay
    loi_cuoi: Optional[BaseException] = None
    lan_toi_da = max(1, int(thu_lai))
    for lan in range(lan_toi_da):
        try:
            req = urllib.request.Request(str(url).strip(), headers={"User-Agent": "Mozilla/5.0", "Referer": "https://zalo.me/"})
            with opener.open(req, timeout=han_giay) as resp:
                dai = (resp.headers.get("Content-Length") or "").strip()
                if dai.isdigit() and int(dai) > toi_da_byte:
                    raise LoiTaiAnh("quá cỡ")
                buf = bytearray()
                while True:
                    khuc = resp.read(65536)
                    if not khuc:
                        break
                    buf += khuc
                    if len(buf) > toi_da_byte:
                        raise LoiTaiAnh("quá cỡ")
                    if time.monotonic() > han:
                        raise LoiTaiAnh("quá thời gian tải")
                ct = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                return bytes(buf), ct
        except LoiTaiAnh:
            raise
        except urllib.error.HTTPError as exc:
            loi_cuoi = exc
            if exc.code < 500 and exc.code not in (404, 408, 429):
                raise
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            loi_cuoi = exc
        if lan + 1 < lan_toi_da:
            time.sleep(nghi_giay * (lan + 1))
    raise loi_cuoi or LoiTaiAnh("không tải được")


async def tai_anh_bat_dong_bo(url: str, toi_da_byte: int, cdn_hop_le: Optional[Sequence[str]] = None, **kw: Any) -> Tuple[bytes, str]:
    return await asyncio.to_thread(tai_anh, url, toi_da_byte, cdn_hop_le, **kw)


def make_fetcher(config: Dict[str, Any], **kw: Any) -> Callable[[str, int], Awaitable[Tuple[bytes, str]]]:
    """Fetcher bất đồng bộ cho ``MediaBatch``: ``await fetcher(url, toi_da_byte) -> (bytes, content_type)``.

    Danh sách tên miền cho phép chuyển hướng = hợp của ``cdn_hop_le`` mọi nhóm trong ``config``.
    """
    hop = sorted({s for g in (config.get("nhom") or {}).values() for s in (g.get("cdn_hop_le") or [])})

    async def fetcher(url: str, toi_da_byte: int) -> Tuple[bytes, str]:
        return await tai_anh_bat_dong_bo(url, toi_da_byte, hop, **kw)

    return fetcher


# --------------------------------------------------------------------------- lệnh con


def _giet_lenh(proc: "asyncio.subprocess.Process") -> None:
    """KILL lệnh con (POSIX: cả nhóm tiến trình — lệnh được tạo với start_new_session nên pgid == pid)."""
    if proc.returncode is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass
    except OSError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass


async def _don_lenh(proc: "asyncio.subprocess.Process") -> None:
    """Giết lệnh con rồi XẢ CẠN stdout và chờ nó thoát.

    Xả cạn là bắt buộc: Python ≥ 3.12 chỉ coi tiến trình là xong khi mọi ống đã ngắt; nếu ngừng đọc giữa chừng thì ống còn dữ liệu bị
    tạm dừng và ``wait()`` treo mãi. Có hạn giờ để chuyện dọn dẹp không bao giờ chặn nhịp tick; lỗi / hủy lần hai khi dọn không che lỗi gốc.
    """
    _giet_lenh(proc)

    async def xa() -> None:
        while await proc.stdout.read(65536):
            pass
        await proc.wait()

    try:
        await asyncio.wait_for(xa(), 10)
    except BaseException:  # noqa: BLE001
        pass


async def run_command(argv: List[str]) -> Dict[str, Any]:
    """Chạy ``argv`` (KHÔNG qua shell) và trả object JSON ở DÒNG KHÔNG RỖNG CUỐI của stdout. Dùng làm ``runner`` của MediaBatch.

    - stdin = /dev/null; stderr bỏ (không đọc, không log); env chỉ gồm ``ENV_LENH_CON`` lấy từ môi trường hiện tại — khóa API của
      tiến trình mẹ KHÔNG chuyển cho lệnh con.
    - mã thoát ≠ 0 / stdout rỗng / dòng cuối không phải JSON object / stdout quá ``CHAN_STDOUT_BYTE`` → ``RuntimeError`` chỉ nêu loại
      lỗi + mã thoát (không bao giờ kèm nội dung stdout).
    - bị hủy (``asyncio.wait_for`` quá giờ, hủy tác vụ) hoặc lỗi giữa chừng → KILL lệnh con, chờ nó thoát, rồi ném lại lỗi gốc:
      không để tiến trình mồ côi.
    """
    cho_phep = ENV_LENH_CON + (ENV_LENH_CON_WINDOWS if os.name == "nt" else ())
    env = {k: os.environ[k] for k in cho_phep if k in os.environ}
    kw: Dict[str, Any] = {"start_new_session": True} if os.name == "posix" else {}
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env=env, **kw)
    except OSError as exc:
        raise RuntimeError(f"không chạy được lệnh ({type(exc).__name__})") from None
    try:
        buf = bytearray()
        while True:
            khuc = await proc.stdout.read(65536)
            if not khuc:
                break
            buf += khuc
            if len(buf) > CHAN_STDOUT_BYTE:
                raise RuntimeError("stdout của lệnh quá cỡ")
        ma = await proc.wait()
    except BaseException:
        await _don_lenh(proc)
        raise
    if ma != 0:
        raise RuntimeError(f"lệnh thoát với mã {ma}")
    dong = [d for d in bytes(buf).decode("utf-8", "replace").splitlines() if d.strip()]
    if not dong:
        raise RuntimeError("stdout của lệnh rỗng")
    try:
        kq = json.loads(dong[-1])
    except ValueError:
        raise RuntimeError("dòng cuối stdout không phải JSON") from None
    if not isinstance(kq, dict):
        raise RuntimeError("dòng cuối stdout không phải JSON object")
    return kq


# --------------------------------------------------------------------------- MediaBatch


class MediaBatch:
    """Bộ gom đợt. Mọi trạng thái ở đĩa; trong bộ nhớ chỉ có khóa theo chat, đếm ảnh đang tải và tập đợt đang xử lý.

    ``fetcher(url, toi_da_byte)`` → ``(bytes, content_type)``; ``runner(argv)`` → ``dict`` phản hồi của lệnh (xem docstring module);
    ``sender`` theo ``Sender``; ``clock()`` → epoch giây (mọi mốc thời gian ghi đĩa lấy từ đây).
    """

    def __init__(self, cau_hinh: Dict[str, Any], *,
                 fetcher: Callable[[str, int], Awaitable[Tuple[bytes, str]]],
                 runner: Callable[[List[str]], Awaitable[Dict[str, Any]]],
                 sender: Sender, clock: Callable[[], float] = time.time) -> None:
        self.nhom: Dict[str, Dict[str, Any]] = {}
        for cid, g in ((cau_hinh or {}).get("nhom") or {}).items():
            c = _chuan_hoa_nhom(str(cid), g)
            if c is not None:
                self.nhom[str(cid)] = c
        self.fetcher = fetcher
        self.runner = runner
        self.sender = sender
        self.clock = clock
        self._khoa: Dict[str, asyncio.Lock] = {}
        self._bay: Dict[Tuple[str, str], int] = {}        # ảnh đang tải theo đợt
        self._xu_ly: set = set()                          # đợt đang được tick xử lý (ngoài khóa)
        self._nghi: Dict[Tuple[str, str], float] = {}     # đợt vừa lỗi ngoài dự kiến: chờ tới mốc này
        self._bao_loi_luc: Dict[str, float] = {}
        self._da_thay: Dict[str, "OrderedDict[str, float]"] = {}   # nhóm → vòng message_id đã nhận (nạp lười từ seen.json)
        self._tai_sem: Optional[asyncio.Semaphore] = None

    # ---- tiện ích nội bộ -------------------------------------------------

    def co_nhom(self, chat_id: str) -> bool:
        return str(chat_id) in self.nhom

    def _khoa_chat(self, chat: str) -> asyncio.Lock:
        k = self._khoa.get(chat)
        if k is None:
            k = self._khoa[chat] = asyncio.Lock()
        return k

    def _sem(self) -> asyncio.Semaphore:
        if self._tai_sem is None:
            self._tai_sem = asyncio.Semaphore(SO_TAI_SONG_SONG)
        return self._tai_sem

    @staticmethod
    def _goc(cfg: Dict[str, Any]) -> Path:
        return Path(cfg["thu_muc"])

    def _chat_dir(self, cfg: Dict[str, Any], chat: str) -> Path:
        return self._goc(cfg) / chat

    def _ha_bay(self, key: Tuple[str, str]) -> None:
        n = self._bay.get(key, 0) - 1
        if n > 0:
            self._bay[key] = n
        else:
            self._bay.pop(key, None)

    def _vong_da_thay(self, cfg: Dict[str, Any], chat: str) -> "OrderedDict[str, float]":
        """Vòng message_id đã nhận của nhóm. Nạp lần đầu từ seen.json; tệp thiếu / hỏng / sai hình dạng → rỗng (không sập)."""
        s = self._da_thay.get(chat)
        if s is None:
            s = OrderedDict()
            j = _doc_json(self._chat_dir(cfg, chat) / TEN_TEP_DA_THAY)
            ds = j.get("ids") if isinstance(j, dict) else None
            for it in ds if isinstance(ds, list) else []:
                if (isinstance(it, list) and len(it) == 2 and isinstance(it[0], str) and it[0]
                        and isinstance(it[1], (int, float)) and not isinstance(it[1], bool)):
                    s[it[0]] = float(it[1])
            while len(s) > SO_ID_NHO:
                s.popitem(last=False)
            self._da_thay[chat] = s
        return s

    def _ghi_da_thay(self, cfg: Dict[str, Any], chat: str, mid: str, now: float) -> None:
        """Ghi nhớ ``mid`` (bền, nguyên tử). Chỉ chứa id + mốc thời gian — không URL, không tên người, không nội dung."""
        s = self._vong_da_thay(cfg, chat)
        s[mid] = now
        s.move_to_end(mid)
        while len(s) > SO_ID_NHO:
            s.popitem(last=False)
        try:
            _ghi_json(self._chat_dir(cfg, chat) / TEN_TEP_DA_THAY, {"phien_ban": PHIEN_BAN, "ids": [[k, v] for k, v in s.items()]})
        except OSError as exc:   # sổ trong bộ nhớ vẫn chống trùng trong lần chạy này; ảnh không được mất vì sổ
            logger.warning("media_batch: ghi sổ chống trùng lỗi chat=%s (%s)", chat, _ten_loi(exc))

    @staticmethod
    def _dem_anh(p: Path) -> int:
        try:
            return sum(1 for x in os.listdir(p) if TEN_ANH_RE.match(x))
        except OSError:
            return 0

    def _ghi_dot(self, p: Path, dot: Dict[str, Any]) -> None:
        _ghi_json(p / TEN_TEP_DOT, dot)

    def _doc_dot(self, p: Path) -> Optional[Dict[str, Any]]:
        dot = _doc_json(p / TEN_TEP_DOT)
        if isinstance(dot, dict) and dot.get("trang_thai") in TRANG_THAI:
            for k, v in _dot_moi(0).items():
                dot.setdefault(k, v)
            return dot
        return self._dung_lai_dot(p)

    def _dung_lai_dot(self, p: Path) -> Optional[Dict[str, Any]]:
        """dot.json thiếu / hỏng → dựng lại từ các tệp ảnh còn trên đĩa (không mất ảnh). Không có tệp nào → None."""
        try:
            ten = os.listdir(p)
        except OSError:
            return None
        anh = [x for x in ten if TEN_ANH_RE.match(x)]
        mang = anh + [x for x in ten if TEN_JSON_RE.match(x)]
        if not mang:
            return None
        now = self.clock()
        try:
            mt = [os.path.getmtime(p / x) for x in mang]
        except OSError:
            mt = [now]
        dot = _dot_moi(min(min(mt), now))
        dot["anh_cuoi"] = min(max(mt), now)
        dot["so_tiep"] = max(int(x[:3]) for x in mang) + 1
        dot["so_anh"] = len(anh)
        try:
            self._ghi_dot(p, dot)
        except OSError:
            pass
        return dot

    def _liet_ke(self, cfg: Dict[str, Any], chat: str) -> List[Tuple[str, Path, Dict[str, Any]]]:
        d = self._chat_dir(cfg, chat)
        try:
            ten_ds = sorted(os.listdir(d))
        except OSError:
            return []
        out = []
        for ten in ten_ds:
            if not TEN_DOT_RE.match(ten):
                continue
            p = d / ten
            if os.path.islink(p) or not p.is_dir():
                continue
            dot = self._doc_dot(p)
            if dot is None:
                try:
                    os.rmdir(p)   # thư mục đợt trống mồ côi
                except OSError:
                    pass
                continue
            out.append((ten, p, dot))
        return out

    def _don_json_mo_coi(self, p: Path, dot: Dict[str, Any]) -> int:
        """NNN.json không có ảnh = tải dở (chỉ gọi khi đợt không còn ảnh đang tải). Xóa + tính vào ``bo_qua``."""
        n = 0
        try:
            ten = os.listdir(p)
        except OSError:
            return 0
        co_anh = {x[:3] for x in ten if TEN_ANH_RE.match(x)}
        for x in ten:
            m = TEN_JSON_RE.match(x)
            if m and m.group(1) not in co_anh:
                try:
                    os.unlink(p / x)
                    n += 1
                except OSError:
                    pass
        if n:
            dot["bo_qua"] = int(dot.get("bo_qua") or 0) + n
        return n

    def _ten_dot_moi(self, cfg: Dict[str, Any], chat: str, now: float) -> str:
        goc = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now + cfg["lech_gio"] * 3600))
        d = self._chat_dir(cfg, chat)
        ten, i = goc, 1
        while (d / ten).exists() and i < 999:
            i += 1
            ten = f"{goc}-{i}"
        return ten

    def _mo_hoac_tao(self, cfg: Dict[str, Any], chat: str, now: float) -> Tuple[str, Path, Dict[str, Any]]:
        """Đợt đang gom của chat (chưa đóng, còn trong khoảng im lặng hoặc còn ảnh đang tải), không có thì tạo đợt mới."""
        for ten, p, dot in reversed(self._liet_ke(cfg, chat)):
            if dot["trang_thai"] == "dang_gom" and not dot.get("dong") and not dot.get("bo_cuoc"):
                if self._bay.get((chat, ten), 0) > 0 or now - float(dot["anh_cuoi"]) < cfg["im_lang_giay"]:
                    return ten, p, dot
                break
        ten = self._ten_dot_moi(cfg, chat, now)
        p = self._chat_dir(cfg, chat) / ten
        os.makedirs(p, mode=0o700, exist_ok=True)
        for q in (self._goc(cfg), p.parent, p):
            try:
                os.chmod(q, 0o700)
            except OSError:
                pass
        dot = _dot_moi(now)
        try:
            self._ghi_dot(p, dot)
        except OSError:
            try:
                os.rmdir(p)
            except OSError:
                pass
            raise
        return ten, p, dot

    def _xoa_cay(self, cfg: Dict[str, Any], path: Path, *, sau_toi_thieu: int = 1) -> bool:
        """Xóa cả cây ``path`` — CHỈ khi nó nằm trong thu_muc, không phải liên kết, đủ sâu (đợt = chat/đợt → 2)."""
        goc = self._goc(cfg)
        ok = not os.path.islink(path) and trong_thu_muc(goc, path)
        if ok:
            rel = os.path.relpath(os.path.realpath(path), os.path.realpath(goc))
            ok = len([x for x in rel.split(os.sep) if x]) >= sau_toi_thieu
        if not ok:
            logger.warning("media_batch: từ chối xóa đường dẫn ngoài thư mục tạm")
            return False
        try:
            shutil.rmtree(path)
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            logger.warning("media_batch: xóa thư mục đợt lỗi (%s)", _ten_loi(exc))
            return False

    def _xoa_dot(self, cfg: Dict[str, Any], p: Path) -> bool:
        return self._xoa_cay(cfg, p, sau_toi_thieu=2)

    def _don_chat(self, cfg: Dict[str, Any], chat: str) -> None:
        try:
            os.rmdir(self._chat_dir(cfg, chat))   # chỉ xóa được khi trống
        except OSError:
            pass

    async def _gui_text(self, chat: str, text: str) -> bool:
        try:
            return bool(await self.sender.send_text(chat, text))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("media_batch: gửi tin lỗi chat=%s (%s)", chat, _ten_loi(exc))
            return False

    async def _gui_tep(self, chat: str, duong: str, caption: str) -> bool:
        try:
            return bool(await self.sender.send_file(chat, duong, caption))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("media_batch: gửi tệp lỗi chat=%s (%s)", chat, _ten_loi(exc))
            return False

    async def _bao_loi(self, chat: str, cfg: Dict[str, Any]) -> None:
        """Lỗi đĩa: báo nhóm MỘT dòng (giãn cách), dùng chữ ``loi_gui`` — không có khóa riêng cho lỗi đĩa."""
        now = self.clock()
        truoc = self._bao_loi_luc.get(chat)
        if truoc is not None and now - truoc < GIAN_CACH_BAO_LOI_GIAY:
            return
        self._bao_loi_luc[chat] = now
        await self._gui_text(chat, cfg["chu"]["loi_gui"])

    # ---- khởi động ---------------------------------------------------

    async def khoi_phuc(self) -> None:
        """Quét thư mục tạm khi khởi động: xóa tệp tạm dở, dựng lại dot.json hỏng từ ảnh còn lại, đếm ảnh tải dở."""
        for chat, cfg in self.nhom.items():
            async with self._khoa_chat(chat):
                d = self._chat_dir(cfg, chat)
                try:
                    ten_ds = os.listdir(d)
                except OSError:
                    continue
                for ten in ten_ds:
                    p = d / ten
                    if ten.endswith(".tmp") and p.is_file():   # tệp tạm dở của sổ chống trùng
                        try:
                            os.unlink(p)
                        except OSError:
                            pass
                    elif TEN_DOT_RE.match(ten) and p.is_dir() and not os.path.islink(p):
                        try:
                            for f in os.listdir(p):
                                if f.endswith(".tmp"):
                                    os.unlink(p / f)
                        except OSError:
                            pass
                dem = {"dang_gom": 0, "da_gui": 0, "da_hoi": 0}
                for ten, p, dot in self._liet_ke(cfg, chat):
                    dem[dot["trang_thai"]] += 1
                    if self._bay.get((chat, ten), 0) > 0:
                        continue
                    try:
                        if self._don_json_mo_coi(p, dot):
                            self._ghi_dot(p, dot)
                    except OSError:
                        pass
                self._don_chat(cfg, chat)
                if any(dem.values()):
                    logger.info("media_batch: khôi phục chat=%s dang_gom=%d da_gui=%d da_hoi=%d", chat,
                                dem["dang_gom"], dem["da_gui"], dem["da_hoi"])

    def dang_theo_doi(self, chat_id: str) -> bool:
        """True khi nhóm thuộc cấu hình VÀ còn ít nhất một đợt trên đĩa (đang gom / chờ gửi / chờ trả lời)."""
        cfg = self.nhom.get(str(chat_id))
        if cfg is None:
            return False
        d = self._chat_dir(cfg, str(chat_id))
        try:
            return any(TEN_DOT_RE.match(e) and (d / e).is_dir() for e in os.listdir(d))
        except OSError:
            return False

    # ---- "đang soạn tin" -----------------------------------------------

    def chat_dang_lam(self) -> List[str]:
        """Các chat (cấu hình ``bao_dang_soan``) đang có việc thật của MediaBatch: đang gom ảnh, đang dựng / gửi tệp.
        Đợt chờ thử lại, đã hỏi xóa, bỏ cuộc, hoặc quá cũ (kẹt / vừa khôi phục sau restart) KHÔNG tính — không giả vờ làm việc."""
        now = self.clock()
        ra: List[str] = []
        for chat, cfg in self.nhom.items():
            if not cfg.get("bao_dang_soan"):
                continue
            gioi_han = cfg["im_lang_giay"] + cfg["lenh_het_gio_giay"] + 120
            try:
                dots = self._liet_ke(cfg, chat)
            except OSError:
                continue
            for ten, _p, dot in dots:
                key = (chat, ten)
                if key in self._xu_ly:
                    lam = True
                elif dot["trang_thai"] in ("dang_gom", "da_gui") and not dot.get("bo_cuoc"):
                    cho_thu_lai = float(dot.get("thu_lai_luc") or 0) > now
                    co_viec = (dot["trang_thai"] == "da_gui" or bool(dot.get("dong")) or self._bay.get(key, 0) > 0
                               or int(dot.get("so_tiep") or 1) > 1)
                    lam = co_viec and not cho_thu_lai and now - float(dot.get("anh_cuoi") or now) <= gioi_han
                else:
                    lam = False
                if lam:
                    ra.append(chat)
                    break
        return ra

    async def nhip_go(self) -> None:
        """Báo "đang soạn tin" cho mọi chat đang có việc (gọi định kỳ vài giây một lần). Nhóm bị bỏ qua trước LLM (policy skip) không có lượt LLM
        nào gõ hộ, nên người dùng không thấy trợ lý làm gì suốt lúc gom ảnh + dựng tệp. Bên gửi không có ``typing`` → bỏ qua. Không bao giờ ném lỗi."""
        go = getattr(self.sender, "typing", None)
        if go is None:
            return
        for chat in self.chat_dang_lam():
            try:
                await asyncio.wait_for(go(chat), timeout=3.0)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — gõ chỉ là phụ: lỗi không được cản việc chính
                logger.debug("media_batch: gõ đang soạn tin lỗi chat=%s (%s)", chat, _ten_loi(exc))

    # ---- tin đến ------------------------------------------------------

    async def xu_ly_tin(self, m: Dict[str, Any]) -> bool:
        """Nhận MỘT tin. True = nhóm thuộc cấu hình (tin đã được nhận; tin của chính tài khoản bị bỏ qua). Không bao giờ ném lỗi."""
        try:
            if not isinstance(m, dict):
                return False
            chat = str(m.get("chat_id") or "")
            cfg = self.nhom.get(chat)
            if cfg is None or str(m.get("chat_type") or "") != "group":
                return False
            if m.get("is_self"):
                return True
            url = anh_url(m, cfg["cdn_hop_le"])
            if url or str(m.get("msg_type") or "") == "chat.photo":
                try:
                    await self._nhan_anh(chat, cfg, m, url)
                except OSError as exc:
                    logger.warning("media_batch: lỗi đĩa khi nhận ảnh chat=%s (%s)", chat, _ten_loi(exc))
                    await self._bao_loi(chat, cfg)
            elif la_dong_y(str(m.get("text") or ""), cfg, m.get("mentions")):
                await self._dong_y(chat, cfg)
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — tin lỗi không được làm sập đường nhận tin
            logger.warning("media_batch: xử lý tin lỗi (%s)", _ten_loi(exc))
            return True

    async def _nhan_anh(self, chat: str, cfg: Dict[str, Any], m: Dict[str, Any], url: Optional[str]) -> None:
        khoa = self._khoa_chat(chat)
        toi_da = int(cfg["anh_toi_da_mb"] * 1024 * 1024)
        ts = m.get("ts")
        nnn: Optional[int] = None
        mid = _id_tin(m)
        async with khoa:   # giữ chỗ NNN theo thứ tự tới — KHÔNG chờ gì trong khóa
            now = self.clock()
            if mid and mid in self._vong_da_thay(cfg, chat):
                logger.info("media_batch: bỏ tin ảnh trùng chat=%s", chat)   # sidecar lấy bù tin trễ → cùng message_id tới lại
                return
            ten, p, dot = self._mo_hoac_tao(cfg, chat, now)
            key = (chat, ten)
            dot["anh_cuoi"] = now
            if url and int(dot["so_tiep"]) <= TOI_DA_ANH_MOI_DOT:
                so = int(dot["so_tiep"])
                _ghi_json(p / f"{so:03d}.json",
                          {"ts": int(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) and ts > 0 else int(now * 1000)})
                dot["so_tiep"] = so + 1
                self._ghi_dot(p, dot)
                self._bay[key] = self._bay.get(key, 0) + 1
                nnn = so
            else:
                dot["bo_qua"] = int(dot.get("bo_qua") or 0) + 1
                self._ghi_dot(p, dot)
            if mid:   # ghi sổ NGAY lúc nhận chỗ (kể cả khi ảnh tải lỗi sau đó): một tin không được xử lý hai lần
                self._ghi_da_thay(cfg, chat, mid, now)
        if nnn is None or url is None:
            return
        ok, loi_dia, duoi = False, False, ".jpg"
        try:
            try:
                async with self._sem():
                    than, ct = await self.fetcher(url, toi_da)
                duoi = _duoi_anh(than, ct, toi_da)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — một ảnh hỏng không làm hỏng đợt
                logger.info("media_batch: tải ảnh lỗi chat=%s (%s)", chat, _ten_loi(exc))
            else:
                try:
                    await asyncio.to_thread(_ghi_nguyen_tu, p / f"{nnn:03d}{duoi}", than)
                    ok = True
                except asyncio.CancelledError:
                    raise
                except OSError as exc:
                    loi_dia = True
                    logger.warning("media_batch: ghi ảnh lỗi chat=%s (%s)", chat, _ten_loi(exc))
        finally:
            self._ha_bay(key)
        try:
            async with khoa:
                dot2 = self._doc_dot(p)
                if dot2 is not None:
                    if ok:
                        dot2["so_anh"] = int(dot2.get("so_anh") or 0) + 1
                    else:
                        dot2["bo_qua"] = int(dot2.get("bo_qua") or 0) + 1
                        try:
                            os.unlink(p / f"{nnn:03d}.json")
                        except OSError:
                            pass
                    dot2["anh_cuoi"] = self.clock()
                    self._ghi_dot(p, dot2)
        except OSError as exc:
            logger.warning("media_batch: cập nhật đợt lỗi chat=%s (%s)", chat, _ten_loi(exc))
            loi_dia = True
        if loi_dia:
            await self._bao_loi(chat, cfg)

    async def _dong_y(self, chat: str, cfg: Dict[str, Any]) -> None:
        """Xóa MỌI đợt ``da_hoi`` của nhóm (đợt đang gom / chưa hỏi / bỏ cuộc không bị đụng) rồi báo một dòng."""
        n, so_dot = 0, 0
        async with self._khoa_chat(chat):
            for ten, p, dot in self._liet_ke(cfg, chat):
                if dot["trang_thai"] == "da_hoi" and (chat, ten) not in self._xu_ly:
                    dem = self._dem_anh(p)
                    if self._xoa_dot(cfg, p):
                        n += dem
                        so_dot += 1
            self._don_chat(cfg, chat)
        if so_dot:
            logger.info("media_batch: đồng ý xóa chat=%s dot=%d anh=%d", chat, so_dot, n)
            await self._gui_text(chat, _dinh_dang(cfg["chu"]["da_xoa"], n=n))

    # ---- nhịp định kỳ ------------------------------------------------

    async def tick(self) -> None:
        """Đóng đợt đã im đủ lâu, thử lại bước lỗi, hỏi dọn, xóa đợt hết TTL. Gọi định kỳ (vài giây một lần); không bao giờ ném lỗi."""
        ket = await asyncio.gather(*[self._tick_chat(c, g) for c, g in list(self.nhom.items())], return_exceptions=True)
        for r in ket:
            if isinstance(r, asyncio.CancelledError):
                raise r
            if isinstance(r, BaseException):
                logger.warning("media_batch: tick lỗi (%s)", _ten_loi(r))

    async def _tick_chat(self, chat: str, cfg: Dict[str, Any]) -> None:
        khoa = self._khoa_chat(chat)
        viec: List[Tuple[str, str]] = []
        het_n, het_dot = 0, 0
        ttl = cfg["ttl_gio"] * 3600
        async with khoa:
            now = self.clock()
            for ten, p, dot in self._liet_ke(cfg, chat):
                key = (chat, ten)
                if key in self._xu_ly or self._nghi.get(key, 0) > now:
                    continue
                tt = dot["trang_thai"]
                het_han = False
                try:
                    if tt == "da_hoi":
                        het_han = now - float(dot.get("hoi_luc") or 0) >= ttl
                    elif dot.get("bo_cuoc"):
                        het_han = now - float(dot.get("loi_luc") or 0) >= ttl
                    elif tt == "da_gui":
                        if now >= float(dot.get("thu_lai_luc") or 0):
                            viec.append(("hoi", ten))
                            self._xu_ly.add(key)
                    elif not dot.get("dong"):
                        if self._bay.get(key, 0) > 0:
                            continue
                        quiet = now - float(dot["anh_cuoi"])
                        if quiet >= ttl:
                            het_han = True            # lưới an toàn: đợt kẹt lâu hơn TTL
                        elif quiet >= cfg["im_lang_giay"]:
                            self._don_json_mo_coi(p, dot)
                            dot["dong"] = True
                            dot["so_anh"] = self._dem_anh(p)
                            self._ghi_dot(p, dot)
                            viec.append(("dung", ten))
                            self._xu_ly.add(key)
                    elif now >= float(dot.get("thu_lai_luc") or 0):
                        viec.append(("dung", ten))
                        self._xu_ly.add(key)
                    if het_han:
                        dem = self._dem_anh(p)
                        if self._xoa_dot(cfg, p):
                            het_n += dem
                            het_dot += 1
                except OSError as exc:
                    logger.warning("media_batch: tick đợt lỗi đĩa chat=%s (%s)", chat, _ten_loi(exc))
                    self._xu_ly.discard(key)
                    viec = [v for v in viec if v[1] != ten]
            self._don_chat(cfg, chat)
        try:
            if het_dot:
                logger.info("media_batch: hết TTL chat=%s dot=%d anh=%d", chat, het_dot, het_n)
                await self._gui_text(chat, _dinh_dang(cfg["chu"]["tu_xoa"], n=het_n))
            for loai, ten in viec:
                await self._xu_ly_dot(chat, cfg, ten, loai)
        finally:
            for _, ten in viec:
                self._xu_ly.discard((chat, ten))

    async def _xu_ly_dot(self, chat: str, cfg: Dict[str, Any], ten: str, loai: str) -> None:
        p = self._chat_dir(cfg, chat) / ten
        dot = self._doc_dot(p)
        if dot is None:
            return
        try:
            if loai == "dung":
                await self._dung_va_gui(chat, cfg, p, dot)
            else:
                await self._gui_cau_hoi(chat, cfg, p, dot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — lỗi ngoài dự kiến: nghỉ một lúc rồi tick sau thử lại, không sập
            self._nghi[(chat, ten)] = self.clock() + NGHI_SAU_LOI_BAT_NGO_GIAY
            logger.warning("media_batch: xử lý đợt lỗi chat=%s (%s)", chat, _ten_loi(exc))

    def _chuan_bi_ra(self, cfg: Dict[str, Any], p: Path, dot: Dict[str, Any]) -> Path:
        ra = p / TEN_THU_MUC_RA
        if ra.exists():
            self._xoa_cay(cfg, ra, sau_toi_thieu=3)   # tệp dở của lần chạy trước
        os.makedirs(ra, mode=0o700, exist_ok=True)
        gio = time.strftime("%Y%m%d-%H%M", time.gmtime(float(dot.get("bat_dau") or 0) + cfg["lech_gio"] * 3600))
        return ra / cfg["mau_ra"].replace("{dot}", p.name).replace("{gio}", gio)

    @staticmethod
    def _doc_phan_hoi(phan_hoi: Any, p: Path) -> Tuple[List[Dict[str, Any]], int]:
        if not isinstance(phan_hoi, dict):
            raise ValueError("phản hồi của lệnh không phải object")
        ds = phan_hoi.get(KHOA_TEP)
        if not isinstance(ds, list) or not ds:
            raise ValueError("lệnh không trả tệp nào")
        ra = p / TEN_THU_MUC_RA
        tep = []
        for it in ds:
            if not isinstance(it, dict) or not isinstance(it.get("file"), str) or not it["file"]:
                raise ValueError("phần tử tệp không hợp lệ")
            duong = Path(it["file"])
            if not os.path.isabs(duong):
                duong = ra / duong
            if not duong.is_file() or not trong_thu_muc(p, duong):
                raise ValueError("tệp không tồn tại hoặc nằm ngoài thư mục đợt")
            rel = os.path.relpath(os.path.realpath(duong), os.path.realpath(p))
            tep.append({"file": rel, "trang": _so_nguyen(it.get("trang")), "anh": _so_nguyen(it.get("anh")), "da_gui": False})
        return tep, _so_nguyen(phan_hoi.get("bo_qua"))

    async def _dung_va_gui(self, chat: str, cfg: Dict[str, Any], p: Path, dot: Dict[str, Any]) -> None:
        chu = cfg["chu"]
        if not dot.get("tep"):
            so = self._dem_anh(p)
            if so == 0:   # không ảnh nào dùng được: báo số ảnh hỏng (nếu có) rồi dọn — không có gì để giữ
                k = int(dot.get("bo_qua") or 0)
                if k > 0:
                    await self._gui_text(chat, _dinh_dang(chu["khong_tai_duoc"], k=k))
                self._xoa_dot(cfg, p)
                self._don_chat(cfg, chat)
                return
            tien_to = self._chuan_bi_ra(cfg, p, dot)
            argv = [a.replace("{anh_dir}", str(p)).replace("{ra_tien_to}", str(tien_to)) for a in cfg["lenh"]]
            try:
                phan_hoi = await asyncio.wait_for(self.runner(argv), cfg["lenh_het_gio_giay"])
                tep, bo_qua_lenh = self._doc_phan_hoi(phan_hoi, p)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — lệnh lỗi / quá giờ / trả rác: coi là lỗi, thử lại theo lịch
                logger.warning("media_batch: lệnh dựng tệp lỗi chat=%s (%s)", chat, _ten_loi(exc))
                await self._that_bai(chat, cfg, p, dot)
                return
            dot.update(tep=tep, bo_qua_lenh=bo_qua_lenh, so_anh=so, lan_thu=0, thu_lai_luc=None)
            self._ghi_dot(p, dot)
        for t in dot["tep"]:
            if t.get("da_gui"):
                continue
            duong = p / t["file"]
            if not duong.is_file() or not trong_thu_muc(p, duong):
                logger.warning("media_batch: tệp cần gửi không còn chat=%s", chat)
                await self._that_bai(chat, cfg, p, dot)
                return
            caption = _dinh_dang(chu["gui_bao_cao"], n=_so_nguyen(t.get("anh")), p=_so_nguyen(t.get("trang")))
            if not await self._gui_tep(chat, str(duong), caption):
                await self._that_bai(chat, cfg, p, dot)
                return
            t["da_gui"] = True
            if all(x.get("da_gui") for x in dot["tep"]):
                dot.update(trang_thai="da_gui", lan_thu=0, thu_lai_luc=None)
            self._ghi_dot(p, dot)   # ghi NGAY sau khi tệp tới nhóm — cửa sổ gửi trùng khi chết là nhỏ nhất
            try:
                os.unlink(duong)
            except OSError:
                pass
        if dot["trang_thai"] != "da_gui":
            dot.update(trang_thai="da_gui", lan_thu=0, thu_lai_luc=None)
            self._ghi_dot(p, dot)
        ra = p / TEN_THU_MUC_RA
        if ra.exists():
            self._xoa_cay(cfg, ra, sau_toi_thieu=3)
        await self._gui_cau_hoi(chat, cfg, p, dot)

    async def _that_bai(self, chat: str, cfg: Dict[str, Any], p: Path, dot: Dict[str, Any]) -> None:
        """Dựng / gửi lỗi: hẹn thử lại theo ``thu_lai_giay``; hết lượt thì BỎ CUỘC — báo một dòng, giữ ảnh tới hết TTL."""
        now = self.clock()
        dot["lan_thu"] = int(dot.get("lan_thu") or 0) + 1
        lich = cfg["thu_lai_giay"]
        if dot["lan_thu"] <= len(lich):
            dot["thu_lai_luc"] = now + lich[dot["lan_thu"] - 1]
            self._ghi_dot(p, dot)
            logger.info("media_batch: hẹn thử lại lần %d chat=%s", dot["lan_thu"], chat)
            return
        dot.update(bo_cuoc=True, loi_luc=now, thu_lai_luc=None)
        self._ghi_dot(p, dot)
        ra = p / TEN_THU_MUC_RA
        if ra.exists():
            self._xoa_cay(cfg, ra, sau_toi_thieu=3)
        logger.warning("media_batch: bỏ cuộc chat=%s — giữ ảnh tới hết TTL", chat)
        await self._gui_text(chat, cfg["chu"]["loi_gui"])

    async def _gui_cau_hoi(self, chat: str, cfg: Dict[str, Any], p: Path, dot: Dict[str, Any]) -> None:
        chu = cfg["chu"]
        k = int(dot.get("bo_qua") or 0) + int(dot.get("bo_qua_lenh") or 0)
        text = _dinh_dang(chu["hoi_xoa"], n=int(dot.get("so_anh") or self._dem_anh(p)))
        if k > 0:
            text = _dinh_dang(chu["khong_tai_duoc"], k=k) + "\n" + text
        now = self.clock()
        if await self._gui_text(chat, text):
            dot.update(trang_thai="da_hoi", hoi_luc=now, lan_thu=0, thu_lai_luc=None)
            self._ghi_dot(p, dot)
            return
        dot["lan_thu"] = int(dot.get("lan_thu") or 0) + 1
        lich = cfg["thu_lai_giay"]
        if dot["lan_thu"] <= len(lich):
            dot["thu_lai_luc"] = now + lich[dot["lan_thu"] - 1]
            self._ghi_dot(p, dot)
            return
        # tệp đã tới nhóm nhưng câu hỏi mãi không gửi được: vẫn tính là đã hỏi để TTL dọn ảnh
        logger.warning("media_batch: không gửi được câu hỏi chat=%s — tính là đã hỏi", chat)
        dot.update(trang_thai="da_hoi", hoi_luc=now, lan_thu=0, thu_lai_luc=None)
        self._ghi_dot(p, dot)


# Tên cũ.
chay_lenh = run_command
nap_cau_hinh = load_config
tao_fetcher = make_fetcher
