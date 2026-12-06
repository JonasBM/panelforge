import { chromium } from "playwright";
import { mkdirSync } from "node:fs";

const base = process.env.PANELFORGE_URL || "http://127.0.0.1:8095";
const user = process.env.PANELFORGE_USER || "admin";
const password = process.env.PANELFORGE_PASSWORD || "correct horse battery";
const shots = process.env.PANELFORGE_SHOTS || "/tmp/pf-ux-shots-rc15";
mkdirSync(`${shots}/desktop`, { recursive: true });
mkdirSync(`${shots}/mobile`, { recursive: true });

const browser = await chromium.launch();
const failures = [];

async function login(page) {
  await page.goto(`${base}/login`, { waitUntil: "networkidle" });
  if (!(await page.locator('input[name="username"]').count())) {
    await page.goto(`${base}/`, { waitUntil: "networkidle" });
    return;
  }
  await page.fill('input[name="username"]', user);
  await page.fill('input[name="password"]', password);
  await Promise.all([page.waitForURL(`${base}/`), page.click('button[type="submit"]')]);
}

async function overflow(page) {
  return page.evaluate(() => ({
    inner: window.innerWidth,
    doc: document.documentElement.scrollWidth,
    body: document.body.scrollWidth,
  }));
}

async function shot(page, dir, name, fullPage = true) {
  await page.screenshot({ path: `${shots}/${dir}/${name}-viewport.png`, fullPage: false });
  if (fullPage) await page.screenshot({ path: `${shots}/${dir}/${name}.png`, fullPage: true });
}

async function checkPage(context, dir, name, path, fullPage = true) {
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  const response = await page.goto(`${base}${path}`, { waitUntil: "networkidle" });
  if (!response || response.status() >= 400) failures.push(`${dir} ${path}: HTTP ${response?.status()}`);
  if (errors.length) failures.push(`${dir} ${path}: ${errors.join(" | ")}`);
  const widths = await overflow(page);
  if (widths.doc > widths.inner + 1 || widths.body > widths.inner + 1) {
    failures.push(`${dir} ${path}: document overflow ${widths.doc}/${widths.body} > ${widths.inner}`);
  }
  const styles = await page.evaluate(() => {
    const topbar = document.querySelector(".topbar");
    const toggle = document.querySelector(".nav-toggle");
    const skip = document.querySelector(".skip-link");
    return {
      sheets: document.styleSheets.length,
      bodyBg: getComputedStyle(document.body).backgroundColor,
      bodyBgImage: getComputedStyle(document.body).backgroundImage,
      authBody: document.body.classList.contains("auth-body"),
      topbarBg: topbar ? getComputedStyle(topbar).backgroundColor : "n/a",
      toggleDisplay: toggle ? getComputedStyle(toggle).display : "n/a",
      skipTop: skip ? skip.getBoundingClientRect().top : -100,
    };
  });
  if (!styles.sheets
      || (styles.bodyBg === "rgba(0, 0, 0, 0)"
          && (!styles.authBody || styles.bodyBgImage === "none"))) {
    failures.push(`${dir} ${path}: stylesheet did not apply`);
  }
  if (styles.topbarBg !== "n/a" && styles.topbarBg !== "rgb(15, 23, 42)") {
    failures.push(`${dir} ${path}: topbar style missing (${styles.topbarBg})`);
  }
  if (dir === "desktop" && styles.toggleDisplay !== "n/a" && styles.toggleDisplay !== "none") {
    failures.push(`${dir} ${path}: mobile navigation toggle visible on desktop`);
  }
  if (styles.skipTop >= 0) failures.push(`${dir} ${path}: skip link visible before focus`);
  await shot(page, dir, name, fullPage);
  const text = await page.locator("body").innerText();
  if (!text.trim()) failures.push(`${dir} ${path}: empty body`);
  await page.close();
}

const desktop = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
let page = await desktop.newPage();
await login(page);
await shot(page, "desktop", "00-overview");
const api = await (await desktop.request.get(`${base}/api/publications?limit=1`)).json();
const publication = api.publications[0];
const books = await (await desktop.request.get(`${base}/api/books?limit=1`)).json();
const book = books.books[0];

const pages = [
  ["01-overview", "/"],
  ["02-library", "/library"],
  ["02b-library-filtered", "/library?state=ready&sort=ready"],
  ["03-library-exceptions", "/library?state=exceptions"],
  ["04-series", "/library/series/manga/Aurora%20Saga"],
  ["04b-series-long", "/library/series/manga/The%20Chronicle%20of%20the%20Extremely%20Long%20Manga%20Title%20That%20Must%20Not%20Break%20the%20Layout"],
  ["05-series-sources", "/library/series/manga/Aurora%20Saga?tab=sources"],
  ["06-series-exceptions", "/library/series/manga/Aurora%20Saga?tab=exceptions"],
  ["07-series-settings", "/library/series/manga/Aurora%20Saga?tab=settings"],
  ["08-review", "/review"],
  ["09-review-advisory", "/review?severity=advisory"],
  ["10-queue", "/queue"],
  ["11-queue-terminal", "/queue?view=all"],
  ["12-activity-jobs", "/activity"],
  ["13-activity-events", "/activity?tab=events"],
  ["14-activity-deliveries", "/activity?tab=deliveries"],
  ["15-settings", "/settings"],
  ["16-system", "/settings/system"],
  ["17-publication-summary", `/library/publications/${publication.logical_id}`],
  ["18-publication-pages", `/library/publications/${publication.logical_id}?tab=pages`],
  ["19-publication-sources", `/library/publications/${publication.logical_id}?tab=sources`],
  ["20-publication-metadata", `/library/publications/${publication.logical_id}?tab=metadata`],
  ["21-publication-activity", `/library/publications/${publication.logical_id}?tab=activity`],
  ["22-gallery", `/books/${book.id}/gallery`],
  ["23-editor", `/books/${book.id}/edit`],
  ["24-source", `/library/sources/${book.id}`],
  ["25-login", "/login"],
];
await page.close();
for (const [name, path] of pages) await checkPage(desktop, "desktop", name, path);

// Interaction: mobile navigation and an accessible confirm dialog.
page = await desktop.newPage();
await login(page);
await page.goto(`${base}/queue?view=all`, { waitUntil: "networkidle" });
await page.click('form[action="/ui/queue/clear"] button');
if (!(await page.locator("#confirm-dialog[open]").count())) failures.push("clear jobs confirm dialog did not open");
await page.keyboard.press("Escape");
await page.close();

// Actual cover image in publication details.
page = await desktop.newPage();
await login(page);
const coverCandidates = await (await desktop.request.get(`${base}/api/publications?limit=200`)).json();
const coverPub = coverCandidates.publications.find((item) => item.cover_url);
if (coverPub) {
  await page.goto(`${base}/library/publications/${coverPub.logical_id}`, { waitUntil: "networkidle" });
  const coverImg = page.locator(".pub-cover img").first();
  await coverImg.waitFor({ state: "visible" });
  const dims = await coverImg.evaluate((img) => ({ width: img.naturalWidth, height: img.naturalHeight }));
  if (!dims.width || !dims.height) failures.push("publication cover did not load from the real image");
  await shot(page, "desktop", "17b-publication-cover");
} else {
  failures.push("no publication with a real cover available for cover test");
}
await page.close();

// Editor preview focus/escape.
page = await desktop.newPage();
await login(page);
await page.goto(`${base}/books/${book.id}/edit`, { waitUntil: "networkidle" });
await page.waitForFunction(() => document.querySelector("#page-indicator")?.textContent?.includes("page"));
await page.click("#preview");
if (!(await page.locator("#preview-modal[aria-hidden='false']").count())) failures.push("preview modal did not open accessibly");
await page.keyboard.press("Escape");
if (!(await page.locator("#preview-modal[aria-hidden='true']").count())) failures.push("preview modal did not close on Escape");
// Compact series table, action hierarchy, bulk scope, and return context.
page = await desktop.newPage();
await login(page);
await page.goto(`${base}/library`, { waitUntil: "networkidle" });
if (!(await page.locator(".series-table").count())) failures.push("library series table did not render");
if (await page.locator(".series-card, .view-toggle").count()) failures.push("removed grid/list library controls still render");
const tableHref = await page.locator("tr[data-href]").first().getAttribute("data-href");
if (!tableHref || !tableHref.includes("/library/series/")) failures.push("series row is not clickable");
await page.goto(`${base}/library/series/manga/Aurora%20Saga?state=ready&per_page=10`, { waitUntil: "networkidle" });
if (!(await page.locator('input[name="scope"][value="filtered"]').count())) failures.push("bulk scope controls missing");
const countText = await page.locator("[data-selection-count]").innerText();
if (!countText.includes("selected")) failures.push("bulk selection count missing");
const queueCount = await page.locator('[data-action-count="queue"]').innerText();
if (!/^\d+$/.test(queueCount.trim())) failures.push("operation-specific queue count missing");
const firstCheckbox = page.locator('input[name="logical_id"]').first();
if (await firstCheckbox.count()) {
  await firstCheckbox.check();
  const selected = await page.locator("[data-selection-count]").innerText();
  if (!selected.includes("1 selected")) failures.push("bulk selected count did not update");
}
const link = page.locator('a.pub-label').first();
await link.click();
await page.waitForURL(/library\/publications/);
if (!(await page.locator("a:has-text('Back')").count())) failures.push("publication back context missing");
const backHref = await page.locator("nav.breadcrumbs a").first().getAttribute("href");
if (!backHref || !backHref.includes("state=ready")) failures.push("return context not preserved from series to publication");
await page.close();
await desktop.close();

const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true });
page = await mobile.newPage();
await login(page);
await page.click(".nav-toggle");
if (!(await page.locator(".topbar.nav-open .mainnav").count())) failures.push("mobile navigation did not open");
await shot(page, "mobile", "00-overview");
await page.close();
for (const [name, path] of pages.filter(([name]) => !name.includes("login"))) {
  await checkPage(mobile, "mobile", name, path);
}
page = await mobile.newPage();
await login(page);
await page.goto(`${base}/library/series/manga/Aurora%20Saga`, { waitUntil: "networkidle" });
if (!(await page.locator("details.filters-drawer").count())) failures.push("mobile filter drawer missing");
await page.locator("details.filters-drawer > summary").first().click();
if (await page.locator("details.filters-drawer").first().getAttribute("open") !== null) {
  failures.push("mobile filter drawer did not collapse");
}
await shot(page, "mobile", "04-series-filters-collapsed", false);
await page.close();
await mobile.close();

await browser.close();
if (failures.length) {
  console.error(failures.join("\n"));
  process.exit(1);
}
console.log(`RC15 browser checks passed; screenshots in ${shots}`);
