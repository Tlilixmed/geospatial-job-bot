"""The labelled postings (tests/eval/jobs.toml) and the harness that measures the matcher on them.

`test_the_matcher_on_the_labelled_set` is a ratchet. It records exactly which postings the rules get wrong today. A rule
change that fixes one, or breaks another, fails here until the two lists below are updated: every change to the matcher
is then judged on all the postings, and the lists show what is still wrong.
"""
from datetime import datetime, timezone

import pytest
from conftest import make_settings

from geojobbot import evaluation as E
from geojobbot.main import main

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)

# Postings that should alert and do not. Until 2026-11-30 there were five, all under a generic title or one the rules
# did not read as geospatial ("Exploration Data Analyst", "Geodatabase Administrator", "Network Data Technician"...): a
# generic title over geospatial work in the candidate's own tools is now lifted by the body.
KNOWN_MISSED: set[str] = set()
# Postings that must not alert and do. Until 2026-11-30 there were four: a required language, a professional licence, a
# doctorate and a .NET product role, none of which the rules read.
KNOWN_FALSE_ALERTS: set[str] = set()
BRIEF_TYPES = {"mining_gis", "gis_analyst", "land_information", "gis_automation", "survey_mapping", "lidar_advanced",
               "software_incidental", "location_inaccessible", "remote_restricted", "expired"}


def run_set():
    cases, overrides = E.load_cases()
    return E.evaluate(cases, make_settings(), NOW, overrides)


def test_the_labelled_set_is_well_formed():
    cases, overrides = E.load_cases()
    assert len(cases) >= 50 and BRIEF_TYPES <= {c.type for c in cases}
    assert [c.id for c in cases if len(c.description) < 300] == []  # shorter texts are scored as "title only"
    assert [c.id for c in cases if c.reason and c.grade != 0] == []
    assert min(sum(c.grade == g for c in cases) for g in (0, 3)) >= 15  # enough of both ends to mean something
    assert overrides["accepted_remote_scopes"][0] == "Worldwide"


def test_the_matcher_on_the_labelled_set():
    outcomes = run_set()
    s = E.summarize(outcomes)
    assert set(s["false_negatives"]) == KNOWN_MISSED, "a rule change fixed or broke a posting: update KNOWN_MISSED"
    assert set(s["false_positives"]) == KNOWN_FALSE_ALERTS, "a rule change fixed or broke a posting: update KNOWN_FALSE_ALERTS"
    assert s["wrong_reason"] == []  # every rejection with a stated reason is given for that reason
    # measured on 2026-11-30: precision and recall 100%, ranking 90% (87%, 83% and 77% before the rules of that day).
    # These postings were written by the person who wrote the rules, so the level says the rules do what was meant,
    # not how they do on postings nobody has seen: tests/eval/holdout.toml is the set for that.
    assert s["precision"] >= 0.97 and s["recall"] >= 0.97 and s["ranking"] >= 0.88 and s["high_precision"] >= 0.97


def test_the_owners_decisions_hold():
    by_id = {o.case.id: o for o in run_set()}
    for cid in ("landman", "land-administrator-mining", "lease-records-analyst"):  # land-title work without GIS: not wanted
        assert not by_id[cid].accepted
    for cid in ("gis-analyst-remote-emea", "gis-automation-developer", "web-gis-developer-light"):  # regional remote counts
        assert by_id[cid].accepted and by_id[cid].breakdown["location"] == 5
    assert by_id["mineral-tenure-analyst"].accepted and by_id["land-information-analyst"].accepted


def test_an_old_posting_does_not_alert_however_well_it_matches():
    by_id = {o.case.id: o for o in run_set()}
    for cid in ("gis-analyst-stale-feed", "lidar-technician-stale-ats"):
        o = by_id[cid]
        assert o.tier in ("high", "possible") and not o.accepted and o.reasons == ["STALE_POSTING"] and o.rank == -1
    fresh = E.Case(id="fresh", title="GIS Analyst", grade=3, description=by_id["gis-analyst-stale-feed"].case.description,
                   location="Montreal, QC, Canada", posted_days_ago=3, source_type="feed")
    assert E.judge(fresh, make_settings(), NOW).accepted
    # the employer's own system keeps a job open longer than a feed does: 30 days is stale on a feed only
    month = {"title": "GIS Analyst", "grade": 3, "description": fresh.description, "posted_days_ago": 30}
    assert not E.judge(E.Case(id="feed", source_type="feed", **month), make_settings(), NOW).accepted
    assert E.judge(E.Case(id="ats", source_type="ats", **month), make_settings(), NOW).accepted


def outcome(cid, grade, score, tier, reason="", reasons=()):
    accepted = tier in ("high", "possible")
    return E.Outcome(E.Case(id=cid, title=cid, grade=grade, reason=reason), score, tier, accepted, list(reasons))


def test_the_measures_are_what_their_names_say():
    outcomes = [
        outcome("ideal-high", 3, 90, "high"),
        outcome("ideal-possible", 3, 60, "possible"),
        outcome("good-missed", 2, 40, "rejected", reasons=["LOW_SCORE"]),
        outcome("marginal", 1, 65, "possible"),
        outcome("bad-alerted", 0, 75, "high"),
        outcome("bad-rejected", 0, 80, "rejected", reason="EXPERIENCE_GAP", reasons=["EXPERIENCE_GAP"]),
        outcome("bad-by-accident", 0, 30, "rejected", reason="WORK_AUTHORIZATION_REQUIRED", reasons=["LOW_SCORE"]),
    ]
    s = E.summarize(outcomes)
    assert (s["cases"], s["relevant"], s["unwanted"]) == (7, 3, 3)
    assert s["precision"] == round(2 / 3, 3)       # two good alerts, one bad one; the marginal posting is not counted
    assert s["recall"] == round(2 / 3, 3)          # two of the three that should alert do
    assert s["high_precision"] == 0.5              # of the two High matches, one should not be there
    assert s["ideal_as_high"] == 0.5
    assert s["false_negatives"] == ["good-missed"] and s["false_positives"] == ["bad-alerted"]
    assert s["wrong_reason"] == ["bad-by-accident"]
    # a rejected posting ranks below every alert whatever its score: "bad-rejected" (80) is below "ideal-possible" (60)
    by_id = {o.case.id: o for o in outcomes}
    assert by_id["bad-rejected"].rank == -1 < by_id["ideal-possible"].rank
    assert 0 < s["ranking"] < 1
    assert E.summarize([outcome("only", 3, 90, "high")])["precision"] == 1.0
    assert E.summarize([outcome("only", 1, 90, "high")])["precision"] is None  # nothing to measure is not 0%


def test_the_report_names_what_is_wrong():
    text = E.format_report(run_set(), verbose=True)
    assert "Precision" in text and "Recall" in text and "Ranking" in text
    assert "STALE_POSTING" in text and "LICENCE_REQUIRED" in text  # the verbose list shows why each rejected posting was rejected
    wrong = E.format_report([
        outcome("geodatabase-administrator", 3, 24, "rejected", reasons=["NO_RELEVANT_TITLE"]),
        outcome("licensed-surveyor", 0, 65, "possible"),
        outcome("by-accident", 0, 30, "rejected", reason="WORK_AUTHORIZATION_REQUIRED", reasons=["LOW_SCORE"]),
    ])
    assert "Missed (should alert, does not)" in wrong and "geodatabase-administrator" in wrong and "NO_RELEVANT_TITLE" in wrong
    assert "Wrongly alerted (must not alert, does)" in wrong and "licensed-surveyor" in wrong
    assert "Rejected, but not for the expected reason" in wrong and "expected WORK_AUTHORIZATION_REQUIRED" in wrong


@pytest.mark.parametrize("text, message", [
    ('[[job]]\nid = "a"\ntitle = "GIS Analyst"\ngrade = 3\n[[job]]\nid = "a"\ntitle = "GIS Analyst"\ngrade = 3\n', "repeated id"),
    ('[[job]]\nid = "a"\ntitle = "GIS Analyst"\ngrade = 4\n', "grade 4"),
    ('[[job]]\nid = "a"\ntitle = " "\ngrade = 3\n', "no title"),
    ('[settings]\naccepted_remote_scopes = []\n', "no \\[\\[job\\]\\] entries"),
    ('[settings]\nstrict_location = true\n[[job]]\nid = "a"\ntitle = "GIS Analyst"\ngrade = 3\n', "does not take strict_location"),
])
def test_a_malformed_set_is_an_error_not_a_shorter_list(tmp_path, text, message):
    path = tmp_path / "jobs.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        E.load_cases(path)


def test_real_cases_come_from_the_owners_own_decisions():
    jobs = {
        "applied-1": {"title": "GIS Analyst", "location_raw": "Lyon, France", "country": "France", "city": "Lyon"},
        "hidden-1": {"title": "Senior Backend Developer", "location_raw": "Berlin", "country": "Germany"},
        "both": {"title": "LiDAR Technician", "location_raw": "Remote", "remote": True},
        "no-text": {"title": "Cartographer"},
    }
    prefs = {"hidden": ["hidden-1", "both", "no-text", "pruned"], "applied": {"applied-1": {}, "both": {}}}
    texts = {"applied-1": "Maintain the geodatabase in ArcGIS Pro. " * 10, "hidden-1": "Java microservices. " * 20,
             "both": "Classify LiDAR point clouds in TerraScan. " * 10}
    cases, skipped = E.real_cases(jobs, prefs, texts)
    assert skipped == 2  # one job without kept text, one already pruned from the state
    grades = {c.id: c.grade for c in cases}
    assert grades == {"applied-1": 3, "hidden-1": 0, "both": 3}  # applying outweighs an earlier hide
    applied = next(c for c in cases if c.id == "applied-1")
    assert applied.location_dict["country"] == "France" and applied.location_dict["raw"] == "Lyon, France"
    outcomes = E.evaluate(cases, make_settings(), NOW)
    assert {o.case.id: o.accepted for o in outcomes} == {"applied-1": True, "hidden-1": False, "both": True}


def test_the_command_prints_the_report(capsys, tmp_path):
    assert main(["evaluate"]) == 0
    out = capsys.readouterr().out
    assert "postings:" in out and "Precision" in out and "Ranking" in out
    assert main(["evaluate", "--file", str(tmp_path / "missing.toml")]) == 1  # a missing file is said, not skipped


HOLDOUT = E.DEFAULT_FILE.with_name("holdout.toml")


def test_the_matcher_on_the_hold_out_set():
    """Postings by an author who never saw the rules. The first, blind run scored precision 90%, recall 94%, ranking 81%
    and found three mistakes, fixed since: the set now guards those fixes, and no longer measures blind."""
    cases, overrides = E.load_cases(HOLDOUT)
    assert len(cases) == 40 and min(len(c.description) for c in cases) >= 600  # real postings' length, boilerplate and all
    s = E.summarize(E.evaluate(cases, make_settings(), NOW, overrides))
    assert s["false_negatives"] == [], "a rule change lost a posting that should alert"
    assert s["false_positives"] == [], "a rule change lets through a posting that must not alert"
    assert s["ranking"] >= 0.85 and s["ideal_as_high"] >= 0.9
