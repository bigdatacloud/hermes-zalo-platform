---
name: danh-sach-nhom-zalo-skill
description: >-
  Liệt kê các nhóm Zalo mà tài khoản trợ lý đang ở: tên nhóm, số người, đã có trợ lý trả lời hay chưa gắn, nhóm nào đang được giám sát,
  tài khoản là trưởng / phó nhóm; và DANH SÁCH NGƯỜI trong từng nhóm kèm vai trò (trưởng / phó). Dùng khi có người hỏi "em đang ở những
  nhóm Zalo nào", "liệt kê đầy đủ các nhóm", "có nhóm X không", "nhóm về việc Y tên gì, bao nhiêu người", "nhóm nào chưa có
  trợ lý", "nhóm X có những ai", "ai là trưởng / phó nhóm X", "danh sách thành viên các nhóm", "xuất Excel danh sách nhóm". Chỉ đọc kết
  quả quét của plugin Zalo (quét định kỳ), không mở kết nối Zalo. KHÔNG dùng cho: gắn trợ lý vào nhóm (việc của cấp trên), thêm / xoá /
  duyệt người (xoá người: don-nhom-zalo-skill), đọc nội dung tin của nhóm, tra thông tin cá nhân (SĐT, hồ sơ) của thành viên.
---

# Danh sách nhóm Zalo

Skill dùng chung của plugin Zalo (`hermes-zalo-platform`). Profile bật bằng cách gắn thư mục `doc/` của bộ skill Zalo vào
`skills.external_dirs`.

## Cách làm
1. Chạy (terminal): `$PY -I <thư mục skill>/scripts/danh_sach_nhom.py` (`$PY` = python của Hermes, vd `/opt/hermes/.venv/bin/python3`).
   - Hỏi một nhóm cụ thể → thêm `--tim "<chữ trong tên>"` (không phân biệt dấu, hoa / thường).
   - Hỏi người trong nhóm → thêm `--thanh-vien` (một nhóm: kèm `--tim "<tên nhóm>"`; không `--tim` = mọi nhóm, rất dài). Trưởng / phó
     đứng đầu, ghi vai trò trong ngoặc.
   - Cần tệp Excel → `--excel <thư mục outbox của profile>/nhom-zalo-<ddmmyyyy>.xlsx` rồi gửi đúng tệp đó. MỘT sheet, cột Vai trò có bộ
     lọc. KHÔNG tự dựng Excel / chia sheet riêng.
2. Gửi lại đúng danh sách script in ra — không bỏ dòng, không thêm nhóm script không in. Danh sách dài thì gửi đủ; có thể gom theo chủ đề
   nhưng giữ đủ tên và số người.
3. Script in `CHƯA CÓ DỮ LIỆU` (mã 2) → trả lời một câu "Danh sách nhóm đang được cập nhật, em gửi lại sau ạ." và nhờ cấp trên.

## Luật
- **Danh sách người là thông tin cá nhân:** chỉ trả ở nơi SOUL / cấu hình của profile cho phép (vd nhóm quản trị, tin riêng của người quản
  trị). Nơi khác: "Phần này em chỉ gửi cho bộ phận phụ trách ạ." Không in mã Zalo của người.
- Không nêu tên trợ lý / profile / mã nhóm / đường dẫn tệp với người đọc; chỉ "có trợ lý" / "chưa gắn".
- Nhóm riêng tư đã bị script bỏ theo cấu hình — không tự kể thêm từ trí nhớ.
- Số liệu là của lần quét gần nhất; nhóm vừa tạo / vừa vào có thể chưa có.

## Cấu hình nơi dùng
- `$ZALO_GIAM_SAT_FILE` (mặc định `/opt/data/plugins/zalo-user/giam-sat.json`) → thư mục kết quả quét, nhóm loại trừ, số người tối thiểu.
- `$HERMES_ROOT_CONFIG` (mặc định `/opt/data/config.yaml`) → route nhóm → trợ lý.
- `$ZALO_TEN_TAI_KHOAN` → tên hiển thị tài khoản trong tiêu đề / cột Excel (mặc định "trợ lý").
- `$KHUON_EXCEL_DIR` (thư mục `khuon_excel.py`), `$KHUON_EXCEL_PROFILE` (hồ sơ thương hiệu, tuỳ chọn) → khuôn Excel gọn dùng chung.
- Bản gốc: repo `hermes-zalo-platform`, `skills/doc/zalo/danh-sach-nhom-zalo-skill/` · test `scripts/test_danh_sach_nhom.py`.
