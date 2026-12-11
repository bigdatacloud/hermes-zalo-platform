"""Shim: nền tảng ``chat-noibo`` dời sang ``transports/workchat/adapter.py`` (lớp ``WorkchatAdapter``).

Đường cũ giữ cho ``__init__.py`` (``from .chat_noibo_adapter import register``) và nơi gọi cũ. Mọi tên cấp mô-đun của mô-đun mới được chép
sang đây (cùng đối tượng), cộng tên lớp cũ ``ChatNoiboAdapter`` (= ``WorkchatAdapter``). Không nạp mã Zalo nào. Chỉ để ĐỌC: gán lại một tên
ở shim KHÔNG đổi mã đang chạy — muốn vá thì vá ở ``transports.workchat.adapter``.
"""
try:  # gói Hermes
    from .transports.workchat import adapter as _impl
except ImportError:  # nạp phẳng (test, script): gốc plugin nằm trên sys.path
    from transports.workchat import adapter as _impl  # type: ignore

globals().update({k: v for k, v in vars(_impl).items() if not (k.startswith("__") and k.endswith("__"))})
ChatNoiboAdapter = _impl.WorkchatAdapter   # tên lớp cũ
