"""Tests for Sealed Blind Admission Voting & Cryptographic Milestone Interlock."""

from __future__ import annotations

from pathlib import Path

import pytest

from ratchetloop.admission_vote import SealedBallot, VotingGovernanceError, tally_admission_vote
from ratchetloop.milestone_ledger import (
    MilestoneInterlockError,
    finalize_milestone,
    start_pre_validation_milestone,
    verify_milestone_interlock,
)
from ratchetloop.scaffold import TEMPLATES_DIR


def _voting_cfg_path() -> Path:
    return TEMPLATES_DIR / "validation_voting.yaml"


def test_voting_forbids_self_voting() -> None:
    ballots = [
        SealedBallot("examiner-a", "m1", "APPROVE_V2_SMOKE", "ok"),
        SealedBallot("examiner-b", "m2", "APPROVE_V2_SMOKE", "ok"),
        SealedBallot("critic", "m3", "APPROVE_V2_SMOKE", "ok"),
    ]
    with pytest.raises(VotingGovernanceError, match="Self-voting forbidden"):
        tally_admission_vote("minor", "critic", ballots, voting_config_path=_voting_cfg_path())


def test_voting_architect_recusal_with_and_without_delegate() -> None:
    # 1. Without delegate -> 4 ballots, quorum drops to 3
    ballots_no_del = [
        SealedBallot("examiner-a", "m1", "APPROVE_V2_FULL", "safe"),
        SealedBallot("examiner-b", "m2", "APPROVE_V2_FULL", "grounded"),
        SealedBallot("critic", "m3", "APPROVE_V2_FULL", "clean"),
        SealedBallot("coordinator", "orch", "DEFER_BATCH_MORE", "can wait"),
    ]
    res = tally_admission_vote("major", "architect", ballots_no_del, voting_config_path=_voting_cfg_path())
    assert res["author_recused"] is True
    assert res["alternate_delegate"] is None
    assert res["quorum_required"] == 3
    assert res["approved_for_validation"] is True

    # 2. With alternate delegate -> 5 ballots, quorum stays 4
    ballots_with_del = ballots_no_del + [
        SealedBallot("algo-analyst", "m4", "APPROVE_V2_FULL", "strong ROI"),
    ]
    res2 = tally_admission_vote("major", "architect", ballots_with_del, voting_config_path=_voting_cfg_path())
    assert res2["author_recused"] is True
    assert res2["alternate_delegate"] == "algo-analyst"
    assert res2["quorum_required"] == 4
    assert res2["approved_for_validation"] is True


def test_safety_veto_blocks_even_with_majority_approval() -> None:
    ballots = [
        SealedBallot("examiner-a", "m1", "VETO_SAFETY", "redline regression detected"),
        SealedBallot("examiner-b", "m2", "APPROVE_V2_SMOKE", "looks ok"),
        SealedBallot("critic", "m3", "APPROVE_V2_SMOKE", "looks ok"),
    ]
    res = tally_admission_vote("minor", "builder-a", ballots, voting_config_path=_voting_cfg_path())
    assert res["outcome"] == "VETOED_SAFETY"
    assert res["approved_for_validation"] is False
    assert "examiner-a" in res["veto_seats_triggered"]


def test_milestone_interlock_lifecycle(tmp_path: Path) -> None:
    ms_dir = tmp_path / "milestones"
    ballots = [
        SealedBallot("examiner-a", "m1", "APPROVE_V2_SMOKE", "safe"),
        SealedBallot("examiner-b", "m2", "APPROVE_V2_SMOKE", "grounded"),
        SealedBallot("critic", "m3", "APPROVE_V2_SMOKE", "clean"),
    ]
    vote = tally_admission_vote("minor", "builder-a", ballots, voting_config_path=_voting_cfg_path())

    rec = start_pre_validation_milestone(
        ms_dir,
        update_tier="minor",
        track="track_a",
        base_sha="abc1234",
        candidate_diff_sha="def5678",
        touched_files=["src/core.py"],
        root_cause_chain="5-Whys proven",
        cross_domain_rationale="Control theory + Formal methods",
        v0_v1_proof="V0+V1 100% PASS",
        vote_tally=vote,
        budget_remaining_pre={"primary": 25.0, "secondary": 25.0},
        currency="USD",
    )
    assert rec["milestone_id"] == "MS-0001"
    assert (ms_dir / rec["dossier_file"]).is_file()
    assert (ms_dir / "MILESTONES.md").is_file()

    # Valid interlock verification succeeds
    st = verify_milestone_interlock(ms_dir, "MS-0001", interlock_token=rec["interlock_token"])
    assert st["status"] == "VALIDATION_STARTED"

    # Bad token blocked
    with pytest.raises(MilestoneInterlockError, match="interlock_token invalid"):
        verify_milestone_interlock(ms_dir, "MS-0001", interlock_token="deadbeef")

    # Finalize closes interlock
    fin = finalize_milestone(
        ms_dir,
        "MS-0001",
        final_verdict="MERGED",
        spent_by_profile={"primary": 0.42},
        tokens_by_profile={"primary": 50000},
        remaining_post_by_profile={"primary": 24.58},
        redacted_metrics={"delta_u": 0.04},
        closure_ref="ratchet/ms-0001-pass@def5678",
    )
    assert fin["final_verdict"] == "MERGED"

    # Re-using finalized milestone interlock fails closed
    with pytest.raises(MilestoneInterlockError, match="VALIDATION_FINALIZED"):
        verify_milestone_interlock(ms_dir, "MS-0001")
