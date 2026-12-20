"""Tests for Deterministic Twin-Repo Governor & Pre-Commit Anti-Bloat/Secret Firewall."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Dict

import pytest

from ratchetloop.git_hygiene import (
    GitHygieneError,
    HygienePolicy,
    inspect_staged_commit,
    run_safe_gc,
    stage_allowlisted_files,
)
from ratchetloop.governor import (
    GovernorError,
    _run_git_local,
    archive_rejected_worktree,
    checkpoint_t0_baseline,
    commit_hygienic_local,
    ratchet_squash_merge_worktree,
    rollback_non_destructive_to_reoptimize,
    snapshot_pre_risky_pass,
)
from ratchetloop.sandbox import build_scrubbed_env, create_worktree, remove_worktree


def _init_git_repo(repo_dir: Path, files: Dict[str, bytes]) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = build_scrubbed_env()
    subprocess.run(["git", "-C", str(repo_dir), "init"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "core.autocrlf", "false"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "Test"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "test@local"], env=env, check=True, capture_output=True)
    for rel, raw in files.items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_bytes(raw)
    subprocess.run(["git", "-C", str(repo_dir), "add", "--"] + list(files.keys()), env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "init"], env=env, check=True, capture_output=True)
    return subprocess.check_output(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], env=env, text=True).strip()


def test_governor_forbids_git_push(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo, {"a.txt": b"hello\n"})
    with pytest.raises(GovernorError, match="git push"):
        _run_git_local(repo, ["push", "origin", "main"])


def test_stage_allowlisted_blocks_wildcards(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo, {"a.txt": b"hello\n"})
    for bad in (["."], ["-A"], ["--all"], ["*"], []):
        with pytest.raises(GitHygieneError):
            stage_allowlisted_files(repo, bad)


def test_hygiene_blocks_secrets_binaries_size_and_crlf(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo, {"ok.py": b"x = 1\n"})
    env = build_scrubbed_env()
    pol = HygienePolicy(max_single_file_bytes=1024, lf_strict_globs=("standards/*.jsonl",))

    # 1. Extensionless binary with NUL byte
    (repo / "raw_bin").write_bytes(b"\x7fELF\x00\x01\x02")
    stage_allowlisted_files(repo, ["raw_bin"], env=env)
    rep = inspect_staged_commit(repo, policy=pol, env=env)
    assert not rep["passed"]
    assert any("null-byte" in v.lower() for v in rep["violations"])
    subprocess.run(["git", "-C", str(repo), "reset"], env=env, check=True)

    # 2. Hardcoded private key
    fake_pem = "-----BEGIN OPENSSH " + "PRIVATE KEY-----"
    (repo / "leak.py").write_text(f"KEY = '{fake_pem}'\n", encoding="utf-8")
    stage_allowlisted_files(repo, ["leak.py"], env=env)
    rep = inspect_staged_commit(repo, policy=pol, env=env)
    assert not rep["passed"]
    assert any("credential" in v.lower() for v in rep["violations"])
    subprocess.run(["git", "-C", str(repo), "reset"], env=env, check=True)

    # 3. Size cap violation
    (repo / "big.txt").write_bytes(b"a" * 2048)
    stage_allowlisted_files(repo, ["big.txt"], env=env)
    rep = inspect_staged_commit(repo, policy=pol, env=env)
    assert not rep["passed"]
    assert any("exceeds" in v.lower() for v in rep["violations"])
    subprocess.run(["git", "-C", str(repo), "reset"], env=env, check=True)

    # 4. CRLF in LF-locked file
    (repo / "standards").mkdir()
    (repo / "standards" / "rubric.jsonl").write_bytes(b'{"a":1}\r\n')
    stage_allowlisted_files(repo, ["standards/rubric.jsonl"], env=env)
    rep = inspect_staged_commit(repo, policy=pol, env=env)
    assert not rep["passed"]
    assert any("crlf" in v.lower() for v in rep["violations"])
    subprocess.run(["git", "-C", str(repo), "reset"], env=env, check=True)

    # 5. Safe GC report
    gc_rep = run_safe_gc(repo, env=env)
    assert gc_rep["gc_exit_code"] == 0
    assert gc_rep["prune_now_forbidden"] is True


def test_twin_repo_ratchet_and_non_destructive_rollback(tmp_path: Path) -> None:
    target = tmp_path / "target"
    cp = tmp_path / "cp"
    wt_root = tmp_path / "wt"

    _init_git_repo(target, {"main.py": b"v = 0\n"})
    _init_git_repo(
        cp,
        {
            "evolving/guidelines.md": b"# v0 guidelines\n",
            "memory/graveyard.jsonl": b"",
            "constitution/north_star.yaml": b"schema_version: v1\n",
        },
    )

    t0 = checkpoint_t0_baseline(target, cp, date_str="20261220")
    assert t0["target_tag"] == "ratchet/base-0000-20261220"
    assert t0["control_plane_tag"] == "ratchet-cp/base-0000-20261220"

    # Modify evolving/ in CP and commit
    (cp / "evolving" / "guidelines.md").write_text("# v1 bad guideline\n", encoding="utf-8", newline="\n")
    commit_hygienic_local(cp, ["evolving/guidelines.md"], "cp: v1 guideline")

    # Add a monotonic memory record that MUST survive rollback!
    (cp / "memory" / "graveyard.jsonl").write_text('{"id":"GRAVE-0001","root_cause":"prior lesson"}\n', encoding="utf-8", newline="\n")
    commit_hygienic_local(cp, ["memory/graveyard.jsonl"], "cp: log prior lesson")

    # T3 snapshot + worktree edit + T2 squash-ratchet merge
    snap = snapshot_pre_risky_pass("wave1", target, cp)
    assert snap["target_tag"] == "ratchet/pre-wave1"

    wt = create_worktree("wt1", target, wt_root, base_ref="ratchet/main")
    wt_path = Path(wt["worktree_path"])
    (wt_path / "main.py").write_text("v = 1\n", encoding="utf-8", newline="\n")
    commit_hygienic_local(wt_path, ["main.py"], "feat: wave1")

    merged = ratchet_squash_merge_worktree(
        wt_path, target, cp, "ratchet/main", "ratchet: MS-0001", milestone_id="MS-0001", metrics_summary="u=+0.05"
    )
    assert merged["target_tag"] == "ratchet/ms-0001-pass"
    assert merged["control_plane_tag"] == "ratchet-cp/ms-0001-pass"
    remove_worktree("wt1", target, wt_root)

    # Non-destructive rollback back to T0!
    rb = rollback_non_destructive_to_reoptimize(
        golden_target_tag=t0["target_tag"],
        golden_cp_tag=t0["control_plane_tag"],
        dead_end_label="wave1-dead-end",
        dead_end_root_cause="latency regression",
        target_repo=target,
        control_plane_repo=cp,
    )
    assert rb["restored_target_sha"] == t0["target_sha"]
    assert rb["control_plane_restored_scope"].endswith(":evolving/")
    # evolving/ was restored to v0!
    assert (cp / "evolving" / "guidelines.md").read_text(encoding="utf-8").strip() == "# v0 guidelines"
    # Monotonic graveyard.jsonl was NOT rewound AND contains BOTH prior lesson and rollback entry!
    grav_lines = [json.loads(l) for l in (cp / "memory" / "graveyard.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(grav_lines) == 2
    assert grav_lines[0]["id"] == "GRAVE-0001"
    assert grav_lines[1]["failure_stage"] == "TIME_TRAVEL_ROLLBACK"

    # T4 rejected worktree archive
    wt2 = create_worktree("wt2", target, wt_root, base_ref="ratchet/main")
    (Path(wt2["worktree_path"]) / "main.py").write_text("v = 999\n", encoding="utf-8", newline="\n")
    arch = archive_rejected_worktree(
        "wt2", "0002", "bad idea", "V0_FAIL", "broke invariant", target, wt_root, cp, touched_files=["main.py"]
    )
    assert Path(arch["patch_saved"]).is_file()
    assert not Path(wt2["worktree_path"]).exists()
