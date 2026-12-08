// What a form field asks for, decided from what the field says about itself. Pure functions over a plain description of
// the field (no DOM here), so the rules are tested in Node: tests/rules.test.mjs.
//
// A description: { tag, type, name, id, automationId, autocomplete, label, placeholder, accept, options: [texts] }.
// classify() answers { key, why } or null. The evidence, strongest first:
//   1. a question the owner answered in answers.toml (its pattern matches the label)
//   2. the autocomplete attribute, which is the page's own statement ("given-name", "tel", "postal-code")
//   3. the field's name, id or data-automation-id: the applicant systems keep these stable (Workday, Greenhouse, Lever,
//      SmartRecruiters, Workable, Recruitee, Ashby, Personio, Teamtailor)
//   4. the label, then the placeholder, in French and English (a little German and Dutch for the names)
// A field nothing identifies is left alone, and so is everything in NEVER: passwords, captchas, searches, consents and
// the equal-opportunity questions, whatever their label says.
(function (root) {
  "use strict";
  const GJB = (root.GJB = root.GJB || {});

  const fold = (s) => String(s == null ? "" : s).normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/[’`´]/g, "'")
    .replace(/\s+/g, " ").trim().toLowerCase();
  /** "legalNameSection_firstName" and "job_application[first_name]" as words joined by "_". */
  const words = (s) => String(s == null ? "" : s).replace(/([a-z0-9])([A-Z])/g, "$1_$2").replace(/[^A-Za-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "").toLowerCase();

  const AUTOCOMPLETE = {
    "given-name": "first_name", "family-name": "last_name", name: "full_name", email: "email", tel: "phone",
    "tel-national": "phone_national", "tel-country-code": "phone_country_code", "street-address": "address_line",
    "address-line1": "address_line", "address-level2": "city", "address-level1": "region", "postal-code": "postal_code",
    country: "country", "country-name": "country", bday: "date_of_birth", url: "website", organization: "current_company",
    "organization-title": "current_title", sex: "gender",
  };
  const NEVER_AUTOCOMPLETE = new Set(["new-password", "current-password", "one-time-code", "username", "cc-number", "cc-name",
    "cc-exp", "cc-csc"]);

  // Never filled. The equal-opportunity questions (origin, disability, veteran status) are the owner's to answer each time.
  const NEVER_ATTR = /(^|_)(preferred|middle|maiden|nickname|password|passwd|pwd|captcha|recaptcha|hcaptcha|otp|csrf|token|search|query|coupon|honeypot|username|login|consent|gdpr|rgpd|privacy|terms|newsletter|optin|opt_in|race|ethnicity|veteran|disability|handicap)(_|$)/;
  const NEVER_LABEL = /\b(preferred (first )?name|middle name|maiden name|nickname|deuxieme prenom|nom de jeune fille|surnom|password|mot de passe|captcha|i agree|j'accepte|i accept|i consent|je consens|privacy policy|politique de confidentialite|terms (and|&) conditions|conditions generales|newsletter|race|ethnic|veteran|disabilit|handicap|rqth|travailleur handicape|sexual orientation|orientation sexuelle)\b/;

  // [key, pattern] tried in order on words(name), words(id) and words(data-automation-id), each on its own.
  const ATTR = [
    ["email", /(^|_)e_?mail(_|$)|(^|_)email|courriel/],
    ["phone_country_code", /(phone|tel|mobile)_?(country|code|prefix|indicatif)|country_?(phone|calling|dial)_?code|(^|_)(dial|calling)_?code(_|$)/],
    ["phone", /(^|_)(phone|telephone|tel|mobile|cell|gsm|portable)(_|$)|phone_?number/],
    ["linkedin", /linked_?in/],
    ["github", /git_?hub/],
    ["current_company", /(^|_)(current_?)?(company|employer|organi[sz]ation|societe|entreprise)(_?name)?(_|$)|^org$/],
    ["first_name", /(^|_)(first|given)_?name|(^|_)f_?name(_|$)|prenom|vorname|voornaam/],
    ["last_name", /(^|_)(last|family|sur)_?name|(^|_)l_?name(_|$)|nachname|achternaam|nom_de_famille|^nom$|(^|_)candidate_nom$/],
    ["full_name", /(^|_)(full|complete|candidate|applicant|your|contact|legal)_?name(_|$)|^name$|nom_complet|(^|_)systemfield_name$|(^|_)nom_?prenom|(^|_)prenom_?nom/],
    ["city", /(^|_)(city|ville|town|locality|localite|commune)(_|$)/],
    ["postal_code", /postal|(^|_)zip(_|$)|zip_?code|post_?code|(^|_)cp(_|$)/],
    ["region", /(^|_)(state|province|region|county|departement)(_|$)/],
    ["country", /(^|_)(country|pays)(_|$)/],
    ["address_line", /(^|_)(address|adresse|street)(_?line)?_?1?(_|$)/],
    ["nationality", /nationalit|citizenship/],
    ["date_of_birth", /birth|naissance|(^|_)dob(_|$)|(^|_)bday(_|$)/],
    ["letter", /cover_?letter|lettre(_de)?_?motivation|motivation_?letter|(^|_)motivation(_|$)|(^|_)lm(_|$)/],
    ["cv_file", /resume|(^|_)cv(_|$)|curriculum|lebenslauf/],
    ["website", /(^|_)(website|portfolio|homepage|site_?web|personal_?(site|url)|web_?site)(_|$)|^url$/],
    ["salary", /salary|salaire|remuneration|pretention|compensation/],
    ["notice_period", /notice|preavis/],
    ["years_of_experience", /years?_?(of_?)?experience|experience_?years|annees?_?(d_?)?experience/],
    ["available_from", /availab|disponib/],
    ["current_title", /(^|_)(current_?)?(job_?)?title(_|$)|headline|current_?position|poste_?actuel/],
    ["summary", /(^|_)(summary|about|bio|presentation)(_|$)/],
  ];

  // [key, pattern] tried in order on the folded label, then on the folded placeholder.
  const LABEL = [
    ["email", /e-?mail|courriel|adresse (electronique|mail)/],
    ["phone_country_code", /(country|pays).{0,12}(code|indicatif)|indicatif|(dial|calling|phone) code|code (pays|telephonique)/],
    ["phone", /\b(phone|telephone|tel|mobile|portable|cell|gsm)\b|numero de (tel|mobile|portable)/],
    ["linkedin", /linkedin/],
    ["github", /github/],
    ["applied_position", /(position|poste|job|role|emploi).{0,20}(appl|postul|souhaite|vise|recherche|interest)|desired (position|role|job)|poste (souhaite|vise|recherche)/],
    ["current_company", /(current|present|most recent|latest|dernier|actuel).{0,20}(company|employer|employeur|entreprise|societe)|(employeur|entreprise|societe) actuel|^(company|employer|employeur|entreprise|societe|organi[sz]ation)( name)?\b/],
    ["current_title", /(current|present|most recent|latest).{0,20}(title|position|role|job)|(poste|fonction|intitule|emploi) (actuel|occupe)|^(job )?title\b|^headline\b|titre (du poste|professionnel)/],
    ["full_name", /\b(full|complete|your) name\b|^name\b|nom complet|nom (et|\/|&) ?prenom|prenom (et|\/|&) ?nom|^nom prenom|^prenom nom|nom et prenoms/],
    ["first_name", /\b(first|given|fore)[ -]?name\b|\bprenom\b|\bvorname\b|\bvoornaam\b/],
    ["last_name", /\b(last|family|sur)[ -]?name\b|nom de famille|nom d'usage|nom de naissance|^nom\b|\bnachname\b|\bachternaam\b/],
    ["date_of_birth", /date of birth|birth ?date|date de naissance|\bdob\b|\bnee? le\b/],
    ["nationality", /nationalit|citizenship|citoyennete/],
    ["postal_code", /\b(zip|postal|post ?code|postcode)\b|code postal/],
    ["city", /\b(city|town|ville|commune|localite)\b/],
    ["region", /\b(state|province|region|departement|county)\b/],
    ["country", /\b(country|pays)\b/],
    ["address_line", /\b(street|address|adresse)\b/],
    ["letter", /cover ?letter|lettre de motivation|motivation|message (to|a|au|pour) (the |la |le |l')?(hiring|recruit|employ)/],
    ["cv_file", /\b(resume|cv|c\.v\.|curriculum( vitae)?)\b|lebenslauf/],
    ["website", /\b(website|web site|portfolio|homepage)\b|site (web|internet|personnel)|personal (site|url|website)|^url\b/],
    ["salary", /salary|salaire|remuneration|pretentions?|compensation|expected pay/],
    ["notice_period", /notice period|preavis/],
    ["years_of_experience", /years? of .{0,24}experience|annees? d'experience|nombre d'annees|experience \((years|annees)\)/],
    ["available_from", /availab|disponib|(earliest|possible|desired) start date|when can you start|date de (debut|prise de poste) (souhaitee|possible)/],
    ["work_authorization", /authori[sz]ed to work|work (permit|authori[sz]ation)|right to work|eligible to work|permis de travail|autorisation de travail|titre de sejour|sponsor/],
    ["gender", /\b(gender|sexe|genre|civilite|salutation)\b/],
    ["school", /\b(school|university|college|institution)\b|\b(ecole|etablissement|universite)\b/],
    ["degree", /\b(degree|diploma|qualification)\b|\bdiplome\b/],
    ["summary", /\b(summary|about (you|yourself|me)|bio)\b|presentez[- ]vous|a propos de (vous|moi)|profil professionnel|resume de (votre )?profil/],
  ];

  // what kind of control a key may go into
  const TEXT = new Set(["text", "email", "tel", "url", "search", "number", "date", "month", ""]);
  const FILE_KEYS = new Set(["cv_file", "letter_file"]);
  const CHOICE_KEYS = new Set(["country", "phone_country_code", "gender", "nationality", "region", "work_authorization"]);
  const CIVILITY = /^(mr|mrs|ms|miss|m|mme|mlle|monsieur|madame|mademoiselle|herr|frau)\.?$/;

  function fromAttributes(d) {
    for (const source of ["name", "id", "automationId"]) {
      const text = words(d[source]);
      if (!text) continue;
      if (NEVER_ATTR.test(text)) return { key: null, never: true, why: `${source} "${d[source]}"` };
      for (const [key, pattern] of ATTR) if (pattern.test(text)) return { key, why: `${source} "${d[source]}"`, bare: /^(name|nom)$/.test(text) };
    }
    return null;
  }

  function fromText(d) {
    for (const source of ["label", "placeholder"]) {
      const text = fold(d[source]);
      if (!text || text.length > 160) continue;  // a paragraph is a question, not a field name
      if (NEVER_LABEL.test(text)) return { key: null, never: true, why: `${source} "${String(d[source]).slice(0, 60)}"` };
      for (const [key, pattern] of LABEL) {
        if (pattern.test(text)) return { key, why: `${source} "${String(d[source]).slice(0, 60)}"`, bare: /^(name|nom)\b ?\*?$/.test(text) };
      }
    }
    return null;
  }

  /** The key a field stands for once its control is taken into account, or null when that key cannot go there. */
  function fit(found, d) {
    let key = found.key;
    const tag = String(d.tag || "").toLowerCase();
    const type = String(d.type || "").toLowerCase();
    const isFile = tag === "input" && type === "file";
    const isChoice = tag === "select" || type === "radio" || type === "checkbox";
    if (key === "letter") key = isFile ? "letter_file" : "letter_text";
    if (isFile) return FILE_KEYS.has(key) ? key : null;
    if (FILE_KEYS.has(key)) return null;
    if (key === "current_title" && isChoice) {  // "Title": Mr / Mrs, not a job title
      return (d.options || []).some((o) => CIVILITY.test(fold(o))) ? "gender" : null;
    }
    if (type === "checkbox") return null;  // a tick is a statement: only the owner's own question rules tick one
    if (isChoice) return CHOICE_KEYS.has(key) ? key : null;
    if (key === "letter_text" || key === "summary") return tag === "textarea" ? key : null;
    if (tag === "textarea") return ["address_line", "work_authorization"].includes(key) ? key : null;
    if (tag !== "input" || !TEXT.has(type)) return null;
    if (type === "date" && !["date_of_birth", "available_from"].includes(key)) return null;
    if (type === "email" && key !== "email") return null;
    return key;
  }

  function classify(d, questions) {
    const tag = String(d.tag || "").toLowerCase();
    const type = String(d.type || "").toLowerCase();
    if (!["input", "select", "textarea"].includes(tag)) return null;
    if (tag === "input" && ["hidden", "password", "submit", "button", "reset", "image", "range", "color"].includes(type)) return null;
    const label = fold(d.label);
    for (const q of questions || []) {  // the owner's own rule comes before any reading of ours
      let pattern;
      try { pattern = new RegExp(q.match, "i"); } catch { continue; }
      if (label && (pattern.test(d.label) || pattern.test(label)) && !(tag === "input" && type === "file")) {
        return { key: "question", answer: q.answer, why: `your answer for /${q.match}/` };
      }
    }
    const auto = String(d.autocomplete || "").toLowerCase().trim().split(/\s+/).pop();
    if (NEVER_AUTOCOMPLETE.has(auto)) return null;
    const attributes = fromAttributes(d);
    const text = fromText(d);
    if ((attributes && attributes.never) || (text && text.never)) return null;
    let found = null;
    if (AUTOCOMPLETE[auto]) found = { key: AUTOCOMPLETE[auto], why: `autocomplete "${auto}"` };
    // a label that says more than a bare name="name" wins over it ("Nom" is a family name, name="name" may be either)
    else if (attributes && !(attributes.bare && text)) found = attributes;
    else found = text || attributes;
    if (!found) {
      if (tag === "input" && type === "tel") found = { key: "phone", why: "a telephone field" };
      else if (tag === "input" && type === "email") found = { key: "email", why: "an e-mail field" };
      else return null;
    }
    const key = fit(found, d);
    return key ? { key, why: found.why, bare: Boolean(found.bare) } : null;
  }

  /** Fields of one form, read together: a bare "Name" beside a first-name field is the family name. */
  function settle(classified) {
    const keys = new Set(classified.filter(Boolean).map((c) => c.key));
    for (const c of classified) {
      if (c && c.key === "full_name" && c.bare && keys.has("first_name") && !keys.has("last_name")) c.key = "last_name";
      if (c && c.key === "phone" && keys.has("phone_country_code")) c.key = "phone_national";
    }
    return classified;
  }

  Object.assign(GJB, { fold, words, classify, settle });
})(typeof globalThis !== "undefined" ? globalThis : this);
