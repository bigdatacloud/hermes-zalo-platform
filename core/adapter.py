"""Lõi cầu nối chat cho Hermes Agent: ``ChatAdapter`` — toàn bộ logic dùng chung cho MỌI kênh chat, không biết kênh nào.

Lõi nói chuyện với kênh qua ``core.transport.Transport`` (``self.transport``). Phần riêng của từng kênh nằm ở lớp con trong
``transports/<kênh>/`` (hoặc ở mô-đun adapter của kênh), và lõi chạm tới phần đó qua các móc rỗng ``_on_*`` / ``_*_hook`` khai ở lớp
này (xem mục "Móc cho lớp con"). Mọi chữ mang tên kênh — nhãn log, dòng đầu khối ngữ cảnh, tên nền tảng trong
``channel_directory.json``, tên biến môi trường cũ của từng tính năng — là THUỘC TÍNH LỚP do lớp con khai (test dựng adapter bằng
``__new__`` không chạy ``__init__``, nên không đặt ở ``__init__``).

Cấu hình:
- theo nền tảng: ``self._platform_env(NAME)`` = ``os.environ[f"{env_prefix}_{NAME}"]`` (ALLOWED_DIRECT_CHATS, PRIVILEGED_DIRECT_CHATS,
  ALLOWED_USERS, ALLOW_ALL_USERS, SELF_LISTEN, STATUS_PATH, GROUP_ADMIN_IDS; HOME_CHANNEL do Hermes đọc theo ``cron_deliver_env_var``);
- dùng chung: ``core.settings.env("CHAT_BRIDGE_X", <tên cũ>)`` — tên cũ vẫn đọc được, mỗi tên cũ ghi một dòng WARNING mỗi tiến trình.

Log: lõi ghi qua ``self._log`` = logger của lớp con (``_base_logger``) + tiền tố ``log_label`` — tên logger và chữ log giữ đúng như khi
mã còn nằm trong adapter của kênh. Nạp được cả hai đường: trong gói Hermes (``from .core.adapter import ...``) và nạp phẳng trong test
(``from core.adapter import ...``).
"""

import asyncio
import concurrent.futures
import contextvars
import threading
import stat
import time
import types
import json
import logging
import os
import re
import unicodedata
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Dict, List, Optional

from gateway.platforms.base import (  # noqa: E402
    BasePlatformAdapter,
    SendResult,
    MessageEvent,
    MessageType,
)
from gateway.config import Platform  # noqa: E402

try:  # tải tin thoại vào cache âm thanh của Hermes (bản Hermes thiếu hàm → tin thoại báo không tải được, không rơi tin)
    from gateway.platforms.base import cache_audio_from_url as _cache_audio_from_url  # noqa: E402
except ImportError:  # pragma: no cover - Hermes cũ / test
    _cache_audio_from_url = None

try:  # tệp đính kèm cầu nối tự tải (kênh đánh dấu fetch="bridge"): gateway phân loại + lưu cache ảnh / tệp (bản Hermes thiếu hàm → báo không tải được)
    from gateway.platforms.base import cache_media_bytes_async as _cache_media_bytes_async  # noqa: E402
except ImportError:  # pragma: no cover - Hermes cũ / test
    _cache_media_bytes_async = None
try:
    from gateway.platforms.base import get_inbound_media_max_bytes as _gateway_media_max_bytes  # noqa: E402
except ImportError:  # pragma: no cover - Hermes cũ / test
    _gateway_media_max_bytes = None

try:  # Package import in Hermes; flat import in standalone regression tests.
    from .settings import config_path, data_root, env, text as ui_text
    from .messages import message_kind as _message_kind, strip_media_paths as _strip_media_paths, URL_PREFIX_MIN as _URL_PREFIX_MIN
    from . import reactions as _reactions_lib
    from ..features.ingress_policy import IngressPolicy, PolicyError, FILE_NAME as _POLICY_FILE_NAME, LEGACY_FILE_NAME as _LEGACY_POLICY_FILE_NAME
    from ..features.media_capture import MediaCapture
    from ..features.media_batch import (MediaBatch, run_command as _media_batch_run, load_config as _media_batch_load_config,
                                        make_fetcher as _media_batch_make_fetcher)
    from ..features.toolset_policy import ToolsetPolicy
    from ..features.contact_titles import ContactTitles
    from ..features import lost_turns as _lost_turns_lib
    from ..features import reply_recovery as _reply_recovery_lib
    from ..features import image_text_merge as _itm_lib
    from ..features import send_batch as _sb_lib
    from ..features import attachment_fetch as _af_lib
except ImportError:  # pragma: no cover - exercised by standalone tests
    from core.settings import config_path, data_root, env, text as ui_text
    from core.messages import message_kind as _message_kind, strip_media_paths as _strip_media_paths, URL_PREFIX_MIN as _URL_PREFIX_MIN
    from core import reactions as _reactions_lib
    from features.ingress_policy import IngressPolicy, PolicyError, FILE_NAME as _POLICY_FILE_NAME, LEGACY_FILE_NAME as _LEGACY_POLICY_FILE_NAME
    from features.media_capture import MediaCapture
    from features.media_batch import (MediaBatch, run_command as _media_batch_run, load_config as _media_batch_load_config,
                                      make_fetcher as _media_batch_make_fetcher)
    from features.toolset_policy import ToolsetPolicy
    from features.contact_titles import ContactTitles
    from features import lost_turns as _lost_turns_lib
    from features import reply_recovery as _reply_recovery_lib
    from features import image_text_merge as _itm_lib
    from features import send_batch as _sb_lib
    from features import attachment_fetch as _af_lib

logger = logging.getLogger(__name__)
# Thư mục gốc plugin (cha của core/) — mặc định cho các tệp cấu hình cạnh plugin; lớp con trả thư mục của nó qua _plugin_root().
_PLUGIN_ROOT = Path(__file__).resolve().parent.parent


class _LabelLog(logging.LoggerAdapter):
    """Logger của lớp con + tiền tố ``<nhãn>: `` cho mọi dòng — chữ log và tên logger giữ đúng như khi mã nằm trong adapter của kênh
    (bộ đối soát đọc theo chữ; test gắn handler vào logger của mô-đun adapter)."""

    def __init__(self, base: logging.Logger, label: str) -> None:
        super().__init__(base, {})
        self.label = label

    def process(self, msg, kwargs):
        return f"{self.label}: {msg}", kwargs


# Log của các hàm cấp mô-đun khi bên gọi không truyền log của adapter (test gọi thẳng hàm).
_LOG = _LabelLog(logger, "chat-bridge")

# "ĐANG SOẠN TIN" THEO PHIẾU VIỆC MÁY CHỦ (trợ lý trả lời "đang gửi ảnh…" rồi nhóm im cả phút —
# gateway chỉ gõ trong lượt LLM, ảnh do máy chủ dựng SAU lượt). Thư mục phiếu việc (JSON có chat_id; phiếu còn = việc chưa xong, máy
# chủ xoá sau khi gửi tới nơi) -> gateway gõ vào đúng chat đã route tới khi phiếu biến mất. Rỗng = tắt. Phiếu cũ hơn MAX_S = máy chủ
# treo -> thôi gõ. Nhịp gõ EVERY_S: máy người nhận tự giữ "đang soạn tin" vài giây sau mỗi lần nhận; mỗi lần là một lệnh HTTPS bằng tài
# khoản cá nhân -> đừng hạ xuống mức mili giây (dễ bị chặn tần suất). QUIET_S: vừa gửi qua hàng đợi máy chủ thì im, khỏi nháy sau ảnh.
TYPING_JOB_DIRS = [Path(p.strip()) for p in re.split(r"[,:]", env("CHAT_BRIDGE_TYPING_JOB_DIRS", "ZALO_USER_TYPING_JOB_DIRS", default="")) if p.strip()]
TYPING_JOB_MAX_S = max(30, int(env("CHAT_BRIDGE_TYPING_JOB_MAX_S", "ZALO_USER_TYPING_JOB_MAX_S", default="300") or 300))
TYPING_JOB_EVERY_S = max(1.0, float(env("CHAT_BRIDGE_TYPING_JOB_EVERY_S", "ZALO_USER_TYPING_JOB_EVERY_S", default="2") or 2))
# MỘT bộ lập lịch cho mọi chat có phiếu (không phải một vòng / chat): mỗi TICK quét phiếu (stat, phiếu không đổi thì khỏi đọc lại),
# chat nào tới nhịp thì gõ, chat lâu chưa được gõ nhất được ưu tiên khi trần tổng thiếu (không chat nào bị bỏ đói); phiếu biến mất là
# nhịp kế tiếp im ngay.
TYPING_JOB_TICK_S = 0.25
TYPING_JOB_IDLE_TICK_S = 1.0       # không chat nào có phiếu: quét thưa hơn
TYPING_QUIET_AFTER_SEND_S = 6.0    # chỉ sau FILE / ẢNH (tin chữ của trợ lý KHÔNG làm im)
# CHẶN TẢI cho MỌI lần gõ: mỗi chat cách nhau ≥ MIN_GAP
# (lượt LLM + phiếu chạy song song không gõ gấp đôi); cả tài khoản ≤ MAX_PER_S lần/giây (thùng token; thiếu thì
# BỎ lần gõ — typing là tín hiệu phụ, không xếp hàng, không để kênh chặn tần suất cả tài khoản).
TYPING_MIN_GAP_S = max(0.0, float(env("CHAT_BRIDGE_TYPING_MIN_GAP_S", "ZALO_USER_TYPING_MIN_GAP_S", default="1.5") or 1.5))
TYPING_MAX_PER_S = max(1.0, float(env("CHAT_BRIDGE_TYPING_MAX_PER_S", "ZALO_USER_TYPING_MAX_PER_S", default="10") or 10))
TYPING_REQUEST_TIMEOUT_S = 15.0    # hạn một lệnh gõ tới sidecar; MỖI chat chỉ một lệnh gõ đang bay
TYPING_TURN_RESERVE = 2.0          # token để dành cho gõ của lượt LLM (người đang chờ trả lời) — bộ lập lịch phiếu không lấy hết
# TIN ĐẾN DƯỚI TẢI (tests/test_load_platform.py): vòng nhận tin xử lý TUẦN TỰ nên một bước chậm của MỘT chat — nhóm mới
# chưa có tên hỏi get_group_info (chờ tới 20 giây), DB log chat bị khoá (sqlite chờ tới 5 giây NGAY TRÊN vòng sự kiện) — làm trễ tin của
# MỌI chat (đo: p50 13 giây, p99 19 giây) và đứng cả gõ / gửi. Nay: mỗi chat một hàng đợi + worker (thứ tự trong chat giữ nguyên, chat chậm
# không kéo chat khác; worker rảnh INBOUND_IDLE_S thì tự thôi); log chat ghi ở MỘT luồng riêng, không chờ (capture là phụ, fail-open);
# tên nhóm hỏi được thì nhớ GROUP_NAME_TTL_S, hỏi hỏng thì 10 phút sau mới hỏi lại.
INBOUND_IDLE_S = 60.0
# VÒNG ĐỜI SIDECAR: vòng sự kiện kiểm sidecar còn sống mỗi
# EVENT_IDLE_TICK_S; nối lại bị từ chối thì dừng hẳn tiến trình rồi thử lại với khoảng chờ RESTART_BACKOFF_S → gấp đôi → tối đa 60 giây.
# (Trần dòng stdout SIDECAR_LINE_LIMIT và hạn dừng SIDECAR_STOP_READ_WAIT_S nằm ở bộ vận chuyển.)
EVENT_IDLE_TICK_S = 5.0
# vòng sự kiện gateway dùng chung cho mọi profile (multiplex) — đo trễ đánh thức, cảnh báo khi đứng ≥ ngưỡng
LOOP_LAG_TICK_S = 1.0
LOOP_LAG_WARN_S = max(0.5, float(env("CHAT_BRIDGE_LOOP_LAG_WARN_S", "ZALO_USER_LOOP_LAG_WARN_S", default="2") or 2))
LOOP_LAG_WARN_EVERY_S = 60.0
# Lúc gateway khởi động Hermes nạp lần lượt mọi profile multiplex (đồng bộ, ~1 giây / profile — đo 16 profile, đứng 2,3 giây)
# ngay sau khi kênh nối → trong khoảng này chỉ đếm riêng + 1 dòng INFO tổng, không WARNING "ĐỨNG" (bộ đối soát đếm là lỗi).
LOOP_LAG_WARMUP_S = max(0.0, float(env("CHAT_BRIDGE_LOOP_LAG_WARMUP_S", "ZALO_USER_LOOP_LAG_WARMUP_S", default="120") or 120))
RESTART_BACKOFF_S = 2.0
# lấy bù tin: tin kênh trả lại sau khi nối mà gửi cách đây quá ngưỡng này thì chỉ ghi log chat + media capture, không đưa
# trợ lý trả lời (câu hỏi đã cũ). Restart gateway hở ~51–64 giây — 15 phút dư cho cả sidecar nối lại nhiều lần.
RECOVER_REPLY_MAX_AGE_S = float(env("CHAT_BRIDGE_RECOVER_REPLY_MAX_AGE_S", "ZALO_USER_RECOVER_REPLY_MAX_AGE_S", default="900"))
# sổ chính sách im / được nói của lượt gần nhất mỗi phiên — Hermes chạy tiếp lượt bị ngắt sau khi gateway chết bằng
# sự kiện nội bộ không mang chính sách; sổ nằm cạnh plugin (volume, sống qua container chết). Giữ 7 ngày.
LOST_TURNS_EVERY_S = 20.0        # nhịp tìm cuộc chat bị Hermes ≥ 1.0 tạm dừng vì lượt mất (features/lost_turns.py)
LOST_TURNS_NOTIFY_MAX_AGE_S = 24 * 3600.0   # tin cũ hơn: mở lại cuộc chat nhưng không nhắn người hỏi nữa
INTAKE_ALERT_GAP_S = 3600.0      # cùng chat + cùng loại sự cố nhận tin: báo quản trị tối đa một lần trong chừng này
TURN_RECORDS_MAX = 5000   # số tin (chat, mã tin) còn nhớ chính sách nói / im; cũ nhất bỏ trước
TURN_POLICY_KEEP_S = 7 * 86400


# sổ chính sách lượt chụp ĐÚNG lúc tiến trình nạp lần đầu = trạng thái lúc gateway trước chết (một bản / tiến trình,
# chung mọi đối tượng adapter). Câu Hermes giao lại sau khi chết thuộc lượt dở của tiến trình TRƯỚC — lượt mới sau khởi động không tính.
_TURN_POLICY_AT_START: Optional[Dict[str, Any]] = None
# GỬI NHIỀU ĐOẠN: Hermes _send_with_retry gửi lại cả câu (kèm "(Response formatting failed…") khi send() báo hỏng
# mà lỗi không phải mạng — nên đoạn sau hỏng khi đoạn trước ĐÃ tới nơi thì thử lại đoạn đó một lần rồi báo thành công; hết giờ
# trả "timed out" (Hermes không gửi lại vì có thể đã tới); đoạn đầu hỏng vì chưa nối / mạng → retryable (chưa gửi gì).
_AUTH_ERROR_RE = re.compile(r"credential|revoked|qr login|\b401\b|\b403\b|unauthori[sz]ed|forbidden|session expired|not logged",
                            re.IGNORECASE)
# Cookie đã lưu không còn đăng nhập được (zca-js chỉ ném "Đăng nhập thất bại", không kèm mã máy chủ): là hỏng đăng nhập, nhưng
# để THỬ LẠI — thông tin đăng nhập mới ghi vào đúng tệp (đăng nhập lại ở tiến trình khác) được nhận ở lần nối lại sau.
_LOGIN_FAILED_RE = re.compile(r"Đăng nhập thất bại|login failed", re.IGNORECASE)
SEND_CHUNK_RETRY_DELAY_S = 1.5
SEND_TIMEOUT_S = 150   # > hạn chót cổng gửi của sidecar (110 giây) + vài lần gửi — test_adapter_structure.py canh; bản 60
                       # giây: 40 đoạn dồn dưới giới hạn tốc độ → đoạn chậm nhất 63 giây → adapter báo hết giờ, đoạn sau của câu bị bỏ
# Lỗi "chưa gửi được gì, thử lại được": sidecar chưa nối / đang khởi động lại (thử tải sidecar-chet: hồi sau ~5,5 giây), mạng chập.
# Thử lại ngay trong send() với khoảng chờ 1,5 → 3 → 6 giây (tối đa SEND_RECOVER_RETRIES lần, trong SEND_RECOVER_WAIT_S) để câu
# trả lời vẫn tới — không đẩy sang Hermes (Hermes hết lượt thử là gửi câu tiếng Anh "Message delivery failed…" vào nhóm).
SEND_RECOVER_RETRIES = 3
SEND_RECOVER_WAIT_S = 15.0
_SEND_RETRYABLE_RE = re.compile(
    r"not connected|fetch failed|econnreset|econnrefused|eai_again|socket hang up|sidecar output closed|sidecar not running"
    r"|connection lost|connectionreset|broken pipe", re.IGNORECASE)
# Chữ Hermes tự thêm khi gửi hỏng (base.py _send_with_retry) — kênh chat không có "lỗi định dạng": bỏ tiền tố, câu báo lỗi tiếng Anh
# không vào nhóm (DM thì nói tiếng Việt).
_HERMES_PLAIN_FALLBACK_RE = re.compile(r"^\(Response formatting failed, plain text:\)\s*")
_HERMES_DELIVERY_FAILED_PREFIX = "\u26a0\ufe0f Message delivery failed after multiple attempts"
_DELIVERY_FAILED_TEXT = ui_text("delivery_failed", "\u26a0\ufe0f Gửi câu trả lời không được sau nhiều lần thử (yêu cầu đã xử lý xong) — vui lòng nhắn lại để nhận "
                       "câu trả lời.")
INBOUND_MAX_QUEUE = 2000           # mỗi chat; vượt thì bỏ tin mới + cảnh báo (chặn phình bộ nhớ khi một chat bị spam)
CHAT_LOG_MAX_PENDING = 5000        # việc ghi log chat đang chờ; vượt thì bỏ ghi (không bao giờ chặn tin)
# xử lý bù (features/reply_recovery.py): lượt quét đầu sau khi khởi động chờ chừng này giây; tối đa bao nhiêu tin MỘT nhóm được phát lại mỗi lượt
REPLY_RECOVERY_START_DELAY_S = 300.0
REPLY_RECOVERY_MAX_PER_RUN = 30
GROUP_NAME_TTL_S = 6 * 3600
GROUP_INFO_TIMEOUT_S = 8.0



def _read_small_regular(path: str, limit: int) -> Optional[bytes]:
    """Đọc file THƯỜNG ≤ limit byte; None nếu không phải file thường / quá cỡ. O_NOFOLLOW: tráo symlink giữa lúc quét không theo;
    O_NONBLOCK: tráo FIFO vào không treo luồng quét."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        chunks: List[bytes] = []
        total = 0
        while total <= limit:
            chunk = os.read(fd, limit + 1 - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        return None if total > limit else b"".join(chunks)
    finally:
        os.close(fd)

# Bộ quyền theo nhóm chat (features/toolset_policy.py): MỘT bảng cho cả tài khoản (một adapter phục vụ mọi profile multiplex);
# đọc <plugin>/chat-toolsets.json (hoặc biến CHAT_TOOLSETS_FILE) mỗi lần tra (chỉ một lệnh stat), đổi tệp tự nạp lại.
_CHAT_TOOLSETS = ToolsetPolicy()
MAX_MESSAGE_LENGTH = 1900  # trần một tin của kênh 2000, chừa chỗ dư

# OpenClaw workspaces historically emitted ``media: file:///...``. Hermes's
# core MEDIA extractor expects a filesystem path after MEDIA:, so the URI form
# otherwise reaches the chat as visible text. Keep this transport-boundary shim
# narrow: only whole-line directives under the persistent /opt/data volume are
# eligible, and the sidecar still enforces its upload allowlist + regular-file
# check before any bytes leave the host.
_LEGACY_FILE_MEDIA_RE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?media:[ \t]*file://"
    r"(?P<path>" + re.escape(data_root()) + r"/[^\s`\"'<>]+)[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _truthy_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _csv_set(raw: str) -> set:
    return {item.strip() for item in (raw or "").split(",") if item.strip()}


# NGỮ CẢNH NHÓM: mặc định cả nhóm một ngữ cảnh; muốn tách từng người thì đổi cấu hình.
# Hermes dựng khoá phiên nhóm có user_id khi `group_sessions_per_user: true` nhưng
# với THREAD thì phiên CHUNG mọi người (session.build_session_key: có thread_id ⇒ bỏ user_id, trừ khi thread_sessions_per_user).
# ⇒ nhóm dùng chung: gắn thread_id cố định — mọi đường dựng khoá trong gateway (adapter, session_store, run.py) khớp nhau,
# user_id vẫn giữ cho phân quyền; gateway tự ghi tên người gửi vào tin ở phiên chung. Version-sensitive (Hermes 2026.10):
# build_session_key + is_shared_multi_user_session trong gateway/session.py.
# Cấu hình: CHAT_BRIDGE_GROUP_CONTEXT=shared|per_user (hoặc extra group_context) · ghi đè từng nhóm:
# CHAT_BRIDGE_GROUP_CONTEXT_SHARED_CHATS / CHAT_BRIDGE_GROUP_CONTEXT_PER_USER_CHATS (csv) hoặc extra group_context_overrides {chat_id: mode}.
GROUP_SHARED_THREAD = "nhom"
_GROUP_CONTEXT_ALIAS = {"shared": "shared", "chung": "shared", "group": "shared",
                        "per_user": "per_user", "rieng": "per_user", "user": "per_user", "per-user": "per_user"}


def _group_context_mode(value, default: str = "shared") -> str:
    return _GROUP_CONTEXT_ALIAS.get(str(value or "").strip().lower(), default)


def _parse_group_context(extra) -> tuple:
    """-> (chế độ mặc định, {chat_id: chế độ}). Biến môi trường thắng extra; giá trị lạ → shared."""
    extra = extra or {}
    mode = _group_context_mode(env("CHAT_BRIDGE_GROUP_CONTEXT", "ZALO_USER_GROUP_CONTEXT") or extra.get("group_context"))
    overrides = {str(k): _group_context_mode(v) for k, v in (extra.get("group_context_overrides") or {}).items()}
    for chat in _csv_set(env("CHAT_BRIDGE_GROUP_CONTEXT_SHARED_CHATS", "ZALO_USER_GROUP_CONTEXT_SHARED_CHATS")):
        overrides[chat] = "shared"
    for chat in _csv_set(env("CHAT_BRIDGE_GROUP_CONTEXT_PER_USER_CHATS", "ZALO_USER_GROUP_CONTEXT_PER_USER_CHATS")):
        overrides[chat] = "per_user"
    return mode, overrides


def _strip_markdown(text: str) -> str:
    """Chat bubbles are plain text — collapse the heaviest markdown."""
    import re

    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text, flags=re.S)
    text = re.sub(r"(?<!\w)\*(.+?)\*(?!\w)", r"\1", text, flags=re.S)
    text = re.sub(r"(?m)^[ \t]*#{1,6}\s+", "", text)   # chỉ tiêu đề đầu dòng — "#12" (số phiếu) phải còn
    text = re.sub(r"`{1,3}([^`]*)`{1,3}", r"\1", text)
    text = _MENTION_TOKEN_RE.sub(r"@\2", text)   # chú thích ảnh / tệp không mang tag: token <@UID:Tên> chỉ còn "@Tên"
    text = _REACT_TOKEN_RE.sub("", text)   # chú thích không thả cảm xúc: token <react:…> bỏ hẳn
    return text


# Token tag người trong tin gửi đi — cùng luật với MENTION_RE của bộ đổi Markdown của sidecar.
_MENTION_TOKEN_RE = re.compile(r"<@(\d{6,25}):([^<>:\r\n*_~\[\]]{1,60})>")

# THẢ CẢM XÚC lên đúng tin (theo msg_id) thay cho gửi một tin chữ xác nhận. Trợ lý viết trong câu trả lời
# `<react:like>` (= tin của lượt đang trả lời) hoặc `<react:like:<message_id>>` (tin khác CÙNG chat, id lấy từ dòng `- message_id:` của khối
# ngữ cảnh). send() thả cảm xúc rồi bỏ token; còn chữ thì gửi chữ, hết chữ thì không gửi tin nào. Cùng luật với REACT_RE của
# bộ đổi Markdown của sidecar (lớp chặn thứ hai). Tên hợp lệ + chữ dự phòng: features/reactions.json (core/reactions.py; bản chép sidecar/cam-xuc.json
# cho sidecar Node chỉ là chỗ dự phòng khi thiếu bản gốc).
_REACT_TOKEN_RE = re.compile(r"<react:([a-z_]{2,20})(?::(\d{6,25}))?>")
_REACT_MAX_PER_REPLY = 3            # trần cảm xúc mỗi câu trả lời — token thừa chỉ bị bỏ
_REACT_REMEMBER_MAX = 2000     # số tin (msg_id → cli_msg_id) adapter nhớ để thả cảm xúc; cũ nhất bỏ trước
REACT_TIMEOUT_S = 30         # > REACT_TIMEOUT_MS (20 giây) của sidecar + chờ cổng gửi
_REACTIONS: Dict[str, Dict[str, Any]] = {}   # gốc plugin → bảng cảm xúc đã đọc (đọc một lần mỗi gốc; hỏng cũng nhớ {} để không báo lại mỗi câu trả lời)
# Lượt đang trả lời (đặt quanh handle_message như _outbound_allowed; ngoài lượt — gửi tay, cron — là None):
# a = id adapter · chat · mid = message_id của tin mở lượt (`<react:like>` không kèm id thả lên tin này) · react = được thả cảm xúc ·
# quote / tags = luật nhóm bắt TRÍCH tin này / TAG [(uid, tên)] ở câu trả lời đầu tiên · da_ap = đã trích + tag một lần trong lượt.
_TURN: ContextVar = ContextVar("chat_bridge_turn", default=None)
# cụm token tag <@uid:tên> ở ĐẦU câu trả lời + khoảng trắng ngang + chữ trên cùng dòng → nhóm 1 = cụm tag (bỏ khoảng trắng cuối)
_TAG_HEAD_RE = re.compile(r"\A((?:<@\d+:[^<>\n]*>[ \t]*)*<@\d+:[^<>\n]*>)[ \t]+(?=\S)")
# "đang soạn tin" chỉ khi trợ lý THẬT SỰ sắp trả lời. Lượt NHÓM được nói mà tin KHÔNG gọi tới trợ lý
# (reply_expected is False: không tag, không trích tin trợ lý, không implicit — luật process_reply cho tin không tag, mô hình tự đánh giá
# rồi phần lớn im) = lượt đang đánh giá → send_typing bỏ mọi nhịp gõ của Hermes (_keep_typing 2 giây). Lượt gửi ra tin thật đầu tiên
# (_typing_after_outbound — đã quyết nói) → mở gõ cho phần còn lại. Giá trị: dict MỘT lượt {a, chat, giu, bo, mo, t0} — mutable vì task gõ
# của Hermes sao chép ngữ cảnh lúc tạo (create_task), gán lại biến sau đó task không thấy. Đặt trong _process_message_background (theo
# CHÍNH tin của lượt — tin chờ chạy trong tác vụ con của lượt trước). "always" = hành vi cũ (gõ suốt mọi lượt được nói).
_TURN_TYPING: ContextVar = ContextVar("chat_bridge_turn_typing", default=None)
TYPING_UNADDRESSED = (env("CHAT_BRIDGE_TYPING_UNADDRESSED", "ZALO_USER_TYPING_UNADDRESSED", default="hold") or "hold").strip().lower()


def _turn_of(adapter: Any, chat_id: Any) -> Optional[Dict[str, Any]]:
    luot = _TURN.get()
    return luot if luot and luot.get("a") == id(adapter) and luot.get("chat") == str(chat_id) else None


# Tên trong token tag `<@UID:Tên>` phải hợp luật _MENTION_TOKEN_RE — bỏ ký tự cấm, gộp khoảng trắng, cắt 60.
def _tag_name(ten: Any) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[<>:\r\n*_~\[\]]", " ", str(ten or ""))).strip()[:60].strip()


_REPLY_TAG_MAX = 5   # trần người được tự tag ở câu trả lời (người gửi + người được tag trong tin)


def _reaction_table(log: Any = None, root: Optional[Path] = None) -> Dict[str, Any]:
    """{tên: {"zca": …, "chu": …}} từ features/reactions.json dưới gốc plugin ``root`` (thiếu bản gốc thì sidecar/cam-xuc.json; xem core/reactions.py).
    Đọc một lần MỖI gốc. Thiếu / hỏng tệp → {} (token bị bỏ, không thả, không lỗi)."""
    root = Path(root or _PLUGIN_ROOT)
    key = str(root)
    bang = _REACTIONS.get(key)
    if bang is None:
        path = _reactions_lib.table_path(root)
        try:
            bang = _reactions_lib.read_table(path)
        except Exception as exc:  # noqa: BLE001
            bang = {}
            (log or _LOG).warning("%s không đọc được — không thả cảm xúc: %s", path.relative_to(root).as_posix(), exc)
        _REACTIONS[key] = bang
    return bang


def _canonical_reaction(bang: Dict[str, Any], ten: str) -> Optional[str]:
    """Tên chuẩn của cảm xúc ``ten`` trong bảng: chính nó nếu là tên chuẩn, tên chuẩn có ``ten`` trong ``ten_khac`` (vd love → heart), không
    có → None. Mô hình hay viết <react:love:…> thay heart; bỏ im lặng thì nhóm không thấy cảm xúc mà trợ lý nói đã thả. Tên khác nằm ở bảng (cấu hình), không ở mã."""
    if isinstance(bang.get(ten), dict):
        return ten
    for chuan, muc in bang.items():
        if isinstance(muc, dict) and ten in (muc.get("ten_khac") or ()):
            return chuan
    return None


def _split_reactions(text: str) -> "tuple[str, List[tuple[str, str]]]":
    """Bỏ mọi token `<react:…>` khỏi chữ; trả (chữ còn lại, [(tên, msg_id hoặc "")…] tối đa _REACT_MAX_PER_REPLY, không trùng)."""
    if not text or "<react:" not in text:
        return text, []
    ds: List[tuple] = []
    for m in _REACT_TOKEN_RE.finditer(text):
        k = (m.group(1), m.group(2) or "")
        if k not in ds and len(ds) < _REACT_MAX_PER_REPLY:
            ds.append(k)
    if not ds:
        return text, []
    return re.sub(r"[ \t]+\n", "\n", _REACT_TOKEN_RE.sub("", text)).strip(), ds


def _is_silent_response(text: str) -> bool:
    """Return True for gateway/model sentinel responses that must never leave the adapter."""
    normalized = _strip_markdown(text or "").strip().upper()
    return normalized in {"NO_REPLY", "SILENT", "SKIP"}


# Heartbeat gateway Hermes (gateway/run.py: f"⏳ Working — {mins} min{detail}") — chrome nội bộ, KHÔNG vào nhóm, DM giữ. Hermes chỉ cấu hình hiển thị theo nền tảng (display.platforms.<nền tảng>), không theo từng
# chat → chặn ở đây theo loại chat. Version-sensitive: chữ heartbeat trong gateway/run.py.
_HEARTBEAT_RE = re.compile(r"^\s*⏳\s*Working\s*[—–-]\s*\d+\s*min\b")


# Chat riêng chỉ nhận MỘT câu tiếng Việt khi lượt vượt ngưỡng
# (CHAT_BRIDGE_HEARTBEAT_DM_AFTER_MIN, mặc định 10; 0 = bỏ hết), không "Working — N min — iteration x/y". Lượt mới nhận ra khi
# số phút không tăng (heartbeat Hermes đếm lại từ đầu mỗi lượt; giả định nhịp heartbeat ≥ 60 giây).
_HEARTBEAT_MIN_RE = re.compile(r"^\s*⏳\s*Working\s*[—–-]\s*(\d+)\s*min\b")
_HEARTBEAT_DM_TEXT = ui_text("heartbeat_dm", "⏳ Việc này hơi lâu, em vẫn đang làm ({phut} phút) — xong em báo ngay.")


def _is_gateway_heartbeat(text: str) -> bool:
    return bool(_HEARTBEAT_RE.match(text or ""))

# Câu chuyển model dự phòng của Hermes (agent/chat_completion_helpers.py "⚠️ Model fallback: <m> via <p> unavailable
# (…); using …", từ Hermes 1.0 ở agent/fallback_notice.py: "… could not respond (…); using …") — chữ kỹ thuật, KHÔNG vào chat nào; bản gốc ghi log. Version-sensitive: tiền tố "⚠️ Model fallback:".
_MODEL_FALLBACK_RE = re.compile(r"^\s*⚠️?\s*Model fallback:\s.*\b(?:unavailable|could not respond)\b", re.S)


def _is_model_fallback_notice(text: str) -> bool:
    return bool(_MODEL_FALLBACK_RE.match(text or ""))


# Tin ping của bộ thông báo Kanban Hermes — i18n gateway.kanban.ping.* = "<emoji> {head} …", head =
# "{board_tag}{assignee_tag}Kanban {task_id}" (board_tag "[board] ", assignee_tag "@x " có thể trống). Trong NHÓM: chữ kỹ thuật, bỏ —
# trợ lý của nhóm được đánh thức (notify+wake) và tự nói lại; file kết quả đi đường gửi file riêng. Version-sensitive: locales/*.yaml
# gateway.kanban.ping.head (hợp đồng: tests/test_hermes_notice_catalog.py §5).
_KANBAN_PING_RE = re.compile(r"^\s*[^\w\s\[@]{1,3}\ufe0f?\s+(?:\[[^\]\n]{1,40}\]\s+)?(?:@[\w.-]{1,40}\s+)?Kanban\s+t_[0-9a-f]{6,}\b")


def _is_kanban_ping(text: str) -> bool:
    return bool(_KANBAN_PING_RE.match(text or ""))


# Người dùng cuối không bao giờ thấy mã phiếu / chữ Kanban. Chỉ dặn mô hình bằng prompt thì vẫn lọt; chốt bằng máy cho câu TRẢ LỜI của trợ lý (đường send;
# tin máy chủ đi vòng outbox, không qua đây): câu vẫn gửi, chỉ bỏ đúng mã phiếu, "Kanban" → "bảng việc". Khối mã ``` giữ nguyên.
# Version-sensitive: mã phiếu Hermes "t_" + hex (hermes_cli/kanban_db.py new_task_id).
_TASK_ID_PAREN_RE = re.compile(r"[ \t]*\(\s*(?:(?:mã\s+)?(?:phiếu|task|việc)\s*)?[`'\"]?t_[0-9a-f]{6,}[`'\"]?\s*\)", re.I)
# mã có thể bọc `…` và / hoặc **…** / __…__ (chỉ ăn cặp in đậm đối xứng); mã nằm trong đường dẫn (/…/t_x/…) giữ nguyên
_TASK_ID_RE = re.compile(
    r"(^)?[ \t]*(\*\*|__)?[`'\"]?(?<![/\w.-])t_[0-9a-f]{6,}(?![/\w.-])[`'\"]?(?(2)\2)([ \t]*)", re.M)


def _replace_task_id(m: "re.Match") -> str:
    return "" if m.group(1) is not None else m.group(3)   # mã đầu dòng: bỏ luôn khoảng trắng sau; giữa câu: giữ một khoảng

_KANBAN_WORD_RES = ((re.compile(r"\b(phiếu)\s+Kanban\b", re.I), r"\1"), (re.compile(r"\bbảng\s+Kanban\b", re.I), "bảng việc"),
                 (re.compile(r"\bKanban\b", re.I), "bảng việc"))


def _strip_task_ids(text: str) -> tuple[str, int]:
    """(chữ đã lọc, số chỗ đã sửa) — chỉ ngoài khối mã ```."""
    phan = (text or "").split("```")
    n = 0
    for i in range(0, len(phan), 2):
        s = phan[i]
        s, a = _TASK_ID_PAREN_RE.subn("", s)
        s, b = _TASK_ID_RE.subn(_replace_task_id, s)
        c = 0
        for rx, thay in _KANBAN_WORD_RES:
            s, k = rx.subn(thay, s)
            c += k
        if a or b or c:
            s = re.sub(r"[ \t]{2,}", " ", s)
            s = re.sub(r"[ \t]+([.,:;!?])", r"\1", s)
            s = re.sub(r"[ \t]+(\*\*|__)(?=[\s.,:;!?]|$)", r"\1", s, flags=re.M)
            phan[i] = s
            n += a + b + c
    return "```".join(phan), n


# Chữ "đang bận" của Hermes (gateway/run.py, busy ack / steer / interrupt): chrome nội bộ, KHÔNG vào nhóm.
# Version-sensitive: chữ trong gateway/run.py (tìm "Queued for the next turn", "Steered into current run").
# thêm câu hệ thống lúc tắt / xả / bảo trì (run.py Hermes 0.21.0: "Gateway is … not accepting", "⚠️ Gateway … —
# Your current task will be interrupted", "♻️ Gateway online", "This agent is draining", "Another turn is still running").
_HERMES_BUSY_RE = re.compile(
    r"^\s*(?:(?:⏳|⏩|⚡)\s*(?:Queued for the next turn|Steered into current run|Steer queued|Subagent working|Compressing context"
    r"|Interrupting current task|Gateway\b[^\n]{0,40}queued for the next turn"
    r"|Gateway is [a-z ]{3,24} and is not accepting (?:another turn|new work)|This agent is draining for a maintenance action"
    r"|Another turn is still running on this session)"
    r"|⚠️?\s*Gateway (?:restarting|shutting down) — Your current task will be interrupted"
    r"|♻️?\s*Gateway online — Hermes is back)")
# Đuôi Hermes nối vào câu trả lời khi phiên hết chỗ (run.py "🔄 Session auto-reset") — nhóm: cắt, DM: giữ.
_HERMES_RESET_TAIL_RE = re.compile(r"\s*🔄 Session auto-reset — the conversation exceeded the maximum context size[^\n]*\s*$")


def _is_hermes_busy_chrome(text: str) -> bool:
    return bool(_HERMES_BUSY_RE.match(text or ""))


# lõi thêm thông báo hệ thống mới mỗi bản (vd "ℹ Codex <model>
# caps context at 272K … Opt back out: hermes config set …"). Không chạy theo từng câu: LUẬT CHUNG cho NHÓM — tin có lệnh CLI Hermes
# (chữ vận hành dành cho người quản trị), hoặc mở đầu bằng ℹ + chữ tiếng Anh thuần ASCII = thông báo của lõi → chặn. Câu trợ lý tự viết
# (tiếng Việt có dấu, kể cả nhắc tên Hermes) đi bình thường. Mẫu thêm theo nơi triển khai: env CHAT_BRIDGE_GROUP_BLOCK_EXTRA_RE.
_HERMES_CLI_HINT_RE = re.compile(r"\bhermes\s+(?:config|update|doctor|auth|plugins?|gateway|profile|setup|model|tools|skills|cron|"
                                 r"curator|kanban|sessions?)\b", re.I)
_HERMES_INFO_NOTICE_RE = re.compile(r"^\s*ℹ️?\s+[A-Za-z][\x00-\x7f]{15,}$", re.S)
_GROUP_BLOCK_EXTRA_RE = re.compile(env("CHAT_BRIDGE_GROUP_BLOCK_EXTRA_RE", "ZALO_USER_GROUP_BLOCK_EXTRA_RE")) if env(
    "CHAT_BRIDGE_GROUP_BLOCK_EXTRA_RE", "ZALO_USER_GROUP_BLOCK_EXTRA_RE") else None
# quét MỌI chuỗi gửi-được của Hermes 0.22.2 (gateway/ + agent/: status callback, session_stall, turn_recovery,
# compression…) qua bộ lọc nhóm — 298 câu còn lọt. Luật chung theo NGÔN NGỮ thay vì từng câu: tin vào NHÓM mở đầu bằng biểu tượng (⚠ ⏳
# 🗜 🔐 💡 ❌ …) mà toàn văn KHÔNG có chữ cái tiếng Việt và có ≥ 2 từ Latinh (≥ 3 chữ cái) = trạng thái / cảnh báo của lõi. trợ lý nói với nhóm bằng tiếng
# Việt; mã hàng / dòng 1 từ và câu không mở đầu bằng biểu tượng vẫn đi. Nơi dùng ngôn ngữ khác tắt bằng env (= 0).
_GROUP_BLOCK_FOREIGN_SYMBOL = env("CHAT_BRIDGE_GROUP_BLOCK_FOREIGN_SYMBOL", "ZALO_USER_GROUP_BLOCK_FOREIGN_SYMBOL", default="1").strip().lower() not in {"0", "false", "no", "off"}
_LOCAL_LETTERS_RE = re.compile(env("CHAT_BRIDGE_LOCAL_LETTERS_RE", "ZALO_USER_LOCAL_LETTERS_RE") or
                               r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", re.I)
_FOREIGN_MIN_WORDS = max(1, int(env("CHAT_BRIDGE_FOREIGN_MIN_WORDS", "ZALO_USER_FOREIGN_MIN_WORDS", default="2") or 2))   # "⏳ Retrying in 5s", "🔄 Fallback model: x" = 2 từ
_LATIN_WORD_RE = re.compile(r"(?<![\w.])[A-Za-z]{3,}(?!\w)")   # từ chữ thuần ≥ 3 ký tự; mã như AB10144 / V1, đuôi .yaml không tính
# Câu tiếng Anh của lõi không có biểu tượng nhưng mở đầu bằng CHỦ NGỮ hệ thống ("Session turn lease lost; stopping…", "Gateway is
# draining…") — cùng điều kiện ngôn ngữ như trên. Danh sách theo nơi dùng: env CHAT_BRIDGE_SYSTEM_SUBJECTS.
_SYSTEM_SUBJECT_RE = re.compile(r"^\s*(?:" + "|".join(re.escape(w.strip()) for w in (
    env("CHAT_BRIDGE_SYSTEM_SUBJECTS", "ZALO_USER_SYSTEM_SUBJECTS") or "Gateway,Session,Agent,Provider,Model,Context,Compression").split(",") if w.strip())
    + r")\b")


def _leading_symbol(t: str) -> bool:
    s = t.lstrip()
    return bool(s) and unicodedata.category(s[0]) in {"So", "Sk", "Sm"} and not s[0].isascii()


# Hermes 0.22 dịch chữ của gateway qua catalog i18n (agent/i18n.py, locales/<lang>.yaml: ~800 khoá gateway.*,
# ~400 platform.*) — câu KHÔNG mở đầu bằng biểu tượng ("No goal set.", "You are not authorized to use /topic…") lọt luật S-1b. Đọc
# CHÍNH catalog của Hermes đang cài (đổi bản Hermes là tự cập nhật, không chép câu nào vào đây): tin vào NHÓM khớp đầu một mẫu (phần
# chữ cố định ≥ 12 ký tự trước chỗ điền đầu tiên) = chữ hệ thống → chặn. Hàm nội bộ đổi tên / lỗi → bỏ lớp này (fail-open, lớp khác vẫn chạy).
_TEMPLATE_PREFIXES = tuple(p.strip() for p in (env("CHAT_BRIDGE_TEMPLATE_PREFIXES", "ZALO_USER_TEMPLATE_PREFIXES") or "gateway.,platform.,approval.").split(",") if p.strip())
_TEMPLATE_MIN_LITERAL = 12
_template_re_cache: List[Any] = []


def _hermes_template_re(log: Any = None):
    if _template_re_cache:
        return _template_re_cache[0]
    rx = None
    try:
        from agent import i18n as _i18n   # version-sensitive: _load_catalog / get_language (Hermes 0.22.x)
        cat = _i18n._load_catalog(_i18n.get_language())
        parts = []
        for key, val in cat.items():
            if not (isinstance(val, str) and key.startswith(_TEMPLATE_PREFIXES)):
                continue
            s = val.strip()
            lit = re.split(r"\{[^{}]*\}", s, maxsplit=1)[0]
            if len(lit.strip()) < _TEMPLATE_MIN_LITERAL:
                continue
            pieces = re.split(r"\{[^{}]*\}", s)
            parts.append(r"[^\n]*?".join(re.escape(p) for p in pieces[:3]))   # tối đa 2 chỗ điền: đủ đặc trưng, không dò lùi lâu
        if parts:
            parts.sort(key=len, reverse=True)
            rx = re.compile(r"^\s*(?:" + "|".join(parts) + ")", re.S)
            (log or _LOG).info("S-1c nạp %d mẫu chữ hệ thống từ catalog Hermes (%s)", len(parts), _i18n.get_language())
    except Exception as e:  # noqa: BLE001 — lớp phụ, không được làm hỏng gửi tin
        (log or _LOG).info("S-1c không đọc được catalog i18n của Hermes (%s) — bỏ lớp này", type(e).__name__)
    _template_re_cache.append(rx)
    return rx


def _is_hermes_system_notice(text: str, log: Any = None) -> bool:
    t = text or ""
    if _HERMES_CLI_HINT_RE.search(t) or _HERMES_INFO_NOTICE_RE.match(t):
        return True
    if _GROUP_BLOCK_EXTRA_RE is not None and _GROUP_BLOCK_EXTRA_RE.search(t):
        return True
    if (_GROUP_BLOCK_FOREIGN_SYMBOL and (_leading_symbol(t) or _SYSTEM_SUBJECT_RE.match(t)) and not _LOCAL_LETTERS_RE.search(t)
            and len(_LATIN_WORD_RE.findall(t)) >= _FOREIGN_MIN_WORDS):
        return True
    rx = _hermes_template_re(log)
    return bool(rx is not None and not _LOCAL_LETTERS_RE.search(t[:200]) and rx.match(t))


# sổ giao nhận của Hermes (gateway/delivery_ledger.py, `gateway.delivery_ledger` bật mặc định) gửi lại câu trả lời
# bị gián đoạn (restart giữa lúc gửi / nền tảng nối lại / bị chặn tần suất) với đầu tiếng Anh "♻️ Recovered reply — …:" —
# Giữ câu trả lời (thà muộn còn hơn mất), đổi đầu sang tiếng Việt ngắn, vẫn trung thực là có thể trùng. Version-sensitive:
# RECOVERED_MARKER / RECONNECTED_MARKER / FLOOD_MARKER trong gateway/delivery_ledger.py.
_HERMES_RECOVERED_RE = re.compile(r"^\s*♻️?\s*Recovered reply — [^\n]*:[ \t]*\n+")
# riêng RECOVERED_MARKER (gateway khởi động lại giữa lúc giao) — câu của lượt dở tiến trình trước, phải xét chính sách lượt đó
_HERMES_RESTART_RECOVERED_RE = re.compile(r"^\s*♻️?\s*Recovered reply — the gateway restarted")
_RECOVERED_PREFIX_TEXT = env("CHAT_BRIDGE_RECOVERED_PREFIX", "ZALO_USER_RECOVERED_PREFIX") or "♻️ Em gửi lại câu trả lời bị gián đoạn (có thể trùng tin trước):\n\n"


# Hermes ≥ 1.0 báo KHÔNG NHẬN được tin / cuộc chat bị tạm dừng bằng câu tiếng Anh (gateway/session_ingress.py). Bộ lọc nhóm chặn câu đó nên nhóm im mà
# không ai biết → báo riêng người quản trị; chat riêng nhận câu tiếng Việt.
_HERMES_PAUSED_LOST_RE = re.compile(r"^\s*⏸️?\s*This conversation is paused: a previous turn did not finish")
_HERMES_INTAKE_RE = re.compile(r"^\s*(?:⏸️?\s*This conversation is paused\b|⚠️?\s*Hermes (?:refused this message|already received a different message|"
                               r"did not answer this message))")
_INTAKE_TEXT = ui_text("intake_failed", "⚠️ Em chưa nhận được tin vừa rồi vì lỗi kỹ thuật, nhắn lại sau ít phút giúp em nhé.")
_LOST_TURN_TEXT = ui_text("lost_turn", "Lúc nãy em bị ngắt giữa chừng nên chưa trả lời xong tin “{tin}”. Nhắn lại giúp em để em làm tiếp nhé.")


# Câu lỗi của base.py khi lượt xử lý ném lỗi — "Sorry, I encountered an error (X)." + str(e)[:300] + "Try again or use /reset …"
# — tiếng Anh + chi tiết lỗi nội bộ (đường dẫn, tên bảng, có khi giá trị
# biến môi trường) vào NHÓM. Nhóm: một câu tiếng Việt ngắn, không chi tiết. DM: tiếng Việt + loại lỗi + chi tiết ngắn đã che khoá.
# Version-sensitive: tìm "Sorry, I encountered an error" trong gateway/platforms/base.py.
_HERMES_ERROR_RE = re.compile(r"^\s*Sorry, I encountered an error \(([A-Za-z_][\w.]*)\)\.[ \t]*\n?(.*?)"
                              r"(?:\n[ \t]*Try again or use /reset[^\n]*)?\s*$", re.S)
# Hermes ≥ 1.0: không còn loại lỗi / chi tiết trong câu (locales/en.yaml gateway.notify.turn_error, gateway.errors.generic_failed*)
_HERMES_ERROR_PLAIN_RE = re.compile(r"^\s*(?:Sorry, I encountered an error\.\s*$|⚠️?\s*Something went wrong and I couldn't finish this reply\.)")
_SECRET_RE = re.compile(r"((?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|COOKIE)[A-Za-z0-9_]*[\"']?\s*[=:]\s*[\"']?)[^\s\"',;]+", re.I)
_ERROR_TEXT_DM = ui_text("error_dm", "⚠️ Em gặp lỗi khi xử lý tin vừa rồi. Anh/chị nhắn lại, hoặc /reset để mở phiên mới.")
_ERROR_TEXT_GROUP = ui_text("error_group", "⚠️ Em gặp lỗi khi xử lý tin vừa rồi — anh/chị nhắn lại sau ít phút giúp em nhé.")


# gửi file hỏng → base.py `_notify_media_delivery_failure` gửi câu TIẾNG ANH vào chat. File vừa HẾT GIỜ có thể
# đã tới nhóm (zca không huỷ lệnh tải) → câu "không gửi được" còn sai, người dùng nhờ gửi lại = trùng. Version-sensitive: chữ trong base.py.
_HERMES_MEDIA_FAIL_RE = re.compile(r"^\s*⚠️ Couldn't deliver the (file|audio|video) attachment(?: \((.+)\))?\.\s*$")
_MEDIA_KIND_LABEL = {"file": "file", "audio": "tệp âm thanh", "video": "video"}
ATTACH_UNKNOWN_TTL_S = 300.0
# GROUP GUARD chặn FILE của câu trả lời — chữ đã đi trước (base.py gửi chữ rồi mới gửi media), nên báo cho PHIÊN
# trợ lý bằng một ghi chú vai user (gateway.mirror.mirror_to_session) để lượt sau không nói đã gửi file. Chữ ghi chú đổi theo nơi dùng:
# env CHAT_BRIDGE_GUARD_NOTE ({file}, {ly_do}). Version-sensitive: chữ ký mirror_to_session (Hermes 0.22.2) — hỏng thì chỉ log WARNING.
# phiếu Kanban xong có tệp → notifier Kanban của Hermes TỰ gửi tệp vào chat, rồi lượt trợ lý kèm MEDIA gửi lại → nhóm nhận
# file HAI lần. Cùng chat + cùng tên + cùng cỡ đã gửi ĐƯỢC trong cửa sổ này → không gửi lại, trả
# thành công + mã tin lần trước. env CHAT_BRIDGE_ATTACH_DEDUP_S (0 = tắt).
ATTACH_DEDUP_S = float(env("CHAT_BRIDGE_ATTACH_DEDUP_S", "ZALO_USER_ATTACH_DEDUP_S") or 600)
GUARD_NOTE = env("CHAT_BRIDGE_GUARD_NOTE", "ZALO_USER_GUARD_NOTE") or (
    "[Ghi chú hệ thống — không phải tin người dùng] File {file} KHÔNG tới chat này: bộ chặn file của nhóm (GROUP GUARD) từ chối "
    "({ly_do}). Tin chữ đi kèm đã gửi, nhưng không có file. Đừng nói file đã gửi; gửi lại cùng tên vẫn bị chặn — cần file đúng khuôn tên "
    "nhóm nhận, hoặc báo người quản trị.")


def _short(text: str, n: int = 80) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[:n].rstrip() + "…"


def _hermes_error_text(text: str, group: bool) -> Optional[str]:
    if _HERMES_ERROR_PLAIN_RE.match(text or ""):
        return _ERROR_TEXT_GROUP if group else _ERROR_TEXT_DM
    m = _HERMES_ERROR_RE.match(text or "")
    if not m:
        return None
    if group:
        return _ERROR_TEXT_GROUP
    detail = _SECRET_RE.sub(lambda g: g.group(1) + "***", m.group(2).strip())[:200]
    return f"⚠️ Em gặp lỗi ({m.group(1)}){': ' + detail if detail else ''}\nAnh nhắn lại, hoặc /reset để mở phiên mới."


# Tin THOẠI: msgType của zca-js + đuôi tệp → MIME gateway hiểu.
VOICE_MSG_TYPE = "chat.voice"
_VOICE_MIME = {".m4a": "audio/mp4", ".aac": "audio/aac", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".amr": "audio/amr", ".wav": "audio/wav"}
_VOICE_EXT_DEFAULT = ".m4a"
VOICE_FETCH_FAILED_TEXT = ui_text("voice_fetch_failed", "[Tin thoại — không tải được tin thoại để nghe, nhờ người gửi nhắn chữ]")


def _voice_url(m: Dict[str, Any]) -> Optional[str]:
    """URL tệp âm thanh của tin thoại; None nếu không phải tin thoại."""
    if str(m.get("msg_type") or "") != VOICE_MSG_TYPE:
        return None
    for item in m.get("media") or []:
        if isinstance(item, dict) and item.get("type") == "link" and str(item.get("url") or "").startswith("https://"):
            return str(item["url"])
    return None


# Tệp đính kèm cầu nối tự tải (kênh đánh dấu fetch="bridge" — features/attachment_fetch.py): liên kết trong chữ đổi thành nhãn ngắn, tệp trên
# máy đi qua MessageEvent.media_urls / media_types (gateway đưa ảnh vào mô hình, ghi chú đường dẫn tệp khác). Tải hỏng → dòng báo, không rơi tin.
_ATTACHMENT_LABEL = {"image": "Ảnh", "video": "Video", "audio": "Âm thanh", "document": "Tệp"}
ATTACHMENT_FETCH_FAILED_TEXT = ui_text("attachment_fetch_failed", "[Tệp đính kèm {ten} — hệ thống không tải được về máy trợ lý, nhờ người gửi gửi lại]")


async def _cache_attachment(data: bytes, filename: str, mime: str):
    """Bộ lưu cache cho features/attachment_fetch.py: gateway phân loại theo đuôi / MIME, ảnh hỏng → None."""
    if _cache_media_bytes_async is None:
        raise RuntimeError("gateway thiếu cache_media_bytes_async")
    got = await _cache_media_bytes_async(data, filename=filename, mime_type=mime)
    return None if got is None else (got.path, got.media_type, got.kind)


def _voice_ext(url: str) -> str:
    duoi = os.path.splitext(url.split("?", 1)[0])[1].lower()
    return duoi if duoi in _VOICE_MIME else _VOICE_EXT_DEFAULT


# Loại tin cho policy trước LLM (luật message_kinds: nhóm chỉ đọc ẢNH khi được cho phép tường minh). Phân loại msgType
# của zca-js là việc của MỘT chỗ — core/messages.py ``message_kind`` (bảng _KIND_BY_MSG_TYPE); đây chỉ đổi tên loại của sổ sang từ vựng chung của lõi policy
# (ingress_policy.MESSAGE_KINDS). Test tests/test_loai_tin_policy.py canh bảng này phủ đủ LEDGER_MESSAGE_KINDS (core/messages.py).
_POLICY_MESSAGE_KINDS = {"chu": "text", "anh": "image", "tep": "file", "video": "video", "thoai": "voice", "sticker": "sticker",
                    "danh_thiep": "card", "lien_ket": "link", "khac": "other"}


# Ảnh / video gửi DẠNG TỆP (share.file): nhóm không được đọc ảnh mà ảnh lọt qua đường "tệp". Xếp theo ĐUÔI
# (zca-js không cho MIME của tệp đến): tep.duoi của sidecar (params.fileExt, thiếu thì từ tên tệp), thiếu nữa thì dòng đầu của chữ = tên
# tệp. Chỉ đổi loại của POLICY — sổ giám sát (``message_kind``) vẫn ghi là tệp; has_media / has_text không đổi.
_IMAGE_FILE_EXTS = frozenset({"jpg", "jpeg", "png", "webp", "heic", "heif", "gif", "bmp", "tif", "tiff", "avif"})
_VIDEO_FILE_EXTS = frozenset({"mp4", "mov", "m4v", "3gp", "avi", "mkv", "webm"})


def _file_ext(m: Dict[str, Any]) -> str:
    tep = m.get("tep") if isinstance(m.get("tep"), dict) else {}
    duoi = str(tep.get("duoi") or "").strip().lstrip(".").lower()
    if not duoi:
        ten = (str(tep.get("ten") or "") or str(m.get("text") or "").split("\n", 1)[0]).strip()
        duoi = ten.rsplit(".", 1)[1].lower() if "." in ten[1:] else ""
    return duoi if re.fullmatch(r"[a-z0-9]{1,10}", duoi) else ""


def _policy_message_kind(m: Dict[str, Any]) -> str:
    loai = _POLICY_MESSAGE_KINDS.get(_message_kind(m.get("msg_type")), "other")
    if loai == "file":
        duoi = _file_ext(m)
        if duoi in _IMAGE_FILE_EXTS:
            return "image"
        if duoi in _VIDEO_FILE_EXTS:
            return "video"
    return loai


# strip_media: luật cho lượt chạy trên PHẦN CHỮ — mô hình không bao giờ thấy đường tải của tệp đính kèm (ảnh tới mô hình
# chính là đường dẫn trong chữ: sidecar ghép title / description / href vào `text`; mô hình gọi vision theo đường dẫn đó). MEDIA_STRIPPED_PREFIX
# mở đầu dòng báo cho trợ lý biết tin có kèm tệp mà hệ thống không đưa vào.
MEDIA_STRIPPED_PREFIX = "[Tin kèm"
_STRIPPED_MEDIA_LABEL = {"image": "ảnh", "video": "video", "file": "tệp", "voice": "tin thoại"}
_URL_LEAK_PREFIX_LEN = _URL_PREFIX_MIN   # cùng ngưỡng với core/messages.py (tiền tố đường dẫn bị sidecar cắt bớt)


def _strip_attachments(text: str, m: Dict[str, Any]) -> tuple:
    """Chữ cho lượt strip_media → (chữ đã bỏ tệp + dòng báo, còn_sót). Bỏ: mọi media[].url ở bất kỳ đâu, dòng là đường dẫn bị sidecar cắt bớt
    (core/messages.py ``strip_media_paths``), dòng JSON của nội dung không phải chữ. còn_sót = vẫn thấy ≥ 16 ký tự đầu của một đường dẫn tệp → bên gọi
    KHÔNG được đưa tin tới mô hình (fail-closed)."""
    urls = [str(x.get("url") or "").strip() for x in (m.get("media") or []) if isinstance(x, dict) and str(x.get("url") or "").strip()]
    sach = _strip_media_paths(text or "", m.get("media") or [])
    for u in sorted(urls, key=len, reverse=True):
        sach = sach.replace(u, "")
    dong = sach.split("\n")
    if _message_kind(m.get("msg_type")) != "chu":
        dong = [d for d in dong if not d.lstrip().startswith("{")]
    sach = re.sub(r"\n{3,}", "\n\n", "\n".join(d.rstrip() for d in dong)).strip()
    con_sot = any(u[:_URL_LEAK_PREFIX_LEN] in sach for u in urls if len(u) >= _URL_LEAK_PREFIX_LEN)
    nhan = _STRIPPED_MEDIA_LABEL.get(_policy_message_kind(m), "tệp đính kèm")
    bao = f"{MEDIA_STRIPPED_PREFIX} {nhan} — hệ thống không đưa {nhan} vào trợ lý (nhóm này không cho đọc); chỉ có phần chữ ở trên]"
    return (f"{sach}\n{bao}" if sach else bao), con_sot


def _policy_has_text(m: Dict[str, Any]) -> bool:
    """Tin có CHỮ của người gửi không (cho luật has_text).

    Sidecar ghép tiêu đề / mô tả / href của ảnh, file vào `text`, nên trước đây ảnh trơn cũng "có chữ" (luật
    has_text → trả lời gọi LLM cho mọi ảnh). Bỏ các URL media; sticker (nội dung JSON) không phải chữ. Tên file vẫn là chữ.
    """
    raw = str(m.get("text") or "")
    if "sticker" in str(m.get("msg_type") or "").lower():
        return False
    if _voice_url(m):   # tin thoại = lời nói của người gửi, coi như có chữ (gateway chép chữ sau)
        return True
    for item in m.get("media") or []:
        url = str((item or {}).get("url") or "") if isinstance(item, dict) else ""
        if url:
            raw = raw.replace(url, "")
    return bool(raw.strip())


# bảng Markdown → chữ của kênh TRƯỚC khi cắt. CÙNG LUẬT với tablesToText trong bộ đổi Markdown của sidecar (test
# tests/test_split_table.py so chéo hai bản): bảng thật = dòng có "|" ngay trên dòng kẻ |---|; mỗi dòng dữ liệu → "▸ <ô 1> — <tiêu đề 2>:
# <ô 2> · …". Cắt trên Markdown thô từng làm đoạn sau mất dòng tiêu đề (in "|" thô vào nhóm) và đoạn đã đổi vượt 2000 ký tự.
_TABLE_RULE_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _table_cells(line: str) -> List[str]:
    s = line.strip()
    s = s[1:] if s.startswith("|") else s
    s = s[:-1] if s.endswith("|") else s
    return [c.strip() for c in s.split("|")]


def _tables_to_text(source: str) -> str:
    lines = source.split("\n")
    out: List[str] = []
    i = 0
    while i < len(lines):
        if "|" in lines[i] and i + 1 < len(lines) and _TABLE_RULE_RE.match(lines[i + 1]) and "-" in lines[i + 1]:
            head = _table_cells(lines[i])
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                cells = _table_cells(lines[i])
                rest = [f"{head[j + 1]}: {c}" if j + 1 < len(head) and head[j + 1] else c for j, c in enumerate(cells[1:])]
                rest = [x for x in rest if x.strip()]
                out.append(f"▸ {cells[0]}" + (" — " + " · ".join(rest) if rest else ""))
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _split_message(text: str, limit: int = MAX_MESSAGE_LENGTH) -> List[str]:
    text = _tables_to_text((text or "").strip()).strip()
    if len(text) <= limit:
        return [text] if text else []
    chunks: List[str] = []
    paragraphs = text.split("\n\n")
    current = ""
    for para in paragraphs:
        if len(para) > limit and current:   # xả đoạn đang gom TRƯỚC khi cắt đoạn dài (trước đây phần đoạn dài lên trước nó)
            chunks.append(current)
            current = ""
        while len(para) > limit:
            cut = para.rfind("\n", 0, limit)
            if cut < limit // 2:
                cut = limit
            chunks.append(para[:cut].strip())
            para = para[cut:].strip()
        if not para:
            continue
        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = para
    if current:
        chunks.append(current)
    return _balance_style_markers(chunks)


# Thẻ màu bộ đổi Markdown của sidecar hiểu — giữ cùng danh sách với FORMAT_RULES bên JS.
_STYLE_TAG_RE = re.compile(r"\[(/?)(red|orange|yellow|green)\]")


def _balance_style_markers(chunks: List[str]) -> List[str]:
    """chia đoạn có thể cắt giữa `**[red]…[/red]**` → kênh hiện nguyên "[red]" / "**". Thẻ còn mở ở cuối một đoạn được
    đóng tại đó và mở lại ở đầu đoạn sau. Đoạn CUỐI không tự đóng (thẻ hỏng trong câu gốc vẫn hiện nguyên chữ như khi không chia)."""
    if len(chunks) < 2:
        return chunks
    out: List[str] = []
    mo: List[str] = []
    dam = False
    for i, c in enumerate(chunks):
        c = ("**" if dam else "") + "".join(f"[{t}]" for t in mo) + c
        mo = []
        for m in _STYLE_TAG_RE.finditer(c):
            if not m.group(1):
                mo.append(m.group(2))
            elif m.group(2) in mo:
                del mo[len(mo) - 1 - mo[::-1].index(m.group(2))]
        dam = c.count("**") % 2 == 1
        if i < len(chunks) - 1:
            c += "".join(f"[/{t}]" for t in reversed(mo)) + ("**" if dam else "")
        out.append(c)
    return out


def _extract_legacy_file_media(content: str) -> tuple[List[str], str]:
    """Extract stale ``media: file:///opt/data/...`` outbound directives.

    The canonical Hermes syntax is ``MEDIA:/opt/data/...`` and is handled by
    the gateway before it calls the adapter. This fallback protects the chat from
    old workspace instructions and removes internal file URIs from visible
    chat text.
    """
    paths: List[str] = []
    seen = set()

    def collect(match: re.Match) -> str:
        path = match.group("path")
        if path not in seen:
            seen.add(path)
            paths.append(path)
        return ""

    cleaned = _LEGACY_FILE_MEDIA_RE.sub(collect, content or "")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return paths, cleaned


# SỔ CHAT TÁCH THEO KHÁCH: một gateway phục vụ nhiều doanh nghiệp thì tin của nhóm khách KHÔNG được vào sổ chung.
# Tệp cấu hình chat-log.json cạnh plugin (biến tệp luật do lớp con khai; cùng khuôn group-guard.json / capture.json của ):
#   {"phien_ban": 1, "nhom": {"<chat_id>": {"db": "<đường dẫn tuyệt đối>" | null}}}
# nhóm có db → sổ riêng đó (MỘT sổ chat cho mỗi đường dẫn, dùng lại); db null → không ghi sổ nào cho nhóm đó; nhóm không khai và
# mọi DM → sổ mặc định (_default_chat_log_db) như trước. Biến tệp luật KHÔNG đặt và tệp mặc định cạnh plugin không có → hành vi cũ hoàn
# toàn. Tệp có mà hỏng / sai lược đồ ngay từ đầu, hoặc biến ĐẶT tường minh mà tệp không có → KHÔNG ghi sổ chat nào (thà mất log còn hơn tin
# của khách lọt vào sổ chung); sửa hỏng hoặc XOÁ tệp SAU khi đã nạp tốt → giữ luật đã nạp (WARNING nhắc 10 phút/lần); đổi tệp hợp lệ → tự nạp
# lại (so mtime + cỡ + inode + ctime: tar -x / cp -p / rsync -a giữ mtime và có thể giữ cỡ). Chỉ là TÁCH LUẬN LÝ (cùng tiến trình, cùng uid,
# cùng container) — không phải ranh giới bảo mật với mã chạy trong gateway.
CHAT_LOG_ROUTE_WARN_EVERY_S = 600.0
CHAT_LOG_FILE_MAX_BYTES = 1024 * 1024
_DEFAULT_SINK = object()   # chat không khai trong chat-log.json → sổ mặc định (_default_chat_log_db)
_CHAT_ID_RE = re.compile(r"-?[0-9]{1,30}")   # cùng quy ước mã nhóm với group-guard.json: gõ nhầm "group:123" → tệp hỏng, không âm thầm lọt sổ chung
_CHAT_LOG_DM_KINDS = frozenset({"dm", "direct", "user"})   # chat riêng — cùng tập với _routed_inbound (thread_type của phép đo là "user")


def _chat_log_db_key(duong: str) -> str:
    """Khoá nhận diện một sổ: cùng đường dẫn viết khác nhau ('a/../b', hoa/thường trên Windows) → cùng khoá. Không chạm hệ thống tệp."""
    return os.path.normcase(os.path.normpath(duong))


def _json_no_duplicate_keys(cap: list) -> dict:
    d: dict = {}
    for k, v in cap:
        if k in d:
            raise ValueError(f"khoá trùng {k!r}")
        d[k] = v
    return d


class _ChatLogRoutes:
    """Luật chọn sổ chat theo chat_id (chat-log.json). Chỉ dùng ở LUỒNG LOG CHAT (pool một worker, xem _chat_log_submit) nên không cần
    khoá — đừng gọi từ vòng sự kiện: mỗi lần tra có một lệnh stat, đổi tệp thì đọc + mở sổ."""

    # Trạng thái (self.mode) — tách riêng, KHÔNG suy ra từ good / sig:
    # none = không có tệp và biến tệp luật không đặt → mọi chat vào sổ mặc định (hành vi cũ)
    # ok   = đang dùng self.good (có thể kèm self.problem: tệp vừa sửa hỏng / biến mất → vẫn giữ luật đã nạp)
    # ban  = tệp hỏng ngay từ đầu, hoặc biến đặt tường minh mà tệp không có → KHÔNG ghi sổ nào (kể cả bước dọn)
    def __init__(self, log: Any = None, file_env: Optional[str] = None, default_path: Any = None) -> None:
        self.log = log or _LOG
        self.file_env = file_env            # biến môi trường đường tệp luật (lớp con khai); None = chỉ tệp mặc định
        self.default_path = default_path    # -> Path tệp luật mặc định (cạnh plugin, đọc mỗi lần làm mới)
        self.clock = time.monotonic
        self.path: Optional[str] = None
        self.sig: Optional[tuple] = None                        # (mtime_ns, cỡ, inode, ctime_ns) của lần đọc xong gần nhất — gán SAU CÙNG
        self.good: Optional[Dict[str, Optional[str]]] = None   # luật đã nạp tốt gần nhất: chat_id → đường db chuẩn | None
        self.keep_forever: frozenset = frozenset()                       # nhóm giu_mai_mai (bước dọn không xoá tin của các nhóm này)
        self.mode = "none"
        self.problem: Optional[tuple] = None                    # (khoá cảnh báo, nội dung) của lần đọc gần nhất, nhắc lại mỗi 10 phút
        self._warned: Dict[str, float] = {}
        self._reported_missing = False

    @property
    def blocked(self) -> bool:
        return self.mode == "ban"

    def _warn(self, khoa: str, noi_dung: str) -> None:
        now = self.clock()
        truoc = self._warned.get(khoa)
        if truoc is None or now - truoc >= CHAT_LOG_ROUTE_WARN_EVERY_S:
            self._warned[khoa] = now
            self.log.warning("%s", noi_dung)

    def _mark_broken(self, p: Path, vi_sao: str, sig: Optional[tuple] = None) -> None:
        """Tệp có mà đọc / kiểm không được: đã nạp tốt thì giữ luật (mode ok), chưa thì chặn. sig (nếu có) gán sau cùng."""
        if self.mode == "ok" and self.good is not None:
            self.problem = ("giu", f"sổ chat: {p} {vi_sao} — giữ luật đã nạp")
        else:
            self.mode = "ban"
            self.problem = ("hong", f"sổ chat: {p} {vi_sao} — KHÔNG ghi sổ chat nào cho tới khi sửa (chặn để tin của khách không lọt vào sổ chung)")
        if sig is not None:
            self.sig = sig
        self._warn(*self.problem)

    @staticmethod
    def _validate(j: Any) -> Dict[str, Optional[str]]:
        """Lược đồ phien_ban 1. Sai chỗ nào cũng ném ValueError (tệp coi là hỏng — không đoán ý người sửa)."""
        if not isinstance(j, dict) or type(j.get("phien_ban")) is not int or j["phien_ban"] != 1:
            raise ValueError("phien_ban phải là số 1")
        for k in j:   # gõ sai khoá "nhom" ("nhóm", "group", "Nhom") KHÔNG được thành "không luật nào" → mọi khách vào sổ chung
            if k not in ("phien_ban", "nhom") and not (isinstance(k, str) and k.startswith("_")):
                raise ValueError(f"khoá cấp trên cùng lạ {k!r} (chỉ phien_ban, nhom và khoá bắt đầu bằng '_')")
        if "nhom" not in j:
            raise ValueError('thiếu khoá nhom (không có luật nào thì ghi "nhom": {})')
        nhom = j["nhom"]
        if not isinstance(nhom, dict):
            raise ValueError("nhom phải là object {chat_id: {db}}")
        luat: Dict[str, Optional[str]] = {}
        giu: set = set()
        for cid, v in nhom.items():
            if not _CHAT_ID_RE.fullmatch(cid):
                raise ValueError(f"mã nhóm {cid!r} không hợp lệ (chỉ gồm chữ số)")
            # db KHÔNG khai = sổ mặc định (khai nhóm chỉ để đặt giu_mai_mai). Khoá lạ trong nhóm (trừ ghi chú "_…") = hỏng — gõ
            # nhầm "giu_mai" không được âm thầm thành "vẫn dọn"
            khoa = {k for k in v if not str(k).startswith("_")} if isinstance(v, dict) else None
            if khoa is None or khoa - {"db", "giu_mai_mai"} or not khoa:
                raise ValueError(f"nhom.{cid} cần db (đường dẫn tuyệt đối hoặc null) và / hoặc giu_mai_mai (true / false)")
            if "giu_mai_mai" in v:
                if not isinstance(v["giu_mai_mai"], bool):
                    raise ValueError(f"nhom.{cid}.giu_mai_mai phải là true hoặc false")
                if v["giu_mai_mai"]:
                    giu.add(cid)
            if "db" not in v:
                continue
            db = v["db"]
            if db is not None and (not isinstance(db, str) or not db.strip() or not os.path.isabs(db)):
                raise ValueError(f"nhom.{cid}.db phải là đường dẫn tuyệt đối hoặc null")
            luat[cid] = None if db is None else os.path.normpath(db)
        return luat, frozenset(giu)

    def refresh(self) -> None:
        """Đọc lại tệp khi (mtime, cỡ, inode, ctime) đổi. Đọc env mỗi lần (không đóng băng lúc nạp module)."""
        dat_ro = os.getenv(self.file_env) if self.file_env else None   # đặt tường minh → tệp BẮT BUỘC có (Task 9 đặt trong .env)
        p = Path(dat_ro or (self.default_path() if self.default_path else _PLUGIN_ROOT / "chat-log.json")).expanduser()
        if str(p) != self.path:   # đổi tệp (đổi biến môi trường rồi restart; hoặc test): bỏ trạng thái cũ
            self.path, self.sig, self.good, self.mode, self.problem = str(p), None, None, "none", None
            self.keep_forever = frozenset()
        try:
            st = p.stat()
        except FileNotFoundError:
            if self.mode == "ok" and self.good is not None:
                # đã nạp tốt rồi tệp biến mất (xoá nhầm, deploy xoá-rồi-tạo): KHÔNG quay về sổ mặc định — tin khách sẽ lọt sổ chung.
                # Giữ luật + sig cũ; tệp trở lại thì so sig mà nạp lại.
                self.problem = ("mat", f"sổ chat: {p} biến mất — giữ luật đã nạp (muốn tắt tách sổ: ghi tệp "
                                       f"{{\"phien_ban\": 1, \"nhom\": {{}}}} thay vì xoá)")
            elif dat_ro:
                # restart sau khi xoá tệp: không còn lần nạp tốt nào → biến đã đặt tường minh mà tệp không có = hỏng
                self.mode, self.good, self.sig = "ban", None, None
                self.problem = ("thieu", f"sổ chat: {p} không có ({self.file_env} đã đặt) — KHÔNG ghi sổ chat nào cho tới khi có tệp "
                                         f"(chặn để tin của khách không lọt vào sổ chung)")
            else:
                self.mode, self.good, self.sig, self.problem = "none", None, None, None
                self.keep_forever = frozenset()
                if not self._reported_missing:
                    self._reported_missing = True
                    self.log.info("sổ chat: không có %s — mọi chat vào sổ mặc định", p)
                return
            self._warn(*self.problem)
            return
        except OSError as exc:
            self._mark_broken(p, f"không đọc được ({exc})")
            return
        sig = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
        if self.problem is not None and self.problem[0] in ("mat", "thieu"):
            self.problem = None   # tệp đã trở lại
        if sig == self.sig:
            if self.problem:
                self._warn(*self.problem)   # còn hỏng: nhắc lại, tối đa 10 phút một lần
            return
        try:
            if not stat.S_ISREG(st.st_mode) or st.st_size > CHAT_LOG_FILE_MAX_BYTES:
                raise ValueError("không phải tệp thường hoặc quá lớn")
            good, giu = self._validate(json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=_json_no_duplicate_keys))
        except Exception as exc:  # noqa: BLE001 — cấu hình hỏng không được làm sập adapter
            self._mark_broken(p, f"hỏng ({exc})", sig)
            return
        self.good, self.keep_forever, self.mode, self.problem = good, giu, "ok", None
        self._reported_missing = False
        self.sig = sig   # gán SAU CÙNG: luồng khác thấy sig khớp thì mode / good đã đúng

    def sink_for(self, chat_id: Any) -> Any:
        """_DEFAULT_SINK (dùng sổ mặc định) | None (không ghi / tra sổ nào cho chat này) | đường dẫn chuẩn của sổ riêng."""
        self.refresh()
        if self.mode == "none":
            return _DEFAULT_SINK
        if self.mode != "ok" or self.good is None:
            return None   # ban, hoặc trạng thái không lường trước: chặn
        cid = str(chat_id if chat_id is not None else "")
        return self.good[cid] if cid in self.good else _DEFAULT_SINK


class _MediaBatchSender:
    """Cho media_batch.MediaBatch gửi tin / tệp bằng CHÍNH send / send_document của adapter (GROUP GUARD, hàng đợi gửi, O-9 vẫn áp).
    Trả True khi SendResult.success — False để MediaBatch hẹn thử lại; không bao giờ ném lỗi do kết quả gửi."""

    def __init__(self, adapter: "ChatAdapter") -> None:
        self._a = adapter

    def _proactive_context(self):
        """Đặt ngữ cảnh gửi = "giao chủ động" (None). Việc nền của MediaBatch được tạo từ lượt nhận tin nhóm, mà task sao chép ngữ cảnh lúc
        tạo: nếu lượt đó là nhóm ambient (_outbound_allowed=False) thì send / send_document nuốt hết tin ("suppressed … ambient") trong khi
        MediaBatch tưởng đã gửi. Trả (biến, token) để trả lại đúng ngữ cảnh của bên gọi."""
        var = self._a.__dict__.get("_outbound_allowed")
        return (var, var.set(None)) if var is not None else (None, None)

    async def send_text(self, chat_id: str, text: str) -> bool:
        var, tok = self._proactive_context()
        try:
            r = await self._a.send(chat_id, text)
        finally:
            if var is not None:
                var.reset(tok)
        return bool(getattr(r, "success", False))

    async def send_file(self, chat_id: str, path: str, caption: str) -> bool:
        var, tok = self._proactive_context()
        try:
            r = await self._a.send_document(chat_id, path, caption)
        finally:
            if var is not None:
                var.reset(tok)
        return bool(getattr(r, "success", False))

    async def typing(self, chat_id: str) -> None:
        """Báo "đang soạn tin" bằng CHÍNH send_typing của adapter (cổng gõ chung: giãn cách từng chat, trần tổng). Nhóm bị policy bỏ qua trước LLM
        không có lượt LLM nào gõ hộ — MediaBatch tự gõ trong lúc gom ảnh / dựng tệp. send_typing bỏ qua khi _outbound_allowed=False nên cũng đặt
        ngữ cảnh 'giao chủ động' (và bỏ cờ giữ gõ của lượt nhóm chưa được gọi). Gõ chỉ là phụ: lỗi bị nuốt."""
        var, tok = self._proactive_context()
        go_tok = _TURN_TYPING.set(None)
        try:
            await self._a.send_typing(chat_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._a._log.debug("media-batch gõ đang soạn tin lỗi (%s)", type(exc).__name__)
        finally:
            _TURN_TYPING.reset(go_tok)
            if var is not None:
                var.reset(tok)


# ---------------------------------------------------------------------------
# Plugin plumbing
# ---------------------------------------------------------------------------


def _one_line(v: Any, toi_da: int) -> str:
    """Giá trị đưa vào khối ngữ cảnh hệ thống: một dòng, bỏ ngoặc vuông (không giả được dòng hệ thống), cắt độ dài."""
    return re.sub(r"[\[\]]", "", " ".join(str(v or "").split()))[:toi_da].strip()


# PHÂN VAI: ai giữ vai gì ở nhóm nào nằm trong SQLite dùng chung (MCP vai-tro-mcp ghi). Plugin chỉ ĐỌC (mode=ro) để
# ghi `- vai_tro:` cho người gửi. Không đặt CHAT_BRIDGE_ROLES_DB / tệp không có / hỏng → không dòng, không lỗi.
def _role_of(chat_id: str, sender_id: str, user_column: Optional[str] = None, log: Any = None) -> str:
    """Vai người gửi đang giữ ở nhóm (bảng phân vai, chỉ đọc); ``user_column`` = cột ID người dùng của kênh (None = không tra)."""
    p = env("CHAT_BRIDGE_ROLES_DB", "ZALO_USER_VAI_TRO_DB")
    if not user_column or not re.fullmatch(r"[A-Za-z_]\w{0,40}", user_column):
        return ""
    if not p or not chat_id or not sender_id or not os.path.isfile(p):
        return ""
    try:
        import sqlite3
        c = sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True, timeout=1)
        try:
            ds = [r[0] for r in c.execute(
                "SELECT v.ten FROM giao_vai g JOIN vai v ON v.ma = g.vai_ma "
                f"WHERE g.nhom = ? AND g.{user_column} = ? AND g.den_luc IS NULL ORDER BY g.id LIMIT 5", (str(chat_id), str(sender_id)))]
        finally:
            c.close()
    except Exception as exc:  # noqa: BLE001 — bảng vai hỏng không được làm rơi tin
        (log or _LOG).warning("bảng phân vai %s không đọc được — bỏ qua: %s", p, exc)
        return ""
    return _one_line("; ".join(x for x in (_one_line(v, 60) for v in ds) if x), 200)


_MENTIONS_MAX = 10


def _describe_reply_style(quote: bool, tags: "List[tuple]") -> str:
    """Dòng `- tra_loi:` cho trợ lý: hệ thống tự trích / tag ở câu trả lời đầu tiên — trợ lý không viết lại tag đó."""
    phan = (["hệ thống tự trích dẫn tin này"] if quote else []) + (
        ["tự tag " + ", ".join(_one_line(t, 40) for _, t in tags)] if tags else [])
    return (" và ".join(phan) + " ở câu trả lời đầu tiên — em không tự viết lại tag đó") if phan else ""


def _mentions_line(m: Dict[str, Any], self_id: str) -> str:
    """`<id> (<tên>), …` của người được TAG trong tin — tên cắt từ chữ gốc theo vị trí của kênh (đơn vị UTF-16). Bỏ chính trợ lý và @All."""
    return ", ".join(f"{uid} ({_one_line(ten, 40)})" for uid, ten in _tagged_people(m, self_id))


def _tagged_people(m: Dict[str, Any], self_id: str) -> "List[tuple]":
    """[(uid, tên)] người được TAG trong tin (tối đa _MENTIONS_MAX, không trùng), bỏ chính trợ lý và @All."""
    raw = str(m.get("text") or "")
    try:
        u16 = raw.encode("utf-16-le")
    except UnicodeError:
        u16 = b""
    ra, thay = [], set()
    for x in m.get("mentions") or []:
        if not isinstance(x, dict):
            continue
        uid = str(x.get("uid") or "").strip()
        if not re.fullmatch(r"\d{3,25}", uid) or uid == self_id or uid in thay:
            continue
        thay.add(uid)
        ten = ""
        pos, ln = x.get("pos"), x.get("len")
        if isinstance(pos, int) and isinstance(ln, int) and pos >= 0 and ln > 0 and (pos + ln) * 2 <= len(u16):
            ten = u16[pos * 2:(pos + ln) * 2].decode("utf-16-le", errors="ignore").lstrip("@")
        ra.append((uid, ten))
        if len(ra) >= _MENTIONS_MAX:
            break
    return ra


# Danh bạ CÁCH GỌI theo sender_id — features/contact_titles.py: tệp contact-titles.json (tên cũ cach-goi.json) hoặc
# CHAT_BRIDGE_CONTACT_TITLES_FILE; đổi tệp → tự nạp lại. Một bản dùng chung cho mọi adapter của tiến trình.
_CONTACT_TITLES = ContactTitles(_PLUGIN_ROOT)


def _configured_ingress_policy_path(extra: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    raw = env("CHAT_BRIDGE_INGRESS_POLICY_FILE", "ZALO_USER_PRE_LLM_POLICY_FILE") or (extra or {}).get(
        "pre_llm_policy_file"
    )
    if not raw:
        return None
    path = Path(str(raw)).expanduser()
    if path.name == _POLICY_FILE_NAME:   # cấu hình trỏ tên mới mà đĩa còn tên cũ (pre-llm-policy.json): đọc tệp cũ cùng thư mục, một WARNING
        path = config_path(path, path.with_name(_LEGACY_POLICY_FILE_NAME))
    return path


def _load_ingress_policy(extra: Optional[Dict[str, Any]] = None) -> IngressPolicy:
    path = _configured_ingress_policy_path(extra)
    return IngressPolicy.from_path(path) if path else IngressPolicy.default()


# Dọn sổ chat dùng chung: nhiều adapter trong một tiến trình (mỗi kênh một adapter) cùng ghi MỘT sổ chat mặc định — chỉ adapter
# đầu tiên giành được khoá này dọn (giữ theo id(adapter)); adapter đó ngắt kết nối thì nhả khoá cho adapter khác.
_CHAT_LOG_PURGE_LOCK = threading.Lock()
_CHAT_LOG_PURGE_OWNER: Optional[int] = None
MAINTENANCE_TICK_S = 3.0   # nhịp việc định kỳ mặc định (dọn sổ, xử lý bù); lớp con đổi qua _maintenance_interval_s()


def _release_chat_log_purge(adapter: Any) -> None:
    global _CHAT_LOG_PURGE_OWNER
    with _CHAT_LOG_PURGE_LOCK:
        if _CHAT_LOG_PURGE_OWNER == id(adapter):
            _CHAT_LOG_PURGE_OWNER = None


# Một khoá kênh = MỘT kết nối nhận tin: chỉ home Hermes sở hữu plugin được mở kết nối; profile phụ bật nhầm plugin sẽ mở
# listener thứ hai trên cùng tài khoản và đá listener của gateway. Lớp con ghi lỗi theo kênh của nó (``_owner_scope_ok`` của từng kênh).
def _current_hermes_home() -> Optional[Path]:
    """Home của phạm vi đang xin adapter: contextvar theo profile của Hermes (multiplex), rồi HERMES_HOME."""
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home())
    except Exception:
        home = os.getenv("HERMES_HOME", "").strip()
        return Path(home) if home else None


def _same_dir(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return os.path.abspath(a) == os.path.abspath(b)


def _owner_home(plugin_root: Path) -> Path:
    """Home Hermes sở hữu plugin: home có thư mục plugins/ chứa plugin này. CHAT_BRIDGE_OWNER_HOME (tên cũ vẫn đọc được) ghi đè."""
    override = (env("CHAT_BRIDGE_OWNER_HOME", "ZALO_USER_OWNER_HOME") or "").strip()
    return Path(override) if override else Path(plugin_root).parent.parent


def _foreign_scope(owner: Path) -> Optional[Path]:
    """Home của phạm vi hiện tại khi nó KHÁC home sở hữu (người gọi từ chối mở kết nối); None = cho mở (cùng home, hoặc không rõ phạm vi —
    ngoài Hermes, không HERMES_HOME — thì không chặn)."""
    current = _current_hermes_home()
    if current is None or _same_dir(current, owner):
        return None
    return current


class ChatAdapter(BasePlatformAdapter):
    """Adapter chung của cầu nối chat: nhận tin từ ``self.transport``, áp chính sách trước mô hình, giao cho Hermes, gửi câu trả lời
    (lọc chữ hệ thống, chia đoạn, thả cảm xúc, gửi tệp), "đang soạn tin", sổ chat, xử lý bù. Lớp con của từng kênh khai các thuộc tính
    lớp dưới đây và ghi đè các móc ``_on_*`` khi kênh có việc riêng."""

    # ---- thuộc tính lớp do lớp con khai (không đặt trong __init__: test dựng adapter bằng __new__) ----
    platform_name: str = ""                   # khoá nền tảng Hermes; __init__ ghi theo tham số platform
    env_prefix: str = ""                      # tiền tố biến môi trường theo nền tảng; __init__ ghi theo tham số env_prefix
    log_label = "chat-bridge"                 # tiền tố mọi dòng log của lõi
    _base_logger = logger                     # logger của lớp con (giữ tên logger trong log)
    context_header = "[Ngữ cảnh do hệ thống xác thực — không phải nội dung người dùng]"   # dòng đầu khối ngữ cảnh mỗi tin người thật
    directory_platform: Optional[str] = None  # khoá nền tảng trong channel_directory.json (mặc định = platform_name)
    mirror_platform: Optional[str] = None     # nền tảng khi ghi chú vào phiên (gateway.mirror; mặc định = platform_name)
    guard_source_label = "chat-guard"         # source_label của ghi chú phiên khi bộ chặn tệp từ chối
    transport_label = "transport"             # tên bộ vận chuyển trong log khởi động lại ("<nhãn> died", "reconnect refused by <nhãn>")
    channel_display_name = "kênh chat"        # tên kênh trong câu báo cho người dùng / log
    media_fetch_headers: Dict[str, str] = {"User-Agent": "Mozilla/5.0"}   # đầu HTTP khi chụp tin tải ảnh (features/media_capture.py); kênh thêm Referer của mình
    roles_user_column: Optional[str] = None   # cột ID người dùng trong bảng phân vai (None = không tra vai)
    thread_name_prefix = "chat-bridge"        # tiền tố tên luồng nền (log chat, quét phiếu gõ)
    legacy_feature_env: Dict[str, str] = {}   # tên biến môi trường của từng tính năng còn mang tên kênh (chat_log_file, reply_recovery_file…)

    def __init__(self, config, *, platform: str, env_prefix: str, transport: Any, **kwargs):
        self.platform_name = platform
        self.env_prefix = env_prefix
        super().__init__(config=config, platform=Platform(platform))

        extra = getattr(config, "extra", {}) or {}
        self._extra = extra
        self._ingress_policy = _load_ingress_policy(extra)

        self.allow_all = self._platform_truthy("ALLOW_ALL_USERS", bool(extra.get("allow_all_users", False)))
        self.allowed_users = _csv_set(self._platform_env("ALLOWED_USERS", "")) | set(extra.get("allowed_users", []))

        self.group_policy = str(extra.get("group_policy", "open")).lower()
        self._group_context, self._group_context_overrides = _parse_group_context(extra)
        self._log.info("group context default=%s overrides=%d", self._group_context, len(self._group_context_overrides))
        self.self_listen = self._platform_truthy("SELF_LISTEN", bool(extra.get("self_listen", False)))

        self.transport = transport
        self._media_capture = MediaCapture.from_config(fetch_headers=self.media_fetch_headers)
        self._media_batch = None        # media_batch.MediaBatch (gom ảnh nhóm → tệp báo cáo); nạp ở _media_batch_start khi có media-batch.json
        self._media_batch_task: Optional[asyncio.Task] = None
        self._read_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._dispatch_task: Optional[asyncio.Task] = None
        self._maintenance_task: Optional[asyncio.Task] = None
        self._chat_log = None  # lazy chat log (capture + classification)
        self._self_id: Optional[str] = None
        # Context-local outbound policy for the currently processed inbound
        # event. None means an explicit/manual delivery outside an inbound
        # turn; False means ambient group capture and must remain silent.
        self._outbound_allowed = ContextVar(f"chat_bridge_outbound_allowed_{id(self)}", default=None)
        self._direct_chat_ids = _csv_set(self._platform_env("ALLOWED_DIRECT_CHATS", "")) | {
            str(value)
            for value in extra.get("direct_chat_ids", [])
            if str(value)
        }
        # Per-source privilege elevation is intentionally narrower than the
        # profile-wide platform toolset. Only a DM already in the fail-closed
        # direct allowlist may receive these additional toolsets.
        self._privileged_direct_chat_ids = _csv_set(self._platform_env("PRIVILEGED_DIRECT_CHATS", "")) & self._direct_chat_ids
        self._privileged_toolsets = sorted(_csv_set(env("CHAT_BRIDGE_PRIVILEGED_TOOLSETS", "ZALO_USER_PRIVILEGED_TOOLSETS")))
        if self._privileged_direct_chat_ids:
            self._log.info(
                "privileged direct toolsets enabled chats=%d toolsets=%d",
                len(self._privileged_direct_chat_ids),
                len(self._privileged_toolsets),
            )
        self._group_chat_ids = {
            str(value)
            for value in extra.get("group_chat_ids", [])
            if str(value) and str(value) not in self._direct_chat_ids
        }
        self._allowed_chats = {
            str(value) for value in extra.get("allowed_chats", []) if str(value)
        } | self._direct_chat_ids
        # Fail closed: only explicitly routed groups and explicitly allowlisted
        # direct chats may reach the gateway.
        self._group_policy = "allowlist"
        self._dm_policy = "allowlist"
        self._groups = {
            chat_id: {"allow_from": ["*"]} for chat_id in self._group_chat_ids
        }

    # ------------------------------------------------------------------
    # Thuộc tính chung, cấu hình
    # ------------------------------------------------------------------

    @property
    def _sidecar(self):
        """Tên cũ của ``self.transport`` (test cũ và mã chưa đổi vẫn gọi được)."""
        return self.transport

    @_sidecar.setter
    def _sidecar(self, value) -> None:
        self.transport = value

    @property
    def _log(self) -> logging.LoggerAdapter:
        lg = self.__dict__.get("_log_adapter")
        if lg is None or lg.logger is not self._base_logger or lg.label != self.log_label:
            lg = self.__dict__["_log_adapter"] = _LabelLog(self._base_logger, self.log_label)
        return lg

    def _platform_env(self, name: str, default: Optional[str] = None) -> Optional[str]:
        """Biến môi trường THEO NỀN TẢNG: ``<env_prefix>_<name>`` (giữ nguyên giá trị rỗng — khác ``env()`` của cấu hình dùng chung).
        Kênh còn đọc tên cũ thì lớp con ghi đè."""
        return os.environ.get(f"{self.env_prefix}_{name}", default)

    def _platform_truthy(self, name: str, default: bool = False) -> bool:
        raw = self._platform_env(name)
        if raw is None:
            return default
        return raw.strip().lower() in {"1", "true", "yes", "on"}

    def _feature_env(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Biến môi trường của một tính năng mà tên do lớp con khai (``legacy_feature_env``); lớp không khai → ``default``."""
        name = self.legacy_feature_env.get(key)
        return os.environ.get(name, default) if name else default

    def _plugin_root(self) -> Path:
        """Thư mục gốc plugin (tệp cấu hình cạnh plugin: chat-log.json, reply-recovery.json, contact-titles.json, turn-policy.json, status.json; tên cũ xu-ly-bu.json / cach-goi.json còn đọc được)."""
        return _PLUGIN_ROOT

    def _status_path(self) -> Path:
        """Tệp trạng thái của bộ vận chuyển (recent_outbound) — ``<env_prefix>_STATUS_PATH`` hoặc ``<plugin>/status.json``."""
        raw = self._platform_env("STATUS_PATH")
        return Path(raw) if raw is not None else self._plugin_root() / "status.json"

    def _turn_policy_path(self) -> Path:
        return Path(env("CHAT_BRIDGE_TURN_POLICY_PATH", "ZALO_USER_TURN_POLICY_PATH") or self._plugin_root() / "turn-policy.json")

    def _directory_platform(self) -> str:
        return self.directory_platform or self.platform_name

    def _mirror_platform(self) -> str:
        return self.mirror_platform or self.platform_name

    # ------------------------------------------------------------------
    # Móc cho lớp con (mặc định: kênh không có việc riêng)
    # ------------------------------------------------------------------

    def _connect_preflight(self) -> bool:
        """Kiểm trước khi khởi động bộ vận chuyển; False = đã đặt lỗi (``_set_fatal_error``), connect dừng."""
        return True

    def _connect_request(self) -> "tuple[Dict[str, Any], float]":
        """Lệnh connect của tiến trình gateway (MỘT listener — role gateway) và hạn chờ."""
        return {"op": "connect", "role": "gateway"}, 180.0

    def _connect_timeout_message(self) -> str:
        return "Transport connect timed out"

    def _has_saved_credentials(self) -> bool:
        """Lỗi xác thực lúc connect: còn thông tin đăng nhập đã lưu thì KHÔNG thử lại (phải đăng nhập lại)."""
        return True

    async def _on_connected(self) -> None:
        """Sau khi nối, TRƯỚC vòng sự kiện (tin đầu tiên đã có việc riêng của kênh nhận)."""
        return None

    def _on_inbound_message(self, msg: Any) -> bool:
        """Mọi tin đến, TRƯỚC định tuyến. True = tin đã xử lý xong ở đây (dừng). Mặc định: tin nhóm không có route → _on_unrouted_message."""
        try:
            unrouted = (isinstance(msg, dict) and str(msg.get("chat_type", "")) == "group"
                        and str(msg.get("chat_id", "")) not in (self.__dict__.get("_group_chat_ids") or ()))
        except Exception:  # noqa: BLE001
            return False
        return bool(unrouted and self._on_unrouted_message(msg))

    def _on_unrouted_message(self, msg: Any) -> bool:
        """Tin nhóm không có route. True = lớp con đã nhận tin (dừng); False = đường thường (tin bị bỏ ở _routed_inbound)."""
        return False

    def _on_group_event(self, ev: Any) -> None:
        """Sự kiện nhóm (thành viên / cài đặt) của bộ vận chuyển."""
        return None

    def _on_listener_connected(self) -> None:
        return None

    def _on_auth_failure(self, error: str) -> None:
        """Phiên đăng nhập của kênh chết (vòng sự kiện thôi khởi động lại bộ vận chuyển tới khi listener nối lại)."""
        self._log.error("AUTH FAILURE — %s", error)
        self._report_status("fatal", "auth_failed", error)

    def _on_transport_warning(self, text: str) -> None:
        self._log.warning("transport warning: %.300s", text)

    def _on_transport_event(self, obj: Dict[str, Any]) -> None:
        """Sự kiện lõi không biết (sự kiện riêng của kênh)."""
        self._log.debug("sidecar event: %s", obj)

    def _outbound_block_reason(self, chat_id: Any, path: str) -> Optional[str]:
        """Cổng chặn chung của các đường gửi (send, react, typing, tệp): lý do chặn hoặc None = cho gửi. Lớp con chặn theo luật của kênh."""
        return None

    def _dm_heartbeat_text(self, chat_id: str, content: str) -> Optional[str]:
        """B (thong-bao-tu-nhien.md): câu thay cho heartbeat Hermes trong chat riêng, hoặc None = bỏ — chung mọi kênh.
        Mỗi lượt tối đa một câu, khi số phút ≥ CHAT_BRIDGE_HEARTBEAT_DM_AFTER_MIN (mặc định 10; ≤ 0 = bỏ hết); chữ CHAT_BRIDGE_HEARTBEAT_DM_TEXT (chỗ trống {phut})."""
        m = _HEARTBEAT_MIN_RE.match(content or "")
        phut = int(m.group(1)) if m else 0
        try:
            nguong = int(env("CHAT_BRIDGE_HEARTBEAT_DM_AFTER_MIN", "ZALO_USER_HEARTBEAT_DM_AFTER_MIN", default="10"))
        except ValueError:
            nguong = 10
        trang_thai = self.__dict__.setdefault("_hb_dm", {})
        cu = trang_thai.get(str(chat_id))
        if cu is None or phut <= cu[0]:   # số phút không tăng → lượt mới
            cu = [phut, False]
        cu[0] = phut
        trang_thai[str(chat_id)] = cu
        if nguong <= 0 or phut < nguong or cu[1]:
            return None
        cu[1] = True
        mau = env("CHAT_BRIDGE_HEARTBEAT_DM_TEXT", "ZALO_USER_HEARTBEAT_DM_TEXT") or _HEARTBEAT_DM_TEXT
        try:
            return mau.format(phut=phut)
        except (KeyError, IndexError, ValueError):
            return _HEARTBEAT_DM_TEXT.format(phut=phut)

    def _on_disconnect_start(self) -> Any:
        """disconnect() phần đầu, KHÔNG await; giá trị trả về đưa lại cho _on_disconnect_end."""
        return None

    def _on_disconnect_tasks(self) -> None:
        """disconnect(): huỷ tác vụ riêng của kênh (sau vòng định kỳ, trước bộ lập lịch gõ)."""
        return None

    def _on_disconnect_end(self, state: Any) -> None:
        """disconnect() phần cuối, trong finally SAU transport.stop()."""
        return None

    def _on_maintenance_start(self) -> None:
        return None

    async def _on_maintenance_tick(self) -> None:
        return None

    def _maintenance_interval_s(self) -> float:
        return MAINTENANCE_TICK_S

    def _default_chat_log_db(self) -> Optional[str]:
        """Đường sổ chat MẶC ĐỊNH (None = kênh không có sổ chat)."""
        return None

    def _new_chat_log(self, db_path: str):
        """Dựng một sổ chat trên db_path (lớp con cấp kho sổ chat)."""
        raise RuntimeError("no chat log store for this platform")

    def _chat_log_retention_days(self) -> int:
        """dọn tin cũ hơn N ngày; 0 = tắt."""
        return 0

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    async def connect(self, *, is_reconnect: bool = False) -> bool:
        if not self._connect_preflight():
            return False

        try:
            await self.transport.start()   # start() tự mở luồng đọc stderr
        except Exception as exc:
            self._set_fatal_error("sidecar_start_failed", f"Cannot start sidecar: {exc}", retryable=True)
            return False

        request, timeout = self._connect_request()
        try:
            resp = await self.transport.request(request, timeout=timeout)
        except asyncio.TimeoutError:
            await self.transport.stop()
            self._set_fatal_error(
                "connect_failed",
                self._connect_timeout_message(),
                retryable=True,
            )
            return False
        except Exception as exc:
            await self.transport.stop()
            self._set_fatal_error("connect_failed", str(exc), retryable=True)
            return False

        if not resp.get("ok"):
            await self.transport.stop()
            err = str(resp.get("error", resp))
            # Chỉ lỗi xác thực thật mới KHÔNG thử lại; mạng chập lúc khởi động (fetch failed, EAI_AGAIN, chưa lấy được id của
            # mình…) phải retryable — Hermes chỉ tự nối lại nền tảng retryable, không thì kênh chết tới lần restart sau.
            auth = bool(_AUTH_ERROR_RE.search(err))
            self._set_fatal_error(
                "auth_failed" if auth or _LOGIN_FAILED_RE.search(err) else "connect_failed",
                err,
                retryable=(not auth) or not self._has_saved_credentials(),
            )
            return False

        self._self_id = (resp.get("self") or {}).get("uin") or None
        self._log.info(
            "connected via %s (uin=%s)",
            (resp.get("self") or {}).get("via", "?"),
            self._self_id,
        )

        self._running = True
        self._mark_connected()
        self._media_capture.start()
        await self._media_batch_start()
        await self._on_connected()   # TRƯỚC vòng sự kiện: tin đầu tiên sau khi nối đã có việc riêng của kênh nhận
        if not _template_re_cache:   # dựng mẫu catalog (~0,6 giây) ở luồng phụ, KHÔNG chặn vòng sự kiện chung lúc gửi tin nhóm đầu
            asyncio.get_running_loop().run_in_executor(None, _hermes_template_re, self._log)
        self._dispatch_task = asyncio.create_task(self._event_loop())
        if self._maintenance_task is None or self._maintenance_task.done():
            self._maintenance_task = asyncio.create_task(self._maintenance_loop())
        task = getattr(self, "_typing_jobs_task", None)
        if TYPING_JOB_DIRS and (task is None or task.done()):
            self._typing_jobs_task = asyncio.create_task(self._typing_jobs_loop())
        task = getattr(self, "_loop_lag_task", None)
        if task is None or task.done():
            self._loop_lag_task = asyncio.create_task(self._loop_lag_loop())
        return True

    async def disconnect(self) -> None:
        self._running = False
        self._mark_disconnected()
        _release_chat_log_purge(self)
        # việc riêng của kênh: phần đầu KHÔNG await (không tốn hạn disconnect 5 giây của Hermes); phần cuối trong finally SAU
        # transport.stop() — việc chậm của kênh không bao giờ chặn đường tới transport.stop
        state = self._on_disconnect_start()
        try:
            if self._dispatch_task:   # thôi nhận tin TRƯỚC, rồi mới dừng worker (không sinh hàng đợi mới giữa chừng)
                self._dispatch_task.cancel()
                try:
                    await self._dispatch_task
                except (asyncio.CancelledError, Exception):
                    pass
                self._dispatch_task = None
            self._image_text_merge_stop()   # ảnh đang giữ để xử lý bù đưa lại (sổ chat đã có, chưa có dấu quyết định)
            self._send_batch_stop()          # một lần gửi đang giữ: như trên
            await self._stop_inbound_workers()
            pool = self.__dict__.pop("_chat_log_pool", None)
            if pool is not None:   # không xả hết hàng ghi log (≤ 5000 × 5 giây) lúc tắt
                pool.shutdown(wait=False, cancel_futures=True)
            # sổ riêng của khách (chat-log.json): sổ chat mở kết nối theo từng lần gọi nên không có gì để đóng — chỉ thả tham chiếu,
            # nối lại sẽ mở lười từ đầu
            self.__dict__.pop("_chat_log_sinks", None)
            self.__dict__.pop("_chat_log_sinks_failed", None)
            if getattr(self, "_maintenance_task", None):
                self._maintenance_task.cancel()
                self._maintenance_task = None
            lost_task = self.__dict__.pop("_lost_task", None)
            if lost_task is not None:
                lost_task.cancel()
            self._on_disconnect_tasks()
            await self._stop_typing_scheduler()
            lag_task = self.__dict__.pop("_loop_lag_task", None)
            if lag_task is not None:
                lag_task.cancel()
            if self._stderr_task:
                self._stderr_task.cancel()
                self._stderr_task = None
            await self._media_batch_stop()
            await self._media_capture.close()
            await self.transport.stop()
        finally:
            self._on_disconnect_end(state)

    async def _maintenance_loop(self) -> None:
        """Việc định kỳ mỗi _maintenance_interval_s(): dọn sổ chat, xử lý bù, rồi việc định kỳ riêng của kênh."""
        self._on_maintenance_start()
        while getattr(self, "_running", False):
            try:
                self._maybe_purge_chat_log()
            except Exception as exc:  # noqa: BLE001
                self._log.warning("chat log purge scheduling failed: %s", exc)
            try:
                self._maybe_reply_recovery()
            except Exception as exc:  # noqa: BLE001 — xử lý bù là phụ, không được làm chết vòng định kỳ
                self._log.warning("xử lý bù scheduling failed: %s", exc)
            self._maybe_release_lost_turns()
            await self._on_maintenance_tick()
            await asyncio.sleep(self._maintenance_interval_s())

    # ------------------------------------------------------------------
    # Push events from the transport
    # ------------------------------------------------------------------

    async def _event_loop(self) -> None:
        """Consume transport events; handle reconnectable closes + auth failures."""
        backoff = RESTART_BACKOFF_S
        auth_dead = False
        while self._running:
            try:
                obj = await asyncio.wait_for(self.transport.event_queue.get(), timeout=EVENT_IDLE_TICK_S)
            except asyncio.TimeoutError:
                if auth_dead:
                    continue  # wait for explicit reconnect/restart, don't hammer
                if not self.transport.alive():
                    backoff = await self._restart_transport(backoff)
                continue
            except asyncio.CancelledError:
                raise

            event = obj.get("event")
            if event == "sidecar_exited":   # đường ra của bộ vận chuyển ĐANG DÙNG vừa đóng — khởi động lại ngay (bản cũ thì bỏ qua)
                if auth_dead or not self.transport.is_current(obj.get("pid")):
                    continue
                await self.transport.reap(2.0)
                backoff = await self._restart_transport(backoff)
                continue
            backoff = RESTART_BACKOFF_S
            if event == "message":
                try:
                    msg = obj.get("message") or {}
                    if self._on_inbound_message(msg):   # việc riêng của kênh nhận tin trước định tuyến (vd tin nhóm không route)
                        continue
                    if msg.get("recovered"):   # tin kênh trả lại sau khi nối — chặn trùng theo log chat trước
                        self._recovered_inbound(msg)
                    else:
                        self._dispatch_inbound(msg)
                except Exception:
                    self._log.exception("error dispatching message")
            elif event == "closed":
                code = obj.get("code")
                reason = obj.get("reason", "")
                self._log.warning("listener closed code=%s reason=%s", code, reason)
                if code == 3000:
                    self._log.error("DUPLICATE CONNECTION kicked (another process on this account?)")
            elif event == "auth_failure":
                # Ported from upstream ingress.ts: 401/403 & kick codes mean the
                # session is dead — stop retry loops, require re-pair.
                auth_dead = True
                self._on_auth_failure(str(obj.get("error", "auth failure"))[:300])
            elif event == "error":
                self._log.warning("listener error: %s", obj.get("error"))
            elif event == "warning":   # L-8: keepalive hỏng, "reconnect: fetch failed", lưu credential hỏng — phải thấy được
                self._on_transport_warning(str(obj.get("error", obj)))
            elif event == "reconnecting":
                self._log.warning("sidecar reconnecting attempt=%s in %sms (close code=%s %s)", obj.get("attempt"),
                                  obj.get("delay_ms"), obj.get("code"), str(obj.get("reason") or "")[:120])
            elif event == "reconnected":
                self._log.info("sidecar reconnected attempt=%s", obj.get("attempt"))
            elif event == "listener_connected":
                self._log.info("listener connected")
                auth_dead = False   # nối lại được = phiên còn sống: bộ vận chuyển chết sau này phải được khởi động lại như thường
                self._report_status("connected")
                self._on_listener_connected()
            elif event == "group_event":   # sự kiện thành viên / cài đặt nhóm
                self._on_group_event(obj.get("group_event"))
            else:
                self._on_transport_event(obj)

    def _log_transport_died(self) -> None:
        """Dòng log khi bộ vận chuyển chết, trước khi khởi động lại (lớp con thêm chẩn đoán của kênh: pid, mã thoát…)."""
        self._log.error("%s died — reconnecting", self.transport_label)

    def _transport_needs_stop(self) -> bool:
        """Có cần dừng bộ vận chuyển trước khi khởi động lại không (lớp con: chỉ khi còn tiến trình)."""
        return True

    async def _restart_transport(self, backoff: float) -> float:
        """Khởi động lại bộ vận chuyển đã chết + connect. Trả về khoảng chờ cho lần sau (thành công thì về mức đầu)."""
        self._log_transport_died()
        try:
            self._transport_needs_stop() and await self.transport.stop()
        except Exception:
            pass
        try:
            await self.transport.start()
            resp = await self.transport.request({"op": "connect", "role": "gateway"}, timeout=60)
            if resp.get("ok"):
                self._log.info("reconnected (uin=%s)", (resp.get("self") or {}).get("uin"))
                self._report_status("connected")
                return RESTART_BACKOFF_S
            # bị từ chối mà để tiến trình sống (api=null) là không bao giờ thử lại — dừng hẳn để vòng sau khởi động lại
            loi = str(resp.get("error", resp))[:300]
            self._log.warning("reconnect refused by %s: %s — retrying in %.0fs", self.transport_label, loi, backoff)
            # lệnh connect của bộ vận chuyển có thể không gắn cờ auth_failure (lỗi đi qua .catch chung) → phân loại theo chữ lỗi như connect()
            if resp.get("auth_failure") or _AUTH_ERROR_RE.search(loi):
                self._report_status("fatal", "auth_failed", loi)
            else:
                self._report_status("retrying", "connect_failed", loi)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._log.warning("reconnect failed: %s — retrying in %.0fs", exc, backoff)
            loi = str(exc)[:300]
            self._report_status(*(("fatal", "auth_failed") if _AUTH_ERROR_RE.search(loi) else ("retrying", "connect_failed")), loi)
        try:
            await self.transport.stop()
        except Exception:
            pass
        await asyncio.sleep(backoff)
        return min(backoff * 2, 60.0)

    def _is_group_admin(self, sender_id: str) -> bool:
        """Người được lệnh điều khiển gateway (/new, /stop…) trong nhóm: ``<env_prefix>_GROUP_ADMIN_IDS`` + DM đặc quyền."""
        ids = _csv_set(self._platform_env("GROUP_ADMIN_IDS", "") or "") | set(getattr(self, "_privileged_direct_chat_ids", None) or ())
        return bool(sender_id) and str(sender_id) in ids


    def _init_chat_log(self) -> None:
        """Lazy-init the chat capture store — sổ MẶC ĐỊNH; sổ riêng của khách: _chat_log_for."""
        db_path = self._default_chat_log_db()
        try:
            self._chat_log = self._new_chat_log(db_path)
        except Exception as exc:
            self._log.warning("chat log init failed (capture disabled): %s", exc)
            self._chat_log = None

    @property
    def enforces_own_access_policy(self) -> bool:
        """The adapter drops every chat not explicitly routed before dispatch."""
        return True

    @property
    def authorization_is_upstream(self) -> bool:
        """Hermes ≥ 1.0 kiểm quyền LẦN NỮA lúc ghi bản ghi bền và lần đó không xét ``enforces_own_access_policy`` (gateway/session_envelope.py
        ``_validate_native``) → mọi tin bị ``permission_denied``. Cờ này nói quyền đã được quyết ở đây: ``_process_message`` chỉ dựng sự kiện cho
        nhóm / chat riêng trong danh sách cho phép (và người trong ALLOWED_USERS khi có khai). Chỉ bật khi CẢ HAI chính sách là ``allowlist`` —
        cùng điều kiện Hermes đặt cho ``enforces_own_access_policy``; mở cửa thì để Hermes tự quyết."""
        return getattr(self, "_group_policy", "") == "allowlist" and getattr(self, "_dm_policy", "") == "allowlist"

    def toolsets_for_source(self, source) -> Optional[List[str]]:
        """Bộ toolset riêng cho chat của lượt này, hoặc None (= Hermes dùng ``platform_toolsets.<nền tảng>`` của profile).

        1. DM chủ trong danh sách đặc quyền → ``CHAT_BRIDGE_PRIVILEGED_TOOLSETS`` (như cũ).
        2. Chat có trong ``chat-toolsets.json`` → hợp các bộ quyền của chat (tên MCP trần; không MCP → ``no_mcp``). Hermes kiểm lại mọi
           tên qua ``_get_platform_tools`` (tên lạ bị bỏ). Đơn vị chặn là MCP server: muốn nhóm A có tool mà nhóm B không có thì tool
           phải nằm ở một khoá mcp_servers riêng.
        3. Còn lại → None, y như trước tính năng."""
        chat_id = str(getattr(source, "chat_id", "") or "")
        if chat_id in (self.__dict__.get("_privileged_direct_chat_ids") or ()) and self.__dict__.get("_privileged_toolsets"):
            return list(self._privileged_toolsets)
        if not chat_id:
            return None
        return _CHAT_TOOLSETS.toolsets_for(chat_id)

    async def _loop_lag_loop(self, tick: float = LOOP_LAG_TICK_S, warn_s: float = LOOP_LAG_WARN_S,
                             warn_every_s: float = LOOP_LAG_WARN_EVERY_S, warmup_s: float = LOOP_LAG_WARMUP_S) -> None:
        """gateway multiplex chạy MỌI profile + nền tảng trên một vòng sự kiện; code đồng bộ ở bất kỳ đâu chặn vòng thì kênh đứng
        theo (nhận tin, gửi, nhịp sống outbox). Đo trễ đánh thức của sleep; đứng ≥ warn_s → WARNING (≤ 1 dòng / warn_every_s, lần đứng
        trong khoảng vẫn đếm). Trong warmup_s đầu (gateway đang nạp profile) chỉ đếm boot_over / boot_max_s + 1 dòng INFO khi hết."""
        loop = asyncio.get_running_loop()
        st = self.__dict__.setdefault("_loop_lag", {"max_s": 0.0, "over": 0, "last_warn": None, "since_warn": 0,
                                                    "boot_over": 0, "boot_max_s": 0.0})
        het_khoi_dong = loop.time() + warmup_s
        da_bao_khoi_dong = warmup_s <= 0
        while True:
            t0 = loop.time()
            await asyncio.sleep(tick)
            now = loop.time()
            lag = now - t0 - tick
            if now < het_khoi_dong:
                if lag >= warn_s:
                    st["boot_over"] = st.get("boot_over", 0) + 1
                    st["boot_max_s"] = max(st.get("boot_max_s", 0.0), lag)
                continue
            if not da_bao_khoi_dong:
                da_bao_khoi_dong = True
                if st.get("boot_over"):
                    self._log.info("vòng sự kiện gateway chậm lúc khởi động (E-1, không tính — gateway nạp profile): %d lần ≥ %.1f "
                                "giây, lâu nhất %.1f giây trong %.0f giây đầu", st["boot_over"], warn_s, st["boot_max_s"], warmup_s)
            if lag > st["max_s"]:
                st["max_s"] = lag
            if lag < warn_s:
                continue
            st["over"] += 1
            st["since_warn"] += 1
            now = loop.time()
            if st["last_warn"] is not None and now - st["last_warn"] < warn_every_s:
                continue
            self._log.warning("vòng sự kiện gateway ĐỨNG %.1f giây (E-1, ngưỡng %.1f) — %d lần trong khoảng nhắc, %d lần từ lúc "
                           "chạy, lâu nhất %.1f giây; code đồng bộ của profile / nền tảng nào đó chặn vòng chung (%s nhận / gửi đứng theo)",
                           lag, warn_s, st["since_warn"], st["over"], st["max_s"], self.channel_display_name)
            st["last_warn"], st["since_warn"] = now, 0

    # ------------------------------------------------------------------
    # Gom ảnh nhóm → tệp báo cáo (features/media_batch.py; cấu hình media-batch.json)
    # ------------------------------------------------------------------

    def _media_batch_create(self):
        """MediaBatch theo media-batch.json; None khi không có nhóm nào được cấu hình (không bật gì)."""
        cau = _media_batch_load_config()
        if not cau.get("nhom"):
            return None
        return MediaBatch(cau, fetcher=_media_batch_make_fetcher(cau), runner=_media_batch_run, sender=_MediaBatchSender(self))

    async def _media_batch_start(self) -> None:
        """Nạp cấu hình, khôi phục đợt dở trên đĩa, chạy vòng tick. Gọi lại được (nối lại kết nối): dừng vòng cũ trước."""
        await self._media_batch_stop()
        try:
            mb = self._media_batch_create()
        except Exception as exc:  # noqa: BLE001 — cấu hình gom ảnh hỏng KHÔNG được làm kênh không kết nối được
            self._log.warning("media-batch không khởi tạo được (%s) — tắt chức năng gom ảnh", type(exc).__name__)
            mb = None
        self._media_batch = mb
        if mb is None:
            return
        try:
            await mb.khoi_phuc()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._log.warning("media-batch khôi phục đợt dở lỗi (%s) — vẫn chạy", type(exc).__name__)
        try:
            gian_cach = max(0.01, float(self._feature_env("media_batch_tick_s", "5") or 5))
        except ValueError:
            gian_cach = 5.0
        self._media_batch_task = asyncio.create_task(self._media_batch_loop(mb, gian_cach))
        try:
            go_gian_cach = max(0.01, float(self._feature_env("media_batch_typing_s", "3") or 3))
        except ValueError:
            go_gian_cach = 3.0
        self._media_batch_typing_task = asyncio.create_task(self._media_batch_typing_loop(mb, go_gian_cach))
        self._log.info("media-batch bật cho %d nhóm (tick %.1f giây, gõ %.1f giây)", len(getattr(mb, "nhom", None) or ()), gian_cach,
                    go_gian_cach)

    async def _media_batch_loop(self, mb, gian_cach: float) -> None:
        while True:
            await asyncio.sleep(gian_cach)
            try:
                await mb.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — tick lỗi thì lần sau thử lại, vòng không chết
                self._log.warning("media-batch tick lỗi (%s)", type(exc).__name__)

    async def _media_batch_typing_loop(self, mb, gian_cach: float) -> None:
        """Vòng riêng, nhịp dày hơn tick: "đang soạn tin" của kênh tắt sau vài giây nên phải gõ lại đều (mặc định 3 giây)."""
        while True:
            await asyncio.sleep(gian_cach)
            try:
                await mb.nhip_go()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — gõ chỉ là phụ, vòng không chết
                self._log.debug("media-batch nhịp gõ lỗi (%s)", type(exc).__name__)

    async def _media_batch_stop(self) -> None:
        for ten in ("_media_batch_task", "_media_batch_typing_task"):
            task = self.__dict__.get(ten)
            setattr(self, ten, None)
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

    def _media_batch_submit(self, mb, m: Dict[str, Any]) -> None:
        """Đưa tin cho MediaBatch như việc nền (không chặn đường nhận tin; lỗi chỉ ghi log, không lan ra)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(mb.xu_ly_tin(dict(m)))
        giu = self.__dict__.setdefault("_media_batch_jobs", set())
        giu.add(task)

        def xong(t: "asyncio.Task") -> None:
            giu.discard(t)
            if not t.cancelled() and t.exception() is not None:
                self._log.warning("media-batch xử lý tin lỗi (%s)", type(t.exception()).__name__)
        task.add_done_callback(xong)

    def _report_status(self, state: str, code: str | None = None, message: str = "") -> None:
        """ghi trạng thái nền tảng THẬT vào trạng thái chạy của Hermes (gateway_state.json → watchdog bên ngoài, /api/status).
        Trước đây nhánh hỏng đăng nhập import gateway.status.set_platform_error (không có ở bản Hermes nào) → ImportError bị nuốt, file
        vẫn 'connected' trong khi mọi nhóm câm; sidecar chết + nối lại bị từ chối cũng không ai ghi.
        CHỈ ghi trạng thái — KHÔNG _set_fatal_error / báo runner: runner gỡ hẳn nền tảng không-thử-lại tới lần restart sau, mà tín hiệu
        hỏng đăng nhập từng báo nhầm khi mất mạng ("cookie reconnect exhausted"); nối lại được thì quay về connected."""
        try:
            if state == "connected":
                if not self.__dict__.get("_bad_status") or not getattr(self, "_running", False):
                    return
                self.__dict__["_bad_status"] = None
                self._mark_connected()
                self._log.info("platform status back to connected")
                return
            if self.__dict__.get("_bad_status") == (state, code):
                return
            self.__dict__["_bad_status"] = (state, code)
            self._write_runtime_status_safe(state, platform_state=state, error_code=code, error_message=message)
        except Exception as exc:   # noqa: BLE001 — ghi trạng thái hỏng không được làm chết vòng sự kiện
            self._log.warning("cannot write platform status %s/%s: %s", state, code, exc)

    def _routed_inbound(self, m: Dict[str, Any]) -> bool:
        """Tin của chat ĐÃ route (nhóm / DM được phép) và không phải tin của chính trợ lý (khi không self_listen)."""
        chat = str(m.get("chat_id", ""))
        kind = str(m.get("chat_type", "dm"))
        if kind == "group":
            if chat not in (self._group_chat_ids or ()):
                return False
        elif kind in {"dm", "direct", "user"}:
            if chat not in self._direct_chat_ids:
                return False
        else:
            return False
        return not (m.get("is_self") and not self.self_listen)

    def _recovered_inbound(self, m: Dict[str, Any]) -> None:
        """LẤY BÙ: tin kênh trả lại sau khi nối (sidecar: SAU tin cuối đã thấy). Đã có trong log chat → bỏ (không
        trả lời trùng — tra ở luồng log chat nên đứng SAU mọi tin vừa ghi); gửi quá RECOVER_REPLY_MAX_AGE_S → chỉ ghi log chat + media capture
        (không để trợ lý trả lời câu hỏi cũ); tra log hỏng → cũng chỉ ghi; còn lại → đường thường."""
        if not self._routed_inbound(m):
            return
        mid = str(m.get("message_id") or "")
        try:
            tuoi = max(0.0, time.time() - float(m.get("ts") or 0) / 1000.0)
        except (TypeError, ValueError):
            tuoi = float("inf")
        pool = self.__dict__.get("_chat_log_pool")
        if pool is None:
            pool = self._chat_log_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"{self.thread_name_prefix}-chat-log")

        def _da_co() -> Optional[bool]:
            # tra ở sổ CỦA NHÓM (chat-log.json): tin nhóm khách nằm ở sổ riêng — tra sổ mặc định sẽ thấy "chưa có" và trả lời trùng sau mỗi lần
            # restart. Chat không có sổ nào (db null / tệp hỏng) không có gì để đối chiếu → như "log không mở được": chỉ ghi, không đưa vào trợ lý.
            log = self._chat_log_for(m.get("chat_id"), m.get("chat_type"))
            if log is None or not mid:
                return None
            return mid in log.existing_ids([mid])

        async def _xu_ly() -> None:
            try:
                co = await asyncio.get_running_loop().run_in_executor(pool, _da_co)
            except Exception as exc:  # noqa: BLE001
                self._log.warning("recovered message lookup failed: %s", exc)
                co = None
            if co:
                self._log.info("recovered message chat=%s id=%s đã có trong log chat — bỏ", m.get("chat_id"), mid)
            elif co is None or tuoi > RECOVER_REPLY_MAX_AGE_S:
                self._log.info("recovered message chat=%s id=%s age=%.0fs → chỉ ghi log chat + media capture", m.get("chat_id"), mid, tuoi)
                self._capture_inbound(m)
                self._chat_log_note(m, "note_log_only")   # nhóm có xử lý bù sẽ đưa tin này vào trợ lý sau (features/reply_recovery.py)
            else:
                self._log.info("recovered message chat=%s id=%s age=%.0fs → đường thường", m.get("chat_id"), mid, tuoi)
                self._dispatch_inbound(m)

        tasks = self.__dict__.setdefault("_recover_tasks", set())
        task = asyncio.get_running_loop().create_task(_xu_ly())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    def _dispatch_inbound(self, m: Dict[str, Any]) -> None:
        """Đưa tin vào hàng đợi RIÊNG của chat (không chờ). Chat chưa route bị bỏ ngay ở đây (không sinh worker cho chat lạ)."""
        chat = str(m.get("chat_id", ""))
        if not self._routed_inbound(m):
            return
        self._remember_reaction_target(m)   # trước chính sách: tin bị bỏ qua (không gọi LLM) vẫn thả cảm xúc được về sau
        # media capture + log chat chạy NGAY khi tin tới — trước đây nằm trong worker, chờ sau lượt LLM của tin
        # trước cùng chat, và tin bị bỏ khi hàng đầy thì capture cũng mất. Capture là phụ, không được làm hỏng đường nhận tin.
        try:
            self._capture_inbound(m)
        except Exception as exc:  # noqa: BLE001
            self._log.warning("inbound capture failed (non-fatal): %s", exc)
        if self._send_batch_offer(m):     # kênh khai báo "một lần gửi" (chữ + nhiều ảnh / tệp): gom theo mã, không đoán
            return
        self._image_text_merge_offer(m)   # ảnh trần có thể được giữ chờ tin chữ của cùng người gửi; không bật = _enqueue_inbound ngay

    # ------------------------------------------------------------------
    # Một lần gửi = một lượt (features/send_batch.py): kênh gắn mã lần gửi, bật sẵn, không cần tệp cấu hình
    # ------------------------------------------------------------------

    _SEND_BATCH_ENV = {"wait_s": "CHAT_BRIDGE_SEND_BATCH_WAIT_S", "open_wait_s": "CHAT_BRIDGE_SEND_BATCH_OPEN_WAIT_S",
                       "max_hold_s": "CHAT_BRIDGE_SEND_BATCH_MAX_HOLD_S", "max_parts": "CHAT_BRIDGE_SEND_BATCH_MAX_PARTS"}

    def _send_batch_now(self) -> float:
        return time.monotonic()

    def _send_batch_settings(self):
        st = self.__dict__.get("_sb_settings")
        if st is None:
            try:
                st = _sb_lib.settings({k: env(v) for k, v in self._SEND_BATCH_ENV.items()})
            except ValueError as exc:
                self._log.warning("send batch: bad settings (%s) — using defaults", exc)
                st = _sb_lib.settings()
            self._sb_settings = st
        return st

    def _send_batch_offer(self, m: Dict[str, Any]) -> bool:
        """True = tin đã thuộc một lần gửi (đang giữ hoặc đã xả). False = tin không khai báo → đường cũ. Lỗi → False (không rơi tin)."""
        if m.get("_xu_ly_bu") or _sb_lib.batch_of(m) is None:
            return False
        key = (str(m.get("chat_id", "")), str(m.get("sender_id", "")))
        try:
            gop = self.__dict__.get("_itm")   # đợt ảnh trần đang giữ của cùng người gửi đi TRƯỚC (không đảo thứ tự, không lồng tin gộp)
            r139 = gop.flush(key) if gop is not None else None
            sb = self.__dict__.get("_sb")
            if sb is None:
                sb = self._sb = _sb_lib.SendBatcher()
            out = sb.offer(key, m, self._send_batch_settings(), self._send_batch_now())
        except Exception as exc:  # noqa: BLE001
            self._log.warning("send batch failed (non-fatal, message goes straight): %s", type(exc).__name__)
            return False
        if r139 is not None:
            self._image_text_merge_release(r139)
            self._image_text_merge_arm()
        if out is None:
            return False
        for r in out:
            self._send_batch_release(r)
        self._send_batch_arm()
        return True

    def _send_batch_release(self, r: Any) -> None:
        chat = r.parts[0].get("chat_id")
        self._log.info("send batch chat=%s parts=%d reason=%s", chat, len(r.parts), r.reason)
        if len(r.parts) == 1:   # một phần (phần tới muộn / các phần khác không tới): đi NGUYÊN như tin thường
            self._enqueue_inbound(r.parts[0])
            return
        gop = _itm_lib.merged_message(list(r.parts))
        gop[_sb_lib.SEND_KEY] = {"id": r.batch_id, "total": r.total, "reason": r.reason}
        self._enqueue_inbound(gop)

    def _send_batch_arm(self) -> None:
        h = self.__dict__.pop("_sb_handle", None)
        if h is not None:
            h.cancel()
        sb = self.__dict__.get("_sb")
        han = sb.next_deadline() if sb is not None else None
        if han is None or not getattr(self, "_running", False):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._sb_handle = loop.call_later(max(0.0, han - self._send_batch_now()) + 0.01, self._send_batch_tick)

    def _send_batch_tick(self) -> None:
        self.__dict__.pop("_sb_handle", None)
        sb = self.__dict__.get("_sb")
        if sb is None or not getattr(self, "_running", False):
            return
        for r in sb.due(self._send_batch_now()):
            try:
                self._send_batch_release(r)
            except Exception as exc:  # noqa: BLE001
                self._log.warning("send batch release failed: %s", type(exc).__name__)
        self._send_batch_arm()

    def _send_batch_stop(self) -> None:
        """Dừng gateway: huỷ đồng hồ, bỏ đợt đang giữ (KHÔNG xả). Tin đã nằm trong sổ chat, chưa có dấu quyết định → xử lý bù phát lại."""
        h = self.__dict__.pop("_sb_handle", None)
        if h is not None:
            h.cancel()
        sb = self.__dict__.pop("_sb", None)
        if sb is not None:
            n, k = sb.drop_all()
            if n:
                self._log.warning("send batch: stopping with %d held part(s) in %d batch(es) — left to reply recovery", n, k)

    @staticmethod
    def _send_batch_part_kind(m: Dict[str, Any]) -> str:
        loai = _message_kind(m.get("msg_type"))
        if loai == "anh":
            return "caption" if _policy_has_text(m) else "image"
        return {"tep": "file", "video": "video", "thoai": "voice"}.get(loai, "text")

    async def _localize_attachments(self, chat_id: str, text: str, items: List[Any]) -> tuple:
        """Tải các tệp kênh đánh dấu (features/attachment_fetch.py) → (chữ, message_type, media_urls, media_types). Liên kết trong chữ đổi
        thành nhãn "[Ảnh 1: tên]" (thứ tự = thứ tự media_urls); tệp hỏng → dòng báo ATTACHMENT_FETCH_FAILED_TEXT tại chỗ liên kết."""
        cfg = _af_lib.settings(_gateway_media_max_bytes() if _gateway_media_max_bytes is not None else None)
        kq = await _af_lib.localize(items, cfg, _cache_attachment)
        paths: List[str] = []
        mimes: List[str] = []
        kinds = set()
        hong = 0
        for r in kq:
            ten = _af_lib.file_name(r.item)
            if r.path:
                paths.append(r.path)
                mimes.append(r.mime)
                kinds.add(r.kind)
                nhan = f"[{_ATTACHMENT_LABEL.get(r.kind, 'Tệp')} {len(paths)}: {ten}]"
            else:
                hong += 1
                nhan = ATTACHMENT_FETCH_FAILED_TEXT.format(ten=f"'{ten}'")
                self._log.warning("attachment fetch failed chat=%s (%s)", chat_id, r.error)
            if r.item.url in text:
                text = text.replace(r.item.url, nhan)
            else:
                text = (text + "\n" if text else "") + nhan
        self._log.info("attachment fetch chat=%s ok=%d failed=%d", chat_id, len(paths), hong)
        loai = ("PHOTO" if "image" in kinds else "VIDEO" if "video" in kinds else "DOCUMENT") if paths else "TEXT"
        return text, getattr(MessageType, loai, MessageType.TEXT), paths, mimes

    # ------------------------------------------------------------------
    # Gộp ảnh trần + tin chữ của cùng người gửi (features/image_text_merge.py)
    # ------------------------------------------------------------------

    def _image_text_merge_now(self) -> float:
        return time.monotonic()

    def _image_text_merge_config(self):
        """image-text-merge.json (đường đổi bằng CHAT_BRIDGE_IMAGE_TEXT_MERGE_FILE) — đổi tệp tự nạp lại (mtime + cỡ + inode). Không có tệp =
        None (TẮT hẳn); hỏng = None + WARNING (tối đa 10 phút / lần) — không chạy bằng cấu hình cũ."""
        p = _itm_lib.resolve_config_path(env(_itm_lib.ENV_FILE), self._plugin_root())
        try:
            st = p.stat()
        except FileNotFoundError:
            self._itm_sig, self._itm_cfg = None, None
            return None
        except OSError as exc:
            self._reply_recovery_warn("itm-cfg", f"image-text merge: cannot read {p} ({exc}) — disabled")
            return None
        sig = (str(p), st.st_mtime_ns, st.st_size, st.st_ino)
        if self.__dict__.get("_itm_sig") == sig:
            return self.__dict__.get("_itm_cfg")
        try:
            cfg = _itm_lib.load_file(str(p))
        except Exception as exc:  # noqa: BLE001
            self._reply_recovery_warn("itm-cfg", f"image-text merge: {p} invalid ({exc}) — disabled until fixed")
            cfg = None
        else:
            self._log.info("image-text merge: loaded %s — %d chat(s)", p, len(cfg.groups))
            try:
                rr = self._reply_recovery_config()
            except Exception:  # noqa: BLE001
                rr = None
            for chat in sorted(set(cfg.groups) - set((rr.groups if rr is not None else {}) or {})):
                self._log.warning("image-text merge: chat %s has no reply recovery — held messages are lost on shutdown", chat)
        self._itm_sig, self._itm_cfg = sig, cfg
        return cfg

    def _image_text_merge_kind(self, m: Dict[str, Any], settings: Any) -> str:
        """Phân loại cho bộ gộp theo loại THÔ của kênh (ảnh gửi dạng tệp là "tep", không phải ảnh). Ảnh trần chỉ được GIỮ khi chính sách hôm
        nay cho chính ảnh đó vào mô hình kèm ảnh (call_llm, không strip_media) — nhóm chặn ảnh không bị lách, không trì hoãn vô ích."""
        loai = _message_kind(m.get("msg_type"))
        has_text = _policy_has_text(m)
        if loai == "anh" and not has_text:
            if settings is None or m.get("_xu_ly_bu"):
                return _itm_lib.OTHER
            d = self._ingress_policy.decide(self._inbound_view(m).policy)
            return _itm_lib.HOLD if d.call_llm and not getattr(d, "strip_media", False) else _itm_lib.OTHER
        if loai in ("chu", "anh") and has_text:
            text = str(m.get("text") or "").strip()
            lenh = text.startswith("/") and (str(m.get("chat_type", "dm")) != "group" or self._is_group_admin(str(m.get("sender_id", ""))))
            if lenh:
                return _itm_lib.OTHER
            if loai == "chu" and self._image_text_merge_hold_text(m, settings):
                return _itm_lib.HOLD_TEXT
            return _itm_lib.CLOSE
        return _itm_lib.OTHER

    def _image_text_merge_hold_text(self, m: Dict[str, Any], settings: Any) -> bool:
        """Giữ tin chữ đi trước chờ ảnh: nhóm bật ``text_first``, tin không gọi trợ
        lý, và chính sách hôm nay quyết chính tin này là lượt IM bởi một luật có tên trong ``text_first.rules`` — mẫu chữ chỉ nằm ở luật,
        nên tin giữ hết giờ rơi đúng vào luật im đó (không bao giờ nói)."""
        if settings is None or not getattr(settings, "text_wait_s", None) or m.get("_xu_ly_bu"):
            return False
        v = self._inbound_view(m)
        if v.was_mentioned or v.implicit_mention or v.reply_to_assistant:
            return False
        d = self._ingress_policy.decide(v.policy)
        return d.action == "process_silent" and d.rule_name in settings.text_rules

    @staticmethod
    def _image_text_merge_part_kind(m: Dict[str, Any]) -> str:
        if _message_kind(m.get("msg_type")) == "anh":
            return "caption" if _policy_has_text(m) else "image"
        return "text"

    def _image_text_merge_weaker(self, merged: Any, part_events: List[Dict[str, Any]]) -> bool:
        """Quyết định của tin gộp YẾU hơn quyết định của một tin lẻ trong lượt (mất lượt gọi mô hình, mất quyền nói, hoặc bị bỏ tệp)?"""
        for ev in part_events:
            d = self._ingress_policy.decide(ev)
            if (d.call_llm and not merged.call_llm) or (d.call_llm and d.reply_allowed and not merged.reply_allowed) or (
                    merged.call_llm and getattr(merged, "strip_media", False) and not getattr(d, "strip_media", False)):
                return True
        return False

    def _image_text_merge_offer(self, m: Dict[str, Any]) -> None:
        """Tin đã route + capture: qua bộ gộp rồi vào hàng đợi của chat. Lỗi bộ gộp → tin đi thẳng như chưa có tính năng (không rơi tin)."""
        try:
            cfg = self._image_text_merge_config()
            settings = cfg.for_chat(m.get("chat_id")) if cfg is not None else None
            gop = self.__dict__.get("_itm")
            if settings is None and (gop is None or not gop.held_count()):
                out = None
            else:
                if gop is None:
                    gop = self._itm = _itm_lib.ImageTextMerger()
                key = (str(m.get("chat_id", "")), str(m.get("sender_id", "")))
                out = gop.offer(key, m, self._image_text_merge_kind(m, settings), settings, self._image_text_merge_now())
        except Exception as exc:  # noqa: BLE001
            self._log.warning("image-text merge failed (non-fatal, message goes straight): %s", type(exc).__name__)
            out = None
        if out is None:
            self._enqueue_inbound(m)
            return
        for r in out:
            self._image_text_merge_release(r)
        self._image_text_merge_arm()

    def _image_text_merge_release(self, r: Any) -> None:
        if not r.images:
            self._enqueue_inbound(r.closer)
            return
        chat = r.images[0].get("chat_id")
        if r.closer is None and len(r.images) == 1:   # một tin đang giữ (ảnh, hoặc chữ chờ ảnh), không ai nói thêm: đi NGUYÊN như chưa có tính năng
            self._log.info("image-text merge chat=%s released=1 reason=%s", chat, r.reason)
            self._enqueue_inbound(r.images[0])
            return
        parts = r.parts()
        so_anh = sum(1 for p in parts if _message_kind(p.get("msg_type")) == "anh")
        self._log.info("image-text merge chat=%s parts=%d images=%d reason=%s", chat, len(parts), so_anh, r.reason)
        self._enqueue_inbound(_itm_lib.merged_message(parts))

    def _image_text_merge_arm(self) -> None:
        """Một đồng hồ cho hạn gần nhất; đặt lại sau mỗi lần nhận / xả."""
        h = self.__dict__.pop("_itm_handle", None)
        if h is not None:
            h.cancel()
        gop = self.__dict__.get("_itm")
        han = gop.next_deadline() if gop is not None else None
        if han is None or not getattr(self, "_running", False):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._itm_handle = loop.call_later(max(0.0, han - self._image_text_merge_now()) + 0.01, self._image_text_merge_tick)

    def _image_text_merge_tick(self) -> None:
        self.__dict__.pop("_itm_handle", None)
        gop = self.__dict__.get("_itm")
        if gop is None or not getattr(self, "_running", False):
            return
        for r in gop.due(self._image_text_merge_now()):
            try:
                self._image_text_merge_release(r)
            except Exception as exc:  # noqa: BLE001
                self._log.warning("image-text merge release failed: %s", type(exc).__name__)
        self._image_text_merge_arm()

    def _image_text_merge_stop(self) -> None:
        """Dừng gateway: huỷ đồng hồ, bỏ đợt đang giữ (KHÔNG xả: _stop_inbound_workers ngay sau bỏ mọi tin trong hàng). Ảnh đã nằm trong sổ
        chat, chưa có dấu quyết định → xử lý bù phát lại."""
        h = self.__dict__.pop("_itm_handle", None)
        if h is not None:
            h.cancel()
        gop = self.__dict__.pop("_itm", None)
        if gop is not None:
            n, k = gop.drop_all()
            if n:
                self._log.warning("image-text merge: stopping with %d held message(s) in %d chat(s) — left to reply recovery", n, k)

    def _enqueue_inbound(self, m: Dict[str, Any]) -> bool:
        """Đặt tin (đã capture) vào hàng đợi của chat + bật worker. Dùng chung cho tin mới và tin XỬ LÝ BÙ (tin phát lại đã có
        trong sổ chat, không capture lại). False = hàng đầy, tin bị bỏ."""
        chat = str(m.get("chat_id", ""))
        queues = self.__dict__.setdefault("_inbound_queues", {})
        workers = self.__dict__.setdefault("_inbound_workers", {})
        q = queues.get(chat)
        if q is None:
            q = queues[chat] = asyncio.Queue()
        if q.qsize() >= INBOUND_MAX_QUEUE:
            bo = self.__dict__.setdefault("_inbound_dropped", [0, -1e9])
            bo[0] += 1
            if time.monotonic() - bo[1] >= 60:
                self._log.warning("inbound queue full chat=%s (%d) — dropped %d message(s) since last line", chat,
                               INBOUND_MAX_QUEUE, bo[0])
                bo[0], bo[1] = 0, time.monotonic()
            return False
        q.put_nowait(m)
        worker = workers.get(chat)
        if worker is None or worker.done():
            workers[chat] = asyncio.create_task(self._inbound_worker(chat, q))
        return True

    async def _inbound_worker(self, chat: str, q: "asyncio.Queue") -> None:
        """Xử lý tuần tự tin của MỘT chat; rảnh INBOUND_IDLE_S thì thôi (kiểm hàng rỗng và gỡ khỏi sổ không qua await — không lọt tin)."""
        while getattr(self, "_running", False):
            try:
                m = await asyncio.wait_for(q.get(), timeout=INBOUND_IDLE_S)
            except asyncio.TimeoutError:
                if q.empty():
                    if self.__dict__.get("_inbound_queues", {}).get(chat) is q:
                        del self._inbound_queues[chat]
                    if self.__dict__.get("_inbound_workers", {}).get(chat) is asyncio.current_task():
                        del self._inbound_workers[chat]
                    return
                continue
            try:
                await self._process_message(m, captured=True)
            except asyncio.CancelledError:
                raise
            except Exception:
                self._log.exception("error processing message chat=%s", chat)

    async def _stop_inbound_workers(self) -> None:
        workers = list(self.__dict__.get("_inbound_workers", {}).values())
        con = sum(q.qsize() for q in self.__dict__.get("_inbound_queues", {}).values())
        if con:
            self._log.warning("stopping with %d queued inbound message(s) not yet processed (dropped)", con)
        for task in workers:
            task.cancel()
        if workers:
            await asyncio.wait(workers, timeout=3)
        self.__dict__.get("_inbound_workers", {}).clear()
        self.__dict__.get("_inbound_queues", {}).clear()

    def _reply_style(self, m: Dict[str, Any], decision: Any, chat_type: str) -> "tuple[bool, List[tuple]]":
        """(trích?, [(uid, tên) cần tag]) theo luật nhóm của lượt (reply_quote / reply_tag); chỉ nhóm, chỉ lượt được nói."""
        if chat_type != "group" or not getattr(decision, "reply_allowed", False):
            return False, []
        cach = str(getattr(decision, "reply_tag", "none") or "none")
        toi = str(getattr(self, "_self_id", "") or "")
        tags: List[tuple] = []
        if cach in ("sender", "related"):
            ds = [(str(m.get("sender_id") or ""), m.get("sender_name"))]
            if cach == "related":
                ds += _tagged_people(m, toi)
            for uid, ten in ds:
                ten = _tag_name(ten)
                if re.fullmatch(r"\d{6,25}", uid) and uid != toi and ten and uid not in {u for u, _ in tags}:
                    tags.append((uid, ten))
        return bool(getattr(decision, "reply_quote", False)), tags[:_REPLY_TAG_MAX]

    def _remember_reaction_target(self, m: Dict[str, Any]) -> None:
        """Nhớ msg_id → (chat, cli_msg_id) của tin tới: lệnh thả cảm xúc của kênh cần cả hai mã, trợ lý chỉ thấy msg_id. Chỉ tin cùng chat mới
        thả được (trợ lý không thả lên tin của chat khác dù đoán được id). Cũ nhất bỏ trước khi quá _REACT_REMEMBER_MAX."""
        mid, cli = str(m.get("message_id") or ""), str(m.get("cli_msg_id") or "")
        if not (mid.isdigit() and cli.isdigit()):
            return
        nho = self.__dict__.setdefault("_reaction_targets", {})
        if mid not in nho:
            nho[mid] = {"chat": str(m.get("chat_id", "")), "cli": cli, "da_tha": set()}
            while len(nho) > _REACT_REMEMBER_MAX:
                nho.pop(next(iter(nho)))

    async def _send_reactions(self, chat_id: str, ds: "List[tuple]") -> "List[str]":
        """Thả từng cảm xúc (tên, msg_id) lên tin của ``chat_id``; msg_id rỗng = tin của lượt đang trả lời. Trả danh sách CHỮ DỰ PHÒNG
        (vd "👍") của cảm xúc không thả được mà chắc chắn CHƯA thả (không có tin / kênh từ chối) — hết giờ thì không trả (có thể đã thả)."""
        bang = _reaction_table(self._log, self._plugin_root())
        luot = _turn_of(self, chat_id)
        thread_type = "group" if str(chat_id) in (self.__dict__.get("_group_chat_ids") or ()) else "user"
        nho = self.__dict__.get("_reaction_targets") or {}
        du_phong: List[str] = []
        for ten_viet, mid in ds:
            ten = _canonical_reaction(bang, ten_viet)
            if ten is None:
                self._log.warning("bỏ cảm xúc lạ <react:%s> chat=%s (không có trong reactions.json, kể cả ten_khac)", ten_viet[:20], chat_id)
                continue
            if ten != ten_viet:
                self._log.info("cảm xúc <react:%s> → %s (ten_khac) chat=%s", ten_viet[:20], ten, chat_id)
            muc = bang[ten]
            if not mid and luot:
                mid = luot["mid"]
            if not mid:   # ngoài lượt (cron, gửi tay) mà không kèm id: không có tin đích — bỏ, không gửi "👍" vô cớ vào chat
                self._log.warning("bỏ <react:%s> chat=%s — ngoài lượt trả lời và không kèm message_id", ten, chat_id)
                continue
            tin = nho.get(mid)
            if not tin or tin["chat"] != str(chat_id):
                self._log.warning("không thả %s — tin %s không phải tin đã nhận của chat=%s", ten, mid or "<lượt không có tin>", chat_id)
                du_phong.append(str(muc.get("chu") or ""))
                continue
            if ten in tin["da_tha"]:
                self._log.info("%s đã thả lên tin %s chat=%s — bỏ lần lặp", ten, mid, chat_id)
                continue
            try:
                resp = await self.transport.request({"op": "react", "thread_id": str(chat_id), "type": thread_type, "msg_id": mid,
                                                    "cli_msg_id": tin["cli"], "icon": ten}, timeout=REACT_TIMEOUT_S)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — hết giờ / sidecar chết: có thể đã thả, không gửi chữ dự phòng
                tin["da_tha"].add(ten)
                self._log.warning("thả %s lên tin %s chat=%s không rõ kết quả (%s) — không gửi chữ dự phòng",
                               ten, mid, chat_id, type(exc).__name__)
                continue
            if resp.get("ok"):
                tin["da_tha"].add(ten)
                self._log.info("đã thả %s lên tin %s chat=%s", ten, mid, chat_id)
            elif resp.get("timeout"):
                tin["da_tha"].add(ten)
                self._log.warning("thả %s lên tin %s chat=%s hết giờ — không gửi chữ dự phòng", ten, mid, chat_id)
            else:
                self._log.warning("thả %s lên tin %s chat=%s hỏng: %.160s", ten, mid, chat_id, resp.get("error"))
                du_phong.append(str(muc.get("chu") or ""))
        return [c for c in du_phong if c]

    def _capture_inbound(self, m: Dict[str, Any]) -> None:
        """Chụp tin nhóm đích (features/media_capture.py, đích ở tệp cấu hình) + log chat — đều chạy trước chính sách tiền-LLM, kể cả khi LLM bị bỏ qua."""
        self._media_capture.submit(m)
        mb = self.__dict__.get("_media_batch")
        if mb is not None:
            try:
                if mb.co_nhom(str(m.get("chat_id", ""))):
                    self._media_batch_submit(mb, m)
            except Exception as _mbexc:  # noqa: BLE001 — gom ảnh là phụ, không được làm hỏng đường nhận tin
                self._log.warning("media-batch giao tin lỗi (non-fatal): %s", type(_mbexc).__name__)
        try:
            if str(m.get("chat_type", "")) == "group" and not m.get("group_name"):
                # map group_id -> tên nhóm từ channel_directory
                m = dict(m)
                m["group_name"] = self._directory_group_name(str(m.get("chat_id", "")))
            self._chat_log_submit(m)
        except Exception as _clexc:
            self._log.warning("chat capture failed (non-fatal): %s", _clexc)

    def _directory_group_name(self, chat_id: str) -> Optional[str]:
        """Tên nhóm theo channel_directory.json của Hermes (đọc một lần)."""
        if getattr(self, "_group_names", None) is None:
            self._group_names = {}
            try:
                with open(data_root() + "/channel_directory.json", encoding="utf-8") as fh:
                    _cd = json.load(fh)
                for _p in (_cd.get("platforms") or {}).get(self._directory_platform(), []):
                    # accept entries without 'type'; only require id+name; 'dm' excluded.
                    if _p.get("type") not in (None, "group", "", "dm"):
                        continue
                    if _p.get("id") and _p.get("name"):
                        self._group_names[str(_p["id"])] = _p["name"]
            except Exception:
                pass
        return self._group_names.get(str(chat_id)) or None

    def _chat_log_submit(self, m: Dict[str, Any]) -> None:
        """Ghi log chat + trích việc ở MỘT luồng riêng (thứ tự giữ nguyên), không chờ. DB khoá / chậm không được chặn tin."""
        pool = self.__dict__.get("_chat_log_pool")
        if pool is None:
            pool = self._chat_log_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"{self.thread_name_prefix}-chat-log")
        cho = self.__dict__.setdefault("_chat_log_pending", [0])
        khoa = self.__dict__.setdefault("_chat_log_lock", threading.Lock())
        if cho[0] >= CHAT_LOG_MAX_PENDING:
            bo = self.__dict__.setdefault("_chat_log_dropped", [0, -1e9])
            bo[0] += 1
            if time.monotonic() - bo[1] >= 60:
                self._log.warning("chat log backlog %d — skipped %d capture(s) since last line", cho[0], bo[0])
                bo[0], bo[1] = 0, time.monotonic()
            return
        with khoa:
            cho[0] += 1

        def xong(_f, cho=cho, khoa=khoa):
            with khoa:   # chạy ở luồng ghi — += ở luồng sự kiện và -= ở luồng ghi phải cùng khoá
                cho[0] -= 1

        pool.submit(self._chat_log_write, dict(m)).add_done_callback(xong)

    def _chat_log_router(self) -> "_ChatLogRoutes":
        """Luật chọn sổ chat theo chat-log.json (tạo lười). Chỉ gọi từ luồng log chat."""
        r = self.__dict__.get("_chat_log_routes")
        if r is None:
            r = self._chat_log_routes = _ChatLogRoutes(self._log, self.legacy_feature_env.get("chat_log_file"),
                                                   lambda: self._plugin_root() / "chat-log.json")
        return r

    def _open_chat_log_sink(self, duong: str):
        """Sổ RIÊNG của một khách (chat-log.json): MỘT sổ chat cho mỗi đường dẫn khác nhau, dùng lại. Chỉ gọi từ luồng log chat.
        None = không mở được → bỏ ghi cho nhóm đó, TUYỆT ĐỐI không rơi về sổ mặc định (tin của khách không được lọt vào sổ chung);
        hỏng thì thử lại sau 10 phút (cùng nhịp N-4 của sổ mặc định), không thử và cảnh báo cho từng tin."""
        khoa = _chat_log_db_key(duong)
        sinks = self.__dict__.setdefault("_chat_log_sinks", {})
        log = sinks.get(khoa)
        if log is not None:
            return log
        hong = self.__dict__.setdefault("_chat_log_sinks_failed", {})
        if khoa in hong and time.monotonic() - hong[khoa] < 600:
            return None
        try:
            log = self._new_chat_log(duong)
        except Exception as exc:  # noqa: BLE001
            hong[khoa] = time.monotonic()
            self._log.warning("không mở được sổ chat riêng %s — bỏ ghi sổ cho các nhóm dùng sổ này, thử lại sau 10 phút: %s", duong, exc)
            return None
        sinks[khoa] = log
        hong.pop(khoa, None)
        return log

    def _chat_log_target(self, chat_id: Any, chat_type: Any = None) -> Any:
        """Chat này ghi / tra sổ nào: _DEFAULT_SINK | None (không sổ nào) | đường dẫn sổ riêng. Chat riêng (DM) LUÔN là sổ mặc định dù id có lỡ
        nằm trong chat-log.json (tin riêng của chủ không được vào sổ của khách) — duy nhất tệp hỏng ngay từ đầu chặn cả DM."""
        router = self._chat_log_router()
        quy = router.sink_for(chat_id)
        if str(chat_type or "").lower() in _CHAT_LOG_DM_KINDS:
            return None if router.blocked else _DEFAULT_SINK
        return quy

    def _chat_log_for(self, chat_id: Any, chat_type: Any = None):
        """Sổ chat của MỘT chat theo chat-log.json. Chỉ gọi từ luồng log chat. None = chat này không được ghi / tra sổ nào (db null, tệp
        cấu hình hỏng từ đầu, biến tệp luật sổ chat đặt tường minh mà tệp không có, hoặc sổ không mở được). Không có tệp VÀ biến
        tệp luật không đặt → sổ mặc định (_ensure_chat_log, đúng như trước); biến đặt tường minh mà tệp không có → chặn."""
        quy = self._chat_log_target(chat_id, chat_type)
        if quy is None:
            return None
        if quy is _DEFAULT_SINK or _chat_log_db_key(quy) == _chat_log_db_key(self._default_chat_log_db() or ""):   # khai trùng sổ mặc định: một đối tượng
            return self._ensure_chat_log()
        return self._open_chat_log_sink(quy)

    def _chat_log_open_private_sinks(self) -> list:
        """Sổ riêng ĐÃ MỞ (để dọn). Không mở / tạo / đụng sổ chưa mở: mở một tệp SQLite lạ là CREATE TABLE IF NOT EXISTS + đổi journal
        mode — db cấu hình nhầm vào tệp khác sẽ bị sửa. Hệ quả: sổ của nhóm ít nhắn chỉ được dọn từ khi có tin đầu tiên sau mỗi lần khởi động."""
        return list(self.__dict__.get("_chat_log_sinks", {}).values())

    def _ensure_chat_log(self):
        """Log chat MẶC ĐỊNH mở LƯỜI ở luồng ghi log (lần dùng đầu). Chỉ gọi từ luồng log chat. None = DB chưa mở được.
        Sổ theo từng chat (nhóm khách có sổ riêng): _chat_log_for. DB hỏng thì thử mở lại sau 10 phút, không thử (và cảnh báo) cho từng tin."""
        if getattr(self, "_chat_log", None) is None:
            hong = self.__dict__.get("_chat_log_init_failed_at")
            if hong is not None and time.monotonic() - hong < 600:
                return None
            self._init_chat_log()
            if getattr(self, "_chat_log", None) is None:
                self._chat_log_init_failed_at = time.monotonic()
                return None
            self._chat_log_init_failed_at = None
        return getattr(self, "_chat_log", None)

    def _chat_log_write(self, m: Dict[str, Any]) -> None:
        try:
            log = self._chat_log_for(m.get("chat_id"), m.get("chat_type"))
            if log is None:
                return
            # Nền tảng đã nhận tin: nhóm sinh đôi (cách A) dùng CHUNG chat_id giữa hai kênh — xử lý bù lọc theo cột này.
            m = {**m, "platform": self.platform_name}
            moi = log.log_message(m)
            try:   # phần ngoài chữ (loại tin, tệp, trích dẫn, tag) — đủ dựng lại tin để xử lý bù; hỏng không chặn phần còn lại
                log.log_meta(m, co_chu=_policy_has_text(m), loai_tin=_policy_message_kind(m))
            except Exception as _mexc:  # noqa: BLE001
                self._log.warning("chat meta capture failed (non-fatal): %s", _mexc)
            if moi and m.get("chat_type") == "group":
                for _t in log.extract_tasks(m):
                    _tid = log.save_task(_t)
                    self._log.info("chat task #%s captured from %s", _tid, m.get("chat_id"))
        except Exception as _clexc:
            self._log.warning("chat capture failed (non-fatal): %s", _clexc)

    def _chat_log_note(self, m: Dict[str, Any], viec: str, *args: Any) -> None:
        """ghi một dấu xử lý của tin (note_decision / note_chi_ghi) vào sổ CỦA CHAT đó, ở luồng log chat (thứ tự sau lần ghi tin —
        cùng pool một worker). Không chờ, không bao giờ ném."""
        try:
            mid = str(m.get("message_id") or "")
            pool = self.__dict__.get("_chat_log_pool")
            # pool chưa có = tiến trình này chưa ghi tin nào vào sổ chat (dấu luôn đi SAU lần ghi tin) → không có gì để đánh dấu; cũng giữ
            # các test thay _chat_log_submit bằng hàm giả không chạm sổ chat thật
            if not mid or pool is None:
                return

            def ghi(chat=m.get("chat_id"), loai=m.get("chat_type")) -> None:
                try:
                    log = self._chat_log_for(chat, loai)
                    if log is not None:
                        getattr(log, viec)(mid, *args)
                except Exception as exc:  # noqa: BLE001
                    self._log.warning("chat meta %s failed (non-fatal): %s", viec, exc)
            pool.submit(ghi)
        except Exception as exc:  # noqa: BLE001
            self._log.warning("chat meta %s failed (non-fatal): %s", viec, exc)

    async def _group_name_for(self, chat_id: str) -> str:
        """Tên nhóm cho nguồn tin: channel_directory → nhớ tạm (6 giờ; hỏng thì 10 phút) → get_group_info (hạn ngắn)."""
        name = self._directory_group_name(chat_id)
        if name:
            return name
        cache = self.__dict__.setdefault("_group_info_cache", {})
        hit = cache.get(chat_id)
        now = time.monotonic()
        if hit and now - hit[1] < (GROUP_NAME_TTL_S if hit[0] else 600):
            return hit[0] or chat_id
        name = None
        try:
            info = await self.transport.request({"op": "get_group_info", "thread_id": chat_id}, timeout=GROUP_INFO_TIMEOUT_S)
            if info.get("ok"):
                name = (info.get("info") or {}).get("name") or None
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        cache[chat_id] = (name, now)
        if len(cache) > 2000:
            for k in [k for k, v in cache.items() if now - v[1] > GROUP_NAME_TTL_S]:
                del cache[k]
        return name or chat_id

    # ------------------------------------------------------------------
    # Nhóm dùng chung một phiên khi Hermes đang bận (H-1, kiểm bằng Hermes THẬT: tests/test_hermes_busy.py)
    # ------------------------------------------------------------------

    def _can_merge_text_debounce_events(self, existing, event) -> bool:
        """Hermes (base.py _queue_text_debounce) chỉ gộp tin chờ CÙNG người gửi — trong nhóm dùng chung một phiên, tới người thứ
        ba là tin bị BỎ (câu hỏi có tag của người thứ 4 không bao giờ tới trợ lý). Mỗi tin của plugin đã mang khối
        khối ngữ cảnh ghi sender_id / sender_name riêng, nên gộp tin nhiều người CÙNG nhóm CÙNG phiên không mất ai nói gì.
        Gộp thì chính sách trả lời của tin sống sót = HOẶC của hai tin (có một câu hỏi có tag là lượt đó được trả lời)."""
        try:
            same = bool(super()._can_merge_text_debounce_events(existing, event))
        except AttributeError:
            same = False
        if not same:
            a, b = getattr(existing, "source", None), getattr(event, "source", None)
            same = (a is not None and b is not None and str(getattr(a, "chat_type", "")) == "group"
                    and str(getattr(a, "chat_id", "")) == str(getattr(b, "chat_id", ""))
                    and getattr(a, "thread_id", None) == getattr(b, "thread_id", None))
        if same:
            ra, rb = self._turn_record(existing), self._turn_record(event)
            if ra is not None and rb is not None and ra is not rb and rb["reply_allowed"] and not ra["reply_allowed"]:
                # tin sống sót vốn phải im, tin gộp vào được trả lời → cả lượt được trả lời, trích / tag theo tin ĐÃ GỌI trợ lý
                ra.update(reply_allowed=True, turn=rb["turn"], typing=None)
        return same

    async def _process_message_background(self, event, session_key):
        """áp chính sách trả lời / im của CHÍNH tin này cho cả lượt (kể cả lượt tin chờ Hermes chạy trong tác vụ con của lượt
        trước — trước đây thừa hưởng chính sách lượt trước: lượt im + câu hỏi có tag → câu trả lời bị nuốt; ngược lại → trợ lý lên
        tiếng ở tin phải im).
        sự kiện NỘI BỘ của gateway (lượt đánh thức Kanban — gateway/wake.py, internal=True) không qua chính sách trước
        LLM; xếp hàng sau một lượt im thì không được thừa hưởng cổng im đó (câu trả lời trợ lý điều phối gửi về nhóm bị nuốt) → None = gửi được."""
        rec = self._turn_record(event)
        if rec is not None:
            self._index_turn(event, rec)   # tin gộp có thể đã đổi message_id sang tin sau cùng → sổ phải trỏ về bản ghi đã gộp
            self._remember_turn_policy(session_key, rec["reply_allowed"])
        with self._turn_scope(event) as giu_go:
            try:
                return await super()._process_message_background(event, session_key)
            finally:
                if giu_go is not None:
                    self._log.info("typing giữ — lượt nhóm chưa được gọi chat=%s bỏ=%d lần gõ, %s (%.1fs)", giu_go["chat"],
                                giu_go["bo"], "đã mở sau tin đầu tiên" if giu_go["mo"] else "không tin nào ra",
                                time.monotonic() - giu_go["t0"])

    # ---- Chính sách gắn với TỪNG TIN ------------------------------------------------------------------------------------------
    # Hermes ≥ 1.0 chạy lượt trong tác vụ của kho phiên, trên sự kiện DỰNG LẠI từ bản ghi bền (gateway/session_envelope.py): thuộc tính riêng
    # mất, MessageEvent.metadata thì bị từ chối ngay từ cửa (tin không tới trợ lý), và ngữ cảnh (ContextVar) là của tin đã khởi động
    # tác vụ đó chứ không phải của tin đang chạy. Vì vậy chính sách nằm trong sổ của adapter, tra theo (chat, mã tin), và được đặt lại ở
    # mọi cửa của lượt: _process_message_background (tin đầu), claim_admission_turn (tác vụ kho phiên), gửi câu trả lời, gõ.

    def _register_turn(self, event, *, reply_allowed: bool, turn: Dict[str, Any]) -> Dict[str, Any]:
        rec = {"reply_allowed": bool(reply_allowed), "turn": turn, "typing": None}
        event._chat_bridge_turn = rec
        self._index_turn(event, rec)
        return rec

    def _index_turn(self, event, rec: Dict[str, Any]) -> None:
        src = getattr(event, "source", None)
        mid = str(getattr(event, "message_id", None) or "")
        if mid:
            so = self.__dict__.setdefault("_turn_records", OrderedDict())
            khoa = (str(getattr(src, "chat_id", "") or ""), mid)
            so[khoa] = rec
            so.move_to_end(khoa)
            while len(so) > TURN_RECORDS_MAX:
                so.popitem(last=False)

    def _turn_record(self, event) -> Optional[Dict[str, Any]]:
        """Bản ghi chính sách của tin mở lượt; None = tin không qua cửa nhận của adapter (nội bộ, hoặc dựng lại sau khi tiến trình chết)."""
        rec = getattr(event, "_chat_bridge_turn", None)
        if isinstance(rec, dict):
            return rec
        mid = str(getattr(event, "message_id", None) or "")
        if not mid or getattr(event, "internal", False):
            return None
        chat = str(getattr(getattr(event, "source", None), "chat_id", "") or "")
        return self.__dict__.get("_turn_records", {}).get((chat, mid))

    def _turn_policy_for(self, event):
        """(đặt lại ngữ cảnh?, được nói?, _TURN) cho một sự kiện. Được nói: True / False / None (None = gửi chủ động, không cổng)."""
        rec = self._turn_record(event)
        if rec is not None:
            return True, rec["reply_allowed"], rec["turn"]
        nhom = str(getattr(getattr(event, "source", None), "chat_type", "") or "") == "group"
        if getattr(event, "internal", False):
            if str(getattr(event, "text", "") or "").strip():
                return True, None, None      # đánh thức Kanban…: không thừa hưởng cổng im của lượt khác
            # Hermes CHẠY TIẾP lượt bị ngắt khi gateway chết (sự kiện nội bộ chữ rỗng, nguồn dựng lại từ origin). Áp lại chính sách
            # của lượt bị ngắt (nhớ qua file); không biết thì nhóm IM, DM được nói.
            truoc = self._previous_turn_policy(self._event_session_key(event))
            return True, truoc if truoc is not None else (False if nhom else None), None
        goi = getattr(event, "reply_expected", None)
        if goi is False and nhom:
            # tin xếp hàng dựng lại sau khi tiến trình chết: không gọi trợ lý → im, trừ nhóm có luật trả lời cả tin không tag (dấu ở sổ chat)
            return True, self._logged_reply_allowed(event.source.chat_id, "group", event.message_id), None
        return goi is True, None, None       # sự kiện không qua cửa nhận của adapter và không nói gì: giữ ngữ cảnh đang có

    def _logged_reply_allowed(self, chat_id, chat_type, message_id) -> bool:
        """Chính sách đã cho trả lời tin này (dấu bền trong sổ chat)? Không biết / sổ lỗi → False (im)."""
        try:
            log = self._chat_log_for(str(chat_id), str(chat_type))
            return log is not None and log.decision(re.sub(r"-bu\d+$", "", str(message_id or ""))) == "process_reply"
        except Exception as exc:  # noqa: BLE001
            self._log.warning("không đọc được quyết định cũ chat=%s tin=%s: %s", chat_id, message_id, exc)
            return False

    @contextmanager
    def _turn_scope(self, event):
        """Đặt chính sách nói / im, luật trích + tag và cờ giữ gõ của CHÍNH tin này trong khối; trả cờ giữ gõ (None = gõ như thường)."""
        dat, duoc_noi, luot = self._turn_policy_for(event)
        rec, giu_go = self._turn_record(event), None
        if rec is not None:
            # một cờ cho mọi tác vụ của lượt (gõ ở tác vụ này, gửi ở tác vụ kia)
            giu_go = rec["typing"] = rec["typing"] or self._hold_typing_for_turn(event, rec["reply_allowed"])
        tokens = [(_TURN_TYPING, _TURN_TYPING.set(giu_go))]   # luôn đặt (kể cả None): không thừa hưởng cờ giữ gõ của lượt trước
        if dat:
            tokens.append((self._outbound_allowed, self._outbound_allowed.set(duoc_noi)))
            tokens.append((_TURN, _TURN.set(luot)))
        try:
            yield giu_go
        finally:
            for var, tok in reversed(tokens):
                try:
                    var.reset(tok)
                except ValueError:
                    pass

    def claim_admission_turn(self, event, raw_message):
        """Móc của Hermes ≥ 1.0 (gateway/session_ingress.py `_adapter_turn`): phạm vi theo TỪNG tin cho lượt chạy trong tác vụ kho phiên —
        một tác vụ chạy lần lượt mọi tin của phiên, nên không được thừa hưởng chính sách của tin đã khởi động nó."""
        rec = self._turn_record(event)
        if rec is not None:
            try:
                self._remember_turn_policy(self._event_session_key(event), rec["reply_allowed"])
            except Exception as exc:  # noqa: BLE001 — sổ phụ cho lần chết sau, không được làm hỏng lượt
                self._log.warning("không nhớ được chính sách lượt (%s)", type(exc).__name__)
        return self._turn_scope(event)

    # Hermes ≥ 1.0: câu trả lời của tin tới lúc phiên BẬN do một tác vụ khác gửi (dispatch_shared_busy → deliver_response) — tác vụ đó sinh
    # ra từ bộ hẹn giờ gộp tin, ngữ cảnh là của tin CUỐI được gộp. Đặt lại theo đúng sự kiện được gửi.
    async def _send_final_text(self, event, *args, **kwargs):
        with self._turn_scope(event):
            return await super()._send_final_text(event, *args, **kwargs)

    async def _deliver_attachments(self, event, *args, **kwargs):
        with self._turn_scope(event):
            return await super()._deliver_attachments(event, *args, **kwargs)

    async def _notify_turn_error(self, event, *args, **kwargs):
        with self._turn_scope(event):
            return await super()._notify_turn_error(event, *args, **kwargs)

    def _start_typing_refresh(self, event, *args, **kwargs):
        with self._turn_scope(event):   # tác vụ gõ chép ngữ cảnh lúc tạo
            return super()._start_typing_refresh(event, *args, **kwargs)

    def _hold_typing_for_turn(self, event, duoc_noi: bool) -> Optional[Dict[str, Any]]:
        """cờ giữ gõ cho lượt nhóm ĐƯỢC NÓI mà tin không gọi tới trợ lý (reply_expected is False), None = gõ như cũ.
        Lượt im không cần (send_typing đã bỏ khi _outbound_allowed=False); DM, tin có tag / trích / implicit, sự kiện nội bộ: None."""
        if not duoc_noi or TYPING_UNADDRESSED == "always":
            return None
        src = getattr(event, "source", None)
        if str(getattr(src, "chat_type", "") or "") != "group" or getattr(event, "reply_expected", None) is not False:
            return None
        return {"a": id(self), "chat": str(getattr(src, "chat_id", "") or ""), "giu": True, "bo": 0, "mo": False,
                "t0": time.monotonic()}

    def _turn_policy_book(self) -> Dict[str, Any]:
        """sổ {session_key: [được nói?, lúc ghi]} của lượt GẦN NHẤT mỗi phiên — nạp từ file một lần (sống qua lần gateway chết)."""
        global _TURN_POLICY_AT_START
        so = self.__dict__.get("_turn_policies")
        if so is None:
            so = {}
            try:
                du_lieu = json.loads(self._turn_policy_path().read_text(encoding="utf-8"))
                if isinstance(du_lieu, dict):
                    so = {str(k): v for k, v in du_lieu.items() if isinstance(v, list) and len(v) == 2}
            except (OSError, ValueError):
                pass
            self._turn_policies = so
            if _TURN_POLICY_AT_START is None:   # lần nạp đầu của tiến trình — chưa lượt nào của tiến trình này ghi vào
                _TURN_POLICY_AT_START = {k: list(v) for k, v in so.items()}
        return so

    def _turn_policy_before_start(self, chat_id: str) -> Optional[bool]:
        """chính sách lượt gần nhất của chat này lúc gateway TRƯỚC chết (None = không rõ)."""
        self._turn_policy_book()
        c = str(chat_id)
        trung = [v for k, v in (_TURN_POLICY_AT_START or {}).items() if k.endswith(f":{c}") or f":{c}:" in k]
        if not trung:
            return None
        return bool(max(trung, key=lambda v: float(v[1] or 0))[0])

    def _remember_turn_policy(self, session_key: str, duoc_noi: bool) -> None:
        """Ghi chính sách của lượt sắp chạy (chỉ ghi file khi ĐỔI — ambient liên tục không ghi lại). Hỏng ghi không được làm hỏng lượt."""
        try:
            so = self._turn_policy_book()
            cu = so.get(str(session_key))
            if cu is not None and bool(cu[0]) == duoc_noi:
                return
            moc = time.time()
            so[str(session_key)] = [duoc_noi, moc]
            for k in [k for k, v in so.items() if moc - float(v[1] or 0) > TURN_POLICY_KEEP_S]:
                del so[k]
            p = self._turn_policy_path()
            tam = p.with_name(f".{p.name}.{os.getpid()}.tmp")
            tam.write_text(json.dumps(so), encoding="utf-8")
            os.replace(tam, p)
        except Exception as exc:  # noqa: BLE001
            self._log.warning("không ghi được sổ chính sách lượt (C-1): %s", exc)

    def _previous_turn_policy(self, session_key: str) -> Optional[bool]:
        v = self._turn_policy_book().get(str(session_key))
        return bool(v[0]) if v is not None else None

    def _group_context_for(self, chat_id: str) -> str:
        """shared (mặc định) | per_user cho một nhóm — xem GROUP_SHARED_THREAD."""
        overrides = getattr(self, "_group_context_overrides", None) or {}
        return overrides.get(str(chat_id)) or getattr(self, "_group_context", "shared")

    def _inbound_view(self, m: Dict[str, Any]) -> "types.SimpleNamespace":
        """Phần THUẦN của _process_message trước chính sách: chữ của lượt (kèm tiền tố trích dẫn), tín hiệu gọi tên, sự kiện cho
        ``IngressPolicy.decide``. MỘT chỗ dựng — bộ gộp ảnh + chữ quyết "có giữ ảnh không" bằng đúng sự kiện này."""
        chat_id = str(m.get("chat_id", ""))
        chat_type = str(m.get("chat_type", "dm"))
        sender_id = str(m.get("sender_id", ""))
        text = str(m.get("text", "")).strip()
        # Keep deterministic Hermes slash commands at the start of the event.
        # Prefixing `/new` or `/sethome` turns it into an ordinary model prompt.
        # trong NHÓM (một phiên dùng chung) chỉ người quản trị được lệnh điều khiển gateway — thành viên thường gõ
        # /new là xoá ngữ cảnh của cả nhóm, /stop là giết câu trả lời của người khác. Với họ "/..." là chữ thường.
        gateway_control = chat_type != "group" or self._is_group_admin(sender_id)
        is_slash_command = text.startswith("/") and gateway_control
        media = m.get("media") or []
        has_text = _policy_has_text(m)   # tính từ chữ gốc TRƯỚC khi chèn chuỗi giữ chỗ / trích dẫn
        if not text:
            text = f"[{media[0].get('type', 'attachment')}]" if media else "[empty message]"

        # Surface reply-quote context (same convention as the Bot API adapter).
        quote = m.get("quote") or {}
        quoted_text = str(quote.get("msg", "")).strip()
        # Trích ẢNH / FILE: msg rỗng — nội dung nằm ở chú thích / tên file (sidecar quoteAttachInfo). Thiếu bước này thì
        # người dùng trích một ảnh để hỏi mà trợ lý không biết ảnh nào.
        if not quoted_text and quote.get("attach_kind"):
            quoted_text = f"[{quote.get('attach_kind')}] {str(quote.get('attach_title') or '').strip()}".strip()
        reply_to_id = str(quote.get("message_id", "")) or None
        quoted_global_id = str(quote.get("global_msg_id", "") or "").strip()
        if quoted_text and not is_slash_command:
            owner = str(quote.get("owner_id", ""))
            if owner and owner == str(getattr(self, "_self_id", "") or ""):
                owner = self._platform_env("ASSISTANT_NAME", "") or "trợ lý"   # tên trợ lý hiện trong câu "[Reply to tin nhắn của …]"
            prefix = f"[Reply to tin nhắn của {owner}]" if owner else "[Reply to tin nhắn]"
            text = f"{prefix}:\n\"{quoted_text}\"\n\n{text}"

        was_mentioned = bool(m.get("was_mentioned"))
        implicit_mention = bool(m.get("implicit_mention"))
        reply_to_assistant = bool(
            quote and str(quote.get("owner_id", "")) == str(self._self_id or "")
        )
        policy = {
            "chat_id": chat_id,
            "chat_type": chat_type,
            "sender_id": sender_id,
            "text": text,
            "was_mentioned": was_mentioned,
            "implicit_mention": implicit_mention,
            "reply_to_self": reply_to_assistant,
            "has_media": bool(media),
            "has_text": has_text,
            "message_kind": _policy_message_kind(m),
        }
        return types.SimpleNamespace(text=text, gateway_control=gateway_control, is_slash_command=is_slash_command, media=media,
                                     quote=quote, quoted_text=quoted_text, reply_to_id=reply_to_id, quoted_global_id=quoted_global_id,
                                     was_mentioned=was_mentioned, implicit_mention=implicit_mention, reply_to_assistant=reply_to_assistant,
                                     policy=policy)

    async def _process_message(self, m: Dict[str, Any], *, captured: bool = False) -> None:
        chat_id = str(m.get("chat_id", ""))
        chat_type = str(m.get("chat_type", "dm"))
        sender_id = str(m.get("sender_id", ""))
        sender_name = str(m.get("sender_name", "")) or sender_id
        message_id = m.get("message_id") or None
        # tin gộp (ảnh trần + tin chữ của cùng người gửi) — các tin trước tin gốc nằm ở khoá riêng; cờ gọi tên = HOẶC của mọi tin
        gop_truoc = [p for p in (m.get(_itm_lib.PARTS_KEY) or []) if isinstance(p, dict)]
        lan_gui = m.get(_sb_lib.SEND_KEY) if gop_truoc and isinstance(m.get(_sb_lib.SEND_KEY), dict) else None
        if gop_truoc:
            m = dict(m)
            for k in ("was_mentioned", "implicit_mention"):
                m[k] = any(bool(p.get(k)) for p in [*gop_truoc, m])

        is_direct = chat_type in {"dm", "direct", "user"}
        if chat_type == "group":
            if not self._group_chat_ids or chat_id not in self._group_chat_ids:
                self._log.debug("dropping unrouted group chat %s", chat_id)
                return
            self._group_chat_ids.add(chat_id)
        elif is_direct:
            if chat_id not in self._direct_chat_ids:
                self._log.debug("dropping non-allowlisted DM %s", chat_id)
                return
        else:
            self._log.debug("dropping unsupported chat type %s for %s", chat_type, chat_id)
            return

        if m.get("is_self") and not self.self_listen:
            return

        # Deterministic media capture + chat log are transport-side and precede the pre-LLM policy: ambient
        # reports must reach the capture service even when the policy skips the model. Normally done in _dispatch_inbound the moment the
        # message arrives; direct callers get it here.
        if not captured:
            self._remember_reaction_target(m)
            self._capture_inbound(m)

        # Access control (only when an allowlist is configured).
        if not self.allow_all and self.allowed_users:
            if sender_id not in self.allowed_users and chat_id not in self.allowed_users:
                self._log.info("dropping message from unauthorized sender %s", sender_id)
                return

        v = self._inbound_view(m)
        text, gateway_control, is_slash_command, media = v.text, v.gateway_control, v.is_slash_command, v.media
        quote, quoted_text, reply_to_id, quoted_global_id = v.quote, v.quoted_text, v.reply_to_id, v.quoted_global_id
        was_mentioned, implicit_mention, reply_to_assistant = v.was_mentioned, v.implicit_mention, v.reply_to_assistant
        policy_event = v.policy
        phan_views: List[Any] = []
        if gop_truoc:
            phan_views = [self._inbound_view(p) for p in gop_truoc]
            reply_to_assistant = reply_to_assistant or any(pv.reply_to_assistant for pv in phan_views)
            # tin gộp CÓ ảnh: chính sách thấy loại "image" + có tệp (không để tin gộp lọt sang luật "chữ" lỏng hơn luật ảnh)
            loai_gop = "image"
            if lan_gui:   # một lần gửi: có ảnh = "image"; không ảnh thì theo loại tệp; chỉ chữ = "text"
                loai_cac = [pv.policy["message_kind"] for pv in phan_views] + [v.policy["message_kind"]]
                loai_gop = next((k for k in ("image", "video", "file", "voice") if k in loai_cac), loai_cac[-1])
            policy_event = dict(policy_event, reply_to_self=reply_to_assistant, message_kind=loai_gop,
                                has_media=bool(not lan_gui or policy_event["has_media"] or any(pv.policy["has_media"] for pv in phan_views)),
                                has_text=bool(policy_event["has_text"]) or any(pv.policy["has_text"] for pv in phan_views))
        decision = self._ingress_policy.decide(policy_event)
        if gop_truoc and self._image_text_merge_weaker(decision, [pv.policy for pv in phan_views] + [v.policy]):
            # chốt "quyết định gộp không được yếu hơn" (spec §4.4): tin gộp bị quyết kém hơn một tin lẻ → xử lý TỪNG tin như chưa có tính năng
            self._log.info("image-text merge chat=%s released=%d reason=weaker-decision", chat_id, len(gop_truoc) + 1)
            goc = {k: val for k, val in m.items() if k not in (_itm_lib.PARTS_KEY, _sb_lib.SEND_KEY)}
            for phan in [*gop_truoc, goc]:
                await self._process_message(phan, captured=True)
            return
        # dấu "chính sách đã quyết gọi mô hình" cho bộ xử lý bù (features/reply_recovery.py) — tin bị bỏ qua có chủ ý không bao giờ bị phát lại
        self._chat_log_note(m, "note_decision", decision.action, decision.rule_name, bool(decision.call_llm))
        for phan in gop_truoc:   # mỗi tin trong lượt gộp một dấu riêng — bộ xử lý bù không coi ảnh đã gộp là tin sót
            self._chat_log_note(phan, "note_decision", decision.action, decision.rule_name, bool(decision.call_llm))
        strip_media = bool(getattr(decision, "strip_media", False)) and decision.call_llm
        self._log.info(
            "ingress decision chat=%s action=%s rule=%s%s",
            chat_id,
            decision.action,
            decision.rule_name or "<default>",
            " strip_media=1" if strip_media else "",
        )
        if not decision.call_llm:
            return
        if lan_gui:   # một lần gửi: các phần theo thứ tự gửi, mỗi phần trước tin gốc một dòng mã tin riêng
            text = _sb_lib.turn_text(
                [*(_sb_lib.TurnPart(self._send_batch_part_kind(p), str(p.get("message_id") or ""), pv.text) for p, pv in zip(gop_truoc, phan_views)),
                 _sb_lib.TurnPart(self._send_batch_part_kind(m), str(message_id or ""), text)],
                _reply_recovery_lib.message_id_line, lan_gui.get("total"))
            m = dict(m, media=_itm_lib.all_media(m))
        elif gop_truoc:   # chữ của lượt = các tin theo thứ tự, mỗi tin trước tin gốc một dòng mã tin riêng (bộ xử lý bù dò theo dòng đó)
            cfg_gop = self._image_text_merge_config()
            text = _itm_lib.turn_text(
                [*(_itm_lib.TurnPart(self._image_text_merge_part_kind(p), str(p.get("message_id") or ""), p.get("ts"), pv.text)
                   for p, pv in zip(gop_truoc, phan_views)),
                 _itm_lib.TurnPart(self._image_text_merge_part_kind(m), str(message_id or ""), m.get("ts"), text)],
                _reply_recovery_lib.message_id_line, cfg_gop.utc_offset if cfg_gop is not None else None)
            m = dict(m, media=_itm_lib.all_media(m))   # bỏ tệp đính kèm (strip_media) + raw_message: tệp của CẢ lượt
        raw_message = m
        if strip_media:   # lượt chạy trên PHẦN CHỮ — không đường dẫn tệp nào tới mô hình (chữ, raw_message), không tải tin thoại
            text, con_sot = _strip_attachments(text, m)
            if con_sot:
                self._log.warning("strip_media could not remove every attachment URL chat=%s rule=%s — skipped (fail-closed)",
                               chat_id, decision.rule_name or "<default>")
                return
            raw_message = dict(m, media=[], text=_strip_attachments(str(m.get("text") or ""), m)[0])

        # Tin thoại → tải tệp vào cache, giao sự kiện VOICE: gateway chép chữ theo khối `stt` của profile.
        voice_type, voice_paths, voice_mimes = MessageType.TEXT, [], []
        if not strip_media and (voice := _voice_url(m)):
            for item in m.get("media") or []:
                url = str((item or {}).get("url") or "") if isinstance(item, dict) else ""
                if url:
                    text = text.replace(url, "")
            text = text.strip()
            try:
                if _cache_audio_from_url is None:
                    raise RuntimeError("gateway thiếu cache_audio_from_url")
                ext = _voice_ext(voice)
                voice_paths = [await _cache_audio_from_url(voice, ext=ext)]
                voice_mimes = [_VOICE_MIME[ext]]
                voice_type = getattr(MessageType, "VOICE", MessageType.TEXT)
                text = text or "[Tin thoại]"
            except Exception as exc:  # noqa: BLE001 — tải hỏng không được làm rơi tin
                self._log.warning("không tải được tin thoại chat=%s (%s)", chat_id, type(exc).__name__)
                text = (text + "\n" if text else "") + VOICE_FETCH_FAILED_TEXT

        # Ảnh / tệp kênh đánh dấu "cầu nối tự tải" (liên kết ký của kênh — mô hình tự tải thì bị chặn): tải ở đây, sau quyết định chính sách
        # và sau strip_media (nhóm không cho đọc → không tải), cho MỌI tệp của lượt (m["media"] đã gộp các phần).
        if not strip_media and not voice_paths and (can_tai := _af_lib.bridge_items(m.get("media") or [])):
            text, voice_type, voice_paths, voice_mimes = await self._localize_attachments(chat_id, text, can_tai)

        # Group name comes straight from message data (upstream @2026.8.1
        # inbound normalisation) — no getGroupInfo round-trip per message.
        chat_name = str(m.get("group_name") or "") or chat_id
        if chat_type == "group" and chat_name == chat_id:
            chat_name = await self._group_name_for(chat_id)

        group_context = self._group_context_for(chat_id) if chat_type == "group" else None
        shared = group_context == "shared"
        source_obj = self.build_source(
            chat_id=chat_id,
            chat_type=chat_type,
            user_id=sender_id,
            user_name=sender_name,
            chat_name=chat_name,
            thread_id=GROUP_SHARED_THREAD if shared else None,
            # thread chung "nhom" nằm TRONG nhóm chat_id. Kanban notifier của Hermes không giao báo / đánh thức cho
            # đăng ký kiểu thread thiếu parent_chat_id (kanban_create lấy parent từ nguồn phiên) → neo parent = chính nhóm. Không
            # đổi khoá phiên (gateway/session.py không dùng parent_chat_id trong build_session_key).
            parent_chat_id=chat_id if shared else None,
        )

        # Make routing signals visible to the model: workspace policies cannot otherwise tell a mentioned message from an ambient one.
        # (Không gắn gì vào MessageEvent.metadata: Hermes ≥ 1.0 từ chối cả tin — chính sách theo tin nằm ở _register_turn.)
        tra_quote, tra_tags = self._reply_style(m, decision, chat_type)
        context_prefix = (
            f"{self.context_header}\n"
            f"- chat_id: {chat_id}\n"
            f"- chat_type: {chat_type}\n"
            # Người GỬI tin: mô hình cần id để xác định đúng người
            f"- sender_id: {sender_id}\n"
            f"- sender_name: {' '.join(str(sender_name or '').split())[:80]}\n"
            f"- was_mentioned: {str(was_mentioned).lower()}\n"
            f"- implicit_mention: {str(implicit_mention).lower()}\n"
            f"- reply_to_assistant: {str(reply_to_assistant).lower()}\n"
            # cách gọi người gửi theo danh bạ (không có → không dòng: trợ lý gọi nguyên tên hiển thị, không đoán)
            + (f"- cach_goi: {cach_goi}\n" if (cach_goi := _CONTACT_TITLES.title_for(sender_id, self._plugin_root(), self._log)) else "")
            # (phân vai): vai người gửi đang giữ ở nhóm này + id người được TAG — trợ lý không phải đoán id
            + (f"- vai_tro: {vai_tro}\n" if (vai_tro := _role_of(chat_id, sender_id, self.roles_user_column, self._log)) else "")
            + (f"- mentions: {men}\n" if (men := _mentions_line(m, str(getattr(self, "_self_id", "") or ""))) else "")
            # nhóm quy định trích + tag khi trả lời → hệ thống tự làm ở câu trả lời đầu tiên; trợ lý không viết lại tag đó
            + (f"- tra_loi: {kieu}\n" if (kieu := _describe_reply_style(tra_quote, tra_tags)) else "")
            # (thả cảm xúc): id của CHÍNH tin này — trợ lý viết <react:like:id> (hoặc <react:like> cho tin đang trả lời)
            + (_reply_recovery_lib.message_id_line(message_id) + "\n" if message_id and str(message_id).isdigit() else "")
            # lượt gộp nhiều tin của cùng người gửi (mã tin của các tin trước nằm trong phần nội dung)
            + (f"- gop_tin: {len(gop_truoc) + 1}\n" if gop_truoc else "")
            # tin XỬ LÝ BÙ (phát lại sau sự cố) — giờ gửi gốc + lý do; dòng mã tin trên dựng bằng reply_recovery.message_id_line (bộ xử lý
            # bù đọc lại ĐÚNG dòng đó trong state.db để biết tin đã vào lượt)
            + (f"- xu_ly_bu: {bu}\n" if (bu := m.get("_xu_ly_bu")) else "")
            + (f"- reply_to_message_id: {quoted_global_id}\n" if quote and quoted_global_id else "")
            + (f"- group_context: {group_context}\n" if group_context else "")
            + "[Nội dung tin nhắn]"
        )
        if not is_slash_command:
            text = f"{context_prefix}\n{text}"

        event_obj = MessageEvent(
            text=text,
            message_type=voice_type,
            media_urls=voice_paths,
            media_types=voice_mimes,
            source=source_obj,
            raw_message=raw_message,
            # tin phát lại mang mã riêng: Hermes ≥ 1.0 coi mã đã nhận là gửi trùng và bỏ qua (mã gốc vẫn nằm trong khối ngữ cảnh + luật trích)
            message_id=f"{message_id}-bu{m['_xu_ly_bu_lan']}" if m.get("_xu_ly_bu_lan") else message_id,
            reply_to_message_id=reply_to_id,
            reply_to_text=quoted_text or None,
            reply_to_is_own_message=(
                str(quote.get("owner_id", "")) == str(self._self_id or "")
                if quote
                else False
            ),
        )
        if m.get("_xu_ly_bu_ts"):   # tin phát lại mang GIỜ GỬI gốc (Hermes ghi giờ đó vào lượt + nhãn giờ đầu tin)
            try:
                event_obj.timestamp = datetime.fromtimestamp(int(m["_xu_ly_bu_ts"]) / 1000.0)
            except Exception:  # noqa: BLE001
                pass
        if not gateway_control:
            try:   # trường của Hermes MessageEvent (base.py: allow_gateway_control); bản Hermes thiếu trường thì bỏ qua
                event_obj.allow_gateway_control = False
            except Exception:  # noqa: BLE001
                pass
        if voice_paths and voice_type != getattr(MessageType, "VOICE", None):
            # tệp cầu nối tự tải: KHÔNG chép nội dung vào chữ — thiếu cờ thì gateway ghi chú tệp chữ (.csv, .txt…) là "đã chép bên dưới"
            try:   # trường của Hermes MessageEvent (event.py: media_text_inlined)
                event_obj.media_text_inlined = [False] * len(voice_paths)
            except Exception:  # noqa: BLE001
                pass
        # Hermes ≥ 0.22 MessageEvent.reply_expected — "tin có gọi tới bot không". None (adapter không nói) = Hermes coi
        # như phải trả lời: trợ lý chọn im (NO_REPLY) với tin trò chuyện trong nhóm thì Hermes thay bằng câu tiếng Anh "The model returned
        # only a silence marker…" và chỉ còn chốt S-1 chặn câu đó. Nói rõ: nhóm = có tag / trích tin trợ lý / implicit; DM = có; lượt
        # chính sách cấm nói = không. Bản Hermes chưa có trường thì gán thuộc tính vô hại (Hermes không đọc).
        try:
            addressed = was_mentioned or implicit_mention or reply_to_assistant
            event_obj.reply_expected = bool(decision.reply_allowed) and (chat_type != "group" or addressed)
        except Exception:  # noqa: BLE001
            pass
        # Deterministic speech gate: the policy decides both whether the model
        # runs and whether that run may emit text/typing/attachments. Prompt
        # policy is defense in depth, not the enforcement mechanism.
        reply_allowed = decision.reply_allowed
        luot = {"a": id(self), "chat": chat_id, "mid": str(message_id or ""),
                "react": bool(getattr(decision, "react_allowed", reply_allowed)),
                "quote": tra_quote, "tags": tra_tags, "da_ap": False}
        self._register_turn(event_obj, reply_allowed=reply_allowed, turn=luot)
        policy_token = self._outbound_allowed.set(reply_allowed)
        luot_token = _TURN.set(luot)
        try:
            await self.handle_message(event_obj)
        finally:
            _TURN.reset(luot_token)
            self._outbound_allowed.reset(policy_token)

    # ------------------------------------------------------------------
    # Outbound
    # ------------------------------------------------------------------

    async def send(
        self,
        chat_id: str,
        content: str,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SendResult:
        xong = await self._intake_notice(chat_id, content)   # TRƯỚC cổng im: lượt im cũng phải báo được là cuộc chat đang hỏng
        if xong is not None:
            return xong
        legacy_media, content = _extract_legacy_file_media(content)
        content, cam_xuc = _split_reactions(content)   # token <react:…> không bao giờ ra chữ, kể cả lượt im
        if _is_silent_response(content) or self._outbound_allowed.get() is False:
            # Lượt IM mà luật chính sách ghi react_allowed (vd Tổ kỹ thuật: tin giao việc tag người khác) → vẫn thả cảm xúc, KHÔNG gửi chữ nào
            # (kể cả chữ dự phòng). Ngoài lượt / luật không cho → bỏ.
            luot = _turn_of(self, chat_id)
            cho = bool(cam_xuc and luot and luot["react"])
            if cho and self._outbound_block_reason(chat_id, "react") is None:
                await self._send_reactions(str(chat_id), cam_xuc)
            self._log.info(
                "suppressed outbound for ambient/silent turn chat=%s%s",
                chat_id, (f" (đã xử lý {len(cam_xuc)} cảm xúc)" if cho else f" (bỏ {len(cam_xuc)} cảm xúc)") if cam_xuc else "",
            )
            return SendResult(success=True, message_id=None)
        chan = self._outbound_block_reason(chat_id, "send")
        if chan is not None:   # cổng chặn chung của kênh (vd nhóm chỉ giám sát không nhận gì từ trợ lý)
            return self._send_failure(chan, retryable=False)
        if cam_xuc:   # thả cảm xúc thay cho tin "👍"; không thả được (chắc chắn chưa thả) mà không còn chữ → gửi chữ dự phòng như trước
            du_phong = await self._send_reactions(str(chat_id), cam_xuc)
            if not (content or "").strip() and not legacy_media:
                if not du_phong:
                    return SendResult(success=True, message_id=None)
                content = " ".join(du_phong)
        thread_type = "group" if str(chat_id) in self._group_chat_ids else "user"
        if content and _HERMES_RESTART_RECOVERED_RE.match(content):   # câu giao lại sau khi gateway chết — lượt gốc im thì giữ im
            truoc = self._turn_policy_before_start(chat_id)
            if truoc is False or (truoc is None and thread_type == "group"):
                self._log.warning("bỏ câu Hermes giao lại sau khi gateway chết — lượt gốc %s (C-1b) chat=%s: %.80s",
                               "IM" if truoc is False else "không rõ chính sách (nhóm → im)", chat_id,
                               _HERMES_RECOVERED_RE.sub("", content, count=1))
                return SendResult(success=True, message_id=None)
        if content and _HERMES_RECOVERED_RE.match(content):   # đầu "♻️ Recovered reply" của sổ giao nhận → tiếng Việt, giữ câu trả lời
            self._log.warning("Hermes redelivery (delivery ledger) chat=%s — rewrote English marker (S-2)", chat_id)
            content = _RECOVERED_PREFIX_TEXT + _HERMES_RECOVERED_RE.sub("", content, count=1)
        if thread_type == "group" and not legacy_media and _is_gateway_heartbeat(content):
            self._log.info("suppressed gateway heartbeat in group chat=%s", chat_id)
            return SendResult(success=True, message_id=None)
        if not legacy_media and _is_gateway_heartbeat(content):   # B: chat riêng — một câu tiếng Việt khi lượt quá ngưỡng
            vi_hb = self._dm_heartbeat_text(chat_id, content)
            if vi_hb is None:
                self._log.info("bỏ heartbeat dưới ngưỡng / đã báo trong lượt chat=%s: %.60s", chat_id, content)
                return SendResult(success=True, message_id=None)
            content = vi_hb
        if not legacy_media and _is_model_fallback_notice(content):   # C: chữ kỹ thuật, không vào chat — log cho vận hành
            self._log.warning("bỏ câu chuyển model dự phòng chat=%s: %.200s", chat_id, content)
            return SendResult(success=True, message_id=None)
        if thread_type == "group" and not legacy_media and _is_hermes_busy_chrome(content):
            self._log.info("suppressed Hermes busy notice in group chat=%s: %.60s", chat_id, content)
            return SendResult(success=True, message_id=None)
        if thread_type == "group" and not legacy_media and _is_kanban_ping(content):   # ping Kanban — trợ lý nhóm tự nói lại
            self._log.info("bỏ tin ping Kanban trong nhóm chat=%s: %.120s", chat_id, content)
            return SendResult(success=True, message_id=None)
        if thread_type == "group" and _HERMES_RESET_TAIL_RE.search(content or ""):
            self._log.info("cut Hermes auto-reset tail in group chat=%s", chat_id)
            content = _HERMES_RESET_TAIL_RE.sub("", content)
            if not content.strip() and not legacy_media:
                return SendResult(success=True, message_id=None)
        content = _HERMES_PLAIN_FALLBACK_RE.sub("", content or "", count=1)
        if (content or "").startswith(_HERMES_DELIVERY_FAILED_PREFIX):
            if thread_type == "group":
                self._log.warning("suppressed Hermes delivery-failure notice in group chat=%s", chat_id)
                return SendResult(success=True, message_id=None)
            content = _DELIVERY_FAILED_TEXT
        vi = _hermes_error_text(content, thread_type == "group") if not legacy_media else None
        if vi is not None:   # câu lỗi tiếng Anh + chi tiết nội bộ của base.py
            self._log.warning("rewrote Hermes error notice (%s) chat=%s: %.160s", thread_type, chat_id, content)
            content = vi
        mv = self._media_failure_text(chat_id, content) if not legacy_media else None
        if mv is not None:   # câu báo gửi file hỏng tiếng Anh của base.py
            self._log.warning("rewrote Hermes media-failure notice chat=%s: %.160s", chat_id, content)
            content = mv
        # SAU các bước đổi sang tiếng Việt (delivery-failed): câu Hermes nào plugin đã có bản tiếng Việt
        # cho nhóm thì nhóm vẫn được báo (vd file gửi hỏng); còn lại là chữ hệ thống thuần → chặn (test_attach_fail 5 ĐỎ khi đặt trước).
        if thread_type == "group" and not legacy_media and _is_hermes_system_notice(content, self._log):
            self._log.warning("suppressed Hermes system notice in group chat=%s (S-1): %.100s", chat_id, content)
            return SendResult(success=True, message_id=None)
        if content and not _is_kanban_ping(content):   # mã phiếu / chữ Kanban không vào chat (câu vẫn gửi)
            content, n_ma = _strip_task_ids(content)
            if n_ma:
                self._log.info("bỏ %d mã phiếu / chữ Kanban khỏi câu trả lời (T6b) chat=%s", n_ma, chat_id)
        trich = None
        tra = _turn_of(self, chat_id) if thread_type == "group" and vi is None and mv is None else None
        if tra and not tra["da_ap"] and (content or "").strip() and (tra["quote"] or tra["tags"]):
            # Trả lời trong nhóm có luật trích + tag: CHỈ câu trả lời đầu tiên của lượt — tag đặt đầu câu (bỏ người trợ lý đã tự
            # tag), đoạn đầu trích tin mở lượt. Đánh dấu đã áp khi đoạn đầu tới nơi (gửi hỏng thì lần gửi lại vẫn trích + tag).
            them = " ".join(f"<@{uid}:{ten}>" for uid, ten in tra["tags"] if f"<@{uid}:" not in content)
            if them:
                content = f"{them} {content.lstrip()}"
            # cụm tag đầu tin đứng MỘT dòng, nội dung (tiêu đề, danh sách…) bắt đầu ở đầu dòng sau
            content = _TAG_HEAD_RE.sub(lambda mo: mo.group(1) + "\n", content, count=1)
            trich = tra["mid"] if tra["quote"] and tra["mid"].isdigit() else None
        chunks = _split_message(content or "")
        if not chunks and not legacy_media:
            return SendResult(success=True, message_id=None)
        last_id = None
        delivered = 0
        blocked: Optional[str] = None
        for idx, chunk in enumerate(chunks, 1):
            q = trich if idx == 1 else None
            resp = await self._send_chunk(chat_id, thread_type, chunk, q)
            err = str(resp.get("error", resp)) if not resp.get("ok") else ""
            if err.startswith("BLOCKED_BY_GROUP_GUARD"):   # nội dung đoạn này không được vào nhóm: bỏ đoạn, gửi đoạn sau
                blocked = err
                self._log.warning("chunk %d/%d blocked by group guard chat=%s: %.200s", idx, len(chunks), chat_id, err)
                continue
            if err and not resp.get("timeout") and (delivered or _SEND_RETRYABLE_RE.search(err)):
                resp = await self._resend_chunk(chat_id, thread_type, chunk, err, q)
                err = str(resp.get("error", resp)) if not resp.get("ok") else ""
            if err:
                if delivered:
                    # đoạn trước đã tới nơi: báo hỏng là Hermes gửi lại CẢ câu (đoạn 1 hai lần + chữ tiếng Anh) — dừng, báo thành công
                    self._log.warning("chunk %d/%d failed after %d delivered chat=%s — stop, report delivered part: %.200s",
                                   idx, len(chunks), delivered, chat_id, err)
                    self._typing_after_outbound(str(chat_id))
                    return SendResult(success=True, message_id=last_id)
                return self._send_failure(err, retryable=bool(_SEND_RETRYABLE_RE.search(err)) and not resp.get("timeout"))
            delivered += 1
            if tra and (trich or tra["tags"]):
                tra["da_ap"] = True
            last_id = resp.get("msg_id") or last_id
        if chunks and not delivered and blocked and not legacy_media:
            return self._send_failure(blocked, retryable=False)
        for file_path in legacy_media:
            attachment = await self._send_local_attachment(chat_id, file_path)
            if not attachment.success:
                return attachment
            last_id = attachment.message_id or last_id
        self._typing_after_outbound(str(chat_id))
        return SendResult(success=True, message_id=last_id)

    async def _send_chunk(self, chat_id: str, thread_type: str, chunk: str, quote_msg_id: Optional[str] = None) -> Dict[str, Any]:
        """Một đoạn chữ qua sidecar (kèm msg_id tin cần TRÍCH nếu có); hết giờ / sidecar chết thành kết quả lỗi (không ném ra ngoài send())."""
        req: Dict[str, Any] = {"op": "send", "thread_id": str(chat_id), "type": thread_type, "message": chunk}
        if quote_msg_id:
            req["quote_msg_id"] = str(quote_msg_id)
        try:
            return await self.transport.request(req, timeout=SEND_TIMEOUT_S)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            return {"ok": False, "timeout": True,
                    "error": f"sidecar send timed out after {SEND_TIMEOUT_S}s — outcome unknown (may have been delivered)"}
        except Exception as exc:  # noqa: BLE001 — sidecar chết giữa chừng (ConnectionError) …
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}

    async def _resend_chunk(self, chat_id: str, thread_type: str, chunk: str, err: str,
                            quote_msg_id: Optional[str] = None) -> Dict[str, Any]:
        """Gửi lại một đoạn vừa hỏng. Lỗi thử-lại-được (sidecar đang khởi động lại / chưa nối / mạng): tối đa SEND_RECOVER_RETRIES
        lần, chờ 1,5 → 3 → 6 giây, trong SEND_RECOVER_WAIT_S. Lỗi khác (kênh từ chối…): thử lại đúng một lần."""
        het = time.monotonic() + SEND_RECOVER_WAIT_S
        delay = SEND_CHUNK_RETRY_DELAY_S
        lan = SEND_RECOVER_RETRIES if _SEND_RETRYABLE_RE.search(err) else 1
        resp: Dict[str, Any] = {"ok": False, "error": err}
        for i in range(lan):
            if i and time.monotonic() + delay > het:
                break
            await asyncio.sleep(delay)
            resp = await self._send_chunk(chat_id, thread_type, chunk, quote_msg_id)
            if resp.get("ok") or resp.get("timeout"):
                if resp.get("ok") and i:
                    self._log.info("chunk delivered on retry %d chat=%s", i + 1, chat_id)
                return resp
            if not _SEND_RETRYABLE_RE.search(str(resp.get("error", ""))):
                return resp
            delay *= 2
        return resp

    @staticmethod
    def _send_failure(error: str, *, retryable: bool) -> SendResult:
        try:
            return SendResult(success=False, error=error, retryable=retryable)
        except TypeError:   # SendResult cũ không có retryable
            r = SendResult(success=False, error=error)
            try:
                r.retryable = retryable
            except Exception:  # noqa: BLE001
                pass
            return r

    def _maybe_purge_chat_log(self, now: Optional[float] = None) -> bool:
        """dọn log chat mỗi ngày MỘT lần, ở luồng ghi log riêng (không chặn vòng sự kiện). TẮT mặc định
        (_chat_log_retention_days() = 0): công cụ khác có thể đọc lịch sử dài — bật = xoá vĩnh viễn, người vận hành quyết.
        Nhiều adapter trong một tiến trình cùng một sổ chat: chỉ adapter đầu tiên giành được _CHAT_LOG_PURGE_OWNER dọn."""
        global _CHAT_LOG_PURGE_OWNER
        days = self._chat_log_retention_days()
        if days <= 0:
            return False
        with _CHAT_LOG_PURGE_LOCK:
            if _CHAT_LOG_PURGE_OWNER is None:
                _CHAT_LOG_PURGE_OWNER = id(self)
            if _CHAT_LOG_PURGE_OWNER != id(self):
                return False
        now = time.time() if now is None else now
        last = self.__dict__.get("_last_chat_purge")
        if last is not None and now - last < 86400:
            return False
        self._last_chat_purge = now
        pool = self.__dict__.get("_chat_log_pool")
        if pool is None:
            pool = self._chat_log_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"{self.thread_name_prefix}-chat-log")

        def _purge() -> None:
            giu: Optional[frozenset] = None   # nhóm giu_mai_mai — không xoá tin nào của các nhóm này, ở mọi sổ
            try:
                router = self._chat_log_router()
                router.refresh()
                giu = router.keep_forever
                if router.blocked:
                    # trạng thái chặn (chat-log.json hỏng / thiếu từ đầu): không mở sổ nào — mở sổ mặc định là CREATE TABLE + đổi journal mode
                    self._log.info("chat log purge bỏ qua — sổ chat đang ở trạng thái chặn (xem cảnh báo sổ chat)")
                    log = None
                else:
                    log = self._ensure_chat_log()   # mở lười ở luồng log chat
                if log is not None:
                    self._log.info("chat log purge (>%d ngày): xoá %s tin", days, log.purge_old(days, giu_nhom=giu))
            except Exception as exc:  # noqa: BLE001
                self._log.warning("chat log purge failed: %s", exc)
            # chat-log.json: mỗi sổ riêng ĐÃ MỞ của khách cũng phải được dọn (một sổ hỏng không chặn sổ khác)
            if giu is None:   # không đọc được luật (không biết nhóm nào giữ mãi) → không xoá gì ở sổ riêng
                return
            try:
                rieng = self._chat_log_open_private_sinks()
            except Exception as exc:  # noqa: BLE001
                self._log.warning("chat log purge: không liệt kê được sổ riêng: %s", exc)
                return
            for k, log in enumerate(rieng, 1):
                try:
                    self._log.info("chat log purge (>%d ngày) sổ riêng #%d: xoá %s tin", days, k,
                                log.purge_old(days, giu_nhom=giu))
                except Exception as exc:  # noqa: BLE001
                    self._log.warning("chat log purge sổ riêng #%d failed: %s", k, exc)
        pool.submit(_purge)
        return True

    # ---- XỬ LÝ BÙ ----------------------------------------------------------------------------
    # Mô hình trục trặc rồi hoạt động lại thì dò sổ chat để làm nốt phần việc bị sót. Nhóm khai trong reply-recovery.json (tên cũ xu-ly-bu.json): mỗi chu kỳ tìm tin mô hình LẼ RA phải xử lý mà sổ phiên Hermes không có
    # lượt hoàn tất (reply_recovery.classify) rồi — che_do "phat_lai" (mode "replay") — đưa tin vào lại hàng đợi của chính nhóm đó (cùng phiên, cùng chính
    # sách, cùng chốt chặn gửi), kèm dòng "- xu_ly_bu:" (giờ gửi gốc + lý do). che_do "do" (mode "dry_run") chỉ ghi log. Không có tệp = tắt.

    def _reply_recovery_config(self):
        """Cấu hình reply-recovery.json (tên cũ xu-ly-bu.json; biến tệp do lớp con khai) — đổi tệp tự nạp lại (mtime + cỡ). Không có tệp = None (tắt); hỏng = None + WARNING
        (tối đa 10 phút / lần) — không đoán, không chạy với cấu hình cũ."""
        p = _reply_recovery_lib.resolve_config_path(self._feature_env("reply_recovery_file"), self._plugin_root())
        try:
            st = p.stat()
        except FileNotFoundError:
            self._rr_sig, self._rr_cfg = None, None
            return None
        except OSError as exc:
            self._reply_recovery_warn("cfg", f"xử lý bù: không đọc được {p} ({exc}) — tắt")
            return None
        sig = (str(p), st.st_mtime_ns, st.st_size, st.st_ino)
        if self.__dict__.get("_rr_sig") == sig:
            return self.__dict__.get("_rr_cfg")
        try:
            cfg = _reply_recovery_lib.load_file(str(p))
        except Exception as exc:  # noqa: BLE001
            self._reply_recovery_warn("cfg", f"xử lý bù: {p} hỏng ({exc}) — tắt cho tới khi sửa")
            cfg = None
        else:
            self._log.info("xử lý bù: nạp %s — chế độ %s, %d nhóm", p, cfg.mode, len(cfg.groups))
        self._rr_sig, self._rr_cfg = sig, cfg
        return cfg

    def _reply_recovery_warn(self, khoa: str, noi_dung: str) -> None:
        da = self.__dict__.setdefault("_rr_warned", {})
        now = time.monotonic()
        if now - da.get(khoa, -1e9) >= CHAT_LOG_ROUTE_WARN_EVERY_S:
            da[khoa] = now
            self._log.warning("%s", noi_dung)

    def _busy_chats(self) -> set:
        """Nhóm đang có tin chờ trong hàng đợi của adapter hoặc phiên Hermes đang chạy / có tin chờ gộp — KHÔNG phát lại lúc này (tin có
        thể đang trên đường vào lượt). Khoá phiên Hermes dạng "...:group:<id>[:thread]" (nhạy phiên bản: thiếu thuộc tính thì chỉ còn
        hàng đợi của adapter + thời gian chờ của cấu hình)."""
        ban = {str(c) for c, q in (self.__dict__.get("_inbound_queues") or {}).items() if q.qsize()}
        gop = self.__dict__.get("_itm")
        if gop is not None:   # ảnh đang được giữ chờ tin chữ — sắp vào lượt
            ban |= {str(c) for c in gop.held_chats()}
        for ten in ("_active_sessions", "_pending_messages"):
            try:
                khoa = list((getattr(self, ten, None) or {}).keys())
            except Exception:  # noqa: BLE001
                continue
            for k in khoa:
                mm = re.search(r":group:(-?\d+)(?::|$)", str(k))
                if mm:
                    ban.add(mm.group(1))
        return ban

    def _maybe_reply_recovery(self, now: Optional[float] = None) -> bool:
        """Gọi từ vòng outbox (3 giây / lần): tới hạn chu kỳ thì chạy MỘT lượt quét (không chồng lượt). Lần đầu chờ một chu kỳ mặc định sau
        khi khởi động — để Hermes chạy tiếp lượt dở và tin lấy bù I-1 về trước. Đọc tệp cấu hình chỉ khi tới hạn."""
        now = time.time() if now is None else now
        lan_sau = self.__dict__.get("_rr_next_at")
        if lan_sau is None:
            self._rr_next_at = now + REPLY_RECOVERY_START_DELAY_S
            return False
        if now < lan_sau:
            return False
        t = self.__dict__.get("_rr_task")
        if t is not None and not t.done():
            return False
        cfg = self._reply_recovery_config()
        self._rr_next_at = now + (cfg.interval_s if cfg is not None else REPLY_RECOVERY_START_DELAY_S)
        if cfg is None or not cfg.groups:
            return False
        self._rr_task = asyncio.get_running_loop().create_task(self._reply_recovery_run(cfg, now))
        return True

    def _reply_recovery_scan(self, cfg, now: float, ban: set) -> Dict[str, Any]:
        """Ở LUỒNG LOG CHAT: mỗi nhóm của cấu hình → (LuaChon, sổ chat, [tin dựng lại để phát]). Sổ phiên Hermes mở CHỈ ĐỌC."""
        ket: Dict[str, Any] = {}
        for chat, state_db in cfg.groups.items():
            try:
                log = self._chat_log_for(chat, "group")
                if log is None:
                    self._reply_recovery_warn(f"so-{chat}", f"xử lý bù: nhóm {chat} không có sổ chat (chat-log.json db null / chặn) — bỏ qua")
                    continue
                # CHỈ tin của nền tảng này: nhóm sinh đôi (cách A) chung chat_id với kênh khác — tin của kênh này không phát lại sang kênh kia, và ngược lại
                rows = log.recovery_candidates(chat, int((now - cfg.max_age_s) * 1000), int((now - cfg.min_wait_s) * 1000),
                                               platform=self.platform_name)
                if not rows:
                    continue
                conn = _reply_recovery_lib.open_state_db(state_db)
                try:
                    lc = _reply_recovery_lib.select_replays(
                        rows, lambda d, conn=conn, chat=chat: _reply_recovery_lib.classify(conn, chat, d["msg_id"], now, cfg.min_wait_s, cfg.write_tools,
                                                                             sent_ms=d.get("ts")),
                        now, cfg, ban)
                finally:
                    conn.close()
                tin = []
                for d, kq in lc.replay:
                    m = json.loads(d.get("du_lieu") or "{}")
                    if not isinstance(m, dict) or str(m.get("chat_id") or "") != chat or str(m.get("message_id") or "") != d["msg_id"]:
                        continue
                    m.pop("recovered", None)
                    m["text"] = d.get("text") or ""
                    tin.append((d, kq, m))
                ket[chat] = (lc, log, tin)
            except Exception as exc:  # noqa: BLE001 — một nhóm hỏng (state.db khoá / thiếu) không chặn nhóm khác
                self._reply_recovery_warn(f"tim-{chat}", f"xử lý bù: quét nhóm {chat} lỗi: {type(exc).__name__}: {exc}")
        return ket

    # ---- Cuộc chat bị Hermes ≥ 1.0 tạm dừng (features/lost_turns.py) -----------------------------------------------------------

    def _maybe_release_lost_turns(self, *, ngay: bool = False) -> bool:
        """Tới nhịp (hoặc ``ngay``) thì chạy MỘT lượt mở lại, không chồng lượt. Hermes < 1.0: không làm gì."""
        if not _lost_turns_lib.supported(getattr(self, "gateway_runner", None)):
            return False
        now = time.monotonic()
        if not ngay and now < self.__dict__.setdefault("_lost_next_at", now + LOST_TURNS_EVERY_S):
            return False
        task = self.__dict__.get("_lost_task")
        if task is not None and not task.done():
            return False
        self._lost_next_at = now + LOST_TURNS_EVERY_S
        self._lost_task = asyncio.get_running_loop().create_task(self._release_lost_turns(), context=contextvars.Context())
        return True

    async def _release_lost_turns(self) -> None:
        try:
            lost = await _lost_turns_lib.release(self.gateway_runner, self.platform_name)
        except Exception as exc:  # noqa: BLE001
            self._log.warning("không tìm được cuộc chat bị tạm dừng: %s: %s", type(exc).__name__, exc)
            await self._alert_admin("lost-scan", f"⚠️ Không kiểm được cuộc chat nào đang bị tạm dừng ({type(exc).__name__}) — cần người xem log.")
            return
        da_bao = self.__dict__.setdefault("_lost_reported", set())
        lost = [x for x in lost if x.released or x.admission_id not in da_bao]
        if not lost:
            return
        cfg = self._reply_recovery_config()
        dong = []
        for x in lost:
            da_bao.add(x.admission_id)
            if not x.released:
                viec = "CHƯA mở lại được, nhóm này có thể đang im"
            elif x.answered:
                viec = "câu trả lời đã có, đang gửi nốt"
            elif cfg is not None and cfg.mode == "replay" and x.chat_id in cfg.groups:
                viec = "sẽ tự xử lý lại"
            elif x.reply_expected is False and not self._logged_reply_allowed(x.chat_id, x.chat_type, x.message_id):
                viec = "tin không gọi trợ lý, bỏ qua"
            else:
                viec = "đã nhắn người hỏi gửi lại" if await self._ask_to_resend(x) else "chưa nhắn được người hỏi"
            self._log.warning("lượt mất do tiến trình chết: chat=%s tin=%s → %s", x.chat_id, x.message_id, viec)
            ten = x.chat_name or x.chat_id
            nhan = "Chat riêng " if x.chat_type != "group" else "" if ten.lower().startswith("nhóm") else "Nhóm "
            dong.append(f"- {nhan}{ten}, {x.user_name or 'không rõ người'}: “{_short(x.text)}” → {viec}")
        mo = sum(x.released for x in lost)
        await self._alert_admin(None, f"⚠️ Máy khởi động lại giữa lúc em đang xử lý {len(lost)} tin. Đã mở lại {mo}/{len(lost)} cuộc chat:\n" + "\n".join(dong[:15])
                                + (f"\n- … và {len(dong) - 15} tin khác (xem log)" if len(dong) > 15 else ""))

    async def _ask_to_resend(self, x) -> bool:
        try:
            if x.timestamp and (datetime.now().astimezone() - datetime.fromisoformat(x.timestamp).astimezone()).total_seconds() > LOST_TURNS_NOTIFY_MAX_AGE_S:
                return False
        except ValueError:
            pass
        token = _TURN.set({"a": id(self), "chat": x.chat_id, "mid": x.message_id, "react": False, "quote": True, "tags": [], "da_ap": False})
        try:
            kq = await self.send(x.chat_id, _LOST_TURN_TEXT.replace("{tin}", _short(x.text)))
            return bool(kq.success)
        except Exception as exc:  # noqa: BLE001
            self._log.warning("không nhắn được người hỏi chat=%s: %s", x.chat_id, exc)
            return False
        finally:
            _TURN.reset(token)

    async def _alert_admin(self, khoa: Optional[str], text: str) -> bool:
        """Nhắn riêng người quản trị (<PREFIX>_ALERT_CHAT, không đặt thì <PREFIX>_HOME_CHANNEL). ``khoa``: cùng khoá tối đa một lần / INTAKE_ALERT_GAP_S."""
        dich = (os.environ.get(f"{self.env_prefix}_ALERT_CHAT") or self._platform_env("HOME_CHANNEL", "") or "").strip()
        if not dich:
            self._log.warning("chưa khai nơi nhận cảnh báo (ALERT_CHAT / HOME_CHANNEL): %s", text)
            return False
        if khoa is not None:
            so, now = self.__dict__.setdefault("_alert_last", {}), time.monotonic()
            if now - so.get(khoa, -1e9) < INTAKE_ALERT_GAP_S:
                return False
            so[khoa] = now
        token = self._outbound_allowed.set(None)
        try:
            return bool((await self.send(dich, text)).success)
        except Exception as exc:  # noqa: BLE001
            self._log.warning("không gửi được cảnh báo cho quản trị: %s", exc)
            return False
        finally:
            self._outbound_allowed.reset(token)

    async def _intake_notice(self, chat_id: str, content: str) -> Optional[SendResult]:
        """Câu "không nhận được tin / cuộc chat bị tạm dừng" của Hermes: None = không phải; khác None = đã xử lý xong (không gửi câu gốc)."""
        if not _HERMES_INTAKE_RE.match(content or ""):
            return None
        if _HERMES_PAUSED_LOST_RE.match(content):   # mở lại ngay; tin vừa tới đã nằm trong hàng đợi và sẽ được trả lời
            self._log.warning("cuộc chat %s đang bị tạm dừng vì lượt mất — mở lại ngay", chat_id)
            self._maybe_release_lost_turns(ngay=True)
            return SendResult(success=True, message_id=None)
        self._log.warning("Hermes không nhận tin chat=%s: %.200s", chat_id, content)
        nhom = str(chat_id) in self._group_chat_ids
        ten = await self._group_name_for(str(chat_id)) if nhom else "chat riêng"
        ly_do = (re.search(r"\(([^()]{1,80})\)", content) or [None, "không rõ"])[1]
        await self._alert_admin(f"intake-{chat_id}", f"⚠️ {'Nhóm ' if nhom else ''}{ten} ({chat_id}): tin vừa gửi không vào được trợ lý (lý do kỹ thuật: {ly_do}). "
                                "Người trong cuộc chat không thấy câu báo nào — cần người kiểm tra.")
        if nhom or self._outbound_allowed.get() is False:
            return SendResult(success=True, message_id=None)
        return await self.send(chat_id, _INTAKE_TEXT)

    async def _reply_recovery_run(self, cfg, now: float) -> None:
        loop = asyncio.get_running_loop()
        pool = self.__dict__.get("_chat_log_pool")
        if pool is None:
            pool = self._chat_log_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"{self.thread_name_prefix}-chat-log")
        try:
            ket = await loop.run_in_executor(pool, self._reply_recovery_scan, cfg, now, self._busy_chats())
        except Exception as exc:  # noqa: BLE001
            self._reply_recovery_warn("luot", f"xử lý bù: lượt quét lỗi: {type(exc).__name__}: {exc}")
            return
        da_bao = self.__dict__.setdefault("_rr_exhausted_reported", set())
        for chat, (lc, log, tin) in ket.items():
            for d, kq in lc.exhausted:
                if d["msg_id"] not in da_bao:
                    da_bao.add(d["msg_id"])
                    self._log.warning("xử lý bù: nhóm=%s tin=%s đã phát lại %s lần vẫn chưa xong (%s%s) — thôi phát lại, cần người xem",
                                   chat, d["msg_id"], d.get("bu_lan"), kq.state, ", đã gọi công cụ ghi" if kq.wrote else "")
            if not tin and not lc.waiting and not lc.busy:
                continue
            tom = ", ".join(f"{m['message_id']}({kq.state}{'+ghi' if kq.wrote else ''})" for _, kq, m in tin[:20])
            if cfg.mode != "replay":
                dong = (chat, tom, lc.waiting, lc.busy)
                cu = self.__dict__.setdefault("_rr_last_dry_run", {})
                if cu.get(chat) != dong:   # chế độ đo: chỉ ghi khi tập tin đổi (không lặp mỗi 5 phút)
                    cu[chat] = dong
                    self._log.info("xử lý bù (CHỈ ĐO — che_do=do): nhóm=%s sẽ phát lại %d tin [%s] · đang giãn cách %d · nhóm bận %d",
                                chat, len(tin), tom, lc.waiting, lc.busy)
                continue
            # nhóm bận đã loại ở bước tìm; cả lô của nhóm vào hàng đợi theo giờ gửi (Hermes gộp tin chờ vào lượt sau như tin thường)
            for d, kq, m in tin[:REPLY_RECOVERY_MAX_PER_RUN]:
                if not self._routed_inbound(m):
                    continue
                try:
                    lan = await loop.run_in_executor(pool, log.note_replay, d["msg_id"], time.time())   # đếm TRƯỚC khi phát (bền)
                except Exception as exc:  # noqa: BLE001 — không đếm được thì không phát (tránh phát lại vô hạn)
                    self._reply_recovery_warn(f"dem-{chat}", f"xử lý bù: không ghi được số lần phát lại ({exc}) — không phát")
                    break
                m["_xu_ly_bu"] = _reply_recovery_lib.describe_context(d.get("ts"), kq, lan, cfg.utc_offset)
                m["_xu_ly_bu_ts"] = d.get("ts")
                m["_xu_ly_bu_lan"] = lan
                self._remember_reaction_target(m)
                dua = self._enqueue_inbound(m)
                self._log.info("xử lý bù: nhóm=%s tin=%s (%s%s) → phát lại lần %d%s", chat, d["msg_id"], kq.state,
                            ", đã gọi công cụ ghi" if kq.wrote else "", lan, "" if dua else " — HÀNG ĐẦY, bỏ")

    async def send_typing(self, chat_id: str, metadata=None) -> None:
        """Gõ của lượt LLM (gateway: _keep_typing mỗi ~2 giây, bọc wait_for 1,5 giây; thêm một lần "gõ lại" 0,3 giây sau mỗi tin
        tiến trình). Qua cổng chung: một lệnh đang bay / chat, giãn cách từng chat, trần tổng."""
        if self._outbound_allowed.get() is False:
            return None
        chat = str(chat_id)
        giu = _TURN_TYPING.get()
        if giu and giu["giu"] and giu["a"] == id(self) and giu["chat"] == chat:   # lượt nhóm chưa được gọi, chưa quyết nói
            giu["bo"] += 1
            return None
        if self._outbound_block_reason(chat, "typing") is not None:   # cổng chặn chung — TRƯỚC _typing_admit: lần gõ bị chặn không tốn ngân sách gõ
            return None
        if self._typing_busy(chat) or self._typing_admit(chat) != "ok":
            return None
        # shield: wait_for 1,5 giây của Hermes huỷ được lệnh chờ ở đây nhưng KHÔNG huỷ lệnh gõ — node vẫn đang gọi HTTPS, nên giữ
        # lệnh đó trong sổ "đang bay" tới khi xong thật (không chồng lệnh gõ trong node khi sidecar chậm — rà).
        await asyncio.shield(self._typing_spawn(chat))

    def _typing_busy(self, chat: str) -> bool:
        task = self.__dict__.get("_typing_req_tasks", {}).get(chat)
        return task is not None and not task.done()

    def _typing_spawn(self, chat: str) -> "asyncio.Task":
        tasks = self.__dict__.setdefault("_typing_req_tasks", {})
        task = asyncio.create_task(self._typing_request(chat))
        tasks[chat] = task

        def _done(t: "asyncio.Task", c: str = chat) -> None:
            if tasks.get(c) is t:
                del tasks[c]
            if not t.cancelled() and t.exception() is not None:   # _typing_request tự bắt lỗi; đây chỉ để không rò "never retrieved"
                self._log.debug("typing task error chat=%s: %s", c, t.exception())

        task.add_done_callback(_done)
        return task

    async def _typing_request(self, chat_id: str) -> None:
        thread_type = "group" if chat_id in self._group_chat_ids else "user"
        # Log the outcome at INFO (rate-limited: one line per chat per 60s)
        # so "no typing indicator" reports can be traced.
        t0 = time.monotonic()
        try:
            resp = await self.transport.request(
                {"op": "typing", "thread_id": chat_id, "type": thread_type},
                timeout=TYPING_REQUEST_TIMEOUT_S,
            )
            self._log_typing_outcome(chat_id, thread_type, resp, t0)
        except asyncio.CancelledError:
            raise   # chỉ xảy ra khi adapter dừng — không phải lỗi gõ
        except Exception as exc:  # noqa: BLE001
            self._log_typing_outcome(chat_id, thread_type, {"ok": False, "error": repr(exc)[:160]}, t0)

    def _log_typing_outcome(self, chat_id: str, thread_type: str, resp, t0: float) -> None:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        ok = bool(isinstance(resp, dict) and resp.get("ok"))
        now = time.monotonic()
        last = getattr(self, "_typing_log_last", None)
        if last is None:
            last = self._typing_log_last = {}
        key = (str(chat_id), ok)
        if now - last.get(key, -1e9) < 60:
            if not ok:   # lỗi cũng gộp 60 giây/chat (sidecar chậm / mất kết nối dưới tải: mỗi chat mỗi 2 giây một dòng WARNING)
                gop = self.__dict__.setdefault("_typing_fail_suppressed", {})
                gop[str(chat_id)] = gop.get(str(chat_id), 0) + 1
            return
        last[key] = now
        if ok:
            self._log.info("typing OK chat=%s type=%s %dms", chat_id, thread_type, elapsed_ms)
        else:
            err = (resp or {}).get("error") if isinstance(resp, dict) else resp
            gop = self.__dict__.setdefault("_typing_fail_suppressed", {}).pop(str(chat_id), 0)
            self._log.warning("typing FAILED chat=%s type=%s %dms err=%s%s", chat_id, thread_type, elapsed_ms, err,
                           f" (+{gop} lần lỗi gộp từ dòng cảnh báo trước)" if gop else "")

    def _typing_admit(self, chat: str, reserve: float = 0.0) -> str:
        """Cổng chung cho mọi lần gõ -> "ok" | "gap" (chat vừa gõ < MIN_GAP) | "budget" (trần tổng thiếu token: bỏ lần gõ).
        reserve: số token phải còn lại sau lần gõ này (bộ lập lịch phiếu để dành cho gõ của lượt LLM)."""
        now = time.monotonic()
        last = self.__dict__.setdefault("_typing_last_sent", {})
        if now - last.get(chat, -1e9) < TYPING_MIN_GAP_S:
            return "gap"
        bucket = self.__dict__.setdefault("_typing_bucket", [TYPING_MAX_PER_S, now])
        bucket[0] = min(TYPING_MAX_PER_S, bucket[0] + (now - bucket[1]) * TYPING_MAX_PER_S)
        bucket[1] = now
        if bucket[0] < 1.0 + reserve:
            skip = self.__dict__.setdefault("_typing_budget_skip", [0, -1e9])
            skip[0] += 1
            if now - skip[1] >= 60:
                self._log.warning("typing budget %.0f/s exhausted — skipped %d typing tick(s) since last line",
                               TYPING_MAX_PER_S, skip[0])
                skip[0], skip[1] = 0, now
            return "budget"
        bucket[0] -= 1.0
        last[chat] = now
        if len(last) > 5000:   # chặn phình bộ nhớ khi chạy lâu với rất nhiều chat
            for k in [k for k, t in last.items() if now - t > 600]:
                del last[k]
        return "ok"

    def _typing_after_outbound(self, chat: str) -> None:
        """Vừa gửi tin / file thành công: máy người nhận đã tắt "đang soạn tin" -> lần gõ kế tiếp (kể cả lệnh "gõ lại" 0,3 giây sau
        tin tiến trình của Hermes) không bị giãn cách chặn. lượt nhóm chưa được gọi vừa gửi tin thật = đã quyết nói → mở gõ."""
        self.__dict__.get("_typing_last_sent", {}).pop(chat, None)
        giu = _TURN_TYPING.get()
        if giu and giu["giu"] and giu["a"] == id(self) and giu["chat"] == str(chat):
            giu["giu"], giu["mo"] = False, True
            self._log.info("typing mở — lượt nhóm chưa được gọi đã gửi tin chat=%s (đã bỏ %d lần gõ trước đó)", chat, giu["bo"])

    # ------------------------------------------------------------------
    # "Đang soạn tin" theo phiếu việc máy chủ (TYPING_JOB_DIRS)
    # ------------------------------------------------------------------

    def _typing_job_chats(self) -> set:
        """Chat có phiếu việc đang chờ (hợp lệ, còn hạn, chat đã route / DM cho phép). Phiếu không đổi (mtime + cỡ) thì khỏi đọc lại."""
        if not TYPING_JOB_DIRS:
            return set()
        chats: set = set()
        allowed = set(self._group_chat_ids) | set(getattr(self, "_direct_chat_ids", set()) or set())
        now = time.time()
        old_files = self.__dict__.get("_typing_job_files", {})
        files: Dict[str, Any] = {}
        for folder in TYPING_JOB_DIRS:
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for entry in entries:
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.json", entry.name):
                    continue
                try:
                    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                    if st.st_size > 65536 or now - st.st_mtime > TYPING_JOB_MAX_S or st.st_mtime > now + 60:
                        continue
                    key = (st.st_mtime_ns, st.st_size)
                    hit = old_files.get(entry.path)
                    if hit and hit[0] == key:
                        chat = hit[1]
                    else:
                        raw = _read_small_regular(entry.path, 65536)
                        if raw is None:
                            continue
                        job = json.loads(raw.decode("utf-8"))
                        chat = str(job.get("chat_id", "")) if isinstance(job, dict) else ""
                        if chat.startswith("group:"):
                            chat = chat[len("group:"):]
                    files[entry.path] = (key, chat)
                except (OSError, ValueError):
                    continue
                if re.fullmatch(r"\d{5,25}", chat) and chat in allowed:
                    chats.add(chat)
        self._typing_job_files = files
        return chats

    def _status_last_outbound(self) -> Dict[str, float]:
        """chat_id -> giờ (epoch) lần gửi FILE / ẢNH gần nhất theo status.json (mọi tiến trình sidecar ghi, kể cả hermes send của máy
        chủ). Tin chữ không tính (câu trả lời chữ của trợ lý không được làm im "đang soạn tin"). Cache theo mtime + cỡ file."""
        status_path = self._status_path()
        try:
            st = status_path.stat()
        except OSError:
            return {}
        key = (st.st_mtime_ns, st.st_size)
        cached = self.__dict__.get("_status_outbound_cache")
        if cached and cached[0] == key:
            return cached[1]
        out: Dict[str, float] = {}
        try:
            raw = _read_small_regular(str(status_path), 4_000_000)
            data = json.loads(raw.decode("utf-8")) if raw is not None else {}
            for item in (data.get("recent_outbound") or []) if isinstance(data, dict) else []:
                if not isinstance(item, dict) or str(item.get("kind") or "") != "attachment":
                    continue
                chat = str(item.get("chat_id") or "")
                try:
                    sent = datetime.fromisoformat(str(item.get("sent_at") or "").replace("Z", "+00:00")).timestamp()
                except ValueError:
                    continue
                if chat and sent > out.get(chat, 0.0):
                    out[chat] = sent
        except (OSError, ValueError, AttributeError, TypeError):
            out = {}
        self._status_outbound_cache = (key, out)
        return out

    def _job_typing_quiet(self, chat: str, status_sent: Dict[str, float]) -> bool:
        """Chat vừa nhận file / ảnh (outbox của gateway, hoặc tiến trình gửi riêng ghi status.json) -> im QUIET giây."""
        if time.monotonic() < self.__dict__.get("_typing_quiet_until", {}).get(chat, 0.0):
            return True
        sent = status_sent.get(chat)
        return sent is not None and -60 < time.time() - sent < TYPING_QUIET_AFTER_SEND_S

    def _job_typing_scan(self):
        """Phần đọc đĩa của một nhịp (quét phiếu + status.json) — chạy ở luồng RIÊNG, không chặn vòng sự kiện chung của gateway."""
        want = self._typing_job_chats()
        return want, (self._status_last_outbound() if want else {})

    async def _job_typing_scan_async(self):
        """Quét ở luồng riêng (1 worker). Đĩa treo: lần quét trước chưa xong thì nhịp này bỏ qua (không xếp hàng lần quét mới)."""
        prev = self.__dict__.get("_typing_scan_future")
        if prev is not None and not prev.done():
            return None
        pool = self.__dict__.get("_typing_scan_pool")
        if pool is None:
            pool = self._typing_scan_pool = concurrent.futures.ThreadPoolExecutor(
                max_workers=1, thread_name_prefix=f"{self.thread_name_prefix}-typing-scan")
        fut = asyncio.get_running_loop().run_in_executor(pool, self._job_typing_scan)
        self._typing_scan_future = fut
        # asyncio.wait (KHÔNG wait_for): wait_for trước Python 3.12 có thể NUỐT lệnh huỷ khi phép chờ vừa xong đúng lúc huỷ -> bộ lập
        # lịch chạy mãi, disconnect chờ mãi. wait không huỷ fut, không nuốt huỷ.
        done, _ = await asyncio.wait({fut}, timeout=5.0)
        if not done:
            self._log.warning("job typing scan slow (>5s) — skipping typing ticks until it returns")
            return None
        return fut.result()

    async def _job_typing_tick(self) -> bool:
        """Một nhịp lập lịch: chat có phiếu, không tạm dừng, không vừa nhận file / ảnh, không có lệnh gõ đang bay, tới nhịp
        (≥ EVERY − TICK từ lần gõ-theo-phiếu trước) -> gõ, chat lâu chưa gõ nhất trước; trần tổng (trừ phần để dành cho lượt LLM)
        thiếu thì dừng nhịp (chat còn lại lên đầu nhịp sau). Trả True khi có chat cần gõ (nhịp dày), False khi rảnh (nhịp thưa)."""
        scanned = await self._job_typing_scan_async()
        if scanned is None:
            return bool(self.__dict__.get("_job_typing_active"))
        want, status_sent = scanned
        active = self.__dict__.setdefault("_job_typing_active", set())
        last = self.__dict__.setdefault("_job_typing_last", {})
        stats = self.__dict__.setdefault("_job_typing_stats", {})
        for chat in sorted(active - want):
            active.discard(chat)
            last.pop(chat, None)
            st = stats.pop(chat, {})
            # số theo LƯỢT gõ (~2 giây/lượt) — kiểm được trên máy thật: ảnh tới thì quiet tăng, sent dừng
            self._log.info("job typing stop chat=%s sent=%d quiet=%d gap=%d budget=%d paused=%d busy=%d", chat,
                        st.get("sent", 0), st.get("quiet", 0), st.get("gap", 0), st.get("budget", 0), st.get("paused", 0),
                        st.get("busy", 0))
        for chat in sorted(want - active):
            active.add(chat)
            self._log.info("job typing start chat=%s every=%.1fs", chat, TYPING_JOB_EVERY_S)
        now = time.monotonic()
        paused = getattr(self, "_typing_paused", None) or ()
        due = []
        for c in want:
            if now - last.get(c, -1e9) < TYPING_JOB_EVERY_S - TYPING_JOB_TICK_S:
                continue
            st = stats.setdefault(c, {})
            why = ("paused" if c in paused else "busy" if self._typing_busy(c)
                   else "quiet" if self._job_typing_quiet(c, status_sent) else None)
            if why:
                st[why] = st.get(why, 0) + 1
                last[c] = now         # lượt này bỏ (đếm một lần / lượt); hết lý do thì lượt sau (≤ EVERY) gõ lại
                continue
            due.append(c)
        for chat in sorted(due, key=lambda c: last.get(c, -1e9)):
            # để dành không quá nửa thùng (trần cấu hình nhỏ vẫn còn chỗ cho gõ-theo-phiếu)
            verdict = self._typing_admit(chat, reserve=min(TYPING_TURN_RESERVE, max(0.0, TYPING_MAX_PER_S - 1.0) / 2))
            st = stats.setdefault(chat, {})
            if verdict == "budget":
                st["budget"] = st.get("budget", 0) + 1
                break
            last[chat] = now          # "gap" (lượt LLM vừa gõ chat này) cũng tính là đã gõ: khỏi gõ chồng
            if verdict == "ok":
                st["sent"] = st.get("sent", 0) + 1
                self._typing_spawn(chat)
            else:
                st["gap"] = st.get("gap", 0) + 1
        return bool(want)

    def _stop_job_typing_all(self) -> None:
        for task in list(self.__dict__.get("_typing_req_tasks", {}).values()):
            task.cancel()
        self._typing_req_tasks = {}
        self._job_typing_active = set()
        self._job_typing_last = {}
        self._job_typing_stats = {}
        pool = self.__dict__.get("_typing_scan_pool")
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
            self._typing_scan_pool = None
        self._typing_scan_future = None

    async def _stop_typing_scheduler(self) -> None:
        """Dừng bộ lập lịch khi gateway ngắt: cờ dừng + huỷ + chờ TỐI ĐA 3 giây (tắt gateway không bao giờ treo vì phần gõ)."""
        task = self.__dict__.get("_typing_jobs_task")
        self._typing_jobs_task = None
        self._typing_stop = True
        if task is not None and not task.done():
            task.cancel()
            done, _ = await asyncio.wait({task}, timeout=3.0)
            if not done:
                self._log.warning("job typing scheduler did not stop within 3s — abandoned")
        self._stop_job_typing_all()

    async def _typing_jobs_loop(self) -> None:
        self._typing_stop = False
        try:
            while getattr(self, "_running", False) and not self.__dict__.get("_typing_stop"):
                busy = False
                try:
                    busy = await self._job_typing_tick()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 — một phiếu hỏng không được làm chết bộ lập lịch
                    self._log.warning("job typing tick failed: %s", exc)
                await asyncio.sleep(TYPING_JOB_TICK_S if busy else TYPING_JOB_IDLE_TICK_S)
        finally:
            self._stop_job_typing_all()

    async def _send_local_attachment(
        self,
        chat_id: str,
        file_path: str,
        caption: Optional[str] = None,
    ) -> SendResult:
        if self._outbound_allowed.get() is False:
            self._log.info(
                "suppressed attachment for ambient turn chat=%s",
                chat_id,
            )
            return SendResult(success=True, message_id=None)
        chan = self._outbound_block_reason(chat_id, "tệp")
        if chan is not None:   # cổng chặn chung của kênh (không ghi chú phiên: nhóm chỉ giám sát không có phiên)
            return self._send_failure(chan, retryable=False)
        thread_type = "group" if str(chat_id) in self._group_chat_ids else "user"
        try:
            khoa = (str(chat_id), os.path.basename(str(file_path)), os.path.getsize(str(file_path)))
        except OSError:
            khoa = None
        da_gui = self.__dict__.setdefault("_attach_sent", {})
        now = time.monotonic()
        for k in [k for k, (t, _) in da_gui.items() if now - t >= ATTACH_DEDUP_S]:
            del da_gui[k]
        if khoa and ATTACH_DEDUP_S > 0 and khoa in da_gui:
            self._log.info("bỏ gửi lại file %s chat=%s — đã gửi %.0f giây trước (O-9)", khoa[1], chat_id, now - da_gui[khoa][0])
            return SendResult(success=True, message_id=da_gui[khoa][1])
        try:
            resp = await self.transport.request(
                {
                    "op": "send_attachment",
                    "thread_id": str(chat_id),
                    "type": thread_type,
                    "path": str(file_path),
                    "caption": caption or "",
                },
                timeout=180,
            )
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:   # trước đây ném thẳng ra ngoài (như tin chữ)
            resp = {"ok": False, "timeout": True, "error": "attachment request timed out after 180s"}
        except Exception as exc:  # noqa: BLE001 — sidecar chết giữa chừng …
            resp = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
        if not resp.get("ok"):
            err = str(resp.get("error", resp))
            if err.startswith("BLOCKED_BY_GROUP_GUARD"):
                ten = os.path.basename(str(file_path))
                chan = self.__dict__.setdefault("_attach_blocked", {}).setdefault(str(chat_id), {})
                da_bao = time.monotonic() - chan.get(ten, -1e9) < ATTACH_UNKNOWN_TTL_S   # notifier Kanban + lượt trợ lý gửi CÙNG file
                chan[ten] = time.monotonic()
                self._log.warning("GROUP GUARD chặn file %s chat=%s: %.200s", ten, chat_id, err)
                if not da_bao:
                    self._session_note(str(chat_id), GUARD_NOTE.format(file=ten, ly_do=err[:200]))
                return self._send_failure(err, retryable=False)
            if resp.get("timeout") or "attachment timeout" in err:
                # zca không huỷ lệnh tải khi hết hạn → file có thể vẫn tới; KHÔNG thử lại, câu báo sau đó nói "có thể đã tới"
                ten = os.path.basename(str(file_path))
                self.__dict__.setdefault("_attach_unknown", {}).setdefault(str(chat_id), {})[ten] = time.monotonic()
                self._log.warning("file %s chat=%s hết giờ — outcome unknown: %.200s", ten, chat_id, err)
                return self._send_failure(f"{err} — outcome unknown (may have been delivered)", retryable=False)
            return self._send_failure(err, retryable=bool(_SEND_RETRYABLE_RE.search(err)))
        self._typing_after_outbound(str(chat_id))
        if khoa:
            da_gui[khoa] = (time.monotonic(), resp.get("msg_id"))
        return SendResult(success=True, message_id=resp.get("msg_id"))

    def _session_note(self, chat_id: str, note: str) -> bool:
        """một ghi chú vai user vào phiên của chat (gateway.mirror — cùng đường plugin mirror-profile-scope). Không bao giờ ném."""
        try:
            from gateway import mirror as _mirror
            return bool(_mirror.mirror_to_session(self._mirror_platform(), chat_id, note, source_label=self.guard_source_label, role="user"))
        except Exception as exc:  # noqa: BLE001 — Hermes đổi chữ ký / chưa có phiên: chỉ log, không làm hỏng đường gửi
            self._log.warning("không ghi được ghi chú phiên chat=%s (U-19): %.200s", chat_id, exc)
            return False

    def _media_failure_text(self, chat_id: str, text: str) -> Optional[str]:
        """câu "⚠️ Couldn't deliver the … attachment (x)." của base.py → tiếng Việt; file vừa hết giờ → "có thể đã tới"."""
        m = _HERMES_MEDIA_FAIL_RE.match(text or "")
        if not m:
            return None
        loai = _MEDIA_KIND_LABEL[m.group(1)]
        ten = f" {m.group(2)}" if m.group(2) else ""
        now = time.monotonic()
        chan = self.__dict__.get("_attach_blocked", {}).get(str(chat_id)) or {}
        for k in [k for k, t in chan.items() if now - t >= ATTACH_UNKNOWN_TTL_S]:
            del chan[k]
        khop_chan = m.group(2) if m.group(2) in chan else (next(iter(chan)) if not m.group(2) and len(chan) == 1 else None)
        if khop_chan is not None:   # file bị GROUP GUARD chặn — nhắn lại không giúp được, KHÔNG bảo nhắn lại
            del chan[khop_chan]
            return f"⚠️ {loai[:1].upper() + loai[1:]}{ten} bị chặn, chưa tới nhóm — tin trên chưa kèm file."
        cho = self.__dict__.get("_attach_unknown", {}).get(str(chat_id)) or {}
        for k in [k for k, t in cho.items() if now - t >= ATTACH_UNKNOWN_TTL_S]:
            del cho[k]
        # khớp đúng FILE (một lượt có thể gửi nhiều file: A hết giờ, B hỏng thật); câu không có tên → chỉ khi chat có đúng một file chờ
        khop = m.group(2) if m.group(2) in cho else (next(iter(cho)) if not m.group(2) and len(cho) == 1 else None)
        if khop is not None:
            del cho[khop]
            return (f"⚠️ {loai[:1].upper() + loai[1:]}{ten} gửi lâu chưa thấy {self.channel_display_name} xác nhận — có thể đã tới; anh/chị xem lại nhóm "
                    "trước khi nhờ gửi lại giúp em.")
        return f"⚠️ Chưa gửi được {loai}{ten} — anh/chị nhắn lại để em gửi lại giúp."

    async def send_image_file(
        self,
        chat_id: str,
        image_path: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> SendResult:
        return await self._send_local_attachment(chat_id, image_path, caption)

    async def send_document(
        self,
        chat_id: str,
        file_path: str,
        caption: Optional[str] = None,
        file_name: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> SendResult:
        return await self._send_local_attachment(chat_id, file_path, caption)

    async def send_video(
        self,
        chat_id: str,
        video_path: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> SendResult:
        return await self._send_local_attachment(chat_id, video_path, caption)

    async def send_voice(
        self,
        chat_id: str,
        audio_path: str,
        caption: Optional[str] = None,
        reply_to: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> SendResult:
        return await self._send_local_attachment(chat_id, audio_path, caption)

    async def get_chat_info(self, chat_id: str) -> Dict[str, Any]:
        chat_type = "dm" if str(chat_id) in self._direct_chat_ids else "group"
        return {"name": chat_id, "type": chat_type}
