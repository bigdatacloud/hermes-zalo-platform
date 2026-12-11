// thanh_vien_nhom.js — CHỈ ĐỌC: danh sách thành viên (uid + tên) của NHIỀU nhóm Zalo trong MỘT lần đăng nhập KHÔNG listener (như
// quet_nhom_mot_lan.js — không đá kết nối của gateway), in JSON một dòng. Không in credential, không gửi gì, không gọi lệnh ghi nào.
// Dùng: node <plugin>/scripts/thanh_vien_nhom.js <thư mục sidecar zalo-user> <group_id> [group_id…]
//   → {"<gid>": {"ten": …, "so": n, "thanh_vien": [{uid, ten}]} | {"loi": …}}
const path = require("path");
const fs = require("fs");
(async () => {
  const [, , sidecarDir, ...gids] = process.argv;
  if (!sidecarDir || gids.length === 0 || gids.some((g) => !/^\d{5,32}$/.test(g))) {
    console.error("Dùng: node thanh_vien_nhom.js <sidecar> <group_id>…");
    process.exit(2);
  }
  const { Zalo } = (() => { try { return require(require.resolve("zca-js", { paths: [sidecarDir] })); } catch (_) { return require(path.join(sidecarDir, "zca-js")); } })();
  const creds = JSON.parse(fs.readFileSync(path.join(sidecarDir, "..", "credentials.json"), "utf8"));
  const api = await new Zalo({ selfListen: false, logging: false }).login(creds);
  const out = {};
  for (const gid of gids) {
    try {
      const info = await api.getGroupInfo(gid);
      const groupInfo = (info.gridInfoMap || {})[gid];
      if (!groupInfo) { out[gid] = { loi: "khong_thay_nhom" }; continue; }
      const ids = (groupInfo.memVerList || []).map((x) => String(x).split("_")[0]);
      const members = [];
      for (let i = 0; i < ids.length; i += 50) {
        const r = await api.getUserInfo(ids.slice(i, i + 50));
        for (const [k, v] of Object.entries(r.changed_profiles || {})) members.push({ uid: k.split("_")[0], ten: v.displayName || v.zaloName || "" });
      }
      const seen = new Set(members.map((x) => x.uid));
      for (const id of ids) if (!seen.has(id)) members.push({ uid: id, ten: "" });   // không trả hồ sơ vẫn là thành viên
      out[gid] = { ten: groupInfo.name || "", so: ids.length, thanh_vien: members };
    } catch (e) {
      out[gid] = { loi: String((e && e.message) || e).slice(0, 200) };
    }
  }
  console.log(JSON.stringify(out));
  process.exit(0);
})().catch((e) => { console.error("ERR", (e && e.message) || e); process.exit(1); });
