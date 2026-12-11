"""Bộ canh: repo này chỉ giữ plugin dùng chung — không ID thật, không tên tổ chức / trợ lý / người / nhóm của một nơi dùng.

Quy tắc ID (không liệt kê ID thật nào): số 15–20 chữ số phải LÀ ID GIẢ theo một trong các dạng của ``id_gia`` hoặc là hằng số học ở
``HANG``; mọi số khác coi là ID thật. Từ riêng của nơi dùng KHÔNG BAO GIỜ ghi trong repo: nạp từ tệp ngoài qua ``ZALO_TU_CAM_FILE`` (mỗi dòng
một biểu thức chính quy, ``#`` là chú thích); không đặt biến thì chỉ kiểm quy tắc ID. Không có danh sách ngoại lệ.

Chạy: python tests/test_khong_rieng_noi_dung.py [--liet-ke]
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Hằng để thử độ chính xác số nguyên (2^53 ± 1, 2^63 − 1, số bị làm tròn) — không phải ID
HANG = re.compile(r"^(9007199254740" r"99\d(\d{3})?|92233720368" r"5477580[67]|71401870" r"62049092000)$")


def id_gia(s: str) -> bool:
    """1–2 chữ số đầu + ít nhất 9 số 0 + tối đa 4 số cuối · mọi chữ số giống nhau · dãy đếm 123… / 987… · khối lặp 999888777…"""
    return bool(re.match(r"^[1-9]{1,2}0{9,}\d{0,4}$", s) or len(set(s)) == 1 or s in "12345678901234567890" * 2 or s in "09876543210987654321" * 2
                or re.match(r"^(?:(\d)\1\1){5,6}$", s))


def tep():
    try:
        r = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return [x for x in r.stdout.decode("utf-8").split("\0") if x and (ROOT / x).is_file()]


def quet(chu: str, mau):
    ra = []
    for so, dong in enumerate(chu.splitlines(), 1):
        for s in re.findall(r"(?<!\d)\d{15,20}(?!\d)", dong):
            if not id_gia(s) and not HANG.match(s):
                ra.append((so, "ID " + s[:2] + "…" + s[-2:]))
        ra += [(so, "từ «%s»" % m.group(0)) for p in mau for m in [p.search(dong)] if m]
    return ra


def main() -> int:
    # tự thử bộ canh
    assert id_gia("1000000000000000001") and id_gia("770000000000000009") and id_gia("999888777666555444") and id_gia("1234567890123456789")
    assert not id_gia("13579246801" "35792468") and not id_gia("44123456780" "12345678") and not id_gia("10002030004" "05000607")
    them = os.environ.get("ZALO_TU_CAM_FILE")
    dong = Path(them).read_text(encoding="utf-8").splitlines() if them else []
    mau = [re.compile(x, re.I) for x in (d.strip() for d in dong) if x and not x.startswith("#")]
    ds = tep()
    if ds is None:
        print("BỎ QUA: không phải cây git")
        return 0
    loi = []
    for rel in ds:
        try:
            chu = (ROOT / rel).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        vi = quet(chu, mau) + [(0, "tên tệp") for p in mau if p.search(rel)]
        loi += [f"{rel}:{so}: {gi}" for so, gi in vi]
    for x in (loi if "--liet-ke" in sys.argv else loi[:60]):
        print("FAIL", x)
    print(f"{len(ds)} tệp · {len(loi)} vi phạm · từ cấm ngoài: {'có' if them else 'không'}")
    return 1 if loi else 0


if __name__ == "__main__":
    sys.exit(main())
