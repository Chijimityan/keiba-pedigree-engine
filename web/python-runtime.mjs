// Finder からの起動時は PATH に /usr/local/bin が無いことがある。
// API を動かせる Python 3.14 を起動時に検査し、絶対パスで固定する。
import { spawnSync } from "node:child_process";
import { realpathSync } from "node:fs";

const PROBE = "import json, sys, tomllib; print(json.dumps({'executable': sys.executable, 'version': list(sys.version_info[:3])}))";

export function resolvePython(env = process.env) {
  const configured = env.KEIBA_PYTHON?.trim();
  const candidates = configured ? [configured] : [
    "/usr/local/bin/python3.14", "/opt/homebrew/bin/python3.14",
    "/usr/local/bin/python3", "/opt/homebrew/bin/python3",
    "python3.14", "python3",
  ];
  const failures = [];
  for (const candidate of new Set(candidates)) {
    const result = spawnSync(candidate, ["-c", PROBE], {
      env, encoding: "utf8", timeout: 10000, maxBuffer: 1024 * 1024,
    });
    try {
      if (result.error) throw result.error;
      if (result.status !== 0) throw new Error("tomllib を含む標準ライブラリの読み込みに失敗");
      const info = JSON.parse(result.stdout);
      if (!Array.isArray(info.version) || info.version[0] !== 3 || info.version[1] !== 14)
        throw new Error("Python 3.14 ではありません");
      return { executable: realpathSync(info.executable), version: info.version.join(".") };
    } catch (e) {
      failures.push(`${candidate}: ${e.message}`);
    }
  }
  const hint = configured ? "KEIBA_PYTHON の指定を確認してください。" : "KEIBA_PYTHON に Python 3.14 の実行ファイルを指定してください。";
  throw new Error(`API に必要な Python 3.14（tomllib を含む）を起動できません。${hint}\n${failures.join("\n")}`);
}
