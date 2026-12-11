"""Đọc cấu hình có tên cũ: biến môi trường và tệp cấu hình.

Đợt tổng quát hoá cầu nối đổi tên sang tiếng Anh, không gắn tổ chức; tên cũ vẫn chạy qua lớp này và ghi MỘT dòng WARNING mỗi tên cũ mỗi tiến trình:
    deprecated env <CŨ> → <MỚI>      (chỉ có tên cũ: đang đọc tên cũ)
    deprecated file <CŨ> → <MỚI>
Có CẢ tên mới lẫn tên cũ thì tên mới thắng; tên cũ mà mang giá trị KHÁC (hoặc tệp cũ còn nằm cạnh tệp mới) bị bỏ qua nên ghi thêm MỘT dòng
mỗi tên cũ mỗi tiến trình — người vận hành sửa tên cũ sau khi tên mới đã có là sửa vào chỗ không ai đọc:
    deprecated env <CŨ> ignored (<MỚI> set)
    deprecated file <CŨ> ignored (<MỚI> exists)
Chỉ nêu TÊN, không bao giờ giá trị (so giá trị trong bộ nhớ). Cùng giá trị thì im: script cấp khoá cố ý ghi cả hai tên trong thời gian chuyển tiếp.
Không phụ thuộc mô-đun nào khác của plugin nên nạp được cả hai đường: `from .core.settings import env` (trong gói Hermes) và
`from core.settings import env` (test nạp phẳng, gốc repo đã nằm trên sys.path).
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from string import Formatter
from typing import Optional

logger = logging.getLogger(__name__)

_warned: set[tuple[str, str]] = set()
_lock = threading.Lock()


def _first_time(key: tuple[str, str]) -> bool:
    """True đúng một lần mỗi khoá mỗi tiến trình (cho tới `reset_warnings`)."""
    with _lock:
        if key in _warned:
            return False
        _warned.add(key)
        return True


def _seen(key: tuple[str, str]) -> bool:
    """Khoá đã được `_first_time` ghi nhận chưa (để khỏi dò đĩa lại cho tên đã cảnh báo)."""
    with _lock:
        return key in _warned


def _warn_once(kind: str, old: str, new: str) -> None:
    if _first_time((kind, old)):
        logger.warning("deprecated %s %s → %s", kind, old, new)


def _warn_ignored(kind: str, old: str, new: str, state: str) -> None:
    """Tên cũ `old` còn đó nhưng KHÔNG ai đọc vì `new` thắng (state: "set" cho biến, "exists" cho tệp)."""
    if _first_time((f"{kind}-ignored", old)):
        logger.warning("deprecated %s %s ignored (%s %s)", kind, old, new, state)


def warn_legacy_ignored(name: str, *legacy: str) -> None:
    """Gọi khi tên mới `name` ĐÃ đặt (nơi gọi tự định nghĩa "đã đặt": họ `key in os.environ` tính cả giá trị rỗng): mỗi tên cũ có giá trị
    không rỗng mà KHÁC giá trị tên mới thì ghi một WARNING ``deprecated env <CŨ> ignored (<MỚI> set)`` mỗi tên mỗi tiến trình. Tên mới
    chưa đặt thì không làm gì (nơi gọi tự đọc tên cũ). Chỉ nêu tên; giá trị chỉ so trong bộ nhớ."""
    new_value = os.environ.get(name)
    if new_value is None:
        return
    for old in legacy:
        old_value = os.environ.get(old)
        if old_value and old_value != new_value:
            _warn_ignored("env", old, name, "set")


def reset_warnings() -> None:
    """Cho test: quên các tên cũ đã cảnh báo để ca sau thấy lại cảnh báo."""
    with _lock:
        _warned.clear()


def env(name: str, *legacy: str, default: str | None = None) -> str | None:
    """Giá trị biến môi trường `name`; không có thì thử lần lượt các tên cũ `legacy` (kèm cảnh báo một lần); không có nữa thì `default`.

    Biến đặt NHƯNG RỖNG coi như chưa đặt (như `os.getenv(X) or default`): tên mới rỗng thì rơi xuống tên cũ, rồi `default`.
    """
    found = env_name(name, *legacy)
    return os.environ.get(found) or default


def env_name(name: str, *legacy: str) -> str:
    """TÊN biến mà `env(name, *legacy)` đọc: tên đầu tiên có giá trị (rỗng = chưa đặt), dùng tên cũ thì cảnh báo một lần như `env()`;
    không tên nào có giá trị thì trả `name`. Cho nơi tự đọc biến theo TÊN ta đưa (vd Hermes đọc ``allowed_users_env`` /
    ``cron_deliver_env_var`` của một nền tảng) — đưa đúng tên đang đặt thì nơi đó thấy cùng giá trị với plugin.

    Tên mới có giá trị mà tên cũ mang giá trị KHÁC → tên mới thắng, thêm một WARNING "ignored" cho tên cũ (`warn_legacy_ignored`)."""
    if os.environ.get(name):
        warn_legacy_ignored(name, *legacy)
        return name
    for old in legacy:
        if os.environ.get(old):
            _warn_once("env", old, name)
            return old
    return name


def config_path(new: Path, *legacy: Path) -> Path:
    """Tệp cấu hình đầu tiên tồn tại trong (`new`, *`legacy`); dùng tệp tên cũ thì cảnh báo một lần; không tệp nào có thì trả `new`.

    Giá trị trả về dùng để ĐỌC. Nơi GHI luôn ghi vào `new` (không ghi vào tệp tên cũ), để tệp tên cũ tự lùi dần.
    Tệp mới đã có mà tệp cũ còn nằm đó → tệp mới thắng, thêm một WARNING ``deprecated file <CŨ> ignored (<MỚI> exists)`` mỗi tệp cũ mỗi
    tiến trình (sửa tệp cũ lúc này là sửa vào chỗ không ai đọc); không so nội dung. Tệp cũ đã cảnh báo thì không dò lại.
    """
    new = Path(new)
    if new.exists():
        for old in legacy:
            old = Path(old)
            if not _seen(("file-ignored", str(old))) and old.exists():
                _warn_ignored("file", str(old), str(new), "exists")
        return new
    for old in legacy:
        old = Path(old)
        if old.exists():
            _warn_once("file", str(old), str(new))
            return old
    return new


TEXTS_FILE_ENV = "CHAT_BRIDGE_TEXTS_FILE"


def data_root() -> str:
    """Gốc dữ liệu của container Hermes (KHÔNG phải HERMES_HOME: biến đó đổi theo profile, còn đây là chỗ mọi tiến trình dùng chung)."""
    return os.environ.get("CHAT_BRIDGE_DATA_ROOT", "").strip().rstrip("/") or "/opt/data"


def text(key: str, default: str) -> str:
    """Câu hiện ra cho người dùng: lấy ở tệp JSON ``CHAT_BRIDGE_TEXTS_FILE`` ({"<key>": "<câu>"}); không có tệp / khoá → câu mặc định.
    Tệp hỏng hay câu thiếu chỗ điền ({...}) của câu mặc định thì dùng câu mặc định — sai cấu hình không được làm vỡ đường gửi."""
    path = os.environ.get(TEXTS_FILE_ENV, "").strip()
    if not path:
        return default
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        value = raw.get(key, default)
    except (OSError, ValueError, AttributeError):
        if _first_time(("texts", path)):
            logger.warning("%s: cannot read %s - using built-in texts", TEXTS_FILE_ENV, path)
        return default
    if not isinstance(value, str) or not value.strip() or _fields(value) != _fields(default):
        if _first_time(("texts-key", key)):
            logger.warning("%s: text %s is invalid (placeholders must match) - using the built-in one", TEXTS_FILE_ENV, key)
        return default
    return value


def _fields(template: str) -> Optional[set]:
    try:
        return {name for _, name, _, _ in Formatter().parse(template) if name is not None}
    except ValueError:
        return None
