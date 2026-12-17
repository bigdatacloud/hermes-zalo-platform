"""Hợp đồng "chữ hệ thống của Hermes KHÔNG vào nhóm Zalo" kiểm trên Hermes THẬT.

Chạy ĐẦU MỖI LẦN NÂNG HERMES (cùng test_hermes_contract.py) — trong container:
  docker exec -u 10000 -w /opt/data/plugins/zalo-user hermes /opt/hermes/.venv/bin/python3 tests/test_hermes_notice_catalog.py

1. Catalog i18n của Hermes đang cài (gateway.* / platform.* / approval.*): MỌI mẫu có phần chữ cố định ≥ 12 ký tự, điền giá trị mẫu,
   gửi vào NHÓM → bị chặn (S-1c đọc chính catalog, không chép câu).
2. Chuỗi viết thẳng trong mã gateway/ + agent/ (AST) mở đầu bằng biểu tượng / "Gateway" / "Session"…: in ra những câu bộ lọc còn
   để lọt để NGƯỜI rà (đa số là log / lỗi API nội bộ không bao giờ tới chat) — không khẳng định, vì không biết câu nào tới chat.
3. Dương tính giả: câu trả lời THẬT của trợ lý vào nhóm Zalo (state.db mọi profile, 45 ngày) — bộ lọc chặn 0 câu.
"""
import ast
import glob
import _modules
import os
import re
import sqlite3
import string
import sys
import time
from pathlib import Path
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin

HERMES = Path("/opt/hermes")
if not (HERMES / "agent" / "i18n.py").exists():
    print("SKIP test_hermes_notice_catalog: cần Hermes thật (chạy trong container hermes)")
    sys.exit(0)
sys.path.insert(0, str(HERMES))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("HERMES_HOME", "/opt/data")
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_hermes_notice_catalog.json"   # giám sát nhóm: KHÔNG đọc giam-sat.json / nhom-quet.json thật (gán thẳng — container có thể đã đặt biến)
A = _modules.load("adapter", "zalo_adapter_catalog")
from agent import i18n  # noqa: E402

dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class _Mau(dict):
    def __missing__(self, k):
        return "value"


def dien(tpl: str) -> str:
    out = []
    for lit, field, spec_, conv in string.Formatter().parse(tpl):
        out.append(lit)
        if field is not None:
            out.append("value")
    return "".join(out)


def chan_nhom(text: str) -> bool:
    return (A._is_gateway_heartbeat(text) or A._is_hermes_busy_chrome(text) or A._is_hermes_system_notice(text)
            or text.startswith(A._HERMES_DELIVERY_FAILED_PREFIX) or A._hermes_error_text(text, True) is not None
            or bool(A._HERMES_MEDIA_FAIL_RE.match(text)))


# 1. catalog
rx = A._hermes_template_re()
cat = i18n._load_catalog(i18n.get_language())
mau = {k: v for k, v in cat.items() if isinstance(v, str) and k.startswith(A._TEMPLATE_PREFIXES)}
ok(rx is not None and len(mau) >= 500, f"S-1c nạp catalog {i18n.get_language()}: {len(mau)} mẫu gateway/platform/approval")
du = [(k, v) for k, v in mau.items() if len(re.split(r"\{[^{}]*\}", v.strip(), maxsplit=1)[0].strip()) >= A._TEMPLATE_MIN_LITERAL]
lot = []
for k, v in du:
    try:
        s = dien(v.strip())
    except (ValueError, IndexError):
        s = re.sub(r"\{[^{}]*\}", "value", v.strip())
    if not chan_nhom(s):
        lot.append((k, s[:90]))
ok(not lot, f"S-1c: {len(du) - len(lot)}/{len(du)} mẫu đủ đặc trưng (chữ cố định ≥ {A._TEMPLATE_MIN_LITERAL}) bị chặn ở nhóm"
   + (f" — lọt: {lot[:5]}" if lot else ""))
ngan = len(mau) - len(du)
print(f"  (bỏ {ngan} mẫu chữ cố định < {A._TEMPLATE_MIN_LITERAL} ký tự — dựa vào S-1 / S-1b nếu mở đầu bằng biểu tượng)")

# 2. chuỗi viết thẳng trong mã (báo cho người rà)
PREFIX = re.compile(r"^\s*(?:[ℹ⏩-⏺☀-➿\U0001F300-\U0001FAFF]|Sorry, |Gateway |This agent |Another turn |Session )")
con = []
for d in ("gateway", "agent"):
    for p in (HERMES / d).rglob("*.py"):
        if "/tests/" in str(p) or p.name.startswith("test_") or "/platforms/" in str(p) and not p.name.startswith(("base", "helpers")):
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        cha = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        for n in ast.walk(tree):
            if isinstance(cha.get(n), ast.JoinedStr) or isinstance(cha.get(n), ast.Expr):
                continue
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                s = n.value
            elif isinstance(n, ast.JoinedStr):
                s = "".join(str(v.value) if isinstance(v, ast.Constant) else "value" for v in n.values)
            else:
                continue
            par = cha.get(n)
            if isinstance(par, ast.Call) and isinstance(par.func, ast.Attribute) and par.func.attr in (
                    "debug", "info", "warning", "error", "exception", "critical"):
                continue
            if len(s) >= 12 and PREFIX.match(s) and not chan_nhom(s):
                con.append(f"{p.relative_to(HERMES)}:{n.lineno} {s.strip()[:80]!r}")
print(f"  chuỗi viết thẳng còn để lọt (người rà; đa số log / lỗi API nội bộ): {len(con)}")
for c in con[:25]:
    print("   ", c)

# 3. dương tính giả trên câu trả lời thật
since = time.time() - 45 * 86400
tong = chan = 0
vi_du = []
for db in glob.glob("/opt/data/profiles/*/state.db") + ["/opt/data/state.db"]:
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        for (txt,) in c.execute("select m.content from messages m join sessions s on s.id = m.session_id where s.source = 'zalo-user' "
                                "and s.chat_type = 'group' and m.role = 'assistant' and coalesce(m.timestamp, 0) >= ?", (since,)):
            if isinstance(txt, str) and txt.strip():
                tong += 1
                if A._is_hermes_system_notice(txt):
                    chan += 1
                    vi_du.append(txt.strip()[:60])
    except sqlite3.Error:
        continue
if tong:
    ok(chan == 0, f"dương tính giả: {chan}/{tong} câu trả lời thật của trợ lý vào nhóm (45 ngày) bị chặn" + (f" — {vi_du[:3]}" if vi_du else ""))
else:
    print("  (không có state.db — bỏ đo dương tính giả)")

# 4. B + C: hợp đồng chữ với Hermes đang cài + dương tính giả ở
# MỌI chat (bộ lọc câu dự phòng áp cả chat riêng; heartbeat chat riêng chỉ còn một câu tiếng Việt).
src = "\n".join(p.read_text(encoding="utf-8") for p in (HERMES / "agent" / t for t in ("fallback_notice.py", "chat_completion_helpers.py")) if p.exists())
fb = re.search(r'f"(⚠️ Model fallback: [^"]*)"\s*\n\s*f"([^"]*)"', src)
mau_fb = re.sub(r"\{[^{}]*\}", "value", (fb.group(1) + fb.group(2)) if fb else "")
ok(bool(fb) and A._is_model_fallback_notice(mau_fb),
   f"câu chuyển dự phòng của Hermes đang cài khớp bộ lọc C ({mau_fb[:90]!r}) — đỏ = Hermes đổi chữ, sửa _MODEL_FALLBACK_RE")
hb = cat.get("gateway.progress.working_heartbeat")
ok(isinstance(hb, str) and A._is_gateway_heartbeat(hb.format(minutes=12, detail=" — iteration 2/40")),
   f"heartbeat của Hermes đang cài khớp bộ lọc B ({hb!r}) — đỏ = Hermes đổi chữ, sửa _HEARTBEAT_RE / _HEARTBEAT_MIN_RE")
tong = chan = 0
vi_du = []
for db in glob.glob("/opt/data/profiles/*/state.db") + ["/opt/data/state.db"]:
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        for (txt,) in c.execute("select m.content from messages m join sessions s on s.id = m.session_id where s.source = 'zalo-user' "
                                "and m.role = 'assistant' and coalesce(m.timestamp, 0) >= ?", (since,)):
            if isinstance(txt, str) and txt.strip():
                tong += 1
                if A._is_model_fallback_notice(txt) or A._is_gateway_heartbeat(txt):
                    chan += 1
                    vi_du.append(txt.strip()[:60])
    except sqlite3.Error:
        continue
if tong:
    ok(chan == 0, f"dương tính giả B/C: {chan}/{tong} câu trả lời thật của trợ lý (mọi chat Zalo, 45 ngày) bị bỏ"
       + (f" — {vi_du[:3]}" if vi_du else ""))

# 5. tin ping Kanban "<emoji> {head} …" của Hermes đang cài KHÔNG vào nhóm. Dựng MỌI mẫu
# gateway.kanban.ping.* có {head} / {board_tag} bằng chính catalog (head = board_tag + assignee_tag + "Kanban t_…"), có / không
# board, có / không assignee → bộ lọc phải nhận ra. Đỏ = Hermes đổi chữ → sửa _KANBAN_PING_RE.
kp = {k.rsplit(".", 1)[1]: v for k, v in cat.items() if k.startswith("gateway.kanban.ping.") and isinstance(v, str)}
the_head = kp.get("head", "")
lot = []
so_mau = 0
for board, assignee in (("default", "tro-ly-chinh"), ("", "tro-ly-chinh"), ("default", ""), ("", "")):
    btag = kp.get("board_tag", "").format(board=board) if board else ""
    atag = kp.get("assignee_tag", "").format(assignee=assignee) if assignee else ""
    head = the_head.format(board_tag=btag, assignee_tag=atag, task_id="t_aaaa0008")
    for k, v in kp.items():
        if "{head}" not in v and "{board_tag}" not in v or k in ("head", "board_tag", "assignee_tag"):
            continue
        so_mau += 1
        s = _Mau(head=head, board_tag=btag, task_id="t_aaaa0008", title="Tổng hợp kết quả kiểm tra", reason=": chờ duyệt",
                 handoff="", count="3 lần", last="", span="30 phút", status="running", why="cần quyết định", recurrences="",
                 provenance="")
        txt = string.Formatter().vformat(v, (), s)
        if not A._is_kanban_ping(txt):
            lot.append((k, txt[:80]))
ok(so_mau >= 10 and not lot, f"T7: {so_mau - len(lot)}/{so_mau} mẫu ping Kanban của Hermes đang cài bị nhận ra (head {the_head!r})"
   + (f" — lọt: {lot[:4]}" if lot else ""))
tong = chan = 0
vi_du = []
for db in glob.glob("/opt/data/profiles/*/state.db") + ["/opt/data/state.db"]:
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        for (txt,) in c.execute("select m.content from messages m join sessions s on s.id = m.session_id where s.source = 'zalo-user' "
                                "and s.chat_type = 'group' and m.role = 'assistant' and coalesce(m.timestamp, 0) >= ?", (since,)):
            if isinstance(txt, str) and txt.strip():
                tong += 1
                if A._is_kanban_ping(txt):
                    chan += 1
                    vi_du.append(txt.strip()[:60])
    except sqlite3.Error:
        continue
if tong:
    ok(chan == 0, f"dương tính giả T7: {chan}/{tong} câu trả lời thật của trợ lý vào nhóm (45 ngày) bị bỏ" + (f" — {vi_du[:3]}" if vi_du else ""))

print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
sys.exit(1 if dem["fail"] else 0)
