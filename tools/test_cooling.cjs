const {test} = require("node:test");
const assert = require("node:assert/strict");
const {chromium} = require("playwright-core");
const {uiAsset} = require("./ui_fixture.cjs");
const origin = "http://cooling.test:18765";

async function fixture(t) {
  const browser = await chromium.launch({channel: "chrome", headless: true});
  t.after(() => browser.close());
  const page = await browser.newPage({locale:"ru-RU"});
  const state = {writes:[], errors:[], limits:{}, age:0};
  page.on("pageerror", e => state.errors.push(e.message));
  page.on("console", msg => { if (msg.text().includes("Panel rendering failed")) state.errors.push(msg.text()); });
  await page.route("**/*", route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (request.method() !== "GET") {
      state.writes.push({path:url.pathname, body:request.postDataJSON()});
      return route.fulfill({json:{result:"confirmed"}});
    }
    const asset = uiAsset(url.pathname);
    if (asset) return route.fulfill(asset);
    if (url.pathname === "/api/lcd/power") return route.fulfill({status:503,json:{}});
    if (url.pathname !== "/api/status") return route.fulfill({status:404});
    const server_time = 1796500000;
    const samples = Array.from({length:61}, (_,i) => ({
      time:server_time - (60-i)*5 - state.age, cpu:43, liquid:28.2, pump:2730, internal:1890,
      fan1:1170, fan2:1200, fan3:1170, fan4:0,
      pump_pwm_pct:100, internal_pwm_pct:30, radiator_pwm_pct:i>36 ? 63 : 58
    }));
    return route.fulfill({json:{samples,server_time,pwm_percent:{pump:100,internal:30,radiator:63},
      pwm_limits:state.limits, lcd:{}, aura:{}}});
  });
  return {page,state};
}

test("Cooling drafts are local, survive reload and never apply on reconnect", async t => {
  const {page,state} = await fixture(t);
  await page.goto(origin + "/#cooling");
  await page.waitForFunction(() => get("cool-copy").disabled === false);
  assert.match(await page.locator("#cool-now-pump").innerText(), /100 %/);
  assert.match(await page.locator("#cool-rpm-radiator").innerText(), /1170 .*1200 .*1170 .*0 /);
  for (const width of [320,390,576,600,768,960,1024,1130,1366]) {
    await page.setViewportSize({width,height:900});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
      [...document.querySelectorAll(".nav a, .cool-card")].every(e => e.scrollWidth <= e.clientWidth+1)), String(width));
  }
  if (process.env.COOLING_SCREENSHOT) await page.screenshot({path:process.env.COOLING_SCREENSHOT,fullPage:true});
  await page.locator("#cool-internal-number").fill("0");
  assert.ok(await page.locator("#cool-save").isDisabled());
  await page.locator("#cool-internal-number").fill("42");
  await page.locator("#cool-save").click();
  await page.reload();
  await page.waitForFunction(() => !get("cool-copy").disabled);
  assert.equal(await page.locator("#cool-internal-range").inputValue(), "42");
  assert.equal(await page.locator("#cool-cards button:disabled").count(), 3);
  state.age = -65;
  await page.evaluate(() => refresh());
  assert.equal(await page.locator("#lcd-pump").innerText(), "—");
  assert.equal(await page.locator("#cool-now-internal").innerText(), "— PWM");
  state.age = 0;
  await page.evaluate(() => refresh());
  await page.locator("#cool-copy").click();
  assert.equal(await page.locator("#cool-internal-number").inputValue(), "30");
  assert.deepEqual(state.writes, []);
  assert.deepEqual(state.errors, []);
});

test("Simulated manual PWM requires consent, a fresh sample and an enabled channel", async t => {
  const {page,state} = await fixture(t);
  state.limits = {internal:30};
  await page.goto(origin + "/?lang=en#cooling");
  await page.waitForFunction(() => !get("cool-copy").disabled);
  const button = page.locator("#cool-apply-internal");
  assert.equal(await page.locator("#cool-mode").innerText(), "Manual mode");
  await page.locator("#cool-internal-number").fill("29");
  assert.ok(await button.isDisabled());
  await page.locator("#cool-internal-number").fill("41");
  assert.ok(await page.locator("#cool-apply-pump").isDisabled());
  page.once("dialog", d => d.dismiss());
  await button.click();
  assert.deepEqual(state.writes, []);
  page.once("dialog", d => d.accept());
  await button.click();
  await page.waitForFunction(() => get("cool-feedback").textContent.includes("Verified PWM"));
  assert.deepEqual(state.writes, [{path:"/api/cooling",body:{channel:"internal",expected:30,
    target:41,confirm:true,sample:1796500000}}]);
  assert.deepEqual(state.errors, []);
});

test("A malformed workload, failed import and slideshow replay do not lose previous data", async t => {
  const {page,state} = await fixture(t);
  await page.goto(origin + "/#lcd");
  await page.waitForFunction(() => !restoringLibrary);
  await page.evaluate(() => drawWorkload({workload:{start:42}}));
  assert.match(await page.locator("#workload-summary").textContent(), /нет записи нагрузки/);
  await page.locator("#animation").selectOption("media");
  await page.locator("#media-files").setInputFiles(["ui-fixtures/preview-test.png","ui-fixtures/preview-test.gif"]);
  await page.waitForFunction(() => !importing && slides.length === 2);
  await page.evaluate(async () => {
    await saveQueue;
    get("media-loop").checked = false;
    slides.forEach(s => s.seconds = 0.05);
    get("media-play").click();
  });
  await page.waitForFunction(() => slideshowEnded);
  assert.equal(await page.evaluate(() => {
    get("media-play").click(); stopSlideshow(); return currentSlide;
  }), 0);
  await page.evaluate(() => { slides = []; });
  await page.locator("#media-files").setInputFiles({name:"invalid.txt",mimeType:"text/plain",buffer:Buffer.from("x")});
  await page.evaluate(async () => {await mediaTask; await saveQueue;});
  await page.reload();
  await page.waitForFunction(() => !restoringLibrary);
  assert.equal(await page.evaluate(() => slides.length), 2);
  assert.deepEqual(state.writes, []);
  assert.deepEqual(state.errors, []);
});
