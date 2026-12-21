# {{PROJECT_NAME}} Adversarial Critic Red-Team Checklist (Hard Limit <= 100 Lines; 1-In-1-Out)

## Gate A: First-Principles, Anti-Band-Aid & Silent-Fallback Integrity
- [ ] **No Symptom Band-Aids**: Reject diffs that swallow errors (empty `catch`/`except`), inflate timeouts blindly without throughput analysis, or hardcode specific case/test IDs.
- [ ] **Zero Silent Fallbacks**: Reject any degradation/fallback path that fails to emit explicit `WARN` telemetry or leaves decisive verdicts with empty evidence summaries (`ratchet telemetry check`).
- [ ] **No Graveyard Repeats**: Confirm the patch does not repeat any recorded root cause in `memory/graveyard.jsonl` or violate any active `ADR` in `memory/decisions_adr.jsonl`.
- [ ] **Sibling & Cross-Module Parity**: If a contract/schema/prompt changes, verify all sibling consumers and serializers are updated in lockstep.

## Gate B: Anti-Goodhart, Uniform Thinking & Decontamination
- [ ] **Judge != Builder & Per-Stage Sign-Off**: Reject any test deletion, `@skip`/`t.Skip`/`#[ignore]` injection, assertion tolerance relaxation, or missing independent Architect `APPROVED` certificate.
- [ ] **Uniform Full-Depth Thinking**: Reject any downgraded reasoning tier (`-low`/`-medium`/`-minimal`/`flash-lite`) on voting, judging, or extraction paths.
- [ ] **Zero Holdout Leakage**: Confirm `ratchet decontaminate` is clean and zero holdout IDs, hashes, or private paths appear in Dev tests or fixtures.

## Gate C: Isolation, Concurrency, Hygiene & Delivery Parity
- [ ] **Cross-Mode Isolation**: Verify isolated execution paths (e.g. Cloud vs Local) do not share mutable coupling or leak symbols across boundaries (`v0_isolation_boundaries`).
- [ ] **Bounded Resources & Ordering**: Check nil/null/NaN/negative bounds pre-allocation, deterministic goroutine/thread joins before writeback, and atomic temp+rename persistence.
- [ ] **Hygiene, LOC & Phase-F Parity**: Verify `ratchet hygiene check-staged` passes (`<=512 KB/file`, 0 binaries/secrets, LF integrity), files stay under `max_file_loc`, and release bundles pass `ratchet delivery audit`.
