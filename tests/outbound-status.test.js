"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { appendOutboundStatus, mergeOutboundStatuses } = require("../sidecar/status-audit");

const chatId = "8000000000000000317";
const messageId = "8228903429774";
let recent = appendOutboundStatus([], {
  sent_at: "2026-09-05T07:00:00.000Z",
  chat_id: chatId,
  chat_type: "group",
  message_id: messageId,
  kind: "text",
});
assert.deepStrictEqual(recent, [{
  sent_at: "2026-09-05T07:00:00.000Z",
  direction: "outbound",
  chat_id: chatId,
  chat_type: "group",
  message_id: messageId,
  kind: "text",
}]);

for (let i = 0; i < 55; i += 1) {
  recent = appendOutboundStatus(recent, {
    sent_at: `t-${i}`,
    chat_id: chatId,
    chat_type: "group",
    message_id: String(i),
    kind: "attachment",
  });
}
assert.strictEqual(recent.length, 50);
assert.strictEqual(recent[0].message_id, "5");
assert.strictEqual(recent[49].message_id, "54");
assert.strictEqual(recent[49].chat_id, chatId);

const merged = mergeOutboundStatuses(
  [{ sent_at: "old", direction: "outbound", chat_id: chatId, chat_type: "group", message_id: "persisted", kind: "text" }],
  [{ sent_at: "new", direction: "outbound", chat_id: chatId, chat_type: "group", message_id: "current", kind: "text" }],
);
assert.deepStrictEqual(merged.map((entry) => entry.message_id), ["persisted", "current"]);
assert.strictEqual(mergeOutboundStatuses(merged, merged).length, 2);

// A long-running gateway can hold a full stale in-memory window while a
// standalone sender persists a newer receipt. The merge must keep the newest
// record at the tail instead of appending an evicted old record after it.
const staleWindow = Array.from({ length: 50 }, (_, index) => ({
  sent_at: `2026-09-05T10:00:${String(index).padStart(2, "0")}.000Z`,
  direction: "outbound",
  chat_id: chatId,
  chat_type: "group",
  message_id: `stale-${index}`,
  kind: "text",
}));
const newest = {
  sent_at: "2026-09-05T10:01:00.000Z",
  direction: "outbound",
  chat_id: chatId,
  chat_type: "group",
  message_id: "newest-standalone",
  kind: "attachment",
};
const raceMerged = mergeOutboundStatuses(
  [...staleWindow.slice(1), newest],
  staleWindow,
);
assert.strictEqual(raceMerged.length, 50);
assert.strictEqual(raceMerged.at(-1).message_id, "newest-standalone");
assert(raceMerged.some((entry) => entry.message_id === "newest-standalone"));

const sidecarSource = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
assert(sidecarSource.includes("recent_outbound: recentOutboundStatuses"));
assert(sidecarSource.includes("mergeOutboundStatuses(persisted.recent_outbound"));
assert(sidecarSource.includes('STATUS_PATH + ".tmp." + process.pid'));
assert(sidecarSource.includes("function acquireStatusLock"));
assert(sidecarSource.includes("function releaseStatusLock"));
assert(sidecarSource.indexOf("acquireStatusLock()") < sidecarSource.indexOf("fs.readFileSync(STATUS_PATH"));
assert(sidecarSource.includes("fs.chownSync(tmp, existingStat.uid, existingStat.gid)"));
assert(sidecarSource.includes('recordOutboundStatus(req, msgId, "text")'));
assert(sidecarSource.includes('recordOutboundStatus(req, msgId, "attachment")'));
console.log("outbound status audit tests passed");
