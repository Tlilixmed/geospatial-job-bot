// node --test extension/tests/
import assert from "node:assert/strict";
import { test } from "node:test";
import { load, profile } from "./load.mjs";

const GJB = load();
const key = (d, questions) => { const found = GJB.classify({ tag: "input", type: "text", ...d }, questions); return found ? found.key : null; };

test("the page's own autocomplete statement decides", () => {
  assert.equal(key({ autocomplete: "given-name", label: "Nom" }), "first_name");
  assert.equal(key({ autocomplete: "section-a shipping family-name" }), "last_name");
  assert.equal(key({ autocomplete: "tel-national", type: "tel" }), "phone_national");
  assert.equal(key({ autocomplete: "new-password", label: "First name" }), null);
});

test("the applicant systems' own field names are known", () => {
  const cases = [
    [{ id: "first_name", name: "job_application[first_name]" }, "first_name"],            // Greenhouse
    [{ id: "last_name" }, "last_name"],
    [{ name: "urls[LinkedIn]" }, "linkedin"], [{ name: "urls[Portfolio]" }, "website"],  // Lever
    [{ name: "org" }, "current_company"], [{ name: "name" }, "full_name"],
    [{ automationId: "legalNameSection_firstName" }, "first_name"],                       // Workday
    [{ automationId: "legalNameSection_lastName" }, "last_name"],
    [{ automationId: "addressSection_city" }, "city"], [{ automationId: "addressSection_postalCode" }, "postal_code"],
    [{ automationId: "addressSection_addressLine1" }, "address_line"], [{ automationId: "phone-number" }, "phone"],
    [{ id: "first-name-input" }, "first_name"], [{ id: "email-input", type: "email" }, "email"],  // SmartRecruiters
    [{ id: "confirm-email-input", type: "email" }, "email"],
    [{ name: "firstname" }, "first_name"], [{ name: "lastname" }, "last_name"], [{ name: "headline" }, "current_title"],  // Workable
    [{ name: "candidate[name]" }, "full_name"], [{ name: "candidate[phone]", type: "tel" }, "phone"],  // Recruitee
    [{ name: "_systemfield_name" }, "full_name"], [{ name: "_systemfield_email", type: "email" }, "email"],  // Ashby
    [{ name: "candidate[first_name]" }, "first_name"], [{ name: "candidate[linkedin_url]" }, "linkedin"],  // Teamtailor
    [{ name: "prenom" }, "first_name"], [{ name: "nom" }, "last_name"], [{ name: "code_postal" }, "postal_code"], [{ name: "ville" }, "city"],
  ];
  for (const [d, expected] of cases) assert.equal(key(d), expected, JSON.stringify(d));
});

test("labels are read in French and in English", () => {
  const cases = [
    ["Prénom *", "first_name"], ["Nom *", "last_name"], ["Nom de famille", "last_name"], ["Nom et prénom", "full_name"],
    ["Nom complet", "full_name"], ["First name", "first_name"], ["Surname", "last_name"], ["Full name", "full_name"],
    ["Adresse e-mail", "email"], ["Courriel", "email"], ["Confirm your email", "email"], ["Téléphone portable", "phone"],
    ["Mobile phone number", "phone"], ["Code postal", "postal_code"], ["Ville", "city"], ["Pays de résidence", "country"],
    ["Adresse", "address_line"], ["Date de naissance", "date_of_birth"], ["Nationalité", "nationality"],
    ["Profil LinkedIn", "linkedin"], ["Site web / portfolio", "website"], ["Prétentions salariales", "salary"],
    ["Expected salary", "salary"], ["Préavis", "notice_period"], ["Notice period", "notice_period"],
    ["Années d'expérience en SIG", "years_of_experience"], ["Years of relevant experience", "years_of_experience"],
    ["Poste actuel", "current_title"], ["Current job title", "current_title"], ["Employeur actuel", "current_company"],
    ["Current company", "current_company"], ["Date de disponibilité", "available_from"],
  ];
  for (const [label, expected] of cases) assert.equal(key({ label }), expected, label);
  assert.equal(key({ placeholder: "Votre prénom" }), "first_name");  // the placeholder when there is no label
});

test("uploads and letters go by what they ask for and by the kind of control", () => {
  const file = (d) => key({ type: "file", ...d });
  assert.equal(file({ name: "resume" }), "cv_file");
  assert.equal(file({ label: "CV *" }), "cv_file");
  assert.equal(file({ label: "Joindre votre curriculum vitae" }), "cv_file");
  assert.equal(file({ name: "candidate[cv]" }), "cv_file");
  assert.equal(file({ id: "cover_letter" }), "letter_file");
  assert.equal(file({ label: "Lettre de motivation" }), "letter_file");
  assert.equal(file({ label: "Photo" }), null);
  assert.equal(file({ label: "Prénom" }), null);  // a name is never an upload
  assert.equal(GJB.classify({ tag: "textarea", label: "Lettre de motivation" }).key, "letter_text");
  assert.equal(GJB.classify({ tag: "textarea", name: "cover_letter" }).key, "letter_text");
  assert.equal(GJB.classify({ tag: "textarea", label: "Présentez-vous en quelques lignes" }).key, "summary");
  assert.equal(key({ label: "Lettre de motivation" }), null);       // a one-line box does not take a letter
  assert.equal(GJB.classify({ tag: "textarea", label: "Prénom" }), null);
});

test("what must never be filled is left alone, whatever it is called", () => {
  for (const d of [{ type: "password", label: "Password" }, { name: "password_confirmation" }, { label: "Mot de passe" },
    { name: "g-recaptcha-response" }, { name: "q", type: "search", label: "Search jobs" }, { name: "username" },
    { label: "Are you a veteran?" }, { label: "Race / ethnicity" }, { label: "Reconnaissance travailleur handicapé (RQTH)" },
    { label: "Disability status" }, { name: "gdpr_consent", type: "checkbox" }, { type: "checkbox", label: "J'accepte la politique de confidentialité" },
    { type: "hidden", name: "first_name" }, { type: "submit", name: "email" }]) {
    assert.equal(key(d), null, JSON.stringify(d));
  }
  assert.equal(key({ type: "checkbox", label: "Email me about similar jobs", name: "email_alerts" }), null);  // a tick is a statement
  for (const label of ["Preferred First Name", "Middle name", "Nom de jeune fille", "Deuxième prénom"]) assert.equal(key({ label }), null, label);
  assert.equal(key({ label: "Start date year", type: "number" }), null);  // of a diploma, not of the job
  assert.equal(key({ label: "Earliest start date" }), "available_from");
});

test("lists and options take only what a list can hold", () => {
  const select = (d) => { const found = GJB.classify({ tag: "select", ...d }); return found ? found.key : null; };
  assert.equal(select({ label: "Pays" }), "country");
  assert.equal(select({ label: "Phone country code" }), "phone_country_code");
  assert.equal(select({ label: "Title", options: ["", "Mr", "Mrs", "Ms"] }), "gender");
  assert.equal(select({ label: "Civilité", options: ["Monsieur", "Madame"] }), "gender");
  assert.equal(select({ label: "Title", options: ["Engineer", "Manager"] }), null);
  assert.equal(select({ label: "First name" }), null);
  assert.equal(GJB.classify({ tag: "input", type: "radio", label: "Are you legally authorised to work in Canada?", options: ["Yes", "No"] }).key, "work_authorization");
});

test("a bare Name beside a first-name field is the family name; a phone beside a country code loses its code", () => {
  const settled = (list) => GJB.settle(list.map((d) => GJB.classify({ tag: "input", type: "text", ...d }))).map((f) => f && f.key);
  assert.deepEqual(settled([{ name: "name" }, { name: "email" }]), ["full_name", "email"]);
  assert.deepEqual(settled([{ label: "First name" }, { label: "Name" }]), ["first_name", "last_name"]);
  assert.deepEqual(settled([{ label: "Prénom" }, { label: "Nom" }, { label: "Nom complet" }]), ["first_name", "last_name", "full_name"]);
  const withCode = GJB.settle([GJB.classify({ tag: "select", label: "Country code" }), GJB.classify({ tag: "input", type: "tel", label: "Phone" })]);
  assert.deepEqual(withCode.map((f) => f.key), ["phone_country_code", "phone_national"]);
  assert.equal(key({ label: "Nom", name: "name" }), "last_name");  // the label says more than name="name"
});

test("the owner's own question rules come first, and a broken one is skipped", () => {
  const questions = [{ match: "(", answer: "broken" }, { match: "permis de conduire|driving licen[cs]e", answer: "Oui" }];
  const found = GJB.classify({ tag: "input", type: "radio", label: "Avez-vous le permis de conduire ?", options: ["Oui", "Non"] }, questions);
  assert.deepEqual([found.key, found.answer], ["question", "Oui"]);
  assert.equal(GJB.classify({ tag: "input", type: "file", label: "Permis de conduire" }, questions), null);
  assert.equal(profile().questions.length, 0);
});
