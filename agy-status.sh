#!/usr/bin/env bash
# 按 agy-status 约定创建任务目录、生成 run-agy.sh，并查看 agy 长任务状态。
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

exec python3 "$HERE/agy_status.py" "$@"
