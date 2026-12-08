// node --test extension/tests/
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { load, profile } from "./load.mjs";

const GJB = load();
const cases = JSON.parse(readFileSync(new URL("./position_cases.json", import.meta.url), "utf8"));

test("the position is named as the bot's own documents name it (shared cases)", () => {
  for (const [title, position] of cases.clean_position) assert.equal(GJB.cleanPosition(title), position, title);
  for (const [position, lang, written] of cases.with_article) assert.equal(GJB.withArticle(position, lang), written, position);
});

test("the letter's text is the master's paragraphs with the position written in, in the letter's language", () => {
  const { en, fr } = profile().languages;
  assert.equal(GJB.letterText(en.letter, "Urban Planner", "Acme"),
    "Dear Sir or Madam,\n\nI am writing to apply to join your teams as an Urban Planner.\n\nYours faithfully,\n\nJane Doe");
  assert.match(GJB.letterText(fr.letter, "Expert SIG", ""), /en qualité d'Expert SIG\./);
  assert.equal(GJB.letterText(en.letter, "  ", "Acme"), "");  // no position: no letter, never the master's placeholder
  assert.equal(GJB.letterText(null, "GIS Analyst", "Acme"), "");
});
