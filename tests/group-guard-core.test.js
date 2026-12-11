"use strict";
// Chốt chặn NHÓM: lõi groupGuard / loadGuard / guardFromFile trong sidecar.js, chạy với cấu hình giả. Nghiệm thu cấu hình thật của một nơi
// dùng là việc của nơi dùng đó. Mọi đường gửi (gateway, hermes send, script của trợ lý) đều qua sidecar.js -> chặn tại đây.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const src = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
const s = src.indexOf("// ==== GROUP GUARD");
const e = src.indexOf("// ==== END GROUP GUARD");
assert.ok(s !== -1 && e > s, "thiếu khối GROUP GUARD trong sidecar.js");
const { groupGuard: guardLoi, loadGuard, guardFromFile } = new Function(`${src.slice(s, e)}; return { groupGuard, loadGuard, guardFromFile };`)();
// Luật nằm ở tệp cấu hình: nhóm NHB nhận đúng một mẫu ảnh + cấm nội dung, nhóm BC nhận báo cáo đặt tên chuẩn, nhóm TOP giữ độc quyền một mẫu.
const FILE = path.join(__dirname, "fixtures", "group-guard.test.json");
const CFG = loadGuard(fs.readFileSync(FILE, "utf8"));
const groupGuard = (req, paths, text) => guardLoi(req, paths, text, CFG);
const NHB = "8000000000000000301", TOP = "8000000000000000302", BC = "8000000000000000303", BC2 = "8000000000000000304", KHAC = "8000000000000000305";
const P = "/opt/data/profiles/tro-ly/outbox/";
const g = (thread, paths, text) => groupGuard({ thread_id: thread, type: "group" }, paths, text);
assert.deepEqual(Object.keys(CFG.nhom).sort(), [NHB, TOP, BC, BC2].sort());
// nhóm cấm nội dung: chữ cấm bị chặn kể cả khi không có tệp; chữ gần giống vẫn qua
assert.ok(g(NHB, [], "Số A1 hôm nay 12 m³"), "chữ cấm vào nhóm NHB phải bị chặn");
assert.ok(g(NHB, [], "Tuần này nhóm A1 làm 121,5 m³"));
assert.equal(g(NHB, [], "Tổ 5 A2 làm 3 bộ"), null);
assert.equal(g(NHB, [], "Số A12 hôm nay"), null, "A12 không phải A1");
// tệp: đúng mẫu qua, cả tin nhiều tệp phải đúng hết, chú thích cấm vẫn chặn
assert.equal(g(NHB, [P + "tong-hop-a2.png"], "Tổng hợp A2"), null);
assert.equal(g(NHB, [P + "day-du-tong-hop-a2.png"], ""), null);
assert.ok(g(NHB, [P + "day-du-tong-hop-a1.png"], ""), "ảnh A1 vào NHB phải bị chặn");
assert.ok(g(NHB, [P + "khac-a1.png"], "Khác"));
assert.ok(g(NHB, [P + "tong-hop-a2.png", P + "la.png"], ""), "một tệp lạ trong loạt → chặn");
assert.ok(g(NHB, [P + "so-sanh-a1-a2.png"], "So sánh"), "ảnh so sánh vào NHB phải bị chặn");
// mẫu độc quyền: chỉ nhóm khai mẫu đó nhận, nhóm không khai gì cũng bị chặn
assert.equal(g(TOP, [P + "so-sanh-a1-a2.png"], "So sánh"), null);
assert.equal(g(TOP, [P + "so-sanh-a1-a2-tuan.png"], ""), null);
assert.ok(g(KHAC, [P + "so-sanh-a1-a2-tuan.png"], ""), "tệp độc quyền vào nhóm không khai phải bị chặn");
assert.equal(g(KHAC, [P + "bat-ky.png"], ""), null, "nhóm không khai: tệp thường qua");
assert.ok(g(TOP, [P + "tong-hop-a2.png"], ""));
// nhóm báo cáo: tên chuẩn bao-cao-<slug>-<yyyymmdd>-<hhmm>.<đuôi>; mọi tên gần giống bị chặn
for (const d of ["png", "pdf", "xlsx", "docx"]) {
  const f = P + `bao-cao-tong-a2-20261011-2030.${d}`;
  assert.equal(g(BC, [f], "📊 Tổng hợp"), null, `${d} báo cáo vào BC phải qua`);
  assert.ok(g(NHB, [f], ""), `${d} báo cáo vào NHB phải bị chặn`);
  assert.ok(g(TOP, [f], ""), `${d} báo cáo vào TOP phải bị chặn`);
}
assert.equal(g(BC, [P + "bao-cao-x-20261011-2030---0b6f1c2e-1d2f-4a3b-9c8d-123456789abc.pdf"], ""), null, "hậu tố media-store vẫn qua");
for (const sai of ["bao-cao-x-20261011-2030.exe", "bao-cao-x-20261011-2030.pdf.exe", "bao-cao-x.pdf", "bao-cao-x-2026-10-11.xlsx",
                   "bao cao x.pdf", "bang-luong-thang-9.xlsx"]) assert.ok(g(BC, [P + sai], ""), `tên ${sai} vào BC phải bị chặn`);
// hai nhóm cùng khuôn nhưng mỗi nhóm thêm một tên riêng (khuôn ngày có gạch dưới): không lẫn sang nhau
assert.equal(g(BC2, [P + "Bang_ke_a2_31_10_2026.xlsx"], ""), null);
for (const khac of [BC, NHB, TOP]) assert.ok(g(khac, [P + "Bang_ke_a2_31_10_2026.xlsx"], ""), `tên riêng của BC2 vào ${khac} phải bị chặn`);
for (const sai of ["Bang_ke_a1_31_10_2026.xlsx", "Bang_ke_a2_31_10_26.xlsx", "Bang_ke_a2_31_10_2026.pdf", "Bang_ke_a2_31_10_2026_v2.xlsx",
                   "Bang_ke_a2_2026_10_31.xlsx", "Bang_ke_a2_31_10_2026.xlsx.exe", "Bang ke a2 31 10 2026.xlsx"])
  assert.ok(g(BC2, [P + sai], ""), `tên ${sai} vào BC2 phải bị chặn`);
assert.ok(groupGuard({ thread_id: NHB, type: "user" }, [P + "so-sanh-a1-a2.png"], ""), "khai sai type vẫn phải chặn");
// tin riêng không bị ảnh hưởng
assert.equal(groupGuard({ thread_id: "8000000000000000306", type: "user" }, [P + "so-sanh-a1-a2.png"], "A1"), null);
// Hai nhánh gửi đều gọi guard TRƯỚC sendMessage
for (const op of ['case "send":', 'case "send_attachment":']) {
  const blk = src.slice(src.indexOf(op), src.indexOf('\n    case "', src.indexOf(op) + op.length));   // cả nhánh (tới case sau)
  assert.ok(blk.indexOf("groupGuard(") !== -1 && blk.indexOf("groupGuard(") < blk.indexOf("api.sendMessage"), op + " phải gọi groupGuard trước sendMessage");
}
// Hai nhánh gửi nạp luật từ tệp (guardRules → guardFromFile) trước khi gửi
for (const op of ['case "send":', 'case "send_attachment":']) {
  const blk = src.slice(src.indexOf(op), src.indexOf('\n    case "', src.indexOf(op) + op.length));
  assert.ok(blk.indexOf("guardRules()") !== -1 && blk.indexOf("guardRules()") < blk.indexOf("api.sendMessage"), op + " phải nạp luật từ tệp (guardRules) trước khi gửi");
}

// ── lõi generic ──
assert.ok(!/["'`][0-9]{12,20}["'`]/.test(src), "sidecar.js không còn ID nhóm cứng");
assert.ok(!/so-sanh-|tong-hop|bao-cao-|\^[a-z]+-[a-z0-9-]+\\\.png/i.test(src), "sidecar.js không có tên nhóm / mẫu tên tệp của nơi dùng");
// Cấu hình thứ hai (khách khác, ID khác) → luật theo đúng bảng đó; nhóm của cấu hình kia không còn được bảo vệ
const C2 = loadGuard(JSON.stringify({ phien_ban: 1, nhom: { "-100555": { ten: "Kho", tep: ["^phieu-[0-9]+\\.pdf$"] } } }));
const g2 = (tid, paths, text, type = "group") => guardLoi({ thread_id: tid, type }, paths, text, C2);
assert.equal(g2("-100555", ["/x/phieu-12.pdf"], ""), null);
assert.ok(g2("-100555", ["/x/a.png"], ""), "tệp lạ vào nhóm Kho phải bị chặn");
assert.equal(g2(NHB, [P + "so-sanh-a1-a2.png"], "A1"), null, "khách khác: nhóm của cấu hình kia không được bảo vệ");
assert.equal(guardLoi({ thread_id: NHB, type: "group" }, [P + "so-sanh-a1-a2.png"], "A1"), null, "không có cấu hình → không chặn");
assert.throws(() => loadGuard('{"phien_ban":1,"nhom":{"1":{"ten":"x","tep":["("]}}}'), /./, "regex hỏng → ném lúc nạp");
assert.throws(() => loadGuard('{"phien_ban":2}'), /phien_ban/);

// guardFromFile: thiếu tệp → không chặn + có lời; tệp hỏng → chặn mọi tệp vào nhóm; sửa hỏng sau khi đã nạp tốt → giữ luật cũ
const os = require("node:os");
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "gg-"));
const f = path.join(dir, "group-guard.json");
let c = guardFromFile(f, fs);
assert.ok(c.loi && !c.hong && Object.keys(c.nhom).length === 0, "thiếu tệp → rỗng, có lời cảnh báo");
fs.writeFileSync(f, "{ hỏng");
c = guardFromFile(f, fs);
assert.ok(c.hong, "tệp hỏng ngay từ đầu → hong");
assert.ok(guardLoi({ thread_id: "-1", type: "group" }, ["/x/a.png"], "", c), "hong → chặn tệp vào nhóm");
assert.equal(guardLoi({ thread_id: "-1", type: "group" }, [], "chữ", c), null, "hong → chữ vẫn qua");
assert.equal(guardLoi({ thread_id: "9", type: "user" }, ["/x/a.png"], "", c), null, "hong → DM vẫn qua");
fs.writeFileSync(f, fs.readFileSync(FILE));
c = guardFromFile(f, fs);
assert.ok(!c.hong && Object.keys(c.nhom).length === Object.keys(CFG.nhom).length, "sửa tệp xong → nạp lại không cần khởi động lại");
assert.equal(guardFromFile(f, fs), c, "tệp không đổi → dùng lại bản đã biên dịch");
fs.writeFileSync(f, "{ hỏng lần hai, dài hơn");
c = guardFromFile(f, fs);
assert.ok(!c.hong && Object.keys(c.nhom).length === Object.keys(CFG.nhom).length && /giữ luật trước/.test(c.loi), "sửa hỏng sau khi đã tốt → giữ luật cũ");
// Không bật "bắt buộc": tệp bị xoá → không chặn (hành vi sản phẩm mặc định, khách chưa cần chốt chặn)
fs.rmSync(f);
c = guardFromFile(f, fs);
assert.ok(!c.hong && Object.keys(c.nhom).length === 0, "không bắt buộc + mất tệp → không chặn");

// ZALO_GROUP_GUARD_REQUIRED=1 — nơi dùng đã khai chốt chặn thì thiếu tệp KHÔNG được tắt chốt chặn lặng lẽ.
const f2 = path.join(dir, "bat-buoc.json");
c = guardFromFile(f2, fs, true);
assert.ok(c.hong && /bắt buộc/.test(c.loi), "bắt buộc + chưa từng có tệp → hong (chặn mọi tệp vào nhóm) + lời có chữ 'bắt buộc'");
assert.ok(guardLoi({ thread_id: "-1", type: "group" }, ["/x/a.png"], "", c), "bắt buộc + thiếu tệp → tệp vào nhóm bị chặn");
assert.equal(guardLoi({ thread_id: "9", type: "user" }, ["/x/a.png"], "", c), null, "bắt buộc + thiếu tệp → DM vẫn qua");
fs.writeFileSync(f2, fs.readFileSync(FILE));
c = guardFromFile(f2, fs, true);
assert.ok(!c.hong && Object.keys(c.nhom).length === Object.keys(CFG.nhom).length, "bắt buộc + có tệp → luật bình thường");
fs.rmSync(f2);
c = guardFromFile(f2, fs, true);
assert.ok(!c.hong && Object.keys(c.nhom).length === Object.keys(CFG.nhom).length && /bắt buộc/.test(c.loi), "bắt buộc + tệp bị xoá sau khi đã nạp tốt → giữ luật cũ, có lời");
assert.ok(guardLoi({ thread_id: NHB, type: "group" }, [P + "so-sanh-a1-a2.png"], "A1", c), "giữ luật cũ → Nhóm B vẫn được bảo vệ");
// guardRules truyền cờ từ env vào guardFromFile
assert.ok(/ZALO_GROUP_GUARD_REQUIRED/.test(src) && /guardFromFile\(GROUP_GUARD_FILE, fs, GROUP_GUARD_REQUIRED\)/.test(src),
  "guardRules đọc ZALO_GROUP_GUARD_REQUIRED và truyền vào guardFromFile");
fs.rmSync(dir, { recursive: true, force: true });
console.log("group guard test passed");
