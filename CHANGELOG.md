# Nhật ký thay đổi

Đánh số theo [Semantic Versioning](https://semver.org/lang/vi/).

## Chưa phát hành

- Tương thích Hermes 1.0: nhận câu báo đổi mô hình dự phòng theo chữ mới, khoá kênh Zalo Bot ở mô-đun mới.
- Hermes ≥ 1.0 kiểm chặt tin đến: bỏ `metadata` riêng của plugin (cả tin bị từ chối `invalid_params`), khai quyền truy cập do danh sách cho phép của
  plugin quyết (`permission_denied`), mang chính sách im lặng / trích tin theo mã tin để lượt chạy trong kho phiên bền vẫn giữ đúng.
- Hermes ≥ 1.0 tạm dừng cuộc chat khi tiến trình chết giữa lượt: plugin tự mở lại (không chạy lại lượt mất), nhắn người hỏi gửi lại và báo
  người quản trị (`<PREFIX>_ALERT_CHAT`, mặc định `<PREFIX>_HOME_CHANNEL`). Tin bị Hermes từ chối cũng báo quản trị.
- Câu báo lỗi lượt theo chữ mới của Hermes ≥ 1.0 được đổi sang tiếng Việt.

## 0.17.0

Bản công khai đầu tiên.

- Kênh Zalo cá nhân (`zalo-user`), Zalo Bot chính thức (`zalo`), ứng dụng chat tự dựng (`workchat`).
- Mặc định đóng: chỉ trả lời nhóm / chat riêng đã cho phép.
- Từ chối gửi tệp trông giống bí mật hoặc cơ sở dữ liệu.
