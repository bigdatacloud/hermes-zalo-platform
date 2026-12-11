"""Sidecar phục vụ nhiều yêu cầu cùng lúc.

Ca gốc: một lệnh gửi file treo 180 giây giữ `_send_lock` suốt lúc CHỜ kết quả -> mọi tin trả lời và
"đang gõ" của mọi trợ lý xếp hàng sau nó (log "typing FAILED ... cancelled(wait_for)" mỗi 3,5 giây). Khoá chỉ được giữ lúc
GHI lệnh; gửi file đi làn riêng có giới hạn; connect giữ độc quyền; kết quả đến muộn bị bỏ, không lẫn vào hàng sự kiện.
Sidecar giả = tiến trình Python đọc từng dòng, trả lời theo `delay` trong lệnh (mỗi lệnh một luồng, như sidecar Node).
"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_outbox import module  # noqa: E402 — nạp adapter.py với gateway giả

FAKE = r'''
import json, sys, threading, time
lock = threading.Lock()
def tra(req):
    time.sleep(float(req.get("delay", 0)))
    with lock:
        sys.stdout.write(json.dumps({"ok": True, "op": req.get("op"), "tag": req.get("tag"), "request_id": req.get("request_id")}) + "\n")
        sys.stdout.flush()
for line in sys.stdin:
    if line.strip():
        threading.Thread(target=tra, args=(json.loads(line),), daemon=True).start()
'''


async def mo_sidecar(tmp: Path):
    script = tmp / "fake_sidecar.py"
    script.write_text(FAKE, encoding="utf-8")
    sc = module._SidecarProc()
    sc.proc = await asyncio.create_subprocess_exec(
        sys.executable, str(script), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    asyncio.create_task(sc._read_loop())
    return sc


async def chay(tmp: Path) -> None:
    sc = await mo_sidecar(tmp)
    try:
        # 1. lệnh gửi file chậm KHÔNG chặn "đang gõ" / tin chữ
        cham = asyncio.create_task(sc.request({"op": "send_attachment", "delay": 2, "tag": "file"}, timeout=10))
        await asyncio.sleep(0.1)
        t0 = time.monotonic()
        r = await sc.request({"op": "typing", "delay": 0, "tag": "go"}, timeout=5)
        nhanh = time.monotonic() - t0
        assert r["tag"] == "go" and nhanh < 0.8, f"typing phải trả ngay khi file đang gửi, mất {nhanh:.2f}s"
        assert (await cham)["tag"] == "file"
        print(f"PASS gửi file chậm 2s không chặn typing ({nhanh * 1000:.0f} ms)")

        # 2. kết quả trả về đúng người hỏi khi nhiều lệnh chạy xen nhau
        tags = [f"t{i}" for i in range(6)]
        rs = await asyncio.gather(*[sc.request({"op": "send", "delay": 0.3 - i * 0.05, "tag": t}, timeout=5)
                                    for i, t in enumerate(tags)])
        assert [x["tag"] for x in rs] == tags, rs
        print("PASS 6 lệnh xen nhau, mỗi lệnh nhận đúng kết quả của mình")

        # 3. làn gửi file giới hạn: lệnh file thứ (giới hạn + 1) phải chờ
        lim = module.SIDECAR_MAX_ATTACH
        t0 = time.monotonic()
        await asyncio.gather(*[sc.request({"op": "send_attachment", "delay": 1, "tag": f"f{i}"}, timeout=10)
                               for i in range(lim + 1)])
        tong = time.monotonic() - t0
        assert 1.8 < tong < 3.5, f"{lim + 1} file với làn {lim} phải mất ~2s, mất {tong:.2f}s"
        print(f"PASS làn gửi file tối đa {lim} lệnh cùng lúc ({lim + 1} file mất {tong:.1f}s)")

        # 4. connect độc quyền: lệnh gửi đến sau connect phải chờ connect xong (không rơi vì 'not connected')
        ket_noi = asyncio.create_task(sc.request({"op": "connect", "delay": 1, "tag": "c"}, timeout=5))
        await asyncio.sleep(0.1)
        t0 = time.monotonic()
        await sc.request({"op": "send", "delay": 0, "tag": "sau-connect"}, timeout=5)
        cho = time.monotonic() - t0
        await ket_noi
        assert cho > 0.7, f"gửi trong lúc connect phải chờ connect xong, chỉ chờ {cho:.2f}s"
        print(f"PASS gửi trong lúc connect chờ connect xong ({cho:.1f}s)")

        # 5. kết quả đến muộn (sau khi hết hạn chờ) bị bỏ, không vào hàng sự kiện
        try:
            await sc.request({"op": "send_attachment", "delay": 1, "tag": "muon"}, timeout=0.2)
            raise AssertionError("phải hết hạn chờ")
        except asyncio.TimeoutError:
            pass
        await asyncio.sleep(1.3)
        con = []
        while not sc.event_queue.empty():
            con.append(sc.event_queue.get_nowait())
        assert not [e for e in con if e.get("tag") == "muon"], f"kết quả muộn lọt vào hàng sự kiện: {con}"
        assert not sc._pending, f"còn yêu cầu treo: {sc._pending}"
        print("PASS kết quả đến muộn bị bỏ, không lẫn vào hàng sự kiện")
    finally:
        sc.proc.kill()
        await sc.proc.wait()


def main() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as t:
        asyncio.run(chay(Path(t)))
    print("sidecar concurrency tests passed")


if __name__ == "__main__":
    main()
