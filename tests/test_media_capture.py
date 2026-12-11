import asyncio
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# nhóm chụp tin nằm ở tệp cấu hình (media-capture.json ← capture.json) — test chạy với cấu hình mẫu của một nơi dùng
# (tests/fixtures/media-capture.test.json: tên cũ, khoá cũ + url_env / key_env). Tên mới / tên cũ / khoá thiếu: tests/test_features_names.py.
os.environ["CHAT_BRIDGE_MEDIA_CAPTURE_FILE"] = str(ROOT / "tests" / "fixtures" / "media-capture.test.json")

from features import media_capture  # noqa: E402
from features.media_capture import MediaCapture, TARGET_GROUPS, normalize_capture_message  # noqa: E402


def test_m0_cau_hinh():
    src = (ROOT / "features" / "media_capture.py").read_text(encoding="utf-8")
    assert not re.search(r"[\"'][0-9]{12,20}[\"']", src), "media_capture.py không còn ID nhóm cứng"
    assert len(TARGET_GROUPS) == 3
    with tempfile.TemporaryDirectory() as d:
        thieu = media_capture.load_config(Path(d) / "khong-co.json")
        assert thieu.groups == frozenset() and thieu.env_file is None, "thiếu tệp → không chụp nhóm nào"
        f = Path(d) / "cap.json"
        f.write_text(json.dumps({"phien_ban": 1, "nhom": ["-100777"], "bucket": "kho-anh"}), encoding="utf-8")
        c2 = media_capture.load_config(f)
        assert c2.groups == frozenset({"-100777"}) and c2.bucket == "kho-anh"
        f.write_text("{ hỏng", encoding="utf-8")
        assert media_capture.load_config(f).groups == frozenset(), "tệp hỏng → không chụp (không sập adapter)"
    fx = media_capture.load_config(ROOT / "tests" / "fixtures" / "media-capture.test.json")
    assert not fx.missing_keys(), f"cấu hình mẫu phải đủ đích (url_env / key_env / bucket): thiếu {fx.missing_keys()}"


CAPTURE_GROUP = "8000000000000000308"
IMAGE_URL = "https://photo-stal-12.zdn.vn/gr/jpg/example/report.jpg"


def message(**overrides):
    value = {
        "chat_id": CAPTURE_GROUP,
        "chat_type": "group",
        "sender_id": "user-1",
        "sender_name": "Sample User",
        "message_id": "8000000000000000348",
        "text": "Báo cáo bước cuối",
        "ts": 1_788_560_000_000,
        "media": [],
    }
    value.update(overrides)
    return value


async def main():
    test_m0_cau_hinh()
    assert CAPTURE_GROUP in TARGET_GROUPS
    assert normalize_capture_message({**message(), "chat_id": "other"}) is None
    assert normalize_capture_message({**message(), "chat_type": "dm"}) is None

    normalized = normalize_capture_message(message())
    assert normalized is not None
    assert normalized["thread_id"] == CAPTURE_GROUP
    assert normalized["zalo_global_msg_id"] == "8000000000000000348"
    assert normalized["sender_zalo_id"] == "user-1"
    assert normalized["raw_text"] == "Báo cáo bước cuối"
    assert normalized["image_url"] is None
    assert normalized["zalo_ts"].endswith("Z")

    with tempfile.TemporaryDirectory() as directory:
        inserted = []
        capture = MediaCapture(
            base_url="https://example.supabase.co",
            bucket="kho-anh",
            service_key="test-only",
            state_dir=Path(directory),
            inserter=lambda row: inserted.append(row) or 201,
        )
        assert await capture.capture(message()) is True
        assert len(inserted) == 1
        assert inserted[0]["attachments"] is None
        assert inserted[0]["bridge_event_id"] == normalized["bridge_event_id"]
        # Process-local duplicate hooks/events do not insert twice.
        assert await capture.capture(message()) is False
        assert len(inserted) == 1

    with tempfile.TemporaryDirectory() as directory:
        fetched = []
        uploaded = []
        inserted = []

        def fetch(url):
            fetched.append(url)
            return b"fake-jpeg", "image/jpeg"

        def upload(group_id, message_id, body, content_type):
            uploaded.append((group_id, message_id, body, content_type))
            return "https://example.supabase.co/storage/report.jpg"

        capture = MediaCapture(
            base_url="https://example.supabase.co",
            bucket="kho-anh",
            service_key="test-only",
            state_dir=Path(directory),
            fetcher=fetch,
            uploader=upload,
            inserter=lambda row: inserted.append(row) or 201,
        )
        image_message = message(
            message_id="image-1",
            text=f"Báo cáo bước hai\n{IMAGE_URL}",
            media=[{"type": "link", "url": IMAGE_URL}],
        )
        assert await capture.capture(image_message) is True
        assert fetched == [IMAGE_URL]
        assert uploaded[0][:2] == (CAPTURE_GROUP, "image-1")
        assert inserted[0]["raw_text"] == "Báo cáo bước hai"
        assert inserted[0]["attachments"][0]["bucket_url"].endswith("report.jpg")

    with tempfile.TemporaryDirectory() as directory:
        state_dir = Path(directory)

        def fail_insert(_row):
            raise RuntimeError("temporary outage")

        capture = MediaCapture(
            base_url="https://example.supabase.co",
            bucket="kho-anh",
            service_key="test-only",
            state_dir=state_dir,
            inserter=fail_insert,
        )
        assert await capture.capture(message(message_id="dlq-1")) is False
        dlq = state_dir / "media-capture.dlq.jsonl"
        assert dlq.exists()
        assert "dlq-1" in dlq.read_text(encoding="utf-8")

    with tempfile.TemporaryDirectory() as directory:
        inserted = []
        capture = MediaCapture(
            base_url="https://example.supabase.co",
            bucket="kho-anh",
            service_key="test-only",
            state_dir=Path(directory),
            inserter=lambda row: inserted.append(row) or 201,
            sweep_seconds=3600,
        )
        capture.start()
        assert capture.submit({**message(), "chat_id": "not-listed"}) is False
        assert capture.submit(message(message_id="submitted-1")) is True
        await capture.close()
        assert [row["zalo_global_msg_id"] for row in inserted] == ["submitted-1"]

    # quét DLQ đọc cả file rồi GHI ĐÈ — dòng mới thêm vào giữa lúc quét bị mất. Quét phải đổi tên file trước.
    with tempfile.TemporaryDirectory() as directory:
        state_dir = Path(directory)
        holder = {}

        def flaky_insert(row):
            if row["zalo_global_msg_id"] == "dlq-ok":
                holder["cap"]._append_dlq({**row, "zalo_global_msg_id": "dlq-moi"})   # tin mới hỏng ĐÚNG lúc đang quét
                return 201
            raise RuntimeError("still down")

        cap = MediaCapture(base_url="https://example.supabase.co", bucket="kho-anh", service_key="test-only", state_dir=state_dir,
                        inserter=flaky_insert)
        holder["cap"] = cap
        base_row = normalize_capture_message(message())
        base_row.pop("image_url")
        cap._append_dlq({**base_row, "zalo_global_msg_id": "dlq-ok"})
        cap._append_dlq({**base_row, "zalo_global_msg_id": "dlq-van-hong"})
        replayed, remaining = await cap.sweep_dlq_once()
        left = (state_dir / "media-capture.dlq.jsonl").read_text(encoding="utf-8")
        assert replayed == 1, replayed
        assert "dlq-van-hong" in left and "dlq-moi" in left, f"Q-1: dòng thêm giữa lúc quét phải còn trong DLQ: {left!r}"
        assert "dlq-ok" not in left
        assert not list(state_dir.glob("media-capture.dlq.jsonl.sweep*")), "không để lại file tạm của lần quét"

    # đợt 30–50 ảnh — tải ảnh TRƯỚC khi lấy semaphore chiếm hết luồng executor chung. Tải phải nằm trong semaphore.
    with tempfile.TemporaryDirectory() as directory:
        fetched = []
        cap = MediaCapture(base_url="https://example.supabase.co", bucket="kho-anh", service_key="test-only", state_dir=Path(directory),
                        fetcher=lambda url: fetched.append(url) or (b"x", "image/jpeg"),
                        uploader=lambda *a: "https://example.supabase.co/s.jpg", inserter=lambda row: 201)
        cap._semaphore = asyncio.Semaphore(0)   # mọi suất đang bận
        task = asyncio.create_task(cap.capture(message(message_id="q2", text=f"Báo cáo\n{IMAGE_URL}",
                                                       media=[{"type": "link", "url": IMAGE_URL}])))
        await asyncio.sleep(0.2)
        assert fetched == [], "Q-2: chưa lấy được semaphore thì chưa được tải ảnh"
        cap._semaphore.release()
        assert await task is True and fetched == [IMAGE_URL]

    # media-capture.log xoay vòng theo cỡ (không phình mãi)
    with tempfile.TemporaryDirectory() as directory:
        cap = MediaCapture(base_url="https://example.supabase.co", bucket="kho-anh", service_key="test-only", state_dir=Path(directory),
                        inserter=lambda row: 201)
        cap.log_max_bytes = 2000
        for i in range(80):
            cap._log({"i": i, "pad": "x" * 60})
        log = Path(directory) / "media-capture.log"
        assert log.stat().st_size <= 2000 + 200, log.stat().st_size
        assert (Path(directory) / "media-capture.log.1").exists(), "R-2: phải xoay sang .1"

    print("media capture tests passed")


asyncio.run(main())
