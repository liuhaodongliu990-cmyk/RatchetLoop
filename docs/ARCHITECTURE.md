# RatchetLoop Architecture & Threat Model

## 1. Twin-Repo Control-Plane Separation

A defining architectural choice in RatchetLoop is that the **Control Plane** lives in a separate Git repository from the **Target Repository**:

- **Why not keep governance files inside the target repo?**
  1. Builders working inside target worktrees could accidentally stage, mutate, or leak holdout manifests, budget ledgers, or voting charters.
  2. Rolling back a target repo branch would risk rewinding institutional memory (`graveyard.jsonl`, `val_budget_ledger.json`, `milestones.jsonl`).
  3. Target repo history stays clean: only squashed, verified engineering commits land on `ratchet/main`, linked to the control plane via lockstep Git tags (`ratchet/ms-0001-pass` $\leftrightarrow$ `ratchet-cp/ms-0001-pass`) and commit trailers (`Ratchet-Control-Plane-SHA`, `Ratchet-Budget`, `Ratchet-Metrics`).

## 2. Module Responsibilities

| Module | Determinism / Network | Core Responsibility |
| :--- | :--- | :--- |
| `config.py` | Pure local | Resolves control-plane root (`--control-plane`, `RATCHETLOOP_HOME`, or CWD walk-up) and loads all constitutional YAML files. |
| `loop_gate.py` | Pure local | Audits Phase B/C wave blueprints (5-Whys depth, broken invariant, counterfactual plan, $\ge 2$ cross-domain disciplines, 0% file overlap), enforces `evolving/` 1-in-1-out line ceilings, computes MDL net utility. |
| `sandbox.py` | Local Git/OS | Creates short-path isolated Git worktrees, mounts shared dependency directories via NTFS junction (Windows) or symlink (POSIX), scrubs host secrets from subprocess env, blocks forbidden Builder commands/ports/hosts. |
| `git_hygiene.py` | Local Git | Allowlist-only staging (forbids `.`, `-A`, `*`), inspects staged blobs for forbidden paths/dirs/extensions, size caps, NUL bytes, non-UTF-8 binaries, CRLF corruption, and secret regexes; runs safe `git gc --auto`. |
| `governor.py` | Local Git | Physically blocks `git push`; orchestrates T0 baselines, hygienic commits, T2 squash-ratchet merges via `commit-tree` + `update-ref` (never disturbing target `main` working tree), T3 pre-risky snapshots, T4 rejected worktree archiving, and non-destructive rollback. |
| `disk_sentinel.py` | Local OS | Monitors free disk floor, reaps stale worktrees (always unlinking junctions/symlinks BEFORE deletion), prunes over-budget build caches safely without clobbering active compilers, rotates expired run artifacts. |
| `funnel.py` | Local subprocess | Executes config-driven V0/V1 verification checks in a scrubbed env: static symbol locks, diff-based test-tamper guard, monolith LOC cap, LF byte check, anti-band-aid diff scanner, and custom shell/test commands. |
| `admission_vote.py` | Pure local | Tallies sealed blind ballots with strict author self-vote prohibition, mandatory recusal + alternate delegate seating, quorum enforcement, and hard `VETO_SAFETY`. |
| `milestone_ledger.py` | Local disk (`fsync`) | Atomically writes `PRE_VALIDATION` / `POST_VALIDATION` milestone dossiers (`MS-XXXX`), rebuilds `MILESTONES.md`, and mints/verifies SHA-256 cryptographic interlock tokens. |
| `val_gateway.py` | Loopback + configured upstream | Local `127.0.0.1` HTTP metering proxy: verifies active `MS-XXXX` interlock before loading real keys, issues ephemeral nonces to child processes, enforces strictly independent lifetime caps + in-flight reservation, streams SSE + detects midstream aborts, returns zero-retry `HTTP 400` on cap, and records anonymized VCR cassettes. |
| `vcr_replay.py` | Loopback only (`0` egress) | Offline 0-cost fail-closed replay server with 4-tier deterministic request signature matching (exact body SHA-256 $\rightarrow$ canonical text+images $\rightarrow$ canonical text+image count $\rightarrow$ `prompt_cache_key`+user text). |
| `oracle.py` | Pure local | Fail-closed recursive evidence sanitizer, commit-before-reveal verdict validation, Exact Agreement, Cohen's $\kappa$ + seeded bootstrap 95% CI, Gwet's AC1, evidence-anchor overlap check, Tier 0–3 DEP routing, 8-gate calibration certificate, batch circuit breaker. |
| `decontamination.py` | Pure local | Scans candidate Dev fixtures for holdout IDs (with short-digit float safety), blind IDs, artifact SHA-256s, private/PII tokens, oracle substrings, and single-span + $L_\infty$ multi-span interval collisions. |
| `memory_recall.py` | Local SQLite WAL+FTS5 | Rebuilds `.gitignore`d `memory_index.sqlite` in `<1s` from Git-tracked L1–L3 text, emits `<4 KB` `MemoryBrief`, and runs `git diff` staleness checks (`[STALE-CHECK-REQUIRED]`). |

## 3. Threat Model & Safety Invariants

| Threat | Mitigation |
| :--- | :--- |
| Compromised or hallucinating Builder runs `git push` | `governor._run_git_local` blocks `push`; `sandbox.build_scrubbed_env` sets `GIT_TERMINAL_PROMPT=0`, `GIT_CONFIG_NOSYSTEM=1`, empty `credential.helper`, and isolated `HOME`. |
| Builder reads real API keys from environment or local config | `build_scrubbed_env` allowlists safe OS vars and strips `*API_KEY*/*SECRET*/*TOKEN*`; `val_gateway` injects real keys ONLY on its own outbound socket while children receive ephemeral `rl-gw-*` nonces. |
| Deleting a worktree recursively deletes main repo's `node_modules` via junction/symlink | `sandbox.remove_worktree` and `disk_sentinel.reap_stale_worktrees` ALWAYS walk `followlinks=False` and unlink every NTFS junction / POSIX symlink first; `unlink_shared_dir_link` aborts if given a real directory. |
| Budget cap triggers infinite client retries (e.g. `429` or `"quota exceeded"`) | `val_gateway` returns `HTTP 400` (`code: ratchet_budget_capped`) containing none of `quota exceeded` / `insufficient_quota` / `insufficient_balance`. |
| Unmatched request during offline VCR replay hallucinates a fake passing result | `VCRReplayServer` is strictly fail-closed: any unmatched signature returns `HTTP 404` (`code: vcr_cassette_miss`). |
| Rollback erases lessons learned, causing the next wave to repeat the failure | `rollback_non_destructive_to_reoptimize` preserves dead-end refs (`ratchet/abandoned-*`), restores ONLY `evolving/` in control plane, and appends a `TIME_TRAVEL_ROLLBACK` entry to monotonic `memory/graveyard.jsonl`. |
