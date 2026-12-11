"""Tên cũ của ``features/chat_log.py``, giữ cho bên gọi theo đường tệp cũ. Chỉ là shim. ``import zalo_chat_log`` trả CHÍNH module ``features.chat_log``; nạp bằng loader khác thì tên được chép sang (bí danh tên cũ
nằm cuối module mới). Lõi / kênh nạp thẳng ``features.chat_log``."""
import importlib as _importlib
import sys as _sys
from pathlib import Path as _Path


def _load_new():
    if __package__:   # nạp như gói con của plugin (Hermes): import tương đối
        return _importlib.import_module(".features.chat_log", __package__)
    root = str(_Path(__file__).resolve().parent)   # nạp phẳng / chạy rời (``python -I`` không đưa thư mục tệp vào sys.path)
    added = root not in _sys.path
    if added:
        _sys.path.insert(0, root)
    try:
        return _importlib.import_module("features.chat_log")
    finally:
        if added:   # chỉ mượn đường lúc import: thư mục plugin có tools/, scripts/… không được che gói của Hermes về sau
            try:
                _sys.path.remove(root)
            except ValueError:
                pass


_new = _load_new()
globals().update({k: v for k, v in vars(_new).items() if not (k.startswith("__") and k.endswith("__"))})
if __name__ != "__main__" and getattr(_sys.modules.get(__name__), "__dict__", None) is globals():   # nạp qua import: lần import sau cũng nhận module mới
    _sys.modules[__name__] = _new
