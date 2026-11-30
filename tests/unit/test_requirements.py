"""Golden rows for the rules that read a posting's requirements and level (geojobbot/matching/matcher.py):
a required language, a licence to practise, a doctorate, a level named in the title, a generic title over geospatial
work, a product-engineering job under a developer's title, and skills weighed by the candidate's level in them.

Every row is a sentence a rule must read one way. Add a row BEFORE changing a pattern in profile.py.
"""
import pytest

from geojobbot.matching import matcher as M
from geojobbot.matching.profile import MatchConfig

SPOKEN = ["Arabic", "French", "English"]
FILL = " You will join a friendly team, attend weekly meetings and help colleagues with reports and daily office duties." * 3


@pytest.mark.parametrize("sentence, missing", [
    ("Fluent German (C1) is required; all documentation is in German.", ["German"]),
    ("You must speak Dutch, as most clients are municipalities.", ["Dutch"]),
    ("German language skills are essential for this role.", ["German"]),
    ("Fließend Deutsch in Wort und Schrift.", ["German"]),
    ("Sehr gute Deutschkenntnisse erforderlich.", ["German"]),
    ("Maîtrise de l'allemand indispensable.", ["German"]),
    ("Espagnol courant exigé pour le suivi des projets en Amérique latine.", ["Spanish"]),
    ("Professional proficiency in Italian and English.", ["Italian"]),
    ("Native Japanese speaker with business English.", ["Japanese"]),
    ("Norwegian is mandatory for client meetings.", ["Norwegian"]),
    # languages the candidate speaks are never missing
    ("Fluent French and English are required. Arabic is a strong asset.", []),
    ("Maîtrise du français et de l'anglais exigée.", []),
    # a mention, a preference or an alternative is not a requirement
    ("Knowledge of German is a plus but not required.", []),
    ("German would be an advantage.", []),
    ("Dutch is nice to have; the team works in English.", []),
    ("Our German office works closely with the Paris team.", []),
    ("We operate in the German, Dutch and Spanish markets.", []),
    ("L'allemand serait un plus.", []),
    ("Fluent in English or German.", []),
    ("Spanish speakers are welcome, though the working language is English.", []),
    ("You will map the Chinese road network from satellite imagery.", []),
])
def test_a_required_language_is_read_and_a_mentioned_one_is_not(sentence, missing):
    assert M.missing_languages(sentence, SPOKEN) == missing


@pytest.mark.parametrize("title, sentence, required", [
    ("Survey Manager", "A current Professional Land Surveyor (PLS) licence in Oregon is required.", True),
    ("Surveyor", "You must hold a licence from the Association of Ontario Land Surveyors.", True),
    ("Party Chief", "Must be a licensed land surveyor in the State of Texas.", True),
    ("Survey Lead", "You will act as the surveyor in responsible charge for boundary work.", True),
    ("Geomatics Engineer", "P.Eng. designation is required.", True),
    ("Project Surveyor", "Sign and seal boundary surveys and subdivision plats.", True),
    ("Géomètre", "Vous êtes inscrit à l'Ordre des Géomètres-Experts.", True),
    ("Ontario Land Surveyor", "Join our cadastral team.", True),            # the title names the licensed profession
    ("Professional Land Surveyor (PLS)", "Lead survey projects.", True),
    ("Registered Land Surveyor", "", True),
    # somebody else's licence, a licence that is optional, or another kind of licence
    ("Survey Technician", "Work under the direction of a licensed land surveyor.", False),
    ("Survey Technician", "Support our Professional Land Surveyors in the field and the office.", False),
    ("GIS Analyst", "A valid driver's licence is required for occasional site visits.", False),
    ("GIS Analyst", "Must have a valid driving licence.", False),
    ("Geomatics Engineer", "P.Eng. designation or eligibility for it is an asset.", False),
    ("Surveyor", "Professional Land Surveyor licence preferred but not required.", False),
    ("Drone Pilot", "A remote pilot licence is required.", False),
    ("GIS Technician", "Experience with licensed software such as ArcGIS Pro is required.", False),
    ("Land Surveyor Assistant", "Help the survey crew with GNSS and total stations.", False),
])
def test_a_licence_to_practise_is_read_only_when_the_job_requires_it(title, sentence, required):
    assert M.licence_required(title, sentence) is required


@pytest.mark.parametrize("sentence, required", [
    ("A PhD in remote sensing or a related field is required.", True),
    ("Requires a doctorate in geodesy.", True),
    ("Candidates must hold a PhD in physics or computer science.", True),
    ("Titulaire d'un doctorat en télédétection.", True),
    ("Doctorat exigé.", True),
    # a doctorate offered beside another way in, or as a bonus
    ("A master's degree or PhD in geomatics is expected.", False),
    ("MSc or PhD in geomatics required.", False),
    ("Diplôme d'ingénieur ou doctorat requis.", False),
    ("A PhD is a plus.", False),
    ("PhD preferred.", False),
    ("You will work alongside our PhD students on field campaigns.", False),
    ("Bachelor's degree in geography or GIS required.", False),
])
def test_a_doctorate_is_read_only_when_nothing_else_will_do(sentence, required):
    assert M.doctorate_required(sentence) is required


def test_requirements_reject_with_their_own_reason_and_respect_the_candidates_facts():
    base = "Maintain the geodatabase in ArcGIS Pro and QGIS, run spatial analysis and produce maps. 2 years of experience." + FILL

    def reasons(title, extra, **cfg):
        return M.score_job(title, base + " " + extra, {}, MatchConfig(**cfg)).rejection_reasons

    assert reasons("GIS Analyst", "") == []
    assert reasons("GIS Analyst", "Fluent German is required.") == ["LANGUAGE_REQUIRED"]
    assert reasons("GIS Analyst", "Fluent German is required.", languages=["German", "English"]) == []  # MY_LANGUAGES decides
    assert reasons("GIS Analyst", "A PhD in geography is required.") == ["DEGREE_REQUIRED"]
    assert reasons("GIS Analyst", "A PhD in geography is required.", eqf_level=8) == []
    assert reasons("Survey Technician", "A Professional Land Surveyor licence is required.") == ["LICENCE_REQUIRED"]
    assert reasons("GIS Analyst", "German is a plus. A PhD is a plus. A driving licence is required.") == []


def test_a_level_in_the_title_counts_only_when_the_posting_gives_no_years():
    body = "Lead spatial analysis and geodatabase design in ArcGIS Pro and QGIS and automate validation with Python." + FILL

    def level(title, text=body, **cfg):
        return M.score_job(title, text, {}, MatchConfig(**cfg)).breakdown.get("seniority", 0)

    assert level("GIS Analyst") == 0
    assert level("Senior GIS Analyst") == -8 and level("Sr. GIS Analyst") == -8 and level("Géomaticien confirmé") == -8
    assert level("Principal Geospatial Consultant") == -20 and level("Staff GIS Engineer") == -20
    assert level("Lead GIS Analyst") == 0                 # the candidate has led a team
    assert level("GIS Analyst, Senior Living Division") == -8  # a known limit: the word is read wherever it stands
    # with a number of years the years rule decides, alone
    with_years = M.score_job("Senior GIS Analyst", body + " 5+ years of GIS experience required.", {})
    assert "seniority" not in with_years.breakdown and with_years.breakdown["experience"] == -5
    assert level("Senior GIS Analyst", my_years=6) == 0   # MY_EXPERIENCE_YEARS: senior is no stretch after five years
    assert level("Senior GIS Analyst", "") == -8          # a bare title is all there is to read


LIFT_BODY = ("Update the fibre optic and electric distribution network in Smallworld GIS from AutoCAD as-built plans, ensure "
             "data quality and validate connectivity. Experience with Smallworld or another utility GIS is required." + FILL)


def test_a_generic_title_is_lifted_by_geospatial_work_in_the_candidates_tools():
    lifted = M.score_job("Network Data Technician", LIFT_BODY, {})
    assert lifted.breakdown["title"] == 28 and lifted.tier != "rejected" and lifted.title_kind == "generic"
    assert lifted.why_matched[0] == "Geospatial work under a generic title: Network Data Technician"
    assert lifted.confidence == "low"  # the title did not say it: the reader should know
    # the same work under an engineer's, a developer's or a consultant's title is another profession's job
    for title in ("Network Engineer", "Data Engineer", "Telecom Consultant", "Software Developer", "Project Manager"):
        assert M.score_job(title, LIFT_BODY, {}).breakdown["title"] <= 12, title
    # tools named as extras under a business title do not make the work geospatial
    extras = ("Build Power BI dashboards and SQL data models, automate reporting with Python. Experience mapping store "
              "catchments in ArcGIS Pro or QGIS is a plus." + FILL)
    assert M.score_job("Data Analyst", extras, {}).breakdown["title"] <= 12
    # nor does a posting that names tools the candidate lacks
    foreign = ("Maintain the pipeline network model in Intergraph G/Technology and Oracle Spatial; utility GIS records, "
               "network data and telecom assets." + FILL)
    assert M.score_job("Network Data Technician", foreign, {}).breakdown["title"] <= 12
    # and a title that is no title at all stays out
    assert M.score_job("Team Member", LIFT_BODY, {}).title_kind == "none"


def test_a_product_engineering_job_under_a_gis_developers_title_is_a_software_job():
    product = ("Develop our asset-management product on the ArcGIS Enterprise SDK. Build C# and .NET services, Angular "
               "components and automated tests, and own releases through the CI/CD pipeline. Geodatabases and SQL Server." + FILL)
    scripting = ("Build geoprocessing tools and Python toolboxes for ArcGIS Pro, write PyQGIS scripts, publish web maps with "
                 "Leaflet and JavaScript and maintain the geodatabase. Basic Docker knowledge is a plus." + FILL)
    assert M.score_job("GIS Developer", product, {}).breakdown["title"] == 20
    assert M.score_job("GIS Developer", product, {}).tier == "rejected"
    assert M.score_job("GIS Developer", scripting, {}).breakdown["title"] == 40
    assert M.score_job("GIS Developer", scripting, {}).tier != "rejected"
    assert M.score_job("GIS Analyst", product, {}).breakdown["title"] == 40  # the cap is for developer titles only


def test_a_skill_counts_by_the_level_the_candidate_has_in_it():
    def tech(text, **levels):
        cfg = MatchConfig(my_skills=["QGIS", "FME", "PostGIS"], skill_levels=levels)
        return M.score_job("GIS Analyst", text + FILL, {}, cfg).breakdown["tech"]

    text = "Daily work in QGIS, FME and PostGIS."
    full = tech(text)                                                    # no level on record: every skill counts in full
    assert full == tech(text, QGIS="professional", FME="professional", PostGIS="professional")
    first = tech(text, QGIS="professional", FME="developing", PostGIS="developing")
    assert 0 < first < full                                              # first experience is neither a strength nor a gap
    assert tech(text, QGIS="professional", FME="project", PostGIS="working") > first
    assert tech(text, QGIS="professional", FME="interest", PostGIS="unknown") < first  # an interest is not a skill
    # a required skill the candidate barely has costs more than a preferred one
    required = tech("Daily work in QGIS. FME is required. PostGIS is required.", QGIS="professional", FME="developing", PostGIS="developing")
    preferred = tech("Daily work in QGIS. FME is a plus. PostGIS is a plus.", QGIS="professional", FME="developing", PostGIS="developing")
    assert required < preferred
    assert M.level_factor("ArcMap", {}) == 1.0 and M.level_factor("FME", {"FME": "developing"}) == 0.4


@pytest.mark.parametrize("text, category", [
    ("Map mineral claims and tenements, check land status and crown grants, compile geology.", "Mining & land GIS"),
    ("Classify LiDAR point clouds in TerraScan and produce DTM and DSM deliverables from the point cloud.", "LiDAR & 3D data"),
    ("Process drone imagery in Metashape: ground control points, orthomosaics and photogrammetry QC.", "Photogrammetry & remote sensing"),
    ("Update the fibre optic network in Smallworld, utility mapping of electric distribution assets.", "Utility & network GIS"),
    ("Total station and GNSS land surveying, topographic plans drafted in AutoCAD.", "Surveying & CAD"),
    ("Write PyQGIS plugins and Python toolboxes, design geodatabase schemas, FME workspaces and SQL.", "GIS automation & data"),
    ("Build web maps with OpenLayers, Mapbox and GeoServer, OGC services and vector tiles.", "Web GIS"),
    ("Produce maps in ArcGIS Pro and QGIS and run spatial analysis for the planning team.", "GIS & cartography"),
])
def test_the_kind_of_job_is_named_from_what_the_posting_describes(text, category):
    assert M.score_job("GIS Analyst", text + FILL, {}).category == category
    assert M.score_job("Accountant", "Prepare invoices and answer the phone." + FILL, {}).category == ""  # nothing geospatial: no label


def test_confidence_says_how_much_there_was_to_read():
    rich = "Maintain the geodatabase in ArcGIS Pro and QGIS, run spatial analysis, digitize features and produce maps with QA/QC." + FILL
    assert M.score_job("GIS Analyst", rich, {}).confidence == "high"
    assert M.score_job("GIS Analyst", "", {}).confidence == "low"                    # a title and nothing else
    assert M.score_job("GIS Analyst", "Work with maps." + FILL, {}).confidence == "medium"  # a clear title, a thin posting
    assert M.score_job("Surveyor", "Land surveying with GNSS and total stations." + FILL, {}).confidence == "low"  # a weak title


@pytest.mark.parametrize("title, sentence, required", [
    # found by the hold-out set: the licence carried in the title, or stated as a registration
    ("Geomatics Engineer, P.Eng.", "Oversee GIS analysts and review adjustments.", True),
    ("Project Surveyor (RPLS)", "Lead boundary and topographic surveys.", True),
    ("Géomètre-Expert (H/F)", "Vous pilotez l'activité foncière de l'agence.", True),
    ("Geomatics Engineer", "Registered and in good standing as a Professional Engineer (P.Eng.) with APEGA.", True),
    ("Géomètre", "Inscription au tableau de l'Ordre des Géomètres-Experts obligatoire.", True),
    ("Technicien géomètre (H/F) - cabinet de géomètres-experts", "Levés topographiques et dessin sous AutoCAD.", False),
    ("Geomatics Engineer", "You will work with our Professional Engineers on pipeline surveys.", False),
    ("GIS Analyst", "Registered as a user of the corporate GIS portal.", False),
])
def test_a_licence_in_the_title_or_stated_as_a_registration_is_read(title, sentence, required):
    assert M.licence_required(title, sentence) is required


def test_a_full_match_on_the_candidates_tools_needs_less_description_of_the_work():
    records = ("Capture and maintain the digital record of our physical network (ducts, chambers, poles, cables) in GE Smallworld. "
               "Compare AutoCAD design drawings against what was built. Experience editing spatial network data in Smallworld, "
               "ArcGIS, QGIS or a similar platform." + FILL)
    lifted = M.score_job("Data Technician - Network Records", records, {})
    assert lifted.breakdown["tech"] >= 22 and lifted.breakdown["title"] == 28 and lifted.tier != "rejected"
    # the same thin description with only part of the tools matched is not enough
    partial = M.score_job("Data Technician", "Maintain records in QGIS and Intergraph G/Technology, Oracle Spatial and Bentley OpenUtilities. "
                          "Telecom network data." + FILL, {})
    assert partial.breakdown["title"] <= 12
