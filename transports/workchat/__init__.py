"""Kênh workchat (ứng dụng chat nội bộ qua máy chủ HTTPS: HTTPS + WebSocket, khoá trợ lý ở header).

Gói này nhẹ (chỉ ``core.settings``): ``__init__.py`` của plugin hỏi ``enabled()`` TRƯỚC khi nạp mã adapter — chưa cấu hình kênh thì
không nạp gì của kênh. Tên biến bật kênh chỉ khai ở đây (một nơi; bộ vận chuyển và adapter đọc từ đây).
"""
try:  # gói Hermes
    from ...core.settings import env
except ImportError:  # nạp phẳng (test, script): gốc plugin nằm trên sys.path
    from core.settings import env  # type: ignore

# (tên mới, tên cũ …) — tên cũ còn đọc được, một WARNING "deprecated env" mỗi tên mỗi tiến trình
URL_ENV = ("WORKCHAT_URL", "CHAT_NOIBO_URL")
TOKEN_ENV = ("WORKCHAT_TOKEN", "CHAT_NOIBO_BOT_TOKEN")   # bí mật


def enabled() -> bool:
    """Kênh bật khi có địa chỉ máy chủ VÀ khoá trợ lý (tên mới hoặc tên cũ, rỗng = chưa đặt)."""
    return bool((env(*URL_ENV) or "").strip() and (env(*TOKEN_ENV) or "").strip())
