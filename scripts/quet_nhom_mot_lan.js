// quet_nhom_mot_lan.js — CHỈ ĐỌC: quét MỘT lần mọi nhóm Zalo tài khoản đang ở.
// In ra stdout một mảng JSON: [{id, ten, so_thanh_vien, nguoi_lap, la_truong, la_pho, so_quan_tri}]. Không in credential.
// Đăng nhập một lần KHÔNG listener (selfListen:false, không listener.start) nên không đá kết nối
// của gateway. Không gọi lệnh ghi nào của zca-js.
// docker exec -i -u 10000 -w <plugin>/sidecar hermes node - [--mau-thanh-vien N] < scripts/quet_nhom_mot_lan.js > nhom-quet.json
// --mau-thanh-vien N: thêm khoá "mau_thanh_vien" (N nhóm đầu) — độ dài và kiểu phần tử của memberIds / memVerList / currentMems so với
// totalMember, để chốt khoá danh sách thành viên dùng cho lệnh group_info_batch của sidecar.
"use strict";

function summarizeGroups(gridInfoMap, selfId) {
  const self = String(selfId || "");
  return Object.entries(gridInfoMap || {}).map(([id, g]) => {
    const admins = Array.isArray(g && g.adminIds) ? g.adminIds.map(String) : [];
    return {
      id: String(id),
      ten: String((g && (g.name || g.groupName)) || ""),
      so_thanh_vien: Number((g && g.totalMember) || 0),
      nguoi_lap: String((g && g.creatorId) || ""),
      la_truong: Boolean(self) && String((g && g.creatorId) || "") === self,
      la_pho: Boolean(self) && admins.includes(self),
      so_quan_tri: admins.length,
    };
  });
}

function describeList(v) {
  if (!Array.isArray(v)) return { co: v !== undefined && v !== null, kieu: typeof v, do_dai: null, mau: null };
  const p = v[0];
  return { co: true, kieu: "array", do_dai: v.length, mau: p === undefined ? null : (typeof p === "object" ? Object.keys(p).sort() : typeof p) };
}

function memberSamples(gridInfoMap, n) {
  return Object.entries(gridInfoMap || {}).slice(0, n).map(([id, g]) => ({
    id: String(id),
    so_thanh_vien: Number((g && g.totalMember) || 0),
    memberIds: describeList(g && g.memberIds),
    memVerList: describeList(g && g.memVerList),
    currentMems: describeList(g && g.currentMems),
  }));
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function main(argv) {
  const path = require("path");
  const fs = require("fs");
  const SC = process.cwd();
  const { Zalo } = (() => { try { return require(require.resolve("zca-js", { paths: [SC] })); } catch (_) { return require(path.join(SC, "zca-js")); } })();
  const i = argv.indexOf("--mau-thanh-vien");
  const sampleCount = i >= 0 ? Math.max(0, parseInt(argv[i + 1], 10) || 0) : 0;
  const creds = JSON.parse(fs.readFileSync(path.join(SC, "..", "credentials.json"), "utf8"));
  const api = await new Zalo({ selfListen: false, logging: false }).login(creds);
  const selfId = String(typeof api.getOwnId === "function" ? api.getOwnId() : "");
  const ids = Object.keys((await api.getAllGroups()).gridVerMap || {});
  const groups = [];
  const samples = [];
  for (let k = 0; k < ids.length; k += 20) {
    if (k) await sleep(1500);
    const map = (await api.getGroupInfo(ids.slice(k, k + 20))).gridInfoMap || {};
    groups.push(...summarizeGroups(map, selfId));
    if (samples.length < sampleCount) samples.push(...memberSamples(map, sampleCount - samples.length));
  }
  const out = sampleCount ? { nhom: groups, mau_thanh_vien: samples, so_ma_tu_getAllGroups: ids.length } : groups;
  process.stdout.write(JSON.stringify(out, null, 1) + "\n");
}

module.exports = { summarizeGroups, memberSamples };

if (process.argv[1] === "-" || require.main === module) {
  main(process.argv.slice(2)).then(() => process.exit(0)).catch((e) => {
    process.stderr.write("ERR " + String((e && e.message) || e) + "\n");
    process.exit(1);
  });
}
