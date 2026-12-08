# Geo Job Bot Autofill (Firefox)

Fills job application forms from your own CV and motivation letter, in French or English, when you press its toolbar
button. It is the counterpart of the bot's automatic e-mails for the postings that only take applications through a form,
which is nearly all of them (366 open High matches on 2026-12-01: 8 with an address to write to).

**It fills; you check and submit.** It never presses a button of the page, never ticks a consent box, never touches a
password, a captcha or the equal-opportunity questions. Nothing it reads or writes leaves the browser: the extension makes
no network request at all.

## How it works
1. `python -m geojobbot autofill export` reads your installed master CVs and letters and writes
   `<applications>/autofill/profile.json`, beside them and outside this repository. Every value in it is text of a master
   (both languages), plus the two CV PDFs.
2. You import that file once in the extension's options page. It stays in the extension's storage in your browser.
3. On an application form, press the toolbar button. The popup shows the form's language, the position and the employer
   it read from the page (all three editable), and every field it recognised with what it would write. Press **Fill**.

What your CV does not say is never guessed. An address, a nationality, a date of birth, a salary, a notice period, a work
permit: these come from `<applications>/autofill/answers.toml`, which only you fill in (the export writes the empty
template the first time). So do your answers to questions that come back on forms:

```toml
[[question]]
match = "permis de conduire|driving licen[cs]e"   # a regular expression tried on the field's label
answer = "Oui"
```

A field with no answer stays empty and is listed in the popup under "Required and left for you".

## What it fills
- Name, e-mail, phone (whole, or split when the form has a separate country code), country, website, LinkedIn, the
  current post and employer, the diploma and the school: as the CV of the form's language writes them.
- The CV file of the form's language.
- The letter, as text, where a form has a box for it: the master letter's paragraphs with the position written in. The
  position is named exactly as the bot's own letters name it (masculine only, no "(H/F)", no contract type): the same
  cases run on both sides, `tests/position_cases.json`.
- Not yet: a letter **file**. A letter is written per job (employer, position, date), so the master cannot be attached
  as it is; attach the one the bot prepared (`python -m geojobbot apply`).

## Install
Until it is signed, Firefox loads it for one session at a time: open `about:debugging#/runtime/this-firefox`, **Load
Temporary Add-on…**, and choose `extension/manifest.json`. Then open its options (the popup links to them) and import
your `profile.json`. A temporary add-on is removed when Firefox closes, and its stored profile with it.

To keep it installed, it has to be signed by Mozilla, which is free: an account on addons.mozilla.org, API keys, then
`npx web-ext sign --channel unlisted` on a copy holding only `manifest.json`, `src/`, `popup/`, `options/` and `icons/`.
"Unlisted" means it is signed for you alone and not published. Only this code is sent to Mozilla, never your profile.

## How a field is recognised
`src/rules.js`, strongest evidence first: your own question rules; the page's `autocomplete` attribute; the field's name,
id or `data-automation-id` (the applicant systems keep these stable); then its label and placeholder, in French and
English. `src/dom.js` finds the controls (inside shadow trees too), reads their labels, and writes values the way a
visitor would, so React, Angular and Vue forms notice: text through the element's own setter, lists that open as one
types through a full click sequence, files through the browser's own file list.

## What has been checked, and how
| | |
|---|---|
| Rules, values, the position's wording | `npm test` (Node only, no install): 13 tests |
| The extension itself in headless Firefox: options import, popup, French and English forms, a hidden upload, a React-style input, a list that opens as one types, a closed shadow tree, a frame of another origin | `npm install`, `npm run test:browser`: 3 tests |
| Live forms, filled with the tests' made-up profile and never submitted (2026-12-08) | Greenhouse (job-boards), Ashby, Recruitee, Workable: names, e-mail, phone, CV file, and on Greenhouse the country list, the place search and the school list |

Not checked on a live form: Workday, Oracle, SmartRecruiters, SuccessFactors, Taleo, LinkedIn and Indeed (their forms
open only after a sign-in or an "Apply" step), and Taleez. Their field names are in the rules, and the generic label
reading applies, but expect gaps there. Repeating blocks ("add another position") are not filled: most of these systems
read them from the CV file.

To see what it recognises on any page without filling anything: `node tests/browser/try.mjs <url>` (made-up profile).
`node tests/browser/dump.mjs <url>` prints the page's controls as the rules see them, for writing a new rule.
