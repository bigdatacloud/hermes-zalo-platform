"""Hợp đồng Transport (core/transport.py) + bộ vận chuyển Zalo (transports/zalo/transport.py) + bộ vận chuyển workchat
(transports/workchat/transport.py).

Lõi cầu nối chỉ biết giao diện Transport (start / stop / alive / is_current / reap / request / event_queue) và hai bảng `OPS`, `EVENTS`
(lệnh đi, sự kiện về); mỗi kênh một bộ vận chuyển. Ở đây kiểm: giao diện + hai bảng đúng như thiết kế, bộ vận chuyển Zalo (lớp `_SidecarProc`
cũ dời từ adapter.py) thoả giao diện, đường sidecar vẫn trỏ `<gốc plugin>/sidecar/sidecar.js` (mã ngoài repo chạy thẳng tệp đó), và adapter.py giữ
nguyên các tên cũ (`_SidecarProc`, `SIDECAR_*`) cho mã / test còn gọi theo đường cũ. Bộ vận chuyển workchat (HTTP + sổ tuần tự, không có tiến trình con) thoả cùng giao diện; kịch bản
đầy đủ của nó ở tests/test_workchat_transport.py.
Chạy: python tests/test_transport_contract.py (container không có pytest; laptop: python -m pytest tests/test_transport_contract.py -q)
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

OPS_EXPECTED = ("connect", "send", "send_attachment", "typing", "react", "get_group_info")
EVENTS_EXPECTED = ("message", "closed", "auth_failure", "error", "warning", "reconnecting", "reconnected", "listener_connected",
                   "sidecar_exited")


def test_zalo_transport_satisfies_protocol():
    from core.transport import Transport
    from transports.zalo.transport import ZaloSidecarTransport

    assert isinstance(ZaloSidecarTransport(), Transport)


def test_workchat_transport_satisfies_protocol():
    from core.transport import Transport
    from transports.workchat.transport import WorkchatTransport

    assert isinstance(WorkchatTransport("http://chat.test", "token", state=Path(tempfile.mkdtemp(prefix="contract-"))), Transport)


def test_ops_events_constants():
    from core.transport import EVENTS, OPS

    assert tuple(OPS) == OPS_EXPECTED, OPS
    assert tuple(EVENTS) == EVENTS_EXPECTED, EVENTS


def test_protocol_is_not_vacuous():
    # runtime_checkable chỉ kiểm có đủ thành viên: thiếu một cái là không phải Transport
    import asyncio

    from core.transport import Transport

    async def _async(self, *a, **k): ...

    members = {"start": _async, "stop": _async, "reap": _async, "request": _async,
               "alive": lambda self: True, "is_current": lambda self, pid: True}

    def build(missing=None):
        obj = type("Fake", (), {k: v for k, v in members.items() if k != missing})()
        if missing != "event_queue":
            obj.event_queue = asyncio.Queue()
        return obj

    assert isinstance(build(), Transport)
    for thieu in ("event_queue", *members):
        assert not isinstance(build(thieu), Transport), f"thiếu {thieu} mà vẫn coi là Transport"


def test_zalo_sidecar_path_stays_in_plugin_root():
    # mã ngoài repo chạy thẳng plugins/zalo-user/sidecar/sidecar.js: lớp dời sâu thêm hai thư mục vẫn phải trỏ đúng tệp đó
    from transports.zalo import transport

    assert transport.SIDECAR_JS == ROOT / "sidecar" / "sidecar.js", transport.SIDECAR_JS
    assert transport.SIDECAR_JS.exists()


def test_adapter_keeps_old_names():
    # nạp adapter.py với gateway giả (như các test khác); tên cũ phải còn và TRỎ ĐÚNG bản ở bộ vận chuyển Zalo
    from test_send_outbox import module
    from transports.zalo import transport

    assert module._SidecarProc is transport.ZaloSidecarTransport
    assert module.ZaloSidecarTransport is transport.ZaloSidecarTransport
    assert module._zalo_transport is transport
    for ten in ("SIDECAR_JS", "SIDECAR_LINE_LIMIT", "SIDECAR_STOP_READ_WAIT_S", "SIDECAR_MAX_ATTACH"):
        assert getattr(module, ten) == getattr(transport, ten), ten


if __name__ == "__main__":
    loi = 0
    for ten, ham in list(globals().items()):
        if ten.startswith("test_") and callable(ham):
            try:
                ham()
                print("PASS", ten)
            except Exception as exc:   # noqa: BLE001 — in đủ để biết ca nào
                loi += 1
                print("FAIL", ten, "-", repr(exc))
    print(f"KẾT QUẢ: {'FAIL' if loi else 'OK'} ({loi} ca lỗi)")
    sys.exit(1 if loi else 0)
