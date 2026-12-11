"""Chốt chặn nhóm (group-guard.json) bản Python cho kênh ``workchat`` (khoá cũ ``chat-noibo``) — CÙNG tệp, CÙNG luật với ``groupGuard`` của
sidecar/sidecar.js. Đường Zalo vẫn chặn ở sidecar.

Luật (xem sidecar.js napGuard / groupGuard): nhóm được bảo vệ chỉ nhận tệp có tên khớp một mẫu ``tep``, chữ không khớp
``cam_noi_dung``; nhóm không được bảo vệ không nhận tệp "độc quyền" (``tep_doc_quyen``); DM không chặn. Không có tệp = không chặn
(trừ ``ZALO_GROUP_GUARD_REQUIRED``); tệp hỏng = chặn mọi tệp vào nhóm, đã nạp tốt trước đó thì giữ luật cũ. Đọc lại khi tệp đổi.

Tên: module cũ ``group_guard.py`` → ``features/outbound_guard.py``; ``kiem_gui`` →
``check_outbound`` (bí danh cũ ``kiem_gui`` cuối tệp; đường cũ ``group_guard.py`` còn là shim). Tên khoá JSON của
``group-guard.json`` và hai biến ``ZALO_GROUP_GUARD_FILE`` / ``ZALO_GROUP_GUARD_REQUIRED`` GIỮ NGUYÊN — ``sidecar.js`` đọc cùng tên, đổi một
phía là hai điểm chặn lệch nhau.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

FILE_NAME = "group-guard.json"
# Gốc plugin = cha của features/. Tính MỘT LẦN lúc nạp (không đọc lại __file__ về sau — shim cũ có thể nạp lại module trong cùng tiến trình).
PLUGIN_DIR = Path(__file__).resolve().parent.parent
_LOCK = threading.Lock()
_LOADED: Dict[str, Any] = {"sig": None, "cfg": None}
_EMPTY = {"groups": {}, "exclusive": [], "error": None, "broken": False}


def guard_file() -> Path:
    return Path(os.getenv("ZALO_GROUP_GUARD_FILE") or str(PLUGIN_DIR / FILE_NAME))


def _required() -> bool:
    return str(os.getenv("ZALO_GROUP_GUARD_REQUIRED", "")).strip().lower() in ("1", "true", "yes", "on")


def parse_rules(text: str) -> Dict[str, Any]:
    document = json.loads(text)
    if not isinstance(document, dict) or document.get("phien_ban") != 1:
        raise ValueError("group-guard: phien_ban phải là 1")

    def regex(value: Any, where: str):
        if not isinstance(value, str) or not value:
            raise ValueError(f"group-guard: {where} phải là chuỗi regex")
        return re.compile(value, re.I)

    groups = {}
    for group_id, group in (document.get("nhom") or {}).items():
        if not re.fullmatch(r"-?[0-9]{1,30}", str(group_id)):
            raise ValueError(f"group-guard: mã nhóm '{group_id}' không hợp lệ")
        if not isinstance(group, dict) or not isinstance(group.get("ten"), str) or not isinstance(group.get("tep"), list):
            raise ValueError(f"group-guard: nhom.{group_id} cần ten + tep[]")
        groups[str(group_id)] = {
            "name": group["ten"],
            "files": [regex(s, f"nhom.{group_id}.tep[{i}]") for i, s in enumerate(group["tep"])],
            "forbidden": regex(group["cam_noi_dung"], f"nhom.{group_id}.cam_noi_dung") if group.get("cam_noi_dung") else None,
            "forbidden_reason": str(group.get("ly_do_cam") or "không nhận nội dung này"),
        }
    exclusive = [{"pattern": regex((d or {}).get("mau"), f"tep_doc_quyen[{i}].mau"),
                  "reason": str((d or {}).get("ly_do") or "tệp này chỉ được gửi vào nhóm được phép")}
                 for i, d in enumerate(document.get("tep_doc_quyen") or [])]
    return {"groups": groups, "exclusive": exclusive, "error": None, "broken": False}


def load_rules() -> Dict[str, Any]:
    path = guard_file()
    with _LOCK:
        try:
            st = path.stat()
        except FileNotFoundError:
            last_good = _LOADED["cfg"]
            if _required():
                if last_good and not last_good["broken"] and last_good["groups"]:
                    return last_good
                return {**_EMPTY, "broken": True, "error": f"thiếu tệp bắt buộc {path}"}
            return dict(_EMPTY)
        except OSError as exc:
            return {**_EMPTY, "broken": True, "error": f"không đọc được {path}: {exc}"}
        sig = (st.st_mtime_ns, st.st_size)
        if sig == _LOADED["sig"] and _LOADED["cfg"] is not None:
            return _LOADED["cfg"]
        try:
            cfg = parse_rules(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            previous = _LOADED["cfg"]
            cfg = {**previous, "error": f"{path} vừa sửa bị hỏng ({exc}) — giữ luật trước"} if previous and not previous["broken"] else \
                {**_EMPTY, "broken": True, "error": f"{path} hỏng ({exc}) — chặn mọi tệp gửi vào nhóm"}
        _LOADED.update(sig=sig, cfg=cfg)
        return cfg


def _basename(path: str) -> str:
    return re.sub(r"---[0-9a-f-]{8,}(?=\.[a-z0-9]+$)", "", str(path).replace("\\", "/").split("/")[-1], flags=re.I)


def check_outbound(chat_id: str, is_group: bool, paths: List[str], text: str, cfg: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Lý do chặn (bắt đầu ``BLOCKED_BY_GROUP_GUARD:`` như sidecar, adapter nhận ra tiền tố này) hoặc None."""
    cfg = cfg or load_rules()
    group = cfg["groups"].get(str(chat_id))
    lowered = str(text or "").lower()
    if group is None:
        if cfg["broken"] and paths and is_group:
            return f"BLOCKED_BY_GROUP_GUARD: cấu hình chốt chặn hỏng — không gửi tệp vào nhóm ({cfg['error']})"
        if not is_group:
            return None
        for rule in cfg["exclusive"]:
            if any(rule["pattern"].search(_basename(p)) for p in paths):
                return f"BLOCKED_BY_GROUP_GUARD: {rule['reason']}"
        return None
    rejected = [_basename(p) for p in paths if not any(r.search(_basename(p)) for r in group["files"])]
    if rejected:
        return f"BLOCKED_BY_GROUP_GUARD: nhóm {group['name']} không nhận file {', '.join(rejected)}"
    if group["forbidden"] and group["forbidden"].search(lowered):
        return f"BLOCKED_BY_GROUP_GUARD: nhóm {group['name']} {group['forbidden_reason']}"
    return None


# Tên cũ (tiếng Việt) — transports/workchat/transport.py từng nạp ``kiem_gui`` từ group_guard.py; đường cũ còn là shim.
kiem_gui = check_outbound
