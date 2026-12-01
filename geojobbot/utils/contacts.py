"""E-mail addresses to apply to: the one a posting gives, and the contact fields some sources carry."""
from __future__ import annotations

import re

ADDRESS_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# "noreply@", but also "noreply-jobs@" or "no.reply.careers@": a mailbox nobody reads
NOT_A_RECIPIENT_RE = re.compile(r"^(?:no-?reply|no\.reply|donotreply|do-not-reply|privacy|gdpr|rgpd|dpo|unsubscribe|abuse|"
                                r"postmaster|webmaster)(?:[.\-_+][\w.+-]*)?@", re.I)
# keys of a source's record under which an application contact sits: France Travail "contact" (courriel, coordonnees1..3),
# schema.org "applicationContact" (email), and similar
CONTACT_KEY_RE = re.compile(r"contact|courriel|e-?mail|mail|appl|postul|candidat", re.I)


# Cloudflare's e-mail protection shows "[email protected]" in place of an address and keeps the address in the markup,
# hex-encoded: data-cfemail="…", or a link to /cdn-cgi/l/email-protection#…  The first byte is a key XOR-ed into the others.
CF_ENCODED_RE = re.compile(r'data-cfemail="([0-9a-fA-F]{4,})"|/cdn-cgi/l/email-protection#([0-9a-fA-F]{4,})')
# "rh [at] societe [dot] fr", "jobs(at)firm.com", "rh arobase societe point fr": only the bracketed forms and the French
# word, never a bare " at " ("apply at careers.firm.com" is not an address)
_AT = r"\s*(?:[\[({<]\s*(?:at|@|arobase)\s*[\])}>]|\s+arobase\s+)\s*"
_DOT = r"(?:\.|\s*[\[({<]\s*(?:dot|point)\s*[\])}>]\s*|\s+point\s+)"
OBFUSCATED_RE = re.compile(rf"\b([\w.+-]+){_AT}((?:[\w-]+{_DOT})+[a-z]{{2,24}})\b", re.I)


def cloudflare_address(encoded: str) -> str | None:
    """The address behind a Cloudflare-protected one, or None when the code is not an address."""
    try:
        data = bytes.fromhex(encoded.strip())
        address = bytes(b ^ data[0] for b in data[1:]).decode("utf-8")
    except (ValueError, IndexError, UnicodeDecodeError):
        return None
    return address if ADDRESS_RE.fullmatch(address) else None


def reveal_protected(markup: str) -> str:
    """Raw HTML with each Cloudflare-protected address written out beside its code, for pages read as markup."""
    return CF_ENCODED_RE.sub(lambda m: f"{m.group(0)} {cloudflare_address(m.group(1) or m.group(2)) or ''} ", markup or "")


def reveal(text: str) -> str:
    """The text with addresses written out "rh [at] societe [dot] fr" read as rh@societe.fr, in place."""
    def one(m: re.Match) -> str:
        domain = re.sub(_DOT, ".", m.group(2), flags=re.I)
        return f"{m.group(1)}@{domain}"
    return OBFUSCATED_RE.sub(one, text or "")


def addresses(text: str) -> list[str]:
    """The addresses in a text, lower-cased, without a trailing full stop, in order, without repeats or no-replies."""
    found = [a.rstrip(".").lower() for a in ADDRESS_RE.findall(reveal(text))]
    return [a for a in dict.fromkeys(found) if not NOT_A_RECIPIENT_RE.search(a)]


def one_address(text: str) -> str | None:
    """The address a posting says to apply to (application_address): never guessed."""
    return application_address(text)


# An address counts as one to apply to only when the words before it say so ("send your CV to", "envoyez votre
# candidature à", "apply ... to"), and the sentence it sits in is not about something else. Found on the first 11
# automatic applications (2026-11-30): 6 went to accessibility, accommodation, "renseignement" or contact-officer
# addresses, which a posting gives as its only address as often as an application one.
APPLY_BEFORE_RE = re.compile(
    r"\b(?:apply|applying|send|sending|submit|forward|e-?mail|mail|stuur|envoy\w*|envoi\w*|adress\w*|transmet\w*|fai\w* parvenir|postul\w*|"
    r"candidat\w*)\b[^.!?\n]{0,80}\b(?:cv|cvs|c\.v\.|resumes?|r[ée]sum[ée]s?|curriculum|applications?|candidatures?|dossiers?|"
    r"lettres?|cover letters?|motivation)\b"
    r"|\b(?:cv|resumes?|r[ée]sum[ée]s?|applications?|candidatures?|bewerbung\w*)\b[^.!?\n]{0,30}\b(?:to|[àa]|at|naar|an|par courriel|by e-?mail)\b"
    r"|\b(?:pour postuler|to apply|how to apply|comment postuler|postulez|candidatez|apply (?:now|by|via|at|to))\b"
    r"|\b(?:apply|applications?|candidatures?|bewerbung\w*)\s*[:\-–]", re.I)
NOT_APPLYING_RE = re.compile(
    r"accommodat|accessib|disabilit|handicap|assistance|question|enquir|inquir|renseignement|informations? (?:g[ée]n[ée]rales|compl)|"
    r"contact officer|privacy|data protection|personal data|donn[ée]es personnelles|rgpd|gdpr|fraud|scam|phishing|"
    r"technical (?:issue|problem|support)|helpdesk|unsubscribe", re.I)
NOT_APPLYING_MAILBOX_RE = re.compile(r"accommodat|accessib|privacy|gdpr|rgpd|dpo|data-?protection|support|helpdesk|press|media", re.I)


def _sentence_before(text: str, at: int) -> str:
    """The words of the address's own sentence before it (a line break, or a full stop followed by a space, ends one)."""
    window = text[max(0, at - 220): at]
    cut = max(window.rfind("\n"), *(window.rfind(p + " ") for p in ".!?"))
    return window[cut + 1:]


def application_address(text: str) -> str | None:
    """The one address a posting says to apply to. Each address must follow words that say so, in its own sentence or
    just before it ("**POUR POSTULER** Envoyez votre candidature à x@y.fr"), its sentence must not be about questions,
    accessibility, accommodation or personal data, and its mailbox must not be one of those. Two that qualify: the owner
    chooses. None that qualifies: none, however many the posting gives."""
    text = reveal(text or "")
    found = []
    for match in ADDRESS_RE.finditer(text):
        address = match.group(0).rstrip(".").lower()
        if NOT_A_RECIPIENT_RE.search(address) or NOT_APPLYING_MAILBOX_RE.search(address.split("@")[0]):
            continue
        sentence = _sentence_before(text, match.start())
        before = text[max(0, match.start() - 220): match.start()]
        if NOT_APPLYING_RE.search(sentence) or not (APPLY_BEFORE_RE.search(sentence) or APPLY_BEFORE_RE.search(before[-120:])):
            continue
        found.append(address)
    found = list(dict.fromkeys(found))
    return found[0] if len(found) == 1 else None


# A recruitment mailbox: recrutement@, drh-recrutement@, ressources.humaines@, rh@, personnel@, jobs@, careers@... and
# not a person (c.dupont@), a direction or a general contact (contact@, accueil@, mairie@)
RECRUITMENT_STEM_RE = re.compile(r"recrut|recruit|career|carriere|candidat|ressources?humaines|talent|hiring|staffing", re.I)
RECRUITMENT_TOKENS = {"rh", "hr", "drh", "grh", "job", "jobs", "emploi", "emplois", "personnel", "apply", "cv"}


def recruitment_mailbox(address: str | None) -> bool:
    local = (address or "").lower().partition("@")[0]
    if not ADDRESS_RE.fullmatch(address or "") or NOT_A_RECIPIENT_RE.search(address or ""):
        return False
    return bool(RECRUITMENT_STEM_RE.search(re.sub(r"[.\-_+]", "", local)) or set(re.split(r"[.\-_+\d]+", local)) & RECRUITMENT_TOKENS)


def contact_address(obj, depth: int = 0) -> str | None:
    """The one address found under contact-like keys of a source's record (a dict, or a list of them)."""
    found: list[str] = []

    def walk(value, under_contact: bool, level: int) -> None:
        if level > 4:
            return
        if isinstance(value, dict):
            for key, sub in value.items():
                walk(sub, under_contact or bool(CONTACT_KEY_RE.search(str(key))), level + 1)
        elif isinstance(value, list):
            for sub in value:
                walk(sub, under_contact, level + 1)
        elif under_contact and isinstance(value, str):
            found.extend(addresses(value))

    walk(obj, depth > 0, 0)
    unique = list(dict.fromkeys(found))
    return unique[0] if len(unique) == 1 else None
