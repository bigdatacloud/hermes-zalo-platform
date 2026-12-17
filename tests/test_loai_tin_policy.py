"""Adapter truyền LOẠI tin (message_kind) cho policy trước LLM — ảnh ở nhóm không được đọc ảnh KHÔNG BAO GIỜ tới handle_message.

has_media đúng cho cả ảnh, tệp, thoại nên policy không tách được; ảnh có chú thích / có tag lọt qua luật chữ. Test policy riêng sẽ xanh
mà production vẫn lọt nếu adapter không truyền loại tin — test này chạy qua _process_message thật với policy mẫu.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_inbound_dispatch import mo, ok, dem  # noqa: E402
from test_send_outbox import module  # noqa: E402

from features import group_monitor  # noqa: E402

NHOM_K, NHOM_L = "8000000000000000306", "8000000000000000305"
KHO = "8000000000000000301"   # nhóm mẫu: luật đọc ảnh (nhom-h-mot-anh) — phải KHÔNG đổi
ANH = "https://photo-stal-2.zdn.vn/gr/jpg/a.jpg"
TEP = "https://file-stal-3.dlfl.vn/gr/a/b"


def tin(chat, mid, msg_type, text, media, mention=False, tep=None, quote_bot=False):
    return {"chat_id": chat, "chat_type": "group", "group_name": "Nhóm", "sender_id": "123", "sender_name": "Thợ", "message_id": mid,
            "msg_type": msg_type, "text": text, "media": media, "is_self": False, "was_mentioned": mention, "implicit_mention": quote_bot,
            "quote": {"owner_id": "999", "msg": "Hôm nay nhóm làm xong 80 bộ", "message_id": "5"} if quote_bot else None, "tep": tep}


NHOM_TAG = ("8000000000000000313", "8000000000000000305", "8000000000000000310", "8000000000000000342")
ANH2 = "8000000000000000327"   # nhóm mẫu: luật đọc ảnh (tro-ly-bon-nhom-b-anh) — phải KHÔNG đổi
VIDEO = "https://video-stal-1.zdn.vn/gr/mp4/v.mp4"
TEP_ANH = "https://file-stal-3.dlfl.vn/gr/x/IMG_2041.jpg"


def khong_url(ev, *urls):
    """Sự kiện giao mô hình không mang đường dẫn nào của tệp đính kèm — ở chữ, ở raw_message (text + media)."""
    raw = ev.raw_message if isinstance(ev.raw_message, dict) else {}
    noi = [ev.text, str(raw.get("text") or ""), str(raw.get("media") or "")]
    return not any(u[:16] in x for u in urls for x in noi) and not raw.get("media")


async def main() -> int:
    # bảng đổi loại tin của sổ giám sát → từ vựng của policy: phủ ĐỦ mọi loại của group_monitor, chỉ dùng từ vựng policy
    ok(set(module._POLICY_MESSAGE_KINDS) == set(group_monitor.LEDGER_MESSAGE_KINDS), "bảng loại tin phủ đủ group_monitor.LEDGER_MESSAGE_KINDS")
    tu_vung = getattr(sys.modules[module.IngressPolicy.__module__], "MESSAGE_KINDS", frozenset())
    ok(bool(tu_vung) and set(module._POLICY_MESSAGE_KINDS.values()) <= set(tu_vung), "bảng loại tin chỉ dùng từ vựng MESSAGE_KINDS của policy")
    ok(module._policy_message_kind({"msg_type": "chat.photo"}) == "image", "chat.photo → image")
    ok(module._policy_message_kind({"msg_type": "share.file"}) == "file", "share.file → file")
    ok(module._policy_message_kind({"msg_type": "chat.voice"}) == "voice", "chat.voice → voice")
    ok(module._policy_message_kind({}) == "other", "thiếu msg_type → other (không khớp luật ảnh)")

    a = mo()
    a._group_chat_ids = {NHOM_K, NHOM_L, KHO, *NHOM_TAG}
    anh_media = [{"type": "link", "url": ANH}, {"type": "thumb", "url": ANH}]
    ca = [("trơn", ANH, False), ("chú thích", "lô 12 xong\n" + ANH, False)]
    for chat in (NHOM_K, NHOM_L):
        for ten, text, mention in ca:
            truoc = len(a.events)
            mid = f"{chat[-4:]}-{ten}"
            await a._process_message(tin(chat, mid, "chat.photo", text, anh_media, mention))
            ok(len(a.events) == truoc, f"{chat} ảnh {ten} → không gọi trợ lý")
            ok(mid in a.log_rows, f"{chat} ảnh {ten} → sổ chat vẫn ghi")

    # ── ──
    # (1) ảnh / video gửi DẠNG TỆP: phân loại theo đuôi (tep.duoi của sidecar, thiếu thì dòng đầu = tên tệp); zca-js không cho MIME
    for tep, ten_dong, mong in (({"ten": "IMG_2041.JPG", "duoi": "jpg", "co": 1}, "IMG_2041.JPG", "image"),
                                ({"ten": "a.heic", "duoi": "heic", "co": 1}, "a.heic", "image"),
                                ({"ten": "a.png", "duoi": None, "co": 1}, "a.png", "image"),
                                (None, "chup.webp", "image"),
                                ({"ten": "clip.MOV", "duoi": "mov", "co": 1}, "clip.MOV", "video"),
                                ({"ten": "bang.xlsx", "duoi": "xlsx", "co": 1}, "bang.xlsx", "file"),
                                (None, "bang.xlsx", "file"), (None, "", "file")):
        thu = {"msg_type": "share.file", "tep": tep, "text": ten_dong + "\n" + TEP_ANH, "media": [{"type": "link", "url": TEP_ANH}]}
        ok(module._policy_message_kind(thu) == mong, f"share.file {ten_dong or '(không tên)'} → {mong}")
    ok(module._policy_message_kind({"msg_type": "chat.photo", "tep": {"duoi": "xlsx"}}) == "image", "chat.photo luôn là image (đuôi không đổi)")
    ok(group_monitor.message_kind("share.file") == "tep", "sổ giám sát vẫn ghi tệp ảnh là TỆP (chỉ loại của policy đổi)")
    tep_anh = [{"type": "link", "url": TEP_ANH}]
    for chat in (NHOM_K,) + NHOM_TAG:
        truoc = len(a.events)
        await a._process_message(tin(chat, f"{chat[-4:]}-tepanh", "share.file", "IMG_2041.jpg\n" + TEP_ANH, tep_anh,
                                     tep={"ten": "IMG_2041.jpg", "duoi": "jpg", "co": 9}))
        ok(len(a.events) == truoc, f"{chat} ảnh gửi dạng tệp → không gọi trợ lý")
    # (2) video: trơn / chú thích → bỏ, ở cả 4 nhóm
    vid_media = [{"type": "link", "url": VIDEO}, {"type": "thumb", "url": ANH}]
    for chat in (NHOM_K,) + NHOM_TAG:
        for ten, text in (("trơn", VIDEO), ("chú thích", "máy cắt kêu to\n" + VIDEO)):
            truoc = len(a.events)
            await a._process_message(tin(chat, f"{chat[-4:]}-vid-{ten}", "chat.video.msg", text, vid_media))
            ok(len(a.events) == truoc, f"{chat} video {ten} → không gọi trợ lý")
    # (3) ảnh / video có TAG (hoặc trích tin trợ lý) + có chữ → lượt chạy trên PHẦN CHỮ, không đường dẫn tệp nào tới mô hình
    for chat in (NHOM_K,) + NHOM_TAG:
        for loai, mt, media, url, kw in (("ảnh tag", "chat.photo", anh_media, ANH, {"mention": True}),
                                         ("ảnh trích trợ lý", "chat.photo", anh_media, ANH, {"quote_bot": True}),
                                         ("video tag", "chat.video.msg", vid_media, VIDEO, {"mention": True})):
            truoc = len(a.events)
            await a._process_message(tin(chat, f"{chat[-4:]}-{loai}", mt, "@trợ lý máy này hỏng gì\n" + url, media, **kw))
            if chat in NHOM_TAG and not kw.get("mention"):
                # nhóm chỉ nhận khi tag chỉ nhận khi TAG — trích tin trợ lý không tag → không gọi trợ lý, sổ chat vẫn ghi
                ok(len(a.events) == truoc, f"{chat} {loai} (không tag) → không gọi trợ lý ()")
                ok(f"{chat[-4:]}-{loai}" in a.log_rows, f"{chat} {loai} (không tag) → sổ chat vẫn ghi")
                continue
            ok(len(a.events) == truoc + 1, f"{chat} {loai} + chữ → tới trợ lý (phần chữ)")
            if len(a.events) == truoc + 1:
                ev = a.events[-1]
                ok(khong_url(ev, url, ANH), f"{chat} {loai}: chữ + raw_message không còn đường dẫn tệp")
                ok("máy này hỏng gì" in ev.text, f"{chat} {loai}: giữ chú thích của người gửi")
                ok(module.MEDIA_STRIPPED_PREFIX in ev.text, f"{chat} {loai}: báo trợ lý tệp không được đưa vào")
                ok(ev.media_urls == [], f"{chat} {loai}: không tệp nào trong media_urls")
                ok(a._turn_record(ev)["reply_allowed"] is True and not getattr(ev, "metadata", None), f"{chat} {loai}: lượt được trả lời")
    # tệp ảnh có trích tin trợ lý — chỉ tên tệp là chữ: dù tới trợ lý cũng KHÔNG có đường dẫn nào tới mô hình
    truoc = len(a.events)
    await a._process_message(tin(NHOM_L, "g1-tepanh-q", "share.file", "IMG_9.jpg\n" + TEP_ANH, tep_anh, quote_bot=True,
                                 tep={"ten": "IMG_9.jpg", "duoi": "jpg", "co": 9}))
    if len(a.events) == truoc + 1:
        ok(khong_url(a.events[-1], TEP_ANH), "tệp ảnh trích tin trợ lý: không đường dẫn tới mô hình")
    # bỏ không sạch (đường dẫn bị sidecar cắt bớt nằm GIỮA dòng) → KHÔNG đưa tới mô hình (fail-closed)
    truoc = len(a.events)
    cut = ANH[:30] + "… [cắt bớt 11 ký tự]"
    await a._process_message(tin(NHOM_L, "g1-cut", "chat.photo", "@trợ lý xem " + cut, anh_media, mention=True))
    ok(len(a.events) == truoc, "đường dẫn còn sót sau khi bỏ → không gọi trợ lý (fail-closed)")
    # bốn nhóm chỉ nhận khi tag CHỈ gọi trợ lý khi được TAG. Chữ, tệp, trích tin trợ lý / tin máy không tag → không gọi
    # trợ lý; sổ chat VẪN ghi (giám sát nhóm); đích thả cảm xúc vẫn nhớ.
    for chat in NHOM_TAG:
        k = chat[-4:]
        for mid, mt, text, media, kw in ((f"{k}-chu", "webchat", "hôm nay xong 120 bộ", [], {}),
                                         (f"{k}-dong", "webchat", "📦 Việc mẫu · Nhóm 2 · SL 85", [], {}),
                                         (f"{k}-tep", "share.file", "bang.xlsx\n" + TEP, [{"type": "link", "url": TEP}], {}),
                                         (f"{k}-quote", "webchat", "đã tắt", [], {"quote_bot": True})):
            truoc = len(a.events)
            await a._process_message(tin(chat, mid, mt, text, media, **kw))
            ok(len(a.events) == truoc, f"{chat} {mid} không tag → không gọi trợ lý ()")
            ok(mid in a.log_rows, f"{chat} {mid} không tag → sổ chat vẫn ghi")
        truoc = len(a.events)
        await a._process_message(tin(chat, f"{k}-tag", "webchat", "@trợ lý hôm nay làm bao nhiêu", [], mention=True))
        ok(len(a.events) == truoc + 1, f"{chat} có tag → tới trợ lý")
        ok(f"{k}-tag" in a.log_rows, f"{chat} có tag → sổ chat ghi")
    # tin skip vẫn được nhớ làm đích thả cảm xúc (script / lượt sau thả 👍 lên tin này được)
    m = dict(tin(NHOM_L, "86430001", "webchat", "📦 Việc mẫu · Nhóm 2 · SL 85", []), cli_msg_id="17000001")
    truoc = len(a.events)
    await a._process_message(m)
    ok(len(a.events) == truoc and "86430001" in a.__dict__.get("_reaction_targets", {}), "tin skip ở nhóm chỉ nhận khi tag vẫn nhớ đích thả cảm xúc")
    # nhóm mặc định: chữ không tag vẫn vào lượt im (mặc định auto)
    truoc = len(a.events)
    await a._process_message(tin(NHOM_K, "cd-chu", "webchat", "máy in hỏng", []))
    ok(len(a.events) == truoc + 1, "nhóm mặc định: chữ vẫn tới trợ lý (mặc định)")
    # nhóm được đọc ảnh (nhóm mẫu): ảnh vẫn tới trợ lý
    truoc = len(a.events)
    await a._process_message(tin(KHO, "kho-anh", "chat.photo", ANH, anh_media))
    ok(len(a.events) == truoc + 1, "nhóm mẫu (được đọc ảnh): ảnh vẫn tới trợ lý")
    ok(ANH in a.events[-1].text, "nhóm mẫu: ảnh vẫn mang đường dẫn (không bị bỏ)")
    # nhóm được đọc ảnh nhận tệp ảnh / ảnh có tag / video NHƯ CŨ (đường dẫn còn nguyên)
    a._group_chat_ids |= {ANH2}
    for chat in (KHO, ANH2):
        for mid, mt, text, media, kw in (("tepanh", "share.file", "IMG_1.jpg\n" + TEP_ANH, tep_anh,
                                          {"tep": {"ten": "IMG_1.jpg", "duoi": "jpg", "co": 1}}),
                                         ("anhtag", "chat.photo", "@trợ lý đọc mã\n" + ANH, anh_media, {"mention": True}),
                                         ("video", "chat.video.msg", "clip\n" + VIDEO, vid_media, {})):
            truoc = len(a.events)
            await a._process_message(tin(chat, f"{chat[-4:]}-{mid}", mt, text, media, **kw))
            ok(len(a.events) == truoc + 1, f"{chat} {mid} → vẫn tới trợ lý")
            if len(a.events) == truoc + 1:
                ok(text.split("\n")[-1] in a.events[-1].text, f"{chat} {mid}: đường dẫn còn nguyên (nhóm được đọc)")
    print(f"== {dem['pass']} PASS / {dem['fail']} FAIL")
    return 1 if dem["fail"] else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
