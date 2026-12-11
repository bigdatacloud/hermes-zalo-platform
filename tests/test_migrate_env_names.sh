#!/usr/bin/env bash
# Test vỏ của scripts/migrate-env-names.sh trên tệp .env GIẢ. Chạy qua tests/test_migrate_env_names.py
# (bộ chạy chỉ gom tests/*.py) hoặc tay: bash tests/test_migrate_env_names.sh. Cần GNU coreutils (chạy trong container Hermes / Linux).
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SCRIPT="$ROOT/scripts/migrate-env-names.sh"
T=$(mktemp -d "${TMPDIR:-/tmp}/migrate-env-XXXXXX")
trap 'chmod -R u+w "$T" 2>/dev/null; rm -rf "$T"' EXIT
SECRET='FAKE-SECRET-7f3a9c-DO-NOT-PRINT'
fail=0
ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; fail=$((fail + 1)); }
check() { if eval "$2"; then ok "$1"; else bad "$1"; fi; }
run() { OUT=$(bash "$SCRIPT" "$@" 2>&1); RC=$?; ALL_OUT="${ALL_OUT:-}$OUT"$'\n'; }
# giá trị (byte sau dấu '=' đầu tiên) của dòng CUỐI mang khoá $2 trong tệp $1, băm sha256 — không in giá trị
val_sha() { LC_ALL=C awk -v k="$2" '{ l=$0; sub(/^[ \t]*export[ \t]+/, "", l); n=index(l, "="); if (n && substr(l,1,n-1) ~ ("^" k "[ \t]*$")) v=substr(l,n+1) } END { printf "%s", v }' "$1" | sha256sum | cut -d' ' -f1; }
backups() { ls -1 "$T"/"$1".bak-migrate-* 2>/dev/null | wc -l | tr -d ' '; }

# ---------------------------------------------------------------- tệp giả: chú thích, dòng trống, export, nháy, '=' trong giá trị,
# CRLF + dấu cách cuối, khoá cũ trong giá trị / chú thích / làm tiền tố, OLD+NEW cùng có (khác / giống), OLD lặp, byte không UTF-8,
# dòng cuối KHÔNG có xuống dòng.
printf '%s\n' '# comment CHAT_NOIBO_URL=should-stay' > "$T/a.env"
printf '\n' >> "$T/a.env"
printf '%s\n' 'CHAT_NOIBO_URL=https://chat.example.test/p?a=b=c' >> "$T/a.env"
printf '%s\n' "export CHAT_NOIBO_BOT_TOKEN=\"$SECRET\"" >> "$T/a.env"
printf '%s\n' '#CHAT_NOIBO_HOME_CHANNEL=123' >> "$T/a.env"
printf '%s\n' 'CHAT_NOIBO_URL_X=keep-prefix' >> "$T/a.env"
printf '%s\n' 'OTHER=mentions CHAT_NOIBO_STATE_DIR=inside' >> "$T/a.env"
printf '%s\r\n' "CHAT_NOIBO_STATE_DIR='/opt/x y'  " >> "$T/a.env"
printf '%s\n' 'WORKCHAT_HOME_CHANNEL=111' 'CHAT_NOIBO_HOME_CHANNEL=222' >> "$T/a.env"
printf '%s\n' 'WORKCHAT_PING_S=30' 'CHAT_NOIBO_PING_S=30' >> "$T/a.env"
printf '%s\n' 'CHAT_NOIBO_RECONCILE_S=5' 'CHAT_NOIBO_RECONCILE_S = 6' >> "$T/a.env"
printf '%s\n' 'ZALO_USER_GROUP_CONTEXT=per_user' >> "$T/a.env"
printf '%s\n' 'ZALO_USER_PRIVILEGED_TOOLSETS=kanban,terminal' >> "$T/a.env"
printf '%s\n' 'ZALO_USER_ALLOWED_USERS=42' >> "$T/a.env"
printf 'CHAT_NOIBO_DOI_CHIEU=/p/\377map.json' >> "$T/a.env"

printf '%s\n' '# comment CHAT_NOIBO_URL=should-stay' > "$T/want.env"
printf '\n' >> "$T/want.env"
printf '%s\n' 'WORKCHAT_URL=https://chat.example.test/p?a=b=c' >> "$T/want.env"
printf '%s\n' "export WORKCHAT_TOKEN=\"$SECRET\"" >> "$T/want.env"
printf '%s\n' '#CHAT_NOIBO_HOME_CHANNEL=123' >> "$T/want.env"
printf '%s\n' 'CHAT_NOIBO_URL_X=keep-prefix' >> "$T/want.env"
printf '%s\n' 'OTHER=mentions CHAT_NOIBO_STATE_DIR=inside' >> "$T/want.env"
printf '%s\r\n' "WORKCHAT_STATE_DIR='/opt/x y'  " >> "$T/want.env"
printf '%s\n' 'WORKCHAT_HOME_CHANNEL=111' >> "$T/want.env"
printf '%s\n' 'WORKCHAT_PING_S=30' >> "$T/want.env"
printf '%s\n' 'WORKCHAT_RECONCILE_S=5' 'WORKCHAT_RECONCILE_S = 6' >> "$T/want.env"
printf '%s\n' 'CHAT_BRIDGE_GROUP_CONTEXT=per_user' >> "$T/want.env"
printf '%s\n' 'ZALO_USER_PRIVILEGED_TOOLSETS=kanban,terminal' >> "$T/want.env"
printf '%s\n' 'ZALO_USER_ALLOWED_USERS=42' >> "$T/want.env"
printf 'WORKCHAT_IDENTITY_MAP=/p/\377map.json' >> "$T/want.env"

cp "$T/a.env" "$T/orig.env"
chmod 640 "$T/a.env"
declare -A SHA
for k in CHAT_NOIBO_URL CHAT_NOIBO_BOT_TOKEN CHAT_NOIBO_STATE_DIR CHAT_NOIBO_RECONCILE_S ZALO_USER_GROUP_CONTEXT CHAT_NOIBO_DOI_CHIEU; do
  SHA[$k]=$(val_sha "$T/orig.env" "$k")
done

# ---------------------------------------------------------------- --dry-run: nói sẽ đổi gì, không ghi gì (kể cả bản sao lưu)
run "$T/a.env" --dry-run
check "dry-run rc 0" '[ "$RC" -eq 0 ]'
check "dry-run file unchanged" 'cmp -s "$T/a.env" "$T/orig.env"'
check "dry-run no backup" '[ "$(backups a.env)" = 0 ]'
check "dry-run names a rename" 'printf "%s" "$OUT" | grep -q "CHAT_NOIBO_URL -> WORKCHAT_URL"'
check "dry-run summary" 'printf "%s" "$OUT" | grep -q "dry-run: 8 would change"'
check "dry-run leaves no temp file" '[ "$(ls -1A "$T" | grep -c "^\.migrate-env")" = 0 ]'

# ---------------------------------------------------------------- chạy thật
run "$T/a.env"
check "run rc 0" '[ "$RC" -eq 0 ]'
check "file == expected bytes (CRLF, no final newline, non-UTF-8 kept)" 'cmp -s "$T/a.env" "$T/want.env"'
for pair in CHAT_NOIBO_URL:WORKCHAT_URL CHAT_NOIBO_BOT_TOKEN:WORKCHAT_TOKEN CHAT_NOIBO_STATE_DIR:WORKCHAT_STATE_DIR \
            CHAT_NOIBO_RECONCILE_S:WORKCHAT_RECONCILE_S ZALO_USER_GROUP_CONTEXT:CHAT_BRIDGE_GROUP_CONTEXT CHAT_NOIBO_DOI_CHIEU:WORKCHAT_IDENTITY_MAP; do
  o=${pair%%:*}; n=${pair##*:}
  check "value sha256 unchanged $o -> $n" '[ "$(val_sha "$T/a.env" "$n")" = "${SHA[$o]}" ]'
done
check "both present, different: old dropped, reported" 'printf "%s" "$OUT" | grep -q "drop CHAT_NOIBO_HOME_CHANNEL (WORKCHAT_HOME_CHANNEL already set; values different)"'
check "both present, same: reported" 'printf "%s" "$OUT" | grep -q "drop CHAT_NOIBO_PING_S (WORKCHAT_PING_S already set; values same)"'
check "summary 8 changed" 'printf "%s" "$OUT" | grep -q "^8 changed$"'
check "excluded / live Zalo names untouched" 'grep -q "^ZALO_USER_PRIVILEGED_TOOLSETS=" "$T/a.env" && grep -q "^ZALO_USER_ALLOWED_USERS=" "$T/a.env"'
check "mode preserved (640)" '[ "$(stat -c %a "$T/a.env")" = 640 ]'
check "owner preserved" '[ "$(stat -c %u:%g "$T/a.env")" = "$(stat -c %u:%g "$T/orig.env")" ]'
check "exactly one backup" '[ "$(backups a.env)" = 1 ]'
B=$(ls -1 "$T"/a.env.bak-migrate-* 2>/dev/null | head -1)
check "backup name has UTC timestamp" 'printf "%s" "$B" | grep -qE "a\.env\.bak-migrate-[0-9]{8}T[0-9]{6}Z$"'
check "backup mode 600" '[ -n "$B" ] && [ "$(stat -c %a "$B")" = 600 ]'
check "backup == original bytes" '[ -n "$B" ] && cmp -s "$B" "$T/orig.env"'
check "no temp file left" '[ "$(ls -1A "$T" | grep -c "^\.migrate-env")" = 0 ]'

# ---------------------------------------------------------------- lần hai: không đổi gì, không sao lưu thêm
run "$T/a.env"
check "second run rc 0" '[ "$RC" -eq 0 ]'
check "second run 0 changed" 'printf "%s" "$OUT" | grep -q "^0 changed$"'
check "second run file unchanged" 'cmp -s "$T/a.env" "$T/want.env"'
check "second run no new backup" '[ "$(backups a.env)" = 1 ]'
check "first backup still the original" 'cmp -s "$B" "$T/orig.env"'

# ---------------------------------------------------------------- xung đột: không ghi gì (kể cả bản sao lưu), mã thoát 10, chỉ nêu tên.
# conflict_case <tên ca> <tệp> <mẫu grep phải có trong lời nhắn>
conflict_case() {
  CF=$2; CP=$3
  cp "$CF" "$CF.orig"
  run "$CF" --dry-run
  check "$1: dry-run rc 10" '[ "$RC" -eq 10 ]'
  run "$CF"
  check "$1: rc 10" '[ "$RC" -eq 10 ]'
  check "$1: message" 'printf "%s" "$OUT" | grep -qE "$CP"'
  check "$1: file unchanged" 'cmp -s "$CF" "$CF.orig"'
  check "$1: no backup" '[ "$(ls -1 "$CF".bak-migrate-* 2>/dev/null | wc -l)" = 0 ]'
}
# Tên mới RỖNG + tên cũ có giá trị, họ env() (rỗng = chưa đặt): mã đang đọc tên CŨ → xoá dòng tên mới thì giữ được hành vi hôm nay.
printf '%s\n' 'WORKCHAT_TOKEN=' "CHAT_NOIBO_BOT_TOKEN=$SECRET" 'CHAT_NOIBO_URL=https://chat.example.test' > "$T/e.env"
cp "$T/e.env" "$T/e.orig"
conflict_case "empty new (env family)" "$T/e.env" \
  "conflict CHAT_NOIBO_BOT_TOKEN -> WORKCHAT_TOKEN: .*reads CHAT_NOIBO_BOT_TOKEN today.*delete the WORKCHAT_TOKEN line"
# Họ _platform_env (`key in os.environ`): tên mới rỗng ĐANG thắng → xoá dòng tên cũ.
printf '%s\n' 'WORKCHAT_SELF_LISTEN=' 'CHAT_NOIBO_SELF_LISTEN=1' > "$T/p.env"
conflict_case "empty new (platform family)" "$T/p.env" \
  "conflict CHAT_NOIBO_SELF_LISTEN -> WORKCHAT_SELF_LISTEN: .*reads WORKCHAT_SELF_LISTEN \(empty\) today.*delete the CHAT_NOIBO_SELF_LISTEN line"
# Giá trị bắt đầu bằng '#' KHÔNG phải rỗng (python-dotenv 1.2.2: "#note text" là giá trị); tên mới rỗng → xung đột, giá trị cũ không mất.
printf '%s\n' 'CHAT_BRIDGE_GUARD_NOTE=' 'ZALO_USER_GUARD_NOTE=#note text' > "$T/h.env"
conflict_case "old value starting with #" "$T/h.env" "conflict ZALO_USER_GUARD_NOTE -> CHAT_BRIDGE_GUARD_NOTE"
printf '%s\n' 'CHAT_BRIDGE_GUARD_NOTE= #note text' 'ZALO_USER_GUARD_NOTE=other' > "$T/h2.env"
run "$T/h2.env"
check "new value ' #...' is a value (not blank): old dropped" '[ "$RC" -eq 0 ] && printf "%s" "$OUT" | grep -q "drop ZALO_USER_GUARD_NOTE (CHAT_BRIDGE_GUARD_NOTE already set; values different)"'
printf '%s\n' 'WORKCHAT_TOKEN=""' 'CHAT_NOIBO_BOT_TOKEN=' > "$T/f.env"
run "$T/f.env"
check "both empty: old dropped" '[ "$RC" -eq 0 ] && [ "$(cat "$T/f.env")" = "WORKCHAT_TOKEN=\"\"" ]'
# Đổi tên làm đổi cổng quyền: danh sách ở tên mới, công tắc "cho mọi người" ở tên cũ đang BỊ BỎ QUA (_authz_env_names) — đổi tên là mở cổng.
printf '%s\n' 'WORKCHAT_ALLOWED_USERS=u1' 'CHAT_NOIBO_ALLOW_ALL_USERS=true' > "$T/z.env"
conflict_case "rename would change authorization" "$T/z.env" "conflict CHAT_NOIBO_ALLOW_ALL_USERS -> WORKCHAT_ALLOW_ALL_USERS: .*authorization"
# Đổi tên KHÔNG đổi cổng quyền thì đổi bình thường.
printf '%s\n' 'CHAT_NOIBO_ALLOWED_USERS=u1' 'CHAT_NOIBO_ALLOW_ALL_USERS=false' > "$T/z2.env"
run "$T/z2.env"
check "authz pair renamed together: rc 0" '[ "$RC" -eq 0 ] && [ "$(cat "$T/z2.env")" = "$(printf "%s\n" WORKCHAT_ALLOWED_USERS=u1 WORKCHAT_ALLOW_ALL_USERS=false)" ]'
# Giá trị có nháy mở mà không đóng trên cùng dòng (nhiều dòng / hỏng): dòng "KEY=" bên trong giá trị không phải khoá → từ chối.
printf '%s\n' 'MULTI="line one' 'CHAT_NOIBO_URL=inside-the-value' '"' 'CHAT_NOIBO_PING_S=1' > "$T/m.env"
conflict_case "multi-line double-quoted value" "$T/m.env" "line 1 \(MULTI\) opens a quoted value"
printf '%s\n' 'CHAT_NOIBO_PING_S=1' "export PEM='a\'b" "WORKCHAT_PING_S=2'" > "$T/m2.env"
conflict_case "multi-line single-quoted value (escaped quote)" "$T/m2.env" "line 2 \(PEM\) opens a quoted value"
printf '%s\n' 'ONE="closed \" still" # c' 'CHAT_NOIBO_PING_S=1' > "$T/m3.env"
run "$T/m3.env"
check "quoted value closed on its line (escaped quote inside): renamed" '[ "$RC" -eq 0 ] && grep -q "^WORKCHAT_PING_S=1$" "$T/m3.env"'
# awk hỏng (lỗi thật, không phải xung đột) → "plan failed", không phải mã 10.
printf '%s\n' 'CHAT_NOIBO_PING_S=1' > "$T/w.env"
mkdir -p "$T/badawk"; printf '#!/bin/sh\nexit 2\n' > "$T/badawk/awk"; chmod +x "$T/badawk/awk"
OUT=$(PATH="$T/badawk:$PATH" bash "$SCRIPT" "$T/w.env" 2>&1); RC=$?
check "awk failure: plan failed, rc 1 (not 10)" '[ "$RC" -eq 1 ] && printf "%s" "$OUT" | grep -q "plan failed"'
# xtrace thừa hưởng (SHELLOPTS=xtrace) không được làm lộ byte nào của giá trị.
printf 'X=1\nCHAT_NOIBO_BOT_TOKEN=%s' "$SECRET" > "$T/x.env"
OUT=$(env SHELLOPTS=xtrace bash "$SCRIPT" "$T/x.env" --dry-run 2>&1); RC=$?
check "xtrace inherited: rc 0, no secret" '[ "$RC" -eq 0 ] && ! printf "%s" "$OUT" | grep -q "$SECRET"'
check "xtrace inherited: no trace line after set +x" '[ "$(printf "%s\n" "$OUT" | grep "^+" | grep -vc "^+ set +x$")" = 0 ]'
OUT=$(env SHELLOPTS=xtrace BASH_XTRACEFD=1 bash -x "$SCRIPT" "$T/x.env" 2>&1); RC=$?
check "bash -x: rc 0, no secret, no trace after set +x" '[ "$RC" -eq 0 ] && ! printf "%s" "$OUT" | grep -q "$SECRET" && [ "$(printf "%s\n" "$OUT" | grep "^+" | grep -vc "^+ set +x$")" = 0 ]'

# ---------------------------------------------------------------- tệp do cap-khoa-tro-ly.ps1 (ứng dụng chat) ghi trước đợt triển khai: cả
# hai tên khoá + cả hai tên địa chỉ, cùng giá trị → rc 0, "values same", chỉ còn tên mới, giá trị khoá không đổi.
printf '%s\n' 'A=1' "WORKCHAT_TOKEN=$SECRET" "CHAT_NOIBO_BOT_TOKEN=$SECRET" 'CHAT_NOIBO_URL=https://chat.example.test' \
  'WORKCHAT_URL=https://chat.example.test' > "$T/k.env"
printf '%s\n' 'A=1' "WORKCHAT_TOKEN=$SECRET" 'WORKCHAT_URL=https://chat.example.test' > "$T/k.want"
run "$T/k.env"
check "both names same value: rc 0" '[ "$RC" -eq 0 ]'
check "both names same value: token reported same" 'printf "%s" "$OUT" | grep -q "drop CHAT_NOIBO_BOT_TOKEN (WORKCHAT_TOKEN already set; values same)"'
check "both names same value: url reported same" 'printf "%s" "$OUT" | grep -q "drop CHAT_NOIBO_URL (WORKCHAT_URL already set; values same)"'
check "both names same value: only new names left" 'cmp -s "$T/k.env" "$T/k.want"'
run "$T/k.env"
check "both names same value: second run 0 changed" '[ "$RC" -eq 0 ] && printf "%s" "$OUT" | grep -q "^0 changed$"'

# ---------------------------------------------------------------- lỗi: thiếu tệp, symlink, tham số lạ, không ghi được bản sao lưu
run "$T/missing.env"
check "missing file: rc != 0" '[ "$RC" -ne 0 ]'
ln -s "$T/e.env" "$T/link.env"
run "$T/link.env"
check "symlink refused" '[ "$RC" -ne 0 ] && cmp -s "$T/e.env" "$T/e.orig"'
run "$T/e.env" --bogus
check "unknown option refused" '[ "$RC" -ne 0 ]'
if [ "$(id -u)" != 0 ]; then
  mkdir "$T/ro"; printf '%s\n' 'CHAT_NOIBO_URL=https://x.test' > "$T/ro/g.env"; cp "$T/ro/g.env" "$T/g.orig"; chmod 500 "$T/ro"
  run "$T/ro/g.env"
  check "backup not writable: refused, file unchanged" '[ "$RC" -ne 0 ] && cmp -s "$T/ro/g.env" "$T/g.orig"'
  chmod 700 "$T/ro"
else
  echo "SKIP backup-not-writable (root bypasses directory mode)"
fi

# ---------------------------------------------------------------- không bao giờ in giá trị
check "output never contains the fake secret" '! printf "%s" "$ALL_OUT" | grep -q "$SECRET"'
check "output never contains other values" '! printf "%s" "$ALL_OUT" | grep -qE "chat\.example\.test|per_user|/opt/x y|kanban,terminal|map\.json|note text|inside-the-value|line one|still"'

echo "KẾT QUẢ: $([ $fail -eq 0 ] && echo OK || echo FAIL) ($fail ca lỗi)"
[ $fail -eq 0 ]
