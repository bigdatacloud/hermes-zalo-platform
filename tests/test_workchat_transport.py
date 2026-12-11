"""Bộ vận chuyển workchat (transports/workchat/transport.py, trước đây là chat_noibo.py): nói giao thức sidecar với máy chủ chat GIẢ
(aiohttp); đọc cấu hình theo tên mới WORKCHAT_* và tên cũ CHAT_NOIBO_*; shim chat_noibo giữ tên cũ.

Chạy: python tests/test_workchat_transport.py  (không cần pytest; cần aiohttp — có sẵn trong Hermes)."""
import _co_lap_so_chat  # noqa: F401
import asyncio
import json
import logging
import os
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from aiohttp import WSMsgType, web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp(prefix="workchat-test-"))
# Cấu hình kênh chỉ do test đặt (container thật có thể đã đặt WORKCHAT_* / CHAT_NOIBO_*: tên mới thắng tên cũ → ghi đè giá trị giả).
for _k in [k for k in os.environ if k.startswith(("WORKCHAT_", "CHAT_NOIBO_"))]:
    del os.environ[_k]
os.environ["WORKCHAT_STATE_DIR"] = str(TMP / "state")
os.environ["WORKCHAT_ALLOWED_UPLOAD_DIRS"] = str(TMP / "duoc-gui")
os.environ["ZALO_GROUP_GUARD_FILE"] = str(TMP / "group-guard.json")
(TMP / "duoc-gui").mkdir()

from core import settings  # noqa: E402
from core.identity import IdentityMap, numeric_alias  # noqa: E402
from transports.workchat import transport as workchat  # noqa: E402

BOT = "u_bot"
NGUOI = {"u_an": "An", "u_binh": "Bình", "u_anh": "Anh Tú", BOT: "Vera"}
ZALO_NHOM = "1234567890123456789"   # ID nhóm Zalo cũ đối chiếu với c_nhom
ZALO_AN = "8800000000000000001"
(TMP / "identity-map.json").write_text(json.dumps({"groups": {ZALO_NHOM: "c_nhom"}, "users": {ZALO_AN: "u_an"}}), encoding="utf-8")


def test_upload_path_guard():
    ok = TMP / "duoc-gui"
    (ok / "bao-cao.pdf").write_text("x")
    assert workchat._allowed_upload(str(ok / "bao-cao.pdf")) is None
    for name in (".env", "credentials.json", "token_cache.json", "auth", "id_rsa", "config.yaml", "a.pem", "state.db", "state.db-wal"):
        (ok / name).write_text("x")
        assert "bí mật" in (workchat._allowed_upload(str(ok / name)) or ""), name
        (ok / name).unlink()
    (TMP / "ngoai.txt").write_text("x")
    assert "ngoài thư mục" in workchat._allowed_upload(str(ok / ".." / "ngoai.txt"))
    (ok / "bao-cao.pdf").unlink()


class Server:
    """Máy chủ chat giả: đúng route + dạng JSON của Worker chat-noibo mà bộ vận chuyển dùng."""

    def __init__(self):
        self.msgs = {"c_nhom": [], "c_dm": []}
        self.convs = {"c_nhom": {"id": "c_nhom", "kind": "group", "name": "Nhóm Thử"}, "c_dm": {"id": "c_dm", "kind": "dm", "name": "An"}}
        self.posts = []
        self.fail_next = []
        self.ws = []
        self.deny_ws = False
        self.no_pong = False
        self.n = 0
        self.members = {"c_nhom": ["u_an", "u_binh", "u_anh", BOT], "c_dm": ["u_an", BOT]}
        self.member_gets = []   # mỗi lần GET /api/conversations/:id (thành viên + tên hiển thị)

    def add(self, conv, sender, text="", **kw):
        self.n += 1
        seq = len(self.msgs[conv]) + 1
        m = {"id": f"m{self.n}", "conversation_id": conv, "seq": seq, "sender_id": sender, "sender_name": NGUOI.get(sender, sender),
             "kind": kw.pop("kind", "text"), "text": text, "file": kw.pop("file", None), "reply_to": None, "reply": kw.pop("reply", None),
             "mentions": kw.pop("mentions", []), "mention_tags": kw.pop("mention_tags", []), "client_id": kw.pop("client_id", None),
             "created_at": kw.pop("created_at", None) or int(__import__("time").time() * 1000), "recalled": False}
        self.msgs[conv].append(m)
        return m

    async def push(self, m):
        for ws in list(self.ws):
            if not ws.closed:
                await ws.send_str(json.dumps({"type": "message", "message": m}))

    def app(self):
        a = web.Application()
        r = a.router
        r.add_get("/api/me", lambda q: web.json_response({"me": {"user_id": BOT, "display_name": "Vera"}}))
        r.add_get("/api/conversations", self.h_convs)
        r.add_get("/api/conversations/{id}", self.h_conv)
        r.add_get("/api/conversations/{id}/messages", self.h_list)
        r.add_post("/api/conversations/{id}/messages", self.h_send)
        r.add_post("/api/conversations/{id}/files", self.h_file)
        r.add_post("/api/conversations/{id}/typing", lambda q: web.json_response({"ok": True}))
        r.add_post("/api/messages/{id}/react", self.h_react)
        r.add_post("/api/files/{id}/link", lambda q: web.json_response({"url": f"https://chat.test/api/files/{q.match_info['id']}?sig=x", "expires_at": 1}))
        r.add_get("/api/ws", self.h_ws)
        return a

    async def h_convs(self, q):
        assert q.headers.get("authorization") == "Bearer bot_khoa", "khoá ở header"
        return web.json_response({"conversations": [{**c, "last_seq": len(self.msgs[k])} for k, c in self.convs.items()]})

    async def h_conv(self, q):
        cid = q.match_info["id"]
        self.member_gets.append(cid)
        return web.json_response({"conversation": self.convs[cid],
                                  "members": [{"id": u, "display_name": NGUOI[u], "role": "member"} for u in self.members[cid]]})

    async def h_list(self, q):
        after = int(q.query.get("after", 0))
        return web.json_response({"messages": [m for m in self.msgs[q.match_info["id"]] if m["seq"] > after][:100]})

    async def h_send(self, q):
        b = await q.json()
        self.posts.append(("text", q.match_info["id"], b))
        if self.fail_next:
            return web.json_response({"error": "rate_limited"}, status=self.fail_next.pop(0))
        for m in self.msgs[q.match_info["id"]]:
            if b.get("client_id") and m["client_id"] == b["client_id"]:
                return web.json_response({"message": m})
        raw = b.get("mentions", [])   # như máy chủ mới: nhận ID lẫn {user_id, text}, trả mentions = ID + mention_tags
        ids = list(dict.fromkeys(x if isinstance(x, str) else x["user_id"] for x in raw))
        m = self.add(q.match_info["id"], BOT, b["text"], mentions=ids, mention_tags=[x for x in raw if isinstance(x, dict)],
                     client_id=b.get("client_id"))
        return web.json_response({"message": m})

    async def h_file(self, q):
        data = await q.read()
        self.posts.append(("file", q.match_info["id"], {"name": q.headers.get("x-file-name"), "size": len(data), "caption": q.query.get("caption")}))
        m = self.add(q.match_info["id"], BOT, q.query.get("caption", ""), file={"id": "f9", "name": "x", "mime": "application/pdf", "size": len(data)})
        return web.json_response({"message": m})

    async def h_react(self, q):
        self.posts.append(("react", q.match_info["id"], await q.json()))
        return web.json_response({"ok": True})

    async def h_ws(self, q):
        if self.deny_ws:
            return web.json_response({"error": "bot_ip_denied"}, status=403)
        ws = web.WebSocketResponse()
        await ws.prepare(q)
        self.ws.append(ws)
        await ws.send_str(json.dumps({"type": "hello"}))
        async for msg in ws:
            if msg.type == WSMsgType.TEXT and msg.data == "ping" and not self.no_pong:
                await ws.send_str("pong")
        return ws


async def drain(t, pred, timeout=3.0):
    """Đợi tới khi có sự kiện thoả pred; trả danh sách sự kiện đã lấy."""
    got = []
    end = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < end:
        try:
            ev = await asyncio.wait_for(t.event_queue.get(), 0.1)
        except asyncio.TimeoutError:
            continue
        got.append(ev)
        if pred(ev):
            return got
    raise AssertionError(f"không thấy sự kiện mong đợi; đã có {[e.get('event') for e in got]}")


async def want(t, text, timeout=3.0):
    """Tin chuẩn hoá có đúng chữ `text`. Tin khác tới trước được giữ lại (``t._buf``) cho lượt chờ sau — thứ tự tới giữa WebSocket và
    đối chiếu định kỳ không cố định."""
    buf = t.__dict__.setdefault("_buf", [])
    for i, m in enumerate(buf):
        if m["text"] == text:
            return buf.pop(i)
    evs = await drain(t, lambda e: e.get("event") == "message" and e["message"]["text"] == text, timeout)
    ms = messages(evs)
    buf.extend(ms[:-1])
    return ms[-1]


def messages(evs):
    return [e["message"] for e in evs if e.get("event") == "message"]


class _Logs(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.warnings = []

    def emit(self, record):
        if record.levelno == logging.WARNING:
            self.warnings.append(record.getMessage())


_PREFIXES = ("WORKCHAT_", "CHAT_NOIBO_")


@contextmanager
def env_and_logs(**kv):
    """Môi trường SẠCH về cấu hình kênh (gỡ mọi WORKCHAT_* / CHAT_NOIBO_* — container thật có thể đã đặt) rồi đặt `kv`, quên các cảnh báo
    tên cũ đã ghi, bắt WARNING; trả nguyên trạng khi thoát."""
    saved = {k: v for k, v in os.environ.items() if k.startswith(_PREFIXES)}
    for k in saved:
        del os.environ[k]
    os.environ.update({k: v for k, v in kv.items() if v is not None})
    settings.reset_warnings()
    logs = _Logs()
    root = logging.getLogger()
    root.addHandler(logs)
    try:
        yield logs
    finally:
        root.removeHandler(logs)
        for k in [k for k in os.environ if k.startswith(_PREFIXES)]:
            del os.environ[k]
        os.environ.update(saved)


def test_transport_reads_legacy_env_names():
    """Chỉ có tên CHAT_NOIBO_*: vẫn nhận đủ, và mỗi tên cũ ghi đúng một WARNING (kể cả khi dựng bộ vận chuyển hai lần)."""
    pairs = [("CHAT_NOIBO_URL", "WORKCHAT_URL"), ("CHAT_NOIBO_BOT_TOKEN", "WORKCHAT_TOKEN"), ("CHAT_NOIBO_RECONCILE_S", "WORKCHAT_RECONCILE_S"),
             ("CHAT_NOIBO_PING_S", "WORKCHAT_PING_S"), ("CHAT_NOIBO_NEW_CONV_MAX_AGE_S", "WORKCHAT_NEW_CONV_MAX_AGE_S")]
    legacy = {"CHAT_NOIBO_URL": "https://old.test/", "CHAT_NOIBO_BOT_TOKEN": "old_tok", "CHAT_NOIBO_RECONCILE_S": "7",
              "CHAT_NOIBO_PING_S": "5", "CHAT_NOIBO_NEW_CONV_MAX_AGE_S": "99"}
    with env_and_logs(**legacy) as logs:
        t = workchat.WorkchatTransport(state=TMP / "legacy-env")
        workchat.WorkchatTransport(state=TMP / "legacy-env")
    assert t.base == "https://old.test" and t._token == "old_tok", (t.base, t._token)
    assert (t.reconcile_s, t.ping_s, t.new_conv_max_age_s) == (7.0, 5.0, 99.0)
    assert sorted(logs.warnings) == sorted(f"deprecated env {old} → {new}" for old, new in pairs), logs.warnings


def test_transport_new_env_names_win_over_legacy():
    """Tên mới thắng; mỗi tên cũ mang giá trị KHÁC còn lại một WARNING "ignored" (chỉ tên — khoá bí mật không bao giờ vào dòng log)."""
    with env_and_logs(WORKCHAT_URL="https://new.test", CHAT_NOIBO_URL="https://old.test", WORKCHAT_TOKEN="new_tok",
                      CHAT_NOIBO_BOT_TOKEN="old_tok", WORKCHAT_PING_S="3", CHAT_NOIBO_PING_S="5") as logs:
        t = workchat.WorkchatTransport(state=TMP / "new-env")
    assert t.base == "https://new.test" and t._token == "new_tok" and t.ping_s == 3.0, (t.base, t._token, t.ping_s)
    assert sorted(logs.warnings) == sorted(f"deprecated env {old} ignored ({new} set)" for old, new in (
        ("CHAT_NOIBO_URL", "WORKCHAT_URL"), ("CHAT_NOIBO_BOT_TOKEN", "WORKCHAT_TOKEN"), ("CHAT_NOIBO_PING_S", "WORKCHAT_PING_S"))), logs.warnings
    assert not any(v in w for w in logs.warnings for v in ("new_tok", "old_tok", "old.test", "new.test")), logs.warnings
    # cùng giá trị ở cả hai tên (script cấp khoá ghi cả hai trong thời gian chuyển tiếp) → im
    with env_and_logs(WORKCHAT_URL="https://same.test", CHAT_NOIBO_URL="https://same.test", WORKCHAT_TOKEN="same_tok",
                      CHAT_NOIBO_BOT_TOKEN="same_tok") as logs:
        workchat.WorkchatTransport(state=TMP / "same-env")
    assert not logs.warnings, logs.warnings


def test_state_and_upload_dirs_read_both_names():
    new_dir, old_dir = TMP / "dir-new", TMP / "dir-old"
    old_dir.mkdir(exist_ok=True)
    f = old_dir / "a.txt"
    f.write_text("x", encoding="utf-8")
    with env_and_logs(WORKCHAT_STATE_DIR=None, CHAT_NOIBO_STATE_DIR=str(old_dir), WORKCHAT_ALLOWED_UPLOAD_DIRS=None,
                      CHAT_NOIBO_ALLOWED_UPLOAD_DIRS=str(old_dir)) as logs:
        assert workchat.state_dir() == old_dir
        assert workchat._allowed_upload(str(f)) is None
        assert sorted(logs.warnings) == ["deprecated env CHAT_NOIBO_ALLOWED_UPLOAD_DIRS → WORKCHAT_ALLOWED_UPLOAD_DIRS",
                                         "deprecated env CHAT_NOIBO_STATE_DIR → WORKCHAT_STATE_DIR"], logs.warnings
    with env_and_logs(WORKCHAT_STATE_DIR=str(new_dir), CHAT_NOIBO_STATE_DIR=str(old_dir), WORKCHAT_ALLOWED_UPLOAD_DIRS=str(new_dir),
                      CHAT_NOIBO_ALLOWED_UPLOAD_DIRS=str(old_dir)) as logs:
        assert workchat.state_dir() == new_dir and new_dir.is_dir()
        assert "ngoài thư mục cho phép" in workchat._allowed_upload(str(f))   # tên mới thắng: thư mục cũ không còn được phép
        assert sorted(logs.warnings) == ["deprecated env CHAT_NOIBO_ALLOWED_UPLOAD_DIRS ignored (WORKCHAT_ALLOWED_UPLOAD_DIRS set)",
                                         "deprecated env CHAT_NOIBO_STATE_DIR ignored (WORKCHAT_STATE_DIR set)"], logs.warnings


def test_state_dir_migrates():
    """Khoá nền tảng đổi chat-noibo → workchat: thư mục trạng thái mặc định ``<HERMES_HOME>/workchat``. Lần đầu gateway (đường nghe tin,
    ``migrate=True``) thấy ``<HERMES_HOME>/chat-noibo`` còn mà thư mục mới chưa có thì ĐỔI TÊN thư mục cũ sang mới — giữ con trỏ seq
    (con-tro.json) và bí danh (ids.db), không phát lại / mất tin. Bộ gửi một lần (cron, ``migrate=False``) không dời: gateway bản cũ có thể
    còn đang giữ ids.db — đọc tại chỗ. HERMES_HOME trỏ thư mục tạm: test chạy trong container production, KHÔNG được đụng /opt/data."""
    home = TMP / "migrate-home"
    old, new = home / "chat-noibo", home / "workchat"
    old.mkdir(parents=True)
    (old / "con-tro.json").write_text('{"c_1": {"base": 41, "seen": []}}', encoding="utf-8")
    (old / "ids.db").write_bytes(b"sqlite")
    with env_and_logs(WORKCHAT_STATE_DIR=None, CHAT_NOIBO_STATE_DIR=None) as logs:
        saved_home = os.environ.get("HERMES_HOME")
        os.environ["HERMES_HOME"] = str(home)
        try:
            assert workchat.state_dir() == old and old.is_dir() and not new.exists(), "bộ gửi một lần: dùng tại chỗ, không dời"
            assert workchat.state_dir(migrate=True) == new
            assert not old.exists() and json.loads((new / "con-tro.json").read_text(encoding="utf-8"))["c_1"]["base"] == 41
            assert (new / "ids.db").read_bytes() == b"sqlite"
            assert [w for w in logs.warnings if "moved state dir" in w] == [f"moved state dir {old} → {new}"], logs.warnings
            assert workchat.state_dir(migrate=True) == new and workchat.state_dir() == new
            assert len([w for w in logs.warnings if "moved state dir" in w]) == 1, logs.warnings
            # có cả hai (vd khôi phục bản sao lưu cũ): dùng thư mục mới, không đè, một WARNING
            old.mkdir()
            assert workchat.state_dir(migrate=True) == new and old.is_dir()
            assert any("both" in w and str(old) in w for w in logs.warnings), logs.warnings
            # đặt thư mục tường minh: không dời gì
            shutil.rmtree(new)
            os.environ["WORKCHAT_STATE_DIR"] = str(TMP / "migrate-explicit")
            assert workchat.state_dir(migrate=True) == TMP / "migrate-explicit" and old.is_dir() and not new.exists()
            # chưa có gì: tạo thư mục mới
            del os.environ["WORKCHAT_STATE_DIR"]
            shutil.rmtree(old)
            assert workchat.state_dir(migrate=True) == new and new.is_dir()
        finally:
            if saved_home is None:
                os.environ.pop("HERMES_HOME", None)
            else:
                os.environ["HERMES_HOME"] = saved_home


def test_default_identity_map_follows_env_then_plugin_root():
    new_file, old_file = TMP / "x" / "identity-map.json", TMP / "y" / "doi-chieu.json"
    with env_and_logs(WORKCHAT_IDENTITY_MAP=str(new_file), CHAT_NOIBO_DOI_CHIEU=str(old_file)) as logs:
        assert workchat.default_identity_map().path == new_file
        assert logs.warnings == ["deprecated env CHAT_NOIBO_DOI_CHIEU ignored (WORKCHAT_IDENTITY_MAP set)"], logs.warnings   # đường khác nhau = giá trị khác
    with env_and_logs(WORKCHAT_IDENTITY_MAP=None, CHAT_NOIBO_DOI_CHIEU=str(old_file)) as logs:
        assert workchat.default_identity_map().path == old_file
        assert logs.warnings == ["deprecated env CHAT_NOIBO_DOI_CHIEU → WORKCHAT_IDENTITY_MAP"], logs.warnings
    with env_and_logs(WORKCHAT_IDENTITY_MAP=None, CHAT_NOIBO_DOI_CHIEU=None):
        m = workchat.default_identity_map()   # mặc định cạnh plugin: tên mới trước, tên cũ làm dự phòng
        assert m.path == ROOT / "identity-map.json" and m.legacy == (ROOT / "doi-chieu.json",), (m.path, m.legacy)


def test_legacy_module_shim():
    """`import chat_noibo` vẫn chạy: mọi tên cũ trỏ ĐÚNG đối tượng mới, và ghi đúng một WARNING khi nạp."""
    import importlib

    from core.identity import AliasStore
    logs = _Logs()
    logging.getLogger().addHandler(logs)
    saved = sys.modules.pop("chat_noibo", None)
    try:
        legacy = importlib.import_module("chat_noibo")
    finally:
        logging.getLogger().removeHandler(logs)
        if saved is not None:
            sys.modules["chat_noibo"] = saved
    assert legacy.ChatNoiboTransport is workchat.WorkchatTransport
    assert legacy.ChatNoiboApi is workchat.WorkchatApi
    assert legacy.Cursor is workchat.SeqCursor
    assert legacy.IdMap is AliasStore
    assert legacy.DoiChieu is IdentityMap
    assert legacy._alias is numeric_alias
    assert legacy.PLATFORM == workchat.PLATFORM == "workchat" and workchat.LEGACY_PLATFORM == "chat-noibo"
    hits = [w for w in logs.warnings if "chat_noibo" in w]
    assert len(hits) == 1 and "deprecated" in hits[0], logs.warnings


async def main():
    srv = Server()
    runner = web.AppRunner(srv.app())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    idm = IdentityMap(TMP / "identity-map.json")
    t = workchat.WorkchatTransport(base, "bot_khoa", state=TMP / "state", identity_map=idm)
    t.reconcile_s = 0.3
    srv.add("c_nhom", "u_an", "tin cũ trước khi trợ lý nối")   # không phát lại lịch sử lúc chạy lần đầu
    await t.start()
    r = await t.request({"op": "connect", "role": "gateway"})
    assert r["ok"] and r["self"]["uin"].isdigit() and len(r["self"]["uin"]) == 19, r
    me = r["self"]["uin"]
    await drain(t, lambda e: e.get("event") == "listener_connected")
    print("ok nối + listener_connected")

    # Tin nhắc trợ lý trong nhóm đã đối chiếu: chat_id = ID Zalo cũ, người đã đối chiếu = ID Zalo, mã tin là số.
    m1 = srv.add("c_nhom", "u_an", "@Vera tồn kho hôm nay?", mentions=[BOT])
    await srv.push(m1)
    n = await want(t, "@Vera tồn kho hôm nay?")
    assert n["chat_id"] == ZALO_NHOM and n["chat_type"] == "group" and n["group_name"] == "Nhóm Thử", n
    assert n["sender_id"] == ZALO_AN and n["sender_name"] == "An" and n["was_mentioned"] is True
    assert n["message_id"].isdigit() and n["message_id"] == n["cli_msg_id"]
    assert t.ids.app_msg(n["message_id"])[0] == m1["id"]
    print("ok tin vào: ID đối chiếu, nhắc tên, mã tin số")

    # Tag trong tin đến: máy chủ chỉ trả ID người được tag; chữ có "@<tên hiển thị>" (ô gợi ý của app chèn). Bộ vận chuyển dò tên thành
    # viên (GET /api/conversations/:id, nhớ đệm) để đặt vị trí UTF-16 + độ dài gồm "@" như Zalo → lõi cắt được tên (dòng mentions:,
    # reply_tag: related). Tên không có trong chữ → vị trí rỗng (None) như sidecar Zalo; "@An" không được khớp bên trong "@Anh Tú".
    assert n["mentions"] == [{"uid": me, "pos": 0, "len": 5}], n["mentions"]
    m_tag = srv.add("c_nhom", "u_an", "👍 @Bình kiểm lại @Anh Tú nhé", mentions=["u_binh", "u_anh", "u_an"])
    await srv.push(m_tag)
    tg = await want(t, "👍 @Bình kiểm lại @Anh Tú nhé")

    def ten_tag(msg, i):   # đúng cách lõi cắt tên (core/adapter.py _tagged_people): đơn vị UTF-16, bỏ "@"
        x = msg["mentions"][i]
        u16 = msg["text"].encode("utf-16-le")
        return u16[x["pos"] * 2:(x["pos"] + x["len"]) * 2].decode("utf-16-le").lstrip("@")

    binh, anh = t.ids.user("u_binh"), t.ids.user("u_anh")
    assert [x["uid"] for x in tg["mentions"]] == [binh, anh, ZALO_AN], tg["mentions"]
    assert tg["mentions"][0] == {"uid": binh, "pos": 3, "len": 5} and ten_tag(tg, 0) == "Bình", tg["mentions"]   # 👍 = 2 đơn vị UTF-16
    assert ten_tag(tg, 1) == "Anh Tú", tg["mentions"]
    assert tg["mentions"][2] == {"uid": ZALO_AN, "pos": None, "len": None}, "@An không có riêng trong chữ — không khớp trong @Anh Tú"
    assert srv.member_gets == ["c_nhom"], srv.member_gets
    m_tag2 = srv.add("c_nhom", "u_binh", "@An ok", mentions=["u_an"])
    await srv.push(m_tag2)
    tg2 = await want(t, "@An ok")
    assert tg2["mentions"] == [{"uid": ZALO_AN, "pos": 0, "len": 3}] and srv.member_gets == ["c_nhom"], (tg2["mentions"], srv.member_gets)
    # thành viên mới / đổi tên: conversation_changed → nạp lại tên ở lần tag sau
    NGUOI["u_binh"] = "Bình Kho"
    for ws in srv.ws:
        await ws.send_str(json.dumps({"type": "conversation_changed", "conversation_id": "c_nhom"}))
    await asyncio.sleep(0.3)
    m_tag3 = srv.add("c_nhom", "u_an", "@Bình Kho xem giúp", mentions=["u_binh"])
    await srv.push(m_tag3)
    tg3 = await want(t, "@Bình Kho xem giúp")
    assert tg3["mentions"] == [{"uid": binh, "pos": 0, "len": 9}] and srv.member_gets == ["c_nhom", "c_nhom"], (tg3["mentions"], srv.member_gets)
    NGUOI["u_binh"] = "Bình"
    # máy chủ mới trả mention_tags (đúng chuỗi "@…" người gửi / trợ lý viết, vd "@chị Bình" khác tên hiển thị) → dò theo chuỗi đó trước
    m_tag4 = srv.add("c_nhom", "u_an", "nhờ @chị Bình xem", mentions=["u_binh"], mention_tags=[{"user_id": "u_binh", "text": "@chị Bình"}])
    await srv.push(m_tag4)
    tg4 = await want(t, "nhờ @chị Bình xem")
    assert tg4["mentions"] == [{"uid": binh, "pos": 4, "len": 9}] and ten_tag(tg4, 0) == "chị Bình", tg4["mentions"]
    print("ok tag trong tin đến: vị trí UTF-16 + tên, nhớ đệm thành viên, nạp lại khi conversation_changed, mention_tags")

    # Trả lời có trích + tag người: <@UID:Tên> → "@Tên" + mentions; trích → reply_to là ID tin app.
    # mentions (mục 9): ID app của từng người (máy chủ bản cũ chỉ hiểu ID — vẫn báo đẩy) + {user_id, text} với text = ĐÚNG
    # chuỗi "@…" trong chữ đã gửi (máy chủ mới lưu để app tô đúng chỗ; máy chủ cũ bỏ qua phần tử không phải chuỗi).
    r = await t.request({"op": "send", "thread_id": ZALO_NHOM, "type": "group", "message": f"<@{ZALO_AN}:An> tồn **12** bộ <react:like>",
                         "quote_msg_id": n["message_id"]})
    assert r["ok"] and r["msg_id"].isdigit(), r
    kind, conv, body = srv.posts[-1]
    assert conv == "c_nhom" and body["text"] == "@An tồn **12** bộ " and body["reply_to"] == m1["id"], body
    assert body["mentions"] == ["u_an", {"user_id": "u_an", "text": "@An"}], body["mentions"]
    assert body["client_id"].startswith("hermes-")
    # hai cách gọi cùng một người + người không đối chiếu được (không có ID app) + tag nằm ngoài phần chữ được gửi (cắt ở 8000 ký tự)
    binh_alias = t.ids.user("u_binh")
    r = await t.request({"op": "send", "thread_id": ZALO_NHOM, "type": "group",
                         "message": f"<@{ZALO_AN}:anh An> và <@{ZALO_AN}:An> nhờ <@{binh_alias}:chị Bình> và <@9999999999:Lạ> xem"})
    body = srv.posts[-1][2]
    assert body["text"] == "@anh An và @An nhờ @chị Bình và @Lạ xem", body["text"]
    assert body["mentions"] == ["u_an", "u_binh", {"user_id": "u_an", "text": "@anh An"}, {"user_id": "u_an", "text": "@An"},
                                {"user_id": "u_binh", "text": "@chị Bình"}], body["mentions"]
    assert all(x["text"] in body["text"] and x["text"].startswith("@") and 2 <= len(x["text"]) <= 100
               for x in body["mentions"] if isinstance(x, dict)), "chuỗi tag trùng từng ký tự với chữ đã gửi"
    r = await t.request({"op": "send", "thread_id": ZALO_NHOM, "type": "group", "message": "x" * 7998 + f" <@{ZALO_AN}:An>"})
    body = srv.posts[-1][2]
    assert len(body["text"]) == 8000 and body["mentions"] == ["u_an"], (len(body["text"]), body["mentions"])   # "@An" bị cắt → chỉ còn ID
    # 429 rồi 200: gửi lại CÙNG client_id → máy chủ chỉ có một tin.
    srv.fail_next = [429]
    before = len(srv.msgs["c_nhom"])
    r = await t.request({"op": "send", "thread_id": ZALO_NHOM, "type": "group", "message": "báo cáo sáng"})
    assert r["ok"], r
    cids = [p[2]["client_id"] for p in srv.posts[-2:]]
    assert cids[0] == cids[1] and len(srv.msgs["c_nhom"]) == before + 1, (cids, len(srv.msgs["c_nhom"]))
    print("ok gửi: tag, trích, 429 gửi lại cùng client_id")

    # Tin của chính trợ lý quay về qua WebSocket: is_self (adapter tự bỏ); trả lời tin của trợ lý → implicit_mention.
    mine = srv.msgs["c_nhom"][-1]
    await srv.push(mine)
    s = await want(t, "báo cáo sáng")
    assert s["is_self"] is True and s["sender_id"] == me
    m2 = srv.add("c_nhom", "u_binh", "còn nhóm kia?", reply={"id": mine["id"], "seq": mine["seq"], "sender_id": BOT, "text": "báo cáo sáng"})
    await srv.push(m2)
    q = await want(t, "còn nhóm kia?")
    assert q["implicit_mention"] is True and q["quote"]["owner_id"] == me and q["quote"]["msg"] == "báo cáo sáng", q
    assert q["sender_id"].startswith("7") and len(q["sender_id"]) == 19, "người chưa đối chiếu: bí danh số"
    print("ok tin của mình + trả lời tin trợ lý")

    # Ảnh: liên kết ký nằm trong chữ + media (bộ gom ảnh tải như URL Zalo), msg_type như Zalo.
    m3 = srv.add("c_nhom", "u_an", "ảnh lỗi", kind="file", file={"id": "f1", "name": "loi.jpg", "mime": "image/jpeg", "size": 10})
    await srv.push(m3)
    p = await want(t, "ảnh lỗi\nhttps://chat.test/api/files/f1?sig=x")
    # fetch=bridge: lõi tự tải liên kết ký bằng User-Agent của cầu nối (Cloudflare chặn Python-urllib của mô hình)
    assert p["msg_type"] == "chat.photo" and p["media"] == [{"type": "link", "url": "https://chat.test/api/files/f1?sig=x", "fetch": "bridge",
                                                             "name": "loi.jpg", "mime": "image/jpeg", "size": 10}], p
    assert p["text"] == "ảnh lỗi\nhttps://chat.test/api/files/f1?sig=x" and p["tep"]["duoi"] == "jpg"
    print("ok ảnh: liên kết ký")

    # Trùng: cùng tin tới qua WebSocket hai lần → một sự kiện.
    await srv.push(m3)
    await asyncio.sleep(0.6)
    dup = [m for m in messages([t.event_queue.get_nowait() for _ in range(t.event_queue.qsize())]) if m["text"].startswith("ảnh lỗi")]
    assert not dup, "tin trùng bị bỏ"
    print("ok chống trùng")

    # Mất nối: tin tới máy chủ lúc WebSocket đứt → nối lại / đối chiếu last_seq đọc bù đủ, đúng thứ tự, đánh dấu recovered.
    for ws in srv.ws:
        await ws.close()
    srv.ws.clear()
    lost = [srv.add("c_nhom", "u_an", f"lúc mất nối {i}") for i in range(3)]
    evs = await drain(t, lambda e: e.get("event") == "message" and e["message"]["text"] == "lúc mất nối 2", timeout=8)
    got = [m["text"] for m in messages(evs)]
    assert got == ["lúc mất nối 0", "lúc mất nối 1", "lúc mất nối 2"], got
    assert all(m.get("recovered") for m in messages(evs))
    assert t.cursor.get("c_nhom") == lost[-1]["seq"]
    print("ok đọc bù sau mất nối")

    # Tệp gửi đi: chỉ trong thư mục cho phép; chốt chặn nhóm (group-guard.json) áp như sidecar.
    ok_file = TMP / "duoc-gui" / "bao-cao-nhom.pdf"
    ok_file.write_bytes(b"%PDF-1.4 x")
    bad_file = TMP / "ngoai.pdf"
    bad_file.write_bytes(b"x")
    r = await t.request({"op": "send_attachment", "thread_id": ZALO_NHOM, "type": "group", "path": str(bad_file), "caption": ""})
    assert not r["ok"] and "ngoài thư mục" in r["error"], r
    (TMP / "group-guard.json").write_text(json.dumps({"phien_ban": 1, "nhom": {ZALO_NHOM: {"ten": "Nhóm Thử", "tep": ["^bao-cao-nhom"]}}}), encoding="utf-8")
    other = TMP / "duoc-gui" / "so-sanh-hai-nhom.png"
    other.write_bytes(b"x")
    r = await t.request({"op": "send_attachment", "thread_id": ZALO_NHOM, "type": "group", "path": str(other), "caption": ""})
    assert not r["ok"] and r["error"].startswith("BLOCKED_BY_GROUP_GUARD"), r
    r = await t.request({"op": "send_attachment", "thread_id": ZALO_NHOM, "type": "group", "paths": [str(ok_file)], "caption": "**Kho** sáng"})
    assert r["ok"], r
    assert srv.posts[-1][0] == "file" and srv.posts[-1][2]["caption"] == "**Kho** sáng" and srv.posts[-1][2]["size"] == ok_file.stat().st_size
    print("ok gửi tệp: thư mục cho phép + chốt chặn nhóm")

    # Cảm xúc theo tên (cam-xuc.json) → emoji của app; typing; thông tin nhóm.
    r = await t.request({"op": "react", "thread_id": ZALO_NHOM, "type": "group", "msg_id": n["message_id"], "cli_msg_id": n["message_id"], "icon": "like"})
    assert r["ok"] and srv.posts[-1] == ("react", m1["id"], {"emoji": "👍"}), (r, srv.posts[-1])
    assert (await t.request({"op": "typing", "thread_id": ZALO_NHOM, "type": "group"}))["ok"]
    assert (await t.request({"op": "get_group_info", "thread_id": ZALO_NHOM}))["info"]["name"] == "Nhóm Thử"
    assert not (await t.request({"op": "list_groups"}))["ok"]
    print("ok cảm xúc, đang soạn, thông tin nhóm, lệnh Zalo-only bị từ chối")

    # Cuộc trò chuyện chưa đối chiếu (chat riêng chỉ có trên app): bí danh số "9…", gửi được theo bí danh.
    m4 = srv.add("c_dm", "u_an", "Vera ơi")
    srv.convs["c_dm"]["last_seq"] = 1
    await srv.push(m4)
    dm = await want(t, "Vera ơi")
    assert dm["chat_type"] == "dm" and dm["chat_id"].startswith("9") and len(dm["chat_id"]) == 19
    assert (await t.request({"op": "send", "thread_id": dm["chat_id"], "type": "user", "message": "dạ"}))["ok"]
    assert srv.posts[-1][1] == "c_dm"
    print("ok chat chưa đối chiếu: bí danh số")

    # Từ đây tắt đối chiếu định kỳ (vòng đang ngủ 999 giây) để chỉ WebSocket / nối lại mang tin — kiểm đúng đường cần kiểm.
    t.reconcile_s = 999
    await asyncio.sleep(0.7)
    # Tin tới KHÔNG theo thứ tự seq (fanout của máy chủ không theo thứ tự): cả hai đều tới, không mất tin seq nhỏ hơn.
    a11 = srv.add("c_nhom", "u_an", "thứ tự A")
    b12 = srv.add("c_nhom", "u_binh", "thứ tự B")
    await srv.push(b12)
    await want(t, "thứ tự B")
    await srv.push(a11)
    await want(t, "thứ tự A")
    # Fanout của một tin bị mất (chỉ tin sau tới): lần nối lại sau đọc bù tin bị lỡ (con trỏ không nhảy qua chỗ trống).
    lo = srv.add("c_nhom", "u_an", "tin fanout bị mất")
    sau = srv.add("c_nhom", "u_an", "tin sau đó")
    await srv.push(sau)
    await want(t, "tin sau đó")
    assert t.cursor.get("c_nhom") == lo["seq"] - 1, "chỗ trống còn giữ"
    for ws in srv.ws:
        await ws.close()
    srv.ws.clear()
    await want(t, "tin fanout bị mất", timeout=8)
    assert t.cursor.get("c_nhom") == sau["seq"], (t.cursor.get("c_nhom"), sau["seq"])
    print("ok tin sai thứ tự + tin fanout bị mất không bị bỏ")

    # Hai tin CÙNG chữ gửi hai lần là hai tin (không gộp theo nội dung).
    before = len(srv.msgs["c_nhom"])
    for _ in range(2):
        assert (await t.request({"op": "send", "thread_id": ZALO_NHOM, "type": "group", "message": "Dạ em nhận rồi ạ."}))["ok"]
    assert len(srv.msgs["c_nhom"]) == before + 2
    print("ok hai tin cùng chữ không bị nuốt")

    # Nối lại NHANH khi danh sách last_seq trong bộ nhớ đã cũ (đối chiếu định kỳ chưa tới lượt): đọc bù vẫn đủ.
    for ws in srv.ws:
        await ws.close()
    srv.ws.clear()
    nhanh = [srv.add("c_nhom", "u_an", f"lúc đứt nhanh {i}") for i in range(2)]
    evs = await drain(t, lambda e: e.get("event") == "message" and e["message"]["text"] == "lúc đứt nhanh 1", timeout=8)
    assert [m["text"] for m in messages(evs) if m["text"].startswith("lúc đứt nhanh")] == ["lúc đứt nhanh 0", "lúc đứt nhanh 1"]
    print("ok nối lại nhanh với last_seq cũ")
    await t.stop()

    # Gateway tắt lúc có cuộc trò chuyện MỚI với trợ lý: lần chạy sau (con trỏ đã có) đọc tin mới của cuộc trò chuyện đó;
    # cuộc trò chuyện mới mà tin đã cũ (vd vừa thêm trợ lý vào nhóm có lịch sử) thì không phát lại lịch sử.
    srv.msgs["c_moi"] = []
    srv.convs["c_moi"] = {"id": "c_moi", "kind": "dm", "name": "Bình"}
    srv.add("c_moi", "u_binh", "nhắn lúc gateway tắt")
    srv.msgs["c_cu"] = []
    srv.convs["c_cu"] = {"id": "c_cu", "kind": "group", "name": "Nhóm cũ"}
    srv.add("c_cu", "u_an", "lịch sử từ năm ngoái", created_at=1_700_000_000_000)
    t3 = workchat.WorkchatTransport(base, "bot_khoa", state=TMP / "state", identity_map=idm)
    await t3.start()
    assert (await t3.request({"op": "connect", "role": "gateway"}))["ok"]
    got = messages(await drain(t3, lambda e: e.get("event") == "message" and e["message"]["text"] == "nhắn lúc gateway tắt", timeout=5))
    assert not any(m["text"] == "lịch sử từ năm ngoái" for m in got)
    await asyncio.sleep(0.5)
    rest = messages([t3.event_queue.get_nowait() for _ in range(t3.event_queue.qsize())])
    assert not any(m["text"] == "lịch sử từ năm ngoái" for m in rest), "không phát lại lịch sử cũ"
    await t3.stop()
    print("ok cuộc trò chuyện mới lúc gateway tắt")

    # Kết nối nửa sống (không còn pong): tự đóng và nối lại.
    srv.no_pong = True
    t4 = workchat.WorkchatTransport(base, "bot_khoa", state=TMP / "state4", identity_map=idm)
    t4.ping_s, t4.pong_grace_s = 0.2, 0.1
    await t4.start()
    assert (await t4.request({"op": "connect", "role": "gateway"}))["ok"]
    await drain(t4, lambda e: e.get("event") == "reconnecting", timeout=5)
    await t4.stop()
    srv.no_pong = False
    print("ok không có pong → nối lại")

    # Gửi một lần (lịch gửi / hermes send) vào cuộc trò chuyện MỚI chưa có tin nào: bộ vận chuyển mới tinh, chỉ thấy qua danh sách
    # (sự cố thật "không thấy cuộc trò chuyện của chat …" vì bí danh chỉ ghi khi có tin đầu).
    srv.msgs["c_trong"] = []
    srv.convs["c_trong"] = {"id": "c_trong", "kind": "dm", "name": "Ý"}
    t5 = workchat.WorkchatTransport(base, "bot_khoa", state=TMP / "state5", identity_map=idm)
    await t5.start()
    assert (await t5.request({"op": "connect", "listen": False}))["ok"]
    r = await t5.request({"op": "send", "thread_id": numeric_alias("9", "c_trong"), "type": "user", "message": "báo cáo sáng"})
    assert r["ok"] and srv.posts[-1][1] == "c_trong", (r, srv.posts[-1])
    await t5.stop()
    print("ok gửi vào cuộc trò chuyện mới chưa có tin")

    # Khoá bị từ chối (sai IP / thu hồi) → auth_failure, không thử lại dồn dập.
    srv.deny_ws = True
    t2 = workchat.WorkchatTransport(base, "bot_khoa", state=TMP / "state2", identity_map=idm)
    await t2.start()
    assert (await t2.request({"op": "connect", "role": "gateway"}))["ok"]
    await drain(t2, lambda e: e.get("event") == "auth_failure", timeout=5)
    await t2.stop()
    print("ok khoá bị từ chối → auth_failure")
    await runner.cleanup()
    print("KẾT QUẢ: test_workchat_transport PASS")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    asyncio.run(main())
