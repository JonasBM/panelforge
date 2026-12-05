import { chromium } from "playwright";
import { mkdirSync } from "node:fs";

const base = process.env.PANELFORGE_URL || "http://127.0.0.1:8098";
const password = process.env.PANELFORGE_ADMIN_PASSWORD || "correct horse battery";
const newPassword = process.env.PANELFORGE_NEW_PASSWORD || "a newer long password";
const shots = process.env.PANELFORGE_SHOTS || "/tmp/panelforge-auth-shots";
mkdirSync(shots, { recursive: true });

const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1200, height: 900 } });
const page = await context.newPage();

// With no administrator, the root automatically shows first-run setup.
await page.goto(`${base}/`, { waitUntil: "networkidle" });
if (!(await page.locator('h1:has-text("Create administrator")').count())) {
  throw new Error("first-run setup page was not shown automatically");
}
if (!(await page.isChecked('input[name="enforce_strong_passwords"]'))) {
  throw new Error("strong-password policy is not enabled by default");
}
await page.fill('input[name="username"]', "admin");
await page.fill('input[name="password"]', password);
await page.fill('input[name="confirm"]', password);
await page.click('button[type="submit"]');
await page.waitForURL(`${base}/`);
if (!(await page.locator("text=admin").count())) throw new Error("admin session not shown");
let status = await context.request.get(`${base}/api/books`);
if (status.status() !== 200) throw new Error(`setup session API failed: ${status.status()}`);
await page.screenshot({ path: `${shots}/01-setup-complete.png`, fullPage: true });

// Administrator can change the password policy in Settings → Security.
await page.goto(`${base}/settings/security`, { waitUntil: "networkidle" });
if (!(await page.isChecked('input[name="enforce_strong_passwords"]'))) {
  throw new Error("security policy not enabled after setup");
}
await page.uncheck('input[name="enforce_strong_passwords"]');
await page.click('form[action="/ui/settings/security"] button[type="submit"]');
await page.waitForURL(/\/settings\/security/);
let authStatus = await (await context.request.get(`${base}/api/auth/status`)).json();
if (authStatus.enforce_strong_passwords !== false) throw new Error("password policy did not persist");

await page.goto(`${base}/account/password`, { waitUntil: "networkidle" });
await page.fill('input[name="current"]', password);
await page.fill('input[name="new"]', newPassword);
await page.fill('input[name="confirm"]', newPassword);
await page.click('form[action^="/account/password"] button[type="submit"]');
await page.waitForSelector("text=Password changed");
await page.screenshot({ path: `${shots}/02-password-changed.png`, fullPage: true });

await page.goto(`${base}/`);
await page.click('form[action^="/logout"] button');
await page.waitForURL(/\/login/);
if (!(await page.locator('input[name="username"]').count())) throw new Error("login screen missing");

await page.fill('input[name="username"]', "admin");
await page.fill('input[name="password"]', password);
await page.click('form[action="/login"] button[type="submit"]');
await page.waitForLoadState('networkidle');
if (!(await page.locator("text=Invalid username or password").count())) {
  throw new Error("old password unexpectedly accepted");
}
await page.fill('input[name="username"]', "admin");
await page.fill('input[name="password"]', newPassword);
await page.click('form[action="/login"] button[type="submit"]');
await page.waitForURL(`${base}/`, { waitUntil: 'load' });
status = await context.request.get(`${base}/api/books`);
if (status.status() !== 200) throw new Error("login session API failed");
await page.screenshot({ path: `${shots}/03-login-restored.png`, fullPage: true });

// A session-authenticated mutation without the CSRF token is rejected.
const csrfMissing = await context.request.post(`${base}/api/scan`);
if (csrfMissing.status() !== 403) throw new Error(`CSRF missing token returned ${csrfMissing.status()}`);
console.log("auth browser flow passed");
await browser.close();
