"""Tests for Loopback Multi-Provider Metering Gateway, Independent Caps, SSE & VCR Replay."""

from __future__ import annotations

import http.server
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from ratchetloop.admission_vote import SealedBallot, tally_admission_vote
from ratchetloop.milestone_ledger import MilestoneInterlockError, start_pre_validation_milestone
from ratchetloop.scaffold import TEMPLATES_DIR
from ratchetloop.val_gateway import (
    FORBIDDEN_400_SUBSTRINGS,
    SAFE_BUDGET_CAPPED_BODY,
    ValBudgetLedger,
    ValidationMeteringGateway,
    detect_sse_midstream_abort,
    extract_usage_from_response_bytes,
)
from ratchetloop.vcr_replay import VCRReplayServer


def _make_active_milestone(tmp_path: Path) -> tuple[Path, dict]:
    ms_dir = tmp_path / "milestones"
    ballots = [
        SealedBallot("examiner-a", "m1", "APPROVE_V2_SMOKE", "ok"),
        SealedBallot("examiner-b", "m2", "APPROVE_V2_SMOKE", "ok"),
        SealedBallot("critic", "m3", "APPROVE_V2_SMOKE", "ok"),
    ]
    vote = tally_admission_vote("minor", "builder-a", ballots, voting_config_path=TEMPLATES_DIR / "validation_voting.yaml")
    rec = start_pre_validation_milestone(
        ms_dir,
        update_tier="minor",
        track="track_b",
        base_sha="aaa1111",
        candidate_diff_sha="bbb2222",
        touched_files=["a.py"],
        root_cause_chain="why1->why2->why3",
        cross_domain_rationale="info theory + control theory",
        v0_v1_proof="all green",
        vote_tally=vote,
        budget_remaining_pre={"primary": 1.0, "secondary": 1.0},
    )
    return ms_dir, rec


def _start_mock_server() -> tuple[http.server.ThreadingHTTPServer, int]:
    class _H(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            n = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(n)
            doc = json.loads(raw.decode("utf-8"))
            if doc.get("stream"):
                chunks = [
                    b'data: {"choices":[{"delta":{"content":"hel"}}]}\n\n',
                    b'data: {"choices":[{"delta":{"content":"lo"}}],"usage":{"prompt_tokens":1000,"prompt_cache_hit_tokens":500,"completion_tokens":100}}\n\n',
                    b"data: [DONE]\n\n",
                ]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for c in chunks:
                    self.wfile.write(c)
                    self.wfile.flush()
                return
            body = json.dumps(
                {
                    "id": "cmpl-1",
                    "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                    "usage": {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 500, "completion_tokens": 250},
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


def test_independent_budget_caps_no_cross_subsidy(tmp_path: Path) -> None:
    ledger = ValBudgetLedger(tmp_path / "budget.json", {"primary": 1.0, "secondary": 5.0}, currency="USD")
    ok, _ = ledger.try_reserve("primary", 0.8, 0.0, 10.0)
    assert ok
    ledger.settle("primary", 0.8, 0.8, 1000)

    # Primary only has 0.20 remaining; secondary's 5.00 CANNOT subsidize primary!
    ok2, reason = ledger.try_reserve("primary", 0.5, 0.8, 10.0)
    assert not ok2
    assert "primary_lifetime_cap_reached" in reason
    snap = ledger.snapshot()
    assert snap["profiles"]["primary"]["exhausted"] is True
    assert snap["profiles"]["secondary"]["exhausted"] is False
    assert snap["global_freeze"] is False


def test_gateway_interlock_sse_budget_and_vcr_roundtrip(tmp_path: Path) -> None:
    ms_dir, ms = _make_active_milestone(tmp_path)
    srv, port = _start_mock_server()
    profiles_yaml = tmp_path / "val_profiles.local.yaml"
    profiles_yaml.write_text(
        f"""currency: USD
profiles:
  primary:
    upstream_base_url: "http://127.0.0.1:{port}/v1"
    model: "model-p1"
    api_key: "sk-synthetic-upstream-staying-in-gateway"
    lifetime_hard_cap:
      max_cost: 5.0
    rate_card_per_1m:
      input_uncached: 2.0
      input_cached: 0.2
      output_and_reasoning: 8.0
""",
        encoding="utf-8",
    )
    cassette = tmp_path / "cassette.jsonl"

    # Missing milestone refuses to boot
    with pytest.raises(MilestoneInterlockError):
        ValidationMeteringGateway(
            milestone_id="MS-9999",
            milestones_dir=ms_dir,
            profiles_yaml_path=profiles_yaml,
            ledger_path=tmp_path / "b.json",
            gateway_log_path=tmp_path / "g.jsonl",
        )

    try:
        with ValidationMeteringGateway(
            milestone_id=ms["milestone_id"],
            milestones_dir=ms_dir,
            profiles_yaml_path=profiles_yaml,
            ledger_path=tmp_path / "budget.json",
            gateway_log_path=tmp_path / "gw.jsonl",
            slice_cap=2.0,
            slice_max_requests=2,
            cassette_path=cassette,
            interlock_token=ms["interlock_token"],
        ) as gw:
            # Child env contains ZERO real API keys
            child_env = gw.build_child_env({"APP_API_KEY": "{primary.api_key}", "APP_URL": "{primary.base_url}"})
            assert "sk-synthetic-upstream-staying-in-gateway" not in json.dumps(child_env)
            assert child_env["APP_API_KEY"].startswith("rl-gw-primary-")

            url, nonce = gw.profile_endpoint("primary")

            # Bad nonce -> 401
            bad_req = urllib.request.Request(
                f"{url}/chat/completions",
                data=b'{"messages":[{"role":"user","content":"hi"}]}',
                headers={"Authorization": "Bearer wrong", "Content-Type": "application/json"},
            )
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(bad_req, timeout=5)
            assert exc.value.code == 401

            # 1st call: JSON
            req1_body = json.dumps({"model": "model-p1", "messages": [{"role": "user", "content": "ping1"}]}).encode("utf-8")
            with urllib.request.urlopen(
                urllib.request.Request(f"{url}/chat/completions", data=req1_body, headers={"Authorization": f"Bearer {nonce}", "Content-Type": "application/json"}),
                timeout=5,
            ) as resp:
                assert resp.status == 200

            # 2nd call: SSE stream
            req2_body = json.dumps({"model": "model-p1", "stream": True, "messages": [{"role": "user", "content": "ping2"}]}).encode("utf-8")
            with urllib.request.urlopen(
                urllib.request.Request(f"{url}/chat/completions", data=req2_body, headers={"Authorization": f"Bearer {nonce}", "Content-Type": "application/json"}),
                timeout=5,
            ) as resp:
                assert resp.status == 200
                sse_data = resp.read()
                assert b"[DONE]" in sse_data

            # 3rd call hits slice_max_requests=2 -> safe zero-retry HTTP 400!
            with pytest.raises(urllib.error.HTTPError) as exc3:
                urllib.request.urlopen(
                    urllib.request.Request(f"{url}/chat/completions", data=req1_body, headers={"Authorization": f"Bearer {nonce}", "Content-Type": "application/json"}),
                    timeout=5,
                )
            assert exc3.value.code == 400
            err_body = exc3.value.read()
            assert err_body == SAFE_BUDGET_CAPPED_BODY
            for forbidden in FORBIDDEN_400_SUBSTRINGS:
                assert forbidden not in err_body.decode("utf-8").lower()
    finally:
        srv.shutdown()
        srv.server_close()

    # Replay captured cassette offline at 0 cost!
    with VCRReplayServer(cassette) as vcr:
        with urllib.request.urlopen(
            urllib.request.Request(f"{vcr.base_url}/chat/completions", data=req1_body, headers={"Content-Type": "application/json"}),
            timeout=5,
        ) as resp:
            assert resp.status == 200
            assert json.loads(resp.read())["id"] == "cmpl-1"

        # Unmatched request MUST fail closed with 404 (never fabricate)
        with pytest.raises(urllib.error.HTTPError) as miss_exc:
            urllib.request.urlopen(
                urllib.request.Request(
                    f"{vcr.base_url}/chat/completions",
                    data=b'{"messages":[{"role":"user","content":"never recorded"}]}',
                    headers={"Content-Type": "application/json"},
                ),
                timeout=5,
            )
        assert miss_exc.value.code == 404
        tel = vcr.telemetry()
        assert tel["matched_calls"] == 1
        assert tel["miss_count"] == 1
        assert tel["external_cost"] == 0.0


def test_sse_midstream_abort_detection() -> None:
    truncated = b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
    aborted, reason = detect_sse_midstream_abort("text/event-stream", truncated, None)
    assert aborted is True
    assert "truncated" in reason

    clean = b'data: {"usage":{"prompt_tokens":10,"completion_tokens":5}}\n\ndata: [DONE]\n\n'
    usage = extract_usage_from_response_bytes(clean)
    assert usage is not None and usage["total_tokens"] == 15
    aborted2, _ = detect_sse_midstream_abort("text/event-stream", clean, usage)
    assert aborted2 is False
