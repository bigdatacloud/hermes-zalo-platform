# Hermes Zalo Platform

**Tiếng Việt** · [English](README.en.md)

Plugin nối trợ lý [Hermes Agent](https://github.com/NousResearch/hermes-agent) với **Zalo**. Một gói, ba kênh tách biệt:

| Kênh | Khoá nền tảng Hermes | Cách kết nối | Mặc định |
|---|---|---|---|
| Tài khoản Zalo cá nhân | `zalo-user` | [`zca-js`](https://github.com/RFS-ADRENO/zca-js) chạy trong tiến trình Node.js phụ | bật khi tài khoản đã đăng nhập |
| Zalo Bot chính thức | `zalo` | Bot HTTP API | tắt (`ZALO_BOT_ENABLED=true` để bật) |
| Ứng dụng chat tự dựng | `workchat` | HTTP / WebSocket, dùng máy chủ của bạn | tắt (cần `WORKCHAT_URL` + `WORKCHAT_TOKEN`) |

> [!WARNING]
> **Kênh tài khoản cá nhân không chính thức.** `zca-js` giả lập Zalo Web; Zalo không hỗ trợ cách dùng này. Nó có thể vi phạm điều khoản
> của Zalo, và Zalo có thể hạn chế hoặc **khoá vĩnh viễn tài khoản bất cứ lúc nào**. Chỉ dùng tài khoản phụ mà bạn chấp nhận mất, giữ
> lượng tin ở mức của người thật, và báo cho mọi người trong nhóm biết có trợ lý đọc tin. Dự án không liên quan đến Zalo / VNG. Cần kênh
> chính thức thì dùng Zalo Bot.

## Plugin làm được gì

- Nhận và trả lời tin nhóm, tin riêng: chữ có định dạng, ảnh, tệp, video, tin thoại, tag tên, trích dẫn, cảm xúc, báo "đang soạn tin".
- **Mặc định đóng:** nhóm chỉ được trả lời khi có trong `profile_routes` của Hermes; chat riêng cần có route *và* có trong
  `ZALO_USER_ALLOWED_DIRECT_CHATS`.
- Luật lọc trước mô hình: quyết định bỏ qua, xử lý im lặng hay trả lời từng tin trước khi gọi mô hình.
- Bộ công cụ riêng cho từng nhóm, chặn tệp theo nhóm, ngữ cảnh chung cả nhóm, tự nối lại và lấy bù tin bị lỡ.
- Tuỳ chọn, chỉ chạy khi bạn tạo tệp cấu hình: giám sát nhóm, gộp ảnh với chữ, trả lời bù sau khi mô hình hỏng, lưu ảnh / tệp, gom loạt ảnh.

Chi tiết từng tính năng: [docs/REFERENCE.md](docs/REFERENCE.md). Kênh Zalo Bot: [docs/BOT-TRANSPORT.md](docs/BOT-TRANSPORT.md)
(hai tài liệu này viết bằng tiếng Anh).

## Yêu cầu

- Hermes Agent 0.22.x (bản dùng để phát triển; một số tính năng đọc phần bên trong của Hermes).
- Node.js 20 trở lên và npm, trên máy / container chạy gateway Hermes.
- Python 3.11 trở lên (Python của Hermes). `aiohttp` và `PyYAML` đã có sẵn trong Hermes.

## Cài đặt

```bash
git clone https://github.com/bigdatacloud/hermes-zalo-platform.git "$HERMES_HOME/plugins/zalo-user"
cd "$HERMES_HOME/plugins/zalo-user"
npm ci --omit=dev --ignore-scripts
node scripts/patch-zca-bigint.js   # bắt buộc: giữ đúng ID Zalo 19 chữ số
```

Chạy `npm ci` không kèm `--ignore-scripts` thì bước vá tự chạy. Bản vá từ chối sửa phiên bản `zca-js` lạ.

### 1. Đăng nhập

Bật plugin trong `$HERMES_HOME/config.yaml`:

```yaml
plugins:
  enabled: [zalo-user-platform]
```

Thêm `ZALO_USER_QR_LOGIN=true` vào `$HERMES_HOME/.env` rồi khởi động lại gateway. Dùng ứng dụng Zalo quét `qr.png` (nằm trong thư mục plugin)
trong khoảng 180 giây, xong thì bỏ dòng đó đi. Phiên đăng nhập lưu ở `credentials.json` (quyền 0600): **có tệp đó là vào được tài khoản** —
không đưa lên git, không chia sẻ.

Mỗi tài khoản chỉ chạy ở một nơi: không dùng cùng tài khoản cho gateway hay bot thứ hai, Zalo sẽ ngắt kết nối cũ.

### 2. Lấy ID nhóm và ID người

Liệt kê các nhóm tài khoản đang ở (chỉ đọc, không mở thêm kết nối nhận tin):

```bash
cd "$HERMES_HOME/plugins/zalo-user/sidecar"
node ../scripts/quet_nhom_mot_lan.js
```

`id` là ID nhóm, `ten` là tên nhóm. Với **chat riêng**, ID chat là ID Zalo của người kia: liệt kê thành viên một nhóm chung rồi lấy `uid`
của người đó:

```bash
node ../scripts/thanh_vien_nhom.js "$PWD" 1000000000000000001
```

### 3. Cho phép nhóm / người

Trong `$HERMES_HOME/config.yaml`:

```yaml
gateway:
  profile_routes:
    - {platform: zalo-user, chat_id: "1000000000000000001", profile: default}   # một nhóm
    - {platform: zalo-user, chat_id: "1000000000000000002", profile: default}   # một chat riêng
```

Trong `$HERMES_HOME/.env`:

```bash
ZALO_USER_ALLOWED_USERS=1000000000000000002         # ai được nói chuyện với trợ lý
ZALO_USER_ALLOWED_DIRECT_CHATS=1000000000000000002  # chat riêng được trả lời (mặc định đóng)
ZALO_USER_ALLOWED_UPLOAD_DIRS=/opt/data/outbox      # chỉ gửi được tệp trong thư mục này (nên đặt)
```

Nên để ID trong dấu nháy ở YAML. Khởi động lại gateway là dùng được.

## Cấu hình

| Biến | Ý nghĩa |
|---|---|
| `ZALO_USER_ALLOWED_USERS` / `ZALO_USER_ALLOW_ALL_USERS` | Ai được nói chuyện với trợ lý |
| `ZALO_USER_ALLOWED_DIRECT_CHATS` | Chat riêng nào được trả lời |
| `ZALO_USER_ALLOWED_UPLOAD_DIRS` | Thư mục có tệp được phép gửi. Mặc định là cả thư mục dữ liệu Hermes, trừ tệp trông giống bí mật hoặc cơ sở dữ liệu — nên đặt hẹp lại |
| `ZALO_USER_PRE_LLM_POLICY_FILE` | Luật lọc tin; bắt đầu từ `examples/pre-llm-policy.directed-only.json` (chỉ trả lời khi được gọi) |
| `ZALO_USER_GROUP_CONTEXT` | `shared` (cả nhóm chung một cuộc trò chuyện, mặc định) hoặc `per_user` |
| `ZALO_USER_HOME_CHANNEL` | Chat mặc định nhận tin theo lịch |
| `ZALO_CHAT_LOG_DB` | Sổ tin nhắn (SQLite) trên máy |
| `ZALO_CHAT_LOG_RETENTION_DAYS` | Số ngày giữ tin; mặc định tắt (giữ mãi) |

Danh sách đầy đủ ở [docs/REFERENCE.md](docs/REFERENCE.md). Tệp cấu hình mẫu có đuôi `.mau`; mọi ID trong đó là ID giả.

## Dữ liệu và quyền riêng tư

Tin của các nhóm có route được ghi vào SQLite trên máy, kể cả tin mà luật lọc sau đó bỏ qua. Nếu bật giám sát nhóm, plugin ghi cả nhóm mà trợ
lý không trả lời. Dữ liệu chỉ ra khỏi máy qua nhà cung cấp mô hình bạn đã cấu hình trong Hermes và đường lưu ảnh / tệp (nếu bật). Bạn chịu
trách nhiệm xin đồng ý và tuân thủ luật bảo vệ dữ liệu cá nhân áp dụng cho mình.

## Các lệnh tác động tới dữ liệu của người khác

Không lệnh nào tự chạy. Các chốt dưới đây chặn mô hình làm nhầm, không chặn được kẻ cố ý: ai chạy được lệnh trong container gateway — **kể cả
trợ lý có công cụ terminal** — đều đọc được phiên Zalo và vượt qua được. Đừng cấp terminal cho trợ lý mà người lạ nói chuyện được.

| Lệnh | Tác dụng | Chốt |
|---|---|---|
| `scripts/xoa_thanh_vien_mot_lan.js` | Xoá thành viên nhóm | Tắt nếu không có `xoa-thanh-vien.json`; chỉ nhận mã phiếu rồi hỏi lệnh kiểm của bạn để lấy danh sách; tối đa 30 người mỗi lần; không đụng trưởng / phó nhóm và chính nó; gặp lỗi là dừng |
| `tools/thu-hoi-tin/thu_hoi_tin.py`, `scripts/thu_hoi_mot_lan.js` | Thu hồi tin của chính tài khoản | Chỉ tin có trong sổ gửi, tối đa 50 tin mỗi lần, có hạn tuổi tin. Chạy thiếu mã duyệt thì **chỉ ghi cảnh báo, không bị chặn** |
| `scripts/tha_cam_xuc_mot_lan.js` | Thả cảm xúc | Tối đa 60 lượt mỗi lần, chỉ cảm xúc có trong bảng |
| `tools/gui-zalo/gui_zalo.py` | Gửi một tin | Chỉ tới chat có route của profile đang chạy; chốt chặn theo nhóm vẫn áp dụng |
| Thư mục chờ gửi (`<HERMES_HOME>/outbox/zalo-send`) | Gửi tin, gửi tệp, đổi ảnh nhóm | Chỉ chat có route và tệp trong thư mục cho phép; **ai ghi được vào thư mục này là gửi được** |
| `skills/ghi/…/don_nhom.py` | Skill dọn thành viên | Mặc định tắt (`"bat": false`); cấu hình phải do root sở hữu; cần mã xác nhận |

## Gỡ lỗi

| Hiện tượng | Nguyên nhân và cách xử lý |
|---|---|
| Không thấy `qr.png` | Thiếu `ZALO_USER_QR_LOGIN=true`, hoặc còn `credentials.json` cũ (chỉ tạo QR khi chưa có tệp này) |
| Mã QR hết hạn | Khởi động lại gateway để có mã mới |
| Trợ lý im trong nhóm | Nhóm chưa có trong `profile_routes` hoặc luật lọc bỏ qua tin đó. Đặt mức log DEBUG sẽ thấy dòng `dropping unrouted group chat` |
| Trợ lý im trong chat riêng | Cần đủ cả route, `ZALO_USER_ALLOWED_DIRECT_CHATS`, và người đó có trong `ZALO_USER_ALLOWED_USERS` |
| `AUTH FAILURE — session expired/kicked` | Dời `credentials.json` đi nơi khác, đặt `ZALO_USER_QR_LOGIN=true`, khởi động lại rồi quét mã mới |
| `duplicate connection` | Phiên khác đang giành tài khoản (Zalo Web / PC, gateway thứ hai). Đóng phiên đó rồi khởi động lại, không cần quét QR |
| `Cannot find module 'zca-js'` | Chạy lại các lệnh cài đặt trong thư mục plugin |
| ID bị sai mấy số cuối | Chạy `node scripts/patch-zca-bigint.js` rồi khởi động lại |

Tệp `status.json` trong thư mục plugin cho biết đường nhận tin có đang hoạt động không.

## Nâng cấp

Đọc [CHANGELOG.md](CHANGELOG.md) và sao lưu `credentials.json` cùng các tệp cấu hình của bạn trước (git bỏ qua các tệp này nên `git pull`
không ghi đè).

```bash
cd "$HERMES_HOME/plugins/zalo-user"
git pull --ff-only
npm ci --omit=dev --ignore-scripts
node scripts/patch-zca-bigint.js
```

Khởi động lại gateway.

## Gỡ bỏ

1. Bỏ `zalo-user-platform` khỏi `plugins.enabled`, bỏ các dòng của plugin trong `profile_routes`, rồi khởi động lại gateway.
2. Trong ứng dụng Zalo, đăng xuất tài khoản khỏi thiết bị đó.
3. Xoá thư mục `$HERMES_HOME/plugins/zalo-user`, và sổ tin nhắn (`ZALO_CHAT_LOG_DB`) nếu không cần nữa.

## Giới hạn

- Chỉ Zalo cá nhân và Zalo Bot. **Không** hỗ trợ Official Account (OA), xem [docs/OA-MCP-NOTES.md](docs/OA-MCP-NOTES.md).
- Zalo không cho sửa tin đã gửi nên câu trả lời không hiện dần.
- Zalo không gửi lại tin lỡ lúc mất kết nối; plugin tự hỏi lại tin cũ sau khi nối, trong giới hạn nhất định.
- `zca-js` ghim ở 2.1.2. Zalo thay đổi phía họ là kênh cá nhân có thể hỏng mà không báo trước.

## Phát triển

```bash
npm ci && npm run check && npm test
pip install pytest aiohttp pyyaml openpyxl Pillow
HERMES_PY=python3 bash scripts/run-all-tests.sh "$PWD"
python -m pytest tests/test_bot_api.py tests/test_bot_adapter.py tests/test_bot_http.py --confcutdir=tests -q
```

Test dùng dữ liệu giả: không cần tài khoản, mạng hay khoá. Vài test cần Hermes thật và tự bỏ qua khi không có. Chạy trên Linux. Ghi chú bảo
mật và cách báo lỗ hổng: [SECURITY.md](SECURITY.md).

## Giấy phép

MIT, xem [LICENSE](LICENSE).

Xây trên [`zca-js`](https://github.com/RFS-ADRENO/zca-js). Một phần chuyển từ tiện ích `zalouser` của
[OpenClaw](https://github.com/openclaw/openclaw) và phỏng theo
[`cuongdev/hermes-zalo-plugin`](https://github.com/cuongdev/hermes-zalo-plugin). Cả ba đều dùng giấy phép MIT; chi tiết ở
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
