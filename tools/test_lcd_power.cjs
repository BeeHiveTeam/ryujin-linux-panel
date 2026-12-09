const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const {chromium} = require("playwright-core");

test("Only explicit clicks switch LCD power and restore the stock animation", async t => {
  const browser = await chromium.launch({channel: "chrome", headless: true});
  t.after(() => browser.close());
  const page = await browser.newPage();
  const origin = "http://ryujin-panel.test:28765";
  const requests = [], faults = [];
  let profile = "default", unavailable = false, failScene = false;
  const reading = () => ({profile, can_off: profile !== "unknown", can_on: profile !== "unknown", firmware: "AURJ1-S750-0104",
    checked_at: Date.now() / 1000, physical_power: null});
  page.on("pageerror", e => faults.push(e.message));
  await page.route("**/*", async route => {
    const url = new URL(route.request().url()), method = route.request().method();
    assert.equal(url.origin, origin);
    if (url.pathname === "/" || url.pathname === "/panel.css") {
      const html = url.pathname === "/";
      return route.fulfill({contentType: html ? "text/html; charset=utf-8" : "text/css",
        body: readFileSync(path.join(__dirname, "..", html ? "index.html" : "panel.css"))});
    }
    if (url.pathname === "/api/status") return route.fulfill({json: {samples: [], lcd: {}, aura: {}}});
    if (url.pathname === "/api/lcd/power") {
      requests.push(method);
      return unavailable ? route.fulfill({status: 503, json: {error: "Нет ответа от службы."}})
        : route.fulfill({json: reading()});
    }
    if (url.pathname === "/api/lcd") {
      assert.equal(method, "POST");
      const body = route.request().postDataJSON();
      assert.deepEqual(Object.keys(body), ["mode"]);
      assert.ok(["off", "on"].includes(body.mode));
      requests.push(body.mode);
      profile = body.mode === "off" ? "observed_off" : "default";
      if (failScene && body.mode === "on") return route.fulfill({status: 503,
        json: {...reading(), can_on: false, can_off: false, outcome: "animation_unconfirmed"}});
      return route.fulfill({json: {...reading(), outcome: body.mode === "off" ? "off_profile_read" : "stock_animation_selected"}});
    }
    assert.equal(method, "GET");
    return route.fulfill({status: 404});
  });
  const waitStatus = text => page.waitForFunction(
    value => document.getElementById("lcd-status").textContent.includes(value), text);
  const off = page.locator("#lcd-off"), on = page.locator("#lcd-on"), refreshButton = page.locator("#lcd-refresh");
  await page.goto(origin + "/#overview");
  assert.deepEqual(requests, []);
  await page.getByRole("link", {name: "Экран LCD"}).click();
  await waitStatus("Исходный профиль");
  assert.equal(await off.isEnabled(), true);
  assert.deepEqual(requests, ["GET"]);
  await off.click();
  await waitStatus("после выключения LCD");
  assert.equal(await off.isDisabled(), true);
  assert.match(await page.locator("#lcd-read-time").innerText(), /AURJ1-S750-0104/);
  await page.reload();
  await waitStatus("после выключения LCD");
  assert.equal(await off.isDisabled(), true);
  assert.equal(await on.isEnabled(), true);
  assert.equal(await on.innerText(), "Включить LCD");
  assert.deepEqual(requests.filter(value => value !== "GET"), ["off"]);
  await refreshButton.click();
  await page.waitForFunction(() => !document.getElementById("lcd-on").disabled);
  assert.deepEqual(requests.filter(value => value !== "GET"), ["off"]);

  failScene = true;
  await on.click();
  await waitStatus("Исходный профиль");
  assert.match(await page.locator("#lcd-power-feedback").innerText(), /не подтвердил/);
  assert.equal(await on.isDisabled(), true);
  failScene = false;
  await refreshButton.click();
  await page.waitForFunction(() => !document.getElementById("lcd-on").disabled);
  assert.equal(await on.innerText(), "Вернуть стандартную заставку");
  await on.click();
  await page.waitForFunction(() => document.getElementById("lcd-power-feedback").textContent.includes("подтвердил команды"));
  assert.equal(await off.isEnabled(), true);
  await page.reload();
  await waitStatus("Исходный профиль");
  assert.deepEqual(requests.filter(value => value !== "GET"), ["off", "on", "on"]);
  unavailable = true;
  await refreshButton.click();
  await waitStatus("Состояние не подтверждено");
  assert.equal(await off.isDisabled(), true);
  assert.equal(await on.isDisabled(), true);
  assert.equal(await page.locator("#lcd-read-time").innerText(), "");
  unavailable = false;
  profile = "unknown";
  await refreshButton.click();
  await waitStatus("неизвестный профиль");
  assert.equal(await off.isDisabled(), true);
  assert.equal(await on.isDisabled(), true);
  assert.deepEqual(requests.filter(value => value !== "GET"), ["off", "on", "on"]);
  assert.deepEqual(faults, []);
});
