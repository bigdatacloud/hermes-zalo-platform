"""Các dòng mức THẤP trước đây chỉ được rà mã, chưa có test giữ:
  B-2  outbox nhận phiếu theo TUỔI (mtime), không theo tên — phiếu cầu nối (br-…) cũ không bị phiếu sidecar (sc-…) mới chen trước.
  N-2  tắt khi còn tin chờ: đếm + WARNING số tin bỏ, dọn sạch hàng đợi / worker (tin tới sau không vào hàng đợi cũ).
  N-3  bộ đếm việc ghi log chờ cộng ở luồng sự kiện, trừ ở luồng ghi — dưới tải về đúng 0 (không lệch vì không nguyên tử).
"""
import asyncio
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_outbox import make, module  # noqa: E402 — nạp adapter.py với gateway giả

dem = {"pass": 0, "fail": 0}
GROUP = "8000000000000000314"


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class Cap(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.rows = []

    def emit(self, record):
        self.rows.append((record.levelno, record.getMessage()))


async def b2() -> None:
    tmp = Path(tempfile.mkdtemp())
    box = tmp / "zalo-send"
    box.mkdir()
    module.SEND_OUTBOX, module.SEND_OUTBOX_MEDIA_ROOT = box, tmp
    now = time.time()
    for name, age in (("sc-moi", 1), ("br-cu", 30), ("aa-giua", 10)):   # tên xếp chữ: aa < br < sc; tuổi: br cũ nhất
        p = box / f"{name}.json"
        p.write_text(json.dumps({"chat_id": GROUP, "type": "group", "message": name}))
        os.utime(p, (now - age, now - age))
    a = make(tmp)
    await a._outbox_tick()
    thu_tu = [c.get("message") or c.get("text") for c in a._sidecar.calls]
    ok(thu_tu == ["br-cu", "aa-giua", "sc-moi"], f"B-2 phiếu cũ gửi trước, không theo tên: {thu_tu}")


async def n2() -> None:
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    q1, q2 = asyncio.Queue(), asyncio.Queue()
    for i in range(3):
        q1.put_nowait(i)
    q2.put_nowait("x")

    async def ngu(q):
        await asyncio.sleep(3600)
    w1, w2 = asyncio.create_task(ngu(q1)), asyncio.create_task(ngu(q2))
    a._inbound_queues, a._inbound_workers = {"c1": q1, "c2": q2}, {"c1": w1, "c2": w2}
    cap = Cap()
    module.logger.addHandler(cap)
    try:
        t0 = time.monotonic()
        await a._stop_inbound_workers()
        dt = time.monotonic() - t0
    finally:
        module.logger.removeHandler(cap)
    w = [m for lv, m in cap.rows if lv >= logging.WARNING]
    ok(bool(w) and "4 queued" in w[0], f"N-2 WARNING đếm đúng số tin bỏ: {w[:1]}")
    ok(w1.cancelled() and w2.cancelled() and dt < 1, f"N-2 huỷ worker, không chờ hết hạn ({dt:.2f} giây)")
    ok(a._inbound_queues == {} and a._inbound_workers == {}, "N-2 dọn sạch hàng đợi + worker")


async def n3() -> None:
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._chat_log_write = lambda m: None   # ghi giả, nhanh — đo bộ đếm
    for i in range(3000):
        a._chat_log_submit({"message_id": str(i)})
        if i % 500 == 0:
            await asyncio.sleep(0)
    a._chat_log_pool.shutdown(wait=True)
    ok(a._chat_log_pending[0] == 0, f"N-3 bộ đếm việc chờ về 0 sau 3.000 lần ghi ({a._chat_log_pending[0]})")


async def main() -> int:
    await b2()
    await n2()
    await n3()
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
