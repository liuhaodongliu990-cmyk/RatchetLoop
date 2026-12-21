# {{PROJECT_NAME}} Layer-2 Engineering Guidelines (Hard Limit <= 200 Lines; 1-In-1-Out)

## 1. Constitutional, Metering & Sandbox Discipline
1. **Zero Auto-Push & Local Ratchet Only**: All autonomous commits stay strictly local on `ratchet/main` (never `git push`, never touch `main`/`master`). Human promotion reviews `git diff main..ratchet/main` and runs `ratchet delivery audit`.
2. **Pre-Flight Auto-Healed MemoryBrief**: Before designing or coding any wave, run `ratchet memory recall --query <touched modules/symbols>` (auto-rebuilds FTS5 when stale) so the team never repeats a `graveyard.jsonl` dead end.
3. **Zero Gateway Bypass**: Always execute paid evaluations via `ratchet gateway exec` (ephemeral nonces, SSOT budget ledger, VCR capture). Use `ratchet gateway topup` for authorized cap increases and `ratchet gateway reconcile-external` to isolate non-RSI account spend.
4. **1-In-1-Out Bounded Guidelines**: Keep this file `<= 200` lines (`ratchet loop check-evolving`). When a rule matures into an automated test or V0 funnel gate, graduate it out of this file and log the ADR.

## 2. Engineering & Runtime Invariants
5. **Uniform Full-Depth Thinking**: Never downgrade reasoning depth on "easy" stages—upstream errors cascade multiplicatively downstream.
6. **Zero Silent Fallbacks**: Every fallback or degraded execution path must emit explicit `WARN` logs and preserve verifiable evidence summaries; gate every evaluation run with `ratchet telemetry check`.
7. **Cross-Mode Isolation**: Keep decoupled execution tracks (e.g. Cloud vs Local) strictly isolated under `funnel.yaml` `isolation_boundaries`; reuse general algorithmic patterns without cross-mode runtime coupling.
8. **Pure State Core & Counterfactual Tests**: Isolate state transitions, retry/backoff algebra, and scoring policies into pure deterministic modules; every bug fix MUST ship with a counterfactual test that fails on `v(N-1)` and passes on `v(N)`.
9. **Phase-F Last-Mile Parity**: Before declaring delivery complete, run read-only `ratchet delivery audit` to verify branch promotion parity, LAN vs loopback-only port boundaries, and zero-extract ZIP `release.json` SHA-256 parity.
