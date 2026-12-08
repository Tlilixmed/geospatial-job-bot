// Fill a real page in the foreground with the made-up profile of the tests, through the same scripts the extension
// injects, and read back what the form kept. Submits nothing. For checking how a site's widgets take a value.
//   node tests/browser/fillpage.mjs <url> [seconds to wait for the page]
import { readFileSync } from "node:fs";
import { Builder } from "selenium-webdriver";
import firefox from "selenium-webdriver/firefox.js";
import { profile } from "../load.mjs";

const source = ["rules.js", "position.js", "values.js", "dom.js", "content.js"].map((f) => readFileSync(new URL(`../../src/${f}`, import.meta.url), "utf8")).join("\n");
const driver = await new Builder().forBrowser("firefox").setFirefoxOptions(new firefox.Options().addArguments("-headless", "--width=1300", "--height=1000")).build();
try {
  await driver.manage().setTimeouts({ pageLoad: 45000, script: 90000 });
  await driver.get(process.argv[2]).catch(() => {});
  await new Promise((resolve) => setTimeout(resolve, Number(process.argv[3] || 6) * 1000));
  const out = await driver.executeAsyncScript(`const done = arguments[arguments.length - 1];
    ${source}
    GJB.profile = ${JSON.stringify(profile({ personal: { city: "Leeds" } }))};
    (async () => {
      const first = await GJB.scan({});
      const ctx = { lang: first.language, position: (first.job || {}).title || "GIS Analyst", company: (first.job || {}).company || "" };
      const seen = await GJB.scan(ctx);
      const filled = await GJB.fill({ ctx, uids: seen.items.filter((i) => i.ticked).map((i) => i.uid) });
      await new Promise((resolve) => setTimeout(resolve, 1500));
      const names = new Map(seen.items.map((i) => [i.uid, i.name + (i.label ? " · " + i.label.slice(0, 40) : "")]));
      const after = await GJB.scan(ctx);
      done({ filled: filled.filled.map((u) => names.get(u)), failed: filled.failed.map((f) => names.get(f.uid) + ": " + f.problem),
        kept: after.items.map((i) => i.name + " = " + (i.current || "(empty)")) });
    })().catch((error) => done({ error: String(error && error.stack ? error.stack : error) }));`);
  console.log(JSON.stringify(out, null, 1));
} finally {
  await driver.quit();
}
