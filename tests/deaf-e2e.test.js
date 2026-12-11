"use strict";
// ĐẦU-CUỐI: chạy sidecar.js THẬT với zca-js giả (thư mục tạm, không đụng mạng / tài khoản thật), tái hiện ca listener điếc:
// lần nối 1: tin m1 đẩy bình thường → Zalo NGỪNG đẩy (m2, m3 chỉ có khi hỏi requestOldMessages)
//     ⇒ nhịp hỏi phát bù m2, m3 (cờ recovered) + listener_deaf(missed=2) + nối lại (đăng nhập lần 2) — không mất, không trùng
// lần nối 2: m4 đẩy bình thường; lấy bù sau khi nối thấy m4 đã có → không phát lại; Zalo lại ngừng đẩy m5, m6 + m7 (vừa gửi)
//     ⇒ phát bù m5, m6, m7; trong 15 phút nghỉ chỉ cảnh báo, KHÔNG nối lại lần 3; m7 tới muộn qua đường đẩy bị chặn trùng
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const REPO = path.join(__dirname, "..");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zdeaf-"));
fs.mkdirSync(path.join(tmp, "sidecar"));
for (const f of ["sidecar.js", "markdown-to-zalo.js", "status-audit.js", "group-monitor.js", "zca-bigint.js"]) {
  const src = f === "sidecar.js" && process.env.DEAF_E2E_SIDECAR ? process.env.DEAF_E2E_SIDECAR : path.join(REPO, "sidecar", f);
  fs.copyFileSync(src, path.join(tmp, "sidecar", f));   // DEAF_E2E_SIDECAR: chạy với bản cũ để thấy test ĐỎ
}
fs.mkdirSync(path.join(tmp, "node_modules", "zca-js"), { recursive: true });
fs.writeFileSync(path.join(tmp, "node_modules", "zca-js", "index.js"), `"use strict";
const { EventEmitter } = require("node:events");
const ThreadType = { User: 0, Group: 1 };
const T = Date.now();
const G = "777000111";
const store = [];          // mọi tin "đã gửi" lên Zalo (theo thứ tự)
let logins = 0;
let deaf = false;
const BURST = Number(process.env.DEAF_E2E_BURST || 0);
const mk = (id, ts, g = G) => ({ type: ThreadType.Group, isSelf: false, threadId: g,
  data: { msgId: id, uidFrom: "555", idTo: g, ts: String(ts), content: "tin " + id, dName: "A" } });
class Listener extends EventEmitter {
  // chu kỳ ping Zalo cấp (thật: 180 giây) — rút ngắn theo nhịp hỏi 300 ms của phép thử; zca giả KHÔNG gửi ping nên L-10 đi đường
  // dự phòng của neo (sau khi nối chờ 1,5 chu kỳ không ping rồi bộ đếm giờ mới hỏi)
  ctx = { settings: { features: { socket: { ping_interval: 200 } } } };
  onConnected(cb) { this._con = cb; } onClosed(cb) { this._clo = cb; } onError(cb) { this._err = cb; } onMessage(cb) { this._msg = cb; }
  send(m) { store.push(m); if (!deaf && this._msg && !this.stopped) this._msg(m); }
  start() {
    const lan = logins;
    setTimeout(() => { this._con(); this.emit("cipher_key"); }, 20);
    if (lan === 1) {
      setTimeout(() => this.send(mk("m1", T - 120000)), 100);
      setTimeout(() => {
        deaf = true;
        this.send(mk("m2", T - 90000));
        for (let i = 0; i < BURST; i += 1) this.send(mk("b" + i, T - 89990 + i, "7770002" + String(i % 15).padStart(2, "0")));
        this.send(mk("m3", T - 80000));
      }, 200);
    } else {
      deaf = false;
      setTimeout(() => this.send(mk("m4", T - 70000)), 100);
      setTimeout(() => { deaf = true; this.send(mk("m5", T - 60000)); this.send(mk("m6", T - 50000)); this.send(mk("m7", Date.now())); }, 300);
      setTimeout(() => { deaf = false; const m7 = store.find((m) => m.data.msgId === "m7"); if (this._msg) this._msg(m7); }, 3500);
    }
    return new Promise(() => {});
  }
  stop() { if (this.stopped) return; this.stopped = true; if (this._clo) this._clo(1000, "stop"); }
  requestOldMessages(type, lastId) {
    process.stderr.write("REQ " + type + " " + lastId + "\\n");
    const moc = store.find((m) => m.data.msgId === lastId);
    const out = moc ? store.filter((m) => m.type === type && Number(m.data.ts) > Number(moc.data.ts)).slice(0, 50) : [];
    setImmediate(() => this.emit("old_messages", out, type));
  }
}
class Zalo {
  constructor() {}
  async login() {
    logins += 1;
    process.stderr.write("LOGIN " + logins + "\\n");
    if (logins >= 2) await new Promise((r) => setTimeout(r, 1500));   // đăng nhập lại mất 1,5 giây — api = null trong lúc đó
    return { listener: new Listener(), fetchAccountInfo: async () => ({ profile: { userId: "999" } }), getOwnId: () => "999",
             getContext: () => ({}), sendMessage: async () => ({ message: { msgId: "out" + logins } }) };
  }
}
module.exports = { Zalo, ThreadType };
`);
const cred = path.join(tmp, "credentials.json");
fs.writeFileSync(cred, JSON.stringify({ imei: "x", cookie: [], userAgent: "x" }));
fs.mkdirSync(path.join(tmp, "outbox"));

function chay(burst) {
 return new Promise((xong) => {
const d = path.join(tmp, "run" + burst);   // mỗi kịch bản một bộ trạng thái (con trỏ của lần trước làm lệch mốc)
fs.mkdirSync(d);
const env = { ...process.env, DEAF_E2E_BURST: String(burst), NODE_PATH: path.join(REPO, "node_modules"), ZALO_USER_CRED_PATH: cred,
  ZALO_USER_STATUS_PATH: path.join(d, "status.json"), ZALO_USER_LISTENER_LOG: path.join(d, "listener-starts.log"),
  ZALO_USER_OLDMSG_CURSOR: path.join(d, "old-msg-cursor.json"), ZALO_USER_SEND_OUTBOX: path.join(tmp, "outbox"),
  ZALO_USER_DEAF_POLL_MS: "300", ZALO_USER_KEEPALIVE_INTERVAL_MS: "600000" };
const child = spawn(process.execPath, [path.join(tmp, "sidecar", "sidecar.js")], { env, stdio: ["pipe", "pipe", "pipe"] });
const events = [];
let err = "";
let buf = "";
// Kết thúc theo SỰ KIỆN: khung cố định 11 giây đỏ chập chờn khi máy bận — kịch bản 300 tin lấy bù 7 trang + chờ 5 giây +
// đăng nhập 1,5 giây xong sát 11 giây, m4 (đẩy 100 ms sau lần nối 2) chưa kịp tới. Xong = m7 đã tới + đã cảnh báo thời gian nghỉ,
// rồi chờ thêm 4 giây (m7 bị đẩy muộn ở +3,5 giây phải bị chặn trùng). Trần 40 giây.
let ketThuc = null;
const ket = () => {
  if (ketThuc) return;
  const co7 = events.some((e) => e.event === "message" && e.message.message_id === "m7");
  const nghi = events.some((e) => e.event === "warning" && /chỉ lấy bù/.test(e.error));
  if (co7 && nghi) ketThuc = setTimeout(dung, 4000);
};
child.stdout.on("data", (d) => {
  buf += d;
  let i;
  while ((i = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, i);
    buf = buf.slice(i + 1);
    if (line.trim()) { try { events.push(JSON.parse(line)); } catch (_) { events.push({ raw: line }); } }
    const ev = events[events.length - 1];
    // lệnh gửi tới ĐÚNG lúc sidecar đang đăng nhập lại (5 giây chờ + 1,5 giây đăng nhập) — trước trả "not connected" ngay
    if (ev && ev.event === "reconnecting" && ev.code === "deaf") {
      setTimeout(() => child.stdin.write(JSON.stringify({ op: "send", thread_id: "777000111", type: "group",
        message: "tin gửi lúc nối lại", request_id: "s1" }) + "\n"), 5300);
    }
    ket();
  }
});
child.stderr.on("data", (d) => { err += d; });
child.stdin.write(JSON.stringify({ op: "connect", role: "gateway", request_id: "c1" }) + "\n");

const tran = setTimeout(() => { ketThuc = true; dung(); }, 40_000);
function dung() {
  if (dung.xong) return;   // trần 40 giây và hẹn +4 giây có thể cùng gọi
  dung.xong = true;
  clearTimeout(tran);
  child.stdin.end();
  child.on("exit", () => {
    try {
      const msgs = events.filter((e) => e.event === "message").map((e) => [e.message.message_id, Boolean(e.message.recovered)]);
      const dem = (id) => msgs.filter(([m]) => m === id).length;
      for (const id of ["m1", "m2", "m3", "m4", "m5", "m6", "m7"]) assert.equal(dem(id), 1, `${id} phải tới trợ lý đúng 1 lần: ${JSON.stringify(msgs).slice(0, 500)}`);
      const rec = Object.fromEntries(msgs.filter(([m]) => m[0] === "m"));
      assert.deepEqual(rec, { m1: false, m2: true, m3: true, m4: false, m5: true, m6: true, m7: true }, JSON.stringify(msgs).slice(0, 500));
      const bs = msgs.filter(([m]) => m[0] === "b");
      assert.equal(bs.length, burst, `tải: ${burst} tin dồn lúc điếc phải tới đủ (có ${bs.length})`);
      assert.equal(new Set(bs.map(([m]) => m)).size, burst, "tải: không tin nào tới hai lần");
      assert.ok(bs.every(([, r]) => r), "tin dồn đều đi đường lấy bù");
      const deafEv = events.filter((e) => e.event === "listener_deaf");
      assert.equal(deafEv.length, 1, `một lần điếc → nối lại; lần sau trong 15 phút chỉ cảnh báo: ${JSON.stringify(deafEv)}`);
      assert.equal(deafEv[0].reason, burst ? "missed=50" : "missed=2", "trang đầu (50 tin) đủ để phán điếc");
      assert.ok(events.some((e) => e.event === "reconnecting" && e.code === "deaf"), "nối lại bằng đường scheduleAutoReconnect");
      assert.ok(events.some((e) => e.event === "reconnected"), "nối lại thành công");
      const s1 = events.find((e) => e.request_id === "s1");
      assert.ok(s1 && s1.ok === true && s1.msg_id === "out2", `L-6: gửi lúc đang nối lại phải chờ rồi gửi được: ${JSON.stringify(s1)}`);
      assert.equal((err.match(/LOGIN /g) || []).length, 2, `đúng 2 lần đăng nhập (không vòng nối lại): ${err}`);
      assert.ok(events.some((e) => e.event === "warning" && /chỉ lấy bù/.test(e.error)), "lần điếc thứ hai: cảnh báo trong thời gian nghỉ");
      const polls = events.filter((e) => e.event === "old_messages_probe" && e.poll);
      assert.ok(polls.length >= 3, `nhịp hỏi chạy đều (${polls.length})`);
      assert.ok(polls.some((e) => e.missed === 2), "bản đếm mang số tin lỡ");
      assert.ok(!events.some((e) => e.event === "error"), JSON.stringify(events.filter((e) => e.event === "error")));
      const st = JSON.parse(fs.readFileSync(path.join(d, "status.json"), "utf8"));
      assert.equal(st.observability.deaf_poll.reconnects, 1, JSON.stringify(st.observability.deaf_poll));
      const canh = events.filter((e) => e.event === "warning" && /chỉ lấy bù/.test(e.error)).length;
      assert.ok(canh <= 2, `không cảnh báo lặp mỗi trang (${canh})`);
      console.log(`deaf-e2e.test.js OK burst=${burst} (${msgs.length} tin tới đúng 1 lần, ${polls.length} lần hỏi theo nhịp, 2 lần đăng nhập)`);
    } catch (e) {
      console.error(e.message);
      console.error("stderr:", err.slice(-2000));
      console.error("events:", JSON.stringify(events.filter((x) => x.event !== "old_messages_probe" || x.recovered)).slice(0, 3000));
      process.exitCode = 1;
    }
    xong();
  });
}
 });
}

(async () => {
  await chay(0);
  await chay(300);   // tải: 300 tin rải 15 nhóm dồn trong lúc điếc → lật 7 trang, mỗi tin tới đúng 1 lần
  fs.rmSync(tmp, { recursive: true, force: true });
})();
