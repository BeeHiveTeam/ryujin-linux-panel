const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { chromium } = require("playwright-core");

test("Slow telemetry, lost connection, recovery and last known RGB state", {timeout: 55000}, async t => {
  const browser = await chromium.launch({channel: "chrome", headless: true});
  t.after(() => browser.close());
  const page = await browser.newPage();
  const origin = "http://127.0.0.1:28765";
  const root = path.resolve(__dirname, "..");
  const first = Math.floor(Date.now() / 1000), next = first + 5, reset = first + 20;
  const cursors = [], faults = [], writes = [];
  let zonesUnavailable = false;
  page.on("pageerror", e => faults.push(e.message));
  const memory = {name:"Kingston Fury DDR5 DRAM", type:"memory", mode:"Direct", direct:true,
    zones:[{target:"test-slot", name:"Fury Slot 1", leds:12, maximum:12, color:"#000000"}]};
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin || route.request().method() !== "GET") {
      writes.push(route.request().method() + " " + url.pathname);
      return route.abort();
    }
    if (url.pathname === "/" || url.pathname === "/panel.css") {
      const html = url.pathname === "/";
      return route.fulfill({contentType:html ? "text/html; charset=utf-8" : "text/css",
        body:readFileSync(path.join(root, html ? "index.html" : "panel.css"))});
    }
    if (url.pathname === "/api/openrgb") return zonesUnavailable ? route.abort("failed") :
      route.fulfill({json:{devices:[memory]}});
    if (url.pathname !== "/api/status") return route.fulfill({status:404});
    const after = url.searchParams.get("after");
    cursors.push(after);
    const i = cursors.length;
    if (i === 3 || i === 4) return route.abort("failed");
    if (i === 2) await new Promise(resolve => setTimeout(resolve, 4600));
    const time = i === 1 ? first : i === 2 ? next : reset;
    return route.fulfill({json:{after:i === 2 ? first : null, oldest:i < 3 ? first : reset,
      samples:[{time, cpu:43, liquid:27, pump:2730}], pwm_percent:{pump:100}, lcd:{detected:true}, aura:{}}});
  });
  await page.goto(origin + "/#aura");
  const status = page.locator("#status");
  const waitText = text => page.waitForFunction(value => document.getElementById("status").textContent === value, text);
  await waitText("На связи");
  const off = page.getByRole("button", {name:"Повторить выключение · Fury Slot 1"});
  await off.waitFor();
  assert.match(await page.locator(".zone-state").innerText(), /OpenRGB.*выключена.*#000000/);
  assert.equal(await page.locator("#lcd-off").isDisabled(), true);
  zonesUnavailable = true;
  await page.locator("#rgb-refresh").click();
  await page.waitForFunction(() => document.getElementById("rgb-status").textContent.includes("последние данные"));
  assert.equal(await off.isDisabled(), true);
  zonesUnavailable = false;
  await page.locator("#rgb-refresh").click();
  await page.waitForFunction(() => !document.getElementById("rgb-actions").disabled);
  assert.equal(await off.isEnabled(), true);
  await page.waitForFunction(stamp => samples.at(-1)?.time === stamp, next);
  assert.deepEqual(await page.evaluate(() => samples.map(row => row.time)), [first, next]);
  assert.equal(await status.getAttribute("data-state"), "online");
  await waitText("Повторяю запрос…");
  await waitText("Нет связи");
  await waitText("На связи");
  assert.deepEqual(await page.evaluate(() => samples.map(row => row.time)), [reset]);
  assert.deepEqual(cursors.slice(0, 5), [null, String(first), String(next), String(next), String(next)]);
  assert.deepEqual(writes, []);
  assert.deepEqual(faults, []);
});
