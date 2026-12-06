// デスクトップに置く macOS アプリ（.app）を作る。
// ダブルクリックでサーバを起動し、ブラウザで開く。アイコンは icon.svg から焼いた .icns。
import { mkdirSync, writeFileSync, rmSync, existsSync, copyFileSync, chmodSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { homedir } from "node:os";

const HERE = dirname(fileURLToPath(import.meta.url));
const PUB = resolve(HERE, "../public");
const APP = resolve(homedir(), "Desktop", "血統エンジン.app");
const REPO = resolve(HERE, "../..");

// --- .icns を作る（iconutil は macOS 標準） ---
const ISET = "/tmp/keiba.iconset";
rmSync(ISET, { recursive: true, force: true });
mkdirSync(ISET, { recursive: true });
const map = [
  [16, "icon_16x16.png"], [32, "icon_16x16@2x.png"],
  [32, "icon_32x32.png"], [64, "icon_32x32@2x.png"],
  [128, "icon_128x128.png"], [256, "icon_128x128@2x.png"],
  [256, "icon_256x256.png"], [512, "icon_256x256@2x.png"],
  [512, "icon_512x512.png"], [1024, "icon_512x512@2x.png"],
];
for (const [size, name] of map) {
  const src = resolve(PUB, `icon-${size}.png`);
  const dst = resolve(ISET, name);
  if (existsSync(src)) copyFileSync(src, dst);
  else {  // 16px は無いので 32px から縮小
    copyFileSync(resolve(PUB, "icon-32.png"), dst);
    execFileSync("sips", ["-z", String(size), String(size), dst], { stdio: "ignore" });
  }
}
const icns = "/tmp/keiba.icns";
execFileSync("iconutil", ["-c", "icns", ISET, "-o", icns]);

// --- .app を組み立てる ---
rmSync(APP, { recursive: true, force: true });
mkdirSync(resolve(APP, "Contents/MacOS"), { recursive: true });
mkdirSync(resolve(APP, "Contents/Resources"), { recursive: true });
copyFileSync(icns, resolve(APP, "Contents/Resources/icon.icns"));

writeFileSync(resolve(APP, "Contents/Info.plist"), `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>血統エンジン</string>
  <key>CFBundleDisplayName</key><string>血統エンジン</string>
  <key>CFBundleIdentifier</key><string>local.keiba.engine</string>
  <key>CFBundleVersion</key><string>1.0</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>run</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>LSUIElement</key><false/>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
`, "utf8");

const NODE = process.execPath;
writeFileSync(resolve(APP, "Contents/MacOS/run"), `#!/bin/bash
# 血統エンジン ランチャー
REPO="${REPO}"
PORT=5177
URL="http://127.0.0.1:$PORT"

# すでに起動していればブラウザを開くだけ
if curl -s -o /dev/null --max-time 2 "$URL"; then
  open "$URL"; exit 0
fi

cd "$REPO/web" || {
  osascript -e 'display alert "血統エンジン" message "リポジトリが見つからない: '"$REPO"'"'
  exit 1
}
"${NODE}" server.mjs >> /tmp/keiba_web.log 2>&1 &
for i in $(seq 1 40); do
  sleep 0.25
  curl -s -o /dev/null --max-time 1 "$URL" && break
done
if curl -s -o /dev/null --max-time 2 "$URL"; then
  open "$URL"
else
  osascript -e 'display alert "血統エンジン" message "サーバが起動しなかった。/tmp/keiba_web.log を確認。"'
fi
`, "utf8");
chmodSync(resolve(APP, "Contents/MacOS/run"), 0o755);

// Finder にアイコンを認識させる
try { execFileSync("touch", [APP]); } catch {}
console.log(`作成: ${APP}`);
