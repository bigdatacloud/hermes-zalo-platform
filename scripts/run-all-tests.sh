#!/usr/bin/env bash
# Chạy TOÀN BỘ test của plugin trong container Hermes.
# docker exec -i -u 10000 hermes bash -s [thư mục plugin] < scripts/run-all-tests.sh
# Mặc định thư mục plugin = /opt/data/plugins/zalo-user. In đường thư mục kết quả; tổng hợp ở <thư mục>/TONG.txt.
PLUGIN=${1:-/opt/data/plugins/zalo-user}
PY=${HERMES_PY:-/opt/hermes/.venv/bin/python3}
cd "$PLUGIN" || exit 9
OUT=$(mktemp -d /tmp/zalo-test-XXXXXX)
echo "Hermes $(/opt/hermes/bin/hermes --version 2>/dev/null | head -1)" > "$OUT/TONG.txt"
rot=0
for f in tests/*.py tests/*.test.js skills/*/*/*/scripts/test_*.py; do
  b=$(basename "$f")
  case $b in test_bot_*) echo "BO_QUA $b (cần pytest)" >> "$OUT/TONG.txt"; continue;; esac
  s=$(date +%s)
  case $b in *.py) timeout 900 "$PY" "$f" > "$OUT/$b.log" 2>&1;; *) timeout 900 node "$f" > "$OUT/$b.log" 2>&1;; esac
  rc=$?
  [ $rc -ne 0 ] && rot=$((rot + 1))
  echo "rc=$rc $(( $(date +%s) - s ))s $b | $(grep -aE 'KẾT QUẢ|PASS.*FAIL|passed|OK|ok|SKIP' "$OUT/$b.log" | tail -1 | cut -c1-120)" >> "$OUT/TONG.txt"
done
echo "XONG — $rot file rc khác 0" >> "$OUT/TONG.txt"
echo "PASS $(grep -c '^rc=0 ' "$OUT/TONG.txt") FAIL $rot" >> "$OUT/TONG.txt"
echo "$OUT"
exit $(( rot > 0 ))
