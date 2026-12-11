"use strict";
// Tag người thật trong tin GỬI ĐI.
// Cú pháp trong chữ gửi: <@UID:Tên> → Zalo hiện "@Tên" có tag (thông báo tới người đó). Vị trí tag tính trên chữ SAU khi bỏ ký hiệu
// markdown — cùng bảng ánh xạ vị trí với kiểu chữ, nên tag vẫn đúng chỗ khi tin có **đậm** / [red]màu[/red] / bảng.

const assert = require("node:assert/strict");
const { markdownToZalo, MENTION_MAX } = require("../sidecar/markdown-to-zalo.js");

// 1. Một tag: chữ hiện "@Khôi", tag đúng vị trí + độ dài, uid giữ dạng chuỗi (uid Zalo vượt 2^53).
assert.deepEqual(markdownToZalo("Nhờ <@8000000000000000114:Khôi> kiểm"), {
  text: "Nhờ @Khôi kiểm",
  styles: [],
  mentions: [{ pos: 4, len: 5, uid: "8000000000000000114" }],
});

// 2. Nhiều tag liền nhau + tiếng Việt có dấu.
const nhieu = markdownToZalo("<@8000000000000000114:Khôi> <@8000000000000000309:Đệ> <@8000000000000000328:Long> nhờ xem hàng");
assert.equal(nhieu.text, "@Khôi @Đệ @Long nhờ xem hàng");
assert.deepEqual(nhieu.mentions, [
  { pos: 0, len: 5, uid: "8000000000000000114" },
  { pos: 6, len: 3, uid: "8000000000000000309" },
  { pos: 10, len: 5, uid: "8000000000000000328" },
]);
for (const m of nhieu.mentions) assert.equal(nhieu.text.slice(m.pos, m.pos + m.len)[0], "@");

// 3. Tag đứng SAU chữ đậm / màu: vị trí tính trên chữ đã bỏ ký hiệu, kiểu chữ không lệch.
const kieu = markdownToZalo("**Kho XY** [red]còn 25[/red] — <@8000000000000000114:Khôi>");
assert.equal(kieu.text, "Kho XY còn 25 — @Khôi");
assert.deepEqual(kieu.styles, [{ start: 0, len: 6, st: "b" }, { start: 7, len: 6, st: "c_db342e" }]);
assert.deepEqual(kieu.mentions, [{ pos: 16, len: 5, uid: "8000000000000000114" }]);

// 4. Tag nằm TRONG chữ đậm: vẫn là tag, chữ "@Khôi" vẫn đậm.
const trong = markdownToZalo("**nhờ <@8000000000000000114:Khôi>**");
assert.equal(trong.text, "nhờ @Khôi");
assert.deepEqual(trong.mentions, [{ pos: 4, len: 5, uid: "8000000000000000114" }]);
assert.deepEqual(trong.styles, [{ start: 0, len: 9, st: "b" }]);

// 5. Không phải tag hợp lệ → giữ nguyên chữ, không tag: uid không phải số (vd -1 = "@All" của Zalo), tên rỗng, uid quá ngắn,
// tên có ký tự xuống dòng / dấu ngoặc.
for (const s of ["<@-1:All>", "<@8000000000000000114:>", "<@123:Khôi>", "<@abc:Khôi>", "<@8000000000000000114:Khôi\nx>"]) {
  const r = markdownToZalo(s);
  assert.equal(r.text, s, s);
  assert.equal(r.mentions, undefined, s);
}

// 6. Tin không có tag: kết quả y như cũ (không có khoá mentions) — mọi test markdown cũ giữ nguyên.
assert.deepEqual(markdownToZalo("Hello **world**!"), { text: "Hello world!", styles: [{ start: 6, len: 5, st: "b" }] });

// 7. Trần số tag mỗi tin: tag thứ MENTION_MAX + 1 trở đi chỉ còn chữ "@Tên", không tag (chống tag hàng loạt).
const ds = Array.from({ length: MENTION_MAX + 2 }, (_, i) => `<@80000000000000001${String(i).padStart(2, "0")}:N${i}>`).join(" ");
const tran = markdownToZalo(ds);
assert.equal(tran.mentions.length, MENTION_MAX);
assert.ok(!tran.text.includes("<@"), "mọi token đều thành chữ @Tên");

// 8. Trong bảng markdown (đổi thành dòng ▸): tag vẫn đúng chỗ.
const bang = markdownToZalo(["| Việc | Người |", "|---|---|", "| Xem bảng | <@8000000000000000114:Khôi> |"].join("\n"));
assert.equal(bang.text, "▸ Xem bảng — Người: @Khôi");
assert.equal(bang.text.slice(bang.mentions[0].pos, bang.mentions[0].pos + bang.mentions[0].len), "@Khôi");

console.log("mention tests passed");
