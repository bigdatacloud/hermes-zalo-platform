"use strict";
// Giám sát nhóm Zalo — phần SIDECAR.
// Tệp này CHỈ ĐỌC và THUẦN (không đăng nhập, không mạng): đổi dữ liệu zca-js thành dạng sidecar phát cho adapter, đọc tệp hiệu lực
// của giám sát để chặn gửi vào nhóm "chỉ giám sát". Lõi không biết nơi dùng nào: nhóm / thư mục nằm ở group-monitor.json (tên cũ giam-sat.json) + hieu-luc.json
// (do features/group_monitor.py ghi). Sidecar KHÔNG gọi lệnh ghi nào của zca-js — tests/group-monitor.test.js quét cả tệp này lẫn sidecar.js.
// Tên cũ của tệp: sidecar/giam-sat.js (giờ chỉ là stub require tệp này).
const path = require("path");

const EFFECTIVE_FILE_NAME = "hieu-luc.json";
const SCHEMA_VERSION = 1;
const MAX_FILE_BYTES = 1 << 20;
const BLOCK_REASON = "BLOCKED_BY_GIAM_SAT: nhóm chỉ giám sát, không gửi";
/** Tiền tố lỗi khi KHÔNG có group-monitor.json / giam-sat.json — chỗ không dùng giám sát thì sidecar im, không cảnh báo (sidecar.js đọc tiền tố này). */
const MISSING_CONFIG_PREFIX = "không có tệp";
const FILE_MESSAGE_TYPES = new Set(["share.file", "chat.photo", "chat.video.msg", "chat.voice"]);   // msgType của zca-js (utils.getClientMessageType)
const ID_RE = /^[0-9]{1,30}$/;

// ---- mã số: KHÔNG bao giờ đi qua Number() -----------------------------------------------------------------------------------------
/** Mã Zalo (nhóm / người) → chuỗi chữ số, hoặc "" khi không chắc đúng. Nhận: chuỗi chữ số, bigint, số NGUYÊN AN TOÀN, đối tượng BigNumber
 *  (json-bigint trả mã > 15 chữ số dạng này; toString của nó ra đủ chữ số). Số JS > 2^53 đã bị làm tròn → "" (thà không có còn hơn sai). */
function idString(v) {
  if (typeof v === "bigint") return v > 0n ? v.toString() : "";
  if (typeof v === "string") {
    const s = v.trim();
    return ID_RE.test(s) ? s : "";
  }
  if (typeof v === "number") return Number.isSafeInteger(v) && v > 0 ? String(v) : "";
  if (v && typeof v === "object" && !Array.isArray(v) && typeof v.toString === "function") {
    const s = v.toString();
    return ID_RE.test(s) ? s : "";
  }
  return "";
}

function stringOrNull(v) {
  return typeof v === "string" && v.trim() ? v.trim() : null;
}

function nonNegativeNumber(v) {
  const n = typeof v === "number" ? v : typeof v === "string" && v.trim() ? Number(v.trim()) : NaN;
  return Number.isFinite(n) && n >= 0 ? n : null;
}

function jsonOrNull(v) {
  if (v && typeof v === "object") return v;
  if (typeof v !== "string") return null;
  try {
    const j = JSON.parse(v);
    return j && typeof j === "object" ? j : null;
  } catch (_) {
    return null;
  }
}

// ---- tệp đính kèm của tin ------------------------------------------------------------------------------------------------------
function extensionFromName(name) {
  if (!name) return null;
  const i = name.lastIndexOf(".");
  if (i <= 0) return null;
  const ext = name.slice(i + 1).toLowerCase();
  return /^[a-z0-9]{1,10}$/.test(ext) ? ext : null;
}

/** Khối `tep` của tin đến: { ten, duoi, co } cho tin tệp / ảnh / video / thoại, null cho mọi tin khác.
 *  Tin tệp (share.file): title = TÊN TỆP; ảnh / video / thoại: title chỉ là chú thích → ten = null. duoi / co lấy ở `params`
 *  (chuỗi JSON hoặc object: fileExt, fileSize); thiếu fileExt mà là tệp thì suy từ tên. KHÔNG mang đường tải (href có chữ ký) ra ngoài. */
function attachmentFromContent(content, msgType) {
  const kind = String(msgType || "");
  if (!FILE_MESSAGE_TYPES.has(kind)) return null;
  const c = content && typeof content === "object" ? content : {};
  const p = jsonOrNull(c.params) || {};
  const name = kind === "share.file" ? stringOrNull(c.title) : null;
  const declaredExt = typeof p.fileExt === "string" ? p.fileExt.trim().replace(/^\.+/, "").toLowerCase() : "";
  const ext = /^[a-z0-9]{1,10}$/.test(declaredExt) ? declaredExt : extensionFromName(name);
  return { ten: name === null ? null : name.slice(0, 255), duoi: ext, co: nonNegativeNumber(p.fileSize) };
}

// ---- sự kiện nhóm --------------------------------------------------------------------------------------------------------------
const SECONDS_MAX = 1e10;
const MILLIS_MIN = 1e12;
function toMillis(v, now) {
  let n = NaN;
  if (typeof v === "number") n = v;
  else if (typeof v === "string" || (v && typeof v === "object")) n = Number(String(v).trim());   // chuỗi hoặc BigNumber
  if (!Number.isFinite(n) || n <= 0) return now;
  const t = Math.trunc(n);
  if (t > MILLIS_MIN) return t;
  if (t > SECONDS_MAX) return now;
  return t * 1000;
}

function affectedPeople(kind, d) {
  if (kind === "join_request") return (Array.isArray(d.uids) ? d.uids : []).map((u) => ({ id: idString(u), ten: null }));
  // updateMembers: mảng { id, dName } (đa số sự kiện) hoặc mảng mã trần (accept_remind / reject_remind)
  return (Array.isArray(d.updateMembers) ? d.updateMembers : []).map((m) =>
    (m && typeof m === "object" && "id" in m ? { id: idString(m.id), ten: stringOrNull(m.dName) } : { id: idString(m), ten: null }));
}

/** Sự kiện nhóm của zca-js (listener "group_event": { type, act, threadId, isSelf, data }) → dạng sidecar phát cho adapter, hoặc null khi
 *  không đọc được mã nhóm CHÍNH XÁC (rác, hoặc số JS đã bị làm tròn — chưa vá bigint). Không lọc theo loại sự kiện: adapter chọn loại cần ghi.
 *  la_minh: tài khoản giám sát là người làm hoặc người bị tác động (zca đặt isSelf = false cho join_request nên đối chiếu cả danh sách). */
function groupEvent(ev, selfId, now = Date.now()) {
  if (!ev || typeof ev !== "object") return null;
  const kind = typeof ev.type === "string" && ev.type ? ev.type : null;
  if (!kind) return null;
  const d = ev.data && typeof ev.data === "object" ? ev.data : {};
  const groupId = idString(ev.threadId) || idString(d.groupId) || idString(d.group_id);
  if (!groupId) return null;
  const actor = idString(d.sourceId) || idString(d.actorId) || null;
  const affected = affectedPeople(kind, d).filter((x) => x.id);
  const self = idString(selfId);
  const pendingCount = kind === "join_request" ? nonNegativeNumber(d.totalPending) : null;
  return {
    loai: kind,
    act: typeof ev.act === "string" ? ev.act : null,
    group_id: groupId,
    group_name: stringOrNull(d.groupName),
    nguoi_lam: actor,
    nguoi_bi: affected,
    la_minh: Boolean(ev.isSelf) || Boolean(self && (actor === self || affected.some((x) => x.id === self))),
    so_cho_duyet: pendingCount,
    ts: toMillis(d.time, now),
  };
}

// ---- tệp hiệu lực: nhóm CHỈ giám sát bị chặn gửi -------------------------------------------------------------------------------------
const STATE = new WeakMap();   // fsMod -> Map(tệp cấu hình -> trạng thái đã nạp): hai cấu hình / hai bản fs giả không lẫn nhau

function signature(st) {
  return [st.mtimeMs, st.size, st.ino, st.ctimeMs].join(":");   // inode đổi khi thay nguyên tử (os.replace) — cùng cỡ byte vẫn nhận ra
}

function readJson(fsMod, file, st) {
  if (typeof st.isFile === "function" && !st.isFile()) throw new Error("không phải tệp thường");
  if (st.size > MAX_FILE_BYTES) throw new Error("quá lớn");
  return JSON.parse(String(fsMod.readFileSync(file, "utf8")).replace(/^﻿/, ""));
}

/** Một khoá của group-monitor.json có hai cách viết: tên mới (version / directory) ← tên cũ (phien_ban / thu_muc) — giống features/group_monitor.py.
 *  Cả hai cùng có = tệp hỏng. Các khoá khác của tệp do phía Python kiểm; sidecar chỉ cần hai khoá này. */
function pickKey(j, newKey, oldKey) {
  const hasNew = Object.prototype.hasOwnProperty.call(j, newKey);
  const hasOld = Object.prototype.hasOwnProperty.call(j, oldKey);
  if (hasNew && hasOld) throw new Error(`khoá ${newKey} và ${oldKey} cùng có (hai cách viết của một khoá)`);
  return hasNew ? j[newKey] : j[oldKey];
}

function checkConfig(j) {
  if (!j || typeof j !== "object" || Array.isArray(j)) throw new Error("phải là object JSON");
  if (pickKey(j, "version", "phien_ban") !== SCHEMA_VERSION) throw new Error("phien_ban phải là 1");
  const dir = pickKey(j, "directory", "thu_muc");
  if (typeof dir !== "string" || !dir.trim() || !(path.isAbsolute(dir) || dir.startsWith("/"))) throw new Error("thu_muc phải là đường dẫn tuyệt đối");
  return dir;
}

function checkEffective(j) {
  if (!j || typeof j !== "object" || Array.isArray(j)) throw new Error("phải là object JSON");
  if (j.phien_ban !== SCHEMA_VERSION) throw new Error("phien_ban phải là 1");
  if (!Array.isArray(j.chi_giam_sat) || j.chi_giam_sat.some((m) => typeof m !== "string" || !ID_RE.test(m))) throw new Error("chi_giam_sat phải là mảng mã nhóm (chuỗi chữ số)");
  return new Set(j.chi_giam_sat);
}

function errorMessage(e) {
  return String((e && e.message) || e).slice(0, 160);
}

/** Đọc tệp hiệu lực của giám sát → { chiGiamSat: Set<mã nhóm>, loi }. Nhóm "chỉ giám sát" = nhóm giám sát mà không có route (features/group_monitor.py ghi).
 *  Luật thiếu / hỏng (khớp phía Python): thiếu group-monitor.json / giam-sat.json (hoặc bị XOÁ sau khi đã nạp tốt = công tắc tắt) → rỗng, không chặn;
 *  hieu-luc.json thiếu / hỏng / sai lược đồ SAU khi đã nạp tốt → giữ tập đã nạp; thiếu hoặc hỏng khi chưa từng nạp tốt (chưa quét lần
 *  nào) → rỗng. `loi` = lý do (chuỗi) cho người vận hành, null khi mọi thứ tốt. Nhớ theo (mtime, cỡ, inode, ctime) — đường gửi
 *  nóng chỉ stat hai tệp, không đọc lại tệp không đổi; bản hỏng cũng chỉ đọc một lần. Tập trả về KHÔNG được sửa (dùng chung giữa các lần gọi). */
function effectiveFromFile(configFile, fsMod) {
  let store = STATE.get(fsMod);
  if (!store) { store = new Map(); STATE.set(fsMod, store); }
  let s = store.get(configFile);
  if (!s) {
    s = { cfgSig: null, cfgError: null, directory: null, hlPath: null, hlSig: null, hlError: null, hlGood: false, set: new Set() };
    store.set(configFile, s);
  }
  const result = () => ({ chiGiamSat: s.set, loi: s.cfgError || s.hlError || null });
  const keepNote = () => (s.directory ? "giữ danh sách đã nạp" : "không chặn nhóm nào");
  const reset = () => { s.directory = null; s.hlPath = null; s.hlSig = null; s.hlError = null; s.hlGood = false; s.set = new Set(); };

  let st;
  try {
    st = fsMod.statSync(configFile);
  } catch (e) {
    if (e && e.code === "ENOENT") {   // thiếu / xoá tệp cấu hình = không giám sát nhóm nào (công tắc tắt)
      reset();
      s.cfgSig = null;
      s.cfgError = `${MISSING_CONFIG_PREFIX} ${configFile} — không chặn nhóm nào`;
      return result();
    }
    s.cfgError = `không đọc được ${configFile} (${errorMessage(e)}) — ${keepNote()}`;
    return result();
  }
  const sig = signature(st);
  if (sig !== s.cfgSig) {
    s.cfgSig = sig;   // chữ ký của bản đang xét, tốt hay hỏng: bản hỏng không bị đọc lại mỗi lệnh gửi
    try {
      const directory = checkConfig(readJson(fsMod, configFile, st));
      if (directory !== s.directory) { reset(); s.directory = directory; }   // đổi thư mục: bỏ danh sách của thư mục cũ
      s.cfgError = null;
    } catch (e) {
      s.cfgError = `${configFile} hỏng (${errorMessage(e)}) — ${keepNote()}`;
    }
  }
  if (!s.directory) return result();

  const effectivePath = path.join(s.directory, EFFECTIVE_FILE_NAME);
  if (effectivePath !== s.hlPath) { s.hlPath = effectivePath; s.hlSig = null; }
  let effStat;
  try {
    effStat = fsMod.statSync(effectivePath);
  } catch (e) {
    if (e && e.code === "ENOENT") {
      s.hlSig = null;   // tệp trở lại thì đọc lại
      if (s.hlGood) s.hlError = `không thấy ${effectivePath} (bị xoá?) — giữ danh sách đã nạp`;   // xoá nhầm thư mục dữ liệu không được mở cổng
      else s.hlError = `chưa có ${effectivePath} (chưa quét lần nào) — không chặn nhóm nào`;
    } else {
      s.hlError = `không đọc được ${effectivePath} (${errorMessage(e)}) — ${s.hlGood ? "giữ danh sách đã nạp" : "không chặn nhóm nào"}`;
    }
    return result();
  }
  const effSig = signature(effStat);
  if (effSig !== s.hlSig) {
    s.hlSig = effSig;
    try {
      s.set = checkEffective(readJson(fsMod, effectivePath, effStat));
      s.hlGood = true;
      s.hlError = null;
    } catch (e) {
      s.hlError = `${effectivePath} hỏng (${errorMessage(e)}) — ${s.hlGood ? "giữ danh sách đã nạp" : "không chặn nhóm nào"}`;
    }
  }
  return result();
}

/** Lý do chặn (chuỗi) nếu mã nhóm thuộc tập chỉ giám sát, ngược lại null. Chặn BẤT KỂ req.type khai gì (như GROUP GUARD). */
function monitorBlockReason(threadId, effective) {
  const id = idString(threadId);
  if (!id || !effective || !effective.chiGiamSat || typeof effective.chiGiamSat.has !== "function") return null;
  return effective.chiGiamSat.has(id) ? BLOCK_REASON : null;
}

// ---- bốn lệnh ĐỌC: đổi trả lời của zca-js thành dạng gọn --------------------------------------------------------------------------
/** Kiểm danh sách mã gửi lên (mảng 1..toiDa chuỗi chữ số). Ném Error nói rõ khoá sai. */
function checkIds(ids, max, key) {
  if (!Array.isArray(ids) || !ids.length) throw new Error(`${key} phải là mảng mã không rỗng`);
  if (ids.length > max) throw new Error(`${key} tối đa ${max} mã mỗi lần (có ${ids.length})`);
  return ids.map((m, i) => {
    const id = idString(m);
    if (!id) throw new Error(`${key}[${i}] không phải mã chữ số hợp lệ`);
    return id;
  });
}

/** getAllGroups → mã mọi nhóm tài khoản đang ở (khoá của gridVerMap; khoá object JSON luôn là chuỗi đủ chữ số). */
function groupIds(res) {
  const m = res && typeof res === "object" && res.gridVerMap && typeof res.gridVerMap === "object" ? res.gridVerMap : {};
  return Object.keys(m).filter((k) => ID_RE.test(k));
}

/** Phần tử "<uid>_<phiên bản>" của memVerList → uid (cắt ở dấu gạch dưới CUỐI; không có thì giữ nguyên). */
function uidFromMemVer(x) {
  const s = typeof x === "string" ? x : "";
  const i = s.lastIndexOf("_");
  return idString(i >= 0 ? s.slice(0, i) : s);
}

/** getGroupInfo → { mã nhóm: { ten, so_thanh_vien, nguoi_lap, quan_tri, thanh_vien } }. Đo  trên tài khoản thật: memberIds và
 *  currentMems TRẢ RỖNG; danh sách thành viên đầy đủ ở memVerList dạng "<uid>_<phiên bản>". */
function groupsFromInfo(res) {
  const map = res && typeof res === "object" && res.gridInfoMap && typeof res.gridInfoMap === "object" ? res.gridInfoMap : {};
  const out = {};
  for (const [id, g] of Object.entries(map)) {
    if (!ID_RE.test(id) || !g || typeof g !== "object") continue;
    out[id] = {
      ten: String(g.name || g.groupName || ""),
      so_thanh_vien: Number(g.totalMember) || 0,
      nguoi_lap: idString(g.creatorId),
      quan_tri: (Array.isArray(g.adminIds) ? g.adminIds : []).map(idString).filter(Boolean),
      thanh_vien: (Array.isArray(g.memVerList) ? g.memVerList : []).map(uidFromMemVer).filter(Boolean),
    };
  }
  return out;
}

/** getGroupMembersInfo → { uid: { ten } }. Khoá theo id của hồ sơ; hậu tố "_<n>" (nếu khoá / id có) cắt đi. Chưa đo dạng khoá thật. */
function memberProfiles(res) {
  const map = res && typeof res === "object" && res.profiles && typeof res.profiles === "object" ? res.profiles : {};
  const out = {};
  const uidOf = (v) => (typeof v === "string" ? uidFromMemVer(v) : idString(v));
  for (const [key, p] of Object.entries(map)) {
    if (!p || typeof p !== "object") continue;
    const uid = uidOf(p.id) || uidOf(key);
    if (!uid) continue;
    out[uid] = { ten: String(p.displayName || p.zaloName || "") };
  }
  return out;
}

/** getPendingGroupMembers → [{ uid, ten }] (người xin vào đang chờ duyệt). */
function pendingMembers(res) {
  const list = res && typeof res === "object" && Array.isArray(res.users) ? res.users : [];
  return list.map((u) => ({ uid: idString(u && u.uid), ten: String((u && (u.dpn || u.displayName)) || "") })).filter((x) => x.uid);
}

module.exports = {
  attachmentFromContent, groupEvent, effectiveFromFile, monitorBlockReason,
  checkIds, groupIds, groupsFromInfo, memberProfiles, pendingMembers,
  idString, MISSING_CONFIG_PREFIX, BLOCK_REASON,
  // Tên cũ — cho nơi còn require sidecar/giam-sat.js.
  tepTuNoiDung: attachmentFromContent, suKienNhom: groupEvent, hieuLucTuTep: effectiveFromFile, chanGiamSat: monitorBlockReason,
  kiemMa: checkIds, idsNhom: groupIds, nhomTuThongTin: groupsFromInfo, hoSoThanhVien: memberProfiles, choDuyet: pendingMembers,
  idChuoi: idString, TIEN_TO_THIEU_CAU_HINH: MISSING_CONFIG_PREFIX, LY_DO_CHAN: BLOCK_REASON,
};
