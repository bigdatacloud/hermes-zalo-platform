"""Regression tests for features/chat_log.py (tên cũ zalo_chat_log) — capture + classify group messages."""
import _modules
import os
import sys
import sqlite3
import tempfile
import unittest
from pathlib import Path
import _co_lap_so_chat  # noqa: E402,F401 — sổ chat vào thư mục tạm, KHÔNG ghi sổ thật; trước khi nạp mã plugin

PLUGIN_DIR = Path(__file__).resolve().parent.parent  # thư mục plugin (repo hoặc /opt/data/plugins/zalo-user)


def load_module():
    # Ensure standalone import works (module may import plugin siblings)
    sys.path.insert(0, str(PLUGIN_DIR))
    mod = _modules.load("chat_log", "chat_log")
    return mod


class ChatLogTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_module()
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "zalo_chat.db")
        self.log = self.mod.ChatLog(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_schema_created(self):
        c = sqlite3.connect(self.db_path)
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("zalo_messages", tables)
        self.assertIn("zalo_tasks", tables)
        c.close()

    def test_log_message_dedupes(self):
        msg = {"message_id": "123", "chat_id": "g1", "chat_type": "group",
               "sender_id": "s1", "sender_name": "Tú", "text": "máy in lỗi nhiều quá",
               "ts": 1725732000}
        self.assertTrue(self.log.log_message(msg))
        self.assertFalse(self.log.log_message(msg))  # dedupe
        c = sqlite3.connect(self.db_path)
        n = c.execute("SELECT COUNT(*) FROM zalo_messages").fetchone()[0]
        self.assertEqual(n, 1)
        c.close()

    def test_classify_categories(self):
        cases = {
            "máy in hỏng, không chạy": "sự cố",
            "chiều nay họp, nhớ biên bản": "lịch họp",
            "báo tiến độ, hạn chót thứ sáu": "tiến độ",
            "xin báo giá để đặt hàng": "mua sắm",
            "chào cả nhà uống cà phê": "khác",
        }
        for text, expect in cases.items():
            self.assertEqual(self.mod.classify(text), expect, f"fail: {text}")

    def test_task_extraction_creates_task(self):
        msg = {"message_id": "456", "chat_id": "g1", "chat_type": "group",
               "sender_id": "s1", "sender_name": "Anh Long",
               "text": "Anh Tú hoàn thành 40 bàn trước ngày 08/09 nhé, gấp",
               "ts": 1725732000}
        self.log.log_message(msg)
        tasks = self.log.extract_tasks(msg)
        self.assertEqual(len(tasks), 1)
        t = tasks[0]
        self.assertIn("40 bàn", t["noi_dung"])
        self.assertEqual(t["status"], "mở")
        self.assertEqual(t["danh_muc"], "tiến độ")

    def test_no_task_for_smalltalk(self):
        msg = {"message_id": "789", "chat_id": "g1", "chat_type": "group",
               "sender_id": "s1", "sender_name": "Nam",
               "text": "ok anh", "ts": 1725732001}
        self.log.log_message(msg)
        self.assertEqual(self.log.extract_tasks(msg), [])

    def test_purge_keeps_30_days(self):
        import time
        now = int(time.time())
        old = {"message_id": "old1", "chat_id": "g1", "chat_type": "group",
               "sender_id": "s1", "sender_name": "A", "text": "x",
               "ts": now - 40 * 86400}
        new = {"message_id": "new1", "chat_id": "g1", "chat_type": "group",
               "sender_id": "s1", "sender_name": "A", "text": "y", "ts": now}
        self.log.log_message(old)
        self.log.log_message(new)
        removed = self.log.purge_old(days=30)
        self.assertEqual(removed, 1)
        c = sqlite3.connect(self.db_path)
        ids = {r[0] for r in c.execute("SELECT msg_id FROM zalo_messages")}
        self.assertEqual(ids, {"new1"})
        c.close()

    def test_purge_ms_timestamps(self):
        """sidecar ghi ts bằng MILI-GIÂY — purge
        so bằng GIÂY nên không bao giờ xoá. Dọn đúng cả hai đơn vị; tin thiếu ts cũng ghi ms."""
        import time
        now_ms = int(time.time() * 1000)
        rows = [("old_ms", now_ms - 40 * 86400 * 1000), ("new_ms", now_ms - 86400 * 1000),
                ("old_s", now_ms // 1000 - 40 * 86400)]
        for mid, ts in rows:
            self.log.log_message({"message_id": mid, "chat_id": "g1", "chat_type": "group", "text": "x", "ts": ts})
        self.log.log_message({"message_id": "no_ts", "chat_id": "g1", "chat_type": "group", "text": "y"})
        removed = self.log.purge_old(days=30)
        c = sqlite3.connect(self.db_path)
        ids = {r[0] for r in c.execute("SELECT msg_id FROM zalo_messages")}
        ts_no = c.execute("SELECT ts FROM zalo_messages WHERE msg_id='no_ts'").fetchone()[0]
        c.close()
        self.assertEqual(ids, {"new_ms", "no_ts"})
        self.assertEqual(removed, 2)
        self.assertGreater(ts_no, 10 ** 12, "tin thiếu ts phải ghi mili-giây như mọi tin khác")

    def test_existing_ids(self):
        """đo: đối chiếu mã tin Zalo trả lại sau khi nối với log chat (theo lô, không giới hạn số biến SQLite)."""
        for i in range(3):
            self.log.log_message({"message_id": f"m{i}", "chat_id": "g1", "chat_type": "group", "text": "x", "ts": 1})
        self.assertEqual(self.log.existing_ids(["m0", "m2", "zz"] + [f"k{i}" for i in range(1200)]), {"m0", "m2"})
        self.assertEqual(self.log.existing_ids([]), set())

    def test_open_tasks_report(self):
        msg = {"message_id": "t1", "chat_id": "g1", "chat_type": "group",
               "sender_id": "s1", "sender_name": "Anh Long",
               "text": "Anh Tú hoàn thành 40 bàn trước ngày 08/09/2026 nhé",
               "ts": 1725732000}
        self.log.log_message(msg)
        for t in self.log.extract_tasks(msg):
            self.log.save_task(t)
        lines = self.log.report_open_tasks()
        self.assertTrue(any("40 bàn" in l for l in lines))



    def test_dm_capture(self):
        """DM messages (chat_type != group) are also logged."""
        mod = load_module()
        msg = {"message_id": "dm1", "chat_id": "8000000000000000312",
               "chat_type": "direct", "sender_id": "an", "sender_name": "Anh An",
               "text": "kiểm tra tiến độ việc A", "ts": 1725732002}
        self.assertTrue(mod.ChatLog(self.db_path).log_message(msg))
        c = sqlite3.connect(self.db_path)
        row = c.execute("SELECT group_name, text FROM zalo_messages WHERE msg_id='dm1'").fetchone()
        c.close()
        self.assertEqual(row[0], "DM")
        self.assertIn("việc A", row[1])

    # ---- nền tảng của tin (cách A nhóm app dùng CHUNG group_id với nhóm Zalo sinh đôi) --------------------------------
    def _platform_of(self, mid):
        c = sqlite3.connect(self.db_path)
        try:
            return c.execute("SELECT platform FROM zalo_messages WHERE msg_id = ?", (mid,)).fetchone()[0]
        finally:
            c.close()

    def test_platform_stored_default_zalo_user(self):
        base = {"chat_id": "g1", "chat_type": "group", "text": "x", "ts": 1725732000000}
        self.log.log_message({**base, "message_id": "z1"})
        self.log.log_message({**base, "message_id": "w1", "platform": "workchat"})
        self.assertEqual(self._platform_of("z1"), "zalo-user", "tin không mang nền tảng = zalo-user (kênh đầu tiên)")
        self.assertEqual(self._platform_of("w1"), "workchat")
        self.log.log_meta({**base, "message_id": "w1", "platform": "workchat"})
        self.assertNotIn("platform", self.log.meta_of("w1")["du_lieu"], "nền tảng nằm ở cột, không chép vào du_lieu")

    def test_platform_migration_on_existing_db(self):
        """Sổ có từ trước (không cột platform): mở bằng mã mới phải thêm cột, dòng cũ = zalo-user, mở lại không hỏng."""
        path = os.path.join(self.tmp.name, "cu.db")
        c = sqlite3.connect(path)
        c.executescript(
            "CREATE TABLE zalo_messages (msg_id TEXT PRIMARY KEY, group_id TEXT NOT NULL, group_name TEXT, sender_id TEXT, "
            "sender_name TEXT, text TEXT, ts INTEGER NOT NULL, captured_at INTEGER NOT NULL);"
            "INSERT INTO zalo_messages VALUES ('cu1', 'g1', 'Nhóm', 's1', 'A', 'tin cũ', 1725732000000, 1725732000);")
        c.commit()
        c.close()
        log = self.mod.ChatLog(path)
        log2 = self.mod.ChatLog(path)   # hai sổ cùng một tệp (hai kênh / hai tiến trình): lần mở sau không thêm cột lần nữa
        log2.log_message({"message_id": "w2", "chat_id": "g1", "chat_type": "group", "text": "y", "ts": 1725732000001, "platform": "workchat"})
        c = sqlite3.connect(path)
        rows = dict(c.execute("SELECT msg_id, platform FROM zalo_messages").fetchall())
        cols = [r[1] for r in c.execute("PRAGMA table_info(zalo_messages)")]
        c.close()
        self.assertEqual(rows, {"cu1": "zalo-user", "w2": "workchat"})
        self.assertEqual(cols[-1], "platform")
        fresh = [r[1] for r in sqlite3.connect(self.db_path).execute("PRAGMA table_info(zalo_messages)")]
        self.assertEqual(fresh, cols, "sổ mới và sổ đã nâng cùng thứ tự cột")
        self.assertTrue(log.log_message({"message_id": "z3", "chat_id": "g1", "chat_type": "group", "text": "z", "ts": 1}))

    def test_recovery_candidates_filter_by_platform(self):
        base = {"chat_id": "g1", "chat_type": "group", "text": "x"}
        for mid, plat, ts in (("z1", None, 1000), ("w1", "workchat", 2000), ("z2", "zalo-user", 3000)):
            m = {**base, "message_id": mid, "ts": ts, **({"platform": plat} if plat else {})}
            self.log.log_message(m)
            self.log.log_meta(m)
        ids = lambda **kw: [r["msg_id"] for r in self.log.recovery_candidates("g1", 0, 10_000, **kw)]
        self.assertEqual(ids(), ["z1", "w1", "z2"], "không nêu nền tảng: mọi tin của nhóm (người đọc cũ)")
        self.assertEqual(ids(platform="zalo-user"), ["z1", "z2"])
        self.assertEqual(ids(platform="workchat"), ["w1"])
        self.assertEqual(self.log.recovery_candidates("g1", 0, 10_000, platform="workchat")[0]["platform"], "workchat")


if __name__ == "__main__":
    unittest.main()
