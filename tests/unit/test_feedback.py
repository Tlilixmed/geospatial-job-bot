"""Feedback that carries a reason: /hide code location|level|field, /relevant, what learning takes from each, the 🧠 badge."""
from pathlib import Path

import pytest
from conftest import NOW, make_settings
from test_commands import Replies, job, setup
from test_insights import labelled_prefs

from geojobbot.core.prefs import apply_prefs, load_prefs
from geojobbot.insights.learning import HIDE_REASONS, KINDS, POSITIVE_WEIGHT, RELEVANT_WEIGHT, build_model, features, reason_counts
from geojobbot.notifications.commands import HIDE_REASON_NOTES, HIDE_USAGE, CommandProcessor
from geojobbot.notifications.intents import HIDE_REASON_RES, HIDE_REASON_WORDS, hide_reason_in, interpret
from geojobbot.notifications.telegram import format_digest
from geojobbot.utils.text import job_code

AT = NOW.isoformat()
# build_model(labelled_prefs(), {}) as computed by the version before reasons existed
OLD_MODEL = {"company:leidos": -3.6, "company:scanco": 4.0, "skill:ArcGIS": -3.6, "skill:TerraScan": 4.0, "word:analyst": -3.6,
             "word:defence": -3.6, "word:gis": -3.6, "word:lidar": 4.0, "word:programs": -3.6, "word:technician": 4.0}


def without_country(model: dict) -> dict:
    return {feature: weight for feature, weight in model.items() if not feature.startswith("country:")}


def with_hides(reason, n=2):
    """labelled_prefs() plus `n` hides of a job the user would otherwise like, in Germany, for `reason`."""
    prefs = labelled_prefs()
    for i in range(n):
        prefs["hidden"].append(f"g:{i}")
        prefs["hidden_info"][f"g:{i}"] = {"title": "LiDAR Technician", "company": "ScanCo", "country": "Germany", "skills": ["TerraScan"],
                                          "domains": ["LiDAR"], "at": AT, **({"reason": reason} if reason else {})}
    return prefs


def test_prefs_without_reasons_give_exactly_the_numbers_they_gave_before():
    assert build_model(labelled_prefs(), {}) == OLD_MODEL
    assert build_model({**labelled_prefs(), "relevant": {}}, {}) == OLD_MODEL
    # the base-rate case of test_run_order, with countries: two applications against ten hides
    applied = {f"a:{i}": {"title": "GIS Analyst", "company": f"Firm {i}", "country": "Canada", "at": AT} for i in range(2)}
    hidden = {f"h:{i}": {"title": "GIS Sales Representative", "company": f"Shop {i}", "country": "Germany" if i < 4 else "Canada",
                         "skills": ["ArcGIS"], "at": AT} for i in range(10)}
    assert build_model({"applied": applied, "hidden": list(hidden), "hidden_info": hidden}, {}) == {
        "country:Germany": -4.0, "skill:ArcGIS": -5.0, "word:analyst": 3.0, "word:representative": -5.0, "word:sales": -5.0}


def test_a_hide_for_its_location_moves_only_the_country_weight():
    model = build_model(with_hides("location"), {})
    assert without_country(model) == OLD_MODEL  # the title, the skill and the employer the user likes are untouched
    assert model["country:Germany"] < 0
    plain = build_model(with_hides(None), {})  # the same two hides without a reason: the audit's unfair case
    assert plain["word:lidar"] < OLD_MODEL["word:lidar"] and plain["skill:TerraScan"] < OLD_MODEL["skill:TerraScan"]
    assert plain["company:scanco"] < OLD_MODEL["company:scanco"] and plain["country:Germany"] < 0
    # the minimum of four labels holds per kind of feature: location hides cannot unlock title weights by their number
    few = {"applied": {"p:1": {"title": "LiDAR Technician", "country": "Canada", "at": AT},
                       "p:2": {"title": "LiDAR Technician", "country": "Canada", "at": AT}},
           "hidden": ["g:0", "g:1"], "hidden_info": with_hides("location")["hidden_info"]}
    assert build_model(few, {}) == {"country:Germany": -3.0, "country:Canada": 3.0}
    # the current job record is preferred to the snapshot, as before, and the reason still applies to it
    jobs = {"g:0": {"title": "LiDAR Technician", "company": "ScanCo", "country": "Austria"},
            "g:1": {"title": "LiDAR Technician", "company": "ScanCo", "country": "Austria"}}
    moved = build_model(with_hides("location"), jobs)
    assert without_country(moved) == OLD_MODEL and moved["country:Austria"] < 0 and "country:Germany" not in moved


def test_a_hide_for_its_level_moves_nothing_and_is_counted():
    prefs = with_hides("level", n=5)
    assert build_model(prefs, {}) == OLD_MODEL
    assert reason_counts(prefs) == {"level": 5, None: 3}
    only_level = {"hidden": [f"g:{i}" for i in range(5)], "hidden_info": prefs["hidden_info"]}
    assert build_model(only_level, {}) == {}


def test_a_hide_for_the_wrong_field_behaves_like_a_hide_without_a_reason():
    assert build_model(with_hides("field"), {}) == build_model(with_hides(None), {}) != OLD_MODEL
    assert build_model(with_hides("a reason from a newer version"), {}) == build_model(with_hides(None), {})
    assert HIDE_REASONS["field"] == KINDS and {f.split(":")[0] for f in features(
        {"title": "GIS Analyst", "company": "Acme", "country": "Canada", "skills": ["QGIS"], "domains": ["GIS"]})} == set(KINDS)


def marked(key):
    """Three plain hides, and two photogrammetry jobs recorded under `key` ('applied' or 'relevant')."""
    prefs = labelled_prefs()
    liked = {f"q:{i}": {"title": "Photogrammetry Engineer", "company": f"Firm {i}", "at": AT} for i in range(2)}
    return {"applied": liked if key == "applied" else {}, "relevant": liked if key == "relevant" else {},
            "hidden": prefs["hidden"], "hidden_info": prefs["hidden_info"]}


def test_a_good_one_lifts_similar_jobs_but_less_than_an_application():
    as_applied, as_good = build_model(marked("applied"), {}), build_model(marked("relevant"), {})
    assert 0 < as_good["word:photogrammetry"] < as_applied["word:photogrammetry"]
    assert (as_applied["word:photogrammetry"], as_good["word:photogrammetry"]) == (3.0, 2.0)
    assert 0 < RELEVANT_WEIGHT < POSITIVE_WEIGHT["applied"]
    assert as_good["company:leidos"] < 0  # the hides still count
    # a mark on a job that was also applied to is not counted twice: the application alone speaks
    both = marked("applied")
    both["relevant"] = dict(both["applied"])
    assert build_model(both, {}) == as_applied
    # a mark on a job hidden as not relevant is silent while the job stays hidden; hidden for its level, it still counts
    prefs = marked("relevant")
    prefs["hidden"] = prefs["hidden"] + ["q:0", "q:1"]
    prefs["hidden_info"] = {**prefs["hidden_info"], **{cid: {**info, "reason": "level"} for cid, info in prefs["relevant"].items()}}
    assert build_model(prefs, {})["word:photogrammetry"] == 2.0
    for info in (prefs["hidden_info"]["q:0"], prefs["hidden_info"]["q:1"]):
        info.pop("reason")
    assert build_model(prefs, {})["word:photogrammetry"] < 0
    # /learning reset forgets marks made before it, like everything else
    assert "word:photogrammetry" not in build_model({**marked("relevant"), "learning_since": "2999-01-01T00:00:00Z"}, {})


def test_hide_takes_a_reason_stores_it_beside_the_snapshot_and_unhide_removes_it():
    jobs = [job("a:1", "GIS Analyst"), job("a:2", "LiDAR Technician", company="ScanCo"), job("a:3", "Surveyor")]
    c1, c2, c3 = (job_code(f"a:{i}") for i in (1, 2, 3))
    proc, replies, _, manager = setup([], jobs)
    proc.run_text(f"/hide {c1}")
    assert replies.sent[-1] == f"🙈 Hidden: GIS Analyst. /unhide {c1} restores it."  # without a reason: the reply it always gave
    assert "reason" not in load_prefs(manager)["hidden_info"]["a:1"]
    proc.run_text(f"/hide {c2} location")
    assert replies.sent[-1] == f"🙈 Hidden: LiDAR Technician. /unhide {c2} restores it.\n{HIDE_REASON_NOTES['location']}"
    prefs = load_prefs(manager)
    assert prefs["hidden"] == ["a:1", "a:2"]
    assert prefs["hidden_info"]["a:2"] == {"title": "LiDAR Technician", "company": "ScanCo", "country": "Tunisia", "skills": ["QGIS"],
                                           "domains": ["LiDAR"], "at": prefs["hidden_info"]["a:2"]["at"], "reason": "location"}
    # a reason can be given later, or changed; saying the same again writes nothing
    proc.run_text(f"/hide {c1} too senior")
    assert HIDE_REASON_NOTES["level"] in replies.sent[-1] and load_prefs(manager)["hidden_info"]["a:1"]["reason"] == "level"
    assert load_prefs(manager)["hidden"] == ["a:1", "a:2"]
    assert proc.run_text(f"/hide {c1} level")["prefs_saved"] == 0 and proc.run_text(f"/hide {c1}")["prefs_saved"] == 0
    assert load_prefs(manager)["hidden_info"]["a:1"]["reason"] == "level"  # a bare /hide does not erase the reason
    proc.run_text(f"/hide {c1} wrong field")
    assert load_prefs(manager)["hidden_info"]["a:1"]["reason"] == "field" and HIDE_REASON_NOTES["field"] in replies.sent[-1]
    # a reason that cannot be read hides nothing: a typo must not become "not relevant"
    for unreadable in ("because", "too senior and too far"):
        assert proc.run_text(f"/hide {c3} {unreadable}")["prefs_saved"] == 0 and replies.sent[-1] == HIDE_USAGE
    assert "a:3" not in load_prefs(manager)["hidden"]
    proc.run_text("/hide")
    assert replies.sent[-1] == HIDE_USAGE
    proc.run_text(f"/unhide {c1}")
    prefs = load_prefs(manager)
    assert prefs["hidden"] == ["a:2"] and "a:1" not in prefs["hidden_info"]
    proc.run_text(f"/hide {c1}")
    assert "reason" not in load_prefs(manager)["hidden_info"]["a:1"]  # hidden again: the old reason is gone


def test_a_reason_is_understood_in_plain_words_and_an_ai_hint_may_carry_one():
    jobs = [job("a:1", "GIS Analyst"), job("a:2", "LiDAR Technician")]
    c1, c2 = job_code("a:1"), job_code("a:2")
    proc, replies, _, manager = setup([], jobs)
    proc.run_text(f"not for me: wrong country {c1}")
    assert replies.sent[-1].startswith(f"↪ <i>/hide {c1} location</i>")
    assert load_prefs(manager)["hidden_info"]["a:1"]["reason"] == "location"
    proc.run_text("that second one is beyond me", f"/hide {c2} level")  # the rules fall back, the validated hint is used
    assert "· AI" in replies.sent[-1] and load_prefs(manager)["hidden_info"]["a:2"]["reason"] == "level"
    proc.run_text("something unusual entirely", "/hide zzzzz level")
    assert "· AI" not in replies.sent[-1]


def test_relevant_marks_a_good_one_without_hiding_it_and_can_be_taken_back():
    jobs = [job("a:1", "GIS Analyst"), job("a:2", "LiDAR Technician"), job("a:3", "Surveyor"), job("a:4", "Cartographer")]
    c1, c2, c3, c4 = (job_code(f"a:{i}") for i in (1, 2, 3, 4))
    proc, replies, _, manager = setup([], jobs)
    proc.run_text("/relevant")
    assert "No job marked as a good one yet" in replies.sent[-1]
    proc.run_text(f"/relevant {c1}")
    assert replies.sent[-1] == (f"👍 Marked as a good one: <b>GIS Analyst</b>. Similar jobs get a small lift, less than for an "
                                f"application. /relevant {c1} off takes it back.")
    prefs = load_prefs(manager)
    assert prefs["relevant"]["a:1"] == {"title": "GIS Analyst", "company": "Acme", "country": "Tunisia", "skills": ["QGIS"],
                                        "domains": ["LiDAR"], "at": prefs["relevant"]["a:1"]["at"]}
    assert prefs["hidden"] == [] and prefs["applied"] == {}
    settings = make_settings()
    apply_prefs(settings, prefs)
    assert settings.hidden_ids == []  # still alerted on, still listed
    proc.run_text("/jobs")
    assert "GIS Analyst" in replies.sent[-1]
    assert proc.run_text(f"/relevant {c1}")["prefs_saved"] == 0  # saying it twice writes nothing
    proc.run_text("/relevant")
    assert "👍 GIS Analyst — Acme" in replies.sent[-1] and f"<code>{c1}</code>" in replies.sent[-1]
    # an application says more than a mark; a job hidden as not relevant cannot be a good one, hidden for its place it can
    proc.run_text(f"/applied {c2}")
    assert proc.run_text(f"/relevant {c2}")["prefs_saved"] == 0 and "You applied to this one" in replies.sent[-1]
    proc.run_text(f"/hide {c3}")
    assert proc.run_text(f"/relevant {c3}")["prefs_saved"] == 0 and f"/hide {c3} location" in replies.sent[-1]
    proc.run_text(f"/hide {c4} location")
    proc.run_text(f"/relevant {c4}")
    assert sorted(load_prefs(manager)["relevant"]) == ["a:1", "a:4"]
    proc.run_text(f"/relevant {c1} off")
    assert replies.sent[-1] == "↩️ No longer marked as a good one: <b>GIS Analyst</b>"
    assert sorted(load_prefs(manager)["relevant"]) == ["a:4"]
    proc.run_text(f"/relevant {c1} off")
    assert replies.sent[-1] == "That job isn't marked as a good one."
    proc.run_text("/relevant zzzzz")
    assert "can't find that code" in replies.sent[-1]
    # a mark outlives its job: it can still be taken back once the job has left the state
    state = manager.load()
    del state["jobs"]["a:4"]
    manager.save(state, "pruned")
    later = Replies()
    CommandProcessor(proc.settings, manager, later, now=NOW).run_text(f"/relevant {c4} off")
    assert later.sent[-1] == "↩️ No longer marked as a good one: <b>Cartographer</b>" and load_prefs(manager)["relevant"] == {}


def test_learning_lists_what_it_was_given_by_reason():
    liked = [job(f"p:{i}", "LiDAR Technician", company="ScanCo") for i in range(3)]
    skipped = [job(f"n:{i}", "GIS Analyst, Defence Programs", company="Leidos") for i in range(4)]
    far = [job(f"g:{i}", "LiDAR Technician", company="ScanCo", country="Germany") for i in range(2)]
    proc, replies, _, manager = setup([], liked + skipped + far)
    proc.run_text(f"/hide {job_code('g:0')} level")
    proc.run_text("/learning")
    assert "Nothing learned yet" in replies.sent[-1] and "/relevant" in replies.sent[-1] and "Hidden for: 🎓 level 1" in replies.sent[-1]
    proc.run_text(f"/hide {job_code('g:0')} location")
    proc.run_text(f"/hide {job_code('g:1')} location")
    proc.run_text(f"/applied {job_code('p:0')}")
    proc.run_text(f"/applied {job_code('p:1')}")
    proc.run_text(f"/relevant {job_code('p:2')}")
    proc.run_text(f"/hide {job_code('n:0')}")
    proc.run_text(f"/hide {job_code('n:1')}")
    proc.run_text(f"/hide {job_code('n:2')} not my field")
    proc.run_text(f"/hide {job_code('n:3')} overqualified")
    proc.run_text("/learning")
    text = replies.sent[-1]
    assert "from 2 applications, 1 good one and 6 hidden jobs" in text
    assert "Hidden for: 📍 location 2 · 🎓 level 1 · 🧭 wrong field 1 · no reason given 2" in text
    assert "leidos (company)" in text and "Germany (country)" in text
    assert "lidar" in text.split("<b>You skip</b>")[0] and "lidar" not in text.split("<b>You skip</b>")[1]  # liked, not blamed
    assert "scanco" not in text.split("<b>You skip</b>")[1]


def test_learning_without_hides_reads_as_it_did():
    applied = [job(f"p:{i}", "LiDAR Technician", company="ScanCo") for i in range(4)]
    proc, replies, _, _ = setup([], applied + [job("x:1", "Accountant", company="Books")])
    for i in range(4):
        proc.run_text(f"/applied {job_code(f'p:{i}')}")
    proc.run_text("/learning")
    assert "Hidden for" not in replies.sent[-1]


REASONS = [
    ("location", "location"), ("Country", "location"), ("wrong country", "location"), ("too far", "location"),
    ("can't work there", "location"), ("mauvais pays", "location"), ("level", "level"), ("senior", "level"),
    ("too senior", "level"), ("underqualified", "level"), ("not enough experience", "level"), ("trop senior", "level"),
    ("field", "field"), ("wrong field", "field"), ("not my field", "field"), ("wrong specialisation", "field"),
    ("irrelevant", "field"), ("", None), ("please", None), ("the senior analyst job", None), ("too senior and too far", None),
]


@pytest.mark.parametrize("words,reason", REASONS)
def test_reason_words(words, reason):
    assert hide_reason_in(words) == reason and (reason is None or reason in HIDE_REASONS)


SENTENCES = [
    ("hide a3f9c too senior", ("hide", "a3f9c level")),
    ("hide a3f9c location", ("hide", "a3f9c location")),
    ("not for me: wrong country a3f9c", ("hide", "a3f9c location")),
    ("a3f9c is not for me, wrong field", ("hide", "a3f9c field")),
    ("not interested in a3f9c, too far", ("hide", "a3f9c location")),
    ("a3f9c is not relevant", ("hide", "a3f9c field")),
    ("pas interesse par a3f9c, trop loin", ("hide", "a3f9c location")),
    ("not interested in a3f9c", ("hide", "a3f9c")),                   # no reason: the plain hide it always was
    ("remove the senior analyst job a3f9c", ("hide", "a3f9c")),       # a description of the job is not a reason
    ("can you hide a3f9c?", ("hide", "a3f9c")),
    ("is a3f9c too senior for me?", ("why", "a3f9c")),                # a question never writes
    ("a3f9c is a good one", ("relevant", "a3f9c")),
    ("mark a3f9c as relevant", ("relevant", "a3f9c")),                # not an application, despite "mark"
    ("good match a3f9c", ("relevant", "a3f9c")),
    ("is a3f9c a good one?", ("why", "a3f9c")),
    ("a3f9c isn't a good one", ("why", "a3f9c")),                     # a negation never marks
    ("show me relevant jobs like a3f9c", ("why", "a3f9c")),
    ("i applied to a3f9c, a good one", ("applied", "a3f9c")),         # the application is the stronger word
    ("mark a3f9c as applied", ("applied", "a3f9c")),
    ("mark a3f9c as not relevant", ("hide", "a3f9c field")),          # recorded an application
]


@pytest.mark.parametrize("sentence,expected", SENTENCES)
def test_reasons_and_good_ones_in_plain_language(sentence, expected):
    assert interpret(sentence, lambda token: token == "a3f9c") == expected


def test_the_worker_reads_and_says_the_same_as_python():
    """The Worker answers /hide and the reason buttons itself: its words, phrases and replies are copies of Python's."""
    source = (Path(__file__).resolve().parents[2] / "cloudflare" / "worker.js").read_text(encoding="utf-8")
    for text in (HIDE_USAGE, *HIDE_REASON_NOTES.values()):
        assert f'"{text}"' in source
    for name, pattern in HIDE_REASON_RES:
        assert f'["{name}", /{pattern.pattern}/]' in source
    words = source.split("const HIDE_REASON_WORDS = {")[1].split("};")[0]
    assert {w.strip().split(": ")[0]: w.strip().split(": ")[1].strip('"') for w in words.split(",")} == HIDE_REASON_WORDS


def digest_rec(cid, **kw):
    return {"canonical_id": cid, "tier": "high", "score": 78, "title": "GIS Analyst", "company": f"Firm {cid}", "location_raw": "Remote",
            "remote": True, "work_mode": "remote", "posted_at": "2026-09-15T00:00:00Z", **kw}


def test_the_digest_shows_a_learned_adjustment_beside_the_other_badges():
    records = [digest_rec("a:1", learned={"adj": 3, "because": ["+3 lidar"]}),
               digest_rec("a:2", learned={"adj": -4, "because": ["−4 leidos"]}),
               digest_rec("a:3"), digest_rec("a:4", learned={"adj": 0}), digest_rec("a:5", learned=None, watched=True)]
    (text, _), = format_digest(records, now=NOW)
    first, second, third, fourth, fifth = text.split("\n\n")[-5:]
    assert "📅 15 Sep · 🧠 +3" in first and "🧠 −4" in second
    assert "🧠" not in third and "🧠" not in fourth and "🧠" not in fifth and "👀 watched employer" in fifth
    assert text.count("🧠") == 2


def test_prefs_from_before_reasons_load_and_newer_keys_survive_a_save():
    proc, _, _, manager = setup([], [job("a:1", "GIS Analyst")])
    old = {"hidden": ["a:1"], "hidden_info": {"a:1": {"title": "GIS Analyst", "at": AT}}, "applied": {}, "relevant": None, "future_key": 7}
    manager.write_json("state/prefs.json", old, compress=False)
    prefs = load_prefs(manager)
    assert prefs["relevant"] == {} and prefs["future_key"] == 7 and reason_counts(prefs) == {None: 1}
    proc.run_text(f"/hide {job_code('a:1')} location")  # the stored file is read again before every message
    stored = load_prefs(manager)
    assert stored["future_key"] == 7 and stored["hidden_info"]["a:1"] == {"title": "GIS Analyst", "at": AT, "reason": "location"}
    proc.run_text(f"/unhide {job_code('a:1')}")
    assert load_prefs(manager)["hidden_info"] == {} and load_prefs(manager)["future_key"] == 7
