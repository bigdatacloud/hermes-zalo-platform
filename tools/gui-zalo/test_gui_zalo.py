"""test_gui_zalo.py — kiểm gui_zalo.py bằng lệnh `hermes` GIẢ (không gửi Zalo thật).

  python3 test_gui_zalo.py            (chạy được trên laptop lẫn trong container; exit 0 = xanh)
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

DAY = Path(__file__).resolve().parent
SCRIPT = DAY / "gui_zalo.py"
TMP = Path(tempfile.mkdtemp(prefix="gui-zalo-"))
GOC = TMP / "home-goc"
(GOC / "profiles" / "tro-ly-hai").mkdir(parents=True)
(GOC / "profiles" / "tro-ly-bon").mkdir(parents=True)
(GOC / "logs").mkdir()
(GOC / "config.yaml").write_text(
    "gateway:\n  profile_routes:\n"
    "  - {name: nhom-hai, platform: zalo-user, chat_id: '111', profile: tro-ly-hai}\n"
    "  - {name: nhom-b, platform: zalo-user, chat_id: '222', profile: tro-ly-bon}\n"
    "  - {name: tele, platform: telegram, chat_id: '333', profile: tro-ly-hai}\n", encoding="utf-8")
NHAN = TMP / "nhan.json"
GIA = TMP / "hermes-gia.py"
# Lệnh `hermes` giả: mỗi lần gọi GHI THÊM một dòng (một lần gửi có thể gọi nhiều nền tảng); GIA_LOI_NEN_TANG = nền tảng gửi hỏng
# (danh sách, phẩy); mã tin = 7788 cho Zalo, 9911 cho nền tảng khác.
GIA.write_text(
    "import json, os, sys\n"
    "d = {'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'HERMES_HOME': os.environ.get('HERMES_HOME'), 'HOME': os.environ.get('HOME')}\n"
    f"open({str(NHAN)!r}, 'a', encoding='utf-8').write(json.dumps(d) + '\\n')\n"
    "nen = sys.argv[sys.argv.index('--to') + 1].split(':')[0]\n"
    "import time\n"
    "cham = dict(x.split(':') for x in os.environ.get('GIA_CHAM', '').split(',') if x)\n"   # GIA_CHAM=zalo-user:2,workchat:1 (giây)
    "time.sleep(float(cham.get(nen, 0)))\n"
    "mode = os.environ.get('GIA_MODE', 'ok')\n"
    "if nen in os.environ.get('GIA_LOI_NEN_TANG', '').split(','): mode = 'loi'\n"
    "if mode == 'ok': print(json.dumps({'success': True, 'message_id': '7788' if nen == 'zalo-user' else '9911'}))\n"
    "elif mode == 'khong-ma': print(json.dumps({'success': True}))\n"
    "else: print('hermes send: boom ' + nen, file=sys.stderr); sys.exit(1)\n", encoding="utf-8")
dem = {"pass": 0, "fail": 0}
GOI = []   # mọi lần gọi `hermes send` của lần chạy gần nhất (theo thứ tự)


def ok(dk, mo_ta):
    dem["pass" if dk else "fail"] += 1
    print(("PASS " if dk else "FAIL ") + mo_ta)


def chay(*a, home=None, text="Nhắc một nhóm kiểm hàng mẫu", mode="ok", loi_nen_tang="", **env_them):
    """(mã thoát, dòng JSON kết quả, lần gọi gửi ĐẦU TIÊN hoặc None); mọi lần gọi nằm ở GOI (gửi song song: thứ tự gọi không cố định)."""
    if NHAN.exists():
        NHAN.unlink()
    env = dict(os.environ, GUI_ZALO_HOME_GOC=str(GOC), GUI_ZALO_HERMES=f"{sys.executable} {GIA}", GIA_MODE=mode, GIA_LOI_NEN_TANG=loi_nen_tang,
               **env_them)
    env.pop("HERMES_HOME", None)
    env.pop("GUI_ZALO_PLATFORMS", None)   # mặc định của script (test 37)
    if home is not None:
        env["HERMES_HOME"] = str(home)
    r = subprocess.run([sys.executable, str(SCRIPT), *a], input=text, capture_output=True, text=True, env=env, timeout=60)
    try:
        kq = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        kq = {}
    GOI[:] = [json.loads(x) for x in NHAN.read_text(encoding="utf-8").splitlines()] if NHAN.exists() else []
    return r.returncode, kq, (GOI[0] if GOI else None)


rc, kq, nhan = chay("--to", "111", home=GOC / "profiles" / "tro-ly-hai")
ok(rc == 0 and kq.get("ok") is True and kq.get("message_id") == "7788", f"tro-ly-hai gửi vào nhóm giao cho tro-ly-hai → có mã tin ({kq})")
ok(nhan and nhan["HERMES_HOME"] == str(GOC) and nhan["HOME"] == str(GOC), "lệnh gửi chạy ở home GỐC (nơi plugin Zalo nạp), không ở home profile")
ok(nhan and nhan["argv"][:3] == ["send", "--to", "zalo-user:111"] and "--json" in nhan["argv"], f"đúng cú pháp hermes send ({nhan and nhan['argv']})")
ok(nhan and nhan["stdin"] == "Nhắc một nhóm kiểm hàng mẫu", "nội dung đi qua stdin nguyên văn (không lọt vào argv / ps)")

rc, kq, nhan = chay("--to", "222", home=GOC / "profiles" / "tro-ly-hai")
ok(rc != 0 and nhan is None and "tro-ly-bon" in kq.get("loi", ""), f"nhóm giao cho trợ lý KHÁC → từ chối, không gọi gửi ({kq.get('loi')})")
rc, kq, nhan = chay("--to", "999", home=GOC / "profiles" / "tro-ly-hai")
ok(rc != 0 and nhan is None, "nhóm không có trong route → từ chối")
rc, kq, nhan = chay("--to", "333", home=GOC / "profiles" / "tro-ly-hai")
ok(rc != 0 and nhan is None, "route Telegram không tính là nhóm Zalo")
rc, kq, nhan = chay("--to", "111", home=TMP / "noi-khac")
ok(rc != 0 and nhan is None, "HERMES_HOME ngoài home gốc → không biết là trợ lý nào → từ chối")
rc, kq, nhan = chay("--to", "111", "--profile", "tro-ly-bon", home=GOC / "profiles" / "tro-ly-hai")
ok(rc != 0 and nhan is None, "--profile khác trợ lý đang chạy → từ chối (không mượn danh trợ lý khác)")
rc, kq, nhan = chay("--to", "111", "--profile", "tro-ly-hai")
ok(rc == 0 and kq.get("ok") is True, "không có HERMES_HOME (terminal tay) thì dùng --profile")
rc, kq, nhan = chay("--to", "111", home=GOC / "profiles" / "tro-ly-hai", text="   \n")
ok(rc != 0 and nhan is None, "nội dung rỗng → từ chối")
rc, kq, nhan = chay("--to", "111", home=GOC / "profiles" / "tro-ly-hai", mode="khong-ma")
ok(rc != 0 and kq.get("ok") is False, "rc 0 nhưng KHÔNG có mã tin → chưa coi là đã gửi")
rc, kq, nhan = chay("--to", "111", home=GOC / "profiles" / "tro-ly-hai", mode="loi")
ok(rc != 0 and "boom" in kq.get("loi", ""), f"lệnh gửi lỗi → báo nguyên lỗi ({kq.get('loi')})")
rc, kq, nhan = chay("--to", "111", "--thu", home=GOC / "profiles" / "tro-ly-hai")
ok(rc == 0 and nhan is None and kq.get("thu") is True, "--thu: kiểm quyền, KHÔNG gửi")
rc, kq, nhan = chay("--danh-sach", home=GOC / "profiles" / "tro-ly-hai")
ok(rc == 0 and kq.get("nhom") == ["111"], f"--danh-sach: chỉ nhóm Zalo của chính trợ lý ({kq.get('nhom')})")

# Chính sách gửi chủ động ("không được cho tro ly IT gửi lung tung vào nhóm") — file root-owned, cấu hình được
(GOC / "profiles" / "tro-ly-it").mkdir(parents=True)
cfg = (GOC / "config.yaml").read_text(encoding="utf-8")
(GOC / "config.yaml").write_text(cfg + "  - {name: devteam, platform: zalo-user, chat_id: '444', profile: tro-ly-it}\n", encoding="utf-8")
CS = TMP / "chinh-sach.yaml"


def chay_cs(noi_dung_cs, *a, home, **kw):
    if noi_dung_cs is None:
        CS.unlink(missing_ok=True)
    else:
        CS.write_text(noi_dung_cs, encoding="utf-8")
    os.environ["GUI_ZALO_CHINH_SACH"] = str(CS)
    try:
        return chay(*a, home=home, **kw)
    finally:
        os.environ.pop("GUI_ZALO_CHINH_SACH", None)


CAM = "cam_gui_chu_dong:\n  tro-ly-it: \"báo kết quả bằng kanban_complete, không gửi nhóm\"\n"
rc, kq, nhan = chay_cs(CAM, "--to", "444", home=GOC / "profiles" / "tro-ly-it")
ok(rc != 0 and nhan is None and "kanban_complete" in kq.get("loi", ""),
   f"trợ lý bị cấm gửi chủ động → từ chối CẢ nhóm của chính nó, không gọi gửi, nêu chỗ báo thay ({kq.get('loi')})")
rc, kq, nhan = chay_cs(CAM, "--to", "444", "--thu", home=GOC / "profiles" / "tro-ly-it")
ok(rc != 0 and kq.get("ok") is False, "--thu của trợ lý bị cấm cũng báo cấm (không cho thử rồi gửi)")
rc, kq, nhan = chay_cs(CAM, "--to", "111", home=GOC / "profiles" / "tro-ly-hai")
ok(rc == 0 and kq.get("message_id") == "7788", "trợ lý KHÔNG có tên trong chính sách vẫn gửi được vào nhóm của mình")
rc, kq, nhan = chay_cs(None, "--to", "444", home=GOC / "profiles" / "tro-ly-it")
ok(rc == 0 and kq.get("ok") is True, "không có file chính sách → không cấm ai (hành vi cũ, nơi dùng khác)")
rc, kq, nhan = chay_cs("cam_gui_chu_dong: [tro-ly-it\n", "--to", "111", home=GOC / "profiles" / "tro-ly-hai")
ok(rc != 0 and nhan is None and "chính sách" in kq.get("loi", ""), f"file chính sách hỏng → CHẶN HẾT gửi chủ động ({kq.get('loi')})")
rc, kq, nhan = chay_cs("cam_gui_chu_dong: tro-ly-it\n", "--to", "111", home=GOC / "profiles" / "tro-ly-hai")
ok(rc != 0 and nhan is None, "chính sách sai kiểu (không phải bảng tên → lý do) → chặn hết")
rc, kq, nhan = chay_cs(CAM, "--danh-sach", home=GOC / "profiles" / "tro-ly-it")
ok(rc == 0 and kq.get("cam_gui_chu_dong") is True, f"--danh-sach cho trợ lý biết mình bị cấm gửi chủ động ({kq})")
sach = [json.loads(x) for x in (GOC / "logs" / "gui-zalo.log").read_text(encoding="utf-8").splitlines()]
ok(any(x.get("profile") == "tro-ly-it" and x.get("ok") is False and "cam" in json.dumps(x, ensure_ascii=False) for x in sach),
   "lần bị chặn vì chính sách có ghi sổ")
src = SCRIPT.read_text(encoding="utf-8")
ok("tro-ly-it" not in src, "tên trợ lý không nằm trong mã (chỉ trong file chính sách)")

# 24–28. Job cron gửi Zalo — chế độ `-- <lệnh>` (Hermes 0.22.2 multiplex, cron profile phụ không giao được zalo-user;
# job nhắc 19:30 gõ heredoc bị chặn). stdout của lệnh = tin; rỗng = im; lệnh lỗi = không gửi.
os.environ["PYTHONIOENCODING"] = "utf-8"
DAU = TMP / "lenh-da-chay.txt"
HAI = GOC / "profiles" / "tro-ly-hai"


def py(code):
    return ["--", sys.executable, "-c", code]


rc, kq, nhan = chay("--to", "222", *py(f"open({str(DAU)!r}, 'w').write('x'); print('Bài 1')"), home=HAI, text="")
ok(rc != 0 and nhan is None and not DAU.exists(), f"24 bị từ chối quyền → KHÔNG chạy lệnh tạo nội dung ({kq.get('loi')})")
rc, kq, nhan = chay("--to", "111", *py("print('🌱 BÀI 3'); print('Nội dung hôm nay')"), home=HAI, text="")
ok(rc == 0 and kq.get("message_id") == "7788" and nhan and nhan["stdin"] == "🌱 BÀI 3\nNội dung hôm nay",
   f"25 stdout của lệnh = nội dung gửi, qua stdin ({kq}; {nhan and nhan['stdin']!r})")
rc, kq, nhan = chay("--to", "111", *py("print('   ')"), home=HAI, text="")
ok(rc == 0 and nhan is None and kq.get("im") is True, f"26 lệnh in rỗng → KHÔNG gửi, exit 0 (job im hợp lệ) ({kq})")
rc, kq, nhan = chay("--to", "111", *py("import sys; print('nửa tin'); sys.stderr.write('hỏng đọc kho bài'); sys.exit(3)"),
                    home=HAI, text="")
ok(rc == 5 and nhan is None and "hỏng đọc kho bài" in kq.get("loi", ""), f"27 lệnh lỗi → không gửi, exit 5 + đuôi stderr ({rc} {kq})")
rc, kq, nhan = chay("--to", "111", *py("print('Bài 57')"), home=HAI, text="", mode="loi")
ok(rc == 1 and kq.get("noi_dung") == "Bài 57", f"28 gửi hỏng → exit 1, kết quả giữ nội dung để gửi bù ({kq})")

# 29–30: phiên worker Kanban gọi `python3` = /usr/local/bin/python3 KHÔNG có yaml → ModuleNotFoundError,
# tin nhắc một nhóm không đi. Script phải tự chạy lại bằng python có yaml (GUI_ZALO_PY, mặc định python của Hermes).
env_s = dict(os.environ, GUI_ZALO_HOME_GOC=str(GOC), GUI_ZALO_HERMES=f"{sys.executable} {GIA}", GIA_MODE="ok",
             HERMES_HOME=str(GOC / "profiles" / "tro-ly-hai"))
env_s.pop("GUI_ZALO_DA_DOI_PY", None)
try:   # python chạy test có yaml thì dùng nó làm python thay; không có (vd /usr/local/bin/python3 trong container) thì để mặc định
    import yaml  # noqa: F401
    env_s["GUI_ZALO_PY"] = sys.executable
except ModuleNotFoundError:
    env_s.pop("GUI_ZALO_PY", None)
r = subprocess.run([sys.executable, "-S", str(SCRIPT), "--to", "111"], input="Tin thử thiếu yaml", capture_output=True, text=True,
                   env=env_s, timeout=60)   # -S: không nạp site-packages = python thiếu yaml
kq = json.loads((r.stdout.strip().splitlines() or ["{}"])[-1])
ok(r.returncode == 0 and kq.get("message_id") == "7788", f"29 python thiếu yaml → tự chạy lại bằng GUI_ZALO_PY, vẫn gửi ({r.returncode} {kq} {r.stderr[-200:]})")
env_s["GUI_ZALO_PY"] = str(TMP / "khong-co-python")
r = subprocess.run([sys.executable, "-S", str(SCRIPT), "--to", "111"], input="x", capture_output=True, text=True, env=env_s, timeout=60)
kq = json.loads((r.stdout.strip().splitlines() or ["{}"])[-1])
ok(r.returncode == 6 and "yaml" in kq.get("loi", ""), f"30 thiếu yaml + không có python thay → exit 6, báo rõ, không gửi ({r.returncode} {kq})")

# 31–32: job ảnh 08:00 của tro-ly-bon in CHỈ `MEDIA:<png>` → lõi Hermes từ chối "zalo-user had only media
# attachments" (tin có chữ thì ảnh vẫn đi). Tin chỉ có ảnh → thêm một dòng chú thích; tin có chữ → nguyên văn.
ANH = "MEDIA:/opt/data/profiles/tro-ly-bon/workspace/outbox/bao-cao-bao-bi-cont-20261025-0800.png"
rc, kq, nhan = chay("--to", "111", *py(f"print({ANH!r})"), home=HAI, text="")
ok(rc == 0 and nhan and nhan["stdin"] == "📎 bao-cao-bao-bi-cont-20261025-0800.png\n" + ANH,
   f"31 tin CHỈ có MEDIA → thêm chú thích tên file, giữ thẻ MEDIA ({nhan and nhan['stdin']!r})")
CO_CHU = "Tổng hợp 25/10\n" + ANH
rc, kq, nhan = chay("--to", "111", *py(f"print({CO_CHU!r})"), home=HAI, text="")
ok(rc == 0 and nhan and nhan["stdin"] == CO_CHU, f"32a tin có chữ + MEDIA → nguyên văn ({nhan and nhan['stdin']!r})")
GIUA = "Xem ảnh MEDIA:/tmp/a.png nhé"
rc, kq, nhan = chay("--to", "111", text=GIUA, home=HAI)
ok(rc == 0 and nhan and nhan["stdin"] == GIUA, f"32b MEDIA giữa câu chữ → nguyên văn ({nhan and nhan['stdin']!r})")

# 33–35 (khoá nền tảng workchat thay chat-noibo từ): nhóm đã chuyển sang ứng dụng chat — cùng chat_id, route
# platform workchat → gửi qua workchat, lệnh không đổi.
cu = (GOC / "config.yaml").read_text(encoding="utf-8")
(GOC / "config.yaml").write_text(cu.replace("platform: zalo-user, chat_id: '222'", "platform: workchat, chat_id: '222'"), encoding="utf-8")
rc, kq, nhan = chay("--to", "222", home=GOC / "profiles" / "tro-ly-bon")
ok(rc == 0 and nhan and nhan["argv"][:3] == ["send", "--to", "workchat:222"], f"33 nhóm đã chuyển → hermes send workchat ({nhan and nhan['argv']})")
rc, kq, nhan = chay("--to", "111", home=GOC / "profiles" / "tro-ly-hai")
ok(rc == 0 and nhan and nhan["argv"][:3] == ["send", "--to", "zalo-user:111"], "34 nhóm chưa chuyển → vẫn zalo-user")
rc, kq, nhan = chay("--to", "222", home=GOC / "profiles" / "tro-ly-hai")
ok(rc != 0 and nhan is None, f"35 nhóm đã chuyển của trợ lý khác → vẫn bị từ chối (rc={rc})")
# 36 (cách A, người vận hành  — nhóm app SINH ĐÔI dùng chung chat_id với nhóm Zalo): route ở cả hai nền tảng → gửi tới TỪNG nền tảng, Zalo
# trước; mã tin ở mức trên = mã tin Zalo; chi tiết từng nền tảng ở "nen_tang"; sổ một dòng / nền tảng.
(GOC / "config.yaml").write_text(cu + "  - {name: nhom-b-app, platform: workchat, chat_id: '222', profile: tro-ly-bon}\n", encoding="utf-8")
PL = GOC / "profiles" / "tro-ly-bon"
so_truoc = len((GOC / "logs" / "gui-zalo.log").read_text(encoding="utf-8").splitlines())
rc, kq, nhan = chay("--to", "222", home=PL)
ok(rc == 0 and sorted(g["argv"][:3] for g in GOI) == [["send", "--to", "workchat:222"], ["send", "--to", "zalo-user:222"]],
   f"36 route ở cả hai → gửi cả hai (song song; thứ tự kết quả Zalo trước ở 36c) ({[g['argv'][:3] for g in GOI]})")
ok("mot_phan" not in kq, "36e tới đủ mọi nơi → không có cờ mot_phan")
ok(all(g["stdin"] == "Nhắc một nhóm kiểm hàng mẫu" for g in GOI), "36b cùng nội dung tới cả hai nơi")
ok(kq.get("ok") is True and kq.get("message_id") == "7788"
   and kq.get("nen_tang") == [{"platform": "zalo-user", "ok": True, "message_id": "7788"}, {"platform": "workchat", "ok": True, "message_id": "9911"}],
   f"36c kết quả: message_id = Zalo, nen_tang từng nơi ({kq})")
moi = [json.loads(x) for x in (GOC / "logs" / "gui-zalo.log").read_text(encoding="utf-8").splitlines()[so_truoc:]]
ok([(x.get("platform"), x.get("ok"), x.get("message_id")) for x in moi] == [("zalo-user", True, "7788"), ("workchat", True, "9911")],
   f"36d sổ một dòng mỗi nền tảng ({moi})")
# 38. một nền tảng hỏng → vẫn gửi nền tảng kia; exit 0 nếu ÍT NHẤT một nơi tới
rc, kq, nhan = chay("--to", "222", home=PL, loi_nen_tang="zalo-user")
ok(rc == 0 and len(GOI) == 2 and kq.get("message_id") == "9911" and kq["nen_tang"][0]["ok"] is False and "boom zalo-user" in kq["nen_tang"][0]["loi"],
   f"38 Zalo hỏng → vẫn gửi app, exit 0, message_id = nơi tới đầu tiên ({rc} {kq})")
# (rà I3) tới MỘT PHẦN phải thấy được ở mức trên + sổ có dòng cảnh báo riêng
ok(kq.get("mot_phan") is True and "zalo-user" in kq.get("loi", "") and "boom zalo-user" in kq.get("loi", ""),
   f"38e tới một phần → mot_phan: true + loi của nơi hỏng ở mức trên ({kq})")
dong_cuoi = [json.loads(x) for x in (GOC / "logs" / "gui-zalo.log").read_text(encoding="utf-8").splitlines()][-1]
ok(dong_cuoi.get("mot_phan") is True and dong_cuoi.get("ok") is False and "zalo-user" in dong_cuoi.get("loi", ""),
   f"38f sổ có dòng cảnh báo mot_phan ({dong_cuoi})")
rc, kq, nhan = chay("--to", "222", home=PL, loi_nen_tang="workchat")
ok(rc == 0 and kq.get("message_id") == "7788" and kq["nen_tang"][1]["ok"] is False, f"38b app hỏng → Zalo vẫn tới, exit 0 ({rc} {kq})")
rc, kq, nhan = chay("--to", "222", home=PL, loi_nen_tang="zalo-user,workchat")
ok(rc == 1 and kq.get("ok") is False and len(GOI) == 2 and "boom" in kq.get("loi", ""), f"38c cả hai hỏng → exit 1 ({rc} {kq})")
rc, kq, nhan = chay("--to", "222", *py("print('Bài 9')"), home=PL, text="", loi_nen_tang="workchat")
ok(rc == 0 and "noi_dung" not in kq and kq["nen_tang"][1]["ok"] is False,
   f"38d chế độ lệnh, một nơi hỏng → exit 0, KHÔNG kèm noi_dung (gửi bù sẽ gửi lại cả nơi đã tới), nơi hỏng ở nen_tang ({kq})")
# 40 (rà I4). gửi các nền tảng SONG SONG: tổng thời gian ≈ chặng chậm nhất, không cộng dồn; một nền tảng treo bị cắt ở
# GUI_ZALO_GUI_TIMEOUT mà không chặn nền tảng kia.
import time as _t  # noqa: E402
t0 = _t.monotonic()
rc, kq, nhan = chay("--to", "222", home=PL, GIA_CHAM="zalo-user:2,workchat:2")
dt = _t.monotonic() - t0
ok(rc == 0 and len(GOI) == 2 and all(x["ok"] for x in kq["nen_tang"]) and dt < 3.6, f"40 hai chặng 2 giây chạy song song → {dt:.1f} giây (< 3,6; tuần tự ≥ 4)")
t0 = _t.monotonic()
rc, kq, nhan = chay("--to", "222", home=PL, GIA_CHAM="zalo-user:8", GUI_ZALO_GUI_TIMEOUT="2")
dt = _t.monotonic() - t0
ok(rc == 0 and kq.get("message_id") == "9911" and kq.get("mot_phan") is True and "Timeout" in kq["nen_tang"][0]["loi"] and dt < 5,
   f"40b Zalo treo → cắt ở 2 giây, app vẫn tới, exit 0 + mot_phan ({dt:.1f} giây; {kq})")
# 39. hai route cùng chat_id nhưng KHÁC profile → không gửi nơi nào (exit 3), kể cả profile của route Zalo
(GOC / "config.yaml").write_text(cu + "  - {name: nhom-b-app, platform: workchat, chat_id: '222', profile: tro-ly-hai}\n", encoding="utf-8")
rc, kq, nhan = chay("--to", "222", home=PL)
ok(rc == 3 and not GOI and "tro-ly-hai" in kq.get("loi", ""), f"39 route sinh đôi giao profile khác → từ chối, không gửi ({rc} {kq})")
rc, kq, nhan = chay("--to", "222", home=GOC / "profiles" / "tro-ly-hai")
ok(rc == 3 and not GOI, f"39b profile của route app cũng không gửi được (route Zalo của trợ lý khác) ({rc} {kq})")
rc, kq, nhan = chay("--danh-sach", home=PL)
ok(rc == 0 and "222" not in kq.get("nhom", []), f"39c --danh-sach không liệt kê nhóm có route của trợ lý khác ({kq.get('nhom')})")
(GOC / "config.yaml").write_text(cu + "  - {name: nhom-b-app, platform: workchat, chat_id: '222', profile: tro-ly-bon}\n", encoding="utf-8")
rc, kq, nhan = chay("--danh-sach", home=PL)
ok(rc == 0 and kq.get("nhom") == ["222"] and kq.get("nen_tang", {}).get("222") == ["zalo-user", "workchat"],
   f"39d --danh-sach: nhóm sinh đôi một dòng, kèm các nền tảng ({kq})")
# 37 test_gui_zalo_default_platforms: mặc định (không đặt GUI_ZALO_PLATFORMS) = zalo-user, workchat; route khoá cũ chat-noibo KHÔNG còn là
# đường gửi (plugin không đăng ký nền tảng đó nữa) → từ chối rõ ràng, không gửi.
(GOC / "config.yaml").write_text(cu.replace("platform: zalo-user, chat_id: '222'", "platform: chat-noibo, chat_id: '222'"), encoding="utf-8")
rc, kq, nhan = chay("--to", "222", home=GOC / "profiles" / "tro-ly-bon")
ok(rc != 0 and nhan is None and "zalo-user, workchat" in json.dumps(kq, ensure_ascii=False),
   f"37 mặc định zalo-user,workchat; route chat-noibo cũ → không gửi ({rc}, {kq})")
(GOC / "config.yaml").write_text(cu, encoding="utf-8")

log = (GOC / "logs" / "gui-zalo.log").read_text(encoding="utf-8").splitlines()
ok(len(log) >= 6 and all(json.loads(x).get("profile") for x in log), f"mọi lần gửi / từ chối đều ghi sổ ({len(log)} dòng)")
ok(not any("hàng mẫu" in x for x in log), "sổ không chép nội dung tin (chỉ độ dài)")

print(f"== KẾT QUẢ test_gui_zalo: {dem['pass']} PASS / {dem['fail']} FAIL")
sys.exit(1 if dem["fail"] else 0)
