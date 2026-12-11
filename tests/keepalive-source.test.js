"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(
  path.join(__dirname, "..", "sidecar", "sidecar.js"),
  "utf8",
);
const keepaliveStart = source.indexOf("function startKeepAlive()");
const keepaliveEnd = source.indexOf("function stopKeepAlive()", keepaliveStart);
assert.notEqual(keepaliveStart, -1);
assert.notEqual(keepaliveEnd, -1);
const keepalive = source.slice(keepaliveStart, keepaliveEnd);
assert.match(keepalive, /api\.fetchAccountInfo\(\)/);
assert.doesNotMatch(keepalive, /api\.keepAlive\(/);
console.log("keepalive API regression test passed");
