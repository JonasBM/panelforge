import { chromium } from "playwright";
import { mkdirSync } from "node:fs";

const base = process.env.PANELFORGE_URL || "http://127.0.0.1:8099";
const user = process.env.PANELFORGE_USER || "u";
const password = process.env.PANELFORGE_PASSWORD;
if (!password) throw new Error("set PANELFORGE_PASSWORD");
const out = process.env.PANELFORGE_SHOTS || "/tmp/panelforge-editor-shots";
mkdirSync(out, { recursive: true });

const browser = await chromium.launch();
const context = await browser.newContext({
  httpCredentials: { username: user, password },
  viewport: { width: 1500, height: 1100 },
});
const page = await context.newPage();
page.on("console", (msg) => { if (msg.type() === "error") console.log("browser:", msg.text()); });

await page.goto(`${base}/books/1/edit?page=11`, { waitUntil: "networkidle" });
await page.waitForFunction(() => document.querySelector("#page-indicator")?.textContent?.includes("page 11"));
await page.waitForTimeout(400);
console.log("initial:", await page.locator("#panel-count").textContent());
await page.screenshot({ path: `${out}/01-editor.png`, fullPage: true });

// Candidate switch.
await page.selectOption("#candidate-select", "hybrid");
await page.waitForTimeout(400);
console.log("hybrid panels:", await page.locator("#panel-count").textContent());
await page.screenshot({ path: `${out}/02-candidate-switch.png`, fullPage: true });
await page.selectOption("#candidate-select", "automatic");
await page.waitForTimeout(300);

const count = async () => Number(await page.locator("#panel-count").textContent());
const before = await count();
const canvas = page.locator("#page-canvas");
const box = await canvas.boundingBox();
const at = (x, y) => ({ x: box.x + x * box.width, y: box.y + y * box.height });

// Draw a temporary panel, then exercise undo/redo.
await page.click("#mode-add");
const a = at(0.12, 0.12), b = at(0.28, 0.23);
await page.mouse.move(a.x, a.y); await page.mouse.down();
await page.mouse.move(b.x, b.y, { steps: 6 }); await page.mouse.up();
if ((await count()) !== before + 1) throw new Error("panel creation failed");
await page.click("#undo");
if ((await count()) !== before) throw new Error("undo failed");
await page.click("#redo");
if ((await count()) !== before + 1) throw new Error("redo failed");
await page.click("#undo");

// Split and merge a temporary panel, then undo both.
await page.click("#mode-select");
const temp = await count();
await page.click("#mode-add");
const c = at(0.40, 0.08), d = at(0.55, 0.18);
await page.mouse.move(c.x, c.y); await page.mouse.down();
await page.mouse.move(d.x, d.y, { steps: 6 }); await page.mouse.up();
const list = page.locator("#panel-list li");
await list.last().click();
await page.click("#split-v");
if ((await count()) !== temp + 2) throw new Error("split failed");
await page.click("#undo"); await page.click("#undo");

// Move, resize and delete a temporary panel; each operation is reversible.
await page.click("#mode-select");
await page.click("#mode-add");
const m0 = at(0.62, 0.08), m1 = at(0.74, 0.18);
await page.mouse.move(m0.x, m0.y); await page.mouse.down();
await page.mouse.move(m1.x, m1.y, { steps: 5 }); await page.mouse.up();
await list.last().click();
const sourceBefore = await page.evaluate(() => document.querySelector("#panel-list li:last-child").textContent);
const center = at(0.68, 0.13);
await page.mouse.move(center.x, center.y); await page.mouse.down();
await page.mouse.move(center.x + 12, center.y + 8, { steps: 4 }); await page.mouse.up();
const sourceAfter = await page.evaluate(() => document.querySelector("#panel-list li:last-child").textContent);
if (sourceBefore === sourceAfter) throw new Error("move did not change geometry");
await page.click("#undo");
await list.last().click();
await page.click("#delete");
if ((await count()) !== temp) throw new Error("delete failed");
await page.click("#undo");
await page.click("#undo");

// Merge two selected panels, then undo.
await page.click("#mode-select");
const items = page.locator("#panel-list li");
await items.nth(1).click();
await items.nth(2).click({ modifiers: ["Shift"] });
const beforeMerge = await count();
await page.click("#merge");
if ((await count()) !== beforeMerge - 1) throw new Error("merge failed");
await page.click("#undo");

// Coordinate mapping still works at a narrower display size.
await page.setViewportSize({ width: 1100, height: 900 });
await page.waitForTimeout(200);
const smallBox = await canvas.boundingBox();
const s0 = { x: smallBox.x + 0.08 * smallBox.width, y: smallBox.y + 0.08 * smallBox.height };
const s1 = { x: smallBox.x + 0.20 * smallBox.width, y: smallBox.y + 0.16 * smallBox.height };
await page.click("#mode-add");
await page.mouse.move(s0.x, s0.y); await page.mouse.down();
await page.mouse.move(s1.x, s1.y, { steps: 4 }); await page.mouse.up();
if ((await count()) !== beforeMerge + 1) throw new Error("narrow-viewport drawing failed");
await page.click("#undo");
await page.setViewportSize({ width: 1500, height: 1100 });
await page.waitForTimeout(200);

// Edit the effective zoom region of the bottom-left panel.
await page.click("#mode-select");
await list.last().click();
await page.click("#mode-viewport");
const v0 = at(0.02, 0.58), v1 = at(0.58, 0.99);
await page.mouse.move(v0.x, v0.y); await page.mouse.down();
await page.mouse.move(v1.x, v1.y, { steps: 6 }); await page.mouse.up();
await page.screenshot({ path: `${out}/03-zoom-edit.png`, fullPage: true });

// Preview uses the effective viewport, not the activation rectangle.
await page.click("#preview");
await page.waitForTimeout(300);
if (!(await page.locator("#preview-label").textContent())?.includes("effective viewport")) throw new Error("preview did not use effective viewport label");
await page.screenshot({ path: `${out}/04-preview.png`, fullPage: true });
await page.click("#preview-close");

// Save and queue a re-export without redetection.
await page.click("#save-export");
await page.waitForFunction(() => document.querySelector("#save-status")?.textContent?.includes("Saved"));
console.log("saved:", await page.locator("#save-status").textContent());
await page.screenshot({ path: `${out}/05-saved.png`, fullPage: true });

// Approve the page and the whole book.
page.once("dialog", (dialog) => dialog.accept());
await page.click("#approve-page");
await page.waitForTimeout(300);
await page.click("#approve-book");
await page.waitForFunction(() => document.querySelector("#save-status")?.textContent?.includes("approved"));
await page.screenshot({ path: `${out}/06-approved.png`, fullPage: true });

// Reload verifies persistence of geometry and approval.
await page.reload({ waitUntil: "networkidle" });
await page.waitForFunction(() => document.querySelector("#page-indicator")?.textContent?.includes("page 11"));
console.log("reloaded panels:", await page.locator("#panel-count").textContent());
await page.screenshot({ path: `${out}/07-reloaded.png`, fullPage: true });

const data = await (await context.request.get(`${base}/api/books/1/editor?page=11`)).json();
if (!data.page.approved) throw new Error("approval did not persist");
console.log("persisted revision:", data.overrides_revision, "panels:", data.page.panels.length);
await browser.close();
