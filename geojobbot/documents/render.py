"""HTML to PDF with the browser that printed the master CVs (headless Chrome), and the checks a PDF must pass."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

CHROME_PATHS = (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                "/usr/bin/google-chrome", "/usr/bin/chromium", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
PDFTOTEXT_PATHS = (r"C:\Program Files\Git\mingw64\bin\pdftotext.exe", "/usr/bin/pdftotext", "/opt/homebrew/bin/pdftotext")


class RenderError(RuntimeError):
    pass


def find_chrome() -> str:
    for candidate in (os.environ.get("CHROME_PATH"), shutil.which("chrome"), shutil.which("google-chrome"), *CHROME_PATHS):
        if candidate and Path(candidate).is_file():
            return candidate
    raise RenderError("no Chrome or Edge found: set CHROME_PATH to the browser that prints the CV")


def find_pdftotext() -> str | None:
    for candidate in (os.environ.get("PDFTOTEXT_PATH"), shutil.which("pdftotext"), *PDFTOTEXT_PATHS):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def print_pdf(html_path: Path, pdf_path: Path, chrome: str | None = None, timeout: int = 90) -> None:
    """The same command as the portfolio README's "Updating the CV": no header or footer, the page size from the CSS."""
    chrome = chrome or find_chrome()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as profile:  # a throwaway profile: never the owner's browser profile
        cmd = [chrome, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", f"--user-data-dir={profile}",
               f"--print-to-pdf={pdf_path.resolve()}", html_path.resolve().as_uri()]
        if os.environ.get("CI"):  # a CI runner's Chrome may lack the namespaces its sandbox needs; the page is our own
            cmd.insert(1, "--no-sandbox")
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=timeout)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            raise RenderError(f"printing {html_path.name} failed: {type(exc).__name__}") from exc
    if not pdf_path.is_file():
        raise RenderError(f"printing {html_path.name} produced no file")


def page_count(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page(?![s\w])", pdf))


def pdf_problems(pdf_path: Path, expected_pages: int | None = None) -> list[str]:
    """What is wrong with a PDF as a file: empty, truncated, or not the expected number of pages."""
    if not pdf_path.is_file():
        return ["the PDF was not written"]
    data = pdf_path.read_bytes()
    problems = []
    if not data.startswith(b"%PDF-"):
        problems.append("not a PDF file")
    if b"%%EOF" not in data[-2048:]:
        problems.append("the PDF is truncated (no end-of-file marker)")
    pages = page_count(data)
    if pages == 0:
        problems.append("the PDF has no page")
    elif expected_pages is not None and pages != expected_pages:
        problems.append(f"{pages} pages instead of {expected_pages}: the layout no longer fits")
    return problems


def pdf_text(pdf_path: Path, page: int | None = None) -> str | None:
    """The text a reader (or an ATS) gets from the PDF, or from one page of it; None when no pdftotext is installed."""
    tool = find_pdftotext()
    if tool is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "text.txt"
        pages = ["-f", str(page), "-l", str(page)] if page else []
        try:
            subprocess.run([tool, "-enc", "UTF-8", *pages, str(pdf_path), str(out)], check=True, capture_output=True, timeout=60)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
            return ""
        return out.read_text(encoding="utf-8", errors="replace")


def words(text: str) -> Counter:
    """Words as a reader sees them, in any order: line breaks and the ligatures some fonts use do not count."""
    text = (text or "").replace("\ufb01", "fi").replace("\ufb02", "fl").replace("\u2019", "'").replace("\xa0", " ")
    return Counter(re.findall(r"[^\W_]+(?:['’.][^\W_]+)*|[%+#~&]", text))
