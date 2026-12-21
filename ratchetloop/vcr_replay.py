"""Offline Zero-Cost Fail-Closed OpenAI/SSE VCR Cassette Replay Server.

Serves recorded clean 2xx JSON/SSE responses captured by `val_gateway.py` over an
ephemeral loopback port (`127.0.0.1:0`), with ZERO external network egress and ZERO
API keys.

Design Invariants:
1. Strict Fail-Closed 4-Tier Matching:
   exact body SHA-256 -> canonical text+image digests -> canonical text+image count
   -> unambiguous prompt_cache_key+user_text. Unmatched requests ALWAYS fail closed
   with HTTP 404 (`code: "vcr_cassette_miss"`), NEVER fabricating synthetic completions.
2. Optional Wire-Level Policy Auditor: validates every replayed request against
   constitutional wire invariants (e.g., locked reasoning effort or model constraints).
3. Zero-Leakage Telemetry: emits strictly anonymized digests and counts only.
"""

from __future__ import annotations

import hashlib
import http.server
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

VCR_MISS_BODY_TEMPLATE = {
    "error": {
        "code": "vcr_cassette_miss",
        "type": "invalid_request_error",
        "message": "No matching recorded VCR cassette entry for request (strict fail-closed)",
    }
}


@dataclass(frozen=True)
class RequestSignature:
    """Canonical anonymized signature extracted from live or cassette-summarized requests."""

    body_sha256: str
    sys_sha256: str
    user_text_sha256: str
    image_count: int
    image_digests_sha256: str
    prompt_cache_key: str
    sys_len: int
    user_text_len: int


@dataclass(frozen=True)
class VCRRecord:
    """One recorded clean 2xx upstream response loaded from a cassette JSONL line."""

    record_index: int
    milestone_id: str
    profile: str
    model: str
    status_code: int
    content_type: str
    response_text: str
    signature: RequestSignature
    policy_verified: bool = True
    usage: Optional[Dict[str, Any]] = None


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def extract_request_signature_from_dict(
    req_doc: Dict[str, Any],
    *,
    body_sha256: str = "",
) -> RequestSignature:
    """Extract canonical signature from either a live OpenAI/Anthropic request or cassette summary."""
    msgs = req_doc.get("messages")
    sys_parts: list[str] = []
    user_text_parts: list[str] = []
    image_digests: list[str] = []

    if isinstance(req_doc.get("system"), str):
        sys_parts.append(req_doc["system"])

    if isinstance(msgs, list):
        for msg in msgs:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get("role") or "").strip().lower()
            content = msg.get("content")
            if role == "system":
                if isinstance(content, str):
                    sys_parts.append(content)
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and isinstance(part.get("text"), str):
                            sys_parts.append(part["text"])
            else:
                if isinstance(content, str):
                    user_text_parts.append(content)
                elif isinstance(content, list):
                    for part in content:
                        if not isinstance(part, dict):
                            continue
                        if part.get("type") == "image_url":
                            if isinstance(part.get("image_digest"), str) and part["image_digest"]:
                                image_digests.append(part["image_digest"])
                            else:
                                url_val = str((part.get("image_url") or {}).get("url", ""))
                                img_sha = hashlib.sha256(url_val.encode("utf-8")).hexdigest()[:16]
                                image_digests.append(f"sha256:{img_sha}")
                        elif isinstance(part.get("text"), str):
                            user_text_parts.append(part["text"])

    sys_joined = "\n".join(sys_parts)
    user_joined = "\n".join(user_text_parts)
    pck = str(req_doc.get("prompt_cache_key") or req_doc.get("user") or "").strip()
    return RequestSignature(
        body_sha256=body_sha256,
        sys_sha256=_sha256_hex(sys_joined),
        user_text_sha256=_sha256_hex(user_joined),
        image_count=len(image_digests),
        image_digests_sha256=_sha256_hex(",".join(image_digests)),
        prompt_cache_key=pck,
        sys_len=len(sys_joined),
        user_text_len=len(user_joined),
    )


def extract_request_signature_from_bytes(raw_body: bytes) -> RequestSignature:
    body_sha = hashlib.sha256(raw_body).hexdigest()
    try:
        doc = json.loads(raw_body.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    return extract_request_signature_from_dict(doc, body_sha256=body_sha)


def load_vcr_cassette(cassette_path: Path) -> list[VCRRecord]:
    """Load clean recorded 2xx entries from a RatchetLoop VCR cassette JSONL file."""
    if not cassette_path.is_file():
        raise FileNotFoundError(f"VCR cassette not found: {cassette_path}")
    records: list[VCRRecord] = []
    for line_no, raw_line in enumerate(cassette_path.read_text(encoding="utf-8").splitlines(), 1):
        s = raw_line.strip()
        if not s:
            continue
        doc = json.loads(s)
        status = int(doc.get("status_code") or 0)
        if not (200 <= status < 300):
            continue
        req_summary = doc.get("request_summary") if isinstance(doc.get("request_summary"), dict) else {}
        req_obj = req_summary.get("request") if isinstance(req_summary.get("request"), dict) else {}
        body_sha = str(req_summary.get("body_sha256") or "")
        sig = extract_request_signature_from_dict(req_obj, body_sha256=body_sha)
        records.append(
            VCRRecord(
                record_index=line_no,
                milestone_id=str(doc.get("milestone_id") or ""),
                profile=str(doc.get("profile") or ""),
                model=str(doc.get("model") or ""),
                status_code=status,
                content_type=str(doc.get("content_type") or "application/json"),
                response_text=str(doc.get("response_text") or ""),
                signature=sig,
                policy_verified=bool(doc.get("policy_verified", True)),
                usage=doc.get("usage") if isinstance(doc.get("usage"), dict) else None,
            )
        )
    if not records:
        raise ValueError(f"VCR cassette contains 0 clean 2xx records: {cassette_path}")
    return records


class VCRMatcher:
    """4-tier deterministic fail-closed request matcher over recorded VCR records."""

    def __init__(self, records: Sequence[VCRRecord]) -> None:
        self.records = list(records)
        self._by_body: dict[str, list[VCRRecord]] = {}
        self._by_text_img: dict[tuple[str, str, int, str], list[VCRRecord]] = {}
        self._by_text_cnt: dict[tuple[str, str, int], list[VCRRecord]] = {}
        self._by_pck_text: dict[tuple[str, str], list[VCRRecord]] = {}

        for rec in self.records:
            sig = rec.signature
            if sig.body_sha256:
                self._by_body.setdefault(sig.body_sha256, []).append(rec)
            k2 = (sig.sys_sha256, sig.user_text_sha256, sig.image_count, sig.image_digests_sha256)
            self._by_text_img.setdefault(k2, []).append(rec)
            k3 = (sig.sys_sha256, sig.user_text_sha256, sig.image_count)
            self._by_text_cnt.setdefault(k3, []).append(rec)
            if sig.prompt_cache_key:
                k4 = (sig.prompt_cache_key, sig.user_text_sha256)
                self._by_pck_text.setdefault(k4, []).append(rec)

    def match(self, sig: RequestSignature) -> Tuple[Optional[VCRRecord], str]:
        if sig.body_sha256 and sig.body_sha256 in self._by_body:
            cands = self._by_body[sig.body_sha256]
            if len(cands) == 1:
                return cands[0], "exact_body_sha256"

        k2 = (sig.sys_sha256, sig.user_text_sha256, sig.image_count, sig.image_digests_sha256)
        if k2 in self._by_text_img and len(self._by_text_img[k2]) == 1:
            return self._by_text_img[k2][0], "canonical_text_and_images"

        k3 = (sig.sys_sha256, sig.user_text_sha256, sig.image_count)
        if k3 in self._by_text_cnt and len(self._by_text_cnt[k3]) == 1:
            return self._by_text_cnt[k3][0], "canonical_text_and_image_count"

        if sig.prompt_cache_key:
            k4 = (sig.prompt_cache_key, sig.user_text_sha256)
            if k4 in self._by_pck_text and len(self._by_pck_text[k4]) == 1:
                return self._by_pck_text[k4][0], "canonical_pck_and_user_text"

        return None, "miss"


class VCRReplayServer:
    """Thread-safe ephemeral loopback (`127.0.0.1:0`) zero-cost VCR replay server."""

    def __init__(
        self,
        cassette_or_records: Path | Sequence[VCRRecord],
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        request_policy_auditor: Optional[Callable[[bytes], Tuple[bool, str]]] = None,
    ) -> None:
        if isinstance(cassette_or_records, Path):
            self.records = load_vcr_cassette(cassette_or_records)
        else:
            self.records = list(cassette_or_records)
            if not self.records:
                raise ValueError("VCRReplayServer requires at least 1 VCRRecord")
        self.matcher = VCRMatcher(self.records)
        self._host = host
        self._req_port = port
        self._policy_auditor = request_policy_auditor
        self._lock = threading.Lock()
        self._httpd: Optional[http.server.ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

        self.total_requests = 0
        self.matched_calls = 0
        self.miss_count = 0
        self.policy_violations = 0
        self.match_tier_counts: Dict[str, int] = {}
        self.served_record_indices: set[int] = set()
        self.unmatched_requests: list[Dict[str, Any]] = []

    @property
    def port(self) -> int:
        if self._httpd is None:
            raise RuntimeError("VCRReplayServer not started")
        return int(self._httpd.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://{self._host}:{self.port}"

    def handle_post(self, path: str, raw_body: bytes) -> Tuple[int, Dict[str, str], bytes]:
        policy_ok, policy_detail = (True, "none")
        if self._policy_auditor is not None:
            policy_ok, policy_detail = self._policy_auditor(raw_body)

        sig = extract_request_signature_from_bytes(raw_body)
        rec, tier = self.matcher.match(sig)

        with self._lock:
            self.total_requests += 1
            if not policy_ok:
                self.policy_violations += 1
            if rec is not None:
                self.matched_calls += 1
                self.match_tier_counts[tier] = self.match_tier_counts.get(tier, 0) + 1
                self.served_record_indices.add(rec.record_index)
            else:
                self.miss_count += 1
                self.unmatched_requests.append(
                    {
                        "path": path,
                        "body_sha256_prefix": sig.body_sha256[:16],
                        "sys_sha256_prefix": sig.sys_sha256[:16],
                        "user_text_sha256_prefix": sig.user_text_sha256[:16],
                        "image_count": sig.image_count,
                        "policy_verified": policy_ok,
                        "policy_detail": policy_detail,
                    }
                )

        if rec is None:
            return 404, {"Content-Type": "application/json"}, json.dumps(VCR_MISS_BODY_TEMPLATE).encode("utf-8")
        return rec.status_code, {"Content-Type": rec.content_type}, rec.response_text.encode("utf-8")

    def start(self) -> int:
        srv = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:  # noqa: N802
                raw_len = int(self.headers.get("Content-Length", "0") or 0)
                if raw_len > 0:
                    # Drain up to 16 MiB before responding to prevent Windows loopback TCP RST (WinError 10053)
                    raw = self.rfile.read(min(raw_len, 16 * 1024 * 1024))
                    remaining = raw_len - len(raw)
                    while remaining > 0:
                        chunk = self.rfile.read(min(remaining, 65536))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                else:
                    raw = b""
                code, hdrs, body = srv.handle_post(self.path, raw)
                self.send_response(code)
                for hk, hv in hdrs.items():
                    self.send_header(hk, hv)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _fmt: str, *_args: object) -> None:
                return

        self._httpd = http.server.ThreadingHTTPServer((self._host, self._req_port), _Handler)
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

    def __enter__(self) -> "VCRReplayServer":
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    def telemetry(self) -> Dict[str, Any]:
        """Return strictly anonymized aggregate VCR replay telemetry."""
        with self._lock:
            return {
                "schema_version": "ratchetloop.vcr_telemetry/v1",
                "external_cost": 0.0,
                "cassette_records_loaded": len(self.records),
                "total_requests": self.total_requests,
                "matched_calls": self.matched_calls,
                "miss_count": self.miss_count,
                "unique_records_served": len(self.served_record_indices),
                "policy_violations": self.policy_violations,
                "match_tier_counts": dict(self.match_tier_counts),
                "unmatched_requests": list(self.unmatched_requests),
            }
