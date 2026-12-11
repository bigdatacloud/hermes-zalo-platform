"""Câu chữ plugin tự gửi cho người dùng (báo lỗi, gửi lại, chưa gửi được file) KHÔNG mang tên trợ lý — plugin dùng chung cho mọi
profile / nơi dùng, tên hiển thị của trợ lý là việc của SOUL, và câu chữ này đi tới mọi nơi dùng.
Tên cần chặn nạp từ tệp ngoài (ZALO_TU_CAM_FILE, mỗi dòng một biểu thức chính quy). Chạy: python tests/test_cau_bao_khong_ten_ma.py"""
import os
import re
import sys
from pathlib import Path

# câu báo chung nằm ở lõi core/adapter.py, câu riêng của kênh ở transports/<kênh>/adapter.py — quét cả ba tệp thật
src = "\n".join((Path(__file__).resolve().parents[1] / f).read_text(encoding="utf-8")
                for f in ("transports/zalo/adapter.py", "transports/workchat/adapter.py", "core/adapter.py"))
# mọi hằng chuỗi mở đầu bằng biểu tượng báo trạng thái là câu gửi thẳng cho người dùng
cau = re.findall(r'f?"((?:⚠️|♻️)[^"\n]*)"', src)
them = os.environ.get("ZALO_TU_CAM_FILE")
mau = [re.compile(d.strip(), re.I) for d in Path(them).read_text(encoding="utf-8").splitlines() if d.strip() and not d.startswith("#")] if them else []
loi = [c for c in cau if any(p.search(c) for p in mau)]
print(f"{len(cau)} câu báo, {len(loi)} câu còn tên mã")
for c in loi:
    print("FAIL", c[:90])
ok = len(cau) >= 4 and not loi
print("1 PASS / 0 FAIL" if ok else "0 PASS / 1 FAIL")
sys.exit(0 if ok else 1)
