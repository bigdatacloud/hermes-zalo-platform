"""Gửi câu trả lời nhiều đoạn khi một đoạn hỏng.

Hermes gửi câu trả lời cuối qua _send_with_retry (base.py): send() trả thất bại mà lỗi không phải "mạng" thì Hermes gửi lại
`content[:3500]` kèm "(Response formatting failed, plain text:)"; lỗi "timed out" thì trả nguyên (có thể đã tới nơi); retryable=True
thì thử lại cả câu sau 2–4 giây. Trước đây đoạn 2 hỏng → send() báo thất bại → nhóm thấy ĐOẠN 1 HAI LẦN + chữ tiếng Anh; sidecar quá
60 giây → asyncio.TimeoutError thoát khỏi send() (không phải SendResult).
Nay: đoạn sau đã có đoạn trước tới nơi → thử lại đoạn đó một lần, vẫn hỏng thì dừng, báo THÀNH CÔNG (không để Hermes gửi lại cả câu);
đoạn bị GROUP GUARD chặn thì bỏ qua đoạn đó; hết giờ → "timed out — outcome unknown" (Hermes không gửi lại); đoạn ĐẦU hỏng vì chưa
kết nối / mạng → retryable=True (chưa gửi gì, Hermes thử lại được).
"""
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_outbox import module  # noqa: E402 — nạp adapter.py với gateway giả

dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


class ScriptSidecar:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    async def request(self, payload, timeout):
        self.calls.append(payload)
        act = self.script.pop(0) if self.script else {"ok": True, "msg_id": f"m{len(self.calls)}"}
        if isinstance(act, BaseException):
            raise act
        if act.get("ok") and "msg_id" not in act:
            act = dict(act, msg_id=f"m{len(self.calls)}")
        return act


class LogBat(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.rows = []

    def emit(self, record):
        self.rows.append((record.levelno, record.getMessage()))


def mo(script):
    a = module.ZaloUserAdapter.__new__(module.ZaloUserAdapter)
    a._group_chat_ids, a._direct_chat_ids = {"g"}, set()
    a._sidecar = ScriptSidecar(script)
    a._outbound_allowed = module.ContextVar("send_partial", default=None)
    a._typing_after_outbound = lambda chat: None
    return a


BA = "\n\n".join(f"đoạn {i} " + "x" * 1700 for i in range(3))
OK = {"ok": True}


def fail(err):
    return {"ok": False, "error": err}


async def gui(script):
    a = mo(script)
    bat = LogBat()
    module.logger.addHandler(bat)
    try:
        try:
            r = await a.send("g", BA)
        except BaseException as exc:  # noqa: BLE001
            r = exc
    finally:
        module.logger.removeHandler(bat)
    return r, [c.get("message", "")[:7] for c in a._sidecar.calls], bat.rows


async def main() -> int:
    module._core.SEND_CHUNK_RETRY_DELAY_S = 0
    ok(len(module._split_message(BA)) == 3, "câu thử dài đúng 3 đoạn")

    r, calls, rows = await gui([OK] + [fail("fetch failed")] * 4)
    ok(getattr(r, "success", False) and r.message_id == "m1",
       f"O-2 đoạn 2 hỏng mãi sau khi đoạn 1 đã đi → báo thành công (Hermes không gửi lại cả câu) — {r}")
    ok(calls == ["đoạn 0 "] + ["đoạn 1 "] * 4, f"O-2 lỗi thử-lại-được: thử lại đoạn 2 tối đa 3 lần rồi dừng — {calls}")
    r, calls, _ = await gui([OK, fail("Zalo error 114: nội dung không hợp lệ"), fail("Zalo error 114: nội dung không hợp lệ")])
    ok(getattr(r, "success", False) and calls == ["đoạn 0 ", "đoạn 1 ", "đoạn 1 "],
       f"O-2 lỗi Zalo từ chối (không phải mạng): thử lại đoạn 2 đúng một lần — {calls}")
    ok(any(lv >= logging.WARNING and "2/3" in m for lv, m in rows), "O-2 có WARNING ghi rõ đoạn nào hỏng")

    r, calls, _ = await gui([OK, fail("fetch failed"), OK, OK])
    ok(getattr(r, "success", False) and r.message_id == "m4" and calls == ["đoạn 0 ", "đoạn 1 ", "đoạn 1 ", "đoạn 2 "],
       f"O-2 đoạn 2 hỏng một lần, thử lại được → gửi tiếp đoạn 3 — {calls} {r}")

    r, calls, _ = await gui([OK, fail("BLOCKED_BY_GROUP_GUARD: nhóm Nhóm B chỉ nhận số liệu Khu B"), OK])
    ok(getattr(r, "success", False) and calls == ["đoạn 0 ", "đoạn 1 ", "đoạn 2 "],
       f"O-2 đoạn bị GROUP GUARD chặn: không thử lại, bỏ đoạn đó, gửi đoạn sau — {calls}")

    r, calls, _ = await gui([fail("not connected")] * 4)
    ok(getattr(r, "success", True) is False and getattr(r, "retryable", False) is True and calls == ["đoạn 0 "] * 4,
       f"đoạn ĐẦU hỏng 'not connected' mãi (chưa gửi gì) → thử 3 lần rồi thất bại + retryable — {calls} {r}")

    r, calls, _ = await gui([fail("not connected"), ConnectionResetError("Connection lost")])
    ok(getattr(r, "success", False) and calls == ["đoạn 0 "] * 3 + ["đoạn 1 ", "đoạn 2 "],
       f"sidecar đang khởi động lại (not connected, Connection lost) rồi hồi → câu trả lời vẫn tới đủ, không trùng — {calls}")

    r, calls, _ = await gui([ConnectionError("sidecar output closed (process exited or stopped)")] * 4)
    ok(getattr(r, "success", True) is False and getattr(r, "retryable", False) is True,
       f"đoạn ĐẦU: sidecar chết giữa chừng → SendResult thất bại + retryable, không ném lỗi — {r!r}")

    r, calls, _ = await gui([asyncio.TimeoutError()])
    ok(not isinstance(r, BaseException) and r.success is False and "timed out" in (r.error or "").lower()
       and not getattr(r, "retryable", False),
       f"O-3 hết giờ → SendResult 'timed out — outcome unknown' (Hermes không gửi lại, không fallback) — {r!r}")

    r, calls, _ = await gui([OK, asyncio.TimeoutError()])
    ok(getattr(r, "success", False) and calls == ["đoạn 0 ", "đoạn 1 "],
       f"O-3 đoạn 2 hết giờ (không rõ đã tới chưa) → không thử lại, dừng, báo thành công — {calls} {r!r}")

    r, calls, _ = await gui([fail("BLOCKED_BY_GROUP_GUARD: x"), fail("BLOCKED_BY_GROUP_GUARD: x"), fail("BLOCKED_BY_GROUP_GUARD: x")])
    ok(getattr(r, "success", True) is False and "BLOCKED_BY_GROUP_GUARD" in (r.error or ""),
       f"cả 3 đoạn bị chặn → thất bại kèm lý do chặn — {r!r}")

    # chữ Hermes tự thêm khi gửi hỏng không được lọt vào Zalo
    a = mo([])
    await a.send("g", "(Response formatting failed, plain text:)\n\nbáo cáo ngày")
    ok([c["message"] for c in a._sidecar.calls] == ["báo cáo ngày"], f"tiền tố '(Response formatting failed…' bị bỏ — {a._sidecar.calls}")
    NOTICE = ("⚠️ Message delivery failed after multiple attempts. Please try again — your request was processed but "
              "the response could not be sent.")
    a = mo([])
    r = await a.send("g", NOTICE)
    ok(r.success and a._sidecar.calls == [], "câu báo lỗi tiếng Anh của Hermes không vào NHÓM")
    a = mo([])
    a._direct_chat_ids = {"dm1"}
    await a.send("dm1", NOTICE)
    ok(len(a._sidecar.calls) == 1 and "Message delivery" not in a._sidecar.calls[0]["message"]
       and "nhắn lại" in a._sidecar.calls[0]["message"], f"DM: câu báo lỗi nói tiếng Việt — {a._sidecar.calls}")

    # chữ "đang bận" của Hermes (gateway/run.py) là chrome nội bộ — không vào NHÓM; DM giữ; câu trợ lý tự viết có ⏳ vẫn gửi
    for chrome in ["⏳ Queued for the next turn (3 min). Send /stop to cancel.", "⏩ Steered into current run (1 min). trợ lý sees it next",
                   "⚡ Interrupting current task (2 min). I'll respond to your message shortly.",
                   "⏳ Subagent working (4 min) — your message is queued for when it finishes.",
                   "⏳ Compressing context (1 min) — your message is queued for the next turn.",
                   "⏳ Gateway restarting — queued for the next turn after it comes back.",
                   "⏩ Steer queued — arrives after the next tool call: 'x'",
                   # câu hệ thống lúc tắt / xả / bảo trì của gateway/run.py (Hermes 0.21.0) — chưa có trong U-8
                   "⏳ Gateway is shutting down and is not accepting another turn right now.",
                   "⏳ Gateway is restarting and is not accepting another turn right now.",
                   "⏳ Gateway is shutting down and is not accepting new work right now.",
                   "⚠️ Gateway shutting down — Your current task will be interrupted.",
                   "⚠️ Gateway restarting — Your current task will be interrupted. Send any message after restart and I'll try to resume where you left off.",
                   "♻️ Gateway online — Hermes is back and ready.",
                   "⏳ This agent is draining for a maintenance action and isn't accepting new turns right now. It'll be back in a moment — please resend shortly.",
                   "⏳ Another turn is still running on this session. To protect the transcript, this message was not processed. Wait for the active turn to finish, then resend it.",
                   "⏳ Working — 3 min — terminal"]:
        a = mo([])
        r = await a.send("g", chrome)
        ok(r.success and a._sidecar.calls == [], f"U-8 nhóm: chặn chữ bận Hermes {chrome[:32]!r}")
    # thông báo hệ thống MỚI của lõi lọt vào nhóm — "ℹ Codex gpt-6-luna caps
    # context at 272K … Opt back out: hermes config set …". Luật chung, không chờ từng câu: tin vào NHÓM có lệnh CLI Hermes, hoặc mở đầu
    # bằng ℹ + chữ tiếng Anh thuần ASCII = chữ vận hành của lõi → chặn; câu trợ lý viết (tiếng Việt, nhắc tên Hermes) vẫn đi; DM giữ.
    THONG_BAO = ("ℹ Codex gpt-6-luna caps context at 272K, so auto-compaction was raised to 85% (from 50%) to use more of the window "
                 "before summarizing.\n  Opt back out: hermes config set compression.codex_gpt55_autoraise false")
    for chrome in [THONG_BAO, "ℹ️ Model gpt-6.1-sol is now the default for this profile.",
                   "To change this, run: hermes config set display.platforms.zalo-user.heartbeat false"]:
        a = mo([])
        r = await a.send("g", chrome)
        ok(r.success and a._sidecar.calls == [], f"S-1 nhóm: chặn thông báo hệ thống của lõi {chrome[:40]!r}")
    for that in ["ℹ️ Lưu ý: tổ 5 còn 3 bộ chưa xong.", "Hệ thống Hermes đã nâng cấp xong, trợ lý trả lời bình thường.",
                 "ℹ️ Kiểm tra: 2 lỗi chưa xử lý."]:
        a = mo([])
        await a.send("g", that)
        ok(len(a._sidecar.calls) == 1, f"S-1 nhóm: câu trợ lý tự viết vẫn gửi {that[:40]!r}")
    a = mo([])
    a._direct_chat_ids = {"dm1"}
    await a.send("dm1", THONG_BAO)
    ok(len(a._sidecar.calls) == 1, "S-1 DM: thông báo hệ thống giữ (người quản trị cần thấy)")
    # (quét MỌI chuỗi gửi-được của Hermes 0.22.2 qua bộ lọc: 298 câu gateway/agent lọt). Luật chung thay vì từng câu:
    # tin vào NHÓM mở đầu bằng BIỂU TƯỢNG mà toàn văn KHÔNG có chữ Việt (≥ 3 từ Latinh) = trạng thái / cảnh báo của lõi (agent status
    # callback, session_stall, turn_recovery…) → chặn. Lệnh CLI hermes kể cả `hermes doctor` / `--fix` (trước chỉ bắt "hermes x y").
    for chrome in ["⚠️ Model returning empty responses — switching to fallback provider...",
                   "🗜️ Compressed 120 → 40 messages, retrying...",
                   "⏳ Retrying in 5s (rate limited)...",
                   "⚠️ I seem to be stuck (no activity for 12 min). Send /stop to cancel the current task, or /new to start a fresh conversation.",
                   "🔐 Authentication failed and could not be refreshed — switching to fallback provider...",
                   "💡 The provider's stream connection keeps dropping. This often happens when the model tries to write a very large file.",
                   "❌ Could not open a stream to openrouter after 3 attempts",
                   "⚠️ I can't read this conversation's history right now (your earlier messages exist but cannot be loaded). Run `hermes doctor --fix`.",
                   "Gateway will fall back to .env values, which may not match your current config.yaml. Run `hermes doctor` to investigate.",
                   "⏳ Retrying in 5s (attempt 2/3)...", "🔄 Fallback model: gpt-6-luna", "⚡ Interrupt requested",
                   "Session turn lease lost; stopping to protect the transcript.", "Session is free; loading the latest transcript...",
                   "Gateway is draining existing work; retry shortly."]:
        a = mo([])
        r = await a.send("g", chrome)
        ok(r.success and a._sidecar.calls == [], f"S-1b nhóm: chặn trạng thái tiếng Anh của lõi {chrome[:44]!r}")
    for that in ["✅ Đã ghi 3 dòng cho tổ 5.", "📊 Kết quả Khu B hôm nay: 120 bộ", "✅ OK", "⚠️ AB10004 Pass", "✅ Pass",
                 "❌ AB10005.V2 Fail",
                 "Chair 20 PCS ready for loading", "📦 AB10004.V1 x 20 / AB10005 x 12",
                 "📦 AB10004.V1 x 20 / AB10005 x 12 / AB10006 x 3 / AB10007 x 5 / CD-02 x 4"]:
        a = mo([])
        await a.send("g", that)
        ok(len(a._sidecar.calls) == 1, f"S-1b nhóm: câu trợ lý / mã hàng vẫn gửi {that[:40]!r}")
    a = mo([])
    a._direct_chat_ids = {"dm1"}
    await a.send("dm1", "⚠️ Model returning empty responses — switching to fallback provider...")
    ok(len(a._sidecar.calls) == 1, "S-1b DM: trạng thái của lõi giữ (người vận hành cần thấy)")
    # sổ giao nhận của Hermes (gateway/delivery_ledger.py, bật mặc định) gửi lại câu trả lời bị gián đoạn kèm đầu
    # tiếng Anh "♻️ Recovered reply — the gateway restarted during delivery, so this may be a duplicate:" — đã xảy ra thật nhóm Cơ
    # Điện. Giữ câu trả lời (thà muộn còn hơn mất), đổi đầu sang tiếng Việt ngắn trung thực (có thể trùng) — nhóm và DM như nhau.
    for marker in ["♻️ Recovered reply — the gateway restarted during delivery, so this may be a duplicate:\n\n",
                   "♻️ Recovered reply — the messaging platform reconnected after the original delivery failed, so this may be a duplicate:\n\n",
                   "♻️ Recovered reply — the messaging platform's rate limit refused the original, so part of it may already have arrived above:\n\n"]:
        for chat, dm in (("g", False), ("dm1", True)):
            a = mo([])
            if dm:
                a._direct_chat_ids = {"dm1"}
            # câu giao lại SAU KHI GATEWAY CHẾT chỉ vào nhóm khi lượt gốc ĐƯỢC NÓI (sổ chụp lúc khởi động) — ca S-2 dựng sổ đó
            module._core._TURN_POLICY_AT_START = {"agent:x:zalo-user:group:g:nhom": [True, 1.0]}
            r = await a.send(chat, marker + "Tổ 5 hôm nay làm 12 bộ.")
            module._core._TURN_POLICY_AT_START = None
            ra = [c["message"] for c in a._sidecar.calls]
            ok(r.success and len(ra) == 1 and "Recovered" not in ra[0] and "Tổ 5 hôm nay làm 12 bộ." in ra[0] and "gửi lại" in ra[0],
               f"S-2 {'DM' if dm else 'nhóm'}: đầu 'Recovered reply' thành tiếng Việt, giữ câu trả lời — {ra}")
    # đuôi "🔄 Session auto-reset …" Hermes nối vào câu trả lời — nhóm: cắt đuôi, giữ câu trả lời; DM: giữ nguyên
    DUOI = ("\n\n🔄 Session auto-reset — the conversation exceeded the maximum context size and could not be compressed further. "
            "Your next message will start a fresh session.")
    a = mo([])
    await a.send("g", "Tổ 5 hôm nay làm 12 bộ." + DUOI)
    ok(len(a._sidecar.calls) == 1 and a._sidecar.calls[0]["message"].strip() == "Tổ 5 hôm nay làm 12 bộ.",
       f"G-3 nhóm: cắt đuôi auto-reset, giữ câu trả lời — {a._sidecar.calls}")
    a = mo([])
    a._direct_chat_ids = {"dm1"}
    await a.send("dm1", "Xong." + DUOI)
    ok(len(a._sidecar.calls) == 1 and "auto-reset" in a._sidecar.calls[0]["message"], "G-3 DM: đuôi auto-reset giữ (người vận hành biết phiên mới)")
    a = mo([])
    await a.send("g", "⚠️ Gateway sắp nâng cấp, các anh chị lưu ý")
    ok(len(a._sidecar.calls) == 1, "G-3: câu trợ lý tự viết bắt đầu bằng ⚠️ Gateway vẫn gửi")
    a = mo([])
    a._direct_chat_ids = {"dm1"}
    await a.send("dm1", "⏳ Queued for the next turn (3 min).")
    ok(len(a._sidecar.calls) == 1, "U-8 DM: chữ hàng chờ giữ nguyên (người vận hành thấy được)")
    a = mo([])
    await a.send("g", "⏳ Đang chờ số liệu, chị đợi em chút")
    ok(len(a._sidecar.calls) == 1, "U-8: câu trợ lý tự viết bắt đầu bằng ⏳ vẫn gửi")

    # (test_hermes_replay llm-loi): lượt LLM ném lỗi → base.py gửi "Sorry, I encountered an error (X).\n<str(e)[:300]>"
    # — tiếng Anh + chi tiết lỗi nội bộ (đường dẫn, tên bảng…) vào NHÓM. Nhóm: một câu tiếng Việt ngắn, KHÔNG chi tiết; DM: tiếng Việt + loại lỗi.
    LOI = ("Sorry, I encountered an error (RuntimeError).\nconnection to /opt/data/profiles/tro-ly-bon/state.db failed: KEY=abc\n"
           "Try again or use /reset to start a fresh session.")
    a = mo([])
    r = await a.send("g", LOI)
    ra = [c["message"] for c in a._sidecar.calls]
    ok(r.success and len(ra) == 1 and "Sorry" not in ra[0] and "/opt/data" not in ra[0] and "RuntimeError" not in ra[0]
       and "lỗi" in ra[0], f"U-15 nhóm: câu lỗi Hermes thành câu tiếng Việt ngắn, không lộ chi tiết — {ra}")
    a = mo([])
    a._direct_chat_ids = {"dm1"}
    await a.send("dm1", LOI)
    ra = [c["message"] for c in a._sidecar.calls]
    ok(len(ra) == 1 and "Sorry" not in ra[0] and "RuntimeError" in ra[0] and "/reset" in ra[0],
       f"U-15 DM: câu lỗi nói tiếng Việt, giữ loại lỗi + chi tiết ngắn cho người vận hành dò — {ra}")

    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
