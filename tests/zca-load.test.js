// A fresh clone has zca-js only in node_modules (no sidecar/zca-js): the one-shot scripts must load it from there.
"use strict";
const assert = require("assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const SCRIPTS = path.join(__dirname, "..", "scripts");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "zca-load-"));
try {
  for (const d of ["sidecar", "scripts", "node_modules/zca-js"]) fs.mkdirSync(path.join(tmp, d), { recursive: true });
  fs.writeFileSync(path.join(tmp, "credentials.json"), "{}");
  fs.writeFileSync(path.join(tmp, "node_modules/zca-js/index.js"),
    "exports.Zalo = class { async login() { return { getOwnId: () => '1',\n" +
    "  getAllGroups: async () => ({ gridVerMap: { '1000000000000000001': '1' } }),\n" +
    "  getGroupInfo: async () => ({ gridInfoMap: { '1000000000000000001': { name: 'Demo', totalMember: 2, creatorId: '1' } } }) }; } };\n");
  const script = fs.readFileSync(path.join(SCRIPTS, "quet_nhom_mot_lan.js"), "utf8");
  fs.writeFileSync(path.join(tmp, "scripts/quet_nhom_mot_lan.js"), script);
  const cwd = path.join(tmp, "sidecar");
  for (const r of [spawnSync(process.execPath, ["../scripts/quet_nhom_mot_lan.js"], { cwd, encoding: "utf8" }),
                   spawnSync(process.execPath, ["-"], { cwd, encoding: "utf8", input: script })]) {
    assert.strictEqual(r.status, 0, r.stderr);
    const out = JSON.parse(r.stdout);
    assert.strictEqual(out[0].id, "1000000000000000001");
    assert.strictEqual(out[0].ten, "Demo");
  }
} finally {
  fs.rmSync(tmp, { recursive: true, force: true });
}
// every script that loads zca-js resolves it through node_modules first
for (const f of fs.readdirSync(SCRIPTS).filter((x) => x.endsWith(".js"))) {
  const s = fs.readFileSync(path.join(SCRIPTS, f), "utf8");
  if (/path\.join\([^)]*"zca-js"\)/.test(s)) assert.match(s, /require\.resolve\("zca-js", \{ paths: \[/, f);
}
console.log("zca-load: ok");
