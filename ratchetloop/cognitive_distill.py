"""Dual-Examiner Arbitration, Cognitive-to-Code Distillation & Per-Stage Architect Review Gate.

Provides domain-agnostic deterministic validators for three high-leverage CR-RSI v2 workflows:
1. `DualExaminerArbitrationRecord`: ensures two distinct, non-downgraded examiner models arbitrate
   discordances using grounded high-resolution evidence anchors (never ungrounded guesses).
2. `CognitiveStrategyMapping`: validates that distilled expert behaviors map to general algorithmic
   mechanisms without case-ID/item-ID hardcoding or holdout data contamination.
3. `StageReviewCertificate`: verifies independent Architect sign-off (`verdict == "APPROVED"`,
   non-downgraded thinking tier, 0 open P0/P1 defects) at every engineering stage boundary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from ratchetloop.admission_vote import is_downgraded_model_name
from ratchetloop.decontamination import DecontaminationFirewall

ALLOWED_THINKING_TIERS: Dict[str, int] = {
    "high": 2,
    "xhigh": 3,
    "max": 3,
}

HARDCODING_SMELL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("case_id_equality", re.compile(r"\b(?:case_id|sample_id|item_id|exam_id)\s*==\s*['\"][^'\"]+['\"]", re.IGNORECASE)),
    ("if_hardcoded_fixture", re.compile(r"\bif\s+['\"](?:holdout|case|subject|record)[_-]?\d+['\"]\s+in\b", re.IGNORECASE)),
    ("literal_score_override", re.compile(r"\boverride_score\s*\(", re.IGNORECASE)),
)


@dataclass
class DualExaminerArbitrationRecord:
    examiner_a_model: str
    examiner_b_model: str
    discordances: List[Dict[str, Any]] = field(default_factory=list)
    packet_sha256: str = ""
    blind_id: str = ""


@dataclass
class CognitiveStrategyMapping:
    wave_id: str
    mechanisms: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class StageReviewCertificate:
    stage_id: str
    reviewer_agent: str
    reviewer_model: str
    thinking_tier: str
    verdict: str
    diff_sha: str
    reviewed_files: List[str] = field(default_factory=list)
    open_p0_findings: int = 0
    open_p1_findings: int = 0
    notes: str = ""


def validate_dual_examiner_arbitration(record: DualExaminerArbitrationRecord) -> Dict[str, Any]:
    """Validate dual-examiner independence, full-depth model locks, and evidence-grounded arbitration."""
    violations: List[str] = []
    ma = record.examiner_a_model.strip()
    mb = record.examiner_b_model.strip()

    if not ma or not mb:
        violations.append("Both examiner_a_model and examiner_b_model are required")
    elif ma.lower() == mb.lower():
        violations.append(f"Dual examiners must use distinct models (both set to {ma!r})")

    if is_downgraded_model_name(ma):
        violations.append(f"examiner_a_model {ma!r} violates uniform full-depth thinking invariant")
    if is_downgraded_model_name(mb):
        violations.append(f"examiner_b_model {mb!r} violates uniform full-depth thinking invariant")

    for idx, disc in enumerate(record.discordances, 1):
        if not isinstance(disc, dict):
            violations.append(f"discordance[{idx}] must be an object")
            continue
        refs = disc.get("high_res_evidence_refs") or disc.get("evidence_refs") or []
        if not isinstance(refs, list) or not [r for r in refs if str(r).strip()]:
            violations.append(f"discordance[{idx}] missing grounded high_res_evidence_refs")
        if not str(disc.get("arbitration_verdict") or "").strip():
            violations.append(f"discordance[{idx}] missing arbitration_verdict")
        if not str(disc.get("arbitration_rationale") or "").strip():
            violations.append(f"discordance[{idx}] missing arbitration_rationale")

    return {
        "passed": len(violations) == 0,
        "discordances_checked": len(record.discordances),
        "violations": violations,
    }


def validate_cognitive_strategy_mapping(
    mapping: CognitiveStrategyMapping,
    *,
    min_mechanisms: int = 1,
    holdout_case_ids: Sequence[str] = (),
    holdout_hashes: Sequence[str] = (),
) -> Dict[str, Any]:
    """Verify distilled expert habits translate to general, non-hardcoded, uncontaminated mechanisms."""
    violations: List[str] = []
    if not mapping.wave_id.strip():
        violations.append("CognitiveStrategyMapping missing wave_id")
    if len(mapping.mechanisms) < min_mechanisms:
        violations.append(
            f"Expected at least {min_mechanisms} general mechanism(s), got {len(mapping.mechanisms)}"
        )

    for idx, mech in enumerate(mapping.mechanisms, 1):
        if not isinstance(mech, dict):
            violations.append(f"mechanism[{idx}] must be an object")
            continue
        behavior = str(mech.get("expert_behavior") or "").strip()
        algo = str(mech.get("general_algorithmic_mechanism") or "").strip()
        files = mech.get("target_files") or []
        if not behavior:
            violations.append(f"mechanism[{idx}] missing expert_behavior")
        if not algo:
            violations.append(f"mechanism[{idx}] missing general_algorithmic_mechanism")
        if not isinstance(files, list) or not [f for f in files if str(f).strip()]:
            violations.append(f"mechanism[{idx}] missing target_files")
        for smell_name, rx in HARDCODING_SMELL_PATTERNS:
            if rx.search(algo) or rx.search(behavior):
                violations.append(f"mechanism[{idx}] matched hardcoding smell '{smell_name}'")

    if holdout_case_ids or holdout_hashes:
        fw = DecontaminationFirewall(
            holdout_case_ids=holdout_case_ids,
            holdout_artifact_sha256s=holdout_hashes,
        )
        decontam = fw.check_payload_clean({"wave_id": mapping.wave_id, "mechanisms": mapping.mechanisms})
        if not decontam.clean:
            violations.extend(f"decontamination:{v}" for v in decontam.violations)

    return {
        "passed": len(violations) == 0,
        "mechanisms_checked": len(mapping.mechanisms),
        "violations": violations,
    }


def validate_stage_review_certificate(
    cert: StageReviewCertificate,
    *,
    builder_agent: Optional[str] = None,
    required_reviewer_model: Optional[str] = None,
    required_thinking_tier: str = "high",
) -> Dict[str, Any]:
    """Verify per-stage independent Architect review certificate before ratcheting or advancing stages."""
    violations: List[str] = []
    if not cert.stage_id.strip():
        violations.append("Missing stage_id")
    if not cert.reviewer_agent.strip():
        violations.append("Missing reviewer_agent")
    if builder_agent and cert.reviewer_agent.strip().lower() == builder_agent.strip().lower():
        violations.append(f"Separation-of-powers violation: reviewer_agent {cert.reviewer_agent!r} == builder_agent")

    mod = cert.reviewer_model.strip()
    if is_downgraded_model_name(mod):
        violations.append(f"reviewer_model {mod!r} violates uniform full-depth thinking invariant")
    if required_reviewer_model and mod.lower() != required_reviewer_model.strip().lower():
        violations.append(f"reviewer_model {mod!r} != required {required_reviewer_model!r}")

    req_rank = ALLOWED_THINKING_TIERS.get(required_thinking_tier.strip().lower(), 2)
    act_rank = ALLOWED_THINKING_TIERS.get(cert.thinking_tier.strip().lower(), 0)
    if act_rank < req_rank:
        violations.append(
            f"thinking_tier {cert.thinking_tier!r} below required tier {required_thinking_tier!r}"
        )

    if cert.verdict.strip().upper() != "APPROVED":
        violations.append(f"Stage review verdict must be 'APPROVED' (got {cert.verdict!r})")
    if not cert.diff_sha.strip():
        violations.append("Missing diff_sha")
    if not [f for f in cert.reviewed_files if str(f).strip()]:
        violations.append("reviewed_files must list at least one audited file")
    if int(cert.open_p0_findings) > 0:
        violations.append(f"Unresolved P0 findings: {cert.open_p0_findings}")
    if int(cert.open_p1_findings) > 0:
        violations.append(f"Unresolved P1 findings: {cert.open_p1_findings}")

    return {
        "passed": len(violations) == 0,
        "stage_id": cert.stage_id,
        "reviewer_model": mod,
        "verdict": cert.verdict.strip().upper(),
        "violations": violations,
    }


def verify_distillation_dossier(dossier: Dict[str, Any]) -> Dict[str, Any]:
    """Validate a combined JSON dossier containing arbitration, cognitive strategy, and/or review certs."""
    checks: Dict[str, Any] = {}
    violations: List[str] = []

    if "arbitration" in dossier and isinstance(dossier["arbitration"], dict):
        arb = DualExaminerArbitrationRecord(**dossier["arbitration"])
        res = validate_dual_examiner_arbitration(arb)
        checks["arbitration"] = res
        violations.extend(f"arbitration:{v}" for v in res["violations"])

    if "strategy_mapping" in dossier and isinstance(dossier["strategy_mapping"], dict):
        sm_raw = dict(dossier["strategy_mapping"])
        holdout_ids = sm_raw.pop("holdout_case_ids", ())
        holdout_hashes = sm_raw.pop("holdout_hashes", ())
        min_mech = int(sm_raw.pop("min_mechanisms", 1))
        sm = CognitiveStrategyMapping(**sm_raw)
        res = validate_cognitive_strategy_mapping(
            sm,
            min_mechanisms=min_mech,
            holdout_case_ids=holdout_ids,
            holdout_hashes=holdout_hashes,
        )
        checks["strategy_mapping"] = res
        violations.extend(f"strategy_mapping:{v}" for v in res["violations"])

    if "stage_review" in dossier and isinstance(dossier["stage_review"], dict):
        sr_raw = dict(dossier["stage_review"])
        builder = sr_raw.pop("builder_agent", None)
        req_model = sr_raw.pop("required_reviewer_model", None)
        req_tier = str(sr_raw.pop("required_thinking_tier", "high"))
        cert = StageReviewCertificate(**sr_raw)
        res = validate_stage_review_certificate(
            cert,
            builder_agent=builder,
            required_reviewer_model=req_model,
            required_thinking_tier=req_tier,
        )
        checks["stage_review"] = res
        violations.extend(f"stage_review:{v}" for v in res["violations"])

    if not checks:
        violations.append("Dossier contains none of 'arbitration', 'strategy_mapping', or 'stage_review'")

    return {
        "schema_version": "ratchetloop.cognitive_distill/v1",
        "passed": len(violations) == 0,
        "checks": checks,
        "violations": violations,
    }
