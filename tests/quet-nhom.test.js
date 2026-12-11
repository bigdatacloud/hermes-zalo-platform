// Giám sát nhóm: tóm tắt nhóm từ getGroupInfo (scripts/quet_nhom_mot_lan.js) — không đăng nhập, không mạng.
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const { summarizeGroups, memberSamples } = require(path.join(__dirname, "..", "scripts", "quet_nhom_mot_lan.js"));

test("summarizeGroups: phó nhóm, trưởng nhóm, số thành viên", () => {
  const map = { "111": { name: "Đội Mua", totalMember: 12, creatorId: "9", adminIds: ["5", "7"] },
                "222": { name: "Kho", totalMember: 2, creatorId: "5", adminIds: [] } };
  const r = summarizeGroups(map, "5");
  assert.deepEqual(r.find((x) => x.id === "111"), { id: "111", ten: "Đội Mua", so_thanh_vien: 12, nguoi_lap: "9", la_truong: false, la_pho: true, so_quan_tri: 2 });
  assert.equal(r.find((x) => x.id === "222").la_truong, true);
});

test("summarizeGroups: không biết mã của mình → không nhận nhầm là trưởng / phó", () => {
  const r = summarizeGroups({ "111": { name: "A", totalMember: 3, creatorId: "", adminIds: [""] } }, "");
  assert.equal(r[0].la_truong, false);
  assert.equal(r[0].la_pho, false);
});

test("memberSamples: mô tả độ dài và kiểu phần tử, giới hạn N nhóm", () => {
  const map = { "1": { totalMember: 3, memberIds: ["a", "b", "c"], memVerList: ["a_1", "b_1"], currentMems: [{ id: "a", dName: "A" }] },
                "2": { totalMember: 9 } };
  const r = memberSamples(map, 1);
  assert.equal(r.length, 1);
  assert.deepEqual(r[0].memberIds, { co: true, kieu: "array", do_dai: 3, mau: "string" });
  assert.deepEqual(r[0].currentMems.mau, ["dName", "id"]);
});
