// node --test extension/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { load, profile } from "./load.mjs";

const GJB = load();
// values come from the scripts' own context: compared as plain data
const same = (actual, expected) => assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected);
const en = { lang: "en", position: "GIS Analyst", company: "Acme" }, fr = { lang: "fr", position: "Expert SIG", company: "Acme" };

test("identity comes from the CV; the phone is written whole, or split when the form splits it", () => {
  const p = profile();
  same(GJB.valueFor("first_name", p, en), { text: "Jane" });
  same(GJB.valueFor("phone", p, en), { text: "+442079460000" });
  same(GJB.valueFor("phone_national", p, en), { text: "2079460000" });
  same(GJB.valueFor("phone_country_code", p, en, { tag: "select" }).choices.slice(0, 3), ["+44", "0044", "United Kingdom"]);
  same(GJB.valueFor("phone_country_code", p, en, { tag: "input", type: "text" }), { text: "+44" });
});

test("what a CV writes differently in each language follows the form's language", () => {
  const p = profile();
  same(GJB.valueFor("country", p, fr), { text: "Royaume-Uni" });
  same(GJB.valueFor("country", p, fr, { tag: "select" }), { choices: ["Royaume-Uni", "United Kingdom"] });
  same(GJB.valueFor("current_title", p, fr), { text: "Analyste SIG" });
  same(GJB.valueFor("current_title", p, en), { text: "GIS Analyst" });  // the current post, not the last line
  same(GJB.valueFor("degree", p, fr), { text: "Master Géomatique" });
  assert.equal(GJB.valueFor("cv_file", p, fr).file.name, "Doe_Jane-CV_Fr.pdf");
  assert.equal(GJB.valueFor("cv_file", p, en).file.name, "Doe_Jane-CV_En.pdf");
  assert.match(GJB.valueFor("letter_text", p, fr).text, /en qualité d'Expert SIG/);
  assert.match(GJB.valueFor("letter_text", p, { lang: "fr", position: "" }).note, /name the position/);
  assert.match(GJB.valueFor("letter_file", p, en).note, /per job/);
});

test("what the CV does not say is never invented: empty until the owner answers", () => {
  const blank = profile();
  for (const key of ["address_line", "city", "postal_code", "nationality", "gender", "date_of_birth", "salary", "notice_period",
    "years_of_experience", "work_authorization", "github"]) {
    const value = GJB.valueFor(key, blank, en);
    assert.ok(value.note && value.text === undefined && value.choices === undefined, key);
  }
  const answered = profile({ personal: { city: "Leeds", gender: "Homme", date_of_birth: "1996-03-09" }, job: { salary_expectation: "45 000 €", work_authorization: "I need a work permit" } });
  same(GJB.valueFor("city", answered, en), { text: "Leeds" });
  same(GJB.valueFor("salary", answered, en), { text: "45 000 €" });
  assert.ok(GJB.valueFor("gender", answered, fr, { tag: "select" }).choices.includes("monsieur"));  // the form's own word for it
  same(GJB.valueFor("date_of_birth", answered, fr), { text: "09/03/1996" });
  same(GJB.valueFor("date_of_birth", answered, en), { text: "1996-03-09" });
  same(GJB.valueFor("date_of_birth", answered, en, { placeholder: "MM/DD/YYYY" }), { text: "03/09/1996" });
  same(GJB.valueFor("date_of_birth", answered, fr, { type: "date" }), { text: "1996-03-09" });
  same(GJB.valueFor("work_authorization", answered, en, { tag: "textarea" }), { text: "I need a work permit" });
  assert.ok(GJB.valueFor("work_authorization", answered, en, { tag: "input", type: "radio" }).note);  // yes/no: the owner's rule only
});
