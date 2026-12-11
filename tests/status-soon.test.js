"use strict";
// mỗi tin đến ghi status.json ĐỒNG BỘ (khoá file + đọc + ghi) — đợt tin dồn (lấy bù
// phát hàng trăm tin một lúc) thì luồng Node ghi đĩa hàng trăm lần, khoá đang bị giữ thì treo tới 3 giây. Gộp: tin đến chỉ
// hẹn ghi (≤ 1 lần / giây); lúc tắt ghi ngay phần đang hẹn. Trạng thái vòng đời (nối / đóng / gửi) vẫn ghi ngay.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
function lay(name) {
  let s = source.indexOf(`\nasync function ${name}(`);
  if (s === -1) s = source.indexOf(`\nfunction ${name}(`);
  assert.notEqual(s, -1, `thiếu hàm ${name} trong sidecar.js`);
  const end = source.indexOf("\n}\n", s);
  return source.slice(s, end + 2);
}

const env = { calls: 0 };
const mk = new Function("env", `let statusTimer = null; const STATUS_SOON_MS = 50; function writeStatus() { env.calls += 1; }
  ${lay("writeStatusSoon")} ${lay("flushStatusSoon")} return { writeStatusSoon, flushStatusSoon, timer: () => statusTimer };`);
const h = mk(env);
for (let i = 0; i < 300; i += 1) h.writeStatusSoon();
assert.equal(env.calls, 0, "hẹn, chưa ghi ngay");
setTimeout(() => {
  assert.equal(env.calls, 1, `300 tin dồn → 1 lần ghi (có ${env.calls})`);
  h.writeStatusSoon();
  h.flushStatusSoon();
  assert.equal(env.calls, 2, "tắt: ghi ngay phần đang hẹn");
  assert.equal(h.timer(), null);
  h.flushStatusSoon();
  assert.equal(env.calls, 2, "không có gì hẹn thì không ghi");

  const en = lay("emitNormalized");
  assert.match(en, /writeStatusSoon\(\)/, "tin đến chỉ hẹn ghi");
  assert.doesNotMatch(en, /\bwriteStatus\(\)/, "tin đến không ghi đồng bộ");
  const om = source.slice(source.indexOf('listener.on("old_messages"'), source.indexOf('listener.on("upload_attachment"'));
  assert.match(om, /writeStatusSoon\(\)/, "trả lời tin cũ (có thể 10 trang liền) chỉ hẹn ghi");
  assert.match(lay("shutdown"), /flushStatusSoon\(\)/, "lúc tắt ghi phần đang hẹn");
  assert.match(lay("recordOutboundStatus"), /\bwriteStatus\(\)/, "gửi đi vẫn ghi ngay (tiến trình gửi riêng đọc lại)");
  console.log("status-soon.test.js OK");
}, 200);
