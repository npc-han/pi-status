#!/usr/bin/env bash
# 查看 /workspace/pi-jobs（或 --dir / $PI_JOBS_DIR）里的 Pi 任务状态。
# 本脚本不读取、不打印密钥。
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/pi_status.py" "$@"
