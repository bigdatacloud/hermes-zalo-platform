"""Shim: mã adapter Zalo dời sang ``transports/zalo/adapter.py`` (lớp ``ZaloAdapter``).

Đường cũ giữ cho nơi gọi cũ. Mọi tên cấp mô-đun của
mô-đun mới được chép sang đây (cùng đối tượng) — kể cả ``ZaloUserAdapter`` (= ``ZaloAdapter``), ``register``, ``_SidecarProc``,
``_standalone_connect_request``. Chỉ để ĐỌC: gán lại một tên ở shim KHÔNG đổi mã đang chạy — muốn vá thì vá ở
``transports.zalo.adapter``.
"""
try:  # gói Hermes
    from .transports.zalo import adapter as _impl
except ImportError:  # nạp phẳng (test, script): gốc plugin nằm trên sys.path
    from transports.zalo import adapter as _impl  # type: ignore

globals().update({k: v for k, v in vars(_impl).items() if not (k.startswith("__") and k.endswith("__"))})
