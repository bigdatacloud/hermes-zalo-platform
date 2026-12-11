"""media_batch — gom ảnh theo đợt trong nhóm chat → chạy lệnh cấu hình → gửi tệp → hỏi dọn ảnh (module generic).

Chạy: python tests/test_media_batch.py        (không cần pytest; pytest cũng chạy được các hàm test_*)

Đồng hồ giả; fetcher / runner / sender giả ghi lại lời gọi; mỗi ca có thư mục tạm riêng. Cấu hình lấy từ
tests/fixtures/media-batch.test.json (chỉ đổi `thu_muc` sang thư mục tạm của ca).
"""

import asyncio
import errno
import json
import logging
import math
import os
import re
import sys
import tempfile
import threading
import time
import traceback
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from features import media_batch  # noqa: E402  (tên cũ media_batch.py ở gốc là shim — test_features_names canh)
from features.media_batch import (  # noqa: E402
    LoiTaiAnh, MediaBatch, anh_url, la_dong_y, load_config, tai_anh, make_fetcher, trong_thu_muc,
)

FIXTURE = ROOT / "tests" / "fixtures" / "media-batch.test.json"
EXAMPLE = ROOT / "examples" / "media-batch.example.json"
NHOM = "8000000000000000279"
NHOM_2 = "8000000000000000280"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
CDN = "https://photo-stal-12.zdn.vn/gr/jpg/"
CDN_LIST = [".zdn.vn", ".zadn.vn", ".zalo.me", ".zaloapp.com"]
TEN_NGUOI = "Nguyen Van Kiem Thu"
CHU = json.loads(FIXTURE.read_text(encoding="utf-8"))["nhom"][NHOM]["chu"]
T0 = 1_800_000_000.0
ANH_RE = re.compile(r"^\d{3}\.(jpg|png|webp)$")


def chu(khoa, **kw):
    return CHU[khoa].format(**kw)


# --------------------------------------------------------------------------- dựng môi trường giả


class DongHo:
    def __init__(self, t=T0):
        self.t = float(t)

    def __call__(self):
        return self.t

    def tien(self, giay):
        self.t += giay


def cau_hinh(thu_muc, hai_nhom=False, **ghi_de):
    ch = load_config(FIXTURE)
    assert NHOM in ch["nhom"], "fixture nơi dùng phải nạp được"
    nhom = dict(ch["nhom"][NHOM])
    nhom["thu_muc"] = str(thu_muc)
    nhom.update(ghi_de)
    out = {"nhom": {NHOM: nhom}, "nguon": "test"}
    if hai_nhom:
        out["nhom"][NHOM_2] = dict(nhom)
    return out


class _Sender:
    def __init__(self, g):
        self.g = g

    async def send_text(self, chat_id, text):
        g = self.g
        g.sk.append(("text", chat_id, text, g.pdf_con()))
        if g.cho_text is not None:
            await g.cho_text.wait()
        if g.loi_text is not None:
            raise g.loi_text
        if g.hong_text > 0:
            g.hong_text -= 1
            return False
        return True

    async def send_file(self, chat_id, path, caption):
        g = self.g
        g.sk.append(("file", chat_id, path, caption, os.path.exists(path), g.pdf_con()))
        so_goi = sum(1 for s in g.sk if s[0] == "file")
        if so_goi in g.cho_file:
            await g.cho_file[so_goi].wait()
        if so_goi in g.hong_file_lan:
            return False
        if g.hong_file > 0:
            g.hong_file -= 1
            return False
        return True

    async def typing(self, chat_id):
        g = self.g
        g.go.append(chat_id)
        if g.loi_go is not None:
            raise g.loi_go


class _SenderKhongGo:
    """Bên gửi kiểu cũ: chỉ có send_text / send_file, KHÔNG có typing."""

    def __init__(self, g):
        self._s = _Sender(g)

    async def send_text(self, chat_id, text):
        return await self._s.send_text(chat_id, text)

    async def send_file(self, chat_id, path, caption):
        return await self._s.send_file(chat_id, path, caption)


class Gia:
    """Đồng hồ giả + fetcher / runner / sender giả. dung_lai() = MediaBatch mới trên CÙNG đĩa (mô phỏng restart)."""

    def __init__(self, tmp, ch=None, **ghi_de):
        self.thu_muc = Path(tmp) / "mb"
        self.dong_ho = DongHo()
        self.ch = ch or cau_hinh(self.thu_muc, **ghi_de)
        self.sk = []
        self.fetched = []
        self.runner_goi = []
        self.hv_fetch = {}
        self.tre_fetch = {}
        self.loi_runner = None
        self.tra_ve_runner = None
        self.cho_runner = None
        self.cho_runner_chat = {}
        self.ngu_runner = 0.0
        self.so_tep = 1
        self.bo_qua_lenh = 0
        self.hong_file = 0
        self.hong_file_lan = set()
        self.hong_text = 0
        self.loi_text = None
        self.cho_text = None      # asyncio.Event: send_text chờ (mô phỏng chết giữa lúc gửi câu hỏi)
        self.cho_file = {}        # số thứ tự lần gửi tệp → Event: send_file chờ
        self.cho_fetch = {}       # url → Event: fetcher chờ (ảnh tải chậm)
        self.go = []              # chat_id mỗi lần MediaBatch gõ "đang soạn tin"
        self.loi_go = None
        self._sender = _Sender(self)
        self.mb = self.dung_lai()

    def dung_lai(self):
        self.mb = MediaBatch(self.ch, fetcher=self._fetch, runner=self._runner, sender=self._sender, clock=self.dong_ho)
        return self.mb

    def pdf_con(self):
        return sorted(str(p) for p in self.thu_muc.rglob("*.pdf")) if self.thu_muc.exists() else []

    def tep_da_gui(self):
        return [s for s in self.sk if s[0] == "file"]

    def chu_da_gui(self):
        return [s for s in self.sk if s[0] == "text"]

    async def _fetch(self, url, toi_da):
        self.fetched.append((url, toi_da))
        if url in self.cho_fetch:
            await self.cho_fetch[url].wait()
        tre = self.tre_fetch.get(url, 0)
        if tre:
            await asyncio.sleep(tre)
        hv = self.hv_fetch.get(url)
        if isinstance(hv, BaseException):
            raise hv
        if hv is not None:
            return hv
        return JPEG + url.encode(), "image/jpeg"

    async def _runner(self, argv):
        self.runner_goi.append(list(argv))
        anh_dir = Path(argv[argv.index("--anh") + 1])
        tien_to = Path(argv[argv.index("--ra") + 1])
        ev = self.cho_runner_chat.get(anh_dir.parent.name) or self.cho_runner
        if ev is not None:
            await ev.wait()
        if self.ngu_runner:
            await asyncio.sleep(self.ngu_runner)
        if self.loi_runner is not None:
            raise self.loi_runner
        if self.tra_ve_runner is not None:
            return self.tra_ve_runner(anh_dir, tien_to)
        anh = sorted(p for p in anh_dir.iterdir() if ANH_RE.match(p.name))
        tien_to.parent.mkdir(parents=True, exist_ok=True)
        co = max(1, math.ceil(len(anh) / self.so_tep))
        pdfs = []
        for k in range(self.so_tep):
            phan = anh[k * co:(k + 1) * co]
            if not phan:
                continue
            ten = tien_to.name + ("" if self.so_tep == 1 else f"-p{k + 1}") + ".pdf"
            f = tien_to.parent / ten
            f.write_bytes(b"%FAKE-OUTPUT " + str(len(phan)).encode())
            pdfs.append({"file": str(f), "trang": math.ceil(len(phan) / 4), "anh": len(phan)})
        return {"pdfs": pdfs, "bo_qua": self.bo_qua_lenh, "loi": []}


def ca(ham):
    """Chạy ca async trong thư mục tạm riêng; trả hàm đồng bộ để cả script lẫn pytest đều chạy được."""
    def chay():
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(ham(Path(tmp)))
    chay.__name__ = ham.__name__
    chay.__doc__ = ham.__doc__
    return chay


def anh_msg(mid, nguoi="u1", chat=NHOM, ts=None, url=None, text=None):
    url = url or f"{CDN}{mid}.jpg"
    return {
        "chat_id": chat, "chat_type": "group", "sender_id": nguoi, "sender_name": TEN_NGUOI,
        "message_id": mid, "msg_type": "chat.photo", "is_self": False,
        "text": url if text is None else text, "ts": ts or 1_800_000_000_000,
        "media": [{"type": "link", "url": url}, {"type": "thumb", "url": url + "?thumb=1"}],
    }


def chu_msg(text, nguoi="u2", chat=NHOM, is_self=False, chat_type="group", sender_name=TEN_NGUOI):
    return {
        "chat_id": chat, "chat_type": chat_type, "sender_id": nguoi, "sender_name": sender_name,
        "message_id": "t" + str(abs(hash(text)) % 10 ** 6), "msg_type": "webchat", "is_self": is_self,
        "text": text, "ts": 1_800_000_000_000, "media": [], "mentions": [],
    }


def cac_dot(g, chat=NHOM):
    d = g.thu_muc / chat
    return sorted(p for p in d.iterdir() if p.is_dir()) if d.is_dir() else []


def doc_dot(p):
    return json.loads((Path(p) / "dot.json").read_text(encoding="utf-8"))


def anh_trong(p):
    return sorted(x.name for x in Path(p).iterdir() if ANH_RE.match(x.name))


async def gui_anh(g, so, bat_dau=1, **kw):
    for i in range(so):
        assert await g.mb.xu_ly_tin(anh_msg(f"m{bat_dau + i}", **kw)) is True


async def den_hoi(g, so=3, bat_dau=1):
    """Gửi `so` ảnh, chờ im lặng, tick → đợt đã gửi tệp + hỏi xóa (da_hoi). Trả thư mục đợt."""
    truoc = set(cac_dot(g))
    await gui_anh(g, so, bat_dau)
    g.dong_ho.tien(61)
    await g.mb.tick()
    moi = [p for p in cac_dot(g) if p not in truoc]
    assert len(moi) == 1, moi
    assert doc_dot(moi[0])["trang_thai"] == "da_hoi", doc_dot(moi[0])
    return moi[0]


async def doi_den(dieu_kien, toi_da=300):
    for _ in range(toi_da):
        if dieu_kien():
            return
        await asyncio.sleep(0)
    raise AssertionError("hết lượt chờ điều kiện")


# --------------------------------------------------------------------------- cấu hình / tiện ích thuần


def test_cau_hinh_thieu_hong():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        thieu = load_config(d / "khong-co.json")
        assert thieu["nhom"] == {} and thieu["nguon"].endswith("khong-co.json"), thieu

        f = d / "x.json"
        f.write_text("{ hỏng", encoding="utf-8")
        assert load_config(f)["nhom"] == {}, "tệp hỏng → không gom nhóm nào, không sập"
        f.write_text(json.dumps([1, 2]), encoding="utf-8")
        assert load_config(f)["nhom"] == {}
        goc = json.loads(FIXTURE.read_text(encoding="utf-8"))["nhom"][NHOM]
        f.write_text(json.dumps({"phien_ban": 2, "nhom": {NHOM: goc}}), encoding="utf-8")
        assert load_config(f)["nhom"] == {}, "sai phien_ban"
        f.write_text(json.dumps({"phien_ban": 1, "nhom": [NHOM]}), encoding="utf-8")
        assert load_config(f)["nhom"] == {}, "nhom phải là object"

        # biến môi trường
        cu = os.environ.get("ZALO_MEDIA_BATCH_FILE")
        os.environ["ZALO_MEDIA_BATCH_FILE"] = str(FIXTURE)
        try:
            assert NHOM in load_config()["nhom"]
        finally:
            if cu is None:
                os.environ.pop("ZALO_MEDIA_BATCH_FILE", None)
            else:
                os.environ["ZALO_MEDIA_BATCH_FILE"] = cu

        # fixture nơi dùng
        g = load_config(FIXTURE)["nhom"][NHOM]
        assert g["thu_muc"] == "/opt/data/tmp/media-batch"
        assert (g["im_lang_giay"], g["ttl_gio"], g["dong_y_toi_da_ky_tu"], g["anh_toi_da_mb"]) == (60, 24, 30, 20)
        assert list(g["thu_lai_giay"]) == [60, 180, 600]
        assert g["cdn_hop_le"] == CDN_LIST and set(g["chu"]) >= {
            "gui_bao_cao", "hoi_xoa", "da_xoa", "tu_xoa", "loi_gui", "khong_tai_duoc"}
        assert "{anh_dir}" in g["lenh"] and "{ra_tien_to}" in g["lenh"]

        # tốt giữ, xấu bỏ (từng nhóm kiểm riêng, không kéo cả tệp xuống)
        def sua(**kv):
            x = json.loads(json.dumps(goc))
            x["thu_muc"] = str(d / "mb")
            for k, v in kv.items():
                if v is None:
                    x.pop(k, None)
                else:
                    x[k] = v
            return x
        chu_thieu = dict(goc["chu"])
        chu_thieu.pop("khong_tai_duoc")
        f.write_text(json.dumps({"phien_ban": 1, "nhom": {
            "111": sua(),
            "222": sua(chu=chu_thieu),
            "333": sua(lenh=["x", "--anh", "{anh_dir}"]),
            "444": sua(thu_muc="tuong/doi"),
            "555": sua(thu_muc="/"),
            "666": sua(cdn_hop_le=[]),
            "777": sua(dong_y=None),
            "888": sua(lenh=[]),
            "../9": sua(),
        }}), encoding="utf-8")
        ch = load_config(f)
        assert list(ch["nhom"]) == ["111"], list(ch["nhom"])

        # khóa tùy chọn có mặc định
        toi_thieu = {k: goc[k] for k in ("lenh", "dong_y", "cdn_hop_le", "chu")}
        toi_thieu["thu_muc"] = str(d / "mb")
        f.write_text(json.dumps({"phien_ban": 1, "nhom": {"1": toi_thieu}}), encoding="utf-8")
        m = load_config(f)["nhom"]["1"]
        assert (m["im_lang_giay"], m["ttl_gio"], m["dong_y_toi_da_ky_tu"], m["anh_toi_da_mb"]) == (60, 24, 30, 20)
        assert list(m["thu_lai_giay"]) == [60, 180, 600]

        # example khớp lược đồ
        assert len(load_config(EXAMPLE)["nhom"]) == 1, "examples/media-batch.example.json phải nạp được"

    src = (ROOT / "features" / "media_batch.py").read_text(encoding="utf-8")   # tệp thật; media_batch.py ở gốc là shim
    assert not re.search(r"[\"'][0-9]{12,20}[\"']", src), "mã lõi không chứa ID nhóm"
    low = src.lower()
    for cam in ("báo cáo", "bao-cao", "em gửi", "đã xóa", "ảnh không tải"):
        assert cam not in low, f"mã lõi không chứa chữ riêng của nơi dùng: {cam!r}"
    # khóa danh sách tệp trong phản hồi của lệnh là hợp đồng với lệnh (một hằng duy nhất), không phải tên loại tệp trong logic
    dong_pdf = [d for d in src.splitlines() if "pdf" in d.lower()]
    assert len(dong_pdf) == 1 and dong_pdf[0].startswith("KHOA_TEP"), dong_pdf


def test_anh_url_photo_va_thumb():
    goc = "https://photo-stal-12.zdn.vn/gr/jpg/a.jpg"
    thumb = "https://photo-stal-12.zdn.vn/gr/jpg/a_t.jpg"
    photo = lambda *media: {"msg_type": "chat.photo", "media": list(media)}  # noqa: E731
    assert anh_url(photo({"type": "thumb", "url": thumb}, {"type": "link", "url": goc}), CDN_LIST) == goc, \
        "ảnh gốc (link) thắng thumb dù đứng sau"
    assert anh_url(photo({"type": "thumb", "url": thumb}), CDN_LIST) == thumb, "thiếu link thì dùng thumb"
    assert anh_url(photo({"type": "link", "url": "https://f1.zadn.vn/abc/12345"}), CDN_LIST) == "https://f1.zadn.vn/abc/12345", \
        "ảnh Zalo không cần đuôi tệp"
    assert anh_url(photo({"type": "link", "url": "https://evil.example/a.jpg"}, {"type": "thumb", "url": thumb}), CDN_LIST) == thumb, \
        "link ngoài danh sách bị bỏ, thumb hợp lệ vẫn dùng"
    assert anh_url(photo(), CDN_LIST) is None and anh_url({"msg_type": "chat.photo"}, CDN_LIST) is None
    assert anh_url(photo("rác", None, {"type": "link"}, {"url": "https://s.zdn.vn/khong-loai"},
                         {"type": "link", "url": goc}), CDN_LIST) == goc, "phần tử media lạ / thiếu loại bị bỏ qua"
    # tin KHÔNG phải chat.photo: chỉ nhận url khớp đuôi ảnh
    khac = lambda *media: {"msg_type": "webchat", "media": list(media)}  # noqa: E731
    png = "https://photo-stal-1.zdn.vn/x/pic.PNG?size=1"
    assert anh_url(khac({"type": "link", "url": png}), CDN_LIST) == png
    assert anh_url(khac({"type": "link", "url": "https://s.zdn.vn/doc"}, {"type": "thumb", "url": "https://s.zdn.vn/t"}), CDN_LIST) is None
    assert anh_url(khac({"type": "link", "url": "https://s.zdn.vn/anim.gif"}), CDN_LIST) is None, "GIF không nhận"
    assert anh_url({"msg_type": "", "media": [{"type": "link", "url": goc}]}, CDN_LIST) == goc
    assert anh_url({"msg_type": "chat.photo", "media": [{"type": "link", "url": goc}]}, []) is None, "danh sách rỗng = từ chối hết"


def test_anh_url_tu_choi_http_va_mien_la():
    xau = [
        "http://photo.zdn.vn/a.jpg",
        "https://evilzdn.vn/a.jpg",
        "https://photo.zdn.vn.evil.com/a.jpg",
        "https://evil.com/photo.zdn.vn/a.jpg",
        "https://photo.zdn.vn@evil.com/a.jpg",
        "https://user:pw@photo.zdn.vn/a.jpg",
        "https://photo.zdn.vn:8443/a.jpg",
        "ftp://photo.zdn.vn/a.jpg",
        "file:///etc/passwd",
        "//photo.zdn.vn/a.jpg",
        "javascript:alert(1)",
        "",
        "https://",
        "https://photo.zdn.vn/a.jpg\nHost: evil.com",
    ]
    for url in xau:
        assert anh_url({"msg_type": "chat.photo", "media": [{"type": "link", "url": url}]}, CDN_LIST) is None, url
    tot = [
        "https://zdn.vn/a.jpg",
        "https://PHOTO-STAL-12.ZDN.VN/a.jpg",
        "https://a.b.c.zaloapp.com/x",
        "https://photo.zdn.vn:443/a.jpg",
    ]
    for url in tot:
        assert anh_url({"msg_type": "chat.photo", "media": [{"type": "link", "url": url}]}, CDN_LIST) == url, url


def test_dong_y_dung_sai():
    cfg = load_config(FIXTURE)["nhom"][NHOM]
    assert len("được rồi anh nhé, mai em gửi") == 28, "ca mẫu của kế hoạch: ngắn hơn 30 nhưng không phải đồng ý"
    for dung in ("được", "Được", "ĐƯỢC", "Xoá", "xóa", "XÓA", "OK", "ok", "oke", "Oke!", "đồng ý", "Đồng ý.", "dọn",
                 "dong y", "duoc", " ok ", "được 👍", "ok!!", "ok?", unicodedata.normalize("NFD", "Đồng ý")):
        assert la_dong_y(dung, cfg) is True, repr(dung)
    for sai in (
        "", "   ", "không", "chưa được", "không được", "đừng xóa", "okay", "đượcc",
        "được rồi anh nhé, mai em gửi",       # 28 ký tự, chứa "được" nhưng KHÔNG phải một từ khóa đứng riêng
        "được" + "!" * 30,                     # 34 ký tự: quá giới hạn dù chỉ có một từ khóa
        "xóa " * 10,
        "hôm nay ok", "đồng", "ý",
    ):
        assert la_dong_y(sai, cfg) is False, repr(sai)
    assert la_dong_y("được", {**cfg, "dong_y": []}) is False
    assert la_dong_y("xóa", {**cfg, "dong_y_toi_da_ky_tu": 2}) is False, "giới hạn ký tự lấy từ cấu hình"
    assert la_dong_y("ok", {**cfg, "dong_y_toi_da_ky_tu": 2}) is True


def test_dong_y_lenh_ngan_kem_tu_dem_va_mention():
    """Anh An  trả lời câu hỏi bằng '@Trợ Lý Mẫu xóa đi' — bản đầu đòi CẢ tin đúng bằng một từ khóa nên KHÔNG nhận.
    Nay: bỏ đoạn mention theo vị trí, rồi nhận 'từ khóa + từ đệm khai trong cấu hình' (đi, nhé, anh…). Từ nào khác → vẫn không."""
    cfg = load_config(FIXTURE)["nhom"][NHOM]
    for dung in ("xóa đi", "Xóa đi nhé", "ok anh", "xóa hết", "được rồi", "xoá đi ạ", "xóa luôn đi", "vera xóa đi", "đồng ý nhé", "Xóa đi!"):
        assert la_dong_y(dung, cfg) is True, repr(dung)
    for sai in ("xóa ảnh cũ thôi", "chưa xóa đi", "khoan xóa đi", "không xóa đi", "đừng xóa đi", "xóa đi nhưng giữ ảnh số 3", "đi", "nhé anh",
                "hôm nay xóa đi", "xóa đi " * 6):
        assert la_dong_y(sai, cfg) is False, repr(sai)
    assert la_dong_y("xóa đi", {**cfg, "dong_y_tu_dem": []}) is False, "không khai từ đệm → khắt khe như bản đầu"
    mention = [{"uid": "bot", "pos": 0, "len": 11}]
    assert la_dong_y("@Trợ Lý Mẫu xóa đi", cfg, mention) is True
    assert la_dong_y("@Trợ Lý Mẫu xóa đi", cfg) is False, "không có thông tin mention thì tên trợ lý là chữ lạ"
    assert la_dong_y("@Trợ Lý Mẫu chưa được", cfg, mention) is False
    assert la_dong_y("@Trợ Lý Mẫu", cfg, mention) is False, "chỉ có mention, không có lời"
    assert la_dong_y("Anh @Trợ Lý Mẫu xóa đi", cfg, [{"uid": "bot", "pos": 4, "len": 11}]) is True, "mention ở giữa tin"
    for xau in ([{"uid": "1", "pos": -1, "len": 5}], [{"uid": "1", "pos": 0, "len": 999}], [None], "x", [{"pos": "a", "len": "b"}],
                [{"pos": True, "len": 3}], [{"pos": 0, "len": 0}]):
        assert la_dong_y("xóa đi", cfg, xau) is True, repr(xau)   # thông tin mention hỏng → bỏ qua, không ném lỗi, không đổi kết quả


@ca
async def test_dong_y_lenh_xoa_di_kem_mention_xoa_dot(tmp):
    g = Gia(tmp)
    a = await den_hoi(g, 2)
    m = chu_msg("@Trợ Lý Mẫu xóa đi")
    m["mentions"] = [{"uid": "bot", "pos": 0, "len": 11}]
    assert await g.mb.xu_ly_tin(m) is True
    assert not a.exists(), "đợt đang chờ bị xóa bởi '@Trợ Lý Mẫu xóa đi'"
    assert g.sk[-1][:3] == ("text", NHOM, chu("da_xoa", n=2)), g.sk[-1]


def test_cau_hinh_bao_dang_soan_va_tu_dem():
    g = load_config(FIXTURE)["nhom"][NHOM]
    assert g["bao_dang_soan"] is True and "đi" in g["dong_y_tu_dem"] and "nhé" in g["dong_y_tu_dem"], g
    goc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        def nap(**ghi_de):
            j = json.loads(json.dumps(goc))
            j["nhom"][NHOM].update(ghi_de)
            for k, v in list(j["nhom"][NHOM].items()):
                if v is Ellipsis:
                    del j["nhom"][NHOM][k]
            p = Path(tmp) / "x.json"
            p.write_text(json.dumps(j), encoding="utf-8")
            return load_config(p)["nhom"][NHOM]
        assert nap(bao_dang_soan=Ellipsis)["bao_dang_soan"] is False, "thiếu khóa → tắt (mặc định lõi)"
        assert nap(bao_dang_soan="co")["bao_dang_soan"] is False, "không phải bool → tắt"
        assert nap(bao_dang_soan=1)["bao_dang_soan"] is False
        assert nap(dong_y_tu_dem=Ellipsis)["dong_y_tu_dem"] == [], "thiếu khóa → không từ đệm (khắt khe như bản đầu)"
        assert nap(dong_y_tu_dem="đi")["dong_y_tu_dem"] == [] and nap(dong_y_tu_dem=["đi", 3, None])["dong_y_tu_dem"] == ["đi"]


# --------------------------------------------------------------------------- "đang soạn tin" trong lúc gom / dựng


@ca
async def test_nhip_go_chi_khi_co_dot_dang_lam(tmp):
    """Anh An 'vì sao không thấy trợ lý đang soạn tin' — nhóm này bị policy `skip` trước LLM nên không có lượt LLM nào gõ hộ;
    MediaBatch phải tự báo 'đang soạn tin' suốt lúc gom ảnh / dựng PDF."""
    g = Gia(tmp)
    await g.mb.nhip_go()
    assert g.go == [], "không có đợt → không gõ"
    await gui_anh(g, 2)
    await g.mb.nhip_go()
    assert g.go == [NHOM], "đang gom ảnh → gõ"
    await g.mb.nhip_go()
    assert g.go == [NHOM, NHOM], "mỗi nhịp một lần gõ"
    g.dong_ho.tien(61)
    await g.mb.tick()        # dựng + gửi PDF + hỏi xóa → da_hoi (chờ người trả lời)
    n = len(g.go)
    await g.mb.nhip_go()
    assert len(g.go) == n, "đã hỏi xong, chờ trả lời → thôi gõ"
    assert [s[0] for s in g.sk] == ["file", "text"]


@ca
async def test_nhip_go_trong_luc_dung_pdf(tmp):
    g = Gia(tmp)
    g.cho_runner = asyncio.Event()
    await gui_anh(g, 2)
    g.dong_ho.tien(61)
    tk = asyncio.create_task(g.mb.tick())
    await doi_den_that(lambda: g.runner_goi)
    await g.mb.nhip_go()
    assert g.go == [NHOM], "lệnh dựng PDF đang chạy → gõ"
    g.cho_runner.set()
    await tk
    assert doc_dot(cac_dot(g)[0])["trang_thai"] == "da_hoi"


@ca
async def test_nhip_go_tat_khi_cau_hinh_tat(tmp):
    g = Gia(tmp, bao_dang_soan=False)
    await gui_anh(g, 2)
    await g.mb.nhip_go()
    assert g.go == []


@ca
async def test_nhip_go_im_khi_dot_cho_thu_lai_hoac_bo_cuoc(tmp):
    g = Gia(tmp)
    await gui_anh(g, 2)
    g.dong_ho.tien(61)
    g.hong_file = 99          # gửi tệp lỗi → đợt hẹn thử lại sau (60 giây): không gõ trong lúc chờ
    await g.mb.tick()
    d = cac_dot(g)[0]
    assert doc_dot(d).get("thu_lai_luc"), doc_dot(d)
    g.go.clear()
    await g.mb.nhip_go()
    assert g.go == [], "đang chờ thử lại → không gõ"
    g.dong_ho.tien(61)        # tới giờ thử lại → lại gõ
    await g.mb.nhip_go()
    assert g.go == [NHOM], "tới hạn thử lại → gõ"


@ca
async def test_nhip_go_loi_sender_khong_lan_ra(tmp):
    g = Gia(tmp)
    g.loi_go = RuntimeError("sidecar chết")
    await gui_anh(g, 1)
    await g.mb.nhip_go()      # không ném
    assert g.go == [NHOM]


@ca
async def test_nhip_go_sender_kieu_cu_khong_co_ham_go(tmp):
    g = Gia(tmp)
    g._sender = _SenderKhongGo(g)
    g.dung_lai()
    await gui_anh(g, 1)
    await g.mb.nhip_go()      # không lỗi
    assert g.go == []


# --------------------------------------------------------------------------- MediaBatch


@ca
async def test_tai_anh_ve_dia_khong_goi_runner_som(tmp):
    g = Gia(tmp)
    assert await g.mb.xu_ly_tin(anh_msg("m1", ts=1_800_000_000_123)) is True
    g.dong_ho.tien(10)
    assert await g.mb.xu_ly_tin(anh_msg("m2", nguoi="u2")) is True
    dots = cac_dot(g)
    assert len(dots) == 1, dots
    assert anh_trong(dots[0]) == ["001.jpg", "002.jpg"]
    assert (dots[0] / "001.jpg").read_bytes() == JPEG + (CDN + "m1.jpg").encode(), "ghi đúng nội dung ảnh gốc (link)"
    assert json.loads((dots[0] / "001.json").read_text(encoding="utf-8")) == {"ts": 1_800_000_000_123}
    dot = doc_dot(dots[0])
    assert dot["trang_thai"] == "dang_gom" and dot["so_anh"] == 2 and dot["bo_qua"] == 0, dot
    assert dot["anh_cuoi"] == T0 + 10
    assert [u for u, _ in g.fetched] == [CDN + "m1.jpg", CDN + "m2.jpg"], "tải ảnh gốc, không phải thumb"
    assert all(n == 20 * 1024 * 1024 for _, n in g.fetched), "trần byte = anh_toi_da_mb"
    assert not [p for p in dots[0].rglob("*") if p.name.endswith(".tmp")], "không để tệp tạm"
    # chưa đủ im lặng → chưa gọi lệnh, chưa gửi gì
    g.dong_ho.tien(59)
    await g.mb.tick()
    assert g.runner_goi == [] and g.sk == []
    assert g.mb.dang_theo_doi(NHOM) is True and g.mb.dang_theo_doi("999") is False
    # nhóm / loại chat ngoài cấu hình: không đụng
    n = len(g.fetched)
    assert await g.mb.xu_ly_tin(anh_msg("x1", chat="999")) is False
    assert await g.mb.xu_ly_tin({**anh_msg("x2"), "chat_type": "dm"}) is False
    assert await g.mb.xu_ly_tin({"chat_id": NHOM}) is False
    assert len(g.fetched) == n and len(cac_dot(g)) == 1


@ca
async def test_dong_dot_sau_im_lang_goi_runner_mot_lan(tmp):
    g = Gia(tmp)
    await gui_anh(g, 3)
    g.dong_ho.tien(60)
    await g.mb.tick()
    assert len(g.runner_goi) == 1, "đúng một lần gọi lệnh cho cả đợt"
    argv = g.runner_goi[0]
    dot_dir = cac_dot(g)[0]
    assert argv[0] == "/opt/hermes/.venv/bin/python3" and argv[argv.index("--anh") + 1] == str(dot_dir)
    ra = Path(argv[argv.index("--ra") + 1])
    gio = time.strftime("%Y%m%d-%H%M", time.gmtime(T0 + 7 * 3600))
    assert ra.parent == dot_dir / "ra" and ra.name == f"bao-cao-chat-luong-{gio}", ra
    assert not any("{" in a for a in argv), "mọi chỗ giữ đã được thay"
    await g.mb.tick()
    g.dong_ho.tien(3)
    await g.mb.tick()
    assert len(g.runner_goi) == 1 and len(g.tep_da_gui()) == 1, "tick lặp không gọi lại / không gửi lại"


@ca
async def test_gui_pdf_roi_xoa_pdf_roi_hoi(tmp):
    g = Gia(tmp)
    dot_dir = await den_hoi(g, 3)
    assert [s[0] for s in g.sk] == ["file", "text"], g.sk
    f = g.sk[0]
    assert f[1] == NHOM and f[4] is True, "lúc gửi, tệp còn trên đĩa"
    assert f[3] == chu("gui_bao_cao", n=3, p=1), f[3]
    assert Path(f[2]).name.startswith("bao-cao-chat-luong-") and Path(f[2]).name.endswith(".pdf")
    t = g.sk[1]
    assert t[1] == NHOM and t[2] == chu("hoi_xoa", n=3), t[2]
    assert t[3] == [], "lúc hỏi xóa, tệp tạm đã bị xóa"
    assert not os.path.exists(f[2]) and g.pdf_con() == []
    assert anh_trong(dot_dir) == ["001.jpg", "002.jpg", "003.jpg"], "ảnh còn nguyên chờ trả lời"
    d = doc_dot(dot_dir)
    assert d["trang_thai"] == "da_hoi" and d["hoi_luc"] == g.dong_ho() and d["so_anh"] == 3 and d["bo_qua"] == 0, d


@ca
async def test_anh_muon_thanh_dot_moi(tmp):
    # (a) ảnh tới sau khi đã im đủ lâu nhưng tick chưa chạy → đợt mới
    g = Gia(tmp)
    await gui_anh(g, 2)
    g.dong_ho.tien(61)
    assert await g.mb.xu_ly_tin(anh_msg("m3")) is True
    dots = cac_dot(g)
    assert len(dots) == 2, dots
    assert anh_trong(dots[0]) == ["001.jpg", "002.jpg"] and anh_trong(dots[1]) == ["001.jpg"]
    await g.mb.tick()
    assert len(g.runner_goi) == 1 and doc_dot(dots[0])["trang_thai"] == "da_hoi"
    assert doc_dot(dots[1])["trang_thai"] == "dang_gom", "đợt mới vẫn đang gom"
    # (b) ảnh tới khi đợt đang dựng (lệnh đang chạy) → đợt mới, đợt cũ không nhận thêm
    g = Gia(tmp / "b")
    await gui_anh(g, 2)
    g.dong_ho.tien(61)
    g.cho_runner = asyncio.Event()
    t = asyncio.create_task(g.mb.tick())
    await doi_den(lambda: g.runner_goi)
    assert await g.mb.xu_ly_tin(anh_msg("m9")) is True
    dots = cac_dot(g)
    assert len(dots) == 2 and anh_trong(dots[0]) == ["001.jpg", "002.jpg"] and anh_trong(dots[1]) == ["001.jpg"], dots
    g.cho_runner.set()
    await t
    assert doc_dot(dots[0])["trang_thai"] == "da_hoi" and doc_dot(dots[1])["trang_thai"] == "dang_gom"
    assert g.tep_da_gui()[0][3] == chu("gui_bao_cao", n=2, p=1), "tệp đầu chỉ chứa 2 ảnh của đợt cũ"
    g.dong_ho.tien(61)
    await g.mb.tick()
    assert len(g.runner_goi) == 2 and len(g.tep_da_gui()) == 2


@ca
async def test_hai_nguoi_xen_ke_mot_dot_dung_thu_tu(tmp):
    g = Gia(tmp)
    ms = [anh_msg("a1", "u1", ts=1_800_000_000_001), anh_msg("b1", "u2", ts=1_800_000_000_002),
          anh_msg("a2", "u1", ts=1_800_000_000_003), anh_msg("b2", "u2", ts=1_800_000_000_004)]
    # tải xong NGƯỢC thứ tự tới → thứ tự vẫn là thứ tự nhận
    g.tre_fetch = {ms[0]["text"]: 0.06, ms[1]["text"]: 0.0, ms[2]["text"]: 0.03, ms[3]["text"]: 0.0}
    await asyncio.gather(*[g.mb.xu_ly_tin(m) for m in ms])
    dots = cac_dot(g)
    assert len(dots) == 1 and anh_trong(dots[0]) == ["001.jpg", "002.jpg", "003.jpg", "004.jpg"], dots
    ghi = [(dots[0] / f"{i:03d}.jpg").read_bytes() for i in range(1, 5)]
    assert ghi == [JPEG + m["text"].encode() for m in ms], "001..004 đúng thứ tự nhận"
    ts = [json.loads((dots[0] / f"{i:03d}.json").read_text(encoding="utf-8"))["ts"] for i in range(1, 5)]
    assert ts == sorted(ts)
    # xen kẽ theo thời gian, mỗi ảnh trong khoảng im lặng của ảnh trước → vẫn MỘT đợt
    g2 = Gia(tmp / "b")
    await g2.mb.xu_ly_tin(anh_msg("c1", "u1"))
    g2.dong_ho.tien(50)
    await g2.mb.xu_ly_tin(anh_msg("c2", "u2"))
    g2.dong_ho.tien(50)
    await g2.mb.xu_ly_tin(anh_msg("c3", "u1"))
    g2.dong_ho.tien(59)
    await g2.mb.tick()
    assert g2.runner_goi == [] and len(cac_dot(g2)) == 1, "mỗi ảnh mới làm lại mốc im lặng"
    g2.dong_ho.tien(1)
    await g2.mb.tick()
    assert len(g2.runner_goi) == 1 and g2.tep_da_gui()[0][3] == chu("gui_bao_cao", n=3, p=1)


@ca
async def test_dong_y_xoa_moi_dot_dang_cho(tmp):
    g = Gia(tmp)
    a = await den_hoi(g, 2)
    b = await den_hoi(g, 1, bat_dau=10)
    assert a != b and len(cac_dot(g)) == 2
    truoc = len(g.sk)
    assert await g.mb.xu_ly_tin(chu_msg("Được")) is True
    assert not a.exists() and not b.exists(), "mọi đợt đang chờ đều bị xóa"
    assert cac_dot(g) == [] and sorted(x.name for x in (g.thu_muc / NHOM).iterdir()) == ["seen.json"], \
        "thư mục chat chỉ còn sổ chống trùng"
    assert len(g.sk) == truoc + 1 and g.sk[-1][:3] == ("text", NHOM, chu("da_xoa", n=3)), g.sk[-1]
    assert g.mb.dang_theo_doi(NHOM) is False
    # đợt chưa hỏi (đang gom) không bị đụng
    c = await den_hoi(g, 2, bat_dau=20)
    await gui_anh(g, 1, bat_dau=30)
    dang_gom = [p for p in cac_dot(g) if p != c]
    assert len(dang_gom) == 1 and doc_dot(dang_gom[0])["trang_thai"] == "dang_gom"
    await g.mb.xu_ly_tin(chu_msg("xóa"))
    assert not c.exists() and dang_gom[0].exists() and anh_trong(dang_gom[0]) == ["001.jpg"]
    assert g.sk[-1][2] == chu("da_xoa", n=2)
    n = len(g.sk)
    await g.mb.xu_ly_tin(chu_msg("xóa"))
    assert len(g.sk) == n, "không còn đợt chờ → im lặng"


@ca
async def test_dong_y_khi_khong_co_dot_cho_bi_bo_qua(tmp):
    g = Gia(tmp)
    assert await g.mb.xu_ly_tin(chu_msg("được")) is True
    assert g.sk == [] and cac_dot(g) == []
    # đợt đang gom
    await gui_anh(g, 2)
    await g.mb.xu_ly_tin(chu_msg("được"))
    d = cac_dot(g)[0]
    assert anh_trong(d) == ["001.jpg", "002.jpg"] and g.sk == []
    # đợt đã gửi tệp nhưng CHƯA hỏi được (câu hỏi gửi lỗi → da_gui)
    g.hong_text = 99
    g.dong_ho.tien(61)
    await g.mb.tick()
    assert doc_dot(d)["trang_thai"] == "da_gui", doc_dot(d)
    n = len(g.sk)
    await g.mb.xu_ly_tin(chu_msg("ok"))
    assert d.exists() and len(g.sk) == n, "chưa hỏi thì chữ 'ok' không xóa gì"
    # tin ảnh có chú thích 'được' là ảnh, không phải đồng ý
    g2 = Gia(tmp / "b")
    da_hoi = await den_hoi(g2, 2)
    n = len(g2.sk)
    await g2.mb.xu_ly_tin(anh_msg("m50", text="được"))
    assert da_hoi.exists() and len(g2.sk) == n and len(cac_dot(g2)) == 2
    # tin chữ dài chứa "được" / người nói tin khác
    for t in ("được rồi anh nhé, mai em gửi", "chưa được", "không", "đừng xóa đi", "hôm nay ok"):
        await g2.mb.xu_ly_tin(chu_msg(t))
    assert da_hoi.exists() and len(g2.sk) == n


@ca
async def test_tin_cua_tro_ly_khong_tinh(tmp):
    g = Gia(tmp)
    d = await den_hoi(g, 2)
    n, nf = len(g.sk), len(g.fetched)
    assert await g.mb.xu_ly_tin(chu_msg("được", is_self=True)) is True
    assert await g.mb.xu_ly_tin({**anh_msg("m77"), "is_self": True}) is True
    assert d.exists() and len(g.sk) == n and len(g.fetched) == nf and len(cac_dot(g)) == 1
    # tin chữ của trợ lý trùng câu hỏi cũng không tính
    assert await g.mb.xu_ly_tin(chu_msg(chu("hoi_xoa", n=2), is_self=True)) is True
    assert d.exists()


@ca
async def test_ttl_24h_tu_xoa(tmp):
    g = Gia(tmp)
    d = await den_hoi(g, 3)
    hoi_luc = doc_dot(d)["hoi_luc"]
    g.dong_ho.tien(24 * 3600 - 1)
    await g.mb.tick()
    assert d.exists(), "chưa đủ 24 giờ kể từ lúc hỏi"
    assert g.dong_ho() - hoi_luc == 24 * 3600 - 1
    g.dong_ho.tien(1)
    await g.mb.tick()
    assert not d.exists() and cac_dot(g) == []
    assert g.sk[-1][:3] == ("text", NHOM, chu("tu_xoa", n=3)), g.sk[-1]
    n = len(g.sk)
    g.dong_ho.tien(3600)
    await g.mb.tick()
    assert len(g.sk) == n, "xóa một lần, báo một lần"
    # hai đợt cùng hết hạn → một dòng báo, cộng dồn
    g2 = Gia(tmp / "b")
    await den_hoi(g2, 2)
    g2.dong_ho.tien(30)
    await den_hoi(g2, 1, bat_dau=10)
    g2.dong_ho.tien(24 * 3600)
    await g2.mb.tick()
    assert cac_dot(g2) == [] and g2.sk[-1][2] == chu("tu_xoa", n=3)


@ca
async def test_gui_loi_thu_lai_roi_bao(tmp):
    g = Gia(tmp)
    g.hong_file = 99
    await gui_anh(g, 2)
    g.dong_ho.tien(61)
    await g.mb.tick()
    d = cac_dot(g)[0]
    assert len(g.tep_da_gui()) == 1 and len(g.runner_goi) == 1
    await g.mb.tick()
    assert len(g.tep_da_gui()) == 1, "chưa tới hạn thử lại"
    g.dong_ho.tien(59)
    await g.mb.tick()
    assert len(g.tep_da_gui()) == 1
    g.dong_ho.tien(1)
    await g.mb.tick()
    assert len(g.tep_da_gui()) == 2, "thử lại lần 1 sau 60 giây"
    g.dong_ho.tien(179)
    await g.mb.tick()
    assert len(g.tep_da_gui()) == 2
    g.dong_ho.tien(1)
    await g.mb.tick()
    assert len(g.tep_da_gui()) == 3, "thử lại lần 2 sau 180 giây"
    g.dong_ho.tien(599)
    await g.mb.tick()
    assert len(g.tep_da_gui()) == 3
    assert g.chu_da_gui() == [], "chưa báo lỗi khi còn lượt thử"
    g.dong_ho.tien(1)
    await g.mb.tick()
    assert len(g.tep_da_gui()) == 4, "thử lại lần 3 sau 600 giây"
    assert [s[2] for s in g.chu_da_gui()] == [chu("loi_gui")], "hết lượt: đúng một dòng báo"
    assert g.chu_da_gui()[0][3] == [], "tệp tạm đã dọn"
    assert len(g.runner_goi) == 1, "tệp dựng xong được dùng lại, không dựng lại"
    assert anh_trong(d) == ["001.jpg", "002.jpg"], "ảnh vẫn được giữ"
    n = len(g.sk)
    g.dong_ho.tien(3600)
    await g.mb.tick()
    await g.mb.xu_ly_tin(chu_msg("được"))
    assert d.exists() and len(g.sk) == n, "tệp chưa gửi được thì chữ 'được' không xóa ảnh, tick không lặp"
    # TTL tính từ lúc báo lỗi
    loi_luc = doc_dot(d)["loi_luc"]
    g.dong_ho.t = loi_luc + 24 * 3600 - 1
    await g.mb.tick()
    assert d.exists()
    g.dong_ho.tien(1)
    await g.mb.tick()
    assert not d.exists() and g.sk[-1][2] == chu("tu_xoa", n=2), "ảnh vẫn xóa được sau TTL"

    # gửi hỏng một lần rồi lành → hỏi xóa, tệp tạm dọn, không dựng lại
    g = Gia(tmp / "b")
    g.hong_file = 1
    await gui_anh(g, 2)
    g.dong_ho.tien(61)
    await g.mb.tick()
    assert g.chu_da_gui() == []
    g.dong_ho.tien(60)
    await g.mb.tick()
    assert [s[0] for s in g.sk] == ["file", "file", "text"] and g.sk[-1][2] == chu("hoi_xoa", n=2)
    assert len(g.runner_goi) == 1 and g.pdf_con() == []
    assert doc_dot(cac_dot(g)[0])["trang_thai"] == "da_hoi"


@ca
async def test_runner_loi_hoac_het_gio(tmp):
    # (a) lệnh ném lỗi (thông điệp có URL: không được lọt ra đâu) → thử lại theo lịch rồi báo một dòng
    g = Gia(tmp)
    g.loi_runner = RuntimeError("hỏng " + CDN + "x.jpg")
    await gui_anh(g, 2)
    g.dong_ho.tien(61)
    await g.mb.tick()
    assert len(g.runner_goi) == 1 and g.sk == []
    for gap in (60, 180, 600):
        g.dong_ho.tien(gap)
        await g.mb.tick()
    assert len(g.runner_goi) == 4
    assert [s[2] for s in g.chu_da_gui()] == [chu("loi_gui")] and g.tep_da_gui() == []
    d = cac_dot(g)[0]
    assert anh_trong(d) == ["001.jpg", "002.jpg"], "ảnh vẫn giữ"
    g.dong_ho.tien(24 * 3600)
    await g.mb.tick()
    assert not d.exists(), "ảnh vẫn bị dọn sau 24 giờ"

    # (b) quá giờ: lệnh treo → bị hủy ở lenh_het_gio_giay, adapter không treo
    g = Gia(tmp / "b", lenh_het_gio_giay=0.05, thu_lai_giay=[])
    g.ngu_runner = 30
    await gui_anh(g, 1)
    g.dong_ho.tien(61)
    bat = time.monotonic()
    await g.mb.tick()
    assert time.monotonic() - bat < 5, "tick không bị lệnh treo giữ lại"
    assert [s[2] for s in g.chu_da_gui()] == [chu("loi_gui")]

    # (c) lệnh trả về rác / không có tệp nào / tệp nằm ngoài thư mục đợt → coi là lỗi
    ngoai = tmp / "ngoai-thu-muc.bin"
    ngoai.write_bytes(b"x")
    xau = [
        lambda a, t: None,
        lambda a, t: {"pdfs": []},
        lambda a, t: {"pdfs": [{"file": str(ngoai), "trang": 1, "anh": 1}]},
        lambda a, t: {"pdfs": [{"file": "../../../ngoai-thu-muc.bin", "trang": 1, "anh": 1}]},
        lambda a, t: {"pdfs": [{"file": str(a / "ra" / "khong-ton-tai.out"), "trang": 1, "anh": 1}]},
    ]
    for i, tv in enumerate(xau):
        g = Gia(tmp / f"c{i}", thu_lai_giay=[])
        g.tra_ve_runner = tv
        await gui_anh(g, 1)
        g.dong_ho.tien(61)
        await g.mb.tick()
        assert g.tep_da_gui() == [] and [s[2] for s in g.chu_da_gui()] == [chu("loi_gui")], (i, g.sk)
        assert ngoai.exists(), "không đụng tệp ngoài thư mục đợt"


@ca
async def test_anh_hong_ghi_khong_tai_duoc(tmp):
    g = Gia(tmp, anh_toi_da_mb=0.001)
    u = lambda k: f"{CDN}{k}.jpg"  # noqa: E731
    g.hv_fetch = {
        u("a1"): OSError("mạng " + u("a1")),
        u("a2"): (b"GIF89a" + b"\x00" * 10, "image/gif"),
        u("a3"): (b"\xff\xd8\xff" + b"x" * 5000, "image/jpeg"),
        u("a5"): (b"", "image/jpeg"),
    }
    g.bo_qua_lenh = 1
    for k in ("a1", "a2", "a3"):
        await g.mb.xu_ly_tin(anh_msg(k))
    await g.mb.xu_ly_tin(anh_msg("a4", url="http://photo.zdn.vn/a4.jpg"))     # http → không hợp lệ
    await g.mb.xu_ly_tin(anh_msg("a5"))
    await g.mb.xu_ly_tin(anh_msg("m6"))
    await g.mb.xu_ly_tin(anh_msg("m7"))
    d = cac_dot(g)[0]
    assert len(anh_trong(d)) == 2, anh_trong(d)
    assert sorted(p.name for p in d.glob("*.json")) == sorted(
        [p.stem + ".json" for p in d.glob("*.jpg")] + ["dot.json"]), "ảnh lỗi không để lại NNN.json mồ côi"
    dot = doc_dot(d)
    assert dot["bo_qua"] == 5 and dot["so_anh"] == 2, dot
    g.dong_ho.tien(61)
    await g.mb.tick()
    assert len(g.runner_goi) == 1
    assert g.tep_da_gui()[0][3] == chu("gui_bao_cao", n=2, p=1)
    t = g.chu_da_gui()[-1][2]
    assert t == chu("khong_tai_duoc", k=6) + "\n" + chu("hoi_xoa", n=2), t
    assert "6 ảnh không tải được" in t, "5 ảnh tải lỗi + 1 ảnh lệnh bỏ qua"

    # toàn bộ ảnh hỏng → không gọi lệnh, báo một dòng, dọn sạch
    g = Gia(tmp / "b")
    g.hv_fetch = {u("z1"): OSError("x"), u("z2"): OSError("y")}
    await g.mb.xu_ly_tin(anh_msg("z1"))
    await g.mb.xu_ly_tin(anh_msg("z2"))
    g.dong_ho.tien(61)
    await g.mb.tick()
    assert g.runner_goi == [] and [s[2] for s in g.sk] == [chu("khong_tai_duoc", k=2)], g.sk
    assert cac_dot(g) == []


@ca
async def test_khoi_phuc_khong_mat_khong_gui_hai_lan(tmp):
    # pha 1: dang_gom — restart giữa lúc gom, ảnh mới vào đúng đợt cũ
    g = Gia(tmp / "p1")
    await gui_anh(g, 2)
    g.dung_lai()
    await g.mb.khoi_phuc()
    assert g.mb.dang_theo_doi(NHOM) is True
    g.dong_ho.tien(10)
    await g.mb.xu_ly_tin(anh_msg("m3"))
    assert len(cac_dot(g)) == 1 and anh_trong(cac_dot(g)[0]) == ["001.jpg", "002.jpg", "003.jpg"]
    g.dong_ho.tien(61)
    await g.mb.tick()
    assert len(g.runner_goi) == 1 and len(g.tep_da_gui()) == 1
    # restart khi đợt đã quá hạn im lặng: xử lý như đã im
    g = Gia(tmp / "p1b")
    await gui_anh(g, 2)
    g.dong_ho.tien(3600)
    g.dung_lai()
    await g.mb.khoi_phuc()
    await g.mb.tick()
    assert len(g.runner_goi) == 1 and len(g.tep_da_gui()) == 1 and doc_dot(cac_dot(g)[0])["trang_thai"] == "da_hoi"

    # pha 2: chết giữa lúc dựng (lệnh chưa trả) → dựng lại đúng một lần, gửi đúng một lần
    g = Gia(tmp / "p2")
    await gui_anh(g, 2)
    g.dong_ho.tien(61)
    g.cho_runner = asyncio.Event()
    t = asyncio.create_task(g.mb.tick())
    await doi_den(lambda: g.runner_goi)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    assert g.sk == []
    g.cho_runner = None
    g.dung_lai()
    await g.mb.khoi_phuc()
    await g.mb.tick()
    assert len(g.runner_goi) == 2 and len(g.tep_da_gui()) == 1 and doc_dot(cac_dot(g)[0])["trang_thai"] == "da_hoi"
    await g.mb.tick()
    assert len(g.tep_da_gui()) == 1

    # pha 3: da_gui — tệp đã gửi, câu hỏi chưa tới → restart chỉ gửi câu hỏi, KHÔNG dựng / gửi tệp lại
    g = Gia(tmp / "p3")
    g.hong_text = 1
    await gui_anh(g, 2)
    g.dong_ho.tien(61)
    await g.mb.tick()
    d = cac_dot(g)[0]
    assert doc_dot(d)["trang_thai"] == "da_gui" and len(g.tep_da_gui()) == 1 and len(g.chu_da_gui()) == 1
    g.dung_lai()
    await g.mb.khoi_phuc()
    g.dong_ho.tien(61)
    await g.mb.tick()
    assert len(g.runner_goi) == 1 and len(g.tep_da_gui()) == 1, "không dựng / không gửi tệp lần hai"
    assert len(g.chu_da_gui()) == 2 and g.chu_da_gui()[-1][2] == chu("hoi_xoa", n=2)
    assert doc_dot(d)["trang_thai"] == "da_hoi"

    # pha 4: da_hoi — restart không hỏi lại; TTL tính tiếp theo mốc đã ghi
    g.dung_lai()
    await g.mb.khoi_phuc()
    g.dong_ho.tien(5)
    await g.mb.tick()
    n = len(g.sk)
    assert n == 3 and d.exists()
    g.dong_ho.tien(24 * 3600)
    await g.mb.tick()
    assert not d.exists() and len(g.sk) == n + 1 and g.sk[-1][2] == chu("tu_xoa", n=2)

    # pha 5: dấu vết dở dang — NNN.json không có ảnh (tải dở) được đếm là ảnh không tải được; dot.json hỏng được dựng lại từ tệp
    g = Gia(tmp / "p5")
    await gui_anh(g, 2)
    d = cac_dot(g)[0]
    (d / "003.json").write_text(json.dumps({"ts": 1}), encoding="utf-8")
    (d / "dot.json.123.7.tmp").write_text("rác", encoding="utf-8")
    (d / "dot.json").write_text("{ hỏng", encoding="utf-8")
    for f in d.iterdir():   # dot.json dựng lại lấy mốc từ mtime tệp → đưa về đúng mốc đồng hồ giả
        os.utime(f, (T0, T0))
    g.dung_lai()
    await g.mb.khoi_phuc()
    assert not (d / "003.json").exists() and not list(d.glob("*.tmp"))
    dot = doc_dot(d)
    assert dot["trang_thai"] == "dang_gom" and dot["so_anh"] == 2, dot
    g.dong_ho.tien(3600)
    await g.mb.tick()
    assert len(g.runner_goi) == 1 and len(g.tep_da_gui()) == 1
    assert g.chu_da_gui()[-1][2].startswith(chu("khong_tai_duoc", k=1)), g.chu_da_gui()[-1][2]


@ca
async def test_hai_nhom_khong_lan(tmp):
    g = Gia(tmp, ch=cau_hinh(Path(tmp) / "mb", hai_nhom=True))
    await gui_anh(g, 2)
    await g.mb.xu_ly_tin(anh_msg("n1", chat=NHOM_2))
    assert len(cac_dot(g, NHOM)) == 1 and len(cac_dot(g, NHOM_2)) == 1
    assert anh_trong(cac_dot(g, NHOM)[0]) == ["001.jpg", "002.jpg"] and anh_trong(cac_dot(g, NHOM_2)[0]) == ["001.jpg"]
    g.dong_ho.tien(61)
    await g.mb.tick()
    assert {s[1] for s in g.sk} == {NHOM, NHOM_2} and len(g.runner_goi) == 2
    caps = {s[1]: s[3] for s in g.tep_da_gui()}
    assert caps[NHOM] == chu("gui_bao_cao", n=2, p=1) and caps[NHOM_2] == chu("gui_bao_cao", n=1, p=1)
    # đồng ý ở nhóm này không xóa nhóm kia
    await g.mb.xu_ly_tin(chu_msg("được", chat=NHOM))
    assert cac_dot(g, NHOM) == [] and len(cac_dot(g, NHOM_2)) == 1
    assert g.sk[-1][1:3] == (NHOM, chu("da_xoa", n=2))
    # TTL cũng theo từng nhóm
    g.dong_ho.tien(24 * 3600)
    await g.mb.tick()
    assert cac_dot(g, NHOM_2) == [] and g.sk[-1][1:3] == (NHOM_2, chu("tu_xoa", n=1))


@ca
async def test_song_song_nhieu_chat(tmp):
    g = Gia(tmp, ch=cau_hinh(Path(tmp) / "mb", hai_nhom=True))
    await gui_anh(g, 1)
    await g.mb.xu_ly_tin(anh_msg("n1", chat=NHOM_2))
    g.dong_ho.tien(61)
    g.cho_runner_chat = {NHOM: asyncio.Event()}
    t = asyncio.create_task(g.mb.tick())
    await doi_den(lambda: any(s[1] == NHOM_2 for s in g.sk if s[0] == "text"))
    assert not t.done() and not any(s[1] == NHOM for s in g.sk), "nhóm kia vẫn chạy trong lúc một nhóm treo lệnh"
    g.cho_runner_chat[NHOM].set()
    await t
    assert {s[1] for s in g.tep_da_gui()} == {NHOM, NHOM_2}


@ca
async def test_thu_muc_day_khong_sap(tmp):
    # (a) thư mục tạm không tạo được (nằm dưới một TỆP): không ném, báo nhóm đúng một dòng
    vo = tmp / "la-tep"
    vo.write_text("tệp thường", encoding="utf-8")
    g = Gia(tmp, ch=cau_hinh(vo / "mb"))
    assert await g.mb.xu_ly_tin(anh_msg("m1")) is True
    assert await g.mb.xu_ly_tin(anh_msg("m2")) is True
    assert [s[2] for s in g.sk] == [chu("loi_gui")], g.sk
    await g.mb.tick()
    await g.mb.khoi_phuc()
    assert g.runner_goi == []
    g.dong_ho.tien(301)
    await g.mb.xu_ly_tin(anh_msg("m3"))
    assert len(g.sk) == 2, "sau thời gian giãn cách thì báo lại"

    # (b) ghi tệp lỗi giữa chừng (đĩa đầy)
    g = Gia(tmp / "b")
    thật = os.replace

    def day(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")
    media_batch.os.replace = day
    try:
        assert await g.mb.xu_ly_tin(anh_msg("m1")) is True
        assert await g.mb.xu_ly_tin(anh_msg("m2")) is True
        await g.mb.tick()
    finally:
        media_batch.os.replace = thật
    assert [s[2] for s in g.sk] == [chu("loi_gui")], g.sk

    # (c) sender ném lỗi: tick / xu_ly_tin không ném, đợt không mất
    g = Gia(tmp / "c")
    g.loi_text = RuntimeError("gửi hỏng " + CDN)
    await gui_anh(g, 1)
    g.dong_ho.tien(61)
    await g.mb.tick()
    d = cac_dot(g)[0]
    assert d.exists() and anh_trong(d) == ["001.jpg"] and doc_dot(d)["trang_thai"] == "da_gui"
    assert await g.mb.xu_ly_tin(chu_msg("ok")) is True


@ca
async def test_nhieu_tep_gui_lan_luot_va_thu_lai_tep_con_lai(tmp):
    g = Gia(tmp)
    g.so_tep = 2
    d = await den_hoi(g, 5)
    ten = [s[0] for s in g.sk]
    assert ten == ["file", "file", "text"], ten
    f1, f2 = g.tep_da_gui()
    assert f1[3] == chu("gui_bao_cao", n=3, p=1) and f2[3] == chu("gui_bao_cao", n=2, p=1)
    assert f1[4] and f2[4] and g.sk[-1][3] == [], "mọi tệp tạm đã xóa trước câu hỏi"
    assert [Path(x).name for x in f2[5]] == [Path(f2[2]).name], "tệp thứ nhất đã xóa NGAY sau khi gửi, trước khi gửi tệp thứ hai"
    assert g.sk[-1][2] == chu("hoi_xoa", n=5) and doc_dot(d)["so_anh"] == 5

    # tệp thứ hai gửi lỗi → thử lại CHỈ tệp thứ hai
    g = Gia(tmp / "b")
    g.so_tep = 2
    g.hong_file_lan = {2}
    await gui_anh(g, 5)
    g.dong_ho.tien(61)
    await g.mb.tick()
    assert [s[0] for s in g.sk] == ["file", "file"] and g.pdf_con() != []
    g.dong_ho.tien(60)
    await g.mb.tick()
    assert [s[0] for s in g.sk] == ["file", "file", "file", "text"], [s[0] for s in g.sk]
    assert g.sk[2][2] == g.sk[1][2] and g.sk[2][2] != g.sk[0][2], "gửi lại đúng tệp bị lỗi, không gửi lại tệp đã tới"
    assert len(g.runner_goi) == 1 and g.pdf_con() == []


@ca
async def test_chet_giua_luc_gui_khong_gui_hai_lan(tmp):
    # (a) chết đúng lúc đang gửi câu hỏi (tệp đã tới nhóm): ghi da_gui NGAY sau khi tệp tới → restart chỉ hỏi, không gửi lại tệp
    g = Gia(tmp / "a")
    await gui_anh(g, 2)
    g.dong_ho.tien(61)
    g.cho_text = asyncio.Event()
    t = asyncio.create_task(g.mb.tick())
    await doi_den(lambda: g.chu_da_gui())
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    d = cac_dot(g)[0]
    assert len(g.tep_da_gui()) == 1 and doc_dot(d)["trang_thai"] == "da_gui", doc_dot(d)
    g.cho_text = None
    g.dung_lai()
    await g.mb.khoi_phuc()
    await g.mb.tick()
    assert len(g.runner_goi) == 1 and len(g.tep_da_gui()) == 1, "không dựng lại, không gửi tệp lần hai"
    assert doc_dot(d)["trang_thai"] == "da_hoi" and g.chu_da_gui()[-1][2] == chu("hoi_xoa", n=2)

    # (b) chết giữa hai tệp: tệp đầu đã ghi nhận → restart chỉ gửi lại tệp thứ hai
    g = Gia(tmp / "b")
    g.so_tep = 2
    await gui_anh(g, 5)
    g.dong_ho.tien(61)
    g.cho_file = {2: asyncio.Event()}
    t = asyncio.create_task(g.mb.tick())
    await doi_den(lambda: len(g.tep_da_gui()) == 2)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    g.cho_file = {}
    g.dung_lai()
    await g.mb.khoi_phuc()
    await g.mb.tick()
    f = g.tep_da_gui()
    assert len(f) == 3 and f[2][2] == f[1][2] and f[1][2] != f[0][2], "chỉ tệp thứ hai được gửi lại"
    assert len(g.runner_goi) == 1 and g.sk[-1][0] == "text" and g.pdf_con() == []


@ca
async def test_khong_dong_dot_khi_con_anh_dang_tai(tmp):
    g = Gia(tmp)
    cham = CDN + "cham.jpg"
    g.cho_fetch = {cham: asyncio.Event()}
    t = asyncio.create_task(g.mb.xu_ly_tin(anh_msg("cham")))
    await doi_den(lambda: g.fetched)
    g.dong_ho.tien(61)                       # đã quá khoảng im lặng, nhưng ảnh đầu vẫn đang tải
    await g.mb.tick()
    d = cac_dot(g)[0]
    assert g.runner_goi == [] and not doc_dot(d).get("dong"), "còn ảnh đang tải thì chưa đóng đợt"
    assert await g.mb.xu_ly_tin(anh_msg("nhanh")) is True
    assert len(cac_dot(g)) == 1, "ảnh tới lúc ảnh khác còn đang tải vẫn vào cùng đợt"
    g.cho_fetch[cham].set()
    await t
    assert anh_trong(d) == ["001.jpg", "002.jpg"] and (d / "001.jpg").read_bytes() == JPEG + cham.encode()
    g.dong_ho.tien(59)
    await g.mb.tick()
    assert g.runner_goi == [], "khoảng im lặng tính lại từ lúc ảnh cuối tải xong"
    g.dong_ho.tien(1)
    await g.mb.tick()
    assert len(g.runner_goi) == 1 and g.tep_da_gui()[0][3] == chu("gui_bao_cao", n=2, p=1)


def test_khong_ghi_noi_dung_vao_log():
    muc = "NOIDUNGRIENGTU"
    ban_ghi = []

    class H(logging.Handler):
        def emit(self, record):
            ban_ghi.append(record.getMessage() + " " + (record.exc_text or "") + " " + str(record.args))

    h = H(level=logging.DEBUG)
    root = logging.getLogger()
    cu_muc = root.level
    root.addHandler(h)
    root.setLevel(logging.DEBUG)

    async def chay(tmp):
        g = Gia(tmp, anh_toi_da_mb=0.001, thu_lai_giay=[1])
        g.hv_fetch = {CDN + "l1.jpg": OSError("mạng " + CDN + "l1.jpg " + muc),
                      CDN + "l2.jpg": (b"\xff\xd8\xff" + b"x" * 5000, "image/jpeg")}
        g.loi_runner = RuntimeError("lệnh hỏng " + CDN + "r.jpg " + muc)
        g.loi_text = RuntimeError("gửi hỏng " + CDN + " " + muc)
        for k in ("l1", "l2", "m3"):
            await g.mb.xu_ly_tin({**anh_msg(k), "sender_name": TEN_NGUOI + muc, "text": CDN + k + ".jpg " + muc})
        await g.mb.xu_ly_tin(chu_msg("nội dung " + muc + " được", sender_name=TEN_NGUOI + muc))
        g.dong_ho.tien(61)
        await g.mb.tick()
        g.dong_ho.tien(2)
        await g.mb.tick()                      # hết lượt thử → báo lỗi (sender ném) + bỏ cuộc
        g.loi_runner = None
        g.dong_ho.tien(24 * 3600 + 10)
        await g.mb.tick()                      # hết TTL → dọn + báo (sender ném)
        await g.mb.khoi_phuc()
        await g.mb.xu_ly_tin({**anh_msg("m9"), "chat_id": "999"})

    try:
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(chay(Path(tmp)))
    finally:
        root.removeHandler(h)
        root.setLevel(cu_muc)
    log = "\n".join(ban_ghi)
    assert ban_ghi, "module phải có ghi vài dòng log (đếm / loại lỗi) để vận hành truy vết được"
    for cam in ("zdn.vn", "photo-stal", "Nguyen", TEN_NGUOI, muc, "https://", "http://"):
        assert cam not in log, f"log lộ nội dung: {cam!r}\n{log}"


def test_xoa_chi_trong_thu_muc():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        goc = tmp / "goc"
        (goc / "c" / "d").mkdir(parents=True)
        (tmp / "gocx").mkdir()
        assert trong_thu_muc(goc, goc / "c" / "d") is True
        assert trong_thu_muc(goc, goc) is False, "chính thư mục gốc không được xóa"
        assert trong_thu_muc(goc, tmp / "gocx") is False, "tiền tố trùng tên không phải con"
        assert trong_thu_muc(goc, tmp) is False
        assert trong_thu_muc(goc, goc / ".." / "gocx") is False, "../ thoát ra ngoài"
        assert trong_thu_muc(goc, goc / "c" / ".." / ".." / "gocx") is False

    async def symlink(tmp):
        ngoai = tmp / "ngoai"
        ngoai.mkdir()
        (ngoai / "giu-lai.txt").write_text("không được đụng", encoding="utf-8")
        (ngoai / "dot.json").write_text(json.dumps({
            "trang_thai": "da_hoi", "hoi_luc": 1.0, "anh_cuoi": 1.0, "so_anh": 1, "bo_qua": 0, "lan_thu": 0}), encoding="utf-8")
        g = Gia(tmp)
        chat_dir = g.thu_muc / NHOM
        chat_dir.mkdir(parents=True)
        try:
            os.symlink(ngoai, chat_dir / "20270101-000000", target_is_directory=True)
        except (OSError, NotImplementedError):
            return "bỏ qua (không tạo được symlink trên máy này)"
        g.dong_ho.tien(10 ** 7)
        await g.mb.tick()
        await g.mb.xu_ly_tin(chu_msg("được"))
        await g.mb.khoi_phuc()
        assert (ngoai / "giu-lai.txt").exists() and (ngoai / "dot.json").exists(), "đường liên kết ra ngoài không được lần theo"
        return "ok"

    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(symlink(Path(tmp)))


# --------------------------------------------------------------------------- chống trùng theo message_id


@ca
async def test_chong_trung_theo_message_id(tmp):
    g = Gia(tmp)
    assert await g.mb.xu_ly_tin(anh_msg("dup1")) is True
    assert await g.mb.xu_ly_tin(anh_msg("dup1", nguoi="u2")) is True, "tin trùng vẫn được nhận (trả True) nhưng bị bỏ"
    d = cac_dot(g)[0]
    assert anh_trong(d) == ["001.jpg"] and len(g.fetched) == 1, "cùng message_id gửi hai lần → MỘT ảnh, tải một lần"
    assert doc_dot(d)["so_tiep"] == 2 and doc_dot(d)["so_anh"] == 1, "không giữ chỗ NNN mới"
    await g.mb.xu_ly_tin(anh_msg("dup2"))
    assert anh_trong(d) == ["001.jpg", "002.jpg"], "id khác nhau → hai ảnh"
    # restart (sidecar lấy bù tin trễ): sổ đã ghi bền → vẫn bỏ, không tải thêm
    g.dung_lai()
    await g.mb.khoi_phuc()
    n = len(g.fetched)
    await g.mb.xu_ly_tin(anh_msg("dup1"))
    await g.mb.xu_ly_tin(anh_msg("dup2"))
    assert len(g.fetched) == n and anh_trong(d) == ["001.jpg", "002.jpg"]
    # sổ sống qua việc đóng đợt, xóa đợt và dọn thư mục chat: tin lấy bù tới muộn không thành đợt mới
    g.dong_ho.tien(61)
    await g.mb.tick()
    await g.mb.xu_ly_tin(chu_msg("được"))
    assert cac_dot(g) == [] and (g.thu_muc / NHOM / "seen.json").exists()
    await g.mb.xu_ly_tin(anh_msg("dup1"))
    assert cac_dot(g) == [] and len(g.fetched) == n
    noi_dung = (g.thu_muc / NHOM / "seen.json").read_text(encoding="utf-8")
    assert "dup1" in noi_dung and "dup2" in noi_dung
    for cam in ("zdn.vn", "http", "photo-stal", TEN_NGUOI, "Nguyen", "u1", "u2"):
        assert cam not in noi_dung, f"sổ chống trùng chỉ chứa id + mốc thời gian, lộ: {cam!r}"
    assert not list((g.thu_muc / NHOM).glob("*.tmp"))

    # ghi sổ lúc giữ chỗ, kể cả khi ảnh tải lỗi sau đó (một tin không được xử lý hai lần); ảnh url hỏng chỉ đếm một lần
    g = Gia(tmp / "b")
    g.hv_fetch = {CDN + "bad.jpg": OSError("mạng")}
    await g.mb.xu_ly_tin(anh_msg("bad"))
    await g.mb.xu_ly_tin(anh_msg("bad"))
    await g.mb.xu_ly_tin(anh_msg("inv", url="http://photo.zdn.vn/i.jpg"))
    await g.mb.xu_ly_tin(anh_msg("inv", url="http://photo.zdn.vn/i.jpg"))
    assert len(g.fetched) == 1 and doc_dot(cac_dot(g)[0])["bo_qua"] == 2

    # hai tin trùng tới ĐỒNG THỜI → vẫn một ảnh
    g = Gia(tmp / "c")
    await asyncio.gather(g.mb.xu_ly_tin(anh_msg("sim")), g.mb.xu_ly_tin(anh_msg("sim")))
    assert len(g.fetched) == 1 and anh_trong(cac_dot(g)[0]) == ["001.jpg"]

    # sổ theo từng nhóm
    g = Gia(tmp / "d", ch=cau_hinh(Path(tmp) / "d" / "mb", hai_nhom=True))
    await g.mb.xu_ly_tin(anh_msg("chung", chat=NHOM))
    await g.mb.xu_ly_tin(anh_msg("chung", chat=NHOM_2))
    assert len(g.fetched) == 2 and len(cac_dot(g, NHOM)) == 1 and len(cac_dot(g, NHOM_2)) == 1


@ca
async def test_khong_co_message_id_thi_khong_chong_trung(tmp):
    g = Gia(tmp)
    for gia_tri in ("", None, "   "):
        m = {**anh_msg("x"), "message_id": gia_tri}
        await g.mb.xu_ly_tin(m)
        await g.mb.xu_ly_tin(m)
    m = anh_msg("x")
    m.pop("message_id")
    await g.mb.xu_ly_tin(m)
    await g.mb.xu_ly_tin(m)
    assert len(g.fetched) == 8 and len(anh_trong(cac_dot(g)[0])) == 8, "thiếu id → không chống trùng, mỗi tin một ảnh"
    seen = g.thu_muc / NHOM / "seen.json"
    assert not seen.exists() or not json.loads(seen.read_text(encoding="utf-8")).get("ids"), "không ghi id rỗng vào sổ"


@ca
async def test_so_chong_trung_hong_hoac_day(tmp):
    # sổ hỏng / sai hình dạng → coi như rỗng, vẫn nhận ảnh và ghi lại sổ hợp lệ
    for i, rac in enumerate(("{ hỏng", "[1, 2, 3]", json.dumps({"ids": 5}), json.dumps({"ids": [1, [2], None, ["ok", "x"]]}), "")):
        g = Gia(tmp / f"h{i}")
        (g.thu_muc / NHOM).mkdir(parents=True)
        (g.thu_muc / NHOM / "seen.json").write_text(rac, encoding="utf-8")
        assert await g.mb.xu_ly_tin(anh_msg("a")) is True
        assert anh_trong(cac_dot(g)[0]) == ["001.jpg"], rac
        await g.mb.xu_ly_tin(anh_msg("a"))
        assert len(g.fetched) == 1, "sổ được ghi lại hợp lệ nên tin trùng sau đó bị bỏ"
        assert "a" in json.loads((g.thu_muc / NHOM / "seen.json").read_text(encoding="utf-8"))["ids"][-1]

    # vòng nhớ chỉ giữ SO_ID_NHO id gần nhất
    cu = media_batch.SO_ID_NHO
    media_batch.SO_ID_NHO = 3
    try:
        g = Gia(tmp / "vong")
        for k in range(1, 6):
            await g.mb.xu_ly_tin(anh_msg(f"v{k}"))
        n = len(g.fetched)
        await g.mb.xu_ly_tin(anh_msg("v5"))
        await g.mb.xu_ly_tin(anh_msg("v3"))
        assert len(g.fetched) == n, "id còn trong vòng nhớ thì bị bỏ"
        await g.mb.xu_ly_tin(anh_msg("v1"))
        assert len(g.fetched) == n + 1, "id đã rơi khỏi vòng nhớ thì nhận lại (giới hạn đã biết)"
        g.dung_lai()
        await g.mb.xu_ly_tin(anh_msg("v1"))
        assert len(g.fetched) == n + 1, "vòng nhớ sau restart vẫn khớp"
        ids = [x[0] for x in json.loads((g.thu_muc / NHOM / "seen.json").read_text(encoding="utf-8"))["ids"]]
        assert len(ids) == 3 and ids[-1] == "v1", ids
    finally:
        media_batch.SO_ID_NHO = cu


# --------------------------------------------------------------------------- tải ảnh thật (máy chủ HTTP cục bộ)


def test_tai_anh_may_chu_cuc_bo():
    truy_cap = []
    dem_503 = {"n": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _ok(self, body, ct="image/jpeg"):
            self.send_response(200)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            truy_cap.append((self.path, self.headers.get("User-Agent"), self.headers.get("Referer")))
            p = self.path
            if p == "/ok.jpg":
                self._ok(JPEG + b"ok")
            elif p == "/big.jpg":
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", "5000")
                self.end_headers()
                self.wfile.write(b"x" * 5000)
            elif p == "/stream.jpg":
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.end_headers()
                self.wfile.write(b"x" * 5000)
            elif p == "/ra-ngoai":
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{self.server.server_address[1]}/ok.jpg")
                self.end_headers()
            elif p == "/trong":
                self.send_response(302)
                self.send_header("Location", "/ok.jpg")
                self.end_headers()
            elif p == "/503":
                dem_503["n"] += 1
                if dem_503["n"] < 3:
                    self.send_response(503)
                    self.end_headers()
                else:
                    self._ok(JPEG + b"sau-retry")
            elif p == "/cam":
                self.send_response(403)
                self.end_headers()
            elif p == "/thieu-ct":
                self.send_response(200)
                self.send_header("Content-Length", "3")
                self.end_headers()
                self.wfile.write(b"abc")
            else:
                self.send_response(404)
                self.end_headers()

    class May(ThreadingHTTPServer):
        def handle_error(self, request, client_address):   # client chủ động ngắt khi quá cỡ — không in traceback
            pass

    srv = May(("127.0.0.1", 0), H)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        nhanh = dict(thu_lai=3, nghi_giay=0.001, han_giay=5)
        body, ct = tai_anh(base + "/ok.jpg", 1000, ["127.0.0.1"], **nhanh)
        assert body == JPEG + b"ok" and ct == "image/jpeg"
        assert truy_cap[0][1] and "Mozilla" in truy_cap[0][1] and truy_cap[0][2] == "https://zalo.me/", truy_cap[0]
        assert tai_anh(base + "/thieu-ct", 1000, ["127.0.0.1"], **nhanh)[0] == b"abc"

        # quá cỡ — khai báo trước (Content-Length) và cả khi không khai báo
        for p in ("/big.jpg", "/stream.jpg"):
            try:
                tai_anh(base + p, 1000, ["127.0.0.1"], **nhanh)
            except LoiTaiAnh:
                pass
            else:
                raise AssertionError(f"{p}: ảnh quá cỡ phải bị từ chối")
        assert [t[0] for t in truy_cap].count("/big.jpg") == 1, "quá cỡ không thử lại"

        # chuyển hướng ra miền ngoài danh sách → từ chối TRƯỚC khi kết nối tới đích
        truoc = len(truy_cap)
        try:
            tai_anh(base + "/ra-ngoai", 1000, ["127.0.0.1"], **nhanh)
        except LoiTaiAnh:
            pass
        else:
            raise AssertionError("chuyển hướng ra miền lạ phải bị từ chối")
        assert [t[0] for t in truy_cap[truoc:]] == ["/ra-ngoai"], "không được lần theo tới đích"
        # chuyển hướng trong cùng miền được phép; danh sách rỗng = từ chối mọi chuyển hướng
        assert tai_anh(base + "/trong", 1000, ["127.0.0.1"], **nhanh)[0] == JPEG + b"ok"
        for ds in (None, []):
            try:
                tai_anh(base + "/trong", 1000, ds, **nhanh)
            except LoiTaiAnh:
                pass
            else:
                raise AssertionError("không có danh sách thì không theo chuyển hướng")
        # 503 thử lại tới khi được; 4xx rõ ràng không thử lại
        assert tai_anh(base + "/503", 1000, ["127.0.0.1"], **nhanh)[0] == JPEG + b"sau-retry"
        assert dem_503["n"] == 3
        truoc = len(truy_cap)
        try:
            tai_anh(base + "/cam", 1000, ["127.0.0.1"], **nhanh)
        except Exception as exc:
            assert getattr(exc, "code", None) == 403
        else:
            raise AssertionError("403 phải lỗi")
        assert len(truy_cap) - truoc == 1
        # giao thức lạ bị từ chối ngay
        for url in ("file:///etc/passwd", "ftp://127.0.0.1/x.jpg", "javascript:1", ""):
            try:
                tai_anh(url, 1000, ["127.0.0.1"], **nhanh)
            except (LoiTaiAnh, ValueError):
                pass
            else:
                raise AssertionError(f"{url!r} phải bị từ chối")

        # fetcher bất đồng bộ dựng từ cấu hình (dùng cho MediaBatch)
        ch = cau_hinh("/tmp/x")
        ch["nhom"][NHOM]["cdn_hop_le"] = ["127.0.0.1"]
        f = make_fetcher(ch)
        body, ct = asyncio.run(f(base + "/trong", 1000))
        assert body == JPEG + b"ok" and ct == "image/jpeg"
    finally:
        srv.shutdown()
        srv.server_close()


# --------------------------------------------------------------------------- chay_lenh: chạy lệnh con thật (runner của MediaBatch)


def _py(code, *args):
    return [sys.executable, "-c", code, *args]


def _chay(coro):
    return asyncio.run(coro)


def _phai_loi(coro, loai=RuntimeError, khong_chua=()):
    try:
        _chay(coro)
    except loai as exc:
        for cam in khong_chua:
            assert cam not in str(exc), f"thông điệp lỗi lộ nội dung stdout: {cam!r}"
        return exc
    raise AssertionError(f"phải ném {loai.__name__}")


def test_chay_lenh_json_hop_le_va_dong_rac():
    assert _chay(media_batch.run_command(_py('import json; print(json.dumps({"pdfs": [], "bo_qua": 2, "loi": ["x"]}))'))) == {
        "pdfs": [], "bo_qua": 2, "loi": ["x"]}
    # lấy DÒNG KHÔNG RỖNG CUỐI: dòng rác / dòng giống JSON dở phía trước, dòng trống phía sau
    r = _chay(media_batch.run_command(_py(
        'import json; print("canh bao rac"); print("{ chua phai json"); print(json.dumps({"a": 1})); print(); print("   ")')))
    assert r == {"a": 1}, r


def test_chay_lenh_loi_khong_lo_stdout():
    bi_mat = "BIMATSTDOUT"
    e = _phai_loi(media_batch.run_command(_py('import sys\nprint(\'{"%s": 1}\')\nsys.exit(3)' % bi_mat)), khong_chua=(bi_mat,))
    assert "3" in str(e), "ghi mã thoát"
    _phai_loi(media_batch.run_command(_py(f'print("khong phai json {bi_mat}")')), khong_chua=(bi_mat,))
    _phai_loi(media_batch.run_command(_py(f'import json; print(json.dumps([1, "{bi_mat}"]))')), khong_chua=(bi_mat,))   # JSON nhưng không phải object
    _phai_loi(media_batch.run_command(_py('pass')))                                                                      # stdout rỗng
    _phai_loi(media_batch.run_command(_py('print("json cuoi bi chen dong rac"); import json; print(json.dumps({"a": 1})); print("rac sau")')))
    e = _phai_loi(media_batch.run_command([str(Path(tempfile.gettempdir()) / "khong-co-lenh-nay-12345")]))              # không chạy được
    assert type(e) is RuntimeError


def test_chay_lenh_tran_stdout():
    e = _phai_loi(media_batch.run_command(_py('print("x" * 3_000_000)')), khong_chua=("xxxxxxxx",))
    assert "quá cỡ" in str(e)


def test_chay_lenh_moi_truong_chi_gom_bien_cho_phep():
    cu = os.environ.get("ZALO_TEST_SECRET")
    os.environ["ZALO_TEST_SECRET"] = "s3cr3t-khong-duoc-lot"
    try:
        r = _chay(media_batch.run_command(_py('import os, json; print(json.dumps({"env": dict(os.environ)}))')))
    finally:
        if cu is None:
            os.environ.pop("ZALO_TEST_SECRET", None)
        else:
            os.environ["ZALO_TEST_SECRET"] = cu
    env = r["env"]
    assert "ZALO_TEST_SECRET" not in env and "s3cr3t-khong-duoc-lot" not in json.dumps(env), env
    # SYSTEMROOT / TEMP / TMP chỉ nạp trên Windows; LC_CTYPE do CHÍNH trình thông dịch Python ≥ 3.7 đặt khi khởi động (PEP 538 ép locale UTF-8
    # khi môi trường là locale C — gặp trong container Hermes, Python 3.14) chứ không phải chay_lenh truyền sang
    cho_phep = {"PATH", "LANG", "LC_ALL", "HOME", "TMPDIR", "TZ", "SYSTEMROOT", "TEMP", "TMP", "LC_CTYPE"}
    assert set(k.upper() for k in env) <= cho_phep, sorted(set(k.upper() for k in env) - cho_phep)
    assert "PATH" in {k.upper() for k in env} or "PATH" not in os.environ


def test_chay_lenh_bi_huy_thi_giet_tien_trinh_con():
    ngu = ('import sys, time\n'
           'f = open(sys.argv[1], "a")\n'
           'while True:\n'
           '    f.write("x"); f.flush(); time.sleep(0.05)\n')

    async def chay(tmp, cach):
        co = tmp / "nhip.txt"
        t = asyncio.create_task(media_batch.run_command(_py(ngu, str(co))))
        await doi_den_that(lambda: co.exists() and co.stat().st_size >= 3)
        if cach == "wait_for":
            try:
                await asyncio.wait_for(t, 0.2)
            except asyncio.TimeoutError:
                pass
            else:
                raise AssertionError("phải quá giờ")
        else:
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass
            else:
                raise AssertionError("phải ném lại CancelledError")
        assert t.done()
        kich_co = co.stat().st_size
        await asyncio.sleep(0.6)
        assert co.stat().st_size == kich_co, "tiến trình con vẫn còn ghi nhịp sau khi bị hủy → chưa bị giết"

    for cach in ("wait_for", "huy_truc_tiep"):
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(chay(Path(tmp), cach))


async def doi_den_that(dieu_kien, toi_da_giay=15):
    han = time.monotonic() + toi_da_giay
    while time.monotonic() < han:
        if dieu_kien():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("hết thời gian chờ điều kiện")


def test_chay_lenh_noi_voi_mediabatch_that():
    """MediaBatch + chay_lenh thật (tiến trình con Python giả lập lệnh dựng tệp) + fetcher / sender giả."""
    kich_ban = (
        'import argparse, json, pathlib\n'
        'ap = argparse.ArgumentParser(); ap.add_argument("--anh"); ap.add_argument("--ra"); a = ap.parse_args()\n'
        'anh = sorted(p for p in pathlib.Path(a.anh).iterdir() if p.suffix in (".jpg", ".png", ".webp"))\n'
        'out = pathlib.Path(a.ra + ".bin"); out.parent.mkdir(parents=True, exist_ok=True); out.write_bytes(b"x" * len(anh))\n'
        'print("dong rac truoc ket qua")\n'
        'print(json.dumps({"pdfs": [{"file": str(out), "trang": 1, "anh": len(anh)}], "bo_qua": 0, "loi": []}))\n')

    async def chay(tmp):
        script = tmp / "lenh_gia.py"
        script.write_text(kich_ban, encoding="utf-8")
        g = Gia(tmp, lenh=[sys.executable, str(script), "--anh", "{anh_dir}", "--ra", "{ra_tien_to}"], lenh_het_gio_giay=60)
        g.mb.runner = media_batch.run_command
        await gui_anh(g, 3)
        g.dong_ho.tien(61)
        await g.mb.tick()
        assert [s[0] for s in g.sk] == ["file", "text"], g.sk
        assert g.sk[0][3] == chu("gui_bao_cao", n=3, p=1) and g.sk[0][4] is True
        assert g.sk[1][2] == chu("hoi_xoa", n=3) and g.pdf_con() == [] and not list(g.thu_muc.rglob("*.bin"))
        assert doc_dot(cac_dot(g)[0])["trang_thai"] == "da_hoi"

    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(chay(Path(tmp)))


# --------------------------------------------------------------------------- chạy như script


def main():
    ds = [(n, f) for n, f in list(globals().items()) if n.startswith("test_") and callable(f)]
    hong = 0
    for ten, ham in ds:
        try:
            ham()
            print(f"ok    {ten}")
        except Exception:  # noqa: BLE001
            hong += 1
            print(f"FAIL  {ten}")
            traceback.print_exc()
    if hong:
        print(f"Media batch tests FAILED: {hong}/{len(ds)}")
        sys.exit(1)
    print(f"Media batch tests passed ({len(ds)})")


if __name__ == "__main__":
    main()
