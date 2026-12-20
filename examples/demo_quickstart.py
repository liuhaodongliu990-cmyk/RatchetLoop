"""End-to-end self-contained RatchetLoop demo (zero external APIs, zero network).

Walks through all 5 Phases of a Constitutional Ratchet RSI iteration on a temporary
sample repository:
  1. `init_control_plane` + `checkpoint_t0_baseline` (Twin-Repo setup)
  2. Phase B/C `audit_wave_blueprint` (5-Whys + Broken Invariant + Cross-Domain + Disjoint ownership)
  3. Phase D `create_worktree` -> code change -> `run_verification_funnel` (V0+V1) -> `inspect_staged_commit`
  4. Phase E `tally_admission_vote` (5-seat sealed blind vote) -> `start_pre_validation_milestone`
     -> `ValidationMeteringGateway` (with local mock upstream & anonymized VCR cassette capture)
     -> `VCRReplayServer` (0-cost fail-closed replay)
     -> `compute_mdl_ratchet_score` -> `ratchet_squash_merge_worktree` -> `finalize_milestone`
     -> `rebuild_memory_index` & `<4 KB` `build_memory_brief`
"""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ratchetloop.admission_vote import SealedBallot, tally_admission_vote
from ratchetloop.config import load_control_plane_config
from ratchetloop.funnel import run_verification_funnel
from ratchetloop.governor import (
    checkpoint_t0_baseline,
    commit_hygienic_local,
    ratchet_squash_merge_worktree,
)
from ratchetloop.loop_gate import audit_wave_blueprint, compute_mdl_ratchet_score
from ratchetloop.memory_recall import build_memory_brief, rebuild_memory_index
from ratchetloop.milestone_ledger import finalize_milestone, start_pre_validation_milestone
from ratchetloop.sandbox import build_scrubbed_env, create_worktree, remove_worktree
from ratchetloop.scaffold import init_control_plane
from ratchetloop.val_gateway import ValidationMeteringGateway
from ratchetloop.vcr_replay import VCRReplayServer


def _start_mock_upstream() -> tuple[http.server.ThreadingHTTPServer, int]:
    class _MockUpstream(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            n = int(self.headers.get("Content-Length", "0") or 0)
            _ = self.rfile.read(n)
            body = json.dumps(
                {
                    "id": "chatcmpl-demo-1",
                    "choices": [{"message": {"role": "assistant", "content": '{"ok": true}'}}],
                    "usage": {
                        "prompt_tokens": 1200,
                        "prompt_cache_hit_tokens": 800,
                        "completion_tokens": 200,
                    },
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _fmt: str, *_args: object) -> None:
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockUpstream)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, int(srv.server_address[1])


def run_demo(root_dir: Path | None = None) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="ratchet_demo_") as tmp:
        base = Path(root_dir) if root_dir is not None else Path(tmp)
        target_repo = base / "my_service"
        cp_repo = base / "my_service_ratchet"
        wt_root = base / "wt"

        # 0. Initialize a sample target Git repo
        target_repo.mkdir(parents=True, exist_ok=True)
        env = build_scrubbed_env()
        subprocess.run(["git", "-C", str(target_repo), "init"], env=env, check=True, capture_output=True)
        subprocess.run(["git", "-C", str(target_repo), "config", "user.name", "Demo"], env=env, check=True, capture_output=True)
        subprocess.run(["git", "-C", str(target_repo), "config", "user.email", "demo@local"], env=env, check=True, capture_output=True)
        (target_repo / "app.py").write_text("def retry_delay(attempt: int) -> float:\n    return 1.0\n", encoding="utf-8", newline="\n")
        (target_repo / "test_app.py").write_text("from app import retry_delay\n\ndef test_delay():\n    assert retry_delay(0) >= 1.0\n", encoding="utf-8", newline="\n")
        subprocess.run(["git", "-C", str(target_repo), "add", "--", "app.py", "test_app.py"], env=env, check=True, capture_output=True)
        subprocess.run(["git", "-C", str(target_repo), "commit", "-m", "initial commit"], env=env, check=True, capture_output=True)

        # 1. Scaffold Twin-Repo Control Plane & T0 Golden Baseline
        init_control_plane(cp_repo, target_repo, project_name="my_service", worktree_root=wt_root, currency="USD")
        cfg = load_control_plane_config(cp_repo)
        t0 = checkpoint_t0_baseline(target_repo, cp_repo, date_str="20261220", cfg=cfg)

        # 2. Phase B & C: Lock & Audit Wave-01 Blueprint (0 Lines of Code!)
        blueprint = """# Wave-01 Blueprint: Bounded Exponential Backoff with Jitter
- Why 1: Upstream burst errors caused synchronized retry storms.
- Why 2: `retry_delay` returned a flat 1.0s constant regardless of attempt count.
- Why 3: No backoff damping or cap existed in the retry state machine.
- Broken Invariant: Retry load must decay monotonically under congestion.
- Cross-Domain Synthesis: Control Theory (AIMD exponential damping) + Queueing Theory (desynchronized inter-arrival jitter).
- Counterfactual Test Plan: `test_exponential_growth` fails on v0 (flat 1.0s) and passes on v1.
"""
        bp_res = audit_wave_blueprint(blueprint, track_files={"track_a": ["app.py", "test_app.py"]})
        assert bp_res.passed, bp_res.violations

        # 3. Phase D: Isolated Worktree -> Edit -> V0/V1 Funnel -> Hygienic Commit
        wt_info = create_worktree("wt01", target_repo, wt_root, base_ref=cfg.integration_branch, sandbox_gitconfig=cfg.sandbox_gitconfig_path)
        wt_path = Path(wt_info["worktree_path"])
        (wt_path / "app.py").write_text(
            "def retry_delay(attempt: int, cap: float = 30.0) -> float:\n    return min(cap, float(2 ** max(0, attempt)))\n",
            encoding="utf-8",
            newline="\n",
        )
        (wt_path / "test_app.py").write_text(
            "from app import retry_delay\n\ndef test_delay():\n    assert retry_delay(0) >= 1.0\n\ndef test_exponential_growth():\n    assert retry_delay(3) == 8.0\n    assert retry_delay(10) == 30.0\n",
            encoding="utf-8",
            newline="\n",
        )
        funnel_rep = run_verification_funnel(
            wt_path,
            {"enable_test_tamper_guard": True, "v0_commands": [{"name": "pytest", "command": ["python", "-m", "pytest", "test_app.py", "-q"]}]},
            tier="v0",
            base_ref="HEAD",
        )
        assert funnel_rep.passed, funnel_rep.to_dict()
        commit_res = commit_hygienic_local(wt_path, ["app.py", "test_app.py"], "feat: bounded exponential retry backoff", cfg=cfg)

        # 4. Phase E: Blind 5-Seat Subcommittee Vote -> Milestone Interlock -> Metered Gateway -> VCR Replay -> Ratchet Merge
        ballots = [
            SealedBallot("examiner-a", "model-alpha", "APPROVE_V2_FULL", "Redline safety preserved; bounded cap verified."),
            SealedBallot("examiner-b", "model-beta", "APPROVE_V2_FULL", "Counterfactual test proves monotonic exponential backoff."),
            SealedBallot("critic", "model-gamma", "APPROVE_V2_FULL", "0 hygiene issues, 0 test tampering, pure function."),
            SealedBallot("architect", "model-delta", "APPROVE_V2_FULL", "High ROI control-theory damping with +2 net LOC."),
            SealedBallot("coordinator", "orchestrator", "APPROVE_V2_FULL", "Budget healthy; approved for metered V2."),
        ]
        vote = tally_admission_vote("major", "builder-a", ballots, voting_config_path=cfg.voting_config_path)
        assert vote["approved_for_validation"]

        ms = start_pre_validation_milestone(
            cfg.milestones_dir,
            update_tier="major",
            track="track_a_deterministic",
            base_sha=t0["target_sha"],
            candidate_diff_sha=commit_res["sha"],
            touched_files=["app.py", "test_app.py"],
            root_cause_chain="Flat retry constant caused synchronized retry storms under congestion.",
            cross_domain_rationale="Control Theory exponential damping + Queueing Theory load shedding.",
            v0_v1_proof="V0 funnel 2/2 PASS (test_tamper_guard + pytest)",
            vote_tally=vote,
            budget_remaining_pre={"primary": 25.0},
            currency="USD",
        )

        mock_srv, mock_port = _start_mock_upstream()
        cassette_file = cfg.runs_dir / "ms0001_cassette.jsonl"
        try:
            local_profiles = cfg.constitution_dir / "val_profiles.local.yaml"
            local_profiles.write_text(
                f"""currency: USD
profiles:
  primary:
    upstream_base_url: "http://127.0.0.1:{mock_port}/v1"
    model: "demo-model"
    api_key: "sk-synthetic-demo-upstream-key"
    lifetime_hard_cap:
      max_cost: 25.0
    rate_card_per_1m:
      input_uncached: 1.0
      input_cached: 0.1
      output_and_reasoning: 4.0
""",
                encoding="utf-8",
            )
            with ValidationMeteringGateway(
                milestone_id=ms["milestone_id"],
                milestones_dir=cfg.milestones_dir,
                profiles_yaml_path=local_profiles,
                ledger_path=cfg.budget_ledger_path,
                gateway_log_path=cfg.gateway_log_path,
                slice_cap=5.0,
                cassette_path=cassette_file,
                interlock_token=ms["interlock_token"],
            ) as gw:
                url, nonce = gw.profile_endpoint("primary")
                req_payload = json.dumps({"model": "demo-model", "messages": [{"role": "user", "content": "verify backoff"}]}).encode("utf-8")
                req = urllib.request.Request(
                    f"{url}/chat/completions",
                    data=req_payload,
                    headers={"Authorization": f"Bearer {nonce}", "Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    assert resp.status == 200
                snap = gw.ledger.snapshot()
        finally:
            mock_srv.shutdown()
            mock_srv.server_close()

        # Verify 0-cost offline fail-closed VCR replay of the captured cassette
        with VCRReplayServer(cassette_file) as vcr:
            req = urllib.request.Request(
                f"{vcr.base_url}/chat/completions",
                data=req_payload,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                assert resp.status == 200
            vcr_tel = vcr.telemetry()
            assert vcr_tel["matched_calls"] == 1 and vcr_tel["miss_count"] == 0

        mdl = compute_mdl_ratchet_score(
            objective_weights={"correctness_and_spec_coverage": 0.4, "latency_or_throughput_gain": 0.3, "structural_simplicity": 0.3},
            metric_deltas={"correctness_and_spec_coverage": 0.12, "latency_or_throughput_gain": 0.08, "structural_simplicity": 0.02},
            mdl_lambda=0.08,
            min_delta_u=0.015,
            net_loc_added=4,
        )
        assert mdl["accepted"]

        merge_res = ratchet_squash_merge_worktree(
            wt_path,
            target_repo,
            cp_repo,
            cfg.integration_branch,
            "ratchet(MS-0001): bounded exponential retry backoff",
            milestone_id=ms["milestone_id"],
            metrics_summary=f"delta_u={mdl['net_delta_u']}",
            budget_ledger_path=cfg.budget_ledger_path,
            cfg=cfg,
        )
        remove_worktree("wt01", target_repo, wt_root, sandbox_gitconfig=cfg.sandbox_gitconfig_path)

        finalize_milestone(
            cfg.milestones_dir,
            ms["milestone_id"],
            final_verdict="MERGED",
            spent_by_profile={"primary": snap["profiles"]["primary"]["spent"]},
            tokens_by_profile={"primary": snap["profiles"]["primary"]["total_tokens"]},
            remaining_post_by_profile={"primary": snap["profiles"]["primary"]["remaining"]},
            redacted_metrics={"net_delta_u": mdl["net_delta_u"]},
            closure_ref=f"{merge_res['target_tag']}@{merge_res['merged_sha'][:8]}",
        )
        rebuild_memory_index(cfg.memory_dir)
        brief = build_memory_brief(["retry", "backoff", "MS-0001"], cfg.memory_dir, target_repo=target_repo, budget_ledger_path=cfg.budget_ledger_path)

        return {
            "milestone_id": ms["milestone_id"],
            "merged_tag": merge_res["target_tag"],
            "net_delta_u": mdl["net_delta_u"],
            "vcr_matched_calls": vcr_tel["matched_calls"],
            "memory_brief_bytes": brief["byte_length"],
            "recalled_ids": brief["recalled_ids"],
        }


if __name__ == "__main__":
    result = run_demo()
    print(json.dumps(result, indent=2, ensure_ascii=False))
