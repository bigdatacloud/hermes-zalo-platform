// recall-core.js — lõi THU HỒI tin do chính tài khoản Zalo gửi. Nơi DUY NHẤT của plugin gọi lệnh thu
// hồi của zca-js (tests/remove-member.test.js canh bản đồ "tệp → lệnh ghi"; module giám sát nhóm vẫn cấm mọi lệnh ghi).
// Thuần: nhận `api` (zca-js đã đăng nhập hoặc giả), không đọc tệp. Danh sách tin đã được lệnh thu_hoi_tin.py đối chiếu với sổ gửi đi;
// script thu_hoi_mot_lan.js kiểm lại sổ trước khi gọi lõi. Lõi kiểm thêm tại chỗ:
//   - mã số hợp lệ, tối đa MAX_PER_RUN tin một lần;
//   - tin thiếu cliMsgId: nhóm → tra lịch sử nhóm (chỉ đọc), CHỈ nhận tin của chính tài khoản (isSelf); tin riêng → báo thiếu, không đoán;
//   - thu hồi TỪNG tin, giãn cách `gapMs`; một tin lỗi ghi lại rồi làm tiếp (không dừng loạt).
"use strict";

const MAX_PER_RUN = 50;
const HISTORY_COUNT = 50;
const defaultSleep = (ms) => new Promise((r) => setTimeout(r, ms));
const isDigits = (v) => /^\d{1,25}$/.test(String(v == null ? "" : v));

/** Tin của CHÍNH tài khoản trong `count` tin mới nhất của nhóm: [{ma_tin, ma_tin_cli, luc, msg_type}]. zca-js đánh isSelf khi uidFrom
 *  là "0"; lịch sử có khi trả uid thật của tài khoản → nhận cả uidFrom === selfId. Không biết selfId thì chỉ tin isSelf. */
// Đọc trang tin mới nhất của một nhóm. Zalo đã gỡ `/api/group/history` (getGroupChatHistory của zca-js 2.1.2 trả 404;
// zca-js upstream đánh dấu deprecated, thay bằng getCloudMessage từ 2.3.0). Thứ tự: getCloudMessage có sẵn (zca-js ≥ 2.3.0) → tự
// khai một bản CHỈ ĐỌC qua điểm mở rộng `api.custom` của zca-js (cùng endpoint `group_cloud_message …/api/cm/getrecentv2` như zca-js
// 2.3.0, MIT) → getGroupChatHistory cũ. Gỡ bản tự khai khi nâng zca-js.
// PHÂN TRANG (trước chỉ 50 tin mới nhất). Tham số theo zca-js upstream src/apis/getCloudMessage.ts (MIT): trang đầu getrecentv2 với
// globalMsgId "0", src 1 (OVERFLOW); trang sau globalMsgId = lastMsgId của trang trước, src 3 (LOADMORE), tới getoldv2 khi trang trước trả
// isOld = 1. Dừng khi hasMore ≠ 1, trang rỗng mà isFiltered = 1 hoặc lastMsgId không đổi, Zalo trả mã -69 (hết để tải), đủ mã cần tìm, hoặc
// hết trần trang. VERSION-SENSITIVE: bản tự khai bám endpoint + tham số nội bộ của Zalo Web — gỡ khi nâng zca-js ≥ 2.3.0 (dùng getCloudMessage).
const SRC_OVERFLOW = 1;   // Zalo Web: lần đầu tải tin mới nhất
const SRC_LOADMORE = 3;   // Zalo Web: tải tin cũ hơn từ con trỏ
const HISTORY_PAGES = 6;  // trần trang mặc định (≈ 300 tin); THU_HOI_LICH_SU_TRANG ghi đè, tối đa HISTORY_PAGES_MAX
const HISTORY_PAGES_MAX = 20;
const HISTORY_GAP_MS = 800;
const ERR_NOTHING_MORE = -69;

/** (groupId, lastMsgId, isOld) → một trang thô {groupMsgs, hasMore, lastMsgId, isOld, isFiltered}. Không có cách đọc → null. */
function cloudPageFn(api) {
  if (typeof api.getCloudMessage === "function") {
    return (gid, last, isOld) => api.getCloudMessage(gid, last || undefined, { isOld: Boolean(isOld) });
  }
  const map = api.zpwServiceMap && api.zpwServiceMap.group_cloud_message;
  if (typeof api.custom !== "function" || !Array.isArray(map) || !map[0]) return null;
  if (typeof api.ecoCloudPage !== "function") {
    api.custom("ecoCloudPage", async ({ ctx, utils, props }) => {
      const last = props.lastMsgId ? String(props.lastMsgId) : "";
      const params = { groupId: String(props.groupId), globalMsgId: last || "0", count: HISTORY_COUNT, msgIds: [], imei: ctx.imei,
        src: last ? SRC_LOADMORE : SRC_OVERFLOW };
      const enc = utils.encodeAES(JSON.stringify(params));
      if (!enc) throw new Error("Failed to encrypt params");
      const url = utils.makeURL(`${map[0]}/api/cm/${props.isOld ? "getoldv2" : "getrecentv2"}`, { params: enc, nretry: 0 });
      const res = await utils.request(url, { method: "GET" });
      return utils.resolve(res, (result) => (typeof result.data === "string" ? JSON.parse(result.data) : result.data));
    });
  }
  return (gid, last, isOld) => api.ecoCloudPage({ groupId: gid, lastMsgId: last || "", isOld: Boolean(isOld) });
}

function ownOf(page, selfId) {
  const out = [];
  for (const m of (page && page.groupMsgs) || []) {
    const d = (m && m.data) || m || {};   // bản zca-js bọc GroupMessage {data, isSelf}; bản tự khai trả tin thô
    const self = Boolean(m && m.isSelf) || String(d.uidFrom) === "0" || Boolean(selfId && String(d.uidFrom || "") === String(selfId));
    if (!self) continue;
    if (!isDigits(d.msgId) || !isDigits(d.cliMsgId)) continue;
    out.push({ ma_tin: String(d.msgId), ma_tin_cli: String(d.cliMsgId), luc: Number(d.ts) || null, msg_type: String(d.msgType || "") });
  }
  return out;
}

function pagesLimit(v) {
  const n = Math.floor(Number(v));
  if (!Number.isFinite(n) || n < 1) return HISTORY_PAGES;
  return Math.min(n, HISTORY_PAGES_MAX);
}

/** Tin của CHÍNH tài khoản trong lịch sử nhóm, đọc từ mới tới cũ theo trang: [{ma_tin, ma_tin_cli, luc, msg_type}].
 *  opts: {can: [mã tin cần tìm] (đủ thì dừng; rỗng = đọc tới trần), selfId, trang (trần trang), gapMs, sleep}.
 *  Còn nhận chữ ký cũ ownGroupHistory(api, gid, count, selfId) (count bỏ qua — trang Zalo cố định 50 tin). */
async function ownGroupHistory(api, groupId, opts = {}, selfIdOld = "") {
  if (typeof opts !== "object" || opts === null) opts = { selfId: selfIdOld };
  const selfId = opts.selfId || "";
  const want = new Set((opts.can || []).map(String));
  const maxPages = pagesLimit(opts.trang != null ? opts.trang : process.env.THU_HOI_LICH_SU_TRANG);
  const gapRaw = opts.gapMs != null ? opts.gapMs : process.env.THU_HOI_LICH_SU_GIAN_MS;
  const gap = Number.isFinite(Number(gapRaw)) && gapRaw !== "" && gapRaw != null ? Number(gapRaw) : HISTORY_GAP_MS;
  const sleep = opts.sleep || defaultSleep;
  const gid = String(groupId);
  const page = cloudPageFn(api);
  if (!page) return ownOf((await api.getGroupChatHistory(gid, HISTORY_COUNT)) || {}, selfId);   // bản cũ (Zalo đã gỡ — 404): một trang
  const out = [];
  const seen = new Set();
  let last = "", isOld = false;
  for (let i = 0; i < maxPages; i++) {
    if (i > 0 && gap > 0) await sleep(gap);
    let res;
    try {
      res = (await page(gid, last, isOld)) || {};
    } catch (e) {
      if (i > 0 && e && Number(e.code) === ERR_NOTHING_MORE) break;   // hết tin để tải — giữ các trang đã có
      throw e;
    }
    for (const t of ownOf(res, selfId)) {
      if (!seen.has(t.ma_tin)) { seen.add(t.ma_tin); out.push(t); }
    }
    if (want.size && [...want].every((m) => seen.has(m))) break;
    const empty = !((res.groupMsgs || []).length);
    const next = res.lastMsgId ? String(res.lastMsgId) : "";
    if (Number(res.hasMore) !== 1 || !next || next === last || (empty && Number(res.isFiltered) === 1)) break;
    last = next;
    isOld = Number(res.isOld) === 1;
  }
  return out;
}

/** items: [{chat_id, kieu: "group"|"user", ma_tin, ma_tin_cli?}] → {ket_qua: [{chat_id, ma_tin, ok, loi}]}. */
async function recallMany(api, items, { gapMs = 1500, sleep = defaultSleep, threadType = { User: 0, Group: 1 }, selfId = "", historyGapMs } = {}) {
  const list = Array.isArray(items) ? items : [];
  if (!list.length) throw new Error("danh sách thu hồi rỗng");
  if (list.length > MAX_PER_RUN) throw new Error(`quá trần ${MAX_PER_RUN} tin một lần (${list.length})`);
  const results = [];
  const history = new Map();   // nhóm → Map(mã tin → cli) của tin chính mình (một lần tra / nhóm)
  let called = false;
  for (const t of list) {
    const chat = String((t && t.chat_id) || ""), mid = String((t && t.ma_tin) || "");
    const group = t && t.kieu === "group";
    const base = { chat_id: chat, ma_tin: mid };
    if (!isDigits(chat) || !isDigits(mid)) { results.push({ ...base, ok: false, loi: "ma_sai_dang" }); continue; }
    let cli = isDigits(t.ma_tin_cli) ? String(t.ma_tin_cli) : "";
    if (!cli) {
      if (!group) { results.push({ ...base, ok: false, loi: "thieu_cli_msg_id" }); continue; }
      try {
        if (!history.has(chat)) {
          // mọi tin thiếu cli của nhóm này trong loạt — đọc trang tới khi đủ (một lần tra / nhóm)
          const can = list.filter((x) => x && String(x.chat_id) === chat && x.kieu === "group" && !isDigits(x.ma_tin_cli)).map((x) => String(x.ma_tin));
          const h = await ownGroupHistory(api, chat, { can, selfId, sleep, gapMs: historyGapMs });
          history.set(chat, new Map(h.map((x) => [x.ma_tin, x.ma_tin_cli])));
        }
      } catch (e) {
        results.push({ ...base, ok: false, loi: `tra_lich_su_loi: ${String((e && e.message) || e).slice(0, 120)}` });
        continue;
      }
      cli = history.get(chat).get(mid) || "";
      if (!cli) { results.push({ ...base, ok: false, loi: "khong_thay_trong_lich_su_cua_minh" }); continue; }
    }
    if (called && gapMs > 0) await sleep(gapMs);
    called = true;
    try {
      await api.undo({ msgId: mid, cliMsgId: cli }, chat, group ? threadType.Group : threadType.User);
      results.push({ ...base, ma_tin_cli: cli, ok: true, loi: null });
    } catch (e) {
      const code = e && e.code;
      results.push({ ...base, ma_tin_cli: cli, ok: false, loi: code ? `zalo_${code}: ${String(e.message || "").slice(0, 120)}` : `loi: ${String((e && e.message) || e).slice(0, 160)}` });
    }
  }
  return { ket_qua: results };
}

module.exports = { recallMany, ownGroupHistory, MAX_PER_RUN, HISTORY_COUNT };
