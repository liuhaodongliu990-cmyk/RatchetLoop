"""Unified configuration loader for a RatchetLoop Twin-Repo Control Plane."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml


class ConfigError(RuntimeError):
    """Raised when control-plane configuration is missing or malformed."""


@dataclass
class ControlPlaneConfig:
    """Resolved paths and constitutional settings for a RatchetLoop control plane."""

    control_plane_root: Path
    target_repo: Path
    worktree_root: Path
    integration_branch: str = "ratchet/main"
    staging_branch: str = "ratchet/staging"
    target_tag_prefix: str = "ratchet/"
    control_plane_tag_prefix: str = "ratchet-cp/"
    currency: str = "USD"
    north_star: Dict[str, Any] = field(default_factory=dict)
    boundaries: Dict[str, Any] = field(default_factory=dict)
    guiding_principles: Dict[str, Any] = field(default_factory=dict)
    validation_voting: Dict[str, Any] = field(default_factory=dict)
    rate_card: Dict[str, Any] = field(default_factory=dict)
    funnel: Dict[str, Any] = field(default_factory=dict)

    @property
    def constitution_dir(self) -> Path:
        return self.control_plane_root / "constitution"

    @property
    def memory_dir(self) -> Path:
        return self.control_plane_root / "memory"

    @property
    def evolving_dir(self) -> Path:
        return self.control_plane_root / "evolving"

    @property
    def milestones_dir(self) -> Path:
        return self.memory_dir / "milestones"

    @property
    def plans_dir(self) -> Path:
        return self.memory_dir / "plans"

    @property
    def runs_dir(self) -> Path:
        return self.memory_dir / "runs"

    @property
    def budget_ledger_path(self) -> Path:
        return self.memory_dir / "val_budget_ledger.json"

    @property
    def gateway_log_path(self) -> Path:
        return self.memory_dir / "val_gateway.jsonl"

    @property
    def memory_index_path(self) -> Path:
        return self.memory_dir / "memory_index.sqlite"

    @property
    def sandbox_gitconfig_path(self) -> Path:
        return self.constitution_dir / "sandbox.gitconfig"

    @property
    def local_profiles_path(self) -> Path:
        return self.constitution_dir / "val_profiles.local.yaml"

    @property
    def voting_config_path(self) -> Path:
        return self.constitution_dir / "validation_voting.yaml"

    @property
    def funnel_config_path(self) -> Path:
        return self.constitution_dir / "funnel.yaml"

    @property
    def empty_home_dir(self) -> Path:
        return self.worktree_root / ".empty_home"


def _load_yaml_optional(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"Expected YAML mapping in {path}, got {type(raw).__name__}")
    return raw


def _default_worktree_root(control_plane_root: Path) -> Path:
    if os.name == "nt":
        drive = control_plane_root.drive or "C:"
        return Path(f"{drive}/rl_wt")
    return Path.home() / ".ratchetloop" / "wt"


def resolve_control_plane_root(explicit: Optional[Path] = None) -> Path:
    """Locate the active control plane via explicit path, RATCHETLOOP_HOME, or CWD walk-up."""
    if explicit is not None:
        return Path(explicit).resolve()
    env_root = os.environ.get("RATCHETLOOP_HOME", "").strip()
    if env_root:
        return Path(env_root).resolve()
    cur = Path.cwd().resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / "constitution" / "north_star.yaml").is_file():
            return candidate
    return cur


def _resolve_path_field(raw: Any, base: Path, fallback: Path) -> Path:
    if not raw or not str(raw).strip():
        return fallback
    p = Path(str(raw).strip()).expanduser()
    if not p.is_absolute():
        p = (base / p).resolve()
    return p


def load_control_plane_config(
    control_plane_root: Optional[Path] = None,
    *,
    target_repo_override: Optional[Path] = None,
    worktree_root_override: Optional[Path] = None,
) -> ControlPlaneConfig:
    """Load all constitutional YAML files from `control_plane_root/constitution/`."""
    cp_root = resolve_control_plane_root(control_plane_root)
    cdir = cp_root / "constitution"

    north_star = _load_yaml_optional(cdir / "north_star.yaml")
    boundaries = _load_yaml_optional(cdir / "boundaries.yaml")
    guiding = _load_yaml_optional(cdir / "guiding_principles.yaml")
    voting = _load_yaml_optional(cdir / "validation_voting.yaml")
    rate_card = _load_yaml_optional(cdir / "rate_card.yaml")
    funnel = _load_yaml_optional(cdir / "funnel.yaml")

    target_repo = (
        Path(target_repo_override).resolve()
        if target_repo_override is not None
        else _resolve_path_field(north_star.get("target_repo"), cp_root, cp_root)
    )

    sandbox_cfg = boundaries.get("sandbox") if isinstance(boundaries.get("sandbox"), dict) else {}
    worktree_root = (
        Path(worktree_root_override).resolve()
        if worktree_root_override is not None
        else _resolve_path_field(
            sandbox_cfg.get("worktree_root"),
            cp_root,
            _default_worktree_root(cp_root),
        )
    )

    git_fw = (
        boundaries.get("git_checkpoint_and_anti_bloat_firewall")
        if isinstance(boundaries.get("git_checkpoint_and_anti_bloat_firewall"), dict)
        else {}
    )
    twin_tags = (
        git_fw.get("twin_repo_lockstep_tags")
        if isinstance(git_fw.get("twin_repo_lockstep_tags"), dict)
        else {}
    )

    integration_branch = str(north_star.get("integration_branch") or "ratchet/main").strip()
    staging_branch = str(north_star.get("staging_branch") or "ratchet/staging").strip()
    target_tag_prefix = str(twin_tags.get("target_repo_prefix") or "ratchet/").strip()
    cp_tag_prefix = str(twin_tags.get("control_plane_prefix") or "ratchet-cp/").strip()
    currency = str(rate_card.get("currency_base") or "USD").strip().upper()

    return ControlPlaneConfig(
        control_plane_root=cp_root,
        target_repo=target_repo,
        worktree_root=worktree_root,
        integration_branch=integration_branch,
        staging_branch=staging_branch,
        target_tag_prefix=target_tag_prefix,
        control_plane_tag_prefix=cp_tag_prefix,
        currency=currency,
        north_star=north_star,
        boundaries=boundaries,
        guiding_principles=guiding,
        validation_voting=voting,
        rate_card=rate_card,
        funnel=funnel,
    )


def get_boundaries_list(boundaries: Dict[str, Any], *keys: str, default: Tuple[str, ...] = ()) -> List[str]:
    """Safely fetch a string list from nested boundaries.yaml dicts."""
    cur: Any = boundaries
    for k in keys:
        if not isinstance(cur, dict):
            return list(default)
        cur = cur.get(k)
    if isinstance(cur, list):
        return [str(x) for x in cur if str(x).strip()]
    return list(default)
