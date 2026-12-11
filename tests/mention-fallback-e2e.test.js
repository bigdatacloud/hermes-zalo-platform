"use strict";
// TAG BỊ TỪ CHỐI: chạy sidecar.js THẬT với zca-js giả.
// Đúng: (1) nhóm Zalo nhận tag → gửi một lần, có mentions; (2) Zalo từ chối gói tag (lỗi dữ liệu) → gửi lại MỘT lần KHÔNG tag, lệnh ok,
// có cảnh báo; (3) lỗi mạng / hết giờ khi có tag → KHÔNG gửi lại (có thể tin đã tới — tránh tin đôi), lệnh báo lỗi.
// MENTION_E2E_SIDECAR=<bản cũ> để thấy ĐỎ.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const REPO = path.join(__dirname, "..");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zmen-"));
fs.mkdirSync(path.join(tmp, "sidecar"));
for (const f of ["sidecar.js", "markdown-to-zalo.js", "status-audit.js", "group-monitor.js", "zca-bigint.js"]) {
  const src = f === "sidecar.js" && process.env.MENTION_E2E_SIDECAR ? process.env.MENTION_E2E_SIDECAR : path.join(REPO, "sidecar", f);
  fs.copyFileSync(src, path.join(tmp, "sidecar", f));
}
const daGui = path.join(tmp, "da-gui.jsonl");
fs.mkdirSync(path.join(tmp, "node_modules", "zca-js"), { recursive: true });
fs.writeFileSync(path.join(tmp, "node_modules", "zca-js", "index.js"), `"use strict";
const fs = require("node:fs");
const { EventEmitter } = require("node:events");
const ThreadType = { User: 0, Group: 1 };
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
        n += 1;
        fs.appendFileSync(${JSON.stringify(daGui)}, JSON.stringify({ thread: threadId, msg: content.msg, mentions: content.mentions || null }) + "\\n");
        if (content.mentions && String(threadId).endsWith("1")) { const e = new Error("Invalid mention info"); e.code = 114; throw e; }
        if (content.mentions && String(threadId).endsWith("2")) { const e = new Error("Request timeout ETIMEDOUT"); throw e; }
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
const daThoat = new Promise((r) => child.on("exit", r));   // gắn NGAY: sidecar chết sớm thì test vẫn kiểm (không im lặng xanh)
const MSG = "<@8000000000000000114:Khôi> nhờ xem lại bảng kê.";
const LENH = { s0: "7770", s1: "7771", s2: "7772" };   // đuôi 0: nhận tag · 1: từ chối gói tag · 2: hết giờ khi có tag
const tra = {};
const canh = [];
let err = "", buf = "";
child.stderr.on("data", (d) => { err += d; });
child.stdout.on("data", (d) => {
  buf += d;
  let i;
  while ((i = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, i);
    buf = buf.slice(i + 1);
    let ev;
    try { ev = JSON.parse(line); } catch (_) { continue; }
    if (ev.event === "warning") canh.push(String(ev.error || ""));
    if (ev.request_id === "c1") {
      for (const [rid, th] of Object.entries(LENH)) child.stdin.write(JSON.stringify({ op: "send", type: "group", thread_id: th, message: MSG, request_id: rid }) + "\n");
    } else if (ev.request_id && LENH[ev.request_id]) {
      tra[ev.request_id] = ev;
      if (Object.keys(tra).length === 3) setTimeout(dung, 300);
    }
  }
});
child.stdin.write(JSON.stringify({ op: "connect", role: "gateway", request_id: "c1" }) + "\n");
const tran = setTimeout(dung, 60_000);

function dung() {
  if (dung.xong) return;
  dung.xong = true;
  clearTimeout(tran);
  child.stdin.end();
  daThoat.then(() => {
    try {
      const z = fs.readFileSync(daGui, "utf8").trim().split("\n").map((l) => JSON.parse(l));
      const theo = (th) => z.filter((x) => x.thread === th);
      assert.equal(tra.s0 && tra.s0.ok, true, "nhận tag: ok");
      assert.deepEqual(theo("7770").map((x) => [x.msg, x.mentions]), [["@Khôi nhờ xem lại bảng kê.", [{ pos: 0, uid: "8000000000000000114", len: 5 }]]]);
      assert.equal(tra.s1 && tra.s1.ok, true, "từ chối gói tag: gửi lại không tag thì ok — " + JSON.stringify(tra.s1));
      assert.deepEqual(theo("7771").map((x) => x.mentions === null), [false, true], "lần 1 có tag, lần 2 không tag");
      assert.ok(canh.some((c) => /tag/i.test(c)), "có cảnh báo tag bị từ chối: " + JSON.stringify(canh));
      assert.equal(tra.s2 && tra.s2.ok, false, "hết giờ khi có tag: báo lỗi, không gửi lại");
      assert.equal(theo("7772").length, 1, "hết giờ: Zalo chỉ nhận đúng một lần thử");
      console.log("mention-fallback-e2e.test.js OK");
    } catch (e) {
      console.error(e.message);
      console.error("stderr:", err.slice(-1500));
      process.exitCode = 1;
    }
    fs.rmSync(tmp, { recursive: true, force: true });
  });
}
