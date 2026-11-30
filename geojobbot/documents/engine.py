"""Deciding and producing the documents of one application, and keeping the masters safe.

Folder (APPLICATIONS_DIR, outside the repository):

  documents/master/      the owner's documents, copied once by `documents init`, read-only, with manifest.json
      CV_EN.html CV_FR.html cv.css        what the CVs are printed from
      CV_EN.pdf  CV_FR.pdf                the PDFs as the owner made them: what "original" sends
      Motivation_Letter_FR.html           the letter, its changeable parts marked as fields
      *.source.pdf                        the letter as the owner made it, for reference
  documents/generated/<date>_<company>_<position>/
      CV.pdf  Motivation_Letter.pdf  changes_report.json

Every run checks the masters against the hashes recorded at `init`: a master changed by hand is refused, not used.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import stat
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..utils.dates import to_iso
from ..utils.text import fold
from . import cv as CV
from . import language
from . import letter as L
from . import render

CV_FILES = {"en": ("CV_EN.html", "CV_EN.pdf"), "fr": ("CV_FR.html", "CV_FR.pdf")}
LETTER_FILES = {"fr": "Motivation_Letter_FR.html", "en": "Motivation_Letter_EN.html"}
CSS = "cv.css"
MIN_DESCRIPTION = 300  # less text than this gives nothing to tailor on

TAILORED, ORIGINAL, REVIEW = "tailored", "original", "review"

# What a posting may ask for that the master documents do not hold: the owner answers it, nothing is made up.
REQUESTS = {
    "salary expectations": r"\b(?:salary\s+(?:expectations?|requirements?)|expected\s+salary|pretentions?\s+salariales?|remuneration\s+souhaitee)\b",
    "references or recommendation letters": r"\b(?:(?:two|three|2|3)\s+(?:professional\s+)?references|references?\s+(?:from|of)\s+(?:previous|former)|"
                                            r"letters?\s+of\s+recommendation|lettres?\s+de\s+recommandation)\b",
    "transcripts or diploma copies": r"\b(?:transcripts?|releves?\s+de\s+notes|cop(?:y|ies)\s+of\s+(?:your\s+)?(?:diploma|degree)s?|"
                                     r"cop(?:y|ies|ie)s?\b[^.;\n]{0,40}\b(?:dipl\w+|degree\w*|attestation\w*|certificat\w*))\b",
    # "CV daté et signé (légalisé)": a document only the owner can sign
    "a signed or certified CV": r"\b(?:cv|curriculum(?:\s+vitae)?|resume)\b[^.;\n]{0,25}\b(?:signe|legalise|certifie|signed|notari[sz]ed|certified)\b",
    "a writing or work sample": r"\b(?:writing|work)\s+samples?\b|\bexemples?\s+de\s+(?:travaux|realisations)\b",
    "an application form or questionnaire": r"\b(?:application\s+form|questionnaire|formulaire\s+de\s+candidature)\b",
    "proof of a right to work or a permit": r"\b(?:proof|evidence)\s+of\s+(?:your\s+)?(?:right|eligibility)\s+to\s+work\b|\bcopie\s+(?:du|de\s+votre)\s+titre\s+de\s+sejour\b",
}


class MasterError(RuntimeError):
    """The masters are missing, incomplete or changed since `documents init`."""


@dataclass
class Job:
    title: str
    company: str = ""
    description: str = ""
    location: str = ""
    url: str = ""
    contact: str = ""
    language: str = ""  # forced by the owner; empty = decided from the posting
    code: str = ""


# ---------------------------------------------------------------------------------------------------- masters
def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def master_dir(root: Path) -> Path:
    return Path(root) / "documents" / "master"


def load_manifest(root: Path) -> dict:
    folder = master_dir(root)
    path = folder / "manifest.json"
    if not path.is_file():
        raise MasterError(f"no master documents in {folder}: run `python -m geojobbot documents init` first")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    changed = [name for name, digest in manifest["files"].items()
               if not (folder / name).is_file() or sha256(folder / name) != digest]
    if changed:
        raise MasterError(f"master documents changed or missing since init: {', '.join(sorted(changed))}. "
                          "If you changed them on purpose, run `documents init` again")
    return manifest


def _protect(path: Path) -> None:
    path.chmod(stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)


def init_masters(root: Path, sources: dict[str, Path], now: datetime, renderer=None) -> dict:
    """Copy the owner's documents into the master folder, check that each HTML prints the same words as the owner's PDF,
    and record their hashes. `sources` maps master names (CV_EN.html, CV_EN.pdf, cv.css, Motivation_Letter_FR.html,
    Motivation_Letter_FR.source.pdf...) to the files to copy. Refuses, and copies nothing, when a check fails."""
    renderer = renderer or Renderer()
    folder = master_dir(root)
    missing = [str(p) for p in sources.values() if not Path(p).is_file()]
    if missing:
        raise MasterError(f"source files not found: {missing}")
    checks = []
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for name, src in sources.items():
            shutil.copyfile(src, stage / name)
        for lang, (page, pdf) in CV_FILES.items():
            if (stage / page).is_file() and (stage / pdf).is_file():
                checks.append(renderer.same_words(stage / page, stage / pdf, f"{page} prints the words of {pdf}"))
        for lang, page in LETTER_FILES.items():
            if (stage / page).is_file():
                absent = L.missing_fields((stage / page).read_text(encoding="utf-8"))
                checks.append({"check": f"{page} marks every field", "ok": not absent, "detail": f"missing {absent}" if absent else ""})
                source = stage / page.replace(".html", ".source.pdf")
                if source.is_file():  # the letter is the last page of the owner's PDF (it may follow a CV)
                    template = (stage / page).read_text(encoding="utf-8")
                    edits = L.owner_edits(template)
                    written = stage / page.replace(".html", ".as_written.html")  # the corrections undone
                    written.write_text(L.as_written(template), encoding="utf-8")
                    label = f"{page} prints the words of the letter page of {source.name}"
                    checks.append(renderer.same_words(written, source, label + (", corrections undone" if edits else ""),
                                                      last_page=True))
                    checks += [{"check": f"owner's correction: \"{e['original']}\" becomes \"{e['corrected']}\"", "ok": True,
                                "detail": e["why"]} for e in edits]
        from .sender import EMAIL_FILES, SendError, parse_email_master  # local: the sender builds on this module
        for lang, name in EMAIL_FILES.items():
            if (stage / name).is_file():
                try:
                    parse_email_master((stage / name).read_text(encoding="utf-8"))
                    checks.append({"check": f"{name} has its subject, attachment names and position", "ok": True, "detail": ""})
                except SendError as exc:
                    checks.append({"check": f"{name} has its subject, attachment names and position", "ok": False, "detail": str(exc)})
        failed = [c for c in checks if c["ok"] is False]
        if failed:
            raise MasterError("the masters were not installed: " + "; ".join(f"{c['check']} ({c['detail']})" for c in failed))
        folder.mkdir(parents=True, exist_ok=True)
        for name in sources:
            target = folder / name
            if target.exists():
                target.chmod(stat.S_IWRITE | stat.S_IREAD)
            shutil.copyfile(stage / name, target)
            _protect(target)
    manifest = {"created": to_iso(now), "files": {name: sha256(folder / name) for name in sources},
                "sources": {name: str(Path(src).resolve()) for name, src in sources.items()}, "checks": checks}
    path = folder / "manifest.json"
    if path.exists():
        path.chmod(stat.S_IWRITE | stat.S_IREAD)
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    _protect(path)
    return manifest


# ---------------------------------------------------------------------------------------------------- rendering
class Renderer:
    """Prints HTML with Chrome and reads PDFs back. Tests replace it."""

    def print(self, html_text: str, css: Path | None, pdf_path: Path) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "page.html"
            page.write_text(html_text, encoding="utf-8")
            if css is not None:
                shutil.copyfile(css, Path(tmp) / css.name)
            render.print_pdf(page, pdf_path)

    def problems(self, pdf_path: Path, expected_pages: int | None) -> list[str]:
        return render.pdf_problems(pdf_path, expected_pages)

    def pages(self, pdf_path: Path) -> int:
        return render.page_count(pdf_path.read_bytes())

    def text(self, pdf_path: Path, page: int | None = None) -> str | None:
        return render.pdf_text(pdf_path, page)

    def same_words(self, page: Path, pdf: Path, label: str, last_page: bool = False) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            printed = Path(tmp) / "printed.pdf"
            css = page.parent / CSS
            self.print(page.read_text(encoding="utf-8"), css if css.is_file() else None, printed)
            a = self.text(printed)
            b = self.text(pdf, self.pages(pdf) if last_page else None)
        if a is None or b is None:
            return {"check": label, "ok": None, "detail": "skipped: no pdftotext to read PDFs with"}
        if last_page:  # the page number printed at the foot of a page of a longer document
            b = re.sub(r"\s\d{1,2}\s*$", " ", b.rstrip("\f\n "))
        diff = (render.words(a) - render.words(b)) + (render.words(b) - render.words(a))
        return {"check": label, "ok": not diff, "detail": "" if not diff else f"words differ: {sorted(diff)[:10]}"}


def _pdf_checks(renderer, pdf_path: Path, expected_pages: int, expected_text: str | None, language_code: str) -> list[dict]:
    problems = renderer.problems(pdf_path, expected_pages)
    checks = [{"check": "the PDF opens and has the master's number of pages", "ok": not problems, "detail": "; ".join(problems)}]
    text = renderer.text(pdf_path)
    if text is None or expected_text is None:
        checks.append({"check": "the PDF reads as the intended text", "ok": None, "detail": "skipped: no pdftotext installed"})
    else:
        diff = (render.words(text) - render.words(expected_text)) + (render.words(expected_text) - render.words(text))
        checks.append({"check": "the PDF reads as the intended text", "ok": bool(text.strip()) and not diff,
                       "detail": "" if not diff else f"words differ: {sorted(diff)[:10]}"})
        found, _ = language.detect("", text)
        checks.append({"check": "the document is in the selected language", "ok": found == language_code,
                       "detail": "" if found == language_code else f"reads as {found}"})
    return checks


def _passed(checks: list[dict]) -> bool:
    return all(c["ok"] is not False for c in checks)


# ---------------------------------------------------------------------------------------------------- decisions
def _slug(text: str, limit: int = 40) -> str:
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", ascii_text).strip("_")[:limit].strip("_") or "unnamed"


def output_dir(root: Path, job: Job, now: datetime) -> Path:
    base = Path(root) / "documents" / "generated" / f"{now:%Y-%m-%d}_{_slug(job.company or 'company')}_{_slug(job.title, 50)}"
    path, n = base, 2
    while path.exists():
        path, n = base.with_name(f"{base.name}-{n}"), n + 1
    return path


def requested_items(text: str) -> list[str]:
    folded = fold(text or "")
    return [name for name, pattern in REQUESTS.items() if re.search(pattern, folded)]


def _language(job: Job) -> tuple[str | None, str]:
    if job.language:
        return job.language.lower()[:2], "chosen by the owner"
    return language.detect(job.title, job.description)


def _cv(job: Job, lang: str | None, why_lang: str, folder: Path, out: Path, renderer, now) -> dict:
    report = {"document": "CV", "language": lang, "language_reason": why_lang}
    if lang is None:
        return {**report, "decision": REVIEW, "reason": why_lang + ": choose the CV's language by hand"}
    if lang not in CV_FILES or not (folder / CV_FILES[lang][0]).is_file():
        name = language.NAMES.get(lang, lang)
        return {**report, "decision": REVIEW,
                "reason": f"there is no {name} CV, and a CV is never translated automatically: the posting is in {name}"}
    page_name, pdf_name = CV_FILES[lang]
    master_pdf, target = folder / pdf_name, out / "CV.pdf"
    report["original_file"] = str(master_pdf)

    def original(reason: str, extra: dict | None = None) -> dict:
        shutil.copyfile(master_pdf, target)
        same = sha256(target) == sha256(master_pdf)
        return {**report, **(extra or {}), "decision": ORIGINAL, "reason": reason, "generated_file": str(target),
                "changes": [], "validation": [{"check": "the copy is byte for byte the master PDF", "ok": same, "detail": ""}]}

    if len((job.description or "").strip()) < MIN_DESCRIPTION:
        return original("the posting has too little text to tailor on; the master is sent as it is")
    master = (folder / page_name).read_text(encoding="utf-8")
    tailoring = CV.tailor(master, job.title, job.description)
    if not tailoring.changed:
        return original("the master's order already suits the posting; nothing to change")
    checks = CV.check(master, tailoring.html)
    if _passed(checks):
        renderer.print(tailoring.html, folder / CSS, target)
        # the reference is the owner's own PDF: same words, in any order (the CSS prints headings in capitals, so the
        # HTML's text is not what a reader of the PDF sees)
        reference = renderer.text(master_pdf)
        checks += _pdf_checks(renderer, target, renderer.pages(master_pdf), reference, lang)
    extra = {"terms_from_posting": tailoring.job_terms, "changes_discarded": tailoring.changes()}
    if not _passed(checks):
        failed = "; ".join(c["check"] for c in checks if c["ok"] is False)
        result = original(f"the tailored copy failed validation ({failed}) and was discarded", extra)
        result["validation"] = checks + result["validation"]
        return result
    return {**report, "decision": TAILORED, "generated_file": str(target),
            "reason": "the master's own items, reordered for this posting; no text added, removed or reworded",
            "terms_from_posting": tailoring.job_terms, "changes": tailoring.changes(), "validation": checks}


def _letter(job: Job, lang: str | None, why_lang: str, folder: Path, out: Path, renderer, now, cv_email: set) -> dict:
    report = {"document": "Motivation letter", "language": lang, "language_reason": why_lang}
    if lang is None:
        return {**report, "decision": REVIEW, "reason": why_lang + ": choose the letter's language by hand"}
    page = folder / LETTER_FILES.get(lang, f"Motivation_Letter_{lang.upper()}.html")
    if not page.is_file():
        name = language.NAMES.get(lang, lang)
        return {**report, "decision": REVIEW,
                "reason": f"there is no {name} motivation letter, and the letter is never translated automatically"}
    report["original_file"] = str(page)
    blockers = [what for what, value in (("the employer's name", job.company), ("the position's title", job.title)) if not value.strip()]
    if blockers:
        return {**report, "decision": REVIEW, "reason": f"{' and '.join(blockers)} unknown: the letter cannot be addressed"}
    template = page.read_text(encoding="utf-8")
    values = L.values_for(template, company=job.company, position=L.clean_position(job.title), now=now, contact=job.contact)
    copy = L.fill(template, values)
    checks = L.check(template, copy, values)
    target = out / "Motivation_Letter.pdf"
    if _passed(checks):
        renderer.print(copy, None, target)
        checks += _pdf_checks(renderer, target, 1, CV.visible_text(copy), lang)
    if not _passed(checks):
        target.unlink(missing_ok=True)
        failed = "; ".join(c["check"] for c in checks if c["ok"] is False)
        return {**report, "decision": REVIEW, "validation": checks,
                "reason": f"the letter failed validation ({failed}). The master cannot go out unchanged either: it is "
                          "addressed to a placeholder employer and dated when it was written"}
    master_values = L.fields(template)
    corrections = [{"change": "owner's correction in the master", "from": e["original"], "to": e["corrected"],
                    "source": e["why"] or "the owner"} for e in L.owner_edits(template)]
    warnings = []
    letter_email = set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", CV.visible_text(template)))
    if cv_email and letter_email and letter_email != cv_email:
        warnings.append(f"the letter gives {', '.join(sorted(letter_email))} and the CV {', '.join(sorted(cv_email))}: "
                        "the employer receives two different e-mail addresses")
    changes = [{"change": "field", "field": k, "from": master_values.get(k), "to": v,
                "source": {"place_date": "today's date; the place is the master's",
                           "company": "the job posting (employer name)",
                           "subject_position": "the job posting (title)", "body_position": "the job posting (title)",
                           "recipient": "the contact the owner gave"}.get(k, "the owner")}
               for k, v in values.items() if master_values.get(k) != v]
    return {**report, "decision": TAILORED, "generated_file": str(target), "changes": corrections + changes, "validation": checks,
            "reason": "the master letter with its addressee, date and position filled in; the body is unchanged",
            **({"warnings": warnings} if warnings else {})}


def prepare(root: Path, job: Job, now: datetime, renderer=None) -> dict:
    """Decide and produce the CV and the letter for one job. Returns the report, also written as changes_report.json."""
    renderer = renderer or Renderer()
    manifest = load_manifest(root)
    folder = master_dir(root)
    out = output_dir(root, job, now)
    out.mkdir(parents=True)
    lang, why = _language(job)
    cv_page = folder / CV_FILES.get(lang or "", ("", ""))[0] if lang in CV_FILES else None
    cv_email = set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", CV.visible_text(cv_page.read_text(encoding="utf-8")))) \
        if cv_page is not None and cv_page.is_file() else set()
    documents = [_cv(job, lang, why, folder, out, renderer, now), _letter(job, lang, why, folder, out, renderer, now, cv_email)]
    for d in documents:  # what was checked is what gets sent: the sender compares these before attaching
        if d.get("generated_file") and Path(d["generated_file"]).is_file():
            d["sha256"] = sha256(Path(d["generated_file"]))
    review = requested_items(job.description)
    status = "ready" if all(d["decision"] != REVIEW for d in documents) and not review else "review"
    report = {"created": to_iso(now), "status": status, "folder": str(out),
              "job": {"title": job.title, "company": job.company, "location": job.location, "url": job.url, "code": job.code},
              "masters_verified": {"manifest_created": manifest.get("created"), "files": sorted(manifest["files"])},
              "documents": documents,
              "posting_asks_for": [{"item": item, "note": "not in the master documents: answer it yourself"} for item in review]}
    (out / "changes_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def summary(report: dict) -> str:
    """A few lines for the terminal."""
    lines = [f"{report['status'].upper()} · {report['job']['title']} · {report['job']['company']}", f"  folder: {report['folder']}"]
    for doc in report["documents"]:
        lines.append(f"  {doc['document']}: {doc['decision']} ({doc.get('language') or '?'}) — {doc['reason']}")
        lines += [f"    · {c.get('item') or c.get('field') or c.get('change')}"
                  + (f" ({c['from_position']} → {c['to_position']})" if "from_position" in c else "")
                  + (f": {c['from']} → {c['to']}" if "to" in c else "") for c in doc.get("changes", [])[:12]]
        lines += [f"    ! {w}" for w in doc.get("warnings", [])]
        lines += [f"    ✗ {c['check']}: {c['detail']}" for c in doc.get("validation", []) if c["ok"] is False]
    lines += [f"  ! the posting asks for {r['item']}: not in your documents, answer it yourself" for r in report["posting_asks_for"]]
    return "\n".join(lines)
