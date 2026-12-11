"use strict";
// Tranh chấp file_done (đo thật): gửi PDF 600 byte, Zalo báo websocket `file_done` sau 220 ms — TRƯỚC khi zca-js
// xử lý xong phản hồi HTTP và đăng ký hàm chờ `ctx.uploadCallbacks.set(fileId, cb)`. Listener gọi get(fileId) -> chưa có -> bỏ;
// hàm chờ đăng ký sau đó chờ mãi (send_attachment treo tới hết hạn). patchUploadRace giữ file_done về sớm và gọi bù khi set().
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { EventEmitter } = require("node:events");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
const start = source.indexOf("function patchUploadRace(");
assert.notEqual(start, -1, "thiếu hàm patchUploadRace trong sidecar.js");
const end = source.indexOf("\n}\n", start);
const patchUploadRace = new Function(`${source.slice(start, end + 2)}; return patchUploadRace;`)();

// listener giả làm đúng như zca-js listen.js: get -> gọi nếu có -> delete -> emit("upload_attachment")
function lamListener(ctx) {
  const l = new EventEmitter();
  l.fileDone = (fileId) => {
    const data = { fileUrl: "https://f/" + fileId, fileId };
    const cb = ctx.uploadCallbacks.get(String(fileId));
    if (cb) cb(data);
    ctx.uploadCallbacks.delete(String(fileId));
    l.emit("upload_attachment", data);
  };
  return l;
}

(async () => {
  // 1. file_done về TRƯỚC khi đăng ký hàm chờ -> vẫn được gọi bù
  {
    const ctx = { uploadCallbacks: new Map() };
    const l = lamListener(ctx);
    patchUploadRace(ctx, l);
    l.fileDone(111);
    const nhan = await new Promise((resolve, reject) => {
      ctx.uploadCallbacks.set("111", resolve);
      setTimeout(() => reject(new Error("hàm chờ không được gọi bù")), 500);
    });
    assert.equal(nhan.fileId, 111);
    assert.equal(ctx.uploadCallbacks.has("111"), false, "gọi bù rồi thì không để lại hàm chờ");
  }
  // 2. đăng ký TRƯỚC, file_done về sau -> gọi đúng một lần như cũ
  {
    const ctx = { uploadCallbacks: new Map() };
    const l = lamListener(ctx);
    patchUploadRace(ctx, l);
    let goi = 0;
    ctx.uploadCallbacks.set("222", () => { goi += 1; });
    l.fileDone(222);
    await new Promise((r) => setTimeout(r, 50));
    assert.equal(goi, 1);
    // file_done đã dùng rồi thì đăng ký lại cùng mã KHÔNG được gọi bù lần nữa
    let goi2 = 0;
    ctx.uploadCallbacks.set("222", () => { goi2 += 1; });
    await new Promise((r) => setTimeout(r, 50));
    assert.equal(goi2, 0, "file_done đã có người nhận thì không gọi bù");
  }
  // 3. vá hai lần (kết nối lại) không bọc chồng
  {
    const ctx = { uploadCallbacks: new Map() };
    const l = lamListener(ctx);
    patchUploadRace(ctx, l);
    patchUploadRace(ctx, l);
    l.fileDone(333);
    let goi = 0;
    ctx.uploadCallbacks.set("333", () => { goi += 1; });
    await new Promise((r) => setTimeout(r, 50));
    assert.equal(goi, 1, "vá chồng -> gọi bù hai lần");
    assert.equal(l.listenerCount("upload_attachment"), 1, "vá chồng -> nghe trùng");
  }
  // 4. ctx / listener thiếu -> không ném
  patchUploadRace(null, null);
  patchUploadRace({}, new EventEmitter());

  assert.match(source.slice(source.indexOf("async function startListener"), source.indexOf("async function startListener") + 4000),
    /patchUploadRace\(/, "startListener phải vá tranh chấp cho mỗi kết nối");
  console.log("upload race test passed");
})().catch((e) => { console.error(e); process.exit(1); });
