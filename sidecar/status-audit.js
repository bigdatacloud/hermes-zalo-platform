"use strict";

const MAX_RECENT_OUTBOUND = 50;

function appendOutboundStatus(recent, details) {
  const entry = {
    sent_at: details.sent_at || new Date().toISOString(),
    direction: "outbound",
    chat_id: String(details.chat_id || ""),
    chat_type: String(details.chat_type || "user"),
    message_id: details.message_id == null ? null : String(details.message_id),
    kind: String(details.kind || "text"),
  };
  return [...(Array.isArray(recent) ? recent : []), entry].slice(-MAX_RECENT_OUTBOUND);
}

function mergeOutboundStatuses(persisted, current) {
  const merged = [];
  const seen = new Set();
  for (const entry of [...(Array.isArray(persisted) ? persisted : []), ...(Array.isArray(current) ? current : [])]) {
    if (!entry || typeof entry !== "object") continue;
    const messageId = entry.message_id == null ? "" : String(entry.message_id);
    const key = messageId
      ? `${String(entry.chat_id || "")}|${messageId}|${String(entry.kind || "")}`
      : JSON.stringify(entry);
    if (seen.has(key)) continue;
    seen.add(key);
    merged.push(entry);
  }
  // Cross-process writers can each hold a different 50-entry window. Preserve
  // recency by timestamp before truncating; concatenation order alone can put
  // an evicted stale entry after a just-sent receipt and eventually discard
  // the receipt during keepalive writes. V8's stable sort keeps insertion order
  // for legacy/test entries without a parseable ISO timestamp.
  merged.sort((a, b) => {
    const aTime = Date.parse(String(a.sent_at || ""));
    const bTime = Date.parse(String(b.sent_at || ""));
    return Number.isFinite(aTime) && Number.isFinite(bTime) ? aTime - bTime : 0;
  });
  return merged.slice(-MAX_RECENT_OUTBOUND);
}

// Nhịp "đang soạn tin" của app Zalo người dùng: khoảng cách giữa hai tín hiệu typing liên tiếp của CÙNG người
// trong CÙNG cuộc chat (≤ 30 giây = cùng một lượt gõ). Chỉ giữ số mili giây — khoá (loại:chat:người) chỉ nằm trong bộ nhớ.
const MAX_TYPING_IN = 300;
const TYPING_IN_GAP_MAX_MS = 30_000;

function recordTypingIn(state, key, atMs) {
  const s = state && typeof state === "object" ? state : { last: {}, intervals: [] };
  const prev = s.last[key];
  s.last[key] = atMs;
  if (typeof prev === "number" && atMs > prev && atMs - prev <= TYPING_IN_GAP_MAX_MS) {
    s.intervals = [...s.intervals, atMs - prev].slice(-MAX_TYPING_IN);
  }
  const keys = Object.keys(s.last);
  if (keys.length > 500) {
    for (const k of keys) if (atMs - s.last[k] > 300_000) delete s.last[k];
  }
  return s;
}

function summarizeTypingIn(intervals) {
  const xs = (Array.isArray(intervals) ? intervals : []).filter((x) => Number.isFinite(x)).sort((a, b) => a - b);
  const q = (p) => (xs.length ? xs[Math.min(xs.length - 1, Math.floor(p * xs.length))] : null);
  return { n: xs.length, p10_ms: q(0.1), p50_ms: q(0.5), p90_ms: q(0.9), min_ms: xs.length ? xs[0] : null };
}

module.exports = {
  appendOutboundStatus, mergeOutboundStatuses, MAX_RECENT_OUTBOUND, recordTypingIn, summarizeTypingIn, MAX_TYPING_IN,
};
