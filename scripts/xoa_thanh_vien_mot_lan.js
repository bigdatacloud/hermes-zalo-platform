// xoa_thanh_vien_mot_lan.js — xoá thành viên khỏi MỘT nhóm Zalo, chạy một lần.
// KHÔNG nhận danh sách người từ bên gọi: stdin chỉ có {"ma": "<mã phiếu 4 hex>"}; script chạy BỘ KIỂM của nơi dùng (lệnh khai ở tệp cấu
// hình `xoa-thanh-vien.json` cạnh plugin) với `--ma <mã>`; bộ kiểm in JSON {group_id, uids, cam} của phiếu
// ĐÃ duyệt, hoặc thoát khác 0 kèm lý do. Thiếu tệp cấu hình = tính năng TẮT. Có danh sách duyệt rồi mới đăng nhập Zalo một lần KHÔNG listener
// (selfListen:false, không listener.start — cùng cách quet_nhom_mot_lan.js) và gọi lõi remove-member-core.js (nơi duy nhất có lệnh xoá; tên cũ xoa-thanh-vien-core.js là stub).
// echo '{"ma":"ab12"}' | docker exec -i -u 10000 -w <plugin>/sidecar hermes node <plugin>/scripts/xoa_thanh_vien_mot_lan.js
// In ra stdout MỘT dòng JSON {group_id, ket_qua:[{uid, ok, loi}], dung}; lỗi → stderr "ERR …", mã thoát 1. Không in credential.
"use strict";

const path = require("path");
const fs = require("fs");
const { spawnSync } = require("child_process");
const { checkAndRemove } = require(path.join(__dirname, "remove-member-core.js"));

const CONFIG_FILE = path.join(__dirname, "..", "xoa-thanh-vien.json");

function runCommand(cmd, args) {
  return spawnSync(cmd, args, { encoding: "utf8", timeout: 120000 });
}

// Thuần (chạy lệnh được tiêm vào): trả danh sách đã duyệt của phiếu `vao.ma`; mọi trường khác của `vao` bị bỏ qua.
function fetchApproved(input, config, run) {
  const command = config && Array.isArray(config.kiem) ? config.kiem.map(String) : [];
  if (!command.length) throw new Error("tính năng xoá thành viên đang tắt (thiếu xoa-thanh-vien.json / khoá kiem)");
  const ticket = String((input && input.ma) || "");
  if (!/^[0-9a-f]{4}$/.test(ticket)) throw new Error(`mã phiếu sai dạng: ${JSON.stringify(ticket).slice(0, 40)}`);
  const r = run(command[0], [...command.slice(1), "--ma", ticket]);
  if (!r || r.status !== 0) {
    throw new Error(`bộ kiểm từ chối: ${String((r && (r.stderr || r.stdout)) || (r && r.error) || "không chạy được").trim().slice(0, 300)}`);
  }
  const out = String(r.stdout || "");
  const d = JSON.parse(out.slice(out.indexOf("{")));
  if (!d || !d.group_id || !Array.isArray(d.uids) || !d.uids.length) throw new Error("bộ kiểm trả danh sách rỗng / sai dạng");
  return { group_id: String(d.group_id), uids: d.uids.map(String), cam: (d.cam || []).map(String) };
}

async function main() {
  const input = JSON.parse(fs.readFileSync(0, "utf8"));
  const config = fs.existsSync(CONFIG_FILE) ? JSON.parse(fs.readFileSync(CONFIG_FILE, "utf8")) : null;
  const request = fetchApproved(input, config, runCommand);
  const SC = process.cwd();
  const { Zalo } = (() => { try { return require(require.resolve("zca-js", { paths: [SC] })); } catch (_) { return require(path.join(SC, "zca-js")); } })();
  const creds = JSON.parse(fs.readFileSync(path.join(SC, "..", "credentials.json"), "utf8"));
  const api = await new Zalo({ selfListen: false, logging: false }).login(creds);
  const selfId = String(typeof api.getOwnId === "function" ? api.getOwnId() : "");
  const result = await checkAndRemove(api, request, selfId);
  process.stdout.write(JSON.stringify(result) + "\n");
}

module.exports = { fetchApproved };

if (require.main === module) {
  main().then(() => process.exit(0)).catch((e) => {
    process.stderr.write("ERR " + String((e && e.message) || e) + "\n");
    process.exit(1);
  });
}
