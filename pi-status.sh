#!/usr/bin/env bash
# 查看 pi-jobs（--dir / $PI_JOBS_DIR / 自动探测 /workspace/pi-jobs 或 ~/workspace/pi-jobs）里的 Pi 任务状态。
# 本脚本不读取、不打印密钥。
set -euo pipefail

SOURCE="${BASH_SOURCE[0]}"
while [ -L "$SOURCE" ]; do
  DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
  TARGET="$(readlink "$SOURCE")"
  case "$TARGET" in
    /*) SOURCE="$TARGET" ;;
    *)  SOURCE="$DIR/$TARGET" ;;
  esac
done
HERE="$(cd -P "$(dirname "$SOURCE")" && pwd)"

exec python3 "$HERE/pi_status.py" "$@"
