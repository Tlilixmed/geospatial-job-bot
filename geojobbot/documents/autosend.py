"""Applications that send themselves, with a veto: a High match whose posting gives an address to apply to.

Two runs share the work (AUTO_SEND=true):

  scraper run (announce)  every High match already alerted on, still open, whose posting gives exactly one address to
           apply to and whose employer received nothing from us in AUTO_SEND_EMPLOYER_DAYS, gets its documents
           prepared. A "ready" application is announced in Telegram with its send time and a ✋ Stop button; otherwise
           it is recorded as skipped, with the reason, and never retried. Nothing is sent by a scraper run.
  send run (send_due)     .github/workflows/send.yml, every 20 minutes and at once after /sendto, a few minutes long:
           sends the announced applications past their AUTO_SEND_DELAY_HOURS, unless the owner tapped ✋ Stop (the
           Worker writes prefs["autosend_stop"]), sent /stopsend, /pause, or since hid, applied to, or lost the job;
           and the owner's /sendto requests, with no veto window. One send run at a time, so nothing goes twice.

The masters live in the private bucket (applications/master/, uploaded with `documents upload`), the prepared documents
beside them (applications/generated/<job code>/), and the book of what happened in state/autosend.json. The checks of
geojobbot/documents (masters, tailoring proofs, PDF checks, one address everywhere, never twice) all apply.
"""
from __future__ import annotations

import json
import logging
import re
import tempfile
from collections import Counter
from datetime import timedelta
from pathlib import Path

from ..core.jobs import alert_block_reason, is_closed, is_listed, is_muted
from ..models import TIER_HIGH
from ..utils.dates import parse_datetime, to_iso
from ..utils.text import job_code, normalize_company
from . import engine as E
from . import sender as SND
from .letter import clean_position

log = logging.getLogger(__name__)

MASTER_PREFIX = "applications/master/"
GENERATED_PREFIX = "applications/generated/"
PENDING, SENT, STOPPED, CANCELLED, SKIPPED, FAILED = "pending", "sent", "stopped", "cancelled", "skipped", "failed"
MAX_ATTEMPTS = 3  # a send the mail server refused is tried again on the next runs, then given up


def _employer(rec_or_entry: dict) -> str:
    return normalize_company(rec_or_entry.get("company") or "")


def download_masters(manager, root: Path) -> int:
    """Copy applications/master/* from the bucket into root/documents/master. Returns how many files came."""
    folder = E.master_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    prefix = manager.key(MASTER_PREFIX)
    n = 0
    for key in manager.store.list_keys(prefix):
        data = manager.store.get_bytes(key)
        if data is not None and key[len(prefix):] and "/" not in key[len(prefix):]:
            (folder / key[len(prefix):]).write_bytes(data)
            n += 1
    return n


def upload_masters(manager, root: Path) -> list[str]:
    """`documents upload`: the installed masters (checked against their manifest first) into the bucket."""
    manifest = E.load_manifest(root)
    folder = E.master_dir(root)
    names = sorted(manifest["files"]) + ["manifest.json"]
    for name in names:
        manager.store.put_bytes(manager.key(MASTER_PREFIX + name), (folder / name).read_bytes())
    stale = [k for k in manager.store.list_keys(manager.key(MASTER_PREFIX)) if k.rsplit("/", 1)[-1] not in names]
    if stale:
        manager.store.delete_keys(stale)
    return names


def _upload_folder(manager, folder: Path, code: str) -> None:
    for path in folder.iterdir():
        if path.is_file():
            manager.store.put_bytes(manager.key(f"{GENERATED_PREFIX}{code}/{path.name}"), path.read_bytes())


def _download_folder(manager, root: Path, code: str) -> Path:
    folder = Path(root) / "documents" / "generated" / code
    folder.mkdir(parents=True, exist_ok=True)
    prefix = manager.key(f"{GENERATED_PREFIX}{code}/")
    for key in manager.store.list_keys(prefix):
        data = manager.store.get_bytes(key)
        if data is not None:
            (folder / key[len(prefix):]).write_bytes(data)
    return folder


MAX_REQUEST_ADDRESSES = 5
CODE_RE = re.compile(r"(?<![0-9a-z])[0-9a-f]{5}(?![0-9a-z])")


# "send GIS Engineer to a@x.com Cartographer to b@y.com": each " to " / " à " ends a job and starts its address(es)
TO_RE = re.compile(r"\s+(?:to|à|a|vers|->|→)\s+", re.I)
# a word that was meant as an address but is not one: "badlands.gmail.com" (no @), "linda@gmail" (no domain end)
ADDRESS_LIKE_RE = re.compile(r"^[\w.+-]+@[\w.-]*$|^[\w+-]+(?:\.[\w+-]+){2,}$|^[\w+-]+\.(?:gmail|yahoo|hotmail|outlook|live|icloud|"
                             r"protonmail|gmx|orange|topnet)\.?[a-z]*$", re.I)
SEND_WORDS_RE = re.compile(r"^(?:/?sendto|/?send|envoie|envoyer|envoi|apply|postule)\b[\s:,-]*", re.I)
FILLER = {"and", "et", "&", ",", "also", "aussi", "puis", "then"}


def _pairs(line: str) -> list[tuple[str, list[str], list[str]]] | None:
    """[(job reference, addresses, words that look like a mistyped address)] for a line written as "JOB to ADDRESS ...",
    or None when the line has no " to ". The words after an address up to the next " to " name the next job."""
    chunks = TO_RE.split(SEND_WORDS_RE.sub("", line.strip()))
    if len(chunks) < 2:
        return None
    pairs, ref = [], chunks[0]
    for chunk in chunks[1:]:
        words = chunk.split()
        good, bad, k = [], [], 0
        while k < len(words):
            word = words[k].strip(",;").rstrip(".")
            if word.lower() in FILLER:
                k += 1
                continue
            if SND.ADDRESS_RE.fullmatch(word):
                good.append(word.lower())
            elif ADDRESS_LIKE_RE.match(word):
                bad.append(word)
            else:
                break
            k += 1
        pairs.append((ref.strip(" ,;:"), good, bad))
        ref = " ".join(words[k:])
    return pairs


def parse_sendto(text: str, by_code, by_title=None) -> tuple[list[dict], list[str]]:
    """The owner's "/sendto". Each line is either a job code and its address(es) ("abc12 hr@firm.com") or one or more
    "JOB to ADDRESS" pairs, where JOB is a code or a title ("send GIS Engineer to a@x.com Cartographer to b@y.com").
    `by_code(code)` gives the stored job or None; `by_title(text)` gives (job or None, problem or None) and must refuse an
    ambiguous title. Returns (requests, problems): a job that cannot be told for sure, or an address that is not one
    ("badlands.gmail.com"), is a problem, never a guess."""
    requests, problems = [], []

    def add(rec, code, addresses, said):
        if len(addresses) > MAX_REQUEST_ADDRESSES:
            problems.append(f"“{said[:60]}”: at most {MAX_REQUEST_ADDRESSES} addresses for one job")
            return
        requests.append({"cid": rec["canonical_id"], "code": code, "to": addresses, "title": rec.get("title"),
                         "company": rec.get("company")})

    for line in [l.strip() for l in re.split(r"[\n;]+", text or "") if l.strip()]:
        pairs = _pairs(line)
        if pairs is not None:
            for ref, good, bad in pairs:
                said = f"{ref} to {' '.join(good + bad)}".strip()
                if bad:
                    problems.append(f"“{', '.join(bad)}” is not an e-mail address (missing @ or domain?): {ref or 'that job'} not queued")
                    continue
                if not good:
                    problems.append(f"“{said[:60]}”: no e-mail address")
                    continue
                codes = [c for c in CODE_RE.findall(ref.lower()) if by_code(c) is not None]
                if len(codes) == 1:
                    add(by_code(codes[0]), codes[0], good, said)
                    continue
                if len(codes) > 1:
                    problems.append(f"“{said[:60]}”: two job codes for one address")
                    continue
                rec, problem = by_title(ref) if by_title else (None, f"“{ref}”: give the job's code")
                if rec is None:
                    problems.append(problem or f"“{ref}”: no current match by that name")
                    continue
                add(rec, job_code(rec["canonical_id"]), good, said)
            continue
        addresses = list(dict.fromkeys(a.rstrip(".").lower() for a in SND.ADDRESS_RE.findall(line)))
        rest = SND.ADDRESS_RE.sub(" ", line.lower())
        codes = list(dict.fromkeys(c for c in CODE_RE.findall(rest) if by_code(c) is not None))
        if not addresses and not codes:
            continue
        if len(codes) != 1:
            problems.append(f"“{line[:60]}”: " + ("no job code I know" if not codes else "two job codes on one line"))
            continue
        if not addresses:
            problems.append(f"“{line[:60]}”: no e-mail address")
            continue
        if len(addresses) > MAX_REQUEST_ADDRESSES:
            problems.append(f"“{line[:60]}”: at most {MAX_REQUEST_ADDRESSES} addresses for one job")
            continue
        rec = by_code(codes[0])
        requests.append({"cid": rec["canonical_id"], "code": codes[0], "to": addresses, "title": rec.get("title"),
                         "company": rec.get("company")})
    return requests, problems


def stop_requested(prefs: dict, code: str) -> bool:
    return code in (prefs.get("autosend_stop") or {})


# ---------------------------------------------------------------------------------------------------- the book
# What happened to every application, by job id. Its own object in the bucket, not part of the state: the send run
# (send-due, .github/workflows/send.yml) writes it while a scraper run may be busy with the state. Every write is
# conditional on the version read, and a write that finds a newer book merges its own entries into it and tries again.
BOOK_SUFFIX = "state/autosend.json"


class Book(dict):
    etag: str | None = None


def load_book(manager, state: dict | None = None) -> Book:
    data, etag = manager.read_json_tagged(BOOK_SUFFIX)
    book = Book(data if isinstance(data, dict) else {})
    book.etag = etag
    if data is None and state and isinstance(state.get("autosend"), dict):  # before the book had its own object
        book.update(state["autosend"])
    return book


def save_book(manager, book: Book, changed: set[str]) -> None:
    """Write the entries in `changed`; on a newer book, those entries go into it and the write is tried again."""
    from ..storage.state import ConcurrentModificationError
    if not changed:
        return

    def merge_into_stored() -> None:
        fresh = load_book(manager)
        fresh.update({cid: book[cid] for cid in changed if cid in book})
        book.clear()
        book.update(fresh)
        book.etag = fresh.etag

    for _ in range(4):
        # read before there was a book: R2 has no "only if absent" for a put, so look whether another run wrote one since
        if book.etag is None and manager.store.head(manager.key(BOOK_SUFFIX)) is not None:
            merge_into_stored()
            continue
        try:
            book.etag = manager.write_json(BOOK_SUFFIX, dict(book), compress=False, if_match=book.etag)
            return
        except ConcurrentModificationError:
            merge_into_stored()
    raise RuntimeError("the auto-send book kept changing; this run's entries were not saved")


def has_work(manager, prefs: dict, now) -> bool:
    """Is there anything for a send run: an announced application past its veto window, or a /sendto not yet handled?"""
    book = load_book(manager)
    due = any(e.get("status") == PENDING and (parse_datetime(e.get("send_after")) or now) <= now for e in book.values())
    asked = any((book.get(cid) or {}).get("request_at") != req.get("at") for cid, req in (prefs.get("autosend_requests") or {}).items())
    return due or asked


def candidates(state: dict, prefs: dict, settings, now, descriptions, book: dict | None = None,
               lookup=None) -> tuple[list[tuple[str, dict, str, str]], Counter]:
    """(cid, record, address, where the address came from) for every job that may be prepared now, best score first.
    The address: the one stored on the job (a source's contact field, or the full posting before it was cut), else the
    one the kept text gives, else `lookup(rec)`, the employer's own site (careers.find, bounded by the caller)."""
    book = book if book is not None else (state.get("autosend") or {})
    counts = Counter()
    acted = set(prefs.get("hidden") or []) | set(prefs.get("applied") or {})
    recent = {_employer(e) for e in book.values() if e.get("status") in (SENT, PENDING)
              and (parse_datetime(e.get("at")) or now) >= now - timedelta(days=settings.auto_send_employer_days)}
    eligible = []
    for cid, rec in state.get("jobs", {}).items():
        if cid in book or rec.get("tier") != TIER_HIGH or not rec.get("notified") or cid in acted:
            continue
        if is_closed(rec) or not is_listed(rec, now) or alert_block_reason(rec, settings, now):
            continue
        if is_muted(rec, getattr(settings, "muted_terms", [])):
            continue
        if _employer(rec) and _employer(rec) in recent:
            counts["autosend_employer_recent"] += 1
            continue
        eligible.append((cid, rec))
    eligible.sort(key=lambda item: -int(item[1].get("score") or 0))  # the best first: they get the lookups first, too
    chosen, employers = [], set()
    for cid, rec in eligible:
        if _employer(rec) and _employer(rec) in employers:  # one per employer in a run as well: the best-scored job goes
            counts["autosend_employer_recent"] += 1
            continue
        to, source = rec.get("apply_email"), rec.get("apply_email_source") or "the posting"
        if not to:
            to, source = SND.recipient_from_posting(descriptions.get(cid) if descriptions is not None else ""), "the posting"
        if not to and lookup is not None:
            found = lookup(rec)
            if found:
                to, source = found
                counts["autosend_address_from_site"] += 1
        if not to:
            counts["autosend_no_address"] += 1
            continue
        employers.add(_employer(rec))
        chosen.append((cid, rec, to, source))
    return chosen, counts


def _announce(rec: dict, entry: dict, settings) -> tuple[str, dict | None]:
    from ..notifications.telegram import _esc
    code = entry["code"]
    when = parse_datetime(entry["send_after"])
    source = entry.get("address_source") or "the posting"
    named = clean_position(rec.get("title") or "")
    named = f"Named in the letter and e-mail: {_esc(named)}\n" if named != (rec.get("title") or "").strip() else ""
    text = (f"📨 <b>Application ready to send</b> · {_esc(rec.get('title'))} — {_esc(rec.get('company') or '?')}\n{named}"
            f"To {_esc(entry['to'])} ({_esc(source)}) · {entry['language'].upper()} CV and letter · score {int(rec.get('score') or 0)}\n"
            f"Goes out after {when:%d %b %H:%M} UTC unless you stop it: ✋ below, or /stopsend {code}. /why {code}")
    buttons = {"inline_keyboard": [[{"text": "✋ Stop sending", "callback_data": f"s|{code}"}]]} if settings.telegram_buttons else None
    return text, buttons


def announce(manager, state, prefs, settings, notifier, now, descriptions, renderer=None, client=None, clock=None) -> Counter:
    """The scraper run's part: prepare and announce new applications. Nothing is sent here. With `client`, a High match
    whose posting gives no address may get the recruitment address its employer publishes (careers.find)."""
    lookup = site_lookup(state, client, now, clock) if client is not None else None
    return _run(manager, state, prefs, settings, notifier, now, descriptions, renderer, None, send=False, new=True, lookup=lookup)


SITE_LOOKUPS_PER_RUN = 10      # employers whose site is read in one run
SITE_LOOKUP_SECONDS = 90       # and the time all of them may take together
SITE_RECHECK_DAYS = 30         # what a site said, found or not, is kept this long (state["careers_contacts"])


def site_lookup(state: dict, client, now, clock=None):
    """lookup(rec) -> (address, where it came from) or None: the employer's published recruitment address, remembered per
    employer, read for at most SITE_LOOKUPS_PER_RUN employers and SITE_LOOKUP_SECONDS per run."""
    import time
    from . import careers
    clock = clock or time.monotonic
    memo = state.setdefault("careers_contacts", {})
    deadline = clock() + SITE_LOOKUP_SECONDS
    budget = {"left": SITE_LOOKUPS_PER_RUN}

    def lookup(rec: dict):
        key = _employer(rec)
        if not key:
            return None
        known = memo.get(key)
        fresh = known and (parse_datetime(known.get("checked")) or now) >= now - timedelta(days=SITE_RECHECK_DAYS)
        if not fresh:
            if budget["left"] <= 0 or clock() > deadline:
                return None
            budget["left"] -= 1
            known = {**careers.find(client, rec, deadline, clock), "checked": to_iso(now)}
            memo[key] = known
        if not known.get("address"):
            return None
        page = (known.get("page") or "").replace("https://", "")
        return known["address"], f"published on {page}" if page else "the employer's website"

    return lookup


def send_due(manager, state, prefs, settings, notifier, now, descriptions, renderer=None, smtp=None) -> Counter:
    """The send run's part: announced applications past their veto window, and the owner's /sendto requests."""
    return _run(manager, state, prefs, settings, notifier, now, descriptions, renderer, smtp, send=True, new=False)


def run(manager, state, prefs, settings, notifier, now, descriptions, renderer=None, smtp=None) -> Counter:
    """Both parts in one go: what is due first, then what is new."""
    return _run(manager, state, prefs, settings, notifier, now, descriptions, renderer, smtp, send=True, new=True)


def _run(manager, state, prefs, settings, notifier, now, descriptions, renderer, smtp, *, send: bool, new: bool,
         lookup=None) -> Counter:
    counts = Counter()
    if not settings.auto_send or settings.dry_run:
        return counts
    book = load_book(manager, state)
    changed: set[str] = set()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        if not download_masters(manager, root):
            counts["autosend_no_masters"] = 1
            log.warning("auto-send is on but no masters are in the bucket: run `documents upload`")
            return counts
        try:
            E.load_manifest(root)
        except E.MasterError as exc:
            counts["autosend_masters_invalid"] = 1
            log.warning("auto-send: masters in the bucket are not usable: %s", exc)
            return counts

        def tell(text: str, buttons=None) -> None:
            if notifier is not None:
                notifier.send(text, reply_markup=buttons)

        try:
            if send:
                _send_due(manager, root, state, prefs, settings, book, changed, now, smtp, counts, tell, descriptions, renderer)
                if not settings.alerts_paused:  # the owner's own requests (/sendto): no veto window
                    for cid, req in (prefs.get("autosend_requests") or {}).items():
                        if (book.get(cid) or {}).get("request_at") == req.get("at"):
                            continue  # handled already
                        _send_requested(manager, root, state, book, cid, req, descriptions, settings, now, renderer, smtp, counts, tell)
                        changed.add(cid)
            if new and not settings.alerts_paused:
                _announce_new(manager, root, state, prefs, settings, book, changed, now, descriptions, renderer, counts, tell, lookup)
        finally:  # what was sent is recorded even when a later step fails: never sent twice
            save_book(manager, book, changed)
    return counts


def _still_right(entry: dict, text: str) -> str | None:
    """Why an announced application must not go after all, by today's rules, or None. An address read from the posting
    must still be the one it says to apply to (the rule got stricter on 2026-11-30, after addresses for accessibility
    questions went into the first announcements), and the posting must not ask for anything only the owner can give."""
    from ..utils.contacts import application_address
    if text and (entry.get("address_source") or "the posting") == "the posting" and application_address(text) != entry["to"]:
        return f"{entry['to']} is not an address the posting gives for applications (questions, accessibility or a contact person?)"
    asks = E.requested_items(text)
    if asks:
        return "the posting asks for " + " and ".join(asks)
    return None


def _prepare_again(manager, root, cid, rec, entry, descriptions, now, renderer) -> tuple[Path | None, str | None]:
    """An announced application whose documents were prepared under an older rule, prepared again by today's and uploaded
    in place of the old ones: the folder to send, or why it cannot go."""
    job = E.Job(title=rec.get("title") or entry.get("title") or "", company=rec.get("company") or entry.get("company") or "",
                location=rec.get("location_raw") or "", url=rec.get("url") or "",
                description=(descriptions.get(cid) if descriptions is not None else None), code=entry["code"])
    try:
        report = E.prepare(root, job, now, renderer)
    except (E.MasterError, OSError) as exc:
        return None, f"its documents, prepared under an older rule, could not be prepared again ({type(exc).__name__})"
    if report["status"] != "ready":
        reasons = [f"{d['document']}: {d['reason']}" for d in report["documents"] if d["decision"] == E.REVIEW]
        reasons += [f"the posting asks for {r['item']}" for r in report["posting_asks_for"]]
        return None, ("prepared again under today's rules, it needs you: " + "; ".join(reasons))[:400]
    language = next((d.get("language") for d in report["documents"] if d.get("language")), None)
    if entry.get("language") and language != entry["language"]:
        return None, f"prepared again, it came out in {language}, not in {entry['language']} as announced"
    folder = Path(report["folder"])
    _upload_folder(manager, folder, entry["code"])
    return folder, None


def _send_due(manager, root, state, prefs, settings, book, changed, now, smtp, counts, tell, descriptions=None,
              renderer=None) -> None:
    for cid, entry in book.items():
        if entry.get("status") != PENDING or (parse_datetime(entry.get("send_after")) or now) > now:
            continue
        rec = state["jobs"].get(cid) or {}
        text = (descriptions.get(cid) if descriptions is not None else "") or ""
        wrong = _still_right(entry, text) if not stop_requested(prefs, entry["code"]) else None
        why_not = ("you stopped it" if stop_requested(prefs, entry["code"]) else
                   wrong if wrong else
                   "sending is paused (/pause)" if settings.alerts_paused else
                   "you applied to it or hid it" if cid in set(prefs.get("hidden") or []) | set(prefs.get("applied") or {}) else
                   "the job is no longer listed or was found closed" if not rec or is_closed(rec) or not is_listed(rec, now) else None)
        if why_not == "sending is paused (/pause)":
            continue  # held, not dropped: it goes after /resume
        changed.add(cid)
        if why_not:
            entry.update(status=STOPPED if why_not == "you stopped it" else CANCELLED, reason=why_not, at=to_iso(now))
            counts["autosend_" + entry["status"]] += 1
            hint = f"\nIf you know the right address: /sendto {entry['code']} address" if wrong else ""
            tell(f"✋ Not sent: {rec.get('title') or entry.get('title')} — {entry.get('company') or '?'} ({why_not}).{hint}")
            continue
        folder = _download_folder(manager, root, entry["code"])
        report_file = folder / "changes_report.json"
        if report_file.is_file() and SND.stale_position(json.loads(report_file.read_text(encoding="utf-8"))):
            folder, why_not = _prepare_again(manager, root, cid, rec, entry, descriptions, now, renderer)
            if why_not:
                entry.update(status=FAILED, reason=why_not, at=to_iso(now))
                counts["autosend_failed"] += 1
                tell(f"✋ Not sent: {entry.get('title')} — {entry.get('company') or '?'} ({why_not}).")
                continue
        try:
            sent = SND.send(root, folder, entry["to"], now, **({"smtp": smtp} if smtp else {}))
        except (SND.SendError, E.MasterError, OSError) as exc:
            entry["attempts"] = int(entry.get("attempts") or 0) + 1
            entry["reason"] = str(exc)[:300]
            if entry["attempts"] >= MAX_ATTEMPTS or not isinstance(exc, SND.SendError) or "already sent" in str(exc) \
                    or "needs review" in str(exc) or "changed after" in str(exc) or "documents give" in str(exc):
                entry.update(status=FAILED, at=to_iso(now))
                counts["autosend_failed"] += 1
                tell(f"⚠️ Not sent: {entry.get('title')} — {entry.get('company') or '?'}: {entry['reason']}")
            continue
        entry.update(status=SENT, at=to_iso(now), subject=sent["subject"], message_id=sent["message_id"])
        manager.store.put_bytes(manager.key(f"{GENERATED_PREFIX}{entry['code']}/sent.json"), (folder / "sent.json").read_bytes())
        counts["autosend_sent"] += 1
        tell(f"📨 <b>Sent</b> to {entry['to']}: {sent['subject']}\nAttached: {', '.join(sent['attachments'])}. "
             f"Recorded as applied: /outcome {entry['code']} when you hear back.")
        _record_applied(manager, cid, rec, entry, now)


def _announce_new(manager, root, state, prefs, settings, book, changed, now, descriptions, renderer, counts, tell, lookup=None) -> None:
    chosen, found = candidates(state, prefs, settings, now, descriptions, book, lookup)
    counts.update(found)
    for cid, rec, to, source in chosen:
        code = job_code(cid)
        job = E.Job(title=rec.get("title") or "", company=rec.get("company") or "", location=rec.get("location_raw") or "",
                    url=rec.get("url") or "", description=descriptions.get(cid), code=code)
        try:
            report = E.prepare(root, job, now, renderer)
        except (E.MasterError, OSError) as exc:
            log.warning("auto-send: documents not prepared for %s: %s", cid, type(exc).__name__)
            counts["autosend_prepare_failed"] += 1
            continue
        folder = Path(report["folder"])
        entry = {"code": code, "to": to, "title": job.title, "company": job.company, "at": to_iso(now), "address_source": source,
                 "language": next((d.get("language") for d in report["documents"] if d.get("language")), None)}
        changed.add(cid)
        if report["status"] != "ready":
            reasons = [f"{d['document']}: {d['reason']}" for d in report["documents"] if d["decision"] == E.REVIEW]
            reasons += [f"the posting asks for {r['item']}" for r in report["posting_asks_for"]]
            book[cid] = {**entry, "status": SKIPPED, "reason": "; ".join(reasons)[:400]}
            counts["autosend_skipped"] += 1
            continue
        _upload_folder(manager, folder, code)
        book[cid] = {**entry, "status": PENDING, "send_after": to_iso(now + timedelta(hours=settings.auto_send_delay_hours))}
        counts["autosend_announced"] += 1
        tell(*_announce(rec, book[cid], settings))


def _send_requested(manager, root, state, book, cid, req, descriptions, settings, now, renderer, smtp, counts, tell) -> None:
    """One /sendto request: prepare, check and send at once to the addresses the owner gave. Recorded in the book with
    the request's time, so it is handled once whatever happens."""
    rec = state["jobs"].get(cid)
    to = ", ".join(req.get("to") or [])
    entry = {"code": req.get("code") or job_code(cid), "to": to, "title": (rec or req).get("title"),
             "company": (rec or req).get("company"), "at": to_iso(now), "request_at": req.get("at"), "requested": True}
    if rec is None:
        book[cid] = {**entry, "status": FAILED, "reason": "the job is no longer stored"}
        counts["autosend_failed"] += 1
        tell(f"⚠️ Not sent: {entry['title'] or entry['code']} — the job is no longer stored.")
        return
    job = E.Job(title=rec.get("title") or "", company=rec.get("company") or "", location=rec.get("location_raw") or "",
                url=rec.get("url") or "", description=(descriptions.get(cid) if descriptions is not None else "") or "",
                code=entry["code"])
    try:
        report = E.prepare(root, job, now, renderer)
    except (E.MasterError, OSError) as exc:
        book[cid] = {**entry, "status": FAILED, "reason": f"documents not prepared ({type(exc).__name__})"}
        counts["autosend_failed"] += 1
        tell(f"⚠️ Not sent: {job.title} — {job.company or '?'}: the documents could not be prepared.")
        return
    entry["language"] = next((d.get("language") for d in report["documents"] if d.get("language")), None)
    if report["status"] != "ready":
        reasons = [f"{d['document']}: {d['reason']}" for d in report["documents"] if d["decision"] == E.REVIEW]
        reasons += [f"the posting asks for {r['item']}" for r in report["posting_asks_for"]]
        book[cid] = {**entry, "status": SKIPPED, "reason": "; ".join(reasons)[:400]}
        counts["autosend_skipped"] += 1
        tell(f"✋ Not sent: {job.title} — {job.company or '?'}. It needs you: {book[cid]['reason']}")
        return
    folder = Path(report["folder"])
    _upload_folder(manager, folder, entry["code"])
    try:
        sent = SND.send(root, folder, to, now, **({"smtp": smtp} if smtp else {}))
    except (SND.SendError, E.MasterError, OSError) as exc:
        book[cid] = {**entry, "status": FAILED, "reason": str(exc)[:300]}
        counts["autosend_failed"] += 1
        tell(f"⚠️ Not sent: {job.title} — {job.company or '?'}: {book[cid]['reason']}")
        return
    manager.store.put_bytes(manager.key(f"{GENERATED_PREFIX}{entry['code']}/sent.json"), (folder / "sent.json").read_bytes())
    book[cid] = {**entry, "status": SENT, "subject": sent["subject"], "message_id": sent["message_id"]}
    counts["autosend_sent"] += 1
    tell(f"📨 <b>Sent</b> to {to}: {sent['subject']}\nAttached: {', '.join(sent['attachments'])}. "
         f"Recorded as applied: /outcome {entry['code']} when you hear back.")
    _record_applied(manager, cid, rec, entry, now)


def _record_applied(manager, cid: str, rec: dict, entry: dict, now) -> None:
    """The application counts as one the owner made: /outcome, learning and the repost rule then know it."""
    from ..core.prefs import load_prefs, save_prefs
    from ..insights.learning import snapshot
    for _ in range(2):
        try:
            prefs = load_prefs(manager)
            if cid in (prefs.get("applied") or {}):
                return
            prefs.setdefault("applied", {})[cid] = {  # the same shape as /applied writes, marked as sent by the bot
                **snapshot(rec or {"title": entry.get("title"), "company": entry.get("company")}),
                "url": rec.get("apply_url") or rec.get("url"), "at": to_iso(now), "status": "applied", "auto_sent": True,
                "sent_to": entry["to"], "history": [{"at": to_iso(now), "status": "applied"}]}
            save_prefs(manager, prefs)
            return
        except Exception as exc:  # a tap at the same moment: once more on the fresh copy, then leave it to the owner
            log.info("auto-send: applied not recorded yet (%s)", type(exc).__name__)
