"use strict";
// credentials.json (cookie Zalo) ghi bằng fs.writeFileSync THẲNG lên file thật — cắt về 0 rồi mới ghi. Đĩa đầy
// (ENOSPC) đúng lúc lưu sau QR = file rỗng / dở → lần đăng nhập sau đọc hỏng → phải quét QR lại.
// Ghi nguyên tử: file tạm → rename; hỏng thì file cũ nguyên vẹn, không để rác.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
assert.ok(!/fs\.writeFileSync\(\s*CRED_PATH/.test(source), "credentials.json không được ghi thẳng (writeFileSync(CRED_PATH…))");
assert.ok(/writeFileAtomic\(\s*CRED_PATH/.test(source), "credentials.json phải ghi qua writeFileAtomic");
const start = source.indexOf("function writeFileAtomic(");
assert.notEqual(start, -1, "thiếu hàm writeFileAtomic trong sidecar.js");
const end = source.indexOf("\n}\n", start);
const make = (fsImpl) => new Function("fs", `${source.slice(start, end + 2)}; return writeFileAtomic;`)(fsImpl);

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "cred-"));
const file = path.join(dir, "credentials.json");
const writeFileAtomic = make(fs);

writeFileAtomic(file, '{"cookie":"cu"}', 0o600);
assert.equal(fs.readFileSync(file, "utf8"), '{"cookie":"cu"}');
if (process.platform !== "win32") assert.equal(fs.statSync(file).mode & 0o777, 0o600, "quyền 600");

// đĩa đầy giữa lúc ghi file tạm: file cũ NGUYÊN VẸN, không để file tạm
const hong = Object.assign({}, fs, {
  writeFileSync(p, data, opts) {
    fs.writeFileSync(p, String(data).slice(0, 3), opts);   // ghi được một phần rồi hết chỗ
    const e = new Error("ENOSPC: no space left on device");
    e.code = "ENOSPC";
    throw e;
  },
});
assert.throws(() => make(hong)(file, '{"cookie":"moi-dai-hon"}', 0o600), /ENOSPC/);
assert.equal(fs.readFileSync(file, "utf8"), '{"cookie":"cu"}', "đĩa đầy: credential cũ phải còn nguyên");
assert.deepEqual(fs.readdirSync(dir), ["credentials.json"], "không để file tạm");

// rename hỏng: cũng giữ file cũ + dọn file tạm
const hongRename = Object.assign({}, fs, { renameSync() { const e = new Error("EXDEV"); e.code = "EXDEV"; throw e; } });
assert.throws(() => make(hongRename)(file, '{"cookie":"moi"}', 0o600), /EXDEV/);
assert.equal(fs.readFileSync(file, "utf8"), '{"cookie":"cu"}');
assert.deepEqual(fs.readdirSync(dir), ["credentials.json"], "không để file tạm khi rename hỏng");

writeFileAtomic(file, '{"cookie":"moi"}', 0o600);
assert.equal(fs.readFileSync(file, "utf8"), '{"cookie":"moi"}', "ghi bình thường thay được file cũ");
fs.rmSync(dir, { recursive: true, force: true });
console.log("cred atomic test passed");
