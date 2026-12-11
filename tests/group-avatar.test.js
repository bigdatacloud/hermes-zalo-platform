"use strict";
// Lõi đổi ảnh đại diện nhóm: kiểm lệnh trước khi gọi Zalo (mã số, ảnh nằm dưới thư mục
// cho phép, đúng PNG / JPEG, nhóm chỉ giám sát không đụng, trần mỗi lượt); đổi TỪNG nhóm, giãn cách; một nhóm lỗi (vd không phải trưởng /
// phó) ghi lại rồi làm tiếp; lỗi không mang mã Zalo (mạng / phiên) thì dừng; "đổi thật" = ảnh nhóm đọc lại khác ảnh trước.
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const { checkJobs, changeAvatars, imageSize, MAX_PER_RUN } = require("../scripts/group-avatar-core.js");

const G1 = "8000000000000000331";
const G2 = "8000000000000000303";
const ROOT = path.resolve("/opt/data");
const png = (w, h) => {
  const b = Buffer.alloc(32);
  b[0] = 0x89; b.write("PNG", 1, "ascii");
  b.writeUInt32BE(w, 16); b.writeUInt32BE(h, 20);
  return b;
};
const files = { [path.resolve("/opt/data/a/1.png")]: png(1254, 1254), [path.resolve("/opt/data/a/2.png")]: png(800, 600) };
const deps = (extra = {}) => ({
  roots: [ROOT],
  isFile: (p) => Object.prototype.hasOwnProperty.call(files, p),
  monitorReason: () => null,
  ...extra,
});

test("imageSize đọc PNG / JPEG, file khác trả null", () => {
  assert.deepEqual(imageSize(png(1254, 1254)), { width: 1254, height: 1254 });
  const jpg = Buffer.from([0xff, 0xd8, 0xff, 0xc0, 0x00, 0x11, 0x08, 0x02, 0x58, 0x03, 0x20, ...Array(16).fill(0)]);
  assert.deepEqual(imageSize(jpg), { width: 800, height: 600 });
  assert.equal(imageSize(Buffer.from("GIF89a....")), null);
});

test("checkJobs: mã sai, ảnh ngoài thư mục cho phép, thiếu tệp, đuôi lạ, nhóm chỉ giám sát, trùng nhóm → từ chối, không gọi Zalo", () => {
  const { di, tuChoi } = checkJobs([
    { chat_id: G1, anh: "/opt/data/a/1.png" },
    { chat_id: "abc", anh: "/opt/data/a/1.png" },
    { chat_id: G2, anh: "/tmp/x.png" },
    { chat_id: "111", anh: "/opt/data/a/khong-co.png" },
    { chat_id: "222", anh: "/opt/data/a/1.gif" },
    { chat_id: "333", anh: "/opt/data/../etc/1.png" },
    { chat_id: G1, anh: "/opt/data/a/2.png" },
  ], deps());
  assert.deepEqual(di.map((x) => [x.chat_id, x.anh]), [[G1, path.resolve("/opt/data/a/1.png")]]);
  assert.deepEqual(tuChoi.map((x) => [x.chat_id, x.loi]), [
    ["abc", "ma_sai_dang"], [G2, "anh_ngoai_thu_muc_cho_phep"], ["111", "anh_khong_co"], ["222", "anh_khong_phai_png_jpg"],
    ["333", "anh_ngoai_thu_muc_cho_phep"], [G1, "trung_nhom"],
  ]);
  const giamSat = checkJobs([{ chat_id: G1, anh: "/opt/data/a/1.png" }], deps({ monitorReason: (id) => (id === G1 ? "chỉ giám sát" : null) }));
  assert.equal(giamSat.di.length, 0);
  assert.equal(giamSat.tuChoi[0].loi, "nhom_chi_giam_sat");
});

test("checkJobs: quá trần mỗi lượt → phần dư bị từ chối", () => {
  const list = Array.from({ length: MAX_PER_RUN + 2 }, (_, i) => ({ chat_id: String(1000 + i), anh: "/opt/data/a/1.png" }));
  const { di, tuChoi } = checkJobs(list, deps());
  assert.equal(di.length, MAX_PER_RUN);
  assert.deepEqual(tuChoi.map((x) => x.loi), ["qua_tran", "qua_tran"]);
});

function apiGia({ loi = {}, khongDoi = new Set() } = {}) {
  const goi = [];
  const avt = { [G1]: "https://avt/g1-cu.jpg", [G2]: "https://avt/g2-cu.jpg" };
  return {
    goi,
    getGroupInfo: async (ids) => {
      goi.push(["doc", ids[0]]);
      return { gridInfoMap: { [ids[0]]: { avt: avt[ids[0]] || null, fullAvt: avt[ids[0]] || null } } };
    },
    changeGroupAvatar: async (src, gid) => {
      goi.push(["doi", gid, src.metadata]);
      if (loi[gid]) throw loi[gid];
      if (!khongDoi.has(gid)) avt[gid] = `https://avt/${gid}-moi.jpg`;
      return {};
    },
  };
}
const readFile = (p) => files[p];
const job = (id, f) => ({ chat_id: id, anh: path.resolve(`/opt/data/a/${f}`) });

test("changeAvatars: đổi từng nhóm, truyền ảnh kèm kích thước (không cần imageMetadataGetter), đọc lại xác nhận đổi thật", async () => {
  const api = apiGia({ khongDoi: new Set([G2]) });
  const ngu = [];
  const r = await changeAvatars(api, [job(G1, "1.png"), job(G2, "2.png")], { gapMs: 5, sleep: async (ms) => ngu.push(ms), readFile });
  assert.deepEqual(r.ket_qua.map((x) => [x.chat_id, x.ok, x.doi_that]), [[G1, true, true], [G2, true, false]]);
  assert.equal(r.ket_qua[0].avt_sau, `https://avt/${G1}-moi.jpg`);
  assert.equal(r.dung, false);
  const doi = api.goi.filter((g) => g[0] === "doi");
  assert.deepEqual(doi.map((g) => [g[1], g[2].width, g[2].height]), [[G1, 1254, 1254], [G2, 800, 600]]);
  assert.ok(ngu.includes(5), "giãn cách giữa hai nhóm");
});

test("changeAvatars: lỗi Zalo có mã (không có quyền) ghi lại rồi làm tiếp; lỗi không mã (mạng / phiên) thì dừng", async () => {
  const quyen = Object.assign(new Error("Không có quyền"), { code: 166 });
  const r = await changeAvatars(apiGia({ loi: { [G1]: quyen } }), [job(G1, "1.png"), job(G2, "2.png")], { gapMs: 0, verifyDelayMs: 0, readFile });
  assert.deepEqual(r.ket_qua.map((x) => [x.chat_id, x.ok]), [[G1, false], [G2, true]]);
  assert.match(r.ket_qua[0].loi, /^zalo_166/);
  assert.equal(r.dung, false);

  const mang = new Error("socket hang up");
  const r2 = await changeAvatars(apiGia({ loi: { [G1]: mang } }), [job(G1, "1.png"), job(G2, "2.png")], { gapMs: 0, verifyDelayMs: 0, readFile });
  assert.deepEqual(r2.ket_qua.map((x) => [x.chat_id, x.ok, x.loi && x.loi.slice(0, 13)]), [[G1, false, "loi: socket h"], [G2, false, "chua_doi_vi_d"]]);
  assert.equal(r2.dung, true);
});
