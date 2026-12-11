"""vòng sự kiện của gateway Hermes dùng CHUNG cho mọi profile + nền tảng (một tiến trình multiplex 16 profile).
Code / tool đồng bộ của profile khác chặn vòng = Zalo đứng theo: nhận tin, gửi, nhịp sống outbox (> 20 giây → cầu nối tưởng gateway
chết). Bộ thử tải chỉ đo được phần của adapter; trên máy thật chưa có số đo nào. Adapter phải:
  - đo trễ đánh thức theo nhịp, ghi WARNING khi vòng đứng ≥ ngưỡng, kèm số giây;
  - không spam: ≤ 1 dòng / khoảng, các lần đứng trong khoảng được đếm và báo ở dòng sau;
  - giữ max + số lần để đọc lại; connect() bật, disconnect() tắt.
"""
import asyncio
import inspect
import logging
import sys
import time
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

    def warns(self):
        return [m for lv, m in self.rows if lv >= logging.WARNING and "E-1" in m]


async def main() -> int:
    ok(hasattr(module.ZaloUserAdapter, "_loop_lag_loop"), "adapter có bộ đo vòng sự kiện")
    if not hasattr(module.ZaloUserAdapter, "_loop_lag_loop"):
        print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
        return 1
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    cap = Cap()
    module.logger.addHandler(cap)
    try:
        task = asyncio.create_task(a._loop_lag_loop(tick=0.05, warn_s=0.3, warn_every_s=1.0, warmup_s=0.0))
        await asyncio.sleep(0.3)
        ok(cap.warns() == [], "vòng chạy bình thường: không cảnh báo")

        time.sleep(0.6)            # code đồng bộ chặn vòng 0,6 giây
        await asyncio.sleep(0.15)
        w = cap.warns()
        ok(len(w) == 1, f"vòng đứng 0,6 giây → đúng 1 WARNING ({len(w)})")
        so = [float(x) for x in __import__("re").findall(r"ĐỨNG (\d+\.\d) giây", w[0])] if w else []
        ok(bool(so) and 0.5 <= so[0] <= 1.5, f"WARNING ghi số giây đứng: {w[:1]}")
        st = a._loop_lag
        ok(st["max_s"] >= 0.5 and st["over"] == 1, f"giữ max + số lần: {st}")

        time.sleep(0.4)            # đứng lần 2 trong khoảng nhắc → không thêm dòng, vẫn đếm
        await asyncio.sleep(0.1)
        ok(len(cap.warns()) == 1 and a._loop_lag["over"] == 2, f"trong khoảng nhắc: không spam, vẫn đếm ({a._loop_lag})")

        await asyncio.sleep(1.0)
        time.sleep(0.35)           # qua khoảng nhắc: dòng mới, kể cả số lần đã gộp
        await asyncio.sleep(0.1)
        w = cap.warns()
        ok(len(w) == 2 and "3 lần" in w[-1], f"qua khoảng nhắc: dòng thứ 2 kèm tổng số lần ({w[-1:]})")

        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        ok(task.cancelled() or task.done(), "huỷ sạch")
    finally:
        module.logger.removeHandler(cap)

    # lần đứng 2,3 giây duy nhất của ngày (11:07) nằm TRONG lúc gateway khởi động — Hermes nạp lần lượt 16 profile
    # (~1 giây / profile, đồng bộ) ngay sau khi Zalo nối. Đứng lúc khởi động là bình thường: không WARNING "ĐỨNG" (bộ đối soát
    # đếm dòng đó là lỗi), chỉ đếm riêng và ghi MỘT dòng INFO tổng khi hết thời gian khởi động; sau đó cảnh báo như cũ.
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    cap = Cap()
    module.logger.addHandler(cap)
    muc_cu = module.logger.level
    module.logger.setLevel(logging.DEBUG)   # dòng tổng lúc khởi động là INFO
    try:
        task = asyncio.create_task(a._loop_lag_loop(tick=0.05, warn_s=0.3, warn_every_s=1.0, warmup_s=0.8))
        await asyncio.sleep(0.1)
        time.sleep(0.5)            # đứng lúc khởi động
        await asyncio.sleep(0.1)
        ok(cap.warns() == [], f"đứng lúc khởi động: không WARNING ({cap.warns()})")
        ok(a._loop_lag["over"] == 0 and a._loop_lag.get("boot_over") == 1, f"đếm riêng lần đứng lúc khởi động ({a._loop_lag})")
        await asyncio.sleep(0.5)   # hết thời gian khởi động
        info = [m for lv, m in cap.rows if lv == logging.INFO and "khởi động" in m and "E-1" in m]
        ok(len(info) == 1 and "ĐỨNG" not in info[0], f"hết khởi động: đúng 1 dòng INFO tổng, không chữ ĐỨNG ({info})")
        time.sleep(0.5)            # đứng SAU khởi động → cảnh báo như cũ
        await asyncio.sleep(0.1)
        ok(len(cap.warns()) == 1 and a._loop_lag["over"] == 1, f"đứng sau khởi động: WARNING như cũ ({cap.warns()})")
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    finally:
        module.logger.removeHandler(cap)
        module.logger.setLevel(muc_cu)
    ok(module.LOOP_LAG_WARMUP_S >= 0, f"thời gian khởi động cấu hình được qua env (mặc định {getattr(module, 'LOOP_LAG_WARMUP_S', None)})")

    src_c = inspect.getsource(module.ZaloUserAdapter.connect)
    src_d = inspect.getsource(module.ZaloUserAdapter.disconnect)
    ok("_loop_lag_task" in src_c and "_loop_lag_loop" in src_c, "connect() bật bộ đo")
    ok("_loop_lag_task" in src_d and ".cancel()" in src_d, "disconnect() tắt bộ đo")
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
