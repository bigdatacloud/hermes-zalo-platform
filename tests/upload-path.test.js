"use strict";
// assertAllowedUploadPath: chỉ tệp thường trong thư mục cho phép, không qua symlink ra ngoài, không tệp mang tên bí mật / cơ sở dữ liệu.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const src = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8").replace(/\r\n/g, "\n");
const re = src.match(/^const UPLOAD_DENY_RE = .*$/m)[0];
const fn = src.match(/^function assertAllowedUploadPath[\s\S]*?^}/m)[0];
const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "up-")));
const out = path.join(root, "outbox");
const other = path.join(root, "outbox-khac");   // cùng tiền tố, không phải thư mục con
for (const d of [out, other]) fs.mkdirSync(d);
const check = new Function("fs", "path", "ALLOWED_UPLOAD_ROOTS", `${re}\n${fn}\nreturn assertAllowedUploadPath;`)(fs, path, [out]);
const put = (d, n) => { const f = path.join(d, n); fs.writeFileSync(f, "x"); return f; };

for (const n of ["bao-cao.pdf", "anh.png", "du-lieu.json", "tokenomics.txt", "auth notes.pdf", "author.txt", "id_card.png", "config.txt", "ghi chú.md"]) assert.equal(check(put(out, n)), path.join(out, n));
for (const n of [".env", ".env.local", "credentials.json", "auth.json", "cookies.txt", "token_cache.json", "secrets.yaml", "config.yaml", "a.env", "id.pem",
  "x.key", "state.db", "state.db-wal", "kho.sqlite3", "id_rsa"]) assert.throws(() => check(put(out, n)), /secret or a database/, n);
assert.throws(() => check(put(other, "a.txt")), /outside/);
assert.throws(() => check(path.join(out, "..", "outbox-khac", "a.txt")), /outside/);
assert.throws(() => check(out), /regular file/);
assert.throws(() => check(path.join(out, "khong-co.txt")));
try {
  fs.symlinkSync(path.join(other, "a.txt"), path.join(out, "lien-ket.txt"));
  assert.throws(() => check(path.join(out, "lien-ket.txt")), /outside/);
  fs.symlinkSync(path.join(out, ".env"), path.join(out, "vo-hai.txt"));
  assert.throws(() => check(path.join(out, "vo-hai.txt")), /secret or a database/);
} catch (e) { if (e.code !== "EPERM") throw e; }   // Windows không có quyền tạo symlink
fs.rmSync(root, { recursive: true, force: true });
console.log("upload-path: đạt");
