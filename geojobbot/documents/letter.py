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
    """The position as the candidate names it: the posting's title in the masculine, without its gender marker, contract
    type or reference."""
    position = GENDER_MARKER_RE.sub("", masculine(title or ""))
    while CONTRACT_MARKER_RE.search(position):
        position = CONTRACT_MARKER_RE.sub("", position)
    return re.sub(r"\s{2,}", " ", position).strip(" -–|,")


# The owner names the position in the masculine only, never with the feminine form beside it (asked on 2026-12-01, after
# "Coordonnateur(-rice) - Géomatique marine" went out). A posting's inclusive writing keeps its masculine word:
# "Expert(e)", "Coordonnateur(-rice)", "Dessinateur·rice", "Technicien.ne", "Géomaticien/ne", "Geomatiker/in",
# "Technicien / Technicienne"; and a role a posting names in the feminine only ("Technicienne SIG") is named in the masculine.
LETTER = r"[^\W\d_]"
# "Expert(e)", "Expert(e)s", "Coordonnateur(-rice)"; or "Expert·e", "Chargé.e.s", "Technicien-ne", "Geomatiker/in"
FEMININE_SUFFIX_RE = re.compile(rf"(?<={LETTER})(?:\(\s*[-·•⋅‧.]?\s*({LETTER}{{1,6}})\s*\)"
                                rf"|([·•⋅‧.\-/*:_])({LETTER}{{1,6}})((?:[·•⋅‧.]s)?)(?!{LETTER}))", re.I)
SPACED_E_RE = re.compile(rf"(?<={LETTER})\s+\(\s*e\s*\)(?!{LETTER})", re.I)  # "Expert (e) SIG"
DOUBLE_FORM_RE = re.compile(rf"(?<!{LETTER})({LETTER}+)(\s*/\s*|\s+ou\s+)({LETTER}+)(?!{LETTER})", re.I)
WORD_RE = re.compile(rf"{LETTER}+")
ENGLISH_ENDINGS = ("ist", "yst", "ect")  # "Analyst / Analyste", "Specialist / Spécialiste", "Architect / Architecte"
GERMAN_SEPARATORS = "/*:_("
# roles and the adjectives of a person a posting may give in the feminine only; a general rule ("-euse" > "-eur",
# "-ée" > "-é") would also turn "foreuse" (a drill rig) into "foreur" and "données" into "donnés"
FEMININE_ROLES = {fold(f): m for f, m in (
    ("technicienne", "technicien"), ("géomaticienne", "géomaticien"), ("informaticienne", "informaticien"),
    ("ingénieure", "ingénieur"), ("dessinatrice", "dessinateur"), ("projeteuse", "projeteur"), ("chargée", "chargé"),
    ("experte", "expert"), ("coordinatrice", "coordinateur"), ("coordonnatrice", "coordonnateur"), ("consultante", "consultant"),
    ("développeuse", "développeur"), ("développeure", "développeur"), ("directrice", "directeur"),
    ("administratrice", "administrateur"), ("opératrice", "opérateur"), ("assistante", "assistant"), ("animatrice", "animateur"),
    ("conductrice", "conducteur"), ("contrôleuse", "contrôleur"), ("superviseuse", "superviseur"), ("superviseure", "superviseur"),
    ("conseillère", "conseiller"), ("chercheuse", "chercheur"), ("chercheure", "chercheur"), ("enquêtrice", "enquêteur"),
    ("inspectrice", "inspecteur"), ("auditrice", "auditeur"), ("formatrice", "formateur"), ("rédactrice", "rédacteur"),
    ("programmeuse", "programmeur"), ("intégratrice", "intégrateur"), ("arpenteuse", "arpenteur"), ("arpenteure", "arpenteur"),
    ("cheffe", "chef"), ("adjointe", "adjoint"), ("employée", "employé"), ("attachée", "attaché"),
    ("déléguée", "délégué"), ("référente", "référent"), ("alternante", "alternant"), ("doctorante", "doctorant"),
    ("étudiante", "étudiant"), ("confirmée", "confirmé"), ("expérimentée", "expérimenté"), ("débutante", "débutant"),
    ("diplômée", "diplômé"))}


def _feminine_of(masc: str, ending: str) -> bool:
    """Whether `ending` makes the feminine of the word `masc`: "Expert"+"e", "Technicien"+"ne", "Dessinateur"+"rice"."""
    m, e = fold(masc), fold(ending)
    return ((e == "e" and not masc.lower().endswith("e")) or (e == "ne" and m.endswith("n")) or (e == "le" and m.endswith("l"))
            or (e == "fe" and m.endswith("f")) or (e in ("se", "euse") and m.endswith("eur"))
            or (e in ("rice", "trice") and m.endswith("teur")) or (e in ("ere", "iere") and m.endswith("er"))
            or (e in ("ve", "ive") and m.endswith("f")))


def _is_feminine(fem: str, masc: str) -> bool:
    """Whether `fem` is the feminine of `masc` ("Technicienne" of "Technicien"). An English "-ist", "-yst" or "-ect" is not
    a French masculine: in "GIS Analyst / Analyste SIG" the two words are two languages, not two genders."""
    f, m = fold(fem), fold(masc)
    if m.endswith(ENGLISH_ENDINGS) or f == m:
        return False
    return f in {m + "e", m + "ne", m + "le", m + "fe", m + "in", m[:-1] + "se" if m.endswith("eur") else "",
                 m[:-3] + "rice" if m.endswith("teur") else "", m[:-2] + "ere" if m.endswith("er") else "",
                 m[:-1] + "ve" if m.endswith("f") else ""} - {""}


def _same_case(like: str, word: str) -> str:
    return word.upper() if like.isupper() and len(like) > 1 else word[:1].upper() + word[1:] if like[:1].isupper() else word


def masculine(text: str) -> str:
    """The text with every inclusive or double form reduced to its masculine word, and feminine-only roles made masculine."""
    def suffix(m: re.Match) -> str:
        base = re.search(rf"{LETTER}+$", m.string[:m.start()]).group(0)
        ending, separator = (m.group(1), "(") if m.group(1) else (m.group(3), m.group(2))  # "(e)s": the "s" stays
        german = fold(ending) in ("in", "innen") and separator in GERMAN_SEPARATORS
        return ("s" if m.group(4) else "") if german or _feminine_of(base, ending) else m.group(0)

    def double(m: re.Match) -> str:
        first, second = m.group(1), m.group(3)
        return first if _is_feminine(second, first) else second if _is_feminine(first, second) else m.group(0)

    def role(m: re.Match) -> str:
        masc = FEMININE_ROLES.get(fold(m.group(0)))
        return _same_case(m.group(0), masc) if masc else m.group(0)

    text = SPACED_E_RE.sub("", text or "")
    text = FEMININE_SUFFIX_RE.sub(suffix, text)
    text = DOUBLE_FORM_RE.sub(double, text)
    return WORD_RE.sub(role, text)


def position_fields(position: str, lang: str) -> dict[str, str]:
    """The letter's two position fields for a position: in English the subject names it bare ("the position of GIS
    Engineer") and the body with its article ("as a GIS Engineer"); in French both with theirs ("d'Expert SIG")."""
    return {"subject_position": position.strip() if lang == "en" else with_article(position, lang),
            "body_position": with_article(position, lang)}


MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
             "December")


def language_of(template: str) -> str:
    """The master's language, from its <html lang="..."> (French when it does not say)."""
    m = re.search(r'<html[^>]*\blang="([a-z]{2})', template or "")
    return m.group(1) if m else "fr"


# English "an": before a vowel sound. "a University", "a User", "a Utilities", "a UAV" and "a European" start with a
# "you" sound; "an Urban Planner", "an Unmanned..." do not.
EN_AN_RE = re.compile(r"[AaIiOoÀ-Åà-å]|[EeÈ-Ëè-ë](?![Uu])|[Uu](?![A-Z]|ni|s[aeu]|ti|te|b|k|r[aeio])")


def with_article(position: str, lang: str = "fr") -> str:
    """French: "d'Ingénieur SIG", "de Technicien SIG" (elision before a vowel or a mute h). English: "a GIS Engineer",
    "an Analyst", "an Urban Planner", "a University Lecturer"."""
    position = position.strip()
    if lang == "en":
        return ("an " if EN_AN_RE.match(position) else "a ") + position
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
              **position_fields(position, lang)}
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
