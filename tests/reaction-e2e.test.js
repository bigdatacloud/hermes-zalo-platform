"use strict";
// THẢ CẢM XÚC: chạy sidecar.js THẬT với zca-js giả.
// Đúng: (1) tin tới mang cli_msg_id (addReaction cần cả msgId lẫn cliMsgId); (2) lệnh react đúng → addReaction(Reactions.LIKE / HEART,
// { data:{msgId, cliMsgId}, threadId, type: Group }); (3) cảm xúc ngoài cam-xuc.json, mã không phải số → báo lỗi, KHÔNG gọi Zalo;
// (4) Zalo hết giờ → ok:false + timeout:true, chỉ một lần gọi (không thả lại); (5) token <react:…> lọt tới lệnh send → không hiện trong chữ.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const REPO = path.join(__dirname, "..");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zreact-"));
fs.mkdirSync(path.join(tmp, "sidecar"));
for (const f of ["sidecar.js", "markdown-to-zalo.js", "status-audit.js", "group-monitor.js", "zca-bigint.js", "cam-xuc.json"]) {
  fs.copyFileSync(path.join(REPO, "sidecar", f), path.join(tmp, "sidecar", f));
}
const ghi = path.join(tmp, "zalo.jsonl");
fs.mkdirSync(path.join(tmp, "node_modules", "zca-js"), { recursive: true });
fs.writeFileSync(path.join(tmp, "node_modules", "zca-js", "index.js"), `"use strict";
const fs = require("node:fs");
const { EventEmitter } = require("node:events");
const ThreadType = { User: 0, Group: 1 };
const Reactions = { LIKE: "/-strong", HEART: "/-heart", HAHA: ":>", WOW: ":o", CRY: ":-((", ANGRY: ":-h" };
const ghi = (x) => fs.appendFileSync(${JSON.stringify(ghi)}, JSON.stringify(x) + "\\n");
class Listener extends EventEmitter {
  ctx = { settings: { features: { socket: { ping_interval: 180000 } } } };
  onConnected(cb) { this._con = cb; } onClosed(cb) { this._clo = cb; } onError(cb) { this._err = cb; } onMessage(cb) { this._msg = cb; }
  start() {
    setTimeout(() => {
      this._con(); this.emit("cipher_key");
      setTimeout(() => this._msg && this._msg({ type: ThreadType.Group, isSelf: false, threadId: "8000000000000000322",
        data: { msgId: "7712345678901", cliMsgId: "1763540000123", uidFrom: "555666777", idTo: "8000000000000000322", ts: String(Date.now()),
          content: "@Trung kiểm lại đơn AB00001", dName: "Anh An" } }), 50);
    }, 20);
    return new Promise(() => {});
  }
  stop() { if (this.stopped) return; this.stopped = true; if (this._clo) this._clo(1000, "stop"); }
  requestOldMessages(type) { setImmediate(() => this.emit("old_messages", [], type)); }
}
class Zalo {
  async login() {
    return { listener: new Listener(), fetchAccountInfo: async () => ({ profile: { userId: "999" } }), getOwnId: () => "999",
      getContext: () => ({}),
      sendMessage: async (content, threadId) => { ghi({ op: "send", thread: threadId, msg: content.msg }); return { message: { msgId: "z1" } }; },
      addReaction: async (icon, dest) => {
        ghi({ op: "react", icon, dest });
        if (dest.data.msgId === "7799999999999") throw new Error("Request timeout ETIMEDOUT");
        return { msgIds: [Number(dest.data.msgId)] };
      } };
  }
}
module.exports = { Zalo, ThreadType, Reactions };
`);
const cred = path.join(tmp, "credentials.json");
fs.writeFileSync(cred, JSON.stringify({ imei: "x", cookie: [], userAgent: "x" }));
fs.mkdirSync(path.join(tmp, "outbox"));
const env = { ...process.env, NODE_PATH: path.join(REPO, "node_modules"), ZALO_USER_CRED_PATH: cred,
  ZALO_USER_STATUS_PATH: path.join(tmp, "status.json"), ZALO_USER_LISTENER_LOG: path.join(tmp, "listener-starts.log"),
  ZALO_USER_OLDMSG_CURSOR: path.join(tmp, "old-msg-cursor.json"), ZALO_USER_SEND_OUTBOX: path.join(tmp, "outbox"),
  ZALO_USER_DEAF_POLL_MS: "600000", ZALO_USER_KEEPALIVE_INTERVAL_MS: "600000" };
const child = spawn(process.execPath, [path.join(tmp, "sidecar", "sidecar.js")], { env, stdio: ["pipe", "pipe", "pipe"] });
const daThoat = new Promise((r) => child.on("exit", r));
const G = "8000000000000000322";
const base = { op: "react", type: "group", thread_id: G, cli_msg_id: "1763540000123" };
const LENH = {
  like: { ...base, msg_id: "7712345678901", icon: "like" },
  heart: { ...base, msg_id: "7712345678901", icon: "heart" },
  la: { ...base, msg_id: "7712345678901", icon: "shit" },
  proto: { ...base, msg_id: "7712345678901", icon: "__proto__" },
  sai_ma: { ...base, msg_id: "77abc", icon: "like" },
  het_gio: { ...base, msg_id: "7799999999999", icon: "like" },
  chu: { op: "send", type: "group", thread_id: G, message: "<react:like:7712345678901> Dạ em nhận <react:heart>" },
};
const tra = {};
let tinToi = null;
let err = "", buf = "";
child.stderr.on("data", (d) => { err += d; });
function guiLenh() {
  for (const [rid, l] of Object.entries(LENH)) child.stdin.write(JSON.stringify({ ...l, request_id: rid }) + "\n");
}
child.stdout.on("data", (d) => {
  buf += d;
  let i;
  while ((i = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, i);
    buf = buf.slice(i + 1);
    let ev;
    try { ev = JSON.parse(line); } catch (_) { continue; }
    if (ev.event === "message" && !tinToi) { tinToi = ev.message; guiLenh(); }
    if (ev.request_id && LENH[ev.request_id]) {
      tra[ev.request_id] = ev;
      if (Object.keys(tra).length === Object.keys(LENH).length) setTimeout(dung, 300);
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
      assert.ok(tinToi, "có tin tới");
      assert.equal(tinToi.message_id, "7712345678901");
      assert.equal(tinToi.cli_msg_id, "1763540000123", "tin tới mang cli_msg_id");
      const z = fs.readFileSync(ghi, "utf8").trim().split("\n").map((l) => JSON.parse(l));
      const react = z.filter((x) => x.op === "react");
      assert.equal(tra.like.ok, true, "like: " + JSON.stringify(tra.like));
      assert.equal(tra.heart.ok, true, "heart: " + JSON.stringify(tra.heart));
      assert.deepEqual(react.find((x) => x.icon === "/-strong").dest,
        { data: { msgId: "7712345678901", cliMsgId: "1763540000123" }, threadId: G, type: 1 }, "đúng tin, đúng nhóm, kiểu Group");
      assert.ok(react.some((x) => x.icon === "/-heart"), "thả tim");
      for (const k of ["la", "proto", "sai_ma"]) {
        assert.equal(tra[k].ok, false, k);
        assert.match(String(tra[k].error), /^react:/, k);
      }
      assert.equal(tra.het_gio.ok, false);
      assert.equal(tra.het_gio.timeout, true, "hết giờ đánh dấu timeout (adapter không gửi chữ dự phòng)");
      assert.equal(react.filter((x) => x.dest.data.msgId === "7799999999999").length, 1, "hết giờ: không thả lại");
      assert.equal(react.length, 3, "chỉ like + heart + một lần hết giờ chạm Zalo: " + JSON.stringify(react));
      assert.equal(tra.chu.ok, true);
      assert.deepEqual(z.filter((x) => x.op === "send").map((x) => x.msg), [" Dạ em nhận "], "token cảm xúc không bao giờ hiện trong chữ");
      console.log("reaction-e2e.test.js OK");
    } catch (e) {
      console.error(e.message);
      console.error("stderr:", err.slice(-1500));
      process.exitCode = 1;
    }
    fs.rmSync(tmp, { recursive: true, force: true });
  });
}
