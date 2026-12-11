// thu_hoi_mot_lan.js — chạy MỘT lần: thu hồi tin do chính tài khoản Zalo gửi, hoặc đọc tin của mình trong lịch sử một nhóm.
// Bên gọi DUY NHẤT là tools/thu-hoi-tin/thu_hoi_tin.py (lệnh đối chiếu sổ gửi đi, giới hạn giờ, ghi nhật ký). Script tự kiểm lại: tin
// nào không có dòng `gui` trong sổ gửi đi (đúng chat + mã) thì KHÔNG gọi Zalo. Đăng nhập một lần KHÔNG listener (selfListen:false, không
// listener.start — cùng cách xoa_thanh_vien_mot_lan.js / quet_nhom_mot_lan.js: không đá kết nối của gateway, không cần restart).
// echo '{"viec":"thu_hoi","tin":[{"chat_id":"…","kieu":"group","ma_tin":"…","ma_tin_cli":"…"}]}' \
//     | docker exec -i -u 10000 -w <plugin>/sidecar hermes node <plugin>/scripts/thu_hoi_mot_lan.js
// echo '{"viec":"lich_su","chat_id":"<nhóm>","can":["<mã>"]}' | … (chỉ đọc: tin CỦA MÌNH trong lịch sử nhóm theo trang, kèm cliMsgId)
// In ra stdout MỘT dòng JSON; lỗi → stderr "ERR …", mã thoát 1. Không in credential.
"use strict";

const path = require("path");
const fs = require("fs");
const { recallMany, ownGroupHistory } = require(path.join(__dirname, "recall-core.js"));
const soGuiDi = require(path.join(__dirname, "..", "sidecar", "so-gui-di.js"));

const isDigits = (v) => /^\d{1,25}$/.test(String(v == null ? "" : v));

/** Thuần: tách tin có trong sổ (đi tiếp) và tin không có (từ chối, không gọi Zalo). */
function splitByLedger(items, lines) {
  const ok = soGuiDi.inLedger(items, lines);
  const di = [], tuChoi = [];
  for (const t of items || []) {
    const k = `${String(t && t.chat_id)}:${String(t && t.ma_tin)}`;
    (ok.has(k) ? di : tuChoi).push(t);
  }
  return { di, tuChoi: tuChoi.map((t) => ({ chat_id: String(t && t.chat_id), ma_tin: String(t && t.ma_tin), ok: false, loi: "khong_co_trong_so_gui_di" })) };
}

function loadZca() {
  const sc = path.join(__dirname, "..", "sidecar");
  try { return require(require.resolve("zca-js", { paths: [sc] })); } catch (_) { return require(path.join(sc, "zca-js")); }
}

async function login() {
  const { Zalo, ThreadType } = loadZca();
  const credPath = process.env.ZALO_USER_CRED_PATH || path.join(__dirname, "..", "credentials.json");
  const creds = JSON.parse(fs.readFileSync(credPath, "utf8"));
  const api = await new Zalo({ selfListen: false, logging: false }).login(creds);
  const selfId = String(typeof api.getOwnId === "function" ? api.getOwnId() : "");
  return { api, ThreadType, selfId };
}

async function main() {
  const input = JSON.parse(fs.readFileSync(0, "utf8"));
  if (input.viec === "lich_su") {
    if (!isDigits(input.chat_id)) throw new Error("chat_id sai dạng");
    const { api, selfId } = await login();
    // đọc theo trang (trần THU_HOI_LICH_SU_TRANG, mặc định 6 trang ≈ 300 tin) tới khi thấy đủ các mã `can` (bỏ trống = đọc tới trần)
    const can = (Array.isArray(input.can) ? input.can : []).map(String).filter(isDigits);
    const tin = await ownGroupHistory(api, String(input.chat_id), { can, selfId });
    process.stdout.write(JSON.stringify({ chat_id: String(input.chat_id), tin }) + "\n");
    return;
  }
  if (input.viec !== "thu_hoi") throw new Error("viec phải là thu_hoi hoặc lich_su");
  const { di, tuChoi } = splitByLedger(input.tin, soGuiDi.readLines());
  let ketQua = [];
  if (di.length) {
    const { api, ThreadType, selfId } = await login();
    ketQua = (await recallMany(api, di, { threadType: ThreadType, selfId })).ket_qua;
  }
  process.stdout.write(JSON.stringify({ ket_qua: [...ketQua, ...tuChoi] }) + "\n");
}

module.exports = { splitByLedger };

if (require.main === module) {
  main().then(() => process.exit(0)).catch((e) => {
    process.stderr.write("ERR " + String((e && e.message) || e).slice(0, 300) + "\n");
    process.exit(1);
  });
}
