"""Command-line entry point.

  python -m geojobbot run                 full run (DRY_RUN=true to print alerts instead of sending)
  python -m geojobbot validate-sources    check every configured ATS board / career site / feed
  python -m geojobbot diagnose URL        fetch one public URL, extract and explain the score
  python -m geojobbot score --title T [--description-file F] [--location L]   offline scoring
  python -m geojobbot evaluate [--file F] [--verbose] [--real]   measure the matcher on labelled postings (tests/eval/jobs.toml)
  python -m geojobbot documents init --cv-en-html F ...   install the owner's CV and letter as protected masters
  python -m geojobbot apply --title T --company C --description-file F   CV and letter for one job (or --code CODE)
  python -m geojobbot send FOLDER --to ADDRESS [--test] [--dry-run]   e-mail a prepared application in its language
  python -m geojobbot send-due [--check]   the send run: due automatic applications and /sendto requests
  python -m geojobbot autofill export       the profile the browser extension (extension/) fills application forms from
  python -m geojobbot inspect [--job Q] [--sources] [--boards STATUS] [--run latest [--grep Q]]
  python -m geojobbot selftest-r2         live R2 round-trip under selftest/ (never touches state)
  python -m geojobbot selftest-telegram   send one test message
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import sys
import uuid

from .config import load_settings
from .core.pipeline import API_HOST_DELAYS, SecretRedactingFilter, ConfigError, Pipeline, build_store
from .matching.matcher import score_job
from .scrapers.ats.base import ATSAdapter
from .scrapers.ats.detect import detect, parse_board_url
from .scrapers.ats.more_ats import all_adapters
from .scrapers.base import RunContext
from .scrapers.generic import extract_jobs
from .storage.base import StorageError
from .storage.state import ConcurrentModificationError, StateManager
from .utils.dates import utcnow
from .utils.http import FetchError, HttpClient
from .utils.location import parse_location
from .utils.robots import RobotsCache


def _setup_logging(settings) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    handler.addFilter(SecretRedactingFilter(settings.secrets()))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(getattr(logging, (settings.log_level or "INFO").upper(), logging.INFO))
    for noisy in ("botocore", "boto3", "urllib3", "s3transfer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _light_ctx(settings, state=None):
    client = HttpClient(settings.user_agent, default_delay=settings.default_host_delay, host_delays=API_HOST_DELAYS,
                        timeout=settings.http_timeout)
    client.robots = RobotsCache(client, settings.robots_agent_token)
    from .core.boards import BoardRegistry
    state = state if state is not None else {"boards": {}, "cursors": {}, "page_cache": {}}
    now = utcnow()
    return RunContext(settings, client, state, run_id="cli", now=now, registry=BoardRegistry(state, now),
                      match_config=settings.match_config())


def _print_score(title, description, location_raw, settings, remote_flag=None, workplace=None):
    loc = parse_location(location_raw, remote_flag, workplace)
    result = score_job(title, description, loc.to_dict(), settings.match_config())
    print(f"  Title:     {title}")
    print(f"  Location:  {loc.display()}  (remote={loc.remote}, scope={loc.remote_scope})")
    print(f"  Score:     {result.score}/100  tier={result.tier}  title_kind={result.title_kind}")
    print(f"  Breakdown: {result.breakdown}")
    print(f"  Skills:    {[h.canonical + (' (' + h.qualifier + ')' if h.qualifier else '') for h in result.skills]}")
    print(f"  Domains:   {result.domain_names}")
    print(f"  Geo signal families: {result.geo_families}")
    print(f"  Why:       {result.why_matched}")
    print(f"  Rejection: {result.rejection_reasons or '-'}")
    print(f"  Description length: {len(description or '')}")
    return result


def cmd_run(settings, args) -> int:
    code, _ = Pipeline(settings).run()
    return code


def cmd_validate(settings, args) -> int:
    ctx = _light_ctx(settings)
    adapters = all_adapters()
    ats_cfg = (settings.sources or {}).get("ats", {}) or {}
    problems = 0
    print(f"{'ATS':<16}{'BOARD':<40}{'STATUS':<18}{'LISTED':>7}  NOTE")
    for ats, slugs in ats_cfg.items():
        adapter = adapters.get(ats)
        if adapter is None:
            print(f"{ats:<16}{'(unknown ATS in sources.toml)':<40}")
            problems += 1
            continue
        for slug in slugs or []:
            ref = parse_board_url(ats, slug)
            if ref is None:
                print(f"{ats:<16}{slug[:39]:<40}{'INVALID':<18}{'':>7}  not a {ats.capitalize()} career-site URL")
                problems += 1
                continue
            try:
                res = adapter.fetch_board(ctx, ref, geo_context=True, variant=None, company_hint=None)
            except FetchError as exc:
                res = ATSAdapter.error_result(exc)
            except Exception as exc:
                from .scrapers.ats.base import BoardResult
                res = BoardResult("SCHEMA_MISMATCH", error=f"{type(exc).__name__}: {exc}")
            if res.status != "VALID":
                problems += 1
            print(f"{ats:<16}{ref.slug[:39]:<40}{res.status:<18}{res.listed:>7}  {res.error or ''}")
    for site in (settings.sources or {}).get("career_sites", []) or []:
        try:
            ctx.client.get(site["url"])
            status, note = "REACHABLE", ""
        except FetchError as exc:
            status, note = exc.kind, str(exc)
            problems += 1
        print(f"{'career_site':<16}{site.get('name', site['url'])[:39]:<40}{status:<18}{'':>7}  {note}")
    print(f"\n{problems} source(s) need attention" if problems else "\nAll configured sources look valid")
    return 3 if problems else 0


def cmd_diagnose(settings, args) -> int:
    ctx = _light_ctx(settings)
    url = args.url
    native, board = detect(url)
    jobs = None
    if board is not None:
        adapter = all_adapters().get(board.ats)
        print(f"ATS detected: {board.ats} board={board.slug} native_id={native}")
        try:
            if native and adapter is not None:
                jobs = adapter.fetch_job(ctx, url)
            if jobs is None and adapter is not None:
                res = adapter.fetch_board(ctx, board, geo_context=True, variant=None, company_hint=None)
                print(f"Board status: {res.status} listed={res.listed} prefiltered_out={res.prefiltered_out} {res.error or ''}")
                jobs = res.jobs
        except FetchError as exc:
            print(f"Fetch failed: {exc}")
            return 1
    if jobs is None:
        try:
            response = ctx.client.get(url)
        except FetchError as exc:
            print(f"Fetch failed: {exc}")
            return 1
        extraction = extract_jobs(response.text, response.url or url, ctx.now)
        print(f"Generic extraction method: {extraction.method} expired={extraction.expired} errors={extraction.errors}")
        jobs = extraction.jobs
    if not jobs:
        print("No job postings extracted.")
        return 1
    for job in jobs:
        print("-" * 60)
        print(f"  Source: {job.source_name} ({job.extraction_method})  company={job.company}  posted={job.posted_at}")
        print(f"  Prefilter (geo_context=False): {ctx.prefilter(job.title, False)}")
        _print_score(job.title, job.description, job.location_raw, settings, job.remote_flag, job.workplace_type)
    return 0


def cmd_score(settings, args) -> int:
    description = ""
    if args.description_file:
        with open(args.description_file, encoding="utf-8") as fh:
            description = fh.read()
    _print_score(args.title, description, args.location or "", settings)
    return 0


def cmd_evaluate(settings, args) -> int:
    """Precision, recall and ranking of the matcher on the labelled postings, or on the owner's own decisions."""
    from . import evaluation
    now = utcnow()
    try:
        if args.real:  # read-only: the jobs applied to and hidden, scored again from the kept text
            from .core.descriptions import DescriptionStore
            from .core.prefs import apply_prefs, load_prefs
            manager = StateManager(build_store(settings), settings.state_prefix)
            prefs = load_prefs(manager)
            apply_prefs(settings, prefs)
            cases, skipped = evaluation.real_cases(manager.peek().get("jobs") or {}, prefs, DescriptionStore.load(manager))
            print(f"{len(cases)} of your decisions can be scored again; {skipped} have no kept text")
            if not cases:
                return 1
            outcomes = evaluation.evaluate(cases, settings, now)
        else:
            cases, overrides = evaluation.load_cases(args.file)
            outcomes = evaluation.evaluate(cases, settings, now, overrides)
    except (ConfigError, OSError, ValueError) as exc:
        print(exc)
        return 1
    print(evaluation.format_report(outcomes, verbose=args.verbose))
    return 0


def applications_dir(args) -> "Path":
    """Private folder for the owner's documents: never inside this (public) repository."""
    from pathlib import Path
    return Path(getattr(args, "dir", None) or os.environ.get("APPLICATIONS_DIR")
                or Path(__file__).resolve().parents[2] / "applications")


def cmd_autofill(settings, args) -> int:
    """`autofill export`: the profile the browser extension fills forms from, written beside the masters."""
    from .documents import autofill, engine
    root = applications_dir(args)
    try:
        path, profile = autofill.export(root, utcnow())
    except (autofill.ProfileError, engine.MasterError, OSError, ValueError) as exc:
        print(exc)
        return 1
    print(f"profile written: {path}")
    print(autofill.summary(profile, root))
    print('Import it in the extension: its options page, "Import profile". It holds personal data: keep it out of any repository.')
    return 0


def cmd_documents(settings, args) -> int:
    from pathlib import Path

    from .documents import engine
    root = applications_dir(args)
    if args.action == "upload":  # the masters into the private bucket, for the automatic applications of the cloud runs
        from .documents import autosend
        creds = root / ".r2.env"  # the bucket's keys on this PC, beside the documents (never in the repository)
        if not settings.r2_configured and creds.is_file():
            values = dict(line.strip().split("=", 1) for line in creds.read_text(encoding="utf-8").splitlines()
                          if "=" in line and not line.strip().startswith("#"))
            settings.r2_endpoint_url = values.get("R2_ENDPOINT_URL", "").strip() or None
            settings.r2_access_key_id = values.get("R2_ACCESS_KEY_ID", "").strip() or None
            settings.r2_secret_access_key = values.get("R2_SECRET_ACCESS_KEY", "").strip() or None
            settings.r2_bucket_name = values.get("R2_BUCKET_NAME", "").strip() or None
        if not settings.r2_configured:
            print(f"no bucket credentials: fill in {creds} (R2_ENDPOINT_URL, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET_NAME)")
            return 1
        try:
            manager = StateManager(build_store(settings), settings.state_prefix)
            names = autosend.upload_masters(manager, root)
        except (engine.MasterError, ConfigError, StorageError, OSError) as exc:
            print(exc)
            return 1
        print(f"uploaded to the bucket ({manager.key(autosend.MASTER_PREFIX)}): {', '.join(names)}")
        return 0
    if args.action == "check":
        try:
            manifest = engine.load_manifest(root)
        except (engine.MasterError, OSError, ValueError) as exc:
            print(exc)
            return 1
        print(f"masters intact in {engine.master_dir(root)} (installed {manifest['created']}): {', '.join(sorted(manifest['files']))}")
        return 0
    sources = {name: Path(path) for name, path in (
        ("CV_EN.html", args.cv_en_html), ("CV_FR.html", args.cv_fr_html), ("cv.css", args.css),
        ("CV_EN.pdf", args.cv_en_pdf), ("CV_FR.pdf", args.cv_fr_pdf),
        ("Motivation_Letter_FR.html", args.letter_fr_html), ("Motivation_Letter_FR.source.pdf", args.letter_fr_pdf),
        ("Motivation_Letter_EN.html", args.letter_en_html), ("Motivation_Letter_EN.source.pdf", args.letter_en_pdf),
        ("Email_FR.txt", args.email_fr), ("Email_EN.txt", args.email_en)) if path}
    try:
        manifest = engine.init_masters(root, sources, utcnow())
    except (engine.MasterError, OSError) as exc:
        print(exc)
        return 1
    for check in manifest["checks"]:
        print(f"  {'PASS' if check['ok'] else 'SKIP' if check['ok'] is None else 'FAIL'}  {check['check']} {check['detail']}")
    print(f"masters installed in {engine.master_dir(root)} (read-only): {', '.join(sorted(manifest['files']))}")
    return 0


def cmd_apply(settings, args) -> int:
    """The CV and the motivation letter for one job, each tailored, original or left for review (geojobbot/documents)."""
    from pathlib import Path

    from .documents import engine
    job = engine.Job(title=args.title or "", company=args.company or "", location=args.location or "", url=args.url or "",
                     contact=args.contact or "", language=args.language or "", code=args.code or "")
    if args.description_file:
        with open(args.description_file, encoding="utf-8") as fh:
            job.description = fh.read()
    if args.code:  # read-only: the stored job and its kept text
        from .core.descriptions import DescriptionStore
        from .utils.text import job_code
        try:
            manager = StateManager(build_store(settings), settings.state_prefix)
            jobs = manager.peek().get("jobs") or {}
        except ConfigError as exc:
            print(exc)
            return 1
        found = next(((cid, rec) for cid, rec in jobs.items() if job_code(cid) == args.code.strip().lower()), None)
        if found is None:
            print(f"no stored job with code {args.code}")
            return 1
        cid, rec = found
        job.title = job.title or rec.get("title") or ""
        job.company = job.company or rec.get("company") or ""
        job.location = job.location or rec.get("location_raw") or ""
        job.url = job.url or rec.get("url") or ""
        job.description = job.description or DescriptionStore.load(manager).get(cid)
    if not job.title:
        print("a job title is needed (--title, or --code of a stored job)")
        return 1
    try:
        report = engine.prepare(applications_dir(args), job, utcnow())
    except (engine.MasterError, OSError) as exc:
        print(exc)
        return 1
    print(engine.summary(report))
    if args.send_to:
        from .documents import sender
        to = sender.recipient_from_posting(job.description) if args.send_to == "auto" else args.send_to
        if not to:
            print("  not sent: the posting gives no single address to apply to (use --send-to ADDRESS)")
            return 2
        try:
            sent = sender.send(applications_dir(args), Path(report["folder"]), to, utcnow(), dry_run=args.dry_run)
        except (sender.SendError, engine.MasterError, OSError) as exc:
            print(f"  not sent: {exc}")
            return 2
        print(f"  {'would send' if args.dry_run else 'sent'} to {sent['to']} ({sent['language']}): {sent['subject']} · "
              + ", ".join(sent["attachments"]))
    return 0 if report["status"] == "ready" else 2


def cmd_send(settings, args) -> int:
    """E-mail one prepared application folder, in its own language, from the owner's address."""
    from pathlib import Path

    from .documents import engine, sender
    try:
        sent = sender.send(applications_dir(args), Path(args.folder), args.to, utcnow(), test=args.test, dry_run=args.dry_run)
    except (sender.SendError, engine.MasterError, OSError) as exc:
        print(f"not sent: {exc}")
        return 1
    print(f"{'would send' if args.dry_run else 'sent'} to {sent['to']} from {sent['from']} ({sent['language']})")
    print(f"  subject: {sent['subject']}\n  attachments: {', '.join(sent['attachments'])}")
    if args.dry_run:
        print("\n" + sent["preview"])
    return 0


def cmd_send_due(settings, args) -> int:
    """The send run (.github/workflows/send.yml). --check exits 0 when there is something to send, 3 when not."""
    from .core.descriptions import DescriptionStore
    from .core.prefs import apply_prefs, load_prefs
    from .documents import autosend
    if not settings.auto_send:
        print("AUTO_SEND is off: nothing is sent")
        return 3 if args.check else 0
    try:
        manager = StateManager(build_store(settings), settings.state_prefix)
        prefs = load_prefs(manager)
        apply_prefs(settings, prefs)
        if args.check:
            work = autosend.has_work(manager, prefs, utcnow())
            print("something to send" if work else "nothing to send")
            return 0 if work else 3
        notifier = None
        if settings.telegram_configured:
            from .notifications.telegram import TelegramNotifier
            notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id, delay_s=settings.telegram_delay_s)
        counts = autosend.send_due(manager, manager.peek(), prefs, settings, notifier, utcnow(), DescriptionStore.load(manager))
    except (ConfigError, StorageError) as exc:
        print(f"send run failed: {exc}")
        return 1
    print("send run: " + (", ".join(f"{k.replace('autosend_', '')} {v}" for k, v in sorted(counts.items())) or "nothing to do"))
    return 1 if counts.get("autosend_masters_invalid") or counts.get("autosend_no_masters") else 0


def cmd_inspect(settings, args) -> int:
    try:
        store = build_store(settings)
    except ConfigError as exc:
        print(exc)
        return 1
    manager = StateManager(store, settings.state_prefix)
    if args.run:
        report = manager.read_json("runs/latest.json")
        if not report:
            print("no runs/latest.json")
            return 1
        if args.run != "latest" or args.grep:
            day = report["run_id"][:4] + "-" + report["run_id"][4:6] + "-" + report["run_id"][6:8]
            full = manager.read_json(f"runs/{day}/{report['run_id']}.json.gz") or {}
            rows = [r for r in full.get("diagnostics", [])
                    if not args.grep or args.grep.lower() in json.dumps(r).lower()]
            print(json.dumps(rows[:50], indent=2, ensure_ascii=False))
        else:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    state = manager.load()
    if args.sources:
        print(json.dumps(state.get("sources", {}), indent=2))
    if args.boards:
        rows = {k: v for k, v in state.get("boards", {}).items() if args.boards == "all" or v.get("status") == args.boards}
        print(json.dumps(rows, indent=2))
        print(f"{len(rows)} boards")
    if args.job:
        q = args.job.lower()
        hits = [r for r in state["jobs"].values() if q in json.dumps(r).lower()]
        print(json.dumps(hits[:20], indent=2, ensure_ascii=False))
        print(f"{len(hits)} matching jobs")
    if not (args.sources or args.boards or args.job):
        tiers = {}
        for rec in state["jobs"].values():
            tiers[rec.get("tier")] = tiers.get(rec.get("tier"), 0) + 1
        print(json.dumps({"jobs": len(state["jobs"]), "tiers": tiers, "boards": len(state["boards"]),
                          "last_run_id": state.get("last_run_id"), "updated_at": state.get("updated_at")}, indent=2))
    return 0


def cmd_selftest_r2(settings, args) -> int:
    if not settings.r2_configured:
        print("R2 is not configured (R2_ENDPOINT_URL, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET_NAME)")
        return 1
    store = build_store(settings)
    key = f"{settings.state_prefix.strip('/') + '/' if settings.state_prefix.strip('/') else ''}selftest/{uuid.uuid4().hex}.json.gz"
    payload = gzip.compress(json.dumps({"hello": "r2", "at": utcnow().isoformat()}).encode())
    steps = []
    try:
        store.put_bytes(key, payload, "application/gzip")
        steps.append(("put", True))
        steps.append(("head", (store.head(key) or {}).get("size") == len(payload)))
        steps.append(("get round-trip", store.get_bytes(key) == payload))
        # preferences are saved with If-Match: the bucket must accept the right ETag and refuse a stale one
        try:  # a refusal here means the bucket does not take the ETag form we send: say so, and still clean up
            steps.append(("conditional put", bool(store.put_bytes(key, payload, "application/gzip", if_match=store.get_tagged(key)[1]))))
        except ConcurrentModificationError:
            steps.append(("conditional put", False))
        try:
            store.put_bytes(key, payload, "application/gzip", if_match="0" * 32)
            steps.append(("stale If-Match refused", False))
        except ConcurrentModificationError:
            steps.append(("stale If-Match refused", True))
        steps.append(("copy", store.copy(key, key + ".copy") is None))
        steps.append(("list", key in store.list_keys(key.rsplit("/", 1)[0] + "/")))
        steps.append(("delete", store.delete_keys([key, key + ".copy"]) == 2))
        steps.append(("missing -> None", store.get_bytes(key) is None))
    except Exception as exc:
        print(f"R2 self-test error: {type(exc).__name__}: {exc}")
        return 1
    for name, ok in steps:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    return 0 if all(ok for _, ok in steps) else 1


def cmd_selftest_telegram(settings, args) -> int:
    if not settings.telegram_configured:
        print("Telegram is not configured (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)")
        return 1
    from .notifications.telegram import TelegramNotifier
    ok, error = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id).send(
        "✅ <b>Geospatial job bot</b> — Telegram integration test succeeded.")
    print("PASS: message delivered" if ok else f"FAIL: {error}")
    return 0 if ok else 1


def cmd_set_commands(settings, args) -> int:
    """Publish the bot's command menu (once, by hand: python -m geojobbot set-commands)."""
    if not settings.telegram_configured:
        print("Telegram is not configured (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)")
        return 1
    from .notifications.telegram import publish_commands
    steps = publish_commands(settings.telegram_bot_token, settings.telegram_chat_id,
                             (os.environ.get("TELEGRAM_OWNER_ID") or "").strip() or None)
    for name, ok, detail in steps:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}{f': {detail}' if detail else ''}")
    return 0 if all(ok for _, ok, _ in steps) else 1


def cmd_commands(settings, args) -> int:
    """Poll Telegram once, execute pending commands and reply (used by .github/workflows/commands.yml)."""
    if not settings.telegram_configured:
        print("Telegram is not configured (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)")
        return 1
    from .core.prefs import apply_prefs, load_prefs
    from .notifications.commands import CommandProcessor
    from .notifications.telegram import TelegramNotifier
    try:
        manager = StateManager(build_store(settings), settings.state_prefix)
        apply_prefs(settings, load_prefs(manager))
        notifier = TelegramNotifier(settings.telegram_bot_token, settings.telegram_chat_id,
                                    delay_s=settings.telegram_delay_s)
        processor = CommandProcessor(settings, manager, notifier)
        text = (getattr(args, "text", None) or os.environ.get("COMMAND_TEXT") or "").strip()
        inbox = (os.environ.get("COMMAND_INBOX") or "").strip().lower() in ("1", "true", "yes")
        if inbox:  # the Worker left the message(s) in the private bucket (nothing sensitive in workflow inputs)
            counts = processor.run_inbox()
        elif text:  # handed over by the Cloudflare Worker webhook, which has already checked the chat id
            counts = processor.run_text(text, (os.environ.get("COMMAND_HINT") or "").strip())
        else:
            try:
                counts = processor.run()
            except RuntimeError as exc:
                if "409" in str(exc):  # a webhook owns the updates: polling is simply not the active path
                    print("telegram polling unavailable: a webhook is set (commands arrive through the Worker)")
                    return 0
                raise
    except ConfigError as exc:
        print(exc)
        return 1
    except Exception as exc:  # never print the exception text: Telegram URLs contain the token
        print(f"command processing failed: {type(exc).__name__}")
        return 1
    print(f"telegram commands: {dict(counts) or 'nothing pending'}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="geojobbot", description="Geospatial job discovery bot")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run")
    sub.add_parser("validate-sources")
    p = sub.add_parser("diagnose")
    p.add_argument("url")
    p = sub.add_parser("score")
    p.add_argument("--title", required=True)
    p.add_argument("--description-file")
    p.add_argument("--location")
    p = sub.add_parser("evaluate")
    p.add_argument("--file", help="labelled postings (default: tests/eval/jobs.toml)")
    p.add_argument("--verbose", action="store_true", help="list every posting with its score")
    p.add_argument("--real", action="store_true", help="measure on the jobs you applied to and hid (needs the bucket)")
    p = sub.add_parser("documents")
    p.add_argument("action", choices=["init", "check", "upload"])
    p.add_argument("--dir", help="applications folder (default: APPLICATIONS_DIR, or ../applications beside the repository)")
    for name in ("cv-en-html", "cv-fr-html", "css", "cv-en-pdf", "cv-fr-pdf", "letter-fr-html", "letter-fr-pdf",
                 "letter-en-html", "letter-en-pdf", "email-fr", "email-en"):
        p.add_argument(f"--{name}")
    p = sub.add_parser("autofill")
    p.add_argument("action", choices=["export"])
    p.add_argument("--dir", help="applications folder (default: APPLICATIONS_DIR, or ../applications beside the repository)")
    p = sub.add_parser("apply")
    p.add_argument("--title")
    p.add_argument("--company")
    p.add_argument("--description-file")
    p.add_argument("--location")
    p.add_argument("--url")
    p.add_argument("--contact", help="a named recruiter, when the posting gives one")
    p.add_argument("--language", choices=["en", "fr"], help="force the documents' language")
    p.add_argument("--code", help="a stored job's code: its title, employer and kept text (needs the bucket)")
    p.add_argument("--dir")
    p.add_argument("--send-to", help="e-mail the application when it is ready; 'auto' = the one address the posting gives")
    p.add_argument("--dry-run", action="store_true", help="with --send-to: check and show the e-mail, send nothing")
    p = sub.add_parser("send-due")
    p.add_argument("--check", action="store_true", help="exit 0 when there is something to send, 3 when not")
    p = sub.add_parser("send")
    p.add_argument("folder", help="a generated application folder (it holds changes_report.json)")
    p.add_argument("--to", required=True)
    p.add_argument("--test", action="store_true", help="subject marked [TEST]; may repeat; not counted as the application")
    p.add_argument("--dry-run", action="store_true", help="check and show the e-mail, send nothing")
    p.add_argument("--dir")
    p = sub.add_parser("inspect")
    p.add_argument("--job")
    p.add_argument("--sources", action="store_true")
    p.add_argument("--boards", help="INVALID | VALID | EMPTY_UNVERIFIED | ERROR | all")
    p.add_argument("--run", help="'latest', or 'diag' to print match diagnostics")
    p.add_argument("--grep")
    sub.add_parser("selftest-r2")
    sub.add_parser("selftest-telegram")
    sub.add_parser("set-commands")
    p = sub.add_parser("commands")
    p.add_argument("--text", help="execute this message instead of polling Telegram")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
    except ValueError as exc:
        print(f"Configuration error: {exc}")
        return 1
    _setup_logging(settings)
    handlers = {"run": cmd_run, None: cmd_run, "validate-sources": cmd_validate, "diagnose": cmd_diagnose,
                "score": cmd_score, "evaluate": cmd_evaluate, "documents": cmd_documents, "autofill": cmd_autofill, "apply": cmd_apply, "send": cmd_send, "send-due": cmd_send_due, "inspect": cmd_inspect, "selftest-r2": cmd_selftest_r2,
                "selftest-telegram": cmd_selftest_telegram, "set-commands": cmd_set_commands, "commands": cmd_commands}
    return handlers[args.command](settings, args)


if __name__ == "__main__":
    sys.exit(main())
