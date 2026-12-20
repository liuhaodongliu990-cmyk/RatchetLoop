"""Tests for 4-Tier FTS5 Memory Recall, Staleness Detection, 5-Phase Loop Gate & MDL Score."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from ratchetloop.loop_gate import (
    audit_evolving_ceilings,
    audit_wave_blueprint,
    check_disjoint_file_ownership,
    compute_mdl_ratchet_score,
)
from ratchetloop.memory_recall import build_memory_brief, rebuild_memory_index
from ratchetloop.sandbox import build_scrubbed_env


def test_memory_fts5_recall_under_4kb_and_staleness_detection(tmp_path: Path) -> None:
    # Create target repo and advance HEAD after ADR valid_at_commit_sha
    repo = tmp_path / "target"
    repo.mkdir()
    env = build_scrubbed_env()
    subprocess.run(["git", "-C", str(repo), "init"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@l"], env=env, check=True, capture_output=True)
    (repo / "retry.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "--", "retry.py"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "v0"], env=env, check=True, capture_output=True)
    sha_v0 = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], env=env, text=True).strip()

    # Mutate retry.py so ADR tied to sha_v0 becomes stale!
    (repo / "retry.py").write_text("x = 2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "--", "retry.py"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "v1"], env=env, check=True, capture_output=True)

    mem_dir = tmp_path / "memory"
    mem_dir.mkdir()
    (mem_dir / "decisions_adr.jsonl").write_text(
        json.dumps(
            {
                "id": "ADR-001",
                "status": "accepted",
                "title": "AIMD Backoff Contract",
                "decision": "Release worker slots during backoff.",
                "rationale": "Avoid head-of-line deadlock.",
                "valid_at_commit_sha": sha_v0,
                "touched_files": ["retry.py"],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (mem_dir / "graveyard.jsonl").write_text(
        json.dumps(
            {
                "id": "GRAVE-0001",
                "hypothesis": "Flat retry timeout",
                "failure_stage": "V1_RACE",
                "root_cause": "Synchronized thundering herd on retry.py",
                "touched_files": ["retry.py"],
            }
        )
        + "\n",
        encoding="utf-8",
    )

    idx = rebuild_memory_index(mem_dir)
    assert idx["total_indexed"] == 2

    brief = build_memory_brief(["retry", "backoff"], mem_dir, target_repo=repo, max_bytes=4000)
    assert brief["byte_length"] <= 4000
    assert "ADR-001" in brief["recalled_ids"]
    assert "ADR-001" in brief["stale_flagged_ids"]
    assert "[STALE-CHECK-REQUIRED]" in brief["brief_markdown"]


def test_loop_gate_blueprint_disjoint_evolving_and_mdl(tmp_path: Path) -> None:
    good_plan = """# Wave-01 Plan
- Why 1: Requests timed out under load.
- Why 2: Concurrency stayed fixed at 16 during HTTP 502 bursts.
- Why 3: Missing feedback control on worker pool admission.
- Broken Invariant: In-flight load must back off multiplicatively on congestion.
- Cross-Domain Synthesis: Control Theory (AIMD) + Queueing Theory (Little's Law).
- Counterfactual Test Plan: Simulated 502 burst test fails on v0 and passes on v1.
"""
    res_ok = audit_wave_blueprint(
        good_plan,
        track_files={"wt_a": ["a.py", "b.py"], "wt_b": ["c.py"]},
    )
    assert res_ok.passed is True
    assert res_ok.whys_depth >= 3
    assert len(res_ok.disciplines_detected) >= 2

    # Overlapping file ownership and shallow plan fail closed!
    res_bad = audit_wave_blueprint(
        "Just hack a quick timeout bump.",
        track_files={"wt_a": ["shared.py"], "wt_b": ["shared.py"]},
    )
    assert res_bad.passed is False
    assert "shared.py" in res_bad.overlapping_files
    assert check_disjoint_file_ownership({"t1": ["a.py"], "t2": ["a.py"]}) == {"a.py": ["t1", "t2"]}

    # Evolving line ceilings
    ev = tmp_path / "evolving"
    ev.mkdir()
    (ev / "guidelines.md").write_text("\n".join(f"line {i}" for i in range(250)), encoding="utf-8")
    ev_res = audit_evolving_ceilings(ev)
    assert ev_res["passed"] is False

    # MDL-penalized ratchet decision
    mdl_pass = compute_mdl_ratchet_score(
        objective_weights={"accuracy": 0.6, "latency": 0.4},
        metric_deltas={"accuracy": 0.08, "latency": 0.05},
        mdl_lambda=0.08,
        min_delta_u=0.02,
        net_loc_added=40,
    )
    assert mdl_pass["accepted"] is True

    mdl_bloated = compute_mdl_ratchet_score(
        objective_weights={"accuracy": 0.6, "latency": 0.4},
        metric_deltas={"accuracy": 0.01, "latency": 0.0},
        mdl_lambda=0.20,
        min_delta_u=0.015,
        net_loc_added=500,
        new_external_dependencies=2,
    )
    assert mdl_bloated["accepted"] is False
