"use strict";
// Tin TRÍCH một ảnh / file: zca-js để quote.msg = "" và nội dung ở quote.attach (chuỗi JSON của content gốc:
// title = chú thích ảnh / tên file, href …; xem zca-js prepareQMSGAttach). Trước đây sidecar bỏ attach ⇒ trợ lý chỉ biết
// "đang trả lời trợ lý" mà không biết ảnh nào ("vì sao ít vậy?").
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
const start = source.indexOf("function quoteAttachInfo(");
assert.notEqual(start, -1, "thiếu hàm quoteAttachInfo trong sidecar.js");
const end = source.indexOf("\n}\n", start);
const quoteAttachInfo = new Function(`${source.slice(start, end + 2)}; return quoteAttachInfo;`)();

const anh = { cliMsgType: 32, msg: "", attach: JSON.stringify({ title: "📊 Khu A — Việc chưa xong", href: "https://f.zdn.vn/a/b.jpg", thumb: "t" }) };
assert.deepEqual(quoteAttachInfo(anh), { kind: "Ảnh", title: "📊 Khu A — Việc chưa xong" });
const file = { cliMsgType: 46, msg: "", attach: JSON.stringify({ title: "bao-cao-tong-hop-20261013-1717.xlsx", href: "https://x/y.xlsx",
  params: JSON.stringify({ fileExt: "xlsx", fileSize: "55000" }) }) };
assert.deepEqual(quoteAttachInfo(file), { kind: "File", title: "bao-cao-tong-hop-20261013-1717.xlsx" });
assert.equal(quoteAttachInfo({ cliMsgType: 1, msg: "chữ", attach: "" }), null, "tin chữ: không có đính kèm");
assert.deepEqual(quoteAttachInfo({ cliMsgType: 32, msg: "", attach: "{hỏng" }), { kind: "Ảnh", title: "" }, "JSON hỏng: vẫn biết là ảnh");
assert.deepEqual(quoteAttachInfo({ cliMsgType: 0, msg: "", attach: { title: "a.png", href: "https://x/a.png" } }), { kind: "Ảnh", title: "a.png" },
  "attach dạng object + nhận ảnh theo đuôi href");
assert.equal(quoteAttachInfo(null), null);

// normalizeInbound đưa vào quote: attach_kind / attach_title
const ni = source.slice(source.indexOf("function normalizeInbound("), source.indexOf("function isAuthFailure("));
assert.match(ni, /attach_kind:/);
assert.match(ni, /attach_title:/);
console.log("quote attach test passed");
