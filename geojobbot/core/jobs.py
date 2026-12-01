"""Job lifecycle against persistent state.

* new jobs are created with first_seen/last_seen
* known jobs keep their canonical id; lower-authority sources only add provenance
* authoritative re-observations update fields, record changes and rescore
* alert eligibility: accepted tier, not yet notified, still live this run, fresh enough, retry budget left
* just before an alert the posting's own page is asked whether the job is still up (LivenessCheck)
* `lifecycle` names the one state all of this adds up to; it is derived, never stored
"""
from __future__ import annotations

import logging
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

from ..matching.matcher import MatchResult, score_job
from ..models import TIER_HIGH, TIER_POSSIBLE, TIER_REJECTED, JobRecord
from ..utils.dates import age_hours, parse_datetime, plausible_posting_date, to_iso
from ..utils.http import FetchError
from ..insights.timing import deadline_passed
from ..utils.text import fold, html_to_text, normalize_company, normalize_title
from .fusion import FALLBACK_SOURCE, FusedJob

log = logging.getLogger(__name__)

# Bump when the matching rules change (profile.py, matcher.py, location.py): stored matches whose text is kept are
# scored again at the next run instead of waiting to be seen again, so a fixed rule also fixes yesterday's jobs.
# 4: the skills part counts the candidate's skills; 5: years of experience asked, point-cloud registration;
# 6: skills scored on coverage, software stacks count as missing, software titles capped
SCORER_VERSION = 7

CHANGE_FIELDS = ("title", "location_raw", "salary", "remote", "employment_type", "description_hash")
ALERT_CHANGE_FIELDS = {"title", "location_raw", "salary", "remote"}
MAX_CHANGES_KEPT = 10
MAX_SOURCES_KEPT = 12
MAX_PAGE_CACHE = 30000


@dataclass
class ProcessOutcome:
    counts: Counter = field(default_factory=Counter)
    evaluated: list[tuple[FusedJob, MatchResult, JobRecord]] = field(default_factory=list)
    seen_ids: set = field(default_factory=set)


def _apply(rec: JobRecord, fused: FusedJob, result: MatchResult, now) -> None:
    loc = fused.location
    rec.title = fused.title
    rec.company = fused.company or rec.company
    rec.url = fused.url or rec.url
    rec.apply_url = fused.apply_url or rec.apply_url
    # a fallback (the employer's recruitment mailbox) never replaces an address a contact field or the posting gave in an
    # earlier run: a feed item comes every run, its posting page only when it is read again
    fallback = (fused.apply_email_source or "").startswith(FALLBACK_SOURCE)
    if fused.apply_email and not (fallback and rec.apply_email and not (rec.apply_email_source or "").startswith(FALLBACK_SOURCE)):
        rec.apply_email, rec.apply_email_source = fused.apply_email, fused.apply_email_source
    rec.company_url = fused.company_url or rec.company_url
    rec.location_raw = loc.raw
    rec.city, rec.region, rec.country = loc.city, loc.region, loc.country
    rec.remote, rec.remote_scope, rec.work_mode = loc.remote, loc.remote_scope, loc.work_mode
    rec.employment_type = fused.employment_type
    rec.salary = fused.salary
    # A date the source got wrong (well in the future, or from another decade) stays out of the record: the job is then
    # handled like any posting that came without a date, and nothing that reads posted_at has to doubt it.
    if (fused.posted_at is not None and plausible_posting_date(parse_datetime(fused.posted_at), now)
            and (fused.posted_at_reliable or not rec.posted_at_reliable)):
        rec.posted_at = to_iso(fused.posted_at)
        rec.posted_at_reliable = fused.posted_at_reliable
    rec.field_priority = fused.priority
    rec.extraction_method = fused.extraction_method
    rec.description_length = len(fused.description or "")
    rec.description_hash = fused.description_hash
    rec.content_fingerprint = fused.content_fingerprint
    rec.fuzzy_key = fused.fuzzy_key or rec.fuzzy_key
    rec.rules = SCORER_VERSION
    rec.score = result.score
    rec.tier = result.tier
    rec.score_breakdown = result.breakdown
    rec.matched_skills = [f"{h.canonical} ({h.qualifier})" if h.qualifier else h.canonical for h in result.skills]
    rec.matched_domains = result.domain_names
    rec.why_matched = result.why_matched
    rec.rejection_reasons = result.rejection_reasons
    rec.skill_fit = list(result.skill_fit)
    rec.labels = result_labels(result)


def result_labels(result) -> dict:
    """The kind of job, how much there was to read and where it may be done, kept for accepted jobs only: most of the
    state is rejected jobs, and nobody asks why about those."""
    if result.tier == TIER_REJECTED:
        return {}
    return {key: value for key, value in (("category", result.category), ("confidence", result.confidence),
                                          ("eligibility", result.eligibility)) if value}


def rescore_stored(rec: dict, text: str, cfg) -> None:
    """Score a stored job again from its kept text. The adjustments recorded in score_breakdown go with the old score;
    the caller applies them again (register bonus, learning, AI lift, visa penalty, AI veto)."""
    from ..utils.location import parse_location

    place = parse_location(rec.get("location_raw"), None, None)  # the place is read again too: the gazetteer improves
    if place.country or place.city:
        rec.update(city=place.city, region=place.region, country=place.country)
    location = {**{k: rec.get(k) for k in ("city", "region", "country", "remote", "remote_scope", "work_mode")},
                "raw": rec.get("location_raw")}
    result = score_job(rec.get("title") or "", text, location, cfg)
    rec.update(rules=SCORER_VERSION, score=result.score, tier=result.tier, score_breakdown=dict(result.breakdown),
               matched_skills=[f"{h.canonical} ({h.qualifier})" if h.qualifier else h.canonical for h in result.skills],
               matched_domains=result.domain_names, why_matched=result.why_matched, rejection_reasons=result.rejection_reasons,
               skill_fit=list(result.skill_fit), labels=result_labels(result))
    for key in ("learned", "visa"):  # explanations of adjustments that no longer exist
        rec.pop(key, None)


AI_NOT_RELEVANT = "AI_NOT_RELEVANT"
AI_VETO_MAX_FIT = 2
AI_LIFT_MIN_FIT = 7      # a near miss the AI rates this high is raised to the Possible cut-off
AI_LIFT_EVIDENCE = "AI second opinion: strong fit"


def held_back_by_visa(rec: dict, settings) -> bool:
    """Rejected only because the visa penalty pushed the score under the cut-off. Such a job stays in play (its text
    is kept, the AI may read it): one fact - the posting does offer sponsorship - brings it back."""
    penalty = int((rec.get("score_breakdown") or {}).get("visa") or 0)
    return (penalty < 0 and rec.get("tier") == TIER_REJECTED and set(rec.get("rejection_reasons") or []) <= {"LOW_SCORE"}
            and int(rec.get("score") or 0) - penalty >= settings.medium_threshold)


# Verdicts on relevance, which a reading of the posting can overrule. Never: a negative title, the wrong place, a demand
# for existing work rights, or the AI's own veto.
SOFT_REJECTIONS = {"LOW_SCORE", "NO_RELEVANT_TITLE", "INSUFFICIENT_GEOSPATIAL_SIGNALS", "LOW_TECHNICAL_RELEVANCE"}
SECOND_CHANCE_BODY_POINTS = 14  # skills + domain + tasks found in the text: real geospatial content under an odd title


def near_miss(rec: dict, settings) -> bool:
    """Worth one AI reading: rejected on relevance alone, and either a few points under the cut-off or carrying real
    geospatial content under a title the rules cannot place ("Network Planner" with QGIS and fibre routes)."""
    reasons = set(rec.get("rejection_reasons") or [])
    if rec.get("tier") != TIER_REJECTED or not reasons or reasons - SOFT_REJECTIONS:
        return False
    breakdown = rec.get("score_breakdown") or {}
    body = sum(int(breakdown.get(k) or 0) for k in ("tech", "domain", "responsibilities"))
    margin = int(getattr(settings, "ai_second_chance_margin", 8))
    return int(rec.get("score") or 0) >= settings.medium_threshold - margin or body >= SECOND_CHANCE_BODY_POINTS


def apply_ai_lift(rec: dict, settings) -> bool:
    """Raise a near miss the AI found clearly relevant to the Possible cut-off: once per scoring, like the other
    adjustments (the key in score_breakdown disappears when the job is rescored, and the lift is applied again)."""
    review = rec.get("ai") or {}
    breakdown = rec.setdefault("score_breakdown", {})
    if (not review.get("lift") or "ai" in breakdown or rec.get("tier") != TIER_REJECTED
            or set(rec.get("rejection_reasons") or []) - SOFT_REJECTIONS):
        return False
    gap = max(0, settings.medium_threshold - int(rec.get("score") or 0))
    breakdown["ai"] = gap
    rec["score"] = int(rec.get("score") or 0) + gap
    rec["tier"], rec["rejection_reasons"] = TIER_POSSIBLE, []
    why = [w for w in rec.get("why_matched") or [] if not w.startswith(AI_LIFT_EVIDENCE)]
    rec["why_matched"] = why + [f"{AI_LIFT_EVIDENCE} ({review.get('fit')}/10)"]
    return True


def apply_ai_veto(rec) -> bool:
    """Keep a Possible match rejected once the AI review found it clearly irrelevant (fit <= 2).

    Works on a JobRecord or a stored dict. Rescoring on later runs would otherwise resurrect the job.
    High matches are never vetoed: the deterministic evidence outranks the model there.
    """
    get = rec.get if isinstance(rec, dict) else lambda k, d=None: getattr(rec, k, d)
    review = get("ai") or {}
    if not review.get("veto") or get("tier") != TIER_POSSIBLE:
        return False
    if get("notified"):
        return False  # the user was told about it (it was a High match then): it must not vanish from their lists
    reasons = list(dict.fromkeys(list(get("rejection_reasons") or []) + [AI_NOT_RELEVANT]))
    if isinstance(rec, dict):
        rec["tier"], rec["rejection_reasons"] = TIER_REJECTED, reasons
    else:
        rec.tier, rec.rejection_reasons = TIER_REJECTED, reasons
    return True


AI_WORK_RESTRICTED = "AI_WORK_RESTRICTED"


def apply_ai_restriction(rec: dict, settings) -> bool:
    """Reject a match the AI review found restricted (citizens only, an existing work permit, no sponsorship) when
    nothing in the posting offers sponsorship. The wording rules read most of these; the model reads the rest
    ("Employment is limited to ...", clearances by another name). Never in a home country, never for a role open
    worldwide, and never a job the user was already told about."""
    review = rec.get("ai") or {}
    if review.get("restricted") is not True or rec.get("tier") not in (TIER_HIGH, TIER_POSSIBLE) or rec.get("notified"):
        return False
    if "Visa sponsorship offered" in (rec.get("why_matched") or []) or review.get("sponsorship") == "offered":
        return False
    homes = {fold(c) for c in getattr(settings, "home_countries", None) or []}
    if fold(rec.get("country") or "") in homes or (rec.get("remote") and fold(rec.get("remote_scope") or "") in homes | {"worldwide"}):
        return False
    rec["tier"] = TIER_REJECTED
    rec["rejection_reasons"] = list(dict.fromkeys(list(rec.get("rejection_reasons") or []) + [AI_WORK_RESTRICTED]))
    return True


def _merge_sources(rec: JobRecord, fused: FusedJob, now) -> None:
    existing = {(s.get("source_name"), s.get("job_url") or s.get("source_url")): s for s in rec.sources}
    for src in fused.sources(now):
        key = (src["source_name"], src.get("job_url") or src.get("source_url"))
        if key in existing:
            existing[key]["last_seen"] = to_iso(now)
        else:
            existing[key] = src
    ordered = sorted(existing.values(), key=lambda s: s.get("last_seen") or "", reverse=True)
    rec.sources = ordered[:MAX_SOURCES_KEPT]


def process_fused(fused_jobs: list[FusedJob], state: dict, settings, now) -> ProcessOutcome:
    jobs = state.setdefault("jobs", {})
    cfg = settings.match_config()
    outcome = ProcessOutcome()
    for fused in fused_jobs:
        result = score_job(fused.title, fused.description, fused.location.to_dict(), cfg)
        outcome.counts[f"tier_{result.tier}"] += 1
        existing = jobs.get(fused.canonical_id)
        if existing is None:
            rec = JobRecord(canonical_id=fused.canonical_id, title=fused.title, first_seen=to_iso(now),
                            last_seen=to_iso(now), from_rotation=fused.from_rotation)
            _apply(rec, fused, result, now)
            rec.text_seen = to_iso(now) if len(fused.description or "") >= 300 else None
            _merge_sources(rec, fused, now)
            rec.aliases = fused.aliases
            rec.board_keys = sorted(fused.board_keys)
            outcome.counts["new"] += 1
        else:
            rec = JobRecord.from_dict(existing)
            if rec.posted_at and not plausible_posting_date(parse_datetime(rec.posted_at), now):
                rec.posted_at, rec.posted_at_reliable = None, False  # stored before dates were checked
            rec.last_seen = to_iso(now)
            rec.from_rotation = rec.from_rotation and fused.from_rotation
            _merge_sources(rec, fused, now)
            rec.aliases = list(dict.fromkeys((rec.aliases or []) + fused.aliases))[:40]
            rec.board_keys = sorted(set(rec.board_keys or []) | fused.board_keys)
            outcome.counts["already_seen"] += 1
            better_description = rec.description_length < 300 <= len(fused.description or "")
            # Seen again without its text (the detail budget went to newer postings): the job is still open, which is all
            # this observation says. Scoring it from the title alone would drop a High match to the title-only floor.
            worse_description = len(fused.description or "") < 300 <= rec.description_length
            if len(fused.description or "") >= 300:
                rec.text_seen = to_iso(now)
            if (fused.priority >= rec.field_priority and not worse_description) or better_description:
                before = {
                    "title": normalize_title(rec.title), "location_raw": rec.location_raw, "salary": rec.salary,
                    "remote": rec.remote, "employment_type": rec.employment_type,
                    "description_hash": rec.description_hash,
                }
                previous_fingerprint = rec.content_fingerprint
                _apply(rec, fused, result, now)
                after = {
                    "title": normalize_title(rec.title), "location_raw": rec.location_raw, "salary": rec.salary,
                    "remote": rec.remote, "employment_type": rec.employment_type,
                    "description_hash": rec.description_hash,
                }
                changed = [f for f in CHANGE_FIELDS if before[f] != after[f]]
                if previous_fingerprint and previous_fingerprint != rec.content_fingerprint and changed:
                    outcome.counts["updated"] += 1
                    rec.changes = (rec.changes or []) + [{"at": to_iso(now), "fields": changed}]
                    rec.changes = rec.changes[-MAX_CHANGES_KEPT:]
                    if (settings.alert_on_changes and rec.notified and ALERT_CHANGE_FIELDS & set(changed)
                            and rec.tier in (TIER_HIGH, TIER_POSSIBLE)):
                        rec.pending_update_alert = True
        jobs[rec.canonical_id] = rec.to_dict()
        outcome.seen_ids.add(rec.canonical_id)
        outcome.evaluated.append((fused, result, rec))
    return outcome


LIVE_SOURCE_TYPES = {"ats", "employer_page", "government"}


def age_limit_hours(rec: dict, settings) -> int:
    """How old a posting may be and still count. A job listed on the employer's own system or an official service is open
    by definition, and one that stays open for weeks is, if anything, more likely to consider a candidate who needs a
    visa; on an aggregator or a feed an old date more often means a dead advert."""
    normal = settings.rotation_max_job_age_hours if rec.get("from_rotation") else settings.max_job_age_hours
    if any(s.get("source_type") in LIVE_SOURCE_TYPES for s in rec.get("sources") or []):
        return max(normal, int(getattr(settings, "max_live_job_age_hours", normal)))
    return normal


# ---------------------------------------------------------------------------- is the posting still up?
POSTING_CLOSED = "POSTING_CLOSED"
CLOSED_STATUS = (404, 410)
CLOSED_RECHECK_DAYS = 3
LIVENESS_MAX_BYTES = 3 * 1024 * 1024
LIVENESS_MAX_CHARS = 300_000
# What a page says once its job is gone: regular expressions over the folded text (lower case, no accents). Each is a
# statement about the posting; "closed" or "expired" alone also stand on the pages of jobs that are open.
CLOSURE_PHRASES = (
    r"no longer (?:accepting|taking|receiving|considering) (?:new )?applications",
    r"\b(?:job|position|posting|vacancy|role|opening|opportunity|advert\w*)\b[^.!?]{0,40}\b(?:is|are) no longer "
    r"(?:available|open|active|listed|advertised)\b",
    r"\b(?:job|position|posting|vacancy|role|opening)\b[^.!?]{0,20}\b(?:has|have) (?:now |already )?"
    r"(?:been filled|expired|closed|been closed|been removed)\b",
    r"\bapplications (?:for this \w+ )?(?:are|have) now closed\b",
    r"\b(?:offre|annonce)\b[^.!?]{0,40}\bn'est plus (?:disponible|en ligne|d'actualite|active|accessible)\b",
    r"\b(?:offre|annonce|poste)\b[^.!?]{0,20}\b(?:est|a ete) (?:deja |desormais )?"
    r"(?:pourvue?|expiree?|cloturee?|archivee?|supprimee?)\b(?! d[e'])",
    r"\b(?:offre|annonce) (?:pourvue|expiree|cloturee|a expire)\b",
)
CLOSURE_RE = re.compile("|".join(CLOSURE_PHRASES))
# "Applications are accepted until the position has been filled" states a condition, on the page of a job that is open.
NOT_YET_RE = re.compile(r"\b(?:until|till|til|once|when|whenever|after|if|unless|before|jusqu\S*|lorsque|quand|des que|une fois|si)\b"
                        r"[^.!?]{0,80}$")


def closure_evidence(status: int | None, page: str | None = None) -> str | None:
    """Why a posting counts as closed, or None. Two things say so clearly: its address answers 404 or 410, or the page
    served there states it. A refusal (401, 403, 429), a server error, a login wall or a page that could not be read
    says nothing about the job, and a doubt must never cost an alert."""
    if status in CLOSED_STATUS:
        return f"HTTP {status}"
    if status != 200 or not page:
        return None
    # The visible text only: a web application ships every message it may ever show, "this job has expired" included,
    # inside its scripts. A line end is a sentence end.
    text = fold(html_to_text(page[:LIVENESS_MAX_CHARS]).replace("\n", " . ")).replace("\u2019", "'")
    for found in CLOSURE_RE.finditer(text):
        if not NOT_YET_RE.search(text[max(0, found.start() - 100):found.start()]):
            return f"the page says \u201c{found.group(0)[:80]}\u201d"
    return None


def read_from_its_own_system(rec: dict, now) -> bool:
    """Listed this run by the API of the employer's own system or of an official service. That listing is the better
    witness: an address the bot built wrongly would answer 404 for a job that is open."""
    stamp = to_iso(now)
    return any(s.get("last_seen") == stamp and s.get("method") == "api" and s.get("source_type") in ("ats", "government")
               for s in rec.get("sources") or [])


class LivenessCheck:
    """Asks a posting's own page whether the job is still up. select_alerts calls it for the jobs it is about to alert
    on, so at most max_alerts_per_run postings are asked, plus one for every job found closed.

    Through the bot's own HTTP client: robots.txt is obeyed and the delays per host hold. One request per posting, never
    a retry, and one budget for the whole check; once it is spent the remaining alerts go out unchecked, because an
    answer that did not come is no evidence. Returns the evidence of closure, or None. `counts` is for the run report."""

    def __init__(self, client, settings, now, clock=time.monotonic):
        self.client, self.now, self.clock = client, now, clock
        self.timeout = float(settings.liveness_timeout_s)
        self.deadline = clock() + float(settings.liveness_budget_s)
        self.counts = Counter()

    def __call__(self, rec: dict) -> str | None:
        url = rec.get("url") or rec.get("apply_url")
        if not url or read_from_its_own_system(rec, self.now):
            return None
        left = self.deadline - self.clock()
        if left <= 0:
            self.counts["liveness_unchecked"] += 1
            return None
        self.counts["liveness_checked"] += 1
        retries, self.client.max_retries = self.client.max_retries, 0  # a retry and its wait cost more than the answer is worth
        try:
            response = self.client.get(url, timeout=max(1.0, min(self.timeout, left)), max_bytes=LIVENESS_MAX_BYTES)
            return closure_evidence(response.status_code, response.text)
        except FetchError as exc:  # robots.txt, a refusal, a timeout, a challenge page: only 404 and 410 pass as evidence
            return closure_evidence(exc.status)
        except Exception as exc:  # a page that cannot be decoded: never the reason a run stops before its alerts
            log.warning("liveness check failed for %s: %s", rec.get("canonical_id"), type(exc).__name__)
            return None
        finally:
            self.client.max_retries = retries


def mark_closed(rec: dict, now, evidence: str) -> None:
    rec["closed"] = {"at": to_iso(now), "why": evidence}
    rec["alert_block_reason"] = POSTING_CLOSED


def is_closed(rec: dict) -> bool:
    """Did the liveness check find the posting closed? The finding holds until the job's source has gone on listing it
    for three more days. Then the page is asked again before any alert, so a site that answered 404 by mistake does not
    bury a job for good."""
    closed = parse_datetime((rec.get("closed") or {}).get("at"))
    if closed is None:
        return False
    seen = parse_datetime(rec.get("last_seen"))
    return seen is None or seen - closed < timedelta(days=CLOSED_RECHECK_DAYS)


def alert_block_reason(rec: dict, settings, now) -> str | None:
    if is_closed(rec):
        return POSTING_CLOSED
    posted = parse_datetime(rec.get("posted_at"))
    if rec.get("posted_at_reliable") and posted is not None:
        limit = age_limit_hours(rec, settings)
        hours = age_hours(posted, now)
        if hours is not None and hours > limit:
            return "STALE_POSTING"
    if deadline_passed(rec, now):
        return "DEADLINE_PASSED"
    return None


LISTED_DAYS = 5            # sources polled every run
LISTED_DAYS_ROTATION = 21  # boards checked on a slow rotation
LISTED_DAYS_PAGES = 35     # pages and sitemaps: a cached page is not fetched again for up to 30 days
PAGE_METHODS = {"jsonld", "rdfa", "html", "embedded_json"}  # read from a fetched page, not from a feed or an API


def listed_days(rec: dict) -> int:
    """How long after it was last seen a posting still counts as open (the Worker reads this as `ttl` in the index)."""
    sources = rec.get("sources") or []
    from_pages = bool(sources) and all((s.get("method") or "") in PAGE_METHODS or s.get("source_type") == "employer_page" for s in sources)
    return LISTED_DAYS_PAGES if from_pages else LISTED_DAYS_ROTATION if rec.get("from_rotation") else LISTED_DAYS


def is_listed(rec: dict, now) -> bool:
    """Was the posting still seen recently? Used for lists and summaries shown after the alert went out."""
    if is_closed(rec):
        return False  # its own page said so, which outranks a source that still carries the advert
    seen = parse_datetime(rec.get("last_seen"))
    return seen is None or now - seen <= timedelta(days=listed_days(rec))


def is_muted(rec: dict, terms) -> bool:
    """Whole words of "title company": muting "US" must not silence "Industry" (cloudflare/worker.js mutedBy is the same rule)."""
    haystack = fold(f"{rec.get('title') or ''} {rec.get('company') or ''}")
    for term in terms or []:
        wanted = fold(term)
        if wanted and re.search(r"(?<![a-z0-9])" + re.escape(wanted) + r"(?![a-z0-9])", haystack):
            return True
    return False


# ---------------------------------------------------------------------------- applications (stored in prefs)
APPLICATION_STATUSES = {"applied": "📨", "interview": "🎤", "offer": "🎉", "rejected": "❌", "withdrawn": "↩️",
                        "ghosted": "👻"}
FOLLOW_UP_DAYS = (7, 21)


def due_follow_ups(prefs: dict, reminded: dict, now) -> list[tuple[str, dict, int]]:
    """Applications still at 'applied' that reached a follow-up age and were not yet reminded at that stage.

    `reminded` maps canonical id -> highest stage (in days) already sent; the scraper owns it (state.maintenance).
    """
    due = []
    for cid, info in (prefs.get("applied") or {}).items():
        if (info.get("status") or "applied") != "applied":
            continue
        when = parse_datetime(info.get("at"))
        if when is None:
            continue
        age = (now - when).days
        stage = max((d for d in FOLLOW_UP_DAYS if age >= d), default=None)
        if stage is not None and int(reminded.get(cid) or 0) < stage:
            due.append((cid, info, stage))
    return due


def watch_names(settings) -> list[str]:
    return [name for name in (normalize_company(w.get("name")) for w in getattr(settings, "watch_list", None) or []) if name]


def is_watched(rec: dict, settings, names: list[str] | None = None) -> bool:
    """Is the job's employer on the user's watch list (whole-word match on normalised names)?"""
    company = f" {normalize_company(rec.get('company'))} "
    if not company.strip():
        return False
    return any(f" {name} " in company for name in (watch_names(settings) if names is None else names))


ACTED_ON_DAYS = 120


def acted_on_postings(settings, now) -> set[tuple[str, str]]:
    """(employer, title) of the jobs the user applied to or hid in the last 120 days, normalised as the fuzzy key
    normalises them (core/fusion.py) and without the place: the same role posted again under a new id, or in the next
    town, is still the role they already dealt with. Another title at that employer is another job."""
    since = now - timedelta(days=ACTED_ON_DAYS)
    postings = set()
    for info in getattr(settings, "acted_on", None) or []:
        company, title = normalize_company(info.get("company")), normalize_title(info.get("title"))
        when = parse_datetime(info.get("at"))
        if company and title and when is not None and when >= since:
            postings.add((company, title))
    return postings


def select_alerts(state: dict, seen_ids: set, settings, now, liveness=None) -> tuple[list[dict], Counter]:
    """`liveness(rec)` returns the evidence that a posting is closed, or None (LivenessCheck). Without it nothing is asked."""
    counts = Counter()
    candidates = []
    accepted = {TIER_HIGH, TIER_POSSIBLE} if settings.notify_possible else {TIER_HIGH}
    hidden = set(getattr(settings, "hidden_ids", None) or [])
    acted_on = acted_on_postings(settings, now)
    muted = [t for t in (getattr(settings, "muted_terms", None) or []) if t and t.strip()]
    # Not only this run's jobs: a match held back by the cap, by /pause or by a failed send may sit on a source that is
    # read once a week. Anything accepted, never notified, still listed and found within the alert age is a candidate.
    young = now - timedelta(hours=settings.max_job_age_hours)
    waiting = {cid for cid, rec in state["jobs"].items()
               if cid not in seen_ids and not rec.get("notified") and rec.get("tier") in (TIER_HIGH, TIER_POSSIBLE)
               and is_listed(rec, now) and (parse_datetime(rec.get("first_seen")) or now) >= young}
    names = watch_names(settings)
    for rec in state["jobs"].values():  # after /unwatch the mark must go from every job, not only from this run's
        if rec.get("watched") and not is_watched(rec, settings, names):
            rec["watched"] = False
    for cid in list(seen_ids) + sorted(waiting):
        rec = state["jobs"].get(cid)
        if not rec:
            continue
        rec["watched"] = is_watched(rec, settings, names)
        if rec.get("tier") not in accepted and not (rec["watched"] and rec.get("tier") == TIER_POSSIBLE):
            continue
        if cid in hidden:
            counts["hidden"] += 1
            continue
        # the role they applied to or hid, posted again under a new id. A watched employer still rings, as it does below.
        if not rec["watched"] and (normalize_company(rec.get("company")), normalize_title(rec.get("title"))) in acted_on:
            counts["repost_of_acted_on"] += 1
            continue
        if is_muted(rec, muted):
            counts["muted"] += 1
            continue
        if rec.get("notified") and not rec.get("pending_update_alert"):
            counts["already_notified"] += 1
            continue
        # a route that needs a lottery or a clearance, with nothing saying the employer sponsors: it stays in /jobs with
        # its badge, but it is not worth a notification. A watched employer always is.
        if (not getattr(settings, "alert_hard_routes", True) and not rec["watched"]
                and (rec.get("visa") or {}).get("verdict") in ("hard", "blocked")):
            counts["held_hard_route"] += 1
            continue
        if int(rec.get("notify_attempts") or 0) >= settings.max_notify_attempts:
            counts["attempts_exhausted"] += 1
            continue
        reason = alert_block_reason(rec, settings, now)
        rec["alert_block_reason"] = reason
        if reason:
            counts["blocked_closed" if reason == POSTING_CLOSED else "blocked_stale"] += 1
            continue
        candidates.append(rec)
        counts["carried_over"] += cid in waiting  # only what really competes for an alert: not hidden, muted, stale or the wrong tier
    candidates.sort(key=lambda r: (r.get("tier") != TIER_HIGH, -int(r.get("score") or 0),
                                   -(parse_datetime(r.get("posted_at")) or now).timestamp()))
    if getattr(settings, "alerts_paused", False):  # jobs stay un-notified and go out after /resume
        counts["paused"] = len(candidates)
        return [], counts
    unique, postings = [], set()
    for rec in candidates:  # one employer advertising one title in six towns is one alert; the other towns stay in /jobs
        posting = (normalize_company(rec.get("company") or ""), normalize_title(rec.get("title") or ""), rec.get("country"))
        if posting[0] and posting in postings and not rec.get("pending_update_alert"):
            mark_notified(rec, now)
            counts["same_posting_elsewhere"] += 1
            continue
        # Asked only for a job that would be sent. A closed one gives up its slot, and its place as the one alert for
        # that title, to the next candidate.
        evidence = liveness(rec) if liveness is not None and len(unique) < settings.max_alerts_per_run else None
        if evidence:
            mark_closed(rec, now, evidence)
            counts["held_closed"] += 1
            continue
        postings.add(posting)
        unique.append(rec)
    selected = unique[: settings.max_alerts_per_run]
    counts["deferred_by_cap"] = max(0, len(unique) - len(selected))
    return selected, counts


CHANGE_LABELS = {"location_raw": "location", "employment_type": "contract type", "description_hash": "description",
                 "remote": "remote work"}
NEW_HOURS = 24
UPDATED_DAYS = 7


def last_change(rec: dict):
    """(when, [what]) of the latest change an authoritative re-observation recorded on the job, or None."""
    for change in reversed(rec.get("changes") or []):
        when = parse_datetime(change.get("at"))
        what = [CHANGE_LABELS.get(name, name) for name in change.get("fields") or []]
        if when is not None and what:
            return when, what
    return None


def lifecycle(rec: dict, now, settings) -> str:
    """The one state of a job, derived from its record and never stored. The first of these that holds:

    rejected  the tier is rejected: the bot's verdict comes first, whatever became of the posting
    closed    the liveness check found the posting closed (is_closed)
    gone      its source no longer lists it (is_listed)
    expired   still listed, but its posting date is stale or its deadline has passed (alert_block_reason)
    new       first seen this run: seen in one run only, less than a day ago (/why is asked between runs)
    updated   seen before, still listed, and a change was recorded in the last 7 days
    open      seen before, still listed
    """
    if rec.get("tier") == TIER_REJECTED:
        return "rejected"
    if is_closed(rec):
        return "closed"
    if not is_listed(rec, now):
        return "gone"
    if alert_block_reason(rec, settings, now):
        return "expired"
    first = parse_datetime(rec.get("first_seen"))
    if first is not None and rec.get("first_seen") == rec.get("last_seen") and now - first < timedelta(hours=NEW_HOURS):
        return "new"
    change = last_change(rec)
    if change and now - change[0] <= timedelta(days=UPDATED_DAYS):
        return "updated"
    return "open"


def mark_notified(rec: dict, now) -> None:
    rec["notified"] = True
    rec["notified_at"] = to_iso(now)
    rec["pending_update_alert"] = False
    rec["last_notify_error"] = None


def mark_failed(rec: dict, error: str) -> None:
    rec["notify_attempts"] = int(rec.get("notify_attempts") or 0) + 1
    rec["last_notify_error"] = (error or "")[:300]


def prune_state(state: dict, settings, now) -> Counter:
    counts = Counter()
    jobs = state.get("jobs", {})
    for cid in list(jobs):
        rec = jobs[cid]
        last = parse_datetime(rec.get("last_seen"))
        if last is None:
            continue
        rejected = rec.get("tier") == TIER_REJECTED and not rec.get("notified")
        limit = settings.rejected_retention_days if rejected else settings.job_retention_days
        if now - last > timedelta(days=limit):
            del jobs[cid]
            counts["jobs_pruned"] += 1
    cache = state.get("page_cache", {})
    for url in list(cache):
        fetched = parse_datetime(cache[url].get("fetched_at"))
        if fetched is None or now - fetched > timedelta(days=30):
            del cache[url]
            counts["page_cache_pruned"] += 1
    if len(cache) > MAX_PAGE_CACHE:
        for url in sorted(cache, key=lambda u: cache[u].get("fetched_at") or "")[: len(cache) - MAX_PAGE_CACHE]:
            del cache[url]
            counts["page_cache_pruned"] += 1
    return counts
