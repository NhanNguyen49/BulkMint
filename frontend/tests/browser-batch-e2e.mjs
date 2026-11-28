/* Browser workflow driven by backend/scripts/run_mock_browser_e2e.py. */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.BULKMINT_PLAYWRIGHT_MODULE);
const { expect } = require(path.join(process.env.BULKMINT_PLAYWRIGHT_MODULE, "test"));
const fixtures = process.env.BULKMINT_E2E_FIXTURES;
const screenshots = process.env.BULKMINT_E2E_SCREENSHOTS;
fs.mkdirSync(screenshots, { recursive: true });

const browser = await chromium.launch({ headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();
const errors = [];
page.on("pageerror", (error) => errors.push(error.message));
page.on("dialog", (dialog) => dialog.accept());

async function screenshot(name, selector = null) {
  const file = path.join(screenshots, `${name}.png`);
  if (selector) await page.locator(selector).screenshot({ path: file, timeout: 15000 });
  else await page.screenshot({ path: file, fullPage: true });
  console.log(`screenshot ${file}`);
}

async function login(email, password) {
  await page.goto("http://localhost:3000/login");
  await page.waitForLoadState("networkidle");
  await expect(page.getByRole("heading", { name: "Log in to BulkMint" })).toBeVisible();
  await page.waitForFunction(() =>
    Object.keys(document.querySelector("form") ?? {}).some((key) => key.startsWith("__reactProps$")),
  );
  await page.getByRole("textbox", { name: "Email" }).fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in", exact: true }).click();
  try {
    await expect(page.getByText(`Signed in as ${email}`)).toBeVisible({ timeout: 15000 });
  } catch (error) {
    await screenshot("login-failed");
    console.error("login path:", new URL(page.url()).pathname);
    console.error("login alerts:", await page.getByRole("alert").allTextContents());
    throw error;
  }
  await expect(page.getByText(/Backend authenticated:/)).toBeVisible({ timeout: 15000 });
  console.log(`login ${email.split("-").at(-1)} PASS`);
}

async function upload(file, displayName = null) {
  const input = page.locator("#card-upload");
  if (displayName) {
    const buffer = fs.readFileSync(file);
    await input.setInputFiles({ name: displayName, mimeType: file.endsWith(".webp") ? "image/webp" : "image/png", buffer });
  } else await input.setInputFiles(file);
  await expect(page.getByRole("button", { name: "Detect Cards" })).toBeEnabled();
}

async function detect(count, screenshotName) {
  await page.getByRole("button", { name: "Detect Cards" }).click();
  await expect(page.getByText(`${count} candidates detected`, { exact: false })).toBeVisible({ timeout: 30000 });
  const crops = page.locator(`#bulk-scan img[alt^="Detected card crop"]`);
  assert.equal(await crops.count(), count);
  const sizes = await crops.evaluateAll((images) => images.map((image) => [image.naturalWidth, image.naturalHeight]));
  for (const [width, height] of sizes) {
    assert.ok(width >= 100 && height >= 100, `Bad crop ${width}x${height}`);
    assert.ok(width / height > 0.45 && width / height < 0.95, `Bad crop aspect ${width}x${height}`);
  }
  await screenshot(screenshotName, "#bulk-scan");
  console.log(`detect ${count}/${count} PASS`);
}

function progress(count) {
  return page.getByText(new RegExp(`\\d+/${count} completed`));
}

async function assertNoHorizontalOverflow(label) {
  const width = await page.evaluate(() => ({ page: document.documentElement.scrollWidth, viewport: window.innerWidth }));
  assert.ok(width.page <= width.viewport + 2, `${label}: horizontal overflow ${JSON.stringify(width)}`);
}

try {
  await screenshot("01-login");
  await login(process.env.BULKMINT_E2E_OWNER_EMAIL, process.env.BULKMINT_E2E_OWNER_PASSWORD);
  await assertNoHorizontalOverflow("desktop initial");

  const nine = path.join(fixtures, "real-nine-card.png");
  const ten = path.join(fixtures, "tight-ten-card.webp");
  await upload(nine, "Cards (1) カード nine.png");
  await detect(9, "02-nine-detected");
  await page.getByRole("button", { name: "Analyze All Cards (9)" }).click();
  await expect(page.getByRole("heading", { name: "Processing card" })).toBeVisible();
  const dots = page.locator(".crew-progress-rail .crew-progress-dot");
  assert.equal(await dots.count(), 5);
  assert.equal(await page.locator(".crew-progress-rail .crew-state-unavailable").count(), 2);
  await expect(page.locator(".crew-member.crew-state-active").filter({ hasText: "Captain Mint" })).toBeVisible();
  await expect(page.locator(".crew-member.crew-state-active").filter({ hasText: "Ollie" })).toBeVisible();
  await expect(progress(9)).toBeVisible();
  await screenshot("03-nine-processing", ".ai-crew-panel");
  await screenshot("04-nine-progress", "#bulk-scan");

  // Refresh while jobs are queued/running, then reselect the same bytes.
  await page.reload();
  await upload(nine, "renamed after refresh.png");
  await expect(page.getByText("9 candidates detected", { exact: false })).toBeVisible({ timeout: 15000 });
  assert.equal(await page.locator(`#bulk-scan img[alt^="Detected card crop"]`).count(), 9);
  await screenshot("05-nine-restored", "#bulk-scan");
  await page.getByRole("button", { name: "Analyze All Cards (9)" }).click();
  await page.waitForFunction(() =>
    /9\/9 completed|Retry Failed Cards \(1\)/.test(document.body.innerText),
    null,
    { timeout: 90000 },
  );
  const retry = page.getByRole("button", { name: /Retry Failed Cards \(1\)/ });
  if (await retry.isVisible()) {
    await expect(page.getByText(/1 failed/)).toBeVisible();
    await screenshot("06-nine-failure", "#bulk-scan");
    await retry.click();
  }
  await expect(page.getByText(/9\/9 completed/)).toBeVisible({ timeout: 90000 });
  await expect(page.getByRole("button", { name: "Save All Cards (8)" })).toBeVisible();

  await page.getByRole("button", { name: /Mock Card 01/ }).click();
  await expect(page.getByRole("heading", { name: "Review Selected Crop" })).toBeVisible();
  await expect(page.getByText("Identification review required")).toBeVisible();
  await screenshot("07-nine-review", "#bulk-scan");
  await page.locator("#bulk-scan").getByRole("combobox", { name: "Game" }).selectOption({ label: "One Piece" });
  await page.getByRole("textbox", { name: "Card Number" }).fill("OP01-201");
  await expect(page.getByRole("button", { name: "Save All Cards (9)" })).toBeEnabled();
  await page.getByRole("button", { name: "Save All Cards (9)" }).click();
  await expect(page.getByText(/9 saved · 0 saving · 0 failed/)).toBeVisible({ timeout: 90000 });
  await expect(page.getByRole("button", { name: "Save All Cards (0)" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Saved to Inventory" })).toBeDisabled();
  await screenshot("08-nine-saved", "#bulk-scan");
  console.log("nine-card batch, retry, review, save PASS");

  await upload(ten, "Cards (1) カード ten.webp");
  await detect(10, "09-ten-detected");
  await page.getByRole("button", { name: "Analyze All Cards (10)" }).click();
  await expect(page.getByText(/10\/10 completed/)).toBeVisible({ timeout: 90000 });
  await page.getByRole("button", { name: "Save All Cards (10)" }).click();
  await expect(page.getByText(/10 saved · 0 saving · 0 failed/)).toBeVisible({ timeout: 90000 });
  await screenshot("10-ten-saved", "#bulk-scan");
  await page.waitForFunction(() => {
    const raw = sessionStorage.getItem("bulkmint-bulk-analysis");
    return raw && JSON.parse(raw).items.filter((item) => item.saveStatus === "saved").length === 10;
  });
  const storedLength = await page.evaluate(() => sessionStorage.getItem("bulkmint-bulk-analysis")?.length ?? 0);
  assert.ok(storedLength > 0 && storedLength < 4_000_000, `Batch session size ${storedLength}`);
  await page.reload();
  await upload(ten, "Cards (1) カード ten.webp");
  await expect(page.getByText(/10 saved · 0 saving · 0 failed/)).toBeVisible({ timeout: 15000 });
  await expect(page.getByRole("button", { name: "Save All Cards (0)" })).toBeDisabled();
  await assertNoHorizontalOverflow("desktop saved");

  await page.setViewportSize({ width: 390, height: 844 });
  await assertNoHorizontalOverflow("mobile saved");
  await screenshot("11-mobile-crew", ".ai-crew-panel");
  await screenshot("12-mobile-batch", "#bulk-scan");
  console.log("desktop/mobile layout PASS");

  await page.getByRole("button", { name: "Log out" }).click();
  await page.reload();
  await login(process.env.BULKMINT_E2E_OTHER_EMAIL, process.env.BULKMINT_E2E_OTHER_PASSWORD);
  await upload(ten, "Cards (1) カード ten.webp");
  await expect(page.getByText("10 candidates detected", { exact: false })).toHaveCount(0);
  await expect(page.getByText("No saved cards yet.")).toBeVisible({ timeout: 15000 });
  await screenshot("13-other-user", "#bulk-scan");
  console.log("cross-user restoration and inventory isolation PASS");

  assert.deepEqual(errors, [], `Browser errors: ${errors.join("; ")}`);
  console.log("BROWSER E2E PASS");
} finally {
  await browser.close();
}
