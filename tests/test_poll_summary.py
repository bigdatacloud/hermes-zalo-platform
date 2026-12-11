"""sổ đếm bền: lần hỏi theo nhịp 2 phút không có gì mới chỉ ghi DEBUG,
bộ đếm `deaf_poll` sống trong tiến trình sidecar (mất mỗi lần restart) → không đối soát được cả ngày "Zalo có trả lời đều không, có tin
lỡ không". Adapter ghi MỘT dòng INFO mỗi giờ: số lần hỏi được Zalo trả lời (nhóm / cá nhân, đếm lần hỏi — không đếm trang lật), tin lỡ,
tin lấy bù; lúc tắt ghi phần dở. Script đối soát cộng các dòng này qua mọi lần restart."""
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_outbox import module  # noqa: E402 — nạp adapter.py với gateway giả

dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class Cap(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.rows = []

    def emit(self, record):
        self.rows.append((record.levelno, record.getMessage()))

    def tong(self):
        return [m for lv, m in self.rows if lv >= logging.INFO and "L-10 tổng hỏi theo nhịp" in m]


def main() -> int:
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    ok(hasattr(a, "_poll_summary_note"), "adapter có sổ tổng hỏi theo nhịp")
    if not hasattr(a, "_poll_summary_note"):
        print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
        return 1
    cap = Cap()
    module.logger.addHandler(cap)
    muc_cu = module.logger.level
    module.logger.setLevel(logging.DEBUG)   # logger gốc của plugin có thể ở WARNING — dòng tổng là INFO
    try:
        t = 1000.0
        for i in range(29):   # gần 1 giờ: 29 nhịp × (nhóm + cá nhân)
            a._poll_summary_note({"poll": True, "thread_type": "group", "page": 1, "missed": 0, "recovered": 0}, now=t + i * 120)
            a._poll_summary_note({"poll": True, "thread_type": "user", "page": 1, "missed": 0, "recovered": 0}, now=t + i * 120)
        a._poll_summary_note({"poll": True, "thread_type": "group", "page": 2, "missed": 1, "recovered": 3}, now=t + 3500)  # trang lật
        a._poll_summary_note({"poll": False, "thread_type": "group", "page": 1, "recovered": 5}, now=t + 3550)   # lấy bù lúc nối: không tính
        ok(cap.tong() == [], "chưa đủ 1 giờ: chưa ghi")
        a._poll_summary_note({"poll": True, "thread_type": "group", "page": 1, "missed": 2, "recovered": 2}, now=t + 3601)
        w = cap.tong()
        ok(len(w) == 1, f"đủ 1 giờ: đúng 1 dòng INFO ({len(w)})")
        ok(bool(w) and "nhóm=30" in w[0] and "cá nhân=29" in w[0], f"đếm LẦN HỎI, không đếm trang lật: {w[:1]}")
        ok(bool(w) and "tin lỡ=3" in w[0] and "lấy bù=5" in w[0], f"cộng tin lỡ + lấy bù của lần hỏi theo nhịp: {w[:1]}")
        a._poll_summary_note({"poll": True, "thread_type": "user", "page": 1, "missed": 0, "recovered": 0}, now=t + 3700)
        a._poll_summary_flush(why="tắt")
        w = cap.tong()
        ok(len(w) == 2 and "(tắt" in w[-1] and "cá nhân=1" in w[-1], f"lúc tắt ghi phần dở: {w[-1:]}")
        a._poll_summary_flush(why="tắt")
        ok(len(cap.tong()) == 2, "không có gì mới: không ghi dòng rỗng")
    finally:
        module.logger.removeHandler(cap)
        module.logger.setLevel(muc_cu)
    import inspect
    ok("_poll_summary_note" in inspect.getsource(module.ZaloUserAdapter._old_messages_probe), "probe gọi sổ tổng")
    # disconnect() ở lõi ChatAdapter gọi móc _on_disconnect_start; lớp Zalo ghi phần dở trong móc đó
    ok("_on_disconnect_start" in inspect.getsource(module.ZaloUserAdapter.disconnect)
       and "_poll_summary_flush" in inspect.getsource(module.ZaloUserAdapter._on_disconnect_start), "disconnect() ghi phần dở")
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
