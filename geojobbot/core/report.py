"""Run summary (console + GitHub step summary) and match diagnostics."""
from __future__ import annotations

from ..utils.text import truncate


def diagnostics_rows(evaluated) -> list[dict]:
    rows = []
    for fused, result, rec in evaluated:
        rows.append({
            "canonical_id": rec.canonical_id, "title": rec.title, "company": rec.company,
            "location": rec.location_raw, "score": result.score, "tier": result.tier,
            "breakdown": result.breakdown, "title_kind": result.title_kind,
            "skills": rec.matched_skills, "domains": rec.matched_domains,
            "responsibilities": [h.canonical for h in result.responsibilities],
            "geo_families": result.geo_families, "why_matched": result.why_matched,
            "rejection_reasons": result.rejection_reasons, "description_length": len(fused.description or ""),
            "sources": sorted({r.source_name for r in fused.raws}), "url": rec.apply_url or rec.url,
            "notified": rec.notified,
        })
    rows.sort(key=lambda r: -r["score"])
    return rows


def _status_line(result: dict) -> str:
    detail = result.get("details") or {}
    extra = []
    if result.get("jobs"):
        extra.append(f"{result['jobs']} jobs")
    if result.get("prefiltered_out"):
        extra.append(f"{result['prefiltered_out']} prefiltered")
    if detail.get("boards_checked") is not None:
        extra.append(f"{detail['boards_checked']} boards")
    if result.get("duration_s", 0) >= 1:
        extra.append(f"{round(result['duration_s'])}s")
    if result.get("error"):
        extra.append(truncate(result["error"], 90))
    suffix = f" ({'; '.join(extra)})" if extra else ""
    return f"  {result['name']}: {result['status']}{suffix}"


STATE_WARN_BYTES = 8_000_000   # gzipped; ~210 B a job, so a pruning regression shows here long before R2 minds
INDEX_WARN_BYTES = 1_000_000   # the Worker parses the index on every message, within 10 ms of CPU on Workers Free


def _mb(size: int) -> str:
    return f"{size / 1e6:.2f} MB"


def size_warnings(report: dict) -> list[str]:
    storage = report.get("storage") or {}
    warnings = []
    if (storage.get("state_bytes") or 0) > STATE_WARN_BYTES:
        warnings.append(f"the state is {_mb(storage['state_bytes'])} gzipped (warning above {_mb(STATE_WARN_BYTES)}): "
                        "check that old jobs are still pruned")
    if (storage.get("index_bytes") or 0) > INDEX_WARN_BYTES:
        warnings.append(f"state/index.json is {_mb(storage['index_bytes'])} (warning above {_mb(INDEX_WARN_BYTES)}): "
                        "the Worker may run out of CPU; trim the near misses it lists")
    return warnings


def build_summary(report: dict) -> str:
    lines = ["=" * 60, "RUN SUMMARY", "=" * 60, f"Run {report.get('run_id')} · code {report.get('code') or 'local'}",
             "", "Sources:"]
    for result in report["sources"]:
        lines.append(_status_line(result))
    invalid = report.get("invalid_configured", {})
    if any(invalid.values()):
        lines += ["", "INVALID configured sources (fix sources.toml):"]
        for ats, slugs in invalid.items():
            if slugs:
                lines.append(f"  {ats}: {', '.join(slugs)}")
    unverified = report.get("unverified_configured", {})
    if any(unverified.values()):
        lines += ["", "Unverified configured sources (empty or unexpected response):"]
        for ats, slugs in unverified.items():
            if slugs:
                lines.append(f"  {ats}: {', '.join(slugs)}")
    c = report["counts"]
    lines += [
        "",
        f"Raw jobs collected: {c.get('raw', 0)}",
        f"Prefiltered (irrelevant titles, not stored): {c.get('prefiltered_out', 0)}",
        f"Unique jobs after fusion: {c.get('unique', 0)}",
        f"New jobs: {c.get('new', 0)}",
        f"Already seen: {c.get('already_seen', 0)}",
        f"Updated jobs: {c.get('updated', 0)}",
        "",
        "Matches:",
        f"  High: {c.get('tier_high', 0)}",
        f"  Possible: {c.get('tier_possible', 0)}",
        f"  Rejected: {c.get('tier_rejected', 0)}",
        "",
        "Alerts:",
        f"  Sent: {c.get('alerts_sent', 0)} job(s) in {c.get('messages_sent', 0)} message(s)",
        f"  Failed: {c.get('alerts_failed', 0)}",
        f"  Blocked (stale posting): {c.get('blocked_stale', 0)}",
        f"  Held back (posting found closed): {c.get('held_closed', 0)} of {c.get('liveness_checked', 0)} asked",
        f"  Auto-send: {c.get('autosend_announced', 0)} announced, {c.get('autosend_sent', 0)} sent, "
        f"{c.get('autosend_stopped', 0) + c.get('autosend_cancelled', 0)} stopped, {c.get('autosend_skipped', 0)} left for review, "
        f"{c.get('autosend_failed', 0)} failed; addresses from employers' sites {c.get('autosend_address_from_site', 0)}, "
        f"none found {c.get('autosend_no_address', 0)}",
        f"  Deferred (per-run cap): {c.get('deferred_by_cap', 0)}",
        f"  Muted / hidden or applied / held while paused: {c.get('muted', 0)} / {c.get('hidden', 0)} / {c.get('paused', 0)}",
        f"  Held back, hard visa route (still in /jobs): {c.get('held_hard_route', 0)}",
        f"  Same posting in another town (still in /jobs): {c.get('same_posting_elsewhere', 0)}",
        f"  Pending (Telegram not configured / dry run): {c.get('alerts_pending', 0)}",
        "",
        f"Sponsor registers: {c.get('sponsor_matches', 0)} of this run's jobs are from employers on an official register"
        + (f" (refreshed: {report['sponsor_registers']})" if report.get('sponsor_registers') else ""),
        f"AI second opinion: {c.get('ai_reviewed', 0)} reviewed, {c.get('ai_vetoed', 0)} vetoed, "
        f"{c.get('ai_failed', 0)} failed, {c.get('ai_deferred', 0)} deferred to the next run"
        + (" (stopped by the clock)" if c.get('ai_stopped_by_clock') else "")
        + (f" · near misses read: {c.get('ai_second_chances', 0)}, lifted: {c.get('ai_lifted', 0)}" if c.get('ai_second_chances') else "")
        + (f" · model: {report['ai_model']}" if report.get('ai_model') else ""),
        f"Stored matches rescored from their kept text: {c.get('rescored_from_text', 0)} "
        f"(sponsorship claims withdrawn: {c.get('sponsorship_claims_withdrawn', 0)}) · alerts carried over from earlier runs: "
        f"{c.get('carried_over', 0)}",
        "",
        "Discovery:",
        f"  New boards registered: {report.get('new_boards', {})}",
        f"  Boards known: {c.get('boards_known', 0)}",
        "",
        "R2 / state:",
        f"  Backend: {report['storage']['backend']}",
        f"  State loaded: {'YES' if report['storage']['loaded'] else 'NO'}"
        + (" (first run)" if report['storage'].get('first_run') else "")
        + (f" (restored from {report['storage']['restored_from_backup']})" if report['storage'].get('restored_from_backup') else ""),
        f"  State saved: {'YES' if report['storage']['saved'] else 'NO'}",
        f"  Raw snapshots stored: {report['storage'].get('snapshots', 0)}",
        f"  Jobs in state: {c.get('jobs_in_state', 0)}",
    ]
    storage = report["storage"]
    if storage.get("state_bytes") or storage.get("index_bytes"):
        index = f"{storage['index_bytes']:,} bytes" if storage.get("index_bytes") else "not written"
        lines.append(f"  Sizes: state {storage.get('state_bytes') or 0:,} bytes gzipped · index {index}")
    lines += [f"  WARNING: {warning}" for warning in size_warnings(report)]
    if report.get("artifact_error"):
        lines.append(f"  WARNING: artifacts not written: {report['artifact_error']}")
    lines += [
        "",
        f"HTTP: {report.get('http', {}).get('requests', 0)} requests, "
        f"{report.get('http', {}).get('retries', 0)} retries, errors {report.get('http', {}).get('errors', {})}",
        f"Parser errors: {report.get('parser_errors', {})}",
        f"Run duration: {report.get('duration_s', 0):.0f}s",
    ]
    if report.get("fatal"):
        lines += ["", f"FATAL: {report['fatal']}"]
    return "\n".join(lines)


def build_markdown(report: dict) -> str:
    c = report["counts"]
    md = [f"## Geospatial job bot — run `{report['run_id']}` · code `{report.get('code') or 'local'}`", "",
          f"**High:** {c.get('tier_high', 0)} · **Possible:** {c.get('tier_possible', 0)} · "
          f"**Rejected:** {c.get('tier_rejected', 0)} · **Alerts sent:** {c.get('alerts_sent', 0)} · "
          f"**New jobs:** {c.get('new', 0)}", "", "| Source | Status | Jobs | Seconds | Note |", "|---|---|---|---|---|"]
    for result in report["sources"]:
        note = truncate(result.get("error") or "", 80).replace("|", "/")
        md.append(f"| {result['name']} | {result['status']} | {result.get('jobs', 0)} | {round(result.get('duration_s') or 0)} | {note} |")
    invalid = {k: v for k, v in report.get("invalid_configured", {}).items() if v}
    if invalid:
        md += ["", "### ⚠️ Invalid configured sources"] + [f"- **{k}**: {', '.join(v)}" for k, v in invalid.items()]
    if size_warnings(report):
        md += ["", "### ⚠️ Storage size"] + [f"- {warning}" for warning in size_warnings(report)]
    if report.get("fatal"):
        md += ["", f"### ❌ Fatal: {report['fatal']}"]
    md += ["", "```", build_summary(report), "```"]
    return "\n".join(md)
