import { chromium } from "playwright";
import { mkdirSync, readFileSync, rmSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";

const base = process.env.PANELFORGE_URL || "http://127.0.0.1:8099";
const user = process.env.PANELFORGE_USER || "admin";
const password = process.env.PANELFORGE_PASSWORD;
const oldCssPath = process.env.PANELFORGE_OLD_CSS;
const shots = process.env.PANELFORGE_SHOTS || "/tmp/panelforge-cache-shots";
if (!password) throw new Error("set PANELFORGE_PASSWORD");
if (!oldCssPath) throw new Error("set PANELFORGE_OLD_CSS to the previous release stylesheet");
mkdirSync(shots, { recursive: true });

const profile = process.env.PANELFORGE_PROFILE || join(tmpdir(), "panelforge-cache-profile");
rmSync(profile, { recursive: true, force: true });
const oldCss = readFileSync(oldCssPath);
const context = await chromium.launchPersistentContext(profile, {
  headless: true,
  viewport: { width: 1440, height: 1000 },
});
const page = await context.newPage();

await context.route("**/static/style.css*", async (route) => {
  if (route.request().url().includes("?v=")) return route.continue();
  await route.fulfill({
    status: 200,
    headers: {
      "content-type": "text/css; charset=utf-8",
      "cache-control": "public, max-age=31536000, immutable",
    },
    body: oldCss,
  });
});

await page.goto(`${base}/login`, { waitUntil: "networkidle" });
await page.evaluate(async () => {
  await fetch("/static/style.css", { cache: "force-cache" });
});
const cached = await page.evaluate(async () => {
  const response = await fetch("/static/style.css", { cache: "force-cache" });
  return await response.text();
});
if (!cached.includes(".series-grid")) throw new Error("old unversioned stylesheet was not cached");
await context.unroute("**/static/style.css*");

await page.fill('input[name="username"]', user);
await page.fill('input[name="password"]', password);
await Promise.all([page.waitForURL(`${base}/`), page.click('button[type="submit"]')]);
await page.goto(`${base}/library`, { waitUntil: "networkidle" });
const state = await page.evaluate(() => ({
  styleHref: document.styleSheets[0]?.href || "",
  table: Boolean(document.querySelector(".series-table")),
  removedControls: Boolean(document.querySelector(".series-grid, .series-card, .view-toggle")),
  navToggle: getComputedStyle(document.querySelector(".nav-toggle")).display,
  skipTop: document.querySelector(".skip-link").getBoundingClientRect().top,
  bodyBg: getComputedStyle(document.body).backgroundColor,
}));
await page.screenshot({ path: `${shots}/cache-upgrade-library-viewport.png` });
await page.screenshot({ path: `${shots}/cache-upgrade-library-full.png`, fullPage: true });
await context.close();

if (!state.styleHref.includes("?v=")) throw new Error("new stylesheet URL is not content-versioned");
if (!state.table || state.removedControls) throw new Error("compact series table did not render");
if (state.navToggle !== "none") throw new Error("mobile navigation toggle is visible on desktop");
if (state.skipTop >= 0) throw new Error("skip link is visible before focus");
if (state.bodyBg === "rgba(0, 0, 0, 0)") throw new Error("stylesheet did not apply");
console.log(`cache upgrade passed; screenshot ${shots}/cache-upgrade-library-viewport.png`);
