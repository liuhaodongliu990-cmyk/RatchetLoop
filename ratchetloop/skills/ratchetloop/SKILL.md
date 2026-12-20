---
name: ratchetloop
description: Run Constitutional Ratchet RSI (CR-RSI) 5-phase autonomous evolution loops on any software repository using the `ratchet` CLI — enforcing zero-code post-mortems, locked wave blueprints, isolated worktrees, cross-model critics, sealed blind voting, cryptographic milestone interlocks, metered LLM gateways, VCR replay, and FTS5 institutional memory.
---

# RatchetLoop — Constitutional Ratchet RSI Skill

Use this skill whenever operating a **RatchetLoop Twin-Repo Control Plane** to safely evolve a target software repository over multiple waves without Goodharting, budget runaway, or amnesia.

## Golden Rules (Non-Negotiable)
1. **Never rush into code**: Complete Phase B (0-LOC post-mortem: 5-Whys depth >= 3, Broken Invariant, >= 2 Cross-Domain disciplines) and lock `memory/plans/wave_XX_plan.md` BEFORE editing any target file. Validate it via `ratchet loop check-plan --plan memory/plans/wave_XX_plan.md`.
2. **Pre-Flight Memory Recall**: Always run `ratchet memory recall --query <module symbols>` before designing or coding so you never repeat a `memory/graveyard.jsonl` dead end.
3. **Strict Isolation**: Never edit the target repo's `main`/`master` directly and NEVER run `git push`. Always work in short-path worktrees (`ratchet sandbox create --id wt_a --base ratchet/main`) with 0% file overlap across parallel builders.
4. **Judge != Builder**: Route every worktree diff through an adversarial Cross-Model Critic (`evolving/critic_checklist.md`) and `ratchet funnel --tier all --base-ref <base>` (0 cost) BEFORE merging.
5. **Metered Interlock**: Never run paid/external V2 validation without a passing sealed subcommittee vote (`ratchet vote`) and an active `MS-XXXX` milestone dossier + cryptographic interlock token.
6. **Monotonic Memory**: On rollback (`ratchet governor rollback-reopt`), archive the abandoned branch and restore ONLY `evolving/` in the control plane — NEVER rewind `memory/` ledgers or `constitution/`.

## Quick Command Reference
```bash
# 1. Initialize twin-repo control plane for any project
ratchet init --target /path/to/my-app --dir /path/to/my-app-ratchet

# 2. Check health, disk floor, evolving line caps, and budget
ratchet status

# 3. Pre-flight <4 KB FTS5 institutional memory recall
ratchet memory rebuild
ratchet memory recall --query auth retry timeout

# 4. Validate Phase-C wave blueprint before writing code
ratchet loop check-plan --plan memory/plans/wave_01_plan.md

# 5. Create isolated worktree, verify V0/V1 funnel, and check commit hygiene
ratchet sandbox create --id wt_a --base ratchet/main
ratchet funnel --repo /path/to/wt_a --tier all --base-ref HEAD
ratchet hygiene check-staged --repo /path/to/wt_a

# 6. Tally sealed blind admission ballots & compute MDL ratchet score
ratchet vote --tier major --author builder-a --ballots-json ballots.json
ratchet loop mdl-score --input-json metrics_delta.json
```
