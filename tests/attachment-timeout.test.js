"use strict";
// Gửi FILE có hạn chờ. zca-js tải file "others" (pdf/xlsx/docx) qua HTTP rồi CHỜ sự kiện websocket
// `file_done` KHÔNG có hạn (uploadAttachment.js) — lệnh gửi PDF treo 180 giây trong sidecar gateway, không biết
// treo ở chặng nào. Giờ: send_attachment có hạn ATTACH_TIMEOUT_MS, lỗi hết hạn nói rõ chặng (chưa xong HTTP / chờ file_done),
// và listener phát sự kiện trace khi file_done về.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");

function lay(ten) {
  const start = source.indexOf(`function ${ten}(`);
  assert.notEqual(start, -1, `thiếu hàm ${ten} trong sidecar.js`);
  const end = source.indexOf("\n}\n", start);
  return source.slice(start, end + 2);
}

const withTimeout = new Function(`${lay("withTimeout")}; return withTimeout;`)();
const attachStage = new Function(`${lay("attachStage")}; return attachStage;`)();

(async () => {
  // xong trong hạn -> trả kết quả
  assert.equal(await withTimeout(Promise.resolve(7), 200, () => "hết hạn"), 7);
  // lỗi trong hạn -> ném đúng lỗi gốc
  await assert.rejects(withTimeout(Promise.reject(new Error("zalo down")), 200, () => "hết hạn"), /zalo down/);
  // quá hạn -> ném lỗi mang thông điệp chặng
  const t0 = Date.now();
  await assert.rejects(withTimeout(new Promise(() => {}), 150, () => "attachment timeout X"), /attachment timeout X/);
  assert.ok(Date.now() - t0 < 1000, "phải ném ngay khi hết hạn");

  // chặng: có callback chờ file_done = HTTP xong, đang chờ websocket; không có = chưa xong tải HTTP
  assert.match(attachStage({ uploadCallbacks: new Map([["1", () => {}]]) }), /chờ websocket file_done/);
  assert.match(attachStage({ uploadCallbacks: new Map() }), /chưa xong tải lên HTTP/);
  assert.match(attachStage(null), /không rõ/);

  const sa = source.slice(source.indexOf('case "send_attachment"'), source.indexOf('case "typing"'));
  assert.match(sa, /withTimeout\(/, "send_attachment phải gửi qua withTimeout");
  assert.match(sa, /ATTACH_TIMEOUT_MS/, "send_attachment phải dùng ATTACH_TIMEOUT_MS");
  assert.match(source, /const ATTACH_TIMEOUT_MS = /, "thiếu hằng ATTACH_TIMEOUT_MS");
  // cả thân hàm startListener (cửa sổ 4000 ký tự cố định gãy khi thêm lấy bù tin )
  const dauLi = source.indexOf("async function startListener");
  const li = source.slice(dauLi, source.indexOf("\n}\n", dauLi));
  assert.match(li, /upload_attachment/, "listener phải phát trace khi file_done về");
  console.log("attachment timeout test passed");
})().catch((e) => { console.error(e); process.exit(1); });
