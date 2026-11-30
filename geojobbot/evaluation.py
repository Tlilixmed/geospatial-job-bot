"""Measure the matcher against postings whose right answer is known: python -m geojobbot evaluate

The labelled set is tests/eval/jobs.toml. Each posting has a grade from 0 (not for this candidate) to 3 (ideal), and the
harness reports how the rules do on it: precision, recall, the false positives and negatives by name, and how often a
better job outranks a worse one. Run it before and after a change to the matching rules, so that a change is judged on
all the postings at once and not on the one that prompted it.

`--real` measures the same way on the jobs the owner applied to (good) and hid (not good), where their text is still
kept. Those labels are rougher: a job can be hidden for its location alone.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from .core.jobs import alert_block_reason
from .matching.matcher import score_job
from .models import TIER_HIGH, TIER_POSSIBLE
from .utils.dates import to_iso
from .utils.location import parse_location

DEFAULT_FILE = Path(__file__).resolve().parent.parent / "tests" / "eval" / "jobs.toml"
SETTINGS_KEYS = ("accepted_remote_scopes", "preferred_locations", "high_threshold", "medium_threshold")
RELEVANT = 2  # grades from here up should alert; grade 0 must not; grade 1 is acceptable either way


@dataclass
class Case:
    id: str
    title: str
    grade: int
    description: str = ""
    location: str = ""
    type: str = ""
    reason: str = ""  # the rejection a grade-0 posting should get
    note: str = ""
    posted_days_ago: int | None = None
    source_type: str = "aggregator"
    location_dict: dict | None = None  # a stored job's parsed location (real cases)


@dataclass
class Outcome:
    case: Case
    score: int
    tier: str
    accepted: bool  # would alert: High or Possible, and not too old
    reasons: list[str] = field(default_factory=list)
    breakdown: dict = field(default_factory=dict)

    @property
    def rank(self) -> int:
        """Where the owner would see it: accepted jobs by score, everything else below them."""
        return self.score if self.accepted else -1


def load_cases(path=None) -> tuple[list[Case], dict]:
    """(cases, settings overrides). A malformed file is an error, never a shorter list."""
    with Path(path or DEFAULT_FILE).open("rb") as fh:
        data = tomllib.load(fh)
    cases, seen = [], set()
    for row in data.get("job") or []:
        case = Case(**{**row, "description": (row.get("description") or "").strip()})
        if not case.id or case.id in seen:
            raise ValueError(f"evaluation set: missing or repeated id {case.id!r}")
        if case.grade not in (0, 1, 2, 3):
            raise ValueError(f"evaluation set: {case.id} has grade {case.grade!r}, expected 0 to 3")
        if not case.title.strip():
            raise ValueError(f"evaluation set: {case.id} has no title")
        seen.add(case.id)
        cases.append(case)
    if not cases:
        raise ValueError("evaluation set: no [[job]] entries")
    overrides = data.get("settings") or {}
    unknown = sorted(set(overrides) - set(SETTINGS_KEYS))
    if unknown:
        raise ValueError(f"evaluation set: [settings] does not take {', '.join(unknown)}")
    return cases, overrides


def judge(case: Case, settings, now) -> Outcome:
    location = case.location_dict if case.location_dict is not None else parse_location(case.location).to_dict()
    result = score_job(case.title, case.description, location, settings.match_config())
    reasons = list(result.rejection_reasons)
    accepted = result.tier in (TIER_HIGH, TIER_POSSIBLE)
    if accepted and case.posted_days_ago is not None:
        rec = {"posted_at": to_iso(now - timedelta(days=case.posted_days_ago)), "posted_at_reliable": True,
               "sources": [{"source_type": case.source_type}]}
        block = alert_block_reason(rec, settings, now)
        if block:
            reasons.append(block)
            accepted = False
    return Outcome(case, result.score, result.tier, accepted, reasons, dict(result.breakdown))


def evaluate(cases: list[Case], settings, now, overrides: dict | None = None) -> list[Outcome]:
    for key, value in (overrides or {}).items():
        setattr(settings, key, value)
    return [judge(case, settings, now) for case in cases]


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def summarize(outcomes: list[Outcome]) -> dict:
    relevant = [o for o in outcomes if o.case.grade >= RELEVANT]
    unwanted = [o for o in outcomes if o.case.grade == 0]
    hits = [o for o in relevant if o.accepted]
    false_negatives = [o for o in relevant if not o.accepted]
    false_positives = [o for o in unwanted if o.accepted]
    high = [o for o in outcomes if o.accepted and o.tier == TIER_HIGH and o.case.grade != 1]
    ideal = [o for o in outcomes if o.case.grade == 3]
    # a posting rejected for another reason than the one it should get is right by accident
    wrong_reason = [o for o in unwanted if o.case.reason and not o.accepted and o.case.reason not in o.reasons]
    pairs = [(a, b) for a in outcomes for b in outcomes if a.case.grade > b.case.grade]
    return {
        "cases": len(outcomes),
        "relevant": len(relevant),
        "unwanted": len(unwanted),
        "precision": _share(len(hits), len(hits) + len(false_positives)),
        "recall": _share(len(hits), len(relevant)),
        "high_precision": _share(sum(o.case.grade >= RELEVANT for o in high), len(high)),
        "ideal_as_high": _share(sum(o.accepted and o.tier == TIER_HIGH for o in ideal), len(ideal)),
        "ranking": _share(sum(a.rank > b.rank for a, b in pairs), len(pairs)),
        "false_positives": sorted(o.case.id for o in false_positives),
        "false_negatives": sorted(o.case.id for o in false_negatives),
        "wrong_reason": sorted(o.case.id for o in wrong_reason),
    }


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.0f}%"


def format_report(outcomes: list[Outcome], verbose: bool = False) -> str:
    s = summarize(outcomes)
    by_id = {o.case.id: o for o in outcomes}
    lines = [
        f"{s['cases']} postings: {s['relevant']} should alert, {s['unwanted']} must not, "
        f"{s['cases'] - s['relevant'] - s['unwanted']} either way",
        f"Precision       {_percent(s['precision'])}   of the postings that alert, the share that should",
        f"Recall          {_percent(s['recall'])}   of the postings that should alert, the share that do",
        f"High precision  {_percent(s['high_precision'])}   of the High matches, the share that should alert",
        f"Ideal as High   {_percent(s['ideal_as_high'])}   of the ideal postings, the share shown as High",
        f"Ranking         {_percent(s['ranking'])}   of the pairs, the better posting ranks above the worse one",
    ]
    for title, key in (("Missed (should alert, does not)", "false_negatives"),
                       ("Wrongly alerted (must not alert, does)", "false_positives"),
                       ("Rejected, but not for the expected reason", "wrong_reason")):
        if s[key]:
            lines += ["", title]
            for cid in s[key]:
                o = by_id[cid]
                why = ", ".join(o.reasons) or o.tier
                expected = f"  expected {o.case.reason}" if key == "wrong_reason" else ""
                lines.append(f"  {o.score:3d}  {cid}  \"{o.case.title}\"  [{why}]{expected}")
    if verbose:
        lines += ["", "All postings, as the owner would see them ranked"]
        for o in sorted(outcomes, key=lambda o: (-o.rank, -o.case.grade, o.case.id)):
            shown = o.tier if o.accepted else "rejected"
            parts = " ".join(f"{k[:5]}={v}" for k, v in o.breakdown.items())
            lines.append(f"  grade {o.case.grade}  {o.score:3d} {shown:8s}  {o.case.id:38s} {parts}"
                         + (f"  [{', '.join(o.reasons)}]" if o.reasons else ""))
    return "\n".join(lines)


def real_cases(jobs: dict, prefs: dict, descriptions) -> tuple[list[Case], int]:
    """(cases, skipped) from the owner's own decisions: applied-to jobs are grade 3 and hidden ones grade 0. Only a job
    whose full text is still kept can be scored again; the others are counted as skipped."""
    labels = {cid: 0 for cid in prefs.get("hidden") or []}
    labels.update({cid: 3 for cid in prefs.get("applied") or {}})  # applying outweighs an earlier hide
    cases, skipped = [], 0
    for cid, grade in labels.items():
        rec = jobs.get(cid)
        text = descriptions.get(cid) if rec else ""
        if not rec or not text:
            skipped += 1
            continue
        location = {key: rec.get(key) for key in ("city", "region", "country", "remote", "remote_scope", "work_mode")}
        location["raw"] = rec.get("location_raw") or ""
        cases.append(Case(id=cid, title=rec.get("title") or "", grade=grade, description=text, type="real",
                          location_dict=location))
    return cases, skipped
