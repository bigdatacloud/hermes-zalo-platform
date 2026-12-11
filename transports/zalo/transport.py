"""Bộ vận chuyển của kênh Zalo: tiến trình Node (sidecar/sidecar.js, thư viện zca-js) nói một-JSON-một-dòng trên stdin / stdout.

Thoả giao diện `core.transport.Transport`. Lõi cầu nối gọi `request({"op": ...})` và nhận sự kiện từ `event_queue`; mọi chi tiết của sidecar
(khởi động, vòng đọc, trần dòng, làn gửi tệp, dừng sạch) nằm gọn trong lớp này. Trước đây lớp này là `_SidecarProc` trong adapter.py
(tên cũ vẫn dùng được); các hằng `SIDECAR_*` dời theo — test muốn đổi chúng phải đổi Ở ĐÂY (nơi lớp đọc), adapter.py chỉ giữ bản sao đọc.

Mô-đun chỉ phụ thuộc thư viện chuẩn nên nạp được cả hai đường: `from .transports.zalo.transport import ...` (trong gói Hermes) và
`from transports.zalo.transport import ...` (test nạp phẳng, gốc repo đã nằm trên sys.path).
"""
import asyncio
import json
import logging
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Gốc plugin (cha của thư mục transports/). Thư mục sidecar/ KHÔNG dời: mã ngoài repo (skill, cấu hình trợ lý) chạy thẳng
# plugins/zalo-user/sidecar/sidecar.js.
PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SIDECAR_JS = PLUGIN_ROOT / "sidecar" / "sidecar.js"
# Đầu HTTP khi chụp tin tải ảnh CDN Zalo (features/media_capture.py): MỘT nguồn cho ZaloAdapter.media_fetch_headers và đường tên cũ capture_compat.py
# (CaptureCompat.from_profile_env).
MEDIA_FETCH_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://zalo.me/"}
# Số lệnh gửi FILE chạy song song tới sidecar (làn riêng; tin chữ / typing không giới hạn, không xếp sau file).
SIDECAR_MAX_ATTACH = max(1, int(os.getenv("ZALO_USER_SIDECAR_MAX_ATTACH", "2") or 2))
# VÒNG ĐỜI SIDECAR: dòng stdout có trần riêng (mặc định asyncio 64 KiB
# từng làm chết vòng đọc lặng lẽ).
SIDECAR_LINE_LIMIT = 8 * 1024 * 1024
SIDECAR_STOP_READ_WAIT_S = 0.5   # stop() chờ vòng đọc đi hết đuôi EOF bấy nhiêu giây rồi huỷ (Hermes cho disconnect 5 giây)


class ZaloSidecarTransport:
    """Owns the Node sidecar process; many requests in flight, matched by request_id.

    Bộ vận chuyển (core.transport.Transport) của kênh Zalo. Trước đây là `_SidecarProc` trong adapter.py — tên cũ vẫn dùng
    được (adapter.py: `_SidecarProc = ZaloSidecarTransport`).

    The Node sidecar already handles each request line concurrently. Previously this side held one lock across
    the whole await, so ONE slow attachment upload (180 s) starved every reply/typing of every profile.
    Now: the lock only guards writing the line; attachments go through a bounded lane; connect stays exclusive.
    """

    def __init__(self) -> None:
        self.proc: Optional[asyncio.subprocess.Process] = None
        self._send_lock = asyncio.Lock()       # chỉ khoá lúc GHI một dòng lệnh vào stdin
        self._connect_lock = asyncio.Lock()    # connect độc quyền: lệnh đến sau chờ connect xong
        self._attach_lane = asyncio.Semaphore(SIDECAR_MAX_ATTACH)
        self.event_queue: asyncio.Queue = asyncio.Queue()
        self._pending: Dict[str, asyncio.Future] = {}
        self._request_seq = 0
        self._stderr_task: Optional[asyncio.Task] = None
        self._read_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        if self.proc is not None and self.proc.returncode is None:
            # start() lần hai khi tiến trình cũ còn sống → hai sidecar cùng nghe một tài khoản (đá listener nhau)
            logger.warning("Zalo-user: sidecar cũ (pid %s) còn sống lúc start() — dừng trước khi khởi động lại", self.proc.pid)
            await self.stop()
        node = shutil.which("node") or "/usr/local/bin/node"
        env = dict(os.environ)
        # biến đã đặt thì giữ; chưa đặt thì đưa mặc định (cạnh plugin) cho sidecar — cùng giá trị adapter.py dùng cho CRED_PATH / QR_PATH
        env.setdefault("ZALO_USER_CRED_PATH", str(PLUGIN_ROOT / "credentials.json"))
        env.setdefault("ZALO_USER_QR_PATH", str(PLUGIN_ROOT / "qr.png"))
        self.proc = await asyncio.create_subprocess_exec(
            node, str(SIDECAR_JS),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=SIDECAR_LINE_LIMIT,
        )
        # giữ tham chiếu để stop() huỷ + chờ được — không giữ thì `hermes send` một lần thoát ra in "Task was destroyed
        # but it is pending" cho _read_loop (vòng đọc còn treo trên readline khi tiến trình thoát)
        self._read_task = asyncio.create_task(self._read_loop())
        # mọi lần khởi động đều có người đọc stderr: Node ghi ống đồng bộ trên Linux — ống đầy là sidecar treo cứng
        self._stderr_task = asyncio.create_task(self.stderr_loop())

    def _fail_pending(self, reason: str) -> None:
        pending, self._pending = self._pending, {}
        for future in pending.values():
            if not future.done():
                future.set_exception(ConnectionError(reason))

    def _kill(self) -> None:
        try:
            if self.proc and self.proc.returncode is None:
                self.proc.kill()
        except ProcessLookupError:
            pass

    async def _read_loop(self) -> None:
        assert self.proc and self.proc.stdout
        proc = self.proc
        while True:
            try:
                line = await proc.stdout.readline()
            except asyncio.CancelledError:
                raise
            except (ValueError, asyncio.LimitOverrunError) as exc:
                # dòng vượt SIDECAR_LINE_LIMIT: vòng đọc không thể đi tiếp — dừng tiến trình để vòng sự kiện khởi động lại
                logger.error("Zalo-user: sidecar output line over %d bytes (%s) — stopping sidecar for restart",
                             SIDECAR_LINE_LIMIT, exc)
                if proc is self.proc:
                    self._kill()
                break
            except Exception as exc:  # noqa: BLE001
                logger.error("Zalo-user: sidecar stdout read failed (%s) — stopping sidecar for restart", exc)
                if proc is self.proc:
                    self._kill()
                break
            if not line:
                break
            try:
                obj = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                logger.warning("zalo-user: sidecar emitted non-JSON: %.200s", line)
                continue
            request_id = obj.get("request_id")
            if request_id is not None:
                future = self._pending.pop(str(request_id), None)
                if future is not None and not future.done():
                    future.set_result(obj)
                else:   # kết quả đến sau khi bên hỏi đã hết hạn chờ — không phải sự kiện, bỏ (log gộp 30 giây: sidecar chậm dưới tải)
                    late = self.__dict__.setdefault("_late_log", [0, -1e9])
                    late[0] += 1
                    if time.monotonic() - late[1] >= 30:
                        logger.info("Zalo-user: late sidecar response dropped id=%s ok=%s err=%.200s (%d late since last line)",
                                    request_id, obj.get("ok"), obj.get("error") or "", late[0])
                        late[0], late[1] = 0, time.monotonic()
                continue
            await self.event_queue.put(obj)
        if proc is self.proc:   # tiến trình này hết đường ra: lệnh đang chờ của nó không bao giờ có trả lời — báo lỗi ngay
            self._fail_pending("sidecar output closed (process exited or stopped)")
            # báo vòng sự kiện NGAY (không đợi nhịp kiểm EVENT_IDLE_TICK_S): thử tải sidecar-chet — đợi nhịp 5 giây là mất ~5 giây tin
            self.event_queue.put_nowait({"event": "sidecar_exited", "pid": proc.pid})

    async def stderr_loop(self) -> None:
        if not (self.proc and self.proc.stderr):
            return
        stream = self.proc.stderr
        while True:
            try:
                line = await stream.readline()
            except (ValueError, asyncio.LimitOverrunError):
                continue   # dòng stderr quá dài: bỏ, đọc tiếp (không được để ống đầy)
            if not line:
                break
            logger.warning("zalo-user sidecar stderr: %.300s", line)

    async def request(self, payload: Dict[str, Any], timeout: float = 120.0) -> Dict[str, Any]:
        """Send one request and await only its matching response.

        Push events continue flowing to ``event_queue`` and cannot steal a
        command response (or vice versa).
        """
        op = payload.get("op")
        if op == "connect":
            async with self._connect_lock:
                return await self._request_once(payload, timeout)
        async with self._connect_lock:   # đang connect / kết nối lại -> chờ xong rồi mới gửi (không rơi 'not connected')
            pass
        if op == "send_attachment":      # làn riêng: file chậm không chiếm hết, tin chữ / typing không bao giờ xếp sau file
            async with self._attach_lane:
                return await self._request_once(payload, timeout)
        return await self._request_once(payload, timeout)

    async def _request_once(self, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        if not (self.proc and self.proc.stdin) or self.proc.returncode is not None:
            raise ConnectionError("sidecar not running (restarting)")
        future = asyncio.get_running_loop().create_future()
        async with self._send_lock:
            self._request_seq += 1
            request_id = str(self._request_seq)
            self._pending[request_id] = future
            outbound = dict(payload)
            outbound["request_id"] = request_id
            try:
                self.proc.stdin.write((json.dumps(outbound) + "\n").encode())
                await self.proc.stdin.drain()
            except BaseException:
                self._pending.pop(request_id, None)
                raise
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending.pop(request_id, None)

    async def wait_event(self, pred, timeout: float) -> Optional[Dict[str, Any]]:
        """Consume queued events until pred matches or timeout. Returns match."""
        import time as _t

        deadline = _t.monotonic() + timeout
        while True:
            remaining = deadline - _t.monotonic()
            if remaining <= 0:
                return None
            obj = await asyncio.wait_for(self.event_queue.get(), timeout=remaining)
            if pred(obj):
                return obj

    def alive(self) -> bool:
        return bool(self.proc) and self.proc.returncode is None

    def is_current(self, pid: Any) -> bool:
        return bool(self.proc) and self.proc.pid == pid

    async def reap(self, timeout: float) -> None:
        """Tiến trình đã đóng stdout: chờ nó thoát hẳn (có returncode); không thoát thì giết."""
        if not self.proc:
            return
        try:
            await asyncio.wait_for(self.proc.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            self._kill()

    async def stop(self) -> None:
        # tách tham chiếu TRƯỚC mọi await: start() gọi stop() rồi mới tạo tác vụ mới — không bao giờ huỷ nhầm tác vụ của tiến trình mới
        doc, self._read_task = self._read_task, None
        loi, self._stderr_task = self._stderr_task, None
        if loi is not None:
            loi.cancel()
        if self.proc:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
                self.proc.terminate()
                await asyncio.wait_for(self.proc.wait(), timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        # cho vòng đọc đi hết đuôi EOF như cũ (báo lỗi lệnh đang chờ + sự kiện sidecar_exited) khi self.proc còn là tiến trình này;
        # ống chưa đóng (tiến trình cháu còn giữ stdout) thì huỷ. gather(return_exceptions) — không nuốt việc huỷ của chính bên gọi
        if doc is not None and not doc.done():
            try:
                await asyncio.wait_for(asyncio.shield(doc), timeout=SIDECAR_STOP_READ_WAIT_S)
            except asyncio.TimeoutError:
                pass
            except Exception:  # noqa: BLE001 — lỗi của vòng đọc không được chặn đường dừng
                pass
            if not doc.done():
                doc.cancel()
                self._fail_pending("sidecar stopped")
        tasks = [t for t in (doc, loi) if t is not None]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.proc = None
