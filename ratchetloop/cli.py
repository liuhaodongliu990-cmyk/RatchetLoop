"""Unified `ratchet` CLI for the RatchetLoop Constitutional Ratchet RSI Framework."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Iterable, Optional

import yaml

from ratchetloop import __version__
from ratchetloop.admission_vote import SealedBallot, tally_admission_vote
from ratchetloop.cognitive_distill import verify_distillation_dossier
from ratchetloop.config import load_control_plane_config
from ratchetloop.decontamination import DecontaminationFirewall
from ratchetloop.delivery_audit import audit_release_delivery
from ratchetloop.disk_sentinel import (
    check_disk_space,
    prune_cache_dir_to_budget,
    prune_ephemeral_eval_caches,
    reap_stale_worktrees,
    rotate_run_artifacts,
)
from ratchetloop.funnel import load_funnel_config, run_verification_funnel
from ratchetloop.git_hygiene import HygienePolicy, inspect_staged_commit, run_safe_gc
from ratchetloop.governor import (
    checkpoint_t0_baseline,
    commit_hygienic_local,
    rollback_non_destructive_to_reoptimize,
    snapshot_pre_risky_pass,
)
from ratchetloop.loop_gate import audit_evolving_ceilings, audit_wave_blueprint, compute_mdl_ratchet_score
from ratchetloop.memory_recall import (
    MAX_MEMORY_BRIEF_BYTES,
    build_memory_brief,
    check_memory_index_freshness,
    rebuild_memory_index,
)
from ratchetloop.milestone_ledger import (
    record_wave_milestone,
    sync_markdown_milestones,
    verify_milestone_interlock,
)
from ratchetloop.sandbox import SandboxPolicy, create_worktree, remove_worktree, validate_builder_command
from ratchetloop.scaffold import init_control_plane, install_agent_skill
from ratchetloop.telemetry_gate import audit_eval_telemetry
from ratchetloop.val_gateway import ValBudgetLedger, load_canonical_profile_caps, run_command_through_gateway
from ratchetloop.vcr_replay import load_vcr_cassette


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ratchet",
        description="RatchetLoop — Constitutional Ratchet RSI (CR-RSI) Engineering Control Plane CLI",
    )
    parser.add_argument("--version", action="version", version=f"ratchetloop {__version__}")
    parser.add_argument(
        "--control-plane",
        type=Path,
        default=None,
        help="Path to the RatchetLoop control-plane repository (default: RATCHETLOOP_HOME or auto-detect)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. init
    p_init = sub.add_parser("init", help="Scaffold a new Twin-Repo Control Plane for any target repository")
    p_init.add_argument("--target", type=Path, required=True, help="Path to the target project Git repository")
    p_init.add_argument("--dir", type=Path, required=True, help="Directory to create the control plane in")
    p_init.add_argument("--name", default=None, help="Human-readable project name")
    p_init.add_argument("--worktree-root", type=Path, default=None, help="Short-path directory for isolated worktrees")
    p_init.add_argument("--currency", default="USD", help="Budget currency code (e.g. USD, RMB, EUR)")
    p_init.add_argument("--no-git", action="store_true", help="Skip git init on the new control plane")

    # 2. install-skill
    p_skill = sub.add_parser("install-skill", help="Install RatchetLoop SKILL.md into .agents/skills/ratchetloop/")
    p_skill.add_argument("--workspace", type=Path, default=Path.cwd())

    # 3. status
    sub.add_parser("status", help="Show resolved control-plane status, disk health, evolving ceilings, and budget")

    # 4. sandbox
    p_sb = sub.add_parser("sandbox", help="Manage isolated short-path Git worktrees and command firewall")
    sb_sub = p_sb.add_subparsers(dest="sb_action", required=True)
    p_sb_c = sb_sub.add_parser("create")
    p_sb_c.add_argument("--id", required=True)
    p_sb_c.add_argument("--base", default="HEAD")
    p_sb_c.add_argument("--branch", default=None)
    p_sb_c.add_argument("--no-links", action="store_true")
    p_sb_r = sb_sub.add_parser("remove")
    p_sb_r.add_argument("--id", required=True)
    p_sb_v = sb_sub.add_parser("check-cmd")
    p_sb_v.add_argument("cmd_line", help="Command line to test against Builder firewall")

    # 5. hygiene
    p_hyg = sub.add_parser("hygiene", help="Pre-commit anti-bloat/secret firewall and safe Git GC")
    hyg_sub = p_hyg.add_subparsers(dest="hyg_action", required=True)
    p_hyg_chk = hyg_sub.add_parser("check-staged")
    p_hyg_chk.add_argument("--repo", type=Path, required=True)
    p_hyg_chk.add_argument("--rfc-waiver", action="store_true")
    p_hyg_gc = hyg_sub.add_parser("safe-gc")
    p_hyg_gc.add_argument("--repo", type=Path, required=True)
    p_hyg_gc.add_argument("--baseline-mb", type=float, default=0.0)

    # 6. governor
    p_gov = sub.add_parser("governor", help="Deterministic Twin-Repo Git checkpoints, commits, and non-destructive rollback")
    gov_sub = p_gov.add_subparsers(dest="gov_action", required=True)
    p_t0 = gov_sub.add_parser("checkpoint-t0")
    p_t0.add_argument("--date", default=None)
    p_cl = gov_sub.add_parser("commit-local")
    p_cl.add_argument("--repo", type=Path, required=True)
    p_cl.add_argument("--files", nargs="+", required=True)
    p_cl.add_argument("--message", required=True)
    p_cl.add_argument("--tag", default=None)
    p_t3 = gov_sub.add_parser("snapshot-pre-risky")
    p_t3.add_argument("--label", required=True)
    p_rb = gov_sub.add_parser("rollback-reopt")
    p_rb.add_argument("--golden-tag", required=True)
    p_rb.add_argument("--golden-cp-tag", default=None)
    p_rb.add_argument("--label", required=True)
    p_rb.add_argument("--reason", required=True)

    # 7. sentinel
    p_sen = sub.add_parser("sentinel", help="Disk floor check, stale worktree reaper, cache pruner, artifact rotator")
    p_sen.add_argument("--path", default=".")
    p_sen.add_argument("--hard-floor-gb", type=float, default=15.0)
    p_sen.add_argument("--warn-low-gb", type=float, default=30.0)
    p_sen.add_argument("--reap-stale", action="store_true")
    p_sen.add_argument("--max-age-hours", type=float, default=6.0)
    p_sen.add_argument("--rotate-runs", action="store_true")
    p_sen.add_argument("--ttl-days", type=float, default=30.0)
    p_sen.add_argument("--prune-cache-dir", type=Path, default=None)
    p_sen.add_argument("--cache-budget-gb", type=float, default=4.0)
    p_sen.add_argument("--prune-eval-caches", action="store_true")
    p_sen.add_argument("--eval-cache-roots", type=Path, nargs="*", default=())
    p_sen.add_argument("--eval-stale-hours", type=float, default=12.0)
    p_sen.add_argument("--dry-run", action="store_true")

    # 8. vote
    p_vote = sub.add_parser("vote", help="Tally sealed blind subcommittee admission ballots")
    p_vote.add_argument("--tier", choices=["minor", "major"], required=True)
    p_vote.add_argument("--author", required=True)
    p_vote.add_argument("--ballots-json", type=Path, required=True)
    p_vote.add_argument("--voting-config", type=Path, default=None)

    # 9. milestone
    p_ms = sub.add_parser("milestone", help="Verify interlock, archive reviewer-approved wave, or sync Markdown dossiers")
    ms_sub = p_ms.add_subparsers(dest="ms_action", required=True)
    p_ms_v = ms_sub.add_parser("verify")
    p_ms_v.add_argument("--id", required=True)
    p_ms_v.add_argument("--token", default=None)
    p_ms_w = ms_sub.add_parser("record-wave")
    p_ms_w.add_argument("--track", required=True)
    p_ms_w.add_argument("--base-sha", required=True)
    p_ms_w.add_argument("--diff-sha", required=True)
    p_ms_w.add_argument("--files", nargs="+", required=True)
    p_ms_w.add_argument("--root-cause", required=True)
    p_ms_w.add_argument("--cross-domain", required=True)
    p_ms_w.add_argument("--proof", required=True)
    p_ms_w.add_argument("--closure-ref", required=True)
    p_ms_w.add_argument("--reviewer-model", required=True)
    p_ms_w.add_argument("--reviewer-verdict", required=True)
    p_ms_w.add_argument("--thinking-tier", default="high")
    p_ms_w.add_argument("--verdict", default="MERGED")
    p_ms_w.add_argument("--id", default=None)
    p_ms_w.add_argument("--slug", default=None)
    ms_sub.add_parser("sync-md")

    # 10. gateway
    p_gw = sub.add_parser("gateway", help="Metered validation budget lifecycle & zero-key command execution")
    gw_sub = p_gw.add_subparsers(dest="gw_action", required=True)
    gw_sub.add_parser("status")
    p_gw_tu = gw_sub.add_parser("topup")
    p_gw_tu.add_argument("--profile", required=True)
    p_gw_tu.add_argument("--new-cap", type=float, required=True)
    p_gw_tu.add_argument("--note", required=True)
    p_gw_tu.add_argument("--operator", default="user")
    p_gw_ds = gw_sub.add_parser("record-direct-spend")
    p_gw_ds.add_argument("--milestone", required=True)
    p_gw_ds.add_argument("--profile", required=True)
    p_gw_ds.add_argument("--spent", type=float, required=True)
    p_gw_ds.add_argument("--tokens", type=int, default=0)
    p_gw_ds.add_argument("--requests", type=int, default=1)
    p_gw_ds.add_argument("--evidence", required=True)
    p_gw_ds.add_argument("--note", default="")
    p_gw_rec = gw_sub.add_parser("reconcile-external")
    p_gw_rec.add_argument("--profile", required=True)
    p_gw_rec.add_argument("--provider-total", type=float, required=True)
    p_gw_rec.add_argument("--note", default="")
    p_gw_ex = gw_sub.add_parser("exec")
    p_gw_ex.add_argument("--milestone", required=True)
    p_gw_ex.add_argument("--token", default=None)
    p_gw_ex.add_argument("--profiles-yaml", type=Path, default=None)
    p_gw_ex.add_argument("--slice-cap", type=float, default=5.0)
    p_gw_ex.add_argument("--cassette", type=Path, default=None)
    p_gw_ex.add_argument("--env-map", default=None, help="Optional JSON object mapping child env vars to {profile.base_url}/{profile.api_key}")
    p_gw_ex.add_argument("--cwd", type=Path, default=None)
    p_gw_ex.add_argument("--timeout-sec", type=int, default=900)
    p_gw_ex.add_argument("cmd", nargs=argparse.REMAINDER, help="Command to execute (prefix with --)")

    # 11. vcr
    p_vcr = sub.add_parser("vcr", help="Inspect recorded VCR cassettes for offline 0-cost replay")
    vcr_sub = p_vcr.add_subparsers(dest="vcr_action", required=True)
    p_vcr_i = vcr_sub.add_parser("inspect")
    p_vcr_i.add_argument("--cassette", type=Path, required=True)

    # 12. funnel
    p_fun = sub.add_parser("funnel", help="Run config-driven V0/V1 verification funnel against a repo/worktree")
    p_fun.add_argument("--repo", type=Path, default=None)
    p_fun.add_argument("--tier", choices=["v0", "v1", "all"], default="all")
    p_fun.add_argument("--base-ref", default=None)
    p_fun.add_argument("--config", type=Path, default=None)

    # 13. memory
    p_mem = sub.add_parser("memory", help="Rebuild FTS5 index, check freshness, or generate <4KB MemoryBrief")
    mem_sub = p_mem.add_subparsers(dest="mem_action", required=True)
    mem_sub.add_parser("rebuild")
    mem_sub.add_parser("freshness")
    p_mem_r = mem_sub.add_parser("recall")
    p_mem_r.add_argument("--query", nargs="+", required=True)
    p_mem_r.add_argument("--max-bytes", type=int, default=MAX_MEMORY_BRIEF_BYTES)

    # 14. loop
    p_lp = sub.add_parser("loop", help="6-Phase Anti-Rushing Loop Gate, evolving ceilings, and MDL ratchet score")
    lp_sub = p_lp.add_subparsers(dest="lp_action", required=True)
    p_lp_p = lp_sub.add_parser("check-plan")
    p_lp_p.add_argument("--plan", type=Path, required=True)
    p_lp_p.add_argument("--min-whys", type=int, default=3)
    p_lp_p.add_argument("--min-disciplines", type=int, default=2)
    lp_sub.add_parser("check-evolving")
    p_lp_m = lp_sub.add_parser("mdl-score")
    p_lp_m.add_argument("--input-json", type=Path, required=True)

    # 15. decontaminate
    p_dec = sub.add_parser("decontaminate", help="Scan candidate Dev fixture JSON against Holdout leak rules")
    p_dec.add_argument("--fixture", type=Path, required=True)
    p_dec.add_argument("--holdout-ids", nargs="*", default=())

    # 16. telemetry (CR-RSI v0.2.0)
    p_tel = sub.add_parser("telemetry", help="Fail-closed runtime evaluation telemetry & anti-silent-fallback gate")
    tel_sub = p_tel.add_subparsers(dest="tel_action", required=True)
    p_tel_chk = tel_sub.add_parser("check")
    p_tel_chk.add_argument("--eval-dir", type=Path, required=True)
    p_tel_chk.add_argument("--max-fallback-rate", type=float, default=0.25)
    p_tel_chk.add_argument("--max-empty-summary-rate", type=float, default=0.0)
    p_tel_chk.add_argument("--gateway-log", type=Path, default=None)

    # 17. distill (CR-RSI v0.2.0)
    p_dis = sub.add_parser("distill", help="Validate dual-examiner arbitration, cognitive strategy & stage review certs")
    dis_sub = p_dis.add_subparsers(dest="dis_action", required=True)
    p_dis_v = dis_sub.add_parser("verify")
    p_dis_v.add_argument("--dossier", type=Path, required=True)

    # 18. delivery (CR-RSI v0.2.0 Phase F)
    p_del = sub.add_parser("delivery", help="Phase-F read-only promotion, network boundary & release ZIP parity audit")
    del_sub = p_del.add_subparsers(dest="del_action", required=True)
    p_del_a = del_sub.add_parser("audit")
    p_del_a.add_argument("--repo", type=Path, default=None)
    p_del_a.add_argument("--spec", type=Path, required=True)

    return parser


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "init":
        rep = init_control_plane(
            args.dir,
            args.target,
            project_name=args.name,
            worktree_root=args.worktree_root,
            currency=args.currency,
            init_git=not args.no_git,
        )
        _print_json(rep)
        return 0

    if args.command == "install-skill":
        _print_json(install_agent_skill(args.workspace))
        return 0

    cfg = load_control_plane_config(args.control_plane)

    if args.command == "status":
        disk = check_disk_space(cfg.control_plane_root)
        ev = audit_evolving_ceilings(cfg.evolving_dir)
        budget = ValBudgetLedger(cfg.budget_ledger_path, currency=cfg.currency).snapshot() if cfg.budget_ledger_path.is_file() else "uninitialized"
        _print_json(
            {
                "version": __version__,
                "control_plane_root": str(cfg.control_plane_root),
                "target_repo": str(cfg.target_repo),
                "worktree_root": str(cfg.worktree_root),
                "integration_branch": cfg.integration_branch,
                "disk": disk,
                "evolving_ceilings": ev,
                "budget": budget,
            }
        )
        return 0 if disk["healthy_to_proceed"] and ev["passed"] else 2

    if args.command == "sandbox":
        pol = SandboxPolicy.from_boundaries(cfg.boundaries)
        if args.sb_action == "create":
            res = create_worktree(
                args.id,
                cfg.target_repo,
                cfg.worktree_root,
                base_ref=args.base,
                branch_name=args.branch,
                policy=pol,
                sandbox_gitconfig=cfg.sandbox_gitconfig_path,
                mount_shared_links=not args.no_links,
            )
            _print_json(res)
            return 0
        if args.sb_action == "remove":
            res = remove_worktree(
                args.id,
                cfg.target_repo,
                cfg.worktree_root,
                policy=pol,
                sandbox_gitconfig=cfg.sandbox_gitconfig_path,
            )
            _print_json(res)
            return 0
        if args.sb_action == "check-cmd":
            ok, reason = validate_builder_command(args.cmd_line, policy=pol)
            _print_json({"allowed": ok, "reason": reason})
            return 0 if ok else 2

    if args.command == "hygiene":
        pol = HygienePolicy.from_boundaries(cfg.boundaries)
        if args.hyg_action == "check-staged":
            rep = inspect_staged_commit(args.repo, policy=pol, rfc_waiver=args.rfc_waiver)
            _print_json(rep)
            return 0 if rep["passed"] else 2
        if args.hyg_action == "safe-gc":
            rep = run_safe_gc(args.repo, baseline_mb=args.baseline_mb or pol.baseline_dot_git_mb)
            _print_json(rep)
            return 2 if rep["bloat_alert"] else 0

    if args.command == "governor":
        if args.gov_action == "checkpoint-t0":
            res = checkpoint_t0_baseline(
                cfg.target_repo,
                cfg.control_plane_root,
                date_str=args.date,
                integration_branch=cfg.integration_branch,
                staging_branch=cfg.staging_branch,
                target_tag_prefix=cfg.target_tag_prefix,
                cp_tag_prefix=cfg.control_plane_tag_prefix,
                cfg=cfg,
            )
            _print_json(res)
            return 0
        if args.gov_action == "commit-local":
            res = commit_hygienic_local(args.repo, args.files, args.message, tag_name=args.tag, cfg=cfg)
            _print_json(res)
            return 0
        if args.gov_action == "snapshot-pre-risky":
            res = snapshot_pre_risky_pass(
                args.label,
                cfg.target_repo,
                cfg.control_plane_root,
                target_ref=cfg.integration_branch,
                target_tag_prefix=cfg.target_tag_prefix,
                cp_tag_prefix=cfg.control_plane_tag_prefix,
                cfg=cfg,
            )
            _print_json(res)
            return 0
        if args.gov_action == "rollback-reopt":
            res = rollback_non_destructive_to_reoptimize(
                args.golden_tag,
                args.label,
                args.reason,
                cfg.target_repo,
                cfg.control_plane_root,
                golden_cp_tag=args.golden_cp_tag,
                active_branch=cfg.integration_branch,
                target_tag_prefix=cfg.target_tag_prefix,
                cfg=cfg,
            )
            _print_json(res)
            return 0

    if args.command == "sentinel":
        rep = {}
        if args.reap_stale:
            rep["reaper"] = reap_stale_worktrees(cfg.worktree_root, cfg.target_repo, max_age_hours=args.max_age_hours)
        if args.rotate_runs:
            rep["rotator"] = rotate_run_artifacts(cfg.runs_dir, ttl_days=args.ttl_days)
        if args.prune_cache_dir is not None:
            rep["cache_prune"] = prune_cache_dir_to_budget(args.prune_cache_dir, budget_gb=args.cache_budget_gb)
        if args.prune_eval_caches:
            roots = list(args.eval_cache_roots) if args.eval_cache_roots else [cfg.runs_dir]
            rep["eval_cache_prune"] = prune_ephemeral_eval_caches(
                roots,
                stale_hours=args.eval_stale_hours,
                dry_run=args.dry_run,
            )
        rep["disk"] = check_disk_space(args.path, hard_floor_gb=args.hard_floor_gb, warn_low_gb=args.warn_low_gb)
        _print_json(rep)
        return 0 if rep["disk"]["healthy_to_proceed"] else 2

    if args.command == "vote":
        raw = json.loads(args.ballots_json.read_text(encoding="utf-8"))
        ballots = [SealedBallot(**item) for item in raw]
        vpath = args.voting_config or cfg.voting_config_path
        res = tally_admission_vote(args.tier, args.author, ballots, voting_config_path=vpath)
        _print_json(res)
        return 0 if res["approved_for_validation"] or res["outcome"] == "DEFER_BATCH_MORE" else 2

    if args.command == "milestone":
        if args.ms_action == "verify":
            st = verify_milestone_interlock(cfg.milestones_dir, args.id, interlock_token=args.token)
            _print_json({"verified": True, "milestone_id": st["milestone_id"], "tier": st["update_tier"]})
            return 0
        if args.ms_action == "record-wave":
            rec = record_wave_milestone(
                cfg.milestones_dir,
                track=args.track,
                base_sha=args.base_sha,
                candidate_diff_sha=args.diff_sha,
                touched_files=args.files,
                root_cause_chain=args.root_cause,
                cross_domain_rationale=args.cross_domain,
                v0_v1_proof=args.proof,
                closure_ref=args.closure_ref,
                reviewer_model=args.reviewer_model,
                reviewer_verdict=args.reviewer_verdict,
                reviewer_thinking_tier=args.thinking_tier,
                final_verdict=args.verdict,
                currency=cfg.currency,
                milestone_id=args.id,
                slug=args.slug,
            )
            _print_json(rec)
            return 0
        if args.ms_action == "sync-md":
            _print_json(sync_markdown_milestones(cfg.milestones_dir, currency=cfg.currency))
            return 0

    if args.command == "gateway":
        canonical_caps = load_canonical_profile_caps(cfg.constitution_dir / "rate_card.yaml")
        if args.gw_action == "status":
            ledger = ValBudgetLedger(cfg.budget_ledger_path, canonical_caps or None, currency=cfg.currency)
            _print_json(ledger.snapshot())
            return 0
        if args.gw_action == "topup":
            ledger = ValBudgetLedger(cfg.budget_ledger_path, canonical_caps or None, currency=cfg.currency)
            res = ledger.apply_authorized_topup(args.profile, args.new_cap, args.note, operator=args.operator)
            _print_json(res)
            return 0
        if args.gw_action == "record-direct-spend":
            ledger = ValBudgetLedger(cfg.budget_ledger_path, canonical_caps or None, currency=cfg.currency)
            res = ledger.record_direct_spend(
                milestone_id=args.milestone,
                profile_key=args.profile,
                spent=args.spent,
                total_tokens=args.tokens,
                completed_requests=args.requests,
                evidence_ref=args.evidence,
                note=args.note,
            )
            _print_json(res)
            return 0
        if args.gw_action == "reconcile-external":
            ledger = ValBudgetLedger(cfg.budget_ledger_path, canonical_caps or None, currency=cfg.currency)
            res = ledger.reconcile_provider_balance(args.profile, args.provider_total, note=args.note)
            _print_json(res)
            return 0
        if args.gw_action == "exec":
            cmd_tokens = list(args.cmd)
            if cmd_tokens and cmd_tokens[0] == "--":
                cmd_tokens = cmd_tokens[1:]
            env_map = json.loads(args.env_map) if args.env_map else None
            res = run_command_through_gateway(
                cmd_tokens,
                milestone_id=args.milestone,
                milestones_dir=cfg.milestones_dir,
                profiles_yaml_path=args.profiles_yaml or cfg.local_profiles_path,
                ledger_path=cfg.budget_ledger_path,
                gateway_log_path=cfg.gateway_log_path,
                cwd=args.cwd,
                slice_cap=args.slice_cap,
                interlock_token=args.token,
                cassette_path=args.cassette,
                env_mapping=env_map,
                sandbox_policy=SandboxPolicy.from_boundaries(cfg.boundaries),
                sandbox_gitconfig=cfg.sandbox_gitconfig_path,
                timeout_sec=args.timeout_sec,
            )
            _print_json(res)
            return 0 if res["exit_code"] == 0 and not res["budget_capped_tripped"] else 2

    if args.command == "vcr":
        if args.vcr_action == "inspect":
            recs = load_vcr_cassette(args.cassette)
            _print_json(
                {
                    "cassette_file": args.cassette.name,
                    "clean_2xx_records": len(recs),
                    "models": sorted({r.model for r in recs if r.model}),
                    "content_types": sorted({r.content_type for r in recs if r.content_type}),
                    "policy_violations": sum(1 for r in recs if not r.policy_verified),
                }
            )
            return 0

    if args.command == "funnel":
        fcfg = load_funnel_config(args.config) if args.config else cfg.funnel
        target = args.repo or cfg.target_repo
        rep = run_verification_funnel(
            target,
            fcfg,
            tier=args.tier,
            base_ref=args.base_ref,
            sandbox_policy=SandboxPolicy.from_boundaries(cfg.boundaries),
            sandbox_gitconfig=cfg.sandbox_gitconfig_path,
        )
        _print_json(rep.to_dict())
        return 0 if rep.passed else 2

    if args.command == "memory":
        if args.mem_action == "rebuild":
            _print_json(rebuild_memory_index(cfg.memory_dir))
            return 0
        if args.mem_action == "freshness":
            rep = check_memory_index_freshness(cfg.memory_dir)
            _print_json(rep)
            return 0 if rep["fresh"] else 2
        if args.mem_action == "recall":
            rep = build_memory_brief(
                args.query,
                cfg.memory_dir,
                target_repo=cfg.target_repo,
                budget_ledger_path=cfg.budget_ledger_path,
                max_bytes=args.max_bytes,
            )
            print(rep["brief_markdown"])
            return 0

    if args.command == "loop":
        if args.lp_action == "check-plan":
            text = args.plan.read_text(encoding="utf-8")
            res = audit_wave_blueprint(
                text,
                min_whys_depth=args.min_whys,
                min_disciplines=args.min_disciplines,
            )
            _print_json(res.__dict__)
            return 0 if res.passed else 2
        if args.lp_action == "check-evolving":
            res = audit_evolving_ceilings(cfg.evolving_dir)
            _print_json(res)
            return 0 if res["passed"] else 2
        if args.lp_action == "mdl-score":
            data = json.loads(args.input_json.read_text(encoding="utf-8"))
            res = compute_mdl_ratchet_score(**data)
            _print_json(res)
            return 0 if res["accepted"] else 2

    if args.command == "decontaminate":
        payload = json.loads(args.fixture.read_text(encoding="utf-8"))
        fw = DecontaminationFirewall(holdout_case_ids=args.holdout_ids)
        res = fw.check_payload_clean(payload)
        _print_json({"clean": res.clean, "violations": res.violations})
        return 0 if res.clean else 2

    if args.command == "telemetry":
        if args.tel_action == "check":
            rep = audit_eval_telemetry(
                args.eval_dir,
                max_fallback_rate=args.max_fallback_rate,
                max_empty_summary_rate=args.max_empty_summary_rate,
                gateway_log_path=args.gateway_log,
            )
            _print_json(rep)
            return 0 if rep["passed"] else 2

    if args.command == "distill":
        if args.dis_action == "verify":
            dossier = json.loads(args.dossier.read_text(encoding="utf-8"))
            rep = verify_distillation_dossier(dossier)
            _print_json(rep)
            return 0 if rep["passed"] else 2

    if args.command == "delivery":
        if args.del_action == "audit":
            raw_spec = yaml.safe_load(args.spec.read_text(encoding="utf-8"))
            spec = raw_spec if isinstance(raw_spec, dict) else {}
            target = args.repo or cfg.target_repo
            rep = audit_release_delivery(target, spec)
            _print_json(rep)
            return 0 if rep["passed"] else 2

    return 1


if __name__ == "__main__":
    sys.exit(main())
