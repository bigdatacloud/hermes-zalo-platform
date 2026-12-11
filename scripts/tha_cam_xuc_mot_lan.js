// tha_cam_xuc_mot_lan.js — chạy MỘT lần: thả cảm xúc (vd 👍 like) lên tin trong nhóm để xác nhận. Bên gọi: script cron của trợ lý — CHỈ thả cảm xúc, không gửi chữ / tệp. Cảm xúc chỉ
// lấy trong sidecar/cam-xuc.json; mã số đúng dạng; trần MAX_PER_RUN tin / lượt; không thử lại. Đăng nhập một lần KHÔNG listener (cùng cách
// thu_hoi_mot_lan.js: không đá kết nối của gateway, không cần restart).
// echo '{"tin":[{"chat_id":"…","kieu":"group","ma_tin":"…","ma_tin_cli":"…","cam_xuc":"like"}]}' \
//     | docker exec -i -u 10000 -w <plugin>/sidecar hermes node <plugin>/scripts/tha_cam_xuc_mot_lan.js
// In ra stdout MỘT dòng JSON {ket_qua:[{chat_id, ma_tin, ok, loi?}]}; lỗi → stderr "ERR …", mã thoát 1. Không in credential.
"use strict";

const path = require("path");
const fs = require("fs");
const { kiemLenh, reactMany } = require(path.join(__dirname, "react-core.js"));

function loadZca() {
  const sc = path.join(__dirname, "..", "sidecar");
  try { return require(require.resolve("zca-js", { paths: [sc] })); } catch (_) { return require(path.join(sc, "zca-js")); }
}

async function main() {
  const input = JSON.parse(fs.readFileSync(0, "utf8"));
  const bang = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "sidecar", "cam-xuc.json"), "utf8")).cam_xuc || {};
  const { Zalo, ThreadType, Reactions } = loadZca();
  const { di, tuChoi } = kiemLenh(input.tin, bang, Reactions);
  let ketQua = [];
  if (di.length) {
    const credPath = process.env.ZALO_USER_CRED_PATH || path.join(__dirname, "..", "credentials.json");
    const api = await new Zalo({ selfListen: false, logging: false }).login(JSON.parse(fs.readFileSync(credPath, "utf8")));
    ketQua = await reactMany(api, di, { threadType: ThreadType });
  }
  process.stdout.write(JSON.stringify({ ket_qua: [...ketQua, ...tuChoi] }) + "\n");
}

if (require.main === module) {
  main().then(() => process.exit(0)).catch((e) => {
    process.stderr.write("ERR " + String((e && e.message) || e).slice(0, 300) + "\n");
    process.exit(1);
  });
}
