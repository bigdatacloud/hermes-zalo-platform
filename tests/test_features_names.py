"""features/ — ba tính năng dời khỏi gốc plugin sang gói ``features/`` với tên tiếng Anh.

    ingress_policy.py → features/ingress_policy.py     IngressPolicy, PolicyError           tệp: ingress-policy.json ← pre-llm-policy.json
    chat_toolsets.py  → features/toolset_policy.py     ChatToolsets → ToolsetPolicy, .cho() → .toolsets_for()
    group_guard.py    → features/outbound_guard.py     kiem_gui → check_outbound
    giam_sat.py       → features/group_monitor.py      GiamSat → GroupMonitor, NguonCauHinh → GroupMonitorSource, …    tệp: group-monitor.json ← giam-sat.json
    xu_ly_bu.py       → features/reply_recovery.py     nap_cau_hinh → parse_config, phan_loai → classify, …           tệp: reply-recovery.json ← xu-ly-bu.json
    (hàm _cach_goi của core) → features/contact_titles.py   ContactTitles.title_for                                  tệp: contact-titles.json ← cach-goi.json

Đường cũ còn là SHIM (Ruling R2): skill / script trên máy chủ gọi thẳng theo đường tệp. Test này chứng minh shim phục vụ ĐÚNG bốn kiểu gọi
đã đo ở nơi dùng, mỗi kiểu trong một tiến trình ``python -I`` ở thư mục ngoài repo — chạy trong tiến
trình này, ROOT đã nằm trên sys.path nên một shim ngây thơ cũng "qua":
  1. ``sys.path.insert(0, <plugin>); from ingress_policy import IngressPolicy``
  2. ``SourceFileLoader(...).load_module()`` KHÔNG có sys.path
  3. ``spec_from_file_location(<tên khác>, <đường cũ>)`` + ``exec_module`` + gọi tên cũ (script ngoài)
  4. ``python3 -I <plugin>/chat_toolsets.py --kiem …``
Chạy: python tests/test_features_names.py (container không có pytest; laptop: python -m pytest tests/test_features_names.py -q)
"""
import _co_lap_so_chat  # noqa: F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin (core.adapter)
import ast
import importlib
import importlib.util
import json
import logging
import os
import subprocess
import sys
import tempfile
import types
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="features-names-"))

# Đường mặc định phải tính từ GỐC PLUGIN, không từ biến môi trường của máy chạy test (container có thể đã đặt).
for _k in ("CHAT_BRIDGE_CHAT_TOOLSETS_FILE", "ZALO_USER_CHAT_TOOLSETS_FILE", "ZALO_GROUP_GUARD_FILE", "ZALO_GROUP_GUARD_REQUIRED",
           "CHAT_BRIDGE_INGRESS_POLICY_FILE", "ZALO_USER_PRE_LLM_POLICY_FILE"):
    os.environ.pop(_k, None)
os.environ["ZALO_USER_TURN_POLICY_PATH"] = str(TMP / "turn-policy.json")
os.environ["ZALO_GIAM_SAT_FILE"] = str(TMP / "khong-co" / "giam-sat.json")

GOC = {   # bộ quyền mẫu giả (mã nhóm, tên khoá MCP bịa)
    "phien_ban": 1,
    "bo": {"nen": {"toolsets": ["kanban", "skills"]}, "ghi": {"mcp": ["p-ghi"]}},
    "nhom": {"100": {"ten": "Nhóm ghi", "bo": ["nen", "ghi"]}},
}
TEP = TMP / "chat-toolsets.json"
TEP.write_text(json.dumps(GOC), encoding="utf-8")


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def warnings(self):
        return [r.getMessage() for r in self.records if r.levelno == logging.WARNING]


@contextmanager
def _capture():
    handler = _Capture()
    logging.getLogger().addHandler(handler)
    try:
        yield handler
    finally:
        logging.getLogger().removeHandler(handler)


def _isolated(code: str, *args: str, cwd: Path = TMP, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    """Chạy ``code`` trong ``python -I`` ở thư mục ngoài repo (sys.argv[1] = ROOT, rồi ``args``). -I: không đưa thư mục tệp / cwd / PYTHON*
    vào sys.path — đúng điều kiện của ``docker exec … python3 -I -`` trên máy chủ."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CHAT_BRIDGE_", "ZALO_", "WORKCHAT_", "CHAT_NOIBO_"))}
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-I", "-c", code, str(ROOT), *args], cwd=str(cwd), env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=120)


def _last_json(r: subprocess.CompletedProcess) -> dict:
    assert r.returncode == 0, f"rc={r.returncode}\nstdout={r.stdout[-800:]}\nstderr={r.stderr[-1500:]}"
    return json.loads(r.stdout.strip().splitlines()[-1])


# ------------------------------------------------------------------------------------------------------------------ tên mới + shim
def test_feature_modules_english():
    """Ba module mới import được; mỗi shim cũ trả CHÍNH module mới (cùng một đối tượng) và tên cũ vẫn dùng được."""
    from features import ingress_policy as ip, outbound_guard as og, toolset_policy as tp

    assert ip.IngressPolicy and ip.PolicyError
    assert tp.ToolsetPolicy and callable(tp.ToolsetPolicy.toolsets_for) and tp.ConfigError and tp.parse_toolsets and tp.cross_check
    assert callable(og.check_outbound)
    for old, new in (("ingress_policy", ip), ("chat_toolsets", tp), ("group_guard", og)):
        sys.modules.pop(old, None)
        shim = importlib.import_module(old)
        assert shim is new, f"{old}: shim không phải module mới ({shim!r})"
        assert shim.__name__.startswith("features."), shim.__name__
    # tên cũ (API công khai của chat_toolsets.py / group_guard.py) — còn dùng được qua cùng đối tượng
    assert tp.ChatToolsets is tp.ToolsetPolicy and tp.ToolsetPolicy.cho is tp.ToolsetPolicy.toolsets_for
    assert tp.doc_cau_hinh is tp.parse_toolsets and tp.LoiCauHinh is tp.ConfigError and tp.kiem_cheo is tp.cross_check
    assert og.kiem_gui is og.check_outbound
    old_style = tp.ChatToolsets(path=TEP)
    assert old_style.cho("100") == ["kanban", "skills", "p-ghi"] == old_style.toolsets_for("100")


def test_feature_identifiers_english():
    """Định danh trong ba module không còn từ tiếng Việt (trừ các bí danh tên cũ khai tường minh ở cuối mỗi module)."""
    old_aliases = {"ChatToolsets", "cho", "doc_cau_hinh", "LoiCauHinh", "kiem_cheo", "kiem_gui"}
    vi_words = {"tep", "nhom", "bo", "cho", "nap", "luat", "khoa", "bao", "dat", "hong", "kiem", "doc", "cau", "hinh", "duong", "ghi", "loi",
                "gui", "ds", "rong", "phien", "ban", "mau", "cam", "quyen", "moi", "cu", "la", "ten", "tu", "ra", "co", "sai", "ly", "do"}
    bad = {}
    for name in ("ingress_policy", "toolset_policy", "outbound_guard"):
        tree = ast.parse((ROOT / "features" / f"{name}.py").read_text(encoding="utf-8"))
        idents = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                idents.add(node.name)
            elif isinstance(node, ast.Name):
                idents.add(node.id)
            elif isinstance(node, ast.Attribute):
                idents.add(node.attr)
            elif isinstance(node, ast.arg):
                idents.add(node.arg)
            elif isinstance(node, ast.keyword) and node.arg:
                idents.add(node.arg)
        found = sorted(i for i in idents - old_aliases if vi_words & set(i.lower().strip("_").split("_")))
        if found:
            bad[name] = found
    assert not bad, f"còn định danh tiếng Việt: {bad}"


def test_default_paths_follow_plugin_root():
    """Dời tệp vào features/ KHÔNG được làm đường mặc định trượt vào features/ (test cũ đặt biến môi trường nên không thấy)."""
    from features import outbound_guard as og, toolset_policy as tp

    assert tp.PLUGIN_DIR == ROOT and og.PLUGIN_DIR == ROOT
    assert tp.ToolsetPolicy().config_file() == ROOT / "chat-toolsets.json"
    assert og.guard_file() == ROOT / "group-guard.json"
    assert tp.ToolsetPolicy(path=TEP).config_file() == TEP   # tham số path= (kiểu gọi cũ của script ngoài) thắng mặc định
    # biến môi trường tên mới thắng, tên cũ vẫn đọc
    os.environ["ZALO_USER_CHAT_TOOLSETS_FILE"] = str(TMP / "cu.json")
    try:
        assert tp.ToolsetPolicy().config_file() == TMP / "cu.json"
        os.environ["CHAT_BRIDGE_CHAT_TOOLSETS_FILE"] = str(TMP / "moi.json")
        assert tp.ToolsetPolicy().config_file() == TMP / "moi.json"
    finally:
        os.environ.pop("ZALO_USER_CHAT_TOOLSETS_FILE", None)
        os.environ.pop("CHAT_BRIDGE_CHAT_TOOLSETS_FILE", None)


# ------------------------------------------------------------------------------------------------------ tệp cấu hình tên cũ (lõi)
def _stub_hermes():
    """Giả gateway.* để nạp được core/adapter.py ngoài Hermes (như test_chat_adapter_core.py)."""
    @dataclass
    class DummySendResult:
        success: bool
        message_id: str | None = None
        error: str | None = None

    class DummyBase:
        def __init__(self, config=None, platform=None):
            self.config, self.platform = config, platform

    secret_scope = types.ModuleType("agent.secret_scope")
    secret_scope.UnscopedSecretError = RuntimeError
    secret_scope.get_secret = lambda name, default=None: default
    sys.modules.setdefault("agent", types.ModuleType("agent"))
    sys.modules["agent.secret_scope"] = secret_scope
    base = types.ModuleType("gateway.platforms.base")
    base.BasePlatformAdapter, base.SendResult = DummyBase, DummySendResult
    base.MessageEvent = type("MessageEvent", (), {"__init__": lambda self, **kw: self.__dict__.update(kw)})
    base.MessageType = types.SimpleNamespace(TEXT="text")
    sys.modules.setdefault("gateway", types.ModuleType("gateway"))
    sys.modules.setdefault("gateway.platforms", types.ModuleType("gateway.platforms"))
    sys.modules["gateway.platforms.base"] = base
    cfgmod = types.ModuleType("gateway.config")
    cfgmod.Platform = type("Platform", (str,), {})
    sys.modules["gateway.config"] = cfgmod


def test_ingress_policy_legacy_file():
    """Chỉ có pre-llm-policy.json (tên cũ) mà cấu hình trỏ tên mới ingress-policy.json → vẫn nạp được, kèm ĐÚNG một WARNING."""
    _stub_hermes()
    from core import adapter as core, settings

    d = TMP / "policy"
    d.mkdir(exist_ok=True)
    old, new = d / "pre-llm-policy.json", d / "ingress-policy.json"
    for f in (old, new):
        f.unlink(missing_ok=True)
    old.write_text(json.dumps({"version": 1, "default_action": "skip", "rules": []}), encoding="utf-8")
    event = {"chat_id": "g1", "chat_type": "group", "sender_id": "u", "text": "xin chào"}
    os.environ["CHAT_BRIDGE_INGRESS_POLICY_FILE"] = str(new)
    try:
        settings.reset_warnings()
        with _capture() as cap:
            policy = core._load_ingress_policy({})
            core._load_ingress_policy({})   # lần nạp thứ hai: không thêm dòng cảnh báo (mỗi tên cũ một lần mỗi tiến trình)
        assert policy.decide(event).action == "skip"   # đúng luật của TỆP CŨ (mặc định tự do sẽ là process_silent)
        assert cap.warnings() == [f"deprecated file {old} → {new}"], cap.warnings()
        # có cả hai tệp → tên mới thắng, MỘT WARNING "ignored" cho tệp cũ (sửa tệp cũ lúc này không ai đọc)
        new.write_text(json.dumps({"version": 1, "default_action": "process_silent", "rules": []}), encoding="utf-8")
        settings.reset_warnings()
        with _capture() as cap:
            assert core._load_ingress_policy({}).decide(event).action == "process_silent"
            core._load_ingress_policy({})
            assert cap.warnings() == [f"deprecated file {old} ignored ({new} exists)"], cap.warnings()
        # cấu hình trỏ thẳng tên cũ → đọc nguyên văn, KHÔNG cảnh báo, không đổi hành vi
        new.unlink()
        os.environ["CHAT_BRIDGE_INGRESS_POLICY_FILE"] = str(old)
        settings.reset_warnings()
        with _capture() as cap:
            assert core._load_ingress_policy({}).decide(event).action == "skip"
            assert cap.warnings() == [], cap.warnings()
        # đường qua extra (pre_llm_policy_file) cũng được ánh xạ tên mới → tên cũ
        os.environ.pop("CHAT_BRIDGE_INGRESS_POLICY_FILE")
        settings.reset_warnings()
        with _capture() as cap:
            assert core._load_ingress_policy({"pre_llm_policy_file": str(new)}).decide(event).action == "skip"
            assert len(cap.warnings()) == 1, cap.warnings()
    finally:
        os.environ.pop("CHAT_BRIDGE_INGRESS_POLICY_FILE", None)


# --------------------------------------------------------------------------------------------- shim: bốn kiểu gọi, python -I, ngoài repo
def test_shim_from_import_with_sys_path():
    """Kiểu 1: sys.path.insert(0, <plugin>); from ingress_policy import IngressPolicy; from group_guard import kiem_gui."""
    guard = TMP / "guard-1.json"
    guard.write_text(json.dumps({"phien_ban": 1, "nhom": {"123": {"ten": "Kho", "tep": ["^bao-cao"]}}}), encoding="utf-8")
    code = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from ingress_policy import IngressPolicy, PolicyError
from group_guard import kiem_gui
import ingress_policy, group_guard, features.ingress_policy as ni, features.outbound_guard as ng
d = IngressPolicy.from_dict({"version": 1, "rules": []}).decide({"chat_id": "1", "chat_type": "dm", "text": "x"})
print(json.dumps({"same_ip": ingress_policy is ni and IngressPolicy is ni.IngressPolicy, "same_gg": group_guard is ng and kiem_gui is ng.check_outbound,
                  "action": d.action, "blocked": kiem_gui("123", True, ["/x/sai.xlsx"], "")}))
'''
    res = _last_json(_isolated(code, env_extra={"ZALO_GROUP_GUARD_FILE": str(guard)}))
    assert res["same_ip"] and res["same_gg"], res
    assert res["action"] == "process_reply", res
    assert res["blocked"].startswith("BLOCKED_BY_GROUP_GUARD: nhóm Kho không nhận file sai.xlsx"), res


def test_shim_source_file_loader_without_sys_path():
    """Kiểu 2: SourceFileLoader(...).load_module() — không có sys.path; shim tự tìm gốc plugin và KHÔNG để lại gì trên sys.path."""
    code = r'''
import json, sys
from importlib.machinery import SourceFileLoader
root = sys.argv[1]
before = list(sys.path)
ip = SourceFileLoader("ingress_policy", root + "/ingress_policy.py").load_module()
after = list(sys.path)
pol = ip.IngressPolicy.from_path(root + "/tests/fixtures/chinh-sach.mau.json")
print(json.dumps({"path_unchanged": before == after, "name": ip.__name__, "rules": len(pol.rules), "has_error": hasattr(ip, "PolicyError")}))
'''
    res = _last_json(_isolated(code))
    assert res["path_unchanged"] and res["name"] == "features.ingress_policy" and res["rules"] > 0 and res["has_error"], res


def test_shim_exec_module_under_other_name():
    """Kiểu 3: spec_from_file_location(<tên khác>, chat_toolsets.py) + exec_module rồi gọi TÊN CŨ trên chính đối tượng đã nạp
    (module_from_spec giữ bản trắng của shim — shim phải chép tên sang, không chỉ đổi sys.modules)."""
    code = r'''
import importlib.util as u, json, sys, pathlib
root = pathlib.Path(sys.argv[1]); tep = sys.argv[2]
before = list(sys.path)
sp = u.spec_from_file_location("chat_toolsets_kiem", root / "chat_toolsets.py")
ct = u.module_from_spec(sp); sp.loader.exec_module(ct)
bo = ct.ChatToolsets(path=tep)
doc = ct.doc_cau_hinh(json.load(open(tep, encoding="utf-8")))
try:
    ct.doc_cau_hinh({"phien_ban": 2})
    err = None
except ct.LoiCauHinh as exc:
    err = type(exc).__name__
loi, ghi = ct.kiem_cheo(json.load(open(tep, encoding="utf-8")), {"100": "p1"}, {"p1": {"p-ghi"}})
print(json.dumps({"cho": bo.cho("100"), "toolsets_for": bo.toolsets_for("100"), "doc": doc["100"], "err": err, "loi": loi,
                  "path_unchanged": before == list(sys.path), "registered": "chat_toolsets_kiem" in sys.modules}))
'''
    res = _last_json(_isolated(code, str(TEP)))
    assert res["cho"] == res["toolsets_for"] == res["doc"] == ["kanban", "skills", "p-ghi"], res
    assert res["err"] == "ConfigError" and res["loi"] == [] and res["path_unchanged"] and res["registered"] is False, res


def test_shim_cli_main():
    """Kiểu 4: python3 -I <plugin>/chat_toolsets.py --kiem …  — __main__ chạy main() của module mới và giữ nguyên mã thoát."""
    r = subprocess.run([sys.executable, "-I", str(ROOT / "chat_toolsets.py"), "--help"], cwd=str(TMP), capture_output=True, text=True,
                       encoding="utf-8", timeout=120)
    assert r.returncode == 0 and "--kiem" in r.stdout, (r.returncode, r.stdout[-300:], r.stderr[-600:])
    if importlib.util.find_spec("yaml") is None:
        print("SKIP --kiem đầy đủ: thiếu PyYAML trong trình thông dịch này (container Hermes có)")
        return
    home = TMP / "hermes-home"
    (home / "profiles" / "p1").mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text("gateway:\n  profile_routes:\n    - {platform: zalo-user, chat_id: '100', profile: p1}\n", encoding="utf-8")
    prof = home / "profiles" / "p1" / "config.yaml"

    def run():
        return subprocess.run([sys.executable, "-I", str(ROOT / "chat_toolsets.py"), "--kiem", str(TEP), "--hermes-home", str(home)],
                              cwd=str(TMP), capture_output=True, text=True, encoding="utf-8", timeout=120)
    prof.write_text("mcp_servers:\n  p-ghi: {command: 'true'}\n", encoding="utf-8")
    r = run()
    assert r.returncode == 0 and "ĐẠT" in r.stdout, (r.returncode, r.stdout, r.stderr[-600:])
    prof.write_text("mcp_servers:\n  khac: {command: 'true'}\n", encoding="utf-8")
    r = run()
    assert r.returncode == 1 and "LỖI" in r.stdout and "p-ghi" in r.stdout, (r.returncode, r.stdout, r.stderr[-600:])


# ====================================================================================================== group_monitor / reply_recovery / contact_titles
_LEGACY_NAMES = {   # bí danh tên cũ khai tường minh ở cuối / trong mỗi module — KHÔNG tính là định danh tiếng Việt còn sót
    "group_monitor": {"GiamSat", "NguonCauHinh", "SoGiamSat", "CauHinhGiamSat", "doc_cau_hinh", "tap_hieu_luc", "chan_gui_tu_tep", "loai_tin",
                      "chu_bo_duong_dan", "_KHOA_HOP_LE", "mac_dinh", "thu_muc", "so_thanh_vien_toi_thieu", "loai_tru", "loai_tru_profile", "chi_gom",
                      "chu_ky_quet_gio", "lo_quet", "giu_ngay"},
    "reply_recovery": {"CauHinh", "KetQua", "LuaChon", "dong_ma_tin", "nap_cau_hinh", "nap_tep", "mo_state_db", "phan_loai", "chon_phat_lai",
                       "mo_ta_ngu_canh", "mui_gio", "trang_thai", "da_goi_ghi", "gui_ms", "ung_vien", "kq_cua", "ban"},
    "contact_titles": set(),
    "media_capture": set(),   # tên cũ CaptureCompat / from_profile_env / profile_env không mang từ tiếng Việt
}
_VI_TOKENS = {"tep", "nhom", "nap", "luat", "khoa", "hong", "kiem", "cau", "hinh", "duong", "ghi", "loi", "gui", "rong", "phien", "mau", "quyen", "thu",
              "muc", "giam", "sat", "hieu", "luc", "quet", "kien", "thanh", "vien", "chan", "tap", "noi", "vang", "xoa", "chu", "hang", "dem", "ngay",
              "gio", "phut", "moi", "mac", "dinh", "toi", "thieu", "trang", "thai", "goi", "cong", "cu", "ngu", "canh", "phat", "lai", "het", "luot",
              "cho", "dong", "lan", "dau", "cuoi", "tin", "nguoi", "bu", "xu", "ly", "cach", "danh", "ba", "phan", "loai", "ket", "qua", "so"}


def _identifiers(path: Path) -> set:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    idents = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            idents.add(node.name)
        elif isinstance(node, ast.Name):
            idents.add(node.id)
        elif isinstance(node, ast.Attribute):
            idents.add(node.attr)
        elif isinstance(node, ast.arg):
            idents.add(node.arg)
        elif isinstance(node, ast.keyword) and node.arg:
            idents.add(node.arg)
    return idents


def test_new_feature_modules_identifiers_english():
    """Ba module mới (group_monitor / reply_recovery / contact_titles): định danh tiếng Anh; chỗ còn tiếng Việt chỉ là bí danh tên cũ khai tường minh."""
    bad = {}
    for name, legacy in _LEGACY_NAMES.items():
        idents = _identifiers(ROOT / "features" / f"{name}.py")
        found = sorted(i for i in idents - legacy if _VI_TOKENS & set(i.lower().strip("_").split("_")))
        if found:
            bad[name] = found
    assert not bad, f"còn định danh tiếng Việt: {bad}"
    # bí danh tên cũ khai tường minh có thật (không khai thừa) — tên không còn trong module thì bỏ khỏi bảng
    for name, legacy in _LEGACY_NAMES.items():
        missing = sorted(legacy - _identifiers(ROOT / "features" / f"{name}.py"))
        assert not missing, f"{name}: bí danh khai nhưng không có trong module: {missing}"


def test_features_do_not_import_channels():
    """features/* không import adapter, transports.zalo* hay chat_noibo_adapter (kênh khác không bị kéo mã Zalo theo)."""
    forbidden = ("adapter", "chat_noibo_adapter", "transports.zalo", "transports.workchat")
    bad = []
    for py in sorted((ROOT / "features").glob("*.py")):
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [("." * node.level) + (node.module or "")]
                mods += [("." * node.level) + (node.module or "") + "." + a.name for a in node.names]
            for m in mods:
                tail = m.lstrip(".")
                if tail in forbidden or any(tail.startswith(f + ".") for f in forbidden) or tail.endswith(".adapter"):
                    bad.append((py.name, m))
    assert not bad, f"features/ import mã kênh: {bad}"


def test_group_monitor_modules_and_old_name_aliases():
    from features import contact_titles as ct, group_monitor as gm, reply_recovery as rr

    assert gm.GroupMonitor and gm.GroupMonitorSource and gm.MonitorLedger and gm.MonitorConfig and callable(gm.parse_config)
    assert callable(gm.effective_sets) and callable(gm.message_kind) and callable(gm.strip_media_paths) and callable(gm.is_monitor_only_from_files)
    assert rr.RecoveryConfig and rr.Outcome and rr.Selection and callable(rr.parse_config) and callable(rr.classify) and callable(rr.select_replays)
    assert ct.ContactTitles and callable(ct.ContactTitles.title_for)
    for old, new in (("giam_sat", gm), ("xu_ly_bu", rr)):
        sys.modules.pop(old, None)
        shim = importlib.import_module(old)
        assert shim is new, f"{old}: shim không phải module mới ({shim!r})"
    # tên cũ còn dùng được qua cùng đối tượng
    assert gm.GiamSat is gm.GroupMonitor and gm.NguonCauHinh is gm.GroupMonitorSource and gm.SoGiamSat is gm.MonitorLedger
    assert gm.doc_cau_hinh is gm.parse_config and gm.tap_hieu_luc is gm.effective_sets and gm.loai_tin is gm.message_kind
    assert gm.chu_bo_duong_dan is gm.strip_media_paths and gm.chan_gui_tu_tep is gm.is_monitor_only_from_files and gm._KHOA_HOP_LE is gm._VALID_KEYS
    assert rr.CauHinh is rr.RecoveryConfig and rr.KetQua is rr.Outcome and rr.nap_cau_hinh is rr.parse_config and rr.nap_tep is rr.load_file
    assert rr.mo_ta_ngu_canh is rr.describe_context and rr.dong_ma_tin is rr.message_id_line and rr.mo_state_db is rr.open_state_db
    # hàm bọc tên cũ: tham số gui_ms / ban đổi sang sent_ms / busy_ids
    import sqlite3
    conn = sqlite3.connect(":memory:")
    conn.executescript("CREATE TABLE sessions(id TEXT, chat_id TEXT, started_at REAL); CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, "
                       "platform_message_id TEXT, display_kind TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL);")
    assert rr.phan_loai(conn, "1", "5", 1.0e9, 600, (), gui_ms=1).trang_thai == rr.classify(conn, "1", "5", 1.0e9, 600, (), sent_ms=1).state


def test_default_paths_follow_plugin_root_task7():
    """Module nằm ở features/ mà đường mặc định vẫn tính từ GỐC PLUGIN (không trượt vào features/)."""
    from features import contact_titles as ct, group_monitor as gm

    saved = {k: os.environ.pop(k, None) for k in ("ZALO_GIAM_SAT_FILE", "CHAT_BRIDGE_CONTACT_TITLES_FILE", "ZALO_USER_CACH_GOI_FILE")}
    try:
        assert gm.PLUGIN_DIR == ROOT and ct.PLUGIN_DIR == ROOT
        assert gm.GroupMonitorSource.configured_location() == (ROOT / "group-monitor.json", ROOT / "giam-sat.json")
        assert ct.ContactTitles().config_file() in (ROOT / "contact-titles.json", ROOT / "cach-goi.json")   # tên cũ còn đọc được
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def _gm_cfg(directory: str, **extra) -> dict:
    return {"phien_ban": 1, "mac_dinh": "bat", "thu_muc": directory, **extra}


def test_group_monitor_reads_legacy_file():
    """Chỉ có giam-sat.json (tên cũ) mà cấu hình trỏ tên mới group-monitor.json → vẫn nạp được, kèm ĐÚNG một WARNING ``deprecated file``;
    có cả hai tệp → tên mới thắng, một WARNING ``deprecated file … ignored``; cấu hình trỏ thẳng tên cũ → đọc nguyên văn, không cảnh báo; tệp cũ bị xoá sau khi đã nạp
    → cùng luật công tắc tắt (WARNING nhắc lại mỗi 10 phút)."""
    from core import settings
    from features import group_monitor as gm

    d = TMP / "gm"
    d.mkdir(exist_ok=True)
    old, new = d / "giam-sat.json", d / "group-monitor.json"
    for f in (old, new):
        f.unlink(missing_ok=True)
    old.write_text(json.dumps(_gm_cfg("/tmp/gm-cu", so_thanh_vien_toi_thieu=4)), encoding="utf-8")
    saved = os.environ.get("ZALO_GIAM_SAT_FILE")
    os.environ["ZALO_GIAM_SAT_FILE"] = str(new)
    try:
        settings.reset_warnings()
        src = gm.GroupMonitorSource()
        with _capture() as cap:
            cfg = src.refresh()
            src.refresh()   # lần nạp thứ hai: không thêm dòng cảnh báo
        assert cfg is not None and cfg.directory == "/tmp/gm-cu" and cfg.min_members == 4 and cfg.default_mode == "on", cfg
        assert [w for w in cap.warnings() if w.startswith("deprecated file")] == [f"deprecated file {old} → {new}"], cap.warnings()
        assert src.config_file() == old

        # xoá tệp cũ sau khi đã nạp: vẫn là công tắc tắt, WARNING nhắc mỗi 10 phút (khoá theo NƠI cấu hình, không theo tệp đang đọc)
        clock = {"t": 1000.0}
        src.warner.clock = lambda: clock["t"]
        old.unlink()
        with _capture() as cap:
            assert src.refresh() is None
            assert src.refresh() is None   # trong 10 phút: không lặp
            clock["t"] += 601
            assert src.refresh() is None   # quá 10 phút: nhắc lại
        gone = [w for w in cap.warnings() if "bị xoá / biến mất" in w]
        assert len(gone) == 2 and all(w.startswith("Zalo-user: giám sát:") and str(old) in w for w in gone), cap.warnings()

        # có cả hai tệp → tên mới thắng, một dòng "deprecated file … ignored" cho tệp cũ
        old.write_text(json.dumps(_gm_cfg("/tmp/gm-cu")), encoding="utf-8")
        new.write_text(json.dumps({"version": 1, "default": "off", "directory": "/tmp/gm-moi"}), encoding="utf-8")
        settings.reset_warnings()
        with _capture() as cap:
            both = gm.GroupMonitorSource().refresh()
        assert both is not None and both.directory == "/tmp/gm-moi" and both.default_mode == "off", both
        assert [w for w in cap.warnings() if w.startswith("deprecated")] == [f"deprecated file {old} ignored ({new} exists)"], cap.warnings()

        # cấu hình trỏ thẳng tên cũ → đọc nguyên văn, không cảnh báo
        new.unlink()
        os.environ["ZALO_GIAM_SAT_FILE"] = str(old)
        settings.reset_warnings()
        with _capture() as cap:
            direct = gm.GroupMonitorSource().refresh()
        assert direct is not None and direct.directory == "/tmp/gm-cu"
        assert not [w for w in cap.warnings() if w.startswith("deprecated")], cap.warnings()
    finally:
        if saved is None:
            os.environ.pop("ZALO_GIAM_SAT_FILE", None)
        else:
            os.environ["ZALO_GIAM_SAT_FILE"] = saved


def test_group_monitor_legacy_and_new_keys():
    """Khoá cấu hình viết tên mới (tiếng Anh) hay tên cũ (tiếng Việt) cho CÙNG một cấu hình; hai cách viết của một khoá trong một tệp = hỏng."""
    from features import group_monitor as gm

    old = gm.parse_config({"phien_ban": 1, "mac_dinh": "bat", "thu_muc": "/tmp/g", "so_thanh_vien_toi_thieu": 4, "loai_tru": {"1": "x"},
                           "loai_tru_profile": ["p"], "chi_gom": ["7"], "chu_ky_quet_gio": 2, "lo_quet": 5, "giu_ngay": 9})
    new = gm.parse_config({"version": 1, "default": "on", "directory": "/tmp/g", "min_members": 4, "excluded": {"1": "x"},
                           "excluded_profiles": ["p"], "collect_only": ["7"], "scan_interval_hours": 2, "scan_batch": 5, "retention_days": 9})
    assert old == new and old.default_mode == "on" and old.excluded == {"1": "x"} and old.scan_batch == 5
    assert gm.parse_config({"version": 1, "default": "tat", "directory": "/tmp/g"}).default_mode == "off"
    assert gm.parse_config({"version": 1, "default": "off", "directory": "/tmp/g"}).default_mode == "off"
    # thuộc tính tên cũ của cấu hình (sinh_giam_sat.py của bên triển khai đọc theo tên này)
    assert (new.mac_dinh, new.thu_muc, new.so_thanh_vien_toi_thieu, new.chi_gom, new.giu_ngay) == ("bat", "/tmp/g", 4, frozenset({"7"}), 9)
    for bad in ({"version": 1, "phien_ban": 1, "default": "on", "directory": "/tmp/g"},
                {"version": 1, "default": "on", "mac_dinh": "bat", "directory": "/tmp/g"},
                {"version": 1, "default": "on", "directory": "/tmp/g", "thu_muc": "/tmp/g"},
                {"version": 1, "default": "maybe", "directory": "/tmp/g"},
                {"version": 1, "default": "on", "directory": "/tmp/g", "khoa_la": 1}):
        try:
            gm.parse_config(bad)
        except ValueError:
            continue
        raise AssertionError(f"phải là tệp hỏng: {bad}")


def test_reply_recovery_reads_legacy_file_and_keys():
    from core import settings
    from features import reply_recovery as rr

    d = TMP / "rr"
    d.mkdir(exist_ok=True)
    old, new = d / "xu-ly-bu.json", d / "reply-recovery.json"
    for f in (old, new):
        f.unlink(missing_ok=True)
    legacy = {"phien_ban": 1, "che_do": "phat_lai", "nhom": {"123": {"state_db": "/x/s.db"}}, "chu_ky_phut": 3, "cho_toi_thieu_phut": 7,
              "tuoi_toi_da_gio": 12, "gian_cach_phut": [5, 10], "so_lan_toi_da": 4, "cong_cu_ghi": ["ghi_"], "mui_gio": "+07:00"}
    english = {"version": 1, "mode": "replay", "groups": {"123": {"state_db": "/x/s.db"}}, "interval_minutes": 3, "min_wait_minutes": 7,
               "max_age_hours": 12, "retry_gap_minutes": [5, 10], "max_attempts": 4, "write_tools": ["ghi_"], "utc_offset": "+07:00"}
    assert rr.parse_config(legacy) == rr.parse_config(english)
    cfg = rr.parse_config(english)
    assert (cfg.mode, cfg.interval_s, cfg.min_wait_s, cfg.max_age_s, cfg.max_attempts, cfg.write_tools) == ("replay", 180, 420, 43200, 4, ("ghi_",)), cfg
    assert rr.parse_config({"version": 1, "mode": "do", "groups": {}}).mode == "dry_run" and rr.parse_config({"phien_ban": 1, "che_do": "do", "nhom": {}}).mode == "dry_run"
    assert cfg.mui_gio.utcoffset(None).total_seconds() == 7 * 3600   # thuộc tính tên cũ còn đọc được
    for bad in ({**english, "phien_ban": 1}, {**english, "che_do": "do"}, {**english, "mode": "xong"}, {**english, "nhom": {}}):
        try:
            rr.parse_config(bad)
        except ValueError:
            continue
        raise AssertionError(f"phải là tệp hỏng: {bad}")

    old.write_text(json.dumps(legacy), encoding="utf-8")
    settings.reset_warnings()
    with _capture() as cap:
        p = rr.resolve_config_path(str(new), d)       # cấu hình trỏ tên mới, chỉ có tệp cũ
        rr.resolve_config_path(str(new), d)
    assert p == old and [w for w in cap.warnings() if w.startswith("deprecated")] == [f"deprecated file {old} → {new}"], (p, cap.warnings())
    settings.reset_warnings()
    with _capture() as cap:
        assert rr.resolve_config_path(None, d) == old     # không đặt biến: <gốc>/reply-recovery.json chưa có → xu-ly-bu.json
        assert rr.load_file(str(p)).mode == "replay"
    assert [w for w in cap.warnings() if w.startswith("deprecated")] == [f"deprecated file {old} → {new}"], cap.warnings()
    new.write_text(json.dumps(english), encoding="utf-8")
    settings.reset_warnings()
    with _capture() as cap:
        assert rr.resolve_config_path(None, d) == new and rr.resolve_config_path(str(new), d) == new
    assert [w for w in cap.warnings() if w.startswith("deprecated")] == [f"deprecated file {old} ignored ({new} exists)"], cap.warnings()
    new.unlink()
    settings.reset_warnings()
    with _capture() as cap:
        assert rr.resolve_config_path(str(old), d) == old          # trỏ thẳng tên cũ: nguyên văn, không cảnh báo
    assert not cap.warnings(), cap.warnings()
    assert rr.resolve_config_path(None, d / "trong") == d / "trong" / "reply-recovery.json"   # không có tệp nào → tên mới


def _put(path: Path, data: dict, mtime: int) -> None:
    """Ghi tệp JSON rồi đặt mtime RÕ RÀNG: bộ nhớ đệm khoá theo (đường, mtime) — hai lần ghi liền nhau trên đĩa mtime thô (Linux trong container)
    có thể trùng mtime và bị coi là "không đổi"."""
    path.write_text(json.dumps(data), encoding="utf-8")
    os.utime(path, (mtime, mtime))


def test_contact_titles_reads_legacy_file_and_key():
    from core import settings
    from features import contact_titles as ct

    d = TMP / "ct"
    d.mkdir(exist_ok=True)
    old, new = d / "cach-goi.json", d / "contact-titles.json"
    for f in (old, new):
        f.unlink(missing_ok=True)
    saved = {k: os.environ.pop(k, None) for k in ("CHAT_BRIDGE_CONTACT_TITLES_FILE", "ZALO_USER_CACH_GOI_FILE")}
    try:
        book = ct.ContactTitles(d)
        assert book.title_for("u1") == ""      # chưa có tệp nào
        _put(old, {"nguoi": {"u1": "anh  An", "u2": "[chị] Vi", "u3": 5}}, 1_700_000_000)
        settings.reset_warnings()
        with _capture() as cap:
            assert book.title_for("u1") == "anh An" and book.title_for("u2") == "chị Vi" and book.title_for("u3") == "" and book.title_for("u9") == ""
        assert [w for w in cap.warnings() if w.startswith("deprecated")] == [f"deprecated file {old} → {new}"], cap.warnings()
        # tên mới + khoá mới thắng
        _put(new, {"people": {"u1": "anh Y"}}, 1_700_000_100)
        settings.reset_warnings()
        with _capture() as cap:
            assert book.title_for("u1") == "anh Y" and book.title_for("u2") == ""
        assert [w for w in cap.warnings() if w.startswith("deprecated")] == [f"deprecated file {old} ignored ({new} exists)"], cap.warnings()
        # hai khoá cùng có → tệp hỏng: một WARNING, không ai có cách gọi
        _put(new, {"people": {"u1": "a"}, "nguoi": {"u1": "b"}}, 1_700_000_200)
        with _capture() as cap:
            assert book.title_for("u1") == ""
        assert any("danh bạ cách gọi" in w and "hai cách viết" in w for w in cap.warnings()), cap.warnings()
        # 40 ký tự
        _put(new, {"people": {"u1": "x" * 80}}, 1_700_000_300)
        assert len(book.title_for("u1")) == 40
        # biến môi trường: tên mới thắng, tên cũ vẫn đọc
        os.environ["ZALO_USER_CACH_GOI_FILE"] = str(d / "khac.json")
        (d / "khac.json").write_text(json.dumps({"people": {"u1": "từ biến cũ"}}), encoding="utf-8")
        assert book.title_for("u1") == "từ biến cũ"
        os.environ["CHAT_BRIDGE_CONTACT_TITLES_FILE"] = str(new)
        assert book.title_for("u1") == "x" * 40
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def test_shim_giam_sat_caller_styles():
    """giam_sat.py (đường cũ) phục vụ bốn kiểu gọi đã đo ở bên triển khai: spec_from_file_location + ``sys.modules[spec.name] = mod`` TRƯỚC
    exec_module rồi gọi tên cũ (sinh_giam_sat.py); SourceFileLoader không sys.path; from-import có sys.path."""
    code = r"""
import importlib.util as u, json, sys, pathlib
from importlib.machinery import SourceFileLoader
root = pathlib.Path(sys.argv[1])
out = {}
before = list(sys.path)
sp = u.spec_from_file_location("giam_sat_sinh", root / "giam_sat.py")
mod = u.module_from_spec(sp); sys.modules[sp.name] = mod; sp.loader.exec_module(mod)
cfg = mod.doc_cau_hinh({"phien_ban": 1, "mac_dinh": "bat", "thu_muc": "/tmp/g", "loai_tru": {"1": "x"}})
q = {"10": {"so_thanh_vien": 5, "roi_nhom": False}, "1": {"so_thanh_vien": 5, "roi_nhom": False}}
out["style3"] = {"mac_dinh": cfg.mac_dinh, "thu_muc": cfg.thu_muc, "loai_tru": cfg.loai_tru, "sets": [sorted(x) for x in mod.tap_hieu_luc(q, {}, cfg)],
                 "has_keys": "phien_ban" in mod._KHOA_HOP_LE, "path_unchanged": before == list(sys.path)}
sys.modules.pop("giam_sat", None)
m2 = SourceFileLoader("giam_sat", str(root / "giam_sat.py")).load_module()
out["style2"] = {"name": m2.__name__, "has": all(hasattr(m2, n) for n in ("GiamSat", "NguonCauHinh", "chan_gui_tu_tep", "loai_tin", "chu_bo_duong_dan")),
                 "path_unchanged": before == list(sys.path), "kind": m2.loai_tin("chat.photo")}
sys.modules.pop("giam_sat", None)
sys.path.insert(0, str(root))
from giam_sat import GiamSat, doc_cau_hinh, tap_hieu_luc
import giam_sat, features.group_monitor as new
out["style1"] = {"same": giam_sat is new and GiamSat is new.GroupMonitor and doc_cau_hinh is new.parse_config and tap_hieu_luc is new.effective_sets}
print(json.dumps(out))
"""
    res = _last_json(_isolated(code))
    s3, s2, s1 = res["style3"], res["style2"], res["style1"]
    assert s3["mac_dinh"] == "bat" and s3["thu_muc"] == "/tmp/g" and s3["loai_tru"] == {"1": "x"} and s3["has_keys"] and s3["path_unchanged"], s3
    assert s3["sets"] == [["10"], ["10"]], s3   # nhóm 10 không có route → vừa giám sát vừa chỉ giám sát; nhóm 1 bị loại trừ
    assert s2["has"] and s2["path_unchanged"] and s2["name"] == "features.group_monitor", s2
    assert s1["same"], s1


def test_shim_xu_ly_bu_caller_styles():
    code = r"""
import importlib.util as u, json, sys, pathlib
from importlib.machinery import SourceFileLoader
root = pathlib.Path(sys.argv[1])
out = {}
sp = u.spec_from_file_location("xu_ly_bu_x", root / "xu_ly_bu.py")
mod = u.module_from_spec(sp); sys.modules[sp.name] = mod; sp.loader.exec_module(mod)
cfg = mod.nap_cau_hinh({"phien_ban": 1, "che_do": "phat_lai", "nhom": {"1": {"state_db": "/x/s.db"}}, "mui_gio": "+07:00"})
out["a"] = {"mode": cfg.mode, "so_lan": cfg.max_attempts, "mui_gio": str(cfg.mui_gio), "line": mod.dong_ma_tin("5"), "kq": mod.KetQua("loi", True).trang_thai}
m2 = SourceFileLoader("xu_ly_bu", str(root / "xu_ly_bu.py")).load_module()
out["b"] = {"name": m2.__name__, "has": all(hasattr(m2, n) for n in ("CauHinh", "KetQua", "LuaChon", "phan_loai", "chon_phat_lai", "mo_ta_ngu_canh"))}
sys.modules.pop("xu_ly_bu", None)
sys.path.insert(0, str(root))
import xu_ly_bu, features.reply_recovery as new
from xu_ly_bu import nap_tep
out["c"] = {"same": xu_ly_bu is new and nap_tep is new.load_file}
print(json.dumps(out))
"""
    res = _last_json(_isolated(code))
    assert res["a"]["mode"] == "replay" and res["a"]["line"] == "- message_id: 5" and res["a"]["kq"] == "loi", res
    assert res["b"]["has"] and res["b"]["name"] == "features.reply_recovery" and res["c"]["same"], res


def test_scripts_cli_still_runs_isolated():
    """scripts/tin_chua_xu_ly.py (chạy ``python -I`` trong container) nạp bộ phân loại mới qua features/."""
    r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "tin_chua_xu_ly.py"), "--help"], cwd=str(TMP), capture_output=True, text=True,
                       encoding="utf-8", timeout=120)
    assert r.returncode == 0 and "--chat-db" in r.stdout, (r.returncode, r.stdout[-300:], r.stderr[-600:])


# ====================================================================================================== media_capture / media_batch / chat_log / knowledge_base
def _errors(cap: "_Capture") -> list:
    return [r.getMessage() for r in cap.records if r.levelno >= logging.ERROR]


def _pop_env(*names: str) -> dict:
    return {k: os.environ.pop(k, None) for k in names}


def _restore_env(saved: dict) -> None:
    for k, v in saved.items():
        os.environ.pop(k, None)
        if v is not None:
            os.environ[k] = v


def test_media_capture_reads_legacy_file():
    """Chỉ có capture.json (tên cũ, khoá cũ) mà cấu hình trỏ tên mới media-capture.json → nạp được, ĐÚNG một WARNING ``deprecated file``;
    có cả hai tệp → tên mới thắng, một WARNING ``deprecated file … ignored``; biến trỏ thẳng tên cũ → đọc nguyên văn, không cảnh báo; không đặt biến → gốc plugin."""
    from core import settings
    from features import media_capture as mc

    d = TMP / "mc"
    d.mkdir(exist_ok=True)
    old, new = d / "capture.json", d / "media-capture.json"
    for f in (old, new):
        f.unlink(missing_ok=True)
    old.write_text(json.dumps({"phien_ban": 1, "nhom": ["-100777"], "profile_env": "/x/.env", "bucket": "kho-anh",
                               "url_env": "SINK_URL", "key_env": ["SINK_KEY"]}), encoding="utf-8")
    saved = _pop_env("CHAT_BRIDGE_MEDIA_CAPTURE_FILE")
    try:
        os.environ["CHAT_BRIDGE_MEDIA_CAPTURE_FILE"] = str(new)
        settings.reset_warnings()
        with _capture() as cap:
            cfg = mc.load_config()
            mc.load_config()   # lần nạp thứ hai: không thêm dòng cảnh báo
        assert (cfg.groups, cfg.env_file, cfg.bucket, cfg.url_env, cfg.key_env) == (
            frozenset({"-100777"}), "/x/.env", "kho-anh", "SINK_URL", ("SINK_KEY",)), cfg
        assert cfg.source == str(old), cfg.source
        assert [w for w in cap.warnings() if w.startswith("deprecated")] == [f"deprecated file {old} → {new}"], cap.warnings()
        # có cả hai tệp → tên mới (khoá mới) thắng
        new.write_text(json.dumps({"version": 1, "groups": ["-1"], "bucket": "b2", "url_env": "U", "key_env": "K"}), encoding="utf-8")
        settings.reset_warnings()
        with _capture() as cap:
            both = mc.load_config()
        assert both.groups == frozenset({"-1"}) and both.key_env == ("K",) and both.source == str(new), both
        assert [w for w in cap.warnings() if w.startswith("deprecated")] == [f"deprecated file {old} ignored ({new} exists)"], cap.warnings()
        # biến trỏ thẳng tên cũ (VPS hôm nay) → nguyên văn, không cảnh báo
        new.unlink()
        os.environ["CHAT_BRIDGE_MEDIA_CAPTURE_FILE"] = str(old)
        settings.reset_warnings()
        with _capture() as cap:
            assert mc.load_config().groups == frozenset({"-100777"})
        assert not [w for w in cap.warnings() if w.startswith("deprecated")], cap.warnings()
        # không đặt biến: tệp cạnh GỐC PLUGIN (không trượt vào features/)
        os.environ.pop("CHAT_BRIDGE_MEDIA_CAPTURE_FILE")
        assert mc.PLUGIN_DIR == ROOT
        assert mc.config_file() in (ROOT / "media-capture.json", ROOT / "capture.json"), mc.config_file()
        # tệp hỏng → không chụp nhóm nào, không ném
        old.write_text("{ hỏng", encoding="utf-8")
        os.environ["CHAT_BRIDGE_MEDIA_CAPTURE_FILE"] = str(old)
        with _capture() as cap:
            assert mc.load_config().groups == frozenset()
        assert any("hỏng" in w for w in cap.warnings()), cap.warnings()
    finally:
        _restore_env(saved)

    # khoá tên mới ↔ tên cũ cho CÙNG cấu hình; khoá lạ (bộ sinh bên ngoài thêm) bỏ qua; hai cách viết của một khoá = hỏng
    a = mc.parse_config({"phien_ban": 1, "nhom": ["1"], "profile_env": "/e", "bucket": "b", "url_env": "U", "key_env": ["K"], "_ghi_chu": "x",
                         "khoa_la": 1})
    b = mc.parse_config({"version": 1, "groups": ["1"], "env_file": "/e", "bucket": "b", "url_env": "U", "key_env": ["K"]})
    assert a == b, (a, b)
    for bad in ({"version": 1, "phien_ban": 1, "groups": []}, {"version": 1, "groups": [], "nhom": []},
                {"version": 1, "groups": [], "env_file": "/a", "profile_env": "/b"}, {"version": 2, "groups": []}, {"version": 1, "groups": "1"},
                {"version": 1, "groups": [], "key_env": [1]}):
        try:
            mc.parse_config(bad)
        except ValueError:
            continue
        raise AssertionError(f"phải là tệp hỏng: {bad}")


def test_media_capture_no_hardcoded_target():
    """Đích tải lên (URL, khoá, kho ảnh, tệp env) chỉ từ cấu hình: mã không có tên tổ chức / dịch vụ / kho ảnh cố định. Bật chụp mà thiếu
    đích → MỘT dòng ERROR mỗi tiến trình nêu khoá thiếu, tắt chụp (không ném, không ảnh hưởng đường nhận tin)."""
    from features import media_capture as mc

    src = (ROOT / "features" / "media_capture.py").read_text(encoding="utf-8").lower()
    for word in ("/opt/data", "supabase.co"):
        assert word not in src, f"features/media_capture.py còn {word!r}"

    saved = _pop_env("MEDIA_CAPTURE_PROFILE_ENV", "SINK_URL", "SINK_KEY", "KHONG_CO")
    state = TMP / "mc-state"
    try:
        enabled = mc.parse_config({"version": 1, "groups": ["g1"]})
        mc.reset_reports()
        with _capture() as cap:
            c1 = mc.MediaCapture.from_config(config=enabled, state_dir=state)
            c2 = mc.MediaCapture.from_config(config=enabled, state_dir=state)
        errs = _errors(cap)
        assert len(errs) == 1 and all(k in errs[0] for k in ("url_env", "key_env", "bucket")), errs
        assert not c1.configured and not c2.configured
        msg = {"chat_type": "group", "chat_id": "g1", "message_id": "m1", "text": "x"}
        assert c1.submit(msg) is True and not c1._tasks, "thiếu đích: nhận ra nhóm đích nhưng không lên lịch gì"
        # không bật chụp (không nhóm) + không khoá → im lặng
        mc.reset_reports()
        with _capture() as cap:
            off = mc.MediaCapture.from_config(config=mc.parse_config({"version": 1, "groups": []}), state_dir=state)
        assert not _errors(cap) and not off.configured and off.submit(msg) is False

        # đủ đích: URL + khoá đọc theo TÊN biến khai trong cấu hình, từ tệp env (biến tiến trình thắng tệp)
        envf = TMP / "mc.env"
        envf.write_text("SINK_URL=https://sink.example/\nSINK_KEY='k-test'\n", encoding="utf-8")
        full = mc.parse_config({"version": 1, "groups": ["g1"], "env_file": str(envf), "bucket": "kho", "url_env": "SINK_URL",
                                "key_env": ["KHONG_CO", "SINK_KEY"]})
        mc.reset_reports()
        with _capture() as cap:
            c = mc.MediaCapture.from_config(config=full, state_dir=state)
        assert not _errors(cap), _errors(cap)
        assert c.configured and (c.base_url, c.service_key, c.bucket) == ("https://sink.example", "k-test", "kho"), vars(c)
        assert c.is_target(msg) and not c.is_target({**msg, "chat_id": "khac"})
        os.environ["SINK_URL"] = "https://env.example"
        assert mc.MediaCapture.from_config(config=full, state_dir=state).base_url == "https://env.example"
        # tệp trạng thái giữ TÊN TRÊN ĐĨA (doi_soat_nhom.py đọc media-capture.log*, DLQ có thể còn dòng); thư mục mặc định = gốc plugin
        assert (c.log_path.name, c.dlq_path.name) == ("media-capture.log", "media-capture.dlq.jsonl")
        assert mc.MediaCapture.from_config(config=full).state_dir == ROOT
        # kho ảnh lấy từ cấu hình
        seen = []
        c._raw_request = lambda method, url, **kw: seen.append(url) or (200, b"", {})
        out = c._upload_image("g1", "m/1", b"x", "image/png")
        assert "/storage/v1/object/kho/g1/m_1-0.png" in seen[0] and out.endswith("/object/public/kho/g1/m_1-0.png"), (seen, out)
        # đầu tải ảnh: lõi gửi theo tham số (kênh tự thêm Referer của mình), không gắn tên kênh trong features/
        h = mc.MediaCapture.from_config(config=full, state_dir=state, fetch_headers={"User-Agent": "UA", "Referer": "https://kenh.example/"})
        got = []
        h._raw_request = lambda method, url, headers=None, **kw: got.append(headers) or (200, b"img", {"Content-Type": "image/png"})
        assert h._fetch_image("https://cdn.example/a.png") == (b"img", "image/png") and got[0]["Referer"] == "https://kenh.example/", got
    finally:
        _restore_env(saved)


def test_task8_modules_and_old_name_aliases():
    """Bốn module mới; mỗi shim cũ trả CHÍNH module mới; tên cũ (nơi gọi ngoài dùng) vẫn còn."""
    from features import chat_log as cl, knowledge_base as kb, media_batch as mbt, media_capture as mc

    for old, new in (("capture_compat", mc), ("media_batch", mbt), ("zalo_chat_log", cl), ("zalo_knowledge", kb)):
        sys.modules.pop(old, None)
        shim = importlib.import_module(old)
        assert shim is new, f"{old}: shim không phải module mới ({shim!r})"
        assert shim.__name__.startswith("features."), shim.__name__
    assert mc.CaptureCompat is mc.MediaCapture and callable(mc.MediaCapture.from_profile_env) and callable(mc.normalize_capture_message)
    assert mbt.chay_lenh is mbt.run_command and mbt.nap_cau_hinh is mbt.load_config and mbt.tao_fetcher is mbt.make_fetcher
    assert cl.ZaloChatLog is cl.ChatLog and cl.ChatLog.note_chi_ghi is cl.ChatLog.note_log_only
    assert cl.ChatLog.ung_vien_xu_ly_bu is cl.ChatLog.recovery_candidates
    assert kb.ZaloKnowledge is kb.KnowledgeBase and kb.VALID_LOAI is kb.VALID_KINDS
    # media-batch.json mặc định cạnh GỐC PLUGIN
    saved = _pop_env("ZALO_MEDIA_BATCH_FILE")
    try:
        assert mbt.PLUGIN_DIR == ROOT and mbt.load_config()["nguon"] == str(ROOT / "media-batch.json")
    finally:
        _restore_env(saved)
    # sổ chat: open_store dựng sổ từ CHÍNH features/chat_log.py (một nguồn), tên module "chat_log"
    store = cl.open_store(str(TMP / "t8-so.db"))
    assert type(store).__name__ == "ChatLog" and type(store).__module__ == "chat_log", type(store)
    assert store.log_message({"message_id": "1", "chat_id": "9", "chat_type": "group", "text": "t", "ts": 1_700_000_000_000})
    # knowledge base: kiểu gọi cũ bằng tên khoá cũ (kb_*.py trên máy chủ) và tên mới cho CÙNG một hàng
    k = kb.KnowledgeBase(str(TMP / "t8-kb.db"))
    kid = k.add(loai="nhân vật", ten="Người Thử", bieu_dien=["NT"], mo_ta="mô tả", boi_canh="bối cảnh", nguon="thử", trang_thai="active")
    assert k.add(kind="nhân vật", name="Người Thử", description="mô tả mới") == kid
    row = k.lookup("nt")
    assert row and row["ten"] == "Người Thử" and row["mo_ta"] == "mô tả mới" and row["loai"] == "nhân vật", row
    try:
        k.add("nhân vật", "X", ten="Y")
    except TypeError:
        pass
    else:
        raise AssertionError("cùng một tham số viết hai cách phải là TypeError")


def test_media_capture_unresolved_target_reports_error():
    """Fix round 1 (#2): khoá đích CÓ trong cấu hình nhưng biến trỏ tới rỗng (gõ sai tên, tệp env không đọc được, biến thiếu) → vẫn MỘT
    dòng ERROR mỗi tiến trình, nêu TÊN biến chưa giải được (không bao giờ in giá trị), chụp tắt, đường nhận tin không ảnh hưởng."""
    from features import media_capture as mc

    saved = _pop_env("MEDIA_CAPTURE_PROFILE_ENV", "SINK_URL_X", "SINK_KEY_X", "SINK_KEY_Y")
    state = TMP / "mc-state-unresolved"
    try:
        # tệp env không có → cả URL lẫn khoá rỗng
        cfg = mc.parse_config({"version": 1, "groups": ["g9"], "env_file": str(TMP / "khong-co.env"), "bucket": "kho",
                               "url_env": "SINK_URL_X", "key_env": ["SINK_KEY_X", "SINK_KEY_Y"]}, source="/x/capture.json")
        mc.reset_reports()
        with _capture() as cap:
            c1 = mc.MediaCapture.from_config(config=cfg, state_dir=state)
            c2 = mc.MediaCapture.from_config(config=cfg, state_dir=state)
        errs = _errors(cap)
        assert len(errs) == 1 and all(n in errs[0] for n in ("SINK_URL_X", "SINK_KEY_X", "SINK_KEY_Y")), errs
        assert not c1.configured and not c2.configured
        msg = {"chat_type": "group", "chat_id": "g9", "message_id": "m1", "text": "x"}
        assert c1.submit(msg) is True and not c1._tasks and c1.submit({**msg, "chat_id": "khac"}) is False
        # URL giải được, khoá thì không → chỉ nêu tên biến khoá; giá trị URL KHÔNG xuất hiện trong log
        envf = TMP / "mc-unresolved.env"
        envf.write_text("SINK_URL_X=https://bi-mat.example/rieng\n", encoding="utf-8")
        cfg2 = mc.parse_config({"version": 1, "groups": ["g9"], "env_file": str(envf), "bucket": "kho", "url_env": "SINK_URL_X",
                                "key_env": "SINK_KEY_X"}, source="/x/capture.json")
        mc.reset_reports()
        with _capture() as cap:
            c3 = mc.MediaCapture.from_config(config=cfg2, state_dir=state)
        errs = _errors(cap)
        assert len(errs) == 1 and "SINK_KEY_X" in errs[0] and "SINK_URL_X" not in errs[0], errs
        assert not any("bi-mat" in r.getMessage() for r in cap.records), [r.getMessage() for r in cap.records]
        assert not c3.configured
        # giải được cả hai → không ERROR
        envf.write_text("SINK_URL_X=https://bi-mat.example/rieng\nSINK_KEY_X=k\n", encoding="utf-8")
        mc.reset_reports()
        with _capture() as cap:
            assert mc.MediaCapture.from_config(config=cfg2, state_dir=state).configured
        assert not _errors(cap), _errors(cap)
    finally:
        _restore_env(saved)


def test_legacy_capture_entry_keeps_zalo_referer():
    """Fix round 1 (#3): đường tên cũ (``capture_compat.py`` + ``CaptureCompat.from_profile_env()`` — script ngoài) tải ảnh kèm Referer
    của Zalo như capture_compat.py cũ; ``MediaCapture.from_config`` (lõi, trung lập kênh) không có Referer trừ khi kênh truyền vào. Giá trị đầu lấy
    từ transports/zalo (một nguồn với ZaloAdapter.media_fetch_headers); features/ không mang tên kênh."""
    from transports.zalo.transport import MEDIA_FETCH_HEADERS

    assert MEDIA_FETCH_HEADERS.get("Referer") == "https://zalo.me/" and MEDIA_FETCH_HEADERS.get("User-Agent") == "Mozilla/5.0"
    assert "zalo.me" not in (ROOT / "features" / "media_capture.py").read_text(encoding="utf-8").lower(), "đầu tải ảnh của kênh không nằm trong features/"
    envf = TMP / "t8r.env"
    envf.write_text("SINK_URL=https://sink.example\nSINK_KEY=k\n", encoding="utf-8")
    cfg = TMP / "t8r-capture.json"
    cfg.write_text(json.dumps({"phien_ban": 1, "nhom": ["555"], "profile_env": str(envf), "bucket": "kho", "url_env": "SINK_URL",
                               "key_env": ["SINK_KEY"]}), encoding="utf-8")
    code = r'''
import importlib.util as u, json, sys, pathlib
root = pathlib.Path(sys.argv[1])
def headers_of(cap):
    got = []
    cap._raw_request = lambda method, url, headers=None, **kw: got.append(headers) or (200, b"img", {"Content-Type": "image/png"})
    cap._fetch_image("https://cdn.example/a.png")
    return got[0]
out = {}
sp = u.spec_from_file_location("capture_compat_x", root / "capture_compat.py")
m3 = u.module_from_spec(sp); sp.loader.exec_module(m3)
out["style3"] = headers_of(m3.CaptureCompat.from_profile_env())
sys.path.insert(0, str(root))
from capture_compat import CaptureCompat
import features.media_capture as nmc
out["style1"] = headers_of(CaptureCompat.from_profile_env())
out["neutral"] = headers_of(nmc.MediaCapture.from_config())
out["explicit"] = headers_of(CaptureCompat.from_profile_env(fetch_headers={"User-Agent": "UA"}))
print(json.dumps(out))
'''
    res = _last_json(_isolated(code, env_extra={"CHAT_BRIDGE_MEDIA_CAPTURE_FILE": str(cfg), "ZALO_CHAT_LOG_DB": str(TMP / "t8r-khong-dung.db")}))
    assert res["style1"].get("Referer") == "https://zalo.me/" and res["style3"].get("Referer") == "https://zalo.me/", res
    assert "Referer" not in res["neutral"] and res["neutral"].get("User-Agent") == "Mozilla/5.0", res
    assert res["explicit"] == {"User-Agent": "UA"}, res


def test_shim_task8_caller_styles():
    """Các kiểu gọi tên cũ từ ngoài repo: sys.path (``from zalo_knowledge import ZaloKnowledge``),
    script ngoài (sys.path + ``from capture_compat import CaptureCompat`` + ``from_profile_env()``), script vỏ (sys.path '.' +
    ``import media_batch as mb; mb.nap_cau_hinh()['nhom'][gid]['thu_muc']``), tệp nạp theo đường (``spec_from_file_location("zalo_knowledge"|"zk", …)`` +
    ``add(loai=…, ten=…)``), skill ngoài (``spec_from_file_location("zalo_chat_log", …)``), SourceFileLoader."""
    envf = TMP / "t8.env"
    envf.write_text("SINK_URL=https://sink.example\nSINK_KEY=k\n", encoding="utf-8")
    cfg = TMP / "t8-capture.json"
    cfg.write_text(json.dumps({"phien_ban": 1, "nhom": ["555"], "profile_env": str(envf), "bucket": "kho", "url_env": "SINK_URL",
                               "key_env": ["SINK_KEY"]}), encoding="utf-8")
    for db in ("t8-style3.db", "t8-style3-chat.db"):
        for suffix in ("", "-wal", "-shm"):
            (TMP / (db + suffix)).unlink(missing_ok=True)
    gid = next(iter(json.loads((ROOT / "tests" / "fixtures" / "media-batch.test.json").read_text(encoding="utf-8"))["nhom"]))
    code = r'''
import importlib.util as u, json, os, sys, pathlib
from importlib.machinery import SourceFileLoader
root = pathlib.Path(sys.argv[1]); tmp = pathlib.Path(sys.argv[2]); gid = sys.argv[3]
out = {}
before = list(sys.path)
sp = u.spec_from_file_location("zalo_knowledge", root / "zalo_knowledge.py")
km = u.module_from_spec(sp); sp.loader.exec_module(km)
kb = km.ZaloKnowledge(str(tmp / "t8-style3.db"))
kid = kb.add(loai="nhân vật", ten="Chị Thử", bieu_dien=["thu"], mo_ta="m", boi_canh="b", nguon="n", trang_thai="active")
sp2 = u.spec_from_file_location("zk", root / "zalo_knowledge.py")
k2 = u.module_from_spec(sp2); sp2.loader.exec_module(k2)
sp3 = u.spec_from_file_location("zalo_chat_log", root / "zalo_chat_log.py")
cm = u.module_from_spec(sp3); sp3.loader.exec_module(cm)
ok_log = cm.ZaloChatLog(str(tmp / "t8-style3-chat.db")).log_message({"message_id": "1", "chat_id": "2", "chat_type": "group", "text": "x", "ts": 1})
out["style3"] = {"kid": kid, "ten": k2.ZaloKnowledge(str(tmp / "t8-style3.db")).lookup("thu")["ten"], "valid": "nhân vật" in km.VALID_LOAI,
                 "log": ok_log, "path_unchanged": before == list(sys.path)}
m2 = SourceFileLoader("capture_compat", str(root / "capture_compat.py")).load_module()
out["style2"] = {"name": m2.__name__, "has": all(hasattr(m2, n) for n in ("CaptureCompat", "normalize_capture_message", "TARGET_GROUPS")),
                 "path_unchanged": before == list(sys.path)}
sys.modules.pop("capture_compat", None)
sys.path.insert(0, str(root))
from zalo_knowledge import ZaloKnowledge
from capture_compat import CaptureCompat
import media_batch as mb, capture_compat, features.media_capture as nmc
c = CaptureCompat.from_profile_env()
g = mb.nap_cau_hinh()["nhom"].get(gid) or {}
out["style1"] = {"kb": ZaloKnowledge(str(tmp / "t8-style3.db")).lookup("chị thử")["id"], "configured": c.configured, "base": c.base_url,
                 "same": capture_compat is nmc and CaptureCompat is nmc.MediaCapture, "groups": sorted(capture_compat.TARGET_GROUPS),
                 "batch": [g.get("thu_muc"), "%g" % g.get("im_lang_giay", -1), bool(g.get("lenh"))]}
print(json.dumps(out, ensure_ascii=False))
'''
    res = _last_json(_isolated(code, str(TMP), gid, env_extra={"CHAT_BRIDGE_MEDIA_CAPTURE_FILE": str(cfg),
                                                                 "ZALO_MEDIA_BATCH_FILE": str(ROOT / "tests" / "fixtures" / "media-batch.test.json"),
                                                                 "ZALO_CHAT_LOG_DB": str(TMP / "t8-khong-dung.db")}))
    s3, s2, s1 = res["style3"], res["style2"], res["style1"]
    assert s3["kid"] == "KB-0001" and s3["ten"] == "Chị Thử" and s3["valid"] and s3["log"] is True and s3["path_unchanged"], s3
    assert s2["name"] == "features.media_capture" and s2["has"] and s2["path_unchanged"], s2
    assert s1["kb"] == "KB-0001" and s1["configured"] is True and s1["base"] == "https://sink.example" and s1["same"], s1
    assert s1["groups"] == ["555"] and s1["batch"][0] and s1["batch"][2], s1


def main() -> int:
    loi = 0
    for ten, ham in list(globals().items()):
        if ten.startswith("test_") and callable(ham):
            try:
                ham()
                print("PASS", ten)
            except Exception as exc:   # noqa: BLE001 — in đủ để biết ca nào
                loi += 1
                print("FAIL", ten, "-", repr(exc))
    print(f"KẾT QUẢ: {'FAIL' if loi else 'OK'} ({loi} ca lỗi)")
    return 1 if loi else 0


if __name__ == "__main__":
    sys.exit(main())
