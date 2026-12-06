// Browser regression for the archive inspector. Every request is fulfilled by a fixture.
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { chromium } = require("playwright-core");

const root = path.resolve(__dirname, "..");
const origin = "http://127.0.0.1:18765";
const peak = 1796514779, secondPeak = peak - 3600;
const row = (offset, cpu, pwm) => ({
  time: peak + offset, cpu, liquid: offset === -35 ? null : 32, pump: 2700, internal: 1800,
  fan1: 1100, fan2: 1150, fan3: 1200, fan4: 0,
  pump_pwm_pct: pwm, internal_pwm_pct: 30, radiator_pwm_pct: 63,
  workload: offset < -5 ? null : {
    start: peak + offset - 5, busy_pct: offset === 0 ? 28.5 : 6, guest_pct: offset === 0 ? 17 : 0,
    processes: [{name:"worker <img>", pid:101, user:"ubuntu", parent:"mina", group:"Docker 0123456789ab",
      cpu_pct:offset === 0 ? 5.25 : 0.006}],
    vms: offset === 0 ? [{name:"lab", engine:"QEMU/KVM", pid:202, user:"vm-user", cpu_pct:18.5}] : [],
    vm_count: offset === 0 ? 1 : 0, denied: 0,
  },
});

for (const width of [390, 1366]) {
  test("Archived samples, " + width + " px", async t => {
    const browser = await chromium.launch({channel: "chrome", headless: true});
    t.after(() => browser.close());
    const page = await browser.newPage({viewport: {width, height: 900}, timezoneId: "Europe/Moscow"});
    const faults = [], methods = new Set();
    page.on("pageerror", e => faults.push(e.message));
    let rows = [row(-35, 44, null), row(-5, 65, 0), row(0, 86, 100), row(5, 75, 96)];
    const other = row(-3600, 79, 80);
    await page.route("**/*", route => {
      const request = route.request(), url = new URL(request.url());
      methods.add(request.method());
      if (url.origin !== origin || request.method() !== "GET") return route.abort();
      if (url.pathname === "/" || url.pathname === "/panel.css") {
        const html = url.pathname === "/";
        return route.fulfill({contentType: html ? "text/html; charset=utf-8" : "text/css",
          body: readFileSync(path.join(root, html ? "index.html" : "panel.css"))});
      }
      if (url.pathname === "/api/status") return route.fulfill({json: {samples: rows, lcd: {}, aura: {}}});
      if (url.pathname === "/api/history/24h") {
        const peaks = [row(0, 86, 100), other];
        return route.fulfill({json: {start: peak - 86300, end: peak + 100, peaks, spikes: peaks,
          workload_peaks: [peaks[0]], buckets: []}});
      }
      if (url.pathname === "/api/history/peak") {
        const time = Number(url.searchParams.get("time"));
        return route.fulfill({json: {time, start: time - 50, end: time + 50,
          samples: time === peak ? rows : [other], complete_after_peak: time !== peak}});
      }
      return route.fulfill({status: 404, body: ""});
    });
    await page.clock.setFixedTime(new Date((peak + 55) * 1000));
    await page.goto(origin + "/#history-day");
    const el = id => page.locator("#" + id);
    const slider = el("peak-sample");
    await el("show-max-peak").click();
    await slider.waitFor();
    assert.match(await el("peak-sample-time").innerText(), /в момент пика/);
    assert.match(await el("workload-summary").innerText(), /02:52:54–02:52:59.*28,5 %.*17 %/);
    assert.match(await el("workload-processes").innerText(), /worker <img>.*5,25 %/s);
    assert.match(await el("workload-processes").innerText(), /родитель mina.*Docker 0123456789ab/);
    assert.equal(await el("workload-processes").locator("img").count(), 0);
    assert.match(await el("workload-vms").innerText(), /lab.*18,5 %.*QEMU\/KVM.*PID 202/s);
    const title = await el("selected-peak-title").innerText();
    await slider.press("ArrowLeft");
    assert.equal(await el("peak-pump-pwm").innerText(), "0 %");
    assert.match(await el("workload-processes").innerText(), /<0,01 %/);
    assert.match(await el("workload-vms").innerText(), /Видимых процессов ВМ нет/);
    assert.match(await slider.getAttribute("aria-valuetext"), /5 с до пика/);
    await slider.press("Home");
    assert.equal(await el("peak-pump-pwm").innerText(), "—");
    assert.match(await el("workload-summary").innerText(), /нет записи нагрузки/);
    assert.equal(await el("workload-lists").isVisible(), false);
    assert.match(await el("peak-sample-temperatures").innerText(), /Жидкость —/);
    assert.equal(await el("peak-radiator-rpm").innerText(), "1100 / 1150 / 1200 / 0");
    for (const id of ["speeds", "pwm-history", "temperatures"]) {
      const chart = el(id), box = await chart.boundingBox();
      // 55% of this irregular time window is peak+5, not 55% of the row count.
      await chart.click({position: {x: 43 + (box.width - 57) * 0.55, y: 40}});
      assert.match(await el("peak-sample-time").innerText(), /5 с после пика/);
      assert.equal(await el("peak-pump-pwm").innerText(), "96 %");
      assert.equal(await el("selected-peak-title").innerText(), title);
      await el("reset-peak-sample").click();
      assert.equal(await el("peak-pump-pwm").innerText(), "100 %");
    }
    await slider.press("ArrowLeft");
    rows = [...rows.slice(1), row(10, 70, 93), row(15, 60, 90)];
    await page.clock.setFixedTime(new Date((peak + 97) * 1000));
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await page.waitForFunction(() => document.getElementById("peak-sample").max === "4");
    assert.equal(await slider.inputValue(), "0");
    assert.match(await el("peak-sample-time").innerText(), /5 с до пика/);
    await el("leave-peak").click();
    await el("peak-mode").selectOption("workload");
    assert.equal(await el("peak-list").locator("button").count(), 1);
    await el("peak-mode").selectOption("spikes");
    await page.locator('#peak-list [data-peak-time="' + secondPeak + '"]').click();
    await el("peak-snapshot").waitFor();
    assert.equal(await slider.isDisabled(), true);
    assert.equal(await el("peak-pump-pwm").innerText(), "80 %");
    assert.match(await el("peak-sample-time").innerText(), /в момент пика/);
    assert.deepEqual([...methods], ["GET"]);
    assert.deepEqual(faults, []);
  });
}
