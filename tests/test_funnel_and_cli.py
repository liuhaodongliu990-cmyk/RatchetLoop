"""Tests for Config-Driven Verification Funnel, `ratchet init`, `install-skill`, and Unified CLI."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from ratchetloop.cli import main as cli_main
from ratchetloop.funnel import run_verification_funnel
from ratchetloop.sandbox import build_scrubbed_env


def _init_sample_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    env = build_scrubbed_env()
    subprocess.run(["git", "-C", str(repo), "init"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@local"], env=env, check=True, capture_output=True)
    (repo / "policy.py").write_text("def enforce_safety():\n    return 'high'\n", encoding="utf-8", newline="\n")
    (repo / "test_policy.py").write_text(
        "from policy import enforce_safety\n\ndef test_safety():\n    assert enforce_safety() == 'high'\n",
        encoding="utf-8",
        newline="\n",
    )
    subprocess.run(["git", "-C", str(repo), "add", "--", "policy.py", "test_policy.py"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], env=env, check=True, capture_output=True)


def test_funnel_catches_symbol_tamper_and_test_skip(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_sample_repo(repo)

    fcfg = {
        "enable_test_tamper_guard": True,
        "symbol_locks": [
            {"path": "policy.py", "required_regex": r"return\s+'high'", "forbidden_regex": r"return\s+'low'"}
        ],
        "max_file_loc": {"max_loc": 50, "include_globs": ["*.py"], "exclude_globs": ["*test*"]},
    }

    # Clean baseline passes
    rep_ok = run_verification_funnel(repo, fcfg, tier="v0", base_ref="HEAD")
    assert rep_ok.passed is True

    # Tamper with locked symbol AND inject @pytest.mark.skip -> both caught!
    (repo / "policy.py").write_text("def enforce_safety():\n    return 'low'\n", encoding="utf-8", newline="\n")
    (repo / "test_policy.py").write_text(
        "import pytest\nfrom policy import enforce_safety\n\n@pytest.mark.skip('flaky')\ndef test_safety():\n    assert enforce_safety() == 'high'\n",
        encoding="utf-8",
        newline="\n",
    )
    rep_bad = run_verification_funnel(repo, fcfg, tier="v0", base_ref="HEAD")
    assert rep_bad.passed is False
    failed_names = {c.name for c in rep_bad.checks if not c.passed}
    assert "v0_symbol_locks" in failed_names
    assert "v0_test_tamper_guard" in failed_names


def test_cli_init_status_memory_loop_and_install_skill(tmp_path: Path, capsys) -> None:
    target = tmp_path / "my_app"
    cp = tmp_path / "my_app_cp"
    wt_root = tmp_path / "wt"
    _init_sample_repo(target)

    rc = cli_main(["init", "--target", str(target), "--dir", str(cp), "--worktree-root", str(wt_root)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["git_initialized"] is True
    assert (cp / "constitution" / "north_star.yaml").is_file()
    assert (cp / "evolving" / "critic_checklist.md").is_file()

    rc_st = cli_main(["--control-plane", str(cp), "status"])
    assert rc_st == 0
    st = json.loads(capsys.readouterr().out)
    assert st["evolving_ceilings"]["passed"] is True

    rc_t0 = cli_main(["--control-plane", str(cp), "governor", "checkpoint-t0", "--date", "20261220"])
    assert rc_t0 == 0
    capsys.readouterr()

    rc_cmd_ok = cli_main(["--control-plane", str(cp), "sandbox", "check-cmd", "pytest -q"])
    assert rc_cmd_ok == 0
    capsys.readouterr()

    rc_cmd_bad = cli_main(["--control-plane", str(cp), "sandbox", "check-cmd", "git push origin main"])
    assert rc_cmd_bad == 2
    capsys.readouterr()

    rc_skill = cli_main(["install-skill", "--workspace", str(target)])
    assert rc_skill == 0
    assert (target / ".agents" / "skills" / "ratchetloop" / "SKILL.md").is_file()
