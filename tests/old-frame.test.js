"use strict";
// CHỈ ĐO: L-10 đếm được Zalo bỏ một phần lần hỏi NHÓM nhưng không biết bỏ ở ĐÂU. zca-js chỉ phát old_messages khi khung websocket có subCmd = 1 và
// giải mã + đọc được msgs / groupMsgs — khung khác bị bỏ im (subCmd khác) hoặc ném lỗi. Bộ đếm khung 510 / 511 nghe websocket
// TRƯỚC zca-js: so sent ↔ frames ↔ decoded → Zalo không trả lời (frames < sent) hay thư viện nuốt (frames > decoded).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
function lay(name) {
  let s = source.indexOf(`\nasync function ${name}(`);
  if (s === -1) s = source.indexOf(`\nfunction ${name}(`);
  assert.notEqual(s, -1, `thiếu hàm ${name} trong sidecar.js`);
  const end = source.indexOf("\n}\n", s);
  return source.slice(s, end + 2);
}
const ham = new Function(`${["newOldFrameStats", "noteOldEvent", "noteOldSent", "noteOldFrame", "isOddOldFrame", "noteWireIn",
  "noteWireOut", "noteConnEvent", "wrapSendWs", "readPingInterval"].map(lay).join("\n")}
  return { newOldFrameStats, noteOldSent, noteOldFrame, isOddOldFrame, noteWireIn, noteWireOut, noteConnEvent, wrapSendWs,
    readPingInterval };`)();

const khung = (cmd, sub, body) => {
  const h = Buffer.alloc(4);
  h[0] = 1;
  h.writeUInt16LE(cmd, 1);
  h[3] = sub;
  return Buffer.concat([h, Buffer.from(typeof body === "string" ? body : JSON.stringify(body), "utf8")]);
};
const T0 = 1_792_100_000_000;

// ---- khung trả lời nhóm bình thường: đếm theo loại, cmd/subCmd, mã lỗi, khoá ngoài (KHÔNG ghi nội dung)
{
  const st = ham.newOldFrameStats();
  ham.noteOldSent(st, "group", T0);
  const r = ham.noteOldFrame(st, khung(511, 1, { data: "bí-mật-đã-mã-hoá", encrypt: 2, error_code: 0 }), T0 + 800, 30_000);
  assert.deepEqual(r, { kind: "group", cmd: 511, sub: 1, code: "0" });
  assert.equal(st.sent.group, 1);
  assert.equal(st.frames.group, 1);
  assert.equal(st.frames.user, 0);
  assert.equal(st.by_sub["511/1"], 1);
  assert.equal(st.error_codes["511:0"], 1);
  assert.equal(st.outer_keys["511"], "data,encrypt,error_code");
  assert.equal(st.max_latency_ms.group, 800);
  assert.equal(st.late.group, 0);
  assert.equal(JSON.stringify(st).includes("bí-mật"), false, "không ghi nội dung khung");
  assert.equal(ham.isOddOldFrame(r), false);
}

// ---- khung không phải tin cũ (tin mới 501, ping 2): bỏ qua, không đếm
{
  const st = ham.newOldFrameStats();
  assert.equal(ham.noteOldFrame(st, khung(501, 0, { data: "x" }), T0, 30_000), null);
  assert.equal(ham.noteOldFrame(st, khung(2, 1, { data: "x" }), T0, 30_000), null);
  assert.equal(ham.noteOldFrame(st, Buffer.from([1, 2]), T0, 30_000), null, "khung ngắn hơn 4 byte");
  assert.equal(ham.noteOldFrame(st, null, T0, 30_000), null);
  assert.equal(st.frames.group + st.frames.user, 0);
}

// ---- khung lạ: subCmd ≠ 1 (zca-js bỏ im), mã lỗi ≠ 0, thân không phải JSON, không có error_code
{
  const st = ham.newOldFrameStats();
  const a = ham.noteOldFrame(st, khung(511, 0, { error_code: 0 }), T0, 30_000);
  assert.equal(ham.isOddOldFrame(a), true, "subCmd 0: zca-js không phát old_messages");
  const b = ham.noteOldFrame(st, khung(511, 1, { error_code: -1, error_message: "x" }), T0, 30_000);
  assert.equal(b.code, "-1");
  assert.equal(ham.isOddOldFrame(b), true);
  const c = ham.noteOldFrame(st, khung(510, 1, "không-phải-json"), T0, 30_000);
  assert.equal(c.code, "parse");
  assert.equal(ham.isOddOldFrame(c), true);
  const d = ham.noteOldFrame(st, khung(510, 1, { data: "x", encrypt: 2 }), T0, 30_000);
  assert.equal(d.code, "none");
  assert.equal(ham.isOddOldFrame(d), false, "không có error_code mà subCmd 1: khung thường");
  assert.equal(st.by_sub["511/0"], 1);
  assert.equal(st.error_codes["511:-1"], 1);
  assert.equal(st.error_codes["510:parse"], 1);
  assert.equal(st.error_codes["510:none"], 1);
}

// ---- trễ: tính từ lần hỏi gần nhất cùng loại; quá lateMs → đếm "late" (L-10 đã tính là không-trả-lời)
{
  const st = ham.newOldFrameStats();
  ham.noteOldSent(st, "group", T0);
  ham.noteOldSent(st, "user", T0);
  ham.noteOldFrame(st, khung(510, 1, { data: "x" }), T0 + 300, 30_000);
  ham.noteOldFrame(st, khung(511, 1, { data: "x" }), T0 + 41_000, 30_000);
  assert.equal(st.late.group, 1);
  assert.equal(st.late.user, 0);
  assert.equal(st.max_latency_ms.group, 41_000);
  assert.equal(st.max_latency_ms.user, 300);
  // khung tới khi chưa hỏi lần nào (Zalo tự đẩy?) → đếm khung, không có trễ
  const st2 = ham.newOldFrameStats();
  ham.noteOldFrame(st2, khung(511, 1, { data: "x" }), T0, 30_000);
  assert.equal(st2.frames.group, 1);
  assert.equal(st2.max_latency_ms.group, null);
  assert.equal(st2.unsolicited.group, 1);
}

// ---- sổ sự kiện: từng lần hỏi / khung trả lời theo thời gian — để tìm quy luật Zalo bỏ lần hỏi (giãn 15 giây làm
// lần sau); giữ 200 dòng gần nhất
{
  const st = ham.newOldFrameStats();
  ham.noteOldSent(st, "group", T0);
  ham.noteOldFrame(st, khung(511, 1, { data: "x" }), T0 + 20, 30_000);
  ham.noteOldSent(st, "user", T0 + 3);
  assert.deepEqual(st.events, [["s", "group", T0], ["f", "group", T0 + 20, 1], ["s", "user", T0 + 3]]);
  for (let i = 0; i < 500; i += 1) ham.noteOldSent(st, "user", T0 + i);
  // sổ chứa thêm khung gửi đi / khung điều khiển / mốc nối (u18-ping) → 400 dòng (~2,5 giờ; chụp sổ mỗi giờ)
  assert.equal(st.events.length, 400, "giữ 400 dòng gần nhất");
  assert.deepEqual(st.events[399], ["s", "user", T0 + 499]);
}

// ---- u18-ping: lần bỏ KHÓA THEO PHA chu kỳ 360 giây (nhịp một pha, pha khác) mà bộ đếm giờ của sidecar đều
// chia hết 120 giây → đo đồng hồ thật: giờ từng khung ỨNG DỤNG gửi đi (ping cmd 2 của zca-js, mọi lệnh khác — trừ 510/511 đã là "s"),
// khung ĐIỀU KHIỂN nhận về (cmd < 100), mốc nối / cipher_key, ping_interval Zalo cấp. Không ghi nội dung (chỉ cmd, subCmd, giờ).
{
  const st = ham.newOldFrameStats();
  // khung gửi đi
  ham.noteWireOut(st, { version: 1, cmd: 2, subCmd: 1, data: { eventId: 1 } }, T0);
  ham.noteWireOut(st, { version: 1, cmd: 511, subCmd: 1, data: { lastId: "bí-mật" } }, T0 + 1);
  ham.noteWireOut(st, null, T0 + 2);
  ham.noteWireOut(st, { cmd: "x" }, T0 + 3);
  assert.deepEqual(st.events, [["o", 2, 1, T0]], "chỉ ghi khung không phải hỏi tin cũ; payload hỏng → bỏ");
  assert.equal(st.out_cmds["2/1"], 1);
  assert.equal(st.out_cmds["511/1"], 1, "hỏi tin cũ vẫn vào bảng đếm");
  assert.equal(JSON.stringify(st).includes("bí-mật"), false, "không ghi nội dung");
  // khung nhận về
  assert.deepEqual(ham.noteWireIn(st, khung(2, 1, { data: "x" }), T0 + 10), { cmd: 2, sub: 1 });
  ham.noteWireIn(st, khung(501, 0, { data: "x" }), T0 + 11);
  ham.noteWireIn(st, khung(511, 1, { data: "x" }), T0 + 12);
  assert.equal(ham.noteWireIn(st, Buffer.from([1, 2]), T0 + 13), null);
  assert.equal(ham.noteWireIn(st, null, T0 + 14), null);
  assert.deepEqual(st.events.slice(1), [["i", 2, 1, T0 + 10]], "chỉ khung điều khiển cmd < 100 vào sổ");
  assert.equal(st.in_cmds["501/0"], 1);
  assert.equal(st.in_cmds["511/1"], 1);
  assert.equal(st.in_cmds["2/1"], 1);
  // mốc nối
  ham.noteConnEvent(st, "n", T0 + 20);
  ham.noteConnEvent(st, "c", T0 + 21);
  assert.deepEqual(st.events.slice(-2), [["n", T0 + 20], ["c", T0 + 21]]);
}

// ---- bọc sendWs: gọi bản gốc nguyên tham số + giá trị trả về; bọc hai lần không ghi đôi; đo hỏng không chặn gửi
{
  const st = ham.newOldFrameStats();
  const goi = [];
  const lis = { id: 7, sendWs(payload, requireId = true) { goi.push([payload.cmd, requireId, this.id]); return "ok"; } };
  ham.wrapSendWs(lis, st, () => T0 + 5);
  ham.wrapSendWs(lis, st, () => T0 + 5);
  assert.equal(lis.sendWs({ version: 1, cmd: 2, subCmd: 1, data: {} }, false), "ok");
  assert.deepEqual(goi, [[2, false, 7]], "this + tham số đi nguyên vào bản gốc");
  assert.deepEqual(st.events, [["o", 2, 1, T0 + 5]], "bọc hai lần vẫn ghi một");
  const lis2 = { sendWs() { return "gửi"; } };
  ham.wrapSendWs(lis2, null, () => T0);
  assert.equal(lis2.sendWs({ cmd: 2, subCmd: 1 }), "gửi", "st hỏng → vẫn gửi");
  assert.doesNotThrow(() => ham.wrapSendWs(null, st, () => T0));
  assert.doesNotThrow(() => ham.wrapSendWs({}, st, () => T0));
}

// ---- ping_interval Zalo cấp (settings.features.socket.ping_interval)
{
  assert.equal(ham.readPingInterval({ ctx: { settings: { features: { socket: { ping_interval: 180000 } } } } }), 180000);
  assert.equal(ham.readPingInterval({ ctx: { settings: { features: { socket: { ping_interval: "x" } } } } }), null);
  assert.equal(ham.readPingInterval({ ctx: {} }), null);
  assert.equal(ham.readPingInterval(null), null);
}

// ---- nối dây: MỌI lần hỏi tin cũ đi qua askOld (đếm sent); websocket mới nào cũng gắn bộ đếm; old_messages đếm decoded;
// status.json có old_frames
{
  const goiThang = source.match(/listener\.requestOldMessages\(/g) || [];
  assert.equal(goiThang.length, 1, `requestOldMessages chỉ được gọi trong askOld (thấy ${goiThang.length} chỗ)`);
  const ask = lay("askOld");
  assert.match(ask, /noteOldSent\(oldFrames/);
  assert.match(ask, /listener\.requestOldMessages\(/);
  const onConn = source.slice(source.indexOf("listener.onConnected("), source.indexOf("listener.onClosed("));
  assert.match(onConn, /attachOldFrameTap\(listener\.ws\)/, "onConnected phải gắn bộ đếm khung vào websocket mới");
  const tap = lay("attachOldFrameTap");
  assert.match(tap, /\.on\("message"/);
  assert.match(tap, /noteOldFrame\(oldFrames/);
  assert.match(tap, /isOddOldFrame/);
  assert.match(tap, /noteWireIn\(oldFrames/, "u18-ping: khung điều khiển nhận về");
  const sl = lay("startListener");
  assert.match(sl, /wrapSendWs\(listener, oldFrames/, "u18-ping: bọc sendWs ngay khi có listener");
  assert.ok(sl.indexOf("wrapSendWs(listener") < sl.indexOf("listener.onConnected("), "bọc TRƯỚC khi nối (ping đầu tiên)");
  assert.match(onConn, /noteConnEvent\(oldFrames, "n"/);
  assert.match(onConn, /oldFrames\.ping_interval_ms = readPingInterval\(listener\)/);
  const ck = source.slice(source.indexOf('listener.on("cipher_key"'), source.indexOf('listener.on("old_messages"'));
  assert.match(ck, /noteConnEvent\(oldFrames, "c"/);
  const om = source.slice(source.indexOf('listener.on("old_messages"'), source.indexOf('listener.on("upload_attachment"'));
  assert.match(om, /oldFrames\.decoded\[kind\] \+= 1/);
  assert.match(source, /old_frames: oldFrames/);
}

console.log("old-frame.test.js: OK");
