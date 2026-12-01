"""Sending one prepared application by e-mail: in its own language, from the owner's address, never twice.

The e-mail is the master e-mail of the application's language (documents/master/Email_EN.txt or Email_FR.txt), with the
position filled in, and carries the CV and the letter of that same language as attachments. Settings come from the
environment or from `.smtp.env` in the applications folder (outside the repository; never committed):

  SMTP_FROM       the address applications are sent from, and the only one the documents may show
  SMTP_USER       the account to log in with (for Gmail: the same address)
  SMTP_PASSWORD   for Gmail an app password (Google Account > Security > App passwords), not the account password
  SMTP_HOST, SMTP_PORT   default smtp.gmail.com, 587 (STARTTLS)
  SMTP_NAME       the sender's display name

Nothing is sent when the application is not "ready", when a document is missing, of another language, or changed since it
was generated, when the letter names the position otherwise than today's rule does, when a document gives another address
than SMTP_FROM, or when this address already received it.
"""
from __future__ import annotations

import json
import os
import re
import smtplib
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

from ..utils.dates import to_iso
from . import cv as CV
from . import engine as E
from .letter import clean_position, position_fields

SETTINGS_FILE = ".smtp.env"
EMAIL_FILES = {"fr": "Email_FR.txt", "en": "Email_EN.txt"}
HEADERS = ("Subject", "CV-File", "Letter-File")
ADDRESS_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
NOT_A_RECIPIENT_RE = re.compile(r"^(?:no-?reply|donotreply|do-not-reply|privacy|gdpr|rgpd|dpo|unsubscribe)@", re.I)


class SendError(RuntimeError):
    pass


def load_settings(root: Path) -> dict:
    """The environment wins over the file; both are optional, but a send needs FROM, USER and PASSWORD."""
    values = {"SMTP_HOST": "smtp.gmail.com", "SMTP_PORT": "587", "SMTP_NAME": ""}
    path = Path(root) / SETTINGS_FILE
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#"):
                values[key.strip()] = value.strip().strip('"').strip("'")
    for key in ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "SMTP_NAME"):
        if os.environ.get(key):
            values[key] = os.environ[key]
    return values


def parse_email_master(text: str) -> tuple[dict[str, str], str]:
    head, _, body = text.replace("\r\n", "\n").partition("\n\n")
    headers = {}
    for line in head.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            headers[key.strip()] = value.strip()
    missing = [h for h in HEADERS if not headers.get(h)]
    if missing or "{position}" not in body + headers.get("Subject", ""):
        raise SendError(f"the e-mail master lacks {missing or ['{position}']}")
    return headers, body.strip() + "\n"


def recipient_from_posting(text: str) -> str | None:
    """The address a posting says to apply to, when it gives exactly one: never guessed, never a no-reply."""
    from ..utils.contacts import one_address
    return one_address(text)


def _addresses(text: str) -> set[str]:
    return {a.lower() for a in ADDRESS_RE.findall(text or "")}


PREPARE_AGAIN = "prepare the application again"


def stale_position(report: dict) -> str | None:
    """How the prepared letter names the position, when today's rule names it otherwise (a letter prepared before the rule
    changed, as on 2026-12-01: the masculine only, never "Coordonnateur(-rice)"); None when the letter is today's."""
    letter = next((d for d in report.get("documents") or [] if d.get("document") == "Motivation letter"), {})
    want = position_fields(clean_position((report.get("job") or {}).get("title") or ""), letter.get("language") or "fr")
    return next((c.get("to") for c in letter.get("changes") or []
                 if c.get("change") == "field" and c.get("field") in want and c.get("to") != want[c["field"]]), None)


def compose(root: Path, folder: Path, to: str, *, test: bool = False) -> tuple[EmailMessage, dict]:
    """The message for one prepared application, after every check. Raises SendError with the reason."""
    settings = load_settings(root)
    sender = (settings.get("SMTP_FROM") or "").lower()
    if not ADDRESS_RE.fullmatch(sender):
        raise SendError(f"no sender address: set SMTP_FROM in {Path(root) / SETTINGS_FILE}")
    recipients = [a.strip() for a in re.split(r"[,;\s]+", to or "") if a.strip()]
    bad = [a for a in recipients if not ADDRESS_RE.fullmatch(a)]
    if not recipients or bad:
        raise SendError(f"not an e-mail address: {', '.join(bad) or repr(to)}")
    to = ", ".join(recipients)
    report_path = Path(folder) / "changes_report.json"
    if not report_path.is_file():
        raise SendError(f"no prepared application in {folder}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report.get("status") != "ready":
        raise SendError("the application needs review first: " + "; ".join(
            [f"{d['document']}: {d['reason']}" for d in report["documents"] if d["decision"] == E.REVIEW]
            + [f"the posting asks for {r['item']}" for r in report.get("posting_asks_for", [])]))
    docs = {d["document"]: d for d in report["documents"]}
    old = stale_position(report)
    if old:
        raise SendError(f"the letter names the position \"{old}\", today \"{clean_position(report['job']['title'])}\": {PREPARE_AGAIN}")
    langs = {d.get("language") for d in docs.values()}
    if len(langs) != 1 or None in langs:
        raise SendError(f"the CV and the letter are not in one language: {sorted(map(str, langs))}")
    lang = langs.pop()
    manifest = E.load_manifest(root)  # the masters are still the ones installed
    master = E.master_dir(root)
    email_file = master / EMAIL_FILES.get(lang, "")
    if lang not in EMAIL_FILES or email_file.name not in manifest["files"]:
        raise SendError(f"no {lang} e-mail master installed (documents init --email-{lang})")
    headers, body = parse_email_master(email_file.read_text(encoding="utf-8"))
    attachments = []
    for name, header in (("CV", "CV-File"), ("Motivation letter", "Letter-File")):
        doc = docs[name]
        # by its name, in this folder: the folder may have moved since (the bucket, another runner) with its report
        path = Path(folder) / Path(doc.get("generated_file") or "missing").name
        if not path.is_file():
            raise SendError(f"the {name} was not generated")
        if doc.get("sha256") and E.sha256(path) != doc["sha256"]:
            raise SendError(f"the {name} changed after it was generated: prepare the application again")
        attachments.append((headers[header], path.read_bytes()))
    # one address everywhere: the documents' own, the e-mail's and the sender's must be the same
    shown = set()
    for name in (E.CV_FILES[lang][0], E.LETTER_FILES[lang]):
        shown |= _addresses(CV.visible_text((master / name).read_text(encoding="utf-8")))
    shown |= _addresses(body)
    if shown - {sender}:
        raise SendError(f"the documents give {', '.join(sorted(shown - {sender}))}, not the sender address {sender}")
    if not test:
        wanted = {a.lower() for a in recipients}
        for entry in sent_log(folder):
            done = {a.strip().lower() for a in str(entry.get("to") or "").split(",")}
            if not entry.get("test") and wanted & done:
                raise SendError(f"already sent to {', '.join(sorted(wanted & done))} on {entry['at']}")
    position = clean_position(report["job"]["title"])
    subject = headers["Subject"].format(position=position)
    msg = EmailMessage()
    msg["Subject"] = ("[TEST] " if test else "") + subject
    msg["From"] = formataddr((settings.get("SMTP_NAME") or "", sender))
    msg["To"] = to
    msg["Reply-To"] = sender
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[1])
    msg.set_content(body.format(position=position))
    for filename, data in attachments:
        msg.add_attachment(data, maintype="application", subtype="pdf", filename=filename)
    return msg, {"to": to, "from": sender, "subject": msg["Subject"], "language": lang,
                 "attachments": [f for f, _ in attachments], "test": test, "message_id": msg["Message-ID"]}


def sent_log(folder: Path) -> list[dict]:
    path = Path(folder) / "sent.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def send(root: Path, folder: Path, to: str, now, *, test: bool = False, dry_run: bool = False, smtp=smtplib.SMTP) -> dict:
    """Compose, check and send; the send is recorded in the application's sent.json. dry_run checks and composes only."""
    msg, info = compose(root, folder, to, test=test)
    if dry_run:
        return {**info, "sent": False, "preview": msg.get_content() if not msg.is_multipart() else msg.get_body(("plain",)).get_content()}
    settings = load_settings(root)
    if not settings.get("SMTP_USER") or not settings.get("SMTP_PASSWORD"):
        raise SendError(f"no mail account: set SMTP_USER and SMTP_PASSWORD (a Gmail app password) in {Path(root) / SETTINGS_FILE}")
    try:
        with smtp(settings["SMTP_HOST"], int(settings["SMTP_PORT"]), timeout=30) as server:
            server.starttls()
            server.login(settings["SMTP_USER"], settings["SMTP_PASSWORD"])
            refused = server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:  # never print the exception: it can carry the login exchange
        raise SendError(f"the mail server refused or could not be reached: {type(exc).__name__}") from None
    if refused:
        raise SendError(f"the mail server refused {', '.join(refused)}")
    entry = {**info, "at": to_iso(now), "sent": True}
    log = sent_log(folder) + [entry]
    (Path(folder) / "sent.json").write_text(json.dumps(log, indent=2, ensure_ascii=False), encoding="utf-8")
    return entry
