// The popup: reads the page when it opens, shows what it would write, and writes what stays ticked. It never presses a
// button of the page. "?tab=<id>" names the tab to work on (the end-to-end test opens the popup as a page).
"use strict";

const FILES = ["src/rules.js", "src/position.js", "src/values.js", "src/dom.js", "src/content.js"];
const $ = (id) => document.getElementById(id);
const view = { tab: null, lang: null, items: [], edited: { position: false, company: false } };

async function targetTab() {
  const named = new URLSearchParams(location.search).get("tab");
  if (named) return Number(named);
  const [tab] = await browser.tabs.query({ active: true, currentWindow: true });
  return tab.id;
}

async function inject(tab) {
  for (const file of FILES) await browser.tabs.executeScript(tab, { file: `/${file}`, allFrames: true, runAt: "document_idle" });
}

async function ask(request) {
  const results = await browser.tabs.executeScript(view.tab, { code: `GJB.run(${JSON.stringify(request)})`, allFrames: true });
  return results.filter((r) => r && typeof r === "object");
}

const ctx = () => ({ lang: view.lang, position: $("position").value.trim(), company: $("company").value.trim() });

function setLanguage(lang) {
  view.lang = lang;
  $("lang-fr").setAttribute("aria-pressed", String(lang === "fr"));
  $("lang-en").setAttribute("aria-pressed", String(lang === "en"));
}

function render(frames) {
  const list = $("list");
  list.textContent = "";
  view.items = frames.flatMap((f) => f.items);
  if (!frames.some((f) => f.hasProfile)) {
    const p = document.createElement("p");
    p.className = "empty";
    p.append("No profile yet. Import yours in the ");
    const link = document.createElement("a");
    link.href = "#";
    link.textContent = "options";
    link.addEventListener("click", (event) => { event.preventDefault(); browser.runtime.openOptionsPage(); });
    p.append(link, ".");
    list.append(p);
    $("fill").disabled = true;
    return;
  }
  if (!view.items.length) {
    const p = document.createElement("p");
    p.className = "empty";
    p.textContent = "No field here that I recognise. If the form opens after a button (\"Apply\", \"Postuler\"), press it first.";
    list.append(p);
  }
  for (const item of view.items) {
    const row = document.createElement("label");
    row.className = `item${item.fillable ? "" : " off"}`;
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = item.ticked;
    box.disabled = !item.fillable;
    box.dataset.uid = item.uid;
    box.addEventListener("change", count);
    const what = document.createElement("div");
    what.className = "what";
    const name = document.createElement("div");
    name.className = "name";
    name.textContent = item.name;
    if (item.label && item.label.toLowerCase() !== item.name.toLowerCase()) {
      const label = document.createElement("span");
      label.className = "label";
      label.textContent = ` · ${item.label}`;
      name.append(label);
    }
    name.title = `Recognised by ${item.why}`;
    const value = document.createElement("div");
    value.className = item.fillable ? "value" : "note";
    value.textContent = item.fillable ? item.proposal : item.note;
    what.append(name, value);
    if (item.current) {
      const has = document.createElement("div");
      has.className = "has";
      has.textContent = `already there: ${item.current}`;
      what.append(has);
    }
    row.append(box, what);
    list.append(row);
  }
  const unknown = frames.flatMap((f) => f.unknownRequired);
  if (unknown.length) {
    const p = document.createElement("p");
    p.className = "left";
    p.textContent = `Required and left for you: ${unknown.slice(0, 8).join(" · ")}${unknown.length > 8 ? ` · and ${unknown.length - 8} more` : ""}`;
    list.append(p);
  }
  count();
}

function count() {
  const ticked = document.querySelectorAll("#list input:checked").length;
  $("fill").disabled = !ticked;
  $("fill").textContent = ticked ? `Fill ${ticked}` : "Fill";
}

async function scan() {
  const frames = await ask({ action: "scan", ctx: ctx() });
  const top = frames.find((f) => f.top) || frames[0];
  if (top && !view.lang) setLanguage(top.language);
  if (top && top.job) {
    if (!view.edited.position && !$("position").value) $("position").value = top.job.title;
    if (!view.edited.company && !$("company").value) $("company").value = top.job.company;
  }
  return frames;
}

async function refresh() {
  $("status").className = "";
  try {
    await scan();                    // the page's language and job first,
    render(await scan());            // then what to write, with them
    $("status").textContent = view.items.length ? "Nothing is sent: you check and submit." : "";
  } catch (error) {
    $("list").textContent = "";
    const p = document.createElement("p");
    p.className = "empty";
    p.textContent = "This page cannot be read (a browser page, or one that forbids extensions).";
    $("list").append(p);
    console.warn("scan failed", error);
  }
}

async function fill() {
  const uids = [...document.querySelectorAll("#list input:checked")].map((box) => box.dataset.uid);
  $("fill").disabled = true;
  $("status").className = "";
  $("status").textContent = "Filling…";
  try {
    const results = await ask({ action: "fill", ctx: ctx(), uids });
    const filled = results.flatMap((r) => r.filled), failed = results.flatMap((r) => r.failed);
    render(await scan());
    $("status").className = "done";
    $("status").textContent = `Filled ${filled.length}${failed.length ? `, ${failed.length} not (${failed[0].problem})` : ""}. Check, then submit yourself.`;
  } catch (error) {  // said, never swallowed: a form half filled without a word would be worse than one not filled
    $("status").textContent = `Stopped: ${String(error && error.message ? error.message : error).slice(0, 140)}. Check what is filled.`;
    count();
  }
}

let timer = null;
function edited(field) {
  view.edited[field] = true;
  clearTimeout(timer);
  timer = setTimeout(async () => render(await scan()), 350);
}

document.addEventListener("DOMContentLoaded", async () => {
  $("lang-fr").addEventListener("click", async () => { setLanguage("fr"); render(await scan()); });
  $("lang-en").addEventListener("click", async () => { setLanguage("en"); render(await scan()); });
  $("position").addEventListener("input", () => edited("position"));
  $("company").addEventListener("input", () => edited("company"));
  $("fill").addEventListener("click", fill);
  try {
    view.tab = await targetTab();
    await inject(view.tab);
  } catch (error) {
    console.warn("inject failed", error);
  }
  await refresh();
});
