"""What becomes of a job after it was found: is its posting still up, can its date be believed, did the user already
deal with the same role, what changed on it, and the one state all of that adds up to."""
from datetime import timedelta

import pytest
import requests
from conftest import NOW, FakeResponse, FakeS3, FakeSession, make_ctx, make_settings
from test_commands import job as stored_job
from test_commands import setup
from test_fusion_jobs import raw, state
from test_pipeline import FakeNotifier, StaticBackend, gis_raw

from geojobbot.core.fusion import fuse
from geojobbot.core.index import build_index
from geojobbot.core.jobs import (CLOSURE_PHRASES, POSTING_CLOSED, LivenessCheck, alert_block_reason, closure_evidence, is_closed,
                                 is_listed, last_change, lifecycle, mark_closed, mark_notified, process_fused, select_alerts)
from geojobbot.core.pipeline import Pipeline
from geojobbot.core.prefs import apply_prefs, default_prefs
from geojobbot.storage.r2 import R2Store
from geojobbot.storage.state import StateManager
from geojobbot.utils.dates import plausible_posting_date, to_iso
from geojobbot.utils.text import job_code

LIVE_PAGE = "<html><head><title>GIS Analyst</title></head><body><h1>GIS Analyst</h1><p>Apply now.</p></body></html>"


def job(cid, company=None, score=80, **kw):
    """A stored High match that an aggregator listed this run, never alerted."""
    rec = {"canonical_id": cid, "title": "GIS Analyst", "company": company or f"Employer {cid}", "tier": "high", "score": score,
           "url": f"https://jobs.example/{cid}", "first_seen": to_iso(NOW - timedelta(days=3)), "last_seen": to_iso(NOW),
           "notified": False, "sources": [{"source_type": "aggregator", "source_name": "feed", "method": "api", "last_seen": to_iso(NOW)}]}
    rec.update(kw)
    return rec


def jobs_state(*recs):
    return {"jobs": {rec["canonical_id"]: rec for rec in recs}}


def check(routes, clock=None, **settings_kw):
    """(liveness check, session, client) over a fake web where an address that is not routed answers 404."""
    session = FakeSession(routes)
    client = make_ctx(session).client
    kwargs = {"clock": clock} if clock else {}
    return LivenessCheck(client, make_settings(**settings_kw), NOW, **kwargs), session, client


# ------------------------------------------------------------------ 1. is the posting still up?
@pytest.mark.parametrize("status", [404, 410])
def test_a_posting_that_answers_404_or_410_is_held_back_and_the_next_candidate_takes_its_slot(status):
    st = jobs_state(job("j1", score=90), job("j2", score=80), job("j3", score=70))
    liveness, _, _ = check({"https://jobs.example/j1": FakeResponse(status, "gone"), "https://jobs.example/j2": FakeResponse(200, LIVE_PAGE),
                            "https://jobs.example/j3": FakeResponse(200, LIVE_PAGE)})
    selected, counts = select_alerts(st, {"j1", "j2", "j3"}, make_settings(max_alerts_per_run=2), NOW, liveness)
    assert [r["canonical_id"] for r in selected] == ["j2", "j3"]  # two slots, both filled
    assert counts["held_closed"] == 1 and counts["deferred_by_cap"] == 0 and liveness.counts["liveness_checked"] == 3
    closed = st["jobs"]["j1"]
    assert closed["alert_block_reason"] == POSTING_CLOSED and closed["closed"] == {"at": to_iso(NOW), "why": f"HTTP {status}"}
    assert closed["notified"] is False and not is_listed(closed, NOW)
    assert alert_block_reason(closed, make_settings(), NOW) == POSTING_CLOSED
    for rec in selected:
        mark_notified(rec, NOW)
    # the next run does not ask again, and does not alert
    selected, counts = select_alerts(st, {"j1"}, make_settings(), NOW + timedelta(hours=4), lambda rec: pytest.fail("asked twice"))
    assert selected == [] and counts["blocked_closed"] == 1 and counts["blocked_stale"] == 0


@pytest.mark.parametrize("answer", [
    FakeResponse(401, "login"), FakeResponse(403, "forbidden"), FakeResponse(429, "slow down"), FakeResponse(500, "oops"),
    FakeResponse(503, "maintenance"), requests.exceptions.ReadTimeout(), requests.exceptions.ConnectionError(),
    FakeResponse(200, "<html><title>Sign in</title><form>Email, password</form></html>", url="https://jobs.example/login?next=j1"),
    FakeResponse(200, '<html><div class="g-recaptcha"></div>Please verify you are a human</html>'),
    FakeResponse(200, b"\xff\xfe\x00 not a page", headers={"Content-Type": "application/pdf"}),
    FakeResponse(200, LIVE_PAGE),
], ids=["401", "403", "429", "500", "503", "timeout", "connection", "login-redirect", "challenge", "unreadable", "live"])
def test_a_refusal_an_error_a_timeout_or_a_page_that_says_nothing_lets_the_alert_through(answer):
    st = jobs_state(job("j1"))
    liveness, session, client = check({"https://jobs.example/j1": answer})
    selected, counts = select_alerts(st, {"j1"}, make_settings(), NOW, liveness)
    assert [r["canonical_id"] for r in selected] == ["j1"] and counts["held_closed"] == 0
    assert "closed" not in st["jobs"]["j1"] and st["jobs"]["j1"]["alert_block_reason"] is None
    assert [url for _, url, _ in session.calls].count("https://jobs.example/j1") == 1  # one request, never a retry
    assert client.max_retries == 3  # and the client is handed back as it was


@pytest.mark.parametrize("robots", [FakeResponse(200, "User-agent: *\nDisallow: /", headers={"Content-Type": "text/plain"}),
                                    FakeResponse(503, "robots.txt unreachable")], ids=["disallowed", "unreachable"])
def test_a_posting_that_robots_txt_forbids_is_not_fetched_and_its_alert_goes_out(robots):
    st = jobs_state(job("j1"))
    liveness, session, client = check({"https://jobs.example/robots.txt": robots})  # the posting itself would answer 404
    selected, counts = select_alerts(st, {"j1"}, make_settings(), NOW, liveness)
    assert len(selected) == 1 and counts["held_closed"] == 0 and client.stats.robots_blocked == 1
    assert "https://jobs.example/j1" not in [url for _, url, _ in session.calls]


@pytest.mark.parametrize("words", [
    "This job is no longer accepting applications.", "No longer accepting applications", "This job is no longer available.",
    "Sorry, the job you are looking for is no longer available", "The position has been filled.", "This job has expired",
    "This vacancy has now closed.", "Applications for this role have now closed",
    "Cette offre n’est plus disponible", "L'offre que vous souhaitez consulter n'est plus disponible.", "Offre pourvue",
    "Cette offre a été pourvue", "Offre expirée", "Cette annonce a expiré", "Le poste est déjà pourvu",
])
def test_a_page_that_says_the_job_is_closed_holds_the_alert_back(words):
    st = jobs_state(job("j1"))
    liveness, _, _ = check({"https://jobs.example/j1": FakeResponse(200, f"<html><body><h1>GIS Analyst</h1><p>{words}</p></body></html>")})
    selected, counts = select_alerts(st, {"j1"}, make_settings(), NOW, liveness)
    assert selected == [] and counts["held_closed"] == 1
    assert st["jobs"]["j1"]["alert_block_reason"] == POSTING_CLOSED and st["jobs"]["j1"]["closed"]["why"].startswith("the page says")


@pytest.mark.parametrize("page", [
    "<p>Applications will be accepted until the position has been filled.</p>",
    "<p>Once this vacancy has closed we will contact shortlisted candidates.</p>",
    "<p>Poste à pourvoir dès que possible. Le poste est pourvu d'un véhicule de service.</p>",
    "<p>Les candidatures sont étudiées jusqu'à ce que l'offre soit pourvue.</p>",
    '<script>window.messages = {"expired": "This job has expired", "gone": "Cette offre n\'est plus disponible"}</script>'
    "<h1>GIS Analyst</h1>",
    "<p>Our office is closed on public holidays. The early-bird discount has expired.</p>",
    "",
])
def test_words_that_only_sound_like_a_closure_are_not_evidence(page):
    assert closure_evidence(200, page) is None


def test_only_a_page_that_was_served_is_read_for_closure_phrases():
    assert closure_evidence(403, "This job has expired") is None and closure_evidence(None, "This job has expired") is None
    assert closure_evidence(404) == "HTTP 404" and closure_evidence(410, "anything") == "HTTP 410"
    assert isinstance(CLOSURE_PHRASES, tuple) and len(CLOSURE_PHRASES) >= 6


class SlowWeb(FakeSession):
    """Every posting takes `seconds` on the clock and answers 404; the timeout each request was given is recorded."""

    def __init__(self, seconds):
        super().__init__()
        self.seconds, self.time, self.timeouts = seconds, 0.0, []

    def request(self, method, url, timeout=None, **kw):
        if not url.endswith("/robots.txt"):
            self.timeouts.append(timeout)
            self.time += self.seconds
        return super().request(method, url, timeout=timeout, **kw)


def test_the_time_budget_stops_the_check_and_the_remaining_alerts_go_out_unchecked():
    web = SlowWeb(seconds=27)
    client = make_ctx(web).client
    liveness = LivenessCheck(client, make_settings(liveness_budget_s=60, liveness_timeout_s=8), NOW, clock=lambda: web.time)
    st = jobs_state(*[job(f"j{n}", score=90 - n) for n in range(1, 7)])  # all six would answer 404
    selected, counts = select_alerts(st, set(st["jobs"]), make_settings(max_alerts_per_run=2), NOW, liveness)
    assert web.timeouts == [8.0, 8.0, 6.0]  # asked at 0 s, 27 s and 54 s: never a request that outlasts the budget
    assert counts["held_closed"] == 3 and liveness.counts == {"liveness_checked": 3, "liveness_unchecked": 2}
    assert [r["canonical_id"] for r in selected] == ["j4", "j5"] and counts["deferred_by_cap"] == 1
    assert all("closed" not in st["jobs"][cid] for cid in ("j4", "j5", "j6"))


def test_only_jobs_that_would_be_sent_are_asked():
    st = jobs_state(job("j1", score=90), job("j2", score=80), job("j3", score=70), job("j4", tier="rejected"),
                    job("j5", notified=True))
    liveness, session, _ = check({f"https://jobs.example/j{n}": FakeResponse(200, LIVE_PAGE) for n in range(1, 6)})
    selected, counts = select_alerts(st, set(st["jobs"]), make_settings(max_alerts_per_run=2), NOW, liveness)
    assert len(selected) == 2 and counts["deferred_by_cap"] == 1
    assert sorted(url for _, url, _ in session.calls if "robots" not in url) == ["https://jobs.example/j1", "https://jobs.example/j2"]
    paused, counts = select_alerts(st, set(st["jobs"]), make_settings(alerts_paused=True), NOW,
                                   lambda rec: pytest.fail("asked while paused"))
    assert paused == [] and counts["paused"] == 3


def test_a_job_its_own_system_listed_this_run_is_not_asked():
    own = [{"source_type": "ats", "source_name": "greenhouse", "method": "api", "last_seen": to_iso(NOW)}]
    earlier = [{"source_type": "ats", "source_name": "greenhouse", "method": "api", "last_seen": to_iso(NOW - timedelta(days=2))}]
    st = jobs_state(job("j1", sources=own), job("j2", sources=earlier, last_seen=to_iso(NOW - timedelta(days=2))))
    liveness, session, _ = check({})  # both addresses answer 404
    selected, counts = select_alerts(st, {"j1"}, make_settings(), NOW, liveness)  # j2 waits from an earlier run
    assert [r["canonical_id"] for r in selected] == ["j1"] and counts["held_closed"] == 1 and "closed" in st["jobs"]["j2"]
    assert "https://jobs.example/j1" not in [url for _, url, _ in session.calls]


def test_a_closed_town_gives_its_place_to_the_same_title_in_the_next_town():
    paris = job("j1", company="Acme", score=90, country="France")
    lyon = job("j2", company="Acme", score=85, country="France")
    st = jobs_state(paris, lyon)
    liveness, _, _ = check({"https://jobs.example/j2": FakeResponse(200, LIVE_PAGE)})
    selected, counts = select_alerts(st, {"j1", "j2"}, make_settings(), NOW, liveness)
    assert [r["canonical_id"] for r in selected] == ["j2"] and counts["same_posting_elsewhere"] == 0 and lyon["notified"] is False


def test_a_closed_posting_is_asked_again_once_its_source_has_listed_it_for_three_more_days():
    rec = job("j1")
    mark_closed(rec, NOW, "HTTP 404")
    rec["last_seen"] = to_iso(NOW + timedelta(days=2))
    assert is_closed(rec) and not is_listed(rec, NOW + timedelta(days=2))
    rec["last_seen"] = to_iso(NOW + timedelta(days=3))
    later = NOW + timedelta(days=3)
    assert not is_closed(rec) and is_listed(rec, later) and alert_block_reason(rec, make_settings(), later) is None
    liveness, _, _ = check({})  # still 404: closed again, from that day
    selected, counts = select_alerts(jobs_state(rec), {"j1"}, make_settings(), later, liveness)
    assert selected == [] and counts["held_closed"] == 1 and rec["closed"]["at"] == to_iso(later)


def live_run(s3, raws, notifier, routes, now=NOW, **settings_kw):
    session = FakeSession(routes)
    settings = make_settings(**{"liveness_check": True, **settings_kw})
    _, report = Pipeline(settings, store=R2Store("b", client=s3), backends=[StaticBackend("feed", raws)], notifier=notifier, now=now,
                         http_session=session, sleep=lambda x: None).run()
    return report, [url for _, url, _ in session.calls]


def two_postings():
    return [gis_raw(), gis_raw(title="GIS Technician", company="Beta", url="https://beta.example/jobs/2",
                               apply_url="https://beta.example/jobs/2", source_job_id="static:2")]


def test_a_run_holds_the_closed_posting_back_counts_it_and_keeps_it_out_of_the_lists():
    s3, notifier = FakeS3(), FakeNotifier()
    routes = {"https://beta.example/jobs/2": FakeResponse(200, LIVE_PAGE)}  # https://acme.example/jobs/1 answers 404
    report, calls = live_run(s3, two_postings(), notifier, routes)
    assert len(notifier.sent) == 1 and "Beta" in notifier.sent[0] and "Acme" not in notifier.sent[0]
    counts = report["counts"]
    assert counts["held_closed"] == 1 and counts["liveness_checked"] == 2 and counts["alerts_sent"] == 1
    manager = StateManager(R2Store("b", client=s3))
    closed = manager.load()["jobs"]["static:1"]
    assert closed["alert_block_reason"] == POSTING_CLOSED and closed["closed"]["why"] == "HTTP 404" and closed["notified"] is False
    assert [e["id"] for e in manager.read_json("state/index.json")["jobs"]] == ["static:2"]
    assert manager.read_json("runs/latest.json")["counts"]["held_closed"] == 1
    # the feed still carries the advert four hours later: no alert, and the page is not asked again
    again = FakeNotifier()
    report, calls = live_run(s3, two_postings(), again, routes, now=NOW + timedelta(hours=4))
    assert again.sent == [] and report["counts"]["blocked_closed"] == 1 and "https://acme.example/jobs/1" not in calls


def test_the_check_can_be_switched_off_and_a_dry_run_asks_nobody(capsys):
    notifier = FakeNotifier()
    report, calls = live_run(FakeS3(), two_postings(), notifier, {}, liveness_check=False)
    assert report["counts"]["alerts_sent"] == 2 and "https://acme.example/jobs/1" not in calls
    report, calls = live_run(FakeS3(), two_postings(), None, {}, dry_run=True)
    assert report["counts"]["alerts_pending"] == 2 and report["counts"]["held_closed"] == 0 and "https://acme.example/jobs/1" not in calls
    report, calls = live_run(FakeS3(), two_postings(), None, {}, dry_run=True, liveness_check_dry_run=True)
    assert report["counts"]["alerts_pending"] == 0 and report["counts"]["held_closed"] == 2
    report, calls = live_run(FakeS3(), two_postings(), FakeNotifier(), {}, liveness_budget_s=0)  # no time at all: nothing is held
    assert report["counts"]["alerts_sent"] == 2 and report["counts"]["liveness_unchecked"] == 2
    capsys.readouterr()


def test_the_check_is_on_unless_the_environment_says_otherwise(monkeypatch):
    from geojobbot.config import Settings, load_settings

    assert Settings().liveness_check is True and Settings().liveness_budget_s == 60 and Settings().liveness_check_dry_run is False
    monkeypatch.setenv("LIVENESS_CHECK", "false")
    monkeypatch.setenv("LIVENESS_BUDGET_SECONDS", "20")
    monkeypatch.setenv("LIVENESS_TIMEOUT_SECONDS", "5")
    loaded = load_settings()
    assert loaded.liveness_check is False and loaded.liveness_budget_s == 20 and loaded.liveness_timeout_s == 5.0


# ------------------------------------------------------------------ 2. can the date be believed?
def test_a_posting_date_in_the_future_or_from_another_decade_is_not_a_posting_date():
    assert plausible_posting_date(NOW - timedelta(days=400), NOW) and plausible_posting_date(NOW + timedelta(days=2), NOW)
    assert not plausible_posting_date(NOW + timedelta(days=2, minutes=1), NOW)
    assert not plausible_posting_date(NOW.replace(year=2014, month=12, day=31), NOW) and plausible_posting_date(NOW.replace(year=2015), NOW)
    assert not plausible_posting_date(None, NOW)


@pytest.mark.parametrize("claimed", [NOW + timedelta(days=30), NOW.replace(year=2099), NOW.replace(year=1970, month=1, day=1)],
                         ids=["next month", "2099", "epoch"])
def test_a_date_the_source_got_wrong_stays_out_of_the_record(claimed):
    st, settings = state(), make_settings()
    process_fused(fuse([raw(posted_at=claimed, posted_at_reliable=True)], st["jobs"], NOW), st, settings, NOW)
    rec = st["jobs"]["greenhouse:1"]
    assert rec["posted_at"] is None and rec["posted_at_reliable"] is False  # handled like a posting that came without a date
    assert alert_block_reason(rec, settings, NOW) is None  # so a date from 1970 does not make an open job stale either
    # the real date, when a source supplies it, is taken
    later = NOW + timedelta(hours=4)
    process_fused(fuse([raw(posted_at=NOW - timedelta(days=3), posted_at_reliable=True)], st["jobs"], later), st, settings, later)
    assert st["jobs"]["greenhouse:1"]["posted_at"] == to_iso(NOW - timedelta(days=3)) and st["jobs"]["greenhouse:1"]["posted_at_reliable"]


def test_a_future_date_does_not_keep_a_job_fresh_forever():
    """Stored before dates were checked: reliable, and a year ahead. An unreliable real date could never replace it, so
    the job read as posted next year for as long as it was listed."""
    st, settings = state(), make_settings()
    process_fused(fuse([raw(posted_at=NOW - timedelta(days=1))], st["jobs"], NOW), st, settings, NOW)
    st["jobs"]["greenhouse:1"].update(posted_at=to_iso(NOW + timedelta(days=365)), posted_at_reliable=True)
    later = NOW + timedelta(hours=4)
    still_wrong = raw(posted_at=NOW + timedelta(days=365), posted_at_reliable=True)
    process_fused(fuse([still_wrong], st["jobs"], later), st, settings, later)
    assert st["jobs"]["greenhouse:1"]["posted_at"] is None and st["jobs"]["greenhouse:1"]["posted_at_reliable"] is False
    much_later = NOW + timedelta(hours=8)  # the board now gives the real date: nothing stands in its way
    process_fused(fuse([raw(posted_at=NOW - timedelta(days=90), posted_at_reliable=True)], st["jobs"], much_later), st, settings, much_later)
    assert st["jobs"]["greenhouse:1"]["posted_at"] == to_iso(NOW - timedelta(days=90))
    assert alert_block_reason(st["jobs"]["greenhouse:1"], settings, much_later) == "STALE_POSTING"


def test_a_job_without_any_date_is_handled_as_before():
    st, settings = state(), make_settings()
    out = process_fused(fuse([raw(posted_at=None, posted_at_reliable=False)], st["jobs"], NOW), st, settings, NOW)
    rec = st["jobs"]["greenhouse:1"]
    assert rec["posted_at"] is None and alert_block_reason(rec, settings, NOW) is None
    assert len(select_alerts(st, out.seen_ids, settings, NOW)[0]) == 1


# ------------------------------------------------------------------ 3. the role the user already dealt with, posted again
def acted_settings(prefs, **kw):
    settings = make_settings(**kw)
    apply_prefs(settings, {**default_prefs(), **prefs})
    return settings


def test_a_repost_of_a_job_the_user_applied_to_or_hid_is_not_alerted_again_and_another_title_there_is():
    prefs = {"applied": {"old:1": {"title": "GIS Analyst", "company": "Acme Mapping Inc.", "at": to_iso(NOW - timedelta(days=30)),
                                   "status": "applied"}},
             "hidden": ["old:2"],
             "hidden_info": {"old:2": {"title": "Cartographer (m/w/d)", "company": "Geodata GmbH", "at": to_iso(NOW - timedelta(days=100))}}}
    st = jobs_state(job("new:1", company="ACME Mapping"),                             # the applied role under a new id
                    job("new:2", company="Acme Mapping", title="Remote Sensing Analyst"),  # another job at that employer
                    job("new:3", company="Geodata", title="Cartographer"),            # the hidden role, reposted
                    job("new:4", company="Other Mapping"))                           # the same title somewhere else
    selected, counts = select_alerts(st, set(st["jobs"]), acted_settings(prefs), NOW)
    assert sorted(r["canonical_id"] for r in selected) == ["new:2", "new:4"] and counts["repost_of_acted_on"] == 2
    assert st["jobs"]["new:1"]["notified"] is False  # skipped, not marked: it still shows in /jobs


def test_the_repost_rule_forgets_after_120_days_follows_unhide_and_spares_a_watched_employer():
    def selected_ids(prefs, **kw):
        st = jobs_state(job("new:1", company="Acme Mapping"))
        return [r["canonical_id"] for r in select_alerts(st, {"new:1"}, acted_settings(prefs, **kw), NOW)[0]]

    def applied(days):
        return {"applied": {"old:1": {"title": "GIS Analyst", "company": "Acme Mapping", "at": to_iso(NOW - timedelta(days=days))}}}

    hidden_info = {"old:2": {"title": "GIS Analyst", "company": "Acme Mapping", "at": to_iso(NOW - timedelta(days=5))}}
    assert selected_ids(applied(119)) == [] and selected_ids(applied(121)) == ["new:1"]
    assert selected_ids({"hidden": ["old:2"], "hidden_info": hidden_info}) == []
    assert selected_ids({"hidden": [], "hidden_info": hidden_info}) == ["new:1"]  # a snapshot left behind after /unhide
    assert selected_ids({"applied": {"old:1": {"title": "GIS Analyst", "company": "Acme Mapping"}}}) == ["new:1"]  # no date: no rule
    assert selected_ids({"applied": {"old:1": {"title": "GIS Analyst", "company": None, "at": to_iso(NOW)}}}) == ["new:1"]
    assert selected_ids({**applied(10), "watch": [{"name": "Acme Mapping"}]}) == ["new:1"]


# ------------------------------------------------------------------ 4. what changed
def test_why_shows_the_last_recorded_change_and_the_state_of_the_job():
    changes = [{"at": "2026-09-01T08:00:00Z", "fields": ["title"]}, {"at": "2026-09-14T08:00:00Z", "fields": ["location_raw", "salary"]}]
    jobs = [stored_job("a:1", "GIS Analyst", changes=changes, last_seen=to_iso(NOW), first_seen=to_iso(NOW - timedelta(days=20))),
            stored_job("a:2", "LiDAR Technician", last_seen=to_iso(NOW), first_seen=to_iso(NOW)),
            stored_job("a:3", "Cartographer", last_seen=to_iso(NOW), closed={"at": to_iso(NOW), "why": "HTTP 404"}),
            stored_job("a:4", "Driver", tier="rejected", score=10, last_seen=to_iso(NOW))]
    proc, _, _, _ = setup([], jobs)
    changed, new, closed, rejected = (proc.cmd_why(job_code(f"a:{n}"))[0] for n in range(1, 5))
    assert "Changed 2026-09-14: location, salary" in changed and "Score 80/100 · high · updated" in changed
    assert "Score 80/100 · high · new" in new and "Changed" not in new
    assert "Score 80/100 · high · closed" in closed and "Posting closed, checked 2026-09-16: HTTP 404" in closed
    assert "Score 10/100 · rejected\n" in rejected  # the state is the tier: said once
    assert "Cartographer" not in proc.cmd_jobs("")[0] and "LiDAR Technician" in proc.cmd_jobs("")[0]  # a closed job is not listed as open


def test_recording_a_change_does_not_alert_again():
    st, settings = state(), make_settings()
    out = process_fused(fuse([raw()], st["jobs"], NOW), st, settings, NOW)
    (sent,) = select_alerts(st, out.seen_ids, settings, NOW)[0]
    sent.update(notified=True)
    later = NOW + timedelta(hours=4)
    out = process_fused(fuse([raw(salary="CAD 90k", location_raw="Ottawa, Canada")], st["jobs"], later), st, settings, later)
    rec = st["jobs"]["greenhouse:1"]
    assert last_change(rec) == (later, ["location", "salary", "remote work"]) and rec["pending_update_alert"] is False
    assert select_alerts(st, out.seen_ids, settings, later)[0] == [] and settings.alert_on_changes is False
    assert last_change({"changes": []}) is None and last_change({}) is None


# ------------------------------------------------------------------ 5. the one state of a job
def test_lifecycle_names_one_state_and_the_earlier_one_wins():
    settings = make_settings()
    days = lambda n: to_iso(NOW - timedelta(days=n))  # noqa: E731
    new = {"first_seen": to_iso(NOW), "last_seen": to_iso(NOW)}
    changed = {"changes": [{"at": days(2), "fields": ["salary"]}]}
    stale = {"posted_at": days(40), "posted_at_reliable": True}
    gone = {"last_seen": days(6)}
    closed = {"closed": {"at": days(1), "why": "HTTP 404"}}
    rejected = {"tier": "rejected"}
    cases = [
        ("open", {}),
        ("new", new),
        ("open", {"first_seen": days(2), "last_seen": days(2)}),  # seen once, but not in this run
        ("updated", changed),
        ("open", {"changes": [{"at": days(8), "fields": ["salary"]}]}),
        ("expired", stale),
        ("expired", {"deadline": (NOW - timedelta(days=1)).date().isoformat()}),
        ("gone", gone),
        ("closed", closed),
        ("rejected", rejected),
        # precedence: rejected, closed, gone, expired, new, updated, open
        ("rejected", {**new, **changed, **stale, **gone, **closed, **rejected}),
        ("closed", {**changed, **stale, **gone, **closed}),
        ("gone", {**changed, **stale, **gone}),
        ("expired", {**changed, **stale}),
        ("expired", {**new, **stale}),
        ("new", {**new, **changed}),
    ]
    for expected, facts in cases:
        rec = job("j1", **facts)
        before = dict(rec)
        assert lifecycle(rec, NOW, settings) == expected, facts
        assert rec == before  # derived: nothing is written on the record


def test_the_index_carries_the_state_and_no_closed_job():
    jobs = {"a:1": job("a:1", first_seen=to_iso(NOW)), "a:2": job("a:2"), "a:3": job("a:3", closed={"at": to_iso(NOW), "why": "HTTP 410"}),
            "a:4": job("a:4", tier="rejected", score=40, rejection_reasons=["LOW_SCORE"])}
    index = build_index({"jobs": jobs}, make_settings(), {"counts": {}}, NOW, "help")
    assert {e["id"]: e["lc"] for e in index["jobs"]} == {"a:1": "new", "a:2": "open", "a:4": "rejected"}
