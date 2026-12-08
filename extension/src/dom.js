// The page side: finding a form's controls (inside shadow trees too), reading what each one says about itself, and
// writing a value the way a person would, so the page's own scripts (React, Angular, Vue) notice it.
(function (root) {
  "use strict";
  const GJB = (root.GJB = root.GJB || {});
  const fold = GJB.fold;

  const shadowOf = (el) => {
    try { return el.openOrClosedShadowRoot || el.shadowRoot || null; } catch { return el.shadowRoot || null; }
  };

  /** Every input, select and textarea of a document, the ones inside shadow trees included (SmartRecruiters, Workday). */
  function controls(node, out = []) {
    for (const el of node.querySelectorAll("*")) {
      if (/^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName)) out.push(el);
      const shadow = shadowOf(el);
      if (shadow) controls(shadow, out);
    }
    return out;
  }

  function usable(el) {
    if (el.disabled || el.readOnly) return false;
    const type = (el.getAttribute("type") || "").toLowerCase();
    if (["hidden", "submit", "button", "reset", "image", "password"].includes(type)) return false;
    if (type === "file") return true;  // upload inputs are hidden behind a button more often than not
    if (type === "radio" || type === "checkbox") return true;  // restyled ones are often invisible themselves
    // a styled list keeps a technical input beside what the visitor sees (react-select's required twin): not a field
    if (el.getAttribute("aria-hidden") === "true") return false;
    const view = el.ownerDocument.defaultView;
    const style = view ? view.getComputedStyle(el) : null;
    const box = el.getBoundingClientRect();
    if (box.width < 3 || box.height < 3 || (style && Number(style.opacity) === 0)) return false;
    return el.getClientRects().length > 0 && (!style || (style.visibility !== "hidden" && style.display !== "none"));
  }

  /** The words of a node without those of the controls inside it (a label that wraps a list has the list's options). */
  function wordsOf(node) {
    if (!node) return "";
    let source = node;
    const NOT_WORDS = "select, textarea, script, style, option, svg, [aria-hidden='true']";  // lists, icons and their fallbacks
    if (node.querySelector && node.querySelector(NOT_WORDS)) {
      source = node.cloneNode(true);
      for (const inner of source.querySelectorAll(NOT_WORDS)) inner.remove();
    }
    return (source.textContent || "").replace(/\s+/g, " ").trim();
  }

  function byId(el, id) {
    const scope = el.getRootNode();
    return scope && scope.getElementById ? scope.getElementById(id) : el.ownerDocument.getElementById(id);
  }

  /** The nearest text that names a control and stands before it: a label, a legend, a heading of its group. */
  function nearbyLabel(el, maxDepth) {
    let node = el;
    for (let depth = 0; depth < maxDepth && node.parentElement; depth += 1) {
      node = node.parentElement;
      const candidates = node.querySelectorAll("label, legend, dt, h3, h4, h5, [class*='label'], [class*='Label'], [class*='question'], [class*='Question']");
      let best = "";
      for (const candidate of candidates) {
        if (candidate.contains(el) || !(candidate.compareDocumentPosition(el) & 4)) continue;  // 4: el follows it
        const text = wordsOf(candidate);
        if (text && text.length <= 200) best = text;  // the last one before the control is the closest
      }
      if (best) return best;
    }
    return "";
  }

  function labelOf(el) {
    const found = [];
    for (const id of (el.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean)) found.push(wordsOf(byId(el, id)));
    if (el.labels) for (const label of el.labels) found.push(wordsOf(label));
    if (el.getAttribute("aria-label")) found.push(el.getAttribute("aria-label"));
    // a label and an aria-label often say the same thing: once is enough ("First Name* First Name")
    const said = [];
    for (const part of found.filter(Boolean)) {
      const plain = fold(part).replace(/[*:()]/g, "").trim();
      if (plain && !said.some((s) => s.plain.includes(plain))) said.push({ part, plain });
    }
    let text = said.map((s) => s.part).join(" ");
    if (!text && el.closest("label")) text = wordsOf(el.closest("label"));
    if (!text) text = nearbyLabel(el, 4);
    if (!text) text = el.getAttribute("title") || "";
    return text.slice(0, 300);
  }

  /** What a radio or tick box stands for is said by its group; what it answers, by its own label. */
  function groupLabel(el) {
    const group = el.closest("fieldset, [role='radiogroup'], [role='group']");
    if (group) {
      const by = (group.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean).map((id) => wordsOf(byId(group, id))).join(" ");
      const legend = group.querySelector("legend");
      const text = by || group.getAttribute("aria-label") || wordsOf(legend);
      if (text) return text.slice(0, 300);
    }
    return nearbyLabel(el.closest("label") || el, 5);
  }

  function optionLabel(el) {
    const own = el.labels && el.labels.length ? wordsOf(el.labels[0]) : wordsOf(el.closest("label"));
    return own || el.getAttribute("aria-label") || el.value || "";
  }

  const hook = (el) => el.getAttribute("data-automation-id") || el.getAttribute("data-testid") || el.getAttribute("data-qa")
    || el.getAttribute("data-ui") || el.getAttribute("data-field") || "";

  /** A form's controls as units: one per text box, list or upload, and one per group of radio buttons. */
  function units(doc) {
    const out = [];
    const groups = new Map();
    for (const el of controls(doc)) {
      if (!usable(el)) continue;
      const tag = el.tagName.toLowerCase();
      const type = (el.getAttribute("type") || (tag === "input" ? "text" : "")).toLowerCase();
      const required = el.required || el.getAttribute("aria-required") === "true";
      if (type === "radio") {
        const key = `${el.name || el.id}|${(el.form && [...el.ownerDocument.forms].indexOf(el.form)) || 0}`;
        if (!groups.has(key)) {
          const unit = { kind: "radio", elements: [], form: el.form || el.getRootNode(),
            d: { tag, type, name: el.name, id: "", automationId: hook(el), autocomplete: "", label: groupLabel(el), placeholder: "", options: [], required } };
          groups.set(key, unit);
          out.push(unit);
        }
        const unit = groups.get(key);
        unit.elements.push(el);
        unit.d.options.push(optionLabel(el));
        continue;
      }
      const d = { tag, type, name: el.getAttribute("name") || "", id: el.id || "", automationId: hook(el),
        autocomplete: el.getAttribute("autocomplete") || "", placeholder: el.getAttribute("placeholder") || "",
        accept: el.getAttribute("accept") || "", required,
        label: type === "checkbox" ? [groupLabel(el), optionLabel(el)].filter(Boolean).join(" ") : labelOf(el),
        options: tag === "select" ? [...el.options].map((o) => (o.textContent || "").trim()) : [] };
      const opensList = tag === "input" && (el.getAttribute("role") === "combobox" || /^(list|both)$/.test(el.getAttribute("aria-autocomplete") || "")
        || el.getAttribute("aria-haspopup") === "listbox");
      out.push({ kind: tag === "select" ? "select" : type === "file" ? "file" : type === "checkbox" ? "checkbox" : opensList ? "combo" : "text",
        elements: [el], form: el.form || el.getRootNode(), d });
    }
    return out;
  }

  // ---------------------------------------------------------------------------------------------- writing
  const fire = (el, ...names) => { for (const name of names) el.dispatchEvent(new Event(name, { bubbles: true })); };

  /** Through the prototype's own setter: a framework that wraps the element's value still sees the change as typed. */
  function setText(el, value, stay) {
    const view = el.ownerDocument.defaultView;
    const proto = el.tagName === "TEXTAREA" ? view.HTMLTextAreaElement.prototype : view.HTMLInputElement.prototype;
    const limit = el.maxLength > 0 ? el.maxLength : Infinity;
    const text = String(value).slice(0, limit);
    try { el.focus({ preventScroll: true }); } catch { /* not focusable: write anyway */ }
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, text);
    fire(el, "input", "change");
    if (el.getAttribute("type") === "tel") fire(el, "keyup");  // phone widgets read the number on a key, not on input
    if (!stay) el.dispatchEvent(new Event("blur"));           // a box that opens a list closes it when left
    // a phone box that rewrites the number its own way ("+44 20 7946 0000") has kept it
    const kept = el.value === text || (el.getAttribute("type") === "tel" && el.value.replace(/\D/g, "").endsWith(text.replace(/\D/g, "").slice(-7)));
    return kept ? "" : "the page did not keep the value";
  }

  const boundary = (needle) => new RegExp(`(^|[^0-9a-z+])${needle.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}([^0-9a-z]|$)`);

  /** The option that says one of the choices: the same words first, then the choice as a whole word of the option. */
  function pick(options, choices) {
    const texts = options.map((o) => fold(o));
    for (const choice of choices) {
      const wanted = fold(choice);
      if (!wanted) continue;
      const exact = texts.indexOf(wanted);
      if (exact !== -1) return exact;
    }
    for (const choice of choices) {
      const wanted = fold(choice);
      if (wanted.length < 2) continue;
      const within = texts.findIndex((t) => boundary(wanted).test(t));
      if (within !== -1) return within;
    }
    return -1;
  }

  function setSelect(el, choices) {
    const options = [...el.options];
    let index = pick(options.map((o) => o.textContent), choices);
    if (index === -1) index = pick(options.map((o) => o.value), choices);
    if (index === -1) return "none of its options says that";
    el.selectedIndex = index;
    fire(el, "input", "change");
    return "";
  }

  function setRadio(elements, labels, choices) {
    const index = pick(labels, choices);
    if (index === -1) return "none of its options says that";
    if (!elements[index].checked) elements[index].click();
    return elements[index].checked ? "" : "the page did not keep the choice";
  }

  function setCheckbox(el, choices) {
    const said = fold(choices[0]);
    const yes = GJB.synonyms("yes").map(fold).includes(said), no = GJB.synonyms("no").map(fold).includes(said);
    if (!yes && !no) return "a tick box takes yes or no";
    if (el.checked !== yes) el.click();
    return el.checked === yes ? "" : "the page did not keep the choice";
  }

  function setFile(el, file) {
    const accept = (el.getAttribute("accept") || "").toLowerCase();
    if (accept && !/pdf|\*\/\*|application\/\*/.test(accept)) return `it takes ${accept} only`;
    const view = el.ownerDocument.defaultView;
    const bytes = Uint8Array.from(view.atob(file.base64), (c) => c.charCodeAt(0));
    const transfer = new view.DataTransfer();
    transfer.items.add(new view.File([bytes], file.name, { type: file.type || "application/pdf" }));
    el.files = transfer.files;
    fire(el, "input", "change");
    return el.files.length === 1 && el.files[0].name === file.name ? "" : "the page did not keep the file";
  }

  /** The first non-null answer of `look`, asked again each time the page changes, or null after `ms`. Watching the page
   * rather than polling it: a list is taken the moment it opens, and one timer is all a slowed-down tab has to honour. */
  function whenThePageShows(doc, look, ms) {
    return new Promise((resolve) => {
      const first = look();
      if (first != null) { resolve(first); return; }
      const view = doc.defaultView;
      const done = (value) => { observer.disconnect(); view.clearTimeout(timer); resolve(value); };
      const observer = new view.MutationObserver(() => { const seen = look(); if (seen != null) done(seen); });
      const timer = view.setTimeout(() => done(look()), ms);
      observer.observe(doc.documentElement, { childList: true, subtree: true, characterData: true });
    });
  }

  /** Everything a real click sends, in its order. A styled list (react-select on Greenhouse) opens on the whole
   * sequence and ignores a lone mousedown or a lone click; checked on a live form on 2026-12-08. */
  function press(target) {
    const view = target.ownerDocument.defaultView;
    const init = { bubbles: true, cancelable: true, button: 0, view };
    for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup", "click"]) {
      const pointer = type.startsWith("pointer") && view.PointerEvent;
      target.dispatchEvent(pointer ? new view.PointerEvent(type, { ...init, pointerId: 1, pointerType: "mouse", isPrimary: true }) : new view.MouseEvent(type, init));
    }
  }

  /** The options a type-ahead box shows once something is typed in it: the list it names, else any list on the page. */
  function shownOptions(el) {
    const doc = el.ownerDocument;
    const named = `${el.getAttribute("aria-controls") || ""} ${el.getAttribute("aria-owns") || ""}`.split(/\s+/).filter(Boolean)
      .map((id) => byId(el, id)).find(Boolean);
    return [...(named || doc).querySelectorAll("[role='option']")].filter((o) => o.getClientRects().length > 0);
  }

  /** A box that opens a list (react-select, a place search): type a choice, then take the option that says it. A list
   * that must be chosen from and offers nothing is left empty; a free box keeps what was typed. */
  async function setCombo(el, choices, mustChoose, prefer) {
    const view = el.ownerDocument.defaultView;
    const wanted = (prefer || []).map(fold).filter(Boolean);
    if (el.getAttribute("aria-expanded") !== "true") press(el);  // opened as a visitor opens it
    for (const choice of choices.slice(0, 2)) {
      setText(el, choice, true);
      const option = await whenThePageShows(el.ownerDocument, () => {
        const options = shownOptions(el);
        // several places share a name: the one in the owner's own country, when the list has it
        const near = wanted.length ? options.filter((o) => wanted.some((w) => fold(o.textContent).includes(w))) : [];
        const among = near.length && pick(near.map((o) => o.textContent), choices) !== -1 ? near : options;
        const index = pick(among.map((o) => o.textContent), choices);
        return index === -1 ? null : among[index];
      }, 2500);  // a place search asks its server first
      if (option) {
        press(option);
        return "";
      }
    }
    el.dispatchEvent(new view.FocusEvent("focusout", { bubbles: true }));
    el.dispatchEvent(new Event("blur"));
    await new Promise((resolve) => view.setTimeout(resolve, 120));  // a list that takes only its own entries empties the box
    if (!mustChoose && el.value) return "";  // a free box that kept the typed words
    if (el.value) setText(el, "");
    return "its list offered nothing that says that";
  }

  /** Write one unit's value. "" when it is in, else why not. */
  async function write(unit, value) {
    const el = unit.elements[0];
    if (value.file) return unit.kind === "file" ? setFile(el, value.file) : "not an upload";
    const choices = value.choices || (value.text != null ? [value.text] : []);
    if (!choices.length) return "nothing to write";
    if (unit.kind === "select") return setSelect(el, choices);
    if (unit.kind === "radio") return setRadio(unit.elements, unit.d.options, choices);
    if (unit.kind === "checkbox") return setCheckbox(el, choices);
    if (unit.kind === "file") return "an upload takes a file";
    if (unit.kind === "combo") return setCombo(el, choices, Boolean(value.choices), value.prefer);
    return setText(el, choices[0]);
  }

  function currentValue(unit) {
    const el = unit.elements[0];
    if (unit.kind === "file") return el.files && el.files.length ? el.files[0].name : "";
    if (unit.kind === "radio") { const on = unit.elements.findIndex((r) => r.checked); return on === -1 ? "" : unit.d.options[on]; }
    if (unit.kind === "checkbox") return el.checked ? "✓" : "";
    if (unit.kind === "select") return el.selectedIndex > 0 || (el.selectedIndex === 0 && el.value) ? (el.options[el.selectedIndex].textContent || "").trim() : "";
    if (unit.kind === "combo" && !el.value) {  // a styled list shows its choice beside the box, not in it
      const holder = el.closest("[class*='select'], [class*='Select'], [class*='combobox'], [class*='Combobox']");
      const shown = holder ? holder.querySelector("[class*='single-value'], [class*='singleValue'], [class*='selected-value']") : null;
      return shown ? (shown.textContent || "").trim() : "";
    }
    return el.value || "";
  }

  function mark(unit, state) {
    const color = { filled: "#2e7d32", missing: "#e65100" }[state];
    for (const el of unit.kind === "file" || unit.kind === "radio" ? [unit.elements[0].closest("label, div, fieldset") || unit.elements[0]] : unit.elements) {
      el.style.outline = color ? `2px solid ${color}` : "";
      el.style.outlineOffset = color ? "1px" : "";
      el.setAttribute("data-gjb", state);
    }
  }

  Object.assign(GJB, { controls, units, write, currentValue, mark, labelOf, pick });
})(typeof globalThis !== "undefined" ? globalThis : this);
