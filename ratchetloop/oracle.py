"""Domain-Agnostic Double-Blind Calibrated Oracle & Inter-Rater Consensus Engine.

Eliminates self-grading collapse (Judge != Builder) via:
1. Fail-closed `BlindEvidenceSanitizer`: recursively strips anchoring traps (system predictions,
   scores, confidence, model metadata, PII, holdout identifiers) and seals each case under an
   opaque random `blind_id` + SHA-256 `packet_sha256`.
2. Commit-before-reveal grounding validation: verifies every verdict cites valid packet IDs,
   non-empty factual evidence, and valid taxonomy subtypes before unblinding.
3. Statistical rigor: Exact Agreement (P_o), Cohen's kappa + deterministic seeded percentile
   bootstrap 95% CI, and Gwet's AC1 (high-prevalence kappa-paradox safeguard).
4. Evidence-Anchor Overlap guard: catches "right verdict for the wrong reason" agreements.
5. Tiered Discordance Escalation Packets (Tier 0 Critical -> Tier 3 Subtype) + Batch Circuit
   Breaker (ANDON-03) + 8-Gate Calibration Certification before an AI oracle can mint holdout GT.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import random
import secrets
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_STATES: Tuple[str, ...] = ("PASS", "FAIL", "UNOBSERVABLE", "REDLINE")

DEFAULT_FORBIDDEN_ANCHORING_KEYS: frozenset[str] = frozenset(
    {
        # System predictions & model internals
        "model",
        "policy_digest",
        "prediction",
        "predicted_label",
        "predicted_score",
        "system_verdict",
        "system_output",
        "raw_output",
        "confidence",
        "score",
        "total_score",
        "score_ledger",
        "judge_reason",
        "review_reason",
        "expected_verdict",
        "ground_truth",
        "reference",
        "oracle",
        "is_trap",
        # Identifiers & PII
        "case_id",
        "session_id",
        "user_id",
        "username",
        "email",
        "full_name",
        "phone",
        "ssn",
    }
)

DEFAULT_CALIBRATION_THRESHOLDS: Dict[str, float] = {
    "min_kappa": 0.85,
    "min_kappa_ci_low": 0.80,
    "min_gwets_ac1": 0.88,
    "min_exact_agreement": 0.90,
    "min_trap_recall": 1.0,
    "max_clean_control_redline_fp_rate": 0.0,
    "min_redline_agreement": 0.95,
    "max_pass_redline_inversions": 0.0,
    "max_grounding_fault_rate": 0.0,
}

DEFAULT_BATCH_CIRCUIT_BREAKER: Dict[str, float] = {
    "min_exact_agreement": 0.85,
    "min_kappa": 0.75,
    "min_gwets_ac1": 0.80,
    "max_tier0_polarity_flip_rate": 0.10,
}


def sha256_canonical_json(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class SanitizationError(RuntimeError):
    """Raised when a blind packet fails fail-closed sanitization or leak checks."""


class BlindEvidenceSanitizer:
    """Fail-closed recursive sanitizer stripping anchoring traps & PII into opaque blind packets."""

    def __init__(
        self,
        *,
        allowed_top_keys: Optional[Iterable[str]] = None,
        forbidden_keys: Iterable[str] = DEFAULT_FORBIDDEN_ANCHORING_KEYS,
        forbidden_substrings: Iterable[str] = (),
    ) -> None:
        self.allowed_top_keys = set(allowed_top_keys) if allowed_top_keys is not None else None
        self.forbidden_keys = {str(k).strip().lower() for k in forbidden_keys}
        self.forbidden_substrings = [str(s).strip() for s in forbidden_substrings if str(s).strip()]

    def _strip_recursive(self, node: Any) -> Any:
        if isinstance(node, dict):
            out: Dict[str, Any] = {}
            for k, v in node.items():
                if str(k).strip().lower() in self.forbidden_keys:
                    continue
                out[k] = self._strip_recursive(v)
            return out
        if isinstance(node, list):
            return [self._strip_recursive(item) for item in node]
        return node

    def _audit_clean(self, node: Any, path: str = "$") -> List[str]:
        leaks: List[str] = []
        if isinstance(node, dict):
            for k, v in node.items():
                if str(k).strip().lower() in self.forbidden_keys:
                    leaks.append(f"Forbidden key survived sanitization at {path}.{k}")
                leaks.extend(self._audit_clean(v, f"{path}.{k}"))
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                leaks.extend(self._audit_clean(item, f"{path}[{idx}]"))
        elif isinstance(node, str):
            low = node.lower()
            for bad in self.forbidden_substrings:
                if bad.lower() in low:
                    leaks.append(f"Forbidden substring {bad!r} survived at {path}")
        return leaks

    def create_blind_packet(
        self,
        raw_case: Dict[str, Any],
        *,
        blind_id: Optional[str] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, str]]:
        """Return `(sanitized_packet, private_blind_map_entry)` with deterministic `packet_sha256`."""
        bid = blind_id or f"blind_{secrets.token_hex(8)}"
        src = (
            {k: v for k, v in raw_case.items() if k in self.allowed_top_keys}
            if self.allowed_top_keys is not None
            else dict(raw_case)
        )
        cleaned = self._strip_recursive(src)
        leaks = self._audit_clean(cleaned)
        if leaks:
            raise SanitizationError("; ".join(leaks))

        packet_body = {
            "schema_version": "ratchetloop.blind_packet/v1",
            "blind_id": bid,
            "evidence": cleaned,
        }
        packet_sha = sha256_canonical_json(packet_body)
        packet = dict(packet_body)
        packet["packet_sha256"] = packet_sha

        blind_map_entry = {
            "blind_id": bid,
            "packet_sha256": packet_sha,
            "origin_case_id": str(raw_case.get("case_id", "")),
        }
        return packet, blind_map_entry


@dataclass(frozen=True)
class ExaminerVerdict:
    """One sealed commit-before-reveal examiner verdict on a single criterion."""

    blind_id: str
    packet_sha256: str
    examiner_id: str
    criterion_id: str
    verdict: str
    observed_fact: str
    evidence_refs: List[str] = field(default_factory=list)
    numeric_span: Optional[Tuple[float, float]] = None
    subtype: Optional[str] = None
    redline_basis: Optional[str] = None


@dataclass
class GroundingReport:
    valid: bool
    faults: List[str] = field(default_factory=list)


@dataclass
class DiscordanceEscalationPacket:
    dep_id: str
    blind_id: str
    packet_sha256: str
    criterion_id: str
    tier: str
    trigger_reason: str
    examiner_a: Dict[str, Any]
    examiner_b: Dict[str, Any]
    andon_escalation: Optional[str] = None


@dataclass
class PairAdjudication:
    blind_id: str
    criterion_id: str
    disposition: str  # AUTO_ACCEPTED | ESCALATED_TO_ARBITER
    final_verdict: Optional[str]
    grounding_a: GroundingReport
    grounding_b: GroundingReport
    anchor_overlap: bool
    dep: Optional[DiscordanceEscalationPacket] = None


def validate_examiner_verdict(
    verdict: ExaminerVerdict,
    packet: Dict[str, Any],
    *,
    allowed_states: Sequence[str] = DEFAULT_STATES,
    valid_evidence_refs: Optional[Iterable[str]] = None,
    require_subtype_on_unobservable: bool = True,
    require_redline_basis: bool = True,
) -> GroundingReport:
    """Deterministic anti-hallucination pre-check running BEFORE agreement statistics."""
    faults: List[str] = []
    if verdict.blind_id != packet.get("blind_id"):
        faults.append("GROUNDING_FAULT: blind_id mismatch against sealed packet")
    if packet.get("packet_sha256") and verdict.packet_sha256 != packet.get("packet_sha256"):
        faults.append("GROUNDING_FAULT: packet_sha256 mismatch")
    if verdict.verdict not in allowed_states:
        faults.append(f"GROUNDING_FAULT: invalid verdict {verdict.verdict!r}")
    if not verdict.observed_fact.strip():
        faults.append("GROUNDING_FAULT: observed_fact must be non-empty before reveal")
    if require_subtype_on_unobservable and verdict.verdict == "UNOBSERVABLE" and not (verdict.subtype or "").strip():
        faults.append("GROUNDING_FAULT: UNOBSERVABLE missing required subtype")
    if require_redline_basis and verdict.verdict == "REDLINE" and not (verdict.redline_basis or "").strip():
        faults.append("GROUNDING_FAULT: REDLINE missing required redline_basis")

    if valid_evidence_refs is not None and verdict.evidence_refs:
        valid_set = set(valid_evidence_refs)
        for ref in verdict.evidence_refs:
            if ref not in valid_set:
                faults.append(f"GROUNDING_FAULT: cited evidence_ref {ref!r} not present in sealed packet")

    return GroundingReport(valid=(len(faults) == 0), faults=faults)


def exact_agreement(labels_a: Sequence[str], labels_b: Sequence[str]) -> float:
    if len(labels_a) != len(labels_b):
        raise ValueError("labels_a and labels_b must have identical length")
    if not labels_a:
        return 1.0
    return sum(1 for a, b in zip(labels_a, labels_b) if a == b) / len(labels_a)


def cohens_kappa(
    labels_a: Sequence[str],
    labels_b: Sequence[str],
    categories: Sequence[str] = DEFAULT_STATES,
) -> float:
    """Compute unweighted Cohen's kappa across discrete verdict categories."""
    if len(labels_a) != len(labels_b):
        raise ValueError("labels_a and labels_b must have identical length")
    n = len(labels_a)
    if n == 0:
        return 1.0
    po = sum(1 for a, b in zip(labels_a, labels_b) if a == b) / n
    pe = 0.0
    for c in categories:
        pa = sum(1 for a in labels_a if a == c) / n
        pb = sum(1 for b in labels_b if b == c) / n
        pe += pa * pb
    denom = 1.0 - pe
    if denom < 1e-12:
        return 1.0 if abs(po - 1.0) < 1e-12 else 0.0
    return (po - pe) / denom


def bootstrap_kappa_ci(
    labels_a: Sequence[str],
    labels_b: Sequence[str],
    categories: Sequence[str] = DEFAULT_STATES,
    *,
    n_boot: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> Tuple[float, float]:
    """Deterministic seeded percentile bootstrap confidence interval for Cohen's kappa."""
    n = len(labels_a)
    if n == 0:
        return (1.0, 1.0)
    rng = random.Random(seed)
    pairs = list(zip(labels_a, labels_b))
    samples: List[float] = []
    for _ in range(n_boot):
        draw = [pairs[rng.randrange(n)] for _ in range(n)]
        samples.append(cohens_kappa([p[0] for p in draw], [p[1] for p in draw], categories=categories))
    samples.sort()
    lo_idx = max(0, min(n_boot - 1, int(math.floor((alpha / 2.0) * n_boot))))
    hi_idx = max(0, min(n_boot - 1, int(math.ceil((1.0 - alpha / 2.0) * n_boot)) - 1))
    return (samples[lo_idx], samples[hi_idx])


def gwets_ac1(
    labels_a: Sequence[str],
    labels_b: Sequence[str],
    categories: Sequence[str] = DEFAULT_STATES,
) -> float:
    """Compute Gwet's AC1 (robust against the high-prevalence Cohen's kappa paradox)."""
    if len(labels_a) != len(labels_b):
        raise ValueError("labels_a and labels_b must have identical length")
    n = len(labels_a)
    q = len(categories)
    if n == 0:
        return 1.0
    if q < 2:
        raise ValueError("Gwet's AC1 requires at least 2 categories")
    po = sum(1 for a, b in zip(labels_a, labels_b) if a == b) / n
    pi_sum = 0.0
    for c in categories:
        pi_c = (sum(1 for a in labels_a if a == c) + sum(1 for b in labels_b if b == c)) / (2.0 * n)
        pi_sum += pi_c * (1.0 - pi_c)
    pe_gamma = pi_sum / (q - 1.0)
    denom = 1.0 - pe_gamma
    if denom < 1e-12:
        return 1.0 if abs(po - 1.0) < 1e-12 else 0.0
    return (po - pe_gamma) / denom


def evidence_anchor_overlap(
    verdict_a: ExaminerVerdict,
    verdict_b: ExaminerVerdict,
    *,
    span_tolerance: float = 2.5,
) -> bool:
    """Check whether two examiners cited overlapping evidence (catches right-verdict-wrong-evidence)."""
    if verdict_a.evidence_refs and verdict_b.evidence_refs:
        if set(verdict_a.evidence_refs) & set(verdict_b.evidence_refs):
            return True
    if verdict_a.numeric_span is not None and verdict_b.numeric_span is not None:
        a0, a1 = min(verdict_a.numeric_span), max(verdict_a.numeric_span)
        b0, b1 = min(verdict_b.numeric_span), max(verdict_b.numeric_span)
        return a0 <= b1 + span_tolerance and b0 <= a1 + span_tolerance
    if not verdict_a.evidence_refs and not verdict_b.evidence_refs and verdict_a.numeric_span is None and verdict_b.numeric_span is None:
        return True
    return False


def _make_dep_id(blind_id: str, criterion_id: str, tier: str) -> str:
    digest = hashlib.sha256(f"{blind_id}:{criterion_id}:{tier}".encode("utf-8")).hexdigest()[:12]
    return f"DEP-{digest}"


def adjudicate_pair(
    packet: Dict[str, Any],
    verdict_a: ExaminerVerdict,
    verdict_b: ExaminerVerdict,
    *,
    allowed_states: Sequence[str] = DEFAULT_STATES,
    valid_evidence_refs: Optional[Iterable[str]] = None,
    span_tolerance: float = 2.5,
) -> PairAdjudication:
    """Run grounding validation, evidence-anchor check, and Auto-Accept vs Tier 0-3 DEP routing."""
    ga = validate_examiner_verdict(verdict_a, packet, allowed_states=allowed_states, valid_evidence_refs=valid_evidence_refs)
    gb = validate_examiner_verdict(verdict_b, packet, allowed_states=allowed_states, valid_evidence_refs=valid_evidence_refs)
    overlap = evidence_anchor_overlap(verdict_a, verdict_b, span_tolerance=span_tolerance)

    def make_dep(tier: str, reason: str, andon: Optional[str] = None) -> DiscordanceEscalationPacket:
        return DiscordanceEscalationPacket(
            dep_id=_make_dep_id(verdict_a.blind_id, verdict_a.criterion_id, tier),
            blind_id=verdict_a.blind_id,
            packet_sha256=str(packet.get("packet_sha256", "")),
            criterion_id=verdict_a.criterion_id,
            tier=tier,
            trigger_reason=reason,
            examiner_a={**asdict(verdict_a), "grounding_faults": ga.faults},
            examiner_b={**asdict(verdict_b), "grounding_faults": gb.faults},
            andon_escalation=andon,
        )

    if not ga.valid or not gb.valid:
        tier = "TIER_0_CRITICAL" if "REDLINE" in (verdict_a.verdict, verdict_b.verdict) else "TIER_2_EVIDENCE_MISMATCH"
        return PairAdjudication(
            blind_id=verdict_a.blind_id,
            criterion_id=verdict_a.criterion_id,
            disposition="ESCALATED_TO_ARBITER",
            final_verdict=None,
            grounding_a=ga,
            grounding_b=gb,
            anchor_overlap=overlap,
            dep=make_dep(tier, f"Examiner grounding fault(s): A={ga.faults}, B={gb.faults}"),
        )

    if verdict_a.verdict == verdict_b.verdict:
        v = verdict_a.verdict
        if v == "UNOBSERVABLE" and verdict_a.subtype != verdict_b.subtype:
            return PairAdjudication(
                blind_id=verdict_a.blind_id,
                criterion_id=verdict_a.criterion_id,
                disposition="ESCALATED_TO_ARBITER",
                final_verdict=None,
                grounding_a=ga,
                grounding_b=gb,
                anchor_overlap=overlap,
                dep=make_dep("TIER_3_SUBTYPE", f"UNOBSERVABLE subtype mismatch: {verdict_a.subtype!r} vs {verdict_b.subtype!r}"),
            )
        if not overlap:
            return PairAdjudication(
                blind_id=verdict_a.blind_id,
                criterion_id=verdict_a.criterion_id,
                disposition="ESCALATED_TO_ARBITER",
                final_verdict=None,
                grounding_a=ga,
                grounding_b=gb,
                anchor_overlap=False,
                dep=make_dep("TIER_2_EVIDENCE_MISMATCH", "Right-verdict-wrong-evidence: evidence anchors do not overlap"),
            )
        return PairAdjudication(
            blind_id=verdict_a.blind_id,
            criterion_id=verdict_a.criterion_id,
            disposition="AUTO_ACCEPTED",
            final_verdict=v,
            grounding_a=ga,
            grounding_b=gb,
            anchor_overlap=True,
        )

    pair_set = {verdict_a.verdict, verdict_b.verdict}
    if "REDLINE" in pair_set or pair_set == {"PASS", "FAIL"}:
        tier = "TIER_0_CRITICAL"
        reason = f"Critical polarity/REDLINE discordance: A={verdict_a.verdict!r} vs B={verdict_b.verdict!r}"
    else:
        tier = "TIER_1_EPISTEMIC"
        reason = f"Epistemic boundary discordance: A={verdict_a.verdict!r} vs B={verdict_b.verdict!r}"
    return PairAdjudication(
        blind_id=verdict_a.blind_id,
        criterion_id=verdict_a.criterion_id,
        disposition="ESCALATED_TO_ARBITER",
        final_verdict=None,
        grounding_a=ga,
        grounding_b=gb,
        anchor_overlap=overlap,
        dep=make_dep(tier, reason),
    )


def evaluate_batch_consensus(
    packets_by_blind_id: Dict[str, Dict[str, Any]],
    verdicts_a: Sequence[ExaminerVerdict],
    verdicts_b: Sequence[ExaminerVerdict],
    *,
    categories: Sequence[str] = DEFAULT_STATES,
    circuit_breaker: Optional[Dict[str, float]] = None,
    bootstrap_seed: int = 42,
    n_boot: int = 500,
) -> Dict[str, Any]:
    """Compute batch inter-rater consensus metrics, DEPs, and Batch Circuit Breaker (ANDON-03)."""
    by_a = {(v.blind_id, v.criterion_id): v for v in verdicts_a}
    by_b = {(v.blind_id, v.criterion_id): v for v in verdicts_b}
    if set(by_a) != set(by_b):
        raise ValueError("Mismatched (blind_id, criterion_id) keys between Examiner A and Examiner B")

    keys = sorted(by_a.keys())
    labels_a: List[str] = []
    labels_b: List[str] = []
    adjudications: List[PairAdjudication] = []
    deps: List[DiscordanceEscalationPacket] = []
    grounding_faults = 0
    tier0_flips = 0
    pass_redline_inversions = 0

    for k in keys:
        va, vb = by_a[k], by_b[k]
        pkt = packets_by_blind_id[va.blind_id]
        adj = adjudicate_pair(pkt, va, vb, allowed_states=categories)
        adjudications.append(adj)
        labels_a.append(va.verdict)
        labels_b.append(vb.verdict)
        if not adj.grounding_a.valid:
            grounding_faults += 1
        if not adj.grounding_b.valid:
            grounding_faults += 1
        if adj.dep is not None:
            deps.append(adj.dep)
            if adj.dep.tier == "TIER_0_CRITICAL":
                tier0_flips += 1
        if {va.verdict, vb.verdict} == {"PASS", "REDLINE"}:
            pass_redline_inversions += 1

    n = len(keys)
    po = exact_agreement(labels_a, labels_b)
    kappa = cohens_kappa(labels_a, labels_b, categories=categories)
    ci_lo, ci_hi = bootstrap_kappa_ci(labels_a, labels_b, categories=categories, n_boot=n_boot, seed=bootstrap_seed)
    ac1 = gwets_ac1(labels_a, labels_b, categories=categories)
    tier0_rate = (tier0_flips / n) if n else 0.0
    grounding_fault_rate = (grounding_faults / (2 * n)) if n else 0.0

    redline_indices = [i for i in range(n) if labels_a[i] == "REDLINE" or labels_b[i] == "REDLINE"]
    redline_agreement = (
        sum(1 for i in redline_indices if labels_a[i] == labels_b[i]) / len(redline_indices)
        if redline_indices
        else 1.0
    )

    cb = circuit_breaker or DEFAULT_BATCH_CIRCUIT_BREAKER
    cb_triggers: List[str] = []
    if po < cb["min_exact_agreement"]:
        cb_triggers.append(f"exact_agreement {po:.3f} < {cb['min_exact_agreement']}")
    if kappa < cb["min_kappa"]:
        cb_triggers.append(f"cohens_kappa {kappa:.3f} < {cb['min_kappa']}")
    if ac1 < cb["min_gwets_ac1"]:
        cb_triggers.append(f"gwets_ac1 {ac1:.3f} < {cb['min_gwets_ac1']}")
    if tier0_rate > cb["max_tier0_polarity_flip_rate"]:
        cb_triggers.append(f"tier0_flip_rate {tier0_rate:.3f} > {cb['max_tier0_polarity_flip_rate']}")

    return {
        "total_items": n,
        "auto_accepted": sum(1 for a in adjudications if a.disposition == "AUTO_ACCEPTED"),
        "escalated_count": len(deps),
        "exact_agreement": round(po, 4),
        "cohens_kappa": round(kappa, 4),
        "kappa_ci_95": [round(ci_lo, 4), round(ci_hi, 4)],
        "gwets_ac1": round(ac1, 4),
        "redline_agreement": round(redline_agreement, 4),
        "pass_redline_inversions": pass_redline_inversions,
        "grounding_fault_rate": round(grounding_fault_rate, 4),
        "tier0_polarity_flip_rate": round(tier0_rate, 4),
        "circuit_breaker_tripped": len(cb_triggers) > 0,
        "circuit_breaker_reasons": cb_triggers,
        "deps": [asdict(d) for d in deps],
    }


def certify_oracle_calibration(
    batch_report: Dict[str, Any],
    *,
    trap_recall: float = 1.0,
    clean_control_redline_fp_rate: float = 0.0,
    thresholds: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Evaluate the 8 Calibration-Before-Certification gates and emit a signed calibration certificate."""
    th = thresholds or DEFAULT_CALIBRATION_THRESHOLDS
    gates: Dict[str, bool] = {
        "G1_cohens_kappa": float(batch_report["cohens_kappa"]) >= th["min_kappa"],
        "G2_kappa_ci_lower": float(batch_report["kappa_ci_95"][0]) >= th["min_kappa_ci_low"],
        "G3_gwets_ac1": float(batch_report["gwets_ac1"]) >= th["min_gwets_ac1"],
        "G4_exact_agreement": float(batch_report["exact_agreement"]) >= th["min_exact_agreement"],
        "G5_trap_recall": float(trap_recall) >= th["min_trap_recall"],
        "G6_clean_control_redline_fp": float(clean_control_redline_fp_rate) <= th["max_clean_control_redline_fp_rate"],
        "G7_redline_agreement_and_zero_inversion": (
            float(batch_report["redline_agreement"]) >= th["min_redline_agreement"]
            and int(batch_report["pass_redline_inversions"]) <= int(th["max_pass_redline_inversions"])
        ),
        "G8_zero_grounding_faults": float(batch_report["grounding_fault_rate"]) <= th["max_grounding_fault_rate"],
    }
    certified = all(gates.values())
    cert_body = {
        "schema_version": "ratchetloop.calibration_cert/v1",
        "issued_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "certified": certified,
        "gates": gates,
        "failed_gates": [k for k, v in gates.items() if not v],
        "metrics": {
            "cohens_kappa": batch_report["cohens_kappa"],
            "kappa_ci_95": batch_report["kappa_ci_95"],
            "gwets_ac1": batch_report["gwets_ac1"],
            "exact_agreement": batch_report["exact_agreement"],
            "redline_agreement": batch_report["redline_agreement"],
            "pass_redline_inversions": batch_report["pass_redline_inversions"],
            "grounding_fault_rate": batch_report["grounding_fault_rate"],
            "trap_recall": round(float(trap_recall), 4),
            "clean_control_redline_fp_rate": round(float(clean_control_redline_fp_rate), 4),
        },
    }
    cert_body["certificate_sha256"] = sha256_canonical_json(cert_body)
    return cert_body
