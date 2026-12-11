"use strict";
// MỘT listener Zalo / tài khoản. Zalo chỉ giữ 1 kết nối NHẬN tin cho mỗi tài khoản: tiến trình nào mở
// listener thứ hai là listener của gateway bị đóng (code=1000) → tin tới trong khoảng nối lại bị MẤT. Ca gốc:
// một script node TỰ VIẾT gửi {op:"connect"} trần — sidecar mặc định bật listener.
// Vá từng script là đập chuột → luật đặt ở sidecar:
//   - chỉ tiến trình gateway (role:"gateway") mở listener; tiến trình khác chỉ mở khi xin listen:true VÀ gateway không sống;
//   - tiến trình không có listener gửi file KHÔNG phải ảnh (zca-js chờ websocket file_done) → chuyển phiếu cho gateway qua
// hàng đợi outbox (gateway gửi bằng kết nối nó đang giữ); gateway không sống thì mới mở listener tạm (không có gì để đá).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const crypto = require("node:crypto");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
function lay(name) {
  let s = source.indexOf(`\nasync function ${name}(`);
  if (s === -1) s = source.indexOf(`\nfunction ${name}(`);
  assert.notEqual(s, -1, `thiếu hàm ${name} trong sidecar.js`);
  const end = source.indexOf("\n}\n", s);
  return source.slice(s, end + 2);
}
const ham = new Function("fs", "path", "crypto",
  `${["gatewayAlive", "wantListener", "needsListener", "forwardViaOutbox"].map(lay).join("\n")}
   return { gatewayAlive, wantListener, needsListener, forwardViaOutbox };`)(fs, path, crypto);
const { gatewayAlive, wantListener, needsListener, forwardViaOutbox } = ham;

// 1. Ai được mở listener
assert.equal(wantListener({ op: "connect" }, true), false, "connect trần (script tạm) + gateway sống → KHÔNG listener");
assert.equal(wantListener({ op: "connect" }, false), false, "connect trần không cần listener (chỉ gửi chữ/ảnh; file thì mở khi cần)");
assert.equal(wantListener({ op: "connect", listen: true }, true), false, "xin listen:true mà gateway đang sống → KHÔNG (đá gateway)");
assert.equal(wantListener({ op: "connect", listen: true }, false), true, "xin listen:true khi gateway không sống → được");
assert.equal(wantListener({ op: "connect", role: "gateway" }, true), true, "gateway luôn có listener");
assert.equal(wantListener({ op: "connect", role: "gateway", qr: true }, false), true);

// 2. File nào cần listener (zca-js chờ websocket file_done cho file không phải ảnh)
assert.equal(needsListener(["/opt/data/a.pdf"]), true);
assert.equal(needsListener(["/opt/data/a.mp4"]), true);
assert.equal(needsListener(["/opt/data/a.JPG", "/opt/data/b.png", "/x/c.webp"]), false);
assert.equal(needsListener([]), false);

// 3. Gateway sống = adapter vừa ghi .gateway-alive (vòng outbox 3 giây/lần)
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "zalo-outbox-"));
const now = Date.now();
assert.equal(gatewayAlive(dir, now), false, "chưa có .gateway-alive → không sống");
fs.writeFileSync(path.join(dir, ".gateway-alive"), String(Math.floor(now / 1000) - 10));
assert.equal(gatewayAlive(dir, now), true, "ghi 10 giây trước → sống");
fs.writeFileSync(path.join(dir, ".gateway-alive"), String(Math.floor(now / 1000) - 120));
assert.equal(gatewayAlive(dir, now), false, "ghi 2 phút trước → coi như chết");
fs.writeFileSync(path.join(dir, ".gateway-alive"), "rác");
assert.equal(gatewayAlive(dir, now), false);

// 5. Tĩnh: sidecar dùng đúng các hàm trên ở đúng chỗ
assert.match(source, /case "connect": \{[\s\S]{0,400}establishConnection\(Boolean\(req\.qr\), wantListener\(req, gatewayAlive\(\)\)\)/,
  "connect phải quyết listener bằng wantListener(req, gatewayAlive())");
assert.match(source, /case "send_attachment": \{[\s\S]{0,900}if \(!listener && needsListener\(paths\)\) \{[\s\S]{0,300}forwardViaOutbox\(req, paths\)/,
  "send_attachment: không listener + file không phải ảnh → forwardViaOutbox (tiến trình có listener — gateway — gửi thẳng, không vòng)");
assert.match(lay("scheduleAutoReconnect"), /establishConnection\(false, sidecarRole === "gateway" \|\| !gatewayAlive\(\)\)/,
  "tự nối lại: chỉ gateway (hoặc khi gateway không sống) mới nối lại KÈM listener — listener tạm của script bị gateway vừa restart đá "
  + "mà tự nối lại kèm listener là đá qua lại (dấu 'listener closed mỗi 12 giây')");
assert.match(lay("startListener"), /logListenerStart\(/, "mở listener phải ghi vết (pid, tiến trình cha) để truy lần đóng sau");

// 4. Chuyển phiếu qua outbox: gateway giả nhận phiếu, trả .done.json
(async () => {
  const req = { op: "send_attachment", thread_id: "800000000000000325", type: "group", caption: "Cảnh báo" };
  const fake = setInterval(() => {
    for (const f of fs.readdirSync(dir)) {
      if (!/^[A-Za-z0-9_-]{1,80}\.json$/.test(f) || f.endsWith(".done.json")) continue;   // đúng luật nhận phiếu của adapter
      const body = JSON.parse(fs.readFileSync(path.join(dir, f), "utf8"));
      fs.unlinkSync(path.join(dir, f));
      const ok = body.chat_id === "800000000000000325" && body.type === "group" && body.message === "Cảnh báo"
        && JSON.stringify(body.media) === JSON.stringify(["/opt/data/x/a.pdf"]);
      fs.writeFileSync(path.join(dir, f.replace(/\.json$/, ".done.json")),
        JSON.stringify(ok ? { ok: true, message_id: "8368859075012", via: "gateway" } : { ok: false, error: "phiếu sai: " + JSON.stringify(body) }));
    }
  }, 20);
  const r = await forwardViaOutbox(req, ["/opt/data/x/a.pdf"], { dir, timeoutMs: 3000, pollMs: 20 });
  clearInterval(fake);
  assert.deepEqual(r, { ok: true, msg_id: "8368859075012", via: "gateway-outbox" });
  assert.deepEqual(fs.readdirSync(dir).filter((f) => f.endsWith(".json")), [], "dọn .done.json sau khi đọc");

  // gateway báo lỗi → trả lỗi
  const fake2 = setInterval(() => {
    for (const f of fs.readdirSync(dir)) if (/^[A-Za-z0-9_-]+\.json$/.test(f) && !f.endsWith(".done.json")) {
      fs.unlinkSync(path.join(dir, f));
      fs.writeFileSync(path.join(dir, f.replace(/\.json$/, ".done.json")), JSON.stringify({ ok: false, error: "GROUP GUARD chặn" }));
    }
  }, 20);
  const r2 = await forwardViaOutbox(req, ["/opt/data/x/a.pdf"], { dir, timeoutMs: 3000, pollMs: 20 });
  clearInterval(fake2);
  assert.equal(r2.ok, false); assert.match(r2.error, /GROUP GUARD/);

  // gateway không trả lời → hết giờ, báo rõ đừng gửi lại ngay (phiếu có thể vẫn được gửi muộn)
  const r3 = await forwardViaOutbox(req, ["/opt/data/x/a.pdf"], { dir, timeoutMs: 150, pollMs: 20 });
  assert.equal(r3.ok, false); assert.match(r3.error, /KHÔNG gửi lại/);

  fs.rmSync(dir, { recursive: true, force: true });
  console.log("listener ownership test passed");
})().catch((e) => { console.error(e); process.exit(1); });
