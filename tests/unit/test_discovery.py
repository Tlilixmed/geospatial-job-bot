"""Discovery steered to the candidate's specialisations: search terms whose titles carry no "GIS", and mining and
exploration employers among the prospects."""
from geojobbot.insights.prospects import collect_targets
from geojobbot.scrapers.aggregators import WorkableSearchBackend
from geojobbot.scrapers.feeds import JobSpyBackend
from geojobbot.scrapers.official import FranceTravailBackend, JobBankBackend
from geojobbot.scrapers.search import build_queries


def test_the_rotating_sources_search_for_the_specialisations_too():
    assert {"Mineral Tenure", "Land Information Analyst", "Geodatabase", "Smallworld GIS"} <= set(JobSpyBackend.terms)
    assert ("en", "mineral tenure") in JobBankBackend.terms and ("en", "land information") in JobBankBackend.terms
    assert "Smallworld" in FranceTravailBackend.terms and "mineral tenure" in WorkableSearchBackend.terms
    assert len(JobSpyBackend.terms) == len(set(JobSpyBackend.terms))  # a repeated term would waste a slot of the rotation
    queries = build_queries([])
    assert '"Mineral Tenure Analyst" job' in queries and '"GIS" "mineral exploration" job opening' in queries


def test_mining_employers_on_a_sponsor_register_are_prospects_after_the_geospatial_names():
    registers = {"uk": {
        "summit geomatics": {"n": "Summit Geomatics Ltd"},
        "northern exploration": {"n": "Northern Exploration plc"},
        "acme mining": {"n": "Acme Mining Ltd"},
        "highland gold": {"n": "Highland Gold Ltd"},
        "insight data mining": {"n": "Insight Data Mining Ltd"},       # another trade
        "gold coast tours": {"n": "Gold Coast Tours Ltd"},
        "north sea oil exploration": {"n": "North Sea Oil Exploration Ltd"},
        "golden dragon restaurant": {"n": "Golden Dragon Restaurant"},
        "smith and sons": {"n": "Smith and Sons Ltd"},
    }}
    targets = collect_targets({}, {"registers": registers}, [])
    kinds = {t["name"]: t["kind"] for t in targets}
    assert kinds == {"Summit Geomatics Ltd": "register", "Northern Exploration plc": "sector", "Acme Mining Ltd": "sector",
                     "Highland Gold Ltd": "sector"}
    assert targets[0]["name"] == "Summit Geomatics Ltd"  # a geospatial name is looked up before any sector name
    assert "mining or exploration employer" in next(t["why"] for t in targets if t["name"] == "Acme Mining Ltd")
