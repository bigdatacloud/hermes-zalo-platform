---
name: tha-cam-xuc-zalo-skill
description: >-
  Thả cảm xúc (👍 ❤️ 😆 😮 😭 😡) lên một tin nhắn Zalo thay cho việc gửi một tin chỉ có biểu tượng. Dùng khi nhận tin giao việc / nhờ việc
  cần xác nhận "đã nhận" (👍), tin cảm ơn / khen / tin vui (❤️), câu đùa (😆), tin bất ngờ (😮), tin buồn / sự cố (😭) — kể cả tin giao việc
  tag người khác ở nhóm được phép thả khi im. KHÔNG dùng cho: thay câu trả lời có nội dung (vẫn phải trả lời bằng chữ khi được hỏi), thả
  lên tin của nhóm / chat khác, thả hàng loạt lên nhiều tin cũ, bày tỏ thái độ với một người cụ thể (😡 không nhằm vào ai).
---

# Thả cảm xúc lên tin Zalo

Skill dùng chung của plugin Zalo (`hermes-zalo-platform` ≥ 0.8.0). Thao tác nằm trong plugin; skill này chỉ dạy cách viết. Profile bật
bằng cách gắn thư mục `cam-xuc/` của bộ skill Zalo vào `skills.external_dirs`.

## Cách viết
Viết token trong câu trả lời — plugin thả cảm xúc rồi bỏ token khỏi chữ:
- **Mặc định: `<react:like:<message_id>>`** — `message_id` chép từ dòng `- message_id:` trong khối ngữ cảnh của ĐÚNG tin muốn thả
  (vd `<react:like:7712345678901>`). Luôn ghi id: khi nhiều tin tới dồn trong một lượt, chỉ id mới chắc trúng tin giao việc.
- `<react:like>` (không id) = viết tắt cho tin mở đầu lượt đang trả lời; chỉ dùng khi lượt chỉ có đúng một tin.
- Chỉ thả được lên tin trong CÙNG chat.
- Chỉ có token, không chữ → không gửi tin nào (chỉ thả). Có token + chữ → thả và gửi chữ.

| Tên | Icon | Dùng khi |
|---|---|---|
| `like` | 👍 | nhận việc, đồng ý, đã rõ |
| `heart` | ❤️ | cảm ơn, khen, tin vui, việc tốt |
| `haha` | 😆 | câu đùa, chuyện vui |
| `wow` | 😮 | bất ngờ, con số ấn tượng |
| `cry` | 😭 | tin buồn, sự cố, chia buồn |
| `angry` | 😡 | rất ít dùng — chỉ khi người gửi bày tỏ bức xúc chung, không nhằm vào người trong nhóm |

## Luật
- Một tin chọn MỘT cảm xúc hợp nội dung nhất; tối đa 3 token mỗi câu trả lời, cùng cảm xúc lên cùng tin chỉ tính một lần.
- Tin giao việc cho mình: `<react:like>` thay cho tin "👍" / "Dạ em nhận". Cần báo thêm (hạn, câu hỏi lại) thì viết chữ kèm token.
- Lượt im (tin không gọi mình): chỉ thả được ở nhóm có luật chính sách `react_allowed`; nơi khác token bị bỏ, không lỗi.
- Thả không được mà chắc chắn chưa thả (tin lạ, Zalo từ chối) → plugin tự gửi biểu tượng thành chữ thay thế; không tự gửi lại.

## Cấu hình nơi dùng
- Bảng cảm xúc: `features/reactions.json` của plugin (bản gốc, lõi + workchat đọc) và bản sao `sidecar/cam-xuc.json` cho sidecar — sửa thì sửa CẢ HAI tệp giống hệt nhau (test ghim); cột `dung_khi` = bảng trên.
- Tên khác (`ten_khac` trong bảng, vd `love` → `heart`, `thumbsup` → `like`): plugin quy về tên chuẩn trước khi thả. Tên không có cả ở tên
  chuẩn lẫn `ten_khac` → plugin bỏ token, KHÔNG thả, không chữ dự phòng — nên luôn viết đúng tên ở bảng trên.
- Token là LỆNH gửi đi, không phải xác nhận: kết quả thả không quay về phiên. Không viết câu khẳng định "em đã thả tim / đã like"; bị hỏi
  thì nêu kết quả việc bằng chữ và viết lại token.
- Thả ở lượt im: thêm `"react_allowed": true` vào luật `process_silent` của nhóm trong tệp chính sách tiền-LLM (`ZALO_USER_PRE_LLM_POLICY_FILE`).
- Bản gốc: repo `hermes-zalo-platform`, `skills/cam-xuc/zalo/tha-cam-xuc-zalo-skill/`.
