"use strict";
// ĐẦU-CUỐI: chạy sidecar.js THẬT với zca-js giả có BỘ GIỚI HẠN tốc độ gửi (cửa sổ trượt), tái hiện "15+ nhóm cùng trả
// lời": N lệnh gửi chữ tới cùng lúc từ 15 nhóm. Zalo giả từ chối bằng chữ TIẾNG VIỆT (chưa có mẫu thật).
// Đúng: mọi lệnh có ĐÚNG MỘT kết quả ok; Zalo nhận mỗi câu ĐÚNG MỘT lần (từ chối = chưa tới → gửi lại không trùng); mọi kết quả về
// TRƯỚC thời gian adapter chờ sidecar (SEND_TIMEOUT_S — quá thì báo "hết giờ / không rõ kết quả", các đoạn sau của câu bị bỏ); cổng ghi đã bật + có mẫu lỗi.
// Kịch bản: RL_E2E_N lệnh (mặc định 40), giới hạn 5 tin / 2 giây. RL_E2E_SIDECAR=<bản cũ> để thấy ĐỎ.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const REPO = path.join(__dirname, "..");
const N = Number(process.env.RL_E2E_N || 40);
// adapter chờ sidecar gửi một đoạn chữ SEND_TIMEOUT_S giây — đọc từ lõi core/adapter.py (quá = adapter báo hết giờ dù câu
// vẫn tới muộn)
const HAN_ADAPTER_MS = 1000 * Number((fs.readFileSync(path.join(REPO, "core", "adapter.py"), "utf8").match(/^SEND_TIMEOUT_S = (\d+)/m) || [0, 60])[1]);
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zrl-"));
fs.mkdirSync(path.join(tmp, "sidecar"));
for (const f of ["sidecar.js", "markdown-to-zalo.js", "status-audit.js", "group-monitor.js", "zca-bigint.js"]) {
  const src = f === "sidecar.js" && process.env.RL_E2E_SIDECAR ? process.env.RL_E2E_SIDECAR : path.join(REPO, "sidecar", f);
  fs.copyFileSync(src, path.join(tmp, "sidecar", f));
}
const daGui = path.join(tmp, "da-gui.jsonl");
fs.mkdirSync(path.join(tmp, "node_modules", "zca-js"), { recursive: true });
fs.writeFileSync(path.join(tmp, "node_modules", "zca-js", "index.js"), `"use strict";
const fs = require("node:fs");
const { EventEmitter } = require("node:events");
const ThreadType = { User: 0, Group: 1 };
const CUA_SO_MS = 2000, TOI_DA = 5;     // giới hạn giả: 5 tin / 2 giây cả tài khoản
const lan = [];
let n = 0;
class Listener extends EventEmitter {
  ctx = { settings: { features: { socket: { ping_interval: 180000 } } } };
  onConnected(cb) { this._con = cb; } onClosed(cb) { this._clo = cb; } onError(cb) { this._err = cb; } onMessage(cb) { this._msg = cb; }
  start() { setTimeout(() => { this._con(); this.emit("cipher_key"); }, 20); return new Promise(() => {}); }
  stop() { if (this.stopped) return; this.stopped = true; if (this._clo) this._clo(1000, "stop"); }
  requestOldMessages(type) { setImmediate(() => this.emit("old_messages", [], type)); }
}
class Zalo {
  async login() {
    return { listener: new Listener(), fetchAccountInfo: async () => ({ profile: { userId: "999" } }), getOwnId: () => "999",
      getContext: () => ({}),
      sendMessage: async (content, threadId) => {
        const now = Date.now();
        while (lan.length && now - lan[0] >= CUA_SO_MS) lan.shift();
        if (lan.length >= TOI_DA) {
          const e = new Error("Bạn gửi quá nhiều tin nhắn trong thời gian ngắn, vui lòng thử lại sau");
          e.code = 221;
          throw e;
        }
        lan.push(now);
        n += 1;
        fs.appendFileSync(${JSON.stringify(daGui)}, JSON.stringify({ t: now, thread: threadId, msg: content.msg }) + "\\n");
        return { message: { msgId: "z" + n } };
      } };
  }
}
module.exports = { Zalo, ThreadType };
`);
const cred = path.join(tmp, "credentials.json");
fs.writeFileSync(cred, JSON.stringify({ imei: "x", cookie: [], userAgent: "x" }));
fs.mkdirSync(path.join(tmp, "outbox"));
const env = { ...process.env, NODE_PATH: path.join(REPO, "node_modules"), ZALO_USER_CRED_PATH: cred,
  ZALO_USER_STATUS_PATH: path.join(tmp, "status.json"), ZALO_USER_LISTENER_LOG: path.join(tmp, "listener-starts.log"),
  ZALO_USER_OLDMSG_CURSOR: path.join(tmp, "old-msg-cursor.json"), ZALO_USER_SEND_OUTBOX: path.join(tmp, "outbox"),
  ZALO_USER_DEAF_POLL_MS: "600000", ZALO_USER_KEEPALIVE_INTERVAL_MS: "600000" };
const child = spawn(process.execPath, [path.join(tmp, "sidecar", "sidecar.js")], { env, stdio: ["pipe", "pipe", "pipe"] });
const tra = new Map();      // request_id -> [kết quả]
const gui = new Map();      // request_id -> lúc gửi lệnh
let err = "";
let buf = "";
let daConnect = false;
child.stderr.on("data", (d) => { err += d; });
child.stdout.on("data", (d) => {
  buf += d;
  let i;
  while ((i = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, i);
    buf = buf.slice(i + 1);
    if (!line.trim()) continue;
    let ev;
    try { ev = JSON.parse(line); } catch (_) { continue; }
    if (ev.request_id === "c1" && !daConnect) {
      daConnect = true;
      assert.equal(ev.ok, true, "connect: " + line);
      for (let k = 0; k < N; k += 1) {   // 15 nhóm, cùng một lúc
        const rid = "s" + k;
        gui.set(rid, Date.now());
        child.stdin.write(JSON.stringify({ op: "send", type: "group", thread_id: "88800" + String(k % 15).padStart(2, "0"),
          message: "câu trả lời " + k, request_id: rid }) + "\n");
      }
    } else if (ev.request_id && ev.request_id[0] === "s") {
      if (!tra.has(ev.request_id)) tra.set(ev.request_id, []);
      tra.get(ev.request_id).push({ ok: ev.ok, error: ev.error, ms: Date.now() - gui.get(ev.request_id) });
      if (tra.size === N) setTimeout(dung, 500);
    }
  }
});
child.stdin.write(JSON.stringify({ op: "connect", role: "gateway", request_id: "c1" }) + "\n");
const tran = setTimeout(dung, 150_000);

function dung() {
  if (dung.xong) return;
  dung.xong = true;
  clearTimeout(tran);
  child.stdin.end();
  child.on("exit", () => {
    try {
      const kq = [...tra.entries()];
      assert.equal(kq.length, N, `mọi lệnh phải có kết quả (${kq.length}/${N})`);
      const hong = kq.filter(([, r]) => r.length !== 1 || !r[0].ok);
      assert.deepEqual(hong.map(([id, r]) => [id, r.map((x) => x.error)]).slice(0, 5), [], `mọi lệnh ĐÚNG MỘT kết quả ok (hỏng ${hong.length})`);
      const tre = kq.map(([, r]) => r[0].ms);
      const cham = Math.max(...tre);
      const zalo = fs.readFileSync(daGui, "utf8").trim().split("\n").map((l) => JSON.parse(l));
      assert.equal(zalo.length, N, `Zalo nhận đúng ${N} câu (có ${zalo.length})`);
      assert.equal(new Set(zalo.map((z) => z.msg)).size, N, "không câu nào tới Zalo hai lần");
      assert.ok(cham < HAN_ADAPTER_MS, `kết quả chậm nhất ${cham} ms phải về trước ${HAN_ADAPTER_MS} ms của adapter (quá = 'hết giờ / không rõ kết quả')`);
      const st = JSON.parse(fs.readFileSync(path.join(tmp, "status.json"), "utf8")).observability;
      assert.ok(st.send_gate.engaged >= 1, "cổng gửi đã bật: " + JSON.stringify(st.send_gate));
      console.log(`ratelimit-e2e.test.js OK N=${N}: ${N} câu tới Zalo đúng 1 lần, chậm nhất ${(cham / 1000).toFixed(1)} giây, ` +
        `cổng bật ${st.send_gate.engaged} lần, chờ lâu nhất ${st.send_gate.max_wait_ms} ms`);
    } catch (e) {
      console.error(e.message);
      console.error("stderr:", err.slice(-1500));
      process.exitCode = 1;
    }
    fs.rmSync(tmp, { recursive: true, force: true });
  });
}
