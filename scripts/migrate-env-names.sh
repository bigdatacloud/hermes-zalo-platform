#!/usr/bin/env bash
# Đổi TÊN KHOÁ trong một tệp .env sang tên mới của cầu nối: CHAT_NOIBO_* → WORKCHAT_*, các biến
# dùng chung ZALO_USER_* → CHAT_BRIDGE_*. Giá trị giữ nguyên từng byte (nháy, '=' trong giá trị, dấu cách cuối, CRLF, byte không UTF-8);
# chú thích, dòng trống, tiền tố "export " giữ nguyên.
#
# bash scripts/migrate-env-names.sh <đường tới .env> [--dry-run]
#   (trong container: docker exec -u 10000 hermes bash /opt/data/plugins/zalo-user/scripts/migrate-env-names.sh /opt/data/.env --dry-run)
#
# Bảng đổi tên (khối BEGIN/END RENAMES) SINH TỪ MÃ: chỉ những cặp mà mã Python đọc tên mới trước, tên cũ làm dự phòng (WARNING
# "deprecated env"); tests/test_migrate_env_names.py canh bảng bằng đúng tập cặp đó (AST), trừ các cặp loại có lý do. Tên ZALO_USER_<X>
# mà kênh workchat THỪA HƯỞNG ("inherited env") là tên sống của kênh Zalo — không bao giờ nằm trong bảng.
#
# Cách làm:
#   - Lập kế hoạch trước, không ghi gì. 0 thay đổi → in "0 changed", thoát 0, không sao lưu, không ghi (chạy lại không đổi gì).
#   - Giá trị hiểu theo đúng bộ đọc .env của Hermes (python-dotenv 1.2.2, hermes_cli/env_loader.py): rỗng = `K=`, `K=""`, `K=''`; giá trị
# không nháy bắt đầu bằng '#' (kể cả `K= #x`) LÀ giá trị; ` #...` sau giá trị là chú thích. Dòng cuối cùng của một khoá thắng.
#   - Có cả tên cũ lẫn tên mới → giữ tên mới, bỏ (mọi) dòng tên cũ, in hai tên + "values same|different" (so trong bộ nhớ, không in giá trị).
#   - XUNG ĐỘT → không ghi gì (kể cả bản sao lưu), thoát 10, chỉ nêu tên khoá + việc phải sửa tay:
#       · tên mới RỖNG mà tên cũ có giá trị — lời nhắn nói hôm nay mã đọc tên nào: họ env() (rỗng = chưa đặt) đọc tên CŨ; họ
#         `key in os.environ` của WorkchatAdapter._platform_env (cờ "present" trong bảng) đọc tên MỚI (rỗng);
#       · đổi tên làm đổi cổng quyền của kênh workchat (giá trị ALLOWED_USERS / ALLOW_ALL_USERS mà _authz_env_names chọn, mô phỏng trên
# chính tệp này — biến cùng tên đặt ở nơi khác ngoài tệp không tính);
#       · giá trị mở nháy mà không đóng trên cùng dòng (nhiều dòng hoặc hỏng): dòng "KEY=" bên trong giá trị không phải khoá.
#   - Mã thoát: 0 xong / không có gì đổi · 10 xung đột · 64–66 tham số / tệp · 1 lỗi khác (kể cả "plan failed" khi awk hỏng).
#   - Ghi thật: sao lưu <tệp>.bak-migrate-<UTC> mode 600 (không ghi đè bản sao lưu có sẵn; không sao lưu được thì dừng) → ghi tệp tạm cùng
# thư mục → chép chủ + quyền của tệp gốc (kiểm lại) → đổi tên đè (nguyên tử).
#   - Chỉ in TÊN KHOÁ và số đếm. Không bao giờ in giá trị; xtrace thừa hưởng (SHELLOPTS=xtrace, bash -x) tắt ngay lệnh đầu tiên; giá trị
# không đi qua tham số dòng lệnh (chỉ awk đọc tệp).
# Cần: bash, awk (mawk / gawk), GNU coreutils (stat -c, chown/chmod --reference, mktemp). Chạy được trong container Hermes (uid 10000)
# và trên máy chủ.
set +x   # lệnh ĐẦU TIÊN: xtrace thừa hưởng (SHELLOPTS=xtrace / bash -x) sẽ in giá trị — tắt trước mọi thứ khác
# KHÔNG unset BASH_XTRACEFD: bash ĐÓNG fd đó khi unset (BASH_XTRACEFD=1 → mất stdout). Sau set +x không lệnh nào bật lại xtrace.
set -u
umask 077
export LC_ALL=C

RENAMES=$(cat <<'EOF'
# BEGIN RENAMES
# <tên cũ> <tên mới> [present] — present: mã đọc tên mới theo `key in os.environ` (đặt mà rỗng vẫn thắng tên cũ)
# kênh workchat — tên cũ của kênh (transports/workchat/__init__.py, transport.py, adapter.py; scripts/chuyen_nhom.py)
CHAT_NOIBO_ASSISTANT_NAME               WORKCHAT_ASSISTANT_NAME  present
CHAT_NOIBO_URL                          WORKCHAT_URL
CHAT_NOIBO_BOT_TOKEN                    WORKCHAT_TOKEN
CHAT_NOIBO_HOME_CHANNEL                 WORKCHAT_HOME_CHANNEL  present
CHAT_NOIBO_ALLOWED_USERS                WORKCHAT_ALLOWED_USERS
CHAT_NOIBO_ALLOW_ALL_USERS              WORKCHAT_ALLOW_ALL_USERS
CHAT_NOIBO_ALLOWED_DIRECT_CHATS         WORKCHAT_ALLOWED_DIRECT_CHATS
CHAT_NOIBO_PRIVILEGED_DIRECT_CHATS      WORKCHAT_PRIVILEGED_DIRECT_CHATS
CHAT_NOIBO_GROUP_ADMIN_IDS              WORKCHAT_GROUP_ADMIN_IDS  present
CHAT_NOIBO_SELF_LISTEN                  WORKCHAT_SELF_LISTEN  present
CHAT_NOIBO_STATUS_PATH                  WORKCHAT_STATUS_PATH  present
CHAT_NOIBO_STATE_DIR                    WORKCHAT_STATE_DIR
CHAT_NOIBO_DOI_CHIEU                    WORKCHAT_IDENTITY_MAP
CHAT_NOIBO_ALLOWED_UPLOAD_DIRS          WORKCHAT_ALLOWED_UPLOAD_DIRS
CHAT_NOIBO_RECONCILE_S                  WORKCHAT_RECONCILE_S
CHAT_NOIBO_PING_S                       WORKCHAT_PING_S
CHAT_NOIBO_NEW_CONV_MAX_AGE_S           WORKCHAT_NEW_CONV_MAX_AGE_S
CHAT_NOIBO_HERMES_CONFIG                WORKCHAT_HERMES_CONFIG
# cấu hình dùng chung của cầu nối (core/adapter.py, features/contact_titles.py)
ZALO_USER_TYPING_JOB_MAX_S              CHAT_BRIDGE_TYPING_JOB_MAX_S
ZALO_USER_TYPING_JOB_EVERY_S            CHAT_BRIDGE_TYPING_JOB_EVERY_S
ZALO_USER_TYPING_MIN_GAP_S              CHAT_BRIDGE_TYPING_MIN_GAP_S
ZALO_USER_TYPING_MAX_PER_S              CHAT_BRIDGE_TYPING_MAX_PER_S
ZALO_USER_TYPING_UNADDRESSED            CHAT_BRIDGE_TYPING_UNADDRESSED
ZALO_USER_LOOP_LAG_WARN_S               CHAT_BRIDGE_LOOP_LAG_WARN_S
ZALO_USER_LOOP_LAG_WARMUP_S             CHAT_BRIDGE_LOOP_LAG_WARMUP_S
ZALO_USER_RECOVER_REPLY_MAX_AGE_S       CHAT_BRIDGE_RECOVER_REPLY_MAX_AGE_S
ZALO_USER_GROUP_CONTEXT                 CHAT_BRIDGE_GROUP_CONTEXT
ZALO_USER_GROUP_CONTEXT_SHARED_CHATS    CHAT_BRIDGE_GROUP_CONTEXT_SHARED_CHATS
ZALO_USER_GROUP_CONTEXT_PER_USER_CHATS  CHAT_BRIDGE_GROUP_CONTEXT_PER_USER_CHATS
ZALO_USER_GROUP_BLOCK_EXTRA_RE          CHAT_BRIDGE_GROUP_BLOCK_EXTRA_RE
ZALO_USER_GROUP_BLOCK_FOREIGN_SYMBOL    CHAT_BRIDGE_GROUP_BLOCK_FOREIGN_SYMBOL
ZALO_USER_LOCAL_LETTERS_RE              CHAT_BRIDGE_LOCAL_LETTERS_RE
ZALO_USER_FOREIGN_MIN_WORDS             CHAT_BRIDGE_FOREIGN_MIN_WORDS
ZALO_USER_SYSTEM_SUBJECTS               CHAT_BRIDGE_SYSTEM_SUBJECTS
ZALO_USER_TEMPLATE_PREFIXES             CHAT_BRIDGE_TEMPLATE_PREFIXES
ZALO_USER_RECOVERED_PREFIX              CHAT_BRIDGE_RECOVERED_PREFIX
ZALO_USER_ATTACH_DEDUP_S                CHAT_BRIDGE_ATTACH_DEDUP_S
ZALO_USER_GUARD_NOTE                    CHAT_BRIDGE_GUARD_NOTE
ZALO_USER_OWNER_HOME                    CHAT_BRIDGE_OWNER_HOME
ZALO_USER_TURN_POLICY_PATH              CHAT_BRIDGE_TURN_POLICY_PATH
ZALO_USER_HEARTBEAT_DM_AFTER_MIN        CHAT_BRIDGE_HEARTBEAT_DM_AFTER_MIN
ZALO_USER_HEARTBEAT_DM_TEXT             CHAT_BRIDGE_HEARTBEAT_DM_TEXT
ZALO_USER_CACH_GOI_FILE                 CHAT_BRIDGE_CONTACT_TITLES_FILE
# CỐ Ý KHÔNG đổi (mã đọc cặp này nhưng nơi ngoài plugin còn đọc / ghi đúng tên cũ — EXCLUDED trong tests/test_migrate_env_names.py):
# ZALO_USER_CHAT_TOOLSETS_FILE, ZALO_USER_TYPING_JOB_DIRS, ZALO_USER_PRE_LLM_POLICY_FILE, ZALO_USER_PRIVILEGED_TOOLSETS,
# ZALO_USER_VAI_TRO_DB
# END RENAMES
EOF
)

die() { echo "migrate-env-names: $1" >&2; exit "${2:-1}"; }

FILE=""
DRY=0
for a in "$@"; do
  case $a in
    --dry-run) DRY=1 ;;
    -*) die "unknown option $a (usage: migrate-env-names.sh <path-to-.env> [--dry-run])" 64 ;;
    *) [ -z "$FILE" ] || die "only one file (usage: migrate-env-names.sh <path-to-.env> [--dry-run])" 64; FILE=$a ;;
  esac
done
[ -n "$FILE" ] || die "usage: migrate-env-names.sh <path-to-.env> [--dry-run]" 64
[ -L "$FILE" ] && die "refuse: $FILE is a symlink — pass the real file" 65
[ -f "$FILE" ] || die "refuse: $FILE is not a regular file" 66
[ -r "$FILE" ] || die "refuse: $FILE is not readable" 66

TABLE=$(printf '%s\n' "$RENAMES" | grep -vE '^[[:space:]]*(#|$)')
export MIGRATE_TABLE="$TABLE"   # chỉ tên khoá — không có giá trị nào

# Dòng cuối không có xuống dòng → giữ đúng như vậy.
NOEOL=0
if [ -s "$FILE" ] && [ -n "$(tail -c1 "$FILE")" ]; then NOEOL=1; fi

# Một chương trình awk, hai chế độ: plan (in việc sẽ làm / xung đột + "__COUNT__ n", không ghi) và apply (ghi nội dung mới vào `out`).
# Tệp đọc HAI lượt: lượt 1 ghi nhận khoá nào có mặt + giá trị (trong bộ nhớ, dòng cuối thắng) + dòng mở nháy không đóng; lượt 2 dựng nội dung.
AWK='
function parse(l,   p, rest) {   # → K (khoá) / PRE (tiền tố) / POST (từ ngay sau khoá); 0 nếu không phải dòng KEY=...
  K = ""
  if (!match(l, /^[ \t]*(export[ \t]+)?/)) return 0
  p = RLENGTH; PRE = substr(l, 1, p); rest = substr(l, p + 1)
  if (!match(rest, /^[A-Za-z_][A-Za-z0-9_]*/)) return 0
  K = substr(rest, 1, RLENGTH); POST = substr(rest, RLENGTH + 1)
  if (POST !~ /^[ \t]*=/) { K = ""; return 0 }
  return 1
}
# Giá trị như python-dotenv 1.2.2: bỏ khoảng trắng ngay sau "="; nháy đơn / kép: nội dung tới nháy cùng loại đầu tiên KHÔNG đứng sau "\"
# (OPEN = 1 khi dòng hết mà chưa đóng: giá trị nhiều dòng hoặc hỏng); không nháy: bỏ " #..." (chú thích sau khoảng trắng) + khoảng trắng cuối.
function dval(post,   v, q, i, ch, out) {
  OPEN = 0
  v = substr(post, index(post, "=") + 1); sub(/\r$/, "", v); sub(/^[ \t\f\v]+/, "", v)
  q = substr(v, 1, 1)
  if (q == "\"" || q == "\047") {
    out = ""
    for (i = 2; i <= length(v); i++) {
      ch = substr(v, i, 1)
      if (ch == "\\" && substr(v, i + 1, 1) == q) { out = out ch q; i++; continue }
      if (ch == q) return out
      out = out ch
    }
    OPEN = 1
    return ""
  }
  sub(/[ \t\f\v]+#.*$/, "", v); sub(/[ \t\f\v]+$/, "", v)
  return v
}
function filled(st, vv, k,   s) {   # (os.environ.get(k) or "").strip() khác rỗng
  if (!(k in st)) return 0
  s = vv[k]; gsub(/^[ \t\r\n\f\v]+|[ \t\r\n\f\v]+$/, "", s)
  return s != ""
}
function eff(st, vv, k) { return (k in st) ? ("S" length(vv[k]) ":" vv[k]) : "U" }
# = transports/workchat/adapter.py _authz_env_names: tiền tố danh sách = tiền tố đầu tiên có giá trị; công tắc chỉ lấy từ tiền tố cụ thể
# bằng / hơn tiền tố danh sách; không có thì tên WORKCHAT. Trả giá trị Hermes + adapter thấy (U = chưa đặt).
function authz(st, vv,   i, lp, ap, n) {
  lp = 0
  for (i = 1; i <= 3; i++) if (filled(st, vv, pf[i] "_ALLOWED_USERS")) { lp = i; break }
  n = lp ? lp : 3; ap = 0
  for (i = 1; i <= n; i++) if (filled(st, vv, pf[i] "_ALLOW_ALL_USERS")) { ap = i; break }
  if (!ap) ap = lp ? lp : 1
  if (!lp) lp = 1
  return eff(st, vv, pf[lp] "_ALLOWED_USERS") "|" eff(st, vv, pf[ap] "_ALLOW_ALL_USERS")
}
BEGIN {
  n = split(ENVIRON["MIGRATE_TABLE"], rows, "\n"); m = 0
  for (i = 1; i <= n; i++) {
    c = split(rows[i], f, /[ \t]+/)
    if (c != 2 && !(c == 3 && f[3] == "present")) { print "bad table row " i > "/dev/stderr"; exit 3 }
    if ((f[1] in newof) || (f[2] in oldof)) { print "duplicate table name " f[1] " / " f[2] > "/dev/stderr"; exit 3 }
    m++; olds[m] = f[1]; newof[f[1]] = f[2]; oldof[f[2]] = f[1]; if (c == 3) present[f[2]] = 1
  }
  split("WORKCHAT CHAT_NOIBO ZALO_USER", pf, " ")
  for (i = 1; i <= 3; i++) { az[pf[i] "_ALLOWED_USERS"] = 1; az[pf[i] "_ALLOW_ALL_USERS"] = 1 }
}
FNR == NR {
  total = FNR
  if (parse($0)) {
    seen[K] = 1; val[K] = dval(POST)
    if (OPEN) { nopen++; openmsg[nopen] = "conflict: line " FNR " (" K ") opens a quoted value that does not close on that line (multi-line or broken value); fix by hand" }
  }
  next
}
FNR == 1 && !planned {   # đầu lượt 2: quyết định cho từng cặp
  planned = 1
  nc = nopen
  for (i = 1; i <= nopen; i++) msg[++nm] = openmsg[i]
  for (i = 1; i <= m; i++) {
    o = olds[i]; w = newof[o]
    if (!(o in seen)) continue
    if (!(w in seen)) { act[o] = "rename"; msg[++nm] = (dry ? "would rename " : "rename ") o " -> " w; continue }
    if (val[w] == "" && val[o] != "") {
      nc++
      if (w in present)
        msg[++nm] = "conflict " o " -> " w ": " w " is empty; the code reads " w " (empty) today (set wins); to keep today\047s behaviour delete the " o " line, then rerun"
      else
        msg[++nm] = "conflict " o " -> " w ": " w " is empty; the code reads " o " today (empty = unset); to keep today\047s behaviour delete the " w " line, then rerun"
      continue
    }
    act[o] = "drop"
    msg[++nm] = (dry ? "would drop " : "drop ") o " (" w " already set; values " (val[o] == val[w] ? "same" : "different") ")"
  }
  # Cổng quyền của kênh workchat trước / sau khi đổi (mô phỏng trên chính tệp này): khác nhau → xung đột, nêu các tên cổng quyền bị đổi.
  for (k in az) if (k in seen) { bs[k] = 1; bv[k] = val[k]; as[k] = 1; av[k] = val[k] }
  touched = ""
  for (i = 1; i <= m; i++) {
    o = olds[i]
    if (!(o in act) || !(o in az)) continue
    if (act[o] == "rename") { as[newof[o]] = 1; av[newof[o]] = av[o] }
    delete as[o]; delete av[o]
    touched = touched (touched == "" ? "" : ", ") o " -> " newof[o]
  }
  if (touched != "" && authz(bs, bv) != authz(as, av)) {
    nc++
    msg[++nm] = "conflict " touched ": renaming would change the effective workchat authorization (allowed users / allow-all chosen by _authz_env_names); resolve by hand (e.g. delete an old line that is ignored today), then rerun"
  }
  changes = 0
  for (k in act) changes++
  if (mode == "plan") {
    for (i = 1; i <= nm; i++) print msg[i]
    if (nc) print nc " conflict(s); nothing written"
    print "__COUNT__ " changes
    exit (nc ? 10 : 0)
  }
  if (nc) exit 10
}
{
  line = $0
  if (parse(line) && (K in act)) {
    if (act[K] == "drop") next
    line = PRE newof[K] POST
  }
  printf "%s%s", line, ((FNR == total && noeol) ? "" : "\n") > out
}
'

# Tệp rỗng: awk không vào lượt 2 → không có gì để đổi.
if [ ! -s "$FILE" ]; then
  [ $DRY -eq 1 ] && echo "dry-run: 0 would change" || echo "0 changed"
  exit 0
fi

PLAN=$(awk -v mode=plan -v dry=$DRY -v noeol=$NOEOL -v out=/dev/null "$AWK" "$FILE" "$FILE")
rc=$?
case $rc in 0|10) ;; *) die "plan failed (awk rc=$rc); nothing written" 1 ;; esac
printf '%s\n' "$PLAN" | grep -v '^__COUNT__ ' | grep -v '^$'
[ $rc -eq 10 ] && exit 10
COUNT=$(printf '%s\n' "$PLAN" | sed -n 's/^__COUNT__ //p')
case $COUNT in ''|*[!0-9]*) die "plan failed (no count); nothing written" 1 ;; esac

if [ $DRY -eq 1 ]; then echo "dry-run: $COUNT would change"; exit 0; fi
if [ "$COUNT" -eq 0 ]; then echo "0 changed"; exit 0; fi

# ---- sao lưu (mode 600, không ghi đè bản có sẵn)
BAK="$FILE.bak-migrate-$(date -u +%Y%m%dT%H%M%SZ)"
( set -C; cat "$FILE" > "$BAK" ) 2>/dev/null || die "refuse: cannot create backup $BAK (exists or not writable); nothing written" 1
chmod 600 "$BAK" 2>/dev/null || die "refuse: cannot chmod 600 backup $BAK; nothing written" 1
[ "$(stat -c %a "$BAK")" = 600 ] || die "refuse: backup $BAK is not mode 600; nothing written" 1
cmp -s "$FILE" "$BAK" || die "refuse: backup $BAK differs from $FILE; nothing written" 1
echo "backup $BAK"

# ---- ghi tệp tạm cùng thư mục, chép chủ + quyền, đổi tên đè
DIR=$(dirname "$FILE")
TMP=$(mktemp "$DIR/.migrate-env-XXXXXX") || die "cannot create temp file in $DIR; nothing written (backup kept)" 1
trap 'rm -f "$TMP"' EXIT
awk -v mode=apply -v dry=0 -v noeol=$NOEOL -v out="$TMP" "$AWK" "$FILE" "$FILE" || die "rewrite failed; $FILE untouched (backup kept)" 1
cmp -s "$FILE" "$BAK" || die "$FILE changed while migrating; untouched (backup kept)" 1
want=$(stat -c '%a %u %g' "$FILE")
chown --reference="$FILE" "$TMP" 2>/dev/null
chmod --reference="$FILE" "$TMP" 2>/dev/null
[ "$(stat -c '%a %u %g' "$TMP")" = "$want" ] || die "cannot give the new file the original owner/mode ($want); $FILE untouched (backup kept)" 1
mv -f "$TMP" "$FILE" || die "rename failed; $FILE untouched (backup kept)" 1
trap - EXIT
echo "$COUNT changed"
