"""Vòng đời sidecar phía adapter — nhóm lỗi "câm âm thầm":

  L-1  sidecar chết, lần nối lại bị từ chối ({ok:false}) → trước đây không log gì và không bao giờ thử lại (tiến trình còn sống, api=null).
  L-2  sidecar in một dòng > 64 KiB → vòng đọc chết lặng lẽ, mọi lệnh hết giờ, tiến trình vẫn "sống".
  L-3  sidecar khởi động lại từ _event_loop không có ai đọc stderr → ống đầy, sidecar treo cứng.
  L-8  cảnh báo / nối lại của sidecar ghi ở DEBUG → lúc kẹt nhìn như "im lặng".

Sidecar giả = tiến trình Python (adapter khởi động bằng _SidecarProc.start() thật, chỉ đổi lệnh chạy). Chạy:
  python tests/test_sidecar_lifecycle.py   (container: docker exec -u 10000 -w /opt/data/plugins/zalo-user hermes
  /opt/hermes/.venv/bin/python3 tests/test_sidecar_lifecycle.py)
"""
import asyncio
import json
import logging
import os
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_outbox import module  # noqa: E402 — nạp adapter.py với gateway giả

# Lớp _SidecarProc dời sang transports/zalo/transport.py cùng các hằng SIDECAR_*: lớp đọc chúng ở mô-đun đó, nên test vá ở đó
# (adapter.py chỉ giữ bản sao đọc). Log của lớp cũng ghi ở logger của mô-đun đó.
tr = module._zalo_transport

FAKE = r'''
import json, os, sys, threading
kb = int(os.environ.get("FAKE_STDERR_KB", "0"))
for _ in range(kb):
    sys.stderr.write("e" * 1023 + "\n")
sys.stderr.flush()
state = os.environ.get("FAKE_STATE")
lock = threading.Lock()
def out(obj):
    with lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()
def tra(req):
    op = req.get("op")
    rid = req.get("request_id")
    if op == "big":
        out({"event": "message", "message": {"chat_id": "1", "chat_type": "group", "text": "x" * int(req.get("size", 70000))}})
        out({"ok": True, "request_id": rid})
    elif op == "connect":
        n = 1
        if state:
            try:
                n = int(open(state).read() or "0") + 1
            except FileNotFoundError:
                n = 1
            open(state, "w").write(str(n))
        if n <= int(os.environ.get("FAKE_REFUSE", "0")):
            out({"ok": False, "error": os.environ.get("FAKE_CONNECT_ERROR", "getaddrinfo EAI_AGAIN chat.zalo.me"),
                 "auth_failure": bool(os.environ.get("FAKE_AUTH_FAILURE")), "request_id": rid})
        else:
            out({"ok": True, "self": {"uin": "999", "via": "cookies"}, "request_id": rid})
    else:
        out({"ok": True, "op": op, "request_id": rid})
for line in sys.stdin:
    if line.strip():
        threading.Thread(target=tra, args=(json.loads(line),), daemon=True).start()
'''

dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    if cond:
        dem["pass"] += 1
        print("PASS", msg)
    else:
        dem["fail"] += 1
        print("FAIL", msg)


class LogBat(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.rows = []

    def emit(self, record):
        self.rows.append((record.levelno, record.getMessage()))


def dung_sidecar_gia(tmp: Path, **env):
    script = tmp / "fake_sidecar.py"
    script.write_text(FAKE, encoding="utf-8")
    tr.SIDECAR_JS = script
    module.shutil.which = lambda name: sys.executable
    for k in ("FAKE_STDERR_KB", "FAKE_STATE", "FAKE_REFUSE", "FAKE_AUTH_FAILURE"):
        os.environ.pop(k, None)
    os.environ.update({k: str(v) for k, v in env.items()})


async def tat(sc):
    try:
        await sc.stop()
    except Exception:
        pass


async def l3_stderr(tmp: Path) -> None:
    dung_sidecar_gia(tmp, FAKE_STDERR_KB=300)
    sc = module._SidecarProc()
    await sc.start()
    try:
        r = await sc.request({"op": "ping"}, timeout=5)
        ok(r.get("ok") is True, "L-3 sidecar ghi 300 KB stderr lúc khởi động vẫn trả lời (start() tự đọc stderr)")
    except asyncio.TimeoutError:
        ok(False, "L-3 sidecar ghi 300 KB stderr → treo (không ai đọc stderr của tiến trình khởi động bằng start())")
    finally:
        await tat(sc)


async def l2_dong_dai(tmp: Path) -> None:
    dung_sidecar_gia(tmp)
    sc = module._SidecarProc()
    await sc.start()
    try:
        try:
            r = await sc.request({"op": "big", "size": 70000}, timeout=5)
            r2 = await sc.request({"op": "ping"}, timeout=5)
            ev = sc.event_queue.get_nowait() if not sc.event_queue.empty() else {}
            ok(r.get("ok") and r2.get("ok") and len((ev.get("message") or {}).get("text", "")) == 70000,
               "L-2 dòng sự kiện 70 KB đọc được, lệnh sau vẫn chạy")
        except asyncio.TimeoutError:
            ok(False, "L-2 dòng 70 KB làm chết vòng đọc (lệnh sau hết giờ)")
    finally:
        await tat(sc)

    # dòng vượt trần: không được để vòng đọc chết mà tiến trình vẫn sống — giết sidecar để đường "sidecar died" nối lại,
    # lệnh đang chờ báo lỗi NGAY (không đợi hết giờ)
    dung_sidecar_gia(tmp)
    tr.SIDECAR_LINE_LIMIT = 4096
    sc = module._SidecarProc()
    await sc.start()
    t0 = time.monotonic()
    try:
        try:
            await sc.request({"op": "big", "size": 10000}, timeout=10)
            ok(False, "L-2 dòng vượt trần mà lệnh vẫn 'thành công' (trần đọc dòng không áp dụng)")
        except asyncio.TimeoutError:
            ok(False, f"L-2 dòng vượt trần: lệnh đang chờ phải báo lỗi ngay, lại đợi hết giờ ({time.monotonic() - t0:.1f}s)")
        except Exception as exc:
            ok(time.monotonic() - t0 < 3, f"L-2 dòng vượt trần: lệnh đang chờ báo lỗi ngay ({type(exc).__name__}, "
                                         f"{time.monotonic() - t0:.2f}s)")
        for _ in range(30):
            if not sc.alive():
                break
            await asyncio.sleep(0.1)
        ok(not sc.alive(), "L-2 dòng vượt trần: sidecar bị dừng để vòng 'sidecar died' khởi động lại")
    finally:
        tr.SIDECAR_LINE_LIMIT = 8 * 1024 * 1024
        await tat(sc)


def mo_adapter(sc):
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._running = True
    a._sidecar = sc
    a._group_chat_ids, a._direct_chat_ids = set(), set()
    a._set_fatal_error = lambda *x, **k: None
    return a


async def l1_noi_lai(tmp: Path) -> None:
    dung_sidecar_gia(tmp, FAKE_STATE=tmp / "connect-count", FAKE_REFUSE=2)
    module._core.EVENT_IDLE_TICK_S = 0.2
    module._core.RESTART_BACKOFF_S = 0.1
    sc = module._SidecarProc()
    await sc.start()
    sc.proc.kill()   # sidecar chết
    await sc.proc.wait()
    a = mo_adapter(sc)
    bat = LogBat()
    module.logger.addHandler(bat)
    muc = module.logger.level
    module.logger.setLevel(logging.DEBUG)
    task = asyncio.create_task(a._event_loop())
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < 9 and not any("reconnected" in m for _, m in bat.rows):
            await asyncio.sleep(0.05)
        canh_bao = [m for lv, m in bat.rows if lv >= logging.WARNING and "EAI_AGAIN" in m]
        ok(len(canh_bao) >= 2, f"L-1 lần nối lại bị từ chối phải có WARNING kèm lý do (có {len(canh_bao)})")
        ok(any(lv == logging.INFO and "reconnected" in m for lv, m in bat.rows),
           f"L-1 bị từ chối 2 lần rồi mạng về → phải nối lại được ({time.monotonic() - t0:.1f}s)")
        so_lan = int((tmp / "connect-count").read_text() or 0) if (tmp / "connect-count").exists() else 0
        ok(so_lan == 3, f"L-1 thử connect đúng 3 lần (từ chối, từ chối, được) — có {so_lan}")
    finally:
        a._running = False
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        module.logger.removeHandler(bat)
        module.logger.setLevel(muc)
        await tat(sc)


async def l1_chet_ngay(tmp: Path) -> None:
    """Sidecar đang chạy thì chết: phải hồi NGAY khi stdout đóng, không đợi nhịp kiểm 5 giây (thử tải sidecar-chet: đợi nhịp = mất
    ~5 giây tin của mọi nhóm)."""
    dung_sidecar_gia(tmp)
    module._core.EVENT_IDLE_TICK_S, module._core.RESTART_BACKOFF_S = 5.0, 2.0
    sc = module._SidecarProc()
    await sc.start()
    a = mo_adapter(sc)
    bat = LogBat()
    module.logger.addHandler(bat)
    muc = module.logger.level
    module.logger.setLevel(logging.DEBUG)
    task = asyncio.create_task(a._event_loop())
    try:
        await asyncio.sleep(0.3)
        pid_cu = sc.proc.pid
        sc.proc.kill()
        t0 = time.monotonic()
        while time.monotonic() - t0 < 8 and not any("reconnected" in m for _, m in bat.rows):
            await asyncio.sleep(0.02)
        hoi = time.monotonic() - t0
        ok(hoi < 2.0 and sc.alive() and sc.proc.pid != pid_cu, f"L-1 sidecar chết → hồi ngay khi stdout đóng ({hoi:.2f} giây, ngưỡng 2)")
        n_lan = sum(1 for _, m in bat.rows if "sidecar died" in m)
        await asyncio.sleep(0.5)
        ok(sum(1 for _, m in bat.rows if "sidecar died" in m) == n_lan == 1,
           "L-1 tín hiệu 'đã thoát' của tiến trình CŨ không làm khởi động lại tiến trình mới đang chạy")
        # dòng "sidecar died" không nói vì sao chết (stderr trống = bị giết từ ngoài / tự thoát) — phải ghi mã thoát
        dong = next((m for _, m in bat.rows if "sidecar died" in m), "")
        ok("SIGKILL" in dong and str(pid_cu) in dong, f"L-1 dòng 'sidecar died' ghi pid + tín hiệu / mã thoát: {dong!r}")
    finally:
        a._running = False
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        module.logger.removeHandler(bat)
        module.logger.setLevel(muc)
        await tat(sc)


async def l1_connect_khoi_dong(tmp: Path) -> None:
    """Gateway khởi động mà lần connect đầu bị từ chối vì MẠNG (fetch failed / EAI_AGAIN / chưa biết id của mình): phải báo lỗi
    THỬ LẠI ĐƯỢC — Hermes chỉ xếp nền tảng retryable vào hàng tự nối lại (run.py startup: không retryable = Zalo chết tới lần restart
    sau). Trước đây có credentials là luôn báo KHÔNG thử lại. Lỗi xác thực thật (credential / 401 / 403) thì vẫn không thử lại."""
    cred = tmp / "credentials.json"
    cred.write_text("{}")
    goc = module.CRED_PATH
    module.CRED_PATH = cred
    try:
        for loi, mong in (("fetch failed", True), ("getaddrinfo EAI_AGAIN chat.zalo.me", True),
                          ("login ok but own account id unknown (fetchAccountInfo + getOwnId empty) — will retry", True),
                          ("credentials were explicitly revoked; run QR login again", False),
                          ("Request failed with status code 401 unauthorized", False),
                          ("HTTP 403", False), ("zalo error 14031: fetch failed", True),
                          # cookie đã lưu không còn đăng nhập được: báo hỏng đăng nhập nhưng VẪN thử lại — tệp đăng nhập mới ghi
                          # vào đúng chỗ (quét QR ở tiến trình khác) được nhận ở lần nối lại sau, không phải khởi động lại
                          ("Đăng nhập thất bại", True)):
            dung_sidecar_gia(tmp, FAKE_REFUSE=1, FAKE_STATE=tmp / f"cnt-{abs(hash(loi))}")
            os.environ["FAKE_CONNECT_ERROR"] = loi
            sc = module._SidecarProc()
            a = mo_adapter(sc)
            a._extra = {}
            ghi = {}
            a._set_fatal_error = lambda code, msg, retryable: ghi.update(code=code, retryable=retryable)
            try:
                r = await a.connect()
            finally:
                await tat(sc)
                os.environ.pop("FAKE_CONNECT_ERROR", None)
            ok(r is False and ghi.get("retryable") is mong,
               f"L-1 connect lúc khởi động bị từ chối '{loi[:40]}' → retryable={ghi.get('retryable')} (mong {mong})")
            if loi == "Đăng nhập thất bại":
                ok(ghi.get("code") == "auth_failed", f"L-1 cookie hỏng lúc khởi động → auth_failed (có {ghi.get('code')})")
    finally:
        module.CRED_PATH = goc


async def l8_muc_log(tmp: Path) -> None:
    dung_sidecar_gia(tmp)
    sc = module._SidecarProc()
    await sc.start()
    a = mo_adapter(sc)
    bat = LogBat()
    module.logger.addHandler(bat)
    muc = module.logger.level
    module.logger.setLevel(logging.DEBUG)
    task = asyncio.create_task(a._event_loop())
    try:
        for ev in ({"event": "warning", "error": "keepalive failed: fetch failed"},
                   {"event": "warning", "error": "keepalive failed: fetch failed"},
                   {"event": "warning", "error": "keepalive failed: fetch failed"},
                   {"event": "reconnecting", "attempt": 2, "delay_ms": 10000, "code": 1006, "reason": ""},
                   {"event": "reconnected", "attempt": 2},
                   {"event": "listener_connected"},
                   {"event": "listener_deaf", "thread_type": "group", "reason": "missed=5"}):
            await sc.event_queue.put(ev)
        await asyncio.sleep(0.5)

        def muc_cua(chu):
            return [lv for lv, m in bat.rows if chu in m]
        kp = muc_cua("keepalive failed")
        ok(kp and min(kp) >= logging.WARNING, f"L-8 sidecar warning → WARNING (có {kp})")
        ok(len(kp) == 1, f"L-8 cùng một cảnh báo lặp lại trong 60 giây chỉ ghi một dòng (có {len(kp)})")
        rc = [lv for lv, m in bat.rows if "reconnecting" in m]
        ok(rc and min(rc) >= logging.WARNING, f"L-8 sidecar reconnecting → WARNING (có {rc})")
        ok(any(lv == logging.INFO and "reconnected" in m and "attempt" in m for lv, m in bat.rows), "L-8 sidecar reconnected → INFO")
        ok(any(lv == logging.INFO and "listener connected" in m for lv, m in bat.rows), "L-8 listener_connected → INFO")
        # listener điếc âm thầm 42 phút không để lại dòng log nào — lần sau phải thấy ngay ở WARNING
        ok(any(lv >= logging.WARNING and "ĐIẾC" in m and "missed=5" in m for lv, m in bat.rows), "L-10 listener_deaf → WARNING")
    finally:
        a._running = False
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        module.logger.removeHandler(bat)
        module.logger.setLevel(muc)
        await tat(sc)


async def u9_khoi_dong_chong(tmp: Path) -> None:
    """start() gọi lại khi tiến trình cũ còn sống → hai sidecar cùng nghe một tài khoản (đá listener nhau, code 1000).
    start() phải dừng tiến trình cũ trước (có WARNING)."""
    dung_sidecar_gia(tmp)
    sc = module._SidecarProc()
    bat = LogBat()
    tr.logger.addHandler(bat)   # WARNING "còn sống" do start() của bộ vận chuyển ghi
    try:
        await sc.start()
        cu = sc.proc
        await sc.start()
        await asyncio.sleep(0.3)
        ok(cu is not sc.proc and cu.returncode is not None, "U-9 start() lần hai dừng sidecar cũ (không để hai tiến trình cùng nghe)")
        ok(any(lv >= logging.WARNING and "còn sống" in m for lv, m in bat.rows), "U-9 có WARNING khi phải dừng sidecar cũ")
        r = await sc.request({"op": "ping"}, timeout=5)
        ok(r.get("ok") is True, "U-9 sidecar mới trả lời bình thường")
    finally:
        tr.logger.removeHandler(bat)
        await tat(sc)


async def a1_trang_thai_nen_tang(tmp: Path) -> None:
    """Zalo hỏng đăng nhập mà Hermes không hề biết. Nhánh auth_failure import gateway.status.set_platform_error — hàm
    KHÔNG có ở bản Hermes nào — trong try → ImportError bị nuốt, _set_fatal_error không bao giờ chạy, gateway_state.json vẫn
    'connected', watchdog H2 im trong khi mọi nhóm Zalo câm. Tương tự khi sidecar chết và nối lại bị từ chối: không ai ghi trạng thái.
    Sửa: ghi trạng thái nền tảng THẬT (fatal / retrying / connected) bằng cơ chế status của Hermes, nhưng KHÔNG tắt adapter — tín hiệu
    này từng báo nhầm khi mất mạng ("cookie reconnect exhausted") — nối lại được thì về connected, vòng sự kiện vẫn chạy."""
    dung_sidecar_gia(tmp)
    module._core.EVENT_IDLE_TICK_S = 0.2
    module._core.RESTART_BACKOFF_S = 0.05
    sc = module._SidecarProc()
    await sc.start()
    a = mo_adapter(sc)
    ghi = []
    a._write_runtime_status_safe = lambda context, **kw: ghi.append(kw)
    a._mark_connected = lambda: ghi.append({"platform_state": "connected"})
    task = asyncio.create_task(a._event_loop())
    try:
        await sc.event_queue.put({"event": "auth_failure", "error": "connection kicked by server"})
        await asyncio.sleep(0.3)
        cuoi = ghi[-1] if ghi else {}
        ok(cuoi.get("platform_state") == "fatal" and cuoi.get("error_code") == "auth_failed"
           and "kicked by server" in str(cuoi.get("error_message")), f"A-1 auth_failure → trạng thái fatal / auth_failed (có {ghi})")
        ok(a._running and not task.done(), "A-1 auth_failure KHÔNG tắt adapter (vòng sự kiện vẫn chạy)")
        await sc.event_queue.put({"event": "auth_failure", "error": "duplicate connection (kicked by another session on this account)"})
        await asyncio.sleep(0.3)
        cuoi = ghi[-1] if ghi else {}
        ok(cuoi.get("platform_state") == "fatal" and cuoi.get("error_code") == "session_conflict",
           f"A-1 bị phiên khác đá (3000) → session_conflict, không phải auth_failed / quét QR (có {cuoi})")
        await sc.event_queue.put({"event": "listener_connected"})
        await asyncio.sleep(0.3)
        ok(ghi and ghi[-1].get("platform_state") == "connected", f"A-1 listener nối lại → trạng thái về connected (có {ghi[-1:]})")
        n = len(ghi)
        await sc.event_queue.put({"event": "listener_connected"})
        await asyncio.sleep(0.3)
        ok(len(ghi) == n, f"A-1 đang connected thì listener_connected không ghi lại trạng thái ({len(ghi) - n} lần thừa)")
        # A-1b: nối lại hỏng ĐĂNG NHẬP (sidecar login_failed — trước đây chỉ là cảnh báo, trạng thái vẫn connected) → fatal / auth_failed,
        # adapter vẫn chạy (sidecar còn thử lại thưa); listener nối lại → connected
        await sc.event_queue.put({"event": "login_failed", "error": "reconnect attempt 1: Đăng nhập thất bại"})
        await asyncio.sleep(0.3)
        cuoi = ghi[-1] if ghi else {}
        ok(cuoi.get("platform_state") == "fatal" and cuoi.get("error_code") == "auth_failed"
           and "Đăng nhập thất bại" in str(cuoi.get("error_message")), f"A-1b login_failed → fatal / auth_failed (có {cuoi})")
        ok(a._running and not task.done(), "A-1b login_failed KHÔNG tắt adapter")
        await sc.event_queue.put({"event": "listener_connected"})
        await asyncio.sleep(0.3)
        ok(ghi and ghi[-1].get("platform_state") == "connected", f"A-1b nối lại sau login_failed → connected (có {ghi[-1:]})")
        n = len(ghi)
        # nối lại được rồi thì sidecar chết phải được khởi động lại — trước đây auth_dead giữ mãi, sidecar chết là Zalo câm tới restart
        cu = sc.proc.pid
        sc.proc.kill()
        await sc.proc.wait()
        for _ in range(40):
            await asyncio.sleep(0.1)
            if sc.alive() and sc.proc.pid != cu:
                break
        ok(sc.alive() and sc.proc.pid != cu, "A-1 sau khi nối lại, sidecar chết vẫn được khởi động lại (auth_dead không giữ mãi)")
    finally:
        a._running = False
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await tat(sc)
    # sidecar chết, nối lại bị từ chối: vì xác thực → fatal / auth_failed; vì mạng → retrying / connect_failed; lần sau được → connected.
    # Lệnh connect THẬT của sidecar KHÔNG gắn cờ auth_failure (lỗi đi qua .catch chung chỉ có error) → phải nhận ra theo chữ lỗi như
    # connect() lúc khởi động (_AUTH_ERROR_RE); cờ chỉ là đường phụ.
    for auth, co, mong in (("401-co", True, ("fatal", "auth_failed")), ("401-khong-co", False, ("fatal", "auth_failed")),
                           ("mang", False, ("retrying", "connect_failed"))):
        env = {"FAKE_REFUSE": 1, "FAKE_STATE": tmp / f"a1-{auth}"}
        if co:
            env["FAKE_AUTH_FAILURE"] = 1
        if auth != "mang":
            env["FAKE_CONNECT_ERROR"] = "Request failed with status code 401 unauthorized"
        dung_sidecar_gia(tmp, **env)
        sc = module._SidecarProc()
        a = mo_adapter(sc)
        ghi = []
        a._write_runtime_status_safe = lambda context, **kw: ghi.append(kw)
        a._mark_connected = lambda: ghi.append({"platform_state": "connected"})
        try:
            await a._restart_transport(0.05)
            cuoi = ghi[-1] if ghi else {}
            ok((cuoi.get("platform_state"), cuoi.get("error_code")) == mong,
               f"A-1 nối lại bị từ chối (auth={auth}) → {mong} (có {cuoi})")
            await a._restart_transport(0.05)
            ok(ghi and ghi[-1].get("platform_state") == "connected", f"A-1 nối lại được sau đó → connected (có {ghi[-1:]})")
        finally:
            await tat(sc)
            os.environ.pop("FAKE_CONNECT_ERROR", None)


FAKE_CHAU = r'''
import subprocess, sys, time
# cháu thừa hưởng stdout + stderr của sidecar giả, sống lâu hơn nó: terminate sidecar KHÔNG đóng ống → vòng đọc không bao giờ thấy EOF
# (như tiến trình con của Node còn giữ ống) — lỗi S-1 hiện ra chắc chắn, không phụ thuộc thứ tự proc.wait() / EOF
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(8)"], stdout=sys.stdout, stdin=subprocess.DEVNULL)
''' + FAKE

CON_S1 = r'''
import asyncio, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_send_outbox import module
module._zalo_transport.SIDECAR_JS = Path(sys.argv[2])
module.shutil.which = lambda name: sys.executable
async def mot_lan():
    sc = module._SidecarProc()
    await sc.start()
    r = await sc.request({"op": "ping"}, timeout=5)
    await sc.stop()
    print("ping", r.get("ok"))
# y hệt `hermes send` một lần (model_tools._run_async): vòng sống lâu, run_until_complete, KHÔNG đóng vòng, tiến trình thoát luôn
asyncio.new_event_loop().run_until_complete(mot_lan())
'''


async def s1_dung_khong_treo_tac_vu(tmp: Path) -> None:
    """`hermes send` một lần thoát ra in "Task was destroyed but it is pending" cho _SidecarProc._read_loop() rồi
    "Logging error … sys.meta_path is None" (12 lần ở tro-ly-english-morning.log). start() tạo tác vụ _read_loop không giữ tham chiếu, stop()
    chỉ huỷ _stderr_task (cũng không chờ) — vòng đọc còn treo trên readline lúc tiến trình thoát. stop() phải huỷ + chờ xong cả hai."""
    script = tmp / "fake_sidecar_chau.py"
    script.write_text(FAKE_CHAU, encoding="utf-8")
    dung_sidecar_gia(tmp)
    tr.SIDECAR_JS = script
    sc = module._SidecarProc()
    await sc.start()
    try:
        r = await sc.request({"op": "ping"}, timeout=5)
        ok(r.get("ok") is True, "S-1 sidecar giả (có cháu giữ stdout) trả lời")
        doc = getattr(sc, "_read_task", None)
        cho = asyncio.get_running_loop().create_future()
        sc._pending["cho-mai"] = cho
        await sc.stop()
        # KHÔNG await gì thêm: tác vụ phải xong ngay khi stop() trả về (vòng của `hermes send` không chạy thêm nhịp nào)
        treo = [t for t in asyncio.all_tasks() if not t.done() and getattr(t.get_coro(), "__qualname__", "").startswith(("_SidecarProc.", "ZaloSidecarTransport."))]
        ok(not treo, f"S-1 stop() xong không còn tác vụ _SidecarProc treo (còn {[t.get_coro().__qualname__ for t in treo]})")
        ok(doc is not None and doc.done(), "S-1 stop() huỷ và chờ xong tác vụ _read_loop (start() giữ tham chiếu)")
        ok(getattr(sc, "_read_task", "thiếu") is None and sc._stderr_task is None, "S-1 stop() thả tham chiếu tác vụ đọc")
        ok(cho.done() and isinstance(cho.exception(), ConnectionError),
           "S-1 stop() khi ống chưa đóng: lệnh đang chờ báo lỗi ngay (không đợi hết giờ)")
    finally:
        await tat(sc)
    # stop() khi sidecar thoát bình thường (EOF): đuôi vòng đọc chạy XONG trước khi stop() trả về — lệnh đang chờ báo lỗi ngay, có sự kiện
    # sidecar_exited (pid cũ, vòng sự kiện bỏ qua vì is_current sai). Bản cũ trên Linux: stop() trả về trước EOF, đuôi không chạy (đo
    # trong container: hai assert dưới ĐỎ với adapter cũ) → lệnh đang chờ treo tới hết giờ; đây là thay đổi có chủ ý
    dung_sidecar_gia(tmp)
    sc = module._SidecarProc()
    await sc.start()
    try:
        await sc.request({"op": "ping"}, timeout=5)
        cho = asyncio.get_running_loop().create_future()
        sc._pending["cho-mai"] = cho
        await sc.stop()
        ev = []
        while not sc.event_queue.empty():
            ev.append(sc.event_queue.get_nowait().get("event"))
        ok(cho.done() and isinstance(cho.exception(), ConnectionError), "S-1 stop(): lệnh đang chờ được báo lỗi ngay (đuôi vòng đọc chạy)")
        ok("sidecar_exited" in ev, f"S-1 stop(): đuôi vòng đọc đẩy sự kiện sidecar_exited (có {ev})")
    finally:
        await tat(sc)
    # đúng đường của `hermes send`: tiến trình con, vòng không đóng → stderr không được có "Task was destroyed"
    con = tmp / "con_s1.py"
    con.write_text(CON_S1, encoding="utf-8")
    p = await asyncio.create_subprocess_exec(sys.executable, str(con), str(Path(__file__).resolve().parent), str(script),
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout=60)
    except asyncio.TimeoutError:
        p.kill()
        out, err = await p.communicate()
    loi = err.decode("utf-8", "replace")
    ok(p.returncode == 0 and b"ping True" in out, f"S-1 tiến trình gửi một lần chạy xong (rc={p.returncode}, {loi[-300:]!r})")
    ok("Task was destroyed" not in loi and "Logging error" not in loi,
       f"S-1 tiến trình gửi một lần thoát sạch, không 'Task was destroyed' ({loi[-400:]!r})")


async def main() -> int:
    which = module.shutil.which
    js = tr.SIDECAR_JS
    try:
        with tempfile.TemporaryDirectory() as t:
            for f in (l3_stderr, l2_dong_dai, l1_noi_lai, l1_chet_ngay, l1_connect_khoi_dong, l8_muc_log, u9_khoi_dong_chong,
                      a1_trang_thai_nen_tang, s1_dung_khong_treo_tac_vu):
                await f(Path(t))
    finally:
        module.shutil.which = which
        tr.SIDECAR_JS = js
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
