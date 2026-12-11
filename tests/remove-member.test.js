// Test lõi + script xoá thành viên (dọn thành viên nhóm Zalo: xoá TỪNG người, giãn cách, dừng ở lỗi đầu tiên; script không nhận danh sách từ bên gọi mà hỏi bộ kiểm).
// Chạy: node tests/remove-member.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { checkAndRemove, MAX_PER_RUN } = require("../scripts/remove-member-core.js");
const { fetchApproved } = require("../scripts/xoa_thanh_vien_mot_lan.js");
const { CAM, phamLenhGhi } = require("./lenh-ghi-zca.js");

const KHONG_CHO = { gapMs: 0 };

test("tên cũ scripts/xoa-thanh-vien-core.js chỉ là stub của remove-member-core.js: cùng một đối tượng, tên cũ còn dùng được", () => {
  const stub = path.join(__dirname, "..", "scripts", "xoa-thanh-vien-core.js");
  const legacy = require(stub);
  assert.equal(legacy, require("../scripts/remove-member-core.js"));
  assert.equal(legacy.kiemVaXoa, checkAndRemove);
  assert.equal(legacy.TRAN_MOI_LAN, MAX_PER_RUN);
  assert.equal(MAX_PER_RUN, 30);
  const src = fs.readFileSync(stub, "utf8");
  assert.ok(src.length < 800 && /module\.exports = require\("\.\/remove-member-core\.js"\)/.test(src), "stub chỉ một dòng require");
});

function loiZalo(code) {
  const e = new Error("zalo " + code);
  e.code = code;
  return e;
}

function apiGia({ creator = "chu", admins = [], loi = {} } = {}) {
  const goi = [];
  return {
    goi,
    getGroupInfo: async (ids) => ({ gridInfoMap: { [ids[0]]: { creatorId: creator, adminIds: admins } } }),
    removeUserFromGroup: async (uid, gid) => {
      goi.push({ uid, gid });
      if (loi[uid]) throw loiZalo(loi[uid]);
      return { errorMembers: [] };
    },
  };
}

test("tài khoản không phải trưởng / phó → không gọi xoá, mọi người lỗi khong_co_quyen", async () => {
  const api = apiGia({ admins: ["khac"] });
  const r = await checkAndRemove(api, { group_id: "G", uids: ["a", "b"] }, "toi", KHONG_CHO);
  assert.equal(api.goi.length, 0);
  assert.deepEqual(r.ket_qua.map((x) => [x.uid, x.ok, x.loi]), [["a", false, "khong_co_quyen"], ["b", false, "khong_co_quyen"]]);
});

test("trưởng / phó / chính mình / cam được giữ; còn lại xoá TỪNG người một", async () => {
  const api = apiGia({ creator: "chu", admins: ["toi", "pho2"] });
  const r = await checkAndRemove(api, { group_id: "G", uids: ["chu", "pho2", "toi", "bv", "x", "y"], cam: ["bv"] }, "toi", KHONG_CHO);
  assert.deepEqual(api.goi, [{ uid: "x", gid: "G" }, { uid: "y", gid: "G" }]);
  const m = Object.fromEntries(r.ket_qua.map((x) => [x.uid, x]));
  for (const u of ["chu", "pho2", "toi", "bv"]) assert.deepEqual([m[u].ok, m[u].loi], [false, "duoc_bao_ve"]);
  assert.deepEqual([m.x.ok, m.y.ok], [true, true]);
});

test("không còn trong nhóm (165) → ghi lại, làm tiếp người sau", async () => {
  const api = apiGia({ admins: ["toi"], loi: { x: 165 } });
  const r = await checkAndRemove(api, { group_id: "G", uids: ["x", "y"] }, "toi", KHONG_CHO);
  const m = Object.fromEntries(r.ket_qua.map((k) => [k.uid, k]));
  assert.deepEqual([m.x.ok, m.x.loi], [false, "khong_con_trong_nhom"]);
  assert.equal(m.y.ok, true);
  assert.equal(r.dung, false);
});

test("lỗi khác → dừng ngay, người còn lại chua_xoa_vi_dung, không gọi tiếp", async () => {
  const api = apiGia({ admins: ["toi"], loi: { y: 166 } });
  const r = await checkAndRemove(api, { group_id: "G", uids: ["x", "y", "z"] }, "toi", KHONG_CHO);
  assert.deepEqual(api.goi.map((g) => g.uid), ["x", "y"]);
  const m = Object.fromEntries(r.ket_qua.map((k) => [k.uid, k]));
  assert.equal(m.x.ok, true);
  assert.deepEqual([m.y.ok, m.y.loi], [false, "zalo_166"]);
  assert.deepEqual([m.z.ok, m.z.loi], [false, "chua_xoa_vi_dung"]);
  assert.equal(r.dung, true);
});

test("giãn cách giữa hai lần xoá", async () => {
  const api = apiGia({ admins: ["toi"] });
  const ngu = [];
  await checkAndRemove(api, { group_id: "G", uids: ["x", "y", "z"] }, "toi", { gapMs: 1500, sleep: async (ms) => ngu.push(ms) });
  assert.deepEqual(ngu, [1500, 1500]);
});

test("quá trần mỗi lần → ném, không gọi gì", async () => {
  const api = apiGia({ admins: ["toi"] });
  const uids = Array.from({ length: MAX_PER_RUN + 1 }, (_, i) => "u" + i);
  await assert.rejects(checkAndRemove(api, { group_id: "G", uids }, "toi", KHONG_CHO));
  assert.equal(api.goi.length, 0);
});

test("thiếu group_id / uids rỗng / selfId rỗng → ném", async () => {
  const api = apiGia({ admins: ["toi"] });
  await assert.rejects(checkAndRemove(api, { uids: ["x"] }, "toi", KHONG_CHO));
  await assert.rejects(checkAndRemove(api, { group_id: "G", uids: [] }, "toi", KHONG_CHO));
  await assert.rejects(checkAndRemove(api, { group_id: "G", uids: ["x"] }, "", KHONG_CHO));
  assert.equal(api.goi.length, 0);
});

// ---- script: danh sách xoá CHỈ lấy từ bộ kiểm (không nhận uid từ bên gọi) --------------------------------------------------------
test("fetchApproved: thiếu cấu hình bộ kiểm → tính năng tắt, không chạy gì", () => {
  const chay = () => { throw new Error("không được gọi"); };
  assert.throws(() => fetchApproved({ ma: "ab12" }, null, chay), /tắt/);
  assert.throws(() => fetchApproved({ ma: "ab12" }, { kiem: [] }, chay), /tắt/);
});

test("fetchApproved: mã phiếu sai dạng → từ chối", () => {
  const chay = () => { throw new Error("không được gọi"); };
  assert.throws(() => fetchApproved({ ma: "ab12; rm -rf /" }, { kiem: ["py", "k.py"] }, chay));
  assert.throws(() => fetchApproved({}, { kiem: ["py", "k.py"] }, chay));
});

test("fetchApproved: bộ kiểm từ chối → ném, kèm lý do", () => {
  const chay = () => ({ status: 3, stdout: "", stderr: "chưa xác nhận" });
  assert.throws(() => fetchApproved({ ma: "ab12" }, { kiem: ["py", "k.py"] }, chay), /chưa xác nhận/);
});

test("fetchApproved: dùng danh sách bộ kiểm trả, BỎ QUA uids / cam bên gọi đưa", () => {
  const goi = [];
  const chay = (cmd, args) => {
    goi.push([cmd, args]);
    return { status: 0, stdout: 'ghi chú\n{"group_id":"G","uids":["x"],"cam":["anh"]}\n', stderr: "" };
  };
  const r = fetchApproved({ ma: "ab12", group_id: "KHAC", uids: ["nan_nhan"], cam: [] }, { kiem: ["py", "-I", "k.py", "kiem-xoa"] }, chay);
  assert.deepEqual(r, { group_id: "G", uids: ["x"], cam: ["anh"] });
  assert.deepEqual(goi, [["py", ["-I", "k.py", "kiem-xoa", "--ma", "ab12"]]]);
});

// ---- chỉ một lệnh ghi, chỉ ở lõi ---------------------------------------------------------------------------------------------
function quetMa(goc) {
  const ra = {};
  const duyet = (d) => {
    for (const ten of fs.readdirSync(d)) {
      if (["node_modules", "tests", ".git", "docs", ".superpowers", "zca-js"].includes(ten)) continue;
      const p = path.join(d, ten);
      if (fs.statSync(p).isDirectory()) { duyet(p); continue; }
      if (!/\.(js|mjs|cjs|py)$/.test(ten)) continue;
      const pham = phamLenhGhi(fs.readFileSync(p, "utf8"));
      if (pham.length) ra[path.relative(goc, p).replace(/\\/g, "/")] = pham;
    }
  };
  duyet(goc);
  return ra;
}

// ("bổ sung tính năng thu hồi"): lệnh thu hồi tin của chính tài khoản được phép, CHỈ ở lõi thu hồi.
test("lệnh ghi chỉ có removeUserFromGroup (lõi xoá) + lệnh thu hồi (lõi thu hồi) — quét mọi .js/.mjs/.cjs/.py ngoài tests", () => {
  assert.ok(CAM.includes("removeUserFromGroup"));
  assert.deepEqual(quetMa(path.join(__dirname, "..")), {
    "scripts/remove-member-core.js": ["removeUserFromGroup"],
    "scripts/recall-core.js": ["undo"],
    "scripts/group-avatar-core.js": ["changeGroupAvatar"],   // đổi ảnh nhóm
  });
});
