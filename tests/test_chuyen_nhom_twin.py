"""scripts/chuyen_nhom.py — chế độ SONG SONG cách A: nhóm app SINH ĐÔI dùng CHUNG chat_id với nhóm Zalo.

Hai pha, không khe hở mất tin (I2): tệp đối chiếu nạp NÓNG còn route chỉ nạp khi khởi động lại.
  Pha 1  --song-song --zalo <ID Zalo> --app <conv> --profile <p> [--nguoi …] [--thu]
         chỉ thêm route workchat chat_id <ID Zalo> (route nằm chờ; route bí danh cũ vẫn phục vụ cuộc trò chuyện) — không ghi groups.
         Kiểm trước MỌI xung đột (profile khác route Zalo, không có route Zalo, ID / cuộc trò chuyện đã đối chiếu khác).
  → khởi động lại gateway
  Pha 2  --song-song --zalo <ID Zalo> --app <conv> --profile <p> --doi-chieu [--thu]
         ghi groups[<ID Zalo>] = <conv> (có hiệu lực ngay, route đã nạp); nhắc gỡ route bí danh cũ cùng cửa sổ.
  --bo-song-song --zalo <ID Zalo>: bỏ dòng groups + route; nhóm đã CHUYỂN HẲN (không còn route Zalo) → từ chối.
Chuyển hẳn / --ve-zalo trên nhóm ĐANG sinh đôi → từ chối (rà I1: sẽ sinh hai route trùng nền tảng + chat_id).
--nguoi áp được ở chế độ sinh đôi (rà M3). Sao lưu cùng giây không đè nhau (rà M6).
Chế độ bí danh cũ (--song-song --app) vẫn chạy: tests/test_chuyen_nhom.py.

Chạy: python tests/test_chuyen_nhom_twin.py (không cần pytest).
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.identity import IdentityMap, numeric_alias  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="chuyen-nhom-twin-"))
CFG = TMP / "config.yaml"
DC = TMP / "identity-map.json"
Z = "800000000000000332"
APP = "c_cF8JzDzR-E-I6QYx"
ALIAS = numeric_alias("9", APP)
GOC = f"""gateway:
  profile_routes:
  - name: tro-ly-nam-zalo-user-top-manager
    platform: zalo-user
    chat_id: '{Z}'
    profile: tro-ly-nam
  - name: tro-ly-hai-zalo-user-hai-111
    platform: zalo-user
    chat_id: '111111111111'
    profile: tro-ly-hai
  - name: tro-ly-nam-workchat-{ALIAS}
    platform: workchat
    chat_id: '{ALIAS}'
    profile: tro-ly-nam
  - name: tro-ly-hai-workchat-moved
    platform: workchat
    chat_id: '222222222222'
    profile: tro-ly-hai
"""
DC_GOC = {"_ghi_chu": "giữ", "groups": {"222222222222": "c_moved"}, "users": {"8000000000000000312": "u_y"}}
for p, cfg in (("tro-ly-nam", {"platform_toolsets": {"zalo-user": ["skills", "vision"]}, "display": {"platforms": {"zalo-user": {"x": 1}}}}),
               ("tro-ly-hai", {"platform_toolsets": {"zalo-user": ["skills"], "workchat": ["skills"]}})):
    (TMP / "profiles" / p).mkdir(parents=True)
    (TMP / "profiles" / p / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")

dem = {"pass": 0, "fail": 0}
TOP = ("--zalo", Z, "--app", APP, "--profile", "tro-ly-nam")


def ok(dk, mo_ta):
    dem["pass" if dk else "fail"] += 1
    print(("PASS " if dk else "FAIL ") + mo_ta)


def reset():
    CFG.write_text(GOC, encoding="utf-8")
    DC.write_text(json.dumps(DC_GOC, ensure_ascii=False), encoding="utf-8")


def chay(*a):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WORKCHAT_", "CHAT_NOIBO_"))}
    env.update(WORKCHAT_HERMES_CONFIG=str(CFG), WORKCHAT_IDENTITY_MAP=str(DC), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "chuyen_nhom.py"), *a], capture_output=True, text=True, encoding="utf-8",
                       env=env, timeout=60)
    return r.returncode, r.stdout + r.stderr


def routes():
    return yaml.safe_load(CFG.read_text(encoding="utf-8"))["gateway"]["profile_routes"]


def groups():
    return json.loads(DC.read_text(encoding="utf-8"))


def files():
    return CFG.read_text(encoding="utf-8"), DC.read_text(encoding="utf-8")


def backups():
    return sorted((TMP / "backups").glob("*.bak")) if (TMP / "backups").exists() else []


reset()
# 1. pha 1 chạy thử: in route + cảnh báo bộ công cụ, không ghi gì, KHÔNG nhắc ghi groups ở pha này
rc, out = chay("--song-song", *TOP, "--thu")
ok(rc == 0 and f"chat_id {Z}" in out and "CHẠY THỬ" in out and f"groups {Z} = {APP}" not in out, f"1 pha 1 --thu chỉ in route ({rc}) {out[-400:]}")
ok(files() == (GOC, json.dumps(DC_GOC, ensure_ascii=False)) and not backups(), "1 --thu không ghi, không sao lưu")
ok("CẢNH BÁO" in out and "platform_toolsets" in out and "display.platforms" in out, "1 profile thiếu platform_toolsets.workchat / display.platforms.workchat → CẢNH BÁO")

# 2. pha 1 chạy thật: CHỈ route; tệp đối chiếu không đổi (cuộc trò chuyện vẫn đi route bí danh tới khi khởi động lại + pha 2)
rc, out = chay("--song-song", *TOP)
rs = routes()
ok(rc == 0 and "--doi-chieu" in out, f"2 pha 1 rc 0, in lệnh pha 2 ({out[-400:]})")
ok({"name": f"tro-ly-nam-workchat-{Z}", "platform": "workchat", "chat_id": Z, "profile": "tro-ly-nam"} in rs and len(rs) == 5,
   f"2 thêm đúng một route workchat chat_id = ID Zalo ({rs})")
ok(any(r["platform"] == "zalo-user" and r["chat_id"] == Z for r in rs) and any(r["chat_id"] == ALIAS for r in rs), "2 route Zalo + route bí danh giữ nguyên")
ok(groups() == DC_GOC and IdentityMap(DC).chat_for_conversation(APP) is None, "2 pha 1 KHÔNG ghi groups (không có khe hở mất tin)")
ok([b.name.split(".")[0] for b in backups()] == ["config"], f"2 sao lưu config.yaml trước khi ghi ({[b.name for b in backups()]})")
if os.name != "nt":
    ok(all((b.stat().st_mode & 0o777) == 0o600 for b in backups()), "2 bản sao lưu mode 600")
rc, out = chay("--song-song", *TOP)
ok(rc == 0 and "đã có" in out and "--doi-chieu" in out and len(routes()) == 5, f"2b chạy lại pha 1: đã có route, nhắc pha 2 ({out[-300:]})")

# 3. pha 2: ghi groups; config.yaml không đổi; nhắc gỡ route bí danh cũ cùng cửa sổ
cfg_truoc = CFG.read_text(encoding="utf-8")
rc, out = chay("--song-song", *TOP, "--doi-chieu", "--thu")
ok(rc == 0 and f"groups {Z} = {APP}" in out and groups() == DC_GOC, f"3 pha 2 --thu in đối chiếu, không ghi ({out[-300:]})")
rc, out = chay("--song-song", *TOP, "--doi-chieu")
ok(rc == 0 and groups() == {"_ghi_chu": "giữ", "groups": {"222222222222": "c_moved", Z: APP}, "users": {"8000000000000000312": "u_y"}},
   f"3 pha 2 ghi groups, giữ người + ghi chú ({groups()})")
ok(CFG.read_text(encoding="utf-8") == cfg_truoc, "3 pha 2 không đụng config.yaml")
ok(IdentityMap(DC).chat_for_conversation(APP) == Z, "3 bộ vận chuyển đọc cùng tệp → cuộc trò chuyện app mang ID Zalo")
ok("--bo-song-song --app " + APP in out and ALIAS in out, "3 nhắc gỡ route bí danh cũ trong cùng cửa sổ")
ok(not list(TMP.glob("*.moi")), "3 không sót tệp tạm")
truoc = files()
rc, out = chay("--song-song", *TOP, "--doi-chieu")
ok(rc == 0 and "đã có" in out and files() == truoc, f"3b chạy lại pha 2 không đổi gì ({out[-300:]})")

# 4–8. từ chối, không ghi (kiểm ở MỌI pha)
for so, args, mong, mo_ta in (
        (4, ("--zalo", "111111111111", "--app", "c_hai", "--profile", "tro-ly-nam"), 3, "profile khác profile của route Zalo"),
        (5, ("--zalo", "999999999", "--app", "c_y", "--profile", "tro-ly-hai"), 4, "không có route Zalo cho ID đó"),
        (6, ("--zalo", "111111111111", "--app", "c_moved", "--profile", "tro-ly-hai"), 3, "cuộc trò chuyện đã đối chiếu với nhóm khác"),
        (7, ("--zalo", Z, "--app", "c_khac", "--profile", "tro-ly-nam"), 3, "ID Zalo đã đối chiếu với cuộc trò chuyện khác"),
        (8, ("--zalo", "abc", "--app", APP, "--profile", "tro-ly-nam"), 2, "ID Zalo không phải số")):
    for pha in ((), ("--doi-chieu",)):
        rc, out = chay("--song-song", *args, *pha)
        ok(rc == mong and files() == truoc, f"{so}{'b' if pha else ''} {mo_ta} → rc {mong}, không ghi ({rc}: {out[-200:]})")
rc, out = chay("--song-song", "--zalo", "111111111111", "--app", "c_hai", "--profile", "tro-ly-hai", "--doi-chieu")
ok(rc == 4 and "pha 1" in out and files() == truoc, f"8c pha 2 khi chưa có route workchat → từ chối, chỉ sang pha 1 ({rc}: {out[-200:]})")

# 9. profile đã khai workchat → không cảnh báo; cấu hình profile hỏng → chỉ cảnh báo
rc, out = chay("--song-song", "--zalo", "111111111111", "--app", "c_hai", "--profile", "tro-ly-hai", "--thu")
ok(rc == 0 and "CẢNH BÁO" not in out, f"9 profile đã có platform_toolsets.workchat → không cảnh báo ({out[-300:]})")
HAI_CFG = TMP / "profiles" / "tro-ly-hai" / "config.yaml"
hai_goc = HAI_CFG.read_text(encoding="utf-8")
HAI_CFG.write_text("platform_toolsets: [hỏng\n", encoding="utf-8")
rc, out = chay("--song-song", "--zalo", "111111111111", "--app", "c_hai", "--profile", "tro-ly-hai", "--thu")
ok(rc == 0 and "không đọc được cấu hình profile" in out, f"9b cấu hình profile hỏng (YAMLError) → chỉ cảnh báo, không hỏng lệnh ({rc}: {out[-200:]})")
HAI_CFG.write_text(hai_goc, encoding="utf-8")

# 10. chế độ bí danh từ chối cuộc trò chuyện đã đối chiếu (route bí danh không bao giờ nhận tin)
rc, out = chay("--song-song", "--app", APP, "--profile", "tro-ly-nam", "--thu")
ok(rc == 3 and Z in out, f"10 --song-song --app với cuộc trò chuyện đã đối chiếu → từ chối, chỉ sang cách A ({rc}: {out[-200:]})")

# 11. (rà I1) chuyển hẳn / quay lại Zalo trên nhóm ĐANG sinh đôi → từ chối, chỉ --bo-song-song trước (không sinh route trùng)
for so, args in (("11", ("--zalo", Z, "--app", APP)), ("11b", ("--zalo", Z, "--ve-zalo"))):
    rc, out = chay(*args)
    ok(rc == 3 and f"--bo-song-song --zalo {Z}" in out and files() == truoc, f"{so} {' '.join(args[2:])} trên nhóm sinh đôi → rc 3, không ghi ({rc}: {out[-250:]})")

# 12. bỏ route bí danh cũ (đường có sẵn) vẫn chạy
rc, out = chay("--bo-song-song", "--app", APP)
ok(rc == 0 and not any(r["chat_id"] == ALIAS for r in routes()), f"12 --bo-song-song --app bỏ route bí danh cũ ({out[-200:]})")

# 13. bỏ song song cách A: bỏ dòng đối chiếu + route workchat; route Zalo + đối chiếu khác giữ nguyên
rc, out = chay("--bo-song-song", "--zalo", Z)
rs = routes()
ok(rc == 0 and not any(r["platform"] == "workchat" and r["chat_id"] == Z for r in rs)
   and any(r["platform"] == "zalo-user" and r["chat_id"] == Z for r in rs), f"13 bỏ route workchat, giữ route Zalo ({out[-300:]})")
ok(groups() == DC_GOC, f"13 bỏ đúng dòng groups ({groups()})")
rc, out = chay("--bo-song-song", "--zalo", Z)
ok(rc == 4, f"13b bỏ lần hai → không có gì để bỏ, rc 4 ({rc})")
# sau khi bỏ, chuyển hẳn chạy được và đọc lại đúng: một route workchat, không còn route zalo-user cho Z
rc, out = chay("--zalo", Z, "--app", APP, "--thu")
ok(rc == 0, f"13c hết sinh đôi → chuyển hẳn chạy được ({out[-200:]})")

# 14. nhóm đã CHUYỂN HẲN (chỉ còn route workchat, không route Zalo) → --bo-song-song --zalo từ chối
truoc = files()
rc, out = chay("--bo-song-song", "--zalo", "222222222222")
ok(rc == 4 and files() == truoc and "--ve-zalo" in out, f"14 nhóm đã chuyển hẳn → từ chối, gợi ý --ve-zalo ({rc}: {out[-300:]})")

# 15. vòng đầy đủ: pha 1 → pha 2 → bỏ → về nguyên văn
reset()
assert chay("--song-song", *TOP)[0] == 0 and chay("--song-song", *TOP, "--doi-chieu")[0] == 0
rc, out = chay("--bo-song-song", "--zalo", Z)
ok(rc == 0 and CFG.read_text(encoding="utf-8") == GOC and groups() == DC_GOC, f"15 thêm rồi bỏ → về nguyên văn ({out[-200:]})")

# 16. (rà M3) --nguoi áp ở chế độ sinh đôi; --bo-song-song kèm --nguoi → báo lỗi, không lờ đi
reset()
rc, out = chay("--song-song", *TOP, "--nguoi", "8000000000000000333=u_bach")
ok(rc == 0 and groups()["users"] == {"8000000000000000312": "u_y", "8000000000000000333": "u_bach"} and Z not in groups()["groups"],
   f"16 pha 1 + --nguoi: ghi users (nạp nóng, vô hại), chưa ghi groups ({groups()})")
rc, out = chay("--song-song", *TOP, "--doi-chieu", "--nguoi", "8000000000000000315=u_bach")
ok(rc == 0 and groups()["groups"].get(Z) == APP and groups()["users"].get("8000000000000000315") == "u_bach", f"16b pha 2 + --nguoi ({groups()})")
rc, out = chay("--song-song", *TOP, "--nguoi", "khong-phai-so=u_x")
ok(rc == 2, f"16c --nguoi sai dạng → rc 2 ({rc})")
truoc = files()
rc, out = chay("--bo-song-song", "--zalo", Z, "--nguoi", "1=u")
ok(rc == 2 and files() == truoc, f"16d --bo-song-song kèm --nguoi → rc 2, không ghi ({rc}: {out[-200:]})")

# 17. (rà M6) hai lần sao lưu trong cùng một giây không đè nhau; bản đầu giữ đúng nội dung gốc
os.environ["WORKCHAT_HERMES_CONFIG"] = str(CFG)
spec = importlib.util.spec_from_file_location("chuyen_nhom_test", ROOT / "scripts" / "chuyen_nhom.py")
cn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cn)
tep = TMP / "sao-luu-thu.txt"
tep.write_text("bản 1", encoding="utf-8")
b1 = cn.sao_luu(tep)
tep.write_text("bản 2", encoding="utf-8")
b2 = cn.sao_luu(tep)
ok(b1 != b2 and b1.read_text(encoding="utf-8") == "bản 1" and b2.read_text(encoding="utf-8") == "bản 2", f"17 sao lưu cùng giây không đè ({b1.name}, {b2.name})")

print(f"KẾT QUẢ: test_chuyen_nhom_twin {dem['pass']} PASS / {dem['fail']} FAIL")
sys.exit(1 if dem["fail"] else 0)
