// What the extension recognises on a real page, with the made-up profile of the tests: reads only, never fills, never
// presses anything (GJB_FILL=1 also fills, with that made-up profile, and still submits nothing). For checking a site by hand:
//   node tests/browser/try.mjs https://job-boards.greenhouse.io/acme/jobs/123 [more urls]
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Builder, By } from "selenium-webdriver";
import firefox from "selenium-webdriver/firefox.js";
import { profile } from "../load.mjs";

const EXTENSION = join(fileURLToPath(new URL(".", import.meta.url)), "..", "..");
const ID = JSON.parse(readFileSync(join(EXTENSION, "manifest.json"), "utf8")).browser_specific_settings.gecko.id;
const UUID = "0d5c1f6e-6f0b-4a2e-9d3a-7b1c2e4f5a60";
const PAGE = `moz-extension://${UUID}`;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const work = mkdtempSync(join(tmpdir(), "gjb-try-"));
for (const part of ["manifest.json", "src", "popup", "options", "icons"]) cpSync(join(EXTENSION, part), join(work, "extension", part), { recursive: true });
writeFileSync(join(work, "profile.json"), JSON.stringify(profile({ personal: { city: "Leeds" } })));
const options = new firefox.Options().addArguments("-headless").setPreference("extensions.webextensions.uuids", JSON.stringify({ [ID]: UUID }));
const driver = await new Builder().forBrowser("firefox").setFirefoxOptions(options)
  .setFirefoxService(new firefox.ServiceBuilder().addArguments("--allow-system-access")).build();
try {
  await driver.manage().setTimeouts({ pageLoad: 45000, script: 30000 });
  await driver.installAddon(join(work, "extension"), true);
  await driver.get(`${PAGE}/options/options.html`);
  await driver.findElement(By.id("file")).sendKeys(join(work, "profile.json"));
  await sleep(500);
  const home = await driver.getWindowHandle();
  for (const url of process.argv.slice(2)) {
    console.log(`\n== ${url}`);
    try {
      await driver.switchTo().newWindow("tab");
      const form = await driver.getWindowHandle();
      await driver.get(url).catch((error) => console.log("   (page load:", String(error.message).slice(0, 80), ")"));
      await sleep(6000);  // forms drawn by script
      await driver.switchTo().window(home);
      const tab = await driver.executeAsyncScript(`const done = arguments[arguments.length - 1];
        browser.tabs.query({}).then((tabs) => done(Math.max(...tabs.map((t) => t.id))));`);
      await driver.switchTo().newWindow("tab");
      const popup = await driver.getWindowHandle();
      await driver.get(`${PAGE}/popup/popup.html?tab=${tab}`);
      await sleep(3500);
      const seen = await driver.executeScript(`return { lang: document.querySelector("[aria-pressed=true]") ? document.querySelector("[aria-pressed=true]").id : "",
        position: document.getElementById("position").value, company: document.getElementById("company").value,
        rows: [...document.querySelectorAll("#list .item")].map((row) => (row.querySelector("input").disabled ? "  - " : "  + ") + row.querySelector(".name").textContent + "  =>  " + row.querySelector(".value, .note").textContent.slice(0, 60)),
        left: (document.querySelector("#list .left") || {}).textContent || "", empty: (document.querySelector("#list .empty") || {}).textContent || "" };`);
      console.log(`   ${seen.lang} | position: ${seen.position} | employer: ${seen.company}`);
      console.log(seen.rows.join("\n") || `   ${seen.empty}`);
      if (seen.left) console.log(`   ${seen.left}`);
      if (process.env.GJB_FILL === "1" && seen.rows.length) {  // with the made-up profile only; nothing is ever submitted
        await driver.findElement(By.id("fill")).click();
        await sleep(Number(process.env.GJB_WAIT || 9) * 1000);
        const after = await driver.executeScript(`return { status: document.getElementById("status").textContent,
          kept: [...document.querySelectorAll("#list .item")].map((row) => row.querySelector(".name").firstChild.textContent + ": " + ((row.querySelector(".has") || {}).textContent || "(empty)")) };`);
        console.log(`   -> ${after.status}`);
        for (const line of after.kept) console.log(`   ${line}`);
      }
      await driver.close();
      await driver.switchTo().window(form);
      await driver.close();
      await driver.switchTo().window(home);
    } catch (error) {
      console.log("   failed:", String(error.message).slice(0, 160));
      const handles = await driver.getAllWindowHandles();
      for (const handle of handles) if (handle !== home) { await driver.switchTo().window(handle); await driver.close(); }
      await driver.switchTo().window(home);
    }
  }
} finally {
  await driver.quit();
  rmSync(work, { recursive: true, force: true });
}
