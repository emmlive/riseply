// Run: node extension/tests/sidebar_survives.test.js  (loads the real extension in Chromium)
// A page that swaps out its own <html> element while it hydrates must not take the sidebar with it.
const path = require("path"), assert = require("assert"), os = require("os"), fs = require("fs");
const { chromium } = require(process.env.PLAYWRIGHT_PATH || "playwright");
(async () => {
  const ext = path.resolve(__dirname, "..");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "rp-"));
  const ctx = await chromium.launchPersistentContext(dir, { headless: false,
    args: ["--headless=new", "--disable-extensions-except=" + ext, "--load-extension=" + ext, "--no-sandbox"] });
  const p = await ctx.newPage();
  await p.route("**/*", (r) => r.fulfill({ contentType: "text/html",
    body: "<html><head><title>Job</title></head><body><h1>Analyst</h1><form><input name=first_name></form></body></html>" }));
  await p.goto("https://job-boards.greenhouse.io/acme/jobs/1");
  const has = () => p.evaluate(() => !!document.getElementById("riseply-sidebar-host"));
  await p.waitForTimeout(1500);
  assert.equal(await has(), true, "sidebar appears on a Greenhouse board");
  await p.evaluate(() => { const n = document.createElement("html"); n.innerHTML = "<head></head><body><h1>Analyst</h1></body>"; document.replaceChild(n, document.documentElement); });
  await p.waitForTimeout(2500);
  assert.equal(await has(), true, "sidebar comes back after the page replaces <html>");
  await p.evaluate(() => { document.documentElement.innerHTML = "<head></head><body><h1>Again</h1></body>"; });
  await p.waitForTimeout(1000);
  assert.equal(await has(), true, "sidebar comes back after the page wipes its children");
  await ctx.close();
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
