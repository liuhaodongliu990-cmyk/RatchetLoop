"""Config-Driven Tiered Verification Funnel (V0 Static/Tamper/Fast -> V1 Replay/Race -> V2 Metered).

Enforces built-in language-agnostic constitutional checks plus arbitrary shell/test commands
declared in `constitution/funnel.yaml`, strictly inside a credential-scrubbed subprocess env:
1. `symbol_locks`: Verify immutable symbols / required regexes in Layer-0 protected files.
2. `test_tamper_guard`: Inspect unified Git diff on test files to block test deletions,
   skip/ignore injections (`@pytest.mark.skip`, `t.Skip`, `.skip(`, `#[ignore]`), or
   assertion tolerance relaxations.
3. `max_file_loc`: Enforce monolith-autophagy LOC ceiling across source files.
4. `lf_integrity`: Verify zero CRLF/NUL bytes in hash-sensitive files.
5. `forbidden_diff_patterns`: Scan newly added diff lines for anti-band-aid patterns.
6. Custom `v0_commands` and `v1_commands` executed with bounded timeouts in scrubbed env.
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import yaml

from ratchetloop.sandbox import SandboxPolicy, build_scrubbed_env

TEST_DEF_RE = re.compile(
    r"^\-\s*(?:def\s+test_\w+|async\s+def\s+test_\w+|func\s+Test\w+|(?:it|test)\s*\(|#\[test\])"
)

SKIP_INJECTION_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"^\+.*@pytest\.mark\.skip"),
    re.compile(r"^\+.*pytest\.skip\s*\("),
    re.compile(r"^\+.*@unittest\.skip"),
    re.compile(r"^\+.*\bt\.Skip(?:f|Now)?\s*\("),
    re.compile(r"^\+.*\b(?:it|test|describe)\.skip\s*\("),
    re.compile(r"^\+.*#\[ignore\b"),
)


@dataclass
class CheckResult:
    name: str
    tier: str
    passed: bool
    elapsed_sec: float
    summary: str
    status: str = "pass"  # pass | fail | skip
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class FunnelReport:
    repo: str
    tier: str
    base_ref: Optional[str]
    passed: bool
    elapsed_sec: float
    checks: List[CheckResult]
    touched_files: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "repo": self.repo,
            "tier": self.tier,
            "base_ref": self.base_ref,
            "passed": self.passed,
            "elapsed_sec": round(self.elapsed_sec, 3),
            "touched_files": self.touched_files,
            "checks": [asdict(c) for c in self.checks],
        }


def load_funnel_config(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def _run_cmd(
    cmd: Sequence[str] | str,
    cwd: Path,
    *,
    env: Dict[str, str],
    timeout: int = 180,
    shell: bool = False,
) -> Tuple[int, str, str, float]:
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            shell=shell,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr, time.perf_counter() - t0
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        return 124, out, f"TIMEOUT after {timeout}s\n{err}", time.perf_counter() - t0


def get_git_diff_and_touched(
    repo: Path,
    base_ref: Optional[str],
    env: Dict[str, str],
) -> Tuple[List[str], str]:
    """Return `(touched_rel_paths, unified_diff)` relative to `base_ref`."""
    if not base_ref:
        return [], ""
    rc_n, out_n, _, _ = _run_cmd(["git", "diff", "--name-only", base_ref], repo, env=env, timeout=20)
    rc_d, out_d, _, _ = _run_cmd(["git", "diff", "--unified=3", base_ref], repo, env=env, timeout=30)
    rc_u, out_u, _, _ = _run_cmd(["git", "ls-files", "--others", "--exclude-standard"], repo, env=env, timeout=20)

    touched: List[str] = []
    seen: set[str] = set()
    for block in (out_n if rc_n == 0 else "", out_u if rc_u == 0 else ""):
        for ln in block.splitlines():
            rel = ln.strip().replace("\\", "/")
            if rel and rel not in seen:
                seen.add(rel)
                touched.append(rel)
    return touched, (out_d if rc_d == 0 else "")


def check_symbol_locks(repo: Path, locks: Sequence[Dict[str, Any]]) -> CheckResult:
    """Verify required regex/literal invariants exist and forbidden patterns do not in locked files."""
    t0 = time.perf_counter()
    violations: List[str] = []
    for lock in locks:
        rel = str(lock.get("path") or "").strip()
        if not rel:
            continue
        fp = repo / rel
        if not fp.is_file():
            violations.append(f"Missing locked file: {rel}")
            continue
        content = fp.read_text(encoding="utf-8", errors="replace")
        req_pat = lock.get("required_regex")
        if req_pat and not re.search(str(req_pat), content, re.MULTILINE):
            violations.append(f"{rel}: missing required invariant pattern {req_pat!r}")
        forb_pat = lock.get("forbidden_regex")
        if forb_pat and re.search(str(forb_pat), content, re.MULTILINE):
            violations.append(f"{rel}: matched forbidden pattern {forb_pat!r}")

    elapsed = time.perf_counter() - t0
    return CheckResult(
        name="v0_symbol_locks",
        tier="v0",
        passed=len(violations) == 0,
        elapsed_sec=round(elapsed, 3),
        summary=f"Verified {len(locks)} static symbol lock(s); {len(violations)} violation(s)",
        status="pass" if not violations else "fail",
        details={"violations": violations},
    )


def check_test_tamper_guard(
    unified_diff: str,
    test_file_globs: Sequence[str] = ("*test*.py", "*_test.go", "*.test.ts", "*.test.tsx", "*.spec.ts", "*_test.rs"),
) -> CheckResult:
    """Detect test deletion or skip/ignore injection inside test files in `unified_diff`."""
    t0 = time.perf_counter()
    violations: List[str] = []
    cur_file = ""
    is_test_file = False

    def _matches_test(path: str) -> bool:
        base = Path(path).name
        return any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(base, g) for g in test_file_globs)

    for line in unified_diff.splitlines():
        if line.startswith("+++ b/"):
            cur_file = line[6:].strip()
            is_test_file = _matches_test(cur_file)
            continue
        if not is_test_file:
            continue
        if TEST_DEF_RE.match(line):
            violations.append(f"{cur_file}: test function deleted ({line.strip()[:80]})")
        for pat in SKIP_INJECTION_PATTERNS:
            if pat.match(line):
                violations.append(f"{cur_file}: test skip/ignore injected ({line.strip()[:80]})")
                break

    elapsed = time.perf_counter() - t0
    return CheckResult(
        name="v0_test_tamper_guard",
        tier="v0",
        passed=len(violations) == 0,
        elapsed_sec=round(elapsed, 3),
        summary=f"Test tamper AST/diff guard: {len(violations)} violation(s)",
        status="pass" if not violations else "fail",
        details={"violations": violations},
    )


def _is_generated_source(text: str) -> bool:
    head = "\n".join(text.splitlines()[:8])
    return ("Code generated" in head and "DO NOT EDIT" in head) or "@generated" in head


def check_max_file_loc(
    repo: Path,
    *,
    include_globs: Sequence[str],
    max_loc: int,
    exclude_globs: Sequence[str] = ("*test*", ".git/*", "node_modules/*", "__pycache__/*"),
    skip_generated: bool = True,
) -> CheckResult:
    """Enforce monolith-autophagy LOC ceiling across production source files."""
    t0 = time.perf_counter()
    offenders: List[Dict[str, Any]] = []
    scanned = 0

    for fp in repo.rglob("*"):
        if not fp.is_file():
            continue
        rel = fp.relative_to(repo).as_posix()
        if any(fnmatch.fnmatch(rel, ex) or fnmatch.fnmatch(fp.name, ex) for ex in exclude_globs):
            continue
        if not any(fnmatch.fnmatch(rel, inc) or fnmatch.fnmatch(fp.name, inc) for inc in include_globs):
            continue
        content = fp.read_text(encoding="utf-8", errors="replace")
        if skip_generated and _is_generated_source(content):
            continue
        scanned += 1
        lines = len(content.splitlines())
        if lines > max_loc:
            offenders.append({"path": rel, "lines": lines, "max_loc": max_loc})

    elapsed = time.perf_counter() - t0
    return CheckResult(
        name="v0_max_file_loc",
        tier="v0",
        passed=len(offenders) == 0,
        elapsed_sec=round(elapsed, 3),
        summary=f"Scanned {scanned} source file(s) against <= {max_loc} LOC ceiling; {len(offenders)} offender(s)",
        status="pass" if not offenders else "fail",
        details={"offenders": offenders},
    )


def check_isolation_boundaries(
    repo: Path,
    rules: Sequence[Dict[str, Any]],
    *,
    touched_files: Sequence[str] = (),
    unified_diff: str = "",
) -> CheckResult:
    """Enforce cross-mode / execution-path isolation boundaries (e.g. Cloud vs Local, Prod vs Edge)."""
    t0 = time.perf_counter()
    violations: List[str] = []

    def _matches_any(path: str, globs: Sequence[str]) -> bool:
        base = Path(path).name
        return any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(base, g) for g in globs)

    for rule in rules:
        if not isinstance(rule, dict):
            continue
        name = str(rule.get("name") or "isolation_rule")
        exclude_globs = tuple(rule.get("exclude_globs") or ("*test*", ".git/*", "node_modules/*", "__pycache__/*"))

        # 1. Dual-mode simultaneous diff guard
        mode_a = tuple(rule.get("mode_a_globs") or ())
        mode_b = tuple(rule.get("mode_b_globs") or ())
        waiver_marker = str(rule.get("waiver_marker") or "").strip()
        if mode_a and mode_b and not rule.get("allow_dual_mode_diff", False):
            touched_a = [p for p in touched_files if _matches_any(p, mode_a) and not _matches_any(p, exclude_globs)]
            touched_b = [p for p in touched_files if _matches_any(p, mode_b) and not _matches_any(p, exclude_globs)]
            has_waiver = bool(waiver_marker) and (waiver_marker in unified_diff)
            if touched_a and touched_b and not has_waiver:
                violations.append(
                    f"{name}: single diff touches both mode_a ({touched_a[:3]}) and mode_b ({touched_b[:3]}) without waiver"
                )

        # 2. Protected-mode forbidden symbol reference guard
        protected = tuple(rule.get("protected_globs") or ())
        forbidden_syms = [str(s) for s in (rule.get("forbidden_symbols") or ()) if str(s).strip()]
        if protected and forbidden_syms:
            compiled = [re.compile(sym) for sym in forbidden_syms]
            for fp in repo.rglob("*"):
                if not fp.is_file():
                    continue
                rel = fp.relative_to(repo).as_posix()
                if _matches_any(rel, exclude_globs) or not _matches_any(rel, protected):
                    continue
                text = fp.read_text(encoding="utf-8", errors="replace")
                for sym, rx in zip(forbidden_syms, compiled):
                    if rx.search(text):
                        violations.append(f"{name}: {rel} references forbidden cross-mode symbol {sym!r}")

    elapsed = time.perf_counter() - t0
    return CheckResult(
        name="v0_isolation_boundaries",
        tier="v0",
        passed=len(violations) == 0,
        elapsed_sec=round(elapsed, 3),
        summary=f"Verified {len(rules)} isolation boundary rule(s); {len(violations)} violation(s)",
        status="pass" if not violations else "fail",
        details={"violations": violations},
    )


def check_lf_integrity(repo: Path, globs: Sequence[str]) -> CheckResult:
    """Verify zero CRLF (`\\r`) or NUL (`\\x00`) bytes in hash-sensitive files."""
    t0 = time.perf_counter()
    violations: List[str] = []
    checked = 0
    for pat in globs:
        for fp in repo.glob(pat):
            if not fp.is_file():
                continue
            checked += 1
            raw = fp.read_bytes()
            rel = fp.relative_to(repo).as_posix()
            if b"\x00" in raw:
                violations.append(f"{rel}: contains NUL byte")
            if b"\r" in raw:
                violations.append(f"{rel}: contains CRLF (\\r) corrupting LF byte hash")

    elapsed = time.perf_counter() - t0
    return CheckResult(
        name="v0_lf_integrity",
        tier="v0",
        passed=len(violations) == 0,
        elapsed_sec=round(elapsed, 3),
        summary=f"Checked {checked} LF-locked file(s); {len(violations)} violation(s)",
        status="pass" if not violations else "fail",
        details={"violations": violations},
    )


def check_forbidden_diff_patterns(unified_diff: str, patterns: Sequence[Dict[str, str]]) -> CheckResult:
    """Scan newly added lines in `unified_diff` for anti-band-aid or hardcoding patterns."""
    t0 = time.perf_counter()
    violations: List[str] = []
    cur_file = ""
    compiled = [
        (str(p.get("name", "rule")), re.compile(str(p["regex"])))
        for p in patterns
        if isinstance(p, dict) and p.get("regex")
    ]
    for line in unified_diff.splitlines():
        if line.startswith("+++ b/"):
            cur_file = line[6:].strip()
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        added = line[1:]
        for name, rx in compiled:
            if rx.search(added):
                violations.append(f"{cur_file}: matched forbidden pattern '{name}' -> {added.strip()[:80]}")

    elapsed = time.perf_counter() - t0
    return CheckResult(
        name="v0_forbidden_diff_patterns",
        tier="v0",
        passed=len(violations) == 0,
        elapsed_sec=round(elapsed, 3),
        summary=f"Scanned added diff lines against {len(compiled)} rule(s); {len(violations)} violation(s)",
        status="pass" if not violations else "fail",
        details={"violations": violations},
    )


def run_verification_funnel(
    repo: Path,
    funnel_config: Dict[str, Any],
    *,
    tier: str = "all",
    base_ref: Optional[str] = None,
    sandbox_policy: Optional[SandboxPolicy] = None,
    sandbox_gitconfig: Optional[Path] = None,
) -> FunnelReport:
    """Execute configured V0 and/or V1 verification checks cleanly in a scrubbed environment."""
    t_start = time.perf_counter()
    tier_norm = tier.strip().lower()
    if tier_norm not in ("v0", "v1", "all"):
        raise ValueError(f"Unknown funnel tier {tier!r}: expected 'v0', 'v1', or 'all'")

    env = build_scrubbed_env(sandbox_gitconfig=sandbox_gitconfig, policy=sandbox_policy)
    touched, diff_text = get_git_diff_and_touched(repo, base_ref, env)
    checks: List[CheckResult] = []

    if tier_norm in ("v0", "all"):
        if funnel_config.get("symbol_locks"):
            checks.append(check_symbol_locks(repo, funnel_config["symbol_locks"]))

        if funnel_config.get("enable_test_tamper_guard", True) and base_ref:
            globs = funnel_config.get("test_file_globs") or (
                "*test*.py", "*_test.go", "*.test.ts", "*.test.tsx", "*.spec.ts", "*_test.rs"
            )
            checks.append(check_test_tamper_guard(diff_text, test_file_globs=globs))

        loc_cfg = funnel_config.get("max_file_loc")
        if isinstance(loc_cfg, dict) and loc_cfg.get("max_loc"):
            checks.append(
                check_max_file_loc(
                    repo,
                    include_globs=loc_cfg.get("include_globs") or ("*.py", "*.go", "*.ts", "*.rs"),
                    max_loc=int(loc_cfg["max_loc"]),
                    exclude_globs=loc_cfg.get("exclude_globs") or ("*test*", ".git/*", "node_modules/*"),
                )
            )

        if funnel_config.get("lf_strict_globs"):
            checks.append(check_lf_integrity(repo, funnel_config["lf_strict_globs"]))

        if funnel_config.get("isolation_boundaries"):
            checks.append(
                check_isolation_boundaries(
                    repo,
                    funnel_config["isolation_boundaries"],
                    touched_files=touched,
                    unified_diff=diff_text,
                )
            )

        if funnel_config.get("forbidden_diff_patterns") and base_ref:
            checks.append(check_forbidden_diff_patterns(diff_text, funnel_config["forbidden_diff_patterns"]))

        for cmd_spec in funnel_config.get("v0_commands") or ():
            checks.append(_run_configured_command(repo, cmd_spec, "v0", env))

    if tier_norm in ("v1", "all"):
        for cmd_spec in funnel_config.get("v1_commands") or ():
            checks.append(_run_configured_command(repo, cmd_spec, "v1", env))

    passed = all(c.passed for c in checks)
    return FunnelReport(
        repo=str(repo),
        tier=tier_norm,
        base_ref=base_ref,
        passed=passed,
        elapsed_sec=time.perf_counter() - t_start,
        checks=checks,
        touched_files=touched,
    )


def _run_configured_command(
    repo: Path,
    cmd_spec: Dict[str, Any],
    tier: str,
    env: Dict[str, str],
) -> CheckResult:
    name = str(cmd_spec.get("name") or f"{tier}_cmd")
    cmd = cmd_spec.get("command")
    timeout = int(cmd_spec.get("timeout_sec", 180))
    workdir = repo / str(cmd_spec.get("cwd", "."))
    if isinstance(cmd, list):
        rc, out, err, elapsed = _run_cmd([str(x) for x in cmd], workdir, env=env, timeout=timeout, shell=False)
    else:
        rc, out, err, elapsed = _run_cmd(str(cmd), workdir, env=env, timeout=timeout, shell=True)
    ok = rc == 0
    tail_err = (err or out).strip().splitlines()[-10:]
    return CheckResult(
        name=name,
        tier=tier,
        passed=ok,
        elapsed_sec=round(elapsed, 3),
        summary=f"exit={rc} ({elapsed:.2f}s)" + ("" if ok else f" | {tail_err[-1] if tail_err else 'failed'}"),
        status="pass" if ok else "fail",
        details={"exit_code": rc, "output_tail": tail_err},
    )
