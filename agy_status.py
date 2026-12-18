#!/usr/bin/env python3
"""查看 agy 长任务状态（agy-status 约定，与 pi-status 同构）。

任务目录约定：~/workspace/agy-jobs/<id>/ 下有 meta.json / prompt.md /
agy.log / run.pid / run-agy.sh / run.outer.log。启动端见 agy_run.py。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


def resolve_default_dir() -> Path:
    env = os.environ.get("AGY_JOBS_DIR")
    if env:
        return Path(os.path.expanduser(env))
    for cand in (Path("/workspace/agy-jobs"), Path.home() / "workspace" / "agy-jobs"):
        if cand.is_dir():
            return cand
    return Path.home() / "workspace" / "agy-jobs"


def read_meta(job_dir: Path) -> dict[str, Any] | None:
    meta_path = job_dir / "meta.json"
    if not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def pid_alive(pid: Any) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    # 僵尸进程 kill(pid, 0) 仍成功，查 /proc 状态排除
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        state = stat.rsplit(")", 1)[-1].split()[0]
        if state == "Z":
            return False
    except (OSError, IndexError):
        pass
    return True


def parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def effective_status(meta: dict[str, Any]) -> str:
    status = str(meta.get("status") or "unknown")
    if status == "running" and not pid_alive(meta.get("pid")):
        return "running?（进程已不在，可能被杀或机器重启）"
    return status


def elapsed_text(meta: dict[str, Any]) -> str:
    start = parse_iso(meta.get("started_at"))
    if start is None:
        return "-"
    end = parse_iso(meta.get("ended_at")) or datetime.now().astimezone()
    secs = max(0, int((end - start).total_seconds()))
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m{secs % 60:02d}s"
    return f"{secs // 3600}h{(secs % 3600) // 60:02d}m"


def list_jobs(root: Path) -> int:
    print(f"dir: {root}")
    if not root.is_dir():
        print("没有找到任务记录。")
        return 0
    jobs = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        meta = read_meta(child)
        if meta is None:
            continue
        jobs.append((str(meta.get("started_at") or ""), child.name, meta))
    if not jobs:
        print("没有找到任务记录。")
        return 0
    for _, job_id, meta in sorted(jobs):
        print(
            f"{job_id}\t{effective_status(meta)}  ({elapsed_text(meta)})\t"
            f"{meta.get('started_at') or '-'}\t{meta.get('summary') or ''}"
        )
    return 0


def show_job(root: Path, job_id: str, tail: int) -> int:
    job_dir = root / job_id
    meta = read_meta(job_dir)
    if meta is None:
        print(f"没有找到任务：{job_dir}", file=sys.stderr)
        return 2
    print(f"id:        {job_id}")
    print(f"status:    {effective_status(meta)}")
    print(f"model:     {meta.get('model') or '-'}")
    print(f"summary:   {meta.get('summary') or '-'}")
    print(f"started:   {meta.get('started_at') or '-'}")
    print(f"ended:     {meta.get('ended_at') or '-'}")
    print(f"elapsed:   {elapsed_text(meta)}")
    print(f"exit_code: {meta.get('exit_code')}")
    print(f"pid:       {meta.get('pid')}")
    print(f"repo:      {meta.get('repo') or '-'}")
    print(f"log:       {meta.get('log_path') or job_dir / 'agy.log'}")
    if tail > 0:
        log_path = Path(str(meta.get("log_path") or job_dir / "agy.log"))
        if log_path.is_file():
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            print(f"--- agy.log 最后 {min(tail, len(lines))} 行 ---")
            for line in lines[-tail:]:
                print(line)
        else:
            print("--- agy.log 不存在 ---")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="查看 agy 长任务状态")
    parser.add_argument("--dir", "-d", default=None, help="agy-jobs 根目录（默认 $AGY_JOBS_DIR 或自动探测）")
    parser.add_argument("--tail", type=int, default=0, help="查看单个任务时附带日志最后 N 行")
    parser.add_argument("job_id", nargs="?", default=None, help="任务 id（不传则列出全部）")
    args = parser.parse_args()

    root = Path(os.path.expanduser(args.dir)).resolve() if args.dir else resolve_default_dir()
    if args.job_id:
        return show_job(root, args.job_id, args.tail)
    return list_jobs(root)


if __name__ == "__main__":
    sys.exit(main())
