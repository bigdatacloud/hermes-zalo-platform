"""Sổ gửi đi ("bổ sung tính năng thu hồi ngay vào cả zalo lẫn ứng dụng chat") — phần Python.

Cùng định dạng với ``sidecar/so-gui-di.js`` (bản Node ghi sổ của kênh Zalo): JSON Lines, một tệp mỗi nền tảng (``<nền tảng>.jsonl``, quá
cỡ đổi thành ``.1``) trong thư mục ``SO_GUI_DI_DIR`` — không có thì ``<gốc Hermes>/logs/so-gui-di`` với gốc suy từ chỗ đặt plugin
(``<gốc>/plugins/<plugin>``), KHÔNG từ ``HERMES_HOME`` (tiến trình gửi của một profile có ``HERMES_HOME`` riêng). Nhật ký thu hồi:
``thu-hoi.jsonl`` cùng thư mục. Bộ vận chuyển workchat ghi dòng ``gui``; lệnh ``tools/thu-hoi-tin/thu_hoi_tin.py`` đọc. Ghi sổ là PHỤ:
mọi hàm ghi trả True / False, không ném. Spec README.md §3.1.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES_DEFAULT = 20 * 1024 * 1024
TOM_TAT_MAX = 80
LOG_NAME = "thu-hoi.jsonl"


def so_dir(env: Optional[Dict[str, str]] = None, plugin_root: Path = PLUGIN_ROOT) -> Path:
    env = os.environ if env is None else env
    v = str(env.get("SO_GUI_DI_DIR") or "").strip()
    return Path(v).resolve() if v else (Path(plugin_root).resolve().parents[1] / "logs" / "so-gui-di")


def so_file(directory: Path, platform: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", platform or ""):
        raise ValueError(f"tên nền tảng sai dạng: {platform!r}")
    return Path(directory) / f"{platform}.jsonl"


def tom_tat(s: Any) -> str:
    t = re.sub(r"\s+", " ", str(s or "")).strip()
    return t if len(t) <= TOM_TAT_MAX else t[: TOM_TAT_MAX - 1] + "…"


def meta_of(req: Optional[Dict[str, Any]], env: Optional[Dict[str, str]] = None) -> Dict[str, Optional[str]]:
    """profile / khoá cổng gửi: trường ``so_gui`` của lệnh, không có thì biến môi trường ``SO_GUI_PROFILE`` / ``SO_GUI_KHOA``."""
    env = os.environ if env is None else env
    sg = (req or {}).get("so_gui") if isinstance((req or {}).get("so_gui"), dict) else {}
    def pick(k: str, e: str) -> Optional[str]:
        return tom_tat(sg.get(k) or env.get(e) or "")[:64] or None
    return {"profile": pick("profile", "SO_GUI_PROFILE"), "khoa": pick("khoa", "SO_GUI_KHOA")}


def _append(path: Path, lines: Iterable[Dict[str, Any]], max_bytes: int) -> bool:
    rows = [json.dumps(x, ensure_ascii=False) for x in lines if x]
    if not rows:
        return True
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if path.stat().st_size > max_bytes:
                os.replace(path, path.with_name(path.name + ".1"))
        except FileNotFoundError:
            pass
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(rows) + "\n")
        return True
    except (OSError, ValueError):
        return False


def append_lines(lines: Iterable[Dict[str, Any]], platform: str, directory: Optional[Path] = None,
                 max_bytes: Optional[int] = None) -> bool:
    try:
        mb = max_bytes or int(os.environ.get("SO_GUI_DI_MAX_BYTES") or MAX_BYTES_DEFAULT)
        return _append(so_file(directory or so_dir(), platform), lines, mb)
    except (OSError, ValueError):
        return False


def _read(paths: List[Path]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for p in paths:
        try:
            txt = p.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in txt.splitlines():
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                out.append(d)
    return out


def read_lines(platform: str, directory: Optional[Path] = None) -> List[Dict[str, Any]]:
    f = so_file(directory or so_dir(), platform)
    return _read([f.with_name(f.name + ".1"), f])


def log_recall(entries: Iterable[Dict[str, Any]], directory: Optional[Path] = None) -> bool:
    return _append(Path(directory or so_dir()) / LOG_NAME, entries, MAX_BYTES_DEFAULT)


def read_recall_log(directory: Optional[Path] = None) -> List[Dict[str, Any]]:
    f = Path(directory or so_dir()) / LOG_NAME
    return _read([f.with_name(f.name + ".1"), f])


def gui_line(platform: str, *, chat_id: str, kieu: str, ma_tin: Optional[str], phan: str, thu_tu: int, luot: str,
             meta: Dict[str, Optional[str]], tom: Any = "", now_ms: Optional[int] = None, **extra: Any) -> Dict[str, Any]:
    """Một dòng ``gui`` (cùng khoá với bản Node); ``extra`` = trường riêng nền tảng (workchat: ``ma_tin_app``, ``conv``)."""
    return {"v": 1, "loai": "gui", "nen_tang": platform, "chat_id": str(chat_id), "kieu": "group" if kieu == "group" else "user",
            "luc": int(now_ms if now_ms is not None else time.time() * 1000), "luot": luot, "profile": meta.get("profile"),
            "khoa": meta.get("khoa"), "nguon": extra.pop("nguon", "plugin"), "ma_tin": None if ma_tin is None else str(ma_tin),
            "ma_tin_cli": extra.pop("ma_tin_cli", None), "phan": phan, "thu_tu": int(thu_tu), "tom_tat": tom_tat(tom), **extra}


def new_luot() -> str:
    return f"{os.getpid()}-{int(time.time() * 1000)}-{os.urandom(3).hex()}"
