"use strict";
// Vá làm tròn mã số lớn (> 2^53) của zca-js 2.1.2 — mã nhóm / mã người Zalo dài 18–19 chữ số, JSON.parse trần làm tròn thành
// 9000000000000000000. Hai chỗ zca-js còn dùng JSON.parse trần (cả hai bản dựng: ESM và CJS):
//   1. utils: giải mã khung websocket `encrypt === 0`;
//   2. listen: `control.content.data` của sự kiện nhóm khi là CHUỖI JSON (khung ngoài đã giải mã bằng JSONBig nhưng chuỗi lồng bên trong
// vẫn bị JSON.parse) — chỗ này không ảnh hưởng tin nhắn (tin đi đường khác), chỉ ảnh hưởng sự kiện nhóm (giám sát nhóm, B1).
// sidecar.js `require("zca-js")` → theo exports của zca-js là bản CJS (dist/cjs/index.cjs); trước chỉ vá bản ESM (utils.js) nên
// sidecar không được vá. Vá cả hai bản.
// Mô-đun này là LÕI dùng chung của ba nơi: scripts/patch-zca-bigint.js (vá, postinstall), tests/bigint-patch.test.js (đòi bản cài đã vá),
// sidecar.js (tự kiểm lúc gateway nối — `npm ci --ignore-scripts` bỏ qua postinstall nên quên vá là chuyện có thật). Hàm vá thuần (nguồn
// vào → nguồn ra) nên test chạy trên bản sao trong bộ nhớ, không đụng node_modules. Layout lạ → TỪ CHỐI vá mù (đổi bản zca-js phải thất
// bại to, không âm thầm quay lại làm tròn mã).
const fs = require("node:fs");
const path = require("node:path");

const FRAME_ENCRYPT_0 = {
  cho: /(if \(encryptType === 0\)\s*return )JSON\.parse\(rawData\)/,
  thay: "$1JSONBig.parse(rawData)",
  daVa: /if \(encryptType === 0\)\s*return JSONBig\.parse\(rawData\)/,
};
const GROUP_EVENT_DATA = {
  cho: /(const groupEventData = typeof control\.content\.data == "string"\s*\?\s*)JSON\.parse\(control\.content\.data\)/,
  thay: "$1JSONBig.parse(control.content.data)",
  daVa: /const groupEventData = typeof control\.content\.data == "string"\s*\?\s*JSONBig\.parse\(control\.content\.data\)/,
};

/** tep = đường tương đối so với dist (dấu /). khaiBao: chỉ dùng khi tệp chưa có tên JSONBig (các tệp listen). */
const PATCHES = [
  { tep: "utils.js", mo_ta: "ESM: khung encrypt=0", ...FRAME_ENCRYPT_0 },
  { tep: "cjs/utils.cjs", mo_ta: "CJS: khung encrypt=0", ...FRAME_ENCRYPT_0 },
  { tep: "apis/listen.js", mo_ta: "ESM: sự kiện nhóm (content.data chuỗi JSON)", ...GROUP_EVENT_DATA,
    khaiBao: { sau: /^import EventEmitter from "events";\r?\n/, them: 'import JSONBig from "json-bigint";' } },
  { tep: "cjs/apis/listen.cjs", mo_ta: "CJS: sự kiện nhóm (content.data chuỗi JSON)", ...GROUP_EVENT_DATA,
    khaiBao: { sau: /^'use strict';\r?\n/, them: "var JSONBig = require('json-bigint');" } },
];

/** Vá nguồn MỘT tệp. → { out, trang_thai: "da_va" | "vua_va" }. Không thấy mỏ neo → ném lỗi (không vá mù). */
function patchSource(relPath, source) {
  const v = PATCHES.find((x) => x.tep === relPath);
  if (!v) throw new Error(`patch-zca-bigint: không có quy tắc cho ${relPath}`);
  if (v.daVa.test(source)) return { out: source, trang_thai: "da_va" };
  if (!v.cho.test(source)) throw new Error(`patch-zca-bigint: ${relPath} (${v.mo_ta}) — không thấy mỏ neo, layout zca-js đã đổi; từ chối vá mù`);
  let out = source.replace(v.cho, v.thay);
  if (!/\bJSONBig\b/.test(source)) {   // tệp chưa có tên JSONBig → thêm khai báo ngay sau dòng mỏ neo
    if (!v.khaiBao || !v.khaiBao.sau.test(out)) throw new Error(`patch-zca-bigint: ${relPath} — không có chỗ khai báo JSONBig; từ chối vá mù`);
    const eol = source.includes("\r\n") ? "\r\n" : "\n";
    out = out.replace(v.khaiBao.sau, (anchor) => anchor + v.khaiBao.them + eol);
  }
  return { out, trang_thai: "vua_va" };
}

/** Vá mọi tệp trong thư mục dist (hai pha: tính hết rồi mới ghi — lỗi giữa chừng không để lại cây vá dở). → [{ tep, mo_ta, trang_thai }]. */
function applyToDist(dist, fsMod = fs) {
  const jobs = PATCHES.map((v) => {
    const file = path.join(dist, ...v.tep.split("/"));
    if (!fsMod.existsSync(file)) throw new Error(`patch-zca-bigint: không thấy ${file} — zca-js đổi bố cục, từ chối`);
    return { v, file, r: patchSource(v.tep, fsMod.readFileSync(file, "utf8")) };
  });
  for (const { file, r } of jobs) if (r.trang_thai === "vua_va") fsMod.writeFileSync(file, r.out, "utf8");
  return jobs.map(({ v, r }) => ({ tep: v.tep, mo_ta: v.mo_ta, trang_thai: r.trang_thai }));
}

/** Thư mục dist của bản zca-js mà `require("zca-js")` giải ra (cùng cách giải với sidecar.js). `resolve` = (tên) => đường dẫn tệp chính;
 *  legacyMain = tệp chính dự phòng khi resolve ném lỗi (sidecar.js: sidecar/zca-js/dist/index.js). Bản CJS: dist/cjs/index.cjs → dist. */
function loadedDist(resolve, legacyMain) {
  let main;
  try {
    main = resolve("zca-js");
  } catch (e) {
    if (!legacyMain) throw e;
    main = legacyMain;
  }
  const d = path.dirname(main);
  return path.basename(d) === "cjs" ? path.dirname(d) : d;
}

/** Chỉ ĐỌC: trạng thái vá của từng tệp đích trong dist. trang_thai: "da_va" | "chua_va" (có mỏ neo, chưa vá) | "la" (có tệp nhưng không thấy
 *  mỏ neo lẫn dấu đã vá — layout đổi) | "thieu" (không có tệp). */
function checkPatched(dist, fsMod = fs) {
  return PATCHES.map((v) => {
    const file = path.join(dist, ...v.tep.split("/"));
    if (!fsMod.existsSync(file)) return { tep: v.tep, trang_thai: "thieu" };
    try {
      return { tep: v.tep, trang_thai: patchSource(v.tep, fsMod.readFileSync(file, "utf8")).trang_thai === "da_va" ? "da_va" : "chua_va" };
    } catch (_) {
      return { tep: v.tep, trang_thai: "la" };
    }
  });
}

/** Câu cảnh báo (bắt đầu `giám sát:`) khi có tệp đích CHƯA VÁ / layout lạ trong dist; null khi mọi tệp đã vá hoặc không có tệp đích nào
 *  (không phải bố cục zca-js — không kiểm được thì không kêu). Sidecar phát một lần lúc gateway nối. */
function bigintWarning(dist, fsMod = fs) {
  const unpatched = checkPatched(dist, fsMod).filter((x) => x.trang_thai === "chua_va" || x.trang_thai === "la");
  if (!unpatched.length) return null;
  return `giám sát: zca-js chưa vá bigint (${unpatched.map((x) => x.tep).join(", ")}) — sự kiện nhóm có mã nhóm số lớn sẽ bị BỎ. `
    + "Chạy `node scripts/patch-zca-bigint.js` ở thư mục plugin (npm ci --ignore-scripts không tự chạy) rồi restart gateway.";
}

module.exports = { PATCHES, patchSource, applyToDist, loadedDist, checkPatched, bigintWarning };
