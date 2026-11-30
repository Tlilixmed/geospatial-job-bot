"""The motivation letter: the master's text, with only the fields an application must change.

The master is an HTML page whose changeable parts are marked `<span data-field="NAME">text</span>`. The fields:

  place_date        "Tunisie, le 29 juin 2026"           the place stays; the date becomes today's
  recipient         "À l'attention du Responsable des…"  a named contact replaces it only when the owner gives one
  department        "Service des Ressources Humaines"    kept, unless a named contact is given
  company           "Entreprise partenaire SIG"           the employer's name
  subject_position  "d'Ingénieur SIG / Géomaticien"        the position, with its French article
  body_position     "d'Ingénieur SIG"                     the same, in the first paragraph

Everything else is the master's, word for word, and `check` proves it. Reasons for applying or references to the
employer are not written: without a fact behind them they would be invented.

A correction the owner asked for in the master itself (another e-mail address) is marked
`<span data-owner-edit="what the original says" data-why="the owner's instruction">the corrected text</span>`: the master is
then checked against the owner's PDF with the original put back, and every report lists the correction.
"""
from __future__ import annotations

import html
import re
from datetime import datetime

from ..utils.text import fold
from .cv import visible_text

FIELD_RE = re.compile(r'(<span data-field="([a-z_]+)">)(.*?)(</span>)', re.S)
REQUIRED_FIELDS = {"place_date", "recipient", "department", "company", "subject_position", "body_position"}
OWNER_EDIT_RE = re.compile(r'<span data-owner-edit="([^"]*)"(?: data-why="([^"]*)")?>(.*?)</span>', re.S)


def owner_edits(template: str) -> list[dict]:
    """The corrections the owner made to the master, each with the original text it replaces."""
    return [{"original": html.unescape(original), "corrected": html.unescape(corrected), "why": html.unescape(why or "")}
            for original, why, corrected in OWNER_EDIT_RE.findall(template)]


def as_written(template: str) -> str:
    """The master as the owner's PDF has it: every correction undone, to check the transcription against that PDF."""
    return OWNER_EDIT_RE.sub(lambda m: m.group(1), template)
MONTHS_FR = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre",
             "décembre")


def fields(template: str) -> dict[str, str]:
    return {name: html.unescape(value) for _, name, value, _ in FIELD_RE.findall(template)}


def missing_fields(template: str) -> list[str]:
    return sorted(REQUIRED_FIELDS - set(fields(template)))


# Gender and diversity markers belong to the posting, not to the position a candidate names: "(H/F)", "(m/w/d)", "- F/H"
# longest first: "m/f/d" must not stop at "m/f"
GENDER_MARKER_RE = re.compile(r"\s*(?:[-–|]\s*)?\(?(?<![^\W\d_])(?:m\s*/\s*w\s*/\s*d|m\s*/\s*f\s*/\s*d|w\s*/\s*m\s*/\s*d|f\s*/\s*m\s*/\s*d|"
                              r"h\s*/\s*f|f\s*/\s*h|m\s*/\s*f|f\s*/\s*m|all\s+genders)(?![^\W\d_])\)?", re.I)


# ...and so do the contract type and the reference that some boards append: "Technicien SIG - CDI", "GIS Analyst (Ref 1234)"
CONTRACT_MARKER_RE = re.compile(r"\s*(?:[-–|,]\s*|\()(?:cdi|cdd|stage|interim|intérim|full[\s-]?time|part[\s-]?time|permanent|"
                                r"temporary|contract|ref\.?\s*[\w-]+|réf\.?\s*[\w-]+)\)?\s*$", re.I)


def clean_position(title: str) -> str:
    """The position as the candidate names it: the posting's title without its gender marker, contract type or reference."""
    position = GENDER_MARKER_RE.sub("", title or "")
    while CONTRACT_MARKER_RE.search(position):
        position = CONTRACT_MARKER_RE.sub("", position)
    return re.sub(r"\s{2,}", " ", position).strip(" -–|,")


MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
             "December")


def language_of(template: str) -> str:
    """The master's language, from its <html lang="..."> (French when it does not say)."""
    m = re.search(r'<html[^>]*\blang="([a-z]{2})', template or "")
    return m.group(1) if m else "fr"


def with_article(position: str, lang: str = "fr") -> str:
    """French: "d'Ingénieur SIG", "de Technicien SIG" (elision before a vowel or a mute h). English: "a GIS Engineer",
    "an Analyst"."""
    position = position.strip()
    if lang == "en":
        return ("an " if fold(position[:1]) in "aeio" and position[:1] else "a ") + position
    return ("d'" if fold(position[:1]) in "aeiouyh" and position[:1] else "de ") + position


def place_date(master_value: str, now: datetime, lang: str = "fr") -> str:
    """The master's place ("Tunisie", "Tunisia"), today's date in the letter's language."""
    place = re.split(r",", master_value)[0].strip()
    if lang == "en":
        return f"{place or 'Tunisia'}, {now.day} {MONTHS_EN[now.month - 1]} {now.year}"
    day = "1er" if now.day == 1 else str(now.day)
    return f"{place or 'Tunisie'}, le {day} {MONTHS_FR[now.month - 1]} {now.year}"


def fill(template: str, values: dict[str, str]) -> str:
    def one(m: re.Match) -> str:
        name = m.group(2)
        return m.group(1) + (html.escape(values[name], quote=False) if name in values else m.group(3)) + m.group(4)

    return FIELD_RE.sub(one, template)


def values_for(template: str, *, company: str, position: str, now: datetime, contact: str | None = None) -> dict[str, str]:
    """The field values for one application, in the master's language. In English the subject names the position bare
    ("the position of GIS Engineer") and the body with its article ("as a GIS Engineer")."""
    master, lang = fields(template), language_of(template)
    values = {"place_date": place_date(master.get("place_date", ""), now, lang), "company": company.strip(),
              "subject_position": position.strip() if lang == "en" else with_article(position, lang),
              "body_position": with_article(position, lang)}
    if contact and contact.strip():
        values["recipient"] = (f"For the attention of {contact.strip()}" if lang == "en" else f"À l'attention de {contact.strip()}")
    return values


def _without_fields(markup: str) -> str:
    return re.sub(r"\s+", " ", visible_text(FIELD_RE.sub(lambda m: m.group(1) + "\x00" + m.group(4), markup))).strip()


def check(template: str, copy: str, values: dict[str, str]) -> list[dict]:
    same_body = _without_fields(template) == _without_fields(copy)
    got = fields(copy)
    wrong = {k: got.get(k) for k, v in values.items() if got.get(k) != v}
    return [
        {"check": "every word outside the fields is the master's", "ok": same_body,
         "detail": "" if same_body else "the letter's text differs from the master outside the changeable fields"},
        {"check": "the fields hold the application's values", "ok": not wrong,
         "detail": "" if not wrong else f"unexpected field values: {wrong}"},
        {"check": "the template has all its fields", "ok": not missing_fields(copy),
         "detail": "" if not missing_fields(copy) else f"missing: {missing_fields(copy)}"},
    ]
