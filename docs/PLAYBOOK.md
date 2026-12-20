# RatchetLoop Operational Playbook

Step-by-step guide to running disciplined 5-Phase Constitutional Ratchet Loops on any software repository.

---

## Step 0: One-Time Bootstrap

```bash
# 1. Create the Twin-Repo Control Plane alongside your target repo
ratchet init \
  --target /path/to/my-app \
  --dir /path/to/my-app-ratchet \
  --name my-app \
  --currency USD

# 2. Customize constitution/funnel.yaml, constitution/north_star.yaml, and constitution/boundaries.yaml
#    - Add your V0 unit-test commands & Layer-0 symbol_locks to funnel.yaml
#    - Add protected production ports/hosts/deploy paths to boundaries.yaml
#    - Define your track objective weights & MDL penalties in north_star.yaml

# 3. Lock T0 golden twin-repo baseline tags & create local `ratchet/main`
ratchet --control-plane /path/to/my-app-ratchet governor checkpoint-t0

# 4. (Optional) Install the Agent Skill so coding agents follow the 5-Phase protocol
ratchet install-skill --workspace /path/to/my-app
```

---

## Running Wave N (The 5-Phase Loop)

### Phase A — Empirical Capture
Collect clean telemetry from `v(N-1)`: benchmark latencies, failing test buckets, VCR cassette stats, or holdout evaluation summaries. Check system health first:

```bash
ratchet --control-plane /path/to/my-app-ratchet status
```

### Phase B — Unhurried 0-LOC Post-Mortem
**Write ZERO code during Phase B.**

1. Recall institutional memory so you never repeat a past dead end:
   ```bash
   ratchet --control-plane /path/to/my-app-ratchet memory rebuild
   ratchet --control-plane /path/to/my-app-ratchet memory recall --query scheduler retry cache
   ```
2. Diagnose `v(N-1)` failures using **First-Principles 5-Whys** ($\ge 3$ levels deep) to identify the exact **Broken Invariant**.
3. Synthesize structural mechanisms across **$\ge 2$ canonical engineering disciplines** (e.g., Control Theory + Queueing Theory, or Formal Methods + Compiler/Cache Architecture).

### Phase C — Lock Iteration Blueprint (`memory/plans/wave_NN_plan.md`)
Copy `memory/plans/TEMPLATE_wave_plan.md` to `memory/plans/wave_01_plan.md`, complete all 4 sections (including a **0% overlap Disjoint File-Ownership Matrix** if using parallel builders), and validate deterministically:

```bash
ratchet --control-plane /path/to/my-app-ratchet loop check-plan \
  --plan /path/to/my-app-ratchet/memory/plans/wave_01_plan.md
```

### Phase D — Isolated Execution + Adversarial Cross-Model Critic
1. Create a pre-risky T3 snapshot if touching critical subsystems:
   ```bash
   ratchet --control-plane /path/to/my-app-ratchet governor snapshot-pre-risky --label wave01
   ```
2. Spawn isolated worktree(s) from `ratchet/main`:
   ```bash
   ratchet --control-plane /path/to/my-app-ratchet sandbox create --id wt01 --base ratchet/main
   ```
3. Implement changes + counterfactual tests strictly inside `wt01`.
4. Run an **Adversarial Cross-Model Critic** against `evolving/critic_checklist.md` (different model/role from Builder).
5. Run the 0-cost offline verification funnel and commit hygienically:
   ```bash
   ratchet --control-plane /path/to/my-app-ratchet funnel --repo /path/to/wt01 --tier all --base-ref HEAD
   ratchet --control-plane /path/to/my-app-ratchet governor commit-local \
     --repo /path/to/wt01 \
     --files src/retry.py tests/test_retry.py \
     --message "feat(wave-01): bounded AIMD backoff"
   ```

### Phase E — Metered Validation, MDL Ratchet & Institutionalization
1. **Blind Admission Vote** (if metered V2 validation is needed):
   ```bash
   ratchet --control-plane /path/to/my-app-ratchet vote \
     --tier major \
     --author builder-a \
     --ballots-json ballots_wave01.json
   ```
2. **Mint `MS-XXXX` Dossier & Run Gateway** (via Python API `start_pre_validation_milestone` + `ValidationMeteringGateway`) so real API keys never enter child processes and clean responses auto-record into a VCR cassette for future 0-cost V1 replays.
3. **Evaluate MDL-Penalized Net Utility**:
   ```bash
   ratchet --control-plane /path/to/my-app-ratchet loop mdl-score --input-json wave01_metrics.json
   ```
4. **Accept or Roll Back Non-Destructively**:
   - **Pass**: Squash-ratchet onto `ratchet/main` (`ratchet_squash_merge_worktree`), finalize `MS-XXXX`, remove worktree, update `decisions_adr.jsonl` / `evolving/`, rebuild FTS5 index, and verify `ratchet loop check-evolving`.
   - **Fail**: Archive rejected worktree (`archive_rejected_worktree` saves `.patch` + logs `graveyard.jsonl`) OR run `ratchet governor rollback-reopt` to rewind code & `evolving/` while keeping `memory/` 100% intact.

---

## Human Release Promotion (`ratchet/main` $\rightarrow$ `main`)

RatchetLoop NEVER touches `main`/`master` and NEVER runs `git push`. When a campaign concludes, a human maintainer reviews and promotes at their own pace:

```bash
cd /path/to/my-app
git log --oneline main..ratchet/main
git diff --stat main..ratchet/main
# Review, merge, and push manually once satisfied.
```
