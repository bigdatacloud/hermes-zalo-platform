"""Giao diện Transport: đường nối giữa lõi cầu nối và MỘT kênh chat (không biết kênh nào, không biết tổ chức).

Lõi (ChatAdapter) chỉ nói chuyện với kênh qua giao diện này; mỗi kênh một bộ vận chuyển nằm ở `transports/<kênh>/transport.py`
(vd một tiến trình Node nói một-JSON-một-dòng trên stdin/stdout, hoặc HTTP + sổ tuần tự). Thêm kênh mới = thêm một bộ vận chuyển
thoả giao diện này, không sửa lõi.

Giao thức dữ liệu giữa lõi và bộ vận chuyển là các dict JSON:
  - lệnh đi:   `request({"op": <OPS>, ...})` → dict trả lời của đúng lệnh đó (`{"ok": true, ...}` hoặc `{"ok": false, "error": ...}`);
  - sự kiện về: bộ vận chuyển tự đẩy dict `{"event": <EVENTS>, ...}` vào `event_queue`; dict không có `event` / có `request_id` là
    trả lời lệnh, không bao giờ vào hàng đợi.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Protocol, runtime_checkable

# Các `op` hợp lệ của `request(...)`. Bộ vận chuyển nhận được op nó không hỗ trợ thì trả {"ok": false, "error": ...}, không nổ.
OPS = ("connect", "send", "send_attachment", "typing", "react", "get_group_info")

# Các `event` hợp lệ trên `event_queue`. `sidecar_exited` do bộ vận chuyển tự phát khi tiến trình / kết nối nền của nó hết đường ra
# (lõi dùng để khởi động lại); `closed`, `auth_failure`, `error`, `warning`, `reconnecting`, `reconnected`, `listener_connected` là
# trạng thái kết nối của kênh; `message` là tin đến.
EVENTS = (
    "message",
    "closed",
    "auth_failure",
    "error",
    "warning",
    "reconnecting",
    "reconnected",
    "listener_connected",
    "sidecar_exited",
)


@runtime_checkable
class Transport(Protocol):
    """Đường nối tới một kênh chat. `isinstance(x, Transport)` chỉ kiểm có ĐỦ thành viên (không kiểm chữ ký)."""

    event_queue: asyncio.Queue

    async def start(self) -> None:
        """Khởi động đường nối (mở tiến trình / kết nối nền). Gọi lần hai khi đang chạy thì dừng bản cũ trước."""

    async def stop(self) -> None:
        """Dừng đường nối; lệnh đang chờ báo lỗi ngay, không để treo tới hết giờ."""

    def alive(self) -> bool:
        """Đường nối còn chạy."""

    def is_current(self, pid: Any) -> bool:
        """`pid` là định danh của đợt chạy HIỆN TẠI (tín hiệu `sidecar_exited` của đợt cũ thì lõi bỏ qua)."""

    async def reap(self, timeout: float) -> None:
        """Đợt chạy đã hết đường ra: chờ nó dọn xong trong `timeout` giây, quá hạn thì ép dừng."""

    async def request(self, payload: Dict[str, Any], timeout: float = 120.0) -> Dict[str, Any]:
        """Gửi một lệnh (`payload["op"]` thuộc OPS) và chờ ĐÚNG câu trả lời của nó."""
