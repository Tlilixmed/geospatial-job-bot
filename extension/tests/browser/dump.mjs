// The controls of a real page as the extension describes them (name, id, label...), for writing rules. Reads only.
//   node tests/browser/dump.mjs <url> [seconds to wait] [words of a button to press first]
import { readFileSync } from "node:fs";
import { Builder } from "selenium-webdriver";
import firefox from "selenium-webdriver/firefox.js";

const source = ["rules.js", "position.js", "values.js", "dom.js"].map((f) => readFileSync(new URL(`../../src/${f}`, import.meta.url), "utf8")).join("\n");
const driver = await new Builder().forBrowser("firefox").setFirefoxOptions(new firefox.Options().addArguments("-headless")).build();
try {
  await driver.manage().setTimeouts({ pageLoad: 45000 });
  await driver.get(process.argv[2]).catch(() => {});
  await new Promise((resolve) => setTimeout(resolve, Number(process.argv[3] || 6) * 1000));
  if (process.argv[4]) {  // a button to press first, by its words ("POSTULER"): opens the form, submits nothing
    await driver.executeScript(`const b = [...document.querySelectorAll("button, a")].find((x) => (x.textContent || "").trim().toLowerCase().includes(arguments[0].toLowerCase())); if (b) b.click();`, process.argv[4]);
    await new Promise((resolve) => setTimeout(resolve, 5000));
  }
  const out = await driver.executeScript(`${source}
    const frames = [...document.querySelectorAll("iframe")].map((f) => f.src || "(no src)");
    const buttons = [...document.querySelectorAll("button, a[role=button], [class*=btn]")].map((b) => (b.textContent || "").replace(/\s+/g, " ").trim()).filter((t) => t && t.length < 40).slice(0, 25);
    return { title: document.title, frames, buttons, inputs: document.querySelectorAll("input, select, textarea").length,
      units: GJB.units(document).map((u) => ({ kind: u.kind, ...u.d, options: (u.d.options || []).slice(0, 6), key: (GJB.classify(u.d, []) || {}).key || null })) };`);
  console.log(out.title, "| inputs in the light DOM:", out.inputs, "| frames:", out.frames);
  console.log("buttons:", out.buttons.join(" | "));
  for (const u of out.units) console.log(`${String(u.key).padEnd(18)} ${u.kind.padEnd(8)} name=${u.name} id=${u.id} hook=${u.automationId} auto=${u.autocomplete} ph=${u.placeholder} label="${u.label.slice(0, 70)}"${u.options.length ? " options=" + JSON.stringify(u.options) : ""}`);
} finally {
  await driver.quit();
}
