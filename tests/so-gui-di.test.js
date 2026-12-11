"use strict";
// Sổ gửi đi: mọi phần tin của một lần gửi có một dòng `gui`; tin của mình mà listener nhận lại có dòng `vong` kèm
// cliMsgId; lỗi ghi sổ không bao giờ ném; script một lần thu hồi từ chối tin không có trong sổ.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const so = require("../sidecar/so-gui-di.js");
const { splitByLedger } = require("../scripts/thu_hoi_mot_lan.js");

const G = "8000000000000000331";

test("đường sổ: SO_GUI_DI_DIR, không có thì <gốc>/logs/so-gui-di suy từ chỗ đặt plugin (không theo HERMES_HOME)", () => {
  assert.equal(so.soDir({ SO_GUI_DI_DIR: "/x/y" }, "/opt/data/plugins/zalo-user/sidecar"), path.resolve("/x/y"));
  assert.equal(so.soDir({ HERMES_HOME: "/opt/data/profiles/tro-ly-nam" }, "/opt/data/plugins/zalo-user/sidecar"),
    path.resolve("/opt/data/logs/so-gui-di"));
});

test("tin chữ: một dòng gui đủ trường, profile / khoá từ so_gui của lệnh hơn biến môi trường", () => {
  const req = { op: "send", thread_id: G, type: "group", message: "Việc đã lưu V001 – anh An", so_gui: { profile: "tro-ly-nam", khoa: "the_a" } };
  const l = so.guiLines({ op: "send", req, r: { message: { msgId: 8500000000001 }, attachment: [] }, now: 1000, env: { SO_GUI_PROFILE: "khac" } });
  assert.equal(l.length, 1);
  assert.deepEqual({ ...l[0], luot: undefined }, { v: 1, loai: "gui", nen_tang: "zalo-user", chat_id: G, kieu: "group", luc: 1000, luot: undefined,
    profile: "tro-ly-nam", khoa: "the_a", nguon: "plugin", ma_tin: "8500000000001", ma_tin_cli: null, phan: "chu", thu_tu: 0,
    tom_tat: "Việc đã lưu V001 – anh An" });
});

test("hai ảnh + chú thích gửi tách: MỌI mã vào sổ (không chỉ mã đầu), phần đúng loại, cùng một lượt", () => {
  const req = { op: "send_attachment", thread_id: G, type: "group", caption: "Thẻ việc", paths: ["/opt/data/a.png", "/opt/data/b.pdf"] };
  const r = { message: { msgId: "111" }, attachment: [{ msgId: "222" }, { msgId: 333 }] };
  const l = so.guiLines({ op: "send_attachment", req, r, paths: req.paths, now: 5, env: { SO_GUI_PROFILE: "tro-ly-nam", SO_GUI_KHOA: "k1" } });
  assert.deepEqual(l.map((x) => [x.ma_tin, x.phan, x.thu_tu]), [["111", "chu", 0], ["222", "anh", 1], ["333", "tep", 2]]);
  assert.equal(new Set(l.map((x) => x.luot)).size, 1, "một lần gửi = một lượt");
  assert.deepEqual([l[1].profile, l[1].khoa, l[1].tom_tat], ["tro-ly-nam", "k1", "a.png"]);
  assert.deepEqual(so.guiLines({ op: "send", req: { thread_id: G }, r: { message: null, attachment: [] } }), [], "không mã thì không dòng");
});

test("vong: chỉ tin của chính mình, có cả msgId lẫn cliMsgId", () => {
  const norm = { is_self: true, chat_id: G, chat_type: "group", message_id: "8500000000002", cli_msg_id: "1795613445001", ts: 1795613445743, msg_type: "chat.photo" };
  assert.deepEqual(so.vongLine(norm), { v: 1, loai: "vong", nen_tang: "zalo-user", chat_id: G, kieu: "group", ma_tin: "8500000000002",
    ma_tin_cli: "1795613445001", luc: 1795613445743, msg_type: "chat.photo" });
  assert.equal(so.vongLine({ ...norm, is_self: false }), null, "tin người khác không vào sổ");
  assert.equal(so.vongLine({ ...norm, cli_msg_id: null }), null);
});

test("ghi + đọc: append, đổi tệp .1 khi quá cỡ, đọc cả hai; lỗi ghi trả false không ném", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sogui-"));
  assert.equal(so.appendLines([{ loai: "gui", chat_id: G, ma_tin: "1" }], { dir }), true);
  assert.equal(so.appendLines([{ loai: "gui", chat_id: G, ma_tin: "2" }], { dir, maxBytes: 1 }), true);
  assert.ok(fs.existsSync(path.join(dir, "zalo-user.jsonl.1")));
  fs.appendFileSync(path.join(dir, "zalo-user.jsonl"), "{hỏng\n");
  assert.deepEqual(so.readLines(dir).map((x) => x.ma_tin), ["1", "2"]);
  const fsHong = { mkdirSync() { throw new Error("EACCES"); } };
  assert.equal(so.appendLines([{ a: 1 }], { dir, fsImpl: fsHong }), false);
  fs.rmSync(dir, { recursive: true, force: true });
});

test("script một lần: tin không có dòng gui (đúng chat + mã) bị từ chối, không đi tới Zalo", () => {
  const lines = [{ loai: "gui", chat_id: G, ma_tin: "1" }, { loai: "vong", chat_id: G, ma_tin: "2", ma_tin_cli: "9" }];
  const r = splitByLedger([{ chat_id: G, ma_tin: "1" }, { chat_id: G, ma_tin: "2" }, { chat_id: "123", ma_tin: "1" }], lines);
  assert.deepEqual(r.di, [{ chat_id: G, ma_tin: "1" }]);
  assert.deepEqual(r.tuChoi.map((x) => [x.chat_id, x.ma_tin, x.loi]), [[G, "2", "khong_co_trong_so_gui_di"], ["123", "1", "khong_co_trong_so_gui_di"]]);
});
