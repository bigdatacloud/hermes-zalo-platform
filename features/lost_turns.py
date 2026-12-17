"""Lượt bị mất khi tiến trình chết giữa chừng (Hermes ≥ 1.0) — mở lại cuộc chat đang bị tạm dừng.

Hermes ≥ 1.0 không tự chạy lại lượt dở: nó đánh dấu bản ghi là ``unknown`` và GIỮ mọi tin sau đó của cuộc chat trong hàng đợi tới khi có người
gõ ``/discard``. Trong nhóm, người dùng không biết lệnh đó (và câu báo tiếng Anh bị bộ lọc nhóm chặn) → nhóm im hẳn. Mô-đun này làm đúng việc
của ``/discard`` cho kênh của mình: xác nhận lượt mất (KHÔNG chạy lại — công cụ của lượt đó có thể đã ghi dữ liệu), hàng đợi chạy tiếp. Báo
người hỏi và người quản trị là việc của adapter.

Điểm nhạy phiên bản (Hermes 1.0.x): ``runner.session_authorities`` / ``session_authority``, ``authority_persistence(...).admissions.list_unknown``,
``resolve_unknown_as_owner`` — cùng các hàm mà ``gateway/slash_commands_session.discard_lost_turns`` dùng. Hermes < 1.0: không có gì để làm.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, List, Optional

logger = logging.getLogger(__name__)
_BODY_MARK = "[Nội dung tin nhắn]"


@dataclass(frozen=True)
class LostTurn:
    admission_id: str
    chat_id: str
    chat_type: str
    chat_name: str
    message_id: str
    user_name: str
    text: str                       # phần chữ người dùng gõ (không có khối ngữ cảnh)
    reply_expected: Optional[bool]
    timestamp: str                  # ISO, giờ gửi của tin
    released: bool                  # cuộc chat đã được mở lại
    answered: bool = False          # câu trả lời đã có sẵn, Hermes gửi nốt
    error: str = ""


def supported(runner: Any) -> bool:
    return runner is not None and (getattr(runner, "session_authorities", None) is not None
                                   or getattr(runner, "session_authority", None) is not None)


def _authorities(runner: Any) -> List[Any]:
    registry = getattr(runner, "session_authorities", None)
    if registry is not None:
        return list(registry.serving())
    one = getattr(runner, "session_authority", None)
    return [one] if one is not None else []


def _describe(row: Any, *, released: bool, answered: bool = False, error: str = "") -> LostTurn:
    native = (row.payload or {}).get("native_text_v1") or {}
    source, event = native.get("source") or {}, native.get("event") or {}
    text = str((row.payload or {}).get("text") or "")
    if _BODY_MARK in text:
        text = text.split(_BODY_MARK, 1)[1]
    return LostTurn(admission_id=str(row.admission_id), chat_id=str(source.get("chat_id") or ""),
                    chat_type=str(source.get("chat_type") or ""), chat_name=str(source.get("chat_name") or ""),
                    message_id=str(event.get("message_id") or row.request_id or ""), user_name=str(source.get("user_name") or ""),
                    text=" ".join(text.split()), reply_expected=event.get("reply_expected"),
                    timestamp=str(native.get("timestamp") or ""), released=released, answered=answered, error=error)


async def release(runner: Any, platform: str) -> List[LostTurn]:
    """Mở lại mọi cuộc chat của ``platform`` đang bị tạm dừng vì lượt mất. Trả các lượt đã xử (``released``) và lượt không mở được (``error``)."""
    from gateway.session_contract import SessionRef
    from gateway.session_persistence import authority_persistence
    from gateway.session_unattended_unknown import is_unattended

    out: List[LostTurn] = []
    for authority in _authorities(runner):
        rows = await asyncio.to_thread(authority_persistence(authority).admissions.list_unknown)
        for row in rows:
            native = (row.payload or {}).get("native_text_v1") or {}
            if str((native.get("source") or {}).get("platform") or "") != platform:
                continue
            if is_unattended({"principal_id": row.principal_id, "payload": row.payload}):
                continue   # việc tự động: Hermes tự kết thúc
            sid = row.target_session_id
            answered = row.admission_id in (getattr(authority, "pending_results", None) or {})
            try:
                if sid not in authority.sessions:   # như /discard: cuộc chat chưa được dựng lại sau khi khởi động → công bố đường của nó trước
                    from gateway.session_envelope import restore_native_source
                    authority._publish_route(restore_native_source(row.payload, runner), sid, native.get("route"))
                await authority.resolve_unknown_as_owner(SessionRef(authority.profile_id, sid), row.admission_id, row.generation)
            except Exception as exc:  # noqa: BLE001 — một cuộc chat không mở được không chặn cuộc chat khác
                logger.warning("lượt mất %s: chưa mở lại được cuộc chat: %s: %s", row.admission_id, type(exc).__name__, exc)
                out.append(_describe(row, released=False, error=type(exc).__name__))
                continue
            out.append(_describe(row, released=True, answered=answered))
    return out
