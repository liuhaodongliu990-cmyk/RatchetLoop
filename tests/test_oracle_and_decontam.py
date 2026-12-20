"""Tests for Double-Blind Calibrated Oracle, Consensus Statistics & Decontamination Firewall."""

from __future__ import annotations

import pytest

from ratchetloop.decontamination import (
    DecontaminationFirewall,
    DecontaminationViolationError,
    deduplicate_by_archetype,
)
from ratchetloop.oracle import (
    BlindEvidenceSanitizer,
    ExaminerVerdict,
    SanitizationError,
    adjudicate_pair,
    bootstrap_kappa_ci,
    certify_oracle_calibration,
    cohens_kappa,
    evaluate_batch_consensus,
    gwets_ac1,
)


def test_blind_sanitizer_strips_anchoring_traps_and_pii() -> None:
    san = BlindEvidenceSanitizer(forbidden_substrings=["secret_hospital"])
    raw = {
        "case_id": "HOLDOUT_CASE_01",
        "username": "alice",
        "system_verdict": "PASS",
        "confidence": 0.99,
        "frames": [{"ref": "f1", "ts": 12.5, "score_ledger": {"total": 100}}],
        "transcript": [{"id": 1, "text": "confirmed step"}],
    }
    pkt, bmap = san.create_blind_packet(raw)
    assert pkt["blind_id"].startswith("blind_")
    assert len(pkt["packet_sha256"]) == 64
    assert bmap["origin_case_id"] == "HOLDOUT_CASE_01"
    ev = pkt["evidence"]
    assert "case_id" not in ev
    assert "system_verdict" not in ev
    assert "username" not in ev
    assert "score_ledger" not in ev["frames"][0]
    assert ev["frames"][0]["ref"] == "f1"

    with pytest.raises(SanitizationError):
        san.create_blind_packet({"note": "recorded at secret_hospital ward"})


def test_consensus_kappa_gwet_right_verdict_wrong_evidence_and_cert() -> None:
    san = BlindEvidenceSanitizer()
    packets = {}
    va_list = []
    vb_list = []
    # Build 20-item balanced calibration set with 100% agreement
    labels = ["PASS"] * 8 + ["FAIL"] * 6 + ["UNOBSERVABLE"] * 3 + ["REDLINE"] * 3
    for i, lbl in enumerate(labels):
        pkt, _ = san.create_blind_packet({"case_id": f"c{i}", "frames": [f"f{i}"]}, blind_id=f"blind_{i:02d}")
        packets[pkt["blind_id"]] = pkt
        sub = "occluded" if lbl == "UNOBSERVABLE" else None
        rb = "safety_breach" if lbl == "REDLINE" else None
        va_list.append(
            ExaminerVerdict(pkt["blind_id"], pkt["packet_sha256"], "examiner-a", f"crit_{i}", lbl, "observed fact", [f"f{i}"], (10.0, 12.0), sub, rb)
        )
        vb_list.append(
            ExaminerVerdict(pkt["blind_id"], pkt["packet_sha256"], "examiner-b", f"crit_{i}", lbl, "observed fact", [f"f{i}"], (10.5, 12.5), sub, rb)
        )

    report = evaluate_batch_consensus(packets, va_list, vb_list, n_boot=200)
    assert report["exact_agreement"] == 1.0
    assert report["cohens_kappa"] == 1.0
    assert report["gwets_ac1"] == 1.0
    assert report["circuit_breaker_tripped"] is False

    cert = certify_oracle_calibration(report, trap_recall=1.0, clean_control_redline_fp_rate=0.0)
    assert cert["certified"] is True
    assert len(cert["certificate_sha256"]) == 64

    # High-prevalence paradox: Gwet's AC1 stays high even when 19/20 items are PASS
    skew_a = ["PASS"] * 19 + ["FAIL"]
    skew_b = ["PASS"] * 18 + ["FAIL", "FAIL"]
    assert gwets_ac1(skew_a, skew_b) > cohens_kappa(skew_a, skew_b)
    ci_lo, ci_hi = bootstrap_kappa_ci(labels, labels, n_boot=100)
    assert ci_lo == 1.0 and ci_hi == 1.0

    # Right-verdict-wrong-evidence guard: same verdict PASS but disjoint anchors -> Tier-2 DEP!
    pkt0 = packets["blind_00"]
    v1 = ExaminerVerdict("blind_00", pkt0["packet_sha256"], "a", "crit_0", "PASS", "seen at 10s", ["f_early"], (10.0, 12.0))
    v2 = ExaminerVerdict("blind_00", pkt0["packet_sha256"], "b", "crit_0", "PASS", "seen at 90s", ["f_late"], (90.0, 92.0))
    adj = adjudicate_pair(pkt0, v1, v2)
    assert adj.disposition == "ESCALATED_TO_ARBITER"
    assert adj.dep is not None and adj.dep.tier == "TIER_2_EVIDENCE_MISMATCH"


def test_decontamination_firewall_and_short_digit_float_safety() -> None:
    fw = DecontaminationFirewall(
        holdout_case_ids=["HOLDOUT_09", "0004"],
        holdout_blind_ids=["blind_deadbeef"],
        holdout_artifact_sha256s=["a" * 64],
        holdout_span_vectors=[[(12.0, 18.5), (40.0, 52.0)]],
        reference_substrings=["secret oracle ground truth phrase"],
    )

    # Clean fixture containing float 0.0004 MUST NOT false-trigger on short-digit holdout ID '0004'!
    clean_fx = {
        "case_id": "synth_case_01",
        "tolerance": 0.0004,
        "spans": [{"start_sec": 100.0, "end_sec": 105.0}],
    }
    assert fw.check_payload_clean(clean_fx).clean is True

    # Leaking holdout case_id, span collision, and reference substring MUST fail closed!
    dirty_fx = {
        "case_id": "HOLDOUT_09",
        "spans": [{"start_sec": 12.05, "end_sec": 18.48}],
        "note": "matches secret oracle ground truth phrase",
    }
    res = fw.check_payload_clean(dirty_fx)
    assert res.clean is False
    assert len(res.violations) >= 3
    with pytest.raises(DecontaminationViolationError):
        fw.check_payload_clean(dirty_fx, raise_on_violation=True)

    # Archetype deduplication
    fx_list = [
        {"case_id": "s1", "archetype_id": "retry_storm"},
        {"case_id": "s2", "archetype_id": "retry_storm"},
        {"case_id": "s3", "archetype_id": "retry_storm"},
        {"case_id": "s4", "archetype_id": "clock_skew"},
    ]
    deduped = deduplicate_by_archetype(fx_list, max_per_archetype=2)
    assert [x["case_id"] for x in deduped] == ["s1", "s2", "s4"]
