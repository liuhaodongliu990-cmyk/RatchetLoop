"""Phase-F Read-Only Last-Mile Delivery & Production Parity Auditor.

Strictly READ-ONLY: never mutates repository files, never pushes to remotes, and never
touches live OS services or firewall rules. Verifies three last-mile release invariants:
1. Branch promotion parity (`integration_branch` vs `release_branch` + clean working tree).
2. Network exposure boundary parity (LAN-exposed services bind `0.0.0.0`/`::` while
   internal/data-tier services remain strictly locked to `127.0.0.1`/`localhost`/`::1`).
3. Zero-extract (<5ms) release ZIP central-directory `release.json` parity (`source_commit`,
   required policy fields, and SHA-256 digest completeness for release binaries).
"""

from __future__ import annotations

import json
import re
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ratchetloop.sandbox import build_scrubbed_env

LAN_BIND_HOSTS: frozenset[str] = frozenset({"0.0.0.0", "::", "*", "[::]"})
LOCAL_ONLY_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _git_readonly(repo: Path, args: Sequence[str]) -> tuple[int, str, str]:
    env = build_scrubbed_env()
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )
    return res.returncode, res.stdout.strip(), res.stderr.strip()


def audit_branch_promotion_parity(
    repo: Path,
    *,
    integration_branch: str = "ratchet/main",
    release_branch: str = "main",
    require_equal: bool = True,
    require_clean_tree: bool = True,
) -> Dict[str, Any]:
    """Read-only Git branch parity check between `integration_branch` and `release_branch`."""
    violations: List[str] = []
    rc_int, sha_int, err_int = _git_readonly(repo, ["rev-parse", "--verify", integration_branch])
    rc_rel, sha_rel, err_rel = _git_readonly(repo, ["rev-parse", "--verify", release_branch])

    if rc_int != 0:
        violations.append(f"integration_branch missing ({integration_branch}): {err_int}")
    if rc_rel != 0:
        violations.append(f"release_branch missing ({release_branch}): {err_rel}")

    ahead = 0
    behind = 0
    if rc_int == 0 and rc_rel == 0:
        rc_cnt, cnt_out, _ = _git_readonly(
            repo, ["rev-list", "--left-right", "--count", f"{release_branch}...{integration_branch}"]
        )
        if rc_cnt == 0 and len(cnt_out.split()) == 2:
            behind = int(cnt_out.split()[0])
            ahead = int(cnt_out.split()[1])
        if require_equal and sha_int != sha_rel:
            violations.append(
                f"branch_parity_mismatch: {release_branch}={sha_rel[:10]} != {integration_branch}={sha_int[:10]} "
                f"(integration ahead={ahead}, release ahead={behind})"
            )

    dirty_files: List[str] = []
    if require_clean_tree:
        rc_st, st_out, _ = _git_readonly(repo, ["status", "--porcelain"])
        if rc_st == 0 and st_out:
            dirty_files = [ln for ln in st_out.splitlines() if ln.strip()]
            violations.append(f"working_tree_dirty: {len(dirty_files)} uncommitted path(s)")

    return {
        "passed": len(violations) == 0,
        "integration_branch": integration_branch,
        "integration_sha": sha_int,
        "release_branch": release_branch,
        "release_sha": sha_rel,
        "integration_ahead_of_release": ahead,
        "release_ahead_of_integration": behind,
        "dirty_file_count": len(dirty_files),
        "violations": violations,
    }


def _extract_bind_host(entry: Dict[str, Any], repo_root: Optional[Path]) -> Optional[str]:
    if entry.get("bind_host") is not None:
        return str(entry["bind_host"]).strip()
    rel_path = str(entry.get("path") or "").strip()
    pattern = str(entry.get("host_regex") or "").strip()
    if not rel_path or not pattern:
        return None
    fp = Path(rel_path)
    if not fp.is_absolute() and repo_root is not None:
        fp = repo_root / fp
    if not fp.is_file():
        return None
    text = fp.read_text(encoding="utf-8", errors="replace")
    m = re.search(pattern, text, re.MULTILINE)
    if not m:
        return None
    return (m.group(1) if m.lastindex else m.group(0)).strip().strip("'\"")


def audit_network_exposure_boundary(
    services: Sequence[Dict[str, Any]],
    *,
    lan_expected_services: Sequence[str] = (),
    local_only_services: Sequence[str] = (),
    repo_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Verify LAN-exposed vs loopback-locked bind-address boundaries without opening sockets."""
    violations: List[str] = []
    resolved: Dict[str, str] = {}

    for svc in services:
        if not isinstance(svc, dict):
            continue
        name = str(svc.get("service") or "").strip()
        if not name:
            continue
        host = _extract_bind_host(svc, repo_root)
        if host is None:
            violations.append(f"service_bind_unresolved: {name}")
            continue
        resolved[name] = host

    for name in lan_expected_services:
        host = resolved.get(name)
        if host is None:
            violations.append(f"lan_service_missing: {name}")
        elif host.lower() not in LAN_BIND_HOSTS:
            violations.append(f"lan_service_not_exposed: {name} binds {host!r}, expected one of {sorted(LAN_BIND_HOSTS)}")

    for name in local_only_services:
        host = resolved.get(name)
        if host is None:
            violations.append(f"local_only_service_missing: {name}")
        elif host.lower() not in LOCAL_ONLY_HOSTS:
            violations.append(
                f"local_only_service_leaked_to_lan: {name} binds {host!r}, expected loopback {sorted(LOCAL_ONLY_HOSTS)}"
            )

    return {
        "passed": len(violations) == 0,
        "resolved_bindings": resolved,
        "lan_expected_count": len(lan_expected_services),
        "local_only_count": len(local_only_services),
        "violations": violations,
    }


def _find_manifest_in_zip(zf: zipfile.ZipFile, manifest_member: str) -> Optional[str]:
    names = zf.namelist()
    target = manifest_member.lstrip("/")
    if target in names:
        return target
    suffix = f"/{target}"
    matches = [n for n in names if n.endswith(suffix) and n.count("/") == 1]
    if len(matches) == 1:
        return matches[0]
    return None


def audit_release_archive_parity(
    archive_path: Path,
    *,
    expected_commit_sha: Optional[str] = None,
    manifest_member: str = "release.json",
    required_policy_fields: Optional[Dict[str, Any]] = None,
    required_sha256_entries: Sequence[str] = (),
) -> Dict[str, Any]:
    """Zero-extract ZIP central-directory `release.json` commit, policy, and SHA-256 parity audit."""
    t0 = time.perf_counter()
    fp = Path(archive_path)
    violations: List[str] = []
    if not fp.is_file():
        return {
            "passed": False,
            "archive_path": str(fp),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "violations": [f"release_archive_not_found: {fp}"],
        }

    try:
        with zipfile.ZipFile(fp, "r") as zf:
            member = _find_manifest_in_zip(zf, manifest_member)
            if member is None:
                return {
                    "passed": False,
                    "archive_path": str(fp),
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "violations": [f"manifest_member_not_found_in_zip: {manifest_member}"],
                }
            manifest = json.loads(zf.read(member).decode("utf-8"))
    except (zipfile.BadZipFile, json.JSONDecodeError, KeyError, UnicodeDecodeError) as exc:
        return {
            "passed": False,
            "archive_path": str(fp),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "violations": [f"archive_manifest_read_error: {exc}"],
        }

    if not isinstance(manifest, dict):
        violations.append("manifest_root_not_object")
        manifest = {}

    source_commit = str(manifest.get("source_commit") or manifest.get("commit_sha") or "").strip()
    if expected_commit_sha:
        exp = expected_commit_sha.strip().lower()
        act = source_commit.lower()
        min_len = min(len(exp), len(act))
        if not act or min_len < 7 or not (act.startswith(exp) or exp.startswith(act)):
            violations.append(f"source_commit_mismatch: manifest={source_commit!r} != expected={expected_commit_sha!r}")

    for k, expected_val in (required_policy_fields or {}).items():
        actual_val = manifest.get(k)
        if actual_val != expected_val:
            violations.append(f"policy_field_mismatch: {k}={actual_val!r} != expected={expected_val!r}")

    sha_map = manifest.get("sha256") or manifest.get("binaries_sha256") or manifest.get("artifacts_sha256") or {}
    if not isinstance(sha_map, dict):
        violations.append("sha256_manifest_map_invalid")
        sha_map = {}

    for entry_name in required_sha256_entries:
        digest = str(sha_map.get(entry_name) or "").strip()
        if not digest:
            violations.append(f"missing_sha256_entry: {entry_name}")
        elif not SHA256_HEX_RE.match(digest):
            violations.append(f"invalid_sha256_format:{entry_name}:{digest!r}")

    for entry_name, digest_val in sha_map.items():
        if not SHA256_HEX_RE.match(str(digest_val).strip()):
            violations.append(f"invalid_sha256_format:{entry_name}:{digest_val!r}")

    if not required_sha256_entries and not sha_map:
        violations.append("sha256_manifest_empty")

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "passed": len(violations) == 0,
        "archive_path": str(fp),
        "manifest_member": member,
        "source_commit": source_commit,
        "sha256_entry_count": len(sha_map),
        "elapsed_ms": elapsed_ms,
        "violations": violations,
    }


def audit_release_delivery(repo: Path, spec: Dict[str, Any]) -> Dict[str, Any]:
    """Run configured Phase-F read-only delivery parity checks against `repo` and `spec`."""
    checks: Dict[str, Any] = {}
    violations: List[str] = []
    expected_commit: Optional[str] = None

    branch_spec = spec.get("branch_parity")
    if isinstance(branch_spec, dict):
        res = audit_branch_promotion_parity(
            repo,
            integration_branch=str(branch_spec.get("integration_branch", "ratchet/main")),
            release_branch=str(branch_spec.get("release_branch", "main")),
            require_equal=bool(branch_spec.get("require_equal", True)),
            require_clean_tree=bool(branch_spec.get("require_clean_tree", True)),
        )
        checks["branch_parity"] = res
        expected_commit = res.get("release_sha") or res.get("integration_sha") or None
        violations.extend(f"branch_parity:{v}" for v in res["violations"])

    net_spec = spec.get("network_exposure")
    if isinstance(net_spec, dict):
        res = audit_network_exposure_boundary(
            net_spec.get("services") or (),
            lan_expected_services=net_spec.get("lan_expected_services") or (),
            local_only_services=net_spec.get("local_only_services") or (),
            repo_root=repo,
        )
        checks["network_exposure"] = res
        violations.extend(f"network_exposure:{v}" for v in res["violations"])

    arc_spec = spec.get("release_archive")
    if isinstance(arc_spec, dict):
        arc_raw = Path(str(arc_spec.get("archive_path", "")))
        arc_path = arc_raw if arc_raw.is_absolute() else (repo / arc_raw)
        exp_sha = str(arc_spec.get("expected_commit_sha") or expected_commit or "").strip() or None
        res = audit_release_archive_parity(
            arc_path,
            expected_commit_sha=exp_sha,
            manifest_member=str(arc_spec.get("manifest_member", "release.json")),
            required_policy_fields=arc_spec.get("required_policy_fields"),
            required_sha256_entries=arc_spec.get("required_sha256_entries") or (),
        )
        checks["release_archive"] = res
        violations.extend(f"release_archive:{v}" for v in res["violations"])

    if not checks:
        violations.append("Delivery spec contains none of 'branch_parity', 'network_exposure', or 'release_archive'")

    return {
        "schema_version": "ratchetloop.delivery_audit/v1",
        "read_only": True,
        "passed": len(violations) == 0,
        "repo": str(repo),
        "checks": checks,
        "violations": violations,
    }
