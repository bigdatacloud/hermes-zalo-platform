"""THỬ TẢI adapter.py thật — nhiều người dùng, nhiều nhóm cùng lúc.

Sidecar GIẢ là tiến trình riêng (như node thật: mỗi lệnh một luồng, trả lời theo độ trễ ngẫu nhiên) và tự BẮN tin đến theo kịch bản.
Adapter chạy nguyên đường thật: _SidecarProc (ống stdin/stdout, request_id) → _event_loop → _process_message (log chat SQLite thật,
chính sách tiền-LLM thật) → handle_message. handle_message giả lập Hermes: trả về ngay, lượt nền gõ "đang soạn tin" theo nhịp
_keep_typing (2 giây, wait_for 1,5 giây) rồi send() trả lời; cùng lúc bộ lập lịch gõ-theo-phiếu chạy với phiếu cho vài nhóm.

Đo và chặn: mất / trùng / sai thứ tự tin; trả lời gửi đúng một lần; lệnh gõ đang bay ≤ 1 / chat; tốc độ gõ cả tài khoản ≤ trần;
độ trễ chuyển tin (bắn → handle_message); trễ vòng sự kiện; lỗi log; sổ lệnh chờ rỗng khi xong.
Chạy:  python tests/test_load_platform.py   (trong container: docker exec -u 10000 -w /opt/data/plugins/zalo-user hermes
       /opt/hermes/.venv/bin/python3 tests/test_load_platform.py)
"""
import asyncio
import json
import logging
import os
import random
import statistics
import sys
import tempfile
import time
import types
from pathlib import Path
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin

TMP = Path(tempfile.mkdtemp(prefix="zalo-load-"))
os.environ["ZALO_CHAT_LOG_DB"] = str(TMP / "zalo_chat.db")
os.environ.pop("ZALO_USER_PRE_LLM_POLICY_FILE", None)


class _SendResult:
    def __init__(self, success, message_id=None, error=None):
        self.success, self.message_id, self.error = success, message_id, error


class _Event:
    def __init__(self, **kw):
        self.__dict__.update(kw)


_secret = types.ModuleType("agent.secret_scope")
_secret.UnscopedSecretError, _secret.get_secret = RuntimeError, (lambda name, default=None: default)
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules["agent.secret_scope"] = _secret
_base = types.ModuleType("gateway.platforms.base")
_base.BasePlatformAdapter, _base.SendResult, _base.MessageEvent = object, _SendResult, _Event
_base.MessageType = types.SimpleNamespace(TEXT="text")
sys.modules.setdefault("gateway", types.ModuleType("gateway"))
sys.modules.setdefault("gateway.platforms", types.ModuleType("gateway.platforms"))
sys.modules["gateway.platforms.base"] = _base
_cfg = types.ModuleType("gateway.config")
_cfg.Platform = lambda v: v
sys.modules["gateway.config"] = _cfg
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import _modules  # noqa: E402
os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH", "/tmp/zalo-turn-policy-test_load_platform.json")   # KHÔNG ghi sổ chính sách lượt thật
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_load_platform.json"   # giám sát nhóm: KHÔNG đọc giam-sat.json / nhom-quet.json thật (gán thẳng — container có thể đã đặt biến)
module = _modules.load("adapter", "zalo_user_adapter_load_test")
core = module._core   # lõi ChatAdapter (core/adapter.py) mà adapter đã nạp — hằng của lõi vá ở ĐÂY
GOC = {k: getattr(core, k) for k in ("TYPING_JOB_EVERY_S", "TYPING_JOB_TICK_S", "TYPING_JOB_IDLE_TICK_S", "TYPING_MIN_GAP_S",
                                        "TYPING_MAX_PER_S", "TYPING_QUIET_AFTER_SEND_S", "TYPING_TURN_RESERVE")}


def that():
    for k, v in GOC.items():
        setattr(core, k, v)

FAKE = r'''
import json, os, random, sys, threading, time
random.seed(int(os.environ.get("SEED", "7")))
out_lock, st_lock = threading.Lock(), threading.Lock()
stats = {"ops": {}, "typing_inflight_max": 0, "typing_t": [], "send": [], "typing_by_chat": {}}
inflight = {}
DELAY = json.loads(os.environ["FAKE_DELAYS"])
SLOW = float(os.environ.get("FAKE_SLOW_TYPING", "0"))
def emit(obj):
    with out_lock:
        sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()
def tra(req):
    op, tid = req.get("op"), str(req.get("thread_id", ""))
    if op == "stats":
        with st_lock:
            emit({"request_id": req["request_id"], "ok": True, "stats": stats})
        return
    with st_lock:
        stats["ops"][op] = stats["ops"].get(op, 0) + 1
        if op == "typing":
            inflight[tid] = inflight.get(tid, 0) + 1
            stats["typing_inflight_max"] = max(stats["typing_inflight_max"], inflight[tid])
            stats["typing_t"].append(time.time())
            stats["typing_by_chat"].setdefault(tid, []).append(time.time())
        if op == "send":
            stats["send"].append([tid, req.get("message", "")])
    lo, hi = DELAY.get(op, [0, 0])
    d = random.uniform(lo, hi)
    if op == "typing" and random.random() < SLOW:
        d = 3.0
    time.sleep(d)
    with st_lock:
        if op == "typing":
            inflight[tid] -= 1
    emit({"request_id": req["request_id"], "ok": True, "op": op, "thread_id": tid, "msg_id": "m%d" % random.randrange(10**9),
          "info": {"name": "Nhom " + tid[-4:]}})
def burst():
    plan = json.load(open(os.environ["FAKE_BURST"]))
    time.sleep(plan["start_after"])
    for item in plan["messages"]:
        if item.get("gap"):
            time.sleep(item["gap"])
        msg = dict(item["message"]); msg["t_emit"] = time.time()
        emit({"event": "message", "message": msg})
threading.Thread(target=burst, daemon=True).start()
for line in sys.stdin:
    if line.strip():
        threading.Thread(target=tra, args=(json.loads(line),), daemon=True).start()
'''


# Sidecar giả cho kịch bản "sidecar chết giữa giờ cao điểm": adapter khởi động nó bằng _SidecarProc.start() THẬT (cả lần đầu lẫn
# lần _event_loop khởi động lại). Lần chạy 1 tự chết (os._exit) đúng FAKE_DIE_AT giây; lần chạy 2 tiếp tục kịch bản theo GIỜ GỐC —
# tin tới đúng lúc sidecar đang chết thì MẤT (sidecar giả không có requestOldMessages; lấy bù I-1 của sidecar thật: tests/recover.test.js) và được ghi sổ "lost". Sổ cái ghi ra
# file (hai tiến trình cùng ghi): tin đã phát, tin mất, lệnh gửi đã nhận.
FAKE_CHET = r'''
import json, os, random, sys, threading, time
T0 = float(os.environ["FAKE_T0"]); DIE = float(os.environ.get("FAKE_DIE_AT", "-1"))
LEDGER, RUNF = os.environ["FAKE_LEDGER"], os.environ["FAKE_RUN_FILE"]
run = (int(open(RUNF).read()) if os.path.exists(RUNF) else 0) + 1
open(RUNF, "w").write(str(run))
lock = threading.Lock()
def emit(obj):
    with lock:
        sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()
def ghi(rec):
    with lock:
        with open(LEDGER, "a") as f:
            f.write(json.dumps(dict(rec, run=run, t=time.time())) + "\n")
def tra(req):
    op = req.get("op")
    time.sleep(random.uniform(0.05, 0.3) if op == "send" else random.uniform(0.01, 0.05))
    with lock:   # ghi sổ + trả lời cùng một khoá: chết giữa chừng thì hoặc cả hai, hoặc không gì (không có "đã gửi mà không báo")
        if op == "send":
            with open(LEDGER, "a") as f:
                f.write(json.dumps({"send": req.get("message", ""), "run": run, "t": time.time()}) + "\n")
        sys.stdout.write(json.dumps({"request_id": req["request_id"], "ok": True, "msg_id": "m%d" % random.randrange(10**9),
                                     "self": {"uin": "999", "via": "cookies"}, "info": {"name": "Nhom"}}) + "\n")
        sys.stdout.flush()
def burst():
    plan = json.load(open(os.environ["FAKE_BURST"]))
    t = T0 + plan["start_after"]
    for item in plan["messages"]:
        t += item.get("gap", 0)
        if run == 1 and DIE >= 0 and t - T0 >= DIE:
            ghi({"died": True})
            os._exit(1)
        now = time.time()
        if run > 1 and t - T0 < DIE:
            continue   # lần chạy 1 đã phát
        if run > 1 and t < now - 0.05:
            ghi({"lost": item["message"]["message_id"]})
            continue
        if t > now:
            time.sleep(t - now)
        msg = dict(item["message"]); msg["t_emit"] = time.time()
        emit({"event": "message", "message": msg})
        ghi({"emitted": msg["message_id"]})
threading.Thread(target=burst, daemon=True).start()
for line in sys.stdin:
    if line.strip():
        threading.Thread(target=tra, args=(json.loads(line),), daemon=True).start()
'''


class LogBat(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.rows = []

    def emit(self, record):
        self.rows.append((record.levelno, record.getMessage()))


def gan_log(bat):
    """Gắn `bat` vào logger của adapter VÀ của bộ vận chuyển Zalo (transports/zalo/transport.py — lớp _SidecarProc cũ ghi log ở đó: ERROR
    'output line over', 'stdout read failed'). Chỉ gắn vào module.logger thì các kiểm 'không có log ERROR' đọc thiếu log của lớp này.
    Trả hàm gỡ (trả mức log cũ)."""
    cu = [(lg, lg.level) for lg in (module.logger, module._zalo_transport.logger)]
    for lg, _ in cu:
        lg.addHandler(bat)
        lg.setLevel(logging.INFO)

    def go():
        for lg, muc in cu:
            lg.removeHandler(bat)
            lg.setLevel(muc)
    return go


def p(values, q):
    if not values:
        return 0.0
    v = sorted(values)
    return v[min(len(v) - 1, int(q * len(v)))]


def ke_hoach(groups, dms, unrouted, n, burst_first, span_s, seed, khong_ten=()):
    """n tin: burst_first tin dồn trong 0,5 giây đầu (giờ cao điểm), phần còn lại rải đều span_s giây; 60 người gửi."""
    rnd = random.Random(seed)
    chats = [(g, "group") for g in groups] + [(d, "dm") for d in dms] + [(u, "group") for u in unrouted]
    weights = [6] * len(groups) + [3] * len(dms) + [1] * len(unrouted)
    seq = {}
    out = []
    for i in range(n):
        chat, kind = rnd.choices(chats, weights)[0]
        seq[chat] = seq.get(chat, 0) + 1
        gap = (0.5 / max(1, burst_first)) if i < burst_first else (span_s / max(1, n - burst_first))
        msg = {"chat_id": chat, "chat_type": kind, "sender_id": f"u{rnd.randrange(60)}", "sender_name": f"Người {rnd.randrange(60)}",
               "text": f"@trợ lý câu hỏi {i} " + "x" * rnd.randrange(0, 400), "message_id": f"s{seed}-mid-{i}", "was_mentioned": True,
               "seq": seq[chat], "ts": int(time.time())}
        if kind == "group" and chat not in khong_ten:   # nhóm trong khong_ten: chưa có tên (nhóm mới) → adapter hỏi get_group_info
            msg["group_name"] = "Nhóm " + chat[-4:]
        out.append({"gap": gap, "message": msg})
    return {"start_after": 0.5, "messages": out}


async def chay_kich_ban(ten, *, groups, dms, unrouted, n, burst_first, span_s, delays, slow_typing=0.0, turn_s=(1.0, 4.0),
                        job_chats=(), seed=7, han, khong_ten=()):
    that()
    jobs = TMP / f"jobs-{ten}"
    jobs.mkdir()
    for i, chat in enumerate(job_chats):
        (jobs / f"phieu-{i}.json").write_text(json.dumps({"chat_id": chat, "loai": "cong_doan"}))
    core.TYPING_JOB_DIRS = [str(jobs)] if job_chats else []
    os.environ["ZALO_USER_STATUS_PATH"] = str(TMP / f"status-{ten}.json")
    plan = TMP / f"plan-{ten}.json"
    plan.write_text(json.dumps(ke_hoach(groups, dms, unrouted, n, burst_first, span_s, seed, khong_ten)), encoding="utf-8")
    script = TMP / "fake_sidecar.py"
    script.write_text(FAKE, encoding="utf-8")

    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids, a._direct_chat_ids = set(groups), set(dms)
    a._running, a._typing_paused = True, set()
    a._outbound_allowed = module.ContextVar(f"load_{ten}", default=None)
    a.allow_all, a.allowed_users, a.self_listen, a._self_id = True, set(), False, "999"
    a._group_context, a._group_context_overrides = "shared", {}
    a._ingress_policy = module.IngressPolicy.default()
    a._media_capture = types.SimpleNamespace(submit=lambda m: False)
    a._chat_log = None
    a.build_source = lambda **kw: types.SimpleNamespace(**kw)
    sc = module._SidecarProc()
    env = dict(os.environ, FAKE_DELAYS=json.dumps(delays), FAKE_BURST=str(plan), FAKE_SLOW_TYPING=str(slow_typing), SEED=str(seed))
    sc.proc = await asyncio.create_subprocess_exec(sys.executable, str(script), stdin=asyncio.subprocess.PIPE,
                                                   stdout=asyncio.subprocess.PIPE, env=env,
                                                   limit=module.SIDECAR_LINE_LIMIT)   # như _SidecarProc.start() (mặc định 64 KiB: dòng số liệu dài bị L-2 cắt)
    reader = asyncio.create_task(sc._read_loop())
    a._sidecar = sc

    loop = asyncio.get_running_loop()
    nhan, luot, kq_gui = [], [], []
    rnd = random.Random(seed + 1)

    async def turn(event):   # một lượt LLM giả lập Hermes: _keep_typing (2 giây, wait_for 1,5 giây) rồi trả lời
        chat = event.source.chat_id
        t_end = loop.time() + rnd.uniform(*turn_s)
        while loop.time() < t_end:
            try:
                await asyncio.wait_for(a.send_typing(chat), timeout=1.5)
            except asyncio.TimeoutError:
                pass
            await asyncio.sleep(max(0.0, min(2.0, t_end - loop.time())))
        r = await a.send(chat, f"trả lời {event.raw_message['message_id']}")
        kq_gui.append(r.success)

    async def handle_message(event):   # Hermes: trả về NGAY, lượt chạy nền
        raw = event.raw_message
        nhan.append((raw["chat_id"], raw["seq"], raw["message_id"], time.time() - raw["t_emit"]))
        luot.append(asyncio.create_task(turn(event)))

    a.handle_message = handle_message
    lags, dung = [], asyncio.Event()

    async def do_tre():
        while not dung.is_set():
            t = loop.time()
            await asyncio.sleep(0.01)
            lags.append(loop.time() - t - 0.01)

    bat = LogBat()
    go_log = gan_log(bat)
    lag_task = asyncio.create_task(do_tre())
    ev_task = asyncio.create_task(a._event_loop())
    job_task = asyncio.create_task(a._typing_jobs_loop()) if job_chats else None
    t0 = time.time()
    so_dinh_tuyen = sum(1 for m in json.loads(plan.read_text(encoding="utf-8"))["messages"]
                        if m["message"]["chat_id"] not in unrouted)
    try:
        while time.time() - t0 < han and len(nhan) < so_dinh_tuyen:
            await asyncio.sleep(0.05)
        while luot and not all(t.done() for t in luot) and time.time() - t0 < han + 15:
            await asyncio.sleep(0.05)
        for f in jobs.glob("*.json"):   # máy chủ xong việc
            f.unlink()
        await asyncio.sleep(0.5)
        stats = (await sc.request({"op": "stats"}, timeout=10))["stats"]
        t_log = time.time()   # log chat ghi ở luồng riêng: chờ ghi xong rồi mới đếm
        while (a.__dict__.get("_chat_log_pending") or [0])[0] > 0 and time.time() - t_log < 20:
            await asyncio.sleep(0.05)
    finally:
        a._running = False
        dung.set()
        for t in (ev_task, lag_task, job_task):
            if t is not None:
                t.cancel()
        await asyncio.gather(*[t for t in (ev_task, lag_task, job_task) if t is not None], return_exceptions=True)
        for t in luot:
            t.cancel()
        sc.proc.stdin.close()
        try:
            await asyncio.wait_for(sc.proc.wait(), 5)
        except asyncio.TimeoutError:
            sc.proc.kill()
        reader.cancel()
        go_log()
    import sqlite3
    c = sqlite3.connect(os.environ["ZALO_CHAT_LOG_DB"], timeout=10)
    da_ghi = {row[0] for row in c.execute("SELECT msg_id FROM zalo_messages WHERE msg_id LIKE ?", (f"s{seed}-mid-%",))}
    c.close()
    return {"da_ghi": da_ghi, "a": a, "sc": sc, "nhan": nhan, "kq_gui": kq_gui, "lags": lags, "stats": stats, "log": bat.rows,
            "so_dinh_tuyen": so_dinh_tuyen, "unrouted": set(unrouted), "luot": len(luot), "t": time.time() - t0}


dem = {"pass": 0, "fail": 0}


async def kich_ban_sidecar_chet(*, groups, dms, n=300, span_s=16.0, die_at=6.0, seed=13, han=60):
    """F. Sidecar chết giữa giờ cao điểm: adapter phải tự khởi động lại bằng đường thật, tin sau đó chạy tiếp,
    lệnh đang bay báo lỗi NGAY (không treo tới hết giờ), send() không ném lỗi ra Hermes, không rò lệnh chờ."""
    that()
    core.TYPING_JOB_DIRS = []
    ten = "sidecar-chet"
    os.environ["ZALO_USER_STATUS_PATH"] = str(TMP / f"status-{ten}.json")
    plan = TMP / f"plan-{ten}.json"
    plan.write_text(json.dumps(ke_hoach(groups, dms, [], n, 40, span_s, seed)), encoding="utf-8")
    script = TMP / "fake_sidecar_chet.py"
    script.write_text(FAKE_CHET, encoding="utf-8")
    ledger, runf = TMP / f"ledger-{ten}.jsonl", TMP / f"run-{ten}"
    tr = module._zalo_transport   # _SidecarProc dời sang transports/zalo/transport.py: SIDECAR_JS vá ở nơi lớp đọc nó
    which, js = module.shutil.which, tr.SIDECAR_JS
    module.shutil.which, tr.SIDECAR_JS = (lambda name: sys.executable), script
    os.environ.update(FAKE_T0=str(time.time() + 0.3), FAKE_DIE_AT=str(die_at), FAKE_LEDGER=str(ledger), FAKE_RUN_FILE=str(runf),
                      FAKE_BURST=str(plan))

    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids, a._direct_chat_ids = set(groups), set(dms)
    a._running, a._typing_paused = True, set()
    a._outbound_allowed = module.ContextVar(f"load_{ten}", default=None)
    a.allow_all, a.allowed_users, a.self_listen, a._self_id = True, set(), False, "999"
    a._group_context, a._group_context_overrides = "shared", {}
    a._ingress_policy = module.IngressPolicy.default()
    a._media_capture = types.SimpleNamespace(submit=lambda m: False)
    a._chat_log = None
    a._set_fatal_error = lambda *x, **k: None
    a.build_source = lambda **kw: types.SimpleNamespace(**kw)
    sc = module._SidecarProc()
    await sc.start()
    a._sidecar = sc
    loop = asyncio.get_running_loop()
    nhan, luot, kq = [], [], []
    rnd = random.Random(seed + 1)

    async def turn(event):
        await asyncio.sleep(rnd.uniform(0.2, 1.0))
        try:
            r = await a.send(event.source.chat_id, f"trả lời {event.raw_message['message_id']}")
            kq.append(("ok" if r.success else "loi", time.time(), getattr(r, "retryable", None), r.error))
        except BaseException as exc:  # noqa: BLE001 — send() không được ném lỗi ra Hermes
            kq.append(("nem", time.time(), None, repr(exc)))

    async def handle_message(event):
        nhan.append((event.raw_message["message_id"], time.time()))
        luot.append(asyncio.create_task(turn(event)))

    a.handle_message = handle_message
    lags, dung = [], asyncio.Event()

    async def do_tre():
        while not dung.is_set():
            t = loop.time()
            await asyncio.sleep(0.01)
            lags.append(loop.time() - t - 0.01)

    bat = LogBat()
    go_log = gan_log(bat)
    lag_task = asyncio.create_task(do_tre())
    ev_task = asyncio.create_task(a._event_loop())
    t0 = time.time()
    try:
        het = float(os.environ["FAKE_T0"]) + 0.5 + span_s + 0.5 + 2
        while time.time() < het and time.time() - t0 < han:
            await asyncio.sleep(0.1)
        while luot and not all(t.done() for t in luot) and time.time() - t0 < han:
            await asyncio.sleep(0.05)
    finally:
        a._running = False
        dung.set()
        for t in (ev_task, lag_task):
            t.cancel()
        await asyncio.gather(ev_task, lag_task, return_exceptions=True)
        for t in luot:
            t.cancel()
        go_log()
        await sc.stop()
        module.shutil.which, tr.SIDECAR_JS = which, js
        for k in ("FAKE_T0", "FAKE_DIE_AT", "FAKE_LEDGER", "FAKE_RUN_FILE", "FAKE_BURST"):
            os.environ.pop(k, None)

    so = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines() if x.strip()]
    phat = [x["emitted"] for x in so if "emitted" in x]
    mat = [x["lost"] for x in so if "lost" in x]
    chet = next((x["t"] for x in so if x.get("died")), None)
    run2 = [x["t"] for x in so if x.get("run") == 2 and "emitted" in x]
    ids = [x[0] for x in nhan]
    ok(chet is not None and runf.read_text() == "2", f"[{ten}] sidecar chết giữa chừng và được khởi động lại đúng một lần (lần chạy {runf.read_text()})")
    ok(sorted(ids) == sorted(phat) and len(set(ids)) == len(ids),
       f"[{ten}] mọi tin sidecar đã phát (cả trước lẫn sau khi chết) tới handle_message đúng một lần ({len(ids)}/{len(phat)})")
    hoi = (run2[0] - chet) if (chet and run2) else 99
    ok(hoi <= 3.0, f"[{ten}] từ lúc chết tới tin đầu tiên sau khi hồi: {hoi:.1f} giây (ngưỡng 3 giây — phát hiện chết ngay khi stdout "
       f"đóng, không đợi nhịp kiểm {module.EVENT_IDLE_TICK_S:.0f} giây)")
    nem = [x for x in kq if x[0] == "nem"]
    ok(not nem, f"[{ten}] send() không ném lỗi ra Hermes khi sidecar chết ({nem[:2]})")
    loi = [x for x in kq if x[0] == "loi"]
    ok(not loi and len(kq) == len(ids), f"[{ten}] mọi câu trả lời tới nơi — kể cả câu gửi đúng lúc sidecar chết (send() chờ sidecar hồi "
       f"rồi gửi lại): {len(kq) - len(loi)}/{len(ids)} {sorted({str(x[3])[:60] for x in loi})}")
    sau_hoi = [x for x in kq if run2 and x[1] > run2[0] + 1.0]
    ok(sau_hoi and all(x[0] == "ok" for x in sau_hoi), f"[{ten}] sau khi hồi mọi câu trả lời gửi được ({len(sau_hoi)} lệnh)")
    gui = [x["send"] for x in so if "send" in x]
    ok(len(gui) == len(set(gui)), f"[{ten}] không câu trả lời nào bị gửi hai lần ({len(gui)} lệnh gửi tới sidecar)")
    ok(not sc._pending, f"[{ten}] sổ lệnh chờ sidecar rỗng (lệnh đang bay lúc chết báo lỗi ngay, không treo)")
    ok(p(lags, 0.99) <= 0.05 and max(lags) <= 0.3, f"[{ten}] trễ vòng sự kiện p99 {p(lags, 0.99) * 1000:.1f} ms · max {max(lags) * 1000:.1f} ms")
    loi_log = [m for lv, m in bat.rows if lv >= logging.ERROR and "sidecar died" not in m]
    ok(not loi_log, f"[{ten}] ngoài dòng 'sidecar died' không có log ERROR ({loi_log[:2]})")
    print(f"      [{ten}] {len(ids)} tin tới trợ lý · {len(mat)} tin tới đúng lúc sidecar chết (sidecar giả không lấy bù — I-1: tests/recover.test.js) · {len(loi)} lệnh gửi hỏng "
          f"lúc chết · hồi sau {hoi:.1f} giây")


def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    dem["pass" if c else "fail"] += 1


async def kiem_bat_log_bo_van_chuyen():
    """Các kiểm 'không có log ERROR' đọc từ gan_log: ERROR do CHÍNH lớp bộ vận chuyển ghi (đường thật _read_loop: dòng stdout vượt trần
    `limit` của ống) phải vào được — không thì chúng đạt suông với mọi lỗi của lớp này."""
    bat = LogBat()
    go_log = gan_log(bat)
    sc = module._SidecarProc()
    try:
        sc.proc = await asyncio.create_subprocess_exec(sys.executable, "-c", "print('x' * 20000)", stdin=asyncio.subprocess.PIPE,
                                                       stdout=asyncio.subprocess.PIPE, limit=1024)
        await asyncio.wait_for(sc._read_loop(), 10)
    finally:
        go_log()
        if sc.proc is not None:
            if sc.proc.returncode is None:
                sc.proc.kill()
            await sc.proc.wait()
    loi = [m for lv, m in bat.rows if lv >= logging.ERROR]
    ok(any("output line over" in m for m in loi), f"gan_log bắt ERROR 'output line over' của bộ vận chuyển (có {loi[:1]})")
    ok(bat not in module.logger.handlers and bat not in module._zalo_transport.logger.handlers, "gan_log gỡ sạch handler")


def kiem(ten, r, *, p99_chuyen, max_lag, p99_lag, gap_go=None, bo_chat=()):
    nhan, stats = r["nhan"], r["stats"]
    ids = [x[2] for x in nhan]
    ok(len(nhan) == r["so_dinh_tuyen"] and len(set(ids)) == len(ids),
       f"[{ten}] mọi tin đã route tới handle_message ĐÚNG MỘT LẦN ({len(nhan)}/{r['so_dinh_tuyen']}, trùng {len(ids) - len(set(ids))})")
    ok(not any(x[0] in r["unrouted"] for x in nhan), f"[{ten}] tin nhóm KHÔNG route bị chặn hết (fail-closed)")
    theo_chat = {}
    for chat, seq, _, _ in nhan:
        theo_chat.setdefault(chat, []).append(seq)
    ok(all(v == sorted(v) for v in theo_chat.values()), f"[{ten}] thứ tự tin trong từng chat giữ nguyên ({len(theo_chat)} chat)")
    tre = [x[3] for x in nhan if x[0] not in bo_chat]   # bo_chat: chat gây chậm — đo các chat KHÁC có bị kéo theo không
    ok(p(tre, 0.99) <= p99_chuyen, f"[{ten}] trễ chuyển tin{' (các chat khác)' if bo_chat else ''} p50 {p(tre, 0.5) * 1000:.0f} ms · p99 {p(tre, 0.99) * 1000:.0f} ms · "
       f"max {max(tre) * 1000:.0f} ms (ngưỡng p99 {p99_chuyen * 1000:.0f} ms)")
    sends = stats["send"]
    ok(len(sends) == len(nhan) == len(r["kq_gui"]) and all(r["kq_gui"]) and len({s[1] for s in sends}) == len(sends),
       f"[{ten}] mỗi tin một câu trả lời, gửi đúng một lần, kết quả khớp đúng lệnh ({len(sends)} lệnh gửi / {len(nhan)} tin)")
    ok(stats["typing_inflight_max"] <= 1, f"[{ten}] lệnh gõ đang bay tối đa / chat = {stats['typing_inflight_max']} (≤ 1)")
    tt = sorted(stats["typing_t"])
    cua_so = max((sum(1 for y in tt if x <= y < x + 1.0) for x in tt), default=0)
    tran = core.TYPING_MAX_PER_S * 2   # thùng token: tối đa đầy thùng + nạp trong 1 giây
    ok(cua_so <= tran, f"[{ten}] gõ cả tài khoản tối đa {cua_so} lần / 1 giây (trần thùng {tran:.0f}; tổng {len(tt)} lần gõ)")
    if gap_go is not None:
        gaps = []
        for chat, ts in stats["typing_by_chat"].items():
            ts = sorted(ts)
            gaps += [b - a_ for a_, b in zip(ts, ts[1:]) if b - a_ < 10]   # khoảng nghỉ giữa hai lượt (> 10 giây) không tính
        ok(p(gaps, 0.95) <= gap_go, f"[{ten}] nhịp gõ từng chat p50 {p(gaps, 0.5):.2f} giây · p95 {p(gaps, 0.95):.2f} giây · "
           f"max {max(gaps or [0]):.2f} giây (ngưỡng p95 {gap_go} giây)")
    lags = r["lags"]
    ok(p(lags, 0.99) <= p99_lag and max(lags) <= max_lag, f"[{ten}] trễ vòng sự kiện p99 {p(lags, 0.99) * 1000:.1f} ms · "
       f"max {max(lags) * 1000:.1f} ms (ngưỡng p99 {p99_lag * 1000:.0f} ms, max {max_lag * 1000:.0f} ms)")
    thieu = {x[2] for x in nhan} - r["da_ghi"]
    ok(not thieu, f"[{ten}] log chat ghi ĐỦ mọi tin đã nhận ({len(r['da_ghi'])} dòng, thiếu {len(thieu)})")
    loi = [m for lv, m in r["log"] if lv >= logging.ERROR]
    ok(not loi, f"[{ten}] không có dòng log ERROR ({loi[:2]})")
    ok(not r["sc"]._pending, f"[{ten}] sổ lệnh chờ sidecar rỗng khi xong (không rò future)")
    print(f"      [{ten}] {len(nhan)} tin · {r['luot']} lượt · lệnh sidecar {stats['ops']} · {r['t']:.1f} giây")


def _rss_fd():
    rss = 0
    try:
        for line in open("/proc/self/status"):
            if line.startswith("VmRSS:"):
                rss = int(line.split()[1]) / 1024
    except OSError:
        pass
    try:
        fd = len(os.listdir("/proc/self/fd"))
    except OSError:
        fd = -1
    return rss, fd


async def kich_ban_ben(*, groups, dms, unrouted, nhanh_tb):
    """G. Chạy BỀN: một adapter, ZALO_SOAK_N tin (mặc định 6.000) rải đều ZALO_SOAK_S giây (mặc định 300) qua 23 chat — gấp ~40 lần phút
    cao nhất thật (28 tin). Rò rỉ (RAM, file mở, tác vụ, sổ lệnh chờ, cấu trúc lớn dần theo số tin) không lộ ở kịch bản
    vài giây. Lấy mẫu mỗi 5 giây; so nửa sau với nửa đầu (nửa đầu là lúc làm nóng)."""
    n = int(os.environ.get("ZALO_SOAK_N", "6000"))
    span = float(os.environ.get("ZALO_SOAK_S", "300"))
    mau, dung = [], asyncio.Event()

    async def lay_mau():
        while not dung.is_set():
            r, f = _rss_fd()
            mau.append((time.time(), r, f, len(asyncio.all_tasks())))
            try:
                await asyncio.wait_for(dung.wait(), 5)
            except asyncio.TimeoutError:
                pass
    t_mau = asyncio.create_task(lay_mau())
    try:
        r = await chay_kich_ban("ben", groups=groups, dms=dms, unrouted=unrouted, n=n, burst_first=60, span_s=span,
                                delays=nhanh_tb, turn_s=(1.0, 4.0), job_chats=groups[:2], seed=21, han=span + 120)
    finally:
        dung.set()
        await t_mau
    kiem("ben", r, p99_chuyen=1.0, max_lag=0.5, p99_lag=0.05)
    a = r["a"]
    import collections
    lon = sorted(((len(v), k) for k, v in a.__dict__.items() if isinstance(v, (dict, set, list, collections.deque))),
                 reverse=True)[:6]
    nua = [x for x in mau if x[0] >= mau[0][0] + (mau[-1][0] - mau[0][0]) / 2]
    dau = mau[: max(1, len(mau) // 2)]
    rss_tang = max(x[1] for x in nua) - max(x[1] for x in dau)
    fd_tang = max(x[2] for x in nua) - max(x[2] for x in dau)
    print(f"      [ben] {len(mau)} mẫu · RAM {mau[0][1]:.0f} → {max(x[1] for x in mau):.0f} → {mau[-1][1]:.0f} MB · file mở "
          f"{mau[0][2]} → {max(x[2] for x in mau)} → {mau[-1][2]} · tác vụ {mau[0][3]} → {max(x[3] for x in mau)} → {mau[-1][3]}")
    print(f"      [ben] cấu trúc lớn nhất trong adapter: {lon}")
    ok(rss_tang <= 30, f"[ben] RAM nửa sau không tăng quá nửa đầu (+{rss_tang:.1f} MB, ngưỡng 30 MB)")
    ok(fd_tang <= 2, f"[ben] số file mở nửa sau không tăng quá nửa đầu (+{fd_tang})")
    ok(not lon or lon[0][0] < n // 4, f"[ben] không cấu trúc nào trong adapter lớn dần theo số tin (lớn nhất {lon[0] if lon else None}, "
       f"ngưỡng {n // 4} = 1/4 số tin)")


def giu_khoa_db(giay, sau):
    """Tiến trình khác giữ khoá GHI DB log chat `giay` giây (như tool / dọn dữ liệu của trợ lý điều phối ghi zalo_chat.db)."""
    import sqlite3
    import threading

    def chay():
        time.sleep(sau)
        c = sqlite3.connect(os.environ["ZALO_CHAT_LOG_DB"], timeout=10)
        c.execute("BEGIN EXCLUSIVE")
        time.sleep(giay)
        c.commit()
        c.close()
    threading.Thread(target=chay, daemon=True).start()


async def main():
    groups = [str(8000000000000000314 + i * 7919) for i in range(20)]
    dms = [str(8000000000000000312 + i) for i in range(3)]
    unrouted = [str(8000000000000000303 + i) for i in range(2)]
    nhanh_tb = {"send": [0.05, 0.3], "typing": [0.02, 0.2], "get_group_info": [0.05, 0.2], "send_attachment": [0.5, 1.5]}
    chi = sys.argv[1:]
    await kiem_bat_log_bo_van_chuyen()

    def can(ten):
        return not chi or ten in chi
    if can("cao-diem"):   # A. giờ cao điểm: 400 tin / 23 chat / 60 người, 120 tin dồn trong 0,5 giây đầu; phiếu ảnh cho 4 nhóm
        r = await chay_kich_ban("cao-diem", groups=groups, dms=dms, unrouted=unrouted, n=400, burst_first=120, span_s=10.0,
                                delays=nhanh_tb, job_chats=groups[:4], han=60)
        kiem("cao-diem", r, p99_chuyen=1.0, max_lag=0.3, p99_lag=0.05)
    if can("sidecar-cham"):   # B. sidecar chậm: 20 % lệnh gõ mất 3 giây (> wait_for 1,5 giây của Hermes), gửi tin 0,5–1,5 giây
        cham = {"send": [0.5, 1.5], "typing": [0.05, 0.3], "get_group_info": [0.2, 0.6], "send_attachment": [1.0, 3.0]}
        r = await chay_kich_ban("sidecar-cham", groups=groups, dms=dms, unrouted=unrouted, n=200, burst_first=60, span_s=8.0,
                                delays=cham, slow_typing=0.2, turn_s=(3.0, 6.0), job_chats=groups[:2], seed=11, han=60)
        kiem("sidecar-cham", r, p99_chuyen=1.0, max_lag=0.3, p99_lag=0.05)
    if can("nhom-moi"):   # C. một nhóm MỚI chưa có tên, hỏi tên chậm 2–3 giây: các chat khác KHÔNG được chờ theo
        cham_ten = dict(nhanh_tb, get_group_info=[2.0, 3.0])
        r = await chay_kich_ban("nhom-moi", groups=groups, dms=dms, unrouted=unrouted, n=200, burst_first=60, span_s=6.0,
                                delays=cham_ten, khong_ten=(groups[0],), seed=5, han=90)
        kiem("nhom-moi", r, p99_chuyen=1.0, max_lag=0.3, p99_lag=0.05, bo_chat=(groups[0],))
    if can("db-khoa"):   # D. DB log chat bị tiến trình khác giữ khoá ghi 2 giây giữa giờ cao điểm
        giu_khoa_db(2.0, sau=1.0)
        r = await chay_kich_ban("db-khoa", groups=groups, dms=dms, unrouted=unrouted, n=200, burst_first=60, span_s=6.0,
                                delays=nhanh_tb, seed=9, han=60)
        kiem("db-khoa", r, p99_chuyen=1.0, max_lag=0.3, p99_lag=0.05)
    if can("nhip-go"):   # E. nhịp gõ khi 6 nhóm cùng có lượt dài (đỉnh thường gặp): mỗi chat phải được gõ đều ~2 giây
        r = await chay_kich_ban("nhip-go", groups=groups[:6], dms=[], unrouted=[], n=6, burst_first=6, span_s=0.0,
                                delays=nhanh_tb, turn_s=(12.0, 12.0), seed=3, han=40)
        kiem("nhip-go", r, p99_chuyen=1.0, max_lag=0.3, p99_lag=0.05, gap_go=2.6)
    if can("sidecar-chet"):   # F. sidecar chết giữa giờ cao điểm: tự hồi bằng đường thật, không treo, không ném lỗi, không gửi trùng
        await kich_ban_sidecar_chet(groups=groups, dms=dms)
    if "ben" in chi:   # G. BỀN (chạy riêng: `… test_load_platform.py ben`): MỘT adapter chịu tải liên tục, bắt rò rỉ theo số tin
        await kich_ban_ben(groups=groups, dms=dms, unrouted=unrouted, nhanh_tb=nhanh_tb)
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    import shutil
    shutil.rmtree(TMP, ignore_errors=True)
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
