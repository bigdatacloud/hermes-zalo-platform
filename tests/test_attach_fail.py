"""gửi FILE hỏng / hết giờ.
  O-1  sidecar quá 180 giây → asyncio.TimeoutError ném thẳng khỏi _send_local_attachment (cùng lớp O-3 của tin chữ). Sidecar hết hạn
       120 giây ("attachment timeout … chờ websocket file_done") KHÔNG huỷ lệnh tải của zca-js → file có thể vẫn tới nhóm sau đó: kết
       quả phải là "outcome unknown", retryable=False.
  U-17 gửi file hỏng → base.py `_notify_media_delivery_failure` gửi "⚠️ Couldn't deliver the file attachment (x.pdf)." — TIẾNG ANH vào
       nhóm. Khi vừa hết giờ (file có thể đã tới) câu "không gửi được" còn SAI → người dùng nhờ gửi lại =
       file trùng. Phải: tiếng Việt; hết giờ thì nói "có thể đã tới, xem lại trước khi nhờ gửi lại".
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_partial import mo  # noqa: E402 — adapter với sidecar theo kịch bản

dem = {"pass": 0, "fail": 0}


def ok(cond, msg):
    dem["pass" if cond else "fail"] += 1
    print("PASS" if cond else "FAIL", msg)


async def gui_file(script, chat="g", path="/opt/data/media/bao-cao-tuan.pdf"):
    a = mo(script)
    try:
        r = await a._send_local_attachment(chat, path)
    except BaseException as exc:  # noqa: BLE001
        r = exc
    return a, r


async def main() -> int:
    # lệnh tới sidecar quá hạn phía Python
    a, r = await gui_file([asyncio.TimeoutError()])
    ok(not isinstance(r, BaseException), f"hết giờ 180 giây: trả SendResult, không ném ({type(r).__name__})")
    if not isinstance(r, BaseException):
        ok(r.success is False and getattr(r, "retryable", None) is False and "outcome unknown" in (r.error or ""),
           f"hết giờ: thất bại, KHÔNG thử lại, nói rõ chưa biết kết quả ({r.error!r})")

    # sidecar tự hết hạn 120 giây (zca vẫn có thể đăng file sau đó)
    a, r = await gui_file([{"ok": False, "error": "attachment timeout 120s (tải HTTP xong, đang chờ websocket file_done (1 file), "
                                                  "listener online)"}])
    ok(not isinstance(r, BaseException) and getattr(r, "retryable", None) is False and "outcome unknown" in (r.error or ""),
       f"sidecar hết hạn: outcome unknown, không thử lại ({getattr(r, 'error', r)!r})")

    # C14 sidecar hết hạn TẢI HTTP hai lần (đã tự thử lại một lần) = CHƯA GỬI → không "outcome unknown", câu báo nhóm nói
    # rõ không gửi được (không bảo "có thể đã tới" khi nhóm không có file)
    loi = "UPLOAD_HTTP_TIMEOUT hai lần — chưa gửi file (máy chủ file Zalo không trả lời): UPLOAD_HTTP_TIMEOUT 45s"
    a, r = await gui_file([{"ok": False, "error": loi}])
    ok(not isinstance(r, BaseException) and r.success is False and "outcome unknown" not in (r.error or "")
       and "chưa gửi" in (r.error or ""), f"hết hạn tải HTTP: thất bại rõ ràng, không 'outcome unknown' ({getattr(r, 'error', r)!r})")
    await a.send("g", "⚠️ Couldn't deliver the file attachment (bao-cao-tuan.pdf).")
    msg = a._sidecar.calls[-1].get("message", "")
    ok("có thể đã tới" not in msg and "bao-cao-tuan.pdf" in msg, f"hết hạn tải HTTP: câu báo nhóm KHÔNG nói 'có thể đã tới' ({msg!r})")

    # lỗi mạng rõ ràng (chưa gửi gì): được thử lại
    a, r = await gui_file([{"ok": False, "error": "not connected"}])
    ok(not isinstance(r, BaseException) and getattr(r, "retryable", None) is True, "chưa kết nối: retryable=True")

    # câu báo của Hermes sau khi file HẾT GIỜ → tiếng Việt, nói có thể đã tới
    a, r = await gui_file([asyncio.TimeoutError()])
    await a.send("g", "⚠️ Couldn't deliver the file attachment (bao-cao-tuan.pdf).")
    msg = a._sidecar.calls[-1].get("message", "")
    ok("Couldn't" not in msg and "bao-cao-tuan.pdf" in msg and "có thể đã" in msg,
       f"sau khi hết giờ: báo tiếng Việt 'có thể đã tới' ({msg!r})")

    # một lượt gửi HAI file — A hết giờ, B hỏng thật; Hermes báo B trước rồi A → mỗi câu đúng file của nó
    a = mo([asyncio.TimeoutError(), {"ok": False, "error": "file quá lớn"}])
    await a._send_local_attachment("g", "/opt/data/media/A.pdf")
    await a._send_local_attachment("g", "/opt/data/media/B.xlsx")
    await a.send("g", "⚠️ Couldn't deliver the file attachment (B.xlsx).")
    msg_b = a._sidecar.calls[-1].get("message", "")
    await a.send("g", "⚠️ Couldn't deliver the file attachment (A.pdf).")
    msg_a = a._sidecar.calls[-1].get("message", "")
    ok("Chưa gửi được" in msg_b and "có thể đã" not in msg_b, f"B hỏng thật → 'chưa gửi được', không lấy nhầm dấu hết giờ của A ({msg_b!r})")
    ok("có thể đã" in msg_a and "A.pdf" in msg_a, f"A hết giờ → 'có thể đã tới' ({msg_a!r})")

    # hỏng thật (không phải hết giờ) → tiếng Việt "chưa gửi được"; DM cũng tiếng Việt
    for chat in ("g", "u1"):
        a = mo([])
        await a.send(chat, "⚠️ Couldn't deliver the file attachment (bang-gia.xlsx).")
        msg = a._sidecar.calls[-1].get("message", "") if a._sidecar.calls else ""
        ok("Couldn't" not in msg and "bang-gia.xlsx" in msg and "Chưa gửi được" in msg, f"{chat}: hỏng thật → tiếng Việt ({msg!r})")
    a = mo([])
    await a.send("g", "⚠️ Couldn't deliver the audio attachment.")
    msg = a._sidecar.calls[-1].get("message", "") if a._sidecar.calls else ""
    ok("Couldn't" not in msg and "âm thanh" in msg, f"audio → tiếng Việt ({msg!r})")
    a = mo([])
    await a.send("g", "Đây là file: Couldn't deliver the file attachment (x) là câu tiếng Anh.")
    msg = a._sidecar.calls[-1].get("message", "") if a._sidecar.calls else ""
    ok("Couldn't deliver" in msg, "câu trả lời bình thường có chứa cụm đó: không đụng")
    # GROUP GUARD chặn FILE của câu trả lời → không thử lại, câu báo nói "bị chặn" (không bảo nhắn lại), phiên trợ lý
    # nhận ghi chú vai user qua gateway.mirror.mirror_to_session (lượt sau không nói đã gửi file)
    import types
    ghi = []
    gia = types.ModuleType("gateway.mirror")
    gia.mirror_to_session = lambda *a, **k: ghi.append((a, k)) or True
    cu = sys.modules.get("gateway.mirror")
    sys.modules["gateway.mirror"] = gia
    try:
        ten = "bao-cao-viec-do-dang-2026-10-20.xlsx"
        a, r = await gui_file([{"ok": False, "error": f"BLOCKED_BY_GROUP_GUARD: nhóm X không nhận file {ten}"}],
                              path=f"/opt/data/kanban/attachments/t_1/{ten}")
        ok(not isinstance(r, BaseException) and r.success is False and getattr(r, "retryable", None) is False,
           f"guard chặn file: thất bại, KHÔNG thử lại ({getattr(r, 'error', r)!r})")
        ok(len(ghi) == 1, f"guard chặn file: ghi đúng MỘT ghi chú vào phiên ({len(ghi)})")
        a._sidecar.script.append({"ok": False, "error": f"BLOCKED_BY_GROUP_GUARD: nhóm X không nhận file {ten}"})
        await a._send_local_attachment("g", f"/opt/data/kanban/attachments/t_1/{ten}")   # notifier Kanban + lượt trợ lý: cùng file 2 lần
        ok(len(ghi) == 1, f"cùng file bị chặn lần 2 trong 5 phút: KHÔNG ghi chú thêm ({len(ghi)})")
        if ghi:
            (args, kw) = ghi[0]
            noi = " ".join(str(x) for x in args) + " " + str(kw)
            ok(kw.get("role") == "user" and args[:2] == ("zalo-user", "g") and ten in noi and "BLOCKED_BY_GROUP_GUARD" in noi,
               f"ghi chú: vai user, đúng nền tảng + chat, có tên file + lý do ({ghi[0]!r})")
        await a.send("g", f"⚠️ Couldn't deliver the file attachment ({ten}).")
        msg = a._sidecar.calls[-1].get("message", "")
        ok(ten in msg and "bị chặn" in msg and "nhắn lại" not in msg and "Couldn't" not in msg,
           f"câu báo sau khi guard chặn: nói bị chặn, KHÔNG bảo nhắn lại ({msg!r})")
        # mirror lỗi / không có → vẫn trả SendResult, không ném
        gia.mirror_to_session = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("chữ ký đổi"))
        a, r = await gui_file([{"ok": False, "error": "BLOCKED_BY_GROUP_GUARD: x"}])
        ok(not isinstance(r, BaseException) and r.success is False, f"mirror hỏng: vẫn trả SendResult ({r!r})")
        # file hỏng vì lý do khác: KHÔNG ghi chú phiên (giữ hành vi )
        ghi.clear(); gia.mirror_to_session = lambda *a, **k: ghi.append((a, k)) or True
        a, r = await gui_file([{"ok": False, "error": "file quá lớn"}])
        ok(not ghi, "lỗi khác guard: không ghi chú phiên")
    finally:
        if cu is None:
            sys.modules.pop("gateway.mirror", None)
        else:
            sys.modules["gateway.mirror"] = cu
    # file Kanban vào nhóm HAI lần — notifier Kanban của Hermes tự gửi tệp khi phiếu xong, rồi lượt trợ lý kèm MEDIA gửi
    # lại (nhóm mẫu: 5 file × 2, cách 13 giây). Cùng chat + cùng tên + cùng cỡ đã gửi ĐƯỢC trong 10 phút → không gửi lại.
    import os
    import tempfile
    d = tempfile.mkdtemp()
    f = os.path.join(d, "bao-cao-dang-cho-20261019-2126.xlsx")
    open(f, "wb").write(b"x" * 100)
    a = mo([])
    r1 = await a._send_local_attachment("g", f)
    r2 = await a._send_local_attachment("g", f)
    so_lan = sum(1 for c in a._sidecar.calls if c.get("op") == "send_attachment")
    ok(r1.success and r2.success and so_lan == 1 and r2.message_id == r1.message_id,
       f"cùng file cùng chat 2 lần trong 10 phút: gửi MỘT lần, lần 2 trả thành công + mã tin lần 1 ({so_lan} lần, {r1.message_id}/{r2.message_id})")
    await a._send_local_attachment("u1", f)
    ok(sum(1 for c in a._sidecar.calls if c.get("op") == "send_attachment") == 2, "chat khác: vẫn gửi")
    open(f, "wb").write(b"y" * 200)
    await a._send_local_attachment("g", f)
    ok(sum(1 for c in a._sidecar.calls if c.get("op") == "send_attachment") == 3, "cùng tên nhưng nội dung khác cỡ: vẫn gửi")
    a = mo([{"ok": False, "error": "not connected"}])
    await a._send_local_attachment("g", f)
    await a._send_local_attachment("g", f)
    ok(sum(1 for c in a._sidecar.calls if c.get("op") == "send_attachment") == 2, "lần 1 hỏng: lần 2 vẫn gửi (chỉ nhớ lần gửi ĐƯỢC)")
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
