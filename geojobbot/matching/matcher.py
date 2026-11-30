"""Deterministic 0-100 relevance scoring with evidence and rejection reasons.

Categories (capped): title 40, technical skills 25, domain 20, responsibilities 10, location 5.
Every bullet in ``why_matched`` corresponds to text that was actually found in the job.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache

from ..models import TIER_HIGH, TIER_POSSIBLE, TIER_REJECTED
from ..utils.text import fold
from . import profile as P

# Rejection reason codes
NO_RELEVANT_TITLE = "NO_RELEVANT_TITLE"
NEGATIVE_TITLE = "NEGATIVE_TITLE"
INSUFFICIENT_GEOSPATIAL_SIGNALS = "INSUFFICIENT_GEOSPATIAL_SIGNALS"
LOW_TECHNICAL_RELEVANCE = "LOW_TECHNICAL_RELEVANCE"
LOCATION_MISMATCH = "LOCATION_MISMATCH"
LOW_SCORE = "LOW_SCORE"
EXPERIENCE_GAP = "EXPERIENCE_GAP"  # the posting asks for far more years than the candidate has
WORK_AUTHORIZATION_REQUIRED = "WORK_AUTHORIZATION_REQUIRED"
LANGUAGE_REQUIRED = "LANGUAGE_REQUIRED"  # the posting requires a language the candidate does not speak
LICENCE_REQUIRED = "LICENCE_REQUIRED"    # a licence to practise (land surveyor, professional engineer)
DEGREE_REQUIRED = "DEGREE_REQUIRED"      # a doctorate
SPONSORSHIP_EVIDENCE = "Visa sponsorship offered"

SEP = r"[\s\-/&,:|()]+"


@dataclass
class TermHit:
    canonical: str
    weight: int
    family: str | None
    qualifier: str | None = None


@dataclass
class MatchResult:
    score: int
    tier: str
    breakdown: dict
    title_kind: str
    title_evidence: str | None
    skills: list[TermHit] = field(default_factory=list)
    domains: list[TermHit] = field(default_factory=list)
    responsibilities: list[TermHit] = field(default_factory=list)
    geo_families: list[str] = field(default_factory=list)
    why_matched: list[str] = field(default_factory=list)
    rejection_reasons: list[str] = field(default_factory=list)
    title_only: bool = False
    skill_fit: tuple[int, int] = (0, 0)  # (skills the candidate has, skills the posting names)
    category: str = ""    # the kind of geospatial job (profile.ROLE_FAMILIES), "" when the posting shows none
    eligibility: str = ""  # where the work is done and what the posting says about the right to work there
    confidence: str = ""  # high | medium | low: how much the posting gave the rules to read

    @property
    def skill_names(self) -> list[str]:
        return [h.canonical for h in self.skills]

    @property
    def domain_names(self) -> list[str]:
        return [h.canonical for h in self.domains]

    def to_dict(self) -> dict:
        data = asdict(self)
        data["skills"] = [asdict(h) for h in self.skills]
        data["domains"] = [asdict(h) for h in self.domains]
        data["responsibilities"] = [asdict(h) for h in self.responsibilities]
        return data


ARABIC_LETTERS = "\u0621-\u064a"
# Arabic short vowels (tashkeel) are optional and hamza on an alef is often left out, so the term patterns, which run
# on raw text, are written bare: strip the vowels and write every alef plainly before matching.
_TASHKEEL_RE = re.compile("[\u064b-\u0652]")
_PLAIN_ALEF = str.maketrans("\u0623\u0625\u0622", "\u0627\u0627\u0627")


def _plain_arabic(text: str) -> str:
    return _TASHKEEL_RE.sub("", text).translate(_PLAIN_ALEF)


def _phrase_regex(phrase: str) -> re.Pattern:
    """Whole words only, in Arabic too: "مساح" (surveyor) is not inside "مساحات" (spaces), but it is in "المساح",
    "والمساح" and the plural "مساحون". Each Arabic word may carry the article."""
    raw = [w for w in re.split(r"[\s/]+", fold(phrase)) if w]
    arabic = bool(raw) and bool(re.match(f"[{ARABIC_LETTERS}]", raw[-1]))
    words = [("(?:ال|لل)?" if re.match(f"[{ARABIC_LETTERS}]", w) else "") + re.escape(w) for w in raw]
    joiner = SEP + r"(?:[a-z0-9.+]+" + SEP + r"){0,2}"
    head = f"(?<![a-z0-9{ARABIC_LETTERS}])" + ("[وفبلك]?" if arabic else "")
    tail = ("(?:ون|ين)?" if arabic else "") + f"(?![a-z0-9{ARABIC_LETTERS}])"
    return re.compile(head + joiner.join(words) + tail)


@lru_cache(maxsize=None)
def _compiled_roles():
    direct = [(role, _phrase_regex(role)) for role in P.DIRECT_ROLES]
    adjacent = [(role, _phrase_regex(role)) for role in P.ADJACENT_ROLES]
    geo_terms = [re.compile(p) for p in P.GEO_TITLE_TERMS]
    role_noun = re.compile(r"\b(?:" + P.ROLE_NOUNS + r")s?\b")
    generic = [re.compile(p) for p in P.GENERIC_TITLE_PATTERNS]
    return direct, adjacent, geo_terms, role_noun, generic


@lru_cache(maxsize=64)
def _compiled_negatives(extra: tuple[str, ...]):
    items = list(P.NEGATIVE_TITLES) + list(extra)
    return [(neg, re.compile(r"(?<![a-z0-9])" + re.escape(fold(neg)) + r"(?![a-z0-9])"),
             re.compile(P.NEGATIVE_EXCEPTIONS[neg]) if neg in P.NEGATIVE_EXCEPTIONS else None) for neg in items]


@lru_cache(maxsize=None)
def _compiled_weak():
    weak_sources = set(P.WEAK_GEO_TITLE_TERMS)
    strong = [re.compile(p) for p in P.GEO_TITLE_TERMS if p not in weak_sources
              and not p.startswith(r"\bsurvey")]  # "survey technician" style terms are weak as well
    weak = [re.compile(p) for p in P.WEAK_GEO_TITLE_TERMS]
    return strong, weak, re.compile(P.SURVEY_EVIDENCE, re.IGNORECASE)


def weak_only_title(title: str) -> bool:
    """True when the title's only geospatial signal is a weak word such as "surveyor" or "mapping"."""
    t = fold(title)
    strong, weak, _ = _compiled_weak()
    return any(rx.search(t) for rx in weak) and not any(rx.search(t) for rx in strong)


@lru_cache(maxsize=None)
def _compiled_work_auth():
    return tuple([re.compile(p) for p in group] for group in (
        P.SPONSORSHIP_REFUSED, P.WORK_AUTH_DEMANDED, P.CITIZENSHIP_RESTRICTED, P.SPONSORSHIP_OFFERED, P.WORK_AUTH_COMPATIBLE))


# A negation counts only when it governs the phrase: at most three plain words between them, inside one sentence or line.
NEGATION_BEFORE_RE = re.compile(r"\b(?:no|not|never|without|unable to|cannot|can not|can.?t|won.?t|will not|does not|do not|don.?t|"
                                r"doesn.?t|isn.?t|aren.?t|ineligible for|pas de|pas|sans|aucune?)\s+(?:[a-z']+\s+){0,3}$")
NEGATION_AFTER_RE = re.compile(r"^\s*(?:(?:is |are |will be |can ?)?(?:not\b|unavailable|n.?est pas|non disponible)|[:?\-]\s*(?:no|non|none|n/a)\b)")
WAIVED_AFTER_RE = re.compile(r"^[^.;!?\n]{0,40}?\b(?:(?:is |are )?not (?:required|needed|necessary|essential|mandatory)|"
                             r"desirable|desired|preferred|advantageous|a plus|an asset|nice to have|beneficial)\b")
INCLUSIVE_AFTER_RE = re.compile(r"^[^.;!?\n]{0,40}?\b(?:and|or|as well as|et|ou)\s+(?:non|other|all|foreign\w*|third|international|expat\w*|candidates who)\b")
INCLUSIVE_BEFORE_RE = re.compile(r"(?:\bnon[- ]|\bregardless of [a-z ]{0,20}|\bnot an? |\bwhether you are an? )$")


def _folded_with_marks(text: str) -> tuple[str, str]:
    """(folded, marks): the same string twice, except that `marks` keeps line and bullet breaks as newlines, so phrase
    patterns run on ordinary spaced text while sentence boundaries stay visible at the same positions."""
    parts = [fold(part) for part in re.split(r"[\n\r\u2022\u25cf\u25aa]+", text or "")]
    parts = [part for part in parts if part]
    return " ".join(parts), "\n".join(parts)


def _sentence_before(marks: str, start: int, span: int = 80) -> str:
    cut = max(marks.rfind(ch, 0, start) for ch in ".;!?:\n")
    return marks[max(cut + 1, start - span, 0):start]


def _negated(folded: str, start: int, end: int, marks: str | None = None) -> bool:
    """Is the phrase at [start, end) denied in its own sentence? ('this position is not eligible for visa support')"""
    marks = marks if marks is not None else folded
    return bool(NEGATION_BEFORE_RE.search(_sentence_before(marks, start)) or NEGATION_AFTER_RE.search(marks[end:end + 40]))


def _waived(marks: str, start: int, end: int) -> bool:
    """A restriction that the sentence itself lifts: 'US citizenship is not required', 'no security clearance is required',
    'DV clearance desirable', 'EU citizens and non-EU nationals alike', 'non-EU nationals'."""
    before = _sentence_before(marks, start)
    after = marks[end:end + 60]
    return bool(NEGATION_BEFORE_RE.search(before) or INCLUSIVE_BEFORE_RE.search(before)
                or WAIVED_AFTER_RE.search(after) or INCLUSIVE_AFTER_RE.search(after))


@lru_cache(maxsize=1)
def _place_res():
    return [re.compile(p) for p in P.RESIDENCY_REQUIRED], [re.compile(p) for p in P.RELOCATION_OFFERED]


def relocation_offered(text: str) -> bool:
    """Does the posting offer help with the move? Not a visa, so it is reported and never counted as sponsorship."""
    folded, marks = _folded_with_marks(text)
    return any(not _negated(folded, m.start(), m.end(), marks) for rx in _place_res()[1] for m in rx.finditer(folded))


def eligibility(location: dict, auth_required: bool, sponsorship: bool, relocation: bool, cfg: P.MatchConfig) -> str:
    """One line for the alert: where the work is done, and what the posting says about the right to work there. A remote
    job is "remote worldwide" only when the posting says so; a scope that is a region or a country is named as it is."""
    scope, country = location.get("remote_scope"), location.get("country")
    if location.get("remote"):
        place = "remote worldwide" if fold(scope or "") == "worldwide" else f"remote in {scope}" if scope else "remote, scope not stated"
    else:
        place = {"hybrid": "hybrid", "onsite": "on site"}.get(location.get("work_mode") or "", "on site" if country else "")
        place = f"{place} in {country}" if place and country else place
    homes = {fold(c) for c in cfg.home_countries if c.strip()}
    if homes and (fold(country or "") in homes or fold(scope or "") in homes):
        right = "no work permit needed"
    elif auth_required:
        right = "existing right to work required"
    elif sponsorship:
        right = "sponsorship offered"
    else:
        right = "right to work not stated"
    return " · ".join(part for part in (place, right, "relocation help offered" if relocation else "") if part)


def work_authorization(text: str, location: dict, cfg: P.MatchConfig) -> tuple[bool, bool]:
    """Return (requires_existing_authorization, sponsorship_offered) for the posting text.

    * a sponsorship refusal always wins: it rejects and cancels any offer wording elsewhere in the posting
    * a demand for an existing right to work, or a citizenship / residency / clearance restriction, rejects unless
      sponsorship is offered or the sentence waives the restriction
    * nothing applies to a job in cfg.home_countries, or when the posting only asks for the right to work in the
      candidate's own country of residence; a refusal to sponsor is irrelevant for a work-from-anywhere role
    """
    refused_rx, demanded_rx, restricted_rx, offered_rx, compatible_rx = _compiled_work_auth()
    folded, marks = _folded_with_marks(text)
    offered = any(not _negated(folded, m.start(), m.end(), marks) for rx in offered_rx for m in rx.finditer(folded))
    refused = any(rx.search(folded) for rx in refused_rx)
    # a pattern anchored to line starts ((?m)) reads the copy that keeps line breaks: a requirement bullet, not a sentence
    demanded = any(not _waived(marks, m.start(), m.end()) for rx in demanded_rx
                   for m in rx.finditer(marks if rx.flags & re.M else folded))
    restricted = any(not _waived(marks, m.start(), m.end()) for rx in restricted_rx for m in rx.finditer(folded))
    compatible = any(rx.search(folded) for rx in compatible_rx)
    # a remote job for residents of one country only cannot be done from another one, sponsorship or not
    resident_only = bool(location.get("remote")) and any(not _waived(marks, m.start(), m.end())
                                                         for rx in _place_res()[0] for m in rx.finditer(folded))
    country = fold(location.get("country") or "")
    scope = fold(location.get("remote_scope") or "")
    homes = [fold(c) for c in cfg.home_countries if c.strip()]
    at_home = bool(homes) and (country in homes or scope in homes)
    anywhere = bool(location.get("remote")) and scope == "worldwide"
    if refused:
        offered = False
    if at_home or compatible:
        return False, offered
    required = (refused and not anywhere) or ((demanded or restricted) and not offered) or resident_only
    return required, offered


_ARABIC_RE = re.compile(f"[{ARABIC_LETTERS}]")


@lru_cache(maxsize=None)
def _compiled_terms(kind: str, arabic: bool = True):
    """Each term with its patterns. Without Arabic letters in the text the Arabic patterns are left out: most postings
    have none, and every pattern is a pass over the whole posting."""
    source = {"tech": P.TECH_SKILLS, "domain": P.DOMAIN_TERMS, "resp": P.RESPONSIBILITY_TERMS}[kind]
    return [(term, [re.compile(p, re.IGNORECASE | re.DOTALL) for p in term.patterns if arabic or not _ARABIC_RE.search(p)])
            for term in source]


def classify_title(title: str, extra_negatives: tuple[str, ...] = ()) -> tuple[str, int, str | None, str | None]:
    """Return (kind, points, evidence, negative_hit).

    kind: direct | adjacent | geo_title | geo_term | generic | none
    """
    t = fold(title)
    direct, adjacent, geo_terms, role_noun, generic = _compiled_roles()
    has_geo = any(rx.search(t) for rx in geo_terms)

    negative_hit = None
    for neg, rx, unless in _compiled_negatives(tuple(extra_negatives)):
        if rx.search(t):
            if neg in P.NEGATIVE_OVERRIDABLE and has_geo:
                continue
            if unless is not None and unless.search(t):
                continue  # an ordinary word here, not the role it usually names
            negative_hit = neg
            break

    for role, rx in direct:
        if rx.search(t):
            return "direct", 40, f"{role} title", negative_hit
    for role, rx in adjacent:
        if rx.search(t):
            return "adjacent", 34, f"{role} title", negative_hit
    if has_geo and role_noun.search(t):
        return "geo_title", 34, f"Geospatial title: {title.strip()}", negative_hit
    if has_geo:
        return "geo_term", 28, f"Geospatial term in title: {title.strip()}", negative_hit
    if any(rx.search(t) for rx in generic):
        return "generic", 12, f"Generic title: {title.strip()}", negative_hit
    return "none", 0, None, negative_hit


def title_prefilter(title: str, geo_context: bool, extra_negatives: tuple[str, ...] = ()) -> bool:
    """Cheap gate used by high-volume sources before fetching descriptions or storing records."""
    kind, _, _, negative = classify_title(title or "", extra_negatives)
    if negative:
        return False
    if kind in ("direct", "adjacent", "geo_title", "geo_term"):
        return True
    return kind == "generic" and geo_context


def _sentence_around(text: str, start: int, end: int) -> str:
    left = max(text.rfind(ch, 0, start) for ch in ".\n;•!?")
    rights = [pos for pos in (text.find(ch, end) for ch in ".\n;•!?") if pos != -1]
    right = min(rights) if rights else len(text)
    return text[left + 1: right]


def _qualifier(text: str, start: int, end: int) -> str | None:
    sentence = fold(_sentence_around(text, start, end))
    if re.search(P.PREFERRED_HINTS, sentence):
        return "preferred"
    if re.search(P.REQUIRED_HINTS, sentence):
        return "required"
    return None


def extract_terms(text: str, kind: str) -> list[TermHit]:
    """Extract canonical terms (variants collapse to one canonical name; each counted once)."""
    hits: dict[str, TermHit] = {}
    compiled = _compiled_terms(kind, bool(_ARABIC_RE.search(text)))
    for term, patterns in compiled:
        for rx in patterns:
            m = rx.search(text)
            if m:
                hits[term.canonical] = TermHit(term.canonical, term.weight, term.family,
                                               _qualifier(text, m.start(), m.end()) if kind == "tech" else None)
                break
    # context guards
    for term, _ in compiled:
        if term.requires and term.canonical in hits and term.requires not in hits and not (
            term.requires == "ArcGIS" and "ArcGIS Pro" in hits
        ):
            del hits[term.canonical]
    ordered = sorted(hits.values(), key=lambda h: -h.weight)
    return ordered


def _capped(hits: list[TermHit], cap: int) -> int:
    return min(cap, sum(h.weight for h in hits))


# "Minimum of 2 years of professional GIS experience", "8 to 12 years of experience", "5+ years' experience",
# "3 ans d'expérience minimum", "expérience de 2 à 5 ans". The number must sit in a sentence about experience: "an
# average of 15 years of expertise", "over the past 75 years", "CDD de 3 ans" describe the employer or the contract.
_YEARS_RE = re.compile(
    r"\b(?:minimum(?:\s+of)?|at\s+least|more\s+than|over|plus\s+de|au\s+moins|minimum\s+de|d.au\s+moins)?\s*"
    r"(\d{1,2})\s*\+?\s*(?:(?:-|\u2013|to|a|\u00e0|et|and)\s*\d{1,2}\s*\+?\s*)?(?:years?|yrs|ans|ann[e\u00e9]es)\b", re.I)
# The employer's own record, right before the number: "fort de près de 20 ans d'expérience", "riche de 12 ans d'expérience",
# "a mining company with over 12 years of experience", "we have 10 years of experience".
_EMPLOYER_RECORD_RE = re.compile(
    r"\b(?:forte?s?|riches?)\s+d(?:e\b|['\u2019])|\bboasting\b|"
    r"\b(?:company|firm|group|groupe|soci[e\u00e9]t[e\u00e9]|entreprise|cabinet)\s+(?:with|avec)\b|"
    r"\b(?:we\s+(?:have|bring)|our\s+(?:team|company|firm)\s+(?:has|brings)|nous\s+(?:avons|cumulons))\b[^,]{0,12}$", re.I)
MOST_YEARS_ASKED = 15  # the most any real posting asked for in the dry runs; more than this is the employer talking about itself
_EXPERIENCE_WORD_RE = re.compile(r"\bexp[eé]rien\w*|\bexperience\b", re.I)
_NOT_REQUIREMENT_RE = re.compile(r"\b(?:average|moyenne|history|histoire|since|depuis|founded|fond[ée]e?|past|past\s+\d+|"
                                 r"anniversary|retention|staying|stay|old|ago|il\s+y\s+a)\b", re.I)


def required_years(text: str) -> int | None:
    """The smallest number of years of experience the posting asks for, or None (benefit of the doubt: "5+ years, or 3
    with a master's" counts as 3)."""
    found = []
    for sentence in re.split(r"[.;\n\r\u2022\u25aa\u25cf]+", text or ""):
        if not _EXPERIENCE_WORD_RE.search(sentence):
            continue
        for match in _YEARS_RE.finditer(sentence):
            window = sentence[max(0, match.start() - 40): match.end() + 20]
            if _NOT_REQUIREMENT_RE.search(window) or _EMPLOYER_RECORD_RE.search(sentence[max(0, match.start() - 40): match.start()]):
                continue
            years = int(match.group(1))
            if 1 <= years <= MOST_YEARS_ASKED:
                found.append(years)
    return min(found) if found else None


def experience_points(text: str, cfg) -> tuple[int, bool]:
    """(points, reject): a posting that asks for many more years than the candidate has."""
    need = required_years(text)
    if need is None:
        return 0, False
    gap = need - int(getattr(cfg, "my_years", P.CANDIDATE_YEARS))
    if gap >= P.EXPERIENCE_REJECT_GAP:
        return 0, True
    return next((points for over, points in reversed(P.EXPERIENCE_PENALTY) if gap >= over), 0), False


# A temp-agency mission, a season or a few months' contract cannot carry a work permit. "Interim" alone is not enough in
# a description ("interim reports"), and a posting that also says CDI or permanent gets the benefit of the doubt.
_TEMPORARY_TITLE_RE = re.compile(r"\b(?:temporary|seasonal|saisonni\w+|int[e\u00e9]rim)\b", re.I)
_TEMPORARY_TEXT_RE = re.compile(
    r"\b(?:contrat|mission|poste)\s*(?:d['\u2019]\s*|en\s+|:\s*)int[e\u00e9]rim\b|\bint[e\u00e9]rimaires?\b|\bint[e\u00e9]rim\s+(?:de\s+\d|jusqu)|"
    r"\b(?:contrat|poste|emploi)\s+saisonni\w+|\bseasonal\s+(?:position|role|job|employment|contract)\b|"
    r"\bcdd\s+de\s+[1-6]\s+mois\b|\b[1-6][- ]months?\s+(?:contract|assignment)\b|\btemporary\s+(?:position|role|job|assignment|contract)\b", re.I)
_PERMANENT_RE = re.compile(r"\bCDI\b|\bpermanent\s+(?:position|role|job|contract)\b")


def temporary_points(title: str, description: str) -> int:
    if _PERMANENT_RE.search(description or ""):
        return 0
    return P.TEMPORARY_WORK_POINTS if _TEMPORARY_TITLE_RE.search(title or "") or _TEMPORARY_TEXT_RE.search(description or "") else 0


def owned_skills(have) -> set[str]:
    """Folded names of the candidate's skills, with what they imply (ArcGIS Pro covers ArcGIS and ArcMap)."""
    names = list(have or P.CANDIDATE_SKILLS)
    for name in list(names):
        names += list(P.SKILL_IMPLIES.get(name, ()))
    return {fold(n) for n in names}


@lru_cache(maxsize=1)
def _software_res() -> tuple[re.Pattern, re.Pattern]:
    return re.compile(P.SOFTWARE_STACK_RE, re.I), re.compile(P.SOFTWARE_TITLE_RE)


def software_stack(text: str, have=None) -> set[str]:
    """The general software tools a posting names that are not on the candidate's list."""
    owned = owned_skills(have)
    return {found for found in (fold(m.group(0)) for m in _software_res()[0].finditer(text or "")) if found not in owned}


def level_factor(name: str, levels: dict | None) -> float:
    """How much of a skill the candidate has, from its level in config/profile.toml: all of a professional skill, part of
    one with first experience. A skill with no level on record (added with /skills, or implied by another) counts in full."""
    level = (levels or {}).get(name)
    return P.SKILL_LEVEL_FACTOR.get(level, 1.0) if level else 1.0


def skill_points(skills: list[TermHit], have, cap: int, stack: int = 0, described: bool = True, levels: dict | None = None) -> int:
    """Coverage decides: the share of what the posting asks for that the candidate has, a missing required skill counting
    more than a "nice to have" and a software stack (`stack` tools) counting as missing. A posting naming 13 tools of
    which you have 6 no longer scores the full 25. How much evidence there is only scales it (a single tool is thin
    evidence, three or four solid ones are not). A posting that names nothing at all earns a small neutral credit.
    `levels` weighs each skill by how well the candidate knows it: the part not known counts as missing."""
    if not skills and not stack:
        return P.NO_TOOLS_NAMED_POINTS if described else 0
    owned = owned_skills(have)
    have_w = lack_w = 0.0
    for h in skills:
        asked = P.MISSING_SKILL_FACTOR.get(h.qualifier or "", 1.0)
        known = level_factor(h.canonical, levels) if fold(h.canonical) in owned else 0.0
        have_w += h.weight * known
        lack_w += h.weight * (1.0 - known) * asked
    lack_w += stack * P.SOFTWARE_STACK_WEIGHT
    if not have_w:
        return 0
    return round(cap * have_w / (have_w + lack_w) * min(1.0, 0.4 + have_w / cap))


@lru_cache(maxsize=1)
def _requirement_res():
    languages = {name: [re.compile(p.replace("{lang}", names)) for p in P.LANGUAGE_REQUIRED] for name, names in P.LANGUAGE_NAMES.items()}
    return (languages, re.compile(P.REQUIREMENT_WAIVED), [re.compile(p) for p in P.LICENCE_REQUIRED],
            [(title, _phrase_regex(title)) for title in P.LICENCE_TITLES] + [(p, re.compile(p)) for p in P.LICENCE_TITLE_PATTERNS],
            [re.compile(p) for p in P.DOCTORATE_REQUIRED],
            re.compile(P.DOCTORATE_ALTERNATIVE))


def _sentence_of(marks: str, start: int, end: int) -> str:
    left = max(marks.rfind(ch, 0, start) for ch in ".;!?\n")
    rights = [pos for pos in (marks.find(ch, end) for ch in ".;!?\n") if pos != -1]
    return marks[left + 1: min(rights) if rights else len(marks)]


def _required_in(marks: str, patterns, waived: re.Pattern, also_lifts: re.Pattern | None = None) -> bool:
    """Does one of the patterns state a requirement that its own sentence does not lift ("is a plus", "or equivalent")?"""
    for rx in patterns:
        for match in rx.finditer(marks):
            sentence = _sentence_of(marks, match.start(), match.end())
            if not waived.search(sentence) and not (also_lifts is not None and also_lifts.search(sentence)):
                return True
    return False


def missing_languages(text: str, spoken) -> list[str]:
    """Languages the posting requires and the candidate does not speak ("fluent German (C1) is required")."""
    languages, waived = _requirement_res()[:2]
    have = {fold(x) for x in spoken or []}
    marks = _folded_with_marks(text)[1]
    return [name for name, patterns in languages.items() if fold(name) not in have and _required_in(marks, patterns, waived)]


def licence_required(title: str, text: str) -> bool:
    """A licence to practise: the title names a licensed profession, or the posting requires the licence."""
    _, waived, patterns, titles, _, _ = _requirement_res()
    folded_title = fold(title or "")
    return any(rx.search(folded_title) for _, rx in titles) or _required_in(_folded_with_marks(text)[1], patterns, waived)


def doctorate_required(text: str) -> bool:
    """A doctorate with no other way in: "a master's degree or PhD" asks for either."""
    _, waived, _, _, patterns, alternative = _requirement_res()
    return _required_in(_folded_with_marks(text)[1], patterns, waived, alternative)


@lru_cache(maxsize=1)
def _level_res():
    return ([(re.compile(p), points) for p, points in P.SENIORITY_TITLE_POINTS], re.compile(P.BODY_LIFT_TITLE_RE),
            re.compile(P.BODY_LIFT_NOT_RE), re.compile(P.DEVELOPER_TITLE_RE))


def seniority_points(title: str, description: str, cfg) -> int:
    """A level named in the title ("Senior", "Principal") when the posting gives no number of years to judge by."""
    if int(getattr(cfg, "my_years", P.CANDIDATE_YEARS)) >= P.SENIORITY_MIN_YEARS or required_years(description) is not None:
        return 0
    folded = fold(title or "")
    return next((points for rx, points in _level_res()[0] if rx.search(folded)), 0)


def role_family(hits: list[TermHit]) -> str:
    """The kind of geospatial job, from what the posting names: the specialised label whose terms weigh most, or the
    general one when none stands out."""
    if not hits:
        return ""
    best, best_weight = P.ROLE_FAMILY_GENERAL, 0
    for label, families, names in P.ROLE_FAMILIES:
        weight = sum(h.weight for h in hits if h.family in families or h.canonical in names)
        if weight >= P.ROLE_FAMILY_MIN_WEIGHT and weight > best_weight:
            best, best_weight = label, weight
    return best


def _location_points(location: dict, cfg: P.MatchConfig) -> tuple[int, str | None, bool]:
    """Return (points, evidence, mismatch)."""
    remote = location.get("remote")
    scope = location.get("remote_scope")
    mode = location.get("work_mode")
    place = " ".join(fold(location.get(k) or "") for k in ("city", "region", "country", "raw"))
    prefs = [fold(p) for p in cfg.preferred_locations if p.strip()]
    scopes = [fold(s) for s in cfg.accepted_remote_scopes if s.strip()]

    if remote:
        if scope and (fold(scope) == "worldwide" or fold(scope) in scopes or any(p in fold(scope) for p in prefs)):
            return 5, f"Remote — {scope}", False
        if scope is None:
            return 3, "Remote (scope not stated)", False
        if scopes or prefs:
            return 1, f"Remote — {scope}", True
        return 4, f"Remote — {scope}", False
    if prefs:
        if any(p and p in place for p in prefs):
            return 5, "Preferred location", False
        if not place.strip():
            return 1, None, False
        return 0, None, True
    if mode == "hybrid":
        return 3, None, False
    return 2, None, False


def score_job(title: str, description: str, location: dict, cfg: P.MatchConfig | None = None) -> MatchResult:
    cfg = cfg or P.MatchConfig()
    description = description or ""
    kind, title_points, title_evidence, negative_hit = classify_title(title or "", tuple(cfg.extra_negative_titles))
    full_text = f"{title or ''}\n{description}"
    term_text = _plain_arabic(full_text)

    skills = extract_terms(term_text, "tech")
    domains = extract_terms(term_text, "domain")
    resp = extract_terms(term_text, "resp")
    families = sorted({h.family for h in skills + domains + resp if h.family})

    has_description = len(description.strip()) >= 300
    stack = software_stack(full_text, cfg.my_skills)
    tech_points = skill_points(skills, cfg.my_skills, P.CATEGORY_CAPS["tech"], len(stack), has_description,
                               getattr(cfg, "skill_levels", None))
    domain_points = _capped(domains, P.CATEGORY_CAPS["domain"])
    resp_points = _capped(resp, P.CATEGORY_CAPS["responsibilities"])
    folded_title = fold(title or "")
    _, lift_rx, lift_not_rx, developer_rx = _level_res()
    # a generic title over geospatial work in the candidate's own tools: the body speaks for the title
    lifted = (kind == "generic" and has_description and len(families) >= P.MIN_GEO_SIGNALS
              and tech_points >= P.BODY_LIFT_MIN_SKILL_POINTS
              and domain_points + resp_points >= (P.BODY_LIFT_MIN_WORK_POINTS_FULL if tech_points >= P.BODY_LIFT_FULL_SKILL_POINTS
                                                  else P.BODY_LIFT_MIN_WORK_POINTS)
              and bool(lift_rx.search(folded_title)) and not lift_not_rx.search(folded_title))
    if lifted:
        title_points = P.BODY_LIFT_TITLE_POINTS
        title_evidence = f"Geospatial work under a generic title: {(title or '').strip()}"
    if _software_res()[1].search(folded_title) or (developer_rx.search(folded_title) and len(stack) >= P.DEVELOPER_STACK_MIN):
        title_points = min(title_points, P.SOFTWARE_TITLE_MAX_POINTS)
    loc_points, loc_evidence, loc_mismatch = _location_points(location or {}, cfg)

    rejections: list[str] = []
    if negative_hit:
        rejections.append(NEGATIVE_TITLE)
    if kind == "none":
        rejections.append(NO_RELEVANT_TITLE)
    if kind == "generic" and len(families) < P.MIN_GEO_SIGNALS:
        rejections.append(INSUFFICIENT_GEOSPATIAL_SIGNALS)
        title_points = 0
    if loc_mismatch and cfg.strict_location:
        rejections.append(LOCATION_MISMATCH)
    auth_required, sponsorship = work_authorization(full_text, location or {}, cfg)
    if auth_required and cfg.exclude_work_auth_required:
        rejections.append(WORK_AUTHORIZATION_REQUIRED)
    if sponsorship:  # an employer that sponsors makes any location reachable
        loc_points, loc_mismatch = P.CATEGORY_CAPS["location"], False

    exp_points, too_senior = experience_points(description, cfg) if has_description else (0, False)
    if too_senior:
        rejections.append(EXPERIENCE_GAP)
    if missing_languages(full_text, getattr(cfg, "languages", None) or P.CANDIDATE.languages):
        rejections.append(LANGUAGE_REQUIRED)
    if licence_required(title or "", description):
        rejections.append(LICENCE_REQUIRED)
    if int(getattr(cfg, "eqf_level", 0) or 0) < P.DOCTORATE_EQF and doctorate_required(description):
        rejections.append(DEGREE_REQUIRED)
    level_points = seniority_points(title or "", description if has_description else "", cfg)
    temp_points = temporary_points(title or "", description or "")
    score = title_points + tech_points + domain_points + resp_points + loc_points + exp_points + temp_points + level_points
    title_only = False
    weak_title = kind != "none" and weak_only_title(title or "")
    if weak_title and has_description:
        # "Surveyor" / "Mapping" titles need geomatics evidence in the body: another geospatial family, a
        # geospatial tool, or concrete land-survey vocabulary (GNSS, total station, survey software, bornage...).
        body = _plain_arabic(description)
        body_hits = extract_terms(body, "tech") + extract_terms(body, "domain") + extract_terms(body, "resp")
        evidence = [h for h in body_hits if (h.family and h.family != "surveying") or h.canonical in P.SURVEY_EVIDENCE_TERMS]
        if not evidence and not _compiled_weak()[2].search(body):
            rejections.append(INSUFFICIENT_GEOSPATIAL_SIGNALS)
    floor_allowed = not weak_title or kind in ("direct", "adjacent")
    if not has_description and not rejections and floor_allowed and title_points >= cfg.title_only_min_points:
        if score < cfg.medium_threshold:
            score = cfg.medium_threshold
            title_only = True
    score = max(0, min(100, score))

    if rejections:
        tier = TIER_REJECTED
    elif score >= cfg.high_threshold:
        tier = TIER_HIGH
    elif score >= cfg.medium_threshold:
        tier = TIER_POSSIBLE
    else:
        tier = TIER_REJECTED
        rejections.append(LOW_SCORE)
    if tier == TIER_REJECTED and tech_points == 0 and has_description:
        rejections.append(LOW_TECHNICAL_RELEVANCE)
    if tier == TIER_REJECTED and loc_mismatch and LOCATION_MISMATCH not in rejections:
        rejections.append(LOCATION_MISMATCH)

    why: list[str] = []
    if title_evidence and title_points:
        why.append(title_evidence)
    for hit in skills:
        why.append(f"{hit.canonical} {hit.qualifier}" if hit.qualifier else hit.canonical)
    for hit in domains:
        if hit.canonical not in ("GIS", "Geospatial") or not title_points:
            why.append(f"{hit.canonical} domain")
    for hit in resp:
        why.append(hit.canonical)
    if loc_evidence:
        why.append(loc_evidence)
    if sponsorship:
        why.append(SPONSORSHIP_EVIDENCE)
    relocation = relocation_offered(full_text)
    if relocation:
        why.append("Relocation help offered")
    if title_only:
        why.append("Title-only evidence (source provided no description)")

    return MatchResult(
        score=score,
        tier=tier,
        breakdown={
            "title": title_points, "tech": tech_points, "domain": domain_points,
            "responsibilities": resp_points, "location": loc_points,
            **({"experience": exp_points} if exp_points else {}),
            **({"temporary": temp_points} if temp_points else {}),
            **({"seniority": level_points} if level_points else {}),
        },
        title_kind=kind,
        title_evidence=title_evidence,
        skills=skills,
        domains=domains,
        responsibilities=resp,
        geo_families=families,
        why_matched=why,
        rejection_reasons=list(dict.fromkeys(rejections)),
        title_only=title_only,
        skill_fit=(sum(fold(h.canonical) in owned_skills(cfg.my_skills) for h in skills), len(skills) + len(stack)),
        category=role_family(skills + domains + resp),
        eligibility=eligibility(location or {}, auth_required, sponsorship, relocation, cfg),
        confidence=("low" if not has_description or lifted or weak_title else
                    "high" if kind in ("direct", "adjacent", "geo_title") and len(skills) + len(domains) + len(resp) >= 5 else "medium"),
    )
