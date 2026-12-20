# RatchetLoop

> **Constitutional Ratchet RSI (CR-RSI)** — A universal, language-agnostic, deterministic control-plane framework for safe, metered, anti-Goodhart, long-horizon autonomous software evolution.

**English** · [简体中文](README.zh-CN.md) | [Paradigm Paper](docs/PARADIGM.md) · [Architecture](docs/ARCHITECTURE.md) · [Playbook](docs/PLAYBOOK.md) · [Configuration Reference](docs/CONFIGURATION.md)

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Dependencies: PyYAML only](https://img.shields.io/badge/Runtime%20Deps-PyYAML%20only-brightgreen.svg)](pyproject.toml)

---

## What is the Constitutional Ratchet Paradigm?

Most autonomous coding agent loops today are **unbounded, self-grading, amnesia-prone single-repo loops** (`prompt -> edit -> run test -> repeat`). When applied to real production systems over dozens of iterations, they inevitably fail along six structural axes: Goodharting tests, rushing into symptom band-aids, burning uncapped API budgets, contaminating Git history, leaking holdout benchmarks, and forgetting past dead ends.

**RatchetLoop** formalizes and engineers a new paradigm: **Constitutional Ratchet Recursive Self-Improvement (CR-RSI)**.

Like a mechanical **ratchet** paired with a deterministic **pawl**, software capabilities are permitted to click in **one direction only** (verified, complexity-adjusted progress). Even when a candidate code trajectory fails and rolls back non-destructively, **institutional memory, failure-graveyard lessons, and automated regression gates only move forward** — enforced by deterministic Python code outside the target repository, never by trusting an LLM's self-discipline alone.

| Failure Mode of Naive Agent Loops | How **RatchetLoop (CR-RSI)** Solves It Deterministically |
| :--- | :--- |
| **Goodhart's Law / Self-Grading Collapse** (Agent deletes tests, adds `@skip`, or grades its own output) | **Separation of Powers**: AST/diff test-tamper guard + Layer-0 immutable symbol locks + Cross-Model Adversarial Critic + Sealed Blind Subcommittee Voting (zero author self-voting, mandatory recusal, hard `VETO_SAFETY`). |
| **Premature Rushing & Band-Aid Churn** (Patching symptoms repeatedly without root cause) | **5-Phase Anti-Rushing Loop**: Mandatory 0-LOC Phase-B post-mortem requiring First-Principles 5-Whys ($\ge 3$ depth), Broken Invariant statement, Counterfactual test plan, and $\ge 2$ Cross-Domain engineering lenses locked in a Phase-C Blueprint before any code is written. |
| **Budget Runaway & Retry Storms** (Uncapped API keys exposed to sub-agents) | **Cryptographic Milestone Interlock & Loopback Metering Gateway**: Real API keys NEVER enter child processes (ephemeral loopback nonces only), strictly independent lifetime caps (`allow_cross_profile_subsidy = false`), conservative in-flight cost reservation, and zero-retry `HTTP 400` cap aborts. |
| **Expensive Non-Reproducible Evaluations** | **Fail-Closed 0-Cost VCR Replay**: Gateway auto-records anonymized cassettes (base64 media replaced by SHA-256 digests); `VCRReplayServer` replays them offline via 4-tier deterministic signature matching and fails closed (`404`) on unmatched calls. |
| **Target-Repo Contamination & Destructive Rollback** (`git add .`, binaries, secrets, `reset --hard`, rogue `git push`) | **Twin-Repo Control Plane & Deterministic Governor**: Control plane sits outside the target repo. Governor physically forbids `git push`, enforces allowlist-only staging, blocks binaries/NUL/secrets/CRLF, squash-merges onto `ratchet/main` (leaving `main` untouched), and rolls back non-destructively (`abandoned-*` + `reopt-from-*`) without ever rewinding `memory/`. |
| **Holdout Leakage & Overfitting** | **Double-Blind Calibrated Oracle & Decontamination Firewall**: Strips anchoring traps & PII into opaque `blind_id` packets; requires 8-gate calibration (Cohen's $\kappa$ + bootstrap 95% CI + Gwet's AC1) before minting ground truth; scans distilled Dev fixtures for holdout IDs, SHA-256s, private tokens, and $L_\infty$ span collisions. |
| **Long-Horizon Context Amnesia** | **4-Tier Institutional Memory + `<4 KB` FTS5 Recall**: Git-tracked text ledgers (ADRs, Entity Cards, Graveyard, Milestones, Plans, Retrospectives, Handoffs) rebuilt into SQLite WAL+FTS5 in `<1s`, injecting a `<4 KB` `MemoryBrief` before every wave with automatic Git-diff staleness alerts (`[STALE-CHECK-REQUIRED]`). |

---

## Architecture Overview

### 1. Twin-Repo Control-Plane Topology

RatchetLoop separates **what evolves** (Target Repository) from **what governs evolution** (Control-Plane Repository):

```text
+===========================================================================+
|                 CONTROL-PLANE REPO  (my-project-ratchet/)                 |
|                                                                           |
|  constitution/  [IMMUTABLE LAW]         memory/  [MONOTONIC APPEND-ONLY]  |
|   ├── north_star.yaml (objectives, MDL)  ├── decisions_adr.jsonl     (L1) |
|   ├── boundaries.yaml (sandbox, locks)   ├── entity_cards/*.md       (L1) |
|   ├── guiding_principles.yaml (5-Whys)   ├── graveyard.jsonl         (L2) |
|   ├── validation_voting.yaml (panels)    ├── milestones/MS-XXXX.md   (L2) |
|   ├── rate_card.yaml & funnel.yaml       ├── plans/wave_XX_plan.md   (L2) |
|   ├── loop_paradigm.md                   ├── retrospectives/*.md     (L2) |
|   └── val_profiles.local.yaml (SECRET!)  ├── handoffs/*.md           (L3) |
|                                          ├── val_budget_ledger.json       |
|  evolving/  [BOUNDED 1-IN-1-OUT]         └── memory_index.sqlite  (FTS5)  |
|   ├── guidelines.md      (<= 200 lines)                                   |
|   └── critic_checklist.md (<= 100 lines)                                  |
|                                                                           |
|  Deterministic Python Engine (`ratchet` CLI)                              |
|   Governor │ Sandbox │ Hygiene │ Funnel │ Vote │ Interlock │ Gateway │ VCR |
+=====================================+=====================================+
                                      |
          Lockstep Twin Tags          |  Short-Path Isolated Worktrees
      (ratchet-cp/ms-XXXX-pass)       |  (scrubbed env, 0 API keys,
                  <------------------>|   link-safe junction/symlink cleanup)
                                      v
+===========================================================================+
|                   TARGET PROJECT REPO  (my-project/)                      |
|                                                                           |
|   main / master  ───────────► 100% UNTOUCHED (human release promotion)    |
|   ratchet/main   ───────────► Squash-ratcheted verified waves + twin tags |
|   ratchet/abandoned-* ──────► Preserved dead-end branches (never erased)  |
+===========================================================================+
```

### 2. The 5-Phase Strict RatchetLoop

```text
  +------------------------------------------------------------------------+
  | [Phase A] Empirical Capture                                            |
  | Collect metrics, VCR cassettes, benchmarks, and structural health of   |
  | version v(N-1).                                                        |
  +-----------------------------------+------------------------------------+
                                      v
  +------------------------------------------------------------------------+
  | [Phase B] Unhurried Deep Shortcomings Post-Mortem (0 Lines of Code!)   |
  | • Recall <4 KB FTS5 MemoryBrief (never repeat Graveyard dead ends)     |
  | • First-Principles 5-Whys (depth >= 3) + Broken Invariant statement    |
  | • Cross-Domain Synthesis (>= 2 canonical engineering disciplines)      |
  +-----------------------------------+------------------------------------+
                                      v
  +------------------------------------------------------------------------+
  | [Phase C] Deliberate Iteration Blueprint Gate (`memory/plans/`)        |
  | Lock `wave_XX_plan.md` BEFORE any Builder writes code:                 |
  | • Verified v(N-1) shortcomings & counterfactual test plan              |
  | • Disjoint file-ownership matrix (0% overlap across parallel tracks)   |
  | • Verified by `ratchet loop check-plan`                                |
  +-----------------------------------+------------------------------------+
                                      v
  +------------------------------------------------------------------------+
  | [Phase D] Isolated Execution + Adversarial Cross-Model Critic          |
  | • Short-path Git worktrees (`ratchet sandbox create`), scrubbed env    |
  | • Mandatory Cross-Model Critic audit (0-cost pre-merge bug catches)    |
  | • `ratchet funnel --tier all` (V0 static/tamper/LOC + V1 replay/race)  |
  +-----------------------------------+------------------------------------+
                                      v
  +------------------------------------------------------------------------+
  | [Phase E] Metered Validation, MDL Ratchet & Institutionalization       |
  | • Sealed blind subcommittee vote (`ratchet vote`) -> MS-XXXX interlock |
  | • Loopback metering gateway (ephemeral nonce, independent hard caps)   |
  | • MDL-penalized net utility gate: ΔU_net = Σ(w_i Δm_i) - λ·MDL(Δc)     |
  | • Ratchet squash-merge OR non-destructive rollback + Graveyard entry   |
  | • Institutionalization Ladder: Rule (T3) -> Skill (T2) -> Gate (T1)    |
  +------------------------------------------------------------------------+
```

### 3. Zero-Key Metering Gateway & Fail-Closed VCR Replay

```text
  Target Process (Worktree)             RatchetLoop Gateway (127.0.0.1)           Upstream API
  ─────────────────────────             ───────────────────────────────           ────────────
  API_KEY = "rl-gw-p1-<nonce>"  ──────► 1. Verify MS-XXXX SHA-256 interlock
  BASE_URL = 127.0.0.1:<port>/primary   2. Verify Bearer nonce (else 401)
                                        3. Reserve conservative in-flight cost
                                        4. Check independent lifetime & slice caps
                                           └─ capped? -> HTTP 400 (zero-retry!)
                                        5. Inject REAL key on outbound socket ──► Provider API
                                        6. Stream SSE + detect midstream aborts ◄─ JSON / SSE
                                        7. Settle monotonic val_budget_ledger.json
                                        8. Append anonymized record ───────────► VCR Cassette (.jsonl)
                                                                                       │
                                              Offline V1 Replay ($0.00, 0 egress) ◄────┘
                                              VCRReplayServer (4-tier exact/canonical matcher;
                                              unmatched calls fail closed with HTTP 404)
```

---

## Key Capabilities & Mathematical Guarantees

1. **MDL-Penalized Utility Ratchet (`loop_gate.py`)**
   Prevents complexity bloat by penalizing code growth, config/prompt inflation, new dependencies, new hyperparameters, and slow test suites:
   $$\Delta U_{\text{net}} = \sum_{i} w_i \, \Delta m_i \;-\; \lambda \cdot \mathrm{MDL}(\Delta c) \;\ge\; \Delta U_{\min}$$
2. **Double-Blind Calibrated Oracle (`oracle.py`)**
   Before an AI examiner panel can mint holdout ground truth, it must pass **8 deterministic calibration gates** on blinded packets stripped of all anchoring traps:
   - Exact Agreement ($P_o$), Cohen's $\kappa$ + deterministic seeded percentile bootstrap 95% CI, and **Gwet's AC1** (safeguarding against the high-prevalence $\kappa$ paradox).
   - **Evidence-Anchor Overlap Guard**: catches "right verdict for the wrong reason" agreements and routes them to Tier-2 Discordance Escalation Packets (`DEP`).
   - **Batch Circuit Breaker (ANDON-03)**: halts automated minting if inter-rater reliability drops below floor thresholds.
3. **Zero-Leakage Decontamination Firewall (`decontamination.py`)**
   Blocks holdout case IDs, blind IDs (with short-digit boundary protection so floats like `0.0004` never false-trigger), artifact SHA-256s, private tokens, oracle substrings, and both single-span and multi-span $L_\infty$ interval collisions from ever entering Dev regression fixtures.
4. **Institutionalization Ladder (`guiding_principles.yaml`)**
   Every recurring root cause is promoted upward so the system never pays for the same class of mistake twice:
   - **Tier 3**: Guideline or Critic checklist item (bounded 1-in-1-out: `<= 200` / `<= 100` lines)
   - **Tier 2**: Executable Agent Skill / script
   - **Tier 1**: Permanent deterministic V0/V1 automated gate or unit/fuzz test

---

## Battle-Tested Origin

RatchetLoop was distilled directly from a high-stakes, multi-specialty production AI evaluation platform (Go + Python + TypeScript + multimodal VLMs + real-time 50 Hz hardware sensors) evolved under this exact control plane:

- **32 structured waves** and **15 finalized validation milestones (`MS-0001`–`MS-0015`)**
- **161 ratcheted local commits** with **`0` unauthorized pushes** and **`main` 100% untouched**
- **72 real pre-merge bugs intercepted at \$0.00 external cost** by Cross-Model Critics (`0` rollbacks in Phase 2)
- **Strict budget adherence**: independent dual-provider lifetime caps enforced to 6 decimal places with zero cross-pool subsidy and zero runaway retry loops

Every module in `ratchetloop/` generalizes those exact production-hardened mechanisms to work out of the box on **any repository in any programming language**.

---

## Quickstart (60 Seconds)

### 1. Install

Requires **Python 3.10+** and **Git**. Only one runtime dependency (`PyYAML`).

```bash
git clone https://github.com/liuhaodongliu990-cmyk/RatchetLoop.git
cd RatchetLoop
python -m pip install -e ".[dev]"
ratchet --version
```

### 2. Run the Self-Contained End-to-End Demo (Zero API Keys Required)

Runs all 5 phases on a temporary repository (twin-repo init -> blueprint audit -> isolated worktree -> V0 funnel -> 5-seat blind vote -> MS-0001 cryptographic interlock -> loopback metering gateway -> 0-cost fail-closed VCR replay -> MDL ratchet merge -> `<4 KB` FTS5 memory recall):

```bash
python examples/demo_quickstart.py
```

### 3. Attach RatchetLoop to Any Existing Project

```bash
# Scaffold a dedicated Twin-Repo Control Plane alongside your project
ratchet init \
  --target /path/to/your-project \
  --dir /path/to/your-project-ratchet \
  --currency USD

# Create T0 twin-repo golden baseline tags & local `ratchet/main` branch
ratchet --control-plane /path/to/your-project-ratchet governor checkpoint-t0

# Inspect control-plane health, disk floor, evolving line caps, and budget
ratchet --control-plane /path/to/your-project-ratchet status

# Optional: install the bundled Agent Skill into your project workspace
# (compatible with Antigravity, Claude Code, Codex, Cursor, Gemini CLI)
ratchet install-skill --workspace /path/to/your-project
```

---

## CLI Reference

Every command prints structured UTF-8 JSON (except `memory recall`, which outputs ready-to-inject Markdown) and returns non-zero exit codes on constitutional violations so it integrates cleanly into CI, hooks, and multi-agent orchestrators.

| Command | Purpose |
| :--- | :--- |
| `ratchet init --target <repo> --dir <cp>` | Scaffold a complete Twin-Repo Control Plane (`constitution/`, `memory/`, `evolving/`, Git init, FTS5 index) |
| `ratchet install-skill [--workspace <dir>]` | Install `SKILL.md` into `.agents/skills/ratchetloop/SKILL.md` |
| `ratchet status` | Report control-plane paths, disk floor, `evolving/` line caps, and budget ledger |
| `ratchet memory rebuild` / `recall --query ...` | Rebuild SQLite WAL+FTS5 index (`<1s`) and emit deterministic `<4 KB` `MemoryBrief` with staleness flags |
| `ratchet loop check-plan --plan <md>` | Enforce Phase B/C gate (5-Whys depth $\ge 3$, Broken Invariant, Counterfactual plan, $\ge 2$ Cross-Domain lenses) |
| `ratchet loop check-evolving` | Enforce hard 1-in-1-out line caps (`guidelines.md <= 200L`, `critic_checklist.md <= 100L`) |
| `ratchet loop mdl-score --input-json <file>` | Compute $\Delta U_{\text{net}} = \sum w_i \Delta m_i - \lambda \cdot \mathrm{MDL}(\Delta c)$ accept/reject ratchet verdict |
| `ratchet sandbox create --id <id> --base <ref>` | Create short-path isolated Git worktree with safe NTFS junction / POSIX symlink mounting |
| `ratchet sandbox remove --id <id>` | Unlink all junctions/symlinks FIRST, then safely remove worktree |
| `ratchet sandbox check-cmd "<cmd>"` | Test a Builder command against forbidden binaries, git mutations, ports, and hosts |
| `ratchet funnel --repo <path> --tier all --base-ref HEAD` | Run config-driven `V0` (symbol locks, test-tamper AST guard, LOC cap, LF check) + `V1` checks |
| `ratchet hygiene check-staged --repo <path>` | Pre-commit firewall blocking binaries, NUL bytes, secrets, CRLF, heavy dirs, and size bloat |
| `ratchet hygiene safe-gc --repo <path>` | Run safe `git gc --auto` (never `--prune=now` with linked worktrees) + `.git` growth alert |
| `ratchet governor checkpoint-t0` / `commit-local` / `snapshot-pre-risky` / `rollback-reopt` | Local-only twin-repo Git checkpoints, hygienic commits, and non-destructive rollback preserving `memory/` |
| `ratchet vote --tier major --author <id> --ballots-json <file>` | Tally sealed blind ballots with self-vote ban, recusal + delegate seating, and `VETO_SAFETY` |
| `ratchet milestone verify --id MS-0001 --token <tok>` | Verify active `PRE_VALIDATION` dossier and SHA-256 cryptographic interlock token |
| `ratchet gateway status` | Inspect monotonic multi-provider lifetime budget ledger |
| `ratchet vcr inspect --cassette <jsonl>` | Summarize recorded clean 2xx records and wire policy compliance in a VCR cassette |
| `ratchet sentinel --reap-stale --rotate-runs` | Enforce disk hard floor, reap stale worktrees (link-safe), prune build caches, rotate old artifacts |
| `ratchet decontaminate --fixture <json> --holdout-ids ...` | Scan Dev fixtures for holdout IDs, hashes, PII, and span collisions |

---

## Python SDK Quick Examples

```python
from pathlib import Path
from ratchetloop.oracle import (
    BlindEvidenceSanitizer,
    ExaminerVerdict,
    evaluate_batch_consensus,
    certify_oracle_calibration,
)

# 1. Fail-closed blind packet sanitization (strips scores, predictions, PII)
sanitizer = BlindEvidenceSanitizer()
packet, private_map = sanitizer.create_blind_packet({
    "case_id": "HOLDOUT_42",
    "system_verdict": "PASS",      # stripped!
    "confidence": 0.98,            # stripped!
    "artifact_refs": ["frame_01"], # preserved
})

# 2. Evaluate dual-examiner consensus & emit 8-gate calibration certificate
verdicts_a = [ExaminerVerdict(packet["blind_id"], packet["packet_sha256"], "examiner-a", "c1", "PASS", "verified", ["frame_01"], (10.0, 12.0))]
verdicts_b = [ExaminerVerdict(packet["blind_id"], packet["packet_sha256"], "examiner-b", "c1", "PASS", "verified", ["frame_01"], (10.5, 12.2))]
report = evaluate_batch_consensus({packet["blind_id"]: packet}, verdicts_a, verdicts_b)
cert = certify_oracle_calibration(report, trap_recall=1.0, clean_control_redline_fp_rate=0.0)
assert cert["certified"] is True
```

---

## Repository Structure

```text
RatchetLoop/
├── ratchetloop/
│   ├── config.py             # Unified ControlPlaneConfig & constitutional YAML loader
│   ├── loop_gate.py          # 5-Phase Anti-Rushing blueprint auditor, evolving caps & MDL calculator
│   ├── governor.py           # Twin-repo Git checkpoints (T0-T4), ratchet squash-merge & non-destructive rollback
│   ├── git_hygiene.py        # Pre-commit anti-bloat, binary/NUL, secret/PII, LF-integrity firewall & safe GC
│   ├── sandbox.py            # Short-path Git worktrees, cross-platform link safety, env scrubber & cmd firewall
│   ├── disk_sentinel.py      # Disk hard-floor monitor, stale worktree reaper, cache pruner & artifact rotator
│   ├── funnel.py             # Config-driven V0/V1 verification funnel (symbol locks, test-tamper AST guard, LOC)
│   ├── admission_vote.py     # Sealed blind voting engine (self-vote ban, recusal, delegates, safety veto)
│   ├── milestone_ledger.py   # Append-only MS-XXXX dossiers, MILESTONES.md index & SHA-256 gateway interlock
│   ├── val_gateway.py        # Loopback N-provider LLM metering gateway (ephemeral nonces, SSE, VCR capture)
│   ├── vcr_replay.py         # Offline 0-cost fail-closed OpenAI/SSE VCR replay server (4-tier matcher)
│   ├── oracle.py             # Double-blind evidence sanitizer, Cohen's kappa/bootstrap CI/Gwet's AC1, 8-gate cert
│   ├── decontamination.py    # Zero-leakage holdout decontamination firewall & archetype deduplication
│   ├── memory_recall.py      # 4-tier long-horizon memory SQLite WAL+FTS5 indexer & <4KB stale-aware recall
│   ├── scaffold.py           # `ratchet init` project scaffolder & `ratchet install-skill`
│   ├── cli.py                # Unified `ratchet` CLI
│   ├── templates/            # 12 universal YAML/Markdown constitutional templates
│   └── skills/ratchetloop/   # Drop-in Agent SKILL.md
├── docs/                     # Paradigm treatise, Architecture, Playbook & Configuration Reference
├── examples/                 # Self-contained quickstart demo, sample ballots & VCR cassette
└── tests/                    # Comprehensive cross-platform pytest suite (24 tests)
```

---

## Running Tests

```bash
python -m pytest -v
```

---

## Citation

If you use **RatchetLoop** or reference the **Constitutional Ratchet RSI (CR-RSI)** paradigm in research or engineering documentation:

```bibtex
@software{ratchetloop2026,
  title   = {RatchetLoop: Constitutional Ratchet Recursive Self-Improvement Framework},
  author  = {RatchetLoop Contributors},
  year    = {2026},
  url     = {https://github.com/liuhaodongliu990-cmyk/RatchetLoop},
  license = {Apache-2.0}
}
```

## License

Licensed under the [Apache License 2.0](LICENSE).
