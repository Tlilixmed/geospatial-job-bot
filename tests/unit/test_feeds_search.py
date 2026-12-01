from conftest import GIS_DESCRIPTION, FakeResponse, FakeSession, make_ctx, make_settings

from geojobbot.scrapers.feeds import (AdzunaBackend, HimalayasBackend, JobSpyBackend, JoobleBackend, JSearchBackend,
                                      ReliefWebBackend, RemoteOKBackend, RemotiveBackend, RssFeedBackend, UsaJobsBackend,
                                      days_window, rotating_batch)
from geojobbot.scrapers.search import CommonCrawlBackend, DuckDuckGoBackend, SearxngBackend


def test_remotive_parse_and_native_link():
    s = FakeSession({"https://remotive.com/api/remote-jobs": FakeResponse(200, {"jobs": [
        {"id": 1, "title": "GIS Analyst", "company_name": "Acme", "url": "https://boards.greenhouse.io/acme/jobs/77",
         "description": GIS_DESCRIPTION, "candidate_required_location": "USA", "publication_date": "2026-09-15T10:00:00"},
        {"id": 2, "title": "Sales Lead", "description": "x"}]})})
    out = RemotiveBackend().run(make_ctx(s))
    assert out.status == "SUCCESS" and len(out.jobs) == 1 and out.prefiltered_out >= 1
    assert out.jobs[0].native_id == "greenhouse:77" and out.jobs[0].location_raw == "Remote - USA"


def test_feed_schema_mismatch_not_silent():
    s = FakeSession({"https://himalayas.app/jobs/api/search": FakeResponse(200, {"unexpected": True})})
    out = HimalayasBackend().run(make_ctx(s))
    assert out.status == "FAILED" and "unexpected response structure" in out.error


def test_remoteok_skips_legal_notice():
    s = FakeSession({"https://remoteok.com/api": FakeResponse(200, [{"legal": "notice"},
        {"id": 3, "position": "Geospatial Developer", "company": "Geo", "url": "https://remoteok.com/x", "epoch": 1789000000}])})
    out = RemoteOKBackend().run(make_ctx(s))
    assert [j.title for j in out.jobs] == ["Geospatial Developer"]


def test_rss_feed_and_parse_error_isolated():
    rss = ("<rss><channel><item><title>Cartographer</title><link>https://maps.example/jobs/1</link>"
           "<description>Map production</description><pubDate>Tue, 15 Sep 2026 10:00:00 GMT</pubDate></item></channel></rss>")
    s = FakeSession({"https://a.example/feed": FakeResponse(200, rss, headers={"Content-Type": "application/rss+xml"}),
                     "https://b.example/feed": FakeResponse(200, "<rss><broken", headers={"Content-Type": "application/rss+xml"})})
    out = RssFeedBackend([{"name": "a", "url": "https://a.example/feed"}, {"name": "b", "url": "https://b.example/feed"}]).run(make_ctx(s))
    assert out.status == "PARTIAL" and out.jobs[0].title == "Cartographer"


def test_usajobs_disabled_without_key_and_parses():
    ctx = make_ctx(FakeSession())
    assert UsaJobsBackend().enabled(ctx)[0] is False
    payload = {"SearchResult": {"SearchResultItems": [{"MatchedObjectDescriptor": {
        "PositionID": "P1", "PositionTitle": "Cartographer", "PositionURI": "https://www.usajobs.gov/job/1",
        "OrganizationName": "USGS", "PositionLocationDisplay": "Denver, Colorado", "PublicationStartDate": "2026-09-14",
        "UserArea": {"Details": {"JobSummary": GIS_DESCRIPTION}}}}]}}
    s = FakeSession({"https://data.usajobs.gov/api/search": FakeResponse(200, payload)})
    ctx = make_ctx(s, make_settings(usajobs_api_key="k", usajobs_email="me@example.com"))
    out = UsaJobsBackend().run(ctx)
    assert out.jobs[0].source_type == "government" and out.jobs[0].company == "USGS"


def test_jobspy_degrades_when_missing():
    ctx = make_ctx(FakeSession(), make_settings(jobspy_enabled=True))
    ok, reason = JobSpyBackend().enabled(ctx)
    assert ok or reason is None or "not installed" in reason


def test_jobspy_location_specs():
    s = make_settings(jobspy_locations=["Remote", "Canada@canada", "Tunisia@worldwide", " "], jobspy_country_indeed="USA")
    assert JobSpyBackend.location_specs(s) == [("Remote", "usa"), ("Canada", "canada"), ("Tunisia", "worldwide")]
    assert JobSpyBackend.location_specs(make_settings(jobspy_locations=[])) == [("Remote", "usa")]


def test_georezo_and_gsa_feeds_are_configured_and_their_shapes_parse():
    """Shapes as served on 2026-10-10: GeoRezo (PunBB extern.php, CDATA titles, French), GSA-UK (WordPress)."""
    from geojobbot.config import Settings, load_sources

    feeds = {f["name"]: f for f in load_sources(Settings().sources_file)["rss_feeds"]}
    assert feeds["georezo"]["url"] == "https://georezo.net/extern.php?fid=10&show=50" and feeds["georezo"]["geospatial"] is True
    assert feeds["gsa-uk"]["url"] == "https://www.gsa-uk.org.uk/job-opportunities/feed/" and feeds["gsa-uk"]["geospatial"] is False
    georezo = ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>'
               '<item><title><![CDATA[[FPT/CDD] Gestionnaire SIG - Rouen (76)]]></title>'
               '<link>https://georezo.net/forum/viewtopic.php?pid=378472#p378472</link>'
               '<description><![CDATA[<p>Administration de la base <strong>PostGIS</strong> et de QGIS Server.</p>]]></description>'
               '<pubDate>Fri, 09 Oct 2026 19:09:29 +0200</pubDate></item></channel></rss>').encode()
    gsa = ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
           '<channel><item><title>Geospatial Surveyor /Senior Surveyor</title>'
           '<link>https://www.gsa-uk.org.uk/job-opportunities/geospatial-surveyor-senior-surveyor/</link>'
           '<pubDate>Fri, 09 Oct 2026 12:45:08 +0000</pubDate><description>Excerpt [&#8230;]</description>'
           '<content:encoded><![CDATA[<p>Topographic and measured building surveys with Leica and Trimble GNSS.</p>]]></content:encoded>'
           '</item></channel></rss>').encode()
    (rezo,) = RssFeedBackend.parse(georezo, feeds["georezo"])
    assert rezo.title == "[FPT/CDD] Gestionnaire SIG - Rouen (76)" and rezo.source_name == "rss:georezo" and rezo.geo_context
    assert "PostGIS" in rezo.description and rezo.posted_at.isoformat() == "2026-10-09T19:09:29+02:00"
    (surveyor,) = RssFeedBackend.parse(gsa, feeds["gsa-uk"])
    assert surveyor.description.startswith("Topographic and measured") and not surveyor.geo_context  # titles are filtered


def test_rss_wordpress_content_encoded_preferred_and_excerpts_queue_the_page():
    rss = ('<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item><title>Geomatics Engineer</title>'
           '<link>https://gogeomatics.ca/job/x/</link><description>short</description>'
           '<content:encoded><![CDATA[<p>Full posting with QGIS and LiDAR</p>]]></content:encoded></item>'
           '<item><title>GIS Technician</title><link>https://gogeomatics.ca/job/y/</link><description>excerpt</description></item>'
           '</channel></rss>')
    s = FakeSession({"https://gogeomatics.ca/?feed=job_feed": FakeResponse(200, rss, headers={"Content-Type": "application/rss+xml"})})
    ctx = make_ctx(s)
    out = RssFeedBackend([{"name": "gogeomatics", "url": "https://gogeomatics.ca/?feed=job_feed", "geospatial": True,
                           "source_type": "feed"}]).run(ctx)
    assert out.jobs[0].description == "Full posting with QGIS and LiDAR"
    assert out.details["pages_queued"] == 2 and len(ctx.pages) == 2  # both are under 300 chars
    queued = ctx.pages.pop_all()
    assert {q.url for q in queued} == {"https://gogeomatics.ca/job/x/", "https://gogeomatics.ca/job/y/"}
    assert all(q.source_type == "feed" and q.geo_context for q in queued)
    assert RssFeedBackend.phase == "discovery"  # so the generic extractor reads the queued pages this run


def test_a_feed_whose_items_summarise_has_every_kept_posting_page_read():
    summary = "Employeur : COMMUNE DE TESTVILLE. Lieu de travail : Testville. " * 12  # long, yet without the application
    rss = ('<rss><channel>'
           f'<item><title>Géomaticien (H/F)</title><link>https://et.example/offre/o1-x?mtm_campaign=rss</link><description>{summary}</description></item>'
           f'<item><title>Agent d\'entretien</title><link>https://et.example/offre/o2-y</link><description>{summary}</description></item>'
           '</channel></rss>')
    s = FakeSession({"https://et.example/rss": FakeResponse(200, rss, headers={"Content-Type": "text/xml"})})
    ctx = make_ctx(s)
    out = RssFeedBackend([{"name": "et", "url": "https://et.example/rss", "full_page": True, "drop_query": True}]).run(ctx)
    assert [j.title for j in out.jobs] == ["Géomaticien (H/F)"] and out.prefiltered_out == 1  # the title filter first
    assert [q.url for q in ctx.pages.pop_all()] == ["https://et.example/offre/o1-x"]


def test_rss_html_page_for_empty_search_is_not_an_error():
    page = "<!DOCTYPE html><html><head><title>Aucun résultat</title></head><body>rien</body></html>"
    s = FakeSession({"https://t.example/search/x/feed/": FakeResponse(200, page, headers={"Content-Type": "text/html; charset=UTF-8"})})
    out = RssFeedBackend([{"name": "t-x", "url": "https://t.example/search/x/feed/"}]).run(make_ctx(s))
    assert out.status == "SUCCESS" and out.jobs == [] and out.details["empty_html"] == ["t-x"] and out.details["errors"] == []


def test_rss_html_named_entities_are_repaired():
    rss = ('<?xml version="1.0" encoding="UTF-8"?><rss><channel><title>Recherche &raquo; cartographe</title>'
           '<item><title>Carto &amp; Topo recrute Cartographe &eacute;</title><link>https://t.example/p/1</link>'
           '<description>x</description></item></channel></rss>')
    s = FakeSession({"https://t.example/feed": FakeResponse(200, rss, headers={"Content-Type": "application/rss+xml"})})
    out = RssFeedBackend([{"name": "t", "url": "https://t.example/feed"}]).run(make_ctx(s))
    assert out.status == "SUCCESS" and out.jobs[0].title == "Carto & Topo recrute Cartographe é"


def test_adzuna_disabled_without_keys_parses_and_dedupes_across_terms():
    assert AdzunaBackend().enabled(make_ctx(FakeSession()))[0] is False
    payload = {"results": [
        {"id": "1", "title": "<strong>GIS</strong> Technician", "description": "Maps and ArcGIS",
         "redirect_url": "https://www.adzuna.ca/land/ad/1", "company": {"display_name": "MapCo"},
         "location": {"display_name": "Calgary, Alberta"}, "created": "2026-09-15T10:00:00Z",
         "salary_min": 50000, "salary_max": 60000, "contract_time": "full_time"},
        {"id": "2", "title": "Chef", "redirect_url": "https://www.adzuna.ca/land/ad/2"}]}
    s = FakeSession({"https://api.adzuna.com/v1/api/jobs/ca/search/1": FakeResponse(200, payload)})
    ctx = make_ctx(s, make_settings(adzuna_app_id="id", adzuna_app_key="key", adzuna_countries=["ca"]))
    out = AdzunaBackend().run(ctx)
    assert out.status == "SUCCESS" and [j.title for j in out.jobs] == ["GIS Technician"]
    job = out.jobs[0]
    assert (job.company, job.source_job_id, job.salary, job.source_type) == ("MapCo", "adzuna:1", "50000–60000", "aggregator")
    assert job.location_raw == "Calgary, Alberta" and job.employment_type == "full_time"
    assert out.prefiltered_out == 1  # the same id from every term query is counted once


def test_adzuna_auth_failure_stops_early_and_hides_key():
    s = FakeSession({"https://api.adzuna.com/v1/api/jobs/ca/search/1": FakeResponse(401, {"error": "bad key"})})
    out = AdzunaBackend().run(make_ctx(s, make_settings(adzuna_app_id="id", adzuna_app_key="SECRETKEY", adzuna_countries=["ca", "gb"])))
    assert out.status == "FAILED" and out.error == "ca/GIS: AUTH_REQUIRED" and len(s.calls) == 1
    assert "SECRETKEY" not in str(out.details)


def test_jsearch_rotates_queries_within_budget_and_parses():
    payload = {"status": "OK", "data": [
        {"job_id": "abc", "job_title": "GIS Analyst", "employer_name": "MapCo", "job_publisher": "LinkedIn",
         "job_apply_link": "https://www.linkedin.com/jobs/view/1", "job_description": GIS_DESCRIPTION, "job_is_remote": False,
         "job_posted_at_datetime_utc": "2026-09-15T08:00:00.000Z", "job_city": "Tunis", "job_state": None, "job_country": "TN",
         "job_min_salary": None, "job_max_salary": None, "job_employment_type": "FULLTIME"},
        {"job_id": "def", "job_title": "Nurse", "job_apply_link": "https://x.example/1"}]}
    s = FakeSession({"https://jsearch.p.rapidapi.com/search": FakeResponse(200, payload)})
    ctx = make_ctx(s, make_settings(jsearch_api_key="KEY", jsearch_queries=["GIS@ca", "SIG@tn", "LiDAR@us"],
                                    jsearch_requests_per_run=1, max_job_age_hours=360))
    out = JSearchBackend().run(ctx)
    assert out.status == "SUCCESS" and [j.title for j in out.jobs] == ["GIS Analyst"] and out.prefiltered_out == 1
    job = out.jobs[0]
    assert (job.company, job.source_name, job.location_raw, job.source_job_id) == ("MapCo", "jsearch:LinkedIn", "Tunis, TN", "jsearch:abc")
    assert job.posted_at.day == 15 and job.description == GIS_DESCRIPTION and job.employment_type == "FULLTIME"
    assert len(s.calls) == 1 and all(p in s.calls[0][1] for p in ("query=GIS", "country=ca", "date_posted=week"))  # relevance-ordered: a month of results is mostly too old to alert on
    assert ctx.cursor("jsearch")["index"] == 1
    JSearchBackend().run(ctx)  # next run takes the next query
    assert "query=SIG" in s.calls[1][1] and "country=tn" in s.calls[1][1] and ctx.cursor("jsearch")["index"] == 2
    assert JSearchBackend().enabled(make_ctx(FakeSession()))[0] is False
    assert days_window(make_settings(max_job_age_hours=360)) == 15 and days_window(make_settings(max_job_age_hours=48)) == 2


def test_jsearch_quota_exhausted_stops_spending():
    s = FakeSession({"https://jsearch.p.rapidapi.com/search": FakeResponse(429, {"message": "quota exceeded"})})
    out = JSearchBackend().run(make_ctx(s, make_settings(jsearch_api_key="KEY", jsearch_requests_per_run=3)))
    assert out.status == "FAILED" and "RATE_LIMITED" in out.error
    assert len({c[1] for c in s.calls}) == 1  # retries of the first query only, never the next queries


def test_jooble_posts_per_term_and_location():
    payload = {"totalCount": 1, "jobs": [{"id": 9, "title": "Ingénieur SIG", "location": "Tunis", "snippet": "SIG et <b>QGIS</b>",
                                          "salary": "", "type": "CDI", "link": "https://jooble.org/jdp/9", "company": "GeoTun",
                                          "updated": "2026-09-15T00:00:00"}]}
    s = FakeSession({"https://jooble.org/api/SECRET": FakeResponse(200, payload)})
    ctx = make_ctx(s, make_settings(jooble_api_key="SECRET", jooble_locations=["Tunisia"]))
    out = JoobleBackend().run(ctx)
    assert out.status == "SUCCESS" and len(out.jobs) == 1
    job = out.jobs[0]
    assert (job.title, job.company, job.source_job_id, job.location_raw, job.description) == ("Ingénieur SIG", "GeoTun", "jooble:9", "Tunis", "SIG et QGIS")
    assert s.calls[0][0] == "POST" and s.calls[0][2] == {"keywords": "GIS", "location": "Tunisia", "page": 1}
    assert len(s.calls) == len(JoobleBackend.terms)
    assert JoobleBackend().enabled(make_ctx(FakeSession()))[0] is False


def test_duckduckgo_results_and_robots_stop():
    html = ('<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fjobs.lever.co%2Fgeoco%2F0a1b2c3d-1111-2222-3333-444455556666">GIS Analyst - GeoCo</a>'
            '<a class="result__a" href="https://www.linkedin.com/jobs/view/1">x</a>'
            '<a class="result__a" href="https://surveyco.example/careers/lidar-technician">LiDAR Technician</a>')
    assert len(DuckDuckGoBackend.parse_results(html)) == 3
    s = FakeSession({"https://html.duckduckgo.com/html/": FakeResponse(200, html)})
    ctx = make_ctx(s, make_settings(search_queries_per_run=2))
    out = DuckDuckGoBackend().run(ctx)
    assert "lever:geoco" in ctx.state["boards"] and out.details["excluded_domain"] >= 1
    assert out.details["pages_queued"] >= 2 and ctx.cursor("search_duckduckgo")["index"] == 2
    blocked = FakeSession({"https://html.duckduckgo.com/robots.txt": FakeResponse(200, "User-agent: *\nDisallow: /", headers={"Content-Type": "text/plain"})})
    out = DuckDuckGoBackend().run(make_ctx(blocked, make_settings(search_queries_per_run=5)))
    assert out.status == "FAILED" and out.details["stopped_reason"] == "ROBOTS_DISALLOWED"
    assert len([c for c in blocked.calls if "html/" in c[1]]) == 0


def test_searxng_requires_url():
    assert SearxngBackend().enabled(make_ctx(FakeSession()))[0] is False
    s = FakeSession({"https://searx.example/search": FakeResponse(200, {"results": [{"url": "https://boards.greenhouse.io/mapco/jobs/9", "title": "GIS"}]})})
    ctx = make_ctx(s, make_settings(searxng_url="https://searx.example", search_queries_per_run=1))
    SearxngBackend().run(ctx)
    assert "greenhouse:mapco" in ctx.state["boards"]


def test_commoncrawl_discovers_boards_and_paginates():
    collinfo = [{"id": "CC-MAIN-2026-35", "cdx-api": "https://index.commoncrawl.org/CC-MAIN-2026-35-index"}]
    lines = "\n".join(['{"url": "https://boards.greenhouse.io/alpha/jobs/1"}', '{"url": "https://boards.greenhouse.io/beta"}',
                       'garbage', '{"url": "https://boards.greenhouse.io/embed/x"}'])

    def cdx(method, url, params, body):
        if "showNumPages" in url:
            return FakeResponse(200, {"pages": 2})
        return FakeResponse(200, lines, headers={"Content-Type": "text/plain"})

    s = FakeSession({"https://index.commoncrawl.org/collinfo.json": FakeResponse(200, collinfo),
                     "https://index.commoncrawl.org/CC-MAIN-2026-35-index": cdx})
    ctx = make_ctx(s, make_settings(commoncrawl_enabled=True, commoncrawl_pages_per_run=1))
    out = CommonCrawlBackend().run(ctx)
    assert out.details["boards_new"] == 2 and {"greenhouse:alpha", "greenhouse:beta"} <= set(ctx.state["boards"])
    assert ctx.cursor("commoncrawl")["patterns"]["boards.greenhouse.io/*"]["next_page"] == 1


def test_rotating_batch_covers_all_pairs_within_budget():
    ctx = make_ctx(FakeSession())
    pairs = [(c, t) for c in ("ca", "fr", "ae") for t in ("GIS", "LiDAR")]
    first = rotating_batch(ctx, "x", pairs, 4)
    second = rotating_batch(ctx, "x", pairs, 4)
    assert first == {"ca": ["GIS", "LiDAR"], "fr": ["GIS", "LiDAR"]}
    assert second == {"ae": ["GIS", "LiDAR"], "ca": ["GIS", "LiDAR"]}  # wraps around
    assert rotating_batch(ctx, "y", [], 3) == {} and rotating_batch(ctx, "y", pairs, 0) == {}


def test_adzuna_budget_limits_requests_and_rotates_countries():
    s = FakeSession({"https://api.adzuna.com/v1/api/jobs/": FakeResponse(200, {"results": []})})
    ctx = make_ctx(s, make_settings(adzuna_app_id="id", adzuna_app_key="key", adzuna_countries=["ca", "fr"],
                                    adzuna_requests_per_run=10))
    AdzunaBackend().run(ctx)
    assert len(s.calls) == 10 and sum("/jobs/fr/" in c[1] for c in s.calls) == 2  # 8 terms for ca, then 2 for fr
    AdzunaBackend().run(ctx)
    assert sum("/jobs/fr/" in c[1] for c in s.calls) == 8  # the rest of fr, then back to ca


def test_reliefweb_needs_appname_and_parses():
    assert ReliefWebBackend().enabled(make_ctx(FakeSession()))[0] is False
    payload = {"totalCount": 1, "data": [{"id": "4001", "fields": {
        "title": "GIS Officer", "body": GIS_DESCRIPTION, "how_to_apply": "Apply online.", "url": "https://reliefweb.int/job/4001",
        "source": [{"name": "UNHCR"}], "country": [{"name": "Tunisia"}], "city": [{"name": "Tunis"}],
        "type": [{"name": "Job"}], "date": {"created": "2026-09-14T09:00:00+00:00"}}},
        {"id": "4002", "fields": {"title": "Finance Officer"}}]}
    s = FakeSession({"https://api.reliefweb.int/v2/jobs": FakeResponse(200, payload)})
    out = ReliefWebBackend().run(make_ctx(s, make_settings(reliefweb_appname="approved-app")))
    assert out.status == "SUCCESS" and [j.title for j in out.jobs] == ["GIS Officer"] and out.prefiltered_out == 1
    job = out.jobs[0]
    assert (job.company, job.location_raw, job.source_job_id) == ("UNHCR", "Tunis, Tunisia", "reliefweb:4001")
    assert "Apply online." in job.description and "appname=approved-app" in s.calls[0][1]


def test_atom_entries_use_the_published_date_and_the_alternate_link():
    atom = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>GIS Analyst</title>
      <link rel="self" href="https://feed.example/entries/1.xml"/><link rel="alternate" href="https://acme.example/jobs/1"/>
      <link rel="enclosure" href="https://feed.example/logo.png"/><id>tag:feed.example,2026:1</id>
      <published>2026-09-10T08:00:00Z</published><updated>2026-09-16T08:00:00Z</updated><summary>x</summary></entry>
      <entry><title>LiDAR Technician</title><link href="https://acme.example/jobs/2"/><updated>2026-09-16T08:00:00Z</updated></entry></feed>"""
    first, second = RssFeedBackend.parse(atom, {"name": "f", "url": "https://feed.example/atom"})
    assert first.url == "https://acme.example/jobs/1" and first.posted_at.day == 10 and first.posted_at_reliable
    assert second.url == "https://acme.example/jobs/2" and second.posted_at.day == 16 and not second.posted_at_reliable  # "updated" is not a posting date


def test_a_quota_bound_api_that_failed_is_not_asked_again_every_run():
    from datetime import timedelta

    from conftest import NOW, FakeS3, make_settings
    from test_pipeline import FakeNotifier

    from geojobbot.core.pipeline import Pipeline
    from geojobbot.models import BackendOutput
    from geojobbot.scrapers.base import Backend
    from geojobbot.storage.r2 import R2Store

    class Metered(Backend):
        name, phase, min_interval_hours, quota_bound, calls = "metered", "extraction", 4, True, 0

        def run(self, ctx):
            Metered.calls += 1
            return BackendOutput(status="FAILED", error="RATE_LIMITED")

    s3 = FakeS3()
    for minutes, expected in ((0, 1), (20, 1), (70, 2), (100, 2), (200, 3)):  # an hour after one failure, two hours after two
        Pipeline(make_settings(), store=R2Store("b", client=s3), backends=[Metered()], notifier=FakeNotifier(), now=NOW + timedelta(minutes=minutes),
                 http_session=FakeSession(), sleep=lambda x: None).run()
        assert Metered.calls == expected, minutes


def test_a_french_board_gives_the_town_from_the_title_and_its_tags_reach_the_internship_filter():
    from geojobbot.matching.matcher import classify_title
    from geojobbot.matching.profile import INTERNSHIP_TITLES
    from geojobbot.scrapers.feeds import place_from_title

    cases = {
        "[CDI] Geomaticien/ne - REDON (35)": "REDON, France",
        "[INTERIM] Technicien SIG, Nantes (44)": "Nantes, France",
        "[CDI] Charge d etudes cartographie - Angers(49)": "Angers, France",
        "[CDD 20 mois] Ingenieur d etudes Observatoire Pau (64)": "Pau, France",
        "[CDI] Geomaticien Corse (2A)": "Corse, France",
        "[CDD] Technicien(ne) Terrain Gps (h/f) - (27)": "France",   # no town given
        "[CDI] Developpeur F/H (69)": "France",                     # a gender mark is not a town
        "[AUTRES] Teledetection CIRAD / UMR TETIS - France": "France",
    }
    assert {t: place_from_title(t, "France") for t in cases} == cases
    rss = ('<rss><channel><item><title><![CDATA[[CDI] Géomaticien H/F - Angers (49)]]></title>'
           '<link>https://georezo.net/forum/viewtopic.php?pid=1#p1</link><description>x</description></item></channel></rss>')
    job = RssFeedBackend.parse(rss.encode(), {"name": "georezo", "url": "https://georezo.net/extern.php", "country": "France",
                                              "place_in_title": True})[0]
    assert job.location_raw == "Angers, France" and job.title == "[CDI] Géomaticien H/F - Angers (49)"
    assert RssFeedBackend.parse(rss.encode(), {"name": "other", "url": "https://x.example/feed"})[0].location_raw == ""  # opt-in only
    uk = RssFeedBackend.parse(rss.encode(), {"name": "gsa-uk", "url": "https://x.example/feed", "country": "United Kingdom"})[0]
    assert uk.location_raw == "United Kingdom"  # a one-country board without towns in its titles
    extra = tuple(INTERNSHIP_TITLES)
    for tagged in ("[Altern] Geomaticien (F/M/X) - Nimes (30)", "[VSC] Soutien Geomatique - ONF Guadeloupe",
                   "[CDD] Post-doctorat - SIG et Electromobilite (60)", "[THESE] Télédétection des forêts"):
        assert classify_title(tagged, extra)[3], tagged
    for fine in ("[CDI] Geomaticien·ne - Caen (14)", "Alternative Energy GIS Analyst"):
        assert classify_title(fine, extra)[3] is None, fine


def test_duckduckgo_bot_challenge_is_reported_not_taken_for_no_results():
    s = FakeSession({"https://html.duckduckgo.com/html/": FakeResponse(202, "<html></html>")})
    out = DuckDuckGoBackend([]).run(make_ctx(s))
    assert out.status != "SUCCESS" and "BLOCKED" in str(out.details.get("errors") or out.error)
