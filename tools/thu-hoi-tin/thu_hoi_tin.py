#!/usr/bin/env python3
"""thu_hoi_tin.py — THU HỒI tin do chính tài khoản trợ lý gửi, trên Zalo (zalo-user) và ứng dụng chat (workchat).

Chỉ thu hồi tin có dòng ``gui`` trong SỔ GỬI ĐI (``features/so_gui_di.py`` + ``sidecar/so-gui-di.js``). Ai gọi: người vận hành bằng tay trong container (uid 10000), hoặc lệnh đã được người vận hành duyệt
có mã. Trợ lý KHÔNG tự chạy lệnh này; không có MCP cho việc này.
Lần chạy thật không có mã duyệt đúng dạng VẪN chạy (container không chặn được) nhưng kết quả có ``canh_bao`` để bộ giám sát của bên triển khai báo người vận hành. Lịch sử nhóm đọc theo trang (``THU_HOI_LICH_SU_TRANG``, mặc định 6).

Dùng (mã tin viết ``<nền tảng>:<chat_id>:<mã tin>``):
  thu_hoi_tin.py liet-ke [--nen-tang P] [--chat X] [--tu T] [--den T] [--khoa K] [--gio N]
  thu_hoi_tin.py thu-hoi --ma zalo-user:<chat>:<mã> [--ma …] --nguoi-yeu-cau "<ai>" --ly-do "<vì sao>" [--ma-duyet <mã>] [--thu]
  thu_hoi_tin.py thu-hoi --chat <chat> [--nen-tang P] [--tu T] [--den T] [--khoa K] --nguoi-yeu-cau … --ly-do … [--thu]
  thu_hoi_tin.py bo-sung-lich-su --chat <nhóm Zalo> --ma-tin <mã>[,<mã>…] --nguoi-yeu-cau … --ly-do …
T = ``YYYY-MM-DDTHH:MM[:SS]`` (không kèm múi giờ = giờ ``THU_HOI_TZ_GIO``, mặc định +7) hoặc mili-giây.

Luật: tin ngoài sổ → từ chối; quá giới hạn giờ của nền tảng (``THU_HOI_GIO_<NỀN TẢNG>``, mặc định 24) → từ chối; đã thu hồi → bỏ qua;
Zalo cần cliMsgId (dòng ``vong`` / ``gui``; tin nhóm thiếu thì bước thu hồi tự tra lịch sử nhóm, chỉ tin của mình; tin riêng thiếu thì
báo thiếu). Một tin lỗi không dừng loạt. Mọi lần chạy thật ghi ``thu-hoi.jsonl`` (lúc, người yêu cầu, lý do, mã duyệt, kết quả từng tin).
In MỘT JSON ở stdout. Mã thoát: 0 mọi tin đã thu hồi (hoặc --thu / liet-ke / bổ sung đủ) · 1 có tin lỗi / bị từ chối · 2 tham số sai ·
3 không tin nào khớp.

Cấu hình (không ghi cứng nơi dùng): ``THU_HOI_HOME_GOC`` (mặc định /opt/data), ``THU_HOI_PLUGIN_DIR`` (mặc định
<gốc>/plugins/zalo-user — nơi lấy mã sổ, script Zalo, tên biến workchat), ``SO_GUI_DI_DIR``, ``THU_HOI_NODE`` (mặc định node),
``THU_HOI_GIO_ZALO_USER`` / ``THU_HOI_GIO_WORKCHAT``, ``THU_HOI_TZ_GIO``. Khoá workchat đọc từ môi trường, không có thì từ ``<gốc>/.env``;
không bao giờ in khoá. Cài vào /opt/data/tools/thu-hoi-tin/ (root, chỉ đọc).
"""
import argparse
import asyncio
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

HOME_GOC = Path(os.environ.get("THU_HOI_HOME_GOC", "/opt/data"))
PLUGIN_DIR = Path(os.environ.get("THU_HOI_PLUGIN_DIR") or (HOME_GOC / "plugins" / "zalo-user"))
NODE = os.environ.get("THU_HOI_NODE", "node")
TZ = dt.timezone(dt.timedelta(hours=float(os.environ.get("THU_HOI_TZ_GIO", "7"))))
NEN_TANG = ("zalo-user", "workchat")
MA_RE = re.compile(r"^(zalo-user|workchat):(\d{1,25}):(\d{1,25})$")
ZALO_TIMEOUT_S = 240
# dạng mã duyệt của bên triển khai. Ở đây chỉ phân DẠNG; kiểm mã thật là việc của bên triển khai (container không kiểm được).
MA_DUYET_DANG = (("cau_noi", re.compile(r"^\d{8}T\d{6}-[0-9a-f]{6}$")), ("van_hanh", re.compile(r"^vh-\d{8}T\d{6}-[0-9a-f]{6}$")))
CANH_BAO_KHONG_MA = ("lần thu hồi này KHÔNG có mã duyệt của người quản trị (cầu nối vận hành) — máy chủ sẽ báo người quản trị ngay. Trợ lý muốn thu hồi "
                     "thì xin người quản trị duyệt, không tự chạy lệnh này")

if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))
from features import so_gui_di  # noqa: E402  (một bản mã sổ — của plugin)


def so_dir():
    return so_gui_di.so_dir(plugin_root=PLUGIN_DIR)


def gioi_han_gio(nen):
    return float(os.environ.get("THU_HOI_GIO_" + nen.upper().replace("-", "_"), "24"))


def mili_giay(t):
    if t is None or t == "":
        return None
    if re.fullmatch(r"\d{12,14}", str(t)):
        return int(t)
    d = dt.datetime.fromisoformat(str(t))
    if d.tzinfo is None:
        d = d.replace(tzinfo=TZ)
    return int(d.timestamp() * 1000)


def gio_vn(ms):
    try:
        return dt.datetime.fromtimestamp(int(ms) / 1000, TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OverflowError):
        return None


def ma_cua(d):
    return "%s:%s:%s" % (d.get("nen_tang"), d.get("chat_id"), d.get("ma_tin"))


def doc_so(nen_tang=NEN_TANG):
    """(dòng gui theo mã, cliMsgId theo (chat, mã tin) + dự phòng ("*", mã tin), mã đã thu hồi thành công). Tra bằng ``cli_cua``."""
    gui, cli = {}, {}
    for nen in nen_tang:
        for d in so_gui_di.read_lines(nen, so_dir()):
            if str(d.get("nen_tang")) != nen or not d.get("ma_tin"):
                continue
            if d.get("loai") == "gui":
                gui.setdefault(ma_cua(d), d)
            if d.get("ma_tin_cli"):
                cli.setdefault((nen, str(d.get("chat_id")), str(d.get("ma_tin"))), str(d.get("ma_tin_cli")))
                # đo thật dòng `vong` của tin RIÊNG mang chat_id = ID chính tài khoản trợ lý, không phải người nhận.
                # Mã tin là duy nhất trên nền tảng → giữ thêm khoá theo mã tin (chỉ dùng khi khoá (chat, mã) không có).
                cli.setdefault((nen, "*", str(d.get("ma_tin"))), str(d.get("ma_tin_cli")))
    da = {str(x.get("ma")) for x in so_gui_di.read_recall_log(so_dir()) if x.get("viec") == "thu_hoi" and x.get("ok")}
    return gui, cli, da


def cli_cua(cli, nen, chat_id, ma_tin):
    """cliMsgId của một tin: khoá (chat, mã) trước, rồi khoá theo riêng mã tin (dòng vong tin riêng mang ID chính mình)."""
    return cli.get((nen, str(chat_id), str(ma_tin))) or cli.get((nen, "*", str(ma_tin)))


def trang_thai(d, cli, da, now_ms):
    ma = ma_cua(d)
    if ma in da:
        return "da_thu_hoi"
    if d.get("phan") == "cho_duyet":
        return "khong_co_tin_de_thu_hoi"
    tuoi_gio = (now_ms - int(d.get("luc") or 0)) / 3_600_000
    if tuoi_gio > gioi_han_gio(str(d.get("nen_tang"))):
        return "qua_han"
    if d.get("nen_tang") == "workchat" and not d.get("ma_tin_app"):
        return "thieu_ma_app"
    if d.get("nen_tang") == "zalo-user" and not cli_cua(cli, d["nen_tang"], d.get("chat_id"), d.get("ma_tin")):
        return "thu_hoi_duoc" if d.get("kieu") == "group" else "thieu_cli_msg_id"
    return "thu_hoi_duoc"


def loc(gui, a):
    tu, den = mili_giay(a.tu), mili_giay(a.den)
    nen = [a.nen_tang] if a.nen_tang else list(NEN_TANG)
    gio = getattr(a, "gio", None)
    moc = (time.time() * 1000 - gio * 3_600_000) if gio else None
    out = []
    for d in gui.values():
        if d.get("nen_tang") not in nen or (a.chat and str(d.get("chat_id")) != a.chat):
            continue
        luc = int(d.get("luc") or 0)
        if (tu and luc < tu) or (den and luc > den) or (moc and luc < moc) or (a.khoa and d.get("khoa") != a.khoa):
            continue
        out.append(d)
    return sorted(out, key=lambda d: (int(d.get("luc") or 0), int(d.get("thu_tu") or 0)))


def dang_ma_duyet(ma):
    """cau_noi / van_hanh / khong — chỉ DẠNG (xem MA_DUYET_DANG)."""
    for ten, mau in MA_DUYET_DANG:
        if ma and mau.match(str(ma)):
            return ten
    return "khong"


def profile_chay():
    """Tên profile của tiến trình đang chạy lệnh (thư mục HERMES_HOME); gốc / không đặt → rỗng."""
    h = os.environ.get("HERMES_HOME", "").rstrip("/")
    return os.path.basename(h) if "/profiles/" in h else ""


def ra(rc, **kw):
    print(json.dumps(kw, ensure_ascii=False))
    return rc


def dong_hien(d, cli, da, now_ms):
    return {"ma": ma_cua(d), "luc": gio_vn(d.get("luc")), "phan": d.get("phan"), "profile": d.get("profile"), "khoa": d.get("khoa"),
            "tom_tat": d.get("tom_tat"), "nguon": d.get("nguon"), "trang_thai": trang_thai(d, cli, da, now_ms)}


# ---------------------------------------------------------------- thực hiện (tách hàm để test thay)
def chay_zalo(payload):
    """Script một lần của plugin (đăng nhập không listener). Trả dict JSON của script; lỗi → {"loi": …}."""
    lenh = [NODE, str(PLUGIN_DIR / "scripts" / "thu_hoi_mot_lan.js")]
    try:
        r = subprocess.run(lenh, input=json.dumps(payload), capture_output=True, text=True, cwd=str(PLUGIN_DIR / "sidecar"),
                           timeout=ZALO_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        return {"loi": "%s: %s" % (type(e).__name__, str(e)[:200])}
    out = (r.stdout or "").strip().splitlines()
    if r.returncode != 0 or not out:
        return {"loi": "rc=%s %s" % (r.returncode, (r.stderr or "").strip()[-300:])}
    try:
        return json.loads(out[-1])
    except ValueError:
        return {"loi": "kết quả script không phải JSON"}


def _env_workchat():
    """(URL, khoá) của kênh workchat: môi trường trước, không có thì <gốc>/.env (chỉ đọc đúng các tên cần). Không in khoá."""
    try:
        from transports.workchat import TOKEN_ENV, URL_ENV
    except ImportError:
        URL_ENV, TOKEN_ENV = ("WORKCHAT_URL",), ("WORKCHAT_TOKEN",)
    can = set(URL_ENV) | set(TOKEN_ENV)
    tep = {}
    try:
        for line in (HOME_GOC / ".env").read_text(encoding="utf-8").splitlines():
            k, _, v = line.strip().partition("=")
            k = k.replace("export ", "").strip()
            if k in can:
                tep[k] = v.strip().strip("'\"")
    except OSError:
        pass
    pick = lambda names: next((os.environ.get(n) or tep.get(n) for n in names if os.environ.get(n) or tep.get(n)), "")  # noqa: E731
    return pick(URL_ENV), pick(TOKEN_ENV)


def goi_workchat(app_id):
    """POST /api/messages/<id app>/recall bằng khoá trợ lý (ranh giới HTTP của bộ vận chuyển workchat). Trả (ok, lỗi)."""
    base, token = _env_workchat()
    if not base or not token:
        return False, "thiếu WORKCHAT_URL / WORKCHAT_TOKEN"
    from transports.workchat.transport import WorkchatApi

    async def _goi():
        api = WorkchatApi(base, token)
        try:
            return await api.call("POST", "/api/messages/%s/recall" % quote(str(app_id)), body={}, retries=2, retry_5xx=False)
        finally:
            await api.close()

    st, j = asyncio.run(_goi())
    if st == 200 and ((j or {}).get("message") or {}).get("recalled"):
        return True, None
    return False, "http %s %s" % (st, str((j or {}).get("error") or (j or {}).get("message") or "")[:160])


# ---------------------------------------------------------------- lệnh
def lenh_liet_ke(a):
    gui, cli, da = doc_so()
    now = int(time.time() * 1000)
    rows = [dong_hien(d, cli, da, now) for d in loc(gui, a)]
    return ra(0, ok=True, so=str(so_dir()), tin=rows)


def chon(a, gui):
    """Danh sách (mã, dòng sổ | None): theo --ma (giữ thứ tự, bỏ trùng) hoặc theo bộ lọc."""
    if a.ma:
        out, seen = [], set()
        for raw in a.ma:
            for m in [x.strip() for x in str(raw).split(",") if x.strip()]:
                if m in seen:
                    continue
                seen.add(m)
                if not MA_RE.match(m):
                    raise ValueError("mã tin sai dạng: %s (dạng <nền tảng>:<chat>:<mã tin>)" % m[:80])
                out.append((m, gui.get(m)))
        return out
    return [(ma_cua(d), d) for d in loc(gui, a)]


def lenh_thu_hoi(a):
    if not a.ma and not a.chat:
        return ra(2, ok=False, loi="cần --ma hoặc --chat (không thu hồi mọi tin của mọi nơi)")
    gui, cli, da = doc_so()
    try:
        ds = chon(a, gui)
    except ValueError as e:
        return ra(2, ok=False, loi=str(e))
    if not ds:
        return ra(3, ok=False, loi="không tin nào trong sổ gửi đi khớp")
    now = int(time.time() * 1000)
    ket, zalo, wc = [], [], []
    for m, d in ds:
        if d is None:
            ket.append({"ma": m, "ok": False, "loi": "khong_co_trong_so_gui_di"})
            continue
        tt = trang_thai(d, cli, da, now)
        if tt == "da_thu_hoi":
            ket.append({"ma": m, "ok": True, "bo_qua": "da_thu_hoi"})
        elif tt != "thu_hoi_duoc":
            ket.append({"ma": m, "ok": False, "loi": tt, "luc": gio_vn(d.get("luc"))})
        elif d["nen_tang"] == "zalo-user":
            zalo.append((m, d))
        else:
            wc.append((m, d))
    if a.thu:
        ke = [{"ma": m, "se_thu_hoi": True, "luc": gio_vn(d.get("luc")), "phan": d.get("phan"), "tom_tat": d.get("tom_tat")} for m, d in zalo + wc]
        return ra(0, ok=True, thu=True, se_lam=ke, khong_lam=[k for k in ket if not k.get("bo_qua")])
    moi = []
    if zalo:
        tin = [{"chat_id": str(d["chat_id"]), "kieu": d.get("kieu") or "user", "ma_tin": str(d["ma_tin"]),
                "ma_tin_cli": cli_cua(cli, "zalo-user", d["chat_id"], d["ma_tin"])} for _, d in zalo]
        r = chay_zalo({"viec": "thu_hoi", "tin": tin})
        theo = {(str(x.get("chat_id")), str(x.get("ma_tin"))): x for x in (r.get("ket_qua") or [])}
        for m, d in zalo:
            x = theo.get((str(d["chat_id"]), str(d["ma_tin"])))
            moi.append({"ma": m, "ok": bool(x and x.get("ok")), "loi": None if x and x.get("ok") else ((x or {}).get("loi") or r.get("loi") or "khong_co_ket_qua")})
    for m, d in wc:
        try:
            ok, loi = goi_workchat(d["ma_tin_app"])
        except Exception as e:  # noqa: BLE001 — một tin lỗi không dừng loạt
            ok, loi = False, "%s: %s" % (type(e).__name__, str(e)[:160])
        moi.append({"ma": m, "ok": ok, "loi": loi})
    ket += moi
    luc = dt.datetime.now(TZ).isoformat(timespec="seconds")
    dang, pchay = dang_ma_duyet(a.ma_duyet), profile_chay()
    so_gui_di.log_recall([{"luc": luc, "viec": "thu_hoi", "nguoi_yeu_cau": a.nguoi_yeu_cau, "ly_do": a.ly_do, "ma_duyet": a.ma_duyet,
                           "ma_duyet_dang": dang, "profile_chay": pchay,
                           **{k: v for k, v in k_.items() if k in ("ma", "ok", "loi", "bo_qua")}} for k_ in ket], so_dir())
    tat_ca = all(k.get("ok") for k in ket)
    them = {"canh_bao": CANH_BAO_KHONG_MA} if dang == "khong" else {}
    return ra(0 if tat_ca else 1, ok=tat_ca, ket_qua=ket, nhat_ky=str(so_dir() / so_gui_di.LOG_NAME), **them)


def lenh_bo_sung(a):
    ma = [x.strip() for x in str(a.ma_tin).split(",") if x.strip()]
    if not re.fullmatch(r"\d{1,25}", a.chat or "") or not ma or not all(re.fullmatch(r"\d{1,25}", x) for x in ma):
        return ra(2, ok=False, loi="--chat và --ma-tin phải là mã số")
    gui, _, _ = doc_so(("zalo-user",))
    r = chay_zalo({"viec": "lich_su", "chat_id": a.chat, "can": ma})
    if r.get("loi"):
        return ra(1, ok=False, loi="không đọc được lịch sử nhóm: " + str(r["loi"]))
    cua_minh = {str(t.get("ma_tin")): t for t in (r.get("tin") or [])}
    luot = so_gui_di.new_luot()
    them, ket = [], []
    for i, m in enumerate(ma):
        key = "zalo-user:%s:%s" % (a.chat, m)
        t = cua_minh.get(m)
        if key in gui:
            ket.append({"ma": key, "ok": True, "bo_qua": "da_co_trong_so"})
        elif not t:
            ket.append({"ma": key, "ok": False, "loi": "khong_thay_trong_lich_su_cua_minh"})
        else:
            them.append(so_gui_di.gui_line("zalo-user", chat_id=a.chat, kieu="group", ma_tin=m, phan=t.get("msg_type") or "?", thu_tu=i,
                                           luot=luot, meta={"profile": None, "khoa": None}, tom="", now_ms=int(t.get("luc") or 0) or None,
                                           nguon="lich-su", ma_tin_cli=str(t.get("ma_tin_cli")), bang_chung="lich su nhom Zalo: tin cua chinh tai khoan"))
            ket.append({"ma": key, "ok": True, "cli": str(t.get("ma_tin_cli")), "luc": gio_vn(t.get("luc"))})
    if them and not so_gui_di.append_lines(them, "zalo-user", so_dir()):
        return ra(1, ok=False, loi="không ghi được sổ gửi đi " + str(so_dir()))
    luc = dt.datetime.now(TZ).isoformat(timespec="seconds")
    so_gui_di.log_recall([{"luc": luc, "viec": "bo_sung_lich_su", "nguoi_yeu_cau": a.nguoi_yeu_cau, "ly_do": a.ly_do,
                           **{k: v for k, v in k_.items() if k in ("ma", "ok", "loi", "bo_qua")}} for k_ in ket], so_dir())
    tat_ca = all(k.get("ok") for k in ket)
    return ra(0 if tat_ca else 1, ok=tat_ca, ket_qua=ket)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="lenh", required=True)
    lk = sub.add_parser("liet-ke")
    th = sub.add_parser("thu-hoi")
    bs = sub.add_parser("bo-sung-lich-su")
    for p in (lk, th):
        p.add_argument("--nen-tang", choices=NEN_TANG)
        p.add_argument("--chat")
        p.add_argument("--tu")
        p.add_argument("--den")
        p.add_argument("--khoa")
    lk.add_argument("--gio", type=float, help="chỉ tin trong N giờ gần nhất")
    th.add_argument("--ma", action="append", default=[], help="<nền tảng>:<chat>:<mã tin> (lặp lại hoặc cách nhau dấu phẩy)")
    th.add_argument("--ma-duyet", default=None)
    th.add_argument("--thu", action="store_true", help="chỉ in việc sẽ làm, không gọi nền tảng, không ghi nhật ký")
    bs.add_argument("--chat", required=True)
    bs.add_argument("--ma-tin", required=True)
    for p in (th, bs):
        p.add_argument("--nguoi-yeu-cau", required=True)
        p.add_argument("--ly-do", required=True)
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    for k in ("nguoi_yeu_cau", "ly_do"):
        v = getattr(a, k, None)
        if v is not None and (not v.strip() or len(v) > 300):
            return ra(2, ok=False, loi="--%s rỗng hoặc dài quá 300 ký tự" % k.replace("_", "-"))
    if getattr(a, "chat", None) and not re.fullmatch(r"\d{1,25}", a.chat):
        return ra(2, ok=False, loi="--chat phải là mã số")
    try:
        mili_giay(getattr(a, "tu", None)), mili_giay(getattr(a, "den", None))
    except ValueError:
        return ra(2, ok=False, loi="--tu / --den sai dạng thời gian")
    return {"liet-ke": lenh_liet_ke, "thu-hoi": lenh_thu_hoi, "bo-sung-lich-su": lenh_bo_sung}[a.lenh](a)


if __name__ == "__main__":
    sys.exit(main())
