"""Zero-Leakage Holdout Decontamination Firewall & Fixture Archetype Autophagy.

Prevents holdout overfitting and data contamination when distilling failure modes into
synthetic Dev regression fixtures by blocking:
1. Holdout case IDs and opaque blind IDs (with delimiter-aware short-digit boundary matching
   so floats like `0.0004` or hex SHAs never false-trigger).
2. Holdout media/artifact SHA-256 hashes.
3. Forbidden private/PII filenames and oracle reference substrings.
4. Numeric/timestamp interval collisions (both single-span and multi-span L-infinity vector norm).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Sequence, Tuple

DEFAULT_FORBIDDEN_PRIVATE_TOKENS: Tuple[str, ...] = (
    "reference.private.json",
    "blind_map.private.json",
    "provenance.private.json",
    "val_profiles.local.yaml",
    "oracle_sealed",
)


class DecontaminationViolationError(RuntimeError):
    """Raised when a candidate fixture leaks holdout identifiers, hashes, or spans."""


@dataclass
class DecontaminationResult:
    clean: bool
    violations: List[str] = field(default_factory=list)


class DecontaminationFirewall:
    """Pre-commit decontamination guard blocking Holdout leakage into Dev fixtures/tests."""

    def __init__(
        self,
        *,
        holdout_case_ids: Sequence[str] = (),
        holdout_blind_ids: Sequence[str] = (),
        holdout_artifact_sha256s: Sequence[str] = (),
        holdout_span_vectors: Sequence[Sequence[Tuple[float, float]]] = (),
        reference_substrings: Sequence[str] = (),
        forbidden_private_tokens: Sequence[str] = DEFAULT_FORBIDDEN_PRIVATE_TOKENS,
        span_tolerance: float = 0.15,
        vector_linf_tolerance: float = 0.50,
    ) -> None:
        self.holdout_case_ids = {str(x).strip() for x in holdout_case_ids if str(x).strip()}
        self.holdout_blind_ids = {str(x).strip().lower() for x in holdout_blind_ids if str(x).strip()}
        self.holdout_artifact_sha256s = {str(x).strip().lower() for x in holdout_artifact_sha256s if str(x).strip()}
        self.holdout_span_vectors = [
            [(float(a), float(b)) for a, b in vec] for vec in holdout_span_vectors if vec
        ]
        self.reference_substrings = [str(x).strip() for x in reference_substrings if len(str(x).strip()) >= 6]
        self.forbidden_private_tokens = tuple(forbidden_private_tokens)
        self.span_tolerance = float(span_tolerance)
        self.vector_linf_tolerance = float(vector_linf_tolerance)

    @staticmethod
    def _extract_spans(payload: Any) -> List[Tuple[float, float]]:
        spans: List[Tuple[float, float]] = []

        def walk(node: Any) -> None:
            if isinstance(node, dict):
                if "start_sec" in node and "end_sec" in node:
                    try:
                        spans.append((float(node["start_sec"]), float(node["end_sec"])))
                    except (TypeError, ValueError):
                        pass
                elif "start" in node and "end" in node and isinstance(node["start"], (int, float)) and isinstance(node["end"], (int, float)):
                    spans.append((float(node["start"]), float(node["end"])))
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(payload)
        return spans

    def check_payload_clean(
        self,
        payload: Any,
        *,
        raise_on_violation: bool = False,
    ) -> DecontaminationResult:
        """Scan a candidate fixture dict or string for any Holdout leakage."""
        violations: List[str] = []
        serialized = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        serialized_lower = serialized.lower()

        # 1. Holdout case_ids (short pure-digit guard prevents false matches on floats like 0.0004)
        for cid in sorted(self.holdout_case_ids):
            if cid.isdigit() and len(cid) <= 6:
                pat = rf"(?<![A-Za-z0-9.]){re.escape(cid)}(?![A-Za-z0-9.])"
            else:
                pat = rf"(?<![A-Za-z0-9]){re.escape(cid)}(?![A-Za-z0-9])"
            if re.search(pat, serialized, re.IGNORECASE):
                violations.append(f"DECONTAMINATION_LEAK: Holdout case_id '{cid}' detected")

        # 2. Holdout blind_ids
        for bid in sorted(self.holdout_blind_ids):
            if bid.isdigit() and len(bid) <= 6:
                if re.search(rf"(?<![A-Za-z0-9.]){re.escape(bid)}(?![A-Za-z0-9.])", serialized_lower):
                    violations.append(f"DECONTAMINATION_LEAK: Holdout blind_id '{bid}' detected")
            elif bid in serialized_lower:
                violations.append(f"DECONTAMINATION_LEAK: Holdout blind_id '{bid}' detected")

        # 3. Artifact SHA-256 digests
        for sha in sorted(self.holdout_artifact_sha256s):
            if sha in serialized_lower:
                violations.append(f"DECONTAMINATION_LEAK: Holdout artifact sha256 '{sha[:16]}...' detected")

        # 4. Forbidden private/PII tokens & reference oracle substrings
        for tok in self.forbidden_private_tokens:
            if tok.lower() in serialized_lower:
                violations.append(f"DECONTAMINATION_LEAK: forbidden private/PII token '{tok}' detected")
        for sub in self.reference_substrings:
            if sub.lower() in serialized_lower:
                violations.append("DECONTAMINATION_LEAK: sealed oracle reference substring overlap detected")

        # 5. Numeric/timestamp span & multi-span L-infinity fingerprint collision
        if not isinstance(payload, str) and self.holdout_span_vectors:
            fixture_spans = self._extract_spans(payload)
            if fixture_spans:
                for vec_idx, holdout_vec in enumerate(self.holdout_span_vectors):
                    for fs, fe in fixture_spans:
                        for hs, he in holdout_vec:
                            if abs(fs - hs) <= self.span_tolerance and abs(fe - he) <= self.span_tolerance:
                                violations.append(
                                    f"DECONTAMINATION_LEAK: span ({fs},{fe}) collides with Holdout vector #{vec_idx} ({hs},{he})"
                                )
                                break
                    if len(fixture_spans) >= 2 and len(fixture_spans) == len(holdout_vec):
                        linf = max(
                            max(abs(fs - hs), abs(fe - he))
                            for (fs, fe), (hs, he) in zip(sorted(fixture_spans), sorted(holdout_vec))
                        )
                        if linf <= self.vector_linf_tolerance:
                            violations.append(
                                f"DECONTAMINATION_LEAK: span vector L_inf={linf:.3f} matches Holdout vector #{vec_idx}"
                            )

        result = DecontaminationResult(clean=(len(violations) == 0), violations=violations)
        if raise_on_violation and not result.clean:
            raise DecontaminationViolationError("; ".join(violations))
        return result


def deduplicate_by_archetype(
    fixtures: Sequence[Dict[str, Any]],
    *,
    max_per_archetype: int = 2,
) -> List[Dict[str, Any]]:
    """Autophagy helper bounding redundant fixtures per failure archetype to keep V0/V1 fast."""
    if max_per_archetype < 1:
        raise ValueError("max_per_archetype must be >= 1")
    counts: Dict[str, int] = {}
    kept: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for fx in fixtures:
        cid = str(fx.get("case_id", ""))
        if cid and cid in seen_ids:
            continue
        arch = str(fx.get("archetype_id") or "uncategorized")
        if counts.get(arch, 0) >= max_per_archetype:
            continue
        counts[arch] = counts.get(arch, 0) + 1
        if cid:
            seen_ids.add(cid)
        kept.append(fx)
    return kept
