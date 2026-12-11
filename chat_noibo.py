"""Tên cũ của bộ vận chuyển workchat (mã nằm ở đây): shim giữ ``import chat_noibo`` chạy được, ghi MỘT dòng WARNING khi nạp.

Mã đã dời sang tên mới (một nguồn, không chép):
    ChatNoiboTransport → transports.workchat.transport.WorkchatTransport
    ChatNoiboApi       → transports.workchat.transport.WorkchatApi
    Cursor             → transports.workchat.transport.SeqCursor
    IdMap              → core.identity.AliasStore
    DoiChieu           → core.identity.IdentityMap   (phương thức đổi tên: nap → reload, chat_cua_app → chat_for_conversation,
                                                      app_cua_chat → conversation_for_chat, nguoi_cua_app → chat_user_for_account,
                                                      app_cua_nguoi → account_for_chat_user; thuộc tính nhom / nguoi → groups / users)
    _alias             → core.identity.numeric_alias
Mã mới nên import thẳng tên mới; shim này gỡ ở bước dọn lớp tương thích.
"""
import logging

try:
    from .core import identity as _identity
    from .transports.workchat import transport as _wc
except ImportError:  # nạp phẳng: gốc repo nằm trên sys.path
    from core import identity as _identity  # type: ignore
    from transports.workchat import transport as _wc  # type: ignore

logger = logging.getLogger(__name__)
logger.warning("deprecated module chat_noibo → transports.workchat.transport (core.identity cho DoiChieu / IdMap / _alias)")

PLATFORM = _wc.PLATFORM
MENTION_TOKEN_RE = _wc.MENTION_TOKEN_RE
REACT_TOKEN_RE = _wc.REACT_TOKEN_RE
CHAT_KIND_TO_ZALO = _wc.MSG_TYPE_BY_KIND
state_dir = _wc.state_dir

ChatNoiboTransport = _wc.WorkchatTransport
ChatNoiboApi = _wc.WorkchatApi
Cursor = _wc.SeqCursor
IdMap = _identity.AliasStore
DoiChieu = _identity.IdentityMap
_alias = _identity.numeric_alias

_FakeProc = _wc._FakeProc
_AuthDead = _wc._AuthDead
_allowed_upload = _wc._allowed_upload
_client_id = _wc._client_id
_emoji_cua = _wc._emoji_for
_CAM_XUC = _wc._REACTION_EMOJI
_group_guard = _wc._group_guard
