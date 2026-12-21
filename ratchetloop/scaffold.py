"""Project scaffolder (`ratchet init`) and Agent Skill installer (`ratchet install-skill`)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from ratchetloop.memory_recall import rebuild_memory_index

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
SKILL_SOURCE_FILE = Path(__file__).resolve().parent / "skills" / "ratchetloop" / "SKILL.md"


def _render_template(template_name: str, substitutions: Dict[str, str]) -> str:
    raw = (TEMPLATES_DIR / template_name).read_text(encoding="utf-8")
    for k, v in substitutions.items():
        raw = raw.replace(f"{{{{{k}}}}}", v)
    return raw


def init_control_plane(
    control_plane_dir: Path,
    target_repo: Path,
    *,
    project_name: Optional[str] = None,
    worktree_root: Optional[Path] = None,
    currency: str = "USD",
    init_git: bool = True,
) -> Dict[str, Any]:
    """Scaffold a complete Twin-Repo RatchetLoop Control Plane for any target repository."""
    cp = Path(control_plane_dir).resolve()
    target = Path(target_repo).resolve()
    proj = project_name or target.name
    if worktree_root is None:
        if os.name == "nt":
            wt_root = Path(f"{cp.drive or 'C:'}/rl_wt")
        else:
            wt_root = Path.home() / ".ratchetloop" / "wt"
    else:
        wt_root = Path(worktree_root).resolve()

    subs = {
        "PROJECT_NAME": proj,
        "TARGET_REPO": target.as_posix(),
        "CONTROL_PLANE_ROOT": cp.as_posix(),
        "WORKTREE_ROOT": wt_root.as_posix(),
        "CURRENCY": currency.upper(),
    }

    # Create canonical twin-repo control-plane directories
    for rel_dir in (
        "constitution",
        "constitution/holdout_eval",
        "evolving",
        "memory",
        "memory/adrs",
        "memory/entity_cards",
        "memory/handoffs",
        "memory/milestones",
        "memory/plans",
        "memory/retrospectives",
        "memory/rfcs",
        "memory/runs",
    ):
        (cp / rel_dir).mkdir(parents=True, exist_ok=True)

    written: List[str] = []
    file_map = {
        "constitution/north_star.yaml": "north_star.yaml",
        "constitution/boundaries.yaml": "boundaries.yaml",
        "constitution/guiding_principles.yaml": "guiding_principles.yaml",
        "constitution/validation_voting.yaml": "validation_voting.yaml",
        "constitution/rate_card.yaml": "rate_card.yaml",
        "constitution/val_profiles.example.yaml": "val_profiles.example.yaml",
        "constitution/funnel.yaml": "funnel.yaml",
        "constitution/loop_paradigm.md": "loop_paradigm.md",
        "constitution/sandbox.gitconfig": "sandbox.gitconfig",
        "evolving/guidelines.md": "guidelines.md",
        "evolving/critic_checklist.md": "critic_checklist.md",
        "memory/plans/TEMPLATE_wave_plan.md": "wave_plan_template.md",
    }

    for dest_rel, tmpl_name in file_map.items():
        dest = cp / dest_rel
        if not dest.exists():
            dest.write_text(_render_template(tmpl_name, subs), encoding="utf-8", newline="\n")
            written.append(dest_rel)

    # Seed empty monotonic ledgers & .gitignore
    for ledger_rel in ("memory/decisions_adr.jsonl", "memory/graveyard.jsonl", "memory/milestones/milestones.jsonl"):
        lp = cp / ledger_rel
        if not lp.exists():
            lp.write_text("", encoding="utf-8", newline="\n")
            written.append(ledger_rel)

    gi = cp / ".gitignore"
    if not gi.exists():
        gi.write_text(
            "\n".join(
                [
                    "constitution/*.local.yaml",
                    "constitution/*.local.json",
                    "constitution/holdout_eval/**",
                    "memory/memory_index.sqlite*",
                    "memory/val_gateway.jsonl",
                    "memory/runs/**",
                    "__pycache__/",
                    ".pytest_cache/",
                    "",
                ]
            ),
            encoding="utf-8",
            newline="\n",
        )
        written.append(".gitignore")

    index_report = rebuild_memory_index(cp / "memory")

    git_initialized = False
    if init_git and not (cp / ".git").exists():
        subprocess.run(["git", "-C", str(cp), "init"], capture_output=True, check=False)
        subprocess.run(["git", "-C", str(cp), "config", "core.autocrlf", "false"], capture_output=True, check=False)
        subprocess.run(["git", "-C", str(cp), "config", "user.name", "RatchetLoop Governor"], capture_output=True, check=False)
        subprocess.run(["git", "-C", str(cp), "config", "user.email", "governor@ratchetloop.local"], capture_output=True, check=False)
        subprocess.run(["git", "-C", str(cp), "add", "--"] + written, capture_output=True, check=False)
        res = subprocess.run(
            ["git", "-C", str(cp), "commit", "-m", f"ratchet-cp: initialize {proj} Constitutional Ratchet control plane"],
            capture_output=True,
            check=False,
        )
        git_initialized = res.returncode == 0

    return {
        "project_name": proj,
        "control_plane_root": str(cp),
        "target_repo": str(target),
        "worktree_root": str(wt_root),
        "files_created": written,
        "memory_index": index_report,
        "git_initialized": git_initialized,
    }


def install_agent_skill(workspace_dir: Path) -> Dict[str, str]:
    """Install the bundled RatchetLoop Agent SKILL.md into `<workspace>/.agents/skills/ratchetloop/SKILL.md`."""
    dest = Path(workspace_dir).resolve() / ".agents" / "skills" / "ratchetloop" / "SKILL.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SKILL_SOURCE_FILE, dest)
    return {"installed_path": str(dest), "source": str(SKILL_SOURCE_FILE)}
