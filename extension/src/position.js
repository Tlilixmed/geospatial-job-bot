// How the position is named, and the letter as text. A port of geojobbot/documents/letter.py (clean_position, masculine,
// with_article, position_fields): the same rules must hold in the browser and in the bot's own documents, so both run
// the same cases, extension/tests/position_cases.json (tests/position.test.mjs here, tests/unit/test_autofill.py there).
// Change one side and that file, and the other side's test says so.
(function (root) {
  "use strict";
  const GJB = (root.GJB = root.GJB || {});
  const fold = GJB.fold;
  const L = "\\p{L}";

  // "(H/F)", "(m/w/d)", "- F/H": the posting's marker, not part of the position (longest first: "m/f/d" before "m/f")
  const GENDER_MARKER = new RegExp(`\\s*(?:[-–|]\\s*)?\\(?(?<!${L})(?:m\\s*/\\s*w\\s*/\\s*d|m\\s*/\\s*f\\s*/\\s*d|w\\s*/\\s*m\\s*/\\s*d|f\\s*/\\s*m\\s*/\\s*d|`
    + `h\\s*/\\s*f|f\\s*/\\s*h|m\\s*/\\s*f|f\\s*/\\s*m|all\\s+genders)(?!${L})\\)?`, "giu");
  // "- CDI", "(Ref 1234)": the contract type and the reference some boards append
  const CONTRACT_MARKER = new RegExp("\\s*(?:[-–|,]\\s*|\\()(?:cdi|cdd|stage|interim|intérim|full[\\s-]?time|part[\\s-]?time|permanent|"
    + "temporary|contract|ref\\.?\\s*[\\p{L}\\p{N}_-]+|réf\\.?\\s*[\\p{L}\\p{N}_-]+)\\)?\\s*$", "iu");
  // "Expert(e)", "Expert(e)s", "Coordonnateur(-rice)"; or "Expert·e", "Chargé.e.s", "Technicien-ne", "Geomatiker/in"
  const FEMININE_SUFFIX = new RegExp(`(?<=${L})(?:\\(\\s*[-·•⋅‧.]?\\s*(${L}{1,6})\\s*\\)`
    + `|([·•⋅‧.\\-/*:_])(${L}{1,6})((?:[·•⋅‧.]s)?)(?!${L}))`, "giu");
  const SPACED_E = new RegExp(`(?<=${L})\\s+\\(\\s*e\\s*\\)(?!${L})`, "giu");
  const DOUBLE_FORM = new RegExp(`(?<!${L})(${L}+)(\\s*/\\s*|\\s+ou\\s+)(${L}+)(?!${L})`, "giu");
  const WORD = new RegExp(`${L}+`, "gu");
  const TRAILING_WORD = new RegExp(`${L}+$`, "u");
  const ENGLISH_ENDINGS = ["ist", "yst", "ect"];
  const GERMAN_SEPARATORS = "/*:_(";
  const FEMININE_ROLES = new Map([
    ["technicienne", "technicien"], ["géomaticienne", "géomaticien"], ["informaticienne", "informaticien"],
    ["ingénieure", "ingénieur"], ["dessinatrice", "dessinateur"], ["projeteuse", "projeteur"], ["chargée", "chargé"],
    ["experte", "expert"], ["coordinatrice", "coordinateur"], ["coordonnatrice", "coordonnateur"], ["consultante", "consultant"],
    ["développeuse", "développeur"], ["développeure", "développeur"], ["directrice", "directeur"],
    ["administratrice", "administrateur"], ["opératrice", "opérateur"], ["assistante", "assistant"], ["animatrice", "animateur"],
    ["conductrice", "conducteur"], ["contrôleuse", "contrôleur"], ["superviseuse", "superviseur"], ["superviseure", "superviseur"],
    ["conseillère", "conseiller"], ["chercheuse", "chercheur"], ["chercheure", "chercheur"], ["enquêtrice", "enquêteur"],
    ["inspectrice", "inspecteur"], ["auditrice", "auditeur"], ["formatrice", "formateur"], ["rédactrice", "rédacteur"],
    ["programmeuse", "programmeur"], ["intégratrice", "intégrateur"], ["arpenteuse", "arpenteur"], ["arpenteure", "arpenteur"],
    ["cheffe", "chef"], ["adjointe", "adjoint"], ["employée", "employé"], ["attachée", "attaché"],
    ["déléguée", "délégué"], ["référente", "référent"], ["alternante", "alternant"], ["doctorante", "doctorant"],
    ["étudiante", "étudiant"], ["confirmée", "confirmé"], ["expérimentée", "expérimenté"], ["débutante", "débutant"],
    ["diplômée", "diplômé"],
  ].map(([feminine, masculineWord]) => [fold(feminine), masculineWord]));

  function feminineOf(masc, ending) {
    const m = fold(masc), e = fold(ending);
    return (e === "e" && !masc.toLowerCase().endsWith("e")) || (e === "ne" && m.endsWith("n")) || (e === "le" && m.endsWith("l"))
      || (e === "fe" && m.endsWith("f")) || (["se", "euse"].includes(e) && m.endsWith("eur"))
      || (["rice", "trice"].includes(e) && m.endsWith("teur")) || (["ere", "iere"].includes(e) && m.endsWith("er"))
      || (["ve", "ive"].includes(e) && m.endsWith("f"));
  }

  function isFeminine(fem, masc) {
    const f = fold(fem), m = fold(masc);
    if (ENGLISH_ENDINGS.some((end) => m.endsWith(end)) || f === m) return false;
    const forms = [m + "e", m + "ne", m + "le", m + "fe", m + "in", m.endsWith("eur") ? m.slice(0, -1) + "se" : "",
      m.endsWith("teur") ? m.slice(0, -3) + "rice" : "", m.endsWith("er") ? m.slice(0, -2) + "ere" : "",
      m.endsWith("f") ? m.slice(0, -1) + "ve" : ""];
    return forms.filter(Boolean).includes(f);
  }

  function sameCase(like, word) {
    const upper = like.length > 1 && like === like.toUpperCase() && like !== like.toLowerCase();
    if (upper) return word.toUpperCase();
    return like[0] !== like[0].toLowerCase() ? word[0].toUpperCase() + word.slice(1) : word;
  }

  function masculine(text) {
    let out = String(text || "").replace(SPACED_E, "");
    out = out.replace(FEMININE_SUFFIX, (match, paren, separator, ending, plural, offset, whole) => {
      const base = (whole.slice(0, offset).match(TRAILING_WORD) || [""])[0];
      const end = paren || ending;
      const german = ["in", "innen"].includes(fold(end)) && GERMAN_SEPARATORS.includes(paren ? "(" : separator);
      return german || feminineOf(base, end) ? (plural ? "s" : "") : match;
    });
    out = out.replace(DOUBLE_FORM, (match, first, _between, second) =>
      (isFeminine(second, first) ? first : isFeminine(first, second) ? second : match));
    return out.replace(WORD, (word) => (FEMININE_ROLES.has(fold(word)) ? sameCase(word, FEMININE_ROLES.get(fold(word))) : word));
  }

  /** The position as the candidate names it: masculine, without the posting's gender marker, contract type or reference. */
  function cleanPosition(title) {
    let position = masculine(title).replace(GENDER_MARKER, "");
    while (CONTRACT_MARKER.test(position)) position = position.replace(CONTRACT_MARKER, "");
    return position.replace(/\s{2,}/g, " ").replace(/^[ \-–|,]+|[ \-–|,]+$/g, "");
  }

  // English "an": before a vowel sound. "a University", "a UAV" and "a European" start with a "you" sound.
  const EN_AN = /^(?:[AaIiOoÀ-Åà-å]|[EeÈ-Ëè-ë](?![Uu])|[Uu](?![A-Z]|ni|s[aeu]|ti|te|b|k|r[aeio]))/;

  /** French "d'Ingénieur SIG", "de Technicien SIG"; English "a GIS Engineer", "an Analyst", "an Urban Planner". */
  function withArticle(position, lang) {
    const text = String(position || "").trim();
    const first = fold(text.slice(0, 1));
    if (lang === "en") return (EN_AN.test(text) ? "an " : "a ") + text;
    return (first && "aeiouyh".includes(first) ? "d'" : "de ") + text;
  }

  function positionFields(position, lang) {
    return { subject_position: lang === "en" ? String(position).trim() : withArticle(position, lang), body_position: withArticle(position, lang) };
  }

  /** The master letter's body as text for a "cover letter" box: its paragraphs and the signature, with the position
   * written in. Every other word is the master's; a field the page cannot give (the addressee) keeps the master's. */
  function letterText(letter, position, company) {
    if (!letter || !String(position || "").trim()) return "";
    const values = { ...(letter.fields || {}), ...positionFields(position, letter.language), ...(company ? { company } : {}) };
    const fill = (text) => String(text).replace(/\{([a-z_]+)\}/g, (token, name) => (name in values ? values[name] : token));
    return [...letter.paragraphs.map(fill), letter.signature].filter(Boolean).join("\n\n");
  }

  Object.assign(GJB, { masculine, cleanPosition, withArticle, positionFields, letterText });
})(typeof globalThis !== "undefined" ? globalThis : this);
