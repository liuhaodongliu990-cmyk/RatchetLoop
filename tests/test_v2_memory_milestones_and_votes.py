"""Tests for CR-RSI v0.2.0 Wave Archival, Markdown Sync, Auto-Healing FTS5 & Model-Locked Voting."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ratchetloop.admission_vote import SealedBallot, VotingGovernanceError, tally_admission_vote
from ratchetloop.memory_recall import (
    build_memory_brief,
    check_memory_index_freshness,
    rebuild_memory_index,
)
from ratchetloop.milestone_ledger import (
    MilestoneInterlockError,
    load_milestone_states,
    record_wave_milestone,
    sync_markdown_milestones,
)
from ratchetloop.scaffold import TEMPLATES_DIR


def test_record_wave_milestone_and_idempotent_markdown_sync(tmp_path: Path) -> None:
    ms_dir = tmp_path / "milestones"

    # Non-APPROVED verdict fails closed
    with pytest.raises(MilestoneInterlockError, match="APPROVED"):
        record_wave_milestone(
            ms_dir,
            track="track_a",
            base_sha="aaa1111",
            candidate_diff_sha="bbb2222",
            touched_files=["src/core.py"],
            root_cause_chain="5-Whys proven",
            cross_domain_rationale="control + formal methods",
            v0_v1_proof="V0+V1 pass",
            closure_ref="ratchet/ms-0001@bbb2222",
            reviewer_model="architect-high",
            reviewer_verdict="CHANGES_REQUESTED",
        )

    # APPROVED verdict atomically archives wave milestone
    rec = record_wave_milestone(
        ms_dir,
        track="track_a",
        base_sha="aaa1111",
        candidate_diff_sha="bbb2222",
        touched_files=["src/core.py"],
        root_cause_chain="Eliminated silent fallback",
        cross_domain_rationale="control + formal methods",
        v0_v1_proof="V0+V1 pass",
        closure_ref="ratchet/ms-0001@bbb2222",
        reviewer_model="architect-high",
        reviewer_verdict="APPROVED",
        spent_by_profile={"primary": 1.25},
        currency="USD",
    )
    assert rec["milestone_id"] == "MS-0001"
    assert rec["event"] == "WAVE_ARCHIVE"
    assert (ms_dir / rec["dossier_file"]).is_file()
    assert "MS-0001" in (ms_dir / "MILESTONES.md").read_text(encoding="utf-8")

    # Add an orphan standalone Markdown dossier with underscore after MS-0005
    (ms_dir / "MS-0005_20261221_wave_telemetry.md").write_text(
        "# MS-0005 Wave Telemetry Gate\n\n- Tag: `ratchet/ms-0005-pass`\n- Total cloud spend: 3.45 USD\n",
        encoding="utf-8",
    )

    sync1 = sync_markdown_milestones(ms_dir, currency="USD")
    assert sync1["synced_ids"] == ["MS-0005"]
    assert sync1["total_milestones"] == 2
    states = load_milestone_states(ms_dir)
    assert "MS-0005" in states
    assert states["MS-0005"]["post_validation"]["closure_ref"] == "ratchet/ms-0005-pass"

    # Second sync is strictly idempotent
    sync2 = sync_markdown_milestones(ms_dir, currency="USD")
    assert sync2["synced_ids"] == []
    assert "MS-0005" in sync2["skipped_existing"]


def test_memory_index_freshness_auto_heal_and_orphan_indexing(tmp_path: Path) -> None:
    mem_dir = tmp_path / "memory"
    (mem_dir / "adrs").mkdir(parents=True)
    (mem_dir / "milestones").mkdir(parents=True)
    (mem_dir / "decisions_adr.jsonl").write_text(
        json.dumps({"id": "ADR-001", "status": "active", "title": "Base Contract", "decision": "Keep LF."}) + "\n",
        encoding="utf-8",
    )

    # Missing index -> not fresh
    st0 = check_memory_index_freshness(mem_dir)
    assert st0["fresh"] is False
    assert st0["reason"] == "index_missing"

    idx = rebuild_memory_index(mem_dir)
    assert idx["total_indexed"] == 1
    assert check_memory_index_freshness(mem_dir)["fresh"] is True

    # Add a new Markdown ADR and an orphan MS-*.md without manually calling rebuild!
    (mem_dir / "adrs" / "ADR-009_silent_fallback.md").write_text(
        "# ADR-009 Zero Silent Fallback\nFail closed whenever runtime fallback lacks WARN logs.\n",
        encoding="utf-8",
    )
    (mem_dir / "milestones" / "MS-0099_20261221_wave99.md").write_text(
        "# MS-0099 Wave 99 Telemetry Hardening\nEliminated empty decisive fact summaries.\n",
        encoding="utf-8",
    )

    st_stale = check_memory_index_freshness(mem_dir)
    assert st_stale["fresh"] is False
    assert st_stale["reason"] == "source_fingerprint_changed"

    # build_memory_brief MUST auto-heal and recall both new documents!
    brief = build_memory_brief(["silent", "fallback", "MS-0099", "telemetry"], mem_dir)
    assert brief["auto_rebuilt_index"] is True
    assert "ADR:ADR-009_silent_fallback" in brief["recalled_ids"]
    assert "MS-0099" in brief["recalled_ids"]
    assert check_memory_index_freshness(mem_dir)["fresh"] is True

    # Subsequent recall without changes does NOT rebuild unnecessarily
    brief2 = build_memory_brief(["telemetry"], mem_dir)
    assert brief2["auto_rebuilt_index"] is False


def test_admission_vote_anti_downgrade_and_seat_model_binding() -> None:
    # 1. Downgraded thinking-tier model fails closed
    bad_ballots = [
        SealedBallot("examiner-a", "model-alpha-low", "APPROVE_V2_SMOKE", "looks ok"),
        SealedBallot("examiner-b", "model-beta-xhigh", "APPROVE_V2_SMOKE", "looks ok"),
        SealedBallot("critic", "model-gamma-high", "APPROVE_V2_SMOKE", "looks ok"),
    ]
    with pytest.raises(VotingGovernanceError, match="Downgraded or empty model"):
        tally_admission_vote("minor", "builder-a", bad_ballots, voting_config_path=TEMPLATES_DIR / "validation_voting.yaml")

    # 2. Seat model binding rejects wrong model and accepts matching model
    custom_cfg = {
        "voting_protocol": {
            "forbid_builder_self_voting": True,
            "forbid_downgraded_models": True,
            "enforce_seat_model_binding": True,
        },
        "panels": {
            "minor_v2_smoke_panel": {
                "seats_total": 3,
                "quorum_approve_min": 2,
                "max_vetoes_allowed": 0,
                "roster": [
                    {"seat": "redline", "agent": "examiner-a", "required_model": "examiner-alpha-xhigh", "has_safety_veto": True},
                    {"seat": "grounding", "agent": "examiner-b", "required_model": "examiner-beta-*", "has_safety_veto": False},
                    {"seat": "critic", "agent": "critic", "required_model": "architect-high", "has_safety_veto": True},
                ],
            }
        },
    }
    wrong_seat_model = [
        SealedBallot("examiner-a", "other-model-xhigh", "APPROVE_V2_SMOKE", "ok"),
        SealedBallot("examiner-b", "examiner-beta-xhigh", "APPROVE_V2_SMOKE", "ok"),
        SealedBallot("critic", "architect-high", "APPROVE_V2_SMOKE", "ok"),
    ]
    with pytest.raises(VotingGovernanceError, match="requires model"):
        tally_admission_vote("minor", "builder-a", wrong_seat_model, voting_config=custom_cfg)

    good_seat_models = [
        SealedBallot("examiner-a", "examiner-alpha-xhigh", "APPROVE_V2_SMOKE", "ok"),
        SealedBallot("examiner-b", "examiner-beta-xhigh", "APPROVE_V2_SMOKE", "ok"),
        SealedBallot("critic", "architect-high", "APPROVE_V2_SMOKE", "ok"),
    ]
    res = tally_admission_vote("minor", "builder-a", good_seat_models, voting_config=custom_cfg)
    assert res["approved_for_validation"] is True
