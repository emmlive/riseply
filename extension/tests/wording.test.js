// Run: node extension/tests/wording.test.js  (needs playwright and a chromium)
// The same question worded differently by different employers is still recognised.
const path = require("path"), assert = require("assert");
const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright");
const want = { sp2: "no", au2: "yes", auth: "yes", spons: "no", age: "yes", cit: "yes", drug: "yes", move: "no", former: "no", trav: "yes"};
(async () => {
  const b = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
  const p = await b.newPage();
  await p.goto("file://" + path.join(__dirname, "fixture_wording.html"));
  await p.addScriptTag({ path: path.join(__dirname, "..", "profilefill.js") });
  await p.evaluate(() => window.RisePlyFill.run({ answers: { work_authorized_us: "yes", needs_sponsorship: "no", over_18: "yes", us_citizen: "yes",
    drug_test_ok: "yes", willing_to_relocate: "no", previously_employed: "no", willing_to_travel: "yes" } }));
  for (const [k, v] of Object.entries(want)) {
    const on = await p.$eval("#" + k + "-" + v, (e) => e.checked);
    assert.ok(on, k + " should be " + v);
  }
  console.log("ok", Object.keys(want).length, "worded differently");
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
