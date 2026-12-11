"""Kênh workchat đưa khai báo "một lần gửi" ra tin chuẩn hoá. Chạy: python tests/test_workchat_batch.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import _modules  # noqa: E402
from transports.workchat import transport as workchat  # noqa: E402

sb = _modules.load("send_batch", "send_batch_wc")


def test_may_chu_moi_tra_batch():
    lan = workchat._batch_of({"client_id": "x", "batch": {"id": "0123456789ab", "index": 2, "total": 4}})
    assert lan == {"id": "0123456789ab", "index": 2, "total": 4}
    assert sb.batch_of({"batch": lan}) == ("0123456789ab", 2, 4), "lõi nhận đúng dạng kênh đưa ra"


def test_app_cu_suy_tu_ma_nhom_anh():
    lan = workchat._batch_of({"client_id": "al0123456789ab~3"})
    assert lan == {"id": "al0123456789ab", "index": 3, "total": None}
    assert sb.batch_of({"batch": lan}) == ("al0123456789ab", 3, None)


def test_tin_thuong_khong_co_batch():
    for m in ({}, {"client_id": "c_abc"}, {"client_id": "al0123~1"}, {"client_id": "al0123456789AB~1"}, {"batch": "x"}):
        assert workchat._batch_of(m) is None, m


def test_tin_nhieu_tep():
    img = {"id": "f1", "mime": "image/png", "name": "a.png"}
    pdf = {"id": "f2", "mime": "application/pdf", "name": "b.pdf", "caption": "bản giá"}
    m = {"file": img, "files": [img, dict(img, id="f3"), pdf]}
    assert [f["id"] for f in workchat._files_of(m)] == ["f1", "f3", "f2"]
    assert workchat._msg_type_of([img, dict(img, id="f3")]) == "chat.photo"
    assert workchat._msg_type_of([img, pdf]) == "share.file"
    assert workchat._msg_type_of([]) == "webchat"
    assert workchat._msg_type_of([{"id": "v", "mime": "audio/mp4", "duration_ms": 3}]) == "chat.voice"


def test_tin_cu_chi_co_file():
    assert [f["id"] for f in workchat._files_of({"file": {"id": "f9", "mime": "text/plain"}})] == ["f9"]
    assert workchat._files_of({"text": "chữ"}) == []


if __name__ == "__main__":
    n = 0
    for ten, f in sorted(globals().items()):
        if ten.startswith("test_"):
            f()
            n += 1
            print("PASS", ten)
    print(f"== {n} PASS / 0 FAIL")
