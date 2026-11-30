"""Which language an application should be in: the one the employer asks for, otherwise the posting's own."""
from __future__ import annotations

import re

from ..utils.text import fold

# Short function words: frequent in every text of a language and rare in the others. Folded (no accents).
STOPWORDS = {
    "en": {"the", "and", "of", "to", "in", "for", "with", "you", "our", "will", "is", "are", "we", "your", "be", "on", "as", "an"},
    "fr": {"le", "la", "les", "des", "et", "du", "pour", "avec", "vous", "nous", "une", "est", "au", "aux", "sur", "dans", "votre",
           "notre", "un", "par", "en"},
    "de": {"der", "die", "das", "und", "mit", "fur", "wir", "sie", "ist", "ein", "eine", "zu", "von", "im", "auf", "ihre", "unsere"},
    "es": {"el", "los", "las", "y", "con", "para", "una", "por", "del", "es", "su", "nuestro", "como"},
    "it": {"il", "di", "che", "per", "con", "una", "gli", "della", "nel", "sono", "il", "alla", "del"},
    "nl": {"de", "het", "een", "en", "van", "voor", "met", "wij", "jij", "je", "zijn", "op", "ons"},
    "pt": {"o", "os", "as", "e", "com", "para", "uma", "por", "do", "da", "na", "no", "voce"},
}
NAMES = {"en": "English", "fr": "French", "de": "German", "es": "Spanish", "it": "Italian", "nl": "Dutch", "pt": "Portuguese"}
MIN_HITS = 8      # fewer function words than this is too little text to tell
MIN_RATIO = 1.5   # the winner needs this many times the hits of the next language

# The employer asks for a language: it wins over the posting's own ("CV en anglais", "please apply in English").
_DOC = r"(?:cv|c\.v\.|resume|resumes|curriculum(?:\s+vitae)?|application|applications|candidature|candidatures|cover\s+letter|lettre\s+de\s+motivation|documents?)"
REQUESTED = {
    "en": (rf"\b{_DOC}\b[^.;\n]{{0,40}}\b(?:in|en)\s+(?:english|anglais)\b", rf"\b(?:english)\s+{_DOC}\b",
           r"\b(?:apply|write|submit)\w*\s+(?:only\s+)?in\s+english\b"),
    "fr": (rf"\b{_DOC}\b[^.;\n]{{0,40}}\b(?:in|en)\s+(?:french|francais)\b", rf"\b(?:french)\s+{_DOC}\b",
           r"\b(?:apply|write|submit)\w*\s+(?:only\s+)?in\s+french\b", r"\bredige\w*\s+en\s+francais\b"),
}
# Titles alone: the markers that say which language a title is in
TITLE_MARKERS = {"fr": r"\((?:h|f)\s*/\s*(?:f|h)\)|\b(?:ingenieur|technicien|technicienne|charge|chargee|geomaticien\w*|responsable|"
                       r"dessinateur|projeteur|stagiaire|cartographe|topographe|geometre)\b",
                 "de": r"\((?:m|w|d)\s*/\s*(?:m|w|d)(?:\s*/\s*(?:m|w|d))?\)|\b(?:mitarbeiter|sachbearbeiter|vermessung\w*|ingenieur\s*\(m)",
                 "en": r"\b(?:analyst|technician|specialist|engineer|officer|coordinator|developer|surveyor)\b"}


def requested_language(text: str) -> str | None:
    folded = fold(text or "")
    hits = [lang for lang, patterns in REQUESTED.items() if any(re.search(p, folded) for p in patterns)]
    return hits[0] if len(hits) == 1 else None  # both asked for ("in English or French") decides nothing


def detect(title: str, description: str) -> tuple[str | None, str]:
    """(language code, how it was decided). None when the text does not say clearly."""
    asked = requested_language(description)
    if asked:
        return asked, f"the posting asks for {NAMES[asked]}"
    words = re.findall(r"[a-z]+", fold(description or ""))
    counts = {lang: sum(1 for w in words if w in stop) for lang, stop in STOPWORDS.items()}
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    (best, n), (_, second) = ranked[0], ranked[1]
    if n >= MIN_HITS and n >= MIN_RATIO * max(second, 1):
        return best, f"the posting is written in {NAMES[best]} ({n} common {NAMES[best]} words against {second})"
    folded_title = fold(title or "")
    for lang in ("fr", "de", "en"):  # French and German markers are specific; English role nouns come last
        if re.search(TITLE_MARKERS[lang], folded_title):
            return lang, f"only the title could be read, and it is in {NAMES[lang]}"
    return None, "the language of the posting could not be determined"
