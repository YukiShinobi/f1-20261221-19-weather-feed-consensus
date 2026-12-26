const assert = require("node:assert/strict");
const fs = require("node:fs");
const {pathToFileURL} = require("node:url");
const {chromium} = require("playwright");

async function main() {
  const browser = await chromium.launch({executablePath:process.env.CHROME_PATH});
  try {
    for (const width of [360, 1120]) {
      const page = await browser.newPage({viewport:{width,height:850},offline:true});
      page.setDefaultTimeout(5000);
      const errors = [];
      page.on("pageerror", e => errors.push(e.message));
      const open = name => page.goto(pathToFileURL("local-data/"+name+".html").href);
      const read = id => page.textContent("#"+id);
      await open("review");
      assert.deepEqual(errors, []);
      assert.equal(await read("delta"), "+22.450 s");
      assert.equal(await read("stops"), "8");
      assert.match(await read("focus"), /Lap 6 · dry now/);
      const bands = page.locator("#bands button");
      await bands.nth(1).click();
      assert.equal(await read("stops"), "6");
      assert.equal(await read("delta"), "0.000 s");
      assert.match(await read("support"), /pending · 7 s/);
      await bands.nth(2).click();
      assert.equal(await read("stops"), "8");
      assert.match(await read("gauges"), /14:08:44/);
      await bands.nth(3).click();
      assert.equal(await read("stops"), "6");
      await page.selectOption("#outage", "1");
      assert.match(await read("focus"), /split now/);
      assert.equal(await read("stops"), "8");
      const download = page.waitForEvent("download");
      await page.click("#export");
      const file = await download;
      const config = JSON.parse(fs.readFileSync(await file.path(),"utf8"));
      assert.deepEqual(config.pit_windows, [[8,10]]);
      assert.deepEqual(config.wet, [[6,12]]);
      await page.locator("#laps button").nth(6).click();
      assert.match(await read("focus"), /Lap 7 · wet now/);
      await page.click("summary");
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
      await open("weather");
      assert.match(await read("effect"), /Weather only/);
      assert.equal(await page.isVisible("#export"),false);
      await open("blocked");
      assert.match(await read("effect"), /Unresolved/);
      assert.equal(await page.isVisible("#export"),false);
      assert.deepEqual(errors, []);
      await page.close();
      console.log(width, "offline replay, outage, download and blocked states passed");
    }
  } finally {
    await browser.close();
  }
}
main().catch(error=>{console.error(error);process.exitCode=1});
