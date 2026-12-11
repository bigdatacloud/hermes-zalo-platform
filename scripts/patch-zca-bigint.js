"use strict";
// Vá làm tròn mã số lớn (> 2^53) của zca-js 2.1.2 (xem lõi + lý do ở sidecar/zca-bigint.js). Chạy: node scripts/patch-zca-bigint.js
// (postinstall; idempotent). `npm ci --ignore-scripts` KHÔNG chạy postinstall → chạy tay lệnh này sau khi cài, rồi restart gateway.
// Layout zca-js lạ → từ chối vá mù, thoát mã khác 0.
const path = require("node:path");
const zb = require("../sidecar/zca-bigint.js");

const DIST = path.join(__dirname, "..", "node_modules", "zca-js", "dist");

module.exports = { ...zb, DIST };

if (require.main === module) {
  for (const x of zb.applyToDist(DIST)) console.log(`zca-js bigint patch: ${x.tep} (${x.mo_ta}) — ${x.trang_thai === "vua_va" ? "applied" : "already applied"}`);
}
