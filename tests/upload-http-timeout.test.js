"use strict";
// Đo tải thật: một tệp treo "chưa xong tải lên HTTP" HAI lần × 120 giây rồi
// "outcome unknown" — zca-js gọi fetch tải file (asyncfile/upload, photo_original/upload) KHÔNG có hạn giờ (utils.request không
// signal), máy chủ file Zalo ngừng trả lời giữa chừng thì lệnh treo mãi; gửi lại ngay sau thì cùng tệp tới trong dưới một giây. Hết hạn ở chặng HTTP =
// CHƯA GỬI GÌ (tin chỉ gửi sau khi mọi đoạn tải xong) → được thử lại một lần, và báo lỗi "chưa gửi" thay vì "có thể đã tới".
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
function lay(ten) {
  let start = source.indexOf(`function ${ten}(`);
  assert.notEqual(start, -1, `thiếu hàm ${ten} trong sidecar.js`);
  if (source.slice(start - 6, start) === "async ") start -= 6;
  const end = source.indexOf("\n}\n", start);
  return source.slice(start, end + 2);
}
const makeTimedFetch = new Function(`${lay("makeTimedFetch")}; return makeTimedFetch;`)();
const sendFileWithRetry = new Function(`${lay("isUploadTimeout")}; ${lay("sendFileWithRetry")}; return sendFileWithRetry;`)();

// fetch giả: treo tới khi signal huỷ (như máy chủ file Zalo im), ghi lại tuỳ chọn nhận được
const treo = () => {
  const goi = [];
  const f = (url, opts) => { goi.push({ url, opts }); return new Promise((_, rej) => {
    if (opts && opts.signal) opts.signal.addEventListener("abort", () => rej(opts.signal.reason || new Error("aborted")));
  }); };
  f.goi = goi;
  return f;
};

(async () => {
  // URL tải file: có hạn, hết hạn ném lỗi mang mã UPLOAD_HTTP_TIMEOUT
  const g = treo();
  const f = makeTimedFetch(g, 60);
  const t0 = Date.now();
  await assert.rejects(f("https://file.zalo.me/api/asyncfile/upload?type=11&params=x", { method: "POST" }),
    (e) => e.code === "UPLOAD_HTTP_TIMEOUT" && /UPLOAD_HTTP_TIMEOUT/.test(e.message));
  assert.ok(Date.now() - t0 < 1000, "phải ném ngay khi hết hạn tải");
  await assert.rejects(makeTimedFetch(treo(), 60)("https://f.zalo.me/api/message/photo_original/upload?x=1", {}), { code: "UPLOAD_HTTP_TIMEOUT" });
  // URL khác (API thường, đăng nhập…): KHÔNG thêm hạn, không đổi tuỳ chọn
  const g2 = (url, opts) => Promise.resolve({ url, opts });
  const r = await makeTimedFetch(g2, 60)("https://wpa.chat.zalo.me/api/message/sms?x=1", { method: "POST", headers: { a: 1 } });
  assert.equal(r.opts.signal, undefined, "API thường không bị gắn hạn");
  assert.deepEqual(r.opts.headers, { a: 1 });
  // đã có signal của bên gọi → giữ nguyên, không đè
  const sg = new AbortController().signal;
  assert.equal((await makeTimedFetch(g2, 60)("https://x/api/asyncfile/upload", { signal: sg })).opts.signal, sg);
  // tắt bằng 0
  assert.equal((await makeTimedFetch(g2, 0)("https://x/api/asyncfile/upload", {})).opts.signal, undefined);

  // gửi file: hết hạn tải HTTP → thử lại MỘT lần; lần 2 được → trả kết quả
  let n = 0;
  const vet = [];
  const ok2 = await sendFileWithRetry(() => { n++; if (n === 1) { const e = new Error("UPLOAD_HTTP_TIMEOUT 45s"); e.code = "UPLOAD_HTTP_TIMEOUT"; return Promise.reject(e); } return Promise.resolve("msg"); },
    (m) => vet.push(m));
  assert.equal(ok2, "msg"); assert.equal(n, 2); assert.ok(vet.some((m) => /thử lại/.test(m)), "phải ghi vết lần thử lại");
  // hai lần đều hết hạn → ném lỗi nói rõ CHƯA GỬI
  n = 0;
  await assert.rejects(sendFileWithRetry(() => { n++; const e = new Error("UPLOAD_HTTP_TIMEOUT 45s"); e.code = "UPLOAD_HTTP_TIMEOUT"; return Promise.reject(e); }, () => {}),
    (e) => e.code === "UPLOAD_HTTP_TIMEOUT" && /chưa gửi/.test(e.message));
  assert.equal(n, 2, "chỉ thử lại một lần");
  // lỗi khác (giới hạn tốc độ, mất kết nối…) → KHÔNG thử lại ở đây (O-1 / O-4 giữ nguyên)
  n = 0;
  await assert.rejects(sendFileWithRetry(() => { n++; return Promise.reject(new Error("Zalo 221 rate limit")); }, () => {}), /rate limit/);
  assert.equal(n, 1);

  // nối vào sidecar: mọi new Zalo dùng fetch có hạn; send_attachment gửi qua sendFileWithRetry; hạn tải < hạn chờ cả lệnh / 2
  assert.equal((source.match(/new Zalo\(\{[^}]*polyfill: timedFetch/g) || []).length, 2, "cả hai new Zalo phải có polyfill: timedFetch");
  const sa = source.slice(source.indexOf('case "send_attachment"'), source.indexOf('case "typing"'));
  assert.match(sa, /sendFileWithRetry\(/, "send_attachment phải gửi qua sendFileWithRetry");
  assert.match(source, /const UPLOAD_HTTP_TIMEOUT_MS = /);
  assert.match(source, /UPLOAD_HTTP_TIMEOUT_MS \* 2 < ATTACH_TIMEOUT_MS|UPLOAD_HTTP_TIMEOUT_MS = Math\.min\(/, "hai lần tải phải nằm trong hạn chờ cả lệnh");
  console.log("upload http timeout test passed");
})().catch((e) => { console.error(e); process.exit(1); });
