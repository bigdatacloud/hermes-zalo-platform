"""Hai hàm thuần phân loại / làm sạch tin của lõi — dùng chung cho MỌI kênh, không phụ thuộc kênh nào (chỉ thư viện chuẩn, không import module
nào của plugin nên nạp được cả kiểu gói lẫn kiểu phẳng).

- ``message_kind(msg_type)``: msgType (từ vựng của zca-js; kênh khác phát cùng từ vựng qua bảng loại → msgType ở bộ vận chuyển của nó)
  → một trong ``LEDGER_MESSAGE_KINDS`` (loại tin của sổ giám sát; lõi đổi tiếp sang từ vựng policy ở ``_policy_message_kind``);
- ``strip_media_paths(text, media)``: chữ của tin bỏ các dòng là đường dẫn tải tệp của ``media``.

Đặt ở lõi để gỡ một tính năng thì các kênh vẫn chạy; ``features/group_monitor.py`` nạp lại từ đây (giữ tên xuất ``message_kind`` / ``strip_media_paths`` / ``LEDGER_MESSAGE_KINDS``
và bí danh tên cũ ``loai_tin`` / ``chu_bo_duong_dan``).
"""
from __future__ import annotations


# msgType của zca-js (utils.getClientMessageType, dist/utils.js ~424–447) → loại tin của sổ. "chat.recommended" là danh thiếp (zca-js
# sendCard); zca-js cũng dùng msgType này cho gợi ý liên kết (action "recommened.link") — chỉ có msg_type thì không tách được, xếp danh_thiep.
# "chat.gif" (bảng GIF) xếp sticker: là tin cảm xúc, không phải ảnh chụp công việc.
_KIND_BY_MSG_TYPE = {
    "webchat": "chu",
    "chat.photo": "anh",
    "chat.doodle": "anh",
    "share.file": "tep",
    "chat.video.msg": "video",
    "chat.voice": "thoai",
    "chat.sticker": "sticker",
    "chat.gif": "sticker",
    "chat.recommended": "danh_thiep",
    "chat.link": "lien_ket",
}
LEDGER_MESSAGE_KINDS = frozenset({"chu", "anh", "tep", "video", "thoai", "sticker", "danh_thiep", "lien_ket", "khac"})


def message_kind(msg_type: str) -> str:
    """msgType của zca-js → một trong ``LEDGER_MESSAGE_KINDS``; lạ / thiếu → "khac" (vd "chat.location.new", "chat.todo")."""
    return _KIND_BY_MSG_TYPE.get(msg_type.strip(), "khac") if isinstance(msg_type, str) else "khac"


URL_PREFIX_MIN = 16   # ngưỡng tiền tố đường dẫn bị sidecar cắt bớt; ``core/adapter.py`` (``_URL_LEAK_PREFIX_LEN``) dùng cùng ngưỡng


def strip_media_paths(text: str, media: list) -> str:
    """Chữ của tin bỏ các dòng là đường dẫn của ``media`` (đường tải tệp / ảnh có chữ ký — sổ giám sát không giữ). Dòng bị sidecar cắt
    bớt (``clipText`` thêm "… [cắt bớt n ký tự]") mà phần trước dấu "…" là tiền tố của một url media cũng bỏ. Chỉ là MỘT bước: đường dẫn
    giữa dòng / không thuộc media vẫn còn — chữ ghi sổ đi qua ``text_for_ledger``."""
    if not isinstance(text, str) or not text:
        return ""
    urls = [x["url"].strip() for x in (media if isinstance(media, list) else [])
            if isinstance(x, dict) and isinstance(x.get("url"), str) and x["url"].strip()]
    if not urls:
        return text

    def is_url(entry: str) -> bool:
        if entry in urls:
            return True
        head = entry.split("…", 1)[0].rstrip()
        return len(head) >= URL_PREFIX_MIN and any(u.startswith(head) for u in urls)

    lines = text.split("\n")
    kept = [d for d in lines if not (d.strip() and is_url(d.strip()))]
    return "\n".join(kept).strip("\n") if len(kept) != len(lines) else text
