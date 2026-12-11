"""Bảng cảm xúc của trợ lý — đường tới tệp dữ liệu và cách đọc, dùng chung cho MỌI kênh (chỉ thư viện chuẩn, không import module nào của plugin).

Bảng ``{tên: {"zca": khoá Reactions của zca-js, "chu": emoji / chữ dự phòng, "dung_khi": gợi ý cho SOUL / skill}}`` nằm dưới khoá ``cam_xuc``
của tệp JSON. Hai nơi giữ tệp:

- ``features/reactions.json`` — BẢN GỐC, trung lập kênh: lõi (``core/adapter.py``) và bộ vận chuyển của từng kênh đọc ở đây, không phụ thuộc
  thư mục ``sidecar/`` của kênh nào. Gỡ ``sidecar/`` thì kênh còn lại vẫn thả cảm xúc.
- ``sidecar/cam-xuc.json`` — bản chép nguyên văn cho sidecar Node (``sidecar.js`` đọc cạnh nó; luật không dời tệp của sidecar). Python chỉ
  đọc bản này khi bản gốc KHÔNG có (cây plugin cũ chưa chép ``features/reactions.json``); bản gốc có mà hỏng thì báo lỗi, không lặng lẽ dùng bản chép.
  ``tests/test_channel_adapters.py::test_reaction_table_sources`` canh hai tệp trùng từng byte — sửa bảng thì sửa CẢ HAI.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Union

TABLE_KEY = "cam_xuc"
TABLE_RELPATH = Path("features") / "reactions.json"
SIDECAR_RELPATH = Path("sidecar") / "cam-xuc.json"


def table_path(root: Union[str, Path]) -> Path:
    """Tệp bảng cảm xúc dưới gốc plugin ``root``: bản gốc nếu có, không thì bản chép của sidecar, không có cả hai thì bản gốc (để lỗi nêu đúng tệp cần có)."""
    root = Path(root)
    primary, legacy = root / TABLE_RELPATH, root / SIDECAR_RELPATH
    return legacy if not primary.exists() and legacy.exists() else primary


def read_table(path: Path) -> Dict[str, Any]:
    """Bảng ``{tên: {…}}`` trong tệp ``path``. Tệp thiếu / hỏng → ném ngoại lệ (nơi gọi ghi WARNING và dùng bảng rỗng); khoá ``cam_xuc`` không
    phải dict → bảng rỗng."""
    table = json.loads(Path(path).read_text(encoding="utf-8")).get(TABLE_KEY)
    return table if isinstance(table, dict) else {}
