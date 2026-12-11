// remove-member-core.js (tên cũ xoa-thanh-vien-core.js, nay là stub) — lõi xoá thành viên khỏi MỘT nhóm Zalo. Nơi DUY NHẤT
// của plugin gọi lệnh xoá người (test tests/remove-member.test.js canh); mọi lệnh quản trị khác (thêm, duyệt, chặn, giải tán, đổi quyền) vẫn cấm.
// Thuần: nhận `api` (zca-js đã đăng nhập hoặc giả), không đọc tệp. Danh sách đã được bộ kiểm của nơi dùng duyệt (script
// xoa_thanh_vien_mot_lan.js lấy từ bộ kiểm, không nhận từ bên gọi). Lõi kiểm lại TẠI CHỖ những điều đọc được từ Zalo ngay trước khi xoá:
//   - tài khoản phải là trưởng hoặc phó nhóm;
//   - không bao giờ xoá trưởng nhóm, phó nhóm, chính tài khoản, mã trong `cam`;
//   - tối đa MAX_PER_RUN người một lần;
//   - xoá TỪNG người, giãn cách `gapMs` ms; người không còn trong nhóm (Zalo mã 165) → ghi lại, làm tiếp; lỗi khác → dừng, người còn
// lại "chua_xoa_vi_dung".
// Khoá vào (`group_id`, `uids`, `cam`) và khoá / giá trị kết quả (`ket_qua`, `dung`, `loi`, "duoc_bao_ve"…) là giao thức với skill gọi — giữ nguyên.
"use strict";

const MAX_PER_RUN = 30;
const NOT_IN_GROUP_CODE = 165;
const defaultSleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function checkAndRemove(api, request, selfId, { gapMs = 1500, sleep = defaultSleep } = {}) {
  const gid = String((request && request.group_id) || "").trim();
  const uids = [...new Set(((request && request.uids) || []).map((u) => String(u).trim()).filter(Boolean))];
  const protectedIds = new Set(((request && request.cam) || []).map((u) => String(u).trim()));
  const self = String(selfId || "").trim();
  if (!gid) throw new Error("thiếu group_id");
  if (!uids.length) throw new Error("danh sách xoá rỗng");
  if (!self) throw new Error("không biết mã tài khoản đang đăng nhập");
  if (uids.length > MAX_PER_RUN) throw new Error(`quá trần ${MAX_PER_RUN} người một lần (${uids.length})`);

  const info = ((await api.getGroupInfo([gid])) || {}).gridInfoMap || {};
  const g = info[gid] || {};
  const owner = String(g.creatorId || "");
  const deputies = new Set((g.adminIds || []).map(String));
  const results = [];
  if (owner !== self && !deputies.has(self)) {
    for (const u of uids) results.push({ uid: u, ok: false, loi: "khong_co_quyen" });
    return { group_id: gid, ket_qua: results, dung: false };
  }
  let stopped = false;
  let called = false;
  for (const u of uids) {
    if (u === owner || deputies.has(u) || u === self || protectedIds.has(u)) { results.push({ uid: u, ok: false, loi: "duoc_bao_ve" }); continue; }
    if (stopped) { results.push({ uid: u, ok: false, loi: "chua_xoa_vi_dung" }); continue; }
    if (called && gapMs > 0) await sleep(gapMs);
    called = true;
    try {
      const r = (await api.removeUserFromGroup(u, gid)) || {};
      const rejected = (r.errorMembers || []).map(String).includes(u);
      results.push(rejected ? { uid: u, ok: false, loi: "zalo_tu_choi" } : { uid: u, ok: true, loi: null });
      if (rejected) stopped = true;
    } catch (e) {
      const code = e && e.code;
      if (Number(code) === NOT_IN_GROUP_CODE) { results.push({ uid: u, ok: false, loi: "khong_con_trong_nhom" }); continue; }
      results.push({ uid: u, ok: false, loi: code ? `zalo_${code}` : `loi: ${String((e && e.message) || e).slice(0, 120)}` });
      stopped = true;
    }
  }
  return { group_id: gid, ket_qua: results, dung: stopped };
}

// Tên cũ (kiemVaXoa / TRAN_MOI_LAN) cho nơi còn require scripts/xoa-thanh-vien-core.js .
module.exports = { checkAndRemove, MAX_PER_RUN, kiemVaXoa: checkAndRemove, TRAN_MOI_LAN: MAX_PER_RUN };
