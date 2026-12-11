---
name: doi-avatar-nhom-skill
description: >-
  Đổi ảnh đại diện (avatar) nhóm Zalo NGAY khi người được phép ra lệnh trong nhóm: "đổi avatar nhóm bằng ảnh này" (gửi kèm ảnh / trích
  ảnh / ảnh vừa gửi), "đổi ảnh đại diện nhóm", "đổi ảnh nhóm", "dùng ảnh avatar chuẩn cho nhóm", "đổi avatar nhóm <tên nhóm khác>" (từ nhóm
  quản trị). Một lệnh = một nhóm = một ảnh; mọi chốt (ai được lệnh, nhóm nào, ảnh nào) nằm trong script. KHÔNG dùng cho: đổi TÊN nhóm,
  đổi ảnh đại diện tài khoản trợ lý / cá nhân, gửi ảnh vào nhóm, đổi ảnh hàng loạt nhiều nhóm, nhóm em không phụ trách, dọn / thêm thành
  viên (don-nhom-zalo-skill), xem danh sách nhóm (danh-sach-nhom-zalo-skill).
---

# Đổi ảnh đại diện nhóm Zalo

Skill dùng chung của plugin Zalo (`hermes-zalo-platform`), bộ `anh-nhom/` — skill HÀNH ĐỘNG, gắn riêng bằng `skills.external_dirs`.
Đường đổi ảnh: phiếu `{op: change_group_avatar}` vào hộp gửi của gateway (chính kết nối Zalo đang chạy) → lõi plugin
`scripts/group-avatar-core.js`. Cần plugin ≥ 0.16.0 và phiên có terminal.
Lệnh: `P=<python của Hermes>; S=<thư mục skill>/scripts/doi_avatar_nhom.py`.

## 🔴 Nhận lệnh là làm ngay — đúng MỘT lệnh
Tin có cụm lệnh (đổi avatar / ảnh đại diện / ảnh nhóm) gửi cho em → chạy NGAY, không hỏi lại, không xin xác nhận:

| Người ra lệnh nói | Lệnh |
|---|---|
| đổi avatar nhóm (này) + ảnh gửi kèm / trích ảnh / ảnh vừa gửi | `$P -I $S --tin <message_id>` |
| dùng ảnh avatar chuẩn (của nhóm này) | `$P -I $S --tin <message_id> --anh-chuan` |
| đổi avatar nhóm <tên / mã nhóm khác> (+ ảnh, hoặc "ảnh chuẩn") | `$P -I $S --tin <message_id> --nhom "<tên hoặc mã>" [--anh-chuan]` |

- `<message_id>` = dòng `- message_id:` của khối "Ngữ cảnh Zalo" của CHÍNH tin lệnh. KHÔNG bịa, KHÔNG dùng mã tin khác.
- Không tự chọn ảnh, không tự tải ảnh, không thả phiếu hộp gửi bằng tay, không gọi script của plugin. Không sửa cấu hình
  (`doi-avatar-nhom.json` cạnh skill, root giữ), không đặt `DOI_AVATAR_CFG`.
- Script tự kiểm: tin có thật trong sổ chat · người gửi được phép ra lệnh ở trợ lý này · tin còn mới · có cụm lệnh · tin chưa dùng · nhóm
  đích là nhóm em phụ trách (nhóm khác chỉ khi ra lệnh ở nhóm quản trị) · ảnh PNG / JPEG từ Zalo. Ghi nhật ký (ai, tin gốc, nhóm, ảnh, kết quả).

## Trả lời (một câu, theo dòng script in)
- `ĐÃ ĐỔI: …` → "Dạ, em đã đổi ảnh đại diện nhóm <tên> ạ."
- `ĐÃ GỬI LỆNH: …` → nói đúng ý đó (Zalo đã nhận, ảnh đọc lại chưa thấy khác).
- `KHÔNG ĐỔI ĐƯỢC: <lý do>` → nói đúng lý do một câu, KHÔNG thử đường khác, KHÔNG chạy lại (vd em không phải trưởng / phó nhóm → "Dạ, em
  chưa có quyền đổi ảnh nhóm này, cần trưởng nhóm nâng em lên phó ạ"; người không được phép → "Dạ, việc đổi ảnh nhóm cần … ra lệnh ạ").
- Chỉ hỏi lại khi script báo chưa rõ nhóm nào (nêu các nhóm nó liệt kê) hoặc chưa có ảnh.

## Cấu hình nơi dùng (`doi-avatar-nhom.json` cạnh skill — mẫu `doi-avatar-nhom.json.mau`)

| Khoá | Ý nghĩa |
|---|---|
| `tro_ly.<profile>.nguoi_duoc_lenh` | {mã Zalo: cách gọi} — người được ra lệnh ở nhóm của trợ lý đó |
| `tro_ly.<profile>.goi_nguoi_duyet` | chữ nêu khi người khác ra lệnh ("anh A hoặc chị B") |
| `tro_ly.<profile>.nhom_quan_tri` | nhóm được ra lệnh đổi ảnh NHÓM KHÁC (`--nhom`) |
| `tro_ly.<profile>.nhom_them` / `nhom_cam` | thêm / bớt nhóm đích ngoài các nhóm route cho trợ lý đó |
| `so_chat` · `route_tu` · `hop_gui` · `goc_media` · `thu_muc_anh` · `so_nhat_ky` | sổ chat plugin · config.yaml gốc (profile_routes) · hộp gửi gateway · vùng media hộp gửi · nơi chép ảnh (dưới `goc_media`) · nhật ký |
| `thu_vien_anh` | thư mục ảnh avatar chuẩn, tên tệp `*__<mã nhóm>.png|jpg` |
| `danh_sach_nhom` | `nhom-quet.json` của giám sát nhóm (tên + tên cũ để tìm nhóm theo tên); thiếu thì dùng tên trong sổ chat |
| `cum_lenh` · `may_chu_anh` · `anh_toi_da_mb` · `tin_toi_da_phut` · `anh_truoc_toi_da_phut` | cụm nhận lệnh · máy chủ ảnh được tải (https) · trần ảnh · tuổi tin lệnh · ảnh gửi ngay trước lệnh |
| `cum_anh_chuan` | tin lệnh có cụm này → dùng ảnh thư viện kể cả khi quên `--anh-chuan` (không lấy nhầm ảnh vừa gửi) |
| `chu` | ghi đè chữ trả lời (khoá như `CHU` trong script) |

Trợ lý của nhóm = trợ lý giữ route nhóm đó (`profile_routes`) — đổi route là quyền đi theo. Thêm trợ lý / nơi dùng = thêm mục `tro_ly` +
gắn bộ `anh-nhom` vào `external_dirs` của profile đó; không sửa lõi. Test: `python3 -I scripts/test_doi_avatar_nhom.py` (gồm cấu hình thứ hai).

Giới hạn: nhóm mà phiên không có terminal (bộ công cụ nhóm hẹp) không chạy được skill — ra lệnh từ nhóm quản trị với `--nhom`. Zalo chỉ
cho trưởng / phó nhóm đổi ảnh (mã 166 / 112).
