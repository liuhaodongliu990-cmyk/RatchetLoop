"""Anti-Git-bloat, zero-artifact, secret/PII, and LF byte-integrity pre-commit firewall."""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

DEFAULT_MAX_SINGLE_FILE_BYTES = 512 * 1024        # 512 KB
DEFAULT_MAX_TOTAL_STAGED_BYTES = 2 * 1024 * 1024  # 2 MB
DEFAULT_ALERT_DOT_GIT_GROWTH_MB = 25.0

DEFAULT_FORBIDDEN_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".exe", ".dll", ".so", ".dylib", ".a", ".o", ".obj", ".pdb", ".wasm",
        ".pyc", ".pyo", ".pyd", ".test", ".tsbuildinfo",
        ".pt", ".pth", ".onnx", ".npz", ".npy", ".safetensors", ".bin", ".gguf",
        ".zip", ".tar", ".gz", ".7z", ".rar",
        ".mp4", ".mov", ".avi", ".mkv", ".wav", ".mp3",
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico",
        ".pdf", ".pptx", ".docx", ".xls", ".xlsx",
        ".sql", ".db", ".sqlite", ".sqlite3", ".sqlite-wal", ".sqlite-shm",
        ".log", ".patch", ".dpapi", ".key", ".crt", ".pem",
    }
)

DEFAULT_FORBIDDEN_DIR_GLOBS: Tuple[str, ...] = (
    "dist/*", "*/dist/*",
    "build/*", "*/build/*",
    "out/*", "*/out/*",
    "node_modules/*", "*/node_modules/*",
    "__pycache__/*", "*/__pycache__/*",
    ".vite/*", "*/.vite/*",
    "coverage/*", "*/coverage/*",
    "outputs/*",
    "logs/*", "*/logs/*",
    "backups/*",
    "certs/*", "*/certs/*",
)

DEFAULT_FORBIDDEN_SECRET_PATH_GLOBS: Tuple[str, ...] = (
    ".env", "*/.env", ".env.*", "*/.env.*",
    "*.local.yaml", "*.local.yml", "*.local.json", "*.private.json",
    "memory/memory_index.sqlite*",
    "memory/val_gateway.jsonl",
    "memory/runs/*",
)

DEFAULT_SECRET_CONTENT_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"),
    re.compile(
        r"(?i)(?:api[_-]?key|secret|password)\s*[:=]\s*['\"](?!REPLACE_|sk-synthetic|qa-synthetic|rl-gw-|test-|dummy|example)[A-Za-z0-9_\-]{20,}['\"]"
    ),
    re.compile(
        r"(?im)^\s*(?:[a-z0-9_.-]*(?:api[_-]?key|secret|password))\s*[:=]\s*(?!['\"$\s<]|REPLACE_|sk-synthetic|qa-synthetic|rl-gw-|test-|dummy|example|your_)(?:sk-[A-Za-z0-9_\-]{16,}|ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|AIza[A-Za-z0-9_\-]{20,}|[A-Za-z0-9_\-]{24,})\s*(?:#.*)?$"
    ),
)


class GitHygieneError(RuntimeError):
    """Raised when staged changes violate anti-bloat, secret, or integrity invariants."""


@dataclass
class HygienePolicy:
    """Configurable pre-commit firewall parameters loaded from boundaries.yaml."""

    max_single_file_bytes: int = DEFAULT_MAX_SINGLE_FILE_BYTES
    max_total_staged_bytes: int = DEFAULT_MAX_TOTAL_STAGED_BYTES
    reject_null_byte_or_non_utf8: bool = True
    forbidden_extensions: frozenset[str] = DEFAULT_FORBIDDEN_EXTENSIONS
    forbidden_dir_globs: Tuple[str, ...] = DEFAULT_FORBIDDEN_DIR_GLOBS
    forbidden_secret_path_globs: Tuple[str, ...] = DEFAULT_FORBIDDEN_SECRET_PATH_GLOBS
    lf_strict_globs: Tuple[str, ...] = ()
    allow_example_suffixes: Tuple[str, ...] = (".example.yaml", ".example.yml", ".example.json", ".example")
    baseline_dot_git_mb: float = 0.0
    alert_dot_git_growth_mb: float = DEFAULT_ALERT_DOT_GIT_GROWTH_MB
    secret_content_patterns: Tuple[re.Pattern[str], ...] = field(default_factory=lambda: DEFAULT_SECRET_CONTENT_PATTERNS)

    @classmethod
    def from_boundaries(cls, boundaries: Dict[str, Any]) -> "HygienePolicy":
        fw = (
            boundaries.get("git_checkpoint_and_anti_bloat_firewall")
            if isinstance(boundaries.get("git_checkpoint_and_anti_bloat_firewall"), dict)
            else {}
        )
        pc = (
            fw.get("pre_commit_size_and_artifact_blocker")
            if isinstance(fw.get("pre_commit_size_and_artifact_blocker"), dict)
            else {}
        )
        ret = fw.get("retention_and_gc") if isinstance(fw.get("retention_and_gc"), dict) else {}

        ext_list = pc.get("forbidden_extensions")
        exts = frozenset(str(e).lower() for e in ext_list) if ext_list else DEFAULT_FORBIDDEN_EXTENSIONS
        dirs = tuple(str(d) for d in pc.get("forbidden_build_and_heavy_dirs") or DEFAULT_FORBIDDEN_DIR_GLOBS)
        extra_deny = tuple(str(p) for p in (boundaries.get("hard_locked_deny_all") or ()) if not str(p).startswith("!"))
        sec_globs = tuple(dict.fromkeys(list(DEFAULT_FORBIDDEN_SECRET_PATH_GLOBS) + list(extra_deny)))
        lf_globs = tuple(str(g) for g in (pc.get("lf_strict_globs") or ()))

        return cls(
            max_single_file_bytes=int(pc.get("max_single_staged_file_kb", 512)) * 1024,
            max_total_staged_bytes=int(pc.get("max_commit_staged_delta_kb", 2048)) * 1024,
            reject_null_byte_or_non_utf8=bool(pc.get("reject_null_byte_or_non_utf8_blobs", True)),
            forbidden_extensions=exts,
            forbidden_dir_globs=dirs,
            forbidden_secret_path_globs=sec_globs,
            lf_strict_globs=lf_globs,
            baseline_dot_git_mb=float(ret.get("baseline_target_dot_git_mb", 0.0)),
            alert_dot_git_growth_mb=float(ret.get("abnormal_dot_git_growth_alert_mb", DEFAULT_ALERT_DOT_GIT_GROWTH_MB)),
        )


def _match_glob(rel_path: str, pat: str) -> bool:
    """Match a POSIX relative path against standard or `**` glob patterns."""
    norm = rel_path.replace("\\", "/")
    p = pat.replace("\\", "/")
    candidates = [p]
    if "**/" in p:
        candidates.append(p.replace("**/", ""))
    if p.endswith("/**"):
        candidates.append(p[:-3] + "/*")
    return any(fnmatch.fnmatch(norm, c) or fnmatch.fnmatch(norm.lower(), c.lower()) for c in candidates)


def stage_allowlisted_files(
    repo: Path,
    rel_paths: Sequence[str],
    env: Optional[Dict[str, str]] = None,
) -> None:
    """Stage explicit allowlisted files ONLY (physically forbids `git add -A` or `git add .`)."""
    if not rel_paths:
        raise GitHygieneError("Refusing empty file list in stage_allowlisted_files")
    for p in rel_paths:
        norm = p.strip().replace("\\", "/")
        if norm in (".", "*", "-A", "--all") or norm.startswith("-"):
            raise GitHygieneError(f"Banned wildcard/flag in stage_allowlisted_files: {p!r}")

    res = subprocess.run(
        ["git", "-C", str(repo), "add", "--"] + list(rel_paths),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if res.returncode != 0:
        raise GitHygieneError(f"git add failed: {res.stderr or res.stdout}")


def get_staged_added_or_modified(
    repo: Path,
    env: Optional[Dict[str, str]] = None,
) -> List[Tuple[str, str]]:
    """Return `(status, norm_rel_path)` ONLY for newly added/modified/copied/renamed staged files."""
    res = subprocess.run(
        ["git", "-C", str(repo), "diff", "--cached", "--name-status", "-z"],
        capture_output=True,
        env=env,
        check=False,
    )
    if res.returncode != 0:
        raise GitHygieneError(f"git diff --cached failed: {res.stderr.decode('utf-8', 'replace')}")

    tokens = res.stdout.decode("utf-8", "surrogateescape").split("\0")
    entries: List[Tuple[str, str]] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok:
            i += 1
            continue
        status = tok[0].upper()
        if status in ("R", "C"):
            if i + 2 < len(tokens):
                entries.append((status, tokens[i + 2].replace("\\", "/")))
            i += 3
        else:
            if i + 1 < len(tokens):
                path = tokens[i + 1].replace("\\", "/")
                if status in ("A", "M", "T"):
                    entries.append((status, path))
            i += 2
    return entries


def _read_staged_blob(repo: Path, rel_path: str, env: Optional[Dict[str, str]] = None) -> bytes:
    res = subprocess.run(
        ["git", "-C", str(repo), "show", f":{rel_path}"],
        capture_output=True,
        env=env,
        check=False,
    )
    if res.returncode != 0:
        raise GitHygieneError(f"Unable to read staged blob :{rel_path}: {res.stderr.decode('utf-8', 'replace')}")
    return res.stdout


def inspect_staged_commit(
    repo: Path,
    *,
    policy: Optional[HygienePolicy] = None,
    rfc_waiver: bool = False,
    extra_forbidden_paths: Sequence[str] = (),
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Deterministically inspect staged added/modified files before a local commit."""
    pol = policy or HygienePolicy()
    staged = get_staged_added_or_modified(repo, env=env)
    violations: List[str] = []
    total_bytes = 0

    for _status, rel_path in staged:
        base_name = os.path.basename(rel_path)
        lower_rel = rel_path.lower()

        # 1. Secret & Layer-0 path blocker (exempting *.example.* templates)
        if not any(lower_rel.endswith(suf) for suf in pol.allow_example_suffixes):
            for pat in list(pol.forbidden_secret_path_globs) + list(extra_forbidden_paths):
                if _match_glob(rel_path, pat):
                    violations.append(f"Forbidden secret/Layer-0 path staged: {rel_path} (matched {pat})")
                    break

        # 2. Build/heavy dir blocker
        for dpat in pol.forbidden_dir_globs:
            if _match_glob(rel_path, dpat):
                violations.append(f"Forbidden build/heavy directory staged: {rel_path} (matched {dpat})")
                break

        # 3. Extension blocker
        _, ext = os.path.splitext(base_name.lower())
        if base_name.lower().endswith(".sqlite-wal") or base_name.lower().endswith(".sqlite-shm"):
            ext = ".sqlite-wal"
        if ext in pol.forbidden_extensions and not rfc_waiver:
            violations.append(f"Forbidden binary/artifact extension {ext!r} staged: {rel_path}")

        # 4. Blob size, null-byte sniffer, UTF-8 check, LF check, secret content regex
        blob = _read_staged_blob(repo, rel_path, env=env)
        size = len(blob)
        total_bytes += size

        if size > pol.max_single_file_bytes and not rfc_waiver:
            violations.append(
                f"Single staged file exceeds {pol.max_single_file_bytes // 1024} KB cap: {rel_path} ({size} bytes)"
            )

        if pol.reject_null_byte_or_non_utf8 and b"\x00" in blob:
            violations.append(
                f"Binary null-byte (\\x00) detected in staged blob (extensionless binary blocked): {rel_path}"
            )
            continue

        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError:
            if pol.reject_null_byte_or_non_utf8:
                violations.append(f"Non-UTF-8 binary content detected in staged blob: {rel_path}")
            continue

        # 5. Exact LF byte-hash preservation
        if any(_match_glob(rel_path, g) for g in pol.lf_strict_globs):
            if b"\r" in blob:
                violations.append(f"CRLF corruption detected in LF-locked file: {rel_path}")

        # 6. Secret content regex scan
        for spat in pol.secret_content_patterns:
            if spat.search(text):
                violations.append(f"Potential hardcoded credential/private-key pattern in {rel_path}")
                break

    if total_bytes > pol.max_total_staged_bytes and not rfc_waiver:
        violations.append(
            f"Total staged payload ({total_bytes} bytes) exceeds {pol.max_total_staged_bytes // 1024} KB commit cap"
        )

    return {
        "passed": len(violations) == 0,
        "staged_file_count": len(staged),
        "total_staged_bytes": total_bytes,
        "staged_files": [p for _, p in staged],
        "violations": violations,
    }


def measure_dot_git_mb(repo: Path) -> float:
    """Measure the disk footprint (MB) of a repository's `.git` common directory."""
    dot_git = repo / ".git"
    if dot_git.is_file():
        res = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
        )
        dot_git = (repo / res.stdout.strip()).resolve()
    total = 0
    for r, _, files in os.walk(dot_git):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(r, f))
            except OSError:
                pass
    return round(total / (1024 * 1024), 2)


def has_linked_worktrees(repo: Path, env: Optional[Dict[str, str]] = None) -> List[str]:
    """Return paths of linked Git worktrees attached to `repo`."""
    res = subprocess.run(
        ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    paths = [line[len("worktree "):].strip() for line in res.stdout.splitlines() if line.startswith("worktree ")]
    return paths[1:] if len(paths) > 1 else []


def run_safe_gc(
    repo: Path,
    *,
    baseline_mb: float = 0.0,
    alert_growth_mb: float = DEFAULT_ALERT_DOT_GIT_GROWTH_MB,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Run safe `git gc --auto`, STRICTLY NEVER `--prune=now` when linked worktrees exist."""
    linked = has_linked_worktrees(repo, env=env)
    before_mb = measure_dot_git_mb(repo)

    res = subprocess.run(
        ["git", "-C", str(repo), "gc", "--auto", "--quiet"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    after_mb = measure_dot_git_mb(repo)
    effective_base = baseline_mb if baseline_mb > 0 else before_mb
    growth_mb = round(after_mb - effective_base, 2)
    bloat_alert = growth_mb > alert_growth_mb

    return {
        "gc_exit_code": res.returncode,
        "linked_worktrees_count": len(linked),
        "prune_now_forbidden": True,
        "dot_git_before_mb": before_mb,
        "dot_git_after_mb": after_mb,
        "baseline_mb": effective_base,
        "growth_over_baseline_mb": growth_mb,
        "bloat_alert": bloat_alert,
    }
