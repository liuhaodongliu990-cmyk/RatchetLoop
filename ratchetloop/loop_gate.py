"""5-Phase Constitutional Ratchet Loop Gate, Evolving Ceiling Check & MDL Utility Calculator.

Deterministically enforces the Anti-Rushing Invariants before any Builder touches code:
1. Phase B (0-LOC Post-Mortem): requires >=3-level First-Principles 5-Whys chain, explicit
   broken invariant statement, counterfactual test plan, and >=2 cross-domain disciplines.
2. Phase C (Blueprint Gate): validates disjoint file-ownership matrix (0% overlap across
   parallel worktree tracks) and falsifiable acceptance gates.
3. Bounded Evolving Layer: enforces 1-in-1-out line ceilings on `evolving/guidelines.md` (<=200L)
   and `evolving/critic_checklist.md` (<=100L) so operational rules never bloat into noise.
4. MDL-Penalized Utility Ratchet: computes ΔU_net = Σ(w_i * Δm_i) - λ * MDL(Δc) and issues a
   deterministic ACCEPT / REJECT ratchet verdict against `min_delta_u`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

CANONICAL_DISCIPLINE_LENSES: Tuple[str, ...] = (
    "control_theory",
    "compiler_and_hardware_architecture",
    "formal_methods",
    "aviation_and_safety_engineering",
    "information_theory",
    "mechanism_design",
    "signal_processing",
    "distributed_systems",
    "queueing_theory",
)

DISCIPLINE_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "control_theory": ("control theory", "aimd", "pid", "feedback loop", "hysteresis", "damping", "circuit breaker", "控制论"),
    "compiler_and_hardware_architecture": ("compiler", "kv cache", "radix", "pipeline", "tomasulo", "cache locality", "ast", "编译", "硬件架构"),
    "formal_methods": ("formal method", "invariant", "monotonic", "state machine", "lattice", "fixed-point", "counterexample", "形式化", "不变量"),
    "aviation_and_safety_engineering": ("aviation", "safety", "fail-closed", "redline", "andon", "checklist", "blast radius", "航空", "安全工程"),
    "information_theory": ("information theory", "entropy", "mdl", "voi", "bayesian", "compression", "nyquist", "信息论"),
    "mechanism_design": ("mechanism design", "goodhart", "incentive", "recusal", "blind vote", "separation of powers", "机制设计"),
    "signal_processing": ("signal processing", "sampling", "aliasing", "filter", "windowing", "spectral", "信号处理"),
    "distributed_systems": ("distributed", "idempotent", "lease", "consensus", "atomic", "quorum", "backpressure", "分布式"),
    "queueing_theory": ("queueing", "wfq", "makespan", "head-of-line", "throughput", "little's law", "排队论"),
}

DEFAULT_MDL_PENALTIES: Dict[str, float] = {
    "net_loc_added_per_100": 0.02,
    "prompt_or_config_bytes_per_1kb": 0.03,
    "new_external_dependency": 0.15,
    "new_hyperparameter": 0.02,
    "v0_wall_time_over_target_per_sec": 0.05,
}


@dataclass
class BlueprintAuditResult:
    passed: bool
    whys_depth: int
    has_broken_invariant: bool
    has_counterfactual_plan: bool
    disciplines_detected: List[str] = field(default_factory=list)
    overlapping_files: Dict[str, List[str]] = field(default_factory=dict)
    violations: List[str] = field(default_factory=list)


def check_disjoint_file_ownership(track_files: Dict[str, Sequence[str]]) -> Dict[str, List[str]]:
    """Return `{file_path: [track_a, track_b, ...]}` for any file claimed by >1 track."""
    owners: Dict[str, List[str]] = {}
    for track_name, files in track_files.items():
        for raw_f in files:
            norm = str(raw_f).strip().replace("\\", "/")
            if not norm:
                continue
            owners.setdefault(norm, [])
            if track_name not in owners[norm]:
                owners[norm].append(track_name)
    return {fp: trks for fp, trks in sorted(owners.items()) if len(trks) > 1}


def detect_cross_domain_disciplines(text: str) -> List[str]:
    """Detect canonical cross-domain engineering disciplines referenced in a blueprint."""
    low = text.lower()
    matched: List[str] = []
    for disc, kws in DISCIPLINE_KEYWORDS.items():
        if disc in low or any(kw in low for kw in kws):
            matched.append(disc)
    return matched


def audit_wave_blueprint(
    blueprint_text: str,
    *,
    track_files: Optional[Dict[str, Sequence[str]]] = None,
    min_whys_depth: int = 3,
    min_disciplines: int = 2,
    require_broken_invariant: bool = True,
    require_counterfactual_plan: bool = True,
) -> BlueprintAuditResult:
    """Validate a Phase-C wave plan markdown document against Anti-Rushing constitutional rules."""
    violations: List[str] = []

    # Count explicit "Why 1:", "Why #2", "1. Why", "追问1" lines
    why_matches = re.findall(
        r"(?im)(?:^|\s)(?:why\s*#?\s*\d+|追问\s*#?\s*\d+|w\d+\s*:)",
        blueprint_text,
    )
    whys_depth = len(set(m.strip().lower() for m in why_matches))
    if whys_depth < min_whys_depth:
        violations.append(
            f"First-Principles 5-Whys depth is {whys_depth} (minimum required: {min_whys_depth})"
        )

    low = blueprint_text.lower()
    has_inv = bool(re.search(r"(?:broken\s+invariant|violated\s+invariant|被破坏的不变量|违背不变量)", low))
    if require_broken_invariant and not has_inv:
        violations.append("Missing explicit Broken Invariant statement in Phase-B root cause analysis")

    has_cf = bool(re.search(r"(?:counterfactual|falsifiable|反事实|可证伪)", low))
    if require_counterfactual_plan and not has_cf:
        violations.append("Missing Counterfactual / Falsifiable test plan in Phase-C blueprint")

    disciplines = detect_cross_domain_disciplines(blueprint_text)
    if len(disciplines) < min_disciplines:
        violations.append(
            f"Cross-Domain Synthesis detected {len(disciplines)} discipline(s) {disciplines} (minimum required: {min_disciplines})"
        )

    overlaps: Dict[str, List[str]] = {}
    if track_files:
        overlaps = check_disjoint_file_ownership(track_files)
        for fp, trks in overlaps.items():
            violations.append(f"Disjoint file-ownership violation: {fp!r} claimed by {trks}")

    return BlueprintAuditResult(
        passed=(len(violations) == 0),
        whys_depth=whys_depth,
        has_broken_invariant=has_inv,
        has_counterfactual_plan=has_cf,
        disciplines_detected=disciplines,
        overlapping_files=overlaps,
        violations=violations,
    )


def audit_evolving_ceilings(
    evolving_dir: Path,
    *,
    limits: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """Enforce hard 1-in-1-out line ceilings on `evolving/` documents."""
    caps = limits or {"guidelines.md": 200, "critic_checklist.md": 100}
    checked: Dict[str, Dict[str, Any]] = {}
    violations: List[str] = []
    for fname, max_lines in caps.items():
        fp = evolving_dir / fname
        if not fp.is_file():
            checked[fname] = {"exists": False, "lines": 0, "max_lines": max_lines, "passed": True}
            continue
        line_count = len(fp.read_text(encoding="utf-8").splitlines())
        ok = line_count <= max_lines
        checked[fname] = {"exists": True, "lines": line_count, "max_lines": max_lines, "passed": ok}
        if not ok:
            violations.append(
                f"evolving/{fname} has {line_count} lines, exceeding hard 1-in-1-out cap of {max_lines} lines"
            )
    return {"passed": len(violations) == 0, "files": checked, "violations": violations}


def compute_mdl_ratchet_score(
    *,
    objective_weights: Dict[str, float],
    metric_deltas: Dict[str, float],
    mdl_lambda: float = 0.08,
    min_delta_u: float = 0.015,
    net_loc_added: int = 0,
    prompt_or_config_bytes_added: int = 0,
    new_external_dependencies: int = 0,
    new_hyperparameters: int = 0,
    v0_wall_time_over_sec: float = 0.0,
    penalty_rates: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Compute MDL-penalized net utility ΔU_net = Σ(w_i * Δm_i) - λ * MDL(Δc)."""
    rates = penalty_rates or DEFAULT_MDL_PENALTIES
    raw_gain = 0.0
    contributions: Dict[str, float] = {}
    for name, weight in objective_weights.items():
        delta = float(metric_deltas.get(name, 0.0))
        contrib = float(weight) * delta
        contributions[name] = round(contrib, 6)
        raw_gain += contrib

    mdl_complexity = (
        max(0, net_loc_added) / 100.0 * rates.get("net_loc_added_per_100", 0.02)
        + max(0, prompt_or_config_bytes_added) / 1024.0 * rates.get("prompt_or_config_bytes_per_1kb", 0.03)
        + max(0, new_external_dependencies) * rates.get("new_external_dependency", 0.15)
        + max(0, new_hyperparameters) * rates.get("new_hyperparameter", 0.02)
        + max(0.0, v0_wall_time_over_sec) * rates.get("v0_wall_time_over_target_per_sec", 0.05)
    )
    weighted_penalty = float(mdl_lambda) * mdl_complexity
    net_delta_u = raw_gain - weighted_penalty
    accepted = net_delta_u >= float(min_delta_u)

    return {
        "raw_utility_gain": round(raw_gain, 6),
        "mdl_complexity": round(mdl_complexity, 6),
        "mdl_lambda": float(mdl_lambda),
        "weighted_mdl_penalty": round(weighted_penalty, 6),
        "net_delta_u": round(net_delta_u, 6),
        "min_delta_u": float(min_delta_u),
        "ratchet_decision": "ACCEPT_RATCHET" if accepted else "REJECT_BELOW_THRESHOLD",
        "accepted": accepted,
        "objective_contributions": contributions,
    }
