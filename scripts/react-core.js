"use strict";
// Lõi THẢ CẢM XÚC một lần: thuần, không đăng nhập — tha_cam_xuc_mot_lan.js gọi. Bảng cảm xúc là
// sidecar/cam-xuc.json (nguồn duy nhất, cùng bảng của lệnh react trong sidecar). Không thử lại: hết giờ có thể đã thả, thả lại = hai lượt.
const MAX_PER_RUN = 60;
const isDigits = (v) => /^\d{1,25}$/.test(String(v == null ? "" : v));

/** Tách lệnh hợp lệ (đi tiếp, kèm icon zca-js + dest addReaction) và lệnh bị từ chối (không gọi Zalo). */
function kiemLenh(items, bang, reactions) {
  const di = [], tuChoi = [];
  for (const t of Array.isArray(items) ? items : []) {
    const base = { chat_id: String(t && t.chat_id), ma_tin: String(t && t.ma_tin), ok: false };
    if (!isDigits(t && t.chat_id) || !isDigits(t && t.ma_tin) || !isDigits(t && t.ma_tin_cli)) { tuChoi.push({ ...base, loi: "ma_sai_dang" }); continue; }
    const r = Object.prototype.hasOwnProperty.call(bang || {}, String(t.cam_xuc)) ? bang[String(t.cam_xuc)] : null;
    const icon = r && reactions ? reactions[r.zca] : undefined;
    if (!icon) { tuChoi.push({ ...base, loi: "cam_xuc_khong_co" }); continue; }
    if (di.length >= MAX_PER_RUN) { tuChoi.push({ ...base, loi: "qua_tran" }); continue; }
    di.push({ ...base, icon, kieu: t.kieu === "user" ? "user" : "group",
              dest: { data: { msgId: String(t.ma_tin), cliMsgId: String(t.ma_tin_cli) }, threadId: String(t.chat_id), type: t.kieu === "user" ? "user" : "group" } });
  }
  return { di, tuChoi };
}

/** Thả từng tin; một tin lỗi không dừng loạt. threadType = ThreadType của zca-js ({Group, User}). */
async function reactMany(api, di, { threadType, gapMs = 400 } = {}) {
  const ra = [];
  for (const t of di) {
    try {
      await api.addReaction(t.icon, { ...t.dest, type: t.kieu === "user" ? threadType.User : threadType.Group });
      ra.push({ chat_id: t.chat_id, ma_tin: t.ma_tin, ok: true });
    } catch (e) {
      ra.push({ chat_id: t.chat_id, ma_tin: t.ma_tin, ok: false, loi: String((e && e.message) || e).slice(0, 160) });
    }
    if (gapMs) await new Promise((r) => setTimeout(r, gapMs));
  }
  return ra;
}

module.exports = { kiemLenh, reactMany, MAX_PER_RUN };
