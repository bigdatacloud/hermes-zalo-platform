import asyncio
import _modules
import json
import logging
import os
import sys
import tempfile
import time
import types
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin


# "ĐANG SOẠN TIN" THEO PHIẾU VIỆC MÁY CHỦ (nhóm nhóm mẫu): trợ lý trả lời "em đang gửi ảnh…" rồi nhóm im
# 76 giây (máy chủ nhặt phiếu + dựng ảnh SAU lượt LLM) — gateway chỉ gõ "đang soạn tin" TRONG lượt. Phiếu việc còn nằm trong thư mục
# cấu hình = việc chưa xong -> gateway gõ vào đúng chat tới khi máy chủ xoá phiếu (sau khi ảnh đã tới nơi).
# Rà lần 2 ("nhiều người dùng dưới tải cao vẫn không lỗi vặt") + rà độc lập: lóe sau ảnh (20:26:20 → 21); lượt LLM +
# phiếu gõ gấp đôi (20:25:49); không có trần tổng; _keep_typing nội bộ xoá "tạm dừng gõ"; log lỗi không giới hạn; vòng-mỗi-chat không
# công bằng; câu trả lời CHỮ của trợ lý làm im 6 giây; giãn cách nuốt lệnh "gõ lại" sau tin tiến trình; lệnh gõ chồng trong node khi
# sidecar chậm; FIFO tráo vào treo luồng quét.


@dataclass
class DummySendResult:
    success: bool
    message_id: str | None = None
    error: str | None = None


class DummyBase:
    pass


class DummyPlatform:
    def __new__(cls, value):
        return value


secret_scope = types.ModuleType("agent.secret_scope")
secret_scope.UnscopedSecretError = RuntimeError
secret_scope.get_secret = lambda name, default=None: default
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules["agent.secret_scope"] = secret_scope


class DummyEvent:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


base = types.ModuleType("gateway.platforms.base")
base.BasePlatformAdapter = DummyBase
base.SendResult = DummySendResult
base.MessageEvent = DummyEvent
base.MessageType = types.SimpleNamespace(TEXT="text")
sys.modules.setdefault("gateway", types.ModuleType("gateway"))
sys.modules.setdefault("gateway.platforms", types.ModuleType("gateway.platforms"))
sys.modules["gateway.platforms.base"] = base
config = types.ModuleType("gateway.config")
config.Platform = DummyPlatform
sys.modules["gateway.config"] = config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_job_typing.json"   # giám sát nhóm: KHÔNG đọc giam-sat.json / nhom-quet.json thật (gán thẳng — container có thể đã đặt biến)
module = _modules.load("adapter", "zalo_user_adapter_job_typing_test")
core = module._core   # lõi ChatAdapter (core/adapter.py) mà adapter đã nạp — hằng của lõi vá ở ĐÂY

NHOM = "8000000000000000314"      # nhóm đã route (nhóm mẫu)
DM = "8000000000000000312"        # DM trong danh sách cho phép
LA = "8000000000000000303"        # nhóm KHÔNG route cho adapter này
GOC = {k: getattr(core, k) for k in ("TYPING_JOB_EVERY_S", "TYPING_JOB_TICK_S", "TYPING_JOB_IDLE_TICK_S", "TYPING_MIN_GAP_S",
                                        "TYPING_MAX_PER_S", "TYPING_QUIET_AFTER_SEND_S", "TYPING_TURN_RESERVE")}


class FakeSidecar:
    """Như node thật: bên gọi bỏ chờ (wait_for) thì lệnh HTTPS trong node VẪN chạy tới xong — đếm số lệnh đang chạy trong node."""

    def __init__(self, ok=True, delay=0.0):
        self.calls, self.ok, self.delay, self.dang_bay, self.bay_max = [], ok, delay, 0, 0

    async def request(self, payload, timeout):
        self.calls.append(payload)
        return await asyncio.shield(asyncio.ensure_future(self._node(payload)))

    async def _node(self, payload):
        self.dang_bay += 1
        self.bay_max = max(self.bay_max, self.dang_bay)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            return {"ok": True, "msg_id": "m-1"} if self.ok else {"ok": False, "error": "zalo down"}
        finally:
            self.dang_bay -= 1


def make(groups=(NHOM,), ok=True, delay=0.0):
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids = set(groups)
    a._direct_chat_ids = {DM}
    a._sidecar = FakeSidecar(ok, delay)
    a._running = True
    a._outbound_allowed = module.ContextVar("t_allowed", default=None)
    a._typing_paused = set()
    return a


def phieu(d, name, chat, age=0):
    p = d / name
    p.write_text(json.dumps({"chat_id": chat, "loai": "cong_doan"}))
    if age:
        t = time.time() - age
        os.utime(p, (t, t))
    return p


def typing_chats(a):
    return [c["thread_id"] for c in a._sidecar.calls if c["op"] == "typing"]


def nhanh():
    """nhịp test: gõ mỗi 0,05 giây, lập lịch mỗi 0,01 giây, không giãn cách / không trần trừ ca cần."""
    core.TYPING_JOB_EVERY_S, core.TYPING_JOB_TICK_S, core.TYPING_JOB_IDLE_TICK_S = 0.05, 0.01, 0.01
    core.TYPING_MIN_GAP_S, core.TYPING_MAX_PER_S = 0.0, 100000.0
    core.TYPING_QUIET_AFTER_SEND_S, core.TYPING_TURN_RESERVE = 6.0, 2.0


def that():
    """hằng số THẬT khi chạy (nhịp 2 giây, giãn cách 1,5 giây, trần 10/giây)."""
    for k, v in GOC.items():
        setattr(core, k, v)


def chay(a):
    return asyncio.create_task(a._typing_jobs_loop())


async def dung(a, task):
    a._running = False
    await asyncio.wait_for(task, 3)


def status_ghi(path, chat, giay_truoc, kind="attachment"):
    sent = datetime.fromtimestamp(time.time() - giay_truoc, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    path.write_text(json.dumps({"api_connected": True, "recent_outbound": [
        {"sent_at": "2026-10-14T09:00:15.729Z", "direction": "outbound", "chat_id": chat, "chat_type": "group", "kind": "attachment"},
        {"sent_at": sent, "direction": "outbound", "chat_id": chat, "chat_type": "group", "kind": kind}]}))


async def hermes_keep_typing(a, chat, giay, nhip, cho=1.5):
    """mô phỏng BasePlatformAdapter._keep_typing: gọi send_typing mỗi `nhip`, bọc wait_for `cho`."""
    t_end = time.monotonic() + giay
    while time.monotonic() < t_end:
        try:
            await asyncio.wait_for(a.send_typing(chat), timeout=cho)
        except asyncio.TimeoutError:
            pass
        await asyncio.sleep(nhip)


async def main():
    tmp = Path(tempfile.mkdtemp())
    jobs = tmp / "anh-jobs"
    jobs.mkdir()
    core.TYPING_JOB_DIRS = [jobs, tmp / "khong-co"]   # thư mục không có -> bỏ qua, không lỗi
    os.environ["ZALO_USER_STATUS_PATH"] = str(tmp / "status.json")   # chưa có file -> không im (đường theo nền tảng, đọc mỗi lần)
    nhanh()

    # 1) quét: chỉ phiếu hợp lệ, còn hạn, file thường ≤ 64 KB, của chat đã route / DM cho phép
    phieu(jobs, "anh-1.json", NHOM)
    phieu(jobs, "anh-2.json", "group:" + NHOM)                      # tiền tố group: được bỏ
    phieu(jobs, "anh-3.json", DM)
    phieu(jobs, "anh-4.json", LA)                                    # nhóm không route -> không gõ
    phieu(jobs, "anh-5.json", "999888777666555444")                 # chat lạ
    (jobs / "anh-6.result.json").write_text(json.dumps({"chat_id": NHOM}))   # kết quả, không phải phiếu chờ
    (jobs / "anh-7.json.tmp").write_text(json.dumps({"chat_id": NHOM}))
    (jobs / "hong.json").write_text("{không phải json")
    (jobs / "mang.json").write_text(json.dumps([NHOM]))
    (jobs / "to.json").write_text(json.dumps({"chat_id": "8000000000000000312", "x": "a" * 70000}))   # quá cỡ
    a = make()
    assert a._typing_job_chats() == {NHOM, DM}, a._typing_job_chats()
    for p in jobs.glob("anh-[123].json"):
        p.unlink()
    phieu(jobs, "cu.json", NHOM, age=core.TYPING_JOB_MAX_S + 5)   # máy chủ treo -> thôi gõ
    tuong_lai = phieu(jobs, "tl.json", DM)                          # mtime tương lai (ghim gõ mãi) -> bỏ
    t = time.time() + 3600
    os.utime(tuong_lai, (t, t))
    ngoai = phieu(tmp, "ngoai.json", NHOM)                          # symlink trỏ ra ngoài -> bỏ
    try:
        os.symlink(ngoai, jobs / "lien-ket.json")
    except (OSError, NotImplementedError):
        pass
    if hasattr(os, "mkfifo"):                                        # FIFO tráo vào -> không treo luồng quét
        os.mkfifo(jobs / "fifo.json")
    r = await asyncio.wait_for(asyncio.to_thread(a._typing_job_chats), 3)
    assert r == set(), r
    assert module._read_small_regular(str(ngoai), 10) is None, "file quá giới hạn đọc phải trả None"
    # tráo giữa lúc kiểm và lúc mở: hàm đọc tự chặn — FIFO không treo (O_NONBLOCK), symlink không theo (O_NOFOLLOW)
    if hasattr(os, "mkfifo"):
        import threading
        fifo2 = tmp / "fifo2"
        os.mkfifo(fifo2)
        kq = []
        th = threading.Thread(target=lambda: kq.append(module._read_small_regular(str(fifo2), 100)), daemon=True)
        th.start()
        th.join(2)
        assert not th.is_alive() and kq == [None], "đọc FIFO treo luồng quét (thiếu O_NONBLOCK)"
        lk = tmp / "lk.json"
        os.symlink(ngoai, lk)
        try:
            module._read_small_regular(str(lk), 65536)
            raise AssertionError("đọc theo symlink (thiếu O_NOFOLLOW)")
        except OSError:
            pass
    for p in list(jobs.iterdir()):
        p.unlink()
    core.TYPING_JOB_DIRS = []                                      # tắt tính năng = không cấu hình thư mục
    phieu(jobs, "anh-1.json", NHOM)
    assert make()._typing_job_chats() == set()
    core.TYPING_JOB_DIRS = [jobs]

    # 2) bộ lập lịch: hai phiếu cùng nhóm -> gõ đều theo nhịp (không gấp đôi); còn một phiếu -> gõ tiếp; hết phiếu -> nhịp kế im
    phieu(jobs, "anh-2.json", NHOM)
    a = make()
    task = chay(a)
    await asyncio.sleep(0.5)
    n1 = len(typing_chats(a))
    assert 2 <= n1 <= 14 and set(typing_chats(a)) == {NHOM}, f"0,5 giây nhịp 0,05 -> ~10 lần gõ, được {n1}"
    assert all(c["type"] == "group" for c in a._sidecar.calls) and a._job_typing_active == {NHOM}
    (jobs / "anh-1.json").unlink()
    await asyncio.sleep(0.15)
    assert len(typing_chats(a)) > n1, "còn phiếu anh-2 thì phải gõ tiếp"
    (jobs / "anh-2.json").unlink()
    await asyncio.sleep(0.05)
    n2 = len(typing_chats(a))
    await asyncio.sleep(0.2)
    assert len(typing_chats(a)) == n2, "phiếu đã xoá mà còn gõ"
    assert a._job_typing_active == set()
    await dung(a, task)

    # 3) status.json: FILE / ẢNH vừa tới chat (kể cả do tiến trình gửi riêng) -> gõ-theo-phiếu im; TIN CHỮ (câu trả lời "em đang gửi
    # ảnh…" của trợ lý) KHÔNG làm im; ảnh cũ không chặn; status hỏng -> bỏ qua; gõ của lượt LLM không bị ảnh hưởng
    phieu(jobs, "anh-3.json", NHOM)
    status_ghi(Path(os.environ["ZALO_USER_STATUS_PATH"]), NHOM, giay_truoc=1)
    a = make()
    task = chay(a)
    await asyncio.sleep(0.15)
    assert typing_chats(a) == [], "ảnh vừa tới nhóm (status.json) mà gõ-theo-phiếu vẫn gõ"
    await a.send_typing(NHOM)
    assert typing_chats(a) == [NHOM], "gõ của lượt LLM vẫn đi"
    status_ghi(Path(os.environ["ZALO_USER_STATUS_PATH"]), NHOM, giay_truoc=1, kind="text")
    await asyncio.sleep(0.15)
    assert len(typing_chats(a)) >= 2, "câu trả lời CHỮ của trợ lý làm im gõ-theo-phiếu"
    status_ghi(Path(os.environ["ZALO_USER_STATUS_PATH"]), NHOM, giay_truoc=core.TYPING_QUIET_AFTER_SEND_S + 5)
    n = len(typing_chats(a))
    await asyncio.sleep(0.15)
    assert len(typing_chats(a)) > n, "ảnh cũ không được chặn gõ"
    Path(os.environ["ZALO_USER_STATUS_PATH"]).write_text("{hỏng")
    n = len(typing_chats(a))
    await asyncio.sleep(0.15)
    assert len(typing_chats(a)) > n, "status hỏng làm tắt gõ"
    Path(os.environ["ZALO_USER_STATUS_PATH"]).unlink()
    await dung(a, task)

    # 3b) QUAN SÁT ĐƯỢC TRÊN MÁY THẬT: dòng log "job typing stop" ghi số lần gõ / bỏ theo lý do — đường "ảnh tới thì im" kiểm được trên
    # luồng thật bằng log, không cần đoán
    recs3 = []
    h3 = logging.Handler()
    h3.emit = lambda r: recs3.append(r.getMessage())
    module.logger.addHandler(h3)
    muc_cu = module.logger.level
    module.logger.setLevel(logging.INFO)
    phieu(jobs, "anh-3b.json", DM)          # DM: phiếu anh-3.json của NHÓM còn tới hết ca 4
    status_ghi(Path(os.environ["ZALO_USER_STATUS_PATH"]), DM, giay_truoc=1)
    a = make()
    task = chay(a)
    await asyncio.sleep(0.2)
    (jobs / "anh-3b.json").unlink()
    for _ in range(100):                                             # chờ bộ lập lịch thấy phiếu biến mất (≤ 2 giây)
        if not a.__dict__.get("_job_typing_active"):   # nhịp đầu chưa chạy thì chưa có thuộc tính (máy chậm)
            break
        await asyncio.sleep(0.02)
    await dung(a, task)
    Path(os.environ["ZALO_USER_STATUS_PATH"]).unlink()
    phieu(jobs, "anh-3c.json", DM)
    a = make()
    task = chay(a)
    await asyncio.sleep(0.2)
    (jobs / "anh-3c.json").unlink()
    for _ in range(100):                                             # chờ bộ lập lịch thấy phiếu biến mất (≤ 2 giây)
        if not a.__dict__.get("_job_typing_active"):   # nhịp đầu chưa chạy thì chưa có thuộc tính (máy chậm)
            break
        await asyncio.sleep(0.02)
    await dung(a, task)
    module.logger.removeHandler(h3)
    module.logger.setLevel(muc_cu)
    stops = [m for m in recs3 if "job typing stop chat=" + DM in m]
    assert len(stops) == 2, recs3
    import re as _re
    so = lambda m, k: int(_re.search(k + r"=(\d+)", m).group(1))
    assert so(stops[0], "sent") == 0 and so(stops[0], "quiet") >= 2, stops[0]
    assert so(stops[1], "sent") >= 2 and so(stops[1], "quiet") == 0, stops[1]

    # 4) gửi qua hàng đợi gateway (outbox) -> im gõ-theo-phiếu; hết thời gian im thì gõ lại
    box = tmp / "zalo-send"
    box.mkdir()
    module.SEND_OUTBOX = box
    a = make()
    (box / "r1.json").write_text(json.dumps({"chat_id": NHOM, "type": "group", "message": "ảnh xong"}))
    assert await a._outbox_tick() == 1
    a._sidecar.calls.clear()
    task = chay(a)
    await asyncio.sleep(0.12)
    assert typing_chats(a) == [], "vừa gửi qua outbox mà vẫn gõ"
    a._typing_quiet_until[NHOM] = time.monotonic() - 1
    await asyncio.sleep(0.12)
    assert typing_chats(a), "hết thời gian im mà không gõ lại"
    await dung(a, task)
    (jobs / "anh-3.json").unlink()

    # 5) "tạm dừng gõ" của gateway (trợ lý hỏi lại, chờ người trả lời) được tôn trọng và KHÔNG bị bộ lập lịch xoá
    phieu(jobs, "anh-5.json", NHOM)
    a = make()
    a._typing_paused = {NHOM}
    task = chay(a)
    await asyncio.sleep(0.15)
    assert typing_chats(a) == [], "đang tạm dừng gõ mà vẫn gõ"
    (jobs / "anh-5.json").unlink()
    await asyncio.sleep(0.05)
    await dung(a, task)
    assert a._typing_paused == {NHOM}, "bộ lập lịch đã xoá trạng thái tạm dừng gõ của lượt LLM"

    # 6) giãn cách mỗi chat: lượt LLM vừa gõ -> phiếu không gõ chồng trong MIN_GAP; tính theo TỪNG chat
    core.TYPING_MIN_GAP_S = 0.5
    phieu(jobs, "anh-6.json", NHOM)
    a = make()
    await a.send_typing(NHOM)
    task = chay(a)
    await asyncio.sleep(0.3)
    assert typing_chats(a) == [NHOM], f"lượt LLM + phiếu gõ chồng: {typing_chats(a)}"
    await a.send_typing(DM)
    assert typing_chats(a) == [NHOM, DM]
    await asyncio.sleep(0.35)
    assert typing_chats(a).count(NHOM) == 2, "hết giãn cách thì phiếu gõ lại"
    await dung(a, task)
    (jobs / "anh-6.json").unlink()
    core.TYPING_MIN_GAP_S = 0.0

    # 7) HẰNG SỐ THẬT: tin / file vừa gửi thành công xoá mốc giãn cách -> lệnh "gõ lại" Hermes gửi 0,3 giây sau tin tiến trình ĐI
    #    (trước sửa: bị giãn cách 1,5 giây nuốt, nhóm trống ~1,7 giây sau mỗi tin tiến trình)
    that()
    a = make()
    await a.send_typing(NHOM)
    r = await a.send(NHOM, "⏳ đang tra số liệu…")
    assert r.success, r
    await asyncio.sleep(0.3)
    await a.send_typing(NHOM)
    assert typing_chats(a) == [NHOM, NHOM], "lệnh gõ lại sau tin vừa gửi bị giãn cách nuốt"
    await asyncio.sleep(0.3)
    r = await a._send_local_attachment(NHOM, str(tmp / "anh.png"))
    assert r.success, r
    await a.send_typing(NHOM)
    assert typing_chats(a) == [NHOM, NHOM, NHOM], "gõ lại sau file vừa gửi bị giãn cách nuốt"
    await a.send_typing(NHOM)
    assert typing_chats(a).count(NHOM) == 3, "giãn cách vẫn phải chặn gõ dồn khi chưa có tin mới"

    # 8) HẰNG SỐ THẬT, nhịp Hermes 2 giây: gõ của lượt LLM không bị cổng chung chặn lần nào
    a = make()
    await hermes_keep_typing(a, NHOM, giay=2.1, nhip=2.0)
    assert typing_chats(a) == [NHOM, NHOM], typing_chats(a)

    # 9) trần tổng toàn tài khoản: thiếu "token" thì BỎ lần gõ (không xếp hàng)
    nhanh()
    core.TYPING_MAX_PER_S = 3.0
    a = make()
    for i in range(10):
        await a.send_typing(str(100000 + i))
    assert len(typing_chats(a)) == 3, typing_chats(a)
    await asyncio.sleep(0.4)                                         # nạp lại ~1 token
    await a.send_typing("200000")
    assert len(typing_chats(a)) == 4

    # 10) để dành token cho lượt LLM: trần 3/giây -> để dành 1; thùng còn 1,2 -> bộ lập lịch phiếu KHÔNG lấy (cần ≥ 2, biên ~260 ms
    # nạp lại); gõ của lượt LLM (cần ≥ 1) vẫn lấy được
    core.TYPING_MAX_PER_S = 3.0
    phieu(jobs, "anh-10.json", NHOM)
    a = make()
    await a._job_typing_scan_async()                                  # khởi luồng quét trước (lần đầu chậm hơn)
    a._typing_bucket = [1.2, time.monotonic()]
    await a._job_typing_tick()
    await asyncio.sleep(0.02)
    assert typing_chats(a) == [], "bộ lập lịch phiếu lấy mất phần để dành cho lượt LLM"
    await a.send_typing(DM)
    assert typing_chats(a) == [DM], "gõ của lượt LLM không lấy được phần để dành"
    (jobs / "anh-10.json").unlink()
    core.TYPING_MAX_PER_S = 100000.0

    # 11) log lỗi gộp: 5 lần lỗi cùng chat -> 1 WARNING; chat khác -> WARNING riêng
    recs = []
    h = logging.Handler()
    h.emit = lambda r: recs.append(r)
    module.logger.addHandler(h)
    a = make(ok=False)
    for _ in range(5):
        await a.send_typing(NHOM)
    await a.send_typing(DM)
    module.logger.removeHandler(h)
    warns = [r.getMessage() for r in recs if r.levelno >= logging.WARNING and "typing FAILED" in r.getMessage()]
    assert len(warns) == 2 and NHOM in warns[0] and DM in warns[1], warns

    # 12) lượt im lặng (process_silent) vẫn chặn gõ của lượt như cũ
    a = make()
    tok = a._outbound_allowed.set(False)
    await a.send_typing(NHOM)
    a._outbound_allowed.reset(tok)
    assert typing_chats(a) == []

    # 13) SIDECAR CHẬM (node chạy tiếp lệnh bị bỏ chờ): Hermes gõ mỗi 0,05 giây bọc wait_for 0,03 giây + bộ lập lịch phiếu cùng chạy
    #     -> MỖI chat chỉ một lệnh gõ trong node; không log "cancelled"
    phieu(jobs, "anh-13.json", NHOM)
    recs.clear()
    module.logger.addHandler(h)
    a = make(delay=0.5)
    task = chay(a)
    await hermes_keep_typing(a, NHOM, giay=0.8, nhip=0.05, cho=0.03)
    await dung(a, task)
    module.logger.removeHandler(h)
    assert a._sidecar.bay_max <= 1, f"lệnh gõ chồng trong node: {a._sidecar.bay_max}"
    assert len(typing_chats(a)) <= 3, f"gõ dồn khi sidecar chậm: {len(typing_chats(a))}"
    assert not [r for r in recs if "cancelled" in r.getMessage()], "huỷ chờ bị ghi thành lỗi gõ"
    (jobs / "anh-13.json").unlink()

    # 14) dừng bộ lập lịch (gateway ngắt kết nối): chờ dừng hẳn, huỷ lệnh đang bay, đóng luồng quét, không gõ thêm
    phieu(jobs, "anh-14.json", NHOM)
    a = make(delay=0.2)
    a._typing_jobs_task = chay(a)
    await asyncio.sleep(0.05)
    await a._stop_typing_scheduler()
    n = len(typing_chats(a))
    await asyncio.sleep(0.15)
    assert len(typing_chats(a)) == n and a._typing_req_tasks == {} and a._typing_scan_pool is None and a._typing_jobs_task is None
    (jobs / "anh-14.json").unlink()

    # 14b) HUỶ ở thời điểm bất kỳ (kể cả đúng lúc phép quét vừa xong) luôn dừng được bộ lập lịch — trước sửa, wait_for (Python < 3.12)
    # thỉnh thoảng nuốt lệnh huỷ -> chạy mãi, disconnect chờ mãi
    import random as _r
    phieu(jobs, "anh-14b.json", NHOM)
    for i in range(60):
        a = make()
        task = chay(a)
        await asyncio.sleep(_r.uniform(0, 0.03))
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=1.0)
        assert done, f"lần {i}: huỷ mà bộ lập lịch không dừng"
    for _ in range(50):   # Windows: luồng quét của bộ lập lịch vừa huỷ có thể còn mở file (Linux xoá được ngay)
        try:
            (jobs / "anh-14b.json").unlink()
            break
        except PermissionError:
            await asyncio.sleep(0.02)

    # 15) rảnh (không phiếu) -> quét thưa theo IDLE_TICK, không quét 4 lần/giây mãi
    core.TYPING_JOB_IDLE_TICK_S = 0.1
    a = make()
    dem_quet = [0]
    goc_quet = a._job_typing_scan

    def dem():
        dem_quet[0] += 1
        return goc_quet()

    a._job_typing_scan = dem
    task = chay(a)
    await asyncio.sleep(0.5)
    await dung(a, task)
    assert dem_quet[0] <= 7, f"rảnh mà quét {dem_quet[0]} lần / 0,5 giây"
    core.TYPING_JOB_IDLE_TICK_S = 0.01

    # 16) TẢI + CÔNG BẰNG: 30 nhóm cùng có phiếu, trần 40 lần/giây bắt đầu CẠN, nhu cầu 150 lần/giây -> không vượt trần, nhóm nào
    # cũng được gõ nhiều lần và đều nhau (lâu chưa gõ nhất trước), vòng sự kiện không nghẽn, dọn sạch
    core.TYPING_JOB_EVERY_S, core.TYPING_JOB_TICK_S, core.TYPING_MAX_PER_S = 0.2, 0.02, 40.0
    nhom = [str(5000000000000000000 + i) for i in range(30)]
    for i, c in enumerate(nhom):
        phieu(jobs, f"tai-{i}.json", c)
    a = make(groups=nhom, delay=0.005)
    a._typing_bucket = [0.0, time.monotonic()]
    tre = []

    async def do_tre():
        while True:
            t0 = time.perf_counter()
            await asyncio.sleep(0.01)
            tre.append(time.perf_counter() - t0 - 0.01)

    probe = asyncio.create_task(do_tre())
    t0 = time.monotonic()
    task = chay(a)
    await asyncio.sleep(3.0)
    dt = time.monotonic() - t0
    calls = typing_chats(a)
    dem_g = [calls.count(c) for c in nhom]
    p99 = sorted(tre)[int(len(tre) * 0.99)]
    assert len(calls) <= 40 * dt + 1, f"vượt trần: {len(calls)} lần trong {dt:.2f} giây"
    assert min(dem_g) >= 2 and max(dem_g) - min(dem_g) <= 3, f"không công bằng: ít nhất {min(dem_g)}, nhiều nhất {max(dem_g)}"
    assert p99 < 0.1 and max(tre) < 0.5, f"vòng sự kiện nghẽn: p99 {p99 * 1000:.0f} ms, tối đa {max(tre) * 1000:.0f} ms"
    for p in jobs.glob("tai-*.json"):
        p.unlink()
    await asyncio.sleep(0.15)
    assert a._job_typing_active == set()
    await dung(a, task)
    probe.cancel()
    print(f"job typing tests passed (tải: {len(calls)} lần gõ / {dt:.1f} giây, 30 nhóm, mỗi nhóm {min(dem_g)}–{max(dem_g)} lần, "
          f"trễ vòng sự kiện p99 {p99 * 1000:.0f} ms, tối đa {max(tre) * 1000:.0f} ms)")


asyncio.run(main())
