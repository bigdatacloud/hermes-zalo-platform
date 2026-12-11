---
name: don-nhom-zalo-skill
description: >-
  Dọn thành viên nhóm Zalo theo yêu cầu từ nhóm được phép yêu cầu (cấu hình, vd nhóm quản trị): lập phiếu GIỮ (người được bảo vệ) /
  CHƯA RÕ (mọi người khác), cùng người yêu cầu quyết từng người, người yêu cầu xác nhận bằng mã, máy xoá đúng danh sách đã chốt rồi báo.
  Dùng khi trong nhóm yêu cầu có người nhờ "dọn nhóm X", "loại người đã nghỉ khỏi nhóm X", "xoá thành viên không phù hợp", ra lệnh "cho X
  ra khỏi nhóm Y" / "xoá X khỏi nhóm" (làm ngay một lệnh), hoặc nhắn "xoá <mã>" / "huỷ <mã>" / trả lời giữ / bỏ cho một phiếu dọn đang mở.
  KHÔNG dùng cho: nhóm khác ngoài nhóm yêu cầu (trả lời "Việc này bộ phận phụ trách yêu cầu ạ."), thêm người / duyệt người vào nhóm, đổi
  trưởng / phó nhóm, chỉ xem danh sách nhóm / người (danh-sach-nhom-zalo-skill).
---

# Dọn thành viên nhóm Zalo

Skill dùng chung của plugin Zalo (`hermes-zalo-platform`) — skill GHI, nằm ở thư mục `ghi/` riêng; profile bật bằng cách gắn thư mục
đó vào `skills.external_dirs`. Cần cả `danh-sach-nhom-zalo-skill` (thư mục `doc/`) và giám sát nhóm của plugin đang chạy.
Lệnh: `P=<python của Hermes>; S=<thư mục skill>/scripts/don_nhom.py`.
Mọi chốt an toàn (ai được yêu cầu / xác nhận, người được bảo vệ, trần mỗi phiếu, chỉ nhóm em là phó, công tắc) nằm TRONG script — em chỉ
gọi lệnh `$P -I $S …`. KHÔNG tự xoá bằng cách khác, KHÔNG gọi thẳng script xoá của plugin, KHÔNG sửa tệp phiếu / cấu hình, KHÔNG đặt
`DON_NHOM_CFG`.

**Không đối chiếu hệ thống ngoài:** script không biết ai còn làm / đã nghỉ. Người được bảo vệ (trưởng / phó nhóm, tài khoản trợ lý, danh
sách bảo vệ) → GIỮ; mọi người khác → CHƯA RÕ; người yêu cầu quyết từng người.

## 🔴 Nhận lệnh là làm ngay
Người trong nhóm yêu cầu nhắn đích danh "cho X ra khỏi nhóm Y" / "xoá X (khỏi nhóm Y)" / "xoá X thôi, Z giữ" → chạy ĐÚNG MỘT lệnh, không
lập phiếu, không hỏi lại, không đòi mã:
`$P -I $S ra-nhom --nhom "<Y>" --nguoi "<X>[, <X2>]"` — chỉ đưa người được lệnh cho RA (người được nói "giữ" thì không đưa vào).
- Tin không nêu tên nhóm → dùng nhóm đang nói tới trong cuộc trò chuyện (phiếu vừa lập / nhóm vừa nhắc). Chỉ hỏi khi thật sự không biết nhóm nào.
- Script tự kiểm (tin mới nhất nhắc tên phải là lệnh cho ra, không có chữ giữ / không / đừng; tên khớp đúng một người; người được bảo vệ;
  em là phó) rồi xoá và TỰ báo kết quả vào nhóm. In "ĐÃ GỬI VÀO NHÓM" → em không nhắn thêm. In "KHÔNG LÀM ĐƯỢC: …" → nói đúng lý do đó
  một câu (vd trùng tên → hỏi họ tên đầy đủ; chưa là phó → nhờ nâng phó; họ nâng xong thì chạy lại đúng lệnh đó).
- "huỷ <mã>" → `$P -I $S huy --ma <mã>`. "giữ X lại" khi chưa có lệnh xoá nào đang chạy → trả lời một câu "Dạ, em giữ X ạ.", không chạy gì.

**Làm gọn (mỗi bước thừa là người dùng chờ thêm 30–60 giây):**
- Chỉ chạy các lệnh dưới đây. KHÔNG mở đọc mã nguồn script, KHÔNG grep thư mục skill, KHÔNG tự viết lệnh / script "làm mới dữ liệu nhóm".
- Nhóm đã có phiếu đang mở → dùng `xem` / `sua` / `chot` trên phiếu đó. CHỈ `lap` khi người yêu cầu nói dọn một nhóm mới hoặc làm lại từ đầu.
- Mỗi yêu cầu chỉ chạy đúng lệnh nó cần rồi trả lời; không chạy thêm lệnh để "kiểm lại".

## Luồng dọn cả nhóm (khi được nhờ "dọn nhóm X", chưa nêu tên người)
1. **Nhận yêu cầu** (chỉ nhóm yêu cầu, tin có tag em + chữ "dọn"): nhận việc một câu, chạy `$P -I $S lap --nhom "<tên nhóm>"`.
   Tên chưa rõ → script báo các nhóm khớp, hỏi lại. Script in phiếu (mã 4 ký tự) ba phần BỎ / CHƯA RÕ / GIỮ, mỗi người một dòng kèm lý
   do; BỎ lúc đầu luôn rỗng. Gửi nguyên phiếu vào nhóm. Phiếu báo "chưa là trưởng / phó" → nhờ trưởng nhóm nâng em lên phó trước; họ báo
   đã nâng → chạy lại `$P -I $S xem --ma <mã>`; còn báo thì nói đúng như vậy.
2. **Làm rõ tiêu chí** — hỏi đúng phần còn mở, ngắn gọn:
   - Nhóm này dành cho ai (bộ phận nào)? Người ngoài (nhà cung cấp, khách) giữ hay bỏ?
   - Từng người CHƯA RÕ là ai (nêu STT + tên) — bỏ hay giữ?
   Người yêu cầu trả lời → `$P -I $S sua --ma <mã> --bo <STT,…> --giu <STT,…>` rồi gửi lại phiếu. Lặp tới khi người yêu cầu đồng ý.
   Phiếu đã chốt vẫn `sua` được ngay (tự mở lại) rồi `chot` lại.
   Người được bảo vệ script không cho bỏ — nói thật một câu.
3. **Chốt**: `$P -I $S chot --ma <mã>`. Script TỰ gửi bản chốt (danh sách + câu "xoá <mã>-<4 ký tự>") vào nhóm.
   In "ĐÃ GỬI VÀO NHÓM" → em KHÔNG gửi lại. In "CHƯA GỬI ĐƯỢC" → gửi nguyên văn phần dưới, không sửa chữ.
4. **Thực hiện** — chỉ khi chính người yêu cầu đã nhắn đúng câu xác nhận: `$P -I $S thuc-hien --ma <mã>`.
   - In "ĐÃ GỬI VÀO NHÓM" → kết quả đã ở trong nhóm, em không nhắn thêm.
   - In "CHƯA XOÁ: …" → nói đúng lý do đó (vd tính năng xoá đang tắt: "Dạ, tính năng xoá chưa được bật, em đã lập xong danh sách ạ.").
   - Lỗi khác → "Dạ, việc này em chưa làm được ạ." và nhờ cấp trên. KHÔNG nói "đã báo" nếu script không in là đã gửi.
5. **Đổi ý**: người trong nhóm nhắn "huỷ <mã>" → `$P -I $S huy --ma <mã>`.
6. Không bao giờ hứa đưa người lại nhóm: Zalo không có hoàn tác (phải mời lại và người đó đồng ý).

## Cấu hình nơi dùng
- `don-nhom.json` cạnh skill — chép từ `don-nhom.json.mau`, đặt ở thư mục cài **root sở hữu, container chỉ đọc** (script chỉ tin
  `$DON_NHOM_CFG` khi tệp đó root sở hữu): công tắc `bat`, mã + tên tài khoản trợ lý, người quản trị, nhóm yêu cầu, danh sách bảo vệ,
  trần mỗi phiếu, hạn xác nhận, đường sổ giám sát / sổ chat / script xoá của plugin / lệnh gửi.
- Plugin Zalo cần `xoa-thanh-vien.json` (khai lệnh `kiem-xoa` của skill này làm bộ kiểm); thiếu = không xoá được.
- Bản gốc: repo `hermes-zalo-platform`, `skills/ghi/zalo/don-nhom-zalo-skill/` · test `scripts/test_don_nhom.py`.

## Đặc thù còn cứng
- Chữ lệnh / chữ ngăn / chữ lễ phép tiếng Việt (`HANH_DONG`, `NGAN`, `LE_PHEP`) nằm trong script.
