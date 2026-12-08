"""The profile the browser extension fills forms from (geojobbot/documents/autofill.py): the masters read as data, the
owner's answers beside them, and the position named the same way in the browser and in the bot's own documents."""
import base64
import json
from pathlib import Path

import pytest
from test_documents import NOW, send_root  # noqa: F401  (the fixture: masters in both languages, installed)

from geojobbot.documents import autofill as A
from geojobbot.documents import engine as E
from geojobbot.documents import letter as L

# The masters' own structure, with a made-up person: both shapes of a role, a diploma, the languages line.
CV = """<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><title>Jane Doe - CV</title></head><body>
<header><h1>Jane Doe</h1><p class="headline">{headline}</p>
<p class="contact">{country} · +44 20 7946 0000 · <a href="mailto:jane@example.org">jane@example.org</a> · <a href="https://jane.example">jane.example</a> · <a href="https://linkedin.com/in/janedoe">linkedin.com/in/janedoe</a></p></header>
<p class="summary">{summary}</p>
<h2>{experience}</h2>
<section class="role"><div class="role-head"><span class="what"><b>{title1}</b> · Acme Mapping</span><span class="when">{when1}</span></div><p class="sub">Subsidiary of Acme Group (Italy) · {country}</p><ul><li>First.</li><li>Second.</li></ul></section>
<section class="role"><div class="role-head"><span class="what"><b>Old Survey Co</b> · Leeds, {country}</span><span class="when">{when2}</span></div><div class="pos-head"><span class="what"><span class="pos">{title2}</span></span><span class="when">{when3}</span></div><ul><li>Led.</li></ul><div class="pos-head"><span class="what"><span class="pos">{title3}</span></span><span class="when">{when4}</span></div><ul><li>Drew.</li><li>Checked.</li></ul></section>
<h2>Freelance</h2>
<section class="role"><div class="role-head"><span class="what"><b>{title4}</b> · Freelance · {remote}</span><span class="when">{when5}</span></div><ul><li>Mapped.</li></ul></section>
<h2>{skills}</h2><p class="skill"><b>GIS{colon}</b> ArcGIS Pro, QGIS</p>
<h2>{education}</h2>
<section class="role"><div class="role-head"><span class="what"><b>{degree}</b></span><span class="when">2015 – 2018</span></div><p class="sub">University of Leeds · Leeds, {country}</p></section>
<p class="langs"><b>{langs}</b> {l1} · {l2}</p>
</body></html>"""
CV_EN = CV.format(lang="en", headline="GIS Engineer", country="United Kingdom", summary="GIS engineer.", experience="Professional experience",
                  title1="GIS Analyst", when1="Jul 2026 – Present", when2="Dec 2023 – Jul 2026", title2="Team Lead", when3="Dec 2025 – Jul 2026",
                  title3="Surveyor", when4="Dec 2023 – Dec 2025", title4="GIS Consultant", remote="Remote", when5="Nov 2025 – Present",
                  skills="Skills", colon=":", education="Education and languages", degree="MSc Geomatics", langs="Languages (CEFR):",
                  l1="English (native)", l2="French (B2)")
CV_FR = CV.format(lang="fr", headline="Ingénieure SIG", country="Royaume-Uni", summary="Ingénieure SIG.", experience="Expérience professionnelle",
                  title1="Analyste SIG", when1="juil. 2026 – aujourd'hui", when2="déc. 2023 – juil. 2026", title2="Cheffe d'équipe",
                  when3="déc. 2025 – juil. 2026", title3="Topographe", when4="déc. 2023 – déc. 2025", title4="Consultante SIG", remote="À distance",
                  when5="nov. 2025 – aujourd'hui", skills="Compétences", colon=" :", education="Formation et langues", degree="Master Géomatique",
                  langs="Langues (CECRL) :", l1="anglais (langue maternelle)", l2="français (B2)")


def test_a_master_cv_is_read_as_data_in_each_language():
    en, fr = A.read_cv(CV_EN), A.read_cv(CV_FR)
    assert (en["full_name"], en["email"], en["phone"]) == ("Jane Doe", "jane@example.org", "+44 20 7946 0000")
    assert (en["phone_country_code"], en["phone_national"]) == ("+44", "2079460000")  # the first group, as the CV writes it
    assert (en["website"], en["linkedin"], en["github"]) == ("https://jane.example", "https://linkedin.com/in/janedoe", "")
    assert (en["country"], fr["country"]) == ("United Kingdom", "Royaume-Uni")
    first, lead, surveyor, freelance = en["experience"]
    assert (first["title"], first["company"], first["location"], first["company_note"]) == \
        ("GIS Analyst", "Acme Mapping", "United Kingdom", "Subsidiary of Acme Group (Italy)")
    assert first["current"] and first["start"] == {"year": 2026, "month": 7} and first["end"] is None and len(first["highlights"]) == 2
    # one employer, two positions: each with its own dates and its own lines
    assert (lead["title"], lead["company"], lead["location"]) == ("Team Lead", "Old Survey Co", "Leeds, United Kingdom")
    assert lead["end"] == {"year": 2026, "month": 7} and lead["highlights"] == ["Led."]
    assert (surveyor["title"], surveyor["start"], surveyor["highlights"]) == ("Surveyor", {"year": 2023, "month": 12}, ["Drew.", "Checked."])
    assert (freelance["title"], freelance["company"], freelance["location"], freelance["current"]) == ("GIS Consultant", "Freelance", "Remote", True)
    assert [x["title"] for x in fr["experience"]] == ["Analyste SIG", "Cheffe d'équipe", "Topographe", "Consultante SIG"]
    assert fr["experience"][1]["start"] == {"year": 2025, "month": 12} and fr["experience"][3]["current"]  # "déc.", "aujourd'hui"
    assert en["education"] == [{"degree": "MSc Geomatics", "school": "University of Leeds", "location": "Leeds, United Kingdom",
                                "text": "2015 – 2018", "start": {"year": 2015}, "end": {"year": 2018}, "current": False}]
    assert en["languages"] == [{"name": "English", "level": "native"}, {"name": "French", "level": "B2"}]
    assert fr["languages"][0] == {"name": "anglais", "level": "langue maternelle"}
    assert en["skills"] == [{"group": "GIS", "text": "ArcGIS Pro, QGIS"}] and fr["skills"][0]["text"] == "ArcGIS Pro, QGIS"


@pytest.mark.parametrize("text, expected", [
    ("Jul 2026", {"year": 2026, "month": 7}), ("juil. 2026", {"year": 2026, "month": 7}), ("juin 2024", {"year": 2024, "month": 6}),
    ("août 2022", {"year": 2022, "month": 8}), ("févr. 2021", {"year": 2021, "month": 2}), ("Mar 2025", {"year": 2025, "month": 3}),
    ("mars 2025", {"year": 2025, "month": 3}), ("mai 2023", {"year": 2023, "month": 5}), ("2020", {"year": 2020}), ("Present", None),
])
def test_months_are_read_in_both_languages(text, expected):
    assert A.month_year(text) == expected


def test_a_cv_without_what_every_form_needs_is_refused():
    with pytest.raises(A.ProfileError):
        A.read_cv("<html><body><h1>Jane Doe</h1></body></html>")
    with pytest.raises(A.ProfileError):
        A.read_cv(CV_EN.replace('<a href="mailto:jane@example.org">jane@example.org</a>', "no address"))


def test_the_letter_becomes_text_with_its_fields_as_tokens():
    template = ('<html lang="en"><body><p class="subject">Subject: Application for the position of <span data-field="subject_position">GIS '
                'Engineer</span></p><div class="body"><p>Dear Sir or Madam,</p><p>I apply to join you as <span data-field="body_position">a GIS '
                'Engineer</span>. Write to <span data-owner-edit="old@example.org" data-why="the owner">jane@example.org</span>.</p></div>'
                '<p class="signature">Jane Doe</p></body></html>')
    letter = A.read_letter(template)
    assert letter["language"] == "en" and letter["subject"] == "Subject: Application for the position of {subject_position}"
    assert letter["paragraphs"] == ["Dear Sir or Madam,", "I apply to join you as {body_position}. Write to jane@example.org."]  # the correction, not the original
    assert letter["signature"] == "Jane Doe" and letter["fields"]["body_position"] == "a GIS Engineer"


def test_the_export_holds_both_languages_the_installed_cv_files_and_only_the_owners_answers(send_root):  # noqa: F811
    path, profile = A.export(send_root, NOW)
    assert path == Path(send_root) / "autofill" / "profile.json" and json.loads(path.read_text(encoding="utf-8")) == profile
    assert set(profile["languages"]) == {"en", "fr"} and profile["identity"]["email"] == "jane@example.org"
    assert (profile["identity"]["first_name"], profile["identity"]["last_name"]) == ("Jane", "Doe")
    master = E.master_dir(send_root)
    for lang, name in (("en", "Jane_Doe-CV_En.pdf"), ("fr", "Jane_Doe-CV_Fr.pdf")):  # the names the owner's e-mails already use
        file = profile["files"][f"cv_{lang}"]
        assert file["name"] == name and base64.b64decode(file["base64"]) == (master / f"CV_{lang.upper()}.pdf").read_bytes()
        assert "{body_position}" in " ".join(profile["languages"][lang]["letter"]["paragraphs"])
    assert profile["personal"] == {} and profile["job"] == {} and profile["questions"] == []  # nothing the owner did not write
    assert "left empty on forms" in A.summary(profile, send_root)
    answers = Path(send_root) / "autofill" / "answers.toml"
    assert answers.read_text(encoding="utf-8") == A.ANSWERS_TEMPLATE  # written once, for the owner to fill in
    answers.write_text('[personal]\ncity = "Leeds"\nnationality = ""\nlast_name = "Doe-Smith"\n[job]\nnotice_period = "1 month"\n'
                       '[[question]]\nmatch = "driving licen[cs]e"\nanswer = "Yes"\n[[question]]\nmatch = ""\nanswer = "ignored"\n', encoding="utf-8")
    _, profile = A.export(send_root, NOW)
    assert profile["personal"] == {"city": "Leeds"} and profile["job"] == {"notice_period": "1 month"}
    assert profile["questions"] == [{"match": "driving licen[cs]e", "answer": "Yes"}] and profile["identity"]["last_name"] == "Doe-Smith"
    assert "Leeds" in answers.read_text(encoding="utf-8")  # the owner's file is never written over
    answers.write_text('[[question]]\nmatch = "("\nanswer = "x"\n', encoding="utf-8")
    with pytest.raises(A.ProfileError, match="not a regular expression"):
        A.export(send_root, NOW)


def test_masters_changed_since_they_were_installed_give_no_profile(send_root):  # noqa: F811
    page = E.master_dir(send_root) / "CV_EN.html"
    page.chmod(0o644)
    page.write_text(page.read_text(encoding="utf-8").replace("Jane Doe", "Jane Roe"), encoding="utf-8")
    with pytest.raises(E.MasterError):
        A.export(send_root, NOW)


def test_the_position_is_named_alike_in_the_browser_and_in_the_bots_documents():
    """extension/tests/position_cases.json is run by both sides: this one, and extension/tests/position.test.mjs."""
    cases = json.loads((Path(__file__).parents[2] / "extension" / "tests" / "position_cases.json").read_text(encoding="utf-8"))
    assert len(cases["clean_position"]) >= 40
    for title, position in cases["clean_position"]:
        assert L.clean_position(title) == position, title
    for position, lang, written in cases["with_article"]:
        assert L.with_article(position, lang) == written, position
