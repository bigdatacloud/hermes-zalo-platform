"use strict";
// Gửi ẢNH kèm chú thích: zca-js trả { message: null, attachment: [{ msgId }] } -> trước sidecar chỉ đọc
// r.message.msgId nên biên nhận ảnh KHÔNG có mã tin (hermes send: "receipt has no message id") dù ảnh đã tới nơi.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
const start = source.indexOf("function outboundMsgId(");
assert.notEqual(start, -1, "thiếu hàm outboundMsgId trong sidecar.js");
const end = source.indexOf("\n}\n", start);
const outboundMsgId = new Function(`${source.slice(start, end + 2)}; return outboundMsgId;`)();

assert.equal(outboundMsgId({ message: { msgId: 111 }, attachment: [] }), "111");
assert.equal(outboundMsgId({ message: null, attachment: [{ msgId: 222 }] }), "222");
assert.equal(outboundMsgId({ message: null, attachment: [{}, { msgId: "333" }] }), "333");
assert.equal(outboundMsgId({ message: null, attachment: [] }), null);
assert.equal(outboundMsgId(null), null);

const sa = source.slice(source.indexOf('case "send_attachment"'), source.indexOf('case "typing"'));
assert.match(sa, /outboundMsgId\(r\)/, "send_attachment phải lấy mã tin qua outboundMsgId(r)");
console.log("attachment msgId test passed");
