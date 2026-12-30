# Nhật ký thay đổi

Đánh số theo [Semantic Versioning](https://semver.org/lang/vi/).

## Chưa phát hành

- Chặn gửi theo cuộc trò chuyện và nền tảng (`outbound-deny.json`, `CHAT_OUTBOUND_DENY_FILE`): cuộc trò chuyện khai trong danh sách không nhận chữ, tệp, cảm xúc, đang gõ từ trợ lý trên nền tảng đó (trợ lý vẫn đọc tin). Kênh workchat chặn ở adapter và bộ vận chuyển; `gui_zalo.py` bỏ nền tảng bị chặn của nhóm sinh đôi. Tệp đọc lại khi đổi, không cần khởi động lại.
- Tương thích Hermes 1.0: nhận câu báo đổi mô hình dự phòng theo chữ mới, khoá kênh Zalo Bot ở mô-đun mới.
- Hermes ≥ 1.0 kiểm chặt tin đến: bỏ `metadata` riêng của plugin (cả tin bị từ chối `invalid_params`), khai quyền truy cập do danh sách cho phép của
  plugin quyết (`permission_denied`), mang chính sách im lặng / trích tin theo mã tin để lượt chạy trong kho phiên bền vẫn giữ đúng.
- Hermes ≥ 1.0 tạm dừng cuộc chat khi tiến trình chết giữa lượt: plugin tự mở lại (không chạy lại lượt mất), nhắn người hỏi gửi lại và báo
  người quản trị (`<PREFIX>_ALERT_CHAT`, mặc định `<PREFIX>_HOME_CHANNEL`). Tin bị Hermes từ chối cũng báo quản trị.
- Câu báo lỗi lượt theo chữ mới của Hermes ≥ 1.0 được đổi sang tiếng Việt.
- Zalo cá nhân: phiên đăng nhập hết hiệu lực khi đang nối lại («Đăng nhập thất bại», mất tệp đăng nhập) không còn chỉ là cảnh báo mỗi
  phút. Sidecar phát sự kiện `login_failed` một lần mỗi đợt hỏng và thử lại thưa hơn (`ZALO_USER_LOGIN_RETRY_MS`, mặc định 120 giây);
  trạng thái nền tảng chuyển `fatal` / `auth_failed`. Vòng nối lại vẫn chạy nên tệp đăng nhập mới ghi vào đúng chỗ được nhận ở lần thử
  sau, không phải khởi động lại. Lúc khởi động, cookie hỏng cũng báo `auth_failed` mà vẫn thử lại.
- Zalo cá nhân: bật `ZALO_USER_QR_LOGIN` (hoặc `qr_login`) khi chưa có tệp đăng nhập thì nền tảng vẫn được nạp, để đăng nhập QR lần đầu
  chạy được (trước đây Hermes bỏ qua nền tảng vì kiểm kết nối chỉ nhìn tệp đăng nhập).

## 0.17.0

Bản công khai đầu tiên.

- Kênh Zalo cá nhân (`zalo-user`), Zalo Bot chính thức (`zalo`), ứng dụng chat tự dựng (`workchat`).
- Mặc định đóng: chỉ trả lời nhóm / chat riêng đã cho phép.
- Từ chối gửi tệp trông giống bí mật hoặc cơ sở dữ liệu.
