"""Tests for Cross-Platform Sandbox, Link Safety, Command Firewall & Disk Sentinel."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from ratchetloop.disk_sentinel import (
    check_disk_space,
    prune_cache_dir_to_budget,
    reap_stale_worktrees,
    rotate_run_artifacts,
)
from ratchetloop.sandbox import (
    SandboxError,
    SandboxPolicy,
    build_scrubbed_env,
    create_shared_dir_link,
    create_worktree,
    is_link_or_reparse_point,
    remove_worktree,
    unlink_shared_dir_link,
    validate_builder_command,
    validate_worktree_id,
)


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    env = build_scrubbed_env()
    subprocess.run(["git", "-C", str(repo), "init"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@local"], env=env, check=True, capture_output=True)
    (repo / "f.txt").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "--", "f.txt"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], env=env, check=True, capture_output=True)


def test_env_scrubber_strips_all_secrets(tmp_path: Path) -> None:
    dirty = {
        "PATH": os.environ.get("PATH", ""),
        "OPENAI_API_KEY": "sk-secret",
        "MY_CUSTOM_TOKEN": "tok-123",
        "AWS_SECRET_ACCESS_KEY": "aws-secret",
        "GITHUB_TOKEN": "ghp_secret",
        "TEMP": str(tmp_path),
    }
    clean = build_scrubbed_env(base_env=dirty, empty_home=tmp_path / "home")
    assert "OPENAI_API_KEY" not in clean
    assert "MY_CUSTOM_TOKEN" not in clean
    assert "AWS_SECRET_ACCESS_KEY" not in clean
    assert "GITHUB_TOKEN" not in clean
    assert clean["GIT_TERMINAL_PROMPT"] == "0"
    assert clean["GIT_CONFIG_NOSYSTEM"] == "1"

    with pytest.raises(SandboxError):
        build_scrubbed_env(extra_env={"SERVICE_API_KEY": "nope"})


def test_builder_command_firewall() -> None:
    pol = SandboxPolicy(blocked_host_ports=(5432, 9000), blocked_hosts=("10.99.88.77",))
    for bad in (
        "git push origin main",
        "git -C /tmp/r push",
        "git reset --hard HEAD~1",
        "git add -A",
        "git add .",
        "git gc --prune=now",
        "ssh user@prod",
        "npm install lodash",
        "curl http://127.0.0.1:5432/",
        "curl http://10.99.88.77/api",
    ):
        ok, _reason = validate_builder_command(bad, policy=pol)
        assert not ok, f"Should have blocked: {bad}"

    ok, _ = validate_builder_command("python -m pytest tests/ -q", policy=pol)
    assert ok


def test_worktree_shared_link_safety_preserves_target_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    wt_root = tmp_path / "wt"
    _init_repo(repo)

    shared_deps = repo / "web" / "node_modules"
    shared_deps.mkdir(parents=True)
    sentinel_file = shared_deps / "precious.js"
    sentinel_file.write_text("module.exports = 42;\n", encoding="utf-8")

    pol = SandboxPolicy(
        shared_dir_links=[{"target": "web/node_modules", "worktree_rel": "web/node_modules"}]
    )
    info = create_worktree("w1", repo, wt_root, policy=pol)
    wt_link = Path(info["worktree_path"]) / "web" / "node_modules"
    assert is_link_or_reparse_point(wt_link)
    assert (wt_link / "precious.js").is_file()

    # Removing worktree MUST unlink junction/symlink FIRST and NEVER delete target files!
    rm = remove_worktree("w1", repo, wt_root, policy=pol)
    assert len(rm["unlinked_links"]) == 1
    assert not Path(info["worktree_path"]).exists()
    assert sentinel_file.is_file(), "Target shared dependency directory was harmed!"

    # Safety abort if asked to unlink a real directory
    with pytest.raises(SandboxError, match="real directory"):
        unlink_shared_dir_link(shared_deps)


def test_worktree_id_validation(tmp_path: Path) -> None:
    with pytest.raises(SandboxError):
        validate_worktree_id("../escape", tmp_path)
    with pytest.raises(SandboxError):
        validate_worktree_id("way_too_long_id_name", tmp_path, max_len=6)


def test_disk_sentinel_cache_reaper_and_rotator(tmp_path: Path) -> None:
    disk = check_disk_space(tmp_path, hard_floor_gb=0.001, warn_low_gb=0.002)
    assert disk["healthy_to_proceed"] is True

    # Cache pruning: old file removed, fresh file preserved
    cache = tmp_path / "build_cache"
    cache.mkdir()
    old_f = cache / "old.obj"
    fresh_f = cache / "fresh.obj"
    old_f.write_bytes(b"x" * 2048)
    fresh_f.write_bytes(b"y" * 2048)
    now = time.time()
    os.utime(old_f, (now - 3600, now - 3600))
    os.utime(fresh_f, (now, now))

    rep = prune_cache_dir_to_budget(cache, budget_gb=0.000001, stale_minutes=10.0, active_processes=[], now_ts=now)
    assert rep["removed_files"] == 1
    assert not old_f.exists()
    assert fresh_f.exists()

    # Run artifact rotation
    runs = tmp_path / "runs"
    runs.mkdir()
    old_patch = runs / "iter_01.patch"
    old_patch.write_text("diff\n", encoding="utf-8")
    os.utime(old_patch, (now - 40 * 86400, now - 40 * 86400))
    offload = tmp_path / "offload"
    rot = rotate_run_artifacts(runs, ttl_days=30.0, offload_dir=offload, now_ts=now)
    assert len(rot["offloaded"]) == 1
    assert (offload / "iter_01.patch").is_file()

    # Stale worktree reaper
    repo = tmp_path / "repo2"
    wt_root = tmp_path / "wt2"
    _init_repo(repo)
    w = create_worktree("old1", repo, wt_root)
    wp = Path(w["worktree_path"])
    os.utime(wp, (now - 10 * 3600, now - 10 * 3600))
    reaped = reap_stale_worktrees(wt_root, repo, max_age_hours=6.0, now_ts=now)
    assert len(reaped["reaped_worktrees"]) == 1
    assert not wp.exists()
