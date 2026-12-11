"use strict";
// Đo đạc + dọn dẹp sidecar:
// tiến trình KHÔNG giữ listener (hermes send / script) ghi status.json phải giữ nguyên trường listener của gateway
// group-guard.log / listener-starts.log xoay vòng theo cỡ
// ĐO websocket nửa mở: ping tầng websocket mỗi phút, ghi pong (CHƯA cắt kết nối — bật khi có số đo thật)
// ĐO: sau mỗi lần nối, hỏi Zalo tin cũ (requestOldMessages) — CHỈ ĐẾM (bao nhiêu, đã thấy chưa), KHÔNG đưa vào trợ lý
// đếm tin trong một chat tới ngược thứ tự thời gian
// đếm lỗi giới hạn tốc độ của Zalo
// promise bị từ chối không ai bắt KHÔNG được giết sidecar (ghi cảnh báo)
// ghi độ dài dòng stdout lớn nhất
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { EventEmitter } = require("node:events");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
function lay(name) {
  let s = source.indexOf(`\nasync function ${name}(`);
  if (s === -1) s = source.indexOf(`\nfunction ${name}(`);
  assert.notEqual(s, -1, `thiếu hàm ${name} trong sidecar.js`);
  const end = source.indexOf("\n}\n", s);
  return source.slice(s, end + 2);
}
const ham = new Function("fs", `${["statusListenerFields", "rotateIfLarge", "makeWsProbe", "summarizeOldMessages", "trackOrder",
  "isRateLimitError", "noteRateLimit"].map(lay).join("\n")}
  return { statusListenerFields, rotateIfLarge, makeWsProbe, summarizeOldMessages, trackOrder, noteRateLimit };`)(fs);

(async () => {
  // ---- L-9
  const mine = { listener_online: false, last_keepalive_at: null, last_message: null, recent_messages: [] };
  const persisted = { listener_online: true, last_keepalive_at: "2026-10-15T04:00:00Z", last_message: { message_id: "9" },
    recent_messages: [{ message_id: "9" }] };
  assert.deepEqual(ham.statusListenerFields(false, mine, persisted), {
    listener_online: true, last_keepalive_at: "2026-10-15T04:00:00Z", last_message: { message_id: "9" }, recent_messages: [{ message_id: "9" }] },
  "L-9 tiến trình không giữ listener giữ nguyên trường listener đã lưu");
  const mine2 = { ...mine, listener_online: true, last_keepalive_at: "x" };
  assert.deepEqual(ham.statusListenerFields(true, mine2, persisted), mine2, "L-9 tiến trình giữ listener ghi số của chính nó");
  assert.deepEqual(ham.statusListenerFields(false, mine, {}), mine, "L-9 chưa có file status: ghi số của mình");
  assert.match(source, /statusListenerFields\(Boolean\(listener\)/, "L-9 writeStatus dùng statusListenerFields theo listener");

  // ---- R-2
  const d = fs.mkdtempSync(path.join(os.tmpdir(), "zobs-"));
  const f = path.join(d, "group-guard.log");
  fs.writeFileSync(f, "x".repeat(2000));
  ham.rotateIfLarge(f, 1000);
  assert.ok(!fs.existsSync(f) && fs.existsSync(f + ".1"), "R-2 vượt cỡ thì xoay sang .1");
  fs.writeFileSync(f, "y");
  ham.rotateIfLarge(f, 1000);
  assert.equal(fs.readFileSync(f, "utf8"), "y", "R-2 chưa vượt cỡ thì giữ");
  ham.rotateIfLarge(path.join(d, "khong-co.log"), 10);   // không có file: không ném lỗi
  assert.match(source, /function guardLog[\s\S]{0,400}rotateIfLarge\(/, "R-2 guardLog xoay vòng trước khi ghi");

  // ---- websocket trả pong → đếm, đo RTT; không pong → đếm lỡ liên tiếp; KHÔNG đóng kết nối
  class WsGia extends EventEmitter {
    constructor(traLoi) { super(); this.readyState = 1; this.traLoi = traLoi; this.pings = 0; this.terminated = false; }
    ping() { this.pings++; if (this.traLoi) setTimeout(() => this.emit("pong"), 5); }
    terminate() { this.terminated = true; }
    close() { this.terminated = true; }
  }
  const tot = new WsGia(true);
  const lo = [];
  const p1 = ham.makeWsProbe(tot, 20, null, (st) => lo.push(st.missed_in_row));
  await new Promise((r) => setTimeout(r, 300));   // đồng hồ Windows ~16 ms / nhịp
  p1.stop();
  assert.ok(tot.pings >= 4 && p1.state.pongs_seen >= 3 && p1.state.rtt_ms != null && p1.state.missed_in_row === 0,
    `U-3 có pong: đếm + đo RTT (${JSON.stringify(p1.state)})`);
  const cam = new WsGia(false);
  const p2 = ham.makeWsProbe(cam, 20, null, (st) => lo.push(st.missed_in_row));
  await new Promise((r) => setTimeout(r, 300));   // đồng hồ Windows ~16 ms / nhịp
  p2.stop();
  const pingsLucDung = cam.pings;
  await new Promise((r) => setTimeout(r, 60));
  assert.ok(p2.state.pongs_seen === 0 && p2.state.missed_in_row >= 3 && lo.includes(3), `U-3 không pong: đếm lỡ liên tiếp, báo khi đủ 3 (${JSON.stringify(p2.state)})`);
  assert.ok(!cam.terminated, "U-3 CHỈ ĐO: không cắt kết nối");
  assert.equal(cam.pings, pingsLucDung, "U-3 stop() dừng ping");
  assert.match(source, /makeWsProbe\(listener\.ws/, "U-3 startListener gắn bộ đo vào websocket mỗi lần nối");

  // ---- tóm tắt tin cũ Zalo trả về — đếm, đã thấy, mới / cũ nhất; KHÔNG phát thành tin
  const seen = new Set(["a1", "a2"]);
  const sum = ham.summarizeOldMessages([
    { message_id: "a1", chat_id: "g1", ts: 1000 }, { message_id: "a3", chat_id: "g1", ts: 3000 },
    { message_id: "a2", chat_id: "g2", ts: 2000 }, null, { message_id: null, chat_id: "g2", ts: 500 }], seen);
  assert.deepEqual({ ...sum, ids: undefined }, { count: 4, seen_in_sidecar: 2, newest_ts: 3000, oldest_ts: 500, chats: 2, ids: undefined },
    `I-1 tóm tắt tin cũ (${JSON.stringify(sum)})`);
  assert.deepEqual(sum.ids, ["a1", "a3", "a2"], "I-1 danh sách mã tin để adapter đối chiếu log chat");
  assert.match(source, /on\("old_messages"/, "I-1 có nghe old_messages");
  assert.match(source, /askOld\(ThreadType\.Group/, "I-1 hỏi tin cũ nhóm sau khi nối (qua askOld — U-18 đếm sent)");
  // đo xác nhận MẤT TIN (restart: thấy 0 / kỳ vọng 100,3 tin) ⇒ tin cũ CHỈ phát lại qua bộ lọc con trỏ
  // (pickRecovered — sau tin cuối đã thấy, chưa thấy, chưa quá cũ); tests/recover.test.js
  const khoi = source.slice(source.indexOf('on("old_messages"'), source.indexOf('on("old_messages"') + 2500);
  assert.match(khoi, /pickRecovered\(/, "I-1 tin cũ chỉ phát lại qua pickRecovered");

  // ---- U-4
  const st = { last: new Map(), inversions: 0, last_example: null };
  assert.equal(ham.trackOrder(st, "g1", 100), false);
  assert.equal(ham.trackOrder(st, "g1", 200), false);
  assert.equal(ham.trackOrder(st, "g1", 150), true, "U-4 tin tới ngược thứ tự");
  assert.equal(ham.trackOrder(st, "g2", 50), false, "U-4 chat khác độc lập");
  assert.equal(st.inversions, 1);
  assert.deepEqual(st.last_example, { chat_id: "g1", ts: 150, prev_ts: 200 });
  for (let i = 0; i < 2100; i++) ham.trackOrder(st, `c${i}`, i);
  assert.ok(st.last.size <= 2000, "U-4 bộ nhớ có trần");

  // ---- U-2
  const rl = { count: 0, last_at: null, last_error: null };
  assert.equal(ham.noteRateLimit(rl, new Error("Zalo: Too many requests (429)")), true);
  assert.equal(ham.noteRateLimit(rl, new Error("fetch failed")), false);
  assert.equal(rl.count, 1);
  assert.match(rl.last_error, /Too many/);
  assert.match(source, /case "send": \{[\s\S]{0,1600}noteRateLimit\(/, "U-2 đếm lỗi giới hạn ở lệnh gửi chữ");

  // ---- U-6 / U-1
  assert.match(source, /process\.on\("unhandledRejection",[\s\S]{0,300}event: "warning"/, "U-6 promise lỗi không ai bắt → cảnh báo, không chết");
  const u6 = source.slice(source.indexOf('process.on("unhandledRejection"'), source.indexOf('process.on("unhandledRejection"') + 300);
  assert.ok(!/process\.exit/.test(u6), "U-6 không thoát tiến trình");
  assert.match(source, /function emit\(obj\) \{[\s\S]{0,400}maxEmitBytes/, "U-1 ghi độ dài dòng stdout lớn nhất");

  fs.rmSync(d, { recursive: true, force: true });
  console.log("observability tests passed");
})().catch((e) => { console.error(e); process.exit(1); });
