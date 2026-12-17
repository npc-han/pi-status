#!/usr/bin/env python3
"""Read Pi job records and (on the machine that runs them) process / git progress."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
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


def resolve_default_dir() -> Path:
    home_ws = Path.home() / "workspace"
    candidates = [
        Path(DEFAULT_DIR),
        home_ws / "pi-jobs",
    ]
    for p in candidates:
        if p.is_dir():
            return p
    if Path("/workspace").is_dir():
        return Path(DEFAULT_DIR)
    if home_ws.is_dir():
        return home_ws / "pi-jobs"
    return Path(DEFAULT_DIR)


def load_meta(job_dir: Path) -> tuple[dict[str, Any] | None, str | None]:
    p = job_dir / "meta.json"
    if not p.is_file():
        return None, None
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except ValueError as exc:
        return None, f"meta.json 解析失败：{exc}"
    if not isinstance(data, dict):
        return None, "meta.json 顶层不是 JSON 对象"
    return data, None


def read_pid_file(job_dir: Path) -> int | None:
    p = job_dir / "run.pid"
    if not p.is_file():
        return None
    try:
        raw = p.read_text(encoding="utf-8", errors="replace").strip()
        n = int(raw.splitlines()[0].strip()) if raw else 0
        return n if n > 0 else None
    except (OSError, ValueError):
        return None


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


def parse_positive_number(value: Any) -> int | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def fmt_duration(seconds: int | None) -> str:
    if seconds is None:
        return "-"
    s = max(0, int(seconds))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m, sec = divmod(rem, 60)
    if d:
        return f"{d}d{h}h{m}m"
    if h:
        return f"{h}h{m}m{sec}s"
    if m:
        return f"{m}m{sec}s"
    return f"{sec}s"


def snapshot_processes() -> dict[int, tuple[int, str, str]] | None:
    """Return {pid: (ppid, stat, args)} from a single ps invocation, or None if unavailable."""
    try:
        out = subprocess.check_output(
            ["ps", "-eo", "pid=,ppid=,stat=,args="],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    procs: dict[int, tuple[int, str, str]] = {}
    for line in out.splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
        except ValueError:
            continue
        procs[pid] = (ppid, parts[2], parts[3])
    return procs


def is_zombie_stat(stat: str) -> bool:
    return bool(stat) and stat[0] in {"Z", "X"}


def proc_cwd(pid: int) -> Path | None:
    try:
        return Path(os.readlink(f"/proc/{pid}/cwd")).resolve()
    except OSError:
        return None


def proc_is_zombie_linux(pid: int) -> bool:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        rparen = raw.rfind(")")
        if rparen == -1:
            return False
        state = raw[rparen + 2 : rparen + 3]
        return state in {"Z", "X"}
    except OSError:
        return False


def job_markers(job_dir: Path, prompt_path: str | None) -> tuple[list[str], list[str], Path]:
    resolved_dir = job_dir.resolve()
    dir_tokens = list(dict.fromkeys([str(job_dir), str(resolved_dir)]))
    prompt_candidates: list[str] = []
    if prompt_path:
        prompt_candidates.append(prompt_path)
        try:
            rp = str(Path(prompt_path).resolve())
            if rp not in prompt_candidates:
                prompt_candidates.append(rp)
        except OSError:
            pass
    default_prompt = str(job_dir / "prompt.md")
    if default_prompt not in prompt_candidates:
        prompt_candidates.append(default_prompt)
    resolved_prompt = str(resolved_dir / "prompt.md")
    if resolved_prompt not in prompt_candidates:
        prompt_candidates.append(resolved_prompt)
    return dir_tokens, prompt_candidates, resolved_dir


def split_cmdline(args: str) -> list[str]:
    try:
        return shlex.split(args)
    except ValueError:
        return args.split()


def is_pi_token(tok: str) -> bool:
    base = os.path.basename(tok)
    return base == "pi" or "pi-coding-agent" in tok


def args_match_job(
    pid: int,
    args: str,
    job_dir: Path,
    dir_tokens: list[str],
    prompt_candidates: list[str],
    resolved_dir: Path,
) -> bool:
    if pid == os.getpid() or pid == os.getppid():
        return False
    tokens = split_cmdline(args)
    if not tokens:
        return False

    exe = os.path.basename(tokens[0])
    prompt_refs = {"@" + p for p in prompt_candidates}

    def references_job_token(tok: str) -> bool:
        if tok in prompt_refs:
            return True
        return any(d in tok for d in dir_tokens)

    # 1. Wrapper script: run-pi.sh (direct exec or via bash/sh without -c)
    script_arg: str | None = None
    if exe == "run-pi.sh":
        script_arg = tokens[0]
    elif exe in {"bash", "sh", "zsh", "dash", "env"}:
        idx = 1
        if exe == "env":
            while idx < len(tokens) and (tokens[idx].startswith("-") or "=" in tokens[idx]):
                idx += 1
            if idx < len(tokens) and os.path.basename(tokens[idx]) in {"bash", "sh", "zsh", "dash"}:
                idx += 1
        while idx < len(tokens):
            tok = tokens[idx]
            if tok == "--":
                idx += 1
                break
            if tok == "-c" or (tok.startswith("-") and "c" in tok[1:] and not tok.startswith("--")):
                script_arg = None
                idx = len(tokens)
                break
            if tok.startswith("-"):
                idx += 1
                continue
            break
        if idx < len(tokens) and os.path.basename(tokens[idx]) == "run-pi.sh":
            script_arg = tokens[idx]

    if script_arg is not None:
        if any(d in script_arg for d in dir_tokens) or f"/{job_dir.name}/run-pi.sh" in script_arg:
            return True
        if script_arg in {"run-pi.sh", "./run-pi.sh"} and proc_cwd(pid) == resolved_dir:
            return True

    # 2. timeout wrapper running pi for this job
    if exe == "timeout":
        rest = tokens[1:]
        if any(is_pi_token(t) for t in rest) and any(references_job_token(t) for t in rest):
            return True

    # 3. Direct pi invocation (or via node/bun/env)
    is_pi_proc = is_pi_token(tokens[0]) or (
        exe in {"node", "nodejs", "bun", "env"} and any(is_pi_token(t) for t in tokens[1:5])
    )
    if is_pi_proc and any(references_job_token(t) for t in tokens[1:]):
        return True

    return False


def pid_alive(
    pid: Any,
    job_dir: Path,
    prompt_path: str | None,
    procs: dict[int, tuple[int, str, str]] | None,
) -> tuple[bool | None, str | None]:
    """Return (alive, note). Guards against zombie processes and PID reuse."""
    if pid is None or pid == "":
        return None, None
    try:
        n = int(pid)
    except (TypeError, ValueError):
        return None, None
    if n <= 0:
        return None, None

    dir_tokens, prompt_candidates, resolved_dir = job_markers(job_dir, prompt_path)

    if procs is not None:
        entry = procs.get(n)
        if entry is None:
            return False, None
        _, stat, args = entry
        if is_zombie_stat(stat):
            return False, "记录的 PID 为僵尸进程（Z）"
        if args_match_job(n, args, job_dir, dir_tokens, prompt_candidates, resolved_dir):
            return True, None
        # Check whether any direct child of this PID matches the job
        for cpid, (cppid, cstat, cargs) in procs.items():
            if cppid == n and not is_zombie_stat(cstat):
                if args_match_job(cpid, cargs, job_dir, dir_tokens, prompt_candidates, resolved_dir):
                    return True, None
        return False, "PID 存在但命令行不属于本任务（可能已退出并发生 PID 复用，或记录来自其他机器）"

    # Fallback when ps is unavailable
    try:
        os.kill(n, 0)
        if proc_is_zombie_linux(n):
            return False, "记录的 PID 为僵尸进程（Z）"
        return True, None
    except ProcessLookupError:
        return False, None
    except PermissionError:
        return None, "无权限探测该 PID（可能属于其他用户或来自其他机器）"
    except OSError:
        return None, None


def pi_cmd_alive(
    job_dir: Path,
    prompt_path: str | None,
    procs: dict[int, tuple[int, str, str]] | None,
) -> bool:
    if procs is None:
        procs = snapshot_processes()
    if procs is None:
        return False
    dir_tokens, prompt_candidates, resolved_dir = job_markers(job_dir, prompt_path)
    for pid, (_, stat, args) in procs.items():
        if is_zombie_stat(stat):
            continue
        if args_match_job(pid, args, job_dir, dir_tokens, prompt_candidates, resolved_dir):
            return True
    return False


def git_info(repo: str | None, baseline: str | None, detailed: bool = True) -> dict[str, Any] | None:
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
    except (OSError, subprocess.CalledProcessError) as exc:
        info["error"] = str(exc)

    if baseline and "head" in info:
        info["baseline"] = baseline
        try:
            commits = subprocess.check_output(
                ["git", "-C", repo, "log", "--format=%h %ci %s", f"{baseline}..HEAD"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            info["commits_since_baseline"] = [ln for ln in commits.splitlines() if ln]
        except (OSError, subprocess.CalledProcessError) as exc:
            info["commits_since_baseline"] = []
            info["baseline_error"] = str(exc)

    if detailed:
        info["recent_files"] = recent_files(Path(repo), minutes=180)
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
    # unique, most recently modified first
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


def file_stat_hint(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"path": str(path), "exists": path.is_file()}
    if not path.is_file():
        return info
    try:
        st = path.stat()
        info["size"] = st.st_size
        info["mtime"] = datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")
        if st.st_size > 0:
            nonempty = 0
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for ln in fh:
                    if ln.strip():
                        nonempty += 1
            info["nonempty_lines"] = nonempty
    except OSError as exc:
        info["error"] = str(exc)
    return info


def log_hint(job_dir: Path, meta: dict[str, Any], status: str, process_alive: bool) -> dict[str, Any]:
    raw = meta.get("log_path") or meta.get("log")
    path = Path(raw) if raw else job_dir / "pi.log"
    info = file_stat_hint(path)
    if info.get("exists") and info.get("size") == 0:
        if status == "running" and process_alive:
            info["note"] = (
                "日志文件为空；pi -p 文本模式与 stdout 缓冲下较常见，不能单凭此判断已停；"
                "若长期无任何文件改动，请核查启动命令是否带了 </dev/null。"
            )
        elif status == "running":
            info["note"] = "日志文件为空，且本机未检测到存活进程，可结合 run.outer.log 排查启动失败原因。"
        else:
            info["note"] = "日志文件为空（任务已结束，可查看 run.outer.log 排查输出）。"
    return info


def job_report(
    job_dir: Path,
    meta: dict[str, Any],
    procs: dict[int, tuple[int, str, str]] | None = None,
    detailed: bool = True,
    meta_error: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    started = parse_ts(meta.get("started_at"))
    ended = parse_ts(meta.get("ended_at"))
    if meta_error:
        status = "invalid_meta"
    else:
        status = str(meta.get("status") or ("done" if ended else "running"))

    pid = meta.get("pid")
    pid_source = "meta.json"
    if pid is None or pid == "":
        file_pid = read_pid_file(job_dir)
        if file_pid is not None:
            pid = file_pid
            pid_source = "run.pid"

    prompt = meta.get("prompt_path")
    prompt_str = str(prompt) if prompt else (str(job_dir / "prompt.md") if (job_dir / "prompt.md").is_file() else None)

    alive, pid_note = pid_alive(pid, job_dir, prompt_str, procs)
    cmd_alive = pi_cmd_alive(job_dir, prompt_str, procs)
    process_alive = bool(alive) or cmd_alive

    timeout_s = parse_positive_number(meta.get("timeout_s"))
    elapsed_s: int | None = None
    if started is not None:
        end_ref = ended if ended is not None else (now if status == "running" else None)
        if end_ref is not None:
            elapsed_s = int(max(0, (end_ref - started).total_seconds()))
    overdue = bool(
        status == "running"
        and timeout_s is not None
        and elapsed_s is not None
        and elapsed_s > timeout_s
    )

    log_info = log_hint(job_dir, meta, status, process_alive)
    outer_path = job_dir / "run.outer.log"
    outer_info = file_stat_hint(outer_path) if outer_path.is_file() else None

    warnings: list[str] = []
    if meta_error:
        warnings.append(meta_error)
    if status == "running" and not process_alive:
        warnings.append("meta.json 仍为 running，但本机未检测到存活进程（可能被强杀、机器重启，或记录来自其他机器）")
    if pid_note and status == "running":
        warnings.append(pid_note)
    if overdue:
        warnings.append(f"运行时长 {fmt_duration(elapsed_s)} 已超过 timeout_s={timeout_s}s")
    if (
        status == "running"
        and process_alive
        and log_info.get("exists")
        and log_info.get("size") == 0
        and elapsed_s is not None
        and elapsed_s >= 300
    ):
        warnings.append("已运行超过 5 分钟但 pi.log 仍为 0 字节；如工作区也无更新，请确认启动包装带了 </dev/null")

    report: dict[str, Any] = {
        "id": job_dir.name,
        "status": status,
        "started_at": iso(started) or meta.get("started_at"),
        "ended_at": iso(ended) or meta.get("ended_at"),
        "elapsed_s": elapsed_s,
        "timeout_s": timeout_s,
        "overdue": overdue,
        "summary": meta.get("summary"),
        "model": meta.get("model"),
        "repo": meta.get("repo"),
        "branch": meta.get("branch"),
        "baseline": meta.get("baseline"),
        "prompt_path": prompt_str,
        "pid": pid,
        "pid_source": pid_source if pid is not None else None,
        "pid_alive": alive,
        "pi_cmd_alive": cmd_alive,
        "process_alive": process_alive,
        "relay_of": meta.get("relay_of"),
        "exit_code": meta.get("exit_code"),
        "note": meta.get("note"),
        "log": log_info,
        "git": git_info(meta.get("repo"), meta.get("baseline"), detailed=detailed),
        "handoff": handoff_snippets(meta.get("repo")) if detailed else [],
    }
    if outer_info is not None:
        report["outer_log"] = outer_info
    if warnings:
        report["warnings"] = warnings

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


def list_jobs(root: Path) -> list[tuple[Path, dict[str, Any], str | None]]:
    jobs: list[tuple[datetime | None, Path, dict[str, Any], str | None]] = []
    if not root.is_dir():
        return []
    for child in root.iterdir():
        if not child.is_dir() or child.name.startswith("."):
            continue
        meta, err = load_meta(child)
        if meta is None and err is None:
            continue
        meta_obj = meta if meta is not None else {}
        jobs.append((parse_ts(meta_obj.get("started_at")), child, meta_obj, err))
    jobs.sort(key=lambda x: (x[0] is None, -(x[0].timestamp() if x[0] else 0), x[1].name))
    return [(p, m, e) for _, p, m, e in jobs]


def print_list(reports: list[dict[str, Any]]) -> None:
    if not reports:
        print("没有找到任务记录。")
        return
    for r in reports:
        flags: list[str] = []
        if r["status"] == "running":
            flags.append("进程在" if r.get("process_alive") else "进程未见")
            if r.get("overdue"):
                flags.append("已超时")
        elif r.get("process_alive"):
            flags.append("仍有进程")
        flag_s = (" " + "/".join(flags)) if flags else ""
        git = r.get("git") or {}
        n = len(git.get("commits_since_baseline") or [])
        git_s = f"  +{n}提交" if n else ""
        dur = fmt_duration(r.get("elapsed_s")) if r.get("elapsed_s") is not None else ""
        dur_s = f"  ({dur})" if dur else ""
        print(
            f"{r['id']}\t{r['status']}{flag_s}{dur_s}{git_s}\t{r.get('started_at') or '-'}\t{r.get('summary') or ''}"
        )


def print_detail(r: dict[str, Any]) -> None:
    print(f"id:        {r['id']}")
    print(f"status:    {r['status']}")
    print(f"summary:   {r.get('summary') or '-'}")
    print(f"model:     {r.get('model') or '-'}")
    print(f"started:   {r.get('started_at') or '-'}")
    print(f"ended:     {r.get('ended_at') or '-'}")
    if r.get("elapsed_s") is not None or r.get("timeout_s") is not None:
        el = fmt_duration(r.get("elapsed_s"))
        to = f"{r['timeout_s']}s ({fmt_duration(r['timeout_s'])})" if r.get("timeout_s") else "-"
        ov = "  [OVERDUE]" if r.get("overdue") else ""
        print(f"duration:  {el}  timeout={to}{ov}")
    pid_src = f" ({r['pid_source']})" if r.get("pid_source") == "run.pid" else ""
    print(f"pid:       {r.get('pid')}{pid_src}  alive={r.get('pid_alive')}  pi_cmd={r.get('pi_cmd_alive')}")
    if r.get("relay_of"):
        print(f"relay_of:  {r['relay_of']}")
    if r.get("exit_code") is not None:
        print(f"exit_code: {r['exit_code']}")
    if r.get("note"):
        print(f"note:      {r['note']}")
    for w in r.get("warnings") or []:
        print(f"warning:   {w}")
    log = r.get("log") or {}
    size = log.get("size")
    lines_s = f"  lines={log['nonempty_lines']}" if "nonempty_lines" in log else ""
    print(f"log:       {log.get('path')}  size={size}{lines_s}  mtime={log.get('mtime', '-')}")
    if log.get("note"):
        print(f"           {log['note']}")
    outer = r.get("outer_log")
    if outer and outer.get("exists"):
        ol = f"  lines={outer['nonempty_lines']}" if "nonempty_lines" in outer else ""
        print(f"outer_log: {outer.get('path')}  size={outer.get('size')}{ol}  mtime={outer.get('mtime', '-')}")
    git = r.get("git")
    if git:
        print(f"repo:      {git.get('repo')}  {git.get('branch') or r.get('branch') or ''}  HEAD={git.get('head')}")
        commits = git.get("commits_since_baseline") or []
        if r.get("baseline"):
            print(f"baseline:  {r['baseline']}  (+{len(commits)} commits)")
        if git.get("baseline_error"):
            print(f"           baseline 不可达：{git['baseline_error']}")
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
    extra = r.get("extra")
    if extra:
        print("extra:")
        for k, v in extra.items():
            print(f"  {k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v}")


def main() -> int:
    parser = argparse.ArgumentParser(description="查看 Pi 任务状态（pi-jobs/<id>/meta.json）")
    parser.add_argument("job_id", nargs="?", help="任务目录名")
    parser.add_argument("--dir", "-d", default=None, help="pi-jobs 目录")
    parser.add_argument("-n", type=int, default=15, help="列表条数，默认 15")
    parser.add_argument("--json", action="store_true", help="JSON 输出")
    args = parser.parse_args()
    raw_dir = args.dir or os.environ.get("PI_JOBS_DIR")
    root = Path(os.path.expanduser(raw_dir)) if raw_dir else resolve_default_dir()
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

    procs = snapshot_processes()

    if args.job_id:
        if "/" in args.job_id or args.job_id in {".", ".."}:
            print("任务 id 不合法", file=sys.stderr)
            return 2
        job_dir = root / args.job_id
        meta, err = load_meta(job_dir) if job_dir.is_dir() else (None, None)
        if meta is None and err is None:
            print(f"找不到任务：{args.job_id}", file=sys.stderr)
            return 2
        report = job_report(job_dir, meta or {}, procs=procs, detailed=True, meta_error=err)
        if args.json:
            print(json.dumps({"ok": True, "dir": str(root), "job": report}, ensure_ascii=False, indent=2))
        else:
            print_detail(report)
        return 0

    items = list_jobs(root)[: max(0, args.n)]
    reports = [job_report(p, m, procs=procs, detailed=args.json, meta_error=e) for p, m, e in items]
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
