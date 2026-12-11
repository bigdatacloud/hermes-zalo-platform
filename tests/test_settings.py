"""core.settings — đọc cấu hình với tên mới + tên cũ (lớp tương thích của đợt tổng quát hoá cầu nối).

env(new, *legacy, default=...) ưu tiên tên mới; chỉ khi tên mới vắng mới đọc tên cũ và ghi ĐÚNG MỘT dòng WARNING mỗi tên cũ mỗi tiến
trình ("deprecated env <CŨ> → <MỚI>"). config_path(new, *legacy) trả tệp đầu tiên tồn tại (mới trước, rồi cũ theo thứ tự), không có tệp nào
thì trả đường mới; đọc tệp tên cũ cũng cảnh báo một lần ("deprecated file <CŨ> → <MỚI>").
Có cả tên mới lẫn tên cũ: tên mới thắng, tên cũ khác giá trị (tệp cũ còn nằm cạnh tệp mới) ghi thêm MỘT dòng "deprecated env <CŨ> ignored
(<MỚI> set)" / "deprecated file <CŨ> ignored (<MỚI> exists)" — chỉ tên, không bao giờ giá trị; cùng giá trị thì im.
Chạy: python tests/test_settings.py (container không có pytest; laptop: python -m pytest tests/test_settings.py -q)
"""
import logging
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import settings  # noqa: E402

NEW, OLD, OLD2 = "CHAT_BRIDGE_X", "ZALO_USER_X", "ZALO_OLDER_X"


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def warnings(self):
        return [r.getMessage() for r in self.records if r.levelno == logging.WARNING]


@contextmanager
def _capture():
    handler = _Capture()
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield handler
    finally:
        root.removeHandler(handler)


@contextmanager
def _env(**values):
    """Đặt các biến (None = bỏ biến) trong khối, trả nguyên trạng sau khối; xoá luôn sổ cảnh báo để mỗi ca tự đứng."""
    names = {NEW, OLD, OLD2, *values}
    saved = {n: os.environ.get(n) for n in names}
    for n in names:
        os.environ.pop(n, None)
    for n, v in values.items():
        if v is not None:
            os.environ[n] = v
    settings.reset_warnings()
    try:
        yield
    finally:
        for n, v in saved.items():
            os.environ.pop(n, None)
            if v is not None:
                os.environ[n] = v
        settings.reset_warnings()


def test_new_name_wins():
    """Tên mới thắng; tên cũ đặt KHÁC giá trị thì vẫn ghi MỘT WARNING "ignored" (chỉ nêu tên, không bao giờ nêu giá trị) — sửa tên cũ
    sau khi tên mới đã có là sửa vào chỗ không ai đọc. Cùng giá trị thì im (script cấp khoá ghi cả hai tên trong thời
    gian chuyển tiếp). Tên cũ rỗng = chưa đặt."""
    ignored = f"deprecated env {OLD} ignored ({NEW} set)"
    with _env(**{NEW: "val-new-1", OLD: "val-old-2"}), _capture() as cap:
        assert settings.env(NEW, OLD) == "val-new-1"
        assert settings.env(NEW, OLD) == "val-new-1"
        assert settings.env_name(NEW, OLD) == NEW
        assert cap.warnings() == [ignored], cap.warnings()   # một dòng dù gọi lặp bằng env() lẫn env_name()
        assert "val-new-1" not in " ".join(cap.warnings()) and "val-old-2" not in " ".join(cap.warnings())   # không lộ giá trị
        assert all("val-" not in str(r.args) for r in cap.records), [r.args for r in cap.records]
    with _env(**{NEW: "same", OLD: "same"}), _capture() as cap:
        assert settings.env(NEW, OLD) == "same"
        assert cap.warnings() == [], cap.warnings()   # cùng giá trị: im
    with _env(**{NEW: "a", OLD: ""}), _capture() as cap:
        assert settings.env(NEW, OLD) == "a"
        assert cap.warnings() == [], cap.warnings()   # tên cũ rỗng = chưa đặt: không có gì để bỏ qua
    # nhiều tên cũ: chỉ tên có giá trị KHÁC bị nêu, mỗi tên một dòng
    with _env(**{NEW: "a", OLD: "b", OLD2: "a"}), _capture() as cap:
        assert settings.env(NEW, OLD, OLD2) == "a"
        assert cap.warnings() == [ignored], cap.warnings()
    with _env(**{NEW: "a", OLD: "b", OLD2: "c"}), _capture() as cap:
        settings.env(NEW, OLD, OLD2)
        assert cap.warnings() == [ignored, f"deprecated env {OLD2} ignored ({NEW} set)"], cap.warnings()
    # đặt lại sổ cảnh báo → thấy lại dòng
    with _env(**{NEW: "a", OLD: "b"}), _capture() as cap:
        settings.env(NEW, OLD)
        settings.reset_warnings()
        settings.env(NEW, OLD)
        assert cap.warnings() == [ignored, ignored], cap.warnings()


def test_ignored_does_not_replace_deprecated_line():
    """Hai dòng khác nhau: chỉ tên cũ → "deprecated env <CŨ> → <MỚI>" (như trước); có cả tên mới khác giá trị → "… ignored (…)"; không dòng
    nào thay dòng kia."""
    with _env(**{OLD: "b"}), _capture() as cap:
        settings.env(NEW, OLD)
        assert cap.warnings() == [f"deprecated env {OLD} → {NEW}"], cap.warnings()
    with _env(**{NEW: "a", OLD: "b"}), _capture() as cap:
        settings.env(NEW, OLD)
        assert cap.warnings() == [f"deprecated env {OLD} ignored ({NEW} set)"], cap.warnings()


def test_warn_legacy_ignored_present_semantics():
    """warn_legacy_ignored(new, *legacy): cho nơi tự định nghĩa "tên mới đã đặt" (vd họ ``key in os.environ``, đặt rỗng vẫn tính). Tên mới
    đặt RỖNG mà tên cũ có giá trị → vẫn báo (giá trị cũ không ai đọc); tên mới không đặt → không báo gì (nơi gọi tự đọc tên cũ)."""
    with _env(**{NEW: "", OLD: "b"}), _capture() as cap:
        settings.warn_legacy_ignored(NEW, OLD)
        assert cap.warnings() == [f"deprecated env {OLD} ignored ({NEW} set)"], cap.warnings()
    with _env(**{OLD: "b"}), _capture() as cap:
        settings.warn_legacy_ignored(NEW, OLD)
        assert cap.warnings() == [], cap.warnings()
    with _env(**{NEW: "a", OLD: "a"}), _capture() as cap:
        settings.warn_legacy_ignored(NEW, OLD)
        assert cap.warnings() == [], cap.warnings()


def test_legacy_read_warns_once():
    with _env(**{OLD: "b"}), _capture() as cap:
        assert settings.env(NEW, OLD) == "b"
        assert settings.env(NEW, OLD) == "b"
        assert cap.warnings() == [f"deprecated env {OLD} → {NEW}"], cap.warnings()


def test_legacy_order_and_each_name_warns_once():
    # nhiều tên cũ: lấy cái đầu tiên đang có; tên cũ không dùng tới thì không cảnh báo
    with _env(**{OLD2: "c"}), _capture() as cap:
        assert settings.env(NEW, OLD, OLD2) == "c"
        assert cap.warnings() == [f"deprecated env {OLD2} → {NEW}"], cap.warnings()
    with _env(**{OLD: "b", OLD2: "c"}), _capture() as cap:
        assert settings.env(NEW, OLD, OLD2) == "b"
        assert cap.warnings() == [f"deprecated env {OLD} → {NEW}"], cap.warnings()


def test_empty_new_name_falls_back():
    # biến đặt nhưng rỗng = chưa đặt (như os.getenv(X) or d): rơi xuống tên cũ, rồi default
    with _env(**{NEW: "", OLD: "b"}), _capture() as cap:
        assert settings.env(NEW, OLD) == "b"
        assert cap.warnings() == [f"deprecated env {OLD} → {NEW}"], cap.warnings()
    with _env(**{NEW: "", OLD: ""}), _capture() as cap:
        assert settings.env(NEW, OLD, default="d") == "d"
        assert settings.env(NEW, OLD) is None
        assert cap.warnings() == [], cap.warnings()


def test_reset_warnings_rearms():
    with _env(**{OLD: "b"}), _capture() as cap:
        settings.env(NEW, OLD)
        settings.reset_warnings()
        settings.env(NEW, OLD)
        assert len(cap.warnings()) == 2, cap.warnings()


def test_default():
    with _env(), _capture() as cap:
        assert settings.env(NEW, OLD) is None
        assert settings.env(NEW, OLD, default="d") == "d"
        assert settings.env(NEW, default="d") == "d"
        assert cap.warnings() == [], cap.warnings()


def test_env_name_follows_env():
    """env_name(new, *legacy) = TÊN biến mà env() sẽ đọc (cho nơi tự đọc biến theo tên, vd Hermes): cùng thứ tự, cùng luật rỗng = chưa đặt,
    cùng một WARNING cho tên cũ; không tên nào có giá trị thì trả tên mới."""
    with _env(), _capture() as cap:
        assert settings.env_name(NEW, OLD, OLD2) == NEW and cap.warnings() == []
    with _env(**{NEW: "", OLD: "", OLD2: "c"}), _capture() as cap:
        assert settings.env_name(NEW, OLD, OLD2) == OLD2
        assert settings.env(NEW, OLD, OLD2) == "c"
        assert cap.warnings() == [f"deprecated env {OLD2} → {NEW}"], cap.warnings()
    with _env(**{NEW: "a", OLD: "b"}), _capture() as cap:
        assert settings.env_name(NEW, OLD) == NEW and cap.warnings() == [f"deprecated env {OLD} ignored ({NEW} set)"], cap.warnings()
    with _env(**{NEW: "a", OLD: "a"}), _capture() as cap:
        assert settings.env_name(NEW, OLD) == NEW and cap.warnings() == [], cap.warnings()


def test_config_path_prefers_new_then_legacy():
    with tempfile.TemporaryDirectory(prefix="cb-settings-") as d, _env():
        tmp = Path(d)
        new, old = tmp / "new.json", tmp / "old.json"
        # không có tệp nào → đường mới, không cảnh báo
        with _capture() as cap:
            assert settings.config_path(new, old) == new
            assert cap.warnings() == [], cap.warnings()
        # chỉ có tệp cũ → trả tệp cũ + đúng một WARNING (gọi lặp vẫn một)
        old.write_text("{}", encoding="utf-8")
        with _capture() as cap:
            assert settings.config_path(new, old) == old
            assert settings.config_path(new, old) == old
            assert cap.warnings() == [f"deprecated file {old} → {new}"], cap.warnings()
        # có cả hai → tệp mới + đúng MỘT WARNING "ignored" nêu hai đường (sửa tệp cũ khi tệp mới đã có là sửa vào chỗ không ai đọc)
        settings.reset_warnings()
        new.write_text("{}", encoding="utf-8")
        with _capture() as cap:
            assert settings.config_path(new, old) == new
            assert settings.config_path(new, old) == new
            assert cap.warnings() == [f"deprecated file {old} ignored ({new} exists)"], cap.warnings()
        # đặt lại sổ → thấy lại dòng; chỉ có tệp mới (không tệp cũ) → im
        settings.reset_warnings()
        with _capture() as cap:
            settings.config_path(new, old)
            assert cap.warnings() == [f"deprecated file {old} ignored ({new} exists)"], cap.warnings()
        old.unlink()
        settings.reset_warnings()
        with _capture() as cap:
            assert settings.config_path(new, old) == new
            assert cap.warnings() == [], cap.warnings()
        # nhiều tệp cũ: mỗi tệp cũ còn tồn tại một dòng; tệp cũ vắng thì im
        old2 = tmp / "older.json"
        old.write_text("{}", encoding="utf-8")
        old2.write_text("{}", encoding="utf-8")
        settings.reset_warnings()
        with _capture() as cap:
            assert settings.config_path(new, old, old2) == new
            assert cap.warnings() == [f"deprecated file {old} ignored ({new} exists)", f"deprecated file {old2} ignored ({new} exists)"], cap.warnings()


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
