"""The candidate, read from config/profile.toml: skills with a level and the evidence for it, years, languages.

Kept apart from the matching vocabulary (profile.py) so that the person can be described, corrected and reviewed without
touching a rule. The scorer takes the skills the candidate has from here and the AI review takes its description of the
candidate from here, so the two cannot drift apart. A missing or malformed file is an error: the bot must never score
jobs against an empty profile.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_FILE = Path(__file__).resolve().parents[2] / "config" / "profile.toml"
LEVELS = ("professional", "project", "working", "developing", "interest", "unknown")
OWNED_LEVELS = ("professional", "project", "working", "developing")  # what the scorer counts as a skill the candidate has


@dataclass(frozen=True)
class Skill:
    name: str
    level: str
    evidence: str = ""
    label: str = ""       # wording for the AI when the matcher's name is too broad
    matcher: bool = True  # False: the matcher has no term of this name, the skill is only told to the AI

    @property
    def owned(self) -> bool:
        return self.level in OWNED_LEVELS


@dataclass(frozen=True)
class Candidate:
    headline: str
    experience_years: int
    languages: tuple[str, ...]
    summary: str = ""
    education: str = ""
    preferences: str = ""
    eqf_level: int = 0  # European Qualifications Framework level of the highest diploma (6 bachelor, 7 master, 8 doctorate)
    skills: tuple[Skill, ...] = ()
    experience: tuple[dict, ...] = field(default_factory=tuple)

    def owned(self) -> list[str]:
        """Names of the matcher's skills the candidate has, in the file's order."""
        return [s.name for s in self.skills if s.matcher and s.owned]

    def level_of(self, name: str) -> str:
        wanted = name.strip().lower()
        return next((s.level for s in self.skills if s.name.lower() == wanted), "unknown")

    def ai_text(self) -> str:
        """The candidate as the AI review reads it: the levels are spelled out, so that a tool with first experience is
        not taken for a strength."""
        def named(*levels: str) -> str:
            return ", ".join(s.label or s.name for s in self.skills if s.level in levels)

        parts = [f"{self.headline}, about {self.experience_years} years of experience.", self.summary]
        for intro, levels in (("Professional experience with: ", ("professional",)),
                              ("Used in own projects or alongside other work: ", ("project", "working")),
                              ("First experience only, not a strength: ", ("developing",))):
            if named(*levels):
                parts.append(intro + named(*levels) + ".")
        parts += [self.education, f"Speaks {', '.join(self.languages)}." if self.languages else "", self.preferences]
        return " ".join(p.strip() for p in parts if p and p.strip())


def _text(table: dict, key: str, where: str, required: bool = False) -> str:
    value = table.get(key, "")
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(f"{where}: {key!r} must be {'a non-empty ' if required else 'a '}string")
    return " ".join(value.split())


def load(path=None) -> Candidate:
    """Read and check the profile file. Raises ValueError (or OSError when it is missing): there is no default candidate."""
    source = Path(path or os.environ.get("PROFILE_FILE") or DEFAULT_FILE)
    with source.open("rb") as fh:
        data = tomllib.load(fh)
    who = data.get("candidate")
    if not isinstance(who, dict):
        raise ValueError(f"{source}: no [candidate] table")
    years = who.get("experience_years")
    if isinstance(years, bool) or not isinstance(years, int) or not 0 <= years <= 60:
        raise ValueError(f"{source}: experience_years must be a whole number of years")
    languages = who.get("languages") or []
    if not isinstance(languages, list) or not all(isinstance(x, str) and x.strip() for x in languages):
        raise ValueError(f"{source}: languages must be a list of names")
    eqf = who.get("eqf_level", 0)
    if isinstance(eqf, bool) or not isinstance(eqf, int) or not 0 <= eqf <= 8:
        raise ValueError(f"{source}: eqf_level must be a whole number from 0 to 8")
    skills, seen = [], set()
    for row in data.get("skills") or []:
        name = _text(row, "name", f"{source} [[skills]]", required=True)
        where = f"{source} skill {name!r}"
        level = _text(row, "level", where, required=True)
        if level not in LEVELS:
            raise ValueError(f"{where}: level {level!r} is not one of {', '.join(LEVELS)}")
        if name.lower() in seen:
            raise ValueError(f"{where}: listed twice")
        matcher = row.get("matcher", True)
        if not isinstance(matcher, bool):
            raise ValueError(f"{where}: matcher must be true or false")
        skill = Skill(name, level, _text(row, "evidence", where), _text(row, "label", where), matcher)
        if skill.owned and not skill.evidence:
            raise ValueError(f"{where}: a level of {level!r} needs evidence")
        seen.add(name.lower())
        skills.append(skill)
    if not any(s.matcher and s.owned for s in skills):
        raise ValueError(f"{source}: no skill the scorer can count")
    return Candidate(
        headline=_text(who, "headline", f"{source} [candidate]", required=True),
        experience_years=years,
        languages=tuple(x.strip() for x in languages),
        summary=_text(who, "summary", f"{source} [candidate]"),
        education=_text(who, "education", f"{source} [candidate]"),
        preferences=_text(who, "preferences", f"{source} [candidate]"),
        eqf_level=eqf,
        skills=tuple(skills),
        experience=tuple(dict(row) for row in data.get("experience") or []),
    )
