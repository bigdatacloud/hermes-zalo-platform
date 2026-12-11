"""Nhận dạng giữa lõi cầu nối và một kênh chat: tệp đối chiếu ID (IdentityMap), bảng bí danh số (AliasStore), hàm sinh bí danh (numeric_alias).

Lõi và adapter dùng ID SỐ (kiểu cũ của kênh chat đầu tiên) cho cuộc trò chuyện, người và tin; kênh nào có ID khác dạng (chuỗi) thì bộ vận chuyển
của kênh đó dịch ở ranh giới bằng hai thứ ở đây:
- ``IdentityMap``: tệp JSON ``{"groups": {"<ID chat cũ>": "<ID cuộc trò chuyện của kênh>"}, "users": {"<ID chat cũ>": "<ID tài khoản của kênh>"}}``.
  Cuộc trò chuyện / người đã khai ở đây dùng LUÔN ID chat cũ → cấu hình theo nhóm không đổi. Tệp tên cũ (khoá ``nhom`` / ``nguoi``) vẫn đọc được.
  Hai ID chat cũ cùng trỏ một ID của kênh (một người hai tài khoản ở kênh chat cũ): **dòng đầu = ID chuẩn** khi tra ngược (``_reverse``).
- ``AliasStore``: cái chưa khai thì có bí danh số tất định ``numeric_alias`` (tiền tố + 18 chữ số từ SHA-256), lưu sqlite để tra ngược.

Tiền tố bí danh (``9`` cuộc trò chuyện, ``7`` người, ``8`` tin) và thuật toán KHÔNG đổi: route đang chạy có thể đã ghi bí danh này.
Mô-đun không biết kênh nào và không đọc biến môi trường — đường tệp do bộ vận chuyển tiêm vào (tên biến thuộc kênh).
Nạp được cả hai đường: ``from .core.identity import ...`` (trong gói Hermes) và ``from core.identity import ...`` (test nạp phẳng).
"""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

try:
    from .settings import config_path
except ImportError:  # nạp rời tệp, không qua gói `core`
    from core.settings import config_path  # type: ignore

logger = logging.getLogger(__name__)


def numeric_alias(prefix: str, raw: str) -> str:
    """Bí danh số 19 chữ số, tất định: prefix + 18 chữ số từ SHA-256 của ID gốc."""
    n = int.from_bytes(hashlib.sha256(raw.encode("utf-8")).digest()[:8], "big") % 10**18
    return f"{prefix}{n:018d}"


def normalize_identity(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Nội dung tệp đối chiếu ở dạng khoá tiếng Anh: ``groups`` / ``users`` — khoá mới thắng, thiếu thì lấy khoá cũ (``nhom`` / ``nguoi``);
    khoá khác (ghi chú) giữ nguyên. MỘT nơi quyết định quy tắc này cho cả bộ đọc (``IdentityMap``) lẫn công cụ ghi tệp."""
    out = {k: v for k, v in raw.items() if k not in ("nhom", "nguoi")}
    for new_key, old_key in (("groups", "nhom"), ("users", "nguoi")):
        got = raw.get(new_key)
        out[new_key] = dict(got if got is not None else (raw.get(old_key) or {}))
    return out


def _entries(section: Dict[str, Any]) -> Dict[str, str]:
    """Các dòng của một mục; khoá bắt đầu bằng ``_`` là ghi chú, bỏ qua."""
    return {str(k): str(v) for k, v in section.items() if not str(k).startswith("_")}


def _reverse(section: Dict[str, str]) -> Dict[str, str]:
    """Bảng tra ngược ID của kênh → ID chat cũ. Hai khoá cùng trỏ một giá trị (một người có hai tài khoản ở kênh chat cũ cùng một tài khoản của kênh)
    thì GIỮ DÒNG ĐẦU: **dòng đầu = ID chuẩn** — ID mà lõi, cấu hình và skill thấy cho người / nhóm đó. Dòng sau chỉ dùng chiều xuôi
    (tag theo ID cũ thứ hai vẫn tới đúng tài khoản của kênh). Ghi tệp: đặt ID chuẩn lên trước."""
    out: Dict[str, str] = {}
    for k, v in section.items():
        out.setdefault(v, k)
    return out


class IdentityMap:
    """Tệp đối chiếu ID: ``groups`` (ID chat cũ → ID cuộc trò chuyện của kênh) và ``users`` (ID chat cũ → ID tài khoản của kênh).

    ``path`` là tệp tên mới (nơi GHI); ``legacy`` là các tệp tên cũ chỉ để ĐỌC khi tệp mới chưa có (một dòng WARNING mỗi tệp cũ mỗi tiến
    trình, qua ``core.settings.config_path``). Tự nạp lại khi tệp đổi — kể cả khi người vận hành thêm tệp tên mới lúc đang chạy;
    tệp hỏng → giữ bản đã nạp tốt (hoặc rỗng) + WARNING; tệp biến mất → rỗng."""

    def __init__(self, path: Union[str, Path], *legacy: Union[str, Path]) -> None:
        self.path = Path(path)
        self.legacy: Tuple[Path, ...] = tuple(Path(p) for p in legacy)
        self._sig: Any = None
        self.groups: Dict[str, str] = {}
        self.users: Dict[str, str] = {}
        self._groups_rev: Dict[str, str] = {}
        self._users_rev: Dict[str, str] = {}

    def reload(self) -> None:
        src = config_path(self.path, *self.legacy)
        try:
            st = src.stat()
        except OSError:
            if self._sig is not None:
                self._sig = None
                self.groups, self.users, self._groups_rev, self._users_rev = {}, {}, {}, {}
            return
        sig = (str(src), st.st_mtime_ns, st.st_size)
        if sig == self._sig:
            return
        try:
            norm = normalize_identity(json.loads(src.read_text(encoding="utf-8")))
            groups = _entries(norm["groups"])
            users = _entries(norm["users"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s hỏng (%s) — giữ bản cũ", src.name, exc)
            self._sig = sig
            return
        self._sig = sig
        self.groups, self.users = groups, users
        self._groups_rev = _reverse(groups)
        self._users_rev = _reverse(users)

    def chat_for_conversation(self, conv_id: str) -> Optional[str]:
        """ID chat cũ của một cuộc trò chuyện của kênh (None nếu chưa khai)."""
        self.reload()
        return self._groups_rev.get(conv_id)

    def conversation_for_chat(self, chat_id: str) -> Optional[str]:
        """ID cuộc trò chuyện của kênh ứng với một ID chat cũ (None nếu chưa khai)."""
        self.reload()
        return self.groups.get(chat_id)

    def chat_user_for_account(self, user_id: str) -> Optional[str]:
        """ID người kiểu chat cũ của một tài khoản của kênh (None nếu chưa khai)."""
        self.reload()
        return self._users_rev.get(user_id)

    def account_for_chat_user(self, uid: str) -> Optional[str]:
        """ID tài khoản của kênh ứng với một ID người kiểu chat cũ (None nếu chưa khai)."""
        self.reload()
        return self.users.get(uid)


class AliasStore:
    """Bí danh số ↔ ID gốc của kênh (cuộc trò chuyện ``c``, người ``u``, tin ``m``), lưu sqlite. Đối chiếu (IdentityMap) đi trước bí danh."""

    def __init__(self, db_path: Union[str, Path], identity_map: IdentityMap) -> None:
        self.identity_map = identity_map
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(db_path), check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS ids (alias TEXT PRIMARY KEY, kind TEXT NOT NULL, app_id TEXT NOT NULL, conv TEXT)")
        self._db.execute("CREATE INDEX IF NOT EXISTS ids_app ON ids(kind, app_id)")
        self._db.commit()

    def _put(self, alias: str, kind: str, app_id: str, conv: Optional[str] = None) -> str:
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO ids(alias, kind, app_id, conv) VALUES (?,?,?,?)", (alias, kind, app_id, conv))
            self._db.commit()
        return alias

    def _get(self, alias: str, kind: str) -> Optional[Tuple[str, Optional[str]]]:
        with self._lock:
            r = self._db.execute("SELECT app_id, conv FROM ids WHERE alias = ? AND kind = ?", (alias, kind)).fetchone()
        return (r[0], r[1]) if r else None

    def chat(self, conv_id: str) -> str:
        """ID chat (kiểu số) của một cuộc trò chuyện của kênh."""
        return self.identity_map.chat_for_conversation(conv_id) or self._put(numeric_alias("9", conv_id), "c", conv_id)

    def conv(self, chat_id: str) -> Optional[str]:
        """ID cuộc trò chuyện của kênh ứng với một ID chat; None nếu chưa từng thấy."""
        got = self.identity_map.conversation_for_chat(str(chat_id))
        if got:
            return got
        r = self._get(str(chat_id), "c")
        return r[0] if r else None

    def user(self, user_id: str) -> str:
        """ID người (kiểu số) của một tài khoản của kênh."""
        return self.identity_map.chat_user_for_account(user_id) or self._put(numeric_alias("7", user_id), "u", user_id)

    def app_user(self, uid: str) -> Optional[str]:
        """ID tài khoản của kênh ứng với một ID người kiểu số; None nếu chưa từng thấy."""
        got = self.identity_map.account_for_chat_user(str(uid))
        if got:
            return got
        r = self._get(str(uid), "u")
        return r[0] if r else None

    def msg(self, msg_id: str, conv_id: str) -> str:
        """ID tin (kiểu số) của một tin của kênh trong cuộc trò chuyện ``conv_id``."""
        return self._put(numeric_alias("8", msg_id), "m", msg_id, conv_id)

    def app_msg(self, alias: str) -> Optional[Tuple[str, Optional[str]]]:
        """(ID tin của kênh, ID cuộc trò chuyện) ứng với một ID tin kiểu số; None nếu chưa từng thấy."""
        return self._get(str(alias), "m")

    def close(self) -> None:
        with self._lock:
            self._db.close()
