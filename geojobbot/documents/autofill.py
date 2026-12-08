"""The profile the browser extension (extension/) fills application forms from: the masters, read as data.

  python -m geojobbot autofill export     writes <applications>/autofill/profile.json

Everything in the profile is text of a master CV or letter (documents/master/, checked against its manifest first), in
both languages, plus the two CV PDFs so the extension can attach the one in the form's language. Nothing is retyped and
nothing is inferred beyond three readings of what the CV writes: the name is split at its last space, the phone's first
group ("+216") is its country code, and month names become numbers.

What forms ask and the CVs do not say (a street address, a nationality, a salary, a notice period, the answers to an
employer's own questions) comes from <applications>/autofill/answers.toml, which only the owner fills in. An empty answer
keeps the field empty on the form: the extension never guesses one.

The profile holds personal data: it is written beside the masters, outside the repository, and imported into the
extension by hand (its options page). The extension's code carries none of it.
"""
from __future__ import annotations

import base64
import json
import re
import tomllib
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

from ..utils.dates import to_iso
from ..utils.text import clean_whitespace, fold
from . import engine as E
from . import letter as L
from .sender import EMAIL_FILES, parse_email_master

PROFILE_VERSION = 1
FOLDER = "autofill"
PROFILE_FILE = "profile.json"
ANSWERS_FILE = "answers.toml"
SEPARATOR_RE = re.compile(r"\s+[·•|]\s+")
MONTHS = {**{m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)},
          **{m: i for i, m in enumerate(("janv", "fevr", "mars", "avr", "mai", "juin", "juil", "aout", "sept", "oct", "nov", "dec"), 1)},
          "fev": 2, "avril": 4, "juillet": 7, "sep": 9}
PRESENT_RE = re.compile(r"present|aujourd|current|actuel|ce jour|now", re.I)
ANSWERS_TEMPLATE = '''# Facts application forms ask for that the CVs do not state. Only you fill this in; an empty value keeps that field
# empty on the form (the extension never guesses). After a change: python -m geojobbot autofill export, then import the
# new profile.json in the extension's options.

[personal]
first_name = ""        # only when the CV's name does not split into first and last at its last space
last_name = ""
address_line = ""
city = ""
postal_code = ""
region = ""
nationality = ""
date_of_birth = ""     # YYYY-MM-DD
gender = ""
github = ""

[job]
years_of_experience = ""
salary_expectation = ""
notice_period = ""
available_from = ""
work_authorization = ""   # what you answer to "are you authorised to work in ...": written as you want it sent

# Your answer to a question that comes back on forms. `match` is a regular expression tried on the field's label
# (case-insensitive); the first one that matches gives the answer. Repeat the block for each question.
# [[question]]
# match = "permis de conduire|driving licen[cs]e"
# answer = "Oui, permis B"
'''


class ProfileError(RuntimeError):
    pass


def _text(node) -> str:
    return clean_whitespace(node.get_text(" ")) if node is not None else ""


def _parts(text: str) -> list[str]:
    return [p.strip() for p in SEPARATOR_RE.split(text or "") if p.strip()]


def month_year(text: str) -> dict | None:
    """{"year": 2026, "month": 7} from "Jul 2026" or "juil. 2026"; {"year": 2020} from "2020"; None from "Present"."""
    year = re.search(r"(19|20)\d\d", text or "")
    if not year:
        return None
    word = fold(re.sub(r"[^A-Za-zÀ-ÿ]", "", (text or "").split(year.group(0))[0]))
    month = next((n for name, n in sorted(MONTHS.items(), key=lambda kv: -len(kv[0])) if word.startswith(name)), None)
    return {"year": int(year.group(0)), **({"month": month} if month else {})}


def period(text: str) -> dict:
    """"Dec 2023 – Jul 2026" as start and end; "… – Present" has no end and is current."""
    pieces = re.split(r"\s[–—-]\s", text or "", maxsplit=1)
    start, end = pieces[0].strip(), pieces[1].strip() if len(pieces) > 1 else ""
    current = bool(PRESENT_RE.search(end))
    return {"text": text, "start": month_year(start), "end": None if current else month_year(end), "current": current}


def _bullets(node) -> list[str]:
    return [_text(li) for li in node.find_all("li")] if node is not None else []


def _roles(section) -> list[dict]:
    """One entry per position held. A section is either one position ("<b>Title</b> · Employer", its place in the line
    below or after the employer) or an employer with several ("<b>Employer</b> · Place", then one head per position)."""
    head = section.select_one(".role-head")
    bold = _text(head.select_one(".what b")) if head else ""
    rest = _parts(_text(head.select_one(".what")).replace(bold, "", 1).lstrip(" ·")) if head else []
    when = _text(head.select_one(".when")) if head else ""
    sub = _parts(_text(section.select_one("p.sub")))
    positions = section.select(".pos-head")
    if positions:
        out = []
        for pos in positions:
            bullets = pos.find_next_sibling("ul")
            out.append({"title": _text(pos.select_one(".pos")), "company": bold, "location": ", ".join(rest),
                        **period(_text(pos.select_one(".when"))), "highlights": _bullets(bullets)})
        return out
    company = rest[0] if rest else ""
    location = ", ".join(rest[1:]) or (sub[-1] if sub else "")
    return [{"title": bold, "company": company, "location": location, **period(when),
             **({"company_note": " · ".join(sub[:-1])} if len(sub) > 1 else {}), "highlights": _bullets(section.find("ul"))}]


def read_cv(markup: str) -> dict:
    """A master CV as data. Raises ProfileError when a part every form needs is not where the masters put it."""
    soup = BeautifulSoup(markup, "html.parser")
    name = _text(soup.find("h1"))
    contact = soup.select_one("p.contact")
    if not name or contact is None:
        raise ProfileError("the CV has no <h1> name or no <p class=\"contact\"> line")
    links = [a.get("href", "") for a in contact.find_all("a")]
    written = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", _text(contact))
    email = next((h[7:].split("?")[0] for h in links if h.lower().startswith("mailto:")), written.group(0) if written else "")
    web = [h for h in links if h.lower().startswith("http")]
    linkedin = next((h for h in web if "linkedin.com" in h.lower()), "")
    github = next((h for h in web if "github.com" in h.lower()), "")
    website = next((h for h in web if h not in (linkedin, github)), "")
    parts = _parts(_text(contact))
    phone = next((p for p in parts if re.fullmatch(r"\+?[\d\s().-]{7,}", p)), "")
    country = next((p for p in parts if p != phone and "@" not in p and "." not in p), "")
    groups = phone.split()
    experience, education, languages, skills = [], [], [], []
    for heading in soup.find_all("h2"):
        block = []
        for node in heading.find_next_siblings():
            if node.name == "h2":
                break
            block.append(node)
        sections = [n for n in block if n.name == "section" and "role" in (n.get("class") or [])]
        langs = next((n for n in block if n.name == "p" and "langs" in (n.get("class") or [])), None)
        if langs is not None:  # the education heading is the one that carries the languages line
            for section in sections:
                head, sub = section.select_one(".role-head"), _parts(_text(section.select_one("p.sub")))
                education.append({"degree": _text(head.select_one(".what")), "school": sub[0] if sub else "",
                                  "location": ", ".join(sub[1:]), **period(_text(head.select_one(".when")))})
            listed = _text(langs).split(":", 1)[-1]
            for item in _parts(listed):
                match = re.fullmatch(r"(.+?)\s*\((.+)\)", item)
                languages.append({"name": (match.group(1) if match else item).strip(), "level": match.group(2).strip() if match else ""})
        else:
            for section in sections:
                experience.extend(_roles(section))
        for row in (n for n in block if n.name == "p" and "skill" in (n.get("class") or [])):
            label = _text(row.find("b")).rstrip(" :")
            skills.append({"group": label, "text": _text(row).split(":", 1)[-1].strip()})
    if not email or not experience:
        raise ProfileError("the CV gives no e-mail address or no professional experience where the masters put them")
    return {"full_name": name, "email": email, "phone": phone,
            "phone_country_code": groups[0] if len(groups) > 1 and groups[0].startswith("+") else "",
            "phone_national": "".join(groups[1:]) if len(groups) > 1 and groups[0].startswith("+") else re.sub(r"\D", "", phone),
            "country": country, "website": website, "linkedin": linkedin, "github": github,
            "headline": _text(soup.select_one("p.headline")), "summary": _text(soup.select_one("p.summary")),
            "experience": experience, "education": education, "languages": languages, "skills": skills}


def read_letter(template: str) -> dict:
    """The master letter as a text with its fields as {tokens}: what a "cover letter" text box receives, once the
    extension has put the employer and the position in. The header block (sender, addressee, date) is not part of it."""
    tokens = L.FIELD_RE.sub(lambda m: "{" + m.group(2) + "}", L.OWNER_EDIT_RE.sub(lambda m: m.group(3), template))
    soup = BeautifulSoup(tokens, "html.parser")
    every = [p for p in soup.find_all("p") if _text(p)]
    subject = soup.select_one("p.subject") or next((p for p in every if "{subject_position}" in _text(p)), None)
    signature = soup.select_one("p.signature")
    body = soup.select_one("div.body")
    if body is not None:
        paragraphs = [_text(p) for p in body.find_all("p") if _text(p)]
    else:  # a letter without the masters' <div class="body">: what follows its subject line is the letter
        after = every[every.index(subject) + 1:] if subject in every else [p for p in every if "{body_position}" in _text(p)]
        paragraphs = [_text(p) for p in after if p is not signature]
    if not any("{body_position}" in p for p in paragraphs):
        raise ProfileError("the letter's text does not name the position (no body_position field after its subject line)")
    return {"language": L.language_of(template), "subject": _text(subject), "paragraphs": paragraphs,
            "signature": _text(signature), "fields": L.fields(template)}


def load_answers(root: Path) -> dict:
    """The owner's answers; the template is written the first time, and never over a file that exists."""
    path = Path(root) / FOLDER / ANSWERS_FILE
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(ANSWERS_TEMPLATE, encoding="utf-8")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    given = lambda table: {k: str(v).strip() for k, v in (data.get(table) or {}).items() if str(v).strip()}  # noqa: E731
    questions = []
    for q in data.get("question") or []:
        match, answer = str(q.get("match") or "").strip(), str(q.get("answer") or "").strip()
        if match and answer:
            try:
                re.compile(match)
            except re.error as exc:
                raise ProfileError(f"{path}: the question pattern {match!r} is not a regular expression ({exc})") from None
            questions.append({"match": match, "answer": answer})
    return {"personal": given("personal"), "job": given("job"), "questions": questions}


def build(root: Path, now: datetime) -> dict:
    """The whole profile, from masters that are still the ones installed (their manifest is checked first)."""
    root = Path(root)
    manifest = E.load_manifest(root)
    master = E.master_dir(root)
    answers = load_answers(root)
    languages, files, identity = {}, {}, None
    for lang, (page, pdf) in E.CV_FILES.items():
        if page not in manifest["files"]:
            continue
        cv = read_cv((master / page).read_text(encoding="utf-8"))
        letter_page, email_page = E.LETTER_FILES.get(lang), EMAIL_FILES.get(lang)
        letter = read_letter((master / letter_page).read_text(encoding="utf-8")) if letter_page in manifest["files"] else None
        name = f"CV_{lang.upper()}.pdf"
        if email_page in manifest["files"]:  # the name the owner's applications already carry
            name = parse_email_master((master / email_page).read_text(encoding="utf-8"))[0]["CV-File"]
        files[f"cv_{lang}"] = {"name": name, "type": "application/pdf", "sha256": manifest["files"][pdf],
                               "base64": base64.b64encode((master / pdf).read_bytes()).decode("ascii")}
        person = {k: cv.pop(k) for k in ("full_name", "email", "phone", "phone_country_code", "phone_national", "website",
                                         "linkedin", "github")}
        if identity is not None and person != identity:
            differ = sorted(k for k in person if person[k] != identity[k])
            raise ProfileError(f"the CVs disagree on {', '.join(differ)}: one person, one set of contact details")
        identity = person
        languages[lang] = {**cv, "letter": letter}
    if identity is None:
        raise ProfileError("no master CV is installed (documents init)")
    first, _, last = identity["full_name"].rpartition(" ")
    personal = answers["personal"]
    identity = {**identity, "first_name": personal.pop("first_name", "") or first or last,
                "last_name": personal.pop("last_name", "") or (last if first else ""),
                "github": personal.pop("github", "") or identity["github"]}
    return {"version": PROFILE_VERSION, "generated_at": to_iso(now), "masters_installed_at": manifest.get("created"),
            "identity": identity, "languages": languages, "files": files, "personal": personal, "job": answers["job"],
            "questions": answers["questions"]}


def export(root: Path, now: datetime) -> tuple[Path, dict]:
    profile = build(root, now)
    path = Path(root) / FOLDER / PROFILE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")
    return path, profile


def summary(profile: dict, root: Path) -> str:
    """What the profile holds and what it leaves empty, for the terminal: no value longer than a line."""
    identity = profile["identity"]
    lines = [f"{identity['first_name']} {identity['last_name']} · {identity['email']} · {identity['phone']}"]
    for lang, data in profile["languages"].items():
        lines.append(f"  {lang}: {len(data['experience'])} positions, {len(data['education'])} diploma(s), "
                     f"{len(data['languages'])} languages, letter {'yes' if data['letter'] else 'no'}, "
                     f"CV file {profile['files'][f'cv_{lang}']['name']}")
    known = {**profile["personal"], **profile["job"]}
    blank = [k for k in ("address_line", "city", "postal_code", "nationality", "date_of_birth", "years_of_experience",
                         "salary_expectation", "notice_period", "available_from", "work_authorization") if not known.get(k)]
    lines.append(f"  your answers: {len(known)} given, {len(profile['questions'])} recurring question(s)")
    if blank:
        lines.append(f"  left empty on forms until you fill them in {Path(root) / FOLDER / ANSWERS_FILE}: {', '.join(blank)}")
    return "\n".join(lines)
