"""Mặc định của mã chạy không mang tên riêng của một nơi dùng; nơi dùng đặt lại được bằng biến môi trường.

Chạy: python tests/test_mac_dinh_chung.py
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIEN = ("ZALO_CHAT_LOG_DB", "HERMES_HOME", "ZALO_DOI_SOAT_NHOM", "ZALO_DOI_SOAT_BOT", "WORKCHAT_APP_NAME")


def chay(ma, **env):
    e = {k: v for k, v in os.environ.items() if k not in BIEN}
    e.update(env, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, *ma], cwd=ROOT, env=e, capture_output=True, text=True, encoding="utf-8")


def so_chat(**env):
    r = chay(["-c", "from features import chat_log as c; print(c.default_db_path())"], **env)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip().replace("\\", "/")


# sổ chat mặc định là một đường cố định (không theo HERMES_HOME của từng profile), biến ZALO_CHAT_LOG_DB thắng
assert so_chat() == "/opt/data/workspace/zalo_chat.db"
assert so_chat(HERMES_HOME="/nha/khac") == "/opt/data/workspace/zalo_chat.db"
assert so_chat(HERMES_HOME="/nha/khac", ZALO_CHAT_LOG_DB="/so/rieng.db") == "/so/rieng.db"

# chữ đưa cho mô hình: tên ứng dụng chat và tên trợ lý lấy từ cấu hình
wc = (ROOT / "transports" / "workchat" / "adapter.py").read_text(encoding="utf-8")
assert "You are chatting in {_app_name()}" in wc
ns = {"os": os}
exec(re.search(r"^def _app_name.*?(?=^\S)", wc, re.S | re.M).group(0), ns)
os.environ.pop("WORKCHAT_APP_NAME", None)
assert ns["_app_name"]() == "the workchat app"
os.environ["WORKCHAT_APP_NAME"] = " Chat Mẫu "
assert ns["_app_name"]() == "Chat Mẫu"
assert 'self._platform_env("ASSISTANT_NAME", "") or "trợ lý"' in (ROOT / "core" / "adapter.py").read_text(encoding="utf-8")
print("mặc định chung: đạt")
