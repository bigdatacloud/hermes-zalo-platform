import asyncio
import _modules
import os
import sys
import types
from dataclasses import dataclass
from pathlib import Path
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin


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
os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH", "/tmp/zalo-turn-policy-test_send_outbox.json")   # KHÔNG ghi sổ chính sách lượt thật
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_send_outbox.json"   # giám sát nhóm: KHÔNG đọc giam-sat.json / nhom-quet.json thật (gán thẳng — container có thể đã đặt biến)
module = _modules.load("adapter", "zalo_user_adapter_outbox_test")



# HÀNG ĐỢI GỬI QUA KẾT NỐI GATEWAY (hàng đợi gửi): gửi FILE từ máy chủ bằng sidecar
# riêng (listen:true) giành listener của gateway — log "listener closed" mỗi 12 giây suốt 2 phút, gửi "fetch failed", trợ lý
# mù tin đến. Cầu nối máy chủ thả phiếu vào hàng đợi; gateway gửi bằng CHÍNH sidecar nó đang giữ (GROUP GUARD vẫn áp).
import json
import tempfile
import time


class FakeSidecar:
    def __init__(self, ok=True):
        self.calls, self.ok = [], ok

    async def request(self, payload, timeout):
        self.calls.append(payload)
        return {"ok": True, "msg_id": "m-1"} if self.ok else {"ok": False, "error": "zalo down"}


def make(tmp, ok=True):
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids = {"8000000000000000314"}
    a._direct_chat_ids = set()
    a._sidecar = FakeSidecar(ok)
    a._running = True
    return a


async def main():
    tmp = Path(tempfile.mkdtemp())
    box, root = tmp / "zalo-send", tmp / "data"
    box.mkdir()
    (root / "media").mkdir(parents=True)
    pdf = root / "media" / "bao-cao-thu-20261012-2000.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    module.SEND_OUTBOX, module.SEND_OUTBOX_MEDIA_ROOT = box, root

    a = make(tmp)
    (box / "r1.json").write_text(json.dumps({"chat_id": "8000000000000000314", "type": "group", "message": "📊 Báo cáo", "media": [str(pdf)]}))
    n = await a._outbox_tick()
    assert n == 1, n
    call = a._sidecar.calls[0]
    assert call["op"] == "send_attachment" and call["paths"] == [str(pdf.resolve())] and call["type"] == "group" and call["caption"] == "📊 Báo cáo", call
    done = json.loads((box / "r1.done.json").read_text())
    assert done["ok"] and done["message_id"] == "m-1" and done["via"] == "gateway", done
    assert not (box / "r1.json").exists() and not (box / "r1.working").exists()
    assert (box / ".gateway-alive").exists(), "tick phải ghi nhịp sống để cầu nối biết gateway đang nhận phiếu"

    # file ngoài vùng cho phép -> từ chối, không gọi sidecar
    a = make(tmp)
    (box / "r2.json").write_text(json.dumps({"chat_id": "8000000000000000314", "media": ["/etc/passwd"]}))
    await a._outbox_tick()
    d2 = json.loads((box / "r2.done.json").read_text())
    assert not d2["ok"] and "not allowed" in d2["error"] and a._sidecar.calls == [], d2

    # chat_id lạ -> từ chối
    (box / "r3.json").write_text(json.dumps({"chat_id": "group:../x", "message": "hi"}))
    await a._outbox_tick()
    assert not json.loads((box / "r3.done.json").read_text())["ok"]

    # chỉ chữ -> op send; người nhận DM -> type user
    a = make(tmp)
    (box / "r4.json").write_text(json.dumps({"chat_id": "8000000000000000312", "message": "xin chào"}))
    await a._outbox_tick()
    assert a._sidecar.calls[0]["op"] == "send" and a._sidecar.calls[0]["type"] == "user", a._sidecar.calls
    assert json.loads((box / "r4.done.json").read_text())["ok"]

    # cảnh báo do máy chủ gửi phải giữ **[red]…[/red]** (sidecar đổi thành đỏ in đậm) và "#12" (số phiếu trả lời)
    a = make(tmp)
    (box / "r4b.json").write_text(json.dumps({"chat_id": "8000000000000000312",
                                              "message": "**[red]#12 KHÔNG ĐẠT — 47 g/m[/red]** (chuẩn 52 ±5%)"}))
    await a._outbox_tick()
    msg = a._sidecar.calls[0]["message"]
    assert msg == "**[red]#12 KHÔNG ĐẠT — 47 g/m[/red]** (chuẩn 52 ±5%)", msg
    # chú thích file (sidecar không tô kiểu cho caption) vẫn bóc ** nhưng KHÔNG ăn "#12"; tiêu đề đầu dòng mới bóc
    a = make(tmp)
    (box / "r4c.json").write_text(json.dumps({"chat_id": "8000000000000000312", "media": [str(pdf)],
                                              "message": "## Báo cáo\n**#12** cần cân lại"}))
    await a._outbox_tick()
    cap = a._sidecar.calls[0]["caption"]
    assert cap == "Báo cáo\n#12 cần cân lại", cap

    # sidecar báo lỗi -> phiếu kết quả ghi lỗi (cầu nối trả lỗi, bộ chạy phiếu tự thử lại sau)
    a = make(tmp, ok=False)
    (box / "r5.json").write_text(json.dumps({"chat_id": "8000000000000000314", "media": [str(pdf)]}))
    await a._outbox_tick()
    d5 = json.loads((box / "r5.done.json").read_text())
    assert not d5["ok"] and "zalo down" in d5["error"], d5

    # Đổi ảnh nhóm: phiếu op change_group_avatar → sidecar op change_group_avatar MỘT lần, đúng nhóm + ảnh dưới vùng
    # media; KHÔNG gửi tin chữ / tệp nào; kết quả mang doi_that + ảnh sau. Ảnh ngoài vùng / op lạ → từ chối, không gọi sidecar.
    png = root / "media" / "avt.png"
    png.write_bytes(bytes([0x89]) + b"PNG....")

    class AvtSidecar(FakeSidecar):
        async def request(self, payload, timeout):
            self.calls.append(payload)
            return {"ok": True, "doi_that": True, "avt_truoc": "https://a/cu.jpg", "avt_sau": "https://a/moi.jpg"}
    a = make(tmp)
    a._sidecar = AvtSidecar()
    (box / "av1.json").write_text(json.dumps({"op": "change_group_avatar", "chat_id": "8000000000000000314", "media": [str(png)],
                                              "message": "không được gửi chữ này"}))
    await a._outbox_tick()
    assert [c["op"] for c in a._sidecar.calls] == ["change_group_avatar"], a._sidecar.calls
    assert a._sidecar.calls[0]["thread_id"] == "8000000000000000314" and a._sidecar.calls[0]["path"] == str(png.resolve()), a._sidecar.calls
    dav = json.loads((box / "av1.done.json").read_text())
    assert dav["ok"] and dav["doi_that"] is True and dav["avt_sau"] == "https://a/moi.jpg" and dav["via"] == "gateway", dav
    a = make(tmp)
    a._sidecar = AvtSidecar()
    (box / "av2.json").write_text(json.dumps({"op": "change_group_avatar", "chat_id": "8000000000000000314", "media": ["/etc/passwd"]}))
    (box / "av3.json").write_text(json.dumps({"op": "remove_member", "chat_id": "8000000000000000314", "message": "x"}))
    await a._outbox_tick()
    assert a._sidecar.calls == [], a._sidecar.calls
    assert not json.loads((box / "av2.done.json").read_text())["ok"]
    d3 = json.loads((box / "av3.done.json").read_text())
    assert not d3["ok"] and "op" in d3["error"], d3

    # tên phiếu lạ / liên kết tượng trưng -> bỏ qua, không đụng
    (box / "../escape.json").resolve().write_text("{}")
    (box / "x y.json").write_text("{}")
    assert await make(tmp)._outbox_tick() == 0

    # nhịp sống ghi NGUYÊN TỬ (file tạm + os.replace) — sidecar đọc NỘI DUNG; đọc trúng lúc write_text vừa cắt file
    # là chuỗi rỗng → "gateway chết" → mở listener tạm → đá listener gateway
    thay = []
    goc_replace = module.os.replace

    def ghi_replace(src, dst):
        thay.append(Path(dst).name)
        return goc_replace(src, dst)
    module.os.replace = ghi_replace
    try:
        await make(tmp)._outbox_tick()
    finally:
        module.os.replace = goc_replace
    assert ".gateway-alive" in thay, f"nhịp sống phải ghi bằng os.replace (nguyên tử), có {thay}"
    assert (box / ".gateway-alive").read_text().strip().isdigit()
    assert not list(box.glob(".gateway-alive.*")), "không để lại file tạm của nhịp sống"

    # gateway restart giữa lúc gửi -> phiếu kẹt .working mãi, bên gọi chờ hết 200 giây không biết gì.
    # Khởi động vòng outbox: phiếu .working còn sót -> .done.json ok:false outcome:"unknown"
    (box / "r9.working").write_text(json.dumps({"chat_id": "8000000000000000314", "media": [str(pdf)]}))
    a = make(tmp)
    a._outbox_recover_stale()
    d9 = json.loads((box / "r9.done.json").read_text())
    assert d9["ok"] is False and d9.get("outcome") == "unknown" and "restart" in d9["error"], d9
    assert not (box / "r9.working").exists()
    assert a._sidecar.calls == [], "phiếu kẹt không được gửi lại tự động (có thể đã tới nơi)"

    # một file CHẬM đang gửi không được chặn việc NHẬN phiếu mới và nhịp sống. Trước đây vòng outbox xử lý tuần
    # tự: phiếu thứ hai chờ hết file đầu (tới 120–180 giây) → cầu nối thấy không ai nhận trong 15 giây → rút phiếu, đi đường cũ; nhịp
    # sống cũ > 60 giây → script tạm mở listener → ĐÁ listener gateway.
    class ChamSidecar(FakeSidecar):
        async def request(self, payload, timeout):
            self.calls.append(payload)
            await asyncio.sleep(1.2 if "cham" in str(payload.get("caption", "")) else 0.05)
            return {"ok": True, "msg_id": "m-" + str(len(self.calls))}
    a = make(tmp)
    a._sidecar = ChamSidecar()
    module.OUTBOX_TICK_S = 0.1
    (box / "x1.json").write_text(json.dumps({"chat_id": "8000000000000000314", "message": "cham", "media": [str(pdf)]}))
    loop_task = asyncio.create_task(a._outbox_loop())
    await asyncio.sleep(0.3)
    t_alive = (box / ".gateway-alive").stat().st_mtime
    (box / "x2.json").write_text(json.dumps({"chat_id": "8000000000000000314", "message": "nhanh", "media": [str(pdf)]}))
    await asyncio.sleep(0.4)
    nhan_x2 = not (box / "x2.json").exists()
    xong_x2 = (box / "x2.done.json").exists()
    xong_x1 = (box / "x1.done.json").exists()
    t_alive2 = (box / ".gateway-alive").stat().st_mtime
    await asyncio.sleep(1.2)
    a._running = False
    loop_task.cancel()
    await asyncio.gather(loop_task, return_exceptions=True)
    await asyncio.sleep(0.1)
    assert nhan_x2 and xong_x2 and not xong_x1, (
        f"X-1 phiếu mới phải được nhận + gửi xong trong lúc file chậm còn đang gửi (nhận {nhan_x2}, xong {xong_x2}, file chậm xong {xong_x1})")
    assert t_alive2 > t_alive, "X-1 nhịp sống phải được ghi tiếp trong lúc file chậm đang gửi"
    assert json.loads((box / "x1.done.json").read_text())["ok"], "file chậm vẫn gửi xong"
    module.OUTBOX_TICK_S = 3.0

    # bên gọi bỏ cuộc thì .done.json nằm mãi — tick dọn kết quả cũ hơn 1 giờ, giữ kết quả mới
    module.SEND_OUTBOX = box
    cu, moi = box / "cu.done.json", box / "moi.done.json"
    cu.write_text("{}"); moi.write_text("{}")
    hai_gio = time.time() - 7200
    os.utime(cu, (hai_gio, hai_gio))
    await make(tmp)._outbox_tick()
    assert not cu.exists() and moi.exists(), "B-4: dọn .done.json > 1 giờ, giữ cái mới"

    # purge_old của log chat không ai gọi — DB phình mãi. Gateway dọn mỗi ngày một lần (luồng ghi log riêng).
    class LogGia:
        def __init__(self):
            self.lan = 0

        def purge_old(self, days, giu_nhom=()):
            assert days == 30, days
            self.lan += 1
            return 3
    a = make(tmp)
    a._chat_log = LogGia()
    assert module.CHAT_LOG_RETENTION_DAYS == 0 and a._maybe_purge_chat_log(now=1) is False and a._chat_log.lan == 0,         "R-1: mặc định TẮT dọn (xoá là vĩnh viễn — người vận hành quyết số ngày)"
    module.CHAT_LOG_RETENTION_DAYS = 30
    hen = [a._maybe_purge_chat_log(now=1_000_000), a._maybe_purge_chat_log(now=1_000_000 + 3600),
           a._maybe_purge_chat_log(now=1_000_000 + 86_401)]
    a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
    module.CHAT_LOG_RETENTION_DAYS = 0
    assert hen == [True, False, True] and a._chat_log.lan == 2, f"R-1: dọn log chat đúng 1 lần / 24 giờ — {hen} {a._chat_log.lan}"

    # ĐO: Zalo trả tin cũ sau khi nối — adapter CHỈ ĐẾM: tin của chat đã route, không phải tin của trợ lý, mà log
    # chat chưa có = tin lẽ ra đã mất trong khoảng hở listener. Không đưa tin nào vào trợ lý.
    import logging as _lg

    class LogDem:
        def existing_ids(self, ids):
            return {i for i in ids if i in {"a1", "a2"}}
    a = make(tmp)
    a._direct_chat_ids = {"8000000000000000312"}
    a.self_listen = False
    a._chat_log = LogDem()
    dong = []
    h = _lg.Handler()
    h.emit = lambda r: dong.append(r.getMessage())
    module.logger.addHandler(h)
    muc = module.logger.level
    module.logger.setLevel(_lg.INFO)
    a._old_messages_probe({"event": "old_messages_probe", "thread_type": "group", "count": 6, "seen_in_sidecar": 2, "items": [
        ["a1", "8000000000000000314", 1000, 0], ["a2", "8000000000000000314", 2000, 0], ["a3", "8000000000000000314", 3000, 0],
        ["a4", "999", 4000, 0], ["a5", "8000000000000000314", 5000, 1], ["a6", "8000000000000000312", 6000, 0]],
        "recovered": 3, "page": 2, "from_ts": 2500, "newest_ts": 6000, "oldest_ts": 1000, "next_page": True})
    a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
    module.logger.removeHandler(h)
    module.logger.setLevel(muc)
    probe = [x for x in dong if "old_messages probe" in x]
    assert probe and "routed=4" in probe[0] and "in_chat_log=2" in probe[0] and "missing=2" in probe[0] and "newest_missing=6000" in probe[0], probe
    # lấy bù: log ghi số tin bù + trang + mốc con trỏ + khoảng giờ trang trả — biết Zalo hiểu lastId theo chiều nào
    assert all(k in probe[0] for k in ("recovered=3", "page=2", "from_ts=2500", "range=1000..6000", "next_page=True")), probe
    assert not a.__dict__.get("_inbound_queues"), "I-1 CHỈ ĐẾM: không đưa tin cũ vào hàng đợi của trợ lý"

    # hỏi theo nhịp 2 phút / loại → 1.440 lần / ngày. Lần hỏi không có gì (0 tin bù, không lật trang) ghi DEBUG;
    # có tin bù hoặc lật trang → INFO (bằng chứng listener điếc).
    for poll_ev, mong in (({"recovered": 0, "next_page": False}, 0), ({"recovered": 2, "next_page": False}, 1),
                          ({"recovered": 0, "next_page": True}, 1)):
        dong.clear()
        a = make(tmp)
        a._direct_chat_ids = set()
        a._chat_log = LogDem()
        module.logger.addHandler(h)
        module.logger.setLevel(_lg.INFO)
        a._old_messages_probe({"thread_type": "group", "count": 1, "poll": True, "page": 1, "from_ts": 1,
                               "items": [["a1", "8000000000000000314", 1000, 0]], **poll_ev})
        a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
        module.logger.removeHandler(h)
        module.logger.setLevel(muc)
        n = len([x for x in dong if "old_messages probe" in x])
        assert n == mong, f"L-10 hỏi theo nhịp {poll_ev}: mong {mong} dòng INFO, có {n}: {dong}"
        if mong:
            assert "poll=True" in [x for x in dong if "old_messages probe" in x][0], dong

    # Lần đo THẬT đầu tiên (2 giây sau khi nối): log chat chỉ được mở lúc ghi tin đầu tiên → _chat_log còn None → đo báo
    # "missing=41" trong khi cả 41 tin đều có trong log. Bộ đo phải tự mở log (cùng đường với ghi tin); không mở được thì KHÔNG báo mất.
    a = make(tmp)
    a._direct_chat_ids = set()
    a.self_listen = False
    a._chat_log = None
    a._init_chat_log = lambda: setattr(a, "_chat_log", LogDem())
    dong.clear()
    module.logger.addHandler(h)
    module.logger.setLevel(_lg.INFO)
    a._old_messages_probe({"thread_type": "group", "count": 2, "seen_in_sidecar": 0,
                           "items": [["a1", "8000000000000000314", 1000, 0], ["a2", "8000000000000000314", 2000, 0]]})
    a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
    probe = [x for x in dong if "old_messages probe" in x]
    assert probe and "in_chat_log=2" in probe[0] and "missing=0" in probe[0], f"đo phải tự mở log chat lười: {probe}"
    a = make(tmp)
    a._direct_chat_ids = set()
    a._chat_log = None
    a._init_chat_log = lambda: None          # DB không mở được
    dong.clear()
    a._old_messages_probe({"thread_type": "group", "count": 1, "items": [["a9", "8000000000000000314", 1, 0]]})
    a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
    module.logger.removeHandler(h)
    module.logger.setLevel(muc)
    assert not any("missing=" in x for x in dong) and any("không mở được log chat" in x for x in dong), dong

    # LẤY BÙ (đo log 04/tin gửi trong khoảng restart thấy 0 / kỳ vọng 100,3): sidecar phát lại tin
    # SAU con trỏ với cờ recovered. Adapter: đã có trong log chat → bỏ (không trả lời trùng); gửi quá RECOVER_REPLY_MAX_AGE_S → chỉ
    # ghi log + media capture; còn lại → đường thường (trợ lý xử lý). Chat chưa route / tin của chính trợ lý → bỏ.
    import time as _t
    a = make(tmp)
    a.self_listen = False
    a._chat_log = LogDem()            # a1, a2 đã có trong log chat
    cap, di = [], []
    a._capture_inbound = lambda m: cap.append(m["message_id"])
    a._dispatch_inbound = lambda m: di.append(m["message_id"])
    G = "8000000000000000314"
    bay_gio = _t.time() * 1000
    for mid, tuoi, chat, minh in [("a1", 30, G, False), ("b1", 30, G, False), ("b2", 3600, G, False), ("b3", 30, "999", False),
                                  ("b4", 30, G, True)]:
        a._recovered_inbound({"message_id": mid, "chat_id": chat, "chat_type": "group", "ts": bay_gio - tuoi * 1000,
                              "is_self": minh, "recovered": True})
    for _ in range(50):
        if not a.__dict__.get("_recover_tasks"):
            break
        await asyncio.sleep(0.02)
    a.__dict__.pop("_chat_log_pool").shutdown(wait=True)
    assert di == ["b1"] and cap == ["b2"], f"I-1 tin bù: đường thường {di}, chỉ ghi log {cap}"
    nguon = (Path(__file__).resolve().parents[1] / "core" / "adapter.py").read_text(encoding="utf-8")   # vòng sự kiện ở lõi
    assert 'if msg.get("recovered")' in nguon and "self._recovered_inbound(msg)" in nguon, "vòng sự kiện tách tin bù sang _recovered_inbound"

    # thư mục hàng đợi không có -> tắt (cờ bật/tắt = thư mục có hay không)
    module.SEND_OUTBOX = tmp / "khong-co"
    assert await make(tmp)._outbox_tick() == 0
    print("send outbox tests passed")


asyncio.run(main())
