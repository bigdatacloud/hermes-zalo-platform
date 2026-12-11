"""câu trả lời dài bị chia đoạn cắt ngang cặp thẻ kiểu chữ.

`_split_message` cắt 1900 ký tự theo đoạn văn / dòng; một dòng dài hơn nửa trần bị cắt giữa dòng. Nếu chỗ cắt nằm giữa `**[red]…[/red]**`
(cảnh báo đỏ in đậm) thì sidecar gặp thẻ mở không có thẻ đóng ở đoạn 1 và thẻ đóng mồ côi ở đoạn 2 → Zalo hiện nguyên chữ
"[red]" / "[/red]" / "**". Sau: mỗi đoạn tự cân thẻ — thẻ còn mở thì đóng ở cuối đoạn và mở lại ở đầu đoạn sau. Test so chéo với
bản JS: không đoạn nào còn ký tự thẻ thô sau khi sidecar đổi.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_outbox import module  # noqa: E402 — nạp adapter.py với gateway giả

REPO = Path(__file__).resolve().parent.parent
split = module._split_message
LIM = module.MAX_MESSAGE_LENGTH

# một dòng cảnh báo rất dài (không có xuống dòng) → bắt buộc cắt giữa dòng, giữa vùng đỏ đậm
dong = "**[red]⚠️ CẢNH BÁO " + "mục vượt ngưỡng! · " * 160 + "hết[/red]** sau đó chữ thường."
chunks = split("Mở đầu.\n\n" + dong)
assert len(chunks) >= 2, len(chunks)
for i, c in enumerate(chunks):
    assert c.count("[red]") == c.count("[/red]"), f"đoạn {i}: thẻ đỏ lệch ({c.count('[red]')} mở / {c.count('[/red]')} đóng)"
    assert c.count("**") % 2 == 0, f"đoạn {i}: ** lẻ"
    assert len(c) <= LIM + 32, f"đoạn {i}: {len(c)} ký tự (thẻ thêm vào không được đẩy đoạn vượt trần Zalo 2000)"
joined = "".join(chunks)
assert joined.count("mục vượt ngưỡng!") == 160, "không mất / lặp chữ"
assert chunks[-1].endswith("sau đó chữ thường."), chunks[-1][-60:]

# thẻ lồng nhiều màu + đoạn không có thẻ giữ nguyên y như cũ
plain = split("a" * 50)
assert plain == ["a" * 50], plain
dai = "x" * 2500
assert split(dai) == [dai[:LIM], dai[LIM:]], "đoạn không có thẻ: không thêm gì"

# so chéo bản JS: sau khi sidecar đổi, không đoạn nào còn ký tự thẻ thô
node = shutil.which("node")
if node:
    js = ("const {markdownToZalo}=require(process.argv[1]);const a=JSON.parse(require('fs').readFileSync(0,'utf8'));"
          "process.stdout.write(JSON.stringify(a.map(t=>markdownToZalo(t))))")
    out = subprocess.run([node, "-e", js, str(REPO / "sidecar" / "markdown-to-zalo.js")], input=json.dumps(chunks),
                         capture_output=True, text=True, timeout=30, check=True).stdout
    for i, r in enumerate(json.loads(out)):
        assert "[red]" not in r["text"] and "[/red]" not in r["text"] and "**" not in r["text"], f"đoạn {i} còn thẻ thô: {r['text'][:80]}"
        if "lô vượt" in chunks[i]:
            assert any(s["st"] == "c_db342e" for s in r["styles"]), f"đoạn {i} (thuộc dòng cảnh báo) mất màu đỏ"
            assert any(s["st"] == "b" for s in r["styles"]), f"đoạn {i} (thuộc dòng cảnh báo) mất in đậm"
    print("split style tests passed (+ so chéo JS)")
else:
    print("split style tests passed (không có node — bỏ so chéo JS)")
