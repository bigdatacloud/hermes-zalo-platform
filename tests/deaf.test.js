"use strict";
// LISTENER ĐIẾC ÂM THẦM.
// Ca thật: websocket vẫn sống (không cảnh báo lỡ pong, keepalive HTTP chạy, status.json báo listener_online) mà
// Zalo KHÔNG đẩy tin nào — log gateway 0 dòng Zalo suốt nhiều phút; tin chỉ vào hệ thống nhờ khởi động lại + lấy bù. Không tín hiệu tầng vận chuyển nào bắt được → hỏi Zalo tin SAU con trỏ theo nhịp:
//   - tin lỡ được phát bù ngay (cùng đường, chặn trùng bằng seenMsgIds + log chat)
//   - ≥ minMissed tin lỡ (không phải của mình, quá graceMs) trong một lần hỏi, hoặc noReplyMax lần hỏi liền không có trả lời → nối lại
//   - nối lại vì điếc tối đa 1 lần / cooldownMs (trong lúc nghỉ tin vẫn được lấy bù theo nhịp hỏi)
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
const ham = new Function(`${["countMissed", "deafVerdict", "makeDeafPoll", "probePage"].map(lay).join("\n")}
  return { countMissed, deafVerdict, makeDeafPoll, probePage };`)();

const CFG = { minMissed: 2, graceMs: 30_000, noReplyMs: 30_000, noReplyMax: 2, cooldownMs: 15 * 60_000, staggerMs: 15_000 };
const NOW = 1_792_050_000_000;
const M = (id, tuoiMs, o = {}) => ({ message_id: id, chat_id: "g1", chat_type: "group", ts: NOW - tuoiMs, is_self: false, ...o });

// ---- countMissed: chỉ tin KHÔNG phải của mình và đã quá graceMs (tin trẻ hơn có thể còn đang trên đường đẩy)
assert.equal(ham.countMissed([M("1", 60_000), M("2", 31_000), M("3", 5_000), M("4", 90_000, { is_self: true })], NOW, 30_000), 2);
assert.equal(ham.countMissed([], NOW, 30_000), 0);
assert.equal(ham.countMissed(null, NOW, 30_000), 0);

// ---- deafVerdict
const st0 = { lastDeafAt: 0 };
assert.deepEqual(ham.deafVerdict(st0, 2, 0, NOW, CFG), { deaf: true, reason: "missed=2", cooldown: false });
assert.deepEqual(ham.deafVerdict(st0, 1, 0, NOW, CFG), { deaf: false, reason: null, cooldown: false }, "1 tin lỡ: chỉ lấy bù");
assert.deepEqual(ham.deafVerdict(st0, 0, 2, NOW, CFG), { deaf: true, reason: "no_reply=2", cooldown: false });
assert.deepEqual(ham.deafVerdict(st0, 0, 1, NOW, CFG), { deaf: false, reason: null, cooldown: false });
assert.deepEqual(ham.deafVerdict({ lastDeafAt: NOW - 60_000 }, 5, 0, NOW, CFG), { deaf: false, reason: "missed=5", cooldown: true },
  "vừa nối lại vì điếc < 15 phút: không nối lại nữa (tránh vòng nối lại), tin vẫn lấy bù");
assert.equal(ham.deafVerdict({ lastDeafAt: NOW - 16 * 60_000 }, 5, 0, NOW, CFG).deaf, true, "qua thời gian nghỉ: nối lại được");

// ---- probePage: nhãn của trang VỪA tới (trước khi lật) — lần đo thật ghi page=2 cho trang đầu, from_ts luôn là con trỏ
assert.deepEqual(ham.probePage({ pages: 1, from: { ts: 100 }, prevNewest: null }), { page: 1, from_ts: 100 });
assert.deepEqual(ham.probePage({ pages: 3, from: { ts: 100 }, prevNewest: 700 }), { page: 3, from_ts: 700 });
assert.deepEqual(ham.probePage(null), { page: null, from_ts: null });

// ---- makeDeafPoll: nhịp hỏi với listener giả
function dung(o = {}) {
  const env = { now: NOW, sent: [], later: [], warns: [], deaf: [], ready: true, cur: { group: { id: "g9", ts: NOW - 300_000 } }, reqs: {} };
  const poll = ham.makeDeafPoll({
    request(kind, c) { const r = { pages: 1, from: { ...c }, prevNewest: null, poll: true, answered: false, sentAt: env.now }; env.reqs[kind] = r; env.sent.push([kind, c.id]); return r; },
    current: (kind) => env.reqs[kind],
    busy: (kind) => Boolean(o.busy && o.busy[kind]),
    cursor: (kind) => env.cur[kind],
    ready: () => env.ready,
    now: () => env.now,
    later: (fn, ms) => env.later.push([fn, ms]),
    warn: (msg) => env.warns.push(msg),
    deaf: (kind, reason) => env.deaf.push([kind, reason]),
  }, CFG);
  return { env, poll };
}

{ // chỉ hỏi loại có con trỏ; chưa sẵn sàng (đang nối lại / chưa online) thì không hỏi
  const { env, poll } = dung();
  assert.equal(poll.tick(), 1);
  assert.deepEqual(env.sent, [["group", "g9"]], "không có con trỏ cá nhân → không hỏi user (hỏi không mốc trả trang cũ ~26 giờ)");
  env.ready = false;
  assert.equal(poll.tick(), 0);
  assert.equal(poll.state.polls, 1);
}
{ // loại đang lật trang lấy bù sau khi nối → không chen vào
  const { env, poll } = dung({ busy: { group: true } });
  assert.equal(poll.tick(), 0);
  assert.deepEqual(env.sent, []);
}
{ // trả lời bình thường: 0 tin lỡ → không điếc, đếm không-trả-lời về 0
  const { env, poll } = dung();
  poll.tick();
  const r = env.reqs.group;
  r.answered = true;
  const v = poll.answered("group", r, []);
  assert.equal(v.missed, 0);
  assert.equal(v.deaf, false);
  env.later[0][0]();   // hết 30 giây: đã có trả lời → không đếm
  assert.equal(poll.state.noReplyTicks, 0);
  assert.deepEqual(env.deaf, []);
}
{ // ca hỏi thấy nhiều tin listener không nhận → nối lại, ghi lý do; lần sau trong 15 phút chỉ cảnh báo
  const { env, poll } = dung();
  poll.tick();
  const r = env.reqs.group;
  r.answered = true;
  const v = poll.answered("group", r, [M("a", 600_000), M("b", 400_000), M("c", 10_000)]);
  assert.equal(v.missed, 2, "tin 10 giây tuổi chưa tính là lỡ");
  assert.equal(v.deaf, true);
  assert.deepEqual(env.deaf, [["group", "missed=2"]]);
  assert.equal(poll.state.reconnects, 1);
  env.now += 2 * 60_000;
  poll.tick();
  const r2 = env.reqs.group;
  r2.answered = true;
  const v2 = poll.answered("group", r2, [M("d", 100_000), M("e", 90_000)]);
  assert.equal(v2.deaf, false);
  assert.equal(v2.cooldown, true);
  assert.equal(env.deaf.length, 1, "không nối lại lần hai trong thời gian nghỉ");
  assert.ok(env.warns.some((w) => /điếc/.test(w) && /lấy bù/.test(w)), env.warns);
  assert.equal(poll.state.missed, 4);
}
{ // điếc lâu: lần hỏi lật nhiều trang — chỉ trang đầu phán (1 lần nối lại, không cảnh báo lặp mỗi trang); tin lỡ vẫn cộng đủ
  const { env, poll } = dung();
  poll.tick();
  const r = env.reqs.group;
  r.answered = true;
  assert.equal(poll.answered("group", r, [M("a", 600_000), M("b", 500_000)]).deaf, true);
  r.pages = 2;
  const v2 = poll.answered("group", r, [M("c", 400_000), M("d", 300_000)]);
  assert.equal(v2.deaf, false);
  assert.equal(v2.cooldown, false);
  assert.equal(env.deaf.length, 1);
  assert.equal(env.warns.length, 0, env.warns);
  assert.equal(poll.state.missed, 4);
}
{ // trả lời của lần hỏi KHÔNG theo nhịp (lấy bù sau khi nối) → không phán điếc
  const { poll } = dung();
  assert.equal(poll.answered("group", { pages: 1, from: { ts: 1 } }, [M("x", 600_000), M("y", 600_000)]), null);
}
{ // websocket chết: 2 NHỊP liền không có trả lời → nối lại; nhịp đầu chỉ cảnh báo
  const { env, poll } = dung();
  poll.tick();
  env.later.shift()[0]();
  assert.equal(poll.state.noReplyTicks, 1);
  assert.deepEqual(env.deaf, []);
  assert.ok(env.warns.some((w) => /không có trả lời/.test(w)), env.warns);
  env.now += 2 * 60_000;
  poll.tick();
  env.later.shift()[0]();
  assert.deepEqual(env.deaf, [["group", "no_reply=2"]]);
  assert.equal(poll.state.noReplyTicks, 0, "đã nối lại → đếm lại từ đầu");
}
{ // ĐO THẬT –15:41: Zalo bỏ không trả lời 4 / 12 lần hỏi NHÓM trong khi lần hỏi CÁ NHÂN cùng nhịp vẫn trả lời. Một loại
  // im = Zalo lỡ trả lời (không phải websocket chết) → chỉ đếm, không cảnh báo, không tính vào nối lại
  const { env, poll } = dung();
  env.cur.user = { id: "u9", ts: NOW - 300_000 };
  for (let k = 0; k < 3; k += 1) {
    assert.equal(poll.tick(), 2);
    env.later.shift()[0]();             // lần hỏi thứ hai đi sau staggerMs
    env.reqs.user.answered = true;      // cá nhân trả lời, nhóm im
    poll.answered("user", env.reqs.user, []);
    env.later.shift()[0]();
    env.now += 2 * 60_000;
  }
  assert.deepEqual(env.deaf, [], "3 nhịp liền chỉ nhóm im → không nối lại");
  assert.equal(poll.state.noReplyTicks, 0);
  assert.equal(poll.state.partialNoReply, 3);
  assert.equal(env.warns.length, 0, env.warns);
  for (let k = 0; k < 2; k += 1) {      // cả hai loại cùng im 2 nhịp liền → websocket chết
    poll.tick();
    env.later.shift()[0]();             // lần hỏi thứ hai
    env.later.shift()[0]();             // hết giờ
    env.now += 2 * 60_000;
  }
  assert.equal(env.deaf.length, 1);
  assert.equal(env.deaf[0][1], "no_reply=2");
}
{ // A/B: bộ đếm khung cho thấy Zalo KHÔNG gửi khung trả lời (frames = decoded < sent), lúc nối lại nhóm vẫn trả lời
  // dù 0 tin mới. Hai lần hỏi gửi sát nhau (3 ms) — Zalo bỏ lần GỬI TRƯỚC hay bỏ NHÓM? Đổi thứ tự mỗi nhịp, đếm theo (loại, vị trí)
  // KẾT LUẬN  (3 đợt, 26 lần mỗi vị trí): gửi TRƯỚC được trả lời , gửi SAU  (Fisher một phía p ≈ 0,01) → Zalo bỏ lần gửi
  // trước khi hai lần cách ~3 ms. Sửa: lần thứ hai đi sau staggerMs (vẫn đổi thứ tự + đếm theo vị trí để đo bản sửa: mong cả hai ~100 %)
  const { env, poll } = dung();
  env.cur.user = { id: "u9", ts: NOW - 300_000 };
  assert.equal(poll.tick(), 2);
  assert.deepEqual(env.sent.map(([k]) => k), ["group"], "lần hỏi thứ hai KHÔNG đi cùng lúc");
  assert.deepEqual(env.later.map(([, ms]) => ms), [15_000, 45_000], "lần hai sau staggerMs; hết giờ = staggerMs + noReplyMs");
  env.later.shift()[0]();
  assert.deepEqual(env.sent.map(([k]) => k), ["group", "user"], "nhịp lẻ: nhóm trước");
  env.reqs.user.answered = true;
  env.later.shift()[0]();
  env.now += 2 * 60_000;
  poll.tick();
  env.later.shift()[0]();
  assert.deepEqual(env.sent.slice(2).map(([k]) => k), ["user", "group"], "nhịp chẵn: cá nhân trước");
  env.reqs.group.answered = true;
  env.reqs.user.answered = true;
  env.later.shift()[0]();
  assert.deepEqual(poll.state.ab, { "group@0": { sent: 1, answered: 0 }, "user@1": { sent: 1, answered: 1 },
    "user@0": { sent: 1, answered: 1 }, "group@1": { sent: 1, answered: 1 } });
  const c = dung();   // tới giờ lần hai mà đang nối lại → không hỏi (nhịp sau hỏi tiếp)
  c.env.cur.user = { id: "u9", ts: NOW - 300_000 };
  c.poll.tick();
  c.env.ready = false;
  c.env.later.shift()[0]();
  assert.deepEqual(c.env.sent.map(([k]) => k), ["group"]);
  assert.equal(c.poll.state.polls, 1);
  const b = dung();   // chỉ một loại có con trỏ → "solo" (không có lần hỏi nào sát bên)
  b.poll.tick();
  assert.deepEqual(b.env.later.map(([, ms]) => ms), [30_000], "một loại: không giãn");
  b.env.reqs.group.answered = true;
  b.env.later.shift()[0]();
  assert.deepEqual(b.poll.state.ab, { "group@solo": { sent: 1, answered: 1 } });
}
{ // lần hỏi bị thay (lấy bù sau khi nối chen vào) hoặc đang nối lại lúc hết giờ → không đếm là không-trả-lời
  const { env, poll } = dung();
  poll.tick();
  env.reqs.group = { pages: 1, from: { ts: 1 } };
  env.later.shift()[0]();
  assert.equal(poll.state.noReplyTicks, 0);
  poll.tick();
  env.ready = false;
  env.later.shift()[0]();
  assert.equal(poll.state.noReplyTicks, 0);
}

// ---- nối dây trong startListener: bật nhịp hỏi khi nối, tắt khi đóng; trả lời đánh dấu answered + phán điếc; nhãn trang lấy TRƯỚC khi lật
const sl = lay("startListener");
const onConnected = sl.slice(sl.indexOf("listener.onConnected("), sl.indexOf("listener.onClosed("));
const onClosed = sl.slice(sl.indexOf("listener.onClosed("), sl.indexOf("listener.onError("));
assert.match(onConnected, /startDeafPoll\(\)/, "onConnected phải bật nhịp hỏi L-10");
assert.match(onClosed, /stopDeafPoll\(\)/, "onClosed phải tắt nhịp hỏi L-10");
const h = sl.slice(sl.indexOf('listener.on("old_messages"'), sl.indexOf('listener.on("upload_attachment"'));
assert.match(h, /answered = true/, "trả lời tới phải đánh dấu answered (không thì đếm nhầm không-trả-lời)");
assert.match(h, /ensureDeafPoll\(\)\.answered\(/, "trả lời của lần hỏi theo nhịp phải qua bộ phán điếc");
assert.ok(h.indexOf("probePage(req)") !== -1 && h.indexOf("probePage(req)") < h.indexOf("nextOldPage("), "nhãn trang lấy TRƯỚC khi lật trang");
assert.match(h, /poll: Boolean\(req && req\.poll\)/, "bản đếm gửi adapter phải mang cờ poll (adapter ghi DEBUG khi không có gì)");
const ck = sl.slice(sl.indexOf('listener.on("cipher_key"'), sl.indexOf('listener.on("old_messages"'));
assert.match(ck, /sentAt:/, "lần hỏi lấy bù sau khi nối ghi sentAt (nhịp hỏi không chen vào lúc đang lật trang)");
assert.match(lay("ensureDeafPoll"), /scheduleAutoReconnect\("deaf"/, "điếc → nối lại bằng đường nối lại sẵn có (L-4 / L-6 đã giữ lệnh gửi)");
assert.match(source, /ZALO_USER_DEAF_POLL_MS/, "nhịp hỏi chỉnh được bằng biến môi trường (0 = tắt)");
assert.match(source, /staggerMs: 0,/, "U-18: giãn 15 giây làm Zalo bỏ lần sau → về 0");
assert.match(ck, /setTimeout\([\s\S]{0,400}askOld\(ThreadType\.User[\s\S]{0,200}DEAF_CFG\.staggerMs/, "U-18: I-1 sau khi nối hỏi cá nhân cách staggerMs");

console.log("deaf.test.js OK");
