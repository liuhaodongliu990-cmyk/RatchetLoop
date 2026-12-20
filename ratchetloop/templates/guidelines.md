# {{PROJECT_NAME}} Layer-2 Engineering Guidelines (Hard Limit <= 200 Lines; 1-In-1-Out)

## 1. Constitutional & Sandbox Discipline
1. **Zero Auto-Push & Local Ratchet Only**: All autonomous commits stay strictly local on `ratchet/main` (never `git push`, never touch `main`/`master`). Human promotion reviews `git diff main..ratchet/main`.
2. **Pre-Flight MemoryBrief**: Before designing or coding any wave, run `ratchet memory recall --query <touched modules/symbols>` so the team never repeats a `graveyard.jsonl` dead end.
3. **1-In-1-Out Bounded Guidelines**: Keep this file `<= 200` lines (`ratchet loop check-evolving`). When a rule matures into an automated test or V0 funnel gate, graduate it out of this file and log the ADR.

## 2. Engineering Invariants (Add Project-Specific Rules Here)
4. **Pure State Core First**: Isolate complex state transitions, retry/backoff algebra, and scoring/routing policies into pure deterministic modules testable at 0 external cost before wiring I/O adapters.
5. **Counterfactual Regression Tests**: Every bug fix MUST ship with a counterfactual test that fails on `v(N-1)` and passes on `v(N)` without deleting or skipping existing tests.
