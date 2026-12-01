"""The recruitment address an employer publishes on its own website, for a High match whose posting gives none.

Only a site that is the employer's own is read: the one the posting or the source names (a careers page, schema.org
hiringOrganization.url). No domain is guessed from the employer's name: tried on real matches (2026-11-30) it found
nothing, cost the run's whole time budget, and "SURVEY" would have taken survey.com for the employer. Job boards, ATSs,
public services and government portals are never taken for the employer. Only a few pages are read (home, careers,
recruitment, contact, and the careers links of the home page), through the bot's own HTTP client, so robots.txt and the
delays per host hold. An address counts only when it belongs to that domain and its mailbox is a recruitment one
(careers@, jobs@, recrutement@, rh@...): never info@, never a person's name. Nothing is guessed: no address pattern is
tried, no mail server is asked.
"""
from __future__ import annotations

import re
import time
from urllib.parse import urljoin, urlparse

from ..utils.contacts import addresses, reveal_protected

# Hosts that are never the employer's own: job boards, ATSs, public services, social networks
NOT_EMPLOYER_HOSTS = re.compile(
    r"(?:^|\.)(?:linkedin|indeed|glassdoor|monster|adzuna|jooble|freehire|himalayas|remotive|remoteok|jobicy|arbeitnow|"
    r"geo-careers|georezo|keejob|tanitjobs|tunisietravail|emploi\.nat|francetravail|pole-emploi|europa|jobbank|guichetemplois|"
    r"usajobs|reliefweb|greenhouse|lever|ashbyhq|smartrecruiters|workable|recruitee|personio|myworkdayjobs|workday|"
    r"oraclecloud|taleo|successfactors|icims|bamboohr|teamtailor|jobvite|jazzhr|breezy|welcomekit|welcometothejungle|"
    r"hellowork|apec|cadremploi|stepstone|bayt|naukri|google|facebook|twitter|x|youtube|github|wikipedia|"
    # boards seen among the matches' links on 2026-11-30
    r"taleez|gogeomatics|jometer|shine|gisjobs|handicap-job|free-work|whatjobs|employmenthero|applicantpro|jobteaser|meteojob|"
    r"regionsjob|jobijoba|talent|careerbuilder|ziprecruiter|simplyhired|neuvoo|recruit|jobsora|jobrapido|optioncarriere|"
    r"careerjet|emploitic|rekrute|jobat|stepstone|totaljobs|reed|seek|workopolis|eluta|jobillico|ca\.indeed)\.[a-z.]+$|"
    r"(?:^|\.)(?:gov|gouv|gc|govt|admin)\.[a-z]{2}$", re.I)
SECOND_LEVEL = {"co.uk", "org.uk", "ac.uk", "com.au", "net.au", "com.tn", "co.za", "com.br", "co.nz", "com.sa", "co.in"}
# a mailbox for applications: one of these words in its name, split at dots, dashes, underscores and plus signs
RECRUITMENT_WORDS = {"career", "careers", "carriere", "carrieres", "job", "jobs", "recruit", "recruiting", "recruitment",
                     "recrutement", "recrutements", "rh", "hr", "talent", "talents", "emploi", "emplois", "candidature",
                     "candidatures", "apply", "hiring", "joinus", "jointheteam", "staffing", "resume", "resumes", "cv"}
PREFERENCE = ("recrut", "career", "carri", "job", "talent", "emploi", "candidat", "apply", "hiring", "rh", "hr")
PATHS = ("", "/careers", "/carrieres", "/recrutement", "/jobs", "/emplois", "/nous-rejoindre", "/join-us", "/contact", "/contact-us")
LINK_RE = re.compile(r"""href=["']([^"'#]+)["']""", re.I)
LINK_WORDS = re.compile(r"career|carri|recrut|emploi|jobs?\b|join|rejoindre|contact|work-with-us|travailler", re.I)
GUESS_TLDS = ("com", "fr", "tn", "ca", "eu", "net")
MAX_PAGES = 8
PAGE_TIMEOUT = 8.0
MAX_BYTES = 600_000


def registrable(host: str) -> str:
    """"careers.acme.co.uk" -> "acme.co.uk", "www.acme.fr" -> "acme.fr"."""
    labels = host.lower().strip(".").split(".")
    keep = 3 if ".".join(labels[-2:]) in SECOND_LEVEL else 2
    return ".".join(labels[-keep:])


def employer_domain(rec: dict) -> str | None:
    """The employer's own domain, from the links the sources gave, when one of them is not a job board's."""
    for url in (rec.get("company_url"), rec.get("url"), rec.get("apply_url")):
        host = (urlparse(url or "").hostname or "").lower()
        if host and "." in host and not NOT_EMPLOYER_HOSTS.search(host):
            return registrable(host)
    return None


def recruitment_address(text: str, domain: str) -> str | None:
    """The best recruitment mailbox of this domain that a page shows (mailto: links and plain text alike)."""
    label = domain.split(".")[0]
    found = []
    for address in addresses(text):
        local, _, host = address.partition("@")
        if not (host == domain or host.endswith("." + domain) or registrable(host).split(".")[0] == label):
            continue  # another organisation's address: a partner, a host, a recruiter
        words = set(re.split(r"[.\-_+]", local))
        if words & RECRUITMENT_WORDS:
            found.append(address)
    if not found:
        return None
    return sorted(found, key=lambda a: next((i for i, p in enumerate(PREFERENCE) if p in a.split("@")[0]), len(PREFERENCE)))[0]


def find(client, rec: dict, deadline: float, clock=time.monotonic) -> dict:
    """{"address", "page", "how"} when the employer publishes a recruitment address, else {"address": None, "reason"}."""
    site = employer_domain(rec)
    if not site:
        return {"address": None, "reason": "no employer website known"}
    base = f"https://{site}"
    queue, seen = [base + path for path in PATHS], set()
    while queue and len(seen) < MAX_PAGES:
        url = queue.pop(0)
        if url in seen:
            continue
        if clock() > deadline:
            return {"address": None, "reason": "out of time"}
        seen.add(url)
        try:
            text = client.get(url, timeout=PAGE_TIMEOUT, max_bytes=MAX_BYTES).text or ""
        except Exception:  # missing, refused, robots.txt, undecodable: no evidence either way
            continue
        if url == base:
            for href in LINK_RE.findall(text)[:400]:  # the home page's own careers and contact links come first
                link = urljoin(base + "/", href)
                if registrable(urlparse(link).hostname or "") == site and LINK_WORDS.search(href) and link not in seen:
                    queue.insert(0, link)
        address = recruitment_address(reveal_protected(text), site)
        if address:
            return {"address": address, "page": url, "how": "employer's site"}
    return {"address": None, "reason": "no recruitment address published on the employer's site"}
