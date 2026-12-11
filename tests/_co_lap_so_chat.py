"""Cô lập sổ chat cho test — import TRƯỚC khi nạp adapter.py / bot_adapter.py / features/chat_log.py (tên cũ zalo_chat_log.py) / __init__.py.

Ca gốc: chạy test trong container Hermes, test_adapter_policy.py dựng adapter mà không đặt
ZALO_CHAT_LOG_DB → sổ mặc định /opt/data/workspace/zalo_chat.db (sổ THẬT) nhận dòng của nhóm giả 'group-1' / 'owner-1'.

Import tệp này (một lần mỗi tiến trình) thì:
  - ZALO_CHAT_LOG_DB  → <thư mục tạm>/zalo_chat.db
  - ZALO_CHAT_LOG_FILE → <thư mục tạm>/chat-log.json = {"phien_ban": 1, "nhom": {}} (mọi chat vào sổ mặc định = sổ tạm). Không để biến trống:
    khi đó adapter đọc chat-log.json cạnh plugin — nơi đang chạy đó là tệp thật, nhóm có mã số sẽ được định tuyến vào sổ riêng THẬT của khách. Không
    trỏ vào tệp không có: biến đặt mà tệp thiếu = chặn mọi sổ, đổi hành vi test.
Gán THẲNG (không setdefault): container có thể đã đặt biến trỏ sổ thật. Test cần sổ / luật riêng thì tự gán SAU khi import (vd
test_chat_log_tenant, test_load_platform). Tiến trình con thừa hưởng biến. Canh gác: tests/test_co_lap_so_chat.py.
"""
import atexit
import json
import os
import shutil
import tempfile
from pathlib import Path

THU_MUC = Path(tempfile.mkdtemp(prefix="zalo-test-so-chat-"))
SO_CHAT = THU_MUC / "zalo_chat.db"
TEP_LUAT = THU_MUC / "chat-log.json"
TEP_LUAT.write_text(json.dumps({"phien_ban": 1, "nhom": {}}), encoding="utf-8")

os.environ["ZALO_CHAT_LOG_DB"] = str(SO_CHAT)
os.environ["ZALO_CHAT_LOG_FILE"] = str(TEP_LUAT)

atexit.register(shutil.rmtree, str(THU_MUC), True)   # Windows: sổ còn mở thì bỏ qua lỗi, thư mục tạm của hệ điều hành dọn sau
