"""Tin nhóm CHƯA được trợ lý xử lý xong — báo cáo CHỈ ĐỌC, cùng bộ phân loại với lượt quét xử lý bù của adapter (features/reply_recovery.py).

Mở sổ chat (zalo_chat.db) và sổ phiên Hermes (state.db) ở chế độ CHỈ ĐỌC (mode=ro): không tạo bảng, không đổi journal, không ghi gì.
In MÃ tin + trạng thái + số đếm, KHÔNG in nội dung tin.

Ứng viên: sổ chat có bảng zalo_message_meta → đúng luật của adapter (tin mã số mà chính sách đã quyết gọi mô
hình, hoặc chưa từng quyết). Sổ chưa có bảng đó → ƯỚC LƯỢNG: tin có chữ không phải chỉ một đường dẫn / một khối JSON (ảnh trần).

  docker exec -u 10000 hermes /opt/hermes/.venv/bin/python3 /opt/data/plugins/zalo-user/scripts/tin_chua_xu_ly.py \\
      --chat-db /opt/data/profiles/tro-ly-chinh/workspace/zalo_chat.db --state-db /opt/data/profiles/tro-ly-bon/state.db \\
      --nhom 8000000000000000301 --nhom 8000000000000000302 --gio 72 [--cong-cu-ghi kho_ghi_] [--json]
"""
import argparse
import collections
import json
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from features import reply_recovery as xlb  # noqa: E402


def _ro(duong: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{duong}?mode=ro", uri=True, timeout=5)


def ung_vien(chat: sqlite3.Connection, nhom: str, tu_ms: int, den_ms: int):
    co_meta = chat.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'zalo_message_meta'").fetchone() is not None
    if co_meta:
        rows = chat.execute(
            "SELECT m.msg_id, m.ts, x.goi_llm, x.co_chu, x.bu_lan FROM zalo_messages m JOIN zalo_message_meta x ON x.msg_id = m.msg_id "
            "WHERE m.group_id = ? AND m.ts BETWEEN ? AND ? AND (x.goi_llm = 1 OR x.goi_llm IS NULL) ORDER BY m.ts",
            (nhom, tu_ms, den_ms)).fetchall()
        return True, [{"msg_id": r[0], "ts": r[1], "bu_lan": r[4]} for r in rows if str(r[0]).isdigit()]
    out = []
    for mid, ts, text in chat.execute("SELECT msg_id, ts, text FROM zalo_messages WHERE group_id = ? AND ts BETWEEN ? AND ? ORDER BY ts",
                                      (nhom, tu_ms, den_ms)):
        t = (text or "").strip()
        if t and not ((t.startswith("http") and len(t.split()) == 1) or (t.startswith("{") and t.endswith("}"))):
            out.append({"msg_id": mid, "ts": ts, "bu_lan": 0})
    return False, out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--chat-db", required=True)
    ap.add_argument("--state-db", required=True)
    ap.add_argument("--nhom", action="append", required=True)
    ap.add_argument("--gio", type=float, default=24.0, help="xét tin trong N giờ qua (mặc định 24)")
    ap.add_argument("--cho-phut", type=float, default=10.0, help="tin mới hơn chừng này chưa xét (mặc định 10)")
    ap.add_argument("--cong-cu-ghi", action="append", default=[], help="chuỗi con tên công cụ ghi (lặp được)")
    ap.add_argument("--mui-gio", default="", help='múi giờ hiển thị giờ gửi, vd "+07:00" (mặc định giờ máy)')
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    now = time.time()
    mui = xlb.parse_config({"version": 1, "mode": "dry_run", "groups": {}, "utc_offset": a.mui_gio}).utc_offset if a.mui_gio else None
    chat, state = _ro(a.chat_db), _ro(a.state_db)
    bao = {}
    for nhom in a.nhom:
        co_meta, ds = ung_vien(chat, nhom, int((now - a.gio * 3600) * 1000), int((now - a.cho_phut * 60) * 1000))
        dem, chua = collections.Counter(), []
        for d in ds:
            kq = xlb.classify(state, nhom, d["msg_id"], now, a.cho_phut * 60, a.cong_cu_ghi, sent_ms=d["ts"])
            dem[kq.state + ("+ghi" if kq.wrote else "")] += 1
            if kq.state != "xong":
                chua.append({"msg_id": d["msg_id"], "gui_luc": (datetime.fromtimestamp(int(d["ts"]) / 1000, tz=mui) if mui else
                                                         datetime.fromtimestamp(int(d["ts"]) / 1000)).strftime("%d/%m %H:%M"),
                             "trang_thai": kq.state, "da_goi_ghi": kq.wrote, "bu_lan": d["bu_lan"]})
        bao[nhom] = {"co_meta": co_meta, "xet": len(ds), "dem": dict(dem), "chua_xong": chua}
    if a.json:
        print(json.dumps(bao, ensure_ascii=False, indent=1))
    else:
        for nhom, b in bao.items():
            nguon = "meta" if b["co_meta"] else "ƯỚC LƯỢNG (sổ chưa có zalo_message_meta)"
            print(f"nhóm {nhom}: xét {b['xet']} tin ({nguon}) · {b['dem']}")
            for x in b["chua_xong"]:
                print(f"  {x['msg_id']} {x['gui_luc']} {x['trang_thai']}{' +đã gọi công cụ ghi' if x['da_goi_ghi'] else ''}"
                      f"{' · đã phát lại ' + str(x['bu_lan']) + ' lần' if x['bu_lan'] else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
