"""Chặn tái phát lỗi: _init_chat_log bị chèn ngay dưới `@property` của enforces_own_access_policy
-> thành property, tin nhóm đầu tiên sau mỗi lần restart báo "'NoneType' object is not callable" và không được ghi log chat."""
import ast
from pathlib import Path

_goc = Path(__file__).resolve().parent.parent
# lõi chung ở core/adapter.py (ChatAdapter), phần Zalo ở transports/zalo/adapter.py (adapter.py ở gốc là shim) — kiểm
# cả hai tệp thật
src = "\n".join((_goc / f).read_text(encoding="utf-8") for f in ("transports/zalo/adapter.py", "core/adapter.py"))
fns = {n.name: n for n in ast.walk(ast.parse(src)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
deco = lambda n: [getattr(d, "id", getattr(d, "attr", "")) for d in n.decorator_list]
assert "_init_chat_log" in fns and deco(fns["_init_chat_log"]) == [], "_init_chat_log phải là hàm thường (không @property)"
assert deco(fns["enforces_own_access_policy"]) == ["property"], "enforces_own_access_policy phải là @property"

# (ratelimit-e2e): adapter chờ sidecar gửi một đoạn chữ phải DÀI HƠN hạn chót của cổng gửi + vài lần gửi thật —
# ngắn hơn thì dưới giới hạn tốc độ adapter báo "hết giờ / không rõ kết quả" khi sidecar vẫn đang gửi, các đoạn sau của câu bị bỏ.
import re  # noqa: E402

sidecar = (Path(__file__).resolve().parent.parent / "sidecar" / "sidecar.js").read_text(encoding="utf-8")
m = re.search(r"const SEND_GATE_CFG = \{[^}]*maxWaitMs:\s*([\d_]+)", sidecar)
assert m, "thiếu SEND_GATE_CFG.maxWaitMs trong sidecar.js"
max_wait_ms = int(m.group(1).replace("_", ""))
t = re.search(r"^SEND_TIMEOUT_S = (\d+)", src, re.M)
assert t, "thiếu SEND_TIMEOUT_S trong adapter.py"
assert int(t.group(1)) * 1000 >= max_wait_ms + 30_000, \
    f"SEND_TIMEOUT_S={t.group(1)} giây phải ≥ hạn chót cổng gửi {max_wait_ms} ms + 30 giây cho các lần gửi thật"
assert "timeout=SEND_TIMEOUT_S" in src and not re.search(r'"op": "send",[^\n]*timeout=60\)', src), \
    "mọi lệnh gửi chữ qua sidecar dùng SEND_TIMEOUT_S (không để số 60 cứng)"
print("adapter structure test passed")
