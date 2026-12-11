"""Gộp ảnh trần + tin chữ của cùng người gửi thành MỘT lượt trả lời.

Người dùng hay gửi ảnh trước rồi mới gõ nội dung; không gộp thì mỗi ảnh và mỗi câu thành một lượt trả lời riêng.

Module THUẦN (chỉ thư viện chuẩn, không import adapter / module anh em; đồng hồ do bên gọi đưa vào qua ``now``). Adapter (``core/adapter.py``)
lo phần còn lại: phân loại tin (giữ / đóng / loại khác), đặt đồng hồ, đưa tin vào hàng đợi của chat, dựng lượt.

Luật (khoá đợt = (chat_id, sender_id); người khác nhắn không động tới đợt):
    HOLD   ảnh trần đủ điều kiện giữ → mở / thêm vào đợt; hạn = min(now + wait_s, đầu đợt + max_hold_s); đủ max_images → xả ngay ("cap")
    CLOSE  tin chữ / ảnh có chú thích → có đợt: gộp đợt + tin này ("text"), xả ngay; không có đợt: đi thẳng ("pass")
    OTHER  mọi loại khác (thoại, tệp, video, sticker, lệnh slash của quản trị…) → có đợt: xả đợt trước ("other-kind"), rồi tin đi riêng
    hết hạn → xả đợt ("timeout")
Chiều ngược (giữ CHỮ đi trước chờ ảnh): nhóm có
``text_first`` — bên gọi xếp tin chữ vào ``HOLD_TEXT`` khi chính sách trước LLM quyết tin đó (đứng một mình) là lượt IM bởi một luật có tên
trong ``text_first.rules`` (mẫu chữ chỉ nằm ở luật chính sách, lõi không biết mẫu nào). Đợt chế độ "text" giữ MỘT tin chữ:
    HOLD (ảnh trần) tới → gộp [chữ, ảnh] (tin gốc = ảnh), xả ngay ("image") — không giữ ảnh thêm
    tin khác của cùng người → xả chữ một mình trước ("other-kind"), rồi tin mới phân loại lại như chưa có đợt
    hết hạn (không gia hạn) → xả chữ một mình ("text-timeout") — bên gọi quyết chính sách lại → luật im
Mỗi khoá tối đa một đợt (ảnh HOẶC chữ) → hai chiều không giữ chồng nhau.
Xả đợt không có tin đóng (timeout / cap / other-kind): MỘT ảnh → ảnh đi nguyên như chưa có tính năng; từ HAI ảnh → gộp các ảnh thành một
lượt. Bên gọi quyết theo ``Release``: ``images`` rỗng = tin ``closer`` đi thẳng; ``closer`` None + một ảnh = ảnh đi nguyên;
còn lại = một tin gộp ``merged_message(release.parts())``.

Tệp cấu hình ``image-text-merge.json`` cạnh plugin (hoặc đường trong biến ``CHAT_BRIDGE_IMAGE_TEXT_MERGE_FILE``); không có tệp = TẮT hẳn::

    version            1                         bắt buộc
    groups             {"<chat_id>": {…}}        bắt buộc: nhóm bật tính năng; mỗi nhóm ghi đè được ba khoá dưới
    defaults           {…}                       tuỳ chọn: giá trị chung cho mọi nhóm
        wait_seconds       30    chờ sau ảnh trần cuối (1–300)
        max_hold_seconds   120   trần tổng tính từ ảnh đầu (≥ wait_seconds, ≤ 300 — dưới hẳn thời gian chờ 10 phút của xử lý bù)
        max_images         10    trần số ảnh một đợt (1–50); chạm trần = xả ngay
        hold_images        true  giữ ảnh trần chờ chữ đến sau; false = ảnh trần không mở đợt (vẫn đóng được đợt chữ)
        text_first         null  giữ chữ đi trước chờ ảnh: {"wait_seconds": 1–300, "rules": ["<tên luật chính sách>", …]}; null = tắt
    utc_offset         "+07:00"                  tuỳ chọn: múi giờ của giờ gửi in trong chữ lượt gộp (bỏ trống = giờ máy)
    _…                                           tuỳ ý: ghi chú
Khoá lạ / sai kiểu / ngoài khoảng → ValueError (bên gọi tắt tính năng + WARNING — không đoán ý người sửa).
"""

# Không ``from __future__ import annotations``: test nạp tệp rời (không vào sys.modules), dataclass cần chú thích kiểu là đối tượng thật.
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

FILE_NAME = "image-text-merge.json"
ENV_FILE = "CHAT_BRIDGE_IMAGE_TEXT_MERGE_FILE"
PARTS_KEY = "_gop_truoc"   # khoá riêng trên tin gộp: các tin đứng trước tin gốc, theo thứ tự (adapter dựng lượt từ đây)

HOLD, CLOSE, OTHER, HOLD_TEXT = "hold", "close", "other", "hold_text"

_DEFAULTS = {"wait_seconds": 30.0, "max_hold_seconds": 120.0, "max_images": 10}
_LIMITS = {"wait_seconds": (1.0, 300.0), "max_hold_seconds": (1.0, 300.0), "max_images": (1, 50)}
_TEXT_FIRST_KEYS = frozenset({"wait_seconds", "rules"})
_TOP_KEYS = frozenset({"version", "groups", "defaults", "utc_offset"})
_ID_RE = re.compile(r"-?[0-9]{1,30}")
_OFFSET_RE = re.compile(r"([+-])(\d{2}):(\d{2})")

# Chữ cố định của lượt gộp (lõi chung mọi kênh — không tên người / nhóm / tổ chức)
_KIND_LABEL = {"image": "ảnh", "caption": "ảnh có chú thích", "text": "chữ"}


@dataclass(frozen=True)
class GroupSettings:
    wait_s: float
    max_hold_s: float
    max_images: int
    hold_images: bool = True
    text_wait_s: Optional[float] = None            # None = không giữ chữ đi trước
    text_rules: frozenset = frozenset()            # tên luật chính sách (lượt im) cho phép giữ chữ


@dataclass(frozen=True)
class MergeConfig:
    groups: Dict[str, GroupSettings]
    utc_offset: Optional[timezone] = None

    def for_chat(self, chat_id: Any) -> Optional[GroupSettings]:
        return self.groups.get(str(chat_id))


def _settings(raw: Any, base: Dict[str, Any], where: str) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: phải là object")
    out = dict(base)
    for k, v in raw.items():
        if k.startswith("_"):
            continue
        if k == "hold_images":
            if not isinstance(v, bool):
                raise ValueError(f"{where}.hold_images: phải là true / false")
            out[k] = v
            continue
        if k == "text_first":
            out[k] = _text_first(v, f"{where}.text_first")
            continue
        if k not in _DEFAULTS:
            raise ValueError(f"{where}: khoá lạ {k!r}")
        lo, hi = _LIMITS[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or (k == "max_images" and not isinstance(v, int)):
            raise ValueError(f"{where}.{k}: sai kiểu")
        if not lo <= v <= hi:
            raise ValueError(f"{where}.{k}: ngoài khoảng {lo}–{hi}")
        out[k] = v
    return out


def _text_first(v: Any, where: str) -> Optional[Tuple[float, frozenset]]:
    if v is None:
        return None
    if not isinstance(v, dict):
        raise ValueError(f"{where}: phải là object hoặc null")
    la = [k for k in v if not k.startswith("_") and k not in _TEXT_FIRST_KEYS]
    if la:
        raise ValueError(f"{where}: khoá lạ {la[0]!r}")
    w = v.get("wait_seconds")
    if isinstance(w, bool) or not isinstance(w, (int, float)) or not 1.0 <= w <= 300.0:
        raise ValueError(f"{where}.wait_seconds: số 1–300")
    rules = v.get("rules")
    if not isinstance(rules, list) or not rules or any(not isinstance(r, str) or not r.strip() for r in rules):
        raise ValueError(f"{where}.rules: danh sách tên luật chính sách, không rỗng")
    return float(w), frozenset(r.strip() for r in rules)


def _group(values: Dict[str, Any], where: str) -> GroupSettings:
    if values["max_hold_seconds"] < values["wait_seconds"]:
        raise ValueError(f"{where}: max_hold_seconds phải ≥ wait_seconds")
    tf = values.get("text_first")
    return GroupSettings(float(values["wait_seconds"]), float(values["max_hold_seconds"]), int(values["max_images"]),
                         bool(values.get("hold_images", True)), tf[0] if tf else None, tf[1] if tf else frozenset())


def parse_config(j: Any) -> MergeConfig:
    if not isinstance(j, dict):
        raise ValueError("cấu hình phải là object")
    for k in j:
        if not k.startswith("_") and k not in _TOP_KEYS:
            raise ValueError(f"khoá lạ {k!r}")
    if j.get("version") != 1 or isinstance(j.get("version"), bool):
        raise ValueError("version phải là 1")
    if not isinstance(j.get("groups"), dict):
        raise ValueError("thiếu groups (object)")
    chung = _settings(j.get("defaults", {}), _DEFAULTS, "defaults")
    _group(chung, "defaults")
    groups: Dict[str, GroupSettings] = {}
    for chat, raw in j["groups"].items():
        if not _ID_RE.fullmatch(str(chat)):
            raise ValueError(f"groups: mã chat {chat!r} không hợp lệ")
        groups[str(chat)] = _group(_settings(raw if raw is not None else {}, chung, f"groups.{chat}"), f"groups.{chat}")
    offset = None
    if j.get("utc_offset") not in (None, ""):
        mm = _OFFSET_RE.fullmatch(str(j["utc_offset"]))
        if not mm:
            raise ValueError("utc_offset phải dạng +HH:MM")
        sign = -1 if mm.group(1) == "-" else 1
        offset = timezone(sign * timedelta(hours=int(mm.group(2)), minutes=int(mm.group(3))))
    return MergeConfig(groups, offset)


def resolve_config_path(configured: Optional[str], root: Path) -> Path:
    return Path(configured) if configured else Path(root) / FILE_NAME


def load_file(path: str) -> MergeConfig:
    with open(path, encoding="utf-8") as fh:
        return parse_config(json.load(fh))


# ---- bộ đệm --------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Release:
    """Một việc bên gọi phải làm NGAY. ``images`` = tin đã giữ, theo thứ tự (ảnh trần; hoặc MỘT tin chữ ở đợt giữ chữ — tên trường giữ từ); ``closer`` = tin đóng đợt hoặc tin đi thẳng."""
    images: Tuple[Dict[str, Any], ...]
    closer: Optional[Dict[str, Any]]
    reason: str   # pass | text | timeout | cap | other-kind | image (chữ đang giữ + ảnh) | text-timeout

    def parts(self) -> List[Dict[str, Any]]:
        return list(self.images) + ([self.closer] if self.closer is not None else [])


@dataclass
class _Batch:
    images: List[Dict[str, Any]]
    first: float
    deadline: float
    settings: GroupSettings = field(repr=False)
    mode: str = "image"   # image: ảnh trần chờ chữ · text: một tin chữ chờ ảnh


class ImageTextMerger:
    """Đợt ảnh đang giữ theo khoá (chat_id, sender_id). Không luồng, không đồng hồ riêng — bên gọi chạy trên MỘT vòng sự kiện."""

    def __init__(self) -> None:
        self._batches: Dict[Tuple[str, str], _Batch] = {}

    def offer(self, key: Tuple[str, str], m: Dict[str, Any], kind: str, settings: Optional[GroupSettings], now: float) -> List[Release]:
        b = self._batches.get(key)
        if b is not None and b.mode == "text":
            del self._batches[key]
            if kind == HOLD:
                return [Release(tuple(b.images), m, "image")]
            return [Release(tuple(b.images), None, "other-kind")] + self.offer(key, m, kind, settings, now)
        if kind == HOLD_TEXT:
            if b is None:
                if settings is not None and settings.text_wait_s:
                    self._batches[key] = _Batch([m], now, now + settings.text_wait_s, settings, "text")
                    return []
                return [Release((), m, "pass")]
            kind = CLOSE   # đợt ảnh đang giữ: chữ đóng đợt
        if kind == HOLD and (b is not None or (settings is not None and settings.hold_images)):
            if b is None:
                b = self._batches[key] = _Batch([m], now, 0.0, settings)
            else:
                b.images.append(m)
            b.deadline = min(now + b.settings.wait_s, b.first + b.settings.max_hold_s)
            if len(b.images) >= b.settings.max_images:
                del self._batches[key]
                return [Release(tuple(b.images), None, "cap")]
            return []
        if b is None:
            return [Release((), m, "pass")]
        del self._batches[key]
        if kind == CLOSE:
            return [Release(tuple(b.images), m, "text")]
        return [Release(tuple(b.images), None, "other-kind"), Release((), m, "pass")]

    def flush(self, key: Tuple[str, str]) -> Optional[Release]:
        """Xả đợt đang giữ của ``key`` (nếu có) như khi gặp tin loại khác ("other-kind") — bên gọi đưa tin của mình đi đường riêng."""
        b = self._batches.pop(key, None)
        return Release(tuple(b.images), None, "other-kind") if b is not None else None

    def due(self, now: float) -> List[Release]:
        out = []
        for key in [k for k, b in self._batches.items() if b.deadline <= now]:
            b = self._batches.pop(key)
            out.append(Release(tuple(b.images), None, "text-timeout" if b.mode == "text" else "timeout"))
        return out

    def next_deadline(self) -> Optional[float]:
        return min((b.deadline for b in self._batches.values()), default=None)

    def held_count(self) -> int:
        return sum(len(b.images) for b in self._batches.values())

    def held_chats(self) -> set:
        return {k[0] for k in self._batches}

    def drop_all(self) -> Tuple[int, int]:
        n, k = self.held_count(), len(self._batches)
        self._batches.clear()
        return n, k


# ---- tin gộp + chữ lượt ----------------------------------------------------------------------------------------------------------
def merged_message(parts: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Tin gộp = bản sao tin CUỐI (tin gốc: tin chữ đóng đợt, hoặc ảnh cuối của đợt chỉ ảnh) + ``PARTS_KEY`` = các tin trước. ``media`` của
    tin gốc giữ nguyên (tách lại được khi phải xử lý từng tin); tệp của cả lượt: ``all_media``. Không sửa tin đầu vào."""
    if len(parts) < 2:
        raise ValueError("tin gộp cần ít nhất hai tin")
    base = dict(parts[-1])
    base[PARTS_KEY] = [dict(p) for p in parts[:-1]]
    return base


def all_media(m: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Tệp đính kèm của CẢ lượt (các tin trước + tin gốc) — cho bước bỏ tệp đính kèm (strip_media) và raw_message."""
    out = [x for p in (m.get(PARTS_KEY) or []) if isinstance(p, dict) for x in (p.get("media") or [])]
    return out + list(m.get("media") or [])


@dataclass(frozen=True)
class TurnPart:
    kind: str          # image | caption | text
    message_id: str
    ts_ms: Any
    text: str


def _clock(ts_ms: Any, tz: Optional[timezone]) -> str:
    try:
        t = datetime.fromtimestamp(int(ts_ms) / 1000.0, tz) if tz is not None else datetime.fromtimestamp(int(ts_ms) / 1000.0)
    except (TypeError, ValueError, OverflowError, OSError):
        return "?"
    return t.strftime("%H:%M:%S")


def turn_text(parts: Sequence[TurnPart], id_line: Callable[[str], str], tz: Optional[timezone]) -> str:
    """Phần nội dung của lượt gộp. Mỗi tin TRƯỚC tin gốc có dòng mã tin riêng (``id_line``, đứng một mình — bộ xử lý bù neo đầu dòng);
    tin gốc (cuối) đã có dòng mã tin ở khối ngữ cảnh."""
    n = len(parts)
    so_chu = sum(1 for p in parts[:-1] if p.kind == "text")
    if so_chu and parts[-1].kind == "image":   # giữ chữ đi trước chờ ảnh
        mo_ta = f"{so_chu} tin chữ gửi trước, rồi ảnh"
    elif parts[-1].kind == "image":
        mo_ta = f"{n} ảnh"
    else:
        mo_ta = f"{n - 1} ảnh gửi trước, rồi " + ("ảnh có chú thích" if parts[-1].kind == "caption" else "tin chữ")
    dong = [f"[Gộp {n} tin liên tiếp của cùng người gửi: {mo_ta} — trả lời MỘT lần cho cả {n} tin]"]
    for i, p in enumerate(parts, 1):
        dong.append(f"--- Tin {i}/{n} · {_KIND_LABEL.get(p.kind, p.kind)} · {_clock(p.ts_ms, tz)}")
        if i < n and str(p.message_id or "").isdigit():
            dong.append(id_line(str(p.message_id)))
        dong.append(p.text)
    return "\n".join(dong)
