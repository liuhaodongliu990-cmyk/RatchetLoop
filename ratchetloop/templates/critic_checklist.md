# {{PROJECT_NAME}} Adversarial Critic Red-Team Checklist (Hard Limit <= 100 Lines; 1-In-1-Out)

## Gate A: First-Principles & Anti-Band-Aid Integrity
- [ ] **No Symptom Band-Aids**: Reject diffs that swallow errors (empty `catch`/`except`), inflate timeouts blindly without throughput analysis, or hardcode specific case/test IDs.
- [ ] **No Graveyard Repeats**: Confirm the patch does not repeat any recorded root cause in `memory/graveyard.jsonl` or violate any active `ADR` in `memory/decisions_adr.jsonl`.
- [ ] **Sibling & Cross-Module Parity**: If a contract/schema/prompt changes, verify all sibling consumers and serializers are updated in lockstep.

## Gate B: Anti-Goodhart & Decontamination
- [ ] **Judge != Builder**: Reject any test deletion, `@skip`/`t.Skip`/`#[ignore]` injection, or assertion tolerance relaxation.
- [ ] **Zero Holdout Leakage**: Confirm `ratchet decontaminate` is clean and zero holdout IDs, hashes, or private paths appear in Dev tests or fixtures.

## Gate C: Concurrency, Boundaries & Hygiene
- [ ] **Bounded Resources & Ordering**: Check nil/null/NaN/negative bounds pre-allocation, deterministic goroutine/thread joins before writeback, and atomic temp+rename persistence.
- [ ] **Hygiene & LOC Ceilings**: Verify `ratchet hygiene check-staged` passes (<=512 KB/file, 0 binaries, 0 secrets, LF integrity) and source files stay under `max_file_loc`.
