"""Tin THOẠI Zalo (msg_type chat.voice) → sự kiện VOICE có tệp âm thanh để gateway Hermes tự chép chữ (khối `stt` của profile).

Trước đây tin thoại tới trợ lý chỉ là một đường link
(sidecar đặt href vào text / media), gateway không chép chữ.
"""
import asyncio
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_inbound_dispatch import mo, ok, dem, SX  # noqa: E402
from test_send_outbox import module  # noqa: E402

VOICE = "https://voice-stal-3.zdn.vn/gr/a/b/voice.m4a"
module._core.MessageType = types.SimpleNamespace(TEXT="text", VOICE="voice")


def tin_thoai(mid, url=VOICE, text=None):
    return {"chat_id": SX, "chat_type": "group", "group_name": "Kho", "sender_id": "123", "sender_name": "Người gửi",
            "message_id": mid, "msg_type": "chat.voice", "text": url if text is None else text,
            "media": [{"type": "link", "url": url}], "is_self": False, "was_mentioned": True, "implicit_mention": False, "quote": None}


async def main() -> int:
    tai = []

    async def tai_gia(url, ext=".ogg", retries=2):
        tai.append((url, ext))
        return "/opt/data/cache/audio/a" + ext

    module._core._cache_audio_from_url = tai_gia
    a = mo()
    await a._process_message(tin_thoai("v1"))
    ev = a.events[-1] if a.events else None
    ok(ev is not None, "tin thoại có tag → gọi trợ lý")
    ok(getattr(ev, "message_type", None) == "voice", "message_type = VOICE")
    ok(getattr(ev, "media_urls", None) == ["/opt/data/cache/audio/a.m4a"], "tệp âm thanh đã tải về cache, đúng đuôi .m4a")
    ok(getattr(ev, "media_types", None) == ["audio/mp4"], "media_types audio/mp4")
    ok(VOICE not in getattr(ev, "text", ""), "đường link tin thoại không còn trong chữ gửi trợ lý")
    ok(tai == [(VOICE, ".m4a")], "tải đúng URL tin thoại một lần")
    ok(module._policy_has_text(tin_thoai("x")), "tin thoại tính là có nội dung (lời nói) cho luật has_text")

    # tải hỏng → vẫn giao tin (chữ báo không nghe được), không làm rơi tin
    async def tai_hong(url, ext=".ogg", retries=2):
        raise OSError("mạng")

    module._core._cache_audio_from_url = tai_hong
    await a._process_message(tin_thoai("v2"))
    ev = a.events[-1]
    ok(getattr(ev, "message_type", None) == "text" and "không tải được tin thoại" in ev.text, "tải hỏng → tin chữ báo rõ, không rơi")

    # gateway không có hàm tải (bản Hermes cũ) → như tải hỏng
    module._core._cache_audio_from_url = None
    await a._process_message(tin_thoai("v3"))
    ok("không tải được tin thoại" in a.events[-1].text, "không có hàm tải → báo rõ")

    # tin không phải thoại: không đụng
    module._core._cache_audio_from_url = tai_gia
    tai.clear()
    m = tin_thoai("p1", url="https://photo-stal-2.zdn.vn/gr/jpg/a.jpg", text="lô 12")
    m["msg_type"] = "chat.photo"
    await a._process_message(m)
    ok(tai == [] and getattr(a.events[-1], "message_type", None) == "text", "ảnh không bị coi là tin thoại")
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
