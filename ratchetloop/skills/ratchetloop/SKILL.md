---
name: ratchetloop
description: Run Constitutional Ratchet RSI (CR-RSI v2) 6-phase autonomous evolution loops on any software repository using the `ratchet` CLI — enforcing zero-code post-mortems, locked wave blueprints, isolated worktrees, per-stage architect review, model-locked sealed voting, cryptographic milestone interlocks, metered LLM gateway exec, fail-closed runtime telemetry gates, auto-healing FTS5 institutional memory, and read-only Phase-F delivery parity audits.
---

# RatchetLoop — Constitutional Ratchet RSI Skill (CR-RSI v2)

Use this skill whenever operating a **RatchetLoop Twin-Repo Control Plane** to safely evolve a target software repository over multiple waves without Goodharting, silent fallbacks, budget runaway, ledger drift, or amnesia.

## Golden Rules (Non-Negotiable)
1. **Never rush into code**: Complete Phase B (0-LOC post-mortem: 5-Whys depth >= 3, Broken Invariant, >= 2 Cross-Domain disciplines) and lock `memory/plans/wave_XX_plan.md` BEFORE editing any target file. Validate via `ratchet loop check-plan --plan memory/plans/wave_XX_plan.md`.
2. **Auto-Healed Pre-Flight Memory Recall**: Always run `ratchet memory recall --query <module symbols>` before designing or coding (`build_memory_brief` auto-rebuilds FTS5 whenever source ledgers/ADRs/plans change) so you never repeat a `memory/graveyard.jsonl` dead end.
3. **Strict Isolation & Cross-Mode Decoupling**: Never edit `main`/`master` directly and NEVER run `git push`. Work in short-path worktrees (`ratchet sandbox create --id wt_a --base ratchet/main`) with 0% file overlap and enforce `isolation_boundaries` in `funnel.yaml`.
4. **Judge != Builder + Per-Stage Architect Review**: Route every worktree diff through an adversarial Cross-Model Critic (`evolving/critic_checklist.md`), an independent Architect stage review (`verdict == APPROVED`, full-depth thinking), and `ratchet funnel --tier all --base-ref <base>` BEFORE merging.
5. **Zero Gateway Bypass & SSOT Budget Lifecycle**: Never run paid/external V2 validation without a model-locked sealed vote (`ratchet vote`, uniform full-depth thinking) and an active `MS-XXXX` interlock. Execute via `ratchet gateway exec` so real API keys never enter child processes. Use `ratchet gateway topup` for authorized cap increases (never hand-edit ledgers) and `ratchet gateway reconcile-external` to isolate non-RSI spend.
6. **Fail-Closed Runtime Telemetry & Wave Archival**: Gate every evaluation run with `ratchet telemetry check` (blocks high fallback rates, silent fallbacks with 0 WARN logs, and empty decisive evidence summaries). Archive approved waves via `ratchet milestone record-wave` (or `sync-md`).
7. **Monotonic Memory & Disk Hygiene**: On rollback (`ratchet governor rollback-reopt`), archive the abandoned branch and restore ONLY `evolving/` — NEVER rewind `memory/` or `constitution/`. Reclaim ephemeral evaluation media via `ratchet sentinel --prune-eval-caches --dry-run`.
8. **Phase-F Last-Mile Delivery Parity**: Before declaring a release ready, run read-only `ratchet delivery audit` to verify branch promotion parity, LAN vs loopback-only network exposure boundaries, and zero-extract ZIP `release.json` commit/policy/SHA-256 parity.

## Quick Command Reference
```bash
# 1. Initialize twin-repo control plane for any project
ratchet init --target /path/to/my-app --dir /path/to/my-app-ratchet

# 2. Check health, disk floor, evolving line caps, and budget
ratchet status

# 3. Auto-healed <4 KB FTS5 institutional memory recall & freshness check
ratchet memory freshness
ratchet memory recall --query auth retry timeout

# 4. Validate Phase-C wave blueprint before writing code
ratchet loop check-plan --plan memory/plans/wave_01_plan.md

# 5. Create isolated worktree, verify V0/V1 funnel (incl. LOC & isolation), and check hygiene
ratchet sandbox create --id wt_a --base ratchet/main
ratchet funnel --repo /path/to/wt_a --tier all --base-ref HEAD
ratchet hygiene check-staged --repo /path/to/wt_a

# 6. Model-locked blind vote, zero-key gateway exec & fail-closed telemetry gate
ratchet vote --tier major --author builder-a --ballots-json ballots.json
ratchet gateway exec --milestone MS-0001 -- python run_eval.py
ratchet telemetry check --eval-dir ./outputs/ms0001 --max-fallback-rate 0.25

# 7. Budget lifecycle, wave archival, cognitive distillation & Phase-F delivery parity
ratchet gateway topup --profile primary --new-cap 50.0 --note "Authorized phase-2 topup"
ratchet gateway reconcile-external --profile primary --provider-total 72.5 --note "Shared account audit"
ratchet distill verify --dossier memory/plans/wave_01_distill.json
ratchet milestone record-wave --track track_a --base-sha aaa --diff-sha bbb --files src/a.py \
  --root-cause "root cause" --cross-domain "control+queueing" --proof "V0+V1 pass" \
  --closure-ref "ratchet/ms-0002@bbb" --reviewer-model "architect-high" --reviewer-verdict APPROVED
ratchet delivery audit --repo /path/to/my-app --spec delivery_spec.yaml
ratchet sentinel --prune-eval-caches --eval-cache-roots ./outputs --dry-run
```
