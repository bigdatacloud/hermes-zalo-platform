"""ChatLog (tên cũ ZaloChatLog, tệp cũ ``zalo_chat_log.py`` — nay là shim) — capture + classify group messages into workspace SQLite.

Kho sổ chat DÙNG CHUNG mọi kênh của một gateway. Chỉ dùng thư viện chuẩn: ``open_store`` nạp lại CHÍNH tệp
này theo đường dẫn (không có gói), nên tệp không được import gì của plugin. GIỮ NGUYÊN (nơi ngoài đọc thẳng): tên tệp sổ ``zalo_chat.db`` và đường
mặc định, bảng / cột ``zalo_messages``, ``zalo_tasks``, ``zalo_message_meta``, biến ``ZALO_CHAT_LOG_*``, tham số
``log_meta(co_chu=, loai_tin=)`` / ``purge_old(giu_nhom=)``. Đổi tên: ``ZaloChatLog`` → ``ChatLog``, ``note_chi_ghi`` → ``note_log_only``,
``ung_vien_xu_ly_bu`` → ``recovery_candidates`` (tên cũ còn là bí danh).

Design:
- Cột ``zalo_messages.platform``: nền tảng đã nhận tin (``zalo-user`` / ``workchat``; dòng cũ = ``zalo-user``, sổ cũ tự nâng
  lúc mở — ``_migrate``). Nhóm sinh đôi (cách A) ghi CHUNG ``group_id`` của nhóm Zalo nên người đọc theo nhóm thấy tin của cả hai nơi;
  xử lý bù lọc theo nền tảng (``recovery_candidates(platform=)``).
- Log EVERY group message into zalo_messages (dọn theo ZALO_CHAT_LOG_RETENTION_DAYS, mặc định TẮT; nhóm giu_mai_mai trong
  chat-log.json không bao giờ bị dọn). Phần ngoài chữ (loại tin, tệp, trích dẫn, tag) + quyết định chính sách + số lần phát
  lại nằm ở bảng riêng zalo_message_meta.
- Classify into generic work topics (``_CATEGORIES`` / ``_KEYWORDS`` below; ``khác`` when nothing matches).
- Extract actionable tasks into zalo_tasks with status lifecycle
  (mở / đang làm / chờ xác nhận / hoàn tất / huỷ).
- Daily report of open/overdue tasks for người vận hành; reminder drafts to groups
  always require approval before sending (handled by caller, not here).

This module is transport-side: it runs BEFORE the pre-LLM ingress policy and
MUST never send anything by itself. Integration point: core/adapter.py, right
after _media_capture.submit(m) — same pattern, fail-open (logging must never
break message delivery).
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

# Nền tảng mặc định của một dòng sổ (cột zalo_messages.platform): dòng ghi trước và tin không mang ``platform`` — kênh đầu tiên.
DEFAULT_PLATFORM = "zalo-user"

RETENTION_DAYS = 30
_TS_MS_MIN = 10 ** 11   # ts ≥ 1e11 là mili-giây (1e11 giây = năm 5138)

_CATEGORIES = ("sự cố", "lịch họp", "tiến độ", "mua sắm", "khác")

# keyword sets per category (Vietnamese, lowercase matching)
_KEYWORDS: List[tuple] = [
    ("sự cố", ["sự cố", "lỗi", "hỏng", "không chạy", "không đạt", "chưa đạt", "sửa lại", "incident", "defect", "bug"]),
    ("lịch họp", ["họp", "lịch", "cuộc hẹn", "meeting", "biên bản"]),
    ("tiến độ", ["tiến độ", "hoàn thành", "làm xong", "deadline", "hạn chót", "kế hoạch", "giao hàng"]),
    ("mua sắm", ["mua", "đặt hàng", "báo giá", "nhà cung cấp", "thanh toán"]),
]

TOPICS_FILE_ENV = "CHAT_BRIDGE_TOPICS_FILE"


def load_topics(path: str = "") -> List[tuple]:
    """Chủ đề việc của nơi dùng: tệp JSON {"<chủ đề>": ["từ khoá", …]} (``CHAT_BRIDGE_TOPICS_FILE``). Không đặt hoặc hỏng → bộ chung ở trên."""
    path = path or os.getenv(TOPICS_FILE_ENV, "").strip()
    if not path:
        return _KEYWORDS
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        topics = [(str(k), [str(w).lower() for w in v if str(w).strip()]) for k, v in raw.items() if isinstance(v, list)]
        if not topics or len(topics) != len(raw):
            raise ValueError("need {topic: [keywords]}")
        return topics
    except (OSError, ValueError, AttributeError) as exc:
        logger.warning("%s: %s unusable (%s) - using built-in topics", TOPICS_FILE_ENV, path, type(exc).__name__)
        return _KEYWORDS


_TOPICS = load_topics()

# Heuristic patterns that suggest an actionable task in a group message.
_TASK_PATTERNS = [
    r"(hoàn thành|làm xong|xong|chốt|gửi|báo cáo|kiểm tra|kiểm soát|chuẩn bị|"
    r"dọn|sửa|chấn chỉnh|nhắc|đôn đốc|đẩy|tăng cường|ưu tiên).{0,80}"
    r"(trước|trong|hôm nay|chiều nay|tối nay|ngày mai|ngày \d{1,2}[/.]\d{1,2}|"
    r"\d{1,2}/\d{1,2}(?:/\d{2,4})?)",
    r"(deadline|hạn chót|hạn cuối|hạn xong).{0,60}\d{1,2}[/.]\d{1,2}",
    r"(cần phải|phải|yêu cầu|đề nghị|kêu gọi).{10,120}",
]

_DATE_RE = re.compile(r"(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?")
_PRIORITY_GAPS = ("gấp", "urgent", "ngay", "càng sớm càng tốt", "nhanh")


def classify(text: str) -> str:
    """Classify a Vietnamese work-chat message into a category."""
    t = (text or "").lower()
    if not t.strip():
        return "khác"
    best, best_score = "khác", 0
    for cat, kws in _TOPICS:
        score = sum(1 for kw in kws if kw in t)
        if score > best_score:
            best, best_score = cat, score
    return best if best_score > 0 else "khác"


def _extract_due_date(text: str, now_ts: Optional[int] = None) -> Optional[str]:
    """Extract a due date (ISO YYYY-MM-DD) from Vietnamese date mentions."""
    m = _DATE_RE.search(text or "")
    if not m:
        return None
    d, mo = int(m.group(1)), int(m.group(2))
    y = m.group(3)
    if y:
        y = int(y)
        if y < 100:
            y += 2000
    else:
        now = time.localtime(now_ts) if now_ts else time.localtime()
        y = now.tm_year
        # if the date already passed this year and mentions look future-ish, roll year
        try:
            cand = time.mktime((y, mo, d, 0, 0, 0, 0, 0, -1))
            if cand < (now_ts or time.time()) - 14 * 86400:
                y += 1
        except (OverflowError, ValueError):
            return None
    try:
        time.mktime((y, mo, d, 0, 0, 0, 0, 0, -1))
    except (OverflowError, ValueError):
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def _is_task_like(text: str) -> bool:
    t = (text or "").lower()
    if len(t.split()) < 5:  # "ok anh", "dạ" etc.
        return False
    return any(re.search(p, t) for p in _TASK_PATTERNS)


def extract_priority(text: str) -> str:
    t = (text or "").lower()
    if any(k in t for k in _PRIORITY_GAPS):
        return "gấp"
    return "bình thường"


# ---- cấu hình kho sổ chat DÙNG CHUNG mọi kênh của một gateway: adapter Zalo lẫn workchat đọc ở đây — một sổ mặc định mỗi
# tiến trình (lõi giữ một khoá dọn sổ). Tên biến giữ tên cũ.
DEFAULT_DB_PATH = (os.getenv("CHAT_BRIDGE_DATA_ROOT", "").strip().rstrip("/") or "/opt/data") + "/workspace/zalo_chat.db"   # cố định, KHÔNG theo HERMES_HOME: mọi tiến trình (gateway, gửi lẻ theo profile) phải chung một sổ


def default_db_path() -> str:
    """Đường sổ chat mặc định: ZALO_CHAT_LOG_DB, không đặt thì DEFAULT_DB_PATH (đọc mỗi lần gọi)."""
    return os.getenv("ZALO_CHAT_LOG_DB", DEFAULT_DB_PATH)


_retention_warned: set = set()


def retention_days_from_env() -> int:
    """dọn tin cũ hơn N ngày theo ZALO_CHAT_LOG_RETENTION_DAYS; 0 = TẮT (mặc định — công cụ khác đọc lịch sử dài, xoá là vĩnh
    viễn). Adapter đọc MỘT lần lúc nạp mô-đun (hằng CHAT_LOG_RETENTION_DAYS của adapter, test vá được). KHÔNG BAO GIỜ ném: giá trị không
    đọc được / âm → 0 (TẮT — an toàn: không xoá gì) + một WARNING nêu tên biến mỗi tiến trình — gõ nhầm một biến không được làm adapter
    nào không nạp được."""
    raw = os.getenv("ZALO_CHAT_LOG_RETENTION_DAYS", "0") or "0"
    try:
        days = int(raw.strip())
    except ValueError:
        days = -1
    if days >= 0:
        return days
    if raw not in _retention_warned:
        _retention_warned.add(raw)
        logger.warning("ZALO_CHAT_LOG_RETENTION_DAYS=%r is not a whole number of days ≥ 0 — chat log purge stays OFF (0)", raw)
    return 0


def open_store(db_path: str) -> "ChatLog":
    """Dựng một sổ chat trên db_path. Nạp LẠI tệp này (features/chat_log.py) thành một mô-đun riêng tên ``chat_log`` cho mỗi sổ — như adapter
    vẫn làm trước đây (các sổ không chung trạng thái mô-đun; tên mô-đun trước đây là ``zalo_chat_log``)."""
    import importlib.util as _ilu
    spec = _ilu.spec_from_file_location("chat_log", str(Path(__file__).resolve()))
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.ChatLog(db_path)


class ChatLog:
    """SQLite-backed capture store. Fail-open by design: callers wrap calls
    in try/except so logging issues never break message flow."""

    def __init__(self, db_path: str):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path, timeout=5)
        c.execute("PRAGMA journal_mode=WAL")
        return c

    def _init_schema(self) -> None:
        c = self._conn()
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS zalo_messages (
              msg_id TEXT PRIMARY KEY,
              group_id TEXT NOT NULL,
              group_name TEXT,
              sender_id TEXT,
              sender_name TEXT,
              text TEXT,
              ts INTEGER NOT NULL,
              captured_at INTEGER NOT NULL,
              platform TEXT NOT NULL DEFAULT 'zalo-user'
            );
            CREATE INDEX IF NOT EXISTS idx_msg_group_ts ON zalo_messages(group_id, ts);
            CREATE TABLE IF NOT EXISTS zalo_tasks (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              msg_id TEXT,
              group_id TEXT NOT NULL,
              group_name TEXT,
              ngay_tao INTEGER NOT NULL,
              noi_dung TEXT NOT NULL,
              danh_muc TEXT NOT NULL,
              do_uu_tien TEXT NOT NULL DEFAULT 'bình thường',
              nguoi_phu_trach TEXT,
              han_xong TEXT,
              status TEXT NOT NULL DEFAULT 'mở',
              updated_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_task_status ON zalo_tasks(status, han_xong);
            -- Phần tin ngoài chữ + dấu xử lý, BẢNG RIÊNG (người đọc zalo_messages không đổi). du_lieu = tin đã
            -- chuẩn hoá của sidecar trừ chữ (msg_type, media, quote, mentions, cờ tag…) — đủ dựng lại tin để phát lại. goi_llm: chính
            -- sách trước LLM đã quyết gọi mô hình (1) / không (0) / chưa quyết (NULL); chi_ghi: tin lấy bù quá muộn chỉ được ghi sổ;
            -- bu_lan / bu_luc: số lần + lúc (giây) đã phát lại (features/reply_recovery.py).
            CREATE TABLE IF NOT EXISTS zalo_message_meta (
              msg_id TEXT PRIMARY KEY,
              group_id TEXT NOT NULL,
              msg_type TEXT,
              loai_tin TEXT,
              co_chu INTEGER,
              lay_bu INTEGER NOT NULL DEFAULT 0,
              du_lieu TEXT,
              quyet_dinh TEXT,
              luat TEXT,
              goi_llm INTEGER,
              chi_ghi INTEGER NOT NULL DEFAULT 0,
              bu_lan INTEGER NOT NULL DEFAULT 0,
              bu_luc INTEGER,
              ghi_luc INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_meta_group ON zalo_message_meta(group_id);
            """
        )
        c.commit()
        try:
            self._migrate(c)
        finally:
            c.close()

    @staticmethod
    def _migrate(c: sqlite3.Connection) -> None:
        """Nâng sổ có từ trước.  (cách A — nhóm app dùng CHUNG group_id với nhóm Zalo sinh đôi): cột ``platform`` (nền tảng đã
        nhận tin: ``zalo-user`` / ``workchat`` …) cuối bảng zalo_messages; dòng cũ = ``zalo-user`` (kênh duy nhất trước đó). Chạy lại vô hại;
        hai sổ / hai tiến trình cùng mở một tệp mà đua nhau thì bên chậm gặp "duplicate column" — bỏ qua."""
        cols = {r[1] for r in c.execute("PRAGMA table_info(zalo_messages)")}
        if "platform" not in cols:
            try:
                c.execute(f"ALTER TABLE zalo_messages ADD COLUMN platform TEXT NOT NULL DEFAULT '{DEFAULT_PLATFORM}'")
                c.commit()
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise

    # -- messages ---------------------------------------------------------
    def log_message(self, m: Dict[str, Any]) -> bool:
        """Insert a message; returns False when deduped. DMs get group_name='DM'. ``m["platform"]`` = nền tảng đã nhận tin (adapter đóng
        dấu — mô-đun này không biết kênh); thiếu thì ``zalo-user``."""
        msg_id = str(m.get("message_id") or "").strip()
        if not msg_id:
            return False
        m = dict(m)
        if m.get("chat_type") != "group" and not m.get("group_name"):
            m["group_name"] = "DM"
        c = self._conn()
        try:
            c.execute(
                "INSERT OR IGNORE INTO zalo_messages "
                "(msg_id, group_id, group_name, sender_id, sender_name, text, ts, captured_at, platform) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    msg_id,
                    str(m.get("chat_id") or ""),
                    m.get("group_name") or None,
                    str(m.get("sender_id") or "") or None,
                    m.get("sender_name") or None,
                    m.get("text") or "",
                    int(m.get("ts") or time.time() * 1000),   # ts = MILI-GIÂY như sidecar
                    int(time.time()),
                    str(m.get("platform") or "") or DEFAULT_PLATFORM,
                ),
            )
            c.commit()
            return c.total_changes > 0
        finally:
            c.close()

    def existing_ids(self, ids: List[str]) -> set:
        """Mã tin đã có trong log (theo lô 500 — dưới giới hạn biến SQLite). Dùng cho đo I-1 (tin Zalo trả lại sau khi nối)."""
        ids = [str(i) for i in ids if i]
        found: set = set()
        if not ids:
            return found
        c = self._conn()
        try:
            for k in range(0, len(ids), 500):
                lo = ids[k:k + 500]
                found.update(r[0] for r in c.execute(
                    f"SELECT msg_id FROM zalo_messages WHERE msg_id IN ({','.join('?' * len(lo))})", lo))
            return found
        finally:
            c.close()

    def purge_old(self, days: int = RETENTION_DAYS, giu_nhom: Iterable[str] = ()) -> int:
        """Xoá tin cũ hơn `days` ngày. ts là MILI-GIÂY (sidecar); vài dòng cũ ghi GIÂY (tin thiếu
        ts trước) — so đúng từng đơn vị (trước đây so bằng giây nên không bao giờ xoá được tin nào).
        giu_nhom: nhóm GIỮ MÃI (chat-log.json giu_mai_mai) — không xoá tin nào của các nhóm này. Phần ngoài chữ của tin bị xoá
        (zalo_message_meta) xoá theo."""
        cutoff_s = int(time.time()) - days * 86400
        giu = sorted({str(g) for g in giu_nhom if str(g)})
        tru = f" AND group_id NOT IN ({','.join('?' * len(giu))})" if giu else ""
        c = self._conn()
        try:
            cur = c.execute("DELETE FROM zalo_messages WHERE ((ts >= ? AND ts < ?) OR (ts < ? AND ts < ?))" + tru,
                            (_TS_MS_MIN, cutoff_s * 1000, _TS_MS_MIN, cutoff_s, *giu))
            n = cur.rowcount
            c.execute("DELETE FROM zalo_message_meta WHERE msg_id NOT IN (SELECT msg_id FROM zalo_messages)" + tru, tuple(giu))
            c.commit()
            return n
        finally:
            c.close()

    # -- phần ngoài chữ + dấu xử lý ----------------------------------------------------------------------------------------
    _META_BO = ("text", "platform")   # chữ + nền tảng đã nằm ở zalo_messages — không lưu hai lần

    def log_meta(self, m: Dict[str, Any], co_chu: Optional[bool] = None, loai_tin: Optional[str] = None) -> bool:
        """Ghi phần ngoài chữ của tin (một lần / mã tin; tin trùng giữ bản đầu). Trả False khi thiếu mã tin hoặc đã có."""
        msg_id = str(m.get("message_id") or "").strip()
        if not msg_id:
            return False
        du_lieu = {k: v for k, v in m.items() if k not in self._META_BO and not str(k).startswith("_")}
        c = self._conn()
        try:
            cur = c.execute(
                "INSERT OR IGNORE INTO zalo_message_meta (msg_id, group_id, msg_type, loai_tin, co_chu, lay_bu, du_lieu, ghi_luc) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (msg_id, str(m.get("chat_id") or ""), str(m.get("msg_type") or "") or None, loai_tin,
                 None if co_chu is None else int(bool(co_chu)), int(bool(m.get("recovered"))),
                 json.dumps(du_lieu, ensure_ascii=False, default=str), int(time.time())))
            c.commit()
            return cur.rowcount > 0
        finally:
            c.close()

    def note_decision(self, msg_id: Any, action: Optional[str], rule: Optional[str], call_llm: bool) -> None:
        """Quyết định của chính sách trước LLM cho tin (lần quyết gần nhất thắng — tin phát lại được quyết lại)."""
        self._update_meta(msg_id, "quyet_dinh = ?, luat = ?, goi_llm = ?", (action, rule, int(bool(call_llm))))

    def decision(self, msg_id: Any) -> Optional[str]:
        """Quyết định đã ghi bằng note_decision (``process_reply`` / ``process_silent`` / ``skip``); tin lạ hay chưa quyết → None."""
        c = self._conn()
        try:
            r = c.execute("SELECT quyet_dinh FROM zalo_message_meta WHERE msg_id = ?", (str(msg_id),)).fetchone()
            return r[0] if r else None
        finally:
            c.close()

    def note_log_only(self, msg_id: Any) -> None:
        """Tin lấy bù quá muộn: chỉ ghi sổ, không đưa vào trợ lý (adapter _recovered_inbound). Cột ``chi_ghi`` giữ tên."""
        self._update_meta(msg_id, "chi_ghi = 1", ())

    def note_replay(self, msg_id: Any, now_s: Optional[float] = None) -> int:
        """Đếm một lần phát lại TRƯỚC khi đưa tin vào lại (bền qua restart). Trả số lần sau khi đếm."""
        self._update_meta(msg_id, "bu_lan = bu_lan + 1, bu_luc = ?", (int(now_s if now_s is not None else time.time()),))
        c = self._conn()
        try:
            r = c.execute("SELECT bu_lan FROM zalo_message_meta WHERE msg_id = ?", (str(msg_id),)).fetchone()
            return int(r[0]) if r else 0
        finally:
            c.close()

    def _update_meta(self, msg_id: Any, assignments: str, params: tuple) -> None:
        c = self._conn()
        try:
            c.execute(f"UPDATE zalo_message_meta SET {assignments} WHERE msg_id = ?", (*params, str(msg_id)))
            c.commit()
        finally:
            c.close()

    def meta_of(self, msg_id: Any) -> Optional[Dict[str, Any]]:
        c = self._conn()
        c.row_factory = sqlite3.Row
        try:
            r = c.execute("SELECT * FROM zalo_message_meta WHERE msg_id = ?", (str(msg_id),)).fetchone()
            return dict(r) if r else None
        finally:
            c.close()

    def recovery_candidates(self, group_id: Any, from_ms: int, to_ms: int, platform: Optional[str] = None) -> List[Dict[str, Any]]:
        """Tin của MỘT nhóm trong [from_ms, to_ms] có phần ngoài chữ (ghi từ khi có bảng meta) — mỗi dòng: msg_id, group_id, ts,
        sender_id, sender_name, text, platform, goi_llm, chi_ghi, co_chu, bu_lan, bu_luc, du_lieu. Chỉ tin có meta: tin trước khi triển khai
        không có dấu quyết định, không phát lại (mốc bắt đầu tự nhiên — không đào lại lịch sử).
        ``platform``: chỉ tin nhận qua nền tảng đó (xử lý bù của một kênh — nhóm sinh đôi dùng chung group_id, tin Zalo không được phát
        lại vào app và ngược lại); None = mọi nền tảng."""
        where, params = "m.group_id = ? AND m.ts BETWEEN ? AND ?", [str(group_id), int(from_ms), int(to_ms)]
        if platform is not None:
            where += " AND m.platform = ?"
            params.append(str(platform))
        c = self._conn()
        c.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in c.execute(
                "SELECT m.msg_id, m.group_id, m.ts, m.sender_id, m.sender_name, m.text, m.platform, x.goi_llm, x.chi_ghi, x.co_chu, "
                "x.bu_lan, x.bu_luc, x.du_lieu FROM zalo_messages m JOIN zalo_message_meta x ON x.msg_id = m.msg_id "
                f"WHERE {where} ORDER BY m.ts", params)]
        finally:
            c.close()

    # Tên cũ.
    note_chi_ghi = note_log_only
    ung_vien_xu_ly_bu = recovery_candidates

    # -- tasks ------------------------------------------------------------
    def extract_tasks(self, m: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Heuristic task extraction from one message. Max 1 task/message."""
        text = (m.get("text") or "").strip()
        if not _is_task_like(text):
            return []
        due = _extract_due_date(text)
        snippet = re.sub(r"\s+", " ", text)[:300]
        return [{
            "msg_id": str(m.get("message_id") or ""),
            "group_id": str(m.get("chat_id") or ""),
            "group_name": m.get("group_name") or None,
            "ngay_tao": int(m.get("ts") or time.time() * 1000),
            "noi_dung": snippet,
            "danh_muc": classify(text),
            "do_uu_tien": extract_priority(text),
            "nguoi_phu_trach": self._guess_assignee(text),
            "han_xong": due,
            "status": "mở",
        }]

    @staticmethod
    def _guess_assignee(text: str) -> Optional[str]:
        # "Anh An ...", "chị Bình ..." — first Vietnamese honorific + name
        m = re.search(r"\b(anh|chị|em|mr\.?|ms\.?)\s+([A-ZĐÀ-Ỹ][\wĐà-ỹ]*(?:\s+[A-ZĐÀ-Ỹ][\wĐà-ỹ]*)?)", text or "")
        if m:
            return f"{m.group(1).capitalize()} {m.group(2)}"
        return None

    def save_task(self, t: Dict[str, Any]) -> int:
        c = self._conn()
        try:
            cur = c.execute(
                "INSERT INTO zalo_tasks (msg_id, group_id, group_name, ngay_tao, "
                "noi_dung, danh_muc, do_uu_tien, nguoi_phu_trach, han_xong, status) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    t.get("msg_id"), t.get("group_id"), t.get("group_name"),
                    t.get("ngay_tao"), t.get("noi_dung"), t.get("danh_muc"),
                    t.get("do_uu_tien", "bình thường"), t.get("nguoi_phu_trach"),
                    t.get("han_xong"), t.get("status", "mở"),
                ),
            )
            c.commit()
            return cur.lastrowid
        finally:
            c.close()

    def update_task_status(self, task_id: int, status: str) -> None:
        assert status in ("mở", "đang làm", "chờ xác nhận", "hoàn tất", "huỷ")
        c = self._conn()
        try:
            c.execute("UPDATE zalo_tasks SET status=?, updated_at=? WHERE id=?",
                      (status, int(time.time()), task_id))
            c.commit()
        finally:
            c.close()

    def report_open_tasks(self) -> List[str]:
        """Human-readable lines of open tasks, overdue first."""
        c = self._conn()
        try:
            rows = c.execute(
                "SELECT id, noi_dung, danh_muc, do_uu_tien, nguoi_phu_trach, "
                "han_xong, status, group_name FROM zalo_tasks "
                "WHERE status IN ('mở','đang làm','chờ xác nhận') "
                "ORDER BY han_xong IS NULL, han_xong, id"
            ).fetchall()
        finally:
            c.close()
        today = time.strftime("%Y-%m-%d")
        lines = []
        for (tid, nd, dm, pr, who, due, st, gname) in rows:
            flag = "🔴" if (due and due < today) else ("🟠" if (due and due == today) else "•")
            who = f" — 👤 {who}" if who else ""
            due_s = f" — ⏰ {due}" if due else ""
            g = f" [{gname}]" if gname else ""
            lines.append(f"{flag} #{tid} {g} ({dm}/{pr}){who}{due_s}: {nd[:120]} [{st}]")
        return lines


# Tên cũ của lớp (``from zalo_chat_log import ZaloChatLog``)
ZaloChatLog = ChatLog
