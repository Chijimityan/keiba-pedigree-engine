import { chromium } from "playwright";
const b = await chromium.launch();
const p = await b.newPage({ viewport: { width: 1280, height: 1100 }, deviceScaleFactor: 2 });
p.on("pageerror", (e) => console.log("PAGE ERROR:", e.message));
await p.goto("http://127.0.0.1:5177/", { waitUntil: "networkidle" });
await p.waitForSelector(".cards .h", { timeout: 60000 });
for (const bt of await p.locator(".rbtn").all())
  if ((await bt.getAttribute("title") || "").includes("習志野")) { await bt.click(); break; }
await p.waitForSelector(".cards .h", { timeout: 60000 });
const cards = p.locator(".cards .h");
const n = await cards.count();
// AI印を確認
const aims = await p.locator(".aim").allTextContents();
console.log("AI印:", JSON.stringify(aims));
// 自分で3頭に別々の印を付ける
await cards.nth(0).locator(".mkb").nth(1).click();  // ◎
await cards.nth(3).locator(".mkb").nth(2).click();  // ○
await cards.nth(6).locator(".mkb").nth(7).click();  // 消
await p.waitForTimeout(300);
const got = [];
for (let i = 0; i < n; i++) {
  const c = cards.nth(i);
  if (await c.locator(".mkb.on").count())
    got.push(`${(await c.locator(".nm").innerText())}=${await c.locator(".mkb.on").innerText()}`);
}
console.log("自分で付けた印:", JSON.stringify(got));
await p.screenshot({ path: "/tmp/keiba_fixed.png" });
await b.close();
