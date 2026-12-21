# RatchetLoop Configuration Reference

All constitutional governance files live under `<control-plane>/constitution/` and are loaded by `ratchetloop.config.load_control_plane_config`.

## 1. `constitution/north_star.yaml`
Defines target repository linkage, branches, role separation, optimization tracks, MDL complexity penalty rates, anti-goals, and stopping rules.

- `target_repo`: Absolute or relative path to the target project Git repository.
- `integration_branch`: Local branch where verified waves squash-ratchet (default: `ratchet/main`).
- `staging_branch`: Optional staging integration branch (default: `ratchet/staging`).
- `tracks.<name>.min_delta_u`: Minimum MDL-adjusted net utility gain required to accept a ratchet.
- `tracks.<name>.mdl_lambda`: Weight $\lambda$ applied to MDL complexity penalty.
- `mdl_complexity_penalties`: Per-unit costs (`net_loc_added_per_100`, `prompt_or_config_bytes_per_1kb`, `new_external_dependency`, `new_hyperparameter`, `v0_wall_time_over_target_per_sec`).

## 2. `constitution/boundaries.yaml`
Enforces physical, filesystem, process, and Git boundaries:

- `sandbox.worktree_root`: Ultra-short directory path for Git worktrees (important on Windows when `LongPathsEnabled = 0`).
- `sandbox.shared_dir_links`: List of `{ target, worktree_rel }` entries mounted via NTFS junction (Windows) or symlink (POSIX) and guaranteed to be unlinked before worktree deletion.
- `hard_locked_deny_all`: Globs blocked from ever being staged (secrets, local configs, holdouts, certs).
- `git_checkpoint_and_anti_bloat_firewall.pre_commit_size_and_artifact_blocker`:
  - `max_single_staged_file_kb` (default `512`)
  - `max_commit_staged_delta_kb` (default `2048`)
  - `reject_null_byte_or_non_utf8_blobs` (default `true`)
  - `lf_strict_globs`: Paths that fail commit if any `\r` byte is present.
  - `forbidden_extensions` & `forbidden_build_and_heavy_dirs`.
- `process_isolation`:
  - `env_strip_patterns`: Glob patterns stripped from all child subprocess environments.
  - `blocked_host_ports` & `blocked_hosts`: Host ports/IPs blocked in Builder command checks.
  - `forbid_executables_in_builder` & `forbid_mutation_commands`.

## 3. `constitution/funnel.yaml`
Declarative V0/V1 verification suite:

- `enable_test_tamper_guard`: Blocks test deletions and `@pytest.mark.skip` / `t.Skip` / `.skip(` / `#[ignore]` injections in unified diffs.
- `symbol_locks`: List of `{ path, required_regex, forbidden_regex }` checked on every V0 run.
- `max_file_loc`: `{ max_loc, include_globs, exclude_globs }` preventing monolithic file growth (automatically skips `@generated` / `Code generated ... DO NOT EDIT` files).
- `isolation_boundaries`: List of `{ name, mode_a_globs, mode_b_globs, protected_globs, forbidden_symbols, waiver_marker }` enforcing strict decoupling across twin execution modes (e.g. Cloud vs Local).
- `lf_strict_globs`: Hash-sensitive files verified for zero CRLF/NUL bytes.
- `forbidden_diff_patterns`: List of `{ name, regex }` scanned across newly added `+` lines in the diff.
- `v0_commands` & `v1_commands`: List of `{ name, command, cwd, timeout_sec }` run inside the scrubbed sandbox environment.

## 4. `constitution/validation_voting.yaml`
Configures separation-of-powers blind admission panels:

- `voting_protocol.forbid_builder_self_voting`: Rejects any ballot from `patch_author`.
- `voting_protocol.forbid_downgraded_models`: Blocks empty or downgraded thinking-tier model names (`-low`, `-medium`, `-minimal`, `-off`, `-disabled`, `flash-lite`).
- `voting_protocol.enforce_seat_model_binding`: When a roster seat declares `required_model` (or `model`), enforces exact (or `*` prefix) matching on submitted ballots.
- `voting_protocol.mandatory_recusal`: Seat forced to recuse when authoring a patch (`applies_to_seat`) plus `alternate_delegate_pool`.
- `panels.minor_v2_smoke_panel` & `panels.major_v2_full_panel`: `seats_total`, `quorum_approve_min`, `quorum_approve_min_on_recusal_without_delegate`, `max_vetoes_allowed`, and `roster`.

## 5. `constitution/val_profiles.local.yaml` (Gitignored!)
Copy from `val_profiles.example.yaml` and fill real upstream API credentials ONLY here:

```yaml
currency: USD
profiles:
  primary:
    upstream_base_url: "https://api.provider.com/v1"
    model: "model-name"
    api_key: "sk-..."
    lifetime_hard_cap:
      max_cost: 25.00
    rate_card_per_1m:
      input_uncached: 1.00
      input_cached: 0.10
      output_and_reasoning: 4.00
```

This file is permanently gitignored and blocked by `git_hygiene.py`.
