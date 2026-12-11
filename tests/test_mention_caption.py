"""Tag người trong tin gửi đi (trợ lý tag "giống như đang chat trên Zalo") — phần Python của adapter.

Token `<@UID:Tên>` đi nguyên qua adapter tới sidecar (markdown-to-zalo.js đổi thành "@Tên" + tag thật, test tests/mention.test.js).
Ở đây giữ ba điều:
  1. Chú thích ảnh / tệp (`_strip_markdown`, không qua bộ chuyển JS, không mang tag) không để lộ token thô: chỉ còn "@Tên".
  2. Bộ chia tin dài + đổi bảng (`_split_message` / `_tables_to_text`) không cắt vỡ token — kể cả token nằm trong ô bảng.
  3. Luật nhận token ở Python và JS là MỘT (so chuỗi regex hai bên).
Chạy: python tests/test_mention_caption.py
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_outbox import module  # noqa: E402 — nạp adapter.py với gateway giả

REPO = Path(__file__).resolve().parent.parent
strip = module._strip_markdown
split = module._split_message

# 1. chú thích: token → "@Tên"; token sai luật giữ nguyên chữ
assert strip("Nhờ <@8000000000000000114:Khôi> xem **file**") == "Nhờ @Khôi xem file"
assert strip("<@8000000000000000114:Khôi> <@8000000000000000309:Đệ>") == "@Khôi @Đệ"
for s in ("<@-1:All>", "<@123:Khôi>", "<@8000000000000000114:>"):
    assert strip(s) == s, s
# câu im lặng không bị ảnh hưởng
assert module._is_silent_response("NO_REPLY") is True

# 2. chia tin + bảng: token còn nguyên
bang = "| Việc | Người |\n|---|---|\n| Xem bảng | <@8000000000000000114:Khôi> |"
doan = split(bang)
assert doan == ["▸ Xem bảng — Người: <@8000000000000000114:Khôi>"], doan
dai = "\n\n".join([f"Dòng {i} " + "x" * 80 for i in range(60)] + ["Nhờ <@8000000000000000114:Khôi> <@8000000000000000309:Đệ> cập nhật."])
ds = split(dai)
assert len(ds) > 1
assert any("<@8000000000000000114:Khôi> <@8000000000000000309:Đệ>" in d for d in ds), "token nằm nguyên trong một đoạn"

# 3. một luật cho cả hai bên
js = (REPO / "sidecar" / "markdown-to-zalo.js").read_text(encoding="utf-8")
m = re.search(r"const MENTION_RE = /(.+)/g;", js)
assert m, "không thấy MENTION_RE trong markdown-to-zalo.js"
assert m.group(1) == module._MENTION_TOKEN_RE.pattern, (m.group(1), module._MENTION_TOKEN_RE.pattern)

print("mention caption tests passed")
