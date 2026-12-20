"""Cross-platform short-path Git worktree sandbox, safe link manager, and env/command firewall."""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

WINDOWS_MAX_PATH_LIMIT = 260
DEFAULT_WORKTREE_ID_MAX_LEN = 12
WORKTREE_ID_SAFE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

DEFAULT_ENV_STRIP_PATTERNS: Tuple[str, ...] = (
    "*API_KEY*",
    "*SECRET*",
    "*TOKEN*",
    "*PASSWORD*",
    "*PASSWD*",
    "*PRIVATE_KEY*",
    "OPENAI_*",
    "ANTHROPIC_*",
    "GEMINI_*",
    "DEEPSEEK_*",
    "SSH_*",
    "AWS_*",
    "AZURE_*",
    "GCP_*",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "NPM_TOKEN",
    "PYPI_TOKEN",
)

DEFAULT_ENV_SAFE_ALLOWLIST: Tuple[str, ...] = (
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "OS",
    "LOCALAPPDATA",
    "APPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES",
    "CUDA_PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TZ",
    "XDG_CACHE_HOME",
)

DEFAULT_FORBIDDEN_EXECUTABLES: Tuple[str, ...] = (
    "ssh",
    "ssh.exe",
    "scp",
    "scp.exe",
    "sftp",
    "sftp.exe",
    "rsync",
)

DEFAULT_FORBIDDEN_MUTATION_COMMANDS: Tuple[str, ...] = (
    "npm install",
    "npm ci",
    "npm update",
    "npm uninstall",
    "npm i ",
    "pnpm install",
    "yarn install",
)

_GIT_GLOBAL_PREFIX = (
    r"\bgit(?:\.exe)?\s+(?:(?:-[Cc]\s+\S+|--(?:git-dir|work-tree|namespace|config-env)(?:=|\s+)\S+|-\w+)\s+)*"
)

DEFAULT_FORBIDDEN_GIT_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(_GIT_GLOBAL_PREFIX + r"push\b", re.I),
    re.compile(_GIT_GLOBAL_PREFIX + r"remote\b", re.I),
    re.compile(_GIT_GLOBAL_PREFIX + r"config\b", re.I),
    re.compile(_GIT_GLOBAL_PREFIX + r"worktree\b", re.I),
    re.compile(_GIT_GLOBAL_PREFIX + r"checkout\s+(?:main|master)\b", re.I),
    re.compile(_GIT_GLOBAL_PREFIX + r"reset\s+--hard\b", re.I),
    re.compile(_GIT_GLOBAL_PREFIX + r"add\s+(?:-A\b|--all\b|\.(?:/|\s|$|[;|&])|\*)", re.I),
    re.compile(_GIT_GLOBAL_PREFIX + r"gc\b.*--prune=now\b", re.I),
    re.compile(_GIT_GLOBAL_PREFIX + r"prune\b", re.I),
)


class SandboxError(RuntimeError):
    """Raised when a sandbox isolation, path-length, or link safety invariant fails."""


@dataclass
class SandboxPolicy:
    """Configurable process, filesystem, and command isolation policy."""

    worktree_id_max_len: int = DEFAULT_WORKTREE_ID_MAX_LEN
    longest_tracked_rel_chars: int = 0
    enforce_windows_max_path: bool = True
    env_strip_patterns: Tuple[str, ...] = DEFAULT_ENV_STRIP_PATTERNS
    env_safe_allowlist: Tuple[str, ...] = DEFAULT_ENV_SAFE_ALLOWLIST
    pinned_bin_dirs: Tuple[Path, ...] = ()
    forced_env: Dict[str, str] = field(default_factory=dict)
    shared_dir_links: List[Dict[str, Any]] = field(default_factory=list)
    blocked_host_ports: Tuple[int, ...] = ()
    blocked_hosts: Tuple[str, ...] = ()
    forbidden_executables: Tuple[str, ...] = DEFAULT_FORBIDDEN_EXECUTABLES
    forbidden_mutation_commands: Tuple[str, ...] = DEFAULT_FORBIDDEN_MUTATION_COMMANDS

    @classmethod
    def from_boundaries(cls, boundaries: Dict[str, Any]) -> "SandboxPolicy":
        sb = boundaries.get("sandbox") if isinstance(boundaries.get("sandbox"), dict) else {}
        pi = boundaries.get("process_isolation") if isinstance(boundaries.get("process_isolation"), dict) else {}

        env_strip = tuple(pi.get("env_strip_patterns") or DEFAULT_ENV_STRIP_PATTERNS)
        env_allow = tuple(pi.get("env_safe_allowlist") or DEFAULT_ENV_SAFE_ALLOWLIST)
        pinned = tuple(Path(p) for p in (sb.get("pinned_bin_dirs") or ()) if str(p).strip())
        forced = {str(k): str(v) for k, v in (pi.get("forced_env") or {}).items()}
        links = list(sb.get("shared_dir_links") or ())
        ports = tuple(int(p) for p in (pi.get("blocked_host_ports") or ()))
        hosts = tuple(str(h).strip() for h in (pi.get("blocked_hosts") or ()) if str(h).strip())
        forbid_exec = tuple(
            str(e).strip().lower() for e in (pi.get("forbid_executables_in_builder") or DEFAULT_FORBIDDEN_EXECUTABLES)
        )
        forbid_mut = tuple(
            str(c).strip().lower() for c in (pi.get("forbid_mutation_commands") or DEFAULT_FORBIDDEN_MUTATION_COMMANDS)
        )
        return cls(
            worktree_id_max_len=int(sb.get("worktree_id_max_len") or DEFAULT_WORKTREE_ID_MAX_LEN),
            longest_tracked_rel_chars=int(sb.get("longest_tracked_rel_chars") or 0),
            enforce_windows_max_path=bool(sb.get("enforce_windows_max_path", True)),
            env_strip_patterns=env_strip,
            env_safe_allowlist=env_allow,
            pinned_bin_dirs=pinned,
            forced_env=forced,
            shared_dir_links=links,
            blocked_host_ports=ports,
            blocked_hosts=hosts,
            forbidden_executables=forbid_exec,
            forbidden_mutation_commands=forbid_mut,
        )


def validate_worktree_id(
    wt_id: str,
    worktree_root: Path,
    *,
    max_len: int = DEFAULT_WORKTREE_ID_MAX_LEN,
    longest_tracked_rel_chars: int = 0,
    enforce_windows_max_path: bool = True,
) -> Path:
    """Validate short, safe worktree identifier and check Windows MAX_PATH headroom."""
    if not wt_id or len(wt_id) > max_len or not WORKTREE_ID_SAFE_RE.match(wt_id):
        raise SandboxError(
            f"Invalid worktree id {wt_id!r}: must match ^[a-z0-9][a-z0-9_-]*$ with length <= {max_len}"
        )
    wt_path = worktree_root / wt_id
    if enforce_windows_max_path and os.name == "nt" and longest_tracked_rel_chars > 0:
        projected = len(str(wt_path)) + 1 + longest_tracked_rel_chars
        if projected >= WINDOWS_MAX_PATH_LIMIT - 20:
            raise SandboxError(
                f"Worktree path {wt_path} projects {projected} chars (>={WINDOWS_MAX_PATH_LIMIT - 20} MAX_PATH safety ceiling)"
            )
    return wt_path


def is_link_or_reparse_point(path: Path) -> bool:
    """Detect POSIX symlink or Windows NTFS junction/reparse point without following it."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    if hasattr(st, "st_file_attributes"):
        # FILE_ATTRIBUTE_REPARSE_POINT = 0x400
        if st.st_file_attributes & 0x400:
            return True
    return os.path.islink(path)


def create_shared_dir_link(link_path: Path, target_dir: Path) -> None:
    """Create a directory link (`mklink /J` on Windows, symlink on POSIX) safely."""
    if not target_dir.is_dir():
        raise SandboxError(f"Shared directory link target does not exist: {target_dir}")
    link_path.parent.mkdir(parents=True, exist_ok=True)
    if is_link_or_reparse_point(link_path):
        unlink_shared_dir_link(link_path)
    elif link_path.exists():
        raise SandboxError(f"Refusing to overwrite real directory with link: {link_path}")

    if os.name == "nt":
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(target_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0 or not is_link_or_reparse_point(link_path):
            raise SandboxError(
                f"Failed to create NTFS junction {link_path} -> {target_dir}: {res.stderr or res.stdout}"
            )
    else:
        os.symlink(target_dir, link_path, target_is_directory=True)


def unlink_shared_dir_link(link_path: Path) -> bool:
    """Remove a directory junction or symlink WITHOUT deleting target contents."""
    if not os.path.lexists(link_path):
        return False
    if not is_link_or_reparse_point(link_path):
        raise SandboxError(f"Safety abort: {link_path} is a real directory, not a junction/symlink!")
    if os.name == "nt":
        try:
            os.rmdir(link_path)
        except OSError:
            res = subprocess.run(
                ["cmd", "/c", "rmdir", str(link_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0 and os.path.lexists(link_path):
                raise SandboxError(f"Failed to unlink junction {link_path}: {res.stderr}")
    else:
        os.unlink(link_path)
    return True


def unlink_all_links_in_tree(root: Path) -> List[str]:
    """Walk `root` top-down without following links and unlink every junction/symlink first."""
    unlinked: List[str] = []
    if not os.path.lexists(root):
        return unlinked
    if is_link_or_reparse_point(root):
        unlink_shared_dir_link(root)
        unlinked.append(str(root))
        return unlinked

    for dirpath, dirnames, _ in os.walk(root, topdown=True, followlinks=False):
        keep_dirs: List[str] = []
        for d in dirnames:
            candidate = Path(dirpath) / d
            if is_link_or_reparse_point(candidate):
                unlink_shared_dir_link(candidate)
                unlinked.append(str(candidate))
            else:
                keep_dirs.append(d)
        dirnames[:] = keep_dirs
    return unlinked


def build_scrubbed_env(
    *,
    base_env: Optional[Dict[str, str]] = None,
    empty_home: Optional[Path] = None,
    sandbox_gitconfig: Optional[Path] = None,
    policy: Optional[SandboxPolicy] = None,
    extra_env: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Construct an allowlisted process environment stripped of secrets and host credentials."""
    pol = policy or SandboxPolicy()
    src = dict(os.environ if base_env is None else base_env)

    clean: Dict[str, str] = {}
    allow_upper = {k.upper() for k in pol.env_safe_allowlist}
    for k_actual, val in src.items():
        ku = k_actual.upper()
        if ku in allow_upper and not any(fnmatch.fnmatch(ku, pat.upper()) for pat in pol.env_strip_patterns):
            clean[k_actual] = val

    path_entries: List[str] = []
    for p in pol.pinned_bin_dirs:
        if p.exists():
            path_entries.append(str(p))

    orig_path = src.get("PATH") or src.get("Path") or ""
    for seg in orig_path.split(os.pathsep):
        seg_clean = seg.strip()
        if not seg_clean:
            continue
        if os.name == "nt" and "windowsapps" in seg_clean.lower():
            continue
        if seg_clean not in path_entries:
            path_entries.append(seg_clean)

    clean["PATH"] = os.pathsep.join(path_entries)
    clean["GIT_TERMINAL_PROMPT"] = "0"
    clean["GIT_CONFIG_NOSYSTEM"] = "1"

    if sandbox_gitconfig is not None and sandbox_gitconfig.exists():
        clean["GIT_CONFIG_GLOBAL"] = str(sandbox_gitconfig.resolve())
    elif os.name != "nt":
        clean["GIT_CONFIG_GLOBAL"] = "/dev/null"
    else:
        clean["GIT_CONFIG_GLOBAL"] = "NUL"

    if empty_home is not None:
        empty_home.mkdir(parents=True, exist_ok=True)
        resolved_home = str(empty_home.resolve())
        clean["HOME"] = resolved_home
        if os.name == "nt":
            clean["USERPROFILE"] = resolved_home

    for k, v in pol.forced_env.items():
        if any(fnmatch.fnmatch(k.upper(), pat.upper()) for pat in pol.env_strip_patterns):
            raise SandboxError(f"Refusing to inject secret-matching forced_env key: {k}")
        clean[k] = v

    if extra_env:
        for k, v in extra_env.items():
            if any(fnmatch.fnmatch(k.upper(), pat.upper()) for pat in pol.env_strip_patterns):
                raise SandboxError(f"Refusing to inject secret-matching env key into sandbox: {k}")
            clean[k] = v

    return clean


def resolve_sandbox_binary(binary: str, env: Dict[str, str]) -> str:
    """Resolve `binary` against `env['PATH']` to avoid parent-PATH leakage."""
    found = shutil.which(binary, path=env.get("PATH"))
    return found if found else binary


def validate_builder_command(
    command_line: str,
    *,
    policy: Optional[SandboxPolicy] = None,
) -> Tuple[bool, str]:
    """Deterministically block forbidden binaries, git mutations, dep writes, and host ports/IPs."""
    pol = policy or SandboxPolicy()
    cmd_lower = command_line.strip().lower()
    tokens = re.split(r"[\s;|&]+", cmd_lower)

    forbidden_execs = {e.lower() for e in pol.forbidden_executables}
    for tok in tokens:
        base = os.path.basename(tok.strip("\"'"))
        if base in forbidden_execs:
            return False, f"Forbidden executable in Builder sandbox: {base}"

    for pat in DEFAULT_FORBIDDEN_GIT_PATTERNS:
        if pat.search(command_line):
            return False, f"Forbidden git command in Builder sandbox: {pat.pattern}"

    for mut_cmd in pol.forbidden_mutation_commands:
        if mut_cmd and mut_cmd.lower() in cmd_lower:
            return False, f"Forbidden shared dependency mutation command: {mut_cmd}"

    for port in pol.blocked_host_ports:
        port_pat = re.compile(rf"(127\.0\.0\.1|localhost|0\.0\.0\.0|host\.docker\.internal):{port}\b", re.I)
        if port_pat.search(command_line):
            return False, f"Blocked access to protected host port :{port}"

    for host in pol.blocked_hosts:
        if re.search(rf"(?<![A-Za-z0-9.]){re.escape(host)}(?![A-Za-z0-9.])", command_line, re.I):
            return False, f"Blocked access to protected host/IP: {host}"

    return True, "OK"


def _force_writable(func: Any, path: str, _exc_info: Any) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def create_worktree(
    wt_id: str,
    target_repo: Path,
    worktree_root: Path,
    *,
    base_ref: str = "HEAD",
    branch_name: Optional[str] = None,
    policy: Optional[SandboxPolicy] = None,
    sandbox_gitconfig: Optional[Path] = None,
    mount_shared_links: bool = True,
) -> Dict[str, Any]:
    """Create an isolated Git worktree and optionally mount configured shared dependency links."""
    pol = policy or SandboxPolicy()
    wt_path = validate_worktree_id(
        wt_id,
        worktree_root,
        max_len=pol.worktree_id_max_len,
        longest_tracked_rel_chars=pol.longest_tracked_rel_chars,
        enforce_windows_max_path=pol.enforce_windows_max_path,
    )
    worktree_root.mkdir(parents=True, exist_ok=True)
    if wt_path.exists():
        raise SandboxError(f"Worktree path already exists: {wt_path}")

    env = build_scrubbed_env(
        empty_home=worktree_root / ".empty_home",
        sandbox_gitconfig=sandbox_gitconfig,
        policy=pol,
    )
    cmd = ["git", "-C", str(target_repo), "worktree", "add"]
    if branch_name:
        cmd.extend(["-B", branch_name, str(wt_path), base_ref])
    else:
        cmd.extend(["--detach", str(wt_path), base_ref])

    res = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)
    if res.returncode != 0:
        raise SandboxError(f"git worktree add failed: {res.stderr or res.stdout}")

    subprocess.run(
        ["git", "-C", str(wt_path), "config", "core.autocrlf", "false"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )

    mounted: List[str] = []
    if mount_shared_links:
        for spec in pol.shared_dir_links:
            if not isinstance(spec, dict):
                continue
            raw_target = str(spec.get("target") or "").strip()
            rel_dst = str(spec.get("worktree_rel") or "").strip()
            if not raw_target or not rel_dst:
                continue
            src_dir = Path(raw_target)
            if not src_dir.is_absolute():
                src_dir = (target_repo / src_dir).resolve()
            if src_dir.is_dir():
                dst_link = wt_path / rel_dst
                create_shared_dir_link(dst_link, src_dir)
                mounted.append(str(dst_link))

    return {
        "worktree_id": wt_id,
        "worktree_path": str(wt_path),
        "base_ref": base_ref,
        "branch": branch_name,
        "mounted_links": mounted,
    }


def remove_worktree(
    wt_id: str,
    target_repo: Path,
    worktree_root: Path,
    *,
    policy: Optional[SandboxPolicy] = None,
    sandbox_gitconfig: Optional[Path] = None,
) -> Dict[str, Any]:
    """Unlink ALL directory junctions/symlinks FIRST, then cleanly remove the Git worktree."""
    pol = policy or SandboxPolicy()
    wt_path = validate_worktree_id(
        wt_id,
        worktree_root,
        max_len=pol.worktree_id_max_len,
        longest_tracked_rel_chars=pol.longest_tracked_rel_chars,
        enforce_windows_max_path=pol.enforce_windows_max_path,
    )
    unlinked = unlink_all_links_in_tree(wt_path)
    env = build_scrubbed_env(
        empty_home=worktree_root / ".empty_home",
        sandbox_gitconfig=sandbox_gitconfig,
        policy=pol,
    )

    if wt_path.exists():
        res = subprocess.run(
            ["git", "-C", str(target_repo), "worktree", "remove", "--force", str(wt_path)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        if res.returncode != 0 and wt_path.exists():
            extra_unlinked = unlink_all_links_in_tree(wt_path)
            unlinked.extend(extra_unlinked)
            shutil.rmtree(wt_path, onerror=_force_writable)
            subprocess.run(
                ["git", "-C", str(target_repo), "worktree", "prune"],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )

    return {"worktree_id": wt_id, "removed_path": str(wt_path), "unlinked_links": unlinked}
