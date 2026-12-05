#!/usr/bin/env python3
"""Read Pi job records and (on the machine that runs them) process / git progress."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DIR = "/workspace/pi-jobs"
HANDOFF_HEADINGS = re.compile(r"(下一步|未做|进度|已完成|⏭)")
SKIP_MTIME = {
    "node_modules",
    ".git",
    "dist",
    "build",
    ".next",
    ".next4-shots",
    "__pycache__",
    ".ruff_cache",
    ".venv",
}


def load_meta(job_dir: Path) -> dict[str, Any] | None:
    p = job_dir / "meta.json"
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def parse_ts(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        n = float(value)
        if n > 1e12:
            n /= 1000.0
        return datetime.fromtimestamp(n, tz=timezone.utc)
    if not isinstance(value, str):
        return None
    s = value.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # allow +0800
    if re.search(r"[+-]\d{4}$", s):
        s = s[:-5] + s[-5:-2] + ":" + s[-2:]
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def pid_alive(pid: Any) -> bool | None:
    if pid is None or pid == "":
        return None
    try:
        n = int(pid)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    try:
        os.kill(n, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None


def pi_cmd_alive(prompt_path: str | None) -> bool:
    if not prompt_path:
        return False
    try:
        out = subprocess.check_output(
            ["ps", "-eo", "pid,cmd"], text=True, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.CalledProcessError):
        return False
    needle = "@" + prompt_path
    for line in out.splitlines():
        if "timeout" in line and " pi " in line and needle in line:
            return True
        if "run-pi.sh" in line and prompt_path.split("/")[-3:-1] and prompt_path in line:
            return True
    return False


def git_info(repo: str | None, baseline: str | None) -> dict[str, Any] | None:
    if not repo or not Path(repo).is_dir():
        return None
    info: dict[str, Any] = {"repo": repo}
    try:
        info["head"] = subprocess.check_output(
            ["git", "-C", repo, "rev-parse", "--short", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        info["branch"] = subprocess.check_output(
            ["git", "-C", repo, "branch", "--show-current"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        status = subprocess.check_output(
            ["git", "-C", repo, "status", "--short"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        dirty = [
            ln
            for ln in status.splitlines()
            if ln and not any(s in ln for s in ("node_modules", "__pycache__", ".ruff_cache"))
        ]
        info["dirty_count"] = len(dirty)
        info["dirty"] = dirty[:30]
        if baseline:
            commits = subprocess.check_output(
                ["git", "-C", repo, "log", "--format=%h %ci %s", f"{baseline}..HEAD"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            lines = [ln for ln in commits.splitlines() if ln]
            info["baseline"] = baseline
            info["commits_since_baseline"] = lines
        recent = recent_files(Path(repo), minutes=180)
        info["recent_files"] = recent
    except (OSError, subprocess.CalledProcessError) as exc:
        info["error"] = str(exc)
    return info


def recent_files(root: Path, minutes: int = 180, limit: int = 12) -> list[str]:
    cutoff = datetime.now().timestamp() - minutes * 60
    found: list[tuple[float, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_MTIME and not d.startswith(".")]
        rel_dir = os.path.relpath(dirpath, root)
        if rel_dir != "." and rel_dir.split(os.sep)[0] in SKIP_MTIME:
            continue
        for name in filenames:
            p = Path(dirpath) / name
            try:
                m = p.stat().st_mtime
            except OSError:
                continue
            if m >= cutoff:
                rel = str(p.relative_to(root))
                found.append((m, rel))
    found.sort(key=lambda x: x[0])
    out = []
    for m, rel in found[-limit:]:
        ts = datetime.fromtimestamp(m).strftime("%H:%M")
        out.append(f"{ts} {rel}")
    return out


def handoff_snippets(repo: str | None, limit: int = 24) -> list[str]:
    if not repo:
        return []
    root = Path(repo)
    if not root.is_dir():
        return []
    paths: list[Path] = []
    for pat in ("HANDOFF.md", "HANDOFF-*.md", "*/HANDOFF.md", "*/HANDOFF-*.md"):
        paths.extend(root.glob(pat))
    # unique, prefer shorter path, most recently modified
    uniq = {p.resolve(): p for p in paths if p.is_file()}
    chosen = sorted(uniq.values(), key=lambda p: p.stat().st_mtime, reverse=True)[:4]
    lines: list[str] = []
    for p in chosen:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = str(p.relative_to(root))
        excerpt: list[str] = []
        capture = False
        for raw in text.splitlines():
            if raw.startswith("#") and HANDOFF_HEADINGS.search(raw):
                capture = True
                excerpt.append(raw)
                continue
            if capture:
                if raw.startswith("#") and not HANDOFF_HEADINGS.search(raw):
                    capture = False
                    continue
                if raw.strip() == "":
                    excerpt.append("")
                    continue
                excerpt.append(raw)
                if len(excerpt) >= 16:
                    capture = False
        if excerpt:
            lines.append(f"--- {rel} ---")
            lines.extend(excerpt[:16])
        if len(lines) >= limit:
            break
    return lines[:limit]


def log_hint(job_dir: Path, meta: dict[str, Any]) -> dict[str, Any]:
    raw = meta.get("log_path") or meta.get("log")
    path = Path(raw) if raw else job_dir / "pi.log"
    info: dict[str, Any] = {"path": str(path), "exists": path.is_file()}
    if not path.is_file():
        return info
    try:
        st = path.stat()
        info["size"] = st.st_size
        info["mtime"] = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
        if st.st_size == 0:
            info["note"] = "日志文件是空的；这经常只是缓冲，不能据此判断任务已停。"
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
            info["nonempty_lines"] = sum(1 for ln in text.splitlines() if ln.strip())
    except OSError as exc:
        info["error"] = str(exc)
    return info


def job_report(job_dir: Path, meta: dict[str, Any]) -> dict[str, Any]:
    started = parse_ts(meta.get("started_at"))
    ended = parse_ts(meta.get("ended_at"))
    status = str(meta.get("status") or ("done" if ended else "running"))
    pid = meta.get("pid")
    alive = pid_alive(pid)
    prompt = meta.get("prompt_path")
    cmd_alive = pi_cmd_alive(str(prompt) if prompt else None)
    if status == "running":
        living = bool(alive) or cmd_alive
    else:
        living = False
    report: dict[str, Any] = {
        "id": job_dir.name,
        "status": status,
        "started_at": iso(started) or meta.get("started_at"),
        "ended_at": iso(ended) or meta.get("ended_at"),
        "summary": meta.get("summary"),
        "model": meta.get("model"),
        "repo": meta.get("repo"),
        "branch": meta.get("branch"),
        "baseline": meta.get("baseline"),
        "pid": pid,
        "pid_alive": alive,
        "pi_cmd_alive": cmd_alive,
        "process_alive": living if status == "running" else (bool(alive) or cmd_alive),
        "relay_of": meta.get("relay_of"),
        "exit_code": meta.get("exit_code"),
        "note": meta.get("note"),
        "log": log_hint(job_dir, meta),
        "git": git_info(meta.get("repo"), meta.get("baseline")),
        "handoff": handoff_snippets(meta.get("repo")),
    }
    known = {
        "started_at",
        "ended_at",
        "status",
        "model",
        "summary",
        "log_path",
        "log",
        "repo",
        "branch",
        "baseline",
        "prompt_path",
        "timeout_s",
        "pid",
        "relay_of",
        "exit_code",
        "note",
        "id",
    }
    extra = {k: v for k, v in meta.items() if k not in known}
    if extra:
        report["extra"] = extra
    return report


def list_jobs(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    jobs: list[tuple[datetime | None, Path, dict[str, Any]]] = []
    if not root.is_dir():
        return []
    for child in root.iterdir():
        if not child.is_dir() or child.name.startswith("."):
            continue
        meta = load_meta(child)
        if not meta:
            continue
        jobs.append((parse_ts(meta.get("started_at")), child, meta))
    jobs.sort(key=lambda x: (x[0] is None, -(x[0].timestamp() if x[0] else 0), x[1].name))
    return [(p, m) for _, p, m in jobs]


def print_list(reports: list[dict[str, Any]]) -> None:
    if not reports:
        print("没有找到任务记录。")
        return
    for r in reports:
        alive = ""
        if r["status"] == "running":
            alive = " 进程在" if r.get("process_alive") else " 进程未见"
        elif r.get("process_alive"):
            alive = " 仍有进程"
        git = r.get("git") or {}
        n = len(git.get("commits_since_baseline") or [])
        git_s = f"  +{n}提交" if n else ""
        print(
            f"{r['id']}\t{r['status']}{alive}{git_s}\t{r.get('started_at') or '-'}\t{r.get('summary') or ''}"
        )


def print_detail(r: dict[str, Any]) -> None:
    print(f"id:        {r['id']}")
    print(f"status:    {r['status']}")
    print(f"summary:   {r.get('summary') or '-'}")
    print(f"model:     {r.get('model') or '-'}")
    print(f"started:   {r.get('started_at') or '-'}")
    print(f"ended:     {r.get('ended_at') or '-'}")
    print(f"pid:       {r.get('pid')}  alive={r.get('pid_alive')}  pi_cmd={r.get('pi_cmd_alive')}")
    if r.get("relay_of"):
        print(f"relay_of:  {r['relay_of']}")
    if r.get("exit_code") is not None:
        print(f"exit_code: {r['exit_code']}")
    if r.get("note"):
        print(f"note:      {r['note']}")
    log = r.get("log") or {}
    size = log.get("size")
    print(f"log:       {log.get('path')}  size={size}  mtime={log.get('mtime', '-')}")
    if log.get("note"):
        print(f"           {log['note']}")
    git = r.get("git")
    if git:
        print(f"repo:      {git.get('repo')}  {git.get('branch') or r.get('branch') or ''}  HEAD={git.get('head')}")
        commits = git.get("commits_since_baseline") or []
        if r.get("baseline"):
            print(f"baseline:  {r['baseline']}  (+{len(commits)} commits)")
        for ln in commits[:20]:
            print(f"  {ln}")
        dirty = git.get("dirty") or []
        if dirty:
            print(f"dirty:     {git.get('dirty_count')} files")
            for ln in dirty[:15]:
                print(f"  {ln}")
        recent = git.get("recent_files") or []
        if recent:
            print("recent:")
            for ln in recent:
                print(f"  {ln}")
        if git.get("error"):
            print(f"git error: {git['error']}")
    elif r.get("repo"):
        print(f"repo:      {r['repo']} (本机看不到这个目录)")
    handoff = r.get("handoff") or []
    if handoff:
        print("handoff:")
        for ln in handoff:
            print(f"  {ln}")


def main() -> int:
    parser = argparse.ArgumentParser(description="查看 Pi 任务状态（pi-jobs/<id>/meta.json）")
    parser.add_argument("job_id", nargs="?", help="任务目录名")
    parser.add_argument("--dir", "-d", default=None, help="pi-jobs 目录")
    parser.add_argument("-n", type=int, default=15, help="列表条数，默认 15")
    parser.add_argument("--json", action="store_true", help="JSON 输出")
    args = parser.parse_args()
    root = Path(os.path.expanduser(args.dir or os.environ.get("PI_JOBS_DIR") or DEFAULT_DIR))
    if not root.exists():
        msg = f"任务目录不存在：{root}"
        if args.json:
            print(json.dumps({"ok": True, "dir": str(root), "dir_exists": False, "jobs": [], "message": msg}, ensure_ascii=False, indent=2))
            return 0
        print(msg)
        return 0
    if not root.is_dir():
        print(f"不是目录：{root}", file=sys.stderr)
        return 4

    if args.job_id:
        if "/" in args.job_id or args.job_id in {".", ".."}:
            print("任务 id 不合法", file=sys.stderr)
            return 2
        job_dir = root / args.job_id
        meta = load_meta(job_dir) if job_dir.is_dir() else None
        if not meta:
            print(f"找不到任务：{args.job_id}", file=sys.stderr)
            return 2
        report = job_report(job_dir, meta)
        if args.json:
            print(json.dumps({"ok": True, "dir": str(root), "job": report}, ensure_ascii=False, indent=2))
        else:
            print_detail(report)
        return 0

    items = list_jobs(root)[: max(0, args.n)]
    reports = [job_report(p, m) for p, m in items]
    if args.json:
        print(
            json.dumps(
                {"ok": True, "dir": str(root), "dir_exists": True, "count": len(reports), "jobs": reports},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"dir: {root}")
        print_list(reports)
    return 0


if __name__ == "__main__":
    sys.exit(main())
