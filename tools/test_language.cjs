const assert = require("node:assert/strict");
const path = require("node:path");
const test = require("node:test");
const {chromium} = require("playwright-core");
const {uiAsset} = require("./ui_fixture.cjs");

const origin = "http://ryujin-language.test:28765";

test("English and Russian apply to the live UI, with local choices and media preserved", async t => {
  const browser = await chromium.launch({channel: "chrome", headless: true});
  t.after(() => browser.close());
  const page = await browser.newPage({locale: "en-GB", viewport: {width: 390, height: 844}});
  const faults = [], unexpected = [];
  let lcdUnavailable = false;
  page.on("pageerror", error => faults.push(error.message));
  await page.route("**/*", route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== origin || request.method() !== "GET") {
      unexpected.push(request.method() + " " + url.pathname);
      return route.abort();
    }
    const asset = uiAsset(url.pathname);
    if (asset) return route.fulfill(asset);
    if (url.pathname === "/api/status") return route.fulfill({json: {
      samples: [{time: Date.now() / 1000, cpu: 41.5, liquid: 27.1, pump: 2700}], lcd: {}, aura: {},
    }});
    if (url.pathname === "/api/hardware") return route.fulfill({json: {
      board: {name: "Помпа"}, memory: [], coolers: [],
    }});
    if (url.pathname === "/api/lcd/power") return lcdUnavailable
      ? route.fulfill({status: 503, json: {error: "Нет ответа от локальной службы LCD. Обновите состояние."}})
      : route.fulfill({json: {profile: "observed_off", can_off: true, can_on: true,
        checked_at: Date.now() / 1000, firmware: "AURJ1-S750-0104"}});
    return route.fulfill({status: 404});
  });
  await page.goto(origin);
  const lang = page.locator("#panel-language");
  assert.equal(await page.locator("html").getAttribute("lang"), "en");
  assert.equal(await lang.getAttribute("aria-label"), "Interface language");
  await page.getByRole("heading", {name: "System monitor"}).waitFor();
  await page.waitForFunction(() => document.getElementById("status").textContent === "Connected");
  assert.equal(await page.evaluate(() => cpuShare(0.006)), "<0.01 %");
  for (const width of [320, 390, 1366]) {
    await page.setViewportSize({width, height: 850});
    const boxes = await page.evaluate(() => {
      const badge = document.getElementById("status").getBoundingClientRect();
      const picker = document.getElementById("panel-language").getBoundingClientRect();
      return {right: picker.right, badgeRight: badge.right, left: picker.left, width: innerWidth};
    });
    assert.ok(boxes.right <= boxes.width && boxes.badgeRight <= boxes.left, JSON.stringify(boxes));
  }
  await page.getByRole("link", {name: "Hardware", exact: true}).click();
  await page.getByRole("heading", {name: "Помпа", exact: true}).waitFor();
  await page.getByRole("link", {name: "LCD display"}).click();
  const lcdStatus = page.locator("#lcd-status");
  await page.waitForFunction(() => document.getElementById("lcd-status").textContent.includes("turning off the LCD"));
  assert.equal(await page.locator("#lcd-off").isDisabled(), true);
  assert.equal(await page.getByRole("button", {name: "Turn LCD on", exact: true}).isEnabled(), true);
  lcdUnavailable = true;
  await page.locator("#lcd-refresh").click();
  await page.waitForFunction(() => document.getElementById("lcd-status").textContent.includes("local LCD service"));
  assert.match(await lcdStatus.innerText(), /^State unconfirmed\./);
  lcdUnavailable = false;

  await page.locator("#media-files").setInputFiles(path.join(__dirname, "..", "ui-fixtures", "preview-test.png"));
  await page.waitForFunction(() => slides.length === 1 && !importing);
  await page.locator("#animation").selectOption("text");
  await page.locator("#lcd-text").fill("Мой дисплей");
  await lang.selectOption("ru");
  await page.waitForURL("**/?lang=ru#lcd");
  await page.waitForFunction(() => document.documentElement.lang === "ru" && slides.length === 1);
  assert.equal(await page.title(), "Экран LCD · Ryujin Panel");
  assert.equal(await page.locator("#lcd-text").inputValue(), "Мой дисплей");
  assert.match(await page.locator("#media-storage").innerText(), /1 слайд$/);
  assert.equal(await page.evaluate(() => cpuShare(0.006)), "<0,01 %");

  await page.goto(origin + "/#lcd");
  assert.equal(await lang.inputValue(), "ru");
  await lang.selectOption("en");
  await page.waitForURL("**/?lang=en#lcd");
  await page.waitForFunction(() => document.documentElement.lang === "en" && slides.length === 1);
  assert.match(await page.locator("#media-storage").innerText(), /1 slide$/);
  await page.reload();
  assert.equal(await page.title(), "LCD display · Ryujin Panel");
  assert.deepEqual(unexpected, []);
  assert.deepEqual(faults, []);
});

test("Every Russian UI message has an English translation, including accessible labels", async t => {
  const browser = await chromium.launch({channel: "chrome", headless: true});
  t.after(() => browser.close());
  const page = await browser.newPage({locale: "de-DE"});
  await page.route("**/*", route => {
    const asset = uiAsset(new URL(route.request().url()).pathname);
    return asset ? route.fulfill(asset) : route.fulfill({status: 503, json: {}});
  });
  await page.goto(origin);
  assert.equal(await page.locator("html").getAttribute("lang"), "en");
  const untranslated = await page.evaluate(html => {
    const doc = new DOMParser().parseFromString(html, "text/html");
    const messages = new Set([doc.title]);
    for (const script of doc.querySelectorAll("script")) {
      for (const match of script.textContent.matchAll(/\bt\(("(?:\\.|[^"\\])*")\)/g)) {
        messages.add(JSON.parse(match[1]));
      }
    }
    for (const element of doc.body.querySelectorAll("*")) {
      if (element.closest("script, style, [translate=no]")) continue;
      for (const node of element.childNodes) if (node.nodeType === 3) messages.add(node.data);
      for (const attr of ["aria-label", "alt", "placeholder", "title"]) {
        if (element.hasAttribute(attr)) messages.add(element.getAttribute(attr));
      }
    }
    return [...messages].filter(message => /[а-яё]/i.test(panelLanguage.text(message)));
  }, uiAsset("/").body.toString("utf8"));
  assert.deepEqual(untranslated, []);
  // Query links also work when the browser refuses local storage.
  await page.addInitScript(() => {
    Object.defineProperty(window, "localStorage", {get() { throw new DOMException("Storage disabled", "SecurityError"); }});
  });
  await page.goto(origin + "/?lang=ru#lcd");
  await page.getByRole("combobox", {name: "Язык интерфейса"}).selectOption("en");
  await page.waitForURL("**/?lang=en#lcd");
  assert.equal(await page.locator("html").getAttribute("lang"), "en");
});
