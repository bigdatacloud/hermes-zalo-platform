"""Tên cũ của ``features/ingress_policy.py`` — GIỮ đường này: skill / script trên máy chủ gọi thẳng theo đường tệp
(``from ingress_policy import IngressPolicy``, ``SourceFileLoader``, ``spec_from_file_location``). Chỉ là shim. ``import ingress_policy`` trả CHÍNH module ``features.ingress_policy``; nạp bằng loader khác thì tên được chép sang."""
import importlib as _importlib
import sys as _sys
from pathlib import Path as _Path


def _load_new():
    if __package__:   # nạp như gói con của plugin (Hermes): import tương đối
        return _importlib.import_module(".features.ingress_policy", __package__)
    root = str(_Path(__file__).resolve().parent)   # nạp phẳng / chạy rời (``python -I`` không đưa thư mục tệp vào sys.path)
    added = root not in _sys.path
    if added:
        _sys.path.insert(0, root)
    try:
        return _importlib.import_module("features.ingress_policy")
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
