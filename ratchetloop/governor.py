"""Deterministic Twin-Repo Git Governor: Checkpointing (T0-T4), Ratchet Merge & Non-Destructive Rollback.

HARD SAFETY INVARIANTS:
- STRICTLY LOCAL GIT OPERATIONS ONLY: physically refuses `git push` under any circumstance.
- Every commit passes through `git_hygiene.inspect_staged_commit` & `stage_allowlisted_files`.
- Non-destructive rollback archives abandoned tip (`<prefix>abandoned-*`), cuts `<prefix>reopt-from-*`,
  and restores ONLY `evolving/` in the Control Plane (NEVER rewinding monotonic `memory/` or `constitution/`).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from ratchetloop.config import ControlPlaneConfig
from ratchetloop.git_hygiene import (
    GitHygieneError,
    HygienePolicy,
    inspect_staged_commit,
    stage_allowlisted_files,
)
from ratchetloop.sandbox import (
    SandboxPolicy,
    build_scrubbed_env,
    remove_worktree,
    validate_worktree_id,
)


class GovernorError(RuntimeError):
    """Raised when a Governor ratchet, hygiene, or safety invariant blocks an operation."""


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts_compact() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def _run_git_local(
    repo: Path,
    args: Sequence[str],
    *,
    env: Optional[Dict[str, str]] = None,
) -> str:
    if any(a.strip().lower() == "push" for a in args):
        raise GovernorError("CONSTITUTIONAL VIOLATION: `git push` is strictly forbidden in Governor!")
    run_env = build_scrubbed_env() if env is None else env
    res = subprocess.run(
        ["git", "-C", str(repo)] + list(args),
        capture_output=True,
        text=True,
        env=run_env,
        check=False,
    )
    if res.returncode != 0:
        raise GovernorError(
            f"git {' '.join(args)} in {repo} failed ({res.returncode}): {res.stderr or res.stdout}"
        )
    return res.stdout.strip()


def _ref_exists(repo: Path, ref: str, env: Optional[Dict[str, str]] = None) -> bool:
    run_env = build_scrubbed_env() if env is None else env
    res = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", ref],
        capture_output=True,
        text=True,
        env=run_env,
        check=False,
    )
    return res.returncode == 0


def _governor_env(cfg: Optional[ControlPlaneConfig] = None) -> Dict[str, str]:
    if cfg is None:
        return build_scrubbed_env()
    return build_scrubbed_env(
        empty_home=cfg.empty_home_dir,
        sandbox_gitconfig=cfg.sandbox_gitconfig_path,
        policy=SandboxPolicy.from_boundaries(cfg.boundaries),
    )


def commit_hygienic_local(
    repo: Path,
    allowlisted_files: Sequence[str],
    message: str,
    *,
    tag_name: Optional[str] = None,
    tag_annotation: Optional[str] = None,
    rfc_waiver: bool = False,
    hygiene_policy: Optional[HygienePolicy] = None,
    cfg: Optional[ControlPlaneConfig] = None,
) -> Dict[str, Any]:
    """Stage allowlisted files, enforce pre-commit firewall, commit locally, and optionally tag."""
    env = _governor_env(cfg)
    pol = hygiene_policy or (HygienePolicy.from_boundaries(cfg.boundaries) if cfg else HygienePolicy())

    stage_allowlisted_files(repo, allowlisted_files, env=env)
    hygiene = inspect_staged_commit(repo, policy=pol, rfc_waiver=rfc_waiver, env=env)
    if not hygiene["passed"]:
        subprocess.run(["git", "-C", str(repo), "reset"], capture_output=True, env=env, check=False)
        raise GitHygieneError(f"Pre-commit firewall blocked commit: {hygiene['violations']}")

    if hygiene["staged_file_count"] == 0:
        head_sha = _run_git_local(repo, ["rev-parse", "HEAD"], env=env)
        return {"committed": False, "sha": head_sha, "tag": None, "hygiene": hygiene}

    _run_git_local(repo, ["commit", "-m", message], env=env)
    sha = _run_git_local(repo, ["rev-parse", "HEAD"], env=env)

    if tag_name:
        note = tag_annotation or message
        _run_git_local(repo, ["tag", "-a", tag_name, sha, "-m", note], env=env)

    return {"committed": True, "sha": sha, "tag": tag_name, "hygiene": hygiene}


def checkpoint_t0_baseline(
    target_repo: Path,
    control_plane_repo: Path,
    *,
    date_str: Optional[str] = None,
    integration_branch: str = "ratchet/main",
    staging_branch: str = "ratchet/staging",
    target_tag_prefix: str = "ratchet/",
    cp_tag_prefix: str = "ratchet-cp/",
    cfg: Optional[ControlPlaneConfig] = None,
) -> Dict[str, str]:
    """T0: Create twin-repo golden baseline tags and local integration/staging branches."""
    env = _governor_env(cfg)
    dtag = date_str or dt.datetime.now().strftime("%Y%m%d")
    t_tag = f"{target_tag_prefix}base-0000-{dtag}"
    cp_tag = f"{cp_tag_prefix}base-0000-{dtag}"

    if not _ref_exists(target_repo, f"refs/tags/{t_tag}", env=env):
        _run_git_local(
            target_repo,
            ["tag", "-a", t_tag, "HEAD", "-m", f"RatchetLoop T0 golden baseline ({dtag})"],
            env=env,
        )
    for br in (integration_branch, staging_branch):
        if not _ref_exists(target_repo, f"refs/heads/{br}", env=env):
            _run_git_local(target_repo, ["branch", br, t_tag], env=env)

    cp_sha = _run_git_local(control_plane_repo, ["rev-parse", "HEAD"], env=env)
    if not _ref_exists(control_plane_repo, f"refs/tags/{cp_tag}", env=env):
        _run_git_local(
            control_plane_repo,
            ["tag", "-a", cp_tag, cp_sha, "-m", f"RatchetLoop Control-Plane T0 golden baseline ({dtag})"],
            env=env,
        )

    t_sha = _run_git_local(target_repo, ["rev-parse", f"{t_tag}^{{commit}}"], env=env)
    return {
        "target_tag": t_tag,
        "target_sha": t_sha,
        "control_plane_tag": cp_tag,
        "control_plane_sha": cp_sha,
        "integration_branch": integration_branch,
        "staging_branch": staging_branch,
    }


def snapshot_pre_risky_pass(
    label: str,
    target_repo: Path,
    control_plane_repo: Path,
    *,
    target_ref: str = "ratchet/main",
    target_tag_prefix: str = "ratchet/",
    cp_tag_prefix: str = "ratchet-cp/",
    cfg: Optional[ControlPlaneConfig] = None,
) -> Dict[str, str]:
    """T3: Create twin-repo pre-risky snapshot tags before major waves or validation."""
    env = _governor_env(cfg)
    clean_lbl = label.strip().lstrip("/")
    t_tag = f"{target_tag_prefix}pre-{clean_lbl}"
    cp_tag = f"{cp_tag_prefix}pre-{clean_lbl}"

    t_sha = _run_git_local(target_repo, ["rev-parse", target_ref], env=env)
    cp_sha = _run_git_local(control_plane_repo, ["rev-parse", "HEAD"], env=env)
    _run_git_local(target_repo, ["tag", "-a", t_tag, t_sha, "-m", f"T3 pre-risky snapshot {clean_lbl}"], env=env)
    _run_git_local(control_plane_repo, ["tag", "-a", cp_tag, cp_sha, "-m", f"T3 pre-risky snapshot {clean_lbl}"], env=env)
    return {
        "target_tag": t_tag,
        "target_sha": t_sha,
        "control_plane_tag": cp_tag,
        "control_plane_sha": cp_sha,
    }


def _format_budget_trailer(budget_ledger_path: Optional[Path]) -> str:
    if budget_ledger_path is None or not budget_ledger_path.is_file():
        return "uninitialized"
    try:
        data = json.loads(budget_ledger_path.read_text(encoding="utf-8"))
        currency = str(data.get("currency", "USD"))
        parts = []
        for pname, p in (data.get("profiles") or {}).items():
            cap = float(p.get("lifetime_cap", 0.0))
            spent = float(p.get("spent", 0.0))
            rem = max(0.0, cap - spent)
            parts.append(f"{pname}={rem:.2f}/{cap:.2f} {currency}")
        return ", ".join(parts) if parts else "empty"
    except Exception:
        return "unreadable"


def ratchet_squash_merge_worktree(
    worktree_path: Path,
    target_repo: Path,
    control_plane_repo: Path,
    integration_branch: str,
    commit_message: str,
    *,
    milestone_id: Optional[str] = None,
    metrics_summary: str = "",
    budget_ledger_path: Optional[Path] = None,
    target_tag_prefix: str = "ratchet/",
    cp_tag_prefix: str = "ratchet-cp/",
    hygiene_policy: Optional[HygienePolicy] = None,
    cfg: Optional[ControlPlaneConfig] = None,
) -> Dict[str, Any]:
    """T2: Squash-merge a verified worktree tree onto `integration_branch` without touching main working tree."""
    env = _governor_env(cfg)
    pol = hygiene_policy or (HygienePolicy.from_boundaries(cfg.boundaries) if cfg else HygienePolicy())

    hygiene = inspect_staged_commit(worktree_path, policy=pol, env=env)
    if not hygiene["passed"]:
        raise GitHygieneError(f"Worktree failed pre-merge hygiene gate: {hygiene['violations']}")

    wt_sha = _run_git_local(worktree_path, ["rev-parse", "HEAD"], env=env)
    base_sha = _run_git_local(target_repo, ["rev-parse", integration_branch], env=env)
    if wt_sha == base_sha:
        raise GovernorError(f"Worktree HEAD ({wt_sha}) equals {integration_branch}; nothing committed to merge")

    tree_sha = _run_git_local(worktree_path, ["rev-parse", f"{wt_sha}^{{tree}}"], env=env)
    cp_sha = _run_git_local(control_plane_repo, ["rev-parse", "HEAD"], env=env)
    bal_note = _format_budget_trailer(budget_ledger_path)

    full_msg = (
        f"{commit_message}\n\n"
        f"Ratchet-Control-Plane-SHA: {cp_sha}\n"
        f"Ratchet-Budget: {bal_note}\n"
        f"Ratchet-Metrics: {metrics_summary}"
    ).strip()

    new_commit_sha = _run_git_local(
        target_repo,
        ["commit-tree", tree_sha, "-p", base_sha, "-m", full_msg],
        env=env,
    )
    _run_git_local(
        target_repo,
        ["update-ref", f"refs/heads/{integration_branch}", new_commit_sha, base_sha],
        env=env,
    )

    t_tag = None
    cp_tag = None
    if milestone_id:
        ms_slug = milestone_id.lower()
        t_tag = f"{target_tag_prefix}{ms_slug}-pass"
        cp_tag = f"{cp_tag_prefix}{ms_slug}-pass"
        _run_git_local(target_repo, ["tag", "-a", t_tag, new_commit_sha, "-m", full_msg], env=env)
        _run_git_local(
            control_plane_repo,
            ["tag", "-a", cp_tag, cp_sha, "-m", f"Paired with {target_repo.name} {new_commit_sha} ({milestone_id})"],
            env=env,
        )

    return {
        "merged_sha": new_commit_sha,
        "previous_sha": base_sha,
        "integration_branch": integration_branch,
        "target_tag": t_tag,
        "control_plane_tag": cp_tag,
        "control_plane_sha": cp_sha,
    }


def archive_rejected_worktree(
    wt_id: str,
    iter_id: str,
    hypothesis: str,
    failure_stage: str,
    root_cause: str,
    target_repo: Path,
    worktree_root: Path,
    control_plane_repo: Path,
    *,
    touched_files: Sequence[str] = (),
    policy: Optional[SandboxPolicy] = None,
    cfg: Optional[ControlPlaneConfig] = None,
) -> Dict[str, Any]:
    """T4: Export `.patch` to disk-only `memory/runs/`, append to `graveyard.jsonl`, and remove worktree."""
    env = _governor_env(cfg)
    pol = policy or (SandboxPolicy.from_boundaries(cfg.boundaries) if cfg else SandboxPolicy())
    wt_path = validate_worktree_id(wt_id, worktree_root, max_len=pol.worktree_id_max_len)

    runs_dir = control_plane_repo / "memory" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    patch_path = runs_dir / f"iter_{iter_id}.patch"

    base_sha = ""
    if wt_path.exists():
        base_sha = _run_git_local(wt_path, ["rev-parse", "HEAD"], env=env)
        diff_res = subprocess.run(
            ["git", "-C", str(wt_path), "diff", "HEAD"],
            capture_output=True,
            env=env,
            check=False,
        )
        patch_path.write_bytes(diff_res.stdout)

    grave_entry = {
        "id": f"GRAVE-{iter_id}",
        "utc": _utc_now_iso(),
        "status": "active",
        "hypothesis": hypothesis,
        "failure_stage": failure_stage,
        "root_cause": root_cause,
        "touched_files": list(touched_files),
        "base_sha": base_sha,
        "archived_patch": f"memory/runs/iter_{iter_id}.patch",
    }
    grave_path = control_plane_repo / "memory" / "graveyard.jsonl"
    grave_path.parent.mkdir(parents=True, exist_ok=True)
    with open(grave_path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(grave_entry, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())

    rm_info = remove_worktree(
        wt_id=wt_id,
        target_repo=target_repo,
        worktree_root=worktree_root,
        policy=pol,
        sandbox_gitconfig=cfg.sandbox_gitconfig_path if cfg else None,
    )
    return {"patch_saved": str(patch_path), "graveyard_id": grave_entry["id"], "removed": rm_info}


def rollback_non_destructive_to_reoptimize(
    golden_target_tag: str,
    dead_end_label: str,
    dead_end_root_cause: str,
    target_repo: Path,
    control_plane_repo: Path,
    *,
    golden_cp_tag: Optional[str] = None,
    active_branch: str = "ratchet/main",
    target_tag_prefix: str = "ratchet/",
    cfg: Optional[ControlPlaneConfig] = None,
) -> Dict[str, str]:
    """Archive dead-end tip, cut clean reopt branch, and restore ONLY `evolving/` in Control Plane.

    Monotonic `memory/` ledgers and `constitution/` are NEVER rewound — lessons survive rollbacks!
    """
    env = _governor_env(cfg)
    ts = _ts_compact()
    abandoned_branch = f"{target_tag_prefix}abandoned-{dead_end_label}-{ts}"
    tag_slug = golden_target_tag.replace(target_tag_prefix, "").replace("/", "-")
    reopt_branch = f"{target_tag_prefix}reopt-from-{tag_slug}-{ts}"

    old_tip = _run_git_local(target_repo, ["rev-parse", active_branch], env=env)
    golden_sha = _run_git_local(target_repo, ["rev-parse", f"{golden_target_tag}^{{commit}}"], env=env)

    # 1. Preserve abandoned history ref (never destructive reset!)
    _run_git_local(target_repo, ["branch", abandoned_branch, old_tip], env=env)
    # 2. Cut clean re-optimization branch AND move active integration ref safely to golden_sha
    _run_git_local(target_repo, ["branch", reopt_branch, golden_sha], env=env)
    _run_git_local(target_repo, ["update-ref", f"refs/heads/{active_branch}", golden_sha, old_tip], env=env)

    # 3. Control-plane restore: ONLY `evolving/` — NEVER touch `memory/` or `constitution/`!
    cp_restored = "none"
    if golden_cp_tag and _ref_exists(control_plane_repo, golden_cp_tag, env=env):
        _run_git_local(control_plane_repo, ["checkout", golden_cp_tag, "--", "evolving/"], env=env)
        cp_restored = f"{golden_cp_tag}:evolving/"

    # 4. Append dead-end lesson to monotonic graveyard.jsonl
    grave_path = control_plane_repo / "memory" / "graveyard.jsonl"
    grave_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "id": f"ROLLBACK-{dead_end_label}-{ts}",
        "utc": _utc_now_iso(),
        "status": "active",
        "hypothesis": f"Rolled back {active_branch} ({old_tip[:8]}) -> {golden_target_tag} ({golden_sha[:8]})",
        "failure_stage": "TIME_TRAVEL_ROLLBACK",
        "root_cause": dead_end_root_cause,
        "touched_files": [],
        "base_sha": old_tip,
        "abandoned_ref": abandoned_branch,
        "reopt_branch": reopt_branch,
    }
    with open(grave_path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())

    return {
        "abandoned_branch": abandoned_branch,
        "abandoned_sha": old_tip,
        "reopt_branch": reopt_branch,
        "restored_target_sha": golden_sha,
        "control_plane_restored_scope": cp_restored,
    }
