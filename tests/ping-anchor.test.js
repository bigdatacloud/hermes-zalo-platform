"use strict";
// Đo thật: lần hỏi tin cũ được Zalo trả lời hay không phụ thuộc thời điểm so với ping của zca-js
// (cmd 2, chu kỳ 180 giây do Zalo cấp): hỏi ngay sau ping thì được trả lời, càng xa ping càng hay bị bỏ. Nhịp hỏi cố định 120 giây
// lệch pha với ping 180 giây (bội chung 360 giây) → cứ 3 lần lại một
// lần rơi vào vùng chết → "listener ĐIẾC" oan. Sửa: hỏi NGAY SAU ping (neo nhịp), bộ đếm giờ chỉ là dự phòng khi
// ping ngừng. Thông số qua cfg / biến môi trường, không hardcode.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8").replace(/\r\n/g, "\n");
function lay(name) {
  const s = source.indexOf(`\nfunction ${name}(`);
  assert.notEqual(s, -1, `thiếu hàm ${name} trong sidecar.js`);
  return source.slice(s, source.indexOf("\n}\n", s) + 2);
}
const { makePingAnchor } = new Function(`${lay("makePingAnchor")}; return { makePingAnchor };`)();

function sim({ pings, timerEvery = 120_000, until, cfg, start }) {
  let now = 0;
  const q = [];   // [giờ, fn]
  const later = (fn, ms) => q.push([now + ms, fn]);
  const ticks = [];
  const a = makePingAnchor({ now: () => now, later, tick: () => ticks.push(now), fallbackMs: () => 270_000 },
    { afterPingMs: 2000, minGapMs: 100_000, ...(cfg || {}) });
  const ev = [];
  if (start != null) ev.push([start, () => a.onStart()]);   // mốc nối (listener vừa kết nối) — đứng trước sự kiện cùng giờ
  for (const p of pings) ev.push([p, () => a.onPing()]);
  for (let t = timerEvery; t <= until; t += timerEvery) ev.push([t, () => a.onTimer()]);
  ev.sort((x, y) => x[0] - y[0]);
  for (const [t, fn] of ev) {
    q.sort((x, y) => x[0] - y[0]);
    while (q.length && q[0][0] <= t) { const [tq, f] = q.shift(); now = tq; f(); }
    now = t;
    fn();
  }
  q.sort((x, y) => x[0] - y[0]);
  while (q.length && q[0][0] <= until) { const [tq, f] = q.shift(); now = tq; f(); }
  return { ticks, st: a.state };
}

// 1. ping đều 180 giây: MỌI lần hỏi đi đúng 2 giây sau một ping; không lần nào do bộ đếm giờ; không trùng
{
  const pings = [];
  for (let t = 5_000; t <= 3_600_000; t += 180_000) pings.push(t);
  const { ticks, st } = sim({ pings, until: 3_600_000 });
  assert.ok(ticks.length >= 18, `mỗi ping một lần hỏi (${ticks.length})`);
  for (const t of ticks) {
    const p = Math.max(...pings.filter((x) => x <= t));
    assert.equal(t - p, 2000, `lần hỏi lúc ${t} phải 2 giây sau ping ${p}`);
  }
  assert.equal(st.fallback, 0, "ping còn chạy: bộ đếm giờ không tự hỏi");
  assert.equal(new Set(ticks).size, ticks.length, "không hỏi trùng");
}

// 2. ping NGỪNG ở phút 10 → sau 270 giây không ping, bộ đếm giờ hỏi lại theo nhịp riêng (L-10 không mù)
{
  const pings = [5_000, 185_000, 365_000, 545_000];
  const { ticks, st } = sim({ pings, until: 1_800_000 });
  const sau = ticks.filter((t) => t > 545_000 + 270_000);
  assert.ok(sau.length >= 3, `ping ngừng: bộ đếm giờ vẫn hỏi (${sau.length} lần sau mốc)`);
  assert.ok(st.fallback >= 3);
}

// 3. lần hỏi theo bộ đếm giờ vừa xong (< minGap) thì ping kế tiếp không hỏi chồng; chưa có ping nào → bộ đếm giờ hỏi
{
  const { ticks } = sim({ pings: [130_000, 310_000], until: 400_000 });
  assert.equal(ticks[0], 120_000, "chưa có ping: bộ đếm giờ hỏi");
  assert.ok(!ticks.includes(132_000), "ping 10 giây sau lần hỏi: không hỏi chồng");
  assert.ok(ticks.includes(312_000), "ping sau đó: neo lại");
}

// 5. U-18: nhịp ĐẦU sau mỗi lần nối do bộ đếm giờ hỏi lúc 120 giây — TRƯỚC ping đầu tiên
//    (180 giây) — rơi vùng chết, cả hai lần hỏi im → 1 WARNING mỗi lần nối, noReplyTicks = 1 (thêm một nhịp im nữa là nối lại oan).
// Sau khi nối (onStart): CHỜ ping đầu tiên rồi hỏi 2 giây sau nó.
{
  const { ticks } = sim({ start: 0, pings: [180_000, 360_000], until: 400_000 });
  assert.ok(!ticks.includes(120_000), `vừa nối, chưa có ping: bộ đếm giờ KHÔNG hỏi ở 120 giây (${ticks})`);
  assert.equal(ticks[0], 182_000, `lần hỏi đầu tiên sau khi nối đi 2 giây sau ping đầu (${ticks})`);
}
// 6. nối mà ping không bao giờ tới: bộ đếm giờ vẫn hỏi khi đã quá 1,5 chu kỳ (270 giây) tính từ lúc nối — L-10 không mù
{
  const { ticks, st } = sim({ start: 0, pings: [], until: 800_000 });
  assert.equal(ticks[0], 360_000, `ping im: nhịp dự phòng đầu tiên là nhịp 120 giây đầu tiên ≥ 270 giây (${ticks})`);
  assert.ok(st.fallback >= 1);
}
// 7. nối LẠI giữa chừng: ping của kết nối cũ không được tính — chờ ping của kết nối mới
{
  const { ticks } = sim({ start: 300_000, pings: [5_000, 185_000, 470_000], until: 500_000 });
  const sau = ticks.filter((t) => t >= 300_000);
  assert.equal(sau[0], 472_000, `sau khi nối lại lúc 300 giây, lần hỏi đầu đi sau ping mới (${ticks})`);
}

// 4. nối dây trong sidecar: sendWs bọc báo cmd ra ngoài; cmd ping (cấu hình) → onPing; nhịp L-10 đi qua neo khi chế độ "ping"
assert.match(source, /ZALO_USER_DEAF_POLL_ANCHOR/, "chế độ neo bật / tắt bằng biến môi trường");
assert.match(source, /ZALO_USER_DEAF_POLL_AFTER_PING_MS/, "độ trễ sau ping cấu hình được");
assert.match(lay("wrapSendWs"), /onOut/, "wrapSendWs báo khung gửi đi cho người nghe (onOut)");
assert.match(lay("startDeafPoll"), /onTimer\(\)/, "bộ đếm giờ L-10 đi qua neo (dự phòng)");
assert.match(lay("startDeafPoll"), /onStart\(\)/, "mỗi lần listener nối, neo lấy mốc nối (chờ ping đầu tiên)");
assert.match(source, /deaf_anchor:/, "trạng thái neo hiện trong status.json");

console.log("ping-anchor test passed");
