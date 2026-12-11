"use strict";
// Sổ gửi đi chạy sidecar.js THẬT với zca-js giả: (1) tin chữ → một dòng gui (profile / khoá từ so_gui); (2) hai ảnh kèm chú
// thích → ba dòng gui (chữ + từng ảnh), kết quả lệnh có msg_ids đủ ba mã; (3) listener nhận lại tin của chính mình → dòng vong có
// cliMsgId, tin người khác không vào sổ; (4) sổ đặt ở chỗ không ghi được → lệnh gửi vẫn ok.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const REPO = path.join(__dirname, "..");
const G = "8000000000000000331";

function dung(tmp, soDir, onLine) {
  fs.mkdirSync(path.join(tmp, "sidecar"), { recursive: true });
  for (const f of ["sidecar.js", "markdown-to-zalo.js", "status-audit.js", "group-monitor.js", "zca-bigint.js", "cam-xuc.json", "so-gui-di.js"]) {
    fs.copyFileSync(path.join(REPO, "sidecar", f), path.join(tmp, "sidecar", f));
  }
  fs.mkdirSync(path.join(tmp, "node_modules", "zca-js"), { recursive: true });
  fs.writeFileSync(path.join(tmp, "node_modules", "zca-js", "index.js"), `"use strict";
const { EventEmitter } = require("node:events");
const ThreadType = { User: 0, Group: 1 };
class Listener extends EventEmitter {
  ctx = { settings: { features: { socket: { ping_interval: 180000 } } } };
  onConnected(cb) { this._con = cb; } onClosed(cb) { this._clo = cb; } onError(cb) { this._err = cb; } onMessage(cb) { this._msg = cb; }
  start() {
    setTimeout(() => {
      this._con(); this.emit("cipher_key");
      setTimeout(() => {
        this._msg({ type: ThreadType.Group, isSelf: true, threadId: "${G}", data: { msgId: "8500000000002", cliMsgId: "1795613445001",
          uidFrom: "0", idTo: "${G}", ts: "1795613445743", msgType: "chat.photo", content: { href: "https://x/a.jpg" }, dName: "trợ lý" } });
        this._msg({ type: ThreadType.Group, isSelf: false, threadId: "${G}", data: { msgId: "777", cliMsgId: "778",
          uidFrom: "555", idTo: "${G}", ts: String(Date.now()), content: "chào", dName: "Người khác" } });
      }, 50);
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
      sendMessage: async (content) => content.attachments
        ? { message: { msgId: "a0" }, attachment: [{ msgId: "a1" }, { msgId: "a2" }] }
        : { message: { msgId: "z1" }, attachment: [] } };
  }
}
module.exports = { Zalo, ThreadType, Reactions: {} };
`);
  const cred = path.join(tmp, "credentials.json");
  fs.writeFileSync(cred, JSON.stringify({ imei: "x", cookie: [], userAgent: "x" }));
  fs.mkdirSync(path.join(tmp, "outbox"), { recursive: true });
  for (const f of ["a.png", "b.jpg"]) fs.writeFileSync(path.join(tmp, f), "x");
  const env = { ...process.env, NODE_PATH: path.join(REPO, "node_modules"), ZALO_USER_CRED_PATH: cred,
    ZALO_USER_STATUS_PATH: path.join(tmp, "status.json"), ZALO_USER_LISTENER_LOG: path.join(tmp, "listener-starts.log"),
    ZALO_USER_OLDMSG_CURSOR: path.join(tmp, "old-msg-cursor.json"), ZALO_USER_SEND_OUTBOX: path.join(tmp, "outbox"),
    ZALO_USER_ALLOWED_UPLOAD_DIRS: tmp, ZALO_USER_DEAF_POLL_MS: "600000", ZALO_USER_KEEPALIVE_INTERVAL_MS: "600000",
    SO_GUI_DI_DIR: soDir, SO_GUI_PROFILE: "tro-ly-nam", SO_GUI_KHOA: "" };
  const child = spawn(process.execPath, [path.join(tmp, "sidecar", "sidecar.js")], { env, stdio: ["pipe", "pipe", "pipe"] });
  let buf = "", err = "";
  child.stderr.on("data", (d) => { err += d; });
  child.stdout.on("data", (d) => {
    buf += d;
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i);
      buf = buf.slice(i + 1);
      try { onLine(JSON.parse(line), child); } catch (_) { /* dòng không phải JSON */ }
    }
  });
  child.stdin.write(JSON.stringify({ op: "connect", role: "gateway", request_id: "c1" }) + "\n");
  return { child, exited: new Promise((r) => child.on("exit", r)), err: () => err };
}

function chay(soDir) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zsogui-"));
  const tra = {};
  let soTin = 0, sent = false;
  return new Promise((resolve) => {
    let h;
    const xong = () => { if (xong.d) return; xong.d = true; h.child.stdin.end(); h.exited.then(() => resolve({ tmp, tra, err: h.err() })); };
    h = dung(tmp, soDir || path.join(tmp, "so"), (ev, child) => {
      if (ev.event === "message") soTin++;
      if (soTin >= 2 && !sent) {
        sent = true;
        child.stdin.write(JSON.stringify({ op: "send", type: "group", thread_id: G, message: "Việc đã lưu V001", so_gui: { khoa: "hop_dinh_ky_the" }, request_id: "chu" }) + "\n");
        child.stdin.write(JSON.stringify({ op: "send_attachment", type: "group", thread_id: G, caption: "Thẻ việc",
          paths: [path.join(tmp, "a.png"), path.join(tmp, "b.jpg")], request_id: "anh" }) + "\n");
      }
      if (ev.request_id === "chu" || ev.request_id === "anh") {
        tra[ev.request_id] = ev;
        if (tra.chu && tra.anh) setTimeout(xong, 300);
      }
    });
    setTimeout(xong, 30_000);
  });
}

(async () => {
  try {
    const a = await chay();
    assert.equal(a.tra.chu && a.tra.chu.ok, true, "gửi chữ: " + JSON.stringify(a.tra.chu));
    assert.equal(a.tra.anh && a.tra.anh.ok, true, "gửi ảnh: " + JSON.stringify(a.tra.anh));
    assert.deepEqual(a.tra.anh.msg_ids, ["a0", "a1", "a2"], "kết quả có đủ mọi mã");
    const lines = fs.readFileSync(path.join(a.tmp, "so", "zalo-user.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l));
    const gui = lines.filter((l) => l.loai === "gui");
    assert.deepEqual(gui.map((l) => [l.ma_tin, l.phan]).sort(), [["a0", "chu"], ["a1", "anh"], ["a2", "anh"], ["z1", "chu"]]);
    assert.deepEqual(gui.filter((l) => l.ma_tin === "z1").map((l) => [l.chat_id, l.kieu, l.profile, l.khoa]), [[G, "group", "tro-ly-nam", "hop_dinh_ky_the"]]);
    const vong = lines.filter((l) => l.loai === "vong");
    assert.deepEqual(vong.map((l) => [l.ma_tin, l.ma_tin_cli, l.chat_id]), [["8500000000002", "1795613445001", G]], "chỉ tin của mình, có cliMsgId");

    const tmpHong = fs.mkdtempSync(path.join(os.tmpdir(), "zsogui-hong-"));
    const tepChan = path.join(tmpHong, "la-tep");
    fs.writeFileSync(tepChan, "x");   // thư mục sổ là một TỆP → không tạo / ghi được
    const b = await chay(path.join(tepChan, "so"));
    assert.equal(b.tra.chu && b.tra.chu.ok, true, "sổ hỏng: gửi chữ vẫn ok " + JSON.stringify(b.tra.chu));
    assert.equal(b.tra.anh && b.tra.anh.ok, true, "sổ hỏng: gửi ảnh vẫn ok");
    for (const d of [a.tmp, b.tmp, tmpHong]) fs.rmSync(d, { recursive: true, force: true });
    console.log("so-gui-di-e2e.test.js OK");
  } catch (e) {
    console.error(e.message);
    process.exitCode = 1;
  }
})();
