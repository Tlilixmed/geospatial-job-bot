// The extension itself, in a real headless Firefox: installed as it ships, given a made-up profile through its options
// page, and driven through its popup on form pages served from this machine. Nothing here touches a real site.
// Run: npm install, then npm run test:browser (needs Firefox; the driver is fetched once by selenium-manager).
import assert from "node:assert/strict";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";
import { Builder, By, until } from "selenium-webdriver";
import firefox from "selenium-webdriver/firefox.js";
import { profile } from "../load.mjs";

const HERE = fileURLToPath(new URL(".", import.meta.url));
const EXTENSION = join(HERE, "..", "..");
const SHIPPED = ["manifest.json", "src", "popup", "options", "icons"];  // what the extension is made of
const ID = JSON.parse(readFileSync(join(EXTENSION, "manifest.json"), "utf8")).browser_specific_settings.gecko.id;
const UUID = "0d5c1f6e-6f0b-4a2e-9d3a-7b1c2e4f5a60";  // fixed for the test profile, so its pages have a known address
const PAGE = `moz-extension://${UUID}`;
const ANSWERS = { personal: { city: "Leeds", gender: "Homme", date_of_birth: "1996-03-09" }, job: {},
  questions: [{ match: "permis de conduire|driving licen[cs]e", answer: "Oui" }] };

let driver, server, port, work;

before(async () => {
  work = mkdtempSync(join(tmpdir(), "gjb-autofill-"));
  for (const part of SHIPPED) cpSync(join(EXTENSION, part), join(work, "extension", part), { recursive: true });
  writeFileSync(join(work, "profile.json"), JSON.stringify(profile(ANSWERS)));
  server = http.createServer((request, response) => {
    try {
      const body = readFileSync(join(HERE, "fixtures", request.url.split("?")[0].replace(/[^\w.]/g, "")));
      response.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }).end(body);
    } catch { response.writeHead(404).end(); }
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  port = server.address().port;
  const options = new firefox.Options().addArguments("-headless")
    .setPreference("extensions.webextensions.uuids", JSON.stringify({ [ID]: UUID }));
  // extension pages are privileged ones: the driver may open them only when it is started with this flag
  const service = new firefox.ServiceBuilder().addArguments("--allow-system-access");
  driver = await new Builder().forBrowser("firefox").setFirefoxOptions(options).setFirefoxService(service).build();
  await driver.installAddon(join(work, "extension"), true);
  await driver.get(`${PAGE}/options/options.html`);
  await driver.findElement(By.id("file")).sendKeys(join(work, "profile.json"));
  await driver.wait(until.elementTextIs(driver.findElement(By.id("message")), "Imported."), 10000);
});

after(async () => {
  if (driver) await driver.quit();
  if (server) server.close();
  if (work) rmSync(work, { recursive: true, force: true });
});

/** Open a form page, then the popup (as a page) on that tab; hands back both window handles. */
async function popupOn(file) {
  await driver.switchTo().newWindow("tab");
  const form = await driver.getWindowHandle();
  await driver.get(`http://127.0.0.1:${port}/${file}`);
  await driver.switchTo().newWindow("tab");
  const popup = await driver.getWindowHandle();
  await driver.get(`${PAGE}/options/options.html`);  // an extension page, to ask the browser for the form's tab id
  const tab = await driver.executeAsyncScript(`const done = arguments[arguments.length - 1];
    browser.tabs.query({ url: "http://127.0.0.1/${file}*" }).then((tabs) => done(tabs.length ? tabs[tabs.length - 1].id : null));`);
  assert.ok(tab, "the form's tab was not found");
  await driver.get(`${PAGE}/popup/popup.html?tab=${tab}`);
  await driver.wait(until.elementLocated(By.css("#list .item, #list .empty:not(:only-child)")), 15000);
  await driver.wait(async () => (await driver.findElements(By.css("#list .item"))).length > 0, 15000);
  return { form, popup };
}

const rows = () => driver.executeScript(`return [...document.querySelectorAll("#list .item")].map((row) => ({
  name: row.querySelector(".name").firstChild.textContent, ticked: row.querySelector("input").checked,
  off: row.querySelector("input").disabled, text: row.querySelector(".value, .note").textContent }));`);
const row = (list, name) => list.find((r) => r.name === name);

async function fill() {
  await driver.findElement(By.id("fill")).click();
  await driver.wait(until.elementTextContains(driver.findElement(By.id("status")), "Filled"), 15000);
  return driver.findElement(By.id("status")).getText();
}

test("the options page shows the imported profile, and none of it is in the extension's files", async () => {
  await driver.get(`${PAGE}/options/options.html`);
  const shown = await driver.findElement(By.id("profile")).getText();
  assert.match(shown, /Jane Doe/);
  assert.match(shown, /Doe_Jane-CV_En\.pdf, Doe_Jane-CV_Fr\.pdf/);
  assert.match(shown, /3 given, 1 question rule/);
});

test("a French form: the French CV, the masculine position, the owner's answers, and nothing it must not touch", async () => {
  const { form } = await popupOn("form_fr.html");
  assert.equal(await driver.findElement(By.id("lang-fr")).getAttribute("aria-pressed"), "true");
  assert.equal(await driver.findElement(By.id("position")).getAttribute("value"), "Géomaticien SIG");  // not "Géomaticien(ne) SIG (H/F)"
  assert.equal(await driver.findElement(By.id("company")).getAttribute("value"), "Ville de Testville");
  const list = await rows();
  assert.equal(row(list, "CV (file)").text, "Doe_Jane-CV_Fr.pdf");
  assert.match(row(list, "Cover letter (text)").text, /^Madame, Monsieur,/);
  assert.ok(row(list, "Cover letter (file)").off && /per job/.test(row(list, "Cover letter (file)").text));
  assert.ok(row(list, "Salary expectation").off);  // not answered in answers.toml: never guessed
  assert.match(await driver.findElement(By.css("#list .left")).getText(), /Comment avez-vous connu cette offre/);
  assert.match(await fill(), /^Filled 11\b/);
  await driver.switchTo().window(form);
  const got = await driver.executeScript(`const v = (id) => document.getElementById(id).value; const f = (id) => [...document.getElementById(id).files].map((x) => x.name + ":" + x.size + ":" + x.type);
    return { civility: document.getElementById("a").selectedOptions[0].textContent, first: v("b"), last: v("c"),
      email: document.querySelector("[name=x1]").value, phone: document.querySelector("[name=x2]").value,
      country: v("d"), city: v("e"), born: v("f1"), cv: f("g"), letterFile: f("h"), letter: v("i"),
      licence: (document.querySelector("[name=permis]:checked") || {}).value, salary: v("j"), source: v("k"),
      consent: document.querySelector("[name=rgpd]").checked, password: v("pw"), submitted: window.submitted === true };`);
  assert.deepEqual({ ...got, letter: undefined }, { civility: "Monsieur", first: "Jane", last: "Doe", email: "jane@example.org",
    phone: "+442079460000", country: "Royaume-Uni", city: "Leeds", born: "09/03/1996", cv: [`Doe_Jane-CV_Fr.pdf:${Buffer.from(profile().files.cv_fr.base64, "base64").length}:application/pdf`],
    letterFile: [], letter: undefined, licence: "o", salary: "", source: "", consent: false, password: "", submitted: false });
  assert.equal(got.letter, "Madame, Monsieur,\n\nJe vous sollicite afin de rejoindre vos équipes en qualité de Géomaticien SIG.\n\nCordialement,\n\nJane Doe");
});

test("an English form: system field names, a split phone, a hidden upload, a React-style input, a list that opens as one types, a closed shadow tree, a frame of another origin", async () => {
  const { form } = await popupOn("form_en.html");
  assert.equal(await driver.findElement(By.id("lang-en")).getAttribute("aria-pressed"), "true");
  assert.equal(await driver.findElement(By.id("position")).getAttribute("value"), "GIS Analyst");
  assert.equal(await driver.findElement(By.id("company")).getAttribute("value"), "Acme Mapping");
  const list = await rows();
  assert.equal(row(list, "Current job title").ticked, false);  // the form already holds something there: offered, not ticked
  assert.ok(row(list, "Work authorisation").off);              // yes/no about one country: the owner's to answer
  assert.equal(list.filter((r) => r.name === "Country").length, 1);     // the list's hidden twin input is not a second field
  assert.equal(list.filter((r) => r.name === "First name").length, 1);  // "Preferred First Name" is not the first name
  assert.ok(!row(list, "Available from"));                               // "Start date year" is a diploma's, not the job's
  assert.match(await fill(), /^Filled 12\b/);
  await driver.switchTo().window(form);
  const got = await driver.executeScript(`const v = (id) => document.getElementById(id).value;
    return { country: window.countryChosen, preferred: v("pref"), first: v("first_name"), last: v("last_name"), email: v("email"), code: document.getElementById("cc").selectedOptions[0].textContent,
      phone: v("phone"), cv: [...document.getElementById("resume").files].map((x) => x.name), linkedin: v("li"), website: v("ws"),
      title: v("ct"), authorised: v("auth"), city: v("react_city"), react: window.reactState, confirm: window.shadowInput.value,
      submitted: window.submitted === true };`);
  assert.deepEqual(got, { country: "United Kingdom", preferred: "", first: "Jane", last: "Doe", email: "jane@example.org",
    code: "United Kingdom (+44)", phone: "2079460000",
    cv: ["Doe_Jane-CV_En.pdf"], linkedin: "https://linkedin.com/in/janedoe", website: "https://jane.example", title: "Already typed",
    authorised: "", city: "Leeds", react: "Leeds", confirm: "jane@example.org", submitted: false });
  await driver.switchTo().frame(driver.findElement(By.id("letter")));
  assert.equal(await driver.findElement(By.id("cl")).getAttribute("value"),
    "Dear Sir or Madam,\n\nI am writing to apply to join your teams as a GIS Analyst.\n\nYours faithfully,\n\nJane Doe");
});
