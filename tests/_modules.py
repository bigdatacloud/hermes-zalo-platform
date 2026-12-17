"""Bảng nạp mô-đun cho test: một nơi biết tệp của từng mô-đun nằm ở đâu.

Test nạp mô-đun qua TÊN LOGIC (`_modules.load("adapter")`) thay vì ghép đường `ROOT / "adapter.py"` — dời / đổi tên tệp chỉ phải sửa
bảng MODULES dưới đây, không động tới từng tệp test. Đường trong bảng tính từ gốc plugin (cha của thư mục tests).

`load` làm đúng như các test từng tự làm (spec_from_file_location → module_from_spec → exec_module), KHÔNG đăng ký vào sys.modules: tên
module (tham số `name`, mặc định = tên logic) vẫn do từng test đặt như trước để trạng thái cô lập giữa các test không đổi.
Canh gác sổ chat thật (test_co_lap_so_chat.py) cũng đọc tên logic của adapter / sổ chat từ đây — thêm tên logic mới có thể mở sổ chat thì
thêm vào regex ở đó.
"""
import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]

MODULES = {
    # adapter Zalo: tệp THẬT (dời sang transports/zalo/); adapter.py ở gốc chỉ là shim chép tên — test vá tên cấp mô-đun
    # (CRED_PATH, SEND_OUTBOX, _SidecarProc…) phải vá đúng mô-đun mà mã đọc, nên nạp tệp thật
    "adapter": "transports/zalo/adapter.py",
    "bot_adapter": "bot_adapter.py",
    "bot_api": "bot_api.py",
    # bốn tính năng dời tiếp: capture_compat.py / media_batch.py / zalo_chat_log.py / zalo_knowledge.py ở gốc chỉ còn là shim
    "chat_log": "features/chat_log.py",
    "knowledge": "features/knowledge_base.py",
    "media_capture": "features/media_capture.py",
    "media_batch": "features/media_batch.py",
    # ba tính năng dời sang features/: ingress_policy.py / chat_toolsets.py / group_guard.py ở gốc chỉ còn là shim — test nạp tệp thật
    "ingress_policy": "features/ingress_policy.py",
    "toolset_policy": "features/toolset_policy.py",
    "outbound_guard": "features/outbound_guard.py",
    # ba tính năng dời tiếp: giam_sat.py / xu_ly_bu.py ở gốc chỉ còn là shim; hàm _cach_goi của core thành ContactTitles
    "group_monitor": "features/group_monitor.py",
    "reply_recovery": "features/reply_recovery.py",
    "lost_turns": "features/lost_turns.py",
    "contact_titles": "features/contact_titles.py",
    "image_text_merge": "features/image_text_merge.py",   # gộp ảnh trần + tin chữ cùng người gửi
    "send_batch": "features/send_batch.py",   # gom các tin của một lần gửi do kênh khai báo
    "package": "__init__.py",
}


def path(logical: str) -> Path:
    """Đường tệp của mô-đun logic."""
    try:
        return ROOT / MODULES[logical]
    except KeyError:
        raise KeyError(f"_modules: chưa có tên logic {logical!r} trong MODULES") from None


def spec(logical: str, name: Optional[str] = None, *, package: bool = False):
    """ModuleSpec của mô-đun logic. package=True: nạp như gói (có submodule_search_locations = thư mục chứa tệp), cho `__init__.py`."""
    p = path(logical)
    kwargs = {"submodule_search_locations": [str(p.parent)]} if package else {}
    return importlib.util.spec_from_file_location(name or logical, p, **kwargs)


def load(logical: str, name: Optional[str] = None) -> ModuleType:
    """Nạp mô-đun logic thành module mới (mỗi lần gọi một bản riêng, không vào sys.modules); `name` = tên module, mặc định = tên logic."""
    s = spec(logical, name)
    assert s and s.loader, f"_modules: không dựng được spec cho {logical!r}"
    module = importlib.util.module_from_spec(s)
    s.loader.exec_module(module)
    return module
