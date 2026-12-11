// so-gui-di.js — SỔ GỬI ĐI của kênh Zalo ("bổ sung tính năng thu hồi ngay vào cả zalo lẫn ứng dụng chat").
// Mỗi tin trợ lý gửi đi (chữ, từng ảnh / tệp của một lần gửi) ghi MỘT dòng JSON `gui`; tin của chính tài khoản mà listener nhận lại ghi một
// dòng `vong` mang cliMsgId (zca-js không trả cliMsgId lúc gửi; lệnh thu hồi của Zalo cần cả msgId lẫn cliMsgId). Lệnh thu hồi
// (tools/thu-hoi-tin/thu_hoi_tin.py) chỉ thu hồi tin có dòng `gui` ở đây. Spec README.md §3.1.
// Ghi sổ là PHỤ: mọi lỗi chỉ trả false (bên gọi cảnh báo), KHÔNG BAO GIỜ ném vào đường gửi / nhận tin. Không ghi bí mật.
"use strict";

const fs = require("fs");
const path = require("path");

const PLATFORM = "zalo-user";
const MAX_BYTES_DEFAULT = 20 * 1024 * 1024;
const TOM_TAT_MAX = 80;
const IMAGE_EXT = new Set(["jpg", "jpeg", "png", "webp", "gif", "heic"]);

/** Thư mục sổ: SO_GUI_DI_DIR, không có thì <gốc Hermes>/logs/so-gui-di — gốc suy từ chỗ đặt plugin (<gốc>/plugins/<plugin>/sidecar),
 *  KHÔNG từ HERMES_HOME (tiến trình gửi của một profile có HERMES_HOME riêng; sổ không được tách theo profile). */
function soDir(env = process.env, sidecarDir = __dirname) {
  const v = String((env && env.SO_GUI_DI_DIR) || "").trim();
  return v ? path.resolve(v) : path.resolve(sidecarDir, "..", "..", "..", "logs", "so-gui-di");
}

function soFile(dir, platform = PLATFORM) {
  return path.join(dir, `${platform}.jsonl`);
}

function tomTat(s) {
  const t = String(s || "").replace(/\s+/g, " ").trim();
  return t.length > TOM_TAT_MAX ? t.slice(0, TOM_TAT_MAX - 1) + "…" : t;
}

function str(v) {
  return v == null ? "" : String(v);
}

/** profile / khoá cổng gửi của lần gửi: trường `so_gui` của lệnh, không có thì biến môi trường của tiến trình gửi. */
function metaOf(req, env = process.env) {
  const sg = req && req.so_gui && typeof req.so_gui === "object" ? req.so_gui : {};
  const pick = (k, e) => tomTat(str(sg[k]) || str(env && env[e])).slice(0, 64) || null;
  return { profile: pick("profile", "SO_GUI_PROFILE"), khoa: pick("khoa", "SO_GUI_KHOA") };
}

function kindOfPath(p) {
  const ext = path.extname(String(p || "")).slice(1).toLowerCase();
  return IMAGE_EXT.has(ext) ? "anh" : "tep";
}

/** Dòng `gui` từ kết quả sendMessage của zca-js: r.message (chữ / chú thích gửi tách) + TỪNG r.attachment[i] — mọi mã, không chỉ mã đầu.
 *  op: "send" | "send_attachment". paths: tệp đã gửi (thứ tự zca-js trả attachment trùng thứ tự tệp, trừ gif — tên tệp chỉ là gợi ý). */
function guiLines({ op, req, r, paths = [], now = Date.now(), env = process.env, luot = null }) {
  const out = [];
  const meta = metaOf(req, env);
  const base = {
    v: 1, loai: "gui", nen_tang: PLATFORM, chat_id: str(req && req.thread_id), kieu: req && req.type === "group" ? "group" : "user",
    luc: now, luot: luot || `${process.pid}-${now}`, profile: meta.profile, khoa: meta.khoa, nguon: "plugin",
  };
  let i = 0;
  const msg = r && r.message ? r.message : null;
  if (msg && msg.msgId != null && str(msg.msgId)) {
    const chu = op === "send" ? (req && req.message) : (req && req.caption);
    out.push({ ...base, ma_tin: str(msg.msgId), ma_tin_cli: null, phan: "chu", thu_tu: i++, tom_tat: tomTat(chu) });
  }
  const atts = r && Array.isArray(r.attachment) ? r.attachment : [];
  atts.forEach((a, k) => {
    if (!a || a.msgId == null || !str(a.msgId)) return;
    const p = paths[k];
    out.push({ ...base, ma_tin: str(a.msgId), ma_tin_cli: null, phan: p ? kindOfPath(p) : "tep", thu_tu: i++,
      tom_tat: tomTat(p ? path.basename(p) : (req && req.caption)) });
  });
  return out;
}

/** Dòng `vong` cho một tin ĐÃ chuẩn hoá của listener: chỉ tin của chính tài khoản, có cả mã tin lẫn cliMsgId. */
function vongLine(norm, now = Date.now()) {
  if (!norm || !norm.is_self) return null;
  const mid = str(norm.message_id), cli = str(norm.cli_msg_id);
  if (!/^\d{1,25}$/.test(mid) || !/^\d{1,25}$/.test(cli)) return null;
  return { v: 1, loai: "vong", nen_tang: PLATFORM, chat_id: str(norm.chat_id), kieu: norm.chat_type === "group" ? "group" : "user",
    ma_tin: mid, ma_tin_cli: cli, luc: Number(norm.ts) || now, msg_type: str(norm.msg_type).slice(0, 40) };
}

/** Ghi các dòng (append). Quá maxBytes thì đổi tệp thành .1 trước. Trả true / false — không ném. */
function appendLines(lines, { dir = soDir(), platform = PLATFORM, maxBytes = Number(process.env.SO_GUI_DI_MAX_BYTES) || MAX_BYTES_DEFAULT,
  fsImpl = fs } = {}) {
  if (!Array.isArray(lines) || !lines.length) return true;
  try {
    fsImpl.mkdirSync(dir, { recursive: true });
    const file = soFile(dir, platform);
    try {
      if (fsImpl.statSync(file).size > maxBytes) fsImpl.renameSync(file, file + ".1");
    } catch (_) { /* chưa có tệp */ }
    fsImpl.appendFileSync(file, lines.map((l) => JSON.stringify(l)).join("\n") + "\n");
    return true;
  } catch (_) {
    return false;
  }
}

/** Đọc mọi dòng của sổ (tệp .1 trước rồi tệp hiện tại); dòng hỏng bỏ qua. */
function readLines(dir = soDir(), platform = PLATFORM, fsImpl = fs) {
  const out = [];
  for (const f of [soFile(dir, platform) + ".1", soFile(dir, platform)]) {
    let txt = "";
    try { txt = fsImpl.readFileSync(f, "utf8"); } catch (_) { continue; }
    for (const line of txt.split("\n")) {
      if (!line.trim()) continue;
      try { out.push(JSON.parse(line)); } catch (_) { /* dòng hỏng */ }
    }
  }
  return out;
}

/** Tin nào trong `items` ([{chat_id, ma_tin}]) có dòng `gui` trong sổ (đúng chat + mã) → Set "chat:mã". */
function inLedger(items, lines) {
  const have = new Set(lines.filter((l) => l && l.loai === "gui").map((l) => `${str(l.chat_id)}:${str(l.ma_tin)}`));
  return new Set((items || []).map((t) => `${str(t.chat_id)}:${str(t.ma_tin)}`).filter((k) => have.has(k)));
}

module.exports = { PLATFORM, soDir, soFile, metaOf, guiLines, vongLine, appendLines, readLines, inLedger, tomTat };
