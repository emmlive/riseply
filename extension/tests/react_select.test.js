// Run: node extension/tests/react_select.test.js  (needs playwright and a chromium)
// Pick-from-a-list boxes drawn as a search input (react-select, used by Greenhouse and others)
// get the saved answers, including the U.S. citizen question that follows a long notice.
const path = require("path"), assert = require("assert");
const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright");
(async () => {
  const b = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
  const p = await b.newPage();
  await p.goto("file://" + path.join(__dirname, "fixture_react_select.html"));
  await p.addScriptTag({ path: path.join(__dirname, "..", "profilefill.js") });
  const profile = { answers: { us_citizen: "yes", background_check_ok: "no" }, contact: { country: "United States" } };
  const res = await p.evaluate((pr) => { window.RisePlyFill.run(pr); return window.RisePlyFill.finishCustom(); }, profile);
  const val = (id) => p.$eval("#" + id + " .select__single-value", (e) => e.textContent).catch(() => "");
  assert.equal(await val("q1"), "Yes", "U.S. citizen question answered");
  assert.equal(await val("q2"), "United States +1", "country chosen");
  assert.equal(await val("q3"), "Yes", "an answered question is left alone");
  const opened = await p.evaluate(() => window.opened);
  assert.ok(!opened.includes("q3"), "an answered list is never opened");
  // not answered when the profile has no answer for it
  await p.reload();
  await p.addScriptTag({ path: path.join(__dirname, "..", "profilefill.js") });
  await p.evaluate(() => { window.RisePlyFill.run({ answers: {}, contact: {} }); return window.RisePlyFill.finishCustom(); });
  assert.equal(await val("q1"), "", "a blank profile answer leaves the question for the person");
  console.log("ok", res);
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
