"use strict";
// clientId không trùng khi sidecar phục vụ song song. zca-js lấy clientId tin = Date.now() (ms) ở nhiều chặng
// (dựng tin chữ, sau khi tải file xong — sendMessage.js, uploadAttachment.js). Trước adapter gửi nối tiếp nên không bao giờ
// trùng; nay hai lệnh dựng tin cùng 1 ms sẽ cùng clientId. installUniqueNow: Date.now TĂNG NGẶT trong tiến trình sidecar.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
const start = source.indexOf("function installUniqueNow(");
assert.notEqual(start, -1, "thiếu hàm installUniqueNow trong sidecar.js");
const end = source.indexOf("\n}\n", start);
const installUniqueNow = new Function(`${source.slice(start, end + 2)}; return installUniqueNow;`)();

const real = Date.now.bind(Date);
// bối cảnh: Date.now gốc trả trùng khi gọi dồn (đúng cái làm trùng clientId)
const goc = Array.from({ length: 5000 }, () => real());
assert.ok(new Set(goc).size < goc.length, "Date.now gốc phải trùng khi gọi dồn (nếu không thì test vô nghĩa)");

installUniqueNow();
installUniqueNow();   // gọi lại (kết nối lại) không bọc chồng
assert.equal(Date.now.__uniqueNow, true);

const ds = Array.from({ length: 5000 }, () => Date.now());
for (let i = 1; i < ds.length; i++) assert.ok(ds[i] > ds[i - 1], `Date.now phải tăng ngặt (vị trí ${i})`);

// lệch giờ thật chỉ bằng số lần gọi dồn, rồi giờ thật đuổi kịp
const t = Date.now();
assert.ok(t - real() <= 5000 + 5, "lệch không vượt số lần gọi dồn");
const cho = Date.now() + 1;
setTimeout(() => {
  // sau khi giờ thật vượt mốc dồn, Date.now = giờ thật (lệch ≤ 1 ms)
  const sau = Date.now();
  assert.ok(sau >= cho);
  assert.ok(Math.abs(sau - real()) <= 1, `sau khi hết dồn phải về giờ thật (lệch ${sau - real()} ms)`);
  // vài lần gọi thưa: đúng giờ thật
  const a = Date.now();
  assert.ok(Math.abs(a - real()) <= 1);
  assert.match(source.slice(0, start + 2000), /\ninstallUniqueNow\(\);/, "sidecar phải gọi installUniqueNow() khi khởi động");
  console.log("unique now test passed");
}, 5000 + 50);
