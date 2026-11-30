"""The candidate profile file (config/profile.toml) and its loader (geojobbot/matching/candidate.py)."""
import pytest

from geojobbot.ai.review import DEFAULT_PROFILE
from geojobbot.config import Settings
from geojobbot.matching import candidate
from geojobbot.matching import profile as P

GOOD = '''
[candidate]
headline = "Geomatics engineer"
experience_years = 4
languages = ["French", "English"]
summary = "Builds geodatabases."

[[skills]]
name = "QGIS"
level = "professional"
evidence = "Digitization project."

[[skills]]
name = "FME"
level = "developing"
evidence = "A first workspace."

[[skills]]
name = "PostGIS"
level = "interest"

[[skills]]
name = "JavaScript"
label = "JavaScript for web maps"
level = "project"
matcher = false
evidence = "Portfolio site."
'''


def write(tmp_path, text):
    path = tmp_path / "profile.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_shipped_profile_loads_and_names_only_skills_the_matcher_knows():
    me = candidate.load(candidate.DEFAULT_FILE)
    known = {t.canonical for t in P.TECH_SKILLS}
    assert [s.name for s in me.skills if s.matcher and s.name not in known] == []  # a typo here would silently score nothing
    assert [s.name for s in me.skills if not s.matcher and s.name in known] == []  # a known skill must not be hidden from the scorer
    assert all(s.evidence for s in me.skills if s.owned)
    assert me.experience_years == 3 and set(me.languages) == {"Arabic", "French", "English"}
    assert [row["employer"] for row in me.experience if not row["end"]] == ["Eagleprojects Tunisia", "Freelance"]


def test_levels_follow_the_evidence_and_the_candidates_own_answers():
    me = P.CANDIDATE
    assert me.level_of("ArcGIS Pro") == me.level_of("TerraScan") == me.level_of("Smallworld") == "professional"
    assert me.level_of("ArcMap") == "professional"  # "advanced", stated 2026-11-30
    assert me.level_of("PyQGIS") == "project"       # one plugin
    assert {me.level_of(n) for n in ("ArcPy", "FME", "PostGIS", "Civil 3D / Covadis", "GNSS field surveying")} == {"developing"}
    assert me.level_of("Google Earth Engine") == "unknown"  # never claimed: no evidence anywhere


def test_the_scorer_takes_its_skills_and_years_from_the_file():
    assert P.CANDIDATE_SKILLS == P.CANDIDATE.owned() and P.CANDIDATE_YEARS == P.CANDIDATE.experience_years
    assert {"ArcGIS Pro", "QGIS", "Arcade", "PyQGIS", "Web mapping libraries"} <= set(P.CANDIDATE_SKILLS)
    assert not {"JavaScript", "Civil 3D / Covadis", "GNSS field surveying"} & set(P.CANDIDATE_SKILLS)  # told to the AI only
    s = Settings()
    assert s.my_experience_years == P.CANDIDATE.experience_years and s.my_languages == list(P.CANDIDATE.languages)
    assert P.MatchConfig().my_years == P.CANDIDATE.experience_years


def test_owned_counts_every_level_with_practice_and_leaves_out_interest(tmp_path):
    me = candidate.load(write(tmp_path, GOOD))
    assert me.owned() == ["QGIS", "FME"]  # not PostGIS (interest), not JavaScript (no matcher term)
    assert me.level_of("qgis") == "professional" and me.level_of("PostGIS") == "interest" and me.level_of("Rust") == "unknown"
    assert me.experience_years == 4 and me.languages == ("French", "English")


def test_the_ai_reads_the_same_file_with_the_levels_spelled_out(tmp_path):
    text = candidate.load(write(tmp_path, GOOD)).ai_text()
    assert text.startswith("Geomatics engineer, about 4 years of experience. Builds geodatabases.")
    assert "Professional experience with: QGIS." in text
    assert "Used in own projects or alongside other work: JavaScript for web maps." in text  # the label, not the bare name
    assert "First experience only, not a strength: FME." in text
    assert "PostGIS" not in text  # an interest is not a skill
    assert "Speaks French, English." in text
    assert DEFAULT_PROFILE == P.CANDIDATE.ai_text()
    assert "First experience only, not a strength: ArcPy, FME, PostGIS" in DEFAULT_PROFILE
    assert "mineral tenure" in DEFAULT_PROFILE and "landman" in DEFAULT_PROFILE


def test_profile_file_can_be_replaced_through_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("PROFILE_FILE", str(write(tmp_path, GOOD)))
    assert candidate.load().experience_years == 4


@pytest.mark.parametrize("change, message", [
    (("[candidate]", "[person]"), "no \\[candidate\\] table"),
    (("experience_years = 4", 'experience_years = "four"'), "experience_years"),
    (("experience_years = 4", "experience_years = true"), "experience_years"),
    (('languages = ["French", "English"]', 'languages = "French"'), "languages"),
    (('level = "professional"', 'level = "expert"'), "level 'expert' is not one of"),
    (('name = "FME"', 'name = "qgis"'), "listed twice"),
    (('evidence = "Digitization project."', ""), "needs evidence"),  # a claimed level without its evidence
    (("matcher = false", 'matcher = "no"'), "matcher must be true or false"),
    (('headline = "Geomatics engineer"', 'headline = ""'), "headline"),
])
def test_a_malformed_profile_is_an_error_never_an_empty_candidate(tmp_path, change, message):
    old, new = change
    assert old in GOOD
    with pytest.raises(ValueError, match=message):
        candidate.load(write(tmp_path, GOOD.replace(old, new)))


def test_a_profile_with_nothing_to_score_is_an_error(tmp_path):
    only_interest = GOOD.replace('level = "professional"', 'level = "interest"').replace('level = "developing"', 'level = "unknown"')
    with pytest.raises(ValueError, match="no skill the scorer can count"):
        candidate.load(write(tmp_path, only_interest))
    with pytest.raises(OSError):
        candidate.load(tmp_path / "missing.toml")
