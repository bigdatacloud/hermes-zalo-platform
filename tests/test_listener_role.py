"""MỘT listener Zalo / tài khoản — phía adapter.
Sidecar chỉ mở listener cho tiến trình khai role:"gateway" (xem tests/listener-ownership.test.js). Nên:
  - MỌI chỗ gateway connect phải khai role:"gateway" — thiếu là trợ lý ĐIẾC sau lần restart / tự nối lại kế tiếp;
  - đường gửi một lần (_standalone_send của cron `hermes send`) không bao giờ xin listener — file không phải ảnh để sidecar
    tự chuyển qua hàng đợi outbox của gateway (hoặc mở listener tạm khi gateway không sống)."""
import ast
import re
from pathlib import Path

# mã Zalo ở transports/zalo/adapter.py (adapter.py ở gốc là shim chép tên)
src = (Path(__file__).resolve().parent.parent / "transports" / "zalo" / "adapter.py").read_text(encoding="utf-8")
tree = ast.parse(src)
fns = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

# 1. Mọi dict {"op": "connect", ...} trong lớp adapter (tiến trình gateway) phải có "role": "gateway"
connects = []
for node in ast.walk(tree):
    if isinstance(node, ast.Dict):
        keys = [k.value if isinstance(k, ast.Constant) else None for k in node.keys]
        vals = {k: v for k, v in zip(keys, node.values) if k}
        if isinstance(vals.get("op"), ast.Constant) and vals["op"].value == "connect":
            connects.append((node.lineno, vals))
gateway_connects = [(ln, v) for ln, v in connects
                    if not (fns["_standalone_connect_request"].lineno <= ln <= fns["_standalone_connect_request"].end_lineno)]
# lần nối lại (_restart_transport) ở lõi — adapter.py chỉ còn lệnh connect lần đầu (_connect_request), lõi kiểm ở dưới
assert len(gateway_connects) >= 1, f"phải thấy ≥ 1 chỗ gateway connect (lần đầu, _connect_request), thấy {len(gateway_connects)}"
for ln, v in gateway_connects:
    r = v.get("role")
    assert isinstance(r, ast.Constant) and r.value == "gateway", f"adapter.py:{ln} connect của gateway thiếu \"role\": \"gateway\""
# lõi chung (core/adapter.py ChatAdapter) cũng dựng lệnh connect (mặc định của _connect_request, _restart_transport) — mọi chỗ
# đều là tiến trình gateway nên cũng phải khai role:"gateway"
core_tree = ast.parse((Path(__file__).resolve().parent.parent / "core" / "adapter.py").read_text(encoding="utf-8"))
core_connects = 0
for node in ast.walk(core_tree):
    if isinstance(node, ast.Dict):
        vals = {k.value: v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)}
        if isinstance(vals.get("op"), ast.Constant) and vals["op"].value == "connect":
            core_connects += 1
            r = vals.get("role")
            assert isinstance(r, ast.Constant) and r.value == "gateway", f"core/adapter.py:{node.lineno} connect thiếu \"role\": \"gateway\""
assert core_connects >= 2, f"lõi phải có ≥ 2 lệnh connect của gateway (mặc định + tự nối lại), thấy {core_connects}"

# 2. Đường gửi một lần không xin listener, kể cả có PDF / video
ns = {"os": __import__("os"), "Dict": dict, "Any": object}
exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n, ast.Assign) and any(
    isinstance(t, ast.Name) and t.id == "_IMAGE_EXTS" for t in n.targets)] + [fns["_standalone_connect_request"]],
    type_ignores=[]), "adapter.py", "exec"), ns)
f = ns["_standalone_connect_request"]
for paths in (["/x/a.pdf"], ["/x/a.mp4", "/x/b.jpg"], ["/x/a.png"], []):
    req = f(paths)
    assert req.get("op") == "connect" and req.get("listen") is False and "role" not in req, f"{paths} -> {req}"
assert not re.search(r'"role":\s*"gateway"', ast.get_source_segment(src, fns["_standalone_send"]) or ""), \
    "_standalone_send không được khai role gateway"
print("listener role test passed")
