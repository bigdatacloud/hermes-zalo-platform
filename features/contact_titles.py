"""Danh bạ CÁCH GỌI theo mã người gửi — module generic, thuần: chỉ đọc tệp cấu hình của chính nó.

Tên hiển thị trên chat thường là "An Nguyễn" (tên trước, họ sau) → trợ lý đoán nhầm là "anh Nguyễn". Danh bạ này cho mỗi mã người gửi MỘT cách gọi
cố định ("anh An"); adapter ghi nó vào dòng ``- cach_goi: …`` của khối ngữ cảnh do hệ thống xác thực (chữ ``cach_goi`` GIỮ NGUYÊN: prompt / skill
khoá theo dòng đó). Người không có trong danh bạ → không có dòng, trợ lý gọi theo tên hiển thị.

Tên: hàm ``_cach_goi`` của adapter → ``ContactTitles.title_for``; tệp ``cach-goi.json`` →
``contact-titles.json`` (biến môi trường ``CHAT_BRIDGE_CONTACT_TITLES_FILE`` ← ``ZALO_USER_CACH_GOI_FILE``). Còn tệp cũ mà chưa có tệp mới thì
đọc tệp cũ + MỘT WARNING ``deprecated file``; cấu hình trỏ thẳng tên cũ đọc nguyên văn.

Lược đồ (mỗi khoá có hai cách viết, tên mới ← tên cũ; CẢ HAI cùng có = tệp hỏng)::

    people  ← nguoi   {"<mã người gửi>": "anh An"}
    _…                tuỳ ý (ghi chú), khoá khác bị bỏ qua

Giá trị được làm sạch: gộp khoảng trắng thành một dòng, bỏ ngoặc vuông (không giả được dòng hệ thống), tối đa 40 ký tự. Đổi tệp (mtime) →
tự nạp lại. Thiếu tệp → mọi người "không có cách gọi"; tệp hỏng → WARNING + coi như rỗng.
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

try:  # Package import in Hermes; flat import in standalone regression tests.
    from ..core.settings import config_path, env
except ImportError:  # pragma: no cover - exercised by standalone tests
    try:
        from core.settings import config_path, env
    except ImportError:  # nạp RỜI một mình (không có lõi): đọc tên mới rồi tên cũ, không cảnh báo
        def env(name: str, *legacy: str, default: Optional[str] = None) -> Optional[str]:
            for k in (name, *legacy):
                if os.environ.get(k):
                    return os.environ[k]
            return default

        def config_path(new: Path, *legacy: Path) -> Path:
            for candidate in (new, *legacy):
                if Path(candidate).exists():
                    return Path(candidate)
            return Path(new)

logger = logging.getLogger(__name__)

FILE_NAME = "contact-titles.json"
LEGACY_FILE_NAME = "cach-goi.json"
ENV_NAME = "CHAT_BRIDGE_CONTACT_TITLES_FILE"
LEGACY_ENV_NAME = "ZALO_USER_CACH_GOI_FILE"
PLUGIN_DIR = Path(__file__).resolve().parent.parent
TITLE_MAX_CHARS = 40


def _clean(title: str) -> str:
    """Một dòng, bỏ ngoặc vuông (không giả được dòng hệ thống), tối đa ``TITLE_MAX_CHARS`` ký tự."""
    return re.sub(r"[\[\]]", "", " ".join(title.split()))[:TITLE_MAX_CHARS].strip()


def parse_titles(data: Any) -> Dict[str, str]:
    """dict (đã json.loads) → ``{mã người gửi: cách gọi}``. Cả ``people`` lẫn ``nguoi`` cùng có → ValueError; thiếu cả hai → rỗng."""
    if not isinstance(data, dict):
        raise ValueError("danh bạ phải là object JSON")
    if "people" in data and "nguoi" in data:
        raise ValueError("khoá people và nguoi cùng có (hai cách viết của một khoá) — chỉ dùng một")
    people = data.get("people") if "people" in data else data.get("nguoi")
    titles: Dict[str, str] = {}
    for sender_id, title in (people or {}).items():
        if isinstance(title, str):
            cleaned = _clean(title)
            if cleaned:
                titles[str(sender_id)] = cleaned
    return titles


class ContactTitles:
    """Danh bạ cách gọi đọc từ tệp, nhớ theo (đường tệp, mtime). Dùng chung được giữa các adapter của một tiến trình."""

    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root) if root is not None else PLUGIN_DIR
        self._path: Optional[str] = None
        self._mtime: Optional[float] = None
        self._titles: Dict[str, str] = {}

    def config_file(self, root: Optional[Path] = None) -> Path:
        """Tệp danh bạ sẽ ĐỌC: biến môi trường (tên mới rồi tên cũ) nguyên văn — riêng tên ``contact-titles.json`` mà tệp chưa có thì lùi về
        ``cach-goi.json`` cùng thư mục; không đặt biến → ``<root>/contact-titles.json``, chưa có thì ``<root>/cach-goi.json``. Không có tệp nào →
        tên mới. Dùng tên cũ thì MỘT WARNING ``deprecated file``."""
        configured = env(ENV_NAME, LEGACY_ENV_NAME)
        if configured:
            primary = Path(configured).expanduser()
            legacy = primary.with_name(LEGACY_FILE_NAME) if primary.name == FILE_NAME else None
        else:
            base = Path(root) if root is not None else self.root
            primary, legacy = base / FILE_NAME, base / LEGACY_FILE_NAME
        return config_path(primary, legacy) if legacy is not None else primary

    def title_for(self, sender_id: Any, root: Optional[Path] = None, log: Any = None) -> str:
        """Cách gọi của ``sender_id`` ("" khi không có). ``root`` = thư mục gốc plugin của lớp con (mặc định thư mục gốc plugin); ``log`` =
        logger của adapter để báo tệp hỏng (mặc định logger của module)."""
        p = self.config_file(root)
        try:
            mtime = p.stat().st_mtime
        except OSError:
            self._path, self._mtime, self._titles = str(p), None, {}
            return ""
        if self._path != str(p) or self._mtime != mtime:
            titles: Dict[str, str] = {}
            try:
                titles = parse_titles(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError, AttributeError) as exc:
                (log or logger).warning("danh bạ cách gọi %s hỏng — bỏ qua: %s", p, exc)
            self._path, self._mtime, self._titles = str(p), mtime, titles
        return self._titles.get(str(sender_id), "")
