"""Where a job is and who may take it: location strings the parser used to misread, remote jobs open to one country's
residents, relocation help, the one-line eligibility label, and the country whose visa rules decide."""
import pytest

from geojobbot.insights import visa
from geojobbot.matching import matcher as M
from geojobbot.matching.profile import MatchConfig
from geojobbot.utils.location import parse_location

CFG = MatchConfig()
FILL = " You will join a friendly team, attend weekly meetings and help colleagues with reports and daily office duties." * 3


@pytest.mark.parametrize("raw, country, region", [
    ("Kalgoorlie, WA", "Australia", "Western Australia"),      # a mining town, not Washington state
    ("Roxby Downs, SA", "Australia", "South Australia"),       # not Saudi Arabia
    ("Darwin, NT", "Australia", "Northern Territory"),         # not Canada's Northwest Territories
    ("Perth, WA", "Australia", "Western Australia"),
    ("Mount Isa, QLD", "Australia", "Queensland"),
    ("Seattle, WA", "United States", "Washington"),            # the code alone still means the US state
    ("Vancouver, WA", "United States", "Washington"),
    ("Yellowknife, NT", "Canada", "Northwest Territories"),
    ("Riyadh, SA", "Saudi Arabia", None),
])
def test_two_letter_codes_shared_by_australia_are_read_from_the_town(raw, country, region):
    loc = parse_location(raw)
    assert (loc.country, loc.region) == (country, region)


def test_a_later_segment_names_the_place_when_the_first_only_says_remote():
    loc = parse_location("Remote; Denver, CO")
    assert (loc.remote, loc.country, loc.region, loc.remote_scope) == (True, "United States", "Colorado", "United States")
    assert parse_location("Remote").country is None and parse_location("Remote").remote_scope is None  # worldwide is never inferred
    assert parse_location("Lyon, France; Paris, France").city == "Lyon"                                # a place in the first part still wins


@pytest.mark.parametrize("raw, mode, remote", [
    ("Télétravail partiel - Paris", "hybrid", False),
    ("Partially remote, Lyon", "hybrid", False),
    ("Remote 2 days a week - Brussels", "hybrid", False),
    ("Télétravail possible, Nantes", "hybrid", False),
    ("Télétravail - France", "remote", True),
    ("Fully remote", "remote", True),
])
def test_partial_telework_is_a_hybrid_job_not_a_remote_one(raw, mode, remote):
    loc = parse_location(raw)
    assert (loc.work_mode, loc.remote) == (mode, remote)


@pytest.mark.parametrize("location, sentence, required", [
    ("Remote", "Fully remote role. Candidates must reside in the United States.", True),
    ("Remote", "This remote role is open only to candidates based in Canada.", True),
    ("Remote - Europe", "You must be based in Europe.", True),             # the owner's rule: a region counts unless the posting restricts it
    ("Remote - Worldwide", "US-based candidates only.", True),
    ("Remote", "Remote within the UK only.", True),
    ("Remote", "Only applicants residing in Australia will be considered.", True),
    ("Remote", "Vous devez résider en France.", True),
    # not a restriction on who may apply
    ("Remote", "You do not need to be based in the UK.", False),
    ("Remote", "Our team is based in Canada and Germany.", False),
    ("Remote - Europe", "The team is distributed across Europe and Africa.", False),
    ("Remote", "You must be authorized to work in your country of residence.", False),
    # an on-site job: where you would live says nothing about the right to work there
    ("Paris, France", "You must be based in France and come to the office twice a week.", False),
    ("Calgary, AB, Canada", "The successful candidate must reside in Canada within three months of the offer.", False),
])
def test_a_remote_job_for_one_countrys_residents_cannot_be_done_from_another(location, sentence, required):
    assert M.work_authorization(sentence, parse_location(location).to_dict(), CFG)[0] is required


def test_a_residents_only_remote_job_is_rejected_and_tunisia_is_never_abroad():
    text = "Maintain the geodatabase in ArcGIS Pro and QGIS and produce maps. Candidates must reside in the United States." + FILL
    assert "WORK_AUTHORIZATION_REQUIRED" in M.score_job("GIS Analyst", text, parse_location("Remote").to_dict(), CFG).rejection_reasons
    home = "Maintain the geodatabase in ArcGIS Pro and QGIS and produce maps. Candidates must reside in Tunisia." + FILL
    assert M.score_job("GIS Analyst", home, parse_location("Remote - Tunisia").to_dict(), CFG).rejection_reasons == []


@pytest.mark.parametrize("sentence, offered", [
    ("Relocation assistance is provided for the right candidate.", True),
    ("We offer a relocation package and visa support.", True),
    ("Aide à la mobilité et prime d'installation.", True),
    ("Relocation assistance is not available for this role.", False),
    ("No relocation assistance.", False),
    ("The office relocation is planned for next year.", False),
])
def test_relocation_help_is_reported_and_is_not_sponsorship(sentence, offered):
    assert M.relocation_offered(sentence) is offered
    result = M.score_job("GIS Analyst", "Maintain the geodatabase in ArcGIS Pro. " + sentence + FILL, parse_location("Lyon, France").to_dict(), CFG)
    assert ("Relocation help offered" in result.why_matched) is offered
    if "visa support" not in sentence:
        assert M.SPONSORSHIP_EVIDENCE not in result.why_matched  # help with the move is not a visa


@pytest.mark.parametrize("location, text, label", [
    ("Remote - Worldwide", "Work from anywhere.", "remote worldwide · right to work not stated"),
    ("Remote - Europe", "A distributed team.", "remote in Europe · right to work not stated"),
    ("Remote - United States", "Must be authorized to work in the United States.", "remote in United States · existing right to work required"),
    ("Remote", "A distributed team.", "remote, scope not stated · right to work not stated"),
    ("Hybrid - Lyon, France", "Two days in the office.", "hybrid in France · right to work not stated"),
    ("Vancouver, BC, Canada", "We sponsor work permits for the right candidate.", "on site in Canada · sponsorship offered"),
    ("London, United Kingdom", "Relocation assistance is provided.", "on site in United Kingdom · right to work not stated · relocation help offered"),
    ("Tunis, Tunisia", "Join our Tunis office.", "on site in Tunisia · no work permit needed"),
    ("", "A posting with no place.", "right to work not stated"),
])
def test_the_eligibility_line_says_where_and_on_what_terms(location, text, label):
    result = M.score_job("GIS Analyst", "Maintain the geodatabase in ArcGIS Pro. " + text + FILL, parse_location(location).to_dict(), CFG)
    assert result.eligibility == label


class S:
    home_countries = ["Tunisia"]
    my_languages = ["Arabic", "French", "English"]
    visa_penalty = 12


def test_a_remote_job_limited_to_one_country_is_judged_by_that_countrys_rules():
    rules = visa.load_rules()
    us_only = {"title": "GIS Analyst", "remote": True, "remote_scope": "United States", "country": None}
    assert visa.route_country(us_only, rules) == "United States"
    assert visa.assess(us_only, S, rules)["verdict"] == "hard"            # it used to pass with no check at all
    assert visa.route_country({"remote": True, "remote_scope": "Europe"}, rules) is None  # a region names no single country
    assert visa.assess({"title": "GIS Analyst", "remote": True, "remote_scope": "Europe"}, S, rules) is None
    assert visa.route_country({"remote": False, "remote_scope": "United States"}, rules) is None
    anywhere = {"title": "GIS Analyst", "remote": True, "remote_scope": "Worldwide", "country": "United States"}
    assert visa.assess(anywhere, S, rules) is None                        # work from anywhere: no visa question


def test_a_country_without_a_route_on_file_is_named_not_passed_in_silence():
    rules = visa.load_rules()
    assert visa.uncovered_country({"country": "Belgium"}, S, rules) == "Belgium"
    assert visa.uncovered_country({"country": "Morocco"}, S, rules) == "Morocco"
    assert visa.uncovered_country({"country": "France"}, S, rules) is None      # a route exists
    assert visa.uncovered_country({"country": "Tunisia"}, S, rules) is None     # home
    assert visa.uncovered_country({"country": None}, S, rules) is None
    assert visa.uncovered_country({"country": "Belgium", "remote": True, "remote_scope": "Worldwide"}, S, rules) is None
