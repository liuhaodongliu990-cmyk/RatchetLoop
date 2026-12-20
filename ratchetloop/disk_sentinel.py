"""Disk free-space sentinel, link-safe stale worktree reaper, build-cache guard, and artifact rotator."""

from __future__ import annotations

import csv
import io
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ratchetloop.sandbox import (
    build_scrubbed_env,
    is_link_or_reparse_point,
    unlink_all_links_in_tree,
)

DEFAULT_HARD_FLOOR_FREE_GB = 15.0
DEFAULT_WARN_LOW_FREE_GB = 30.0
DEFAULT_STALE_WORKTREE_HOURS = 6.0
DEFAULT_ARTIFACT_TTL_DAYS = 30.0
DEFAULT_CACHE_BUDGET_GB = 4.0
DEFAULT_CACHE_STALE_MINUTES = 10.0


def _force_writable(func: Any, path: str, _exc_info: Any) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def check_disk_space(
    path: Path | str = ".",
    *,
    hard_floor_gb: float = DEFAULT_HARD_FLOOR_FREE_GB,
    warn_low_gb: float = DEFAULT_WARN_LOW_FREE_GB,
) -> Dict[str, Any]:
    """Inspect free disk capacity against hard-floor and warning thresholds."""
    usage = shutil.disk_usage(str(path))
    free_gb = round(usage.free / (1024 ** 3), 2)
    total_gb = round(usage.total / (1024 ** 3), 2)
    used_gb = round(usage.used / (1024 ** 3), 2)

    if free_gb < hard_floor_gb:
        status = "CRITICAL_DISK_FLOOR"
    elif free_gb < warn_low_gb:
        status = "WARN_LOW_DISK"
    else:
        status = "HEALTHY"

    return {
        "path": str(path),
        "status": status,
        "free_gb": free_gb,
        "used_gb": used_gb,
        "total_gb": total_gb,
        "hard_floor_gb": hard_floor_gb,
        "warn_low_gb": warn_low_gb,
        "healthy_to_proceed": status != "CRITICAL_DISK_FLOOR",
    }


def list_active_processes(target_names: Iterable[str]) -> List[str]:
    """Return active OS processes matching `target_names` (fails closed on probe error)."""
    wanted = {n.strip().lower() for n in target_names if n.strip()}
    if not wanted:
        return []
    try:
        if os.name == "nt":
            res = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                check=False,
            )
            if res.returncode != 0:
                return ["<process_probe_unavailable>"]
            found: List[str] = []
            for row in csv.reader(io.StringIO(res.stdout)):
                if row and row[0].strip().lower() in wanted:
                    found.append(row[0].strip())
            return found

        res = subprocess.run(
            ["ps", "-eo", "comm="],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        if res.returncode != 0:
            return ["<process_probe_unavailable>"]
        found = []
        for line in res.stdout.splitlines():
            name = os.path.basename(line.strip())
            if name.lower() in wanted:
                found.append(name)
        return found
    except (OSError, subprocess.SubprocessError):
        return ["<process_probe_unavailable>"]


def scan_dir_stats(root: Path) -> Tuple[int, int]:
    """Return `(total_bytes, file_count)` under `root` without following junctions/symlinks."""
    if not root.exists() or is_link_or_reparse_point(root):
        return 0, 0
    total_bytes = 0
    file_count = 0
    stack: List[Path] = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    ep = Path(entry.path)
                    try:
                        if entry.is_symlink() or is_link_or_reparse_point(ep):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(ep)
                        elif entry.is_file(follow_symlinks=False):
                            total_bytes += entry.stat(follow_symlinks=False).st_size
                            file_count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total_bytes, file_count


def prune_cache_dir_to_budget(
    cache_dir: Path,
    *,
    budget_gb: float = DEFAULT_CACHE_BUDGET_GB,
    stale_minutes: float = DEFAULT_CACHE_STALE_MINUTES,
    preserve_toplevel: Iterable[str] = ("README", "trim.txt", ".keep"),
    guard_process_names: Iterable[str] = (),
    active_processes: Optional[Iterable[str]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Non-destructively prune stale files in a build/test cache directory when over budget."""
    now = time.time() if now_ts is None else now_ts
    cutoff = now - (stale_minutes * 60.0)
    budget_bytes = int(max(0.0, budget_gb) * (1024 ** 3))
    preserve = set(preserve_toplevel)

    if not cache_dir.is_dir() or is_link_or_reparse_point(cache_dir):
        return {
            "cache_dir": str(cache_dir),
            "exists": False,
            "action": "missing_noop",
            "bytes_before": 0,
            "bytes_after": 0,
            "reclaimed_bytes": 0,
        }

    bytes_before, files_before = scan_dir_stats(cache_dir)
    active = list(active_processes) if active_processes is not None else list_active_processes(guard_process_names)

    if bytes_before < budget_bytes:
        return {
            "cache_dir": str(cache_dir),
            "exists": True,
            "action": "within_budget_noop",
            "budget_gb": budget_gb,
            "bytes_before": bytes_before,
            "bytes_after": bytes_before,
            "files_before": files_before,
            "reclaimed_bytes": 0,
            "active_guard_processes": active,
        }

    removed_files = 0
    kept_fresh_files = 0
    reclaimed_bytes = 0
    errors: List[str] = []

    stack: List[Path] = [cache_dir]
    while stack:
        cur = stack.pop()
        is_top = cur == cache_dir
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    ep = Path(entry.path)
                    try:
                        if entry.is_symlink() or is_link_or_reparse_point(ep):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(ep)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        if is_top and entry.name in preserve:
                            continue
                        st = entry.stat(follow_symlinks=False)
                        if st.st_mtime <= cutoff:
                            ep.unlink(missing_ok=True)
                            removed_files += 1
                            reclaimed_bytes += st.st_size
                        else:
                            kept_fresh_files += 1
                    except OSError as exc:
                        errors.append(f"{entry.name}: {exc}")
        except OSError:
            continue

    bytes_after, files_after = scan_dir_stats(cache_dir)
    return {
        "cache_dir": str(cache_dir),
        "exists": True,
        "action": "pruned_stale_files" if not active else "pruned_stale_files_while_active",
        "budget_gb": budget_gb,
        "bytes_before": bytes_before,
        "bytes_after": bytes_after,
        "files_before": files_before,
        "files_after": files_after,
        "removed_files": removed_files,
        "kept_fresh_files": kept_fresh_files,
        "reclaimed_bytes": reclaimed_bytes,
        "reclaimed_gb": round(reclaimed_bytes / (1024 ** 3), 3),
        "still_over_budget": bytes_after >= budget_bytes,
        "active_guard_processes": active,
        "errors": errors[:20],
    }


def reap_stale_worktrees(
    worktree_root: Path,
    target_repo: Path,
    *,
    max_age_hours: float = DEFAULT_STALE_WORKTREE_HOURS,
    protected_ids: Iterable[str] = (),
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Clean stale worktrees under `worktree_root`, ALWAYS unlinking junctions/symlinks first."""
    now = time.time() if now_ts is None else now_ts
    cutoff = now - (max_age_hours * 3600.0)
    protected = set(protected_ids) | {".empty_home"}

    reaped: List[str] = []
    unlinked_links: List[str] = []

    if not worktree_root.exists():
        return {"reaped_worktrees": reaped, "unlinked_links": unlinked_links}

    env = build_scrubbed_env(empty_home=worktree_root / ".empty_home")
    for entry in sorted(worktree_root.iterdir()):
        if entry.name in protected or entry.name.startswith("."):
            continue
        try:
            mtime = entry.stat().st_mtime
        except OSError:
            continue
        if mtime > cutoff:
            continue

        unlinked = unlink_all_links_in_tree(entry)
        unlinked_links.extend(unlinked)

        if target_repo.exists():
            subprocess.run(
                ["git", "-C", str(target_repo), "worktree", "remove", "--force", str(entry)],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
        if entry.exists():
            unlink_all_links_in_tree(entry)
            if entry.is_dir():
                shutil.rmtree(entry, onerror=_force_writable)
            else:
                entry.unlink(missing_ok=True)
        reaped.append(str(entry))

    if reaped and target_repo.exists():
        subprocess.run(
            ["git", "-C", str(target_repo), "worktree", "prune"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    return {"reaped_worktrees": reaped, "unlinked_links": unlinked_links}


def rotate_run_artifacts(
    runs_dir: Path,
    *,
    ttl_days: float = DEFAULT_ARTIFACT_TTL_DAYS,
    extensions: Iterable[str] = (".patch", ".log", ".jsonl"),
    offload_dir: Optional[Path] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Rotate or offload expired `.patch` / `.log` / `.jsonl` artifacts from `memory/runs/`."""
    now = time.time() if now_ts is None else now_ts
    cutoff = now - (ttl_days * 86400.0)
    exts = {e.lower() for e in extensions}
    offloaded: List[str] = []
    deleted: List[str] = []

    if not runs_dir.exists():
        return {"offloaded": offloaded, "deleted": deleted}

    offload_ok = False
    if offload_dir is not None:
        try:
            offload_dir.mkdir(parents=True, exist_ok=True)
            offload_ok = offload_dir.is_dir()
        except OSError:
            offload_ok = False

    for item in sorted(runs_dir.rglob("*")):
        if not item.is_file() or item.suffix.lower() not in exts:
            continue
        try:
            mtime = item.stat().st_mtime
        except OSError:
            continue
        if mtime > cutoff:
            continue

        if offload_ok and offload_dir is not None:
            rel = item.relative_to(runs_dir)
            dest = offload_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(item), str(dest))
            offloaded.append(str(dest))
        else:
            item.unlink(missing_ok=True)
            deleted.append(str(item))

    return {"offloaded": offloaded, "deleted": deleted}
