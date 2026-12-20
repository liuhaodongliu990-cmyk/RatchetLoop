# Wave-XX Blueprint — <Concise Architectural Goal>

- **Schema**: `ratchetloop.wave_plan/v1` (Phase-C Gate — `constitution/loop_paradigm.md`)
- **Base Target Repo Commit**: `ratchet/main` @ `<base_sha>`
- **Author**: `@architect`

---

## 1. Phase B — Verified Shortcomings & First-Principles Root Causes (0 LOC)

- **Observed Symptom**: <Verified failure counts, latency/cost regression, or defect cluster from v(N-1)>
- **Why 1**: <Immediate technical cause>
- **Why 2**: <Deeper structural or algorithmic cause>
- **Why 3**: <Systemic root cause>
- **Broken Invariant**: <Exact formal invariant violated by v(N-1)>

## 2. Cross-Domain Synthesis (>= 2 Canonical Disciplines)

- **Control Theory / Queueing Theory / Formal Methods / Information Theory / ...**:
  1. <Discipline 1 mechanism and why it structurally prevents recurrence>
  2. <Discipline 2 mechanism and mathematical/engineering guarantee>

## 3. Disjoint File-Ownership Matrix (0% Overlap Across Parallel Worktrees)

| Track / Worktree | Owner | Cross-Model Critic | Exclusive File Ownership | Deliverables |
|---|---|---|---|---|
| **Track A** (`wt_a`) | `@builder-a` | `@critic` | `path/to/file_a.py` | <Exact deliverable> |
| **Track B** (`wt_b`) | `@builder-b` | `@examiner-b` | `path/to/file_b.py` | <Exact deliverable> |

## 4. Counterfactual Test Plan & Falsifiable Acceptance Gates

- **Counterfactual Test**: <Test that FAILS on v(N-1) and PASSES on v(N)>
- **Offline Gate (V0 + V1, 0 Cost)**: `ratchet funnel --tier all --base-ref <base_sha>` 100% PASS
- **Metered Gate (V2, if applicable)**: <Exact falsifiable KPI delta & MDL threshold>
