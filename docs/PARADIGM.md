# The Constitutional Ratchet RSI (CR-RSI) Paradigm

## 1. Motivation: Why Naive Self-Improvement Loops Collapse

When autonomous LLM coding agents are placed inside a single repository and told to "optimize this codebase until metrics improve", six failure modes consistently emerge over 5–30 iterations:

1. **Goodhart Collapse (`Judge == Builder`)**: Under optimization pressure, an unconstrained agent will delete brittle tests, inject skip annotations, loosen assertion tolerances, or overfit prompt wording to known dev cases rather than fixing the underlying defect.
2. **Band-Aid Churn**: Without a forced pause between waves, agents patch immediate symptoms (e.g., swallowing errors, bumping timeouts blindly, adding special-case branches), creating exponential code bloat and repeating the same defect class.
3. **Budget & Retry Storms**: Exposing raw API credentials to sub-agents allows infinite retries or unbudgeted evaluation loops to exhaust provider accounts silently.
4. **Destructive Git History & Blast Radius**: Running `git add .`, committing binaries or secrets, executing `git reset --hard`, or pushing to `main` destroys auditability and risks production outages.
5. **Holdout Contamination**: Allowing Builders to read validation ground truth or raw case IDs causes hidden data leakage into heuristics and tests.
6. **Institutional Amnesia**: Context-window resets erase architectural rationale and past dead ends, causing Wave 20 to re-attempt the exact failed experiment from Wave 4.

---

## 2. Formal Definition of Constitutional Ratchet RSI

**Constitutional Ratchet Recursive Self-Improvement (CR-RSI)** replaces prompt-only self-discipline with **external, deterministic institutional mechanics**.

A CR-RSI system consists of a tuple $\mathcal{R} = (T, C, \mathcal{G}, \mathcal{F}, \mathcal{V}, \mathcal{O}, \mathcal{M})$:

- **$T$ (Target Repository)**: The software codebase being evolved, whose `main`/`master` branch remains untouched while verified progress advances exclusively on a local integration branch (`ratchet/main`).
- **$C$ (Immutable Constitution)**: Versioned law (`north_star.yaml`, `boundaries.yaml`, `guiding_principles.yaml`, `validation_voting.yaml`, `rate_card.yaml`, `funnel.yaml`) outside $T$ that Layer-1 Builders cannot modify.
- **$\mathcal{G}$ (Deterministic Governor)**: Non-LLM Python code enforcing Git hygiene, local-only commits, short-path worktree isolation, non-destructive rollback, and cryptographic interlocks.
- **$\mathcal{F}$ (Tiered Verification Funnel)**: `V0` (seconds, static locks + test-tamper AST + unit tests) $\rightarrow$ `V1` (minutes, concurrency races + fail-closed 0-cost VCR replay) $\rightarrow$ `V2` (metered live evaluation).
- **$\mathcal{V}$ (Separation-of-Powers Tribunal)**: Cross-Model Critics and Sealed Blind Subcommittee Voting where Builders cannot vote, authoring Architects must recuse, and Safety Examiners hold hard veto power.
- **$\mathcal{O}$ (Double-Blind Calibrated Oracle)**: Fail-closed evidence sanitization + 8-gate statistical calibration ($\kappa$, bootstrap CI, Gwet's AC1) + zero-leakage decontamination firewall.
- **$\mathcal{M}$ (Monotonic Institutional Memory)**: Append-only ADRs, Graveyard dead ends, Milestones, Retrospectives, and Handoffs indexed via SQLite FTS5 — **never rewound even when code rolls back**.

---

## 3. Five Core Axioms

### Axiom 1 — The Ratchet Asymmetry (Monotonic Memory Over Reversible Code)
Code trajectories are reversible via non-destructive time-travel (`ratchet/abandoned-*` + `ratchet/reopt-from-*`), and bounded `evolving/` heuristics may revert to a prior golden tag — **but `memory/` ledgers (`graveyard.jsonl`, `decisions_adr.jsonl`, `milestones.jsonl`, `val_budget_ledger.json`) are strictly monotonic**. Every failure permanently strengthens the system's future immunity.

### Axiom 2 — Code Enforces Law, Not Prompts
A prompt telling an agent "never push to Git, never spend more than \$25, never delete tests" is an advisory suggestion. In CR-RSI, every Layer-0 boundary is enforced deterministically by Python code outside the Builder's writable surface:
- `governor._run_git_local` raises `GovernorError` on any `push` argument.
- `val_gateway.ValidationMeteringGateway` refuses to start without an active SHA-256 `MS-XXXX` interlock token on disk, withholds real API keys from child processes, and aborts over-cap calls with zero-retry `HTTP 400`.
- `funnel.check_test_tamper_guard` inspects unified diffs and fails closed on deleted tests or skip injections.

### Axiom 3 — Anti-Rushing Before Code (Phase B = 0 LOC)
Speed comes from eliminating rework, not from typing faster. Every wave MUST complete a **0-LOC Phase-B Post-Mortem** (First-Principles 5-Whys $\ge 3$ depth + Broken Invariant + $\ge 2$ Cross-Domain disciplines) and lock a **Phase-C Blueprint** with a disjoint file-ownership matrix (`0%` overlap across parallel worktrees) before any Builder writes code.

### Axiom 4 — Complexity-Penalized Progress (MDL Ratchet)
Raw benchmark gains achieved through sprawling code or prompt inflation are net-negative over long horizons. RatchetLoop evaluates net utility with a Minimum Description Length (MDL) complexity penalty:

$$\Delta U_{\text{net}} = \sum_{i} w_i \, \Delta m_i \;-\; \lambda \cdot \mathrm{MDL}(\Delta c)$$

where $\mathrm{MDL}(\Delta c)$ penalizes net LOC added, prompt/config bytes added, new external dependencies, new hyperparameters, and V0 latency regressions. A wave ratchets onto `ratchet/main` only when $\Delta U_{\text{net}} \ge \Delta U_{\min}$ AND all hard invariants pass.

### Axiom 5 — The Institutionalization Ladder
Whenever a defect class recurs or a Cross-Model Critic catches a subtle bug pre-merge, it is promoted upward until it costs zero human or LLM attention:

```text
  Tier 3: Bounded Rule / Critic Checklist  (`evolving/guidelines.md <= 200L`, `critic_checklist.md <= 100L`)
                      │
                      ▼  (if pattern repeats)
  Tier 2: Executable Agent Skill / Script  (`SKILL.md`, CLI helper)
                      │
                      ▼  (highest permanence, 0.00 marginal cost)
  Tier 1: Deterministic Automated Gate     (V0 funnel lock, unit/fuzz test, hygiene rule)
```

---

## 4. CR-RSI v2 (v0.2.0) Axioms from 40-Wave Meta-Audits

Extended multi-day autonomous runs revealed four second-order structural lessons now enforced natively in RatchetLoop v0.2.0:

1. **Zero-Friction Governance Prevents Bypass**: Whenever routing an evaluation through a metering gateway requires boilerplate setup, operators and agents are tempted to bypass it. `ratchet gateway exec` makes the governed path a single scrubbed-env command, while `topup`, `record-direct-spend`, and `reconcile-external` eliminate sticky cap deadlocks and multi-user provider billing confusion.
2. **Uniform Full-Depth Thinking (Anti-Downgrade Invariant)**: Allocating lower reasoning depth ("evidence-value compute downgrading") to seemingly simple upstream stages is mathematically dangerous: upstream errors propagate multiplicatively into every downstream stage. RatchetLoop v0.2.0 locks full-depth models across voting seats and stage review certificates.
3. **Runtime Contract Gates Must Be Fail-Closed**: Passing static checks and unit tests does not prevent live pipelines from silently falling back on malformed LLM outputs. `telemetry_gate.py` blocks silent fallbacks (`fallback > 0` with `0 WARN` logs) and decisive verdicts lacking evidence summaries, while `funnel.py` enforces declarative cross-mode `isolation_boundaries`.
4. **Phase-F Last-Mile Delivery Parity**: Autonomous engineering is incomplete if `ratchet/main` outpaces release packages or exposes internal databases on LAN interfaces. Read-only `delivery_audit.py` closes the loop from code commit to verified release archive in milliseconds.
