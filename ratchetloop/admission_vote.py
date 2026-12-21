"""Separation-of-Powers Sealed Blind Subcommittee Voting Engine.

Enforces:
- Zero self-voting by the patch author (Judge != Builder).
- Mandatory recusal of configurable seats (e.g. chief architect) when they authored the patch,
  with optional alternate delegate seating.
- Hard safety veto (`VETO_SAFETY`) blocking admission regardless of affirmative count.
- Configurable minor (smoke) and major (full) quorum panels via `validation_voting.yaml`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import yaml

VALID_CHOICES: frozenset[str] = frozenset(
    {
        "APPROVE_V2_SMOKE",
        "APPROVE_V2_FULL",
        "DEFER_BATCH_MORE",
        "REJECT_REWORK",
        "VETO_SAFETY",
    }
)

# Uniform Full-Depth Thinking Invariant: downgraded/minimal thinking tiers cannot vote on safety gates.
FORBIDDEN_DOWNGRADED_MODEL_MARKERS: tuple[str, ...] = (
    "-low",
    "_low",
    "-medium",
    "_medium",
    "-minimal",
    "_minimal",
    "-off",
    "_off",
    "-disabled",
    "_disabled",
    "flash-lite",
    "flash_lite",
)


def is_downgraded_model_name(model_name: str) -> bool:
    """Return True if `model_name` indicates a downgraded thinking tier or lite model."""
    low = model_name.strip().lower()
    if not low:
        return True
    return any(marker in low for marker in FORBIDDEN_DOWNGRADED_MODEL_MARKERS)


def _model_matches_binding(actual_model: str, required_model: str) -> bool:
    act = actual_model.strip().lower()
    req = required_model.strip().lower()
    if not req:
        return True
    if req.endswith("*"):
        return act.startswith(req[:-1])
    return act == req


class VotingGovernanceError(RuntimeError):
    """Raised when voting rules, recusal, or sealed ballot integrity are violated."""


@dataclass
class SealedBallot:
    agent: str
    model: str
    choice: str
    rationale: str


def load_voting_constitution(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict) or "panels" not in data:
        raise VotingGovernanceError(f"Invalid validation_voting.yaml at {path}")
    return data


def tally_admission_vote(
    update_tier: str,
    patch_author: str,
    ballots: Sequence[SealedBallot],
    *,
    voting_config: Optional[Dict[str, Any]] = None,
    voting_config_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Deterministically validate eligibility/recusal and tally sealed blind ballots."""
    if voting_config is not None:
        cfg = voting_config
    elif voting_config_path is not None:
        cfg = load_voting_constitution(voting_config_path)
    else:
        raise VotingGovernanceError("Either voting_config or voting_config_path must be supplied")

    tier = update_tier.strip().lower()
    panels = cfg.get("panels") or {}
    if tier == "minor":
        panel_cfg = panels["minor_v2_smoke_panel"]
        target_approve_choice = "APPROVE_V2_SMOKE"
    elif tier == "major":
        panel_cfg = panels["major_v2_full_panel"]
        target_approve_choice = "APPROVE_V2_FULL"
    else:
        raise VotingGovernanceError(f"Unknown update_tier {update_tier!r}: expected 'minor' or 'major'")

    author_norm = patch_author.strip().lower()
    proto = cfg.get("voting_protocol") or {}
    recusal_cfg = proto.get("mandatory_recusal") or proto.get("mandatory_architect_recusal") or {}
    recusal_seat = str(recusal_cfg.get("applies_to_seat", "")).strip().lower()
    alternates = {str(a).strip().lower() for a in (recusal_cfg.get("alternate_delegate_pool") or ())}

    roster = list(panel_cfg.get("roster") or ())
    roster_by_agent = {str(r["agent"]).strip().lower(): r for r in roster}
    veto_capable_agents = {
        str(r["agent"]).strip().lower() for r in roster if r.get("has_safety_veto")
    }

    recused = bool(recusal_seat) and (author_norm == recusal_seat) and (recusal_seat in roster_by_agent)
    delegate_used: Optional[str] = None

    seen_agents: set[str] = set()
    accepted_ballots: List[Dict[str, str]] = []

    for b in ballots:
        ag = b.agent.strip().lower()
        ch = b.choice.strip().upper()
        mod = b.model.strip()
        if ch not in VALID_CHOICES:
            raise VotingGovernanceError(f"Invalid ballot choice {b.choice!r} from {b.agent}")
        if not b.rationale or not b.rationale.strip():
            raise VotingGovernanceError(f"Ballot from {b.agent} missing mandatory rationale")
        if proto.get("forbid_downgraded_models", True) and is_downgraded_model_name(mod):
            raise VotingGovernanceError(
                f"Downgraded or empty model {b.model!r} forbidden for admission seat {b.agent!r}"
            )
        if proto.get("forbid_builder_self_voting", True) and ag == author_norm:
            raise VotingGovernanceError(
                f"Self-voting forbidden: patch author {patch_author!r} submitted a ballot!"
            )
        if ag in seen_agents:
            raise VotingGovernanceError(f"Duplicate ballot from agent {b.agent!r}")

        if ag in roster_by_agent:
            seat_cfg = roster_by_agent[ag]
            required_mod = str(seat_cfg.get("required_model") or seat_cfg.get("model") or "").strip()
            if proto.get("enforce_seat_model_binding", True) and required_mod:
                if not _model_matches_binding(mod, required_mod):
                    raise VotingGovernanceError(
                        f"Seat {b.agent!r} requires model {required_mod!r}, got {mod!r}"
                    )
        elif recused and ag in alternates and delegate_used is None:
            delegate_used = ag
        else:
            raise VotingGovernanceError(
                f"Agent {b.agent!r} is not an eligible seat on the {tier} admission panel"
            )

        seen_agents.add(ag)
        accepted_ballots.append(asdict(SealedBallot(ag, mod, ch, b.rationale.strip())))

    expected_seats = int(panel_cfg["seats_total"])
    quorum_min = int(panel_cfg["quorum_approve_min"])
    if recused and delegate_used is None:
        expected_seats -= 1
        quorum_min = int(panel_cfg.get("quorum_approve_min_on_recusal_without_delegate", quorum_min - 1))

    if len(accepted_ballots) != expected_seats:
        raise VotingGovernanceError(
            f"Expected {expected_seats} eligible sealed ballots for {tier} panel, got {len(accepted_ballots)}"
        )

    vetoes = [b for b in accepted_ballots if b["choice"] == "VETO_SAFETY"]
    approves = [
        b
        for b in accepted_ballots
        if b["choice"] == target_approve_choice
        or (tier == "minor" and b["choice"] == "APPROVE_V2_FULL")
    ]
    defers = [b for b in accepted_ballots if b["choice"] == "DEFER_BATCH_MORE"]
    rejects = [b for b in accepted_ballots if b["choice"] == "REJECT_REWORK"]

    if len(vetoes) > int(panel_cfg.get("max_vetoes_allowed", 0)):
        outcome = "VETOED_SAFETY"
        approved_for_validation = False
    elif len(approves) >= quorum_min:
        outcome = target_approve_choice
        approved_for_validation = True
    elif len(approves) + len(defers) >= quorum_min and len(rejects) == 0:
        outcome = "DEFER_BATCH_MORE"
        approved_for_validation = False
    else:
        outcome = "REJECTED_REWORK"
        approved_for_validation = False

    return {
        "update_tier": tier,
        "patch_author": patch_author,
        "author_recused": recused,
        "alternate_delegate": delegate_used,
        "seats_counted": len(accepted_ballots),
        "quorum_required": quorum_min,
        "approve_count": len(approves),
        "defer_count": len(defers),
        "reject_count": len(rejects),
        "veto_count": len(vetoes),
        "veto_seats_triggered": [b["agent"] for b in vetoes if b["agent"] in veto_capable_agents],
        "outcome": outcome,
        "approved_for_validation": approved_for_validation,
        "ballots": accepted_ballots,
    }
