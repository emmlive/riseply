// Run: node extension/tests/applypage.test.js
// The application step of a careers site (no posting text) still counts as a job page,
// and an ordinary page that happens to have /apply in no useful way does not.
const fs = require("fs"), path = require("path"), assert = require("assert");
const { chromium } = require("playwright");
const src = fs.readFileSync(path.join(__dirname, "..", "jobdetect.js"), "utf8");

async function verdict(url, body) {
  const b = await chromium.launch(); const p = await b.newPage();
  await p.route("**/*", (r) => r.fulfill({ contentType: "text/html", body: `<html><body>${body}</body></html>` }));
  await p.goto(url); await p.addScriptTag({ content: src });
  const v = await p.evaluate(() => window.RisePlyDetect.inspect()); await b.close(); return v;
}
(async () => {
  const united = await verdict("https://careers.united.com/us/en/apply?jobSeqNo=UAIUADUSWHQ00027066EXTERNALENUSTALEO&step=1",
    "<h2>UNITED EMPLOYMENT APPLICATION</h2><p>We're excited that you're exploring career opportunities.</p><label>Email*</label><input><button>Continue</button>");
  assert.equal(united.job, true, united.why);
  const blog = await verdict("https://example.com/blog/how-to-apply-sunscreen", "<p>Rub it in.</p>");
  assert.equal(blog.job, false, blog.why);
  const applyNoWords = await verdict("https://example.com/apply", "<p>Welcome to our club.</p>");
  assert.equal(applyNoWords.job, false, applyNoWords.why);
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
