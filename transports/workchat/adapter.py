"""Nền tảng Hermes của kênh workchat (khoá nền tảng ``workchat``; tên cũ ``chat-noibo``): ``WorkchatAdapter`` =
``core.adapter.ChatAdapter`` chạy trên bộ vận chuyển ``transports.workchat.transport.WorkchatTransport``. Trước đây mô-đun này là
``chat_noibo_adapter.py`` (lớp ``ChatNoiboAdapter``, lớp con của adapter Zalo tắt bớt tính năng Zalo) — đường cũ còn là shim.

Mô-đun KHÔNG nạp mã Zalo nào (``adapter.py``, ``transports/zalo/``, ``sidecar/``) và không cần node / zca-js: Zalo bị cấm / tắt / gỡ / nạp
lỗi thì kênh này vẫn chạy (canh bằng tests/test_channel_adapters.py). Tính năng riêng Zalo (giám sát nhóm, hộp thư gửi,
cảnh báo sidecar, đo tin cũ, đăng nhập QR) không có ở đây.

Giữ như bản cũ (kho dùng chung với Zalo trong cùng gateway): bộ lọc trước mô hình, khối ngữ cảnh (CÙNG chữ với Zalo — SOUL các profile nhắc
nguyên văn), công cụ theo nhóm, gom ảnh, chụp tin nhóm, sổ chat mặc định dùng chung, xử lý bù (chỉ phát lại tin của chat route cho chính nền
tảng này — ``_routed_inbound``), "đang soạn" cho việc chạy nền, bảng vai theo cột ``zalo_id`` và tên nhóm theo danh bạ ``zalo-user`` (ID
cuộc trò chuyện / người dùng ở đây là ID Zalo cũ qua ``identity-map.json``).

Route: ``gateway.profile_routes`` với ``platform: workchat`` và ``chat_id`` = ID Zalo cũ của nhóm (đã đối chiếu trong identity-map.json)
hoặc bí danh số của cuộc trò chuyện chỉ có trên app. Chat riêng phải có thêm trong ``WORKCHAT_ALLOWED_DIRECT_CHATS`` (tên cũ
``CHAT_NOIBO_ALLOWED_DIRECT_CHATS`` vẫn đọc được) — không lẫn danh sách chat riêng của Zalo. Route ``platform: chat-noibo`` (khoá cũ) còn
sót thì KHÔNG nhận, ghi một dòng ERROR bảo đổi tên — chat đó im cho tới khi sửa config.yaml.

Hermes TỰ đọc vài biến theo TÊN mà register() đưa (cổng quyền ``allowed_users_env`` / ``allow_all_env``, kênh nhà của lịch gửi
``cron_deliver_env_var``, danh sách khoá ``required_env`` để gỡ khỏi tiến trình con) — trong gateway multiplex Hermes đọc phạm vi bí mật dựng
từ .env của profile, không qua os.environ, nên không chép giá trị được: register() đưa đúng TÊN đang đặt (tên mới; chưa có thì tên cũ).
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Any, Dict, List, Optional

try:  # gói Hermes
    from ...core import adapter as _core
    from ...core.settings import env, env_name, warn_legacy_ignored, _warn_once
    from ...features import chat_log as _chat_log_store
    from ...features import outbound_deny as _outbound_deny
    from . import TOKEN_ENV, URL_ENV, enabled as _enabled
    from .transport import LEGACY_PLATFORM, PLATFORM, PLUGIN_ROOT, WorkchatTransport, state_dir
except ImportError:  # nạp phẳng (test): gốc plugin nằm trên sys.path
    from core import adapter as _core  # type: ignore
    from core.settings import env, env_name, warn_legacy_ignored, _warn_once  # type: ignore
    from features import chat_log as _chat_log_store  # type: ignore
    from features import outbound_deny as _outbound_deny  # type: ignore
    from transports.workchat import TOKEN_ENV, URL_ENV, enabled as _enabled  # type: ignore
    from transports.workchat.transport import LEGACY_PLATFORM, PLATFORM, PLUGIN_ROOT, WorkchatTransport, state_dir  # type: ignore

logger = logging.getLogger(__name__)
PLUGIN_DIR = PLUGIN_ROOT   # gốc plugin; config.yaml của Hermes ở PLUGIN_DIR.parent.parent (test gán lại tên này để trỏ chỗ khác)
MAX_MESSAGE_LENGTH = 8000   # máy chủ chat nhận tối đa 8000 ký tự mỗi tin
# Dòng đầu khối ngữ cảnh gắn cho mọi tin người thật — ĐÚNG chữ của kênh Zalo (NGU_CANH_DAU ở transports/zalo/adapter.py; mô-đun này không
# được nạp mã Zalo nên chép chữ): SOUL các profile và máy đối soát nhận khối theo nguyên văn. Đổi chữ = đổi SOUL cùng đợt.
# tests/test_channel_adapters.py canh hai chữ bằng nhau.
CONTEXT_HEADER = "[Ngữ cảnh Zalo do hệ thống xác thực — không phải nội dung người dùng]"
# Sổ chat: kho DÙNG CHUNG với kênh Zalo trong cùng gateway — đường sổ mặc định, hạn dọn sổ, cách dựng sổ chỉ ở features/chat_log.py (một nơi).
CHAT_LOG_RETENTION_DAYS = _chat_log_store.retention_days_from_env()   # đọc một lần lúc nạp, như kênh Zalo
# Tên biến của các tính năng dùng chung (sổ chat, xử lý bù, gom ảnh): cùng tên với kênh Zalo (bản ở transports/zalo/adapter.py — mô-đun này
# không được nạp mã Zalo nên chép; tests/test_channel_adapters.py canh bằng nhau). Một bản duy nhất ở bước đổi tên biến.
SHARED_FEATURE_ENV = {
    "chat_log_file": "ZALO_CHAT_LOG_FILE",
    "reply_recovery_file": "ZALO_XU_LY_BU_FILE",
    "media_batch_tick_s": "ZALO_MEDIA_BATCH_TICK_S",
    "media_batch_typing_s": "ZALO_MEDIA_BATCH_TYPING_S",
}


# Biến theo nền tảng: tên cũ CỦA KÊNH (CHAT_NOIBO_*, kèm WARNING "deprecated env"), rồi tên Zalo (ZALO_USER_*: bản cũ chạy chung lớp Zalo
# nên đọc tên Zalo — THỪA HƯỞNG, một WARNING "inherited env …" mỗi tên mỗi tiến trình; KHÔNG mang chữ "deprecated" để công cụ đổi tên
# biến bỏ qua: kênh Zalo vẫn dùng đúng tên đó, đổi tên là mất cấu hình của Zalo). Hai danh sách chat riêng do __init__ đọc riêng (không qua
# _platform_env): chat riêng ĐƯỢC PHÉP (ALLOWED_DIRECT_CHATS) không bao giờ lấy tên Zalo; chat riêng ĐẶC QUYỀN lấy
# ZALO_USER_PRIVILEGED_DIRECT_CHATS khi tên của kênh không cho chat nào (như bản cũ) — cũng báo "inherited env".
_LEGACY_ENV_PREFIX = "CHAT_NOIBO"
_INHERITED_ENV_PREFIX = "ZALO_USER"
_NEVER_INHERIT = frozenset({"HOME_CHANNEL"})   # mã chat của Zalo không có nghĩa ở kênh này
_OWN_ENV_ONLY = frozenset({"ALLOWED_DIRECT_CHATS", "PRIVILEGED_DIRECT_CHATS"})
# Cổng quyền của Hermes: danh sách người dùng + công tắc "cho mọi người" — Hermes đọc HAI biến theo tên register() đưa (_authz_env_names:
# đóng an toàn, không ghép danh sách của kênh với công tắc mở của Zalo). Adapter đọc cùng tên đó (_platform_env) → plugin và Hermes thấy
# cùng một cấu hình quyền.
_AUTHZ_ENV = ("ALLOWED_USERS", "ALLOW_ALL_USERS")
_inherited_warned: set = set()
_inherited_lock = threading.Lock()


def _warn_inherited(old: str, new: str) -> None:
    with _inherited_lock:
        if old in _inherited_warned:
            return
        _inherited_warned.add(old)
    logger.warning("inherited env %s (set %s to decouple)", old, new)


def _csv(name: str, *legacy: str) -> set:
    return {x.strip() for x in (env(name, *legacy) or "").split(",") if x.strip()}


class WorkchatAdapter(_core.ChatAdapter):
    """ChatAdapter trên máy chủ chat nội bộ (bộ vận chuyển WorkchatTransport)."""

    platform_name = PLATFORM
    env_prefix = "WORKCHAT"
    log_label = PLATFORM
    _base_logger = logger
    context_header = CONTEXT_HEADER
    directory_platform = "zalo-user"   # tên nhóm: danh bạ Hermes của kênh Zalo (ID nhóm ở đây là ID Zalo cũ)
    roles_user_column = "zalo_id"      # bảng phân vai: ID người dùng ở đây là ID Zalo cũ (identity-map.json)
    thread_name_prefix = "workchat"
    legacy_feature_env = SHARED_FEATURE_ENV   # sổ chat, xử lý bù, gom ảnh: kho dùng chung với kênh Zalo

    def __init__(self, config, **kwargs):
        # Gateway (đường nghe tin): thư mục trạng thái cũ <HERMES_HOME>/chat-noibo dời sang tên mới ở đây (state_dir(migrate=True)).
        super().__init__(config, platform=self.platform_name, env_prefix=self.env_prefix,
                         transport=WorkchatTransport(state=state_dir(migrate=True)))
        extra = getattr(config, "extra", {}) or {}
        # Danh sách chat riêng được phép của nền tảng NÀY (không lẫn danh sách Zalo, trừ khi đối chiếu cùng ID).
        direct = _csv("WORKCHAT_ALLOWED_DIRECT_CHATS", "CHAT_NOIBO_ALLOWED_DIRECT_CHATS") | {str(x) for x in extra.get("direct_chat_ids", []) if str(x)}
        direct -= _obsolete_only_chats()   # route còn khoá cũ chat-noibo: không nhận (ERROR ở _configured_routes)
        self._direct_chat_ids = direct
        # Chat riêng đặc quyền (mang quyền: bộ toolset đặc quyền + _is_group_admin): tên của kênh; không cho chat nào thì thừa hưởng tên Zalo
        # như bản cũ (giao với danh sách chat riêng của kênh này), có báo inherited env khi thật sự dùng.
        privileged = _csv("WORKCHAT_PRIVILEGED_DIRECT_CHATS", "CHAT_NOIBO_PRIVILEGED_DIRECT_CHATS") & direct
        if not privileged:
            privileged = _csv(f"{_INHERITED_ENV_PREFIX}_PRIVILEGED_DIRECT_CHATS") & direct
            if privileged:
                _warn_inherited(f"{_INHERITED_ENV_PREFIX}_PRIVILEGED_DIRECT_CHATS", f"{self.env_prefix}_PRIVILEGED_DIRECT_CHATS")
        self._privileged_direct_chat_ids = privileged
        self._group_chat_ids = {str(v) for v in extra.get("group_chat_ids", []) if str(v) and str(v) not in direct}
        self._allowed_chats = {str(v) for v in extra.get("allowed_chats", []) if str(v)} | direct
        self._groups = {chat_id: {"allow_from": ["*"]} for chat_id in self._group_chat_ids}

    def _outbound_block_reason(self, chat_id: Any, path: str) -> Optional[str]:
        """Cổng chặn chung (send, react, typing, tệp) của lõi: cuộc trò chuyện trong outbound-deny.json của kênh này không nhận gì từ trợ lý.
        Bộ vận chuyển chặn thêm một lần ở request() (đường gửi một lần ``hermes send`` không qua adapter của gateway)."""
        return _outbound_deny.blocked(PLATFORM, [chat_id])

    def _platform_env(self, name: str, default: Optional[str] = None) -> Optional[str]:
        """``WORKCHAT_<X>``, chưa đặt thì ``CHAT_NOIBO_<X>`` (một WARNING ``deprecated env`` mỗi tên), rồi ``ZALO_USER_<X>`` (ALLOWED_USERS,
        ALLOW_ALL_USERS, SELF_LISTEN, STATUS_PATH, GROUP_ADMIN_IDS — như bản cũ; một WARNING ``inherited env`` mỗi tên). Hai danh sách chat
        riêng ở đây chỉ đọc tên của kênh — __init__ tự đọc chúng (chat riêng đặc quyền có thừa hưởng tên Zalo ở đó). Hai biến cổng quyền
        (ALLOWED_USERS, ALLOW_ALL_USERS) đọc đúng tên register() đưa Hermes — ``_authz_env_names``.

        Tên của kênh ĐÃ đặt (``key in os.environ``, rỗng vẫn tính) mà ``CHAT_NOIBO_<X>`` mang giá trị KHÁC → tên của kênh thắng, thêm một
        WARNING ``deprecated env CHAT_NOIBO_<X> ignored (WORKCHAT_<X> set)``. Tên Zalo thừa hưởng KHÔNG nằm trong luật này:
        kênh Zalo còn đọc nó, nên tách đôi (WORKCHAT_<X> + ZALO_USER_<X> khác giá trị) là trạng thái bình thường, không cảnh báo."""
        if name in _AUTHZ_ENV:   # cổng quyền: cùng tên Hermes đọc (register())
            return os.environ.get(_authz_env_names()[name], default)
        key = f"{self.env_prefix}_{name}"
        if key in os.environ or name in _OWN_ENV_ONLY:
            if name not in _OWN_ENV_ONLY:   # hai danh sách chat riêng do __init__ đọc qua env() (rỗng = chưa đặt): env() tự báo đúng, ở đây báo sẽ sai
                warn_legacy_ignored(key, f"{_LEGACY_ENV_PREFIX}_{name}")
            return os.environ.get(key, default)
        old = f"{_LEGACY_ENV_PREFIX}_{name}"
        if old in os.environ:
            _warn_once("env", old, key)
            return os.environ[old]
        inherited = f"{_INHERITED_ENV_PREFIX}_{name}"
        if name not in _NEVER_INHERIT and inherited in os.environ:
            _warn_inherited(inherited, key)
            return os.environ[inherited]
        return default

    # ---- kho dùng chung với kênh Zalo (sổ chat mặc định một bản mỗi tiến trình; lõi giữ khoá dọn sổ)
    def _default_chat_log_db(self) -> str:
        return _chat_log_store.default_db_path()

    def _new_chat_log(self, db_path: str):
        return _chat_log_store.open_store(db_path)

    def _chat_log_retention_days(self) -> int:
        return CHAT_LOG_RETENTION_DAYS


# ------------------------------------------------------------------------------------------------ đăng ký nền tảng
_obsolete_route_logged = False


def _routes() -> List[Dict[str, Any]]:
    """Các mục ``gateway.profile_routes`` trong config.yaml của Hermes (cùng cách đọc với kênh Zalo); đọc hỏng thì ném lỗi."""
    import yaml

    raw = yaml.safe_load((PLUGIN_DIR.parent.parent / "config.yaml").read_text(encoding="utf-8")) or {}
    return [r for r in (raw.get("gateway") or {}).get("profile_routes") or [] if isinstance(r, dict)]


def _route_chats(routes: List[Dict[str, Any]], platform: str) -> set:
    return {str(r.get("chat_id")) for r in routes if str(r.get("platform", "")).lower() == platform and r.get("chat_id")}


def _configured_routes() -> List[str]:
    """ID chat route cho nền tảng này. Route khoá cũ ``chat-noibo`` KHÔNG nhận — một dòng ERROR mỗi tiến trình nêu việc phải làm
    (không im lặng bỏ tin)."""
    global _obsolete_route_logged
    try:
        routes = _routes()
    except Exception as exc:  # noqa: BLE001
        logger.error("%s: không đọc được route: %s", PLATFORM, exc)
        return []
    obsolete = [str(r.get("name") or r.get("chat_id")) for r in routes if str(r.get("platform", "")).lower() == LEGACY_PLATFORM]
    if obsolete and not _obsolete_route_logged:
        _obsolete_route_logged = True
        logger.error("%s: route platform '%s' is obsolete — rename to '%s' in gateway.profile_routes (%d route(s) not received: %s)",
                     PLATFORM, LEGACY_PLATFORM, PLATFORM, len(obsolete), ", ".join(obsolete))
    return sorted(_route_chats(routes, PLATFORM))


def _obsolete_only_chats() -> set:
    """Chat chỉ còn route khoá cũ (không có route ``workchat``): adapter KHÔNG mở chúng dù có trong danh sách chat riêng của .env — nếu
    không, tin chat riêng đó lọt vào Hermes mà không route nào khớp và rơi sang profile mặc định (sai trợ lý). Đọc hỏng → tập rỗng (lỗi
    đọc đã báo ở _configured_routes)."""
    try:
        routes = _routes()
    except Exception:  # noqa: BLE001
        return set()
    return _route_chats(routes, LEGACY_PLATFORM) - _route_chats(routes, PLATFORM)


def _authz_env_names() -> Dict[str, str]:
    """Tên biến cổng quyền mà Hermes và adapter cùng đọc: ``{"ALLOWED_USERS": <tên>, "ALLOW_ALL_USERS": <tên>}``.

    Mỗi biến lấy tiền tố đầu tiên có giá trị theo thứ tự WORKCHAT → CHAT_NOIBO (WARNING deprecated) → ZALO_USER (thừa hưởng như bản cũ,
    WARNING inherited); không có thì tên WORKCHAT. Đóng an toàn: công tắc "cho mọi người" KHÔNG lấy từ tiền tố kém cụ thể hơn tiền tố của
    danh sách (danh sách của kênh không bao giờ bị công tắc mở của Zalo vô hiệu), còn một giá trị đặt rõ ở tên của kênh (kể cả ``false``)
    chặn việc thừa hưởng tên Zalo. Không đặt gì ở kênh thì cả hai là tên Zalo đúng như Hermes đọc trước đổi khoá. Khi
    không tên nào được đặt → WORKCHAT (Hermes thấy cổng rỗng như hôm nay với tên Zalo)."""
    own = WorkchatAdapter.env_prefix
    order = (own, _LEGACY_ENV_PREFIX, _INHERITED_ENV_PREFIX)

    def first(name: str, candidates) -> Optional[str]:
        return next((p for p in candidates if (os.environ.get(f"{p}_{name}") or "").strip()), None)

    list_prefix = first("ALLOWED_USERS", order)
    scope = order if list_prefix is None else order[:order.index(list_prefix) + 1]
    allow_prefix = first("ALLOW_ALL_USERS", scope) or list_prefix or own
    chosen = {"ALLOWED_USERS": list_prefix or own, "ALLOW_ALL_USERS": allow_prefix}
    for name, prefix in chosen.items():
        if prefix == own and (os.environ.get(f"{own}_{name}") or "").strip():
            warn_legacy_ignored(f"{own}_{name}", f"{_LEGACY_ENV_PREFIX}_{name}")   # tên của kênh thắng: tên cũ khác giá trị bị bỏ qua
        elif prefix == _LEGACY_ENV_PREFIX and (os.environ.get(f"{prefix}_{name}") or "").strip():
            _warn_once("env", f"{prefix}_{name}", f"{own}_{name}")
        elif prefix == _INHERITED_ENV_PREFIX and (os.environ.get(f"{prefix}_{name}") or "").strip():
            _warn_inherited(f"{prefix}_{name}", f"{own}_{name}")
    return {name: f"{prefix}_{name}" for name, prefix in chosen.items()}


def _required_env() -> List[str]:
    """``required_env`` cho Hermes: địa chỉ máy chủ + MỌI tên khoá trợ lý đang có giá trị (tên đọc trước tiên đứng đầu). Hermes gỡ các tên này
    khỏi môi trường tiến trình con — có cả tên mới lẫn tên cũ (vd xoay khoá bằng script cũ sau khi đổi tên .env) thì gỡ cả hai."""
    token = env_name(*TOKEN_ENV)
    return [env_name(*URL_ENV), token, *[n for n in TOKEN_ENV if n != token and (os.environ.get(n) or "").strip()]]


def _env_enablement() -> Optional[Dict[str, Any]]:
    if not _enabled():
        return None
    chats = _configured_routes()
    direct = sorted(_csv("WORKCHAT_ALLOWED_DIRECT_CHATS", "CHAT_NOIBO_ALLOWED_DIRECT_CHATS").intersection(chats))
    groups = sorted(set(chats).difference(direct))
    return {"group_policy": "allowlist", "allowed_chats": chats, "direct_chat_ids": direct, "group_chat_ids": groups,
            "groups": {c: {"allow_from": ["*"]} for c in groups}}


async def _standalone_send(pconfig, chat_id: str, message: str, *, thread_id: Optional[str] = None,
                           media_files: Optional[List[Any]] = None, force_document: bool = False) -> Dict[str, Any]:
    """Gửi một lần (cron, gui_zalo.py, ``hermes send --to workchat:<id>``): HTTPS thẳng, không mở kết nối nhận tin."""
    if not chat_id:
        return {"error": f"{PLATFORM} standalone send: thiếu chat_id"}
    if not _enabled():
        return {"error": f"{PLATFORM} standalone send: thiếu {URL_ENV[0]} / {TOKEN_ENV[0]}"}
    t = WorkchatTransport()
    try:
        await t.start()
        r = await t.request({"op": "connect", "listen": False}, timeout=60)
        if not r.get("ok"):
            return {"error": str(r.get("error", r))}
        paths = []
        for d in media_files or []:
            p = d[0] if isinstance(d, (list, tuple)) and d else d
            if isinstance(p, (str, os.PathLike)) and os.fspath(p):
                paths.append(os.fspath(p))
        if paths:
            r = await t.request({"op": "send_attachment", "thread_id": str(chat_id), "paths": paths, "caption": (message or "")[:2000]}, timeout=300)
            return {"success": True, "message_id": r.get("msg_id")} if r.get("ok") else {"error": str(r.get("error", r))}
        last = None
        for chunk in _core._split_message(message or "") or [""]:
            r = await t.request({"op": "send", "thread_id": str(chat_id), "message": chunk}, timeout=120)
            if not r.get("ok"):
                return {"error": str(r.get("error", r))}
            last = r.get("msg_id") or last
        return {"success": True, "message_id": last}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{PLATFORM} standalone send: {type(exc).__name__}: {exc}"}
    finally:
        await t.stop()


def _owner_scope_ok() -> bool:
    """Một khoá trợ lý = một kết nối nhận tin (như M-1 của Zalo): chỉ home Hermes sở hữu plugin được mở; profile phụ bật nhầm nền tảng
    thì từ chối (kết nối thứ hai trên cùng khoá giành luồng nhận tin của gateway). Không rõ phạm vi (ngoài Hermes) thì không chặn."""
    owner = _core._owner_home(PLUGIN_DIR)
    current = _core._foreign_scope(owner)
    if current is None:
        return True
    logger.error("%s: từ chối mở kết nối thứ hai — profile home %s bật nền tảng %s nhưng khoá trợ lý thuộc Hermes home "
                 "%s. Một khoá = một kết nối nhận tin: route nhóm sang profile bằng gateway.profile_routes và gỡ plugin khỏi "
                 "plugins.enabled của profile đó.", PLATFORM, current, PLATFORM, owner)
    return False


def validate_config(config) -> bool:
    """Một khoá trợ lý = một kết nối nhận tin: chỉ home gốc của Hermes được mở; bộ lọc trước mô hình phải nạp được."""
    if not _owner_scope_ok() or not _enabled():
        return False
    try:
        _core._load_ingress_policy(getattr(config, "extra", {}) or {})
    except _core.PolicyError as exc:
        logger.error("%s: bộ lọc trước mô hình không hợp lệ: %s", PLATFORM, exc)
        return False
    return True


def _app_name() -> str:
    """Tên ứng dụng chat hiện trong lời nhắc mô hình: WORKCHAT_APP_NAME; không đặt thì gọi chung."""
    return os.environ.get("WORKCHAT_APP_NAME", "").strip() or "the workchat app"


def register(ctx) -> None:
    # Tên biến Hermes tự đọc: đưa đúng TÊN đang đặt (xem docstring mô-đun) — tên mới, chưa có thì tên cũ, không có gì thì tên mới.
    authz = _authz_env_names()
    ctx.register_platform(
        name=PLATFORM,
        label="Workchat",
        adapter_factory=lambda cfg: WorkchatAdapter(cfg),
        check_fn=_enabled,
        validate_config=validate_config,
        is_connected=lambda cfg: _enabled(),
        # required_env còn là danh sách Hermes gỡ khỏi môi trường tiến trình con (khoá trợ lý không lọt sang terminal / MCP): mọi tên khoá
        # đang có giá trị; plugin.yaml khai thêm cả hai tên khoá là mật.
        required_env=_required_env(),
        install_hint=(f"Khoá trợ lý: cấp ở máy chủ ứng dụng chat rồi ghi {TOKEN_ENV[0]} vào .env ("
                      f"tên cũ {TOKEN_ENV[1]} còn đọc được)."),
        env_enablement_fn=_env_enablement,
        # kênh nhà của lịch gửi: tên của kênh hoặc tên cũ của kênh — KHÔNG thừa hưởng ZALO_USER_HOME_CHANNEL (bản cũ cũng không)
        cron_deliver_env_var=env_name(f"{WorkchatAdapter.env_prefix}_HOME_CHANNEL", f"{_LEGACY_ENV_PREFIX}_HOME_CHANNEL"),
        standalone_sender_fn=_standalone_send,
        allowed_users_env=authz["ALLOWED_USERS"],
        allow_all_env=authz["ALLOW_ALL_USERS"],
        max_message_length=MAX_MESSAGE_LENGTH,
        emoji="💬",
        pii_safe=False,
        allow_update_command=False,
        platform_hint=(
            f"You are chatting in {_app_name()}, a team chat app. Messages render "
            "Markdown natively: **bold**, *italic*, __underline__, ~~strike~~, headings, lists and real tables; colour tags "
            "[red]…[/red], [orange]…[/orange], [green]…[/green] for status (red = error / late, orange = warning). Tag people with "
            "<@UID:Name> exactly as on Zalo. You receive EVERY message of the groups you are a member of — follow your workspace "
            "instructions for when to stay silent and when to reply."
        ),
    )
