"""KnowledgeBase (tên cũ ZaloKnowledge, tệp cũ ``zalo_knowledge.py`` — nay là shim) — knowledge base (người / nhóm / mã / thuật ngữ)

GIỮ NGUYÊN (nơi ngoài đọc / gọi thẳng): bảng ``zalo_knowledge`` và tên cột, khoá của dict trả về (``loai``, ``ten``, ``bieu_dien``, ``mo_ta``…),
giá trị ``loai`` / trạng thái, tên khoá của ``update(**fields)`` (= tên cột). ``add()`` nhận tên tham số mới (kind, name, aliases, description,
context, source, status) lẫn tên cũ (loai, ten, bieu_dien, mo_ta, boi_canh, nguon, trang_thai — script ngoài còn gọi bằng tên này); một tham
số viết cả hai cách = TypeError.

Khi gặp định danh lạ trong tin nhắn, agent hỏi lại rồi lưu vào đây để lần sau có bối cảnh. Lưu chung tệp sổ chat (zalo_chat.db).
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

VALID_KINDS = (
    "nhân vật", "chức danh", "nhóm zalo", "đơn vị", "mã hàng",
    "thuật ngữ", "quy trình", "khách hàng", "nhà cung cấp", "khác",
)
VALID_STATUS = ("active", "cần xác nhận", "lỗi thời")


# Tên cũ của tham số add() → tên mới.
_ADD_LEGACY_KWARGS = {"loai": "kind", "ten": "name", "bieu_dien": "aliases", "mo_ta": "description", "boi_canh": "context", "nguon": "source",
                      "trang_thai": "status"}


class KnowledgeBase:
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
            CREATE TABLE IF NOT EXISTS zalo_knowledge (
              id TEXT PRIMARY KEY,
              loai TEXT NOT NULL,
              ten TEXT NOT NULL,
              bieu_dien TEXT,             -- JSON array alias (lowercase)
              mo_ta TEXT,
              boi_canh TEXT,
              nguon TEXT,
              cap_nhat INTEGER NOT NULL,
              cap_nhat_lan INTEGER NOT NULL DEFAULT 0,
              trang_thai TEXT NOT NULL DEFAULT 'active'
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_kb_loai_ten
              ON zalo_knowledge(loai, ten);
            """
        )
        c.commit()
        c.close()

    @staticmethod
    def _norm(s: str) -> str:
        return " ".join((s or "").lower().split())

    def add(
        self,
        kind: Optional[str] = None,
        name: Optional[str] = None,
        aliases: Optional[List[str]] = None,
        description: str = "",
        context: str = "",
        source: str = "",
        status: str = "active",
        **legacy: Any,
    ) -> str:
        given = {"kind": kind, "name": name, "aliases": aliases, "description": description, "context": context, "source": source,
                 "status": status}
        defaults = {"kind": None, "name": None, "aliases": None, "description": "", "context": "", "source": "", "status": "active"}
        for old_name, value in legacy.items():
            new_name = _ADD_LEGACY_KWARGS.get(old_name)
            if new_name is None:
                raise TypeError(f"add() got an unexpected keyword argument {old_name!r}")
            if given[new_name] != defaults[new_name]:
                raise TypeError(f"add(): {new_name} và {old_name} cùng có (hai cách viết của một tham số)")
            given[new_name] = value
        loai, ten, bieu_dien = given["kind"], given["name"], given["aliases"]
        mo_ta, boi_canh, nguon, trang_thai = given["description"], given["context"], given["source"], given["status"]
        if loai is None or ten is None:
            raise TypeError("add() cần kind (loai) và name (ten)")
        assert loai in VALID_KINDS, f"loai phải thuộc {VALID_KINDS}"
        assert trang_thai in VALID_STATUS
        c = self._conn()
        try:
            row = c.execute(
                "SELECT id FROM zalo_knowledge WHERE loai=? AND ten=?",
                (loai, ten),
            ).fetchone()
            if row:  # upsert semantics: same (loai, ten) -> update
                self.update(row[0], mo_ta=mo_ta, boi_canh=boi_canh,
                            bieu_dien=bieu_dien, nguon=nguon, trang_thai=trang_thai)
                return row[0]
            n = c.execute("SELECT COUNT(*) FROM zalo_knowledge").fetchone()[0]
            kid = f"KB-{n + 1:04d}"
            import json
            aliases = sorted({self._norm(a) for a in (bieu_dien or []) if a})
            aliases.append(self._norm(ten))
            c.execute(
                "INSERT INTO zalo_knowledge (id, loai, ten, bieu_dien, mo_ta, boi_canh, "
                "nguon, cap_nhat, cap_nhat_lan, trang_thai) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (kid, loai, ten, json.dumps(aliases, ensure_ascii=False),
                 mo_ta, boi_canh, nguon, int(time.time()), 0, trang_thai),
            )
            c.commit()
            return kid
        finally:
            c.close()

    def update(self, kid: str, **fields) -> None:
        allowed = {"mo_ta", "boi_canh", "bieu_dien", "nguon", "trang_thai", "ten", "loai"}
        sets, vals = [], []
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k == "bieu_dien":
                import json
                aliases = sorted({self._norm(a) for a in (v or []) if a})
                cur = self._conn()
                try:
                    old = cur.execute("SELECT bieu_dien FROM zalo_knowledge WHERE id=?", (kid,)).fetchone()
                finally:
                    cur.close()
                if old and old[0]:
                    aliases = sorted(set(json.loads(old[0])) | set(aliases))
                v = json.dumps(aliases, ensure_ascii=False)
            sets.append(f"{k}=?")
            vals.append(v)
        if not sets:
            return
        sets.append("cap_nhat=?")
        vals.append(int(time.time()))
        sets.append("cap_nhat_lan=cap_nhat_lan+1")
        vals.append(kid)
        c = self._conn()
        try:
            c.execute(f"UPDATE zalo_knowledge SET {', '.join(sets)} WHERE id=?", vals)
            c.commit()
        finally:
            c.close()

    def lookup(self, name: str) -> Optional[Dict[str, Any]]:
        """Tra theo tên chính xác (không phân biệt hoa/thường) hoặc alias."""
        q = self._norm(name)
        if not q:
            return None
        c = self._conn()
        try:
            rows = c.execute(
                "SELECT id, loai, ten, bieu_dien, mo_ta, boi_canh, nguon, "
                "cap_nhat_lan, trang_thai FROM zalo_knowledge"
            ).fetchall()
        finally:
            c.close()
        import json
        for (kid, loai, ten, alias_json, mo_ta, boi_canh, nguon, lan, st) in rows:
            aliases = set(json.loads(alias_json)) if alias_json else set()
            aliases.add(self._norm(ten))
            if q in aliases:
                return {
                    "id": kid, "loai": loai, "ten": ten,
                    "bieu_dien": sorted(aliases), "mo_ta": mo_ta or "",
                    "boi_canh": boi_canh or "", "nguon": nguon or "",
                    "cap_nhat_lan": lan, "trang_thai": st,
                }
        return None

    def list_by_type(self, loai: str) -> List[Dict[str, Any]]:
        c = self._conn()
        try:
            rows = c.execute(
                "SELECT id, ten, mo_ta, trang_thai FROM zalo_knowledge "
                "WHERE loai=? AND trang_thai!='lỗi thời' ORDER BY ten", (loai,)
            ).fetchall()
        finally:
            c.close()
        return [{"id": r[0], "ten": r[1], "mo_ta": r[2], "trang_thai": r[3]} for r in rows]

    def search(self, keyword: str) -> List[Dict[str, Any]]:
        """Tìm mờ theo từ khóa (trong ten/mo_ta/boi_canh/bieu_dien)."""
        q = f"%{self._norm(keyword)}%"
        c = self._conn()
        try:
            rows = c.execute(
                "SELECT id, loai, ten, mo_ta, boi_canh, trang_thai FROM zalo_knowledge "
                "WHERE LOWER(ten) LIKE ? OR LOWER(IFNULL(mo_ta,'')) LIKE ? "
                "OR LOWER(IFNULL(boi_canh,'')) LIKE ? OR LOWER(IFNULL(bieu_dien,'')) LIKE ? "
                "ORDER BY loai, ten LIMIT 20",
                (q, q, q, q),
            ).fetchall()
        finally:
            c.close()
        return [{"id": r[0], "loai": r[1], "ten": r[2], "mo_ta": r[3],
                 "boi_canh": r[4], "trang_thai": r[5]} for r in rows]


# Tên cũ (chat_monitor_report.py: ``from zalo_knowledge import ZaloKnowledge``; skill nhắc ``VALID_LOAI``) .
ZaloKnowledge = KnowledgeBase
VALID_LOAI = VALID_KINDS
