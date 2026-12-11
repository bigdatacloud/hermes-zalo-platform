"use strict";
// Thả cảm xúc MỘT lần từ script cron:
// chỉ cảm xúc có trong cam-xuc.json, mã số đúng dạng, trần số tin / lượt; một tin lỗi không dừng loạt; KHÔNG thử lại (hết giờ có thể đã thả).
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const { kiemLenh, reactMany, MAX_PER_RUN } = require("../scripts/react-core.js");

const BANG = require(path.join(__dirname, "..", "sidecar", "cam-xuc.json")).cam_xuc;
const REACTIONS = { LIKE: "/-strong", HEART: "/-heart" };
const G = "8000000000000000316";

test("lọc lệnh: cảm xúc lạ, mã sai dạng → từ chối, không gọi Zalo", () => {
  const { di, tuChoi } = kiemLenh([
    { chat_id: G, kieu: "group", ma_tin: "8537467877895", ma_tin_cli: "1795831785694", cam_xuc: "like" },
    { chat_id: G, kieu: "group", ma_tin: "1", ma_tin_cli: "2", cam_xuc: "bom" },
    { chat_id: "abc", kieu: "group", ma_tin: "1", ma_tin_cli: "2", cam_xuc: "like" },
    { chat_id: G, kieu: "group", ma_tin: "1", ma_tin_cli: "", cam_xuc: "like" },
  ], BANG, REACTIONS);
  assert.equal(di.length, 1);
  assert.equal(di[0].icon, "/-strong");
  assert.deepEqual(di[0].dest, { data: { msgId: "8537467877895", cliMsgId: "1795831785694" }, threadId: G, type: "group" });
  assert.deepEqual(tuChoi.map((x) => x.loi), ["cam_xuc_khong_co", "ma_sai_dang", "ma_sai_dang"]);
});

test("trần số tin một lượt", () => {
  const ds = Array.from({ length: MAX_PER_RUN + 3 }, (_, i) => ({ chat_id: G, kieu: "group", ma_tin: String(100 + i), ma_tin_cli: "9", cam_xuc: "like" }));
  const { di, tuChoi } = kiemLenh(ds, BANG, REACTIONS);
  assert.equal(di.length, MAX_PER_RUN);
  assert.equal(tuChoi.length, 3);
  assert.ok(tuChoi.every((x) => x.loi === "qua_tran"));
});

test("một tin lỗi không dừng loạt, mỗi tin gọi đúng một lần, kiểu nhóm / người đúng", async () => {
  const goi = [];
  const api = { addReaction: async (icon, dest) => { goi.push([icon, dest]); if (dest.data.msgId === "2") throw new Error("hong"); return {}; } };
  const { di } = kiemLenh([
    { chat_id: G, kieu: "group", ma_tin: "1", ma_tin_cli: "11", cam_xuc: "like" },
    { chat_id: G, kieu: "group", ma_tin: "2", ma_tin_cli: "22", cam_xuc: "like" },
    { chat_id: "8000000000000000312", kieu: "user", ma_tin: "3", ma_tin_cli: "33", cam_xuc: "heart" },
  ], BANG, REACTIONS);
  const kq = await reactMany(api, di, { threadType: { Group: 1, User: 0 }, gapMs: 0 });
  assert.equal(goi.length, 3);
  assert.deepEqual(goi.map((g) => g[1].type), [1, 1, 0]);
  assert.deepEqual(kq.map((x) => [x.ma_tin, x.ok]), [["1", true], ["2", false], ["3", true]]);
});
