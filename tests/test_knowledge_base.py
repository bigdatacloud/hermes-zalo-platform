"""Tests for features/knowledge_base.py (tên cũ zalo_knowledge) — knowledge base in zalo_chat.db."""
import _modules
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent  # thư mục plugin (repo hoặc /opt/data/plugins/zalo-user)


def load_module():
    sys.path.insert(0, str(PLUGIN_DIR))
    mod = _modules.load("knowledge", "knowledge_base")
    return mod


class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_module()
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "zalo_chat.db")
        self.kb = self.mod.KnowledgeBase(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_schema_created(self):
        c = sqlite3.connect(self.db_path)
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("zalo_knowledge", tables)
        c.close()

    def test_add_and_lookup_exact(self):
        kid = self.kb.add(
            loai="nhân vật", ten="Anh Long",
            bieu_dien=["anh long", "Long", "Nguyễn Văn Long"],
            mo_ta="Quản lý khu B, chủ trì họp tuần",
            nguon="người vận hành",
        )
        self.assertTrue(kid.startswith("KB-"))
        hit = self.kb.lookup("Nguyễn Văn Long")
        self.assertIsNotNone(hit)
        self.assertEqual(hit["loai"], "nhân vật")
        self.assertEqual(hit["mo_ta"], "Quản lý khu B, chủ trì họp tuần")

    def test_lookup_case_insensitive_alias(self):
        self.kb.add(loai="khách hàng", ten="ABC MẪU ĐÔI",
                    bieu_dien=["abc mẫu", "mẫu đôi", "ABC"],
                    mo_ta="Khách mẫu", nguon="tin nhóm")
        hit = self.kb.lookup("abc mẫu đôi")
        self.assertIsNotNone(hit)
        self.assertEqual(hit["ten"], "ABC MẪU ĐÔI")

    def test_lookup_miss_returns_none(self):
        self.assertIsNone(self.kb.lookup("người ngoài hành tinh"))

    def test_update_existing(self):
        kid = self.kb.add(loai="mã hàng", ten="Mẫu", mo_ta="Bàn", nguon="tin nhóm")
        self.kb.update(kid, mo_ta="Bàn Mẫu — đơn thử, 40 cái còn dở")
        hit = self.kb.lookup("Mẫu")
        self.assertIn("đơn thử", hit["mo_ta"])
        self.assertEqual(hit["cap_nhat_lan"], 1)

    def test_list_by_type(self):
        self.kb.add(loai="nhân vật", ten="A", mo_ta="x", nguon="t")
        self.kb.add(loai="khách hàng", ten="B", mo_ta="y", nguon="t")
        people = self.kb.list_by_type("nhân vật")
        self.assertEqual([p["ten"] for p in people], ["A"])

    def test_needs_review_flow(self):
        kid = self.kb.add(loai="thuật ngữ", ten="TF", mo_ta="", nguon="tin nhóm",
                          trang_thai="cần xác nhận")
        hit = self.kb.lookup("TF")
        self.assertEqual(hit["trang_thai"], "cần xác nhận")


if __name__ == "__main__":
    unittest.main()
