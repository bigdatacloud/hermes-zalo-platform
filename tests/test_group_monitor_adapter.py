"""Giám sát nhóm — gắn vào adapter.py.

Nhóm "chỉ giám sát" (giám sát mà không có route) KHÔNG được nhận gì từ trợ lý: không trả lời, không tệp, không "đang soạn tin", không gom
ảnh, không chụp media, không hàng đợi / worker / policy. Tin của nhóm giám sát vào sổ giám sát qua ``GiamSat.nhan_tin`` NGOÀI đường cũ; lỗi
ở đường giám sát chỉ cảnh báo (``Zalo-user: giám sát:``), không bao giờ làm hỏng đường của nhóm có route, không dùng chuỗi
``chat capture failed`` (chuỗi đó dành riêng cho đường sổ chat).

Chạy: ``python tests/test_group_monitor_adapter.py`` (in PASS / FAIL; mã thoát khác 0 khi có FAIL). Chỉ dùng thư mục tạm.
"""
import asyncio
import json
import logging
import os
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_outbox import module  # noqa: E402 — nạp adapter.py với gateway giả
from features import group_monitor as gs_mod  # noqa: E402 — cùng module adapter nạp

ROOT = Path(__file__).resolve().parents[1]
SX = "8000000000000000314"        # nhóm CÓ route (nhóm mẫu: luật has_text → trả lời)
CHI = "770000000000000001"        # nhóm chỉ giám sát (không route)
MOI = "770000000000000002"        # nhóm tài khoản vừa được thêm vào
R2 = "770000000000000003"         # route không ghi profile
TIEN_TO = "Zalo-user: giám sát:"
dem = {"pass": 0, "fail": 0}
THU_TU = []   # thứ tự "stop" (sidecar giả) / "dong" (GiamSat giả) — đồng hồ Windows thô 15,6 ms, không so được bằng giờ


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class BatLog(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append((record.levelno, record.getMessage()))

    def chu(self):
        return "\n".join(m for _, m in self.records)


class bat_log:
    """Bắt log của adapter + giam_sat trong khối with."""

    def __enter__(self):
        self.h = BatLog()
        self._cu = []
        for lg in (module.logger, gs_mod.logger):
            self._cu.append((lg, lg.level))
            lg.addHandler(self.h)
            lg.setLevel(logging.DEBUG)
        return self.h

    def __exit__(self, *a):
        for lg, lv in self._cu:
            lg.removeHandler(self.h)
            lg.setLevel(lv)


class FakeGroupMonitor:
    """GiamSat giả: ghi lại lời gọi; ``chi`` = tập chỉ giám sát."""

    def __init__(self, chi=(), nem=False, chan_nem=False, den_han=False, cho=None, quet_treo=False, dong_cho=None):
        self.chi, self.nem, self.chan_nem = set(chi), nem, chan_nem
        self.den_han, self.cho, self.quet_treo = den_han, cho, quet_treo   # quet_treo "li" = lượt quét treo VÀ phớt lệnh huỷ 10 giây
        self.dong_cho = dong_cho   # threading.Event: dong() chặn tới khi được thả (hàng ghi chạy lâu)
        self.tin, self.su_kien, self.quet_goi, self.tick_luong, self.dong_luong, self.dong_goi = [], [], [], [], [], []

    def receive_message(self, m):
        if self.nem:
            raise RuntimeError("sổ giám sát hỏng")
        self.tin.append(dict(m))

    def receive_event(self, ev):
        self.su_kien.append(dict(ev))

    def blocks_send(self, chat_id):
        if self.chan_nem:
            raise RuntimeError("tập hỏng")
        return str(chat_id) in self.chi

    def tick(self, now_s):
        self.tick_luong.append(threading.current_thread().name)

    def update_routes(self, routes):
        self.__dict__.setdefault("routes_goi", []).append(routes)

    def scan_due(self, now_s):
        return self.den_han

    def pending_scan_groups(self, now_s):
        return self.cho

    async def scan(self, call, self_id, only=None):
        self.quet_goi.append((self_id, only))
        if self.quet_treo == "li":
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await asyncio.sleep(10)   # bệnh: phớt lệnh huỷ — disconnect không được chờ lượt quét
        elif self.quet_treo:
            await asyncio.Event().wait()
        return {"so_nhom": 0, "moi": 0, "roi": 0, "loi": 0}

    def close(self, timeout=10.0):
        self.dong_luong.append(threading.current_thread().name)
        self.dong_goi.append((timeout, time.monotonic()))
        THU_TU.append("dong")
        if self.dong_cho is not None:
            self.dong_cho.wait(30)


class Capture:
    def __init__(self):
        self.messages = []

    def submit(self, m):
        self.messages.append(dict(m))
        return True

    async def close(self):
        pass


def nhom_zalo(ten, so):
    return {"ten": ten, "so_thanh_vien": so, "nguoi_lap": "1", "quan_tri": [], "thanh_vien": [str(100 + i) for i in range(so)]}


class Sidecar:
    """Sidecar giả: event_queue + request ghi lại (payload, timeout). ``nhom`` trả lời bốn lệnh đọc; ``treo`` = lệnh đọc không bao giờ
    trả lời (bỏ qua timeout — mô phỏng một lệnh treo)."""

    def __init__(self, nhom=None, treo=False):
        self.event_queue = asyncio.Queue()
        self.calls, self.nhom, self.treo = [], dict(nhom or {}), treo

    def alive(self):
        return True

    async def request(self, payload, timeout=120.0):
        self.calls.append((dict(payload), timeout))
        op = payload.get("op")
        if op in ("list_groups", "group_info_batch", "group_members", "pending_members") and self.treo:
            await asyncio.Event().wait()
        if op == "list_groups":
            return {"ok": True, "ids": list(self.nhom)}
        if op == "group_info_batch":
            return {"ok": True, "groups": {i: self.nhom[i] for i in payload["ids"] if i in self.nhom}}
        if op == "group_members":
            return {"ok": True, "profiles": {u: {"ten": f"Người {u}"} for u in payload["ids"]}}
        if op == "pending_members":
            return {"ok": True, "users": []}
        return {"ok": True, "msg_id": "m-1"}

    async def stop(self):
        self.stop_luc = time.monotonic()
        THU_TU.append("stop")
        if getattr(self, "stop_ngu", 0):
            await asyncio.sleep(self.stop_ngu)
            THU_TU.append("stop-xong")

    def ops(self, op=None):
        return [p for p, _ in self.calls if op is None or p.get("op") == op]


def mo(giam_sat="khong", sidecar=None):
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids, a._direct_chat_ids = {SX}, set()
    a._privileged_direct_chat_ids = set()
    a._running = True
    a._outbound_allowed = module.ContextVar("giam_sat_adapter", default=None)
    a.allow_all, a.allowed_users, a.self_listen, a._self_id = True, set(), False, "999"
    a._group_context, a._group_context_overrides = "shared", {}
    a._ingress_policy = module.IngressPolicy.from_path(str(ROOT / "tests" / "fixtures" / "chinh-sach.mau.json"))
    a._media_capture = Capture()
    a._sidecar = sidecar or Sidecar()
    a.build_source = lambda **kw: types.SimpleNamespace(**kw)
    a.log_rows = []
    a._chat_log_submit = lambda m: a.log_rows.append(m.get("message_id"))
    a.events = []
    if giam_sat != "khong":   # "khong" = như mọi test cũ: thuộc tính _giam_sat không có
        a._group_monitor = giam_sat

    async def handle_message(event):
        a.events.append(event)
    a.handle_message = handle_message
    return a


def tin(chat, mid, text="hôm nay được bao nhiêu bộ?", **them):
    m = {"chat_id": chat, "chat_type": "group", "group_name": "Nhóm", "sender_id": "123", "sender_name": "Tổ trưởng", "message_id": mid,
         "msg_type": "webchat", "text": text, "media": [], "is_self": False, "was_mentioned": False, "implicit_mention": False,
         "quote": None, "ts": int(time.time() * 1000)}
    m.update(them)
    return m


async def chay_vong(a, *objs, cho_su_kien=0, han=3.0):
    """Đẩy sự kiện sidecar vào _event_loop thật; chờ hàng sự kiện rỗng (+ chờ tới khi có ``cho_su_kien`` lượt LLM), rồi dừng."""
    for o in objs:
        a._sidecar.event_queue.put_nowait(o)
    t = asyncio.create_task(a._event_loop())
    het = time.monotonic() + han
    while time.monotonic() < het and (not a._sidecar.event_queue.empty() or len(a.events) < cho_su_kien):
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    a._running = False
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    await module.ZaloUserAdapter._stop_inbound_workers(a)


async def nhip(a):
    """Một nhịp của vòng giám sát, chờ cả lượt quét nó mở (vòng thật không chờ — lượt quét chạy ở tác vụ riêng)."""
    t = await a._group_monitor_tick_once()
    if t is not None:
        await t


class MoiTruongTep:
    """Thư mục tạm: giam-sat.json (ZALO_GIAM_SAT_FILE) + nhom-quet.json + config.yaml của Hermes (PLUGIN_DIR giả = <tạm>/plugins/zalo-user,
    nên PLUGIN_DIR.parent.parent/config.yaml = <tạm>/config.yaml)."""

    def __init__(self, nhom=None, routes=None, cau_hinh=True):
        self.nhom = nhom if nhom is not None else {CHI: 5, SX: 5, R2: 5}
        self.routes = routes if routes is not None else [{"platform": "zalo-user", "chat_id": SX, "profile": "tro-ly-bon"},
                                                         {"platform": "zalo-user", "chat_id": R2}]
        self.cau_hinh = cau_hinh

    def __enter__(self):
        self._td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        d = Path(self._td.name)
        self.d, self.thu, self.tep = d, d / "du-lieu", d / "giam-sat.json"
        self._env = os.environ.get(gs_mod.CONFIG_ENV)
        os.environ[gs_mod.CONFIG_ENV] = str(self.tep)
        self._plugin_dir = module.PLUGIN_DIR
        (d / "plugins" / "zalo-user").mkdir(parents=True)
        module.PLUGIN_DIR = d / "plugins" / "zalo-user"
        if self.cau_hinh:
            self.tep.write_text(json.dumps({"phien_ban": 1, "mac_dinh": "bat", "thu_muc": str(self.thu), "so_thanh_vien_toi_thieu": 3}),
                                encoding="utf-8")
            gs_mod.write_scanned_groups(str(self.thu), {g: {"id": g, "ten": f"Nhóm {g}", "so_thanh_vien": n, "roi_nhom": False, "lan_dau": 1,
                                                     "lan_cuoi": 1, "ten_cu": []} for g, n in self.nhom.items()})
        if self.routes is not False:
            self.ghi_config({"gateway": {"profile_routes": self.routes}})
        return self

    def ghi_config(self, raw):
        import yaml
        p = self.d / "config.yaml"
        p.write_text(yaml.safe_dump(raw) if not isinstance(raw, str) else raw, encoding="utf-8")
        st = p.stat()   # mtime khác lần trước (bộ nhớ đệm theo chữ ký tệp)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 7_000_000_000))

    def __exit__(self, *a):
        module.PLUGIN_DIR = self._plugin_dir
        if self._env is None:
            os.environ.pop(gs_mod.CONFIG_ENV, None)
        else:
            os.environ[gs_mod.CONFIG_ENV] = self._env
        self._td.cleanup()


# ---------------------------------------------------------------------------------------------------------------------- ca 1–4, 8, 9


async def ca_1_nhom_chi_giam_sat():
    g = FakeGroupMonitor(chi={CHI})
    a = mo(g)
    a._media_batch = types.SimpleNamespace(co_nhom=lambda c: True)   # gom ảnh bật cho MỌI nhóm: nhóm chỉ giám sát vẫn không được giao
    await chay_vong(a, {"event": "message", "message": tin(CHI, "c1")})
    ok([m["message_id"] for m in g.tin] == ["c1"], f"1: tin nhóm chỉ giám sát qua _event_loop → nhan_tin đúng 1 lần ({len(g.tin)})")
    ok(a.events == [] and a.log_rows == [], f"1: không handle_message, không _chat_log_submit ({len(a.events)}, {a.log_rows})")
    ok(not a.__dict__.get("_inbound_workers") and not a.__dict__.get("_inbound_queues"), "1: không sinh hàng đợi / worker")
    ok(a._media_capture.messages == [] and not a.__dict__.get("_media_batch_jobs"), "1: không chụp media, không giao media_batch")
    ok(a._sidecar.calls == [], f"1: không lệnh nào tới sidecar (không gõ, không hỏi tên nhóm) ({a._sidecar.ops()})")


async def ca_2_nhom_co_route(g, nhan=None, nhan_ca="2"):
    a = mo(g)
    await chay_vong(a, {"event": "message", "message": tin(SX, "r1")}, cho_su_kien=1)
    if nhan is not None:
        ok(nhan(g) == 1, f"{nhan_ca}: tin nhóm CÓ route → nhan_tin 1 lần ({nhan(g)})")
    ok(len(a.events) == 1 and a.log_rows == ["r1"], f"{nhan_ca}: đường cũ chạy y nguyên: handle_message 1, _chat_log_submit 1 "
                                                     f"({len(a.events)}, {a.log_rows})")
    ok([m["message_id"] for m in a._media_capture.messages] == ["r1"], f"{nhan_ca}: media capture của nhóm có route vẫn chạy")


async def ca_3_lay_bu():
    g = FakeGroupMonitor(chi={CHI})
    a = mo(g)
    goi = {"di": [], "re": []}
    a._dispatch_inbound = lambda m: goi["di"].append(m["message_id"])
    a._recovered_inbound = lambda m: goi["re"].append(m["message_id"])
    await chay_vong(a, {"event": "message", "message": tin(CHI, "b1", recovered=True)})
    ok([m["message_id"] for m in g.tin] == ["b1"], "3: tin lấy bù của nhóm chỉ giám sát → nhan_tin 1 lần")
    ok(goi == {"di": [], "re": []}, f"3: không _dispatch_inbound, không _recovered_inbound ({goi})")

    # tin lấy bù của nhóm CÓ route qua _recovered_inbound thật → _dispatch_inbound: nhan_tin vẫn đúng 1 lần (móc chỉ ở _event_loop)
    g = FakeGroupMonitor(chi={CHI})
    a = mo(g)
    a._chat_log_for = lambda chat, kind=None: types.SimpleNamespace(existing_ids=lambda ids: set())
    await chay_vong(a, {"event": "message", "message": tin(SX, "b2", recovered=True)}, cho_su_kien=1)
    ok(len(g.tin) == 1 and len(a.events) == 1, f"3: lấy bù nhóm có route → nhan_tin 1 lần (không đếm đôi), đường cũ chạy ({len(g.tin)}, "
                                               f"{len(a.events)})")
    pool = a.__dict__.pop("_chat_log_pool", None)
    if pool is not None:
        pool.shutdown(wait=False)


async def ca_4_su_kien_nhom():
    g = FakeGroupMonitor()
    a = mo(g)
    ev = {"loai": "join", "act": "join", "group_id": MOI, "group_name": "Mới", "nguoi_lam": "5", "nguoi_bi": [{"id": "999", "ten": "trợ lý"}],
          "la_minh": True, "so_cho_duyet": None, "ts": 1763200000000}
    await chay_vong(a, {"event": "group_event", "group_event": ev}, {"event": "group_event"})
    ok(len(g.su_kien) == 1 and g.su_kien[0].get("group_id") == MOI, f"4: group_event → nhan_su_kien 1 lần với khối sự kiện bên trong "
                                                                  f"({g.su_kien})")

    # GiamSat THẬT: quét toàn bộ lần đầu, rồi sự kiện tài khoản được thêm vào nhóm mới → lượt sau quet(chi=[nhóm mới]), không list_groups
    with MoiTruongTep(nhom={CHI: 5}, routes=[{"platform": "zalo-user", "chat_id": SX, "profile": "tro-ly-bon"}]):
        sc = Sidecar(nhom={CHI: nhom_zalo("Chỉ", 5)})
        that = gs_mod.GroupMonitor({SX: "tro-ly-bon"})
        that._pool.submit(that._load).result(timeout=10)
        a = mo(that, sc)
        try:
            await nhip(a)
            ok(len(sc.ops("list_groups")) == 1, f"4: lượt đầu quét toàn bộ (list_groups {len(sc.ops('list_groups'))})")
            sc.nhom[MOI] = nhom_zalo("Mới", 7)
            a._running = True
            await chay_vong(a, {"event": "group_event", "group_event": ev})
            that.wait_idle()
            a._running = True
            truoc = len(sc.calls)
            await nhip(a)
            moi = [p for p, _ in sc.calls[truoc:]]
            ok([p.get("ids") for p in moi if p.get("op") == "group_info_batch"] == [[MOI]] and not any(p["op"] == "list_groups" for p in moi),
               f"4: la_minh + nhóm mới → quet(chi=[{MOI}]) — chỉ đọc nhóm đó, không list_groups ({[p['op'] for p in moi]})")
            ok(all(t == module.GROUP_INFO_TIMEOUT_S for p, t in sc.calls if p["op"] in ("list_groups", "group_info_batch", "group_members",
                                                                                         "pending_members")),
               "3*: mọi lệnh đọc của lượt quét đi qua sidecar.request(timeout=GROUP_INFO_TIMEOUT_S)")
            ok(MOI in that.sets()[0], "4: nhóm mới vào tập giám sát sau lượt quét một phần")
        finally:
            that.close()


async def ca_8_khong_cau_hinh():
    with MoiTruongTep(cau_hinh=False, routes=False):   # không giam-sat.json, không config.yaml
        await ca_2_nhom_co_route(None, nhan_ca="8")
        a = mo(None)
        r = await a.send(CHI, "chào")
        ok(r.success and a._sidecar.ops("send"), "8: _giam_sat None, không cấu hình → gửi vào nhóm bất kỳ như cũ (không chặn)")
        b = mo()   # thuộc tính _giam_sat không có (adapter dựng như test cũ)
        r = await b.send(SX, "chào")
        ok(r.success and b._sidecar.ops("send"), "8: adapter không có thuộc tính _giam_sat → gửi như cũ")


async def ca_9_nhan_tin_nem_loi():
    g = FakeGroupMonitor(nem=True)
    with bat_log() as log:
        a = mo(g)
        await chay_vong(a, {"event": "message", "message": tin(SX, "e1")}, {"event": "message", "message": tin(SX, "e2")}, cho_su_kien=2)
    ok(len(a.events) == 2 and a.log_rows == ["e1", "e2"], f"9: nhan_tin ném lỗi → đường route vẫn chạy ({len(a.events)}, {a.log_rows})")
    ok(TIEN_TO in log.chu(), "9: log có dòng 'Zalo-user: giám sát:'")
    ok("chat capture failed" not in log.chu() and "error dispatching message" not in log.chu(),
       "9: KHÔNG có 'chat capture failed' (bộ đối soát C8) và không 'error dispatching message'")


# ---------------------------------------------------------------------------------------------------------------------- ca 5–7: chặn gửi


async def ca_5_7_chan_gui():
    tmp = Path(tempfile.mkdtemp())
    pdf = tmp / "bao-cao.pdf"
    pdf.write_bytes(b"%PDF-1.4 x")
    g = FakeGroupMonitor(chi={CHI})
    a = mo(g)
    with bat_log() as log:
        r = await a.send(CHI, "chào nhóm")
        ok(not r.success and str(r.error).startswith("BLOCKED_BY_GIAM_SAT"), f"5: send tới nhóm chỉ giám sát → lỗi BLOCKED_BY_GIAM_SAT ({r})")
        ok(getattr(r, "retryable", None) is False, "5: lỗi chặn không thử lại (retryable False)")
        r = await a._send_local_attachment(CHI, str(pdf), "báo cáo")
        ok(not r.success and str(r.error).startswith("BLOCKED_BY_GIAM_SAT"), "5: _send_local_attachment tới nhóm chỉ giám sát → BLOCKED")
        r = await a.send_document(CHI, str(pdf), "báo cáo")
        ok(not r.success and str(r.error).startswith("BLOCKED_BY_GIAM_SAT"), "5: send_document (qua _send_local_attachment) → BLOCKED")
        ok(a._sidecar.calls == [], f"5: sidecar.request KHÔNG được gọi ({a._sidecar.ops()})")
        ok(not a.__dict__.get("_attach_blocked"), "5: chặn gửi tệp không ghi chú phiên (nhóm chỉ giám sát không có phiên)")
        r = await a.send_typing(CHI)
        ok(r is None and a._sidecar.calls == [], "6: send_typing tới nhóm chỉ giám sát → None, sidecar không được gọi")
        ok(CHI not in a.__dict__.get("_typing_last_sent", {}), "6: lần gõ bị chặn không tốn ngân sách gõ (chặn trước _typing_admit)")
        phieu = tmp / "p1.working"
        phieu.write_text(json.dumps({"chat_id": CHI, "message": "x"}), encoding="utf-8")
        d = await a._outbox_send(phieu)
        ok(d.get("ok") is False and str(d.get("error", "")).startswith("BLOCKED_BY_GIAM_SAT") and d.get("via") == "gateway",
           f"7: _outbox_send phiếu tới nhóm chỉ giám sát → {{ok: False, error: BLOCKED_BY_GIAM_SAT…, via: gateway}} ({d})")
        ok(a._sidecar.calls == [], "7: hộp gửi không gọi sidecar")
    chan_log = [m for _, m in log.records if "chặn gửi vào nhóm chỉ giám sát" in m]
    ok(chan_log and all(m.startswith(TIEN_TO) for m in chan_log), "5: log chặn mở đầu 'Zalo-user: giám sát: chặn gửi vào nhóm chỉ giám sát'")
    r = await a.send(SX, "chào")
    ok(r.success and len(a._sidecar.ops("send")) == 1, "5: nhóm có route vẫn gửi được")
    await a.send_typing(SX)
    await asyncio.sleep(0.05)
    ok(len(a._sidecar.ops("typing")) == 1, "6: gõ vào nhóm có route vẫn đi")


# ---------------------------------------------------------------------------------------------------------------------- mục 1: tiến trình một lần


class SidecarProcGia:
    tao = []

    def __init__(self):
        SidecarProcGia.tao.append(self)
        self.calls = []

    async def start(self):
        self.calls.append("start")

    async def request(self, payload, timeout=120.0):
        self.calls.append(payload.get("op"))
        return {"ok": True, "msg_id": "m-9"}

    async def stop(self):
        self.calls.append("stop")


async def muc_1_mot_lan():
    with MoiTruongTep() as mt:
        r = module._configured_route_profiles()
        ok(r == {SX: "tro-ly-bon", R2: ""}, f"1: _configured_route_profiles → {{chat_id: profile}}; route không ghi profile → '' ({r})")
        ok(set(r) == set(module._configured_route_chats()), "1: khoá của _configured_route_profiles = _configured_route_chats (nhóm có route "
                                                            "không bao giờ bị coi là chỉ giám sát)")
        a = mo()   # không có GiamSat (tiến trình gửi một lần / chưa connect)
        r = await a.send(CHI, "x")
        ok(not r.success and str(r.error).startswith("BLOCKED_BY_GIAM_SAT") and a._sidecar.calls == [],
           "1: không GiamSat → chan_gui_tu_tep(route của config.yaml) chặn nhóm chỉ giám sát, không gọi sidecar")
        for chat in (SX, R2):
            r = await a.send(chat, "x")
            ok(r.success, f"1: không GiamSat → nhóm có route ({chat[-1]}) vẫn gửi được")
        r = await a.send_typing(CHI)
        ok(len(a._sidecar.ops("typing")) == 0, "1: không GiamSat → gõ vào nhóm chỉ giám sát bị chặn")

        cred = mt.d / "credentials.json"
        cred.write_text("{}", encoding="utf-8")
        cu = (module.CRED_PATH, module._SidecarProc)
        module.CRED_PATH, module._SidecarProc = cred, SidecarProcGia
        SidecarProcGia.tao = []
        try:
            d = await module._standalone_send(types.SimpleNamespace(extra={}), CHI, "tin cron")
            ok(str(d.get("error", "")).startswith("BLOCKED_BY_GIAM_SAT") and SidecarProcGia.tao == [],
               f"1: _standalone_send tới nhóm chỉ giám sát → BLOCKED, KHÔNG dựng sidecar ({d}, {len(SidecarProcGia.tao)})")
            d = await module._standalone_send(types.SimpleNamespace(extra={}), SX, "tin cron")
            ok(d.get("success") and SidecarProcGia.tao and "send" in SidecarProcGia.tao[0].calls,
               f"1: _standalone_send tới nhóm có route → gửi như cũ ({d})")
        finally:
            module.CRED_PATH, module._SidecarProc = cu

        # nạp route theo chữ ký tệp: không đổi tệp thì không đọc lại; tệp hỏng / thiếu → None (không xác định được → không chặn)
        import yaml
        dem_doc = []
        that = yaml.safe_load

        def dem(*x, **k):
            dem_doc.append(1)
            return that(*x, **k)
        yaml.safe_load = dem
        try:
            module._configured_route_profiles()
            module._configured_route_profiles()
            ok(dem_doc == [], f"1: gọi lại khi config.yaml không đổi → không đọc lại (đọc {len(dem_doc)} lần)")
        finally:
            yaml.safe_load = that
        with bat_log() as log:
            mt.ghi_config("gateway:\n  profile_routes: [\n")
            ok(module._configured_route_profiles() is None, "1: config.yaml hỏng → None (không phải {} — {} sẽ chặn cả nhóm có route)")
            r = await a.send(CHI, "x")
            ok(r.success, "1: không xác định được route → KHÔNG chặn (lớp sidecar vẫn chặn)")
            (mt.d / "config.yaml").unlink()
            ok(module._configured_route_profiles() is None, "1: config.yaml thiếu → None")
            r = await a.send(CHI, "x")
            ok(r.success, "1: config.yaml thiếu → không chặn")
        ok(not [m for lv, m in log.records if lv >= logging.ERROR], "1: route hỏng / thiếu không sinh log ERROR (test tải đếm ERROR)")
        mt.ghi_config({"gateway": {"profile_routes": mt.routes}})
        ok(module._configured_route_profiles() == {SX: "tro-ly-bon", R2: ""}, "1: config.yaml trở lại → nạp lại")


async def muc_1_helper_nem_loi():
    with MoiTruongTep():
        with bat_log() as log:
            a = mo(FakeGroupMonitor(chan_nem=True))
            r = await a.send(CHI, "x")
            ok(not r.success and str(r.error).startswith("BLOCKED_BY_GIAM_SAT") and a._sidecar.calls == [],
               "1: chan_gui ném lỗi mà tệp vẫn xác định được nhóm chỉ giám sát → vẫn CHẶN (an toàn)")
            r = await a.send(SX, "x")
            ok(r.success, "1: chan_gui ném lỗi → nhóm có route vẫn gửi được")
        ok(TIEN_TO in log.chu(), "1: lỗi cổng chặn ghi log 'Zalo-user: giám sát:'")
    with MoiTruongTep(cau_hinh=False):
        a = mo(FakeGroupMonitor(chan_nem=True))
        r = await a.send(CHI, "x")
        ok(r.success and a._sidecar.ops("send"), "1: chan_gui ném lỗi và không xác định được (không cấu hình) → cho gửi")


# ---------------------------------------------------------------------------------------------------------------------- mục 2–4: lịch quét, vòng


async def muc_2_lich_quet():
    for sid in (None, ""):
        g = FakeGroupMonitor(den_han=True)
        a = mo(g)
        a._self_id = sid
        await nhip(a)
        ok(g.quet_goi == [], f"2: chưa biết self_id ({sid!r}) → không quét (la_pho / la_truong không bị ghi đè)")
    g = FakeGroupMonitor(den_han=True)
    a = mo(g)
    a._self_id = 999   # kiểu số vẫn chuyển thành chuỗi
    await nhip(a)
    ok(g.quet_goi == [("999", None)], f"2: đến hạn, đã biết self_id → quet(goi, '999', chi=None) ({g.quet_goi})")
    ok(g.tick_luong and g.tick_luong[0] != threading.current_thread().name, f"4: tick chạy ngoài vòng sự kiện ({g.tick_luong})")
    g = FakeGroupMonitor(den_han=True, cho=[MOI])
    a = mo(g)
    await nhip(a)
    ok(g.quet_goi == [("999", [MOI])], f"2: có nhóm hẹn → quet(chi=[nhóm]) ({g.quet_goi})")
    g = FakeGroupMonitor(den_han=False)
    a = mo(g)
    await chay_vong(a, {"event": "listener_connected"}, {"event": "reconnected", "attempt": 1}, {"event": "listener_connected"})
    a._running = True
    await nhip(a)
    ok(g.quet_goi == [], "2: nối lại listener (chưa đến hạn) → KHÔNG ép quét toàn bộ")
    g = FakeGroupMonitor(den_han=True)
    a = mo(g)
    a._running = False
    await nhip(a)
    ok(g.quet_goi == [], "2: adapter đã dừng → không quét")


async def muc_3_quet_treo():
    with MoiTruongTep(nhom={CHI: 5}):
        sc = Sidecar(nhom={CHI: nhom_zalo("Chỉ", 5)}, treo=True)
        that = gs_mod.GroupMonitor({SX: "tro-ly-bon"})
        that._pool.submit(that._load).result(timeout=10)
        a = mo(that, sc)
        cu = module.GROUP_MONITOR_SCAN_MAX_S
        module.GROUP_MONITOR_SCAN_MAX_S = 0.3
        try:
            with bat_log() as log:
                t0 = time.monotonic()
                try:
                    await asyncio.wait_for(nhip(a), timeout=5)
                    xong = True
                except asyncio.TimeoutError:
                    xong = False
                tre = time.monotonic() - t0
            ok(xong and tre < 3, f"3: lệnh đọc treo → lượt quét bị chặn trần GIAM_SAT_QUET_TOI_DA_S ({tre:.2f} giây)")
            ok(any(lv >= logging.WARNING and m.startswith(TIEN_TO) for lv, m in log.records), "3: hết trần → WARNING 'Zalo-user: giám sát:'")
            ok(that.scan_due(time.time()) is True, "3: sau khi huỷ, GiamSat không kẹt 'đang quét' — nhịp sau thử lại")
            sc.treo = False
            await nhip(a)
            ok(len(sc.ops("list_groups")) == 2 and CHI in that.sets()[1], "3: nhịp sau quét lại được và xong")
        finally:
            module.GROUP_MONITOR_SCAN_MAX_S = cu
            that.close()


async def muc_4_tick_trong_luc_quet():
    """Lượt quét chạy ở tác vụ riêng: tick vẫn đều trong lúc quét (lượt đầu nhiều phút), không mở lượt chồng; disconnect huỷ cả lượt quét."""
    g = FakeGroupMonitor(den_han=True, quet_treo=True)
    a = mo(g)
    vong = asyncio.create_task(a._group_monitor_loop(0.02))
    await asyncio.sleep(0.25)
    ok(len(g.quet_goi) == 1, f"4: lượt quét đang chạy → không mở lượt chồng ({len(g.quet_goi)} lượt)")
    ok(len(g.tick_luong) >= 4, f"4: tick vẫn chạy đều trong lúc lượt quét đang chạy ({len(g.tick_luong)} tick / 0,25 giây, tick 0,02)")
    a._group_monitor_task = vong
    quet = a.__dict__.get("_group_monitor_scan_task")
    a._group_monitor_cancel()
    await asyncio.sleep(0.05)
    ok(vong.done() and quet is not None and quet.done(), "4: _giam_sat_huy huỷ cả vòng lẫn lượt quét đang chạy (không chờ)")


async def muc_4_vong_doi():
    tao = []

    class GiamSatLop:
        @staticmethod
        def from_environment(routes):
            g = FakeGroupMonitor()
            tao.append((dict(routes), threading.current_thread().name, g))
            return g

    cu = module.GroupMonitor
    module.GroupMonitor = GiamSatLop
    try:
        with MoiTruongTep():
            a = mo(None)
            a._group_chat_ids = {SX, "770000000000000009"}
            await a._group_monitor_start(tick_s=0.02)
            ok(len(tao) == 1 and tao[0][1] != threading.current_thread().name, "4: from_environment chạy ngoài vòng sự kiện")
            ok(tao[0][0] == {SX: "tro-ly-bon", R2: "", "770000000000000009": ""},
               f"4: route cho GiamSat = profile_routes + nhóm adapter đang route ({tao[0][0]})")
            g = tao[0][2]
            ok(a._group_monitor is g and a._group_monitor_task is not None, "4: connect gắn _group_monitor + _group_monitor_task")
            await asyncio.sleep(0.15)
            ok(len(g.tick_luong) >= 2, f"4: vòng giám sát tick đều ({len(g.tick_luong)} lần / 0,15 giây với tick 0,02)")
            await a._group_monitor_start(tick_s=0.02)
            ok(len(tao) == 1, "4: connect lần hai (nối lại) dùng lại GiamSat đang có — không thêm luồng ghi thứ hai")
            task = a._group_monitor_task
            a._mark_disconnected = lambda: None
            a._dispatch_task = a._stderr_task = None
            await asyncio.wait_for(a.disconnect(), timeout=10)
            for _ in range(100):
                if g.dong_luong and task.done():
                    break
                await asyncio.sleep(0.01)
            ok(task.done(), "4: disconnect huỷ vòng giám sát")
            ok(g.dong_luong and g.dong_luong[0] != threading.current_thread().name, "4: disconnect gọi dong() ngoài vòng sự kiện")
            ok(a.__dict__.get("_group_monitor") is None and a.__dict__.get("_group_monitor_task") is None, "4: disconnect gỡ _giam_sat")

            def hong(routes):
                raise RuntimeError("không dựng được")
            GiamSatLop.from_environment = staticmethod(hong)
            b = mo(None)
            with bat_log() as log:
                await b._group_monitor_start(tick_s=0.02)
                await asyncio.sleep(0.1)
            ok(b._group_monitor is None and TIEN_TO in log.chu(), "4: dựng GiamSat lỗi → chạy không giám sát, chỉ cảnh báo (connect không hỏng)")
            b._group_monitor_cancel()
    finally:
        module.GroupMonitor = cu


# ---------------------------------------------------------------------------------------------------------------------- vòng sửa 1


def a_ngat(a):
    a._mark_disconnected = lambda: None
    a._dispatch_task = a._stderr_task = None
    return a


async def sua_1_disconnect_trong_han():
    """Important 1: Hermes huỷ disconnect() sau 5 giây (_ADAPTER_DISCONNECT_TIMEOUT_SECS_DEFAULT). Phần giám sát không được chờ lâu, và
    sidecar.stop() không được phụ thuộc vào việc đóng sổ — dong() ngủ 10 giây, lượt quét phớt lệnh huỷ: sidecar.stop vẫn tới < 1 giây."""
    tha = threading.Event()
    THU_TU.clear()
    g = FakeGroupMonitor(den_han=True, quet_treo="li", dong_cho=tha)
    a = a_ngat(mo(g))
    a._sidecar.stop_ngu = 0.2   # stop() kéo dài 0,2 giây: đóng sổ phải chờ stop() XONG — không đua với luồng nền của dong()
    vong = asyncio.create_task(a._group_monitor_loop(0.02))
    a._group_monitor_task = vong
    await asyncio.sleep(0.1)
    quet = a.__dict__.get("_group_monitor_scan_task")
    t0 = time.monotonic()
    try:
        await asyncio.wait_for(a.disconnect(), timeout=20)
        xong = time.monotonic() - t0
        stop = getattr(a._sidecar, "stop_luc", None)
        ok(stop is not None and stop - t0 < 1.0, f"sửa 1: sidecar.stop() tới sau {(stop or t0 + 99) - t0:.2f} giây (< 1) dù dong() ngủ 10 giây "
                                                 f"và lượt quét phớt lệnh huỷ")
        ok(xong < 1.5, f"sửa 1: disconnect() xong sau {xong:.2f} giây (< 1,5 — trong hạn 5 giây của Hermes)")
        for _ in range(100):
            if g.dong_goi:
                break
            await asyncio.sleep(0.01)
        ok(g.dong_goi and g.dong_goi[0][0] <= 1.0, f"sửa 1: dong() vẫn được gọi (ở nền), có trần ≤ 1 giây ({g.dong_goi[:1]})")
        ok(THU_TU[:3] == ["stop", "stop-xong", "dong"], f"sửa 1: đóng sổ đứng SAU khi sidecar.stop() xong ({THU_TU})")
        ok(g.dong_luong and g.dong_luong[0] != threading.current_thread().name, "sửa 1: dong() chạy ngoài vòng sự kiện")
        await asyncio.sleep(0.05)
        ok(vong.done(), "sửa 1: vòng giám sát đã huỷ")
    finally:
        tha.set()
        for t in (vong, quet):
            if t is not None and not t.done():
                t.cancel()
        await asyncio.gather(*[t for t in (vong, quet) if t is not None], return_exceptions=True)


async def sua_1_disconnect_bi_huy():
    """disconnect() bị Hermes huỷ giữa sidecar.stop() → GiamSat vẫn được đóng (finally), sidecar.stop đã chạy."""
    THU_TU.clear()
    g = FakeGroupMonitor()
    a = a_ngat(mo(g))
    a._sidecar.stop_ngu = 5
    t = asyncio.create_task(a.disconnect())
    await asyncio.sleep(0.3)
    ok(not g.dong_goi, f"sửa 1: sidecar.stop() còn đang chạy (0,3 giây / 5) → CHƯA đóng sổ ({g.dong_goi})")
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    for _ in range(100):
        if g.dong_goi:
            break
        await asyncio.sleep(0.01)
    stop = getattr(a._sidecar, "stop_luc", None)
    ok(stop is not None, "sửa 1: sidecar.stop() đã chạy (phần giám sát không chặn đường tới nó)")
    ok(THU_TU == ["stop", "dong"], f"sửa 1: disconnect bị huỷ giữa sidecar.stop → GiamSat vẫn được đóng, sau sidecar.stop ({THU_TU})")


async def sua_r15_route_chua_doc_duoc():
    """R15: route không đọc được lúc connect → KHÔNG dựng GiamSat với profile rỗng (loai_tru_profile không loại được nhóm của profile ngoài
    phạm vi → tin nhóm gia đình / khách lọt vào sổ tới lần restart sau). WARNING, thử lại theo nhịp (không vòng xoay); cổng chặn gửi trong lúc
    chờ = xét theo tệp. config.yaml đọc được → dựng ở nhịp sau với profile đúng."""
    tao = []

    class GiamSatLop:
        @staticmethod
        def from_environment(routes):
            g = FakeGroupMonitor()
            tao.append((dict(routes), g))
            return g

    cu, cu_route = module.GroupMonitor, module._configured_route_profiles
    lan = []

    def dem_route():
        lan.append(1)
        return cu_route()
    module.GroupMonitor, module._configured_route_profiles = GiamSatLop, dem_route
    a = None
    try:
        with MoiTruongTep(routes=False) as mt:   # chưa có config.yaml
            a = mo(None)
            with bat_log() as log:
                await a._group_monitor_start(tick_s=0.05)
                await asyncio.sleep(0.4)
                so_lan = len(lan)
                r = await a.send(CHI, "x")
            ok(tao == [], f"R15: route không đọc được lúc connect → KHÔNG dựng GiamSat ({[t[0] for t in tao]})")
            canh = [m for lv, m in log.records if lv >= logging.WARNING and m.startswith(TIEN_TO) and "route" in m]
            ok(len(canh) == 1, f"R15: WARNING 'Zalo-user: giám sát: … route …' đúng một dòng dù thử lại nhiều lần ({len(canh)})")
            ok(2 <= so_lan <= 12, f"R15: thử lại theo nhịp tick (0,05 giây / 0,4 giây → {so_lan} lần), không vòng xoay")
            ok(a.__dict__.get("_group_monitor") is None and r.success, "R15: trong lúc chờ: không GiamSat, cổng chặn gửi xét theo tệp như cũ")
            mt.ghi_config({"gateway": {"profile_routes": [{"platform": "zalo-user", "chat_id": SX, "profile": "tro-ly-bon"},
                                                          {"platform": "zalo-user", "chat_id": R2}]}})
            for _ in range(60):
                if tao:
                    break
                await asyncio.sleep(0.02)
            ok(len(tao) == 1 and tao[0][0] == {SX: "tro-ly-bon", R2: ""},
               f"R15: config.yaml đọc được → nhịp sau dựng GiamSat với profile đúng ({tao[0][0] if tao else None})")
            ok(a.__dict__.get("_group_monitor") is (tao[0][1] if tao else object()), "R15: GiamSat vừa dựng được gắn vào adapter")
            await asyncio.sleep(0.15)
            ok(len(tao) == 1 and len(tao[0][1].tick_luong) >= 1, "R15: dựng xong thì vòng chạy nhịp bình thường, không dựng lại")
    finally:
        module.GroupMonitor, module._configured_route_profiles = cu, cu_route
        if a is not None:
            a._running = False
            t = a.__dict__.get("_group_monitor_task")
            if t is not None:
                t.cancel()
                await asyncio.gather(t, return_exceptions=True)


async def sua_2_route_rong():
    """R15 phần còn lại: config.yaml đọc được nhưng KHÔNG có route zalo-user nào (tệp rỗng / không có khoá gateway / profile_routes null)
    trong khi adapter đang route nhóm → cũng là "chưa biết profile" (mọi nhóm route sẽ mang profile "") → không dựng GiamSat, WARNING,
    config thật xuất hiện → dựng một lần với profile đúng. Không route nào VÀ adapter không route nhóm nào = tài khoản không route → dựng."""
    tao = []

    class GiamSatLop:
        @staticmethod
        def from_environment(routes):
            tao.append(dict(routes))
            return FakeGroupMonitor()

    cu = module.GroupMonitor
    module.GroupMonitor = GiamSatLop
    that = [{"platform": "zalo-user", "chat_id": SX, "profile": "tro-ly-bon"}, {"platform": "zalo-user", "chat_id": R2}]
    try:
        for ten, noi_dung in (("tệp rỗng", ""), ("không có khoá gateway", "khac: 1\n"), ("profile_routes: null", "gateway:\n  profile_routes: null\n")):
            tao.clear()
            with MoiTruongTep(routes=False) as mt:
                mt.ghi_config(noi_dung)
                module._GROUP_MONITOR_LOG.clear()   # mỗi biến thể tự thấy dòng cảnh báo (cảnh báo gộp 10 phút / khoá)
                a = mo(None)   # _group_chat_ids = {SX}
                try:
                    with bat_log() as log:
                        await a._group_monitor_start(tick_s=0.05)
                        await asyncio.sleep(0.2)
                    ok(tao == [], f"sửa 2 ({ten}): adapter route nhóm mà config không có route → KHÔNG dựng GiamSat ({tao})")
                    ok(any(lv >= logging.WARNING and m.startswith(TIEN_TO) and "route" in m for lv, m in log.records),
                       f"sửa 2 ({ten}): WARNING 'Zalo-user: giám sát: … route …'")
                    mt.ghi_config({"gateway": {"profile_routes": that}})
                    for _ in range(60):
                        if tao:
                            break
                        await asyncio.sleep(0.02)
                    ok(tao == [{SX: "tro-ly-bon", R2: ""}], f"sửa 2 ({ten}): config thật xuất hiện → dựng một lần, profile đúng ({tao})")
                finally:
                    a._running = False
                    t = a.__dict__.get("_group_monitor_task")
                    if t is not None:
                        t.cancel()
                        await asyncio.gather(t, return_exceptions=True)
        tao.clear()
        with MoiTruongTep(routes=[]):
            a = mo(None)
            a._group_chat_ids = set()
            try:
                await a._group_monitor_start(tick_s=0.05)
                ok(tao == [{}], f"sửa 2: không route nào và adapter không route nhóm nào (hợp lệ) → vẫn dựng GiamSat ({tao})")
            finally:
                a._running = False
                t = a.__dict__.get("_group_monitor_task")
                if t is not None:
                    t.cancel()
                    await asyncio.gather(t, return_exceptions=True)
        tao.clear()
        with MoiTruongTep(routes=False):   # không có config.yaml (không đọc được) — khác "đọc được, không route nào"
            a = mo(None)
            a._group_chat_ids = set()
            try:
                await a._group_monitor_start(tick_s=0.05)
                ok(tao == [], f"sửa 2: config.yaml không đọc được, kể cả adapter không route nhóm nào → KHÔNG dựng GiamSat ({tao})")
            finally:
                a._running = False
                t = a.__dict__.get("_group_monitor_task")
                if t is not None:
                    t.cancel()
                    await asyncio.gather(t, return_exceptions=True)
    finally:
        module.GroupMonitor = cu


async def sua_6_khong_giam_sat_thi_im():
    """Soát cuối Minor: cài đặt KHÔNG dùng giám sát (không có giam-sat.json) mà adapter route nhóm (extra.group_chat_ids khai tay) và không
    có profile_routes → KHÔNG WARNING "chưa đọc được route" (10 phút / lần mãi mãi) — giám sát đang tắt thì không có gì để báo. Có
    giam-sat.json → vẫn WARNING như cũ (R15)."""
    tao = []

    class GiamSatLop:
        @staticmethod
        def from_environment(routes):
            tao.append(dict(routes))
            return FakeGroupMonitor()

    cu = module.GroupMonitor
    module.GroupMonitor = GiamSatLop
    try:
        for ten, config in (("config.yaml không route nào", ""), ("không có config.yaml", None)):
            tao.clear()
            with MoiTruongTep(routes=False, cau_hinh=False) as mt:
                if config is not None:
                    mt.ghi_config(config)
                module._GROUP_MONITOR_LOG.clear()   # cảnh báo gộp 10 phút / khoá: xoá để "không cảnh báo" không đạt suông
                a = mo(None)   # _group_chat_ids = {SX}
                try:
                    with bat_log() as log:
                        await a._group_monitor_start(tick_s=0.05)
                        await asyncio.sleep(0.2)
                    canh = [m for lv, m in log.records if lv >= logging.WARNING and m.startswith(TIEN_TO)]
                    ok(tao == [] and canh == [], f"sửa 6 ({ten}): không có giam-sat.json → không dựng GiamSat, KHÔNG WARNING giám sát ({canh})")
                    mt.tep.write_text(json.dumps({"phien_ban": 1, "mac_dinh": "bat", "thu_muc": str(mt.thu)}), encoding="utf-8")
                    module._GROUP_MONITOR_LOG.clear()
                    with bat_log() as log:
                        await asyncio.sleep(0.2)
                    ok(tao == [] and any(lv >= logging.WARNING and m.startswith(TIEN_TO) and "route" in m for lv, m in log.records),
                       f"sửa 6 ({ten}): giam-sat.json xuất hiện → vẫn chưa dựng (chưa biết route), WARNING 'route' như cũ")
                finally:
                    a._running = False
                    t = a.__dict__.get("_group_monitor_task")
                    if t is not None:
                        t.cancel()
                        await asyncio.gather(t, return_exceptions=True)
    finally:
        module.GroupMonitor = cu


async def sua_072_doc_lai_route():
    """ mỗi nhịp đọc lại route trên đĩa (trợ lý điều phối gắn nhóm mới) và đưa cho GiamSat TRƯỚC tick — không đợi restart."""
    g = FakeGroupMonitor()
    a = mo(g)
    a._group_monitor_routes = lambda: {SX: "tro-ly-bon", "777": "tro-ly-bay"}
    await nhip(a)
    ok(getattr(g, "routes_goi", None) == [{SX: "tro-ly-bon", "777": "tro-ly-bay"}], f"nhịp giám sát đưa route mới cho GiamSat ({getattr(g, 'routes_goi', None)})")
    g2 = FakeGroupMonitor()
    b = mo(g2)
    b._group_monitor_routes = lambda: None
    await nhip(b)
    ok(getattr(g2, "routes_goi", []) == [] and g2.tick_luong, "route chưa đọc được (None) → không cập nhật, tick vẫn chạy")
    g3 = FakeGroupMonitor()
    c = mo(g3)
    def nem():
        raise RuntimeError("config hỏng")
    c._group_monitor_routes = nem
    await nhip(c)
    ok(g3.tick_luong, "đọc route ném lỗi → nhịp vẫn tick, không ném ra ngoài")


async def main() -> int:
    for f in (ca_1_nhom_chi_giam_sat, lambda: ca_2_nhom_co_route(FakeGroupMonitor(chi={CHI}), lambda g: len(g.tin)), ca_3_lay_bu, ca_4_su_kien_nhom,
              ca_5_7_chan_gui, ca_8_khong_cau_hinh, ca_9_nhan_tin_nem_loi, muc_1_mot_lan, muc_1_helper_nem_loi, muc_2_lich_quet,
              muc_3_quet_treo, sua_1_disconnect_trong_han, sua_1_disconnect_bi_huy, sua_r15_route_chua_doc_duoc, sua_2_route_rong,
              sua_6_khong_giam_sat_thi_im, muc_4_tick_trong_luc_quet, muc_4_vong_doi, sua_072_doc_lai_route):
        try:
            await f()
        except Exception as exc:  # noqa: BLE001 — một ca ném lỗi không được che các ca sau
            import traceback
            traceback.print_exc()
            ok(False, f"{getattr(f, '__name__', 'ca')} ném {type(exc).__name__}: {exc}")
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
