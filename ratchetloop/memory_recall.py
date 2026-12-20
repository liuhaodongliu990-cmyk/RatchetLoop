"""4-Tier Long-Horizon Institutional Memory SQLite WAL+FTS5 Indexer & <4 KB Recall Engine.

Tracks lightweight Git-versioned text across 4 tiers:
- L1 (Authoritative): ADRs (`decisions_adr.jsonl`), Entity Cards (`entity_cards/*.md`), RFCs (`rfcs/*.md`)
- L2 (Episodic): Failed-experiment Graveyard (`graveyard.jsonl`), Milestones (`milestones/milestones.jsonl`),
                 Wave Plans (`plans/*.md`), Retrospectives (`retrospectives/*.md`)
- L3 (Session Continuity): Phase Handoffs (`handoffs/*.md`)
- L4 (Disk-Only, Gitignored): Ephemeral patches/logs (`runs/`), rebuilt index (`memory_index.sqlite`)

Automatically flags recalled memory items with `[STALE-CHECK-REQUIRED]` whenever referenced
target-repo files have changed since the item's `valid_at_commit_sha`.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

MAX_MEMORY_BRIEF_BYTES = 4000
TOKEN_EXTRACT_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]{2,}")
FILE_EXTS_FOR_STALENESS = (
    ".py", ".go", ".rs", ".ts", ".tsx", ".js", ".jsx", ".java", ".kt", ".c", ".cc", ".cpp", ".h", ".yaml", ".yml", ".json", ".toml", ".sql"
)


def _connect_fts_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memory_docs (
            doc_id TEXT PRIMARY KEY,
            tier TEXT NOT NULL,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            title TEXT NOT NULL,
            refs_text TEXT NOT NULL,
            valid_at_sha TEXT NOT NULL,
            summary TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
            doc_id UNINDEXED,
            kind,
            title,
            refs_text,
            summary,
            tokenize='unicode61'
        );
        """
    )
    return conn


def rebuild_memory_index(
    memory_dir: Path,
    *,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Deterministically rebuild `.gitignore`d `memory_index.sqlite` in <1s from Git-tracked text."""
    t0 = time.monotonic()
    idx_path = (memory_dir / "memory_index.sqlite") if db_path is None else Path(db_path)
    conn = _connect_fts_db(idx_path)
    counts: Dict[str, int] = {
        "adr": 0,
        "entity_card": 0,
        "graveyard": 0,
        "milestone": 0,
        "plan": 0,
        "retrospective": 0,
        "handoff": 0,
        "rfc": 0,
    }
    rows_to_insert: List[tuple[str, str, str, str, str, str, str, str]] = []

    # 1. L1 ADRs (`memory/decisions_adr.jsonl`)
    adr_path = memory_dir / "decisions_adr.jsonl"
    if adr_path.is_file():
        for line in adr_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            doc_id = str(obj.get("id") or obj.get("adr_id") or f"ADR-{counts['adr'] + 1}")
            status = str(obj.get("status", "active"))
            cluster = str(obj.get("root_cause_cluster", "")).strip()
            title = f"{doc_id}: {obj.get('title', '')}" + (f" [{cluster}]" if cluster else "")
            enf = obj.get("enforcement") if isinstance(obj.get("enforcement"), dict) else {}
            refs_list = list(enf.get("refs", [])) + list(obj.get("touched_symbols", [])) + list(obj.get("touched_files", []))
            refs_text = " ".join(str(x) for x in refs_list)
            valid_sha = str(obj.get("valid_at_commit_sha", ""))
            if not valid_sha:
                for r in refs_list:
                    if re.fullmatch(r"[0-9a-f]{7,40}", str(r)):
                        valid_sha = str(r)
                        break
            summary = f"{obj.get('decision', '')} Rationale: {obj.get('rationale', '')}".strip()
            rows_to_insert.append((doc_id, "L1", "adr", status, title.strip(), refs_text, valid_sha, summary))
            counts["adr"] += 1

    # 2. L1 Entity Cards (`memory/entity_cards/*.md`)
    ec_dir = memory_dir / "entity_cards"
    if ec_dir.is_dir():
        for md_file in sorted(ec_dir.glob("*.md")):
            text = md_file.read_text(encoding="utf-8")
            first_heading = next(
                (ln.lstrip("# ").strip() for ln in text.splitlines() if ln.strip().startswith("#")),
                md_file.stem,
            )
            compact = " ".join(ln.strip() for ln in text.splitlines() if ln.strip())[:700]
            rows_to_insert.append((f"CARD:{md_file.stem}", "L1", "entity_card", "active", first_heading, md_file.stem, "", compact))
            counts["entity_card"] += 1

    # 3. L2 Graveyard (`memory/graveyard.jsonl`)
    grav_path = memory_dir / "graveyard.jsonl"
    if grav_path.is_file():
        for idx, line in enumerate(grav_path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            obj = json.loads(line)
            doc_id = str(obj.get("id") or f"GRAVE-{idx:04d}")
            status = str(obj.get("status", "active"))
            title = str(obj.get("hypothesis") or obj.get("title") or doc_id)
            refs = " ".join(str(x) for x in list(obj.get("touched_files", [])) + list(obj.get("touched_symbols", [])))
            valid_sha = str(obj.get("valid_at_commit_sha") or obj.get("base_sha") or "")
            summary = f"Failure({obj.get('failure_stage', 'unknown')}): {obj.get('root_cause', obj.get('reason', ''))}"
            rows_to_insert.append((doc_id, "L2", "graveyard", status, title, refs, valid_sha, summary))
            counts["graveyard"] += 1

    # 4. L2 Milestones (`memory/milestones/milestones.jsonl`)
    ms_jsonl = memory_dir / "milestones" / "milestones.jsonl"
    if ms_jsonl.is_file():
        ms_map: Dict[str, Dict[str, Any]] = {}
        for line in ms_jsonl.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            mid = str(obj.get("milestone_id", ""))
            if mid:
                ms_map.setdefault(mid, {}).update(obj)
        for mid, st in sorted(ms_map.items()):
            verdict = str(st.get("final_verdict") or st.get("status", ""))
            refs = " ".join(str(x) for x in st.get("touched_files", []))
            summary = f"Tier={st.get('update_tier')} Verdict={verdict} RootCause={st.get('root_cause_chain', '')}"
            rows_to_insert.append(
                (mid, "L2", "milestone", verdict, f"{mid} ({st.get('track', '')})", refs, str(st.get("base_sha", "")), summary)
            )
            counts["milestone"] += 1

    # 5. L1 RFCs, L2 Plans & Retrospectives, L3 Handoffs
    for sub_name, kind, tier in (
        ("rfcs", "rfc", "L1"),
        ("plans", "plan", "L2"),
        ("retrospectives", "retrospective", "L2"),
        ("handoffs", "handoff", "L3"),
    ):
        d = memory_dir / sub_name
        if d.is_dir():
            for md_file in sorted(d.glob("*.md")):
                text = md_file.read_text(encoding="utf-8")
                heading = next(
                    (ln.lstrip("# ").strip() for ln in text.splitlines() if ln.strip().startswith("#")),
                    md_file.stem,
                )
                compact = " ".join(ln.strip() for ln in text.splitlines() if ln.strip())[:600]
                rows_to_insert.append((f"{kind.upper()}:{md_file.stem}", tier, kind, "active", heading, md_file.stem, "", compact))
                counts[kind] += 1

    with conn:
        conn.execute("DELETE FROM memory_docs;")
        conn.execute("DELETE FROM memory_fts;")
        for row in rows_to_insert:
            conn.execute(
                "INSERT INTO memory_docs (doc_id, tier, kind, status, title, refs_text, valid_at_sha, summary) VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
                row,
            )
            conn.execute(
                "INSERT INTO memory_fts (doc_id, kind, title, refs_text, summary) VALUES (?, ?, ?, ?, ?);",
                (row[0], row[2], row[4], row[5], row[7]),
            )
    conn.close()
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {"db_path": str(idx_path), "total_indexed": len(rows_to_insert), "counts": counts, "elapsed_ms": elapsed_ms}


def _check_staleness(valid_at_sha: str, refs_text: str, target_repo: Optional[Path]) -> bool:
    """Return True if referenced target-repo files changed since `valid_at_sha`."""
    if not valid_at_sha or target_repo is None or not (target_repo / ".git").exists():
        return False
    file_candidates = [
        tok.split(":")[0]
        for tok in refs_text.split()
        if ("/" in tok or tok.endswith(FILE_EXTS_FOR_STALENESS))
    ]
    if not file_candidates:
        return False
    res = subprocess.run(
        ["git", "-C", str(target_repo), "diff", "--name-only", f"{valid_at_sha}..HEAD", "--"] + file_candidates[:8],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return False
    return bool(res.stdout.strip())


def _budget_header_line(budget_ledger_path: Optional[Path]) -> str:
    if budget_ledger_path is None or not budget_ledger_path.is_file():
        return "- **Validation Budget**: `uninitialized`"
    try:
        data = json.loads(budget_ledger_path.read_text(encoding="utf-8"))
        cur = str(data.get("currency", "USD"))
        parts = []
        for pk, p in sorted((data.get("profiles") or {}).items()):
            cap = float(p.get("lifetime_cap", 0.0))
            spent = float(p.get("spent", 0.0))
            rem = max(0.0, cap - spent)
            parts.append(f"`{pk}={rem:.2f}/{cap:.2f} {cur}`")
        return f"- **Validation Budget**: {' | '.join(parts)} | `freeze={bool(data.get('global_freeze'))}`"
    except Exception:
        return "- **Validation Budget**: `unreadable`"


def build_memory_brief(
    query_terms: Sequence[str],
    memory_dir: Path,
    *,
    db_path: Optional[Path] = None,
    target_repo: Optional[Path] = None,
    budget_ledger_path: Optional[Path] = None,
    max_bytes: int = MAX_MEMORY_BRIEF_BYTES,
) -> Dict[str, Any]:
    """Deterministically recall relevant ADRs, Entity Cards, and Graveyard lessons under `<4 KB`."""
    idx_path = (memory_dir / "memory_index.sqlite") if db_path is None else Path(db_path)
    if not idx_path.is_file():
        rebuild_memory_index(memory_dir=memory_dir, db_path=idx_path)

    tokens: List[str] = []
    seen_tok: set[str] = set()
    for raw in query_terms:
        for tok in TOKEN_EXTRACT_RE.findall(raw):
            low = tok.lower()
            if len(tok) >= 2 and low not in seen_tok:
                seen_tok.add(low)
                tokens.append(tok)

    conn = _connect_fts_db(idx_path)
    matched_rows: List[sqlite3.Row] = []
    if tokens:
        fts_query = " OR ".join(f'"{t}"' for t in tokens[:16])
        cur = conn.execute(
            """
            SELECT d.*
            FROM memory_fts
            JOIN memory_docs d ON d.doc_id = memory_fts.doc_id
            WHERE memory_fts MATCH ?
            ORDER BY bm25(memory_fts)
            LIMIT 12;
            """,
            (fts_query,),
        )
        matched_rows = list(cur.fetchall())

    if not any(r["kind"] == "adr" for r in matched_rows):
        cur_adr = conn.execute(
            "SELECT * FROM memory_docs WHERE kind = 'adr' AND status IN ('active', 'accepted') LIMIT 3;"
        )
        matched_rows = list(cur_adr.fetchall()) + matched_rows
    conn.close()

    lines = [
        "## RatchetLoop Pre-Flight MemoryBrief (Deterministic FTS5 Recall)",
        _budget_header_line(budget_ledger_path),
    ]
    recalled_ids: List[str] = []
    stale_flagged_ids: List[str] = []
    seen: set[str] = set()

    for row in matched_rows:
        did = str(row["doc_id"])
        if did in seen:
            continue
        seen.add(did)
        is_stale = _check_staleness(str(row["valid_at_sha"]), str(row["refs_text"]), target_repo)
        stale_tag = " **[STALE-CHECK-REQUIRED]**" if is_stale else ""
        entry = f"- **[{str(row['kind']).upper()}] {row['title']}**{stale_tag}: {str(row['summary'])[:280]}"
        candidate = "\n".join(lines + [entry]) + "\n"
        if len(candidate.encode("utf-8")) > max_bytes:
            break
        lines.append(entry)
        recalled_ids.append(did)
        if is_stale:
            stale_flagged_ids.append(did)

    brief_md = "\n".join(lines) + "\n"
    encoded = brief_md.encode("utf-8")
    if len(encoded) > max_bytes:
        brief_md = encoded[: max_bytes - 4].decode("utf-8", "ignore") + "...\n"
        encoded = brief_md.encode("utf-8")

    return {
        "brief_markdown": brief_md,
        "byte_length": len(encoded),
        "max_bytes": max_bytes,
        "recalled_ids": recalled_ids,
        "stale_flagged_ids": stale_flagged_ids,
    }
