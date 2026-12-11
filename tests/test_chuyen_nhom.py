"""scripts/chuyen_nhom.py: đổi đúng một dòng platform của đúng route, ghi đối chiếu, sao lưu, chạy thử không ghi, quay lại được.
Tệp đối chiếu script đọc / ghi phải là CHÍNH tệp bộ vận chuyển đọc (core.identity): tên mới `identity-map.json` khoá `groups` / `users`,
tên cũ `doi-chieu.json` khoá `nhom` / `nguoi` vẫn đọc được, luôn GHI tên mới. Biến môi trường tên mới WORKCHAT_*, tên cũ CHAT_NOIBO_*."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="chuyen-nhom-"))
CFG = TMP / "config.yaml"
DC = TMP / "identity-map.json"
GOC = """gateway:
  profile_routes:
  - name: tro-ly-bon-zalo-user-nhom-b-800000000000000330
    platform: zalo-user
    chat_id: '800000000000000330'
    profile: tro-ly-bon
  - name: tro-ly-hai-zalo-user-hai-111
    platform: zalo-user
    chat_id: '111111111111'
    profile: tro-ly-hai
  - name: tele
    platform: telegram
    chat_id: '800000000000000330'
    profile: tro-ly-chinh
"""
CFG.write_text(GOC, encoding="utf-8")


def chay(*a, cfg=CFG, dc=DC, legacy=False, plugin=ROOT):
    """Chạy script trong môi trường SẠCH về cấu hình kênh (gỡ mọi WORKCHAT_* / CHAT_NOIBO_*: container thật có thể đã đặt, script sẽ sửa
    config.yaml thật). dc=None: không đặt biến đường tệp đối chiếu → script dùng mặc định cạnh plugin."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WORKCHAT_", "CHAT_NOIBO_"))}
    ten = ("CHAT_NOIBO_HERMES_CONFIG", "CHAT_NOIBO_DOI_CHIEU") if legacy else ("WORKCHAT_HERMES_CONFIG", "WORKCHAT_IDENTITY_MAP")
    env[ten[0]] = str(cfg)
    if dc is not None:
        env[ten[1]] = str(dc)
    r = subprocess.run([sys.executable, str(plugin / "scripts" / "chuyen_nhom.py"), *a], capture_output=True, text=True, env=env, timeout=60)
    return r.returncode, r.stdout + r.stderr


rc, out = chay("--zalo", "800000000000000330", "--app", "c_nhomb", "--thu")
assert rc == 0 and "→  platform: workchat" in out and CFG.read_text(encoding="utf-8") == GOC and not DC.exists(), out
rc, out = chay("--zalo", "800000000000000330", "--app", "c_nhomb", "--nguoi", "8800000000000000001=u_an")
assert rc == 0, out
moi = CFG.read_text(encoding="utf-8")
assert moi.count("platform: workchat") == 1 and "chat-noibo" not in moi and moi.count("platform: zalo-user") == 1 and "platform: telegram" in moi, moi
assert json.loads(DC.read_text(encoding="utf-8")) == {"groups": {"800000000000000330": "c_nhomb"}, "users": {"8800000000000000001": "u_an"}}
assert len(list((TMP / "backups").glob("config.yaml.*.bak"))) == 1
rc, out = chay("--zalo", "800000000000000330", "--app", "c_khac")
assert rc == 3, out   # đã đối chiếu với cuộc trò chuyện khác → dừng
rc, out = chay("--zalo", "999999999", "--app", "c_x")
assert rc == 4 and "thấy 0" in out, out   # không có route
rc, out = chay("--zalo", "800000000000000330", "--ve-zalo")
assert rc == 0 and CFG.read_text(encoding="utf-8") == GOC, out
# Song song (mặc định nên dùng): thêm route app, route Zalo giữ nguyên; bỏ được; chạy thử không ghi.
sys.path.insert(0, str(ROOT))
from core.identity import numeric_alias  # noqa: E402
bd = numeric_alias("9", "c_dm_anh")
rc, out = chay("--song-song", "--app", "c_dm_anh", "--profile", "tro-ly-chinh", "--thu")
assert rc == 0 and bd in out and "WORKCHAT_ALLOWED_DIRECT_CHATS" in out and CFG.read_text(encoding="utf-8") == GOC, out
assert "CHAT_NOIBO" not in out, out   # lời nhắc chỉ nêu tên mới: không gợi người vận hành sửa tên cũ (tên mới đã có thì sửa tên cũ vô hiệu)
rc, out = chay("--song-song", "--app", "c_dm_anh", "--profile", "tro-ly-chinh")
assert rc == 0, out
import yaml  # noqa: E402
rs = yaml.safe_load(CFG.read_text(encoding="utf-8"))["gateway"]["profile_routes"]
assert len(rs) == 4 and {"platform": "workchat", "chat_id": bd, "profile": "tro-ly-chinh", "name": f"tro-ly-chinh-workchat-{bd}"} in rs, rs
assert CFG.read_text(encoding="utf-8").count("platform: zalo-user") == 2, "route Zalo giữ nguyên"
rc, out = chay("--song-song", "--app", "c_dm_anh", "--profile", "tro-ly-chinh")
assert rc == 0 and "đã có" in out and len(yaml.safe_load(CFG.read_text(encoding="utf-8"))["gateway"]["profile_routes"]) == 4, out
rc, out = chay("--bo-song-song", "--app", "c_dm_anh")
assert rc == 0 and CFG.read_text(encoding="utf-8") == GOC, (out, CFG.read_text(encoding="utf-8"))
rc, out = chay("--bo-song-song", "--app", "c_dm_anh")
assert rc == 4, out

# --- Tên cũ vẫn chạy: biến CHAT_NOIBO_*, tệp khoá nhom / nguoi (+ ghi chú) → ghi lại bằng khoá mới, không rớt entry nào, giữ ghi chú.
CFG2, LEG = TMP / "config2.yaml", TMP / "legacy" / "doi-chieu.json"
CFG2.write_text(GOC, encoding="utf-8")
LEG.parent.mkdir()
LEG.write_text(json.dumps({"_ghi_chu": "giữ", "nhom": {"800000000000000330": "c_nhomb"}, "nguoi": {"8800000000000000001": "u_an"}}), encoding="utf-8")
rc, out = chay("--zalo", "800000000000000330", "--app", "c_khac", cfg=CFG2, dc=LEG, legacy=True)
assert rc == 3 and "c_nhomb" in out and CFG2.read_text(encoding="utf-8") == GOC, out   # đọc được khoá nhom của tệp cũ → thấy đã đối chiếu
rc, out = chay("--zalo", "111111111111", "--app", "c_hai", cfg=CFG2, dc=LEG, legacy=True)
assert rc == 0 and "deprecated env CHAT_NOIBO_HERMES_CONFIG" in out, out
assert json.loads(LEG.read_text(encoding="utf-8")) == {"_ghi_chu": "giữ", "groups": {"800000000000000330": "c_nhomb", "111111111111": "c_hai"},
                                                       "users": {"8800000000000000001": "u_an"}}, LEG.read_text(encoding="utf-8")

# --- Mặc định (không đặt biến đường tệp): script đọc / ghi CÙNG tệp mà bộ vận chuyển đọc — identity-map.json cạnh plugin, tệp cũ làm dự phòng.
# Dựng một bản sao plugin để tệp mặc định nằm trong thư mục tạm (không đụng gốc repo).
from core.identity import IdentityMap  # noqa: E402
PL = TMP / "plugin"
(PL / "scripts").mkdir(parents=True)
shutil.copy2(ROOT / "scripts" / "chuyen_nhom.py", PL / "scripts" / "chuyen_nhom.py")
for directory in ("core", "features", "transports"):   # transports/workchat/transport.py nạp features.outbound_guard (chốt chặn nhóm)
    shutil.copytree(ROOT / directory, PL / directory, ignore=shutil.ignore_patterns("__pycache__"))
CFG3 = TMP / "config3.yaml"
CFG3.write_text(GOC, encoding="utf-8")
OLD, NEW = PL / "doi-chieu.json", PL / "identity-map.json"
OLD.write_text(json.dumps({"nhom": {"800000000000000330": "c_cu"}, "nguoi": {}}), encoding="utf-8")
rc, out = chay("--zalo", "111111111111", "--app", "c_moi", cfg=CFG3, dc=None, plugin=PL)
assert rc == 0, out
# chỉ có tệp cũ: đọc nó, ghi tên mới với ĐỦ entry (cũ + mới); tệp cũ không bị sửa
assert json.loads(NEW.read_text(encoding="utf-8")) == {"groups": {"800000000000000330": "c_cu", "111111111111": "c_moi"}, "users": {}}
assert json.loads(OLD.read_text(encoding="utf-8")) == {"nhom": {"800000000000000330": "c_cu"}, "nguoi": {}}
reader = IdentityMap(NEW, OLD)   # đúng cặp đường bộ vận chuyển dùng khi không đặt biến
assert reader.chat_for_conversation("c_moi") == "111111111111" and reader.chat_for_conversation("c_cu") == "800000000000000330"
# có cả hai tệp: tệp mới thắng (tệp cũ nói khác thì bị bỏ qua) — script phải thấy cùng điều bộ vận chuyển thấy
OLD.write_text(json.dumps({"nhom": {"800000000000000330": "c_chi_o_tep_cu"}}), encoding="utf-8")
rc, out = chay("--zalo", "800000000000000330", "--app", "c_cu", cfg=CFG3, dc=None, plugin=PL)
assert rc == 0 and "đã đối chiếu" not in out and "KHÔNG ĐẠT" not in out, out   # nếu đọc nhầm tệp cũ sẽ rc 3
print("KẾT QUẢ: test_chuyen_nhom PASS")
