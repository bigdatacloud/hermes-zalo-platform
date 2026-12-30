"""Danh sách cuộc trò chuyện KHÔNG nhận gì từ trợ lý trên một nền tảng (chữ, tệp, cảm xúc, đang gõ) — trợ lý vẫn đọc tin như thường.

Tệp ``outbound-deny.json`` ở gốc plugin (hoặc đường trong ``CHAT_OUTBOUND_DENY_FILE``)::

    {"version": 1, "platforms": {"workchat": {"chat_ids": ["<chat_id hoặc ID cuộc trò chuyện của kênh>"]}}}

- Một nền tảng một danh sách: cùng một ID ở nhóm sinh đôi (hai nền tảng chung chat_id) chỉ bị chặn ở nền tảng được khai.
- Đọc lại khi tệp đổi (mtime + cỡ), không cần khởi động lại. Không có tệp = không chặn gì.
- Tệp vừa sửa bị hỏng → giữ danh sách đọc được lần trước (không mở chặn). Hỏng ngay từ đầu → không chặn, ``error`` nêu lý do.
- Lõi không biết nơi dùng: ID, tên nền tảng đều nằm trong tệp.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

FILE_NAME = "outbound-deny.json"
ENV_FILE = "CHAT_OUTBOUND_DENY_FILE"
PLUGIN_DIR = Path(__file__).resolve().parent.parent
REASON_PREFIX = "BLOCKED_BY_OUTBOUND_DENY"
_LOCK = threading.Lock()
_LOADED: Dict[str, Any] = {"path": None, "sig": None, "cfg": None}
_EMPTY: Dict[str, Any] = {"platforms": {}, "error": None}


def deny_file() -> Path:
    return Path(os.getenv(ENV_FILE) or str(PLUGIN_DIR / FILE_NAME))


def parse(text: str) -> Dict[str, Any]:
    doc = json.loads(text)
    if not isinstance(doc, dict) or doc.get("version") != 1:
        raise ValueError("cần object có version = 1")
    plats = doc.get("platforms") or {}
    if not isinstance(plats, dict):
        raise ValueError("platforms phải là object")
    out: Dict[str, frozenset] = {}
    for name, entry in plats.items():
        ids = (entry or {}).get("chat_ids") if isinstance(entry, dict) else None
        if not isinstance(ids, list) or not all(isinstance(x, (str, int)) for x in ids):
            raise ValueError(f"platforms.{name}.chat_ids phải là danh sách ID")
        out[str(name)] = frozenset(str(x).strip() for x in ids if str(x).strip())
    return {"platforms": out, "error": None}


def load() -> Dict[str, Any]:
    path = deny_file()
    with _LOCK:
        if _LOADED["path"] != str(path):
            _LOADED.update(path=str(path), sig=None, cfg=None)
        try:
            st = path.stat()
        except FileNotFoundError:
            _LOADED.update(sig=None, cfg=None)
            return dict(_EMPTY)
        except OSError as exc:
            prev = _LOADED["cfg"]
            return prev if prev else {**_EMPTY, "error": f"không đọc được {path}: {exc}"}
        sig = (st.st_mtime_ns, st.st_size)
        if sig == _LOADED["sig"] and _LOADED["cfg"] is not None:
            return _LOADED["cfg"]
        try:
            cfg = parse(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            prev = _LOADED["cfg"]
            cfg = {**prev, "error": f"{path} vừa sửa bị hỏng ({exc}) — giữ danh sách trước"} if prev and prev.get("platforms") else \
                {**_EMPTY, "error": f"{path} hỏng ({exc}) — không chặn gì"}
        _LOADED.update(sig=sig, cfg=cfg)
        return cfg


def blocked(platform: str, chat_ids: Iterable[Any], cfg: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Lý do chặn (bắt đầu ``BLOCKED_BY_OUTBOUND_DENY:``) nếu một trong ``chat_ids`` nằm trong danh sách của ``platform``; không thì None."""
    cfg = cfg or load()
    deny = (cfg.get("platforms") or {}).get(str(platform))
    if not deny:
        return None
    for c in chat_ids:
        if c is not None and str(c).strip() in deny:
            return f"{REASON_PREFIX}: cuộc trò chuyện {str(c).strip()} không nhận tin từ trợ lý trên {platform} ({deny_file().name})"
    return None
