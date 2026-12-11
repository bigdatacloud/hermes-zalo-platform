"use strict";
// giới hạn tốc độ GỬI của tài khoản Zalo cá nhân. Chưa biết Zalo báo giới hạn bằng chữ gì. Lỗ khi gặp: sidecar trả lỗi → adapter coi là KHÔNG thử lại được → Hermes
// gửi lại NGAY (bản chữ trơn) → hỏng tiếp → câu "Message delivery failed" bị chặn ở nhóm ⇒ câu trả lời MẤT, không ai biết.
// Sửa: (1) ghi MỌI lỗi gửi (mã + chữ) để lần đầu gặp có mẫu thật — bộ nhận diện cũ chỉ bắt chữ tiếng Anh; (2) lỗi giới hạn → chờ rồi gửi
// lại (3 giây, 10 giây), cổng chung cho cả tài khoản: sau lỗi, mọi lệnh gửi giãn cách 1,5 giây tới khi yên 2 phút. Không lỗi → cổng mở.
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
const ham = new Function(`${["isRateLimitError", "makeSendGate", "sendWithRateLimitRetry", "noteSendError"].map(lay).join("\n")}
  return { isRateLimitError, makeSendGate, sendWithRateLimitRetry, noteSendError };`)();

function dongHo() {
  const c = { now: 1_792_100_000_000, ngu: [] };
  c.deps = { now: () => c.now, sleep: async (ms) => { c.ngu.push(ms); } };   // đồng hồ đứng: các lệnh chờ song song thấy cùng "bây giờ"
  return c;
}
const CFG = { spacingMs: 1500, calmMs: 120_000, maxWaitMs: 40_000 };
const RL = () => Object.assign(new Error("Bạn đã gửi tin nhắn quá nhanh, vui lòng thử lại sau"), { code: 221 });

(async () => {
  // ---- nhận diện: thêm chữ tiếng Việt; lỗi mạng / chặn nhóm không phải giới hạn
  assert.equal(ham.isRateLimitError(new Error("Too many requests (429)")), true);
  assert.equal(ham.isRateLimitError(RL()), true);
  assert.equal(ham.isRateLimitError(new Error("Gửi quá nhiều tin nhắn trong thời gian ngắn")), true);
  assert.equal(ham.isRateLimitError(new Error("fetch failed")), false);
  assert.equal(ham.isRateLimitError(new Error("not connected")), false);

  // ---- cổng mở khi chưa có lỗi: không ngủ
  {
    const c = dongHo();
    const g = ham.makeSendGate(c.deps, CFG);
    await g.pass();
    await g.pass();
    assert.deepEqual(c.ngu, [], "không lỗi → không thêm độ trễ");
  }

  // ---- sau lỗi: chờ hết thời gian nghỉ, các lệnh sau giãn cách; yên calmMs thì mở lại
  {
    const c = dongHo();
    const g = ham.makeSendGate(c.deps, CFG);
    g.hit(3000);
    const t0 = c.now;
    await Promise.all([g.pass(), g.pass(), g.pass()]);
    assert.deepEqual(c.ngu.slice().sort((a, b) => a - b), [3000, 4500, 6000], "chờ hết nghỉ rồi giãn 1,5 giây / lệnh");
    assert.equal(g.state.engaged, 1);
    c.now = t0 + 3000 + CFG.calmMs + 1;
    c.ngu.length = 0;
    await g.pass();
    assert.deepEqual(c.ngu, [], "yên 2 phút sau lỗi → cổng mở lại");
  }

  // ---- hàng chờ dài: mỗi lệnh chờ tối đa maxWaitMs (adapter chờ sidecar 60 giây — quá thì báo hết giờ, có thể gửi trùng)
  {
    const c = dongHo();
    const g = ham.makeSendGate(c.deps, CFG);
    g.hit(3000);
    const tasks = [];
    for (let i = 0; i < 40; i += 1) tasks.push(g.pass());
    await Promise.all(tasks);
    assert.ok(Math.max(...c.ngu) <= CFG.maxWaitMs, `chờ lâu nhất ${Math.max(...c.ngu)} ms`);
  }

  // ----  (ratelimit-e2e): với cấu hình THẬT, 40 lệnh dồn sau lỗi phải đi CÁCH NHAU — không lệnh nào bị chặn trần rồi thả CÙNG
  // LÚC (bản trần 40 giây: 15 lệnh cùng thả ở giây 40 → Zalo từ chối tiếp, chờ quá 60 giây của adapter, đoạn sau của câu mất)
  {
    const m = source.match(/const SEND_GATE_CFG = (\{[^}]*\})/);
    assert.ok(m, "thiếu SEND_GATE_CFG trong sidecar.js");
    const that = Function(`return (${m[1].replace(/_/g, "")})`)();
    const c = dongHo();
    const g = ham.makeSendGate(c.deps, that);
    g.hit(3000);
    const tasks = [];
    for (let i = 0; i < 40; i += 1) tasks.push(g.pass());
    await Promise.all(tasks);
    assert.equal(new Set(c.ngu).size, c.ngu.length, `40 lệnh phải có 40 mốc chờ khác nhau (thả cùng lúc = đợt dồn mới): ${c.ngu.slice(-8)}`);
  }

  // ---- một lệnh, nhiều lần gửi lại: tổng thời gian chờ ở cổng ≤ maxWaitMs tính từ lúc tới (hạn chót của LỆNH, không phải mỗi lượt)
  {
    const c = { now: 1_792_100_000_000, ngu: [] };
    c.deps = { now: () => c.now, sleep: async (ms) => { c.ngu.push(ms); c.now += ms; } };   // đồng hồ chạy theo giấc ngủ
    const g = ham.makeSendGate(c.deps, CFG);
    g.hit(CFG.maxWaitMs * 5);   // nghỉ rất dài
    let goi = 0;
    const r = await ham.sendWithRateLimitRetry(async () => { goi += 1; if (goi < 3) throw RL(); return "ok"; }, g,
      ham.isRateLimitError, [3000, 10_000]);
    assert.equal(r, "ok");
    const tong = c.ngu.reduce((a, b) => a + b, 0);
    assert.ok(tong <= CFG.maxWaitMs, `tổng chờ ${tong} ms của một lệnh phải ≤ hạn chót ${CFG.maxWaitMs} ms`);
  }

  // ---- gửi lại khi bị giới hạn: 2 lỗi rồi được → 3 lần gọi, trả kết quả; lỗi khác KHÔNG gửi lại (tránh trùng)
  {
    const c = dongHo();
    const g = ham.makeSendGate(c.deps, CFG);
    let goi = 0;
    const thay = [];
    const r = await ham.sendWithRateLimitRetry(async () => { goi += 1; if (goi <= 2) throw RL(); return "ok"; },
      g, ham.isRateLimitError, [3000, 10_000], (e, i) => thay.push(i));
    assert.equal(r, "ok");
    assert.equal(goi, 3);
    assert.deepEqual(thay, [0, 1]);
    assert.ok(c.ngu.includes(3000) && c.ngu.includes(10_000), c.ngu);
  }
  {
    const c = dongHo();
    const g = ham.makeSendGate(c.deps, CFG);
    let goi = 0;
    await assert.rejects(ham.sendWithRateLimitRetry(async () => { goi += 1; throw RL(); }, g, ham.isRateLimitError, [3000, 10_000]),
      /quá nhanh/);
    assert.equal(goi, 3, "hết 2 lần gửi lại thì báo lỗi");
  }
  {
    const c = dongHo();
    const g = ham.makeSendGate(c.deps, CFG);
    let goi = 0;
    await assert.rejects(ham.sendWithRateLimitRetry(async () => { goi += 1; throw new Error("fetch failed"); }, g,
      ham.isRateLimitError, [3000, 10_000]), /fetch failed/);
    assert.equal(goi, 1, "lỗi không phải giới hạn: không gửi lại trong sidecar");
    assert.equal(g.state.engaged, 0);
  }

  // ---- ghi mọi lỗi gửi: mã + chữ (cắt 160), đếm theo mã
  {
    const st = { count: 0, by_code: {}, last_at: null, last_error: null, last_code: null };
    ham.noteSendError(st, RL(), "text");
    ham.noteSendError(st, new Error("x".repeat(500)), "attachment");
    assert.equal(st.count, 2);
    assert.deepEqual(st.by_code, { "text:221": 1, "attachment:none": 1 });
    assert.equal(st.last_error.length, 160);
    assert.equal(st.last_code, null);
  }

  // ---- nối dây: lệnh gửi chữ đi qua sendWithRateLimitRetry; gửi file qua cổng; cả hai ghi lỗi; status có send_errors + send_gate
  {
    const send = source.slice(source.indexOf('case "send": {'), source.indexOf('case "send_attachment": {'));
    assert.match(send, /sendWithRateLimitRetry\([\s\S]{0,60}api\.sendMessage\(content/);
    assert.match(send, /noteSendError\(sendErrors, e, "text"\)/);
    const att = source.slice(source.indexOf('case "send_attachment": {'), source.indexOf('case "typing": {'));
    assert.match(att, /await sendGate\.pass\(Date\.now\(\) \+ SEND_GATE_FILE_WAIT_MS\)/);   // file: hạn chót riêng (gồm thời gian tải lên)
    assert.match(att, /noteSendError\(sendErrors, e, "attachment"\)/);
    assert.match(source, /send_errors: sendErrors/);
    assert.match(source, /send_gate: sendGate\.state/);
  }
  console.log("send-gate.test.js: OK");
})().catch((e) => { console.error(e); process.exit(1); });
