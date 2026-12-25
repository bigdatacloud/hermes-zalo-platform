import asyncio
import _modules
import os
import sys
import types
from dataclasses import dataclass
from pathlib import Path
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin


@dataclass
class DummySendResult:
    success: bool
    message_id: str | None = None
    error: str | None = None


class DummyBase:
    pass


class DummyPlatform:
    def __new__(cls, value):
        return value


secret_scope = types.ModuleType("agent.secret_scope")
secret_scope.UnscopedSecretError = RuntimeError
secret_scope.get_secret = lambda name, default=None: default
sys.modules.setdefault("agent", types.ModuleType("agent"))
sys.modules["agent.secret_scope"] = secret_scope

class DummyEvent:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


base = types.ModuleType("gateway.platforms.base")
base.BasePlatformAdapter = DummyBase
base.SendResult = DummySendResult
base.MessageEvent = DummyEvent
base.MessageType = types.SimpleNamespace(TEXT="text")
sys.modules.setdefault("gateway", types.ModuleType("gateway"))
sys.modules.setdefault("gateway.platforms", types.ModuleType("gateway.platforms"))
sys.modules["gateway.platforms.base"] = base
config = types.ModuleType("gateway.config")
config.Platform = DummyPlatform
sys.modules["gateway.config"] = config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ZALO_USER_TURN_POLICY_PATH", "/tmp/zalo-turn-policy-test_adapter_policy.json")   # KHÔNG ghi sổ chính sách lượt thật
os.environ["ZALO_GIAM_SAT_FILE"] = "/khong-co-thu-muc-giam-sat-test/test_adapter_policy.json"   # giám sát nhóm: KHÔNG đọc giam-sat.json / nhom-quet.json thật (gán thẳng — container có thể đã đặt biến)
os.environ["ZALO_USER_CHAT_TOOLSETS_FILE"] = "/khong-co-thu-muc-chat-toolsets-test/chat-toolsets.json"   # bộ quyền nhóm: KHÔNG đọc tệp thật
module = _modules.load("adapter", "zalo_user_adapter_test")


class FakeSidecar:
    def __init__(self):
        self.calls = []

    async def request(self, payload, timeout):
        self.calls.append((payload, timeout))
        return {"ok": True, "msg_id": "sent-1"}


class FakeStandaloneSidecar(FakeSidecar):
    last_instance = None

    def __init__(self):
        super().__init__()
        type(self).last_instance = self

    async def start(self):
        return None

    async def stop(self):
        return None


class FakeCapture:
    def __init__(self):
        self.messages = []

    def submit(self, message):
        self.messages.append(dict(message))
        return True


async def main():
    adapter = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    adapter._group_chat_ids = {"group-1"}
    adapter._direct_chat_ids = set()
    adapter._sidecar = FakeSidecar()
    adapter._outbound_allowed = module.ContextVar(
        "test_zalo_user_outbound_allowed", default=None
    )

    token = adapter._outbound_allowed.set(False)
    try:
        result = await adapter.send("group-1", "must stay silent")
        assert result.success
        await adapter.send_typing("group-1")
        attachment = await adapter._send_local_attachment(
            "group-1", "/opt/data/test.txt", "caption"
        )
        assert attachment.success
    finally:
        adapter._outbound_allowed.reset(token)
    assert adapter._sidecar.calls == [], adapter._sidecar.calls

    result = await adapter.send("group-1", "NO_REPLY")
    assert result.success
    assert adapter._sidecar.calls == [], adapter._sidecar.calls

    token = adapter._outbound_allowed.set(True)
    try:
        result = await adapter.send("group-1", "visible reply")
    finally:
        adapter._outbound_allowed.reset(token)
    assert result.success
    assert len(adapter._sidecar.calls) == 1
    assert adapter._sidecar.calls[0][0]["op"] == "send"

    # Legacy OpenClaw-style file:// media directives must never leak as text.
    # Normalize them at the platform boundary so stale workspace prompts still
    # produce real Zalo attachments while profiles migrate to Hermes syntax.
    legacy = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    legacy._group_chat_ids = {"group-1"}
    legacy._direct_chat_ids = set()
    legacy._sidecar = FakeSidecar()
    legacy._outbound_allowed = module.ContextVar(
        "test_zalo_user_legacy_media", default=None
    )
    legacy_result = await legacy.send(
        "group-1",
        "Báo cáo đã hoàn tất.\n"
        "media: file:///opt/data/profiles/tro-ly-bay/W2636/HR_Report_W2636.docx\n"
        "MEDIA: file:///opt/data/profiles/tro-ly-bay/W2636/HR_Report_W2636.pdf",
    )
    assert legacy_result.success
    assert [call[0]["op"] for call in legacy._sidecar.calls] == [
        "send",
        "send_attachment",
        "send_attachment",
    ]
    assert legacy._sidecar.calls[0][0]["message"] == "Báo cáo đã hoàn tất."
    assert legacy._sidecar.calls[1][0]["path"].endswith("HR_Report_W2636.docx")
    assert legacy._sidecar.calls[2][0]["path"].endswith("HR_Report_W2636.pdf")
    assert all(
        "file://" not in str(call[0].get("message", ""))
        for call in legacy._sidecar.calls
    )

    # Exercise the real inbound seam: ambient messages may run the agent but
    # must suppress its outbound; an actual mention must allow one send.
    routed = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    routed._group_chat_ids = {"group-1"}
    routed._direct_chat_ids = {"owner-1"}
    routed._privileged_direct_chat_ids = {"owner-1"}
    routed._privileged_toolsets = ["delegation", "terminal", "web"]
    routed._allowed_chats = {"group-1", "owner-1"}
    routed._sidecar = FakeSidecar()
    routed._outbound_allowed = module.ContextVar(
        "test_zalo_user_process_policy", default=None
    )
    routed._self_id = "tro-ly-1"
    routed._ingress_policy = module.IngressPolicy.default()
    routed._media_capture = FakeCapture()
    routed.self_listen = False
    routed.allow_all = True
    routed.allowed_users = set()
    routed.build_source = lambda **kwargs: kwargs

    handled_messages = []

    async def echo_from_agent(event):
        handled_messages.append(event)
        await routed.send(event.source["chat_id"], "agent generated reply")

    routed.handle_message = echo_from_agent
    base_message = {
        "chat_id": "group-1",
        "chat_type": "group",
        "sender_id": "user-1",
        "sender_name": "User",
        "text": "ambient work item",
        "message_id": "msg-1",
        "group_name": "Test group",
        "is_self": False,
        "implicit_mention": False,
        "quote": None,
    }
    await routed._process_message({**base_message, "was_mentioned": False})
    assert routed._sidecar.calls == [], routed._sidecar.calls
    assert [item["message_id"] for item in routed._media_capture.messages] == ["msg-1"]

    await routed._process_message(
        {**base_message, "message_id": "msg-2", "was_mentioned": True}
    )
    assert len(routed._sidecar.calls) == 1
    assert routed._sidecar.calls[0][0]["message"] == "agent generated reply"
    # Người gửi phải nằm trong khối ngữ cảnh hệ thống (trợ lý không được hỏi người dùng Zalo ID)
    assert "- sender_id: user-1\n" in handled_messages[-1].text, handled_messages[-1].text
    assert "- sender_name: User\n" in handled_messages[-1].text, handled_messages[-1].text
    assert [item["message_id"] for item in routed._media_capture.messages] == [
        "msg-1",
        "msg-2",
    ]

    # Exactly allowlisted direct chats always reply; every other DM is denied.
    direct_message = {
        **base_message,
        "chat_id": "owner-1",
        "chat_type": "dm",
        "message_id": "dm-1",
        "was_mentioned": False,
    }
    await routed._process_message(direct_message)
    assert len(routed._sidecar.calls) == 2
    assert routed._sidecar.calls[-1][0]["thread_id"] == "owner-1"
    assert routed._sidecar.calls[-1][0]["type"] == "user"

    # Elevated tools are scoped to the exact owner DM; groups and other DMs do
    # not inherit them even when routed to the same profile.
    assert routed.toolsets_for_source(
        types.SimpleNamespace(chat_id="owner-1")
    ) == ["delegation", "terminal", "web"]
    assert routed.toolsets_for_source(
        types.SimpleNamespace(chat_id="stranger-1")
    ) is None
    assert routed.toolsets_for_source(
        types.SimpleNamespace(chat_id="group-1")
    ) is None

    # Context injection must not hide deterministic slash commands.
    slash_events = []

    async def capture_slash(event):
        slash_events.append(event)

    routed.handle_message = capture_slash
    await routed._process_message(
        {**direct_message, "text": "/new", "message_id": "dm-slash"}
    )
    assert slash_events[-1].text == "/new"
    routed.handle_message = echo_from_agent

    await routed._process_message(
        {**direct_message, "chat_id": "stranger-1", "message_id": "dm-2"}
    )
    assert len(routed._sidecar.calls) == 2

    # Generic pre-LLM policy: skip never invokes the agent/model.
    routed._ingress_policy = module.IngressPolicy.from_dict(
        {"version": 1, "default_action": "skip", "rules": []}
    )
    handled_before = len(handled_messages)
    calls_before = len(routed._sidecar.calls)
    await routed._process_message(
        {**base_message, "message_id": "msg-skip", "was_mentioned": False}
    )
    assert len(handled_messages) == handled_before
    assert len(routed._sidecar.calls) == calls_before

    # process_silent still invokes agent logic but the platform boundary blocks
    # text/typing/attachments, even when the message is explicitly directed.
    routed._ingress_policy = module.IngressPolicy.from_dict(
        {
            "version": 1,
            "default_action": "skip",
            "rules": [
                {
                    "name": "directed-but-silent",
                    "when": {"directed": True},
                    "action": "process_silent",
                }
            ],
        }
    )
    await routed._process_message(
        {**base_message, "message_id": "msg-silent", "was_mentioned": True}
    )
    assert len(handled_messages) == handled_before + 1
    assert len(routed._sidecar.calls) == calls_before

    # Routes and the direct allowlist are independent controls. An ID must be
    # present in both before it is classified as a direct chat.
    original_routes = module._configured_route_chats
    original_cred_path = module.CRED_PATH
    original_direct = os.environ.get("ZALO_USER_ALLOWED_DIRECT_CHATS")
    module._configured_route_chats = lambda: ["group-1", "owner-1"]
    module.CRED_PATH = types.SimpleNamespace(exists=lambda: True)
    os.environ["ZALO_USER_ALLOWED_DIRECT_CHATS"] = "owner-1,not-routed"
    try:
        seeded = module._env_enablement()
    finally:
        module._configured_route_chats = original_routes
        module.CRED_PATH = original_cred_path
        if original_direct is None:
            os.environ.pop("ZALO_USER_ALLOWED_DIRECT_CHATS", None)
        else:
            os.environ["ZALO_USER_ALLOWED_DIRECT_CHATS"] = original_direct
    assert seeded is not None
    assert seeded["direct_chat_ids"] == ["owner-1"]
    assert seeded["group_chat_ids"] == ["group-1"]
    assert seeded["qr_login"] is False

    # First login by QR: no credentials yet. Hermes enables a plugin platform only when is_connected is true — before, it only
    # looked at the credentials file, so ZALO_USER_QR_LOGIN=true never started the platform (no sidecar, no QR).
    original_qr = os.environ.get("ZALO_USER_QR_LOGIN")
    module._configured_route_chats = lambda: ["group-1"]
    module.CRED_PATH = types.SimpleNamespace(exists=lambda: False)
    empty = types.SimpleNamespace(extra={})
    try:
        os.environ.pop("ZALO_USER_QR_LOGIN", None)
        assert module.is_connected(empty) is False and module._env_enablement() is None
        os.environ["ZALO_USER_QR_LOGIN"] = "true"
        qr_seed = module._env_enablement()
        assert module.is_connected(empty) is True
        assert qr_seed is not None and qr_seed["qr_login"] is True and qr_seed["group_chat_ids"] == ["group-1"]
        os.environ.pop("ZALO_USER_QR_LOGIN", None)
        assert module.is_connected(types.SimpleNamespace(extra={"qr_login": True})) is True
    finally:
        module._configured_route_chats = original_routes
        module.CRED_PATH = original_cred_path
        if original_qr is None:
            os.environ.pop("ZALO_USER_QR_LOGIN", None)
        else:
            os.environ["ZALO_USER_QR_LOGIN"] = original_qr

    # Hermes core passes MEDIA entries as (path, is_voice) descriptors. The
    # standalone cron sender must forward only the path to the Node sidecar;
    # stringifying the tuple produces an invalid, policy-rejected file path.
    original_sidecar_proc = module._SidecarProc
    original_cred_path = module.CRED_PATH
    module._SidecarProc = FakeStandaloneSidecar
    module.CRED_PATH = types.SimpleNamespace(exists=lambda: True)
    try:
        standalone_result = await module._standalone_send(
            types.SimpleNamespace(extra={"group_chat_ids": ["group-1"]}),
            "owner-1",
            "report attached",
            media_files=[("/opt/data/media-outbox/report.pdf", False)],
        )
        standalone_calls = list(FakeStandaloneSidecar.last_instance.calls)
        legacy_standalone_result = await module._standalone_send(
            types.SimpleNamespace(extra={"group_chat_ids": ["group-1"]}),
            "group-1",
            "Báo cáo đã hoàn tất.\n"
            "media: file:///opt/data/media-outbox/legacy-report.pdf",
        )
        legacy_standalone_calls = list(FakeStandaloneSidecar.last_instance.calls)
        # `hermes send` (cron / gui_zalo) giữ **[red]…[/red]** + "#12" cho sidecar tô màu
        await module._standalone_send(types.SimpleNamespace(extra={"group_chat_ids": ["group-1"]}), "group-1",
                                      "**[red]⚠️ #12 VƯỢT 14%[/red]** lô 3")
        styled_calls = list(FakeStandaloneSidecar.last_instance.calls)
    finally:
        module._SidecarProc = original_sidecar_proc
        module.CRED_PATH = original_cred_path
    assert standalone_result["success"] is True
    styled = next(p for p, _t in styled_calls if p["op"] == "send")
    assert styled["message"] == "**[red]⚠️ #12 VƯỢT 14%[/red]** lô 3", styled
    attachment_payload = next(
        payload for payload, _timeout in standalone_calls
        if payload["op"] == "send_attachment"
    )
    assert attachment_payload["paths"] == ["/opt/data/media-outbox/report.pdf"]
    assert legacy_standalone_result["success"] is True
    legacy_attachment = next(
        payload for payload, _timeout in legacy_standalone_calls
        if payload["op"] == "send_attachment"
    )
    assert legacy_attachment["paths"] == [
        "/opt/data/media-outbox/legacy-report.pdf"
    ]
    assert legacy_attachment["caption"] == "Báo cáo đã hoàn tất."
    assert all(
        "file://" not in str(payload.get("message", ""))
        for payload, _timeout in legacy_standalone_calls
    )

    # Heartbeat của gateway "⏳ Working — N min — iteration x/25" KHÔNG vào NHÓM (một nhóm cần tắt,
    # DM của anh giữ). Hermes chỉ cấu hình hiển thị theo nền tảng, không theo từng chat → chặn ở adapter, theo loại chat.
    adapter._sidecar = FakeSidecar()
    token = adapter._outbound_allowed.set(True)
    try:
        hb = await adapter.send("group-1", "⏳ Working — 3 min — iteration 3/25, terminal")
        assert hb.success and hb.message_id is None
        assert adapter._sidecar.calls == [], adapter._sidecar.calls
        await adapter.send("group-1", "⏳ Working - 12 min")
        assert adapter._sidecar.calls == [], adapter._sidecar.calls
        # T2/T4 (docs/agents/thong-bao-tu-nhien.md của bên triển khai): DM — dưới ngưỡng (mặc định 10 phút) bỏ;
        # lần đầu ≥ ngưỡng trong một lượt → MỘT câu tiếng Việt, không "Working" / "iteration"; sau đó trong lượt bỏ; lượt mới
        # (số phút giảm) đếm lại.
        os.environ.pop("ZALO_USER_HEARTBEAT_DM_AFTER_MIN", None)
        for txt in ("⏳ Working — 3 min — iteration 3/25", "⏳ Working — 9 min — iteration 2/40, receiving stream response"):
            r = await adapter.send("user-9", txt)
            assert r.success and r.message_id is None
        assert adapter._sidecar.calls == [], adapter._sidecar.calls
        await adapter.send("user-9", "⏳ Working — 12 min — iteration 2/40, waiting for provider response (streaming)")
        assert len(adapter._sidecar.calls) == 1 and adapter._sidecar.calls[0][0]["type"] == "user"
        tin = str(adapter._sidecar.calls[0][0].get("message", ""))
        assert "Việc này hơi lâu" in tin and "12 phút" in tin, tin
        assert "Working" not in tin and "iteration" not in tin and "provider" not in tin, tin
        await adapter.send("user-9", "⏳ Working — 15 min — iteration 3/40")           # cùng lượt: bỏ
        assert len(adapter._sidecar.calls) == 1, adapter._sidecar.calls
        await adapter.send("user-9", "⏳ Working — 3 min")                             # lượt mới
        await adapter.send("user-9", "⏳ Working — 12 min")
        assert len(adapter._sidecar.calls) == 2, adapter._sidecar.calls
        await adapter.send("user-7", "⏳ Working — 12 min")                            # chat khác: tính riêng
        assert len(adapter._sidecar.calls) == 3, adapter._sidecar.calls
        os.environ["ZALO_USER_HEARTBEAT_DM_AFTER_MIN"] = "0"                           # 0 = bỏ hết trong DM
        try:
            await adapter.send("user-5", "⏳ Working — 30 min")
            assert len(adapter._sidecar.calls) == 3, adapter._sidecar.calls
        finally:
            os.environ.pop("ZALO_USER_HEARTBEAT_DM_AFTER_MIN", None)
        # T6/C: câu chuyển model dự phòng của Hermes ("⚠️ Model fallback: …") KHÔNG vào chat Zalo nào.
        fb = "⚠️ Model fallback: model-a via provider-a unavailable (rate limit); using model-b via provider-b."
        for chat in ("user-9", "group-1"):
            r = await adapter.send(chat, fb)
            assert r.success and r.message_id is None
        assert len(adapter._sidecar.calls) == 3, adapter._sidecar.calls
        await adapter.send("group-1", "⏳ Em đang dựng ảnh, xong em gửi vào nhóm")   # câu trả lời thật có ⏳: vẫn gửi
        assert len(adapter._sidecar.calls) == 4 and adapter._sidecar.calls[3][0]["type"] == "group"
        await adapter.send("user-9", "⚠️ Model fallback là gì hả em?")                 # câu người / trợ lý thật: vẫn gửi
        assert len(adapter._sidecar.calls) == 5
        # tin ping Kanban của Hermes ("⏸ [default] @tro-ly-chinh Kanban
        # t_aaaa0008 blocked: …") KHÔNG vào NHÓM — trợ lý của nhóm được đánh thức và tự nói lại bằng lời thường; file kết quả vẫn gửi
        # (đường gửi file riêng). DM giữ (chế độ thông báo do plugin kanban-notify-mode quyết định).
        pings = ["⏸ [default] @tro-ly-chinh Kanban t_aaaa0008 blocked: Chờ người vận hành duyệt trong DM, mã b3a4",
                 "✔ [default] @tro-ly-chinh Kanban t_aaaa0009 done — Tổng hợp kết quả kiểm tra",
                 "⛔ @tro-ly-chinh Kanban t_aaaa000a is now blocked: it failed 3 times in a row",
                 "🛑 [default] Kanban t_aaaa000b review requested changes/BLOCK: thiếu số liệu",
                 "🔄 Kanban t_aaaa000c → running"]
        for p in pings:
            r = await adapter.send("group-1", p)
            assert r.success and r.message_id is None, p
        assert len(adapter._sidecar.calls) == 5, adapter._sidecar.calls
        await adapter.send("user-9", pings[0])                                          # DM: giữ
        assert len(adapter._sidecar.calls) == 6
        await adapter.send("group-1", "Phiếu Kanban t_aaaa0008 em đã nhờ trợ lý điều phối làm rồi ạ")   # câu trợ lý thật nhắc mã phiếu: gửi
        assert len(adapter._sidecar.calls) == 7
        # (tải thật: 4 / 81 tin trợ lý điều phối tự viết trong DM vẫn có mã phiếu / chữ "Kanban" dù prompt đang ghim có luật cấm)
        # → chốt bằng máy: câu vẫn GỬI, chỉ bỏ đúng mã phiếu, "Kanban" → "bảng việc"; khối mã ``` và tin ping thô giữ nguyên.
        import re
        tin7 = str(adapter._sidecar.calls[6][0].get("message", ""))
        assert "t_aaaa0008" not in tin7 and "Kanban" not in tin7 and "em đã nhờ trợ lý điều phối làm rồi ạ" in tin7, tin7
        that = [  # (câu thật  / 16:04 / 21:27 / 21:28, cụm phải còn lại)
            ("3. **Phiếu t_aaaa0002** em ghi lại bằng chứng này vào Kanban; còn giữ chế độ review", "vào bảng việc; còn giữ chế độ review"),
            ("Anh đồng ý thì em kiểm thực tế trong nhóm một nhóm rồi đóng phiếu `t_aaaa0002`. Anh đồng ý thì em giao", "rồi đóng phiếu. Anh đồng ý"),
            ("Dạ, em đã xác nhận xong, anh nhé. **Kết quả xác minh runtime (phiếu `t_aaaa0001`):** - **Số liệu đã đối chiếu:** 8 mục",
             "Kết quả xác minh runtime:"),
            ("**136 lượt** của An. - Đã đánh giá task IT `t_aaaa0003` — nghiệm thu.", "Đã đánh giá task IT — nghiệm thu."),
        ]
        for raw, con in that:
            await adapter.send("user-9", raw)
            tin = str(adapter._sidecar.calls[-1][0].get("message", ""))
            assert not re.search(r"t_[0-9a-f]{6,}|Kanban", tin), ("T6b còn mã phiếu / Kanban", tin)
            assert con in tin and "``" not in tin and "  " not in tin and "()" not in tin, ("T6b làm hỏng câu", con, tin)
        await adapter.send("user-9", "Lệnh xem:\n```\nhermes kanban show t_aaaa0002\n```\nxong ạ")   # khối mã: giữ nguyên
        assert "hermes kanban show t_aaaa0002" in str(adapter._sidecar.calls[-1][0].get("message", ""))
        for raw, con in (("Phiếu **`t_aaaa0004`** đã tạo, đang chờ nhận.", "Phiếu đã tạo, đang chờ nhận."),   # đo 575 câu thật
                         ("trợ lý khác đang xử lý phiếu **`t_aaaa0005`**; hiện em chưa có xác nhận", "đang xử lý phiếu; hiện em")):
            await adapter.send("user-9", raw)
            tin = str(adapter._sidecar.calls[-1][0].get("message", ""))
            assert con in tin and "****" not in tin, ("T6b in đậm rỗng", con, tin)
        await adapter.send("user-9", "**Việc:** dựng form **Bước kế:** phiếu `t_aaaa0006` đã mở")   # in đậm liền nhau: không dính
        tin = str(adapter._sidecar.calls[-1][0].get("message", ""))
        assert "Việc:" in tin and "dựng form" in tin and "Bước kế:" in tin and "phiếu đã mở" in tin, tin
        await adapter.send("user-9", "File ở /opt/data/kanban/workspaces/t_aaaa0007/verification.json")   # đường dẫn: giữ
        assert "/workspaces/t_aaaa0007/verification.json" in str(adapter._sidecar.calls[-1][0].get("message", ""))
        await adapter.send("user-9", "Dòng 1\nt_aaaa0002 xong rồi\nDòng 3")                  # mã đầu dòng: không dính dòng
        assert "Dòng 1\nxong rồi\nDòng 3" in str(adapter._sidecar.calls[-1][0].get("message", "")), adapter._sidecar.calls[-1]
        await adapter.send("user-9", "Biến t_start và giờ t_end không phải mã phiếu")          # không phải mã hex ≥ 6: giữ
        assert "t_start" in str(adapter._sidecar.calls[-1][0].get("message", ""))
        del adapter._sidecar.calls[5:]
        # dưới tải: 50 chat riêng cùng lúc, mỗi chat một lượt dài (heartbeat 3 → 30 phút) xen tin thật + câu dự phòng, gửi
        # đồng thời (asyncio.gather, thứ tự trộn) → mỗi chat ĐÚNG MỘT câu "hơi lâu", mọi tin thật tới đủ, 0 chữ kỹ thuật.
        import random
        rnd = random.Random(1710)
        adapter._sidecar.calls.clear()
        viec = []
        for i in range(50):
            chuoi = [f"⏳ Working — {m} min — iteration {m // 3}/40, receiving stream response" for m in range(3, 31, 3)]
            chuoi.insert(rnd.randrange(len(chuoi)), f"Trả lời thật {i}")
            chuoi.insert(rnd.randrange(len(chuoi)), fb)
            viec.append((f"dm-{i}", chuoi))

        async def mot_chat(chat, chuoi):
            for txt in chuoi:              # thứ tự trong MỘT chat giữ nguyên (như Hermes), các chat trộn nhau
                await adapter.send(chat, txt)
                await asyncio.sleep(0)

        await asyncio.gather(*(mot_chat(c, s) for c, s in rnd.sample(viec, len(viec))))
        gui = [str(p[0].get("message", "")) for p in adapter._sidecar.calls]
        hb = [m for m in gui if "Việc này hơi lâu" in m]
        that = [m for m in gui if m.startswith("Trả lời thật")]
        assert len(hb) == 50 and all("12 phút" in m for m in hb), (len(hb), hb[:3])
        assert len(that) == 50, len(that)
        assert not any("Working" in m or "iteration" in m or "Model fallback" in m for m in gui), gui[:5]
        assert len(gui) == 100, len(gui)
    finally:
        adapter._outbound_allowed.reset(token)

    print("adapter outbound policy tests passed")


asyncio.run(main())
