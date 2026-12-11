"""core/identity.py: IdentityMap (tệp đối chiếu ID), AliasStore (bí danh số ↔ ID gốc, lưu sqlite), numeric_alias.

Bí danh số đã nằm trong route của nơi đang dùng (config.yaml `chat_id`) nên thuật toán + tiền tố 9 / 7 / 8 không được đổi một bit:
các giá trị dưới đây tính bằng bản `_alias` cũ trong chat_noibo.py trước khi dời.
Chạy: python tests/test_identity.py (container không có pytest; laptop: python -m pytest tests/test_identity.py -q)
"""
import json
import logging
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import settings  # noqa: E402
from core.identity import AliasStore, IdentityMap, normalize_identity, numeric_alias  # noqa: E402


class _Logs(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.warnings = []

    def emit(self, record):
        if record.levelno == logging.WARNING:
            self.warnings.append(record.getMessage())


@contextmanager
def logs():
    settings.reset_warnings()
    h = _Logs()
    logging.getLogger().addHandler(h)
    try:
        yield h
    finally:
        logging.getLogger().removeHandler(h)


def tmp():
    return Path(tempfile.mkdtemp(prefix="identity-test-"))


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


# ------------------------------------------------------------------------------------------------ numeric_alias
def test_numeric_alias_stable():
    # đúng bí danh đã phát hành
    assert numeric_alias("9", "c_nhom_mau_01") == "943978727" "7590000677"
    assert numeric_alias("7", "u_an") == "728482377" "7158463934"
    assert numeric_alias("8", "m1") == "855956011" "6981548225"
    assert numeric_alias("9", "c_trong") == "917835118" "0503247828"


def test_numeric_alias_shape():
    a = numeric_alias("9", "bất kỳ")   # UTF-8: ID có dấu vẫn tất định
    assert a == numeric_alias("9", "bất kỳ") and len(a) == 19 and a.isdigit() and a[0] == "9"
    assert numeric_alias("7", "bất kỳ")[1:] == a[1:], "tiền tố chỉ đổi chữ số đầu, 18 chữ số sau do sha256 quyết định"


# ------------------------------------------------------------------------------------------------ IdentityMap
def test_identity_map_reads_legacy_file():
    d = tmp()
    write(d / "doi-chieu.json", {"nhom": {"z1": "c_a"}, "nguoi": {"u1": "u_b"}})
    with logs() as lg:
        m = IdentityMap(d / "identity-map.json", d / "doi-chieu.json")
        assert m.chat_for_conversation("c_a") == "z1"
        assert m.conversation_for_chat("z1") == "c_a"
        assert m.chat_user_for_account("u_b") == "u1"
        assert m.account_for_chat_user("u1") == "u_b"
        assert m.chat_for_conversation("c_none") is None and m.conversation_for_chat("none") is None
    assert lg.warnings == [f"deprecated file {d / 'doi-chieu.json'} → {d / 'identity-map.json'}"], lg.warnings   # một lần dù tra nhiều lần


def test_identity_map_reads_legacy_file_named_directly():
    # đường tường minh tới tệp tên cũ (vd biến môi trường trỏ thẳng): đọc đúng tệp đó, khoá cũ vẫn hiểu, không cảnh báo tên tệp
    d = tmp()
    write(d / "doi-chieu.json", {"nhom": {"z1": "c_a"}, "nguoi": {"u1": "u_b"}})
    with logs() as lg:
        m = IdentityMap(d / "doi-chieu.json")
        assert m.chat_for_conversation("c_a") == "z1" and m.account_for_chat_user("u1") == "u_b"
    assert not lg.warnings


def test_identity_map_new_file_wins():
    d = tmp()
    write(d / "doi-chieu.json", {"nhom": {"z1": "c_old"}, "nguoi": {"u1": "u_old"}})
    write(d / "identity-map.json", {"groups": {"z1": "c_new"}, "users": {"u1": "u_new"}})
    with logs() as lg:
        m = IdentityMap(d / "identity-map.json", d / "doi-chieu.json")
        assert m.chat_for_conversation("c_new") == "z1" and m.account_for_chat_user("u1") == "u_new"
        assert m.chat_for_conversation("c_old") is None and m.chat_user_for_account("u_old") is None
        assert m.chat_for_conversation("c_new") == "z1"   # đọc lặp: vẫn một dòng
    # tệp tên mới thắng nhưng tệp cũ còn nằm đó → MỘT WARNING "ignored" nêu hai đường (sửa tệp cũ lúc này không ai đọc)
    assert lg.warnings == [f"deprecated file {d / 'doi-chieu.json'} ignored ({d / 'identity-map.json'} exists)"], lg.warnings
    d2 = tmp()   # chỉ có tệp mới: không gì cũ để cảnh báo
    write(d2 / "identity-map.json", {"groups": {"z1": "c_new"}})
    with logs() as lg:
        assert IdentityMap(d2 / "identity-map.json", d2 / "doi-chieu.json").chat_for_conversation("c_new") == "z1"
    assert not lg.warnings, lg.warnings


def test_identity_map_picks_up_new_file_while_running():
    d = tmp()
    write(d / "doi-chieu.json", {"nhom": {"z1": "c_old"}})
    m = IdentityMap(d / "identity-map.json", d / "doi-chieu.json")
    with logs():   # lần đọc tệp tên cũ ghi cảnh báo: bắt lại cho đầu ra gọn
        assert m.chat_for_conversation("c_old") == "z1"
    write(d / "identity-map.json", {"groups": {"z2": "c_new"}})   # người vận hành thêm tệp tên mới lúc trợ lý đang chạy
    with logs() as lg:   # tệp cũ còn nằm cạnh tệp mới → một dòng "ignored"
        assert m.chat_for_conversation("c_new") == "z2" and m.chat_for_conversation("c_old") is None
    assert [w for w in lg.warnings if "ignored" in w] == [f"deprecated file {d / 'doi-chieu.json'} ignored ({d / 'identity-map.json'} exists)"], lg.warnings


def test_identity_map_reload_keeps_last_good_and_clears_on_delete():
    d = tmp()
    f = d / "identity-map.json"
    write(f, {"groups": {"z1": "c_a"}, "users": {"u1": "u_b", "_ghi_chu": "bỏ qua"}})
    m = IdentityMap(f)
    assert m.chat_for_conversation("c_a") == "z1" and m.account_for_chat_user("_ghi_chu") is None, "khoá bắt đầu bằng _ là ghi chú"
    f.write_text("{ không phải json", encoding="utf-8")
    with logs() as lg:
        assert m.chat_for_conversation("c_a") == "z1", "tệp hỏng: giữ bản đã nạp tốt"
        assert m.chat_for_conversation("c_a") == "z1" and len(lg.warnings) == 1, "hỏng một lần: cảnh báo một lần, không lặp theo từng lượt tra"
    write(f, {"groups": {"z9": "c_z"}})
    assert m.chat_for_conversation("c_z") == "z9" and m.chat_for_conversation("c_a") is None
    f.unlink()
    assert m.chat_for_conversation("c_z") is None and m.conversation_for_chat("z9") is None


def test_identity_map_reverse_lookup_keeps_first_entry():
    # Một người hai tài khoản Zalo (cùng ID app): tra ngược phải ra dòng ĐẦU (= ID chuẩn), không phụ thuộc dòng nào ghi sau.
    d = tmp()
    write(d / "identity-map.json", {"groups": {"z1": "c_a", "z2": "c_a"},
                                    "users": {"8000000000000000333": "u_bach", "8000000000000000315": "u_bach"}})
    m = IdentityMap(d / "identity-map.json")
    assert m.chat_user_for_account("u_bach") == "8000000000000000333", "dòng đầu = ID chuẩn"
    assert m.chat_for_conversation("c_a") == "z1"
    assert m.account_for_chat_user("8000000000000000315") == "u_bach", "chiều xuôi vẫn đủ hai dòng"


def test_identity_map_missing_file_is_empty():
    m = IdentityMap(tmp() / "identity-map.json")
    assert m.chat_for_conversation("c") is None and m.conversation_for_chat("z") is None


def test_normalize_identity_new_keys_win_and_notes_survive():
    # quy tắc khoá dùng chung cho bộ đọc (IdentityMap) và công cụ ghi tệp (scripts/chuyen_nhom.py)
    assert normalize_identity({"nhom": {"z": "c"}, "nguoi": {"u": "x"}, "_ghi_chu": "n"}) == {"_ghi_chu": "n", "groups": {"z": "c"}, "users": {"u": "x"}}
    assert normalize_identity({"groups": {"a": "b"}, "nhom": {"z": "c"}})["groups"] == {"a": "b"}, "khoá mới thắng, không trộn với khoá cũ"
    assert normalize_identity({"groups": {}, "nhom": {"z": "c"}})["groups"] == {}, "khoá mới có mặt (kể cả rỗng) thì khoá cũ bị bỏ"
    assert normalize_identity({}) == {"groups": {}, "users": {}}


# ------------------------------------------------------------------------------------------------ AliasStore
def test_alias_store_identity_map_first_then_alias():
    d = tmp()
    write(d / "identity-map.json", {"groups": {"z1": "c_a"}, "users": {"u1": "u_b"}})
    store = AliasStore(d / "ids.db", IdentityMap(d / "identity-map.json"))
    try:
        assert store.chat("c_a") == "z1" and store.conv("z1") == "c_a"
        assert store.user("u_b") == "u1" and store.app_user("u1") == "u_b"
        alias = store.chat("c_new")   # chưa đối chiếu: bí danh số tất định, tra ngược được
        assert alias == numeric_alias("9", "c_new") and store.conv(alias) == "c_new"
        assert store.user("u_new") == numeric_alias("7", "u_new") and store.app_user(numeric_alias("7", "u_new")) == "u_new"
        mid = store.msg("m_1", "c_new")
        assert mid == numeric_alias("8", "m_1") and store.app_msg(mid) == ("m_1", "c_new")
        assert store.conv("no-such") is None and store.app_user("no-such") is None and store.app_msg("no-such") is None
        assert store.conv(mid) is None, "bí danh tin không phải bí danh cuộc trò chuyện"
    finally:
        store.close()


def test_alias_store_persists_across_reopen():
    d = tmp()
    idm = IdentityMap(d / "identity-map.json")
    a = AliasStore(d / "ids.db", idm)
    alias = a.chat("c_persist")
    a.close()
    b = AliasStore(d / "ids.db", idm)
    try:
        assert b.conv(alias) == "c_persist"
    finally:
        b.close()


if __name__ == "__main__":
    failures = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as exc:   # noqa: BLE001 — in đủ để biết ca nào
                failures += 1
                print("FAIL", name, "-", repr(exc))
    print(f"KẾT QUẢ: {'FAIL' if failures else 'OK'} ({failures} ca lỗi)")
    sys.exit(1 if failures else 0)
