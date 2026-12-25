#!/usr/bin/env node
/**
 * zca-js sidecar for the Hermes zalo-user platform plugin.
 *
 * Inbound normalization ported from OpenClaw zalouser @2026.8.1
 * (normalizeZaloInboundMessage + session-state + ingress semantics):
 *  - robust content normalization (string / attachment title+desc+href / JSON fallback)
 *  - timestamp unit detection (seconds vs ms thresholds)
 *  - mention extraction with pos/len spans -> wasExplicitlyMentioned
 *  - implicit mention: reply-quote targeting the bot account itself
 *  - group name resolved from message data fields (no getGroupInfo round-trip)
 *  - msgId dedupe (ingress-style), auth-failure (401/403) surfacing
 *
 * Line protocol: one JSON object per line on stdin -> one JSON per line on stdout.
 *   {"op":"connect"}                    -> {"ok":true,"self":{...}} | {"ok":false,"error":...}
 *   {"op":"connect","listen":false}     -> login only, NO receive listener (one-shot sends: a second
 *                                         listener on the same account kicks the gateway's listener)
 *   MỘT listener / tài khoản: chỉ {"role":"gateway"} mở listener; tiến trình khác chỉ khi listen:true VÀ
 *   gateway không sống. Không listener + gửi file không phải ảnh -> chuyển phiếu qua outbox của gateway (wantListener /
 *   forwardViaOutbox). Mỗi lần mở listener ghi 1 dòng vào listener-starts.log (pid, tiến trình cha, role).
 *   {"op":"login_qr"}                   -> QR events then {"ok":true,...}
 *   {"op":"send","thread_id":..,"type":"user"|"group","message":".."}
 *                                       -> {"ok":true,"msg_id":..} | {"ok":false,"error":..,"auth_failure":bool}
 *   {"op":"get_group_info","thread_id":..} -> {"ok":true,"info":{...}}
 *   {"op":"ping"}                       -> {"ok":true,"connected":bool}
 *   {"op":"change_group_avatar","thread_id":..,"path":"<PNG/JPEG dưới ZALO_USER_ALLOWED_UPLOAD_DIRS>"}
 *                                       -> {"ok":true,"doi_that":bool,"avt_truoc":..,"avt_sau":..} | {"ok":false,"error":..}
 *                                         (gateway nhận qua phiếu outbox {"op":"change_group_avatar","chat_id":..,"media":[ảnh]})
 * Push events:
 *   {"event":"message","message":{...}}  normalized inbound
 *   {"event":"closed","code":..,"reason":..} / {"event":"error","error":..}
 *   {"event":"auth_failure","error":..}  — session kicked/expired; adapter must stop retrying
 *   {"event":"login_failed","error":..}  — cookie / credential login failed while reconnecting; sidecar keeps retrying slowly
 */

const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const readline = require("readline");

function requireSidecarModule(name, legacyPath) {
  try {
    return require(name);
  } catch (error) {
    if (!legacyPath) throw error;
    return require(legacyPath);
  }
}

const { Zalo, ThreadType, Reactions } = requireSidecarModule(
  "zca-js",
  path.join(__dirname, "zca-js", "dist", "index.js"),
);
const { markdownToZalo } = require("./markdown-to-zalo.js");
const { appendOutboundStatus, mergeOutboundStatuses, recordTypingIn, summarizeTypingIn } = require("./status-audit.js");
// Giám sát nhóm: hàm thuần ở group-monitor.js (tên cũ giam-sat.js là stub); sidecar chỉ nối dây (tệp đính kèm, sự kiện nhóm, cổng chặn, bốn lệnh ĐỌC).
const { attachmentFromContent, groupEvent, effectiveFromFile, monitorBlockReason, checkIds, groupIds, groupsFromInfo, memberProfiles,
  pendingMembers, MISSING_CONFIG_PREFIX } = require("./group-monitor.js");
const { loadedDist, bigintWarning } = require("./zca-bigint.js");
// Sổ gửi đi: thiếu tệp (bản cài cũ / test chép thiếu) = không ghi sổ, mọi đường khác chạy như trước.
let soGuiDi = null;
try { soGuiDi = require("./so-gui-di.js"); } catch (_) { soGuiDi = null; }

// JSON big-number safety: Zalo IDs (group/user/msg) exceed 2^53 — plain
// JSON.parse/stringify corrupts them via float64 rounding (e.g. group
// 9007199254740993 -> ...992). json-bigint keeps them as strings on parse
// and emits raw literals on stringify (no quotes), preserving exact IDs.
const JSONbig = requireSidecarModule(
  "json-bigint",
  path.join(__dirname, "zca-js", "node_modules", "json-bigint"),
);
const JSONbigParse = JSONbig({ storeAsString: true, alwaysParseAsBig: false, protoAction: "preserve" });

const CRED_PATH = process.env.ZALO_USER_CRED_PATH || path.join(__dirname, "..", "credentials.json");
const QR_PATH = process.env.ZALO_USER_QR_PATH || path.join(__dirname, "..", "qr.png");
const STATUS_PATH = process.env.ZALO_USER_STATUS_PATH || path.join(__dirname, "..", "status.json");
const STATUS_LOCK_PATH = STATUS_PATH + ".lock";
// MỘT listener / tài khoản: hàng đợi gửi của gateway (adapter ghi .gateway-alive mỗi 3 giây) + sổ vết mở listener.
const SEND_OUTBOX_DIR = process.env.ZALO_USER_SEND_OUTBOX || (process.env.CHAT_BRIDGE_DATA_ROOT || "/opt/data").replace(/\/+$/, "") + "/outbox/zalo-send";
const LISTENER_LOG_PATH = process.env.ZALO_USER_LISTENER_LOG || path.join(__dirname, "..", "listener-starts.log");
let sidecarRole = "";
const STATUS_LOCK_STALE_MS = 10_000;
const STATUS_LOCK_SLEEP = new Int32Array(new SharedArrayBuffer(4));

// ---- ingress-style constants (ported) ------------------------------------
const ZALO_TIMESTAMP_MS_THRESHOLD = 1e12; // above = already milliseconds
const MAX_SAFE_ZALO_TIMESTAMP_SECONDS = 1e10;
const DEDUPE_MAX = 4096;
// Một tin đến phát ra stdout thành MỘT dòng JSON; adapter đọc dòng có trần (dòng quá dài làm chết
// vòng đọc của adapter trong khi tiến trình vẫn "sống"). Chữ và chữ trích dẫn cắt ở đây.
const INBOUND_TEXT_MAX = 20_000;
const KEEPALIVE_INTERVAL_MS = Math.max(
  30_000,
  Number(process.env.ZALO_USER_KEEPALIVE_INTERVAL_MS || 60_000),
);
const INFO_CACHE_TTL_MS = Math.max(
  1_000,
  Number(process.env.ZALO_USER_INFO_CACHE_TTL_MS || 600_000),
);
const INFO_MIN_INTERVAL_MS = Math.max(
  0,
  Number(process.env.ZALO_USER_INFO_MIN_INTERVAL_MS || 1_500),
);
// Hạn gửi FILE: zca-js chờ websocket `file_done` không có hạn -> lệnh treo vô thời hạn. Dưới hạn phía Python (180s).
const ATTACH_TIMEOUT_MS = Math.max(
  10_000,
  Number(process.env.ZALO_USER_ATTACH_TIMEOUT_MS || 120_000),
);
// Hạn từng lệnh tải HTTP của file: zca-js gọi fetch tải file KHÔNG có signal — máy chủ file Zalo im giữa
// chừng thì treo mãi, hết ATTACH_TIMEOUT_MS chỉ còn "outcome unknown". Hết hạn ở chặng này = CHƯA GỬI GÌ → sendFileWithRetry thử lại một lần.
// Hai lần tải phải nằm trong hạn chờ cả lệnh: UPLOAD_HTTP_TIMEOUT_MS * 2 < ATTACH_TIMEOUT_MS. 0 = tắt.
const UPLOAD_HTTP_TIMEOUT_MS = Math.min(
  Math.max(0, Number(process.env.ZALO_USER_UPLOAD_HTTP_TIMEOUT_MS ?? 45_000)),
  Math.floor(ATTACH_TIMEOUT_MS / 2) - 5_000,
);

// Date.now TĂNG NGẶT: zca-js lấy clientId tin = Date.now() (ms) ở nhiều chặng (dựng tin chữ; SAU khi tải file xong).
// Từ khi adapter gửi song song, hai lệnh dựng tin cùng 1 ms sẽ trùng clientId. Trả max(giờ thật, lần trước + 1): mọi lần gọi trong
// tiến trình khác nhau; chỉ lệch giờ thật khi gọi > 1 lần/ms (lệch = số lần dồn), giờ thật đuổi kịp ngay. Sidecar tạm của
// `hermes send` là tiến trình khác — trùng giữa hai tiến trình vẫn có thể (như trước).
function installUniqueNow() {
  if (Date.now.__uniqueNow) return;
  const real = Date.now.bind(Date);
  let last = 0;
  const uniqueNow = () => {
    const t = real();
    last = t > last ? t : last + 1;
    return last;
  };
  uniqueNow.__uniqueNow = true;
  Date.now = uniqueNow;
}
installUniqueNow();
// Tự nối lại: trước đây hỏng 5 lần (5+10+15+20+25 giây) là phát auth_failure "exhausted" — mất mạng
// hơn ~75 giây thành mất hẳn tới khi có người restart, log còn báo "cần quét QR" dù cookie vẫn tốt. Nay lỗi KHÔNG phải xác thực thì
// thử lại mãi, khoảng chờ tăng dần tới trần; chỉ lỗi xác thực thật (401/403, đá 3000/3003) mới dừng.
const RECONNECT_MAX_DELAY_MS = Math.max(5_000, Number(process.env.ZALO_USER_RECONNECT_MAX_DELAY_MS || 60_000));
// Lỗi ĐĂNG NHẬP khi nối lại (cookie hết hạn / bị thu hồi, không còn tệp đăng nhập): zca-js chỉ ném "Đăng nhập thất bại", không kèm mã
// của máy chủ. Thử mỗi phút vô ích, và trước đây chỉ thành cảnh báo — trạng thái nền tảng vẫn "connected" trong khi không nhận tin nào.
// Nay báo login_failed MỘT lần mỗi đợt hỏng (adapter ghi trạng thái hỏng đăng nhập), rồi thử lại THƯA — vẫn thử, để thông tin đăng nhập
// mới (quét QR ở tiến trình khác, ghi vào đúng tệp) được nhận ở lần thử sau mà không phải khởi động lại.
const LOGIN_RETRY_MS = Math.max(30_000, Number(process.env.ZALO_USER_LOGIN_RETRY_MS || 120_000));
let loginFailReported = false;
const DEFAULT_UPLOAD_ROOT = path.resolve(__dirname, "..", "..", "..");
const ALLOWED_UPLOAD_ROOTS = String(
  process.env.ZALO_USER_ALLOWED_UPLOAD_DIRS || DEFAULT_UPLOAD_ROOT,
)
  .split(path.delimiter)
  .map((entry) => path.resolve(entry.trim()))
  .filter(Boolean);

let api = null;
let listener = null;
let connecting = false;
let ownUin = "";
let listenerOnline = false;
let lastMessageStatus = null;
let recentMessageStatuses = [];
let lastOutboundStatus = null;
let recentOutboundStatuses = [];
let keepAliveTimer = null;
let keepAliveInFlight = false;
let lastKeepAliveAt = null;
// Đo đạc — chỉ tiến trình giữ listener ghi vào status.json (khối "observability"):
// ping/pong tầng websocket (chỉ đo, chưa cắt) · tin cũ Zalo trả sau khi nối (chỉ đếm) · tin ngược thứ tự
// · lỗi giới hạn tốc độ · dòng stdout lớn nhất
const WS_PROBE_MS = Math.max(5_000, Number(process.env.ZALO_USER_WS_PROBE_MS || 60_000));
let wsProbe = null;
let oldMessagesProbe = {};
const orderState = { last: new Map(), inversions: 0, last_example: null };
const rateLimit = { count: 0, last_at: null, last_error: null };
const sendErrors = { count: 0, by_code: {}, last_at: null, last_error: null, last_code: null };   // MỌI lỗi gửi (mã + chữ)
let maxEmitBytes = 0;
// nhịp "đang soạn tin" app Zalo người dùng gửi tới (chỉ khoảng cách ms; tests/typing-in.test.js)
let typingIn = null;
let reconnectTimer = null;
let reconnectAttempts = 0;
let reconnecting = false;
let shuttingDown = false;
let infoQueue = Promise.resolve();
let infoLastCallAt = 0;
let infoBackoffUntil = 0;
let infoBackoffMs = 0;
const infoCache = new Map();
const seenMsgIds = new Set();
// LẤY BÙ TIN: Zalo không tự giao lại tin đến trong lúc mất kết nối. Con trỏ = tin MỚI NHẤT đã thấy (nhóm / cá nhân), ghi file — sống qua restart; sau mỗi lần nối hỏi Zalo tin cũ TỪ con
// trỏ, phát lại tin SAU con trỏ với cờ recovered (adapter chặn trùng theo log chat). tests/recover.test.js
const OLDMSG_CURSOR_PATH = process.env.ZALO_USER_OLDMSG_CURSOR || path.join(__dirname, "..", "old-msg-cursor.json");
const RECOVER_MAX_PAGES = Math.max(0, Number(process.env.ZALO_USER_RECOVER_MAX_PAGES || 10));
const RECOVER_MAX_AGE_MS = Math.max(0, Number(process.env.ZALO_USER_RECOVER_MAX_AGE_MS || 6 * 3600_000));
const OLD_PAGE_SIZE = 50;   // requestOldMessages nhóm trả 50 tin / trang
let oldCursor = {};
let cursorTimer = null;
// LISTENER ĐIẾC ÂM THẦM: websocket vẫn sống (không lỡ pong, keepalive HTTP chạy, status.json báo listener_online) mà Zalo không
// đẩy tin nào. Tầng vận chuyển không có tín hiệu → hỏi Zalo tin SAU con trỏ theo nhịp (cùng đường lấy bù).
const DEAF_POLL_MS = Math.max(0, Number(process.env.ZALO_USER_DEAF_POLL_MS || 120_000));   // 0 = tắt
const DEAF_CFG = {
  minMissed: 2,              // một lần hỏi thấy ≥ 2 tin listener không nhận (không phải của mình, quá graceMs) → điếc
  graceMs: 30_000,           // tin trẻ hơn có thể còn trên đường đẩy — phát bù nhưng không tính là lỡ
  noReplyMs: 30_000,         // hỏi mà 30 giây không có trả lời …
  noReplyMax: 2,             // … 2 lần liền → websocket chết
  cooldownMs: 15 * 60_000,   // nối lại vì điếc tối đa 1 lần / 15 phút; trong lúc nghỉ tin vẫn được lấy bù theo nhịp hỏi
  // Giãn cách giữa hai lần hỏi (nhóm / cá nhân) trong một nhịp. Mặc định 0: giãn ra không cải thiện tỷ lệ Zalo trả lời. Đổi thứ tự
  // hỏi + state.ab giữ lại để đo.
  staggerMs: 0,
};
// (đo bằng u18-ping): Zalo trả lời lần hỏi tin cũ < 5 giây sau ping zca-js , 30–90 giây sau ping , 90–150 giây
// ; nhịp 120 giây lệch pha ping 180 giây → mỗi 360 giây một lần rơi vùng chết → "điếc" oan. "ping" = hỏi ngay sau ping (bộ đếm giờ
// DEAF_POLL_MS chỉ là dự phòng khi ping ngừng > 1,5 chu kỳ ping); "timer" = hành vi cũ.
const DEAF_ANCHOR = {
  mode: (process.env.ZALO_USER_DEAF_POLL_ANCHOR || "ping").toLowerCase() === "timer" ? "timer" : "ping",
  pingCmd: Math.max(0, Number(process.env.ZALO_USER_PING_CMD || 2)),   // cmd khung ping của zca-js (listen.ts: cmd 2)
  afterPingMs: Math.max(0, Number(process.env.ZALO_USER_DEAF_POLL_AFTER_PING_MS || 2000)),
  minGapMs: Math.max(0, Number(process.env.ZALO_USER_DEAF_POLL_MIN_GAP_MS || 100_000)),
};
let deafPoll = null;
let deafTimer = null;
let pingAnchor = null;
const API_WAIT_MS = 20_000;   // lệnh gửi chờ đăng nhập lại tối đa 20 giây (adapter chờ sidecar 60 giây)
const STATUS_SOON_MS = 1000;  // I-2
let statusTimer = null;
const oldReq = { group: null, user: null };
const oldFrames = newOldFrameStats();   // CHỈ ĐO: khung 510 / 511 nghe trước zca-js

function acquireStatusLock(timeoutMs = 3_000) {
  const deadline = Date.now() + timeoutMs;
  while (true) {
    try {
      fs.mkdirSync(STATUS_LOCK_PATH);
      fs.writeFileSync(path.join(STATUS_LOCK_PATH, "owner"), String(process.pid), { mode: 0o600 });
      return;
    } catch (error) {
      if (!error || error.code !== "EEXIST") throw error;
      try {
        const ageMs = Date.now() - fs.statSync(STATUS_LOCK_PATH).mtimeMs;
        if (ageMs > STATUS_LOCK_STALE_MS) {
          fs.rmSync(STATUS_LOCK_PATH, { recursive: true, force: true });
          continue;
        }
      } catch (statError) {
        if (statError && statError.code === "ENOENT") continue;
      }
      if (Date.now() >= deadline) throw new Error("timed out acquiring Zalo status lock");
      Atomics.wait(STATUS_LOCK_SLEEP, 0, 0, 10);
    }
  }
}

function releaseStatusLock() {
  fs.rmSync(STATUS_LOCK_PATH, { recursive: true, force: true });
}

function writeStatus(extra = {}) {
  let lockHeld = false;
  try {
    fs.mkdirSync(path.dirname(STATUS_PATH), { recursive: true });
    acquireStatusLock();
    lockHeld = true;
    let existingStat = null;
    try { existingStat = fs.statSync(STATUS_PATH); } catch (_) { /* first write */ }
    let persisted = {};
    try { persisted = JSON.parse(fs.readFileSync(STATUS_PATH, "utf8")); } catch (_) { /* first write */ }
    recentOutboundStatuses = mergeOutboundStatuses(persisted.recent_outbound, recentOutboundStatuses);
    lastOutboundStatus = recentOutboundStatuses[recentOutboundStatuses.length - 1]
      || persisted.last_outbound
      || null;
    // tiến trình KHÔNG giữ listener (hermes send / script) giữ nguyên số listener gateway đã ghi
    const lf = statusListenerFields(Boolean(listener), { listener_online: listenerOnline, last_keepalive_at: lastKeepAliveAt,
      last_message: lastMessageStatus, recent_messages: recentMessageStatuses }, persisted);
    const status = {
      api_connected: Boolean(api),
      listener_online: lf.listener_online,
      own_uin: ownUin,
      updated_at: new Date().toISOString(),
      last_keepalive_at: lf.last_keepalive_at,
      last_message: lf.last_message,
      recent_messages: lf.recent_messages,
      observability: listener
        ? { ws_probe: wsProbe ? wsProbe.state : null, old_messages: oldMessagesProbe, order_inversions: orderState.inversions,
            order_last_example: orderState.last_example, rate_limit: rateLimit, max_emit_bytes: maxEmitBytes,
            deaf_poll: deafPoll ? deafPoll.state : null, deaf_anchor: pingAnchor ? { mode: DEAF_ANCHOR.mode, ...pingAnchor.state } : null,
            old_frames: oldFrames,
            send_errors: sendErrors, send_gate: sendGate.state }
        : (persisted.observability || null),
      last_outbound: lastOutboundStatus,
      recent_outbound: recentOutboundStatuses,
      // chỉ sidecar gateway (giữ listener) có số; tiến trình gửi riêng (hermes send) giữ nguyên số đã ghi
      typing_in: typingIn && typingIn.intervals.length
        ? { intervals_ms: typingIn.intervals, ...summarizeTypingIn(typingIn.intervals) }
        : (persisted.typing_in || null),
      ...extra,
    };
    const tmp = STATUS_PATH + ".tmp." + process.pid;
    fs.writeFileSync(tmp, JSON.stringify(status, null, 2), { mode: 0o600 });
    // ``hermes send`` may run as root while the supervised gateway runs as
    // uid 10000. Preserve ownership across atomic rename so the gateway can
    // still read and merge the standalone receipt instead of treating EACCES
    // as an empty status file and overwriting it.
    if (existingStat) {
      const currentUid = typeof process.getuid === "function" ? process.getuid() : existingStat.uid;
      const currentGid = typeof process.getgid === "function" ? process.getgid() : existingStat.gid;
      if (currentUid !== existingStat.uid || currentGid !== existingStat.gid) {
        fs.chownSync(tmp, existingStat.uid, existingStat.gid);
      }
      fs.chmodSync(tmp, existingStat.mode & 0o777);
    }
    fs.renameSync(tmp, STATUS_PATH);
  } catch (error) {
    // Status is diagnostic-only, so delivery must continue, but silent failure
    // makes authoritative receipt verification impossible. Keep the detail in
    // process stderr (gateway/admin logs), never in the user-facing response.
    const detail = String((error && error.message) || error || "unknown error").slice(0, 300);
    try { process.stderr.write(`[zalo-user] status write failed: ${detail}\n`); } catch (_) {}
  }
  finally {
    if (lockHeld) {
      try { releaseStatusLock(); } catch (_) { /* next write removes a stale lock */ }
    }
  }
}

/** trường listener cho status.json — tiến trình giữ listener ghi số của mình; tiến trình khác giữ số đã lưu. */
function statusListenerFields(own, mine, persisted) {
  if (own) return mine;
  const p = persisted || {};
  const pick = (k) => (Object.prototype.hasOwnProperty.call(p, k) ? p[k] : mine[k]);
  return { listener_online: pick("listener_online"), last_keepalive_at: pick("last_keepalive_at"),
    last_message: pick("last_message"), recent_messages: pick("recent_messages") };
}

/** log xoay theo cỡ (giữ một bản .1). */
function rotateIfLarge(file, maxBytes) {
  try {
    if (fs.statSync(file).size >= maxBytes) fs.renameSync(file, file + ".1");
  } catch (_) { /* chưa có file */ }
}

/** CHỈ ĐO: ping tầng websocket mỗi everyMs, ghi pong + RTT; ping trước chưa có pong thì đếm lỡ liên tiếp (onMiss). KHÔNG đóng
 *  kết nối — bật cắt khi số đo thật cho thấy Zalo trả pong ổn định (tránh nối lại liên tục, tự sinh khoảng hở ). */
function makeWsProbe(ws, everyMs, onUpdate, onMiss) {
  const st = { pings_sent: 0, pongs_seen: 0, last_ping_at: null, last_pong_at: null, rtt_ms: null, max_rtt_ms: null,
    missed_in_row: 0, max_missed_in_row: 0 };
  let sentAt = 0;
  let waiting = false;
  const onPong = () => {
    const now = Date.now();
    st.pongs_seen += 1;
    st.last_pong_at = new Date(now).toISOString();
    if (sentAt) {
      st.rtt_ms = now - sentAt;
      st.max_rtt_ms = Math.max(st.max_rtt_ms || 0, st.rtt_ms);
    }
    waiting = false;
    st.missed_in_row = 0;
    if (onUpdate) { try { onUpdate(st); } catch (_) { /* đo không được làm hỏng kết nối */ } }
  };
  try { ws.on("pong", onPong); } catch (_) { return { state: st, stop() {} }; }
  const timer = setInterval(() => {
    try {
      if (ws.readyState !== 1) return;
      if (waiting) {
        st.missed_in_row += 1;
        st.max_missed_in_row = Math.max(st.max_missed_in_row, st.missed_in_row);
        if (onMiss) onMiss(st);
      }
      sentAt = Date.now();
      waiting = true;
      st.pings_sent += 1;
      st.last_ping_at = new Date(sentAt).toISOString();
      ws.ping();
    } catch (_) { /* socket đang đóng */ }
  }, everyMs);
  if (timer.unref) timer.unref();
  return {
    state: st,
    stop() {
      clearInterval(timer);
      try { (ws.off || ws.removeListener).call(ws, "pong", onPong); } catch (_) { /* bỏ qua */ }
    },
  };
}

/** CHỈ ĐẾM: tóm tắt tin cũ Zalo trả về sau khi nối (đã chuẩn hoá) — không phát thành tin. */
function summarizeOldMessages(list, seen) {
  const ids = [];
  const chats = new Set();
  let count = 0;
  let seenCount = 0;
  let newest = null;
  let oldest = null;
  for (const m of Array.isArray(list) ? list : []) {
    if (!m) continue;
    count += 1;
    if (m.chat_id) chats.add(String(m.chat_id));
    const t = Number(m.ts);
    if (Number.isFinite(t)) {
      newest = newest == null ? t : Math.max(newest, t);
      oldest = oldest == null ? t : Math.min(oldest, t);
    }
    if (m.message_id) {
      ids.push(String(m.message_id));
      if (seen && seen.has(String(m.message_id))) seenCount += 1;
    }
  }
  return { count, seen_in_sidecar: seenCount, newest_ts: newest, oldest_ts: oldest, chats: chats.size, ids };
}

/** con trỏ = tin mới nhất đã thấy theo loại (group / user); tin cũ hơn không lùi con trỏ. */
function noteCursor(cur, norm) {
  if (!norm || !norm.message_id) return false;
  const t = Number(norm.ts);
  if (!Number.isFinite(t)) return false;
  const kind = norm.chat_type === "group" ? "group" : "user";
  const c = cur[kind];
  if (c && Number(c.ts) >= t) return false;
  cur[kind] = { id: String(norm.message_id), ts: t };
  return true;
}

function loadCursor(file) {
  try {
    const v = JSON.parse(fs.readFileSync(file, "utf8"));
    return v && typeof v === "object" && !Array.isArray(v) ? v : {};
  } catch (_) {
    return {};
  }
}

// ghi đè thẳng (writeFileSync) cắt file về 0 trước khi ghi — đĩa đầy giữa chừng = credentials.json rỗng → phải
// quét QR lại. File tạm cùng thư mục → rename; hỏng thì file cũ nguyên vẹn, dọn file tạm.
function writeFileAtomic(file, data, mode) {
  const tmp = file + ".tmp." + process.pid;
  try {
    fs.writeFileSync(tmp, data, { mode });
    fs.renameSync(tmp, file);
  } catch (e) {
    try { fs.unlinkSync(tmp); } catch (_) { /* chưa tạo được */ }
    throw e;
  }
}

function saveCursorFile(file, cur) {
  const tmp = file + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(cur));
  fs.renameSync(tmp, file);
}

/** Ghi con trỏ chậm 1 giây (gộp nhiều tin); chỉ tiến trình giữ listener. */
function saveCursorSoon() {
  if (!listener || cursorTimer) return;
  cursorTimer = setTimeout(() => {
    cursorTimer = null;
    try { saveCursorFile(OLDMSG_CURSOR_PATH, oldCursor); } catch (e) { emit({ event: "warning", error: "lưu con trỏ tin cũ: " + String((e && e.message) || e) }); }
  }, 1000);
  if (cursorTimer.unref) cursorTimer.unref();
}

/** tin bù = SAU con trỏ, chưa thấy, chưa quá maxAgeMs; xếp theo giờ. Không có con trỏ → không phát gì. */
function pickRecovered(list, from, seen, nowMs, maxAgeMs) {
  if (!from || !Number.isFinite(Number(from.ts))) return [];
  return (Array.isArray(list) ? list : [])
    .filter((m) => m && m.message_id && Number(m.ts) > Number(from.ts) && !(seen && seen.has(String(m.message_id)))
      && nowMs - Number(m.ts) <= maxAgeMs)
    .sort((a, b) => Number(a.ts) - Number(b.ts));
}

/** trang đầy + tin mới nhất của trang tiến lên (qua con trỏ / trang trước) → hỏi tiếp từ đó; còn lại dừng (không lặp vô hạn). */
function nextOldPage(list, req, pageSize, maxPages) {
  if (!req || !req.from || req.pages >= maxPages || !Array.isArray(list) || list.length < pageSize) return null;
  let newest = null;
  for (const m of list) {
    if (m && m.message_id && Number.isFinite(Number(m.ts)) && (!newest || Number(m.ts) > Number(newest.ts))) newest = m;
  }
  const sinceTs = req.prevNewest == null ? Number(req.from.ts) : Number(req.prevNewest);
  if (!newest || Number(newest.ts) <= sinceTs) return null;
  return { id: String(newest.message_id), ts: Number(newest.ts) };
}

/** Nhãn của trang VỪA tới (lấy TRƯỚC khi lật trang): page = số trang đã hỏi, from_ts = mốc lastId của lần hỏi này. Đọc
 *  SAU khi đã tăng trang thì nhãn lệch một trang. */
function probePage(req) {
  if (!req) return { page: null, from_ts: null };
  return { page: req.pages, from_ts: req.prevNewest == null ? (req.from ? req.from.ts : null) : req.prevNewest };
}

/** số tin "lỡ" của một lần hỏi theo nhịp — tin bù KHÔNG phải của mình và đã quá graceMs (tin trẻ hơn có thể còn đang đẩy). */
function countMissed(recovered, nowMs, graceMs) {
  return (Array.isArray(recovered) ? recovered : []).filter((m) => m && !m.is_self && nowMs - Number(m.ts) >= graceMs).length;
}

/** có nối lại vì listener điếc không. cooldown=true: đủ bằng chứng nhưng vừa nối lại < cooldownMs (chỉ lấy bù, tránh vòng). */
function deafVerdict(st, missed, noReply, nowMs, cfg) {
  let reason = null;
  if (missed >= cfg.minMissed) reason = `missed=${missed}`;
  else if (noReply >= cfg.noReplyMax) reason = `no_reply=${noReply}`;
  if (!reason) return { deaf: false, reason: null, cooldown: false };
  if (st.lastDeafAt && nowMs - st.lastDeafAt < cfg.cooldownMs) return { deaf: false, reason, cooldown: true };
  return { deaf: true, reason, cooldown: false };
}

/** CHỈ ĐO: khung websocket trả lời "tin cũ" (cmd 510 cá nhân / 511 nhóm), đếm TRƯỚC zca-js. zca-js chỉ phát old_messages khi
 *  subCmd = 1 và giải mã + đọc được msgs / groupMsgs; khung khác bị bỏ im (subCmd khác) hoặc ném lỗi. So sent ↔ frames ↔ decoded:
 *  frames < sent = Zalo không trả lời; frames > decoded = thư viện nuốt. Không ghi nội dung khung (chỉ cmd, subCmd, mã lỗi, tên khoá). */
function newOldFrameStats() {
  return { sent: { group: 0, user: 0 }, frames: { group: 0, user: 0 }, decoded: { group: 0, user: 0 },
    unsolicited: { group: 0, user: 0 }, late: { group: 0, user: 0 }, max_latency_ms: { group: null, user: null },
    by_sub: {}, error_codes: {}, outer_keys: {}, last_sent_ms: { group: null, user: null }, last_frame_ms: { group: null, user: null },
    in_cmds: {}, out_cmds: {}, ping_interval_ms: null,
    // sổ sự kiện, 400 dòng gần nhất: ["s", loại, ms] lần hỏi · ["f", loại, ms, subCmd] khung trả lời · ["o", cmd, subCmd, ms] khung ứng
    // dụng gửi đi (trừ 510/511) · ["i", cmd, subCmd, ms] khung điều khiển nhận về (cmd < 100) · ["n", ms] nối · ["c", ms] cipher_key
    events: [] };
}

function noteOldEvent(st, ev) {
  if (!Array.isArray(st.events)) st.events = [];
  st.events.push(ev);
  if (st.events.length > 400) st.events.splice(0, st.events.length - 400);
}

/** u18-ping: lần bỏ khóa theo pha chu kỳ 360 giây mà mọi bộ đếm giờ của sidecar chia hết 120 giây → ghi đồng hồ
 *  thật của websocket. Khung ứng dụng gửi đi (ping cmd 2 của zca-js đặt từ cipher_key theo ping_interval Zalo cấp, mọi lệnh khác) — 510/511
 *  đã là "s" nên chỉ đếm. Chỉ cmd, subCmd, giờ; không nội dung. */
function noteWireOut(st, payload, nowMs) {
  if (!payload || typeof payload !== "object" || !Number.isInteger(payload.cmd)) return;
  const sub = Number.isInteger(payload.subCmd) ? payload.subCmd : null;
  const k = `${payload.cmd}/${sub}`;
  st.out_cmds[k] = (st.out_cmds[k] || 0) + 1;
  if (payload.cmd !== 510 && payload.cmd !== 511) noteOldEvent(st, ["o", payload.cmd, sub, nowMs]);
}

/** Khung nhận về: bảng đếm mọi cmd/subCmd (khám phá); khung điều khiển (cmd < 100, vd trả lời ping) thêm vào sổ kèm giờ. */
function noteWireIn(st, buf, nowMs) {
  if (!buf || buf.length < 4) return null;
  const cmd = buf.readUInt16LE(1);
  const sub = buf[3];
  st.in_cmds[`${cmd}/${sub}`] = (st.in_cmds[`${cmd}/${sub}`] || 0) + 1;
  if (cmd < 100) noteOldEvent(st, ["i", cmd, sub, nowMs]);
  return { cmd, sub };
}

function noteConnEvent(st, tag, nowMs) {
  noteOldEvent(st, [tag, nowMs]);
}

/** Bọc listener.sendWs MỘT lần (ping của zca-js gọi this.sendWs → đi qua bản bọc). Đo hỏng không bao giờ chặn gửi. */
function wrapSendWs(lis, st, now, onOut) {
  if (!lis || typeof lis.sendWs !== "function" || lis.sendWs.__u18) return;
  const original = lis.sendWs;
  const wrapped = function (payload, ...rest) {
    try { noteWireOut(st, payload, now()); } catch (_) { /* đo không được làm hỏng gửi */ }
    const r = original.call(this, payload, ...rest);
    try { if (onOut && payload && Number.isInteger(payload.cmd)) onOut(payload.cmd); } catch (_) { /* người nghe hỏng không chặn gửi */ }
    return r;
  };
  wrapped.__u18 = true;
  lis.sendWs = wrapped;
}

/** ping_interval Zalo cấp lúc đăng nhập (settings.features.socket.ping_interval), chỉ đọc. */
function readPingInterval(lis) {
  try {
    const v = lis.ctx.settings.features.socket.ping_interval;
    return Number.isFinite(v) ? v : null;
  } catch (_) {
    return null;
  }
}

function noteOldSent(st, kind, nowMs) {
  st.sent[kind] += 1;
  st.last_sent_ms[kind] = nowMs;
  noteOldEvent(st, ["s", kind, nowMs]);
}

function noteOldFrame(st, buf, nowMs, lateMs) {
  if (!buf || buf.length < 4) return null;
  const cmd = buf.readUInt16LE(1);
  if (cmd !== 510 && cmd !== 511) return null;
  const sub = buf[3];
  const kind = cmd === 511 ? "group" : "user";
  st.frames[kind] += 1;
  st.by_sub[`${cmd}/${sub}`] = (st.by_sub[`${cmd}/${sub}`] || 0) + 1;
  let outer = null;
  try { outer = JSON.parse(buf.subarray(4).toString("utf8")); } catch (_) { outer = null; }
  const isObj = Boolean(outer) && typeof outer === "object" && !Array.isArray(outer);
  const code = !isObj ? "parse" : (Object.prototype.hasOwnProperty.call(outer, "error_code") ? String(outer.error_code) : "none");
  st.error_codes[`${cmd}:${code}`] = (st.error_codes[`${cmd}:${code}`] || 0) + 1;
  if (isObj) st.outer_keys[String(cmd)] = Object.keys(outer).sort().join(",").slice(0, 200);
  const sentAt = st.last_sent_ms[kind];
  if (sentAt == null) {
    st.unsolicited[kind] += 1;
  } else {
    const lat = nowMs - sentAt;
    st.max_latency_ms[kind] = Math.max(st.max_latency_ms[kind] || 0, lat);
    if (lat > lateMs) st.late[kind] += 1;
  }
  st.last_frame_ms[kind] = nowMs;
  noteOldEvent(st, ["f", kind, nowMs, sub]);
  return { kind, cmd, sub, code };
}

function isOddOldFrame(r) {
  return Boolean(r) && (r.sub !== 1 || (r.code !== "0" && r.code !== "none"));
}

/** Mọi lần hỏi tin cũ đi qua đây để U-18 đếm sent (I-1 sau khi nối, lật trang, L-10 theo nhịp). */
function askOld(type, id) {
  noteOldSent(oldFrames, type === ThreadType.Group ? "group" : "user", Date.now());
  listener.requestOldMessages(type, id);
}

/** gắn bộ đếm khung vào websocket MỚI (mỗi lần nối, kể cả zca tự nối lại). Đo không được làm hỏng kết nối. */
function attachOldFrameTap(ws) {
  if (!ws || ws.__oldFrameTap || typeof ws.on !== "function") return;
  ws.__oldFrameTap = true;
  ws.on("message", (data) => {
    try {
      noteWireIn(oldFrames, Buffer.isBuffer(data) ? data : null, Date.now());   // u18-ping
      const r = noteOldFrame(oldFrames, Buffer.isBuffer(data) ? data : null, Date.now(), DEAF_CFG.noReplyMs);
      if (isOddOldFrame(r)) {
        emit({ event: "warning", error: `khung tin cũ lạ (U-18): cmd=${r.cmd} subCmd=${r.sub} error_code=${r.code} — zca-js không phát old_messages` });
      }
    } catch (_) { /* đo không được làm hỏng kết nối */ }
  });
}

/** nhịp hỏi tin sau con trỏ. tick() hỏi mỗi loại có con trỏ (không chen vào lần lấy bù đang lật trang); answered() phán điếc
 *  từ tin bù của lần hỏi theo nhịp; hết noReplyMs mà chưa có trả lời thì đếm không-trả-lời. deps: request(kind, cursor) → req,
 *  current(kind), busy(kind), cursor(kind), ready(), now(), later(fn, ms), warn(msg), deaf(kind, reason). */
function makeDeafPoll(deps, cfg) {
  // noReplyTicks: số NHỊP liền mà MỌI lần hỏi đều không có trả lời (websocket chết). Zalo đôi khi bỏ không trả
  // lời lần hỏi NHÓM trong khi lần hỏi CÁ NHÂN cùng nhịp vẫn trả lời → một loại im chỉ đếm (partialNoReply), không tính.
  const st = { lastDeafAt: 0, noReplyTicks: 0, partialNoReply: 0, polls: 0, missed: 0, reconnects: 0, last: null, ticks: 0, ab: {} };
  function judge(kind, missed, noReply) {
    const v = deafVerdict(st, missed, noReply, deps.now(), cfg);
    if (v.deaf) {
      st.lastDeafAt = deps.now();
      st.reconnects += 1;
      st.noReplyTicks = 0;
      st.last = { at: new Date(deps.now()).toISOString(), kind, reason: v.reason };
      deps.deaf(kind, v.reason);
    } else if (v.cooldown) {
      deps.warn(`listener điếc (${kind} ${v.reason}) nhưng vừa nối lại < ${Math.round(cfg.cooldownMs / 60_000)} phút — chỉ lấy bù, chưa nối lại`);
    }
    return v;
  }
  return {
    state: st,
    tick() {
      if (!deps.ready()) return 0;
      st.ticks += 1;
      // đổi thứ tự mỗi nhịp + đếm trả lời theo "loại@vị trí" (solo = một loại) ở state.ab — A/B 24 nhịp cho thấy
      // Zalo bỏ lần gửi TRƯỚC khi hai lần cách ~3 ms ⇒ lần thứ hai đi sau cfg.staggerMs; giữ bộ đếm để đo bản sửa (mong cả hai ~100 %)
      const kinds = (st.ticks % 2 === 0 ? ["user", "group"] : ["group", "user"]).filter((kind) => {
        const c = deps.cursor(kind);
        return Boolean(c && c.id && !deps.busy(kind));   // không con trỏ: hỏi không mốc trả trang cũ ~26 giờ — vô ích
      });
      if (!kinds.length) return 0;
      const sent = [];
      const ask = (kind, i) => {
        const c = deps.cursor(kind);
        if (!c || !c.id) return;
        const req = deps.request(kind, c);
        if (!req) return;
        req.abKey = `${kind}@${kinds.length === 1 ? "solo" : i}`;
        sent.push([kind, req]);
        st.polls += 1;
      };
      ask(kinds[0], 0);
      const stagger = kinds.length > 1 ? cfg.staggerMs || 0 : 0;
      if (kinds.length > 1) {
        deps.later(() => { if (deps.ready() && !deps.busy(kinds[1])) ask(kinds[1], 1); }, stagger);
      }
      deps.later(() => {
        if (!deps.ready()) return;
        const live = sent.filter(([kind, req]) => deps.current(kind) === req);   // lần hỏi bị thay (lấy bù sau khi nối) → bỏ
        if (!live.length) return;
        for (const [, req] of live) {
          const ab = st.ab[req.abKey] || (st.ab[req.abKey] = { sent: 0, answered: 0 });
          ab.sent += 1;
          if (req.answered) ab.answered += 1;
        }
        const silent = live.filter(([, req]) => !req.answered);
        if (silent.length < live.length) {   // có loại trả lời → websocket sống; loại im chỉ đếm
          st.partialNoReply += silent.length;
          st.noReplyTicks = 0;
          return;
        }
        st.noReplyTicks += 1;
        const v = judge(silent[0][0], 0, st.noReplyTicks);
        if (!v.reason) deps.warn(`hỏi tin cũ không có trả lời sau ${Math.round(cfg.noReplyMs / 1000)} giây (${silent.map(([k]) => k).join(" + ")}, nhịp ${st.noReplyTicks})`);
      }, stagger + cfg.noReplyMs);
      return kinds.length;
    },
    answered(kind, req, recovered) {
      if (!req || !req.poll) return null;
      const missed = countMissed(recovered, deps.now(), cfg.graceMs);
      st.missed += missed;
      // một chuỗi lật trang chỉ phán MỘT lần (trang sau của cùng lần hỏi không cảnh báo / nối lại lặp)
      if (req.judged) return { missed, deaf: false, reason: null, cooldown: false };
      const v = judge(kind, missed, 0);
      if (v.reason) req.judged = true;
      return { missed, ...v };
    },
  };
}

/** một bộ nhịp hỏi cho cả tiến trình (sống qua các lần tự nối lại — thời gian nghỉ không bị đặt lại). */
function ensureDeafPoll() {
  if (deafPoll) return deafPoll;
  deafPoll = makeDeafPoll({
    request(kind, c) {
      const req = { pages: 1, from: { ...c }, prevNewest: null, poll: true, answered: false, sentAt: Date.now() };
      oldReq[kind] = req;
      try {
        askOld(kind === "group" ? ThreadType.Group : ThreadType.User, c.id);
      } catch (e) {
        emit({ event: "warning", error: "requestOldMessages (L-10): " + String((e && e.message) || e) });
      }
      return req;
    },
    current: (kind) => oldReq[kind],
    busy: (kind) => Boolean(oldReq[kind] && !oldReq[kind].done && Date.now() - (oldReq[kind].sentAt || 0) < 60_000),
    cursor: (kind) => oldCursor[kind],
    ready: () => Boolean(listener && listenerOnline && !reconnecting && !shuttingDown && sidecarRole === "gateway"
      && typeof listener.requestOldMessages === "function"),
    now: () => Date.now(),
    later: (fn, ms) => { const t = setTimeout(fn, ms); if (t.unref) t.unref(); },
    warn: (msg) => emit({ event: "warning", error: msg }),
    deaf: (kind, reason) => {
      emit({ event: "listener_deaf", thread_type: kind, reason });
      // đường nối lại sẵn có (lệnh gửi đang dở đã được giữ): dừng listener, đăng nhập lại, nối → cipher_key → I-1 lấy bù
      scheduleAutoReconnect("deaf", reason);
    },
  }, DEAF_CFG);
  return deafPoll;
}

/** neo nhịp hỏi L-10 vào ping của zca-js. onPing(): hỏi sau cfg.afterPingMs (bỏ nếu lần hỏi trước < cfg.minGapMs). onTimer():
 *  bộ đếm giờ dự phòng — chỉ hỏi khi ping im > deps.fallbackMs() (hoặc chưa có ping). deps: now(), later(fn, ms), tick(), fallbackMs(). */
function makePingAnchor(deps, cfg) {
  const st = { pings: 0, anchored: 0, fallback: 0, skipped: 0, lastPingAt: 0, lastTickAt: 0, pending: false, since: null };
  function fire(src) {
    st.lastTickAt = deps.now();
    if (src === "ping") st.anchored += 1; else st.fallback += 1;
    deps.tick();
  }
  return {
    state: st,
    onPing() {
      st.pings += 1;
      st.lastPingAt = deps.now();
      if (st.pending) return;
      if (st.lastTickAt && deps.now() - st.lastTickAt < cfg.minGapMs) { st.skipped += 1; return; }
      st.pending = true;
      deps.later(() => { st.pending = false; fire("ping"); }, cfg.afterPingMs);
    },
    // Mốc nối (listener vừa kết nối): ping của kết nối cũ không tính; chưa có ping MỚI thì chờ tới 1,5 chu kỳ — nhịp 120 giây hỏi
    // trước ping đầu (180 giây) rơi vùng chết, cả hai im (1 WARNING + noReplyTicks 1 mỗi lần nối).
    onStart() {
      st.since = deps.now();
    },
    onTimer() {
      const n = deps.now();
      if (st.pending) return;
      const sinceTs = Math.max(st.lastPingAt || 0, st.since ?? 0);
      if ((st.lastPingAt || st.since != null) && n - sinceTs < deps.fallbackMs()) return;   // ping còn chạy / vừa nối: ping dẫn nhịp
      fire("timer");   // không ping (chưa có / đã ngừng): đúng nhịp cũ DEAF_POLL_MS — minGap chỉ chặn ping hỏi chồng lên lần hỏi vừa xong
    },
  };
}

function ensurePingAnchor() {
  if (pingAnchor) return pingAnchor;
  pingAnchor = makePingAnchor({
    now: () => Date.now(),
    later: (fn, ms) => { const t = setTimeout(fn, ms); if (t.unref) t.unref(); },
    tick: () => {
      try { ensureDeafPoll().tick(); } catch (e) { emit({ event: "warning", error: "nhịp hỏi L-10: " + String((e && e.message) || e) }); }
    },
    fallbackMs: () => 1.5 * (oldFrames.ping_interval_ms || 180_000),
  }, DEAF_ANCHOR);
  return pingAnchor;
}

function onWireOut(cmd) {
  if (DEAF_ANCHOR.mode === "ping" && DEAF_POLL_MS && sidecarRole === "gateway" && cmd === DEAF_ANCHOR.pingCmd) ensurePingAnchor().onPing();
}

function startDeafPoll() {
  stopDeafPoll();
  if (!DEAF_POLL_MS || sidecarRole !== "gateway") return;
  if (DEAF_ANCHOR.mode === "ping") ensurePingAnchor().onStart();   // lần hỏi đầu sau khi nối chờ ping đầu tiên
  deafTimer = setInterval(() => {
    if (DEAF_ANCHOR.mode === "ping") { ensurePingAnchor().onTimer(); return; }
    try { ensureDeafPoll().tick(); } catch (e) { emit({ event: "warning", error: "nhịp hỏi L-10: " + String((e && e.message) || e) }); }
  }, DEAF_POLL_MS);
  if (deafTimer.unref) deafTimer.unref();
}

function stopDeafPoll() {
  if (!deafTimer) return;
  clearInterval(deafTimer);
  deafTimer = null;
}

/** tin trong MỘT chat tới ngược thứ tự thời gian (giải mã song song) — đếm, giữ một ví dụ; bộ nhớ ≤ 2000 chat. */
function trackOrder(state, chatId, ts) {
  const t = Number(ts);
  if (!chatId || !Number.isFinite(t)) return false;
  const prev = state.last.get(chatId);
  state.last.delete(chatId);
  state.last.set(chatId, prev == null ? t : Math.max(prev, t));
  while (state.last.size > 2000) state.last.delete(state.last.keys().next().value);
  if (prev != null && t < prev) {
    state.inversions += 1;
    state.last_example = { chat_id: chatId, ts: t, prev_ts: prev };
    return true;
  }
  return false;
}

/** đếm lỗi giới hạn tốc độ của Zalo (biết ngưỡng thật trước khi làm token bucket ). */
function noteRateLimit(state, error) {
  if (!isRateLimitError(error)) return false;
  state.count += 1;
  state.last_at = new Date().toISOString();
  state.last_error = String((error && error.message) || error || "").slice(0, 160);
  return true;
}

// Tệp luật chốt chặn nhóm: cạnh plugin, cùng chỗ group-guard.log; ZALO_GROUP_GUARD_FILE để đổi.
const GROUP_GUARD_FILE = process.env.ZALO_GROUP_GUARD_FILE || path.join(__dirname, "..", "group-guard.json");
// ZALO_GROUP_GUARD_REQUIRED=1: bên triển khai đã khai chốt chặn → thiếu tệp KHÔNG được tắt chốt chặn lặng lẽ.
const GROUP_GUARD_REQUIRED = /^(1|true|yes|on)$/i.test(String(process.env.ZALO_GROUP_GUARD_REQUIRED || "").trim());
let guardErrorReported = null;
function guardRules() {
  const cfg = guardFromFile(GROUP_GUARD_FILE, fs, GROUP_GUARD_REQUIRED);
  if (cfg.loi && cfg.loi !== guardErrorReported) emit({ event: "warning", error: `GROUP GUARD: ${cfg.loi}` });
  guardErrorReported = cfg.loi;
  return cfg;
}

// ==== GROUP GUARD (chặn nội dung / tệp không được phép vào từng nhóm). MỌI đường gửi (gateway, hermes send, script của
// agent) đều đi qua sidecar.js -> chốt ở đây, KHÔNG dựa vào lời dặn trong prompt. Trả chuỗi lý do nếu chặn, null nếu cho qua.
// lõi KHÔNG còn ID / tên nhóm — bảng nhóm + luật tên tệp nằm ở tệp cấu hình group-guard.json cạnh plugin
// (bên triển khai tạo). Không có tệp = không chặn gì; tệp hỏng = chặn MỌI tệp vào nhóm
// (thà chặn nhầm còn hơn lọt). Đọc lại khi tệp đổi (so mtime + cỡ) — đổi luật không cần khởi động lại.
// Test: tests/group-guard.test.js
const EMPTY_GUARD = Object.freeze({ nhom: {}, docQuyen: [], loi: null, hong: false });

/** Dịch nội dung group-guard.json thành luật đã biên dịch; ném lỗi nếu sai lược đồ / regex hỏng. */
function loadGuard(text) {
  const j = JSON.parse(String(text));
  if (!j || typeof j !== "object" || j.phien_ban !== 1) throw new Error("group-guard: phien_ban phải là 1");
  const re = (s, where) => {
    if (typeof s !== "string" || !s) throw new Error(`group-guard: ${where} phải là chuỗi regex`);
    return new RegExp(s, "i");
  };
  const groups = {};
  for (const [tid, g] of Object.entries(j.nhom || {})) {
    if (!/^-?[0-9]{1,30}$/.test(tid)) throw new Error(`group-guard: mã nhóm '${tid}' không hợp lệ`);
    if (!g || typeof g.ten !== "string" || !Array.isArray(g.tep)) throw new Error(`group-guard: nhom.${tid} cần ten + tep[]`);
    groups[tid] = {
      ten: g.ten,
      tep: g.tep.map((s, i) => re(s, `nhom.${tid}.tep[${i}]`)),
      cam: g.cam_noi_dung ? re(g.cam_noi_dung, `nhom.${tid}.cam_noi_dung`) : null,
      lyDoCam: String(g.ly_do_cam || "không nhận nội dung này"),
    };
  }
  const exclusiveRules = (j.tep_doc_quyen || []).map((d, i) => ({
    mau: re(d && d.mau, `tep_doc_quyen[${i}].mau`), lyDo: String((d && d.ly_do) || "tệp này chỉ được gửi vào nhóm được phép"),
  }));
  return { nhom: groups, docQuyen: exclusiveRules, loi: null, hong: false };
}

let guardLoaded = null;   // { file, mtimeMs, size, cfg }
/** Luật hiện hành từ tệp (đọc lại khi tệp đổi). Đọc lại hỏng → giữ bản tốt trước đó; chưa có bản tốt → hong.
 *  required (ZALO_GROUP_GUARD_REQUIRED): thiếu tệp = giữ luật tốt đã nạp, chưa có thì hong — không bao giờ "không chặn gì". */
function guardFromFile(file, fsMod, required = false) {
  let st;
  try {
    st = fsMod.statSync(file);
  } catch (e) {
    if (e && e.code === "ENOENT" && required) {
      const kept = guardLoaded && guardLoaded.file === file && !guardLoaded.cfg.hong && Object.keys(guardLoaded.cfg.nhom).length
        ? guardLoaded.cfg : null;
      const cfg = kept ? { ...kept, loi: `thiếu tệp bắt buộc ${file} — giữ luật đã nạp, chép lại tệp ngay` }
        : { ...EMPTY_GUARD, hong: true, loi: `thiếu tệp bắt buộc ${file} — chặn mọi tệp gửi vào nhóm` };
      guardLoaded = { file, mtimeMs: -1, size: -1, cfg };
      return cfg;
    }
    const cfg = e && e.code === "ENOENT" ? { ...EMPTY_GUARD, loi: `không có tệp ${file} — không chặn nhóm nào` }
      : { ...EMPTY_GUARD, hong: true, loi: `không đọc được ${file}: ${e && e.message}` };
    guardLoaded = { file, mtimeMs: -1, size: -1, cfg };
    return cfg;
  }
  if (guardLoaded && guardLoaded.file === file && guardLoaded.mtimeMs === st.mtimeMs && guardLoaded.size === st.size) return guardLoaded.cfg;
  let cfg;
  try {
    cfg = loadGuard(fsMod.readFileSync(file, "utf8"));
  } catch (e) {
    const previous = guardLoaded && guardLoaded.file === file && !guardLoaded.cfg.hong && guardLoaded.mtimeMs !== -1 ? guardLoaded.cfg : null;
    cfg = previous ? { ...previous, loi: `${file} vừa sửa bị hỏng (${e.message}) — giữ luật trước` }
      : { ...EMPTY_GUARD, hong: true, loi: `${file} hỏng (${e.message}) — chặn mọi tệp gửi vào nhóm` };
  }
  guardLoaded = { file, mtimeMs: st.mtimeMs, size: st.size, cfg };
  return cfg;
}

function groupGuard(req, paths, text, cfg) {
  cfg = cfg || EMPTY_GUARD;
  const tid = String(req.thread_id), t = String(text || "").toLowerCase();
  const baseName = (p) => String(p).split("/").pop().replace(/---[0-9a-f-]{8,}(?=\.[a-z0-9]+$)/i, "");
  const isGroupThread = String(req.type || "").toLowerCase() === "group";
  const g = cfg.nhom[tid];   // nhóm được bảo vệ: kiểm BẤT KỂ req.type khai gì
  if (!g) {
    if (cfg.hong && paths.length && isGroupThread) return `BLOCKED_BY_GROUP_GUARD: cấu hình chốt chặn hỏng — không gửi tệp vào nhóm (${cfg.loi})`;
    if (!isGroupThread) return null;   // DM: không chặn
    for (const d of cfg.docQuyen) if (paths.some((p) => d.mau.test(baseName(p)))) return `BLOCKED_BY_GROUP_GUARD: ${d.lyDo}`;
    return null;
  }
  const rejected = paths.map(baseName).filter((n) => !g.tep.some((r) => r.test(n)));
  if (rejected.length) return `BLOCKED_BY_GROUP_GUARD: nhóm ${g.ten} không nhận file ${rejected.join(", ")}`;
  if (g.cam && g.cam.test(t)) return `BLOCKED_BY_GROUP_GUARD: nhóm ${g.ten} ${g.lyDoCam}`;
  return null;
}
// Nhật ký chốt chặn: MỌI lần gửi file + mọi lần gửi vào nhóm được bảo vệ (chỉ tên file, không nội dung). Lỗi ghi log không chặn gửi.
function guardLog(req, paths, blockReason) {
  try {
    const baseName = (p) => String(p).split("/").pop();
    const file = require("path").join(__dirname, "..", "group-guard.log");
    rotateIfLarge(file, 1_000_000);   // R-2
    require("fs").appendFileSync(file,
      `${new Date().toISOString()} ${String(req.type || "")}:${String(req.thread_id)} files=[${paths.map(baseName).join(",")}] ${blockReason ? "BLOCK " + blockReason : "ok"}
`);
  } catch (_) { /* bỏ qua */ }
}
// ==== END GROUP GUARD

// ==== GIÁM SÁT NHÓM — cổng chặn gửi (B1, ; thiết kế 60-it/quan-ly-nhom-zalo mục 6.4)
// Nhóm "chỉ giám sát" (giám sát mà không có route; features/group_monitor.py ghi hieu-luc.json) là nhóm trợ lý CHỈ ĐỌC: mọi đường gửi chữ / tệp / "đang soạn"
// tới đó bị chặn. Adapter chặn lớp đầu; mọi đường gửi (gateway, `hermes send`, script của agent) đều đi qua sidecar nên đây là lớp CUỐI.
// Tiến trình chưa nạp được tệp nào thì KHÔNG chặn; tệp hỏng sau khi đã nạp tốt thì giữ danh sách đã nạp. Test: tests/group-monitor.test.js
// Tệp cấu hình giám sát (khớp features/group_monitor.py, tính LẠI mỗi lần): biến ZALO_GIAM_SAT_FILE đặt → đường đó (riêng tên group-monitor.json mà
// tệp chưa có → lùi về giam-sat.json cùng thư mục); không đặt → <gốc plugin>/group-monitor.json, chưa có thì <gốc plugin>/giam-sat.json (tên cũ),
// không có cái nào → tên mới. Cảnh báo "deprecated file" do phía Python ghi; sidecar chỉ chọn đúng tệp để cổng chặn không mở ngược.
const GROUP_MONITOR_FILE_NAME = "group-monitor.json";
const LEGACY_GROUP_MONITOR_FILE_NAME = "giam-sat.json";
function groupMonitorFile() {
  const envPath = process.env.ZALO_GIAM_SAT_FILE;
  const [primary, legacy] = envPath
    ? [envPath, path.basename(envPath) === GROUP_MONITOR_FILE_NAME ? path.join(path.dirname(envPath), LEGACY_GROUP_MONITOR_FILE_NAME) : null]
    : [path.join(__dirname, "..", GROUP_MONITOR_FILE_NAME), path.join(__dirname, "..", LEGACY_GROUP_MONITOR_FILE_NAME)];
  if (legacy && !fs.existsSync(primary) && fs.existsSync(legacy)) return legacy;
  return primary;
}
let monitorErrorReported = null;
let monitorEventErrorAt = 0;   // lần cuối báo "sự kiện nhóm không đọc được mã" (listener group_event)
function monitorBlock(req) {
  try {
    const effective = effectiveFromFile(groupMonitorFile(), fs);
    if (effective.loi !== monitorErrorReported) {   // chỉ báo khi lý do ĐỔI (như guardRules); nơi không dùng giám sát (không có tệp cấu hình, không đặt biến) thì im
      monitorErrorReported = effective.loi;
      if (effective.loi && (!effective.loi.startsWith(MISSING_CONFIG_PREFIX) || process.env.ZALO_GIAM_SAT_FILE)) emit({ event: "warning", error: `GIAM SAT: ${effective.loi}` });
    }
    const monitorReason = monitorBlockReason(req.thread_id, effective);
    if (monitorReason) guardLog(req, [], monitorReason);
    return monitorReason;
  } catch (e) {   // lỗi của riêng đường giám sát chỉ cảnh báo — không được làm hỏng mọi lệnh gửi của nhóm có route
    emit({ event: "warning", error: "GIAM SAT: cổng chặn gặp lỗi, bỏ qua lần này — " + String((e && e.message) || e) });
    return null;
  }
}

// Tự kiểm bản vá bigint của zca-js ĐANG NẠP (một lần / tiến trình, lúc gateway nối): `npm ci --ignore-scripts` bỏ qua postinstall nên quên chạy
// scripts/patch-zca-bigint.js là chuyện có thật — không vá thì sự kiện nhóm có mã nhóm số lớn (content.data dạng chuỗi JSON) bị bỏ. Chỉ cảnh báo,
// không chặn khởi động; không kiểm được (lỗi đọc, không phải bố cục zca-js) thì im.
let bigintChecked = false;
function checkBigintOnConnect() {
  if (bigintChecked) return;
  bigintChecked = true;
  try {
    const msg = bigintWarning(loadedDist((baseName) => require.resolve(baseName), path.join(__dirname, "zca-js", "dist", "index.js")), fs);
    if (msg) emit({ event: "warning", error: msg });
  } catch (_) { /* tự kiểm không được làm hỏng kết nối */ }
}
// ==== END GIÁM SÁT NHÓM

// Mã tin của một lần gửi qua zca-js: tin chữ -> r.message.msgId; ẢNH/FILE kèm chú thích -> r.message = null, mã tin nằm ở
// r.attachment[i].msgId (chỉ đọc r.message nên biên nhận ảnh rỗng dù ảnh đã tới nơi). Test: attachment-msgid.test.js
function outboundMsgId(r) {
  if (r && r.message && r.message.msgId) return String(r.message.msgId);
  for (const a of (r && Array.isArray(r.attachment) ? r.attachment : [])) if (a && a.msgId) return String(a.msgId);
  return null;
}

/** Mọi mã tin của một lần gửi (r.message + từng r.attachment[]) — sổ gửi đi + kết quả lệnh (msg_ids). */
function outboundMsgIds(r) {
  const ids = [];
  if (r && r.message && r.message.msgId) ids.push(String(r.message.msgId));
  for (const a of (r && Array.isArray(r.attachment) ? r.attachment : [])) if (a && a.msgId) ids.push(String(a.msgId));
  return ids;
}

// Ghi sổ gửi đi. Lỗi ghi chỉ cảnh báo (tối đa một dòng / phút) — không bao giờ làm hỏng lệnh gửi / tin tới.
let ledgerWarnAt = 0;
function ledgerAppend(lines) {
  if (!soGuiDi || !lines || !lines.length) return;
  let ok = false;
  try { ok = soGuiDi.appendLines(lines, { dir: soGuiDi.soDir(process.env, __dirname) }); } catch (_) { ok = false; }
  if (!ok && Date.now() - ledgerWarnAt > 60_000) {
    ledgerWarnAt = Date.now();
    emit({ event: "warning", error: "SỔ GỬI ĐI: không ghi được " + soGuiDi.soDir(process.env, __dirname) + " — tin vẫn gửi, nhưng không thu hồi được bằng lệnh" });
  }
}
function recordLedger(op, req, r, paths) {
  if (!soGuiDi) return;
  try { ledgerAppend(soGuiDi.guiLines({ op, req, r, paths: paths || [] })); } catch (_) { /* sổ là phụ */ }
}

function recordOutboundStatus(req, messageId, kind) {
  recentOutboundStatuses = appendOutboundStatus(recentOutboundStatuses, {
    chat_id: req.thread_id,
    chat_type: req.type,
    message_id: messageId,
    kind,
  });
  lastOutboundStatus = recentOutboundStatuses[recentOutboundStatuses.length - 1] || null;
  writeStatus();
}

function emit(obj) {
  try {
    const line = JSON.stringify(obj, (k, v) => (typeof v === "bigint" ? v.toString() : v)) + "\n";
    if (line.length > maxEmitBytes) maxEmitBytes = line.length;   // dòng stdout lớn nhất (adapter: trần 8 MiB / dòng)
    process.stdout.write(line);
  } catch (_) { /* EPIPE */ }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** lệnh tới đúng lúc sidecar đang tự đăng nhập lại (api = null vài giây) thì CHỜ tới API_WAIT_MS thay
 *  vì trả "not connected" ngay. */
async function waitApi(ms = API_WAIT_MS) {
  const t0 = Date.now();
  while (!api && (reconnecting || reconnectTimer) && !shuttingDown && Date.now() - t0 < ms) await sleep(100);
  return Boolean(api);
}

/** Hẹn ghi status.json ≤ 1 lần / STATUS_SOON_MS — đợt tin dồn (lấy bù hàng trăm tin) không ghi đĩa từng tin. */
function writeStatusSoon() {
  if (statusTimer) return;
  statusTimer = setTimeout(() => {
    statusTimer = null;
    writeStatus();
  }, STATUS_SOON_MS);
  if (statusTimer.unref) statusTimer.unref();
}

/** lúc tắt ghi ngay phần đang hẹn. */
function flushStatusSoon() {
  if (!statusTimer) return;
  clearTimeout(statusTimer);
  statusTimer = null;
  writeStatus();
}

/** Lỗi khi gửi có tag mà gửi lại không tag là an toàn: lỗi dữ liệu của Zalo — không phải giới hạn tốc độ, không phải mạng / hết giờ /
 *  mất kết nối (những lỗi đó tin có thể đã tới). */
function isRetryableTagError(error) {
  if (isRateLimitError(error)) return false;
  const m = String((error && error.message) || error || "").toLowerCase();
  return !/timeout|timed out|etimedout|econnreset|econnrefused|socket|network|fetch failed|not connected|abort|hết giờ/.test(m);
}

function isRateLimitError(error) {
  const message = String((error && error.message) || error || "").toLowerCase();
  // Zalo có thể báo bằng tiếng Việt — 45 ngày chưa gặp lần nào nên chưa có mẫu thật (noteSendError ghi lần đầu)
  return /rate|too many|limit|429|abnormal|spam|quá nhanh|quá nhiều|giới hạn|thử lại sau/.test(message);
}

/** cổng gửi chung cho cả tài khoản. Chưa có lỗi giới hạn → mở (không thêm độ trễ). Sau lỗi: chờ hết thời gian nghỉ,
 *  các lệnh gửi giãn cách spacingMs tới khi yên calmMs. Mỗi LỆNH có một hạn chót maxWaitMs tính từ lúc tới (deadline()), dùng chung
 *  cho mọi lượt gửi lại của nó — bản cũ chặn trần 40 giây cho TỪNG lượt: lệnh dồn quá trần cùng được thả ở giây 40 (ratelimit-e2e:
 *  40 lệnh → 15 lệnh thả cùng lúc → Zalo từ chối tiếp → quá 60 giây của adapter, đoạn sau của câu bị bỏ). Adapter chờ sidecar
 *  SEND_TIMEOUT_S > maxWaitMs + vài lần gửi (test_adapter_structure.py canh). deps: now(), sleep(ms). */
function makeSendGate(deps, cfg) {
  const st = { engaged: 0, last_hit_at: null, last_hit_ms: 0, cool_until_ms: 0, next_slot_ms: 0, waited: 0, max_wait_ms: 0 };
  return {
    state: st,
    deadline() { return deps.now() + cfg.maxWaitMs; },
    async pass(deadlineAt) {
      const now = deps.now();
      if (!st.last_hit_ms || (now >= st.cool_until_ms && now - st.last_hit_ms > cfg.calmMs)) return;
      const slot = Math.max(now, st.cool_until_ms, st.next_slot_ms);
      st.next_slot_ms = slot + cfg.spacingMs;
      const w = Math.min(slot - now, (deadlineAt == null ? now + cfg.maxWaitMs : deadlineAt) - now);
      if (w > 0) {
        st.waited += 1;
        st.max_wait_ms = Math.max(st.max_wait_ms, w);
        await deps.sleep(w);
      }
    },
    hit(ms) {
      const now = deps.now();
      st.engaged += 1;
      st.last_hit_ms = now;
      st.last_hit_at = new Date(now).toISOString();
      st.cool_until_ms = Math.max(st.cool_until_ms, now + ms);
    },
  };
}

/** gửi qua cổng; lỗi giới hạn → nghỉ backoff[i] rồi gửi lại (lỗi giới hạn = Zalo từ chối, chưa tới — gửi lại không trùng). Lỗi
 *  khác ném ngay (không gửi lại trong sidecar: có thể đã tới). onRl(e, i) chỉ gọi cho lần sẽ gửi lại. */
async function sendWithRateLimitRetry(fn, gate, isRl, backoff, onRl) {
  const deadlineAt = gate.deadline ? gate.deadline() : null;   // hạn chót của LỆNH — mọi lượt gửi lại dùng chung
  for (let i = 0; ; i += 1) {
    await gate.pass(deadlineAt);
    try {
      return await fn();
    } catch (e) {
      if (!isRl(e)) throw e;
      gate.hit(backoff[Math.min(i, backoff.length - 1)]);
      if (i >= backoff.length) throw e;
      if (onRl) { try { onRl(e, i); } catch (_) { /* đo không được làm hỏng lệnh gửi */ } }
    }
  }
}

/** ghi MỌI lỗi gửi — mã (ZaloApiError.code) + chữ — để lần đầu Zalo giới hạn có mẫu thật (bộ nhận diện cũ chỉ bắt chữ tiếng Anh). */
function noteSendError(st, error, kind) {
  const code = error && error.code != null ? String(error.code) : "none";
  st.count += 1;
  st.by_code[`${kind}:${code}`] = (st.by_code[`${kind}:${code}`] || 0) + 1;
  st.last_at = new Date().toISOString();
  st.last_error = String((error && error.message) || error || "").slice(0, 160);
  st.last_code = error && error.code != null ? error.code : null;
}

const SEND_RL_BACKOFF_MS = [3_000, 10_000];   // nghỉ trước lần gửi lại 1, 2 (chờ ở cổng, trong hạn chót của lệnh)
// maxWaitMs = hạn chót mỗi lệnh: 110 giây ≈ 70 lệnh dồn vẫn đi cách nhau 1,5 giây; adapter chờ SEND_TIMEOUT_S = 150 giây
const SEND_GATE_CFG = { spacingMs: 1_500, calmMs: 120_000, maxWaitMs: 110_000 };
const SEND_GATE_FILE_WAIT_MS = 40_000;
const sendGate = makeSendGate({ now: () => Date.now(), sleep }, SEND_GATE_CFG);

async function cachedInfo(key, fetcher) {
  const now = Date.now();
  const hit = infoCache.get(key);
  if (hit && now - hit.ts < INFO_CACHE_TTL_MS) return hit.value;
  if (now < infoBackoffUntil) {
    if (hit) return hit.value;
    throw new Error(`Zalo info backoff active; retry in ${Math.ceil((infoBackoffUntil - now) / 1000)}s`);
  }

  const run = infoQueue.then(async () => {
    const gap = Date.now() - infoLastCallAt;
    if (gap < INFO_MIN_INTERVAL_MS) await sleep(INFO_MIN_INTERVAL_MS - gap);
    try {
      const value = await fetcher();
      infoLastCallAt = Date.now();
      infoBackoffMs = 0;
      infoBackoffUntil = 0;
      infoCache.set(key, { value, ts: infoLastCallAt });
      return value;
    } catch (error) {
      infoLastCallAt = Date.now();
      if (isRateLimitError(error)) {
        infoBackoffMs = Math.min(infoBackoffMs ? infoBackoffMs * 2 : 5_000, 300_000);
        infoBackoffUntil = Date.now() + infoBackoffMs;
        if (hit) return hit.value;
      }
      throw error;
    }
  });
  infoQueue = run.catch(() => undefined);
  return run;
}

function startKeepAlive() {
  stopKeepAlive();
  keepAliveTimer = setInterval(() => {
    if (!api || typeof api.fetchAccountInfo !== "function" || keepAliveInFlight) return;
    keepAliveInFlight = true;
    Promise.resolve(api.fetchAccountInfo())
      .then(() => {
        lastKeepAliveAt = new Date().toISOString();
        writeStatus();
      })
      .catch((error) => {
        emit({ event: "warning", error: "keepAlive: " + String((error && error.message) || error) });
      })
      .finally(() => { keepAliveInFlight = false; });
  }, KEEPALIVE_INTERVAL_MS);
  if (keepAliveTimer.unref) keepAliveTimer.unref();
}

function stopKeepAlive() {
  if (!keepAliveTimer) return;
  clearInterval(keepAliveTimer);
  keepAliveTimer = null;
}

// Tệp bí mật / sổ dữ liệu KHÔNG BAO GIỜ được gửi ra chat, kể cả khi nằm dưới thư mục cho phép (mặc định rộng = cả thư mục dữ liệu Hermes):
// tệp ẩn (.env…), khoá, cookie đăng nhập, cơ sở dữ liệu phiên / sổ chat. Xét trên đường THẬT nên liên kết tượng trưng không lách được.
const UPLOAD_DENY_RE = /^\..*|^(credentials?|auth|cookies?|tokens?|secrets?|id_(rsa|dsa|ecdsa|ed25519))([\W_][^.]*)?(\.(json|ya?ml|txt|env))?$|^config\.ya?ml$|\.(env|pem|key|p12|pfx|db|sqlite3?)(-wal|-shm|-journal)?$/i;

function assertAllowedUploadPath(filePath) {
  const resolved = path.resolve(String(filePath || ""));
  const inside = (p) => ALLOWED_UPLOAD_ROOTS.some((root) => {
    let real = root;
    try { real = fs.realpathSync(root); } catch { /* thư mục chưa có */ }
    return [root, real].some((r) => p === r || p.startsWith(r + path.sep));
  });
  if (!inside(resolved)) throw new Error("attachment path is outside ZALO_USER_ALLOWED_UPLOAD_DIRS");
  const stat = fs.statSync(resolved);
  if (!stat.isFile()) throw new Error("attachment path is not a regular file");
  const real = fs.realpathSync(resolved);
  if (!inside(real)) throw new Error("attachment path is outside ZALO_USER_ALLOWED_UPLOAD_DIRS");
  if ([resolved, real].some((p) => UPLOAD_DENY_RE.test(path.basename(p)))) throw new Error("attachment refused: file name looks like a secret or a database");
  return resolved;
}

// Adapted from cuongdev/hermes-zalo-plugin@421398d (MIT). zca-js needs image
// dimensions for native image uploads but should not require an image library.
async function readImageMetadata(filePath) {
  try {
    const buf = await fs.promises.readFile(filePath);
    const size = buf.length;
    let width = 0;
    let height = 0;
    if (buf.length >= 24 && buf.toString("ascii", 1, 4) === "PNG") {
      width = buf.readUInt32BE(16);
      height = buf.readUInt32BE(20);
    } else if (buf[0] === 0xff && buf[1] === 0xd8) {
      let offset = 2;
      while (offset + 9 < buf.length) {
        if (buf[offset] !== 0xff) { offset++; continue; }
        const marker = buf[offset + 1];
        if (marker >= 0xc0 && marker <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(marker)) {
          height = buf.readUInt16BE(offset + 5);
          width = buf.readUInt16BE(offset + 7);
          break;
        }
        if (offset + 4 > buf.length) break;
        offset += 2 + buf.readUInt16BE(offset + 2);
      }
    } else if (buf.toString("ascii", 0, 3) === "GIF") {
      width = buf.readUInt16LE(6);
      height = buf.readUInt16LE(8);
    } else if (buf.toString("ascii", 0, 4) === "RIFF" && buf.toString("ascii", 8, 12) === "WEBP") {
      const format = buf.toString("ascii", 12, 16);
      if (format === "VP8 ") {
        width = buf.readUInt16LE(26) & 0x3fff;
        height = buf.readUInt16LE(28) & 0x3fff;
      } else if (format === "VP8L") {
        const bits = buf.readUInt32LE(21);
        width = (bits & 0x3fff) + 1;
        height = ((bits >> 14) & 0x3fff) + 1;
      } else if (format === "VP8X") {
        width = (buf.readUIntLE(24, 3) & 0xffffff) + 1;
        height = (buf.readUIntLE(27, 3) & 0xffffff) + 1;
      }
    }
    return width && height ? { width, height, size } : null;
  } catch (_) {
    return null;
  }
}

// ---- normalization helpers (ported from upstream zalo-js.ts) --------------

function toStringValue(v) { return typeof v === "string" ? v : ""; }

function toNumberId(v) {
  // json-bigint (storeAsString) delivers big IDs as exact strings — pass through.
  if (typeof v === "bigint") return v.toString();
  // json-bigint defaults to BigNumber objects for integers beyond 2^53.
  // Convert only objects whose string form is a pure integer; never Number().
  if (v && typeof v === "object" && typeof v.toString === "function") {
    const exact = v.toString();
    if (/^-?\d+$/.test(exact)) return exact;
  }
  if (typeof v === "number" && Number.isFinite(v)) return String(Math.trunc(v));
  if (typeof v === "string" && v.trim()) {
    // Do NOT route through Number(): IDs > 2^53 lose precision (float64).
    if (/^-?\d+$/.test(v.trim())) return v.trim();
    const n = Number(v.trim());
    if (Number.isFinite(n)) return String(Math.trunc(n));
    return v.trim();
  }
  return "";
}

function parseStrictFiniteNumber(v) {
  if (typeof v !== "string" || !v.trim()) return undefined;
  const n = Number(v.trim());
  return Number.isFinite(n) ? n : undefined;
}

function resolveInboundTimestamp(rawTs) {
  const parsed =
    typeof rawTs === "number" ? rawTs
    : typeof rawTs === "string" ? parseStrictFiniteNumber(rawTs)
    : undefined;
  if (parsed === undefined || !Number.isFinite(parsed) || parsed <= 0) return Date.now();
  const t = Math.trunc(parsed);
  if (t > ZALO_TIMESTAMP_MS_THRESHOLD) return t;
  if (t > MAX_SAFE_ZALO_TIMESTAMP_SECONDS) return Date.now();
  return t * 1000;
}

function normalizeMessageContent(content) {
  if (typeof content === "string") return content;
  if (!content || typeof content !== "object") return "";
  const title = typeof content.title === "string" ? content.title.trim() : "";
  const description = typeof content.description === "string" ? content.description.trim() : "";
  const href = typeof content.href === "string" ? content.href.trim() : "";
  const combined = [title, description, href].filter(Boolean).join("\n").trim();
  if (combined) return combined;
  try { return JSON.stringify(content); } catch (_) { return ""; }
}

function extractMentions(rawMentions) {
  if (!Array.isArray(rawMentions)) return [];
  const out = [];
  for (const entry of rawMentions) {
    if (!entry || typeof entry !== "object") continue;
    const uid = toNumberId(entry.uid);
    if (!uid) continue;
    const posRaw = Number(entry.pos ?? entry.start ?? entry.offset ?? NaN);
    const lenRaw = Number(entry.len ?? entry.length ?? NaN);
    out.push({
      uid,
      pos: Number.isFinite(posRaw) && posRaw >= 0 ? Math.trunc(posRaw) : null,
      len: Number.isFinite(lenRaw) && lenRaw > 0 ? Math.trunc(lenRaw) : null,
    });
  }
  return out;
}

function wasExplicitlyMentioned(mentions, selfId) {
  return Boolean(selfId && mentions.some((m) => m.uid === selfId));
}

function resolveGroupName(data) {
  for (const key of ["groupName", "gName", "idToName", "threadName", "roomName"]) {
    const v = toStringValue(data[key]).trim();
    if (v) return v;
  }
  return null;
}

// Tin TRÍCH một ảnh / file: quote.msg rỗng, nội dung ở quote.attach = JSON content gốc (title = chú thích ảnh /
// tên file, href …; zca-js prepareQMSGAttach). cliMsgType theo zca-js getClientMessageType. -> { kind, title } | null (tin chữ).
function quoteAttachInfo(quote) {
  if (!quote || typeof quote !== "object") return null;
  const ATTACHMENT_KINDS = { 32: "Ảnh", 46: "File", 44: "Video", 31: "Ghi âm", 36: "Sticker", 37: "Hình vẽ", 49: "GIF", 38: "Liên kết", 43: "Vị trí" };
  let a = quote.attach;
  if (typeof a === "string") {
    if (!a.trim()) a = null;
    else { try { a = JSON.parse(a); } catch (_) { a = {}; } }
  }
  const t = Number(quote.cliMsgType);
  if (!a && !ATTACHMENT_KINDS[t]) return null;
  a = a && typeof a === "object" ? a : {};
  const href = String(a.href || a.oriUrl || a.normalUrl || "");
  const kind = ATTACHMENT_KINDS[t] || (/\.(jpe?g|png|gif|webp|bmp)(\?|$)/i.test(href) ? "Ảnh" : "Đính kèm");
  const title = String(a.title || a.description || "").trim().slice(0, 300);
  return { kind, title };
}

function clipText(s, max) {
  const t = String(s || "");
  return t.length > max ? t.slice(0, max) + `… [cắt bớt ${t.length - max} ký tự]` : t;
}

function normalizeInbound(m, selfId) {
  const d = m.data || {};
  const isGroup = Boolean(m.isGroup) || m.type === ThreadType.Group;
  const senderId = toNumberId(d.uidFrom);
  const threadId = isGroup ? toNumberId(d.idTo) : (toNumberId(d.uidFrom) || toNumberId(d.idTo));
  if (!threadId || !senderId) return null;

  const content = clipText(normalizeMessageContent(d.content), INBOUND_TEXT_MAX);
  const mentions = extractMentions(d.mentions);
  const quote = d.quote && typeof d.quote === "object" ? d.quote : null;
  const quoteOwnerId = quote ? toNumberId(quote.ownerId) : "";
  const explicit = wasExplicitlyMentioned(mentions, selfId);
  const implicit = Boolean(selfId && quoteOwnerId && quoteOwnerId === selfId);

  let media = [];
  if (d.content && typeof d.content === "object") {
    if (d.content.href) media.push({ type: "link", url: String(d.content.href) });
    if (d.content.thumb) media.push({ type: "thumb", url: String(d.content.thumb) });
  }

  return {
    chat_id: threadId,
    chat_type: isGroup ? "group" : "dm",
    group_name: isGroup ? resolveGroupName(d) : null,
    sender_id: senderId,
    sender_name: toStringValue(d.dName).trim() || senderId,
    message_id: toStringValue(d.msgId) || toStringValue(d.cliMsgId) || null,
    // Thả cảm xúc: addReaction của zca-js cần CẢ msgId lẫn cliMsgId — adapter giữ cặp này theo chat để trợ lý chỉ đưa msg_id
    cli_msg_id: toStringValue(d.cliMsgId) || null,
    msg_type: toStringValue(d.msgType) || "",
    tep: attachmentFromContent(d.content, toStringValue(d.msgType)),   // giám sát nhóm: { ten, duoi, co } cho tin tệp / ảnh / video / thoại, null cho tin khác
    // zca đánh dấu tin của chính tài khoản (uidFrom "0") — đúng cả khi chưa biết id của mình
    is_self: Boolean(m.isSelf) || Boolean(selfId && senderId === selfId),
    text: content,
    media,
    mentions,
    was_mentioned: explicit,
    implicit_mention: implicit,
    quote: quote
      ? {
          owner_id: quoteOwnerId || toStringValue(quote.ownerId),
          msg: clipText(toStringValue(quote.msg), INBOUND_TEXT_MAX),
          global_msg_id: toStringValue(quote.globalMsgId),
          message_id: toStringValue(quote.cliMsgId),
          ts: quote.ts || null,
          attach_kind: (quoteAttachInfo(quote) || {}).kind || null,
          attach_title: (quoteAttachInfo(quote) || {}).title || null,
        }
      : null,
    ts: resolveInboundTimestamp(d.ts),
  };
}

function isAuthFailure(err) {
  const s = String((err && (err.code || err.status || err.statusCode)) || "");
  if (s === "401" || s === "403") return true;
  const msg = String((err && err.message) || err || "");
  return /\b(401|403)\b/.test(msg) && /(unauthorized|forbidden|not logged|session)/i.test(msg);
}

// ---- listener --------------------------------------------------------------

// TRÍCH DẪN khi trả lời: zca-js dựng gói quote từ CHÍNH dữ liệu tin gốc (content, msgType, propertyExt, uidFrom,
// msgId, cliMsgId, ts, ttl) — adapter chỉ biết msg_id, nên sidecar nhớ dữ liệu đó của tin vừa nhận (tối đa QUOTE_CACHE_MAX, cũ nhất bỏ
// trước). Sidecar khởi động lại = quên → tin vẫn gửi, chỉ không trích.
const QUOTE_CACHE_MAX = 2000;
const quotable = new Map();
function rememberQuotable(m) {
  try {
    const d = (m && m.data) || {};
    const mid = toStringValue(d.msgId);
    if (!/^\d{1,25}$/.test(mid) || !/^\d{1,25}$/.test(toStringValue(d.cliMsgId))) return;
    const isGroup = Boolean(m.isGroup) || m.type === ThreadType.Group;
    const thread = isGroup ? toNumberId(d.idTo) : (toNumberId(d.uidFrom) || toNumberId(d.idTo));
    quotable.delete(mid);
    quotable.set(mid, { thread, quote: { content: d.content, msgType: d.msgType, propertyExt: d.propertyExt, uidFrom: d.uidFrom,
      msgId: d.msgId, cliMsgId: d.cliMsgId, ts: d.ts, ttl: d.ttl } });
    while (quotable.size > QUOTE_CACHE_MAX) quotable.delete(quotable.keys().next().value);
  } catch (_) { /* nhớ để trích là phụ — không được làm hỏng đường nhận tin */ }
}

/** Gói quote cho tin `msgId` của CHÍNH chat `threadId`; không nhớ / khác chat → null (không trích tin của chat khác). */
function lookupQuote(msgId, threadId) {
  const t = quotable.get(String(msgId || ""));
  return t && String(t.thread) === String(threadId) ? t.quote : null;
}

/** Gắn quote vào tin gửi: bên gọi đưa sẵn gói `quote`, hoặc `quote_msg_id` (adapter — tin đang trả lời). Không nhớ tin đó → gửi không
 *  trích, có cảnh báo. */
function attachQuote(req, content) {
  if (req.quote && typeof req.quote === "object") { content.quote = req.quote; return; }
  if (!req.quote_msg_id) return;
  const q = lookupQuote(req.quote_msg_id, req.thread_id);
  if (q) content.quote = q;
  else emit({ event: "warning", error: `không trích được tin ${String(req.quote_msg_id).slice(0, 25)} (sidecar không nhớ / khác chat) — gửi không trích` });
}

function emitMessage(m) {
  rememberQuotable(m);
  try {
    const norm = normalizeInbound(m, ownUin);
    if (!norm) return;
    emitNormalized(norm);
  } catch (e) {
    emit({ event: "error", error: "emitMessage: " + String((e && e.message) || e) });
  }
}

/** Phát một tin ĐÃ chuẩn hoá: chặn trùng theo msgId, cập nhật con trỏ , trạng thái; extra (vd {recovered:true}) gắn vào tin. */
function emitNormalized(norm, extra) {
  try {
    // ingress-style dedupe by msgId
    if (norm.message_id) {
      if (seenMsgIds.has(norm.message_id)) return false;
      seenMsgIds.add(norm.message_id);
      if (seenMsgIds.size > DEDUPE_MAX) {
        const drop = seenMsgIds.size - DEDUPE_MAX / 2;
        let i = 0;
        for (const id of seenMsgIds) { if (i++ >= drop) break; seenMsgIds.delete(id); }
      }
    }
    if (norm.is_self && soGuiDi) {   // tin của chính mình listener nhận lại → cliMsgId vào sổ gửi đi (lệnh thu hồi cần)
      try { ledgerAppend([soGuiDi.vongLine(norm)].filter(Boolean)); } catch (_) { /* sổ là phụ */ }
    }
    if (noteCursor(oldCursor, norm)) saveCursorSoon();   // I-1
    trackOrder(orderState, norm.chat_id, norm.ts);   // U-4
    lastMessageStatus = {
      received_at: new Date().toISOString(),
      chat_id: norm.chat_id,
      chat_type: norm.chat_type,
      sender_id: norm.sender_id,
      message_id: norm.message_id,
      is_self: norm.is_self,
      text_sha256: crypto.createHash("sha256").update(norm.text || "", "utf8").digest("hex"),
    };
    recentMessageStatuses.push(lastMessageStatus);
    if (recentMessageStatuses.length > 100) recentMessageStatuses = recentMessageStatuses.slice(-100);
    writeStatusSoon();   // I-2
    emit({ event: "message", message: extra ? { ...norm, ...extra } : norm });
    return true;
  } catch (e) {
    emit({ event: "error", error: "emitMessage: " + String((e && e.message) || e) });
    return false;
  }
}

// ---- MỘT listener / tài khoản ----------------------------------------------------------------------
// Zalo giữ 1 kết nối NHẬN tin / tài khoản: listener thứ hai đóng listener của gateway (code=1000) -> tin tới trong khoảng nối
// lại bị MẤT. Script ngoài gửi {op:"connect"} trần là đủ gây ra. Luật đặt ở đây, không ở từng script.

/** Gateway sống = adapter vừa ghi `.gateway-alive` (giây epoch) trong hàng đợi outbox, ≤ 60 giây trước. */
function gatewayAlive(dir = SEND_OUTBOX_DIR, now = Date.now()) {
  try {
    const t = Number(String(fs.readFileSync(path.join(dir, ".gateway-alive"), "utf8")).trim()) * 1000;
    return Number.isFinite(t) && t > 0 && now - t <= 60_000;
  } catch (_) {
    return false;
  }
}

/** Ai được mở listener: gateway luôn được; tiến trình khác chỉ khi xin listen:true VÀ gateway không sống. */
function wantListener(req, alive) {
  if (req && req.role === "gateway") return true;
  return Boolean(req && req.listen === true && !alive);
}

/** File không phải ảnh: zca-js chờ sự kiện websocket file_done -> cần listener. */
function needsListener(paths) {
  const imageExts = new Set([".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic"]);
  return (paths || []).some((p) => !imageExts.has(path.extname(String(p)).toLowerCase()));
}

/** Tiến trình không giữ listener gửi file: thả phiếu cho gateway (adapter._outbox_tick), chờ <id>.done.json. */
async function forwardViaOutbox(req, paths, opts = {}) {
  const dir = opts.dir || SEND_OUTBOX_DIR;
  const timeoutMs = opts.timeoutMs || 170_000;   // dưới hạn 180 giây adapter chờ send_attachment
  const pollMs = opts.pollMs || 1000;
  const id = `sc-${process.pid}-${Date.now()}-${crypto.randomBytes(3).toString("hex")}`;
  const body = { chat_id: String(req.thread_id), message: String(req.caption || ""), media: paths };
  if (req.type === "group" || req.type === "user") body.type = req.type;
  if (typeof soGuiDi !== "undefined" && soGuiDi) {   // (typeof: test nạp riêng hàm này): gateway gửi thay → sổ gửi đi vẫn biết profile / khoá cổng gửi của tiến trình gọi
    const meta = soGuiDi.metaOf(req, process.env);
    if (meta.profile || meta.khoa) body.so_gui = meta;
  }
  const tmp = path.join(dir, `${id}.json.tmp`);
  fs.writeFileSync(tmp, JSON.stringify(body));
  fs.renameSync(tmp, path.join(dir, `${id}.json`));
  const done = path.join(dir, `${id}.done.json`);
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    let r = null;
    try { r = JSON.parse(fs.readFileSync(done, "utf8")); } catch (_) { r = null; }
    if (r) {
      try { fs.unlinkSync(done); } catch (_) { /* gateway / người khác đã dọn */ }
      return r.ok
        ? { ok: true, msg_id: r.message_id == null ? null : String(r.message_id), via: "gateway-outbox" }
        : { ok: false, error: String(r.error || "outbox: gateway báo lỗi"), via: "gateway-outbox" };
    }
    await new Promise((res) => setTimeout(res, pollMs));
  }
  return { ok: false, error: `outbox: gateway chưa xác nhận sau ${Math.round(timeoutMs / 1000)} giây — phiếu ${id} có thể vẫn được gửi muộn, KHÔNG gửi lại ngay`, via: "gateway-outbox" };
}

/** Sổ vết: mỗi lần mở listener ghi pid + tiến trình cha + role — lần "listener closed" sau truy ra nguồn ngay. */
function logListenerStart() {
  try {
    let parentCmd = "";
    try { parentCmd = fs.readFileSync(`/proc/${process.ppid}/cmdline`, "utf8").split("\0").join(" ").trim().slice(0, 300); } catch (_) { /* không phải Linux */ }
    try { if (fs.statSync(LISTENER_LOG_PATH).size > 1_000_000) fs.renameSync(LISTENER_LOG_PATH, LISTENER_LOG_PATH + ".1"); } catch (_) { /* chưa có */ }
    fs.appendFileSync(LISTENER_LOG_PATH, JSON.stringify({ at: new Date().toISOString(), pid: process.pid, ppid: process.ppid, role: sidecarRole || null, parent: parentCmd }) + "\n");
  } catch (_) { /* ghi vết không được làm hỏng kết nối */ }
}

async function startListener() {
  logListenerStart();
  listener = api.listener;
  oldCursor = loadCursor(OLDMSG_CURSOR_PATH);   // con trỏ của lần chạy trước (restart gateway / sidecar)
  patchUploadRace(typeof api.getContext === "function" ? api.getContext() : null, listener);
  wrapSendWs(listener, oldFrames, Date.now, onWireOut);   // u18-ping: trước khi nối — ghi cả ping đầu tiên
  listener.onConnected(() => {
    listenerOnline = true;
    reconnectAttempts = 0;
    reconnecting = false;
    // CHỈ ĐO: mỗi lần nối (kể cả zca tự nối lại) gắn bộ đo vào websocket mới
    try { if (wsProbe) wsProbe.stop(); } catch (_) { /* bỏ qua */ }
    wsProbe = listener.ws ? makeWsProbe(listener.ws, WS_PROBE_MS, () => writeStatus(), (st) => {
      if (st.missed_in_row === 3) emit({ event: "warning", error: "ws probe: 3 ping liên tiếp không có pong — websocket có thể nửa mở (U-3, chỉ đo, chưa cắt)" });
    }) : null;
    attachOldFrameTap(listener.ws);   // U-18
    try {
      noteConnEvent(oldFrames, "n", Date.now());   // u18-ping: mốc pha của nhịp hỏi (startDeafPoll đặt từ đây)
      oldFrames.ping_interval_ms = readPingInterval(listener);
    } catch (_) { /* đo không được làm hỏng kết nối */ }
    startKeepAlive();
    startDeafPoll();   // L-10
    writeStatus();
    emit({ event: "listener_connected" });
  });
  listener.onClosed((code, reason) => {
    listenerOnline = false;
    stopKeepAlive();
    stopDeafPoll();   // L-10
    try { if (wsProbe) wsProbe.stop(); } catch (_) { /* bỏ qua */ }
    writeStatus({ close_code: code, close_reason: String(reason || "") });
    emit({ event: "closed", code, reason: String(reason || "") });
    if (code === 3000) emit({ event: "auth_failure", error: "duplicate connection (kicked by another session on this account)" });
    else if (code === 3003) emit({ event: "auth_failure", error: "connection kicked by server" });
    else scheduleAutoReconnect(code, reason);
  });
  listener.onError((err) => {
    if (isAuthFailure(err)) emit({ event: "auth_failure", error: String((err && err.message) || err) });
    else emit({ event: "error", error: String((err && err.message) || err) });
  });
  listener.onMessage(emitMessage);
  // chặng cuối của gửi file: Zalo báo file_done qua websocket (không có thì send_attachment treo tới ATTACH_TIMEOUT_MS)
  try {
    // có khoá mã hoá (mỗi lần nối) thì hỏi Zalo tin cũ TỪ con trỏ (tin mới nhất đã thấy); tin SAU con trỏ phát lại
    // với cờ recovered (pickRecovered), trang đầy thì lật tiếp (nextOldPage); vẫn gửi bản đếm old_messages_probe cho adapter ghi log.
    listener.on("cipher_key", () => {
      try { noteConnEvent(oldFrames, "c", Date.now()); } catch (_) { /* u18-ping: mốc pha của ping zca-js */ }
      if (sidecarRole !== "gateway" || typeof listener.requestOldMessages !== "function") return;
      const t = setTimeout(() => {
        try {
          const g = oldCursor.group ? { ...oldCursor.group } : null;
          oldReq.group = { pages: 1, from: g, prevNewest: null, sentAt: Date.now() };
          askOld(ThreadType.Group, g ? g.id : null);
        } catch (e) { emit({ event: "warning", error: "requestOldMessages: " + String((e && e.message) || e) }); }
        // hai lần hỏi sát nhau → Zalo bỏ lần trước; lần hỏi cá nhân đi sau staggerMs
        const t2 = setTimeout(() => {
          try {
            const u = oldCursor.user ? { ...oldCursor.user } : null;
            oldReq.user = { pages: 1, from: u, prevNewest: null, sentAt: Date.now() };
            askOld(ThreadType.User, u ? u.id : null);
          } catch (e) { emit({ event: "warning", error: "requestOldMessages: " + String((e && e.message) || e) }); }
        }, DEAF_CFG.staggerMs);
        if (t2.unref) t2.unref();
      }, 2000);
      if (t.unref) t.unref();
    });
    listener.on("old_messages", (msgs, type) => {
      try {
        const kind = type === ThreadType.Group ? "group" : "user";
        oldFrames.decoded[kind] += 1;   // U-18
        for (const m of Array.isArray(msgs) ? msgs : []) rememberQuotable(m);
        const norm = (Array.isArray(msgs) ? msgs : []).map((m) => { try { return normalizeInbound(m, ownUin); } catch (_) { return null; } });
        const sum = summarizeOldMessages(norm, seenMsgIds);
        oldMessagesProbe[kind] = { at: new Date().toISOString(), count: sum.count, seen_in_sidecar: sum.seen_in_sidecar,
          newest_ts: sum.newest_ts, oldest_ts: sum.oldest_ts, chats: sum.chats };
        const items = norm.filter((m) => m && m.message_id).slice(-500).map((m) => [m.message_id, m.chat_id, m.ts, m.is_self ? 1 : 0]);
        // phát lại tin sau con trỏ (đếm SAU khi tóm tắt — tóm tắt đọc seenMsgIds trước khi tin bù được thêm vào)
        const req = oldReq[kind];
        if (req) req.answered = true;   // có trả lời → không đếm là không-trả-lời
        const pageLabel = probePage(req);    // nhãn trang lấy TRƯỚC khi lật
        let recovered = 0;
        const recoveredMsgs = [];
        for (const m of pickRecovered(norm, req && req.from, seenMsgIds, Date.now(), RECOVER_MAX_AGE_MS)) {
          if (emitNormalized(m, { recovered: true })) { recovered += 1; recoveredMsgs.push(m); }
        }
        const nxt = nextOldPage(norm, req, OLD_PAGE_SIZE, RECOVER_MAX_PAGES);
        if (nxt) {
          req.pages += 1;
          req.prevNewest = nxt.ts;
          req.sentAt = Date.now();
          try { askOld(type, nxt.id); } catch (e) { emit({ event: "warning", error: "requestOldMessages trang sau: " + String((e && e.message) || e) }); }
        } else if (req) {
          req.done = true;
        }
        const pollResult = req && req.poll ? ensureDeafPoll().answered(kind, req, recoveredMsgs) : null;   // tin lỡ của lần hỏi theo nhịp
        emit({ event: "old_messages_probe", thread_type: kind, count: sum.count, seen_in_sidecar: sum.seen_in_sidecar,
          newest_ts: sum.newest_ts, oldest_ts: sum.oldest_ts, chats: sum.chats, items, recovered,
          page: pageLabel.page, from_ts: pageLabel.from_ts, next_page: Boolean(nxt), poll: Boolean(req && req.poll),
          missed: pollResult ? pollResult.missed : null });
        writeStatusSoon();   // I-2
      } catch (e) { emit({ event: "warning", error: "old_messages probe: " + String((e && e.message) || e) }); }
    });
    listener.on("upload_attachment", (d) => emit({ event: "trace", msg: `file_done fileId=${d && d.fileId}` }));
    // đo nhịp "đang soạn tin" của app Zalo (không ghi đĩa ở đây — status.json ghi theo nhịp keepalive / sự kiện sẵn có)
    listener.on("typing", (t) => {
      try {
        const who = String((t && t.data && t.data.uid) || "");
        typingIn = recordTypingIn(typingIn, `${t && t.type}:${t && t.threadId}:${who}`, Date.now());
      } catch (_) { /* đo đạc không được làm hỏng listener */ }
    });
    // Giám sát nhóm: chuyển sự kiện nhóm (xin vào, vào, rời, bị đưa ra, phó nhóm, đổi tên…) cho adapter — CHỈ tiến trình gateway (listener
    // tạm của script không phát). Không đọc được mã nhóm chính xác (số lớn bị làm tròn — chưa chạy scripts/patch-zca-bigint.js) thì bỏ sự kiện
    // và báo (tối đa 10 phút một lần) thay vì phát mã sai.
    if (sidecarRole === "gateway") {
      listener.on("group_event", (ev) => {
        try {
          const g = groupEvent(ev, ownUin);
          if (g) emit({ event: "group_event", group_event: g });
          else if (Date.now() - monitorEventErrorAt > 600_000) {
            monitorEventErrorAt = Date.now();
            emit({ event: "warning", error: `group_event ${String(ev && ev.type)}: không đọc được mã nhóm chính xác (số lớn bị làm tròn? chạy node scripts/patch-zca-bigint.js) — bỏ sự kiện` });
          }
        } catch (e) { emit({ event: "warning", error: "group_event: " + String((e && e.message) || e) }); }
      });
    }
  } catch (_) { /* listener không phải EventEmitter */ }
  // zca-js listener.start() is the long-lived receive loop. Awaiting it blocks
  // the connect response forever, so start it in the background and surface
  // any asynchronous failure through the normal event channel.
  try {
    const running = listener.start({ retryOnClose: true });
    if (running && typeof running.catch === "function") {
      running.catch((err) => {
        if (isAuthFailure(err)) emit({ event: "auth_failure", error: String((err && err.message) || err) });
        else emit({ event: "error", error: "listener.start: " + String((err && err.message) || err) });
      });
    }
  } catch (err) {
    throw err;
  }
}

// ---- credentials (session-state semantics, simplified single profile) ------

const timedFetch = makeTimedFetch(globalThis.fetch, UPLOAD_HTTP_TIMEOUT_MS);

async function loadCredsOrLoginQR(useQR) {
  if (fs.existsSync(CRED_PATH)) {
    const creds = JSON.parse(fs.readFileSync(CRED_PATH, "utf8"));
    if (creds && creds.revoked) throw new Error("credentials were explicitly revoked; run QR login again");
    // checkUpdate:false — zca mặc định hỏi registry.npmjs.org trước MỖI lần đăng nhập
    const zalo = new Zalo({
      selfListen: true,
      logging: false,
      checkUpdate: false,
      imageMetadataGetter: readImageMetadata,
      polyfill: timedFetch,   // C14 lệnh tải file có hạn (UPLOAD_HTTP_TIMEOUT_MS)
    });
    return { api: await zalo.login(creds), via: "cookies" };
  }
  if (!useQR) throw new Error("no saved credentials and QR login not requested");
  const zalo = new Zalo({
      selfListen: true,
      logging: false,
      checkUpdate: false,
      imageMetadataGetter: readImageMetadata,
      polyfill: timedFetch,   // C14 lệnh tải file có hạn (UPLOAD_HTTP_TIMEOUT_MS)
    });
  // zca-js 2.x: callback must be a plain function (not an object with onEvent);
  // QR image arrives as base64 (data: prefix stripped by the library).
  let gotLoginInfo = null;
  const api = await zalo.loginQR(
    { qrPath: QR_PATH },
    (evt) => {
      if (!evt || typeof evt.type !== "number") return;
      if (evt.type === 0) emit({ event: "qr_generated", image: evt.data && evt.data.image, path: QR_PATH });
      else if (evt.type === 1) emit({ event: "qr_expired" });
      else if (evt.type === 2) emit({ event: "qr_scanned", display_name: evt.data && evt.data.display_name });
      else if (evt.type === 3) emit({ event: "qr_declined" });
      else if (evt.type === 4) gotLoginInfo = evt.data; // GotLoginInfo: {cookie, imei, userAgent}
    }
  );
  // Persist cookies for future non-interactive connects (session-state semantics).
  // imei/userAgent come from the GotLoginInfo callback event (type 4) — api.ctx.imei
  // is not reliably set at this point in zca-js 2.1.2.
  try {
    const info = gotLoginInfo || {};
    const uin = String((api.ctx && api.ctx.uin) || "");
    const creds = {
      imei: String(info.imei || ""),
      userAgent: String(info.userAgent || ""),
      cookie: info.cookie || JSON.parse(JSON.stringify(api.ctx.cookieJar.toJSON ? api.ctx.cookieJar.toJSON() : api.ctx.cookieJar)),
      uin,
      createdAt: new Date().toISOString(),
    };
    if (!creds.imei || !creds.cookie) throw new Error("incomplete login info (imei/cookie missing)");
    writeFileAtomic(CRED_PATH, JSON.stringify(creds, null, 2), 0o600);
  } catch (e) {
    emit({ event: "warning", error: "credential persist failed: " + String((e && e.message) || e) });
  }
  return { api, via: "qr" };
}

// id của chính tài khoản từ phiên đăng nhập (zca getOwnId = ctx.uid). Id dạng số vượt 2^53 đã mất chính xác → coi như không có.
function ownIdFrom(a) {
  try {
    const v = a && typeof a.getOwnId === "function" ? a.getOwnId() : "";
    if (typeof v === "number") return Number.isSafeInteger(v) && v > 0 ? String(v) : "";
    const s = String(v || "").trim();
    return /^\d{5,25}$/.test(s) ? s : "";
  } catch (_) {
    return "";
  }
}

async function establishConnection(useQR, listen = true) {
  const result = await loadCredsOrLoginQR(Boolean(useQR));
  api = result.api;
  // fetchAccountInfo lỗi để ownUin rỗng thì mention không ai thấy và tin trợ lý tự gửi bị coi là tin người
  // dùng (tự trả lời chính mình). Dự phòng getOwnId(); vẫn không có id thì connect LỖI để adapter thử lại.
  ownUin = "";
  try {
    const me = await api.fetchAccountInfo();
    ownUin = String((me && me.profile && me.profile.userId) || "");
  } catch (_) {
    ownUin = "";
  }
  if (!ownUin) ownUin = ownIdFrom(api);
  if (!ownUin) {
    api = null;
    throw new Error("login ok but own account id unknown (fetchAccountInfo + getOwnId empty) — will retry");
  }
  // listen=false: one-shot sender (cron `hermes send`). Zalo keeps ONE receive listener per account, so
  // starting another here closes the gateway's listener (code 1000) and messages arriving during its
  // reconnect gap are lost (incident). Text/image sends are plain HTTP and need no listener.
  if (listen) {
    await startListener();
    startKeepAlive();
  }
  writeStatus();
  return result;
}

function isLoginFailure(err) {
  const msg = String((err && err.message) || err || "");
  return /Đăng nhập thất bại|no saved credentials|credentials were explicitly revoked|Missing required params/i.test(msg);
}

function reconnectDelayMs(attempt) {
  return Math.min(Math.max(1, attempt) * 5_000, RECONNECT_MAX_DELAY_MS);
}

function scheduleAutoReconnect(code, reason, delayMs) {
  if (shuttingDown || reconnecting || reconnectTimer) return;
  reconnecting = true;
  reconnectAttempts += 1;
  const delay = delayMs || reconnectDelayMs(reconnectAttempts);
  emit({ event: "reconnecting", attempt: reconnectAttempts, delay_ms: delay, code, reason: String(reason || "") });
  reconnectTimer = setTimeout(async () => {
    reconnectTimer = null;
    try {
      try { if (listener) listener.stop(); } catch (_) {}
      listener = null;
      api = null;
      // gateway luôn nối lại kèm listener; listener TẠM của script (mở khi gateway không sống) bị gateway vừa restart đá thì
      // chỉ nối lại kèm listener khi gateway vẫn không sống — nếu không là đá qua lại ("listener closed" mỗi 12 giây)
      await establishConnection(false, sidecarRole === "gateway" || !gatewayAlive());
      loginFailReported = false;
      emit({ event: "reconnected", attempt: reconnectAttempts });
    } catch (error) {
      reconnecting = false;
      const msg = String((error && error.message) || error);
      if (isAuthFailure(error)) {   // cookie hết hạn / bị thu hồi: thử nữa vô ích — báo để quét QR lại
        emit({ event: "auth_failure", error: `reconnect attempt ${reconnectAttempts}: ${msg}` });
        return;
      }
      emit({ event: "warning", error: `reconnect attempt ${reconnectAttempts} failed: ${msg}` });
      if (isLoginFailure(error)) {   // phiên / tệp đăng nhập hỏng: báo một lần mỗi đợt, thử lại thưa (không bỏ cuộc)
        if (!loginFailReported) {
          loginFailReported = true;
          emit({ event: "login_failed", error: `reconnect attempt ${reconnectAttempts}: ${msg}` });
        }
        scheduleAutoReconnect(code, reason, LOGIN_RETRY_MS);
        return;
      }
      scheduleAutoReconnect(code, reason);
    }
  }, delay);
  if (reconnectTimer.unref) reconnectTimer.unref();
}

function threadType(t) { return String(t || "user") === "group" ? ThreadType.Group : ThreadType.User; }

// fetch cho zca-js (tuỳ chọn `polyfill`): lệnh TẢI FILE (…/upload) có hạn `ms`; hết hạn ném lỗi mã UPLOAD_HTTP_TIMEOUT. API khác giữ
// nguyên (không gắn hạn). Bên gọi đã có signal → không đè. ms = 0 → tắt.
function makeTimedFetch(original, ms) {
  return (url, opts) => {
    let isUpload = false;
    try { isUpload = /\/upload$/.test(new URL(String(url)).pathname); } catch (_) { /* URL lạ → coi như API thường */ }
    if (!isUpload || !(ms > 0) || (opts && opts.signal)) return original(url, opts);
    const ac = new AbortController();
    const timer = setTimeout(() => {
      const e = new Error(`UPLOAD_HTTP_TIMEOUT ${Math.round(ms / 1000)}s — máy chủ file Zalo không trả lời lệnh tải`);
      e.code = "UPLOAD_HTTP_TIMEOUT";
      ac.abort(e);
    }, ms);
    return Promise.resolve(original(url, Object.assign({}, opts, { signal: ac.signal })))
      .catch((e) => { throw (ac.signal.aborted && ac.signal.reason) || e; })
      .finally(() => clearTimeout(timer));
  };
}

function isUploadTimeout(e) {
  return Boolean(e && (e.code === "UPLOAD_HTTP_TIMEOUT" || (e.cause && e.cause.code === "UPLOAD_HTTP_TIMEOUT")
    || /UPLOAD_HTTP_TIMEOUT/.test(String(e.message || ""))));
}

// Gửi file: hết hạn ở chặng TẢI HTTP = tin chưa gửi (zca-js chỉ gửi tin sau khi mọi đoạn tải xong) → thử lại đúng MỘT lần. Lỗi khác
// (giới hạn tốc độ, mất kết nối, chờ file_done) KHÔNG thử lại ở đây — O-1 / O-4 giữ nguyên.
async function sendFileWithRetry(sendCall, trace) {
  try {
    return await sendCall();
  } catch (e) {
    if (!isUploadTimeout(e)) throw e;
    trace(`send_attachment thử lại sau hết hạn tải HTTP: ${String(e.message || e).slice(0, 120)}`);
  }
  try {
    return await sendCall();
  } catch (e) {
    if (!isUploadTimeout(e)) throw e;
    const failure = new Error(`UPLOAD_HTTP_TIMEOUT hai lần — chưa gửi file (máy chủ file Zalo không trả lời): ${String(e.message || e).slice(0, 120)}`);
    failure.code = "UPLOAD_HTTP_TIMEOUT";
    throw failure;
  }
}

function withTimeout(promise, ms, message) {
  let timer = null;
  const timeoutPromise = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(message())), ms);
  });
  return Promise.race([promise, timeoutPromise]).finally(() => clearTimeout(timer));
}

// Tranh chấp file_done: Zalo báo websocket file_done 220 ms sau khi tải — TRƯỚC khi zca-js đăng ký hàm chờ
// ctx.uploadCallbacks.set(fileId) -> listener get() không thấy, bỏ; hàm chờ đăng ký sau chờ mãi. Giữ file_done về sớm (chưa ai
// nhận) 5 phút; set() cho mã đã về thì gọi bù ngay. Mỗi kết nối có ctx mới -> vá lại trong startListener.
function patchUploadRace(ctx, listener) {
  const cbs = ctx && ctx.uploadCallbacks;
  if (!cbs || typeof cbs.set !== "function" || typeof cbs.get !== "function" || !listener || typeof listener.on !== "function") return;
  if (!cbs.__ecoRace) {
    const st = { som: new Map(), daNhan: new Set(), listeners: new Set() };
    const originalGet = cbs.get.bind(cbs);
    const originalSet = cbs.set.bind(cbs);
    cbs.get = (k) => {
      const v = originalGet(k);
      if (v) st.daNhan.add(String(k));
      return v;
    };
    cbs.set = (k, v, ttl) => {
      const e = st.som.get(String(k));
      if (e && typeof v === "function") {
        st.som.delete(String(k));
        setImmediate(() => v(e.data));
        return cbs;
      }
      return originalSet(k, v, ttl);
    };
    cbs.__ecoRace = st;
  }
  const st = cbs.__ecoRace;
  if (st.listeners.has(listener)) return;
  st.listeners.add(listener);
  listener.on("upload_attachment", (d) => {
    const id = String(d && d.fileId);
    if (st.daNhan.delete(id)) return;   // đã có hàm chờ nhận rồi
    const now = Date.now();
    st.som.set(id, { data: d, at: now });
    for (const [k, e] of st.som) if (now - e.at > 300_000) st.som.delete(k);
  });
}

function attachStage(ctx) {
  const cb = ctx && ctx.uploadCallbacks;
  if (!cb || typeof cb.size !== "number") return "chặng không rõ";
  return cb.size > 0 ? `tải HTTP xong, đang chờ websocket file_done (${cb.size} file)` : "chưa xong tải lên HTTP";
}

// Bốn lệnh ĐỌC của giám sát nhóm: chỉ gọi lệnh đọc của zca-js. Lệnh quét luôn lấy số MỚI — bỏ bản nhớ 10 phút của cachedInfo (không bao giờ tự
// xoá) ở khoá `scan:…` trước và sau lệnh — nhưng vẫn xếp trong CÙNG hàng đợi giãn cách (≥ 1,5 giây giữa hai lệnh Zalo, lùi khi bị giới hạn tốc độ).
const SCAN_BATCH_MAX = 50;
async function scanInfo(key, fetcher) {
  infoCache.delete(key);
  try {
    return await cachedInfo(key, fetcher);
  } finally {
    infoCache.delete(key);
  }
}

/** list_groups · group_info_batch · group_members · pending_members. Lỗi nào cũng trả { ok:false, error, code? } — không ném ra ngoài handle()
 *  (pending_members: tài khoản không phải phó nhóm thì zca-js báo lỗi quyền, mã 166). */
async function groupReadCommand(req) {
  if (!api && !(await waitApi())) return { ok: false, error: "not connected" };   // L-6
  const a = api;
  try {
    switch (req.op) {
      case "list_groups":
        return { ok: true, ids: groupIds(await scanInfo("scan:list_groups", () => a.getAllGroups())) };
      case "group_info_batch": {
        const ids = checkIds(req.ids, SCAN_BATCH_MAX, "ids");
        return { ok: true, groups: groupsFromInfo(await scanInfo(`scan:info:${ids.join(",")}`, () => a.getGroupInfo(ids))) };
      }
      case "group_members": {
        const ids = checkIds(req.ids, SCAN_BATCH_MAX, "ids");
        return { ok: true, profiles: memberProfiles(await scanInfo(`scan:members:${ids.join(",")}`, () => a.getGroupMembersInfo(ids))) };
      }
      default: {   // pending_members
        const id = checkIds([req.thread_id], 1, "thread_id")[0];
        return { ok: true, users: pendingMembers(await scanInfo(`scan:pending:${id}`, () => a.getPendingGroupMembers(id))) };
      }
    }
  } catch (e) {
    const failure = { ok: false, error: String((e && e.message) || e), auth_failure: isAuthFailure(e) };
    if (e && e.code != null) failure.code = e.code;
    return failure;
  }
}

// THẢ CẢM XÚC lên một tin ("thả 👍 vào đúng tin giao việc thay cho gửi một tin 👍"). Tên cảm xúc → khoá Reactions của
// zca-js lấy từ cam-xuc.json (nguồn duy nhất, adapter đọc cùng tệp). Thiếu / hỏng tệp → lệnh react báo lỗi, các lệnh khác không ảnh hưởng.
function loadReactionTable() {
  try {
    return JSON.parse(fs.readFileSync(path.join(__dirname, "cam-xuc.json"), "utf8")).cam_xuc || {};
  } catch (e) {
    emit({ event: "warning", error: "cam-xuc.json không đọc được — không thả cảm xúc: " + String((e && e.message) || e).slice(0, 120) });
    return {};
  }
}
const REACTION_TABLE = loadReactionTable();
const REACT_TIMEOUT_MS = 20_000;

/** Kiểm lệnh react: mã số (chuỗi chữ số) + tên trong bảng. Trả { icon, dest } hoặc { loi }. */
function reactCommand(req) {
  const isDigits = (v) => /^\d{1,25}$/.test(String(v == null ? "" : v));
  if (!isDigits(req.thread_id) || !isDigits(req.msg_id) || !isDigits(req.cli_msg_id)) return { loi: "react: thread_id / msg_id / cli_msg_id phải là mã số" };
  const reaction = Object.prototype.hasOwnProperty.call(REACTION_TABLE, String(req.icon)) ? REACTION_TABLE[String(req.icon)] : null;
  const icon = reaction && Reactions ? Reactions[reaction.zca] : undefined;
  if (!icon) return { loi: `react: cảm xúc "${String(req.icon).slice(0, 20)}" không có trong cam-xuc.json / zca-js` };
  return { icon, dest: { data: { msgId: String(req.msg_id), cliMsgId: String(req.cli_msg_id) }, threadId: String(req.thread_id), type: threadType(req.type) } };
}

// ĐỔI ẢNH ĐẠI DIỆN NHÓM: một nhóm / lệnh, đi qua chính kết nối gateway (không đăng nhập lần hai). Kiểm + gọi Zalo ở
// lõi scripts/group-avatar-core.js (nơi duy nhất có lệnh đổi ảnh nhóm): mã nhóm số, ảnh PNG / JPEG dưới ZALO_USER_ALLOWED_UPLOAD_DIRS, nhóm
// chỉ giám sát không đụng; xếp cổng gửi chung; không thử lại (hết giờ có thể đã đổi). Thiếu tệp lõi → lệnh báo lỗi, lệnh khác không ảnh hưởng.
const AVATAR_TIMEOUT_MS = 60_000;
const AVATAR_VERIFY_MS = Math.max(0, Number(process.env.ZALO_USER_AVATAR_VERIFY_MS || 1500));
async function changeGroupAvatarCommand(req) {
  let core;
  try { core = require(path.join(__dirname, "..", "scripts", "group-avatar-core.js")); } catch (e) {
    return { ok: false, error: "change_group_avatar: thiếu scripts/group-avatar-core.js" };
  }
  const isFile = (p) => { try { return fs.statSync(p).isFile(); } catch (_) { return false; } };
  const { di, tuChoi } = core.checkJobs([{ chat_id: req.thread_id, anh: req.path }],
    { roots: ALLOWED_UPLOAD_ROOTS, isFile, monitorReason: (id) => monitorBlock({ thread_id: id, type: "group" }) });
  if (!di.length) return { ok: false, error: tuChoi[0].loi };
  if (!api && !(await waitApi())) return { ok: false, error: "not connected" };   // L-6
  try {
    await sendGate.pass(sendGate.deadline());
    const r = await withTimeout(core.changeAvatars(api, di, { gapMs: 0, verifyDelayMs: AVATAR_VERIFY_MS, readFile: (p) => fs.readFileSync(p) }),
      AVATAR_TIMEOUT_MS, () => `change_group_avatar timeout ${AVATAR_TIMEOUT_MS / 1000}s`);
    const x = r.ket_qua[0];
    emit({ event: "trace", msg: `change_group_avatar thread=${di[0].chat_id} ok=${x.ok} doi_that=${x.doi_that} ${x.loi || ""}`.trim() });
    return x.ok ? { ok: true, doi_that: x.doi_that, avt_truoc: x.avt_truoc, avt_sau: x.avt_sau } : { ok: false, error: x.loi };
  } catch (e) {
    if (noteRateLimit(rateLimit, e)) sendGate.hit(SEND_RL_BACKOFF_MS[0]);
    return { ok: false, error: String((e && e.message) || e), timeout: /timeout/i.test(String((e && e.message) || e)), auth_failure: isAuthFailure(e) };
  }
}

async function handle(req) {
  switch (req.op) {
    case "connect": {
      if (api) return { ok: true, already: true };
      if (connecting) return { ok: false, error: "connect in progress" };
      connecting = true;
      try {
        sidecarRole = req.role === "gateway" ? "gateway" : "";
        const res = await establishConnection(Boolean(req.qr), wantListener(req, gatewayAlive()));
        if (sidecarRole === "gateway") checkBigintOnConnect();
        return { ok: true, self: { uin: ownUin, via: res.via } };
      } finally {
        connecting = false;
      }
    }
    case "send": {
      if (!api && !(await waitApi())) return { ok: false, error: "not connected" };   // L-6
      try {
        const rules = guardRules();
        const blockReason = groupGuard(req, [], req.message, rules);
        if (blockReason || rules.nhom[String(req.thread_id)]) guardLog(req, [], blockReason);
        if (blockReason) return { ok: false, error: blockReason };
        const monitorReason = monitorBlock(req);
        if (monitorReason) return { ok: false, error: monitorReason };
        const converted = markdownToZalo(req.message);
        const content = { msg: converted.text };
        if (converted.styles.length) content.styles = converted.styles;
        // Tag: token `<@UID:Tên>` trong chữ (markdownToZalo tính vị trí trên chữ đã bỏ ký hiệu) + req.mentions nếu bên gọi đưa sẵn.
        // zca-js chỉ gắn tag cho tin NHÓM; tin riêng chỉ còn chữ "@Tên".
        const tags = [...(converted.mentions || []), ...(Array.isArray(req.mentions) ? req.mentions : [])];
        if (tags.length) content.mentions = tags;
        attachQuote(req, content);
        const sendOnce = () => sendWithRateLimitRetry(
          () => (api ? api.sendMessage(content, String(req.thread_id), threadType(req.type)) : Promise.reject(new Error("not connected"))),
          sendGate, isRateLimitError, SEND_RL_BACKOFF_MS, (e, i) => {
            noteRateLimit(rateLimit, e);   // lần sẽ gửi lại; lần hỏng cuối đếm ở catch
            emit({ event: "warning", error: `O-4 Zalo giới hạn tốc độ gửi — nghỉ ${SEND_RL_BACKOFF_MS[i] / 1000} giây rồi gửi lại (lần ${i + 1}): ${String((e && e.message) || e).slice(0, 160)}` });
          });
        let r;
        try {
          r = await sendOnce();
        } catch (e) {
          // Zalo từ chối GÓI TAG / TRÍCH (lỗi dữ liệu, không phải giới hạn tốc độ / mạng) ⇒ gửi lại MỘT lần không tag, không trích: tin
          // vẫn tới, chỉ mất thông báo / khung trích. Lỗi mạng / hết giờ thì KHÔNG gửi lại (tin có thể đã tới — tránh tin đôi).
          if (!(content.mentions || content.quote) || !isRetryableTagError(e)) throw e;
          emit({ event: "warning", error: `Zalo từ chối ${content.quote ? "trích / " : ""}tag (${String((e && e.message) || e).slice(0, 120)}) — gửi lại không tag, không trích` });
          delete content.mentions;
          delete content.quote;
          r = await sendOnce();
        }
        const msg = r && r.message ? r.message : null;
        const msgId = msg ? String(msg.msgId || "") : null;
        recordOutboundStatus(req, msgId, "text");
        recordLedger("send", req, r, []);
        return { ok: true, msg_id: msgId, msg_ids: outboundMsgIds(r) };
      } catch (e) {
        noteRateLimit(rateLimit, e);   // U-2
        noteSendError(sendErrors, e, "text");   // O-4
        return { ok: false, error: String((e && e.message) || e), auth_failure: isAuthFailure(e) };
      }
    }
    case "send_attachment": {
      if (!api && !(await waitApi())) return { ok: false, error: "not connected" };   // L-6
      try {
        const paths = (Array.isArray(req.paths) ? req.paths : [req.path]).filter(Boolean).map(assertAllowedUploadPath);
        if (!paths.length) return { ok: false, error: "attachment path required" };
        const blockReason = groupGuard(req, paths, req.caption, guardRules());
        guardLog(req, paths, blockReason);
        if (blockReason) return { ok: false, error: blockReason };
        const monitorReason = monitorBlock(req);
        if (monitorReason) return { ok: false, error: monitorReason };
        // Không giữ listener (script tạm) + file không phải ảnh: gateway sống -> nhờ gateway gửi (không đá listener của nó);
        // gateway không sống -> mở listener tạm ngay tại đây (không có gì để đá). Tiến trình gateway luôn có listener -> gửi thẳng.
        if (!listener && needsListener(paths)) {
          if (gatewayAlive()) return await forwardViaOutbox(req, paths);
          await startListener();
        }
        const content = { msg: String(req.caption || ""), attachments: paths };
        const ctx = typeof api.getContext === "function" ? api.getContext() : null;
        // sau lỗi giới hạn, file cũng xếp hàng (không gửi lại file trong sidecar). Hạn chót riêng 40 giây: adapter chờ
        // file 180 giây gồm cả thời gian tải lên — không dùng hạn 110 giây của tin chữ
        await sendGate.pass(Date.now() + SEND_GATE_FILE_WAIT_MS);
        const t0 = Date.now();
        emit({ event: "trace", msg: `send_attachment bắt đầu thread=${req.thread_id} files=${paths.map((p) => path.basename(p)).join(",")}` });
        const r = await withTimeout(
          sendFileWithRetry(() => api.sendMessage(content, String(req.thread_id), threadType(req.type)),
            (msg) => emit({ event: "trace", msg })),
          ATTACH_TIMEOUT_MS,
          () => `attachment timeout ${Math.round(ATTACH_TIMEOUT_MS / 1000)}s (${attachStage(ctx)}, listener ${listenerOnline ? "online" : "offline"})`,
        );
        emit({ event: "trace", msg: `send_attachment xong ${Date.now() - t0}ms thread=${req.thread_id}` });
        const msgId = outboundMsgId(r);
        recordOutboundStatus(req, msgId, "attachment");
        recordLedger("send_attachment", req, r, paths);
        return { ok: true, msg_id: msgId, msg_ids: outboundMsgIds(r) };
      } catch (e) {
        noteRateLimit(rateLimit, e);   // U-2
        noteSendError(sendErrors, e, "attachment");   // O-4
        return { ok: false, error: String((e && e.message) || e), auth_failure: isAuthFailure(e) };
      }
    }
    case "react": {
      // Cùng cổng chặn với gửi chữ: nhóm chỉ giám sát không nhận gì từ trợ lý. KHÔNG thử lại khi lỗi (hết giờ thì có thể đã thả — thả lại
      // là hai lượt). Giới hạn tốc độ: chờ cổng gửi chung như tin chữ, không tự gửi lại.
      const monitorReason = monitorBlock(req);
      if (monitorReason) return { ok: false, error: monitorReason };
      const l = reactCommand(req);
      if (l.loi) return { ok: false, error: l.loi };
      if (!api && !(await waitApi())) return { ok: false, error: "not connected" };   // L-6
      try {
        await sendGate.pass(sendGate.deadline());
        await withTimeout(api.addReaction(l.icon, l.dest), REACT_TIMEOUT_MS, () => `react timeout ${REACT_TIMEOUT_MS / 1000}s`);
        return { ok: true };
      } catch (e) {
        if (noteRateLimit(rateLimit, e)) sendGate.hit(SEND_RL_BACKOFF_MS[0]);   // lệnh gửi sau giãn cách như sau lỗi giới hạn của tin chữ
        noteSendError(sendErrors, e, "react");
        return { ok: false, error: String((e && e.message) || e), timeout: /timeout/i.test(String((e && e.message) || e)), auth_failure: isAuthFailure(e) };
      }
    }
    case "typing": {
      const monitorReason = monitorBlock(req);
      if (monitorReason) return { ok: false, error: monitorReason };
      if (!api) return { ok: false, error: "not connected" };
      try {
        await api.sendTypingEvent(String(req.thread_id), threadType(req.type));
        return { ok: true };
      } catch (e) {
        return { ok: false, error: String((e && e.message) || e), auth_failure: isAuthFailure(e) };
      }
    }
    case "get_group_info": {
      if (!api && !(await waitApi())) return { ok: false, error: "not connected" };   // L-6
      const groupId = String(req.thread_id);
      const info = await cachedInfo(`group:${groupId}`, () => api.getGroupInfo(groupId));
      const map = (info && info.gridInfoMap) || {};
      const groupInfo = map[groupId] || (info && info.groupInfo) || info || {};
      return { ok: true, info: { name: groupInfo.name || groupInfo.groupName || "", member_count: groupInfo.totalMember || null, group_id: groupId } };
    }
    case "change_group_avatar":
      return await changeGroupAvatarCommand(req);
    case "list_groups":
    case "group_info_batch":
    case "group_members":
    case "pending_members":
      return await groupReadCommand(req);
    case "ping":
      return { ok: true, connected: Boolean(api), listener_online: listenerOnline };
    default:
      return { ok: false, error: "unknown op: " + String(req.op) };
  }
}

const rl = readline.createInterface({ input: process.stdin, terminal: false });
rl.on("line", (line) => {
  const s = line.trim();
  if (!s) return;
  let req;
  try { req = JSONbigParse.parse(s); } catch (e) { emit({ ok: false, error: "bad json: " + String(e.message || e) }); return; }
  const requestId = req.request_id == null ? null : String(req.request_id);
  handle(req)
    .then((r) => emit({ ...r, request_id: requestId }))
    .catch((e) => emit({
      ok: false,
      error: String((e && e.message) || e),
      request_id: requestId,
    }));
});
function shutdown() {
  shuttingDown = true;
  stopKeepAlive();
  stopDeafPoll();   // L-10
  try { flushStatusSoon(); } catch (_) {}   // I-2
  if (reconnectTimer) clearTimeout(reconnectTimer);
  reconnectTimer = null;
  try { if (listener) listener.stop(); } catch (_) {}
  // ghi con trỏ ngay (bộ hẹn 1 giây có thể chưa chạy) — lần nối sau hỏi tin cũ từ đúng tin cuối đã thấy
  try { if (listener && cursorTimer) { clearTimeout(cursorTimer); cursorTimer = null; saveCursorFile(OLDMSG_CURSOR_PATH, oldCursor); } } catch (_) {}
}

rl.on("close", () => {
  shutdown();
  process.exit(0);
});
process.on("SIGTERM", () => { shutdown(); process.exit(0); });
// promise bị từ chối không ai bắt (vd callback upload của zca) mặc định GIẾT Node — ghi cảnh báo, sống tiếp
process.on("unhandledRejection", (reason) => {
  emit({ event: "warning", error: "unhandledRejection: " + String((reason && (reason.stack || reason.message)) || reason).slice(0, 500) });
});
