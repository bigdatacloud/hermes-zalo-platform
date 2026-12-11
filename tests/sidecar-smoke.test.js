"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const request = JSON.stringify({ op: "ping", request_id: "test-ping-1" }) + "\n";
const result = spawnSync(
  process.execPath,
  [path.join(__dirname, "..", "sidecar", "sidecar.js")],
  { input: request, encoding: "utf8", timeout: 30000 },
);

assert.equal(result.error, undefined, result.error && result.error.message);
assert.equal(result.status, 0, result.stderr);
const lines = result.stdout.trim().split(/\r?\n/).filter(Boolean);
assert.equal(lines.length, 1, result.stdout);
const response = JSON.parse(lines[0]);
assert.equal(response.request_id, "test-ping-1");
assert.equal(response.ok, true);
assert.equal(response.connected, false);
console.log("sidecar smoke test passed");
