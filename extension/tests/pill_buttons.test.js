// Run: node extension/tests/pill_buttons.test.js  (needs playwright and a chromium)
// Yes / No drawn as pill buttons (no radio inputs) get the saved answers too.
const path = require("path"), assert = require("assert");
const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright");
(async () => {
  const b = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
  const p = await b.newPage();
  await p.goto("file://" + path.join(__dirname, "fixture_pill_buttons.html"));
  await p.addScriptTag({ path: path.join(__dirname, "..", "profilefill.js") });
  const res = await p.evaluate(() => window.RisePlyFill.run({ answers: { over_18: "yes", work_authorized_us: "yes", needs_sponsorship: "no" } }));
  const pressed = (id) => p.$eval("#" + id, (e) => e.getAttribute("aria-pressed"));
  assert.equal(await pressed("a-yes"), "true", "over 18");
  assert.equal(await pressed("b-yes"), "true", "authorized to work");
  assert.equal(await pressed("c-no"), "true", "sponsorship: no");
  assert.equal(await pressed("c-yes"), "false");
  const clicks = await p.evaluate(() => window.clicks);
  assert.ok(!clicks.includes("d-yes") && !clicks.includes("d-no"), "an answered question is left alone");
  assert.ok(!clicks.includes("next") && !clicks.includes("back"), "navigation buttons are never treated as answers");
  const left = await p.evaluate(() => window.RisePlyFill.leftForYou());
  assert.equal(left.length, 0, "nothing is left unanswered: " + JSON.stringify(left));
  console.log("ok", res.filled.join(", "));
  await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
