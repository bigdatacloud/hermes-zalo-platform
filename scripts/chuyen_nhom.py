#!/usr/bin/env python3
"""Nối trợ lý vào cuộc trò chuyện trên ứng dụng chat (nền tảng workchat — khoá cũ chat-noibo): SONG SONG với Zalo (mặc định nên dùng), hoặc
chuyển hẳn một nhóm Zalo sang app / quay lại.

ứng dụng chat là phần THÊM VÀO, chạy song song với Zalo: chỉ ngắt Zalo của một nhóm khi bên app đã chạy ổn.

  # 1a. Song song, nhóm SINH ĐÔI của một nhóm Zalo (nên dùng): cuộc trò chuyện app dùng CHUNG ID Zalo
  python3 chuyen_nhom.py --song-song --zalo <ID Zalo> --app <ID app> --profile <profile> [--nguoi …] [--thu]             # pha 1: route
  #    → khởi động lại gateway
  python3 chuyen_nhom.py --song-song --zalo <ID Zalo> --app <ID app> --profile <profile> --doi-chieu [--nguoi …] [--thu]  # pha 2: groups
  python3 chuyen_nhom.py --bo-song-song --app <ID app>      # cùng cửa sổ với pha 2: gỡ route bí danh cũ (nếu có)
  python3 chuyen_nhom.py --bo-song-song --zalo <ID Zalo> [--thu]
  # 1b. Song song, cuộc trò chuyện CHỈ có trên app (chat riêng, nhóm không có bản Zalo): route theo bí danh số
  python3 chuyen_nhom.py --song-song --app <ID cuộc trò chuyện app> --profile <profile> [--thu]
  python3 chuyen_nhom.py --bo-song-song --app <ID cuộc trò chuyện app> [--thu]
  # 2. Chuyển hẳn (khi bên app đã ổn): route Zalo đổi sang app, giữ ID Zalo để mọi cấu hình theo nhóm dùng nguyên
  python3 chuyen_nhom.py --zalo <ID Zalo> --app <ID cuộc trò chuyện app> [--nguoi <ID Zalo>=<ID người app> …] [--thu]
  python3 chuyen_nhom.py --zalo <ID Zalo> --ve-zalo [--thu]

Mọi chế độ ghi nguyên tử, sao lưu mode 600 (``backups/`` cạnh tệp) trước khi ghi, kiểm HẾT trước khi ghi tệp nào; ``--thu`` chỉ in thay đổi.
Mã thoát: 0 đạt (hoặc đã có, không đổi) · 2 tham số sai · 3 xung đột đối chiếu / profile · 4 route không có / không khớp / đọc lại hỏng.

Tệp đối chiếu — CÙNG tệp bộ vận chuyển đọc (WORKCHAT_IDENTITY_MAP, tên cũ CHAT_NOIBO_DOI_CHIEU; mặc định ``identity-map.json`` cạnh plugin, chưa
có thì đọc ``doi-chieu.json`` cũ; luôn GHI tên mới, khoá ``groups`` / ``users``, giữ mọi dòng + ghi chú đang có). Bộ vận chuyển workchat trình
cuộc trò chuyện đã đối chiếu cho adapter bằng CHÍNH ID Zalo → mọi cấu hình theo nhóm (luật lọc, công cụ theo nhóm, gom ảnh, chụp ảnh, xử lý bù,
cách gọi, SOUL, duyệt gửi, lịch gửi), sổ chat và lệnh gui_zalo.py dùng nguyên. Tệp tự nạp lại khi đổi (không cần khởi động lại).

1a. Song song cách A (nhóm sinh đôi), HAI PHA — tệp đối chiếu nạp NÓNG còn route chỉ nạp khi khởi động lại, nên ghi cả hai một lượt để hở
   một khoảng tin app mang ID Zalo mà chưa có route (bị bỏ, không vào sổ, con trỏ đã qua — mất hẳn):
   - Pha 1 (mặc định): thêm route ``platform: workchat`` ``chat_id: <ID Zalo>`` → profile; route ``zalo-user`` cùng ID giữ nguyên. Route nằm chờ
     (chưa cuộc trò chuyện nào mang ID đó); cuộc trò chuyện app vẫn đi route bí danh cũ nếu có. Phải có đúng route ``zalo-user`` cho ID đó
     (không có → không phải nhóm sinh đôi, mã 4) và cùng profile (khác → mã 3). ``--nguoi`` ghi luôn ``users`` (chỉ đổi ID người gửi).
   - Khởi động lại gateway.
   - Pha 2 (``--doi-chieu``): ``groups[<ID Zalo>] = <ID app>`` — từ tin kế tiếp cuộc trò chuyện app mang ID Zalo, vào route đã nạp. Chưa có route
     workchat cho ID đó → từ chối (mã 4). Cùng cửa sổ: gỡ route bí danh cũ (``--bo-song-song --app``; không tin nào còn mang bí danh).
   - Xung đột đối chiếu (ID Zalo / cuộc trò chuyện đã đối chiếu khác, mã 3) được kiểm ở CẢ HAI pha. Hermes khoá phiên theo nền tảng nên hai
     nơi là hai phiên riêng; sổ chat ghi cột ``platform`` để xử lý bù không phát tin Zalo vào app hay ngược lại.
   - ``--bo-song-song --zalo``: bỏ dòng ``groups`` (ngay) + route workchat của ID đó (khi khởi động lại). Nhóm đã CHUYỂN HẲN (không còn route
     ``zalo-user``) → từ chối, dùng ``--ve-zalo`` (bỏ lúc đó là mồ côi nhóm).
1b. Song song bí danh: chat_id của route là bí danh số của cuộc trò chuyện app (cùng công thức với bộ vận chuyển). Chat riêng còn phải thêm
   bí danh vào WORKCHAT_ALLOWED_DIRECT_CHATS trong .env (script chỉ in ra, không đụng .env vì tệp đó chứa khoá). Cuộc trò chuyện đã có trong
   ``groups`` → từ chối (route bí danh không bao giờ nhận tin), dùng 1a.
2. Chuyển hẳn: ``groups[<ID Zalo>] = <ID app>`` (+ người) rồi đổi ``platform: zalo-user`` → ``workchat`` của route có ``chat_id: <ID Zalo>``
   (``--ve-zalo``: ngược lại). Chỉ đổi đúng một dòng platform của đúng một route; không thấy / thấy nhiều route → dừng, không ghi. Nhóm ĐANG sinh đôi (đã có route của
   nền tảng đích cho ID đó) → từ chối, mã 3: chạy ``--bo-song-song --zalo`` trước (không thì sinh hai route trùng nền tảng + chat_id). Sau khi chuyển
   hẳn, trợ lý NGỪNG nhận tin nhóm Zalo đó và nhận tin ở app.

Song song (1a, 1b): profile khai ``platform_toolsets.zalo-user`` / ``display.platforms.zalo-user`` mà thiếu khoá ``workchat`` → CẢNH BÁO: trên app
trợ lý chỉ có bộ mặc định ``hermes-workchat`` (mất skill, xem ảnh, terminal, kanban…). Script KHÔNG sửa cấu hình profile (bản gốc ở nơi quản lý
profile) — chép khối ``zalo-user`` sang ``workchat`` ở đó rồi đồng bộ lên máy chủ.

Route chỉ nạp khi gateway khởi động lại — dùng lệnh restart của bên triển khai, ngoài giờ cao điểm.
Tệp đối chiếu thì có hiệu lực NGAY. Chế độ 2 (chuyển hẳn) vẫn ghi cả hai một lượt: chạy sát trước lần khởi động lại (khoảng giữa, tin
cuộc trò chuyện app mang ID Zalo mà route workchat chưa nạp → bị bỏ).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN))
from core.identity import normalize_identity  # noqa: E402
from core.settings import config_path, env  # noqa: E402 — tên mới WORKCHAT_*, tên cũ CHAT_NOIBO_* vẫn đọc được (một WARNING)
from transports.workchat.transport import PLATFORM as WORKCHAT, default_identity_map  # noqa: E402 — khoá nền tảng + tệp đối chiếu: một nơi (bộ vận chuyển)

ZALO = "zalo-user"   # nền tảng của nhóm gốc (route có sẵn) — khoá route Hermes của kênh Zalo
CONFIG = Path(env("WORKCHAT_HERMES_CONFIG", "CHAT_NOIBO_HERMES_CONFIG") or str(PLUGIN.parent.parent / "config.yaml"))
IDENTITY_MAP = default_identity_map()   # .path = tệp GHI (tên mới); tệp ĐỌC = config_path(.path, *.legacy)
SO = re.compile(r"^-?\d{1,30}$")
APP_ID = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
PROFILE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Khoá cấu hình profile theo nền tảng: có cho Zalo mà thiếu cho workchat → cảnh báo (đường khoá trong config.yaml của profile)
PLATFORM_KEYED = (("platform_toolsets",), ("display", "platforms"))


def bi_danh(conv_id: str) -> str:
    """Bí danh số của cuộc trò chuyện app — MỘT công thức, lấy từ core.identity (cùng nơi bộ vận chuyển lấy)."""
    from core.identity import numeric_alias  # noqa: E402

    return numeric_alias("9", conv_id)


def them_route(text: str, chat_id: str, profile: str) -> tuple[str, str]:
    """Thêm một mục route workchat vào đầu gateway.profile_routes (cùng thụt lề với các mục đang có)."""
    lines = text.splitlines(keepends=True)
    k = next((i for i, l in enumerate(lines) if re.match(r"^\s*profile_routes:\s*$", l)), None)
    if k is None:
        raise ValueError("không thấy gateway.profile_routes")
    nxt = next((l for l in lines[k + 1:] if l.strip()), "")
    m = re.match(r"^(\s*)-\s", nxt)
    ind = m.group(1) if m else re.match(r"^(\s*)", lines[k]).group(1)
    item = [f"{ind}- name: {profile}-{WORKCHAT}-{chat_id}\n", f"{ind}  platform: {WORKCHAT}\n", f"{ind}  chat_id: '{chat_id}'\n",
            f"{ind}  profile: {profile}\n"]
    lines[k + 1:k + 1] = item
    return "".join(lines), f"thêm route {WORKCHAT} chat_id {chat_id} → {profile}"


def bo_route(text: str, chat_id: str) -> tuple[str, str]:
    """Bỏ đúng một mục route workchat có chat_id này (mục do --song-song thêm)."""
    lines = text.splitlines(keepends=True)
    hit = [i for i, l in enumerate(lines) if re.match(rf"""^\s*(-\s+)?chat_id:\s*['"]?{re.escape(chat_id)}['"]?\s*$""", l)]
    found = []
    for i in hit:
        start = i
        while start > 0 and not re.match(r"^\s*-\s", lines[start]):
            start -= 1
        end = i + 1
        while end < len(lines) and not re.match(r"^\s*-\s", lines[end]) and lines[end].startswith(" " * 3) and lines[end].strip():
            end += 1
        if any(re.match(rf"""^\s*(-\s+)?platform:\s*['"]?{re.escape(WORKCHAT)}['"]?\s*$""", lines[x]) for x in range(start, end)):
            found.append((start, end))
    if len(found) != 1:
        raise ValueError(f"cần đúng 1 route {WORKCHAT} chat_id {chat_id}, thấy {len(found)}")
    a, b = found[0]
    del lines[a:b]
    return "".join(lines), f"bỏ route {WORKCHAT} chat_id {chat_id}"


def sao_luu(p: Path) -> Path | None:
    if not p.exists():
        return None
    d = p.parent / "backups"
    d.mkdir(exist_ok=True)
    # Tên theo giây + số thứ tự khi trùng: hai lệnh trong cùng giây không đè bản sao lưu của nhau (bản gốc trước lệnh đầu phải còn).
    goc = f"{p.name}.{time.strftime('%Y%m%d-%H%M%S')}"
    b, n = d / f"{goc}.bak", 1
    while b.exists():
        b, n = d / f"{goc}-{n}.bak", n + 1
    shutil.copy2(p, b)
    os.chmod(b, 0o600)
    return b


def doi_route(text: str, chat_id: str, tu: str, sang: str) -> tuple[str, str]:
    """Đổi platform của route có chat_id = chat_id từ `tu` sang `sang`. Trả (văn bản mới, mô tả) hoặc ném ValueError."""
    lines = text.splitlines(keepends=True)
    hit = [i for i, l in enumerate(lines) if re.match(rf"""^\s*(-\s+)?chat_id:\s*['"]?{re.escape(chat_id)}['"]?\s*$""", l)]
    tim = []
    for i in hit:
        # Cùng một mục danh sách: lùi tới dòng bắt đầu bằng "- ", tiến tới mục kế tiếp.
        start = i
        while start > 0 and not re.match(r"^\s*-\s", lines[start]):
            start -= 1
        end = i + 1
        while end < len(lines) and not re.match(r"^\s*-\s", lines[end]) and (lines[end].startswith("    ") or not lines[end].strip()):
            end += 1
        for k in range(start, end):
            if re.match(rf"""^\s*(-\s+)?platform:\s*['"]?{re.escape(tu)}['"]?\s*$""", lines[k]):
                tim.append(k)
    if len(tim) != 1:
        raise ValueError(f"cần đúng 1 route platform {tu} chat_id {chat_id}, thấy {len(tim)}")
    k = tim[0]
    cu = lines[k]
    lines[k] = re.sub(rf"""platform:\s*['"]?{re.escape(tu)}['"]?""", f"platform: {sang}", cu)
    return "".join(lines), f"{cu.strip()}  →  {lines[k].strip()}"


def _ghi_nguyen_tu(dich: Path, noi_dung: str, mau: Path) -> None:
    """Ghi ``dich`` qua tệp tạm cùng thư mục rồi os.replace (người đọc không bao giờ thấy tệp dở); quyền + chủ theo ``mau`` nếu có."""
    tmp = dich.with_name(dich.name + ".moi")
    tmp.write_text(noi_dung, encoding="utf-8")
    if mau.exists():
        st = mau.stat()
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except (OSError, AttributeError):
            pass
        os.chmod(tmp, st.st_mode & 0o777)
    os.replace(tmp, dich)


def ghi_config(moi: str) -> Path:
    b = sao_luu(CONFIG)
    _ghi_nguyen_tu(CONFIG, moi, CONFIG)
    return b


def doc_doi_chieu() -> tuple[Path, dict]:
    """(tệp đang được bộ vận chuyển ĐỌC, nội dung chuẩn hoá khoá groups / users)."""
    source = config_path(IDENTITY_MAP.path, *IDENTITY_MAP.legacy)
    return source, normalize_identity(json.loads(source.read_text(encoding="utf-8")) if source.exists() else {})


def ghi_doi_chieu(source: Path, dc: dict) -> Path | None:
    """Sao lưu tệp ĐANG đọc (có thể là tên cũ), ghi nguyên tử tệp tên mới với đủ dòng (cũ + mới)."""
    b = sao_luu(source)
    _ghi_nguyen_tu(IDENTITY_MAP.path, json.dumps(dc, ensure_ascii=False, indent=2) + "\n", source)
    return b


def doc_routes(text: str) -> list:
    import yaml

    return [r for r in ((yaml.safe_load(text) or {}).get("gateway") or {}).get("profile_routes") or [] if isinstance(r, dict)]


def _routes_of(routes: list, chat_id: str, platform: str) -> list:
    return [r for r in routes if str(r.get("chat_id")) == chat_id and str(r.get("platform")) == platform]


def canh_bao_profile(profile: str) -> list[str]:
    """Cảnh báo khoá theo nền tảng của profile có cho Zalo mà thiếu cho workchat (không sửa tệp — bản gốc ở nơi quản lý profile)."""
    p = CONFIG if profile == "default" else CONFIG.parent / "profiles" / profile / "config.yaml"
    try:
        import yaml

        cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001 — chỉ là kiểm cảnh báo (vd yaml.YAMLError): không được làm hỏng lệnh
        return [f"CẢNH BÁO: không đọc được cấu hình profile {profile} ({p}: {type(exc).__name__}) — tự kiểm platform_toolsets.{WORKCHAT}"]
    ra = []
    for duong in PLATFORM_KEYED:
        node = cfg
        for k in duong:
            node = node.get(k) if isinstance(node, dict) else None
        if isinstance(node, dict) and ZALO in node and WORKCHAT not in node:
            ten = ".".join(duong)
            ra.append(f"CẢNH BÁO: profile {profile} khai {ten}.{ZALO} nhưng chưa có {ten}.{WORKCHAT} ({p}) — trên app trợ lý"
                      f"{' chỉ có bộ mặc định hermes-' + WORKCHAT + ' (mất skill, xem ảnh, terminal, kanban…)' if duong == ('platform_toolsets',) else ' dùng mặc định hiển thị'}."
                      f" Chép khối {ZALO} sang {WORKCHAT} ở bản gốc cấu hình profile rồi đồng bộ lên máy chủ (script không sửa tệp này).")
    return ra


def ap_nguoi(dc: dict, cap_list: list, doi_dc: list) -> int | None:
    """``--nguoi <ID Zalo>=<ID người app>`` (lặp được) → dc["users"]; sai dạng → 2 (không ghi gì)."""
    for cap in cap_list:
        z, _, u = cap.partition("=")
        if not SO.match(z) or not u:
            print(f"KHÔNG ĐẠT: --nguoi {cap} phải là <ID Zalo>=<ID người app>")
            return 2
        if dc["users"].get(z) != u:
            dc["users"][z] = u
            doi_dc.append(f"users {z} = {u}")
    return None


def song_song_twin(a) -> int:
    """Chế độ 1a (cách A): nhóm app sinh đôi dùng CHUNG ID Zalo. HAI PHA để không có khe hở mất tin: tệp đối chiếu nạp NÓNG (có hiệu lực
    ngay), route chỉ nạp khi gateway khởi động lại.
    - Pha 1 (mặc định): chỉ thêm route ``workchat`` chat_id <ID Zalo>. Route nằm chờ — chưa cuộc trò chuyện nào mang ID đó; cuộc trò chuyện
      app vẫn đi route bí danh cũ (nếu có). ``--nguoi`` ghi luôn ``users`` (chỉ đổi ID người gửi, không làm rơi tin).
    - Khởi động lại gateway → route workchat của ID Zalo đã nạp.
    - Pha 2 (``--doi-chieu``): ghi ``groups[<ID Zalo>] = <app>`` → từ tin kế tiếp cuộc trò chuyện app mang ID Zalo, tới đúng route đã nạp.
      Rồi gỡ route bí danh cũ (``--bo-song-song --app``, cùng cửa sổ; có hiệu lực ở lần khởi động lại sau — không tin nào còn mang bí danh).
    Mọi xung đột được kiểm ở CẢ HAI pha (pha 1 từ chối sớm)."""
    if not SO.match(a.zalo or ""):
        print(f"KHÔNG ĐẠT: --zalo phải là mã số ({a.zalo})")
        return 2
    z = a.zalo
    if a.song_song:
        if not (a.app and APP_ID.match(a.app)):
            print("KHÔNG ĐẠT: thiếu / sai --app (ID cuộc trò chuyện app)")
            return 2
        if not (a.profile and PROFILE.match(a.profile)):
            print("KHÔNG ĐẠT: thiếu / sai --profile")
            return 2
    elif a.nguoi or a.doi_chieu:
        print("KHÔNG ĐẠT: --bo-song-song không nhận --nguoi / --doi-chieu (bỏ đối chiếu người: sửa tay tệp đối chiếu)")
        return 2
    try:
        text = CONFIG.read_text(encoding="utf-8")
        routes = doc_routes(text)
        source, dc = doc_doi_chieu()
    except Exception as exc:  # noqa: BLE001
        print(f"KHÔNG ĐẠT: đọc cấu hình hỏng ({type(exc).__name__}: {exc}) — không ghi")
        return 4
    goc = _routes_of(routes, z, ZALO)
    app_routes = _routes_of(routes, z, WORKCHAT)
    moi, mo_ta, doi_dc = text, None, []
    if a.song_song:
        if len(goc) != 1:
            print(f"KHÔNG ĐẠT: cần đúng 1 route {ZALO} chat_id {z}, thấy {len(goc)} — cách A chỉ cho nhóm SINH ĐÔI của một nhóm Zalo có route"
                  f" (cuộc trò chuyện chỉ có trên app: --song-song --app)")
            return 4
        chu = str(goc[0].get("profile") or "default")
        if chu != a.profile:
            print(f"KHÔNG ĐẠT: nhóm Zalo {z} giao cho {chu}, không phải {a.profile} — nhóm sinh đôi phải cùng profile")
            return 3
        if any(str(r.get("profile") or "default") != a.profile for r in app_routes):
            print(f"KHÔNG ĐẠT: đã có route {WORKCHAT} chat_id {z} giao profile khác — sửa tay")
            return 3
        if dc["groups"].get(z) not in (None, a.app):
            print(f"KHÔNG ĐẠT: {z} đã đối chiếu với {dc['groups'][z]} — sửa tay {source.name} nếu thật sự đổi")
            return 3
        if a.app in {v for k, v in dc["groups"].items() if k != z}:
            print(f"KHÔNG ĐẠT: cuộc trò chuyện {a.app} đã đối chiếu với nhóm Zalo khác")
            return 3
        rc = ap_nguoi(dc, a.nguoi, doi_dc)
        if rc is not None:
            return rc
        if a.doi_chieu:
            if not app_routes:
                print(f"KHÔNG ĐẠT: chưa có route {WORKCHAT} chat_id {z} — chạy pha 1 (bỏ --doi-chieu), khởi động lại gateway, rồi mới pha 2")
                return 4
            if dc["groups"].get(z) != a.app:
                dc["groups"][z] = a.app
                doi_dc.append(f"groups {z} = {a.app}")
        elif not app_routes:
            try:
                moi, mo_ta = them_route(text, z, a.profile)
            except ValueError as exc:
                print(f"KHÔNG ĐẠT: {exc}")
                return 4
    else:
        if not goc:
            print(f"KHÔNG ĐẠT: không có route {ZALO} chat_id {z} — nhóm đã CHUYỂN HẲN sang app (hoặc không phải nhóm sinh đôi): bỏ lúc này là"
                  f" mồ côi nhóm. Quay lại Zalo: --zalo {z} --ve-zalo")
            return 4
        # Gỡ ngược thứ tự thêm: dòng groups trước (có hiệu lực ngay — cuộc trò chuyện app thôi mang ID Zalo), route sau (lần khởi động lại sau).
        if z in dc["groups"]:
            doi_dc.append(f"bỏ groups {z} = {dc['groups'].pop(z)}")
        if app_routes:
            try:
                moi, mo_ta = bo_route(text, z)
            except ValueError as exc:
                print(f"KHÔNG ĐẠT: {exc}")
                return 4
        if not doi_dc and mo_ta is None:
            print(f"KHÔNG ĐẠT: không có route {WORKCHAT} chat_id {z} cũng không có dòng groups — không có gì để bỏ")
            return 4
    if mo_ta is not None:
        try:
            sau = doc_routes(moi)
            con = _routes_of(sau, z, WORKCHAT)
            if (len(sau) != len(routes) + (1 if a.song_song else -1) or len(con) != (1 if a.song_song else 0)
                    or len(_routes_of(sau, z, ZALO)) != len(goc)):
                raise ValueError("đọc lại không khớp")
        except Exception as exc:  # noqa: BLE001
            print(f"KHÔNG ĐẠT: config.yaml sau khi đổi không hợp lệ ({exc}) — không ghi")
            return 4
    pha2 = f"--song-song --zalo {z} --app {a.app} --profile {a.profile} --doi-chieu"
    if mo_ta is None and not doi_dc:
        if a.doi_chieu:
            print(f"ĐẠT — đã có groups {z} = {a.app}, không đổi gì")
        else:
            print(f"ĐẠT — đã có route {WORKCHAT} {z} → {a.profile}, không đổi gì. Gateway đã khởi động lại sau khi thêm route thì chạy pha 2: {pha2}")
        return 0
    if mo_ta:
        print("config.yaml:", mo_ta, f"(route {ZALO} {z} giữ nguyên)")
    for x in doi_dc:
        print(f"{IDENTITY_MAP.path.name}:", x)
    if a.song_song:
        for dong in canh_bao_profile(a.profile):
            print(dong)
    if a.thu:
        print("CHẠY THỬ — không ghi gì")
        return 0
    if doi_dc:
        print("sao lưu:", ghi_doi_chieu(source, dc))
    if mo_ta:
        print("sao lưu:", ghi_config(moi))
    if a.song_song and not a.doi_chieu:
        print(f"ĐẠT (pha 1) — khởi động lại gateway để nạp route; SAU ĐÓ chạy pha 2: {pha2}")
    elif a.song_song:
        print("ĐẠT (pha 2) — tệp đối chiếu có hiệu lực ngay: cuộc trò chuyện app nay mang ID Zalo, vào route đã nạp")
        if _routes_of(routes, bi_danh(a.app), WORKCHAT):
            print(f"NHẮC: gỡ route bí danh cũ {WORKCHAT} chat_id {bi_danh(a.app)} NGAY trong cửa sổ này: --bo-song-song --app {a.app}"
                  f" (không tin nào còn mang bí danh; route mất ở lần khởi động lại sau)")
    else:
        print("ĐẠT — dòng groups bỏ ngay (cuộc trò chuyện app thôi nhận); khởi động lại gateway để bỏ route")
    return 0


def song_song(a) -> int:
    if not (a.app and APP_ID.match(a.app)):
        print("KHÔNG ĐẠT: thiếu / sai --app (ID cuộc trò chuyện app)")
        return 2
    chat_id = bi_danh(a.app)
    try:
        routes = doc_routes(CONFIG.read_text(encoding="utf-8"))
        co = _routes_of(routes, chat_id, WORKCHAT)
        if a.song_song:
            if not (a.profile and PROFILE.match(a.profile)):
                print("KHÔNG ĐẠT: thiếu / sai --profile")
                return 2
            source, dc = doc_doi_chieu()
            z = next((k for k, v in dc["groups"].items() if v == a.app and not str(k).startswith("_")), None)
            if z is not None:
                print(f"KHÔNG ĐẠT: cuộc trò chuyện {a.app} đã đối chiếu với {z} ({source.name}) — route bí danh không bao giờ nhận tin;"
                      f" nhóm sinh đôi: --song-song --zalo {z} --app {a.app} --profile {a.profile}")
                return 3
            if co:
                print(f"ĐẠT — đã có route {WORKCHAT} {chat_id} → {co[0].get('profile')}, không thêm")
                return 0
            moi, mo_ta = them_route(CONFIG.read_text(encoding="utf-8"), chat_id, a.profile)
        else:
            moi, mo_ta = bo_route(CONFIG.read_text(encoding="utf-8"), chat_id)
        sau = doc_routes(moi)
        con = _routes_of(sau, chat_id, WORKCHAT)
        if len(sau) != len(routes) + (1 if a.song_song else -1) or bool(con) != bool(a.song_song):
            raise ValueError("đọc lại không khớp")
    except Exception as exc:  # noqa: BLE001
        print(f"KHÔNG ĐẠT: {exc} — không ghi")
        return 4
    print("config.yaml:", mo_ta, f"(cuộc trò chuyện app {a.app})")
    if a.song_song:
        print(f"Chat riêng: thêm {chat_id} vào WORKCHAT_ALLOWED_DIRECT_CHATS trong .env (nhóm thì không cần)")
        for dong in canh_bao_profile(a.profile):
            print(dong)
    if a.thu:
        print("CHẠY THỬ — không ghi gì")
        return 0
    print("sao lưu:", ghi_config(moi))
    print("ĐẠT — khởi động lại gateway để nạp route mới; route Zalo không đổi")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--song-song", action="store_true", help="thêm route cho cuộc trò chuyện app, giữ nguyên Zalo (kèm --zalo: nhóm sinh đôi, cách A)")
    ap.add_argument("--bo-song-song", action="store_true", help="bỏ route song song đã thêm (kèm --zalo: nhóm sinh đôi, cách A)")
    ap.add_argument("--profile", help="profile nhận cuộc trò chuyện app (--song-song)")
    ap.add_argument("--zalo", help="ID Zalo của nhóm / chat riêng (chat_id trong route) — nhóm sinh đôi / chuyển hẳn / quay lại")
    ap.add_argument("--app", help="ID cuộc trò chuyện trên ứng dụng chat (c_…)")
    ap.add_argument("--nguoi", action="append", default=[], help="<ID Zalo>=<ID người app> (lặp được; chuyển hẳn, nhóm sinh đôi)")
    ap.add_argument("--doi-chieu", action="store_true",
                    help="nhóm sinh đôi, PHA 2 (sau khi đã khởi động lại gateway với route của pha 1): ghi groups[<ID Zalo>] = <app>")
    ap.add_argument("--ve-zalo", action="store_true", help="quay lại Zalo")
    ap.add_argument("--thu", action="store_true", help="chỉ in thay đổi, không ghi")
    a = ap.parse_args()
    if a.song_song and a.bo_song_song:
        print("KHÔNG ĐẠT: --song-song và --bo-song-song không đi cùng nhau")
        return 2
    if (a.song_song or a.bo_song_song) and a.zalo is not None:
        return song_song_twin(a)
    if a.doi_chieu:
        print("KHÔNG ĐẠT: --doi-chieu chỉ dùng với --song-song --zalo (pha 2 của nhóm sinh đôi)")
        return 2
    if a.song_song or a.bo_song_song:
        return song_song(a)
    if not a.zalo or not SO.match(a.zalo):
        print(f"KHÔNG ĐẠT: --zalo phải là mã số ({a.zalo})")
        return 2
    if not a.ve_zalo and not (a.app and APP_ID.match(a.app)):
        print("KHÔNG ĐẠT: thiếu / sai --app (ID cuộc trò chuyện app)")
        return 2
    # 1. Đối chiếu (giữ khi quay lại Zalo: sổ chat và cấu hình đã theo ID Zalo, đối chiếu chỉ có tác dụng khi route là workchat).
    source, dc = doc_doi_chieu()
    doi_dc = []
    if not a.ve_zalo:
        if dc["groups"].get(a.zalo) not in (None, a.app):
            print(f"KHÔNG ĐẠT: {a.zalo} đã đối chiếu với {dc['groups'][a.zalo]} — sửa tay {source.name} nếu thật sự đổi")
            return 3
        if a.app in {v for k, v in dc["groups"].items() if k != a.zalo}:
            print(f"KHÔNG ĐẠT: cuộc trò chuyện {a.app} đã đối chiếu với nhóm Zalo khác")
            return 3
        if dc["groups"].get(a.zalo) != a.app:
            dc["groups"][a.zalo] = a.app
            doi_dc.append(f"groups {a.zalo} = {a.app}")
        rc = ap_nguoi(dc, a.nguoi, doi_dc)
        if rc is not None:
            return rc
    # 2. Route.
    tu, sang = (WORKCHAT, ZALO) if a.ve_zalo else (ZALO, WORKCHAT)
    try:
        text = CONFIG.read_text(encoding="utf-8")
        truoc = doc_routes(text)
    except Exception as exc:  # noqa: BLE001
        print(f"KHÔNG ĐẠT: đọc config.yaml hỏng ({type(exc).__name__}: {exc}) — không ghi")
        return 4
    if _routes_of(truoc, a.zalo, sang):
        # Nhóm ĐANG sinh đôi (route ở cả hai nền tảng): đổi platform sẽ sinh HAI route trùng (nền tảng, chat_id) — sau đó không lệnh nào gỡ được.
        print(f"KHÔNG ĐẠT: chat_id {a.zalo} đã có route {sang} (nhóm đang chạy SONG SONG) — chạy trước: --bo-song-song --zalo {a.zalo}"
              f" (rồi khởi động lại gateway), sau đó mới {'--ve-zalo' if a.ve_zalo else 'chuyển hẳn'}")
        return 3
    try:
        moi, mo_ta = doi_route(text, a.zalo, tu, sang)
    except (OSError, ValueError) as exc:
        print(f"KHÔNG ĐẠT: {exc}")
        return 4
    try:
        sau = doc_routes(moi)
        if len(_routes_of(sau, a.zalo, sang)) != 1 or _routes_of(sau, a.zalo, tu):
            raise ValueError(f"đọc lại phải có đúng 1 route {sang} và 0 route {tu} cho {a.zalo}")
    except Exception as exc:  # noqa: BLE001
        print(f"KHÔNG ĐẠT: config.yaml sau khi đổi không hợp lệ ({exc}) — không ghi")
        return 4
    print("config.yaml:", mo_ta)
    for x in doi_dc:
        print(f"{IDENTITY_MAP.path.name}:", x)
    if a.thu:
        print("CHẠY THỬ — không ghi gì")
        return 0
    if doi_dc:
        print("sao lưu:", ghi_doi_chieu(source, dc))
    print("sao lưu:", ghi_config(moi))
    print("ĐẠT — khởi động lại gateway để nạp route mới")
    return 0


if __name__ == "__main__":
    sys.exit(main())
