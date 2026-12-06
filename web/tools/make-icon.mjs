// アプリアイコンを生成する。モチーフは5代血統表の分岐そのもの。
// 方針: 絵文字を使わない / ライト基調（暖色系オフホワイト）/ 緑アクセント。
import { writeFileSync, mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const S = 512;
const BG = "#FAF7F2";      // 暖色系オフホワイト
const INK = "#1F2933";     // 墨
const INK2 = "#8A94A0";    // 母系側を少し淡く
const ACCENT = "#2E7D4F";  // 緑

// 血統表の座標。左＝当該馬、右へ進むほど祖先の代が上がる
const COLS = [
  { x: 104, n: 1 },
  { x: 214, n: 2 },
  { x: 324, n: 4 },
  { x: 422, n: 8 },
];
const TOP = 78, BOT = 434;

function ys(n) {
  if (n === 1) return [(TOP + BOT) / 2];
  const span = (BOT - TOP) / n;
  return Array.from({ length: n }, (_, i) => TOP + span * (i + 0.5));
}

const pts = COLS.map((c) => ys(c.n).map((y) => ({ x: c.x, y })));

// 母系側（淡色）を先に描き、父系（濃色）を後に重ねる。
// そうしないと根元の共有部分が淡色に上書きされてしまう。
const segs = [];
for (let g = 0; g < COLS.length - 1; g++) {
  const from = pts[g], to = pts[g + 1];
  const mid = (COLS[g].x + COLS[g + 1].x) / 2;
  for (let i = 0; i < from.length; i++) {
    const a = from[i];
    for (const b of [to[i * 2], to[i * 2 + 1]]) {
      const isDam = b.y > (TOP + BOT) / 2;   // 血統表の慣習: 父系＝上、母系＝下
      segs.push({ isDam, d: `M${a.x} ${a.y} H${mid} V${b.y} H${b.x}` });
    }
  }
}
let paths = "";
for (const s of [...segs.filter((x) => x.isDam), ...segs.filter((x) => !x.isDam)]) {
  paths += `<path d="${s.d}" fill="none" stroke="${s.isDam ? INK2 : INK}" `
         + `stroke-width="13" stroke-linecap="round" stroke-linejoin="round"/>\n`;
}

let dots = "";
pts.forEach((col, g) => col.forEach((p) => {
  if (g === 0) return;
  const isDam = p.y > (TOP + BOT) / 2;
  const r = g === 1 ? 17 : g === 2 ? 13 : 10;
  dots += `<circle cx="${p.x}" cy="${p.y}" r="${r}" fill="${isDam ? INK2 : INK}"/>\n`;
}));

const root = pts[0][0];
const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${S} ${S}" width="${S}" height="${S}" role="img" aria-label="血統から予想するアプリのアイコン">
<rect width="${S}" height="${S}" rx="104" fill="${BG}"/>
<rect x="8" y="8" width="${S - 16}" height="${S - 16}" rx="97" fill="none" stroke="${INK}" stroke-width="4" opacity="0.12"/>
${paths}${dots}<circle cx="${root.x}" cy="${root.y}" r="30" fill="${ACCENT}"/>
<circle cx="${root.x}" cy="${root.y}" r="30" fill="none" stroke="${BG}" stroke-width="7"/>
</svg>
`;

mkdirSync(resolve(here, "../public"), { recursive: true });
const out = resolve(here, "../public/icon.svg");
writeFileSync(out, svg, "utf8");
console.log(`icon.svg を書き出した → ${out}  (${svg.length} bytes)`);
