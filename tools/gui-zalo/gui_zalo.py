"""gui_zalo.py — một trợ lý gửi tin Zalo CHỦ ĐỘNG (phiếu Kanban, cron, terminal) — CHỈ vào nhóm đã giao cho chính trợ lý đó.

Vì sao có: worker Kanban chạy với HERMES_HOME = home profile, còn plugin Zalo chỉ nạp ở home GỐC (một tài
khoản Zalo = một kết nối nhận tin). `hermes -p <profile> send` vì thế báo "no targets"; bật plugin Zalo trong profile để "sửa" thì
mở kết nối thứ hai. Đường đúng: `hermes send` ở home gốc (bộ gửi độc lập, KHÔNG mở
listener — không đá kết nối của gateway). Chốt chặn nhóm / file vẫn ở sidecar (GROUP GUARD).

Dùng:
  python3 /opt/data/tools/gui-zalo/gui_zalo.py --danh-sach                 # nhóm Zalo của chính trợ lý đang chạy
  python3 /opt/data/tools/gui-zalo/gui_zalo.py --to <chat_id> --thu        # kiểm quyền, không gửi
  printf '%s' "nội dung" | python3 /opt/data/tools/gui-zalo/gui_zalo.py --to <chat_id>
  python3 /opt/data/tools/gui-zalo/gui_zalo.py --to <chat_id> --file /đường/dẫn.txt
  python3 /opt/data/tools/gui-zalo/gui_zalo.py --to <chat_id> -- <lệnh…>   # job cron: stdout của lệnh là tin; rỗng = im
Kết quả: một dòng JSON ở stdout — ``ok``, ``profile``, ``to``, ``message_id`` (mã tin của nền tảng ĐẦU TIÊN đã tới, theo thứ tự
GUI_ZALO_PLATFORMS: Zalo trước), ``nen_tang`` = ``[{platform, ok, message_id | loi}]`` từng nền tảng đã thử. Một lần gửi tới không được
coi là đã gửi khi không có mã tin (rc 0 không mã tin chưa phải đã gửi).

Nhóm SINH ĐÔI (cách A, nhóm trên ứng dụng chat dùng CHUNG chat_id với nhóm Zalo, route ở cả hai nền tảng): gửi tới TỪNG
nền tảng có route, Zalo trước; một nơi hỏng không chặn nơi kia; sổ ghi MỘT dòng mỗi nền tảng. Mọi route của chat_id đó (trong
GUI_ZALO_PLATFORMS) phải giao cho CHÍNH trợ lý đang gửi — lệch profile thì không gửi nơi nào. Một dòng duyệt gửi của job (cổng duyệt ngoài
script này) vì thế phủ cả hai nơi.

Gửi các nền tảng SONG SONG, mỗi lần gửi tối đa GUI_ZALO_GUI_TIMEOUT giây (mặc định 150): tổng ≈ chặng chậm nhất. Tới MỘT PHẦN →
exit 0 nhưng kết quả có ``mot_phan: true`` + ``loi`` (nơi hỏng) ở mức trên, sổ thêm một dòng ``mot_phan`` (``ok: false``).

Mã thoát: 0 tới ÍT NHẤT một nền tảng (hoặc lệnh in rỗng = im, --thu, --danh-sach) · 1 không nền tảng nào tới (kết quả giữ ``noi_dung``
ở chế độ lệnh để gửi bù; tới được một phần thì KHÔNG kèm ``noi_dung`` — nơi hỏng chỉ nằm ở ``nen_tang``) · 2 thiếu tham số / nội dung rỗng / không biết
là trợ lý nào · 3 nhóm không giao cho trợ lý này (hoặc route của nhóm giao nhiều trợ lý) / không có route · 4 bị cấm gửi chủ động theo
chính sách (hoặc tệp chính sách hỏng) · 5 lệnh tạo nội dung lỗi · 6 python thiếu yaml và không chạy lại được.

Cấu hình (không hardcode): GUI_ZALO_HOME_GOC (mặc định /opt/data), GUI_ZALO_HERMES (mặc định /opt/hermes/bin/hermes),
GUI_ZALO_PLATFORM (mặc định zalo-user), GUI_ZALO_PLUGIN_DIR (thư mục plugin chứa outbound-deny.json khi cài rời, mặc định
<home gốc>/plugins/zalo-user), GUI_ZALO_CHINH_SACH (mặc định chinh-sach.yaml cạnh script — thư mục root, container không
sửa được). Danh sách nhóm của từng trợ lý = `gateway.profile_routes` trong config gốc. Chính sách `cam_gui_chu_dong: {<trợ lý>: <lý do
+ chỗ báo thay>}`: trợ lý có tên KHÔNG được gửi chủ động vào chat nào; không có file = không cấm ai; file hỏng = chặn hết.
Cài vào /opt/data/tools/gui-zalo/ (root, chỉ đọc — đường gọi không đổi). Mẫu chính sách: chinh-sach.yaml.mau.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

HOME_GOC = Path(os.environ.get("GUI_ZALO_HOME_GOC", "/opt/data"))
HERMES = os.environ.get("GUI_ZALO_HERMES", "/opt/hermes/bin/hermes")
PLATFORM = os.environ.get("GUI_ZALO_PLATFORM", "zalo-user")
# ứng dụng chat chạy SONG SONG với Zalo. Nhóm đã chuyển hẳn giữ NGUYÊN chat_id (ID Zalo cũ), route đổi platform
# thành workchat (khoá cũ chat-noibo — route mang khoá cũ không còn là đường gửi) → lệnh gửi không đổi; cuộc trò chuyện chỉ có
# trên app có chat_id bí danh riêng. Nhóm SINH ĐÔI (cách A) có route cùng chat_id ở cả hai → gửi tới cả hai theo THỨ TỰ này
# (Zalo trước: mã tin ở mức trên của kết quả là của Zalo khi Zalo tới).
PLATFORMS = [p.strip() for p in os.environ.get("GUI_ZALO_PLATFORMS", f"{PLATFORM},workchat").split(",") if p.strip()]
SO = HOME_GOC / "logs" / "gui-zalo.log"
CHINH_SACH = Path(os.environ.get("GUI_ZALO_CHINH_SACH", str(Path(__file__).resolve().parent / "chinh-sach.yaml")))
LENH_TIMEOUT = int(os.environ.get("GUI_ZALO_LENH_TIMEOUT", "3000"))   # < cron.script_timeout_seconds (3600) của Hermes
# Thời hạn MỖI lần `hermes send` (một nền tảng). Các nền tảng gửi SONG SONG nên tổng thời gian gửi ≈ chặng chậm nhất ≤ thời hạn này (một
# nền tảng treo không chặn nền tảng kia). Bên gọi phải chờ ≥ thời hạn này + vài giây khởi động.
GUI_TIMEOUT = float(os.environ.get("GUI_ZALO_GUI_TIMEOUT", "150"))
CHU_THICH = os.environ.get("GUI_ZALO_CHU_THICH", "📎 {ten}")
THE_ANH = re.compile(r"""MEDIA:\s*("[^"]+"|'[^']+'|\S+)""")
# Cuộc trò chuyện không nhận gì từ trợ lý trên một nền tảng (features/outbound_deny.py — cùng tệp, cùng dạng; công cụ này chạy rời nên đọc
# thẳng): nhóm sinh đôi có nền tảng bị chặn thì chỉ gửi nền tảng còn lại, không thành "tới một phần". Bộ vận chuyển vẫn chặn lần nữa.
# Tìm tệp theo thứ tự: CHAT_OUTBOUND_DENY_FILE → gốc plugin khi script chạy TRONG plugin (<plugin>/tools/gui-zalo/) → thư mục plugin
# GUI_ZALO_PLUGIN_DIR (mặc định <home gốc>/plugins/zalo-user, chỗ cài theo README) khi script cài RỜI ở <home gốc>/tools/gui-zalo/.
PLUGIN_DIR = Path(os.environ.get("GUI_ZALO_PLUGIN_DIR") or str(HOME_GOC / "plugins" / "zalo-user"))


def _tep_chan():
    if os.environ.get("CHAT_OUTBOUND_DENY_FILE"):
        return Path(os.environ["CHAT_OUTBOUND_DENY_FILE"])
    trong_plugin = Path(__file__).resolve().parents[2] / "outbound-deny.json"
    return trong_plugin if trong_plugin.is_file() else PLUGIN_DIR / "outbound-deny.json"


DENY_FILE = _tep_chan()


def bo_nen_tang_bi_chan(chat, nen_tang):
    """→ (nền tảng còn gửi, nền tảng bị chặn). Tệp thiếu / hỏng → không chặn gì (bộ vận chuyển giữ bản đọc được lần trước)."""
    try:
        doc = json.loads(DENY_FILE.read_text(encoding="utf-8"))
        plats = (doc.get("platforms") or {}) if isinstance(doc, dict) and doc.get("version") == 1 else {}
    except (OSError, ValueError, AttributeError):
        plats = {}
    chan = [n for n in nen_tang if isinstance(plats.get(n), dict) and str(chat) in {str(x) for x in plats[n].get("chat_ids") or []}]
    return [n for n in nen_tang if n not in chan], chan


def chu_thich_anh(noi_dung):
    """Sự cố lõi Hermes từ chối tin CHỈ có `MEDIA:` tới platform plugin ("had only media attachments"); có chữ thì
    ảnh vẫn tới bộ gửi plugin (chữ = chú thích). Tin chỉ có thẻ ảnh → thêm một dòng chú thích đầu tin; còn lại giữ nguyên văn."""
    the = [m.group(1).strip("\"'") for m in THE_ANH.finditer(noi_dung)]
    if not the or THE_ANH.sub("", noi_dung).strip():
        return noi_dung
    return CHU_THICH.format(ten=", ".join(Path(p).name for p in the)) + "\n" + noi_dung.strip()


def doc_chinh_sach():
    """(bảng trợ lý bị cấm gửi chủ động → lý do, lỗi). Không có file → ({}, None); file hỏng / sai kiểu → (None, lỗi) = chặn hết."""
    if not CHINH_SACH.exists():
        return {}, None
    try:
        import yaml
        d = yaml.safe_load(CHINH_SACH.read_text(encoding="utf-8"))
        d = {} if d is None else d
        cam = d.get("cam_gui_chu_dong", {}) if isinstance(d, dict) else None
        cam = {} if cam is None else cam
        if not isinstance(cam, dict):
            raise ValueError("cam_gui_chu_dong phải là bảng <trợ lý>: <lý do>")
        return {str(k): str(v or "") for k, v in cam.items()}, None
    except Exception as e:  # noqa: BLE001 — chính sách đọc không được thì không đoán: chặn hết
        return None, f"file chính sách {CHINH_SACH} hỏng ({type(e).__name__}: {str(e)[:120]}) — chặn mọi gửi chủ động tới khi sửa"


def ghi_so(**kw):
    kw["luc"] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(SO, "a", encoding="utf-8") as f:
            f.write(json.dumps(kw, ensure_ascii=False) + "\n")
    except OSError:
        pass


def ket_qua(ma, **kw):
    print(json.dumps(kw, ensure_ascii=False))
    return ma


def tro_ly_dang_chay(khai):
    """Tên profile từ HERMES_HOME (worker Kanban / cron luôn có); không có HERMES_HOME thì dùng --profile."""
    hh = os.environ.get("HERMES_HOME", "").strip()
    if not hh:
        return khai, None
    p, goc = Path(hh).resolve(), HOME_GOC.resolve()
    if p == goc:
        ten = "default"
    elif p.parent == goc / "profiles":
        ten = p.name
    else:
        return None, f"HERMES_HOME={hh} không thuộc home gốc {HOME_GOC} — không biết đang là trợ lý nào"
    if khai and khai != ten:
        return None, f"--profile {khai} khác trợ lý đang chạy ({ten}) — không được gửi dưới danh trợ lý khác"
    return ten, None


def nhom_cua(ten):
    """(chat của trợ lý ``ten``, {chat: [(nền tảng, profile)] theo thứ tự PLATFORMS}). Chat "của" ``ten`` khi MỌI route của nó (trong PLATFORMS)
    giao cho ``ten`` — nhóm sinh đôi có route giao trợ lý khác thì không phải của ai (từ chối gửi, sửa route)."""
    import yaml
    c = yaml.safe_load((HOME_GOC / "config.yaml").read_text(encoding="utf-8")) or {}
    routes = (c.get("gateway") or {}).get("profile_routes") or []
    if isinstance(routes, dict):
        routes = [dict(v, name=k) for k, v in routes.items()]
    duong = {}
    for nen in PLATFORMS:
        for r in routes:
            if isinstance(r, dict) and str(r.get("platform")) == nen and r.get("chat_id") is not None:
                ds = duong.setdefault(str(r.get("chat_id")), [])
                if nen not in [n for n, _ in ds]:
                    ds.append((nen, str(r.get("profile") or "default")))
    return sorted(k for k, ds in duong.items() if all(p == ten for _, p in ds)), duong


def gui_mot_noi(nen, chat, noi_dung):
    """Một lần ``hermes send`` tới một nền tảng → {platform, ok, message_id | loi}. Không ném."""
    env = dict(os.environ, HERMES_HOME=str(HOME_GOC), HOME=str(HOME_GOC))
    lenh = [*shlex.split(HERMES, posix=os.name != "nt"), "send", "--to", f"{nen}:{chat}", "--file", "-", "--json"]
    try:
        r = subprocess.run(lenh, input=noi_dung, capture_output=True, text=True, env=env, timeout=GUI_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as e:
        return {"platform": nen, "ok": False, "loi": f"{type(e).__name__}: {e}"}
    mid = re.search(r'"message_?[iI]d"\s*:\s*"?([^",}\s]+)', r.stdout or "")
    if r.returncode == 0 and mid:
        return {"platform": nen, "ok": True, "message_id": mid.group(1)}
    return {"platform": nen, "ok": False, "loi": f"rc={r.returncode} không có mã tin: {(r.stderr or r.stdout or '').strip()[-300:]}"}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--to", help="chat_id nhóm / người nhận (số, không tiền tố)")
    ap.add_argument("--file", default="-", help="đọc nội dung từ file (mặc định stdin)")
    ap.add_argument("--profile", help="tên trợ lý khi chạy tay không có HERMES_HOME")
    ap.add_argument("--thu", action="store_true", help="chỉ kiểm quyền, không gửi")
    ap.add_argument("--danh-sach", action="store_true", help="liệt kê nhóm Zalo của trợ lý đang chạy")
    ap.add_argument("lenh", nargs=argparse.REMAINDER,
                    help="sau `--`: lệnh tạo nội dung (job cron) — stdout là tin, rỗng = không gửi, lệnh lỗi = không gửi (exit 5)")
    a = ap.parse_args()
    lenh = a.lenh[1:] if a.lenh[:1] == ["--"] else a.lenh

    ten, loi = tro_ly_dang_chay(a.profile)
    if not ten:
        loi = loi or "không xác định được trợ lý đang chạy (thiếu HERMES_HOME và --profile)"
        ghi_so(profile="?", to=a.to, ok=False, loi=loi)
        return ket_qua(2, ok=False, loi=loi)
    # sổ gửi đi: tiến trình gửi (sidecar / bộ vận chuyển) ghi profile vào dòng sổ — lệnh thu hồi lọc / hiện được theo trợ lý đã gửi.
    # Khoá cổng gửi (SO_GUI_KHOA) do cổng gửi của nơi dùng đặt; ở đây chỉ chuyển tiếp qua môi trường.
    os.environ.setdefault("SO_GUI_PROFILE", ten)
    cua_minh, duong = nhom_cua(ten)
    cam, loi_cs = doc_chinh_sach()
    if a.danh_sach:
        return ket_qua(0, ok=True, profile=ten, nhom=cua_minh, nen_tang={k: [n for n, _ in duong[k]] for k in cua_minh},
                       cam_gui_chu_dong=bool(loi_cs) or ten in (cam or {}))
    chat = str(a.to or "").strip()
    if not chat:
        return ket_qua(2, ok=False, loi="thiếu --to <chat_id>")
    if loi_cs or ten in cam:
        loi = loi_cs or (f"{ten} KHÔNG được gửi Zalo chủ động (chính sách {CHINH_SACH.name})"
                         + (f": {cam[ten]}" if cam[ten] else ""))
        ghi_so(profile=ten, to=chat, ok=False, cam_chinh_sach=True, loi=loi)
        return ket_qua(4, ok=False, profile=ten, to=chat, loi=loi)
    if chat not in cua_minh:
        chu = sorted({p for _, p in duong.get(chat, [])})
        if not chu:
            loi = f"nhóm {chat} không có trong gateway.profile_routes ({', '.join(PLATFORMS)}) — không gửi"
        elif len(chu) == 1:
            loi = f"nhóm {chat} giao cho {chu[0]}, không phải {ten} — nhờ {chu[0]} gửi (phiếu Kanban giao {chu[0]})"
        else:
            loi = (f"nhóm {chat} có route giao nhiều trợ lý ({', '.join(f'{n}→{p}' for n, p in duong[chat])}) — không gửi nơi nào;"
                   " nhóm sinh đôi phải cùng một trợ lý, sửa gateway.profile_routes")
        ghi_so(profile=ten, to=chat, ok=False, loi=loi)
        return ket_qua(3, ok=False, profile=ten, loi=loi)
    nen_tang = [n for n, _ in duong[chat]]
    nen_tang, bi_chan = bo_nen_tang_bi_chan(chat, nen_tang)
    if not nen_tang:
        loi = f"nhóm {chat} không nhận tin từ trợ lý trên {', '.join(bi_chan)} ({DENY_FILE.name}) — không gửi"
        ghi_so(profile=ten, to=chat, ok=False, chan=bi_chan, loi=loi)
        return ket_qua(3, ok=False, profile=ten, to=chat, loi=loi)

    if a.thu:
        ghi_so(profile=ten, to=chat, ok=True, thu=True)
        return ket_qua(0, ok=True, thu=True, profile=ten, to=chat, nen_tang=nen_tang)
    if lenh:
        # Job cron: Hermes 0.22.2 không giao được zalo-user cho cron của profile phụ → job `deliver: local` gọi đường này.
        try:
            rl = subprocess.run(lenh, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=LENH_TIMEOUT)
            loi = None if rl.returncode == 0 else f"lệnh tạo nội dung rc={rl.returncode}: {(rl.stderr or rl.stdout or '').strip()[-300:]}"
        except (OSError, subprocess.SubprocessError) as e:
            rl, loi = None, f"lệnh tạo nội dung lỗi: {type(e).__name__}: {str(e)[:250]}"
        if loi:
            ghi_so(profile=ten, to=chat, ok=False, loi=loi)
            return ket_qua(5, ok=False, profile=ten, to=chat, loi=loi)
        noi_dung = rl.stdout.rstrip()
        if not noi_dung.strip():
            ghi_so(profile=ten, to=chat, ok=True, im=True)
            return ket_qua(0, ok=True, im=True, profile=ten, to=chat)
    else:
        noi_dung = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")
        if not noi_dung.strip():
            return ket_qua(2, ok=False, loi="nội dung rỗng")
    noi_dung = chu_thich_anh(noi_dung)
    # Các nền tảng gửi SONG SONG (một nơi treo / hỏng không chặn nơi kia); kết quả + sổ giữ thứ tự PLATFORMS (Zalo trước).
    if len(nen_tang) > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=len(nen_tang)) as pool:
            ket = list(pool.map(lambda nen: gui_mot_noi(nen, chat, noi_dung), nen_tang))
    else:
        ket = [gui_mot_noi(nen_tang[0], chat, noi_dung)]
    for k in ket:
        ghi_so(profile=ten, to=chat, do_dai=len(noi_dung), **k)
    toi = [k for k in ket if k["ok"]]
    if toi:   # tới ít nhất một nơi: KHÔNG kèm noi_dung (bộ gửi bù đọc noi_dung sẽ gửi lại cả nơi đã tới); nơi hỏng ghi ở nen_tang
        them = {}
        if len(toi) < len(ket):   # tới MỘT PHẦN: thấy được ở mức trên + một dòng sổ cảnh báo riêng (giám sát đọc mot_phan / ok=false)
            loi_phan = "; ".join(f"{k['platform']}: {k['loi']}" for k in ket if not k["ok"])
            them = {"mot_phan": True, "loi": loi_phan}
            ghi_so(profile=ten, to=chat, ok=False, mot_phan=True, loi=loi_phan,
                   toi=[k["platform"] for k in toi], hong=[k["platform"] for k in ket if not k["ok"]])
        return ket_qua(0, ok=True, profile=ten, to=chat, message_id=toi[0]["message_id"], nen_tang=ket, **them)
    # Không nơi nào tới, chế độ lệnh: giữ nội dung trong kết quả (file kết quả cron, deliver local) để gửi bù không phải chạy lại script
    giu = {"noi_dung": noi_dung} if lenh else {}
    loi = "; ".join(f"{k['platform']}: {k['loi']}" for k in ket) if len(ket) > 1 else ket[0]["loi"]
    return ket_qua(1, ok=False, profile=ten, to=chat, loi=loi, nen_tang=ket, **giu)


def can_python_co_yaml():
    """Sự cố phiên worker Kanban gọi `python3` = /usr/local/bin/python3 KHÔNG có yaml → chết trước khi gửi.
    Thiếu yaml thì chạy lại chính script bằng GUI_ZALO_PY (mặc định python của Hermes) — stdin giữ nguyên qua execv.
    Không đổi được (đã đổi một lần / không có python thay) → exit 6, báo rõ, không gửi."""
    try:
        import yaml  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    py = os.environ.get("GUI_ZALO_PY", "/opt/hermes/.venv/bin/python3")
    if os.environ.get("GUI_ZALO_DA_DOI_PY") or not os.access(py, os.X_OK):
        loi = f"python {sys.executable} thiếu thư viện yaml và không chạy lại được bằng {py} — chưa gửi"
        ghi_so(profile="?", ok=False, loi=loi)
        sys.exit(ket_qua(6, ok=False, loi=loi))
    os.environ["GUI_ZALO_DA_DOI_PY"] = "1"
    os.execv(py, [py, str(Path(__file__).resolve()), *sys.argv[1:]])


if __name__ == "__main__":
    can_python_co_yaml()
    sys.exit(main())
