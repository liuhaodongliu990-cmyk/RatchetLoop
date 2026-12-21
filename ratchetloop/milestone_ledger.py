"""Mandatory Validation Milestone Ledger with Cryptographic Gateway Interlock.

Every metered validation run MUST first pass subcommittee admission voting and
atomically mint a PRE_VALIDATION dossier (`MS-XXXX`) + SHA-256 interlock token
before the metering gateway will issue ephemeral execution nonces.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

MS_ID_RE = re.compile(r"^MS-(\d{4})$")
ORPHAN_MS_FILE_RE = re.compile(r"^(MS-\d{4})(?=[^0-9]|$)")
INTERLOCK_DOMAIN_TAG = "ratchetloop_interlock_v1"

VALID_FINAL_VERDICTS: frozenset[str] = frozenset(
    {
        "MERGED",
        "MERGED_OFFLINE_V0V1",
        "ARCHIVED_WAVE",
        "PROMOTED",
        "ROLLED_BACK",
        "BUDGET_CAPPED",
        "ESCALATED",
    }
)


class MilestoneInterlockError(RuntimeError):
    """Raised when validation attempts to bypass mandatory pre-validation milestone recording."""


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_compact() -> str:
    return dt.datetime.now().strftime("%Y%m%d")


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _append_jsonl_fsync(path: Path, record: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def compute_interlock_token(milestone_id: str, update_tier: str, candidate_diff_sha: str) -> str:
    """Compute deterministic SHA-256 interlock token binding milestone ID, tier, and diff SHA."""
    payload = f"{INTERLOCK_DOMAIN_TAG}|{milestone_id}|{update_tier}|{candidate_diff_sha}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def load_milestone_states(milestones_dir: Path) -> Dict[str, Dict[str, Any]]:
    """Replay append-only `milestones.jsonl` into current per-milestone state dicts."""
    jsonl_path = milestones_dir / "milestones.jsonl"
    states: Dict[str, Dict[str, Any]] = {}
    if not jsonl_path.exists():
        return states
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s:
            continue
        obj = json.loads(s)
        mid = str(obj["milestone_id"])
        if obj.get("event") in ("PRE_VALIDATION", "WAVE_ARCHIVE"):
            states[mid] = dict(obj)
        elif obj.get("event") == "POST_VALIDATION" and mid in states:
            states[mid].update(obj)
    return states


def next_milestone_id(milestones_dir: Path) -> str:
    states = load_milestone_states(milestones_dir)
    max_num = 0
    for mid in states:
        m = MS_ID_RE.match(mid)
        if m:
            max_num = max(max_num, int(m.group(1)))
    if milestones_dir.is_dir():
        for md_file in milestones_dir.glob("MS-*.md"):
            om = ORPHAN_MS_FILE_RE.match(md_file.stem)
            if om:
                mm = MS_ID_RE.match(om.group(1))
                if mm:
                    max_num = max(max_num, int(mm.group(1)))
    return f"MS-{max_num + 1:04d}"


def _format_profile_balances(balances: Dict[str, float], currency: str) -> str:
    if not balances:
        return "none"
    return " | ".join(f"`{k}={v:.4f} {currency}`" for k, v in sorted(balances.items()))


def _render_dossier_md(state: Dict[str, Any]) -> str:
    mid = state["milestone_id"]
    tier = str(state["update_tier"])
    status = state["status"]
    currency = str(state.get("currency", "USD"))
    vote = state.get("vote_tally") or {}
    pre_bal = state.get("budget_remaining_pre") or {}
    post = state.get("post_validation") or {}

    lines = [
        f"# {mid} — Validation Milestone Dossier (`{tier.upper()}` / `{status}`)",
        "",
        f"- **Created UTC**: `{state.get('created_utc')}`",
        f"- **Track**: `{state.get('track')}`",
        f"- **Base SHA**: `{state.get('base_sha')}`",
        f"- **Candidate Diff SHA**: `{state.get('candidate_diff_sha')}`",
        f"- **Touched Files**: `{', '.join(state.get('touched_files', []))}`",
        f"- **V0 / V1 Pre-Gate Proof**: `{state.get('v0_v1_proof')}`",
        f"- **Interlock Token**: `{state.get('interlock_token')}`",
        "",
        "## 1. First-Principles Root-Cause Chain & Cross-Domain Rationale",
        f"- **Root Cause (5-Whys / Broken Invariant)**: {state.get('root_cause_chain')}",
        f"- **Cross-Domain Synthesis**: {state.get('cross_domain_rationale')}",
        "",
        "## 2. Validation Admission Subcommittee Blind Vote",
        (
            f"- **Outcome**: `{vote.get('outcome')}` "
            f"(`approve={vote.get('approve_count')}/{vote.get('seats_counted')}`, "
            f"`quorum={vote.get('quorum_required')}`, `vetoes={vote.get('veto_count')}`)"
        ),
    ]
    for b in vote.get("ballots", []):
        lines.append(f"  - `{b['agent']}` (`{b['model']}`): **`{b['choice']}`** — {b['rationale']}")

    lines.extend(
        [
            "",
            f"## 3. Metered Validation Budget ({currency}, Strictly Independent Pools)",
            f"- **Pre-Validation Remaining**: {_format_profile_balances(pre_bal, currency)}",
        ]
    )
    if post:
        spent_map = post.get("spent_by_profile") or {}
        tok_map = post.get("tokens_by_profile") or {}
        rem_post = post.get("remaining_post_by_profile") or {}
        spend_parts = [
            f"`{k}={float(spent_map.get(k, 0.0)):.4f} {currency}` (`{int(tok_map.get(k, 0))}` tok)"
            for k in sorted(set(spent_map) | set(tok_map))
        ]
        lines.extend(
            [
                f"- **Validation Spend**: {' | '.join(spend_parts) if spend_parts else '0.0000'}",
                f"- **Post-Validation Remaining**: {_format_profile_balances(rem_post, currency)}",
                "",
                "## 4. Final Verdict & Redacted Outcome",
                f"- **Final Verdict**: **`{state.get('final_verdict')}`** (`{state.get('finalized_utc')}`)",
                f"- **Redacted Metric Deltas**: `{json.dumps(post.get('redacted_metrics', {}), ensure_ascii=False)}`",
                f"- **Closure Artifact (Commit / Graveyard)**: `{post.get('closure_ref')}`",
            ]
        )
    lines.append("")
    return "\n".join(lines)


def _rebuild_milestones_index_md(milestones_dir: Path) -> None:
    states = load_milestone_states(milestones_dir)
    rows = [
        "# RatchetLoop Validation Milestones Ledger",
        "",
        "| ID | Date (UTC) | Tier | Track | Vote | Verdict | Spend Summary | Closure Ref |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for mid in sorted(states.keys()):
        st = states[mid]
        currency = str(st.get("currency", "USD"))
        vote = st.get("vote_tally") or {}
        post = st.get("post_validation") or {}
        spent_map = post.get("spent_by_profile") or {}
        spend_str = (
            ", ".join(f"{k}:{float(v):.2f}" for k, v in sorted(spent_map.items())) + f" {currency}"
            if spent_map
            else f"0.00 {currency}"
        )
        verdict = st.get("final_verdict") or st.get("status")
        rows.append(
            f"| `{mid}` | `{str(st.get('created_utc', ''))[:10]}` | `{st.get('update_tier')}` | "
            f"`{st.get('track')}` | `{vote.get('outcome')}` | **`{verdict}`** | "
            f"`{spend_str}` | `{post.get('closure_ref', 'IN_PROGRESS')}` |"
        )
    rows.append("")
    _atomic_write_text(milestones_dir / "MILESTONES.md", "\n".join(rows))


def start_pre_validation_milestone(
    milestones_dir: Path,
    *,
    update_tier: str,
    track: str,
    base_sha: str,
    candidate_diff_sha: str,
    touched_files: List[str],
    root_cause_chain: str,
    cross_domain_rationale: str,
    v0_v1_proof: str,
    vote_tally: Dict[str, Any],
    budget_remaining_pre: Dict[str, float],
    currency: str = "USD",
) -> Dict[str, Any]:
    """Atomically write PRE-VALIDATION dossier and mint cryptographic gateway interlock token."""
    tier = update_tier.strip().lower()
    if tier not in ("minor", "major"):
        raise MilestoneInterlockError(f"Invalid update_tier: {update_tier!r}")
    if not vote_tally.get("approved_for_validation"):
        raise MilestoneInterlockError(
            f"Cannot start validation milestone without approved subcommittee vote (got {vote_tally.get('outcome')!r})"
        )
    expected_vote = "APPROVE_V2_SMOKE" if tier == "minor" else "APPROVE_V2_FULL"
    if vote_tally.get("outcome") != expected_vote:
        raise MilestoneInterlockError(
            f"Vote outcome {vote_tally.get('outcome')!r} does not authorize {tier!r} validation"
        )
    if not root_cause_chain.strip():
        raise MilestoneInterlockError("Missing mandatory First-Principles root_cause_chain")
    if not v0_v1_proof.strip():
        raise MilestoneInterlockError("Missing V0/V1 pre-gate proof")

    mid = next_milestone_id(milestones_dir)
    date_tag = _today_compact()
    dossier_name = f"{mid}_{date_tag}_{tier}.md"
    interlock_token = compute_interlock_token(mid, tier, candidate_diff_sha)

    record: Dict[str, Any] = {
        "event": "PRE_VALIDATION",
        "milestone_id": mid,
        "status": "VALIDATION_STARTED",
        "created_utc": _utc_now_iso(),
        "currency": currency,
        "update_tier": tier,
        "track": track,
        "base_sha": base_sha,
        "candidate_diff_sha": candidate_diff_sha,
        "touched_files": list(touched_files),
        "root_cause_chain": root_cause_chain.strip(),
        "cross_domain_rationale": cross_domain_rationale.strip(),
        "v0_v1_proof": v0_v1_proof.strip(),
        "vote_tally": vote_tally,
        "budget_remaining_pre": {str(k): round(float(v), 4) for k, v in budget_remaining_pre.items()},
        "dossier_file": dossier_name,
        "interlock_token": interlock_token,
    }

    _atomic_write_text(milestones_dir / dossier_name, _render_dossier_md(record))
    _append_jsonl_fsync(milestones_dir / "milestones.jsonl", record)
    _rebuild_milestones_index_md(milestones_dir)
    return record


def verify_milestone_interlock(
    milestones_dir: Path,
    milestone_id: str,
    *,
    interlock_token: Optional[str] = None,
) -> Dict[str, Any]:
    """Hard interlock verifier called by `val_gateway.py` before issuing any session nonce."""
    states = load_milestone_states(milestones_dir)
    if milestone_id not in states:
        raise MilestoneInterlockError(
            f"Interlock blocked: Milestone {milestone_id!r} does not exist in {milestones_dir / 'milestones.jsonl'}"
        )
    st = states[milestone_id]
    if st.get("status") != "VALIDATION_STARTED":
        raise MilestoneInterlockError(
            f"Interlock blocked: Milestone {milestone_id!r} status is {st.get('status')!r}, expected 'VALIDATION_STARTED'"
        )
    dossier_path = milestones_dir / str(st["dossier_file"])
    if not dossier_path.is_file():
        raise MilestoneInterlockError(f"Interlock blocked: Missing pre-validation dossier file {dossier_path}")
    expected_tok = compute_interlock_token(milestone_id, str(st["update_tier"]), str(st["candidate_diff_sha"]))
    if st.get("interlock_token") != expected_tok:
        raise MilestoneInterlockError(f"Interlock token mismatch in ledger for {milestone_id}")
    if interlock_token is not None and interlock_token != expected_tok:
        raise MilestoneInterlockError(f"Caller interlock_token invalid for {milestone_id}")
    return st


def finalize_milestone(
    milestones_dir: Path,
    milestone_id: str,
    *,
    final_verdict: str,
    spent_by_profile: Dict[str, float],
    tokens_by_profile: Dict[str, int],
    remaining_post_by_profile: Dict[str, float],
    redacted_metrics: Dict[str, Any],
    closure_ref: str,
) -> Dict[str, Any]:
    """Append POST_VALIDATION record and finalize the Markdown dossier + index table."""
    if final_verdict not in VALID_FINAL_VERDICTS:
        raise MilestoneInterlockError(f"Invalid final_verdict {final_verdict!r}")

    st = verify_milestone_interlock(milestones_dir, milestone_id)
    post_payload = {
        "spent_by_profile": {str(k): round(float(v), 4) for k, v in spent_by_profile.items()},
        "tokens_by_profile": {str(k): int(v) for k, v in tokens_by_profile.items()},
        "remaining_post_by_profile": {str(k): round(float(v), 4) for k, v in remaining_post_by_profile.items()},
        "redacted_metrics": dict(redacted_metrics),
        "closure_ref": closure_ref,
    }
    post_event: Dict[str, Any] = {
        "event": "POST_VALIDATION",
        "milestone_id": milestone_id,
        "status": "VALIDATION_FINALIZED",
        "final_verdict": final_verdict,
        "finalized_utc": _utc_now_iso(),
        "post_validation": post_payload,
    }

    merged_state = dict(st)
    merged_state.update(post_event)
    _atomic_write_text(milestones_dir / str(st["dossier_file"]), _render_dossier_md(merged_state))
    _append_jsonl_fsync(milestones_dir / "milestones.jsonl", post_event)
    _rebuild_milestones_index_md(milestones_dir)
    return merged_state


def _slugify_label(label: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", label.strip()).strip("_").lower()
    return slug[:40] or "wave"


def record_wave_milestone(
    milestones_dir: Path,
    *,
    track: str,
    base_sha: str,
    candidate_diff_sha: str,
    touched_files: List[str],
    root_cause_chain: str,
    cross_domain_rationale: str,
    v0_v1_proof: str,
    closure_ref: str,
    reviewer_model: str,
    reviewer_verdict: str,
    reviewer_thinking_tier: str = "high",
    reviewer_cert_ref: str = "",
    final_verdict: str = "MERGED",
    update_tier: str = "wave_archive",
    spent_by_profile: Optional[Dict[str, float]] = None,
    tokens_by_profile: Optional[Dict[str, int]] = None,
    redacted_metrics: Optional[Dict[str, Any]] = None,
    currency: str = "USD",
    milestone_id: Optional[str] = None,
    slug: Optional[str] = None,
) -> Dict[str, Any]:
    """Atomically record a reviewer-approved wave milestone into `milestones.jsonl` & `MILESTONES.md`."""
    if reviewer_verdict.strip().upper() != "APPROVED":
        raise MilestoneInterlockError(
            f"Wave milestone requires independent reviewer verdict 'APPROVED' (got {reviewer_verdict!r})"
        )
    if not reviewer_model.strip():
        raise MilestoneInterlockError("Wave milestone requires non-empty reviewer_model")
    if not root_cause_chain.strip():
        raise MilestoneInterlockError("Wave milestone requires non-empty root_cause_chain")
    if not closure_ref.strip():
        raise MilestoneInterlockError("Wave milestone requires non-empty closure_ref")
    if final_verdict not in VALID_FINAL_VERDICTS:
        raise MilestoneInterlockError(f"Invalid final_verdict {final_verdict!r}")

    states = load_milestone_states(milestones_dir)
    mid = milestone_id.strip() if milestone_id else next_milestone_id(milestones_dir)
    if not MS_ID_RE.match(mid):
        raise MilestoneInterlockError(f"Invalid milestone_id {mid!r}: expected MS-XXXX")
    if mid in states:
        raise MilestoneInterlockError(f"Milestone {mid!r} already exists in milestones.jsonl")

    now_iso = _utc_now_iso()
    date_tag = _today_compact()
    dossier_name = f"{mid}_{date_tag}_{_slugify_label(slug or track)}.md"
    spent_clean = {str(k): round(float(v), 4) for k, v in (spent_by_profile or {}).items()}
    tok_clean = {str(k): int(v) for k, v in (tokens_by_profile or {}).items()}

    record: Dict[str, Any] = {
        "event": "WAVE_ARCHIVE",
        "milestone_id": mid,
        "status": "VALIDATION_FINALIZED",
        "final_verdict": final_verdict,
        "created_utc": now_iso,
        "finalized_utc": now_iso,
        "currency": currency.upper(),
        "update_tier": update_tier.strip().lower(),
        "track": track.strip(),
        "base_sha": base_sha.strip(),
        "candidate_diff_sha": candidate_diff_sha.strip(),
        "touched_files": list(touched_files),
        "root_cause_chain": root_cause_chain.strip(),
        "cross_domain_rationale": cross_domain_rationale.strip(),
        "v0_v1_proof": v0_v1_proof.strip(),
        "vote_tally": {
            "outcome": "REVIEWER_APPROVED",
            "approve_count": 1,
            "seats_counted": 1,
            "quorum_required": 1,
            "veto_count": 0,
            "ballots": [
                {
                    "agent": "independent-architect-reviewer",
                    "model": reviewer_model.strip(),
                    "choice": "APPROVED",
                    "rationale": f"thinking={reviewer_thinking_tier.strip()} cert={reviewer_cert_ref.strip() or 'inline'}",
                }
            ],
        },
        "reviewer_signoff": {
            "model": reviewer_model.strip(),
            "thinking_tier": reviewer_thinking_tier.strip(),
            "verdict": "APPROVED",
            "cert_ref": reviewer_cert_ref.strip(),
        },
        "budget_remaining_pre": {},
        "post_validation": {
            "spent_by_profile": spent_clean,
            "tokens_by_profile": tok_clean,
            "remaining_post_by_profile": {},
            "redacted_metrics": dict(redacted_metrics or {}),
            "closure_ref": closure_ref.strip(),
        },
        "dossier_file": dossier_name,
        "interlock_token": compute_interlock_token(mid, update_tier.strip().lower(), candidate_diff_sha.strip()),
    }

    _atomic_write_text(milestones_dir / dossier_name, _render_dossier_md(record))
    _append_jsonl_fsync(milestones_dir / "milestones.jsonl", record)
    _rebuild_milestones_index_md(milestones_dir)
    return record


def sync_markdown_milestones(
    milestones_dir: Path,
    *,
    currency: str = "USD",
) -> Dict[str, Any]:
    """Idempotently ingest standalone `MS-XXXX*.md` dossiers missing from `milestones.jsonl`."""
    if not milestones_dir.is_dir():
        return {"synced_ids": [], "skipped_existing": [], "total_milestones": 0}

    states = load_milestone_states(milestones_dir)
    synced_ids: List[str] = []
    skipped_existing: List[str] = []

    for md_file in sorted(milestones_dir.glob("MS-*.md")):
        m = ORPHAN_MS_FILE_RE.match(md_file.stem)
        if not m:
            continue
        mid = m.group(1)
        if mid in states:
            skipped_existing.append(mid)
            continue

        text = md_file.read_text(encoding="utf-8", errors="replace")
        heading = next(
            (ln.lstrip("# ").strip() for ln in text.splitlines() if ln.strip().startswith("#")),
            md_file.stem,
        )
        date_m = re.search(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})", md_file.stem) or re.search(
            r"(20\d{2})-(\d{2})-(\d{2})", text
        )
        created_utc = (
            f"{date_m.group(1)}-{date_m.group(2)}-{date_m.group(3)}T00:00:00Z"
            if date_m
            else _utc_now_iso()
        )
        sha_m = re.search(r"\b([0-9a-f]{7,40})\b", text)
        tag_m = re.search(r"`((?:ratchet|rsi|v)/[^\s`]+)`", text)
        closure_ref = tag_m.group(1) if tag_m else (sha_m.group(1)[:8] if sha_m else md_file.stem)

        spend_m = re.search(
            r"(?:total\s+(?:cloud\s+)?spend|spend|cost|总.*?消耗)[^0-9\n]{0,20}([0-9]+(?:\.[0-9]+)?)",
            text,
            re.IGNORECASE,
        )
        spent_map: Dict[str, float] = {}
        if spend_m:
            spent_map["metered_total"] = round(float(spend_m.group(1)), 4)

        record: Dict[str, Any] = {
            "event": "WAVE_ARCHIVE",
            "milestone_id": mid,
            "status": "VALIDATION_FINALIZED",
            "final_verdict": "ARCHIVED_WAVE",
            "created_utc": created_utc,
            "finalized_utc": created_utc,
            "currency": currency.upper(),
            "update_tier": "wave_archive",
            "track": "synced_markdown",
            "base_sha": sha_m.group(1) if sha_m else "",
            "candidate_diff_sha": sha_m.group(1) if sha_m else "",
            "touched_files": [],
            "root_cause_chain": heading,
            "cross_domain_rationale": "Synced from standalone milestone Markdown dossier.",
            "v0_v1_proof": "Recorded in standalone dossier",
            "vote_tally": {"outcome": "SYNCED_MD", "approve_count": 0, "seats_counted": 0, "quorum_required": 0, "veto_count": 0, "ballots": []},
            "budget_remaining_pre": {},
            "post_validation": {
                "spent_by_profile": spent_map,
                "tokens_by_profile": {},
                "remaining_post_by_profile": {},
                "redacted_metrics": {},
                "closure_ref": closure_ref,
            },
            "dossier_file": md_file.name,
            "interlock_token": compute_interlock_token(mid, "wave_archive", sha_m.group(1) if sha_m else md_file.stem),
        }
        _append_jsonl_fsync(milestones_dir / "milestones.jsonl", record)
        states[mid] = record
        synced_ids.append(mid)

    if synced_ids or (milestones_dir / "milestones.jsonl").is_file():
        _rebuild_milestones_index_md(milestones_dir)

    return {
        "synced_ids": synced_ids,
        "skipped_existing": skipped_existing,
        "total_milestones": len(states),
    }
