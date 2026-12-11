"use strict";

/**
 * Markdown-to-Zalo style conversion.
 *
 * Adapted from cuongdev/hermes-zalo-plugin at commit
 * 421398d3f2faa9b45533b6fd69db350e66e35d65 (MIT).
 * See THIRD_PARTY_NOTICES.md in the standalone repository.
 */

const FORMAT_RULES = [
  { open: "**", close: "**", style: "b" },
  { open: "__", close: "__", style: "u" },
  { open: "~~", close: "~~", style: "s" },
  { open: "*", close: "*", style: "i" },
  // màu chữ Zalo (zca-js TextStyle) — cảnh báo đỏ in đậm = **[red]…[/red]**
  { open: "[red]", close: "[/red]", style: "c_db342e" },
  { open: "[orange]", close: "[/orange]", style: "c_f27806" },
  { open: "[yellow]", close: "[/yellow]", style: "c_f7b503" },
  { open: "[green]", close: "[/green]", style: "c_15a85f" },
];

function findSpans(text) {
  const spans = [];
  for (const rule of FORMAT_RULES) {
    let cursor = 0;
    while (cursor < text.length) {
      const openAt = text.indexOf(rule.open, cursor);
      if (openAt < 0) break;
      const closeAt = text.indexOf(rule.close, openAt + rule.open.length);
      if (closeAt < 0) break;
      if (closeAt > openAt + rule.open.length) {
        spans.push({
          contentStart: openAt + rule.open.length,
          contentEnd: closeAt,
          style: rule.style,
        });
      }
      cursor = closeAt + rule.close.length;
    }
  }
  const heading = /(^|\n)#{1,6}\s/g;
  let match;
  while ((match = heading.exec(text)) !== null) {
    const contentStart = match.index + match[0].length;
    const newline = text.indexOf("\n", contentStart);
    const contentEnd = newline < 0 ? text.length : newline;
    if (contentEnd > contentStart) {
      spans.push({ contentStart, contentEnd, style: "f_18" });
    }
  }
  return spans.sort((a, b) => a.contentStart - b.contentStart);
}

function syntaxPositions(text) {
  const positions = new Set();
  for (const rule of FORMAT_RULES) {
    let cursor = 0;
    while (cursor < text.length) {
      const openAt = text.indexOf(rule.open, cursor);
      if (openAt < 0) break;
      const closeAt = text.indexOf(rule.close, openAt + rule.open.length);
      if (closeAt < 0) break;
      if (closeAt > openAt + rule.open.length) {
        for (let i = 0; i < rule.open.length; i++) positions.add(openAt + i);
        for (let i = 0; i < rule.close.length; i++) positions.add(closeAt + i);
      }
      cursor = closeAt + rule.close.length;
    }
  }
  const heading = /(^|\n)#{1,6}\s/g;
  let match;
  while ((match = heading.exec(text)) !== null) {
    const markerStart = match.index + (match[1] ? 1 : 0);
    for (let i = markerStart; i < match.index + match[0].length; i++) {
      positions.add(i);
    }
  }
  return positions;
}

// Zalo không hiển thị bảng markdown ("| a | b |" + "|---|" ra nguyên ký tự). Chỉ đổi bảng THẬT —
// dòng tiêu đề có "|" ngay trên một dòng kẻ |---|; mỗi dòng dữ liệu -> "▸ <ô 1> — <tiêu đề 2>: <ô 2> · …".
// Chữ không có dòng kẻ (vd "Số đơn | khu") giữ nguyên.
const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
function tableCells(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}
function tablesToText(source) {
  const lines = source.split("\n");
  const out = [];
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].includes("|") && i + 1 < lines.length && TABLE_RULE.test(lines[i + 1]) && lines[i + 1].includes("-")) {
      const head = tableCells(lines[i]);
      i += 2;
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        const cells = tableCells(lines[i]);
        const rest = cells.slice(1).map((c, j) => (head[j + 1] ? `${head[j + 1]}: ${c}` : c)).filter((x) => x.trim());
        out.push(`▸ ${cells[0]}${rest.length ? " — " + rest.join(" · ") : ""}`);
        i++;
      }
      i--;
      continue;
    }
    out.push(lines[i]);
  }
  return out.join("\n");
}

// Tag người trong tin GỬI ĐI (trợ lý tag "giống như đang chat trên Zalo"). Cú pháp `<@UID:Tên>` → chữ hiện
// "@Tên" + tag thật. UID = id Zalo (chỉ số, ≥ 6 chữ số ⇒ không có "@All" = -1). Tên không chứa ký hiệu markdown / xuống dòng.
// Dùng ":" chứ không "|" — "|" là ranh giới cột của bộ đổi bảng (cả bản Python _tables_to_text lẫn bản JS).
const MENTION_RE = /<@(\d{6,25}):([^<>:\r\n*_~\[\]]{1,60})>/g;
const MENTION_MAX = 20;   // trần tag mỗi tin — token thứ 21 trở đi chỉ còn chữ "@Tên" (chống tag hàng loạt)

function mentionTokens(text) {
  const out = [];
  let m;
  MENTION_RE.lastIndex = 0;
  while ((m = MENTION_RE.exec(text)) !== null) {
    if (!m[2].trim()) continue;
    out.push({ at: m.index, uid: m[1], name: m[2], end: m.index + m[0].length });
  }
  return out;
}

// Token THẢ CẢM XÚC `<react:TÊN>` / `<react:TÊN:MSG_ID>` do adapter.py thực hiện rồi bỏ khỏi chữ. Đây là lớp chặn thứ hai:
// token lọt tới sidecar theo đường gửi khác (outbox, `hermes send`) thì bỏ, không bao giờ hiện nguyên văn trong nhóm. Cùng luật với
// _REACT_TOKEN_RE của adapter.py.
const REACT_RE = /<react:[a-z_]{2,20}(?::\d{6,25})?>/g;

function markdownToZalo(markdown) {
  const source = tablesToText(String(markdown || "").replace(REACT_RE, ""));
  if (!source) return { text: "", styles: [] };

  const syntax = syntaxPositions(source);
  const tokens = mentionTokens(source);
  for (const t of tokens) {
    syntax.add(t.at);                                                        // "<"
    for (let i = t.at + 2; i < t.at + 3 + t.uid.length; i++) syntax.add(i);  // "UID:" (giữ "@" và tên)
    syntax.add(t.end - 1);                                                   // ">"
  }
  const originalToClean = new Map();
  const clean = [];
  for (let i = 0; i < source.length; i++) {
    if (!syntax.has(i)) {
      originalToClean.set(i, clean.length);
      clean.push(source[i]);
    }
  }

  const styles = [];
  for (const span of findSpans(source)) {
    let start = null;
    let end = null;
    for (let i = span.contentStart; i < span.contentEnd; i++) {
      if (!originalToClean.has(i)) continue;
      const cleanIndex = originalToClean.get(i);
      if (start === null) start = cleanIndex;
      end = cleanIndex + 1;
    }
    if (start !== null && end > start) {
      styles.push({ start, len: end - start, st: span.style });
    }
  }
  const result = { text: clean.join(""), styles };
  const mentions = [];
  for (const t of tokens.slice(0, MENTION_MAX)) {
    const pos = originalToClean.get(t.at + 1);                    // "@"
    const last = originalToClean.get(t.end - 2);                  // ký tự cuối của tên
    if (pos === undefined || last === undefined) continue;
    mentions.push({ pos, len: last + 1 - pos, uid: t.uid });
  }
  if (mentions.length) result.mentions = mentions;
  return result;
}

module.exports = { markdownToZalo, tablesToText, MENTION_MAX, REACT_RE };
