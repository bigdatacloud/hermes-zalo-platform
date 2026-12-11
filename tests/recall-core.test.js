"use strict";
// Lõi thu hồi: từng tin, một tin lỗi không dừng loạt; thiếu cliMsgId ở nhóm → tra lịch sử, CHỈ tin của mình; tin riêng thiếu
// cliMsgId → báo thiếu, không đoán; mã sai dạng / quá trần → không gọi Zalo.
const test = require("node:test");
const assert = require("node:assert/strict");
const { recallMany, ownGroupHistory, MAX_PER_RUN } = require("../scripts/recall-core.js");

const G = "8000000000000000331";
const KHONG_CHO = { gapMs: 0 };

function apiGia({ hong = new Set(), lichSu = [] } = {}) {
  const goi = [];
  return {
    goi,
    getGroupChatHistory: async (gid, n) => { goi.push(["lich_su", gid, n]); return { groupMsgs: lichSu }; },
    undo: async (payload, thread, type) => {
      goi.push(["thu_hoi", payload, thread, type]);
      if (hong.has(payload.msgId)) { const e = new Error("tin quá hạn"); e.code = 1003; throw e; }
      return { status: 0 };
    },
  };
}

test("một tin lỗi không dừng loạt; kiểu Group / User đúng; kết quả từng tin", async () => {
  const api = apiGia({ hong: new Set(["2"]) });
  const r = await recallMany(api, [
    { chat_id: G, kieu: "group", ma_tin: "1", ma_tin_cli: "11" },
    { chat_id: G, kieu: "group", ma_tin: "2", ma_tin_cli: "22" },
    { chat_id: "8000000000000000312", kieu: "user", ma_tin: "3", ma_tin_cli: "33" },
  ], KHONG_CHO);
  assert.deepEqual(r.ket_qua.map((x) => [x.ma_tin, x.ok]), [["1", true], ["2", false], ["3", true]]);
  assert.match(r.ket_qua[1].loi, /^zalo_1003/);
  assert.deepEqual(api.goi.map((g) => g[0] === "thu_hoi" && [g[1].msgId, g[1].cliMsgId, g[3]]), [["1", "11", 1], ["2", "22", 1], ["3", "33", 0]]);
});

test("thiếu cliMsgId ở nhóm: tra lịch sử MỘT lần / nhóm, chỉ nhận tin của mình (isSelf hoặc uidFrom = mình)", async () => {
  const lichSu = [
    { isSelf: true, data: { msgId: "1", cliMsgId: "11", uidFrom: "0", ts: "5" } },
    { isSelf: false, data: { msgId: "2", cliMsgId: "22", uidFrom: "999" } },        // của người khác — không nhận
    { isSelf: false, data: { msgId: "3", cliMsgId: "33", uidFrom: "718" } },        // uid thật của mình
  ];
  const api = apiGia({ lichSu });
  const r = await recallMany(api, [
    { chat_id: G, kieu: "group", ma_tin: "1" }, { chat_id: G, kieu: "group", ma_tin: "2" }, { chat_id: G, kieu: "group", ma_tin: "3" },
  ], { ...KHONG_CHO, selfId: "718" });
  assert.deepEqual(r.ket_qua.map((x) => [x.ma_tin, x.ok, x.loi || null]),
    [["1", true, null], ["2", false, "khong_thay_trong_lich_su_cua_minh"], ["3", true, null]]);
  assert.equal(api.goi.filter((g) => g[0] === "lich_su").length, 1);
  assert.deepEqual(await ownGroupHistory(apiGia({ lichSu }), G), [{ ma_tin: "1", ma_tin_cli: "11", luc: 5, msg_type: "" }],
    "không biết selfId thì chỉ tin isSelf");
});

test("đọc trang tin nhóm: ưu tiên getCloudMessage, không có thì tự khai bản chỉ đọc qua api.custom (Zalo gỡ /api/group/history)", async () => {
  const goi = [];
  const tho = { groupMsgs: [{ msgId: "8500000000001", cliMsgId: "1795613445500", uidFrom: "0", ts: "1795613445591", msgType: "webchat" },
    { msgId: "9", cliMsgId: "99", uidFrom: "555" }] };
  const api = {
    zpwServiceMap: { group_cloud_message: ["https://cm.example"] },
    custom(name, cb) {
      this[name] = (props) => cb({ ctx: { imei: "IM" }, props, utils: {
        encodeAES: (s) => { goi.push(["ma_hoa", JSON.parse(s)]); return "ENC"; },
        makeURL: (u, q) => { goi.push(["url", u, q]); return u; },
        request: async (u, o) => { goi.push(["get", u, o.method]); return "RES"; },
        resolve: async (res, f) => f({ data: JSON.stringify(tho) }),
      } });
    },
    getGroupChatHistory: async () => { throw new Error("404"); },
  };
  const r = await ownGroupHistory(api, G);
  assert.deepEqual(r, [{ ma_tin: "8500000000001", ma_tin_cli: "1795613445500", luc: 1795613445591, msg_type: "webchat" }]);
  assert.deepEqual(goi.find((g) => g[0] === "url").slice(1), ["https://cm.example/api/cm/getrecentv2", { params: "ENC", nretry: 0 }]);
  assert.equal(goi.find((g) => g[0] === "ma_hoa")[1].groupId, G);
  assert.equal(goi.find((g) => g[0] === "get")[2], "GET", "chỉ đọc");
  const api2 = { getCloudMessage: async (gid) => ({ groupMsgs: [{ isSelf: true, data: { msgId: "1", cliMsgId: "2", ts: "3" } }] }) };
  assert.deepEqual((await ownGroupHistory(api2, G)).map((x) => x.ma_tin), ["1"]);
});

test("tin riêng thiếu cliMsgId → báo thiếu, không gọi Zalo; mã sai dạng → không gọi", async () => {
  const api = apiGia();
  const r = await recallMany(api, [{ chat_id: "8000000000000000312", kieu: "user", ma_tin: "5" }, { chat_id: G, kieu: "group", ma_tin: "a1", ma_tin_cli: "1" }], KHONG_CHO);
  assert.deepEqual(r.ket_qua.map((x) => x.loi), ["thieu_cli_msg_id", "ma_sai_dang"]);
  assert.equal(api.goi.length, 0);
});

test("danh sách rỗng / quá trần → ném trước khi gọi Zalo", async () => {
  const api = apiGia();
  await assert.rejects(recallMany(api, [], KHONG_CHO), /rỗng/);
  const nhieu = Array.from({ length: MAX_PER_RUN + 1 }, (_, i) => ({ chat_id: G, kieu: "group", ma_tin: String(i + 1), ma_tin_cli: "1" }));
  await assert.rejects(recallMany(api, nhieu, KHONG_CHO), /quá trần/);
  assert.equal(api.goi.length, 0);
});

// ---- phân trang lịch sử nhóm (trước chỉ 50 tin mới nhất). Trang sau gửi lastMsgId của trang trước; isOld = 1 → getoldv2.
function apiTrang(trang, { loiTai = -1 } = {}) {
  const goi = [];
  const api = {
    zpwServiceMap: { group_cloud_message: ["https://cm.example"] },
    custom(name, cb) {
      this[name] = (props) => cb({ ctx: { imei: "IM" }, props, utils: {
        encodeAES: (s) => { goi.push(["ma_hoa", JSON.parse(s)]); return "ENC"; },
        makeURL: (u) => { goi.push(["url", u]); return u; },
        request: async () => "RES",
        resolve: async (res, f) => {
          const n = goi.filter((g) => g[0] === "url").length - 1;
          if (n === loiTai) { const e = new Error("hết"); e.code = -69; throw e; }
          return f({ data: JSON.stringify(trang[n] || { groupMsgs: [], hasMore: 0 }) });
        },
      } });
    },
  };
  return { api, goi };
}
const tinMinh = (id) => ({ msgId: id, cliMsgId: "9" + id, uidFrom: "0", ts: "1" });

test("lịch sử nhóm phân trang: trang 2 dùng lastMsgId + getoldv2 khi isOld; dừng khi đủ mã cần tìm", async () => {
  const trang = [
    { groupMsgs: [tinMinh("30")], hasMore: 1, lastMsgId: "30", isOld: 1 },
    { groupMsgs: [tinMinh("20")], hasMore: 1, lastMsgId: "20", isOld: 1 },
    { groupMsgs: [tinMinh("10")], hasMore: 1, lastMsgId: "10", isOld: 1 },
  ];
  const { api, goi } = apiTrang(trang);
  const r = await ownGroupHistory(api, G, { can: ["20"], gapMs: 0 });
  assert.deepEqual(r.map((x) => x.ma_tin), ["30", "20"], "dừng ngay khi thấy mã cần tìm — không đọc trang 3");
  const urls = goi.filter((g) => g[0] === "url").map((g) => g[1]);
  assert.deepEqual(urls, ["https://cm.example/api/cm/getrecentv2", "https://cm.example/api/cm/getoldv2"]);
  const p = goi.filter((g) => g[0] === "ma_hoa").map((g) => [g[1].globalMsgId, g[1].src]);
  assert.deepEqual(p, [["0", 1], ["30", 3]]);
});

test("lịch sử nhóm phân trang: dừng khi hasMore 0 / -69 / trang rỗng không lùi / trần trang", async () => {
  const hai = [{ groupMsgs: [tinMinh("2")], hasMore: 1, lastMsgId: "2", isOld: 0 }, { groupMsgs: [tinMinh("1")], hasMore: 0, lastMsgId: "1" }];
  let t = apiTrang(hai);
  assert.deepEqual((await ownGroupHistory(t.api, G, { can: ["99"], gapMs: 0 })).map((x) => x.ma_tin), ["2", "1"]);
  assert.deepEqual(t.goi.filter((g) => g[0] === "url").map((g) => g[1].split("/").pop()), ["getrecentv2", "getrecentv2"], "isOld 0 → vẫn getrecentv2");

  t = apiTrang([{ groupMsgs: [tinMinh("5")], hasMore: 1, lastMsgId: "5", isOld: 1 }], { loiTai: 1 });
  assert.deepEqual((await ownGroupHistory(t.api, G, { can: ["99"], gapMs: 0 })).map((x) => x.ma_tin), ["5"], "-69 = hết, giữ trang đã có");

  t = apiTrang([{ groupMsgs: [tinMinh("5")], hasMore: 1, lastMsgId: "5" }, { groupMsgs: [], hasMore: 1, lastMsgId: "5" }]);
  await ownGroupHistory(t.api, G, { can: ["99"], gapMs: 0 });
  assert.equal(t.goi.filter((g) => g[0] === "url").length, 2, "trang rỗng mà lastMsgId không đổi → dừng");

  const vo = Array.from({ length: 30 }, (_, i) => ({ groupMsgs: [tinMinh(String(100 - i))], hasMore: 1, lastMsgId: String(100 - i), isOld: 1 }));
  t = apiTrang(vo);
  assert.equal((await ownGroupHistory(t.api, G, { can: ["1"], gapMs: 0, trang: 3 })).length, 3, "trần trang");
});

test("lịch sử nhóm: lỗi khác -69 ở trang sau vẫn ném (không nuốt lỗi thật)", async () => {
  const t = apiTrang([{ groupMsgs: [tinMinh("5")], hasMore: 1, lastMsgId: "5", isOld: 1 }]);
  const goc = t.api.custom.bind(t.api);
  t.api.custom = (name, cb) => goc(name, async (o) => { if (o.props.lastMsgId) { const e = new Error("mạng"); e.code = 500; throw e; } return cb(o); });
  await assert.rejects(ownGroupHistory(t.api, G, { can: ["99"], gapMs: 0 }), /mạng/);
});

test("recallMany thiếu cliMsgId ở nhóm: tra lịch sử tìm đúng mã cần (qua nhiều trang)", async () => {
  const trang = [{ groupMsgs: [tinMinh("30")], hasMore: 1, lastMsgId: "30", isOld: 1 }, { groupMsgs: [tinMinh("20")], hasMore: 0, lastMsgId: "20" }];
  const { api } = apiTrang(trang);
  const da = [];
  api.undo = async (p) => { da.push([p.msgId, p.cliMsgId]); return {}; };
  const r = await recallMany(api, [{ chat_id: G, kieu: "group", ma_tin: "20" }], { gapMs: 0, historyGapMs: 0 });
  assert.deepEqual(r.ket_qua.map((x) => x.ok), [true]);
  assert.deepEqual(da, [["20", "920"]]);
});
