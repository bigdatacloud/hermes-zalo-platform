"""Hai nơi dùng khác nhau chỉ khác tệp cấu hình / biến môi trường, không khác mã.

Nơi thứ nhất = không khai gì (mặc định trung tính). Nơi thứ hai = một phòng khám giả: gốc dữ liệu, câu hiện ra, chủ đề việc, tệp chụp tin riêng.
Chạy: python tests/test_cau_hinh_noi_dung.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import _co_lap_so_chat  # noqa: F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="cau-hinh-"))
BIEN = ("CHAT_BRIDGE_DATA_ROOT", "CHAT_BRIDGE_TEXTS_FILE", "CHAT_BRIDGE_TOPICS_FILE", "CHAT_BRIDGE_MEDIA_CAPTURE_FILE",
        "ZALO_CHAT_LOG_DB", "ZALO_USER_SEND_OUTBOX")
MA = """
import json, sys
from core import settings as s
from features import chat_log as c, media_capture as m
cap = m.MediaCapture.from_config()
print(json.dumps({
    "goc": s.data_root(), "so": c.default_db_path(), "chu_de": c.classify("nhờ đặt lịch khám răng cho bé, bác sĩ báo lỗi máy chụp"),
    "cau": s.text("heartbeat_dm", "đang làm ({phut} phút)"), "loi": s.text("error_group", "có lỗi"),
    "nhom": sorted(m.TARGET_GROUPS), "nhat_ky": cap.log_path.name, "cho": cap.dlq_path.name, "bang": cap.table}))
"""


def chay(**env):
    e = {k: v for k, v in os.environ.items() if k not in BIEN}
    e.update(env, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-c", MA], cwd=ROOT, env=e, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1]), r.stderr


def tep(ten, noi_dung):
    f = TMP / ten
    f.write_text(noi_dung if isinstance(noi_dung, str) else json.dumps(noi_dung, ensure_ascii=False), encoding="utf-8")
    return str(f)


mot, _ = chay()
assert mot == {"goc": "/opt/data", "so": "/opt/data/workspace/zalo_chat.db", "chu_de": "sự cố", "cau": "đang làm ({phut} phút)",
               "loi": "có lỗi", "nhom": [], "nhat_ky": "media-capture.log", "cho": "media-capture.dlq.jsonl", "bang": "bridge_inbox"}, mot

HAI = dict(
    CHAT_BRIDGE_DATA_ROOT="/srv/phong-kham/",
    CHAT_BRIDGE_TEXTS_FILE=tep("cau.json", {"heartbeat_dm": "Phòng khám đang xử lý, đã {phut} phút"}),
    CHAT_BRIDGE_TOPICS_FILE=tep("chu-de.json", {"lịch khám": ["khám", "bác sĩ", "nha sĩ"], "thuốc": ["thuốc", "đơn"]}),
    CHAT_BRIDGE_MEDIA_CAPTURE_FILE=tep("chup.json", {"version": 1, "groups": ["7"], "bucket": "b", "url_env": "U", "key_env": "K",
                                                     "table": "hop_thu", "log_file": "chup-cu.log", "dlq_file": "chup-cu.jsonl"}),
)
hai, _ = chay(**HAI, U="http://127.0.0.1:1", K="x")
assert hai == {"goc": "/srv/phong-kham", "so": "/srv/phong-kham/workspace/zalo_chat.db", "chu_de": "lịch khám",
               "cau": "Phòng khám đang xử lý, đã {phut} phút", "loi": "có lỗi", "nhom": ["7"], "nhat_ky": "chup-cu.log",
               "cho": "chup-cu.jsonl", "bang": "hop_thu"}, hai

# cấu hình hỏng → mặc định + một dòng cảnh báo, không vỡ
hong, loi = chay(CHAT_BRIDGE_TEXTS_FILE=tep("hong.json", "{"), CHAT_BRIDGE_TOPICS_FILE=tep("hong2.json", {"a": "không phải danh sách"}))
assert hong["cau"] == mot["cau"] and hong["chu_de"] == mot["chu_de"], hong
assert "CHAT_BRIDGE_TEXTS_FILE" in loi and "CHAT_BRIDGE_TOPICS_FILE" in loi, loi
# câu thiếu chỗ điền → giữ câu mặc định (mã gọi .format(phut=…) không vỡ)
lech, _ = chay(CHAT_BRIDGE_TEXTS_FILE=tep("lech.json", {"heartbeat_dm": "chờ {gio}"}))
assert lech["cau"] == mot["cau"]
# log_file là tên tệp, không phải đường dẫn → cấu hình hỏng → không chụp nhóm nào
duong, _ = chay(CHAT_BRIDGE_MEDIA_CAPTURE_FILE=tep("duong.json", {"version": 1, "groups": ["7"], "log_file": "../x.log"}))
assert duong["nhom"] == []
print("cấu hình nơi dùng: đạt")
