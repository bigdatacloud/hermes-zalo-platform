"""Chụp tin nhóm bền vững (chữ + ảnh) sang một hộp thư REST — chạy ở tầng vận chuyển, TẤT ĐỊNH, TRƯỚC mọi chính sách tiền-LLM.

Tên cũ: ``capture_compat.py`` / ``CaptureCompat`` (đường cũ còn là shim —). Tin của nhóm đích được ghi vào bảng
hộp thư (mặc định ``bridge_inbox``) của một dịch vụ REST kiểu Supabase (``/rest/v1/<bảng>``, ảnh lên ``/storage/v1/object/<kho ảnh>/…``);
chèn hỏng thì vào DLQ cục bộ, vòng quét đẩy lại sau.

Lõi KHÔNG biết đích nào: nhóm chụp, URL dịch vụ, khoá, kho ảnh, tệp .env chứa khoá đều lấy từ tệp cấu hình.

Tệp cấu hình: ``media-capture.json`` (tên mới) ← ``capture.json`` (tên cũ; còn tệp cũ mà chưa có tệp mới thì đọc tệp cũ + MỘT WARNING
``deprecated file``), cạnh gốc plugin; đổi đường bằng ``CHAT_BRIDGE_MEDIA_CAPTURE_FILE`` (trỏ thẳng tên cũ = đọc nguyên văn, không cảnh báo). Đọc MỘT lần
lúc nạp plugin (đổi phải restart). Thiếu / hỏng tệp = không chụp nhóm nào.

Khoá (tên mới ← tên cũ; hai cách viết của cùng một khoá trong một tệp = tệp hỏng; khoá lạ bỏ qua — tệp do bộ sinh bên ngoài viết):

    version   ← phien_ban     phải là 1
    groups    ← nhom          [chat_id…] — nhóm được chụp
    env_file  ← profile_env   tệp .env chứa URL / khoá (biến MEDIA_CAPTURE_PROFILE_ENV, nếu đặt, thắng)
    bucket                    kho ảnh
    url_env                   TÊN biến chứa URL gốc của dịch vụ (tra biến tiến trình trước, rồi tệp env_file)
    key_env                   TÊN biến (chuỗi hoặc danh sách, thử lần lượt) chứa khoá dịch vụ (cùng thứ tự tra)
    table                     bảng hộp thư (tuỳ chọn, mặc định bridge_inbox)

Bật chụp (``groups`` không rỗng) mà thiếu ``url_env`` / ``key_env`` / ``bucket`` → MỘT dòng ERROR mỗi tiến trình nêu đúng khoá thiếu, chụp tắt
(không ném, không ảnh hưởng đường nhận tin). Tệp trạng thái giữ TÊN TRÊN ĐĨA cũ ``media-capture.log`` / ``media-capture.dlq.jsonl`` (DLQ có thể còn dòng chờ đẩy lại).

Đặc thù còn cứng: tên cột của bảng hộp thư (``zalo_global_msg_id``, ``sender_zalo_id``, ``zalo_ts``…) là lược đồ của bên nhận, giữ nguyên;
chữ log ``Zalo-user media capture: …`` giữ nguyên (bên đọc log khoá theo chữ).
"""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

try:  # Package import in Hermes; flat import in standalone regression tests.
    from ..core.settings import config_path
except ImportError:  # pragma: no cover - exercised by standalone tests
    try:
        from core.settings import config_path
    except ImportError:  # nạp RỜI một mình (không có lõi): tệp đầu tiên tồn tại trong (mới, *cũ), không cảnh báo
        def config_path(new: Path, *legacy: Path) -> Path:
            for candidate in (new, *legacy):
                if Path(candidate).exists():
                    return Path(candidate)
            return Path(new)

logger = logging.getLogger(__name__)

PLUGIN_DIR = Path(__file__).resolve().parent.parent   # gốc plugin (cha của features/)
FILE_NAME = "media-capture.json"
LEGACY_FILE_NAME = "capture.json"
CONFIG_ENV = "CHAT_BRIDGE_MEDIA_CAPTURE_FILE"             # biến trỏ tới tệp cấu hình
ENV_FILE_ENV = "MEDIA_CAPTURE_PROFILE_ENV"
LOG_FILE_NAME = "media-capture.log"                # đổi tên: khoá log_file trong cấu hình
DLQ_FILE_NAME = "media-capture.dlq.jsonl"          # đổi tên: khoá dlq_file (máy đang chạy tên khác phải khai, kẻo dòng chờ đẩy lại bị bỏ rơi)
DEFAULT_TABLE = "bridge_inbox"
DEFAULT_FETCH_HEADERS: Mapping[str, str] = {"User-Agent": "Mozilla/5.0"}   # kênh thêm Referer của mình (fetch_headers)
REQUIRED_KEYS = ("url_env", "key_env", "bucket")
# Đầu tải ảnh cho ĐƯỜNG TÊN CŨ (``CaptureCompat.from_profile_env``): do shim ``capture_compat.py`` ở gốc đặt từ bộ vận chuyển của kênh cũ — module này
# trung lập kênh, không tự biết giá trị. None = dùng DEFAULT_FETCH_HEADERS.
LEGACY_FETCH_HEADERS: Optional[Mapping[str, str]] = None

# Khoá cấu hình: tên mới → tên cũ (cả hai nhận).
_KEY_ALIASES = {"version": "phien_ban", "groups": "nhom", "env_file": "profile_env"}
_NEW_ONLY_KEYS = ("bucket", "url_env", "key_env", "table", "log_file", "dlq_file")

IMG_URL_RE = re.compile(
    r"https?://\S+\.(?:jpg|jpeg|png|gif|webp)(?:\?\S*)?", re.IGNORECASE
)
MAX_IMAGE_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class CaptureConfig:
    groups: frozenset = frozenset()
    env_file: Optional[str] = None
    bucket: Optional[str] = None
    url_env: Optional[str] = None
    key_env: Tuple[str, ...] = ()
    table: str = DEFAULT_TABLE
    source: str = ""
    log_file: Optional[str] = None   # tên tệp nhật ký / hàng chờ đẩy lại trong thư mục trạng thái (không đặt → tên mặc định)
    dlq_file: Optional[str] = None

    def missing_keys(self) -> Tuple[str, ...]:
        """Khoá đích còn thiếu (chỉ có nghĩa khi đã bật chụp)."""
        have = {"url_env": bool(self.url_env), "key_env": bool(self.key_env), "bucket": bool(self.bucket)}
        return tuple(k for k in REQUIRED_KEYS if not have[k])


def _normalize_keys(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Giá trị theo tên khoá MỚI. Hai cách viết (mới + cũ) của một khoá → ValueError. Khoá lạ bỏ qua."""
    values: Dict[str, Any] = {}
    for new, old in _KEY_ALIASES.items():
        if new in raw and old in raw:
            raise ValueError(f"khoá {new} và {old} cùng có (hai cách viết của một khoá) — chỉ dùng một")
        if new in raw or old in raw:
            values[new] = raw[new] if new in raw else raw[old]
    for key in _NEW_ONLY_KEYS:
        if key in raw:
            values[key] = raw[key]
    return values


def _optional_text(values: Dict[str, Any], key: str) -> Optional[str]:
    v = values.get(key)
    if v is None or v == "":
        return None
    if not isinstance(v, str):
        raise ValueError(f"{key} phải là chuỗi")
    return v.strip() or None


def _file_name(values: Dict[str, Any], key: str) -> Optional[str]:
    v = _optional_text(values, key)
    if v is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", v):
        raise ValueError(f"{key} phải là tên tệp, không phải đường dẫn")
    return v


def parse_config(raw: Any, source: str = "") -> CaptureConfig:
    """dict (đã json.loads) → CaptureConfig. Sai lược đồ → ValueError."""
    if not isinstance(raw, dict):
        raise ValueError("cần object JSON")
    values = _normalize_keys(raw)
    if values.get("version") != 1:
        raise ValueError("cần version (phien_ban) 1")
    groups = values.get("groups", [])
    if not isinstance(groups, list):
        raise ValueError("groups (nhom) phải là danh sách chat_id")
    key_env = values.get("key_env")
    if key_env is None or key_env == "":
        names: Tuple[str, ...] = ()
    elif isinstance(key_env, str):
        names = (key_env.strip(),) if key_env.strip() else ()
    elif isinstance(key_env, list) and all(isinstance(n, str) for n in key_env):
        names = tuple(n.strip() for n in key_env if n.strip())
    else:
        raise ValueError("key_env phải là tên biến hoặc danh sách tên biến")
    return CaptureConfig(
        groups=frozenset(str(x) for x in groups),
        env_file=_optional_text(values, "env_file"),
        bucket=_optional_text(values, "bucket"),
        url_env=_optional_text(values, "url_env"),
        key_env=names,
        table=_optional_text(values, "table") or DEFAULT_TABLE,
        source=source,
        log_file=_file_name(values, "log_file"),
        dlq_file=_file_name(values, "dlq_file"),
    )


def config_file() -> Path:
    """Tệp cấu hình sẽ ĐỌC: biến ``CHAT_BRIDGE_MEDIA_CAPTURE_FILE`` (nguyên văn; riêng tên ``media-capture.json`` chưa có thì lùi về ``capture.json``
    cùng thư mục), không đặt → ``<gốc plugin>/media-capture.json``, chưa có thì ``<gốc plugin>/capture.json``."""
    configured = os.getenv(CONFIG_ENV)
    if configured:
        primary = Path(configured).expanduser()
        if primary.name != FILE_NAME:
            return primary
        return config_path(primary, primary.with_name(LEGACY_FILE_NAME))
    return config_path(PLUGIN_DIR / FILE_NAME, PLUGIN_DIR / LEGACY_FILE_NAME)


def load_config(path: Optional[Path] = None) -> CaptureConfig:
    """Đọc tệp cấu hình (``path`` hoặc ``config_file()``). Thiếu / hỏng → cấu hình rỗng (không chụp nhóm nào), không ném."""
    path = Path(path) if path is not None else config_file()
    try:
        return parse_config(json.loads(path.read_text(encoding="utf-8")), source=str(path))
    except FileNotFoundError:
        logger.info("Zalo-user media capture: không có %s — không chụp nhóm nào", path)
    except Exception as exc:  # noqa: BLE001 — cấu hình hỏng không được làm sập adapter
        logger.warning("Zalo-user media capture: %s hỏng (%s) — không chụp nhóm nào", path, exc)
    return CaptureConfig(source=str(path))


_CONFIG = load_config()
TARGET_GROUPS = _CONFIG.groups

_reported: set = set()
_report_lock = threading.Lock()


def reset_reports() -> None:
    """Cho test: quên các dòng ERROR "thiếu đích" đã ghi để ca sau thấy lại."""
    with _report_lock:
        _reported.clear()


def _report_unresolved_once(cfg: CaptureConfig, names: Tuple[str, ...]) -> None:
    """Khoá đích có trong cấu hình nhưng biến chúng trỏ tới không có giá trị → MỘT ERROR mỗi tiến trình, chỉ nêu TÊN biến (không giá trị)."""
    key = (cfg.source, "unresolved", names)
    with _report_lock:
        if key in _reported:
            return
        _reported.add(key)
    logger.error("media capture: %s bật chụp %d nhóm nhưng biến %s không có giá trị (tra biến tiến trình rồi tệp env_file) — TẮT chụp tin "
                 "(sửa tên biến / tệp env rồi restart)", cfg.source or "(cấu hình)", len(cfg.groups), ", ".join(names))


def _report_missing_once(cfg: CaptureConfig, missing: Tuple[str, ...]) -> None:
    key = (cfg.source, missing)
    with _report_lock:
        if key in _reported:
            return
        _reported.add(key)
    logger.error("media capture: %s bật chụp %d nhóm nhưng thiếu khoá %s — TẮT chụp tin (mã không còn đích mặc định; thêm khoá vào tệp "
                 "cấu hình rồi restart)", cfg.source or "(cấu hình)", len(cfg.groups), ", ".join(missing))


class CaptureHttpError(RuntimeError):
    def __init__(self, status: int, body: str = "") -> None:
        super().__init__(f"HTTP {status}: {body[:160]}")
        self.status = status


def _load_env_file(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[name] = value
    return values


def _lookup(names: Iterable[str], file_values: Mapping[str, str]) -> str:
    """Giá trị đầu tiên khác rỗng: với từng tên theo thứ tự, biến tiến trình trước rồi tới tệp env."""
    for name in names:
        value = os.getenv(name) or file_values.get(name) or ""
        if value:
            return value
    return ""


def _safe_message_id(value: str) -> str:
    return re.sub(r"[^\w.-]", "_", value, flags=re.UNICODE)


def _timestamp_iso(raw: Any) -> str:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = time.time() * 1000
    if value <= 0:
        value = time.time() * 1000
    if value < 100_000_000_000:
        value *= 1000
    return datetime.fromtimestamp(value / 1000, timezone.utc).isoformat().replace(
        "+00:00", "Z"
    )


def _candidate_image_urls(message: Dict[str, Any]) -> Iterable[str]:
    text = str(message.get("text") or "")
    yield from IMG_URL_RE.findall(text)
    for item in message.get("media") or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        media_type = str(item.get("type") or "").lower()
        if url and (IMG_URL_RE.fullmatch(url) or media_type in {"image", "thumb"}):
            yield url


def normalize_capture_message(message: Dict[str, Any], groups: Optional[Iterable[str]] = None) -> Optional[Dict[str, Any]]:
    """Convert one normalized sidecar message to a capture event (``groups`` mặc định = nhóm của tệp cấu hình đã nạp)."""
    if str(message.get("chat_type") or "") != "group":
        return None
    thread_id = str(message.get("chat_id") or "")
    if thread_id not in (TARGET_GROUPS if groups is None else groups):
        return None
    message_id = str(message.get("message_id") or "")
    if not message_id:
        return None

    content = str(message.get("text") or "").strip()
    image_url = next(iter(_candidate_image_urls(message)), None)
    if not content and not image_url:
        return None
    raw_text = IMG_URL_RE.sub("", content).strip() or None
    bridge_event_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{thread_id}:{message_id}"))
    return {   # tên cột = lược đồ bảng hộp thư của bên nhận (giữ nguyên)
        "bridge_event_id": bridge_event_id,
        "thread_id": thread_id,
        "zalo_global_msg_id": message_id,
        "sender_zalo_id": str(message.get("sender_id") or "") or None,
        "sender_name": str(message.get("sender_name") or "") or None,
        "raw_text": raw_text,
        "zalo_ts": _timestamp_iso(message.get("ts")),
        "image_url": image_url,
    }


class MediaCapture:
    """Asynchronous capture sink with retries, dedupe and a local DLQ."""

    def __init__(
        self,
        *,
        base_url: str = "",
        service_key: str,
        state_dir: Path,
        bucket: str = "",
        table: str = DEFAULT_TABLE,
        groups: Optional[Iterable[str]] = None,
        fetch_headers: Optional[Mapping[str, str]] = None,
        fetcher: Optional[Callable[[str], Tuple[bytes, str]]] = None,
        uploader: Optional[Callable[[str, str, bytes, str], str]] = None,
        inserter: Optional[Callable[[Dict[str, Any]], int]] = None,
        sweep_seconds: float = 60.0,
        supabase_url: Optional[str] = None,   # tên cũ của base_url
        log_file: Optional[str] = None,
        dlq_file: Optional[str] = None,
    ) -> None:
        self.base_url = (base_url or supabase_url or "").rstrip("/")
        self.service_key = service_key
        self.bucket = bucket or ""
        self.table = table or DEFAULT_TABLE
        self.groups = frozenset(TARGET_GROUPS if groups is None else (str(g) for g in groups))
        self.fetch_headers = dict(DEFAULT_FETCH_HEADERS if fetch_headers is None else fetch_headers)
        self.state_dir = Path(state_dir)
        self.log_path = self.state_dir / (log_file or LOG_FILE_NAME)
        self.log_max_bytes = 5 * 1024 * 1024   # xoay sang .1 khi vượt (giữ 2 bản)
        self.dlq_path = self.state_dir / (dlq_file or DLQ_FILE_NAME)
        self.fetcher = fetcher or self._fetch_image
        self.uploader = uploader or self._upload_image
        self.inserter = inserter or self._insert_inbox
        self.sweep_seconds = sweep_seconds
        self._semaphore = asyncio.Semaphore(8)
        self._seen: Dict[str, float] = {}
        self._tasks: set[asyncio.Task] = set()
        self._sweeper: Optional[asyncio.Task] = None
        self._missing_env_logged = False

    @classmethod
    def from_config(
        cls,
        *,
        config: Optional[CaptureConfig] = None,
        env_file: Optional[Path] = None,
        state_dir: Optional[Path] = None,
        fetch_headers: Optional[Mapping[str, str]] = None,
        profile_env: Optional[Path] = None,   # tên cũ của env_file
    ) -> "MediaCapture":
        """Dựng từ tệp cấu hình (``config`` mặc định = cấu hình đã nạp lúc nạp plugin). Thiếu đích khi đã bật chụp → ERROR một lần, chụp tắt."""
        cfg = _CONFIG if config is None else config
        state = Path(state_dir) if state_dir is not None else PLUGIN_DIR
        missing = cfg.missing_keys() if cfg.groups else ()
        if missing:
            _report_missing_once(cfg, missing)
            return cls(base_url="", service_key="", state_dir=state, groups=cfg.groups, fetch_headers=fetch_headers,
                       log_file=cfg.log_file, dlq_file=cfg.dlq_file)
        env_path = env_file or profile_env or os.getenv(ENV_FILE_ENV) or cfg.env_file
        try:
            file_values = _load_env_file(Path(env_path)) if env_path else {}
        except OSError:   # tệp env không đọc được = như không có tệp: biến chưa giải được sẽ được báo ngay dưới
            file_values = {}
        base_url = _lookup((cfg.url_env,) if cfg.url_env else (), file_values)
        service_key = _lookup(cfg.key_env, file_values)
        if cfg.groups and not (base_url and service_key):
            _report_unresolved_once(cfg, ((cfg.url_env,) if not base_url and cfg.url_env else ()) + (cfg.key_env if not service_key else ()))
        return cls(
            base_url=base_url,
            service_key=service_key,
            state_dir=state,
            bucket=cfg.bucket or "",
            table=cfg.table,
            groups=cfg.groups,
            fetch_headers=fetch_headers,
            log_file=cfg.log_file,
            dlq_file=cfg.dlq_file,
        )

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.service_key and self.bucket)

    def is_target(self, message: Dict[str, Any]) -> bool:
        return (
            str(message.get("chat_type") or "") == "group"
            and str(message.get("chat_id") or "") in self.groups
        )

    def start(self) -> None:
        if self._sweeper is None or self._sweeper.done():
            self._sweeper = asyncio.create_task(self._sweep_loop())

    def submit(self, message: Dict[str, Any]) -> bool:
        """Schedule capture and return whether this is a target-group message."""
        if not self.is_target(message):
            return False
        if not self.configured:
            if not self._missing_env_logged:
                self._log({"error": "missing capture target configuration"})
                self._missing_env_logged = True
            return True
        task = asyncio.create_task(self.capture(dict(message)))
        self._tasks.add(task)
        task.add_done_callback(self._capture_done)
        return True

    def _capture_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        try:
            task.result()
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # capture must never kill the listener
            self._log({"capture_error": str(exc)[:200]})
            logger.exception("Zalo-user media capture task failed")

    async def close(self) -> None:
        if self._tasks:
            done, pending = await asyncio.wait(self._tasks, timeout=15)
            for task in pending:
                task.cancel()
            if done:
                await asyncio.gather(*done, return_exceptions=True)
        if self._sweeper:
            self._sweeper.cancel()
            await asyncio.gather(self._sweeper, return_exceptions=True)
            self._sweeper = None

    async def capture(self, message: Dict[str, Any]) -> bool:
        event = normalize_capture_message(message, self.groups)
        if event is None or not self.configured:
            return False
        event_id = event["bridge_event_id"]
        now = time.monotonic()
        self._seen = {key: ts for key, ts in self._seen.items() if now - ts <= 600}
        if event_id in self._seen:
            return False
        self._seen[event_id] = now

        image_url = event.pop("image_url")
        image_bytes: Optional[bytes] = None
        content_type = "image/jpeg"
        fetch_error: Optional[str] = None

        async with self._semaphore:
            # tải ảnh TRONG semaphore — đợt 30–50 ảnh không chiếm hết luồng executor chung
            if image_url:
                try:
                    image_bytes, content_type = await asyncio.to_thread(
                        self.fetcher, image_url
                    )
                except Exception as exc:
                    fetch_error = str(exc)[:160]
            attachments = None
            if image_url:
                bucket_url = None
                upload_error = fetch_error
                if image_bytes is not None:
                    try:
                        bucket_url = await asyncio.to_thread(
                            self.uploader,
                            event["thread_id"],
                            event["zalo_global_msg_id"],
                            image_bytes,
                            content_type,
                        )
                        upload_error = None
                    except Exception as exc:
                        upload_error = str(exc)[:160]
                attachment = {
                    "type": "image",
                    "source": "cdn",
                    "original_url": image_url,
                    "bucket_url": bucket_url,
                }
                if upload_error:
                    attachment["upload_error"] = upload_error
                attachments = [attachment]

            row = dict(event)
            row["attachments"] = attachments
            try:
                status = await asyncio.to_thread(self.inserter, row)
                self._log(
                    {
                        "thread_id": row["thread_id"],
                        "message_id": row["zalo_global_msg_id"],
                        "kind": "image" if image_url else "text",
                        "status": status,
                    }
                )
                return True
            except Exception as exc:
                await asyncio.to_thread(self._append_dlq, row)
                self._log(
                    {
                        "thread_id": row["thread_id"],
                        "message_id": row["zalo_global_msg_id"],
                        "dlq": True,
                        "error": str(exc)[:160],
                    }
                )
                return False

    def _auth_headers(self) -> Dict[str, str]:
        return {
            "apikey": self.service_key,
            "Authorization": f"Bearer {self.service_key}",
        }

    @staticmethod
    def _raw_request(
        method: str,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        data: Optional[bytes] = None,
        timeout: float = 25,
    ) -> Tuple[int, bytes, Dict[str, str]]:
        request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read(MAX_IMAGE_BYTES + 1)
                return response.status, body, dict(response.headers)
        except urllib.error.HTTPError as exc:
            body = exc.read(1024).decode("utf-8", "replace")
            raise CaptureHttpError(exc.code, body) from exc

    def _fetch_image(self, url: str) -> Tuple[bytes, str]:
        last_error: Optional[Exception] = None
        for attempt in range(3):
            try:
                status, body, headers = self._raw_request(
                    "GET",
                    url,
                    headers=dict(self.fetch_headers),
                )
                if status < 200 or status >= 300:
                    raise CaptureHttpError(status)
                if len(body) > MAX_IMAGE_BYTES:
                    raise ValueError("image exceeds capture size limit")
                return body, headers.get("Content-Type", "image/jpeg").split(";", 1)[0]
            except Exception as exc:
                last_error = exc
                if isinstance(exc, CaptureHttpError) and exc.status < 500 and exc.status not in {
                    404,
                    408,
                    429,
                }:
                    break
                time.sleep(0.35 * (attempt + 1))
        raise last_error or RuntimeError("image fetch failed")

    def _upload_image(
        self,
        thread_id: str,
        message_id: str,
        body: bytes,
        content_type: str,
    ) -> str:
        if not self.bucket:
            raise RuntimeError("no image bucket configured")
        ext = mimetypes.guess_extension(content_type) or ".jpg"
        if ext == ".jpe":
            ext = ".jpg"
        object_path = f"{thread_id}/{_safe_message_id(message_id)}-0{ext}"
        url = (
            f"{self.base_url}/storage/v1/object/{self.bucket}/"
            f"{urllib.parse.quote(object_path, safe='/')}"
        )
        headers = {
            **self._auth_headers(),
            "Content-Type": content_type,
            "x-upsert": "true",
        }
        last_error: Optional[Exception] = None
        for attempt in range(3):
            try:
                status, _body, _headers = self._raw_request(
                    "POST", url, headers=headers, data=body
                )
                if 200 <= status < 300:
                    return (
                        f"{self.base_url}/storage/v1/object/public/{self.bucket}/"
                        f"{urllib.parse.quote(object_path, safe='/')}"
                    )
                raise CaptureHttpError(status)
            except Exception as exc:
                last_error = exc
                if isinstance(exc, CaptureHttpError) and exc.status < 500 and exc.status != 429:
                    break
                time.sleep(0.4 * (attempt + 1))
        raise last_error or RuntimeError("image upload failed")

    def _insert_inbox(self, row: Dict[str, Any]) -> int:
        url = f"{self.base_url}/rest/v1/{self.table}?on_conflict=bridge_event_id"
        headers = {
            **self._auth_headers(),
            "Content-Type": "application/json",
            "Prefer": "resolution=ignore-duplicates,return=minimal",
        }
        body = json.dumps(row, ensure_ascii=False).encode("utf-8")
        last_error: Optional[Exception] = None
        for attempt in range(4):
            try:
                status, _body, _headers = self._raw_request(
                    "POST", url, headers=headers, data=body
                )
                if 200 <= status < 300 or status == 409:
                    return status
                raise CaptureHttpError(status)
            except Exception as exc:
                last_error = exc
                if isinstance(exc, CaptureHttpError) and exc.status < 500 and exc.status != 429:
                    break
                time.sleep(0.5 * (attempt + 1))
        raise last_error or RuntimeError("bridge inbox insert failed")

    def _append_dlq(self, row: Dict[str, Any]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with self.dlq_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        os.chmod(self.dlq_path, 0o600)

    def _log(self, record: Dict[str, Any]) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            payload = {"t": datetime.now(timezone.utc).isoformat(), **record}
            try:   # xoay theo cỡ — log không phình mãi
                if self.log_path.stat().st_size >= self.log_max_bytes:
                    os.replace(self.log_path, self.log_path.with_name(self.log_path.name + ".1"))
            except FileNotFoundError:
                pass
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
            os.chmod(self.log_path, 0o600)
        except Exception:
            logger.debug("Could not write media capture log", exc_info=True)

    async def sweep_dlq_once(self) -> Tuple[int, int]:
        """ĐỔI TÊN DLQ trước khi đọc — dòng mới thêm vào giữa lúc quét đi vào file DLQ mới, không bị ghi đè mất.
        Dòng vẫn hỏng được NỐI lại vào DLQ. File quét sót (tiến trình chết giữa chừng) được quét lại lần sau."""
        if not self.configured:
            return 0, 0
        if self.dlq_path.exists():
            sweep = self.dlq_path.with_name(f"{self.dlq_path.name}.sweep-{os.getpid()}-{time.time_ns()}")
            try:
                os.replace(self.dlq_path, sweep)
            except FileNotFoundError:
                pass
        files = sorted(self.dlq_path.parent.glob(self.dlq_path.name + ".sweep-*"))
        if not files:
            return 0, 0
        lines = []
        for f in files:
            lines.extend(await asyncio.to_thread(
                lambda f=f: f.read_text(encoding="utf-8", errors="replace").splitlines()))
        remaining = []
        replayed = 0
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            try:
                async with self._semaphore:
                    await asyncio.to_thread(self.inserter, row)
                replayed += 1
            except Exception:
                remaining.append(line)
        if remaining:
            def _append_back() -> None:
                self.state_dir.mkdir(parents=True, exist_ok=True)
                with self.dlq_path.open("a", encoding="utf-8") as handle:
                    handle.write("\n".join(remaining) + "\n")
                os.chmod(self.dlq_path, 0o600)
            await asyncio.to_thread(_append_back)
        for f in files:
            try:
                f.unlink()
            except FileNotFoundError:
                pass
        if replayed:
            self._log({"dlq_replayed": replayed, "dlq_remaining": len(remaining)})
        return replayed, len(remaining)

    async def _sweep_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self.sweep_seconds)
                await self.sweep_dlq_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._log({"dlq_sweep_error": str(exc)[:160]})

    @classmethod
    def from_profile_env(
        cls,
        *,
        profile_env: Optional[Path] = None,
        state_dir: Optional[Path] = None,
        fetch_headers: Optional[Mapping[str, str]] = None,
        config: Optional[CaptureConfig] = None,
        env_file: Optional[Path] = None,
    ) -> "MediaCapture":
        """Tên cũ (script ngoài gọi ``CaptureCompat.from_profile_env()``) — như ``from_config`` nhưng mặc định đầu tải ảnh là
        ``LEGACY_FETCH_HEADERS`` (shim ``capture_compat.py`` đặt = đầu của kênh cũ), giữ đúng hành vi của capture_compat.py cũ."""
        headers = fetch_headers if fetch_headers is not None else LEGACY_FETCH_HEADERS
        return cls.from_config(config=config, env_file=env_file or profile_env, state_dir=state_dir, fetch_headers=headers)


# Tên cũ của lớp (``from capture_compat import CaptureCompat``) .
CaptureCompat = MediaCapture
