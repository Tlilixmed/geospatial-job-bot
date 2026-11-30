"""What the scorer says about a job besides its score (kind of job, confidence, eligibility) is kept on accepted jobs,
shown in /why and published in the index; and the candidate's facts reach the matcher from the settings."""
from conftest import make_settings

from geojobbot.ai.review import decisions_note
from geojobbot.core import jobs
from geojobbot.core.index import _entry
from geojobbot.matching import matcher as M
from geojobbot.matching.profile import MatchConfig

FILL = " You will join a friendly team, attend weekly meetings and help colleagues with reports and daily office duties." * 3
TEXT = "Map mineral claims and tenements in ArcGIS Pro and QGIS, check land status and claim overlaps. We sponsor work permits." + FILL


def test_labels_are_kept_for_accepted_jobs_only():
    accepted = M.score_job("GIS Analyst", TEXT, {"country": "Canada"}, MatchConfig())
    assert jobs.result_labels(accepted) == {"category": "Mining & land GIS", "confidence": "high",
                                            "eligibility": "on site in Canada · sponsorship offered"}
    rejected = M.score_job("Accountant", "Prepare invoices." + FILL, {}, MatchConfig())
    assert rejected.tier == "rejected" and jobs.result_labels(rejected) == {}  # most of the state: nothing to store


def test_a_rescored_job_gets_its_labels_and_the_new_rules_version():
    rec = {"title": "GIS Analyst", "location_raw": "Vancouver, BC, Canada", "country": "Canada", "rules": 6}
    jobs.rescore_stored(rec, TEXT, MatchConfig())
    assert rec["rules"] == jobs.SCORER_VERSION == 7  # the rules changed on 2026-11-30: kept texts are scored again once
    assert rec["labels"]["category"] == "Mining & land GIS" and rec["labels"]["eligibility"].startswith("on site in Canada")


def test_the_index_carries_the_labels_for_the_worker():
    rec = {"canonical_id": "x:1", "title": "GIS Analyst", "tier": "high", "score": 80, "score_breakdown": {},
           "labels": {"category": "LiDAR & 3D data", "confidence": "high", "eligibility": "remote in Europe · right to work not stated"}}
    assert _entry("x:1", rec, None, make_settings())["lb"] == rec["labels"]
    assert "lb" not in _entry("x:2", {**rec, "labels": {}}, None, make_settings())


def test_the_settings_languages_and_years_reach_the_matcher():
    cfg = make_settings(my_languages=["German", "English"], my_experience_years=6).match_config()
    assert cfg.languages == ["German", "English"] and cfg.my_years == 6
    german = "Maintain the geodatabase in ArcGIS Pro and QGIS. Fluent German is required." + FILL
    assert M.score_job("GIS Analyst", german, {}, cfg).rejection_reasons == []
    assert M.score_job("GIS Analyst", german, {}, make_settings().match_config()).rejection_reasons == ["LANGUAGE_REQUIRED"]


def test_the_ai_is_not_told_that_a_job_hidden_for_its_place_was_a_poor_fit():
    prefs = {"applied": {}, "hidden_info": {
        "a": {"title": "Sales Representative", "company": "Acme", "at": "2026-11-01"},
        "b": {"title": "GIS Analyst", "company": "Far Away Ltd", "at": "2026-11-02", "reason": "location"},
        "c": {"title": "Principal GIS Consultant", "company": "Big Co", "at": "2026-11-03", "reason": "level"},
        "d": {"title": "Marine Biologist", "company": "Sea Lab", "at": "2026-11-04", "reason": "field"},
    }}
    note = decisions_note(prefs)
    assert "Sales Representative" in note and "Marine Biologist" in note
    assert "Far Away" not in note and "Principal GIS Consultant" not in note


def test_why_shows_the_kind_of_job_the_eligibility_and_a_country_with_no_route_on_file():
    from conftest import NOW
    from test_commands import job as stored_job
    from test_commands import setup

    from geojobbot.utils.dates import to_iso
    from geojobbot.utils.text import job_code

    labels = {"category": "Utility & network GIS", "confidence": "low", "eligibility": "on site in Belgium · right to work not stated"}
    stored = [stored_job("a:1", "Network Data Technician", last_seen=to_iso(NOW), labels=labels, country="Belgium",
                         score_breakdown={"title": 28, "tech": 19, "seniority": -8}),
              stored_job("a:2", "GIS Analyst", last_seen=to_iso(NOW), country="Tunisia")]
    proc, _, _, _ = setup([], stored)
    why = proc.cmd_why(job_code("a:1"))[0]
    assert "Utility &amp; network GIS · confidence low" in why and "📍 on site in Belgium · right to work not stated" in why
    assert "level in the title -8" in why
    assert "No visa route on file for Belgium" in why
    plain = proc.cmd_why(job_code("a:2"))[0]
    assert "confidence" not in plain and "No visa route" not in plain  # an older record, and a job at home
