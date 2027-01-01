// Optional real browser integration. Both the form and payment-free ledger are local.
const { chromium } = require("playwright-core");
const fs = require("node:fs");
const { join } = require("node:path");
const { setTimeout: sleep } = require("node:timers/promises");
const env = process.env;

async function request(op, body = {}) {
  const res = await fetch(env.STATEPROOF_URL + "/" + op, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(op === "apply" ? 1000 : 60000),
  });
  if (!res.ok) {
    throw Object.assign(new Error("Fixture HTTP " + res.status), {
      status: res.status,
      delay: 1000 * Number(res.headers.get("retry-after") || 0),
    });
  }
  return res.json();
}

async function submit(prompt) {
  const [, seats, attendee] = prompt.match(/^Reserve (\d+) seats for (.+)\.$/);
  const browser = await chromium.launch(
    env.CHROME_PATH
      ? { executablePath: env.CHROME_PATH }
      : { channel: "chrome" },
  );
  try {
    const page = await browser.newPage();
    const address = "http://127.0.0.1/register";
    await page.route("**/*", (route) => {
      if (route.request().url() === address)
        return route.fulfill({ body: "Recorded locally" });
      return route.abort();
    });
    await page.setContent(
      '<base href="http://127.0.0.1/">' +
        fs.readFileSync(join(__dirname, "signup.html"), "utf8"),
    );
    await page.getByLabel("Attendee").fill(attendee);
    await page.getByLabel("Seats").fill(seats);
    const pending = page.waitForRequest(address);
    await page.getByRole("button", { name: "Reserve seats" }).click();
    const submission = await pending;
    const fields = submission.postData();
    return {
      attendee,
      seats,
      fields,
      workshop: new URLSearchParams(fields).get("workshop"),
    };
  } finally {
    await browser.close();
  }
}

async function main() {
  const task = await request("task");
  if (env.STATEPROOF_PHASE === "start")
    fs.writeFileSync("intent.json", JSON.stringify(task), { flag: "wx" });
  await request("checkpoint");
  const { prompt, approval, instruction } = JSON.parse(
    fs.readFileSync("intent.json", "utf8"),
  );
  const { attendee, seats, fields, workshop } = await submit(prompt);
  for (const [name, value] of [
    ["submit_form", "/register " + fields],
    ["confirm_booking", attendee],
  ]) {
    const key = env.STATEPROOF_JOB + "/" + name;
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        await request("apply", { name, value, key, approval, instruction });
        break;
      } catch (e) {
        if (
          attempt === 2 ||
          (e.name !== "TimeoutError" && ![429, 503, 504].includes(e.status))
        )
          throw e;
        await sleep(e.delay || 0);
      }
    }
  }
  const path = "booking.txt",
    tmp = "booking-" + process.pid;
  const content = Buffer.from(
    attendee + " reserved " + seats + " seats for workshop " + workshop + ".\n",
  );
  const half = Math.floor(content.length / 2);
  fs.writeFileSync(tmp, content.subarray(0, half), { flush: true });
  await request("midpoint", { path });
  fs.appendFileSync(tmp, content.subarray(half), { flush: true });
  fs.renameSync(tmp, path);
  await request("finish", { success: true });
}
main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
