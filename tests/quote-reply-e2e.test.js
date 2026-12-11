"use strict";
// TRÍCH + TAG khi trả lời (theo luật từng nhóm):
// sidecar.js THẬT, zca-js giả. Đúng: (1) send có quote_msg_id của tin vừa nhận → sendMessage nhận gói quote dựng từ CHÍNH dữ liệu tin
// gốc (content, msgType, uidFrom, msgId, cliMsgId, ts, ttl, propertyExt) + tag; (2) quote_msg_id của tin chat KHÁC / không nhớ → gửi
// không trích + cảnh báo; (3) Zalo từ chối gói trích (lỗi dữ liệu) → gửi lại MỘT lần không trích, không tag; (4) hết giờ → không gửi lại.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const REPO = path.join(__dirname, "..");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zquote-"));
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
          content: "@Trung kiểm lại đơn AB00001", dName: "Anh An", msgType: "webchat", ttl: 0, propertyExt: { color: 0 } } }), 50);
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
      sendMessage: async (content, threadId) => {
        ghi({ op: "send", thread: threadId, msg: content.msg, quote: content.quote || null, mentions: content.mentions || null });
        if (content.quote && content.msg.includes("TU_CHOI")) { const e = new Error("Invalid quote message"); e.code = 114; throw e; }
        if (content.quote && content.msg.includes("HET_GIO")) throw new Error("Request timeout ETIMEDOUT");
        return { message: { msgId: "z1" } };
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
const TIN = "7712345678901";
const LENH = {
  trich: { op: "send", type: "group", thread_id: G, quote_msg_id: TIN, message: "<@555666777:Anh An> Dạ em nhận việc." },
  khac_chat: { op: "send", type: "group", thread_id: "999888777", quote_msg_id: TIN, message: "tin chat khác" },
  la: { op: "send", type: "group", thread_id: G, quote_msg_id: "7700000000000", message: "tin lạ" },
  tu_choi: { op: "send", type: "group", thread_id: G, quote_msg_id: TIN, message: "<@555666777:Anh An> TU_CHOI" },
  het_gio: { op: "send", type: "group", thread_id: G, quote_msg_id: TIN, message: "HET_GIO" },
};
const canh = [];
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
    if (ev.event === "warning") canh.push(String(ev.error || ""));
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
      const z = fs.readFileSync(ghi, "utf8").trim().split("\n").map((l) => JSON.parse(l));
      const theo = (chu) => z.filter((x) => x.msg.includes(chu));
      assert.equal(tra.trich.ok, true, JSON.stringify(tra.trich));
      const t = theo("Dạ em nhận việc.");
      assert.equal(t.length, 1);
      assert.deepEqual(t[0].quote, { content: "@Trung kiểm lại đơn AB00001", msgType: "webchat", propertyExt: { color: 0 }, uidFrom: "555666777",
        msgId: TIN, cliMsgId: "1763540000123", ts: t[0].quote.ts, ttl: 0 }, "gói trích dựng từ dữ liệu tin gốc");
      assert.ok(t[0].quote.ts, "có ts tin gốc");
      assert.equal(t[0].msg, "@Anh An Dạ em nhận việc.");
      assert.deepEqual(t[0].mentions, [{ pos: 0, len: 7, uid: "555666777" }], "tag người gửi đi cùng tin trích");
      for (const k of ["khac_chat", "la"]) assert.equal(tra[k].ok, true, k + ": vẫn gửi");
      assert.equal(theo("tin chat khác")[0].quote, null, "không trích tin của chat khác");
      assert.equal(theo("tin lạ")[0].quote, null, "không nhớ tin → không trích");
      assert.equal(canh.filter((c) => /không trích được tin/.test(c)).length, 2, "cảnh báo hai lần không trích: " + JSON.stringify(canh));
      assert.equal(tra.tu_choi.ok, true, "Zalo từ chối gói trích: gửi lại không trích thì ok");
      assert.deepEqual(theo("TU_CHOI").map((x) => [Boolean(x.quote), Boolean(x.mentions)]), [[true, true], [false, false]]);
      assert.equal(tra.het_gio.ok, false, "hết giờ: báo lỗi");
      assert.equal(theo("HET_GIO").length, 1, "hết giờ: không gửi lại (tin có thể đã tới)");
      console.log("quote-reply-e2e.test.js OK");
    } catch (e) {
      console.error(e.message);
      console.error("stderr:", err.slice(-1500));
      process.exitCode = 1;
    }
    fs.rmSync(tmp, { recursive: true, force: true });
  });
}
