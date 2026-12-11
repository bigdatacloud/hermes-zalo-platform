"use strict";

// ĐO NHỊP "ĐANG SOẠN TIN" CỦA APP ZALO. App Zalo của người dùng gửi lại tín hiệu
// typing đều đặn khi đang gõ dài — nhịp đó < thời gian máy Zalo giữ chữ "đang soạn tin". Đo nhịp thật từ listener gateway (chỉ KHOẢNG
// CÁCH thời gian, không lưu nội dung / mã người / mã nhóm) để biết nhịp gõ 2 giây của trợ lý có kịp trước khi chữ tắt không.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { recordTypingIn, summarizeTypingIn, MAX_TYPING_IN } = require("../sidecar/status-audit");

let s = recordTypingIn(null, "g:1:u1", 1_000);
assert.deepStrictEqual(s.intervals, [], "lần đầu của một người: chưa có khoảng cách");
s = recordTypingIn(s, "g:1:u1", 4_000);
s = recordTypingIn(s, "g:1:u2", 4_500);                      // người khác cùng nhóm: khoá riêng
s = recordTypingIn(s, "g:1:u1", 7_200);
assert.deepStrictEqual(s.intervals, [3_000, 3_200]);
s = recordTypingIn(s, "g:1:u1", 7_200 + 31_000);             // nghỉ > 30 giây = phiên gõ mới, không tính
assert.deepStrictEqual(s.intervals, [3_000, 3_200]);
s = recordTypingIn(s, "g:1:u1", 7_200 + 31_000 - 10);        // giờ lùi: bỏ
assert.deepStrictEqual(s.intervals, [3_000, 3_200]);

let t = null;
for (let i = 0; i <= MAX_TYPING_IN + 20; i += 1) t = recordTypingIn(t, "u:9:9", i * 2_000);
assert.strictEqual(t.intervals.length, MAX_TYPING_IN, "giữ tối đa MAX_TYPING_IN khoảng cách gần nhất");

let m = null;
for (let i = 0; i < 700; i += 1) m = recordTypingIn(m, `g:${i}:u`, i);   // rất nhiều người: khoá cũ được dọn
m = recordTypingIn(m, "g:x:u", 400_000);
assert.ok(Object.keys(m.last).length <= 501, `khoá phình: ${Object.keys(m.last).length}`);

const sum = summarizeTypingIn([1_000, 2_000, 3_000, 4_000, 5_000, 6_000, 7_000, 8_000, 9_000, 10_000]);
assert.deepStrictEqual(sum, { n: 10, p10_ms: 2_000, p50_ms: 6_000, p90_ms: 10_000, min_ms: 1_000 });
assert.deepStrictEqual(summarizeTypingIn([]), { n: 0, p10_ms: null, p50_ms: null, p90_ms: null, min_ms: null });

// sidecar nối listener "typing" của zca-js và ghi vào status.json (giữ số của gateway khi tiến trình gửi riêng ghi đè)
const src = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
assert.ok(/listener\.on\("typing"/.test(src), "sidecar chưa nghe sự kiện typing");
assert.ok(/typing_in:/.test(src) && /persisted\.typing_in/.test(src), "status.json chưa có typing_in (hoặc tiến trình gửi riêng xoá mất)");
assert.ok(!/typing_in[^\n]*threadId/.test(src), "không được ghi mã nhóm / người vào status");
console.log("typing-in test passed");
