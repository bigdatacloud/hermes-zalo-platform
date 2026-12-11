"""Bộ quyền theo nhóm chat — tệp ``chat-toolsets.json`` (module generic, thuần: chỉ đọc tệp cấu hình của chính nó).

Hermes chọn bộ toolset của một lượt bằng ``platform_toolsets.<platform>`` của profile — MỘT danh sách cho mọi nhóm của profile. Điểm
mở rộng ``BasePlatformAdapter.toolsets_for_source(source)`` cho adapter trả bộ riêng theo từng chat; gateway (``run_turn.py``
``_resolve_enabled_toolsets_for_source``) gọi nó MỖI lượt, thay danh sách của platform rồi kiểm lại bằng ``_get_platform_tools`` (tên lạ
bị bỏ). Module này đọc bảng "nhóm → bộ quyền" từ tệp cấu hình để adapter trả về; lõi không biết công ty, profile hay nhóm nào.

Tên: module cũ ``chat_toolsets.py`` → ``features/toolset_policy.py``; ``ChatToolsets`` →
``ToolsetPolicy``, ``.cho()`` → ``.toolsets_for()``, ``doc_cau_hinh`` → ``parse_toolsets``, ``LoiCauHinh`` → ``ConfigError``,
``kiem_cheo`` → ``cross_check``. Đường cũ ``chat_toolsets.py`` còn là shim (skill / script trên máy chủ gọi thẳng theo đường), các tên cũ
là bí danh cuối tệp . Tên khoá JSON trong tệp cấu hình và cờ dòng lệnh ``--kiem`` GIỮ NGUYÊN (tệp do script khác sinh ra).

Lược đồ ``chat-toolsets.json`` (``phien_ban`` 1; mẫu giả ``chat-toolsets.json.mau``)::

    phien_ban   1                                            bắt buộc
    bo          {"<tên bộ>": {"toolsets": [...], "mcp": [...]}}   bộ quyền đặt tên; toolsets = tên toolset Hermes, mcp = TÊN TRẦN khoá
                                                             mcp_servers (KHÔNG có tiền tố "mcp-")
    nhom        {"<chat_id>": {"ten": "...", "bo": ["<tên bộ>", ...]}}
    _…          tuỳ ý (ghi chú)                            khoá lạ khác → tệp hỏng

Kết quả cho một chat = hợp ``toolsets`` + hợp ``mcp`` của các bộ, sắp xếp. Không có tên MCP nào → thêm ``no_mcp``: Hermes coi danh sách
không ghi server nào là "mọi server" (``hermes_cli/tools_config.py::_merge_mcp_servers``), và tên dạng ``mcp-<x>`` KHÔNG phải danh sách
cho phép (chỉ tên trần mới lọc) — hai bẫy này là lý do lược đồ cấm tiền tố ``mcp-`` và tự thêm ``no_mcp``. Mỗi nhóm phải có ít nhất một
toolset không phải MCP (danh sách chỉ ``no_mcp`` = phiên không có tool nào, Hermes cảnh báo "has no valid toolsets").

Luật nạp:
  * thiếu tệp → ``None`` cho mọi chat (adapter trả ``None`` = Hermes dùng ``platform_toolsets`` của profile, y như khi chưa có tính năng);
  * tệp hỏng ngay lần nạp đầu → ``None`` cho mọi chat + WARNING ``Zalo-user: bộ quyền nhóm: … hỏng`` (lùi về danh sách của profile — người
    vận hành phải đặt danh sách đó là bộ HẸP an toàn);
  * tệp hỏng SAU khi đã nạp tốt (sửa dở) → giữ bản đã nạp + WARNING;
  * tệp bị XOÁ sau khi đã nạp tốt → ``None`` ngay (xoá tệp là công tắc tắt) + WARNING;
  * đổi tệp hợp lệ → tự nạp lại ở lượt kế tiếp (so mtime + cỡ + inode + ctime), không cần restart.
WARNING cùng nội dung tối đa 10 phút một lần. Chỉ dùng thư viện chuẩn (``core.settings`` nếu nạp được); không import module anh em nào khác.

Dòng lệnh (kiểm chéo trước khi chép tệp lên máy chủ — mọi tên MCP phải có trong ``mcp_servers`` của profile mà route của nhóm trỏ tới, vì
Hermes lặng lẽ bỏ tên không có)::

    python3 features/toolset_policy.py --check <tệp> [--hermes-home /opt/data] [--profile-config <profile>=<config.yaml> ...]

``--kiem`` (tên cũ của ``--check``) và đường cũ ``chat_toolsets.py`` vẫn chạy.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:  # Package import in Hermes; flat import in standalone regression tests.
    from ..core.settings import env
except ImportError:  # pragma: no cover - exercised by standalone tests
    try:
        from core.settings import env
    except ImportError:  # nạp RỜI một mình (scripts/kiem_chat_toolsets_hermes.py exec nguồn tệp này): đọc tên mới rồi tên cũ, không cảnh báo
        def env(name: str, *legacy: str, default: Optional[str] = None) -> Optional[str]:
            for k in (name, *legacy):
                if os.environ.get(k):
                    return os.environ[k]
            return default

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
ENV_NAME = "CHAT_BRIDGE_CHAT_TOOLSETS_FILE"   # tên dùng chung của cầu nối; tên cũ LEGACY_ENV_NAME vẫn đọc (cảnh báo một lần)
LEGACY_ENV_NAME = "ZALO_USER_CHAT_TOOLSETS_FILE"
FILE_NAME = "chat-toolsets.json"
# Gốc plugin = cha của features/. Tính MỘT LẦN lúc nạp (không đọc lại __file__ về sau — shim cũ có thể nạp lại module trong cùng tiến trình).
PLUGIN_DIR = Path(__file__).resolve().parent.parent
REMIND_INTERVAL_S = 600
NO_MCP = "no_mcp"
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_CHAT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class ConfigError(ValueError):
    """Tệp chat-toolsets.json sai lược đồ."""


def _name_list(value: Any, where: str) -> List[str]:
    if not isinstance(value, list):
        raise ConfigError(f"{where} phải là danh sách")
    names: List[str] = []
    for x in value:
        if not isinstance(x, str) or not _NAME_RE.match(x):
            raise ConfigError(f"{where}: tên không hợp lệ {x!r}")
        names.append(x)
    return names


def parse_toolsets(document: Any) -> Dict[str, List[str]]:
    """Kiểm lược đồ, trả {chat_id: danh sách toolset đã ghép}. Sai lược đồ → ConfigError."""
    if not isinstance(document, dict):
        raise ConfigError("gốc tệp phải là đối tượng JSON")
    unknown = [k for k in document if k not in ("phien_ban", "bo", "nhom") and not str(k).startswith("_")]
    if unknown:
        raise ConfigError(f"khoá lạ ở gốc: {unknown}")
    if document.get("phien_ban") != SCHEMA_VERSION or isinstance(document.get("phien_ban"), bool):
        raise ConfigError(f"phien_ban phải là {SCHEMA_VERSION}")
    bundles_raw, groups_raw = document.get("bo"), document.get("nhom")
    if not isinstance(bundles_raw, dict) or not isinstance(groups_raw, dict):
        raise ConfigError("thiếu `bo` hoặc `nhom` (đối tượng; không có gì thì ghi {})")
    bundles: Dict[str, Tuple[List[str], List[str]]] = {}
    for name, bundle in bundles_raw.items():
        if str(name).startswith("_"):
            continue
        if not _NAME_RE.match(str(name)) or not isinstance(bundle, dict):
            raise ConfigError(f"bộ {name!r} không hợp lệ")
        unknown = [k for k in bundle if k not in ("toolsets", "mcp") and not str(k).startswith("_")]
        if unknown:
            raise ConfigError(f"bộ {name}: khoá lạ {unknown}")
        toolsets = _name_list(bundle.get("toolsets", []), f"bộ {name}.toolsets")
        mcp = _name_list(bundle.get("mcp", []), f"bộ {name}.mcp")
        for x in toolsets:
            if x == NO_MCP:
                raise ConfigError(f"bộ {name}: không ghi {NO_MCP} (module tự thêm khi bộ không có MCP)")
        for x in mcp:
            if x.startswith("mcp-") or x == NO_MCP:
                raise ConfigError(f"bộ {name}.mcp: ghi TÊN TRẦN khoá mcp_servers, không ghi {x!r} "
                                  "(dạng mcp-<x> không lọc — Hermes bật MỌI server)")
        if not toolsets and not mcp:
            raise ConfigError(f"bộ {name} rỗng")
        bundles[str(name)] = (toolsets, mcp)
    result: Dict[str, List[str]] = {}
    for chat, group in groups_raw.items():
        if str(chat).startswith("_"):
            continue
        if not _CHAT_ID_RE.match(str(chat)) or not isinstance(group, dict):
            raise ConfigError(f"nhóm {chat!r} không hợp lệ")
        unknown = [k for k in group if k not in ("ten", "bo") and not str(k).startswith("_")]
        if unknown:
            raise ConfigError(f"nhóm {chat}: khoá lạ {unknown}")
        if "ten" in group and not isinstance(group["ten"], str):
            raise ConfigError(f"nhóm {chat}: `ten` phải là chuỗi")
        bundle_names = _name_list(group.get("bo"), f"nhóm {chat}.bo")
        if not bundle_names:
            raise ConfigError(f"nhóm {chat}: `bo` rỗng")
        toolsets_set: set = set()
        mcp_set: set = set()
        for bundle_name in bundle_names:
            if bundle_name not in bundles:
                raise ConfigError(f"nhóm {chat}: bộ {bundle_name!r} chưa khai ở `bo`")
            toolsets_set.update(bundles[bundle_name][0])
            mcp_set.update(bundles[bundle_name][1])
        if not toolsets_set:
            raise ConfigError(f"nhóm {chat}: phải có ít nhất một toolset không phải MCP (chỉ MCP / no_mcp = phiên không có tool)")
        result[str(chat)] = sorted(toolsets_set) + (sorted(mcp_set) if mcp_set else [NO_MCP])
    return result


class ToolsetPolicy:
    """Nạp ``chat-toolsets.json`` (``CHAT_BRIDGE_CHAT_TOOLSETS_FILE`` / tên cũ ``ZALO_USER_CHAT_TOOLSETS_FILE`` hoặc
    ``<plugin>/chat-toolsets.json``), nạp lại khi tệp đổi.

    ``toolsets_for(chat_id)`` trả danh sách toolset cho chat hoặc None (chat không khai / chưa có tệp hợp lệ). Gọi từ nhiều luồng được; mỗi
    lần gọi một lệnh stat, đổi tệp thì đọc lại. Không bao giờ ném."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self._fixed_path = Path(path) if path else None
        self.path: Optional[str] = None
        self.sig: Optional[tuple] = None
        self.good: Optional[Dict[str, List[str]]] = None
        self._lock = threading.Lock()
        self._last_warned: Dict[str, float] = {}
        self._reported_missing = False
        self._was_lost = False

    def config_file(self) -> Path:
        if self._fixed_path is not None:
            return self._fixed_path
        configured = env(ENV_NAME, LEGACY_ENV_NAME)
        return Path(configured).expanduser() if configured else PLUGIN_DIR / FILE_NAME

    def _warn(self, message: str) -> None:
        now = time.monotonic()
        if now - self._last_warned.get(message, -1e9) >= REMIND_INTERVAL_S:
            self._last_warned[message] = now
            logger.warning("Zalo-user: bộ quyền nhóm: %s", message)

    def _load(self) -> Optional[Dict[str, List[str]]]:
        p = self.config_file()
        if str(p) != self.path:
            self.path, self.sig, self.good, self._reported_missing, self._was_lost = str(p), None, None, False, False
        try:
            st = p.stat()
        except FileNotFoundError:
            if self.good is not None:   # đã nạp tốt rồi bị xoá: xoá tệp là công tắc tắt → về platform_toolsets ngay
                self.good, self.sig, self._was_lost = None, None, True
            if self._was_lost or env(ENV_NAME, LEGACY_ENV_NAME):
                self._warn(f"{p} không có — mọi nhóm dùng platform_toolsets của profile")
            elif not self._reported_missing:
                self._reported_missing = True
                logger.info("Zalo-user: bộ quyền nhóm: không có %s — mọi nhóm dùng platform_toolsets của profile", p)
            return None
        except OSError as exc:
            self._warn(f"{p} không đọc được ({exc}) — " + ("giữ bản đã nạp" if self.good is not None else "dùng platform_toolsets"))
            return self.good
        sig = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
        self._was_lost = False
        if sig == self.sig:
            return self.good
        try:
            fresh = parse_toolsets(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            self.sig = sig
            if self.good is not None:
                self._warn(f"{p} hỏng ({exc}) — giữ bản đã nạp")
            else:
                self._warn(f"{p} hỏng ({exc}) — mọi nhóm dùng platform_toolsets của profile cho tới khi sửa")
            return self.good
        self.sig, self.good = sig, fresh
        logger.info("Zalo-user: bộ quyền nhóm: nạp %s — %d nhóm", p, len(fresh))
        return self.good

    def toolsets_for(self, chat_id: Any) -> Optional[List[str]]:
        try:
            with self._lock:
                table = self._load()
            if not table:
                return None
            toolsets = table.get(str(chat_id or ""))
            return list(toolsets) if toolsets else None
        except Exception as exc:  # pragma: no cover - không bao giờ làm hỏng lượt
            logger.warning("Zalo-user: bộ quyền nhóm: lỗi bất ngờ %s — dùng platform_toolsets", exc)
            return None

    cho = toolsets_for   # tên cũ 


# ---------------------------------------------------------------------------------------------------------------------------------
# Kiểm chéo với cấu hình Hermes (chạy tay / công cụ triển khai, KHÔNG chạy trong gateway)
# ---------------------------------------------------------------------------------------------------------------------------------

def cross_check(document: Any, routes: Dict[str, str], mcp_of_profile: Dict[str, set]) -> Tuple[List[str], List[str]]:
    """(lỗi, ghi chú). routes = {chat_id: profile} (platform của tệp này); mcp_of_profile = {profile: {tên khoá mcp_servers}}.

    Lỗi: tệp sai lược đồ; nhóm có route mà tên MCP không có trong mcp_servers của profile đó (Hermes lặng lẽ bỏ tên → nhóm thiếu tool).
    Ghi chú: nhóm khai trong tệp mà chưa có route (bộ quyền chưa có hiệu lực tới khi gắn route)."""
    errors: List[str] = []
    notes: List[str] = []
    try:
        table = parse_toolsets(document)
    except ConfigError as exc:
        return [f"tệp sai lược đồ: {exc}"], notes
    bundles = {k: v for k, v in (document.get("bo") or {}).items() if not str(k).startswith("_")}
    for chat, group in (document.get("nhom") or {}).items():
        if str(chat).startswith("_"):
            continue
        profile = routes.get(str(chat))
        label = group.get("ten") or ""
        if not profile:
            notes.append(f"{chat} {label}: chưa có route — bộ quyền chưa có hiệu lực")
            continue
        available = mcp_of_profile.get(profile)
        if available is None:
            errors.append(f"{chat} {label}: route → {profile} nhưng không đọc được mcp_servers của {profile}")
            continue
        for bundle_name in group.get("bo") or []:
            for server in (bundles.get(bundle_name) or {}).get("mcp", []):
                if server not in available:
                    errors.append(f"{chat} {label}: bộ {bundle_name} cần MCP {server!r} — profile {profile} không có khoá này")
    if not table and not errors:
        notes.append("tệp không khai nhóm nào")
    return errors, notes


def _routes_and_mcp(hermes_home: Path, platform: str, overrides: Dict[str, Path]) -> Tuple[Dict[str, str], Dict[str, set]]:
    import yaml  # có sẵn trong container Hermes; chỉ dùng ở dòng lệnh

    raw = yaml.safe_load((hermes_home / "config.yaml").read_text(encoding="utf-8")) or {}
    routes = {str(r["chat_id"]): str(r.get("profile") or "") for r in (raw.get("gateway") or {}).get("profile_routes") or []
              if isinstance(r, dict) and str(r.get("platform", "")).lower() == platform and r.get("chat_id")
              and r.get("enabled", True) is not False}
    mcp: Dict[str, set] = {}
    for profile in set(routes.values()):
        config_file = overrides.get(profile) or hermes_home / "profiles" / profile / "config.yaml"
        try:
            c = yaml.safe_load(Path(config_file).read_text(encoding="utf-8")) or {}
        except OSError:
            continue
        mcp[profile] = {str(k) for k in (c.get("mcp_servers") or {})}
    return routes, mcp


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Kiểm chat-toolsets.json với route + mcp_servers của Hermes (chỉ đọc).")
    ap.add_argument("--check", "--kiem", dest="source", required=True, help="đường tệp chat-toolsets.json cần kiểm (--kiem: tên cũ)")
    ap.add_argument("--hermes-home", default=os.getenv("HERMES_HOME", "/opt/data"))
    ap.add_argument("--platform", default="zalo-user")
    ap.add_argument("--profile-config", action="append", default=[], metavar="PROFILE=ĐƯỜNG",
                    help="dùng config.yaml này cho profile (kiểm bản sắp triển khai)")
    ap.add_argument("--route", action="append", default=[], metavar="CHAT=PROFILE",
                    help="giả định route này (kiểm trước khi sửa route)")
    a = ap.parse_args(argv)
    overrides = {}
    for x in a.profile_config:
        profile, _, config_file = x.partition("=")
        overrides[profile] = Path(config_file)
    try:
        document = json.loads(Path(a.source).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"LỖI: không đọc được {a.source}: {exc}")
        return 1
    routes, mcp = _routes_and_mcp(Path(a.hermes_home), a.platform, overrides)
    for x in a.route:
        chat, _, profile = x.partition("=")
        routes[chat] = profile
    for profile in set(routes.values()) - set(mcp):
        if profile in overrides:
            import yaml
            mcp[profile] = {str(k) for k in ((yaml.safe_load(overrides[profile].read_text(encoding="utf-8")) or {}).get("mcp_servers") or {})}
    errors, notes = cross_check(document, routes, mcp)
    for x in notes:
        print("ghi chú:", x)
    for x in errors:
        print("LỖI:", x)
    if not errors:
        print(f"ĐẠT: {len(parse_toolsets(document))} nhóm, mọi tên MCP có trong profile của route")
    return 1 if errors else 0


# Tên cũ (tiếng Việt) — skill / script trên máy chủ nạp module qua shim chat_toolsets.py và gọi các tên này (script ngoài:
# ChatToolsets(path=…).cho; script nghiệm thu của bên triển khai: doc_cau_hinh).
ChatToolsets = ToolsetPolicy
LoiCauHinh = ConfigError
doc_cau_hinh = parse_toolsets
kiem_cheo = cross_check


if __name__ == "__main__":
    raise SystemExit(main())
