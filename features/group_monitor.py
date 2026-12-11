"""Giám sát nhóm — cấu hình + tập hiệu lực + sổ giám sát (module generic: không I/O ngoài đọc / ghi các tệp của chính nó).

Lõi này chỉ biết các khái niệm chung: nhóm, số thành viên, nhóm đã rời, route (nhóm → profile), danh sách loại trừ, danh sách chỉ gom.
Mọi đặc thù của nơi dùng (mã nhóm, tên profile, thư mục lưu, ngưỡng, chu kỳ quét) nằm ở tệp cấu hình ``group-monitor.json`` cạnh plugin
(đổi bằng biến môi trường ``ZALO_GIAM_SAT_FILE``; mẫu: ``group-monitor.json.mau``). Chỉ dùng thư viện
chuẩn (``core.settings`` nếu nạp được; ``core.messages`` — hai hàm phân loại tin dùng chung, lõi cũng cần nên KHÔNG nằm ở đây); chạy trên Python 3.10+. Không import ``adapter`` / module anh em nào → nạp được cả kiểu gói
(``from .features.group_monitor import …``) lẫn kiểu tệp (``import features.group_monitor``).

Tên: module cũ ``giam_sat.py`` → ``features/group_monitor.py``; ``GiamSat`` → ``GroupMonitor``,
``NguonCauHinh`` → ``GroupMonitorSource``, ``SoGiamSat`` → ``MonitorLedger``, ``CauHinhGiamSat`` → ``MonitorConfig``, ``doc_cau_hinh`` →
``parse_config``, ``tap_hieu_luc`` → ``effective_sets``, ``loai_tin`` → ``message_kind``, ``chu_bo_duong_dan`` → ``strip_media_paths``,
``chan_gui_tu_tep`` → ``is_monitor_only_from_files``. Đường cũ ``giam_sat.py`` còn là shim (script ngoài nạp thẳng theo đường tệp); các tên cũ là bí danh
cuối tệp .

Tệp cấu hình: ``group-monitor.json`` (tên mới) ← ``giam-sat.json`` (tên cũ; còn tệp cũ mà chưa có tệp mới thì đọc tệp cũ + MỘT WARNING
``deprecated file``). Cấu hình trỏ thẳng tên cũ (``ZALO_GIAM_SAT_FILE=…/giam-sat.json``) đọc nguyên văn. Mỗi khoá có hai cách viết, tên mới
↔ tên cũ (tệp do script khác sinh ra vẫn viết tên cũ); CẢ HAI cách viết của cùng một khoá trong một tệp = tệp hỏng::

    version                  ← phien_ban                1                      bắt buộc (số nguyên 1)
    default                  ← mac_dinh                 "on" | "off"           bắt buộc: on = giám sát mọi nhóm đã quét thấy; off = chỉ nhóm
                                                        (cũ: "bat" | "tat")    trong collect_only (cả hai cách viết giá trị đều nhận)
    directory                ← thu_muc                  "/đường/tuyệt/đối"     bắt buộc: nơi đặt nhom-quet.json, hieu-luc.json và sổ giám sát
    min_members              ← so_thanh_vien_toi_thieu  3                      nhóm ít người hơn thì KHÔNG giám sát (2 người gần như chat riêng)
    excluded                 ← loai_tru                 {"<mã nhóm>": "lý do"} nhóm không bao giờ giám sát
    excluded_profiles        ← loai_tru_profile         ["<profile>", …]       nhóm đang route sang profile này thì không giám sát
    collect_only             ← chi_gom                  ["<mã nhóm>", …]       chỉ có tác dụng khi default = "off"
    scan_interval_hours      ← chu_ky_quet_gio          6                      chu kỳ quét danh sách nhóm (giờ)
    scan_batch               ← lo_quet                  20                     số nhóm mỗi lô quét
    retention_days           ← giu_ngay                 180                    giữ nội dung giám sát bao nhiêu ngày
    _…                                                  tuỳ ý                  khoá bắt đầu bằng "_" (ghi chú) được bỏ qua; khoá lạ khác → tệp hỏng

Luật nạp (khuôn ``chat-log.json`` của adapter, trừ chỗ xoá tệp): thiếu tệp = KHÔNG giám sát nhóm nào (không phải "giám sát hết"); tệp
hỏng ngay lần đầu = không giám sát; tệp HỎNG sau khi đã nạp tốt = giữ cấu hình đã nạp; tệp bị XOÁ sau khi đã nạp tốt = thôi giám sát
(xoá tệp là công tắc tắt của người vận hành); WARNING nhắc tối đa 10 phút một lần; đổi tệp hợp lệ → tự nạp lại (so mtime + cỡ + inode +
ctime). Dòng log luôn mở đầu ``Zalo-user: giám sát:``.

Tệp trong ``directory`` — KHÔNG đổi tên / khoá (bộ đọc ngoài plugin: sidecar, skill ``danh-sach-nhom-zalo``, ``don-nhom-zalo``, các bộ kiểm trên
máy chủ đọc đúng tên + khoá này); ghi nguyên tử: tên tạm + ``os.replace``, quyền 600:
    nhom-quet.json    {"phien_ban": 1, "nhom": {"<mã nhóm>": {…dòng nhóm…}}}   (mốc luc / lan_dau / lan_cuoi tính bằng MILI GIÂY)
    hieu-luc.json     {"phien_ban": 1, "luc": <ms>, "giam_sat": ["<mã>", …], "chi_giam_sat": ["<mã>", …]}
    giam_sat_nhom.db  sổ giám sát SQLite (``MonitorLedger``; WAL, busy_timeout 5000, quyền 600): tin, su_kien, thanh_vien, lan_quet

Điều phối (``GroupMonitor``): MỌI lệnh ghi sổ / ghi tệp chạy trên MỘT luồng (pool một worker). Đường nhận tin của adapter chỉ đẩy việc
vào pool (``receive_message`` / ``receive_event`` không I/O, không bao giờ ném); tư cách "nhóm thuộc tập giám sát" kiểm lại TRONG worker lúc
ghi (sửa ``excluded`` trong lúc tin đang trên hàng đợi → tin đó bị bỏ). ``scan`` chờ lệnh đọc của sidecar trên vòng sự kiện, gửi phần ghi vào
pool; ``tick`` chạy trong pool. Sổ KHÔNG trích việc, KHÔNG lưu đường tải tệp có chữ ký (``text_for_ledger``: bỏ dòng JSON của tin không phải
chữ, mọi http(s) còn lại thành "[liên kết: <tên máy>]"), KHÔNG ghi DM; tin của chính tài khoản ghi với ``la_minh = 1``. Chỉ hai thứ xoá dữ
liệu: nhóm ra khỏi phạm vi vì ``excluded`` hoặc vì route sang profile trong ``excluded_profiles`` (xoá tin, sự kiện, thành viên, lượt quét
của nhóm — kiểm lại MỖI nhịp tick, không nhớ "đã xoá") và hết ``retention_days`` (xoá chữ, giữ siêu dữ liệu); sau mỗi lần xoá cắt WAL (bận vì
có kết nối đọc → thử lại ở nhịp sau). Thiếu cấu hình KHÔNG xoá gì — chỉ thôi ghi. Tập chặn gửi (``monitor_only``, ghi ra ``chi_giam_sat``) gồm
cả nhóm đã rời: một lượt ``list_groups`` trả thiếu không bao giờ mở chặn.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import copy
import itertools
import json
import logging
import math
import os
import re
import sqlite3
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Set, Tuple
from urllib.parse import urlsplit

try:  # Package import in Hermes; flat import in standalone regression tests.
    from ..core.settings import config_path
except ImportError:  # pragma: no cover - exercised by standalone tests
    try:
        from core.settings import config_path
    except ImportError:  # nạp RỜI một mình (không có lõi): tệp đầu tiên tồn tại trong (mới, *cũ), không cảnh báo
        def config_path(new: Path, *legacy: Path) -> Path:
            for candidate in (new, *legacy):
                if Path(candidate).exists():
                    return Path(candidate)
            return Path(new)

try:  # hai hàm phân loại / làm sạch tin của lõi (module thuần, không import gì của plugin): gói → phẳng → nạp tệp lõi theo đường (nạp rời)
    from ..core.messages import LEDGER_MESSAGE_KINDS, message_kind, strip_media_paths
except ImportError:  # pragma: no cover - exercised by standalone tests
    try:
        from core.messages import LEDGER_MESSAGE_KINDS, message_kind, strip_media_paths
    except ImportError:
        import importlib.util as _importlib_util
        _messages_spec = _importlib_util.spec_from_file_location("_group_monitor_core_messages",
                                                                 Path(__file__).resolve().parent.parent / "core" / "messages.py")
        _messages = _importlib_util.module_from_spec(_messages_spec)
        _messages_spec.loader.exec_module(_messages)
        LEDGER_MESSAGE_KINDS, message_kind, strip_media_paths = _messages.LEDGER_MESSAGE_KINDS, _messages.message_kind, _messages.strip_media_paths

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
CONFIG_ENV = "ZALO_GIAM_SAT_FILE"
CONFIG_FILE_NAME = "group-monitor.json"
LEGACY_CONFIG_FILE_NAME = "giam-sat.json"
SCANNED_FILE_NAME = "nhom-quet.json"
EFFECTIVE_FILE_NAME = "hieu-luc.json"
PLUGIN_DIR = Path(__file__).resolve().parent.parent
WARN_EVERY_S = 600.0
CONFIG_MAX_BYTES = 1024 * 1024
SCAN_FILE_MAX_BYTES = 16 * 1024 * 1024

# Khoá cấu hình: tên mới → tên cũ (cả hai nhận). Giá trị mặc định tính theo tên MỚI.
_KEY_ALIASES = {
    "version": "phien_ban", "default": "mac_dinh", "directory": "thu_muc", "min_members": "so_thanh_vien_toi_thieu", "excluded": "loai_tru",
    "excluded_profiles": "loai_tru_profile", "collect_only": "chi_gom", "scan_interval_hours": "chu_ky_quet_gio", "scan_batch": "lo_quet",
    "retention_days": "giu_ngay",
}
_DEFAULTS = {"min_members": 3, "scan_interval_hours": 6.0, "scan_batch": 20, "retention_days": 180}
_VALID_KEYS = frozenset({*_KEY_ALIASES, *_KEY_ALIASES.values()})   # bí danh cuối tệp: _KHOA_HOP_LE
_MODE_VALUES = {"on": "on", "bat": "on", "off": "off", "tat": "off"}   # giá trị của khoá default / mac_dinh (tên cũ "bat" / "tat")
_GROUP_ID_RE = re.compile(r"[0-9]{1,30}")   # mã nhóm Zalo chỉ gồm chữ số: gõ nhầm "group:123" → tệp hỏng, không âm thầm bỏ sót
_COUNTER = itertools.count()


@dataclass(frozen=True)
class MonitorConfig:
    default_mode: str
    directory: str
    min_members: int
    excluded: Dict[str, str]
    excluded_profiles: FrozenSet[str]
    collect_only: FrozenSet[str]
    scan_interval_hours: float
    scan_batch: int
    retention_days: int

    # Tên cũ của thuộc tính (bộ đọc ngoài plugin — ``test_sinh_giam_sat.py`` / ``sinh_giam_sat.py`` của bên triển khai đọc cấu hình trả về từ
    # ``parse_config``); chỉ đọc. ``mac_dinh`` trả lại cách viết cũ "bat" / "tat".
    @property
    def mac_dinh(self) -> str:
        return "bat" if self.default_mode == "on" else "tat"

    thu_muc = property(lambda self: self.directory)
    so_thanh_vien_toi_thieu = property(lambda self: self.min_members)
    loai_tru = property(lambda self: self.excluded)
    loai_tru_profile = property(lambda self: self.excluded_profiles)
    chi_gom = property(lambda self: self.collect_only)
    chu_ky_quet_gio = property(lambda self: self.scan_interval_hours)
    lo_quet = property(lambda self: self.scan_batch)
    giu_ngay = property(lambda self: self.retention_days)


# --------------------------------------------------------------------------- đọc / kiểm cấu hình


def _json_no_duplicate_keys(pairs: list) -> dict:
    d: dict = {}
    for k, v in pairs:
        if k in d:
            raise ValueError(f"khoá trùng {k!r}")
        d[k] = v
    return d


def _group_id(v: Any, where: str) -> str:
    if not isinstance(v, str) or not _GROUP_ID_RE.fullmatch(v):
        raise ValueError(f"{where}: mã nhóm {v!r} không hợp lệ (chuỗi chỉ gồm chữ số)")
    return v


def _positive_int(values: Mapping[str, Any], spelled: Mapping[str, str], key: str) -> int:
    v = values.get(key, _DEFAULTS[key])
    if type(v) is not int or v < 1:
        raise ValueError(f"{spelled.get(key, key)} phải là số nguyên >= 1")
    return v


def _normalize_keys(raw: Mapping[str, Any]) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """``(giá trị theo tên khoá MỚI, tên khoá người viết thực dùng)``. Cả hai cách viết (mới + cũ) của một khoá → ValueError."""
    values: Dict[str, Any] = {}
    spelled: Dict[str, str] = {}
    for new, old in _KEY_ALIASES.items():
        if new in raw and old in raw:
            raise ValueError(f"khoá {new} và {old} cùng có (hai cách viết của một khoá) — chỉ dùng một")
        used = new if new in raw else old if old in raw else None
        if used is not None:
            values[new], spelled[new] = raw[used], used
    return values, spelled


def parse_config(raw: dict) -> MonitorConfig:
    """Kiểm lược đồ ``version`` / ``phien_ban`` 1 rồi dựng cấu hình. Sai chỗ nào cũng ném ValueError (tệp coi là hỏng — không đoán ý người sửa)."""
    if not isinstance(raw, dict):
        raise ValueError("cấu hình phải là object JSON")
    for k in raw:   # gõ sai khoá ("nhom", "Chi_Gom") KHÔNG được thành "không luật nào" → giám sát lệch ý người sửa
        if k not in _VALID_KEYS and not (isinstance(k, str) and k.startswith("_")):
            raise ValueError(f"khoá cấp trên cùng lạ {k!r} (chỉ {', '.join(sorted(_VALID_KEYS))} và khoá bắt đầu bằng '_')")
    values, spelled = _normalize_keys(raw)
    if type(values.get("version")) is not int or values["version"] != SCHEMA_VERSION:
        raise ValueError(f"{spelled.get('version', 'version')} phải là số 1")
    for k in ("default", "directory"):
        if k not in values:
            raise ValueError(f"thiếu khoá bắt buộc {k} (cũ: {_KEY_ALIASES[k]})")

    default_mode = values["default"]
    if not isinstance(default_mode, str) or default_mode not in _MODE_VALUES:
        raise ValueError(f'{spelled["default"]} phải là "on" hoặc "off" (cũ: "bat" / "tat")')
    default_mode = _MODE_VALUES[default_mode]
    directory = values["directory"]
    if not isinstance(directory, str) or not directory.strip() or not (os.path.isabs(directory) or directory.startswith("/")):
        raise ValueError(f"{spelled['directory']} phải là đường dẫn tuyệt đối")

    interval = values.get("scan_interval_hours", _DEFAULTS["scan_interval_hours"])
    if type(interval) not in (int, float) or not math.isfinite(interval) or interval <= 0:
        raise ValueError(f"{spelled.get('scan_interval_hours', 'scan_interval_hours')} phải là số > 0")

    excluded_raw = values.get("excluded", {})
    if not isinstance(excluded_raw, dict):
        raise ValueError(f"{spelled.get('excluded', 'excluded')} phải là object {{mã nhóm: lý do}}")
    excluded: Dict[str, str] = {}
    for gid, reason in excluded_raw.items():
        _group_id(gid, spelled.get("excluded", "excluded"))
        if not isinstance(reason, str):
            raise ValueError(f"{spelled.get('excluded', 'excluded')}.{gid}: lý do phải là chuỗi")
        excluded[gid] = reason

    profiles_raw = values.get("excluded_profiles", [])
    if not isinstance(profiles_raw, list) or any(not isinstance(p, str) or not p.strip() for p in profiles_raw):
        raise ValueError(f"{spelled.get('excluded_profiles', 'excluded_profiles')} phải là mảng tên profile (chuỗi không rỗng)")
    collect_only_raw = values.get("collect_only", [])
    if not isinstance(collect_only_raw, list):
        raise ValueError(f"{spelled.get('collect_only', 'collect_only')} phải là mảng mã nhóm")

    return MonitorConfig(
        default_mode=default_mode,
        directory=directory,
        min_members=_positive_int(values, spelled, "min_members"),
        excluded=excluded,
        excluded_profiles=frozenset(profiles_raw),
        collect_only=frozenset(_group_id(m, spelled.get("collect_only", "collect_only")) for m in collect_only_raw),
        scan_interval_hours=float(interval),
        scan_batch=_positive_int(values, spelled, "scan_batch"),
        retention_days=_positive_int(values, spelled, "retention_days"),
    )


# --------------------------------------------------------------------------- nạp cấu hình từ tệp


class _Warner:
    """Mỗi khoá cảnh báo tối đa một lần / WARN_EVERY_S (cùng khuôn adapter._ChatLogRoutes._canh_bao)."""

    def __init__(self) -> None:
        self.clock: Callable[[], float] = time.monotonic
        self._previous: Dict[str, float] = {}

    def warn(self, key: str, message: str) -> None:
        now = self.clock()
        previous = self._previous.get(key)
        if previous is None or now - previous >= WARN_EVERY_S:
            self._previous[key] = now
            logger.warning("Zalo-user: giám sát: %s", message)

    def forget(self) -> None:
        self._previous.clear()


class GroupMonitorSource:
    """Nạp ``group-monitor.json`` (``ZALO_GIAM_SAT_FILE`` hoặc ``<plugin>/group-monitor.json``; tên cũ ``giam-sat.json`` đọc được) và nạp lại khi tệp đổi.

    ``refresh()`` trả cấu hình đang hiệu lực hoặc None (= không giám sát nhóm nào): thiếu tệp, hoặc tệp hỏng ngay từ đầu → None;
    tệp bị XOÁ sau khi đã nạp tốt → None ngay (xoá tệp là công tắc tắt của người vận hành; WARNING nhắc 10 phút một lần cho tới khi tệp
    trở lại, rồi nạp lại như thường); tệp HỎNG (sửa dở) sau khi đã nạp tốt → vẫn trả cấu hình đã nạp. Muốn tắt giám sát mà vẫn để tệp:
    ghi default "off" và collect_only []. Gọi từ nhiều luồng được (có khoá); mỗi lần gọi một lệnh stat, đổi tệp thì đọc lại.
    """

    def __init__(self) -> None:
        self.warner = _Warner()
        self.path: Optional[str] = None
        self.sig: Optional[tuple] = None             # (mtime_ns, cỡ, inode, ctime_ns) của lần đọc xong gần nhất — gán SAU CÙNG
        self.good: Optional[MonitorConfig] = None   # cấu hình đã nạp tốt gần nhất
        self.problem: Optional[Tuple[str, str]] = None   # (khoá cảnh báo, nội dung) của lần đọc gần nhất, nhắc lại mỗi 10 phút
        self.read_path: Optional[Path] = None        # tệp đã đọc ở lần nạp thành công / lần đọc gần nhất (có thể là tên cũ)
        self._reported_no_file = False
        self._lock = threading.Lock()

    @staticmethod
    def configured_location() -> Tuple[Path, Optional[Path]]:
        """``(tệp cấu hình theo tên mới, tệp cùng chỗ theo tên cũ | None)``. Đọc biến môi trường mỗi lần (không đóng băng lúc nạp module).
        Biến trỏ thẳng một tên khác ``group-monitor.json`` (kể cả tên cũ) → đọc nguyên văn, không có tên cũ để lùi."""
        explicit = os.getenv(CONFIG_ENV)
        if explicit:
            primary = Path(explicit).expanduser()
            return primary, (primary.with_name(LEGACY_CONFIG_FILE_NAME) if primary.name == CONFIG_FILE_NAME else None)
        return PLUGIN_DIR / CONFIG_FILE_NAME, PLUGIN_DIR / LEGACY_CONFIG_FILE_NAME

    @staticmethod
    def config_file() -> Path:
        """Tệp cấu hình sẽ ĐỌC: tên mới nếu có, không thì tên cũ (kèm MỘT WARNING ``deprecated file``), không có cái nào → tên mới."""
        primary, legacy = GroupMonitorSource.configured_location()
        return config_path(primary, legacy) if legacy is not None else primary

    def refresh(self) -> Optional[MonitorConfig]:
        with self._lock:
            return self._refresh()

    def _mark_broken(self, p: Path, why: str, sig: Optional[tuple] = None) -> None:
        if self.good is not None:
            self.problem = ("giu", f"{p} {why} — giữ cấu hình đã nạp")
        else:
            self.problem = ("hong", f"{p} {why} — không giám sát nhóm nào cho tới khi sửa")
        if sig is not None:
            self.sig = sig
        self.warner.warn(*self.problem)

    def _refresh(self) -> Optional[MonitorConfig]:
        primary, _ = self.configured_location()
        if str(primary) != self.path:   # đổi NƠI cấu hình (đổi biến môi trường rồi restart; hoặc test): bỏ trạng thái cũ. Khoá theo nơi cấu hình
            # chứ không theo tệp đang đọc: tệp tên cũ bị xoá không được coi là "đổi tệp" (mất WARNING nhắc lại của công tắc tắt)
            self.path, self.sig, self.good, self.problem, self._reported_no_file = str(primary), None, None, None, False
            self.read_path = None
            self.warner.forget()
        p = self.config_file()
        if self.good is not None and self.read_path is not None and not p.exists():
            p = self.read_path   # báo đúng tệp đã nạp tốt (có thể tên cũ) khi nó biến mất
        try:
            st = p.stat()
        except FileNotFoundError:
            if self.good is not None:
                # đã nạp tốt rồi tệp bị xoá: xoá tệp là CÔNG TẮC TẮT của người vận hành (thiếu group-monitor.json = không giám sát nhóm nào;
                # hướng an toàn cho dữ liệu riêng tư) → thôi giám sát ngay. Khác với tệp HỎNG (xem _hong): sửa dở tay không được tắt giám sát.
                self.good, self.sig = None, None
                self.problem = ("mat", f"{p} bị xoá / biến mất — thôi giám sát nhóm nào cho tới khi có tệp trở lại")
                self.warner.warn(*self.problem)
            elif self.problem is not None and self.problem[0] == "mat":
                self.warner.warn(*self.problem)   # tệp còn thiếu: nhắc lại, tối đa 10 phút một lần
            else:
                self.sig, self.problem = None, None
                if os.getenv(CONFIG_ENV):
                    self.problem = ("thieu", f"{p} không có ({CONFIG_ENV} đã đặt) — không giám sát nhóm nào cho tới khi có tệp")
                    self.warner.warn(*self.problem)
                elif not self._reported_no_file:
                    self._reported_no_file = True
                    logger.info("Zalo-user: giám sát: không có %s — không giám sát nhóm nào", p)
            return self.good
        except OSError as exc:
            self._mark_broken(p, f"không đọc được ({exc})")
            return self.good
        sig = (str(p), st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)   # có tên tệp: tên mới xuất hiện cạnh tên cũ phải được nạp lại
        if self.problem is not None and self.problem[0] in ("mat", "thieu"):
            self.problem = None   # tệp đã trở lại
        if sig == self.sig:
            if self.problem:
                self.warner.warn(*self.problem)   # còn hỏng: nhắc lại, tối đa 10 phút một lần
            return self.good
        try:
            if not stat.S_ISREG(st.st_mode) or st.st_size > CONFIG_MAX_BYTES:
                raise ValueError("không phải tệp thường hoặc quá lớn")
            parsed = parse_config(json.loads(p.read_text(encoding="utf-8-sig"), object_pairs_hook=_json_no_duplicate_keys))
        except Exception as exc:  # noqa: BLE001 — cấu hình hỏng không được làm sập adapter
            self._mark_broken(p, f"hỏng ({exc})", sig)
            return self.good
        self.good, self.problem, self._reported_no_file = parsed, None, False
        self.read_path = p
        self.sig = sig   # gán SAU CÙNG: luồng khác thấy sig khớp thì good đã đúng
        return parsed


# --------------------------------------------------------------------------- tập hiệu lực


def effective_sets(scanned_groups: Mapping[str, dict], routes: Mapping[str, str], cfg: MonitorConfig) -> Tuple[FrozenSet[str], FrozenSet[str]]:
    """``(monitored, monitor_only)`` (ghi ra ``hieu-luc.json`` dưới khoá ``giam_sat`` / ``chi_giam_sat``).

    monitored     = nhóm ĐÃ QUÉT THẤY (default "on": mọi nhóm; "off": chỉ nhóm trong collect_only) trừ: nhóm đã rời, nhóm ít hơn
                    min_members người (hoặc không biết số thành viên), nhóm trong excluded, nhóm đang route sang
                    profile trong excluded_profiles. Thiếu thông tin → loại (không chắc thì không ghi). Đây là tập GHI SỔ.
    monitor_only  = nhóm qua mọi điều kiện trên TRỪ điều kiện "đã rời", mà KHÔNG có route (không profile nào trả lời nhóm đó → mọi đường
                    gửi bị chặn). Nhóm đã rời vẫn bị chặn: chặn gửi vào nhóm mình không còn ở là vô hại, còn gỡ chặn vì một lượt
                    ``list_groups`` trả THIẾU (nhóm vắng bị đánh roi_nhom) thì tin của trợ lý lọt vào nhóm đang giám sát (soát cuối, Important 3).
    """
    candidates: Iterable[str] = scanned_groups.keys() if cfg.default_mode == "on" else cfg.collect_only
    route_of = {str(k): v for k, v in routes.items()}   # khoá route kiểu số mà không chuẩn hoá → nhóm đang trả lời bị coi là "chỉ giám sát" và bị chặn gửi
    monitored = set()
    blocked = set()
    for gid in candidates:
        entry = scanned_groups.get(gid)
        if not isinstance(entry, dict):
            continue
        member_count = entry.get("so_thanh_vien")
        if type(member_count) is not int or member_count < cfg.min_members:
            continue
        if gid in cfg.excluded or route_of.get(gid) in cfg.excluded_profiles:
            continue
        if gid not in route_of:
            blocked.add(gid)
        if not entry.get("roi_nhom"):
            monitored.add(gid)
    return frozenset(monitored), frozenset(blocked)


# --------------------------------------------------------------------------- tệp trong thu_muc


_read_warner = _Warner()


def _write_json(directory: str, name: str, obj: Any) -> None:
    """Ghi nguyên tử: tệp tạm (O_EXCL, quyền 600) → fsync → os.replace. Lỗi thì dọn tệp tạm rồi ném lại cho người gọi."""
    os.makedirs(directory, mode=0o700, exist_ok=True)
    dest = os.path.join(directory, name)
    tmp = os.path.join(directory, f".{name}.{os.getpid()}.{next(_COUNTER)}.tmp")
    payload = json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")   # ASCII: tên nhóm có ký tự lạ vẫn ghi được
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_scanned_groups(directory: str) -> Dict[str, dict]:
    """Đọc ``nhom-quet.json`` của lượt quét trước. Chưa có tệp → {}; tệp hỏng → {} + WARNING (lượt quét sau ghi lại); dòng sai (mã
    không phải chữ số, không phải object) bị bỏ, dòng đúng giữ. Cần phân biệt "thiếu" với "hỏng" (để không ghi đè tệp hỏng bằng kết quả
    của lần đọc hỏng) thì dùng ``_read_scanned``."""
    return _read_scanned(directory)[0]


def _read_scanned(directory: str) -> Tuple[Dict[str, dict], str]:
    """``(nhom, trang_thai)`` — trang_thai "tot" (đọc được), "thieu" (chưa có tệp), "hong" (có tệp mà không đọc / không kiểm được)."""
    p = Path(directory) / SCANNED_FILE_NAME
    try:
        st = p.stat()
    except FileNotFoundError:
        return {}, "thieu"
    except OSError as exc:
        _read_warner.warn(f"nq:{p}", f"{p} không đọc được ({exc})")
        return {}, "hong"
    try:
        if not stat.S_ISREG(st.st_mode) or st.st_size > SCAN_FILE_MAX_BYTES:
            raise ValueError("không phải tệp thường hoặc quá lớn")
        j = json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=_json_no_duplicate_keys)
        if not isinstance(j, dict) or type(j.get("phien_ban")) is not int or j["phien_ban"] != SCHEMA_VERSION or not isinstance(j.get("nhom"), dict):
            raise ValueError("sai lược đồ (cần phien_ban 1 và nhom là object)")
    except Exception as exc:  # noqa: BLE001
        _read_warner.warn(f"nq:{p}", f"{p} hỏng ({exc}) — coi như chưa quét, lượt quét sau sẽ ghi lại")
        return {}, "hong"
    groups = {gid: entry for gid, entry in j["nhom"].items() if isinstance(gid, str) and _GROUP_ID_RE.fullmatch(gid) and isinstance(entry, dict)}
    if len(groups) != len(j["nhom"]):
        _read_warner.warn(f"nqd:{p}", f"{p} có {len(j['nhom']) - len(groups)} dòng sai (bỏ qua)")
    return groups, "tot"


def _read_effective(directory: str) -> Tuple[Optional[Tuple[FrozenSet[str], FrozenSet[str]]], str]:
    """``((giam_sat, chi_giam_sat) | None, trang_thai)`` của ``hieu-luc.json`` — chỉ để biết bản đang nằm trên đĩa (so trước khi ghi lại)
    và danh sách chặn cũ (dùng khi nhom-quet.json hỏng). trang_thai "tot" / "thieu" / "hong"."""
    p = Path(directory) / EFFECTIVE_FILE_NAME
    try:
        st = p.stat()
    except FileNotFoundError:
        return None, "thieu"
    except OSError:
        return None, "hong"
    try:
        if not stat.S_ISREG(st.st_mode) or st.st_size > SCAN_FILE_MAX_BYTES:
            raise ValueError("không phải tệp thường hoặc quá lớn")
        j = json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=_json_no_duplicate_keys)
        if not isinstance(j, dict) or j.get("phien_ban") != SCHEMA_VERSION or type(j.get("phien_ban")) is not int:
            raise ValueError("sai phien_ban")
        pair = []
        for key in ("giam_sat", "chi_giam_sat"):
            ids = j.get(key)
            if not isinstance(ids, list) or any(not isinstance(m, str) or not _GROUP_ID_RE.fullmatch(m) for m in ids):
                raise ValueError(f"{key} phải là mảng mã nhóm")
            pair.append(frozenset(ids))
    except Exception:  # noqa: BLE001
        return None, "hong"
    return (pair[0], pair[1]), "tot"


_SELF_MANAGED_FIELDS = frozenset({"id", "ten_cu", "lan_dau", "lan_cuoi", "roi_nhom"})   # do merge_scan tự tính, dòng lượt quét không được đè


def _has_name(v: Any) -> bool:
    return isinstance(v, str) and bool(v)


def merge_scan(old: Mapping[str, dict], new: Iterable[dict], at: int) -> Dict[str, dict]:
    """Gộp MỘT lượt quét (``moi`` — các dòng ``tomTatNhom`` có thể kèm ``cho_duyet`` / ``loi``) vào ``nhom-quet.json`` đã lưu (``cu`` — kết quả của
    ``read_scanned_groups``) → bản mới để ``write_scanned_groups``. Thuần (không I/O), không sửa ``cu`` lẫn các dòng của ``moi``; kết quả không dùng chung
    đối tượng con với đầu vào. ``luc`` là mốc của lượt quét, hàm chỉ chép lại vào lan_dau / lan_cuoi (đơn vị do người gọi chọn, phải cùng đơn vị
    với các lượt trước).

    Khoá là mã nhóm (đổi tên không tạo dòng mới).
    * Nhóm CÓ trong ``moi``: lấy các trường mới; roi_nhom = False (thấy lại = đã quay lại); lan_cuoi = luc; lan_dau giữ từ ``cu`` (nhóm mới:
      luc). Tên đổi (cả hai tên đều không rỗng) → tên cũ nối vào CUỐI ten_cu nếu chưa có trong đó (ten_cu đã lưu được giữ; không trùng).
    * Nhóm CÓ trong ``cu`` mà VẮNG ở ``moi``: giữ nguyên dòng (lịch sử), chỉ đặt roi_nhom = True; lan_cuoi không đổi = lần cuối còn thấy.
    * Dòng lượt quét mang ``loi`` (lệnh đọc nhóm đó lỗi, toàn phần hoặc một phần): nhóm vẫn nằm trong danh sách quét nên tính là còn thấy
      (roi_nhom False, lan_cuoi = luc); trường nào dòng đó thiếu hoặc là None thì GIỮ giá trị đã lưu (lỗi một phần không được xoá ten /
      so_thanh_vien), trường đọc được thì lấy mới; ``loi`` ghi nhận. Dòng KHÔNG có ``loi`` thì ghi đè đủ (kể cả giá trị None thật như
      cho_duyet) và xoá ``loi`` cũ. Nhóm mới mà dòng hỏng hẳn có dòng (id, loi, mốc) nhưng chưa có so_thanh_vien → ``effective_sets`` chưa giám sát.
    * Dòng lượt quét không có ``id`` là chuỗi chữ số bị bỏ qua.
    """
    merged: Dict[str, dict] = {gid: copy.deepcopy(entry) for gid, entry in old.items()}
    seen = set()
    for entry in new:
        gid = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(gid, str) or not _GROUP_ID_RE.fullmatch(gid):
            continue
        seen.add(gid)
        row = merged.get(gid)
        if not isinstance(row, dict):
            row = {}
        prev_name = row.get("ten")
        old_names = list(row.get("ten_cu") or [])
        error = entry.get("loi")
        for key, value in entry.items():
            if key in _SELF_MANAGED_FIELDS or (error and value is None):
                continue
            row[key] = copy.deepcopy(value)
        if not error:
            row["loi"] = None
        new_name = row.get("ten")
        if _has_name(prev_name) and _has_name(new_name) and new_name != prev_name and prev_name not in old_names:
            old_names.append(prev_name)
        first_seen = row.get("lan_dau")
        row.update({"id": gid, "ten_cu": old_names, "roi_nhom": False, "lan_dau": at if first_seen is None else first_seen, "lan_cuoi": at})
        merged[gid] = row
    for gid, row in merged.items():
        if gid not in seen and isinstance(row, dict):
            row["roi_nhom"] = True
    return merged


def write_scanned_groups(directory: str, groups: Dict[str, dict]) -> None:
    _write_json(directory, SCANNED_FILE_NAME, {"phien_ban": SCHEMA_VERSION, "nhom": groups})


def write_effective(directory: str, monitored: Iterable[str], monitor_only: Iterable[str], at_ms: int) -> None:
    _write_json(directory, EFFECTIVE_FILE_NAME, {"phien_ban": SCHEMA_VERSION, "luc": at_ms, "giam_sat": sorted(monitored), "chi_giam_sat": sorted(monitor_only)})



# --------------------------------------------------------------------------- loại tin, chữ của tin


# ``message_kind`` / ``strip_media_paths`` / ``LEDGER_MESSAGE_KINDS`` nằm ở ``core/messages.py`` (lõi dùng chung cả hai kênh, không được phụ thuộc
# giám sát nhóm — tính năng riêng của Zalo); nạp ở đầu tệp và vẫn xuất từ module này (cùng tên, cùng đối tượng).


# http(s) — cả dạng thoát của chuỗi JSON lồng ("https:\/\/…", "https:\\/\\/…"); dừng ở khoảng trắng / dấu nháy / <>.
_URL_RE = re.compile(r"https?:(?:\\*/){2}[^\s\"'<>]*", re.I)
_HOST_RE = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")


def _link_label(m: "re.Match[str]") -> str:
    """Một đường dẫn → "[liên kết: <tên máy>]" (tên máy hạ thường, không cổng / tài khoản / đường / tham số); không đọc được → "[liên kết]"."""
    try:
        host = (urlsplit(re.sub(r"\\+/", "/", m.group(0))).hostname or "").strip(".").lower()
    except ValueError:
        host = ""
    return f"[liên kết: {host}]" if _HOST_RE.fullmatch(host) else "[liên kết]"


def text_for_ledger(text: str, media: list, msg_type: Any) -> str:
    """Chữ của tin để GHI SỔ — sổ giám sát không giữ đường tải tệp có chữ ký (ràng buộc chung; soát cuối Important 2):
      1. tin KHÔNG phải chữ thường (``loai_tin`` khác "chu"): bỏ mọi dòng là bản JSON của nội dung — sidecar ghi ``JSON.stringify(content)``
         khi nội dung không có title / description / href (trong đó có thumb, params.hd… có chữ ký); dòng mở đầu "{" (bản JSON của một
         object luôn mở đầu như vậy), kể cả bị sidecar cắt bớt (không cần parse được);
      2. bỏ dòng là đường dẫn của ``media`` (``strip_media_paths``);
      3. mọi đường dẫn http(s) còn lại — kể cả giữa dòng, kể cả dạng thoát "https:\\/\\/" — thành "[liên kết: <tên máy>]": bộ đánh giá vẫn
         biết tin có liên kết và tới dịch vụ nào (đếm dịch vụ chia sẻ ngoài), không bao giờ có đường / tham số / tài khoản.
    Tin không có đường dẫn (và tin chữ thường, kể cả chữ người gõ có dấu "{") giữ nguyên từng ký tự. Chỉ còn khoảng trắng → ""."""
    if not isinstance(text, str) or not text:
        return ""
    if message_kind(msg_type) != "chu":
        lines = text.split("\n")
        kept = [d for d in lines if not d.lstrip().startswith("{")]   # chỉ "{": chú thích ảnh "[GHI CHU] …" không phải bản JSON
        if len(kept) != len(lines):
            text = "\n".join(kept).strip("\n")
    text = _URL_RE.sub(_link_label, strip_media_paths(text, media))
    return text if text.strip() else ""


# --------------------------------------------------------------------------- sổ giám sát (SQLite)


LEDGER_FILE_NAME = "giam_sat_nhom.db"
LEDGER_BUSY_MS = 5000
READ_BATCH_MAX = 50   # trần mỗi lệnh đọc theo lô của sidecar (kiemMa ≤ 50)
MS_MIN = 10**12      # mốc ms nhỏ nhất (2001); không quá SECONDS_MAX là giây
SECONDS_MAX = 10**10
# Sự kiện nhóm được ghi (thiết kế §6.3): xin vào, vào, rời, bị đưa ra, bị chặn, thêm / bỏ phó nhóm, đổi cài đặt, đổi tên / thông tin.
# Loại khác (ghim chủ đề, bảng tin, nhắc hẹn…) mang chữ của người dùng mà giai đoạn 1 không cần → không ghi.
LOGGED_EVENT_TYPES = frozenset({"join_request", "join", "leave", "remove_member", "block_member", "add_admin", "remove_admin",
                              "update_setting", "update"})

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tin (
  msg_id TEXT PRIMARY KEY,
  group_id TEXT NOT NULL,
  sender_id TEXT,
  sender_name TEXT,
  la_minh INTEGER NOT NULL DEFAULT 0,
  loai_tin TEXT NOT NULL,
  chu TEXT,
  ten_tep TEXT,
  duoi_tep TEXT,
  co_tep INTEGER,
  ts INTEGER NOT NULL,
  lay_bu INTEGER NOT NULL DEFAULT 0,
  ghi_luc INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tin_nhom_ts ON tin(group_id, ts);
CREATE INDEX IF NOT EXISTS idx_tin_ts ON tin(ts);
CREATE TABLE IF NOT EXISTS su_kien (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  group_id TEXT NOT NULL,
  loai TEXT NOT NULL,
  act TEXT,
  nguoi_lam TEXT NOT NULL DEFAULT '',
  nguoi_bi TEXT NOT NULL DEFAULT '[]',
  so_cho_duyet INTEGER,
  ts INTEGER NOT NULL,
  ghi_luc INTEGER NOT NULL,
  UNIQUE (group_id, loai, nguoi_lam, nguoi_bi, ts)
);
CREATE INDEX IF NOT EXISTS idx_su_kien_nhom_ts ON su_kien(group_id, ts);
CREATE TABLE IF NOT EXISTS thanh_vien (
  group_id TEXT NOT NULL,
  uid TEXT NOT NULL,
  ten TEXT,
  vai_tro TEXT,
  thay_dau INTEGER NOT NULL,
  thay_cuoi INTEGER NOT NULL,
  ra_luc INTEGER,
  PRIMARY KEY (group_id, uid)
);
CREATE INDEX IF NOT EXISTS idx_thanh_vien_uid ON thanh_vien(uid);
CREATE TABLE IF NOT EXISTS lan_quet (
  luc INTEGER NOT NULL,
  group_id TEXT NOT NULL,
  ten TEXT,
  so_thanh_vien INTEGER,
  la_pho INTEGER,
  la_truong INTEGER,
  cho_duyet INTEGER,
  loi TEXT,
  PRIMARY KEY (luc, group_id)
);
CREATE INDEX IF NOT EXISTS idx_lan_quet_nhom ON lan_quet(group_id);
"""


def _to_ms(v: Any, default: int) -> int:
    """Mốc thời gian → ms (cùng luật resolveInboundTimestamp của sidecar): > 1e12 là ms; ≤ 1e10 là giây; khoảng giữa / rác → mac_dinh."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        return default
    t = int(v)
    if t > MS_MIN:
        return t
    return default if t > SECONDS_MAX else t * 1000


def _int_or_none(v: Any) -> Optional[int]:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and math.isfinite(v) and v.is_integer():
        return int(v)
    return None


def _flag(v: Any) -> Optional[int]:
    return None if v is None else int(bool(v))


def _clean_str(v: Any, max_len: int = 1000) -> Optional[str]:
    return (v.strip()[:max_len] or None) if isinstance(v, str) else None


class MonitorLedger:
    """Sổ giám sát: một tệp SQLite riêng (thiết kế §7), plugin ghi bốn bảng ``tin``, ``su_kien``, ``thanh_vien``, ``lan_quet``.

    Mốc thời gian đều là MILI GIÂY. ``su_kien.nguoi_lam`` không rõ ghi '' (UNIQUE của SQLite coi NULL là khác nhau → không chống trùng
    được); ``nguoi_bi`` là JSON chuẩn hoá (khoá sắp xếp). Một kết nối dùng chung, có khoá (gọi từ luồng nào cũng được; ``GroupMonitor`` chỉ gọi
    từ luồng ghi của nó). ``secure_delete`` bật + cắt WAL sau mỗi lần xoá: dữ liệu đã xoá không nằm lại trong trang trống / tệp WAL.
    """

    def __init__(self, db_path: str) -> None:
        self.db_path = str(db_path)
        self.last_delete_counts: Dict[str, int] = {}
        self.wal_truncate_pending = False   # lần cắt WAL sau một lần xoá bị bận (có kết nối đọc) → tick thử lại (truncate_wal_if_pending)
        parent_dir = os.path.dirname(self.db_path)
        if parent_dir:
            os.makedirs(parent_dir, mode=0o700, exist_ok=True)
        fd = os.open(self.db_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0), 0o600)
        os.close(fd)
        try:
            os.chmod(self.db_path, 0o600)   # tệp có sẵn quyền rộng hơn → siết lại (thiết kế §9)
        except OSError:
            pass
        self._lock = threading.Lock()
        self._connection: Optional[sqlite3.Connection] = None
        with self._lock:
            c = self._conn()
            c.executescript(_SCHEMA_SQL)
            if c.execute("PRAGMA user_version").fetchone()[0] == 0:
                c.execute("PRAGMA user_version = 1")
            c.commit()

    def _conn(self) -> sqlite3.Connection:
        if self._connection is None:
            c = sqlite3.connect(self.db_path, timeout=LEDGER_BUSY_MS / 1000, check_same_thread=False)
            c.execute(f"PRAGMA busy_timeout = {LEDGER_BUSY_MS}")
            c.execute("PRAGMA journal_mode = WAL")
            c.execute("PRAGMA synchronous = NORMAL")
            c.execute("PRAGMA secure_delete = ON")
            self._connection = c
        return self._connection

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                try:
                    self._connection.close()
                finally:
                    self._connection = None

    def _truncate_wal(self, c: sqlite3.Connection) -> bool:
        """Sau một lần xoá: chép WAL vào tệp sổ rồi cắt WAL về 0 byte — chữ đã xoá không nằm lại trong ``-wal``. Gọi trong ``self._khoa``.
        Một kết nối đọc đang giữ giao dịch làm lệnh trả cờ busy (WAL chưa cắt được): KHÔNG chờ busy_timeout (luồng ghi là luồng duy nhất
        — chờ 5 giây mỗi lần là treo hàng ghi), giữ cờ ``wal_truncate_pending`` để tick thử lại (``truncate_wal_if_pending``), WARNING một lần cho mỗi đợt
        chờ. True = đã cắt."""
        done = False
        try:
            c.execute("PRAGMA busy_timeout = 0")
            try:
                row = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                done = bool(row) and row[0] == 0
            finally:
                c.execute(f"PRAGMA busy_timeout = {LEDGER_BUSY_MS}")
        except sqlite3.Error:
            done = False
        if done:
            if self.wal_truncate_pending:
                logger.info("Zalo-user: giám sát: đã cắt WAL của sổ giám sát (chữ đã xoá không còn trong tệp -wal)")
            self.wal_truncate_pending = False
        else:
            if not self.wal_truncate_pending:
                logger.warning("Zalo-user: giám sát: chưa cắt được WAL của sổ giám sát sau khi xoá (đang có kết nối đọc) — chữ đã xoá còn "
                               "trong tệp -wal, nhịp sau thử lại")
            self.wal_truncate_pending = True
        return done

    def truncate_wal_if_pending(self) -> Optional[bool]:
        """Tick gọi mỗi nhịp: còn cờ chờ cắt WAL (lần cắt sau một lần xoá bị bận) → thử lại; trả True / False. Không chờ → None."""
        with self._lock:
            if not self.wal_truncate_pending:
                return None
            return self._truncate_wal(self._conn())

    # -- tin
    def record_message(self, m: dict) -> bool:
        """Ghi một tin nhóm (dạng tin của sidecar). False khi thiếu mã tin / mã nhóm sai, hoặc trùng mã tin (tin lấy bù trùng thì bỏ)."""
        message_id = str(m.get("message_id") or "").strip()
        gid = str(m.get("chat_id") or "").strip()
        if not message_id or not _GROUP_ID_RE.fullmatch(gid):
            return False
        now = int(time.time() * 1000)
        file_info = m.get("tep") if isinstance(m.get("tep"), dict) else {}
        size = _int_or_none(file_info.get("co"))
        row = (
            message_id[:128], gid, _clean_str(str(m.get("sender_id") or ""), 64), _clean_str(m.get("sender_name"), 255), 1 if m.get("is_self") else 0,
            message_kind(m.get("msg_type")), text_for_ledger(m.get("text"), m.get("media"), m.get("msg_type")) or None,
            _clean_str(file_info.get("ten"), 255), _clean_str(file_info.get("duoi"), 16), size if size is not None and size >= 0 else None,
            _to_ms(m.get("ts"), now), 1 if m.get("recovered") else 0, now,
        )
        with self._lock:
            c = self._conn()
            with c:
                cur = c.execute("INSERT OR IGNORE INTO tin (msg_id, group_id, sender_id, sender_name, la_minh, loai_tin, chu, ten_tep, duoi_tep, "
                                "co_tep, ts, lay_bu, ghi_luc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
            return cur.rowcount == 1

    # -- sự kiện nhóm
    def record_event(self, ev: dict) -> bool:
        """Ghi một sự kiện nhóm (dạng ``group_event`` của sidecar). False khi thiếu mã nhóm / loại, hoặc trùng."""
        gid = str(ev.get("group_id") or "").strip()
        event_type = _clean_str(ev.get("loai"), 64)
        if not _GROUP_ID_RE.fullmatch(gid) or not event_type:
            return False
        now = int(time.time() * 1000)
        targets = []
        for x in ev.get("nguoi_bi") or []:
            uid = str(x.get("id") or "").strip() if isinstance(x, dict) else ""
            if _GROUP_ID_RE.fullmatch(uid):
                targets.append({"id": uid, "ten": _clean_str(x.get("ten"), 255)})
        pending = _int_or_none(ev.get("so_cho_duyet"))
        row = (gid, event_type, _clean_str(ev.get("act"), 64), str(ev.get("nguoi_lam") or "").strip()[:64],
                json.dumps(targets, ensure_ascii=False, sort_keys=True, separators=(",", ":")), pending if pending is not None and pending >= 0 else None,
                _to_ms(ev.get("ts"), now), now)
        with self._lock:
            c = self._conn()
            with c:
                cur = c.execute("INSERT OR IGNORE INTO su_kien (group_id, loai, act, nguoi_lam, nguoi_bi, so_cho_duyet, ts, ghi_luc) "
                                "VALUES (?,?,?,?,?,?,?,?)", row)
            return cur.rowcount == 1

    # -- thành viên
    def update_members(self, group_id: str, members: List[dict], at: int, complete: bool = True) -> Tuple[int, int]:
        """Đối chiếu danh sách thành viên của MỘT lượt quét (``ds`` = [{uid, ten?, vai_tro?}]) với sổ → ``(số người mới, số người đã ra)``.

        Người mới (hoặc quay lại sau khi ra) → thêm / xoá ra_luc (thay_dau của người cũ giữ nguyên). Người còn → thay_cuoi = luc; tên / vai
        trò rỗng thì giữ cái đã biết. Người có trong sổ mà vắng ở ``ds`` → ra_luc = luc — CHỈ khi ``complete`` (danh sách đủ: người gọi so với
        số thành viên) và ``ds`` không rỗng: danh sách thiếu / rỗng (lệnh đọc trả thiếu) không được làm cả nhóm "ra"."""
        gid = str(group_id)
        incoming: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
        for x in members or []:
            if not isinstance(x, dict):
                continue
            uid = str(x.get("uid") or "").strip()
            if _GROUP_ID_RE.fullmatch(uid):
                incoming[uid] = (_clean_str(x.get("ten"), 255), _clean_str(x.get("vai_tro"), 32))
        if not _GROUP_ID_RE.fullmatch(gid) or not incoming:
            return 0, 0
        n_new = n_left = 0
        with self._lock:
            c = self._conn()
            with c:
                old = dict(c.execute("SELECT uid, ra_luc FROM thanh_vien WHERE group_id = ?", (gid,)).fetchall())
                for uid, (name, role) in incoming.items():
                    if uid not in old:
                        c.execute("INSERT INTO thanh_vien (group_id, uid, ten, vai_tro, thay_dau, thay_cuoi, ra_luc) VALUES (?,?,?,?,?,?,NULL)",
                                  (gid, uid, name, role, at, at))
                        n_new += 1
                        continue
                    if old[uid] is not None:
                        n_new += 1
                    c.execute("UPDATE thanh_vien SET thay_cuoi = ?, ra_luc = NULL, ten = COALESCE(?, ten), vai_tro = COALESCE(?, vai_tro) "
                              "WHERE group_id = ? AND uid = ?", (at, name, role, gid, uid))
                if complete:
                    left_uids = [uid for uid, left_at in old.items() if left_at is None and uid not in incoming]
                    c.executemany("UPDATE thanh_vien SET ra_luc = ? WHERE group_id = ? AND uid = ?", [(at, gid, u) for u in left_uids])
                    n_left = len(left_uids)
        return n_new, n_left

    def known_names(self, uids: Iterable[str]) -> Dict[str, str]:
        """uid → tên hiển thị đã có trong sổ (bất kỳ nhóm nào; tên thấy gần nhất thắng) — để lượt quét chỉ hỏi tên uid chưa biết."""
        ids = sorted({str(u) for u in uids if _GROUP_ID_RE.fullmatch(str(u))})
        out: Dict[str, str] = {}
        with self._lock:
            c = self._conn()
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                for uid, name in c.execute("SELECT uid, ten FROM thanh_vien WHERE ten IS NOT NULL AND ten != '' AND uid IN "
                                          f"({','.join('?' * len(chunk))}) ORDER BY thay_cuoi", chunk):
                    out[uid] = name
        return out

    # -- lượt quét
    def record_scan(self, rows: List[dict], at: int) -> None:
        """Một dòng / nhóm / lượt quét (độ phủ theo thời gian). Cùng (luc, nhóm) thì ghi đè. Không biết → NULL."""
        row = []
        for r in rows or []:
            gid = str(r.get("id") or "") if isinstance(r, dict) else ""
            if not _GROUP_ID_RE.fullmatch(gid):
                continue
            row.append((at, gid, _clean_str(r.get("ten"), 255), _int_or_none(r.get("so_thanh_vien")), _flag(r.get("la_pho")),
                         _flag(r.get("la_truong")), _int_or_none(r.get("cho_duyet")), _clean_str(r.get("loi"), 500)))
        if not row:
            return
        with self._lock:
            c = self._conn()
            with c:
                c.executemany("INSERT OR REPLACE INTO lan_quet (luc, group_id, ten, so_thanh_vien, la_pho, la_truong, cho_duyet, loi) "
                              "VALUES (?,?,?,?,?,?,?,?)", row)

    # -- xoá
    def groups_with_data(self, gids: Iterable[str]) -> Set[str]:
        """Trong ``gids``: nhóm còn ít nhất một dòng ở tin / su_kien / thanh_vien / lan_quet. Chỉ ĐỌC, theo chỉ mục group_id (rẻ — tick gọi
        mỗi nhịp để biết có gì phải xoá; không có gì thì không mở giao dịch ghi)."""
        ids = sorted({str(g) for g in gids if _GROUP_ID_RE.fullmatch(str(g))})
        found: Set[str] = set()
        if not ids:
            return found
        with self._lock:
            c = self._conn()
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                placeholders = ",".join("?" * len(chunk))
                for table in ("tin", "su_kien", "thanh_vien", "lan_quet"):
                    found.update(r[0] for r in c.execute(f"SELECT DISTINCT group_id FROM {table} WHERE group_id IN ({placeholders})", chunk))
        return found

    def delete_group(self, group_id: str) -> int:
        """Loại trừ là xoá (thiết kế §6.2): xoá tin, sự kiện, thành viên, lượt quét của nhóm. Trả số TIN đã xoá; số dòng từng bảng ở
        ``self.last_delete_counts``."""
        gid = str(group_id)
        counts: Dict[str, int] = {}
        with self._lock:
            c = self._conn()
            with c:
                for table in ("tin", "su_kien", "thanh_vien", "lan_quet"):
                    counts[table] = c.execute(f"DELETE FROM {table} WHERE group_id = ?", (gid,)).rowcount
            if any(counts.values()):
                self._truncate_wal(c)
        self.last_delete_counts = counts
        return counts["tin"]

    def delete_old_text(self, before_ms: int) -> int:
        """Hết hạn giữ chữ (thiết kế §9): tin có ts < before_ms → chu = NULL; loại tin, tên / đuôi / cỡ tệp, thời điểm, người gửi giữ lại."""
        with self._lock:
            c = self._conn()
            with c:
                n = c.execute("UPDATE tin SET chu = NULL WHERE ts < ? AND chu IS NOT NULL", (int(before_ms),)).rowcount
            if n:
                self._truncate_wal(c)
        return n


# --------------------------------------------------------------------------- điều phối


WRITE_QUEUE_MAX = 5000          # việc tối đa trên hàng đợi ghi; quá thì bỏ (sổ chậm / khoá không được làm phình bộ nhớ)
SCAN_QUEUE_MAX = 1000         # nhóm hẹn quét tối đa (tập, không trùng); quá thì bỏ hẹn mới + WARNING — lượt toàn bộ 6 giờ vẫn phủ
SCAN_RETRY_AFTER_ERROR_S = 600.0     # lượt quét hỏng (chưa nối, list_groups lỗi) → chờ bấy nhiêu giây mới đến hạn lại
FIRST_LOAD_WAIT_S = 5.0            # from_environment chờ lần nạp đầu (đọc cấu hình + nhom-quet.json) tối đa bấy nhiêu giây
ONE_DAY_S = 86400.0
SUDDEN_ABSENCE_MIN = 2    # lượt toàn bộ vắng ≥ bấy nhiêu nhóm đã biết VÀ hơn nửa số đó → nghi list_groups trả thiếu, chờ lượt sau xác nhận


def _sanitize_scanned(old: Mapping[str, dict]) -> Dict[str, dict]:
    """Bản sao của nhom-quet đã đọc với ``ten_cu`` về mảng chuỗi (tệp sửa tay ghi sai kiểu làm merge_scan ném TypeError)."""
    cleaned: Dict[str, dict] = {}
    for gid, entry in old.items():
        if not isinstance(entry, dict):
            continue
        d = copy.deepcopy(entry)
        old_names_raw = d.get("ten_cu")
        d["ten_cu"] = [t for t in old_names_raw if isinstance(t, str)] if isinstance(old_names_raw, list) else []
        cleaned[gid] = d
    return cleaned


def _describe_error(r: Mapping[str, Any]) -> str:
    error = str(r.get("error") or "lỗi không rõ")
    if r.get("code") is not None:
        error += f" (code {r.get('code')})"
    return error[:200]


def _join_errors(old: Optional[str], new: str) -> str:
    return f"{old}; {new}"[:500] if old else new


class GroupMonitor:
    """Điều phối giám sát nhóm của một adapter: tập hiệu lực, sổ giám sát, lượt quét, dọn sổ, chặn gửi.

    Luồng:
      * Vòng sự kiện của adapter gọi ``receive_message`` / ``receive_event`` (chỉ đẩy việc vào pool, không I/O, không ném), ``blocks_send`` (đọc tập
        đã công bố), ``scan_due`` / ``pending_scan_groups`` (đọc lịch), ``await scan(...)`` và ``tick(time.time())`` định kỳ.
      * Pool MỘT worker (``self._pool``) làm mọi việc ghi: sổ SQLite, ``nhom-quet.json``, ``hieu-luc.json``; giữ toàn bộ trạng thái nhóm.
    Thiếu ``group-monitor.json`` (và tên cũ ``giam-sat.json``) = không giám sát nhóm nào (không ghi, không chặn, không quét) nhưng không xoá
    gì; tệp xuất hiện là chạy, không cần restart. Sổ mở lười (lần ghi đầu, khi đã có cấu hình có ``directory``).

    ``nhom-quet.json`` hỏng (hoặc thiếu trong khi ``hieu-luc.json`` còn danh sách): KHÔNG giám sát nhóm nào, KHÔNG ghi lại ``hieu-luc.json``
    (sidecar giữ danh sách chặn), ``blocks_send`` dùng ``chi_giam_sat`` của ``hieu-luc.json`` cũ trừ nhóm có route; chỉ một lượt quét TOÀN BỘ
    thành công (list_groups ok, không rỗng) mới dựng lại tệp — bản hỏng đổi tên sang ``nhom-quet.json.hong-<ms>`` trước (đổi tên không được
    → bỏ ghi). Lượt quét một phần lúc đó được nâng thành quét toàn bộ.
    """

    def __init__(self, routes: Mapping[str, str], *, source: Optional[GroupMonitorSource] = None,
                 ledger_factory: Optional[Callable[[str], MonitorLedger]] = None, clock: Optional[Callable[[], float]] = None) -> None:
        if not isinstance(routes, Mapping):
            raise TypeError("routes phải là mapping {chat_id: profile}")
        self._routes: Dict[str, str] = {str(k): str(v) for k, v in routes.items()}
        self._source = source if source is not None else GroupMonitorSource()
        self._ledger_factory = ledger_factory or MonitorLedger
        self.clock: Callable[[], float] = clock or time.time   # giây, đồng hồ tường (cùng đơn vị now_s của tick / scan_due)
        self.warner = _Warner()
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="zalo-giam-sat")
        self._closed = False
        # --- trạng thái CHỈ luồng ghi đụng tới
        self._directory: Optional[str] = None
        self._ledger: Optional[MonitorLedger] = None
        self._ledger_error_at: Optional[float] = None
        self._scanned: Dict[str, dict] = {}
        self._revision = 0                          # tăng mỗi lần _nq đổi
        self._compute_key: Optional[tuple] = None  # (cfg, phien) của lần tính tập gần nhất
        self._effective_written: Optional[Tuple[FrozenSet[str], FrozenSet[str]]] = None   # bản hieu-luc.json đang trên đĩa (mình ghi / đọc lúc nạp)
        self._effective_old_only: FrozenSet[str] = frozenset()   # chi_giam_sat của hieu-luc.json lúc nạp — chỉ dùng khi nhom-quet hỏng
        self._text_purged_at: Optional[float] = None
        # --- luồng ghi công bố, luồng khác chỉ đọc (gán nguyên tử)
        self._cfg: Optional[MonitorConfig] = None
        self._scanned_broken = False
        self._monitored: FrozenSet[str] = frozenset()
        self._monitor_only: FrozenSet[str] = frozenset()
        # --- lịch quét + hàng đợi (vòng sự kiện và luồng ghi), dưới khoá
        self._lock = threading.Lock()
        self._scan_pending: Set[str] = set()
        self._scanned_at: Optional[float] = None
        self._scan_error_at: Optional[float] = None
        self._scanning = False
        self._write_pending = 0
        self._write_dropped = 0
        self._suspect_absent: Optional[FrozenSet[str]] = None   # nhóm vắng đột ngột ở lượt toàn bộ trước (chưa đánh roi_nhom) — chỉ quet đụng tới

    @classmethod
    def from_environment(cls, routes: Mapping[str, str]) -> Optional["GroupMonitor"]:
        """Dựng cho adapter (cấu hình theo ``ZALO_GIAM_SAT_FILE`` / ``<plugin>/group-monitor.json``) và chờ lần nạp đầu (≤ FIRST_LOAD_WAIT_S) để tập
        hiệu lực của lần chạy trước có ngay. Thiếu tệp cấu hình KHÔNG trả None: không giám sát nhóm nào cho tới khi
        tệp xuất hiện. None chỉ khi không dựng được: ``routes`` không phải mapping, hoặc không tạo được luồng ghi — adapter chạy như không
        có giám sát (lớp chặn của sidecar vẫn đọc hieu-luc.json)."""
        try:
            g = cls(routes)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Zalo-user: giám sát: không dựng được (%s) — chạy không giám sát", exc)
            return None
        try:
            g._pool.submit(g._load).result(timeout=FIRST_LOAD_WAIT_S)
        except concurrent.futures.TimeoutError:
            logger.warning("Zalo-user: giám sát: nạp lần đầu quá %.0f giây — tiếp tục nạp nền", FIRST_LOAD_WAIT_S)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Zalo-user: giám sát: nạp lần đầu lỗi (%s)", exc)
        return g

    # ------------------------------------------------------------------ đọc từ luồng nào cũng được (không I/O)

    def sets(self) -> Tuple[FrozenSet[str], FrozenSet[str]]:
        """``(giam_sat, chi_giam_sat)`` đang công bố."""
        return self._monitored, self._monitor_only

    def blocks_send(self, chat_id: str) -> bool:
        """True = nhóm CHỈ giám sát (không route) → adapter từ chối mọi đường gửi. Không I/O, không ném."""
        try:
            return isinstance(chat_id, (str, int)) and str(chat_id).strip() in self._monitor_only
        except Exception:  # noqa: BLE001
            return False

    def _full_scan_due(self, now_s: float) -> bool:   # gọi trong self._khoa
        if self._cfg is None:
            return False
        if self._scanned_broken or self._scanned_at is None or now_s < self._scanned_at:
            return True
        return now_s - self._scanned_at >= self._cfg.scan_interval_hours * 3600

    def scan_due(self, now_s: float) -> bool:
        """True khi nên gọi ``quet``: đã có cấu hình, không đang quét, không trong thời gian chờ sau lượt hỏng, và (chưa quét lần nào / quá
        ``chu_ky_quet_gio`` / nhom-quet hỏng / có nhóm hẹn quét). ``now_s`` = ``time.time()``."""
        with self._lock:
            if self._scanning or self._cfg is None or self._closed:
                return False
            if self._scan_error_at is not None and 0 <= now_s - self._scan_error_at < SCAN_RETRY_AFTER_ERROR_S:
                return False
            return self._full_scan_due(now_s) or bool(self._scan_pending)

    def pending_scan_groups(self, now_s: float) -> Optional[List[str]]:
        """Đối số ``chi`` cho ``quet``: None = quét toàn bộ (đến hạn chu kỳ / chưa quét lần nào / nhom-quet hỏng); ngược lại danh sách
        nhóm hẹn quét (sự kiện của nhóm chưa có trong nhom-quet). Adapter: ``if gs.scan_due(t): await gs.quet(goi, sid, gs.pending_scan_groups(t))``."""
        with self._lock:
            return None if self._full_scan_due(now_s) else sorted(self._scan_pending)

    # ------------------------------------------------------------------ đẩy việc vào luồng ghi (không chặn, không ném)

    def _enqueue(self, fn: Callable[..., Any], *a: Any) -> bool:
        with self._lock:
            if self._write_pending >= WRITE_QUEUE_MAX:
                self._write_dropped += 1
                dropped = self._write_dropped
            else:
                self._write_pending += 1
                dropped = 0
        if dropped:
            self.warner.warn("day", f"hàng đợi ghi sổ đầy ({WRITE_QUEUE_MAX} việc) — đã bỏ {dropped} việc")
            return False
        try:
            fut = self._pool.submit(fn, *a)
        except Exception:  # noqa: BLE001 — pool đã đóng
            with self._lock:
                self._write_pending -= 1
            return False
        fut.add_done_callback(self._job_done)
        return True

    def _job_done(self, _f: Any) -> None:
        with self._lock:
            self._write_pending -= 1

    def _schedule_scan(self, gids: Iterable[str]) -> None:
        """Thêm nhóm vào hàng hẹn quét (tập: không trùng; trần SCAN_QUEUE_MAX). Gọi từ luồng nào cũng được, KHÔNG giữ self._khoa."""
        dropped = 0
        with self._lock:
            for gid in gids:
                if gid in self._scan_pending:
                    continue
                if len(self._scan_pending) >= SCAN_QUEUE_MAX:
                    dropped += 1
                else:
                    self._scan_pending.add(gid)
        if dropped:
            self.warner.warn("hen-day", f"hàng hẹn quét đầy ({SCAN_QUEUE_MAX} nhóm) — bỏ {dropped} hẹn, lượt quét toàn bộ sẽ phủ")

    def receive_message(self, m: dict) -> None:
        """Tin của sidecar → hàng đợi ghi. Bỏ DM ngay; tư cách thành viên tập giám sát kiểm TRONG luồng ghi."""
        try:
            if isinstance(m, dict) and m.get("chat_type") == "group":
                self._enqueue(self._job_message, dict(m))
        except Exception:  # noqa: BLE001 — đường nhận tin không bao giờ hỏng vì giám sát
            pass

    def receive_event(self, ev: dict) -> None:
        """``group_event`` của sidecar → hàng đợi ghi. Nhóm chưa có trong nhom-quet (hoặc đã rời) → không ghi, hẹn quét nhóm đó."""
        try:
            if isinstance(ev, dict):
                self._enqueue(self._job_event, dict(ev))
        except Exception:  # noqa: BLE001
            pass

    def update_routes(self, routes: Any) -> None:
        """Route trên đĩa đổi (trợ lý điều phối gắn / gỡ trợ lý cho một nhóm) mà gateway chưa restart → cập nhật ``{chat_id: profile}`` để nhịp
        ``tick`` sau tính lại tập (nhóm vừa có route thôi là "chỉ giám sát", cổng chặn mở; route bị gỡ → lại chặn). Đẩy vào luồng ghi (một
        luồng đụng ``_routes``). ``routes`` không phải mapping (None = chưa đọc được route) → bỏ qua, giữ route đang có. Không ném."""
        if not isinstance(routes, Mapping):
            return
        try:
            new_routes = {str(k): str(v) for k, v in routes.items()}
        except Exception:  # noqa: BLE001
            return

        def apply_routes() -> None:
            if new_routes != self._routes:
                self._routes = new_routes
                self._revision += 1
        try:
            self._enqueue(apply_routes)
        except Exception:  # noqa: BLE001
            pass

    def tick(self, now_s: float) -> None:
        """Việc định kỳ (đẩy vào luồng ghi): nạp lại cấu hình, tính lại tập, ghi hieu-luc.json khi đổi / bị xoá, thử cắt lại WAL nếu lần
        trước bận, MỖI nhịp xoá dòng của nhóm ``loai_tru`` và nhóm route sang profile trong ``loai_tru_profile`` (chỉ ghi khi còn dòng), mỗi
        ngày một lần xoá chữ tin cũ hơn ``giu_ngay``. Chưa có tệp sổ thì không dọn gì (không tạo sổ rỗng). ``now_s`` = time.time()."""
        try:
            self._enqueue(self._job_tick, float(now_s))
        except Exception:  # noqa: BLE001
            pass

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """Chờ mọi việc đã đẩy vào luồng ghi chạy xong (test, tắt máy)."""
        try:
            self._pool.submit(lambda: None).result(timeout=timeout)
            return True
        except Exception:  # noqa: BLE001
            return False

    def close(self, timeout: float = 10.0) -> None:
        """Chạy nốt việc trên hàng đợi (chờ tối đa ``timeout``), đóng sổ, dừng luồng ghi. Gọi nhiều lần được. Quá ``timeout`` thì trả về
        luôn (adapter gọi lúc disconnect — Hermes chỉ cho 5 giây): việc ghi còn trên hàng và lệnh đóng sổ xếp sau chúng chạy nốt ở nền, mất
        nếu tiến trình thoát trước — WARNING ghi số việc còn."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._pool.submit(self._close_ledger).result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            with self._lock:
                remaining = self._write_pending
            logger.warning("Zalo-user: giám sát: đóng sổ quá %.1f giây — %d việc ghi còn trên hàng đợi chạy nốt ở nền (mất nếu tiến trình "
                           "thoát trước)", timeout, remaining)
        except Exception:  # noqa: BLE001
            pass
        self._pool.shutdown(wait=False)

    # ------------------------------------------------------------------ việc trong luồng ghi

    def _load(self) -> None:
        try:
            self._compute_sets()
        except Exception as exc:  # noqa: BLE001
            self.warner.warn("nap", f"nạp tập giám sát lỗi ({exc})")

    def _close_ledger(self) -> None:
        if self._ledger is not None:
            try:
                self._ledger.close()
            except Exception:  # noqa: BLE001
                pass
            self._ledger = None

    def _switch_directory(self, directory: str) -> None:
        """Cấu hình (mới nạp / đổi) trỏ tới thư mục dữ liệu khác: đóng sổ cũ, nạp nhom-quet.json + hieu-luc.json của thư mục mới."""
        self._close_ledger()
        self._directory, self._ledger_error_at, self._text_purged_at = directory, None, None
        scanned, status = _read_scanned(directory)
        effective, effective_status = _read_effective(directory)
        self._effective_written = effective if effective_status == "tot" else None
        self._effective_old_only = effective[1] if effective else frozenset()
        has_block = effective_status == "hong" or (effective is not None and bool(effective[0] or effective[1]))
        broken = status == "hong" or (status == "thieu" and has_block)
        self._scanned, self._scanned_broken = ({} if broken else scanned), broken
        self._revision += 1
        if broken:
            why = "hỏng" if status == "hong" else "thiếu (mà hieu-luc.json còn danh sách)"
            self.warner.warn("nq-hong", f"{Path(directory) / SCANNED_FILE_NAME} {why} — chưa giám sát nhóm nào, giữ hieu-luc.json; lượt quét "
                                         f"toàn bộ sẽ dựng lại (bản hỏng → {SCANNED_FILE_NAME}.hong-<ms>)")

    def _compute_sets(self) -> FrozenSet[str]:
        """Nạp lại cấu hình (một lệnh stat), tính lại tập khi cấu hình / nhom-quet đổi, ghi hieu-luc.json khi tập khác bản trên đĩa. Trả
        tập giam_sat hiện hành. Chỉ gọi trong luồng ghi."""
        cfg = self._source.refresh()
        self._cfg = cfg
        if cfg is None:   # không cấu hình = không giám sát nhóm nào; KHÔNG đụng tệp / sổ
            self._monitored, self._monitor_only, self._compute_key = frozenset(), frozenset(), None
            return self._monitored
        if cfg.directory != self._directory:
            self._switch_directory(cfg.directory)
        if self._compute_key is not None and self._compute_key[0] is cfg and self._compute_key[1] == self._revision:
            return self._monitored
        if self._scanned_broken:
            self._monitored = frozenset()
            self._monitor_only = frozenset(m for m in self._effective_old_only if m not in self._routes)
            self._compute_key = (cfg, self._revision)
            return self._monitored
        monitored, monitor_only = effective_sets(self._scanned, self._routes, cfg)
        self._monitored, self._monitor_only = monitored, monitor_only
        if self._effective_written != (monitored, monitor_only):
            try:
                write_effective(cfg.directory, monitored, monitor_only, int(self.clock() * 1000))
                self._effective_written = (monitored, monitor_only)
            except Exception as exc:  # noqa: BLE001 — để _compute_key trống: lần sau thử lại
                self.warner.warn("ghi-hl", f"không ghi được {EFFECTIVE_FILE_NAME} ({exc}) — sidecar giữ danh sách cũ, sẽ thử lại")
                return monitored
        self._compute_key = (cfg, self._revision)
        return monitored

    def _open_ledger(self) -> Optional[MonitorLedger]:
        if self._ledger is not None:
            return self._ledger
        if self._directory is None:
            return None
        now = time.monotonic()
        if self._ledger_error_at is not None and now - self._ledger_error_at < WARN_EVERY_S:
            return None
        ledger_path = os.path.join(self._directory, LEDGER_FILE_NAME)
        try:
            self._ledger = self._ledger_factory(ledger_path)
            self._ledger_error_at = None
        except Exception as exc:  # noqa: BLE001
            self._ledger_error_at = now
            self.warner.warn("mo-so", f"không mở được sổ giám sát {ledger_path} ({exc}) — bỏ ghi, thử lại sau 10 phút")
        return self._ledger

    def _ledger_for_cleanup(self) -> Optional[MonitorLedger]:
        """Sổ cho việc DỌN của tick (xoá nhóm loại trừ, xoá chữ cũ): chưa có tệp sổ thì không có gì để dọn → None, không tạo sổ rỗng."""
        if self._ledger is None and (self._directory is None or not os.path.exists(os.path.join(self._directory, LEDGER_FILE_NAME))):
            return None
        return self._open_ledger()

    def _job_message(self, m: dict) -> None:
        try:
            if m.get("chat_type") != "group" or str(m.get("chat_id") or "").strip() not in self._compute_sets():
                return
            ledger = self._open_ledger()
            if ledger is not None:
                ledger.record_message(m)
        except Exception as exc:  # noqa: BLE001
            self.warner.warn("ghi-tin", f"ghi tin vào sổ lỗi ({exc}) — bỏ tin này")

    def _job_event(self, ev: dict) -> None:
        try:
            gid = str(ev.get("group_id") or "").strip()
            if not _GROUP_ID_RE.fullmatch(gid):
                return
            monitored = self._compute_sets()
            if self._cfg is None:
                return
            entry = self._scanned.get(gid)
            if (not isinstance(entry, dict) or entry.get("roi_nhom")
                    or (entry.get("loi") and not isinstance(entry.get("so_thanh_vien"), int))):
                # nhóm lạ / vừa quay lại / dòng cụt (lần đọc trước lỗi, chưa có số thành viên): hẹn quét nhóm đó (adapter đọc qua
                # scan_due / pending_scan_groups)
                self._schedule_scan([gid])
                return
            if gid not in monitored or ev.get("loai") not in LOGGED_EVENT_TYPES:
                return
            ledger = self._open_ledger()
            if ledger is not None:
                ledger.record_event(ev)
        except Exception as exc:  # noqa: BLE001
            self.warner.warn("ghi-su-kien", f"ghi sự kiện nhóm lỗi ({exc}) — bỏ sự kiện này")

    def _job_tick(self, now_s: float) -> None:
        try:
            self._compute_sets()
            cfg = self._cfg
            if cfg is None:   # thiếu cấu hình: KHÔNG xoá gì (xoá tệp lúc triển khai chỉ là khoảng "không giám sát")
                return
            if not self._scanned_broken and self._effective_written is not None and not (Path(cfg.directory) / EFFECTIVE_FILE_NAME).exists():
                self._effective_written, self._compute_key = None, None   # hieu-luc.json bị xoá → ghi lại
                self._compute_sets()
            ledger = self._ledger_for_cleanup()
            if ledger is None:   # chưa có sổ: không có gì để dọn (không tạo sổ rỗng)
                return
            ledger.truncate_wal_if_pending()   # lần cắt WAL trước bị bận (có kết nối đọc) → thử lại: chữ đã xoá không được nằm lâu trong -wal
            # Loại trừ là xoá (thiết kế §6.2, tiêu chí thất bại 1 §2) — MỖI nhịp, không nhớ "đã xoá": nhóm bỏ khỏi loai_tru rồi thêm lại trong
            # cùng một nhịp, hay nhóm đã ghi rồi chuyển route sang profile trong loai_tru_profile, đều bị xoá. Rẻ: mỗi bảng một lệnh đọc theo
            # chỉ mục group_id; không còn dòng nào thì không ghi.
            out_of_scope = {g for g, prof in self._routes.items() if prof in cfg.excluded_profiles}
            for gid in sorted(ledger.groups_with_data(set(cfg.excluded) | out_of_scope)):
                n = ledger.delete_group(gid)
                detail = getattr(ledger, "last_delete_counts", None) or {}
                logger.info("Zalo-user: giám sát: nhóm %s %s, đã xoá %d tin (%s)", gid,
                            "đã loại trừ" if gid in cfg.excluded else "route sang profile ngoài phạm vi (loai_tru_profile)", n,
                            ", ".join(f"{k} {v}" for k, v in detail.items()))
            if self._text_purged_at is None or now_s < self._text_purged_at or now_s - self._text_purged_at >= ONE_DAY_S:
                n = ledger.delete_old_text(int((now_s - cfg.retention_days * ONE_DAY_S) * 1000))
                self._text_purged_at = now_s
                if n:
                    logger.info("Zalo-user: giám sát: xoá chữ %d tin cũ hơn %d ngày (giữ siêu dữ liệu)", n, cfg.retention_days)
        except Exception as exc:  # noqa: BLE001
            self.warner.warn("tick", f"việc định kỳ lỗi ({exc})")

    def _snapshot(self) -> Optional[tuple]:
        self._compute_sets()
        if self._cfg is None or self._directory is None:
            return None
        return self._cfg, self._directory, copy.deepcopy(self._scanned), self._scanned_broken

    def _known_names(self, uids: List[str]) -> Dict[str, str]:
        ledger = self._open_ledger()
        return ledger.known_names(uids) if ledger is not None else {}

    def _safe_merge(self, old: Mapping[str, dict], rows: List[dict], at: int, full: bool) -> Optional[Dict[str, dict]]:
        """merge_scan có bọc: lượt quét một phần chỉ gộp các nhóm của lượt (gop đánh roi_nhom mọi nhóm vắng); dòng sửa tay sai kiểu
        (ten_cu không phải mảng → TypeError) → đưa về mảng rồi gộp lại; vẫn hỏng → None (người gọi bỏ ghi)."""
        def run(c: Mapping[str, dict]) -> Dict[str, dict]:
            if full:
                return merge_scan(c, rows, at)
            scan_ids = {r.get("id") for r in rows}
            out = {k: copy.deepcopy(v) for k, v in c.items()}
            out.update(merge_scan({k: v for k, v in c.items() if k in scan_ids}, rows, at))
            return out
        try:
            return run(old)
        except Exception as exc:  # noqa: BLE001
            self.warner.warn("gop", f"{SCANNED_FILE_NAME} có dòng sai kiểu ({type(exc).__name__}: {exc}) — đưa ten_cu về mảng rồi gộp lại")
        try:
            return run(_sanitize_scanned(old))
        except Exception as exc:  # noqa: BLE001
            self.warner.warn("gop2", f"không gộp được lượt quét vào {SCANNED_FILE_NAME} ({type(exc).__name__}: {exc}) — giữ tệp cũ, bỏ lượt này")
            return None

    def _commit_scan(self, directory: str, rows: List[dict], ids: List[str], at: int, full: bool,
                   members_by_group: Dict[str, Tuple[List[dict], bool]], mark_left: bool = True) -> Optional[Dict[str, int]]:
        """Phần ghi của lượt quét (luồng ghi): gộp vào nhom-quet.json, ghi tệp, tính lại tập (+ hieu-luc.json), lượt quét + thành viên vào
        sổ. ``mark_left`` False (lượt toàn bộ nghi list_groups trả thiếu — ``_check_absence``): nhóm vắng KHÔNG bị đánh roi_nhom ở lượt này. None =
        bỏ lượt (đã cảnh báo)."""
        self._compute_sets()
        cfg = self._cfg
        if cfg is None or self._directory != directory:
            self.warner.warn("quet-doi", "cấu hình bị xoá / đổi thư mục giữa lượt quét — bỏ kết quả lượt này")
            return None
        broken = self._scanned_broken
        if broken and not full:
            return None
        if broken:
            # dựng lại từ {}: dòng thiếu số thành viên (group_info_batch lỗi / trả thiếu) không có giá trị cũ nào để giữ → tập co lại →
            # hieu-luc.json rỗng hơn → gỡ chặn của sidecar. Chỉ dựng lại khi MỌI nhóm của lượt đọc được số thành viên.
            missing = [r.get("id") for r in rows if not isinstance(r.get("so_thanh_vien"), int)]
            if missing or not rows:
                self.warner.warn("nq-hong-thieu", f"{SCANNED_FILE_NAME} hỏng mà lượt quét toàn bộ thiếu số thành viên của {len(missing)} nhóm — "
                                                   "chưa dựng lại (giữ tệp hỏng + hieu-luc.json), thử lại lượt sau")
                return None
        old = {} if broken else self._scanned
        merged_scan = self._safe_merge(old, rows, at, full and mark_left)
        if merged_scan is None:
            return None
        p = Path(directory) / SCANNED_FILE_NAME
        try:
            if broken and p.exists():   # giữ bản hỏng nguyên trạng cho người sửa (lan_dau, ten_cu…) trước khi dựng lại
                os.replace(p, p.with_name(f"{SCANNED_FILE_NAME}.hong-{at}"))
            write_scanned_groups(directory, merged_scan)
        except Exception as exc:  # noqa: BLE001
            self.warner.warn("ghi-nq", f"không ghi được {p} ({exc}) — giữ tệp cũ, bỏ lượt này")
            return None
        if broken:
            logger.warning("Zalo-user: giám sát: đã dựng lại %s từ lượt quét toàn bộ (bản hỏng: %s.hong-%d)", p, SCANNED_FILE_NAME, at)
        self._scanned, self._scanned_broken = merged_scan, False
        self._revision += 1
        summary = {"so_nhom": len(ids), "moi": sum(1 for g in ids if g not in old),
               "roi": sum(1 for g, d in merged_scan.items() if d.get("roi_nhom") and not (old.get(g) or {}).get("roi_nhom")) if full and mark_left else 0,
               "loi": sum(1 for r in rows if r.get("loi"))}
        monitored = self._compute_sets()
        ledger = self._open_ledger()
        if ledger is not None:
            # lượt quét chỉ ghi nhóm trong phạm vi: nhóm loai_tru (loại trừ là xoá) và nhóm của profile ngoài phạm vi không vào sổ
            out_of_scope = {g for g, prof in self._routes.items() if prof in cfg.excluded_profiles}
            ledger.record_scan([merged_scan[g] for g in ids if g in merged_scan and g not in cfg.excluded and g not in out_of_scope], at)
            for gid, (members, complete) in members_by_group.items():
                if gid in monitored:
                    ledger.update_members(gid, members, at, complete=complete)
        logger.info("Zalo-user: giám sát: quét %s xong %d nhóm (mới %d, rời %d, lỗi %d) — giám sát %d nhóm, chỉ giám sát %d",
                    "toàn bộ" if full else "một phần", summary["so_nhom"], summary["moi"], summary["roi"], summary["loi"], len(monitored), len(self._monitor_only))
        return summary

    # ------------------------------------------------------------------ lượt quét (vòng sự kiện)

    @staticmethod
    async def _call(call: Callable[[dict], Awaitable[dict]], req: dict) -> dict:
        try:
            r = await call(req)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return r if isinstance(r, dict) else {"ok": False, "error": f"trả lời lạ ({type(r).__name__})"}

    @staticmethod
    def _group_row(gid: str, g: Mapping[str, Any], self_id: str) -> Tuple[dict, List[str], Set[str]]:
        """``(dòng nhom-quet, uid thành viên, uid quản trị)`` từ một nhóm của ``group_info_batch``. Dòng có khoá như tomTatNhom. Giá trị
        "không biết" của sidecar (tên "", số 0, người lập "") KHÔNG đưa vào dòng — merge_scan chỉ đụng khoá có mặt, giá trị đã lưu giữ."""
        def clean_id(x: Any) -> str:
            return str(x).strip() if isinstance(x, (str, int)) and not isinstance(x, bool) and _GROUP_ID_RE.fullmatch(str(x).strip()) else ""
        admins = [m for m in map(clean_id, g.get("quan_tri") or []) if m]
        creator = clean_id(g.get("nguoi_lap"))
        row: Dict[str, Any] = {"id": gid, "la_truong": bool(self_id) and creator == self_id, "la_pho": bool(self_id) and self_id in admins,
                               "so_quan_tri": len(admins), "cho_duyet": None}
        name = g.get("ten")
        if isinstance(name, str) and name.strip():
            row["ten"] = name
        member_count = _int_or_none(g.get("so_thanh_vien"))
        if member_count is not None and member_count > 0:
            row["so_thanh_vien"] = member_count
        if creator:
            row["nguoi_lap"] = creator
        uids = list(dict.fromkeys(m for m in map(clean_id, g.get("thanh_vien") or []) if m))
        return row, uids, set(admins)

    def _check_absence(self, old: Mapping[str, dict], ids: List[str]) -> bool:
        """Lượt toàn bộ: nhóm đã biết (chưa rời) mà vắng khỏi ``list_groups``. Vắng ĐỘT NGỘT (≥ SUDDEN_ABSENCE_MIN nhóm VÀ hơn nửa số
        nhóm đã biết — nghi Zalo / sidecar trả danh sách thiếu): lần đầu GIỮ — lượt này không đánh roi_nhom (tập ghi sổ không co), WARNING,
        quét toàn bộ lại sau back-off; lượt toàn bộ KẾ TIẾP vẫn vắng một tập con của chính các nhóm đó → nhận là đã rời thật. Vắng ít, hoặc
        các nhóm đã quay lại → bỏ nghi. True = lượt này giữ (không đánh roi_nhom). Chỉ ``quet`` gọi (một lượt một lúc)."""
        known = {g for g, d in old.items() if isinstance(d, dict) and not d.get("roi_nhom")}
        absent = known - set(ids)
        if len(absent) < SUDDEN_ABSENCE_MIN or len(absent) * 2 <= len(known):
            self._suspect_absent = None
            return False
        if self._suspect_absent is not None and absent <= self._suspect_absent:
            self._suspect_absent = None
            logger.warning("Zalo-user: giám sát: lượt quét toàn bộ thứ hai vẫn vắng %d / %d nhóm đã biết — nhận là đã rời nhóm", len(absent), len(known))
            return False
        self._suspect_absent = frozenset(absent)
        self.warner.warn("quet-vang", f"list_groups vắng {len(absent)} / {len(known)} nhóm đã biết (nghi trả thiếu) — lượt này chưa đánh dấu rời "
                                       f"nhóm, quét toàn bộ lại sau {SCAN_RETRY_AFTER_ERROR_S:.0f} giây để xác nhận")
        return True

    async def scan(self, call: Callable[[dict], Awaitable[dict]], self_id: str, only: Optional[List[str]] = None) -> dict:
        """Một lượt quét: ``list_groups`` (chi None) → ``group_info_batch`` lô ``lo_quet`` (≤ 50) → với nhóm thuộc tập giám sát:
        ``pending_members`` (chỉ nhóm tài khoản là phó / trưởng), ``group_members`` cho uid chưa biết tên (lô ≤ 50) → ghi (luồng ghi).
        ``goi`` = hàm gửi lệnh tới sidecar của gateway (hàng đợi giãn cách sẵn có); ``self_id`` = mã tài khoản (la_pho / la_truong).
        ``chi`` = chỉ quét các nhóm này (không gọi list_groups, không đánh roi_nhom nhóm khác). Lỗi từng nhóm ghi vào ``loi`` của dòng đó,
        lượt không dừng; lỗi cả lượt chỉ cảnh báo + chờ SCAN_RETRY_AFTER_ERROR_S. Không bao giờ ném (trừ huỷ). Trả ``{so_nhom, moi, roi, loi}``.
        ``luc`` (ms) gán MỘT lần cho cả lượt. Một lượt một lúc (gọi chồng → trả ngay, không làm gì)."""
        summary = {"so_nhom": 0, "moi": 0, "roi": 0, "loi": 0}
        with self._lock:
            if self._scanning or self._closed:
                return summary
            self._scanning = True
            pending_at_start = set(self._scan_pending)
        outcome = "bo"   # "xong" | "mot_phan" (ghi được, có nhóm đọc lỗi) | "giu" (ghi được, nghi list thiếu) | "loi" | "bo"
        full = only is None
        hold_absent = False   # lượt toàn bộ nghi list_groups trả thiếu → không đánh roi_nhom nhóm vắng (_check_absence)
        read_ok: Set[str] = set()     # nhóm đọc được thông tin ở lượt này
        retry: Set[str] = set()    # nhóm đọc lỗi cần hẹn quét lại (sau back-off)
        try:
            loop = asyncio.get_running_loop()
            snapshot = await loop.run_in_executor(self._pool, self._snapshot)
            if snapshot is None:
                return summary
            cfg, directory, old, broken = snapshot
            if broken:
                full = True   # nhom-quet hỏng: chỉ lượt toàn bộ mới dựng lại được
            at = int(self.clock() * 1000)
            sid = str(self_id or "").strip()
            batch = max(1, min(cfg.scan_batch, READ_BATCH_MAX))
            if full:
                r = await self._call(call, {"op": "list_groups"})
                ids = list(dict.fromkeys(str(x) for x in (r.get("ids") or []) if isinstance(x, (str, int)) and _GROUP_ID_RE.fullmatch(str(x))))
                if not r.get("ok"):
                    self.warner.warn("quet-list", f"list_groups lỗi ({_describe_error(r)}) — bỏ lượt quét, thử lại sau {SCAN_RETRY_AFTER_ERROR_S:.0f} giây")
                    summary["loi"], outcome = 1, "loi"
                    return summary
                if not ids and (broken or any(isinstance(d, dict) and not d.get("roi_nhom") for d in old.values())):
                    self.warner.warn("quet-rong", "list_groups trả RỖNG trong khi đã biết nhóm đang ở — coi là lỗi, không đánh dấu rời nhóm")
                    summary["loi"], outcome = 1, "loi"
                    return summary
                if not broken:
                    hold_absent = self._check_absence(old, ids)
            else:
                ids = list(dict.fromkeys(str(x).strip() for x in (only or []) if isinstance(x, (str, int)) and _GROUP_ID_RE.fullmatch(str(x).strip())))
            rows: Dict[str, dict] = {}
            uids_by_group: Dict[str, List[str]] = {}
            admins_by_group: Dict[str, Set[str]] = {}
            read_failed: Set[str] = set()
            for i in range(0, len(ids), batch):
                chunk_ids = ids[i:i + batch]
                r = await self._call(call, {"op": "group_info_batch", "ids": chunk_ids})
                groups_info = r.get("groups") if r.get("ok") and isinstance(r.get("groups"), dict) else {}
                for gid in chunk_ids:
                    g = groups_info.get(gid)
                    if isinstance(g, dict):
                        rows[gid], uids_by_group[gid], admins_by_group[gid] = self._group_row(gid, g, sid)
                        continue
                    read_failed.add(gid)
                    if full:   # quét toàn bộ: nhóm vẫn nằm trong list_groups → dòng có loi (gop giữ giá trị đã lưu). Quét một
                        # phần: KHÔNG ghi gì cho nhóm đọc lỗi (dòng cụt sẽ chặn hẹn quét theo sự kiện) — nhóm ở lại hàng hẹn
                        rows[gid] = {"id": gid, "loi": f"group_info_batch: {_describe_error(r) if not r.get('ok') else 'không có trong kết quả'}"}
            read_ok = set(uids_by_group)
            if ids and not read_ok:   # không lô nào trả dữ liệu (sidecar rớt sau list_groups): lượt hỏng, không ghi, chờ back-off
                self.warner.warn("quet-info", f"group_info_batch không trả dữ liệu cho nhóm nào ({len(ids)} nhóm) — bỏ lượt quét, "
                                               f"thử lại sau {SCAN_RETRY_AFTER_ERROR_S:.0f} giây")
                summary["loi"], outcome = len(ids), "loi"
                if not full:
                    retry = set(read_failed)   # quét một phần: nhóm đọc lỗi (kể cả chi do người gọi đưa) ở lại hàng hẹn
                return summary
            ids = [g for g in ids if g in rows]
            preview = self._safe_merge({} if broken else old, list(rows.values()), at, full and not hold_absent)
            expected = effective_sets(preview, self._routes, cfg)[0] if preview is not None else frozenset()
            readable = [g for g in ids if g in expected and g in uids_by_group]
            for gid in readable:   # người chờ duyệt: chỉ trả được khi tài khoản là phó / trưởng nhóm
                row = rows[gid]
                if not (row.get("la_pho") or row.get("la_truong")):
                    continue
                r = await self._call(call, {"op": "pending_members", "thread_id": gid})
                if r.get("ok") and isinstance(r.get("users"), list):
                    row["cho_duyet"] = len(r["users"])
                else:
                    row["loi"] = _join_errors(row.get("loi"), f"pending_members: {_describe_error(r)}")
            all_uids = sorted({u for g in readable for u in uids_by_group[g]})
            names = await loop.run_in_executor(self._pool, self._known_names, all_uids) if all_uids else {}
            unknown_uids = [u for u in all_uids if not names.get(u)]
            for i in range(0, len(unknown_uids), READ_BATCH_MAX):   # tên: chỉ uid chưa biết, lô ≤ 50
                chunk_uids = unknown_uids[i:i + READ_BATCH_MAX]
                r = await self._call(call, {"op": "group_members", "ids": chunk_uids})
                if r.get("ok") and isinstance(r.get("profiles"), dict):
                    for uid, p in r["profiles"].items():
                        if isinstance(p, dict) and isinstance(p.get("ten"), str) and p["ten"].strip():
                            names[str(uid)] = p["ten"].strip()
                else:
                    error, in_chunk = f"group_members: {_describe_error(r)}", set(chunk_uids)
                    for gid in readable:
                        if in_chunk.intersection(uids_by_group[gid]):
                            rows[gid]["loi"] = _join_errors(rows[gid].get("loi"), error)
            members_by_group: Dict[str, Tuple[List[dict], bool]] = {}
            for gid in readable:
                row, uids, admins = rows[gid], uids_by_group[gid], admins_by_group[gid]
                creator, member_count = row.get("nguoi_lap"), row.get("so_thanh_vien")
                members = [{"uid": u, "ten": names.get(u), "vai_tro": "truong" if u == creator else ("pho" if u in admins else "thanh_vien")}
                      for u in uids]
                members_by_group[gid] = (members, isinstance(member_count, int) and len(uids) >= member_count)   # danh sách đủ mới được đánh dấu người ra
            committed = await loop.run_in_executor(self._pool, self._commit_scan, directory, list(rows.values()), ids, at, full, members_by_group,
                                             not hold_absent)
            if committed is None:
                summary["loi"] += 1
                outcome = "loi"
                return summary
            summary.update(committed)
            if full:   # nhóm đọc lỗi mà chưa có số thành viên đã lưu (nhóm mới) → chưa giám sát được → hẹn quét lại riêng
                retry = {g for g in read_failed if not isinstance(((preview or {}).get(g) or {}).get("so_thanh_vien"), int)}
            else:
                retry = set(read_failed)
                summary["loi"] += len(read_failed)
            outcome = "giu" if hold_absent else ("mot_phan" if read_failed else "xong")
            return summary
        except Exception as exc:  # noqa: BLE001 — lượt quét không bao giờ làm hỏng adapter
            self.warner.warn("quet", f"lượt quét lỗi ({type(exc).__name__}: {exc}) — bỏ lượt này")
            summary["loi"] += 1
            outcome = "loi"
            return summary
        finally:
            now = self.clock()
            with self._lock:
                self._scanning = False
                if outcome in ("xong", "mot_phan"):
                    if full:
                        self._scanned_at = now
                        self._scan_pending -= pending_at_start
                    else:
                        self._scan_pending -= read_ok   # chỉ bỏ hẹn của nhóm đã đọc được; nhóm đọc lỗi ở lại
                    # có nhóm đọc lỗi → lần thử lại (riêng các nhóm đó) chờ back-off, không quét dồn mỗi vòng
                    self._scan_error_at = None if outcome == "xong" else now
                elif outcome == "giu":   # nghi list thiếu: lượt toàn bộ đến hạn lại ngay khi hết back-off (xác nhận), hẹn giữ nguyên
                    self._scanned_at, self._scan_error_at = None, now
                elif outcome == "loi":
                    self._scan_error_at = now   # hẹn giữ nguyên; lượt toàn bộ chưa đặt _scanned_at → hết back-off thì quét toàn bộ lại
            if retry:
                self._schedule_scan(sorted(retry))


# --------------------------------------------------------------------------- lớp chặn cho tiến trình gửi một lần


_from_files_lock = threading.Lock()
_from_files_state: Dict[str, Any] = {"source": None, "signature": None, "cfg": None, "monitor_only": frozenset()}


def is_monitor_only_from_files(chat_id: str, routes: Mapping[str, str]) -> bool:
    """Lớp chặn Python cho tiến trình gửi một lần (``hermes send``): True iff ``chat_id`` là nhóm CHỈ giám sát.

    Tự tính tập từ ``group-monitor.json`` (hoặc tên cũ ``giam-sat.json``) + ``nhom-quet.json`` + ``routes`` của tiến trình
    (``effective_sets``) — KHÔNG đọc ``hieu-luc.json`` (sidecar đọc tệp đó; hai lớp chặn có nguồn độc lập, một tệp hỏng không mở được cả hai
    — R10). Thiếu / không đọc được đầu vào nào → False: ``routes`` không phải mapping (người gọi chỉ truyền bản route ĐÃ NẠP ĐƯỢC — một
    ``{}`` do nạp lỗi sẽ chặn cả nhóm có route), thiếu cấu hình, nhom-quet.json thiếu / hỏng. Nhớ kết quả theo chữ ký tệp (mtime, cỡ, inode,
    ctime) + route: mỗi lần gửi chỉ tốn hai lệnh stat."""
    try:
        if not isinstance(routes, Mapping):
            return False
        with _from_files_lock:
            source = _from_files_state["source"]
            if source is None:
                source = _from_files_state["source"] = GroupMonitorSource()
            cfg = source.refresh()
            if cfg is None:
                return False
            p = Path(cfg.directory) / SCANNED_FILE_NAME
            st = p.stat()
            signature = (str(p), st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns, tuple(sorted((str(k), str(v)) for k, v in routes.items())))
            if _from_files_state["signature"] != signature or _from_files_state["cfg"] is not cfg:
                scanned, status = _read_scanned(cfg.directory)
                monitor_only = effective_sets(scanned, routes, cfg)[1] if status == "tot" else frozenset()
                _from_files_state.update({"signature": signature, "cfg": cfg, "monitor_only": monitor_only})
            return isinstance(chat_id, (str, int)) and str(chat_id).strip() in _from_files_state["monitor_only"]
    except Exception:  # noqa: BLE001 — đọc không được → không chặn (lớp sidecar vẫn còn)
        return False


# Tên cũ (tiếng Việt) — bộ đọc ngoài plugin nạp module qua shim ``giam_sat.py`` và gọi các tên này (``sinh_giam_sat.py`` /
# ``test_sinh_giam_sat.py`` của bên triển khai: ``doc_cau_hinh``, ``tap_hieu_luc``, ``_KHOA_HOP_LE``).
GiamSat = GroupMonitor
NguonCauHinh = GroupMonitorSource
SoGiamSat = MonitorLedger
CauHinhGiamSat = MonitorConfig
doc_cau_hinh = parse_config
tap_hieu_luc = effective_sets
chan_gui_tu_tep = is_monitor_only_from_files
loai_tin = message_kind
chu_bo_duong_dan = strip_media_paths
_KHOA_HOP_LE = _VALID_KEYS
