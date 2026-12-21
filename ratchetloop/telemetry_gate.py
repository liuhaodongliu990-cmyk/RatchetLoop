"""Fail-Closed Post-Evaluation Runtime Telemetry & Anti-Silent-Fallback Gate.

Prevents the classic production blind spot where offline unit tests pass while live
agent/LLM pipelines silently swallow upstream contract failures, degrade to heuristic
fallbacks without emitting WARN logs, or return decisive verdicts with empty evidence.
"""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

DEFAULT_DECISIVE_STATUSES: tuple[str, ...] = (
    "observed",
    "absent_clear",
    "pass",
    "fail",
    "confirmed",
    "rejected",
    "violation",
    "compliant",
)

DEFAULT_SUMMARY_FIELDS: tuple[str, ...] = (
    "fact_summary",
    "evidence_summary",
    "summary",
    "rationale",
    "explanation",
)

DEFAULT_STATUS_FIELDS: tuple[str, ...] = (
    "status",
    "verdict",
    "decision",
    "outcome",
)


def _extract_records_from_obj(
    obj: Any,
    out: List[Dict[str, Any]],
    *,
    status_fields: Sequence[str] = DEFAULT_STATUS_FIELDS,
    summary_fields: Sequence[str] = DEFAULT_SUMMARY_FIELDS,
) -> None:
    """Recursively collect evaluable item/result dicts from structured evaluation JSON payloads."""
    if isinstance(obj, list):
        for item in obj:
            _extract_records_from_obj(item, out, status_fields=status_fields, summary_fields=summary_fields)
        return
    if not isinstance(obj, dict):
        return

    # Container keys that commonly wrap per-item evaluation records
    container_keys = ("items", "records", "results", "verdicts", "evaluations", "checks", "steps")
    found_nested = False
    for ck in container_keys:
        if isinstance(obj.get(ck), list):
            _extract_records_from_obj(obj[ck], out, status_fields=status_fields, summary_fields=summary_fields)
            found_nested = True
    if found_nested:
        return

    # Leaf evaluation record heuristic: contains at least one status/fallback/summary indicator
    interesting_keys = set(status_fields) | set(summary_fields) | {
        "fallback_used",
        "used_fallback",
        "degraded",
        "fallback_reason",
    }
    if any(k in obj for k in interesting_keys):
        out.append(obj)


def _record_used_fallback(rec: Dict[str, Any], status_fields: Sequence[str]) -> bool:
    if bool(rec.get("fallback_used")) or bool(rec.get("used_fallback")) or bool(rec.get("degraded")):
        return True
    if str(rec.get("fallback_reason") or "").strip():
        return True
    for sf in status_fields:
        val = str(rec.get(sf) or "").strip().lower()
        if "fallback" in val or "degraded" in val:
            return True
    return False


def _record_status(rec: Dict[str, Any], status_fields: Sequence[str]) -> str:
    for sf in status_fields:
        val = str(rec.get(sf) or "").strip()
        if val:
            return val.lower()
    return ""


def _record_has_nonempty_summary(rec: Dict[str, Any], summary_fields: Sequence[str]) -> bool:
    for sf in summary_fields:
        val = rec.get(sf)
        if isinstance(val, str) and val.strip():
            return True
    return False


def _audit_gateway_log(gateway_log_path: Path) -> Dict[str, Any]:
    if not gateway_log_path.is_file():
        return {
            "checked": True,
            "exists": False,
            "total_calls": 0,
            "policy_violations": 0,
            "sse_aborts": 0,
            "error": f"gateway_log_missing:{gateway_log_path}",
        }
    total_calls = 0
    policy_violations = 0
    sse_aborts = 0
    for line in gateway_log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            doc = json.loads(s)
        except json.JSONDecodeError:
            continue
        if doc.get("event") != "VAL_LLM_CALL":
            continue
        total_calls += 1
        if doc.get("policy_verified") is False:
            policy_violations += 1
        if doc.get("sse_midstream_abort") is True:
            sse_aborts += 1
    return {
        "checked": True,
        "exists": True,
        "total_calls": total_calls,
        "policy_violations": policy_violations,
        "sse_aborts": sse_aborts,
    }


def audit_eval_telemetry(
    eval_dir: Path,
    *,
    max_fallback_rate: float = 0.25,
    max_empty_summary_rate: float = 0.0,
    forbid_silent_fallback: bool = True,
    decisive_statuses: Iterable[str] = DEFAULT_DECISIVE_STATUSES,
    summary_fields: Sequence[str] = DEFAULT_SUMMARY_FIELDS,
    status_fields: Sequence[str] = DEFAULT_STATUS_FIELDS,
    warn_log_globs: Sequence[str] = ("*.log", "*.txt"),
    warn_regex: str = r"(?i)\b(?:warn|warning|fallback)\b",
    ignore_filename_globs: Sequence[str] = (),
    gateway_log_path: Optional[Path] = None,
    require_gateway_policy_clean: bool = True,
) -> Dict[str, Any]:
    """Audit structured evaluation artifacts fail-closed against silent fallbacks and empty summaries."""
    root = Path(eval_dir)
    violations: List[str] = []
    if not root.is_dir():
        return {
            "passed": False,
            "eval_dir": str(root),
            "violations": [f"eval_dir_not_found: {root}"],
            "metrics": {},
            "files_scanned": 0,
        }

    records: List[Dict[str, Any]] = []
    files_scanned = 0
    for fp in sorted(root.rglob("*")):
        if not fp.is_file() or any(part.startswith(".") for part in fp.relative_to(root).parts):
            continue
        if ignore_filename_globs and any(fnmatch.fnmatch(fp.name, g) for g in ignore_filename_globs):
            continue
        ext = fp.suffix.lower()
        if ext == ".json":
            files_scanned += 1
            try:
                doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
            except json.JSONDecodeError as exc:
                violations.append(f"malformed_json:{fp.relative_to(root).as_posix()}:{exc}")
                continue
            _extract_records_from_obj(doc, records, status_fields=status_fields, summary_fields=summary_fields)
        elif ext == ".jsonl":
            files_scanned += 1
            for ln in fp.read_text(encoding="utf-8", errors="replace").splitlines():
                s = ln.strip()
                if not s:
                    continue
                try:
                    doc = json.loads(s)
                except json.JSONDecodeError:
                    continue
                _extract_records_from_obj(doc, records, status_fields=status_fields, summary_fields=summary_fields)

    if not records:
        violations.append("no_evaluable_records_found (fail-closed)")

    decisive_set = {s.strip().lower() for s in decisive_statuses if s.strip()}
    total_records = len(records)
    fallback_count = 0
    decisive_count = 0
    empty_summary_count = 0

    for rec in records:
        if _record_used_fallback(rec, status_fields):
            fallback_count += 1
        st = _record_status(rec, status_fields)
        if st in decisive_set:
            decisive_count += 1
            if not _record_has_nonempty_summary(rec, summary_fields):
                empty_summary_count += 1

    fallback_rate = round(fallback_count / total_records, 6) if total_records > 0 else 0.0
    empty_summary_rate = round(empty_summary_count / decisive_count, 6) if decisive_count > 0 else 0.0

    # Scan run logs for explicit WARN / fallback lines to catch silent degradation
    warn_rx = re.compile(warn_regex)
    warn_log_matches = 0
    log_files_scanned = 0
    for pat in warn_log_globs:
        for lp in sorted(root.rglob(pat)):
            if not lp.is_file():
                continue
            log_files_scanned += 1
            text = lp.read_text(encoding="utf-8", errors="replace")
            warn_log_matches += len(warn_rx.findall(text))

    if total_records > 0 and fallback_rate > max_fallback_rate + 1e-9:
        violations.append(
            f"fallback_rate_exceeded: {fallback_count}/{total_records} ({fallback_rate:.2%}) > max {max_fallback_rate:.2%}"
        )

    if forbid_silent_fallback and fallback_count > 0 and warn_log_matches == 0:
        violations.append(
            f"silent_fallback_detected: {fallback_count} fallback record(s) with 0 WARN/fallback log lines across {log_files_scanned} log file(s)"
        )

    if decisive_count > 0 and empty_summary_rate > max_empty_summary_rate + 1e-9:
        violations.append(
            f"empty_decisive_summary_rate_exceeded: {empty_summary_count}/{decisive_count} ({empty_summary_rate:.2%}) > max {max_empty_summary_rate:.2%}"
        )

    gw_audit: Optional[Dict[str, Any]] = None
    if gateway_log_path is not None:
        gw_audit = _audit_gateway_log(Path(gateway_log_path))
        if not gw_audit.get("exists"):
            violations.append(str(gw_audit.get("error", "gateway_log_missing")))
        elif require_gateway_policy_clean and int(gw_audit.get("policy_violations", 0)) > 0:
            violations.append(
                f"gateway_policy_violations: {gw_audit['policy_violations']} call(s) failed wire policy audit"
            )

    return {
        "schema_version": "ratchetloop.telemetry_gate/v1",
        "passed": len(violations) == 0,
        "eval_dir": str(root),
        "files_scanned": files_scanned,
        "log_files_scanned": log_files_scanned,
        "metrics": {
            "total_records": total_records,
            "fallback_count": fallback_count,
            "fallback_rate": fallback_rate,
            "warn_log_matches": warn_log_matches,
            "decisive_count": decisive_count,
            "empty_summary_count": empty_summary_count,
            "empty_summary_rate": empty_summary_rate,
        },
        "gateway_audit": gw_audit,
        "violations": violations,
    }
