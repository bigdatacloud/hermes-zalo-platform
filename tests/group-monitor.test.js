"use strict";
// Giám sát nhóm Zalo — phần sidecar: tệp đính kèm của tin, sự kiện nhóm, cổng chặn gửi vào nhóm "chỉ giám sát",
// bốn lệnh ĐỌC mới (list_groups / group_info_batch / group_members / pending_members). Chạy: node --test tests/group-monitor.test.js
// (cũng có trong `npm test`). Ba lớp: (1) hàm thuần của sidecar/group-monitor.js; (2) mã nhóm 19 chữ số đi qua ĐÚNG bản zca-js sidecar
// nạp; (3) sidecar.js THẬT chạy với zca-js giả — cổng chặn, bốn lệnh đọc, sự kiện nhóm, `tep` trong tin.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const zlib = require("node:zlib");
const Module = require("node:module");
const { spawn } = require("node:child_process");

const REPO = path.join(__dirname, "..");
const SIDECAR_DIR = path.join(REPO, "sidecar");
const GS = require(path.join(SIDECAR_DIR, "group-monitor.js"));
const { attachmentFromContent, groupEvent, effectiveFromFile, monitorBlockReason } = GS;
const patch = require(path.join(REPO, "scripts", "patch-zca-bigint.js"));

test("tên cũ sidecar/giam-sat.js chỉ là stub của group-monitor.js: cùng một đối tượng, tên cũ còn dùng được", () => {
  const stub = path.join(SIDECAR_DIR, "giam-sat.js");
  const legacy = require(stub);
  assert.equal(legacy, GS);
  const pairs = { tepTuNoiDung: "attachmentFromContent", suKienNhom: "groupEvent", hieuLucTuTep: "effectiveFromFile", chanGiamSat: "monitorBlockReason",
    kiemMa: "checkIds", idsNhom: "groupIds", nhomTuThongTin: "groupsFromInfo", hoSoThanhVien: "memberProfiles", choDuyet: "pendingMembers",
    idChuoi: "idString", TIEN_TO_THIEU_CAU_HINH: "MISSING_CONFIG_PREFIX", LY_DO_CHAN: "BLOCK_REASON" };
  for (const [oldName, newName] of Object.entries(pairs)) {
    assert.ok(GS[newName] !== undefined, `thiếu tên mới ${newName}`);
    assert.equal(legacy[oldName], GS[newName], `tên cũ ${oldName} phải là ${newName}`);
  }
  const src = fs.readFileSync(stub, "utf8");
  assert.ok(src.length < 800 && /module\.exports = require\("\.\/group-monitor\.js"\)/.test(src), "stub chỉ một dòng require");
  assert.equal(GS.BLOCK_REASON, "BLOCKED_BY_GIAM_SAT: nhóm chỉ giám sát, không gửi", "chữ lý do chặn KHÔNG đổi (adapter + log đọc nguyên văn)");
  assert.equal(GS.MISSING_CONFIG_PREFIX, "không có tệp");
});

const ID19 = "9000000000000000407";   // > 2^53: qua Number() thành 9000000000000000000

// ---- attachmentFromContent ------------------------------------------------------------------------------------------------------------
test("attachmentFromContent: tệp có params chuỗi", () => {
  assert.deepEqual(attachmentFromContent({ title: "Bang Luong T10.XLSX", href: "https://x", params: JSON.stringify({ fileExt: "xlsx", fileSize: "55000" }) }, "share.file"),
    { ten: "Bang Luong T10.XLSX", duoi: "xlsx", co: 55000 });
});

test("attachmentFromContent: thiếu params → đuôi từ tên; tin chữ → null", () => {
  assert.equal(attachmentFromContent({ title: "ban-ve.dwg" }, "share.file").duoi, "dwg");
  assert.equal(attachmentFromContent("chào", "webchat"), null);
});

test("attachmentFromContent: params dạng object, đuôi hạ thường bỏ dấu chấm, cỡ là số", () => {
  const r = attachmentFromContent({ title: "A.PDF", params: { fileExt: ".PDF", fileSize: 1234 } }, "share.file");
  assert.deepEqual(r, { ten: "A.PDF", duoi: "pdf", co: 1234 });
});

test("attachmentFromContent: params hỏng / cỡ rác → giữ phần còn đọc được, không ném lỗi", () => {
  assert.deepEqual(attachmentFromContent({ title: "a.xlsx", params: "{hỏng" }, "share.file"), { ten: "a.xlsx", duoi: "xlsx", co: null });
  assert.equal(attachmentFromContent({ title: "a.xlsx", params: JSON.stringify({ fileSize: "abc" }) }, "share.file").co, null);
  assert.equal(attachmentFromContent({ title: "a.xlsx", params: JSON.stringify({ fileSize: -5 }) }, "share.file").co, null);
  assert.deepEqual(attachmentFromContent(null, "share.file"), { ten: null, duoi: null, co: null }, "loại tệp mà nội dung rỗng vẫn là tệp");
  assert.deepEqual(attachmentFromContent("chuỗi lạ", "share.file"), { ten: null, duoi: null, co: null });
});

test("attachmentFromContent: tên không đuôi / đuôi dị → null (không đoán)", () => {
  assert.equal(attachmentFromContent({ title: "README" }, "share.file").duoi, null);
  assert.equal(attachmentFromContent({ title: ".gitignore" }, "share.file").duoi, null);
  assert.equal(attachmentFromContent({ title: "a.b c" }, "share.file").duoi, null);
  assert.equal(attachmentFromContent({ title: "x".repeat(40) + "." + "y".repeat(40) }, "share.file").duoi, null);
});

test("attachmentFromContent: ảnh / video / thoại — title là chú thích, KHÔNG phải tên tệp; cỡ + đuôi chỉ lấy từ params", () => {
  const anh = attachmentFromContent({ title: "Chú thích ảnh.docx", href: "https://f.zdn.vn/a.jpg", params: JSON.stringify({ width: 10, fileSize: "999", fileExt: "jpg" }) }, "chat.photo");
  assert.deepEqual(anh, { ten: null, duoi: "jpg", co: 999 });
  assert.deepEqual(attachmentFromContent({ title: "cap", params: JSON.stringify({ duration: 3000, fileSize: "7000000" }) }, "chat.video.msg"), { ten: null, duoi: null, co: 7000000 });
  assert.deepEqual(attachmentFromContent({ title: "", href: "https://x/v.aac", params: JSON.stringify({ duration: 3120 }) }, "chat.voice"), { ten: null, duoi: null, co: null });
});

test("attachmentFromContent: tin không phải tệp → null (sticker, liên kết, chữ, loại lạ)", () => {
  for (const loai of ["webchat", "chat.sticker", "chat.recommended", "chat.link", "chat.location.new", "", undefined, null]) {
    assert.equal(attachmentFromContent({ title: "a.pdf", href: "https://x" }, loai), null, String(loai));
  }
});

test("attachmentFromContent: KHÔNG mang đường tải (href có chữ ký) ra ngoài", () => {
  const r = attachmentFromContent({ title: "a.pdf", href: "https://f.zdn.vn/secret?sig=abc", thumb: "https://t", params: JSON.stringify({ fileExt: "pdf" }) }, "share.file");
  assert.deepEqual(Object.keys(r).sort(), ["co", "duoi", "ten"]);
  assert.ok(!JSON.stringify(r).includes("secret"));
});

// ---- groupEvent --------------------------------------------------------------------------------------------------------------
test("groupEvent: tài khoản được thêm vào nhóm", () => {
  const r = groupEvent({ type: "join", act: "join", threadId: "777", isSelf: true,
    data: { groupId: "777", groupName: "Tổ mới", sourceId: "9", updateMembers: [{ id: "5", dName: "trợ lý" }], time: 1 } }, "5");
  assert.equal(r.la_minh, true);
  assert.equal(r.group_id, "777");
  assert.deepEqual(r.nguoi_bi, [{ id: "5", ten: "trợ lý" }]);
  assert.equal(r.loai, "join");
  assert.equal(r.act, "join");
  assert.equal(r.group_name, "Tổ mới");
  assert.equal(r.nguoi_lam, "9");
  assert.equal(r.so_cho_duyet, null);
  assert.equal(typeof r.ts, "number");
});

test("groupEvent: xin vào nhóm — nguoi_bi từ uids, so_cho_duyet từ totalPending; zca đặt isSelf=false nhưng uids có mình → la_minh", () => {
  const r = groupEvent({ type: "join_request", act: "join_request", threadId: "777", isSelf: false,
    data: { uids: ["31", "32"], totalPending: 4, groupId: "777", time: "1760000000000" } }, "5");
  assert.equal(r.loai, "join_request");
  assert.deepEqual(r.nguoi_bi, [{ id: "31", ten: null }, { id: "32", ten: null }]);
  assert.equal(r.so_cho_duyet, 4);
  assert.equal(r.la_minh, false);
  assert.equal(r.nguoi_lam, null);
  assert.equal(r.ts, 1760000000000);
  assert.equal(groupEvent({ type: "join_request", act: "join_request", threadId: "777", isSelf: false, data: { uids: ["5"], totalPending: 1, groupId: "777" } }, "5").la_minh, true);
});

test("groupEvent: la_minh khi mình là người làm hoặc người bị (kể cả khi isSelf thiếu)", () => {
  const goc = { type: "remove_member", act: "remove_member", threadId: "777", data: { groupId: "777", sourceId: "9", updateMembers: [{ id: "5", dName: "Ai" }] } };
  assert.equal(groupEvent(goc, "5").la_minh, true, "bị đưa ra");
  assert.equal(groupEvent(goc, "6").la_minh, false);
  assert.equal(groupEvent(goc, "").la_minh, false, "không biết id của mình → không nhận nhầm");
  assert.equal(groupEvent({ ...goc, data: { ...goc.data, sourceId: "5", updateMembers: [{ id: "8" }] } }, "5").la_minh, true, "mình là người làm");
});

test("groupEvent: updateMembers là mảng chuỗi (accept_remind), thiếu tên → null; mục rác bị bỏ", () => {
  const r = groupEvent({ type: "accept_remind", act: "accept_remind", threadId: "7", isSelf: false,
    data: { groupId: "7", updateMembers: ["11", "12", null, { dName: "không id" }, { id: "13" }] } }, "5");
  assert.deepEqual(r.nguoi_bi, [{ id: "11", ten: null }, { id: "12", ten: null }, { id: "13", ten: null }]);
});

test("groupEvent: mã nhóm lấy từ data.groupId / group_id khi threadId thiếu; mã dạng BigNumber (toString) giữ đủ chữ số", () => {
  const bn = { toString: () => ID19 };
  assert.equal(groupEvent({ type: "update", act: "update", data: { groupId: bn, groupName: "A" } }, "5").group_id, ID19);
  assert.equal(groupEvent({ type: "remind_topic", act: "remind_topic", data: { group_id: "88" } }, "5").group_id, "88");
  const r = groupEvent({ type: "join", act: "join", threadId: bn, data: { groupId: bn, sourceId: bn, updateMembers: [{ id: bn, dName: "X" }] } }, ID19);
  assert.equal(r.group_id, ID19);
  assert.equal(r.nguoi_lam, ID19);
  assert.deepEqual(r.nguoi_bi, [{ id: ID19, ten: "X" }]);
  assert.equal(r.la_minh, true);
});

test("groupEvent: số JS đã mất chính xác (> 2^53) KHÔNG bao giờ thành mã nhóm → null", () => {
  assert.equal(groupEvent({ type: "join", act: "join", threadId: 9000000000000000407, data: { groupId: 9000000000000000407 } }, "5"), null);
  const r = groupEvent({ type: "join", act: "join", threadId: 9000000000000000407, data: { groupId: ID19, updateMembers: [] } }, "5");
  assert.equal(r.group_id, ID19, "threadId hỏng nhưng data.groupId là chuỗi đủ chữ số → dùng chuỗi");
});

test("groupEvent: dữ liệu rác → null, không ném lỗi", () => {
  for (const x of [null, undefined, 5, "x", {}, { type: "join" }, { type: "join", data: {} }, { type: 7, threadId: "1" }]) assert.equal(groupEvent(x, "5"), null);
});

test("groupEvent: ts về mili-giây (giây → ×1000, thiếu / rác → giờ hiện tại)", () => {
  const ev = (time) => ({ type: "update", act: "update", threadId: "7", data: { groupId: "7", time } });
  assert.equal(groupEvent(ev("1760000000000"), "5", 99).ts, 1760000000000);
  assert.equal(groupEvent(ev(1760000000), "5", 99).ts, 1760000000000);
  assert.equal(groupEvent(ev(undefined), "5", 99).ts, 99);
  assert.equal(groupEvent(ev("rác"), "5", 99).ts, 99);
  assert.equal(groupEvent(ev({ toString: () => "1760000000123" }), "5", 99).ts, 1760000000123);
});

// ---- monitorBlockReason -------------------------------------------------------------------------------------------------------------
test("monitorBlockReason: chặn nhóm chỉ giám sát, cho nhóm khác", () => {
  const hl = { chiGiamSat: new Set(["10"]), loi: null };
  assert.match(monitorBlockReason("10", hl), /^BLOCKED_BY_GIAM_SAT: nhóm chỉ giám sát, không gửi$/);
  assert.equal(monitorBlockReason("60", hl), null);
  assert.match(monitorBlockReason(10, hl), /^BLOCKED_BY_GIAM_SAT/, "mã nhóm dạng số nhỏ vẫn khớp");
  assert.equal(monitorBlockReason(undefined, hl), null);
  assert.equal(monitorBlockReason("10", null), null);
  assert.equal(monitorBlockReason("10", { chiGiamSat: new Set(), loi: "x" }), null);
});

// ---- effectiveFromFile ------------------------------------------------------------------------------------------------------------
const CH = path.join(path.sep, "gs-cfg", "giam-sat.json");
const THU_MUC = path.join(path.sep, "gs-data");
const HL = path.join(THU_MUC, "hieu-luc.json");
const config = (o = {}) => JSON.stringify({ phien_ban: 1, mac_dinh: "tat", thu_muc: THU_MUC, ...o });
const hieuLuc = (chi, o = {}) => JSON.stringify({ phien_ban: 1, luc: 1, giam_sat: chi, chi_giam_sat: chi, ...o });

/** fs giả: chỉ statSync + readFileSync; mỗi tệp {nd, mtimeMs, ino}; đếm số lần đọc nội dung. */
function fsGia(tep) {
  const f = { dem: { doc: 0, stat: 0 }, tep };
  const loiKhong = () => Object.assign(new Error("ENOENT"), { code: "ENOENT" });
  f.statSync = (p) => {
    f.dem.stat += 1;
    const t = f.tep[p];
    if (!t) throw loiKhong();
    return { mtimeMs: t.mtimeMs ?? 1000, size: Buffer.byteLength(t.nd), ino: t.ino ?? 7, ctimeMs: t.mtimeMs ?? 1000, isFile: () => true };
  };
  f.readFileSync = (p) => {
    f.dem.doc += 1;
    const t = f.tep[p];
    if (!t) throw loiKhong();
    return t.nd;
  };
  return f;
}
const ids = (hl) => [...hl.chiGiamSat].sort();

test("effectiveFromFile: hai tệp tốt → tập chỉ giám sát, không lỗi", () => {
  const f = fsGia({ [CH]: { nd: config() }, [HL]: { nd: hieuLuc(["10", "20"]) } });
  const r = effectiveFromFile(CH, f);
  assert.deepEqual(ids(r), ["10", "20"]);
  assert.equal(r.loi, null);
});

test("effectiveFromFile: thiếu giam-sat.json → không chặn, có lỗi; thiếu hieu-luc.json (chưa quét) → không chặn, có lỗi", () => {
  const a = effectiveFromFile(CH, fsGia({}));
  assert.equal(a.chiGiamSat.size, 0);
  assert.match(a.loi, /giam-sat\.json/);
  const b = effectiveFromFile(CH, fsGia({ [CH]: { nd: config() } }));
  assert.equal(b.chiGiamSat.size, 0);
  assert.match(b.loi, /hieu-luc\.json/);
});

test("effectiveFromFile: hieu-luc.json hỏng sau khi tốt → giữ bản cũ; sửa tốt → nạp lại", () => {
  const f = fsGia({ [CH]: { nd: config() }, [HL]: { nd: hieuLuc(["10"]), mtimeMs: 1 } });
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["10"]);
  f.tep[HL] = { nd: "{", mtimeMs: 2 };
  const hong = effectiveFromFile(CH, f);
  assert.deepEqual(ids(hong), ["10"], "JSON hỏng → vẫn có 10");
  assert.match(hong.loi, /hieu-luc\.json/);
  f.tep[HL] = { nd: JSON.stringify({ phien_ban: 2, chi_giam_sat: ["99"] }), mtimeMs: 3 };
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["10"], "sai phien_ban → vẫn có 10");
  f.tep[HL] = { nd: JSON.stringify({ phien_ban: 1, chi_giam_sat: ["abc"] }), mtimeMs: 4 };
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["10"], "mã không phải chữ số → vẫn có 10");
  f.tep[HL] = { nd: JSON.stringify({ phien_ban: 1, chi_giam_sat: "10" }), mtimeMs: 5 };
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["10"], "chi_giam_sat không phải mảng → vẫn có 10");
  f.tep[HL] = { nd: hieuLuc(["30"]), mtimeMs: 6 };
  const tot = effectiveFromFile(CH, f);
  assert.deepEqual(ids(tot), ["30"]);
  assert.equal(tot.loi, null);
});

test("effectiveFromFile: hieu-luc.json BIẾN MẤT sau khi tốt → vẫn chặn theo bản đã nạp; tệp trở lại thì nạp lại", () => {
  const f = fsGia({ [CH]: { nd: config() }, [HL]: { nd: hieuLuc(["10"]), mtimeMs: 1 } });
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["10"]);
  delete f.tep[HL];
  const mat = effectiveFromFile(CH, f);
  assert.deepEqual(ids(mat), ["10"], "xoá nhầm thư mục dữ liệu không được mở cổng");
  assert.match(mat.loi, /hieu-luc\.json/);
  f.tep[HL] = { nd: hieuLuc(["30"]), mtimeMs: 1 };   // cùng mtime / cỡ / inode với bản cũ nhưng đã bị gỡ khỏi bộ nhớ → phải đọc lại
  const tro = effectiveFromFile(CH, f);
  assert.deepEqual(ids(tro), ["30"]);
  assert.equal(tro.loi, null);
});

test("effectiveFromFile: hỏng TRƯỚC khi có bản tốt → không chặn", () => {
  const f = fsGia({ [CH]: { nd: config() }, [HL]: { nd: "{" } });
  const r = effectiveFromFile(CH, f);
  assert.equal(r.chiGiamSat.size, 0);
  assert.match(r.loi, /hỏng/);
});

test("effectiveFromFile: giam-sat.json hỏng sau khi tốt → giữ danh sách; xoá giam-sat.json = công tắc tắt (như phía Python)", () => {
  const f = fsGia({ [CH]: { nd: config(), mtimeMs: 1 }, [HL]: { nd: hieuLuc(["10"]) } });
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["10"]);
  f.tep[CH] = { nd: "{dở dang", mtimeMs: 2 };
  const hong = effectiveFromFile(CH, f);
  assert.deepEqual(ids(hong), ["10"]);
  assert.match(hong.loi, /giam-sat\.json/);
  f.tep[CH] = { nd: JSON.stringify({ phien_ban: 1, mac_dinh: "tat", thu_muc: "tuong/doi" }), mtimeMs: 3 };
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["10"], "thu_muc tương đối = sai lược đồ → giữ");
  delete f.tep[CH];
  const tat = effectiveFromFile(CH, f);
  assert.equal(tat.chiGiamSat.size, 0, "xoá tệp cấu hình → thôi chặn");
  assert.match(tat.loi, /giam-sat\.json/);
  f.tep[CH] = { nd: config(), mtimeMs: 9 };
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["10"], "tệp trở lại → nạp lại");
});

test("effectiveFromFile: khoá cấu hình viết theo tên mới (version / directory) đọc như tên cũ; cả hai cách viết cùng có = hỏng", () => {
  const f = fsGia({ [CH]: { nd: JSON.stringify({ version: 1, default: "off", directory: THU_MUC }), mtimeMs: 1 }, [HL]: { nd: hieuLuc(["10"]) } });
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["10"], "version + directory = phien_ban + thu_muc");
  f.tep[CH] = { nd: JSON.stringify({ version: 1, phien_ban: 1, directory: THU_MUC }), mtimeMs: 2 };
  const kep = effectiveFromFile(CH, f);
  assert.deepEqual(ids(kep), ["10"], "tệp hỏng sau khi tốt → giữ danh sách");
  assert.match(kep.loi, /hai cách viết/);
  f.tep[CH] = { nd: JSON.stringify({ version: 1, directory: THU_MUC, thu_muc: THU_MUC }), mtimeMs: 3 };
  assert.match(effectiveFromFile(CH, f).loi, /hai cách viết/, "directory + thu_muc cùng có");
  f.tep[CH] = { nd: JSON.stringify({ version: 2, directory: THU_MUC }), mtimeMs: 4 };
  assert.match(effectiveFromFile(CH, f).loi, /phien_ban phải là 1/, "version sai");
});

test("effectiveFromFile: đổi thu_muc → bỏ danh sách của thư mục cũ", () => {
  const moi = path.join(path.sep, "gs-moi");
  const f = fsGia({ [CH]: { nd: config(), mtimeMs: 1 }, [HL]: { nd: hieuLuc(["10"]) }, [path.join(moi, "hieu-luc.json")]: { nd: hieuLuc(["77"]) } });
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["10"]);
  f.tep[CH] = { nd: config({ thu_muc: moi }), mtimeMs: 2 };
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["77"]);
});

test("effectiveFromFile: nhớ theo (mtime, cỡ, inode) — tệp không đổi thì KHÔNG đọc lại; đổi một trong ba thì đọc lại", () => {
  const f = fsGia({ [CH]: { nd: config() }, [HL]: { nd: hieuLuc(["10"]), mtimeMs: 5, ino: 1 } });
  effectiveFromFile(CH, f);
  const doc0 = f.dem.doc;
  for (let i = 0; i < 50; i += 1) effectiveFromFile(CH, f);
  assert.equal(f.dem.doc, doc0, "50 lần gọi nóng không đọc lại nội dung");
  f.tep[HL] = { nd: hieuLuc(["20"]), mtimeMs: 5, ino: 2 };   // os.replace đổi inode — cùng cỡ byte, cùng mtime vẫn phải thấy
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["20"], "đổi inode (thay nguyên tử, cùng cỡ) → đọc lại");
  f.tep[HL] = { nd: hieuLuc(["30"]), mtimeMs: 6, ino: 2 };
  assert.deepEqual(ids(effectiveFromFile(CH, f)), ["30"], "đổi mtime → đọc lại");
});

test("effectiveFromFile: bản hỏng chỉ đọc MỘT lần, không đọc lại mỗi lệnh gửi", () => {
  const f = fsGia({ [CH]: { nd: config() }, [HL]: { nd: "{", mtimeMs: 2 } });
  effectiveFromFile(CH, f);
  const doc0 = f.dem.doc;
  for (let i = 0; i < 20; i += 1) effectiveFromFile(CH, f);
  assert.equal(f.dem.doc, doc0);
});

test("effectiveFromFile: trạng thái tách theo fs / theo tệp (hai nơi dùng không lẫn nhau)", () => {
  const a = fsGia({ [CH]: { nd: config() }, [HL]: { nd: hieuLuc(["10"]) } });
  const b = fsGia({ [CH]: { nd: config() }, [HL]: { nd: hieuLuc(["20"]) } });
  assert.deepEqual(ids(effectiveFromFile(CH, a)), ["10"]);
  assert.deepEqual(ids(effectiveFromFile(CH, b)), ["20"]);
});

test("effectiveFromFile: fs thật — thay nguyên tử hieu-luc.json giữa hai lần gọi", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "gs-hl-"));
  try {
    const ch = path.join(tmp, "giam-sat.json");
    const thu = path.join(tmp, "du-lieu");
    fs.mkdirSync(thu);
    fs.writeFileSync(ch, JSON.stringify({ phien_ban: 1, mac_dinh: "tat", thu_muc: thu }));
    fs.writeFileSync(path.join(thu, "hieu-luc.json"), hieuLuc(["10"]));
    assert.deepEqual(ids(effectiveFromFile(ch, fs)), ["10"]);
    const tam = path.join(thu, ".hieu-luc.tmp");
    fs.writeFileSync(tam, hieuLuc(["20"]));
    fs.renameSync(tam, path.join(thu, "hieu-luc.json"));
    assert.deepEqual(ids(effectiveFromFile(ch, fs)), ["20"]);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

// ---- bốn hàm thuần của lệnh đọc ------------------------------------------------------------------------------------------------
test("groupsFromInfo: thành viên từ memVerList (cắt hậu tố _phiên bản ở dấu gạch dưới CUỐI), memberIds / currentMems rỗng vẫn đúng", () => {
  const r = GS.groupsFromInfo({ gridInfoMap: {
    [ID19]: { name: "Đội Mua", totalMember: 3, creatorId: "9", adminIds: ["5", "7"], memVerList: ["5_0", `${ID19}_12`, "11"], memberIds: [], currentMems: [] },
    "20": { groupName: "Kho", totalMember: "2", creatorId: 9, adminIds: null },
  } });
  assert.deepEqual(r[ID19], { ten: "Đội Mua", so_thanh_vien: 3, nguoi_lap: "9", quan_tri: ["5", "7"], thanh_vien: ["5", ID19, "11"] });
  assert.deepEqual(r["20"], { ten: "Kho", so_thanh_vien: 2, nguoi_lap: "9", quan_tri: [], thanh_vien: [] });
  assert.deepEqual(GS.groupsFromInfo(null), {});
});

test("groupsFromInfo: số mất chính xác trong danh sách bị bỏ, không thành id sai", () => {
  const r = GS.groupsFromInfo({ gridInfoMap: { "1": { name: "A", totalMember: 2, creatorId: 9000000000000000407, adminIds: [9000000000000000407, "5"], memVerList: ["5_1"] } } });
  assert.equal(r["1"].nguoi_lap, "");
  assert.deepEqual(r["1"].quan_tri, ["5"]);
});

test("memberProfiles: khoá theo id của hồ sơ, hậu tố _n ở khoá chỉ là dự phòng; tên = displayName rồi zaloName", () => {
  const r = GS.memberProfiles({ profiles: {
    "31": { id: "31", displayName: "Lan", zaloName: "lan.z" },
    "32_0": { displayName: "", zaloName: "Minh Z" },
    "33": { id: "33_0", displayName: "Hà" },
    "34": null,
  } });
  assert.deepEqual(r, { "31": { ten: "Lan" }, "32": { ten: "Minh Z" }, "33": { ten: "Hà" } }, "hồ sơ rỗng (null) bị bỏ");
  assert.deepEqual(GS.memberProfiles(undefined), {});
});

test("groupIds / pendingMembers / checkIds", () => {
  assert.deepEqual(GS.groupIds({ version: "1", gridVerMap: { [ID19]: "3", "20": "1", "rác": "1" } }).sort(), ["20", ID19]);
  assert.deepEqual(GS.groupIds(null), []);
  assert.deepEqual(GS.pendingMembers({ time: 1, users: [{ uid: "31", dpn: "Lan" }, { uid: "x" }, { uid: "32" }] }), [{ uid: "31", ten: "Lan" }, { uid: "32", ten: "" }]);
  assert.deepEqual(GS.checkIds(["1", 2, ID19], 3, "ids"), ["1", "2", ID19]);
  assert.throws(() => GS.checkIds("1", 3, "ids"), /ids/);
  assert.throws(() => GS.checkIds([], 3, "ids"), /ids/);
  assert.throws(() => GS.checkIds(["1", "2", "3", "4"], 3, "ids"), /tối đa 3/);
  assert.throws(() => GS.checkIds(["1", "abc"], 3, "ids"), /ids/);
  assert.throws(() => GS.checkIds([9000000000000000407], 3, "ids"), /ids/, "số JS mất chính xác bị từ chối");
});

// ---- chỉ lệnh ĐỌC: sidecar không được gọi lệnh ghi nào của zca-js ----------------------------------------------------------------
// Danh sách = "Global Constraints" của kế hoạch B1 / thiết kế §6.5. Quét theo TỪ NGUYÊN (không chỉ `.tên(`): bắt cả api["tên"], rút gọn
// `const { tên } = api`, đổi tên bí danh. Tên các lệnh này không được xuất hiện ở BẤT KỲ chỗ nào trong hai tệp sidecar, kể cả chú thích.
const { phamLenhGhi } = require("./lenh-ghi-zca.js");

test("sidecar không gọi lệnh ghi nào của zca-js (sidecar.js + group-monitor.js)", () => {
  for (const ten of ["sidecar.js", "group-monitor.js"]) {
    const src = fs.readFileSync(path.join(SIDECAR_DIR, ten), "utf8");
    assert.deepEqual(phamLenhGhi(src), [], `${ten} nhắc tới lệnh ghi của zca-js — nhóm Zalo chỉ được ĐỌC (thiết kế giám sát nhóm §6.5); cần lệnh ghi thì phải xin người vận hành duyệt riêng`);
  }
});

test("bộ quét lệnh ghi tự nó nhạy (thử bằng mẫu xấu)", () => {
  assert.deepEqual(phamLenhGhi("await api.addUserToGroup(x, g);"), ["addUserToGroup"]);
  assert.deepEqual(phamLenhGhi('api["leaveGroup"](g)'), ["leaveGroup"]);
  assert.deepEqual(phamLenhGhi("const { undo: u } = api;"), ["undo"]);
  assert.deepEqual(phamLenhGhi("const x = api.getGroupInfo(g);"), []);
});

// ---- mã nhóm 19 chữ số đi qua ĐÚNG bản zca-js mà sidecar nạp ---------------------------------------------------------------------
// sidecar.js `require("zca-js")` → theo `exports.require` của zca-js 2.1.2 là bản CJS (dist/cjs/index.cjs), KHÔNG phải bản ESM mà
// scripts/patch-zca-bigint.js trước vá. Hai chỗ làm tròn mã nhóm khi Zalo gửi số trần (không để trong dấu nháy): khung
// encrypt=0 (utils: JSON.parse) và `control.content.data` là chuỗi JSON (listen: JSON.parse) — cả sau khi khung ngoài đã giải mã bằng JSONBig.
const ZCA_MAIN = require.resolve("zca-js", { paths: [SIDECAR_DIR] });
const ZCA_DIST = path.dirname(ZCA_MAIN).replace(/[\\/]cjs$/, "");
const REL = path.relative(ZCA_DIST, ZCA_MAIN).split(path.sep).join("/");   // "cjs/index.cjs" hoặc "index.js"
const BAN_CJS = REL.startsWith("cjs/");
const REL_UTILS = BAN_CJS ? "cjs/utils.cjs" : "utils.js";
const REL_LISTEN = BAN_CJS ? "cjs/apis/listen.cjs" : "apis/listen.js";

test("bigint: scripts/patch-zca-bigint.js nhắm đúng bản zca-js mà sidecar nạp", () => {
  const cacTep = patch.PATCHES.map((v) => v.tep);
  assert.ok(cacTep.includes(REL_UTILS), `bản sidecar nạp (${REL}) dùng ${REL_UTILS} — patch phải vá tệp này; có: ${cacTep.join(", ")}`);
  assert.ok(cacTep.includes(REL_LISTEN), `bản sidecar nạp dùng ${REL_LISTEN} — patch phải vá tệp này; có: ${cacTep.join(", ")}`);
});

test("bigint: mọi quy tắc tìm thấy mỏ neo trong tệp zca-js thật đang cài (đổi bản zca-js sẽ đỏ ở đây, không đợi tới npm ci)", () => {
  for (const v of patch.PATCHES) {
    const goc = fs.readFileSync(path.join(ZCA_DIST, v.tep), "utf8");
    const r = patch.patchSource(v.tep, goc);
    assert.ok(r.trang_thai === "vua_va" || r.trang_thai === "da_va", `${v.tep}: ${r.trang_thai}`);
    assert.ok(patch.patchSource(v.tep, r.out).trang_thai === "da_va", `${v.tep}: chạy lần hai phải là đã vá (idempotent)`);
  }
});

test("bigint: layout lạ → từ chối vá mù (fail closed)", () => {
  assert.throws(() => patch.patchSource(REL_UTILS, "// tệp đổi hẳn\nmodule.exports = {};"), /mỏ neo|anchor|layout/i);
});

const khung = (cmd, sub, body) => {
  const h = Buffer.alloc(4);
  h[0] = 1;
  h.writeUInt16LE(cmd, 1);
  h[3] = sub;
  return Buffer.concat([h, Buffer.from(body, "utf8")]);
};

/** Nạp utils + listen của bản zca-js thật (qua `transform` nguồn, mặc định giữ nguyên), `ws` giả — không mạng. Trả { Listener, ws }. */
function napListener(vaUtils, vaListen) {
  const utilsFile = path.join(ZCA_DIST, REL_UTILS);
  const listenFile = path.join(ZCA_DIST, REL_LISTEN);
  const wsFile = require.resolve("ws", { paths: [path.dirname(ZCA_MAIN)] });
  const sach = () => { for (const k of [utilsFile, listenFile, wsFile]) delete require.cache[k]; };
  sach();
  const dsws = [];
  class WsGia { constructor() { dsws.push(this); } close() {} terminate() {} send() {} }
  require.cache[wsFile] = { id: wsFile, filename: wsFile, loaded: true, exports: WsGia };
  const nap = (file, bien) => {
    const m = new Module(file, null);
    m.filename = file;
    m.paths = Module._nodeModulePaths(path.dirname(file));
    m._compile(bien(fs.readFileSync(file, "utf8")), file);
    m.loaded = true;
    require.cache[file] = m;
    return m.exports;
  };
  nap(utilsFile, vaUtils);
  const { Listener } = nap(listenFile, vaListen);
  return { Listener, dsws, sach };
}

async function nhanSuKien(boVa, ma, mau) {
  const { Listener, dsws, sach } = napListener(...boVa);
  try {
    const ctx = { cookie: { getCookieStringSync: () => "c" }, userAgent: "ua", API_VERSION: 1, API_TYPE: 30, uid: "5", options: { selfListen: true },
      settings: { features: { socket: { retries: {}, close_and_retry_codes: [], rotate_error_codes: [], ping_interval: 1e9 } } } };
    const l = new Listener(ctx, ["wss://127.0.0.1:1/ws"]);
    l.on("error", () => {});
    const got = [];
    l.on("group_event", (e) => got.push(e));
    l.start();
    const gd = `{"groupId":${ID19},"groupName":"X","sourceId":"9","updateMembers":[{"id":"5","dName":"H"}],"time":"1760000000000"}`;
    const trong = mau === "chuoi"
      ? `{"data":{"controls":[{"content":{"act_type":"group","act":"join","data":${JSON.stringify(gd)}}}]}}`
      : `{"data":{"controls":[{"content":{"act_type":"group","act":"join","data":${gd}}}]}}`;
    const data = ma === 0 ? trong : zlib.deflateSync(Buffer.from(trong)).toString("base64");
    await dsws[0].onmessage({ data: khung(601, 0, JSON.stringify({ encrypt: ma, data })) });
    assert.equal(got.length, 1, "phải ra đúng một group_event");
    return got[0];
  } finally {
    sach();
  }
}
// Hai bộ nguồn: ĐÃ VÁ (vá trong bộ nhớ; đã vá sẵn thì giữ) và CHƯA VÁ (gỡ bản vá nếu đã có) — kết quả không phụ thuộc node_modules đã chạy
// postinstall hay chưa. Không bao giờ ghi vào node_modules.
const CHUA_VA = [
  (s) => s.replace(/(if \(encryptType === 0\)\s*return )JSONBig\.parse\(rawData\)/, "$1JSON.parse(rawData)"),
  (s) => s.replace(/(const groupEventData = typeof control\.content\.data == "string"\s*\?\s*)JSONBig\.parse\(control\.content\.data\)/, "$1JSON.parse(control.content.data)"),
];
const VA_DU = [(s) => patch.patchSource(REL_UTILS, s).out, (s) => patch.patchSource(REL_LISTEN, s).out];

const KICH_BAN = [
  { ten: "khung encrypt=0, content.data là chuỗi JSON", ma: 0, mau: "chuoi", matKhiChuaVa: true },
  { ten: "khung encrypt=0, content.data là object", ma: 0, mau: "object", matKhiChuaVa: true },
  { ten: "khung mã hoá (encrypt=1), content.data là chuỗi JSON", ma: 1, mau: "chuoi", matKhiChuaVa: true },
  { ten: "khung mã hoá (encrypt=1), content.data là object", ma: 1, mau: "object", matKhiChuaVa: false },
];
for (const k of KICH_BAN) {
  test(`groupEvent: mã 19 chữ số KHÔNG nháy qua đúng bản zca-js sidecar nạp — ${k.ten}`, async () => {
    const ev = await nhanSuKien(VA_DU, k.ma, k.mau);
    const r = groupEvent(ev, "5");
    assert.ok(r, "sự kiện phải đọc được");
    assert.equal(r.group_id, ID19, "mã nhóm giữ đủ 19 chữ số");
    assert.equal(r.la_minh, true);
    assert.deepEqual(r.nguoi_bi, [{ id: "5", ten: "H" }]);
    assert.equal(r.nguoi_lam, "9");
  });
  test(`bigint (chứng minh bộ thử nhạy): bản CHƯA vá ${k.matKhiChuaVa ? "làm tròn" : "vẫn đúng"} — ${k.ten}`, async () => {
    const ev = await nhanSuKien(CHUA_VA, k.ma, k.mau);
    const r = groupEvent(ev, "5");
    if (k.matKhiChuaVa) {
      assert.equal(typeof ev.threadId, "number", "zca-js chưa vá đưa mã nhóm ra dạng số");
      assert.notEqual(String(ev.threadId), ID19, "…và số đó đã mất chữ số cuối");
      assert.equal(r, null, "groupEvent thà bỏ sự kiện còn hơn phát mã nhóm sai");
    } else {
      assert.equal(r.group_id, ID19);
    }
  });
}

test("bigint: applyToDist trên bản sao tạm — vá đủ bốn tệp, chạy lần hai không đổi, không đụng node_modules", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zca-dist-"));
  try {
    for (const v of patch.PATCHES) {
      fs.mkdirSync(path.dirname(path.join(tmp, v.tep)), { recursive: true });
      fs.copyFileSync(path.join(ZCA_DIST, v.tep), path.join(tmp, v.tep));
    }
    const lan1 = patch.applyToDist(tmp, fs);
    assert.ok(lan1.every((x) => x.trang_thai === "vua_va" || x.trang_thai === "da_va"));
    const sau1 = patch.PATCHES.map((v) => fs.readFileSync(path.join(tmp, v.tep), "utf8"));
    const lan2 = patch.applyToDist(tmp, fs);
    assert.ok(lan2.every((x) => x.trang_thai === "da_va"), "lần hai: đã vá hết");
    assert.deepEqual(patch.PATCHES.map((v) => fs.readFileSync(path.join(tmp, v.tep), "utf8")), sau1);
    for (const s of sau1) assert.match(s, /JSONBig\.parse/);
    fs.rmSync(path.join(tmp, REL_LISTEN));
    assert.throws(() => patch.applyToDist(tmp, fs), /listen/);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("bigint: chạy scripts/patch-zca-bigint.js (như postinstall) trên bản sao — lần một vá, lần hai báo đã vá, layout lạ thì thoát lỗi", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zca-cli-"));
  try {
    // cây mini như một lần cài: scripts/, sidecar/zca-bigint.js, tests/bigint-patch.test.js, node_modules/zca-js (bản CHƯA vá — gỡ bản vá nếu cài sẵn)
    for (const d of ["scripts", "sidecar", "tests"]) fs.mkdirSync(path.join(tmp, d));
    fs.copyFileSync(path.join(REPO, "scripts", "patch-zca-bigint.js"), path.join(tmp, "scripts", "patch-zca-bigint.js"));
    fs.copyFileSync(path.join(SIDECAR_DIR, "zca-bigint.js"), path.join(tmp, "sidecar", "zca-bigint.js"));
    fs.copyFileSync(path.join(REPO, "tests", "bigint-patch.test.js"), path.join(tmp, "tests", "bigint-patch.test.js"));
    const goiZca = path.join(tmp, "node_modules", "zca-js");
    const dist = path.join(goiZca, "dist");
    fs.mkdirSync(goiZca, { recursive: true });
    fs.copyFileSync(path.join(path.dirname(ZCA_DIST), "package.json"), path.join(goiZca, "package.json"));
    for (const tep of [...patch.PATCHES.map((v) => v.tep), "cjs/index.cjs"]) {
      fs.mkdirSync(path.dirname(path.join(dist, tep)), { recursive: true });
      fs.copyFileSync(path.join(ZCA_DIST, tep), path.join(dist, tep));
    }
    for (const v of patch.PATCHES) {
      const f = path.join(dist, v.tep);
      fs.writeFileSync(f, v.tep.includes("utils") ? CHUA_VA[0](fs.readFileSync(f, "utf8")) : CHUA_VA[1](fs.readFileSync(f, "utf8")));
    }
    const chayNode = (...tham) => require("node:child_process").spawnSync(process.execPath, tham, { encoding: "utf8" });
    const chay = () => chayNode(path.join(tmp, "scripts", "patch-zca-bigint.js"));
    const chayTest = () => chayNode(path.join(tmp, "tests", "bigint-patch.test.js"));
    const truoc = chayTest();
    assert.notEqual(truoc.status, 0, "bản cài chưa vá: tests/bigint-patch.test.js phải ĐỎ");
    assert.match(truoc.stderr, /patch-zca-bigint\.js/, "…và nói rõ phải chạy lệnh nào");
    const a = chay();
    assert.equal(a.status, 0, a.stderr);
    assert.equal((a.stdout.match(/— applied/g) || []).length, patch.PATCHES.length, "lần đầu: đủ bốn dòng applied — " + a.stdout);
    assert.deepEqual(patch.checkPatched(dist, fs).map((x) => x.trang_thai), patch.PATCHES.map(() => "da_va"));
    const sau = chayTest();
    assert.equal(sau.status, 0, "sau khi chạy patch: tests/bigint-patch.test.js phải XANH — " + sau.stderr);
    assert.match(sau.stdout, /bigint decoder patch test passed/);
    const b = chay();
    assert.equal(b.status, 0, b.stderr);
    assert.equal((b.stdout.match(/already applied/g) || []).length, patch.PATCHES.length, b.stdout);
    fs.writeFileSync(path.join(dist, ...REL_LISTEN.split("/")), "// layout lạ\n");
    const c = chay();
    assert.notEqual(c.status, 0, "layout lạ → thoát mã khác 0 (npm ci thất bại to)");
    assert.match(c.stderr, /listen/);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

// ---- tự kiểm bản vá bigint (sidecar phát MỘT cảnh báo `giám sát:` lúc gateway nối khi zca-js đang nạp chưa vá) ------------------------
/** Dựng bốn tệp đích của patch vào thư mục dist tạm: "da_va" (vá trong bộ nhớ) hoặc "chua_va" (gỡ bản vá nếu cài sẵn). Không đụng node_modules. */
function dungDistTam(dist, trangThai) {
  for (const v of patch.PATCHES) {
    const goc = fs.readFileSync(path.join(ZCA_DIST, v.tep), "utf8");
    const ra = trangThai === "da_va" ? patch.patchSource(v.tep, goc).out : (v.tep.includes("utils") ? CHUA_VA[0](goc) : CHUA_VA[1](goc));
    fs.mkdirSync(path.dirname(path.join(dist, v.tep)), { recursive: true });
    fs.writeFileSync(path.join(dist, v.tep), ra);
  }
}

test("bigintWarning: đã vá → null; chưa vá → MỘT câu bắt đầu 'giám sát:' nêu tệp thiếu + lệnh vá; không có tệp đích nào → im", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zca-chk-"));
  try {
    const da = path.join(tmp, "da", "dist");
    const chua = path.join(tmp, "chua", "dist");
    dungDistTam(da, "da_va");
    dungDistTam(chua, "chua_va");
    assert.equal(patch.bigintWarning(da, fs), null);
    assert.deepEqual(patch.checkPatched(da, fs).map((x) => x.trang_thai), patch.PATCHES.map(() => "da_va"));
    const msg = patch.bigintWarning(chua, fs);
    assert.match(msg, /^giám sát: /);
    for (const v of patch.PATCHES) assert.ok(msg.includes(v.tep), `câu cảnh báo nêu ${v.tep}`);
    assert.match(msg, /patch-zca-bigint\.js/);
    assert.match(msg, /bỏ|BỎ/);
    assert.equal(patch.bigintWarning(path.join(tmp, "khong-co"), fs), null, "không phải bố cục zca-js → không kiểm được thì không kêu");
    fs.writeFileSync(path.join(chua, ...REL_LISTEN.split("/")), "// layout lạ\n");
    assert.match(patch.bigintWarning(chua, fs), new RegExp(REL_LISTEN.replace(".", "\\."), "i"), "layout lạ cũng cảnh báo (không xác nhận được là đã vá)");
    // một nửa: chỉ bản ESM còn tệp (bản vendored dự phòng) và chưa vá → vẫn cảnh báo
    const nua = path.join(tmp, "nua", "dist");
    dungDistTam(nua, "chua_va");
    fs.rmSync(path.join(nua, "cjs"), { recursive: true });
    const m2 = patch.bigintWarning(nua, fs);
    assert.match(m2, /^giám sát: /);
    assert.ok(!m2.includes("cjs/"), "tệp thiếu không bị kể là chưa vá");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("loadedDist: bản CJS (dist/cjs/index.cjs) → dist; bản ESM (dist/index.js) → dist; resolve lỗi → dùng bản dự phòng", () => {
  const d = path.join(path.sep, "x", "zca-js", "dist");
  assert.equal(patch.loadedDist(() => path.join(d, "cjs", "index.cjs")), d);
  assert.equal(patch.loadedDist(() => path.join(d, "index.js")), d);
  assert.equal(patch.loadedDist(() => { throw new Error("not found"); }, path.join(d, "index.js")), d);
  assert.throws(() => patch.loadedDist(() => { throw new Error("not found"); }), /not found/);
  assert.equal(patch.loadedDist((ten) => require.resolve(ten, { paths: [SIDECAR_DIR] })), ZCA_DIST, "cùng cách giải với sidecar.js");
});

// ---- sidecar.js THẬT với zca-js giả ------------------------------------------------------------------------------------------------
const ZCA_GIA = `"use strict";
const fs = require("node:fs");
const { EventEmitter } = require("node:events");
const ThreadType = { User: 0, Group: 1 };
const GHI = process.env.GS_E2E_CALLS;
const ghi = (ten, ...tham) => fs.appendFileSync(GHI, JSON.stringify({ ten, tham }) + "\\n");
const khongKetNoi = (m) => Object.assign(new Error(m), { code: 166 });
class Listener extends EventEmitter {
  ctx = { settings: { features: { socket: { ping_interval: 180000 } } } };
  onConnected(cb) { this._con = cb; } onClosed(cb) { this._clo = cb; } onError(cb) { this._err = cb; } onMessage(cb) { this._msg = cb; }
  start() {
    setTimeout(() => {
      this._con();
      const bn = { toString: () => "9000000000000000407" };
      this.emit("group_event", { type: "join", act: "join", threadId: bn, isSelf: true,
        data: { groupId: bn, groupName: "Tổ mới", sourceId: "9", updateMembers: [{ id: "999", dName: "trợ lý" }], time: "1760000000000" } });
      const tin = (id, msgType, content) => ({ type: 1, isGroup: true, isSelf: false, threadId: "8000000000000000314",
        data: { uidFrom: "123", idTo: "8000000000000000314", msgId: id, msgType, dName: "An", content, ts: "1760000000000" } });
      this._msg(tin("m1", "share.file", { title: "Bang Luong T10.XLSX", href: "https://x/y?sig=1", params: JSON.stringify({ fileExt: "xlsx", fileSize: "55000" }) }));
      this._msg(tin("m2", "webchat", "xin chào"));
    }, 40);
    return new Promise(() => {});
  }
  stop() { if (this.stopped) return; this.stopped = true; if (this._clo) this._clo(1000, "stop"); }
  requestOldMessages(type) { setImmediate(() => this.emit("old_messages", [], type)); }
}
class Zalo {
  async login() {
    return { listener: new Listener(), fetchAccountInfo: async () => ({ profile: { userId: "999" } }), getOwnId: () => "999", getContext: () => ({}),
      sendMessage: async (content, threadId) => { ghi("sendMessage", threadId, content.msg); return { message: { msgId: "z1" }, attachment: [] }; },
      sendTypingEvent: async (threadId) => { ghi("sendTypingEvent", threadId); },
      getAllGroups: async () => { ghi("getAllGroups"); return JSON.parse('{"version":"1","gridVerMap":{"9000000000000000407":"3","100000000000000001":"1"}}'); },
      getGroupInfo: async (ids) => { ghi("getGroupInfo", ids); const m = {}; for (const id of ids) m[id] = { name: "Tổ " + id, totalMember: 3, creatorId: "9", adminIds: ["5"], memVerList: ["5_1", "9_2", "11_0"], memberIds: [], currentMems: [] }; return { removedsGroup: [], unchangedsGroup: [], gridInfoMap: m }; },
      getGroupMembersInfo: async (ids) => { ghi("getGroupMembersInfo", ids); const p = {}; for (const id of ids) p[id] = { id, displayName: "Tên " + id, zaloName: "z" + id }; return { profiles: p, unchangeds_profile: [] }; },
      getPendingGroupMembers: async (id) => { ghi("getPendingGroupMembers", id); if (id === "200") throw khongKetNoi("Bạn không có quyền"); return { time: 1, users: [{ uid: "31", dpn: "Lan", avatar: "", user_submit: null }] }; },
    };
  }
}
module.exports = { Zalo, ThreadType };
`;

class SidecarThat {
  constructor(tmp, { role = "gateway", listen = false, giaCachMs = "0", datEnvGiamSat = true, monitorEnvPath = null } = {}) {
    this.tmp = tmp;
    this.n = 0;
    this.cho = new Map();
    this.suKien = [];
    this.stderr = "";
    this.buf = "";
    this.role = role;
    this.listen = listen;
    const env = { ...process.env, NODE_PATH: path.join(REPO, "node_modules"), ZALO_USER_CRED_PATH: path.join(tmp, "credentials.json"),
      ZALO_USER_STATUS_PATH: path.join(tmp, "status.json"), ZALO_USER_LISTENER_LOG: path.join(tmp, "listener-starts.log"),
      ZALO_USER_OLDMSG_CURSOR: path.join(tmp, "old-msg-cursor.json"), ZALO_USER_SEND_OUTBOX: path.join(tmp, "outbox"),
      ZALO_USER_DEAF_POLL_MS: "600000", ZALO_USER_KEEPALIVE_INTERVAL_MS: "600000", ZALO_USER_ALLOWED_UPLOAD_DIRS: tmp,
      ZALO_USER_INFO_MIN_INTERVAL_MS: giaCachMs, ZALO_GROUP_GUARD_FILE: path.join(tmp, "khong-co-group-guard.json"),
      GS_E2E_CALLS: path.join(tmp, "calls.jsonl") };
    // datEnvGiamSat=false: không khai ZALO_GIAM_SAT_FILE — sidecar tìm <plugin>/giam-sat.json (= tmp/giam-sat.json), như nơi dùng thường
    if (monitorEnvPath) env.ZALO_GIAM_SAT_FILE = monitorEnvPath;
    else if (datEnvGiamSat) env.ZALO_GIAM_SAT_FILE = path.join(tmp, "giam-sat.json");
    else delete env.ZALO_GIAM_SAT_FILE;
    this.child = spawn(process.execPath, [path.join(tmp, "sidecar", "sidecar.js")], { env, stdio: ["pipe", "pipe", "pipe"] });
    this.child.stderr.on("data", (d) => { this.stderr += d; });
    this.child.stdout.on("data", (d) => {
      this.buf += d;
      let i;
      while ((i = this.buf.indexOf("\n")) >= 0) {
        const dong = this.buf.slice(0, i);
        this.buf = this.buf.slice(i + 1);
        if (!dong.trim()) continue;
        let ev;
        try { ev = JSON.parse(dong); } catch (_) { continue; }
        if (ev.request_id != null && this.cho.has(ev.request_id)) { this.cho.get(ev.request_id)(ev); this.cho.delete(ev.request_id); } else this.suKien.push(ev);
      }
    });
  }
  gui(req, hanMs = 15000) {
    const id = "r" + (this.n += 1);
    return new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error(`hết giờ chờ ${req.op}; stderr: ${this.stderr.slice(-800)}`)), hanMs);
      this.cho.set(id, (ev) => { clearTimeout(t); res(ev); });
      this.child.stdin.write(JSON.stringify({ ...req, request_id: id }) + "\n");
    });
  }
  async nopKetNoi() {
    const r = await this.gui({ op: "connect", ...(this.role ? { role: this.role } : {}), ...(this.listen ? { listen: true } : {}) });
    assert.equal(r.ok, true, JSON.stringify(r));
  }
  async doiSuKien(kt, hanMs = 8000) {
    const t0 = Date.now();
    for (;;) {
      const e = this.suKien.find(kt);
      if (e) return e;
      if (Date.now() - t0 > hanMs) throw new Error(`không thấy sự kiện; có: ${JSON.stringify(this.suKien.map((x) => x.event))}; stderr: ${this.stderr.slice(-500)}`);
      await new Promise((r) => setTimeout(r, 25));
    }
  }
  cuocGoi() {
    try { return fs.readFileSync(path.join(this.tmp, "calls.jsonl"), "utf8").trim().split("\n").filter(Boolean).map((l) => JSON.parse(l)); } catch (_) { return []; }
  }
  async dung() {
    this.child.stdin.end();
    await new Promise((res) => { this.child.on("exit", res); setTimeout(() => { try { this.child.kill(); } catch (_) { /* đã thoát */ } res(); }, 5000); });
  }
}

function dungThuMucThat(giamSat, hieuLucNd, { zcaVa = null, configFileName = "giam-sat.json", newKeys = false } = {}) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "gs-e2e-"));
  fs.mkdirSync(path.join(tmp, "sidecar"));
  for (const f of ["sidecar.js", "markdown-to-zalo.js", "status-audit.js", "group-monitor.js", "zca-bigint.js"]) fs.copyFileSync(path.join(SIDECAR_DIR, f), path.join(tmp, "sidecar", f));
  const goi = path.join(tmp, "node_modules", "zca-js");
  fs.mkdirSync(goi, { recursive: true });
  if (zcaVa) {   // zcaVa "da_va" | "chua_va": bố cục thật của gói (main = dist/cjs/index.cjs) với bốn tệp đích đã / chưa vá — zca-js giả đặt làm tệp chính
    fs.writeFileSync(path.join(goi, "package.json"), JSON.stringify({ name: "zca-js", main: "dist/cjs/index.cjs" }));
    dungDistTam(path.join(goi, "dist"), zcaVa);
    fs.writeFileSync(path.join(goi, "dist", "cjs", "index.cjs"), ZCA_GIA);
  } else {
    fs.writeFileSync(path.join(goi, "index.js"), ZCA_GIA);
  }
  fs.writeFileSync(path.join(tmp, "credentials.json"), JSON.stringify({ imei: "x", cookie: [], userAgent: "x" }));
  fs.mkdirSync(path.join(tmp, "outbox"));
  fs.mkdirSync(path.join(tmp, "gs"));
  if (giamSat !== null) {
    const nd = newKeys ? { version: 1, default: "off", directory: path.join(tmp, "gs") } : { phien_ban: 1, mac_dinh: "tat", thu_muc: path.join(tmp, "gs") };
    fs.writeFileSync(path.join(tmp, configFileName), JSON.stringify(nd));
  }
  if (hieuLucNd !== null) fs.writeFileSync(path.join(tmp, "gs", "hieu-luc.json"), hieuLucNd);
  return tmp;
}
const CHI = "100000000000000001";

test("sidecar thật: gửi chữ / gõ phím / gửi tệp vào nhóm chỉ giám sát bị chặn, nhóm khác đi qua; hieu-luc.json đổi thì cổng đổi theo", async () => {
  const tmp = dungThuMucThat(true, hieuLuc([CHI]));
  const sc = new SidecarThat(tmp);
  try {
    await sc.nopKetNoi();
    const tep = path.join(tmp, "a.png");
    fs.writeFileSync(tep, "x");
    const chan = await sc.gui({ op: "send", type: "group", thread_id: CHI, message: "chào" });
    assert.equal(chan.ok, false);
    assert.match(chan.error, /^BLOCKED_BY_GIAM_SAT/);
    const chanGo = await sc.gui({ op: "typing", type: "group", thread_id: CHI });
    assert.equal(chanGo.ok, false);
    assert.match(chanGo.error, /^BLOCKED_BY_GIAM_SAT/);
    const chanTep = await sc.gui({ op: "send_attachment", type: "group", thread_id: CHI, paths: [tep] });
    assert.equal(chanTep.ok, false);
    assert.match(chanTep.error, /^BLOCKED_BY_GIAM_SAT/);
    const qua = await sc.gui({ op: "send", type: "group", thread_id: "60", message: "chào" });
    assert.equal(qua.ok, true, JSON.stringify(qua));
    const quaGo = await sc.gui({ op: "typing", type: "group", thread_id: "60" });
    assert.equal(quaGo.ok, true);
    assert.deepEqual(sc.cuocGoi().filter((c) => c.ten === "sendMessage" || c.ten === "sendTypingEvent").map((c) => [c.ten, c.tham[0]]),
      [["sendMessage", "60"], ["sendTypingEvent", "60"]], "Zalo không nhận lệnh nào cho nhóm chỉ giám sát");
    const nhatKy = fs.readFileSync(path.join(tmp, "group-guard.log"), "utf8");
    assert.match(nhatKy, new RegExp(`group:${CHI} files=\\[\\] BLOCK BLOCKED_BY_GIAM_SAT`));

    // luồng ghi hieu-luc.json mới (khác cỡ): nhóm CHI được thả, nhóm 60 bị chặn — không restart
    fs.writeFileSync(path.join(tmp, "gs", "hieu-luc.json"), hieuLuc(["60"], { luc: 22222222 }));
    assert.equal((await sc.gui({ op: "send", type: "group", thread_id: CHI, message: "lại" })).ok, true);
    assert.match((await sc.gui({ op: "send", type: "group", thread_id: "60", message: "lại" })).error, /^BLOCKED_BY_GIAM_SAT/);
    // sửa dở (hỏng): giữ bản trước
    fs.writeFileSync(path.join(tmp, "gs", "hieu-luc.json"), "{");
    assert.match((await sc.gui({ op: "send", type: "group", thread_id: "60", message: "lại" })).error, /^BLOCKED_BY_GIAM_SAT/, "hỏng sau khi tốt → vẫn chặn theo bản cũ");
    assert.equal(sc.suKien.some((e) => e.event === "warning" && /hieu-luc\.json/.test(e.error)), true, "có cảnh báo cho người vận hành");
    // tệp biến mất (xoá nhầm thư mục dữ liệu): vẫn chặn theo bản đã nạp
    fs.rmSync(path.join(tmp, "gs", "hieu-luc.json"));
    assert.match((await sc.gui({ op: "send", type: "group", thread_id: "60", message: "lại" })).error, /^BLOCKED_BY_GIAM_SAT/, "mất tệp sau khi tốt → vẫn chặn");
  } finally {
    await sc.dung();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("sidecar thật: tiến trình gửi MỘT lần chưa nạp được gì (thiếu hieu-luc.json / thiếu giam-sat.json / hieu-luc.json hỏng) → không chặn", async () => {
  for (const [gs, hl, canhBao] of [[true, null, /hieu-luc\.json/], [null, null, null], [true, "{", /hieu-luc\.json/]]) {
    const tmp = dungThuMucThat(gs, hl);
    const sc = new SidecarThat(tmp, { role: "", datEnvGiamSat: gs !== null });
    try {
      await sc.nopKetNoi();
      const r = await sc.gui({ op: "send", type: "group", thread_id: CHI, message: "chào" });
      assert.equal(r.ok, true, JSON.stringify(r));
      assert.equal(sc.cuocGoi().filter((c) => c.ten === "sendMessage").length, 1);
      const canh = sc.suKien.filter((e) => e.event === "warning" && /GIAM SAT/.test(e.error));
      if (canhBao) assert.ok(canh.some((e) => canhBao.test(e.error)), "có cảnh báo cho người vận hành: " + JSON.stringify(canh));
      else assert.deepEqual(canh, [], "nơi không dùng giám sát (không có giam-sat.json, không đặt biến) thì im lặng");
    } finally {
      await sc.dung();
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  }
});

test("sidecar thật: bốn lệnh đọc trả đúng dạng, đi qua hàng đợi chung; lỗi quyền (166) không ném ra ngoài", async () => {
  const tmp = dungThuMucThat(true, hieuLuc([]));
  const sc = new SidecarThat(tmp);
  try {
    await sc.nopKetNoi();
    assert.deepEqual(await sc.gui({ op: "list_groups" }).then(({ ok, ids }) => ({ ok, ids })), { ok: true, ids: [ID19, CHI] });
    const gi = await sc.gui({ op: "group_info_batch", ids: [ID19, CHI] });
    assert.equal(gi.ok, true);
    assert.deepEqual(gi.groups[ID19], { ten: `Tổ ${ID19}`, so_thanh_vien: 3, nguoi_lap: "9", quan_tri: ["5"], thanh_vien: ["5", "9", "11"] });
    assert.deepEqual(Object.keys(gi.groups), [ID19, CHI]);
    const gm = await sc.gui({ op: "group_members", ids: ["5", "9"] });
    assert.equal(gm.ok, true);
    assert.deepEqual(gm.profiles, { "5": { ten: "Tên 5" }, "9": { ten: "Tên 9" } });
    const cd = await sc.gui({ op: "pending_members", thread_id: "300" });
    assert.deepEqual({ ok: cd.ok, users: cd.users }, { ok: true, users: [{ uid: "31", ten: "Lan" }] });
    const loi = await sc.gui({ op: "pending_members", thread_id: "200" });
    assert.equal(loi.ok, false);
    assert.match(loi.error, /quyền/);
    assert.equal(loi.code, 166);
    // kiểm đầu vào
    assert.equal((await sc.gui({ op: "group_info_batch", ids: Array.from({ length: 51 }, (_, i) => String(1000 + i)) })).ok, false, "quá 50 mã");
    assert.equal((await sc.gui({ op: "group_info_batch", ids: ["abc"] })).ok, false);
    assert.equal((await sc.gui({ op: "group_members" })).ok, false);
    assert.equal((await sc.gui({ op: "pending_members" })).ok, false);
    // quét lần hai CÙNG danh sách lấy số MỚI (không dùng bản nhớ 10 phút của cachedInfo)
    const truoc = sc.cuocGoi().filter((c) => c.ten === "getGroupInfo").length;
    await sc.gui({ op: "group_info_batch", ids: [ID19, CHI] });
    await sc.gui({ op: "group_info_batch", ids: [ID19, CHI] });
    assert.equal(sc.cuocGoi().filter((c) => c.ten === "getGroupInfo").length, truoc + 2, "mỗi lượt quét gọi Zalo thật");
    // không lệnh ghi nào chạm Zalo
    assert.deepEqual(sc.cuocGoi().map((c) => c.ten).filter((t) => !["getAllGroups", "getGroupInfo", "getGroupMembersInfo", "getPendingGroupMembers"].includes(t)), []);
  } finally {
    await sc.dung();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("sidecar thật: hàng đợi quét giãn cách ≥ 1,5 giây giữa các lệnh đọc (chung hàng đợi cachedInfo)", async () => {
  const tmp = dungThuMucThat(true, hieuLuc([]));
  const sc = new SidecarThat(tmp, { giaCachMs: "1500" });
  try {
    await sc.nopKetNoi();
    const t0 = Date.now();
    await Promise.all([sc.gui({ op: "list_groups" }), sc.gui({ op: "group_info_batch", ids: ["1"] }), sc.gui({ op: "group_members", ids: ["5"] })]);
    assert.ok(Date.now() - t0 >= 2900, `ba lệnh nối tiếp cách nhau ≥ 1,5 giây (mất ${Date.now() - t0} ms)`);
  } finally {
    await sc.dung();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("sidecar thật: vai gateway phát group_event + tin có tep; tiến trình khác (listener tạm) KHÔNG phát group_event", async () => {
  {
    const tmp = dungThuMucThat(true, hieuLuc([]));
    const sc = new SidecarThat(tmp);
    try {
      await sc.nopKetNoi();
      const e = await sc.doiSuKien((x) => x.event === "group_event");
      assert.deepEqual(e.group_event, { loai: "join", act: "join", group_id: ID19, group_name: "Tổ mới", nguoi_lam: "9",
        nguoi_bi: [{ id: "999", ten: "trợ lý" }], la_minh: true, so_cho_duyet: null, ts: 1760000000000 });
      const tep = await sc.doiSuKien((x) => x.event === "message" && x.message.message_id === "m1");
      assert.deepEqual(tep.message.tep, { ten: "Bang Luong T10.XLSX", duoi: "xlsx", co: 55000 });
      assert.match(tep.message.text, /^Bang Luong T10\.XLSX\n/, "chữ của tin giữ nguyên như trước");
      const chu = await sc.doiSuKien((x) => x.event === "message" && x.message.message_id === "m2");
      assert.equal(chu.message.tep, null);
      assert.equal(chu.message.text, "xin chào");
    } finally {
      await sc.dung();
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  }
  {
    const tmp = dungThuMucThat(true, hieuLuc([]));
    const sc = new SidecarThat(tmp, { role: "", listen: true });
    try {
      await sc.nopKetNoi();
      await sc.doiSuKien((x) => x.event === "message" && x.message.message_id === "m2");
      assert.equal(sc.suKien.some((e) => e.event === "group_event"), false, "chỉ gateway đăng ký group_event");
    } finally {
      await sc.dung();
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  }
});

test("sidecar thật: gateway nối mà zca-js đang nạp CHƯA vá bigint → đúng MỘT cảnh báo 'giám sát:' (không chặn nối); đã vá / không phải gateway / không phải bố cục zca-js → không", async () => {
  for (const [zcaVa, role, soCanh] of [["chua_va", "gateway", 1], ["da_va", "gateway", 0], ["chua_va", "", 0], [null, "gateway", 0]]) {
    const tmp = dungThuMucThat(true, hieuLuc([]), { zcaVa });
    const sc = new SidecarThat(tmp, { role });
    try {
      await sc.nopKetNoi();   // nối vẫn thành công dù thiếu bản vá
      const ping = await sc.gui({ op: "ping" });
      assert.equal(ping.connected, true);
      const canh = sc.suKien.filter((e) => e.event === "warning" && /^giám sát: /.test(e.error));
      assert.equal(canh.length, soCanh, `zcaVa=${zcaVa} role=${role || "(không)"}: ${JSON.stringify(canh)}`);
      if (soCanh) {
        assert.match(canh[0].error, /bigint/);
        assert.match(canh[0].error, /sự kiện nhóm .* BỎ/);
        assert.match(canh[0].error, /patch-zca-bigint\.js/);
      }
    } finally {
      await sc.dung();
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  }
});

test("sidecar thật: không đặt ZALO_GIAM_SAT_FILE — tìm <plugin>/group-monitor.json (khoá mới) rồi <plugin>/giam-sat.json (tên cũ); chặn như nhau", async () => {
  for (const opts of [{ configFileName: "group-monitor.json", newKeys: true }, { configFileName: "giam-sat.json", newKeys: false }, { configFileName: "group-monitor.json", newKeys: false }]) {
    const tmp = dungThuMucThat(true, hieuLuc([CHI]), opts);
    const sc = new SidecarThat(tmp, { datEnvGiamSat: false });
    try {
      await sc.nopKetNoi();
      const chan = await sc.gui({ op: "send", type: "group", thread_id: CHI, message: "chào" });
      assert.equal(chan.ok, false, JSON.stringify(opts));
      assert.match(chan.error, /^BLOCKED_BY_GIAM_SAT/);
      const qua = await sc.gui({ op: "send", type: "group", thread_id: "60", message: "chào" });
      assert.equal(qua.ok, true, JSON.stringify(qua));
    } finally {
      await sc.dung();
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  }
});

test("sidecar thật: ZALO_GIAM_SAT_FILE trỏ group-monitor.json chưa có mà giam-sat.json cùng thư mục còn → lùi về tên cũ (không mở cổng ngược)", async () => {
  const tmp = dungThuMucThat(true, hieuLuc([CHI]));   // ghi tmp/giam-sat.json
  const sc2 = new SidecarThat(tmp, { datEnvGiamSat: false, monitorEnvPath: path.join(tmp, "group-monitor.json") });
  try {
    await sc2.nopKetNoi();
    const chan = await sc2.gui({ op: "send", type: "group", thread_id: CHI, message: "chào" });
    assert.equal(chan.ok, false, JSON.stringify(chan));
    assert.match(chan.error, /^BLOCKED_BY_GIAM_SAT/);
  } finally {
    await sc2.dung();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
