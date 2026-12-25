"use strict";
// Vòng đời kết nối của sidecar dưới mạng chập chờn:
// mất mạng > 5 lần thử (~75 giây) KHÔNG được thành "cần quét QR" — lỗi không phải xác thực thì thử lại mãi, cách ≤ 60 giây;
// chỉ lỗi xác thực thật (401/403) mới dừng.
// fetchAccountInfo lỗi lúc đăng nhập KHÔNG được để id của chính trợ lý rỗng (rỗng → @trợ lý không ai thấy, tin trợ lý tự gửi bị
// coi là tin người dùng → nhóm ambient tự trả lời chính mình). Dự phòng getOwnId(); không có id thì connect báo lỗi.
// một tin dài (văn bản + trích dẫn) không được làm dòng stdout phình quá cỡ — cắt chữ trước khi phát.
// không hỏi registry.npmjs.org trước mỗi lần đăng nhập (checkUpdate:false).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "..", "sidecar", "sidecar.js"), "utf8");
function lay(name, required = true) {
  let s = source.indexOf(`\nasync function ${name}(`);
  if (s === -1) s = source.indexOf(`\nfunction ${name}(`);
  if (s === -1 && !required) return "";
  assert.notEqual(s, -1, `thiếu hàm ${name} trong sidecar.js`);
  const end = source.indexOf("\n}\n", s);
  return source.slice(s, end + 2);
}
function hang(name, fallback) {
  const m = source.match(new RegExp(`\\nconst ${name} = ([^;]+);`));
  return m ? m[1] : fallback;
}

// ---- tự nối lại ---------------------------------------------------------------------------------------------------
function moNoiLai(establish) {
  const timers = [];
  const events = [];
  const f = new Function("deps", `
    let shuttingDown = false, reconnecting = false, reconnectTimer = null, reconnectAttempts = 0;
    let listener = null, api = {}, sidecarRole = "gateway";
    const MAX_RECONNECT_ATTEMPTS = 5;
    const RECONNECT_MAX_DELAY_MS = ${hang("RECONNECT_MAX_DELAY_MS", "60000")};
    const LOGIN_RETRY_MS = ${hang("LOGIN_RETRY_MS", "0")};
    let loginFailReported = false;
    const { emit, setTimeout, establishConnection, gatewayAlive } = deps;
    ${lay("isAuthFailure")}
    ${lay("isLoginFailure", false)}
    ${lay("reconnectDelayMs", false)}
    ${lay("scheduleAutoReconnect")}
    // listenerOk: việc startListener làm khi listener mở lại (hạ cờ đang nối lại, đếm lại từ đầu)
    return { scheduleAutoReconnect, listenerOk: () => { reconnecting = false; reconnectAttempts = 0; } };`);
  const h = f({
    emit: (e) => events.push(e),
    setTimeout: (fn, ms) => { const t = { fn, ms, unref() {} }; timers.push(t); return t; },
    establishConnection: establish,
    gatewayAlive: () => true,
  });
  return { h, timers, events };
}

(async () => {
  // a. mất mạng lâu: 15 lần đăng nhập lại hỏng "fetch failed" rồi mạng về
  let lan = 0;
  const a = moNoiLai(async () => { lan += 1; if (lan <= 15) throw new Error("fetch failed"); });
  a.h.scheduleAutoReconnect(1006, "abnormal");
  for (let i = 0; i < 16; i += 1) {
    assert.equal(a.timers.length, i + 1, `lần ${i + 1}: phải hẹn giờ thử lại (đang có ${a.timers.length}); sự kiện: ${JSON.stringify(a.events.slice(-2))}`);
    await a.timers[i].fn();
  }
  const bocuoc = a.events.filter((e) => e.event === "auth_failure");
  assert.deepEqual(bocuoc, [], "mất mạng KHÔNG được báo auth_failure (bỏ cuộc → cần quét QR dù cookie còn tốt)");
  assert.ok(a.events.some((e) => e.event === "reconnected"), "mạng về thì phải nối lại được");
  const tre = a.timers.map((t) => t.ms);
  assert.ok(Math.max(...tre) <= 60_000, `khoảng chờ tối đa 60 giây, có ${Math.max(...tre)}`);
  assert.equal(tre[15], 60_000, "sau nhiều lần hỏng, khoảng chờ chạm trần 60 giây");
  assert.ok(tre[0] <= 5_000, "lần đầu thử lại nhanh");
  const canhBao = a.events.filter((e) => e.event === "warning" && /reconnect/.test(e.error));
  assert.equal(canhBao.length, 15, "mỗi lần hỏng phải có một cảnh báo (adapter đưa lên WARNING)");
  console.log(`PASS L-4 mất mạng 15 lần: không bỏ cuộc, chờ ${tre.slice(0, 4).join("/")}…${tre[15]} ms, mạng về thì nối lại`);

  // b. lỗi xác thực THẬT khi nối lại → dừng, báo auth_failure, không hẹn giờ nữa
  let lan2 = 0;
  const b = moNoiLai(async () => {
    lan2 += 1;
    if (lan2 < 3) throw new Error("fetch failed");
    const e = new Error("401 unauthorized: session expired"); e.code = 401; throw e;
  });
  b.h.scheduleAutoReconnect(1006, "abnormal");
  for (let i = 0; i < 3; i += 1) await b.timers[i].fn();
  assert.equal(b.timers.length, 3, "lỗi xác thực thật thì KHÔNG hẹn giờ thử lại");
  assert.equal(b.events.filter((e) => e.event === "auth_failure").length, 1, "lỗi xác thực thật phải báo auth_failure một lần");
  console.log("PASS L-4 lỗi xác thực thật (401) khi nối lại: dừng và báo auth_failure");

  // c. phiên đăng nhập hỏng khi nối lại ("Đăng nhập thất bại" của zca-js, rồi tệp đăng nhập bị dời đi): trước đây chỉ là cảnh báo mỗi
  // phút — trạng thái nền tảng vẫn "connected", không ai biết. Nay: login_failed MỘT lần mỗi đợt, thử lại thưa, KHÔNG bỏ cuộc (tệp đăng
  // nhập mới ghi vào đúng chỗ thì lần thử sau nối được, không cần khởi động lại).
  let lan3 = 0;
  const c = moNoiLai(async () => {
    lan3 += 1;
    if (lan3 <= 3) throw new Error("Đăng nhập thất bại");
    if (lan3 <= 5) throw new Error("no saved credentials and QR login not requested");
  });
  c.h.scheduleAutoReconnect(1006, "");
  for (let i = 0; i < 6; i += 1) await c.timers[i].fn();
  const hong = c.events.filter((e) => e.event === "login_failed");
  assert.equal(hong.length, 1, `một đợt hỏng đăng nhập = một login_failed, có ${hong.length}`);
  assert.match(hong[0].error, /Đăng nhập thất bại/);
  assert.equal(c.events.filter((e) => e.event === "auth_failure").length, 0, "hỏng đăng nhập không dừng vòng nối lại");
  assert.ok(c.events.some((e) => e.event === "reconnected"), "tệp đăng nhập mới → nối lại được ở lần thử sau");
  const thua = c.timers.slice(1).map((t) => t.ms);
  assert.ok(thua.every((ms) => ms >= 30_000), `sau lỗi đăng nhập phải thử lại thưa (≥ 30 giây), có ${thua.join("/")}`);
  assert.ok(c.events.filter((e) => e.event === "warning").length === 5, "mỗi lần hỏng vẫn có một cảnh báo");
  c.h.listenerOk();
  lan3 = 0;
  c.h.scheduleAutoReconnect(1006, "");
  await c.timers[6].fn();
  assert.equal(c.events.filter((e) => e.event === "login_failed").length, 2, "nối được rồi hỏng lại = đợt mới, báo lại");
  console.log(`PASS L-4b hỏng đăng nhập khi nối lại: login_failed một lần / đợt, thử lại thưa ${thua[0]} ms, không bỏ cuộc`);

  // ---- id của chính trợ lý ------------------------------------------------------------------------------------------
  function moKetNoi(fakeApi) {
    const f = new Function("deps", `
      let api = null, ownUin = "";
      const { loadCredsOrLoginQR, startListener, startKeepAlive, writeStatus } = deps;
      ${lay("ownIdFrom", false)}
      ${lay("establishConnection")}
      return { establishConnection, st: () => ({ api, ownUin }) };`);
    return f({
      loadCredsOrLoginQR: async () => ({ api: fakeApi, via: "cookies" }),
      startListener: async () => {},
      startKeepAlive: () => {},
      writeStatus: () => {},
    });
  }
  const UIN = "800000000000000339";
  const k1 = moKetNoi({ fetchAccountInfo: async () => { throw new Error("fetch failed"); }, getOwnId: () => UIN });
  await k1.establishConnection(false, false);
  assert.equal(k1.st().ownUin, UIN, "fetchAccountInfo lỗi → phải lấy id từ getOwnId() (ctx.uid có ngay sau đăng nhập)");
  const k2 = moKetNoi({ fetchAccountInfo: async () => ({ profile: { userId: UIN } }), getOwnId: () => "" });
  await k2.establishConnection(false, false);
  assert.equal(k2.st().ownUin, UIN);
  const k3 = moKetNoi({ fetchAccountInfo: async () => { throw new Error("fetch failed"); }, getOwnId: () => 800000000000000339 });
  await assert.rejects(k3.establishConnection(false, false), /own|id/i,
    "id dạng số vượt 2^53 là id hỏng (mất chính xác) → không được dùng; không có id thì connect phải báo lỗi");
  assert.equal(k3.st().api, null, "connect lỗi thì không giữ api dở dang");
  const k4 = moKetNoi({ fetchAccountInfo: async () => ({}), getOwnId: () => "" });
  await assert.rejects(k4.establishConnection(false, false), /own|id/i, "không biết id của chính mình → connect lỗi (adapter thử lại)");
  console.log("PASS L-5 id của chính trợ lý: dự phòng getOwnId, id hỏng / rỗng thì connect lỗi");

  // ---- chuẩn hoá tin đến --------------------------------------------------------------------------------------
  const norm = new Function("ThreadType", "attachmentFromContent", `
    const ZALO_TIMESTAMP_MS_THRESHOLD = 1e12;
    const MAX_SAFE_ZALO_TIMESTAMP_SECONDS = 1e10;
    const INBOUND_TEXT_MAX = ${hang("INBOUND_TEXT_MAX", "1e9")};
    ${["toNumberId", "toStringValue", "parseStrictFiniteNumber", "resolveInboundTimestamp", "normalizeMessageContent", "extractMentions",
      "wasExplicitlyMentioned", "resolveGroupName", "quoteAttachInfo"].map((n) => lay(n)).join("\n")}
    ${lay("clipText", false)}
    ${lay("normalizeInbound")}
    return normalizeInbound;`)({ User: 0, Group: 1 }, require("../sidecar/group-monitor.js").attachmentFromContent);
  const tuGui = norm({ type: 1, isGroup: true, isSelf: true, data: { uidFrom: UIN, idTo: "8000000000000000314", msgId: "1", content: "báo cáo", ts: "1760000000000" } }, "");
  assert.equal(tuGui.is_self, true, "tin trợ lý tự gửi (zca isSelf) phải là is_self kể cả khi chưa biết id của mình");
  const nguoi = norm({ type: 1, isGroup: true, isSelf: false, data: { uidFrom: "123", idTo: "8000000000000000314", msgId: "2", content: "hỏi", ts: "1760000000000" } }, UIN);
  assert.equal(nguoi.is_self, false);
  const dai = norm({ type: 1, isGroup: true, data: { uidFrom: "123", idTo: "8000000000000000314", msgId: "3", content: "x".repeat(100_000),
    quote: { ownerId: "9", msg: "y".repeat(100_000), cliMsgId: "7" }, ts: "1760000000000" } }, UIN);
  assert.ok(dai.text.length <= 20_100, `chữ tin đến phải cắt (~20.000 ký tự), có ${dai.text.length}`);
  assert.ok(dai.quote.msg.length <= 20_100, `chữ trích dẫn phải cắt, có ${dai.quote.msg.length}`);
  assert.ok(JSON.stringify(dai).length < 64 * 1024, "một tin chuẩn hoá phải dưới 64 KiB");
  console.log(`PASS L-2/L-5 tin đến: is_self theo zca, chữ dài cắt còn ${dai.text.length} ký tự`);

  // ---- L-7 ---------------------------------------------------------------------------------------------------------------
  const soZalo = (source.match(/new Zalo\(\{/g) || []).length;
  const tatUpdate = (source.match(/new Zalo\(\{[^}]*checkUpdate:\s*false/g) || []).length;
  assert.ok(soZalo >= 2 && tatUpdate === soZalo, `mọi new Zalo({...}) phải có checkUpdate:false (${tatUpdate}/${soZalo})`);
  console.log("PASS L-7 không hỏi registry.npmjs.org trước khi đăng nhập");
  console.log("lifecycle tests passed");
})().catch((e) => { console.error(e); process.exit(1); });
