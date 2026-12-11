"use strict";

const assert = require("node:assert/strict");
const { markdownToZalo } = require("../sidecar/markdown-to-zalo.js");

assert.deepEqual(markdownToZalo("Hello **world**!"), {
  text: "Hello world!",
  styles: [{ start: 6, len: 5, st: "b" }],
});
assert.deepEqual(markdownToZalo("# Tiêu đề\n__gạch chân__ và ~~bỏ~~"), {
  text: "Tiêu đề\ngạch chân và bỏ",
  styles: [
    { start: 0, len: 7, st: "f_18" },
    { start: 8, len: 9, st: "u" },
    { start: 21, len: 2, st: "s" },
  ],
});
// Zalo không hiển thị bảng markdown — "| a | b |" + "|---|---|" ra nguyên ký tự (ảnh người vận hành, nhóm nhóm mẫu).
// Bảng THẬT (có dòng kẻ |---|) -> mỗi dòng dữ liệu thành 1 mục "▸ <cột 1> — <tiêu đề 2>: <giá trị 2> · …".
const bang = markdownToZalo([
  "Kết quả:",
  "| Cấp đo | Bản vẽ | Lệch (m³) |",
  "|---|---|---:|",
  "| DrawingCode | G-NANCY | **180,47** |",
  "| Cụm | MẶT BÀN | 16,77 |",
  "Nguồn: hệ thống",
].join("\n"));
assert.equal(bang.text, [
  "Kết quả:",
  "▸ DrawingCode — Bản vẽ: G-NANCY · Lệch (m³): 180,47",
  "▸ Cụm — Bản vẽ: MẶT BÀN · Lệch (m³): 16,77",
  "Nguồn: hệ thống",
].join("\n"));
assert.ok(bang.styles.some((x) => x.st === "b" && bang.text.slice(x.start, x.start + x.len) === "180,47"), "giữ chữ đậm trong ô");
assert.ok(!/\|/.test(bang.text), "không còn ký tự |");
// Không phải bảng (không có dòng kẻ) -> giữ nguyên
assert.equal(markdownToZalo("Số đơn | khu | còn").text, "Số đơn | khu | còn");
console.log("markdown tests passed");

// cảnh báo phải "màu đỏ in đậm" — Zalo có kiểu màu (zca-js TextStyle
// Red c_db342e · Orange c_f27806 · Yellow c_f7b503 · Green c_15a85f). Cú pháp [red]…[/red] (… [orange] [yellow] [green]), lồng được với **.
assert.deepEqual(markdownToZalo("[red]KHÔNG ĐẠT[/red] lô 2"), {
  text: "KHÔNG ĐẠT lô 2",
  styles: [{ start: 0, len: 9, st: "c_db342e" }],
});
assert.deepEqual(markdownToZalo("**[red]VƯỢT 14 %[/red]** · [green]đạt[/green]"), {
  text: "VƯỢT 14 % · đạt",
  styles: [
    { start: 0, len: 9, st: "b" },
    { start: 0, len: 9, st: "c_db342e" },
    { start: 12, len: 3, st: "c_15a85f" },
  ],
});
assert.deepEqual(markdownToZalo("[orange]sắp vượt[/orange] [yellow]theo dõi[/yellow]").styles.map((s) => s.st), ["c_f27806", "c_f7b503"]);
// thẻ lạ / thiếu thẻ đóng: giữ nguyên chữ, không tô
assert.deepEqual(markdownToZalo("[blue]x[/blue] và [red]chưa đóng"), { text: "[blue]x[/blue] và [red]chưa đóng", styles: [] });
console.log("markdown color tests passed");
