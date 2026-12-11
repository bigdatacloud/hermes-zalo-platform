"use strict";
// ĐỔI ẢNH NHÓM qua sidecar: chạy sidecar.js THẬT với zca-js giả. Đúng: (1) lệnh change_group_avatar hợp lệ →
// changeGroupAvatar({data, metadata}, groupId) đúng nhóm, trả doi_that + ảnh trước / sau; (2) ảnh ngoài thư mục cho phép, mã nhóm sai,
// tệp không phải PNG / JPEG → ok:false, KHÔNG gọi Zalo; (3) Zalo từ chối (không có quyền) → ok:false kèm mã Zalo, chỉ gọi một lần.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const REPO = path.join(__dirname, "..");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zavt-"));
fs.mkdirSync(path.join(tmp, "sidecar"));
fs.mkdirSync(path.join(tmp, "scripts"));
for (const f of ["sidecar.js", "markdown-to-zalo.js", "status-audit.js", "group-monitor.js", "zca-bigint.js", "cam-xuc.json"]) {
  fs.copyFileSync(path.join(REPO, "sidecar", f), path.join(tmp, "sidecar", f));
}
fs.copyFileSync(path.join(REPO, "scripts", "group-avatar-core.js"), path.join(tmp, "scripts", "group-avatar-core.js"));
const anhDir = path.join(tmp, "anh");
fs.mkdirSync(anhDir);
const png = Buffer.alloc(64);
png[0] = 0x89; png.write("PNG", 1, "ascii"); png.writeUInt32BE(1254, 16); png.writeUInt32BE(1254, 20);
fs.writeFileSync(path.join(anhDir, "a.png"), png);
fs.writeFileSync(path.join(anhDir, "b.png"), Buffer.from("khong phai anh ............................"));
const ngoai = path.join(os.tmpdir(), `zavt-ngoai-${process.pid}.png`);
fs.writeFileSync(ngoai, png);

const ghi = path.join(tmp, "zalo.jsonl");
const G = "8000000000000000322";
const G_KHONG_QUYEN = "8000000000000000303";
fs.mkdirSync(path.join(tmp, "node_modules", "zca-js"), { recursive: true });
fs.writeFileSync(path.join(tmp, "node_modules", "zca-js", "index.js"), `"use strict";
const fs = require("node:fs");
const { EventEmitter } = require("node:events");
const ThreadType = { User: 0, Group: 1 };
const Reactions = { LIKE: "/-strong" };
const ghi = (x) => fs.appendFileSync(${JSON.stringify(ghi)}, JSON.stringify(x) + "\\n");
const avt = {};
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
      getGroupInfo: async (ids) => ({ gridInfoMap: { [ids[0]]: { avt: avt[ids[0]] || "https://avt/cu.jpg", fullAvt: avt[ids[0]] || "https://avt/cu.jpg" } } }),
      changeGroupAvatar: async (src, gid) => {
        ghi({ op: "avatar", gid, w: src.metadata.width, h: src.metadata.height, n: src.data.length });
        if (gid === ${JSON.stringify(G_KHONG_QUYEN)}) { const e = new Error("Bạn không có quyền"); e.code = 166; throw e; }
        avt[gid] = "https://avt/moi.jpg";
        return {};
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
  ZALO_USER_ALLOWED_UPLOAD_DIRS: anhDir, ZALO_USER_AVATAR_VERIFY_MS: "0",
  ZALO_USER_DEAF_POLL_MS: "600000", ZALO_USER_KEEPALIVE_INTERVAL_MS: "600000" };
const child = spawn(process.execPath, [path.join(tmp, "sidecar", "sidecar.js")], { env, stdio: ["pipe", "pipe", "pipe"] });
const daThoat = new Promise((r) => child.on("exit", r));
const base = { op: "change_group_avatar", thread_id: G };
const LENH = {
  dung: { ...base, path: path.join(anhDir, "a.png") },
  ngoai: { ...base, path: ngoai },
  sai_ma: { ...base, thread_id: "12ab", path: path.join(anhDir, "a.png") },
  hong: { ...base, thread_id: "77777", path: path.join(anhDir, "b.png") },
  khong_quyen: { ...base, thread_id: G_KHONG_QUYEN, path: path.join(anhDir, "a.png") },
};
const tra = {};
let err = "", buf = "", daGui = false;
child.stderr.on("data", (d) => { err += d; });
child.stdout.on("data", (d) => {
  buf += d;
  let i;
  while ((i = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, i);
    buf = buf.slice(i + 1);
    let ev;
    try { ev = JSON.parse(line); } catch (_) { continue; }
    if (ev.request_id === "c1" && !daGui) {
      daGui = true;
      for (const [rid, l] of Object.entries(LENH)) child.stdin.write(JSON.stringify({ ...l, request_id: rid }) + "\n");
    }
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
      const z = fs.existsSync(ghi) ? fs.readFileSync(ghi, "utf8").trim().split("\n").filter(Boolean).map((l) => JSON.parse(l)) : [];
      assert.equal(tra.dung.ok, true, "dung: " + JSON.stringify(tra.dung));
      assert.equal(tra.dung.doi_that, true);
      assert.equal(tra.dung.avt_sau, "https://avt/moi.jpg");
      for (const k of ["ngoai", "sai_ma", "hong"]) assert.equal(tra[k].ok, false, k + ": " + JSON.stringify(tra[k]));
      assert.equal(tra.ngoai.error, "anh_ngoai_thu_muc_cho_phep");
      assert.equal(tra.sai_ma.error, "ma_sai_dang");
      assert.equal(tra.khong_quyen.ok, false);
      assert.match(String(tra.khong_quyen.error), /^zalo_166/);
      assert.deepEqual(z.map((x) => [x.gid, x.w, x.h]), [[G, 1254, 1254], [G_KHONG_QUYEN, 1254, 1254]], "chỉ hai lệnh hợp lệ chạm Zalo");
      console.log("group-avatar-e2e.test.js OK");
    } catch (e) {
      console.error(e.message);
      console.error("stderr:", err.slice(-1500));
      process.exitCode = 1;
    }
    fs.rmSync(tmp, { recursive: true, force: true });
    fs.rmSync(ngoai, { force: true });
  });
}
