"""Tailoring the CV by order alone: the master's own sentences, rearranged so the most relevant come first.

What may move: the bullets inside one role, the skill rows, the projects (a catch-all "Other tools" row stays last), and
the Freelance section, which goes before Professional experience for a mining or land job. Nothing is reworded, added
or removed: no summary is rewritten, no date or title touched. `check` proves it on every copy, and a copy that fails
is not used.

The master is the HTML the owner's PDF CV is printed from (one A4 page, `<h2>` sections, `<ul><li>` bullets,
`<p class="skill">` rows): see the portfolio README, "Updating the CV".
"""
from __future__ import annotations

import html
import re
from collections import Counter
from dataclasses import dataclass, field

from ..matching.matcher import extract_terms, score_job
from ..utils.text import fold

H2_RE = re.compile(r"(?=<h2[ >])")
UL_RE = re.compile(r"(<ul>)(.*?)(</ul>)", re.S)
LI_SPLIT_RE = re.compile(r"(<li>.*?</li>)", re.S)
SKILLS_RE = re.compile(r'(?:<p class="skill">.*?</p>\s*)+', re.S)
SKILL_ROW_RE = re.compile(r'(<p class="skill">.*?</p>)', re.S)
ROLE_RE = re.compile(r'<section class="role">.*?</section>', re.S)
WHEN_RE = re.compile(r'<span class="when">(.*?)</span>', re.S)
PINNED_LAST_RE = re.compile(r"^\s*(?:other|others|autres?)\b")  # "Other tools:" is a catch-all: it stays at the end
MINING_FAMILY = "Mining & land GIS"


def visible_text(markup: str) -> str:
    """The text a reader sees: no head, no styles, no tags."""
    markup = re.sub(r"(?is)<(head|style|script)[^>]*>.*?</\1>", " ", markup)
    markup = re.sub(r"(?s)<!--.*?-->", " ", markup)
    return html.unescape(re.sub(r"<[^>]+>", " ", markup))


def _plain(fragment: str) -> str:
    return re.sub(r"\s+", " ", visible_text(fragment)).strip()


@dataclass
class Move:
    section: str
    item: str
    before: int  # 1-based position in the master
    after: int   # 1-based position in the copy

    def to_dict(self) -> dict:
        return {"change": "moved", "section": self.section, "item": self.item, "from_position": self.before,
                "to_position": self.after, "source": "the master CV: the same text, in another position"}


@dataclass
class Tailoring:
    html: str
    moves: list[Move] = field(default_factory=list)
    section_order: list[str] = field(default_factory=list)  # headings, when the order of sections changed
    job_terms: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.moves or self.section_order)

    def changes(self) -> list[dict]:
        out = []
        if self.section_order:
            out.append({"change": "section order", "order": self.section_order,
                        "source": "the master CV's own sections; Freelance is current work that the job is about"})
        return out + [m.to_dict() for m in self.moves]


# Relevance of one CV item to the posting. What the work is about (domains, tasks) says more than which tools it names:
# a bullet that lists three tools must not outrank the one that describes the posting's own work. Words found in nearly
# every geospatial text decide nothing, and a weak score moves nothing: the master's order stands unless the evidence is
# clear.
TOOL_FACTOR = 0.5
WORK_FACTOR = 2.0
FAMILY_BONUS = 3.0
GENERIC_TERMS = {"GIS", "Geospatial", "Spatial data", "Geomatics", "Mapping"}
GENERIC_FAMILIES = {"gis", None}
MIN_RELEVANCE = 6.0


def _hits(text: str) -> list[tuple[str, object]]:
    return [(kind, hit) for kind in ("tech", "domain", "resp") for hit in extract_terms(text, kind)
            if hit.canonical not in GENERIC_TERMS]


def job_profile(title: str, description: str) -> tuple[dict[str, tuple[str, int, str | None]], str]:
    """({term: (kind, weight, family)} named in the posting, kind of job): what relevance is measured against."""
    terms = {hit.canonical: (kind, hit.weight, hit.family) for kind, hit in _hits(f"{title}\n{description}")}
    return terms, score_job(title, description, {}).category


def relevance(fragment: str, terms: dict) -> float:
    families = {family for _, _, family in terms.values()} - GENERIC_FAMILIES
    hits = _hits(_plain(fragment))
    score = sum(weight * (TOOL_FACTOR if kind == "tech" else WORK_FACTOR)
                for kind, weight, _ in (terms[h.canonical] for _, h in hits if h.canonical in terms))
    score += FAMILY_BONUS * len({h.family for _, h in hits} & families)
    return score if score >= MIN_RELEVANCE else 0.0


def _reorder(items: list[str], terms: dict[str, int]) -> list[int]:
    """New order (indices into items): most relevant first, ties in the master's order, a catch-all row last."""
    pinned = [i for i, item in enumerate(items) if PINNED_LAST_RE.search(fold(_plain(item)))]
    free = [i for i in range(len(items)) if i not in pinned]
    scores = {i: relevance(items[i], terms) for i in free}
    return sorted(free, key=lambda i: (-scores[i], i)) + pinned


def _heading(segment: str) -> str:
    m = re.match(r"<h2[^>]*>(.*?)</h2>", segment, re.S)
    return _plain(m.group(1)) if m else ""


def _label(item: str) -> str:
    text = _plain(item)
    return text if len(text) <= 70 else text[:67].rstrip() + "..."


def tailor(master: str, title: str, description: str) -> Tailoring:
    terms, family = job_profile(title, description)
    head, *segments = H2_RE.split(master)
    moves: list[Move] = []

    def reorder_list(segment: str) -> str:
        section = _heading(segment)

        def one_ul(m: re.Match) -> str:
            parts = LI_SPLIT_RE.split(m.group(2))  # [sep, li, sep, li, ..., sep]
            items, seps = parts[1::2], parts[0::2]
            order = _reorder(items, terms)
            for new_pos, old in enumerate(order):
                if new_pos != old:
                    moves.append(Move(section, _label(items[old]), old + 1, new_pos + 1))
            rebuilt = seps[0]
            for k, old in enumerate(order):
                rebuilt += items[old] + seps[k + 1]
            return m.group(1) + rebuilt + m.group(3)

        def one_skills_run(m: re.Match) -> str:
            parts = SKILL_ROW_RE.split(m.group(0))
            items, seps = parts[1::2], parts[0::2]
            order = _reorder(items, terms)
            for new_pos, old in enumerate(order):
                if new_pos != old:
                    moves.append(Move(section, _label(items[old]), old + 1, new_pos + 1))
            rebuilt = seps[0]
            for k, old in enumerate(order):
                rebuilt += items[old] + seps[k + 1]
            return rebuilt

        return SKILLS_RE.sub(one_skills_run, UL_RE.sub(one_ul, segment))

    segments = [reorder_list(s) for s in segments]
    section_order: list[str] = []
    if family == MINING_FAMILY:
        headings = [fold(_heading(s)) for s in segments]
        free = next((i for i, h in enumerate(headings) if "freelance" in h), None)
        work = next((i for i, h in enumerate(headings) if "experience" in h), None)
        if free is not None and work is not None and free > work:
            segments.insert(work, segments.pop(free))
            section_order = [_heading(s) for s in segments]
    return Tailoring(head + "".join(segments), moves, section_order, sorted(terms))


# ---------------------------------------------------------------------------------------------------- the proof
def _canonical(markup: str) -> tuple[str, Counter]:
    """(the part before the first section, every section with its lists sorted): two CVs with the same canonical form
    differ only in order."""
    head, *segments = H2_RE.split(markup)

    def sort_ul(m: re.Match) -> str:
        parts = LI_SPLIT_RE.split(m.group(2))
        return m.group(1) + "".join(sorted(p.strip() for p in parts[1::2])) + m.group(3)

    def sort_skills(m: re.Match) -> str:
        return "".join(sorted(SKILL_ROW_RE.findall(m.group(0))))

    return head, Counter(re.sub(r"\s+", " ", SKILLS_RE.sub(sort_skills, UL_RE.sub(sort_ul, s))).strip() for s in segments)


def roles_and_dates(markup: str) -> list[tuple[str, tuple[str, ...]]]:
    """Every role, with the dates printed in it: what must never move from one role to another."""
    out = []
    for role in ROLE_RE.findall(markup):
        head = re.search(r'<span class="what">(.*?)</span>', role, re.S)
        out.append((_plain(head.group(1)) if head else "", tuple(_plain(w) for w in WHEN_RE.findall(role))))
    return sorted(out)


def check(master: str, copy: str) -> list[dict]:
    """The checks a tailored copy must pass. Each is {"check", "ok", "detail"}."""
    m_head, m_sections = _canonical(master)
    c_head, c_sections = _canonical(copy)
    m_words, c_words = Counter(visible_text(master).split()), Counter(visible_text(copy).split())
    added, removed = c_words - m_words, m_words - c_words
    return [
        {"check": "header, contact details and summary unchanged", "ok": m_head == c_head,
         "detail": "" if m_head == c_head else "the part above the first section differs from the master"},
        {"check": "every section holds the master's items, only reordered", "ok": m_sections == c_sections,
         "detail": "" if m_sections == c_sections else "a section's content differs from the master beyond order"},
        {"check": "roles, job titles and dates unchanged", "ok": roles_and_dates(master) == roles_and_dates(copy),
         "detail": "" if roles_and_dates(master) == roles_and_dates(copy) else "a role or a date differs from the master"},
        {"check": "no word added or removed", "ok": not added and not removed,
         "detail": "" if not (added or removed) else f"added {sorted(added)[:8]}, removed {sorted(removed)[:8]}"},
    ]
