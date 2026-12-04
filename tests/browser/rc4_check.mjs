import { chromium } from "playwright";
import { mkdirSync, writeFileSync } from "node:fs";

const base = process.env.PANELFORGE_URL || "http://127.0.0.1:8099";
const user = process.env.PANELFORGE_USER || "u";
const password = process.env.PANELFORGE_PASSWORD;
const shots = process.env.PANELFORGE_SHOTS || "/tmp/panelforge-rc4-shots";
if (!password) throw new Error("set PANELFORGE_PASSWORD");
mkdirSync(shots, { recursive: true });

const browser = await chromium.launch();
const context = await browser.newContext({
  httpCredentials: { username: user, password },
  viewport: { width: 1500, height: 1100 },
});
const page = await context.newPage();
page.on("console", (msg) => { if (msg.type() === "error") console.log("browser:", msg.text()); });

const books = await (await context.request.get(`${base}/api/books`)).json();
if (!books.books.length) throw new Error("no book available for RC4 browser test");
const book = books.books[0];

// Series policy + alias pages.
await page.goto(`${base}/settings/series`, { waitUntil: "networkidle" });
if (!(await page.locator("text=Series policies and aliases").count())) {
  throw new Error("series settings page missing");
}
const policyForm = page.locator('form[action="/ui/series/policy"]').first();
await policyForm.locator('select[name="policy"]').selectOption("warn");
await policyForm.locator("button").click();
await page.waitForURL(/\/settings\/series/);
if (!(await page.locator("text=warn").count())) throw new Error("series policy did not persist");
await page.fill('form[action="/ui/series/alias"] input[name="alias"]', "Browser Alias");
await page.fill('form[action="/ui/series/alias"] input[name="canonical"]', "Browser Canonical Series");
await page.click('form[action="/ui/series/alias"] button');
await page.waitForURL(/\/settings\/series/);
if (!(await page.locator("text=Browser Alias").count())) throw new Error("series alias did not persist");
await page.screenshot({ path: `${shots}/01-series-policies.png`, fullPage: true });

// Per-book policy.
await page.goto(`${base}/books/${book.id}`, { waitUntil: "networkidle" });
await page.selectOption(`form[action="/ui/books/${book.id}/review-policy"] select[name="policy"]`, "warn");
await page.click(`form[action="/ui/books/${book.id}/review-policy"] button`);
await page.waitForURL(new RegExp(`/books/${book.id}`));
const publicBook = await (await context.request.get(`${base}/api/books/${book.id}`)).json();
if (publicBook.review_policy !== "warn") throw new Error("book review policy did not persist");
await page.screenshot({ path: `${shots}/02-book-policy.png`, fullPage: true });

// Gallery and filtering.
await page.goto(`${base}/books/${book.id}/gallery`, { waitUntil: "networkidle" });
const cards = await page.locator(".gallery-card").count();
if (cards < 1) throw new Error("gallery has no page cards");
if (!(await page.locator(".gallery-card img").count())) throw new Error("gallery has no previews");
await page.selectOption('select[name="severity"]', "review");
await page.fill('input[name="reason"]', "not-a-real-reason");
await page.click('form.filters button');
await page.waitForURL(/severity=review/);
if (!(await page.locator("text=No pages match this filter").count())) {
  throw new Error("gallery reason filter did not clear results");
}
await page.goto(`${base}/books/${book.id}/gallery`, { waitUntil: "networkidle" });
await page.screenshot({ path: `${shots}/03-gallery.png`, fullPage: true });

// Audit archive download.
const audit = await context.request.get(`${base}/api/books/${book.id}/audit`);
if (audit.status() !== 200) throw new Error(`audit archive HTTP ${audit.status()}`);
if (!audit.headers()["content-type"]?.includes("application/zip")) {
  throw new Error("audit archive is not a ZIP");
}
const body = Buffer.from(await audit.body());
if (body.subarray(0, 2).toString() !== "PK") throw new Error("audit archive is not ZIP data");
writeFileSync(`${shots}/audit.zip`, body);

// Editor still loads the book with review policy controls and gives a page-level API.
await page.goto(`${base}/books/${book.id}/edit?page=11`, { waitUntil: "networkidle" });
await page.waitForFunction(() => document.querySelector("#page-indicator")?.textContent?.includes("page"));
await page.screenshot({ path: `${shots}/04-editor.png`, fullPage: true });

console.log(`rc4 browser flow passed: book ${book.id}, ${cards} gallery pages, audit ${body.length} bytes`);
await browser.close();
