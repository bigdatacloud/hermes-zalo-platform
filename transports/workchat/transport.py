"""Bộ vận chuyển của kênh workchat: trợ lý Hermes trò chuyện trong ứng dụng chat nội bộ (máy chủ HTTPS)
thay cho Zalo. Trước đây là ``chat_noibo.py`` (``ChatNoiboTransport`` …) — tên cũ vẫn dùng được qua shim ``chat_noibo.py``.

Cách làm: ``ZaloUserAdapter`` nói chuyện với sidecar Node bằng một giao thức JSON nhỏ (lệnh ``connect`` ``send`` ``send_attachment``
``react`` ``typing`` ``get_group_info`` ``ping``; sự kiện ``message`` với tin đã chuẩn hoá). ``WorkchatTransport`` nói ĐÚNG giao
thức đó nhưng gọi API của máy chủ chat (HTTPS + WebSocket, khoá trợ lý ở header), nên toàn bộ logic Python của adapter (bộ lọc trước
mô hình, khối ngữ cảnh, công cụ theo nhóm, gom ảnh, chụp tin nhóm, sổ chat, xử lý bù…) dùng lại nguyên. Thoả ``core.transport.Transport``.

ID: adapter + cấu hình + sổ chat + xử lý bù đều giả định ID SỐ kiểu Zalo. Bộ vận chuyển dịch ở ranh giới (``core.identity``):
- cuộc trò chuyện đã đối chiếu (``identity-map.json`` ``groups``: ID Zalo → ID app) dùng LUÔN ID Zalo cũ → cấu hình theo nhóm không đổi,
  route Hermes là ``workchat:<ID Zalo cũ>`` (khoá nền tảng cũ ``chat-noibo``); cuộc trò chuyện chưa đối chiếu dùng bí danh số tất định ``9`` + 18 chữ số;
- người: ``identity-map.json`` ``users`` (ID Zalo → ID app) hoặc bí danh ``7`` + 18 số; mã tin: bí danh ``8`` + 18 số.
Bảng bí danh ↔ ID app nằm ở sqlite trong thư mục trạng thái (``WORKCHAT_STATE_DIR``, mặc định ``<HERMES_HOME>/workchat``; thư mục cũ
``<HERMES_HOME>/chat-noibo`` được gateway dời sang lần đầu — ``state_dir``).

Không mất tin: con trỏ ``seq`` từng cuộc trò chuyện lưu đĩa; nối lại và mỗi ``WORKCHAT_RECONCILE_S`` giây đối chiếu ``last_seq`` để đọc
bù (``GET …/messages?after=``). Gửi đi mang ``client_id`` ổn định, 429 / 5xx thì chờ rồi gửi lại cùng ``client_id``.

Cấu hình (biến môi trường, không ghi cứng nơi dùng; tên cũ ``CHAT_NOIBO_*`` vẫn đọc được qua ``core.settings.env`` kèm một dòng WARNING):
``WORKCHAT_URL``, ``WORKCHAT_TOKEN`` (bí mật; tên cũ ``CHAT_NOIBO_BOT_TOKEN``), ``WORKCHAT_STATE_DIR``, ``WORKCHAT_IDENTITY_MAP`` (tên cũ
``CHAT_NOIBO_DOI_CHIEU``), ``WORKCHAT_ALLOWED_UPLOAD_DIRS``, ``WORKCHAT_RECONCILE_S``, ``WORKCHAT_PING_S``, ``WORKCHAT_NEW_CONV_MAX_AGE_S``.

Mô-đun nạp được cả hai đường: ``from .transports.workchat.transport import ...`` (trong gói Hermes) và ``from transports.workchat.transport
import ...`` (test nạp phẳng, gốc repo đã nằm trên sys.path).
"""
from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

try:
    from ...core.identity import AliasStore, IdentityMap
    from ...core.reactions import read_table as _read_reaction_table, table_path as _reaction_table_path
    from ...core.settings import env
    from ...features.outbound_guard import check_outbound
    from ...features import outbound_deny as _outbound_deny
    from ...features import so_gui_di
    from . import TOKEN_ENV, URL_ENV
except ImportError:  # nạp phẳng: gốc repo nằm trên sys.path
    from core.identity import AliasStore, IdentityMap  # type: ignore
    from core.reactions import read_table as _read_reaction_table, table_path as _reaction_table_path  # type: ignore
    from core.settings import env  # type: ignore
    from features.outbound_guard import check_outbound  # type: ignore
    from features import outbound_deny as _outbound_deny  # type: ignore
    from features import so_gui_di  # type: ignore
    from transports.workchat import TOKEN_ENV, URL_ENV  # type: ignore

logger = logging.getLogger(__name__)

# Gốc plugin (cha của thư mục transports/). Bảng cảm xúc đọc ở features/reactions.json (core/reactions.py) — không cần thư mục sidecar/ của Zalo.
PLUGIN_ROOT = Path(__file__).resolve().parents[2]

PLATFORM = "workchat"
# Khoá nền tảng cũ. Route ``platform: chat-noibo`` còn sót trong config.yaml bị BỎ kèm một dòng ERROR (adapter.py);
# thư mục trạng thái cũ ``<HERMES_HOME>/chat-noibo`` được dời sang tên mới (state_dir).
LEGACY_PLATFORM = "chat-noibo"
MENTION_TOKEN_RE = re.compile(r"<@(\d{6,25}):([^<>:\r\n*_~\[\]]{1,60})>")
REACT_TOKEN_RE = re.compile(r"<react:[^>]{1,40}>")
MSG_TYPE_BY_KIND = {"image": "chat.photo", "voice": "chat.voice", "video": "chat.video.msg", "file": "share.file"}
MEMBER_NAMES_TTL_S = 600.0     # nhớ tên thành viên (dò vị trí tag trong tin đến) chừng này giây
MEMBER_NAMES_RETRY_S = 30.0    # người được tag chưa có trong bản nhớ: nạp lại tối đa một lần / chừng này giây


def _cfg(new: str, *legacy: str, default: str = "") -> str:
    """Biến cấu hình của kênh: tên mới trước, tên cũ (``CHAT_NOIBO_*``) còn đọc được kèm một WARNING; rỗng coi như chưa đặt."""
    return (env(new, *legacy) or default).strip()


def _home() -> Path:
    return Path(_cfg("HERMES_HOME", default="/opt/data"))


def state_dir(migrate: bool = False) -> Path:
    """Thư mục trạng thái (con trỏ seq ``con-tro.json``, bí danh ``ids.db``). ``WORKCHAT_STATE_DIR`` (tên cũ ``CHAT_NOIBO_STATE_DIR``) đặt
    thì dùng đúng đường đó, không dời gì. Mặc định ``<HERMES_HOME>/workchat``; chỉ còn thư mục cũ ``<HERMES_HOME>/chat-noibo`` thì:

    - ``migrate=True`` (gateway — đường nghe tin, dựng adapter): ĐỔI TÊN thư mục cũ sang mới (cùng ổ đĩa, nguyên tử), giữ con trỏ + bí danh;
      một WARNING. Đổi tên hỏng mà thư mục mới vẫn chưa có → dùng thư mục cũ tại chỗ (ERROR), không bao giờ mở thư mục rỗng thay
      (mất con trỏ = mất / phát lại tin).
    - ``migrate=False`` (bộ gửi một lần: cron, ``hermes send``): dùng thư mục cũ TẠI CHỖ — gateway bản cũ có thể còn chạy và đang giữ ids.db.
    """
    explicit = _cfg("WORKCHAT_STATE_DIR", "CHAT_NOIBO_STATE_DIR")
    p = Path(explicit) if explicit else _default_state_dir(migrate)
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


_both_state_dirs_warned = False


def _default_state_dir(migrate: bool) -> Path:
    global _both_state_dirs_warned
    new, old = _home() / PLATFORM, _home() / LEGACY_PLATFORM
    if new.exists():
        if old.exists() and not _both_state_dirs_warned:
            _both_state_dirs_warned = True
            logger.warning("%s: both state dirs exist, using %s (old %s left untouched — remove it once checked)", PLATFORM, new, old)
        return new
    if not old.exists():
        return new
    if not migrate:
        return old
    try:
        os.rename(old, new)
    except OSError as exc:
        if new.exists():   # tiến trình khác vừa dời
            return new
        logger.error("%s: could not move state dir %s → %s (%s) — using the old dir in place", PLATFORM, old, new, exc)
        return old
    logger.warning("moved state dir %s → %s", old, new)
    return new


def default_identity_map() -> IdentityMap:
    """Tệp đối chiếu mặc định. ``WORKCHAT_IDENTITY_MAP`` (tên cũ ``CHAT_NOIBO_DOI_CHIEU``) đặt thì là đường tường minh, đọc đúng tệp đó;
    không đặt thì ``identity-map.json`` cạnh plugin, tên cũ ``doi-chieu.json`` làm dự phòng (một WARNING)."""
    explicit = _cfg("WORKCHAT_IDENTITY_MAP", "CHAT_NOIBO_DOI_CHIEU")
    if explicit:
        return IdentityMap(Path(explicit))
    return IdentityMap(PLUGIN_ROOT / "identity-map.json", PLUGIN_ROOT / "doi-chieu.json")


class SeqCursor:
    """Con trỏ đã nhận của từng cuộc trò chuyện: ``base`` = mọi seq <= base đã nhận (tiền tố liền mạch) + ``seen`` = các seq > base đã
    nhận (tin tới không theo thứ tự — fanout của máy chủ là cố gắng tối đa, không theo seq). Đọc bù luôn đi từ ``base``. Ghi nguyên tử."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.base: Dict[str, int] = {}
        self.seen: Dict[str, set] = {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            for k, v in raw.items():
                if isinstance(v, dict):
                    self.base[str(k)] = int(v.get("base", 0))
                    self.seen[str(k)] = {int(x) for x in v.get("seen", [])}
                else:   # dạng cũ: một số
                    self.base[str(k)] = int(v)
        except Exception:  # noqa: BLE001 — chưa có / hỏng: lần chạy đầu (không phát lại lịch sử)
            pass
        self.fresh = not self.base

    def get(self, conv_id: str) -> Optional[int]:
        return self.base.get(conv_id)

    def has(self, conv_id: str, seq: int) -> bool:
        b = self.base.get(conv_id)
        return b is not None and (seq <= b or seq in self.seen.get(conv_id, ()))

    def mark(self, conv_id: str, seq: int) -> None:
        if self.has(conv_id, seq):
            return
        b = self.base.get(conv_id, 0)
        seen = self.seen.setdefault(conv_id, set())
        seen.add(seq)
        while b + 1 in seen:
            b += 1
            seen.discard(b)
        self.base[conv_id] = b
        self._save()

    def skip_to(self, conv_id: str, seq: int) -> None:
        """Mọi seq <= seq coi như đã nhận (seq không còn trên máy chủ, hoặc lịch sử không phát lại)."""
        if seq <= self.base.get(conv_id, -1):
            return
        b = seq
        seen = {x for x in self.seen.get(conv_id, set()) if x > b}
        while b + 1 in seen:
            b += 1
            seen.discard(b)
        self.base[conv_id] = b
        self.seen[conv_id] = seen
        self._save()

    def _save(self) -> None:
        data = {k: {"base": v, "seen": sorted(self.seen.get(k, ()))} for k, v in self.base.items()}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.path)


class _FakeProc:
    """Adapter đọc ``proc.pid`` / ``proc.returncode`` khi ghi lý do sidecar chết; bộ vận chuyển không có tiến trình con."""

    def __init__(self) -> None:
        self.pid = os.getpid()
        self.returncode: Optional[int] = None


class WorkchatApi:
    """Ranh giới HTTP: mọi lời gọi tới máy chủ chat đi qua đây (khoá ở header, không bao giờ ở URL / log)."""

    def __init__(self, base: str, token: str, session=None) -> None:
        self.base = base.rstrip("/")
        self._token = token
        self._session = session

    async def _s(self):
        if self._session is None or self._session.closed:
            import aiohttp

            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120))
        return self._session

    def headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        h = {"authorization": f"Bearer {self._token}"}
        h.update(extra or {})
        return h

    async def call(self, method: str, path: str, *, body: Any = None, data: Any = None, headers: Optional[Dict[str, str]] = None,
                   retries: int = 6, retry_5xx: bool = True, retry_network: bool = True) -> Tuple[int, Any]:
        """Trả (mã, JSON). 429 / 5xx / lỗi mạng: chờ 1-2-4-8 giây rồi thử lại CÙNG yêu cầu (gửi tin có client_id nên không ra hai tin)."""
        s = await self._s()
        delay = 1.0
        for attempt in range(retries + 1):
            try:
                kw: Dict[str, Any] = {"headers": self.headers(headers)}
                if body is not None:
                    kw["json"] = body
                if data is not None:
                    kw["data"] = data() if callable(data) else data
                async with s.request(method, self.base + path, **kw) as r:
                    try:
                        j = await r.json(content_type=None)
                    except Exception:  # noqa: BLE001
                        j = {}
                    if (r.status == 429 or (retry_5xx and r.status >= 500)) and attempt < retries:
                        # 429: máy chủ giới hạn 30 tin / phút / cuộc trò chuyện — chờ tới ~1 phút (sidecar chờ tới 110 giây).
                        await asyncio.sleep(delay)
                        delay = min(delay * 2, 20.0)
                        continue
                    return r.status, j
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                if attempt >= retries or not retry_network:
                    return 0, {"error": "network", "message": f"{type(exc).__name__}: {exc}"}
                await asyncio.sleep(delay)
                delay *= 2
        return 0, {"error": "network"}

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()


# Cùng luật với UPLOAD_DENY_RE của sidecar/sidecar.js: tệp bí mật / cơ sở dữ liệu không bao giờ được gửi ra chat.
_UPLOAD_DENY = re.compile(r"^\..*|^(credentials?|auth|cookies?|tokens?|secrets?|id_(rsa|dsa|ecdsa|ed25519))([\W_][^.]*)?(\.(json|ya?ml|txt|env))?$|^config\.ya?ml$"
                          r"|\.(env|pem|key|p12|pfx|db|sqlite3?)(-wal|-shm|-journal)?$", re.I)


def _allowed_upload(path: str) -> Optional[str]:
    """Như assertAllowedUploadPath của sidecar: chỉ gửi tệp thường nằm dưới thư mục cho phép (mặc định HERMES_HOME)."""
    roots = [Path(r).resolve() for r in (_cfg("WORKCHAT_ALLOWED_UPLOAD_DIRS", "CHAT_NOIBO_ALLOWED_UPLOAD_DIRS") or str(_home())).split(os.pathsep) if r]
    try:
        p = Path(path).resolve(strict=True)
    except OSError:
        return f"tệp không tồn tại: {Path(path).name}"
    if not p.is_file():
        return f"không phải tệp thường: {p.name}"
    if not any(p == r or r in p.parents for r in roots):
        return f"tệp ngoài thư mục cho phép: {p.name}"
    if _UPLOAD_DENY.search(p.name) or _UPLOAD_DENY.search(Path(path).name):
        return f"tên tệp giống tệp bí mật / cơ sở dữ liệu, không gửi: {p.name}"
    return None


def _files_of(m: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Các tệp của tin theo thứ tự: máy chủ mới trả ``files``; tin cũ chỉ có ``file``."""
    fs = m.get("files")
    if isinstance(fs, list):
        return [f for f in fs if isinstance(f, dict) and f.get("id")]
    f = m.get("file")
    return [f] if isinstance(f, dict) and f.get("id") else []


def _kind_of(f: Dict[str, Any]) -> str:
    mime = str(f.get("mime") or "")
    return "voice" if f.get("duration_ms") is not None else "image" if mime.startswith("image/") else "video" if mime.startswith("video/") else "file"


def _msg_type_of(files: List[Dict[str, Any]]) -> str:
    """Loại tin cho lõi: không tệp = chữ; mọi tệp cùng một loại thì theo loại đó; lẫn nhiều loại = tệp."""
    kinds = {_kind_of(f) for f in files}
    if not kinds:
        return "webchat"
    return MSG_TYPE_BY_KIND[kinds.pop()] if len(kinds) == 1 else MSG_TYPE_BY_KIND["file"]


# Mã nhóm ảnh của app cũ trong client_id (app/lib/store.dart kAlbumClientId): ảnh cùng một lần chọn mang chung `al<12 hex>~<thứ tự>`.
_ALBUM_CLIENT_ID = re.compile(r"^al([0-9a-f]{12})~(\d{1,2})$")


def _batch_of(m: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Khai báo "một lần gửi" của tin máy chủ → ``{"id", "index", "total"}`` cho lõi; không có → None (tin đi như cũ).
    Máy chủ mới trả ``batch`` (app gắn lúc bấm Gửi, có tổng số phần). App cũ chỉ đánh dấu nhóm ảnh qua client_id, không có tổng."""
    b = m.get("batch")
    if isinstance(b, dict) and isinstance(b.get("id"), str):
        return {"id": b["id"], "index": b.get("index"), "total": b.get("total")}
    mm = _ALBUM_CLIENT_ID.match(str(m.get("client_id") or ""))
    if mm:
        return {"id": "al" + mm.group(1), "index": int(mm.group(2)), "total": None}
    return None


def _client_id() -> str:
    """client_id mới cho MỖI lần gửi logic; thử lại bên trong WorkchatApi.call dùng lại cùng thân yêu cầu nên máy chủ không ra hai tin.
    Hai tin cùng chữ gửi hai lần vẫn là hai tin (không gộp theo nội dung)."""
    return "hermes-" + os.urandom(16).hex()


class WorkchatTransport:
    """Thay ``ZaloSidecarTransport`` của adapter Zalo: cùng giao diện (``core.transport.Transport``: ``start`` ``request`` ``event_queue``
    ``alive`` ``is_current`` ``reap`` ``stop``, thêm ``proc``) và cùng giao thức lệnh / sự kiện, nhưng nói chuyện với máy chủ chat."""

    def __init__(self, base: Optional[str] = None, token: Optional[str] = None, *, state: Optional[Path] = None,
                 identity_map: Optional[IdentityMap] = None, ws_connect=None) -> None:
        self.base = (base or _cfg(*URL_ENV)).rstrip("/")
        self._token = token if token is not None else _cfg(*TOKEN_ENV)
        self._state = state or state_dir()
        self.identity_map = identity_map if identity_map is not None else default_identity_map()
        self.event_queue: asyncio.Queue = asyncio.Queue()
        self.proc: Optional[_FakeProc] = None
        self.api: Optional[WorkchatApi] = None
        self.ids: Optional[AliasStore] = None
        self.cursor: Optional[SeqCursor] = None
        self.self_user: Optional[str] = None
        self.self_name = ""
        self._convs: Dict[str, Dict[str, Any]] = {}
        # Tên hiển thị thành viên theo cuộc trò chuyện (dò vị trí tag trong tin đến): conv → (lúc nạp, {ID tài khoản: tên}).
        self._member_names: Dict[str, Tuple[float, Dict[str, str]]] = {}
        self._tasks: List[asyncio.Task] = []
        self._ws_connect = ws_connect
        self._listen = False
        self._take_lock = asyncio.Lock()
        self._last_pong = 0.0
        # Cuộc trò chuyện mới lúc gateway tắt: chỉ phát lại tin trong chừng này giây (không phát cả lịch sử nhóm vừa thêm trợ lý).
        self.new_conv_max_age_s = float(_cfg("WORKCHAT_NEW_CONV_MAX_AGE_S", "CHAT_NOIBO_NEW_CONV_MAX_AGE_S", default="1800") or 1800)
        self.reconcile_s = float(_cfg("WORKCHAT_RECONCILE_S", "CHAT_NOIBO_RECONCILE_S", default="60") or 60)
        self.ping_s = float(_cfg("WORKCHAT_PING_S", "CHAT_NOIBO_PING_S", default="30") or 30)
        self.pong_grace_s = 10.0

    # -------------------------------------------------------------- giao diện Transport (core.transport)
    async def start(self) -> None:
        if not self.base or not self._token:
            raise RuntimeError(f"{PLATFORM}: thiếu {URL_ENV[0]} hoặc {TOKEN_ENV[0]}")
        self._state.mkdir(parents=True, exist_ok=True)
        self.proc = _FakeProc()
        self.api = self.api or WorkchatApi(self.base, self._token)
        self.ids = self.ids or AliasStore(self._state / "ids.db", self.identity_map)
        self.cursor = self.cursor or SeqCursor(self._state / "con-tro.json")

    def alive(self) -> bool:
        return self.proc is not None

    def is_current(self, pid: Any) -> bool:
        return True

    async def reap(self, timeout: float = 2.0) -> None:
        return None

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except BaseException:  # noqa: BLE001
                pass
        self._tasks = []
        if self.api is not None:
            await self.api.close()
        self.proc = None

    async def request(self, payload: Dict[str, Any], timeout: float = 120.0) -> Dict[str, Any]:
        if self.proc is None:
            raise ConnectionError(f"{PLATFORM}: bộ vận chuyển chưa chạy")
        op = str(payload.get("op") or "")
        chan = self._outbound_denied(op, payload)
        if chan:   # cuộc trò chuyện không nhận gì từ trợ lý (outbound-deny.json): chặn TRƯỚC khi chạm máy chủ — mọi đường gửi đi qua đây
            return {"ok": False, "denied": True, "error": chan}
        handler = getattr(self, f"_op_{op}", None)
        if handler is None:
            return {"ok": False, "error": f"{PLATFORM}: không hỗ trợ lệnh {op}"}
        return await asyncio.wait_for(handler(payload), timeout=timeout)

    _OUTBOUND_OPS = ("send", "send_attachment", "react", "typing")

    def _outbound_denied(self, op: str, req: Dict[str, Any]) -> Optional[str]:
        """Lý do chặn nếu lệnh gửi (chữ / tệp / cảm xúc / đang gõ) nhắm cuộc trò chuyện trong outbound-deny.json của kênh này; không thì None.
        So cả chat_id lẫn ID cuộc trò chuyện của kênh (cảm xúc: cuộc trò chuyện của tin được thả)."""
        if op not in self._OUTBOUND_OPS:
            return None
        ids: List[Any] = []
        if op == "react":
            found = self.ids.app_msg(str(req.get("msg_id"))) if self.ids is not None else None
            if found:
                ids.append(found[1])
                if found[1] and self.ids is not None:
                    ids.append(self.ids.chat(found[1]))
        else:
            thread = str(req.get("thread_id") or "")
            ids.append(thread)
            if thread and self.ids is not None:
                ids.append(self.ids.conv(thread))
        return _outbound_deny.blocked(PLATFORM, ids)

    # -------------------------------------------------------------- lệnh
    async def _op_ping(self, req: Dict[str, Any]) -> Dict[str, Any]:
        return {"ok": True, "connected": self.self_user is not None, "listener_online": self._listen}

    async def _op_connect(self, req: Dict[str, Any]) -> Dict[str, Any]:
        st, j = await self.api.call("GET", "/api/me", retries=2)
        if st != 200:
            err = (j or {}).get("error") or f"http {st}"
            return {"ok": False, "error": f"{PLATFORM} connect: {err}", "auth_failure": st in (401, 403)}
        me = j.get("me") or {}
        self.self_user = str(me.get("user_id") or "")
        self.self_name = str(me.get("display_name") or "")
        await self._load_convs()
        listen = req.get("listen", True) is not False and req.get("role") == "gateway"
        if listen and not self._tasks:
            if self.cursor.fresh:
                # Lần chạy ĐẦU TIÊN của trợ lý: các cuộc trò chuyện đã có bắt đầu từ hiện tại (không phát lại lịch sử) — chốt TRƯỚC khi mở
                # WebSocket để tin tới ngay sau đó không bị tính là lịch sử. Cuộc trò chuyện xuất hiện sau đó đọc từ đầu (giới hạn tuổi tin).
                for conv_id, c in self._convs.items():
                    if self.cursor.get(conv_id) is None:
                        self.cursor.skip_to(conv_id, int(c.get("last_seq") or 0))
                self.cursor.fresh = False
            self._listen = True
            self._tasks.append(asyncio.create_task(self._ws_loop()))
            self._tasks.append(asyncio.create_task(self._reconcile_loop()))
        return {"ok": True, "self": {"uin": self.ids.user(self.self_user), "via": PLATFORM}}

    async def _op_get_group_info(self, req: Dict[str, Any]) -> Dict[str, Any]:
        conv = self.ids.conv(str(req.get("thread_id")))
        c = self._convs.get(conv or "")
        if c is None:
            await self._load_convs()
            c = self._convs.get(conv or "")
        if c is None:
            return {"ok": False, "error": f"{PLATFORM}: không thấy cuộc trò chuyện"}
        return {"ok": True, "info": {"name": c.get("name") or "", "member_count": c.get("member_count"), "group_id": str(req.get("thread_id"))}}

    async def _op_typing(self, req: Dict[str, Any]) -> Dict[str, Any]:
        conv = self.ids.conv(str(req.get("thread_id")))
        if not conv:
            return {"ok": False, "error": f"{PLATFORM}: không thấy cuộc trò chuyện"}
        st, j = await self.api.call("POST", f"/api/conversations/{quote(conv)}/typing", body={}, retries=0)
        return {"ok": st == 200, "error": None if st == 200 else (j or {}).get("error")}

    async def _op_react(self, req: Dict[str, Any]) -> Dict[str, Any]:
        found = self.ids.app_msg(str(req.get("msg_id")))
        emoji = _emoji_for(str(req.get("icon") or ""))
        if not found or not emoji:
            return {"ok": False, "error": f"{PLATFORM} react: không thấy tin / cảm xúc"}
        st, j = await self.api.call("POST", f"/api/messages/{quote(found[0])}/react", body={"emoji": emoji}, retries=1)
        return {"ok": st == 200, "error": None if st == 200 else (j or {}).get("error")}

    def _out_text(self, message: str) -> Tuple[str, List[Tuple[str, str]]]:
        """Token ``<@UID:Tên>`` → chữ "@Tên" + [(ID app, "@Tên")] từng lần tag (người không đối chiếu được ID app: chỉ còn chữ); bỏ token
        ``<react:…>`` còn sót. Tối đa 20 người như Zalo."""
        tags: List[Tuple[str, str]] = []

        def tag(m: "re.Match[str]") -> str:
            uid = self.ids.app_user(m.group(1))
            chu = "@" + m.group(2)
            if uid and (uid in {u for u, _ in tags} or len({u for u, _ in tags}) < 20):
                tags.append((uid, chu))
            return chu

        text = REACT_TOKEN_RE.sub("", MENTION_TOKEN_RE.sub(tag, message or ""))
        return text, tags

    @staticmethod
    def _mentions_body(text: str, tags: List[Tuple[str, str]]) -> List[Any]:
        """Trường ``mentions`` gửi máy chủ: ID app của từng người (máy chủ mọi bản đều hiểu — báo đẩy) rồi ``{user_id, text}`` cho từng chuỗi
        "@…" (máy chủ  lưu thành ``mention_tags`` để app tô đúng chỗ; máy chủ cũ bỏ qua phần tử không phải chuỗi). ``text``
        là chuỗi có thật trong chữ ĐÃ GỬI (``text`` sau mọi biến đổi + cắt độ dài), bắt đầu bằng "@", dài 2–100 — không thoả thì chỉ giữ ID."""
        ids = list(dict.fromkeys(u for u, _ in tags))
        objs, seen = [], set()
        for u, chu in tags:
            if (u, chu) not in seen and chu.startswith("@") and 2 <= len(chu) <= 100 and chu in text:
                seen.add((u, chu))
                objs.append({"user_id": u, "text": chu})
        return [*ids, *objs]

    async def _op_send(self, req: Dict[str, Any]) -> Dict[str, Any]:
        thread = str(req.get("thread_id"))
        conv = self.ids.conv(thread)
        if not conv:
            return {"ok": False, "error": f"{PLATFORM}: không thấy cuộc trò chuyện của chat " + thread}
        blocked = _group_guard(thread, self._is_group(conv), [], req.get("message") or "")
        if blocked:
            return {"ok": False, "error": blocked}
        text, tags = self._out_text(str(req.get("message") or ""))
        if not text.strip():
            return {"ok": False, "error": f"{PLATFORM}: tin rỗng"}
        body: Dict[str, Any] = {"text": text[:8000], "client_id": _client_id()}
        if tags:
            body["mentions"] = self._mentions_body(body["text"], tags)
        q = self.ids.app_msg(str(req.get("quote_msg_id"))) if req.get("quote_msg_id") else None
        if q and q[1] == conv:
            body["reply_to"] = q[0]
        st, j = await self.api.call("POST", f"/api/conversations/{quote(conv)}/messages", body=body)
        if st == 400 and "reply_to" in body:   # tin được trả lời đã bị thu hồi / không còn: gửi không trích (như sidecar)
            body.pop("reply_to")
            st, j = await self.api.call("POST", f"/api/conversations/{quote(conv)}/messages", body=body)
        if st != 200:
            return {"ok": False, "error": f"{PLATFORM} send: {(j or {}).get('error') or st}", "auth_failure": st == 401}
        m = j.get("message") or {}
        mid = self.ids.msg(str(m.get("id")), conv)
        self._ledger(req, thread, conv, [(mid, str(m.get("id") or "") or None, "chu", body["text"])])
        return {"ok": True, "msg_id": mid, "msg_ids": [mid]}

    async def _op_send_attachment(self, req: Dict[str, Any]) -> Dict[str, Any]:
        thread = str(req.get("thread_id"))
        conv = self.ids.conv(thread)
        if not conv:
            return {"ok": False, "error": f"{PLATFORM}: không thấy cuộc trò chuyện của chat " + thread}
        paths = [p for p in (req.get("paths") or [req.get("path")]) if p]
        if not paths:
            return {"ok": False, "error": "attachment path required"}
        for p in paths:
            problem = _allowed_upload(str(p))
            if problem:
                return {"ok": False, "error": f"{PLATFORM}: " + problem}
        blocked = _group_guard(thread, self._is_group(conv), [str(p) for p in paths], req.get("caption") or "")
        if blocked:
            return {"ok": False, "error": blocked}
        caption, _ = self._out_text(str(req.get("caption") or ""))
        last = None
        sent: List[Tuple[Optional[str], Optional[str], str, str]] = []   # sổ gửi đi (mã bí danh, mã app, phần, tóm tắt)
        for i, p in enumerate(paths):
            name = Path(str(p)).name
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
            q = f"?caption={quote(caption[:2000])}" if caption and i == 0 else ""
            size = os.path.getsize(p)
            st, j = await self.api.call(
                "POST", f"/api/conversations/{quote(conv)}/files{q}",
                data=lambda p=p: open(p, "rb"),   # mở lại mỗi lần thử (luồng đã đọc thì không gửi lại được)
                headers={"content-type": mime, "x-file-name": quote(name), "content-length": str(size)},
                retry_5xx=False, retry_network=False,   # tải lên không có client_id: lỗi mạng / 5xx có thể đã lưu, không gửi lại
            )
            if st == 202:   # nhóm có người ngoài: tệp chờ duyệt — đã nhận, không phải lỗi, không gửi lại
                pend = str(((j or {}).get("pending") or {}).get("id") or name)
                last = last or self.ids.msg("pending:" + pend, conv)
                sent.append((None, None, "cho_duyet", name))   # chưa thành tin → không thu hồi được
                continue
            if st != 200:
                self._ledger(req, thread, conv, sent)
                return {"ok": False, "error": f"{PLATFORM} send_attachment: {(j or {}).get('error') or st}", "auth_failure": st == 401}
            app_id = str((j.get("message") or {}).get("id") or "")
            last = self.ids.msg(app_id, conv)
            sent.append((last, app_id or None, "anh" if mime.startswith("image/") else "tep", name))
        self._ledger(req, thread, conv, sent)
        return {"ok": True, "msg_id": last, "msg_ids": [m for m, _, _, _ in sent if m]}

    def _ledger(self, req: Dict[str, Any], thread: str, conv: str, parts: List[Tuple[Optional[str], Optional[str], str, str]]) -> None:
        """Sổ gửi đi: một dòng ``gui`` mỗi tin đã tới máy chủ (mã bí danh + mã app để thu hồi). Lỗi ghi chỉ cảnh báo."""
        if not parts:
            return
        try:
            meta, luot, kieu = so_gui_di.meta_of(req), so_gui_di.new_luot(), "group" if self._is_group(conv) else "user"
            rows = [so_gui_di.gui_line(PLATFORM, chat_id=thread, kieu=kieu, ma_tin=mid, phan=phan, thu_tu=i, luot=luot, meta=meta,
                                       tom=tom, ma_tin_app=app, conv=conv) for i, (mid, app, phan, tom) in enumerate(parts)]
            if not so_gui_di.append_lines(rows, PLATFORM):
                logger.warning("%s: sổ gửi đi không ghi được (%s) — tin đã gửi nhưng không thu hồi được bằng lệnh", PLATFORM, so_gui_di.so_dir())
        except Exception as exc:  # noqa: BLE001 — sổ là phụ, không làm hỏng lệnh gửi
            logger.warning("%s: sổ gửi đi lỗi (%s)", PLATFORM, type(exc).__name__)

    def _is_group(self, conv_id: str) -> bool:
        return (self._convs.get(conv_id) or {}).get("kind") == "group"

    # -------------------------------------------------------------- nhận tin
    async def _load_convs(self) -> None:
        st, j = await self.api.call("GET", "/api/conversations", retries=2)
        if st != 200:
            return
        for c in j.get("conversations") or []:
            cid = str(c.get("id"))
            self._convs[cid] = c
            if self.ids is not None and cid:
                self.ids.chat(cid)   # ghi bí danh ngay: gửi được vào cuộc trò chuyện mới chưa có tin (lịch gửi, hermes send)

    async def _ws_loop(self) -> None:
        backoff = 1.0
        attempt = 0
        while True:
            try:
                await self._ws_once()
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except _AuthDead as exc:
                self.event_queue.put_nowait({"event": "auth_failure", "error": str(exc)})
                return
            except Exception as exc:  # noqa: BLE001
                self.event_queue.put_nowait({"event": "warning", "error": f"{PLATFORM} WebSocket: {type(exc).__name__}: {exc}"})
            attempt += 1
            self.event_queue.put_nowait({"event": "reconnecting", "attempt": attempt, "delay_ms": int(backoff * 1000)})
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    async def _ws_once(self) -> None:
        url = self.base.replace("https://", "wss://").replace("http://", "ws://") + "/api/ws"
        connect = self._ws_connect
        if connect is None:
            s = await self.api._s()
            connect = lambda: s.ws_connect(url, headers=self.api.headers(), heartbeat=None)  # noqa: E731
        try:
            ws_cm = connect()
            ws = await ws_cm.__aenter__() if hasattr(ws_cm, "__aenter__") else await ws_cm
        except Exception as exc:  # noqa: BLE001
            status = getattr(exc, "status", None)
            if status in (401, 403):
                raise _AuthDead(f"{PLATFORM}: máy chủ từ chối khoá trợ lý (http {status})") from exc
            raise
        self._last_pong = asyncio.get_running_loop().time()
        pinger = asyncio.create_task(self._pinger(ws))
        try:
            async for raw in ws:
                data = getattr(raw, "data", raw)
                if data == "pong":
                    self._last_pong = asyncio.get_running_loop().time()
                    continue
                if not isinstance(data, str):
                    continue
                try:
                    ev = json.loads(data)
                except ValueError:
                    continue
                t = ev.get("type")
                if t == "hello":
                    self.event_queue.put_nowait({"event": "listener_connected"})
                    await self._load_convs()   # last_seq MỚI trước khi đọc bù (tin tới trong lúc đứt)
                    await self._catch_up()
                elif t == "message" and isinstance(ev.get("message"), dict):
                    await self._take(ev["message"], recovered=False)
                elif t == "conversation_changed":
                    cid = str(ev.get("conversation_id") or "")
                    if cid:   # thành viên vào / ra, đổi tên: nạp lại tên ở lần tag sau
                        self._member_names.pop(cid, None)
                    else:
                        self._member_names.clear()
                    await self._load_convs()
                elif t == "revoked":
                    raise _AuthDead(f"{PLATFORM}: khoá trợ lý đã bị thu hồi")
        finally:
            pinger.cancel()
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
        self.event_queue.put_nowait({"event": "closed", "code": getattr(ws, "close_code", None), "reason": "ws closed"})

    async def _pinger(self, ws) -> None:
        """Nhịp ``ping`` (máy chủ ghi presence, đáp ``pong``). Quá 2 nhịp + 10 giây không có ``pong`` = kết nối nửa sống (NAT cắt):
        đóng để vòng ngoài nối lại; gửi lỗi cũng đóng."""
        loop = asyncio.get_running_loop()
        try:
            while True:
                await asyncio.sleep(self.ping_s)
                if loop.time() - self._last_pong > 2 * self.ping_s + self.pong_grace_s:
                    self.event_queue.put_nowait({"event": "warning", "error": f"{PLATFORM}: không có pong — nối lại"})
                    await ws.close()
                    return
                await ws.send_str("ping")
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass

    async def _reconcile_loop(self) -> None:
        """fanout của máy chủ là cố gắng tối đa: định kỳ so last_seq với con trỏ, thiếu thì đọc bù."""
        while True:
            await asyncio.sleep(self.reconcile_s)
            try:
                await self._load_convs()
                await self._catch_up()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("%s: đối chiếu last_seq lỗi (%s)", PLATFORM, exc)

    async def _catch_up(self) -> None:
        """Đọc bù từ ``base`` (tiền tố liền mạch) tới ``last_seq`` của từng cuộc trò chuyện; tin đã nhận vượt chỗ trống thì bỏ qua."""
        for conv_id, c in list(self._convs.items()):
            last = int(c.get("last_seq") or 0)
            base = self.cursor.get(conv_id)
            new_conv = base is None
            if new_conv:
                base = 0   # cuộc trò chuyện mới (tạo / thêm trợ lý lúc gateway tắt hoặc sau khi nối): đọc phần trợ lý thấy được
            while base < last:
                st, j = await self.api.call("GET", f"/api/conversations/{quote(conv_id)}/messages?after={base}&limit=100", retries=2)
                if st != 200:
                    break
                ms = j.get("messages") or []
                if not ms:
                    self.cursor.skip_to(conv_id, last)   # seq không còn / ngoài phần được xem: không chờ mãi
                    break
                first = int(ms[0].get("seq") or 0)
                if first > base + 1:
                    self.cursor.skip_to(conv_id, first - 1)   # chỗ trống không tồn tại trên máy chủ
                for m in ms:
                    await self._take(m, recovered=True, old_ok=not new_conv)
                base = max(base, int(ms[-1].get("seq") or base))
                if len(ms) < 100:
                    break

    async def _take(self, m: Dict[str, Any], *, recovered: bool, old_ok: bool = True) -> None:
        """Một tin của máy chủ → (nếu chưa nhận) sự kiện ``message`` cho adapter. Tuần tự hoá bằng khoá: WebSocket và đọc bù không cùng
        đưa một tin hai lần."""
        conv_id = str(m.get("conversation_id") or "")
        seq = int(m.get("seq") or 0)
        async with self._take_lock:
            if self.cursor.has(conv_id, seq):
                return
            if conv_id not in self._convs:
                await self._load_convs()
            too_old = not old_ok and int(m.get("created_at") or 0) < (time.time() - self.new_conv_max_age_s) * 1000
            norm = None if too_old else await self.normalize(m, recovered=recovered)
            if norm is not None:
                self.event_queue.put_nowait({"event": "message", "message": norm})
            self.cursor.mark(conv_id, seq)

    async def normalize(self, m: Dict[str, Any], *, recovered: bool = False) -> Optional[Dict[str, Any]]:
        """Tin của máy chủ chat → đúng dạng tin chuẩn hoá của sidecar Zalo (sidecar.js normalizeInbound)."""
        if m.get("kind") == "system" or m.get("recalled"):
            return None
        conv_id = str(m.get("conversation_id"))
        c = self._convs.get(conv_id) or {}
        is_group = c.get("kind") == "group"
        sender = str(m.get("sender_id") or "")
        text = str(m.get("text") or "")
        files = _files_of(m)
        media: List[Dict[str, str]] = []
        msg_type = _msg_type_of(files)
        file_info = None
        cac_dong: List[str] = []
        for f in files:   # một tin có thể có nhiều tệp (một lần gửi = một tin): mỗi tệp một liên kết, theo thứ tự
            mime = str(f.get("mime") or "")
            kind = _kind_of(f)
            link = await self.file_link(str(f.get("id")))
            name = str(f.get("name") or "")
            if file_info is None:
                file_info = {"ten": name, "duoi": Path(name).suffix.lstrip(".").lower(), "co": f.get("size")}
            mo_ta = str(f.get("caption") or "").strip()
            if link:
                item: Dict[str, Any] = {"type": "link", "url": link}
                if kind != "voice":
                    # Liên kết ký chỉ tải được bằng User-Agent của cầu nối (Cloudflare chặn Python-urllib mô hình hay dùng): lõi tự tải về
                    # máy trợ lý và giao tệp trên máy cho gateway (features/attachment_fetch.py). Tin thoại giữ đường tải của gateway.
                    item.update(fetch="bridge", name=name, mime=mime, size=f.get("size") if isinstance(f.get("size"), int) else None)
                media.append(item)
                # Như sidecar: tiêu đề + liên kết nằm trong chữ để mô hình / bộ gom ảnh thấy (normalizeMessageContent).
                cac_dong += [x for x in (name if kind != "image" else "", f"Mô tả: {mo_ta}" if mo_ta else "", link) if x]
        text = "\n".join(x for x in (text, *cac_dong) if x)
        mentions = await self._inbound_mentions(conv_id, m, text)
        was = any(str(uid) == self.self_user for uid in m.get("mentions") or [])
        rep = m.get("reply") or None
        quote_obj = None
        implicit = False
        if rep and not rep.get("missing"):
            owner = str(rep.get("sender_id") or "")
            alias = self.ids.msg(str(rep.get("id")), conv_id)
            quote_obj = {"owner_id": self.ids.user(owner) if owner else "", "msg": str(rep.get("text") or rep.get("file_name") or ""),
                         "global_msg_id": alias, "message_id": alias, "ts": None, "attach_kind": None, "attach_title": rep.get("file_name")}
            implicit = owner == self.self_user
        mid = self.ids.msg(str(m.get("id")), conv_id)
        out = {
            "chat_id": self.ids.chat(conv_id),
            "chat_type": "group" if is_group else "dm",
            "group_name": (c.get("name") or None) if is_group else None,
            "sender_id": self.ids.user(sender),
            "sender_name": str(m.get("sender_name") or "") or self.ids.user(sender),
            "message_id": mid,
            "cli_msg_id": mid,
            "msg_type": msg_type,
            "tep": file_info,
            "is_self": sender == self.self_user,
            "text": text,
            "media": media,
            "mentions": mentions,
            "was_mentioned": was,
            "implicit_mention": implicit,
            "quote": quote_obj,
            "ts": int(m.get("created_at") or time.time() * 1000),
        }
        lan = _batch_of(m)
        if lan is not None:   # một lần gửi (chữ + nhiều ảnh / tệp): lõi gom thành MỘT lượt (features/send_batch.py)
            out["batch"] = lan
        if recovered:
            out["recovered"] = True
        return out

    async def file_link(self, file_id: str) -> Optional[str]:
        st, j = await self.api.call("POST", f"/api/files/{quote(file_id)}/link", body={}, retries=2)
        return str(j.get("url")) if st == 200 and j.get("url") else None

    async def _inbound_mentions(self, conv_id: str, m: Dict[str, Any], text: str) -> List[Dict[str, Any]]:
        """Người được tag trong tin đến → ``[{uid, pos, len}]`` như sidecar Zalo: ``pos`` / ``len`` theo đơn vị UTF-16 trong ``text``,
        tính cả "@" (lõi cắt tên ra cho dòng ``mentions:`` và ``reply_tag: related``). Máy chủ chỉ trả ID người được tag (+ ``mention_tags``
        [{user_id, text}] ở bản máy chủ mới: đúng chuỗi "@…" người gửi viết). Chuỗi dò: ``mention_tags`` trước, không có thì "@<tên hiển
        thị>" (ô gợi ý của app chèn đúng chuỗi đó) — tên thành viên nạp qua ``GET /api/conversations/:id``, nhớ đệm. Không thấy chuỗi trong
        chữ → ``pos`` / ``len`` None (như Zalo khi không có vị trí). Hỏng mạng không chặn tin."""
        ids = [str(u) for u in m.get("mentions") or []]
        if not ids:
            return []
        tags: Dict[str, List[str]] = {}
        for x in m.get("mention_tags") or []:
            if isinstance(x, dict) and isinstance(x.get("text"), str) and x.get("text", "").startswith("@"):
                tags.setdefault(str(x.get("user_id")), []).append(x["text"])
        names: Dict[str, str] = {}
        if any(u not in tags for u in ids):
            try:
                names = await self._names_of(conv_id, {u for u in ids if u not in tags})
            except Exception as exc:  # noqa: BLE001 — tên chỉ để dò vị trí; thiếu thì tag vẫn có, không tên
                logger.debug("%s: không nạp được tên thành viên %s (%s)", PLATFORM, conv_id, exc)
        wanted = [(u, tags.get(u) or (["@" + names[u]] if names.get(u) else [])) for u in ids]
        return [{"uid": self.ids.user(u), "pos": span[0] if span else None, "len": span[1] if span else None}
                for (u, _), span in zip(wanted, _mention_spans(text, [c for _, c in wanted]))]

    async def _names_of(self, conv_id: str, need: set) -> Dict[str, str]:
        """{ID tài khoản: tên hiển thị} của thành viên cuộc trò chuyện. Nhớ đệm MEMBER_NAMES_TTL_S giây (xoá khi có ``conversation_changed``);
        người cần mà chưa có trong bản nhớ (thành viên mới) → nạp lại, tối đa một lần / MEMBER_NAMES_RETRY_S giây. Nạp hỏng → giữ bản cũ."""
        hit = self._member_names.get(conv_id)
        now = time.monotonic()
        if hit and now - hit[0] < MEMBER_NAMES_TTL_S and (need <= hit[1].keys() or now - hit[0] < MEMBER_NAMES_RETRY_S):
            return hit[1]
        st, j = await self.api.call("GET", f"/api/conversations/{quote(conv_id)}", retries=1)
        if st == 200:
            names = {str(x.get("id")): str(x.get("display_name") or "") for x in (j or {}).get("members") or [] if isinstance(x, dict)}
        else:
            names = hit[1] if hit else {}
        self._member_names[conv_id] = (now, names)
        return names


def _u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def _mention_spans(text: str, candidates: List[List[str]]) -> List[Optional[Tuple[int, int]]]:
    """Mỗi người được tag một danh sách chuỗi "@…" có thể → (vị trí, độ dài) UTF-16 của lần xuất hiện đầu tiên chưa bị người khác chiếm,
    hoặc None. Chuỗi dài xét trước (không để "@An" khớp bên trong "@Anh Tú"); ký tự ngay sau chuỗi không được là chữ / số."""
    found: List[Optional[Tuple[int, int]]] = [None] * len(candidates)
    used: List[Tuple[int, int]] = []
    order = sorted(range(len(candidates)), key=lambda i: -max((len(c) for c in candidates[i]), default=0))
    for i in order:
        for cand in sorted(candidates[i], key=len, reverse=True):
            start = 0
            while cand and found[i] is None:
                j = text.find(cand, start)
                if j < 0:
                    break
                e = j + len(cand)
                if not (e < len(text) and text[e].isalnum()) and all(e <= a or j >= b for a, b in used):
                    used.append((j, e))
                    found[i] = (_u16(text[:j]), _u16(cand))
                start = j + 1
            if found[i] is not None:
                break
    return found


class _AuthDead(Exception):
    pass


# ---------------------------------------------------------------------------------------- cảm xúc + chặn nhóm
_REACTION_EMOJI: Dict[str, str] = {}


def _emoji_for(name: str) -> Optional[str]:
    """Tên cảm xúc (features/reactions.json — bảng trung lập kênh, core/reactions.py) → emoji của app (trường ``chu``)."""
    if not _REACTION_EMOJI:
        path = _reaction_table_path(PLUGIN_ROOT)
        try:
            _REACTION_EMOJI.update({k: str(v.get("chu") or "") for k, v in _read_reaction_table(path).items()})
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s: không đọc được %s (%s)", PLATFORM, path.name, exc)
    return _REACTION_EMOJI.get(name) or None


def _group_guard(chat_id: str, is_group: bool, paths: List[str], text: str) -> Optional[str]:
    """Cùng luật chặn nhóm của sidecar (group-guard.json) cho kênh workchat — xem features/outbound_guard.py. Import ở đầu tệp (không
    còn nuốt ImportError rồi gửi không chặn): thiếu module = tệp này không nạp, không phải chốt chặn tắt lặng lẽ."""
    return check_outbound(chat_id, is_group, paths, text)
