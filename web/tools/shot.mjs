import { chromium } from "playwright";
const b = await chromium.launch();
const p = await b.newPage({ viewport: { width: 1100, height: 900 }, deviceScaleFactor: 2 });
p.on("pageerror", (e) => console.log("PAGE ERROR:", e.message));
await p.goto("http://127.0.0.1:5177/", { waitUntil: "networkidle" });
await p.waitForSelector(".cards .h", { timeout: 60000 });
for (const bt of await p.locator(".rbtn").all())
  if ((await bt.getAttribute("title") || "").includes("セントライト")) { await bt.click(); break; }
await p.waitForSelector(".cards .h", { timeout: 60000 });
await p.locator(".cards .h").nth(5).click();
await p.waitForSelector("table.ped", { timeout: 20000 });
await p.locator("table.ped").first().scrollIntoViewIfNeeded();
await p.waitForTimeout(300);
await p.screenshot({ path: "/tmp/keiba_ped.png" });
console.log("ok");
await b.close();
