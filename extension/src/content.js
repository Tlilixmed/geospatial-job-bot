// What the popup asks a page (each of its frames): what is here that I can fill (scan), and fill what the owner ticked
// (fill). Injected only when the toolbar button is used; nothing runs on a page before that. Nothing is ever submitted,
// no button is pressed, and no value leaves the browser: the profile is read from the extension's own storage.
(function (root) {
  "use strict";
  const GJB = (root.GJB = root.GJB || {});
  const fold = GJB.fold;
  const state = (GJB.state = GJB.state || { frame: Math.random().toString(36).slice(2, 8), units: new Map(), next: 0 });

  const FRENCH = /\b(le|la|les|des|une|est|vous|votre|vos|nous|avec|pour|dans|sur|poste|candidature|postuler|envoyer|prenom|nom)\b/g;
  const ENGLISH = /\b(the|and|you|your|with|for|our|this|will|are|apply|application|submit|first|name|position)\b/g;
  const GENERIC_UPLOAD = /^$|upload|attach|joindre|fichier|file|document|parcourir|browse|choisir|choose|deposer|drop|telecharger|piece/;
  const KEY_NAMES = { first_name: "First name", last_name: "Last name", full_name: "Full name", email: "E-mail", phone: "Phone",
    phone_national: "Phone (without country code)", phone_country_code: "Phone country code", country: "Country",
    website: "Website", linkedin: "LinkedIn", github: "GitHub", current_title: "Current job title",
    current_company: "Current employer", summary: "Summary", school: "School", degree: "Diploma",
    applied_position: "Position applied for", letter_text: "Cover letter (text)", cv_file: "CV (file)",
    letter_file: "Cover letter (file)", address_line: "Address", city: "City", postal_code: "Postal code", region: "Region",
    nationality: "Nationality", gender: "Gender / title", date_of_birth: "Date of birth", salary: "Salary expectation",
    notice_period: "Notice period", available_from: "Available from", years_of_experience: "Years of experience",
    work_authorization: "Work authorisation", question: "Your own answer" };

  const LISTED = new Set(["country", "phone_country_code", "gender", "nationality"]);

  function pageLanguage(doc) {
    const declared = (doc.documentElement.getAttribute("lang") || "").toLowerCase().slice(0, 2);
    const sample = fold((doc.body ? doc.body.innerText || doc.body.textContent : "").slice(0, 6000));
    const french = (sample.match(FRENCH) || []).length, english = (sample.match(ENGLISH) || []).length;
    // the text decides when it is clear (an English page for a French job, lang="en" left by a template)
    if (french > 2 * english && french >= 8) return "fr";
    if (english > 2 * french && english >= 8) return "en";
    if (declared === "fr" || declared === "en") return declared;
    return french > english ? "fr" : "en";
  }

  /** The job this page is about: schema.org's JobPosting when the page carries one, else its main heading. */
  function pageJob(doc) {
    let title = "", company = "";
    for (const script of doc.querySelectorAll('script[type="application/ld+json"]')) {
      let data;
      try { data = JSON.parse(script.textContent); } catch { continue; }
      const nodes = [].concat(data && data["@graph"] ? data["@graph"] : data);
      const posting = nodes.find((n) => n && [].concat(n["@type"]).includes("JobPosting"));
      if (posting) {
        title = String(posting.title || "");
        const org = posting.hiringOrganization;
        company = String((org && (org.name || org)) || "");
        break;
      }
    }
    const meta = (name) => { const el = doc.querySelector(`meta[property="${name}"], meta[name="${name}"]`); return el ? el.getAttribute("content") || "" : ""; };
    if (!title) {
      const heading = doc.querySelector("h1");
      title = heading ? (heading.textContent || "").replace(/\s+/g, " ").trim() : "";
      if (!title || title.length > 120) title = (meta("og:title") || doc.title || "").split(/\s+[|–—]\s+|\s+-\s+(?=[^-]*$)/)[0].trim();
    }
    if (!company) company = meta("og:site_name");
    return { title: GJB.cleanPosition(title).slice(0, 140), company: company.replace(/\s+/g, " ").trim().slice(0, 100) };
  }

  async function profile() {
    if (GJB.profile) return GJB.profile;  // handed over directly (tests)
    const stored = await root.browser.storage.local.get("profile");
    return stored.profile || null;
  }

  function valueOf(unit, found, prof, ctx) {
    // a box that opens a list is a list for what must be chosen (a country), a text box for the rest (a city)
    const d = unit.kind === "combo" && LISTED.has(found.key) ? { ...unit.d, tag: "select" } : unit.d;
    if (found.key === "city" && unit.kind === "combo") {  // a place search: the suggestion in the owner's own country
      const countries = Object.values(prof.languages).map((l) => l.country).filter(Boolean);
      return { ...GJB.valueFor("city", prof, ctx, d), prefer: countries };
    }
    if (found.key !== "question") return GJB.valueFor(found.key, prof, ctx, d);
    return ["text", "combo"].includes(unit.kind) ? { text: found.answer } : { choices: GJB.synonyms(found.answer) };
  }

  function preview(value) {
    if (value.file) return value.file.name;
    const text = value.text != null ? value.text : value.choices ? value.choices[0] : "";
    return text.length > 90 ? `${text.slice(0, 88).replace(/\s+/g, " ")}…` : text;
  }

  async function scan(ctx) {
    const doc = root.document;
    const prof = await profile();
    const view = doc.defaultView;  // the page's window: in a content script the global object is not it
    const top = view.top === view;
    const out = { frame: state.frame, top, url: doc.location.href, language: pageLanguage(doc), job: top ? pageJob(doc) : null,
      hasProfile: Boolean(prof), items: [], unknownRequired: [] };
    if (!prof) return out;
    ctx = { lang: ctx.lang || out.language, position: ctx.position || "", company: ctx.company || "" };
    const all = GJB.units(doc);
    const byForm = new Map();
    for (const unit of all) {
      if (!byForm.has(unit.form)) byForm.set(unit.form, []);
      byForm.get(unit.form).push(unit);
    }
    state.units.clear();
    for (const group of byForm.values()) {
      const found = GJB.settle(group.map((unit) => GJB.classify(unit.d, prof.questions)));
      const uploads = group.filter((unit, i) => unit.kind === "file" && !found[i]);
      if (!found.some((f) => f && f.key === "cv_file") && uploads.length === 1 && GENERIC_UPLOAD.test(fold(uploads[0].d.label))) {
        found[group.indexOf(uploads[0])] = { key: "cv_file", why: "the form's only upload" };  // one upload on an application form
      }
      group.forEach((unit, i) => {
        const label = (unit.d.label || unit.d.placeholder || unit.d.name || unit.d.id || "").replace(/\s+/g, " ").trim().slice(0, 90);
        if (!found[i]) {
          if (unit.d.required && !GJB.currentValue(unit) && unit.kind !== "checkbox") out.unknownRequired.push(label || unit.kind);
          return;
        }
        const value = valueOf(unit, found[i], prof, ctx);
        const uid = `${state.frame}:${state.next += 1}`;
        const current = GJB.currentValue(unit);
        const fillable = !value.note;
        state.units.set(uid, { unit, found: found[i] });
        out.items.push({ uid, key: found[i].key, name: KEY_NAMES[found[i].key] || found[i].key, label, why: found[i].why,
          kind: unit.kind, fillable, proposal: fillable ? preview(value) : "", note: value.note || "",
          current: current.length > 60 ? `${current.slice(0, 58)}…` : current,
          // a field that already holds something is the owner's or the site's: offered, not ticked. A phone box that
          // holds only the site's default dial prefix ("+33") holds nothing yet.
          ticked: fillable && (!current || (found[i].key.startsWith("phone") && /^\+?\d{0,4}$/.test(current.trim()))) });
        if (!fillable && unit.d.required && !current) GJB.mark(unit, "missing");
      });
    }
    return out;
  }

  async function fill(request) {
    const prof = await profile();
    const out = { frame: state.frame, filled: [], failed: [] };
    if (!prof) return out;
    const ctx = { lang: request.ctx.lang, position: request.ctx.position || "", company: request.ctx.company || "" };
    for (const uid of request.uids || []) {
      const entry = state.units.get(uid);
      if (!entry) continue;  // another frame's
      const value = valueOf(entry.unit, entry.found, prof, ctx);
      let problem = value.note || "";
      if (!problem) {
        try { problem = await GJB.write(entry.unit, value); } catch (error) { problem = String(error && error.message ? error.message : error).slice(0, 120); }
      }
      if (problem) out.failed.push({ uid, problem });
      else { out.filled.push(uid); GJB.mark(entry.unit, "filled"); }
    }
    return out;
  }

  GJB.run = (request) => (request.action === "fill" ? fill(request) : scan(request.ctx || {}));
  Object.assign(GJB, { scan, fill, pageLanguage, pageJob });
})(typeof globalThis !== "undefined" ? globalThis : this);
