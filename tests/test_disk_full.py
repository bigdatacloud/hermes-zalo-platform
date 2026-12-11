"""Đĩa đầy (ENOSPC) thì mọi lần ghi của plugin hỏng — Zalo phải
xuống cấp NHẸ, không chết, không gửi đôi, không câm:
  - nhịp sống outbox ghi hỏng → vẫn nhận + gửi phiếu;
  - đã GỬI xong mà không ghi được biên nhận `.done.json` → không ném lỗi khỏi tác vụ (trước: "Task exception was never retrieved",
    phiếu kẹt `.working` tới lần restart); WARNING ghi rõ đã gửi hay chưa + mã tin, để người tra biết khỏi gửi lại;
  - ghi log chat hỏng → tin vẫn tới trợ lý.
(Credential Zalo ghi nguyên tử: tests/cred-atomic.test.js.)
"""
import asyncio
import errno
import json
import logging
import sys
import tempfile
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


def enospc_for(suffix):
    goc = Path.write_text

    def write_text(self, *a, **kw):
        if self.name.endswith(suffix):
            raise OSError(errno.ENOSPC, "No space left on device")
        return goc(self, *a, **kw)
    return goc, write_text


async def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    box, root = tmp / "zalo-send", tmp / "data"
    box.mkdir()
    root.mkdir()
    module.SEND_OUTBOX, module.SEND_OUTBOX_MEDIA_ROOT = box, root
    cap = Cap()
    module.logger.addHandler(cap)
    try:
        # 1. nhịp sống ghi hỏng → vẫn nhận + gửi phiếu
        goc, hong = enospc_for(".gateway-alive.tmp")
        Path.write_text = hong
        try:
            a = make(tmp)
            (box / "r1.json").write_bytes(json.dumps({"chat_id": GROUP, "type": "group", "message": "chào"}).encode())
            n = await a._outbox_tick()
        except Exception as exc:  # noqa: BLE001
            n = f"ném {type(exc).__name__}"
        finally:
            Path.write_text = goc
        ok(n == 1 and a._sidecar.calls and (box / "r1.done.json").exists(), f"nhịp sống hỏng: phiếu vẫn được gửi ({n})")

        # 2. gửi xong, biên nhận ghi hỏng → không ném, WARNING có kết quả + mã tin
        goc, hong = enospc_for(".done.json.tmp")
        Path.write_text = hong
        cap.rows.clear()
        try:
            a = make(tmp)
            (box / "r2.json").write_bytes(json.dumps({"chat_id": GROUP, "type": "group", "message": "chào 2"}).encode())
            work = box / "r2.working"
            (box / "r2.json").rename(work)
            await a._outbox_process(box / "r2.json", work)
            nem = None
        except Exception as exc:  # noqa: BLE001
            nem = type(exc).__name__
        finally:
            Path.write_text = goc
        ok(nem is None, f"biên nhận ghi hỏng: tác vụ không ném lỗi ({nem})")
        w = [m for lv, m in cap.rows if lv >= logging.WARNING and "r2" in m]
        ok(bool(w) and "ok=True" in w[0] and "m-1" in w[0], f"WARNING ghi đã gửi + mã tin để khỏi gửi lại: {w[:1]}")

        # 3. log chat ghi hỏng → không ném (tin vẫn đi tiếp)
        class LogHong:
            def log_message(self, m):
                raise OSError(errno.ENOSPC, "database or disk is full")
        a = make(tmp)
        a._chat_log = LogHong()
        cap.rows.clear()
        try:
            a._chat_log_write({"chat_id": GROUP, "chat_type": "group", "message_id": "x1", "text": "hi"})
            nem = None
        except Exception as exc:  # noqa: BLE001
            nem = type(exc).__name__
        ok(nem is None and any("chat capture failed" in m for _, m in cap.rows), f"log chat hỏng: nuốt + cảnh báo ({nem})")
    finally:
        module.logger.removeHandler(cap)
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
