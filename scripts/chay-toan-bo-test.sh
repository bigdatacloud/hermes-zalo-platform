#!/usr/bin/env bash
# Tên cũ — đã đổi thành scripts/run-all-tests.sh. Giữ để lệnh cũ (kể cả qua stdin) vẫn chạy.
exec bash "${1:-/opt/data/plugins/zalo-user}/scripts/run-all-tests.sh" "$@"
