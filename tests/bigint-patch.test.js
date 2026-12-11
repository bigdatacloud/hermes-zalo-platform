"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

// Kiểm TRẠNG THÁI ĐÃ CÀI của MỌI tệp mà scripts/patch-zca-bigint.js nhắm, trong đúng bản zca-js mà
// sidecar.js nạp (cùng cách giải `require("zca-js")` từ thư mục sidecar). Kiểm cũ chỉ nhìn bản ESM (dist/utils.js, cuối tệp) trong khi sidecar nạp
// bản CJS (dist/cjs) — bản cài chưa vá CJS vẫn "xanh". `npm ci --ignore-scripts` (luật bảo mật triển khai) bỏ qua postinstall nên quên chạy
// patch là chuyện có thật; test này đỏ ngay khi thiếu.
const zb = require("../sidecar/zca-bigint.js");
const dist = zb.loadedDist((ten) => require.resolve(ten, { paths: [path.join(__dirname, "..", "sidecar")] }));
const chua = zb.checkPatched(dist, fs).filter((x) => x.trang_thai !== "da_va");
assert.deepEqual(chua, [], `bản zca-js sidecar nạp (${dist}) còn tệp CHƯA vá bigint — chạy: node scripts/patch-zca-bigint.js (rồi restart gateway); ` +
  "mong đợi đủ bốn dòng 'applied' / 'already applied'");

// Bản ESM (dist/utils.js) — kiểm cũ, giữ nguyên (đứng sau để lỗi "chưa vá" ở trên có thông báo rõ lệnh phải chạy).
const target = path.join(__dirname, "..", "node_modules", "zca-js", "dist", "utils.js");
const source = fs.readFileSync(target, "utf8");
assert.match(source, /encryptType === 0[\s\S]{0,80}JSONBig\.parse\(rawData\)/);
assert.doesNotMatch(source, /encryptType === 0[\s\S]{0,80}JSON\.parse\(rawData\)/);
console.log("bigint decoder patch test passed");
