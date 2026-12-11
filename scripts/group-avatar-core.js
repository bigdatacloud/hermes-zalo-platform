"use strict";
// group-avatar-core.js — lõi ĐỔI ẢNH ĐẠI DIỆN NHÓM Zalo. Nơi DUY NHẤT của plugin gọi
// lệnh `changeGroupAvatar` của zca-js (tests/remove-member.test.js canh bản đồ "tệp → lệnh ghi"). Thuần: nhận `api` (zca-js đã đăng nhập
// hoặc giả) + hàm đọc tệp được tiêm vào. Script doi_anh_nhom_mot_lan.js gọi lõi. Lõi kiểm tại chỗ:
//   - mã nhóm là chuỗi chữ số, không trùng; tối đa MAX_PER_RUN nhóm một lượt;
//   - ảnh nằm dưới thư mục cho phép (cùng luật ZALO_USER_ALLOWED_UPLOAD_DIRS của lệnh gửi tệp), là tệp thường, đuôi + nội dung PNG / JPEG;
//   - nhóm CHỈ GIÁM SÁT (group-monitor.json) không đụng tới — trợ lý không để lại dấu gì trong nhóm đó;
//   - đổi TỪNG nhóm, giãn cách `gapMs`; không thử lại (Zalo có thể đã nhận); lỗi Zalo có mã (vd không phải trưởng / phó nhóm) ghi lại rồi
// làm tiếp; lỗi không mã (mạng, phiên hỏng) dừng loạt, nhóm còn lại "chua_doi_vi_dung";
//   - "đổi thật" = ảnh nhóm đọc lại (getGroupInfo, sau `verifyDelayMs`) khác ảnh trước khi đổi.
const path = require("path");

const MAX_PER_RUN = 100;
const IMAGE_EXT = /\.(png|jpe?g)$/i;
const defaultSleep = (ms) => new Promise((r) => setTimeout(r, ms));
const isDigits = (v) => /^\d{1,25}$/.test(String(v == null ? "" : v));

/** Kích thước ảnh PNG / JPEG từ nội dung tệp; không nhận ra → null. */
function imageSize(buf) {
  if (!Buffer.isBuffer(buf) || buf.length < 24) return null;
  if (buf[0] === 0x89 && buf.toString("ascii", 1, 4) === "PNG") return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20) };
  if (buf[0] === 0xff && buf[1] === 0xd8) {
    let o = 2;
    while (o + 9 < buf.length) {
      if (buf[o] !== 0xff) { o++; continue; }
      const m = buf[o + 1];
      if (m >= 0xc0 && m <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(m)) return { width: buf.readUInt16BE(o + 7), height: buf.readUInt16BE(o + 5) };
      o += 2 + buf.readUInt16BE(o + 2);
    }
  }
  return null;
}

/** Tách việc hợp lệ (đi tiếp) và việc bị từ chối (không gọi Zalo). deps: {roots, isFile(p), monitorReason(id)}. */
function checkJobs(items, deps) {
  const roots = (deps.roots || []).map((r) => path.resolve(r));
  const di = [], tuChoi = [], thay = new Set();
  for (const t of Array.isArray(items) ? items : []) {
    const id = String(t && t.chat_id);
    const no = (loi) => tuChoi.push({ chat_id: id, ok: false, loi });
    if (!isDigits(t && t.chat_id)) { no("ma_sai_dang"); continue; }
    if (thay.has(id)) { no("trung_nhom"); continue; }
    const anh = path.resolve(String((t && t.anh) || ""));
    if (!roots.some((r) => anh.startsWith(r + path.sep))) { no("anh_ngoai_thu_muc_cho_phep"); continue; }
    if (!IMAGE_EXT.test(anh)) { no("anh_khong_phai_png_jpg"); continue; }
    if (!deps.isFile(anh)) { no("anh_khong_co"); continue; }
    if (deps.monitorReason(id)) { no("nhom_chi_giam_sat"); continue; }
    if (di.length >= MAX_PER_RUN) { no("qua_tran"); continue; }
    thay.add(id);
    di.push({ chat_id: id, anh });
  }
  return { di, tuChoi };
}

async function readAvatar(api, gid) {
  try {
    const g = (((await api.getGroupInfo([gid])) || {}).gridInfoMap || {})[gid] || {};
    return String(g.fullAvt || g.avt || "");
  } catch (_) {
    return "";
  }
}

/** Đổi ảnh từng nhóm. opts: {gapMs, verifyDelayMs, sleep, readFile(p) → Buffer, onResult(r)}. Trả {ket_qua, dung}. */
async function changeAvatars(api, jobs, { gapMs = 5000, verifyDelayMs = 1500, sleep = defaultSleep, readFile, onResult = () => {} } = {}) {
  const ketQua = [];
  let dung = false;
  for (let i = 0; i < jobs.length; i++) {
    const { chat_id: gid, anh } = jobs[i];
    if (dung) { ketQua.push({ chat_id: gid, ok: false, loi: "chua_doi_vi_dung" }); continue; }
    if (i > 0 && gapMs > 0) await sleep(gapMs);
    let r;
    try {
      const data = readFile(anh);
      const size = imageSize(data);
      if (!size) { r = { chat_id: gid, ok: false, loi: "anh_khong_phai_png_jpg" }; ketQua.push(r); onResult(r); continue; }
      const truoc = await readAvatar(api, gid);
      await api.changeGroupAvatar({ data, filename: path.basename(anh), metadata: { ...size, totalSize: data.length } }, gid);
      if (verifyDelayMs > 0) await sleep(verifyDelayMs);
      const sau = await readAvatar(api, gid);
      r = { chat_id: gid, ok: true, doi_that: Boolean(sau) && sau !== truoc, avt_truoc: truoc || null, avt_sau: sau || null };
    } catch (e) {
      const code = e && e.code;
      const msg = String((e && e.message) || e).slice(0, 160);
      r = { chat_id: gid, ok: false, loi: code != null ? `zalo_${code}: ${msg}` : `loi: ${msg}` };
      if (code == null) dung = true;
    }
    ketQua.push(r);
    onResult(r);
  }
  return { ket_qua: ketQua, dung };
}

module.exports = { checkJobs, changeAvatars, imageSize, MAX_PER_RUN };
