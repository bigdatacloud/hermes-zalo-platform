"use strict";
// LẤY BÙ TIN SAU KHI NỐI LẠI.
// Đo trên log nhiều lần khởi động lại gateway: Zalo KHÔNG tự giao lại tin lúc listener rớt. Zalo có `requestOldMessages(type, lastId)` (cmd 510 / 511).
//   - con trỏ = tin MỚI NHẤT đã thấy (nhóm / cá nhân), ghi ra file — sống qua restart
//   - sau mỗi lần nối: hỏi tin cũ từ con trỏ; phát lại tin SAU con trỏ, chưa thấy, chưa quá RECOVER_MAX_AGE (cờ recovered)
//   - trang đầy + tiến lên được thì lật trang (≤ RECOVER_MAX_PAGES); không tiến (Zalo hiểu lastId theo chiều khác) thì dừng
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
function lay(name) {
  let s = source.indexOf(`\nasync function ${name}(`);
  if (s === -1) s = source.indexOf(`\nfunction ${name}(`);
  assert.notEqual(s, -1, `thiếu hàm ${name} trong sidecar.js`);
  const end = source.indexOf("\n}\n", s);
  return source.slice(s, end + 2);
}
const ham = new Function("fs", `${["noteCursor", "pickRecovered", "nextOldPage", "loadCursor", "saveCursorFile"].map(lay).join("\n")}
  return { noteCursor, pickRecovered, nextOldPage, loadCursor, saveCursorFile };`)(fs);

const M = (id, ts, o = {}) => ({ message_id: id, chat_id: "g1", chat_type: "group", ts, ...o });

// ---- con trỏ: tin mới nhất theo loại; tin cũ hơn không lùi con trỏ
const cur = {};
assert.equal(ham.noteCursor(cur, M("10", 1000)), true);
assert.equal(ham.noteCursor(cur, M("9", 900)), false, "tin cũ hơn không lùi con trỏ");
assert.equal(ham.noteCursor(cur, M("u1", 950, { chat_type: "dm" })), true, "tin cá nhân con trỏ riêng");
assert.equal(ham.noteCursor(cur, M(null, 5000)), false, "tin không mã không làm con trỏ");
assert.deepEqual(cur, { group: { id: "10", ts: 1000 }, user: { id: "u1", ts: 950 } });

// ---- lưu / đọc con trỏ (ghi nguyên tử, file hỏng → {})
const d = fs.mkdtempSync(path.join(os.tmpdir(), "zrec-"));
const f = path.join(d, "old-msg-cursor.json");
assert.deepEqual(ham.loadCursor(f), {}, "chưa có file → {}");
ham.saveCursorFile(f, cur);
assert.deepEqual(ham.loadCursor(f), cur);
assert.ok(!fs.existsSync(f + ".tmp"), "ghi qua file tạm rồi đổi tên");
fs.writeFileSync(f, "{hỏng");
assert.deepEqual(ham.loadCursor(f), {}, "file hỏng → {} (không làm chết sidecar)");

// ---- chọn tin bù: SAU con trỏ, chưa thấy, chưa quá cũ; xếp theo giờ
const now = 10_000_000;
const tu = { id: "10", ts: now - 60_000 };
const trang = [M("8", now - 120_000), M("10", now - 60_000), M("13", now - 20_000), M("11", now - 50_000), M("12", now - 30_000), null];
assert.deepEqual(ham.pickRecovered(trang, tu, new Set(["12"]), now, 6 * 3600_000).map((m) => m.message_id), ["11", "13"],
  "chỉ tin sau con trỏ, bỏ tin đã thấy (12), xếp theo giờ");
assert.deepEqual(ham.pickRecovered(trang, null, new Set(), now, 6 * 3600_000), [], "không có con trỏ (lần đầu) → không phát lại gì");
assert.deepEqual(ham.pickRecovered([M("20", now - 7 * 3600_000)], { id: "1", ts: 0 }, new Set(), now, 6 * 3600_000), [],
  "tin quá RECOVER_MAX_AGE không phát lại (con trỏ cũ nhiều ngày)");
// Zalo hiểu lastId theo chiều NGƯỢC (trả tin cũ hơn con trỏ) → không phát gì
assert.deepEqual(ham.pickRecovered([M("5", now - 90_000), M("6", now - 80_000)], tu, new Set(), now, 6 * 3600_000), []);

// ---- lật trang: trang đầy + tiến lên → hỏi tiếp từ tin mới nhất của trang; không tiến / hết lượt / trang thiếu → dừng
const day = Array.from({ length: 50 }, (_, i) => M(String(100 + i), now - 50_000 + i));
const req = { pages: 1, from: tu, prevNewest: null };
assert.deepEqual(ham.nextOldPage(day, req, 50, 10), { id: "149", ts: now - 50_000 + 49 });
assert.equal(ham.nextOldPage(day.slice(0, 49), req, 50, 10), null, "trang chưa đầy → hết tin");
assert.equal(ham.nextOldPage(day, { ...req, pages: 10 }, 50, 10), null, "đủ RECOVER_MAX_PAGES → dừng");
assert.equal(ham.nextOldPage(day, { ...req, prevNewest: now - 50_000 + 49 }, 50, 10), null, "trang không tiến lên → dừng (không lặp vô hạn)");
const nguoc = Array.from({ length: 50 }, (_, i) => M(String(i), now - 900_000 + i));
assert.equal(ham.nextOldPage(nguoc, req, 50, 10), null, "trang cũ hơn con trỏ (chiều ngược) → dừng");

// ---- nối vào sidecar
assert.match(source, /askOld\(ThreadType\.Group, [^)]*\.id/, "sau khi nối hỏi tin cũ TỪ con trỏ nhóm (qua askOld)");
assert.match(source, /recovered: true/, "tin bù mang cờ recovered để adapter chặn trùng");
assert.match(source, /function emitNormalized\([\s\S]{0,900}noteCursor\(/, "mọi tin phát ra đều cập nhật con trỏ");

fs.rmSync(d, { recursive: true, force: true });
console.log("recover tests passed");
