"""Application documents (geojobbot/documents): masters protected, CV tailored by order only, letter by its fields only,
and every doubtful case left to the owner. The documents here are invented; a fake renderer stands in for Chrome."""
import json
import re
import stat
from datetime import datetime, timezone
from pathlib import Path

import pytest

from geojobbot.documents import cv as CV
from geojobbot.documents import engine as E
from geojobbot.documents import language
from geojobbot.documents import letter as L
from geojobbot.documents import render

NOW = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)

CV_HTML = """<!doctype html>
<html lang="{lang}"><head><meta charset="utf-8"><title>Jane Doe - CV</title><link rel="stylesheet" href="cv.css"></head>
<body>
<header><h1>Jane Doe</h1><p class="contact">Somewhere · jane@example.org</p></header>
<p class="summary">{summary}</p>
<h2>{experience}</h2>
<section class="role"><div class="role-head"><span class="what"><b>Survey Office</b> · Town</span><span class="when">Jan 2024 – Present</span></div><ul><li>{b1}</li><li>{b2}</li><li>{b3}</li></ul></section>
<section class="role"><div class="role-head"><span class="what"><b>Mapping Firm</b> · City</span><span class="when">Jan 2021 – Dec 2023</span></div><ul><li>{b4}</li><li>{b5}</li></ul></section>
<h2>Freelance</h2>
<section class="role"><div class="role-head"><span class="what"><b>GIS Consultant</b> · Remote</span><span class="when">Mar 2025 – Present</span></div><ul><li>{f1}</li><li>{f2}</li></ul></section>
<h2>{skills}</h2>
<p class="skill"><b>GIS:</b> ArcGIS Pro, QGIS</p>
<p class="skill"><b>LiDAR:</b> TerraScan, point clouds</p>
<p class="skill"><b>Land:</b> mineral tenure, staking research, land status</p>
<h2>Projects</h2>
<ul><li><b>Map tool:</b> a Python tool for maps.</li><li><b>Other tools:</b> a mineral tenure checker.</li></ul>
</body></html>
"""
EN = dict(lang="en", summary="Geomatics engineer with three years of GIS and LiDAR work.", experience="Professional experience",
          skills="Skills", b1="Classified LiDAR point clouds in TerraScan and produced DTM and DSM.",
          b2="Digitized cadastral parcels from drone imagery.", b3="Mapped mineral claims and land status for exploration clients.",
          b4="Updated fibre network data in Smallworld from AutoCAD plans.", b5="Designed a geodatabase with coded domains in ArcGIS Pro.",
          f1="Built drone orthomosaics in Metashape.", f2="Identified open ground for staking and flagged overlapping claims.")
FR = dict(lang="fr", summary="Ingénieur géomaticien avec trois ans de travail en SIG et LiDAR.", experience="Expérience professionnelle",
          skills="Compétences", b1="Classification de nuages de points LiDAR sous TerraScan et production de MNT.",
          b2="Numérisation de parcelles cadastrales sur imagerie drone.", b3="Cartographie des titres miniers pour des clients en exploration.",
          b4="Mise à jour des réseaux fibre sous Smallworld à partir de plans AutoCAD.", b5="Conception d'une géodatabase avec domaines codés sous ArcGIS Pro.",
          f1="Orthomosaïques drone sous Metashape.", f2="Identification des terrains ouverts au jalonnement et des claims superposés.")
LETTER_HTML = """<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Lettre</title></head><body>
<p>Jane Doe · jane.letters@example.org</p>
<p><span data-field="recipient">À l'attention du Responsable des Recrutements</span></p>
<p><span data-field="department">Service des Ressources Humaines</span></p>
<p><span data-field="company">Entreprise exemple</span></p>
<p><span data-field="place_date">Tunisie, le 29 juin 2026</span></p>
<p>Objet : Candidature au poste <span data-field="subject_position">d'Ingénieur SIG / Géomaticien</span></p>
<p>Madame, Monsieur, je vous sollicite afin de rejoindre vos équipes en qualité <span data-field="body_position">d'Ingénieur SIG</span>.
Mon parcours dans la cartographie et le traitement des données géographiques est solide. Je vous prie d'agréer mes salutations.</p>
</body></html>"""

MINING_POSTING = ("We are an exploration company. You will map mineral claims, check land status and crown grants, identify open "
                  "ground for staking and flag overlapping claims, and maintain the tenure database in ArcGIS Pro and QGIS. "
                  "The role supports our geology team with exploration maps and works with the land department every day. "
                  "You will be part of a friendly team and report to the exploration manager.")
FRENCH_POSTING = ("Au sein de notre bureau d'études, vous serez chargé de la mise à jour des bases de données géographiques et de la "
                  "production cartographique sous QGIS et ArcGIS Pro. Vous participerez aux projets de cartographie des réseaux "
                  "et à la numérisation de plans cadastraux pour nos clients. Le poste est basé à Tunis, avec des déplacements "
                  "ponctuels sur le terrain. Nous offrons un environnement de travail stimulant et une équipe soudée.")
GERMAN_POSTING = ("Wir suchen für unser Team in Kassel einen GIS-Spezialisten für die Netzdokumentation. Sie pflegen die Daten "
                  "der Leitungen in unserem GIS und sind für die Qualität der Dokumentation verantwortlich. Wir bieten Ihnen "
                  "eine unbefristete Stelle mit flexiblen Arbeitszeiten und ein freundliches Team, das auf Sie wartet. Die "
                  "Stelle ist ab sofort zu besetzen und wir freuen uns auf Ihre Bewerbung mit Lebenslauf und Zeugnissen.")


class FakeRenderer(E.Renderer):
    """Prints a minimal PDF holding the text a reader would see (headings in capitals, as the CSS does)."""

    def __init__(self, break_pages=False):
        self.printed = []
        self.break_pages = break_pages

    def print(self, html_text, css, pdf_path):
        text = re.sub(r"<h2>(.*?)</h2>", lambda m: "<h2>" + m.group(1).upper() + "</h2>", html_text)
        body = CV.visible_text(text)
        pages = b"/Type /Page\n/Type /Page\n" if self.break_pages else b"/Type /Page\n"
        Path(pdf_path).parent.mkdir(parents=True, exist_ok=True)
        Path(pdf_path).write_bytes(b"%PDF-1.4\n" + pages + b"BT\n" + body.encode("utf-8") + b"\nET\n%%EOF\n")
        self.printed.append(Path(pdf_path).name)

    def text(self, pdf_path, page=None):
        data = Path(pdf_path).read_bytes()
        return data.split(b"BT\n", 1)[1].split(b"\nET", 1)[0].decode("utf-8")


@pytest.fixture
def root(tmp_path):
    """An applications folder with masters installed: the CVs' PDFs printed by the fake renderer, as the owner's were."""
    src = tmp_path / "src"
    src.mkdir()
    renderer = FakeRenderer()
    for name, values in (("CV_EN", EN), ("CV_FR", FR)):
        (src / f"{name}.html").write_text(CV_HTML.format(**values), encoding="utf-8")
        renderer.print(CV_HTML.format(**values), None, src / f"{name}.pdf")
    (src / "cv.css").write_text("body { font-family: Calibri; }", encoding="utf-8")
    (src / "Motivation_Letter_FR.html").write_text(LETTER_HTML, encoding="utf-8")
    renderer.print(LETTER_HTML, None, src / "Motivation_Letter_FR.source.pdf")
    sources = {n: src / n for n in ("CV_EN.html", "CV_FR.html", "cv.css", "CV_EN.pdf", "CV_FR.pdf",
                                    "Motivation_Letter_FR.html", "Motivation_Letter_FR.source.pdf")}
    apps = tmp_path / "applications"
    manifest = E.init_masters(apps, sources, NOW, renderer)
    assert all(c["ok"] for c in manifest["checks"]), manifest["checks"]
    yield apps
    for path in E.master_dir(apps).iterdir():  # let pytest clean up the read-only files
        path.chmod(stat.S_IWRITE | stat.S_IREAD)


def prepare(root, **job):
    return E.prepare(root, E.Job(**job), NOW, FakeRenderer())


def doc(report, name):
    return next(d for d in report["documents"] if d["document"] == name)


# ------------------------------------------------------------------------------------------------ language
@pytest.mark.parametrize("title, text, expected", [
    ("GIS Analyst", MINING_POSTING, "en"),
    ("Technicien SIG", FRENCH_POSTING, "fr"),
    ("GIS-Spezialist", GERMAN_POSTING, "de"),
    ("Ingénieur SIG (H/F)", FRENCH_POSTING + " Merci d'envoyer votre CV en anglais.", "en"),   # the employer asks: it wins
    ("GIS Analyst", MINING_POSTING + " Please submit your application in French.", "fr"),
    ("Technicien SIG (H/F)", "", "fr"),            # only a title, and it says
    ("GIS Analyst", "", "en"),
    ("Projektleiter (m/w/d)", "", "de"),
    ("XYZ-42", "", None),                           # nothing to tell
])
def test_the_language_is_the_one_asked_for_or_the_postings_own(title, text, expected):
    assert language.detect(title, text)[0] == expected


def test_a_posting_that_accepts_either_language_decides_nothing_by_request():
    assert language.requested_language("Applications in English or French are welcome. CV in English or in French.") is None


# ------------------------------------------------------------------------------------------------ masters
def test_init_copies_the_masters_read_only_and_records_their_hashes(root):
    folder = E.master_dir(root)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert sorted(manifest["files"]) == ["CV_EN.html", "CV_EN.pdf", "CV_FR.html", "CV_FR.pdf", "Motivation_Letter_FR.html",
                                         "Motivation_Letter_FR.source.pdf", "cv.css"]
    assert all(E.sha256(folder / n) == h for n, h in manifest["files"].items())
    assert not (folder / "CV_EN.pdf").stat().st_mode & stat.S_IWRITE  # read-only
    assert E.load_manifest(root)["created"] == "2026-11-30T09:00:00Z"


def test_a_master_changed_by_hand_is_refused_not_used(root):
    page = E.master_dir(root) / "CV_EN.html"
    page.chmod(stat.S_IWRITE | stat.S_IREAD)
    page.write_text(page.read_text(encoding="utf-8").replace("three years", "ten years"), encoding="utf-8")
    with pytest.raises(E.MasterError, match="CV_EN.html"):
        prepare(root, title="GIS Analyst", company="Acme", description=MINING_POSTING)
    with pytest.raises(E.MasterError, match="documents init"):
        E.load_manifest(root.parent / "elsewhere")


def test_init_refuses_an_html_that_does_not_print_the_owners_pdf(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "CV_EN.html").write_text(CV_HTML.format(**EN), encoding="utf-8")
    FakeRenderer().print(CV_HTML.format(**EN).replace("three years", "four years"), None, src / "CV_EN.pdf")
    (src / "Motivation_Letter_FR.html").write_text(LETTER_HTML.replace('data-field="company"', 'data-field="firm"'), encoding="utf-8")
    with pytest.raises(E.MasterError, match="CV_EN.html prints the words of CV_EN.pdf.*marks every field"):
        E.init_masters(tmp_path / "apps", {n: src / n for n in ("CV_EN.html", "CV_EN.pdf", "Motivation_Letter_FR.html")},
                       NOW, FakeRenderer())
    assert not (tmp_path / "apps").exists()  # nothing installed


def test_init_checks_the_letter_against_the_last_page_of_the_owners_pdf(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "Motivation_Letter_FR.html").write_text(LETTER_HTML, encoding="utf-8")
    FakeRenderer().print(LETTER_HTML.replace("est solide", "est excellent"), None, src / "Motivation_Letter_FR.source.pdf")
    with pytest.raises(E.MasterError, match="letter page"):
        E.init_masters(tmp_path / "apps", {n: src / n for n in ("Motivation_Letter_FR.html", "Motivation_Letter_FR.source.pdf")},
                       NOW, FakeRenderer())


# ------------------------------------------------------------------------------------------------ the CV
def test_a_mining_posting_gets_the_masters_items_in_a_new_order_and_nothing_else(root):
    report = prepare(root, title="Exploration GIS Analyst", company="Northern Gold", description=MINING_POSTING)
    cv = doc(report, "CV")
    assert cv["decision"] == "tailored" and cv["language"] == "en"
    assert all(c["ok"] for c in cv["validation"]), cv["validation"]
    moved = {c["item"] for c in cv["changes"] if c["change"] == "moved"}
    assert any(i.startswith("Mapped mineral claims") for i in moved) and any(i.startswith("Land:") for i in moved)
    assert cv["changes"][0]["change"] == "section order" and cv["changes"][0]["order"][:2] == ["Freelance", "Professional experience"]
    assert all(c["source"] for c in cv["changes"])
    text = (Path(cv["generated_file"])).read_bytes().decode("utf-8")
    assert text.index("Mapped mineral claims") < text.index("Classified LiDAR")  # within its own role
    assert text.index("Land:") < text.index("GIS:")
    assert text.index("Map tool") < text.index("Other tools")                    # the catch-all stays last
    assert E.load_manifest(root)                                                   # the masters are untouched


def test_a_french_posting_gets_the_french_cv(root):
    cv = doc(prepare(root, title="Technicien SIG (H/F)", company="Bureau Exemple", description=FRENCH_POSTING), "CV")
    assert cv["language"] == "fr" and cv["original_file"].endswith("CV_FR.pdf") and cv["decision"] in ("tailored", "original")


def test_too_little_text_or_nothing_to_move_sends_the_master_byte_for_byte(root):
    short = doc(prepare(root, title="GIS Analyst", company="Acme", description="Maps in QGIS."), "CV")
    assert short["decision"] == "original" and "too little text" in short["reason"]
    assert E.sha256(Path(short["generated_file"])) == E.sha256(E.master_dir(root) / "CV_EN.pdf")
    plain = ("We are hiring an office assistant for our accounting department. You will answer the phone, file invoices, "
             "book meetings and keep the archive in order. We offer a friendly team, a modern office and fair pay. ") * 2
    same = doc(prepare(root, title="Office Assistant", company="Acme", description=plain), "CV")
    assert same["decision"] == "original" and "already suits" in same["reason"]


def test_a_posting_in_a_language_with_no_cv_is_left_for_review(root):
    report = prepare(root, title="GIS-Spezialist (m/w/d)", company="Netz GmbH", description=GERMAN_POSTING)
    assert [d["decision"] for d in report["documents"]] == ["review", "review"]
    assert "never translated" in doc(report, "CV")["reason"] and report["status"] == "review"
    assert not (Path(report["folder"]) / "CV.pdf").exists()


def test_a_copy_that_fails_validation_is_discarded_for_the_original(root, monkeypatch):
    real = CV.tailor

    def inventive(master, title, description):
        t = real(master, title, description)
        t.html = t.html.replace("Mapped mineral claims", "Mapped many mineral claims")  # one unsupported word
        return t

    monkeypatch.setattr(CV, "tailor", inventive)
    cv = doc(prepare(root, title="Exploration GIS Analyst", company="Northern Gold", description=MINING_POSTING), "CV")
    assert cv["decision"] == "original" and "failed validation" in cv["reason"]
    assert any(c["ok"] is False and "added" in c["detail"] for c in cv["validation"])
    assert E.sha256(Path(cv["generated_file"])) == E.sha256(E.master_dir(root) / "CV_EN.pdf")
    assert cv["changes"] == [] and cv["changes_discarded"]  # what was tried is reported, not used


def test_a_tailored_copy_that_no_longer_fits_its_page_is_discarded(root):
    report = E.prepare(root, E.Job(title="Exploration GIS Analyst", company="Northern Gold", description=MINING_POSTING),
                       NOW, FakeRenderer(break_pages=True))
    cv = doc(report, "CV")
    assert cv["decision"] == "original" and any("pages instead of" in c["detail"] for c in cv["validation"])


@pytest.mark.parametrize("edit, failing", [
    (lambda h: h.replace("Jan 2021 – Dec 2023", "Jan 2020 – Dec 2023"), "roles, job titles and dates unchanged"),
    (lambda h: h.replace("<b>Mapping Firm</b>", "<b>Mapping Firm Ltd</b>"), "roles, job titles and dates unchanged"),
    (lambda h: h.replace("three years", "four years"), "header, contact details and summary unchanged"),
    (lambda h: h.replace("<li>Designed a geodatabase with coded domains in ArcGIS Pro.</li>", "")
                .replace("<li>Classified", "<li>Designed a geodatabase with coded domains in ArcGIS Pro.</li><li>Classified"),
     "every section holds the master's items, only reordered"),                       # a bullet moved to another role
    (lambda h: h.replace(", QGIS</p>", ", QGIS, PostGIS</p>"), "no word added or removed"),
])
def test_the_proof_catches_every_kind_of_unsupported_change(edit, failing):
    master = CV_HTML.format(**EN)
    failed = {c["check"] for c in CV.check(master, edit(master)) if not c["ok"]}
    assert failing in failed
    assert all(c["ok"] for c in CV.check(master, CV.tailor(master, "Exploration GIS Analyst", MINING_POSTING).html))


def test_weak_evidence_moves_nothing():
    master = CV_HTML.format(**EN)
    assert not CV.tailor(master, "Analyst", "We use AutoCAD now and then in our office, which is near the station.").moves


# ------------------------------------------------------------------------------------------------ the letter
def test_the_french_letter_changes_only_its_fields(root):
    report = prepare(root, title="Technicien SIG (H/F) - CDI", company="Bureau Exemple", description=FRENCH_POSTING,
                     contact="Mme Ben Ali")
    letter = doc(report, "Motivation letter")
    assert letter["decision"] == "tailored" and all(c["ok"] for c in letter["validation"])
    changed = {c["field"]: c["to"] for c in letter["changes"]}
    assert changed == {"place_date": "Tunisie, le 30 novembre 2026", "company": "Bureau Exemple",
                       "subject_position": "de Technicien SIG", "body_position": "de Technicien SIG",
                       "recipient": "À l'attention de Mme Ben Ali"}
    assert all(c["source"] for c in letter["changes"])
    assert any("two different e-mail addresses" in w for w in letter["warnings"])
    text = Path(letter["generated_file"]).read_bytes().decode("utf-8")
    assert "Bureau Exemple" in text and "Entreprise exemple" not in text and "29 juin" not in text


def test_an_english_posting_has_no_letter_to_send_and_says_why(root):
    letter = doc(prepare(root, title="Exploration GIS Analyst", company="Northern Gold", description=MINING_POSTING),
                 "Motivation letter")
    assert letter["decision"] == "review" and "no English motivation letter" in letter["reason"]


def test_a_letter_without_an_employer_is_never_sent_with_the_placeholder(root):
    letter = doc(prepare(root, title="Technicien SIG", company="", description=FRENCH_POSTING), "Motivation letter")
    assert letter["decision"] == "review" and "employer's name" in letter["reason"]


def test_the_letter_proof_catches_a_change_outside_the_fields():
    values = L.values_for(LETTER_HTML, company="Acme", position="Cartographe", now=NOW)
    good = L.fill(LETTER_HTML, values)
    assert all(c["ok"] for c in L.check(LETTER_HTML, good, values))
    bad = good.replace("est solide", "est exceptionnel")
    assert not next(c for c in L.check(LETTER_HTML, bad, values) if c["check"].startswith("every word"))["ok"]


@pytest.mark.parametrize("title, position", [
    ("Ingénieur SIG (H/F)", "Ingénieur SIG"), ("GIS-Spezialist (m/w/d) Netzdokumentation", "GIS-Spezialist Netzdokumentation"),
    ("Technicien SIG - F/H", "Technicien SIG"), ("Chef de projet SIG H/F - CDI", "Chef de projet SIG"),
    ("GIS Analyst (Ref 1234)", "GIS Analyst"), ("Contract Manager", "Contract Manager"), ("Chef H/Fils", "Chef H/Fils"),
    ("Exploration GIS Analyst (m/f/d)", "Exploration GIS Analyst"), ("Geomatiker (w/m/d)", "Geomatiker"),
])
def test_the_position_is_named_without_the_postings_markers(title, position):
    assert L.clean_position(title) == position


# the owner's rule (2026-12-01): the masculine only, never the feminine beside it
@pytest.mark.parametrize("title, position", [
    ("Coordonnateur(-rice) - Géomatique marine", "Coordonnateur - Géomatique marine"),
    ("Expert(e) SIG / Data (H/F)", "Expert SIG / Data"), ("DESSINATEUR·RICE SIG", "DESSINATEUR SIG"),
    ("Technicien(ne) SIG", "Technicien SIG"), ("Chargé(e) d'études SIG", "Chargé d'études SIG"), ("Expert (e) SIG", "Expert SIG"),
    ("Développeur(euse) SIG", "Développeur SIG"), ("Conseiller(ère) cartographie", "Conseiller cartographie"),
    ("Expert(e)s SIG", "Experts SIG"), ("Chargé.e.s de mission", "Chargés de mission"),
    ("Ingénieur.e géomaticien.ne", "Ingénieur géomaticien"), ("Dessinateur/trice projeteur/euse", "Dessinateur projeteur"),
    ("Technicien-ne topographe", "Technicien topographe"), ("Géomaticien / Géomaticienne", "Géomaticien"),
    ("Technicienne ou Technicien SIG", "Technicien SIG"), ("Dessinateur / Dessinatrice", "Dessinateur"),
    ("Technicienne SIG confirmée", "Technicien SIG confirmé"), ("Cheffe de projet SIG", "Chef de projet SIG"),
    ("Arpenteure-géomètre", "Arpenteur-géomètre"), ("GIS-Spezialist/in", "GIS-Spezialist"), ("Geomatiker:in (m/w/d)", "Geomatiker"),
    # not a feminine form: unchanged
    ("GIS Analyst / Analyste SIG", "GIS Analyst / Analyste SIG"), ("GIS Architect / Architecte SIG", "GIS Architect / Architecte SIG"),
    ("Geomatics Specialist / Spécialiste en géomatique", "Geomatics Specialist / Spécialiste en géomatique"),
    ("Opérateur de foreuse", "Opérateur de foreuse"), ("Administrateur base de données", "Administrateur base de données"),
    ("Photogrammétrie aérienne", "Photogrammétrie aérienne"), ("Technicien SIG 35 heures", "Technicien SIG 35 heures"),
    ("Check-in Agent", "Check-in Agent"), ("Géomètre-Topographe", "Géomètre-Topographe"), ("Data/IT Analyst", "Data/IT Analyst"),
    ("Analyste SIG (e-commerce)", "Analyste SIG (e-commerce)"), ("Responsable SIG", "Responsable SIG"),
])
def test_the_position_is_named_in_the_masculine_only(title, position):
    assert L.clean_position(title) == position


def test_the_letter_and_the_email_name_the_position_in_the_masculine(send_root):
    folder = Path(prepare(send_root, title="Coordonnateur(-rice) SIG (H/F)", company="Bureau Exemple",
                          description=FRENCH_POSTING)["folder"])
    report = json.loads((folder / "changes_report.json").read_text(encoding="utf-8"))
    letter = doc(report, "Motivation letter")
    assert {c["field"]: c["to"] for c in letter["changes"] if c.get("field", "").endswith("position")} == {
        "subject_position": "de Coordonnateur SIG", "body_position": "de Coordonnateur SIG"}
    info = SND.send(send_root, folder, "rh@bureau.example", NOW, dry_run=True)
    assert info["subject"] == "Candidature – Coordonnateur SIG / Jane Doe" and "rice" not in info["preview"]


def test_a_letter_prepared_under_an_older_rule_is_never_sent(send_root, monkeypatch):
    with monkeypatch.context() as before:
        before.setattr(L, "masculine", lambda text: text)  # the rule before 2026-12-01
        folder = Path(prepare(send_root, title="Coordonnateur(-rice) SIG", company="Bureau Exemple",
                              description=FRENCH_POSTING)["folder"])
    with pytest.raises(SND.SendError) as info:
        SND.send(send_root, folder, "rh@bureau.example", NOW, smtp=FakeSMTP)
    assert "Coordonnateur(-rice)" in str(info.value) and SND.PREPARE_AGAIN in str(info.value) and FakeSMTP.sent == []


def test_french_articles_and_dates():
    assert L.with_article("Ingénieur SIG") == "d'Ingénieur SIG" and L.with_article("Hydrographe") == "d'Hydrographe"
    assert L.with_article("Technicien SIG") == "de Technicien SIG"
    assert L.place_date("Tunisie, le 29 juin 2026", datetime(2026, 8, 1)) == "Tunisie, le 1er août 2026"


# ------------------------------------------------------------------------------------------------ the application
def test_what_the_posting_asks_for_and_the_documents_lack_is_listed_for_the_owner(root):
    asks = FRENCH_POSTING + " Merci d'indiquer vos prétentions salariales et de joindre vos relevés de notes."
    report = prepare(root, title="Technicien SIG", company="Bureau Exemple", description=asks)
    assert [r["item"] for r in report["posting_asks_for"]] == ["salary expectations", "transcripts or diploma copies"]
    assert report["status"] == "review"
    saved = json.loads((Path(report["folder"]) / "changes_report.json").read_text(encoding="utf-8"))
    assert saved["documents"][0]["original_file"].endswith("CV_FR.pdf") and saved["masters_verified"]["files"]


def test_each_application_gets_its_own_folder(root):
    a = prepare(root, title="Technicien SIG", company="Bureau Exemple", description=FRENCH_POSTING)
    b = prepare(root, title="Technicien SIG", company="Bureau Exemple", description=FRENCH_POSTING)
    assert a["folder"] != b["folder"] and Path(b["folder"]).name.endswith("-2")
    assert Path(a["folder"]).name == "2026-11-30_Bureau_Exemple_Technicien_SIG"


def test_the_summary_lists_decisions_changes_and_warnings(root):
    text = E.summary(prepare(root, title="Technicien SIG", company="Bureau Exemple", description=FRENCH_POSTING))
    assert "Motivation letter: tailored (fr)" in text and "two different e-mail addresses" in text


def test_the_command_reads_a_posting_file(root, tmp_path, monkeypatch, capsys):
    from geojobbot.main import main
    monkeypatch.setattr(E, "Renderer", FakeRenderer)
    posting = tmp_path / "posting.txt"
    posting.write_text(FRENCH_POSTING, encoding="utf-8")
    code = main(["apply", "--dir", str(root), "--title", "Technicien SIG", "--company", "Bureau Exemple",
                 "--description-file", str(posting)])
    out = capsys.readouterr().out
    assert code == 0 and "READY" in out and "Bureau Exemple" in out
    assert main(["apply", "--dir", str(tmp_path / "none"), "--title", "X"]) == 1  # no masters: said, not guessed
    assert main(["documents", "check", "--dir", str(root)]) == 0


def test_pdf_file_checks():
    assert render.page_count(b"%PDF-1.4 /Type /Pages /Type /Page /Type /Page") == 2
    assert render.words("PROFESSIONAL\nexperience d’une") == render.words("PROFESSIONAL experience d'une")


# ------------------------------------------------------------------------------------------------ owner's corrections
CORRECTED = LETTER_HTML.replace(
    "jane.letters@example.org",
    '<span data-owner-edit="jane.letters@example.org" data-why="the owner\'s instruction: the CV\'s address">jane@example.org</span>')


def install_letter(tmp_path, template, source_html):
    src = tmp_path / "src"
    src.mkdir(exist_ok=True)
    (src / "Motivation_Letter_FR.html").write_text(template, encoding="utf-8")
    FakeRenderer().print(source_html, None, src / "Motivation_Letter_FR.source.pdf")
    return E.init_masters(tmp_path / "apps", {n: src / n for n in ("Motivation_Letter_FR.html", "Motivation_Letter_FR.source.pdf")},
                          NOW, FakeRenderer())


def test_a_correction_the_owner_asked_for_is_checked_with_the_original_put_back(tmp_path):
    manifest = install_letter(tmp_path, CORRECTED, LETTER_HTML)
    checks = {c["check"]: c for c in manifest["checks"]}
    assert any(k.endswith("corrections undone") and c["ok"] for k, c in checks.items())
    assert any('"jane.letters@example.org" becomes "jane@example.org"' in k for k in checks)
    assert L.owner_edits(CORRECTED) == [{"original": "jane.letters@example.org", "corrected": "jane@example.org",
                                         "why": "the owner's instruction: the CV's address"}]


def test_a_correction_does_not_cover_any_other_change(tmp_path):
    sneaky = CORRECTED.replace("est solide", "est exceptionnel")
    with pytest.raises(E.MasterError, match="corrections undone"):
        install_letter(tmp_path, sneaky, LETTER_HTML)


def test_the_corrected_letter_carries_the_correction_and_says_so(root):
    folder = E.master_dir(root)
    page = folder / "Motivation_Letter_FR.html"
    page.chmod(stat.S_IWRITE | stat.S_IREAD)
    page.write_text(CORRECTED, encoding="utf-8")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest["files"]["Motivation_Letter_FR.html"] = E.sha256(page)  # as `documents init` would record it
    (folder / "manifest.json").chmod(stat.S_IWRITE | stat.S_IREAD)
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    letter = doc(prepare(root, title="Technicien SIG", company="Bureau Exemple", description=FRENCH_POSTING), "Motivation letter")
    assert letter["decision"] == "tailored" and "warnings" not in letter  # one address in the CV and the letter
    assert letter["changes"][0] == {"change": "owner's correction in the master", "from": "jane.letters@example.org",
                                    "to": "jane@example.org", "source": "the owner's instruction: the CV's address"}
    assert "jane@example.org" in Path(letter["generated_file"]).read_bytes().decode("utf-8")


# ------------------------------------------------------------------------------------------------ the English letter
LETTER_EN = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Letter</title></head><body>
<p>Jane Doe · jane@example.org</p>
<p><span data-field="recipient">For the attention of the Recruitment Manager</span></p>
<p><span data-field="department">Human Resources Department</span></p>
<p><span data-field="company">Example company</span></p>
<p><span data-field="place_date">Tunisia, 29 June 2026</span></p>
<p>Subject: Application for the position of <span data-field="subject_position">GIS Engineer</span></p>
<p>Dear Sir or Madam, I am writing to apply to join your teams as <span data-field="body_position">a GIS Engineer</span>.
My background in mapping and geographic data processing is solid. Thank you for your attention. Yours faithfully,</p>
</body></html>"""


def test_the_english_letter_takes_english_dates_and_articles():
    values = L.values_for(LETTER_EN, company="Acme", position="Analyst", now=NOW, contact="Ms Smith")
    assert values == {"place_date": "Tunisia, 30 November 2026", "company": "Acme", "subject_position": "Analyst",
                      "body_position": "an Analyst", "recipient": "For the attention of Ms Smith"}
    assert L.with_article("GIS Engineer", "en") == "a GIS Engineer" and L.language_of(LETTER_EN) == "en"
    assert L.values_for(LETTER_HTML, company="X", position="Analyste", now=NOW)["body_position"] == "d'Analyste"


# ------------------------------------------------------------------------------------------------ sending
from geojobbot.documents import sender as SND  # noqa: E402

EMAIL_EN = """Subject: Application – {position} / Jane Doe
CV-File: Jane_Doe-CV_En.pdf
Letter-File: Jane_Doe-Cover_Letter.pdf

Dear Sir or Madam,

Please find enclosed my application for the position of {position}.

Jane Doe
jane@example.org
"""
EMAIL_FR = """Subject: Candidature – {position} / Jane Doe
CV-File: Jane_Doe-CV_Fr.pdf
Letter-File: Jane_Doe-Lettre_de_motivation.pdf

Madame, Monsieur,

Je vous adresse ma candidature au poste de {position}.

Jane Doe
jane@example.org
"""


class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        pass

    def login(self, user, password):
        assert user == "jane@example.org" and password == "app-password"

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)
        return {}


@pytest.fixture
def send_root(tmp_path, monkeypatch):
    """Masters in both languages, one address everywhere, and mail settings in the folder's .smtp.env."""
    for key in ("SMTP_FROM", "SMTP_USER", "SMTP_PASSWORD", "SMTP_HOST", "SMTP_PORT", "SMTP_NAME"):
        monkeypatch.delenv(key, raising=False)
    src = tmp_path / "src"
    src.mkdir()
    renderer = FakeRenderer()
    for name, values in (("CV_EN", EN), ("CV_FR", FR)):
        (src / f"{name}.html").write_text(CV_HTML.format(**values), encoding="utf-8")
        renderer.print(CV_HTML.format(**values), None, src / f"{name}.pdf")
    files = {"Motivation_Letter_FR.html": CORRECTED, "Motivation_Letter_EN.html": LETTER_EN, "Email_EN.txt": EMAIL_EN,
             "Email_FR.txt": EMAIL_FR}
    for name, text in files.items():
        (src / name).write_text(text, encoding="utf-8")
    apps = tmp_path / "applications"
    E.init_masters(apps, {n: src / n for n in ["CV_EN.html", "CV_FR.html", "CV_EN.pdf", "CV_FR.pdf", *files]}, NOW, renderer)
    (apps / ".smtp.env").write_text("SMTP_FROM=jane@example.org\nSMTP_USER=jane@example.org\nSMTP_PASSWORD=app-password\n"
                                    "SMTP_NAME=Jane Doe\n", encoding="utf-8")
    FakeSMTP.sent = []
    yield apps
    for path in E.master_dir(apps).iterdir():
        path.chmod(stat.S_IWRITE | stat.S_IREAD)


def test_each_application_is_sent_in_its_own_language(send_root):
    en = prepare(send_root, title="Exploration GIS Analyst (m/f/d)", company="Northern Gold", description=MINING_POSTING)
    fr = prepare(send_root, title="Technicien SIG (H/F)", company="Bureau Exemple", description=FRENCH_POSTING)
    assert en["status"] == fr["status"] == "ready"
    sent_en = SND.send(send_root, Path(en["folder"]), "jobs@northern.example", NOW, smtp=FakeSMTP)
    sent_fr = SND.send(send_root, Path(fr["folder"]), "rh@bureau.example", NOW, smtp=FakeSMTP)
    msg_en, msg_fr = FakeSMTP.sent
    assert msg_en["Subject"] == "Application – Exploration GIS Analyst / Jane Doe" and msg_en["From"] == "Jane Doe <jane@example.org>"
    assert [p.get_filename() for p in msg_en.iter_attachments()] == ["Jane_Doe-CV_En.pdf", "Jane_Doe-Cover_Letter.pdf"]
    assert "position of Exploration GIS Analyst." in msg_en.get_body(("plain",)).get_content()
    assert msg_fr["Subject"] == "Candidature – Technicien SIG / Jane Doe"
    assert [p.get_filename() for p in msg_fr.iter_attachments()] == ["Jane_Doe-CV_Fr.pdf", "Jane_Doe-Lettre_de_motivation.pdf"]
    attached_cv = next(msg_fr.iter_attachments()).get_content()
    assert attached_cv == Path(doc(fr, "CV")["generated_file"]).read_bytes()  # the very file that was checked
    assert (sent_en["language"], sent_fr["language"]) == ("en", "fr")
    assert json.loads((Path(en["folder"]) / "sent.json").read_text(encoding="utf-8"))[0]["to"] == "jobs@northern.example"


def test_an_application_is_never_sent_twice_to_the_same_address_but_a_test_may_repeat(send_root):
    folder = Path(prepare(send_root, title="Technicien SIG", company="Bureau Exemple", description=FRENCH_POSTING)["folder"])
    for _ in range(2):
        SND.send(send_root, folder, "me@test.example", NOW, test=True, smtp=FakeSMTP)
    assert [m["Subject"].startswith("[TEST] ") for m in FakeSMTP.sent] == [True, True]
    SND.send(send_root, folder, "rh@bureau.example", NOW, smtp=FakeSMTP)
    with pytest.raises(SND.SendError, match="already sent to rh@bureau.example"):
        SND.send(send_root, folder, "RH@bureau.example", NOW, smtp=FakeSMTP)


def test_nothing_is_sent_for_an_application_that_needs_review(send_root):
    german = Path(prepare(send_root, title="GIS-Spezialist", company="Netz GmbH", description=GERMAN_POSTING)["folder"])
    with pytest.raises(SND.SendError, match="needs review first.*never translated"):
        SND.send(send_root, german, "hr@netz.example", NOW, smtp=FakeSMTP)
    asks = Path(prepare(send_root, title="Technicien SIG", company="Bureau Exemple",
                        description=FRENCH_POSTING + " Merci d'indiquer vos prétentions salariales.")["folder"])
    with pytest.raises(SND.SendError, match="salary expectations"):
        SND.send(send_root, asks, "rh@bureau.example", NOW, smtp=FakeSMTP)
    assert FakeSMTP.sent == []


def test_a_document_changed_after_its_checks_is_not_sent(send_root):
    report = prepare(send_root, title="Technicien SIG", company="Bureau Exemple", description=FRENCH_POSTING)
    Path(doc(report, "CV")["generated_file"]).write_bytes(b"%PDF-1.4 edited by hand %%EOF")
    with pytest.raises(SND.SendError, match="changed after it was generated"):
        SND.send(send_root, Path(report["folder"]), "rh@bureau.example", NOW, smtp=FakeSMTP)


def test_one_address_everywhere_or_nothing_is_sent(send_root):
    folder = Path(prepare(send_root, title="Technicien SIG", company="Bureau Exemple", description=FRENCH_POSTING)["folder"])
    (send_root / ".smtp.env").write_text("SMTP_FROM=jane.other@example.org\nSMTP_USER=x\nSMTP_PASSWORD=y\n", encoding="utf-8")
    with pytest.raises(SND.SendError, match="documents give jane@example.org, not the sender address jane.other@example.org"):
        SND.send(send_root, folder, "rh@bureau.example", NOW, smtp=FakeSMTP)


def test_without_a_mail_account_it_composes_but_does_not_send(send_root):
    folder = Path(prepare(send_root, title="Technicien SIG", company="Bureau Exemple", description=FRENCH_POSTING)["folder"])
    (send_root / ".smtp.env").write_text("SMTP_FROM=jane@example.org\nSMTP_USER=jane@example.org\nSMTP_PASSWORD=\n", encoding="utf-8")
    preview = SND.send(send_root, folder, "rh@bureau.example", NOW, dry_run=True, smtp=FakeSMTP)
    assert preview["sent"] is False and "Je vous adresse ma candidature au poste de Technicien SIG" in preview["preview"]
    with pytest.raises(SND.SendError, match="SMTP_PASSWORD"):
        SND.send(send_root, folder, "rh@bureau.example", NOW, smtp=FakeSMTP)
    assert FakeSMTP.sent == [] and not (folder / "sent.json").exists()


def test_the_mail_server_refusing_is_reported_without_its_exchange(send_root):
    import smtplib

    class Refusing(FakeSMTP):
        def login(self, user, password):
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted app-password")

    folder = Path(prepare(send_root, title="Technicien SIG", company="Bureau Exemple", description=FRENCH_POSTING)["folder"])
    with pytest.raises(SND.SendError) as info:
        SND.send(send_root, folder, "rh@bureau.example", NOW, smtp=Refusing)
    assert "SMTPAuthenticationError" in str(info.value) and "app-password" not in str(info.value)


@pytest.mark.parametrize("text, address", [
    ("Send your CV to rh@bureau.example before Friday.", "rh@bureau.example"),
    ("Apply at careers@x.example. Questions: noreply@x.example", "careers@x.example"),
    ("Apply at a@x.example or b@x.example", None),  # two: the owner chooses
    ("Apply on our careers page.", None),
])
def test_the_address_to_apply_to_is_read_from_the_posting_never_guessed(text, address):
    assert SND.recipient_from_posting(text) == address


# ------------------------------------------------------------------------------------------------ automatic applications
from datetime import timedelta  # noqa: E402

from conftest import make_settings  # noqa: E402

from geojobbot.documents import autosend as AS  # noqa: E402
from geojobbot.storage.base import LocalStore  # noqa: E402
from geojobbot.storage.state import StateManager  # noqa: E402
from geojobbot.utils.dates import to_iso  # noqa: E402
from geojobbot.utils.text import job_code  # noqa: E402

APPLY_TO = " Envoyez votre candidature à rh@bureau.example avant la fin du mois."


class FakeNotifier:
    def __init__(self):
        self.messages = []

    def send(self, text, reply_markup=None, silent=False):
        self.messages.append((text, reply_markup))
        return True, None


def high_job(cid, title="Technicien SIG", company="Bureau Exemple", **extra):
    return {"canonical_id": cid, "title": title, "company": company, "tier": "high", "score": 82, "notified": True,
            "location_raw": "Tunis, Tunisie", "url": f"https://jobs.example/{cid}", "last_seen": to_iso(NOW),
            "matched_skills": ["QGIS"], "matched_domains": ["GIS"], **extra}


@pytest.fixture
def cloud(send_root, tmp_path, monkeypatch):
    """A bucket holding the masters, the mail account in the environment (as GitHub secrets give it), auto-send on."""
    for key, value in (("SMTP_FROM", "jane@example.org"), ("SMTP_USER", "jane@example.org"), ("SMTP_PASSWORD", "app-password")):
        monkeypatch.setenv(key, value)
    manager = StateManager(LocalStore(str(tmp_path / "bucket")), "")
    AS.upload_masters(manager, send_root)
    settings = make_settings(auto_send=True, telegram_buttons=True, dry_run=False)
    settings.muted_terms, settings.alerts_paused = [], False
    return manager, settings


def autosend_run(manager, settings, state, texts, now, prefs=None):
    from geojobbot.core.prefs import load_prefs
    notifier = FakeNotifier()
    counts = AS.run(manager, state, prefs if prefs is not None else load_prefs(manager), settings, notifier, now, texts,
                    renderer=FakeRenderer(), smtp=FakeSMTP)
    return counts, notifier


def test_an_application_is_announced_then_sent_after_the_veto_window(cloud):
    manager, settings = cloud
    state = {"jobs": {"ft:1": high_job("ft:1")}}
    texts = {"ft:1": FRENCH_POSTING + APPLY_TO}
    counts, notifier = autosend_run(manager, settings, state, texts, NOW)
    code = job_code("ft:1")
    assert counts["autosend_announced"] == 1 and FakeSMTP.sent == []
    entry = AS.load_book(manager)["ft:1"]
    assert entry["status"] == "pending" and entry["to"] == "rh@bureau.example" and entry["language"] == "fr"
    assert entry["send_after"] == to_iso(NOW + timedelta(hours=3))
    text, buttons = notifier.messages[0]
    assert "Application ready to send" in text and f"/stopsend {code}" in text
    assert buttons == {"inline_keyboard": [[{"text": "✋ Stop sending", "callback_data": f"s|{code}"}]]}
    assert manager.store.list_keys(f"applications/generated/{code}/")  # the documents wait in the bucket
    counts, _ = autosend_run(manager, settings, state, texts, NOW + timedelta(hours=2))  # still inside the window
    assert FakeSMTP.sent == [] and AS.load_book(manager)["ft:1"]["status"] == "pending"
    counts, notifier = autosend_run(manager, settings, state, texts, NOW + timedelta(hours=3, minutes=5))
    assert counts["autosend_sent"] == 1 and AS.load_book(manager)["ft:1"]["status"] == "sent"
    msg = FakeSMTP.sent[0]
    assert msg["To"] == "rh@bureau.example" and msg["Subject"] == "Candidature – Technicien SIG / Jane Doe"
    assert "Sent" in notifier.messages[0][0]
    applied = manager.read_json("state/prefs.json")["applied"]["ft:1"]
    assert applied["auto_sent"] is True and applied["status"] == "applied" and applied["sent_to"] == "rh@bureau.example"
    autosend_run(manager, settings, state, texts, NOW + timedelta(hours=9))
    assert len(FakeSMTP.sent) == 1  # never twice


def test_an_application_announced_under_an_older_rule_is_prepared_again_before_it_goes(cloud, monkeypatch):
    manager, settings = cloud
    state = {"jobs": {"ft:1": high_job("ft:1", title="Coordonnateur(-rice) SIG")}}
    texts = {"ft:1": FRENCH_POSTING + APPLY_TO}
    with monkeypatch.context() as before:
        before.setattr(L, "masculine", lambda text: text)  # announced under the rule before 2026-12-01
        autosend_run(manager, settings, state, texts, NOW)
    code = job_code("ft:1")
    old = json.loads(manager.store.get_bytes(f"applications/generated/{code}/changes_report.json"))
    assert SND.stale_position(old) == "de Coordonnateur(-rice) SIG"
    counts, notifier = autosend_run(manager, settings, state, texts, NOW + timedelta(hours=3, minutes=5))
    assert counts["autosend_sent"] == 1 and FakeSMTP.sent[0]["Subject"] == "Candidature – Coordonnateur SIG / Jane Doe"
    new = json.loads(manager.store.get_bytes(f"applications/generated/{code}/changes_report.json"))
    assert SND.stale_position(new) is None  # the bucket holds what went out
    assert json.loads(manager.store.get_bytes(f"applications/generated/{code}/sent.json"))[0]["subject"].endswith("Coordonnateur SIG / Jane Doe")


def test_the_announcement_says_how_the_position_will_be_named(cloud):
    manager, settings = cloud
    state = {"jobs": {"ft:1": high_job("ft:1", title="Expert(e) SIG (H/F)")}}
    _, notifier = autosend_run(manager, settings, state, {"ft:1": FRENCH_POSTING + APPLY_TO}, NOW)
    assert "Named in the letter and e-mail: Expert SIG" in notifier.messages[0][0]
    state = {"jobs": {"ft:2": high_job("ft:2", company="Autre Bureau")}}
    _, notifier = autosend_run(manager, settings, state, {"ft:2": FRENCH_POSTING + APPLY_TO.replace("rh@", "rh2@")}, NOW)
    assert "Named in" not in notifier.messages[0][0]  # the posting's title is the name already


def test_a_stop_a_hide_or_a_pause_keeps_the_application_from_going(cloud):
    manager, settings = cloud
    state = {"jobs": {"ft:1": high_job("ft:1"), "ft:2": high_job("ft:2", company="Autre Bureau"),
                      "ft:3": high_job("ft:3", company="Troisième Bureau")}}
    texts = {cid: FRENCH_POSTING + APPLY_TO.replace("rh@", f"rh{cid[-1]}@") for cid in state["jobs"]}
    autosend_run(manager, settings, state, texts, NOW)
    assert {e["status"] for e in AS.load_book(manager).values()} == {"pending"}
    prefs = {"autosend_stop": {job_code("ft:1"): to_iso(NOW)}, "hidden": ["ft:2"], "applied": {}}
    later = NOW + timedelta(hours=4)
    counts, notifier = autosend_run(manager, settings, state, texts, later, prefs)
    assert AS.load_book(manager)["ft:1"]["status"] == "stopped" and AS.load_book(manager)["ft:2"]["status"] == "cancelled"
    assert AS.load_book(manager)["ft:3"]["status"] == "sent" and len(FakeSMTP.sent) == 1
    assert sum("Not sent" in t for t, _ in notifier.messages) == 2
    state["jobs"]["ft:4"] = high_job("ft:4", company="Quatrième Bureau")
    texts["ft:4"] = FRENCH_POSTING + APPLY_TO.replace("rh@", "rh4@")
    autosend_run(manager, settings, state, texts, later)
    settings.alerts_paused = True
    counts, notifier = autosend_run(manager, settings, state, texts, later + timedelta(hours=4))
    assert AS.load_book(manager)["ft:4"]["status"] == "pending" and notifier.messages == []  # held while paused, not dropped
    settings.alerts_paused = False
    autosend_run(manager, settings, state, texts, later + timedelta(hours=5))
    assert AS.load_book(manager)["ft:4"]["status"] == "sent"


def test_only_ready_high_matches_with_one_address_and_one_application_per_employer(cloud):
    manager, settings = cloud
    state = {"jobs": {
        "a:1": high_job("a:1"),
        "a:2": high_job("a:2", title="Cartographe"),                        # same employer as a:1
        "b:1": high_job("b:1", company="Netz GmbH", title="GIS-Spezialist"),  # German: no German CV
        "c:1": high_job("c:1", company="Possible Co", tier="possible"),
        "d:1": high_job("d:1", company="Quiet Co", notified=False),          # never alerted: the owner has not seen it
        "e:1": high_job("e:1", company="Form Co"),                           # no address: applied through a form
    }}
    texts = {"a:1": FRENCH_POSTING + APPLY_TO, "a:2": FRENCH_POSTING + APPLY_TO.replace("rh@", "carto@"),
             "b:1": GERMAN_POSTING + " Bewerbung an jobs@netz.example", "c:1": FRENCH_POSTING + " rh@possible.example",
             "d:1": FRENCH_POSTING + " rh@quiet.example", "e:1": FRENCH_POSTING}
    counts, notifier = autosend_run(manager, settings, state, texts, NOW)
    book = AS.load_book(manager)
    assert set(book) == {"a:1", "b:1"} and book["a:1"]["status"] == "pending"
    assert book["b:1"]["status"] == "skipped" and "never translated" in book["b:1"]["reason"]
    assert counts["autosend_employer_recent"] == 1 and counts["autosend_no_address"] == 1
    assert len(notifier.messages) == 1  # only the application that will really go out is announced
    autosend_run(manager, settings, state, texts, NOW + timedelta(hours=1))
    assert set(AS.load_book(manager)) == {"a:1", "b:1"}  # a skipped job is not tried again


def test_without_masters_in_the_bucket_nothing_happens(send_root, tmp_path, monkeypatch):
    manager = StateManager(LocalStore(str(tmp_path / "empty")), "")
    settings = make_settings(auto_send=True, dry_run=False)
    settings.muted_terms, settings.alerts_paused = [], False
    counts, notifier = autosend_run(manager, settings, {"jobs": {"ft:1": high_job("ft:1")}},
                                    {"ft:1": FRENCH_POSTING + APPLY_TO}, NOW, {})
    assert counts == {"autosend_no_masters": 1} and notifier.messages == []
    off = make_settings(auto_send=False)
    assert AS.run(manager, {"jobs": {}}, {}, off, FakeNotifier(), NOW, {}) == {}


def test_stopsend_from_a_typed_command():
    from test_commands import setup  # noqa: E402
    proc, _, _, _ = setup([], [])
    code = job_code("ft:1")
    proc.state["autosend"] = {"ft:1": {"code": code, "status": "pending", "title": "Technicien SIG", "company": "Bureau"}}
    assert "Stopped" in proc.cmd_stopsend(code)[0] and code in proc.prefs["autosend_stop"]
    proc.state["autosend"]["ft:1"]["status"] = "sent"
    assert "already sent" in proc.cmd_stopsend(code)[0]
    assert "Usage" in proc.cmd_stopsend("zzzzz")[0]


# ------------------------------------------------------------------------------------------------ /sendto: the owner gives the address
JOBS = {"ft:1": high_job("ft:1"), "ft:2": high_job("ft:2", title="Cartographe", company="Autre Bureau")}


def by_code(code):
    return next((rec for cid, rec in JOBS.items() if job_code(cid) == code), None)


def test_sendto_reads_one_job_per_line_and_never_guesses():
    c1, c2 = job_code("ft:1"), job_code("ft:2")
    text = (f"{c1} hr@bureau.example\nsend {c2} to jobs@autre.example and Recruiter@autre.example.\n"
            f"hr@nobody.example\n{c1} {c2} both@x.example\nzzzzz hr@x.example\n{c1}")
    requests, problems = AS.parse_sendto(text, by_code)
    assert [(r["cid"], r["to"]) for r in requests] == [("ft:1", ["hr@bureau.example"]),
                                                      ("ft:2", ["jobs@autre.example", "recruiter@autre.example"])]
    assert len(problems) == 4  # an address with no job, two jobs on a line, an unknown code, a code with no address
    assert AS.parse_sendto(f"{c1} " + " ".join(f"a{i}@x.example" for i in range(6)), by_code)[1]  # at most 5


def test_a_requested_application_goes_out_in_the_next_run_without_the_veto(cloud):
    manager, settings = cloud
    state = {"jobs": {"ft:1": high_job("ft:1", notified=False)}}  # no address in the posting, never alerted: the owner asks
    texts = {"ft:1": FRENCH_POSTING}
    prefs = {"autosend_requests": {"ft:1": {"code": job_code("ft:1"), "to": ["hr@bureau.example", "boss@bureau.example"],
                                            "at": to_iso(NOW)}}}
    counts, notifier = autosend_run(manager, settings, state, texts, NOW, prefs)
    assert counts["autosend_sent"] == 1 and len(FakeSMTP.sent) == 1
    assert FakeSMTP.sent[0]["To"] == "hr@bureau.example, boss@bureau.example"  # one e-mail to every address given
    entry = AS.load_book(manager)["ft:1"]
    assert entry["status"] == "sent" and entry["requested"] and entry["request_at"] == to_iso(NOW)
    assert "Sent" in notifier.messages[0][0]
    autosend_run(manager, settings, state, texts, NOW + timedelta(hours=1), prefs)
    assert len(FakeSMTP.sent) == 1  # the same request is handled once


def test_a_request_that_needs_review_is_reported_not_sent_and_a_pause_holds_it(cloud):
    manager, settings = cloud
    state = {"jobs": {"b:1": high_job("b:1", company="Netz GmbH", title="GIS-Spezialist")}}
    req = {"autosend_requests": {"b:1": {"code": job_code("b:1"), "to": ["hr@netz.example"], "at": to_iso(NOW)}}}
    settings.alerts_paused = True
    autosend_run(manager, settings, state, {"b:1": GERMAN_POSTING}, NOW, req)
    assert "b:1" not in AS.load_book(manager)  # held while paused
    settings.alerts_paused = False
    counts, notifier = autosend_run(manager, settings, state, {"b:1": GERMAN_POSTING}, NOW, req)
    assert AS.load_book(manager)["b:1"]["status"] == "skipped" and FakeSMTP.sent == []
    assert "It needs you" in notifier.messages[0][0] and "never translated" in notifier.messages[0][0]


def test_the_sendto_command_queues_and_says_so():
    from test_commands import setup  # noqa: E402
    proc, _, _, _ = setup([], [])
    proc.state["jobs"].update(JOBS)
    proc.settings.auto_send = True
    c1 = job_code("ft:1")
    reply = proc.cmd_sendto(f"{c1} hr@bureau.example")[0]
    assert "Queued to send" in reply and "hr@bureau.example" in reply
    assert proc.prefs["autosend_requests"]["ft:1"]["to"] == ["hr@bureau.example"]
    proc.state["autosend"] = {"ft:1": {"status": "sent", "to": "hr@bureau.example"}}
    assert "not again" in proc.cmd_sendto(f"{c1} hr@bureau.example")[0]
    assert "Usage" in proc.cmd_sendto("hello")[0]
    proc.settings.auto_send = False
    assert "AUTO_SEND is off" in proc.cmd_sendto(f"{job_code('ft:2')} a@b.example")[0]


def test_a_plain_message_with_a_code_and_an_address_is_a_sendto():
    from geojobbot.notifications.intents import interpret
    c1 = job_code("ft:1")
    assert interpret(f"send {c1} to hr@bureau.example", lambda t: t == c1) == ("sendto", f"send {c1} to hr@bureau.example")
    assert interpret("write to hr@bureau.example", lambda t: False)[0] != "sendto"  # no job: not a request


def test_sendto_by_title_with_several_jobs_on_one_line():
    from test_commands import job as stored_job
    from test_commands import setup
    jobs = [stored_job("a:1", "GIS Engineer", company="Acme Mapping", last_seen=to_iso(NOW)),
            stored_job("b:1", "Cartographer", company="Atlas Maps", last_seen=to_iso(NOW)),
            stored_job("c:1", "GIS Analyst", company="One", last_seen=to_iso(NOW)),
            stored_job("c:2", "GIS Analyst", company="Two", last_seen=to_iso(NOW))]
    proc, _, _, _ = setup([], jobs)
    proc.now, proc.settings.auto_send = NOW, True
    reply = proc.cmd_sendto("send GIS Engineer to badlands@gmail.com Cartographer to linda@gmail.com")[0]
    assert proc.prefs["autosend_requests"]["a:1"]["to"] == ["badlands@gmail.com"]
    assert proc.prefs["autosend_requests"]["b:1"]["to"] == ["linda@gmail.com"]
    assert "Acme Mapping" in reply and "Atlas Maps" in reply


def test_an_address_without_its_at_sign_is_refused_never_repaired():
    from test_commands import job as stored_job
    from test_commands import setup
    proc, _, _, _ = setup([], [stored_job("a:1", "GIS Engineer", company="Acme", last_seen=to_iso(NOW)),
                               stored_job("b:1", "Cartographer", company="Atlas", last_seen=to_iso(NOW))])
    proc.now, proc.settings.auto_send = NOW, True
    reply = proc.cmd_sendto("send GIS Engineer to badlands.gmail.com Cartographer to linda@gmail.com")[0]
    assert "badlands.gmail.com” is not an e-mail address" in reply
    assert list(proc.prefs["autosend_requests"]) == ["b:1"]  # the other job still goes
    assert "badlands@gmail.com" not in reply
    for typo in ("linda@gmail", "linda.gmail.com", "linda gmail.com"):
        assert "a:1" not in parse_titles(f"GIS Engineer to {typo}", proc)[0]


def parse_titles(text, proc):
    requests, problems = AS.parse_sendto(text, proc._by_code, proc._by_title)
    return [r["cid"] for r in requests], problems


def test_a_title_that_fits_several_jobs_lists_them_and_queues_none():
    from test_commands import job as stored_job
    from test_commands import setup
    proc, _, _, _ = setup([], [stored_job("c:1", "GIS Analyst", company="One", last_seen=to_iso(NOW)),
                               stored_job("c:2", "GIS Analyst", company="Two", last_seen=to_iso(NOW)),
                               stored_job("d:1", "Senior GIS Analyst", company="Three", last_seen=to_iso(NOW))])
    proc.now = NOW
    reply = proc.cmd_sendto("send GIS Analyst to hr@x.example")[0]
    assert reply.startswith("Nothing queued.") and job_code("c:1") in reply and job_code("c:2") in reply
    assert "autosend_requests" not in proc.prefs or not proc.prefs["autosend_requests"]
    assert parse_titles("send Senior GIS Analyst to hr@x.example", proc)[0] == ["d:1"]  # the exact title decides
    assert parse_titles(f"send {job_code('c:2')} to hr@x.example", proc)[0] == ["c:2"]  # a code always works
    assert "no current match" in parse_titles("send Hydrographer to hr@x.example", proc)[1][0]


# ------------------------------------------------------------------------------------------------ the separate send run
def test_the_scraper_run_announces_and_only_the_send_run_sends(cloud):
    from geojobbot.core.prefs import load_prefs
    manager, settings = cloud
    state = {"jobs": {"ft:1": high_job("ft:1")}}
    texts = {"ft:1": FRENCH_POSTING + APPLY_TO}
    counts = AS.announce(manager, state, load_prefs(manager), settings, FakeNotifier(), NOW, texts, renderer=FakeRenderer())
    assert counts["autosend_announced"] == 1 and "autosend" not in state  # the book has its own object, not the state
    later = NOW + timedelta(hours=4)
    AS.announce(manager, state, load_prefs(manager), settings, FakeNotifier(), later, texts, renderer=FakeRenderer())
    assert FakeSMTP.sent == []  # a scraper run never sends, even past the window
    assert AS.has_work(manager, {}, later) and not AS.has_work(manager, {}, NOW + timedelta(hours=1))
    counts = AS.send_due(manager, state, load_prefs(manager), settings, FakeNotifier(), later, texts, renderer=FakeRenderer(), smtp=FakeSMTP)
    assert counts["autosend_sent"] == 1 and len(FakeSMTP.sent) == 1
    assert not AS.has_work(manager, {}, later)


def test_a_sendto_request_is_work_for_the_send_run_until_it_is_handled(cloud):
    from geojobbot.core.prefs import load_prefs, save_prefs
    manager, settings = cloud
    state = {"jobs": {"ft:1": high_job("ft:1", notified=False)}}
    prefs = load_prefs(manager)
    prefs["autosend_requests"] = {"ft:1": {"code": job_code("ft:1"), "to": ["hr@bureau.example"], "at": to_iso(NOW)}}
    save_prefs(manager, prefs)
    assert AS.has_work(manager, load_prefs(manager), NOW)
    AS.send_due(manager, state, load_prefs(manager), settings, FakeNotifier(), NOW, {"ft:1": FRENCH_POSTING},
                renderer=FakeRenderer(), smtp=FakeSMTP)
    assert len(FakeSMTP.sent) == 1 and not AS.has_work(manager, load_prefs(manager), NOW)


def test_two_runs_writing_the_book_at_once_lose_nothing(cloud):
    manager, _ = cloud
    mine, theirs = AS.load_book(manager), AS.load_book(manager)
    theirs["b:1"] = {"status": "pending", "code": "bbbbb"}
    AS.save_book(manager, theirs, {"b:1"})                    # the scraper announced meanwhile
    mine["a:1"] = {"status": "sent", "code": "aaaaa"}
    AS.save_book(manager, mine, {"a:1"})                      # the send run's write finds a newer book and merges
    assert set(AS.load_book(manager)) == {"a:1", "b:1"}


def test_the_book_starts_from_the_one_kept_in_the_state_before():
    from geojobbot.storage.base import LocalStore
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        manager = StateManager(LocalStore(tmp), "")
        old = {"autosend": {"x:1": {"status": "sent", "to": "hr@x.example"}}}
        assert AS.load_book(manager, old) == old["autosend"]   # nothing stored yet: the state's book
        AS.save_book(manager, AS.load_book(manager, old), {"x:1"})
        assert AS.load_book(manager, {"autosend": {}}) == old["autosend"]  # from then on, the stored one


def test_send_due_check_says_whether_a_send_run_has_work(cloud, monkeypatch, capsys):
    from geojobbot import main as M
    manager, _ = cloud
    monkeypatch.setattr(M, "build_store", lambda settings: manager.store)
    monkeypatch.setenv("AUTO_SEND", "true")
    assert M.main(["send-due", "--check"]) == 3 and "nothing to send" in capsys.readouterr().out
    book = AS.load_book(manager)
    book["ft:1"] = {"status": "pending", "code": "abcde", "send_after": to_iso(NOW)}
    AS.save_book(manager, book, {"ft:1"})
    assert M.main(["send-due", "--check"]) == 0
    monkeypatch.setenv("AUTO_SEND", "false")
    assert M.main(["send-due", "--check"]) == 3  # switched off: never work


def test_sendto_starts_the_send_run_not_a_scrape(monkeypatch):
    from test_commands import job as stored_job
    from test_commands import setup
    proc, _, _, _ = setup([], [stored_job("a:1", "GIS Engineer", company="Acme", last_seen=to_iso(NOW))])
    proc.now, proc.settings.auto_send = NOW, True
    calls = []

    class Session:
        def post(self, url, **kw):
            calls.append(url)
            return type("R", (), {"status_code": 204})()

    proc.session = Session()
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    reply = proc.cmd_sendto(f"{job_code('a:1')} hr@acme.example")[0]
    assert calls == ["https://api.github.com/repos/o/r/actions/workflows/send.yml/dispatches"]
    assert "Send run started" in reply
