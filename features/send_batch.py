"""Gom các tin của MỘT lần gửi thành MỘT lượt trả lời.

> "Trong zalo, mặc dù gửi nhóm ảnh và tin một lần nhưng hệ thống tách ra nhận từng tin riêng … Hãy gom mỗi lần gửi là một tin duy nhất."

Khác bộ gộp ảnh + chữ (``image_text_merge.py``, đoán theo khoảng lặng): ở đây KÊNH khai báo. Tin chuẩn hoá mang ``batch`` =
``{"id": <mã lần gửi>, "index": <thứ tự>, "total": <tổng số phần | None>}`` (app gắn lúc người dùng bấm Gửi một lần cho chữ + nhiều ảnh /
tệp). Tin không có ``batch`` không đi qua module này — kênh không khai báo chạy y như cũ.

Module THUẦN (chỉ thư viện chuẩn; đồng hồ do bên gọi đưa vào qua ``now``). Adapter (``core/adapter.py``) đặt đồng hồ, dựng lượt.

Luật (khoá đợt = (chat_id, sender_id, mã lần gửi)):
    phần tới      → giữ; hạn = min(now + chờ, phần đầu + max_hold_s). ``chờ`` = wait_s khi biết tổng, open_wait_s khi không biết (app cũ chỉ
                    đánh dấu nhóm ảnh, không ghi tổng — hết khoảng lặng là xả)
    đủ ``total``  → xả ngay ("complete"); chạm max_parts → xả ngay ("cap")
    hết hạn       → xả phần đã có ("timeout") — tệp tải lỗi / chờ duyệt không bao giờ tới, lượt không được treo
    phần tới MUỘN (đợt đã xả) → đi riêng ngay ("late"), không mở đợt mới
Xả = các phần xếp theo ``index`` (cùng index thì theo thứ tự tới). Bên gọi: một phần → tin đi nguyên; từ hai phần → một tin gộp.
"""

# Không ``from __future__ import annotations``: test nạp tệp rời (không vào sys.modules), dataclass cần chú thích kiểu là đối tượng thật.
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

BATCH_KEY = "batch"        # trên tin chuẩn hoá của kênh
SEND_KEY = "_lan_gui"      # dấu trên TIN GỘP: {"id", "total", "reason"} — adapter dựng chữ lượt theo "một lần gửi"

_ID_RE = re.compile(r"[A-Za-z0-9_-]{4,64}")
_MAX_TOTAL = 200
_CLOSED_KEEP = 500         # số đợt đã xả còn nhớ (phần tới muộn đi thẳng)

_DEFAULTS = {"wait_s": 45.0, "open_wait_s": 8.0, "max_hold_s": 180.0, "max_parts": 40}
_LIMITS = {"wait_s": (0.5, 300.0), "open_wait_s": (0.5, 300.0), "max_hold_s": (1.0, 300.0), "max_parts": (2, _MAX_TOTAL)}


@dataclass(frozen=True)
class Settings:
    wait_s: float        # chờ sau phần mới nhất khi BIẾT tổng số phần
    open_wait_s: float   # chờ sau phần mới nhất khi KHÔNG biết tổng
    max_hold_s: float    # trần tổng tính từ phần đầu (≤ 300 — dưới hẳn thời gian chờ 10 phút của xử lý bù)
    max_parts: int       # trần số phần một đợt


def settings(values: Optional[Dict[str, Any]] = None) -> Settings:
    """Giá trị mặc định, ghi đè bằng ``values`` (chuỗi / số từ biến môi trường). Sai kiểu / ngoài khoảng → ValueError."""
    out = dict(_DEFAULTS)
    for k, v in (values or {}).items():
        if k not in _DEFAULTS:
            raise ValueError(f"khoá lạ {k!r}")
        if v is None or v == "":
            continue
        try:
            so = int(str(v)) if k == "max_parts" else float(str(v))
        except ValueError:
            raise ValueError(f"{k}: sai kiểu") from None
        lo, hi = _LIMITS[k]
        if not lo <= so <= hi:
            raise ValueError(f"{k}: ngoài khoảng {lo}–{hi}")
        out[k] = so
    if out["max_hold_s"] < max(out["wait_s"], out["open_wait_s"]):
        raise ValueError("max_hold_s phải ≥ wait_s và open_wait_s")
    return Settings(float(out["wait_s"]), float(out["open_wait_s"]), float(out["max_hold_s"]), int(out["max_parts"]))


def batch_of(m: Dict[str, Any]) -> Optional[Tuple[str, int, Optional[int]]]:
    """(mã lần gửi, thứ tự, tổng | None) nếu tin mang khai báo hợp lệ; ngược lại None (tin đi như chưa có tính năng — không đoán)."""
    b = m.get(BATCH_KEY) if isinstance(m, dict) else None
    if not isinstance(b, dict):
        return None
    bid, idx, total = b.get("id"), b.get("index"), b.get("total")
    if not isinstance(bid, str) or not _ID_RE.fullmatch(bid):
        return None
    if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < _MAX_TOTAL:
        return None
    if total is not None:
        if isinstance(total, bool) or not isinstance(total, int) or not 2 <= total <= _MAX_TOTAL or idx >= total:
            return None
    return bid, idx, total


@dataclass(frozen=True)
class Release:
    """Một việc bên gọi phải làm NGAY: ``parts`` (đã xếp theo thứ tự gửi) đi thành một lượt."""
    parts: Tuple[Dict[str, Any], ...]
    batch_id: str
    total: Optional[int]
    reason: str   # complete | timeout | cap | late


class _Batch:
    __slots__ = ("parts", "first", "deadline", "total", "settings")

    def __init__(self, first: float, total: Optional[int], st: Settings) -> None:
        self.parts: List[Tuple[int, int, Dict[str, Any]]] = []   # (index, thứ tự tới, tin)
        self.first, self.deadline, self.total, self.settings = first, first, total, st

    def ordered(self) -> Tuple[Dict[str, Any], ...]:
        return tuple(p[2] for p in sorted(self.parts, key=lambda p: (p[0], p[1])))


Key = Tuple[str, str, str]


class SendBatcher:
    """Đợt đang giữ theo khoá (chat_id, sender_id, mã lần gửi). Không luồng, không đồng hồ riêng — bên gọi chạy trên MỘT vòng sự kiện."""

    def __init__(self) -> None:
        self._batches: Dict[Key, _Batch] = {}
        self._closed: "OrderedDict[Key, None]" = OrderedDict()

    def offer(self, chat_sender: Tuple[str, str], m: Dict[str, Any], st: Settings, now: float) -> Optional[List[Release]]:
        """None = tin không mang khai báo (bên gọi đưa đi như cũ). [] = đang giữ. Có Release = xả ngay."""
        b = batch_of(m)
        if b is None:
            return None
        bid, idx, total = b
        key = (str(chat_sender[0]), str(chat_sender[1]), bid)
        if key in self._closed:
            return [Release((m,), bid, total, "late")]
        cur = self._batches.get(key)
        if cur is None:
            cur = self._batches[key] = _Batch(now, total, st)
        elif cur.total is None and total is not None:
            cur.total = total
        cur.parts.append((idx, len(cur.parts), m))
        cho = cur.settings.wait_s if cur.total is not None else cur.settings.open_wait_s
        cur.deadline = min(now + cho, cur.first + cur.settings.max_hold_s)
        if cur.total is not None and len({p[0] for p in cur.parts}) >= cur.total:
            return [self._close(key, "complete")]
        if len(cur.parts) >= cur.settings.max_parts:
            return [self._close(key, "cap")]
        return []

    def due(self, now: float) -> List[Release]:
        return [self._close(key, "timeout") for key in [k for k, b in self._batches.items() if b.deadline <= now]]

    def _close(self, key: Key, reason: str) -> Release:
        b = self._batches.pop(key)
        self._closed[key] = None
        while len(self._closed) > _CLOSED_KEEP:
            self._closed.popitem(last=False)
        return Release(b.ordered(), key[2], b.total, reason)

    def next_deadline(self) -> Optional[float]:
        return min((b.deadline for b in self._batches.values()), default=None)

    def held_count(self) -> int:
        return sum(len(b.parts) for b in self._batches.values())

    def drop_all(self) -> Tuple[int, int]:
        n, k = self.held_count(), len(self._batches)
        self._batches.clear()
        return n, k


# ---- chữ của lượt ------------------------------------------------------------------------------------------------------------
_KIND_NOUN = {"image": "ảnh", "caption": "ảnh", "text": "tin chữ", "file": "tệp", "video": "video", "voice": "tin thoại"}
_KIND_LABEL = {"image": "ảnh", "caption": "ảnh có chú thích", "text": "chữ", "file": "tệp", "video": "video", "voice": "tin thoại"}


def turn_header(kinds: Sequence[str], total: Optional[int]) -> str:
    """Dòng mở đầu phần nội dung của lượt "một lần gửi" (lõi chung mọi kênh — không tên người / nhóm / tổ chức).
    ``kinds``: loại từng phần theo thứ tự (image | caption | text | file | video)."""
    n = len(kinds)
    dem: "OrderedDict[str, int]" = OrderedDict()
    for k in kinds:
        ten = _KIND_NOUN.get(k, "phần khác")
        dem[ten] = dem.get(ten, 0) + 1
    mo_ta = ", ".join(f"{so} {ten}" for ten, so in dem.items())
    thieu = f"; người gửi chọn {total} phần, {total - n} phần chưa tới (tải lỗi hoặc đang chờ duyệt)" if total is not None and total > n else ""
    return f"[MỘT lần gửi của cùng người gửi gồm {n} phần: {mo_ta}{thieu} — coi là MỘT tin, trả lời MỘT lần cho cả {n} phần]"


@dataclass(frozen=True)
class TurnPart:
    kind: str          # image | caption | text | file | video | voice
    message_id: str
    text: str


def turn_text(parts: Sequence[TurnPart], id_line: Callable[[str], str], total: Optional[int]) -> str:
    """Phần nội dung của lượt "một lần gửi". Mỗi phần TRƯỚC tin gốc có dòng mã tin riêng (``id_line``, đứng một mình — bộ xử lý bù neo
    đầu dòng); tin gốc (phần cuối) đã có dòng mã tin ở khối ngữ cảnh. Không in giờ: mọi phần gửi cùng một lúc."""
    n = len(parts)
    dong = [turn_header([p.kind for p in parts], total)]
    for i, p in enumerate(parts, 1):
        dong.append(f"--- Phần {i}/{n} · {_KIND_LABEL.get(p.kind, p.kind)}")
        if i < n and str(p.message_id or "").isdigit():
            dong.append(id_line(str(p.message_id)))
        dong.append(p.text)
    return "\n".join(dong)
