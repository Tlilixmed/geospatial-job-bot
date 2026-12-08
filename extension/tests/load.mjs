// Loads the extension's page scripts the way a page does (classic scripts sharing one global) and hands back GJB.
import { readFileSync } from "node:fs";
import vm from "node:vm";

export function load(files = ["rules.js", "position.js", "values.js"], globals = {}) {
  const context = vm.createContext({ console, ...globals });
  for (const file of files) vm.runInContext(readFileSync(new URL(`../src/${file}`, import.meta.url), "utf8"), context, { filename: file });
  return context.GJB;
}

/** A made-up profile in the shape `python -m geojobbot autofill export` writes: nobody's real data is in the tests. */
export function profile(extra = {}) {
  const letter = (language, paragraphs, subject) => ({ language, subject, paragraphs, signature: "Jane Doe",
    fields: { recipient: "x", department: "y", company: "Placeholder Ltd", place_date: "z", subject_position: "s", body_position: "b" } });
  return {
    version: 1, generated_at: "2026-12-08T10:00:00Z",
    identity: { full_name: "Jane Doe", first_name: "Jane", last_name: "Doe", email: "jane@example.org", phone: "+44 20 7946 0000",
      phone_country_code: "+44", phone_national: "2079460000", website: "https://jane.example", linkedin: "https://linkedin.com/in/janedoe", github: "" },
    languages: {
      en: { country: "United Kingdom", headline: "GIS Engineer", summary: "GIS engineer with five years of production work.",
        experience: [{ title: "GIS Analyst", company: "Acme Mapping", location: "Leeds", current: true }, { title: "Surveyor", company: "Old Co", current: false }],
        education: [{ degree: "MSc Geomatics", school: "University of Leeds" }], languages: [{ name: "English", level: "native" }], skills: [],
        letter: letter("en", ["Dear Sir or Madam,", "I am writing to apply to join your teams as {body_position}.", "Yours faithfully,"], "Subject: Application for the position of {subject_position}") },
      fr: { country: "Royaume-Uni", headline: "Ingénieure SIG", summary: "Ingénieure SIG, cinq ans de production.",
        experience: [{ title: "Analyste SIG", company: "Acme Mapping", location: "Leeds", current: true }],
        education: [{ degree: "Master Géomatique", school: "University of Leeds" }], languages: [{ name: "anglais", level: "langue maternelle" }], skills: [],
        letter: letter("fr", ["Madame, Monsieur,", "Je vous sollicite afin de rejoindre vos équipes en qualité {body_position}.", "Cordialement,"], "Objet : Candidature au poste {subject_position}") },
    },
    files: { cv_en: { name: "Doe_Jane-CV_En.pdf", type: "application/pdf", base64: "JVBERi0xLjQKJSBlbg==" },
      cv_fr: { name: "Doe_Jane-CV_Fr.pdf", type: "application/pdf", base64: "JVBERi0xLjQKJSBmcg==" } },
    personal: {}, job: {}, questions: [], ...extra,
  };
}
