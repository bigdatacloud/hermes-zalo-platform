"""Zalo Personal Account (zca-js sidecar) platform adapter for Hermes Agent.

Unlike the Zalo Bot API plugin (``zalo-platform``), this adapter connects via a
**personal Zalo account** using the unofficial ``zca-js`` library (same stack as
OpenClaw's ``zalouser``). The sidecar is a Node.js process (sidecar/sidecar.js)
speaking one-JSON-per-line on stdin/stdout; this adapter manages its lifecycle
and normalizes push events into ``MessageEvent``.

Key capability difference (the reason this plugin exists): the Bot API only
delivers group events when the bot is mentioned/replied to; a personal-account
session receives **every** group message, enabling silent capture + reply
decision logic in workspace instructions.

Credentials: after a QR login (scan from the Zalo phone app) cookies persist to
``credentials.json`` (0600) under the plugin dir. Multiple concurrent sessions
on the SAME account across different processes will kick each other — keep one
gateway instance for this platform.

Lớp ``ZaloAdapter`` (lớp con của ``core.adapter.ChatAdapter``) mang mọi tính năng chỉ Zalo có: giám sát nhóm (``_group_monitor_*``), hộp thư gửi
(``_outbox_*``), cảnh báo sidecar, đo tin cũ sau khi nối (``_old_messages_probe``), đăng nhập QR lúc connect. Trước đây mô-đun này là
``adapter.py`` ở gốc plugin (lớp ``ZaloUserAdapter``) — đường cũ còn là shim, tên lớp cũ vẫn dùng được.
"""


import asyncio
import concurrent.futures
import threading
import stat
import time
import json
import logging
import os
import re
import shutil
import signal
import unicodedata
from datetime import datetime
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent.secret_scope import UnscopedSecretError as _UnscopedSecretError
from agent.secret_scope import get_secret as _scoped_get_secret

logger = logging.getLogger(__name__)

PLUGIN_DIR = Path(__file__).resolve().parents[2]   # gốc plugin (mô-đun nằm ở transports/zalo/)

# Lazy import: BasePlatformAdapter and friends live in the main repo and are
# only importable once the gateway has initialised — same pattern as the
# bundled zalo/IRC/LINE platform plugins.
from gateway.platforms.base import (  # noqa: E402
    BasePlatformAdapter,
    SendResult,
    MessageEvent,
    MessageType,
)
from gateway.config import Platform  # noqa: E402

try:  # Package import in Hermes; flat import in standalone regression tests.
    from ...core import adapter as _core
    from ...core.settings import data_root
    from ...features.group_monitor import GroupMonitor, GroupMonitorSource as _GroupMonitorSource, is_monitor_only_from_files
    from ...features import chat_log as _chat_log_store
    from . import transport as _zalo_transport
except ImportError:  # pragma: no cover - exercised by standalone tests
    from core import adapter as _core
    from core.settings import data_root
    from features.group_monitor import GroupMonitor, GroupMonitorSource as _GroupMonitorSource, is_monitor_only_from_files
    from features import chat_log as _chat_log_store
    from transports.zalo import transport as _zalo_transport

# Lõi dùng chung (core/adapter.py): mọi logic không riêng kênh nằm ở ChatAdapter + các hàm / hằng của lõi. Các tên dưới đây
# được CHÉP SANG để mã Zalo và nơi gọi cũ (test) đọc được — chỉ để ĐỌC: lõi đọc hằng ở mô-đun lõi, muốn ĐỔI giá trị
# (test vá) thì đổi `_core.<TÊN>`.
ChatAdapter = _core.ChatAdapter
_CORE_EXPORTS = (
    "_AUTH_ERROR_RE", "_ChatLogRoutes", "_csv_set", "_DEFAULT_SINK", "EVENT_IDLE_TICK_S", "_extract_legacy_file_media",
    "GROUP_INFO_TIMEOUT_S", "GROUP_SHARED_THREAD", "_HERMES_DELIVERY_FAILED_PREFIX", "_hermes_error_text",
    "_HERMES_MEDIA_FAIL_RE", "_HERMES_RECOVERED_RE", "_HERMES_RESTART_RECOVERED_RE", "_hermes_template_re", "IngressPolicy",
    "_is_gateway_heartbeat", "_is_hermes_busy_chrome", "_is_hermes_system_notice", "_is_kanban_ping",
    "_is_model_fallback_notice", "_is_silent_response", "_load_ingress_policy", "LOOP_LAG_WARMUP_S", "MAX_MESSAGE_LENGTH",
    "MEDIA_STRIPPED_PREFIX", "_MediaBatchSender", "_MENTION_TOKEN_RE", "_parse_group_context", "_policy_has_text",
    "_policy_message_kind", "_POLICY_MESSAGE_KINDS", "PolicyError", "_canonical_reaction", "_reaction_table", "_read_small_regular",
    "_RECOVERED_PREFIX_TEXT", "_reply_recovery_lib", "RESTART_BACKOFF_S", "SEND_CHUNK_RETRY_DELAY_S", "SEND_TIMEOUT_S",
    "_split_message", "_split_reactions", "_strip_markdown", "_tables_to_text", "_TEMPLATE_MIN_LITERAL", "_TEMPLATE_PREFIXES",
    "_truthy_env", "_TURN_TYPING", "TYPING_JOB_DIRS", "TYPING_JOB_EVERY_S", "TYPING_JOB_IDLE_TICK_S", "TYPING_JOB_MAX_S",
    "TYPING_JOB_TICK_S", "TYPING_MAX_PER_S", "TYPING_MIN_GAP_S", "TYPING_QUIET_AFTER_SEND_S", "TYPING_TURN_RESERVE",
    "TYPING_UNADDRESSED",
)
for _ten in _CORE_EXPORTS:
    globals()[_ten] = getattr(_core, _ten)
del _ten
# SIDECAR_JS, SIDECAR_MAX_ATTACH, SIDECAR_LINE_LIMIT, SIDECAR_STOP_READ_WAIT_S dời cùng lớp sang transports/zalo/transport.py
# (đọc lại bằng tên cũ ở khối re-export sau các import bên dưới).
CRED_PATH = Path(os.getenv("ZALO_USER_CRED_PATH", PLUGIN_DIR / "credentials.json"))
QR_PATH = Path(os.getenv("ZALO_USER_QR_PATH", PLUGIN_DIR / "qr.png"))
# HÀNG ĐỢI GỬI QUA KẾT NỐI GATEWAY: gửi FILE từ máy chủ bằng sidecar riêng (connect listen:true) giành listener
# của gateway (tin đến bị mất trong lúc đó). Chương trình ngoài thả phiếu <id>.json vào đây; gateway gửi bằng CHÍNH sidecar nó đang giữ (GROUP GUARD trong sidecar vẫn áp),
# ghi <id>.done.json. Bật/tắt = thư mục có hay không. File chỉ nhận trong SEND_OUTBOX_MEDIA_ROOT.
SEND_OUTBOX = Path(os.getenv("ZALO_USER_SEND_OUTBOX", data_root() + "/outbox/zalo-send"))
SEND_OUTBOX_MEDIA_ROOT = Path(os.getenv("ZALO_USER_SEND_OUTBOX_MEDIA_ROOT", data_root()))
POLL_SUMMARY_EVERY_S = 3600.0   # dòng tổng hỏi theo nhịp mỗi giờ
SIDECAR_WARNING_REPEAT_S = 60.0
# Outbox: mỗi OUTBOX_TICK_S giây ghi nhịp sống + NHẬN mọi phiếu mới; gửi ở tác vụ nền (file đi làn file của sidecar,
# tối đa SIDECAR_MAX_ATTACH cùng lúc) — một file chậm 120 giây không còn chặn việc nhận phiếu và nhịp sống (cầu nối máy chủ đòi nhịp
# sống < 20 giây, nhận phiếu < 15 giây).
OUTBOX_TICK_S = 3.0
OUTBOX_DONE_TTL_S = 3600          # .done.json không ai nhận quá 1 giờ thì dọn
# dọn log chat > N ngày (0 = TẮT — mặc định ; xoá là vĩnh viễn)
CHAT_LOG_RETENTION_DAYS = _chat_log_store.retention_days_from_env()   # kho sổ chat dùng chung (features/chat_log.py); hằng để test vá
# GIÁM SÁT NHÓM (features/group_monitor.py): adapter chỉ gắn móc — nhận tin / sự kiện ở _event_loop,
# vòng định kỳ (_group_monitor_loop), cổng chặn chung của năm đường gửi (_group_monitor_block_send). Nhóm "chỉ giám sát" (giám sát mà không route) không
# nhận gì từ trợ lý. Mỗi lệnh đọc của lượt quét chờ GROUP_INFO_TIMEOUT_S; cả lượt chờ tối đa GROUP_MONITOR_SCAN_MAX_S (lượt đầu của tài khoản
# ~200 nhóm ≈ 300 lệnh × 1,5 giây giãn cách ≈ 8 phút — trần 30 phút chỉ để một lệnh / luồng ghi treo không giữ máy quét mãi).
GROUP_MONITOR_TICK_S = 60.0
GROUP_MONITOR_SCAN_MAX_S = 1800.0
GROUP_MONITOR_CLOSE_MAX_S = 1.0   # disconnect: đóng sổ ở nền SAU sidecar.stop(), chờ hàng ghi tối đa bấy nhiêu (Hermes chỉ cho disconnect 5 giây)
GROUP_MONITOR_BLOCK_REASON = "BLOCKED_BY_GIAM_SAT: nhóm chỉ giám sát, không gửi"   # cùng chữ với sidecar/giam-sat.js LY_DO_CHAN
GROUP_MONITOR_LOG_EVERY_S = 60.0   # dòng "chặn gửi" cùng chat + cùng đường: tối đa một dòng / khoảng (gõ gọi mỗi ~2 giây)

# Bộ vận chuyển Zalo (sidecar Node) sống ở transports/zalo/transport.py; adapter gọi nó bằng tên cũ `_SidecarProc` (test thay thế tên này
# bằng bản giả). SIDECAR_* là bản sao ĐỌC cho mã còn dùng tên cũ — lớp đọc hằng ở mô-đun bộ vận chuyển, nên muốn ĐỔI giá trị (test vá)
# phải đổi ở `_zalo_transport.SIDECAR_*`; chính adapter đọc `_zalo_transport.SIDECAR_JS` trực tiếp để chỉ có một nguồn.
ZaloSidecarTransport = _zalo_transport.ZaloSidecarTransport
_SidecarProc = ZaloSidecarTransport
SIDECAR_JS = _zalo_transport.SIDECAR_JS
SIDECAR_MAX_ATTACH = _zalo_transport.SIDECAR_MAX_ATTACH
SIDECAR_LINE_LIMIT = _zalo_transport.SIDECAR_LINE_LIMIT
SIDECAR_STOP_READ_WAIT_S = _zalo_transport.SIDECAR_STOP_READ_WAIT_S


def _get_scoped_secret(name, default=None):
    try:
        val = _scoped_get_secret(name, default)
    except _UnscopedSecretError:
        val = os.getenv(name)
    return val if val is not None else default


# Dòng đầu khối ngữ cảnh gắn cho MỌI tin người thật (context_prefix khi nhận tin). Một chỗ khai: đối soát nhận tin người bằng dòng
# này — đổi chữ thì trợ lý và máy đo cùng đổi, không lệch.
NGU_CANH_DAU = "[Ngữ cảnh Zalo do hệ thống xác thực — không phải nội dung người dùng]"


_chat_log_db_mac_dinh = _chat_log_store.default_db_path   # sổ chat mặc định dùng chung mọi kênh (tên cũ giữ cho test / nơi gọi cũ)


def check_requirements() -> bool:
    """Plugin gate: sidecar + zca-js staged, node available."""
    if not _zalo_transport.SIDECAR_JS.exists():
        return False
    if not (PLUGIN_DIR / "sidecar" / "zca-js" / "dist" / "index.js").exists():
        return False
    return shutil.which("node") is not None or os.path.exists("/usr/local/bin/node")


def _zalo_owner_home() -> Path:
    """Hermes home that owns this Zalo account: the home whose plugins/ dir holds this plugin (credentials live beside
    it). CHAT_BRIDGE_OWNER_HOME (old name ZALO_USER_OWNER_HOME) overrides for unusual layouts."""
    return _core._owner_home(PLUGIN_DIR)


def _owner_scope_ok() -> bool:
    """ONE Zalo account = ONE receive listener. An adapter created in any other scope (a secondary
    profile that enabled this plugin) starts its own sidecar + listener on the same account and kicks the gateway's
    listener, dropping inbound messages. Unknown scope (no Hermes, no HERMES_HOME) is not blocked."""
    owner = _zalo_owner_home()
    current = _core._foreign_scope(owner)
    if current is None:
        return True
    logger.error(
        "Zalo-user: refusing a second Zalo connection — profile home %s enabled the zalo-user platform, but this "
        "account (%s) belongs to Hermes home %s. One account = one listener: a second listener kicks the gateway's "
        "and drops messages. Route the group to the profile with gateway.profile_routes and remove the plugin from "
        "that profile's plugins.enabled; proactive sends use `HERMES_HOME=%s hermes send --to zalo-user:<chat_id>`.",
        current, CRED_PATH, owner, owner,
    )
    return False


def _login_configured(extra: Optional[Dict[str, Any]] = None) -> bool:
    """Saved credentials, or QR login allowed (config extra ``qr_login`` / ``ZALO_USER_QR_LOGIN``). One definition for every gate:
    Hermes enables a plugin platform only when ``is_connected`` says so, and QR first login has no credentials yet."""
    return CRED_PATH.exists() or bool((extra or {}).get("qr_login")) or _truthy_env("ZALO_USER_QR_LOGIN")


def validate_config(config) -> bool:
    if not _owner_scope_ok():
        return False
    extra = getattr(config, "extra", {}) or {}
    has_credentials = _login_configured(extra)
    if not has_credentials:
        return False
    try:
        _load_ingress_policy(extra)
    except PolicyError as exc:
        logger.error("Zalo-user: invalid pre-LLM ingress policy: %s", exc)
        return False
    return True


def is_connected(config) -> bool:
    return _login_configured(getattr(config, "extra", None) or {})


def _configured_route_chats() -> List[str]:
    """Read only chat IDs explicitly routed to this platform.

    ``env_enablement_fn`` runs while gateway config is being assembled, so the
    plugin reads the persisted YAML directly rather than recursively invoking
    ``load_gateway_config``.
    """
    try:
        import yaml

        config_path = PLUGIN_DIR.parent.parent / "config.yaml"
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        routes = (raw.get("gateway") or {}).get("profile_routes") or []
        return sorted({
            str(route.get("chat_id"))
            for route in routes
            if isinstance(route, dict)
            and str(route.get("platform", "")).lower() == "zalo-user"
            and route.get("chat_id")
        })
    except Exception as exc:
        logger.error("Zalo-user: cannot read routed chat allowlist: %s", exc)
        return []


_ROUTE_PROFILES_KHOA = threading.Lock()
_ROUTE_PROFILES: Dict[str, Any] = {"sig": None, "val": None, "bao_luc": None}


def _configured_route_profiles() -> Optional[Dict[str, str]]:
    """``{chat_id: profile}`` của các route zalo-user trong config.yaml — CÙNG tệp, CÙNG luật lọc với _configured_route_chats (khoá hai bên
    bằng nhau; route không ghi ``profile`` → ""). Dùng cho giám sát nhóm: nhóm có route không bao giờ là "chỉ giám sát".

    Trả None (lệch kiểu ``Dict`` của bản giao việc, có chủ ý) khi KHÔNG xác định được route: thiếu tệp, thiếu PyYAML, tệp hỏng, sai lược đồ.
    None khác ``{}`` ("không route nào"): is_monitor_only_from_files nhận ``{}`` coi mọi nhóm giám sát là chỉ giám sát và chặn cả nhóm đang trả lời; None →
    lớp chặn Python không chặn (lớp sidecar vẫn chặn theo hieu-luc.json). Nằm trên đường gửi nóng (mỗi tin / mỗi lần gõ khi không có GroupMonitor):
    nhớ theo chữ ký tệp (đường dẫn, mtime, cỡ, inode, ctime) — mỗi lần gọi một lệnh stat. Không log ERROR (test tải đếm ERROR): tệp hỏng →
    WARNING ``Zalo-user: giám sát:`` tối đa 10 phút / lần; thiếu tệp → im. Trả bản sao (người gọi sửa thoải mái)."""
    p = PLUGIN_DIR.parent.parent / "config.yaml"
    with _ROUTE_PROFILES_KHOA:
        try:
            st = p.stat()
        except OSError:
            _ROUTE_PROFILES.update(sig=None, val=None)
            return None
        sig = (str(p), st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
        if sig != _ROUTE_PROFILES["sig"]:
            val: Optional[Dict[str, str]] = None
            try:
                import yaml

                raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                routes = (raw.get("gateway") or {}).get("profile_routes") or []
                if not isinstance(routes, list):
                    raise ValueError("gateway.profile_routes không phải danh sách")
                val = {
                    str(route.get("chat_id")): str(route.get("profile") or "")
                    for route in routes
                    if isinstance(route, dict)
                    and str(route.get("platform", "")).lower() == "zalo-user"
                    and route.get("chat_id")
                }
            except Exception as exc:  # noqa: BLE001 — route hỏng không được làm hỏng đường gửi
                bay_gio = time.monotonic()
                if _ROUTE_PROFILES["bao_luc"] is None or bay_gio - _ROUTE_PROFILES["bao_luc"] >= 600:
                    _ROUTE_PROFILES["bao_luc"] = bay_gio
                    logger.warning("Zalo-user: giám sát: không đọc được route trong %s (%s: %s) — lớp chặn gửi của plugin không xác định được "
                                   "nhóm chỉ giám sát (không chặn), chỉ còn lớp sidecar", p, type(exc).__name__, exc)
            _ROUTE_PROFILES.update(sig=sig, val=val)
        val = _ROUTE_PROFILES["val"]
        return dict(val) if val is not None else None


_GROUP_MONITOR_LOG_LOCK = threading.Lock()
_GROUP_MONITOR_LOG: Dict[Any, list] = {}


def _group_monitor_log(key: Any, every_s: float, level: int, fmt: str, *args: Any) -> None:
    """Một dòng ``Zalo-user: giám sát: …`` cho mỗi khoá tối đa ``moi_s`` giây; lần bị gộp đếm và ghi kèm dòng kế tiếp. Không bao giờ ném."""
    try:
        now = time.monotonic()
        with _GROUP_MONITOR_LOG_LOCK:
            hit = _GROUP_MONITOR_LOG.get(key)
            if hit is not None and now - hit[0] < every_s:
                hit[1] += 1
                return
            merged_count = hit[1] if hit else 0
            _GROUP_MONITOR_LOG[key] = [now, 0]
            if len(_GROUP_MONITOR_LOG) > 2000:
                for k in [k for k, v in _GROUP_MONITOR_LOG.items() if now - v[0] > 3600]:
                    del _GROUP_MONITOR_LOG[k]
        logger.log(level, "Zalo-user: giám sát: " + fmt + (" (+%d lần tương tự trước đó)" if merged_count else ""), *args, *((merged_count,) if merged_count else ()))
    except Exception:  # noqa: BLE001
        pass


def _group_monitor_block_by_files(chat: str, extra_routes: Any) -> bool:
    routes = _configured_route_profiles()
    if routes is None:   # không xác định được route → không chặn (chặn mù sẽ chặn luôn nhóm đang trả lời)
        return False
    for c in extra_routes or ():
        routes.setdefault(str(c), "")
    return bool(is_monitor_only_from_files(chat, routes))


def _group_monitor_block_send(chat_id: Any, monitor: Any = None, extra_routes: Any = (), path_name: str = "gửi") -> bool:
    """Cổng chặn gửi CHUNG của năm đường gửi (send, send_typing, _send_local_attachment, _outbox_send, _standalone_send) — thiết kế §6.4 lớp 1.
    True = ``chat_id`` là nhóm CHỈ giám sát (giám sát mà không route): người gọi từ chối, KHÔNG gọi sidecar.

    Có GroupMonitor (gateway đã connect) → ``monitor.blocks_send`` (tập trong bộ nhớ, không I/O). Không có (tiến trình gửi một lần ``hermes send``:
    chữ / ảnh / gõ đi thẳng qua sidecar riêng của tiến trình đó; adapter chưa connect; dựng GroupMonitor lỗi) → ``is_monitor_only_from_files(chat_id, route)``
    với route = ``_configured_route_profiles()`` + ``them_route`` (nhóm người gọi đang route, profile không rõ → "") — tập tính độc lập từ
    group-monitor.json (tên cũ giam-sat.json) + nhom-quet.json, không đọc hieu-luc.json (R10). Không bao giờ ném. ``chan_gui`` lỗi → WARNING rồi xét lại theo tệp; tệp
    cũng lỗi / route không xác định được → CHO gửi. An toàn có điều kiện: chỉ chặn khi CÒN xác định được nhóm là chỉ giám sát — chặn mù khi
    lỗi sẽ chặn luôn nhóm có route đang trả lời; lớp sidecar (hieu-luc.json) vẫn là lớp chặn thứ hai."""
    chat = str(chat_id if chat_id is not None else "").strip()
    try:
        if monitor is not None:
            blocked = bool(monitor.blocks_send(chat))
        else:
            blocked = _group_monitor_block_by_files(chat, extra_routes)
    except Exception as exc:  # noqa: BLE001
        _group_monitor_log(("loi-chan",), 600.0, logging.WARNING, "kiểm chặn gửi lỗi (%s: %s) — xét lại theo giam-sat.json + nhom-quet.json",
                      type(exc).__name__, exc)
        try:
            blocked = _group_monitor_block_by_files(chat, extra_routes)
        except Exception:  # noqa: BLE001
            blocked = False
    if blocked:
        _group_monitor_log(("chan", chat, path_name), GROUP_MONITOR_LOG_EVERY_S, logging.WARNING, "chặn gửi vào nhóm chỉ giám sát chat=%s (%s)", chat, path_name)
    return blocked


def _configured_direct_chats() -> List[str]:
    """Return the explicit DM allowlist; routes alone never authorize a DM."""
    return sorted(_csv_set(os.getenv("ZALO_USER_ALLOWED_DIRECT_CHATS", "")))


def _env_enablement() -> Optional[Dict[str, Any]]:
    if not _login_configured():
        return None
    chats = _configured_route_chats()
    direct_chats = set(_configured_direct_chats())
    # A DM must satisfy both controls: it is explicitly routed and appears in
    # the separate DM allowlist. An allowlisted ID without a route is inert.
    routed_direct_chats = sorted(direct_chats.intersection(chats))
    group_chats = sorted(set(chats).difference(routed_direct_chats))
    return {
        "qr_login": not CRED_PATH.exists(),
        "group_policy": "allowlist",
        "allowed_chats": chats,
        "direct_chat_ids": routed_direct_chats,
        "group_chat_ids": group_chats,
        "groups": {chat_id: {"allow_from": ["*"]} for chat_id in group_chats},
    }


def _standalone_connect_request(paths) -> Dict[str, Any]:
    """Connect op for a one-shot send: NEVER a receive listener. A second listener on the same account kicks the
    gateway's listener and drops inbound messages. Non-image files (zca-js waits for the websocket
    upload-done event) are handed to the live gateway through the send outbox by the sidecar itself; only when no
    gateway is alive does the sidecar open a temporary listener (nothing to kick). `paths` kept for call-site compat."""
    del paths
    return {"op": "connect", "listen": False}


async def _standalone_send(
    pconfig,
    chat_id: str,
    message: str,
    *,
    thread_id: Optional[str] = None,
    media_files: Optional[List[str]] = None,
    force_document: bool = False,
) -> Dict[str, Any]:
    """Out-of-process push delivery for cron jobs (starts a temp sidecar)."""
    if not chat_id:
        return {"error": "Zalo-user standalone send: missing chat_id"}
    # giám sát nhóm §6.4: tiến trình gửi một lần không có GroupMonitor → cổng chung xét theo tệp (ngoài vòng sự kiện: đọc group-monitor.json /
    # nhom-quet.json / config.yaml), TRƯỚC khi dựng sidecar
    if await asyncio.to_thread(_group_monitor_block_send, chat_id, None, (getattr(pconfig, "extra", {}) or {}).get("group_chat_ids") or (),
                               "gửi một lần"):
        return {"error": GROUP_MONITOR_BLOCK_REASON}
    if not CRED_PATH.exists():
        return {"error": "Zalo-user standalone send: no saved credentials"}
    legacy_media, message = _extract_legacy_file_media(message)
    if legacy_media:
        media_files = [*(media_files or []), *legacy_media]
    listen_paths = [
        (d[0] if isinstance(d, (list, tuple)) and d else d)
        for d in (media_files or [])
        if isinstance(d[0] if isinstance(d, (list, tuple)) and d else d, (str, os.PathLike))
    ]
    sidecar = _SidecarProc()
    try:
        await sidecar.start()
        resp = await sidecar.request(_standalone_connect_request(listen_paths), timeout=60)
        if not resp.get("ok"):
            return {"error": str(resp.get("error", resp))}
        extra = getattr(pconfig, "extra", {}) or {}
        configured_groups = {
            str(item)
            for item in (extra.get("group_chat_ids") or _configured_route_chats())
        }.difference(_configured_direct_chats())
        thread_type = "group" if str(chat_id) in configured_groups else "user"
        plain = _strip_markdown(message or "")
        if media_files:
            paths = []
            for descriptor in media_files:
                candidate = (
                    descriptor[0]
                    if isinstance(descriptor, (list, tuple)) and descriptor
                    else descriptor
                )
                if not isinstance(candidate, (str, os.PathLike)):
                    return {"error": "Zalo-user standalone send: invalid media descriptor"}
                path = os.fspath(candidate)
                if not path:
                    return {"error": "Zalo-user standalone send: empty media path"}
                paths.append(path)
            r = await sidecar.request(
                {
                    "op": "send_attachment",
                    "thread_id": str(chat_id),
                    "type": thread_type,
                    "paths": paths,
                    "caption": plain[:MAX_MESSAGE_LENGTH],
                },
                timeout=180,
            )
            if not r.get("ok"):
                return {"error": str(r.get("error", r))}
            return {"success": True, "message_id": r.get("msg_id")}
        chunks = _split_message(message or "") or [""]
        last_id = None
        for chunk in chunks:
            r = await sidecar.request(
                {"op": "send", "thread_id": str(chat_id), "type": thread_type, "message": chunk},
                timeout=60,
            )
            if not r.get("ok"):
                return {"error": str(r.get("error", r))}
            last_id = r.get("msg_id") or last_id
        return {"success": True, "message_id": last_id}
    except Exception as exc:
        return {"error": str(exc)}
    finally:
        await sidecar.stop()


def register(ctx) -> None:
    """Plugin entry point."""
    ctx.register_platform(
        name="zalo-user",
        label="Zalo Personal",
        adapter_factory=lambda cfg: ZaloAdapter(cfg),
        check_fn=check_requirements,
        validate_config=validate_config,
        is_connected=is_connected,
        required_env=[],
        install_hint=(
            "Needs node in the container and zca-js staged at "
            f"{PLUGIN_DIR / 'sidecar' / 'zca-js'}. First login: scan QR (ZALO_USER_QR_LOGIN=true)."
        ),
        env_enablement_fn=_env_enablement,
        cron_deliver_env_var="ZALO_USER_HOME_CHANNEL",
        standalone_sender_fn=_standalone_send,
        allowed_users_env="ZALO_USER_ALLOWED_USERS",
        allow_all_env="ZALO_USER_ALLOW_ALL_USERS",
        max_message_length=MAX_MESSAGE_LENGTH,
        emoji="👤",
        pii_safe=False,
        allow_update_command=False,
        platform_hint=(
            "You are chatting via a personal Zalo account (zca-js). Zalo does NOT "
            "render Markdown tables or links — use plain text; the only formatting "
            "Zalo shows is **bold** and colour tags [red]…[/red] ([orange], [yellow], [green]) — "
            "keep them for short warnings (e.g. **[red]KHÔNG ĐẠT[/red]**). You receive EVERY group message "
            "(not just mentions), so follow your workspace instructions for when "
            "to stay silent (silent capture) and when to reply. Outgoing replies "
            "come from the personal account."
        ),
    )


class ZaloAdapter(ChatAdapter):
    """Zalo personal-account adapter via the zca-js sidecar."""

    platform_name = "zalo-user"
    env_prefix = "ZALO_USER"
    log_label = "Zalo-user"
    transport_label = "sidecar"
    _base_logger = logger
    context_header = NGU_CANH_DAU
    directory_platform = "zalo-user"
    mirror_platform = "zalo-user"
    guard_source_label = "zalo-guard"
    channel_display_name = "Zalo"
    media_fetch_headers = dict(_zalo_transport.MEDIA_FETCH_HEADERS)   # ảnh CDN Zalo tải kèm Referer (như trước ); một nguồn ở transport.py
    roles_user_column = "zalo_id"
    thread_name_prefix = "zalo"
    legacy_feature_env = {   # sổ chat, xử lý bù, gom ảnh: kho dùng chung mọi kênh (kênh khác chép — tests/test_channel_adapters.py canh)
        "chat_log_file": "ZALO_CHAT_LOG_FILE",
        "reply_recovery_file": "ZALO_XU_LY_BU_FILE",
        "media_batch_tick_s": "ZALO_MEDIA_BATCH_TICK_S",
        "media_batch_typing_s": "ZALO_MEDIA_BATCH_TYPING_S",
    }

    def __init__(self, config, **kwargs):
        super().__init__(config, platform=self.platform_name, env_prefix=self.env_prefix, transport=_SidecarProc())
        self._group_monitor: Optional[GroupMonitor] = None   # giám sát nhóm (features/group_monitor.py): dựng ở connect(); None = cổng chặn gửi xét theo tệp
        self._group_monitor_task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------
    # Tài nguyên / cấu hình của kênh Zalo cho lõi
    # ------------------------------------------------------------------

    def _plugin_root(self) -> Path:
        return PLUGIN_DIR

    def _default_chat_log_db(self) -> str:
        return _chat_log_db_mac_dinh()

    def _chat_log_retention_days(self) -> int:
        return CHAT_LOG_RETENTION_DAYS

    # ------------------------------------------------------------------
    # Móc của lõi (core/adapter.py ChatAdapter)
    # ------------------------------------------------------------------

    def _connect_preflight(self) -> bool:
        if not _zalo_transport.SIDECAR_JS.exists():
            self._set_fatal_error(
                "missing_sidecar",
                f"sidecar not found: {_zalo_transport.SIDECAR_JS}",
                retryable=False,
            )
            return False
        return True

    def _connect_request(self) -> "tuple[Dict[str, Any], float]":
        use_qr = not CRED_PATH.exists() and _truthy_env(
            "ZALO_USER_QR_LOGIN", bool(self._extra.get("qr_login", False))
        )
        return {"op": "connect", "qr": use_qr, "role": "gateway"}, 180.0

    def _connect_timeout_message(self) -> str:
        return "Sidecar connect timed out (QR login requires scanning within ~180s)"

    def _has_saved_credentials(self) -> bool:
        return CRED_PATH.exists()

    async def _on_connected(self) -> None:
        await self._group_monitor_start()   # TRƯỚC vòng sự kiện: tin đầu tiên sau khi nối đã có GroupMonitor nhận

    def _on_inbound_message(self, msg: Any) -> bool:
        # giám sát nhóm: nhóm KHÔNG route chỉ (nếu thuộc tập) vào sổ giám sát, dừng ở đây (§6.3)
        return self._group_monitor_receive(msg)

    def _on_group_event(self, ev: Any) -> None:
        self._group_monitor_event(ev)   # sự kiện thành viên / cài đặt nhóm (sidecar/giam-sat.js) → sổ giám sát

    def _on_listener_connected(self) -> None:
        self._group_monitor_wake_up()   # chỉ đánh thức vòng giám sát (lượt đến hạn thì quét) — KHÔNG ép quét toàn bộ mỗi lần nối lại

    def _on_auth_failure(self, loi: str) -> None:
        if "duplicate connection" in loi:   # đóng 3000: phiên khác (Zalo Web / PC, tiến trình thứ hai) giành tài khoản — không cần QR
            logger.error("Zalo-user: AUTH FAILURE — %s. Close the other Zalo session on this account (Zalo Web / PC, a second "
                         "sidecar), then restart the gateway; no QR needed.", loi)
            self._report_status("fatal", "session_conflict", loi)
        else:
            logger.error(
                "Zalo-user: AUTH FAILURE — session expired/kicked (%s). "
                "Re-pair required: set ZALO_USER_QR_LOGIN=true and restart, or delete credentials.json.",
                loi,
            )
            self._report_status("fatal", "auth_failed", loi)

    def _on_transport_warning(self, text: str) -> None:
        self._sidecar_warning(text)

    def _on_transport_event(self, obj: Dict[str, Any]) -> None:
        event = obj.get("event")
        if event == "trace":   # chặng gửi file (tải HTTP / chờ websocket file_done) — để biết treo ở đâu
            logger.info("Zalo-user: sidecar trace: %.300s", obj.get("msg"))
        elif event == "listener_deaf":
            logger.warning("Zalo-user: listener ĐIẾC (L-10) type=%s %s — hỏi theo nhịp thấy tin Zalo không đẩy tới; nối lại + lấy bù",
                           obj.get("thread_type"), obj.get("reason"))
        elif event == "old_messages_probe":
            self._old_messages_probe(obj)
        elif event == "login_failed":   # nối lại hỏng đăng nhập (cookie hết hạn / thu hồi, mất tệp đăng nhập) — sidecar vẫn thử lại thưa
            loi = str(obj.get("error", "login failed"))[:300]
            logger.error("Zalo-user: LOGIN FAILED while reconnecting — %s. The saved session no longer logs in: if the account is "
                         "fine, log in again by QR and write the new credentials to %s (the sidecar picks them up at its next "
                         "retry; no restart needed while it keeps retrying).", loi, CRED_PATH)
            self._report_status("fatal", "auth_failed", loi)
        else:
            super()._on_transport_event(obj)

    def _outbound_block_reason(self, chat_id: Any, path: str) -> Optional[str]:
        """Giám sát nhóm §6.4: nhóm chỉ giám sát không nhận gì từ trợ lý (send / react / typing / tệp)."""
        return GROUP_MONITOR_BLOCK_REASON if self._group_monitor_block(chat_id, path) else None

    def _on_disconnect_start(self) -> Any:
        # giám sát nhóm: huỷ vòng + lượt quét KHÔNG chờ, gỡ tham chiếu (không await — không tốn hạn disconnect 5 giây của Hermes, không có
        # điểm nhận CancelledError); sổ đóng ở nền trong finally, SAU sidecar.stop() — đóng sổ chậm không bao giờ chặn đường tới sidecar.stop
        monitor = self._group_monitor_cancel()
        try:
            self._poll_summary_flush(why="tắt")   # phần dở của giờ đang đếm
        except Exception:  # noqa: BLE001
            pass
        return monitor

    def _on_disconnect_tasks(self) -> None:
        for task in list(self.__dict__.get("_outbox_inflight", ())):
            task.cancel()

    def _on_disconnect_end(self, state: Any) -> None:
        self._group_monitor_close_in_background(state)

    def _on_maintenance_start(self) -> None:
        try:
            self._outbox_recover_stale()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Zalo-user: outbox stale recovery failed: %s", exc)

    async def _on_maintenance_tick(self) -> None:
        try:
            await self._outbox_tick(wait=False)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — một phiếu hỏng không được làm chết vòng nhận tin
            logger.warning("Zalo-user: send outbox tick failed: %s", exc)

    def _maintenance_interval_s(self) -> float:
        return OUTBOX_TICK_S

    async def _outbox_loop(self) -> None:
        """Vòng hộp thư gửi = vòng định kỳ của lõi (dọn sổ, xử lý bù) + nhận phiếu hộp thư mỗi OUTBOX_TICK_S."""
        await self._maintenance_loop()

    def _new_chat_log(self, db_path: str):
        """Dựng một sổ chat trên db_path (kho dùng chung features/chat_log.open_store). Dùng cho sổ mặc định lẫn sổ riêng của khách."""
        return _chat_log_store.open_store(db_path)

    # ------------------------------------------------------------------
    # Giám sát nhóm (features/group_monitor.py — lõi ở đó; đây chỉ gắn móc): nhận tin / sự kiện, vòng định kỳ, cổng chặn gửi
    # ------------------------------------------------------------------

    def _group_monitor_routes(self) -> Optional[Dict[str, str]]:
        """Route cho GroupMonitor: profile_routes của config.yaml + mọi nhóm adapter đang route (_group_chat_ids, profile không rõ → "") — nhóm
        adapter đang trả lời không bao giờ bị tính là chỉ giám sát. None = config.yaml không đọc được: KHÔNG dựng GroupMonitor (thiếu profile
        thì loai_tru_profile không loại được nhóm của profile ngoài phạm vi, tin nhóm ngoài phạm vi lọt vào sổ tới lần restart sau, vì route
        đóng băng suốt đời adapter). Config đọc được mà KHÔNG có route nào (tệp rỗng, không có khoá gateway, profile_routes null) trong khi
        adapter đang route nhóm = cũng chưa biết profile (mọi nhóm sẽ mang "") → cũng None. Không route nào và adapter không route nhóm nào =
        tài khoản không route (hợp lệ) → {}. Đọc tệp: gọi NGOÀI vòng sự kiện."""
        routes = _configured_route_profiles()
        if routes is None:
            return None
        if not routes and (self.__dict__.get("_group_chat_ids") or ()):
            return None
        for c in self.__dict__.get("_group_chat_ids") or ():
            routes.setdefault(str(c), "")
        return routes

    async def _group_monitor_create(self) -> Optional[GroupMonitor]:
        """Dựng GroupMonitor NGOÀI vòng sự kiện (đọc route + group-monitor.json + nhom-quet.json, chờ lần nạp đầu ≤ ~5 giây) và gắn vào adapter. Không
        dựng được (route chưa đọc được, from_environment lỗi / None) → WARNING (10 phút / lần), None — vòng giám sát thử lại ở nhịp sau (mỗi
        tick_s, không vòng xoay); trong lúc chờ cổng chặn gửi xét theo tệp (is_monitor_only_from_files) như khi không có GroupMonitor. Route chưa đọc được
        mà KHÔNG có group-monitor.json / giam-sat.json (cài đặt không dùng giám sát) → im (DEBUG): giám sát đang tắt, không có gì để báo."""
        def build() -> tuple:
            routes = self._group_monitor_routes()
            if routes is None:
                try:
                    has_file = _GroupMonitorSource.config_file().exists()
                except OSError:
                    has_file = True   # không biết → báo như cũ
                return None, ("route" if has_file else "tat")
            return GroupMonitor.from_environment(routes), "tu_moi_truong"

        try:
            monitor, step = await asyncio.to_thread(build)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            _group_monitor_log(("khoi-dong",), 600.0, logging.WARNING, "không khởi động được (%s: %s) — chưa giám sát, nhịp sau thử lại",
                          type(exc).__name__, exc)
            return None
        if monitor is None:
            if step == "tat":
                _group_monitor_log(("khoi-dong-tat",), 600.0, logging.DEBUG, "không có giam-sat.json — giám sát tắt (route chưa đọc được, không báo)")
            elif step == "route":
                _group_monitor_log(("khoi-dong-route",), 600.0, logging.WARNING, "chưa đọc được route trong config.yaml (tệp không đọc được, hoặc "
                              "không có route nào trong khi adapter đang route nhóm) — chưa bật giám sát (không có profile thì "
                              "loai_tru_profile không loại được nhóm của profile ngoài phạm vi); nhịp sau thử lại")
            else:
                _group_monitor_log(("khoi-dong",), 600.0, logging.WARNING, "không dựng được GiamSat — chưa giám sát, nhịp sau thử lại")
            return None
        if not self.__dict__.get("_running"):   # disconnect giữa lúc dựng: không giữ một luồng ghi mồ côi
            self._group_monitor_close_in_background(monitor)
            return None
        self._group_monitor = monitor
        return monitor

    async def _group_monitor_start(self, tick_s: float = GROUP_MONITOR_TICK_S) -> None:
        """connect(): dựng GroupMonitor (_group_monitor_create) rồi chạy vòng định kỳ — vòng chạy cả khi chưa dựng được (thử lại mỗi nhịp). Nối lại: GroupMonitor
        đang có thì dùng lại (một luồng ghi duy nhất), chỉ dựng lại vòng nếu đã dừng. Lỗi không bao giờ làm connect hỏng."""
        if self.__dict__.get("_group_monitor") is None:
            await self._group_monitor_create()
        task = self.__dict__.get("_group_monitor_task")
        if task is None or task.done():
            self._group_monitor_task = asyncio.create_task(self._group_monitor_loop(tick_s))

    async def _group_monitor_loop(self, tick_s: float = GROUP_MONITOR_TICK_S) -> None:
        """Mỗi ``tick_s`` (hoặc sớm hơn khi listener vừa nối — chỉ ĐÁNH THỨC, lượt nào đến hạn mới quét) một nhịp _group_monitor_tick_once; chưa có
        GroupMonitor thì nhịp đó thử dựng (_group_monitor_create). Lỗi một nhịp chỉ cảnh báo. Dừng khi adapter dừng / bị huỷ (disconnect). Chờ bằng
        asyncio.wait (KHÔNG wait_for: trước Python 3.12 wait_for có thể nuốt lệnh huỷ — xem _job_typing_scan_async)."""
        wake = self._group_monitor_wake = asyncio.Event()   # mới mỗi lần chạy vòng (connect lại không dùng Event của vòng cũ)
        while self.__dict__.get("_running"):
            try:
                if self.__dict__.get("_group_monitor") is None:
                    await self._group_monitor_create()
                await self._group_monitor_tick_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                _group_monitor_log(("vong",), 600.0, logging.WARNING, "nhịp giám sát lỗi (%s: %s) — nhịp sau thử lại", type(exc).__name__, exc)
            wake.clear()
            waiter = asyncio.ensure_future(wake.wait())
            try:
                await asyncio.wait({waiter}, timeout=tick_s)
            finally:
                waiter.cancel()

    def _group_monitor_wake_up(self) -> None:
        wake = self.__dict__.get("_group_monitor_wake")
        if wake is not None:
            wake.set()

    async def _group_monitor_tick_once(self) -> Optional["asyncio.Task"]:
        """Một nhịp: ``tick`` (nạp lại cấu hình, tính tập, dọn sổ — việc chạy trong luồng ghi của GroupMonitor; lời gọi qua executor) rồi, nếu
        đến hạn và không có lượt nào đang chạy, MỞ một lượt quét ở tác vụ RIÊNG (_group_monitor_scan_task) — vòng không chờ lượt quét, nên tick vẫn
        đều trong lúc quét (lượt đầu của tài khoản nhiều phút). Chỉ quét khi adapter đang chạy, sidecar sống và đã biết self_id (self_id rỗng
        ghi đè la_pho / la_truong). Nối lại listener KHÔNG ép quét: lịch là của GroupMonitor (scan_due / pending_scan_groups — toàn bộ theo chu kỳ, một
        phần cho nhóm hẹn). Trả tác vụ quét vừa mở (None = không mở)."""
        monitor = self.__dict__.get("_group_monitor")
        if monitor is None:
            return None
        def reload_routes_and_tick() -> None:
            # route chỉ nạp lúc khởi động → mỗi nhịp đọc lại route trên đĩa (trợ lý điều phối gắn / gỡ nhóm) để cổng chặn gửi
            # mở / đóng ngay, không đợi restart. Đọc lỗi / chưa đọc được (None) → giữ route đang có.
            try:
                routes = self._group_monitor_routes()
                update_routes = getattr(monitor, "update_routes", None)
                if routes is not None and update_routes is not None:
                    update_routes(routes)
            except Exception as exc:  # noqa: BLE001
                _group_monitor_log(("doc-route",), 600.0, logging.WARNING, "đọc lại route lỗi (%s: %s) — giữ route đang có", type(exc).__name__, exc)
            monitor.tick(time.time())

        await asyncio.get_running_loop().run_in_executor(None, reload_routes_and_tick)
        sid = str(self.__dict__.get("_self_id") or "").strip()
        sc = self.__dict__.get("transport")
        if not (self.__dict__.get("_running") and sid and sc is not None and sc.alive()):
            return None
        running_scan = self.__dict__.get("_group_monitor_scan_task")
        if running_scan is not None and not running_scan.done():   # một lượt một lúc
            return None
        t = time.time()
        if not monitor.scan_due(t):
            return None
        only = monitor.pending_scan_groups(t)
        if only is not None and not only:   # hàng hẹn vừa trống giữa hai lời gọi — không có gì để quét
            return None
        task = self._group_monitor_scan_task = asyncio.create_task(self._group_monitor_scan(monitor, sid, only))
        return task

    async def _group_monitor_scan(self, monitor: Any, sid: str, only: Optional[List[str]]) -> None:
        """Một lượt quét, chờ tối đa GROUP_MONITOR_SCAN_MAX_S: quá trần → huỷ lượt (GroupMonitor bỏ cờ "đang quét", không đặt back-off) + WARNING, nhịp
        sau quét lại. Không bao giờ ném (trừ huỷ)."""
        try:
            await asyncio.wait_for(monitor.scan(self._group_monitor_call, sid, only=only), timeout=GROUP_MONITOR_SCAN_MAX_S)
        except asyncio.TimeoutError:
            _group_monitor_log(("quet-tran",), 600.0, logging.WARNING, "lượt quét %s quá %.0f giây — huỷ lượt, nhịp sau quét lại",
                          "toàn bộ" if only is None else f"{len(only)} nhóm", GROUP_MONITOR_SCAN_MAX_S)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — GroupMonitor.scan không ném; phòng xa
            _group_monitor_log(("quet-loi",), 600.0, logging.WARNING, "lượt quét lỗi (%s: %s) — nhịp sau thử lại", type(exc).__name__, exc)

    async def _group_monitor_call(self, req: Dict[str, Any]) -> Dict[str, Any]:
        """``goi`` của GroupMonitor.scan: lệnh ĐỌC qua sidecar của gateway (hàng đợi giãn cách của sidecar), mỗi lệnh chờ tối đa GROUP_INFO_TIMEOUT_S."""
        return await self.transport.request(req, timeout=GROUP_INFO_TIMEOUT_S)

    def _group_monitor_cancel(self) -> Optional[GroupMonitor]:
        """disconnect() phần 1 — KHÔNG await (không có điểm nào nhận CancelledError, không tốn chút nào của hạn disconnect 5 giây của Hermes):
        huỷ vòng + lượt quét đang chạy mà KHÔNG chờ (chúng kết thúc ở các await sau của disconnect), gỡ tham chiếu. Trả GroupMonitor để đóng ở
        _group_monitor_close_in_background SAU sidecar.stop()."""
        for attr_name in ("_group_monitor_task", "_group_monitor_scan_task"):
            task = self.__dict__.get(attr_name)
            setattr(self, attr_name, None)
            if task is not None and not task.done():
                task.cancel()
        monitor = self.__dict__.get("_group_monitor")
        self._group_monitor = None
        return monitor

    def _group_monitor_close_in_background(self, monitor: Optional[GroupMonitor]) -> None:
        """disconnect() phần 2 — trong finally SAU sidecar.stop() (cả khi disconnect bị huỷ): đóng GroupMonitor ở luồng nền, KHÔNG chờ. dong có trần
        GROUP_MONITOR_CLOSE_MAX_S; quá trần features/group_monitor.py ghi WARNING, việc ghi còn trên hàng chạy nốt ở nền (mất nếu tiến trình thoát trước)."""
        if monitor is None:
            return
        try:
            fut = asyncio.get_running_loop().run_in_executor(None, monitor.close, GROUP_MONITOR_CLOSE_MAX_S)
        except Exception as exc:  # noqa: BLE001
            _group_monitor_log(("dong",), 600.0, logging.WARNING, "không đóng được sổ giám sát (%s: %s)", type(exc).__name__, exc)
            return

        def on_done(f: "asyncio.Future") -> None:
            if not f.cancelled() and f.exception() is not None:
                _group_monitor_log(("dong",), 600.0, logging.WARNING, "đóng sổ giám sát lỗi (%s: %s)", type(f.exception()).__name__, f.exception())
        fut.add_done_callback(on_done)

    def _group_monitor_receive(self, msg: Any) -> bool:
        """_event_loop, nhánh message — TRƯỚC _recovered_inbound / _dispatch_inbound (móc DUY NHẤT: tin lấy bù đi lại _dispatch_inbound, móc ở
        đó là đếm đôi). Đưa tin cho GroupMonitor (chỉ đẩy vào hàng ghi; lỗi chỉ cảnh báo, đường route không đổi). Trả True khi tin thuộc NHÓM KHÔNG
        ROUTE: người gọi dừng ở đây — đường cũ vốn bỏ tin này ở _routed_inbound; dừng sớm để nhóm chỉ giám sát không bao giờ chạm hàng đợi /
        worker / policy / gom ảnh / chụp ảnh / gõ (§6.3), kể cả tin lấy bù."""
        monitor = self.__dict__.get("_group_monitor")
        if monitor is not None:
            try:
                monitor.receive_message(msg)
            except Exception as exc:  # noqa: BLE001 — sổ giám sát hỏng không được làm hỏng đường nhận tin
                _group_monitor_log(("nhan",), 600.0, logging.WARNING, "nhận tin lỗi (%s: %s) — bỏ ghi sổ giám sát, đường route không đổi",
                              type(exc).__name__, exc)
        try:
            return (isinstance(msg, dict) and str(msg.get("chat_type", "")) == "group"
                    and str(msg.get("chat_id", "")) not in (self.__dict__.get("_group_chat_ids") or ()))
        except Exception:  # noqa: BLE001
            return False

    def _group_monitor_event(self, ev: Any) -> None:
        """_event_loop, nhánh group_event (sidecar: ``{"event": "group_event", "group_event": {...}}``) → GroupMonitor.receive_event."""
        monitor = self.__dict__.get("_group_monitor")
        if monitor is None or not isinstance(ev, dict):
            return
        try:
            monitor.receive_event(ev)
        except Exception as exc:  # noqa: BLE001
            _group_monitor_log(("su-kien",), 600.0, logging.WARNING, "nhận sự kiện nhóm lỗi (%s: %s) — bỏ sự kiện", type(exc).__name__, exc)

    def _group_monitor_block(self, chat_id: Any, path_name: str) -> bool:
        """Cổng chặn gửi chung (_group_monitor_block_send) với GroupMonitor của adapter + nhóm adapter đang route."""
        return _group_monitor_block_send(chat_id, self.__dict__.get("_group_monitor"), self.__dict__.get("_group_chat_ids") or (), path_name)

    def _log_transport_died(self) -> None:
        """Dòng "sidecar died" của lõi _restart_transport — kèm pid + lý do chết."""
        # dòng cũ không nói vì sao chết — stderr trống thì chỉ còn mã thoát / tín hiệu để phân biệt bị giết (SIGKILL: OOM, kill -9)
        # với tự thoát (stdin đóng / SIGTERM → mã 0) và lỗi Node (mã 1 + stack ở stderr)
        proc = self.transport.proc
        rc = proc.returncode if proc is not None else None
        if rc is None:
            ly_do = "chưa thoát (vòng đọc dừng)" if proc is not None else "không có tiến trình"
        elif rc < 0:
            try:
                ly_do = f"tín hiệu {signal.Signals(-rc).name}"
            except ValueError:
                ly_do = f"tín hiệu {-rc}"
        else:
            ly_do = f"mã thoát {rc}"
        logger.error("Zalo-user: sidecar died (pid=%s, %s) — reconnecting", proc.pid if proc is not None else "-", ly_do)

    def _transport_needs_stop(self) -> bool:
        return bool(self.transport.proc)

    def _sidecar_warning(self, text: str) -> None:
        """Cảnh báo của sidecar lên WARNING; cùng một nội dung lặp lại trong SIDECAR_WARNING_REPEAT_S chỉ ghi một dòng (đếm số lần gộp)."""
        seen = self.__dict__.setdefault("_sidecar_warn_seen", {})
        key = re.sub(r"\d+", "#", text)[:200]
        now = time.monotonic()
        hit = seen.get(key)
        if hit and now - hit[0] < SIDECAR_WARNING_REPEAT_S:
            hit[1] += 1
            return
        gop = hit[1] if hit else 0
        seen[key] = [now, 0]
        if len(seen) > 200:
            for k in [k for k, v in seen.items() if now - v[0] > SIDECAR_WARNING_REPEAT_S]:
                del seen[k]
        logger.warning("Zalo-user: sidecar warning: %.300s%s", text, f" (+{gop} lần tương tự trước đó)" if gop else "")

    # ------------------------------------------------------------------
    # Send outbox: host bridge -> live gateway connection (no second listener)
    # ------------------------------------------------------------------

    def _outbox_recover_stale(self) -> int:
        """phiếu .working sót lại từ lần chạy trước (gateway restart giữa lúc gửi) → .done.json ok:false outcome:unknown.

        Không tự gửi lại: file có thể đã tới nơi (gửi lại = trùng trong nhóm). Bên gọi nhận kết quả thay vì chờ hết 200 giây."""
        box = SEND_OUTBOX
        if not box.is_dir():
            return 0
        n = 0
        for work in box.glob("*.working"):
            if work.is_symlink() or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.working", work.name):
                continue
            done = work.with_name(work.stem + ".done.json")
            try:
                tmp = done.with_name(done.name + ".tmp")
                tmp.write_text(json.dumps({"ok": False, "outcome": "unknown", "via": "gateway",
                                           "error": "gateway restarted while sending — outcome unknown (check the chat before resending)"},
                                          ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, done)
                work.unlink()
                n += 1
            except OSError as exc:
                logger.warning("Zalo-user: cannot recover stale outbox ticket %s: %s", work.name, exc)
        if n:
            logger.warning("Zalo-user: %d outbox ticket(s) left .working by a previous run — reported outcome unknown", n)
        return n

    def _old_messages_probe(self, obj: Dict[str, Any]) -> None:
        """CHỈ ĐO, không đưa tin nào vào trợ lý. Sau mỗi lần nối Zalo trả lại tin cũ; tin của chat ĐÃ ROUTE
        (không phải tin của chính trợ lý khi không self_listen) mà log chat CHƯA có = tin lẽ ra đã mất trong khoảng hở listener.
        Số này quyết có đưa tin bù vào trợ lý hay không (khi đó cần cửa sổ thời gian + chặn trả lời trùng)."""
        self._poll_summary_note(obj)
        allowed = set(self._group_chat_ids or ()) | set(getattr(self, "_direct_chat_ids", set()) or ())
        self_listen = bool(getattr(self, "self_listen", False))
        items = []
        for it in obj.get("items") or []:
            try:
                mid, chat, ts, is_self = str(it[0]), str(it[1]), it[2], bool(it[3])
            except (TypeError, IndexError):
                continue
            if mid and chat in allowed and (self_listen or not is_self):
                items.append((mid, chat, ts))

        def _dem() -> None:
            try:
                # log chat mở LƯỜI (tin đầu tiên) — đo trước tin đầu thì sổ chưa có gì.
                # chat-log.json: mỗi chat tra ở sổ CỦA NÓ (tin nhóm khách nằm ở sổ riêng — tra sổ mặc định sẽ báo "mất" oan); chat không có
                # sổ nào (db null / tệp cấu hình hỏng) không có gì để đối chiếu → không tính vào routed.
                loai = obj.get("thread_type")   # "group" | "user": cả đợt cùng một loại chat
                so_cua_chat: Dict[str, Any] = {}
                theo_so: Dict[int, tuple] = {}
                for mid, chat, ts in items:
                    if chat not in so_cua_chat:
                        khong_co_so = self._chat_log_target(chat, loai) is None
                        log = None if khong_co_so else self._chat_log_for(chat, loai)
                        if log is None and not khong_co_so:
                            logger.warning("Zalo-user: old_messages probe type=%s: không mở được log chat — không đếm tin mất",
                                           obj.get("thread_type"))
                            return
                        so_cua_chat[chat] = log
                    log = so_cua_chat[chat]
                    if log is not None:
                        theo_so.setdefault(id(log), (log, []))[1].append((mid, ts))
                do, co = [], set()
                for log, nho in theo_so.values():
                    co |= log.existing_ids([m for m, _ in nho])
                    do += nho
            except Exception as exc:  # noqa: BLE001
                logger.warning("Zalo-user: old_messages probe lookup failed: %s", exc)
                return
            thieu = [t for m, t in do if m not in co]
            # lấy bù: recovered / page / from_ts (mốc con trỏ) / range (giờ tin cũ nhất..mới nhất của trang) — range > from_ts là
            # Zalo trả tin SAU con trỏ (đúng chiều cần); range < from_ts là chiều ngược (sidecar tự dừng, không phát gì)
            # hỏi theo nhịp (2 phút / loại) không có gì → DEBUG; có tin bù / lật trang = bằng chứng listener điếc → INFO
            muc = logging.DEBUG if obj.get("poll") and not obj.get("recovered") and not obj.get("next_page") else logging.INFO
            logger.log(muc, "Zalo-user: old_messages probe type=%s returned=%s seen_in_sidecar=%s routed=%d in_chat_log=%d missing=%d "
                       "newest_missing=%s recovered=%s page=%s from_ts=%s range=%s..%s next_page=%s poll=%s missed=%s",
                       obj.get("thread_type"), obj.get("count"), obj.get("seen_in_sidecar"), len(do), len(co), len(thieu),
                       max((t for t in thieu if isinstance(t, (int, float))), default=None), obj.get("recovered"), obj.get("page"),
                       obj.get("from_ts"), obj.get("oldest_ts"), obj.get("newest_ts"), obj.get("next_page"),
                       bool(obj.get("poll")), obj.get("missed"))
        pool = self.__dict__.get("_chat_log_pool")
        if pool is None:
            pool = self._chat_log_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="zalo-chat-log")
        pool.submit(_dem)

    def _poll_summary_note(self, obj: Dict[str, Any], now: Optional[float] = None) -> None:
        """có sổ bền: lần hỏi theo nhịp không có gì chỉ ghi DEBUG, bộ đếm deaf_poll mất mỗi lần restart → mỗi giờ MỘT dòng
        INFO (số lần hỏi được Zalo trả lời — đếm lần hỏi, không đếm trang lật; tin lỡ; tin lấy bù) để đối soát cộng qua mọi lần restart."""
        if not obj.get("poll"):
            return
        now = time.monotonic() if now is None else now
        st = self.__dict__.get("_poll_stats")
        if st is None:
            st = self._poll_stats = {"since": now, "group": 0, "user": 0, "missed": 0, "recovered": 0}
        if obj.get("page") in (None, 1):
            st["group" if obj.get("thread_type") == "group" else "user"] += 1
        st["missed"] += int(obj.get("missed") or 0)
        st["recovered"] += int(obj.get("recovered") or 0)
        if now - st["since"] >= POLL_SUMMARY_EVERY_S:
            self._poll_summary_flush(now=now)

    def _poll_summary_flush(self, now: Optional[float] = None, why: str = "mỗi giờ") -> None:
        st = self.__dict__.get("_poll_stats")
        now = time.monotonic() if now is None else now
        if not st or not (st["group"] or st["user"] or st["missed"] or st["recovered"]):
            return
        logger.info("Zalo-user: L-10 tổng hỏi theo nhịp (%s, %.0f phút): Zalo trả lời nhóm=%d cá nhân=%d · tin lỡ=%d · lấy bù=%d",
                    why, (now - st["since"]) / 60, st["group"], st["user"], st["missed"], st["recovered"])
        self._poll_stats = {"since": now, "group": 0, "user": 0, "missed": 0, "recovered": 0}

    async def _outbox_tick(self, wait: bool = True) -> int:
        """Ghi nhịp sống, NHẬN mọi phiếu đang chờ (rename → .working, cũ trước), gửi mỗi phiếu ở một tác vụ.
        wait=False (vòng outbox): không chờ gửi xong — lượt sau vẫn nhận phiếu mới và ghi nhịp sống đúng hạn."""
        box = SEND_OUTBOX
        if not box.is_dir():
            return 0
        try:   # ghi nguyên tử — sidecar đọc NỘI DUNG, đọc trúng file vừa bị cắt rỗng là "gateway chết" → đá listener
            tmp_alive = box / ".gateway-alive.tmp"
            tmp_alive.write_text(str(int(time.time())))
            os.replace(tmp_alive, box / ".gateway-alive")
        except OSError:
            pass
        def tuoi(path: Path) -> float:
            try:
                return path.stat().st_mtime
            except OSError:
                return float("inf")
        claimed = []
        for req in sorted(box.glob("*.json"), key=tuoi):   # phiếu cũ trước (không theo tên br- / sc-)
            if (req.name.endswith(".done.json") or req.is_symlink()
                    or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.json", req.name)):
                continue
            work = req.with_name(req.stem + ".working")
            try:
                req.rename(work)   # nhận phiếu: chỉ một tiến trình rename được
            except OSError:
                continue
            claimed.append((req, work))
        han = time.time() - OUTBOX_DONE_TTL_S   # kết quả không ai nhận > 1 giờ → dọn
        for done in box.glob("*.done.json"):
            try:
                if not done.is_symlink() and done.stat().st_mtime < han:
                    done.unlink()
            except OSError:
                pass
        inflight = self.__dict__.setdefault("_outbox_inflight", set())
        tasks = []
        for req, work in claimed:
            task = asyncio.create_task(self._outbox_process(req, work))
            inflight.add(task)
            task.add_done_callback(inflight.discard)
            tasks.append(task)
        if wait and tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        return len(claimed)

    async def _outbox_process(self, req: Path, work: Path) -> None:
        try:
            result = await self._outbox_send(work)
        except asyncio.CancelledError:
            raise   # gateway dừng giữa lúc gửi: .working ở lại → lần khởi động sau báo outcome unknown
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": f"outbox send failed: {exc}"[:300], "via": "gateway"}
        done = req.with_name(req.stem + ".done.json")
        tmp = done.with_name(done.name + ".tmp")
        try:
            tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, done)
        except OSError as exc:   # đĩa đầy — đã gửi mà không ghi được biên nhận; ghi rõ kết quả để người tra khỏi gửi lại
            logger.warning("Zalo-user: outbox %s — KHÔNG ghi được biên nhận (%s); kết quả gửi: ok=%s message_id=%s error=%s "
                           "(bên gọi sẽ báo 'no result' — đừng gửi lại nếu ok=True)", req.stem, exc, result.get("ok"),
                           result.get("message_id"), str(result.get("error") or "")[:120])
            try:
                tmp.unlink()
            except OSError:
                pass
            return   # giữ .working: lần khởi động sau báo outcome unknown
        try:
            work.unlink()
        except OSError:
            pass

    async def _outbox_change_group_avatar(self, chat_id: str, req: Dict[str, Any]) -> Dict[str, Any]:
        """Phiếu {op: change_group_avatar, chat_id, media: [ảnh]} → sidecar op change_group_avatar (kiểm ảnh / nhóm giám sát / gọi Zalo ở
        lõi scripts/group-avatar-core.js). Ảnh phải nằm dưới vùng media của hộp gửi; không thử lại."""
        media = req.get("media") or []
        if not isinstance(media, list) or len(media) != 1:
            return {"ok": False, "error": "change_group_avatar: cần đúng một ảnh trong media", "via": "gateway"}
        path = Path(str(media[0])).resolve()
        try:
            path.relative_to(SEND_OUTBOX_MEDIA_ROOT.resolve())
        except ValueError:
            return {"ok": False, "error": f"media not allowed: {media[0]}", "via": "gateway"}
        if not path.is_file():
            return {"ok": False, "error": f"media not allowed: {media[0]} (missing)", "via": "gateway"}
        resp = await self.transport.request({"op": "change_group_avatar", "thread_id": chat_id, "path": str(path)}, timeout=90)
        out = {k: resp.get(k) for k in ("ok", "doi_that", "avt_truoc", "avt_sau", "error", "timeout") if k in resp}
        out["ok"] = bool(resp.get("ok"))
        out["via"] = "gateway"
        logger.info("Zalo-user: outbox change_group_avatar chat=%s ok=%s doi_that=%s error=%s", chat_id, out["ok"], out.get("doi_that"),
                    str(out.get("error") or "")[:120])
        return out

    async def _outbox_send(self, work: Path) -> Dict[str, Any]:
        try:
            req = json.loads(work.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"bad request: {exc}"[:200], "via": "gateway"}
        chat_id = str(req.get("chat_id", ""))
        if not re.fullmatch(r"\d{5,25}", chat_id):
            return {"ok": False, "error": "invalid chat_id", "via": "gateway"}
        if self._group_monitor_block(chat_id, "hộp gửi"):   # giám sát nhóm §6.4
            return {"ok": False, "error": GROUP_MONITOR_BLOCK_REASON, "via": "gateway"}
        op = req.get("op")
        if op == "change_group_avatar":   # đổi ảnh nhóm qua chính kết nối gateway, không gửi tin nào
            return await self._outbox_change_group_avatar(chat_id, req)
        if op not in (None, "", "send"):
            return {"ok": False, "error": f"unsupported op: {str(op)[:40]}", "via": "gateway"}
        thread_type = req.get("type")
        if thread_type not in ("group", "user"):
            thread_type = "group" if chat_id in self._group_chat_ids else "user"
        # chữ đi op "send" → sidecar tự đổi markdown + thẻ màu (như đường trả lời thường); chỉ chú thích file mới bóc
        message = str(req.get("message") or "")
        root = SEND_OUTBOX_MEDIA_ROOT.resolve()
        paths: List[str] = []
        for raw_path in req.get("media") or []:
            path = Path(str(raw_path)).resolve()
            try:
                path.relative_to(root)
            except ValueError:
                return {"ok": False, "error": f"media not allowed: {raw_path}", "via": "gateway"}
            if not path.is_file():
                return {"ok": False, "error": f"media not allowed: {raw_path} (missing)", "via": "gateway"}
            paths.append(str(path))
        last_id = None
        all_ids: List[str] = []
        # profile / khoá cổng gửi của tiến trình gọi → sổ gửi đi của sidecar (chỉ hai khoá chữ ngắn, không tin gì khác từ phiếu)
        so_gui = {k: str(v)[:64] for k, v in (req.get("so_gui") or {}).items() if k in ("profile", "khoa") and v}             if isinstance(req.get("so_gui"), dict) else {}
        extra = {"so_gui": so_gui} if so_gui else {}
        if paths:
            resp = await self.transport.request(
                {"op": "send_attachment", "thread_id": chat_id, "type": thread_type,
                 "paths": paths, "caption": _strip_markdown(message)[:MAX_MESSAGE_LENGTH], **extra},
                timeout=180,
            )
            if not resp.get("ok"):
                return {"ok": False, "error": str(resp.get("error", resp))[:300], "via": "gateway"}
            last_id = resp.get("msg_id")
            all_ids += [str(x) for x in (resp.get("msg_ids") or []) if x]
        else:
            for chunk in _split_message(message) or [""]:
                resp = await self.transport.request(
                    {"op": "send", "thread_id": chat_id, "type": thread_type, "message": chunk, **extra}, timeout=SEND_TIMEOUT_S)
                if not resp.get("ok"):
                    return {"ok": False, "error": str(resp.get("error", resp))[:300], "via": "gateway"}
                last_id = resp.get("msg_id") or last_id
                all_ids += [str(x) for x in (resp.get("msg_ids") or []) if x]
        logger.info("Zalo-user: outbox sent chat=%s type=%s files=%d msg=%s", chat_id, thread_type, len(paths), last_id)
        # máy chủ gửi xong rồi mới xoá phiếu (vài trăm ms) -> im gõ-theo-phiếu một lúc, khỏi nháy "đang soạn tin" ngay sau ảnh
        self.__dict__.setdefault("_typing_quiet_until", {})[chat_id] = time.monotonic() + _core.TYPING_QUIET_AFTER_SEND_S
        self._typing_after_outbound(chat_id)
        return {"ok": True, "message_id": last_id, "message_ids": all_ids or ([str(last_id)] if last_id else []), "via": "gateway"}


ZaloUserAdapter = ZaloAdapter   # tên cũ — test và nơi gọi cũ vẫn dùng
