"""Tests for CR-RSI v0.2.0 SSOT Budget Lifecycle, Top-Up Unlock, Reconciliation, Gateway Exec & VCR Stress."""

from __future__ import annotations

import http.server
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from ratchetloop.admission_vote import SealedBallot, tally_admission_vote
from ratchetloop.cli import main as cli_main
from ratchetloop.milestone_ledger import start_pre_validation_milestone
from ratchetloop.scaffold import TEMPLATES_DIR, init_control_plane
from ratchetloop.val_gateway import (
    BudgetCapError,
    ValBudgetLedger,
    load_canonical_profile_caps,
    run_command_through_gateway,
)
from ratchetloop.vcr_replay import VCRReplayServer


def _start_mock_upstream() -> tuple[http.server.ThreadingHTTPServer, int]:
    class _H(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            n = int(self.headers.get("Content-Length", "0") or 0)
            _ = self.rfile.read(n)
            body = json.dumps(
                {
                    "id": "cmpl-v2-1",
                    "choices": [{"message": {"role": "assistant", "content": "verified"}}],
                    "usage": {"prompt_tokens": 500, "prompt_cache_hit_tokens": 100, "completion_tokens": 100},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _fmt: str, *_args: object) -> None:
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, int(srv.server_address[1])


def test_authorized_topup_breaks_sticky_exhausted_and_never_downgrades(tmp_path: Path) -> None:
    ledger_path = tmp_path / "val_budget_ledger.json"
    ledger = ValBudgetLedger(ledger_path, {"primary": 1.0, "secondary": 1.0}, currency="USD")

    # Exhaust both profiles -> global_freeze becomes True
    assert ledger.try_reserve("primary", 1.0, 0.0, 10.0)[0]
    ledger.settle("primary", 1.0, 1.0, 1000)
    assert ledger.try_reserve("secondary", 1.0, 1.0, 10.0)[0]
    ledger.settle("secondary", 1.0, 1.0, 1000)

    snap_frozen = ledger.snapshot()
    assert snap_frozen["profiles"]["primary"]["exhausted"] is True
    assert snap_frozen["profiles"]["secondary"]["exhausted"] is True
    assert snap_frozen["global_freeze"] is True

    # Non-increasing topup or blank note must fail closed
    with pytest.raises(BudgetCapError):
        ledger.apply_authorized_topup("secondary", 1.0, "not increasing")
    with pytest.raises(BudgetCapError):
        ledger.apply_authorized_topup("secondary", 3.0, "   ")

    # Authorized topup breaks sticky exhaustion & clears global_freeze
    res = ledger.apply_authorized_topup("secondary", 3.0, "User authorized +2.0 USD for phase 2")
    assert res["new_cap"] == 3.0
    assert res["exhausted"] is False
    assert res["global_freeze"] is False
    assert res["remaining"] == 2.0

    # Reloading ledger with stale lower cap in YAML MUST NOT downgrade secondary's cap!
    reloaded = ValBudgetLedger(ledger_path, {"primary": 1.0, "secondary": 1.0}, currency="USD")
    snap2 = reloaded.snapshot()
    assert snap2["profiles"]["secondary"]["lifetime_cap"] == 3.0
    assert snap2["profiles"]["secondary"]["exhausted"] is False
    assert reloaded.try_reserve("secondary", 0.5, 0.0, 10.0)[0] is True


def test_record_direct_spend_idempotent_and_reconcile_external(tmp_path: Path) -> None:
    ledger = ValBudgetLedger(tmp_path / "budget.json", {"primary": 10.0}, currency="USD")

    first = ledger.record_direct_spend(
        milestone_id="MS-0005",
        profile_key="primary",
        spent=12.5,
        total_tokens=250_000,
        completed_requests=14,
        evidence_ref="outputs/ms0005/run.json",
        note="Historical CLI run",
    )
    assert first["already_recorded"] is False
    assert first["spent_total"] == 12.5
    assert first["overrun"] == 2.5
    assert first["exhausted"] is True

    # Exact replay is idempotent (no double-counting!)
    second = ledger.record_direct_spend(
        milestone_id="MS-0005",
        profile_key="primary",
        spent=12.5,
        total_tokens=250_000,
        completed_requests=14,
        evidence_ref="outputs/ms0005/run.json",
    )
    assert second["already_recorded"] is True
    assert second["spent_total"] == 12.5

    # External provider spend attribution isolates third-party usage without mutating RSI spent
    rec = ledger.reconcile_provider_balance("primary", 40.0, note="Shared team API key")
    assert rec["ratchet_metered_spent"] == 12.5
    assert rec["external_non_ratchet_spend"] == 27.5
    assert ledger.snapshot()["profiles"]["primary"]["spent"] == 12.5


def test_gateway_exec_zero_key_scrubbing_and_large_vcr_post_drain(tmp_path: Path, capsys) -> None:
    target = tmp_path / "app"
    target.mkdir()
    cp = tmp_path / "cp"
    init_control_plane(cp, target, worktree_root=tmp_path / "wt", init_git=False)

    ms_dir = cp / "memory" / "milestones"
    ballots = [
        SealedBallot("examiner-a", "model-alpha-xhigh", "APPROVE_V2_SMOKE", "safe"),
        SealedBallot("examiner-b", "model-beta-xhigh", "APPROVE_V2_SMOKE", "grounded"),
        SealedBallot("critic", "model-gamma-high", "APPROVE_V2_SMOKE", "clean"),
    ]
    vote = tally_admission_vote("minor", "builder-a", ballots, voting_config_path=TEMPLATES_DIR / "validation_voting.yaml")
    ms = start_pre_validation_milestone(
        ms_dir,
        update_tier="minor",
        track="track_b",
        base_sha="aaa1111",
        candidate_diff_sha="bbb2222",
        touched_files=["a.py"],
        root_cause_chain="why1->why2->why3",
        cross_domain_rationale="control + queueing",
        v0_v1_proof="V0 pass",
        vote_tally=vote,
        budget_remaining_pre={"primary": 10.0},
    )

    srv, port = _start_mock_upstream()
    profiles_yaml = cp / "constitution" / "val_profiles.local.yaml"
    profiles_yaml.write_text(
        f"""currency: USD
profiles:
  primary:
    upstream_base_url: "http://127.0.0.1:{port}/v1"
    model: "demo-high"
    api_key: "sk-synthetic-never-exposed-to-child"
    lifetime_hard_cap:
      max_cost: 10.0
    rate_card_per_1m:
      input_uncached: 2.0
      input_cached: 0.2
      output_and_reasoning: 8.0
""",
        encoding="utf-8",
    )
    cassette = cp / "memory" / "runs" / "exec_cassette.jsonl"

    child_code = (
        "import json, os, urllib.request; "
        "assert 'sk-synthetic-never-exposed-to-child' not in json.dumps(dict(os.environ)); "
        "url = os.environ['RATCHET_GW_PRIMARY_BASE_URL'] + '/chat/completions'; "
        "key = os.environ['RATCHET_GW_PRIMARY_API_KEY']; "
        "assert key.startswith('rl-gw-primary-'); "
        "body = json.dumps({'model': 'demo-high', 'messages': [{'role': 'user', 'content': 'hello'}]}).encode(); "
        "req = urllib.request.Request(url, data=body, headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}); "
        "resp = urllib.request.urlopen(req, timeout=10); "
        "assert resp.status == 200; print('CHILD_OK')"
    )

    try:
        res = run_command_through_gateway(
            [sys.executable, "-c", child_code],
            milestone_id=ms["milestone_id"],
            milestones_dir=ms_dir,
            profiles_yaml_path=profiles_yaml,
            ledger_path=cp / "memory" / "val_budget_ledger.json",
            gateway_log_path=cp / "memory" / "val_gateway.jsonl",
            slice_cap=2.0,
            interlock_token=ms["interlock_token"],
            cassette_path=cassette,
        )
        assert res["exit_code"] == 0, res
        assert res["session_requests"] == 1
        assert res["session_spent_by_profile"]["primary"] > 0.0
        assert "CHILD_OK" in "\n".join(res["stdout_tail"])
        assert cassette.is_file()

        # Verify SSOT `rate_card.yaml` cap loader reads scalar `lifetime_cap` for BOTH primary & secondary!
        canonical_caps = load_canonical_profile_caps(cp / "constitution" / "rate_card.yaml")
        assert canonical_caps == {"primary": 25.0, "secondary": 25.0}

        # CLI topup & reconcile-external smoke check (rate_card.yaml seeds primary=25.0 -> topup to 50.0)
        rc_tu = cli_main(
            [
                "--control-plane", str(cp), "gateway", "topup",
                "--profile", "primary", "--new-cap", "50.0", "--note", "CLI topup test",
            ]
        )
        assert rc_tu == 0
        tu_out = json.loads(capsys.readouterr().out)
        assert tu_out["previous_cap"] == 25.0
        assert tu_out["new_cap"] == 50.0
    finally:
        srv.shutdown()
        srv.server_close()

    # Large unmatched POST stress test against VCRReplayServer: must cleanly return 404 (no WinError 10053!)
    large_payload = json.dumps({"messages": [{"role": "user", "content": "x" * (256 * 1024)}]}).encode("utf-8")
    with VCRReplayServer(cassette) as vcr:
        for _ in range(5):
            req = urllib.request.Request(
                f"{vcr.base_url}/chat/completions",
                data=large_payload,
                headers={"Content-Type": "application/json"},
            )
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, timeout=10)
            assert exc.value.code == 404


def test_status_on_exhausted_custom_profile_ledger_preserves_global_freeze(tmp_path: Path, capsys) -> None:
    """Opening an existing custom-profile ledger with profile_caps=None must NOT inject phantom 'primary' or unfreeze."""
    target = tmp_path / "custom_app"
    target.mkdir()
    cp = tmp_path / "custom_cp"
    init_control_plane(cp, target, worktree_root=tmp_path / "wt", init_git=False)

    ledger_path = cp / "memory" / "val_budget_ledger.json"
    ledger = ValBudgetLedger(ledger_path, {"provider_alpha": 2.0, "provider_beta": 2.0}, currency="USD")
    assert ledger.try_reserve("provider_alpha", 2.0, 0.0, 10.0)[0]
    ledger.settle("provider_alpha", 2.0, 2.0, 1000)
    assert ledger.try_reserve("provider_beta", 2.0, 2.0, 10.0)[0]
    ledger.settle("provider_beta", 2.0, 2.0, 1000)
    assert ledger.snapshot()["global_freeze"] is True

    # Re-opening with profile_caps=None (as `ratchet status` does) MUST preserve exact profiles & global_freeze=True!
    reopened = ValBudgetLedger(ledger_path, currency="USD")
    snap = reopened.snapshot()
    assert set(snap["profiles"].keys()) == {"provider_alpha", "provider_beta"}
    assert "primary" not in snap["profiles"]
    assert snap["global_freeze"] is True

    rc = cli_main(["--control-plane", str(cp), "status"])
    assert rc == 0
    st = json.loads(capsys.readouterr().out)
    assert set(st["budget"]["profiles"].keys()) == {"provider_alpha", "provider_beta"}
    assert st["budget"]["global_freeze"] is True
