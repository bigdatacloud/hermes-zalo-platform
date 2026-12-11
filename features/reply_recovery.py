"""Xử lý bù — tìm tin nhóm mà trợ lý CHƯA xử lý xong vì mô hình / gateway trục trặc, chọn tin
cần đưa lại vào đúng phiên của nhóm khi dịch vụ chạy lại.

Module THUẦN (chỉ thư viện chuẩn, ``core.settings`` nếu nạp được; không import adapter / module anh em): đọc cấu hình ``reply-recovery.json``,
phân loại một tin theo sổ phiên của Hermes (``state.db``, mở CHỈ ĐỌC), chọn tin phát lại. Adapter lo phần còn lại (đọc sổ chat, đưa tin vào
hàng đợi của chat).

Tên: module cũ ``xu_ly_bu.py`` → ``features/reply_recovery.py``; ``CauHinh`` → ``RecoveryConfig``,
``KetQua`` → ``Outcome``, ``LuaChon`` → ``Selection``, ``nap_cau_hinh`` → ``parse_config``, ``nap_tep`` → ``load_file``, ``phan_loai`` →
``classify``, ``chon_phat_lai`` → ``select_replays``, ``mo_ta_ngu_canh`` → ``describe_context``, ``mo_state_db`` → ``open_state_db``,
``dong_ma_tin`` → ``message_id_line``. Đường cũ ``xu_ly_bu.py`` còn là shim; các tên cũ
là bí danh cuối tệp. Giá trị trạng thái (``chua_toi`` / ``loi`` / ``dut`` / ``dang_chay`` / ``xong``) và dòng ``- xu_ly_bu:`` /
``- message_id:`` trong khối ngữ cảnh GIỮ NGUYÊN: chúng nằm trong log và trong chữ trợ lý đọc (prompt / skill khoá theo chữ đó).

"Đã xử lý" đọc từ dấu của CHÍNH plugin: mỗi lượt adapter đưa vào Hermes có dòng ``- message_id: <mã tin>`` trong khối "Ngữ cảnh Zalo"
(``message_id_line``) — dòng này còn nguyên cả khi Hermes gộp nhiều tin tới lúc phiên bận vào một lượt, và Hermes ghi mã tin của lượt vào
``messages.platform_message_id``. Phần còn phụ thuộc Hermes (tên bảng / cột ``sessions.chat_id``, ``messages.role / display_kind /
tool_calls / tool_name``, ``display_kind = 'failed_turn'`` cho lượt hỏng, ``'steer'`` cho tin chen giữa lượt) là điểm NHẠY PHIÊN BẢN
(Hermes 0.22.x) — test hợp đồng ``tests/test_xu_ly_bu.py``.

Trạng thái một tin (lượt MỚI NHẤT chứa mã tin quyết định — tin hỏng rồi phát lại thành công là ``xong``):
    chua_toi   không lượt nào chứa mã tin (gateway tắt / tin lấy bù quá muộn chỉ được ghi sổ / tin rơi khi xả hàng đợi)
    loi        lượt kết thúc bằng dòng ``failed_turn`` của Hermes (mô hình / nhà cung cấp hỏng)
    dut        lượt không có câu trả lời cuối (gateway chết giữa lượt) và đã quá thời gian chờ
    dang_chay  lượt chưa có câu trả lời cuối nhưng còn mới — đang chạy, KHÔNG phát lại
    xong       có câu trả lời cuối (kể cả lượt im NO_REPLY)
``Outcome.wrote`` = lượt hỏng / đứt đã gọi một công cụ ghi (``write_tools`` trong cấu hình) — phát lại phải báo để trợ lý kiểm sổ trước.

Tệp cấu hình: ``reply-recovery.json`` (tên mới) ← ``xu-ly-bu.json`` (tên cũ; còn tệp cũ mà chưa có tệp mới thì đọc tệp cũ + MỘT WARNING
``deprecated file``; ``resolve_config_path``). Mỗi khoá có hai cách viết, tên mới ← tên cũ; CẢ HAI cách viết của cùng một khoá trong một tệp
= tệp hỏng (ValueError)::

    version              ← phien_ban           1                       bắt buộc
    mode                 ← che_do              "dry_run" | "replay"    bắt buộc: dry_run = chỉ ghi log "sẽ phát lại N tin"; replay = đưa tin vào lại
                                               (cũ: "do" | "phat_lai") phiên nhóm (cả hai cách viết giá trị đều nhận)
    groups               ← nhom                {"<chat_id>": {"state_db": "/tuyệt/đối/state.db"}}   bắt buộc: nhóm áp dụng + sổ phiên của profile
                                               nhận nhóm đó (khoá con ``state_db`` giữ nguyên)
    interval_minutes     ← chu_ky_phut         5      nhịp quét
    min_wait_minutes     ← cho_toi_thieu_phut  10     tin phải cũ hơn chừng này mới xét (Hermes gộp tin tới lúc bận vào lượt sau)
    max_age_hours        ← tuoi_toi_da_gio     24     tin cũ hơn không phát lại
    retry_gap_minutes    ← gian_cach_phut      [15, 30, 60, 120]   khoảng chờ trước lần phát lại thứ 2, 3, …; hết danh sách thì lặp phần tử CUỐI
    max_attempts         ← so_lan_toi_da       10     số lần phát lại tối đa một tin (mô hình hỏng nhiều giờ: mỗi lần phát lúc còn hỏng tốn một lần
                                               — mặc định 10 với [15, 30, 60, 120] phủ ~17 giờ sự cố trong cửa sổ max_age_hours)
    write_tools          ← cong_cu_ghi         ["…"]  chuỗi con của tên công cụ được coi là GHI dữ liệu (mặc định rỗng)
    utc_offset           ← mui_gio             "+07:00"   múi giờ của giờ gửi ghi trong dòng "- xu_ly_bu:" (mặc định: giờ máy — container Hermes
                                               thường là UTC)
    _…                                         tuỳ ý  ghi chú
Khoá lạ / sai kiểu → tệp hỏng (ValueError) — không đoán ý người sửa.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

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

FILE_NAME = "reply-recovery.json"
LEGACY_FILE_NAME = "xu-ly-bu.json"
# Khoá cấu hình: tên mới → tên cũ (cả hai nhận). Giá trị của khoá mode: "dry_run" ← "do", "replay" ← "phat_lai".
_KEY_ALIASES = {
    "version": "phien_ban", "mode": "che_do", "groups": "nhom", "interval_minutes": "chu_ky_phut", "min_wait_minutes": "cho_toi_thieu_phut",
    "max_age_hours": "tuoi_toi_da_gio", "retry_gap_minutes": "gian_cach_phut", "max_attempts": "so_lan_toi_da", "write_tools": "cong_cu_ghi",
    "utc_offset": "mui_gio",
}
_MODE_VALUES = {"dry_run": "dry_run", "do": "dry_run", "replay": "replay", "phat_lai": "replay"}

REPLAY_STATES = frozenset({"chua_toi", "loi", "dut"})
_ID_RE = re.compile(r"-?[0-9]{1,30}")
_VALID_KEYS = frozenset({*_KEY_ALIASES, *_KEY_ALIASES.values()})
_OFFSET_RE = re.compile(r"([+-])(\d{2}):(\d{2})")
CLOCK_SKEW_S = 600.0         # dòng lượt của Hermes ghi giờ nhận (≥ giờ gửi Zalo, trừ lệch đồng hồ) — dò từ 10 phút trước giờ gửi
_TURN_ROWS_MAX = 2000   # dòng tối đa đọc sau tin để tìm câu trả lời cuối (một lượt dài vài trăm dòng công cụ là nhiều)
REASONS = {"chua_toi": "chưa tới trợ lý", "loi": "mô hình lỗi", "dut": "đứt giữa chừng"}


def message_id_line(mid: Any) -> str:
    """Dòng mã tin trong khối "Ngữ cảnh Zalo" — adapter dùng ĐÚNG hàm này để dựng dòng, bộ dò dùng ``_message_id_re`` để tìm."""
    return f"- message_id: {mid}"


_ANY_MESSAGE_ID_RE = re.compile(r"(?m)^" + re.escape(message_id_line("")) + r"\d+[ \t]*$")


def _message_id_re(mid: str) -> "re.Pattern[str]":
    # neo đầu dòng: "- reply_to_message_id: <mã>" (tin TRÍCH tin này) không được tính là đã xử lý tin này
    return re.compile(r"(?m)^" + re.escape(message_id_line(mid)) + r"[ \t]*$")


@dataclass(frozen=True)
class RecoveryConfig:
    mode: str
    groups: Dict[str, str]                   # chat_id → đường state.db
    interval_s: float = 300.0
    min_wait_s: float = 600.0
    max_age_s: float = 24 * 3600.0
    gap_s: Tuple[float, ...] = (900.0, 1800.0, 3600.0, 7200.0)
    max_attempts: int = 10
    write_tools: Tuple[str, ...] = ()
    utc_offset: Optional[timezone] = None     # None = giờ máy

    # Tên cũ của thuộc tính mà bộ gọi cũ (scripts/tin_chua_xu_ly.py bản cũ) còn đọc — chỉ đọc.
    mui_gio = property(lambda self: self.utc_offset)

    def gap_after(self, attempt: int) -> float:
        """Khoảng chờ sau lần phát lại thứ ``attempt`` (≥ 1): phần tử tương ứng, hết danh sách thì phần tử cuối."""
        return self.gap_s[min(attempt, len(self.gap_s)) - 1]


def _positive_number(values: Dict[str, Any], spelled: Dict[str, str], key: str, default: float) -> float:
    v = values.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        raise ValueError(f"{spelled.get(key, key)} phải là số dương")
    return float(v)


def _normalize_keys(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, str]]:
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


def parse_config(j: Any) -> RecoveryConfig:
    """dict (đã json.loads) → RecoveryConfig. Sai lược đồ → ValueError."""
    if not isinstance(j, dict):
        raise ValueError("phien_ban phải là số 1")
    for k in j:
        if k not in _VALID_KEYS and not (isinstance(k, str) and k.startswith("_")):
            raise ValueError(f"khoá lạ {k!r}")
    values, spelled = _normalize_keys(j)
    if type(values.get("version")) is not int or values["version"] != 1:
        raise ValueError(f"{spelled.get('version', 'version')} phải là số 1")
    mode = values.get("mode")
    if not isinstance(mode, str) or mode not in _MODE_VALUES:
        raise ValueError(f'{spelled.get("mode", "mode")} phải là "dry_run" hoặc "replay" (cũ: "do" / "phat_lai")')
    mode = _MODE_VALUES[mode]
    groups_raw = values.get("groups")
    if not isinstance(groups_raw, dict):
        raise ValueError(f"thiếu {spelled.get('groups', 'groups')} {{chat_id: {{state_db}}}}")
    groups_map: Dict[str, str] = {}
    for chat, v in groups_raw.items():
        if not _ID_RE.fullmatch(str(chat)):
            raise ValueError(f"mã nhóm {chat!r} không hợp lệ (chỉ gồm chữ số)")
        if not isinstance(v, dict) or set(v) - {"state_db"} or not isinstance(v.get("state_db"), str) \
                or not os.path.isabs(v["state_db"]):
            raise ValueError(f"{spelled['groups']}.{chat} cần đúng một khoá state_db (đường dẫn tuyệt đối)")
        groups_map[str(chat)] = os.path.normpath(v["state_db"])
    gaps_raw = values.get("retry_gap_minutes", [15, 30, 60, 120])
    if not isinstance(gaps_raw, list) or not gaps_raw or any(isinstance(x, bool) or not isinstance(x, (int, float)) or x <= 0 for x in gaps_raw):
        raise ValueError(f"{spelled.get('retry_gap_minutes', 'retry_gap_minutes')} phải là danh sách số dương, ít nhất một phần tử")
    tools_raw = values.get("write_tools", [])
    if not isinstance(tools_raw, list) or any(not isinstance(x, str) or not x.strip() for x in tools_raw):
        raise ValueError(f"{spelled.get('write_tools', 'write_tools')} phải là danh sách chuỗi khác rỗng")
    offset_raw = values.get("utc_offset")
    offset = None
    if offset_raw is not None:
        offset_match = _OFFSET_RE.fullmatch(offset_raw) if isinstance(offset_raw, str) else None
        if not offset_match or int(offset_match.group(2)) > 14 or int(offset_match.group(3)) > 59:
            raise ValueError(f'{spelled["utc_offset"]} phải dạng "+07:00" / "-05:30"')
        offset = timezone((1 if offset_match.group(1) == "+" else -1) * timedelta(hours=int(offset_match.group(2)), minutes=int(offset_match.group(3))))
    max_attempts_raw = values.get("max_attempts", 10)
    if isinstance(max_attempts_raw, bool) or not isinstance(max_attempts_raw, int) or max_attempts_raw < 1:
        raise ValueError(f"{spelled.get('max_attempts', 'max_attempts')} phải là số nguyên ≥ 1")
    return RecoveryConfig(mode=mode, groups=groups_map, interval_s=_positive_number(values, spelled, "interval_minutes", 5) * 60,
                          utc_offset=offset, max_attempts=max_attempts_raw,
                          min_wait_s=_positive_number(values, spelled, "min_wait_minutes", 10) * 60,
                          max_age_s=_positive_number(values, spelled, "max_age_hours", 24) * 3600,
                          gap_s=tuple(float(x) * 60 for x in gaps_raw), write_tools=tuple(x.strip() for x in tools_raw))


def resolve_config_path(configured: Optional[str], root: Path) -> Path:
    """Tệp cấu hình sẽ ĐỌC. ``configured`` (biến môi trường của kênh) có → đường đó nguyên văn; riêng tên ``reply-recovery.json`` mà tệp chưa có
    thì lùi về ``xu-ly-bu.json`` cùng thư mục. Không đặt → ``<root>/reply-recovery.json``, chưa có thì ``<root>/xu-ly-bu.json``. Dùng tên cũ
    thì MỘT WARNING ``deprecated file``; không có tệp nào → tên mới (nơi tệp sẽ được tạo)."""
    if configured:
        primary = Path(configured).expanduser()
        legacy = primary.with_name(LEGACY_FILE_NAME) if primary.name == FILE_NAME else None
    else:
        primary, legacy = Path(root) / FILE_NAME, Path(root) / LEGACY_FILE_NAME
    return config_path(primary, legacy) if legacy is not None else primary


def load_file(path: str) -> RecoveryConfig:
    with open(path, encoding="utf-8") as fh:
        return parse_config(json.load(fh))


def open_state_db(path: str) -> sqlite3.Connection:
    """Sổ phiên của Hermes, CHỈ ĐỌC (mode=ro: không tạo tệp, không đổi journal)."""
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)


@dataclass(frozen=True)
class Outcome:
    state: str
    wrote: bool = False

    # Tên cũ của thuộc tính (``trang_thai`` / ``da_goi_ghi``) — chỉ đọc.
    trang_thai = property(lambda self: self.state)
    da_goi_ghi = property(lambda self: self.wrote)


def classify(conn: sqlite3.Connection, chat_id: str, mid: str, now_s: float, min_wait_s: float,
              write_tools: Iterable[str] = (), sent_ms: Any = None) -> Outcome:
    """Trạng thái của tin ``mid`` (nhóm ``chat_id``) theo sổ phiên Hermes. Xem docstring module. ``sent_ms``: giờ gửi của tin (mili-giây)
    — chỉ dò các dòng ghi từ ``CLOCK_SKEW_S`` trước giờ đó (chỉ mục (session_id, timestamp) của Hermes; không quét chữ của cả phiên).
    Một mã tin có thể nằm ở nhiều dòng (lượt hỏng rồi phát lại; Hermes chép lại dòng khi nén ngữ cảnh): CÓ MỘT lượt xong là xong (nghiêng
    về KHÔNG phát lại — phát lại thừa có thể ghi sổ hai lần), không thì trạng thái của dòng mới nhất; ``da_goi_ghi`` gộp mọi lượt."""
    mid, chat_id = str(mid), str(chat_id)
    id_re = _message_id_re(mid)
    try:
        since_s = float(sent_ms) / 1000.0 - CLOCK_SKEW_S if sent_ms is not None else 0.0
    except (TypeError, ValueError):
        since_s = 0.0
    turns = [(row_id, sid) for row_id, sid, content, pmid in conn.execute(
        "SELECT m.id, m.session_id, m.content, m.platform_message_id FROM messages m JOIN sessions s ON s.id = m.session_id "
        "WHERE s.chat_id = ? AND m.role = 'user' AND m.timestamp >= ? AND (m.platform_message_id = ? OR instr(m.content, ?) > 0) "
        "ORDER BY m.id DESC", (chat_id, since_s, mid, message_id_line(mid))) if str(pmid or "") == mid or id_re.search(content or "")]
    if not turns:
        return Outcome("chua_toi")
    write_tuple = tuple(write_tools)
    outcomes = [_turn_outcome(conn, row_id, sid, now_s, min_wait_s, write_tuple) for row_id, sid in turns]
    wrote = any(k.wrote for k in outcomes)
    for preferred in ("xong", "dang_chay"):
        if any(k.state == preferred for k in outcomes):
            return Outcome(preferred, wrote)
    return Outcome(outcomes[0].state, wrote)


def _turn_outcome(conn: sqlite3.Connection, row_id: int, sid: str, now_s: float, min_wait_s: float, write_tuple: Tuple[str, ...]) -> Outcome:
    """Trạng thái MỘT lượt: các dòng sau dòng ``row_id`` của phiên ``sid`` tới câu trả lời cuối / dòng hỏng / tin Zalo kế tiếp."""
    wrote, last_ts = False, None
    for role, kind, tool_calls, tool_name, ts, pmid, content in conn.execute(
            "SELECT role, display_kind, tool_calls, tool_name, timestamp, platform_message_id, content FROM messages "
            "WHERE session_id = ? AND id > ? ORDER BY id LIMIT ?", (sid, row_id, _TURN_ROWS_MAX)):
        last_ts = ts
        # Ranh giới lượt = tin Zalo KHÁC tới (có mã tin). Dòng vai user không mã tin nằm GIỮA lượt là chữ hệ thống chèn (ghi chú tin máy
        # chủ gửi của plugin mirror-profile-scope, nén ngữ cảnh…) — đo lượt nhóm TPG2 có một dòng như vậy mà vẫn xong.
        if role == "user" and kind != "steer" and (pmid or _ANY_MESSAGE_ID_RE.search(content or "")):
            return Outcome("dut", wrote)   # lượt sau đã bắt đầu mà lượt này không có câu trả lời cuối
        if role == "tool" and tool_name and any(k in str(tool_name) for k in write_tuple):
            wrote = True
        if role == "assistant":
            if kind == "failed_turn":
                return Outcome("loi", wrote)
            if not _has_tool_calls(tool_calls):
                return Outcome("xong", wrote)
    if last_ts is None:
        last_ts = conn.execute("SELECT timestamp FROM messages WHERE id = ?", (row_id,)).fetchone()[0]
    try:
        recent = now_s - float(last_ts) < min_wait_s
    except (TypeError, ValueError):
        recent = False
    return Outcome("dang_chay" if recent else "dut", wrote)


def _has_tool_calls(tool_calls: Any) -> bool:
    if tool_calls in (None, "", "[]", "null"):
        return False
    try:
        return bool(json.loads(tool_calls)) if isinstance(tool_calls, str) else bool(tool_calls)
    except ValueError:
        return True


@dataclass
class Selection:
    replay: List[Tuple[Dict[str, Any], Outcome]] = field(default_factory=list)
    exhausted: List[Tuple[Dict[str, Any], Outcome]] = field(default_factory=list)
    waiting: int = 0          # còn trong khoảng chờ giữa hai lần phát lại
    busy: int = 0       # nhóm đang bận (hàng đợi / lượt đang chạy) — xét lại nhịp sau


def select_replays(candidates: Iterable[Dict[str, Any]], outcome_of, now_s: float, cfg: RecoveryConfig, busy_ids: Iterable[str] = ()) -> Selection:
    """Chọn tin phát lại. ``candidates``: dòng sổ chat (msg_id, group_id, ts mili-giây, goi_llm, chi_ghi, co_chu, bu_lan, bu_luc giây);
    ``outcome_of(row) -> Outcome``. Chỉ xét tin mô hình LẼ RA phải chạy: chính sách đã quyết gọi mô hình (goi_llm = 1), hoặc tin chính sách
    chưa từng quyết (goi_llm NULL: tin lấy bù quá muộn chỉ được ghi sổ, tin còn trong hàng đợi lúc gateway tắt, tin rơi vì hàng đầy —
    kể cả ảnh trần: nhóm có luật đọc ảnh) — phát lại thì chính sách quyết lại; quyết "không gọi" (goi_llm = 0) thì thôi. Xếp theo giờ gửi."""
    busy_ids = {str(x) for x in busy_ids}
    out = Selection()
    for d in sorted(candidates, key=lambda x: (str(x.get("group_id")), int(x.get("ts") or 0))):
        if not str(d.get("msg_id") or "").isdigit():
            continue   # adapter chỉ ghi dòng mã tin cho mã số — mã khác không bao giờ đọc được là "xong"
        if d.get("goi_llm") not in (1, None):
            continue
        age = now_s - int(d.get("ts") or 0) / 1000.0
        if age < cfg.min_wait_s or age > cfg.max_age_s:
            continue
        if str(d.get("group_id")) in busy_ids:
            out.busy += 1
            continue
        outcome = outcome_of(d)
        if outcome.state not in REPLAY_STATES:
            continue
        attempt = int(d.get("bu_lan") or 0)
        if attempt >= cfg.max_attempts:
            out.exhausted.append((d, outcome))
            continue
        if attempt and d.get("bu_luc") is not None and now_s - float(d["bu_luc"]) < cfg.gap_after(attempt):
            out.waiting += 1
            continue
        out.replay.append((d, outcome))
    return out


def describe_context(ts_ms: Any, outcome: Outcome, attempt: int, utc_offset: Optional[timezone] = None) -> str:
    """Nội dung dòng ``- xu_ly_bu:`` trong khối "Ngữ cảnh Zalo" của tin phát lại: giờ GỬI gốc (theo ``utc_offset``; None = giờ máy) + lý do
    + lần. Ngày trong dòng này là ngày trợ lý ghi sổ cho tin — sai múi là sai ngày với tin gửi trước 7 giờ sáng."""
    try:
        t = datetime.fromtimestamp(int(ts_ms) / 1000.0, tz=utc_offset) if utc_offset is not None else             datetime.fromtimestamp(int(ts_ms) / 1000.0).astimezone()
        time_text = t.strftime("%H:%M %d/%m/%Y") + " (" + t.strftime("%z") + ")"
    except (TypeError, ValueError, OverflowError, OSError):
        time_text = "không rõ"
    parts = [f"tin gửi lúc {time_text}, chưa được xử lý vì sự cố kỹ thuật ({REASONS.get(outcome.state, outcome.state)})"]
    if outcome.wrote:
        parts.append("lượt trước ĐÃ GỌI công cụ ghi rồi mới hỏng — có thể đã ghi")
    parts.append(f"phát lại lần {attempt}")
    return "; ".join(parts)


# Tên cũ (tiếng Việt) — ``scripts/tin_chua_xu_ly.py`` (bản cũ) nạp module qua shim ``xu_ly_bu.py`` và gọi các tên này.
CauHinh = RecoveryConfig
KetQua = Outcome
LuaChon = Selection
dong_ma_tin = message_id_line
nap_cau_hinh = parse_config
nap_tep = load_file
mo_state_db = open_state_db
mo_ta_ngu_canh = describe_context


def phan_loai(*args: Any, gui_ms: Any = None, **kwargs: Any) -> Outcome:
    """Tên cũ của ``classify`` (tham số ``gui_ms`` → ``sent_ms``)."""
    return classify(*args, sent_ms=gui_ms, **kwargs)


def chon_phat_lai(ung_vien: Iterable[Dict[str, Any]], kq_cua: Any, now_s: float, cfg: RecoveryConfig, ban: Iterable[str] = ()) -> Selection:
    """Tên cũ của ``select_replays`` (tham số ``ban`` → ``busy_ids``)."""
    return select_replays(ung_vien, kq_cua, now_s, cfg, busy_ids=ban)
