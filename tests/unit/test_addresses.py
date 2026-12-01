"""Addresses to apply to for jobs whose posting text gives none: the contact fields sources carry, the full posting before
it is cut, and the recruitment address an employer publishes on its own site (geojobbot/documents/careers.py)."""
import json
from datetime import datetime, timezone

import pytest

from geojobbot.core.fusion import fuse
from geojobbot.documents import autosend as AS
from geojobbot.documents import careers as C
from geojobbot.models import RawJob
from geojobbot.scrapers.generic import extract_jobs
from geojobbot.scrapers.official import FranceTravailBackend
from geojobbot.utils.contacts import contact_address, one_address
from geojobbot.utils.http import FetchError

NOW = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------------ contact fields
def test_a_contact_field_gives_the_address_and_other_fields_do_not():
    assert contact_address({"nom": "SARL Geo", "coordonnees1": "Courriel : RH@geo-tunis.tn"}, depth=1) == "rh@geo-tunis.tn"
    assert contact_address({"courriel": "jobs@acme.fr", "urlPostulation": "https://acme.fr/apply"}, depth=1) == "jobs@acme.fr"
    assert contact_address({"@type": "ContactPoint", "email": "talent@acme.com"}, depth=1) == "talent@acme.com"
    assert contact_address({"description": "write to boss@acme.com", "title": "GIS"}) is None  # not a contact field
    assert contact_address({"contact": {"a": "x@acme.com", "b": "y@acme.com"}}) is None       # two: the owner chooses
    assert contact_address({"contact": {"email": "noreply@acme.com"}}) is None
    assert one_address("Envoyez votre CV à recrutement@bureau.tn.") == "recrutement@bureau.tn"


def test_france_travail_keeps_the_contact_address():
    item = {"id": "123ABC", "intitule": "Géomaticien", "entreprise": {"nom": "Bureau Geo"}, "description": "SIG et cartographie",
            "lieuTravail": {"libelle": "75 - PARIS"}, "dateCreation": "2026-11-29T10:00:00Z",
            "contact": {"nom": "Mme X", "coordonnees1": "Envoyer CV à rh@bureaugeo.fr", "urlPostulation": "https://x.example"}}
    raw = FranceTravailBackend.to_raw(item)
    assert raw.apply_email == "rh@bureaugeo.fr"
    assert FranceTravailBackend.to_raw({**item, "contact": {"nom": "Mme X"}}).apply_email is None


def test_a_web_page_gives_its_application_contact_and_the_employers_site():
    posting = {"@context": "https://schema.org", "@type": "JobPosting", "title": "GIS Analyst", "description": "Maps and data.",
               "hiringOrganization": {"@type": "Organization", "name": "Acme Mapping", "url": "https://www.acmemapping.com"},
               "applicationContact": {"@type": "ContactPoint", "email": "careers@acmemapping.com"}}
    html = f'<html><script type="application/ld+json">{json.dumps(posting)}</script></html>'
    job = extract_jobs(html, "https://jobs.example/gis-analyst").jobs[0]
    assert job.apply_email == "careers@acmemapping.com" and job.company_url == "https://www.acmemapping.com"


def raw(**kw):
    base = dict(source_type="feed", source_name="feed", source_url="https://f.example", title="GIS Analyst",
                company="Acme", url="https://f.example/1", description="Maintain the geodatabase. " * 20, location_raw="Lyon, France")
    return RawJob(**{**base, **kw})


def test_the_address_at_the_end_of_a_long_posting_is_kept_before_the_text_is_cut():
    long_text = "Maintain the geodatabase and produce maps. " * 200 + "Send your CV to jobs@acme.example."  # past 6,000 characters
    assert len(long_text) > 6000
    fused = fuse([raw(description=long_text)], {}, NOW)[0]
    assert fused.apply_email == "jobs@acme.example" and fused.apply_email_source == "the posting"


def test_a_sources_contact_field_wins_over_the_text():
    fused = fuse([raw(description="Questions: info@acme.example. " * 15, apply_email="rh@acme.example", source_name="francetravail")], {}, NOW)[0]
    assert fused.apply_email == "rh@acme.example" and fused.apply_email_source == "the contact francetravail gives"


# ------------------------------------------------------------------------------------------------ Emploi territorial
# Shapes as served on 2026-12-01 (employers and addresses made up): an RSS item that summarises the offer and names the
# employer's contact in <author>, and an offer page without JSON-LD or <h1>.
ET_ITEM = """<item><guid isPermaLink="false">https://www.emploi-territorial.fr/:O0{n}</guid><title>{title}</title>
<link>https://www.emploi-territorial.fr/offre/o0{n}-x?mtm_campaign=rss</link>
<description>&lt;div class="employeur"&gt;&lt;strong&gt;Employeur : &lt;/strong&gt; COMMUNE DE TESTVILLE&lt;/div&gt;{pad}</description>
<pubDate>Tue, 01 Dec 2026 00:00:00 +0000</pubDate><author>{author}</author>
<category domain="emploi-territorial:secteurgeo">Testville</category>
<category domain="emploi-territorial:collectivite">COMMUNE DE TESTVILLE</category></item>"""
ET_PAGE = """<html><body><main><h2>Géomaticien / Géomaticienne</h2><h3>Synthèse de l'offre</h3>
<div class="offre-item row"><div class="offre-item-label">Employeur</div><div class="offre-item-value"><a>COMMUNE DE TESTVILLE</a></div></div>
<div class="offre-item row"><div class="offre-item-label">Lieu de travail</div><div class="offre-item-value">- 1 place de la Mairie, Testville (Nord (59))</div></div>
<div class="offre-item row"><div class="offre-item-label">Descriptif de l'emploi</div></div><div>{body}</div>
<div class="offre-item row"><div class="offre-item-label">Contact et modalités de candidature</div></div><div>{contact}</div>
</main></body></html>"""


def emploi_territorial_feed():
    from geojobbot.config import Settings, load_sources
    return {f["name"]: f for f in load_sources(Settings().sources_file)["rss_feeds"]}["emploi-territorial"]


def test_the_emploi_territorial_feed_gives_the_employer_the_town_and_its_recruitment_mailbox():
    from geojobbot.scrapers.feeds import RssFeedBackend
    pad = " Lieu de travail : Testville." * 40  # a summary of 800+ characters: long, yet without the application
    items = [ET_ITEM.format(n=1, title="Géomaticien (H/F)", author="recrutement@testville.fr (COMMUNE DE TESTVILLE)", pad=pad),
             ET_ITEM.format(n=2, title="Chargé SIG", author="j.dupont@testville.fr (COMMUNE DE TESTVILLE)", pad=pad),
             ET_ITEM.format(n=3, title="Topographe", author="contact@emploi-territorial.fr (COMMUNE DE TESTVILLE)", pad=pad)]
    body = f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>{"".join(items)}</channel></rss>'.encode()
    first, person, board = RssFeedBackend.parse(body, emploi_territorial_feed())
    assert first.company == "COMMUNE DE TESTVILLE" and first.location_raw == "Testville, France"
    assert first.url == "https://www.emploi-territorial.fr/offre/o01-x"  # without the feed's tracking parameter
    assert first.fallback_email == "recrutement@testville.fr" and first.apply_email is None  # a fallback, not a contact field
    assert person.fallback_email is None and board.fallback_email is None  # a person, the board's own address


@pytest.mark.parametrize("address, mailbox", [
    ("recrutement@ville.fr", True), ("drh-recrutement@cd59.fr", True), ("drhrecrutement@agglo.fr", True),
    ("ressources.humaines@ville.fr", True), ("rh@ville.fr", True), ("personnel@mairie-x.fr", True), ("jobs@acme.com", True),
    ("j.dupont@ville.fr", False), ("direction@ville.fr", False), ("contact@ville.fr", False), ("accueil@ville.fr", False),
    ("rhone@ville.fr", False), ("noreply-recrutement@ville.fr", False), ("not an address", False),
])
def test_a_recruitment_mailbox_is_told_from_a_person_or_a_general_contact(address, mailbox):
    from geojobbot.utils.contacts import recruitment_mailbox
    assert recruitment_mailbox(address) is mailbox


def test_an_emploi_territorial_offer_page_is_read():
    text = "Au sein du service SIG, vous administrez la base PostGIS et produisez les cartes sous QGIS. " * 5
    page = ET_PAGE.format(body=text, contact="Contact 0300000000 Informations complémentaires CV + Lettre de motivation")
    (job,) = extract_jobs(page, "https://www.emploi-territorial.fr/offre/o01-x").jobs
    assert (job.title, job.company, job.location_raw) == ("Géomaticien / Géomaticienne", "COMMUNE DE TESTVILLE", "Testville, France")
    assert job.description.startswith("Synthèse de l'offre") and "PostGIS" in job.description
    assert not extract_jobs(page, "https://www.emploi-territorial.fr/rechercher?x=1").jobs  # only offer pages


def test_the_posting_s_own_address_comes_first_and_the_recruitment_mailbox_only_when_it_gives_none():
    from geojobbot.core.jobs import process_fused
    from conftest import make_settings
    feed = raw(source_name="rss:emploi-territorial", url="https://www.emploi-territorial.fr/offre/o01-x",
               description="Employeur : COMMUNE DE TESTVILLE. " * 30, fallback_email="recrutement@testville.fr")
    form_only = raw(source_name="emploi_territorial", url="https://www.emploi-territorial.fr/offre/o01-x",
                    description="Au sein du service SIG. " * 20 + "Contact 0300000000. CV + Lettre de motivation. Déposer ma candidature.")
    fused = fuse([feed, form_only], {}, NOW)[0]
    assert fused.apply_email == "recrutement@testville.fr"
    assert fused.apply_email_source == "the recruitment address emploi-territorial gives; the posting names none"
    by_mail = raw(source_name="emploi_territorial", url="https://www.emploi-territorial.fr/offre/o01-x",
                  description="Au sein du service SIG. " * 20 + "Envoyez votre candidature à sig.recrutement@testville.fr.")
    fused = fuse([feed, by_mail], {}, NOW)[0]
    assert (fused.apply_email, fused.apply_email_source) == ("sig.recrutement@testville.fr", "the posting")
    # stored, then a later run sees only the feed item (the page is not read every run): the posting's address stays
    state, settings = {"jobs": {}}, make_settings()
    process_fused([fused], state, settings, NOW)
    (cid,) = state["jobs"]
    process_fused([fuse([feed], {}, NOW)[0]], state, settings, NOW)
    assert state["jobs"][cid]["apply_email"] == "sig.recrutement@testville.fr"
    assert state["jobs"][cid]["apply_email_source"] == "the posting"


# ------------------------------------------------------------------------------------------------ the employer's site
@pytest.mark.parametrize("rec, domain", [
    ({"url": "https://careers.acmemapping.co.uk/jobs/1"}, "acmemapping.co.uk"),
    ({"company_url": "https://www.acme.fr", "url": "https://boards.greenhouse.io/acme/jobs/1"}, "acme.fr"),
    ({"url": "https://www.linkedin.com/jobs/view/1", "apply_url": "https://candidat.francetravail.fr/x"}, None),
    ({"url": "https://acme.wd1.myworkdayjobs.com/x"}, None),
    ({"url": "https://www.geo-careers.com/job/1"}, None),
    ({"url": "https://www.taleez.com/apply/x"}, None),
    ({"url": "https://jobs.nsw.gov.au/x"}, None),          # a government portal is not one employer
    ({"url": "https://www.rennesmetropole.fr/offres/1"}, "rennesmetropole.fr"),
])
def test_only_a_site_that_is_not_a_job_board_is_taken_for_the_employers(rec, domain):
    assert C.employer_domain(rec) == domain


@pytest.mark.parametrize("page, address", [
    ('<a href="mailto:recrutement@acme.fr">Postuler</a> · contact@acme.fr', "recrutement@acme.fr"),
    ("Write to careers@acme.fr or jobs@acme.fr", "careers@acme.fr"),         # careers before jobs
    ("info@acme.fr · contact@acme.fr", None),                                 # not a recruitment mailbox
    ("jean.dupont@acme.fr", None),                                            # a person
    ("careers@partner-firm.com", None),                                       # another organisation
    ("rh@acme.com", "rh@acme.com"),                                           # the same name under another ending
    ("hr-tunisia@acme.fr", "hr-tunisia@acme.fr"),
    ("noreply-jobs@acme.fr", None),
])
def test_only_a_recruitment_mailbox_of_the_employers_own_domain_counts(page, address):
    assert C.recruitment_address(page, "acme.fr") == address


class FakeWeb:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, timeout=None, max_bytes=None):
        self.asked.append(url)
        if url not in self.pages:
            raise FetchError("NOT_FOUND", status=404, url=url)
        return type("Response", (), {"text": self.pages[url], "status_code": 200})()


def test_the_careers_page_the_home_page_links_to_is_read():
    web = FakeWeb({"https://acme.fr": '<a href="/nous-rejoindre/offres">Nous rejoindre</a> contact@acme.fr',
                   "https://acme.fr/nous-rejoindre/offres": "Candidature spontanée : recrutement@acme.fr"})
    found = C.find(web, {"company": "Acme", "url": "https://acme.fr/jobs/1"}, deadline=float("inf"))
    assert found == {"address": "recrutement@acme.fr", "page": "https://acme.fr/nous-rejoindre/offres", "how": "employer's site"}
    assert len(web.asked) <= C.MAX_PAGES


def cloudflare(address: str, key: int = 0x5A) -> str:
    """An address encoded the way Cloudflare's e-mail protection writes it into a page."""
    return format(key, "02x") + "".join(format(ord(c) ^ key, "02x") for c in address)


def test_an_address_cloudflare_protects_on_the_employers_site_is_read():
    code = cloudflare("recrutement@acme.fr")
    web = FakeWeb({"https://acme.fr": "Acme", "https://acme.fr/carrieres": (
        f'Candidature spontanée : <a href="/cdn-cgi/l/email-protection#{code}"><span class="__cf_email__" '
        f'data-cfemail="{code}">[email&#160;protected]</span></a>')})
    assert C.find(web, {"company": "Acme", "url": "https://acme.fr/jobs/1"}, deadline=float("inf"))["address"] == "recrutement@acme.fr"


# ------------------------------------------------------------------------------------------------ hidden in the posting
def test_a_posting_keeps_the_addresses_its_html_hides():
    from geojobbot.utils.contacts import cloudflare_address
    from geojobbot.utils.text import html_to_text
    code = cloudflare("rh@bureau.fr")
    assert cloudflare_address(code) == "rh@bureau.fr"
    assert cloudflare_address("zz") is None and cloudflare_address(cloudflare("not an address")) is None
    protected = (f'<p>Envoyez votre candidature à <a href="/cdn-cgi/l/email-protection#{code}"><span class="__cf_email__" '
                 f'data-cfemail="{code}">[email&#160;protected]</span></a>.</p>')
    assert html_to_text(protected) == "Envoyez votre candidature à rh@bureau.fr."
    assert html_to_text(f'<p>Pour postuler, <a href="/cdn-cgi/l/email-protection#{code}">cliquez ici</a>.</p>') == \
        "Pour postuler, cliquez ici (rh@bureau.fr)."
    behind = html_to_text('<p>Envoyez votre CV : <a href="mailto:rh@bureau.fr?subject=Candidature%20SIG">Postulez ici</a></p>')
    assert behind == "Envoyez votre CV : Postulez ici (rh@bureau.fr)" and one_address(behind) == "rh@bureau.fr"
    assert html_to_text('<p>Écrivez à <a href="mailto:rh@bureau.fr">rh@bureau.fr</a></p>') == "Écrivez à rh@bureau.fr"  # shown already


@pytest.mark.parametrize("text, address", [
    ("Envoyez votre CV à rh [at] societe [dot] fr avant le 5.", "rh@societe.fr"),
    ("Candidatures : jobs(at)firm.com", "jobs@firm.com"),
    ("Postulez : rh arobase societe point fr", "rh@societe.fr"),
    ("Apply at careers.firm.com today", None),  # a bare "at" is a word, not an address
    ("Pour toute question : info [at] societe [dot] fr", None),  # read, but not an address to apply to
])
def test_an_address_written_out_in_words_is_read(text, address):
    assert one_address(text) == address


def test_no_site_is_guessed_from_the_employers_name():
    web = FakeWeb({"https://survey.com": "Survey", "https://survey.com/careers": "jobs@survey.com"})
    assert C.find(web, {"company": "SURVEY", "url": "https://www.linkedin.com/jobs/1"}, float("inf")) ==         {"address": None, "reason": "no employer website known"}
    assert web.asked == []  # nothing read at all


def test_the_lookup_is_remembered_and_bounded_per_run():
    web = FakeWeb({"https://acme.fr": "Acme", "https://acme.fr/careers": "careers@acme.fr"})
    state = {}
    lookup = AS.site_lookup(state, web, NOW)
    rec = {"company": "Acme", "url": "https://acme.fr/jobs/1"}
    assert lookup(rec) == ("careers@acme.fr", "published on acme.fr/careers")
    asked = len(web.asked)
    assert AS.site_lookup(state, web, NOW)(rec) == ("careers@acme.fr", "published on acme.fr/careers")
    assert len(web.asked) == asked  # remembered: the site is not read again within 30 days
    assert "acme" in state["careers_contacts"]
    many = AS.site_lookup({}, FakeWeb({}), NOW)
    for i in range(AS.SITE_LOOKUPS_PER_RUN + 3):
        many({"company": f"Employer Number{i}", "url": f"https://employer{i}.example/jobs"})
    clock = iter([0, 0, 1000, 1000, 1000])
    late = AS.site_lookup({}, FakeWeb({}), NOW, clock=lambda: next(clock, 1000))
    assert late({"company": "Acme", "url": "https://acme.fr/x"}) is None  # past the time budget: nothing read


def test_candidates_take_the_stored_address_then_the_text_then_the_site():
    from conftest import make_settings
    settings = make_settings()
    settings.muted_terms = []
    jobs = {
        "a:1": {"tier": "high", "notified": True, "company": "Alpha", "last_seen": "2026-11-30T08:00:00Z", "score": 90,
                "apply_email": "rh@alpha.example", "apply_email_source": "the contact francetravail gives"},
        "b:1": {"tier": "high", "notified": True, "company": "Beta", "last_seen": "2026-11-30T08:00:00Z", "score": 80},
        "c:1": {"tier": "high", "notified": True, "company": "Gamma", "last_seen": "2026-11-30T08:00:00Z", "score": 70},
    }
    texts = {"b:1": "Apply: jobs@beta.example", "c:1": "Apply on our website."}
    chosen, _ = AS.candidates({"jobs": jobs}, {}, settings, NOW, texts, {}, lookup=lambda rec: ("careers@gamma.example", "published on gamma.example/careers"))
    assert [(cid, to, source) for cid, _, to, source in chosen] == [
        ("a:1", "rh@alpha.example", "the contact francetravail gives"),
        ("b:1", "jobs@beta.example", "the posting"),
        ("c:1", "careers@gamma.example", "published on gamma.example/careers")]


# ------------------------------------------------------------------------------------------------ an address to apply to
# The sentences of the first 11 automatic applications (2026-11-30), with invented names: 6 of their addresses were for
# questions, accessibility or a contact person, which a posting gives as its only address as often as an application one.
@pytest.mark.parametrize("text, address", [
    ("**POUR POSTULER** Envoyez votre candidature à direction@firme.example. N'hésitez pas à joindre des exemples.", "direction@firme.example"),
    ("Envoyez votre CV daté et signé, accompagné des diplômes à **cabinet@mail.example** avec la référence.", "cabinet@mail.example"),
    ("If you are interested in this role, please apply with an up-to-date CV to info@agency.example or call us.", "info@agency.example"),
    ("**Application** Interested candidates are invited to send their CV to: jobs@tech.example", "jobs@tech.example"),
    ("Tu as besoin d'aide pour postuler? Rejoins-nous ou envoie ta candidature par courriel à go@group.example.", "go@group.example"),
    ("Stuur je cv en een korte motivatie naar jobs@geo.example", "jobs@geo.example"),
    ("Bewerbung an karriere@vermessung.example", "karriere@vermessung.example"),
    ("Apply: jobs@beta.example", "jobs@beta.example"),
    # not for applications
    ("If you have any questions about accessibility or require any assistance applying, please reach out at careers@airport.example.", None),
    ("If you need an accommodation or assistance with completing your application due to a disability, please contact our team at recruiting@eng.example.", None),
    ("If you require accommodation under the AODA during any step of the application process, please email us at careers@build.example.", None),
    ("Please let us know using this email address ReasonableAccommodations@big.example if you would like an adjustment.", None),
    ("Pour tout renseignement complémentaire, vous pouvez vous rapprocher de Myriam Dupont (m.dupont@metropole.example), responsable.", None),
    ("Closing 02/12/2026 Contact Officer Jane Doe on 08 8946 5217 or jane.doe@gov.example", None),
    ("Our office: contact@firm.example. Join a great team!", None),                 # an address with no word to apply there
    ("Send your CV to jobs@a.example or apply to careers@a.example", None),          # two that qualify: the owner chooses
    ("Send your CV to jobs@a.example. For questions about accessibility: help@a.example", "jobs@a.example"),
])
def test_an_address_counts_only_when_the_posting_says_to_apply_there(text, address):
    assert one_address(text) == address


def test_an_announced_application_is_cancelled_when_its_address_no_longer_qualifies():
    entry = {"to": "careers@airport.example", "code": "abcde"}
    text = "If you have any questions about accessibility, please reach out at careers@airport.example."
    assert "not an address the posting gives for applications" in AS._still_right(entry, text)
    assert AS._still_right({**entry, "address_source": "published on airport.example/careers"}, text) is None  # read elsewhere
    mailbox = {"to": "recrutement@testville.fr", "address_source": "the recruitment address emploi-territorial gives; the posting names none"}
    assert AS._still_right(mailbox, "Contact 0300000000. CV + Lettre de motivation. Déposer ma candidature.") is None  # not the posting's
    signed = "Envoyez votre CV daté et signé (légalisé), accompagné des copies certifiées conformes des diplômes à cabinet@mail.example."
    assert "signed or certified CV" in AS._still_right({"to": "cabinet@mail.example"}, signed)
