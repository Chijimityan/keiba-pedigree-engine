// icon.svg を PNG に焼く。Playwright は ~/x-tweet-cleaner/node_modules のものを借りる。
import { chromium } from "playwright";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const svg = readFileSync(resolve(here, "../public/icon.svg"), "utf8");
const sizes = [1024, 512, 256, 128, 64, 32];

const browser = await chromium.launch();
const page = await browser.newPage();
for (const s of sizes) {
  await page.setViewportSize({ width: s, height: s });
  await page.setContent(
    `<style>html,body{margin:0;padding:0}svg{display:block;width:${s}px;height:${s}px}</style>${svg}`
  );
  const buf = await page.locator("svg").screenshot({ omitBackground: true });
  const out = resolve(here, `../public/icon-${s}.png`);
  writeFileSync(out, buf);
  console.log(`icon-${s}.png`);
}
await browser.close();
