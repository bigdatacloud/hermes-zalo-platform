"""test_thu_hoi_tin.py — lệnh thu hồi tin: không thu hồi tin ngoài sổ gửi đi; quá giờ từ chối rõ; đã thu hồi bỏ qua; một tin
lỗi không dừng loạt; nhật ký từng tin; bổ sung từ lịch sử chỉ nhận tin của mình + đúng mã; workchat gọi đúng route recall; bộ vận chuyển
workchat ghi sổ có mã app. Không gọi Zalo / máy chủ thật (thay chay_zalo / goi_workchat / API giả).

  python3 tests/test_thu_hoi_tin.py     (exit 0 = xanh)
"""
import asyncio
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SO = Path(tempfile.mkdtemp(prefix="thu-hoi-"))
os.environ["SO_GUI_DI_DIR"] = str(SO)
os.environ["THU_HOI_PLUGIN_DIR"] = str(REPO)
os.environ["THU_HOI_HOME_GOC"] = str(SO / "goc")
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

spec = importlib.util.spec_from_file_location("thu_hoi_tin", REPO / "tools" / "thu-hoi-tin" / "thu_hoi_tin.py")
th = importlib.util.module_from_spec(spec)
spec.loader.exec_module(th)
from features import so_gui_di  # noqa: E402

G = "8000000000000000331"
DM = "8000000000000000312"


def ms(gio_truoc):
    return int((time.time() - gio_truoc * 3600) * 1000)


def gui(nen, chat, ma, gio_truoc=1.0, kieu="group", **kw):
    return so_gui_di.gui_line(nen, chat_id=chat, kieu=kieu, ma_tin=ma, phan=kw.pop("phan", "chu"), thu_tu=0, luot="l1",
                              meta={"profile": "tro-ly-nam", "khoa": kw.pop("khoa", None)}, tom="x", now_ms=ms(gio_truoc), **kw)


def chay(*argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = th.main(list(argv))
    return rc, json.loads(buf.getvalue().strip().splitlines()[-1])


class ThuHoi(unittest.TestCase):
    def setUp(self):
        for f in SO.glob("*.jsonl*"):
            f.unlink()
        self.goi_zalo, self.goi_wc = [], []
        self.zalo_hong = set()

        def zalo(payload):
            self.goi_zalo.append(payload)
            if payload["viec"] == "lich_su":
                return {"chat_id": payload["chat_id"], "tin": [{"ma_tin": "8500000000001", "ma_tin_cli": "1795613445500", "luc": ms(3), "msg_type": "webchat"}]}
            return {"ket_qua": [{"chat_id": t["chat_id"], "ma_tin": t["ma_tin"], "ok": t["ma_tin"] not in self.zalo_hong,
                                 "loi": "zalo_1003: hạn" if t["ma_tin"] in self.zalo_hong else None} for t in payload["tin"]]}

        def wc(app_id):
            self.goi_wc.append(app_id)
            return True, None
        th.chay_zalo, th.goi_workchat = zalo, wc

    def test_ngoai_so_tu_choi_khong_goi_nen_tang(self):
        so_gui_di.append_lines([gui("zalo-user", G, "1", ma_tin_cli="11")], "zalo-user", SO)
        rc, r = chay("thu-hoi", "--ma", f"zalo-user:{G}:999", "--nguoi-yeu-cau", "người vận hành", "--ly-do", "thử")
        self.assertEqual(rc, 1)
        self.assertEqual(r["ket_qua"], [{"ma": f"zalo-user:{G}:999", "ok": False, "loi": "khong_co_trong_so_gui_di"}])
        self.assertEqual(self.goi_zalo, [])
        log = so_gui_di.read_recall_log(SO)
        self.assertEqual([(x["ma"], x["ok"], x["nguoi_yeu_cau"]) for x in log], [(f"zalo-user:{G}:999", False, "người vận hành")])

    def test_qua_gio_tu_choi_ro(self):
        so_gui_di.append_lines([gui("zalo-user", G, "1", gio_truoc=30, ma_tin_cli="11"), gui("workchat", "800000000000000332", "8001", gio_truoc=25, ma_tin_app="m_x")],
                               "zalo-user", SO)
        rc, r = chay("thu-hoi", "--ma", f"zalo-user:{G}:1", "--nguoi-yeu-cau", "người vận hành", "--ly-do", "thử")
        self.assertEqual((rc, r["ket_qua"][0]["loi"]), (1, "qua_han"))
        self.assertEqual(self.goi_zalo, [])

    def test_mot_tin_loi_khong_dung_loat_va_nhat_ky_tung_tin(self):
        so_gui_di.append_lines([gui("zalo-user", G, "1"), gui("zalo-user", G, "2"), gui("zalo-user", DM, "3", kieu="user")], "zalo-user", SO)
        so_gui_di.append_lines([{"loai": "vong", "nen_tang": "zalo-user", "chat_id": G, "ma_tin": "1", "ma_tin_cli": "11"},
                                {"loai": "vong", "nen_tang": "zalo-user", "chat_id": DM, "ma_tin": "3", "ma_tin_cli": "33"}], "zalo-user", SO)
        so_gui_di.append_lines([gui("workchat", "8000000000000000347", "8002", kieu="user", ma_tin_app="m_y", conv="c_1")], "workchat", SO)
        self.zalo_hong = {"2"}
        rc, r = chay("thu-hoi", "--ma", f"zalo-user:{G}:1,zalo-user:{G}:2", "--ma", f"zalo-user:{DM}:3",
                     "--ma", "workchat:8000000000000000347:8002", "--nguoi-yeu-cau", "người vận hành", "--ly-do", "gửi nhầm", "--ma-duyet", "ab12cd")
        self.assertEqual(rc, 1)
        self.assertEqual([(k["ma"].split(":")[-1], k["ok"]) for k in r["ket_qua"]], [("1", True), ("2", False), ("3", True), ("8002", True)])
        tin = self.goi_zalo[0]["tin"]
        self.assertEqual([(t["ma_tin"], t["ma_tin_cli"], t["kieu"]) for t in tin], [("1", "11", "group"), ("2", None, "group"), ("3", "33", "user")],
                         "cliMsgId lấy từ dòng vong; nhóm thiếu cli để script tra lịch sử")
        self.assertEqual(self.goi_wc, ["m_y"])
        log = so_gui_di.read_recall_log(SO)
        self.assertEqual(len(log), 4)
        self.assertTrue(all(x["ma_duyet"] == "ab12cd" and x["ly_do"] == "gửi nhầm" for x in log))
        # chạy lại: tin đã thu hồi bỏ qua, chỉ tin hỏng đi lại
        self.goi_zalo.clear()
        self.zalo_hong = set()
        rc, r = chay("thu-hoi", "--chat", G, "--nguoi-yeu-cau", "người vận hành", "--ly-do", "lần 2")
        self.assertEqual(rc, 0)
        self.assertEqual([t["ma_tin"] for t in self.goi_zalo[0]["tin"]], ["2"])
        self.assertEqual([k.get("bo_qua") for k in r["ket_qua"]], ["da_thu_hoi", None])

    def test_tin_rieng_thieu_cli_bao_ro_khong_goi(self):
        so_gui_di.append_lines([gui("zalo-user", DM, "5", kieu="user")], "zalo-user", SO)
        rc, r = chay("thu-hoi", "--ma", f"zalo-user:{DM}:5", "--nguoi-yeu-cau", "người vận hành", "--ly-do", "thử")
        self.assertEqual((rc, r["ket_qua"][0]["loi"]), (1, "thieu_cli_msg_id"))
        self.assertEqual(self.goi_zalo, [])

    def test_tin_rieng_dong_vong_mang_id_chinh_minh_van_lay_duoc_cli(self):
        # Đo thật tin riêng trợ lý gửi, dòng `vong` (tiếng vọng của chính tin đó) ghi chat_id = ID tài khoản trợ lý
        # (800000000000000339), không phải ID người nhận → ghép theo (chat, mã tin) trượt, báo thieu_cli_msg_id dù sổ có cli.
        # Mã tin Zalo là duy nhất trên nền tảng → ghép theo mã tin khi khoá (chat, mã) không có.
        so_gui_di.append_lines([gui("zalo-user", DM, "8530621523220", kieu="user"),
                                {"loai": "vong", "nen_tang": "zalo-user", "chat_id": "800000000000000339", "kieu": "user",
                                 "ma_tin": "8530621523220", "ma_tin_cli": "1795667904895"}], "zalo-user", SO)
        rc, r = chay("thu-hoi", "--ma", f"zalo-user:{DM}:8530621523220", "--nguoi-yeu-cau", "người vận hành", "--ly-do", "thử")
        self.assertEqual(rc, 0, r)
        tin = self.goi_zalo[0]["tin"]
        self.assertEqual([(t["chat_id"], t["ma_tin"], t["ma_tin_cli"], t["kieu"]) for t in tin], [(DM, "8530621523220", "1795667904895", "user")])

    def test_giu_khong_goi_khong_ghi_nhat_ky(self):
        so_gui_di.append_lines([gui("zalo-user", G, "1", khoa="hop_dinh_ky_the"), gui("zalo-user", G, "2", khoa="khac")], "zalo-user", SO)
        rc, r = chay("thu-hoi", "--chat", G, "--khoa", "hop_dinh_ky_the", "--nguoi-yeu-cau", "người vận hành", "--ly-do", "xem", "--thu")
        self.assertEqual(rc, 0)
        self.assertEqual([x["ma"] for x in r["se_lam"]], [f"zalo-user:{G}:1"], "lọc theo khoá cổng gửi")
        self.assertEqual((self.goi_zalo, so_gui_di.read_recall_log(SO)), ([], []))

    def test_tham_so_sai(self):
        self.assertEqual(chay("thu-hoi", "--nguoi-yeu-cau", "a", "--ly-do", "b")[0], 2, "không --ma / --chat thì không thu hồi gì")
        self.assertEqual(chay("thu-hoi", "--ma", "zalo-user:abc:1", "--nguoi-yeu-cau", "a", "--ly-do", "b")[0], 2)
        self.assertEqual(chay("thu-hoi", "--chat", G, "--nguoi-yeu-cau", "a", "--ly-do", "b")[0], 3, "không tin nào khớp")

    def test_bo_sung_lich_su_chi_tin_cua_minh_dung_ma(self):
        rc, r = chay("bo-sung-lich-su", "--chat", G, "--ma-tin", "8500000000001,8500000000002", "--nguoi-yeu-cau", "người vận hành", "--ly-do", "kiểm thử")
        self.assertEqual(rc, 1, "một mã không có trong lịch sử của mình")
        self.assertEqual([(k["ma"].split(":")[-1], k["ok"]) for k in r["ket_qua"]], [("8500000000001", True), ("8500000000002", False)])
        lines = [x for x in so_gui_di.read_lines("zalo-user", SO) if x.get("loai") == "gui"]
        self.assertEqual([(x["ma_tin"], x["ma_tin_cli"], x["nguon"]) for x in lines], [("8500000000001", "1795613445500", "lich-su")])
        rc, r = chay("liet-ke", "--chat", G)
        self.assertEqual(r["tin"][0]["trang_thai"], "thu_hoi_duoc")
        # script một lần được báo đúng các mã cần tìm (để đọc thêm trang cũ tới khi đủ, không chỉ 50 tin mới nhất)
        self.assertEqual(self.goi_zalo[0].get("can"), ["8500000000001", "8500000000002"])

    # ---- lớp A: lần thu hồi thật không có mã duyệt đúng dạng → vẫn chạy, cảnh báo, nhật ký ghi dạng mã + profile tiến trình
    def test_khong_ma_duyet_van_chay_co_canh_bao_va_ghi_dang(self):
        so_gui_di.append_lines([gui("zalo-user", G, "1", ma_tin_cli="11")], "zalo-user", SO)
        os.environ["HERMES_HOME"] = "/opt/data/profiles/tro-ly-nam"
        try:
            rc, r = chay("thu-hoi", "--ma", f"zalo-user:{G}:1", "--nguoi-yeu-cau", "trợ lý", "--ly-do", "gửi nhầm")
        finally:
            os.environ.pop("HERMES_HOME", None)
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.goi_zalo), 1, "không chặn — vẫn thu hồi")
        self.assertIn("KHÔNG có mã duyệt", r.get("canh_bao") or "")
        x = so_gui_di.read_recall_log(SO)[-1]
        self.assertEqual((x["ma_duyet_dang"], x["profile_chay"]), ("khong", "tro-ly-nam"))

    def test_ma_duyet_dung_dang_khong_canh_bao(self):
        so_gui_di.append_lines([gui("zalo-user", G, "1", ma_tin_cli="11"), gui("zalo-user", G, "2", ma_tin_cli="22")], "zalo-user", SO)
        for ma, (ma_duyet, dang) in (("1", ("20261126T190102-a1b2c3", "cau_noi")), ("2", ("vh-20261126T190102-a1b2c3", "van_hanh"))):
            rc, r = chay("thu-hoi", "--ma", f"zalo-user:{G}:{ma}", "--nguoi-yeu-cau", "người vận hành", "--ly-do", "x", "--ma-duyet", ma_duyet)
            self.assertEqual(rc, 0)
            self.assertNotIn("canh_bao", r)
            self.assertEqual(so_gui_di.read_recall_log(SO)[-1]["ma_duyet_dang"], dang)

    def test_ma_duyet_sai_dang_coi_nhu_khong(self):
        so_gui_di.append_lines([gui("zalo-user", G, "1", ma_tin_cli="11")], "zalo-user", SO)
        rc, r = chay("thu-hoi", "--ma", f"zalo-user:{G}:1", "--nguoi-yeu-cau", "x", "--ly-do", "x", "--ma-duyet", "ok anh duyet roi")
        self.assertIn("canh_bao", r)
        self.assertEqual(so_gui_di.read_recall_log(SO)[-1]["ma_duyet_dang"], "khong")

    def test_giu_khong_canh_bao_khong_nhat_ky(self):
        so_gui_di.append_lines([gui("zalo-user", G, "1", ma_tin_cli="11")], "zalo-user", SO)
        rc, r = chay("thu-hoi", "--ma", f"zalo-user:{G}:1", "--nguoi-yeu-cau", "xin duyệt", "--ly-do", "xem trước", "--thu")
        self.assertEqual(rc, 0)
        self.assertNotIn("canh_bao", r)
        self.assertEqual(so_gui_di.read_recall_log(SO), [])


class WorkchatGhiSo(unittest.TestCase):
    def test_gui_chu_va_tep_ghi_so_co_ma_app(self):
        from transports.workchat.transport import WorkchatTransport
        for f in SO.glob("*.jsonl*"):
            f.unlink()

        class Ids:
            def conv(self, thread): return "c_1"
            def msg(self, app, conv): return "8" + str(abs(hash(app)) % 10**18).zfill(18)
            def app_msg(self, m): return None
            def app_user(self, u): return None

        class Api:
            def __init__(self): self.n = 0
            async def call(self, method, path, **kw):
                self.n += 1
                if path.endswith("/messages"):
                    return 200, {"message": {"id": "m_chu"}}
                return (202, {"pending": {"id": "p1"}}) if self.n == 3 else (200, {"message": {"id": "m_tep%d" % self.n}})

        t = WorkchatTransport(base="https://x", token="t", state=SO / "wc")
        t.ids, t.api = Ids(), Api()
        t._convs = {"c_1": {"kind": "group"}}
        anh = SO / "a.png"
        anh.write_bytes(b"x")
        os.environ["WORKCHAT_ALLOWED_UPLOAD_DIRS"] = str(SO)
        r1 = asyncio.run(t._op_send({"thread_id": "800000000000000332", "message": "Thẻ việc", "so_gui": {"profile": "tro-ly-nam"}}))
        r2 = asyncio.run(t._op_send_attachment({"thread_id": "800000000000000332", "paths": [str(anh), str(anh)]}))
        self.assertTrue(r1["ok"] and r2["ok"], (r1, r2))
        lines = so_gui_di.read_lines("workchat", SO)
        self.assertEqual([(x["ma_tin_app"], x["phan"], x["kieu"]) for x in lines], [("m_chu", "chu", "group"), ("m_tep2", "anh", "group"), (None, "cho_duyet", "group")])
        self.assertEqual(lines[0]["profile"], "tro-ly-nam")
        self.assertEqual(r2["msg_ids"], [lines[1]["ma_tin"]], "tệp chờ duyệt không có mã tin")


if __name__ == "__main__":
    unittest.main(verbosity=1)
