"""Loopback Multi-Provider LLM Metering Gateway with Milestone Interlock & VCR Capture.

Security & Governance Invariants:
1. Real upstream API keys live ONLY in a gitignored local profile file and in-memory inside
   this gateway process. Target/child processes receive ephemeral `rl-gw-<profile>-<nonce>`
   tokens pointing to `http://127.0.0.1:<port>/<profile>` only.
2. Hard Milestone Interlock: refuses to start or mint nonces unless `milestone_ledger.py`
   confirms an active `VALIDATION_STARTED` `MS-XXXX` dossier on disk.
3. Strictly Independent Lifetime Caps (`allow_cross_profile_subsidy = False`): tracked
   monotonically in `memory/val_budget_ledger.json` with conservative in-flight reservation.
4. Safe Zero-Retry Budget Abort: returns HTTP `400` (`code: ratchet_budget_capped`), NEVER
   containing `quota exceeded` / `insufficient_quota` / `insufficient_balance` so client
   retry classifiers stop cleanly without retry storms.
5. Transparent SSE Streaming & Midstream Abort Detection + Automatic Anonymized VCR Capture.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import http.server
import json
import os
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

import yaml

from ratchetloop.milestone_ledger import verify_milestone_interlock
from ratchetloop.sandbox import SandboxPolicy, build_scrubbed_env

FORBIDDEN_400_SUBSTRINGS: Tuple[str, ...] = (
    "quota exceeded",
    "insufficient_quota",
    "insufficient_balance",
)

SAFE_BUDGET_CAPPED_BODY: bytes = json.dumps(
    {
        "error": {
            "code": "ratchet_budget_capped",
            "type": "invalid_request_error",
            "message": "RatchetLoop validation budget cap reached",
        }
    }
).encode("utf-8")

for _bad in FORBIDDEN_400_SUBSTRINGS:
    assert _bad not in SAFE_BUDGET_CAPPED_BODY.decode("utf-8").lower()


class BudgetCapError(RuntimeError):
    """Raised on budget ledger configuration or safety errors."""


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class ValBudgetLedger:
    """Thread-safe monotonic N-provider independent lifetime & slice budget ledger."""

    def __init__(
        self,
        ledger_path: Path,
        profile_caps: Optional[Dict[str, float]] = None,
        *,
        currency: str = "USD",
    ) -> None:
        self.ledger_path = Path(ledger_path)
        self._lock = threading.Lock()
        self._state = self._load_or_init(profile_caps, currency=currency)
        self._inflight: Dict[str, float] = {k: 0.0 for k in self._state["profiles"]}

    def _load_or_init(self, profile_caps: Optional[Dict[str, float]], *, currency: str) -> Dict[str, Any]:
        if self.ledger_path.exists():
            data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            # Register any newly configured profile without modifying existing monotonic spend,
            # and NEVER inject a phantom default 'primary' pool when opening an existing ledger with profile_caps=None.
            changed = False
            for pk, cap in (profile_caps or {}).items():
                cap_f = round(float(cap), 4)
                if pk not in data.get("profiles", {}):
                    data.setdefault("profiles", {})[pk] = {
                        "lifetime_cap": cap_f,
                        "spent": 0.0,
                        "completed_requests": 0,
                        "total_tokens": 0,
                        "exhausted": False,
                    }
                    changed = True
                else:
                    existing_cap = float(data["profiles"][pk].get("lifetime_cap", 0.0))
                    if cap_f > existing_cap + 1e-6:
                        data["profiles"][pk]["lifetime_cap"] = cap_f
                        data["profiles"][pk]["exhausted"] = float(data["profiles"][pk].get("spent", 0.0)) >= cap_f - 1e-6
                        changed = True
            if changed:
                self._persist_unlocked(data)
            return data

        init_caps = profile_caps if profile_caps else {"primary": 25.0}
        profiles_map: Dict[str, Any] = {}
        for pk, cap in init_caps.items():
            profiles_map[str(pk)] = {
                "lifetime_cap": round(float(cap), 4),
                "spent": 0.0,
                "completed_requests": 0,
                "total_tokens": 0,
                "exhausted": False,
            }

        init: Dict[str, Any] = {
            "schema_version": "ratchetloop.val_budget_ledger/v2",
            "currency": currency.upper(),
            "allow_cross_profile_subsidy": False,
            "updated_utc": _utc_now_iso(),
            "profiles": profiles_map,
            "global_freeze": False,
            "topup_audit_log": [],
            "direct_spend_log": [],
            "external_spend_attribution": {},
        }
        self._persist_unlocked(init)
        return init

    def _persist_unlocked(self, state: Dict[str, Any]) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        state["updated_utc"] = _utc_now_iso()
        all_exhausted = True
        for p in state["profiles"].values():
            p["exhausted"] = bool(p.get("exhausted")) or (float(p["spent"]) >= float(p["lifetime_cap"]) - 1e-6)
            if not p["exhausted"]:
                all_exhausted = False
        state["global_freeze"] = bool(state["profiles"]) and all_exhausted

        tmp = self.ledger_path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.ledger_path)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            snap = json.loads(json.dumps(self._state))
            for pk, p in snap["profiles"].items():
                inflight = self._inflight.get(pk, 0.0)
                p["inflight_reserved"] = round(inflight, 6)
                p["remaining"] = round(max(0.0, float(p["lifetime_cap"]) - float(p["spent"]) - inflight), 6)
            return snap

    def remaining_map(self) -> Dict[str, float]:
        snap = self.snapshot()
        return {pk: float(p["remaining"]) for pk, p in snap["profiles"].items()}

    def try_reserve(
        self,
        profile_key: str,
        reserve_cost: float,
        slice_spent_plus_inflight: float,
        slice_cap: float,
    ) -> Tuple[bool, str]:
        if reserve_cost < 0:
            raise BudgetCapError("Negative reservation disallowed")
        with self._lock:
            if profile_key not in self._state["profiles"]:
                return False, f"unknown_profile:{profile_key}"
            p = self._state["profiles"][profile_key]
            cap = float(p["lifetime_cap"])
            spent = float(p["spent"])
            inflight = self._inflight.get(profile_key, 0.0)

            if spent + inflight + reserve_cost > cap + 1e-9:
                p["exhausted"] = True
                self._persist_unlocked(self._state)
                return False, f"{profile_key}_lifetime_cap_reached"

            if slice_spent_plus_inflight + reserve_cost > slice_cap + 1e-9:
                return False, "per_iteration_slice_cap_reached"

            self._inflight[profile_key] = inflight + reserve_cost
            return True, "OK"

    def settle(
        self,
        profile_key: str,
        reserved_cost: float,
        actual_cost: float,
        actual_tokens: int,
    ) -> Dict[str, Any]:
        charge = max(0.0, float(actual_cost))
        with self._lock:
            self._inflight[profile_key] = max(0.0, self._inflight.get(profile_key, 0.0) - reserved_cost)
            p = self._state["profiles"][profile_key]
            p["spent"] = round(float(p["spent"]) + charge, 6)
            p["completed_requests"] = int(p["completed_requests"]) + 1
            p["total_tokens"] = int(p["total_tokens"]) + max(0, int(actual_tokens))
            self._persist_unlocked(self._state)
            return json.loads(json.dumps(self._state))

    def apply_authorized_topup(
        self,
        profile_key: str,
        new_lifetime_cap: float,
        authorization_note: str,
        *,
        operator: str = "user",
    ) -> Dict[str, Any]:
        """Monotonically raise a profile's lifetime cap and recompute `exhausted`/`global_freeze`."""
        note = authorization_note.strip()
        if not note:
            raise BudgetCapError("Authorized top-up requires a non-empty authorization_note")
        new_cap = round(float(new_lifetime_cap), 4)
        with self._lock:
            if profile_key not in self._state["profiles"]:
                raise BudgetCapError(f"Unknown profile for top-up: {profile_key!r}")
            p = self._state["profiles"][profile_key]
            old_cap = float(p["lifetime_cap"])
            if new_cap <= old_cap + 1e-6:
                raise BudgetCapError(
                    f"Top-up must strictly increase cap for {profile_key!r}: new={new_cap} <= current={old_cap}"
                )
            p["lifetime_cap"] = new_cap
            # Break sticky exhaustion lock when newly authorized budget exceeds spent!
            p["exhausted"] = float(p["spent"]) >= new_cap - 1e-6
            audit_entry = {
                "utc": _utc_now_iso(),
                "profile": profile_key,
                "previous_cap": old_cap,
                "new_cap": new_cap,
                "delta": round(new_cap - old_cap, 4),
                "operator": operator.strip() or "user",
                "authorization_note": note,
            }
            self._state.setdefault("topup_audit_log", []).append(audit_entry)
            self._persist_unlocked(self._state)
            snap = json.loads(json.dumps(self._state))
        return {
            "profile": profile_key,
            "previous_cap": old_cap,
            "new_cap": new_cap,
            "exhausted": snap["profiles"][profile_key]["exhausted"],
            "global_freeze": snap["global_freeze"],
            "remaining": round(max(0.0, new_cap - float(snap["profiles"][profile_key]["spent"])), 6),
            "audit_entry": audit_entry,
        }

    def record_direct_spend(
        self,
        *,
        milestone_id: str,
        profile_key: str,
        spent: float,
        total_tokens: int,
        completed_requests: int,
        evidence_ref: str,
        note: str = "",
    ) -> Dict[str, Any]:
        """Idempotently record verified direct-CLI / out-of-gateway evaluation spend."""
        charge = float(spent)
        if charge < 0.0:
            raise BudgetCapError("Direct spend cannot be negative")
        mid = milestone_id.strip()
        ev_ref = evidence_ref.strip()
        if not mid or not ev_ref:
            raise BudgetCapError("record_direct_spend requires non-empty milestone_id and evidence_ref")

        dedup_key = f"{mid}|{profile_key}|{ev_ref}"
        with self._lock:
            if profile_key not in self._state["profiles"]:
                raise BudgetCapError(f"Unknown profile for direct spend: {profile_key!r}")
            log = self._state.setdefault("direct_spend_log", [])
            for existing in log:
                if existing.get("dedup_key") == dedup_key:
                    p = self._state["profiles"][profile_key]
                    return {
                        "already_recorded": True,
                        "dedup_key": dedup_key,
                        "profile": profile_key,
                        "spent_total": float(p["spent"]),
                        "lifetime_cap": float(p["lifetime_cap"]),
                        "remaining": round(max(0.0, float(p["lifetime_cap"]) - float(p["spent"])), 6),
                    }

            p = self._state["profiles"][profile_key]
            p["spent"] = round(float(p["spent"]) + charge, 6)
            p["completed_requests"] = int(p["completed_requests"]) + max(0, int(completed_requests))
            p["total_tokens"] = int(p["total_tokens"]) + max(0, int(total_tokens))
            overrun = round(max(0.0, float(p["spent"]) - float(p["lifetime_cap"])), 6)
            if overrun > 0.0:
                p["unmetered_historical_overrun"] = overrun

            entry = {
                "utc": _utc_now_iso(),
                "dedup_key": dedup_key,
                "milestone_id": mid,
                "profile": profile_key,
                "spent": round(charge, 6),
                "total_tokens": max(0, int(total_tokens)),
                "completed_requests": max(0, int(completed_requests)),
                "evidence_ref": ev_ref,
                "note": note.strip(),
            }
            log.append(entry)
            self._persist_unlocked(self._state)
            return {
                "already_recorded": False,
                "dedup_key": dedup_key,
                "profile": profile_key,
                "spent_total": float(p["spent"]),
                "lifetime_cap": float(p["lifetime_cap"]),
                "remaining": round(max(0.0, float(p["lifetime_cap"]) - float(p["spent"])), 6),
                "overrun": overrun,
                "exhausted": bool(p["exhausted"]),
            }

    def reconcile_provider_balance(
        self,
        profile_key: str,
        provider_reported_total_spent: float,
        *,
        note: str = "",
    ) -> Dict[str, Any]:
        """Reconcile provider dashboard spend to isolate external non-RatchetLoop usage without mutating RSI spend."""
        reported = float(provider_reported_total_spent)
        if reported < 0.0:
            raise BudgetCapError("provider_reported_total_spent cannot be negative")
        with self._lock:
            if profile_key not in self._state["profiles"]:
                raise BudgetCapError(f"Unknown profile for reconciliation: {profile_key!r}")
            p = self._state["profiles"][profile_key]
            ratchet_spent = float(p["spent"])
            external_delta = round(max(0.0, reported - ratchet_spent), 6)
            record = {
                "utc": _utc_now_iso(),
                "provider_reported_total_spent": round(reported, 6),
                "ratchet_metered_spent": round(ratchet_spent, 6),
                "external_non_ratchet_spend": external_delta,
                "note": note.strip(),
            }
            self._state.setdefault("external_spend_attribution", {})[profile_key] = record
            self._persist_unlocked(self._state)
            return {"profile": profile_key, **record}


def compute_token_cost(
    rate_card: Dict[str, float],
    input_uncached_tokens: int,
    input_cached_tokens: int,
    output_and_reasoning_tokens: int,
) -> float:
    """Compute token usage cost from per-1M token rate card."""
    r_in = float(rate_card["input_uncached"])
    r_ca = float(rate_card.get("input_cached", r_in))
    r_out = float(rate_card["output_and_reasoning"])
    cost = (
        max(0, input_uncached_tokens) * r_in
        + max(0, input_cached_tokens) * r_ca
        + max(0, output_and_reasoning_tokens) * r_out
    ) / 1_000_000.0
    return round(cost, 8)


def extract_usage_from_response_bytes(raw_bytes: bytes) -> Optional[Dict[str, int]]:
    """Parse token usage from standard JSON or SSE `data:` streams (OpenAI/DeepSeek/Anthropic/Gemini)."""
    text = raw_bytes.decode("utf-8", "replace").strip()
    if not text:
        return None

    usage_obj = None
    if text.startswith("{"):
        try:
            doc = json.loads(text)
            if isinstance(doc, dict) and isinstance(doc.get("usage"), dict):
                usage_obj = doc["usage"]
        except json.JSONDecodeError:
            usage_obj = None
    else:
        for line in reversed(text.splitlines()):
            s = line.strip()
            if not s.startswith("data:"):
                continue
            payload = s[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                doc = json.loads(payload)
                if isinstance(doc, dict) and isinstance(doc.get("usage"), dict):
                    usage_obj = doc["usage"]
                    break
            except json.JSONDecodeError:
                continue

    if not usage_obj:
        return None

    prompt_total = int(usage_obj.get("prompt_tokens", usage_obj.get("input_tokens", 0)) or 0)
    cached = int(usage_obj.get("prompt_cache_hit_tokens", usage_obj.get("cache_read_input_tokens", 0)) or 0)
    if cached == 0 and isinstance(usage_obj.get("prompt_tokens_details"), dict):
        cached = int(usage_obj["prompt_tokens_details"].get("cached_tokens", 0) or 0)
    uncached = int(usage_obj.get("prompt_cache_miss_tokens", max(0, prompt_total - cached)) or 0)

    completion = int(usage_obj.get("completion_tokens", usage_obj.get("output_tokens", 0)) or 0)
    reasoning = 0
    if isinstance(usage_obj.get("completion_tokens_details"), dict):
        reasoning = int(usage_obj["completion_tokens_details"].get("reasoning_tokens", 0) or 0)
    elif "reasoning_tokens" in usage_obj:
        reasoning = int(usage_obj.get("reasoning_tokens", 0) or 0)

    thought_extra = int(usage_obj.get("thought_tokens", 0) or 0)
    out_and_reasoning = max(completion, reasoning) + (thought_extra if completion == 0 else 0)

    return {
        "input_uncached": uncached,
        "input_cached": cached,
        "output_and_reasoning": out_and_reasoning,
        "reasoning_tokens": max(reasoning, thought_extra),
        "total_tokens": uncached + cached + out_and_reasoning,
    }


def estimate_multimodal_tokens(req_body: bytes, *, default_max_output_tokens: int = 8192) -> Tuple[int, int]:
    """Estimate realistic `(input_tokens, max_output_tokens)` without base64 byte inflation."""
    est_in_tokens = max(256, len(req_body) // 3)
    max_out_tokens = default_max_output_tokens
    try:
        doc = json.loads(req_body.decode("utf-8", "replace"))
        if isinstance(doc, dict):
            mo = doc.get("max_tokens") or doc.get("max_completion_tokens")
            if isinstance(mo, int) and 0 < mo <= 131072:
                max_out_tokens = mo
            msgs = doc.get("messages")
            if isinstance(msgs, list):
                text_chars = 0
                img_count = 0
                for m in msgs:
                    if not isinstance(m, dict):
                        continue
                    content = m.get("content")
                    if isinstance(content, str):
                        text_chars += len(content)
                    elif isinstance(content, list):
                        for part in content:
                            if not isinstance(part, dict):
                                continue
                            ptype = part.get("type")
                            if ptype in ("image_url", "image", "file"):
                                img_count += 1
                            elif isinstance(part.get("text"), str):
                                text_chars += len(part["text"])
                est_in_tokens = max(256, (text_chars // 3) + img_count * 2048)
    except Exception:
        pass
    return est_in_tokens, max_out_tokens


def detect_sse_midstream_abort(
    resp_ct: str,
    resp_bytes: bytes,
    usage: Optional[Dict[str, int]],
) -> Tuple[bool, str]:
    """Detect mid-stream SSE aborts (`event: error`, JSON error chunk, or truncated stream)."""
    text = resp_bytes.decode("utf-8", "replace")
    stripped = text.lstrip()
    is_sse = (
        "text/event-stream" in (resp_ct or "").lower()
        or stripped.startswith("data:")
        or stripped.startswith("event:")
    )
    if not is_sse:
        return False, ""

    has_done = False
    saw_event_error = False
    error_code = ""
    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s:
            continue
        low = s.lower()
        if low.startswith("event:"):
            if s.split(":", 1)[1].strip().lower() == "error":
                saw_event_error = True
            continue
        if not s.startswith("data:"):
            continue
        payload = s[5:].strip()
        if payload == "[DONE]":
            has_done = True
            continue
        if not payload.startswith("{"):
            continue
        try:
            doc = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(doc, dict) and isinstance(doc.get("error"), dict):
            saw_event_error = True
            err_obj = doc["error"]
            code_val = str(err_obj.get("code") or err_obj.get("type") or "").strip()
            if code_val:
                error_code = code_val

    if saw_event_error:
        return True, f"sse_event_error:{error_code}" if error_code else "sse_event_error"
    if not has_done and usage is None:
        return True, "sse_truncated_no_done_no_usage"
    return False, ""


def anonymize_request_for_cassette(req_body: bytes) -> Dict[str, Any]:
    """Replace bulky inline base64 media blobs with SHA-256 digests while preserving prompts & body SHA."""
    body_sha = hashlib.sha256(req_body).hexdigest()
    try:
        doc = json.loads(req_body.decode("utf-8", "replace"))
    except Exception:
        return {"body_sha256": body_sha, "raw_bytes": len(req_body)}
    if not isinstance(doc, dict):
        return {"body_sha256": body_sha, "raw_bytes": len(req_body)}

    clean = dict(doc)
    image_count = 0
    msgs = doc.get("messages")
    if isinstance(msgs, list):
        clean_msgs = []
        for msg in msgs:
            if not isinstance(msg, dict):
                continue
            cm = dict(msg)
            content = msg.get("content")
            if isinstance(content, list):
                new_parts = []
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        image_count += 1
                        url_val = str((part.get("image_url") or {}).get("url", ""))
                        img_sha = hashlib.sha256(url_val.encode("utf-8")).hexdigest()[:16]
                        new_parts.append(
                            {"type": "image_url", "image_digest": f"sha256:{img_sha}", "b64_len": len(url_val)}
                        )
                    else:
                        new_parts.append(part)
                cm["content"] = new_parts
            clean_msgs.append(cm)
        clean["messages"] = clean_msgs
    return {"body_sha256": body_sha, "image_count": image_count, "request": clean}


def _request_wants_sse_stream(path: str, req_body: bytes) -> bool:
    if ":streamgeneratecontent" in path.lower():
        return True
    try:
        doc = json.loads(req_body.decode("utf-8", "replace"))
    except Exception:
        return False
    return isinstance(doc, dict) and bool(doc.get("stream"))


def _merge_no_proxy(existing: str, extra_hosts: Iterable[str]) -> str:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in list(existing.split(",")) + list(extra_hosts):
        h = raw.strip()
        if not h:
            continue
        k = h.lower()
        if k not in seen:
            seen.add(k)
            ordered.append(h)
    return ",".join(ordered)


class ValidationMeteringGateway:
    """Local loopback HTTP metering gateway enforcing milestone interlock & independent lifetime caps."""

    def __init__(
        self,
        *,
        milestone_id: str,
        milestones_dir: Path,
        profiles_yaml_path: Path,
        ledger_path: Path,
        gateway_log_path: Path,
        slice_cap: float = 5.00,
        slice_max_requests: int = 50,
        slice_max_tokens: int = 500_000,
        currency: str = "USD",
        interlock_token: Optional[str] = None,
        profile_slice_caps: Optional[Dict[str, float]] = None,
        cassette_path: Optional[Path] = None,
        cassette_paths_by_profile: Optional[Dict[str, Optional[Path]]] = None,
        isolate_profile_slice_caps: bool = False,
        bypass_system_proxy: bool = True,
        stream_sse: bool = True,
        request_policy_auditor: Optional[Callable[[bytes], Tuple[bool, str]]] = None,
    ) -> None:
        # 1. HARD CRYPTOGRAPHIC INTERLOCK: verify active MS-XXXX dossier BEFORE loading real keys!
        self.milestone_state = verify_milestone_interlock(
            milestones_dir, milestone_id, interlock_token=interlock_token
        )
        self.milestone_id = milestone_id

        if not profiles_yaml_path.is_file():
            raise BudgetCapError(f"Missing Governor-only profiles config: {profiles_yaml_path}")
        cfg = yaml.safe_load(profiles_yaml_path.read_text(encoding="utf-8"))
        if not isinstance(cfg, dict) or not isinstance(cfg.get("profiles"), dict) or not cfg["profiles"]:
            raise BudgetCapError(f"Invalid profiles config at {profiles_yaml_path}")

        self._profiles: Dict[str, Dict[str, Any]] = cfg["profiles"]
        caps: Dict[str, float] = {}
        for pk, pcfg in self._profiles.items():
            hc = pcfg.get("lifetime_hard_cap") or {}
            caps[pk] = float(hc.get("max_cost", hc.get("rmb_equivalent_max", 25.0)))

        self.currency = str(cfg.get("currency", currency)).upper()
        self.ledger = ValBudgetLedger(ledger_path, caps, currency=self.currency)
        self.gateway_log_path = Path(gateway_log_path)
        self.slice_cap = float(slice_cap)
        self.slice_max_requests = int(slice_max_requests)
        self.slice_max_tokens = int(slice_max_tokens)
        self.profile_slice_caps = dict(profile_slice_caps) if profile_slice_caps is not None else None
        self.cassette_path = Path(cassette_path) if cassette_path is not None else None
        self.cassette_paths_by_profile = (
            {str(k): (Path(v) if v is not None else None) for k, v in cassette_paths_by_profile.items()}
            if cassette_paths_by_profile is not None
            else None
        )
        self.isolate_profile_slice_caps = bool(isolate_profile_slice_caps)
        self.stream_sse = bool(stream_sse)
        self.request_policy_auditor = request_policy_auditor
        self._upstream_opener = (
            urllib.request.build_opener(urllib.request.ProxyHandler({}))
            if bypass_system_proxy
            else urllib.request.build_opener()
        )

        self._nonces: Dict[str, str] = {
            pk: f"rl-gw-{pk}-{secrets.token_hex(12)}" for pk in self._profiles
        }
        self._session_lock = threading.Lock()
        self._log_lock = threading.Lock()
        self._cassette_lock = threading.Lock()

        self.budget_capped_tripped = False
        self.trip_reason: Optional[str] = None
        self._profile_capped: Dict[str, bool] = {pk: False for pk in self._profiles}
        self._profile_trip_reasons: Dict[str, Optional[str]] = {pk: None for pk in self._profiles}
        self.session_requests = 0
        self.session_tokens = 0
        self.session_inflight = 0.0
        self.session_inflight_by_profile: Dict[str, float] = {pk: 0.0 for pk in self._profiles}
        self.session_spent_by_profile: Dict[str, float] = {pk: 0.0 for pk in self._profiles}
        self.session_tokens_by_profile: Dict[str, int] = {pk: 0 for pk in self._profiles}
        self.session_policy_violations = 0

        self._httpd: Optional[http.server.ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def port(self) -> int:
        if self._httpd is None:
            raise RuntimeError("Gateway server not started")
        return int(self._httpd.server_address[1])

    def profile_endpoint(self, profile_key: str) -> Tuple[str, str]:
        """Return `(loopback_base_url, ephemeral_nonce)` for a configured profile (ZERO real keys)."""
        if profile_key not in self._profiles:
            raise KeyError(f"Unknown profile: {profile_key}")
        return f"http://127.0.0.1:{self.port}/{profile_key}", self._nonces[profile_key]

    def build_child_env(self, env_mapping: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        """Return child environment variables containing ONLY loopback URLs & ephemeral nonces."""
        upstream_hosts = [
            urllib.parse.urlparse(str(p.get("upstream_base_url", ""))).hostname or ""
            for p in self._profiles.values()
        ]
        existing_no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
        merged_no_proxy = _merge_no_proxy(existing_no_proxy, ["127.0.0.1", "localhost", "::1", *upstream_hosts])
        env: Dict[str, str] = {"NO_PROXY": merged_no_proxy, "no_proxy": merged_no_proxy}

        for pk, pcfg in self._profiles.items():
            url, nonce = self.profile_endpoint(pk)
            upper = pk.upper()
            env[f"RATCHET_GW_{upper}_BASE_URL"] = url
            env[f"RATCHET_GW_{upper}_API_KEY"] = nonce
            env[f"RATCHET_GW_{upper}_MODEL"] = str(pcfg.get("model", ""))

        if env_mapping:
            for env_var, template in env_mapping.items():
                val = template
                for pk, pcfg in self._profiles.items():
                    url, nonce = self.profile_endpoint(pk)
                    val = val.replace(f"{{{pk}.base_url}}", url)
                    val = val.replace(f"{{{pk}.api_key}}", nonce)
                    val = val.replace(f"{{{pk}.model}}", str(pcfg.get("model", "")))
                env[env_var] = val
        return env

    def _log_event(self, payload: Dict[str, Any]) -> None:
        entry = dict(payload)
        entry["milestone_id"] = self.milestone_id
        with self._log_lock:
            entry["utc"] = _utc_now_iso()
            self.gateway_log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.gateway_log_path, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                f.flush()

    def _resolve_cassette_path(self, profile_key: str) -> Optional[Path]:
        if self.cassette_paths_by_profile is not None and profile_key in self.cassette_paths_by_profile:
            return self.cassette_paths_by_profile[profile_key]
        return self.cassette_path

    def _estimate_reservation(self, profile_key: str, req_body: bytes) -> float:
        prof = self._profiles[profile_key]
        rate = prof["rate_card_per_1m"]
        default_out = int(prof.get("default_inflight_max_output_tokens", 8192))
        est_in, max_out = estimate_multimodal_tokens(req_body, default_max_output_tokens=default_out)
        return compute_token_cost(rate, est_in, 0, max_out)

    def _route_profile(self, path: str) -> Tuple[Optional[str], str]:
        stripped = path.lstrip("/")
        if not stripped:
            return None, ""
        head, _, rest = stripped.partition("/")
        if head in self._profiles:
            return head, ("/" + rest if rest else "")
        return None, ""

    def handle_proxy_request(
        self,
        path: str,
        headers: Dict[str, str],
        body: bytes,
        *,
        on_stream_start: Optional[Callable[[int, str], None]] = None,
        on_stream_chunk: Optional[Callable[[bytes], None]] = None,
    ) -> Tuple[int, Dict[str, str], bytes]:
        profile_key, subpath = self._route_profile(path)
        if profile_key is None:
            return 404, {"Content-Type": "application/json"}, b'{"error":{"message":"unknown gateway profile route"}}'

        auth = headers.get("Authorization") or headers.get("authorization") or ""
        expected_nonce = self._nonces[profile_key]
        if auth != f"Bearer {expected_nonce}":
            return 401, {"Content-Type": "application/json"}, b'{"error":{"message":"invalid gateway nonce"}}'

        policy_ok, policy_detail = (True, "none")
        if self.request_policy_auditor is not None:
            policy_ok, policy_detail = self.request_policy_auditor(body)

        with self._session_lock:
            if not policy_ok:
                self.session_policy_violations += 1
            if self.budget_capped_tripped:
                return 400, {"Content-Type": "application/json"}, SAFE_BUDGET_CAPPED_BODY
            if self.isolate_profile_slice_caps and self._profile_capped.get(profile_key, False):
                return 400, {"Content-Type": "application/json"}, SAFE_BUDGET_CAPPED_BODY

            if self.session_requests >= self.slice_max_requests:
                self.budget_capped_tripped = True
                self.trip_reason = "slice_max_requests_reached"
                self._log_event({"event": "BUDGET_CAPPED", "profile": profile_key, "reason": self.trip_reason})
                return 400, {"Content-Type": "application/json"}, SAFE_BUDGET_CAPPED_BODY

            if self.session_tokens >= self.slice_max_tokens:
                self.budget_capped_tripped = True
                self.trip_reason = "slice_max_tokens_reached"
                self._log_event({"event": "BUDGET_CAPPED", "profile": profile_key, "reason": self.trip_reason})
                return 400, {"Content-Type": "application/json"}, SAFE_BUDGET_CAPPED_BODY

            reserve_cost = self._estimate_reservation(profile_key, body)
            if self.profile_slice_caps is not None and profile_key in self.profile_slice_caps:
                prof_cap = float(self.profile_slice_caps[profile_key])
                prof_committed = self.session_spent_by_profile[profile_key] + self.session_inflight_by_profile[profile_key]
                if prof_cap <= 0.0 or prof_committed + reserve_cost > prof_cap + 1e-9:
                    trip_reason = f"{profile_key}_slice_cap_reached"
                    if self.isolate_profile_slice_caps:
                        self._profile_capped[profile_key] = True
                        self._profile_trip_reasons[profile_key] = self._profile_trip_reasons[profile_key] or trip_reason
                    else:
                        self.budget_capped_tripped = True
                        self.trip_reason = trip_reason
                    self._log_event({"event": "BUDGET_CAPPED", "profile": profile_key, "reason": trip_reason})
                    return 400, {"Content-Type": "application/json"}, SAFE_BUDGET_CAPPED_BODY

            total_slice_committed = sum(self.session_spent_by_profile.values()) + self.session_inflight
            ok, reason = self.ledger.try_reserve(
                profile_key=profile_key,
                reserve_cost=reserve_cost,
                slice_spent_plus_inflight=total_slice_committed,
                slice_cap=self.slice_cap,
            )
            if not ok:
                if reason == "per_iteration_slice_cap_reached":
                    self.budget_capped_tripped = True
                    self.trip_reason = reason
                elif self.isolate_profile_slice_caps and reason.endswith("_lifetime_cap_reached"):
                    self._profile_capped[profile_key] = True
                    self._profile_trip_reasons[profile_key] = self._profile_trip_reasons[profile_key] or reason
                self._log_event({"event": "BUDGET_CAPPED", "profile": profile_key, "reason": reason})
                return 400, {"Content-Type": "application/json"}, SAFE_BUDGET_CAPPED_BODY

            self.session_requests += 1
            self.session_inflight += reserve_cost
            self.session_inflight_by_profile[profile_key] += reserve_cost

        prof = self._profiles[profile_key]
        upstream_base = str(prof["upstream_base_url"]).rstrip("/")
        upstream_url = upstream_base + (subpath if subpath.startswith("/") else f"/{subpath}")
        real_key = str(prof.get("api_key", ""))
        if not real_key or real_key.startswith("REPLACE_"):
            with self._session_lock:
                self.session_inflight = max(0.0, self.session_inflight - reserve_cost)
                self.session_inflight_by_profile[profile_key] = max(
                    0.0, self.session_inflight_by_profile[profile_key] - reserve_cost
                )
            self.ledger.settle(profile_key, reserve_cost, 0.0, 0)
            return 500, {"Content-Type": "application/json"}, b'{"error":{"message":"unconfigured upstream api_key"}}'

        out_headers = {
            "Content-Type": headers.get("Content-Type", "application/json"),
            "Authorization": f"Bearer {real_key}",
            "User-Agent": "RatchetLoop-Gateway/0.2",
        }
        t0 = time.monotonic()
        status_code = 502
        resp_bytes = b""
        resp_ct = "application/json"
        streamed = False
        client_disconnected = False
        ttft_ms: Optional[float] = None
        stream_read_error = ""
        streamed_chunks: list[bytes] = []

        try:
            req = urllib.request.Request(upstream_url, data=body, headers=out_headers, method="POST")
            with self._upstream_opener.open(req, timeout=300) as resp:
                status_code = resp.getcode()
                resp_ct = resp.headers.get("Content-Type", "application/json")
                can_stream = (
                    self.stream_sse
                    and on_stream_start is not None
                    and on_stream_chunk is not None
                    and 200 <= status_code < 300
                    and "text/event-stream" in resp_ct.lower()
                    and _request_wants_sse_stream(path, body)
                )
                if can_stream:
                    streamed = True
                    on_stream_start(status_code, resp_ct)
                    while True:
                        line = resp.readline()
                        if not line:
                            break
                        if ttft_ms is None:
                            stripped_line = line.strip()
                            if stripped_line.startswith(b"data:") and stripped_line[5:].strip() not in (b"", b"[DONE]"):
                                ttft_ms = round((time.monotonic() - t0) * 1000.0, 1)
                        streamed_chunks.append(line)
                        if not client_disconnected:
                            try:
                                on_stream_chunk(line)
                            except (BrokenPipeError, ConnectionResetError, OSError):
                                client_disconnected = True
                    resp_bytes = b"".join(streamed_chunks)
                else:
                    resp_bytes = resp.read()
        except urllib.error.HTTPError as e:
            status_code = e.code
            resp_ct = e.headers.get("Content-Type", "application/json") if e.headers else "application/json"
            resp_bytes = e.read() if e.fp else b""
        except Exception as e:
            if streamed:
                resp_bytes = b"".join(streamed_chunks)
                stream_read_error = f"upstream_stream_read_error:{type(e).__name__}"
            else:
                status_code = 502
                resp_bytes = json.dumps(
                    {"error": {"message": f"upstream transport error: {type(e).__name__}"}}
                ).encode("utf-8")

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
        usage = extract_usage_from_response_bytes(resp_bytes)
        sse_abort = False
        sse_abort_reason = ""
        if stream_read_error:
            sse_abort = True
            sse_abort_reason = stream_read_error
        elif 200 <= status_code < 300:
            sse_abort, sse_abort_reason = detect_sse_midstream_abort(resp_ct, resp_bytes, usage)

        if usage is not None:
            actual_cost = compute_token_cost(
                prof["rate_card_per_1m"],
                usage["input_uncached"],
                usage["input_cached"],
                usage["output_and_reasoning"],
            )
            actual_tok = usage["total_tokens"]
        elif 200 <= status_code < 300:
            actual_cost = reserve_cost
            est_in, _ = estimate_multimodal_tokens(body)
            actual_tok = est_in
        else:
            actual_cost = 0.0
            actual_tok = 0

        self.ledger.settle(profile_key, reserve_cost, actual_cost, actual_tok)
        with self._session_lock:
            self.session_inflight = max(0.0, self.session_inflight - reserve_cost)
            self.session_inflight_by_profile[profile_key] = max(
                0.0, self.session_inflight_by_profile[profile_key] - reserve_cost
            )
            self.session_spent_by_profile[profile_key] = round(
                self.session_spent_by_profile[profile_key] + actual_cost, 6
            )
            self.session_tokens_by_profile[profile_key] += actual_tok
            self.session_tokens += actual_tok

        out_status = 502 if sse_abort else status_code
        log_payload: Dict[str, Any] = {
            "event": "VAL_LLM_CALL",
            "profile": profile_key,
            "model": prof.get("model", ""),
            "status_code": out_status,
            "wire_req_bytes": len(body),
            "elapsed_ms": elapsed_ms,
            "usage": usage,
            "charged": actual_cost,
            "currency": self.currency,
            "policy_verified": policy_ok,
            "policy_detail": policy_detail,
        }
        if streamed:
            log_payload["streamed_sse"] = True
        if ttft_ms is not None:
            log_payload["ttft_ms"] = ttft_ms
        if sse_abort:
            log_payload["sse_midstream_abort"] = True
            log_payload["sse_abort_reason"] = sse_abort_reason
        self._log_event(log_payload)

        if sse_abort:
            abort_err = {
                "error": {
                    "code": "upstream_sse_abort",
                    "type": "upstream_error",
                    "message": f"Upstream SSE stream aborted mid-response ({sse_abort_reason})",
                }
            }
            if streamed:
                if not client_disconnected and on_stream_chunk is not None and b"event: error" not in resp_bytes.lower():
                    try:
                        on_stream_chunk(f"event: error\ndata: {json.dumps(abort_err)}\n\n".encode("utf-8"))
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                return status_code, {"Content-Type": resp_ct, "X-Ratchet-Streamed": "1"}, b""
            return 502, {"Content-Type": "application/json"}, json.dumps(abort_err).encode("utf-8")

        if self._resolve_cassette_path(profile_key) is not None and 200 <= status_code < 300:
            self._append_cassette_record(
                profile_key,
                str(prof.get("model", "")),
                status_code,
                resp_ct,
                body,
                resp_bytes,
                usage,
                policy_ok,
                ttft_ms=ttft_ms,
                elapsed_ms=elapsed_ms,
            )

        if streamed:
            return status_code, {"Content-Type": resp_ct, "X-Ratchet-Streamed": "1"}, b""
        return status_code, {"Content-Type": resp_ct}, resp_bytes

    def _append_cassette_record(
        self,
        profile_key: str,
        model: str,
        status_code: int,
        resp_ct: str,
        req_body: bytes,
        resp_bytes: bytes,
        usage: Optional[Dict[str, int]],
        policy_ok: bool,
        *,
        ttft_ms: Optional[float] = None,
        elapsed_ms: Optional[float] = None,
    ) -> None:
        target_path = self._resolve_cassette_path(profile_key)
        if target_path is None:
            return
        try:
            rec: Dict[str, Any] = {
                "schema_version": "ratchetloop.vcr_cassette_record/v1",
                "utc": _utc_now_iso(),
                "milestone_id": self.milestone_id,
                "profile": profile_key,
                "model": model,
                "status_code": status_code,
                "content_type": resp_ct,
                "policy_verified": policy_ok,
                "usage": usage,
                "request_summary": anonymize_request_for_cassette(req_body),
                "response_text": resp_bytes.decode("utf-8", "replace"),
            }
            if ttft_ms is not None:
                rec["ttft_ms"] = ttft_ms
            if elapsed_ms is not None:
                rec["elapsed_ms"] = elapsed_ms
            with self._cassette_lock:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                with open(target_path, "a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    f.flush()
        except Exception:
            return

    def start(self, host: str = "127.0.0.1", port: int = 0) -> int:
        gw = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw_body = self.rfile.read(length) if length > 0 else b""
                hdr_dict = {k: v for k, v in self.headers.items()}
                stream_started = False

                def _on_stream_start(code: int, ct: str) -> None:
                    nonlocal stream_started
                    stream_started = True
                    self.send_response(code)
                    self.send_header("Content-Type", ct)
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.end_headers()

                def _on_stream_chunk(chunk: bytes) -> None:
                    self.wfile.write(chunk)
                    self.wfile.flush()

                code, resp_hdrs, resp_body = gw.handle_proxy_request(
                    self.path,
                    hdr_dict,
                    raw_body,
                    on_stream_start=_on_stream_start,
                    on_stream_chunk=_on_stream_chunk,
                )
                if not stream_started:
                    self.send_response(code)
                    for hk, hv in resp_hdrs.items():
                        self.send_header(hk, hv)
                    self.send_header("Content-Length", str(len(resp_body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(resp_body)

            def log_message(self, _format: str, *_args: object) -> None:
                return

        self._httpd = http.server.ThreadingHTTPServer((host, port), _Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def __enter__(self) -> "ValidationMeteringGateway":
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()


def load_canonical_profile_caps(rate_card_path: Path) -> Dict[str, float]:
    """Read authoritative per-profile lifetime caps from `constitution/rate_card.yaml`."""
    if not rate_card_path.is_file():
        return {}
    raw = yaml.safe_load(rate_card_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    profiles = raw.get("profiles")
    if not isinstance(profiles, dict):
        return {}
    caps: Dict[str, float] = {}
    for pk, cfg in profiles.items():
        if not isinstance(cfg, dict):
            continue
        hc = cfg.get("lifetime_hard_cap")
        val = None
        if isinstance(hc, dict):
            val = hc.get("max_cost", hc.get("rmb_equivalent_max"))
        if val is None:
            val = cfg.get("lifetime_cap")
        if val is not None:
            caps[str(pk)] = float(val)
    return caps


def run_command_through_gateway(
    command: Iterable[str],
    *,
    milestone_id: str,
    milestones_dir: Path,
    profiles_yaml_path: Path,
    ledger_path: Path,
    gateway_log_path: Path,
    cwd: Optional[Path] = None,
    slice_cap: float = 5.00,
    slice_max_requests: int = 100,
    slice_max_tokens: int = 1_000_000,
    interlock_token: Optional[str] = None,
    cassette_path: Optional[Path] = None,
    env_mapping: Optional[Dict[str, str]] = None,
    sandbox_policy: Optional[SandboxPolicy] = None,
    sandbox_gitconfig: Optional[Path] = None,
    timeout_sec: int = 900,
    request_policy_auditor: Optional[Callable[[bytes], Tuple[bool, str]]] = None,
) -> Dict[str, Any]:
    """Execute a child command inside a scrubbed env wired exclusively to a metered gateway."""
    cmd_list = [str(c) for c in command]
    if not cmd_list:
        raise BudgetCapError("run_command_through_gateway requires a non-empty command")

    t0 = time.monotonic()
    with ValidationMeteringGateway(
        milestone_id=milestone_id,
        milestones_dir=milestones_dir,
        profiles_yaml_path=profiles_yaml_path,
        ledger_path=ledger_path,
        gateway_log_path=gateway_log_path,
        slice_cap=slice_cap,
        slice_max_requests=slice_max_requests,
        slice_max_tokens=slice_max_tokens,
        interlock_token=interlock_token,
        cassette_path=cassette_path,
        request_policy_auditor=request_policy_auditor,
    ) as gw:
        env = build_scrubbed_env(sandbox_gitconfig=sandbox_gitconfig, policy=sandbox_policy)
        env.update(gw.build_child_env(env_mapping=env_mapping))
        try:
            proc = subprocess.run(
                cmd_list,
                cwd=str(cwd) if cwd is not None else None,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                check=False,
            )
            exit_code = proc.returncode
            stdout_tail = proc.stdout.splitlines()[-25:]
            stderr_tail = proc.stderr.splitlines()[-25:]
        except subprocess.TimeoutExpired as exc:
            exit_code = 124
            out_s = exc.stdout if isinstance(exc.stdout, str) else ""
            err_s = exc.stderr if isinstance(exc.stderr, str) else ""
            stdout_tail = out_s.splitlines()[-25:]
            stderr_tail = [f"TIMEOUT after {timeout_sec}s", *err_s.splitlines()[-24:]]

        return {
            "milestone_id": milestone_id,
            "command": cmd_list,
            "exit_code": exit_code,
            "elapsed_sec": round(time.monotonic() - t0, 3),
            "session_requests": gw.session_requests,
            "session_tokens": gw.session_tokens,
            "session_spent_by_profile": dict(gw.session_spent_by_profile),
            "session_tokens_by_profile": dict(gw.session_tokens_by_profile),
            "budget_capped_tripped": gw.budget_capped_tripped,
            "trip_reason": gw.trip_reason,
            "policy_violations": gw.session_policy_violations,
            "cassette_path": str(cassette_path) if cassette_path is not None else None,
            "ledger_remaining": gw.ledger.remaining_map(),
            "stdout_tail": stdout_tail,
            "stderr_tail": stderr_tail,
        }
