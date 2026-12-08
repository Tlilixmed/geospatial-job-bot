// What goes into a field of a given kind: a value of the imported profile, in the form's language, or nothing.
// Pure functions (tests/values.test.mjs). A field gets one of:
//   { text }      for a text box
//   { choices }   for a list or a group of options: tried in order against the options' own words
//   { file }      for an upload: { name, type, base64 }
//   { note }      nothing to write, and why (shown in the popup)
// Nothing here invents a value: what the profile leaves empty stays empty on the form.
(function (root) {
  "use strict";
  const GJB = (root.GJB = root.GJB || {});
  const fold = GJB.fold;

  // the owner's answer for "gender", and the words a form may use for the same answer
  const MALE = ["male", "man", "homme", "masculin", "m", "mr", "m.", "monsieur", "herr", "mann", "mannlich"];
  const FEMALE = ["female", "woman", "femme", "feminin", "f", "mrs", "ms", "mme", "madame", "frau", "weiblich"];
  const YES = ["yes", "oui", "ja", "true", "y", "o"];
  const NO = ["no", "non", "nein", "false", "n"];

  function birthDate(iso, d, lang) {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || "").trim());
    if (!match) return iso || "";
    const [, year, month, day] = match;
    if (String(d.type).toLowerCase() === "date") return iso;
    const hint = fold(`${d.placeholder || ""} ${d.label || ""}`);
    if (/mm[/.-]dd[/.-]yyyy/.test(hint)) return `${month}/${day}/${year}`;
    if (/(dd|jj)[/.-]mm[/.-](yyyy|aaaa)/.test(hint) || lang === "fr") return `${day}/${month}/${year}`;
    return iso;  // unambiguous where the form does not say
  }

  function synonyms(answer) {
    const a = fold(answer);
    for (const set of [MALE, FEMALE, YES, NO]) if (set.includes(a)) return [answer, ...set];
    return [answer];
  }

  function valueFor(key, profile, ctx, d) {
    d = d || {};
    const lang = profile.languages[ctx.lang] ? ctx.lang : Object.keys(profile.languages)[0];
    const other = Object.keys(profile.languages).find((l) => l !== lang);
    const mine = profile.languages[lang];
    const identity = profile.identity, personal = profile.personal || {}, job = profile.job || {};
    const isChoice = String(d.tag).toLowerCase() === "select" || ["radio", "checkbox"].includes(String(d.type).toLowerCase());
    const current = (mine.experience || []).find((x) => x.current) || (mine.experience || [])[0] || {};
    const diploma = (mine.education || [])[0] || {};
    const text = (value, missing) => (value ? { text: String(value) } : { note: missing || "not in your profile" });
    const answer = (value, where) => {
      if (!value) return { note: `not answered yet (answers.toml, ${where})` };
      return isChoice ? { choices: synonyms(value) } : { text: String(value) };
    };
    switch (key) {
      case "first_name": return text(identity.first_name);
      case "last_name": return text(identity.last_name);
      case "full_name": return text(identity.full_name);
      case "email": return text(identity.email);
      case "phone": return text(identity.phone_country_code ? identity.phone_country_code + identity.phone_national : identity.phone);
      case "phone_national": return text(identity.phone_national);
      case "phone_country_code": {
        const code = identity.phone_country_code;
        if (!code) return { note: "your CV gives no country code" };
        const names = [mine.country, other && profile.languages[other].country].filter(Boolean);
        return isChoice ? { choices: [code, code.replace("+", "00"), ...names, code.replace("+", "")] } : { text: code };
      }
      case "country": {
        const names = [mine.country, other && profile.languages[other].country].filter(Boolean);
        return isChoice ? { choices: names } : text(mine.country);
      }
      case "website": return text(identity.website);
      case "linkedin": return text(identity.linkedin);
      case "github": return text(identity.github);
      case "current_title": return text(current.title);
      case "current_company": return text(current.company);
      case "summary": return text(mine.summary);
      case "school": return text(diploma.school);
      case "degree": return text(diploma.degree);
      case "applied_position": return text(ctx.position, "name the position above");
      case "letter_text": {
        if (!mine.letter) return { note: `no ${lang} letter in your profile` };
        const letter = GJB.letterText(mine.letter, ctx.position, ctx.company);
        return letter ? { text: letter } : { note: "name the position above: the letter says which post you apply for" };
      }
      case "cv_file": {
        const file = profile.files[`cv_${lang}`];
        return file ? { file } : { note: `no ${lang} CV in your profile` };
      }
      case "letter_file": return { note: "a letter file is written per job (employer, position, date): attach the one the bot prepared" };
      case "address_line": return answer(personal.address_line, "personal");
      case "city": return answer(personal.city, "personal");
      case "postal_code": return answer(personal.postal_code, "personal");
      case "region": return answer(personal.region, "personal");
      case "nationality": return answer(personal.nationality, "personal");
      case "gender": return answer(personal.gender, "personal");
      case "date_of_birth": return personal.date_of_birth ? { text: birthDate(personal.date_of_birth, d, lang) } : { note: "not answered yet (answers.toml, personal)" };
      case "salary": return answer(job.salary_expectation, "job");
      case "notice_period": return answer(job.notice_period, "job");
      case "available_from": return answer(job.available_from, "job");
      case "years_of_experience": return answer(job.years_of_experience, "job");
      case "work_authorization":  // a yes/no choice is a statement about one country: only your own question rule answers it
        return isChoice ? { note: "answer this one yourself, or add a [[question]] rule for it" } : answer(job.work_authorization, "job");
      default: return { note: "not a field I fill" };
    }
  }

  Object.assign(GJB, { valueFor, synonyms });
})(typeof globalThis !== "undefined" ? globalThis : this);
