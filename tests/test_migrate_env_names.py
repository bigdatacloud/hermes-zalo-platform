"""scripts/migrate-env-names.sh — bảng đổi tên khoá .env SINH TỪ MÃ, và chạy test vỏ tests/test_migrate_env_names.sh .

Bảng trong script (khối ``# BEGIN RENAMES`` … ``# END RENAMES``) phải ĐÚNG BẰNG tập cặp (tên cũ → tên mới) mà mã Python đọc thật — tên mới
đọc trước, tên cũ là dự phòng có WARNING ``deprecated env`` — trừ các cặp loại có lý do (EXCLUDED dưới đây). Nhờ đó script không bao giờ đổi
một biến sang cái tên không ai đọc, và thêm một cặp tên cũ mới vào mã mà quên bảng thì test này đỏ.

Cặp lấy bằng AST trên core/, features/, transports/, *.py gốc, scripts/*.py, tools/**/*.py:
  1. lời gọi ``env(...)`` / ``env_name(...)`` và hai hàm chuyển tiếp của kênh workchat ``_cfg(...)`` / ``_csv(...)`` (cùng chữ ký
     ``(tên mới, *tên cũ)``) có đối số giải được thành chữ: hằng chuỗi, hằng cấp mô-đun / lớp (``ENV_NAME``, ``URL_ENV``…), ``*TUPLE``,
     f-string ghép từ hằng (``f"{WorkchatAdapter.env_prefix}_HOME_CHANNEL"``);
  2. họ biến theo nền tảng của workchat: ``WorkchatAdapter._platform_env`` đọc ``<env_prefix>_<X>`` rồi ``<_LEGACY_ENV_PREFIX>_<X>``
     (deprecated) rồi ``ZALO_USER_<X>`` (THỪA HƯỞNG — tên sống của Zalo, KHÔNG đổi) — X = mọi tên hằng truyền cho ``self._platform_env`` /
     ``self._platform_truthy`` trong lõi và kênh.
Lời gọi có tên cũ mà không giải được → test đỏ (trừ thân của chính các hàm chuyển tiếp).

Không cặp nào trong bảng được có nơi khác còn đọc TÊN CŨ trực tiếp: ``os.environ`` / ``os.getenv`` / ``_truthy_env`` với tên cũ, họ biến
``ZALO_USER_<X>`` của kênh Zalo + phần thừa hưởng của workchat, và mã JS / shell / skill trong repo (grep cả chữ).

Chạy: python tests/test_migrate_env_names.py (container không có pytest)
"""
import ast
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "migrate-env-names.sh"
SHELL_TEST = ROOT / "tests" / "test_migrate_env_names.sh"
ENV_FUNCS = {"env", "env_name", "_cfg", "_csv"}   # chữ ký (tên mới, *tên cũ)
DIRECT_FUNCS = {"getenv", "_truthy_env"}          # đọc MỘT tên trực tiếp

# Cặp mã đọc thật nhưng CỐ Ý không đưa vào bảng (tên cũ → lý do): các khoá này hay được script / cấu hình NGOÀI repo đọc theo đúng tên cũ,
# đổi tên tự động trong .env sẽ làm chúng mất cấu hình.
_NGOAI = "khoá hay được script ngoài repo đọc thẳng — người dùng tự đổi"
EXCLUDED = {k: _NGOAI for k in ("ZALO_USER_CHAT_TOOLSETS_FILE", "ZALO_USER_TYPING_JOB_DIRS", "ZALO_USER_PRE_LLM_POLICY_FILE",
                               "ZALO_USER_PRIVILEGED_TOOLSETS", "ZALO_USER_VAI_TRO_DB")}


def _scope_files():
    files = []
    for d in ("core", "features", "transports"):
        files += sorted((ROOT / d).rglob("*.py"))
    files += sorted(ROOT.glob("*.py"))
    files += sorted((ROOT / "scripts").glob("*.py"))
    files += sorted((ROOT / "tools").rglob("*.py"))
    return [f for f in files if "__pycache__" not in f.parts and not f.name.startswith("test_")]


def _strs(node):
    """Hằng chuỗi hoặc bộ hằng chuỗi → list[str]; khác → None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
        return [e.value for e in node.elts]
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("frozenset", "set", "tuple")
            and len(node.args) == 1 and not node.keywords):   # frozenset({"A", "B"})
        return _strs(node.args[0])
    return None


class _Code:
    def __init__(self):
        self.trees = {f: ast.parse(f.read_text(encoding="utf-8"), str(f)) for f in _scope_files()}
        self.local = {f: {} for f in self.trees}   # hằng cấp mô-đun + "Lớp.thuộc_tính"
        for f, tree in self.trees.items():
            for node in tree.body:
                self._collect(f, node, "")
        glob = {}
        for f, tab in self.local.items():
            for k, v in tab.items():
                glob.setdefault(k, []).append(v)
        self.glob = {k: v[0] for k, v in glob.items() if all(x == v[0] for x in v)}   # tên trùng mà khác giá trị → không dùng

    def _collect(self, f, node, cls):
        if isinstance(node, ast.ClassDef) and not cls:
            for sub in node.body:
                self._collect(f, sub, node.name)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            v = _strs(node.value)
            if v is not None:
                self.local[f][f"{cls}.{node.targets[0].id}" if cls else node.targets[0].id] = v
        elif isinstance(node, ast.Try):
            for sub in node.body + [s for h in node.handlers for s in h.body] + node.orelse + node.finalbody:
                self._collect(f, sub, cls)

    def _lookup(self, f, key):
        return self.local[f].get(key, self.glob.get(key))

    def resolve(self, f, node):
        """Biểu thức → list[str] (``*X`` được trải) hoặc None."""
        if isinstance(node, ast.Starred):
            return self.resolve(f, node.value)
        v = _strs(node)
        if v is not None:
            return v
        if isinstance(node, ast.Name):
            return self._lookup(f, node.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            return self._lookup(f, f"{node.value.id}.{node.attr}")
        if isinstance(node, ast.JoinedStr):
            out = ""
            for part in node.values:
                if isinstance(part, ast.Constant):
                    out += str(part.value)
                    continue
                v = self.resolve(f, part.value) if isinstance(part, ast.FormattedValue) and part.format_spec is None else None
                if not v or len(v) != 1:
                    return None
                out += v[0]
            return [out]
        return None


def _func_name(call):
    fn = call.func
    return fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None


def _walk_calls(tree):
    """(lời gọi, tên hàm bao quanh gần nhất)."""
    stack = [(tree, None)]
    while stack:
        node, owner = stack.pop()
        for child in ast.iter_child_nodes(node):
            own = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else owner
            if isinstance(child, ast.Call):
                yield child, owner
            stack.append((child, own))


def derive():
    """→ (pairs {cũ: (mới, "tệp:dòng")}, unresolved [vị trí], direct {tên đọc trực tiếp: vị trí}, platform_names)."""
    code = _Code()
    pairs, unresolved, direct, platform_names = {}, [], {}, set()
    for f, tree in code.trees.items():
        rel = f.relative_to(ROOT).as_posix()
        for call, owner in _walk_calls(tree):
            name = _func_name(call)
            where = f"{rel}:{call.lineno}"
            if name in ENV_FUNCS:
                vals = [code.resolve(f, a) for a in call.args]
                if any(v is None for v in vals):
                    if owner not in ENV_FUNCS and (len(call.args) > 1 or any(isinstance(a, ast.Starred) for a in call.args)):
                        unresolved.append(where)
                    continue
                flat = [s for v in vals for s in v]
                for old in flat[1:]:
                    if old in pairs and pairs[old][0] != flat[0]:
                        raise AssertionError(f"{old}: hai tên mới {pairs[old][0]} / {flat[0]} ({pairs[old][1]}, {where})")
                    pairs.setdefault(old, (flat[0], where))
            elif name in ("_platform_env", "_platform_truthy") and isinstance(call.func, ast.Attribute) and call.args:
                v = code.resolve(f, call.args[0])
                if v and len(v) == 1:
                    platform_names.add(v[0])
            if name in DIRECT_FUNCS or (name == "get" and isinstance(call.func, ast.Attribute)
                                         and isinstance(call.func.value, ast.Attribute) and call.func.value.attr == "environ"):
                v = code.resolve(f, call.args[0]) if call.args else None
                if v and len(v) == 1:
                    direct.setdefault(v[0], where)
        for node in ast.walk(tree):   # os.environ["X"]
            if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "environ":
                v = code.resolve(f, node.slice)
                if v and len(v) == 1:
                    direct.setdefault(v[0], f"{rel}:{node.lineno}")
    # Họ biến theo nền tảng của workchat (_platform_env ghi đè: <env_prefix>_X ← <_LEGACY_ENV_PREFIX>_X).
    wc = ROOT / "transports" / "workchat" / "adapter.py"
    new_p = code.local[wc]["WorkchatAdapter.env_prefix"][0]
    old_p = code.local[wc]["_LEGACY_ENV_PREFIX"][0]
    inh_p = code.local[wc]["_INHERITED_ENV_PREFIX"][0]
    zalo_p = code.local[ROOT / "transports" / "zalo" / "adapter.py"]["ZaloAdapter.env_prefix"][0]
    override = next(n for n in ast.walk(code.trees[wc]) if isinstance(n, ast.FunctionDef) and n.name == "_platform_env")
    assert any(isinstance(n, ast.Name) and n.id == "_LEGACY_ENV_PREFIX" for n in ast.walk(override)), "_platform_env không còn đọc tên cũ"
    line = f"transports/workchat/adapter.py:{override.lineno}"
    for x in sorted(platform_names):
        pairs.setdefault(f"{old_p}_{x}", (f"{new_p}_{x}", line))
        direct.setdefault(f"{zalo_p}_{x}", "ZaloAdapter._platform_env")   # tên sống của Zalo
        direct.setdefault(f"{inh_p}_{x}", "WorkchatAdapter._platform_env (inherited)")
    return pairs, unresolved, direct, platform_names


def present_family():
    """Tên MỚI mà ``WorkchatAdapter._platform_env`` đọc theo ``key in os.environ`` (đặt mà rỗng vẫn THẮNG tên cũ): mọi X truyền cho
    ``_platform_env`` trừ hai biến cổng quyền (``_AUTHZ_ENV``: rỗng = chưa đặt) và hai danh sách chat riêng (``_OWN_ENV_ONLY``: __init__ đọc
    bằng ``_csv`` = ``env()``, rỗng = chưa đặt)."""
    _, _, _, names = derive()
    code = _Code()
    wc = ROOT / "transports" / "workchat" / "adapter.py"
    new_p = code.local[wc]["WorkchatAdapter.env_prefix"][0]
    skip = set(code.local[wc]["_AUTHZ_ENV"]) | set(code.local[wc]["_OWN_ENV_ONLY"])
    return {f"{new_p}_{x}" for x in names - skip}


def script_rows():
    """[(cũ, mới, cờ)] của khối BEGIN/END RENAMES; cờ "present" = tên mới thuộc họ ``key in os.environ``."""
    text = SCRIPT.read_text(encoding="utf-8")
    m = re.search(r"^# BEGIN RENAMES\n(.*?)^# END RENAMES$", text, re.M | re.S)
    assert m, "thiếu khối # BEGIN RENAMES / # END RENAMES"
    rows = []
    for ln in m.group(1).splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split()
        assert len(parts) in (2, 3) and (len(parts) == 2 or parts[2] == "present"), f"dòng bảng lạ: {ln}"
        rows.append((parts[0], parts[1], parts[2] if len(parts) == 3 else ""))
    return rows


def script_table():
    table = {}
    for old, new, _ in script_rows():
        assert old not in table, f"trùng {old}"
        table[old] = new
    return table


def _outside_readers(name):
    """Tệp JS / shell / skill / công cụ trong repo nhắc tên cũ (cả chữ), trừ chính script đổi tên và test của nó."""
    hits = []
    # plugin.yaml KHÔNG quét: chỉ khai tên (optional_env cho màn cài đặt / đánh dấu bí mật) và nhắc tên cũ trong mô tả — không đọc giá trị.
    pats = ["sidecar/**/*.js", "scripts/*.js", "scripts/*.sh", "tools/**/*", "skills/**/*", "*.js", "deploy/**/*"]
    skip = {SCRIPT, SHELL_TEST}
    seen = set()
    for p in pats:
        for f in ROOT.glob(p):
            if f in seen or not f.is_file() or f in skip or "node_modules" in f.parts or "zca-js" in f.parts or f.suffix in (".md",):
                continue
            seen.add(f)
            try:
                text = f.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for i, ln in enumerate(text.splitlines(), 1):
                if re.search(rf"(?<![A-Z0-9_]){re.escape(name)}(?![A-Z0-9_])", ln):
                    hits.append(f"{f.relative_to(ROOT).as_posix()}:{i}")
    return hits


# ---------------------------------------------------------------------------------------------------------------------------- các ca
def test_every_legacy_call_resolves():
    _, unresolved, _, _ = derive()
    assert not unresolved, f"lời gọi env có tên cũ không giải được bằng AST (thêm hằng / sửa bộ giải): {unresolved}"


def test_table_equals_code_pairs():
    pairs, _, _, _ = derive()
    table = script_table()
    expected = {old: new for old, (new, _) in pairs.items() if old not in EXCLUDED}
    missing = {k: v for k, v in expected.items() if table.get(k) != v}
    extra = {k: v for k, v in table.items() if k not in expected}
    assert not missing and not extra, f"bảng lệch mã — thiếu/sai: {missing}; thừa (mã không đọc): {extra}"
    assert set(EXCLUDED) <= set(pairs), f"EXCLUDED nêu cặp mã không còn đọc: {set(EXCLUDED) - set(pairs)}"


def test_present_flags_match_code():
    flagged = {new for _, new, flag in script_rows() if flag == "present"}
    want = present_family() & set(script_table().values())
    assert flagged == want, f"cờ present lệch mã: bảng {sorted(flagged)} / mã {sorted(want)}"
    assert want, "họ present rỗng — bộ giải AST không còn thấy _platform_env?"


_AUTHZ_NAMES = [f"{p}_{x}" for p in ("WORKCHAT", "CHAT_NOIBO", "ZALO_USER") for x in ("ALLOWED_USERS", "ALLOW_ALL_USERS")]


def _effective_authz(wc, envmap):
    """Giá trị cổng quyền mà Hermes + adapter thấy với môi trường ``envmap`` (chỉ sáu tên cổng quyền): chạy ĐÚNG ``_authz_env_names``."""
    saved = {k: os.environ.pop(k) for k in list(os.environ) if k in _AUTHZ_NAMES}
    try:
        os.environ.update({k: v for k, v in envmap.items() if k in _AUTHZ_NAMES})
        names = wc._authz_env_names()
        return tuple((x, os.environ.get(names[x])) for x in ("ALLOWED_USERS", "ALLOW_ALL_USERS"))
    finally:
        for k in _AUTHZ_NAMES:
            os.environ.pop(k, None)
        os.environ.update(saved)


def _parse_simple(text):
    out = {}
    for ln in text.splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            out[k] = v
    return out


def test_authz_effective_unchanged_by_rename():
    """Mọi tổ hợp sáu tên cổng quyền (chưa đặt / rỗng / có giá trị): script đổi xong (rc 0) thì giá trị cổng quyền thật (``_authz_env_names``
    của kênh) KHÔNG đổi; script từ chối (rc 10) thì không ghi gì, và nếu lời nhắn là cổng quyền thì đổi tên thẳng tay QUẢ THẬT làm đổi cổng."""
    import itertools
    import tempfile
    import logging
    logging.disable(logging.WARNING)   # deprecated / inherited env: một dòng mỗi tên, không cần ở đây
    sys.path.insert(0, str(ROOT))
    import _co_lap_so_chat  # noqa: F401 — sổ chat vào thư mục tạm trước khi nạp mã plugin
    try:
        import gateway  # noqa: F401
    except ImportError:
        print("SKIP test_authz_effective_unchanged_by_rename: cần Hermes thật")
        return
    import transports.workchat.adapter as wc
    table = script_table()
    vals = {"ALLOWED_USERS": (None, "", "u1"), "ALLOW_ALL_USERS": (None, "", "true")}
    bash = os.environ.get("BASH_BIN", "bash")
    tmp = Path(tempfile.mkdtemp(prefix="authz-migrate-"))
    stats = {"ok": 0, "authz": 0, "other": 0}
    try:
        for combo in itertools.product(*[vals["ALLOW_ALL_USERS" if n.endswith("ALLOW_ALL_USERS") else "ALLOWED_USERS"] for n in _AUTHZ_NAMES]):
            before = {n: v for n, v in zip(_AUTHZ_NAMES, combo) if v is not None}
            f = tmp / "t.env"
            text = "".join(f"{k}={v}" + chr(10) for k, v in before.items())
            f.write_text(text, encoding="utf-8")
            for b in tmp.glob("t.env.bak-migrate-*"):
                b.unlink()
            r = subprocess.run([bash, SCRIPT.relative_to(ROOT).as_posix(), str(f).replace("\\", "/")], cwd=str(ROOT),
                               capture_output=True, text=True, timeout=60)
            after_text = f.read_text(encoding="utf-8")
            if r.returncode == 0:
                stats["ok"] += 1
                assert _effective_authz(wc, _parse_simple(after_text)) == _effective_authz(wc, before), (before, r.stdout)
            elif r.returncode == 10:
                assert after_text == text, ("conflict but file changed", before)
                if "authorization" in r.stdout:
                    stats["authz"] += 1
                    naive = dict(before)   # đổi tên thẳng tay theo đúng luật của script, bỏ qua riêng kiểm cổng quyền
                    for old, new in table.items():
                        if old not in naive:
                            continue
                        if new in naive and naive[new] == "" and naive[old] != "":
                            continue   # xung đột "tên mới rỗng": script không đụng cặp này
                        v = naive.pop(old)
                        naive.setdefault(new, v)
                    assert _effective_authz(wc, naive) != _effective_authz(wc, before), ("spurious authz conflict", before)
                else:
                    stats["other"] += 1
                    assert "is empty" in r.stdout, (before, r.stdout)
            else:
                raise AssertionError(f"rc={r.returncode} {before} {r.stdout} {r.stderr}")
        case = {"WORKCHAT_ALLOWED_USERS": "u1", "CHAT_NOIBO_ALLOW_ALL_USERS": "true"}
        assert stats["authz"] > 0 and stats["ok"] > 0, stats
        print("authz combos", stats)
        f.write_text("".join(f"{k}={v}" + chr(10) for k, v in case.items()), encoding="utf-8")
        r = subprocess.run([bash, SCRIPT.relative_to(ROOT).as_posix(), str(f).replace("\\", "/"), "--dry-run"], cwd=str(ROOT),
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 10 and "authorization" in r.stdout, (r.returncode, r.stdout)
    finally:
        logging.disable(logging.NOTSET)
        for p in tmp.iterdir():
            p.unlink()
        tmp.rmdir()


def test_no_direct_reader_of_old_names():
    _, _, direct, _ = derive()
    bad = {old: direct[old] for old in script_table() if old in direct}
    assert not bad, f"tên cũ còn được đọc trực tiếp (đổi tên là mất cấu hình): {bad}"


def test_no_outside_reader_of_old_names():
    bad = {old: h for old in script_table() for h in [_outside_readers(old)] if h}
    assert not bad, f"JS / shell / skill còn đọc tên cũ: {bad}"


def test_shell_behaviour():
    bash = os.environ.get("BASH_BIN", "bash")
    r = subprocess.run([bash, SHELL_TEST.relative_to(ROOT).as_posix()], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
    sys.stdout.write(r.stdout[-4000:])
    sys.stderr.write(r.stderr[-2000:])
    assert r.returncode == 0, f"tests/test_migrate_env_names.sh rc={r.returncode}"


def main() -> int:
    if "--print" in sys.argv:
        pairs, unresolved, direct, names = derive()
        for old, (new, where) in sorted(pairs.items()):
            print(f"{old} {new} {where}")
        print("UNRESOLVED", unresolved)
        print("PLATFORM", sorted(names))
        return 0
    loi = 0
    for ten, ham in list(globals().items()):
        if ten.startswith("test_") and callable(ham):
            try:
                ham()
                print("PASS", ten)
            except Exception as exc:   # noqa: BLE001 — in đủ để biết ca nào
                loi += 1
                print("FAIL", ten, "-", repr(exc)[:3000])
    print(f"KẾT QUẢ: {'FAIL' if loi else 'OK'} ({loi} ca lỗi)")
    return 1 if loi else 0


if __name__ == "__main__":
    sys.exit(main())
