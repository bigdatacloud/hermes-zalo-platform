"""Cầu nối tự tải tệp đính kèm về máy trợ lý (kênh có máy chủ chat sau tường lửa web).

Nếu chỉ đưa liên kết có chữ ký vào chữ của tin, mô hình tự tải bằng ``urllib`` với User-Agent mặc định và tường lửa web trước máy chủ
chat có thể chặn (403). Vì vậy cầu nối tải bằng User-Agent riêng, giao tệp trên máy cho gateway (``MessageEvent.media_urls`` + ``media_types``) — gateway tự đưa ảnh vào mô hình
(native / vision) và tự ghi chú đường dẫn tệp khác.

Chỉ mục media mà BỘ VẬN CHUYỂN đánh dấu ``fetch: "bridge"`` (liên kết ký do chính API của kênh cấp) mới được tải. Mục không có dấu (Zalo,
liên kết CDN) đi y như cũ. Module này không biết kênh nào, không nạp mã Hermes: bộ lưu cache do bên gọi đưa vào (``cache``).

Cấu hình (biến môi trường, không bắt buộc): ``CHAT_BRIDGE_ATTACHMENT_USER_AGENT`` (mặc định ``chat-bridge/1.0``),
``CHAT_BRIDGE_ATTACHMENT_MAX_BYTES`` (mặc định: trần của gateway, không có thì 25 MB), ``CHAT_BRIDGE_ATTACHMENT_TIMEOUT_S`` (mặc định 30).
Không ghi liên kết vào log: lỗi chỉ mang tên loại lỗi + host.
"""

# Không ``from __future__ import annotations``: test nạp tệp rời, dataclass cần chú thích kiểu là đối tượng thật.
import asyncio
import os
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import unquote, urlsplit

FETCH_KEY = "fetch"
FETCH_BRIDGE = "bridge"
DEFAULT_USER_AGENT = "chat-bridge/1.0"
DEFAULT_MAX_BYTES = 25 * 1024 * 1024
DEFAULT_TIMEOUT_S = 30.0
_CHUNK = 64 * 1024

UA_ENV = "CHAT_BRIDGE_ATTACHMENT_USER_AGENT"
MAX_BYTES_ENV = "CHAT_BRIDGE_ATTACHMENT_MAX_BYTES"
TIMEOUT_ENV = "CHAT_BRIDGE_ATTACHMENT_TIMEOUT_S"

# Kết quả bộ lưu cache: (đường dẫn trên máy, MIME, loại "image" | "video" | "audio" | "document"); None = dữ liệu không hợp lệ (ảnh hỏng).
CacheFn = Callable[[bytes, str, str], Awaitable[Optional[Tuple[str, str, str]]]]


class FetchError(Exception):
    """Tải hỏng. ``str()`` không bao giờ chứa liên kết (an toàn để ghi log)."""


@dataclass(frozen=True)
class Settings:
    user_agent: str
    max_bytes: int
    timeout_s: float


def settings(default_max_bytes: Optional[int] = None, environ: Optional[Dict[str, str]] = None) -> Settings:
    e = os.environ if environ is None else environ
    ua = (e.get(UA_ENV) or "").strip() or DEFAULT_USER_AGENT
    try:
        cap = int(str(e.get(MAX_BYTES_ENV) or "").strip())
    except ValueError:
        cap = default_max_bytes if default_max_bytes and default_max_bytes > 0 else DEFAULT_MAX_BYTES
    try:
        to = float(str(e.get(TIMEOUT_ENV) or "").strip())
    except ValueError:
        to = DEFAULT_TIMEOUT_S
    return Settings(ua, cap if cap > 0 else DEFAULT_MAX_BYTES, to if 0 < to <= 300 else DEFAULT_TIMEOUT_S)


@dataclass(frozen=True)
class Item:
    url: str
    name: str
    mime: str
    size: Optional[int]


@dataclass(frozen=True)
class Result:
    item: Item
    path: Optional[str] = None      # None = hỏng
    mime: str = ""
    kind: str = ""
    error: str = ""                 # tên loại lỗi (không chứa liên kết)


def bridge_items(media: Sequence[Any]) -> List[Item]:
    """Các mục media cầu nối phải tự tải (có dấu ``fetch: bridge``, liên kết http(s)), giữ thứ tự, bỏ trùng."""
    out: List[Item] = []
    seen = set()
    for x in media or []:
        if not isinstance(x, dict) or x.get(FETCH_KEY) != FETCH_BRIDGE:
            continue
        url = str(x.get("url") or "").strip()
        if urlsplit(url).scheme not in ("http", "https") or url in seen:
            continue
        seen.add(url)
        size = x.get("size")
        out.append(Item(url, str(x.get("name") or ""), str(x.get("mime") or ""), int(size) if isinstance(size, int) else None))
    return out


def _host(url: str) -> str:
    return urlsplit(url).hostname or "?"


def file_name(item: Item) -> str:
    if item.name:
        return item.name
    return unquote(PurePosixPath(urlsplit(item.url).path).name) or "tep"


async def fetch_bytes(url: str, cfg: Settings, *, session: Any = None) -> Tuple[bytes, str]:
    """GET ``url`` bằng User-Agent của cầu nối (không gửi khoá trợ lý) → (dữ liệu, Content-Type). Có trần cỡ và hết giờ."""
    import aiohttp

    own = session is None
    s = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=cfg.timeout_s))
    try:
        async with s.get(url, headers={"User-Agent": cfg.user_agent, "Accept": "*/*"}, allow_redirects=True) as r:
            if r.status != 200:
                raise FetchError(f"HTTP {r.status} từ {_host(url)}")
            if r.content_length is not None and r.content_length > cfg.max_bytes:
                raise FetchError(f"tệp quá lớn ({r.content_length} byte > {cfg.max_bytes})")
            buf = bytearray()
            async for chunk in r.content.iter_chunked(_CHUNK):
                buf.extend(chunk)
                if len(buf) > cfg.max_bytes:
                    raise FetchError(f"tệp quá lớn (> {cfg.max_bytes} byte)")
            return bytes(buf), str(r.headers.get("Content-Type") or "").split(";", 1)[0].strip()
    except FetchError:
        raise
    except asyncio.CancelledError:
        raise
    except asyncio.TimeoutError:
        raise FetchError(f"hết giờ chờ ({cfg.timeout_s:g} giây) từ {_host(url)}") from None
    except Exception as exc:  # noqa: BLE001 — chuỗi lỗi của aiohttp có kèm liên kết: chỉ giữ tên loại lỗi
        raise FetchError(f"{type(exc).__name__} từ {_host(url)}") from None
    finally:
        if own:
            await s.close()


async def localize(items: Sequence[Item], cfg: Settings, cache: CacheFn) -> List[Result]:
    """Tải song song mọi mục rồi lưu cache; mỗi mục một kết quả, cùng thứ tự. Không bao giờ ném lỗi của một mục ra ngoài."""
    async def one(it: Item) -> Result:
        try:
            if it.size is not None and it.size > cfg.max_bytes:
                raise FetchError(f"tệp quá lớn ({it.size} byte > {cfg.max_bytes})")
            data, ctype = await fetch_bytes(it.url, cfg)
            got = await cache(data, file_name(it), it.mime or ctype)
            if got is None:
                raise FetchError("dữ liệu không phải ảnh hợp lệ")
            path, mime, kind = got
            return Result(it, path=path, mime=mime, kind=kind)
        except asyncio.CancelledError:
            raise
        except FetchError as exc:
            return Result(it, error=str(exc))
        except Exception as exc:  # noqa: BLE001 — bộ lưu cache hỏng (quá cỡ, đĩa đầy…): không chứa liên kết
            return Result(it, error=type(exc).__name__)

    return list(await asyncio.gather(*(one(it) for it in items)))
