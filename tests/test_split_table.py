"""câu trả lời dài có bảng Markdown.

Trước: `_split_message` cắt 1900 ký tự trên Markdown THÔ — bảng bị cắt ngang thì đoạn sau không còn dòng tiêu đề + dòng kẻ, sidecar
không nhận ra bảng và gửi nguyên ký tự `|` vào nhóm; mỗi dòng bảng khi đổi sang chữ Zalo lặp lại tên cột ("▸ 1 — Cột B: 2"), nên đoạn
đã đổi có thể vượt trần 2000 ký tự của Zalo. Sau: đổi bảng sang chữ Zalo TRƯỚC khi cắt (cùng luật với sidecar/markdown-to-zalo.js —
test so chéo với bản JS), rồi mới cắt theo dòng.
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
to_text = module._tables_to_text

# ---- bảng dài 80 dòng, tên cột dài: mỗi đoạn không còn "|" thô, không vượt trần, đủ dòng, đúng một lần
head = "| Mã | Nhóm / khu | Số lượng còn phải làm | Hạn giao |\n|---|---|---|---|\n"
rows = [f"| SP{i:03d} | Khu {'AB'[i % 2]} | {i * 7} cái | {1 + i % 28:02d}/11 |" for i in range(80)]
text = "Báo cáo việc còn lại:\n\n" + head + "\n".join(rows) + "\n\nGhi chú cuối."
chunks = split(text)
assert len(chunks) >= 2, chunks
for c in chunks:
    assert len(c) <= module.MAX_MESSAGE_LENGTH, len(c)
    assert not any(line.lstrip().startswith("|") for line in c.splitlines()), f"O-5: còn '|' thô trong đoạn:\n{c[:300]}"
joined = "\n".join(chunks)
for i in range(80):
    assert joined.count(f"▸ SP{i:03d} — ") == 1, f"dòng SP{i:03d} phải có đúng một lần"
assert "Nhóm / khu: Khu B" in joined, "tên cột đi kèm từng ô"
assert chunks[0].startswith("Báo cáo việc còn lại:") and chunks[-1].endswith("Ghi chú cuối.")
# thứ tự giữ nguyên — đoạn ngắn đứng trước một đoạn dài > trần từng bị đẩy XUỐNG sau phần đầu của đoạn dài
order = [joined.index(f"▸ SP{i:03d} — ") for i in range(80)]
assert order == sorted(order), "các dòng phải giữ thứ tự"
dai = "x" * 2500
c2 = split("Mở đầu ngắn.\n\n" + dai + "\n\nKết.")
assert c2[0] == "Mở đầu ngắn." and c2[-1].endswith("Kết.") and "".join(c2[1:]).replace("\n", "").startswith("x"), c2[:1]

# ---- không phải bảng thật (không có dòng kẻ) → giữ nguyên; chữ thường → giữ nguyên
for s in ["Số đơn | khu", "a | b\nc | d", "Không có bảng.\n\nHai đoạn.", "**đậm** và *nghiêng*"]:
    assert to_text(s) == s, s
assert split("ngắn") == ["ngắn"]

# ---- so chéo với bản JS (một luật, hai nơi chạy): cùng đầu vào → cùng chữ
mau = [head + "\n".join(rows[:3]),
       "| A | B |\n|:--|--:|\n| 1 | 2 |\n| 3 | |",
       "Trước\n| X | Y | Z |\n| --- | --- | --- |\n| **đậm** | y | z |\nSau",
       "| chỉ | tiêu đề |\n|---|---|",
       "| A | B |\n|---|---|\n| 1 | 2 |\n\n| C |\n|---|\n| 9 |"]
node = shutil.which("node")
if node:
    js = ("const {tablesToText}=require(process.argv[1]);const a=JSON.parse(require('fs').readFileSync(0,'utf8'));"
          "process.stdout.write(JSON.stringify(a.map(tablesToText)))")
    out = subprocess.run([node, "-e", js, str(REPO / "sidecar" / "markdown-to-zalo.js")], input=json.dumps(mau),
                         capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    for s, j in zip(mau, json.loads(out.stdout)):
        assert to_text(s) == j, f"Python ≠ JS:\n{s!r}\nPY {to_text(s)!r}\nJS {j!r}"
    print(f"so chéo JS: {len(mau)} mẫu khớp")
else:
    print("CẢNH BÁO: không có node — bỏ so chéo JS")
print(f"split table tests passed ({len(chunks)} đoạn)")
